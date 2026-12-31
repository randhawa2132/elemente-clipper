"""Super Chat card (BRIEF 53): when the streamer reads a Super Chat out loud, the clip starts there and the message stands on the border as
a card, by turns with clips of the same kind without it. In doubt there is no card. Hooks: cutter.py (find, plan, turned), vod.py (replay),
growth_page.py (results)."""
from __future__ import annotations

import difflib
import functools
import json
import logging
import re
import time
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import ai, fonts, hinglish, languages

log = logging.getLogger("clipper.message")
AGE = 1800.0                # a message is read within half an hour, or never
LATER, EARLIER = 8.0, 15.0  # so far the start of a clip may move to the reading
LONG = 15.0                 # in longer clips the card goes away once the answer has begun
EMPTY = "superchat"         # what ytchat and vodchat write for one without a text

# ---------------------------------------------------------------------------------- is it being read?
# words that say nothing about which message it is
_COMMON = """a an the is are am was were be been i im you your u ur he she it we they me my mine his her him them this that these those and or but so if of to in on at for from with
    do does did dont can will would should could have has had not no yes what why how when where who which just please plz pls bro brother sir love hi hello hey ok
    ek hi to h bhaiya bhaiyya bhau hum ham main tu usne isne uski iska iski unka unki pe par mai sir ji jee bohot bahut""".split()


@functools.lru_cache(20000)
def _plain(word: str) -> str:
    """A word as it sounds, so that Hindi in Latin letters, Hindi script and different spellings meet."""
    t = unicodedata.normalize("NFKD", hinglish.romanize(unicodedata.normalize("NFC", word))).lower()
    t = re.sub(r"[^a-z0-9]", "", t)
    if t.isdigit():
        return t
    for a, b in (("ph", "f"), ("w", "v"), ("z", "j"), ("q", "k"), ("ck", "k"), ("aa", "a"), ("ee", "i"), ("oo", "u"), ("ai", "e"), ("ay", "e"), ("au", "o")):
        t = t.replace(a, b)
    t = re.sub(r"c(?!h)", "k", re.sub(r"(.)\1+", r"\1", t))
    return re.sub(r"(?<=[ie])n$|(?<=.[aouv])n$", "", t) if len(t) > 2 else t       # hain, nahin, karun: the nasal sound is often not written


_LIGHT = frozenset(_plain(w) for w in [*_COMMON, *hinglish._HINDI, *hinglish._MAYBE, *(w for k, v in languages.LANGS.items() if k != "en" for w in v.words)])


@functools.lru_cache(200000)
def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or a[0] != b[0] and not {a[0], b[0]} <= set("aeiou") or a.isdigit() or b.isdigit():
        return False
    bones = [re.sub(r"[aeiouy]", "", x) for x in (a, b)]
    return bones[0] == bones[1] and len(bones[0]) > 2 or min(len(a), len(b)) > 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _words(text: str) -> list[str]:
    return [p for w in re.split(r"[\s,.!?…/\\|–—-]+", ai.EMOJI_RX.sub(" ", text)) if (p := _plain(w))]


def _align(m: list[str], weight, spoken: list[str]) -> dict | None:
    """The best place where the words of a message are said in their order: {"i", "j" (first and last spoken word), "got", "all", "n", "hits", "strong"}."""
    n, w = len(spoken), [weight(x) for x in m]
    up, best, top = [(0.0, None)] * (n + 1), 0.0, None
    for a, x in enumerate(m):
        row = [(0.0, None)]
        for j, y in enumerate(spoken, 1):
            s, path = max((up[j][0] - 0.25 * w[a], up[j][1]), (row[j - 1][0] - 0.12, row[j - 1][1]), key=lambda c: c[0])
            if _same(x, y) and up[j - 1][0] + w[a] > s:
                s, path = up[j - 1][0] + w[a], (a, j - 1, up[j - 1][1])
            row.append((s, path) if s > 0 else (0.0, None))
            if s > best:
                best, top = s, path
        up = row
    pairs = []
    while top:
        pairs.append(top[:2])
        top = top[2]
    if not pairs:
        return None
    hit = {a for a, _j in pairs}
    return {"i": pairs[-1][1], "j": pairs[0][1], "got": sum(w[a] for a in hit), "all": sum(w), "n": len(m), "hits": len(hit), "strong": len({m[a] for a in hit if w[a] == 1})}


