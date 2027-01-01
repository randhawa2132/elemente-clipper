"""Automatic streamers: Clipper fills the free places on the watch list with streamers of the niche and takes out weak ones.
The queue worker calls idle(); the page uses find(), view() and change().

A channel is added only when every check says yes: popular in the niche this week, the streamer's own channel, live in the last
14 days, right kind of stream, right language in real speech. "Not sure" is a no. What the user added (no by = "auto" in
streams.json) is never deleted, only switched off; a star is never touched.
State: data/scout-<setup>.json. streams.json and this file change under the same lock (config.edit_streams)."""
from __future__ import annotations

import contextlib
import json
import logging
import re
import statistics
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import audience, captions, config as C, languages, names, niches, sources, trends, ytproxy
from .platform_utils import LockBusy, file_lock, popen_kwargs
from .trends import ApiError, BudgetExceeded

log = logging.getLogger("clipper.scout")

DAY = 86400.0
MAX, MIN = 8, 4                  # watched channels: each one costs 50 to 150 MB of memory
PER_WEEK = 2                     # changes after the first selection
FIRST_DAYS = 3                   # the first selection may take this long (daily limits)
LIVE_DAYS, GONE_DAYS = 14, 21      # to be chosen; without a usable clip until taken out
MIN_STREAM_S = 1800              # shorter ones may be premieres
MIN_FANS = 100_000
MIN_CHANNELS = 2                 # channels with a popular Short about somebody; one could be a single viral video
LOOK_AT = 15                     # most popular names examined in one run
SAMPLE_S, MIN_WORDS = 30, 8
SPEECH_DAY, SPEECH_WEEK = 720, 2400              # seconds of speech that may be sent for this
JUDGE_AFTER, HOLD_DAYS, POST_DAYS = 14, 30, 60
STREAM_GAP = 8 * 3600            # clips further apart are from different streams
MIN_POSTS, MIN_OTHERS, WEAK_RATIO, WEAK_SHARE = 20, 5, 0.5, 0.75
AGAIN = {"language": 60, "clips": 60, "removed": 60, "kind": 30, "unsure": 14, "live": 7, "sound": 1, "id": 1}     # days until a name is examined again
CHECK_S = 60.0
_next = 0.0

_NO_CLIPS = re.compile(r"\b(?:do not|don['’]?t|never|no|not allowed to)\b[^.\n]{0,25}\b(?:clip|clipping|re-?upload\w*|repost\w*)\b", re.I)
_FORBID, _CUT = r"\b(?:proibid|prohibid|interdi|verboten|vietat|dilarang)\w*", r"\b(?:clip|cort|re-?up|repost)\w*"          # the other languages of languages.py
_NO_CLIPS = re.compile(rf"{_NO_CLIPS.pattern}|{_FORBID}[^.\n]{{0,30}}{_CUT}|{_CUT}[^.\n]{{0,30}}{_FORBID}", re.I)
_FAN = re.compile(r"\b(?:re)?cortes?\b|extraits|best\W?of\b|spezzoni|cuplikan|potongan|fan|clip|edit|short|highlight|moment|unofficial|parody|tribute|archive|vods?\b", re.I)
_FAN_TEXT = re.compile(r"\bfan[\s-]?(?:page|channel|made|account|club)|\bunofficial|\bnot (?:the |an? )?official|\bnot affiliated|\bclips? (?:channel|page|of|from)\b|\bcredits? (?:goes )?to\b", re.I)
_AROUND = (names._AROUND | {"esports", "hindi", "india", "op"}) - {"parody", "show"}


KINDS = {"gaming": {"20"}, "irl": {"22", "24"}, "comedy": {"23", "24"}, "talk": {"22", "24", "25", "27"}}       # what the viewers like -> YouTube categories


def _kinds(aud: dict) -> set[str]:
    return set().union(*(KINDS.get(x, set()) for x in aud["likes"])) or set().union(*KINDS.values())


class Later(Exception):
    """This cannot be found out now (a limit, the speech service does not answer, switched off): decide nothing, stop."""


class NoSound(Exception):
    """The sound of this one stream cannot be fetched. The others may work."""


# ---------------------------------------------------------------- state
def _file(cfg) -> Path:
    return Path(cfg.data_dir) / f"scout-{audience.key(cfg)}.json"          # another setup is a new selection


def _load(cfg) -> dict:
    """Read from the second copy when the file is damaged or missing: without it, who the user removed would come back."""
    f, d = _file(cfg), None
    for p in (f, f.with_suffix(".bak")):
        with contextlib.suppress(OSError, ValueError):
            if isinstance(d := json.loads(p.read_text(encoding="utf-8")), dict):
                break
        d = None
    if d is None and f.exists():
        raise ValueError(f"Clipper cannot read its notes about streamers. Delete the file {f.name} in the data folder to start over.")
    return {"since": {}, "seen": {}, "refused": [], "speech": [], "log": [], "pending": [], **(d or {})}


def _settle(rows: list[dict], st: dict) -> None:
    """Changes are noted before streams.json is written. After a crash in between, only those that arrived count."""
    by = {C.entry_key(r): r for r in rows}
    for p in st["pending"]:
        r = by.get(p["key"])
        if (r is None) if p["kind"] == "removed" else r is not None and r.get("off_at" if p["kind"] == "off" else "added") == p["at"]:
            st["log"].append(p)
    st["pending"] = []


@contextlib.contextmanager
def _edit(cfg):
    """(rows of streams.json, state) for one change; both are written at the end, or neither when the block raises."""
    with C.edit_streams(cfg) as rows:
        st = _load(cfg)
        before = json.dumps(st)
        _settle(rows, st)
        yield rows, st
        st["log"] = [x for x in st["log"] if x["at"] > time.time() - 30 * DAY]
        if json.dumps(st) != before:
            C.write_json_atomic(_file(cfg), st)
            C.write_json_atomic(_file(cfg).with_suffix(".bak"), st)


