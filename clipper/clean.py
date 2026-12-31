"""Policy text cleaning: mask profanity and slurs in captions, titles, hooks and descriptions.

Strong profanity in titles, thumbnails or early captions limits ads on YouTube (advertiser-friendly guidelines),
and slurs break every platform's hate-speech rules, so burned-in text and metadata are always masked.
"""
from __future__ import annotations

import functools
import re

from .languages import LANGS

# slurs: always fully masked
_SLURS = [r"n+[i1]+gg+(?:a|er|as|ers|uh|az)?s?", r"f+[a@]+gg?(?:ots?|y|s)?", r"(?<!\ben )(?<!\bdu )(?<!\bde )(?<!\ble )(?<!\bun )(?<!\bmon )(?<!\bson )retard(?:ed|s)?", r"tr[a@]nn(?:y|ies)",
          r"ch[i1]nks?", r"sp[i1]cs?", r"k[i1]kes?", r"coons?"]
# strong profanity: first letter kept, rest masked (f***)
_PROFANE = [r"(?:mother)?f+u+c*k+(?:ing|in|er|ers|ed|s)?", r"sh[i1]t+(?:ty|s|ting)?", r"b[i1]tch(?:es|y)?", r"cunt+s?",
            r"(?<!\bso )(?<!\bzu )(?<!\bsehr )d[i1]ck(?:head|s)?", r"puss(?:y|ies)", r"c[o0]ck(?:s)?", r"assh[o0]le?s?", r"bastards?", r"wh[o0]res?",
            r"sluts?", r"wank(?:er|ers)?", r"cum", r"porn",
            # Hindi, as speech recognition and titles write it in Latin letters
            r"b(?:e?h|eh)[ea]?n\s?ch?o+d(?:e|on)?", r"m[a]+d[ae]?r\s?ch?o+d(?:e|on)?", r"bh?o+s(?:di|da|ad)\w*", r"ch?u+t(?:iy|i?y)[ae]\w*",
            r"g[a]+nd(?:u|oo)?", r"lund(?!\s+univ)", r"lo+d[au]", r"la[wv]d[aeu]", r"jh[a]+nt[ue]?", r"jha+tu", r"jhaat",
            r"randi\s?(?:rona|khana|k[aei]\s(?:bac*h+\w*|pil+\w*|beta|aulad))"]     # not land, Randi, Lauda, "jhat se": clean words
_ALONE, _END = r"(?<![\w\u0900-\u0d7f])(?:", r")(?![\w\u0900-\u0d7f])"         # as \b, which ends inside an Indian word: its vowel signs are no letters for it
_SLUR_RX = re.compile(_ALONE + "|".join(_SLURS) + _END, re.I)


@functools.lru_cache(maxsize=None)
def _prof(langs: tuple | None) -> re.Pattern:
    """English and Hindi always, and the words of these languages (None = of all): "foda" is a strong word in Portuguese and an everyday one in Hinglish."""
    more = [w for k, v in LANGS.items() if langs is None or k in langs for w in v.bad]
    return re.compile(_ALONE + "|".join(_PROFANE + more) + _END, re.I)


def near(*langs) -> tuple | None:
    """The languages of a clip and of its viewers, with those that are mixed into them. None = not known."""
    ks = {str(x or "").split("-")[0].lower() for x in langs} - {""}
    return tuple(sorted(ks | ({"pa"} if ks & {"hi", "ur"} else set()))) or None


def _stars(m: re.Match, keep_first: bool) -> str:
    w = m.group(0)
    return (w[0] + "*" * (len(w) - 1)) if keep_first else "*" * len(w)


def mask(text: str, langs: tuple | None = None) -> str:
    if not text:
        return text
    text = _SLUR_RX.sub(lambda m: _stars(m, False), text)
    return _prof(langs).sub(lambda m: _stars(m, True), text)


def has_profanity(text: str, langs: tuple | None = None) -> bool:
    return bool(text) and bool(_SLUR_RX.search(text) or _prof(langs).search(text))


def strip_profanity(text: str, langs: tuple | None = None) -> str:
    """For titles / hooks / descriptions: drop the word entirely rather than leave a bleeped word."""
    if not text:
        return text
    t = _SLUR_RX.sub("", text)
    t = _prof(langs).sub("", t)
    t = re.sub(r"(?<![\w*])\*\*(?=\w)([^*]+)\*\*(?!\w)", r"\1", t)         # **bold** is no bleeped word
    t = re.sub(r"\b[^\W\d_]+\*{2,}\w*|\*{3,}", "", t)  # already-bleeped words (f***ing, sh**)
    return re.sub(r"\s{2,}", " ", t).strip(" ,.-")
