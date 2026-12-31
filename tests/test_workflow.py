"""The working day of the user: faults are told, uploads without an answer are asked about, posting can be stopped, and the data has a copy."""
from __future__ import annotations

import json
import logging
import os
import signal
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from clipper import accounts, captions, config as C, janitor, notify, posting, recorder, review, secrets
from clipper.store import Store
from conftest import Api
from test_pace import DAY, HOUR, World

SEND = notify.send


@pytest.fixture
def world(cfg, monkeypatch):
    return lambda **k: World(cfg, monkeypatch, **k)


@pytest.fixture
def api(cfg):
    srv = review.make_server(cfg, 0)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield Api(srv)
    srv.shutdown()
    srv.server_close()


def ok(r):
    assert r[0] == 200, r
    return json.loads(r[1])


# ---------------------------------------------------------------- 1: messages on the phone
@pytest.fixture
def ntfy():
    """A message server on this machine: what it got, and what it answers."""
    box = SimpleNamespace(got=[], code=200, body=b'{"id":"x"}')

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            box.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(box.code)
            self.end_headers()
            self.wfile.write(box.body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    box.url = f"http://127.0.0.1:{srv.server_address[1]}"
    yield box
    srv.shutdown()


def flush():
    for t in threading.enumerate():
        if t.name == "phone":
            t.join(5)


def test_what_needs_the_user_reaches_the_phone_once_a_day(cfg, ntfy, monkeypatch):
    notify.send(cfg, "login", "A needs attention", "x")
    flush()
    assert not ntfy.got, "off until the user turns it on"
    d = notify.phone_set(cfg, True, ntfy.url)
    assert len(d["topic"]) > 30 and d["topic"] not in (cfg.data_dir / "phone.json").read_text()
    for _ in range(3):
        notify.send(cfg, "login", "A needs attention", "sign in, token=abcdefghijk")
        notify.send(cfg, "uploaded", "Posted", "a clip")
        flush()
    assert [(g["topic"], g["title"]) for g in ntfy.got] == [(d["topic"], "A needs attention")] and "abcdefghijk" not in str(ntfy.got)
    for i in range(20):
        notify.send(cfg, "run", f"thing {i}", "x", phone=True)
        flush()
    assert len(ntfy.got) == notify.PHONE_A_DAY
    assert notify.phone_set(cfg, True, ntfy.url)["topic"] == d["topic"], "the phone need not subscribe again"


def test_a_message_that_did_not_get_through_is_sent_later_and_said(cfg, ntfy, api):
    notify.phone_set(cfg, True, ntfy.url)
    ntfy.code = 500
    notify.send(cfg, "login", "A needs attention", "x")
    flush()
    assert "500" in notify.phone_view(cfg)["failed"]["why"]
    assert ok(api.get("/api/clips"))["phone_failed"]
    ntfy.code = 200
    notify.phone_flush(cfg)                     # the page does it every 30 seconds, also after a restart
    notify.phone_flush(cfg)
    assert [g["title"] for g in ntfy.got] == ["A needs attention"] * 2 and not notify.phone_view(cfg)["failed"] and not ok(api.get("/api/clips"))["phone_failed"]


def test_five_hot_clips_leave_room_for_what_stops_everything(cfg, ntfy):
    notify.phone_set(cfg, True, ntfy.url)
    for i in range(5):
        notify.send(cfg, "run", f"Speed clip {i}", "x", phone=True, once=f"hot:{i}")
        flush()
    assert len(ntfy.got) == 2
    for i in range(5):
        notify.send(cfg, "run", f"thing {i}", "x", phone=True)
        flush()
    assert len(ntfy.got) == notify.PHONE_A_DAY
    notify.send(cfg, "stopped", "Clipper has stopped", "x", phone=True)
    flush()
    notify.send(cfg, "login", "A needs attention", "x")
    flush()
    assert [g["title"] for g in ntfy.got[5:]] == ["Clipper has stopped", "A needs attention"]


def test_what_the_user_switched_is_no_message(world, api, monkeypatch):
    world()
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    for stop in (True, False):
        ok(api.post("/api/posting", {"stop": stop}))
    ok(api.post("/api/accounts/yt-a", {"mode": "manual"}))
    ok(api.post("/api/accounts/yt-a", {"mode": "auto"}))
    assert not said


@pytest.mark.parametrize("oom,rounds,told", [(True, 2, 0), (True, 3, 1), (False, 4, 0)])
def test_a_service_that_hits_the_memory_limit_again_and_again_is_told(cfg, tmp_path, monkeypatch, ntfy, oom, rounds, told):
    from clipper import __main__ as m, crash
    notify.phone_set(cfg, True, ntfy.url)
    (tmp_path / "config.toml").write_text((C.ROOT / "config.example.toml").read_text())

    class Child:
        returncode = None

        def __init__(self, *a, **k):
            stop[0]()                       # systemd stops the whole service in the normal way

        def poll(self):
            return self.returncode

        def wait(self, *a):
            self.returncode = 0
            return 0

        def send_signal(self, *a):
            self.returncode = 0
        terminate = kill = send_signal
    stop = [None]
    monkeypatch.setattr(m, "install_signal_handlers", lambda f: stop.__setitem__(0, f))
    monkeypatch.setattr(m.subprocess, "Popen", Child)
    monkeypatch.setattr(crash, "out_of_memory", lambda: oom)
    for _ in range(rounds):
        m.main(["start", "--config", str(tmp_path / "config.toml"), "--no-open", "--port", "8798"])
    assert [g["title"] for g in ntfy.got] == ["Clipper keeps stopping"] * told


def test_the_box_on_the_page_says_only_what_it_knows(api, ntfy):
    assert ok(api.get("/api/phone"))["on"] is False and ok(api.get("/api/clips"))["ask_phone"]
    for bad in ("file:///etc/passwd", "ntfy", "http://a/b", "http://u:p@a", "http://a b"):
        assert api.post("/api/phone", {"on": True, "url": bad})[0] == 400
    assert ok(api.post("/api/phone", {"on": True, "url": ntfy.url}))["topic"]
    assert api.post("/api/phone/test")[0] == 200
    ntfy.body = b"<html>hello"
    assert api.post("/api/phone/test")[0] == 502
    assert not ok(api.get("/api/clips"))["ask_phone"]


def test_a_stopped_clipper_is_told_by_the_page(cfg, monkeypatch):
    said, t = [], [1000.0]
    f = cfg.data_dir / "status.json"
    f.write_text("{}")
    os.utime(f, (1000, 1000))
    monkeypatch.setattr(notify.time, "time", lambda: t[0])
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append((t[0], title)))

    class Stop:
        def wait(self, s):
            t[0] += s
            if t[0] < 1500:
                os.utime(f, (t[0], t[0]))
            return t[0] > 5000
    notify.watch_the_watcher(cfg, Stop())
    assert len(said) == 1 and 2050 < said[0][0] < 2150