def _on(rows) -> list[dict]:
    return [r for r in rows if r.get("enabled", True)]


def _auto(r: dict) -> bool:
    return r.get("by") == "auto"


def _handle(r: dict) -> str:
    try:
        return sources.parse_source(r["url"]).handle
    except ValueError:
        return ""


def _title(r: dict) -> str:
    return r.get("name") or _handle(r) or r["url"]


def reason(channels: int, live: int, lang: str, now: float) -> str:
    """Why somebody was chosen. With the date, because it stays on the page for weeks."""
    t = datetime.fromtimestamp(now, timezone.utc)
    n = f"{channels} channel{'s' if channels != 1 else ''} had a popular Short about them in the week before {t:%B} {t.day}. " if channels else ""
    return n + f"Live {live} time{'s' if live != 1 else ''} in {LIVE_DAYS} days. Speaks {audience.said([lang])}."


def _flat(s) -> str:
    return re.sub(r"[\W_]+", "", str(s or "").lower())


def _ids(row: dict) -> set[str]:
    """Everything a row can be recognised by: name (the user may change it), the name it was chosen for, handle, channel id."""
    return {_flat(x) for x in (row.get("name"), row.get("person"), _handle(row), row.get("channel_id"))} - {""}


def _known(rows, name: str, e: dict | None = None, ch: dict | None = None) -> bool:
    """Is this person in `rows`, on whatever channel or site? Everyday names count: leaving somebody out does no harm."""
    me = {name}
    if e:
        me |= {*e["spellings"], *e["heard"], *e["short"], e["handle"], e["channel_id"]}
    if ch:
        me |= {ch["id"], ch["handle"], ch["title"]}
    me = {_flat(x) for x in me} - {""}
    return any(me & _ids(r) for r in rows)


def _recording(cfg, key: str, live: set[str], since: float = 30) -> bool:
    """status.json is up to 15 s old, the files of a recording are not."""
    for f in (Path(cfg.data_dir) / "sessions" / key).glob("*/*"):
        with contextlib.suppress(OSError):
            if f.stat().st_mtime > time.time() - since:
                return True
    return key in live


def _status(cfg) -> tuple[bool, set[str], bool]:
    """(is the watcher running, streams being recorded, moments waiting to be cut), from data/status.json."""
    try:
        s = json.loads((Path(cfg.data_dir) / "status.json").read_text(encoding="utf-8"))
        if time.time() - float(s.get("updated") or 0) < 60:
            return True, {x["key"] for x in s.get("live") or []}, bool(s.get("queue") or s.get("busy_workers"))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return False, set(), False


# ---------------------------------------------------------------- YouTube
@contextlib.contextmanager
def _reading():
    """An answer in a form we do not know is no answer: it must not decide anything."""
    try:
        yield
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        raise ApiError(f"YouTube's answer could not be read: {err!r}") from err


@_reading()
def _channels(bud, key: str, **by) -> list[dict]:
    d = bud.api(key, "channels", {"part": "snippet,statistics", "maxResults": 50, **by}, 1)
    out = []
    for it in d.get("items") or []:
        sn, stat = it.get("snippet") or {}, it.get("statistics") or {}
        h = str(sn.get("customUrl") or "").lstrip("@")
        if trends.CHANNEL_ID_RE.match(it.get("id") or ""):
            out.append({"id": it["id"], "title": trends.clean(sn.get("title"), 60), "handle": h if trends.HANDLE_RE.match(h) else "",
                        "fans": int(stat.get("subscriberCount") or 0), "text": str(sn.get("description") or "")[:3000], "country": str(sn.get("country") or "").upper()})
    return out


@_reading()
def _search(bud, key: str, q: str) -> list[dict]:
    d = bud.api(key, "search", {"part": "snippet", "type": "channel", "q": q, "maxResults": 10}, 100)
    ids = [i["id"]["channelId"] for i in d.get("items") or [] if (i.get("id") or {}).get("channelId")]
    got = {c["id"]: c for c in _channels(bud, key, id=",".join(ids))} if ids else {}
    return [got[i] for i in ids if i in got]            # in the order of the search


def _url(ch: dict) -> str:
    return "https://www.youtube.com/" + ("@" + ch["handle"] if ch["handle"] else "channel/" + ch["id"])


def _own(name: str, e: dict, ch: dict) -> bool:
    """Is this channel, named by the person's checked one, their own too? The title is the name and nothing else, and nothing about it says fan or clip page."""
    rx = niches.phrase_rx(e["spellings"])
    if not rx.search(ch["title"]) or ch["fans"] < MIN_FANS or _FAN_TEXT.search(ch["text"]):
        return False
    h = _flat(ch["handle"])
    for s in filter(None, map(_flat, e["spellings"])):
        h = h.replace(s, "")
    return not _FAN.search(h) and all(w in _AROUND for w in re.findall(r"[^\W_]+", rx.sub(" ", ch["title"]).lower()))


