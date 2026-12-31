"""Over the daily number the user decides: from the clip to the message on the phone and its link (posting.tell_no_place, notify)."""
from __future__ import annotations

import time

import pytest

from clipper import notify, posting
from test_growth import full, world  # noqa: F401  (fixture)
from test_pace import DAY
from test_workflow import api, flush, ntfy, ok  # noqa: F401  (fixtures)


def test_from_the_clip_to_the_link_on_the_phone(world, ntfy, api, monkeypatch):      # noqa: F811
    send = notify.send
    w = world()
    monkeypatch.setattr(notify, "send", send)
    ok(api.post("/api/phone", {"on": True, "url": ntfy.url, "page": "https://clipper.example", "tz": "America/Edmonton"}))
    full(w)
    big = w.clip("youtube-star", 8.0)
    posting.tell_no_place(w.cfg, w.acct(), w.store, w.now)
    flush()
    (m,) = ntfy.got
    assert m["click"] == f"https://clipper.example/?clip={big}" and m["title"].endswith("post this one too?") and "UTC" not in m["message"]


def test_the_questions_have_places_of_their_own(cfg, ntfy, monkeypatch):      # noqa: F811
    monkeypatch.setattr(notify, "night", lambda *a: False)
    notify.phone_set(cfg, True, ntfy.url)
    for i in range(12):
        notify.send(cfg, "run", f"big {i}", "x", phone=True, once=f"{notify.BIG}{i}")
        flush()
    assert len(ntfy.got) == notify.PHONE_BIG
    for i in range(7):
        notify.send(cfg, "run", f"thing {i}", "x", phone=True)
        flush()
    notify.send(cfg, "run", "3 clips wait for you", "x", phone=True, once=notify.WAIT + "1")
    flush()
    assert len(ntfy.got) == notify.PHONE_BIG + notify.PHONE_A_DAY + 1


@pytest.mark.parametrize("hours,at,quiet", [("23:00-08:00", "2026-12-31T06:30", True), ("23:00-08:00", "2026-12-31T04:30", False), ("23:00-08:00", "2026-12-31T13:59", True),
                                            ("23:00-08:00", "2026-12-31T14:01", False), ("01:00-05:00", "2026-12-31T06:30", False)])
def test_the_night_is_the_one_of_the_user(cfg, ntfy, hours, at, quiet):      # noqa: F811
    from datetime import datetime, timezone
    t = datetime.fromisoformat(at).replace(tzinfo=timezone.utc).timestamp()
    notify.phone_set(cfg, True, ntfy.url, tz="Etc/GMT+6", hours=hours)       # Alberta: 6 hours behind UTC, also in winter
    assert notify.night(cfg, t) == quiet
    with pytest.raises(ValueError):
        notify.phone_set(cfg, True, ntfy.url, hours="25:00-08:00")


def test_only_a_plain_page_address_is_kept(cfg, ntfy):      # noqa: F811
    assert notify.phone_set(cfg, True, ntfy.url, page="https://a.example/x?key=1", tz="No/Where")["page"] == ""
    assert notify.phone_set(cfg, True, ntfy.url, page="https://a.example")["page"] == "https://a.example"
    assert notify.phone_set(cfg, True, ntfy.url)["page"] == "https://a.example" and time.time() and DAY


@pytest.fixture
def real(world, ntfy, cfg, monkeypatch):      # noqa: F811
    """A world with the real messages, a fake server and one clock for all."""
    send = notify.send

    def make(at="2026-12-31T18:00", **kw):
        from datetime import datetime, timezone
        w = world(**kw)
        monkeypatch.setattr(notify, "send", send)
        w.now = datetime.fromisoformat(at).replace(tzinfo=timezone.utc).timestamp()
        monkeypatch.setattr(notify.time, "time", lambda: w.now)
        notify.phone_set(cfg, True, ntfy.url, page="https://a.example", tz="Etc/GMT+6")
        w.ask = lambda: (posting.tell_no_place(w.cfg, w.acct(), w.store, w.now), flush(), notify.phone_flush(w.cfg))
        return w
    return make