# ---------------------------------------------------------------- 2: a day without a post
@pytest.mark.parametrize("why", ["no clips", "old clips", "max_age", "quiet all day", "wrong name", "min score 10"])
def test_every_silent_day_is_told_and_stands_under_needs_you(world, monkeypatch, why):
    w = world()
    w.clip()
    w.run(0.1)
    assert len(w.sent) == 1
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, text="", *a, **k: "no post for a day" in title and said.append((text, k.get("phone"))))
    rule = {"max_age": {"criteria": {"max_age_hours": 0.5}}, "quiet all day": {"limits": {"quiet_hours": "00:00-23:59"}}, "wrong name": {"criteria": {"streamers": ["Nobody"]}},
            "min score 10": {"criteria": {"min_score": 10}}}.get(why)
    if rule:
        accounts.update(w.cfg, "yt-a", rule)
    clips = [] if why == "no clips" else [(w.now + 1, {})]
    if why == "old clips":
        w.clip(at=w.now - 50 * HOUR)
        clips = []
    if why in ("max_age", "quiet all day"):         # one could slip out: at once, or in the minute before midnight
        monkeypatch.setattr(w.store, "claim_auto", lambda *a, **k: 0)
    w.run(3, clips, step=900)
    assert len(w.sent) == 1 and len(said) == 1 and said[0][0].strip() and said[0][1], said
    p = posting.pace(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now)
    assert p["silent"] and p["why"]


def test_manual_stopped_or_just_switched_on_is_not_silent(world):
    w = world()
    w.clip()
    w.run(0.1)
    w.now += 3 * DAY
    silent = lambda: posting.silent_since(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now)     # noqa: E731
    assert silent()
    posting.set_stopped(w.cfg, w.store, True)
    assert not silent()
    posting.set_stopped(w.cfg, w.store, False)
    assert not silent()
    w.now += DAY
    assert silent()
    accounts.update(w.cfg, "yt-a", {"mode": "manual"})
    assert not silent()