def _find_own(name: str, e: dict, bud, key: str):
    """The person's channels that can be proven: the checked id of the name list, then the channels that one names itself, in its
    text or on its page (a second channel for streams). A name, a handle or a badge proves nothing: fans have those too."""
    if not e["channel_id"]:
        return
    main = _channels(bud, key, id=e["channel_id"])
    if not main:
        raise ApiError("YouTube did not return the checked channel")
    yield from main
    for m in main[:1]:
        with _reading():
            d = bud.api(key, "channelSections", {"part": "contentDetails", "channelId": m["id"]}, 1)
            ids = {i for x in d.get("items") or [] for i in (x.get("contentDetails") or {}).get("channels") or []} | set(re.findall(r"channel/(UC[\w-]{22})", m["text"]))
        more = _channels(bud, key, id=",".join(sorted(ids)[:50])) if ids else []
        for h in list(dict.fromkeys(re.findall(r"(?<![\w.])@([\w.-]{3,60})", m["text"])))[:5]:
            more += _channels(bud, key, forHandle="@" + h.rstrip("."))
        yield from (c for c in more if c["id"] != m["id"] and _own(name, e, c))


@_reading()
def _streams(bud, key: str, cid: str, now: float) -> list[dict]:
    """Finished live streams of the last LIVE_DAYS among the newest 50 uploads, newest first."""
    d = bud.api(key, "playlistItems", {"part": "contentDetails", "playlistId": "UU" + cid[2:], "maxResults": 50}, 1)
    ids = [i["contentDetails"]["videoId"] for i in d.get("items") or []]
    d = bud.api(key, "videos", {"part": "snippet,contentDetails,statistics,liveStreamingDetails", "id": ",".join(ids), "maxResults": 50}, 1) if ids else {}
    if not d.get("items"):              # these channels have uploads: an empty answer is a fault, not "never live"
        raise ApiError("YouTube returned no uploads")
    out = []
    for it in d.get("items") or []:
        sn, live = it["snippet"], it.get("liveStreamingDetails") or {}
        at = trends.parse_ts(live.get("actualStartTime"))
        dur = trends.parse_iso_duration((it.get("contentDetails") or {}).get("duration")) or 0
        if at and live.get("actualEndTime") and at >= now - LIVE_DAYS * DAY and dur >= MIN_STREAM_S:
            out.append({"id": it["id"], "at": at, "dur": dur, "views": int((it.get("statistics") or {}).get("viewCount") or 0),
                        "kind": str(sn.get("categoryId") or ""), "lang": str(sn.get("defaultAudioLanguage") or "").split("-")[0].lower()})
    return sorted(out, key=lambda s: -s["at"])


def twitch(handle: str, now: float) -> list[dict]:
    """The same for a Twitch channel: its past broadcasts, from the public page. Costs no YouTube quota."""
    yt = C.find_bin("yt-dlp")
    if not yt or not re.fullmatch(r"\w{3,25}", handle, re.A):
        return []
    r = subprocess.run([yt, "--ignore-config", "--no-warnings", "--flat-playlist", "-J", "--playlist-end", "30", f"https://www.twitch.tv/{handle}/videos?filter=archives&sort=time"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, **popen_kwargs())
    out = []
    with contextlib.suppress(ValueError):
        for v in (json.loads(r.stdout or "{}") or {}).get("entries") or []:
            at = re.search(r"_(\d{10})/", str(v.get("thumbnail")))         # the start stands only in the address of the picture; a stream that still runs has none
            if at and now - LIVE_DAYS * DAY <= int(at[1]) <= now and (v.get("duration") or 0) >= MIN_STREAM_S and str(v.get("url")).startswith("https://www.twitch.tv/videos/"):
                out.append({"id": v["url"], "at": float(at[1]), "dur": float(v["duration"]), "views": int(v.get("view_count") or 0), "kind": "", "lang": ""})
    return sorted(out, key=lambda s: -s["at"])


# ---------------------------------------------------------------- the language they speak, from real speech
def sample(vid: str, at: float, wav: Path) -> None:
    """SAMPLE_S seconds of the sound of a finished stream as 16 kHz mono. vid = a YouTube video, or the address of a Twitch one."""
    yt, ff = C.find_bin("yt-dlp"), C.find_bin("ffmpeg")
    if not yt or not ff:
        raise RuntimeError("yt-dlp or ffmpeg is missing")
    kw = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 120, **popen_kwargs()}
    r = subprocess.run([yt, "--ignore-config", *sources.yt_ytdlp_args(), "--no-warnings", "--no-playlist", "-f", "ba[protocol^=m3u8]/ba/b", "-g",
                        vid if vid.startswith("https://") else f"https://www.youtube.com/watch?v={vid}"], **kw)          # m3u8 first: YouTube refuses most of the others (403), as in vod.YTDLP_FMT
    link = next((x for x in r.stdout.split() if x.startswith("https://")), "")
    if r.returncode or not link:
        raise RuntimeError("no sound: " + (r.stderr or "no answer").strip()[-200:])
    r = subprocess.run([ff, "-v", "error", "-y", *([] if vid.startswith("https://") else ["-http_proxy", ytproxy.proxy_url()]), "-ss", str(int(at)), "-i", link, "-t", str(SAMPLE_S), "-vn", "-ac", "1", "-ar", "16000", str(wav)], **kw)
    if r.returncode or not wav.exists():
        raise RuntimeError("no sound: " + r.stderr.replace(link, "<link>").strip()[-200:])


def listen(cfg, wav: Path) -> dict:
    """{"lang", "sure", "words"} without naming a language first. No "lang" = the service gave no answer."""
    info: dict = {}
    words = captions._transcribe(wav, cfg.captions, wav.parent, "auto", 120, info)       # not transcribe(): that also rewrites Hindi, with AI
    return {**info, "words": len(words), "punjabi": languages.punjabi_or_hindi(w[0] for w in info.get("raw") or words)}


