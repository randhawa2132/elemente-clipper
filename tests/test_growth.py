"""Results of our posts and what follows from them: readings, the fast lane, freshness, the layout test, the goal, the new score."""
from __future__ import annotations

import json
import random

import pytest

from clipper import ai, growth, growth_page, levels, posting, trends, youtube
from clipper.store import Store
from test_pace import DAY, HOUR, START, World


@pytest.fixture
def world(cfg, monkeypatch):
    growth._kept.clear()
    monkeypatch.setattr(growth, "FIXED", 0.0)              # the tests live before the repair of the frozen start
    monkeypatch.setattr(trends, "api_key", lambda c: "k")
    return lambda **k: World(cfg, monkeypatch, **k)


def put(store, i, at, views, age=48, key="youtube-a", likes=1, **clip):
    """A posted clip with one reading."""
    cid, vid = f"p{i}", f"video{i:06d}"
    ai_ = clip.pop("ai", {})
    store.add_clip(cid, key, "clip.mp4", "", f"Title {i}", "", {}, created_wall=at - HOUR, stream_key=key, status="uploaded", ai_json=json.dumps(ai_), **clip)
    store.backfill_post(cid, "yt-a", "youtube", vid, "u", at)
    if views is not None:
        store._run("INSERT INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES(?,?,?,?,?,?,?)", (vid, cid, "yt-a", age, views, likes, at + age * HOUR))
    return cid


# ---------------------------------------------------------------- readings
def test_readings_come_at_their_age_in_cheap_calls(world, cfg, monkeypatch):
    w = world()
    calls = []

    def api(key, endpoint, params):
        ids = params["id"].split(",")
        calls.append((endpoint, len(ids)))
        return {"items": [{"id": v, "statistics": {"viewCount": "7", **({} if v.endswith("1") else {"likeCount": "2"})}} for v in ids if not v.endswith("9")]}
    monkeypatch.setattr(trends, "_api", api)
    for i in range(60):
        put(w.store, i, w.now, None)
    fixed = lambda: w.store._run("SELECT COUNT(*) n FROM results WHERE age>0 AND views IS NOT NULL", (), "one")["n"]      # noqa: E731
    for hours, want in ((1, 0), (3.2, 1), (3.6, 1), (5, 1), (7, 2), (9, 2), (13, 3), (25, 4), (49, 5), (100, 5), (170, 6)):
        growth.read(cfg, w.store, w.now + hours * HOUR)
        assert fixed() == 54 * want, hours
    assert {e for e, _n in calls} == {"videos"} and len(calls) <= 22, "50 posts in one call"
    assert w.store._run("SELECT likes FROM results WHERE video_id='video000001' AND age=48", (), "one")["likes"] is None, "hidden likes are not 0"
    assert not w.store._run("SELECT 1 FROM results WHERE video_id='video000009' AND views IS NOT NULL", (), "all"), "a video that is gone has no number, not 0 views"
    assert trends._quota(cfg)["by"]["results"]["used"] == len(calls) and trends._quota(cfg)["searches"] == 0


def test_no_number_is_kept_over_30_days(world, cfg, monkeypatch):
    w = world()
    monkeypatch.setattr(trends, "_api", lambda k, e, p: {"items": [{"id": v, "statistics": {"viewCount": "5", "likeCount": "1"}} for v in p["id"].split(",")]})
    put(w.store, 1, w.now - 20 * DAY, None)
    for d in (0, 1, 29, 31, 62):
        growth.read(cfg, w.store, w.now + d * DAY)
        rows = w.store._run("SELECT age, read_wall FROM results", (), "all")
        assert {r["age"] for r in rows} == {growth.LATE, growth.NOW} and min(r["read_wall"] for r in rows) >= w.now + (d - 30) * DAY, d


def test_posts_between_two_ages_are_read_once_at_their_own_age(world, cfg, monkeypatch):
    """After the switch most posts are 3 to 7 days old. The goal has to know the best of them at once."""
    w = world()
    views = {"video000001": 17581, "video000002": 7867}
    calls = []
    monkeypatch.setattr(trends, "_api", lambda k, e, p: calls.append(p["id"]) or {"items": [{"id": v, "statistics": {"viewCount": str(views[v]), "likeCount": "1"}} for v in p["id"].split(",") if v in views]})
    put(w.store, 1, w.now - 4 * DAY, None)
    put(w.store, 2, w.now - 9 * DAY, None)
    put(w.store, 3, w.now - 5 * DAY, None)          # gone from YouTube
    put(w.store, 4, w.now - 1 * HOUR, None)
    growth.facts(cfg, w.store)
    assert growth.read(cfg, w.store, w.now) == 2
    r = growth.record(w.store)
    assert (r["views"], r["goal"]) == (17581, 21097) and growth.best(w.store)[0]["views"] == 17581
    assert "video000001" not in {x["video_id"] for x in growth.results(w.store)}, "it is no reading at 48 hours, so nothing is compared with it"
    assert not growth.follows(w.store, w.now) and all(x["age"] is None or x["age"] >= 0 for x in r["new"])
    n = len(calls)
    assert growth.read(cfg, w.store, w.now + HOUR) == 0 and {*calls[n].split(",")} == {"video000003", "video000004", "video000001", "video000002"}, "(1 and 2 are only asked along) the one that is gone is asked for a second time to be sure, the young one every hour"
    growth.read(cfg, w.store, w.now + 3.1 * DAY)
    assert [r["views"] for r in w.store._run("SELECT views FROM results WHERE age=168 AND video_id='video000001'", (), "all")] == [17581], "and its reading at 7 days still comes"


def test_no_key_and_no_quota_say_nothing_and_break_nothing(world, cfg, monkeypatch):
    w = world()
    put(w.store, 1, w.now - 3.1 * HOUR, None)
    monkeypatch.setattr(trends, "_api", lambda *a: (_ for _ in ()).throw(trends.ApiError("boom")))
    assert growth.read(cfg, w.store, w.now) == 0
    monkeypatch.setattr(trends, "api_key", lambda c: None)
    assert growth.read(cfg, w.store, w.now) == 0