def _is_read(x: dict | None) -> bool:
    if not x or x["hits"] < max(3, min(4, x["n"])) or x["strong"] < 2 or x["hits"] < 0.6 * (x["j"] - x["i"] + 1):
        return False
    return x["got"] >= (0.9 if x["strong"] < 3 else 0.65 if x["all"] < 12 else 0.5) * x["all"]


def _points(x: dict | None) -> float:
    return x["got"] - 0.5 * (x["all"] - x["got"]) if x else 0.0


def readings(rows: list[dict], words) -> list[dict]:
    """Every Super Chat that is read in `words` [(word, start, end)]: {"text", "paid", "start", "end"}, in the order of reading.
    rows: {"t" (same clock as the words), "text", "sc", "paid"}. A message counts only when it is clearly ahead of every other one
    that was there already, normal messages too: they are never shown, but the streamer may be reading one of them."""
    said = [(p, s, e) for w, s, e in words for p in _words(w)]
    spoken = [p for p, _s, _e in said]
    if not said:
        return []
    paid: dict[tuple, dict] = {}
    normal = []
    for r in rows:
        m = tuple(_words(r["text"]))
        if len(m) < 3 or r["t"] >= said[-1][1]:
            continue
        if not r.get("sc"):
            normal.append((r["t"], m))
        elif m in paid:                                 # the same text twice: nobody knows which of the two is read
            old = paid[m]
            old.update(t=min(old["t"], r["t"]), paid=old["paid"] if old["paid"] == r.get("paid", "") else "")
        else:
            paid[m] = {"t": r["t"], "text": r["text"], "paid": r.get("paid", "")}
    if not paid:
        return []
    in_paid: dict[str, int] = {}
    for m in paid:
        for x in set(m):
            in_paid[x] = in_paid.get(x, 0) + 1

    @functools.lru_cache(None)
    def weight(x: str) -> float:
        return 0.3 if x in _LIGHT or len(x) < 2 or in_paid.get(x, 0) > max(4, 0.2 * len(paid)) or spoken.count(x) > 4 else 1.0

    def look(m, t):
        first = next((n for n, x in enumerate(said) if x[1] >= t), len(said))
        heard = spoken[first:]
        near = [x for x in set(m) if any(_same(x, y) for y in set(heard))]
        if sum(weight(x) == 1 for x in near) < 2 and sum(weight(x) == 1 for x in set(m)) > 1:
            return None                                 # not worth a closer look
        got = _align(list(m), weight, heard)
        return got and {**got, "i": got["i"] + first, "j": got["j"] + first}
    seen = {m: x for m, r in paid.items() if (x := look(m, r["t"]))}
    out = []
    for m, x in seen.items():
        if not _is_read(x):
            continue
        a, b = said[x["i"]][1], said[x["j"]][2]
        rivals = [y for o, y in seen.items() if o != m and y["i"] <= x["j"] and y["j"] >= x["i"]]
        part = spoken[max(0, x["i"] - 3):x["j"] + 4]
        here = set(part)
        for t, o in normal:
            if a - AGE <= t < a and sum(weight(w) == 1 and any(_same(w, y) for y in here) for w in set(o)) > 1:
                rivals.append(_align(list(o), weight, part))
        if max(map(_points, rivals), default=0.0) > _points(x) - 0.9:
            log.info("a Super Chat may be read at %.1f s, but another message fits as well: no card", a)
            continue
        out.append({"text": paid[m]["text"], "paid": paid[m]["paid"], "start": a, "end": b, "before": said[x["i"] - 1][2] if x["i"] else 0.0})
    return sorted(out, key=lambda r: r["start"])


