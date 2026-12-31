"""What Clipper does when a week misses the goal (BRIEF 50): one change at a time, measured, and taken back when it did not help.

1 look for a fault   2 fewer posts, more of what works   3 another layout, gameplay, title form, hours, each on half of the clips
4 pause the weakest streamers and look for new ones   5 a proposal for the user; nothing is done
Apart from these: the new score (growth.Choice) goes on by itself after its exam, and off again when clips then bring less (BRIEF 55).
step() is called by growth.Reader. Every number here comes from clips made after the frozen start was repaired (growth.results).
Levels 1 to 4 go by themselves, undo() takes any of them back. Nothing is deleted, no channel is made, nothing costs money."""
from __future__ import annotations

import hashlib
import json
import logging
import statistics
import time
from collections import Counter, defaultdict

from . import audience

log = logging.getLogger("clipper.levels")
DAY = 86400.0
N = 15                      # clips older than 48 hours on each side of every comparison
WEEK = 7 * DAY              # at the earliest, the next level comes this much later
BEST_A_DAY = 10
MORE, LESS = 1.3, 0.7       # a kind of clip that brings this much of the usual goes first, or last
BETTER = 1.2                # of the other half: a test has to be clearly ahead
TOO_LONG = 21 * DAY         # a test that did not get its clips by then ends
BY_USER = "You took it back."
BY_HAND = "You switched on the new score."
AWAY = 60 * DAY             # what the user took back does not return before that
SCORE = 6                   # changes.level of the new score: not a step of the ladder
FEWER = 0.8                 # it goes off when 60 clips (growth.EXAM) bring less than this share of the 60 before it
RULE = {2: "Measured: typical views after 48 hours, 15 new clips against the 30 before. It stays when they are not lower and people do not watch or like the clips clearly less.",
        3: "Measured: typical views after 48 hours, 15 clips with it and 15 without. It stays with 20% more, when people do not watch or like the clips clearly less.",
        6: "Measured: typical views after 48 hours, every 60 clips against the 60 before. It goes off under 80%, or when people watch or like the clips clearly less."}
RULE[4] = RULE[2]
TRIALS = ("layout", "gameplay", "title", "hours")
FORMS = {"question": "a real question that the clip answers", "quote": "the strongest line that is really said, in quotation marks", "statement": "a plain statement of what happens"}


OF = f"COALESCE(json_extract(NULLIF(detail,''),'$.aud'),'{audience.DEFAULT}')=?"        # a change made for one setup


def _rows(store, where: str = "1", args=()) -> list[dict]:
    out = []
    for r in store._run(f"SELECT * FROM changes WHERE {where} ORDER BY id", args, "all"):
        out.append({**dict(r), "detail": (d := json.loads(r["detail"] or "{}")), "aud": d.get("aud") or audience.DEFAULT})
    return out


def _put(cfg, store, now: float, level: int, kind: str, text: str, state: str = "on", **detail) -> None:
    from . import notify
    store._run("INSERT INTO changes(level, kind, detail, text, started, state) VALUES(?,?,?,?,?,?)", (level, kind, json.dumps({**detail, "aud": audience.key(cfg)}, ensure_ascii=False), text, now, state))
    log.info("level %d, %s: %s", level, kind, text)
    notify.send(cfg, "run", "Clipper changed something" if state == "on" else "Your clips need a look", text[:300], phone=True)


def _end(store, row: dict, state: str, result: str, now: float) -> None:
    store._run("UPDATE changes SET state=?, result=?, ended=? WHERE id=? AND state='on'", (state, result, now, row["id"]))
    log.info("%s: %s. %s", row["kind"], state, result)


def undo(store, i: int, now: float | None = None, cfg=None) -> bool:
    """The user takes a change back. It is not tried again for 60 days."""
    there = _rows(store, "id=? AND state IN ('on','kept')", (i,))
    if there and there[0]["level"] == SCORE:
        _switch(cfg, False)
    store._run("UPDATE changes SET state='undone', result=?, ended=? WHERE id=? AND state IN ('on','kept')", (BY_USER, now or time.time(), i))
    return bool(there)


