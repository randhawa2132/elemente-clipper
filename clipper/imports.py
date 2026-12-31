"""One TikTok video that the user pastes, made into one clip: the video on top, gameplay below (50/50),
or the video alone when that would cut off its own text or a face.

An import is a job in the past-stream queue (clipper/vod.py, kind "tiktok"). It is only posted by itself when the user ticked
"Post when ready" (clips.auto_post = the account), which posting.eligible checks before anything else."""
from __future__ import annotations

import contextlib
import copy
import http.client
import json
import logging
import re
import shutil
import statistics
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

from . import accounts, audience, cutter, posting, story, vod, watermark
from . import platform_utils as pu
from .config import find_bin
from .gameplay import _text

log = logging.getLogger("clipper.imports")

HOSTS = ("www.tiktok.com", "m.tiktok.com", "tiktok.com", "vm.tiktok.com", "vt.tiktok.com")
VIDEO_PATH = re.compile(r"/@([A-Za-z0-9_.-]{0,40})/video/([1-9][0-9]{4,24})/?")
SHORT_PATH = re.compile(r"/(?:t/)?[A-Za-z0-9_-]{4,40}/?")
MIN_S, MAX_S = 3, 180
CUT_S = 179.5             # YouTube takes a video over 3 minutes as a normal one, not as a Short
CREDIT = "Credit: {} on TikTok"           # no @: on YouTube that name can be somebody else
MAX_BYTES = 300_000_000
HOPS = 5
HALF = cutter.W / (cutter.H * 0.5)            # shape of the upper half
LOOKS = 14                # pictures that are searched for text and faces
TABS = {"pending": "Up next", "uploading": "Up next", "uploaded": "Posted", "rejected": "Rejected", "skipped": "Skipped", "failed": "Failed"}


class Refused(ValueError):
    """The message is shown to the user as it is."""
    plain = True


class Duplicate(Refused):
    pass


