"""New finished videos of the user's own streamers and of big creators who do not stream (MrBeast and the ones the trend run finds for these viewers,
trends.py). The queue worker calls idle(); a new video that does well goes through the past-stream way (vod.py), and its clips through the same judge
and posting rules as any other. Those of the others have more rules: few a day, never two of one video close together, the first of a day ahead of the usual clips of streams and the other behind all of them, and an account stops with them when YouTube takes one down."""
from __future__ import annotations

import json
import logging
import statistics
import time

from . import accounts, audience, config as C, fill, growth, sources, trends, vod
from .platform_utils import file_lock

log = logging.getLogger("clipper.makers")

DAY = 86400.0
NEW_DAYS = 3
MIN_SECONDS = 180.0      # over this it is no Short
HOURS = 3
CLIPS = 3                # of one video, at most: more could not go out while they are new
OWN_CLIPS = 5            # of a video of an own streamer: they go out like the clips of a stream
VIDEOS_A_DAY = 2         # of others in all, and one of each creator
POSTS_A_DAY = 2          # on one account
ONE_A_DAY = "another clip of this video went out less than 24 hours ago"
FULL_DAY = f"{POSTS_A_DAY} clips from videos of big creators went out in 24 hours, which is the most"
WELL = 0.1               # does well: this share of the creator's usual views for each day it is old, at least for one day
LIST_DAYS = 8            # the trend run's list is used so long
MAX_LOOKUPS = 4
CHECK_S = 1800.0
API_S = 4 * CHECK_S - 60   # the feeds cost nothing, the way around them does: 8 units for 6 creators
PRIO = 3                 # behind everything else that makes clips
BLOCKED = 10             # so many countries make a block; fewer only when the viewers' own is one of them
BROKEN = "Clipper cannot read its own note about what YouTube took down, so no clips from videos of big creators go out."
_next = 0.0
_unsaved = {}             # {(file, account): stop} that could not be written, as with a full disk


def _file(cfg):
    return cfg.data_dir / "makers.json"


def _mem(cfg) -> dict:
    """{seen: {video: time}, stops: {account: see stop()}, api_at: when units were last spent on lists, quiet: {next, missing, of} = creators nobody could read, ok: ["clip account"] = taken down before the user started again, since: when that was}. {"broken": True} when the file is there
    but cannot be read: then nobody knows what was stopped, and nothing goes out."""
    try:
        mem = json.loads(_file(cfg).read_text(encoding="utf-8"))
        float(mem.get("since") or 0)
        if not isinstance(mem.get("seen", {}), dict) or not all({"vid", "name", "why", "at", "account", "channel"} <= {*x} for x in mem.get("stops", {}).values()):
            raise ValueError("not what Clipper wrote")
        return mem
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError) as e:
        log.warning("makers.json cannot be read: %s", str(e)[:150])
        return {"broken": True}


def _change(cfg, what) -> None:
    """Read, change and write in one go: the page, the queue and the accounts all write here. A file that cannot be read stays as it is until the user starts again."""
    with file_lock(cfg.data_dir / "makers.lock"):
        mem = _mem(cfg)
        if not mem.get("broken"):
            what(mem)
            C.write_json_atomic(_file(cfg), mem)


def _seeded(cfg) -> list[str]:
    rows = trends._read_json(trends._p(cfg, "seeded.json"), [])
    return [str(x) for x in rows] if isinstance(rows, list) else []


def _own(cfg) -> list[dict]:
    """The user's own YouTube streamers: clips from their new videos do better than clips from their past streams. channel_id is empty until the first look()."""
    ids = _mem(cfg).get("ids") or {}
    return [{"channel_id": s.handle if "/channel/" in s.url else ids.get(s.handle.lower()) or "", "handle": s.handle, "title": s.name_hint or s.handle, "lang": s.lang, "auto": False, "own": True, "key": s.key}
            for s in sources.parse_all(cfg) if s.platform == "youtube" and ("/@" in s.url or "/channel/" in s.url)]


