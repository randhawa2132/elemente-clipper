"""What our own posts brought, and what follows from it (BRIEF 46 to 47d).

read()        public views and likes of every post at fixed ages, one cheap call for 50 videos
facts()       what was known about a clip when it was posted, kept with the post
hot(), follows()   clips that go out ahead of the others: a big streamer at an event, or more of a clip that is doing well
Choice        the score made from these results. It did not beat the old one on old clips, so it only counts with youtube.new_choice,
              which levels.py switches on after a passed exam
turn(), layouts()  full screen against 40/60, by turns
view()        all of it for the page (growth_page.py)
Nothing here may stop a post: callers get an empty answer when something is wrong."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import statistics
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

from . import audience, check, levels, series, trends

log = logging.getLogger("clipper.growth")
HOUR, DAY = 3600.0, 86400.0
AGES = {3: 4.5, 6: 8, 12: 16, 24: 30, 48: 60, 168: 192}      # hours: a reading counts for this age until that age. Missed = no number
LATE = 0                    # the only reading of a post that was older than all of them
NOW = -1                    # the newest number of a post: for the record, the goal, runaway hits and what is usual now, never to compare two posts at one age
YOUNG, HOURLY, DAILY, TOP = 72 * HOUR, 3000.0, 23.5 * HOUR, 10      # read again every hour under 72 hours, else once a day: the posts of 30 days and the 10 best ever
KEEP_S = 30 * DAY           # YouTube lets nobody keep public numbers longer; read again after that
READ_S = 1200.0
BIG = 1000                  # views of a winner
GOAL = 1.2
FIXED = 1798601981.0        # 30 December 2026, 03:39:41 UTC: clips made before begin with a frozen picture and are never compared with later ones
EXAM = 60                   # the new score is tested after every 60 clean clips with a result, each time on clips the tests before did not have
MOMENTS = {"challenge": "a challenge", "letters": "letters collected", "power": "a power-up", "miss": "a near miss", "plain": "plain play"}
GROUP_N = 4                 # a streamer, theme or length is named from so many posts on: a hint for the plan, nothing is decided with it
RULE_N = 15                 # nothing is compared or decided with fewer clips
GUARD = {"watched": 0.9, "likes": 0.7}      # what may not get worse than this share when views rise: how much people watch, likes per 100 views
LIKED = 50                  # likes on each side before their share says anything
HOT_S, STALE_S, SLOWER = 2 * HOUR, 6 * HOUR, 0.92      # each hour a clip waits costs 8% of its rank, at most half
WIN_X, WIN_N, WIN_VIEWS, FOLLOW_S = 5, 8, 200, 36 * HOUR
RUN_X, RUN_S, RUN_N, RUN_LOW = 20, 14 * DAY, 10, 2   # a runaway hit: times the usual clip, how long it counts, and the newer clips under RUN_LOW times that end it
STRONG = 7.0                # score that lets a live moment out after 6 hours
LIVELY = 30.0               # check.clip's "moves" of a lively opening: the middle of 28 real talking clips (31 December), so about half have it
FACE = 0.2                  # height of the face in the picture, from which a full screen is filled by it


def _json(s) -> dict:
    try:
        d = json.loads(s or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


# ---------------------------------------------------------------- reading
def _posts(store, since: float = 0.0) -> list[dict]:
    return [dict(r) for r in store._run("SELECT clip_id, account_id, remote_id, posted_wall, features FROM posts WHERE platform='youtube' AND status='posted' "
                                        "AND COALESCE(remote_id,'')!='' AND posted_wall>? ORDER BY posted_wall", (since,), "all")]


def due(store, now: float) -> list[tuple[dict, int]]:
    """[(post, age)] to ask YouTube for; age NOW = no fixed age is due, only the newest number."""
    have, last = defaultdict(set), {}
    for r in store._run("SELECT video_id, age, read_wall FROM results", (), "all"):
        have[r["video_id"]].add(r["age"])
        if r["age"] == NOW:
            last[r["video_id"]] = r["read_wall"]
    top = {r["video_id"] for r in store._run("SELECT video_id FROM results WHERE views IS NOT NULL GROUP BY video_id ORDER BY MAX(views) DESC LIMIT ?", (TOP,), "all")}
    out = []
    for p in _posts(store):
        old = (now - p["posted_wall"]) / HOUR
        age = next((a for a, end in AGES.items() if a <= old < end), LATE if old >= max(AGES.values()) and not have[p["remote_id"]] & {48, 168} else None)
        if age is not None and age not in have[p["remote_id"]]:
            out.append((p, age))
        elif (old * HOUR < 30 * DAY or p["remote_id"] in top) and now - last.get(p["remote_id"], 0) >= (HOURLY if old * HOUR < YOUNG else DAILY):
            out.append((p, NOW))
    return out


def _gone(store, p: dict, missing: bool, now: float) -> None:
    """Keep since when YouTube no longer shows a post. Only a second answer without it, 10 minutes later or more, makes it certain ("n": 2)."""
    f = _json(p["features"])
    was = f.get("gone")
    if not f or not (missing or was) or missing and was and (was["n"] > 1 or now - was["since"] < 600):
        return
    f["gone"] = {"since": was["since"] if was else now, "n": 2 if was else 1} if missing else None
    store._run("UPDATE posts SET features=? WHERE clip_id=? AND account_id=?", (json.dumps(f, ensure_ascii=False), p["clip_id"], p["account_id"]))


def _shut(rule, here: str) -> str:
    """YouTube shows a post not in the viewers' own country, or in many countries not. We never set such a rule, so somebody claimed it."""
    no, only = [(rule or {}).get(k) for k in ("blocked", "allowed")]
    return f"{len(no)} countries" if no and (len(no) >= 10 or here in no) else "most countries" if only is not None and (not only or here and here not in only) else ""


def _blocked(store, p: dict, shut: str) -> None:
    """Keep where YouTube blocks a post."""
    f = _json((store.get_post(p["clip_id"], p["account_id"]) or {}).get("features"))
    if f and f.get("blocked", "") != shut:
        store._run("UPDATE posts SET features=? WHERE clip_id=? AND account_id=?", (json.dumps({**f, "blocked": shut}, ensure_ascii=False), p["clip_id"], p["account_id"]))