# ---------------------------------------------------------------- what is in force now
def rules(store, aud: str | None = None) -> dict:
    """{"cap", "first": kinds of clip, "wait": kinds that go last, "pause": streamers}: empty while nothing had to change. aud = only what was
    changed for this setup: a bad month in one country does not slow the channel of another."""
    out: dict = {"cap": None, "first": [], "wait": [], "pause": []}
    for r in _rows(store, "state IN ('on','kept') AND level IN (2,4)"):
        if aud and r["aud"] != aud:
            continue
        d = r["detail"]
        out["cap"] = d.get("cap") or out["cap"]
        for k in ("first", "wait"):
            out[k] += [tuple(x) for x in d.get(k) or []]
        out["pause"] += d.get("pause") or []
    return out


def _half(i: int, clip_id: str) -> str:
    return "new" if hashlib.sha256(f"{i} {clip_id}".encode()).digest()[0] % 2 else "old"


def trial(store, clip_id: str, kind: str, aud: str | None = None) -> dict | None:
    """{"id", "arm": "new" or "old", "to"} for a clip while `kind` is tried. After it was kept, every clip is "new"."""
    r = ([x for x in _rows(store, "level=3 AND kind=? AND state IN ('on','kept')", (kind,)) if not aud or x["aud"] == aud] or [None])[-1]
    return {"id": r["id"], "on": r["state"] == "on", "arm": "new" if r["state"] == "kept" else _half(r["id"], clip_id), "to": r["detail"].get("to")} if r else None


def hour_trial(store, clip: dict) -> dict | None:
    t = trial(store, clip["id"], "hours", audience.of(clip))
    if not t or (clip.get("created_wall") or 0) < _rows(store, "id=?", (t["id"],))[0]["started"]:
        return None
    return {**t, "arm": _half(t["id"], clip["id"])}         # also once kept: all clips in one block of 4 hours would halve the number of posts


def may_test(store, who: str, now: float | None = None) -> bool:
    """May a new clip take part in the comparison `who` ("layout" or "card")? Over the whole app only one thing is compared at a time: a change
    of the ladder or the new score goes first, then the comparison that began first. One is over with 15 clips on each side, or after 3 weeks."""
    from . import growth
    if _rows(store, "state='on'"):
        return False
    now, open_, over = now or time.time(), [], set()
    for name, table, col in (("layout", "layout_turns", "layout"), ("card", "message_turns", "side")):
        if not store._run("SELECT 1 FROM sqlite_master WHERE name=?", (table,), "one") or not (first := store._run(f"SELECT MIN(created_wall) t FROM {table}", (), "one")["t"]):
            continue
        away = sum(min(TOO_LONG, max(0.0, r["ended"] - max(r["started"], first))) for r in _rows(store, "level>1 AND ended IS NOT NULL"))        # no clip took part in it then
        n = [r["n"] for r in store._run(f"SELECT COUNT(*) n FROM {table} t JOIN results r ON r.clip_id=t.clip_id AND r.age=48 WHERE t.state='done' AND r.views IS NOT NULL GROUP BY t.{col}", (), "all")]
        over.add(name) if len(n) == 2 and min(n) >= growth.RULE_N or now - first - away > TOO_LONG else open_.append((first, name))
    won = who == "layout" and who in over and bool(growth.layouts(store)["winner"])         # then 1 clip in 5 keeps looking at the other side
    return min(open_)[1] == who if open_ else who not in over or won


def waits(store, now_on: dict, hours: dict | None, clip: dict, now: float) -> str:
    """Why a clip must not go out by itself because of a change, "" = it may."""
    from . import growth, posting
    if posting.streamer_key(clip) in now_on["pause"]:
        return "this streamer is paused: their clips brought the fewest views"
    if hours and not growth.hot(clip, now, {}) and (t := hour_trial(store, clip)) and t["arm"] == "new" and growth.block(now) != t["to"]:
        return f"it waits for {growth.hours(t['to'])} UTC, a test of better hours"
    return ""