# ---------------------------------------------------------------- 4: nobody could be checked
T = "[plugins.youtube][error] Could not get video info - "


def rec(cfg, key="youtube-a", platform="youtube"):
    r = recorder.Recorder(SimpleNamespace(key=key, platform=platform), cfg, threading.Event())
    r.log = SimpleNamespace(info=lambda *a: r.lines.append(a[-1]))
    r.lines = []
    return r


@pytest.mark.parametrize("line", [T + "OK: We're experiencing technical difficulties.", T + "LOGIN_REQUIRED: Sign in to confirm you’re not a bot",
                                  "[cli][error] Unable to open URL: https://x (HTTPSConnectionPool(host='www.youtube.com', port=443): Max retries exceeded)"])
def test_no_answer_for_half_an_hour_is_not_offline(cfg, line):
    a, b = rec(cfg), rec(cfg, "youtube-b")
    for t in range(0, 1900, 40):
        a._note(line, 1000 + t)
        b._note(line, 1000 + t)
        assert bool(recorder.no_answer([a, b], 1000 + t)) == (t >= 1800)
    assert recorder.no_answer([a, b], 2880)["platform"] == "YouTube"
    assert not recorder.no_answer([a, b, rec(cfg, "youtube-c")], 2880), "one answers"
    b._note(T + "LIVE_STREAM_OFFLINE: This live event will begin in 5 hours.", 2881)
    assert not recorder.no_answer([a, b], 2882)
    assert not recorder.no_answer([a], 4000), "long ago"


def test_the_same_answer_is_logged_once_an_hour(cfg):
    a = rec(cfg)
    for t in range(0, 7100, 30):
        a._note(T + f"LIVE_STREAM_OFFLINE: This live event will begin in {t // 60} minutes.", 1000 + t)
        a._note("[cli][info] Opening stream: 1080p60 (hls)", 1000 + t) if t == 60 else None
    assert len(a.lines) == 3


def test_a_full_disk_records_nothing_and_says_so(cfg, monkeypatch):
    monkeypatch.setattr(recorder.shutil, "disk_usage", lambda p: SimpleNamespace(free=4e9))
    r, ran = rec(cfg), []
    r._run_once = lambda: ran.append(1)
    r.stop = SimpleNamespace(is_set=lambda n=iter([0, 0, 1]): next(n), wait=lambda s: False)
    r._supervise()
    assert not ran and recorder.disk_low(cfg)
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    rep = notify.Reporter(cfg, None, {}, SimpleNamespace(q=SimpleNamespace(qsize=lambda: 0)), [], threading.Event(), lambda: None)
    for _ in range(3):
        rep._troubles(rep.snapshot())
    assert said == ["The server disk is almost full"]


# ---------------------------------------------------------------- 5: an upload without an answer
def unclear(w, title="T"):
    from clipper import youtube
    cid = w.clip()
    w.store._run("UPDATE clips SET title=? WHERE id=?", (title, cid))
    w.answer = lambda clip: youtube.Unclear()
    w.worker.tick()
    w.answer = lambda clip: None
    assert [u["clip_id"] for u in w.store.unclear()] == [cid]
    return cid


def test_it_is_there(world, api):
    w = world()
    cid = unclear(w)
    d = ok(api.get("/api/clips"))["unclear"]
    assert [(u["id"], u["account"], u["name"]) for u in d] == [(cid, "yt-a", "A")]
    at = d[0]["at"]
    assert api.post(f"/api/clips/{cid}/there", {"account": "yt-a"})[0] == 200
    p = w.store.get_post(cid, "yt-a")
    assert (p["status"], p["posted_wall"], p["thumb"]) == ("posted", at, None) and w.store.get(cid)["status"] == "uploaded"
    assert api.post(f"/api/clips/{cid}/there", {"account": "yt-a"})[0] == 409
    w.run(0.5)
    assert not w.sent, "never posted again by itself"


def feed_of(w, monkeypatch, *videos):
    from clipper import trends
    accounts._mutate(w.cfg, lambda d: d["accounts"][0].update(remote_id="UC" + "a" * 22))
    monkeypatch.setattr(trends, "_fetch", lambda url, **k: ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">' + "".join(
        f'<entry><yt:videoId>{v}</yt:videoId><title>T</title><published>{time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(w.now))}</published></entry>' for v in videos) + "</feed>").encode())