def find(rows, words, start: float, end: float, lo: float, hi: float, payoff=None) -> dict | None:
    """The Super Chat this clip is about, with "at" = where the clip should start and "until" = the next reading or None. None when
    nothing is read near the start, or when starting there would break the clip: too long, too short, or without its best moment."""
    if not rows or not any(r.get("sc") for r in rows):
        return None
    all_ = readings(rows, words)
    near = [r for r in all_ if r["start"] <= start + LATER]
    if not near:
        return None
    r = near[-1]
    at = round(max(0.0, min(r["start"], max(r["before"], r["start"] - 0.15))), 2)
    ends = isinstance(payoff, (int, float)) and payoff < r["start"]
    if at < start - EARLIER or end - at > hi or end - at < lo or r["end"] + 2 > end or ends:
        log.info("a Super Chat is read at %.1f s, but the clip %.1f to %.1f cannot start there", r["start"], start, end)
        return None
    after = next((x["start"] for x in all_ if x["start"] > r["end"] and x["start"] < end), None)
    return {**r, "at": at, "until": after}


# ---------------------------------------------------------------------------------- where the messages come from
def _rows(lines, t) -> list[dict]:
    return [{"t": t(d["ts"]), "text": str(d.get("text") or ""), "sc": bool(d.get("sc")), "paid": str(d.get("paid") or "")} for d in lines]


