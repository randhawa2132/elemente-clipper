"""The gameplay half of the split layout: YouTube videos the user pastes, cut ahead of time into 30 s pieces on the USB
drive, and handed out to new clips so that every category and video gets its turn.

A pasted link is a job in the past-stream queue (clipper/vod.py, kind "gameplay"), so only one heavy job runs at a time and
a past stream always goes first. The file of a piece is stored before its row, so a row without a file means the file was
lost. Clips render from their own copy: a slow, full or missing drive can cost a clip its gameplay, never the clip."""
from __future__ import annotations

import contextlib
import errno
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import cutter, display, storage, vod
from . import platform_utils as pu
from .config import find_bin, write_text_atomic

log = logging.getLogger("clipper.gameplay")

CATEGORIES = {"asmr": "ASMR", "subway": "Subway Surfers", "minecraft": "Minecraft", "gta": "GTA gameplay",
              "gta_mini": "GTA minigames", "roblox": "Roblox", "temple": "Temple Run", "other": "Other"}
HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be")
VID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
PIECE_H = 1152                  # 60% of the picture; the 50/50 layout crops it further
POSITIONS = {"upper": 0.0, "middle": 0.5, "lower": 1.0}      # the part of a portrait video that clips show; "auto" = gameplay_sources.at
WHATS = {"challenge": "Challenge", "letters": "Letters", "power": "Power-up", "miss": "Near miss", "plain": "Plain play"}
RANK = {"challenge": 0, "letters": 1, "power": 2, "miss": 2}    # what clips get first; plain play last
SEASONS = {"winter": (11, 12, 1, 2), "halloween": (10,), "easter": (3, 4)}      # months in which such a look is nothing odd
COINS = re.compile(r"\b(no|0|zero|without)\s+coins?\b|\bno-?coins?\b", re.I)
MAX_LINKS = 10
MIN_S, MAX_S = 30, 3600
MIN_SIDE, MAX_SIDE = 720, 1080  # the shorter side of the video
MAX_BYTES = 3_000_000_000
SPARE_BYTES = 5_000_000_000     # stays free on the server disk
PIECE_BYTES = 32 * 1024 * 1024  # one cluster of the drive
LIST_S = 5
COPY_S = 20                     # a clip waits this long for one piece (normally about 1 s)
STORE_S = 180
DOWNLOAD_S = 2 * 3600
PACE_DAYS = 7
TIDY_S = 600
DRIVE_FAILED = "The USB drive stopped working. Check it and try again."
NO_PIECES = "This clip has no gameplay because the gameplay library is empty."
KINDS_OFF = "This clip has no gameplay because nothing is left of the kinds that are switched on."
OTHER_DRIVE = "This clip has no gameplay because the pieces are not on this USB drive."
NO_DRIVE = "This clip has no gameplay because the USB drive could not be read."
DAMAGED = "This clip has no gameplay because a piece was damaged. That piece is not used any more."
FAILED = "This clip has no gameplay because the two videos could not be joined."


_TALL = "[aspect_ratio<1][width<=1080]"      # vod.YTDLP_FMT stops at 1080 px of height, which is a 608 px wide portrait video
FMT = (f"bv*[protocol^=m3u8][vcodec^=avc1]{_TALL}+ba[protocol^=m3u8]/b[protocol^=m3u8]{_TALL}/"
       f"bv*[vcodec^=avc1]{_TALL}+ba[ext=m4a]/b{_TALL}/{vod.YTDLP_FMT}")


class GameplayError(ValueError):
    """The message is shown to the user as it is."""
    plain = True


class TryLater(GameplayError):
    """Nothing is wrong with the video itself: the same download can work another time."""


NO_MEMORY = "The computer had too little free memory to prepare this video. Try again later."


# ---------------------------------------------------------------- links and jobs
def parse_link(link: str) -> str:
    """The video id of one YouTube link. Only this id is ever used, never the link itself."""
    raw = str(link or "").strip()
    try:
        u = urlparse(raw if "://" in raw else "https://" + raw)
        bad = (u.scheme not in ("http", "https") or u.hostname not in HOSTS or u.port is not None or u.username is not None
               or u.password is not None or len(raw) > 400)
    except ValueError:
        bad = True
    if bad:
        raise GameplayError("This is not a YouTube link.")
    parts = [p for p in u.path.split("/") if p]
    if u.hostname.endswith("youtu.be"):
        vid = parts[0] if len(parts) == 1 else ""
    elif parts == ["watch"]:
        vid = parse_qs(u.query).get("v", [""])[0]
    elif len(parts) == 2 and parts[0] in ("shorts", "live"):
        vid = parts[1]
    elif parts[:1] == ["playlist"]:
        raise GameplayError("This is a playlist. Open one video in it and paste that link.")
    else:
        vid = ""
    if not VID_RE.fullmatch(vid):
        raise GameplayError("This link does not lead to one YouTube video.")
    return vid


def _active(j: dict) -> bool:
    return j.get("kind") == "gameplay" and j.get("status") not in vod.FINISHED and not j.get("cancel")


def _links(text: str) -> list[str]:
    """The links in a pasted text, without the words and commas around them. No link at all: its lines, to be refused one by one."""
    words = [w.rstrip(".;:!") for w in re.split(r"[\s,<>\"'()]+", text) if re.search(r"://|\w\.\w+/", w)]
    return list(dict.fromkeys(words or filter(None, map(str.strip, text.splitlines()))))


def submit(cfg, store, links: list[str], category: str, permission: bool = False, **extra) -> dict:
    """Queue every good link. {"added": [job ids], "refused": [{"link", "reason"}]}. extra: more fields of the job (finder.py)."""
    links = _links("\n".join(map(str, links)))
    if not links:
        raise GameplayError("Paste at least one YouTube link.")
    if category not in CATEGORIES:
        raise GameplayError("Choose a category.")
    if len(links) > MAX_LINKS:
        raise GameplayError(f"Paste at most {MAX_LINKS} links at a time.")
    why = drive_problem(cfg)
    if why:
        raise GameplayError(why)
    added, refused = [], []
    with vod._txn(cfg) as jobs:                 # one lock around "is it there already?" and "add it"
        for link in links:
            try:
                vid = parse_link(link)
                src = _row(store, "SELECT done FROM gameplay_sources WHERE id=?", vid)
                if src and src["done"]:
                    raise GameplayError("This video is already in your library.")
                if any(_active(j) and j["vid"] == vid for j in jobs.values()):
                    raise GameplayError("This video is already being added.")
            except GameplayError as e:
                refused.append({"link": link[:200], "reason": str(e)})
                continue
            for old in [i for i, j in jobs.items() if j.get("kind") == "gameplay" and j["vid"] == vid and j["status"] in vod.FINISHED]:
                del jobs[old]                   # an earlier try that failed
            added.append(vod.add_job(jobs, **{"kind": "gameplay", "prio": 1, "url": f"https://www.youtube.com/watch?v={vid}", "vid": vid,
                                              "platform": "youtube", "category": category, "permission": bool(permission), **extra}))
    return {"added": added, "refused": refused}


