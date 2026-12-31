"""Whisper transcription -> word chunks -> transparent caption PNGs (Pillow)."""
from __future__ import annotations

import contextlib
import math
import hashlib
import json
import logging
import re
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import fonts
from .clean import mask
from .config import data_dir, find_bin, write_json_atomic
from .languages import READY, font_for
from .platform_utils import low_priority_cmd, popen_kwargs

log = logging.getLogger("clipper.captions")
YELLOW = (255, 225, 77, 255)
WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)
MAX_W = 960
BOLD_FONT = "bold"      # font role, resolved by clipper/fonts.py


def stroke_width(size: float) -> int:
    return max(4, round(size / 10))


def load_font(path: str, size: int):
    """A Pillow font for a config value: "" = the bundled heavy caption font, a role name ("black", "bold")
    or a path. See clipper/fonts.py for the lookup order (works on macOS, Windows and Linux)."""
    return fonts.load_font(path, size, role="black")


def transcribe(wav: Path, cfg, work: Path, lang: str = "en", timeout: float = 300, info: dict | None = None, raw: bool = False) -> list[tuple[str, float, float]]:
    """Return [(word, start_s, end_s)]; Hindi (Devanagari) words come back as captions.hindi says:
    Hinglish in Latin letters (default), Hindi script or English (LOCAL PATCH).
    info, when given, receives what is not a caption: "events" [(text, start_s, end_s)] like "(laughter)", and the language
    ElevenLabs heard: "lang", "sure" (0 to 1), "raw" (the words before they became captions), and "unsure" (those it was not sure about)."""
    info = info if info is not None else {}
    words = info["raw"] = _transcribe(wav, cfg, work, lang, timeout, info)
    return words if raw else captions_of(words, cfg)


def sure_words(words, unsure) -> list:
    """The words without those the speech service was not sure about: a wrong word on the screen is worse than none."""
    return [w for w in words if not any(s <= (w[1] + w[2]) / 2 <= e for _t, s, e in unsure)]


def captions_of(words, cfg) -> list[tuple[str, float, float]]:
    """Spoken words in the form captions.hindi asks for."""
    from . import hinglish
    if any(hinglish.SPOKEN.search(w[0]) for w in words):
        words = hinglish.caption_words(words, str(getattr(cfg, "hindi", "hinglish")), _full_cfg())
    return words


_CFG_CACHE: dict = {}