# ---------------------------------------------------------------- level 1
def faults(cfg, store, now: float) -> dict[str, str]:
    """Technical reasons that explain few views, in plain words: {kind of fault: sentence}."""
    from . import accounts, captions, growth, posting
    out = {}
    new = [c for c in store.list() if (c.get("created_wall") or 0) > now - WEEK and c.get("origin") != "tiktok"]
    ais = [posting._ai(c) for c in new]
    made = [a for a in ais if a.get("check")]
    bad = [a["check"]["why"] for a in made if a["check"].get("why")]
    if len(bad) >= 3 and len(bad) >= 0.2 * len(made):
        out["picture"] = f"{len(bad)} of {len(made)} new clips failed the picture check, most often: {Counter(bad).most_common(1)[0][0]}."
    last = [growth._json(p["features"]) for p in growth._posts(store, now - WEEK)][-20:]
    loud = [f["loud"] for f in last if f.get("loud")]
    if len(loud) >= 10 and sum(max(x) < -45 for x in loud) >= len(loud) / 2:
        out["sound"] = f"{sum(max(x) < -45 for x in loud)} of the last {len(loud)} posts begin without sound."
    talk = [a for a in made if a.get("captions") is not None and a.get("words")]
    if len(talk) >= 5 and sum(not a["captions"] for a in talk) >= len(talk) / 2 and cfg.captions.enabled:
        out["captions"] = f"{sum(not a['captions'] for a in talk)} of {len(talk)} new clips with speech have no captions."
    if s := captions.stt_state():
        out["speech to text"] = f"New clips get no captions: {s['reason']}"
    held = sum(bool((a.get("audience") or {}).get("held")) for a in made)
    if len(made) >= 10 and held >= len(made) / 2:
        out["language"] = f"{held} of {len(made)} new clips are held because of their language."
    for a in accounts.list(cfg, "youtube"):
        if a.get("enabled", True) and accounts.state(cfg, a, now) != "connected":
            out[f"account {a['id']}"] = f"{a.get('name') or a['id']} has a problem: {accounts.runtime(cfg, a['id']).get('error') or 'it must be connected again'}."
    no = store._run("SELECT error FROM posts WHERE status IN ('failed','skipped') AND created_wall>?", (now - WEEK,), "all")
    if len(no) >= 3 and len(no) >= 0.2 * (len(no) + len(growth._posts(store, now - WEEK))):
        out["posts"] = f"YouTube did not take {len(no)} posts this week, most often: {Counter(str(r['error'] or 'no reason given')[:120] for r in no).most_common(1)[0][0]}."
    if len(lost := growth.gone(store, now - WEEK, seen=True)) >= 3:
        out["gone"] = f"{len(lost)} videos vanished from YouTube this week. Look for claims in YouTube Studio, under Content."
    return out


# ---------------------------------------------------------------- measuring
def _typical(rows) -> float:
    return statistics.median(r["views"] for r in rows)


def measured(rows: list[dict]) -> tuple[list, list]:
    """(kinds that bring clearly more than the usual clip, kinds that bring clearly less), each with N clips and N others."""
    from . import growth
    g, first, wait = defaultdict(list), [], []
    for r in rows:
        for kv in growth.groups(r):
            g[kv].append(r)
    for kv, x in g.items():
        if len(x) < N or len(rows) - len(x) < N or kv[0] == "Posted (UTC)":
            continue
        ratio = _typical(x) / max(1.0, _typical([r for r in rows if r not in x]))
        (first if ratio >= MORE else wait if ratio <= LESS else []).append((ratio, kv))
    return [kv for _r, kv in sorted(first, reverse=True)][:3], [kv for _r, kv in sorted(wait)][:3]


def in_a_row(rows: list[dict]) -> bool:
    """The last 10 clips all stayed under half of what the clips before them usually had."""
    rows = [r for r in rows if r["age"] == 48]          # older clips may have a later number, and views only grow
    old, new = rows[:-10], rows[-10:]
    return len(old) >= N and all(r["views"] < 0.5 * _typical(old) for r in new)


