"""Stories in parts (BRIEF 48): "Part 1", "Part 2" and at most "Part 3" of one story, each a video of its own.

story.py finds and makes them. ai_json.story.series = {ids: [part 1, part 2, ...], n: 1.., gap: seconds after the part before,
question: what part 1 leaves open, text: the language of the captions}. store.part_waits decides inside every claim whether a part may go out: part 1 only when all parts
are there and good, each later one only after the one before is on the same channel. What is decided here is only what is read or shown."""
from __future__ import annotations

import json
import re
import statistics

from . import languages
from .store import may_be_there

DAY = 86400.0
NEED = 10                       # series with numbers before anything is said about them
_SAY = {"hindi": ("भाग {} इसी चैनल पर", "Part {}: इसी चैनल पर, Part {} के कुछ घंटे बाद।"),
        "hinglish": ("PART {} ISI CHANNEL PAR", "Part {}: isi channel par, Part {} ke kuch ghante baad."),
        "english": ("PART {} ON THIS CHANNEL", "Part {}: on this channel, a few hours after Part {}.")}
_SAY.update({v.forms[0]: v.say[:2] for k, v in languages.READY.items() if k not in ("en", "hi")})


def name(text: str, n: int) -> str:
    """"Part 2" in the language of the captions; Hindi and Hinglish say it in English."""
    return _SAY.get(text, _SAY["english"])[1].split("{}")[0] + str(n)


_ENDS = re.compile(rf"\s*\((?:{'|'.join(sorted({re.escape(name(t, 0)[:-1].strip()) for t in _SAY}))}) \d\)\s*$", re.I)


def of(clip: dict) -> dict | None:
    """The series entry of a part, None for every other clip."""
    if not str(clip.get("id") or "").endswith("-story"):
        return None
    try:
        s = json.loads(clip.get("ai_json") or "{}")["story"]["series"]
        return s if isinstance(s, dict) and s["ids"][s["n"] - 1] == clip["id"] else None
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def title(text: str, n: int, lang: str = "english") -> str:
    end = f" ({name(lang, n)})"
    text = _ENDS.sub("", text).strip()
    if len(text) + len(end) > 100:
        text = text[:100 - len(end)].rsplit(" ", 1)[0]
    return text + end


def next_line(text: str, n: int) -> str:
    """Shown at the end of part n - 1."""
    return _SAY.get(text, _SAY["english"])[0].format(n)


def described(store, clip: dict, acct: dict) -> dict:
    """The clip with the lines that lead to the other parts. Added when it is posted: only then the link of part 1 is known."""
    s = of(clip)
    if not s:
        return clip
    lang = s.get("text") or (json.loads(clip["ai_json"]).get("audience") or {}).get("text")
    n, add = s["n"], []
    if n > 1:
        url = (store.get_post(s["ids"][0], acct["id"]) or {}).get("url")
        add += [f"{name(lang, 1)}: {url}"] if url else []
    if n < len(s["ids"]):
        add.append(_SAY.get(lang, _SAY["english"])[1].format(n + 1, n))
    return {**clip, "description": "\n\n".join(x for x in [(clip.get("description") or "").strip(), "\n".join(add)] if x)}


def promised(store, clip: dict, account_id: str) -> bool:
    """The part before is on this account's channel, and it announced this one."""
    s = of(clip)
    return bool(s and s["n"] > 1 and (store.get_post(s["ids"][s["n"] - 2], account_id) or {}).get("status") == "posted")


def kept_places(store, account_id: str, clips: list[dict], now: float) -> int:
    """Posts of the next 24 hours that belong to parts whose part 1 went out in the last 24 hours."""
    n = 0
    for c in clips:
        s = of(c)
        if s and s["n"] > 1 and (p := store.get_post(s["ids"][0], account_id)) and p["status"] in ("posting", "posted") \
                and (p["posted_wall"] or p["created_wall"]) > now - DAY and not store.get_post(c["id"], account_id):
            n += 1
    return n


def follow_by_hand(store, clip: dict, account_id: str) -> None:
    """The user posted part 1: the others follow by themselves, also when the account is on Manual."""
    s = of(clip)
    for i in s["ids"][s["n"]:] if s else []:
        store._run("UPDATE clips SET auto_post=TRIM(COALESCE(auto_post,'')||' '||?) WHERE id=? AND status='pending' "
                   "AND INSTR(' '||COALESCE(auto_post,'')||' ', ' '||?||' ')=0", (account_id, i, account_id))         # one step: two accounts can do it at once


def measured(store) -> dict:
    """Part 2 against part 1 at the age of 48 hours, and new subscribers per part when YouTube gave them. ratio stays None until there
    are NEED series."""
    rows = store._run("SELECT r.clip_id, r.account_id, r.views, i.numbers FROM results r LEFT JOIN insights i ON i.video_id=r.video_id "
                      "WHERE r.age=48 AND r.views IS NOT NULL AND r.clip_id LIKE '%-part_-story'", (), "all")
    got = {(r["clip_id"], r["account_id"]): r for r in rows}
    pairs = [(r, got[k]) for (c, a), r in got.items() if "-part1-" in c and (k := (c.replace("-part1-", "-part2-"), a)) in got]
    subs = [json.loads(r["numbers"]).get("subscribersGained") for r in rows if r["numbers"]]
    subs = [x for x in subs if x is not None]
    one, two = ([p[k]["views"] for p in pairs] for k in (0, 1))
    return {"n": len(pairs), "need": NEED, "ratio": round(statistics.median(b / max(1, a) for a, b in zip(one, two)), 2) if len(pairs) >= NEED else None,
            "one": round(statistics.median(one)) if one else None, "two": round(statistics.median(two)) if two else None,
            "subs": round(sum(subs) / len(subs), 1) if subs else None}


def public(store, clip: dict) -> dict | None:
    """For the page: which part of how many, and whether part 1 is out."""
    s = of(clip)
    if not s:
        return None
    return {"n": s["n"], "ids": s["ids"], "started": s["n"] > 1 and any(p["status"] == "posted" for p in store.posts_for_clip(s["ids"][0])),
            "turn": s["n"] == 1 or any(p["status"] == "posted" or p["status"] == "failed" and may_be_there(dict(p)) for p in store.posts_for_clip(s["ids"][s["n"] - 2])),
            "hours": round(float(s.get("gap") or 0) / 3600, 1), "question": str(s.get("question") or "")[:100]}