def live(sess, a: float, b: float) -> list[dict]:
    """The messages of the running stream from half an hour before the window a to b, on the clock of the window."""
    lo, hi, got = sess.wall_pos(a) - AGE, sess.wall_pos(b), []
    try:
        with open(Path(sess.dir) / "chat.jsonl", "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 16_000_000))
            for line in f:
                try:
                    d = json.loads(line)
                    if lo <= float(d["ts"]) <= hi:
                        got.append(d)
                except (ValueError, KeyError, TypeError):
                    continue                            # the first line may be cut, the last one half written
    except OSError:
        return []
    pos = functools.lru_cache(None)(sess.rec_pos)
    return _rows(got, lambda ts: pos(int(ts)) + ts % 1 - a) if any(d.get("sc") for d in got) else []


def replay(msgs, a: float, b: float) -> list[dict]:
    """The same for a finished stream: msgs of vodchat, a and b in seconds of the video."""
    got = [{"ts": t, "text": x, "sc": hasattr(x, "paid"), "paid": getattr(x, "paid", "")} for t, _u, x in msgs if a - AGE <= t <= b]
    return _rows(got, lambda ts: ts - a) if any(d["sc"] for d in got) else []


# ---------------------------------------------------------------------------------- may it be shown?
_NUMBER = "|".join("zero oh one two three four five six seven eight nine shunya ek do teen tin char chaar paanch panch chhe chhah che saat sat aath ath nau double triple".split())
_END = "|".join("com in net org me gg ly co io tv be app xyz link live shop info ru pro dev site online store club top vip fun bet biz uk ca de fr pk cc ai win page".split())
# what belongs to somebody else, or is spam: links, e-mail and payment addresses, phone numbers, postal addresses
_PRIVATE = re.compile(rf"https?:|www\.|[\w.+-]{{2,}}@\w{{2,}}|\w(?:\s\.\s?|\.)(?:{_END})\b|\w\.\s(?:com|net|org|ru|xyz)\b|\w\.[a-z]{{2,}}/\w|\bdot\s?(?:{_END})\b|\b(?:{_END})\s+slash\b"
                      r"|(?:\d[\s().+-]*){7,}"
                      rf"|\b(?:(?:{_NUMBER})[\s,.-]+){{5,}}(?:{_NUMBER})\b"
                      r"|\b(?:flat|house|h\.?\s?no|makaan|makan|gali|plot|sector|pin\s?code)\.?\s?(?:no|number)?\.?\s?\d+"
                      r"|\b\d+\w?,?\s(?:\w+\s){0,3}(?:street|road|avenue|lane|nagar|colony|rue)\b|\b\d+,?\s(?:bis\s)?rue\s"
                      r"|\b(?:calle|carrera|avenida|rua|via|viale|piazza|jalan|jl\.?)\s(?:\w+\s){1,3}\d+|stra(?:ß|ss)e\s\d+", re.I)


def refused(text: str) -> str:
    """Why this message has no card, "" when it has one. The user decided on 31 December 2026: what was allowed on the stream is shown as it
    is. Only an empty message and other people's private data or links stay out."""
    t = unicodedata.normalize("NFKC", text).strip()
    if not re.search(r"[^\W\d_]", t) or t.lower() == EMPTY:
        return "no text"
    if _PRIVATE.search(t) or _PRIVATE.search(" ".join(hinglish.romanize(w) for w in t.split())):
        return "private data or a link"
    return ""


# ---------------------------------------------------------------------------------- the card
CARD_W, PAD = 940, 30
_DEVA = Path(fonts.FONTS_DIR) / "NotoSansDevanagari-Bold.ttf"
_EMOJI = Path(fonts.FONTS_DIR) / "NotoColorEmoji.ttf"
_PIECE = re.compile(f"(?P<emoji>{ai.EMOJI_RX.pattern}|[\u2764\u2600-\u27bf]\ufe0f?)|(?P<deva>[\u0900-\u0D7F\u200c\u200d]+)|(?P<latin>.)", re.S)


def _can(font, ch: str) -> bool:
    return bytes(font.getmask(ch)) != bytes(font.getmask("\U000F1234")) or ch.isspace()


def _parts(word: str, size: int) -> list[tuple[str, object, float]]:
    """[(text, font or a picture, width)]. ValueError for a sign that none of our fonts has."""
    out: list = []
    latin, deva = fonts.load_font("bold", size), ImageFont.truetype(str(_DEVA), size)
    for m in _PIECE.finditer(word):
        kind, s = m.lastgroup if m.lastgroup in ("emoji", "deva", "latin") else "emoji", m.group()
        if m.group("emoji"):
            f = ImageFont.truetype(str(_EMOJI), 109)
            if not f.getbbox(s) or not _can(f, s[0]):
                raise ValueError(s)
            im = Image.new("RGBA", (max(1, round(f.getlength(s))), 128), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((0, 0), s, font=f, embedded_color=True)
            if not (box := im.getbbox()):
                raise ValueError(s)
            im = im.crop(box)
            im = im.resize((round(im.width * size / im.height), size), Image.LANCZOS)
            out.append((s, im, im.width + 4))
            continue
        own = languages.font_for(s) if kind == "deva" and not hinglish.DEVANAGARI.search(s) else None          # Punjabi, Tamil, Telugu
        font = ImageFont.truetype(str(own), size) if own else deva if kind == "deva" else latin
        if any(not _can(font, c) for c in s if c not in "\u200c\u200d"):
            raise ValueError(s)
        if out and out[-1][1] is font:
            s = out.pop()[0] + s
        out.append((s, font, font.getlength(s)))
    return out


def draw(text: str, paid: str, out: Path, sizes=(50, 46, 42, 38, 36)) -> tuple[Path, int, int] | None:
    """(png, width, height) with the text exactly as it was written, on at most 3 lines. None when it does not fit in a size that can be
    read on a phone, or has a sign we cannot draw."""
    words = text.split()
    try:
        for size in sizes:
            space, lines, x = size * 0.27, [[]], 0.0
            for w in words:
                ps = _parts(w, size)
                wide = sum(p[2] for p in ps)
                if wide > CARD_W - 2 * PAD:
                    lines = [[]] * 9
                    break
                if x and x + space + wide > CARD_W - 2 * PAD:
                    lines.append([])
                    x = 0.0
                x += (space if x else 0) + wide
                lines[-1].append(ps)
            if len(lines) < 4:
                break
        else:
            return None
        head = _parts(f"SUPER CHAT  {paid}".strip(), 34)
        if sum(p[2] for p in head) > CARD_W - 2 * PAD:          # half an amount would be a wrong one
            head = _parts("SUPER CHAT", 34)
    except ValueError as e:
        log.info("no card: the sign %r cannot be drawn", str(e))
        return None
    lh = round(size * 1.28)
    top, h = 58, 58 + 16 + lh * len(lines) + 20
    img = Image.new("RGBA", (CARD_W, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, CARD_W - 1, h - 1), 26, fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=5)
    d.rounded_rectangle((5, 5, CARD_W - 6, top + 26), 21, fill=(255, 225, 77, 255))
    d.rectangle((5, top, CARD_W - 6, top + 30), fill=(255, 255, 255, 255))

    def write(ps, x, base):
        for s, f, wide in ps:
            if isinstance(f, Image.Image):
                img.alpha_composite(f, (round(x) + 2, round(base - f.height * 0.86)))
            else:
                d.text((x, base), s, font=f, fill=(12, 12, 12, 255), anchor="ls")
            x += wide
        return x
    write(head, PAD, 45)
    for n, line in enumerate(lines):
        x = PAD
        for ps in line:
            x = write(ps, x, top + 16 + n * lh + round(size * 0.94)) + space
    img.save(out)
    return out, CARD_W, h


# ---------------------------------------------------------------------------------- where it stands
def _faces(cfg, src, ss: float, dur: float, face, top_h: int) -> list[tuple] | None:
    """[(left, top, right, bottom)] in pixels of the finished cut, twice a second. None when nobody can say where the faces are."""
    from . import brain, cutter, senses
    w, h, _ = senses._probe(src)
    if not w:
        return None
    cw, ch = min(w, h * cutter.W / top_h), min(h, w * top_h / cutter.W)
    mx, my = (face[0] + face[2] / 2, face[1] + face[3] / 2) if face else (0.5, 0.5)       # as cutter._cover
    cx, cy = min(max(w * mx - cw / 2, 0), w - cw), min(max(h * my - ch / 2, 0), h - ch)
    rows = senses.faces(src, ss, dur, fps=2, crop=[int(v) for v in (cx, cy, cw, ch)], root=str(brain.root(cfg)))
    out = []
    for r in rows:
        for f in r["faces"]:
            x, y, fw, fh = f["box"]
            z = cutter.W / cw
            out.append(((x * w - cx) * z, (y * h - cy) * z - 0.05 * fh * h * z, ((x + fw) * w - cx) * z, ((y + fh) * h - cy) * z + 0.05 * fh * h * z))
    # a face that the first search saw and this one does not is somewhere in the picture
    return out if out or rows and not (face and face[3] > 0) else None


def place(size: tuple[int, int], top_h: int, faces, crops=(), cap_h: int = 200, display_: bool = True) -> dict | None:
    """{"y" of the card, "cap_y", "cap_w" of the captions}: neither lies on a face, on the other, or on the display of the game. None = no free place.
    display_ = False: nothing below the border has a display (ASMR), so the card may hang lower and the captions get the whole width."""
    from . import cutter, display, gameplay
    w, h = size

    def free(y0, y1, wide):
        x0, x1 = (cutter.W - wide) / 2, (cutter.W + wide) / 2
        return not any(b > y0 and t < y1 and r > x0 and l < x1 for l, t, r, b in faces)
    if top_h >= cutter.H:
        for low in range(1370, 1000, -60):              # under the face; the title of the Short begins at about 1,600
            if free(low - h, low, w) and free(low, low + 14 + cap_h, 960):
                return {"y": low - h, "cap_y": low + 14 + cap_h // 2, "cap_w": 960}
        usual = cutter.caption_y(top_h)
        for y in (170, 230):                            # above the face, captions where they always are
            if free(y, y + h, w) and free(usual - cap_h // 2, usual + cap_h // 2, 960):
                return {"y": y, "cap_y": usual, "cap_w": 960}
        return None
    # the display is laid into a piece at display.TOP; the 50/50 layout shows less of the piece, so it stands higher there
    shown = display.TOP - max((gameplay.PIECE_H - (cutter.H - top_h)) * (max(crops) if crops else 0.5), 0)
    down = round(min(110, shown - 8)) if display_ else h - 40
    y = top_h + down - h
    if down < 30 or y < 150 or not free(y, top_h, w):
        return None
    if y - 14 - cap_h > 120 and free(y - 14 - cap_h, y, 960):
        return {"y": y, "cap_y": y - 14 - cap_h // 2, "cap_w": 960}
    # under the card, with a display between its two corners
    return {"y": y, "cap_y": top_h + down + 14 + cap_h // 2, "cap_w": round(cutter.W * (1 - 2 * display.SIDE)) - 2 * display.GAP - 16 if display_ else 960}


# ---------------------------------------------------------------------------------- by turns
_TABLE = """CREATE TABLE IF NOT EXISTS message_turns(clip_id TEXT PRIMARY KEY, streamer TEXT, side TEXT,
  state TEXT NOT NULL DEFAULT 'open', created_wall REAL)"""          # open | done | void (did not get its card)


def turn(store, cid: str, streamer: str) -> str:
    """"with" or "without", written down before the render: the same clip gets the same turn again."""
    with store.lock:
        c = store._conn()
        try:
            c.execute(_TABLE)
            c.commit()
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT side FROM message_turns WHERE clip_id=?", (cid,)).fetchone()
            last = c.execute("SELECT side FROM message_turns WHERE streamer=? AND state!='void' ORDER BY rowid DESC LIMIT 1", (streamer,)).fetchone()
            n = dict(c.execute("SELECT side, COUNT(*) FROM message_turns WHERE state!='void' GROUP BY side").fetchall())
            side = row[0] if row else {"with": "without", "without": "with"}[last[0]] if last else "with" if n.get("with", 0) <= n.get("without", 0) else "without"
            c.execute("INSERT INTO message_turns(clip_id, streamer, side, created_wall) VALUES(?,?,?,?) ON CONFLICT(clip_id) DO UPDATE SET state='open' WHERE state='void'", (cid, streamer, side, time.time()))
            c.commit()
            return side
        finally:
            c.close()


def plan(cfg, store, cid: str, ctx: dict, src, ss: float, dur: float, found: dict, face, top_h: int, pieces, work: Path) -> dict:
    """What render needs to know: {"side": "with", "png", "y", "h", "until", "cap_y", "cap_w", "top_h"}, or {"side": "without"} when it is
    this clip's turn to go without, or {"side": "", "why"} when a card is not possible. Never raises."""
    try:
        why = refused(found["text"])
        if why or not draw(found["text"], found["paid"], work / "message.png"):
            return {"side": "", "why": why or "too long for 3 lines, or with a sign that cannot be drawn"}
        faces, spot = _faces(cfg, src, ss, dur, face, top_h), None
        for sizes in ((50, 46, 42, 38, 36), (36,)) if faces is not None else ():        # small letters make a flat card, which may still fit
            made = draw(found["text"], found["paid"], work / "message.png", sizes)
            if spot := place(made[1:], top_h, faces, [p["at"] for p in pieces], round(int(cfg.captions.font_size) * 2.72) + 26, any(p["category"] != "asmr" for p in pieces)):
                break
        if not spot:
            return {"side": "", "why": "no place that is free of the face"}
        from . import levels
        side = turn(store, cid, ctx["key"]) if levels.may_test(store, "card") else "without" if results(store)["winner"] == "without" else "with"
        until = round(found["until"] - found["at"], 2) if found["until"] else dur
        if dur > LONG:                                  # the answer has begun: the picture is free again
            until = min(until, round(max(8.0, found["end"] - found["at"] + 1.5), 2))
        return {"side": side, **({"png": made[0], "h": made[2], "until": until, "top_h": top_h, **spot} if side == "with" else {})}
    except Exception as e:  # noqa: BLE001
        log.warning("no Super Chat card for %s: %s", cid, e)
        return {"side": "", "why": f"{type(e).__name__}: {e}"[:200]}


def turned(store, cid: str, side: str, shown: bool | None) -> None:
    """After the render. A clip whose card got lost on the way does not count, nor one that was not made (None)."""
    store._run("UPDATE message_turns SET state=? WHERE clip_id=?", ("done" if shown == (side == "with") else "void", cid))


def results(store) -> dict:
    """{"with", "without": growth.side, "need", "winner"}: posts of both sides at 48 hours, as growth.layouts."""
    from . import growth
    store._run(_TABLE)
    rows = store._run("SELECT t.side, r.views, r.likes, json_extract(i.numbers,'$.averageViewPercentage') watched FROM message_turns t JOIN results r ON r.clip_id=t.clip_id AND r.age=48 LEFT JOIN insights i ON i.video_id=r.video_id "
                      "WHERE t.state='done' AND r.views IS NOT NULL", (), "all")
    out = {name: growth.side([r for r in rows if r["side"] == name]) for name in ("with", "without")}
    return {**out, "need": growth.RULE_N, "winner": growth.settled(store, "card", out)}
