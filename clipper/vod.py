"""Past-stream (VOD) clipping: paste a link to a finished stream and get clips in the same review queue.

Pipeline per job (one job at a time, downloads and renders at low priority):
  resolve metadata -> download the VOD (or a [start, end] range) with streamlink, chat replay fetched in parallel
  -> find moments (chat spikes via the same Detector run offline, audio loudness peaks, discovery fallback)
  -> cutter.analyse_and_render for the best candidates (same AI editor, layout and captions).

Public API (used by the watcher, the review server and the CLI):
  submit / list_jobs / cancel / VodWorker / cli.  Jobs live in data/vod_jobs.json (atomic writes + flock, so the
  review server and the watcher can both touch it)."""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import math
import os
import re
import shutil
import signal
import statistics
import subprocess
import threading
import time
import uuid
from bisect import bisect_left
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

from . import audio as audiomod
from . import brain as brainmod
from . import audience, crash, message, niches
from . import sources as srcmod
from .ytproxy import proxy_url as yt_proxy_url  # LOCAL PATCH: YouTube over IPv4
from . import spikes as spk
from . import vodchat
from .config import Section, find_bin
from .platform_utils import ffmpeg_cmd, lock_fd, low_priority_cmd, pid_alive, popen_kwargs, replace_file

log = logging.getLogger("clipper.vod")

RUNNING = ("downloading", "reading_chat", "finding_moments", "rendering")
FINISHED = ("done", "failed", "cancelled")
STATUSES = ("queued",) + RUNNING + FINISHED
PREROLL = 330.0          # chat fetched this long before the range start so the Detector baseline is warm at t=start
SAME_MOMENT = 40.0       # a restarted job finds its moments again, a few seconds off
MIN_GAP = 90.0           # candidates closer than this are one moment
DISCOVERY_EVERY = 360.0  # discovery windows every ~6 minutes when chat/audio give too few moments
MAX_JOBS_KEPT = 300


class Cancelled(vodchat.Cancelled):
    """The user cancelled the job."""


STORY_TRIES = 3          # new tries of a job for its story when the AI gives no answer


class Stopped(Cancelled):
    """The process is shutting down (job is requeued, or cancelled in foreground CLI mode)."""


class Paused(Stopped):
    """A more urgent job is waiting: this one goes back in the queue and carries on later."""


def _opt(cfg, name: str, default):
    """Optional [vod] config value (the section may not exist)."""
    sec = getattr(cfg, "vod", None)
    if sec is None:
        return default
    v = sec.get(name) if isinstance(sec, dict) else getattr(sec, name, None)
    return default if v is None else v


# ---------------------------------------------------------------------------------------------- time helpers
def parse_time(v) -> float | None:
    """'hh:mm:ss', 'mm:ss', '1h2m3s', '90' or a number -> seconds. None / '' -> None."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, (int, float)):
        out = float(v)
    else:
        s = str(v).strip().lower()
        m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s?)?", s)
        if ":" in s:
            parts = s.split(":")
            if len(parts) > 3 or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
                raise ValueError(f"bad time {v!r} (use hh:mm:ss or seconds)")
            out = 0.0
            for p in parts:
                out = out * 60 + float(p)
        elif m and any(m.groups()):
            h, mi, se = (float(x) if x else 0.0 for x in m.groups())
            out = h * 3600 + mi * 60 + se
        else:
            raise ValueError(f"bad time {v!r} (use hh:mm:ss or seconds)")
    if out < 0 or math.isnan(out):
        raise ValueError(f"time must be positive, got {v!r}")
    return out


def hms(sec: float) -> str:
    sec = int(max(0, sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _sl_time(sec: float, ceil: bool = False) -> str:
    sec = int(math.ceil(sec) if ceil else math.floor(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


# ---------------------------------------------------------------------------------------------- URL validation
KICK_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def parse_vod_url(url: str) -> dict:
    """Validate a past-stream link. Returns {platform, vid, channel, url (canonical)}; ValueError otherwise."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("no link given")
    if not re.match(r"^[a-z]+://", raw, re.I):
        raw = "https://" + raw
    u = urlparse(raw)
    host = re.sub(r"^(www\.|m\.|music\.|gaming\.)", "", (u.hostname or "").lower())
    parts = [p for p in u.path.split("/") if p]
    qs = parse_qs(u.query)
    if srcmod.on_site(host, "twitch.tv"):
        vid = ""
        if len(parts) >= 2 and parts[0] == "videos":
            vid = parts[1]
        elif len(parts) >= 3 and parts[1] in ("v", "video", "videos"):
            vid = parts[2]
        if not re.fullmatch(r"\d{4,}", vid):
            raise ValueError("that is not a Twitch VOD link (expected twitch.tv/videos/<id>); for a live channel "
                             "add it under `streams` in config.toml instead")
        return {"platform": "twitch", "vid": vid, "channel": "", "url": f"https://www.twitch.tv/videos/{vid}"}
    if srcmod.on_site(host, "kick.com"):
        vid = qs.get("video", [""])[0]
        if not vid and len(parts) >= 3 and parts[1] == "videos":
            vid, chan = parts[2], parts[0]
        elif not vid and len(parts) >= 2 and parts[0] in ("video", "videos"):
            vid, chan = parts[1], ""
        else:
            chan = parts[0] if parts and parts[0] not in ("video", "videos") else ""
        if not KICK_UUID.match(vid or ""):
            raise ValueError("that is not a Kick VOD link (expected kick.com/<channel>/videos/<uuid> or "
                             "kick.com/video/<uuid>)")
        return {"platform": "kick", "vid": vid.lower(), "channel": chan.lower(),
                "url": f"https://kick.com/{chan.lower()}/videos/{vid.lower()}" if chan
                else f"https://kick.com/video/{vid.lower()}"}
    if srcmod.on_site(host, "youtube.com") or host == "youtu.be":
        vid = ""
        if host == "youtu.be" and parts:
            vid = parts[0]
        elif parts and parts[0] == "watch":
            vid = qs.get("v", [""])[0]
        elif len(parts) >= 2 and parts[0] in ("live", "embed"):
            vid = parts[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid or ""):
            raise ValueError("that is not a YouTube video link (expected youtube.com/watch?v=<id>, youtu.be/<id> "
                             "or youtube.com/live/<id>)")
        return {"platform": "youtube", "vid": vid, "channel": "", "url": f"https://www.youtube.com/watch?v={vid}"}
    raise ValueError("unsupported link: paste a Twitch VOD (twitch.tv/videos/<id>), a YouTube video or past live, "
                     "or a Kick VOD")


# ---------------------------------------------------------------------------------------------- job store
def _paths(cfg) -> tuple[Path, Path]:
    return cfg.data_dir / "vod_jobs.json", cfg.data_dir / "vod_jobs.lock"