def retry(cfg, job_id: str, permission: bool = False):
    """Put a failed job back in the queue. permission = the user ticked the box for this video."""
    with vod._txn(cfg) as jobs:
        j = jobs.get(job_id)
        if not j or j.get("kind") != "gameplay" or j["status"] != "failed":
            raise GameplayError("This download is not waiting any more. Reload the page.")
        if "permission" in (j.get("needs") or []) and not permission:
            raise GameplayError("Tick the box first.")
        if any(_active(o) and o["vid"] == j["vid"] for o in jobs.values()):
            raise GameplayError("This video is already being added.")
        j.update(status="queued", stage="Queued", error=None, needs=None, progress=0.0, cancel=False, updated=time.time(),
                 permission=bool(j.get("permission") or permission))


def dismiss(cfg, job_id: str):
    """Take a failed job off the page."""
    with vod._txn(cfg) as jobs:
        if (jobs.get(job_id) or {}).get("kind") == "gameplay" and jobs[job_id]["status"] in vod.FINISHED:
            del jobs[job_id]


# ---------------------------------------------------------------- database
def _row(store, sql, *args):
    return store._run(sql, args, "one")


@contextlib.contextmanager
def _tx(store):
    """One write transaction, closed to the other threads and to the other process from its first read on."""
    with store.lock:
        c = store._conn()
        c.isolation_level = None
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        finally:                                # closing without COMMIT rolls back
            c.close()


def file_name(piece_id: str) -> str:
    return piece_id + ".mp4"


# ---------------------------------------------------------------- the drive
_stuck: list[threading.Thread] = []          # reads and writes that did not come back in time


class Hung(storage.Unavailable):
    def __init__(self, thread=None):
        super().__init__("The USB drive does not answer.")
        self.thread = thread


def _timed(fn, seconds: float):
    """fn() in its own thread, so that a drive that hangs holds up nobody longer than `seconds`. One that hangs twice (one time can be
    a single bad file) holds up the next callers not at all."""
    _stuck[:] = [t for t in _stuck if t.is_alive()]
    if len(_stuck) > 1:
        raise Hung
    box: list = []

    def work():
        try:
            box.append((fn(), None))
        except BaseException as e:  # noqa: BLE001  (raised again in the caller)
            box.append((None, e))
    t = threading.Thread(target=work, daemon=True, name="gameplay-usb")
    t.start()
    t.join(seconds)
    if not box:
        _stuck.append(t)
        raise Hung(t)
    if box[0][1]:
        raise box[0][1]
    return box[0][0]


def _problem(st: dict) -> str:
    if not st["set_up"]:
        return "No USB drive is set up, so gameplay cannot be stored."
    if not st["connected"]:
        return "The USB drive is not connected. Plug it in and try again."
    if not st["can_save"]:
        return ("The USB drive is too full for more gameplay. Delete saved videos to make space." if "free" in st["why"] else
                "The USB drive cannot be written to. Take it out, check it and plug it in again.")
    return ""


def drive_problem(cfg) -> str:
    """Why nothing can be added now, "" when all is well."""
    return _problem(storage.status(cfg))


def open_piece(cfg, piece_id: str):
    """The piece's file, opened through the checked folder of the drive."""
    name = storage._name(file_name(piece_id))
    opened = False
    try:
        with storage.usb(cfg, "gameplay") as d:
            opened = True
            return os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=d), "rb")
    except FileNotFoundError:
        if opened:
            raise
        raise storage.Unavailable("This USB drive has no gameplay folder.") from None      # another drive: nothing is lost


def _files(cfg, store) -> set[str]:
    """The names on the drive. A broken piece whose file is away with its drive gets a new chance when the drive is back."""
    def look():
        with storage.usb(cfg, "gameplay") as d:
            return set(os.listdir(d))
    here: set[str] = set()
    try:
        here = _timed(look, LIST_S)
    except FileNotFoundError:
        pass                                     # another drive, without our folder
    except Hung:
        raise
    except storage.Unavailable:
        _new_chance(store, here)
        raise
    _new_chance(store, here)
    return here


def _new_chance(store, here: set[str]):
    for r in store._run("SELECT id FROM gameplay_pieces WHERE state='broken'", (), "all"):
        if file_name(r["id"]) not in here:
            store._run("UPDATE gameplay_pieces SET state='on', slow=0 WHERE id=? AND state='broken'", (r["id"],))


OURS = re.compile(r"(g-[A-Za-z0-9_-]{11}-\d{3})\.mp4")
_next = {"look": 0.0, "tidy": 0.0}


def tidy(cfg, store, now: float | None = None):
    """Delete pieces without a row, left by a kill or by a copy that finished too late. Only the one process that stores pieces
    may call this, between two jobs. Names that are not exactly ours stay, and so does everything younger than TIDY_S."""
    if any(t.is_alive() for t in _stuck):
        return                                   # that may be a copy which is still being written
    names = [n for n in _files(cfg, store) if OURS.fullmatch(n)]
    rows = {file_name(r["id"]) for r in store._run("SELECT id FROM gameplay_pieces", (), "all")}
    if not rows:
        return                                   # a new or restored database must not empty a full drive
    for n in names:
        if n not in rows and (now or time.time()) - _timed(lambda n=n: _mtime(cfg, n), LIST_S) > TIDY_S:
            storage.remove(cfg, "gameplay", n)
            log.info("removed %s from the drive: it is not in the library", n)


def _mtime(cfg, name: str) -> float:
    with storage.usb(cfg, "gameplay") as d:
        return os.stat(name, dir_fd=d, follow_symlinks=False).st_mtime


def idle(cfg, store):
    """Called by the queue worker when there is nothing to do: notice a drive that was changed, and tidy it now and then."""
    now = time.monotonic()
    try:
        if now >= _next["look"] and cfg.storage.usb_mount:
            _next["look"] = now + 60
            _files(cfg, store)
            if now >= _next["tidy"]:
                _next["tidy"] = now + 3600
                tidy(cfg, store)
    except Exception as e:  # noqa: BLE001  (the queue must go on)
        log.debug("gameplay drive: %s", e)


# ---------------------------------------------------------------- the job: download, level, cut, store
def _ytdlp(*args) -> list[str]:
    """yt-dlp over IPv4 (see sources.yt_ytdlp_args), but never signed in: no cookies and no personal config file."""
    yt = find_bin("yt-dlp")
    if not yt:
        raise GameplayError("The downloader (yt-dlp) is missing. Run the installer again.")
    return [yt, "--ignore-config", "--no-cookies", "--no-cookies-from-browser", "-4", "--no-playlist", "--no-warnings",
            "--socket-timeout", "30", "--retries", "3", "-f", FMT, *args]


