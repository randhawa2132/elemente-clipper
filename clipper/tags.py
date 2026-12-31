"""Trending tags of the day: worked out once a day from the Shorts the trend radar already has, and put on a clip only when
they are true for that clip.

Files in data/trends: tags.json {niche: {"updated", "tags": [{tag, score, vph, channels, videos, rising}]}} and
tag_rules.json {"block": [...], "always": [...]} (your own switches on the Trends page).
A tag is written small and without spaces: "#Carry Minati" = "carryminati"."""
from __future__ import annotations

import math
import re
import time
import unicodedata
from pathlib import Path

from . import config as C
from . import audience, hinglish, names, niches
from .clean import has_profanity
from .platform_utils import file_lock

FRESH_DAYS, KEEP, SHORTLIST, MAX_TRENDING = 3, 60, 12, 2
MIN_CHANNELS, NEW_CHANNELS, RISING = 3, 4, 1.25
# on every Short, so they say nothing
_NOISE = frozenset("""shorts short shortsfeed shortvideo shortsvideo shortsviral ytshorts youtubeshorts youtubeshort youtube viral viralshorts viralvideo viralshort
    trending trend trendingshorts fyp foryou foryoupage explore reels reel reelsinstagram instagram tiktok subscribe like share follow video videos new edit
    status whatsappstatus ytshort""".split())
# Never on a clip, whatever the source: insults, religion, politics, sex, gambling. A second net, because hashtags only come from
# checked sources anyway. A tag is banned when it IS one of these words, or is built only from them and _JOIN words
# ("modijilive", "desibhabhi"), so therapist, sexagon and mandira pass. _ANYWHERE: long enough to be banned inside any tag.
_WORDS = """chutiya chutiye chutiyapa chutiyo chut madarchod maderchod madarjat behenchod bahenchod bahanchod bhenchod behanchod bhosdi bhosdike bhosda bhosdiwale bhosdikewale gandu harami
    haramkhor haramzada haramzade kutta kutte kutti kamina kamine kamini randi randwa rand lund lauda laude loda lode lavda lavde bsdk bkl mkc tmkc tatti saala saale saali suar fuck
    fucking bitch motherfucker asshole nigga nigger faggot retard whore slut dick pussy chinki jhaatu jhatu jhant chodu chod chakka chhakka hijra hijda bakchod bakchodi bhadwa bhadwe
    bhadva chudail gay gays homo lesbian transgender tharki caste brahmin dalit jaat
    hindu hindus muslim muslims musalman musalmaan mussalman islam allah allahuakbar hindutva mandir masjid quran kuran jaishreeram jaishriram jayshreeram jayshriram ramram ramji christian christians
    sikh sikhs jew jews jesus church hinduism religion ramadan ramdan ramzan namaz bhagwan krishna shiva mahadev harharmahadev hanuman eid diwali jihad isai
    modi modiji pmmodi narendra narendramodi bjp bijepi bhajpa congress kangres aap rahulgandhi amitshah yogi yogiji yogiadityanath kejriwal election elections politics political rajniti chunav trump
    donaldtrump palestine philistin israel ijrail gaza gaaja khalistan rss mamata pappu biden putin kashmir pakistanmurdabad hitler nazi terrorist terrorism suicide
    sex sexy sexi seks porn pornhub xxx nude nudes naked bikini boob boobs bhabhi bhabi hotgirl hotgirls onlyfans kamasutra nsfw adult 18plus nangi nanga chudai chudayi rape rapist balatkar viralmms
    kissing milf escort callgirl horny hentai nyud ashlil
    casino kaisino stake betting onlinebetting 1xbet gambling gamble satta sattamatka matka rummy rami rummycircle teenpatti tinpatti dream11 my11circle lottery laottery jackpot jua juari poker aviator bet365
    parimatch slots roulette cocaine ganja charas terabox
    चूतिया चूतिये मादरचोद मादरजात बहनचोद भेनचोद भोसड़ी भोसड़ीके गांडू हरामी हरामखोर कुत्ता कुत्ते कमीना रंडी लंड लौड़ा लौड़े झाटू छक्का हिजड़ा साला साले भड़वा
    हिंदू हिन्दू मुस्लिम मुसलमान इस्लाम अल्लाह मंदिर मन्दिर मस्जिद कुरान जयश्रीराम सिख ईसाई हिंदुत्व हनुमान मोदी मोदीजी नरेंद्र नरेंद्रमोदी बीजेपी भाजपा कांग्रेस राहुलगांधी अमितशाह योगी केजरीवाल
    चुनाव राजनीति ट्रंप फिलिस्तीन इज़राइल गाज़ा खालिस्तान पाकिस्तानमुर्दाबाद सेक्स सेक्सी पोर्न नंगी नंगा भाभी चुदाई बलात्कार न्यूड बिकिनी बूब्स अश्लील कैसीनो सट्टा सट्टामटका मटका रमी तीनपत्ती ड्रीम11 लॉटरी जुआ जैकपॉट जुआरी
    """