def test_a_collected_message_does_not_come_late_in_the_night(real, ntfy):      # noqa: F811
    w = real("2027-01-01T04:50")                 # 22:50 in Alberta
    full(w)
    a, b = w.clip("youtube-a", 5.0), w.clip("youtube-b", 5.0)
    ntfy.code = 500
    w.ask()
    ntfy.got.clear()
    ntfy.code = 200
    for _ in range(18):                          # the server is back at 23:20; until 07:50
        w.now += 1800
        w.store._run("UPDATE posts SET posted_wall=posted_wall+1800")      # the 20 stay used up
        w.ask()
    assert not ntfy.got
    w.store.reject(a)
    w.now += 900
    w.ask()
    assert [g["title"] for g in ntfy.got] == ["1 clip waits for you"], "made anew at 08:05 with what still waits"
    w.now += 3 * 3600
    w.ask()
    assert len(ntfy.got) == 1 and b


@pytest.mark.parametrize("score", [5.0, 8.0])
def test_a_kill_after_the_sending_does_not_repeat_it(real, ntfy, monkeypatch, score):      # noqa: F811
    class Killed(BaseException):
        pass
    w = real()
    full(w)
    w.clip("youtube-a", score)
    post, put = notify._phone_post, notify._phone_put

    def killed(*a, **k):
        put(*a, **k)
        monkeypatch.setattr(notify, "_phone_post", lambda *a: (post(*a), (_ for _ in ()).throw(Killed()))[0])
        with pytest.raises(Killed):
            notify.phone_flush(w.cfg)
        monkeypatch.setattr(notify, "_phone_post", post)
        raise Killed
    monkeypatch.setattr(notify, "_phone_put", killed)
    with pytest.raises(Killed):
        w.ask()
    monkeypatch.setattr(notify, "_phone_put", put)
    for _ in range(4):
        w.now += 3600
        w.store._run("UPDATE posts SET posted_wall=posted_wall+3600")
        w.ask()
    assert len(ntfy.got) == 1


@pytest.mark.parametrize("key,setting", [("youtube-a", "game"), ("youtube-speed", "outside")])
def test_a_big_moment_behind_others_is_asked_within_ten_minutes_although_places_are_free(real, ntfy, key, setting):      # noqa: F811
    w = real(per_streamer_daily=8)
    full(w, 8)                                   # 12 places are free
    w.store._run("UPDATE posts SET posted_wall=?-60 WHERE posted_wall=(SELECT MAX(posted_wall) FROM posts)", (w.now,))
    for i in range(5):
        w.clip(f"youtube-x{i}", 9.0, banger=True, star=True, setting="outside")
    c = w.clip(key, 7.0, star=True, setting=setting)
    for _ in range(11):
        w.ask()
        w.now += 60
    assert any(c in g.get("click", "") or "big moments" in g["title"] for g in ntfy.got)


def test_a_big_moment_that_newer_ones_overtake_is_asked_too(real, ntfy):      # noqa: F811
    """The replay: next in line for its first 5 minutes, then 210 minutes behind newer ones without a word."""
    w = real(per_streamer_daily=8)
    full(w, 8)
    w.store._run("UPDATE posts SET posted_wall=?-60 WHERE posted_wall=(SELECT MAX(posted_wall) FROM posts)", (w.now,))
    c = w.clip("youtube-speed", 7.0, star=True, setting="outside")
    w.ask()
    assert not ntfy.got, "it goes out in 24 minutes"
    for m in range(11):
        if m == 5:
            w.clip("youtube-y", 9.0, banger=True, star=True, setting="outside")
        w.now += 60
        w.ask()
    assert any(g["click"].endswith(c) or "big moments" in g["title"] for g in ntfy.got)
