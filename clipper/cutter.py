"""Cut worker: spike -> analysis window -> whisper once -> AI (or heuristic) picks the range -> vertical render."""
from __future__ import annotations

import errno
import logging
import math
import os
import re
import queue
import shutil
import statistics
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import json

from . import ai as aimod
from . import notify
from . import captions as caps
from . import spikes as spk
from . import sources as srcmod
from . import audience, check, crash, gameplay, growth, levels, makers, message, thumbs
from . import languages
from . import names
from . import niches
from . import brain as brainmod
from . import config as C
from .clean import near
from .config import find_bin
from . import platform_utils as pu
from .store import ClipKept
from .fonts import load_font as _load_font

W, H = 1080, 1920
SPLIT_TOP = 0.40        # share of the height the streamer gets in the split layout (gameplay fills the rest)
FULL_SCREEN = "Full screen on purpose: this clip is part of the layout test."
PIECE_SECONDS = 30      # length of one stored gameplay piece
FPS = 30
PRE_ROLL = 10.0         # seconds decoded before the cut: a .ts shows no picture until its next keyframe after a seek
FFMPEG = lambda: find_bin("ffmpeg") or "ffmpeg"  # noqa: E731
FFPROBE = lambda: find_bin("ffprobe") or "ffprobe"  # noqa: E731