def _book_speech(cfg) -> None:
    """Count one sample before it is sent, so a crash never makes it free."""
    now = time.time()
    with _edit(cfg) as (_rows, st):
        st["speech"] = [x for x in st["speech"] if x > now - 7 * DAY]
        if (len(st["speech"]) + 1) * SAMPLE_S > SPEECH_WEEK or (sum(x > now - DAY for x in st["speech"]) + 1) * SAMPLE_S > SPEECH_DAY:
            raise Later("speech limit reached")
        st["speech"].append(now)


def _sure(aud: dict, heard: dict) -> bool:
    """Does this answer prove a language? Not when we named it ourselves (told), and Urdu may be Hindi: they sound alike."""
    lang = heard.get("lang")
    return bool(lang) and not heard.get("told") and float(heard.get("sure") or 0) >= audience.SURE and not (lang == "ur" and "hi" in aud["hears"] and lang not in aud["hears"])


def spoken(cfg, aud: dict, streams: list[dict], sampler, transcriber, go=lambda: True, book=None) -> tuple[str, str]:
    """("yes" | "no" | "unsure", language): three samples of the newest stream, and one more stream when they do not settle it.
    go() is asked before every sample. book(cfg) counts a sample and raises at the limit."""
    fine, silent = aud["hears"], None
    for s in streams[:2]:
        good, bad = [], []
        for part in (0.25, 0.5, 0.75):
            if not go():
                raise Later("switched off")
            with tempfile.TemporaryDirectory(prefix="scout-") as d:
                wav = Path(d) / "a.wav"
                try:
                    sampler(s["id"], s["dur"] * part, wav)
                except Exception as err:  # noqa: BLE001  (whatever went wrong there says nothing about the language)
                    silent = NoSound(f"{s['id']}: {str(err)[:200]}")
                    break
                (book or _book_speech)(cfg)
                heard = transcriber(cfg, wav)
            if "lang" not in heard:
                raise Later("no transcript")
            if "pa" in fine and heard["lang"] == "hi" and heard.get("punjabi", 0) > 0:          # written in Hindi letters, but Punjabi
                heard = {**heard, "lang": "pa"}
            if heard["words"] >= MIN_WORDS and _sure(aud, heard):
                (good if heard["lang"] in fine else bad).append(heard["lang"])
            if len(good) == 2:
                return "yes", aud["audio"] if aud["audio"] in good else good[0]
            if len(bad) == 2:
                return "no", bad[0]
    if silent:
        raise silent                    # one refusal is not the end: the other stream was tried too
    return "unsure", ""


# ---------------------------------------------------------------- who is weak
def _key(clip: dict) -> str:
    return str(clip.get("stream_key") or clip.get("channel") or "").removeprefix("vod-")


def _usable(clips: list[dict], now: float) -> dict[str, int]:
    """{stream key: clips of the last GONE_DAYS that are good enough to be posted}"""
    out: dict[str, int] = {}
    for c in clips:
        if (c.get("created_wall") or 0) > now - GONE_DAYS * DAY and c.get("status") in ("pending", "uploading", "uploaded") and (c.get("score") or 0) >= 5:
            out[_key(c)] = out.get(_key(c), 0) + 1
    return out


@_reading()
def _few_views(clips, bud, key: str, now: float) -> dict[str, str]:
    """{stream key: why} for streamers whose posts do clearly worse than our other posts of the same age on the same channel."""
    from .growth import FIXED                   # clips from before began with a frozen picture
    of = {c["video_id"]: _key(c) for c in clips if trends.VIDEO_ID_RE.match(c.get("video_id") or "") and (c.get("uploaded_wall") or 0) > now - POST_DAYS * DAY and (c.get("created_wall") or 0) >= FIXED}
    groups: dict[tuple, list] = {}
    for vid, m in trends._api_enrich(bud, key, list(of)).items():
        age = (now - (trends.parse_ts(m["published"]) or now)) / DAY
        if 2 <= age <= POST_DAYS:
            groups.setdefault((m["channel_id"], age >= 7, age >= 21), []).append((of[vid], m["views"]))
    ratios: dict[str, list[float]] = {}
    for posts in groups.values():
        for k, v in posts:
            others = [x for o, x in posts if o != k]
            if len(others) >= MIN_OTHERS and (mid := statistics.median(others)) > 0:
                ratios.setdefault(k, []).append(v / mid)
    out = {}
    for k, r in ratios.items():
        half = sum(x < WEAK_RATIO for x in r)
        if len(r) >= MIN_POSTS and statistics.median(r) < WEAK_RATIO and sum(x < 1 for x in r) >= WEAK_SHARE * len(r):
            out[k] = f"{half} of {len(r)} videos got less than half the views of your other videos of the same age."
    return out


def _wrong_language(aud: dict, clips: list[dict]) -> str:
    """From the transcripts of clips we made anyway, so this check is free. One evening with a guest is not enough: more than half
    of the last 10 clips, from 2 streams. Urdu counts as Hindi (_sure)."""
    bad, streams, before = [], set(), 0.0
    last = sorted(clips, key=lambda c: c.get("created_wall") or 0)[-10:]
    for c in last:
        at = c.get("created_wall") or 0
        live = live if before and at - before < STREAM_GAP else at      # the time of the first clip stands for the stream
        before = at
        try:
            h = (json.loads(c.get("ai_json") or "{}") or {}).get("heard") or {}
        except (ValueError, AttributeError):
            continue
        if _sure(aud, h) and h["lang"] not in aud["hears"]:
            bad.append(h["lang"])
            streams.add(c.get("vod_job") or live)
    if len(last) < 10 or len(bad) * 2 <= len(last) or len(streams) < 2:
        return ""
    top = statistics.mode(bad)
    return f"{len(bad)} of the last {len(last)} clips are not in {audience.said(aud['hears'])}. Most of those are in {audience.said([top])}."