def test_facts_are_kept_as_they_were_when_posted(world, cfg):
    w = world()
    a = w.clip("vod-youtube-a", brain=1, setting="outside", face=[0.1, 0.1, 0.2, 0.3], title_lang="english")
    w.worker.tick()
    growth.facts(cfg, w.store)
    f = json.loads(w.store.get_post(a, "yt-a")["features"])
    assert (f["key"], f["score"], f["face"], f["topic"], f["language"], f["before"]) == ("youtube-a", 6.0, 0.3, "outside", "english", 0) and f["playbook"]
    w.store._run("UPDATE clips SET score=9")
    growth.facts(cfg, w.store)
    assert json.loads(w.store.get_post(a, "yt-a")["features"])["score"] == 6.0


# ---------------------------------------------------------------- the fast lane and freshness
def test_a_hot_clip_goes_first_and_early_but_never_within_25_minutes(world):
    w = world(min_gap_min=5)
    w.clip("youtube-b", 9)
    w.worker.tick()
    t0 = w.sent[0][0]
    w.clip("youtube-b", 9)
    hot = w.clip("youtube-a", 5, star=True, event="airport", setting="outside")
    w.run(0.03, step=30)
    assert w.sent[1][1] == hot and 25 * 60 <= w.sent[1][0] - t0 <= 27.5 * 60
    normal = posting.next_slot(w.acct(), w.store, w.now)[0]
    assert normal > w.now, "the others wait for their normal turn"
    w.run(1)
    walls = [t for t, _ in w.sent]
    assert min(b - a for a, b in zip(walls, walls[1:])) >= 25 * 60


def test_a_hot_clip_does_not_break_the_daily_number(world):
    w = world(posts_per_day=3)
    for i in range(12):
        w.clip("youtube-a", star=True, setting="outside")
    w.run(0.9, supply=[(w.now + h * HOUR, {"star": True, "setting": "outside"}) for h in range(20)])
    assert len(w.sent) == 3


def test_a_hot_clip_goes_out_in_the_quiet_hours_and_a_usual_one_waits(world):
    """New Year in Dubai is 01:30 at night in India."""
    w = world()                                     # quiet from 02:00 to 06:00 in India
    w.now += 20 * HOUR                              # 02:30
    usual, hot = w.clip("youtube-b", 9), w.clip("youtube-a", 5, star=True, event="new year", setting="outside")
    assert "about {time}" in w.pace()["why"] and w.pace()["at"] <= w.now
    w.run(1 / 24)
    assert [i for _t, i in w.sent] == [hot]
    assert "quiet hours" in w.pace()["why"]
    w.run(6 / 24)
    assert [i for _t, i in w.sent] == [hot, usual]


def test_clips_of_one_streamer_stop_at_the_number_of_the_account_and_never_block_a_big_moment(world, monkeypatch):
    w = world(per_streamer_daily=8)
    for _ in range(12):
        w.clip("youtube-a", 6)
    w.run(0.8)
    assert len(w.sent) == 8 and any("already has 8 posts" in why for *_x, why in posting.queue(w.cfg, w.acct(), w.store, w.now))
    w.clip("youtube-a", 6, star=True, event="airport")
    w.worker.tick()
    assert len(w.sent) == 9, "something big still goes out"
    for _ in range(12):
        w.clip("youtube-a", 6)
    monkeypatch.setattr(growth, "follows", lambda store, now, aud=None: {"youtube-a": {"title": "t"}})
    w.run(0.4)
    assert len(w.sent) > 12, "and so do more clips of a winner"


@pytest.mark.parametrize("ago,event,hot", [(5, "MrBeast", True), (5, "", False), (30, "MrBeast", False)])
def test_a_big_event_in_a_past_stream_is_hot_for_a_day(world, ago, event, hot):
    w = world()
    c = w.store.get(w.clip("vod-youtube-a", 6, origin="vod", star=True, event=event, setting="outside", at_=0))
    c["ai_json"] = json.dumps({**json.loads(c["ai_json"]), "at": w.now - ago * HOUR})
    assert growth.hot(c, w.now, {}) is hot


def test_a_video_that_vanished_is_told_once_and_only_when_it_is_sure(world, cfg, monkeypatch):
    w, away, fail = world(), set(), []

    def api(key, endpoint, params):
        if fail:
            raise trends.ApiError(500, "down") if fail[0] == "error" else KeyError()
        return {"items": [{"id": v, "statistics": {"viewCount": "7"}} for v in params["id"].split(",") if v not in away]}
    monkeypatch.setattr(trends, "_api", api)
    monkeypatch.setattr(trends, "api_key", lambda c: "k")
    for i in range(14):                             # ten of them were gone before Clipper looked for the first time
        put(w.store, i, w.now - (30 * DAY if i < 10 else 3 * HOUR), None)
    away |= {f"video{i:06d}" for i in range(10)}
    growth.facts(cfg, w.store)

    def look(hours):
        w.now += hours * HOUR
        growth.read(cfg, w.store)
        return len(growth.gone(w.store, w.now - 7 * DAY)), len(growth.gone(w.store, w.now - 7 * DAY, seen=True))
    assert look(0) == (0, 0), "one answer is not enough"
    assert look(0.4) == (10, 0) and "gone" not in levels.faults(cfg, w.store, w.now)
    away |= {f"video{i:06d}" for i in range(10, 13)}
    fail.append("error")
    assert look(3) == look(0.4) == (10, 0), "a failed call is not a missing video"
    fail.clear()
    assert look(0.1) == (10, 0) and look(0.4) == (13, 3)
    assert "3 videos vanished" in levels.faults(cfg, w.store, w.now)["gone"] and w.notices == []
    growth.deleted_by_user(w.store)
    assert look(0.4) == (0, 0) and "gone" not in levels.faults(cfg, w.store, w.now), "the user said: I deleted them"
    put(w.store, 14, w.now - 3 * HOUR, None)        # one must be there, else it is no answer
    assert look(1) == (0, 0)
    away.add("video000013")
    assert look(3) == (0, 0) and look(0.4) == (1, 1), "the next one is told again"
    away.clear()
    assert look(6) [1] == 0, "back again"


