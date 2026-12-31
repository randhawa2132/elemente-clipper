"""What Clipper does when a week misses the goal: one change at a time, measured on clips over 48 hours, taken back when it did not help."""
from __future__ import annotations

import json

import pytest

from clipper import config, growth, growth_page, levels, posting, trends
from test_growth import put
from test_pace import DAY, HOUR, World


@pytest.fixture
def w(cfg, monkeypatch):
    growth._kept.clear()
    monkeypatch.setattr(growth, "FIXED", 0.0)
    monkeypatch.setattr(trends, "api_key", lambda c: "k")
    monkeypatch.setattr(cfg.scout, "enabled", False)
    return World(cfg, monkeypatch)


N = iter(range(10 ** 6))


def fill(w, days_ago, views, n=15, **k):
    out = [put(w.store, next(N), w.now - days_ago * DAY + i, views, **k) for i in range(n)]
    growth.facts(w.cfg, w.store)
    return out


def bad_week(w):
    fill(w, 10, 100)
    fill(w, 3, 100)


def states(w):
    return [(r["level"], r["state"]) for r in levels._rows(w.store)]


def later(w, days):
    w.now += days * DAY


def test_nothing_happens_without_enough_clips_or_when_the_goal_is_met(w):
    fill(w, 10, 100, n=14)
    fill(w, 3, 60, n=14)
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == [] and levels.rules(w.store) == {"cap": None, "first": [], "wait": [], "pause": []}
    fill(w, 10, 100, n=1)
    fill(w, 3, 900, n=15)
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == []


def test_ten_clips_under_half_count_nine_do_not(w):
    fill(w, 10, 100)
    fill(w, 3, 40, n=9)
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == []
    fill(w, 2.5, 40, n=1)
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == [(1, "done"), (2, "on")]


def test_a_fault_comes_first(w, monkeypatch):
    bad_week(w)
    monkeypatch.setattr(levels, "faults", lambda *a: {"captions": "New clips get no captions: No ElevenLabs key is saved."})
    levels.step(w.cfg, w.store, w.now)
    levels.step(w.cfg, w.store, w.now + HOUR)
    assert states(w) == [(1, "fault")], "said once, nothing else is changed"
    monkeypatch.setattr(levels, "faults", lambda *a: {})
    levels.step(w.cfg, w.store, w.now + 2 * HOUR)
    assert states(w) == [(1, "done"), (1, "done"), (2, "on")]


def test_faults_are_found_in_the_clips(w):
    for i in range(10):
        w.clip(check={"why": "the picture stands still" if i < 4 else "", "frozen": 0}, captions=0, words=12)
    got = " ".join(levels.faults(w.cfg, w.store, w.now).values())
    assert "4 of 10 new clips failed the picture check" in got and "10 of 10 new clips with speech have no captions" in got


def test_one_kind_of_fault_is_told_once_however_the_numbers_change(w):
    bad_week(w)
    for _ in range(4):
        w.clip(check={"why": "the picture stands still for 9 seconds"})
    for i in range(36):                 # 12 hours, a new clip each time
        w.clip(check={"why": f"the picture stands still for {i / 10} seconds" if i % 2 else "", "frozen": 0})
        levels.step(w.cfg, w.store, w.now)
        w.now += 1200
    rows = [r for r in levels._rows(w.store) if r["state"] == "fault"]
    assert w.notices.count("run") == 1 and len(rows) == 1, "the page keeps one line"
    assert "of 40 new clips" in rows[0]["text"], "with the numbers of now"


def test_another_kind_of_fault_is_told_the_next_day(w, monkeypatch):
    bad_week(w)
    now = {"sound": "10 of the last 20 posts begin without sound."}
    monkeypatch.setattr(levels, "faults", lambda *a: now)
    for h in range(72):
        if h == 5:
            now = {**now, "posts": "YouTube did not take 3 posts."}
        if h == 40:
            now = {"posts": "YouTube did not take 4 posts."}
        levels.step(w.cfg, w.store, w.now + h * HOUR)
        assert w.notices.count("run") == (1 if h < 24 else 2), h