def test_the_video_of_another_clip_is_not_taken(world, monkeypatch):
    w = world()
    other = w.clip()
    w.worker.tick()
    w.store._run("UPDATE posts SET remote_id='aaaaaaaaaaa' WHERE clip_id=?", (other,))
    w.now += 3600
    unclear(w)
    feed_of(w, monkeypatch, "aaaaaaaaaaa")
    assert posting.find_unclear(w.cfg, w.store, accounts.get(w.cfg, "yt-a"), w.now) == 0
    feed_of(w, monkeypatch, "aaaaaaaaaaa", "bbbbbbbbbbb")
    assert posting.find_unclear(w.cfg, w.store, accounts.get(w.cfg, "yt-a"), w.now) == 1


def test_one_video_and_two_lost_uploads_with_its_title_is_asked(world, monkeypatch):
    w = world()
    unclear(w)
    w.now += 3600
    b = w.clip()
    w.store._run("UPDATE clips SET title='T' WHERE id=?", (b,))
    w.store.claim_post(b, "yt-a", "youtube", True)
    w.store.reset_stuck_posts()
    feed_of(w, monkeypatch, "aaaaaaaaaaa")
    assert posting.find_unclear(w.cfg, w.store, accounts.get(w.cfg, "yt-a"), w.now) == 0 and len(w.store.unclear()) == 2


@pytest.mark.parametrize("found", [True, False])
def test_the_channels_own_list_answers_first(world, monkeypatch, found):
    from clipper import trends
    w = world()
    accounts.update(w.cfg, "yt-a", {})
    accounts._mutate(w.cfg, lambda d: d["accounts"][0].update(remote_id="UC" + "a" * 22))
    cid = unclear(w, "A  title & more")
    asked = []

    def feed(url, **k):
        asked.append(url)
        t = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(w.now - 100))
        return (f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"><entry><yt:videoId>abcdefghijk</yt:videoId>'
                f'<title>{"A title &amp; more" if found else "Another"}</title><published>{t}</published></entry></feed>').encode()
    monkeypatch.setattr(trends, "_fetch", feed)
    w.run(0.2)
    p = w.store.get_post(cid, "yt-a")
    assert asked and (p["status"], p["remote_id"]) == (("posted", "abcdefghijk") if found else ("failed", None)) and not w.sent
    assert bool(w.store.unclear()) is not found


def test_killed_in_the_middle_of_an_upload_it_is_asked_and_not_repeated(world, monkeypatch):
    from clipper import youtube
    w = world()
    cid = w.clip()
    pid = os.fork()
    if not pid:
        youtube.upload_to = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
        try:
            w.worker.tick()
        finally:
            os._exit(1)
    assert os.waitpid(pid, 0)[1] == signal.SIGKILL
    assert not w.store.unclear() and w.store.get_post(cid, "yt-a")["status"] == "posting"
    w.now += 3600
    w.worker = posting.AccountWorker(w.cfg, w.store, "yt-a")
    w.run(0.5)
    assert not w.sent and [u["clip_id"] for u in w.store.unclear()] == [cid]


# ---------------------------------------------------------------- 6: stop posting
def test_stop_holds_everything_that_goes_out_by_itself(world, api):
    w = world()
    a = w.clip()
    imp = w.clip(origin="tiktok")
    w.store._run("UPDATE clips SET auto_post='yt-a' WHERE id=?", (imp,))
    assert ok(api.post("/api/posting", {"stop": True}))["stopped"]
    w.run(1)
    assert not w.sent and "stopped" in posting.pace(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now)["why"] and ok(api.get("/api/clips"))["stopped"]
    byhand = w.clip()
    assert w.store.queue_post(byhand, "yt-a", "youtube", True)
    w.run(0.05)
    assert [i for _t, i in w.sent] == [byhand], "what the user sends goes out"
    ok(api.post("/api/posting", {"stop": False}))
    w.run(0.6)
    assert {i for _t, i in w.sent} >= {a, imp}