def _judge(store, row: dict, rows: list[dict], now: float) -> None:
    """End a change when both sides have their clips. The rule (RULE) was fixed before it began."""
    from . import growth
    d, late = row["detail"], now - row["started"] > TOO_LONG
    if row["level"] == 3:
        arm = {k: [r for r in rows if (r.get("trial") or {}).get("id") == row["id"] and r["trial"]["arm"] == k] for k in ("new", "old")}
        if min(map(len, arm.values())) >= N:
            a, b = _typical(arm["new"]), _typical(arm["old"])
            bad = growth.worse(growth.side(arm["new"]), growth.side(arm["old"]))
            good = a >= BETTER * b and a > 0 and not bad
            _end(store, row, "kept" if good else "undone", f"Typical views: {a:,.0f} with the change, {b:,.0f} without. " + (("Half of the clips go on waiting for these hours, so the number of posts stays." if row["kind"] == "hours" else "All clips get it now.") if good else f"But {bad}, so it is taken back." if bad and a >= BETTER * b else "Not clearly better, so it is taken back."), now)
        elif late:
            _end(store, row, "undone", "Not enough clips in 3 weeks to compare, so it is taken back.", now)
        return
    after = [r for r in rows if r["at"] > row["started"]]
    if len(after) >= N:
        a, b = _typical(after), d["before"]
        bad = growth.worse(growth.side(after), d.get("was") or {})
        good = a >= b and not bad
        _end(store, row, "kept" if good else "undone", f"Typical views: {b:,.0f} before, {a:,.0f} since. " + ("It stays." if good else f"But {bad}, so it is taken back." if bad and a >= b else "That is less, so it is taken back."), now)
    elif late:
        _end(store, row, "undone", "Not enough clips in 3 weeks to compare, so it is taken back.", now)


# ---------------------------------------------------------------- the new score (BRIEF 55)
def _switch(cfg, on: bool) -> None:
    from . import config as C
    C.update_settings({"youtube": {"new_choice": on}}, cfg.path)
    cfg.youtube.new_choice = on                 # this process at once, the other one within 10 seconds


def score_away(store, now: float) -> float:
    """Until when the new score does not go on by itself, 0 = it may. Once off, by the user or by its results, it stays off for 60 days."""
    end = max((r["ended"] for r in _rows(store, "level=? AND state='undone'", (SCORE,))), default=0) + AWAY
    return end if end > now else 0.0


def _score(cfg, store, rows: list[dict], now: float) -> None:
    """On after a passed exam when nothing else is being measured. Then every 60 clips against the 60 before it; ten clips in a row under half
    end it at once. 60 and not 15: a score that is really better would be dropped by bad luck in 1 of 3 cases with 15."""
    from . import config as C, growth, notify
    n = growth.EXAM
    on = (C.read_settings_overrides().get("youtube") or {}).get("new_choice", getattr(cfg.youtube, "new_choice", False))      # the page may have saved it a second ago
    row = (_rows(store, "level=? AND state IN ('on','kept')", (SCORE,)) or [None])[-1]
    if row and on and row["aud"] != audience.key(cfg):          # other viewers: their clips are no measure for it, and it did not pass its exam for them
        if row["text"] != BY_HAND:
            _switch(cfg, False)
        store._run("UPDATE changes SET state='done', result='You chose other viewers.', ended=? WHERE id=?", (now, row["id"]))
    elif row and not on:                          # switched off on the page
        store._run("UPDATE changes SET state='undone', result=?, ended=? WHERE id=?", (BY_USER, now, row["id"]))
    elif row:
        d, after = row["detail"], [r for r in rows if r["at"] > row["started"]]
        part = after[d["looked"] * n:(d["looked"] + 1) * n]
        fell = len(after) >= 10 and in_a_row(rows)
        bad = growth.worse(growth.side(part), d.get("was") or {}) if len(part) == n else ""
        if fell or bad or len(part) == n and _typical(part) < FEWER * d["before"]:
            _switch(cfg, False)
            got = f"{_typical(after[-10:] if fell else part):,.0f}"
            said = (f"The last 10 clips typically had {got} views, all under half of the usual." if fell else f"Typical views: {d['before']:,.0f} before, {got} since." + (f" And {bad}." if bad else "")) + " So the new score is off again and the usual one ranks the clips."
            store._run("UPDATE changes SET state='undone', result=?, ended=? WHERE id=?", (said, now, row["id"]))
            log.info("new score off: %s", said)
            notify.send(cfg, "run", "The new score is off again", said, phone=True)
        elif len(part) == n:
            store._run("UPDATE changes SET state='kept', result=?, detail=? WHERE id=?", (f"Typical views: {d['before']:,.0f} before, {_typical(part):,.0f} in the last {n} clips. It stays.", json.dumps({**d, "looked": d["looked"] + 1, "before": _typical(part), "was": growth.side(part)}), row["id"]))
        elif row["state"] == "on" and now - row["started"] > TOO_LONG:         # few posts: watched on, but other changes need not wait
            store._run("UPDATE changes SET state='kept' WHERE id=?", (row["id"],))
    elif on:                                    # switched on by hand: watched in the same way
        store._run("INSERT INTO changes(level, kind, detail, text, started, state) VALUES(?,'score',?,?,?,'on')",
                   (SCORE, json.dumps({"looked": 0, "before": _typical(rows[-n:]) if rows else 0, "was": growth.side(rows[-n:]), "aud": audience.key(cfg)}), BY_HAND, now))
    elif (e := growth.last_exam(store, audience.key(cfg))) and e["passed"] and not score_away(store, now) and not _rows(store, "state='on' OR level=? AND ended>=?", (SCORE, e["at"])):
        _switch(cfg, True)
        _put(cfg, store, now, SCORE, "score", f"The new score passed its test, so it now ranks your clips. Its best third held {e['new']['top']} of {e['winners']} clips over 1,000 views, the usual score's best third {e['old']['top']}. "
             "It goes off by itself when views drop.", looked=0, before=_typical(rows[-n:]), was=growth.side(rows[-n:]))