_JOIN = """live video videos short shorts game games gaming king kings india indian hindi desi hot girl girls ji sir pm shri sarkar government govt speech rally win wins vs fight news funny
    khana log wala wale app online plus murdabad zindabad jindabad pakistan bharat party panti pana giri and संग वीडियो लाइव सरकार जी किंग पंती मुर्दाबाद जिंदाबाद पाकिस्तान गेम"""
_ANYWHERE = re.compile(r"chutiy|madarcho|behe?ncho|bhencho|bhosdi|onlyfans|pornhub|sexyvideo|teenpatti|dream11|1xbet|narendramodi|rahulgandhi|amitshah|khalistan|hindutva|jaishr[ie]+ram")


def _plain(t: str) -> str:
    """Spelling differences of Hindi that change nothing: the dot below, and the two signs for a nasal sound."""
    return t.replace("\u093c", "").replace("\u0901", "\u0902")


def norm(tag) -> str:
    """Letters and digits only, small. Marks of Hindi vowels count as letters."""
    t = unicodedata.normalize("NFKC", str(tag or "")).lower()
    return "".join(c for c in t if unicodedata.category(c)[0] in "LNM")


_BAD = "|".join(sorted({re.escape(_plain(norm(w))) for w in _WORDS.split()}, key=len, reverse=True))
_OK = "|".join(sorted({re.escape(_plain(norm(w))) for w in _JOIN.split()}, key=len, reverse=True))
_BANNED = re.compile(f"(?:{_OK})*(?:{_BAD})(?:{_OK}|{_BAD})*")
_INDIAN = frozenset("hi ur bn ta te mr pa gu kn ml".split())
_NO_GAME = re.compile(r"just chatting|irl|talk|podcast|music|entertainment|people|blog|comedy|sleep|asmr|cooking|travel|vlog|sports?$|news|education|unknown", re.I)
_GAMING, _STREAMING = re.compile(r"gam(?:ing|er|eplay)"), re.compile(r"stream")
SETTINGS = ("game", "chat", "outside", "show")      # what the AI says the clip shows; "any" = not known yet
_FUNNY = re.compile(r"^(?:funny|comedy|lol|meme)|funny")
_FILL = frozenset(["", "live", "clips", "clip", "shorts", "short", "stream", "moments", "highlights", "game", "gameplay", "video", "fans", "edit"])


def _file(cfg, name: str):
    return Path(cfg.data_dir) / "trends" / name


# ---------------------------------------------------------------------------------- what is trending
def _of(it: dict) -> set[str]:
    text = f"{it.get('title') or ''} {it.get('description') or ''}"
    return {t for t in map(norm, [*re.findall(r"#([^\s#,.!?|]+)", text), *(it["tags"] if isinstance(it.get("tags"), list) else [])]) if 3 <= len(t) <= 30 and not t.isdigit()}