def _numbers(cfg, now: float) -> None:
    """Look up the channel number of each own streamer once. Before that nobody knows if the user took this creator off."""
    new = {}
    for r in creators(cfg, now):
        if not r["channel_id"]:
            try:
                new[r["handle"].lower()] = trends.resolve_handle(r["handle"])
            except Exception as e:  # noqa: BLE001  (asked again with the next look)
                log.info("no channel number of %s: %s", r["handle"], str(e)[:100])
    if new:
        _change(cfg, lambda mem: mem.setdefault("ids", {}).update(new))


def guest(ai: dict) -> bool:
    """Is it a clip from a video of somebody the user does not follow? One of an own streamer counts like a clip of their streams."""
    return bool(ai.get("maker")) and not ai["maker"].get("own")


def creators(cfg, now: float | None = None) -> list[dict]:
    """[{channel_id, handle, title, lang, auto, own}]: the trendsetters on the list of channels, those of the last trend run for these viewers, then the own streamers."""
    now, seeded = now or time.time(), _seeded(cfg)
    rows = [{**r, "auto": False} for r in trends.load_watchlist(cfg) if r.get("setter")]
    if "trendsetters" not in seeded:            # no trend run yet
        rows += [{"channel_id": c, "handle": h, "title": h, "auto": False} for h, c in trends.SETTERS.items()]
    d = trends._setters_file(cfg)
    if isinstance(d, dict) and d.get("viewers") == audience.key(cfg) and now - float(d.get("at") or 0) < LIST_DAYS * DAY:
        rows += [r for r in d.get("rows") or [] if r.get("auto")]
    out = {}
    for r in rows:
        if r.get("channel_id") and (not r.get("auto") and "trendsetters" in seeded or f"off:{r['channel_id']}" not in seeded):
            out.setdefault(r["channel_id"], {k: r.get(k) or "" for k in ("channel_id", "handle", "title", "lang", "auto")})
    for r in _own(cfg):
        if r["channel_id"] in out or f"off:{r['channel_id']}" not in seeded:
            out[r["channel_id"] or r["handle"]] = r
    return list(out.values())


def remove(cfg, channel_id: str) -> None:
    """The user does not want this creator: also not when the trend run finds them again."""
    if not any(r["channel_id"] == channel_id for r in creators(cfg)):
        raise ValueError("This creator is not in the list any more.")
    if any(r["channel_id"] == channel_id for r in trends.load_watchlist(cfg)):
        trends.remove_watch(cfg, channel_id)
    seeded = _seeded(cfg)
    if f"off:{channel_id}" not in seeded:
        C.write_json_atomic(trends._p(cfg, "seeded.json"), [*seeded, f"off:{channel_id}"])
    withdraw(cfg, channel_id)


def withdraw(cfg, channel_id: str = "") -> None:
    """Take back what waits in the queue: of one creator, or everything when nothing may be made."""
    if not channel_id and not off(cfg):
        return
    mine = lambda jobs: [j for j in jobs.values() if (m := j.get("maker")) and j.get("status") == "queued" and channel_id in ("", m["id"])]      # noqa: E731
    with vod._txn(cfg, write=False) as jobs:
        if not mine(jobs):
            return
    with vod._txn(cfg) as jobs:
        for j in mine(jobs):
            j.update(cancel=True, status="cancelled", stage="Cancelled: videos of big creators are off", finished=time.time(), updated=time.time())


# ---------------------------------------------------------------- YouTube says no
def _posts(store, since: float) -> list[dict]:
    """The posts of such clips after `since`: [{clip_id, account_id, status, error, at, vid, id, name, gone, blocked}]"""
    rows = store._run("SELECT p.clip_id, p.account_id, p.status, p.error, p.features, COALESCE(p.posted_wall, p.created_wall) at, json_extract(c.ai_json,'$.maker') maker "
                      "FROM posts p JOIN clips c ON c.id=p.clip_id WHERE json_valid(c.ai_json) AND json_extract(c.ai_json,'$.maker') IS NOT NULL "
                      "AND COALESCE(p.posted_wall, p.created_wall)>? ORDER BY at", (since,), "all")
    out = []
    for r in rows:
        f = json.loads(r["features"] or "{}")
        out.append({**{k: r[k] for k in ("clip_id", "account_id", "status", "error", "at")}, **json.loads(r["maker"]), "gone": (f.get("gone") or {}).get("n", 0) > 1, "blocked": f.get("blocked") or ""})
    return out