def _weak(cfg, store, rows, st, bud, key: str, now: float) -> list[tuple[int, dict, str]]:
    """[(order, row, why)], surest first. Only rows that may be touched, only with enough evidence."""
    aud, clips, out = audience.current(cfg), store.list(), []
    from . import levels
    usable = _usable(clips, now)
    paused = {k for r in levels._rows(store, "state='kept' AND level=4") if r["aud"] == aud["id"] for k in r["detail"].get("pause") or []}       # not while it is only tried
    judged = [(r, C.entry_key(r)) for r in _on(rows) if not r.get("star") and (r.get("keep_until") or 0) < now]
    old = {k for _r, k in judged if st["since"].get(k, now) < now - JUDGE_AFTER * DAY}
    views = _few_views(clips, bud, key, now) if old else {}
    for r, k in judged:
        since = st["since"].get(k, now)
        mine = [c for c in clips if _key(c) == k and (c.get("created_wall") or 0) > since]
        if k in paused:                 # nothing of them goes out, so the place is for somebody new
            out.append((0, r, "Paused, because their clips brought the fewest views."))
        elif why := _wrong_language(aud, mine):
            out.append((0, r, why))
        elif k not in old:
            continue
        elif since < now - GONE_DAYS * DAY and not usable.get(k) and sum(usable.values()) >= 3:       # the others had clips, so Clipper was working
            out.append((1, r, f"No usable clip in the last {GONE_DAYS} days."))
        elif k in views:
            out.append((2, r, views[k]))
    return sorted(out, key=lambda x: (x[0], not _auto(x[1])))


def _row_channel(row: dict, bud, key: str) -> str:
    if row.get("channel_id"):
        return row["channel_id"]
    h = _handle(row)
    if "youtube.com/" not in row["url"]:
        return ""
    if trends.CHANNEL_ID_RE.match(h):
        return h
    if "/@" not in row["url"]:
        return ""
    if not (got := _channels(bud, key, forHandle="@" + h)):
        raise ApiError(f"YouTube did not return the channel @{h}")
    return got[0]["id"]


def _follow(cfg, bud, key: str) -> None:
    """A channel can change its handle. Its id stays, so the link in the list is set right."""
    ids = [r["channel_id"] for r in _on(C.read_stream_entries(cfg)[0]) if r.get("channel_id") and "youtube.com/@" in r["url"]]
    now = {c["id"]: c for c in _channels(bud, key, id=",".join(ids[:50])) if c["handle"]} if ids else {}
    live = _status(cfg)[1]
    with _edit(cfg) as (rows, _st):
        for r in rows:
            c = now.get(r.get("channel_id"))
            if (not c or "youtube.com/@" not in r["url"] or _handle(r).lower() == c["handle"].lower() or _recording(cfg, C.entry_key(r), live)
                    or C.entry_key({"url": _url(c)}) in map(C.entry_key, rows)):
                continue
            log.info("%s is now %s", r["url"], _url(c))
            r["url"] = _url(c)


# ---------------------------------------------------------------- one run
def popular(cfg, aud: dict) -> list[tuple[str, dict, int]]:
    """[(name, entry, number of channels that had a popular Short about them this week)], most first."""
    known = {n: e for n, e in names.load(cfg, niches.get(cfg, aud["id"])).items() if e["kind"] in names._PEOPLE}
    rx = {n: niches.phrase_rx(e["spellings"]) for n, e in known.items()}
    who: dict[str, set] = {}
    for _at, items in trends.snapshots(cfg, 7):
        for i in items:
            if i.get("is_short") and (i.get("views") or 0) >= trends.WIN_VIEWS:
                for n, r in rx.items():
                    if r.search(i.get("title") or ""):
                        who.setdefault(n, set()).add(i.get("channel_id") or i.get("channel_title"))
    return sorted(((n, known[n], len(c)) for n, c in who.items() if len(c) >= MIN_CHANNELS), key=lambda x: (-x[2], x[0]))


def _left(st: dict, now: float) -> int:
    """Changes that are still allowed this week. The first selection and what the user caused do not count."""
    return max(0, PER_WEEK - sum(x["at"] > now - 7 * DAY and x.get("by") == "auto" for x in st["log"]))


def _note(st: dict, kind: str, row: dict, why: str, now: float, by: str = "auto") -> None:
    st["pending"].append({"at": now, "kind": kind, "key": C.entry_key(row), "name": _title(row), "why": why, "by": by})


def _refuse(st: dict, row: dict, **until) -> None:
    """Remember who went, by everything that identifies them: the name alone can be changed on the page."""
    st["refused"] = [*st["refused"], {**{k: row[k] for k in ("url", "name", "person", "channel_id") if row.get(k)}, **until}][-200:]


def _take_out(rows: list[dict], st: dict, row: dict, why: str, now: float, by: str = "auto") -> None:
    """An automatic one is removed, one of the user's is switched off."""
    if _auto(row):
        rows.remove(row)
        _refuse(st, row, until=now + AGAIN["removed"] * DAY)
    else:
        row.update(enabled=False, off_at=now, off_why=why)
    _note(st, "removed" if _auto(row) else "off", row, why, now, by)
    log.info("streamer %s taken out: %s", _title(row), why)


def _drop_weak(cfg, store, rows, st, bud, key: str, now: float) -> None:
    if len(_on(rows)) <= MIN or not _left(st, now):
        return
    for _n, r, why in _weak(cfg, store, rows, st, bud, key, now):
        k = C.entry_key(r)
        running, live, cutting = _status(cfg)
        if not running or cutting:
            raise Later("clips are being cut")
        if _recording(cfg, k, live):
            continue
        with _edit(cfg) as (fresh, st2):
            row = next((x for x in fresh if C.entry_key(x) == k), None)
            if row == r and cfg.scout.enabled and len(_on(fresh)) > MIN and _left(st2, now):       # unchanged while we looked
                _take_out(fresh, st2, row, why, now)
        return                              # one at a time: the second change of the week can fill the place