def gone(store, since: float, seen: bool = False) -> list[str]:
    """Video ids that vanished from YouTube after `since`. seen = only those whose views were read before, so it happened lately."""
    return [r["remote_id"] for r in store._run("SELECT remote_id FROM posts p WHERE json_extract(features,'$.gone.n')>1 AND json_extract(features,'$.gone.mine') IS NULL AND json_extract(features,'$.gone.since')>?" + (
        " AND EXISTS(SELECT 1 FROM results r WHERE r.video_id=p.remote_id AND r.views IS NOT NULL)" if seen else ""), (since,), "all")]


def deleted_by_user(store) -> None:
    """The user deleted the videos that are gone, so nobody is told about them any more."""
    store._run("UPDATE posts SET features=json_set(features,'$.gone.mine',1) WHERE json_extract(features,'$.gone.n')>1")


def read(cfg, store, now: float | None = None) -> int:
    """Store the readings that are due. Returns how many."""
    now = now or time.time()
    store._run("DELETE FROM results WHERE read_wall<?", (now - KEEP_S,))
    key, rows, n = trends.api_key(cfg), due(store, now), 0
    asked = {p["remote_id"] for p, _a in rows}
    rows += [(p, None) for p in _posts(store) if p["remote_id"] not in asked and (g := _json(p["features"]).get("gone")) and g["n"] == 1 and now - g["since"] >= 600]
    if not key or not rows:
        return 0
    here = audience.current(cfg)["country"]
    # asked along when there is room, so that one video that is gone can be told from an empty answer: the ones that were there most lately
    known = [r["video_id"] for r in store._run("SELECT video_id FROM results WHERE views IS NOT NULL GROUP BY video_id ORDER BY MAX(read_wall) DESC, MAX(views) DESC LIMIT 60", (), "all")]
    bud = trends.Budget(cfg, "results")
    for i in range(0, len(rows), 50):
        part = rows[i:i + 50]
        ids = [p["remote_id"] for p, _a in part]
        ids += [v for v in known if v not in ids][:max(0, min(3, 50 - len(ids)))]
        try:
            d = bud.api(key, "videos", {"part": "statistics,contentDetails", "id": ",".join(ids), "maxResults": 50}, 1)
        except (trends.BudgetExceeded, trends.ApiError) as e:
            log.info("views not read now: %s", trends.mask_key(e, key)[:150])
            break
        if not {x.get("id") for x in d.get("items") or []} & {*ids}:       # an answer without any of them is no real answer: a video is missing only next to others that are there
            break
        got = {x.get("id"): x.get("statistics") or {} for x in d["items"]}
        shut = {x.get("id"): _shut((x.get("contentDetails") or {}).get("regionRestriction"), here) for x in d["items"]}
        for p, age in part:
            s = got.get(p["remote_id"])
            _gone(store, p, s is None, now)
            if s is not None:
                _blocked(store, p, shut.get(p["remote_id"]) or "")
            if age is None:
                continue
            v, k = (int(s[f]) if s and str(s.get(f, "")).isdigit() else None for f in ("viewCount", "likeCount"))
            row = (p["remote_id"], p["clip_id"], p["account_id"])
            if v == 0 and store._run("SELECT 1 FROM results WHERE video_id=? AND views>0", row[:1], "one"):
                continue                        # views fall by a few, never to nothing: no real answer, asked again next time
            if age != NOW and (s is not None or age == LATE):       # not public, or removed: no number is not 0 views
                store._run("INSERT OR IGNORE INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES(?,?,?,?,?,?,?)", (*row, age, v, k, now))
            store._run("INSERT INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES(?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET "
                       "views=COALESCE(excluded.views, views), likes=COALESCE(excluded.likes, likes), read_wall=excluded.read_wall", (*row, NOW, v, k, now))
            n += v is not None
    return n


def fresh(cfg, store, now: float | None = None) -> None:
    """Before a plan is made: the numbers must be there and at most about an hour old, also at the very first start."""
    now = now or time.time()
    facts(cfg, store, now)
    read(cfg, store, now)
    with _guard:
        _kept.clear()


LATEST = f"COALESCE(MAX(CASE WHEN r.age={NOW} THEN r.views END), MAX(r.views))"        # YouTube takes views back later, so the newest number counts, not the highest


def _newest(store, aud: str | None) -> list[dict]:
    """Each post once with its newest number."""
    return [{**_json(r["features"]), **{k: r[k] for k in ("views", "likes", "video_id", "clip_id", "at", "read", "title", "name", "seconds")}} for r in store._run(
        f"SELECT {LATEST} views, MAX(r.likes) likes, MAX(r.read_wall) read, r.video_id, r.clip_id, p.posted_wall at, p.features, c.title, COALESCE(NULLIF(c.display_name,''), c.channel) name, c.duration seconds FROM results r "
        f"JOIN posts p ON p.remote_id=r.video_id AND p.clip_id=r.clip_id AND p.account_id=r.account_id JOIN clips c ON c.id=r.clip_id WHERE r.views IS NOT NULL AND {FOR} "
        "GROUP BY r.video_id, r.clip_id ORDER BY p.posted_wall", (aud, aud), "all")]


def _length(s: float) -> str:
    s = round(s)            # as about() keeps it
    return "under 15 s" if s < 15 else "15 to 29 s" if s < 30 else "30 s and longer"