def test_an_answer_without_any_of_our_videos_is_no_removal(world, cfg, monkeypatch):
    w, here, asked = world(), {"video000001", "video000002"}, []
    monkeypatch.setattr(trends, "_api", lambda k, e, p: asked.append(p["id"].split(",")) or {"items": [{"id": v, "statistics": {"viewCount": "7"}} for v in asked[-1] if v in here]})
    put(w.store, 1, w.now - 1 * HOUR, None)
    put(w.store, 2, w.now - 20 * DAY, None)
    growth.facts(cfg, w.store)

    def look(hours):
        w.now += hours * HOUR
        growth.read(cfg, w.store, w.now)
        return growth.gone(w.store, w.now - 7 * DAY)
    assert look(0) == []
    here.clear()
    assert [look(1) for _ in range(4)] == [[]] * 4, "empty answers"
    here.add("video000002")
    assert look(1) == [] and asked[-1] == ["video000001", "video000002"], "only one was due, so a known one is asked along"
    assert look(1) == ["video000001"], "missing next to one that is there, twice"


def test_waiting_costs_rank_and_an_old_live_moment_needs_more(world, cfg):
    """Only with the new choice: the exam did not support these two rules."""
    w = world()
    first, second = w.clip("youtube-a", 6.9, at=w.now - 7 * HOUR), w.clip("youtube-b", 6.0)
    assert [c["id"] for c, _ in posting.rank(w.cfg, w.acct(), w.store, w.now)] == [first, second]
    w.store._run("DELETE FROM clips")
    cfg.youtube.new_choice = True
    old, new = w.clip("youtube-a", 6.9, at=w.now - 5 * HOUR), w.clip("youtube-b", 6.0)
    assert [c["id"] for c, _ in posting.rank(w.cfg, w.acct(), w.store, w.now)] == [new, old]
    later = {c["id"]: why for c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now + 2 * HOUR)}
    assert "older than 6 hours" in later[old] and later[new] == ""
    past, strong = w.clip("vod-youtube-c", 5.0, at=w.now - 20 * HOUR, origin="vod"), w.clip("youtube-d", 7.0, at=w.now - 20 * HOUR)
    assert {past, strong} <= {c["id"] for c, _ in posting.rank(w.cfg, w.acct(), w.store, w.now)}


def test_a_winner_is_followed_for_36_hours(world):
    w = world(per_streamer_daily=1)
    for i in range(9):
        put(w.store, i, w.now - 30 * DAY + i, 20, age=6, key=f"youtube-x{i}")
    assert growth.follows(w.store, w.now) == {}
    put(w.store, 50, w.now - 7 * HOUR, 150, age=6)
    growth._kept.clear()
    assert growth.facts(w.cfg, w.store) or growth.follows(w.store, w.now) == {}, "5 times the usual, but only 150 views"
    put(w.store, 51, w.now - 7 * HOUR, 900, age=6)
    growth.facts(w.cfg, w.store)
    growth._kept.clear()
    assert growth.follows(w.store, w.now)["youtube-a"]["views"] == 900
    b, a = w.clip("youtube-b", 9), w.clip("youtube-a", 5)
    assert [c["id"] for c, _ in posting.rank(w.cfg, w.acct(), w.store, w.now)] == [a, b], "also over the streamer's own daily number"
    assert growth.follows(w.store, w.now + 40 * HOUR) == {}


# ---------------------------------------------------------------- the layout test
BIG_FACE = {"setting": "outside", "face": [0.3, 0.1, 0.2, 0.3], "stream_title": "irl in Malaysia"}


def test_turns_alternate_per_event_and_survive_a_restart(world, cfg):
    s = world().store
    a = [growth.turn(cfg, s, f"a{i}", BIG_FACE, "speed") for i in range(6)]
    assert a == ["full", "split"] * 3
    s = Store(cfg.db_path)
    assert growth.turn(cfg, s, "a0", BIG_FACE, "speed") == "full" and growth.turn(cfg, s, "a6", BIG_FACE, "speed") == "full"
    assert growth.turn(cfg, s, "b0", {**BIG_FACE, "stream_title": "other"}, "speed") == "split", "a new event starts with the side that is behind"
    growth.turned(s, "b0", "split", "crop")                    # the gameplay failed: does not count, and the next one gets its turn
    assert growth.turn(cfg, s, "b1", {**BIG_FACE, "stream_title": "other"}, "speed") == "split"


@pytest.mark.parametrize("no", [{"setting": "chat"}, {"setting": "game", "event": "clutch"}, {"face": None}, {"face": [0.1, 0.1, 0.1, 0.1]}, {"story": {}, "setting": "chat"}])
def test_only_hot_clips_with_a_big_face_are_in_the_test(world, cfg, no):
    assert growth.turn(cfg, world().store, "x", {**BIG_FACE, **no}, "speed") == ""


def test_the_layout_is_decided_only_when_clearly_ahead(world, cfg):
    w = world()

    def fill(n, full, split, start):
        for i in range(n):
            for k, (name, v) in enumerate((("full", full), ("split", split))):
                c = put(w.store, start + 2 * i + k, w.now - 5 * DAY, v)
                w.store._run("INSERT INTO layout_turns VALUES(?,?,?,'done',0)", (c, "g", name))
    fill(14, 2000, 100, 0)
    assert growth.layouts(w.store)["winner"] == ""
    fill(1, 2000, 100, 100)
    L = growth.layouts(w.store)
    assert L["winner"] == "full" and L["full"]["n"] == 15 and L["full"]["big"] == 15
    got = [growth.turn(cfg, w.store, f"n{i}", BIG_FACE, "speed") for i in range(20)]
    assert got.count("split") == 4, "1 in 5 goes on testing the other"
    w.store._run("UPDATE results SET views=110 WHERE views=2000")
    assert growth.layouts(w.store)["winner"] == "", "10% ahead is not clearly ahead"


