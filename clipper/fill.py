"""Past streams that start by themselves when clips run short (youtube.fill_from_past). The queue worker calls idle(); it
adds one ordinary past-stream job, and its clips go through the same judge and the same posting rules as any other."""
from __future__ import annotations

import json
import logging
import subprocess
import time

from . import accounts, audience, config as C, growth, makers, posting, sources, vod
from .platform_utils import popen_kwargs

log = logging.getLogger("clipper.fill")

DAY = 86400.0
PER_DAY = 2
HOURS = 3                # of each stream: from its start, or the part that viewers watched again most
CLIPS = 8
NEWEST = 15              # streams looked at per channel
MAX_AGE_DAYS = 30
MAX_LOOKUPS = 8          # videos opened per search
CHECK_S = 600.0
RETRY_S = 6 * 3600.0     # after a search that found nothing
PRIO = 2                 # behind everything the user asked for
_next = 0.0


def _file(cfg):
    return cfg.data_dir / "fill.json"


def _last(cfg) -> dict:
    """{at, why} of the last search that found nothing, and what _pick keeps for the next one."""
    try:
        return dict(json.loads(_file(cfg).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return {}


def _today(jobs, now: float) -> list[dict]:
    return [j for j in jobs if j.get("auto") and (j.get("created") or 0) > now - DAY]


def _takers(cfg) -> list[dict]:
    """The YouTube accounts that post past streams by themselves. Not with "bangers only": hardly any clip is one, so whole streams
    would be cut for nothing."""
    here = audience.key(cfg)
    return [a for a in accounts.list(cfg, "youtube") if a.get("enabled", True) and audience.of(a) == here and a.get("mode") == "auto"
            and "vod" in ((a.get("criteria") or {}).get("origins") or accounts.ORIGINS) and not (a.get("criteria") or {}).get("bangers_only")]


def withdraw(cfg) -> int:
    """Off means off: take back the past streams that Clipper queued by itself when nothing asks for them any more. One that is
    being cut may finish, and jobs of the user are never touched."""
    if cfg.youtube.fill_from_past and _takers(cfg):
        return 0
    waiting = lambda jobs: [j for j in jobs.values() if j.get("auto") and j.get("status") == "queued"]      # noqa: E731
    with vod._txn(cfg, write=False) as jobs:
        if not waiting(jobs):
            return 0
    with vod._txn(cfg) as jobs:
        for j in (rows := waiting(jobs)):
            j.update(cancel=True, status="cancelled", stage="Cancelled: past streams are off", finished=time.time(), updated=time.time())
        return len(rows)


def _short(cfg, store, now: float) -> list[dict]:
    """The takers that are under their daily number and have too few clips."""
    out = []
    for a in _takers(cfg):
        if posting.can_try(cfg, a, now) \
                and store.posts_since(a["id"], now - DAY, True) < posting.cap_today(a, store, now) \
                and sum(not makers.guest(posting._ai(c)) for c, _p in posting.rank(cfg, a, store, now)) < posting.FEW and len(posting.held_back(cfg, a, store, now)) < posting.FEW:
            out.append(a)
    return out


def _ended_streams(url: str) -> list[dict]:
    """The newest past streams of a channel, from its "Live" tab: [{id, ...}]."""
    yt = C.find_bin("yt-dlp")
    if not yt:
        raise RuntimeError("yt-dlp is missing")
    r = subprocess.run([yt, "--ignore-config", *sources.yt_ytdlp_args(), "--flat-playlist", "-J", "--no-warnings",
                        "--playlist-end", str(NEWEST), url.rstrip("/") + "/streams"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **popen_kwargs())
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "no answer").strip()[-1000:])
    return [e for e in (json.loads(r.stdout).get("entries") or []) if e and e.get("id")
            and e.get("live_status") not in ("is_live", "is_upcoming", "post_live") and (e.get("duration") or 0) >= 600]


def _seen_live(store, key: str, start: float, end: float) -> bool:
    """Did we watch this stream live and cut something from it? Then the same moments would be posted twice."""
    return any((c.get("stream_key") or c.get("channel")) == key and not c.get("origin") and start - 600 <= (c.get("created_wall") or 0) <= end + 3600
               for c in store.list())


def _bot(err) -> bool:
    return "not a bot" in str(err)


def _pick(cfg, store, acct: dict, known: set, now: float, mem: dict):
    """((source, link info, meta) of the stream to cut, why there is none). Only what this account takes. Streamers take turns:
    first who had no useless stream lately, then who has the fewest posts this week; of each the newest stream. mem keeps what was learned for the next search:
    bad = streams that can never be used, tried = when a streamer had one, names = the channels' names (an account's list may hold those)."""
    crit = acct.get("criteria") or {}
    want, langs, no = ({str(x).lower() for x in crit.get(k) or []} for k in ("streamers", "langs", "exclude_langs"))
    bad, tried, names = (mem.setdefault(k, {}) for k in ("bad", "tried", "names"))

    def listed(s):
        return not want or bool(want & posting._streamer_names({"stream_key": s.key, "display_name": s.name_hint or names.get(s.key)}))
    none = "none of the streamers that this account takes has a new one" if want or langs or no else "none of your streamers has a new one"
    posts = store.posts_by_stream_since(acct["id"], now - 7 * DAY)
    chans = [s for s in sources.parse_all(cfg) if s.platform == "youtube" and "/watch" not in s.url and s.lang not in no
             and (not langs or s.lang in langs) and (listed(s) or s.key not in names)]
    follow = growth.follows(store, now, audience.of(acct))         # more of a streamer whose clip is doing well
    chans.sort(key=lambda s: (not listed(s), s.key not in follow, tried.get(s.key, 0), posts.get(s.key, 0)))
    streams: dict = {}
    lookups = errors = 0
    while chans:
        for s in list(chans):
            try:
                if s.key not in streams:
                    streams[s.key] = [e["id"] for e in _ended_streams(s.url) if e["id"] not in known and e["id"] not in bad]
                if not streams[s.key]:
                    chans.remove(s)
                    continue
                if lookups >= MAX_LOOKUPS:
                    return None, f"the {MAX_LOOKUPS} streams it opened cannot be used, the next search opens others"
                lookups += 1
                vid = streams[s.key].pop(0)
                info = vod.parse_vod_url(f"https://www.youtube.com/watch?v={vid}")
                try:
                    m = vod.resolve_meta(info)
                    if m.get("closed"):
                        raise ValueError(m["closed"])
                except ValueError as err:           # members only, deleted, live again
                    if _bot(err):
                        raise
                    log.info("past stream %s skipped: %s", vid, str(err)[:150])
                    tried[s.key] = now
                    if "live or upcoming" not in str(err):
                        bad[vid] = now
                    continue
                names[s.key] = m.get("streamer") or ""
                if not listed(s):
                    chans.remove(s)
                    continue
                at = m.get("air_start")
                if not at or at < now - MAX_AGE_DAYS * DAY or _seen_live(store, s.key, at, at + float(m.get("duration") or 0)):
                    bad[vid] = tried[s.key] = now
                    continue
                tried.pop(s.key, None)
                return (s, info, m), ""
            except Exception as err:  # noqa: BLE001  (one channel that does not answer must not stop the others)
                if _bot(err):           # every other video gives the same answer
                    log.warning("past streams cannot be read: %s", str(err)[:200])
                    return None, "YouTube wants this server to pass a robot check and refuses its videos"
                errors += 1
                chans.remove(s)
                log.warning("past streams of %s could not be read: %s", s.key, str(err)[:200])
    return None, "YouTube did not answer" if errors else none


def _part(m: dict) -> tuple[float, float]:
    """(from, to) in seconds. Of a long stream the HOURS with the most of the best CLIPS places of YouTube's "most replayed" curve."""
    size, total, rows = HOURS * 3600.0, float(m["duration"]), m.get("replayed") or []
    last = max(0.0, total - size)
    top = sorted(rows, key=lambda r: -r[2])[:CLIPS]
    start = max([0.0, *(min(a, last) for a, _b, _v in rows)], key=lambda s: sum(v for a, b, v in top if a >= s and b <= s + size + 1), default=0.0) if last else 0.0
    return start, min(start + size, total)


def look(cfg, store, now: float | None = None) -> str | None:
    """Queue one past stream if clips run short and every limit allows it. Returns the job id."""
    now = now or time.time()
    if not cfg.youtube.fill_from_past or now - float(_last(cfg).get("at") or 0) < RETRY_S:
        return None
    with vod._txn(cfg, write=False) as jobs:
        known = {j.get("vid") for j in jobs.values()}
        if any(j.get("status") not in vod.FINISHED for j in jobs.values()) or len(_today(jobs.values(), now)) >= PER_DAY:
            return None
    accts = _short(cfg, store, now)
    if not accts:
        return None
    mem = _last(cfg)
    mem = {"bad": {v: t for v, t in (mem.get("bad") or {}).items() if t > now - MAX_AGE_DAYS * DAY}, "tried": mem.get("tried") or {}, "names": mem.get("names") or {}}
    for acct in accts:
        hit, why = _pick(cfg, store, acct, known, now, mem)
        if hit:
            break
    else:
        C.write_json_atomic(_file(cfg), {**mem, "at": now, "why": why})
        return None
    C.write_json_atomic(_file(cfg), mem)
    s, info, m = hit
    if not cfg.youtube.fill_from_past or acct["id"] not in [a["id"] for a in _short(cfg, store, now)]:
        return None                   # switched off, set to Manual or got clips during the search
    start, end = _part(m)
    with vod._txn(cfg) as jobs:       # asked again: the page or another process may have added it meanwhile
        if any(j.get("vid") == info["vid"] or j.get("status") not in vod.FINISHED for j in jobs.values()) or len(_today(jobs.values(), now)) >= PER_DAY:
            return None
        jid = vod.add_job(jobs, viewers=audience.mark(cfg), url=info["url"], input_url=info["url"], platform="youtube", vid=info["vid"], name=s.name_hint or None,
                          lang=None, niche=None, start=start, end=end, max_clips=CLIPS,
                          streamer=s.name_hint or m.get("streamer") or "", title=m.get("title") or "", prio=PRIO, auto=True)
    log.info("too few clips: past stream %s of %s queued as %s", info["vid"], s.key, jid)
    return jid


def idle(cfg, store):
    global _next
    if time.monotonic() < _next:
        return
    _next = time.monotonic() + CHECK_S
    try:
        look(cfg, store)
    except Exception:  # noqa: BLE001  (the queue must go on)
        log.exception("looking for a past stream failed")


def note(cfg, now: float) -> str:
    """One sentence for posting.pace when no clip can go out."""
    if not cfg.youtube.fill_from_past:
        return "Past streams do not start by themselves: that is switched off under Settings, Past streams."
    with vod._txn(cfg, write=False) as jobs:
        rows = list(jobs.values())
    run = next((j for j in rows if j.get("auto") and j.get("status") not in vod.FINISHED), None)
    if run:
        return f"Clipper is cutting a past stream{' of ' + run['streamer'] if run.get('streamer') else ''} to fill the gap."
    if len(_today(rows, now)) >= PER_DAY:
        return f"Clipper already used {PER_DAY} past streams in the last 24 hours, which is the limit."
    last = _last(cfg)
    if now - float(last.get("at") or 0) < RETRY_S:
        return f"Clipper found no past stream to use ({last.get('why')}) and looks again within 6 hours."
    return "Clipper looks for a past stream by itself."