def _scores(snaps, wants, own_ids, until: float) -> dict[str, dict]:
    """{tag: {score, vph, channels, videos}} over the snapshots of the FRESH_DAYS before `until`. Per channel only its best Short
    counts, and the strongest channel does not count at all: one viral video or one busy channel cannot make a tag trend."""
    seen: dict[str, dict] = {}
    def num(v):
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0
    for ts, items in snaps:                             # oldest first: the newest row of a video stays
        if until - FRESH_DAYS * 86400 <= ts <= until:
            seen.update({i["video_id"]: i for i in items if isinstance(i, dict) and i.get("video_id")})
    best: dict[str, dict[str, float]] = {}
    count: dict[str, int] = {}
    brands: set[str] = set()
    for it in seen.values():
        cid = str(it.get("channel_id") or "")
        cid = "UC" + cid if len(cid) == 22 else cid     # early snapshots left the "UC" out
        if not it.get("is_short") or not cid or cid in own_ids or not wants(it):
            continue
        brands |= {norm(it.get("channel_title")), norm(it.get("channel_handle"))}
        rate = it.get("gain_per_hour")
        rate = max(0.0, num(rate if rate is not None else it.get("velocity")))
        for t in _of(it):
            best.setdefault(t, {})[cid] = max(rate, best.get(t, {}).get(cid, 0.0))
            count[t] = count.get(t, 0) + 1
    out = {}
    for t, per in best.items():
        logs = sorted(math.log10(1 + v) for v in per.values())
        if len(per) >= MIN_CHANNELS and sum(logs[:-1]) > 0:
            out[t] = {"tag": t, "score": round(sum(logs[:-1]), 1), "vph": round(sum(per.values())), "channels": len(per), "videos": count[t], "brand": t in brands}
    return out


def update(cfg, profile: dict, own_ids=(), now: float | None = None) -> list[dict]:
    """Work out the niche's tags of the day from the saved snapshots and store them."""
    from . import trends
    now = now or time.time()
    pack, topic, niche = niches.get(cfg, profile["niche"]), trends._topic_test(profile), profile["niche"]
    has_words = trends._profile_rx(profile) is not None
    snaps = trends.snapshots(cfg)

    def wants(it):      # a niche without topic words may only use what its own searches found
        return topic(it) and (has_words or it.get("niche") in (niche, None))
    today, before = _scores(snaps, wants, own_ids, now), _scores(snaps, wants, own_ids, now - 20 * 3600)
    listed, general = _name_parts(names.load(cfg, pack)), general_tags(pack)
    rows = []
    for t, r in today.items():
        # the name of a clip channel is its brand; streamers and games are on the name list
        if (r.pop("brand") and t not in general and not any(p in t for p, _n in listed)) or t in _NOISE or banned(t):
            continue
        old = before.get(t)
        r["rising"] = bool(before) and (r["score"] >= RISING * old["score"] if old else r["channels"] >= NEW_CHANNELS)
        rows.append(r)
    rows = sorted(rows, key=lambda r: -r["score"])[:KEEP]
    with file_lock(_file(cfg, "tags.lock")):
        d = {k: v for k, v in _saved(cfg).items() if _fresh(v, now)}
        d[niche] = {"updated": now, "tags": rows}
        C.write_json_atomic(_file(cfg, "tags.json"), d)
    return rows


def _saved(cfg) -> dict[str, dict]:
    """tags.json without anything that is not as we write it."""
    from . import trends
    d = trends._read_json(_file(cfg, "tags.json"), {})
    return {k: {"updated": float(v["updated"]), "tags": [t for t in v["tags"] if isinstance(t, dict) and isinstance(t.get("tag"), str)]}
            for k, v in (d if isinstance(d, dict) else {}).items()
            if isinstance(v, dict) and isinstance(v.get("updated"), (int, float)) and isinstance(v.get("tags"), list)}


def _fresh(entry, now: float | None = None) -> bool:
    return bool(entry) and (now or time.time()) - entry["updated"] < FRESH_DAYS * 86400


def today(cfg, niche: str) -> list[dict]:
    """The niche's trending tags, [] when the list is older than FRESH_DAYS. Without the blocked ones."""
    e = _saved(cfg).get(niche)
    block = rules(cfg)["block"]
    return [t for t in e["tags"] if t["tag"] not in block] if _fresh(e) else []


# ---------------------------------------------------------------------------------- your own switches
def rules(cfg) -> dict[str, list[str]]:
    from . import trends
    d = trends.read_kept(_file(cfg, "tag_rules.json"), lambda d: all(isinstance(d.get(k), list) for k in ("block", "always"))) or {}
    return {k: [t for t in d.get(k, []) if isinstance(t, str)] for k in ("block", "always")}


