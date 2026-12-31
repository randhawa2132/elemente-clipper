"""Burned-in text watermark applied AT POST TIME, per account. The master clip.mp4 is never touched: path_for() renders
a cached copy under <clip dir>/wm/ on the server and the poster uploads that instead.

Settings: [watermark] in config.toml (enabled, text, style, opacity, size) with a per-account override
(account["watermark"] = {"enabled": bool, "text": str}).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path

from PIL import Image, ImageDraw

from . import captions as caps
from . import cutter
from . import platform_utils as pu

log = logging.getLogger("clipper.watermark")

FONT_PX = {"small": 34, "medium": 42, "large": 52}   # for a 1080 wide frame

# Where things sit in the 1080x1920 frame (clipper/cutter.py build_filter): captions are centred at y 768 (stream clips,
# 40/60 split), 960 (50/50 split) or 1344 (full height, no gameplay) and reach about 70 px up and down for two lines.
#   drift  centre 0.58*H, swinging +-0.05*H (1018..1210 for the middle of the text, text is ~50 px tall), x +-0.20*W
#   center fixed at 0.58*H
#   low    fixed at 0.64*H = 1229: the lowest spot that still clears captions at 1344 and stays in the
#          YouTube/Instagram safe area (the bottom 20% holds the platform UI and caption bars)
# On a 50/50 clip the captions reach y 1030, so drift and center move down to 0.66*H there.
CENTRE, CENTRE_50 = 0.58, 0.66
_OVERLAY = {
    "drift": ("(W-w)/2+W*0.20*sin(2*PI*t/17)", "H*{c}-h/2+H*0.05*sin(2*PI*t/11+1)"),
    "center": ("(W-w)/2", "H*{c}-h/2"),
    "low": ("(W-w)/2", "H*0.64-h/2"),
}


def text_for(cfg, acct: dict | None) -> str | None:
    """The watermark text for this account, or None when watermarking is off for it."""
    if not getattr(cfg.watermark, "enabled", False):
        return None
    return preview_text(cfg, acct)


def preview_text(cfg, acct: dict | None) -> str | None:
    """What this account would show (ignores the global on/off). Order: the account's own text, the text set for
    its platform, its handle, the default text, its name. Explicit choices beat the automatic handle; the handle
    beats the shared default so one page's name never lands on another platform's page."""
    ov = (acct or {}).get("watermark") if acct else None
    ov = ov if isinstance(ov, dict) else {}
    if ov.get("enabled", True) is False:
        return None
    a = acct or {}
    handle = str(a.get("handle") or "").strip()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    plat = str(a.get("platform") or "")
    per_plat = getattr(cfg.watermark, f"{plat}_text", "") if plat in ("youtube", "instagram") else ""
    for t in (ov.get("text"), per_plat, handle, getattr(cfg.watermark, "text", ""), a.get("name")):
        t = " ".join(str(t or "").split())
        if t:
            return t[:40]
    return None


def render_png(text: str, out: Path, size_key: str = "medium", opacity: float = 0.25):
    """White text with a thin dark outline on a transparent canvas. Returns (path, w, h)."""
    px = FONT_PX.get(size_key, FONT_PX["medium"])
    op = min(max(float(opacity), 0.0), 1.0)
    font = caps.load_font(caps.BOLD_FONT, px)
    # the Hindi font has no Latin letters and the other way round, so each stretch of text gets its own (Indian scripts: 0900 to 0DFF)
    parts = [(s, caps.script_font(s, font)) for s in re.findall(r"[\u0900-\u0DFF\s]+|[^\u0900-\u0DFF]+", text)]
    boxes, x = [], 0.0
    for s, fnt in parts:
        boxes.append((x, fnt.getbbox(s, stroke_width=2, anchor="ls")))
        x += fnt.getlength(s)
    pad = 8
    top = pad - min(b[1] for _, b in boxes)
    w, h = int(x) + 2 * pad + 4, int(top + max(b[3] for _, b in boxes)) + pad
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for (s, fnt), (x, _) in zip(parts, boxes):
        d.text((pad + 2 + x, top), s, font=fnt, fill=(255, 255, 255, round(op * 255)), stroke_width=2,
               stroke_fill=(0, 0, 0, round(op * 0.55 * 255)), anchor="ls")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out, w, h


def overlay_xy(style: str, centre: float = CENTRE) -> tuple[str, str]:
    x, y = _OVERLAY.get(style, _OVERLAY["drift"])
    return x, y.format(c=centre)


def _centre(clip: dict) -> float:
    try:
        cap_y = json.loads(clip.get("ai_json") or "{}").get("cap_y")
    except (ValueError, AttributeError):
        cap_y = None
    return CENTRE_50 if cap_y == cutter.H // 2 else CENTRE


def _changed(tmp: Path, has: dict) -> str:
    """The copy must be as long as the clip, picture and sound each for itself: they can differ a little in a good clip."""
    got = cutter._lengths(tmp)
    return next((f"the {'picture' if k == 'video' else 'sound'} is {got.get(k, 0.0):.1f} s long, not {has[k]:.1f}" for k in ("video", "audio")
                 if k in has and abs(got.get(k, 0.0) - has[k]) > 0.5), "")


def apply(cfg, src: Path, text: str, out: Path, centre: float = CENTRE) -> Path:
    """Make the watermarked copy `out` unless it exists. `out` only appears once complete (renamed at the end), and one
    process at a time works on it, so two posts of one clip never delete each other's files."""
    src, out = Path(src), Path(out)
    tmp, png = out.with_name(out.stem + ".part.mp4"), out.with_name(out.stem + ".png")
    x, y = overlay_xy(str(cfg.watermark.style), centre)
    flt = f"[0:v][1:v]overlay=x='{x}':y='{y}':shortest=1:format=auto,setsar=1,format=yuv420p[v]"      # setsar: see cutter.build_filter

    def build(use_hw: bool) -> list:
        cmd = [cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(src), "-loop", "1", "-i", str(png), "-filter_complex", flt, "-map", "[v]", "-map", "0:a:0?",
               "-c:a", "copy"]
        cmd += pu.video_encoder_args(cfg, use_hw)
        return cmd + ["-movflags", "+faststart", str(tmp)]

    with cutter.render_lock(cfg):
        if out.exists():
            return out
        try:
            has = cutter._lengths(src)
            render_png(text, png, str(cfg.watermark.size), float(cfg.watermark.opacity))
            r = pu.run_encode(cfg, build, "watermark render",   # hardware encoder first, libx264 retry
                              check=lambda: _changed(tmp, has))
            if r.returncode != 0:
                raise RuntimeError(f"ffmpeg watermark failed: {r.stderr[-800:]}")
            pu.replace_file(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
            png.unlink(missing_ok=True)
    return out


def path_for(cfg, clip: dict, acct: dict | None) -> Path:
    """The file to upload for this clip on this account: the clean master, or a cached watermarked copy."""
    src = Path(clip["path"])
    text = text_for(cfg, acct)
    if text is None:
        return src
    st = src.stat()
    w = cfg.watermark
    centre = _centre(clip)
    key = f"{text}|{w.style}|{centre}|{w.opacity}|{w.size}|{st.st_size}|{st.st_mtime_ns}"
    out = cfg.clips_dir / clip["id"] / "wm" / f"{hashlib.sha1(key.encode()).hexdigest()[:16]}.mp4"
    if not out.exists():
        return apply(cfg, src, text, out, centre)
    os.utime(out)            # in use again: the janitor removes old copies
    return out