# ---------------------------------------------------------------- the goal
def test_week_against_week(world):
    w = world()
    for i in range(15):
        put(w.store, i, w.now - 10 * DAY, 95 + i)
        put(w.store, 20 + i, w.now - 3 * DAY, 119)
    put(w.store, 90, w.now - 1 * DAY, 5, age=24)
    growth.facts(w.cfg, w.store)
    k = growth.week(w.store, w.now)
    assert k["state"] == "missed" and k["now"]["n"] == 15 and k["before"]["average"] == 102, "the clip of yesterday is not judged yet"
    w.store._run("UPDATE results SET views=130 WHERE views=119")
    assert growth.week(w.store, w.now)["state"] == "met"
    w.store._run("DELETE FROM results WHERE views<104")
    assert growth.week(w.store, w.now)["state"] == "early"


def test_a_new_clip_shows_its_newest_number_from_the_first_reading_on(world, cfg):
    """31 December: the best new video had 23,000 views, and the page did not name it, because it had no reading at a fixed age yet."""
    w = world()
    put(w.store, 1, w.now - 19 * HOUR, 23102, age=growth.NOW)
    put(w.store, 2, w.now - 30 * HOUR, 1964, age=24)
    w.store._run("INSERT INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES('video000002','p2','yt-a',?,2100,1,?)", (growth.NOW, w.now))
    w.store._run("UPDATE results SET read_wall=? WHERE video_id='video000001'", (w.now,))
    growth.facts(cfg, w.store)
    a, b = growth.record(w.store)["new"]
    assert (a["now"], a["hours"], a["views"], a["best"]) == (23102, 19, None, None)
    assert (b["now"], b["hours"], b["views"], b["age"], b["best"]) == (2100, 30, 1964, 24, 1964)


def test_the_record_and_the_page(world, cfg):
    w = world()
    assert growth_page.get(cfg, w.store)["record"] is None
    put(w.store, 1, w.now - 9 * DAY, 17581, likes=78)
    put(w.store, 2, w.now - 3 * DAY, 100)
    growth.facts(cfg, w.store)
    d = growth_page.get(cfg, w.store)
    assert d["record"]["goal"] == 21097 and d["record"]["likes_goal"] == 94 and d["record"]["new"][0]["best"] == 17581
    assert json.dumps(d) and d["on"] is False and "Not tested yet" in d["test"]


# ---------------------------------------------------------------- the new score
def history(store, now, n=90, seed=3, streamers=True):
    rnd = random.Random(seed)
    for i in range(n):
        good = i % 3 == 0
        v = rnd.choice([1500, 3000, 900]) if good and streamers else rnd.choice([10, 40, 90, 1500])
        put(store, i, now - 40 * DAY + i * DAY / 3, v, key="youtube-good" if good else f"youtube-bad{i % 2}", score=rnd.choice([5.0, 6.0, 7.0]))


def test_the_exam_only_passes_what_really_ranks(world, cfg):
    w = world()
    history(w.store, w.now)
    growth.facts(cfg, w.store)
    e = growth.exam(growth.results(w.store))
    assert e["n"] >= 60 and e["new"]["rank"] > e["old"]["rank"] and e["new"]["top"] > e["old"]["top"]
    rows = growth.results(w.store)
    random.Random(1).shuffle(v := [r["views"] for r in rows])
    assert not growth.exam([{**r, "views": x} for r, x in zip(rows, v)])["passed"], "luck does not pass"


def test_the_new_score_counts_only_when_switched_on(world, cfg):
    w = world()
    history(w.store, w.now)
    growth.facts(cfg, w.store)
    low, good, weak = w.clip("youtube-bad0", 9), w.clip("youtube-good", 5), w.clip("youtube-good", 5, bar={"weaker": True})
    ids = lambda: [c["id"] for c, _ in posting.rank(w.cfg, w.acct(), w.store, w.now)]      # noqa: E731
    assert ids()[0] == low and weak in ids()
    cfg.youtube.new_choice = True
    assert ids()[0] == good and weak not in ids(), "clearly weaker than the best clips: not posted to fill the day"


def test_one_in_five_tries_a_streamer_with_few_posts(world, cfg):
    cfg.youtube.new_choice = True
    w = world()
    history(w.store, w.now, n=94)                                # 94 % 5 == 4: the next one is the fifth
    growth.facts(cfg, w.store)
    w.clip("youtube-good", 9)
    new = w.clip("youtube-new", 5, bar={"weaker": True})
    assert growth.explores(w.store, "yt-a") and posting.rank(w.cfg, w.acct(), w.store, w.now)[0][0]["id"] == new


def test_the_best_clips_are_shown_to_the_ai_only_when_switched_on():
    block = lambda t: f"<{t}>"      # noqa: E731
    rows = [{"title": f"T{i}", "views": 900, "seconds": 11, "why": "w"} for i in range(5)]
    assert ai._bar({}, block) == "" and ai._bar({"best_clips": rows[:4]}, block) == ""
    assert '"T3"' in ai._bar({"best_clips": rows}, block)


