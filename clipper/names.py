"""Who and what a clip is about: the name list, misheard names, and the subjects the AI reports.

The list is the niche pack's [names] table plus data/names.json (your own entries and names learned from stream titles
and trend data; an entry there replaces the pack's, field by field). One entry:

    kind        streamer | creator | show | game
    spellings   how people write it; safe to recognise anywhere            ("sourav joshi", "सौरव जोशी")
    heard       how speech recognition gets it wrong (sound-alikes, never jokes); only trusted when the stream or clip is about that name
    short       everyday name, enough in a title but too common to search or to give a handle   ("carry")
    short_heard how speech recognition gets the everyday name wrong ("kerry"): proves nothing, only corrected when the clip is about them
    clues       words that only come up with this show; with one of them a misheard form in the stream title counts   ("salman")
    handle, channel_id   the YouTube channel. A handle counts only together with the channel id it was read from.
    mention     false = never write @handle; off = true hides an entry of the pack

A wrong name is worse than none: a name nobody wrote or said in the stream is never forced into a title or mentioned."""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from . import config as C
from . import audience
from .hinglish import DEVANAGARI, romanize
from .niches import NAME_KINDS, NAME_LISTS, phrase_rx
from .platform_utils import file_lock

log = logging.getLogger("clipper.names")
MAX_LEARNED = 300
RELATIONS = ("parody of", "reacting to", "talking about", "playing with", "versus", "playing", "stream theme")
ABOUT = RELATIONS[:5]           # the relations that belong in the title
_FIELDS = ("kind", *NAME_LISTS, "handle", "channel_id", "mention", "off", "source", "added")


def _file(cfg) -> Path:
    return Path(cfg.data_dir) / "names.json"


def _saved(cfg) -> dict:
    try:
        d = json.loads(_file(cfg).read_text(encoding="utf-8"))
        return {str(k): v for k, v in d.items() if isinstance(v, dict) and all(isinstance(v.get(x) or [], list) for x in (*NAME_LISTS, "short_heard", "audience"))}
    except (OSError, ValueError, AttributeError):
        return {}


def same_name(name: str, entries) -> str:
    """The key of `entries` that is this name in other capitals or spacing, else the name itself."""
    def flat(n):
        return re.sub(r"[\s_-]", "", n).lower()
    return next((n for n in entries if flat(n) == flat(name)), name)


# known to every audience: a streamer who meets or plays with this creator has an event. A pack or the user can change the entry
EVERYWHERE = {"MrBeast": {"kind": "creator", "spellings": ["mrbeast", "mr beast"], "heard": ["mister beast"], "handle": "MrBeast", "channel_id": "UCX6OQ3DkcsbYNE6H8uQQuVA"}}


def load(cfg, pack) -> dict[str, dict]:
    """{correct name: entry} for this niche, every entry complete."""
    raw = {n: dict(e) for n, e in {**EVERYWHERE, **pack.sec("names")}.items()}
    here = audience.key(cfg)
    for n, e in _saved(cfg).items():
        if here not in (e.get("audience") or [audience.DEFAULT]):       # learned or changed for other viewers
            continue
        n = same_name(n, raw)
        raw[n] = {**raw.get(n, {}), **e}
    out = {}
    for n, e in raw.items():
        if e.get("off"):
            continue
        d = {k: [str(x) for x in e.get(k) or []] if isinstance(e.get(k) or [], list) else [] for k in NAME_LISTS}
        d["spellings"] = d["spellings"] or [n]
        d["short_heard"] = [str(x) for x in e.get("short_heard") or []]
        kind = e.get("kind")
        out[n] = {**d, "kind": kind if kind in NAME_KINDS else "creator", "mention": e.get("mention") is not False,
                  "handle": str(e.get("handle") or "").lstrip("@"), "channel_id": str(e.get("channel_id") or ""),
                  "lang": str(e.get("lang") or "")}
    return out