def test_a_clip_that_was_taken_but_not_sent_is_held_and_a_running_upload_ends(world):
    w = world()
    w.clip()
    w.answer = lambda clip: posting.set_stopped(w.cfg, w.store, True)
    w.worker.tick()
    assert len(w.sent) == 1, "it was running"
    c2 = w.store.get(w.clip())
    assert not w.worker._may_send(c2, False) and w.worker._may_send(c2, True, w.now + 1)


@pytest.mark.parametrize("body", [{}, {"stop": "yes"}, {"stop": None}, {"stop": 0}])
def test_only_true_or_false_switches_posting(world, api, body):
    w = world()
    ok(api.post("/api/posting", {"stop": True}))
    assert api.post("/api/posting", body)[0] == 400 and posting.stopped(w.cfg)


def test_posts_by_hand_from_before_the_stop_stay_in_the_list(world, api):
    w = world(mode="manual")
    ids = [w.clip() for _ in range(4)]
    for i in ids:
        w.now += 1
        assert w.store.queue_post(i, "yt-a", "youtube", True)
    w.answer = lambda clip: ok(api.post("/api/posting", {"stop": True})) and None        # pressed while the first one uploads
    w.worker.tick()
    w.answer = lambda clip: None
    w.run(1)
    assert [i for _t, i in w.sent] == ids[:1]
    assert [(p["status"], p["error"]) for p in (w.store.get_post(i, "yt-a") for i in ids[1:])] == [("failed", posting.TAKEN_BACK)] * 3 and w.store.get(ids[1])["status"] == "pending"
    w.now += 1
    assert w.store.queue_post(ids[1], "yt-a", "youtube", True)
    w.run(0.05)
    assert [i for _t, i in w.sent] == ids[:2], "pressed again after the stop"
    ok(api.post("/api/posting", {"stop": False}))
    w.run(1)
    assert [i for _t, i in w.sent] == ids[:2], "nor after the start"


def test_a_post_by_hand_that_met_the_daily_limit_does_not_go_out_while_stopped(world, api):
    from clipper import youtube
    w = world(mode="manual")
    c = w.clip()
    w.store.queue_post(c, "yt-a", "youtube", True)
    w.answer = lambda clip: youtube.QuotaExceeded("full")
    w.worker.tick()
    w.answer = lambda clip: None
    w.now += 1
    ok(api.post("/api/posting", {"stop": True}))
    w.run(2)
    assert not w.sent


def test_a_post_from_the_page_that_waits_for_its_turn_is_stopped_too(world):
    w = world(mode="manual")
    a, b = w.clip(), w.clip()
    hold = threading.Event()
    begun = threading.Event()

    def answer(clip):
        begun.set()
        hold.wait(10)
    w.answer = answer
    r1 = posting.post_now(w.cfg, w.store, a, ["yt-a"])
    assert begun.wait(10)
    r2 = posting.post_now(w.cfg, w.store, b, ["yt-a"])
    w.now += 1
    posting.set_stopped(w.cfg, w.store, True)
    hold.set()
    assert r1["wait"](10) and r2["wait"](10)
    assert [i for _t, i in w.sent] == [a] and w.store.get_post(b, "yt-a")["error"] == posting.TAKEN_BACK


# ---------------------------------------------------------------- 7: a streamer who was removed
def test_the_waiting_clips_of_a_removed_streamer_are_offered(cfg, api, monkeypatch):
    s = Store(cfg.db_path)
    C.write_json_atomic(C.streams_path(), [{"url": "https://www.youtube.com/@aaa", "name": "Aaa"}, {"url": "https://www.youtube.com/@bbb"}])
    key = ok(api.get("/api/streams"))["streams"][0]["key"]
    for i, (k, o) in enumerate([(key, None), ("vod-" + key, "vod"), (key, "tiktok"), ("youtube-other", None)]):
        s.add_clip(f"c{i}", k, "x.mp4", "", "t", "", {}, stream_key=k, origin=o)
    assert ok(api.post("/api/streams", {"action": "update", "key": key, "changes": {"star": True}}))["left"] == 0
    r = ok(api.post("/api/streams", {"action": "delete", "key": key}))
    assert (r["left"], r["left_part"]) == (2, False)
    assert ok(api.post("/api/streams", {"action": "reject_waiting", "key": key}))["n"] == 2
    assert [c["id"] for c in s.list("pending")] == ["c2", "c3"]