def _reject(cfg, name: str, kind: str, why: str, now: float) -> None:
    log.info("%s not added: %s", name, why)
    with _edit(cfg) as (_rows, st):
        st["seen"][name] = {"until": now + AGAIN[kind] * DAY, "why": why, "kind": kind}


def _examine(aud, name: str, e: dict, taken: list[dict], bud, key: str, now: float) -> dict | tuple | None:
    """What spoken() needs, or (kind, why not), or None: we have them already."""
    no = ("id", "Clipper does not know for certain which channel is theirs. To follow them, paste the link of their channel above.")
    for ch in _find_own(name, e, bud, key):
        if _known(taken, name, e, ch):
            return None
        if _NO_CLIPS.search(ch["text"]):
            return "clips", "The channel says it does not want clips."
        live = _streams(bud, key, ch["id"], now)
        if not live:
            no = ("live", f"No live stream in the last {LIVE_DAYS} days.")
        elif sum(s["kind"] in _kinds(aud) for s in live) * 2 <= len(live):
            no = ("kind", "Most of their streams are about something else.")
        else:
            return {"name": name, "ch": ch, "streams": live, "rate": statistics.median(s["views"] / (s["dur"] / 3600) for s in live)}
    return no


def _candidates(cfg, aud, who, rows, st, bud, key: str, now: float) -> tuple[list[dict], bool]:
    """(who passes everything but the speech check, best first; could somebody not be examined)."""
    out, cut, taken = [], False, [*rows, *st["refused"]]
    for name, e, n in sorted(who, key=lambda x: not x[1]["channel_id"])[:LOOK_AT]:         # the others cannot be chosen anyway
        if (st["seen"].get(name) or {}).get("until", 0) > now and not (e["channel_id"] and st["seen"][name].get("kind") == "id") or _known(taken, name, e):
            continue
        try:
            r = _examine(aud, name, e, taken, bud, key, now)
        except (BudgetExceeded, ApiError) as err:
            cut = True
            log.info("%s could not be examined: %s", name, str(err)[:150])
            continue
        if isinstance(r, dict):
            out.append({**r, "n": n})
        elif r:
            _reject(cfg, name, *r, now)
    return sorted(out, key=lambda c: (-c["n"], -len(c["streams"]), -c["rate"])), cut


def _fill(cfg, rows, st, bud, key: str, now: float, sampler, transcriber) -> bool:
    """Fill the free places. False when the first selection is not finished."""
    aud, first = audience.current(cfg), not st.get("filled")
    who = popular(cfg, aud)
    if not who:                             # no trend data yet: nothing was selected
        return True
    want = min(MAX - len(_on(rows)), MAX if first else _left(st, now))
    found, cut = _candidates(cfg, aud, who, rows, st, bud, key, now) if want > 0 else ([], False)
    for c in found:
        if want <= 0:
            break
        try:
            ok, lang = spoken(cfg, aud, c["streams"], sampler, transcriber, lambda: cfg.scout.enabled)
        except NoSound as err:
            log.info("no sound of %s", err)
            _reject(cfg, c["name"], "sound", "Their sound could not be fetched. Clipper tries again tomorrow.", now)
            continue
        except Later as err:
            log.info("the language of %s is still open: %s", c["name"], err)
            cut = True
            break
        if ok != "yes":
            _reject(cfg, c["name"], *(("language", f"They speak {audience.said([lang])}.") if ok == "no" else ("unsure", "Clipper could not tell which language they speak.")), now)
            continue
        n = len(c["streams"])
        why = reason(c["n"], n, lang, now)
        row = {"url": _url(c["ch"]), "name": c["name"], "lang": lang, "niche": aud["id"], "star": False, "enabled": True,
               "by": "auto", "person": c["name"], "why": why, "spoken": lang, "channel_id": c["ch"]["id"], "added": now}
        with _edit(cfg) as (fresh, st2):
            if not cfg.scout.enabled or audience.key(cfg) != aud["id"] or len(_on(fresh)) >= MAX or not (first or _left(st2, now)):       # the page changed something meanwhile
                return True
            if _known([*fresh, *st2["refused"]], c["name"], None, c["ch"]):
                continue
            fresh.append(row)
            st2["seen"].pop(c["name"], None)
            st2["since"][C.entry_key(row)] = now
            _note(st2, "added", row, why, now, "first" if first else "auto")
        log.info("streamer added: %s (%s)", c["name"], why)
        want -= 1
    if first:
        with _edit(cfg) as (_rows, st2):
            st2.setdefault("started", now)
            cut = cut or any(v.get("kind") == "sound" for v in st2["seen"].values())
            if not cut or want <= 0 or now - st2["started"] > FIRST_DAYS * DAY and any(map(_auto, _rows)):
                st2["filled"] = now
            return "filled" in st2
    return True