@pytest.mark.slow
def test_the_cutter_renders_both_sides_of_the_test(world, cfg, tmp_path, monkeypatch):
    """The real path of a clip: turn, render, result. The gameplay of a full-screen clip is given back."""
    import subprocess

    from clipper import cutter, gameplay, thumbs
    make = lambda out, size: subprocess.run([cutter.FFMPEG(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=12", "-f", "lavfi", "-i", "sine=d=12", "-shortest",      # noqa: E731
                                             "-pix_fmt", "yuv420p", str(out)], check=True)
    make(tmp_path / "s.mp4", "1280x720")
    make(tmp_path / "g.mp4", "1080x1152")
    w = world()
    back = []
    monkeypatch.setattr(gameplay, "take", lambda *a: ([{"id": "g1", "source_id": "g", "category": "minecraft", "title": "", "channel": "", "url": "", "license": "", "position": "middle", "at": 0.5, "from": 0.0, "file": tmp_path / "g.mp4"}], ""))
    monkeypatch.setattr(gameplay, "give_back", lambda st, p, *a: back.extend(x["id"] for x in p))
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: [0.3, 0.1, 0.2, 0.3])
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    monkeypatch.setattr(ai, "heuristic_range", lambda ctx, c: (2.0, 8.0))
    got = {}
    for cid in ("one", "two", "three"):
        spike = {"channel": "speed", "wall_ts": w.now, "source": "sound"}
        ctx = cutter.make_ctx(cfg, "speed", "youtube", "Speed", "", "irl", "u", spike, "speed")
        ctx.update(words=[], note={"setting": "game" if cid == "three" else "outside"}, given_words=([], {}))
        cutter.analyse_and_render(cfg, w.store, cid, ctx, tmp_path / "s.mp4", 0.0, 12.0, no_ai=True)
        got[cid] = json.loads(w.store.get(cid)["ai_json"])
    assert [(d["layout"], d.get("layout_test")) for d in got.values()] == [("crop", "full"), ("split", "split"), ("split", None)]
    assert got["one"]["gameplay"] == [] and got["one"]["gameplay_note"] == cutter.FULL_SCREEN and back == ["g1"]
    assert [r["state"] for r in w.store._run("SELECT state FROM layout_turns", (), "all")] == ["done", "done"]


# ---------------------------------------------------------------- a runaway hit
def hit(w, views=24400, frozen=0.0, days=2.6):
    """The channel on 31 December: only posts from before the repair, one of them far above all others."""
    for i in range(20):
        put(w.store, 100 + i, w.now - 4 * DAY + i, 32, key="youtube-b")
    cid = put(w.store, 1, w.now - days * DAY, views, key="youtube-speed")
    growth.facts(w.cfg, w.store)
    w.store._run("UPDATE posts SET features=json_set(features,'$.clean',json('false'),'$.frozen',?) WHERE clip_id=?", (frozen, cid))
    growth._kept.clear()
    return cid


def test_a_hit_that_was_never_measured_counts_when_it_was_made_after_the_repair(world):
    """31 December: the best video of the channel (31,000 views in 18 hours) came from the old version, which did not look at the first seconds."""
    w = world()
    hit(w, frozen=None)
    assert not growth.runs(w.store, w.now)
    w.store._run("UPDATE posts SET features=json_set(features,'$.clean',json('true')) WHERE json_extract(features,'$.clean')=0", ())
    w.now += HOUR
    assert [r["views"] for r in growth.runs(w.store, w.now)] == [24400]


@pytest.mark.parametrize("views, frozen, run", [(24400, 0.0, True), (999, 0.0, False), (24400, 1.2, False), (24400, None, False)])
def test_a_runaway_hit_counts_at_once(world, views, frozen, run):
    w = world()
    hit(w, views, frozen)
    assert bool(growth.follows(w.store, w.now)) == run
    c = w.clip("youtube-speed")
    assert growth.hot(w.store.get(c), w.now, growth.follows(w.store, w.now)) == run


def test_the_streamer_of_a_hit_fills_at_most_four_of_five_places(world):
    w = world()
    hit(w)
    n = w.now
    w.run(1, supply=[(n + i * 600, {"key": "youtube-speed", "score": 6.0}) for i in range(144)] + [(n + i * 3000, {"key": f"youtube-c{i % 3}", "score": 5.0}) for i in range(28)])
    keys = [posting.streamer_key(w.store.get(c)) for _t, c in w.sent]
    assert len(keys) == 20 and keys.count("youtube-speed") == 16 and keys[0] == "youtube-speed", "ahead of the others, but never all places"
    assert min(b - a for (a, _), (b, _) in zip(w.sent, w.sent[1:])) >= 25 * 60


def test_a_hit_ends_after_two_weeks_or_after_ten_usual_clips_and_does_not_come_back(world, cfg):
    w = world()
    hit(w)
    for i in range(10):
        assert growth.follows(w.store, w.now)
        put(w.store, 200 + i, w.now - 2.2 * DAY + i, 40, key="youtube-speed")
        growth.facts(cfg, w.store)
        growth._kept.clear()
    assert not growth.follows(w.store, w.now) and "no longer go first" in growth_page.get(cfg, w.store)["changed"][0]
    w.store._run("UPDATE results SET views=100 WHERE clip_id LIKE 'p20%'")
    growth._kept.clear()
    assert not growth.follows(w.store, w.now), "once over it stays over"
    w = world(mode="manual")
    w.store._run("DELETE FROM results"), w.store._run("DELETE FROM posts"), w.store._run("DELETE FROM clips")
    hit(w, days=13.9)
    assert growth.follows(w.store, w.now)["youtube-speed"]["run"] and not growth.follows(w.store, w.now + 0.2 * DAY)


def test_only_what_is_new_of_an_old_stream_goes_first(world):
    w = world()
    hit(w)
    new, old = (w.store.get(w.clip("vod-youtube-speed", origin="vod")) for _ in range(2))
    f = growth.follows(w.store, w.now)
    new["ai_json"], old["ai_json"] = json.dumps({"at": w.now - 20 * HOUR}), json.dumps({"at": w.now - 5 * DAY})
    assert growth.hot(new, w.now, f) and not growth.hot(old, w.now, f)


def test_between_equal_clips_the_one_that_opens_with_a_face_or_movement_goes_first(world, monkeypatch):
    w = world()
    monkeypatch.setattr(growth, "drawn", lambda cid: 0)
    face, moves = w.clip("youtube-a", on_face="yes"), w.clip("youtube-b", check={"why": "", "moves": 35.0})
    w.now += 60
    plain, best = w.clip("youtube-c", on_face="", check={"why": "", "moves": 12.0}), w.clip("youtube-d", score=7.0)
    got = [c["id"] for c, _p, _why in posting.queue(w.cfg, w.acct(), w.store, w.now)]
    assert got == [best, moves, face, plain] or got == [best, face, moves, plain], "the score first, then the opening, then the newest"