@contextlib.contextmanager
def _txn(cfg, write: bool = True):
    """Locked read (and, if write, atomic rewrite) of the jobs file. flock on a fresh descriptor per call, so it
    serialises threads and processes alike."""
    jf, lf = _paths(cfg)
    jf.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lf), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        lock_fd(fd, exclusive=write)   # Windows has no shared lock: readers queue there
        jobs: dict = {}
        if jf.exists():
            try:
                jobs = json.loads(jf.read_text(encoding="utf-8") or "{}")
            except ValueError:
                bad = jf.with_name(f"vod_jobs.corrupt-{int(time.time())}.json")
                with contextlib.suppress(OSError):
                    shutil.copy2(jf, bad)
                log.error("vod_jobs.json was corrupt, kept a copy as %s and started a fresh queue", bad.name)
                jobs = {}
        yield jobs
        if write:
            tmp = jf.with_name(f"{jf.name}.tmp{os.getpid()}-{threading.get_ident()}")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(jobs, f, indent=1, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            replace_file(tmp, jf)
    finally:
        os.close(fd)


def _new_id(kind: str = "vod") -> str:
    return f"{kind}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"


def _public(j: dict) -> dict:
    return {"id": j["id"], "url": j.get("url", ""), "title": j.get("title", ""), "platform": j.get("platform", ""),
            "streamer": j.get("streamer", ""), "status": j.get("status", "queued"), "stage": j.get("stage", ""),
            "progress": round(float(j.get("progress") or 0.0), 3), "clips_made": int(j.get("clips_made") or 0),
            "clip_ids": list(j.get("clip_ids") or []), "error": j.get("error"), "created": j.get("created"),
            "updated": j.get("updated"),
            # extras the UI may show
            "name": j.get("name"), "lang": j.get("lang"), "niche": j.get("niche") or "", "start": j.get("start"), "end": j.get("end"),
            "max_clips": j.get("max_clips"), "duration": j.get("duration"), "chat": j.get("chat"),
            "auto": bool(j.get("auto")), "maker": bool(j.get("maker")), "kind": j.get("kind", "vod"), "vid": j.get("vid"), "category": j.get("category"), "license": j.get("license"), "needs": j.get("needs"), "found": bool(j.get("found")),
            "cancel_requested": bool(j.get("cancel")), "rejected": j.get("rejected", 0), "skipped": j.get("skipped", 0)}


def add_job(jobs: dict, **fields) -> str:
    """Put a job into the queue file (inside _txn). kind: "vod" or "gameplay"; prio: the lowest number runs first.
    auto: Clipper added it by itself (fill.py)."""
    now = time.time()
    jid = _new_id(fields.get("kind", "vod"))
    jobs[jid] = {"id": jid, "title": "", "streamer": "", "status": "queued", "stage": "Queued", "progress": 0.0, "clips_made": 0,
                 "clip_ids": [], "error": None, "created": now, "updated": now, "cancel": False, "owner_pid": None, "heartbeat": now,
                 **fields}
    if len(jobs) > MAX_JOBS_KEPT:      # drop the oldest finished jobs
        old = sorted((j for j in jobs.values() if j.get("status") in FINISHED), key=lambda j: j.get("created", 0))
        for j in old[: len(jobs) - MAX_JOBS_KEPT]:
            jobs.pop(j["id"], None)
    return jid


def _submit(cfg, url, *, name=None, lang=None, start=None, end=None, max_clips=None,
            status="queued", owner=None, niche=None) -> str:
    info = parse_vod_url(url)
    s, e = parse_time(start), parse_time(end)
    if s is not None and e is not None and e <= s:
        raise ValueError(f"end ({hms(e)}) must be after start ({hms(s)})")
    mc = None
    if max_clips not in (None, "", 0):
        try:
            mc = int(max_clips)
        except (TypeError, ValueError):
            raise ValueError(f"max_clips must be a number, got {max_clips!r}") from None
        if not 1 <= mc <= 100:
            raise ValueError("max_clips must be between 1 and 100")
    lg = str(lang).strip().lower() if lang else None
    nz = niches.clean_id(niche)
    if nz and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", nz):
        raise ValueError("niche must be a pack id like gaming or podcast, or auto")
    with _txn(cfg) as jobs:
        return add_job(jobs, viewers=audience.mark(cfg), url=info["url"], input_url=str(url).strip(), platform=info["platform"], vid=info["vid"],
                       name=(str(name).strip() or None) if name else None, lang=lg, niche=nz or None, start=s, end=e, max_clips=mc,
                       streamer=(str(name).strip() if name else ""), status=status,
                       stage="Queued" if status == "queued" else "Starting", owner_pid=owner)


def submit(cfg, url, *, name=None, lang=None, start=None, end=None, max_clips=None, niche=None) -> str:
    """Validate the link and queue a VOD job. start/end: 'hh:mm:ss' or seconds; niche: a niche pack id, or None / 'auto'
    (the source's own setting, then the stream category, then the default niche). Returns the job id."""
    return _submit(cfg, url, name=name, lang=lang, start=start, end=end, max_clips=max_clips, niche=niche)


def _waits_for(j: dict, jobs) -> dict | None:
    """The past stream Clipper added by itself that runs before this job of the user."""
    a = None if j.get("auto") or j.get("status") != "queued" else next((x for x in jobs if x.get("auto") and x.get("status") in RUNNING), None)
    return {"id": a["id"], "streamer": a.get("streamer") or ""} if a else None


def list_jobs(cfg, kind: str | None = "vod") -> list[dict]:
    """Jobs of one kind (None = every kind), newest first."""
    with _txn(cfg, write=False) as jobs:
        rows = [{**_public(j), "waits_for": _waits_for(j, jobs.values())} for j in jobs.values() if kind in (None, j.get("kind", "vod"))]
    rows.sort(key=lambda r: r.get("created") or 0, reverse=True)
    return rows


def get_job(cfg, job_id: str) -> dict | None:
    with _txn(cfg, write=False) as jobs:
        j = jobs.get(job_id)
        return {**_public(j), "waits_for": _waits_for(j, jobs.values())} if j else None


def _drop_folder(cfg, j: dict):
    """A gameplay download that was paused keeps its files until it runs again; not when it was cancelled meanwhile."""
    if j.get("kind", "vod") != "vod":
        shutil.rmtree(cfg.data_dir / "vods" / j["id"], ignore_errors=True)
    if j.get("kind") == "tiktok":               # killed while its clip was made, then cancelled
        from .imports import clip_id
        from .store import Store
        if not Store(cfg.db_path).get(clip_id(j["vid"])):
            shutil.rmtree(cfg.clips_dir / clip_id(j["vid"]), ignore_errors=True)


def cancel(cfg, job_id: str) -> bool:
    """Queued jobs are cancelled at once; a running job notices within a few seconds and stops cleanly.
    False when the job does not exist or already finished."""
    with _txn(cfg) as jobs:
        j = jobs.get(job_id)
        if not j or j.get("status") in FINISHED:
            return False
        now = time.time()
        j["cancel"] = True
        j["updated"] = now
        if j.get("status") == "queued":
            j.update(status="cancelled", stage="Cancelled", finished=now)
            _drop_folder(cfg, j)
        else:
            j["stage"] = "Cancelling..."
        return True


def _pid_alive(pid) -> bool:
    """A Clipper that still runs. After a power cut another program can have its number."""
    if not pid_alive(pid):
        return False
    try:
        return b"clipper" in Path(f"/proc/{int(pid)}/cmdline").read_bytes()
    except OSError:                 # no /proc: macOS, Windows
        return True


def _after_crash(cfg, j: dict, now: float):
    """The program went down while it ran this job: back in the queue, the third time left out."""
    n = int(j.get("crashes") or 0) + 1
    if n < crash.TIMES:
        j.update(status="queued", stage="Re-queued after a crash", progress=0.0, owner_pid=None, updated=now, crashes=n)
        return
    j.update(status="failed", stage="Failed", error="This video stopped Clipper three times, so it was left out.", crashes=n, owner_pid=None, finished=now, updated=now)
    _drop_folder(cfg, j)
    shutil.rmtree(cfg.data_dir / "vods" / j["id"], ignore_errors=True)       # nobody needs the video now, it can be several GB


def recover(cfg) -> int:
    """Jobs left in a running state by a crashed process go back to queued, the third time not. Returns how many were found."""
    n = 0
    now = time.time()
    with _txn(cfg) as jobs:
        for old in cfg.data_dir.glob("vod_jobs.json.tmp*"):      # left by a kill: whoever writes one holds this lock
            old.unlink(missing_ok=True)
        for j in jobs.values():
            if j.get("status") in RUNNING:
                alive = _pid_alive(j.get("owner_pid")) and j.get("owner_pid") != os.getpid()
                stale = now - float(j.get("heartbeat") or j.get("updated") or 0) > 1800
                if not alive or stale and j.get("owner_pid") != os.getpid():
                    if j.get("cancel"):
                        j.update(status="cancelled", stage="Cancelled", finished=now)
                        _drop_folder(cfg, j)
                    elif crash.was(cfg, j.get("owner_pid")):
                        _after_crash(cfg, j, now)
                    else:
                        j.update(status="queued", stage="Interrupted, will resume", progress=0.0, owner_pid=None, updated=now)
                    n += 1
        for d in (cfg.data_dir / "vods").glob("gameplay-*"):     # a kill between the end of a job and its clean-up
            if (jobs.get(d.name) or {}).get("status") in (None, *FINISHED):
                shutil.rmtree(d, ignore_errors=True)
    if n:
        log.info("re-queued %d VOD job(s) left running by a crash", n)
    return n


def _claim_next(cfg) -> str | None:
    """Atomically take the most urgent, then oldest queued job (only when no other live process is running one)."""
    now = time.time()
    with _txn(cfg) as jobs:
        for j in jobs.values():
            if j.get("status") in RUNNING and _pid_alive(j.get("owner_pid")) and j.get("owner_pid") != os.getpid():
                return None
        queued = sorted((j for j in jobs.values() if j.get("status") == "queued" and not j.get("cancel") and now >= (j.get("not_before") or 0)),
                        key=lambda j: (j.get("prio", 0), j.get("created", 0)))
        if not queued:
            return None
        j = queued[0]
        j.update(status="downloading", stage="Starting", progress=0.0, owner_pid=os.getpid(), started=now,
                 updated=now, heartbeat=now, error=None)
        return j["id"]


def _more_urgent(jobs: dict, me: dict) -> bool:
    """A job that goes before `me` is waiting, or another process runs one (the command line can). A running row with our own
    process number was left behind: this process runs one job at a time, and that is `me`."""
    return any(j.get("prio", 0) < me.get("prio", 0) and not j.get("cancel") and
               (j.get("status") == "queued" and time.time() >= (j.get("not_before") or 0) or j.get("status") in RUNNING and j.get("owner_pid") != os.getpid()
                and _pid_alive(j.get("owner_pid"))) for j in jobs.values())


class JobCtl:
    """Progress + cancel plumbing for one running job."""

    def __init__(self, cfg, job_id: str, stop: threading.Event, on_stop: str = "requeue"):
        self.cfg, self.id, self.stop, self.on_stop = cfg, job_id, stop, on_stop
        self._last_chk = 0.0
        self._last_write = 0.0
        self._last_status = None
        self.has_video = False
        self.lock = threading.Lock()

    def check(self):
        if self.stop.is_set():
            raise Stopped("stopping")
        now = time.time()
        if now - self._last_chk < 1.0:
            return
        self._last_chk = now
        with _txn(self.cfg, write=False) as jobs:
            j = jobs.get(self.id)
            # a past stream is never paused: it would start over, and pay for the AI again
            urgent = bool(j) and (j.get("kind", "vod") != "vod" or bool(j.get("maker"))) and _more_urgent(jobs, j)
        if j is None or j.get("cancel"):
            raise Cancelled("cancelled")
        if j.get("maker"):
            from . import makers
            if makers.off(self.cfg):            # switched off, or YouTube took one down
                raise Cancelled("videos of big creators are off")
        if urgent:
            raise Paused("a past stream goes first")

    def get(self) -> dict:
        with _txn(self.cfg, write=False) as jobs:
            return dict(jobs[self.id])

    def set(self, force: bool = False, **kw):
        """Write fields; raises Cancelled when the user cancelled (unless force=True, for the final state)."""
        now = time.time()
        with _txn(self.cfg) as jobs:
            j = jobs.get(self.id)
            if j is None:
                raise Cancelled("job removed")
            if j.get("cancel") and not force and j.get("status") not in FINISHED:
                raise Cancelled("cancelled")
            j.update(kw)
            if j["status"] == "queued" and j.get("cancel"):      # cancelled at the moment it went back in the queue
                j.update(status="cancelled", stage="Cancelled", finished=now)
            j["updated"] = now
            j["heartbeat"] = now
        self._last_write = now

    def tick(self, status: str, stage: str, progress: float):
        """Throttled progress write (every ~1.5 s, or at once when the status changes)."""
        with self.lock:
            now = time.time()
            if status == self._last_status and now - self._last_write < 1.5:
                return
            self._last_status = status
        self.set(status=status, stage=stage, progress=round(max(0.0, min(1.0, progress)), 3))


# ---------------------------------------------------------------------------------------------- metadata
def _iso_epoch(s) -> float | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def _twitch_meta(info: dict) -> dict:
    q = "query($id:ID!){video(id:$id){title lengthSeconds createdAt game{name} owner{login displayName}}}"
    d = srcmod.http_post_json(vodchat.TWITCH_GQL, {"query": q, "variables": {"id": info["vid"]}},
                              {"Client-ID": vodchat.TWITCH_CLIENT_ID}, timeout=20)
    v = (d.get("data") or {}).get("video")
    if not v:
        raise ValueError("Twitch could not find that video (deleted, expired or private)")
    owner = v.get("owner") or {}
    return {"title": v.get("title") or "", "duration": float(v.get("lengthSeconds") or 0),
            "game": (v.get("game") or {}).get("name") or "", "handle": (owner.get("login") or "").lower(),
            "streamer": owner.get("displayName") or owner.get("login") or "", "air_start": _iso_epoch(v.get("createdAt"))}


def _kick_meta(info: dict) -> dict:
    d = json.loads(srcmod.http_get(f"https://kick.com/api/v1/video/{info['vid']}", {"Accept": "application/json"},
                                   timeout=20))
    if not isinstance(d, dict) or not d.get("livestream"):
        raise ValueError("Kick could not find that video (deleted or private)")
    ls = d["livestream"]
    ch = ls.get("channel") or {}
    cats = ls.get("categories") or []
    dur = float(ls.get("duration") or 0) / 1000.0
    return {"title": ls.get("session_title") or "", "duration": dur,
            "game": (cats[0].get("name") if cats else "") or "", "handle": (ch.get("slug") or info["channel"] or "").lower(),
            "streamer": (ch.get("user") or {}).get("username") or ch.get("slug") or info["channel"],
            "air_start": _iso_epoch(ls.get("start_time")), "channel_id": ls.get("channel_id") or ch.get("id"),
            "source": d.get("source") or ""}


REPLAYED = True         # YouTube's "most replayed" curve as one more hint for past streams. False = as if there were none
WORDLESS = 5.5          # in an edited video the most a place without words can get: something moves in every second of it, and a story that is told (6 and up) goes first
REPLAY_LEAD = 5.0       # people go back to a little before the moment: a replayed place this close before a segment is about it
REPLAY_POINTS = 1.5     # the most a replayed place adds to the pre-score (0 to 10), as much as the attention curve adds


def replays(data) -> list[tuple[float, float, float]]:
    """[(from, to, 0 to 1)] in video seconds out of a watch page: how often each part was watched again. [] = no curve (new or little watched).
    Everybody starts at the beginning, so the slope down from there counts as 0 and the rest is measured against its own highest point."""
    from .ytchat import _find_all
    try:
        rows = next((r for e in _find_all(data, "macroMarkersListEntity", []) if (r := [
            (int(m["startMillis"]) / 1000, (int(m["startMillis"]) + int(m["durationMillis"])) / 1000, float(m["intensityScoreNormalized"]))
            for m in (e.get("markersList") or {}).get("markers") or [] if "intensityScoreNormalized" in m])), [])
    except (KeyError, TypeError, ValueError, AttributeError):
        return []
    if not REPLAYED or len(rows) < 20 or not all(0 <= v <= 1 for _a, _b, v in rows):
        return []
    i = max(range(len(rows) // 20), key=lambda k: rows[k][2])
    while i + 1 < len(rows) // 5 and rows[i + 1][2] <= rows[i][2]:
        i += 1
    top = max(v for _a, _b, v in rows[i + 1:])
    return [(a, b, round(v / top, 3)) for a, b, v in rows[i + 1:]] if top > 0 else []


def _youtube_meta(info: dict) -> dict:
    from .ytchat import _find_all
    html = srcmod.http_get(info["url"], srcmod.yt_vod_headers(), timeout=25)  # LOCAL PATCH: signed-in cookies
    data, player = srcmod.yt_initial(html)
    vd = player.get("videoDetails") or {}
    if not vd:
        ps = (player.get("playabilityStatus") or {}).get("reason") or "no player data"
        if "not a bot" in ps and not srcmod.yt_cookie_pairs():  # LOCAL PATCH
            ps += "; add a signed-in cookies.txt at data/secrets/youtube_cookies.txt"
        raise ValueError(f"YouTube could not load that video ({ps})")
    if vd.get("isLive") or vd.get("isUpcoming"):
        raise ValueError("that YouTube video is live or upcoming: wait until it has ended (or add the channel under "
                         "`streams` to clip it live)")
    mf = (player.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    handle = ""
    m = re.search(r"/@([^/?#]+)", mf.get("ownerProfileUrl") or "")
    if m:
        handle = m.group(1)
    game = ""
    for rm in _find_all(data, "richMetadataRenderer", [])[:1]:
        t = rm.get("title") or {}
        game = t.get("simpleText") or "".join(r.get("text", "") for r in t.get("runs", []))
    lb = mf.get("liveBroadcastDetails") or {}
    return {"title": vd.get("title") or "", "duration": float(vd.get("lengthSeconds") or 0), "game": game,
            "handle": handle or vd.get("channelId", ""), "channel_id": vd.get("channelId", ""),
            "streamer": vd.get("author") or handle, "air_start": _iso_epoch(lb.get("startTimestamp")), "air_end": _iso_epoch(lb.get("endTimestamp")), "replayed": replays(data),
            "closed": "" if (ps := player.get("playabilityStatus") or {}).get("status", "OK") == "OK" else ps.get("reason") or ps["status"],
            "uploaded": vd.get("isLiveContent") is False}           # a finished video, never a stream (a premiere too)


class NotReady(RuntimeError):
    """The stream ended a short time ago: until YouTube has prepared the recording only small pieces of it can be loaded."""


def resolve_meta(info: dict) -> dict:
    """Platform metadata for a validated link: title, streamer, handle, duration, game, air_start (epoch)."""
    fn = {"twitch": _twitch_meta, "kick": _kick_meta, "youtube": _youtube_meta}[info["platform"]]
    last = None
    for i in range(3):
        try:
            m = fn(info)
            break
        except ValueError:
            raise
        except Exception as e:  # noqa: BLE001 (network)
            last = e
            time.sleep(1.5 * (i + 1))
    else:
        raise RuntimeError(f"could not read video metadata: {last}")
    m.update(platform=info["platform"], vid=info["vid"], url=info["url"])
    m.setdefault("channel_id", None)
    return m


def channel_url(meta: dict) -> str:
    p, h = meta["platform"], meta.get("handle") or ""
    if p == "twitch":
        return f"https://www.twitch.tv/{h}"
    if p == "kick":
        return f"https://kick.com/{h}"
    if h and not re.fullmatch(r"UC[\w-]{20,}", h):
        return f"https://www.youtube.com/@{h}"
    return f"https://www.youtube.com/channel/{meta.get('channel_id') or h}"


def configured_source(cfg, meta: dict):
    """A sources.Source for the VOD's channel, carrying lang / detect overrides / star / display name when the
    channel is one of the configured streams. Then its key is the one of the live clips too, also for a channel that was added by its number."""
    cands = [channel_url(meta)]
    if meta["platform"] == "youtube" and meta.get("channel_id"):
        cands.append(f"https://www.youtube.com/channel/{meta['channel_id']}")
    mine, found = {s.key for s in srcmod.parse_all(cfg)}, []
    for u in cands:
        with contextlib.suppress(ValueError):
            found.append(srcmod.with_stream_opts(cfg, srcmod.parse_source(u, cfg.names)))
    return min(found, key=lambda s: (s.key not in mine, not s.name_hint), default=None)          # of equals the first


def moment_url(meta: dict, off: float) -> str:
    t = int(max(0, off))
    if meta["platform"] == "twitch":
        return f"{meta['url']}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s"
    if meta["platform"] == "youtube":
        return f"{meta['url']}&t={t}s"
    return meta["url"]


# ---------------------------------------------------------------------------------------------- download
def _probe_value(path, entry: str) -> float | None:
    try:
        r = subprocess.run([find_bin("ffprobe") or "ffprobe", "-v", "error", "-show_entries", entry, "-of",
                            "default=nw=1:nk=1", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, **popen_kwargs(low=False))
        return float(r.stdout.strip().splitlines()[0])
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
        return None


def _probe_duration(path) -> float | None:
    return _probe_value(path, "format=duration")


def _probe_start(path) -> float | None:
    return _probe_value(path, "format=start_time")


def _tail(path: Path, n: int = 600) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-n:].strip()
    except OSError:
        return ""


def _run(cmd: list[str], ctl: JobCtl, log_path: Path, out: Path | None = None, expected: float | None = None,
         on_progress=None, timeout: float | None = None) -> int:
    """Run a download command at low priority, polling for cancel; reports seconds downloaded (ffprobe of the
    growing file). Returns the exit code."""
    # yt-dlp starts ffmpeg, which goes on alone when only yt-dlp is stopped: both are one group, and its number is on disk for the
    # case that we are killed ourselves
    left = log_path.with_suffix(".pid")
    _end_group(left)
    with open(log_path, "ab") as lf:
        proc = subprocess.Popen(ffmpeg_cmd(low_priority_cmd(cmd)), stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, **popen_kwargs(new_group=True))
        left.write_text(str(proc.pid))
        t0 = time.time()
        last_probe = 0.0
        try:
            while proc.poll() is None:
                time.sleep(0.7)
                ctl.check()
                now = time.time()
                if timeout and now - t0 > timeout:
                    raise RuntimeError(f"download timed out after {timeout:.0f}s")
                if out is not None and on_progress and now - last_probe >= 4.0 and out.exists():
                    last_probe = now
                    d = _probe_duration(out)
                    if d:
                        on_progress(d)
        except BaseException:
            _signal_group(proc, "SIGTERM")
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                pass
            _signal_group(proc, "SIGKILL")              # also what is left of the group after its leader ended
            proc.wait()
            raise
        finally:
            left.unlink(missing_ok=True)
    return proc.returncode


def _signal_group(proc, name: str):
    if hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, getattr(signal, name))
    elif name == "SIGTERM":
        proc.terminate()
    else:
        proc.kill()


def _end_group(left: Path):
    """Stop the download that a killed process left behind. Only when its command names this job's folder: numbers are used again."""
    try:
        group = int(left.read_text())
        members = [p for p in Path("/proc").glob("[0-9]*") if _group_of(p) == group]
        if any(str(left.parent).encode() in (p / "cmdline").read_bytes() for p in members):
            os.killpg(group, signal.SIGKILL)
    except (OSError, ValueError):
        pass
    left.unlink(missing_ok=True)


def _group_of(p: Path) -> int:
    try:
        return int((p / "stat").read_text().rsplit(")", 1)[1].split()[2])
    except (OSError, ValueError, IndexError):
        return 0


def _streamlink_bin() -> str:
    sl = find_bin("streamlink")
    if not sl:
        raise FileNotFoundError("streamlink not found (run the installer again: ./install.sh on macOS, install.bat on Windows)")
    return sl


def _youtube_stream_kind(url: str) -> tuple[str, dict]:
    """('hls', {}) when streamlink offers HLS for this video, else ('http', {url, headers}) for the best progressive
    stream (YouTube serves finished videos as 360p progressive MP4 to streamlink)."""
    r = subprocess.run([_streamlink_bin(), *srcmod.yt_streamlink_args(), "--json", url], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, **popen_kwargs(low=False))
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or {}
    if streams and any(str(v.get("type", "")).startswith("hls") for v in streams.values()):
        return "hls", {}
    # LOCAL PATCH (anomychat server): streamlink cannot open YouTube "protected" videos and only gets 360p progressive
    # for the rest. Ask yt-dlp for the direct video/audio URLs (up to 1080p H.264 + AAC) and cut them with ffmpeg.
    try:
        inputs = _ytdlp_inputs(url)
    except Exception as e:  # noqa: BLE001
        if not streams:
            raise RuntimeError(f"streamlink found no stream ({data.get('error', 'unknown error')[:120]}) "
                               f"and yt-dlp failed: {str(e)[:200]}") from e
        log.warning("yt-dlp failed (%s); using streamlink's 360p progressive stream", str(e)[:200])
        inputs = None
    if inputs:
        return "ytdlp", {"inputs": inputs}
    best = streams.get("best") or next(iter(streams.values()))
    return "http", {"url": best.get("url"), "headers": best.get("headers") or {}}


YTDLP_FMT = ("bv*[protocol^=m3u8][vcodec^=avc1][height<=1080]+ba[protocol^=m3u8]/b[protocol^=m3u8][height<=1080]/"
             "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]/b")


def _ytdlp_inputs(url: str) -> list[dict] | None:
    """LOCAL PATCH: [{url, headers}] for the video (+ separate audio) yt-dlp picks, or None if yt-dlp is missing."""
    yt = find_bin("yt-dlp")
    if not yt:
        return None
    # Prefer HLS (m3u8): YouTube's direct https DASH URLs often 403 without a PO token; HLS ones open fine in ffmpeg.
    fmt = YTDLP_FMT
    r = subprocess.run([yt, *srcmod.yt_ytdlp_args(), "-j", "--no-warnings", "--no-playlist", "-f", fmt, url], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180, **popen_kwargs(low=False))
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError((r.stderr or "no output").strip()[-300:])
    info = json.loads(r.stdout)
    fmts = info.get("requested_formats") or [info]
    out = [{"url": f["url"], "headers": f.get("http_headers") or {}} for f in fmts if f.get("url")]
    if not out:
        raise RuntimeError("yt-dlp returned no URLs")
    return out


def download(cfg, ctl: JobCtl, meta: dict, start: float, end: float, workdir: Path, progress) -> dict:
    """Download [start, end] of the VOD into workdir/vod.ts. Returns {file, dl_start, dl_dur, how}.
    progress(seconds_done, expected_seconds)."""
    quality = str(_opt(cfg, "quality", "720p60,720p,best"))
    out = workdir / "vod.ts"
    logf = workdir / "download.log"
    span = end - start
    ffmpeg = find_bin("ffmpeg") or "ffmpeg"
    sl = None
    kind = "hls"
    http = {}
    # target + streamlink url per platform
    if meta["platform"] == "twitch":
        target = meta["url"]
    elif meta["platform"] == "kick":
        target = f"hls://{meta['source']}" if meta.get("source") else f"https://kick.com/{meta['handle']}/videos/{meta['vid']}"
    else:
        kind, http = _youtube_stream_kind(meta["url"])
        target = meta["url"]
    if kind == "hls":
        sl = _streamlink_bin()

    def sl_cmd(o: Path, s: float | None, dur: float | None) -> list[str]:
        cmd = [sl, "-f", "--stream-segment-threads", "3", "--retry-open", "3"]
        if meta["platform"] == "youtube":  # LOCAL PATCH: signed-in cookies
            cmd += srcmod.yt_streamlink_args()
        if s and s > 0:
            cmd += ["--hls-start-offset", _sl_time(s)]
        if dur:
            cmd += ["--stream-segmented-duration", _sl_time(dur, ceil=True)]
        return cmd + ["-o", str(o), target, quality]

    def prog(expected):
        return lambda d: progress(min(d, expected), expected)

    def good(p: Path, want: float) -> bool:
        d = _probe_duration(p) if p.exists() else None
        return bool(d) and d >= max(10.0, 0.6 * want)

    how = "streamlink range"
    dl_start = start
    if kind == "ytdlp":  # LOCAL PATCH: direct yt-dlp URLs, range-cut with ffmpeg (same approach as the http branch)
        how = "ffmpeg range (yt-dlp formats)"
        ins = http["inputs"]
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        for i in ins:
            hdr = "".join(f"{k}: {v}\r\n" for k, v in (i.get("headers") or {}).items())
            if hdr:
                cmd += ["-headers", hdr]
            cmd += ["-http_proxy", yt_proxy_url(), "-ss", f"{start:.2f}", "-i", i["url"]]
        if len(ins) > 1:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd += ["-t", f"{span:.2f}", "-c", "copy", "-f", "mpegts", str(out)]
        rc = _run(cmd, ctl, logf, out, span, prog(span), timeout=_opt(cfg, "download_timeout", 4 * 3600))
        if rc != 0 or not good(out, span):
            # fallback: let yt-dlp download the range itself (it retries other clients / handles throttled URLs)
            how = "yt-dlp range download"
            tmp = workdir / "ytdl.mp4"
            for f in workdir.glob("ytdl.*"):
                f.unlink(missing_ok=True)
            cmd = [find_bin("yt-dlp"), *srcmod.yt_ytdlp_args(), "--no-warnings", "--no-playlist", "--no-part", "-f", YTDLP_FMT,
                   "--downloader-args", f"ffmpeg_i:-http_proxy {yt_proxy_url()}",
                   "--download-sections", f"*{start:.2f}-{end:.2f}", "--force-keyframes-at-cuts",
                   "--merge-output-format", "mp4", "-o", str(tmp), meta["url"]]
            rc = _run(cmd, ctl, logf, None, timeout=_opt(cfg, "download_timeout", 4 * 3600))
            if rc == 0 and tmp.exists():
                subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp), "-c", "copy",
                                "-f", "mpegts", str(out)], capture_output=True, timeout=1800, **popen_kwargs())
                tmp.unlink(missing_ok=True)
            if not good(out, span):
                tail = re.sub(r"https?://\S+", "<url>", _tail(logf, 2000))[-400:]
                raise RuntimeError(f"YouTube download (yt-dlp) failed: {tail}")
        return {"file": out, "dl_start": start, "dl_dur": _probe_duration(out) or span, "how": how}
    if kind == "http":
        how = "ffmpeg range (YouTube progressive 360p)"
        hdr = "".join(f"{k}: {v}\r\n" for k, v in (http.get("headers") or {}).items())
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if hdr:
            cmd += ["-headers", hdr]
        cmd += ["-http_proxy", yt_proxy_url(), "-ss", f"{start:.2f}", "-i", http["url"], "-t", f"{span:.2f}", "-c", "copy", "-f", "mpegts", str(out)]
        rc = _run(cmd, ctl, logf, out, span, prog(span), timeout=_opt(cfg, "download_timeout", 4 * 3600))
        if rc != 0 or not good(out, span):
            raise RuntimeError(f"YouTube download failed: {_tail(logf)}")
        return {"file": out, "dl_start": start, "dl_dur": _probe_duration(out) or span, "how": how}
    # streamlink HLS (Twitch, Kick, YouTube past lives that expose HLS)
    start_flag = start if start > 0 else None
    rc = _run(sl_cmd(out, start_flag, span if (start > 0 or span) else None), ctl, logf, out, span, prog(span),
              timeout=_opt(cfg, "download_timeout", 4 * 3600))
    if rc != 0 or not good(out, span):
        # fallback: download from the start up to `end`, then trim [start, end] with ffmpeg
        how = "full download + trim (range options failed)"
        log.warning("range download failed (%s); falling back to download from 0 + trim", _tail(logf, 200))
        full = workdir / "full.ts"
        rc = _run(sl_cmd(full, None, end), ctl, logf, full, end, prog(end), timeout=_opt(cfg, "download_timeout", 4 * 3600))
        if rc != 0 or not full.exists():
            raise RuntimeError(f"streamlink failed: {_tail(logf)}")
        r = subprocess.run(ffmpeg_cmd(low_priority_cmd([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}",
                            "-i", str(full), "-t", f"{span:.2f}", "-c", "copy", str(out)])), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", **popen_kwargs())
        full.unlink(missing_ok=True)
        if r.returncode != 0 or not out.exists():
            raise OSError(f"trim failed: {r.stderr[-300:]}")           # not a RuntimeError: that would wait for YouTube
        return {"file": out, "dl_start": start, "dl_dur": _probe_duration(out) or span, "how": how}
    # where did the range really start? streamlink begins at the first segment boundary at/after `start`, and the file
    # keeps the stream's own timestamps, so calibrate the timestamp base with a one-segment download from offset 0
    if start > 0:
        file_start = _probe_start(out)
        cal = workdir / "cal.ts"
        try:
            rc = _run([sl, "-f", "--stream-segmented-duration", "1", "-o", str(cal), target, quality], ctl, logf,
                      timeout=120)
            base = _probe_start(cal) if rc == 0 and cal.exists() else None
        finally:
            cal.unlink(missing_ok=True)
        if file_start is not None and base is not None:
            cand = file_start - base
            if start - 1.0 <= cand <= start + 20.0:
                dl_start = max(0.0, cand)
            else:
                log.warning("timestamp calibration off (%.1fs vs requested %.1fs); using the requested start", cand, start)
    return {"file": out, "dl_start": dl_start, "dl_dur": _probe_duration(out) or span, "how": how}