def save(cfg, name: str, **fields) -> None:
    """Add or change one entry of data/names.json: the given fields replace the old ones, and off=True forgets the rest."""
    with file_lock(Path(cfg.data_dir) / "names.lock"):
        d, f = _saved(cfg), _file(cfg)
        if not d and f.is_file() and f.stat().st_size > 4:      # damaged: the corrections made by hand stay readable next to it
            C.replace_file(f, f.with_name("names.json.damaged"))
        name = same_name(name, d)
        old = d.get(name, {})
        d[name] = {**({} if fields.get("off") else old), **{k: v for k, v in fields.items() if k in _FIELDS},
                   "audience": sorted({*(old.get("audience") or ([audience.DEFAULT] if old else [])), audience.key(cfg)})}
        C.write_json_atomic(_file(cfg), d)


def learn(cfg, pack, name: str, kind: str, source: str) -> bool:
    """Remember a new creator or show: a full name of two words or more that nothing on the list covers. Single words and
    games are left out ("Horror"), and a name you took off the list never comes back."""
    name = " ".join(re.sub("[@＠]", " ", str(name)).split())
    saved, known = _saved(cfg), load(cfg, pack)
    if (kind not in ("streamer", "creator", "show") or not 5 <= len(name) <= 40 or not re.search(r"[^\W\d_]\S*\s+[^\W\d_]", name)
            or any(phrase_rx([n]).fullmatch(name) for n in saved) or any(phrase_rx([n, *e["spellings"]]).search(name) for n, e in known.items())
            or lookup(name, known) or sum(1 for e in saved.values() if e.get("source")) >= MAX_LEARNED):
        return False
    save(cfg, name, kind=kind, source=source, added=time.strftime("%Y-%m-%d"))
    log.info("new name %r (%s)", name, source)
    return True


_PEOPLE = ("streamer", "creator")
_AROUND = frozenset("game games gameplay gaming vlog vlogs video videos live stream parody channel official show yt".split())


def _kind_fits(kind, e: dict) -> bool:
    return (kind not in NAME_KINDS and e["kind"] in _PEOPLE) or kind == e["kind"] or (kind in _PEOPLE and e["kind"] in _PEOPLE)


def lookup(name: str, names: dict, kind: str = "") -> str | None:
    """The correct name for what somebody wrote: a spelling, a misheard form of the same kind ("Big Boss" the game is not the
    show), or a spelling with only words like "game" around it. Everyday names are not enough here."""
    name = name.strip()
    for n, e in names.items():
        if phrase_rx(e["spellings"]).fullmatch(name) or (_kind_fits(kind, e) and phrase_rx([n, *e["heard"]]).fullmatch(name)):
            return n
    for n, e in names.items():
        m = phrase_rx(e["spellings"]).search(name)
        if m and all(w in _AROUND for w in re.findall(r"[^\W_]+", (name[:m.start()] + " " + name[m.end():]).lower())):
            return n
    return None


def exact(name: str, names: dict) -> str | None:
    """The entry that already has this name or spelling."""
    return next((n for n, e in names.items() if phrase_rx([n, *e["spellings"]]).fullmatch(name.strip())), None)


def _own_handle(ctx: dict, h: str) -> bool:
    from .sources import _safe
    return bool(h) and str(ctx.get("handle") or "").lower() in (h.lower(), _safe(h))


def streamer(ctx: dict, names: dict) -> str | None:
    """The list's name for the streamer of this clip, by full name or by their YouTube handle."""
    for n, e in names.items():
        rx = phrase_rx(e["spellings"])
        if e["kind"] in _PEOPLE and (any(rx.fullmatch(str(ctx.get(k) or "").strip("@ ")) for k in ("display_name", "handle"))
                                     or (ctx.get("platform") == "youtube" and _own_handle(ctx, e["handle"]))):
            return n
    return None


def maybe_streamer(ctx: dict, names: dict) -> list[str]:
    """Everybody the streamer could be, everyday names included. Good for leaving names out, never for a handle."""
    who = [str(ctx.get(k) or "").strip("@ ") for k in ("display_name", "handle")]
    me = streamer(ctx, names)
    return [n for n, e in names.items() if n == me or (e["kind"] in _PEOPLE and any(
        phrase_rx([n, *e["short"]]).fullmatch(w) or phrase_rx(e["spellings"]).search(w) for w in who))]


