"""Research, learning and the ladder: repairs after the last reviews (31 December)."""
from __future__ import annotations

import json

import pytest

from clipper import audience, config as C, growth, insights, levels, niches, posting, scout, trends
from clipper.trends import BudgetExceeded
from test_growth import put
from test_insights import DAY, curves, error, w as numbers      # noqa: F401  (fixture)
from test_levels import N, fill, later, passed, score, states, w      # noqa: F401  (fixture)
from test_pace import world      # noqa: F401  (fixture)
from test_trends_day import SPEED, World as Radar, iso


def viewers_are(monkeypatch, sid):
    monkeypatch.setattr(audience, "key", lambda c, s=sid: s)


def test_a_change_ends_when_other_viewers_are_chosen(w, monkeypatch):      # noqa: F811
    levels._put(w.cfg, w.store, w.now, 4, "streamers", "x", pause=["youtube-a"], before=1, was={})
    assert not levels.may_test(w.store, "layout")
    viewers_are(monkeypatch, "aud-ca")
    levels.step(w.cfg, w.store, w.now)
    assert states(w) == [(4, "undone")] and levels.may_test(w.store, "layout")


def test_the_new_score_needs_its_own_exam_for_other_viewers(w, monkeypatch):      # noqa: F811
    passed(w)
    assert score(w) == (True, ["on"])
    viewers_are(monkeypatch, "aud-ca")
    assert score(w) == (False, ["done"]) and not levels.score_away(w.store, w.now), "not failed: it only has to pass for them"
    assert score(w, 1) == (False, ["done"])


def test_a_score_switched_on_by_hand_stays_on_and_is_measured_anew(w, monkeypatch):      # noqa: F811
    levels._switch(w.cfg, True)
    assert score(w) == (True, ["on"])
    viewers_are(monkeypatch, "aud-ca")
    score(w)
    assert score(w) == (True, ["done", "on"]) and levels._rows(w.store)[-1]["aud"] == "aud-ca"
    assert score(w, 1) == (True, ["done", "on"])