def standing(store, now: float | None = None, aud: str | None = None) -> dict:
    """Where the channel stands NOW, for the plan and the page, from the newest numbers of one setup:
    {"record": {title, name, views, id, clip_id, seconds, read} or None, "goal": 20% more than that, "run": the runaway hit (see runs) or None,
    "usual": views a post typically has, "n": from so many posts, "old": True = they are from before the frozen start was repaired,
    "groups": [{kind, value, n, views, x}] streamer, theme and length against the usual, best first, "read"}. Small groups are a hint, no proof."""
    now = now or time.time()
    every = _newest(store, aud)
    top = max(every, key=lambda r: r["views"], default=None)
    ripe = [r for r in every if DAY <= now - r["at"] < 30 * DAY]
    clean = [r for r in ripe if r.get("clean")]
    rows, by = clean if len(clean) >= RULE_N else [r for r in ripe if not r.get("clean")], defaultdict(list)
    usual = statistics.median(r["views"] for r in rows) if rows else None
    for r in rows:
        s = r["seconds"] or 0
        for kind, value in (("streamer", r["name"]), ("theme", r.get("theme")), ("length", _length(s))):
            if value:
                by[kind, str(value)].append(r["views"])
    groups = [{"kind": k, "value": v, "n": len(x), "views": round(statistics.median(x)), "x": round(statistics.median(x) / max(1.0, usual), 1)} for (k, v), x in by.items() if len(x) >= GROUP_N]
    return {"record": {k: top[k] for k in ("title", "name", "views", "clip_id", "seconds", "read")} | {"id": top["video_id"]} if top else None, "goal": round(top["views"] * GOAL) if top else None,
            "run": next((r for r in runs(store, now, aud) if not r["over"]), None), "usual": None if usual is None else round(usual), "n": len(rows), "old": rows is not clean,
            "groups": sorted(groups, key=lambda g: -g["x"]), "read": max((r["read"] for r in every), default=None)}


def about(c: dict, ai: dict, at: float) -> dict:
    """What is known about a clip before it is posted, for the results later and for the clips that wait now."""
    t, seen, b = c.get("title") or "", ai.get("check") or {}, _json(c.get("brain"))
    return {**known(c, ai, at), "streamer": c.get("display_name") or c.get("channel") or "", "event": c.get("event") or "", "topic": ai.get("setting") or "",
            "theme": c.get("theme") or "", "game": c.get("game") or "", "seconds": round(c.get("duration") or 0),
            "title": "question" if "?" in t else "quote" if re.search(r'["“][^"”]{4,}["”]', t) else "statement",
            "language": ai.get("title_lang") or "", "gameplay": sorted({g.get("category") or "" for g in ai.get("gameplay") or [] if isinstance(g, dict)} - {""}),
            "moment": sorted({g.get("what") or "" for g in ai.get("gameplay") or [] if isinstance(g, dict)} - {""}),
            "layout": ai.get("layout") or "", "thumbnail": ("face" if (ai.get("thumb") or {}).get("face") else "no face") if isinstance(ai.get("thumb"), dict) else "",
            "clean": bool(seen) or (c.get("created_wall") or 0) >= FIXED, "frozen": seen.get("frozen"), "moves": seen.get("moves"), "loud": seen.get("loud") or [],
            "stop": b.get("scroll_stop"), "on_face": ai.get("on_face"), "no_filler": bool(ai.get("no_filler")), "replayed": _json(c.get("spike_json")).get("replayed"),
            "clear": (ai.get("second") or {}).get("clear") or "", "ending": (ai.get("second") or {}).get("end") or "", "local": ai.get("local") or ""}