def _check_added(cfg, bud, key: str, now: float, sampler, transcriber) -> None:
    """Listen to channels the user added by name or link: their language, and one sentence when it does not fit."""
    aud = audience.current(cfg)
    for r in C.read_stream_entries(cfg)[0]:
        if not r.get("check") or r["check"] > now:
            continue
        k, new, again = C.entry_key(r), {}, None
        try:
            cid = _row_channel(r, bud, key)
            if cid:
                new["channel_id"] = cid
            streams = _streams(bud, key, cid, now) if cid else []
            ok, lang = spoken(cfg, aud, streams, sampler, transcriber) if streams else ("unsure", "")
            if ok != "unsure":
                new.update(spoken=lang, lang=lang)
            if ok == "no":
                new["note"] = f"They speak {audience.said([lang])}. Your viewers hear {audience.said(aud['hears'])}, so most clips will not suit them."
        except (Later, NoSound, ApiError, BudgetExceeded) as err:
            log.info("the language of %s is still open: %s", k, err)
            again = now + DAY / 4
        if new.get("lang", r.get("lang")) != r.get("lang") and _recording(cfg, k, _status(cfg)[1]):
            new, again = {}, now + DAY / 24             # a new language restarts the recording: wait for the end of the stream
        with _edit(cfg) as (rows, _st):
            row = next((x for x in rows if C.entry_key(x) == k and x.get("check")), None)
            if row:
                row.update(new, check=again)
                if again is None:
                    del row["check"]


def look(cfg, store, now: float | None = None, sampler=sample, transcriber=listen, choose: bool = True) -> bool:
    """One run; choose=False only listens to who the user added. False when something had to wait and the next try should come sooner."""
    now = now or time.time()
    key = trends.api_key(cfg)
    if not key:
        return True
    bud, done = trends.Budget(cfg, "streamers"), True
    with _edit(cfg) as (rows, st):
        st["since"] = {k: st["since"].get(k, now) for k in map(C.entry_key, _on(rows))}
        st["seen"] = {n: v for n, v in st["seen"].items() if v["until"] > now}
        st["refused"] = [x for x in st["refused"] if x.get("until", now + 1) > now]          # without "until": the user removed them
    _check_added(cfg, bud, key, now, sampler, transcriber)
    if not choose or not cfg.scout.enabled:
        return True
    try:
        _follow(cfg, bud, key)
        if st.get("filled"):
            _drop_weak(cfg, store, C.read_stream_entries(cfg)[0], _load(cfg), bud, key, now)
    except (Later, ApiError, BudgetExceeded) as err:
        log.info("nobody taken out in this run: %s", str(err)[:150])
        done = False
    with _edit(cfg) as (rows, st):
        pass                                # settles what was just taken out, so the week's count is right
    return _fill(cfg, rows, st, bud, key, now, sampler, transcriber) and done


def _due(cfg, now: float) -> str:
    """"choose" once a day after the trend run, so the choice follows today's playbook. "listen" as soon as the user added somebody."""
    if not trends.api_key(cfg):
        return ""
    latest = trends.load_latest(cfg) or {}
    if (cfg.scout.enabled and now >= float(_load(cfg).get("next") or 0) and latest.get("status") not in (None, "error")
            and (trends.parse_ts(latest.get("ran_at")) or 0) > now - 3 * DAY and not trends.is_running(cfg)):
        return "choose"
    return "listen" if any(r.get("check") and r["check"] <= now for r in C.read_stream_entries(cfg)[0]) else ""


def idle(cfg, store) -> None:
    global _next
    if time.monotonic() < _next:
        return
    _next = time.monotonic() + CHECK_S
    try:
        now = time.time()
        if not (what := _due(cfg, now)):
            return
        with file_lock(Path(cfg.data_dir) / "scout.lock", blocking=False):
            if what == "listen":
                look(cfg, store, now, choose=False)
                return
            with _edit(cfg) as (_rows, st):         # first, so an error cannot start it again every minute
                st["next"] = now + DAY / 24
            if look(cfg, store, now):
                with _edit(cfg) as (_rows, st):
                    st["next"] = now + 0.9 * DAY
    except LockBusy:
        pass
    except Exception:  # noqa: BLE001  (the queue must go on)
        log.exception("choosing streamers failed")


# ---------------------------------------------------------------- what the user does
def _make_room(cfg, store, rows: list[dict], st: dict, name: str) -> str:
    """Before one more is watched: the weakest automatic ones go until there is a place. Returns their names."""
    over = len(_on(rows)) + 1 - MAX
    if over <= 0:
        return ""
    auto = [r for r in _on(rows) if _auto(r) and not r.get("star")]
    if len(auto) < over:
        raise ValueError(f"You follow {len(_on(rows))} streamers. {MAX} is the most this server can handle. Switch {'one' if over == 1 else over} off first.")
    _running, live, cutting = _status(cfg)
    auto = [r for r in auto if not _recording(cfg, C.entry_key(r), live, 900 if cutting else 30)]      # a moment that waits comes from the last minutes
    if len(auto) < over:
        raise ValueError(f"All {MAX} places are taken, and Clipper is recording the streamers it chose. Switch one off first, or try again later.")
    clips = _usable(store.list(), time.time())
    out = sorted(auto, key=lambda r: (clips.get(C.entry_key(r), 0), -(r.get("added") or 0)))[:over]
    for r in out:
        _take_out(rows, st, r, f"You turned on {name}, and all {MAX} places were taken.", time.time(), "you")
    return ", ".join(map(_title, out))