def test_a_hot_clip_that_needs_a_look_is_shown_right_behind_the_hot_ones_and_never_posted(world):
    w = world()
    held = w.clip("youtube-a", star=True, setting="outside", sensitive=True)
    usual, dull = w.clip("youtube-b", score=9), w.clip("youtube-c", score=9, sensitive=True)
    go = w.clip("youtube-d", star=True, setting="outside")
    q = posting.queue(w.cfg, w.acct(), w.store, w.now)
    assert [c["id"] for c, _p, _why in q][:2] == [go, held] and {c["id"]: why for c, _p, why in q}[held] == posting.SENSITIVE
    w.run(0.5)
    assert sorted(c for _t, c in w.sent) == sorted([go, usual]) and dull not in [c["id"] for c, _p, _why in q][:2]


def test_a_big_moment_that_had_to_wait_is_not_a_usual_clip(world):
    w = world(per_streamer_daily=4)
    for i in range(4):
        c = w.clip("youtube-a", star=True, setting="outside")
        w.store.backfill_post(c, "yt-a", "youtube", f"v{i}", "u", w.now - 5 * HOUR + i)
    late, usual = w.clip("youtube-a", at=w.now - 4 * HOUR, star=True, setting="outside"), w.clip("youtube-a", at=w.now - 4 * HOUR)
    q = {c["id"]: why for c, _p, why in posting.queue(w.cfg, w.acct(), w.store, w.now)}
    assert q[late] == "" and "already has 4 posts" in q[usual]


def test_what_happens_in_a_game_is_no_big_moment(world):
    w = world()
    hot = lambda **ai: growth.hot(w.store.get(w.clip("youtube-a", star=True, **ai)), w.now, {})      # noqa: E731
    assert not hot(event="impostor_vote", setting="game") and hot(event="award_show", setting="show") and hot(event="", setting="outside") and not hot(event="donation", setting="chat")


def test_what_worked_for_one_country_says_nothing_about_another(world, cfg):
    w = world()
    old = hit(w)                                                        # from before setups: India's
    w.store._run("UPDATE clips SET audience='canada' WHERE id=?", (put(w.store, 90, w.now - 3 * DAY, 555),))
    growth.facts(cfg, w.store)
    views = lambda aud: [b["views"] for b in growth.best(w.store, aud=aud)]      # noqa: E731
    assert views("canada") == [555] and 555 not in views("indian-gaming") and 24400 in views("indian-gaming") and old
    assert {r["views"] for r in growth.results(w.store, aud="canada")} == {555} and 555 not in {r["views"] for r in growth.results(w.store, aud="indian-gaming")}
    assert growth.follows(w.store, w.now, "indian-gaming")["youtube-speed"]["run"] and not growth.follows(w.store, w.now, "canada") and not growth.runs(w.store, w.now, "canada")


def test_every_live_clip_of_a_runaway_streamer_goes_out_in_the_quiet_hours(world):
    """India rests while Speed is live: a clip that the AI calls "chat" must not wait four hours."""
    w = world()
    hit(w)
    w.now = START + 20 * HOUR                                           # 21:00 UTC = 02:30 in India
    assert posting.quiet_until(w.acct(), w.now)
    chat, other = w.clip("youtube-speed", setting="chat", star=True), w.clip("youtube-b", 9.0, setting="chat", star=True)
    w.worker.tick()
    assert [c for _t, c in w.sent] == [chat] and other


def test_a_big_moment_finds_a_place_on_a_full_day_and_a_day_without_one_still_reaches_the_number(world):
    w = world(per_streamer_daily=8)
    n, big = w.now, []
    usual = [(n + i * 1800, {"key": f"youtube-s{i % 6}", "score": 5.0 + i % 2}) for i in range(48 * 5)]
    for d in range(2, 5):
        big.append((n + d * DAY + 8 * HOUR, {"key": "youtube-star", "score": 5.0, "star": True, "setting": "outside", "id": f"big{d}"}))
    w.run(5, supply=usual + big)
    t = [x for x, _ in w.sent]
    assert min(w.per_day(5)) >= 19 and sum(w.per_day(5)) >= 98, w.per_day(5)
    assert all(b - a >= 25 * 60 for a, b in zip(t, t[1:])) and all(b - a >= DAY for a, b in zip(t, t[20:]))
    out = {c: x for x, c in w.sent}
    waits = [(out[kw["id"]] - at) / 60 for at, kw in big]
    assert max(waits) <= 75, waits


def test_more_of_a_small_winner_keeps_the_usual_pace(world, monkeypatch):
    w = world(per_streamer_daily=8)
    monkeypatch.setattr(growth, "follows", lambda store, now, aud=None: {"youtube-a": {"title": "t"}})
    first = w.clip("youtube-a")
    w.worker.tick()
    second = w.clip("youtube-a")
    f = growth.follows(None, 0)
    assert growth.hot(w.store.get(second), w.now, f) and not growth.urgent(w.store.get(second), w.now, f) and w.sent[0][1] == first
    assert growth.urgent(w.store.get(w.clip("youtube-b", star=True, setting="outside")), w.now, f)


# ---------------------------------------------------------------- places kept, and what the user decides (31 December)
def full(w, n=20, gap=26 * 60, key="youtube-x"):
    """n posts went out by themselves, the last one half an hour ago."""
    for i in range(n):
        w.store.backfill_post(w.clip(key + str(i % 5), at=w.now - 2 * DAY), "yt-a", "youtube", f"old{i}", "u", w.now - 1800 - i * gap)
        w.store._run("UPDATE clips SET status='uploaded' WHERE id=?", (f"c{w.n}",))