def test_the_question_names_the_next_part_of_a_story(cfg, api):
    s = Store(cfg.db_path)
    C.write_json_atomic(C.streams_path(), [{"url": "https://www.youtube.com/@aaa"}])
    key = ok(api.get("/api/streams"))["streams"][0]["key"]
    s.add_clip("x-part2-story", key, "x.mp4", "", "t", "", {}, stream_key=key, ai_json=json.dumps({"story": {"series": {"n": 2, "ids": ["x-part1-story", "x-part2-story"]}}}))
    r = ok(api.post("/api/streams", {"action": "update", "key": key, "changes": {"enabled": False}}))
    assert (r["left"], r["left_part"]) == (1, True)


# ---------------------------------------------------------------- 8: captions are down, and the minutes
def test_without_captions_only_hot_clips_go_out(world, monkeypatch):
    w = world()
    before = w.clip(at=w.now - 3 * HOUR)
    C.write_json_atomic(C.data_dir() / "stt_state.json", {"since": w.now, "reason": "x"})
    bare, heard = w.clip(), w.clip(heard={"lang": "en"})
    hot = w.clip(star=True, event="x")
    why = {c["id"]: y for c, _p, y in posting.queue(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now)}
    assert "captions" in why[bare] and not why[before] and not why[heard] and not why[hot], why
    captions._stt_ok()
    assert not dict((c["id"], y) for c, _p, y in posting.queue(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now))[bare]


def test_the_minutes_are_counted_and_told_at_80_percent(cfg, tmp_path, monkeypatch):
    import wave
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    with wave.open(str(tmp_path / "a.wav"), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(100), f.writeframes(b"\0\0" * 100 * 60 * 3)
    cfg.captions.minutes_a_month = 10
    for _ in range(4):
        captions._count_minutes(tmp_path / "a.wav", cfg.captions)
    assert captions.minutes(cfg.captions) == {"used": 12, "limit": 10, "near": True} and len(said) == 1
    C.write_json_atomic(C.data_dir() / "stt_minutes.json", {"month": "2020-01", "seconds": 9e9})
    assert captions.minutes(cfg.captions)["used"] == 0


# ---------------------------------------------------------------- 9: the copy of every night
def test_the_nightly_copy_opens_has_no_secrets_and_seven_stay(cfg, monkeypatch):
    s, said = Store(cfg.db_path), []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    s.add_clip("c1", "a", "x.mp4", "", "t", "", {})
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json='{"refresh_token": "very-secret-value-123"}')
    C.write_json_atomic(C.settings_path(), {"ai": {"min_score": 5}})
    j, root, now = janitor.Janitor(cfg, s, threading.Event()), cfg.data_dir / "backups", time.mktime((2026, 12, 20, 12, 0, 0, 0, 0, -1))
    for d in range(10):
        j.backup(now + d * DAY)
        j.backup(now + d * DAY)
    dirs = sorted(x.name for x in root.iterdir())
    assert len(dirs) == 7 and dirs[-1] == "2026-12-29" and not said
    new = root / dirs[-1]
    assert sqlite3.connect(new / "clips.sqlite").execute("SELECT id FROM clips").fetchall() == [("c1",)]
    assert json.loads((new / "settings.json").read_text())["ai"]["min_score"] == 5 and (new / "accounts.json").exists()
    assert not [f for f in root.rglob("*") if f.is_file() and b"very-secret" in f.read_bytes()] and not list(root.rglob("secrets"))


def test_putting_back_a_copy_as_the_faq_says_posts_nothing_twice(world):
    import shutil
    w = world()
    c = w.clip()
    day = janitor.make_backup(w.cfg, w.now)
    w.run(0.1)
    assert [i for _t, i in w.sent] == [c]
    for f in day.iterdir():
        shutil.copy(f, w.cfg.data_dir / f.name)
    (w.cfg.data_dir / "posting_stopped").touch()
    w.restart()
    w.run(1)
    assert len(w.sent) == 1 and w.store.get(c)["status"] == "pending"
    w.store.reject(c)
    posting.set_stopped(w.cfg, w.store, False)
    w.run(1)
    assert len(w.sent) == 1