def test_the_new_score_is_measured_against_the_60_clips_before(w):      # noqa: F811
    passed(w)
    score(w)
    for views, on in ((200, True), (110, False)):       # 110 is more than at the start, but nearly half of the 60 before
        later(w, 4)
        fill(w, 3, views, n=60, likes=views // 100)
        assert score(w)[0] is on


def test_kept_hours_do_not_halve_the_number_of_posts(w):      # noqa: F811
    levels._put(w.cfg, w.store, w.now - 1, 3, "hours", "x", to=(growth.block(w.now) + 2) % 6)
    w.store._run("UPDATE changes SET state='kept'")
    for i in range(12):
        w.clip(id=f"n{i}")
    assert 2 <= sum("better hours" in why for *_x, why in posting.queue(w.cfg, w.acct(), w.store, w.now)) <= 10


def test_a_new_change_ends_only_the_one_of_the_same_viewers(w, monkeypatch):      # noqa: F811
    levels._put(w.cfg, w.store, w.now, 2, "best only", "x", cap=7)
    w.store._run("UPDATE changes SET state='kept'")
    viewers_are(monkeypatch, "aud-ca")
    fill(w, 10, 100, n=30)
    levels._fewer(w.cfg, w.store, growth.results(w.store), w.now)
    assert levels.rules(w.store, audience.DEFAULT)["cap"] == 7 and levels.rules(w.store, "aud-ca")["cap"] == levels.BEST_A_DAY


def test_the_goals_on_the_page_are_those_of_the_chosen_viewers(w):      # noqa: F811
    fill(w, 5, 9000, n=2, likes=500)
    fill(w, 4, 100, n=2, likes=3, audience="aud-ca")
    r = growth.record(w.store, "aud-ca")
    assert (r["views"], r["likes"], len(r["new"]), r["new"][0]["best"]) == (100, 3, 2, 100)
    assert growth.record(w.store)["likes"] == 500 and growth.record(w.store, "aud-new")["views"] == 9000, "nothing of its own yet: the whole channel"


def test_curves_of_clips_with_a_frozen_start_teach_nothing(numbers, cfg, monkeypatch):      # noqa: F811
    curves(numbers, cfg, 20)
    monkeypatch.setattr(growth, "FIXED", numbers.now)
    assert insights.losses(cfg, numbers.store) == {"n": 0, "clips": {}, "text": ""}


def test_a_switched_off_api_is_tried_again_after_an_hour(numbers, cfg, monkeypatch):      # noqa: F811
    good = insights._call
    monkeypatch.setattr(insights, "_call", lambda *a: (_ for _ in ()).throw(error(403, "accessNotConfigured")))
    insights.daily(cfg, numbers.store, numbers.now)
    monkeypatch.setattr(insights, "_call", good)
    insights.daily(cfg, numbers.store, numbers.now + 1800)
    assert not numbers.calls
    insights.daily(cfg, numbers.store, numbers.now + 3700)
    assert numbers.calls and insights.view(cfg, numbers.store)["ask"] == []


def test_a_weekly_question_without_an_answer_is_asked_again_the_next_day(numbers, cfg, monkeypatch):      # noqa: F811
    good = insights._where
    monkeypatch.setattr(insights, "_where", lambda *a: (_ for _ in ()).throw(insights.Refused(insights.LATER)))
    insights.daily(cfg, numbers.store, numbers.now)
    monkeypatch.setattr(insights, "_where", good)
    insights.daily(cfg, numbers.store, numbers.now + DAY)
    assert insights.where(cfg, "yt-a")


def test_a_channel_the_user_added_is_read_in_every_language():
    p = {"niche": "aud-br", "seed_handles": [], "language": "pt"}
    assert trends._watches(p, {"source": "user"}) and not trends._watches(p, {"source": "seed"})


def test_posts_made_for_other_viewers_are_no_measure(cfg, monkeypatch):
    r = Radar(cfg, monkeypatch)
    put(r.store, 1, r.now - 4 * DAY, 5)
    put(r.store, 2, r.now - 4 * DAY, 5, audience="aud-ca")
    r.store._run("UPDATE clips SET video_id=(SELECT remote_id FROM posts WHERE clip_id=clips.id)")
    seen = [{"video_id": v, "title": v, "description": "", "published": iso(r.now - 4 * DAY), "views": 5, "thumb": "", "is_short": True} for v in ("video000001", "video000002", "byhand00001")]
    monkeypatch.setattr(trends, "own_channels", lambda c, aud=None: {SPEED: "@us"})
    monkeypatch.setattr(trends, "_fetch_feed", lambda row: (row, {"channel_id": SPEED, "title": "us", "entries": seen}, ""))
    assert {i["video_id"] for i in trends.collect(cfg, r.store)["own"]} == {"video000001", "byhand00001"}


def test_a_found_channel_stays_when_the_last_unit_is_gone(cfg, monkeypatch):
    c = {"id": "UC" + "a" * 22, "title": "Carry", "handle": "carry", "fans": 9_000_000}
    monkeypatch.setattr(trends, "api_key", lambda c: "k")
    monkeypatch.setattr(scout, "_channels", lambda *a, **k: [c])
    monkeypatch.setattr(scout, "_streams", lambda *a: (_ for _ in ()).throw(BudgetExceeded()))
    assert [x["name"] for x in scout.find(cfg, "@carry")] == ["Carry"]


@pytest.mark.parametrize("more, word", [({"country": ""}, "country"), ({"country": "IN", "text": ""}, "text"), ({"quiet": "22:00-25:00"}, "quiet")])
def test_half_an_audience_in_a_pack_is_named(cfg, more, word):
    d = json.loads(json.dumps(niches.get(cfg, "indian-gaming").data))
    niches._validate(json.loads(json.dumps(d)), "x")
    d["audience"].update(more)
    with pytest.raises(niches.PackError, match=word):
        niches._validate(d, "x")


def test_the_time_of_another_change_does_not_count_for_the_layout_test(w):      # noqa: F811
    w.store._run("INSERT INTO layout_turns(clip_id, grp, layout, state, created_wall) VALUES('a','g','full','done',?)", (w.now,))
    w.store._run("INSERT INTO changes(level, kind, text, started, ended, state) VALUES(3,'title','x',?,?,'undone')", (w.now + DAY, w.now + 15 * DAY))
    assert levels.may_test(w.store, "layout", w.now + 30 * DAY) and not levels.may_test(w.store, "layout", w.now + 36 * DAY)


def test_clips_with_a_frozen_start_say_nothing_about_a_streamer(monkeypatch):
    now = growth.FIXED + 20 * DAY

    def weak(made):
        clips = [{"video_id": f"{s}{j:010d}", "stream_key": s, "uploaded_wall": now - 5 * DAY, "created_wall": made} for s in "abc" for j in range(scout.MIN_POSTS)]
        monkeypatch.setattr(trends, "_api_enrich", lambda b, k, ids: {v: {"published": iso(now - 5 * DAY), "channel_id": "me", "views": 1 if v[0] == "a" else 500} for v in ids})
        return [*scout._few_views(clips, None, "", now)]
    assert weak(growth.FIXED + 1) == ["a"] and weak(growth.FIXED - 1) == []


def test_the_new_score_never_stops_posting(w, monkeypatch):      # noqa: F811
    """Only a streamer below the usual result is live, and the week missed the goal."""
    class Score:
        base, streamer = 2.0, {}
        __call__ = lambda self, known: 1.0      # noqa: E731
    monkeypatch.setattr(growth, "fewer", lambda *a: True)
    monkeypatch.setattr(growth, "new_choice", lambda *a: Score())
    for i in range(4):
        w.clip(id=f"n{i}")
    free = lambda: sum(not why for *_x, why in posting.queue(w.cfg, w.acct(), w.store, w.now))      # noqa: E731
    assert free(), "nothing went out for hours: the best of what is there goes"
    put(w.store, next(N), w.now - 3600, None)
    assert not free(), "something went out an hour ago: weak clips wait"


def test_a_finished_layout_test_is_not_opened_again(w):      # noqa: F811
    w.store._run("INSERT INTO layout_turns(clip_id, grp, layout, state, created_wall) VALUES('a','g','full','done',?)", (w.now - 60 * DAY,))
    levels._put(w.cfg, w.store, w.now - 50 * DAY, 2, "best only", "x", cap=7)
    w.store._run("UPDATE changes SET state='kept', ended=?", (w.now - 45 * DAY,))
    fill(w, 10, 100, n=30)
    levels._fewer(w.cfg, w.store, growth.results(w.store), w.now)
    assert levels._rows(w.store)[0]["ended"] == w.now - 45 * DAY
    w.store._run("UPDATE changes SET ended=? WHERE id=1", (w.now,))        # taken back by the user much later
    w.store._run("UPDATE changes SET state='undone', ended=started WHERE id=2")
    assert not levels.may_test(w.store, "layout", w.now)


def test_ten_weak_clips_are_compared_at_the_same_age(w):      # noqa: F811
    fill(w, 20, 300, age=168)
    fill(w, 10, 100)
    fill(w, 3, 60, n=10)
    assert not levels.in_a_row(growth.results(w.store)), "60 against 100, not against numbers a week older"
    fill(w, 2.5, 40, n=10)
    assert levels.in_a_row(growth.results(w.store))


def test_a_few_failed_posts_of_many_are_no_fault(w):      # noqa: F811
    fill(w, 3, 100, n=60)
    for i in range(4):
        w.store._run("INSERT INTO posts(clip_id, account_id, platform, status, error, created_wall) VALUES(?,'yt-a','youtube','failed','x',?)", (f"f{i}", w.now - DAY))
    assert "posts" not in levels.faults(w.cfg, w.store, w.now)
    w.store._run("DELETE FROM posts WHERE status='posted'")
    assert "posts" in levels.faults(w.cfg, w.store, w.now)


def test_a_paused_streamer_makes_room_for_a_new_one(w, monkeypatch):      # noqa: F811
    monkeypatch.setattr(scout, "_few_views", lambda *a: {})
    rows = [{"url": f"https://www.youtube.com/@s{i}", "name": f"s{i}", "enabled": True, "by": "auto"} for i in range(3)]
    levels._put(w.cfg, w.store, w.now, 4, "streamers", "x", pause=[C.entry_key(rows[1])])
    assert not scout._weak(w.cfg, w.store, rows, {"since": {}}, None, "", w.now), "while it is only tried nobody leaves"
    w.store._run("UPDATE changes SET state='kept'")
    assert [r["name"] for _n, r, _why in scout._weak(w.cfg, w.store, rows, {"since": {}}, None, "", w.now)] == ["s1"]


def test_a_list_of_videos_is_asked_the_way_youtube_wants_it(numbers, cfg):      # noqa: F811
    insights.daily(cfg, numbers.store, numbers.now)
    asked = [c for c in numbers.calls if c["dimensions"] == "video"]
    assert len(asked) == 2 and all((c["sort"], c["maxResults"]) == ("-views", 200) for c in asked)


def test_what_was_found_stays_when_the_next_run_fails(cfg, monkeypatch):
    r = Radar(cfg, monkeypatch)
    found = r.run()["winners"]
    monkeypatch.setattr(trends, "_gather", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no internet")))
    after = r.run()
    assert found and after["status"] == "error" and trends.load_latest(cfg)["winners"] == found


def test_the_watch_numbers_on_the_page_are_those_of_the_chosen_viewers_after_the_repair(numbers, cfg, monkeypatch):      # noqa: F811
    monkeypatch.setattr(growth, "FIXED", 0.0)
    insights.daily(cfg, numbers.store, numbers.now)
    n = insights.view(cfg, numbers.store)["n"]
    numbers.store._run("UPDATE clips SET audience='aud-ca' WHERE id=(SELECT clip_id FROM insights LIMIT 1)")
    assert n > 2 and insights.view(cfg, numbers.store)["n"] == n - 1
    monkeypatch.setattr(growth, "FIXED", numbers.now)
    assert insights.view(cfg, numbers.store)["n"] == 0


def test_days_are_those_of_youtube_and_four_weeks_are_28(monkeypatch):
    asked = []
    monkeypatch.setattr(insights, "_call", lambda c, p: asked.append(p) or {"columnHeaders": [], "rows": []})
    one_in_the_morning = 1796864400.0       # 10 December 2026, 01:00 UTC: still the 9th at YouTube
    insights._query("c", one_in_the_morning, one_in_the_morning, ("views",), "country")
    assert asked[0]["startDate"] == "2026-12-09"
    insights._viewers("c", one_in_the_morning)
    from datetime import date
    a, b = (date.fromisoformat(asked[-1][k]) for k in ("startDate", "endDate"))
    assert (b - a).days + 1 == insights.BACK_D == 28


def test_spanish_titles_count_as_spanish_next_to_english():
    assert audience.form_of("Qué locura, no puedo creer lo que hizo mi hermano", ["english", "spanish"]) == "spanish"
    assert audience.form_of("He could not believe what his brother did", ["english", "spanish"]) == "english"


def test_english_winners_stay_when_a_second_language_is_added():
    it = {"lang": "en", "title": "He could not believe what his brother did", "description": "funny stream moment"}
    assert audience.reads(it, ["en"]) and audience.reads(it, ["en", "fr"]) and not audience.reads(it, ["fr", "en"])


def test_a_name_is_not_found_inside_a_spanish_word():
    assert not niches.phrase_rx(["Ana"]).search("hasta mañana") and niches.phrase_rx(["Ana"]).search("Ana y Luis")


def test_four_weeks_are_28_days_also_when_the_clocks_change():
    from datetime import date, datetime
    for at in (datetime(2026, 3, 25, 0, 30), datetime(2026, 11, 10, 23, 30), datetime(2026, 7, 1, 12, 0)):
        a, b = (datetime.fromtimestamp(t, insights.PACIFIC).date() for t in insights._weeks(at.replace(tzinfo=insights.PACIFIC).timestamp()))
        assert (b - a).days + 1 == 28 and (date(at.year, at.month, at.day) - b).days == insights.LATE_D