# ---------------------------------------------------------------------------------------------- audio
def loudness(path, check=lambda: None, progress=lambda f: None, total: float = 0.0) -> list[tuple[float, float]]:
    """[(t_center_seconds_in_file, rms_dB)] per second, streamed through ffmpeg (low memory for multi-hour files)."""
    sr = audiomod.SR
    cmd = [find_bin("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
           "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1"]
    proc = subprocess.Popen(ffmpeg_cmd(low_priority_cmd(cmd)), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **popen_kwargs())
    out: list[tuple[float, float]] = []
    buf = b""
    sec = 0
    last = 0.0
    try:
        while True:
            data = proc.stdout.read(sr * 2 * 30)
            if not data:
                break
            buf += data
            n = len(buf) // (sr * 2)
            if n:
                pcm = np.frombuffer(buf[: n * sr * 2], dtype=np.int16).astype(np.float64) / 32768.0
                pcm = pcm.reshape(n, sr)
                rms = np.sqrt(np.mean(pcm * pcm, axis=1))
                db = np.maximum(-90.0, 20 * np.log10(rms + 1e-9))
                for i in range(n):
                    out.append((sec + i + 0.5, float(db[i])))
                sec += n
                buf = buf[n * sr * 2:]
            now = time.time()
            if now - last > 2:
                last = now
                check()
                if total:
                    progress(min(1.0, sec / total))
    except BaseException:
        proc.kill()
        raise
    finally:
        proc.stdout.close()
        proc.wait()
    return out


def audio_z(points: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """(t, dB, z) with the same robust rolling baseline the live AudioMonitor uses (median / MAD of the last 300 s)."""
    base: deque = deque(maxlen=audiomod.BASELINE_SECONDS)
    out = []
    for t, db in points:
        if len(base) < audiomod.MIN_BASELINE:
            z = 0.0
        else:
            vals = list(base)
            med = statistics.median(vals)
            mad = statistics.median(abs(v - med) for v in vals) * 1.4826
            z = (db - med) / max(mad, 1.5)
        out.append((t, db, float(z)))
        base.append(db)
    return out


def audio_peaks(zs: list[tuple[float, float, float]], sigma: float) -> list[tuple[float, float]]:
    """Sustained loud audio (z >= sigma for SUSTAIN_SECONDS in a row): [(t_file, peak_z)], one per streak."""
    out: list[list[float]] = []
    streak, cur = 0, None
    for t, _db, z in zs:
        if z >= sigma:
            streak += 1
            if cur is not None:
                cur[1] = max(cur[1], z)
            if streak >= audiomod.SUSTAIN_SECONDS and cur is None:
                cur = [t, z]
                out.append(cur)
        else:
            streak, cur = 0, None
    return [(a, b) for a, b in out]


def _zmax(zs, zt, a: float, b: float) -> float:
    i, j = bisect_left(zt, a), bisect_left(zt, b)
    return max((zs[k][2] for k in range(i, j)), default=0.0)


# ---------------------------------------------------------------------------------------------- moment detection
def detect_chat_spikes(msgs: list, dcfg, key: str, t_hi: float) -> tuple[list[dict], list[dict]]:
    """Run spikes.Detector offline over a chat replay [(offset_s, user, text)], using the message offsets as the
    clock (it buckets by ts // bucket_seconds, so synthetic timestamps work). Returns (spikes, buckets); spike
    wall_ts is the bucket end in VOD seconds."""
    spikes: list[dict] = []
    buckets: list[dict] = []
    if not msgs:
        return spikes, buckets
    d = dcfg.as_dict()
    bsec = float(d.get("bucket_seconds", 5))
    # the live floors were measured on complete live chat; a replay can be thinner (e.g. YouTube top chat), so cap
    # the floor at a multiple of this replay's own typical bucket
    span = max(bsec, msgs[-1][0] - msgs[0][0])
    per_bucket = len(msgs) * bsec / span
    floor = float(d.get("min_messages", 10))
    d["min_messages"] = max(3.0, min(floor, max(4.0, 3.0 * per_bucket)))
    det = spk.Detector(key, Section(d), on_spike=spikes.append, on_bucket=lambda i: buckets.append({
        "start": i["bucket_end"] - bsec, "end": i["bucket_end"], "count": i["count"], "users": i["users"],
        "top": i["top"][:6], "samples": i["samples"], "supers": i["supers"]}), chat_enabled=True)
    for t, u, x in msgs:
        det.feed(t, u, x)
    det.tick(max(t_hi, msgs[-1][0]) + 2 * bsec)
    for s in spikes:
        s["vod_offset"] = s["wall_ts"]
        s["effective_min_messages"] = d["min_messages"]
    return spikes, buckets


def _spike_base(key: str, off: float, source: str, hook: str, audio_z=None) -> dict:
    return {"channel": key, "wall_ts": off, "source": source, "count": 0, "users": 0, "unique_ratio": 0.0,
            "baseline_mean": 0.0, "chat_z": 0.0, "top_tokens": [], "samples": [], "superchats": 0, "hook": hook,
            "mix": {}, "audio_z": None if audio_z is None else round(audio_z, 2)}


def _curve_max(curve, a: float, b: float) -> float:
    """Highest attention curve value in file seconds [a, b] (the curve is on a 1 s grid from 0)."""
    if not curve:
        return 0.0
    i, j = max(0, int(a)), min(len(curve) - 1, int(b))
    return max((curve[k]["v"] for k in range(i, j + 1)), default=0.0)


def build_candidates(chat_spikes: list[dict], peaks: list[tuple[float, float]], zs, msgs: list, *, key: str,
                     dl_start: float, dl_end: float, dcfg, max_clips: int, pool: int | None = None,
                     min_gap: float = MIN_GAP, discovery_every: float = DISCOVERY_EVERY, curve: list[dict] | None = None,
                     senses_peaks: list[dict] | None = None, transcript: list[dict] | None = None,
                     transcript_gap: float = 40.0, replayed: list | None = None, edited: bool = False) -> list[dict]:
    """Merge chat spikes, audio-only peaks, attention (senses) peaks, transcript segments and (if too few) discovery
    windows into a ranked, gap-separated list of candidates [{offset, source, pre_score, spike}] (offset = VOD seconds;
    transcript candidates also carry "window" = (a, b) in FILE seconds: the segment plus 10 s padding).
    zs/peaks/curve/senses_peaks/transcript are in file time. A chat or audio candidate that sits on an attention peak
    gets a bonus (the curve value); a transcript segment that contains a senses peak gets +1. replayed (replays(), VOD seconds) adds up to
    REPLAY_POINTS; a replayed place becomes a candidate of its own only where the attention curve has a peak as well. edited: a finished video, see WORDLESS."""
    pool = pool or max_clips * 2
    boost = float(getattr(dcfg, "audio_boost", 1.5))
    zt = [p[0] for p in zs]
    lo, hi = dl_start, dl_end
    cands: list[dict] = []
    for s in chat_spikes:
        off = float(s["wall_ts"])
        if not (lo + 3.0 <= off <= hi):
            continue
        f = off - dl_start
        az = _zmax(zs, zt, f - 12, f + 3) if zs else None
        s = dict(s)
        if az is not None:
            s["audio_z"] = round(az, 2)
        s["pre_score"] = spk.pre_score(s, s.get("audio_z"), boost)
        if curve:
            s["senses_v"] = round(_curve_max(curve, f - 12, f + 3), 3)
            s["pre_score"] = round(min(10.0, s["pre_score"] + 1.5 * s["senses_v"]), 1)
        cands.append({"offset": off, "source": "chat", "pre_score": s["pre_score"], "spike": s})
    mt = [m[0] for m in msgs]
    for tf, pz in peaks:
        off = dl_start + tf
        if not (lo + 3.0 <= off <= hi):
            continue
        # chat counts as alive when it was talking around the loud moment; then the chat detector owns that spot
        near = bisect_left(mt, off + 15) - bisect_left(mt, off - 60)
        if near >= 10:
            continue
        sp = _spike_base(key, off, "audio", spk.DEFAULT_HOOK, pz)
        sp["pre_score"] = spk.pre_score(sp, pz, boost)
        if curve:
            sp["senses_v"] = round(_curve_max(curve, tf - 12, tf + 3), 3)
            sp["pre_score"] = round(min(10.0, sp["pre_score"] + 1.5 * sp["senses_v"]), 1)
        cands.append({"offset": off, "source": "audio", "pre_score": sp["pre_score"], "spike": sp})
    covered = [(float(sg["start"]) - brainmod.PAD_S, float(sg["end"]) + brainmod.PAD_S) for sg in transcript or []]
    also = []
    for a, b, _v in sorted(replayed or [], key=lambda r: -r[2])[:max_clips]:
        here = max((p for p in (curve or [])[max(0, int(a - lo)):max(0, int(b - lo))]), key=lambda p: p["v"], default=None)
        if here and here["v"] >= brainmod.S.PEAK:
            also.append(here)
    for p in [*(senses_peaks or []), *also]:
        off = dl_start + float(p["t"])
        if not (lo + 3.0 <= off <= hi) or any(a <= float(p["t"]) <= b for a, b in covered):
            continue                       # a peak inside a transcript segment's window is part of that candidate
        sp = _spike_base(key, off, "senses", "attention peak", None)
        sp["why"] = list(p.get("why") or [])
        sp["senses_v"] = round(float(p["v"]), 3)
        sp["pre_score"] = round(min(10.0, 2.0 + 7.0 * float(p["v"])), 1)
        cands.append({"offset": off, "source": "senses", "pre_score": sp["pre_score"], "spike": sp})
    for sg in transcript or []:
        s0, e0 = float(sg["start"]), float(sg["end"])
        off = dl_start + s0
        if not (lo <= off <= hi):
            continue
        has_peak = any(s0 <= float(p["t"]) <= e0 for p in senses_peaks or [])
        sp = _spike_base(key, off, "transcript", sg.get("hook") or "story", None)
        sp["segment"] = {"start": round(dl_start + s0, 1), "end": round(dl_start + e0, 1), "hook": sg.get("hook", ""),
                         "why": sg.get("why", ""), "score": sg.get("score"), "senses_peak_inside": has_peak}
        sp["pre_score"] = round(min(10.0, float(sg.get("score", 5)) + (1.0 if has_peak else 0.0)), 1)
        cands.append({"offset": off, "source": "transcript", "pre_score": sp["pre_score"], "spike": sp, "gap": transcript_gap,
                      "window": (max(0.0, s0 - brainmod.PAD_S), min(dl_end - dl_start, e0 + brainmod.PAD_S))})
    for c in cands if replayed else []:
        a, b = (c["spike"]["segment"]["start"], c["spike"]["segment"]["end"]) if c["source"] == "transcript" else (c["offset"] - 12, c["offset"] + 3)
        lead = REPLAY_LEAD if c["source"] == "transcript" else 0.0
        c["spike"]["replayed"] = v = max((v for s, e, v in replayed if s < b and e > a - lead), default=0.0)
        c["spike"]["pre_score"] = c["pre_score"] = round(min(10.0, c["pre_score"] + REPLAY_POINTS * v), 1)
    for c in cands if edited and transcript else []:
        if c["source"] != "transcript":
            c["spike"]["pre_score"] = c["pre_score"] = min(WORDLESS, c["pre_score"])
    hot = next((c for c in cands if edited and c["source"] != "transcript" and c["spike"].get("replayed") == 1), None)
    cands = rank(cands, pool, min_gap)
    if hot and len(cands) == pool and all(abs(hot["offset"] - c["offset"]) >= transcript_gap for c in cands):
        cands[-1] = hot                    # the place that is watched again most is always looked at, last
    if len(cands) < max_clips and hi - lo > 60:
        want = pool - len(cands)
        grid = []
        t = lo + discovery_every / 2
        while t <= hi - 20 and len(grid) < 2000:
            grid.append(t)
            t += discovery_every
        grid = [g for g in grid if all(abs(g - c["offset"]) >= min_gap for c in cands)]
        if len(grid) > want:
            step = len(grid) / want
            grid = [grid[int(i * step)] for i in range(want)]
        for g in grid:
            f = g - dl_start
            az = _zmax(zs, zt, f - 12, f + 3) if zs else None
            sp = _spike_base(key, g, "discovery", "first look", az)
            sp["pre_score"] = spk.pre_score(sp, sp.get("audio_z"), boost)
            cands.append({"offset": g, "source": "discovery", "pre_score": sp["pre_score"], "spike": sp})
        cands = rank(cands, pool, min_gap)
    return cands


def rank(cands: list[dict], n: int, min_gap: float = MIN_GAP) -> list[dict]:
    """Best pre-score first; a candidate within min_gap seconds of a better one is dropped (a candidate may carry its own
    smaller "gap", e.g. transcript segments, which are whole stories); keep the top n."""
    order = {"chat": 0, "transcript": 1, "senses": 2, "audio": 3, "discovery": 4}
    kept: list[dict] = []
    for c in sorted(cands, key=lambda c: (-c["pre_score"], -((c.get("spike") or {}).get("replayed") or 0), order.get(c["source"], 5), c["offset"])):
        if all(abs(c["offset"] - k["offset"]) >= min(min_gap, c.get("gap", min_gap), k.get("gap", min_gap)) for k in kept):
            kept.append(c)
            if len(kept) >= n:
                break
    return kept


def build_rows(a: float, b: float, dl_start: float, buckets: list[dict], zs, zt, step: float = 5.0) -> list[dict]:
    """The same 5 s timeline rows the live cutter gives the AI (t relative to window start, a/b in file seconds)."""
    n = max(1, int((b - a) // step) + (1 if (b - a) % step else 0))
    rows = [{"t": i * step, "count": 0, "users": 0, "tokens": {}, "samples": [], "audio_z": None, "supers": 0}
            for i in range(n)]
    for bk in buckets:
        t = (bk["start"] + bk["end"]) / 2 - dl_start - a
        if not 0 <= t < n * step:
            continue
        r = rows[int(t // step)]
        r["count"] += bk["count"]
        r["users"] += bk["users"]
        r["supers"] += bk["supers"]
        for tok, c in bk["top"]:
            r["tokens"][tok] = r["tokens"].get(tok, 0) + c
        r["samples"] += bk["samples"]
    i, j = bisect_left(zt, a), bisect_left(zt, b)
    for k in range(i, j):
        t, _db, z = zs[k]
        r = rows[min(n - 1, int((t - a) // step))]
        r["audio_z"] = max(z, r["audio_z"]) if r["audio_z"] is not None else z
    for r in rows:
        r["top"] = sorted(r.pop("tokens").items(), key=lambda kv: -kv[1])[:4]
        r["samples"] = r["samples"][:3]
    return rows


# ---------------------------------------------------------------------------------------------- the attention brain
def youtube_words(meta: dict, workdir: Path, dl_start: float, dl_dur: float) -> tuple[list[tuple[str, float, float]], str]:
    """(words in file seconds, language) of YouTube's own captions in the language that is spoken (the track "<language>-orig"), free.
    ([], "") when there are none or YouTube does not answer. Only for finding moments: the captions of a clip are made from its sound."""
    try:
        yt = find_bin("yt-dlp")
        r = subprocess.run([yt or "yt-dlp", "--ignore-config", *srcmod.yt_ytdlp_args(), "--skip-download", "--no-playlist", "--no-warnings", "--write-subs", "--write-auto-subs", "--sub-langs", ".*-orig",
                            "--sub-format", "json3", "-o", str(workdir / "yt.%(ext)s"), meta["url"]], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, **popen_kwargs(low=False))
        f = next(iter(sorted(workdir.glob("yt.*-orig.json3"))), None)
        if not f:
            log.info("%s has no captions of YouTube: %s", meta["vid"], r.stderr.strip()[-200:] or "no track in the spoken language")
            return [], ""
        rows = []
        for e in json.loads(f.read_text(encoding="utf-8")).get("events") or []:
            for s in e.get("segs") or []:
                t = re.sub(r"\[[^\]]*\]|[>\u266a]+", "", s.get("utf8") or "").strip()         # [Music], [ __ ], >> for another speaker
                if t:
                    rows.append((t, (e["tStartMs"] + s.get("tOffsetMs", 0)) / 1000 - dl_start))
        rows.sort(key=lambda x: x[1])
        ends = [*(b for _t, b in rows[1:]), dl_dur]
        return [(t, round(a, 2), round(max(a + 0.05, min(b, a + 0.6)), 2)) for (t, a), b in zip(rows, ends) if 0 <= a < dl_dur], f.name.split(".")[1].removesuffix("-orig")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as e:
        log.warning("%s: the captions of YouTube could not be read: %s", meta.get("vid"), str(e)[:200])
        return [], ""


def _brain_scan(cfg, ctl: JobCtl, job: dict, pack, vod_path: Path, dl_start: float, dl_dur: float, key: str, lang: str,
                zs, buckets: list[dict], workdir: Path, free: dict | None = None) -> dict:
    """Optional whole-file passes: transcript scan (pack [detect] transcript_scan = true: whisper once, then Claude over the
    text) and the senses scan (vod_budget). free = the video on YouTube (resolve_meta), read by its own captions and never transcribed as a whole. Returns {"kw": build_candidates kwargs, "info": timings}. Never raises (a failed
    pass only means fewer candidate sources); cancellation and shutdown still propagate."""
    kw: dict = {}
    info: dict = {"vod_budget": brainmod.budget(cfg, "vod"), "transcript_scan": bool(pack.transcript_scan or free)}
    words: list = []
    heard: dict = {}
    if pack.transcript_scan or free:
        try:
            t0 = time.time()
            if free:
                ctl.tick("finding_moments", "Reading YouTube's captions", 0.45)
                words, said = youtube_words(free, workdir, dl_start, dl_dur)
                lang = said or lang
            else:
                ctl.tick("finding_moments", "Transcribing the audio for the transcript scan", 0.45)
                words = brainmod.transcribe_full(cfg, vod_path, dl_dur, workdir, lang, heard)
            info["transcribe_seconds"] = round(time.time() - t0, 1)
            info["words"] = len(words)
            ctl.check()
            if words:
                t1 = time.time()
                segs = brainmod.transcript_scan(
                    cfg, pack, words, dl_dur, lang, check=ctl.check,
                    progress=lambda f: ctl.tick("finding_moments", f"Reading the transcript {int(f * 100)}%", 0.45 + 0.03 * f))
                kw["transcript"] = segs
                info["transcript_seconds"] = round(time.time() - t1, 1)
                info["transcript_segments"] = len(segs)
            else:
                log.warning("%s: transcript scan skipped: no transcript (%s)", job["id"], "no captions on YouTube" if free else "whisper unavailable or no speech")
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if "exited 143" in str(e) or "exited -15" in str(e):
                raise Stopped(str(e)) from e
            log.warning("%s: transcript scan failed: %s", job["id"], e)
    bud = brainmod.budget(cfg, "vod")
    if bud != "off":
        try:
            t0 = time.time()
            crop = None
            if cfg.ai.enabled:
                from . import cutter
                try:
                    box = cutter.find_facecam(cfg, {"key": key}, vod_path, dl_dur * 0.5, workdir)
                    crop = brainmod._crop_px(vod_path, box) if box else None
                except Exception as e:  # noqa: BLE001
                    log.warning("%s: facecam for the senses scan failed: %s", job["id"], e)
            chat_pts = []
            for bk in buckets:
                mid = (bk["start"] + bk["end"]) / 2 - dl_start
                for k in range(5):
                    chat_pts.append({"t": mid - 2.5 + k + 0.5, "v": bk["count"] / 5.0})
            loud_pts = [{"t": t, "v": z} for t, _db, z in zs]
            ctl.tick("finding_moments", "Watching and listening (attention scan)", 0.48)
            res = brainmod.scan_video(
                cfg, vod_path, dl_dur, bud, pack.sense_weights, chat_pts, loud_pts, words or None, crop,
                tick=lambda f: ctl.tick("finding_moments", f"Attention scan {int(f * 100)}%", 0.48 + 0.04 * f), check=ctl.check)
            n_want = max(6, int(job.get("max_clips") or 0) * 3)
            kw["curve"] = res["curve"]
            kw["senses_peaks"] = res["peaks"][:n_want]
            info.update(senses_seconds=round(time.time() - t0, 1), senses_timing=res["timing"], senses_reason=res["reason"],
                        attention_peaks=len(kw["senses_peaks"]), facecam_crop=crop)
            log.info("%s: attention scan of %.0fs in %.0fs %s%s", job["id"], dl_dur, time.time() - t0, res["timing"],
                     f" ({res['reason']})" if res["reason"] else "")
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("%s: attention scan failed: %s", job["id"], e)
    return {"kw": kw, "info": info, "words": [] if free else words, "heard": heard}


# ---------------------------------------------------------------------------------------------- the job
def _clip_id(key: str, stamp_wall: float, off: float) -> str:
    return f"{key}-{datetime.fromtimestamp(stamp_wall).strftime('%Y%m%d-%H%M%S')}-{int(off)}"


def _window_words(words, heard: dict, a: float, b: float) -> tuple[list, dict]:
    """The part a to b of a whole-file transcript, in window seconds, so this audio is not sent a second time."""
    def cut(rows):
        return [(t, max(0.0, s - a), min(b, e) - a) for t, s, e in rows if e > a and s < b]
    return cut(words), {**heard, "events": cut(heard.get("events") or []), "raw": cut(heard.get("raw") or []), "unsure": cut(heard.get("unsure") or [])}


def _pipeline(cfg, store, ctl: JobCtl, job: dict, workdir: Path) -> dict:
    from . import cutter
    t_job = time.time()
    info = parse_vod_url(job["url"])
    ctl.tick("downloading", "Looking up the video", 0.01)
    meta = resolve_meta(info)
    dur_total = float(meta.get("duration") or 0.0)
    start = float(job.get("start") or 0.0)
    end = float(job["end"]) if job.get("end") else dur_total
    if dur_total and end > dur_total:
        end = dur_total
    if not end:
        raise RuntimeError("could not tell how long the video is: give --end")
    if end - start < 30:
        raise ValueError(f"range {hms(start)} to {hms(end)} is shorter than 30 seconds (video is {hms(dur_total)})")
    span = end - start
    src = configured_source(cfg, meta)
    display = job.get("name") or srcmod.derive_display_name(src, meta.get("streamer") or "")
    lang = (job.get("lang") or (src.lang if src else "en") or "en").lower()
    handle = srcmod._safe(meta.get("handle") or meta.get("streamer") or "unknown")
    key = f"vod-{src.key}" if src else f"vod-{meta['platform']}-{handle}"
    dcfg = srcmod.detect_cfg(cfg, src) if src else cfg.detect
    max_clips = int(job.get("max_clips") or max(3, min(20, round(span / 600))))
    ctl.set(title=meta["title"], streamer=display, duration=dur_total, game=meta.get("game"),
            stage=f"{display}: {hms(start)} to {hms(end)} of {hms(dur_total)}")
    log.info("%s: %s | %s | %s | game=%r | range %s-%s | max %d clips", job["id"], meta["platform"], display,
             meta["title"][:60], meta.get("game"), hms(start), hms(end), max_clips)

    # disk space guard (720p60 is roughly 0.9 MB/s)
    rate = 0.25e6 if meta["platform"] == "youtube" else 0.95e6
    free = shutil.disk_usage(cfg.data_dir).free
    if span * rate * 1.15 > free:
        raise RuntimeError(f"not enough free disk space: ~{span * rate / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free "
                           "(use --start/--end to clip a shorter range)")

    st = {"dl": 0.0, "dl_text": "", "chat": 0.0, "chat_done": False}
    abort_chat = threading.Event()

    def publish(status="downloading"):
        extra = "" if st["chat_done"] else f" | chat replay {int(st['chat'] * 100)}%"
        ctl.tick(status, (st["dl_text"] or "Downloading") + extra, 0.02 + 0.38 * st["dl"])

    def dl_progress(done, expected):
        st["dl"] = done / max(expected, 1.0)
        st["dl_text"] = f"Downloading video {hms(done)} of {hms(expected)}"
        publish()

    # --- chat replay (parallel with the download) -------------------------------------------------
    chat = {"msgs": None, "error": None}
    chat_lo = max(0.0, start - PREROLL)

    def chat_check():
        if abort_chat.is_set():
            raise vodchat.Cancelled("chat fetch aborted")
        ctl.check()

    def chat_prog(f):
        st["chat"] = f
        if st["dl"] >= 0.999:
            ctl.tick("reading_chat", f"Reading chat replay {int(f * 100)}%", 0.4)

    def chat_worker():
        try:
            chat["msgs"] = vodchat.fetch(meta, chat_lo, end, chat_check, chat_prog)
        except vodchat.ChatUnavailable as e:
            chat["error"] = str(e)
        except vodchat.Cancelled:
            chat["error"] = "aborted"
        except Exception as e:  # noqa: BLE001
            chat["error"] = f"{type(e).__name__}: {e}"
            log.warning("chat replay failed: %s", e)
        finally:
            st["chat_done"] = True

    chat_thread = threading.Thread(target=chat_worker, daemon=True, name="vod-chat")
    chat_thread.start()

    # --- download ----------------------------------------------------------------------------------
    t0 = time.time()
    try:
        dl = download(cfg, ctl, meta, start, end, workdir, dl_progress)
    except BaseException as e:      # else the chat goes on, writes "reading chat" into the ended job, and the queue waits for it
        abort_chat.set()
        chat_thread.join(20)
        if type(e) is RuntimeError and (meta.get("air_end") or 0) > time.time() - 86400:
            raise NotReady(str(e)) from e
        raise
    ctl.has_video = True
    vod_path: Path = dl["file"]
    dl_start, dl_dur = float(dl["dl_start"]), float(dl["dl_dur"])
    dl_end = dl_start + dl_dur
    log.info("%s: downloaded %s (%s) in %.0fs; file starts at VOD %s, %s long", job["id"], vod_path.name, dl["how"],
             time.time() - t0, hms(dl_start), hms(dl_dur))
    st["dl"] = 1.0
    deadline = time.time() + float(_opt(cfg, "chat_timeout", 1800))
    while chat_thread.is_alive():
        ctl.tick("reading_chat", f"Reading chat replay {int(st['chat'] * 100)}%", 0.4)
        if time.time() > deadline:
            abort_chat.set()
            chat["error"] = "chat replay timed out"
        chat_thread.join(timeout=1.0)
        ctl.check()
    msgs = chat["msgs"]
    if msgs:
        vodchat.save(msgs, workdir / "chat.jsonl")
        chat_note = f"{len(msgs)} messages"
    else:
        chat_note = f"unavailable ({chat['error'] or 'no messages in range'})"
        msgs = []
    log.info("%s: chat replay: %s", job["id"], chat_note)
    ctl.set(chat=chat_note)

    # --- find moments -----------------------------------------------------------------------------
    ctl.tick("finding_moments", "Measuring audio loudness", 0.41)
    pts = loudness(vod_path, ctl.check, lambda f: ctl.tick("finding_moments", f"Measuring audio loudness {int(f * 100)}%",
                                                           0.41 + 0.04 * f), dl_dur)
    zs = audio_z(pts)
    zt = [p[0] for p in zs]
    ctl.tick("finding_moments", "Finding moments", 0.45)
    chat_spikes, buckets = detect_chat_spikes(msgs, dcfg, key, end) if msgs else ([], [])
    peaks = audio_peaks(zs, float(dcfg.audio_sigma)) if getattr(dcfg, "audio", True) else []
    pool = max_clips * 2
    pack = niches.get(cfg, niches.resolve(cfg, job.get("niche") or "", meta.get("game") or "", meta["title"],
                                          source=getattr(src, "niche", "") if src else ""))
    brain_extra = _brain_scan(cfg, ctl, job, pack, vod_path, dl_start, dl_dur, key, lang, zs, buckets, workdir,
                              meta if meta["platform"] == "youtube" and (job.get("maker") or not msgs and not pack.transcript_scan) else None)
    cands = build_candidates(chat_spikes, peaks, zs, msgs, key=key, dl_start=dl_start, dl_end=dl_end, dcfg=dcfg,
                             max_clips=max_clips, pool=pool, replayed=meta.get("replayed"), edited=bool(job.get("maker")), **brain_extra["kw"])
    n_by = {s: sum(1 for c in cands if c["source"] == s) for s in ("chat", "audio", "senses", "transcript", "discovery")}
    log.info("%s: %d chat spikes, %d audio peaks, %d attention peaks, %d transcript segments -> %d candidates %s",
             job["id"], len(chat_spikes), len(peaks), len(brain_extra["kw"].get("senses_peaks") or []),
             len(brain_extra["kw"].get("transcript") or []), len(cands), n_by)
    (workdir / "candidates.json").write_text(json.dumps(
        [{k: c[k] for k in ("offset", "source", "pre_score")} | {"at": hms(c["offset"])} for c in cands], indent=1))
    ctl.set(stage=f"{len(cands)} candidate moments ({n_by['chat']} chat, {n_by['audio']} audio, {n_by['senses']} attention, "
                  f"{n_by['transcript']} transcript, {n_by['discovery']} discovery); chat: {chat_note}")

    maker = job.get("maker")
    if maker:
        from . import imports, makers
        if imports.captioned(cfg, vod_path, dl_dur, workdir):         # the same words twice are hard to read
            cfg = copy.copy(cfg)
            cfg.captions = copy.copy(cfg.captions)
            cfg.captions.enabled = False

    # --- render ---------------------------------------------------------------------------------------
    c = cfg.clip
    earlier = [(json.loads(m["spike_json"] or "{}").get("wall_ts") or 0.0, m) for m in store.moments(key, job["id"])]
    made = [m["id"] for _w, m in earlier if m["vod_job"] == job["id"] and m["status"] != "skipped"
            and not (m["status"] == "rejected" and str(m["error"] or "").startswith("score "))]
    if made:
        ctl.set(clips_made=len(made), clip_ids=list(made))
    rejected = skipped = errors = 0
    results: list[dict] = []
    stamp_base = meta.get("air_start") or float(job.get("created") or time.time())
    given_up, late = list(job.get("no_answer") or []), []       # moments Claude did not answer while it answered others
    for n, cand in enumerate(cands, 1):
        if len(made) >= max_clips:
            break
        ctl.check()
        off = cand["offset"]
        f = off - dl_start
        if cand.get("window"):                       # transcript segment: the segment plus padding
            a, b = cand["window"]
        else:
            a, b = max(0.0, f - c.context_before), min(dl_dur, f + c.context_after)
        wlen = b - a
        if wlen < c.min_seconds:
            continue
        spike = dict(cand["spike"])
        wall = stamp_base + off
        if any(abs(w - wall) < SAME_MOMENT for w, _m in earlier):
            log.info("%s: moment at %s was cut before: left as it is", job["id"], hms(off))
            continue
        spike["wall_ts"] = wall
        spike.update(vod=True, aired=bool(meta.get("air_start")), vod_job=job["id"], vod_offset=round(off, 1), chat_replay=bool(msgs))
        cid = _clip_id(key, wall, off)
        if cid in given_up:
            continue
        ctl.set(status="rendering", stage=f"Moment {n}/{len(cands)} at {hms(off)} ({cand['source']}, {len(made)}/{max_clips} clips)",       # not tick: it leaves out
                progress=round(0.52 + 0.47 * len(made) / max_clips, 3))                                                              # what comes right after another write
        ctx = cutter.make_ctx(cfg, key, meta["platform"], display, meta.get("game") or "", meta["title"],
                              moment_url(meta, off - 12), spike, handle, niche=job.get("niche") or "",
                              source_niche=getattr(src, "niche", "") if src else "")
        ctx["spike_rel"] = f - a
        ctx["ai_wait"] = ctl.on_stop == "requeue"
        ctx["lang"] = lang
        ctx["star"] = bool(getattr(src, "star", False)) if src else False
        ctx["yt_channel"] = getattr(src, "yt_channel", "main") if src else "main"
        ctx["timeline"] = build_rows(a, b, dl_start, buckets, zs, zt)
        ctx["chat"] = message.replay(msgs, dl_start + a, dl_start + b)
        ctx["vod"] = {"job": job["id"], "offset": round(off, 1), "source_url": meta["url"], "uploaded": bool(meta.get("uploaded")), "maker": bool(maker)}
        ctx["extra_cols"] = {"origin": "vod", "vod_job": job["id"]}          # in the first write: killed after it, it would look like a live clip
        if maker:
            credit = makers.credit(cfg, meta)
            ctx.update(story_check=lambda _decision: ctl.check(), note={"maker": {**maker, "credit": credit}}, credit=credit, face=[0.5, 0.5, 0.0, 0.0])         # the scenes change: the middle, no webcam
        if brain_extra.get("words"):
            ctx["given_words"] = _window_words(brain_extra["words"], brain_extra["heard"], a, b)
        seg = spike.get("segment")
        if seg:
            ctx["scan_hint"] = (f'The transcript scan suggested the segment t={seg["start"] - dl_start - a:.0f} to t={seg["end"] - dl_start - a:.0f} '
                                f'("{str(seg.get("hook") or "")[:100]}"): {str(seg.get("why") or "")[:200]} It can be wrong; judge the '
                                f'frames and the transcript yourself.')
        again = [(s, e, v) for s, e, v in meta.get("replayed") or [] if s < dl_start + b and e > dl_start + a and v >= 0.5 and e - s <= 60]
        if again:
            s, e, _v = max(again, key=lambda r: r[2])
            ctx["scan_hint"] = f"{ctx.get('scan_hint') or ''}\nViewers of the whole video watched t={max(0, s - dl_start - a):.0f} to t={min(wlen, e - dl_start - a):.0f} again more than most of it.".strip()
        try:
            dec = cutter.analyse_and_render(cfg, store, cid, ctx, vod_path, a, wlen)
        except cutter.ShutdownInterrupt as e:
            raise Stopped(str(e)) from e
        except vodchat.Cancelled:
            raise
        except Exception as e:
            if isinstance(e, cutter.NoAnswer):
                if not e.this_clip and (cid != job.get("stuck") or cid in late):
                    ctl.set(stuck=(late or [cid])[0])
                    raise
                # the moment that ended the last try as well may be the broken one: another is asked before Claude counts as down
                if (e.once_more or not e.this_clip) and cid not in late:       # after all the others
                    late.append(cid)
                    cands.append(cand)
                    continue
                given_up.append(cid)
                ctl.set(no_answer=given_up)
            errors += 1
            log.exception("%s: moment at %s failed", job["id"], hms(off))
            continue
        st_ = dec.get("status")
        try:
            if st_ != "kept":
                store.mark_vod(cid, job["id"])
        except Exception:
            log.exception("could not tag %s as a VOD clip", cid)
        results.append({"id": cid, "offset": off, "status": st_, "score": dec.get("score"), "title": dec.get("title"),
                        "source": cand["source"], "path": dec.get("path"),
                        "brain_score": dec.get("brain_score"), "brain": dec.get("brain"),
                        "senses": dec.get("senses"), "senses_timing": ctx.get("senses_timing")})
        if st_ == "pending":
            made.append(cid)
            ctl.set(clips_made=len(made), clip_ids=list(made))
        elif st_ == "rejected":
            rejected += 1
        else:
            skipped += 1
        ctl.set(rejected=rejected, skipped=skipped)
    from . import story
    if cfg.story.per_day and not maker:         # a story would be a second clip of the same video
        ctl.set(stage="Looking for moments that belong together")
        try:
            story.from_vod(cfg, store, job["id"], vod_path, stamp_base + dl_start)
        except cutter.NoAnswer as e:
            if int(job.get("story_waits") or 0) >= STORY_TRIES:         # the clips are made: a job does not fail for its story
                log.warning("%s: no story, the AI gave no answer: %s", job["id"], str(e)[:200])
            else:
                e.count = "story_waits"         # a count of its own: the clips keep theirs
                raise
    summary = {"job": job["id"], "url": meta["url"], "title": meta["title"], "streamer": display, "game": meta.get("game"),
               "range": [start, end], "download": dl["how"], "chat": chat_note, "candidates": n_by,
               "brain_scan": brain_extra["info"], "clips_made": len(made), "rejected": rejected, "skipped": skipped, "errors": errors,
               "results": results, "seconds": round(time.time() - t_job)}
    return summary


def run_job(cfg, store, job_id: str, stop: threading.Event | None = None, on_stop: str = "requeue") -> dict:
    """Run one claimed job to the end (any exception is recorded on the job). Returns the final public job dict."""
    from . import cutter        # it imports this module
    stop = stop or threading.Event()
    ctl = JobCtl(cfg, job_id, stop, on_stop)
    workdir = cfg.data_dir / "vods" / job_id
    job = ctl.get()
    cfg = audience.marked(cfg, job.get("viewers"))
    gameplay_job = job.get("kind") == "gameplay"
    if not gameplay_job:                    # a gameplay job carries on with the download it has
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    summary: dict = {}
    try:
        if gameplay_job:
            from . import finder, gameplay
            done = (finder.fetch if job.get("found") else gameplay.ingest)(cfg, store, ctl, job, workdir)["stage"]
        elif job.get("kind") == "tiktok":
            from . import imports
            done = (summary := imports.run(cfg, store, ctl, job, workdir))["stage"]
        else:
            if job.get("maker"):
                ctl.check()
            summary = _pipeline(cfg, store, ctl, job, workdir)
            n = summary["clips_made"]
            done = (f"Done: {n} clip{'s' if n != 1 else ''} in the review queue"
                    + (f" ({summary['rejected']} low score kept as rejected)" if summary["rejected"] else ""))
        ctl.set(force=True, status="done", progress=1.0, finished=time.time(), error=None, stage=done)
    except Paused:
        ctl.set(force=True, status="queued", stage="Paused, a more urgent job goes first", progress=0.0, owner_pid=None)
        log.info("%s: paused for a past stream", job_id)
    except Stopped:
        if on_stop == "cancel":
            ctl.set(force=True, status="cancelled", stage="Cancelled", finished=time.time())
        else:
            ctl.set(force=True, status="queued", stage="Interrupted, will resume", progress=0.0, owner_pid=None)
            if crash.out_of_memory():          # the service stops in the normal way after that
                with _txn(cfg) as jobs:
                    if (j := jobs.get(job_id)) and j["status"] == "queued":
                        _after_crash(cfg, j, time.time())
            log.info("%s: interrupted by shutdown, back in the queue", job_id)
    except vodchat.Cancelled:
        ctl.set(force=True, status="cancelled", stage="Cancelled", finished=time.time())
        log.info("%s: cancelled", job_id)
    except cutter.NoAnswer as e:            # clips that are made already stay, the next try goes on after them
        count = getattr(e, "count", "waits")
        n = int(job.get(count) or 0)
        log.warning("%s: no answer of the AI (try %d): %s", job_id, n + 1, str(e)[:200])
        if n < 8:
            ctl.set(force=True, status="queued", stage="Claude does not answer. Clipper tries again by itself.", progress=0.0, owner_pid=None,
                    not_before=time.time() + min(4 * 3600.0, 1800.0 * 2 ** n), **{count: n + 1})
        else:
            ctl.set(force=True, status="failed", stage="Failed", error="Claude did not answer for a day.", finished=time.time())
    except Exception as e:  # noqa: BLE001
        n, early = int(job.get("misses") or 0), isinstance(e, NotReady)
        # nobody is there to start it again, and it used a place of the day. ValueError = this video can never be used
        if early or (job.get("auto") or job.get("maker")) and not ctl.has_video and (type(e) is not ValueError or "not a bot" in str(e)) and n < 3:
            log.warning("%s: the video did not come (try %d): %s", job_id, n + 1, str(e)[:300])
            ctl.set(force=True, status="queued", progress=0.0, owner_pid=None, misses=n + (not early), not_before=time.time() + 1800.0 * (1 if early else 2 ** n),
                    stage="YouTube is still preparing this stream. Clipper tries again every 30 minutes." if early else "YouTube does not give the video. Clipper tries again by itself.")
        else:
            plain = getattr(e, "plain", False)          # already in the user's words
            log.warning("%s: failed: %s", job_id, e, exc_info=not plain)
            with contextlib.suppress(Exception):
                ctl.set(force=True, status="failed", stage="Failed", error=(str(e) if plain else f"{type(e).__name__}: {e}")[:500],
                        finished=time.time())
    finally:
        keep = bool(_opt(cfg, "keep_video", False))
        for name in ("cal.ts", "full.ts") + (() if keep else ("vod.ts",)):
            (workdir / name).unlink(missing_ok=True)
        for f in workdir.glob("ytdl.*"):          # of a download that failed: it can be several GB
            f.unlink(missing_ok=True)
        try:
            j = get_job(cfg, job_id) or {}
            if not gameplay_job:
                (workdir / "job.json").write_text(json.dumps({"job": j, "summary": summary}, indent=1, default=str,
                                                             ensure_ascii=False), encoding="utf-8")
            elif j.get("status") != "queued":
                shutil.rmtree(workdir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            log.exception("could not write job.json")
    return get_job(cfg, job_id) or {}


class VodWorker(threading.Thread):
    """Runs queued VOD jobs one at a time inside the watcher process. Survives errors per job; jobs left running by
    a crash are re-queued on start."""

    def __init__(self, cfg, store, stop: threading.Event):
        super().__init__(daemon=True, name="vod-worker")
        self.cfg, self.store, self.stop_evt = cfg, store, stop
        self.current: str | None = None

    def run(self):
        try:
            recover(self.cfg)
        except Exception:  # noqa: BLE001
            log.exception("vod recovery failed")
        from . import fill, finder, gameplay, makers, scout
        idle = [gameplay, fill, makers, scout, finder]
        while not self.stop_evt.is_set():
            try:
                fill.withdraw(self.cfg)
                makers.withdraw(self.cfg)
                jid = _claim_next(self.cfg)
            except Exception:  # noqa: BLE001
                log.exception("vod queue read failed")
                self.stop_evt.wait(5)
                continue
            if not jid:
                idle[0].idle(self.cfg, self.store)              # one at a time: a job of the user waits for one of them at most
                idle.append(idle.pop(0))
                self.stop_evt.wait(0 if idle[0] is not gameplay else 3)
                continue
            self.current = jid
            try:
                run_job(self.cfg, self.store, jid, self.stop_evt)
            except Exception:  # noqa: BLE001
                log.exception("vod job %s crashed", jid)
            finally:
                self.current = None


# ---------------------------------------------------------------------------------------------- CLI
def _fmt_job(j: dict) -> str:
    when = datetime.fromtimestamp(j["created"]).strftime("%m-%d %H:%M") if j.get("created") else ""
    title = (j.get("title") or j["url"])[:48]
    err = f"  ERROR {j['error'][:80]}" if j.get("error") else ""
    return (f"{j['id']}  {j['status']:<15} {int((j.get('progress') or 0) * 100):3d}%  {when}  "
            f"{j.get('streamer') or j['platform']}: {title}  clips={j['clips_made']}{err}")


def cli(cfg, args) -> int:
    """`python -m clipper vod ...`: args has url, name, lang, start, end, max_clips, now, list, cancel."""
    g = lambda k, d=None: getattr(args, k, d)  # noqa: E731
    if g("list"):
        jobs = list_jobs(cfg)
        if not jobs:
            print("no VOD jobs yet")
        for j in jobs:
            print(_fmt_job(j))
            if j["status"] in RUNNING:
                print(f"      {j['stage']}")
        return 0
    if g("cancel"):
        ok = cancel(cfg, g("cancel"))
        print(f"cancel requested for {g('cancel')}" if ok else f"{g('cancel')}: not found or already finished")
        return 0 if ok else 1
    if not g("url"):
        print("give a link to a finished stream (Twitch VOD, YouTube video / past live, Kick VOD), or --list / --cancel ID")
        return 2
    kw = dict(name=g("name"), lang=g("lang"), start=g("start"), end=g("end"), max_clips=g("max_clips"),
              niche=g("niche"))
    if not g("now"):
        jid = submit(cfg, g("url"), **kw)
        print(f"queued {jid}\nthe watcher (python -m clipper watch) runs it; add --now to run it in the foreground; "
              f"check with: python -m clipper vod --list")
        return 0
    from .store import Store
    with contextlib.suppress(Exception):
        os.nice(10)         # foreground jobs also run at low priority so live recording is never starved
    store = Store(cfg.db_path)
    jid = _submit(cfg, g("url"), status="downloading", owner=os.getpid(), **kw)
    stop = threading.Event()
    old = signal.signal(signal.SIGINT, lambda *_: stop.set())
    print(f"running {jid} in the foreground (Ctrl+C cancels)")
    done = threading.Event()

    def printer():
        last = None
        while not done.wait(2):
            j = get_job(cfg, jid)
            if not j:
                return
            line = f"[{int(j['progress'] * 100):3d}%] {j['status']}: {j['stage']}"
            if line != last:
                print(line, flush=True)
                last = line
    threading.Thread(target=printer, daemon=True).start()
    try:
        j = run_job(cfg, store, jid, stop, on_stop="cancel")
    finally:
        done.set()
        signal.signal(signal.SIGINT, old)
    print(f"\n{_fmt_job(j)}\n{j.get('stage', '')}")
    if j.get("status") == "queued":
        print("It stays in the queue: the watcher (python -m clipper watch) tries it again.")
    for cid in j.get("clip_ids", []):
        print(f"  clip {cid}: {cfg.clips_dir / cid / 'clip.mp4'}")
    return 0 if j.get("status") == "done" else 1
