"""The check on every finished video before it is stored (BRIEF 49): does the picture begin at once, does it stand still where the
recording moves, are sound and picture equally long. The recording itself is the measure, read again in its own way, so a calm
scene is never called frozen. Only the streamer's part is looked at: moving gameplay below would hide a frozen top.

clip()     what is wrong with a file in plain words, and what its first two seconds are like (for growth.py)
strip()    four small pictures of the opening, kept in data/opening after the video is gone"""
from __future__ import annotations

import logging
import math
import subprocess
import time
from pathlib import Path

from . import platform_utils as pu
from .config import find_bin

log = logging.getLogger("clipper.check")
FPS, WIDE = 30, 90                      # frames a second and pixels across that are compared
OPEN_S = 2.0
LONGEST_OPEN, LONGEST = 0.3, 0.5        # seconds a picture may stand still in the opening, and later
STILL, MOVES = 1.5, 4.0                 # grey levels (of 255) of the 8 pixels that changed most: under = the same picture, over = it moved
FAINT, FOLLOWS = 2.5, 0.2                # dark and calm films: averaged over 3 pictures the recording moves more than FAINT, the clip under a fifth of that.
                                        # Good talking clips reach 2.0, so slower movement than this is not told from a calm scene
PRE = 25.0                              # longer than the renderer's own, so both cannot miss the same keyframe
APART = 0.1                             # seconds sound and picture may differ in length
STRIP_S = (0.0, 0.5, 1.0, 2.0)
KEEP_DAYS = 180
CARD_MOST = 120                         # seconds for reading a recording on the graphics card; it takes about 10


def _frames(src, ss: float, dur: float, pre: float, crop: str, high: int, card: bool = False):
    """The pictures of [ss, ss+dur] as small grey ones, one row each. None when the file cannot be read. card = the graphics card decodes:
    the same pictures to the last byte. It must not shrink them too: with that a clip that stood still for 2.7 s was called good."""
    import numpy as np
    from . import cutter
    h = max(2, round(WIDE * high / 1080))
    flt = f"trim=start={pre:.3f},setpts=PTS-{pre:.3f}/TB,fps={FPS}:start_time=0,scale=iw:ih,{crop},scale={WIDE}:{h}:flags=area,format=gray"
    cmd = [find_bin("ffmpeg") or "ffmpeg", "-v", "error", "-dts_delta_threshold", "1000000", "-reinit_filter:v", "0", "-ss", f"{ss - pre:.3f}", "-t", f"{dur + pre:.3f}", "-i", str(src),
           "-map", "0:v:0", "-vf", flt, "-f", "rawvideo", "-"]
    info = cutter.probe(src)
    if any(s.get("codec_type") == "audio" and s.get("channels") for s in info.get("streams", [])):
        cmd += ["-map", "0:a:0", "-c", "copy", "-f", "null", "-"]          # as in the render: ffmpeg counts from the first stream it opens
    go = lambda c, most: pu.run_ffmpeg(pu.low_priority_cmd(c), "check", capture_output=True, timeout=most, **pu.popen_kwargs())      # noqa: E731
    r = None
    if card and cutter._card_can(info) and time.time() >= pu._card["until"]:
        try:
            r = go([cmd[0], "-hwaccel", "cuda", *cmd[1:]], CARD_MOST)
        except subprocess.TimeoutExpired:
            log.warning("the graphics card hangs, %s is read on the processor", src)
    try:
        if r is None or r.returncode or b"hardware accelerator failed" in r.stderr:        # no card, or it is busy
            r = go(cmd, 900)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("%s could not be read: %s", src, e)
        return None
    n = len(r.stdout) // (WIDE * h)
    return np.frombuffer(r.stdout[:n * WIDE * h], np.uint8).reshape(n, h, WIDE).astype(np.int16) if r.returncode == 0 and n else None


def _change(a, b):
    """How far each picture of `b` is from `a`: the mean of the 8 pixels that changed most."""
    import numpy as np
    d = np.abs(b - a).reshape(len(b), -1)
    return np.partition(d, -8, axis=1)[:, -8:].mean(axis=1)


def stills(v) -> list[tuple[int, int]]:
    """[(first, last + 1)] of the pictures that stay the same for more than LONGEST_OPEN."""
    out, i, least = [], 0, int(LONGEST_OPEN * FPS) + 1
    while i + least <= len(v):
        end = i + 1
        while end < len(v):
            c = _change(v[i], v[end:end + 60])
            moved = (c >= STILL).nonzero()[0]
            end += int(moved[0]) if len(moved) else len(c)
            if len(moved):
                break
        if end - i >= least:
            out.append((i, end))
        i = end
    return out


