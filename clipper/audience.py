"""Who the Shorts are for: the setup in use, and the checks that keep every clip in a language these viewers hear and read.

A setup is a niche pack with an [audience] table: country, region, audio (the language they hear), also (other languages they
accept), text (captions: a form of languages.LANGS), likes, age, tz, quiet and prime (hours of these viewers). The setup in use is the pack of niche.default. Clips and
accounts without a setup, and a default pack without the table, count as DEFAULT, so an old installation goes on as it was.

A clip keeps the setup it was made for in ai_json["audience"] and the column clips.audience."""
from __future__ import annotations

import copy
import re
import unicodedata

from . import hinglish, languages

DEFAULT = "indian-gaming"
MAYBE = 0.6             # India: speech in a foreign language is held from here on
SURE = 0.8              # how certain ElevenLabs must be of the language it heard
FIT = 0.8               # share of the words in the cut that must be in a language of the setup
_INDIA = {"country": "IN", "region": "", "audio": "hi", "also": ["en"], "text": "hinglish", "likes": ["gaming", "irl"],
          "tz": "Asia/Kolkata", "unheard": "post"}
QUIET, PRIME = "02:00-06:00", 20        # while nothing is known: when they sleep, and the hour when most of them are there
STRAY = 3               # fewer words than this in another script or language never hold a clip
# names for what is heard: the languages of the table and others that come up
LANGS = {"ur": "Urdu", "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati", "kn": "Kannada", "ml": "Malayalam", "ar": "Arabic", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
         "ru": "Russian", "ne": "Nepali", "tr": "Turkish", "vi": "Vietnamese", "th": "Thai", "pl": "Polish", "nl": "Dutch", "tl": "Filipino", "fil": "Filipino", "ms": "Malay",
         **{k: v.name for k, v in languages.LANGS.items()}}
TITLES = {f: languages.NAMES.get(f, f.capitalize()) for f in languages.OF_FORM}


# ---------------------------------------------------------------------------------- the setup in use
def current(cfg, sid: str | None = None) -> dict:
    """{"id", "country", "region", "audio", "also", "hears": [audio, *also], "text", "likes", "age", "tz", "quiet", "prime", "titles": [...], "unheard"}. unheard = "post": go on when the language is unclear, and hold wrong speech instead of dropping it (India)."""
    from . import niches
    pack = niches.get(cfg, sid)
    if not pack.sec("audience").get("audio"):
        pack = niches.get(cfg, DEFAULT) if niches.exists(cfg, DEFAULT) else pack
    a = {**(_INDIA if not pack.sec("audience").get("audio") else {}), **pack.sec("audience")}
    out = {"id": pack.id if pack.sec("audience").get("audio") else DEFAULT, "country": a["country"], "region": a.get("region", ""), "audio": a["audio"],
           "also": list(a.get("also") or []), "text": a["text"], "likes": list(a.get("likes") or []), "age": a.get("age", ""),
           "tz": a.get("tz") or "UTC", "quiet": a.get("quiet", QUIET), "prime": a.get("prime", PRIME),
           "titles": list(pack.get("ai", "title_mix") or languages.LANGS["hi"].forms), "unheard": a.get("unheard", "hold")}
    if out["audio"] == "hi":            # the form of Hindi captions is a setting; a switch of setups changes it too
        out["text"] = str(getattr(cfg.captions, "hindi", "") or out["text"])
    if out["text"] == "english":        # they read only English
        out["titles"] = ["english"]
    out["hears"] = [out["audio"], *out["also"]]
    return out


def key(cfg) -> str:
    return current(cfg)["id"]


def as_if(cfg, sid: str, text: str = "", titles: str = ""):
    """The same config with this setup in use: what is built for it never lands in the one that runs."""
    from . import config as C
    c2 = copy.copy(cfg)
    c2.niche = C.Section({**cfg.niche.as_dict(), "default": sid})
    if text:
        c2.captions = C.Section({**cfg.captions.as_dict(), "hindi": text})
    if titles:
        c2.ai = C.Section({**cfg.ai.as_dict(), "title_language": titles})
    return c2


def mark(cfg) -> list[str]:
    """What a captured moment or a queued video keeps, so that a switch in between does not give it to other viewers."""
    return [cfg.niche.default, str(cfg.captions.hindi) or current(cfg)["text"], cfg.ai.title_language]          # an empty form would follow a later change


def marked(cfg, m):
    """The config for such a moment. Made before marks existed, or nothing changed since = the one in use."""
    return as_if(cfg, *m) if m and [*m] != mark(cfg) else cfg


def of(row: dict | None) -> str:
    """The setup a clip or an account belongs to."""
    return (row or {}).get("audience") or DEFAULT


def said(codes) -> str:
    return " or ".join(LANGS.get(c, c) for c in codes)


# ---------------------------------------------------------------------------------- language checks
def _script(word: str) -> str:
    """LATIN, DEVANAGARI, ... of a word's first letter; '' for a word without letters (numbers, emoji)."""
    c = next((c for c in word if c.isalpha()), "")
    return unicodedata.name(c, "OTHER").split()[0] if c else ""