def change(cfg, store, action: str, key: str = "", url: str = "", fields: dict | None = None) -> tuple[dict, str]:
    """Add, update or delete one streamer for the page: (its entry, who was taken out to make room)."""
    fields, now, gone = dict(fields or {}), time.time(), ""
    with _edit(cfg) as (rows, st):
        if action == "add":
            simple = not fields.get("lang")
            if simple:
                fields["lang"] = audience.current(cfg)["audio"]          # until we heard them
            if not fields.get("niche") and (here := audience.key(cfg)) != audience.DEFAULT:
                fields["niche"] = here
            e = C.add_stream(cfg, url, fields, rows)
            rows.remove(e)
            gone = _make_room(cfg, store, rows, st, _title(e))
            rows.append(e)
            if simple and "youtube.com/" in e["url"]:
                e["check"] = now
            st["since"][C.entry_key(e)] = now
            st["refused"] = [x for x in st["refused"] if not _ids(x) & _ids(e)]
        elif action == "delete":
            e = C.delete_stream(cfg, key, rows)
            _refuse(st, e)
        else:
            old = next((r for r in rows if C.entry_key(r) == key), {})
            was = old.get("enabled", True)
            if fields.get("enabled") is True and not was:
                gone = _make_room(cfg, store, rows, st, _title(old))
            lang = old.get("lang")
            e = C.update_stream(cfg, key, fields, rows)
            if e.get("lang") != lang:                   # the user knows better than our sample
                e.pop("check", None), e.pop("note", None)
            if e["enabled"] and not was:
                st["since"][key] = now
                if e.pop("off_at", None):
                    e.pop("off_why", None)
                    e["keep_until"] = now + HOLD_DAYS * DAY
    return e, gone


def view(cfg) -> dict:
    """For the page: the switch, the places, the changes of the last 30 days, and who was looked at but not taken."""
    rows, now = C.read_stream_entries(cfg)[0], time.time()
    try:
        st = _load(cfg)
    except ValueError:                      # the list itself must stay usable
        st = {"pending": [], "log": [], "seen": {}}
    _settle(rows, st)
    return {"auto": bool(cfg.scout.enabled), "on": len(_on(rows)), "max": MAX, "ready": bool(trends.api_key(cfg)),
            "log": [{k: x.get(k) for k in ("at", "kind", "name", "why")} for x in reversed(st["log"]) if x["at"] > now - 30 * DAY],
            "no": [{"name": n, "why": v["why"]} for n, v in st["seen"].items() if v["until"] > now and not _known(rows, n)][:10]}


def find(cfg, text) -> list[dict]:
    """Channels for what the user typed or pasted: [{url, name, handle, fans, note, watched}], best first, at most 3."""
    text = " ".join(str(text or "").split())
    if not 2 <= len(text) <= 300:
        raise ValueError("Paste a channel link or type the streamer's name.")
    key, aud, rows = trends.api_key(cfg), audience.current(cfg), C.read_stream_entries(cfg)[0]
    src = None
    if re.match(r"https?://|@|(?:www\.|m\.)?(?:youtube\.com|youtu\.be|twitch\.tv|kick\.com)/", text, re.I):
        src = sources.parse_source(C.normalize_stream_url(text if re.match(r"https?://|@", text, re.I) else "https://" + text))
    video = src is not None and "/watch?" in src.url
    plain = [{"url": src.url, "name": src.handle, "handle": src.handle, "fans": None, "note": "", "watched": any(C.entry_key(r) == src.key for r in rows)}] if src and not video else []
    if src and (src.platform != "youtube" or re.search(r"/(?:c|user)/", src.url) or (not key and plain)):
        return plain
    if not key:
        raise ValueError("Paste the link of the channel. Clipper can only search when a YouTube key is saved under Settings, Trends.")
    bud = trends.Budget(cfg, "streamer-add")

    def note(c: dict) -> str:
        try:
            return _fit(aud, _streams(bud, key, c["id"], time.time()))
        except (ApiError, BudgetExceeded):  # a channel without uploads gives an error; the channel itself was found
            return ""
    try:
        if video:
            d = bud.api(key, "videos", {"part": "snippet", "id": src.handle}, 1)
            with _reading():
                got = [c for i in d.get("items") or [] for c in _channels(bud, key, id=i["snippet"]["channelId"])]
        elif src:
            got = _channels(bud, key, **({"id": src.handle} if "/channel/" in src.url else {"forHandle": "@" + src.handle}))
        else:
            known = names.load(cfg, niches.get(cfg, aud["id"]))
            n = names.exact(text, known) or next((n for n, e in known.items() if niches.phrase_rx(e["short"]).fullmatch(text)), "")
            cid, h = (known.get(n) or {}).get("channel_id"), _flat(n or text)
            got = _channels(bud, key, id=cid) if cid else []
            if not got and h.isascii() and trends.HANDLE_RE.match(h):
                got = [c for c in _channels(bud, key, forHandle="@" + h) if c["fans"] >= MIN_FANS]
            got = (got or _search(bud, key, n or text))[:3]
        return [{"url": _url(c), "name": c["title"], "handle": c["handle"], "fans": c["fans"], "note": note(c),
                 "watched": any({_flat(c["id"]), _flat(c["handle"])} - {""} & _ids({**r, "name": ""}) for r in rows)} for c in got]
    except BudgetExceeded:
        if plain:
            return plain
        raise ValueError("Today's searches are used up. Paste the link of the channel instead.") from None
    except ApiError as err:
        log.warning("channel search failed: %s", str(err)[:200])
        raise ValueError("YouTube did not answer. Try again in a minute.") from None


def _fit(aud: dict, streams: list[dict]) -> str:
    """What the user should know before adding, from what YouTube says. Real speech is checked after adding."""
    if not streams:
        return f"No finished live stream in the last {LIVE_DAYS} days, so new clips may take a while."
    langs = [s["lang"] for s in streams if s["lang"]]
    if langs and (top := statistics.mode(langs)) not in aud["hears"]:
        return f"YouTube lists these streams as {audience.said([top])}. Your viewers hear {audience.said(aud['hears'])}, so most clips may not suit them."
    if sum(s["kind"] in _kinds(aud) for s in streams) * 2 <= len(streams):
        return "Most of these streams are not about gaming or everyday life, so they may not suit your viewers."
    return ""
