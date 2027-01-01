"""Posting pace: the real worker, store and account registry on a fake clock with a fake uploader."""
from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
from httplib2 import Response, ServerNotFoundError

from clipper import accounts, audience, growth, notify, posting, review, storage, watermark, youtube
from clipper.config import write_json_atomic
from clipper.store import ClipKept, Store

IST = ZoneInfo("Asia/Kolkata")
DAY, HOUR = 86400.0, 3600.0
START = datetime(2026, 12, 7, 6, 30, tzinfo=IST).timestamp()        # quiet hours and the random minutes after them are over


class World:
    """tick() moves the clock; upload() is what YouTube does. Every upload is kept as (time, clip id)."""

    def __init__(self, cfg, monkeypatch, start=START, mode="auto", **limits):
        self.cfg, self.now, self.sent, self.answer = cfg, start, [], lambda clip: None
        monkeypatch.setattr(time, "time", lambda: self.now)
        monkeypatch.setattr(storage, "clip_video", lambda c, clip: Path("clip.mp4"))
        monkeypatch.setattr(watermark, "path_for", lambda c, clip, a: clip["path"])
        monkeypatch.setattr(youtube, "upload_to", self.upload)
        self.notices = []
        monkeypatch.setattr(notify, "send", lambda c, ev, *a, **k: self.notices.append("ask" if str(k.get("once")).startswith((notify.BIG, notify.WAIT)) else ev))      # "ask" = post this one too?
        self.store = Store(cfg.db_path)
        accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}", mode=mode,
                             overrides={"limits": limits} if limits else None)
        self.worker = posting.AccountWorker(cfg, self.store, "yt-a")
        self.n = 0

    def upload(self, cfg, acct, clip):
        self.now += 60
        e = self.answer(clip)
        if e:
            raise e
        self.sent.append((self.now, clip["id"]))
        return "v-" + clip["id"], "https://youtu.be/" + clip["id"]

    def clip(self, key="youtube-a", score=6.0, at=None, id=None, origin=None, source="ai", **ai):
        self.n += 1
        id = id or f"c{self.n}"
        self.store.add_clip(id, key, "clip.mp4", "", id, "", {}, created_wall=at or self.now, stream_key=key, score=score,
                            origin=origin, ai_json=json.dumps({"source": source, **ai}))
        return id

    def restart(self):
        self.store = Store(self.cfg.db_path)
        self.store.reset_stuck_posts()
        self.worker = posting.AccountWorker(self.cfg, self.store, "yt-a")

    def run(self, days, supply=(), step=180, at=None):
        """supply: (time, kwargs for clip) in order. at: {time: function} for things that happen in between."""
        todo, events, end = sorted(supply, key=lambda x: x[0]), sorted((at or {}).items()), self.now + days * DAY
        while self.now < end:
            while todo and todo[0][0] <= self.now:
                t, kw = todo.pop(0)
                self.clip(at=t, **kw)
            while events and events[0][0] <= self.now:
                events.pop(0)[1]()
            self.worker.tick()
            self.now += step

    def acct(self):
        return accounts.get(self.cfg, "yt-a")

    def pace(self, **kw):
        return posting.pace(self.cfg, self.acct(), self.store, self.now, **kw)

    def per_day(self, days, start=START):
        c = Counter(int((t - start) // DAY) for t, _ in self.sent)
        return [c[d] for d in range(days)]


def supply(days, per_day, streamers=5, start=START, seed=1):
    r = random.Random(seed)
    return [(start + r.random() * days * DAY, {"key": f"youtube-s{r.randrange(streamers)}", "score": r.choice([5.0, 6.0, 6.0, 7.0])})
            for _ in range(int(days * per_day))]


def check(w, cap=20, least=25 * 60, tz=IST, quiet=(2, 6)):
    """What must hold in every simulation, whatever happens."""
    t = [x for x, _ in w.sent]
    assert len({i for _, i in w.sent}) == len(t), "a clip went out twice"
    assert all(b - a >= least for a, b in zip(t, t[1:])), "a burst"
    assert all(b - a >= DAY for a, b in zip(t, t[cap:])), "over the daily number"
    assert not [x for x in t if quiet[0] <= datetime.fromtimestamp(x - 60, tz).hour < quiet[1]], "posted in the quiet hours"


@pytest.fixture
def world(cfg, monkeypatch):
    return lambda **kw: World(cfg, monkeypatch, **kw)


# ---------------------------------------------------------------- whole days
def test_many_clips_give_20_a_day(world, monkeypatch):
    w, real, twice = world(), posting.choose, []

    def choose(cfg, acct, store, now, *a):
        clip, first = real(cfg, acct, store, now, *a)
        last = (store.last_post("yt-a") or {}).get("key")
        if clip and clip["stream_key"] == last:
            twice.append({c["stream_key"] for c, _p in posting.rank(cfg, acct, store, now)} - {last})
        return clip, first
    monkeypatch.setattr(posting, "choose", choose)
    w.run(3, supply(3, 60, streamers=6))
    check(w)
    assert w.per_day(3) == [20, 20, 20]
    gaps = {round(b - a) for (a, _), (b, _) in zip(w.sent, w.sent[1:])}
    assert len(gaps) > 10                       # random spacing, no fixed beat (the clock here moves in steps of 3 minutes)
    keys = [w.store.get(i)["stream_key"] for _, i in w.sent]
    # one streamer twice in a row only when all the others have had their number of the day, or nothing of them waits
    assert not any(twice) and sum(a == b for a, b in zip(keys, keys[1:])) == len(twice) <= 1


def test_few_clips_all_go_out_and_nothing_else(world):
    w = world()
    w.run(3, supply(3, 8))
    check(w)
    waiting = w.store.list("pending")
    assert len(w.sent) + len(waiting) == 24 and len(waiting) <= 2


def test_catches_up_after_a_dry_spell_without_a_burst(world):
    w = world()
    w.run(2, [(START + DAY * 0.5, {"key": f"youtube-s{i % 5}", "score": 6.0}) for i in range(40)])
    check(w)
    first = [t for t, _ in w.sent if t < START + DAY]
    assert 9 <= len(first) <= 20                # 8 posting hours left: more than one an hour, none closer than 25 minutes


def test_restart_in_the_middle_changes_nothing(cfg, monkeypatch, world, tmp_path):
    w = world()
    w.run(3, supply(3, 60), at={START + h * HOUR + 7 * 60: w.restart for h in range(3, 70, 5)})
    check(w)
    assert w.per_day(3) == [20, 20, 20]


def test_failed_uploads_do_not_repeat_or_stop_the_day(world):
    w = world()
    n = [0]

    def answer(clip):
        n[0] += 1
        return RuntimeError("YouTube said no") if n[0] % 7 == 0 else None
    w.answer = answer
    w.run(3, supply(3, 60))
    check(w)
    failed = [p for i in w.store.list() for p in w.store.posts_for_clip(i["id"]) if p["status"] == "failed"]
    assert failed and all(p["attempts"] == 1 for p in failed)
    assert min(w.per_day(3)) >= 19


def test_a_bad_day_at_youtube_does_not_use_up_the_clips(world):
    w = world()
    w.answer = lambda clip: RuntimeError("server error")
    w.run(1, supply(1, 60))
    assert not w.sent and len(w.store.list("pending")) >= 45
    assert w.pace()["why"].startswith("The last upload failed")


def test_quota_stop_waits_for_pacific_midnight(world):
    w = world()
    stop = START + 10 * HOUR                    # 16:30 in India; midnight in California is 13:30
    w.answer = lambda clip: youtube.QuotaExceeded("quota") if stop < w.now < stop + 12 * HOUR else None
    pace = []
    w.run(3, supply(3, 60), at={stop + 5 * HOUR: w.restart, stop + 6 * HOUR: lambda: pace.append(w.pace())})
    check(w)
    after = min(t for t, _ in w.sent if t > stop + HOUR)
    assert datetime.fromtimestamp(after - 60, ZoneInfo("America/Los_Angeles")).strftime("%H:%M") in ("00:00", "00:01", "00:02", "00:03")
    assert "takes no more uploads today" in pace[0]["why"] and pace[0]["at"] <= after      # still known after the restart
    assert not [p for c in w.store.list() for p in w.store.posts_for_clip(c["id"]) if p["status"] == "failed"]


@pytest.mark.parametrize("day", [datetime(2026, 3, 7), datetime(2026, 10, 31)])      # clocks change on the next night
def test_clock_change(world, day, monkeypatch):
    was = audience.current
    monkeypatch.setattr(audience, "current", lambda *a, **k: {**was(*a, **k), "tz": "America/New_York"})        # the hours come from the viewers
    ny = ZoneInfo("America/New_York")
    start = day.replace(hour=6, tzinfo=ny).timestamp()
    w = world(start=start)
    w.run(3, supply(3, 60, start=start))
    check(w, tz=ny)
    assert min(w.per_day(3, start)) >= 19


def test_pacific_midnight_on_the_day_the_clocks_change():
    la = ZoneInfo("America/Los_Angeles")
    for d, hours in ((datetime(2026, 3, 8, 1, 0, tzinfo=la), 22), (datetime(2026, 11, 1, 0, 30, tzinfo=la), 24.5)):
        assert youtube.seconds_until_pacific_midnight(d) == hours * 3600 + 5


# ---------------------------------------------------------------- never twice, never too many
def test_two_processes_stay_within_the_limits_together(world, cfg):
    w = world()
    for i in range(10):
        w.clip(key=f"youtube-s{i}")
    other = posting.AccountWorker(cfg, Store(cfg.db_path), "yt-a")
    for _ in range(300):
        w.worker.tick()
        other.tick()
        w.now += 60
    check(w)
    assert len(w.sent) >= 5


def test_claims_at_the_same_moment(world, cfg):
    w = world()
    for i in range(12):
        w.clip()
    got = []
    ts = [threading.Thread(target=lambda i=i: got.append(Store(cfg.db_path).claim_auto(f"c{i + 1}", "yt-a", "youtube", 20, 1500, w.now)))
          for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(got) == 12 and sum(map(bool, got)) == 1


def test_claim_auto_checks_everything_again(world):
    w = world()
    s = w.store
    claim = lambda i, cap=20, gap=1500, **k: s.claim_auto(i, "yt-a", "youtube", cap, gap, w.now, **k)
    a, b, c = w.clip(), w.clip(), w.clip()
    s.set_status(a, "rejected")
    assert not claim(a)                                  # rejected between choosing and claiming
    s.queue_post(b, "yt-a", "youtube")
    assert not claim(b)                                  # the user queued it
    s.claim_post(c, "yt-other", "youtube")
    assert not claim(c) and claim(c, once=False)         # on another channel already
    w.now += 1600
    s.mark_post_failed(c, "yt-a", "no")
    w.now += 1600
    assert not claim(c)                                  # tried before: only by hand
    d = w.clip()
    assert not claim(d, cap=0) and claim(d)


def test_an_upload_cut_off_by_a_restart_counts_and_is_not_repeated(world):
    w = world()
    a, b = w.clip(score=7.0), w.clip()
    w.store.claim_auto(a, "yt-a", "youtube", 20, 1500, w.now)
    w.restart()
    for _ in range(20):
        w.now += 60
        w.worker.tick()
    assert w.store.posts_since("yt-a", w.now - DAY) == 1 and not w.sent       # it may be on the channel: keep the gap too
    w.run(0.2)
    assert [i for _, i in w.sent] == [b]
    assert "check your channel first" in w.store.get_post(a, "yt-a")["error"]


def test_manual_mode_never_posts(world):
    w = world(mode="manual")
    w.run(1, supply(1, 40))
    assert not w.sent and "Manual" in w.pace()["why"] and w.pace()["user"]
    assert w.store._run("SELECT COUNT(*) n FROM posts", (), "one")["n"] == 0


def test_switching_to_manual_stops_at_once(world, cfg):
    w = world()
    w.run(1, supply(1, 40), at={START + 6 * HOUR: lambda: accounts.update(cfg, "yt-a", {"mode": "manual"})})
    assert w.sent and max(t for t, _ in w.sent) < START + 6 * HOUR + 300


@pytest.mark.parametrize("kw, why", [
    ({"score": 4.9}, "scored under 5"), ({"score": None}, "scored under 5"), ({"score": float("nan")}, "scored under 5"),
    ({"sensitive": True}, "sensitive"), ({"source": "heuristic"}, "no AI title"), ({"origin": "tiktok"}, "imported")])
def test_never_posted_by_itself(world, cfg, kw, why):
    w = world()
    accounts.update(cfg, "yt-a", {"criteria": {"min_score": 0}})
    i = w.clip(**{"score": 9.0, **kw})
    assert why in posting.eligible(cfg, w.acct(), w.store.get(i), w.store, w.now)[1]
    w.run(0.2)
    assert not w.sent and why in w.pace()["why"]


def test_imports_stay_out_even_when_an_account_asks_for_them(world, cfg):
    w = world()
    w.clip(origin="tiktok")
    acct = w.acct()
    acct["criteria"]["origins"] = ["live", "vod", "tiktok"]
    assert not posting.rank(cfg, acct, w.store, w.now)
    with pytest.raises(accounts.AccountError):
        accounts.update(cfg, "yt-a", {"criteria": {"origins": ["tiktok"]}})


# ---------------------------------------------------------------- order and variety
def test_best_first_then_another_streamer(world):
    w = world()
    old7 = w.clip("youtube-a", 7.0, at=w.now - 40 * HOUR)
    a6, a5, b5 = w.clip("vod-youtube-a", 6.0), w.clip("youtube-a", 5.0), w.clip("youtube-b", 5.0)
    w.run(0.3)
    assert [i for _, i in w.sent] == [old7, b5, a6, a5]


def test_live_and_past_streams_of_one_person_share_the_limit(world):
    w = world(per_streamer_daily=4)
    for i in range(6):
        w.clip("youtube-a" if i % 2 else "vod-youtube-a")
    w.run(0.8)
    assert len(w.sent) == 4 and "this streamer already has 4 posts" in w.pace()["why"]


# ---------------------------------------------------------------- the sentence on the page
def test_why(world, cfg):
    w = world()
    cfg.youtube.fill_from_past = False
    assert w.pace()["why"].startswith("No clips are waiting.")
    w.clip()
    p = w.pace()
    assert p["why"] == "Next post at about {time}." and p["at"] == w.now and (p["waiting"], p["ready"], p["posted"], p["cap"]) == (1, 1, 0, 20)
    assert "not running" in w.pace(running=False)["why"]
    for i in range(3):
        w.clip(score=4.0)
    w.run(0.05)
    assert w.pace()["why"].startswith("None of the 3 waiting clips can go out by itself. Reason: scored under 5.")
    w.now = START + 20.5 * HOUR
    w.clip()
    assert "quiet hours" in w.pace()["why"]
    accounts.set_runtime(cfg, "yt-a", error="x")
    assert "Nothing can go out" in w.pace()["why"] and w.pace()["user"]


def test_the_page_and_the_worker_agree_on_the_time(world):
    w = world()
    for i in range(4):
        w.clip(key=f"youtube-s{i}")
    w.worker.tick()
    at = w.pace()["at"]
    w.restart()
    assert w.pace()["at"] == at
    w.run(0.2, step=15)
    assert 0 <= w.sent[1][0] - 60 - at <= 15


def test_cap_reached(world):
    w = world(posts_per_day=2)
    for i in range(4):
        w.clip(key=f"youtube-s{i}")
    w.run(0.4)
    p = w.pace()
    assert p["why"].startswith("2 posts in 24 hours") and p["at"] == round(w.sent[0][0] + DAY)


# ---------------------------------------------------------------- settings of an existing account
def test_nothing_changes_an_existing_account(cfg, api):
    accounts.add_youtube(cfg, name="Old", account_id="yt-old", credentials_json="{}", overrides={
        "limits": {"posts_per_day": 20, "min_gap_min": 25, "max_gap_min": 150, "ramp": [10, 15, 20], "quiet_hours": "03:00-07:00",
                   "quiet_tz": "America/New_York", "per_streamer_daily": 5}, "criteria": {"min_score": 6, "max_age_hours": 24}})
    before = accounts.path(cfg).read_bytes()
    e = posting.PostingEngine(cfg, Store(cfg.db_path), threading.Event())
    e.sync()
    e.workers["yt-old"].tick()
    e.stop_all()
    row = json.loads(api.get("/api/accounts")[1])["accounts"][0]
    api.get("/api/clips?status=pending")
    assert accounts.path(cfg).read_bytes() == before
    assert row["twenty"] == {"limits": {"max_gap_min": 85.0, "per_streamer_daily": 8, "ramp": []}, "criteria": {"min_score": 5.0, "max_age_hours": 48.0}}
    code, body = api.post("/api/accounts/yt-old", row["twenty"])           # the button on the page
    assert code == 200 and json.loads(body)["account"]["twenty"] == {} and accounts.get(cfg, "yt-old")["mode"] == "manual"


def test_the_live_account_posts_after_the_switch(world):
    """The settings of the real account on 31 December: as they are, nothing goes out, and the page says why. After "Post 20 a day" it posts."""
    w = world()
    a, warn = accounts.update(w.cfg, "yt-a", {"limits": {"posts_per_day": 25, "min_gap_min": 25.0, "max_gap_min": 150.0, "quiet_hours": "03:00-07:00", "quiet_tz": "America/Denver", "per_streamer_daily": 5,
                                              "ramp": [20, 100, 100]}, "criteria": {"min_score": 6.0, "bangers_only": True, "max_age_hours": 24.0}})
    for h in range(40):
        w.clip(f"youtube-s{h % 5}", 5.0 + h % 3)
    w.run(1)
    p = w.pace()
    assert not w.sent and p["user"] and "own rule keeps them back" in p["why"] and "Post 20 a day" in p["why"]
    accounts.update(w.cfg, "yt-a", accounts.twenty_a_day(w.acct()))
    c = w.acct()["criteria"]
    assert (c["bangers_only"], c["min_score"], w.acct()["limits"]["quiet_tz"], w.acct()["mode"]) == (False, 5.0, "Asia/Kolkata", "auto")
    assert not w.pace()["user"]
    n = w.now
    w.run(1, supply=[(n + i * 1800, {"key": f"youtube-t{i % 6}", "score": 5.0}) for i in range(48)])
    assert len(w.sent) == 20
    check(w)


def test_defaults_in_the_files_match_the_code(cfg):
    a = accounts.add_youtube(cfg, name="New", account_id="yt-new")
    assert accounts.twenty_a_day(a) == {} and a["mode"] == "manual" and not accounts.warnings_for(a)


# ---------------------------------------------------------------- the login warning
class Creds:
    valid, expired, refresh_token = False, True, "r"

    def __init__(self, error):
        self.error = error

    def refresh(self, req):
        raise self.error


@pytest.mark.parametrize("error, reconnect", [
    ("('invalid_grant: Token has been expired or revoked.', {'error': 'invalid_grant'})", True), ("('invalid_client: gone', {})", True),
    ("('internal_failure: Backend Error', {})", False), ("<html>502 Bad Gateway</html>", False), (None, False)])
def test_only_a_refused_sign_in_asks_for_a_new_one(world, cfg, monkeypatch, error, reconnect):
    from google.auth.exceptions import RefreshError, TransportError
    from google.oauth2 import credentials
    w = world()
    e = TransportError("no route to host") if error is None else RefreshError(error)
    monkeypatch.setattr(credentials.Credentials, "from_authorized_user_info", classmethod(lambda c, *a: Creds(e)))
    monkeypatch.setattr(youtube, "upload_to", lambda cfg, acct, clip: youtube.credentials_for(cfg, acct))
    i = w.clip()
    w.worker.tick()
    assert w.store.get_post(i, "yt-a") is None and w.store.get(i)["status"] == "pending"       # it can still go out later
    assert w.notices == (["login"] if reconnect else [])
    assert accounts.state(cfg, w.acct()) == ("error" if reconnect else "connected")


def test_an_old_sign_in_is_no_reason_to_warn(world, cfg, api):
    cfg.youtube.login_expiry_days = 7            # still in the config.toml of the live app
    accounts._mutate(cfg, lambda d: d["accounts"].append({**accounts.add_youtube(cfg, name="X", account_id="yt-x", credentials_json="{}"),
                                                          "id": "yt-y", "auth_at": 1.0}))
    assert accounts.state(cfg, accounts.get(cfg, "yt-y")) == "connected"
    assert "days_left" not in api.get("/api/accounts")[1] and "days_left" not in api.get("/api/settings")[1]


INTERRUPTED = "interrupted: check your channel first, this video may already be there"


# ---------------------------------------------------------------- review round: lost answers, clips the user touched, retries
@pytest.fixture
def google(cfg, monkeypatch, tmp_path):
    """youtube.upload_to with a fake Google client. g.steps: what each next_chunk does (an exception, None = more, a dict = the answer).
    The first step opens the upload, as in the real client. The last one goes on for ever."""
    import googleapiclient.discovery
    import googleapiclient.http
    g = SimpleNamespace(steps=[], resumable_uri=None)

    def step():
        return g.steps.pop(0) if len(g.steps) > 1 else g.steps[0]

    def next_chunk():
        s = step()
        if s == "opened":
            g.resumable_uri, s = "https://upload", step()
        if isinstance(s, BaseException):
            raise s
        return None, s
    service = SimpleNamespace(videos=lambda: SimpleNamespace(insert=lambda **k: _Req(g, next_chunk)))
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: service)
    monkeypatch.setattr(googleapiclient.http, "MediaFileUpload", lambda *a, **k: None)
    monkeypatch.setattr(youtube, "credentials_for", lambda *a: None)
    monkeypatch.setattr(youtube, "build_body", lambda *a: {})
    monkeypatch.setattr(youtube, "UPLOAD_PAUSE_S", 0)
    g.send = lambda: youtube.upload_to(cfg, {"id": "yt-a"}, {"id": "c", "path": "c.mp4"})
    return g


class _Req:
    def __init__(self, g, next_chunk):
        self.g, self.next_chunk = g, next_chunk

    @property
    def resumable_uri(self):
        return self.g.resumable_uri


def http_error(status, reason="x"):
    return HttpError(Response({"status": status}), json.dumps({"error": {"message": "no", "errors": [{"reason": reason}]}}).encode())


@pytest.mark.parametrize("steps, kind", [
    ([TimeoutError("timed out")], youtube.NotReached),                    # the upload was never opened: nothing was sent
    (["opened", TimeoutError("The read operation timed out")], "unclear"),
    (["opened", None, ConnectionResetError("reset")], "unclear"),
    (["opened", http_error(503)], "unclear"),
    (["opened", {}], "unclear"),
    (["opened", ServerNotFoundError("no DNS")], "unclear"),                # httplib2 connects again after a lost answer
    ([http_error(503)], youtube.NotReached),
    ([RefreshError("invalid_grant: Token has been expired or revoked.")], youtube.SetupNeeded),
    (["opened", RefreshError("invalid_grant")], youtube.SetupNeeded),
    ([http_error(401)], youtube.SetupNeeded),
    ([http_error(403, "youtubeSignupRequired")], youtube.ChannelRefused),
    ([http_error(403, "uploadLimitExceeded")], youtube.ChannelFull),
    ([http_error(429)], youtube.RateLimited),
    (["opened", http_error(400, "invalidVideoMetadata")], youtube.BadVideo),
    (["opened", {"id": "v1"}], None)], ids=str)
def test_what_an_upload_without_an_answer_means(google, steps, kind):
    google.steps = list(steps)
    if kind is None:
        assert google.send()[0] == "v1"
        return
    with pytest.raises(Exception) as e:
        google.send()
    if kind == "unclear":
        assert str(e.value) == INTERRUPTED
    else:
        assert type(e.value) is kind and "HttpError" not in str(e.value) and "invalid_grant" not in str(e.value)


def test_a_short_fault_in_the_middle_of_an_upload_does_not_cost_the_post(google):
    """One 503 and the clip was "check your channel first", with a place of the day gone. The same upload goes on, so there is no second video."""
    google.steps = ["opened", http_error(503), None, ConnectionResetError("reset"), {"id": "v1"}]
    assert google.send()[0] == "v1"


def test_posting_is_back_soon_after_youtube_is(world):
    """After 3 hours without YouTube the first post came 96 minutes late."""
    w = world()
    for i in range(3):
        w.clip(f"youtube-{i}", 7.0)
    back = w.now + 3 * 3600
    w.answer = lambda clip: youtube.NotReached("no answer") if w.now < back else None
    w.run(0.25, step=15)
    assert w.sent and w.sent[0][0] - back <= 21 * 60


def test_a_lost_answer_counts_for_the_limit_and_the_gap(world):
    w = world()
    a = w.clip(score=7)
    w.clip(score=6, key="youtube-b")
    lost = [youtube.Unclear()]
    w.answer = lambda clip: lost.pop() if lost else None
    w.run(0.2, step=15)
    p = w.store.get_post(a, "yt-a")
    assert (p["status"], p["error"]) == ("failed", INTERRUPTED)
    assert w.store.posts_since("yt-a", w.now - DAY) == 2
    (t, second), = w.sent
    assert second == "c2" and t - p["created_wall"] >= 25 * 60


@pytest.mark.parametrize("how", ["reject", "old reject", "edit", "restore", "delete"])
def test_a_clip_the_user_touched_is_never_made_again(world, how):
    w = world()
    a = w.clip()
    s = w.store
    if how == "reject":
        assert s.reject(a)
    if how == "old reject":                                # rejected before this version
        s.set_status(a, "rejected")
    if how == "edit":
        assert s.edit_text(a, "my title", "")
    if how == "restore":
        s.set_status(a, "rejected", "score 4 < min_score 5: dull")
        assert s.restore(a)
    if how == "delete":
        s.set_status(a, "rejected", "score 4 < min_score 5: dull")
        assert s.set_video(a, "clip.mp4", "", video_bytes=5)
    before = s.get(a)
    assert s.kept(a)
    with pytest.raises(ClipKept):
        w.clip(id=a)
    assert s.get(a) == before


def test_a_clip_nobody_touched_can_be_made_again(world):
    w = world()
    a = w.clip()
    assert w.store.edit_text(a, a, "")                     # saved without a change
    assert not w.store.kept(a)
    w.store.set_status(a, "rejected", "score 4 < min_score 5: dull")
    assert not w.store.kept(a)


def test_reject_and_edit_are_refused_while_the_clip_is_posted(world):
    w = world()
    a = w.clip()
    got = []
    w.answer = lambda clip: got.extend([w.store.reject(a), w.store.edit_text(a, "late", ""), w.store.edit_text(a, a, "")])
    w.worker.tick()
    assert got == [False, False, True]                     # the last one changes nothing, so it is fine
    assert w.store.get(a)["status"] == "uploaded" and w.store.get(a)["title"] == a


def test_an_edit_just_before_the_claim_is_what_goes_out(world, monkeypatch):
    w = world()
    a = w.clip()
    titles, claim = [], w.store.claim_auto
    monkeypatch.setattr(w.store, "claim_auto", lambda *x, **k: w.store.edit_text(a, "better", "") and claim(*x, **k))
    w.answer = lambda clip: titles.append(clip["title"])
    w.worker.tick()
    assert titles == ["better"]


def test_a_rejected_clip_leaves_the_queue_of_manual_posts(world):
    w = world(mode="manual")
    a = w.clip()
    w.store.queue_post(a, "yt-a", "youtube")
    assert w.store.reject(a)
    w.worker.tick()
    assert not w.sent


def test_the_page_says_that_the_clip_is_being_posted(api, cfg):
    s = api.srv.store
    s.add_clip("c1", "k", "clip.mp4", "", "t", "d", {})
    s.claim_post("c1", "yt-a", "youtube")
    for what, body in (("reject", {}), ("save", {"title": "new", "description": "d"}), ("post-to", {"accounts": ["yt-b"], "title": "new"})):
        code, text = api.post(f"/api/clips/c1/{what}", body)
        assert code == 409 and "being posted right now" in text, what
    assert s.get("c1")["title"] == "t" and s.get("c1")["status"] == "pending"
    s.mark_post_failed("c1", "yt-a", "x")
    assert api.post("/api/clips/c1/save", {"title": "new"})[0] == 200 and api.post("/api/clips/c1/reject")[0] == 200


def test_a_manual_retry_counts_from_now(world):
    w = world()
    a, b = w.clip(), w.clip(key="youtube-b")
    w.store.claim_post(a, "yt-a", "youtube", True)
    w.store.mark_post_failed(a, "yt-a", "err")
    w.now += 30 * HOUR
    assert w.store.claim_post(a, "yt-a", "youtube", True)
    assert not w.store.claim_auto(b, "yt-a", "youtube", 20, 1500, w.now)


def test_who_tries_again_after_google_did_not_answer(world):
    w = world()
    a = w.clip()
    w.answer = lambda clip: youtube.NotReached("Google did not answer.")
    r = posting.post_now(w.cfg, w.store, a, ["yt-a"])
    r["wait"](5)
    p = w.store.get_post(a, "yt-a")
    assert p["status"] == "failed" and "by itself" not in p["error"] and "post it again" in p["error"]
    b = w.clip()
    w.store.queue_post(b, "yt-a", "youtube")
    w.worker.tick()
    p = w.store.get_post(b, "yt-a")
    assert p["status"] == "queued" and p["error"].endswith("Clipper tries again by itself.")


def test_auth_command_ends_well(cfg, monkeypatch, capsys):
    from clipper import __main__ as cli
    monkeypatch.setattr(cli, "_cfg", lambda a: cfg)
    monkeypatch.setattr(youtube, "channel_info", lambda *a: {"name": "main", "title": "Main"})
    monkeypatch.setattr(youtube, "get_credentials", lambda *a, **k: None)
    assert cli.cmd_auth(SimpleNamespace(channel="main")) == 0 and "Connected" in capsys.readouterr().out


@pytest.mark.parametrize("key", ["youtube-aa", "vod-youtube-aa"])
def test_the_streamer_list_also_knows_past_streams(world, key):
    w = world()
    accounts.update(w.cfg, "yt-a", {"criteria": {"streamers": ["aa"]}})
    i = w.clip(key)
    assert posting.eligible(w.cfg, w.acct(), w.store.get(i), w.store, w.now)[0]


# ---------------------------------------------------------------- tester's round
def test_reject_after_a_quota_stop_takes_the_waiting_post_back(world):
    w = world(mode="manual")
    a = w.clip()
    w.answer = lambda clip: youtube.QuotaExceeded("quota")
    posting.post_now(w.cfg, w.store, a, ["yt-a"])["wait"](5)
    assert w.store.get_post(a, "yt-a")["status"] == "queued" and w.store.reject(a)
    w.answer = lambda clip: None
    w.run(0.2)
    assert not w.sent


@pytest.mark.parametrize("change", [{"enabled": False}, {"mode": "manual"}, "removed"])
def test_a_change_while_the_watermark_renders_stops_the_post(world, monkeypatch, change):
    w = world()
    a = w.clip()

    def slow(c, clip, acct):
        assert not w.store.edit_text(a, "late", "") and not w.store.reject(a)
        accounts.remove(w.cfg, "yt-a") if change == "removed" else accounts.update(w.cfg, "yt-a", change)
        return clip["path"]
    monkeypatch.setattr(watermark, "path_for", slow)
    w.worker.tick()
    assert not w.sent and w.store.get_post(a, "yt-a") is None and not w.notices


@pytest.mark.parametrize("change, sent", [({"enabled": False}, ["c1"]), ({"mode": "manual"}, ["c1", "c2"])])
def test_the_settings_are_read_before_every_single_post(world, change, sent):
    """Queued posts were asked for by hand: Manual does not stop them, but the automatic one after them."""
    w = world()
    for i in range(3):
        w.clip(f"youtube-{i}")
    for i in ("c1", "c2"):
        w.store.queue_post(i, "yt-a", "youtube")
    w.answer = lambda clip: accounts.update(w.cfg, "yt-a", change) and None
    w.worker.tick()
    assert [i for _, i in w.sent] == sent


def test_manual_chosen_while_a_queued_post_waits_for_google(world):
    w = world()
    a = w.clip()
    w.clip("youtube-b")
    w.store.queue_post(a, "yt-a", "youtube")
    w.answer = lambda clip: accounts.update(w.cfg, "yt-a", {"mode": "manual"}) and clip["id"] == a and youtube.NotReached("no answer")
    w.worker.tick()
    assert not w.sent


def test_an_interrupted_video_is_not_posted_again_after_the_account_was_added_anew(world):
    w = world()
    a = w.clip()
    w.store.claim_auto(a, "yt-a", "youtube", 20, 0, w.now)
    w.restart()
    held = "Check your channel first, this video may already be there"
    assert posting.eligible(w.cfg, w.acct(), w.store.get(a), w.store, w.now) == (False, held)
    accounts.remove(w.cfg, "yt-a")
    for crit in ({}, {"skip_if_on_platform": False}):
        accounts.add_youtube(w.cfg, name="A2", account_id="yt-b", credentials_json="{}", mode="auto", overrides={"criteria": crit})
        assert posting.eligible(w.cfg, accounts.get(w.cfg, "yt-b"), w.store.get(a), w.store, w.now) == (False, held)
        accounts.remove(w.cfg, "yt-b")


@pytest.mark.parametrize("e, used, word", [(youtube.SetupNeeded("Google rejected the saved sign-in. Reconnect it."), 0, "Reconnect it"),
                                           (youtube.ChannelRefused("YouTube takes no videos for this channel."), 0, "takes no videos"),
                                           (youtube.RateLimited("slow down"), 0, "too many"), (youtube.BadVideo("YouTube did not accept this video."), 2, "refused")])
def test_refusals_do_not_use_up_the_clips(world, e, used, word):
    w = world()
    for i in range(5):
        w.clip(f"youtube-{i}")
    w.answer = lambda clip: e
    w.run(0.125, step=60)
    assert sum(p["status"] == "failed" for c in w.store.list() for p in w.store.posts_for_clip(c["id"])) == used
    p = w.pace()
    assert word in p["why"] and p["alert"] == (type(e) in (youtube.SetupNeeded, youtube.ChannelRefused))
    accounts.set_runtime(w.cfg, "yt-a", error=None)
    w.answer = lambda clip: None
    w.run(0.4)
    assert w.sent                                          # goes on by itself


def test_never_twice_in_a_row_while_another_streamer_can_go(world):
    w = world()
    for i in range(6):
        w.clip("vod-youtube-a", score=8)
    for i in range(3):
        w.clip("youtube-b", score=5)
    w.run(0.45)
    keys = ["a" if w.store.get(i)["stream_key"].endswith("a") else "b" for _, i in w.sent]
    assert keys[:7] == ["a", "b", "a", "b", "a", "b", "a"]


# ------------------------------------------------------------------------------ retest: ways back
def test_a_post_that_nobody_is_working_on_is_freed_and_still_counts(world):
    w = world()
    a, b = w.clip(), w.clip("youtube-b")
    w.store.claim_post(a, "yt-a", "youtube", True)           # the page process was killed right after this
    w.now += 30
    posting.free_stuck(w.cfg, w.store)
    assert w.store.get_post(a, "yt-a")["status"] == "posting", "too early to tell"
    w.now += 31
    with posting._uploading(w.cfg, a, "yt-a"):               # as in another thread or process: still running, however long it takes
        w.now += DAY / 4
        assert posting.free_stuck(w.cfg, w.store) == 0
        assert w.store.get_post(a, "yt-a")["status"] == "posting"
    assert posting.free_stuck(w.cfg, w.store) == 1
    assert posting.eligible(w.cfg, w.acct(), w.store.get(a), w.store, w.now)[1] == posting.CHECK_FIRST
    assert w.store.posts_since("yt-a", w.now - DAY) == 1 and w.store.reject(a)
    w.run(0.2)
    assert [i for _, i in w.sent] == [b]


def test_a_post_that_could_not_be_written_down_is_never_repeated(world, monkeypatch):
    w = world()
    a = w.clip()
    real = w.store.mark_post_done
    monkeypatch.setattr(w.store, "mark_post_done", lambda *x, **k: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    w.worker.tick()
    monkeypatch.setattr(w.store, "mark_post_done", real)
    w.run(1)
    assert len(w.sent) == 1 and w.store.get_post(a, "yt-a")["error"] == INTERRUPTED and w.store.reject(a)


NO = "YouTube takes no videos for A now. It says: Forbidden. Look at the channel in YouTube Studio."


def test_one_refused_clip_does_not_stop_the_channel(world):
    w = world()
    bad = w.clip("youtube-x", score=9)
    good = [w.clip(f"youtube-{i}") for i in range(5)]
    tries = []
    w.answer = lambda clip: clip["id"] == bad and (tries.append(1) or youtube.ChannelRefused(NO)) or None
    w.run(0.4)
    assert sorted(i for _, i in w.sent) == good and len(tries) == 1
    p = w.store.get_post(bad, "yt-a")
    assert p["status"] == "failed" and "It says: Forbidden." in p["error"] and "takes no videos" not in p["error"]
    assert accounts.state(w.cfg, w.acct(), w.now) == "connected"


@pytest.mark.parametrize("clips", [1, 5])
def test_two_refused_clips_mean_the_channel(world, clips):
    w = world()
    for i in range(clips):
        w.clip(f"youtube-{i}")
    w.answer = lambda clip: youtube.ChannelRefused(NO)
    w.run(1 / 48, step=15)
    assert accounts.state(w.cfg, w.acct(), w.now) == "error" and NO in w.pace()["why"]
    assert not any(w.store.posts_for_clip(c["id"]) for c in w.store.list()), "no clip is blamed"


def test_a_refused_channel_is_tried_again_but_the_warning_stays(world):
    w = world()
    a = w.clip()
    w.answer = lambda clip: youtube.ChannelRefused(NO)
    w.run(1 / 48, step=15)
    w.store.reject(a)
    for _ in range(20):
        w.run(0.05)
        assert accounts.state(w.cfg, w.acct(), w.now) == "error" and w.pace()["alert"], "no proof yet"
    assert "refused the last try" in w.pace()["why"] and posting.can_try(w.cfg, w.acct(), w.now)
    w.answer = lambda clip: None
    w.clip()
    w.run(0.1)
    assert w.sent and accounts.state(w.cfg, w.acct(), w.now) == "connected"


def test_a_refused_channel_sends_one_notice_a_day(world, monkeypatch):
    w = world()
    for i in range(6):
        w.clip(f"youtube-s{i}")
    told = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: told.append(title) if ev == "login" else None)
    w.answer = lambda clip: youtube.ChannelRefused(NO)
    for _ in range(20):
        w.run(1 / 12)
        w.restart()
    assert len(told) == 2 and all("needs attention" in t for t in told), "40 hours: the start and one reminder"
    assert w.pace()["alert"]
    w.answer = lambda clip: None
    w.run(0.5)
    assert len(w.sent) > 1 and len(told) == 3 and "works again" in told[2]


def test_a_lost_sign_in_keeps_the_error_until_it_works_again(world, monkeypatch):
    w = world()
    a = w.clip()
    w.answer = lambda clip: youtube.SetupNeeded("Reconnect it.")
    w.run(1 / 48, step=15)
    w.store.reject(a)
    w.run(0.1)
    assert accounts.state(w.cfg, w.acct(), w.now) == "error"
    monkeypatch.setattr(youtube, "credentials_for", lambda c, acct: object())
    w.run(0.1)
    assert accounts.state(w.cfg, w.acct(), w.now) == "connected"


def test_a_refused_clip_is_remembered_after_a_restart(world):
    w = world()
    bad, good = w.clip("youtube-x", score=9), w.clip("youtube-y")
    tries = []
    w.answer = lambda clip: tries.append(clip["id"]) or (youtube.ChannelRefused(NO) if clip["id"] == bad else None)
    for _ in range(4):
        w.worker.tick()
        w.restart()
        w.now += 30
    assert tries == [bad, good] and w.store.get_post(bad, "yt-a")["status"] == "failed"


@pytest.mark.parametrize("user_first", [True, False])
def test_a_try_that_lost_its_claim_sends_nothing(world, monkeypatch, user_first):
    """The computer sleeps between the claim and the lock, the clip is freed, and the user posts it again."""
    w = world()
    a = w.clip()
    real, runs = posting._uploading, []

    def late(*args):
        if not runs:
            w.now += 61
            assert posting.free_stuck(w.cfg, w.store) == 1
            runs.append(None)
            runs.append(posting.post_now(w.cfg, w.store, a, ["yt-a"]))
            if user_first:
                runs[1]["wait"](10)
        return real(*args)
    monkeypatch.setattr(posting, "_uploading", late)
    w.worker.tick()
    runs[1]["wait"](10)
    assert [i for _, i in w.sent] == [a] and w.store.get_post(a, "yt-a")["status"] == "posted"


def test_without_a_lock_file_nothing_is_sent_and_nothing_breaks(world, monkeypatch):
    w = world()
    a = w.clip()

    def full(*args, **k):
        raise PermissionError("no space")
    real = posting.pu.file_lock
    monkeypatch.setattr(posting.pu, "file_lock", lambda f, *x, **k: full() if f.parent.name == "posting" else real(f, *x, **k))
    w.worker.tick()
    assert not w.sent and w.store.get_post(a, "yt-a") is None
    w.store.claim_post(a, "yt-a", "youtube", True)
    w.now += HOUR
    assert posting.free_stuck(w.cfg, w.store) == 0
    w.store.release_post(a, "yt-a")
    posting.post_now(w.cfg, w.store, a, ["yt-a"])["wait"](10)
    assert not w.sent and "server disk" in w.store.get_post(a, "yt-a")["error"]


def test_a_stuck_post_from_the_future_is_freed(world):
    w = world()
    a = w.clip()
    w.store.claim_auto(a, "yt-a", "youtube", 20, 0, w.now)
    w.now -= DAY
    assert posting.free_stuck(w.cfg, w.store) == 1 and w.store.get_post(a, "yt-a")["error"] == INTERRUPTED


def test_the_test_button_clears_the_error(api, monkeypatch):
    from clipper import connect
    cfg = api.srv.cfg
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}")
    posting.set_error(cfg, "yt-a", NO, True)
    light = lambda: json.loads(api.get("/api/clips?status=pending")[1])["accounts"][0]      # noqa: E731
    assert (light()["state"], light()["error"]) == ("error", NO)
    monkeypatch.setattr(connect, "test_account", lambda c, a: {"ok": False})
    api.post("/api/accounts/yt-a/test")
    assert light()["state"] == "error"
    monkeypatch.setattr(connect, "test_account", lambda c, a: {"ok": True})
    api.post("/api/accounts/yt-a/test")
    assert (light()["state"], light()["error"]) == ("connected", "")


# ---------------------------------------------------------------- when each waiting clip goes out
@pytest.mark.parametrize("hour", [6.5, 21])           # 21: the quiet hours come in the middle
def test_the_plan_is_what_the_worker_then_does(world, monkeypatch, hour):
    monkeypatch.setattr(posting, "UPLOAD_S", 60)      # what World.upload takes
    w = world(start=START + (hour - 6.5) * 3600, per_streamer_daily=4)
    for i in range(12):
        w.clip(key=f"youtube-s{i % 2}", score=5.0 + i % 3)
    w.clip(key="youtube-s3", score=3.0, id="weak")
    plan, end = posting.plan(w.cfg, w.acct(), w.store, w.now, w.now + DAY), w.now + DAY
    assert len(w.store.list("pending")) == 13 and not w.store.posts_since("yt-a", 0), "only tried out on a copy"
    due = sorted((p["at"], i) for i, p in plan.items() if "at" in p)
    for at, i in due:
        n, w.now = len(w.sent), max(at - 2, w.now)
        if w.now < at:
            w.worker.tick()
        assert len(w.sent) == n, "earlier than the card says"
        w.now = at
        w.worker.tick()
        assert [x for _, x in w.sent[n:]] == [i]
    w.run((end - w.now) / DAY)
    assert len(w.sent) == len(due) == 8 and len(plan) == 13
    assert plan["weak"]["why"] == "scored under 5"
    assert [p["why"] for i, p in plan.items() if "why" in p and i != "weak"] == ["4 other clips of this streamer go first, and that is the most for one day"] * 4


def test_what_you_ordered_goes_first_in_the_plan_too(world, monkeypatch):
    monkeypatch.setattr(posting, "UPLOAD_S", 60)
    w = world()
    w.clip(id="mine")
    w.clip(id="next", key="youtube-b")
    w.store.queue_post("mine", "yt-a", "youtube")
    at = posting.plan(w.cfg, w.acct(), w.store, w.now, w.now + DAY)["next"]["at"]
    for w.now, sent in ((w.now, ["mine"]), (at - 2, ["mine"]), (at, ["mine", "next"])):
        w.worker.tick()
        assert [i for _t, i in w.sent] == sent


def test_the_plan_knows_the_turn_of_the_others(world, monkeypatch):
    """A runaway hit goes on, and this is the 1 in 5 for somebody else: that clip goes out after the smallest gap, before the usual time."""
    w = world()
    w.clip()
    w.worker.tick()
    monkeypatch.setattr(growth, "follows", lambda *a: {"youtube-a": {"run": True}})
    monkeypatch.setattr(growth, "explores", lambda *a: True)
    i = w.clip(key="youtube-b")
    at = w.pace()["at"]
    assert at == round(w.store.last_post("yt-a")["wall"] + 25 * 60) and posting.plan(w.cfg, w.acct(), w.store, at, at + DAY)[i]["at"] == at
    for w.now, n in ((at - 2, 1), (at, 2)):
        w.worker.tick()
        assert len(w.sent) == n


def test_a_plan_that_fails_says_so_and_is_made_again_after_a_minute(world, monkeypatch):
    w, real = world(), posting.plan
    i = w.clip()

    def planned():
        for _ in range(100):
            got, newest = posting.planned(w.cfg, w.acct(), w.store, w.now, posting.queue(w.cfg, w.acct(), w.store, w.now), w.pace())
            if newest:
                return got[i]
            time.sleep(0.02)
    monkeypatch.setattr(posting, "plan", lambda *a: 1 / 0)
    assert planned() == {"why": "the times could not be worked out, Clipper tries again"}
    monkeypatch.setattr(posting, "plan", real)
    w.now += 50
    assert "why" in planned()
    w.now += 15
    assert planned() == {"at": w.now}


def test_every_card_says_when_it_goes_out_or_why_not(cfg, api, monkeypatch):
    s = Store(cfg.db_path)
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}", mode="auto")
    monkeypatch.setattr(storage, "clip_video", lambda c, clip: Path("clip.mp4"))
    for i, (key, score) in enumerate([("a", 6.0), ("a", 7.0), ("b", 5.0), ("c", 3.0)]):
        s.add_clip(f"c{i}", key, "clip.mp4", "", f"c{i}", "", {}, stream_key=f"youtube-{key}", score=score, ai_json='{"source": "ai"}')

    def page(status="pending"):
        for _ in range(100):
            d = json.loads(api.get(f"/api/clips?status={status}")[1])
            if not d["planning"]:
                return d
            time.sleep(0.05)
    assert {p["why"] for p in page()["plan"].values()} == {"Clipper is not running"}
    write_json_atomic(cfg.data_dir / "status.json", {"updated": time.time(), "live": []})
    d = page()
    at = [d["plan"][c["id"]].get("at") for c in d["clips"]]
    assert [c["id"] for c in d["clips"]] == ["c1", "c2", "c0", "c3"], "in the order they go out: never twice the same streamer in a row, the weak one last"
    assert at[:3] == sorted(at[:3]) and at[3] is None and [c["rank"] for c in d["clips"]] == [1, 2, 3, 4]
    api.post("/api/posting", {"stop": True})
    assert {p["why"] for p in page()["plan"].values()} == {"you stopped posting"}
    api.post("/api/posting", {"stop": False})
    api.post("/api/accounts/yt-a", {"mode": "manual"})
    assert {p["why"] for p in page()["plan"].values()} == {"this account is on Manual"}
    assert page("uploaded")["plan"] == {}
    api.post("/api/accounts/yt-a", {"enabled": False})
    assert {p["why"] for p in page()["plan"].values()} == {"no account is connected and turned on"}
    accounts.add_meta_connection(cfg, token="EAA" + "x" * 30, token_kind="system_user")
    accounts.add_instagram(cfg, connection_id="meta-1", ig_user_id="1234567", username="me", mode="auto")
    monkeypatch.setattr(accounts, "state", lambda *a: "connected")
    assert "at" in page()["plan"]["c1"], "without YouTube the times of the next account"