def probe(path, entries="format=duration:stream=avg_frame_rate,codec_type") -> dict:
    import json
    r = subprocess.run([FFPROBE(), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **pu.popen_kwargs(low=False))
    return json.loads(r.stdout or "{}")


def render_lock(cfg, blocking: bool = True):
    """One render at a time on the whole machine (the watcher and the review page are separate processes).
    Always take it before an ffmpeg slot, never the other way round."""
    return pu.file_lock(cfg.data_dir / "render.lock", blocking=blocking)


def _cover(h: int, face=None, fy: float = 0.5, card: bool = False) -> str:
    """Fill 1080 x h and crop around the middle of face ([x, y, w, h] fractions), else around the centre / fy."""
    cx, cy = (face[0] + face[2] / 2, face[1] + face[3] / 2) if face else (0.5, fy)
    return (f"crop='min(iw,ih*{W}/{h})':'min(ih,iw*{h}/{W})':'clip(iw*{cx:.4f}-ow/2,0,iw-ow)':'clip(ih*{cy:.4f}-oh/2,0,ih-oh)',"
            + (f"scale_cuda={W}:{h}:interp_algo=bicubic:format=yuv420p,setsar=1" if card else f"scale={W}:{h},setsar=1"))


def _card_can(info: dict) -> bool:
    """A source whose picture comes out the same on the graphics card. Turned, 10-bit and other colours take the normal way."""
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    return (v.get("pix_fmt") == "yuv420p" and v.get("color_space", "unknown") in ("bt709", "unknown")
            and v.get("color_range", "unknown") in ("tv", "unknown")
            and not any(d.get("rotation") for d in v.get("side_data_list", [])))


def height(top: float | None = None) -> int:
    """The streamer's part in pixels when gameplay is below it."""
    return round(H * (top or SPLIT_TOP) / 2) * 2


def caption_y(top_h: int) -> int:
    """Centre of the captions: on the border of the two videos, or low in the picture when there is only one."""
    return top_h if top_h < H else int(H * 0.70)


def build_filter(top_h: int, captions, n_pieces: int, has_audio: bool, face=None, volume: float = 0.1,
                 loudnorm: bool = True, pre: float = 0.0, crops=(), tag: bool = False,
                 card: bool = False, note: dict | None = None) -> tuple[str, str]:
    """(graph of the picture, graph of the sound or ""). Two graphs: in one, ffmpeg keeps every full picture in memory while
    it waits for sound, and a recording whose sound stops took over 4 GB. Inputs: 0 = the stream, 1..n = gameplay pieces (1080 wide, each with sound), then
    the caption PNGs [(png, start, end)], then with `tag` the creator's name, then with `note` the Super Chat card (message.plan). top_h = 1920 and no pieces = the stream alone at full height.
    crops: which part of a taller piece is shown, 0 = top to 1 = bottom.
    card: the same picture, made on the NVIDIA card from frames that are there already (pu.card_args). overlay_cuda needs a base
    made by hwupload: after scale_cuda its frames are a few pixels wider than announced and the next filter refuses them.
    The stream input starts `pre` seconds before the clip. Where it has no picture or sound (yet, or any more), the nearest
    frame is held and silence is filled in, so both always start at 0 and last until render's -t."""
    stereo = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
    same = "setparams=range=tv:colorspace=bt709"         # only a label, so that no filter asks for a conversion
    fmt, over = (same, "overlay_cuda") if card else ("format=yuv420p", "overlay")
    # a stream can change its size in the middle: every picture is first brought to the size of the first one (render keeps ffmpeg
    # from building the graph again, which would start captions, tag and gameplay anew). On the card ffmpeg builds it again all the
    # same and stops with an error, so such a recording takes the normal way
    size = "" if card else "scale=iw:ih,"
    sound = []
    parts = [f"[0:v]trim=start={pre:.3f},setpts=PTS-{pre:.3f}/TB,fps={FPS}:start_time=0,{size}{_cover(top_h, face, card=card)},{fmt},"
             f"tpad=stop=-1:stop_mode=clone[top]"]
    last = "top"
    if card:
        parts.append(f"color=black:s={W}x{H}:r={FPS}:d=0.034,format=yuv420p,{same},hwupload,tpad=stop=-1:stop_mode=clone[black]")
        parts.append("[black][top]overlay_cuda=0:0[pic]")
        last = "pic"
    if n_pieces:
        for i in range(1, n_pieces + 1):
            at = crops[i - 1] if crops else 0.5
            parts.append(f"[{i}:v]fps={FPS},crop={W}:{H - top_h}:0:(ih-oh)*{at:g},"
                         + (f"scale_cuda={W}:{H - top_h}:format=yuv420p:passthrough=0," if card else "")
                         + f"setsar=1,{fmt},setpts=PTS-STARTPTS[g{i}]")
            sound.append(f"[{i}:a]{stereo},asetpts=PTS-STARTPTS[h{i}]")
        parts.append("".join(f"[g{i}]" for i in range(1, n_pieces + 1)) + f"concat=n={n_pieces}[game]")
        sound.append("".join(f"[h{i}]" for i in range(1, n_pieces + 1)) + f"concat=n={n_pieces}:v=0:a=1[ga]")
        # only the gameplay can end the picture (length_problem notices that): if the stream did, concat would wait for the
        # next piece forever
        parts.append(f"[pic][game]overlay_cuda=0:{top_h}:shortest=1[base]" if card else "[top][game]vstack=inputs=2:shortest=1[base]")
        last = "base"

    def picture(i: int) -> str:
        if not card:
            return f"[{i}:v]"
        parts.append(f"[{i}:v]format=yuva420p,{same},hwupload[p{i}]")
        return f"[p{i}]"
    for i, (_, s, e) in enumerate(captions):
        parts.append(f"[{last}]{picture(1 + n_pieces + i)}{over}=(W-w)/2:{note['cap_y'] if note else caption_y(top_h)}-h/2:"
                     f"enable='gte(t,{s:.3f})*lt(t,{e:.3f})'[v{i}]")
        last = f"v{i}"
    if tag:
        parts.append(f"[{last}]{picture(1 + n_pieces + len(captions))}{over}=48:150[tagged]")
        last = "tagged"
    if note:
        parts.append(f"[{last}]{picture(1 + n_pieces + len(captions) + tag)}{over}=(W-w)/2:{note['y']}:enable='lt(t,{note['until']:.3f})'[noted]")
        last = "noted"
    # setsar comes last: NVENC crashes when the pixel shape changes between two frames
    parts.append(f"[{last}]setsar=1{'' if card else ',format=yuv420p'}[vout]")
    # normalise the streamer first and mix the gameplay under it afterwards, so its share stays exact
    voice = (f"[0:a:0]atrim=start={pre:.3f},asetpts=PTS-{pre:.3f}/TB,{stereo},aresample=async=1:first_pts=0" +
             (",loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100" if loudnorm else "") + ",apad")
    if n_pieces:
        sound.append(f"{voice}[sa]" if has_audio else "anullsrc=r=44100:cl=stereo[sa]")
        alone = volume >= 1 and not has_audio           # the only sound of the clip (a silent import)
        sound.append(f"[ga]{'loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100' if alone else f'volume={volume:g}'},apad[gb]")
        sound.append("[sa][gb]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.84:level=0[aout]")
    elif has_audio:
        sound.append(f"{voice}[aout]")
    return ";".join(parts), ";".join(sound)


def extract_wav(src, ss: float, dur: float, wav: Path) -> bool:
    # the picture is opened too: ffmpeg counts from the first stream it opens, and a sound that begins later put the captions early
    r = subprocess.run(pu.ffmpeg_cmd([FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-dts_delta_threshold", "1000000", "-ss", f"{ss:.3f}", "-t", f"{dur:.3f}",
                        "-i", str(src), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", "16000", str(wav),
                        "-map", "0:v:0?", "-c", "copy", "-f", "null", "-"]), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       **pu.popen_kwargs())
    if r.returncode != 0:
        logging.getLogger("clipper.cutter").warning("wav extract failed: %s", r.stderr[-200:])
    return r.returncode == 0 and wav.stat().st_size > 1000          # else only the head of the file


def has_sound(info: dict, path, end: float = math.inf) -> bool:
    """Is there sound before second `end`? A track can be announced and stay empty (a recording that lost its sound): ffmpeg refuses to filter that."""
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not a or a.get("channels"):
        return bool(a)
    r = subprocess.run([FFPROBE(), "-v", "error", "-select_streams", "a:0", "-read_intervals", "%+#1", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, errors="replace", **pu.popen_kwargs(low=False))
    first = r.stdout.split(",")[0].strip()
    return first not in ("", "N/A") and float(first) - float(info["format"].get("start_time") or 0) < end


def _lengths(path: Path) -> dict:
    return {st.get("codec_type"): float(st.get("duration") or 0) for st in probe(path).get("streams", [])}


def length_problem(path: Path, dur: float, sound: bool) -> str:
    """What is wrong with the length of a finished file, or "". ffmpeg reports success for a picture or sound that ends early."""
    has = _lengths(path)
    for kind, name in (("video", "picture"), ("audio", "sound")):
        if (kind == "video" or sound) and abs(has.get(kind, 0.0) - dur) > 0.5:
            return f"the {name} is {has.get(kind, 0.0):.1f} s long, not {dur:.1f}"
    return ""


def damaged(f) -> str:
    """What ffmpeg says when it decodes a gameplay piece once, "" = nothing wrong."""
    r = pu.run_ffmpeg(pu.low_priority_cmd([FFMPEG(), "-v", "error", "-xerror", "-i", str(f), "-f", "null", "-"]), "gameplay check",
                      capture_output=True, text=True, errors="replace", timeout=300, **pu.popen_kwargs())
    if pu.killed(r.returncode):                 # says nothing about the piece: gameplay must not throw it out
        raise RuntimeError(f"{Path(f).name} could not be checked, the memory was full")
    return r.stderr.strip()[-200:] or (f"code {r.returncode}" if r.returncode else "")


def render(src: Path, ss: float, dur: float, out_mp4: Path, thumb: Path, work: Path, cfg, words, *, face=None, lang: str = "",
           top: float | None = None, pieces=(), crops=(), starts=(), tag: Path | None = None, again: bool = False, note: dict | None = None) -> dict:
    """Render [ss, ss+dur] of src. `words` are [(text, start, end)] in clip time, `pieces` local gameplay files of
    PIECE_SECONDS each, `crops` the part of each that is shown (see build_filter), `starts` the second each begins at, `tag` a small picture
    with the creator's name, `note` the Super Chat card (message.plan). again = the first result was not good (check.py): a longer run-up, and not on the graphics card. lang = what is spoken: its strong words are masked besides those of the viewers' languages. Gameplay never fails a clip: when that render breaks, the stream is rendered alone at full height.
    Returns {"layout": "split" | "crop", "top", "cap_y", "captions", "note", "card": the Super Chat card that was laid in, or None}."""
    log = logging.getLogger("clipper.cutter")
    ff = FFMPEG()
    work.mkdir(parents=True, exist_ok=True)
    capl = caps.captions_from_words(words, work, cfg.captions, *([note["cap_w"]] if note else []), langs=near(lang, *audience.current(cfg)["hears"])) if cfg.captions.enabled else []
    info = probe(src)
    has_audio = has_sound(info, src, ss + dur)

    pre = min(ss, PRE_ROLL * 3 if again else PRE_ROLL)

    def attempt(files) -> int:
        for f in files:        # a damaged piece only freezes the picture, so each one is decoded once first
            if bad := damaged(f):
                raise RuntimeError(f"{Path(f).name} is damaged: {bad}")
        top_h = height(top) if files else H
        shown = note if note and note["top_h"] == top_h else None      # its place was found for this layout only

        def build(use_hw: bool, card: bool = False) -> list:
            flt, sound = build_filter(top_h, capl, len(files), has_audio, face, float(cfg.gameplay.volume),
                                      bool(cfg.audio.loudnorm), pre, crops, bool(tag), card, shown)
            once, each = pu.card_args() if card else ([], [])
            # renders run at low priority (run_encode applies it) so the live recorders (streamlink) always get CPU first
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", *once, *each]
            if use_hw:
                cmd += pu.hwaccel_input_args(cfg, True)
            # a missing part of more than 10 s must stay as long as it was, else sound and picture leave the captions
            cmd += ["-dts_delta_threshold", "1000000", "-reinit_filter:v", "0", "-ss", f"{ss - pre:.3f}", "-t", f"{dur + pre:.3f}", "-i", str(src)]
            for i, f in enumerate(files):
                cmd += [*each, *(["-ss", f"{starts[i]:.2f}"] if starts and starts[i] else []), "-i", str(f)]
            for f in [*(c[0] for c in capl), *([tag] if tag else []), *([shown["png"]] if shown else [])]:
                cmd += ["-i", str(f)]
            cmd += ["-filter_complex", flt, "-map", "[vout]"] + (["-filter_complex", sound, "-map", "[aout]"] if sound else [])
            cmd += pu.video_encoder_args(cfg, use_hw, card)   # hardware encoder (VideoToolbox/NVENC/QSV/AMF) or libx264
            return cmd + ["-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out_mp4)]

        with render_lock(cfg):
            # everything on the card, else only the encoder, else libx264
            r = pu.run_encode(cfg, build, "render", card=(lambda: build(True, True)) if _card_can(info) and not again else None,
                              check=lambda: length_problem(out_mp4, dur, bool(files) or has_audio))
        if pu.killed(r.returncode):
            raise pu.TooMuchMemory(r.stderr)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg render failed: {r.stderr[-800:]}")
        return top_h

    files, why = list(pieces or [])[:math.ceil(dur / PIECE_SECONDS)], ""
    try:
        top_h = attempt(files)
    except Exception as e:  # noqa: BLE001
        if not files or isinstance(e, pu.TooMuchMemory):
            raise
        why = f"gameplay could not be used: {e}"[:300]
        log.warning("%s; rendering %s without it", why, out_mp4.parent.name)
        files = []
        top_h = attempt(files)
    shown = note if note and note["top_h"] == top_h else None
    ts = min(max(dur * 0.55, 0.5), max(dur - 0.5, 0.0))
    pu.run_ffmpeg([ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{ts:.2f}", "-i", str(out_mp4),
                   "-frames:v", "1", "-q:v", "3", str(thumb)], "thumbnail", capture_output=True, **pu.popen_kwargs())
    return {"layout": "split" if files else "crop", "top": round(top_h / H, 2), "cap_y": note["cap_y"] if shown else caption_y(top_h),
            "captions": len(capl), "note": why, "card": shown}


def make_frame_sheet(src: Path, a_off: float, wlen: float, out: Path, every: float = 10.0,
                     cols: int = 4, width: int = 360) -> list[float]:
    """Contact sheet of the analysis window (one frame every `every` s, time-labelled) for the AI. Returns frame times."""
    from PIL import Image, ImageDraw, ImageFont
    work = out.parent / "frames"
    work.mkdir(parents=True, exist_ok=True)
    r = pu.run_ffmpeg(pu.low_priority_cmd([FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{a_off:.2f}", "-t", f"{wlen:.2f}",
                        "-i", str(src), "-vf", f"fps=1/{every},scale={width}:-2", "-q:v", "5",
                        str(work / "f_%03d.jpg")]), "frame sheet", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, **pu.popen_kwargs())
    files = sorted(work.glob("f_*.jpg"))
    if r.returncode != 0 or not files:
        return []
    ims = [Image.open(f).convert("RGB") for f in files]
    w, h = ims[0].size
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * w, rows * h), (0, 0, 0))
    try:
        font = _load_font("bold", 22)
    except OSError:
        font = ImageFont.load_default()
    times = []
    d = ImageDraw.Draw(sheet)
    for i, im in enumerate(ims):
        x, y = (i % cols) * w, (i // cols) * h
        sheet.paste(im.resize((w, h)), (x, y))
        t = i * every
        times.append(t)
        d.rectangle([x, y, x + 86, y + 30], fill=(0, 0, 0))
        d.text((x + 6, y + 3), f"t={t:.0f}s", fill=(255, 225, 77), font=font)
    sheet.save(out, quality=82)
    shutil.rmtree(work, ignore_errors=True)
    return times


_FACECAM_CACHE: dict[str, tuple[list, float]] = {}


def find_facecam(cfg, ctx: dict, src: Path, at: float, work: Path, no_ai: bool = False):
    """Ask Claude where the webcam is in a frame from the middle of the clip. Falls back to the last box found for
    this stream in the past 20 min, else None."""
    key = ctx.get("key", "")
    cached = _FACECAM_CACHE.get(key)
    if no_ai or not cfg.ai.enabled:
        return cached[0] if cached and time.time() - cached[1] < 1200 else None
    frame = work / "facecam.jpg"
    r = pu.run_ffmpeg(pu.low_priority_cmd([FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.2f}",
                        "-i", str(src), "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "3", str(frame)]),
                       "facecam frame", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **pu.popen_kwargs())
    box = None
    if r.returncode == 0 and frame.exists():
        try:
            box = aimod.detect_facecam(cfg, frame)
        except Exception as e:
            logging.getLogger(f"clipper.{key}").warning("facecam detection failed: %s", e)
            if cached and time.time() - cached[1] < 1200:
                return cached[0]
    if box:
        _FACECAM_CACHE[key] = (box, time.time())
    logging.getLogger(f"clipper.{key}").info("facecam: %s", [round(v, 3) for v in box] if box else "none")
    return box


def find_face(cfg, ctx: dict, src: Path, start: float, dur: float, work: Path, no_ai: bool = False):
    """[x, y, w, h] fractions to keep in view: the webcam box, else the face seen most (local model), else None."""
    log = logging.getLogger(f"clipper.{ctx.get('key', '')}")
    try:
        ctx["webcam"] = box = find_facecam(cfg, ctx, src, start + dur * 0.5, work, no_ai)       # this one has edges, the place of a face has none (thumbs.py)
        if box:
            return box
    except Exception as e:  # noqa: BLE001
        log.warning("facecam detection failed: %s", e)
    try:
        from . import senses
        tracks: dict = {}
        w, h, _ = senses._probe(src)
        # a webcam face is too small for the model in the full picture, so each corner is searched enlarged as well
        for crop in [None, *((x * w * 3 // 5, y * h // 2, w * 2 // 5, h // 2) for x in (0, 1) for y in (0, 1))]:
            for row in senses.faces(src, start, dur, fps=0.5, crop=crop, root=str(brainmod.root(cfg))):
                for f in row["faces"]:
                    tracks.setdefault((crop, f["id"]), []).append(f["box"])
        if tracks:
            boxes = max(tracks.values(), key=lambda bs: sum(b[2] * b[3] for b in bs))
            return [round(statistics.median(v), 4) for v in zip(*boxes)]
    except Exception as e:  # noqa: BLE001
        log.warning("local face detection failed: %s", e)
    return None


EYES_DOWN = 0.55        # over this the eyes are closed or look at the floor
FILLER_FIRST = False    # True = a clip may begin with "so", "um", "yaar" (languages.py)


def _empty(word: str, fillers) -> bool:
    """A filler word of the table; one that can also mean something counts only with a comma or a full stop behind it, and never as a shout."""
    w = word.strip().lower()
    return w.strip(",.\u2026\u0964-") in fillers or w[:-1] + "," in fillers and w[-1] in ",.\u2026\u0964"


def past_filler(start: float, end: float, words, lang: str, lo: float, payoff: float | None = None) -> float:
    """The start behind up to three filler words. Not over a pause of more than a second (something may be seen there), and never into the
    last second before the payoff."""
    fillers = getattr(languages.LANGS.get(lang), "fillers", ())
    said = [w for w in words if start - 0.05 <= w[1] < end]
    n = next((i for i, w in enumerate(said[:4]) if not _empty(w[0], fillers)), 0)
    if FILLER_FIRST or not n or any(b[1] - a[2] > 1 for a, b in zip(said, said[1:n + 1])):
        return start
    at = round(max(said[n - 1][2], said[n][1] - 0.15), 2)
    return at if at > start and end - at >= lo and (payoff is None or at <= payoff - 1) else start


def on_a_face(cfg, src: Path, a_off: float, start: float, end: float, face, words, lo: float, hi: float) -> tuple[float, str]:
    """(where the clip starts, "yes" | "moved" | ""). The first picture should show open eyes. Up to a second earlier or later, but never
    into a word, never past the first word of the clip, and the length stays between lo and hi. "" = no such picture near."""
    from . import senses
    if not face or face[3] <= 0:
        return start, ""
    w, h, _ = senses._probe(src)
    ch = min(h, max(face[3] * h * 2.5, h / 4))          # the face and some room, enlarged: a webcam is too small for the model
    cw = min(w, max(ch * 4 / 3, face[2] * w * 1.5))
    x, y = (min(max(0, c - s / 2), full - s) for c, s, full in ((w * (face[0] + face[2] / 2), cw, w), (h * (face[1] + face[3] / 2), ch, h)))
    first = max(0.0, start - 1)
    rows = senses.faces(src, a_off + first, start + 1 - first, fps=8, crop=[int(v) // 2 * 2 for v in (x, y, cw, ch)], root=str(brainmod.root(cfg)))
    seen = [first + i / 8 for i, r in enumerate(rows) if any(f["down"] < EYES_DOWN for f in r["faces"])]
    if any(abs(t - start) < 0.07 for t in seen):
        return start, "yes"
    before = max((e for _t, s, e in words if s < start - 0.05), default=0.0)
    after = min((s for _t, s, _e in words if s >= start - 0.05), default=start + 1)
    free = [t for t in seen if before < t <= after and lo <= end - t <= hi]
    return (round(min(free, key=lambda t: abs(t - start)), 2), "moved") if free else (start, "")


class ShutdownInterrupt(Exception):
    """The AI subprocess was terminated because the tool is stopping."""


class NoAnswer(Exception):
    """The AI gave no answer and the caller can wait for one (ctx["ai_wait"]). this_clip: the AI works, only this moment has no usable answer."""

    def __init__(self, msg: str, this_clip: bool = False, once_more: bool = False):
        super().__init__(msg)
        self.this_clip = this_clip
        self.once_more = once_more          # it may have been bad luck: worth a second try later


def _ai_works(cfg) -> bool:
    """A tiny question after a big one failed: is Claude down, or is it only that one?"""
    try:
        aimod.run_claude(cfg, 'Answer with this JSON only: {"ok": true}')
        return True
    except ValueError:                      # an answer, only not JSON
        return True
    except Exception:  # noqa: BLE001
        return False


_slow: dict = {}            # data folder: {moment: when its question failed}, since the last answer


def _slow_for_all(cfg, cid: str) -> bool:
    """Three different moments in a row without an answer: Claude is down or too slow, whatever it says to a tiny question. Counted for
    3 hours, so that one bad moment that is left alone does not wait for ever."""
    now, d = time.time(), _slow.setdefault(str(cfg.data_dir), {})
    d[cid] = now
    return sum(now - t < 3 * 3600 for t in list(d.values())) >= 3


def _disk_full(e: BaseException) -> bool:
    return getattr(e, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or bool(re.search("No space left|disk is full|Disk quota exceeded", str(e), re.I))


def _stopping(e: BaseException) -> bool:
    """Was Claude ended by our own shutdown?"""
    return bool(re.search(r"exited (143|-15|130|-2)\b", str(e)))


def make_ctx(cfg, key: str, platform: str, display_name: str, game: str, stream_title: str, url: str,
             spike: dict, handle: str = "", niche: str = "", source_niche: str = "") -> dict:
    """The analysis context. `niche` is the job's explicit niche, `source_niche` the stream's own setting; both empty =
    chosen by stream category, else the configured default (niches.resolve). The resolved id is ctx["niche"]."""
    nid = niches.resolve(cfg, niche, game or "", stream_title or "", source=source_niche)
    return {"key": key, "platform": platform, "display_name": display_name, "handle": handle or display_name,
            "game": game or "", "stream_title": stream_title or "", "url": url, "spike": spike, "niche": nid,
            "seo": srcmod.seo_match(cfg, game or "", stream_title or "", nid)}


def build_timeline(a: float, b: float, sess, det, spike_rel: float) -> list[dict]:
    """5 s rows over the window: chat count/unique/top tokens/samples and audio z. t is relative to window start."""
    step = 5.0
    n = max(1, int((b - a) // step) + (1 if (b - a) % step else 0))
    rows = [{"t": i * step, "count": 0, "users": 0, "tokens": {}, "samples": [], "audio_z": None, "supers": 0}
            for i in range(n)]
    if det is not None and sess is not None:
        for bk in det.buckets_between(sess.wall_pos(a) - 5, sess.wall_pos(b) + 5):
            t = sess.rec_pos((bk["start"] + bk["end"]) / 2) - a
            if not 0 <= t < n * step:
                continue
            r = rows[int(t // step)]
            r["count"] += bk["count"]
            r["users"] += bk["users"]
            r["supers"] += bk["supers"]
            for tok, c in bk["top"]:
                r["tokens"][tok] = r["tokens"].get(tok, 0) + c
            r["samples"] += bk["samples"]
    if sess is not None and getattr(sess, "audio", None) is not None:
        for t, _db, z in sess.audio.series(a, b):
            r = rows[min(n - 1, int((t - a) // step))]
            r["audio_z"] = max(z, r["audio_z"]) if r["audio_z"] is not None else z
    for r in rows:
        r["top"] = sorted(r.pop("tokens").items(), key=lambda kv: -kv[1])[:4]
        r["samples"] = r["samples"][:3]
    return rows


def _clip_words(words, start: float, end: float):
    """The words of the cut, in its own time. One that is mostly outside is the tail of the sentence before it (or the next one), no caption."""
    out = []
    for t, s, e in words:
        if min(e, end) - max(s, start) < 0.5 * (e - s):
            continue
        out.append((t, max(0.0, s - start), min(end - start, e - start)))
    return out


def analyse_and_render(cfg, store, cid: str, ctx: dict, src, a_off: float, wlen: float, no_ai: bool = False,
                       created_wall: float | None = None) -> dict:
    """Make one clip and store it. Returns the decision. A clip that is already queued, posted, saved or changed by the user is left alone:
    status "kept", nothing is written and no AI is asked."""
    try:
        if not store.kept(cid):
            return _analyse_and_render(cfg, store, cid, ctx, src, a_off, wlen, no_ai, created_wall)
    except ClipKept:                        # posted or saved while this one was being made
        shutil.rmtree(cfg.clips_dir / cid / "work", ignore_errors=True)
    except Exception:
        if not store.get(cid):              # half a video: nobody can watch it, and it keeps a full disk full
            shutil.rmtree(cfg.clips_dir / cid / "work", ignore_errors=True)
            for f in ("clip.mp4", "thumb.jpg"):
                (cfg.clips_dir / cid / f).unlink(missing_ok=True)
        raise
    finally:
        for f in ("original.jpg", "frames.jpg"):        # what the AI was shown: nobody needs it afterwards
            (cfg.clips_dir / cid / f).unlink(missing_ok=True)
    logging.getLogger(f"clipper.{ctx['key']}").info("clip %s is already queued, posted, saved or changed by you: left as it is", cid)
    row = store.get(cid) or {}
    return {"status": "kept", "title": row.get("title") or "", "description": row.get("description") or "", "score": row.get("score"),
            "path": row.get("path") or None}


def _analyse_and_render(cfg, store, cid, ctx, src, a_off, wlen, no_ai, created_wall) -> dict:
    """Whisper the whole window once, decide the range (AI or heuristic), render, store. Returns the decision."""
    from . import posting, second           # posting imports this module
    log = logging.getLogger(f"clipper.{ctx['key']}")
    t0 = time.time()
    cdir = cfg.clips_dir / cid
    work = cdir / "work"
    work.mkdir(parents=True, exist_ok=True)
    spike = ctx["spike"]
    chat = ctx.pop("chat", None)                 # who wrote what stays out of analysis.json
    given = ctx.pop("given_words", None)        # vod.py had the whole file transcribed already
    words, heard = given or ([], {})
    words = caps.captions_of(words, cfg.captions)
    if given is None and (cfg.captions.enabled or (cfg.ai.enabled and not no_ai)):
        wav = work / "window.wav"
        if extract_wav(src, a_off, wlen, wav):
            words = caps.transcribe(wav, cfg.captions, work, ctx.get("lang", "en"), info=heard)
    if ctx.get("lang") == "auto":
        ctx["lang"] = heard.get("lang") or "en"
    ctx["audio_events"] = heard.get("events") or []
    aud = ctx["audience"] = audience.current(cfg)
    if heard.get("lang") == "hi" and float(heard.get("sure") or 0) >= audience.SURE:
        ctx["lang"] = "pa" if aud["audio"] == "pa" else "hi"          # a stream marked English by mistake
    speech = (lambda *a: ("", "")) if ctx.get("whole") else audience.speech      # an import: the user chose it, whatever the language
    bad, why_lang = speech(aud, heard)
    stop = bad == "wrong" and aud["unheard"] != "post"           # India: made, but held
    pack = niches.get(cfg, ctx.get("niche"))
    known = names.load(cfg, pack)
    words = names.fix_words(words, [*filter(None, [names.streamer(ctx, known)]), *names.in_stream_title(ctx, known)], known)
    ctx["words"], ctx["window_len"] = words, wlen
    ctx.update(aimod.history(store, ctx))
    if getattr(cfg.youtube, "new_choice", False):
        ctx["best_clips"] = growth.best(store, aud=aud["id"])
    maker = (ctx.get("vod") or {}).get("maker")         # a finished video: full screen would show a third of its picture
    # when the packaging is tried, half of the clips are made the new way (levels.py)
    trials = {} if ctx.get("whole") or ctx.get("story_task") else {k: t for k in ("title", "gameplay", *(() if maker else ("layout",))) if (t := levels.trial(store, cid, k, aud["id"]))}
    way = {**{k: t["to"] for k, t in trials.items() if t["arm"] == "new"}, **ctx.get("way", {})}          # the parts of one story look alike (story.py)
    ctx["title_form"] = levels.FORMS.get(way.get("title"), "")
    if cfg.ai.enabled and not no_ai and not stop and "senses_budget" not in ctx:
        cached = _FACECAM_CACHE.get(ctx.get("key", ""))
        box = cached[0] if cached and time.time() - cached[1] < 1200 else None
        brainmod.analyse_window(cfg, ctx, src, a_off, wlen, words, pack, facecam=box)
    pre = spike.get("pre_score")
    orig = None if stop else thumbs.original(ctx, cdir / "original.jpg")
    raw_ai, prompt, ai_error = None, None, ctx.get("ai_error")
    decision = None
    if cfg.ai.enabled and not no_ai and not stop:
        try:
            sheet = None
            if getattr(cfg.ai, "frames", True):
                sheet = cdir / "frames.jpg"
                try:
                    tf = time.time()
                    anchor = ctx.get("senses_peak")
                    if anchor is None:                       # no senses peak: the chat spike time minus 6 s
                        anchor = max(0.0, float(ctx.get("spike_rel", wlen / 2)) - 6.0)
                    fl = brainmod.make_judge_sheet(src, a_off, wlen, sheet, anchor)
                    ctx["frames"] = list(fl["overview"]) + list(fl["burst"])
                    ctx["frames_layout"] = fl
                    log.info("judge image: %d overview + %d burst frames around t=%s in %.1fs", len(fl["overview"]),
                             len(fl["burst"]), fl.get("anchor"), time.time() - tf)
                except Exception as fe:
                    log.warning("judge image failed: %s", fe)
                    ctx["frames"], ctx["frames_layout"] = [], None
                if not ctx["frames"]:
                    sheet = None
                ctx["original_shown"] = bool(sheet and orig and thumbs.add_original(sheet, orig))
            if chat:                    # speech to text may hear another name or game than the viewer typed
                try:
                    ctx["read_out"] = [(r["start"], r["text"]) for r in message.readings(chat, heard.get("raw") or words)]
                except Exception as e:  # noqa: BLE001
                    log.warning("no look for a Super Chat: %s", e)
            prompt = aimod.build_prompt(ctx, cfg)
            ta = time.time()
            try:
                raw_ai = aimod.run_claude(cfg, prompt, image=sheet)
                judged = aimod.validate(raw_ai, ctx, cfg)
            except ValueError as je:  # not valid JSON (e.g. an unescaped quote), or no score or title: ask once more
                log.info("AI reply was not valid JSON, retrying once (%s)", str(je)[:80])
                raw_ai = aimod.run_claude(cfg, prompt + "\n\nIMPORTANT: reply with valid JSON only; escape any double "
                                          "quotes inside strings as \\\" .", image=sheet)
                judged = aimod.validate(raw_ai, ctx, cfg)
            decision = aimod.check_title(cfg, ctx, judged)
            decision["source"] = "ai"
            notify.ai_ok(cfg)
            _slow.pop(str(cfg.data_dir), None)
            log.info("AI decision in %.0fs: post=%s score=%s range=%.1f-%.1f (%.0fs) title=%r", time.time() - ta,
                     decision["post"], decision["score"], decision["start"], decision["end"],
                     decision["end"] - decision["start"], decision["title"])
        except Exception as e:
            ai_error = f"{type(e).__name__}: {e}"
            if _stopping(e):
                # claude was killed by our own shutdown: don't queue a templated fallback clip
                raise ShutdownInterrupt(ai_error) from e
            log.warning("AI pass failed (%s); using heuristic fallback", ai_error)
            # an outage shows as RuntimeError or OSError (TimeoutError is one); everything else is about this answer
            maybe_down = isinstance(e, (RuntimeError, OSError)) and not re.search("declined this request|usage policy", str(e), re.I)
            if not maybe_down:
                _slow.pop(str(cfg.data_dir), None)
            slow = maybe_down and bool(ctx.get("ai_wait")) and _slow_for_all(cfg, cid)
            this_clip = not maybe_down or bool(ctx.get("ai_wait")) and not slow and _ai_works(cfg)
            if not (this_clip and ctx.get("ai_wait")):
                for _ in range(2 if slow else 1):       # the user is told at the second failure: here two others went before
                    notify.ai_failed(cfg, ai_error)
            if ctx.get("ai_wait"):
                raise NoAnswer(ai_error, this_clip, this_clip and maybe_down) from e
    if decision is None and ctx.get("story_task"):
        raise RuntimeError(f"no verdict of the AI on this story: {ai_error}")
    if decision is None:
        st, en = aimod.heuristic_range(ctx, cfg)
        title, desc, tags, hashtags = aimod.fallback_text(ctx, cfg)
        decision = {"post": True, "score": pre if pre is not None else 5.0, "start": st, "end": en,
                    "title": title, "description": desc, "tags": tags, "hashtags": hashtags,
                    "reason": "heuristic" + (f" (AI failed: {ai_error[:120]})" if ai_error else
                                             " (AI disabled)" if not cfg.ai.enabled else " (--no-ai)"),
                    "source": "heuristic"}
    decision.update(niche=ctx.get("niche"), **ctx.get("note") or {})
    read = None                         # the Super Chat this clip is about: it starts where that is read, with and without the card
    if chat and decision["post"] and not ctx.get("whole") and not ctx.get("story_task"):
        try:
            read = message.find(chat, heard.get("raw") or words, decision["start"], decision["end"], *niches.clip_limits(cfg, pack), decision.get("payoff"))
        except Exception as e:  # noqa: BLE001
            log.warning("no look for a Super Chat: %s", e)
        if read:
            log.info("a Super Chat is read: start moved from %.2f to %.2f", decision["start"], read["at"])
            decision["start"] = read["at"]
    said_in = heard.get("lang") or ctx.get("lang") or "en"
    if decision["post"] and not read and not ctx.get("whole") and not ctx.get("story_task") \
            and (at := past_filler(decision["start"], decision["end"], words, said_in, niches.clip_limits(cfg, pack)[0], decision.get("payoff"))) != decision["start"]:
        log.info("start moved from %.2f to %.2f: behind the filler words", decision["start"], at)
        decision["start"], decision["no_filler"] = at, True
    if spike.get("wall_ts"):            # when in the stream the clip starts (wall time): story.py compares clips by it
        decision["at"] = round(float(spike["wall_ts"]) - float(ctx.get("spike_rel") or 0) + decision["start"], 2)
    if heard.get("lang"):
        decision["heard"] = {k: heard.get(k) for k in ("lang", "sure")}
    if not bad:
        bad, why_lang = speech(aud, heard, decision["start"], decision["end"])
    why_caps = "" if not words or audience.captions_ok(_clip_words(words, decision["start"], decision["end"]), aud["text"]) else \
        audience.captions_why(words, aud["text"])
    decision["audience"] = audience.stamp(aud, why_lang, why_caps)
    if ctx.get("story_check") and decision["post"]:
        ctx["story_check"](decision)        # raises when the story is not wanted any more, or would wait for the user
    if bad == "wrong" and aud["unheard"] != "post":
        decision.update(post=False, reason=why_lang[0].upper() + why_lang[1:] + ".", source="language")
    about = [s["name"] for s in decision.get("subjects") or [] if s["sure"]]
    for s in decision.get("subjects") or []:
        if s["sure"] and s["name"] not in known:
            names.learn(cfg, pack, s["name"], s["kind"], "stream title")
    words = names.fix_words(words, about, known)
    if "senses" not in decision:            # heuristic fallback: no judge, but keep what the senses heard
        decision["senses"] = brainmod.senses_for_clip(ctx, decision["start"], decision["end"])
        decision["brain"], decision["brain_score"] = None, None
    def write_down():
        (cdir / "analysis.json").write_text(json.dumps(
            {"spike": spike, "ctx": {k: v for k, v in ctx.items() if k not in ("words", "spike", "story_check")},
             "window_len": wlen, "words": words, "heard": heard, "prompt": prompt, "ai_raw": raw_ai, "ai_error": ai_error,
             "decision": decision}, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    write_down()
    start, end = decision["start"], decision["end"]
    dur = end - start
    seo = ctx.get("seo") or {}
    extra = dict(platform=ctx["platform"], stream_key=ctx["key"], display_name=ctx["display_name"], game=ctx["game"],
                 yt_channel=ctx.get("yt_channel", "main"),
                 keyword=seo.get("keyword", ""), score=decision["score"], duration=round(dur, 2),
                 tags_json=json.dumps(decision["tags"]), ai_json=json.dumps(decision, ensure_ascii=False),
                 reason=decision["reason"], event=decision.get("event") or None, theme=decision.get("theme") or None,
                 niche=ctx.get("niche") or None, audience=aud["id"],
                 brain=json.dumps(decision["brain"]) if decision.get("brain") else None,
                 brain_score=decision.get("brain_score"),
                 senses=json.dumps(decision["senses"], ensure_ascii=False) if decision.get("senses") else None,
                 **ctx.get("extra_cols") or {})       # in the first write: an import must never look like a clip that may be posted
    if not decision["post"]:
        shutil.rmtree(work, ignore_errors=True)
        store.add_clip(cid, ctx["key"], "", "", decision["title"], decision["description"], spike, status="skipped",
                       created_wall=created_wall, error=decision["reason"][:300], **extra)
        log.info("clip %s SKIPPED (post=false): %s", cid, decision["reason"])
        notify.count("skipped", ctx["key"])
        decision["status"] = "skipped"
        return decision
    face = ctx.get("face") or (None if ctx.get("story_task") else find_face(cfg, ctx, Path(src), a_off + start, dur, work, no_ai or bool(ctx.get("whole"))))     # an import has no webcam box to ask for
    if face and not ctx.get("whole"):
        try:
            start, decision["on_face"] = on_a_face(cfg, Path(src), a_off, start, end, face, words, *niches.clip_limits(cfg, pack))
        except Exception as e:  # noqa: BLE001
            log.warning("no look at the first picture: %s", e)
        if start != decision["start"]:
            if "at" in decision:
                decision["at"] = round(decision["at"] + start - decision["start"], 2)
            log.info("start moved from %.2f to %.2f: the face is visible there", decision["start"], start)
            decision["start"], dur = start, end - start
            extra["duration"] = round(dur, 2)
    if not no_ai and second.wanted(decision, ctx, posting.MIN_SCORE):
        try:
            seen = second.look(cfg, Path(src), a_off, decision, words, work, _cover(height(ctx.get("top")), face))
            at = second.shorter(decision, seen, words, wlen, niches.clip_limits(cfg, pack)[0])
            log.info("second look: %s%s", seen or "no usable answer", "" if at is None else f"; end moved from {end:.2f} to {at:.2f}")
            if at is not None:
                seen["cut"] = round(end - at, 2)
                seen["misled"] = {**(seen.get("misled") or {}), **thumbs.unsaid(decision, [w for w in words if w[2] > start and w[1] < at])}
                aimod.recut(cfg, ctx, decision, at)          # while decision["end"] is the old one
                extra["tags_json"] = json.dumps(decision["tags"])
                decision["end"], end, dur = at, at, at - start
                extra["duration"] = round(dur, 2)
            decision["second"] = seen
            if maker and (bad := (seen.get("payoff") == "unsure") + (seen.get("clear") in ("partly", "no"))):
                decision["score"] = extra["score"] = round(max(0.0, decision["score"] - bad), 1)       # each doubt of the second judge is a point less
                decision["reason"] += f" Second look: {seen.get('note') or 'not clear to a new viewer'}"
                extra["reason"] = decision["reason"]
        except Exception as e:  # noqa: BLE001
            if _stopping(e):
                raise ShutdownInterrupt(str(e)) from e
            log.warning("no second look, the clip goes on: %s", e)
    decision["senses"] = brainmod.senses_for_clip(ctx, start, end)          # its seconds count from the start, which may have moved
    extra["senses"] = json.dumps(decision["senses"], ensure_ascii=False) if decision["senses"] else None
    write_down()                            # with the final start and end: trends.py learns from it
    if not face and ctx.get("whole"):
        face = [0.5, 0.4, 0.0, 0.0]         # people in portrait videos are a bit above the middle
    pieces, why = ([], "Full screen: next to gameplay the text or a face in this video would be cut off or too small.") if ctx.get("top") == 1 else \
        gameplay.take(cfg, store, dur, work, **({"only": way["gameplay"]} if "gameplay" in way else {}))
    compared = bool(pieces)                 # without gameplay there is nothing to compare
    test = ""                               # full screen against 40/60: decided and written down before the render
    if pieces and not maker and not ctx.get("whole") and not ctx.get("story_task"):
        try:
            test = growth.turn(cfg, store, cid, {**decision, "face": face}, ctx["key"])
        except Exception as e:  # noqa: BLE001
            log.warning("layout test skipped: %s", e)
        if test:
            trials.pop("layout", None)      # it is in the older test already
    if test == "full" or not test and pieces and "layout" in way:
        gameplay.give_back(store, pieces)
        pieces, why = [], FULL_SCREEN
    note = {}
    if read:
        read["at"] = start                  # on_a_face may have moved it a little
        note = message.plan(cfg, store, cid, ctx, Path(src), a_off + start, dur, read, face, height(ctx.get("top")) if pieces else H, pieces, work)
        decision["message"] = {"text": read["text"], "paid": read["paid"], "side": note["side"], **({"why": note["why"]} if note.get("why") else {})}
        log.info("Super Chat card: %s", note["side"] or f"none ({note['why']})")
    try:
        said = caps.sure_words(_clip_words(words, start, end), _clip_words(heard.get("unsure") or [], start, end))
        for again in (False, True):
            r = render(Path(src), a_off + start, dur, cdir / "clip.mp4", cdir / "thumb.jpg", work, cfg,
                       said, face=face, lang=said_in, pieces=[p["file"] for p in pieces],
                       crops=[p["at"] for p in pieces], starts=[p["from"] for p in pieces], top=ctx.get("top"), tag=ctx.get("tag"), again=again, note=note if note.get("png") else None)
            seen = check.clip(cdir / "clip.mp4", src, a_off + start, dur, face=face, top=r["top"], bands=[*check.bands(r["cap_y"], round(H * r["top"])),
                                                                                                                             *([(n["y"] / n["top_h"], (n["y"] + n["h"]) / n["top_h"])] if (n := r["card"]) else [])])
            if not seen["why"]:
                break
            log.warning("%s: %s; %s", cid, seen["why"], "held" if again else "made once more")
        if ctx.get("story_check"):
            ctx["story_check"](decision)
    except BaseException:
        gameplay.give_back(store, pieces)
        if note.get("side"):
            message.turned(store, cid, note["side"], None)
        raise
    decision["check"] = {**seen, "why": seen["why"] and f"{seen['why']}. Clipper made it twice and the fault is still there, so it is not posted"}
    try:
        check.strip(cdir / "clip.mp4", check.kept(cfg, cid))
    except Exception as e:  # noqa: BLE001  (only for looking back later: the clip is finished)
        log.warning("no pictures of the opening were kept: %s", e)
    if compared and (t := next((t for t in trials.values() if t["on"]), None)):
        decision["trial"] = {k: t[k] for k in ("id", "arm")}
    decision.update(face=face, webcam=bool(ctx.get("webcam")), layout=r["layout"], top=r["top"], cap_y=r["cap_y"], captions=r["captions"], words=len(said),
                    **gameplay.settle(store, pieces, r["note"], r["layout"], why))
    if note.get("side"):
        message.turned(store, cid, note["side"], bool(r["card"]))
    if test:
        growth.turned(store, cid, test, r["layout"])
        decision["layout_test"] = test
    decision["thumb"] = thumbs.make(cfg, src, *ctx.get("clear", (a_off + start, dur)), cdir / "thumb.jpg", decision, orig)
    extra["ai_json"] = json.dumps(decision, ensure_ascii=False)
    shutil.rmtree(work, ignore_errors=True)
    status, err = "pending", None
    least = max(cfg.ai.min_score, makers.MIN_SCORE) if maker else cfg.ai.min_score
    if decision["score"] < least and not ctx.get("whole"):
        status, err = "rejected", f"score {decision['score']} < min_score {least}: {decision['reason'][:200]}"
    store.add_clip(cid, ctx["key"], cdir / "clip.mp4", cdir / "thumb.jpg", decision["title"], decision["description"],
                   spike, status=status, created_wall=created_wall, error=err, **extra)
    log.info("CLIP %s %s score=%s %.0fs ready in %.0fs (%s, %d captions) -> %s", cid, status.upper(),
             decision["score"], dur, time.time() - t0, r["layout"], r["captions"], cdir / "clip.mp4")
    decision["status"] = status
    decision["path"] = str(cdir / "clip.mp4")
    who = ctx.get("display_name") or ctx["key"]
    decision["star"] = bool(ctx.get("star"))
    decision["yt_channel"] = ctx.get("yt_channel", "main")
    store.set_ai_json(cid, json.dumps(decision, ensure_ascii=False))
    if status == "rejected":
        notify.count("rejected", ctx["key"])
    elif decision.get("source") != "ai":
        notify.count("review", ctx["key"])
        notify.send(cfg, "review", "Clip held for review", f"{who}: {decision['title'][:90]}",
                    subtitle="No AI title (Claude unavailable); not auto-posted")
    elif not decision["check"]["why"] and not (decision.get("second") or {}).get("why"):          # one that is held is no good news
        notify.count("ready", ctx["key"])
        if decision.get("banger"):
            notify.count("bangers", ctx["key"])
            notify.send(cfg, "banger", f"🔥 BANGER: {who} (score {decision['score']:g})", decision["title"][:120],
                        subtitle="Open Elemente Clipper to see it")
        elif float(decision["score"]) >= float(getattr(cfg.notify, "min_score", 6)) or \
                (decision.get("star") and float(decision["score"]) >= 6):
            notify.send(cfg, "clip", f"Clip ready: {who} (score {decision['score']:g})", decision["title"][:120],
                        subtitle=f"{dur:.0f}s · {ctx['platform']}")
    return decision


class Cutter(threading.Thread):
    MAX_RETRIES = 1        # a failed cut is tried once more, then stored as failed; not one that needed too much memory
    RETRY_DELAY = 30
    AI_AGAIN = 600.0       # a moment without an answer of the AI waits in data/waiting and is tried again this often
    AI_MOST = 20 * 3600.0  # older clips would hardly go out any more
    AI_BYTES = 5e9
    def __init__(self, cfg, store, recorders: dict, stop: threading.Event, detectors: dict | None = None):
        super().__init__(daemon=True, name="cutter")
        self.cfg, self.store, self.recorders, self.stop_evt = cfg, store, recorders, stop
        self.detectors = detectors if detectors is not None else {}
        self.q: queue.Queue = queue.Queue()
        self.busy = 0
        self._busy_lock = threading.Lock()
        self.log = logging.getLogger("clipper.cutter")

    def submit(self, spike: dict):
        rec = self.recorders.get(spike["channel"])
        sess = rec.session_for(spike["wall_ts"]) if rec else None
        if not sess:
            logging.getLogger(f"clipper.{spike['channel']}").info("spike ignored: stream not being recorded")
            return
        spike["viewers"] = audience.mark(self.cfg)
        # carry the recorder and detector with the job: the stream may be removed (hot reload) before the cut runs
        self.q.put((spike, sess, rec, self.detectors.get(spike["channel"]), 0))
        notify.count("moments", spike["channel"])

    @staticmethod
    def clip_id(spike) -> str:
        return f"{spike['channel']}-{datetime.fromtimestamp(spike['wall_ts']).strftime('%Y%m%d-%H%M%S')}"

    def _requeue_later(self, job, delay: float):
        t = threading.Timer(delay, lambda: None if self.stop_evt.is_set() else self.q.put(job))
        t.daemon = True
        t.start()

    def _record_failure(self, spike, err: str, cid: str = ""):
        """Make a cut that failed for good visible on the review page (Failed tab) instead of only in the log."""
        cid = cid or self.clip_id(spike)
        try:
            if self.store.get(cid):          # it got as far as being stored: keep that record
                return
            shutil.rmtree(self.cfg.clips_dir / cid, ignore_errors=True)       # first: on a full disk this makes the room for the record
            if _disk_full(RuntimeError(err)):        # in front, the text of ffmpeg is long
                err = f"No space left on device. {err}"
            self.store.add_clip(cid, spike["channel"], "", "", f"Cut failed: {spike['channel']}", "", spike,
                                status="failed", created_wall=spike.get("wall_ts"), error=err[:500],
                                stream_key=spike["channel"])
        except Exception:  # noqa: BLE001
            logging.getLogger(f"clipper.{spike['channel']}").exception("could not record failed clip %s", cid)

    def mark_interrupted(self):
        """Clip folders left with a concat.ts/concat.txt and no store record were being cut when the process died
        (e.g. killed for memory). With moment.json they are made again (again() counts the crashes), else they are recorded as failed so
        they show up instead of vanishing."""
        try:
            for f in (self.cfg.data_dir / "waiting").glob("*.ts"):          # a kill in the middle of _park
                if not f.with_suffix(".json").exists():
                    f.unlink(missing_ok=True)
            for d in self.cfg.clips_dir.iterdir():
                if not d.is_dir() or not ((d / "concat.ts").exists() or (d / "concat.txt").exists()):
                    continue
                if self.store.get(d.name):              # stored just before the kill: only its working files are left
                    for f in ("concat.ts", "concat.txt", "moment.json"):
                        (d / f).unlink(missing_ok=True)
                    continue
                if (d / "moment.json").exists() and (d / "concat.ts").exists():
                    self._park(d.name, (d / "moment.json").read_text(encoding="utf-8"), d / "concat.ts")
                    shutil.rmtree(d, ignore_errors=True)
                    self.log.warning("clip %s was interrupted by a restart: it is made again", d.name)
                    continue
                chan = d.name.rsplit("-", 2)[0]
                self.store.add_clip(d.name, chan, "", "", f"Cut failed: {chan}", "", {"channel": chan},
                                    status="failed", created_wall=d.stat().st_mtime, stream_key=chan,
                                    error="interrupted: the clipper process stopped (or was killed) during this cut")
                shutil.rmtree(d, ignore_errors=True)
                self.log.warning("clip %s was interrupted by a restart: marked failed", d.name)
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001
            self.log.exception("interrupted-clip sweep failed")

    def _park(self, cid: str, text: str, video: Path):
        d = self.cfg.data_dir / "waiting"
        d.mkdir(exist_ok=True)
        video.replace(d / f"{cid}.ts")          # first: again() looks for the .json and must find both
        C.write_text_atomic(d / f"{cid}.json", text)
        size = 0
        for f in sorted(d.glob("*.ts"), key=lambda f: f.stat().st_mtime, reverse=True):
            size += f.stat().st_size
            if size > self.AI_BYTES:
                f.unlink(missing_ok=True)

    def again(self, now: float | None = None):
        """Make the clips that waited for the AI. The first one that gets no answer again ends the round: it is asked next time."""
        now = now or time.time()
        for f in sorted((self.cfg.data_dir / "waiting").glob("*.json"), key=lambda f: f.stat().st_mtime):
            cid, video, why = f.stem, f.with_suffix(".ts"), ""
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
                spike = j["ctx"]["spike"]
                j["crashes"] = j.get("crashes", 0) + crash.was(self.cfg, j.get("busy"))
                C.write_json_atomic(f, {**j, "busy": os.getpid()})
                if j["crashes"] >= crash.TIMES:
                    why = "this moment stopped Clipper three times"
                elif not video.exists() or now - j["wall"] > self.AI_MOST:
                    why = "the AI did not answer in time"
                else:
                    analyse_and_render(audience.marked(self.cfg, spike.get("viewers")), self.store, cid, j["ctx"], video, j["a_off"], j["wlen"], created_wall=j["wall"])
                    from . import story
                    story.keep(self.cfg, cid, video, j["key"], j["session"], j["a_off"])
            except ShutdownInterrupt:
                return
            except NoAnswer as e:
                j = {**json.loads(f.read_text(encoding="utf-8")), "busy": None}       # not the one that was given to the cutter: it adds to ctx
                if not e.this_clip:
                    C.write_json_atomic(f, j)       # and so another one is asked first next time
                    return
                j["tries"] += 1
                if j["tries"] < 3:
                    C.write_json_atomic(f, j)
                    continue
                why = f"the AI gave no usable answer 3 times: {e}"
            except Exception as e:  # noqa: BLE001  (this one is lost, the next one is not)
                if self.stop_evt.is_set():          # ffmpeg was ended by the stop: made at the next start
                    return
                if _disk_full(e):                   # says nothing about this moment, and the next one would fail as well
                    self.log.warning("the disk is full: the moments that wait for the AI are kept")
                    return
                self.log.exception("%s could not be made after the wait", cid)
                spike, why = {"channel": cid.rsplit("-", 2)[0]}, f"{type(e).__name__}: {e}"
            if why:
                self._record_failure(spike, why, cid)
            video.unlink(missing_ok=True)
            f.unlink(missing_ok=True)

    def _again(self):
        wait = 60.0
        while not self.stop_evt.wait(wait):
            wait = self.AI_AGAIN
            try:
                self.again()
            except Exception:  # noqa: BLE001
                self.log.exception("the moments that wait for the AI could not be read")

    def run(self):
        self.mark_interrupted()
        threading.Thread(target=self._again, daemon=True, name="cutter-again").start()
        # Each job blocks while it waits for context_after seconds of stream to be recorded,
        # so one worker would serialise every stream behind that wait. Run a small pool.
        n = max(1, int(getattr(self.cfg.clip, "workers", 3)))
        extra = [threading.Thread(target=self._work, daemon=True, name=f"cutter-{i}") for i in range(1, n)]
        for t in extra:
            t.start()
        self._work()
        for t in extra:         # they end with the program: a moment that waits for its end needs a second to be written down
            t.join()

    def _work(self):
        while not self.stop_evt.is_set() or not self.q.empty():        # at a stop the ones that wait are written down (process), else they are gone
            try:
                job = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            spike, sess, rec, det, attempt = job
            clog = logging.getLogger(f"clipper.{spike['channel']}")
            with self._busy_lock:
                self.busy += 1
            try:
                self.process(spike, sess, rec, det)
            except ShutdownInterrupt:
                clog.info("moment dropped: AI pass interrupted by shutdown")
            except Exception as e:
                if attempt < self.MAX_RETRIES and not self.stop_evt.is_set() and not isinstance(e, pu.TooMuchMemory):
                    clog.warning("cut failed (attempt %d), retrying in %ds: %s", attempt + 1, self.RETRY_DELAY, e)
                    self._requeue_later((spike, sess, rec, det, attempt + 1), self.RETRY_DELAY)
                else:
                    clog.exception("cut failed after %d attempts: marked failed", attempt + 1)
                    self._record_failure(spike, f"{type(e).__name__}: {e}")
            finally:
                with self._busy_lock:
                    self.busy -= 1

    def _wait_segments(self, sess, b, timeout=150):
        end = time.time() + timeout
        while time.time() < end and not self.stop_evt.is_set():
            segs = sess.segments()
            if segs and segs[-1][2] >= b:
                return segs
            if sess.ended.is_set():
                return sess.segments()
            time.sleep(1)
        return sess.segments()

    def process(self, spike, sess, rec=None, det=None):
        cfg = audience.marked(self.cfg, spike.get("viewers"))
        c = cfg.clip
        key = spike["channel"]
        log = logging.getLogger(f"clipper.{key}")
        rec = rec or self.recorders[key]
        det = det or self.detectors.get(key)
        # wait for a segment that finished after the spike, so the mapping is anchored on fresh data
        deadline = time.time() + 45
        while not sess.has_anchor_after(spike["wall_ts"]) and time.time() < deadline \
                and not sess.ended.is_set() and not self.stop_evt.is_set():
            time.sleep(1)
        rel = sess.rec_pos(spike["wall_ts"])
        drift = (spike["wall_ts"] - sess.start_wall) - rel
        if abs(drift) > 5:
            log.info("recording is %.0fs behind wall clock (skipped ads); compensated", drift)
        a, b = max(0.0, rel - c.context_before), rel + c.context_after
        segs = self._wait_segments(sess, b, timeout=c.context_after + 120)
        segs = [s for s in segs if s[2] > a and s[1] < b and s[0].exists()]
        if not segs:
            log.warning("no segments cover [%.1f, %.1f], clip dropped", a, b)
            return
        b = min(b, segs[-1][2])
        wlen = b - a
        if wlen < c.min_seconds:
            log.warning("analysis window only %.0fs (< min_seconds), clip dropped", wlen)
            return
        cid = self.clip_id(spike)
        cdir = self.cfg.clips_dir / cid
        cdir.mkdir(parents=True, exist_ok=True)
        lst = cdir / "concat.txt"
        lst.write_text("".join("file '" + Path(p).as_posix().replace("'", r"'\''") + "'\n" for p, _, _ in segs), encoding="utf-8")
        cat = cdir / "concat.ts"
        r = subprocess.run(pu.ffmpeg_cmd([FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                            "-i", str(lst), "-c", "copy", str(cat)]), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       **pu.popen_kwargs())
        if r.returncode != 0:
            raise RuntimeError(f"concat failed: {r.stderr[-400:]}")
        try:
            spike_rel = rel - a
            az = sess.audio.z_max(rel - 12, rel + 3) if getattr(sess, "audio", None) else None
            if az is not None and spike.get("audio_z") is None:
                spike["audio_z"] = round(az, 2)
            spike["pre_score"] = spk.pre_score(spike, spike.get("audio_z"), self.cfg.detect.audio_boost)
            info = rec.info
            meta = sess.meta
            ctx = make_ctx(cfg, key, rec.src.platform,
                           (info.display_name if info else "") or meta.get("display_name") or rec.src.handle,
                           (info.game if info else "") or meta.get("game", ""),
                           (info.title if info else "") or meta.get("stream_title", ""),
                           rec.src.url, spike, rec.src.handle, source_niche=getattr(rec.src, "niche", ""))
            ctx["spike_rel"] = spike_rel
            ctx["lang"] = getattr(rec.src, "lang", "en")
            ctx["star"] = bool(getattr(rec.src, "star", False))
            ctx["video_id"] = (info.extra or {}).get("video_id", "") if info else ""
            ctx["yt_channel"] = getattr(rec.src, "yt_channel", "main")
            ctx["timeline"] = build_timeline(a, b, sess, det, spike_rel)
            ctx["chat"] = message.live(sess, a, b)
            job = {"ctx": {**ctx, "ai_wait": True}, "a_off": a - segs[0][1], "wlen": wlen, "wall": spike["wall_ts"], "key": key, "session": sess.dir.name, "tries": 0}
            text = json.dumps(job, default=str, ensure_ascii=False)          # before the cutter adds to ctx
            busy = json.dumps({**json.loads(text), "busy": os.getpid()}, ensure_ascii=False)
            C.write_text_atomic(cdir / "moment.json", busy)       # for mark_interrupted
            if self.stop_evt.is_set():          # it waited for a free worker: made after the next start
                self._park(cid, text, cat)
                return
            ctx["ai_wait"] = True
            try:
                analyse_and_render(cfg, self.store, cid, ctx, cat, a - segs[0][1], wlen,
                                   created_wall=spike["wall_ts"])
            except Exception as e:
                if not isinstance(e, (NoAnswer, ShutdownInterrupt)) and not self.stop_evt.is_set():
                    raise
                if self.store.get(cid):         # it was stored before the stop
                    return
                shutil.rmtree(cdir / "work", ignore_errors=True)            # before again() can see it and work in the same folder
                self._park(cid, text if isinstance(e, NoAnswer) else busy, cat)
                log.warning("%s is made later: %s", cid, str(e)[:150])
                return
            from . import story         # it needs this module
            story.keep(self.cfg, cid, cat, key, sess.dir.name, a - segs[0][1])
        finally:
            for f in (cat, lst, cdir / "moment.json"):
                f.unlink(missing_ok=True)
