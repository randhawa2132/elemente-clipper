"""Google's Gemini watches a public YouTube video before it is downloaded (BRIEF 52). Optional: without a key, without an answer or
at the daily limit `best_part` says None and everything works as before. Only the public link and the question are sent.

The question about runner games and its settings are those of the proof on two known videos (BRIEF 52b). The other games have no such
display: there it only sorts out parts with another game, a menu, a voice or nothing going on. Whether coins are avoided is worked out here from the two counters; the model gets that wrong. Speech, music, faces and the first
second are still checked by the local models after the download: Gemini only chooses which part is downloaded."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request

from . import config as C
from . import cutter, secrets, trends

log = logging.getLogger("clipper.gemini")

URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent"
SECRET = "key:gemini"
DAY_S = 6 * 3600                # seconds of video a day; Google gives 8 hours free
LOOK = 30                       # pieces of a video that are asked about, 30 s each
PAUSE = 5.0                     # between two questions: a minute has a limit too
FAILS = 2                       # in a row: Google is busy, go on without it
TIMEOUT = 48
LEAST = 4                       # pieces: a smaller part is not worth a video
LIMIT = "Gemini has watched as much as Clipper lets it for today. Clipper goes on without it."
REFUSED = "Google does not accept the Gemini key. Clipper works without it."
ASK = """You see part of a runner game. Read the display first: the SCORE is the long number with 6 digits (a star or x3 may stand beside it). The COINS are the small counter with a round gold coin icon, usually right under the score; it can be 0. Read both in the first and the last picture. If the coin counter never changes although coins are on the track, the player avoids coins on purpose.
A crash only counts if the run stops or a hoverboard is destroyed. Jumping on a train is no crash.
Answer as JSON: {"coins_start":int,"coins_end":int,"score_start":int,"score_end":int,"avoids_coins":bool,"power_ups":[{"t":"M:SS","what":"hoverboard|jetpack|magnet|2x|sneakers|other"}],"letters":["M:SS"],"crashes":["M:SS"],"best_10_seconds":{"from":"M:SS","why":str},"voice":bool,"menu_or_loading":bool}"""
# It does not name the game we hope for: asked "is this GTA?" the model said yes to Roblox, 6 times of 6. How much happens is not asked
# either: the number of "moments" depended on the wording of the answer, not on the piece (real answers of 31 December 2026)
ASK_OTHER = """You see part of a video from the internet. Report only what you really see.
what_happens: one short sentence. game: which game is shown? Say other if it is none of the list, if it is a copy that only looks like it, or if you are not sure.
Idle seconds are those in which nothing moves forward: standing still, waiting, looking around, walking without a goal.
voice: a person talks. The sounds and voices of the game itself are no voice.
Answer as JSON: {"what_happens":str,"game":"Subway Surfers|Temple Run|Minecraft|Grand Theft Auto|Roblox|other","idle_seconds":int,"voice":bool,"menu_or_loading":bool}"""
# the name in the answer; the first two have the question about runners
GAMES = {"subway": "Subway Surfers", "temple": "Temple Run", "minecraft": "Minecraft", "gta": "Grand Theft Auto", "gta_mini": "Grand Theft Auto", "roblox": "Roblox"}
RUNNERS = ("subway", "temple")


def _form(**fields) -> dict:
    return {"type": "object", "properties": fields, "required": list(fields)}


# the same fields as in the questions. A number that cannot be read may stay empty
_YES, _TEXT, _NUMBER, _TIMES = {"type": "boolean"}, {"type": "string"}, {"type": ["integer", "null"]}, {"type": "array", "items": {"type": "string"}}
_THINGS, _BEST = {"type": "array", "items": _form(t=_TEXT, what=_TEXT)}, _form(**{"from": _TEXT, "why": _TEXT})
FORM = _form(coins_start=_NUMBER, coins_end=_NUMBER, score_start=_NUMBER, score_end=_NUMBER, avoids_coins=_YES, power_ups=_THINGS, letters=_TIMES, crashes=_TIMES,
             best_10_seconds=_BEST, voice=_YES, menu_or_loading=_YES)
FORM_OTHER = _form(what_happens=_TEXT, game={"type": "string", "enum": [*dict.fromkeys(GAMES.values()), "other"]}, idle_seconds=_NUMBER, voice=_YES, menu_or_loading=_YES)


class Refused(Exception):
    """The key does not work: asking again does not help."""


def key() -> str:
    return (secrets.get(SECRET) or "").strip()


def _file(cfg):
    return cfg.data_dir / "gemini.json"


def _day(cfg) -> dict:
    """{"date", "seconds", "note"} of today. A file that cannot be read counts as a used up day."""
    f, today = _file(cfg), trends._today()
    d = trends.read_kept(f, lambda d: isinstance(d["date"], str) and d["seconds"] >= 0)
    if d is None and f.exists():
        return {"date": today, "seconds": DAY_S, "note": LIMIT}
    return d if d and d["date"] == today else {"date": today, "seconds": 0, "note": ""}


def _book(cfg, seconds: float = 0, note: str = "") -> bool:
    """Count what is about to be watched. False at the limit, which is logged once a day."""
    with trends.file_lock(cfg.data_dir / "gemini.lock"):
        d = _day(cfg)
        full = d["seconds"] + seconds > DAY_S
        if full:
            note = LIMIT
        else:
            d["seconds"] += seconds
        if note and note != d.get("note"):
            log.warning("%s", note)
        trends.write_kept(_file(cfg), {**d, "note": note or d.get("note", "")})
    return not full


def forget_note(cfg) -> None:
    """A new key was typed in: what was said about the old one is over."""
    with trends.file_lock(cfg.data_dir / "gemini.lock"):
        d = _day(cfg)
        if d.get("note") == REFUSED:
            trends.write_kept(_file(cfg), {**d, "note": ""})


def view(cfg) -> dict:
    d = _day(cfg)
    return {"on": bool(key()), "minutes": int(d["seconds"] // 60), "limit": DAY_S // 60, "note": d.get("note", "") if key() else ""}


class OtherGame(Exception):
    """Every answer names another game of the list: the video is not worth its download."""


class Busy(Exception):
    """Too many questions, an overloaded server or no answer in time: the same question can work a moment later."""


def question(cat: str) -> tuple[str, dict]:
    """The text and the form of the answer."""
    return (ASK, FORM) if cat in RUNNERS else (ASK_OTHER, FORM_OTHER)


def _key_is_bad(code: int, text: str) -> bool:
    """A missing or private video is also a 403, but without the reason that Google gives when the key is the problem."""
    try:
        why = {x["reason"] for x in json.loads(text)["error"].get("details") or [] if isinstance(x, dict) and x.get("reason")}
    except (ValueError, KeyError, TypeError, AttributeError):
        why = set()
    return code == 401 or (code == 403 and bool(why)) or "API_KEY_INVALID" in why


def _watch(vid: str, start: int, end: int, k: str, ask: tuple[str, dict] = (ASK, FORM)) -> dict | None:
    """The answer about these seconds of the video, None without a usable one (which is logged, never with the text: it can repeat what was sent)."""
    body = {"contents": [{"parts": [{"fileData": {"fileUri": f"https://www.youtube.com/watch?v={vid}"},
                                     "videoMetadata": {"startOffset": f"{start}s", "endOffset": f"{end}s", "fps": 2}}, {"text": ask[0]}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": ask[1], "temperature": 0, "mediaResolution": "MEDIA_RESOLUTION_HIGH"}}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"x-goog-api-key": k, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            d = json.loads(r.read(1_000_000))
        a = json.loads("".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]))
        if isinstance(a, list) and len(a) == 1:         # it often puts its one answer into a list
            a = a[0]
        if isinstance(a, dict):
            return a
        why = f"a {type(a).__name__}, not our form"
    except urllib.error.HTTPError as e:
        if _key_is_bad(e.code, e.read(20_000).decode(errors="replace")):
            raise Refused from None
        why = f"HTTP {e.code}"
        if e.code == 429 or e.code >= 500:
            raise Busy(why) from None
    except OSError as e:                                # no answer in time, no internet
        raise Busy(type(e).__name__) from None
    except Exception as e:  # noqa: BLE001  (not JSON, no answer in it)
        why = type(e).__name__
    log.warning("gemini: no answer about %s from second %s: %s", vid, start, why)
    return None


def worth(a: dict, cat: str = "subway") -> float:
    """How much a piece is wanted, from the answer about it. Below 0: better not. Runner games are graded; of the others every piece
    without a fault is worth the same, so there Gemini only sorts out bad parts."""
    if a.get("menu_or_loading") is True or a.get("voice") is True:
        return -4.0
    if cat not in RUNNERS:
        idle = a.get("idle_seconds")
        return -4.0 if a.get("game") != GAMES[cat] else -1.0 if isinstance(idle, (int, float)) and idle >= 8 else 1.0
    n = {k: a.get(k) if isinstance(a.get(k), (int, float)) else None for k in ("coins_start", "coins_end", "score_start", "score_end")}
    avoids = None not in n.values() and n["coins_start"] == n["coins_end"] and n["score_end"] > n["score_start"]
    count = lambda k: len(a[k]) if isinstance(a.get(k), list) else 0      # noqa: E731
    again = None not in (n["score_start"], n["score_end"]) and n["score_end"] < n["score_start"]       # a new run began: the one before ended
    return -1.0 + 3 * avoids + min(3, count("power_ups")) + 2 * min(1, count("letters")) - 2 * (again or count("crashes") > 0)


def best_run(values: list[float | None], longest: int) -> tuple[int, int] | None:
    """First and number of the neighbours that are worth most together. At least LEAST of them have an answer (None = no answer, which
    does not break a good part in two). None when none is worth it."""
    runs = [(sum(v for v in values[i:i + n] if v is not None), -n, -i) for n in range(LEAST, min(longest, len(values)) + 1) for i in range(len(values) - n + 1)
            if sum(v is not None for v in values[i:i + n]) >= LEAST]
    top = max(runs, default=(0, 0, 0))
    return (-top[2], -top[1]) if top[0] > 0 else None


def best_part(cfg, vid: str, cat: str, seconds: float, longest: int, memory, alive=lambda: None) -> tuple[int, int] | None:
    """(first piece, how many) of the best part of a public video, None = decide without Gemini. `memory` = a file of the job:
    after a restart the same part is downloaded, and nothing is asked twice. Raises OtherGame with the name of the game."""
    k, sec = key(), cutter.PIECE_SECONDS
    count = int((seconds + 0.1) // sec)
    if memory.exists():
        part = trends._read_json(memory, None)
        if isinstance(part, str):
            raise OtherGame(part)
        return tuple(part) if part else None
    if not k or cat not in GAMES or count <= LEAST or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return None
    first = 1 if count > LOOK else 0                    # a long video begins with an intro
    values, games, fails = [], [], 0

    def pause():
        until = time.monotonic() + PAUSE
        while time.monotonic() < until:
            alive()
            time.sleep(min(0.5, PAUSE))

    def ask(i):
        for again in (True, False):
            try:
                return _watch(vid, i * sec, (i + 1) * sec, k, question(cat))
            except Busy as e:
                log.warning("gemini: no answer about %s from second %s: %s%s", vid, i * sec, e, ", one more try" if again else "")
                pause()

    try:
        for i in range(first, min(count, first + LOOK)):
            if not _book(cfg, sec):
                break
            a = ask(i)
            fails = 0 if a else fails + 1
            values.append(worth(a, cat) if a else None)
            if a and cat not in RUNNERS:
                games.append(a.get("game"))
            if fails == FAILS:
                break
            pause()
    except Refused:
        _book(cfg, note=REFUSED)
    if len(games) >= LEAST and all(g in GAMES.values() and g != GAMES[cat] for g in games):      # "other" also means not sure: then the check after the download decides
        C.write_json_atomic(memory, games[0])
        raise OtherGame(games[0])
    part = best_run(values, longest)
    if part:
        part = (part[0] + first, part[1])
    C.write_json_atomic(memory, part)
    return part