@pytest.mark.parametrize("level,then", [(2, 3), (4, 5)])
def test_a_level_the_user_took_back_stays_away_for_60_days(w, level, then):
    bad_week(w)
    levels._put(w.cfg, w.store, w.now - 9 * DAY, level, "x", "t", cap=10, pause=["youtube-a"], before=100)
    assert levels.undo(w.store, levels._rows(w.store)[-1]["id"], w.now - 9 * DAY)
    w.store._run("INSERT INTO changes(level, kind, text, started, state) VALUES(0, 'met', '', ?, 'met')", (w.now - 8.5 * DAY,))
    if level == 4:
        levels._put(w.cfg, w.store, w.now - 8 * DAY, 3, "layout", "x", "undone")
    levels.step(w.cfg, w.store, w.now)
    new = [r["level"] for r in levels._rows(w.store) if r["started"] >= w.now]
    assert level not in new and new[-1] == then
    w.store._run("DELETE FROM changes WHERE started>=?", (w.now,))
    w.store._run("UPDATE changes SET ended=? WHERE level=?", (w.now - 61 * DAY, level))
    levels.step(w.cfg, w.store, w.now)
    assert levels._rows(w.store)[-1]["level"] == level, "after 60 days it may come again"


def test_all_clips_of_a_weak_kind_still_go_out(w):
    """The review: no event for 5 days, so every clip was of the kind that waits, and none went out."""
    levels._put(w.cfg, w.store, w.now, 2, "best only", "t", cap=10, first=[], wait=[["Event", "no event"], ["Length", "under 15 s"]], before=100)
    n = len(w.sent)
    w.run(5, [(w.now + i * 1.2 * HOUR, {"key": f"youtube-{'abcd'[i % 4]}"}) for i in range(100)])
    assert 40 <= len(w.sent) - n <= 50, "10 a day"
    assert "run" not in w.notices[1:]


def test_level_two_is_for_youtube_only(w):
    levels._put(w.cfg, w.store, w.now, 2, "best only", "t", cap=10, before=100)
    lim = {"limits": {"posts_per_day": 25}}
    assert posting.cap_today({**w.acct(), **lim}, w.store, w.now) == 10
    assert posting.cap_today({"id": "ig-a", "platform": "instagram", **lim}, w.store, w.now) == 25


def test_level_two_posts_fewer_and_puts_what_was_measured_first(w):
    fill(w, 10, 100, key="youtube-a")
    fill(w, 3, 10, key="youtube-a")
    fill(w, 3, 150, key="youtube-b")
    for c in ("youtube-a", "youtube-b"):
        w.store._run("UPDATE posts SET features=json_set(features,'$.streamer',?) WHERE json_extract(features,'$.key')=?", (c, c))
    levels.step(w.cfg, w.store, w.now)
    r = levels._rows(w.store)[-1]
    assert r["level"] == 2 and ["Streamer", "youtube-b"] in r["detail"]["first"] and ["Streamer", "youtube-a"] in r["detail"]["wait"]
    assert posting.cap_today({**w.acct(), "limits": {"posts_per_day": 30}}, w.store, w.now) == 10
    a, b = w.clip("youtube-a", 9), w.clip("youtube-b", 5)
    q = {c["id"]: why for c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now)}
    assert q == {a: "", b: ""} and list(q) == [b, a], "last, never blocked: when nothing better waits it goes out"
    assert levels.undo(w.store, r["id"]) and not levels.undo(w.store, r["id"])
    assert posting.cap_today({**w.acct(), "limits": {"posts_per_day": 30}}, w.store, w.now) == 30
    assert all(not why for _c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now))


@pytest.mark.parametrize("views,state", [(30, "undone"), (95, "undone"), (100, "kept")])
def test_a_change_is_judged_after_15_clips(w, views, state):
    bad_week(w)
    levels.step(w.cfg, w.store, w.now)
    later(w, 4)
    fill(w, 3, views, n=14)
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1] == (2, "on"), "14 clips decide nothing"
    fill(w, 3, views, n=1)
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[1] == (2, state) and len(states(w)) == 2, "and the next level waits for its week"