# ---------------------------------------------------------------- the link
def _parse(link: str) -> tuple[str, str] | None:
    """(handle or "", video id) of a TikTok link, None for a short link that has to be followed."""
    try:
        u = urlparse(link)
        good = (u.scheme == "https" and u.hostname in HOSTS and u.port is None and u.username is None and u.password is None
                and len(link) <= 2000)
    except ValueError:
        good = False
    if not good:
        raise Refused("This is not a TikTok link.")
    if m := VIDEO_PATH.fullmatch(u.path):
        return m[1], m[2]
    if re.fullmatch(r"/@[^/]*/photo/[0-9]+/?", u.path):
        raise Refused("Only videos can be imported, not photo posts.")
    if SHORT_PATH.fullmatch(u.path) and (u.hostname in ("vm.tiktok.com", "vt.tiktok.com") or u.path.startswith("/t/")):
        return None
    raise Refused("This link does not lead to one TikTok video.")


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _next_hop(link: str) -> str:
    """Where a short link leads. Reads only the answer's address, and does not go there."""
    try:
        with urllib.request.build_opener(_Stay).open(urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0"}), timeout=10):
            pass
    except urllib.error.HTTPError as e:
        with e, contextlib.suppress(ValueError):          # an address that cannot be read
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                return urljoin(link, e.headers["Location"])
    except (OSError, http.client.HTTPException):
        raise Refused("TikTok did not answer. Try again in a few minutes.") from None
    except ValueError:                   # urllib reads the address too
        pass
    raise Refused("This short link does not work. Open the video on TikTok and copy its link again.")


def resolve(link: str) -> tuple[str, str]:
    """(handle or "", video id). Every address on the way is checked before it is opened."""
    link = str(link or "").strip()
    link = link if "://" in link else "https://" + link
    for _ in range(HOPS):
        if got := _parse(link):
            return got
        link = _next_hop(link)
    if got := _parse(link):
        return got
    raise Refused("This link does not lead to one TikTok video.")


def address(handle: str, vid: str) -> str:
    return f"https://www.tiktok.com/@{handle}/video/{vid}"


# ---------------------------------------------------------------- the queue
def clip_id(vid: str) -> str:
    return "tiktok-" + vid


def _check_new(store, vid: str):
    row = store.get(clip_id(vid))
    if row:
        raise Duplicate(f"You already imported this video. It is under “{TABS.get(row['status'], 'Up next')}”.")


def submit(cfg, store, link: str, permission: bool, post: bool = False, account: str = "") -> str:
    """Queue one video. account: where it goes out by itself, only used with post. Returns the job id."""
    if permission is not True:
        raise Refused("Tick that this is your video or that you have permission to use it.")
    if post and not accounts.get(cfg, account):
        raise Refused("Choose the account for “Post when ready”.")
    handle, vid = resolve(link)
    with vod._txn(cfg) as jobs:                 # one lock around "is it there already?" and "add it"
        _check_new(store, vid)
        if any(j.get("kind") == "tiktok" and j["vid"] == vid and j["status"] not in vod.FINISHED for j in jobs.values()):
            raise Duplicate("This video is already being imported. It is in the list below.")
        return vod.add_job(jobs, viewers=audience.mark(cfg), kind="tiktok", prio=0, url=address(handle, vid), vid=vid, platform="tiktok", handle=handle,
                           streamer=f"@{handle}" if handle else "TikTok video", permission_wall=time.time(),
                           auto_post=account if post else None)


# ---------------------------------------------------------------- the download
def _ytdlp(*args) -> list[str]:
    """Never signed in: no cookies (vod's own arguments would hand over the YouTube ones) and no personal config file."""
    yt = find_bin("yt-dlp")
    if not yt:
        raise Refused("The downloader (yt-dlp) is missing. Run the installer again.")
    return [yt, "--ignore-config", "--no-cookies", "--no-cookies-from-browser", "-4", "--no-playlist", "--no-warnings",
            "--socket-timeout", "30", "--retries", "3", "-f", "b/bv*+ba", "-S", "res:1080", *args]


def _refusal(err: str) -> str:
    """yt-dlp's error in plain words."""
    e = re.sub(r"https?://\S+", "", err.lower())         # a name or number in the link is not a reason
    for words, text in ((("max-filesize",), f"This video is too big. The limit is {MAX_BYTES // 1_000_000} MB."),
                        (("requested format is not available",), "Only videos can be imported, not photo posts."),
                        (("do not have permission", "private"), "This video is private."),
                        (("ip address is blocked",), "TikTok does not show this video to Clipper. It may be deleted, private or blocked in the server's country."),      # its answer for a number that does not exist, too
                        (("log in", "log into", "login", "cookies"), "TikTok shows this video only to signed-in viewers, so it cannot be imported."),
                        (("http error 429", "http error 403", "challenge", "unexpected response", "rehydration"), "TikTok refused the download for now. Try again in a few hours."),
                        (("not available", "removed", "http error 404"), "This video was removed or cannot be watched here.")):
        if any(w in e for w in words):
            return text
    return "The download failed. Check that the video plays on TikTok, then try again."


def _check_length(seconds: float):
    if seconds < MIN_S:
        raise Refused(f"This video is too short. It needs at least {MIN_S} seconds.")
    if seconds >= MAX_S + 1:
        raise Refused(f"This video is too long. The limit is {MAX_S // 60} minutes.")


def look_up(url: str, vid: str) -> dict:
    """{"handle", "caption"}. TikTok finds a video by its number alone, so only its own answer says who made it."""
    try:
        r = subprocess.run(_ytdlp("-J", "--", url), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                           **pu.popen_kwargs())
    except subprocess.TimeoutExpired:
        raise Refused("TikTok did not answer. Try again later.") from None
    if r.returncode != 0:
        log.warning("look-up of %s failed: %s", vid, r.stderr[-300:])
        raise Refused(_refusal(r.stderr))
    try:
        d = json.loads(r.stdout)
    except ValueError:
        d = None
    if not isinstance(d, dict) or str(d.get("id")) != vid:
        raise Refused("This link does not lead to one TikTok video.")
    if d.get("duration"):
        _check_length(float(d["duration"]))
    handle = str(d.get("uploader") or "").lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", handle):
        raise Refused("TikTok does not say who made this video, so Clipper cannot credit them.")
    return {"handle": handle, "caption": _text(d.get("description") or d.get("title"), 300)}


class _Watch:
    """Handed to vod._run in place of the job: also stops a download that announced no size and grows too big."""

    def __init__(self, ctl, work: Path):
        self.ctl, self.work = ctl, work

    def check(self):
        if _size(self.work) > 2.2 * MAX_BYTES:         # the parts and the joined file exist together for a moment
            raise Refused(_refusal("max-filesize"))
        self.ctl.check()


def _size(folder: Path) -> int:
    n = 0
    for f in folder.glob("src*"):
        try:
            n += f.stat().st_size
        except OSError:                                  # yt-dlp renames and deletes its parts
            pass
    return n


def _download(cfg, ctl, url: str, work: Path) -> tuple[Path, float]:
    """(file, seconds)"""
    src, logf = work / "src.mp4", work / "download.log"
    if shutil.disk_usage(cfg.data_dir).free < 4 * MAX_BYTES:
        raise Refused("The server disk is too full for this download. Free some space and try again.")
    try:
        vod._run(_ytdlp("--max-filesize", str(MAX_BYTES), "--merge-output-format", "mp4", "-o", str(src), "--", url), _Watch(ctl, work),
                 logf, timeout=900)
    except RuntimeError:                         # vod._run's only one
        raise Refused("The download took longer than 15 minutes, so it was stopped. Try again later.") from None
    if not src.exists():
        tail = vod._tail(logf, 2000)
        log.warning("download failed: %s", re.sub(r"https?://\S+", "<url>", tail)[-300:])
        raise Refused(_refusal(tail))
    if src.stat().st_size > MAX_BYTES:
        raise Refused(_refusal("max-filesize"))
    if not any(s.get("codec_type") == "video" for s in cutter.probe(src).get("streams", [])):
        raise Refused("Only videos can be imported, not photo posts.")
    seconds = vod._probe_duration(src) or 0.0
    _check_length(seconds)
    return src, seconds


# ---------------------------------------------------------------- what of it is shown
def text_lines(im) -> list[tuple[float, float, float, float]]:
    """(x0, y0, x1, y1) in shares: rows of letters of one size, far lighter or darker than what is right around them. Bars of a game's
    display count too, which is as well: they should not be cut off either. im = RGB array."""
    import cv2
    import numpy as np
    out = []
    for k in (1.0, 0.5):                    # thick letters show their inside only in the small picture
        g = cv2.cvtColor(im if k == 1 else cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        h, w = g.shape
        for img in (g, 255 - g):
            bw = ((img > 170) & (img.astype(int) - cv2.erode(cv2.blur(img, (3, 3)), np.ones((9, 9), np.uint8)) > 90)).astype(np.uint8)
            c = sorted((int(x), int(y), int(a), int(b)) for x, y, a, b, n in cv2.connectedComponentsWithStats(bw, connectivity=8)[2][1:]
                       if 9 <= b <= 0.1 * h and 0.08 * b <= a <= 9 * b and 0.2 * a * b <= n <= (1.0 if a < 1.5 * b else 0.8) * a * b)
            used: set[int] = set()
            for i, (_x, y, _a, b) in enumerate(c):
                if i in used:
                    continue
                row = [i]
                for j in range(i + 1, len(c)):
                    (X, Y, _, B), last = c[j], c[row[-1]]
                    if X - last[0] - last[2] > 0.9 * b:
                        break
                    if j not in used and X >= last[0] + last[2] / 2 and abs(Y + B - y - b) < 0.25 * b and 0.6 < B / b < 1.7:
                        row.append(j)
                q = [c[r] for r in row]
                words = [z for z in q if z[2] > 1.5 * z[3]]             # letters that hang together, as in Hindi
                if len(q) >= 5 or len(words) >= 2 and all(np.abs(np.diff(bw[Y + B // 2, X:X + A].astype(int))).sum() >= 1.5 * A / B for X, Y, A, B in words):
                    used |= set(row)
                    out.append((q[0][0] / w, min(z[1] for z in q) / h, max(z[0] + z[2] for z in q) / w, max(z[1] + z[3] for z in q) / h))
    return out


def _twice(frames: list[list], i: int) -> list:
    """Boxes that another frame has at the same place of axis i (0 = x, 1 = y) too: once can be a mistake."""
    mid = lambda b: (b[i] + b[i + 2]) / 2        # noqa: E731
    return [b for k, f in enumerate(frames) for b in f if any(abs(mid(b) - mid(o)) < 0.03 for m, g in enumerate(frames) if m != k for o in g)]


def crop_for(size: tuple[int, int], texts: list[list], faces: list[list], shape: float = HALF) -> list[float] | None:
    """Where the picture is cut to fill this shape (the upper half, or cutter.W / cutter.H for the whole clip), as a point [x, y, 0, 0] for cutter._cover; None when that would cut off text or a face.
    texts, faces: the boxes of each frame that was looked at."""
    w, h = size
    i, room = (0, h * shape / w) if w / h > shape else (1, w / shape / h)
    people = _twice(faces, i)
    keep = [(b[i], b[i + 2]) for b in [*_twice(texts, i), *people]]
    lo, hi = (min(a for a, _b in keep) - 0.01, max(b for _a, b in keep) + 0.01) if keep else (0.0, 0.0)
    if hi - lo > room:
        return None
    at = statistics.median((b[i] + b[i + 2]) / 2 for b in people) if people else (0.5, 0.4)[i]       # people in portrait videos are a bit above the middle
    if keep:
        at = min(max(at, hi - room / 2), lo + room / 2)
    at = min(max(at, room / 2), 1 - room / 2)
    return [round(at, 4), 0.5, 0.0, 0.0] if i == 0 else [0.5, round(at, 4), 0.0, 0.0]


def has_captions(texts: list[list]) -> bool:
    """The video has captions of its own: in most pictures a line in the middle at the same height, nearly every time another one, and some
    of them long (the bars of a game are short)."""
    for y in {round((b[1] + b[3]) / 2, 2) for f in texts for b in f}:
        rows = [[b for b in f if abs((b[1] + b[3]) / 2 - y) < 0.03] for f in texts]
        spans = [(min(b[0] for b in r), max(b[2] for b in r)) for r in rows if r]
        spans = [(a, b) for a, b in spans if abs((a + b) / 2 - 0.5) < 0.08]
        if len(spans) >= 0.6 * len(texts) and max(b - a for a, b in spans) > 0.3 and len({round((b - a) / 0.02) for a, b in spans}) >= 0.5 * len(spans):
            return True
    return False


def _look(cfg, src: Path, seconds: float, work: Path) -> tuple[tuple[int, int], list, list]:
    """(size as it is shown, text and faces of LOOKS pictures from the whole video)."""
    import numpy as np
    from PIL import Image

    from . import thumbs
    d = work / "src-look"
    d.mkdir(exist_ok=True)
    pu.run_ffmpeg(pu.low_priority_cmd([cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vf", f"fps={LOOKS / seconds:.5f}", "-frames:v", str(LOOKS), str(d / "%02d.png")]),
                  "look at the import", capture_output=True, timeout=300, **pu.popen_kwargs())
    texts, faces, size, root = [], [], (0, 0), str(cutter.brainmod.root(cfg))
    for f in sorted(d.glob("*.png")):
        im = Image.open(f).convert("RGB")
        size = im.size
        k = 720 / min(size)
        texts.append(text_lines(np.asarray(im.resize((round(im.width * k), round(im.height * k))))))
        halves = [None, (0, 0, 1, 0.5), (0, 0.5, 1, 0.5)] if im.height > im.width else [None, (0, 0, 0.5, 1), (0.5, 0, 0.5, 1)]        # small faces
        faces.append([(x / im.width, y / im.height, (x + w) / im.width, (y + h) / im.height) for p in halves for x, y, w, h in [q["box"] for q in thumbs._look(im, p, root)]])
    shutil.rmtree(d, ignore_errors=True)
    if not texts:
        raise RuntimeError("no picture could be read")
    return size, texts, faces


def captioned(cfg, src: Path, seconds: float, work: Path) -> bool:
    """Do the first 15 minutes of a long video have captions of their own? In doubt no."""
    try:
        return has_captions(_look(cfg, src, min(seconds, 900.0), work)[1])
    except Exception as e:  # noqa: BLE001
        log.warning("%s: no look for captions: %s", src.name, str(e)[:200])
        return False


def _whole(cfg, src: Path, size: tuple[int, int], seconds: float, out: Path) -> Path:
    """The whole picture in the shape of the upper half, in front of itself out of focus. Nothing is scaled down here: the thumbnail is made from it."""
    w, h = size
    cw = round(max(w, h * HALF) / 2) * 2
    ch = round(cw / HALF / 2) * 2
    flt = (f"[0:v]fps={cutter.FPS},split[a][b];[a]scale=180:160:force_original_aspect_ratio=increase,crop=180:160,boxblur=8:2,eq=brightness=-0.1,scale={cw}:{ch}[bg];"
           f"[b]scale={round(w / 2) * 2}:{round(h / 2) * 2}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]")

    def build(use_hw: bool) -> list:
        enc = ["h264_nvenc", "-rc", "constqp", "-qp", "17"] if use_hw and pu.hw_codec(cfg) == "h264_nvenc" else ["libx264", "-preset", "ultrafast", "-crf", "14"]
        return [cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-filter_complex", flt, "-map", "[v]", "-map", "0:a:0?", "-c:v", *enc, "-c:a", "copy", str(out)]

    def wrong() -> str:
        got = vod._probe_duration(out) or 0.0
        return f"the whole picture is {got:.1f} s long, not {seconds:.1f}" if abs(got - seconds) > 0.5 else ""
    with cutter.render_lock(cfg):
        r = pu.run_encode(cfg, build, "import whole", check=wrong)
    if r.returncode != 0:
        raise RuntimeError(f"the video could not be fitted: {r.stderr[-300:]}")
    return out


def _silent(src: Path, seconds: float) -> bool:
    """No sound, or nothing but silence in it."""
    return not cutter.has_sound(cutter.probe(src), src, seconds) or story.loudness(src, 0.0, seconds) <= -60


def shown(cfg, src: Path, seconds: float, work: Path, silent: bool = False) -> tuple[Path, list[float], bool, float]:
    """(the file the clip is made from, the point it is cut around, whether it has captions already, its share of the height).
    Half the width is too small to read on a phone: a tall video that does not fit the upper half fills the clip. A silent one needs the sound of the gameplay."""
    own, texts, faces = False, [], []
    try:
        size, texts, faces = _look(cfg, src, seconds, work)
        own = has_captions(texts)
        point = crop_for(size, texts, faces)
    except Exception as e:  # noqa: BLE001     not looked at: then nothing is cut off
        log.warning("%s: no look for text and faces, the whole picture is shown: %s", src.name, str(e)[:200])
        v = next(s for s in cutter.probe(src)["streams"] if s.get("codec_type") == "video")
        size, point = (int(v["width"]), int(v["height"])), None
        if any(abs(int(x.get("rotation") or 0)) % 180 == 90 for x in v.get("side_data_list", [])):
            size = size[::-1]
    if point:
        return src, point, own, 0.5
    full = cutter.W / cutter.H
    if not silent and size[0] < size[1] and (texts or abs(size[0] / size[1] / full - 1) < 0.03) and (point := crop_for(size, texts, faces, full)):
        return src, point, own, 1.0
    return _whole(cfg, src, size, seconds, work / "src-whole.mkv"), [0.5, 0.5, 0.0, 0.0], own, 0.5


# ---------------------------------------------------------------- the job
def run(cfg, store, ctl, job: dict, work: Path) -> dict:
    """The queue job (vod.run_job): one video becomes one clip."""
    cid = clip_id(job["vid"])
    done = {"stage": "Done: the clip is in Up next", "clip_ids": [cid]}
    if (store.get(cid) or {}).get("vod_job") == job["id"]:       # finished just before a restart
        ctl.set(clips_made=1, clip_ids=[cid])
        return done
    _check_new(store, job["vid"])
    try:
        ctl.tick("downloading", "Looking up the video", 0.02)
        meta = look_up(job["url"], job["vid"])
        handle, url = meta["handle"], address(meta["handle"], job["vid"])
        ctl.set(streamer="@" + handle, title=meta["caption"][:120], url=url, stage="Downloading the video", progress=0.1)
        src, seconds = _download(cfg, ctl, url, work)
        ctl.tick("rendering", "Making the clip", 0.4)
        silent = _silent(src, seconds)
        src, point, own, top = shown(cfg, src, seconds, work, silent)
        cfg = copy.copy(cfg)
        if silent:                   # without the empty track the gameplay counts as the only sound
            pu.run_ffmpeg([cutter.FFMPEG(), "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-c", "copy", str(work / "src-mute.mkv")], "import without sound", check=True, timeout=300, **pu.popen_kwargs())
            src = work / "src-mute.mkv"
            cfg.gameplay = copy.copy(cfg.gameplay)
            cfg.gameplay.volume = 1.0
        if own:                      # the same words twice, one above the other, are hard to read
            cfg.captions = copy.copy(cfg.captions)
            cfg.captions.enabled = False
        ctl.set()                    # raises when the user cancelled meanwhile
        tag, _w, _h = watermark.render_png("@" + handle, work / "handle.png", "small", 0.8)
        ctx = cutter.make_ctx(cfg, "tiktok-" + handle, "tiktok", handle, "", meta["caption"], url,
                              {"source": "import", "hook": "on TikTok", "wall_ts": time.time()}, handle)
        credit = CREDIT.format(handle)
        acct = accounts.get(cfg, job["auto_post"]) if job.get("auto_post") else None
        ctx.update(whole=True, ai_wait=ctl.on_stop == "requeue", story_check=lambda _decision: ctl.set(),         # raises when the user cancelled
                   spike_rel=seconds / 2, lang="auto", top=top, face=point, tag=tag, credit=credit, credits=[credit],
                   yt_channel=posting.legacy_channel(acct) if acct else "main",
                   note={"import": {"url": url, "handle": handle, "permission": True, "permission_wall": job["permission_wall"]}},
                   extra_cols={"origin": "tiktok", "vod_job": job["id"], "auto_post": job.get("auto_post")})
        try:
            try:
                dec = cutter.analyse_and_render(cfg, store, cid, dict(ctx), src, 0.0, min(seconds, CUT_S))
            except cutter.NoAnswer as e:
                if not e.this_clip:
                    raise
                # Claude works but has no answer for this video: the user asked for the clip, so it gets the simple texts
                dec = cutter.analyse_and_render(cfg, store, cid, {**ctx, "ai_error": str(e)}, src, 0.0, min(seconds, CUT_S), no_ai=True)
        except cutter.ShutdownInterrupt as e:
            raise vod.Stopped(str(e)) from e
        if dec["status"] == "kept":
            _check_new(store, job["vid"])
        ctl.set(force=True, clips_made=1, clip_ids=[cid], duration=seconds)       # stored: too late to cancel
        return done
    finally:
        shutil.rmtree(work / "src-look", ignore_errors=True)
        for f in work.glob("src*"):
            f.unlink(missing_ok=True)
        if not store.get(cid):
            shutil.rmtree(cfg.clips_dir / cid, ignore_errors=True)


def credit_of(ai_json) -> str:
    """The credit line of an imported clip, "" for every other clip."""
    try:
        return CREDIT.format(json.loads(ai_json or "{}")["import"]["handle"])
    except (ValueError, KeyError, TypeError):
        return ""