def _text(v, n: int = 120) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(v or "")).split())[:n]


def _refusal(err: str) -> GameplayError:
    """yt-dlp's error in plain words."""
    e = err.lower()
    for words, kind, text in (
            (("not a bot", "http error 429", "too many requests"), TryLater, "YouTube refused the download for now. Try again in a few hours."),
            (("name resolution", "failed to resolve", "getaddrinfo", "network is unreachable", "no route to host", "timed out", "timeout",
              "connection reset", "service unavailable", "http error 500", "http error 502", "http error 503", "http error 504"), TryLater,
             "The server could not reach YouTube. Check its internet connection, then try again."),
            (("private video",), GameplayError, "This video is private. Choose another one."),
            (("members-only", "members only", "join this channel"), GameplayError, "Only paying members of this channel can watch this video. Choose another one."),
            (("in your country", "geo restriction", "geo-restricted"), GameplayError, "This video is blocked in the server's country. Choose another one."),
            (("copyright grounds",), GameplayError, "This video is blocked because of a copyright claim. Choose another one."),
            (("requested format is not available",), GameplayError, "YouTube does not offer this video in a format Clipper can use. Choose another one."),
            (("age", "sign in"), GameplayError, "YouTube only shows this video to signed-in viewers. Choose another one."),
            (("live event", "premieres in"), TryLater, "This video has not ended yet. Try again later."),
            (("unavailable", "removed", "not available", "terminated"), GameplayError, "This video was removed or cannot be watched here. Choose another one.")):
        if any(re.search(rf"\b{re.escape(w)}\b", e) for w in words):
            return kind(text)
    return TryLater("The download failed. Check that the video plays on YouTube, then try again.")


def look_up(vid: str) -> dict:
    """What YouTube says about the video, checked against the limits."""
    try:
        r = subprocess.run(_ytdlp("-J", f"https://www.youtube.com/watch?v={vid}"), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120, **pu.popen_kwargs())
    except subprocess.TimeoutExpired:
        raise TryLater("YouTube did not answer. Try again later.") from None
    if r.returncode != 0:
        log.warning("look-up of %s failed: %s", vid, r.stderr[-300:])
        raise _refusal(r.stderr)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        d = None
    if not isinstance(d, dict) or d.get("id") != vid or d.get("_type", "video") != "video":
        raise GameplayError("This link does not lead to one YouTube video.")
    if d.get("is_live") or d.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise GameplayError("This video is live or has just ended. Try again later.")
    dur = float(d.get("duration") or 0)
    size = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in d.get("requested_formats") or [d])
    if not _plain(d.get("channel") or d.get("uploader"), 60):
        raise GameplayError("YouTube does not say who made this video, so its owner cannot be named. Choose another one.")
    lic = _text(d.get("license"), 80)
    return {"title": _text(d.get("title")) or vid, "about": f"{_text(d.get('title'))}\n{d.get('description') or ''}"[:5000], "channel": _text(d.get("channel") or d.get("uploader")), "channel_id": _text(d.get("channel_id"), 40),
            "duration": dur, "bytes": size, "size": (d.get("width") or 0, d.get("height") or 0), "license": lic or "Standard YouTube licence", "cc": lic.lower().startswith("creative commons")}


def _ask_first(ctl, job: dict, meta: dict):
    """Stop the job when the user has to decide something. gameplay.retry starts it again with the answer."""
    if not (meta["cc"] or job.get("permission")):
        ctl.set(needs=["permission"])
        raise GameplayError("This video is not Creative Commons, so you need permission from its owner.")


def _shown_size(video: dict) -> tuple[int, int]:
    """Width and height as a player shows them: phones store portrait videos lying on their side with a rotation mark."""
    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    turn = next((x["rotation"] for x in video.get("side_data_list") or [] if "rotation" in x), 0)
    return (h, w) if abs(int(turn)) % 180 == 90 else (w, h)


def _piece_height(w: int, h: int) -> int:
    """Pieces of a portrait video keep their height, up to 9:16, so that the user can still choose the part to show."""
    return max(PIECE_H, min(cutter.H, round(cutter.W * h / w / 2) * 2))


def _check_limits(dur: float, size: float, sides: list, longest: int = MAX_S, least: int = MIN_SIDE):
    if dur < MIN_S - 0.1:                        # YouTube lists 29.997 s as 0:30
        raise GameplayError(f"This video is too short. It needs at least {MIN_S} seconds.")
    if dur > longest:
        raise GameplayError(f"This video is too long. The limit is {longest // 60} minutes.")
    if size > MAX_BYTES:
        raise GameplayError(f"This video is too big. The limit is {MAX_BYTES / 1e9:g} GB.")
    side = min(int(x or 0) for x in sides)
    if side and side < least:
        raise GameplayError(f"This video is not sharp enough. It needs at least {least}p.")
    if side > MAX_SIDE:
        raise GameplayError(f"This video is only offered larger than {MAX_SIDE}p, which is too big for this server.")


class _Watch:
    """Handed to vod._run in place of the job: every second it also checks the size and reports the progress."""

    def __init__(self, ctl, work: Path, expected: float):
        self.ctl, self.work, self.expected = ctl, work, expected

    def check(self):
        got = 0
        for f in self.work.glob("src*"):
            with contextlib.suppress(OSError):          # yt-dlp renames and deletes its parts
                got += f.stat().st_size
        if got > 2.2 * MAX_BYTES:                       # the parts and the joined file exist together for a moment
            raise GameplayError(f"This video is too big. The limit is {MAX_BYTES / 1e9:g} GB.")
        of = f" of {self.expected / 1e6:.0f}" if self.expected else ""
        self.ctl.tick("downloading", f"Downloading {got / 1e6:.0f}{of} MB",
                      0.02 + 0.45 * min(1.0, got / self.expected if self.expected else 0.5))
        self.ctl.check()