def test_level_three_tries_one_thing_on_half_of_the_clips(w):
    bad_week(w)
    levels.step(w.cfg, w.store, w.now)
    w.store._run("UPDATE changes SET state='kept' WHERE level=2")
    later(w, 8)
    fill(w, 10, 100)
    fill(w, 3, 100)
    levels.step(w.cfg, w.store, w.now)
    r = levels._rows(w.store)[-1]
    assert (r["level"], r["kind"], r["state"]) == (3, "layout", "on")
    arms = [levels.trial(w.store, f"c{i}", "layout")["arm"] for i in range(200)]
    assert 70 < arms.count("new") < 130 and levels.trial(w.store, "c1", "title") is None
    for arm, v in (("new", 100), ("old", 100)):
        fill(w, 2.5, v, ai={"trial": {"id": r["id"], "arm": arm}})
    levels.step(w.cfg, w.store, w.now)
    rows = levels._rows(w.store)
    assert rows[-2]["state"] == "undone" and "Not clearly better" in rows[-2]["result"]
    assert (rows[-1]["kind"], rows[-1]["state"], rows[-1]["detail"]["to"]) == ("title", "on", "question"), "the next one, still one at a time"
    for arm, v in (("new", 300), ("old", 100)):
        fill(w, 2.4, v, ai={"trial": {"id": rows[-1]["id"], "arm": arm}})
    levels._judge(w.store, rows[-1], growth.results(w.store), w.now)
    assert {levels.trial(w.store, f"c{i}", "title")["arm"] for i in range(20)} == {"new"}, "kept: every clip gets it"


def test_the_hours_test_holds_only_its_half_and_nothing_hot(w):
    levels._put(w.cfg, w.store, w.now - 1, 3, "hours", "x", to=(growth.block(w.now) + 2) % 6)
    for i in range(12):
        w.clip(id=f"n{i}")
    hot = w.clip(star=True, setting="outside")
    q = {c["id"]: why for c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now)}
    assert q[hot] == "" and 2 <= sum("test of better hours" in x for x in q.values()) <= 10
    w.now += 8 * HOUR
    assert not any("test of better" in why for *_x, why in posting.queue(w.cfg, w.acct(), w.store, w.now))


def test_levels_four_and_five(w):
    for k, v in (("youtube-a", 10), ("youtube-b", 100), ("youtube-c", 100)):
        fill(w, 10, 100, key=k)
        fill(w, 3, v, key=k)
    levels._put(w.cfg, w.store, w.now - 8 * DAY, 3, "layout", "x", "undone")
    levels.step(w.cfg, w.store, w.now)
    r = levels._rows(w.store)[-1]
    assert r["level"] == 4 and r["detail"]["pause"] == ["youtube-a"] and "switched off" in r["text"]
    a = w.clip("youtube-a", 9)
    assert "paused" in {c["id"]: why for c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now)}[a]
    levels.undo(w.store, r["id"])
    later(w, 8)
    fill(w, 10, 100)
    fill(w, 3, 90)
    before = json.dumps([dict(x) for x in w.store._run("SELECT id, status FROM clips", (), "all")])
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1] == (5, "done") and "changes nothing here by itself" in levels._rows(w.store)[-1]["text"]
    assert before == json.dumps([dict(x) for x in w.store._run("SELECT id, status FROM clips", (), "all")])
    later(w, 8)
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1][0] == 5, "after the proposal it waits for the user"


def test_a_week_that_meets_the_goal_ends_it(w):
    bad_week(w)
    levels.step(w.cfg, w.store, w.now)
    w.store._run("UPDATE changes SET state='kept' WHERE level=2")
    w.store._run("UPDATE results SET views=500 WHERE clip_id IN (SELECT clip_id FROM posts WHERE posted_wall>?)", (w.now - 5 * DAY,))
    levels.step(w.cfg, w.store, w.now)
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == [(1, "done"), (2, "kept"), (0, "met")]
    w.store._run("UPDATE results SET views=100")
    levels.step(w.cfg, w.store, w.now + DAY)
    assert growth.week(w.store, w.now + DAY)["state"] == "missed" and len(states(w)) == 3, "a day later it is not a missed week"
    later(w, 7.5)
    fill(w, 10, 100)
    fill(w, 3, 100)
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1][0] == 2, "a week later it is"