def test_a_failed_copy_is_told_once_and_tried_again(cfg, monkeypatch, api):
    s, said = Store(cfg.db_path), []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    j, now, real = janitor.Janitor(cfg, s, threading.Event()), time.time(), janitor.make_backup
    monkeypatch.setattr(janitor, "make_backup", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    for m in range(0, 180, 1):
        j.backup(now + 60 * m)
    assert len(said) == 1 and ok(api.get("/api/clips"))["backup"]["why"] == "The disk is full."
    monkeypatch.setattr(janitor, "make_backup", real)
    j.backup(now + 4 * HOUR)
    assert not janitor.backup_trouble(cfg)


def test_killed_in_the_middle_of_the_copy_the_old_one_stays_good(cfg):
    s, now = Store(cfg.db_path), time.time()
    s.add_clip("c1", "a", "x.mp4", "", "t", "", {})
    good = janitor.make_backup(cfg, now - DAY)
    for where in ("scrub", "rename"):
        pid = os.fork()
        if not pid:
            die = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)      # noqa: E731
            C.write_json_atomic(C.settings_path(), {})
            setattr(*((secrets, "scrub", die) if where == "scrub" else (Path, "rename", die)))
            try:
                janitor.make_backup(cfg, now)
            finally:
                os._exit(1)
        assert os.waitpid(pid, 0)[1] == signal.SIGKILL
        assert [d for d in good.parent.iterdir() if not d.name.startswith(".")] == [good] and list(good.parent.glob(".new-*"))
    new = janitor.make_backup(cfg, now)
    assert sorted(good.parent.iterdir()) == [good, new]
    for d in (good, new):
        assert sqlite3.connect(d / "clips.sqlite").execute("PRAGMA integrity_check").fetchone() == ("ok",)


# ---------------------------------------------------------------- 10: too old
def test_a_clip_that_waited_a_week_is_skipped_and_its_video_goes(cfg):
    s, now = Store(cfg.db_path), time.time()
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}", mode="auto")

    def clip(cid, days, **k):
        (cfg.clips_dir / cid / "wm").mkdir(parents=True)
        for f in ("clip.mp4", "thumb.jpg", "wm/a.mp4"):
            (cfg.clips_dir / cid / f).write_bytes(b"x")
        s.add_clip(cid, "a", str(cfg.clips_dir / cid / "clip.mp4"), "", "t", "", {}, created_wall=now - days * DAY, **k)
    clip("old", 8), clip("young", 6), clip("a-1-story", 9), clip("tt", 9, origin="tiktok"), clip("asked", 9), clip("sent", 9)
    s.queue_post("asked", "yt-a", "youtube", True)
    s.claim_post("sent", "yt-a", "youtube", True)
    s.reset_stuck_posts()
    j = janitor.Janitor(cfg, s, threading.Event())
    assert j.drop_old(now) == 1 and j.drop_old(now) == 0
    c = s.get("old")
    assert (c["status"], c["path"], c["error"]) == ("skipped", "", "too old to post") and not list((cfg.clips_dir / "old").rglob("*.mp4")) and (cfg.clips_dir / "old" / "thumb.jpg").exists()
    assert all((cfg.clips_dir / i / "clip.mp4").exists() for i in ("young", "a-1-story", "tt", "asked", "sent"))


def test_what_the_user_touched_is_never_thrown_out(cfg, api):
    s, now = Store(cfg.db_path), time.time()
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}", mode="auto")
    for i in ("restored", "edited", "listened", "byhand", "plain"):
        (cfg.clips_dir / i).mkdir(parents=True)
        (cfg.clips_dir / i / "clip.mp4").write_bytes(b"x")
        s.add_clip(i, "a", str(cfg.clips_dir / i / "clip.mp4"), "", "t", "", {}, created_wall=now - 9 * DAY, ai_json=json.dumps({"audience": {"held": "?", "ask": True}} if i == "listened" else {}))
    s._run("UPDATE clips SET status='rejected' WHERE id='restored'")
    ok(api.post("/api/clips/restored/restore"))
    ok(api.post("/api/clips/edited/save", {"title": "Mine", "description": ""}))
    ok(api.post("/api/clips/listened/language"))
    s.claim_post("byhand", "yt-a", "youtube", True)
    s.mark_post_failed("byhand", "yt-a", "refused")
    assert janitor.Janitor(cfg, s, threading.Event()).drop_old(now) == 1 and s.get("plain")["status"] == "skipped"
    assert all((cfg.clips_dir / i / "clip.mp4").exists() and s.get(i)["status"] == "pending" for i in ("restored", "edited", "listened", "byhand"))


