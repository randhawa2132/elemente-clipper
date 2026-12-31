"""Repairs of 31 December in posting, accounts, sign-ins, messages and the page. Each test fails on the code before."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import clipper
from clipper import __main__ as main
from clipper import accounts, audience, crash, doctor, export, growth, instagram, janitor, makers, notify, posting, review, secrets, series, setups, setups_page, storage, watermark, youtube
from clipper import platform_utils as pu
from clipper import config as C
from clipper.store import Store
from test_insights import google, signin      # noqa: F401  (fixture)
from test_pace import DAY, HOUR, START, World, supply
from test_series import parts
from test_setups import build
from test_setups import world as viewers      # noqa: F401  (fixture)
from test_workflow import api, flush, ntfy, ok      # noqa: F401  (fixtures)

SCOPES = youtube.SCOPES_SIGNIN


@pytest.fixture
def w(cfg, monkeypatch):
    return World(cfg, monkeypatch)


# ---------------------------------------------------------------- the clip list
def test_the_backup_of_the_accounts_keeps_the_permissions(cfg):
    accounts.add_youtube(cfg, name="A", account_id="yt-a", scopes=SCOPES, credentials_json=json.dumps(
        {"token": "ya29.secret-secret", "scopes": SCOPES, "token_uri": "https://oauth2.googleapis.com/token", "universe_domain": "googleapis.com"}))
    Store(cfg.db_path)
    secrets.get("youtube:yt-a")
    made = janitor.make_backup(cfg, time.time())
    assert json.loads((made / "accounts.json").read_text())["accounts"][0]["scopes"] == SCOPES
    assert "secret-secret" not in secrets.scrub("x ya29.secret-secret y")


def test_an_upload_that_did_arrive_is_written_down_in_one_step(w):
    c = w.clip()
    w.store.claim_post(c, "yt-a", "youtube")
    w.store.mark_post_failed(c, "yt-a", "interrupted: x")
    w.store._run("CREATE TRIGGER stop BEFORE UPDATE OF video_id ON clips BEGIN SELECT RAISE(ABORT,'killed'); END")
    with pytest.raises(sqlite3.Error):
        w.store.is_there(c, "yt-a", "v", "u")
    assert [u["clip_id"] for u in w.store.unclear()] == [c], "still asked"
    w.store._run("DROP TRIGGER stop")
    assert w.store.is_there(c, "yt-a", "v", "u") and w.store.get(c)["status"] == "uploaded" and not w.store.unclear()
    assert not w.store.is_there(c, "yt-a", "v2", "u2") and w.store.get_post(c, "yt-a")["url"] == "u"


def test_an_upload_without_an_answer_blocks_the_claim_of_another_account(w):
    c = w.clip()
    w.store.claim_post(c, "yt-b", "youtube")
    w.store.mark_post_failed(c, "yt-b", "interrupted: x")
    assert w.store.claim_auto(c, "yt-a", "youtube", 20, 1500, w.now) is None
    assert w.store.claim_auto(c, "yt-a", "youtube", 20, 1500, w.now, once=False), "the user allowed the same clip twice"


def test_a_claim_after_slow_steps_is_not_old(w, monkeypatch):
    c, seen = w.clip(), []
    monkeypatch.setattr(posting, "find_unclear", lambda *a: setattr(w, "now", w.now + 300))
    w.answer = lambda clip: seen.append(w.now - w.store.get_post(c, "yt-a")["created_wall"])
    w.worker.tick()
    assert w.sent and seen[0] <= 60, "free_stuck would take it for one of a process that was killed"


# ---------------------------------------------------------------- Stop and Start
def test_a_post_by_hand_from_before_the_stop_is_not_sent_after_the_start(cfg, w):
    c = w.clip()
    accounts.update(cfg, "yt-a", {"mode": "manual"})
    w.store.queue_post(c, "yt-a", "youtube")

    def answer(clip):
        posting.set_stopped(cfg, w.store, True)
        w.now += 5
        posting.set_stopped(cfg, w.store, False)
        return youtube.RateLimited("break")
    w.answer = answer
    w.now += 1
    w.worker.tick()
    p = w.store.get_post(c, "yt-a")
    assert (p["status"], p["error"]) == ("failed", posting.TAKEN_BACK)
    w.answer = lambda clip: None
    w.now += 2 * HOUR
    w.worker.tick()
    assert not w.sent
    assert w.store.queue_post(c, "yt-a", "youtube")
    w.now += 60
    w.worker.tick()
    assert [i for _, i in w.sent] == [c], "pressed again, it goes out"


def test_a_click_that_waits_for_its_turn_is_taken_back_too(cfg, w):
    c = w.clip()
    with posting.account_lock("yt-a"):
        r = posting.post_now(cfg, w.store, c, ["yt-a"])
        assert r["accepted"]
        w.now += 1
        posting.set_stopped(cfg, w.store, True)
        posting.set_stopped(cfg, w.store, False)
    assert r["wait"](10) and not w.sent and w.store.get_post(c, "yt-a")["error"] == posting.TAKEN_BACK


# ---------------------------------------------------------------- one clip of a big creator a day
def big(w, vid, at=None, **ai):
    return w.clip(key="youtube-BigOne", score=7.5, origin="vod", at=at, maker={"id": "UCbig", "vid": vid, "name": "MrBeast"}, **ai)


def our_numbers_are_read(w):
    w.store._run("INSERT INTO results(video_id,clip_id,account_id,age,views,read_wall) VALUES('x','x','yt-a',1,1,?)", (START + 9 * DAY,))


def test_one_clip_of_a_big_creator_goes_ahead_of_the_usual_ones(cfg, w):
    our_numbers_are_read(w)
    usual = [w.clip(f"youtube-s{i}", 6.0) for i in range(6)]
    one, two = big(w, "v1"), big(w, "v2")
    order = [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)]
    assert order[0] in (one, two) and order[-1] in (one, two) and set(order[1:-1]) == set(usual)
    w.worker.tick()
    assert w.sent[0][1] == order[0]
    order = [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)]
    assert order[-1] in (one, two) and set(order[:-1]) == set(usual), "one a day"
    w.now += DAY + HOUR
    assert posting.rank(cfg, w.acct(), w.store, w.now)[0][0]["id"] in (one, two)


def test_a_big_moment_stays_ahead_of_the_big_creator(cfg, w, monkeypatch):
    one, hot = big(w, "v1"), w.clip("youtube-star", 6.0)
    monkeypatch.setattr(growth, "hot", lambda c, *a: c["id"] == hot)
    assert [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)] == [hot, one]
    makers.stop(cfg, w.acct(), {"id": "UCbig", "vid": "v1", "name": "MrBeast"}, "removed")
    assert [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)] == [hot]


def test_on_a_day_of_45_stream_clips_one_of_a_big_creator_goes_out(w):
    our_numbers_are_read(w)
    clips = supply(4, 45, streamers=8) + [(START + d * DAY + h * HOUR, {"key": "youtube-BigOne", "score": 7.5, "origin": "vod", "maker": {"id": "UCbig", "vid": f"v{d}{h}", "name": "MrBeast"}})
                                          for d in range(4) for h in (1, 9)]
    w.run(4, clips)
    sent = [(t, json.loads(w.store.get(i)["ai_json"]).get("maker")) for t, i in w.sent]
    assert w.per_day(4) == [20, 20, 20, 20]
    per = [sum(bool(m) for t, m in sent if d * DAY <= t - START < (d + 1) * DAY) for d in range(4)]
    assert sum(per) in (3, 4) and max(per) == 1, per
    assert "goes ahead of the usual clips" in review.PAGE


# ---------------------------------------------------------------- messages on the phone
def test_one_refused_message_does_not_hold_the_others(cfg, ntfy, monkeypatch):      # noqa: F811
    notify.phone_set(cfg, True, ntfy.url)
    post = notify._phone_post

    def one(c, title, *a):
        ntfy.code = 400 if title == "bad" else 200
        return post(c, title, *a)
    monkeypatch.setattr(notify, "_phone_post", one)
    monkeypatch.setattr(notify, "phone_flush", lambda c: None)
    for t in ("bad", "good"):
        notify.send(cfg, "run", t, "x", phone=True)
    flush()
    monkeypatch.undo()
    monkeypatch.setattr(notify, "_phone_post", one)
    monkeypatch.setenv("CLIPPER_DATA_DIR", str(cfg.data_dir))
    notify.phone_flush(cfg)
    assert [m["title"] for m in ntfy.got] == ["bad", "good"] and not notify.phone_state(cfg)["wait"]


class Killed(BaseException):
    pass


def test_a_kill_does_not_lose_the_sign_in_message(cfg, w, ntfy, monkeypatch):      # noqa: F811
    monkeypatch.setattr(notify, "send", REAL_SEND)
    notify.phone_set(cfg, True, ntfy.url)
    post = notify._phone_post
    monkeypatch.setattr(notify, "phone_flush", lambda c: None)
    posting._needs_you(cfg, w.acct(), "sign in again")
    flush()
    monkeypatch.setattr(notify, "phone_flush", REAL_FLUSH)
    monkeypatch.setattr(notify, "_phone_post", lambda *a: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        notify.phone_flush(cfg)
    monkeypatch.setattr(notify, "_phone_post", post)
    notify.phone_flush(cfg)
    notify.phone_flush(cfg)
    assert len(ntfy.got) == 1 and "needs attention" in ntfy.got[0]["title"]
    # killed before the message was written down: it is told at the next start
    monkeypatch.setattr(notify, "send", lambda *a, **k: (_ for _ in ()).throw(Killed()))
    with pytest.raises(Killed):
        posting._needs_you(cfg, w.acct(), "x", "refused")
    assert "refused" not in accounts.runtime(cfg, "yt-a")["told"]


REAL_SEND, REAL_FLUSH = notify.send, notify.phone_flush


def test_switched_off_while_sending_nothing_waits(cfg, ntfy, monkeypatch):      # noqa: F811
    notify.phone_set(cfg, True, ntfy.url)
    ntfy.code = 500
    monkeypatch.setattr(notify, "_phone_post", lambda *a: notify.phone_set(cfg, False) and "no answer")
    notify.send(cfg, "run", "x", "x", phone=True)
    flush()
    assert not notify.phone_state(cfg)["wait"]


def test_a_clip_is_only_marked_as_asked_when_the_message_was_taken(cfg, w, ntfy, monkeypatch):      # noqa: F811
    monkeypatch.setattr(notify, "send", REAL_SEND)
    monkeypatch.setattr(posting, "hot_held", lambda *a, **k: [{"id": i, "name": "A", "why": "it may be sensitive"} for i in ("h1", "h2", "h3")])
    notify.phone_set(cfg, True, ntfy.url)
    told = lambda: accounts.runtime(cfg, "yt-a").get("told_hot") or []      # noqa: E731
    posting.tell_hot(cfg, w.acct(), w.store, w.now)
    flush()
    assert told() == ["h1", "h2"] and len(ntfy.got) == notify.PHONE_HOT
    w.now += DAY + 60
    posting.tell_hot(cfg, w.acct(), w.store, w.now)
    flush()
    assert told() == ["h1", "h2", "h3"] and len(ntfy.got) == 3
    notify.phone_set(cfg, False)
    accounts.set_runtime(cfg, "yt-a", told_hot=None)
    w.now += 2 * DAY
    posting.tell_hot(cfg, w.acct(), w.store, w.now)
    assert len(told()) == 3, "nobody listens: not every minute again in the log"
    notify.phone_set(cfg, True, ntfy.url)
    assert not told(), "asked when messages are on"


@pytest.mark.parametrize("url, fine", [("http://10.0.0.224:8090", True), ("http://192.168.1.5", True), ("http://ntfy.local:80", True), ("http://ntfy:8090", True), ("http://[fd00::1]:80", True),
                                       ("https://ntfy.sh", True), ("http://ntfy.sh", False), ("http://8.8.8.8", False), ("http://134744072:8090", False), ("http://167772384:8090", True)])
def test_messages_leave_the_home_network_only_with_https(cfg, url, fine):
    if fine:
        assert notify.phone_set(cfg, True, url)["url"] == url
        return
    with pytest.raises(ValueError, match="https"):
        notify.phone_set(cfg, True, url)
    secrets.set(notify.PHONE_TOPIC, "clipper-topic")
    notify._phone_edit(cfg, lambda d: d.update(on=True, url=url))       # saved by an older version
    assert notify.phone_test(cfg) == notify.NEEDS_TLS
    assert not notify.phone_set(cfg, False)["on"]


def test_a_long_text_does_not_break_the_message_on_a_mac():
    argv, _ = notify.build_notification("darwin", "a" * 79 + '"', "b" * 219 + '"')
    assert argv[2].endswith('a\\""') and 'b\\"" with' in argv[2]


# ---------------------------------------------------------------- Instagram
@pytest.fixture
def ig(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "clip_video", lambda c, clip: tmp_path / "clip.mp4")
    monkeypatch.setattr(watermark, "path_for", lambda c, clip, a: clip["path"])
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    accounts.add_meta_connection(cfg, token="EAA" + "x" * 30, token_kind="system_user")
    a = accounts.add_instagram(cfg, connection_id="meta-1", ig_user_id="1234567", username="me")
    s = Store(cfg.db_path)
    s.add_clip("c1", "x", "clip.mp4", "", "T", "", {}, ai_json="{}")
    box = SimpleNamespace(acct=a, store=s, fail="", how=lambda: (_ for _ in ()).throw(TimeoutError()))

    def urlopen(req, timeout=0):
        u = req.full_url
        if box.fail and box.fail in u:
            box.how()
        body = {"data": [{"quota_usage": 1}]} if "limit" in u else {"status_code": "FINISHED"} if "status_code" in u else {"id": "77", "permalink": "https://ig/p"}
        r = SimpleNamespace(status=200, read=lambda: json.dumps(body).encode())
        return type("R", (), {"__enter__": lambda s: r, "__exit__": lambda *a: None})()
    monkeypatch.setattr(instagram.urllib.request, "urlopen", urlopen)
    return box


def server_error():
    import io
    raise instagram.urllib.error.HTTPError("u", 502, "x", {}, io.BytesIO(b"<html>"))


@pytest.mark.parametrize("how", ["lost", "502"])
def test_instagram_without_an_answer(cfg, ig, how):
    if how == "502":
        ig.how = server_error
    clip = ig.store.get("c1")
    ig.fail = "content_publishing_limit"
    with pytest.raises(youtube.NotReached):
        posting.post_one(cfg, ig.store, ig.acct, clip)
    assert ig.store.get_post("c1", ig.acct["id"]) is None and not ig.store.get("c1")["ig_status"], "it goes out later by itself"
    ig.fail = "media_publish"
    with pytest.raises(posting.PostError):
        posting.post_one(cfg, ig.store, ig.acct, clip)
    assert [u["clip_id"] for u in ig.store.unclear()] == ["c1"], "the page asks: is it there?"
    ig.fail = ""
    assert posting.post_one(cfg, ig.store, ig.acct, clip, manual=True) == ("77", "https://ig/p")


# ---------------------------------------------------------------- accounts and sign-ins
def test_the_second_channel_keeps_its_language_when_the_first_gets_viewers(cfg):
    for i, crit in (("yt-main", {"exclude_langs": ["hi"]}), ("yt-hi", {"langs": ["hi"]})):
        accounts.add_youtube(cfg, name=i, account_id=i, credentials_json="{}")
        def rule(data, i=i, crit=crit):
            next(a for a in data["accounts"] if a["id"] == i)["criteria"].update(crit)
        data = json.loads(accounts.path(cfg).read_text())
        rule(data)
        accounts.save(cfg, data)
    assert accounts.get(cfg, "yt-hi")["criteria"]["langs"] == ["hi"]
    accounts.use_for_viewers(cfg, "yt-main")
    assert accounts.get(cfg, "yt-hi")["criteria"]["langs"] == ["hi"] and not accounts.get(cfg, "yt-main")["criteria"]["exclude_langs"]
    accounts.use_for_viewers(cfg, "yt-hi")
    assert not accounts.get(cfg, "yt-hi")["criteria"]["langs"]


def test_a_sign_in_that_cannot_be_deleted_stays_in_the_list(cfg, api, monkeypatch):      # noqa: F811
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}")
    accounts.add_meta_connection(cfg, token="EAA" + "x" * 30)
    monkeypatch.setattr(secrets, "delete", lambda n: (_ for _ in ()).throw(PermissionError()))
    code, body = api.post("/api/accounts/yt-a/remove")
    assert code == 500 and "Try again" in body and accounts.get(cfg, "yt-a")
    with pytest.raises(accounts.AccountError):
        accounts.remove_connection(cfg, "meta-1")
    assert accounts.connection(cfg, "meta-1")
    monkeypatch.undo()
    monkeypatch.setenv("CLIPPER_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("CLIPPER_SECRETS", "file")
    assert accounts.remove(cfg, "yt-a") and not secrets.has("youtube:yt-a") and not accounts.remove(cfg, "yt-a")


def test_a_damaged_list_of_accounts_is_not_saved_over(cfg):
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}")
    accounts.path(cfg).write_text('{"accounts": [')
    with pytest.raises(accounts.AccountError, match="data/backups"):
        accounts.add_youtube(cfg, name="B", account_id="yt-b", credentials_json="{}")
    assert accounts.path(cfg).read_text() == '{"accounts": ['


def token(name, expired=True):
    return json.dumps({"token": "t-" + name, "refresh_token": "r-" + name, "client_id": "c", "client_secret": "s", "scopes": SCOPES, "expiry": "2020-01-01T00:00:00Z" if expired else "2099-01-01T00:00:00Z"})


@pytest.mark.parametrize("answer", ["renewed", "revoked"])
def test_a_new_sign_in_wins_over_the_renewal_of_the_old_one(cfg, monkeypatch, answer):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials
    a = accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json=token("old"))
    meanwhile = [lambda: secrets.set("youtube:yt-a", token("new", False))]

    def refresh(self, request):
        meanwhile[0]()
        if answer == "revoked":
            raise RefreshError("invalid_grant")
        self.token = "t-renewed"
        self.expiry = None
    monkeypatch.setattr(Credentials, "refresh", refresh)
    assert youtube.credentials_for(cfg, a).token == "t-new" and json.loads(secrets.get("youtube:yt-a"))["token"] == "t-new"
    secrets.set("youtube:yt-a", token("old"))
    meanwhile[0] = lambda: secrets.delete("youtube:yt-a")
    with pytest.raises(youtube.SetupNeeded):
        youtube.credentials_for(cfg, a)
    assert not secrets.has("youtube:yt-a"), "removed stays removed"
    if answer == "renewed":
        secrets.set("youtube:yt-a", token("old"))
        meanwhile[0] = lambda: None
        assert youtube.credentials_for(cfg, a).token == "t-renewed" and json.loads(secrets.get("youtube:yt-a"))["token"] == "t-renewed"


@pytest.fixture
def chain(monkeypatch, tmp_path):
    """A keychain that can be locked."""
    import keyring
    box = SimpleNamespace(d={}, locked=False)

    def do(what):
        def run(service, name, *v):
            if box.locked:
                raise (keyring.errors.PasswordDeleteError if what == "delete" else keyring.errors.KeyringLocked)("locked")
            if what == "delete" and name not in box.d:
                raise keyring.errors.PasswordDeleteError("not there")
            return {"get": box.d.get, "set": box.d.__setitem__, "delete": box.d.pop}[what](name, *v)
        return run
    for k in ("get", "set", "delete"):
        monkeypatch.setattr(keyring, k + "_password", do(k))
    monkeypatch.setattr(keyring, "get_keyring", lambda: object())
    monkeypatch.delenv("CLIPPER_SECRETS")
    box.restart = lambda: secrets.configure(pref="auto", directory=tmp_path / "s")
    box.restart()
    return box


@pytest.mark.parametrize("locked_since", ["before the start", "after the start"])
def test_what_was_deleted_never_comes_back_from_the_keychain(chain, tmp_path, locked_since):
    secrets.set("key:gemini", "the-old-key")
    assert chain.d and secrets.get("key:gemini") == "the-old-key"
    chain.locked = True
    if locked_since == "before the start":
        chain.restart()
    secrets.set("key:gemini", "the-newer-key")
    secrets.delete("key:gemini")
    assert not any("newer" in f.read_text() for f in (tmp_path / "s").iterdir())
    chain.locked = False
    chain.restart()
    assert secrets.get("key:gemini") is None and not secrets.has("key:gemini")
    secrets.set("key:gemini", "another-key")
    assert secrets.get("key:gemini") == "another-key" and not list((tmp_path / "s").iterdir())
    secrets.delete("key:gemini")
    secrets.delete("key:gemini")
    assert not chain.d and not list((tmp_path / "s").iterdir())


def test_a_locked_keychain_is_said_and_costs_no_clip(cfg, chain):
    secrets.set("youtube:yt-a", token("x"))
    chain.locked = True
    assert not secrets.has("youtube:yt-a")
    with pytest.raises(secrets.SecretError):
        secrets.get("youtube:yt-a")
    with pytest.raises(youtube.NotReached):
        youtube.credentials_for(cfg, {"id": "yt-a", "secret": "youtube:yt-a"})


def test_the_terminal_sign_in_allows_an_unticked_permission(cfg, monkeypatch):
    from google_auth_oauthlib.flow import InstalledAppFlow
    monkeypatch.delenv("OAUTHLIB_RELAX_TOKEN_SCOPE", raising=False)
    secrets.set("google:client_secret", json.dumps({"installed": {"client_id": "c", "client_secret": "s", "auth_uri": "https://a", "token_uri": "https://t"}}))
    seen = []

    def run(self, port):
        seen.append(os.environ.get("OAUTHLIB_RELAX_TOKEN_SCOPE"))
        raise Killed
    monkeypatch.setattr(InstalledAppFlow, "run_local_server", run)
    with pytest.raises(Killed):
        youtube.get_credentials(cfg, interactive=True)
    assert seen == ["1"]
    monkeypatch.delenv("OAUTHLIB_RELAX_TOKEN_SCOPE", raising=False)


def test_quiet_hours_until_24_end_at_midnight():
    yt = SimpleNamespace(quiet_hours="22:00-24:00", quiet_tz="UTC")
    assert youtube.quiet_until(yt, 23 * HOUR) == DAY and youtube.quiet_until(yt, 21 * HOUR) is None
    assert youtube.quiet_until(SimpleNamespace(quiet_hours="22:00-23:75", quiet_tz="UTC"), 23 * HOUR) is None


# ---------------------------------------------------------------- settings
def test_two_settings_saved_at_once_both_stay(cfg, monkeypatch):
    real, second = C._toml_merged, []

    def slow(p):
        if not second:          # the other window saves while this one is between reading and writing
            second.append(threading.Thread(target=C.update_settings, args=({"ai": {"min_score": 6}},)))
            second[0].start()
            second[0].join(1)
        return real(p)
    monkeypatch.setattr(C, "_toml_merged", slow)
    C.update_settings({"clip": {"min_seconds": 12}})
    second[0].join(10)
    assert C.read_settings_overrides() == {"clip": {"min_seconds": 12}, "ai": {"min_score": 6}}


def test_a_null_in_the_settings_file_means_the_default(cfg):
    C.settings_path().parent.mkdir(parents=True, exist_ok=True)
    C.settings_path().write_text('{"clip": {"min_seconds": null}}')
    assert C.load(str(Path(clipper.__file__).parent.parent / "config.example.toml")).clip.min_seconds == cfg.clip.min_seconds


# ---------------------------------------------------------------- the terminal
def test_the_clean_stop_is_written_before_the_program_ends(cfg, monkeypatch):
    monkeypatch.setattr(crash, "out_of_memory", lambda: False)
    real = crash.write_json_atomic
    monkeypatch.setattr(crash, "write_json_atomic", lambda *a: (time.sleep(0.3), real(*a)))
    stop = threading.Event()
    t = crash.watch_stop(cfg, stop)
    stop.set()
    t.join(5)
    assert os.getpid() in crash._clean(cfg)


def test_a_failed_post_from_the_terminal_ends_with_an_error(cfg, w, monkeypatch, capsys):
    monkeypatch.setattr(main, "_cfg", lambda a: cfg)
    args = SimpleNamespace(all=False, id=w.clip(), channel=None, account="yt-a", dry_run=False)
    w.answer = lambda clip: youtube.BadVideo("no")
    assert main.cmd_post(args) == 1
    w.answer = lambda clip: None
    assert main.cmd_post(args) == 0


def test_the_status_shows_what_went_out_last(cfg, w, monkeypatch, capsys):
    monkeypatch.setattr(main, "_cfg", lambda a: cfg)
    ids = [w.clip(id=f"clip-{i}", at=w.now + i) for i in range(7)]
    for n, i in enumerate(ids[1:] + ids[:1]):
        w.now += 60
        w.store.mark_uploaded(i, "v", f"https://y/{i}")
    main.cmd_status(SimpleNamespace())
    out = capsys.readouterr().out.partition("RECENTLY POSTED")[2]
    assert "https://y/clip-0" in out and out.index("clip-0") < out.index("clip-6")


def test_a_test_clip_never_waits_for_posting(cfg, monkeypatch, tmp_path):
    from clipper import cutter
    seen = []

    def make(c, store, cid, *a, **k):
        store.add_clip(cid, "test", "clip.mp4", "", "T", "D", {}, status="pending", error=None)
        seen.append(store.get(cid)["status"])
        return {"status": "pending", "description": "D"}
    monkeypatch.setattr(cutter, "analyse_and_render", make)
    monkeypatch.setattr(cutter, "probe", lambda p: {"format": {"duration": 60}})
    monkeypatch.setattr(main, "_cfg", lambda a: cfg)
    args = SimpleNamespace(video=str(tmp_path / "x.mp4"), at=30.0, streamer="s", game="", stream_title="", url="", niche="", lang="en", chat=None, no_ai=False, queue=False)
    main.cmd_test_cut(args)
    args.queue = True
    monkeypatch.setattr(main.os, "getpid", lambda: 4242)
    main.cmd_test_cut(args)
    assert seen == ["rejected", "pending"]


def test_two_exports_of_a_day_keep_both_videos(cfg, tmp_path, monkeypatch):
    s = Store(cfg.db_path)
    for i in ("a", "b"):
        (tmp_path / f"{i}.mp4").write_text(i)
        s.add_clip(i, "x", "clip.mp4", "", "नमस्ते", "", {}, ai_json="{}")
    monkeypatch.setattr(export.storage, "clip_video", lambda c, clip: tmp_path / f"{clip['id']}.mp4")
    out = [export.export_clips(cfg, s, [i], tmp_path / "out")[0] for i in ("a", "b")]
    assert [f.read_text() for f in out] == ["a", "b"]


def test_the_doctor_names_no_mac_tool_on_linux(monkeypatch):
    monkeypatch.setattr(doctor, "is_windows", lambda: False)
    monkeypatch.setattr(doctor, "is_macos", lambda: False)
    assert "brew" not in doctor._py_fix() + doctor._ffmpeg_fix()


def test_the_usage_list_reads_the_data_folder_in_use(tmp_path):
    (tmp_path / "ai_usage.jsonl").write_text(json.dumps({"ts": "2026-12-31T00:00:00", "input": 777}) + "\n")
    r = subprocess.run([sys.executable, "-B", str(Path(clipper.__file__).parent.parent / "ai-usage.py")], env={**os.environ, "CLIPPER_DATA_DIR": str(tmp_path)}, capture_output=True, text=True)
    assert "777" in r.stdout, r.stderr


# ---------------------------------------------------------------- the page
def test_a_refused_channel_is_not_called_a_missing_sign_in(cfg, w):
    posting.set_error(cfg, "yt-a", "YouTube takes no videos for A now.", True)
    s = posting.summary(cfg, w.store, w.acct(), w.now)
    assert (s["state"], s["refused"]) == ("error", True)
    posting.set_error(cfg, "yt-a", "Reconnect it.")
    assert posting.summary(cfg, w.store, w.acct(), w.now)["refused"] is False
    at = review.PAGE.index("if(a.refused)N.push([a.error,")
    assert at < review.PAGE.index('if(a.state!=="connected")N.push(')


def test_every_button_that_calls_the_server_names_its_action():
    assert 'e.target.closest("button.b[data-a]")' in review.PAGE      # "Next clip" has no action
    assert "slice(0,300)" not in review.PAGE and re.search(r"drafts\.set\(", review.PAGE)


# ---------------------------------------------------------------- the second look of CodeRabbit
def test_a_change_of_the_story_settings_is_read_again(cfg):
    C.write_json_atomic(C.settings_path(), {"story": {"per_day": 0}})
    assert cfg.story.per_day
    C.refresh(cfg)
    assert cfg.story.per_day == 0


@pytest.mark.parametrize("bad", [None, [], 3])
def test_an_empty_section_in_the_settings_does_not_stop_the_start(cfg, bad):
    C.write_json_atomic(C.settings_path(), {"clip": bad, "storage": bad, "ai": {"min_score": 6}})
    got = C.load(cfg.path)
    assert got.clip.min_seconds == cfg.clip.min_seconds and got.storage.__dict__ == cfg.storage.__dict__ and got.ai.min_score == 6
    C.update_settings({"clip": {"min_seconds": 12}})
    assert C.read_settings_overrides() == {"clip": {"min_seconds": 12}, "ai": {"min_score": 6}}


def test_an_unreadable_sign_in_is_said_and_costs_no_clip(cfg):
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}")
    secrets._fname("youtube:yt-a").write_bytes(b"\xff\xfe")
    assert accounts.state(cfg, accounts.get(cfg, "yt-a")) == "not_connected" and not secrets.has("youtube:yt-a")
    with pytest.raises(secrets.SecretError, match="data/secrets"):
        secrets.get("youtube:yt-a")
    with pytest.raises(youtube.NotReached):
        youtube.credentials_for(cfg, accounts.get(cfg, "yt-a"))


def test_a_repaired_file_is_copied_the_same_day(cfg, monkeypatch):
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    now = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, -1))
    j = janitor.Janitor(cfg, Store(cfg.db_path), threading.Event())
    C.settings_path().write_text("{")
    j.backup(now)
    day, = (cfg.data_dir / "backups").iterdir()
    assert (day / "settings.json.damaged").exists() and janitor.backup_trouble(cfg)
    C.settings_path().write_text('{"ai": {"min_score": 6}}')
    j.backup(now + 60)
    assert not (day / "settings.json").exists(), "once an hour"
    j.backup(now + HOUR + 1)
    assert "6" in (day / "settings.json").read_text() and not (day / "settings.json.damaged").exists() and not janitor.backup_trouble(cfg)
    made = []
    monkeypatch.setattr(janitor, "make_backup", lambda *a: made.append(1))
    j.backup(now + 3 * HOUR)
    assert not made


def test_a_queued_post_taken_back_at_the_last_moment_stays_back(cfg, w, monkeypatch):
    c = w.clip()
    accounts.update(cfg, "yt-a", {"mode": "manual"})
    w.store.queue_post(c, "yt-a", "youtube")
    claim = w.store.claim_post

    def late(*a, **k):
        w.now += 1
        posting.set_stopped(cfg, w.store, True)
        posting.set_stopped(cfg, w.store, False)
        return claim(*a, **k)
    monkeypatch.setattr(w.store, "claim_post", late)
    w.worker.tick()
    p = w.store.get_post(c, "yt-a")
    assert not w.sent and (p["status"], p["error"]) == ("failed", posting.TAKEN_BACK)
    assert claim(c, "yt-a", "youtube", True), "pressed again"


def test_who_waited_for_the_upload_lock_holds_the_one_that_others_see(cfg):
    waits, has, end = threading.Event(), threading.Event(), threading.Event()

    def second():
        waits.set()
        with posting._uploading(cfg, "c", "yt-a"):
            has.set()
            end.wait(10)
    t = threading.Thread(target=second)
    with posting._uploading(cfg, "c", "yt-a"):
        t.start()
        waits.wait(5)
        time.sleep(0.3)
    assert has.wait(5)
    try:
        with pytest.raises(pu.LockBusy), pu.file_lock(posting._upload_file(cfg, "c", "yt-a"), blocking=False):
            pass
    finally:
        end.set()
        t.join(5)


def test_old_posts_are_taken_over_after_a_cut_in_between(cfg, w, monkeypatch):
    c = w.clip(status="uploaded")
    w.store._run("UPDATE clips SET video_id='v', url='u', uploaded_wall=? WHERE id=?", (w.now - HOUR, c))
    with accounts._FileLock(cfg):
        accounts.save(cfg, {**accounts.load(cfg), "migration": {"at": "x"}})
    assert not w.store.posts_since("yt-a", w.now - DAY)
    assert accounts.migrate_if_needed(cfg, w.store)["posts_backfilled"]["youtube"] == 1
    assert w.store.posts_since("yt-a", w.now - DAY) == 1 and accounts.migrate_if_needed(cfg, w.store) is None


@pytest.mark.parametrize("change", ["stay", "other"])
def test_the_last_choice_of_viewers_wins(cfg, viewers, monkeypatch, change):      # noqa: F811
    before = C.read_stream_entries(cfg)[0]
    build(cfg)
    setups.act(cfg, {"do": "start"})

    def busy(c):          # the user presses a button right after the switch was read
        monkeypatch.setattr(setups, "_busy", lambda c: [])
        with setups._edit(cfg) as d:
            d["next"] = None if change == "stay" else {"id": "us-en-gaming", "by": time.time() + 999}
        return []
    monkeypatch.setattr(setups, "_busy", busy)
    setups.tick(cfg)
    assert audience.key(cfg) == audience.DEFAULT and C.read_stream_entries(cfg)[0] == before
    assert setups.load(cfg)["next"] is None if change == "stay" else setups.load(cfg)["next"]["id"] == "us-en-gaming"


def test_a_new_sign_in_of_another_channel_is_not_called_connected(cfg, monkeypatch, google):      # noqa: F811
    for i, r in (("yt-a", "UC" + "b" * 22), ("yt-b", "UC" + "a" * 22), ("yt-c", "")):
        accounts.add_youtube(cfg, name=i, account_id=i, remote_id=r, credentials_json='{"token": "old-old-old-old"}')
    google.given = SCOPES
    for i in ("yt-a", "yt-c"):
        said = signin(cfg, monkeypatch, SCOPES, i)
        assert "error=" in said and i in said
    assert all("old-old" in secrets.get(f"youtube:{i}") for i in ("yt-a", "yt-b", "yt-c"))
    assert "connected=yt-b" in signin(cfg, monkeypatch, SCOPES, "yt-b")


def test_a_full_disk_leaves_no_open_slot_file(monkeypatch, tmp_path):
    monkeypatch.setattr(pu, "_slot_dir", lambda: tmp_path / "slots")
    real, opened = os.open, []

    def full(p, *a):
        if str(p).endswith("slot1.lock"):
            raise OSError(28, "No space left on device")
        opened.append(real(p, *a))
        return opened[-1]
    monkeypatch.setattr(pu.os, "open", full)
    with pytest.raises(OSError), pu.ffmpeg_slot():
        pass
    with pytest.raises(OSError):
        os.fstat(opened[0])


def test_part_1_by_hand_on_two_accounts_at_once(w, monkeypatch):
    ids = parts(w.store, 3)
    one, real, first = w.store.get(ids[0]), w.store.get, [1]

    def get(i):
        row = real(i)
        if first and first.pop():
            series.follow_by_hand(w.store, one, "yt-b")
        return row
    monkeypatch.setattr(w.store, "get", get)
    series.follow_by_hand(w.store, one, "yt-a")
    monkeypatch.undo()
    if first:           # it is one step now, so nothing comes in between
        series.follow_by_hand(w.store, one, "yt-b")
    assert [sorted(w.store.get(i)["auto_post"].split()) for i in ids[1:]] == [["yt-a", "yt-b"]] * 2 and not w.store.get(ids[0])["auto_post"]


def test_the_page_keeps_what_is_typed_while_it_saves_and_loads_the_interests_later():
    assert review.PAGE.count("if(drafts.get(id)===was)drafts.delete(id)") == 2 and ";drafts.delete(id)" not in review.PAGE
    page = "".join(v for v in vars(setups_page).values() if isinstance(v, str))
    assert "V=j;likes();" in page and page.count('fetch("/api/viewers-setup")') == 1


def test_a_post_whose_row_was_taken_away_by_reject_is_not_claimed(tmp_path):
    from clipper import store as st
    s = st.Store(tmp_path / "c.sqlite")
    q = "INSERT INTO posts(clip_id, account_id, platform, status, manual, created_wall, attempts) VALUES('c1','yt-a','youtube','queued',1,1,0)"
    s._run(q)
    s._run("DELETE FROM posts WHERE clip_id='c1'")
    assert s.claim_post("c1", "yt-a", "youtube", True, waiting=True) is None
    assert not s._run("SELECT 1 FROM posts", (), "all")
    s._run(q)
    assert s.claim_post("c1", "yt-a", "youtube", True, waiting=True)