# ---------------------------------------------------------------- old clips, the test of the new score, hours
def test_clips_from_before_the_repair_are_never_compared(w, monkeypatch):
    monkeypatch.setattr(growth, "FIXED", w.now - 5 * DAY)
    fill(w, 10, 5000, n=20)
    new = fill(w, 3, 50, n=16)
    assert {r["clip_id"] for r in growth.results(w.store)} == set(new)
    assert growth.week(w.store, w.now)["state"] == "early" and growth.before(w.store)["typical"] == 5000
    assert growth.record(w.store)["views"] == 5000 and growth.record(w.store)["new"][0]["best"] == 50
    d = growth_page.get(w.cfg, w.store)
    assert d["before"]["n"] == 20 and d["clean"] == 16 and "at 60 clips" in d["test"] and "Not tested yet" in d["test"]


def test_the_exam_runs_every_60_clips_and_switches_nothing(w, monkeypatch):
    seen = []
    passes = {180}
    monkeypatch.setattr(growth, "exam", lambda rows, skip=0, sure=0: seen.append((len(rows), skip, sure)) or
                        {"n": 60, "passed": len(rows) in passes, "winners": 6, "new": {"top": 5}, "old": {"top": 2}, "hour": {"top": 2}})
    for i in range(59):
        put(w.store, next(N), w.now - 60 * DAY + i * DAY / 4, 10 + i % 7)
    growth.facts(w.cfg, w.store)
    assert growth.examine(w.store, w.now) is None
    assert "1 more" in growth_page.get(w.cfg, w.store)["test"]
    fill(w, 3, 10, n=3)
    growth.examine(w.store, w.now)
    e = growth.examine(w.store, w.now)
    assert [x[:2] for x in seen] == [(60, 0)] and e["clips"] == 60 and not e["passed"] and not w.notices
    fill(w, 2.5, 10, n=60)
    e = growth.examine(w.store, w.now)
    assert [x[:2] for x in seen[1:]] == [(120, 60)] and e["clips"] == 120, "only clips the first test did not have"
    d = growth_page.get(w.cfg, w.store)
    assert "Test at 120 clips: not passed" in d["test"] and "at 180 clips" in d["test"] and "58 more" in d["test"] and not d["offer"]
    fill(w, 2.4, 10, n=60)
    for _ in range(2):
        e = growth.examine(w.store, w.now)
    assert e["clips"] == 180 and e["passed"] and not w.notices
    assert [x[2] for x in seen] == sorted(x[2] for x in seen) and seen[2][2] > seen[1][2], "the more tests, the surer each has to be"
    assert w.cfg.youtube.new_choice is False and growth_page.get(w.cfg, w.store)["offer"], "levels.step switches it on"


def passed(w, n=60, ago=3.0, views=100, ok=True):
    fill(w, ago, views, n=n)
    w.store._run("INSERT INTO score_exams VALUES(?,?,?,?)", ("indian-gaming", n, w.now, json.dumps({"n": n, "passed": ok, "winners": 6, "new": {"top": 5}, "old": {"top": 2}, "hour": {"top": 2}})))


def score(w, hours=0.0):
    """(is it on in the saved settings, states of its rows) after one look."""
    w.now += hours * HOUR
    levels.step(w.cfg, w.store, w.now)
    saved = (config.read_settings_overrides().get("youtube") or {}).get("new_choice", False)
    assert saved == w.cfg.youtube.new_choice
    return saved, [r["state"] for r in levels._rows(w.store, "level=6")]


def test_the_new_score_goes_on_by_itself_after_a_pass_and_is_told_once(w):
    passed(w, ok=False)
    assert score(w) == (False, []) and not w.notices
    passed(w, n=61)
    assert score(w) == (True, ["on"]) and w.notices == ["run"]
    for _ in range(5):
        assert score(w, 1 / 3) == (True, ["on"])
    assert w.notices == ["run"] and not growth_page.get(w.cfg, w.store)["offer"]