# ---------------------------------------------------------------- 12: what a rule would have done
def test_saving_a_rule_that_lets_nothing_out_says_so(world, api):
    w = world()
    for h in range(1, 160, 2):
        w.clip(at=w.now - h * HOUR, key=f"youtube-{h % 7}", score=5 + h % 5)
    said = lambda **p: ok(api.post("/api/accounts/yt-a", p))["forecast"]      # noqa: E731
    n = lambda s: int(s.split(" of ")[0].split()[-1])       # noqa: E731
    base = n(said(limits={"posts_per_day": 20, "per_streamer_daily": 5}))
    assert base > 40
    for bad in ({"limits": {"quiet_hours": "00:00-23:59"}}, {"criteria": {"streamers": ["Nobody"]}}, {"criteria": {"min_score": 10}}, {"criteria": {"bangers_only": True}}):
        was = {g: {k: accounts.get(w.cfg, "yt-a")[g].get(k) for k in v} for g, v in bad.items()}
        assert said(**bad).startswith("With these rules 0 of 80 clips"), bad
        said(**was)
    assert 6 <= n(said(limits={"posts_per_day": 1})) <= 8
    assert not ok(api.post("/api/accounts/yt-a", {"youtube": {"privacy": "public"}}))["forecast"]
    r = ok(api.post("/api/settings", {"ai": {"min_score": 10}}))
    assert "With these rules 0 of 80" in r["message"]


# ---------------------------------------------------------------- a hot clip that needs a look
def test_a_hot_clip_that_needs_a_look_is_named_once(world, monkeypatch):
    w, said = world(), []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, text="", *a, **k: said.append((title, text, k.get("once"))) if "check" in title else None)
    why = {"sensitive": True, "sensitive_reason": "Music is the main sound."}
    hot = w.clip(star=True, event="x", **why)
    w.store._run("UPDATE clips SET display_name='Speed'")
    w.clip(**why), w.clip(star=True, event="x"), w.clip(star=True, event="x", check={"why": "the picture stands still"})
    p = posting.pace(w.cfg, accounts.get(w.cfg, "yt-a"), w.store, w.now)
    assert p["hot"] == [{"id": hot, "name": "Speed", "why": "music is the main sound"}]
    w.run(0.05)
    w.restart()
    w.run(0.05)
    assert [(t, o) for t, _x, o in said] == [("Speed clip waits for your check", "hot:" + hot)]


# ---------------------------------------------------------------- small things
@pytest.mark.parametrize("row,want", [
    ({"status": "failed", "error": "RuntimeError: no segments cover [1.0, 2.0]"}, "The recording has a gap here, so no clip could be made."),
    ({"status": "failed", "error": "interrupted: the clipper process stopped (or was killed) during this cut"}, "Clipper was restarted while it made this clip."),
    ({"status": "rejected", "error": "score 4 < min_score 5: Nothing happens."}, "Scored 4. Clips under 5 are not kept. Nothing happens."),
    ({"status": "skipped", "error": "too old to post"}, "Too old to post: it waited for more than a week, so its video was deleted.")])
def test_reasons_are_in_plain_words(row, want):
    d = review._public({"id": "a", "title": "Cut failed: youtube-x", **row}, 1.0, "none")
    assert d["error"] == want and d["title"] == "This clip could not be made"


def test_the_log_file_turns_with_two_writers(cfg, monkeypatch):
    monkeypatch.setattr(C, "LOG_MAX", 20_000)
    f, n = cfg.logs_dir / "clipper.log", 1500
    f.parent.mkdir(parents=True, exist_ok=True)

    def write(name):
        h = C.LogFile(f, encoding="utf-8")
        for i in range(n):
            h.emit(logging.LogRecord("x", 20, "", 0, f"{name} {i:05d} " + "x" * 20, None, None))
    pid = os.fork()
    if not pid:
        try:
            write("child")
            os._exit(0)
        finally:
            os._exit(1)
    write("mother")
    assert os.waitpid(pid, 0)[1] == 0
    files = sorted(f.parent.glob("clipper.log*"))
    assert {x.name for x in files} <= {"clipper.log", "clipper.log.1", "clipper.log.2", "clipper.log.3", "clipper.log.lock"} and len(files) >= 4
    assert all(x.stat().st_size < 25_000 for x in files)
    kept = "".join(x.read_text() for x in files)
    assert f"mother {n - 1:05d}" in kept and f"child {n - 1:05d}" in kept