def stop(cfg, acct: dict, maker: dict, why: str) -> None:
    """YouTube removed, blocked or refused a clip: this account posts no more of them. Only again() ends that."""
    if acct["id"] in (_mem(cfg).get("stops") or {}):
        return
    key = str(_file(cfg)), acct["id"]
    s = _unsaved.get(key) or {"vid": maker["vid"], "name": maker["name"], "why": why, "at": time.time(), "account": acct.get("name") or acct["id"], "channel": acct.get("remote_id") or ""}
    try:
        _change(cfg, lambda mem: mem.setdefault("stops", {}).setdefault(acct["id"], s))
        _unsaved.pop(key, None)
    except OSError as e:                        # it counts all the same, and the clips of the streamers go on
        log.warning("the stop of %s could not be written down: %s", acct["id"], e)
        _unsaved[key] = s


def _stops(cfg) -> dict:
    mem = _mem(cfg)
    return {**{a: s for (f, a), s in _unsaved.items() if f == str(_file(cfg)) and s["at"] > float(mem.get("since") or 0)}, **(mem.get("stops") or {})}


def _stop_of(cfg, acct: dict, stops: dict | None = None) -> dict | None:
    """The stop of this account, also when its channel was connected again under another id."""
    stops = _stops(cfg) if stops is None else stops
    return stops.get(acct["id"]) or next((s for s in stops.values() if s["channel"] and s["channel"] == acct.get("remote_id")), None)


def note(cfg, store) -> None:
    """Write down what YouTube removed or blocked, before a later answer looks different. A refusal is written down by posting.py at once.
    A video on a private or unlisted channel is not public anyway."""
    accts = {a["id"]: a for a in accounts.list(cfg, "youtube")}
    ok = _mem(cfg).get("ok") or []
    for p in _posts(store, 0):
        a = accts.get(p["account_id"])
        if a and f"{p['clip_id']} {a['id']}" not in ok and (p["blocked"] or p["gone"] and ((a.get("youtube") or {}).get("privacy") or cfg.youtube.privacy) == "public"):
            stop(cfg, a, p, "blocked" if p["blocked"] else "removed")


def _says(s: dict) -> str:
    return f"YouTube {s['why']} a clip from a video of {s['name']}, so {s['account']} posts no more clips from videos of big creators."


def watch(cfg, store) -> None:
    """After every reading of our numbers: keep a stop, and tell the phone once."""
    from . import notify
    note(cfg, store)
    withdraw(cfg)
    if _mem(cfg).get("broken"):
        notify.send(cfg, "run", "Videos of big creators: stopped", BROKEN + " Everything else goes on. You can start it again under Settings, Past streams.", phone=True, once="makers broken")
    for aid, s in _stops(cfg).items():
        if not s.get("told"):
            notify.send(cfg, "run", "Videos of big creators: stopped", _says(s) + " Everything else goes on. Look in YouTube Studio, under Content. You can start it again under Settings, Past streams.",
                        phone=True, once=f"makers {aid} {s['at']:.0f}")
            _change(cfg, lambda mem, aid=aid: (mem.get("stops") or {}).get(aid, {}).update(told=True))


def again(cfg, store) -> None:
    """The user starts it again: what YouTube took down before does not count any more. Every other post is watched as before."""
    ok = {f"{p['clip_id']} {p['account_id']}" for p in _posts(store, 0) if p["gone"] or p["blocked"]}
    with file_lock(cfg.data_dir / "makers.lock"):
        C.write_json_atomic(_file(cfg), {"seen": _mem(cfg).get("seen") or {}, "since": time.time(), "stops": {}, "ok": sorted(ok | {*(_mem(cfg).get("ok") or [])})})


def off(cfg) -> bool:
    """Nothing may be made: switched off, or stopped on every account that posts."""
    if not cfg.youtube.big_creators or _mem(cfg).get("broken"):
        return True
    stops = _stops(cfg)
    return bool(stops) and all(_stop_of(cfg, a, stops) for a in accounts.list(cfg) if a.get("enabled", True))