def _fits_words(words, hears) -> bool:
    """Are at least FIT of the spoken words in a language of the setup? Judged by their letters (ElevenLabs writes Hindi in
    Devanagari), and Hindi in Latin letters by its words. Too few words prove nothing."""
    scripts = [s for s in (_script(w[0]) for w in words) if s]
    if len(scripts) < 5:
        return True
    text = " ".join(w[0] for w in words if _script(w[0]) == "LATIN")
    own = [h for h in hears if h in languages.LANGS]
    ok = {languages.LANGS[x].script for h in own for x in (h, *languages.LANGS[h].mix) if x in languages.LANGS} - {"LATIN"}
    if "hi" in hears or any("ur" in languages.LANGS[h].mix for h in own):
        ok.add("ARABIC")                        # Urdu sounds the same
    if ok & {*scripts} or any(_latin(text, languages.LANGS[h].forms[0]) or languages.mixed(text.split(), h) for h in own):       # beside its own letters: English loan words
        ok.add("LATIN")
    wrong = sum(s not in ok for s in scripts)
    return wrong < STRAY or wrong <= (1 - FIT) * len(scripts)


def speech(aud: dict, heard: dict, start: float | None = None, end: float | None = None) -> tuple[str, str]:
    """("wrong" | "unsure" | "", reason) for the speech of a window, or of the cut start to end in it.
    heard = what captions.transcribe put in `info`. wrong = not made, or (India) made and held; unsure = made and held."""
    lang, sure = str(heard.get("lang") or ""), float(heard.get("sure") or 0)
    hears = aud["hears"]
    lang = "hi" if lang == "ur" and "hi" in hears else lang          # they sound the same
    own = [h for h in hears if h in languages.LANGS]
    if lang not in hears:           # Punjabi taken for Hindi, or a sentence that is half English
        said_ = [w[0] for w in heard.get("raw") or [] if start is None or start <= w[1] <= end]
        lang = next((h for h in own if lang in languages.LANGS[h].mix and languages.punjabi_or_hindi(said_) >= 0 or lang == "en" and languages.mixed(said_, h)), lang)
    if not lang or not heard.get("raw", True):
        return ("", "") if aud["unheard"] == "post" else ("unsure", "we could not tell which language they speak")
    if sure < SURE and (aud["unheard"] != "post" or lang in hears or sure < MAYBE):
        return ("", "") if aud["unheard"] == "post" else ("unsure", "we could not tell which language they speak")
    if lang not in hears:
        return "wrong", f"they speak {LANGS.get(lang, 'another language')} in this clip. Your viewers hear {said(hears)}"
    cut = [w for w in heard.get("raw") or [] if start is None or start <= w[1] <= end]
    if start is not None and not _fits_words(cut, hears):
        return "wrong", f"they do not speak {said(hears)} in this part"
    return "", ""


def _foreign(words, ok: set) -> bool:
    """Are there too many words in letters these viewers do not read? A few stray ones are nothing."""
    scripts = [s for s in map(_script, words) if s]
    bad = sum(s not in ok for s in scripts)
    return bad == len(scripts) > 0 or bad >= STRAY and bad >= 0.2 * len(scripts)


_TWO = ("english", "hinglish", "hindi")        # told apart by hinglish.language


def _without_names(text: str, subjects) -> str:
    """The text without what it is about: a name has every word in capitals, a sentence has not."""
    for s in subjects or []:
        name = str(s.get("name") or "")
        if 0 < len(name.split()) <= 5:
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda m: " " if all(w[0].isupper() for w in m[0].split()) else m[0], text, flags=re.I)
    return text


def _latin(text: str, form: str) -> bool:
    """Can this text in Latin letters be in this language? "No" needs proof: more words of another one."""
    if form in _TWO:
        return hinglish.language(text) == form and not (form == "english" and languages.elsewhere(text))
    if form not in languages.OF_FORM or languages.script_of(form) != "LATIN":
        return False
    n = {**languages.hits(text), "hi": len(languages.letters(text) & (hinglish._HINDI | hinglish._MAYBE))}
    return n[languages.OF_FORM[form]] == max(n.values())


def form_of(title: str, forms) -> str:
    """Which of these forms a title has: their own letters, their words in Latin letters, else English."""
    ws = [s for s in map(_script, title.split()) if s]
    for f in forms:
        s = "LATIN" if f == "hinglish" else languages.LANGS[languages.OF_FORM[f]].script
        if s != "LATIN" and ws.count(s) >= max(1, 0.3 * len(ws)) or (languages.script_of(f) != s or f not in _TWO) and languages.hits(title)[languages.OF_FORM[f]] and _latin(title, f):
            return f
    return "english" if "english" in forms else forms[0]