def _download(cfg, ctl, vid: str, meta: dict, work: Path) -> Path:
    """The source video in the job's folder on the server. After a pause yt-dlp carries on from its own part files."""
    src, logf = work / "src.mp4", work / "download.log"
    if not src.exists():
        if shutil.disk_usage(cfg.data_dir).free < 2 * (meta["bytes"] or MAX_BYTES / 2) + SPARE_BYTES:
            raise TryLater("The server disk is too full for this download. Free some space and try again.")
        part = []
        if meta.get("part"):                     # from the keyframe before it, nothing is encoded again. ffmpeg does this download: over IPv4 like the rest
            a, n = meta["part"]
            part = ["--download-sections", f"*{a * cutter.PIECE_SECONDS}-{(a + n) * cutter.PIECE_SECONDS + 5}", "--downloader-args", f"ffmpeg_i:-http_proxy {vod.yt_proxy_url()}"]
        cmd = _ytdlp(*part, "--max-filesize", str(MAX_BYTES), "--merge-output-format", "mp4", "-o", str(src), f"https://www.youtube.com/watch?v={vid}")
        try:
            rc = vod._run(cmd, _Watch(ctl, work, meta["bytes"]), logf, timeout=DOWNLOAD_S)
        except RuntimeError as e:                # vod._run's only one
            log.warning("download of %s: %s", vid, e)
            raise TryLater(f"The download took longer than {DOWNLOAD_S // 3600} hours, so it was stopped. Try again later or choose a "
                                "shorter video.") from None
        if not src.exists():
            tail = vod._tail(logf, 2000)
            log.warning("download of %s ended with %s: %s", vid, rc, re.sub(r"https?://\S+", "<url>", tail)[-300:])
            raise GameplayError(f"This video is too big. The limit is {MAX_BYTES / 1e9:g} GB.") if "max-filesize" in tail else _refusal(tail)
    return src