def _today(store, account_id: str, now: float) -> list[dict]:
    """The posts of clips of others on this account in the last 24 hours, also what waits, runs or is perhaps there."""
    return [p for p in _posts(store, now - DAY) if p["account_id"] == account_id and not p.get("own") and (p["status"] in ("posted", "posting", "queued") or p["status"] == "failed" and str(p["error"]).startswith("interrupted"))]


def turn(store, account_id: str, now: float) -> bool:
    """May one of them go ahead of the usual clips of streams? One a day: on days with many stream clips none would ever go out."""
    return not _today(store, account_id, now)


def waits(cfg, store, acct: dict, clip: dict, now: float) -> str:
    """Why a clip of a big creator's video cannot go out by itself now, "" = it can. Its own post does not count: it is also asked right before the upload."""
    if not cfg.youtube.big_creators:
        return "clips from videos of big creators are switched off"
    note(cfg, store)
    if _mem(cfg).get("broken"):
        return BROKEN.rstrip(".")
    if s := _stop_of(cfg, acct):
        return _says(s).rstrip(".")
    ai = json.loads(clip["ai_json"])
    if ai.get("layout") == "crop":
        return "there was no gameplay for the lower part, so most of the picture is cut off: look at it first"
    mine = [p for p in _posts(store, now - 30 * DAY) if p["account_id"] == acct["id"] and p["clip_id"] != clip["id"]]
    read = (store._run("SELECT MAX(read_wall) t FROM results", (), "one") or {"t": 0})["t"] or 0
    if acct["platform"] == "youtube" and time.time() - read > DAY and any(p["status"] == "posted" and p["at"] < now - DAY for p in mine):
        return "Clipper could not read your channel for 24 hours, so it does not know if YouTube took one of these clips down"
    if not guest(ai):
        return ""
    last = [p for p in _today(store, acct["id"], now) if p["clip_id"] != clip["id"]]
    if any(p["vid"] == ai["maker"]["vid"] for p in last):
        return ONE_A_DAY
    return FULL_DAY if len(last) >= POSTS_A_DAY else ""


# ---------------------------------------------------------------- finding a video
def _news(feed: dict, seen: dict, now: float) -> list[tuple[float, str]]:
    """[(how well it does, video)] of the new long videos in a channel's feed, 1 = as well as it has to."""
    long = [e for e in feed["entries"] if not e["is_short"]]
    out = []
    for e in long:
        age = (now - (trends.parse_ts(e["published"]) or 0)) / DAY
        old = [x["views"] for x in long if x is not e and (now - (trends.parse_ts(x["published"]) or now)) / DAY > NEW_DAYS]
        if 0 <= age <= NEW_DAYS and e["video_id"] not in seen and old:
            well = e["views"] / max(1.0, WELL * max(1.0, age) * statistics.median(old))
            if well >= 1:
                out.append((well, e["video_id"]))
    return out