def test_an_open_page_can_see_that_it_is_the_old_one(api):
    """31 December: the timer was live, and the page that was open did not show it."""
    now = json.loads(api.get("/api/clips?status=pending")[1])["page"]
    assert now == review.PAGE_ID and f'pageId="{now}"' in api.get("/")[1] and "@@PAGE@@" not in review.PAGE


# ---------------------------------------------------------------- nothing goes out for a day
@pytest.mark.parametrize("rule", ["paused streamer", "own rule", "fault only"])
def test_a_silent_day_is_told_once_with_its_reason(world, monkeypatch, rule):
    from clipper import levels
    w = world()
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, text="", *a, **k: "no post for a day" in title and said.append((w.now, title + " " + text)))
    w.clip()
    w.run(0.1)
    assert len(w.sent) == 1 and not said
    if rule == "paused streamer":
        levels._put(w.cfg, w.store, w.now, 4, "streamers", "t", pause=["youtube-a"], before=100)
    if rule == "own rule":
        accounts.update(w.cfg, "yt-a", {"criteria": {"min_score": 9}})
    said.clear()
    bad = {"check": {"why": "the picture stands still"}} if rule == "fault only" else {}
    w.run(4, [(w.now + h * HOUR, dict(bad)) for h in range(0, 96, 3)], step=900)
    if rule == "fault only":
        assert len(w.sent) == 1 and len(said) == 1 and "stands still" in said[0][1], "a day without a post is always told"
        return
    assert len(w.sent) == 1 and len(said) == 1, said
    t, text = said[0]
    assert DAY <= t - w.sent[0][0] <= DAY + 2 * HOUR and "{time}" not in text
    assert ("paused" if rule == "paused streamer" else "own rule") in text, text


def test_a_normal_week_and_a_restart_after_days_off_are_not_called_silent(world, monkeypatch):
    w = world()
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: "no post for a day" in title and said.append(title))
    w.run(3, [(START + h * HOUR, {}) for h in (5, 25, 45, 65)])
    w.now += 3 * DAY
    w.clip()
    w.restart()
    w.run(0.5)
    assert len(w.sent) == 5 and not said


def test_a_restart_during_an_upload_does_not_bring_the_next_post_early(world):
    w = world()
    a = w.clip(score=7)
    w.clip(score=6, key="youtube-b")
    assert w.store.claim_auto(a, "yt-a", "youtube", 20, 25 * 60, w.now)        # killed here: the row stays "posting"
    began = w.now
    w.now += 60
    w.restart()
    assert w.store.get_post(a, "yt-a")["error"] == INTERRUPTED
    w.run(0.1, step=15)
    (t, second), = w.sent
    assert second == "c2" and t - began >= 25 * 60