def _cut(cfg, ctl, src: Path, n: int, height: int, has_audio: bool, out: Path, laid=(), middle: float = 0.5) -> bool:
    """One piece: 30 s, 1080 wide, 30 fps, same loudness, always with a sound track. False when that part is damaged.
    laid = the panels of display.place, middle = what the cut-out of a portrait video is around."""
    s = cutter.PIECE_SECONDS

    def build(use_hw: bool) -> list:             # decoded by the processor: the card hides damaged pictures
        cmd = [cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-ss", str(n * s), "-t", str(s), "-i", str(src)]
        if not has_audio:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        base = "tpad=stop_mode=clone:stop_duration=0.5," + cutter._cover(height, fy=middle)        # the last piece of a video is often a few pictures short
        for p in laid:
            cmd += ["-loop", "1", "-r", str(cutter.FPS), "-i", p["mask"]]
        picture = ["-filter_complex", display.graph(base, laid, cutter.FPS, 1 + (not has_audio)), "-map", "[v]"] if laid else ["-map", "0:v:0", "-vf", f"fps={cutter.FPS}:start_time=0,{base},format=yuv420p"]
        return cmd + [*picture, "-map", "0:a:0" if has_audio else "1:a",
                      "-af", ("loudnorm=I=-14:TP=-1.5:LRA=11," if has_audio else "") + "aresample=44100:async=1:first_pts=0,apad",
                      # the encoder of the clips, held to what fits in PIECE_BYTES
                      *pu.video_encoder_args(cfg, use_hw), *(["-b:v", "5M"] if use_hw else ["-crf", "23"]), "-maxrate", "7M", "-bufsize", "14M", "-g", "30",
                      "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-t", str(s), "-movflags", "+faststart", str(out)]
    while True:
        try:
            with cutter.render_lock(cfg, blocking=False):       # a clip that waits to be rendered goes first
                r = pu.run_encode(cfg, build, "gameplay piece", timeout=600)
            break
        except pu.LockBusy:
            ctl.check()
            time.sleep(1)
    if pu.killed(r.returncode):             # says nothing about the video
        raise TryLater(NO_MEMORY)
    if r.returncode != 0 or r.stderr.strip():
        log.warning("%s: part %d is damaged: %s", src.parent.name, n, r.stderr[-200:])
        return False
    streams = {x.get("codec_type"): float(x.get("duration") or 0) for x in cutter.probe(out).get("streams", [])}
    return min(streams.get("video", 0), streams.get("audio", 0)) >= s - 0.05          # a clip counts on every second of it (check.py)


def _stills(piece: Path) -> list[list[float]]:
    """From when to when the picture stands still for 0.7 s or more."""
    r = pu.run_ffmpeg(pu.low_priority_cmd([cutter.FFMPEG(), "-hide_banner", "-i", str(piece), "-an", "-vf", "freezedetect=n=-50dB:d=0.7", "-f", "null", "-"]),
                      "gameplay start", capture_output=True, text=True, errors="replace", timeout=120, **pu.popen_kwargs())
    ends = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", r.stderr)]
    return [[float(a), ends[i] if i < len(ends) else float(cutter.PIECE_SECONDS)] for i, a in enumerate(re.findall(r"freeze_start: ([\d.]+)", r.stderr))]


def _panels(src: Path, size: tuple, parts, work: Path) -> list[dict]:
    """The panels of the game's display, from pictures all over the part that is cut. [] when it cannot be said: then the video goes without."""
    try:
        import numpy as np
        s, some = cutter.PIECE_SECONDS, list(parts)[::max(1, len(parts) // 5)][:5]
        return display.find(np.concatenate([display.frames(cutter.FFMPEG(), src, n * s, s, size)[::min(4, len(some))].copy() for n in some]))
    except Exception as e:  # noqa: BLE001
        log.warning("no display for %s: %s", work.name, e)
        return []


def picture(cfg, source_id: str) -> Path:
    return cfg.data_dir / "gameplay" / f"{source_id}.jpg"


def _picture(cfg, vid: str, piece: Path):
    """A small picture for the list, on the server, so that the page does not read the drive for it."""
    f = picture(cfg, vid)
    f.parent.mkdir(exist_ok=True)
    pu.run_ffmpeg([cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-ss", "2", "-i", str(piece), "-frames:v", "1",
                   "-vf", "scale=360:-2", "-q:v", "5", str(f)], "gameplay picture", capture_output=True, timeout=60, **pu.popen_kwargs())


def ingest(cfg, store, ctl, job: dict, work: Path, check=None) -> dict:
    """_ingest, but the end of yt-dlp or ffmpeg by a restart or by the user is no fault of the video."""
    try:
        return _ingest(cfg, store, ctl, job, work, check)
    except Exception:
        ctl.check()
        raise


def _ingest(cfg, store, ctl, job: dict, work: Path, check=None) -> dict:
    """The queue job (vod.run_job). It can stop anywhere and start again: pieces that are stored are skipped.
    check(file, size, seconds) looks at the downloaded video: what to cut, or an error (finder.py): the piece numbers, whether to
    cut them without sound, and what was seen: {"season", "player", "pieces": {number: [what, worth, best second]}}.
    Before the download it is called once without a file and says which part is needed: (first piece, how many), or None for all."""
    from . import stock                          # not at the top: it needs this module first
    vid = job["vid"]
    if not check:                                # pasted by the user: from now on theirs, whatever the finder did with it before
        with contextlib.suppress(sqlite3.OperationalError):     # no finder, no table
            store._run("UPDATE gameplay_found SET state='skipped', reason='added by you' WHERE id=?", (vid,))
    why = drive_problem(cfg)
    if why:
        raise TryLater(why)
    ctl.tick("downloading", "Checking the video", 0.01)
    seen = work / "info.json"                    # a job that was interrupted does not ask YouTube again
    try:
        meta = json.loads(seen.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = stock.meta(job["stock"]) if job.get("stock") else look_up(vid)
        write_text_atomic(seen, json.dumps(meta))
    ctl.set(title=meta["title"], streamer=meta["channel"], license=meta["license"])
    _ask_first(ctl, job, meta)
    limits = {k: job[k] for k in ("longest", "least") if k in job}
    part = check(None, meta["size"], meta["duration"]) if check else None
    whole = meta["duration"]
    if part:
        meta = {**meta, "part": part, "bytes": meta["bytes"] * part[1] * cutter.PIECE_SECONDS / whole}
    _check_limits(whole, meta["bytes"], list(meta["size"]), **limits)
    have = {r["n"] for r in store._run("SELECT n FROM gameplay_pieces WHERE source_id=?", (vid,), "all")}
    need = max(0, (part[1] if part else int((whole + 0.1) // cutter.PIECE_SECONDS)) - len(have)) * PIECE_BYTES
    st = storage.status(cfg)
    if why := _problem(st):                      # a drive that does not answer has 0 bytes free
        raise TryLater(why)
    lack = storage._min_free(cfg) * storage.GB + need - st["free"]
    if lack > 0:
        raise TryLater(f"The USB drive has no room for this video. Free about {math.ceil(lack / 1e8) / 10:.1f} GB on it, then try again.")
    try:
        _timed(lambda: storage.clean_parts(cfg, "gameplay"), STORE_S)
    except OSError as e:
        raise TryLater(drive_problem(cfg) or DRIVE_FAILED) from e
    src = stock.download(cfg, ctl, job["stock"], work) if job.get("stock") else _download(cfg, ctl, vid, meta, work)
    info = cutter.probe(src)
    video = next((x for x in info.get("streams", []) if x.get("codec_type") == "video"), {})
    dur = float(video.get("duration") or info.get("format", {}).get("duration") or 0)
    size = _shown_size(video)
    if not all(size):
        raise GameplayError("The downloaded video is damaged. Try again, or choose another one.")
    wanted = min(part[1] * cutter.PIECE_SECONDS, whole - part[0] * cutter.PIECE_SECONDS) if part else whole
    if dur < 0.98 * wanted - 2:                  # ffmpeg calls a lost connection the end of the video
        src.unlink()
        raise TryLater(f"The connection to YouTube broke off after {dur:.0f} of {wanted:.0f} seconds. Try again later.")
    _check_limits(dur, src.stat().st_size, size, **limits)
    height = _piece_height(*size)
    has_audio = cutter.has_sound(info, src)
    parts, silent, seen = range(int((dur + 0.1) // cutter.PIECE_SECONDS)), False, {}
    if check:
        ctl.tick("downloading", "Checking picture and sound", 0.48)
        parts, silent, seen = check(src, size, dur, bool(part))
    more = json.dumps(stock.more(job["stock"])) if job.get("stock") and len(job["stock"]["parts"]) > 1 else ""
    total = len(parts)
    # what clips show of the video, and what of its display has to be laid into that
    wide, game = size[0] >= size[1], job["category"] not in ("asmr", "other")
    panels = _panels(src, size, parts, work) if game and total else []
    share = 1.0 if wide else min(1.0, size[0] * PIECE_H / cutter.W / size[1])
    upper = 0.0 if wide else display.window(seen.get("player"), panels, size, share)
    kw = min(size[0], int(size[1] * cutter.W / PIECE_H) // 2 * 2)
    kept = ((size[0] - kw) // 2, 0, kw, size[1]) if wide else (0, upper * size[1], size[0], share * size[1])
    laid = display.place(panels, size, kept, (cutter.W, PIECE_H), work) if panels else []
    if laid:                                     # the panels belong to this part, so the piece shows nothing else
        height = PIECE_H
    dare = job["category"] == "subway" and bool(COINS.search(meta["title"]))
    rank = 1 if wide or job["category"] == "asmr" else 2 if panels else 3
    at = upper / (1 - share) if share < 0.99 else 0.5
    source = (vid, job["url"], meta["title"], meta["channel"], meta["channel_id"], meta["license"], int(not meta["cc"]), job["category"],
              height, int(silent), rank, at, "auto" if check else "middle", str(seen.get("season") or ""), more, time.time())
    damaged = still = 0
    first = part[0] if part else 0
    for i, n in enumerate(parts):
        if n + first in have:
            continue
        ctl.check()
        ctl.tick("rendering", f"Cutting piece {i + 1} of {total}", 0.5 + 0.49 * i / total)
        pid, out = f"g-{vid}-{n + first:03d}", work / "piece.mp4"
        what, worth, best = (seen.get("pieces") or {}).get(str(n), ("", 0, 0))
        here = []
        if panels:
            pics = display.frames(cutter.FFMPEG(), src, n * cutter.PIECE_SECONDS, cutter.PIECE_SECONDS, size)
            here = [{**p, "when": w} for p in laid if (w := display.there(pics, p["panel"]))]
            if dare:                             # the title promises "no coins": the counter must say so too
                what = "challenge" if display.no_coins(pics, panels) else "plain" if what == "challenge" else what
        elif what == "challenge" and dare:
            what = "plain"
        if not _cut(cfg, ctl, src, n, height, has_audio and not silent, out, here, upper + share / 2):
            ctl.check()                          # ended by a stop: this piece is cut next time
            damaged += 1
            continue
        stills = _stills(out)
        if check and stills and stills[0][0] < 1.4:
            still += 1
            continue
        if not have:
            _picture(cfg, vid, out)
        try:
            _, stored = _timed(lambda: storage.put(cfg, out, "gameplay", file_name(pid)), STORE_S)
        except OSError as e:
            log.warning("%s could not be stored: %s", pid, e)
            why = drive_problem(cfg) or DRIVE_FAILED
            raise TryLater(f"{why} {len(have)} of {total} pieces are stored and can be used.") from None
        if not _add_piece(cfg, store, job["id"], source, (pid, vid, n + first, stored, what, worth, best, json.dumps(stills))):
            storage.remove(cfg, "gameplay", file_name(pid))
            if not have:
                picture(cfg, vid).unlink(missing_ok=True)
            raise vod.Cancelled("cancelled")
        have.add(n + first)
    if still and not have:
        raise GameplayError("Every part of this video begins with a still picture.")
    if not have:
        raise GameplayError("The downloaded video is damaged. Try again, or choose another one.")
    ctl.set()                                    # removed while it ran: cancelled, not done
    store._run("UPDATE gameplay_sources SET done=1 WHERE id=?", (vid,))
    return {"stage": f"Done: {len(have)} piece{'s' * (len(have) != 1)}" + (f", {damaged} damaged and left out" if damaged else "")}


def _add_piece(cfg, store, job_id: str, source: tuple, piece: tuple) -> bool:
    """The piece and its video in one step, so a video is never listed without pieces. False when the job was cancelled: removing a
    video cancels its job first and waits for this lock, so a removed video cannot come back."""
    with vod._txn(cfg, write=False) as jobs:
        if (jobs.get(job_id) or {"cancel": True}).get("cancel"):
            return False
        with _tx(store) as c:
            c.execute("INSERT INTO gameplay_sources(id,url,title,channel,channel_id,license,permission,category,height,silent,view,at,position,season,more,created_wall) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, license=excluded.license, "
                      "permission=excluded.permission, category=excluded.category, height=excluded.height, silent=MAX(silent, excluded.silent), "
                      "view=excluded.view, at=excluded.at, season=excluded.season", source)
            c.execute("INSERT INTO gameplay_pieces(id,source_id,n,bytes,what,worth,best,still) VALUES(?,?,?,?,?,?,?,?)", piece)
    return True


# ---------------------------------------------------------------- pieces for a clip
def pick(store, need: int, now: float | None = None, here: set[str] | None = None) -> list[dict]:
    """The next `need` pieces, counted as used in the same transaction. here = the files that can be used, None = all.
    Two of three clips with a game get Subway Surfers, the third the newest other game; what is missing is replaced by the others. ASMR comes only when no game has an
    unused piece (the owner's orders of 31 December). In a category: first what fits the season, then another video and another character than last time, then wide videos,
    then what happens (RANK). Only pieces that were never used take part; when none is left anywhere, the least used one comes again, of those
    the one used longest ago. A clip that needs more than one stays in the same video."""
    with _tx(store) as c:
        rows = [dict(r) for r in c.execute(
            "SELECT p.id, p.source_id, p.n, p.bytes, p.state, p.uses, p.last_used, p.what, p.worth, p.best, p.still, s.category, s.look, s.position, s.at, s.view, s.season, s.title, s.channel, s.url, s.license, s.more, s.created_wall "
            "FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id WHERE s.channel!='' AND s.title!=''")]     # no credit, no use
        ready = [r for r in rows if r["state"] == "on" and (here is None or file_name(r["id"]) in here)]
        if not ready:
            return []
        waited: dict[str, float] = {}
        for r in rows:
            for k in (r["category"], r["source_id"]):
                waited[k] = max(waited.get(k, 0), r["last_used"])
        now = max(now or time.time(), max(waited.values()) + 0.001)      # a clock set back must not upset the order
        used = sorted((r for r in rows if r["last_used"]), key=lambda r: r["last_used"])
        last = {r["category"]: r for r in used}
        clips = {r["last_used"]: r["category"] for r in used if r["category"] != "asmr"}        # the pieces of one clip have the same time
        other = list(clips.values())[-2:] == ["subway"] * 2
        month = time.localtime(now).tm_mon

        def new(r):                              # the day it came, for the other games: they are used while they are new
            return 0 if r["category"] == "subway" else -int((r["created_wall"] or 0) // 86400)

        def same(r, k):
            was = last.get(r["category"])
            return bool(was) and bool({x for x in str(was[k] or "").split(", ") if x} & set(str(r[k] or "").split(", ")))
        out: list[dict] = []
        for _ in range(need):
            left = [r for r in ready if r not in out] or ready
            prev = out[-1] if out else {"category": "", "source_id": "", "n": -1}
            fresh = [r for r in left if not r["uses"]]
            if not fresh:
                out.append(min(left, key=lambda r: (r["uses"], r["source_id"] != prev["source_id"], r["last_used"], r["source_id"], r["n"])))
                continue
            cat = min(fresh, key=lambda r: (r["category"] != prev["category"], r["category"] == "asmr", (r["category"] == "subway") == other, new(r), waited[r["category"]],
                                            list(CATEGORIES).index(r["category"]) if r["category"] in CATEGORIES else 99))["category"]
            out.append(min((r for r in fresh if r["category"] == cat), key=lambda r: (
                r["source_id"] != prev["source_id"], r["source_id"] == prev["source_id"] and r["n"] != prev["n"] + 1, month not in SEASONS.get(r["season"], (month,)),
                same(r, "source_id"), same(r, "look"), new(r), r["view"],
                RANK.get(r["what"], 3) > 2, same(r, "what"), RANK.get(r["what"], 3), -round(r["worth"] / 3),
                waited[r["source_id"]], r["source_id"], r["last_used"], (r["n"] - prev["n"] - 1) % 1000)))
        for r in out:
            c.execute("UPDATE gameplay_pieces SET uses=uses+1, last_used=? WHERE id=?", (now, r["id"]))
    return out


def off(cfg) -> set[str]:
    """The kinds that were switched off on the page (finder.act). A clip never gets them."""
    try:
        return set(json.loads((cfg.data_dir / "gameplay_finder.json").read_text(encoding="utf-8")).get("off") or [])
    except (OSError, ValueError, TypeError, AttributeError):
        return set()


def _begin(p: dict, dur: float) -> float:
    """The second of the piece at which a clip of `dur` seconds begins: its strongest moment comes before the middle and is never cut off."""
    at = round(max(0.0, min(p["best"] - 0.4 * dur, cutter.PIECE_SECONDS - dur)), 1)
    return 0.0 if any(a < at + 2 and b > at for a, b in json.loads(p["still"] or "[]")) else at


def give_back(store, pieces: list[dict], behind=()):
    """Pieces that were picked but are not in the clip do not count as used. Those in `behind` go to the end of their row."""
    for p in pieces:
        store._run("UPDATE gameplay_pieces SET last_used=CASE WHEN uses<=1 AND NOT ? THEN 0 ELSE last_used END, uses=MAX(uses-1,0) WHERE id=?",
                   (p["id"] in behind, p["id"]))


def _spoil(store, piece_id: str):
    store._run("UPDATE gameplay_pieces SET state='broken' WHERE id=?", (piece_id,))


def take(cfg, store, dur: float, work: Path, only: str = "") -> tuple[list[dict], str]:
    """Pieces for a clip of `dur` seconds, copied into `work` (key "file"). ([], why) when there are none. Never raises.
    only = this category, when it has enough unused pieces. A piece that cannot be read is only blamed when another one can be read after it: otherwise it is the drive."""
    got: list[dict] = []
    failed: dict[str, OSError] = {}
    proven: dict[str, OSError] = {}              # failed, and the drive still worked afterwards
    copied, short = [], False
    try:
        need = math.ceil(dur / cutter.PIECE_SECONDS)
        here = _files(cfg, store)
        if no := off(cfg):
            here = here - {file_name(r["id"]) for k in no for r in store._run("SELECT p.id FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id WHERE s.category=?", (k,), "all")}
        if only:
            rows = store._run("SELECT p.id FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id WHERE s.category=? AND p.state='on' AND p.uses=0", (only,), "all")
            mine = here & {file_name(r["id"]) for r in rows}
            here = mine if len(mine) >= need else here      # never the same piece twice in one clip
        if cfg.gameplay.volume >= 1:            # a silent import, its only sound is that of the game (imports.py)
            rows = store._run("SELECT p.id FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id WHERE s.silent=0 AND s.category!='asmr' AND p.state='on' AND p.uses=0", (), "all")
            loud = here & {file_name(r["id"]) for r in rows}
            here = loud if len(loud) >= need else here
        for _ in range(8):
            got = pick(store, need, here=here)
            bad = None
            for p in got:
                p["at"] = POSITIONS.get(p["position"], p["at"])
                p["from"] = _begin(p, dur) if need == 1 else 0.0
                p["file"] = work / file_name(p["id"])
                if p["file"].exists():
                    continue                     # the same piece twice, or copied in the round before
                try:
                    if _copy(cfg, p):
                        copied.append(p["id"])
                        proven.update(failed)
                        if not cutter.damaged(p["file"]):
                            continue
                    short = True                 # cut short on the drive or damaged inside: no doubt about that
                    _spoil(store, p["id"])
                except FileNotFoundError:
                    pass                         # removed a moment ago
                except OSError as e:
                    failed[p["id"]] = e
                bad = p
                here.discard(file_name(p["id"]))
                break
            if not bad:
                break
            log.warning("gameplay piece %s could not be used: %s", bad["id"], failed.get(bad["id"], "missing, cut short or damaged"))
            give_back(store, got, failed)
            got = []
            if sum(isinstance(e, Hung) for e in failed.values()) > 1:
                break
        if copied:
            _blame(store, copied, proven)
        if got:
            return got, ""
        if failed and not copied:
            return [], NO_DRIVE
        if failed or short:
            return [], DAMAGED
        return [], KINDS_OFF if no else OTHER_DRIVE if _row(store, "SELECT 1 FROM gameplay_pieces WHERE state='on'") else NO_PIECES
    except Exception as e:  # noqa: BLE001
        log.warning("no gameplay for this clip: %s", e)
        with contextlib.suppress(Exception):
            give_back(store, got)
        return [], NO_DRIVE if isinstance(e, OSError) else FAILED


def _blame(store, copied: list[str], failed: dict[str, OSError]):
    """The drive works, so the pieces that failed are bad. One that was only too slow gets a second try: the drive may have been busy."""
    for i in copied:
        store._run("UPDATE gameplay_pieces SET slow=0 WHERE id=? AND slow", (i,))
    for i, e in failed.items():
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            continue                             # our own disk is full, not the piece
        if isinstance(e, Hung):
            if e.thread in _stuck:
                _stuck.remove(e.thread)          # it says nothing about the drive
            if not _row(store, "SELECT slow FROM gameplay_pieces WHERE id=? AND slow", i):
                store._run("UPDATE gameplay_pieces SET slow=1 WHERE id=?", (i,))
                continue
        _spoil(store, i)


def _copy(cfg, p: dict) -> bool:
    """False when the file on the drive has another size than it had when it was stored."""
    part = p["file"].with_suffix(".part")

    def run():
        with open_piece(cfg, p["id"]) as r, open(part, "wb") as w:
            shutil.copyfileobj(r, w, storage.BLOCK)
    _timed(run, COPY_S)
    if part.stat().st_size != p["bytes"]:
        return False
    part.replace(p["file"])
    return True


def settle(store, pieces: list[dict], note: str, layout: str, why: str) -> dict:
    """After the render: what goes into ai_json. A piece the render found damaged is not picked again, one it failed with not at once."""
    if layout == "split":
        return {"gameplay": [{"id": p["id"], "source": p["source_id"], "category": CATEGORIES.get(p["category"], p["category"]), "what": p.get("what", ""),
                              **{k: p[k] for k in ("title", "channel", "url", "license")}, **({"more": json.loads(p["more"])} if p.get("more") else {})} for p in pieces], "gameplay_note": ""}
    give_back(store, pieces, {p["id"] for p in pieces} if note else ())
    bad = [p for p in pieces if f"{file_name(p['id'])} is damaged" in note]
    for p in bad:
        _spoil(store, p["id"])
    return {"gameplay": [], "gameplay_note": why or (DAMAGED if bad else FAILED)}


def _stored(ai_json, key: str):
    try:
        return (json.loads(ai_json or "{}") or {}).get(key)
    except (ValueError, AttributeError):
        return None


def _pieces_of(ai_json) -> list[dict]:
    """The gameplay entries that settle() stored with a clip."""
    got = _stored(ai_json, "gameplay")
    return [g for g in got if isinstance(g, dict)] if isinstance(got, list) else []


def _plain(v, n: int) -> str:
    """A title or name for the credit, without tags, mentions and links of others."""
    return _text(re.sub(r"https?://\S+|[<>#@\"]", "", str(v or "")), n)


def credits(ai_json) -> str:
    """One line per video that a clip shows, naming its owner. Built when a clip is posted, so an edited description cannot lose it."""
    out = {}
    for p in _pieces_of(ai_json):
        for g in (p, *(x for x in p.get("more") or [] if isinstance(x, dict))):      # a joined piece shows videos of several people
            lic = str(g.get("license") or "")
            lic = "CC BY" if lic.lower().startswith("creative commons") else lic if lic.startswith(("CC", "Public domain", "Pexels")) else ""
            if g.get("url"):
                out[g["url"]] = (f'{"Video below" if p.get("category") == CATEGORIES["asmr"] else "Gameplay"}: "{_plain(g.get("title"), 80)}" by {_plain(g.get("channel"), 200)}, '
                                 f'{str(g["url"]).replace("www.youtube.com/watch?v=", "youtu.be/")} ({lic + ", " if lic else ""}cropped)')
    return "\n".join(out.values())


def add_credits(text: str, ai_json, limit: int, size=len, first: str = "") -> str:
    """The text with the credits (first: one more, above them), before its hashtags. When it gets longer than `limit` the text is cut, never the credits."""
    lines = str((_stored(ai_json, "maker") or {}).get("credit") or "").split("\n")         # a video of a big creator (makers.py)
    own = "\n".join(filter(None, [first, *(x for x in lines if x not in text), credits(ai_json)]))
    if not own:
        return text
    head, tags = text.rstrip(), ""
    last = head.rsplit("\n", 1)[-1]
    if last.startswith("#"):
        head, tags = head[:-len(last)].rstrip(), last
    end = "\n\n".join(filter(None, [own, tags]))
    while tags and size("\n\n" + end) > limit:      # one endless line of hashtags
        tags = tags[:-max(1, (size("\n\n" + end) - limit) // 4)].rpartition(" ")[0]
        end = "\n\n".join(filter(None, [own, tags]))
    room = max(0, limit - size("\n\n" + end))
    while size(head) > room:
        head = head[:-max(1, (size(head) - room) // 4)].rstrip()
    return "\n\n".join(filter(None, [head, end]))


# ---------------------------------------------------------------- the page
def view(cfg, store, now: float | None = None) -> dict:
    now = now or time.time()
    st = storage.status(cfg)
    jobs = vod.list_jobs(cfg, kind=None)
    busy = next((j for j in jobs if j["status"] in vod.RUNNING), None)
    mine = []
    for j in reversed([j for j in jobs if j["kind"] == "gameplay" and j["status"] not in ("done", "cancelled")]):
        if j["found"] and j["status"] == "failed":
            continue                             # finder.view sums these up
        if j["status"] == "queued" and busy:
            j["stage"] = f"Waits for: {busy['title'] or busy['url']}"
        mine.append({**j, "category": CATEGORIES.get(j["category"], "")})
    adding = {j["vid"] for j in mine if j["status"] != "failed"}
    here = storage.names(cfg, "gameplay")        # None = the drive cannot be read
    if here is not None:
        _new_chance(store, here)
    gone = lambda p: here is not None and file_name(p["id"]) not in here      # noqa: E731
    pieces: dict[str, list] = {}
    for r in store._run("SELECT * FROM gameplay_pieces ORDER BY source_id, n", (), "all"):
        pieces.setdefault(r["source_id"], []).append(dict(r))
    sources = []
    for s in store._run("SELECT * FROM gameplay_sources ORDER BY created_wall DESC", (), "all"):
        ps = pieces.get(s["id"], [])
        others = len(json.loads(s["more"] or "[]"))
        sources.append({**{k: s[k] for k in ("id", "url", "title", "channel", "license")}, "others": others, "library": "youtu" not in s["url"], "permission": bool(s["permission"]),
                        "category": CATEGORIES.get(s["category"], s["category"]), "look": s["look"], "silent": bool(s["silent"]), "adding": s["id"] in adding, "position": s["position"], "portrait": (s["height"] or 0) > PIECE_H,
                        "left": sum(p["state"] == "on" and not p["uses"] and not gone(p) for p in ps), "used": sum(p["uses"] > 0 for p in ps),
                        "broken": sum(p["state"] == "broken" for p in ps), "bytes": sum(p["bytes"] for p in ps), "missing": sum(map(gone, ps)),
                        "wide": s["view"] == 1, "pieces": [{**{k: p[k] for k in ("id", "n", "uses", "state")}, "what": WHATS.get(p["what"], "")} for p in ps]})
    every = [p for ps in pieces.values() for p in ps]
    left, ready = sum(s["left"] for s in sources), sum(p["state"] == "on" and not gone(p) for p in every)
    pace = per_day(store, now)
    return {"drive": {"connected": st["connected"], "free": st["free"], "why": _problem(st)}, "left": left, "ready": ready, "missing": sum(map(gone, every)),
            "pace": round(pace, 1), "days": round(left / pace, 1) if pace else None,
            "categories": [{"id": k, "name": v} for k, v in CATEGORIES.items()], "sources": sources, "jobs": mine}


def per_day(store, now: float) -> float:
    """Pieces in the clips of the last week per day, or since the first of these clips when that is shorter."""
    rows = store._run("SELECT created_wall t, ai_json FROM clips WHERE created_wall>? AND created_wall<=?", (now - PACE_DAYS * 86400, now), "all")
    used = [r["t"] for r in rows for _ in _pieces_of(r["ai_json"])]
    return len(used) / max(1.0, min(PACE_DAYS, (now - min(used)) / 86400)) if used else 0.0


def set_piece(cfg, store, piece_id: str, action: str) -> int:
    """on | off | delete one piece. Bytes freed."""
    p = _row(store, "SELECT * FROM gameplay_pieces WHERE id=?", piece_id)
    if not p:
        raise GameplayError("This piece is not in the library any more.")
    if action == "delete":
        return _delete(cfg, store, [dict(p)])
    if action not in ("on", "off"):
        raise GameplayError("Choose on, off or delete.")
    if p["state"] == "broken":
        raise GameplayError("This piece is damaged. Delete it.")
    store._run("UPDATE gameplay_pieces SET state=? WHERE id=? AND state!='broken'", (action, piece_id))
    return 0


def set_position(store, source_id: str, position: str):
    """Which part of a portrait video the next clips show."""
    if not isinstance(position, str) or position not in (*POSITIONS, "auto"):
        raise GameplayError("Choose upper, middle or lower.")
    if not store._changed("UPDATE gameplay_sources SET position=? WHERE id=?", (position, source_id)):
        raise GameplayError("This video is not in the library any more.")


def _delete(cfg, store, pieces: list[dict]) -> int:
    freed = 0
    for p in pieces:                             # file first: a crash in between leaves a row that take() finds out about
        try:
            freed += storage.remove(cfg, "gameplay", file_name(p["id"]))
        except OSError as e:
            log.warning("%s could not be deleted: %s", p["id"], e)
            raise GameplayError(drive_problem(cfg) or DRIVE_FAILED) from None
        with _tx(store) as c:                    # a video goes with its last piece
            c.execute("DELETE FROM gameplay_pieces WHERE id=?", (p["id"],))
            c.execute("DELETE FROM gameplay_sources WHERE id=? AND NOT EXISTS (SELECT 1 FROM gameplay_pieces WHERE source_id=?)",
                      (p["source_id"], p["source_id"]))
        if not _row(store, "SELECT 1 FROM gameplay_sources WHERE id=?", p["source_id"]):
            picture(cfg, p["source_id"]).unlink(missing_ok=True)
    return freed


def remove_source(cfg, store, source_id: str) -> int:
    """Take a video and its pieces out of the library. Clips that are being made have their own copy. Bytes freed."""
    if not _row(store, "SELECT 1 FROM gameplay_sources WHERE id=?", source_id):
        raise GameplayError("This video is not in the library any more.")
    if not storage.status(cfg)["connected"]:
        raise GameplayError("The USB drive is not connected. Plug it in to remove this video.")
    for j in vod.list_jobs(cfg, kind="gameplay"):
        if j["vid"] == source_id:
            vod.cancel(cfg, j["id"])
    rows = store._run("SELECT * FROM gameplay_pieces WHERE source_id=?", (source_id,), "all")      # its job adds no more: see _add_piece
    freed = _delete(cfg, store, [dict(r) for r in rows])
    for n in storage.names(cfg, "gameplay") or ():      # a copy that ended too late has a file but no row
        if (m := OURS.fullmatch(n)) and m[1][2:13] == source_id:
            freed += storage.remove(cfg, "gameplay", n)
    store._run("DELETE FROM gameplay_sources WHERE id=?", (source_id,))
    picture(cfg, source_id).unlink(missing_ok=True)
    return freed