def test_the_new_score_waits_for_a_change_that_is_measured_and_goes_before_the_next(w):
    bad_week(w)
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1] == (2, "on")
    passed(w)
    w.store._run("UPDATE results SET read_wall=0")
    w.store._run("UPDATE changes SET started=? WHERE level=2", (w.now,))
    assert score(w) == (False, []), "one change at a time"
    w.store._run("UPDATE changes SET state='kept' WHERE level=2")
    assert score(w) == (True, ["on"])
    n = len(states(w))
    score(w, 9 * 24)
    assert len(states(w)) == n, "and the ladder waits for it"


@pytest.mark.parametrize("views,end", [(100, "kept"), (85, "kept"), (60, "undone")])
def test_the_new_score_is_judged_every_60_clips(w, views, end):
    passed(w)
    score(w)
    later(w, 4)
    fill(w, 3, views, n=59)
    assert score(w) == (True, ["on"]), "59 clips decide nothing"
    fill(w, 3, views, n=1)
    on = end == "kept"
    told = lambda: len(w.notices) - sum(n in (2, 3, 4, 5) for n, _s in states(w))       # noqa: E731  (without those of the ladder)
    assert score(w) == (on, [end]) and told() == (1 if on else 2)
    if on:                                      # good at first, worse later
        later(w, 4)
        fill(w, 3, 60, n=60)
        assert score(w) == (False, ["undone"]) and told() == 2
    n = len(states(w))
    assert score(w, 24)[0] is False and len(states(w)) == n, "the usual score gets a week before the ladder goes on"


def test_ten_very_weak_clips_end_the_new_score_at_once(w):
    passed(w)
    score(w)
    later(w, 4)
    fill(w, 3, 40, n=9)
    assert score(w)[0]
    fill(w, 2.9, 40, n=1)
    assert score(w) == (False, ["undone"])


def test_the_new_score_never_flips_back_and_forth(w):
    passed(w)
    score(w)
    later(w, 4)
    fill(w, 3, 10, n=60)
    assert not score(w)[0]
    flips = 0
    for d in range(59):                         # it passes every exam, but was switched off
        later(w, 1)
        if d % 3 == 0:
            passed(w, n=200 + d)
        flips += score(w)[0]
    assert flips == 0 and growth_page.get(w.cfg, w.store)["away"] > w.now
    later(w, 2)
    assert not score(w)[0] or w.store._run("SELECT MAX(at) a FROM score_exams", (), "one")["a"] > levels._rows(w.store, "level=6")[0]["ended"]
    w.store._run("DELETE FROM score_exams")
    assert score(w)[0] is True, "it was on"


@pytest.mark.parametrize("how", ["switch", "take it back"])
def test_what_the_user_does_by_hand_stays(w, how):
    passed(w)
    config.update_settings({"youtube": {"new_choice": True}}, w.cfg.path)
    w.cfg.youtube.new_choice = True
    assert score(w) == (True, ["on"]) and not w.notices, "the user knows it"
    if how == "switch":
        config.update_settings({"youtube": {"new_choice": False}}, w.cfg.path)
        w.cfg.youtube.new_choice = False
    else:
        assert levels.undo(w.store, levels._rows(w.store, "level=6")[0]["id"], w.now, cfg=w.cfg)
    for _ in range(50):
        assert score(w, 24) == (False, ["undone"])
    assert not w.notices[1:] or "run" in w.notices


def test_equal_clips_go_out_in_the_hours_they_drew(w):
    ids = [w.clip() for _ in range(40)]
    first = posting.rank(w.cfg, w.acct(), w.store, w.now)[0][0]["id"]
    assert growth.drawn(first) == growth.block(w.now)
    assert len({growth.drawn(i) for i in ids}) == 6
    best = w.clip(score=8)
    assert posting.rank(w.cfg, w.acct(), w.store, w.now)[0][0]["id"] == best, "only between equals"


def test_the_start_page_tells_what_changed_for_three_days(w, cfg):
    assert levels.news(w.store, w.now) is None
    passed(w)
    score(w)
    assert "now ranks your clips" in levels.news(w.store, w.now)["text"]
    later(w, 4)
    assert levels.news(w.store, w.now) is None
    fill(w, 3, 10, n=60)
    score(w)
    assert "is off again" in levels.news(w.store, w.now)["text"]
    assert not any(x in levels.news(w.store, w.now)["text"] for x in ("None", "  "))