def set_rule(cfg, tag: str, action: str) -> str:
    """action = block, always or clear."""
    from . import trends
    t = norm(str(tag)[:60])
    if not 2 <= len(t) <= 30:
        raise ValueError("a tag has 2 to 30 letters or digits")
    if action not in ("block", "always", "clear"):
        raise ValueError("action must be block, always or clear")
    if action == "always" and (banned(t) or t in _NOISE):
        raise ValueError(f"#{t} is not allowed on clips")
    with file_lock(_file(cfg, "tags.lock")):
        d = {k: [x for x in v if x != t] for k, v in rules(cfg).items()}
        if action != "clear":
            d[action] = (d[action] + [t])[-100:]
        trends.write_kept(_file(cfg, "tag_rules.json"), d)
    return t


# ---------------------------------------------------------------------------------- does it fit this clip
def banned(tag) -> bool:
    """As it is written, as it sounds when it is in Hindi script, and each word of it."""
    for w in {str(tag or ""), *str(tag or "").split()}:
        t = norm(w)
        latin = norm(hinglish.romanize(t))
        for x in {_plain(t), latin, latin.replace("aa", "a").replace("ee", "i").replace("oo", "u")}:
            if x and (_BANNED.fullmatch(x) or _ANYWHERE.search(x) or has_profanity(x)):
                return True
    return False


def _shows(t: str, setting: str) -> bool:
    """#gaming is for clips with a game, #irl for clips on the move, #streamer not for stand-up and vlogs."""
    return not (_GAMING.search(t) and setting not in ("game", "any") or t.startswith("irl") and setting not in ("outside", "any") or _STREAMING.search(t) and setting == "show")


def clean(cfg, items, pack=None, setting: str = "any") -> list[str]:
    """The tags or hashtags without banned and blocked ones, asked again when a clip leaves (you may have blocked one since).
    pack: also without names on its list, for fixed hashtags that nobody checked against the clip;
    setting: what the clip shows, for #gaming and #streamer."""
    block = set(rules(cfg)["block"]) if cfg else set()
    parts = [p for p, _n in _name_parts(names.load(cfg, pack))] if cfg and pack else []
    return [h for h in items if (t := norm(h)) and t not in block and not banned(h) and not any(p in t for p in parts)
            and _shows(t, setting)]


def general_tags(pack) -> set[str]:
    return {norm(t) for t in [*pack.get("seo", "general_tags", []), pack.get("ai", "regional_hashtag") or ""]} - {""}


def _name_parts(known: dict) -> list[tuple[str, str]]:
    """[(as in a tag, name)], the longest first. An everyday name ("speed") is a part too, but only at the start of a tag."""
    return sorted({(norm(s), n) for n, e in known.items() for s in [n, *e["spellings"], *e["short"]] if len(norm(s)) > 2}, key=lambda x: -len(x[0]))