def _left_behind(made, real) -> bool:
    """Does the recording move a little while the clip does not follow at the same places? The mean of 3 pictures takes the grain away."""
    import numpy as np
    if min(len(made), len(real)) < 5:
        return False
    m, r = (sum(v[i:len(v) - 2 + i] for i in range(3)).reshape(len(v) - 2, -1) / 3 for v in (made, real))
    n = min(len(m), len(r))
    d = r[1:n] - r[0]
    far = np.partition(np.abs(d), -8, axis=1)[:, -8:].mean(axis=1)
    t = int(far.argmax())                       # where the recording is furthest away: before that a clip that follows late looks frozen too
    most = np.argpartition(np.abs(d[t]), -8)[-8:]
    return bool(far[t] > FAINT and ((m[t + 1] - m[0]) * np.sign(d[t]))[most].mean() < FOLLOWS * far[t])


def frozen(made, real) -> tuple[str, float]:
    """(what is wrong or "", seconds the picture stands still at the start for whatever reason)."""
    runs = stills(made)
    start = runs[0][1] / FPS if runs and runs[0][0] == 0 else 0.0
    for a, b in runs:
        opening = a < OPEN_S * FPS
        if (b - a) / FPS <= (LONGEST_OPEN if opening else LONGEST) or real is None:
            continue
        r = real[a + 2:b - 2]               # the two can be one picture apart
        if len(r) > 1 and (_change(r[0], r[1:]).max() > MOVES or _left_behind(made[a + 2:b - 2], r)):
            return (f"the picture stands still for {(b - a) / FPS:.1f} seconds " + ("at the start" if a < FPS else f"at second {a / FPS:.0f}") + ", but the stream moves there"), start
    return "", start


def bands(cap_y: int, top_h: int) -> list[tuple[float, float]]:
    """Where captions of up to three lines change the picture, as shares of the streamer's part."""
    return [((cap_y - 180) / top_h, (cap_y + 180) / top_h)]


def _loud(path, at: float = 0.0) -> list[float]:
    """Level of each quarter of a second of the opening, in dB."""
    import numpy as np
    cmd = [find_bin("ffmpeg") or "ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-t", str(OPEN_S), "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    r = pu.run_ffmpeg(cmd, "check", capture_output=True, timeout=120, **pu.popen_kwargs())
    x = np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16).astype(float) / 32768
    return [round(max(-90.0, 20 * math.log10(max(1e-9, float(np.sqrt((x[i:i + 4000] ** 2).mean()))))), 1) for i in range(0, len(x) - 3999, 4000)]


def times(path) -> str:
    """Does the picture begin at once, and are both equally long?"""
    from . import cutter
    has = {s.get("codec_type"): s for s in cutter.probe(path).get("streams", [])}
    v, a = has.get("video"), has.get("audio")
    if not v:
        return "it has no picture"
    late = float(v.get("start_time") or 0)
    if late > 0.05:
        return f"the picture starts {late:.2f} seconds late"
    if a and abs(float(v.get("duration") or 0) - float(a.get("duration") or 0)) > APART:
        return f"the picture is {float(v['duration']):.1f} seconds long and the sound {float(a['duration']):.1f}"
    return ""


def clip(path: Path, src, ss: float, dur: float, *, face=None, top: float = 1.0, bands=(), at: float = 0.0, crop: str = "") -> dict:
    """Compare [at, at+dur] of a finished file with [ss, ss+dur] of the recording it was made from. top = share of the height that shows
    the streamer; bands = [(from, to)] shares of the height that carry captions. {"why": "" when all is well, "frozen", "moves", "loud"}."""
    from . import cutter
    high = round(cutter.H * top / 2) * 2
    why = times(path)
    made = _frames(path, at, dur, 0.0, crop or f"crop=iw:{high}:0:0", high)
    real = _frames(src, ss, dur, min(ss, PRE), cutter._cover(high, face).split(",scale=")[0], high, card=True)
    if made is None or real is None or len(made) < 2:
        return {"why": why or "the finished video could not be checked", "frozen": None, "moves": None, "loud": []}
    for v in (made, real):
        for a, b in bands:
            v[:, max(0, int(a * v.shape[1])):max(0, math.ceil(b * v.shape[1]))] = 0
    bad, start = frozen(made, real)
    o = made[:int(OPEN_S * FPS)]
    return {"why": why or bad, "frozen": round(start, 2), "moves": round(float(sum(_change(o[i], o[i + 1:i + 2])[0] for i in range(len(o) - 1)) / (len(o) - 1)), 2), "loud": _loud(path, at)}


def kept(cfg, clip_id: str) -> Path:
    return Path(cfg.data_dir) / "opening" / f"{clip_id}.jpg"


def strip(path: Path, out: Path) -> None:
    """Four small pictures of the opening side by side, about 20 KB. Those older than KEEP_DAYS go."""
    for f in out.parent.glob("*.jpg"):
        if f.stat().st_mtime < time.time() - KEEP_DAYS * 86400:
            f.unlink(missing_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    pick = "+".join(f"eq(n,{round(t * FPS)})" for t in STRIP_S)
    pu.run_ffmpeg([find_bin("ffmpeg") or "ffmpeg", "-v", "error", "-y", "-t", "3", "-i", str(path), "-vf", f"select='{pick}',scale=180:-2,tile={len(STRIP_S)}x1", "-frames:v", "1", "-q:v", "6", str(out)],
                  "check", capture_output=True, timeout=120, **pu.popen_kwargs())