@pytest.fixture
def phone(monkeypatch, cfg):
    got = []
    monkeypatch.setattr(posting.notify, "night", lambda c, now: False)
    return got, lambda w: monkeypatch.setattr(posting.notify, "send", lambda c, ev, title, text, **k: got.append((title, text, k)) if k.get("phone") else None)


def test_the_last_three_places_wait_for_a_strong_clip_but_not_at_the_usual_pace(world):
    w = world(per_streamer_daily=8)
    hit(w)
    full(w, 17)
    weak = w.clip("youtube-speed", 5.0, star=True, setting="outside")
    w.now = max(w.now, w.store.last_post("yt-a")["wall"] + 26 * 60)
    ok = posting.early(w.acct(), w.store, w.now)
    assert not ok(w.store.get(weak)) and ok(w.store.get(w.clip("youtube-speed", 7.0))) and ok(w.store.get(w.clip("youtube-speed", 5.0, banger=True)))
    w.store._run("DELETE FROM clips WHERE id!=? AND status='pending'", (weak,))
    slot = posting.next_slot(w.acct(), w.store, w.now)[0]
    w.run((slot - w.now + 600) / DAY)
    assert [c for _t, c in w.sent] == [weak] and w.sent[0][0] >= slot, "nothing is kept for good: at the usual time it goes out"


def test_a_runaway_streamer_takes_turns_between_the_best_and_the_newest(world):
    w = world(per_streamer_daily=8)
    hit(w)
    six = w.clip("youtube-speed", 6.0, at=w.now - 3 * HOUR)
    five = w.clip("youtube-speed", 5.0, at=w.now - 60)
    n = sum(v for k, v in w.store.posts_by_stream_since("yt-a", w.now - 30 * DAY).items() if k == "youtube-speed")
    first = [c["id"] for c, _p in posting.rank(w.cfg, w.acct(), w.store, w.now)][0]
    assert first == (five if n % 2 else six)
    put(w.store, 300, w.now - 2 * DAY, None, key="youtube-speed")
    assert [c["id"] for c, _p in posting.rank(w.cfg, w.acct(), w.store, w.now)][0] == (six if n % 2 else five)
    seven = w.clip("youtube-speed", 7.0, at=w.now - 2 * HOUR)
    assert [c["id"] for c, _p in posting.rank(w.cfg, w.acct(), w.store, w.now)][0] == seven


def test_over_the_number_the_user_is_asked_and_a_post_by_hand_takes_no_place(world, phone):
    got, listen = phone
    w = world()
    listen(w)
    full(w)
    big = w.clip("youtube-star", 8.0, star=True, setting="outside")
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now)
    title, text, k = got.pop()
    assert title.endswith("post this one too?") and "20 went out" in text and "may go out at" in text and k["click"] == f"/?clip={big}" and k["once"].startswith("big:")
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now + 60)
    two = [w.clip("youtube-star", 8.0), w.clip("youtube-star", 9.0)]
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now + 300)
    assert not got, "one message for each clip, and the next ones of 10 minutes together"
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now + 700)
    assert len(got) == 1 and got[0][0].startswith("2 big moments") and two
    before = posting.next_slot(w.acct(), w.store, w.now, hot=True)
    r = posting.post_now(w.cfg, w.store, big, ["yt-a"])
    assert r["accepted"] == ["yt-a"] and r["wait"](10) and [c for _t, c in w.sent] == [big], "number 21, at once"
    assert w.store.posts_since("yt-a", w.now - DAY) == 21 and w.store.posts_since("yt-a", w.now - DAY, True) == 20
    assert posting.next_slot(w.acct(), w.store, w.now, hot=True)[0] == pytest.approx(before[0], abs=61), "no place of tomorrow"
    assert w.pace()["hand"] == 1 and w.pace()["posted"] == 20


def test_average_clips_are_collected_every_two_hours_and_not_at_night(world, phone, monkeypatch):
    got, listen = phone
    w = world()
    listen(w)
    full(w)
    for i in range(3):
        w.clip(f"youtube-b{i}", 5.0)
    tell = lambda s: posting.tell_no_place(w.cfg, w.acct(), w.store, w.now + s)      # noqa: E731
    monkeypatch.setattr(posting.notify, "night", lambda c, now: True)
    tell(0)
    assert not got
    monkeypatch.setattr(posting.notify, "night", lambda c, now: False)
    tell(60)
    assert len(got) == 1 and got[0][0] == "3 clips wait for you" and got[0][2]["click"] == "/?clip="
    tell(3 * HOUR)
    assert len(got) == 1, "nothing new"
    w.clip("youtube-b9", 5.0)
    tell(3 * HOUR)
    assert len(got) == 2 and got[1][0].startswith("4 clips")


def test_a_free_place_needs_no_question(world, phone):
    got, listen = phone
    w = world()
    listen(w)
    full(w, 12)
    w.now = max(w.now, posting.next_slot(w.acct(), w.store, w.now)[0] - 600)       # the next post is near, whatever gap was drawn
    w.clip("youtube-star", 8.0), w.clip("youtube-b", 5.0)
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now)
    assert not got


@pytest.mark.parametrize("error,hours,words", [(youtube.QuotaExceeded("x"), None, "Posting goes on at"), (youtube.ChannelFull("x"), 1, "then every hour")])
def test_a_limit_of_youtube_is_told_once(world, phone, error, hours, words):
    got, listen = phone
    w = world()
    listen(w)
    w.clip(), w.clip("youtube-b")
    w.answer = lambda clip: error
    w.run(0.4)
    assert len(got) == 1 and words in got[0][1] and "in about" in got[0][1]
    if hours:
        w.answer = lambda clip: None
        n = w.now
        w.run(0.1)
        assert w.sent and w.sent[0][0] - n < 3700, "tried again within the hour"


def test_a_post_cut_off_by_a_restart_is_told(world, phone):
    got, listen = phone
    w = world()
    listen(w)
    a = w.clip()
    assert w.store.claim_post(a, "yt-a", "youtube")
    w.now += 2 * HOUR
    assert posting.free_stuck(w.cfg, w.store) == 1 and posting.free_stuck(w.cfg, w.store) == 0
    assert len(got) == 1 and got[0][0] == "A post was cut off" and got[0][2]["once"] == f"cut {a}"