class Fit:
    """What may stand on one clip. words = what is said (in the clip, or in the whole window before it is cut); about = the
    names and games the clip itself shows or names; setting = one of SETTINGS. The stream's title proves nothing."""

    def __init__(self, ctx: dict, known: dict, pack, words, about, theme: str = "", humor: float | None = None, setting: str = "any"):
        self.setting = setting
        self.languages = [("english", "en"), ("hinglish", "hi"), *((v.lower(), k) for k, v in audience.LANGS.items())]
        self.about, self.general, self.blocked = set(about), general_tags(pack), set()
        self.lang = speech_lang({**ctx, "words": words}) if words else ""            # nobody speaks: no language tag
        self.indian = bool({self.lang, (ctx.get("lang") or "").lower()} & _INDIAN)
        self.funny = not theme or theme in ("funny", "fail", "npc", "chaos") or (humor or 0) >= 6
        self.listed, self.shown = _name_parts(known), set(map(norm, about))
        self.short = {(norm(s), n) for n, e in known.items() for s in e["short"]}
        text = " ".join(w[0] for w in words)
        ws = [norm(hinglish.romanize(w)) for w in text.split()] + ["|"] + [norm(w) for w in text.split()]
        self.said = {"".join(ws[i:i + n]) for n in (1, 2, 3) for i in range(len(ws)) if all(ws[i:i + n])}

    def _fits(self, t: str) -> bool:
        return _shows(t, self.setting) and (self.funny or not _FUNNY.search(t))

    def why(self, tag: str) -> str:
        """The reason this tag is true for the clip, '' when it is not."""
        t = norm(tag)
        if not t or t in _NOISE or t in self.blocked or banned(tag):
            return ""
        for p, n in self.listed:            # a listed name anywhere in the tag must be somebody this clip is about
            if (t.startswith(p) if (p, n) in self.short else p in t):
                rest = t.replace(p, "", 1)
                return "name" if n in self.about and self._fits(rest) and (rest in _FILL or rest in self.general or self.why(rest)) else ""
        for name, code in self.languages:
            if t.startswith(name):
                rest = t[len(name):]
                return "language" if code == self.lang and self._fits(rest) and (rest in _FILL or rest in self.general) else ""
        if not self._fits(t) or (t.startswith("indian") and not self.indian):       # IShowSpeed is no "indian gaming"
            return ""
        return "general" if t in self.general else "game" if t in self.shown else "said" if len(t) > 2 and t in self.said else ""


def about_window(ctx: dict, known: dict) -> list[str]:
    """Before the AI has named anybody: the streamer and every listed name that is written or said in the window."""
    text = f"{names._title_text(ctx)} {names._said(ctx)}"
    return [*names.maybe_streamer(ctx, known), *(n for n, e in known.items() if niches.phrase_rx([*e["spellings"], *e["heard"], *e["short"]]).search(text))]


def shortlist(cfg, ctx: dict, known: dict, pack) -> list[str]:
    """Today's tags that could be true for this window, for the AI to choose from."""
    fit, used = Fit(ctx, known, pack, ctx.get("words") or [], about_window(ctx, known)), set(map(norm, ctx.get("recent_hashtags") or []))
    return [t["tag"] for t in today(cfg, pack.id) if fit.why(t["tag"]) and not (t["tag"] in used and t["tag"] in fit.general)][:SHORTLIST]


def speech_lang(ctx: dict) -> str:
    """The language spoken: a stream marked Hindi or English is judged by its words."""
    said = " ".join(w[0] for w in ctx.get("words") or [])
    lang = (ctx.get("lang") or "en").lower()
    return lang if lang not in ("en", "hi") or not said else "hi" if hinglish.language(said) != "english" else "en"


def _category(ctx: dict) -> str:
    """The game in the stream's category while it is live. A past stream has one category for all its hours, so that proves nothing."""
    game = str(ctx.get("game") or "").strip()
    return "" if str(ctx.get("key") or "").startswith("vod-") or not game or _NO_GAME.search(game) or norm(game) == "gaming" else game


def fit_for(cfg, ctx: dict, known: dict, pack, d: dict) -> Fit:
    """The check for one cut. d = {start, end, theme, humor, setting}. A listed name must be said in the cut and the AI must say it
    is about them ("one among us" is no game); a game may also be seen there by the AI, or be the category while a game is shown."""
    words = [w for w in ctx.get("words") or [] if d["start"] <= w[1] <= d["end"]]
    subs, said = ctx.get("subjects") or [], " ".join(w[0] for w in words)
    there, out = {s["name"] for s in subs if s["in_clip"]}, {s["name"] for s in subs if s.get("absent")}
    games = [s["name"] for s in subs if s["kind"] == "game" and s["in_clip"]]
    live = _category(ctx) if d.get("setting") in ("game", None) or d["setting"] not in SETTINGS else ""
    here = names.lookup(live, known) or live
    spoken = [n for n, e in known.items() if n in there and (niches.phrase_rx([*e["spellings"], *e["heard"]]).search(said)
                                                             or names._nearly_said(n, e, str(ctx.get("stream_title") or ""), said))]
    setting = d.get("setting") if d.get("setting") in SETTINGS else "game" if games or live else "show" if str(ctx.get("key") or "").startswith("vod-") else "chat"
    about = [*names.maybe_streamer(ctx, known), *(n for n in [*spoken, *games, *([here] if here and not games else [])] if n not in out)]
    fit = Fit(ctx, known, pack, words, about, d.get("theme") or "", d.get("humor"), setting)
    fit.blocked, seo = set(rules(cfg)["block"]), ctx.get("seo") or {}
    fit.keyword = bool({norm(x) for x in [seo.get("keyword"), *seo.get("aliases", [])]} & (fit.said | fit.shown))
    return fit