def _title_text(ctx: dict) -> str:
    return f"{ctx.get('stream_title') or ''} {ctx.get('game') or ''}"


def in_stream_title(ctx: dict, names: dict) -> list[str]:
    """Names in the stream's own title and category, without the streamer. "BIG BOSS" is the show only when the title or
    the clip also has the right spelling or another clue."""
    me, text = maybe_streamer(ctx, names), _title_text(ctx)
    return [n for n, e in names.items() if n not in me and (phrase_rx(e["spellings"]).search(text) or (
        e.get("clues") and phrase_rx(e["heard"]).search(text) and phrase_rx([*e["spellings"], *e["clues"]]).search(f"{text} {_said(ctx)}")))]


def _said(ctx: dict) -> str:
    chat = [" ".join([*(r.get("samples") or []), *(str(t) for t, _n in r.get("top") or [])]) for r in ctx.get("timeline") or []]
    return " ".join([*(w[0] for w in ctx.get("words") or []), *chat])


def _sound(word: str) -> str:
    """Sourav, Sorab and Saurabh sound alike: b, v and w are one, vowels and h do not count."""
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouyh]", "", word.replace("v", "b").replace("w", "b").replace("c", "k").replace("z", "j")))


def _nearly_said(name: str, e: dict, title: str, said: str) -> bool:
    """Speech recognition got a person's first name wrong, but the surname agrees: next to it ("sorab joshi"), or in the
    stream title ("sourav bhai"). Only for "first last" names; "gaming" is no surname."""
    def latin(text):
        return [romanize(w) for w in re.findall(r"[a-z\u0900-\u097F]+", text.lower())]
    parts, heard = latin(name), latin(said)
    if e["kind"] not in _PEOPLE or len(parts) != 2 or parts[1] in _AROUND or len(_sound(parts[0])) < 2:
        return False
    near = [i for i, w in enumerate(heard) if _sound(w) == _sound(parts[0])]
    return bool(near) and (parts[1] in latin(title) or any(heard[i + 1:i + 2] == [parts[1]] for i in near))


def subjects(raw, ctx: dict, names: dict) -> list[dict]:
    """The AI's subjects, checked: [{name, kind, relation, in_clip, sure}].
    sure = the full name is in the stream title, or on the list, in this clip and really written or said there (or nearly,
    see _nearly_said). An everyday word ("speed", or "samay" for time) proves nothing.
    Names from the stream title the AI left out are added as stream theme."""
    said, title, themes, out = _said(ctx), _title_text(ctx), in_stream_title(ctx, names), []
    me = maybe_streamer(ctx, names)
    mine = phrase_rx([str(ctx.get("display_name") or "").strip("@ "), *(x for n in me for x in [n, *names[n]["spellings"], *names[n]["short"]])])
    for r in raw if isinstance(raw, list) else []:
        given = " ".join(re.sub("[@＠]", "", str(r.get("name") or "")).split())[:60] if isinstance(r, dict) and isinstance(r.get("name"), str) else ""
        if not given or mine.fullmatch(given):
            continue
        raw_kind = str(r.get("kind") or "").strip().lower()
        n = lookup(given, names, raw_kind) or next(
            (n for n, e in names.items() if _kind_fits(raw_kind, e) and phrase_rx(e["short"]).fullmatch(given)
             and phrase_rx(e["spellings"]).search(f"{title} {said}")), None)
        if n in me or any(s["name"] == (n or given) for s in out):
            continue
        rel = str(r.get("relation") or "").strip().lower()
        rel = rel if rel in RELATIONS else "talking about"
        in_clip = r.get("in_clip") is True and rel != "stream theme"
        e = names.get(n) or {"spellings": [given], "heard": [], "short": [], "kind": raw_kind if raw_kind in NAME_KINDS else "creator"}
        rx = phrase_rx(e["spellings"] + e["heard"])
        written = phrase_rx(e["spellings"]) if e.get("clues") and n not in themes and not _kind_fits(raw_kind, e) else rx         # "Big Boss fight": the AI has to see the show in it, not a game
        out.append({"name": n or given, "kind": e["kind"], "relation": rel, "in_clip": in_clip, **({} if in_clip else {"absent": True}),      # the AI says so
                    "sure": bool(written.search(title) or (n and in_clip and (rx.search(said) or _nearly_said(n, e, title, said))))})
    for n in themes:
        if all(s["name"] != n for s in out):
            out.append({"name": n, "kind": names[n]["kind"], "relation": "stream theme", "in_clip": False, "sure": True})
    return out[:6]