def text_ok(text: str, langs, subjects=None) -> bool:
    """Is a title or description in one of the forms (english, hinglish, hindi, spanish ...)? Foreign letters never are.
    subjects = what the AI says the clip is about: a Hindi name of a show or song does not make an English title Hinglish."""
    text = re.sub(r"[#@]\S+|https?://\S+", " ", unicodedata.normalize("NFKC", text or ""))      # NFKC: fancy letters are plain ones
    own = {languages.script_of(f) for f in langs} - {"LATIN"} if set(langs) != {"english"} else set()
    if _foreign(text.split(), {"LATIN"} | own):
        return False
    if any(f not in _TWO for f in langs):
        rest = _without_names(text, subjects)
        scripts = [s for s in map(_script, rest.split()) if s]
        return len(scripts) < 3 or any(_latin(rest, f) or languages.script_of(f) in own & {*scripts} for f in langs)
    got = hinglish.language(text)
    if got == "hinglish" and got not in langs:
        rest = _without_names(text, subjects)
        if rest != text and len(re.findall(r"[A-Za-z]{2,}", rest)) >= 2:         # something English must be left
            got = hinglish.language(rest)
    if got == "english" and got in langs and languages.elsewhere(_without_names(text, subjects)):
        return False
    return got in langs or (got == "english" and len(text.split()) < 3)      # a name or two is no language


def reads(item: dict, hears) -> bool:
    """Can this Short be meant for them? By YouTube's language tag, and by the words, because most videos have no tag. Hindi titles
    are none for people who hear only English. For other languages a title that could be in any (names, "GTA 6") needs a sign: the tag, a
    word of theirs in the description, or the name of the language."""
    lang, title, about = item.get("lang", ""), str(item.get("title") or ""), str(item.get("description") or "")
    if lang not in ("", *hears):
        return False
    new = [h for h in hears if h not in ("en", "hi") and h in languages.LANGS]
    if new and not (hears[0] == "en" and reads(item, ["en"])):         # their first language is English: that alone is enough
        text = f"{title} {about}"
        return any(lang == h or languages.LANGS[h].script in {*map(_script, text.split())} - {"LATIN"} or languages.hits(text).get(h)
                   or languages.LANGS[h].name.lower() in text.lower() for h in new) and (text_ok(title, [f for h in new for f in languages.LANGS[h].forms]) or bool({*map(_script, title.split())} & {languages.LANGS[h].script for h in new} - {"LATIN"}))
    return text_ok(title, _TWO if "hi" in hears else ("english",)) and not (hinglish.language(about) == "english" and languages.elsewhere(about))


def captions_ok(words, text: str) -> bool:
    """Are the captions of the cut complete in the setup's form? A half translation is not."""
    line = " ".join(w[0] for w in words)
    own = {languages.script_of(text)} if text != "hinglish" else set()
    if _foreign([w[0] for w in words], {"LATIN"} | own):
        return False
    if text in ("hinglish", "hindi", "punjabi"):          # written by us, word for word, from the speech that was checked
        return True
    scripts = [s for s in (_script(w[0]) for w in words) if s]
    if text != "english" and languages.mixed(line.split(), languages.OF_FORM.get(text, "en")):          # with English words in it, or Punjabi that was written in Latin letters
        return True
    return _latin(line, text) if own == {"LATIN"} else len(scripts) < 3 or bool(own & {*scripts})


def captions_why(words, text: str) -> str:
    left = " in Urdu letters" if any(hinglish.URDU.search(w[0]) for w in words) else ""
    return f"the captions still have words{left}" if left else f"the captions are not complete in {TITLES[text]}"


def stamp(aud: dict, speech_: str = "", captions: str = "") -> dict:
    """What a clip keeps of its setup, so the checks work after a switch too. held = why it waits: its speech, which the user may
    confirm (ask), else its captions."""
    return {"id": aud["id"], "hears": aud["hears"], "text": aud["text"], "titles": aud["titles"], "held": speech_ or captions, "ask": bool(speech_), "captions": captions}


def why_not(acct: dict, clip: dict, ai: dict) -> str:
    """Why a clip must not go out by itself on this account, "" = it fits. Asked again right before posting, so an edited title counts."""
    if of(clip) != of(acct):
        return "it was made for other viewers than this account has"
    s = ai.get("audience")
    if not isinstance(s, dict):             # made before setups existed
        return ""
    if s.get("held"):
        return s["held"]
    want = " or ".join(TITLES.get(t, t) for t in s.get("titles") or [])
    first = (clip.get("description") or "").split("\n")[0]       # below it are credit lines and hashtags
    for what, text in (("title", clip.get("title")), ("description", first)):
        if text and not text_ok(text, s.get("titles") or _TWO, ai.get("subjects")):
            return f"the {what} is not in {want}"
    return ""


def confirm(store, cid: str) -> bool:
    """The user watched a clip whose language was unclear and says it is right."""
    import json
    c = store.get(cid)
    d = json.loads((c or {}).get("ai_json") or "{}")
    a = d.get("audience") or {}
    if not a.get("held") or not a.get("ask"):
        return False
    a.update(held=a.get("captions") or "", ask=False, checked=True)
    store.set_ai_json(cid, json.dumps(d, ensure_ascii=False))
    return True