def choose(cfg, ctx: dict, pack, fit: Fit, picked, extra) -> tuple[list[str], list[str]]:
    """(hashtags, the trending ones among them) for a clip, up to 5 with #shorts at the end. Only from checked sources: the
    keyword of the niche, the streamer, the names and games in the clip, trending tags the AI picked (at most two), yours, and
    the niche's fixed ones. A free word of the AI is none, and no fitting tag means fewer tags."""
    rule, trending = rules(cfg), [t["tag"] for t in today(cfg, pack.id)]
    used = [norm(t) for t in ctx.get("recent_hashtags") or []]
    me = {norm(n) for n in names.maybe_streamer(ctx, names.load(cfg, pack))}

    def tag(name):      # keeps the capitals: #CarryMinati
        t = re.sub(r"[^A-Za-z0-9]", "", str(name))
        return f"#{t}" if t and not banned(name) else ""
    seo = ctx.get("seo") or {}
    inside = [n for n in dict.fromkeys([*(s["name"] for s in ctx.get("subjects") or []), *fit.about]) if n in fit.about and norm(n) not in me]
    base = [*(seo.get("hashtags", [])[:1 if inside else 2] if fit.keyword else []), "" if ctx.get("platform") == "tiktok" else tag(ctx["display_name"]), *(tag(n) for n in inside[:1])]
    picks = [t for t in dict.fromkeys(map(norm, picked if isinstance(picked, list) else [])) if t in trending and fit.why(t) and not (t in used and t in fit.general)]
    always = [t for t in rule["always"] if fit.why(t)]
    own = [h for h in (extra if isinstance(extra, list) else []) if fit.why(h) in ("name", "general", "game", "language")]
    out: list[str] = []

    def add(items, upto):
        for h in items:
            t = norm(h)
            if t and len(out) < upto and t not in fit.blocked and t != "shorts" and t not in map(norm, out):
                out.append("#" + "".join(c for c in unicodedata.normalize("NFKC", str(h)) if unicodedata.category(c)[0] in "LNM"))
    add(base, 3)
    n = len(out)
    add([p for p in picks if p not in map(norm, out)][:MAX_TRENDING], 4)
    trend = [norm(h) for h in out[n:]]
    add(always, 4)
    add([h for h in own if norm(h) not in used or norm(h) not in fit.general], 4)
    general = [t for t in map(norm, pack.get("seo", "general_tags", [])) if fit.why(t)]
    add(sorted(general, key=lambda t: -used.index(t) if t in used else -len(used) - 1), 3)       # the one not used for longest
    return [*out, "#shorts"], trend


# ---------------------------------------------------------------------------------- the page
def view(cfg) -> dict:
    """For Settings > Trends: {"niches": {niche: {"updated", "tags": [...], where each tag may be used}}, "block", "always"}."""
    out = {}
    for niche, e in _saved(cfg).items():
        if not niches.exists(cfg, niche):
            continue
        pack = niches.get(cfg, niche)
        listed, general = _name_parts(names.load(cfg, pack)), general_tags(pack)

        def use(t):
            who = next((n for p, n in listed if p in t), "")
            return f"Only on clips about {who}" if who else "On gaming clips" if t in general and _GAMING.search(t) else "On clips of live streams" if t in general and _STREAMING.search(t) else "On any clip" if t in general and not _FUNNY.search(t) else \
                "On funny clips" if t in general else "Only when somebody says it in the clip"
        out[niche] = {"updated": e.get("updated"), "fresh": _fresh(e), "tags": [{**t, "use": use(t["tag"])} for t in (e.get("tags") or [])]}
    return {"niches": out, **rules(cfg)}