# ---------------------------------------------------------------- the next step
def _fewer(cfg, store, rows, now: float) -> None:
    from . import growth
    store._run(f"UPDATE changes SET state='done', ended=COALESCE(ended,?) WHERE state='kept' AND level=2 AND {OF}", (now, audience.key(cfg)))       # the new one takes its place
    first, wait = measured(rows)
    say = lambda k: ", ".join(f"{a.lower()}: {b}" for a, b in k)      # noqa: E731
    _put(cfg, store, now, 2, "best only", f"At most {BEST_A_DAY} posts a day, the best ones." + (f" First: {say(first)}." if first else "") + (f" Last: {say(wait)}." if wait else "")
         + ("" if first or wait else " No kind of clip is clearly ahead yet, so the usual order stays."), cap=BEST_A_DAY, first=first, wait=wait, before=_typical(rows[-2 * N:]), was=growth.side(rows[-2 * N:]))


def _packaging(cfg, store, rows, used: set, now: float) -> bool:
    """Start the next test of level 3. False when all were tried."""
    from . import growth
    best = {}
    for r in rows:
        for k, v in growth.groups(r):
            best.setdefault(k, defaultdict(list))[v].append(r)
    top = lambda k, among=None: max((v for v, x in best.get(k, {}).items() if len(x) >= N and (among is None or v in among)), key=lambda v: _typical(best[k][v]), default=None)      # noqa: E731
    for kind in TRIALS:
        if kind in used:
            continue
        if kind == "layout":
            to, text = "full", "Half of the new clips fill the whole screen, without gameplay."
        elif kind == "gameplay":
            from . import gameplay
            have = [r["category"] for r in store._run("SELECT s.category, COUNT(*) n FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id WHERE p.state='on' AND p.uses=0 GROUP BY s.category HAVING n>=20 ORDER BY n DESC", (), "all") if r["category"] not in gameplay.off(cfg)]
            to = top("Gameplay", have) or next(iter(have), None)
            if len(have) < 2:           # nothing to choose from
                continue
            text = f"Half of the new clips get only this gameplay: {gameplay.CATEGORIES.get(to, to)}."
        elif kind == "title":
            usual = Counter(r.get("title") for r in rows[-30:]).most_common(1)[0][0]
            to = top("Title", [f for f in FORMS if f != usual]) or ("question" if usual != "question" else "statement")
            text = f"Half of the new clips get a title that is {FORMS[to]}."
        else:
            to = next((b for b in range(6) if growth.hours(b) == top("Posted (UTC)")), None)
            if to is None:              # not measured yet: the evening of the viewers
                from datetime import datetime
                from zoneinfo import ZoneInfo
                to = growth.block(datetime.fromtimestamp(now, ZoneInfo((a := audience.current(cfg))["tz"])).replace(hour=a["prime"]).timestamp())
            text = f"Half of the new clips wait for {growth.hours(to)} UTC. Clips that are hot now do not wait."
        _put(cfg, store, now, 3, kind, text, to=to)
        return True
    return False