def main_subject(subs: list[dict]) -> dict | None:
    """The one the title has to name, if there is one."""
    return next((s for s in subs if s["sure"] and s["in_clip"] and s["relation"] in ABOUT), None)


def has_name(text: str, name: str, names: dict) -> bool:
    e = names.get(name) or {}
    return bool(phrase_rx([name, *e.get("spellings", []), *e.get("short", [])]).search(text or ""))


def everyday(name: str, e: dict) -> str:
    """The part of the name people use: Carry, Speed, Fleet, MortaL. The whole name when the everyday one is another word."""
    at = next(((i, len(s)) for s in e.get("short") or [] if (i := name.lower().find(s.lower())) >= 0), None)
    return name[at[0]:sum(at)] if at else name


def names_streamer(text: str, ctx: dict, names: dict) -> bool:
    """Does the text name the streamer, by full or everyday name? Of somebody who is not on the list a part of the name is enough:
    "Kai" for KaiCenat. True as well for a text in Hindi script when no Hindi spelling is known."""
    who, name = maybe_streamer(ctx, names), str(ctx.get("display_name") or "").strip("@ ")
    if not name or any(has_name(text, n, names) for n in who) or has_name(text, name, {}):
        return True
    if DEVANAGARI.search(text):
        return not any(DEVANAGARI.search(x) for n in who for x in [*names[n]["spellings"], *names[n]["short"]])
    parts = {p.lower() for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", name) if len(p) > 2} - _AROUND - {"the"}
    return not who and any(w in parts or len(w) > 2 and w != "the" and name.lower().startswith(w) for w in re.findall(r"[a-z]+", text.lower()))


def called(ctx: dict, names: dict) -> str:
    """What people call the streamer of this clip."""
    n = streamer(ctx, names)
    return everyday(n, names[n]) if n else str(ctx.get("display_name") or "").strip("@ ")


def _misheard(n: str, names: dict) -> list[tuple[str, str]]:
    """[(heard, what it should be)], full names first: "kerry minaj" before "kerry"."""
    e = names.get(n) or {}
    return [*((h, n) for h in e.get("heard") or []), *((h, everyday(n, e)) for h in e.get("short_heard") or [])]


def fix_text(text: str, about, names: dict) -> str:
    """Misheard forms of the names in `about` -> the correct spelling."""
    for n in about:
        for h, right in _misheard(n, names):
            text = phrase_rx([h]).sub(right, text)
    return text


def in_hindi(text: str, about, names: dict) -> str:
    """The names in `about` in Devanagari, where the list has that spelling: for titles in Hindi script."""
    for keys in ("spellings", "short"):
        for n in about:
            e = names.get(n) or {}
            hindi = next((x for x in e.get(keys, []) if DEVANAGARI.search(x)), None)
            if hindi:
                text = phrase_rx(x for x in e[keys] if not DEVANAGARI.search(x)).sub(hindi, text)
    return text


_EDGE = re.compile(r"^([^\w\u0900-\u097F]*)(.*?)((?:['’]s)?[^\w\u0900-\u097F]*)$", re.S | re.I)


def fix_words(words, about, names: dict) -> list:
    """fix_text for timed caption words [(text, start, end)]; the new words share the time of the old ones."""
    words = list(words or [])
    for n in about:
        for h, right in _misheard(n, names):
            want, k, i = h.lower().split(), len(h.split()), 0
            while i + k <= len(words):
                part = words[i:i + k]
                if [_EDGE.match(w[0])[2].lower() for w in part] != want:
                    i += 1
                    continue
                new = right.split()
                new[0] = _EDGE.match(part[0][0])[1] + new[0]
                new[-1] += _EDGE.match(part[-1][0])[3]
                s, e = part[0][1], part[-1][2]
                step = (e - s) / len(new)
                times = [(w[1], w[2]) for w in part] if len(new) == k else [(s + j * step, s + (j + 1) * step) for j in range(len(new))]
                words[i:i + k] = [(t, a, b) for t, (a, b) in zip(new, times)]
                i += len(new)
    return words


def streamer_handle(cfg, ctx: dict, names: dict) -> str:
    """The streamer's YouTube @handle from the watched channel's own link, else from the list, else ''."""
    if ctx.get("platform") == "youtube":
        for u in [ctx.get("url") or "", *(getattr(cfg, "streams", None) or [])]:
            m = re.search(r"youtube\.com/@([A-Za-z0-9._-]{3,60})", u, re.I)
            if m and _own_handle(ctx, m[1]):
                return m[1]
    h = handle(streamer(ctx, names), names)
    return h if ctx.get("platform") != "youtube" or _own_handle(ctx, h) else ""      # another channel with the same name


def handle(name: str | None, names: dict) -> str:
    e = names.get(name or "") or {}
    return e["handle"] if e.get("handle") and e.get("channel_id") else ""


def named(subs: list[dict]) -> tuple[list[dict], list[str]]:
    """Who the description names besides the streamer, two at most and nobody twice: (people the clip is about, themes).
    What the stream itself is about always keeps one of the two places."""
    sure = [s for s in subs if s["sure"]]
    people = [s for s in sure if s["in_clip"] and s["relation"] in ABOUT and s["kind"] in _PEOPLE]
    people = people[:1 if any(not s["in_clip"] for s in sure) else 2]
    rest = sorted((s for s in sure if s not in people), key=lambda s: s["in_clip"])
    return people, [s["name"] for s in rest][:2 - len(people)]


def unproven(text: str, ctx: dict, names: dict) -> list[str]:
    """People and shows of the list that `text` names although nobody wrote or said them in the stream. An everyday name is
    enough here when the AI also reports the person in this clip. Games are left out: they are on the screen."""
    me, seen = maybe_streamer(ctx, names), f"{_title_text(ctx)} {_said(ctx)}"
    there = [s["name"] for s in ctx.get("subjects") or [] if s["in_clip"]]
    return [n for n, e in names.items() if e["kind"] != "game" and n not in me and phrase_rx(e["spellings"]).search(text or "")
            and not phrase_rx([*e["spellings"], *e["heard"], *(e["short"] if n in there else [])]).search(seen)
            and not _nearly_said(n, e, _title_text(ctx), _said(ctx))]


def credits(cfg, ctx: dict, subs: list[dict], names: dict, label: str = "Streamer") -> list[str]:
    """The lines under the description: the streamer, then at most two people the clip is really about."""
    on = bool(getattr(cfg.youtube, "mention_channels", True))

    def who(off, plain, at):
        return "@" + at if at and on and not any(names[n]["mention"] is False for n in off if n in names) else re.sub("[@＠]", "", plain)
    # an import names its creator without an @: on YouTube that name can be somebody else
    out = [ctx["credit"]] if ctx.get("credit") else [f"{label}: {who(maybe_streamer(ctx, names), ctx.get('display_name') or '', streamer_handle(cfg, ctx, names))}"]
    for s in named(subs)[0]:
        out.append(f"{'Parody of' if s['relation'] == 'parody of' else 'Mentioned'}: {who([s['name']], s['name'], handle(s['name'], names))}")
    return out


def check_handles(cfg, packs, lookup_channels) -> int:
    """Fill in the handle of every listed channel id that has none yet. lookup_channels(ids) -> {id: {"handle": ...}} is the
    trend radar's channels.list call (1 unit per 50)."""
    todo = {e["channel_id"]: n for p in packs for n, e in load(cfg, p).items() if e["channel_id"] and not e["handle"]}
    got = lookup_channels(list(todo)) if todo else {}
    for cid, n in todo.items():
        h = str((got.get(cid) or {}).get("handle") or "").lstrip("@")
        if h:
            save(cfg, n, handle=h, channel_id=cid)
    return len(got)