def _full_cfg():
    """The whole config (the AI step needs [ai]); cached for 10 minutes. None if it cannot be read."""
    if time.time() - _CFG_CACHE.get("t", 0) > 600:
        try:
            from . import config as C
            _CFG_CACHE.update(cfg=C.load(), t=time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("hinglish: config not readable (%s); built-in rules only", e)
            _CFG_CACHE.update(cfg=None, t=time.time())
    return _CFG_CACHE.get("cfg")


# ---------------------------------------------------------------- one notice while transcripts fail (data/stt_state.json)
def stt_state() -> dict | None:
    """{"since", "reason"} while the last transcript failed, else None. The page shows it."""
    try:
        d = json.loads((data_dir() / "stt_state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("reason") else None
    except (OSError, ValueError):
        return None


def _stt_failed(reason: str) -> None:
    old = stt_state()
    if old and old["reason"] == reason:
        return
    with contextlib.suppress(OSError):
        write_json_atomic(data_dir() / "stt_state.json", {"since": (old or {}).get("since") or time.time(), "reason": reason})
    if not old:
        from . import notify
        notify.send(_full_cfg(), "transcripts", "No captions on new clips", reason, dedupe_s=6 * 3600)


def _stt_ok() -> None:
    with contextlib.suppress(OSError):
        (data_dir() / "stt_state.json").unlink(missing_ok=True)


def minutes(cfg=None) -> dict:
    """Minutes of sound sent to ElevenLabs this month: {used, limit, near}. near = 80% of the number the user gave is used."""
    try:
        d = json.loads((data_dir() / "stt_minutes.json").read_text(encoding="utf-8"))
        used = float(d["seconds"]) / 60 if d.get("month") == time.strftime("%Y-%m") else 0.0
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        used = 0.0
    limit = int(getattr(cfg, "minutes_a_month", 0) or 0)
    return {"used": round(used), "limit": limit, "near": bool(limit and used >= 0.8 * limit)}


def _count_minutes(wav: Path, cfg) -> None:
    import wave

    from .platform_utils import file_lock
    try:
        with wave.open(str(wav)) as w:
            seconds = w.getnframes() / w.getframerate()
        with file_lock(data_dir() / "stt_minutes.lock"):
            before = minutes(cfg)
            f, month = data_dir() / "stt_minutes.json", time.strftime("%Y-%m")
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                had = float(d["seconds"]) if d["month"] == month else 0.0
            except (OSError, ValueError, TypeError, KeyError):
                had = 0.0
            write_json_atomic(f, {"month": month, "seconds": had + seconds})
        after = minutes(cfg)
        if after["near"] and not before["near"]:
            from . import notify
            notify.send(_full_cfg(), "transcripts", "Caption minutes are running out", f"{after['used']} of {after['limit']} minutes of ElevenLabs are used this month. Without them new clips have no captions.")
    except (OSError, wave.Error, EOFError, ZeroDivisionError) as e:
        log.warning("the minutes were not counted: %s", e)


def _transcribe(wav: Path, cfg, work: Path, lang: str, timeout: float, info: dict) -> list[tuple[str, float, float]]:
    """Return [(word, start_s, end_s)]. Empty list on any failure.
    lang != "en" uses the multilingual model; captions.hindi (Hindi) / captions.translate (others)
    decide whether whisper translates to English."""
    binary = find_bin(cfg.whisper_bin)
    lang = (lang or "en").lower()
    model = cfg.model if lang == "en" else getattr(cfg, "model_multilingual", "")
    if not binary or not model or not Path(model).exists():
        # LOCAL PATCH: no local whisper -> ElevenLabs Scribe, if a key is stored (secret "elevenlabs:api_key"
        # or ELEVENLABS_API_KEY). Non-English streams get captions in their own script (Hindi -> Devanagari).
        key = _elevenlabs_key()
        if key:
            return _transcribe_elevenlabs(wav, cfg, key, timeout, info)
        log.warning("whisper unavailable for lang=%s (bin=%s model=%s)", lang, binary, model)
        _stt_failed("No ElevenLabs key is saved.")
        return []
    prefix = work / "whisper"
    cmd = [binary, "-m", model, "-t", "3", "-f", str(wav), "-oj", "-ml", "1", "-sow", "-np",
           "-of", str(prefix)]
    if lang != "en":
        english = getattr(cfg, "hindi", "hinglish") == "english" if lang == "hi" else lang not in READY and getattr(cfg, "translate", True)      # viewers who hear Spanish read Spanish
        cmd += ["-l", lang] + (["-tr"] if english else [])
    try:
        r = subprocess.run(low_priority_cmd(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **popen_kwargs())
        if r.returncode != 0:
            log.warning("whisper-cli failed (%s): %s", r.returncode, r.stderr[-300:])
            _stt_failed("The speech program on this computer stopped with an error.")
            return []
        data = json.loads(Path(f"{prefix}.json").read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("whisper step failed: %s", e)
        _stt_failed("The speech program on this computer stopped with an error.")
        return []
    _stt_ok()
    words = []
    for seg in data.get("transcription", []):
        text = seg.get("text", "").strip()
        if not text or re.fullmatch(r"[\[\(<\*♪].*[\]\)>\*♪]?", text) or not re.search(r"\w", text):
            continue
        off = seg["offsets"]
        words.append((text, off["from"] / 1000.0, off["to"] / 1000.0))
    return words


ELEVENLABS_SECRET = "elevenlabs:api_key"


def _elevenlabs_key() -> str | None:
    import os
    from . import secrets
    try:
        return (secrets.get(ELEVENLABS_SECRET) or os.environ.get("ELEVENLABS_API_KEY") or "").strip() or None
    except Exception:  # noqa: BLE001
        return os.environ.get("ELEVENLABS_API_KEY") or None


STT_CACHE_DAYS = 7
UNSURE = 0.5            # under this probability a word is more likely wrong than right
_LANG3 = {"eng": "en", "hin": "hi", "urd": "ur", "pan": "pa", "tel": "te", "tam": "ta", "ben": "bn", "mar": "mr", "guj": "gu",
          "kan": "kn", "mal": "ml", "fra": "fr", "fre": "fr", "spa": "es", "por": "pt", "deu": "de", "ger": "de", "ita": "it", "ind": "id", "ara": "ar", "jpn": "ja",
          "kor": "ko", "zho": "zh", "cmn": "zh", "rus": "ru", "nep": "ne", "tur": "tr", "vie": "vi", "tha": "th", "pol": "pl", "nld": "nl", "dut": "nl", "msa": "ms", "may": "ms", "tgl": "tl"}      # the service answers with either form


def drop_old_transcripts() -> None:
    """Saved answers are kept STT_CACHE_DAYS (the janitor calls this too, so also when ElevenLabs is not used any more)."""
    for f in (data_dir() / "stt_cache").glob("*.json"):
        with contextlib.suppress(OSError):
            if time.time() - f.stat().st_mtime > STT_CACHE_DAYS * 86400:
                f.unlink()


def _time(v) -> float | None:
    """A number of the answer, None when it is none."""
    try:
        return float(v) if v is not None and math.isfinite(float(v)) else None
    except (TypeError, ValueError):
        return None


def _stt_reason(code: int, body: str) -> str | None:
    """Why ElevenLabs said no, in plain words. None = this one file was refused, which says nothing about the next."""
    if code == 404 or re.search(r"model_not_found|invalid_?model|invalid model", body, re.I):
        return "ElevenLabs does not know the transcript model that is set."
    if code == 402 or re.search(r"quota_exceeded|insufficient_credits", body):
        return "The ElevenLabs credits are used up."
    if code in (401, 403):
        return "ElevenLabs refused the key."
    if code == 429:
        return "ElevenLabs is getting too many requests."
    return "ElevenLabs is not working right now." if code >= 500 else None


def _transcribe_elevenlabs(wav: Path, cfg, key: str, timeout: float, info: dict) -> list[tuple[str, float, float]]:
    """ElevenLabs speech-to-text with word timestamps. The language is never named: we want to know what it hears. [] on any failure (never raises). A good answer is kept for
    STT_CACHE_DAYS in data/stt_cache, so the same audio is never paid for twice."""
    import urllib.error
    import urllib.request
    import uuid
    model = str(getattr(cfg, "elevenlabs_model", "") or "scribe_v2")
    fields = {"model_id": model, "timestamps_granularity": "word", "tag_audio_events": "true"}
    audio, h = Path(wav).read_bytes(), hashlib.sha256(json.dumps(fields, sort_keys=True).encode())
    h.update(audio)
    kept = data_dir() / "stt_cache" / (h.hexdigest() + ".json")
    drop_old_transcripts()
    try:
        d = json.loads(kept.read_text(encoding="utf-8"))
        words, events, unsure = ([(str(t), float(s), float(e)) for t, s, e in (d.get(k) or [] if k == "unsure" else d[k])] for k in ("words", "events", "unsure"))
        info.update(events=events, unsure=unsure, lang=str(d["lang"] or ""), sure=float(d["sure"] or 0))
        log.info("this audio was transcribed before: %d words from the saved answer", len(words))
        return words
    except (OSError, ValueError, KeyError, TypeError):
        pass                                # none, or damaged: ask again
    b = uuid.uuid4().hex
    head = "".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
    head += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{wav.name}"\r\nContent-Type: audio/wav\r\n\r\n'
    body = [head.encode(), audio, f"\r\n--{b}--\r\n".encode()]         # sent piece by piece: hours of audio are never copied
    req = urllib.request.Request("https://api.elevenlabs.io/v1/speech-to-text", data=body, method="POST",
                                 headers={"xi-api-key": key, "Content-Type": f"multipart/form-data; boundary={b}",
                                          "Content-Length": str(sum(map(len, body)))})
    try:
        with urllib.request.urlopen(req, timeout=max(60.0, timeout)) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        said = ""
        with contextlib.suppress(Exception):            # the reason can get lost on the way as well
            said = e.read()[:300].decode("utf-8", "replace")
        log.warning("elevenlabs transcription failed: HTTP %s %s", e.code, said)
        if why := _stt_reason(e.code, said):
            _stt_failed(why)
        return []
    except Exception as e:  # noqa: BLE001
        log.warning("elevenlabs transcription failed: %s", e)
        _stt_failed("ElevenLabs could not be reached.")
        return []
    rows = data.get("words") if isinstance(data, dict) else None
    good = [w for w in rows if isinstance(w, dict) and isinstance(w.get("text"), str) and _time(w.get("start")) is not None] if isinstance(rows, list) else []
    if not isinstance(rows, list) or (rows and not good):
        log.warning("elevenlabs sent an answer that is no transcript: %s", str(data)[:200])
        _stt_failed("ElevenLabs sent an answer Clipper cannot read.")
        return []
    _stt_ok()
    _count_minutes(wav, cfg)
    words, events, unsure = [], [], []
    for w in good:
        text, kind = w["text"].strip(), w.get("type", "word")
        if kind not in ("word", "audio_event") or not re.search(r"\w", text):
            continue
        start = _time(w["start"])
        # a sound in brackets is never a caption, whatever type it comes with
        row, sound = (text, start, max(start, _time(w.get("end")) or start)), kind == "audio_event" or re.fullmatch(r"[(\[].*[)\]]", text)
        (events if sound else words).append(row)
        if not sound and (p := _time(w.get("logprob"))) is not None and math.exp(min(0.0, p)) < UNSURE:
            unsure.append(row)
    code = str(data.get("language_code") or "").lower()
    info.update(events=events, unsure=unsure, lang=_LANG3.get(code, code), sure=_time(data.get("language_probability")) or 0.0)
    with contextlib.suppress(OSError):
        write_json_atomic(kept, {"words": words, **{k: info[k] for k in ("events", "unsure", "lang", "sure")}})
    log.info("elevenlabs transcription: %d words (%s)", len(words), model)
    return words


def chunk_words(words, per_chunk: int, gap: float = 0.45, min_show: float = 0.2):
    """[(TEXT, start, end)], never overlapping. A caption takes in more words until the next can start min_show later."""
    chunks, cur = [], []
    for w in words:
        if cur and w[1] - cur[0][1] >= min_show and (len(cur) >= per_chunk or w[1] - cur[-1][2] > gap):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    out = []
    for i, ch in enumerate(chunks):
        start, end = ch[0][1], ch[-1][2]
        nxt = chunks[i + 1][0][1] if i + 1 < len(chunks) else None
        end = max(end, start + 0.35)
        if nxt is not None:
            end = min(end + 0.12, nxt) if nxt > end else end
            if end > nxt:
                end = nxt
        out.append((" ".join(w[0] for w in ch).upper(), start, end))
    return out


def _wrap(draw, text, font, stroke, width=MAX_W):
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and draw.textlength(trial, font=font) + 2 * stroke > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def script_font(text: str, font):
    """The font of the same size that has these letters (Hindi, Tamil, Telugu): the Latin caption fonts do not."""
    if own := font_for(text):
        try:
            return ImageFont.truetype(str(own), int(getattr(font, "size", 92)))
        except OSError:
            pass
    return font


def render_png(text: str, font, color, out: Path, width: int = MAX_W) -> Path:
    font = script_font(text, font)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    stroke = stroke_width(font.size)
    longest = max(probe.textlength(w, font=font) for w in text.split()) + 2 * stroke
    if longest > width:                     # one word wider than the frame: a smaller font for this caption
        font = font.font_variant(size=int(font.size * width / longest))
        stroke = stroke_width(font.size)
    lines = _wrap(probe, text, font, stroke, width)
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * 1.02)
    widths = [probe.textlength(l, font=font) for l in lines]
    pad = stroke + 6
    w = int(max(widths)) + 2 * pad
    h = lh * len(lines) + 2 * pad
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        x = (w - widths[i]) / 2
        d.text((x, pad + i * lh), l, font=font, fill=color, stroke_width=stroke, stroke_fill=BLACK)
    img.save(out)
    return out


def captions_from_words(words, work: Path, cfg, width: int = MAX_W, langs: tuple | None = None) -> list[tuple[Path, float, float]]:
    """Words [(text, start, end)] (already shifted to clip time) -> [(png, start, end)]. Never raises. In a narrow place (width) two words at a time."""
    try:
        if not words:
            return []
        font = load_font(cfg.font, cfg.font_size)
        res = []
        for i, (text, s, e) in enumerate(chunk_words(words, cfg.words_per_chunk if width == MAX_W else min(2, cfg.words_per_chunk))):
            png = render_png(mask(text, langs), font, YELLOW if i % 2 else WHITE, work / f"cap_{i:03d}.png", width)
            res.append((png, s, e))
        log.info("captions: %d words, %d chunks", len(words), len(res))
        return res
    except Exception as e:
        log.warning("captions failed: %s", e)
        return []