def _streamers(cfg, store, rows, now: float) -> None:
    from . import config as C, growth
    g = defaultdict(list)
    for r in rows:
        g[r["key"]].append(r)
    star = {C.entry_key(r) for r in C.read_stream_entries(cfg)[0] if r.get("star")}
    judged = sorted((k for k, x in g.items() if len(x) >= N), key=lambda k: _typical(g[k]))
    weak = lambda k: _typical(g[k]) <= LESS * _typical([r for r in rows if r["key"] != k])      # noqa: E731
    out = [k for k in judged[:len(judged) // 3] if k not in star or weak(k)]            # a star protects only until 15 clips are clearly weak
    text = "Paused, because their clips brought the fewest views: " + ", ".join(g[k][-1]["streamer"] or k for k in out) + "." if out else \
        "No streamer is paused: that needs 3 streamers with 15 clips each."
    if cfg.scout.enabled:
        from . import scout
        with scout._edit(cfg) as (_rows_, st):
            st["next"] = 0
        text += " If they stay paused, Clipper looks for new streamers in their place." if out else " Clipper looks for new streamers now."
    else:
        text += " Clipper would look for new streamers, but that is switched off under Settings, Streams."
    _put(cfg, store, now, 4, "streamers", text, "on" if out else "done", pause=out, before=_typical(rows[-2 * N:]), was=growth.side(rows[-2 * N:]))


def _proposal(cfg, store, rows, now: float) -> None:
    from . import viewers
    line = next((x["text"] for x in viewers.load(cfg)["lines"] if x.get("id") == "yt-country"), "")
    lang = {v: x for v, x in ((v, [r for r in rows if r.get("language") == v]) for v in {r.get("language") for r in rows}) if v and len(x) >= N}
    nums = "; ".join(f"{v} titles: typical {_typical(x):,.0f} views from {len(x)} clips" for v, x in sorted(lang.items(), key=lambda kv: -_typical(kv[1])))
    _put(cfg, store, now, 5, "audience", "Four weeks missed the goal, so the viewers may be the wrong ones. " + (line.rstrip(".") + ". " if line else "YouTube has not told us yet where your viewers live. ")
         + (nums[0].upper() + nums[1:] + ". " if nums else "") + "You can choose another country or language under Settings, Viewers, or start a second channel. Clipper changes nothing here by itself.", "done")


def step(cfg, store, now: float | None = None) -> None:
    """One look: end what is measured, and only then, when the goal is still missed, start the next change."""
    from . import growth
    now, aud = now or time.time(), audience.key(cfg)
    rows = growth.results(store, aud=aud)
    for r in _rows(store, "state='on' AND level!=?", (SCORE,)):
        if r["aud"] == aud:
            _judge(store, r, rows, now)
        else:                                   # it gets no more clips, and while it is on nothing else can be compared
            _end(store, r, "undone", "You chose other viewers before it was measured, so it is taken back.", now)
    _score(cfg, store, rows, now)
    if any(r["aud"] == aud or r["level"] == SCORE for r in _rows(store, "state='on' OR level=? AND state='undone' AND result!=? AND ended>?", (SCORE, BY_USER, now - WEEK))):
        return                                  # after the new score went off by its results, the usual one gets a week first
    w = growth.week(store, now, aud)
    week = w["state"]
    past, own = [r for r in _rows(store, "level!=?", (SCORE,)) if r["aud"] == aud], json.dumps({"aud": aud})
    if week == "met":
        if past and past[-1]["state"] != "met":
            store._run("INSERT INTO changes(level, kind, text, started, state, detail) VALUES(0, 'met', 'The week reached the goal. Clipper stays with what it does now.', ?, 'met', ?)", (now, own))
        return
    if week != "missed" and not in_a_row(rows):
        return
    if week == "missed" and any(w["now"][k] > 0 and w["now"][k] >= growth.GOAL * w["before"][k] for k in ("typical", "average")) and not in_a_row(rows):
        return                                  # one of the two numbers made it. Views vary so much that acting here would be a false alarm in 2 of 3 weeks of a channel that really grows 25% a week, instead of 1 in 4
    if past and past[-1]["state"] == "met" and now - past[-1]["started"] < WEEK and not in_a_row(rows):
        return                                  # the goal is a weekly one: a met week is not a missed one the day after
    start = max((i + 1 for i, r in enumerate(past) if r["state"] == "met"), default=0)
    done = past[start:]                         # since the goal was last met
    level = max((r["level"] for r in done), default=0)
    began = min((r["started"] for r in done if r["level"] == level), default=0)
    no = lambda n: any(r["level"] == n and r["result"] == BY_USER and now - (r["ended"] or 0) < AWAY for r in past)      # noqa: E731
    if level <= 1:
        if why := faults(cfg, store, now):      # first the fault, then everything else
            text, told = " ".join(why.values()), next((r for r in reversed(past) if r["detail"].get("faults")), None)
            if told and told["state"] == "fault" and ({*why} <= {*told["detail"]["faults"]} or now - told["started"] < DAY):
                store._run("UPDATE changes SET text=? WHERE id=?", (text, told["id"]))         # the numbers of now, without a new notice
            elif not told or now - told["started"] >= DAY:
                store._run(f"UPDATE changes SET state='done', ended=? WHERE state='fault' AND {OF}", (now, aud))
                _put(cfg, store, now, 1, "fault", text, "fault", faults=[*why])
            return
        store._run(f"UPDATE changes SET state='done', ended=?, result='It is gone.' WHERE state='fault' AND {OF}", (now, aud))
        if not done or done[-1]["text"] != NO_FAULT:
            store._run("INSERT INTO changes(level, kind, text, started, state, detail) VALUES(1, 'fault', ?, ?, 'done', ?)", (NO_FAULT, now, own))
        level, began = 2, 0
        if not no(2):
            return _fewer(cfg, store, rows, now)
    lately = {r["kind"] for r in past if r["level"] == 3 and (r in done or r["state"] == "kept" or r["result"] == BY_USER and now - (r["ended"] or 0) < AWAY)}
    if level == 3 and now - began < WEEK or level == 2 and now - began >= WEEK:
        if _packaging(cfg, store, rows, lately, now):
            return
        level = 3
    if now - began < WEEK:
        return
    if level == 3 and not no(4):
        _streamers(cfg, store, rows, now)
    elif level in (3, 4):
        _proposal(cfg, store, rows, now)


NO_FAULT = "No technical fault found. Clipper cannot see copyright claims or limits on the channel: look at them in YouTube Studio."


def news(store, now: float) -> dict | None:
    """What Clipper changed by itself in the last 3 days, the newest only: {"text", "at"} for the start page."""
    r = (_rows(store, "MAX(started, IFNULL(ended, 0))>? AND level BETWEEN 1 AND 6 AND state!='done' AND IFNULL(result,'')!=?", (now - 3 * DAY, BY_USER)) or [None])[-1]
    return {"text": r["result"] if r["state"] == "undone" and r["level"] == SCORE else r["text"] + (" " + r["result"] if r["result"] else ""), "at": r["ended"] or r["started"]} if r else None


def view(store) -> list[dict]:
    """The newest first, for the page."""
    return [{**{k: r[k] for k in ("id", "level", "text", "started", "ended", "state", "result")}, "rule": RULE.get(r["level"], "") if r["state"] == "on" else ""} for r in _rows(store)][::-1][:20]