def look(cfg, store, now: float | None = None) -> str | None:
    """Queue one new video when there is one and every limit allows it. Returns the job id."""
    now = now or time.time()
    if off(cfg):
        return None

    def room(jobs):
        """May this creator have a video now? None = nobody."""
        today = [j["maker"] for j in jobs.values() if j.get("maker") and (j.get("created") or 0) > now - DAY]
        used, full = {m["id"] for m in today}, sum(not m.get("own") for m in today) >= VIDEOS_A_DAY
        return None if any(j.get("status") not in vod.FINISHED for j in jobs.values()) else lambda r: r["channel_id"] not in used and (r.get("own") or not full)
    with vod._txn(cfg, write=False) as jobs:
        free, known = room(jobs), {j.get("vid") for j in jobs.values()}
    if not free:
        return None
    _numbers(cfg, now)
    mem, new, found = _mem(cfg), {}, []
    seen, rows = mem.get("seen") or {}, [r for r in creators(cfg, now) if r["channel_id"] and free(r)]
    key, bud = trends.api_key(cfg), trends.Budget(cfg, "creators")
    turn = bool(key) and now - float(mem.get("api_at") or 0) >= API_S
    got = trends._feeds([dict(r) for r in rows], bud, key if turn else "", {})
    missing = [r["title"] or r["handle"] for r, feed, _e in got if not feed]

    def write(mem):
        if bud.used > bud.start_used:
            mem["api_at"] = now
        if not missing:
            mem.pop("quiet", None)
        elif turn or not key or mem.get("quiet"):           # else the key is asked again soon, and it answered last time
            mem["quiet"] = {"next": now + CHECK_S, "missing": len(missing), "of": len(rows)}
    _change(cfg, write)
    if missing:
        log.info("no list of videos of %s%s", ", ".join(missing), "" if turn else " (the YouTube key is asked every 2 hours)" if key else " (no YouTube key)")
    for r, feed, _e in got:
        if feed:
            found += [(well, vid, r) for well, vid in _news(feed, {**seen, **dict.fromkeys(known)}, now)]
    hit, follow = None, growth.follows(store, now, audience.key(cfg))
    for _well, vid, r in sorted(found, key=lambda x: (x[2].get("key") not in follow, not x[2].get("own"), -x[0]))[:MAX_LOOKUPS]:
        info = vod.parse_vod_url(f"https://www.youtube.com/watch?v={vid}")
        try:
            m = vod.resolve_meta(info)
            if m.get("closed"):                 # for members, with an age limit, private
                raise ValueError(m["closed"])
        except Exception as e:  # noqa: BLE001  (one video never holds up the others)
            log.info("video %s of %s not used now: %s", vid, r["title"], str(e)[:150])
            if isinstance(e, ValueError) and "live or upcoming" not in str(e) and "not a bot" not in str(e):         # those, and no network, pass
                new[vid] = now
            continue
        new[vid] = now
        if m.get("uploaded") and float(m["duration"]) > MIN_SECONDS and m.get("channel_id") == r["channel_id"]:
            hit = r, info, m
            break
    if new:
        _change(cfg, lambda mem: mem.update(seen={v: t for v, t in {**(mem.get("seen") or {}), **new}.items() if t > now - 2 * NEW_DAYS * DAY}))
    if not hit:
        return None
    r, info, m = hit
    name = m.get("streamer") or r["title"] or r["handle"]
    with vod._txn(cfg) as jobs:                 # asked again: the page or another process may have added something
        if not (free := room(jobs)) or not free(r) or any(j.get("vid") == info["vid"] for j in jobs.values()):
            return None
        jid = vod.add_job(jobs, viewers=audience.mark(cfg), url=info["url"], input_url=info["url"], platform="youtube", vid=info["vid"], name=None, lang=r["lang"] or None,
                          niche=None, start=0.0, end=min(HOURS * 3600.0, float(m["duration"])), max_clips=OWN_CLIPS if r.get("own") else CLIPS, streamer=name, title=m.get("title") or "",
                          prio=PRIO, maker={"id": r["channel_id"], "vid": info["vid"], "name": name, **({"own": True} if r.get("own") else {})})
    log.info("new video %s of %s queued as %s", info["vid"], name, jid)
    return jid


def idle(cfg, store) -> None:
    global _next
    if time.monotonic() < _next:
        return
    _next = time.monotonic() + CHECK_S
    try:
        if not fill.look(cfg, store):           # a past stream of the user's own streamers goes first
            look(cfg, store)
    except Exception:  # noqa: BLE001  (the queue must go on)
        log.exception("looking for new videos of big creators failed")


def view(cfg, store) -> dict:
    """For Settings, Past streams."""
    from . import notify
    note(cfg, store)
    q = _mem(cfg).get("quiet") or {}
    quiet = f"YouTube does not answer right now for {q['missing']} of {q['of']} creators, next try at {notify.clock(cfg, q['next'])}." if q.get("next", 0) > time.time() else ""
    return {"quiet": quiet, "on": bool(cfg.youtube.big_creators), "stopped": [BROKEN] if _mem(cfg).get("broken") else [_says(s) for s in _stops(cfg).values()], "rows": [r for r in creators(cfg) if r["channel_id"]]}


def credit(cfg, meta: dict) -> str:
    """The lines under the description: whose video it is and where the whole one is."""
    from . import gameplay
    h = meta.get("handle") or ""
    at = "@" + h if cfg.youtube.mention_channels and trends.HANDLE_RE.match(h) and not h.startswith("UC") else gameplay._plain(meta.get("streamer") or h, 100)
    return f"From: {at}\nFull video: https://youtu.be/{meta['vid']}"
