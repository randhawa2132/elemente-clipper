"""Repairs after the reviews on the day of the launch (31 December)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from clipper import ai, cutter, growth, insights, levels, notify, posting, recorder, story, trends, vod, vodchat, youtube
from clipper import platform_utils as pu
from test_growth import hit, put
from test_pace import world      # noqa: F401  (fixture)

DAY = 86400.0


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="needs /proc")
def test_a_number_that_another_program_has_now_does_not_stop_the_queue(cfg):
    """After a power cut the job of the last run stays "rendering", and its number can belong to anything."""
    other, ours = subprocess.Popen(["sleep", "30"]), subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "clipper"])
    try:
        assert pu.pid_alive(other.pid) and not vod._pid_alive(other.pid) and vod._pid_alive(ours.pid)
        with vod._txn(cfg) as jobs:
            jobs["a"] = {"id": "a", "status": "rendering", "owner_pid": other.pid, "updated": time.time(), "url": "u", "created": 1.0}
        assert vod.recover(cfg) == 1 and vod._claim_next(cfg) == "a"
    finally:
        for p in (other, ours):
            p.kill()
            p.wait()


def test_a_stop_waits_until_every_worker_has_written_down_its_moment(cfg):
    stop, written = threading.Event(), []
    c = cutter.Cutter(cfg, None, {}, stop)
    c.mark_interrupted = lambda: None
    c.process = lambda *_a: (stop.wait(), time.sleep(0.4), written.append(1))
    for _ in range(3):
        c.q.put(({"channel": "x"}, None, None, None, 0))
    c.start()
    while c.busy < 3:
        time.sleep(0.02)
    stop.set()
    c.join(5)
    assert len(written) == 3


def test_a_full_disk_reaches_the_phone_when_the_places_of_the_day_are_taken():
    assert {"login", "ig_login", "stopped", "storage"} <= notify.PHONE_ALWAYS


def test_the_usual_of_a_runaway_hit_comes_from_the_clean_posts(world):      # noqa: F811
    """36 views was the usual of the old posts with the still start, so any clip over 1,000 became a hit and went first for two weeks."""
    w = world()
    hit(w, 1834)
    assert growth.follows(w.store, w.now)
    for i in range(growth.RULE_N):
        put(w.store, 300 + i, w.now - 3 * DAY + i, 900, key="youtube-c")
    growth.facts(w.cfg, w.store)
    w.store._run("UPDATE posts SET features=json_set(features,'$.clean',json('true')) WHERE clip_id LIKE 'p3%'")
    growth._kept.clear()
    assert not growth.follows(w.store, w.now)


def test_the_plan_forgets_a_hit_that_is_over(monkeypatch):
    own = [{"video_id": str(i), "title": f"usual {i}", "views": 40, "age_hours": 48, "ours": {"clean": True}} for i in range(12)]
    own += [{"video_id": "a", "title": "A", "views": 9000, "age_hours": 60, "ours": {"clean": True}}]
    st, runs = {"usual": 30, "n": 20, "old": True}, [{"title": "A", "views": 9000, "usual": 40, "over": 0}]
    monkeypatch.setattr(growth, "standing", lambda *a, **k: st)
    monkeypatch.setattr(growth, "runs", lambda *a, **k: runs)
    assert [h["title"] for h in trends._hits(None, own, "x")] == ["A"]
    runs[0]["over"] = 5.0
    assert trends._hits(None, own, "x") == [] == trends._hits(None, [], "x")
    runs.clear()
    st.update(usual=900, old=False)
    assert trends._hits(None, own, "x") == [], "9,000 is not 20 times what a clean post has"


def test_the_plan_hears_what_does_worst(cfg, monkeypatch):
    groups = [{"kind": "theme", "value": f"g{i:02}", "views": 500 - i, "x": 2 - i / 10, "n": 20} for i in range(20)]
    monkeypatch.setattr(growth, "worked", lambda *a: groups)
    monkeypatch.setattr(growth, "standing", lambda *a, **k: {"n": 0, "groups": [], "old": False})
    monkeypatch.setattr(trends, "_hit", lambda *a: ("", {}))
    monkeypatch.setattr(insights, "losses", lambda *a: {"text": ""})
    monkeypatch.setattr(levels, "view", lambda *a: [])
    text = trends._measured(cfg, None, "x")
    assert all(g in text for g in ("g00", "g05", "g14", "g19")) and "g08" not in text


def test_a_measured_group_is_not_told_again_as_a_hint(cfg, monkeypatch):
    """The two lists had other names for the same streamer and length: the plan read both, with two different numbers."""
    now = time.time()
    rows = [{"age": 48, "at": now - 5 * 86400, "read": now, "clean": True, "views": v, "seconds": s, "name": n, "streamer": n, "title": "t", "clip_id": "c", "video_id": "v"}
            for n, s, v in [("Zed", 40, 100), ("Kim", 10, 10), ("Lee", 20, 55)] for _ in range(16)]
    for name in ("results", "_newest"):
        monkeypatch.setattr(growth, name, lambda *a, **k: rows)
    monkeypatch.setattr(growth, "runs", lambda *a, **k: [])
    monkeypatch.setattr(trends, "_hit", lambda *a: ("", {}))
    monkeypatch.setattr(insights, "losses", lambda *a: {"text": ""})
    monkeypatch.setattr(levels, "view", lambda *a: [])
    text = trends._measured(cfg, None, "x")
    assert [text.count(w) for w in ("Zed", "Kim", "30 s and longer", "15 to 29 s", "under 15 s")] == [1] * 5 and "a hint" not in text
    for s in (14.4, 14.6, 29.4, 29.6):
        assert ("Length", growth._length(s)) in growth.groups({"seconds": round(s)}), "one clip, one group"


def test_a_setting_saved_while_the_settings_are_read_is_used(monkeypatch):
    from clipper import __main__ as main
    order = []

    def read(args):
        order.append("read")
        raise KeyboardInterrupt
    monkeypatch.setattr(main.C, "override_stamp", lambda: order.append("stamp"))
    monkeypatch.setattr(main, "_cfg", read)
    with pytest.raises(KeyboardInterrupt):
        main._watch(None)
    assert order == ["stamp", "read"]


def test_the_research_can_be_switched_on_while_clipper_runs(cfg, monkeypatch):
    """It was only started when the switch was on at the start of the program."""
    ran, stop = [], threading.Event()
    monkeypatch.setattr(trends, "run", lambda *a, **k: ran.append(1) or {"status": "ok", "counts": {}, "sources": {}})
    cfg.trends.enabled = False
    r = trends.TrendRadar(cfg, None, stop)
    now = r.started_at + 61
    assert not r._should_run(now)
    cfg.trends.enabled = True
    assert r._should_run(now)
    src = Path(sys.modules["clipper"].__file__).with_name("__main__.py").read_text(encoding="utf-8")
    assert "TrendRadar(" in src and "if getattr(cfg.trends" not in src


def test_an_ended_program_does_not_keep_its_pipes(monkeypatch):
    monkeypatch.setattr(recorder, "_children", set())
    for _ in range(3):
        p = subprocess.Popen(["true"], stdout=subprocess.PIPE)
        recorder._register(p)
        p.wait()
    assert len(recorder._children) == 1


def test_a_clip_that_may_not_go_out_does_not_hold_the_others(world, monkeypatch):      # noqa: F811
    """The best clip shows a moment of a posted story: it was chosen and refused every 15 seconds, and for two days nothing went out."""
    w = world()
    for i in range(4):
        w.clip(f"youtube-{i}", 9.0 - i, id=f"s{i}")
    real = w.store.claim_auto
    monkeypatch.setattr(w.store, "same_moment", lambda cid: cid == "s0")
    monkeypatch.setattr(w.store, "claim_auto", lambda cid, *a, **k: None if cid == "s0" else real(cid, *a, **k))
    w.run(1)
    assert sorted(c for _t, c in w.sent) == ["s1", "s2", "s3"]


def test_of_equal_clips_the_clear_one_goes_first(world):      # noqa: F811
    w = world()
    for cid, clarity in (("dim", 5), ("clear", 8)):
        w.clip("youtube-a", 6.0, id=cid, at=w.now - 60)
        w.store._run("UPDATE clips SET brain=? WHERE id=?", (json.dumps({"clarity": clarity}), cid))
        assert growth.clear(w.store.get(cid)) == (clarity > 6)
    w.run(0.2)
    assert [c for _t, c in w.sent][:1] == ["clear"]


def test_a_failed_download_ends_the_chat_with_it(cfg, monkeypatch):
    """The chat went on and wrote "reading chat" into the ended job, and the whole queue waited for that job."""
    from clipper.store import Store
    cfg.ai.cli = "/no-such"
    monkeypatch.setattr(vod, "resolve_meta", lambda info: {"platform": "twitch", "vid": "2345678901", "title": "t", "duration": 7200.0, "handle": "x", "streamer": "X", "url": "https://www.twitch.tv/videos/2345678901", "game": ""})

    def chat(meta, lo, end, check, progress):
        for i in range(30):
            check()
            progress(i / 30)
            time.sleep(0.1)
        return []

    def download(cfg, ctl, meta, start, end, workdir, progress):
        (workdir / "ytdl.mp4").write_bytes(b"gigabytes")
        progress(end - start, end - start)
        raise RuntimeError("timed out")
    monkeypatch.setattr(vodchat, "fetch", chat)
    monkeypatch.setattr(vod, "download", download)
    with vod._txn(cfg) as jobs:
        jid = vod.add_job(jobs, url="https://www.twitch.tv/videos/2345678901", vid="2345678901", start=600, end=4200, auto=False, prio=2)
    assert vod._claim_next(cfg) == jid
    vod.run_job(cfg, Store(cfg.db_path), jid)
    before = vod.get_job(cfg, jid)["status"]
    time.sleep(1.5)
    assert before == vod.get_job(cfg, jid)["status"] == "failed" and not list(cfg.data_dir.rglob("ytdl*"))


def test_a_plan_that_is_a_little_too_long_loses_lines_not_the_day():
    keep = "- Mine: never talk about prices."
    text = trends.PLAYBOOK_TITLE + "\nupdated: 31 December\n\n" + "\n\n".join(h + "\n" + "\n".join(f"- {h.title()} rule {i}: start on the line right before it happens, then stop." for i in range(9)) for h in trends.PLAYBOOK_HEADINGS) + "\n" + keep
    assert len(text) > trends.PLAYBOOK_MAX and "too long" in trends.validate_playbook(text)
    short = trends._fit(text, [keep])
    assert trends.validate_playbook(short) is None and keep in short and all(f"{h.title()} rule 0" in short for h in trends.PLAYBOOK_HEADINGS)
    assert trends._fit(short, [keep]) == short


def test_the_page_shows_the_time_the_research_really_runs(cfg, monkeypatch):
    """After a run by hand in the evening it said the day after tomorrow."""
    ran = datetime(2026, 12, 31, 19, 45, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(trends, "load_latest", lambda c: {"ran_at": "2026-12-31T19:45:00+00:00", "status": "applied"})
    monkeypatch.setattr(trends, "_waits", lambda *a: False)
    cfg.trends.enabled, cfg.trends.run_at = True, "08:00"
    at = trends.next_run(cfg, ran + 60)
    assert at < ran + 86400 and trends.due(cfg, at + 1) and not trends.due(cfg, at - 60)


def test_a_heart_in_a_title_does_not_cost_the_post(cfg):
    clip = {"id": "a", "title": "Scout tells his chat I love you all <3", "description": "He <really> said it <3\n#scout", "tags_json": "[]", "ai_json": "{}", "display_name": "Scout"}
    s = youtube.build_body(cfg, clip)["snippet"]
    assert s["title"] == "Scout tells his chat I love you all" and not set("<>") & set(s["title"] + s["description"]) and "really" in s["description"]


@pytest.mark.parametrize("text, link", [("free skins at skins-gift.ru today", True), ("go to bigwin.bet now", True), ("lucky.xyz", True), ("He stops.In the end he won", False), ("GTA 6 at 4.5 fps", False)])
def test_links_of_strangers_are_seen(text, link):
    assert bool(ai._URL_RX.search(text)) == link


def test_posting_that_always_fails_is_told_once(cfg, monkeypatch):
    told, n = [], []
    monkeypatch.setattr(notify, "send", lambda c, event, title, *a, **k: told.append((title, k.get("phone"))))
    w = posting.AccountWorker.__new__(posting.AccountWorker)
    w.cfg, w.account_id, w.tick_s, w.stop_evt = cfg, "yt", 0, threading.Event()

    def tick():
        n.append(1)
        if len(n) > 50:
            w.stop_evt.set()
        raise ValueError("broken")
    w.tick = tick
    w.run()
    assert told == [("Posting does not work", True)]


def test_a_locked_database_at_the_start_does_not_end_the_stories(cfg, monkeypatch):
    class Stop(threading.Event):
        def wait(self, timeout=None):
            return super().wait(0.01)
    stop, looks = Stop(), []

    def locked(*_a):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(story, "clean", locked)
    monkeypatch.setattr(story, "tick", lambda *a: looks.append(1) or stop.set())
    monkeypatch.setattr(story, "_stop", story._stop)        # start() puts its own there: a set one would end the stories of every test after this one
    story.start(cfg, None, stop)
    for _ in range(200):
        if looks:
            break
        time.sleep(0.01)
    assert looks


def test_a_past_stream_does_not_make_again_what_was_made_live(cfg):
    from clipper.store import Store
    store = Store(cfg.db_path)
    for cid, key, status in (("live", "youtube-a", "pending"), ("before", "vod-youtube-a", "pending"), ("other", "youtube-b", "pending"), ("broken", "youtube-a", "failed")):
        store.add_clip(cid, key, "clip.mp4", "", cid, "", {}, status=status, stream_key=key, score=6)
    assert {m["id"] for m in store.moments("vod-youtube-a", "job")} == {"live", "before"}


def test_a_research_run_does_not_undo_what_the_user_did_meanwhile(cfg):
    trends.save_watchlist(cfg, [{"handle": "@a"}, {"handle": "@b", "channel_id": "UCb"}])
    rows = trends.load_watchlist(cfg)
    had = {n for r in rows for n in trends._wnames(r)}
    trends.remove_watch(cfg, "UCb")
    trends.save_watchlist(cfg, [*trends.load_watchlist(cfg), {"handle": "@c", "channel_id": "UCc", "source": "user"}])
    rows[0]["channel_id"] = "UCa"               # found by the run
    trends._save_after_run(cfg, [*rows, {"handle": "@d", "channel_id": "UCd", "source": "discovered"}, {"handle": "@c", "channel_id": "UCc", "source": "discovered"}], had)
    assert [(r["handle"], r["channel_id"], r["source"]) for r in trends.load_watchlist(cfg)] == [("@a", "UCa", "user"), ("@d", "UCd", "discovered"), ("@c", "UCc", "user")]


@pytest.mark.parametrize("likes, charts", [(["gaming", "irl"], ["20", "23"]), (["irl"], ["22", "23", "24"])])
def test_the_big_creators_fit_the_channel(monkeypatch, likes, charts):
    """For Indian gaming it found five family vlogs."""
    asked = []
    monkeypatch.setattr(trends, "_channel_stats", lambda *a: {})
    monkeypatch.setattr(trends, "_feeds", lambda *a: [])
    monkeypatch.setattr(trends, "_api_enrich", lambda *a: None)
    bud = type("Bud", (), {"api": lambda self, key, what, params, units: asked.append(params["videoCategoryId"]) or {}})()
    assert trends._find_setters(bud, "k", {"regions": ["IN"], "likes": likes}, [], set(), {}) == [] and asked == charts


@pytest.mark.parametrize("button, status", [("restore", "rejected"), ("language", "pending")])
def test_a_typed_title_counts_for_every_button(cfg, api, monkeypatch, button, status):
    from clipper import audience
    from clipper.store import Store
    from test_storage import add
    store = Store(cfg.db_path)
    add(cfg, store, "c1", status=status)
    monkeypatch.setattr(audience, "confirm", lambda *a: True)
    assert api.post(f"/api/clips/c1/{button}", {"title": " ", "description": "text"})[0] == 400 and store.get("c1")["status"] == status
    assert api.post(f"/api/clips/c1/{button}", {"title": "My  title", "description": "text"})[0] == 200
    assert store.get("c1")["title"] == "My title" and store.get("c1")["status"] == "pending"


def test_a_moment_inside_an_ad_lies_at_its_end_not_before():
    s = recorder.Session.__new__(recorder.Session)
    s.start_wall, s.anchors = 90.0, [(100.0, 10.0), (110.0, 20.0), (200.0, 30.0)]       # 80 seconds of ads between the second and the third piece
    assert [s.rec_pos(t) for t in (105.0, 130.0, 195.0, 203.0)] == [15.0, 20.0, 25.0, 33.0]