def groups(f: dict) -> list[tuple[str, str]]:
    """The kinds of clip this one belongs to, in the words of the page."""
    s, h, loud = f.get("seconds") or 0, f.get("hour"), f.get("loud") or []
    out = [("Streamer", f.get("streamer")), ("Length", _length(s)), ("Title", f.get("title")),
           ("Title language", f.get("language")), ("Posted (UTC)", "" if h is None else hours(h // 4)), ("Gameplay", ", ".join(f.get("gameplay") or [])), ("In the gameplay", ", ".join(MOMENTS.get(w, w) for w in f.get("moment") or [])),
           ("Event", "an event" if f.get("event") else "no event"),
           ("First picture", "" if f.get("frozen") is None else "stands still" if f["frozen"] > 0.3 else "moves at once"),
           ("First two seconds", "" if f.get("moves") is None else "lively" if f["moves"] >= LIVELY else "calm"),
           ("First face", {"moved": "open eyes", "yes": "open eyes", "": "no open eyes"}.get(f.get("on_face"))),
           ("Watched again on YouTube", "" if f.get("replayed") is None else "often" if f["replayed"] >= 0.5 else "now and then"),
           ("A new viewer understands it", f.get("clear")),
           ("First sound", "" if not loud else "quiet" if max(loud[:4]) < -35 else "loud at once"),
           ("First second", "" if not isinstance(f.get("stop"), (int, float)) else "strong for the AI" if f["stop"] >= 7 else "weak for the AI"),
           ("Clip shows", {"outside": "a stream on the move", "chat": "talking to the chat", "show": "a show"}.get(f.get("topic"), f.get("topic")))]
    return [(k, str(v)) for k, v in out if v]


def block(at: float) -> int:
    """The part of the day (UTC) in steps of 4 hours."""
    return int(at % DAY // (4 * HOUR))


def hours(b: int) -> str:
    return f"{4 * b}:00 to {4 * b + 4}:00"


def drawn(clip_id: str) -> int:
    """The part of the day a clip drew. Between equally good clips the one that drew these hours goes first."""
    return hashlib.sha256(f"hour {clip_id}".encode()).digest()[0] % 6


def _before(cfg) -> dict:
    """{video id: seconds of frozen start}, measured once on 48 old posts."""
    try:
        return _json((cfg.data_dir / "frozen-before.json").read_text(encoding="utf-8"))
    except OSError:
        return {}


def facts(cfg, store, now: float | None = None) -> None:
    """Keep what was known about each new post: later the clip row can change, and the playbook will."""
    now, old = now or time.time(), None
    for p in _posts(store):
        if p["features"] or not (c := store.get(p["clip_id"])):
            continue
        ai, at = _json(c.get("ai_json")), p["posted_wall"]
        old = _before(cfg) if old is None else old
        f = about(c, ai, at)
        if f["frozen"] is None:
            f["frozen"] = old.get(p["remote_id"])
        f = {**f, "drawn": drawn(p["clip_id"]), "trial": ai.get("trial") or levels.hour_trial(store, c), "opening": check.kept(cfg, p["clip_id"]).name if check.kept(cfg, p["clip_id"]).exists() else "",
             "hour": datetime.fromtimestamp(at, timezone.utc).hour, "before": sum(at - 2 * HOUR < w < at for w in store.post_walls(p["account_id"], at - 2 * HOUR)),
             "playbook": trends.sha12(trends.read_playbook(cfg, c.get("niche"))) if now - at < 2 * HOUR else ""}
        store._run("UPDATE posts SET features=? WHERE clip_id=? AND account_id=?", (json.dumps(f, ensure_ascii=False), p["clip_id"], p["account_id"]))


# ---------------------------------------------------------------- the new score
TERMS = ("fresh", "clarity", "talkability", "face")
BY_STREAMER, BY_TERM = 15.0, 100.0          # clips of evidence before a streamer or a term counts for half. Set on posts up to 25 December 2026


def known(clip: dict, ai: dict, at: float) -> dict:
    """The parts of the new score, only from what is known before posting."""
    b, face = _json(clip.get("brain")), ai.get("face") if isinstance(ai.get("face"), list) and len(ai["face"]) == 4 else [0] * 4
    num = lambda v, d=5.0: float(v) if isinstance(v, (int, float)) else d      # noqa: E731
    key = str(clip.get("stream_key") or clip.get("channel") or "").removeprefix("vod-")
    return {"key": key, "score": num(clip.get("score"), 0.0), "fresh": -math.log1p(max(0.0, at - (clip.get("created_wall") or at)) / HOUR),
            "clarity": num(b.get("clarity")), "talkability": num(b.get("talkability")), "face": num(face[3], 0.0)}


class Choice:
    """log10(views) = usual + streamer + TERMS, every part pulled towards 0 while there is little evidence (ridge regression)."""

    def __init__(self, rows: list[dict], streamers: bool = True, terms=TERMS):
        import numpy as np
        self.terms, keys = terms, sorted({r["key"] for r in rows}) if streamers else []
        x = np.array([[r[t] for t in terms] for r in rows], float).reshape(len(rows), len(terms))
        self.mean, self.spread = x.mean(0), x.std(0)
        self.spread[self.spread < 0.01] = 1          # all the same: says nothing, and a tiny number here would blow up
        full = np.hstack([np.ones((len(rows), 1)), (x - self.mean) / self.spread, np.array([[r["key"] == k for k in keys] for r in rows], float).reshape(len(rows), len(keys))])
        pull = np.diag([1e-6] + [BY_TERM] * len(terms) + [BY_STREAMER] * len(keys))
        b = np.linalg.solve(full.T @ full + pull, full.T @ np.array([math.log10(r["views"] + 1) for r in rows]))
        self.base, self.w, self.streamer = float(b[0]), b[1:1 + len(terms)], dict(zip(keys, b[1 + len(terms):]))

    def __call__(self, r: dict) -> float:
        v = self.base + float(sum(w * (r[t] - m) / s for w, t, m, s in zip(self.w, self.terms, self.mean, self.spread))) + float(self.streamer.get(r["key"], 0.0))
        return min(7.0, max(0.0, v))


FOR = f"(? IS NULL OR COALESCE(NULLIF(c.audience,''),'{audience.DEFAULT}')=?)"        # clips c made for one setup; from before setups = India's. None = all


def results(store, age: int = 48, clean: bool = True, aud: str | None = None) -> list[dict]:
    """One row for each post with a reading at `age` (or older, when that one was missed), oldest first. clean = only clips made after
    the frozen start was repaired; False = only those from before. aud = only clips made for this setup: what viewers in one country do says
    nothing about another."""
    rows = store._run("SELECT r.age, r.views, r.likes, r.video_id, p.clip_id, p.posted_wall at, p.features, json_extract(i.numbers,'$.averageViewPercentage') watched FROM results r JOIN posts p ON p.remote_id=r.video_id "
                      "AND p.clip_id=r.clip_id AND p.account_id=r.account_id LEFT JOIN insights i ON i.video_id=r.video_id LEFT JOIN clips c ON c.id=r.clip_id WHERE r.views IS NOT NULL AND (r.age>=? OR r.age=0) "
                      f"AND {FOR} ORDER BY p.posted_wall, CASE r.age WHEN 0 THEN 9999 ELSE r.age END", (age, aud, aud), "all")
    out: dict = {}
    for r in rows:
        f = _json(r["features"])
        if f.get("key") is not None and bool(f.get("clean")) == clean:
            out.setdefault((r["video_id"], r["clip_id"]), {**f, **{k: r[k] for k in ("age", "views", "likes", "video_id", "clip_id", "at", "watched")}})
    return list(out.values())


def _ranks(v) -> list[float]:
    s = sorted(v)
    first, n = {}, Counter(s)
    for i, x in enumerate(s):
        first.setdefault(x, i)
    return [first[x] + (n[x] - 1) / 2 for x in v]


def _rho(a, b) -> float:
    a, b = _ranks(a), _ranks(b)
    return statistics.correlation(a, b) if len(a) > 2 and len(set(a)) > 1 and len(set(b)) > 1 else 0.0


SURE = 0.975                # two tests, so each has to be surer than the usual 0.95; from the third on surer still (examine)


def exam(rows: list[dict], skip: int = 0, sure: float = SURE) -> dict:
    """Day by day: each day's clips are ranked by a score made only from results that were in by then, and compared with what they brought.
    skip = that many of the oldest clips were in the test before: they may teach the score, but do not count again.
    passed: at least 30 clips and 5 winners, more winners in the best third than the old score, and better than the old score and than the
    streamer alone in `sure` of the mixes of whole streamer days. hour = the posting hour alone, for information."""
    import random
    days, done = defaultdict(list), {id(r) for r in sorted(rows, key=lambda r: r["at"])[:skip]}
    by_hour = lambda r: {**r, "key": str((r.get("hour") or 0) // 4)}      # noqa: E731
    for r in rows:
        days[int(r["at"] // DAY)].append(r)
    seen = []
    for d in sorted(days):
        past = [r for r in rows if r["at"] + 2 * DAY <= d * DAY]        # what was known at 48 hours that morning
        if len(past) >= 20:
            new, only, hour = Choice(past), Choice(past, terms=()), Choice([by_hour(r) for r in past], terms=())
            seen += [(r, new(r), only(r), hour(by_hour(r))) for r in days[d] if id(r) not in done]
    n, k = len(seen), len(seen) // 3
    won = sum(r["views"] > BIG for r, *_ in seen)
    out = {"n": n, "winners": won, "third": k, "passed": False}
    if k < 1:
        return out
    v = [r["views"] for r, *_ in seen]
    for name, s in (("new", [x[1] for x in seen]), ("streamer", [x[2] for x in seen]), ("hour", [x[3] for x in seen]), ("old", [r["score"] for r, *_ in seen])):
        order = sorted(range(n), key=lambda i: -s[i])
        out[name] = {"rank": round(_rho(s, v), 2), "top": sum(v[i] > BIG for i in order[:k]), "high": statistics.median(v[i] for i in order[:k]),
                     "low": statistics.median(v[i] for i in order[-k:])}
    groups = defaultdict(list)
    for x in seen:
        groups[x[0]["key"], int(x[0]["at"] // DAY)].append(x)
    g, rnd, better = list(groups.values()), random.Random(1), 0
    for _ in range(1000):
        m = [x for _i in g for x in rnd.choice(g)]
        y = [x[0]["views"] for x in m]
        better += _rho([x[1] for x in m], y) > max(_rho([x[2] for x in m], y), _rho([x[0]["score"] for x in m], y), 0.0)
    out["sure"] = round(better / 1000, 3)
    out["passed"] = n >= 30 and won >= 5 and out["sure"] >= sure and out["new"]["top"] > out["old"]["top"]
    return out


def examine(store, now: float, aud: str = audience.DEFAULT) -> dict | None:
    """The test runs by itself after every 60 clean clips with a result, and the outcome is kept. After a pass
    levels.py switches the score on."""
    rows = results(store, aud=aud)
    for n in range(EXAM, len(rows) + 1, EXAM):
        if not store._run("SELECT 1 FROM score_exams WHERE audience=? AND n=?", (aud, n), "one"):
            e = exam(rows[:n], n - EXAM, max(SURE, 1 - 0.05 * EXAM / n))
            store._run("INSERT OR IGNORE INTO score_exams(audience, n, at, result) VALUES(?,?,?,?)", (aud, n, now, json.dumps(e)))
            log.info("test of the new score at %d clips: %s", n, "passed" if e["passed"] else "not passed")
    return last_exam(store, aud)


def last_exam(store, aud: str = audience.DEFAULT) -> dict | None:
    r = store._run("SELECT n, at, result FROM score_exams WHERE audience=? ORDER BY n DESC LIMIT 1", (aud,), "one")
    return {**_json(r["result"]), "clips": r["n"], "at": r["at"]} if r else None


_kept: dict = {}
_guard = threading.Lock()


def _keep(store, what: str, now: float, make, seconds: float = 600.0):
    """The answer of `make`, kept for 10 minutes: the worker and the page ask every few seconds. None when it fails."""
    k = (store.path, what)
    with _guard:
        hit = _kept.get(k)
    if hit and 0 <= now - hit[0] < seconds:
        return hit[1]
    try:
        v = make()
    except Exception:  # noqa: BLE001
        log.exception("growth: %s failed", what)
        v = None
    with _guard:
        _kept[k] = (now, v)
    return v


def new_choice(cfg, store, now: float, aud: str | None = None):
    """The new score, or None: switched off, or fewer than 30 results."""
    if not getattr(cfg.youtube, "new_choice", False):
        return None

    def make():
        rows = results(store, aud=aud)
        return Choice(rows) if len(rows) >= 30 else None
    return _keep(store, f"choice {aud}", now, make)


def explores(store, account_id: str) -> bool:
    """Is the next post the 1 in 5 that tries something new?"""
    return store._run("SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='posted' AND manual=0", (account_id,), "one")["n"] % 5 == 4


def fewer(cfg, store, now: float, aud: str | None = None) -> bool:
    """Last week missed the goal: fewer and stronger clips until it is met. Only with the new choice."""
    return bool(getattr(cfg.youtube, "new_choice", False) and (_keep(store, f"week {aud}", now, lambda: week(store, now, aud)) or {}).get("state") == "missed")


# ---------------------------------------------------------------- the fast lane, freshness, more of a winner
def _runs(store, now: float, aud: str | None = None) -> list[dict]:
    """The runaway hits of the last 14 days, biggest first: RUN_X times the usual post and over BIG views, its start not frozen. One counts without
    waiting for clean posts. "over" = when it ended: the RUN_N newest clean clips of that streamer since then typically stayed under RUN_LOW times the usual."""
    every = [dict(r) for r in store._run(f"SELECT {LATEST} views, MAX(r.read_wall) read, p.clip_id, p.account_id, p.posted_wall at, p.features, c.title, COALESCE(NULLIF(c.stream_key,''), c.channel) k FROM results r "
                                         f"JOIN posts p ON p.remote_id=r.video_id AND p.clip_id=r.clip_id JOIN clips c ON c.id=r.clip_id WHERE r.views IS NOT NULL AND {FOR} GROUP BY p.clip_id, p.account_id ORDER BY p.posted_wall", (aud, aud), "all")]
    rows = [r for r in every if r["read"] - r["at"] >= 0.9 * DAY]           # younger ones are not finished, but one of them can be the hit
    if len(rows) < WIN_N:
        return []
    clean = [r for r in rows if _json(r["features"]).get("clean")]         # else the old posts with the frozen start keep the usual so low that any good clip is a hit
    usual, out = statistics.median(r["views"] for r in (clean if len(clean) >= RULE_N else rows)), {}
    for r in every:
        r["key"], f = str(r["k"] or "").removeprefix("vod-"), _json(r["features"])
        still = f["frozen"] if isinstance(f.get("frozen"), (int, float)) else 0.0 if f.get("clean") else 9.0        # made after the repair, but never measured
        if now - r["at"] > RUN_S + 3 * DAY or r["views"] <= max(BIG, RUN_X * usual) or still > check.LONGEST_OPEN:
            continue
        over = f.get("over") or (r["at"] + RUN_S if now >= r["at"] + RUN_S else 0)
        later = [x["views"] for x in rows if str(x["k"] or "").removeprefix("vod-") == r["key"] and x["at"] > r["at"] and _json(x["features"]).get("clean")][-RUN_N:]
        if not over and len(later) == RUN_N and statistics.median(later) < RUN_LOW * usual:
            over = now                          # kept, so that it does not come back when the usual number moves
            store._run("UPDATE posts SET features=json_set(features,'$.over',?) WHERE clip_id=? AND account_id=?", (now, r["clip_id"], r["account_id"]))
        out[r["clip_id"]] = {"key": r["key"], "title": r["title"], "views": r["views"], "usual": round(usual), "until": r["at"] + RUN_S, "over": over}
    return sorted(out.values(), key=lambda r: -r["views"])


def runs(store, now: float, aud: str | None = None) -> list[dict]:
    return _keep(store, f"runs {aud}", now, lambda: _runs(store, now, aud)) or []


def follows(store, now: float, aud: str | None = None) -> dict[str, dict]:
    """{streamer: the post that is doing well}: at least 5 times what our posts usually have at that age, and posted in the last 36 hours.
    "run" = the biggest runaway hit, one at a time: then its streamer goes first for up to 14 days."""
    def make():
        by, out = defaultdict(list), {}
        for r in store._run("SELECT r.age, r.views, p.posted_wall at, c.title, COALESCE(NULLIF(c.stream_key,''), c.channel) k FROM results r JOIN posts p ON p.remote_id=r.video_id AND p.clip_id=r.clip_id "
                            f"JOIN clips c ON c.id=r.clip_id WHERE r.age BETWEEN 1 AND 24 AND r.views IS NOT NULL AND json_extract(p.features,'$.clean') AND {FOR} ORDER BY r.age", (aud, aud), "all"):
            by[r["age"]].append(dict(r))
        for age, rows in by.items():
            usual = statistics.median(r["views"] for r in rows)
            for r in rows:
                if len(rows) >= WIN_N and now - r["at"] < FOLLOW_S and r["views"] >= max(WIN_VIEWS, WIN_X * usual):
                    out[str(r["k"] or "").removeprefix("vod-")] = {"title": r["title"], "views": r["views"], "age": age, "usual": round(usual), "until": r["at"] + FOLLOW_S}
        return out
    out = {k: v for k, v in (_keep(store, f"follows {aud}", now, make) or {}).items() if v["until"] > now}
    if r := next((r for r in runs(store, now, aud) if not r["over"] and r["until"] > now), None):
        out[r["key"]] = {**r, "run": True}
    return out


def _live(clip: dict) -> bool:
    return not clip.get("origin")


def _big(ai: dict) -> bool:
    """A starred streamer outside, or at an event that is not part of a game or a chat: "impostor_vote" and "donation" are events for the AI too."""
    return bool(ai.get("star") and (ai.get("setting") == "outside" or ai.get("event") and ai.get("setting") not in ("game", "chat")))


def hot(clip: dict, now: float, follow: dict) -> bool:
    """Goes out ahead of the others, also in the quiet hours: a fresh live moment of a starred streamer at an event or outside, an event of
    the last 24 hours from a past stream, or anything new of a streamer who is winning."""
    age = now - (clip.get("created_wall") or 0)
    if (m := _json(clip.get("ai_json")).get("maker")) and not m.get("own"):         # a video of a big creator never goes before a big moment of a stream
        return False
    if clip.get("origin") != "tiktok" and (f := follow.get(str(clip.get("stream_key") or clip.get("channel") or "").removeprefix("vod-"))):
        at = float(_json(clip.get("ai_json")).get("at") or 0) if f.get("run") and clip.get("origin") == "vod" else 0
        return age < DAY and (not at or now - at < FOLLOW_S)       # for two weeks: what is new, not all of the old streams
    if clip.get("origin") == "vod":             # a past stream: only a big event, for a day after it happened
        ai = _json(clip.get("ai_json"))
        return bool(ai.get("event") and _big(ai) and 0 <= now - float(ai.get("at") or 0) < DAY)
    ai = _json(clip.get("ai_json")) if _live(clip) and age < HOT_S else {}
    return _big(ai)


def urgent(clip: dict, now: float, follow: dict) -> bool:
    """Does a hot clip also go out between the usual ones, 25 minutes after the last post and in the quiet hours? A big moment and the streamer of a
    runaway hit do. More of a small winner is first in line, but at the usual pace: in 25 minute steps it used up all places for the big moments of the next day."""
    return hot(clip, now, {k: v for k, v in follow.items() if v.get("run")})


def opens_well(ai: dict) -> bool:
    """Only for clips with the same rank: does the first second show a face with open eyes, or a picture that moves? A tie rule, not a proven
    sign of success. Both facts are kept with each post, so the results page can compare them."""
    return bool(ai.get("on_face")) or ((ai.get("check") or {}).get("moves") or 0.0) >= LIVELY


def clear(clip: dict) -> bool:
    """The first tie rule: would a stranger understand it? On 162 posts such clips had a median of 150 views, the others 24: a good hint, no proof."""
    return (_json(clip.get("brain")).get("clarity") or 0) >= 7


def freshness(clip: dict, now: float) -> float:
    return 1.0 if clip.get("origin") == "tiktok" else max(0.5, SLOWER ** (max(0.0, now - (clip.get("created_wall") or now)) / HOUR))


def stale(clip: dict, now: float) -> str:
    """Why a live moment is too old to go out by itself, "" = it is not."""
    if not _live(clip) or now - (clip.get("created_wall") or now) < STALE_S or float(clip.get("score") or 0) >= STRONG:
        return ""
    ai = _json(clip.get("ai_json"))
    return "" if ai.get("banger") or ai.get("story") else f"a live moment older than 6 hours needs a score of {STRONG:g} or more"


# ---------------------------------------------------------------- one rule for every comparison
def side(rows) -> dict:
    """One side of a comparison: {n, views (typical), big, likes (per 100 views), liked, watched (% of the clip)}."""
    w = [r["watched"] for r in rows if isinstance(r["watched"], (int, float))]
    return {"n": len(rows), "views": round(statistics.median(r["views"] for r in rows)) if rows else None, "big": sum(r["views"] > BIG for r in rows),
            "likes": _per100(rows), "liked": sum(r["likes"] or 0 for r in rows), "watched": round(statistics.median(w)) if len(w) >= RULE_N else None}


def worse(a: dict, b: dict) -> str:
    """The guard: what got worse on side `a` although its views may be higher, "" = nothing, or too few numbers to tell."""
    if a.get("watched") is not None and b.get("watched"):
        return f"people watch less of the clip: {a['watched']}% against {b['watched']}%" if a["watched"] < GUARD["watched"] * b["watched"] else ""
    if min(a.get("liked") or 0, b.get("liked") or 0) >= LIKED and a["likes"] < GUARD["likes"] * b["likes"]:
        return f"people like it less: {a['likes']} likes for 100 views against {b['likes']}"
    return ""


def winner(sides: dict) -> str:
    """Two sides that take turns, one rule fixed before: 15 clips each at 48 hours, 20% more typical views, more clips over 1,000, guard not worse."""
    if min(s["n"] for s in sides.values()) >= RULE_N:
        for name, x in sides.items():
            y = next(s for n, s in sides.items() if n != name)
            if x["views"] >= 1.2 * y["views"] and x["views"] > 0 and x["big"] > y["big"] and not worse(x, y):
                return name
    return ""


def settled(store, name: str, sides: dict) -> str:
    """The winner of the comparison `name`. It is kept: YouTube's numbers are deleted after 30 days, and then nobody could work it out again."""
    kept = (store._run("SELECT winner FROM test_winners WHERE name=?", (name,), "one") or {"winner": ""})["winner"]
    if min(s["n"] for s in sides.values()) < RULE_N:
        return kept
    if (won := winner(sides)) != kept:
        store._run("INSERT OR REPLACE INTO test_winners(name, winner) VALUES(?,?)", (name, won))
    return won


# ---------------------------------------------------------------- full screen against 40/60
def turn(cfg, store, cid: str, decision: dict, streamer: str) -> str:
    """"full" or "split" when this clip is in the test or the test has a winner, "" when not. Written down before the render: the same clip gets the same turn again."""
    face = decision.get("face")
    if decision.get("story") or not (decision.get("setting") == "outside" or decision.get("event") and decision.get("setting") != "game") \
            or not isinstance(face, list) or len(face) != 4 or face[3] < FACE:
        return ""
    group = f"{streamer}|{decision.get('stream_title') or ''}"
    won, free = layouts(store)["winner"], levels.may_test(store, "layout")
    if not won and not free and not store._run("SELECT 1 FROM layout_turns WHERE clip_id=?", (cid,), "one"):
        return ""                               # another comparison runs, or this one ended without a winner
    with store.lock:
        c = store._conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT layout FROM layout_turns WHERE clip_id=?", (cid,)).fetchone()
            if not row:
                n = dict(c.execute("SELECT layout, COUNT(*) FROM layout_turns WHERE state!='void' GROUP BY layout").fetchall())
                last = c.execute("SELECT layout FROM layout_turns WHERE grp=? AND state!='void' ORDER BY rowid DESC LIMIT 1", (group,)).fetchone()
                other = {"full": "split", "split": "full"}
                if won:
                    pick = other[won] if free and sum(n.values()) % 5 == 4 else won
                elif last:
                    pick = other[last[0]]
                else:
                    pick = "full" if n.get("full", 0) <= n.get("split", 0) else "split"
                c.execute("INSERT INTO layout_turns(clip_id, grp, layout, created_wall) VALUES(?,?,?,?)", (cid, group, pick, time.time()))
            else:
                pick = row[0]
            c.commit()
            return pick
        finally:
            c.close()


def turned(store, cid: str, want: str, got: str) -> None:
    """After the render. A clip that did not get its layout does not count."""
    store._run("UPDATE layout_turns SET state=? WHERE clip_id=?", ("done" if got == {"full": "crop", "split": "split"}[want] else "void", cid))


def layouts(store) -> dict:
    """{"full", "split": {n, views, big, likes, watched}, "winner"}: posts of the test at 48 hours. likes = per 100 views, watched = % of the clip."""
    rows = store._run("SELECT t.layout, r.views, r.likes, json_extract(i.numbers,'$.averageViewPercentage') watched FROM layout_turns t JOIN results r ON r.clip_id=t.clip_id AND r.age=48 LEFT JOIN insights i ON i.video_id=r.video_id "
                      "WHERE t.state='done' AND r.views IS NOT NULL", (), "all")
    out = {name: side([r for r in rows if r["layout"] == name]) for name in ("full", "split")}
    return {**out, "winner": settled(store, "layout", out)}


# ---------------------------------------------------------------- the goal
def _per100(rows) -> float | None:
    rows = [r for r in rows if r["likes"] is not None]
    v = sum(r["views"] for r in rows)
    return round(100 * sum(r["likes"] for r in rows) / v, 1) if v else None


def week(store, now: float, aud: str | None = None) -> dict:
    """Posts that became 48 hours old in the last 7 days against the 7 days before, both at 48 hours."""
    rows, out = [r for r in results(store, aud=aud) if r["age"] == 48], {}
    for name, end in (("now", now), ("before", now - 7 * DAY)):
        g = [r for r in rows if end - 7 * DAY <= r["at"] + 2 * DAY < end]
        v = [r["views"] for r in g]
        out[name] = {"n": len(g), "typical": round(statistics.median(v)) if v else None, "average": round(statistics.mean(v)) if v else None, "likes": _per100(g)}
    a, b = out["now"], out["before"]
    if min(a["n"], b["n"]) < RULE_N:
        return {**out, "state": "early"}
    up = lambda k: round(100 * (a[k] / b[k] - 1)) if b[k] else None      # noqa: E731
    met = all(a[k] >= GOAL * b[k] and a[k] > 0 for k in ("typical", "average"))
    return {**out, "state": "met" if met else "missed", "up": {k: up(k) for k in ("typical", "average")}}


def record(store, aud: str | None = None) -> dict | None:
    """The best post so far (of this setup, or of the whole channel while the setup has none), the next goal, and the newest posts: "now" = the newest
    number and "hours" its age, "views" = the one at the last fixed age, against the best one of that age."""
    aud, top = next(((a, t) for a in (aud, None) if (t := store._run(f"SELECT {LATEST} views, r.video_id, MAX(r.read_wall) read_wall, c.title FROM results r JOIN clips c ON c.id=r.clip_id WHERE r.views IS NOT NULL AND {FOR} GROUP BY r.video_id, r.clip_id ORDER BY 1 DESC LIMIT 1", (a, a), "one"))), (None, None))
    if not top or not top["views"]:
        return None
    like = store._run(f"SELECT MAX(r.likes) n FROM results r JOIN clips c ON c.id=r.clip_id WHERE {FOR}", (aud, aud), "one")["n"]
    new = []
    for p in reversed(_posts(store)):
        group = 1 if _json(p["features"]).get("clean") else 0         # a clip from before the repair is no measure for one from after
        r = store._run("SELECT r.views, r.age, c.title, (SELECT MAX(x.views) FROM results x JOIN posts q ON q.remote_id=x.video_id AND q.clip_id=x.clip_id JOIN clips c ON c.id=x.clip_id WHERE x.age=r.age "
                       f"AND {FOR} AND COALESCE(json_extract(q.features,'$.clean'),0)=?) best FROM results r JOIN clips c ON c.id=r.clip_id "
                       f"WHERE {FOR} AND r.video_id=? AND r.age>0 AND r.views IS NOT NULL ORDER BY r.age DESC LIMIT 1", (aud, aud, group, aud, aud, p["remote_id"]), "one")
        last = store._run(f"SELECT {LATEST} views, MAX(r.read_wall) read, c.title FROM results r JOIN clips c ON c.id=r.clip_id WHERE {FOR} AND r.video_id=? AND r.views IS NOT NULL", (aud, aud, p["remote_id"]), "one")
        if last["read"]:
            new.append({"title": last["title"], "now": last["views"], "hours": max(1, round((last["read"] - p["posted_wall"]) / HOUR)), "id": p["remote_id"],
                        **({k: r[k] for k in ("views", "age", "best")} if r else {"views": None, "age": None, "best": None})})
        if len(new) == 5:
            break
    return {"title": top["title"], "id": top["video_id"], "views": top["views"], "at": top["read_wall"], "goal": round(top["views"] * GOAL), "likes": like, "likes_goal": round(like * GOAL) if like else None, "new": new}


def worked(store, aud: str | None = None) -> list[dict]:
    """Groups of at least 15 posts and what they typically brought, against all posts. A link, not a cause."""
    rows = [r for r in results(store, aud=aud) if r["age"] == 48]
    if len(rows) < 2 * RULE_N:
        return []
    usual, g = max(1.0, statistics.median(r["views"] for r in rows)), defaultdict(list)
    for r in rows:
        for kv in groups(r):
            g[kv].append(r["views"])
    out = [{"kind": k, "value": v, "n": len(x), "views": round(statistics.median(x)), "x": round(statistics.median(x) / usual, 1)} for (k, v), x in g.items() if RULE_N <= len(x) < len(rows)]
    return sorted(out, key=lambda x: -x["x"])


def best(store, n: int = 10, aud: str | None = None) -> list[dict]:
    """The clips every new one is compared with."""
    rows = store._run("SELECT c.id, c.title, c.display_name, c.duration, c.ai_json, " + LATEST + " v FROM results r JOIN clips c ON c.id=r.clip_id WHERE r.views IS NOT NULL "
                      f"AND {FOR} GROUP BY c.id ORDER BY v DESC LIMIT ?", (aud, aud, n), "all")
    return [{"title": r["title"], "views": r["v"], "seconds": round(r["duration"] or 0), "why": str(_json(r["ai_json"]).get("reason") or "")[:160]} for r in rows]


def before(store) -> dict:
    """The clips from before the repair, on their own."""
    rows = results(store, clean=False)
    f = [r["frozen"] for r in rows if isinstance(r.get("frozen"), (int, float))]
    return {"n": len(rows), "typical": round(statistics.median(r["views"] for r in rows)) if rows else None, "measured": len(f), "frozen": sum(x >= 0.25 for x in f)}


def view(cfg, store, now: float | None = None) -> dict:
    from . import insights
    now, aud = now or time.time(), audience.key(cfg)
    return {"record": record(store, aud), "standing": standing(store, now, aud), "week": week(store, now, aud), "worked": worked(store, aud), "layouts": layouts(store), "series": series.measured(store), "follows": [*follows(store, now, aud).values()], "ended": [r for r in runs(store, now, aud)[:1] if r["over"] and now - r["over"] < 3 * DAY],
            "exam": last_exam(store, aud), "clean": (n := len(results(store, aud=aud))), "next_exam": max(n // EXAM * EXAM, (last_exam(store, aud) or {"clips": 0})["clips"]) + EXAM, "before": before(store),
            "levels": levels.view(store), "away": levels.score_away(store, now), "on": bool(getattr(cfg.youtube, "new_choice", False)),
            "read": (store._run("SELECT MAX(read_wall) w FROM results", (), "one") or {"w": None})["w"], "key": bool(trends.api_key(cfg)), "youtube": insights.view(cfg, store)}


class Reader(threading.Thread):
    """Watcher thread: the numbers of our posts, every 20 minutes. Never lets an exception out."""

    def __init__(self, cfg, store, stop: threading.Event):
        super().__init__(daemon=True, name="growth")
        self.cfg, self.store, self.stop_evt = cfg, store, stop

    def run(self):
        from . import insights, makers
        while not self.stop_evt.wait(READ_S if getattr(self, "_ran", False) else 60.0):
            self._ran = True
            for what in (facts, read, makers.watch, insights.daily, lambda c, s: examine(s, time.time(), audience.key(c)), levels.step):
                try:
                    what(self.cfg, self.store)
                except Exception:  # noqa: BLE001
                    log.exception("growth: %s failed", what.__name__)