@pytest.mark.parametrize("views,paused", [(60, True), (90, False)])
def test_a_star_protects_only_a_streamer_who_is_not_clearly_weak(w, monkeypatch, views, paused):
    monkeypatch.setattr(config, "read_stream_entries", lambda c: ([{"url": "https://www.youtube.com/@a", "star": True}], True))
    key = config.entry_key({"url": "https://www.youtube.com/@a"})
    for k, v in ((key, views), ("youtube-b", 100), ("youtube-c", 100)):
        fill(w, 3, v, key=k)
    rows = growth.results(w.store)
    levels._streamers(w.cfg, w.store, rows, w.now)
    r = levels._rows(w.store)[-1]
    assert r["detail"]["pause"] == ([key] if paused else []) and len(w.notices) == 1
    levels.undo(w.store, r["id"])
    assert levels.rules(w.store)["pause"] == [] and len(w.store.list()) == 45


# ---------------------------------------------------------------- one comparison at a time, its rule and its guard
def test_a_change_with_more_views_but_less_watched_is_taken_back(w):
    levels._put(w.cfg, w.store, w.now - 5 * DAY, 3, "title", "x", to="question")
    r = levels._rows(w.store)[-1]
    for arm, views, watched in (("new", 300, 60), ("old", 100, 80)):
        fill(w, 2.5, views, ai={"trial": {"id": r["id"], "arm": arm}})
        w.store._run("INSERT INTO insights(video_id, clip_id, numbers, read_wall) SELECT remote_id, clip_id, ?, 0 FROM posts WHERE remote_id NOT IN (SELECT video_id FROM insights)", (json.dumps({"averageViewPercentage": watched}),))
    assert "20% more" in levels.view(w.store)[0]["rule"], "the rule is on the page while it runs"
    levels._judge(w.store, r, growth.results(w.store), w.now)
    r = levels._rows(w.store)[-1]
    assert r["state"] == "undone" and "300 with the change" in r["result"] and "60% against 80%" in r["result"]


def test_only_one_thing_is_compared_at_a_time(w):
    from clipper import message
    face = {"setting": "outside", "event": "x", "face": [0.1, 0.1, 0.2, 0.4]}
    w.store._run(message._TABLE)
    may = lambda: [k for k in ("layout", "card") if levels.may_test(w.store, k, w.now)]      # noqa: E731
    assert may() == ["layout", "card"]
    w.store._run("INSERT INTO message_turns(clip_id, streamer, side, state, created_wall) VALUES('m','a','with','done',?)", (w.now - DAY,))
    assert may() == ["card"] and growth.turn(w.cfg, w.store, "x1", face, "a") == ""
    levels._put(w.cfg, w.store, w.now, 3, "title", "x", to="question")
    assert may() == [], "a change of the ladder goes first"
    w.store._run("UPDATE changes SET state='undone'")
    assert levels.may_test(w.store, "layout", w.now + 22 * DAY) and not levels.may_test(w.store, "card", w.now + 22 * DAY), "after three weeks the next one"


def test_the_ladder_waits_for_nothing_but_stops_the_others(w):
    """A running change of the ladder is never mixed with a new turn of full screen against gameplay."""
    levels._put(w.cfg, w.store, w.now, 2, "", "x", cap=10, first=[], wait=[], before=1)
    assert growth.turn(w.cfg, w.store, "x1", {"setting": "outside", "event": "x", "face": [0.1, 0.1, 0.2, 0.4]}, "a") == ""


def test_a_week_in_which_one_number_made_it_starts_nothing(w):
    fill(w, 10, 100)
    fill(w, 3, 100, n=14)
    fill(w, 3, 5000, n=1)                # the typical clip stands still, the average rose
    assert growth.week(w.store, w.now)["state"] == "missed", "the page still calls it a miss"
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == []
    w.store._run("UPDATE results SET views=100")
    levels.step(w.cfg, w.store, w.now)
    assert states(w)[-1][0] == 2