def test_a_post_by_hand_teaches_like_the_others(world, cfg):
    w = world()
    cid = put(w.store, 1, w.now - 3 * DAY, 9000)
    w.store._run("UPDATE posts SET manual=1 WHERE clip_id=?", (cid,))
    growth.facts(cfg, w.store)
    assert [r["views"] for r in growth.results(w.store)] == [9000] and growth.best(w.store)[0]["views"] == 9000


def test_a_change_for_one_country_does_not_slow_another(world, cfg):
    w = world()
    w.store._run("INSERT INTO changes(level, kind, detail, text, started, state) VALUES(2,'best only',?,'t',?,'on')", (json.dumps({"cap": 10, "aud": "canada"}), w.now))
    assert posting.cap_today(w.acct(), w.store, w.now) == 20 and posting.cap_today({**w.acct(), "audience": "canada"}, w.store, w.now) == 10


# ---------------------------------------------------------------- the newest numbers move the goal
def test_the_goal_moves_with_the_newest_number(world, cfg, monkeypatch):
    w = world()
    views, calls = {"video000001": 17581}, []
    monkeypatch.setattr(trends, "_api", lambda k, e, p: calls.append(p["id"].split(",")) or {"items": [{"id": v, "statistics": {"viewCount": str(views[v]), "likeCount": "9"}} for v in p["id"].split(",") if v in views]})
    put(w.store, 1, w.now - 49 * HOUR, None)
    growth.fresh(cfg, w.store, w.now)
    r = growth.record(w.store)
    assert (r["views"], r["goal"], r["at"]) == (17581, 21097, w.now) and growth.results(w.store)[0]["views"] == 17581
    views["video000001"] = 24400
    assert growth.read(cfg, w.store, w.now + 0.5 * HOUR) == 0, "at most once an hour"
    assert growth.read(cfg, w.store, w.now + HOUR) == 1
    r = growth.record(w.store)
    assert (r["views"], r["goal"]) == (24400, 29280) and growth.results(w.store)[0]["views"] == 17581, "the reading at 48 hours stays for fair comparisons"
    assert growth.read(cfg, w.store, w.now + 25 * HOUR) == 1 and growth.read(cfg, w.store, w.now + 30 * HOUR) == 0 and growth.read(cfg, w.store, w.now + 49 * HOUR) == 1, "from 72 hours on once a day"
    views.clear()
    growth.read(cfg, w.store, w.now + 80 * HOUR)
    assert growth.record(w.store)["views"] == 24400, "a video that is not in the answer has not lost its views"


def test_a_month_of_35_posts_a_day_is_cheap_to_read(world, cfg, monkeypatch):
    w = world()
    calls = []
    monkeypatch.setattr(trends, "_api", lambda k, e, p: calls.append(1) or {"items": [{"id": v, "statistics": {"viewCount": "5"}} for v in p["id"].split(",")]})
    for i in range(30 * 35):
        put(w.store, i, w.now - 30 * DAY + (i + 1) * DAY / 35, None)
    growth.facts(cfg, w.store)
    growth.read(cfg, w.store, w.now)
    calls.clear()
    for h in range(1, 25):
        growth.read(cfg, w.store, w.now + h * HOUR)
    assert len(calls) <= 110


def test_where_the_channel_stands_per_setup(world, cfg):
    w = world()
    for i in range(20):
        put(w.store, i, w.now - (2 + i / 10) * DAY, 100 if i % 2 else 20, key="youtube-a" if i % 2 else "youtube-b", duration=10 if i % 2 else 40)
    w.store._run("UPDATE clips SET audience='canada' WHERE id=?", (put(w.store, 90, w.now - 3 * DAY, 5000, duration=20),))
    growth.facts(cfg, w.store)
    s = growth.standing(w.store, w.now, "indian-gaming")
    assert (s["record"]["views"], s["goal"], s["usual"], s["n"]) == (100, 120, 60, 20)
    assert {(g["kind"], g["value"]): g["x"] for g in s["groups"]}["streamer", "youtube-a"] == 1.7 and s["groups"][0]["x"] > 1 > s["groups"][-1]["x"]
    assert growth.standing(w.store, w.now, "canada")["record"]["views"] == 5000 and growth.standing(w.store, w.now, "brazil")["record"] is None
    assert growth_page.get(cfg, w.store)["standing"]["usual"] == 60


def test_views_that_youtube_takes_back_lower_the_goal_but_an_empty_answer_does_not(world, cfg, monkeypatch):
    w = world()
    n = {"v": "1005"}
    monkeypatch.setattr(trends, "_api", lambda k, e, p: {"items": [{"id": v, "statistics": {"viewCount": n["v"]} if n["v"] else {}} for v in p["id"].split(",") if v == "video000001"]})
    for i in range(20):
        put(w.store, 100 + i, w.now - 4 * DAY + i, 32, key="youtube-b")
    cid = put(w.store, 1, w.now - 3.1 * HOUR, None, key="youtube-speed")
    growth.facts(cfg, w.store)
    w.store._run("UPDATE posts SET features=json_set(features,'$.frozen',0.0) WHERE clip_id=?", (cid,))
    goals, run = [], []
    for h, v in enumerate(("1005", "968", "0", "", "1010")):
        n["v"] = v
        growth.read(cfg, w.store, w.now + h * HOUR)
        growth._kept.clear()
        goals.append((growth.record(w.store)["views"], growth.standing(w.store, w.now + h * HOUR)["goal"], growth.best(w.store)[0]["views"]))
        run.append(bool(growth.runs(w.store, w.now + h * HOUR)))
    assert goals == [(1005, 1206, 1005), *[(968, 1162, 968)] * 3, (1010, 1212, 1010)]
    assert run == [True, False, False, False, True], "over 1,000 is asked of the newest number too"
    assert not w.notices, "a record sends no message, so none can come twice"
