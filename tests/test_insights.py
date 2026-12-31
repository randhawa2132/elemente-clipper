"""YouTube's own numbers: the sign-in keeps posting whatever permission is given, and every answer of the API is handled."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
from httplib2 import Response

from clipper import accounts, connect, insights, secrets, viewers, youtube
from test_growth import put, world  # noqa: F401
from test_pace import DAY

UPLOAD, READ, STATS = youtube.SCOPES_SIGNIN
CLIENT = {"installed": {"client_id": "id", "client_secret": "s", "auth_uri": "https://a/auth", "token_uri": "https://a/token"}}


def stored(scopes, expired=True):
    t = datetime.now(timezone.utc) + timedelta(hours=-2 if expired else 1)
    return json.dumps({"token": "old", "refresh_token": "r", "token_uri": "https://a/token", "client_id": "id", "client_secret": "s", "scopes": scopes, "expiry": t.strftime("%Y-%m-%dT%H:%M:%SZ")})


@pytest.fixture
def google(monkeypatch):
    """Google's token address: refuses to renew with a permission that was never given, as the real one does."""
    g = SimpleNamespace(given=[UPLOAD, READ], asked=[])

    class Request:
        def __call__(self, url, method="GET", body=None, headers=None, **k):
            q = parse_qs(body.decode() if isinstance(body, bytes) else body)
            asked = (q.get("scope") or [""])[0].split()
            g.asked.append(asked)
            ok = set(asked) <= set(g.given)
            d = {"access_token": "new", "expires_in": 3600, "scope": " ".join(g.given), "token_type": "Bearer"} if ok else {"error": "invalid_scope", "error_description": "Bad"}
            return SimpleNamespace(status=200 if ok else 400, data=json.dumps(d).encode(), headers={})
    monkeypatch.setattr("google.auth.transport.requests.Request", Request)
    return g


# ---------------------------------------------------------------- the sign-in must never stop posting
def test_the_old_sign_in_is_renewed_without_the_new_permission(cfg, google):
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json=stored([UPLOAD, READ]), scopes=[UPLOAD, READ])
    acct = accounts.get(cfg, "yt-a")
    assert youtube.credentials_for(cfg, acct).token == "new"
    assert google.asked == [[UPLOAD, READ]]
    kept = json.loads(secrets.get(acct["secret"]))
    assert kept["scopes"] == [UPLOAD, READ] and kept["refresh_token"] == "r"
    assert not insights.allowed(acct)


def signin(cfg, monkeypatch, got, account="new"):
    """A whole sign-in through the real Google library, where the user gave only `got`."""
    secrets.set("google:client_secret", json.dumps(CLIENT))
    flow = {}
    real = connect._make_flow

    def make(conf, scopes, redirect):
        f = flow["f"] = real(conf, scopes, redirect)

        def fetch(code=None):
            f.oauth2session.token = {"access_token": "t", "refresh_token": "r2", "scope": got, "expires_at": (datetime.now(timezone.utc) - timedelta(hours=2)).timestamp(), "token_type": "Bearer"}
        f.fetch_token = fetch
        return f
    monkeypatch.setattr(connect, "_make_flow", make)
    monkeypatch.setattr(connect, "_channel_info", lambda c: {"id": "UC" + "a" * 22, "title": "A", "custom_url": "@a"})
    url = connect.google_start(cfg, account, "http://127.0.0.1/x")
    assert set(parse_qs(url.split("?")[1])["scope"][0].split()) == {UPLOAD, READ, STATS}, "never more than read only"
    return connect.google_callback(cfg, parse_qs(url.split("?")[1])["state"][0], "code", None)


@pytest.mark.parametrize("got", [[UPLOAD, READ], [UPLOAD, READ, STATS], [UPLOAD]])
def test_a_new_sign_in_can_be_renewed_whatever_was_ticked(cfg, monkeypatch, google, got):
    google.given = got
    assert "connected=" in signin(cfg, monkeypatch, got)
    acct = accounts.list(cfg, "youtube")[0]
    assert acct["scopes"] == got and insights.allowed(acct) == (STATS in got)
    assert youtube.credentials_for(cfg, acct).token == "new", "posting goes on"
    assert google.asked == [got]


def test_a_sign_in_without_uploads_does_not_replace_a_working_one(cfg, monkeypatch, google):
    accounts.add_youtube(cfg, name="A", remote_id="UC" + "a" * 22, account_id="yt-a", credentials_json=stored([UPLOAD, READ]), scopes=[UPLOAD, READ])
    assert "error=" in signin(cfg, monkeypatch, [READ, STATS], "yt-a")
    acct = accounts.get(cfg, "yt-a")
    assert acct["scopes"] == [UPLOAD, READ] and youtube.credentials_for(cfg, acct).token == "new"


@pytest.fixture
def token_server(cfg, monkeypatch):
    """An own token server for the real Google library, which ignores the stored address when it renews. Every other address is refused."""
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import google.oauth2.credentials as gc
    g = SimpleNamespace(given=[])
    real = socket.socket.connect

    def here(self, addr, *a):
        assert not isinstance(addr, tuple) or addr[0] == "127.0.0.1", f"a call to {addr}"
        return real(self, addr, *a)
    monkeypatch.setattr(socket.socket, "connect", here)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            new, has = q["grant_type"][0] == "authorization_code", g.given
            if not new:
                has = [UPLOAD, READ] if q["refresh_token"] == ["r"] else g.given
            ok = new or set((q.get("scope") or [""])[0].split()) <= set(has)
            d = {"access_token": "new", "expires_in": 3600, "scope": " ".join(has), "token_type": "Bearer", **({"refresh_token": "r2"} if new else {})} if ok else {"error": "invalid_scope"}
            b = json.dumps(d).encode()
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/token"
    monkeypatch.setenv("OAUTHLIB_INSECURE_TRANSPORT", "1")
    monkeypatch.setattr(gc, "_GOOGLE_OAUTH2_TOKEN_ENDPOINT", url)
    secrets.set("google:client_secret", json.dumps({"installed": {**CLIENT["installed"], "token_uri": url}}))

    def channel(_creds):
        if READ not in g.given:
            raise connect.InsufficientScope()
        return {"id": "UC" + "a" * 22, "title": "A", "custom_url": "@a"}
    monkeypatch.setattr(connect, "_channel_info", channel)
    yield g
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("known", ["channel known", "channel not known", "new"])
@pytest.mark.parametrize("ticked", [[s for i, s in enumerate((UPLOAD, READ, STATS)) if n >> i & 1] for n in range(1, 8)], ids=lambda t: "+".join(x.rsplit("/", 1)[1] for x in t))
def test_every_way_to_tick_the_boxes(cfg, token_server, ticked, known):
    if known != "new":
        accounts.add_youtube(cfg, name="A", account_id="yt-a", remote_id="UC" + "a" * 22 if known == "channel known" else "",
                             credentials_json=stored([UPLOAD, READ]), scopes=[UPLOAD, READ])
    token_server.given = ticked
    url = connect.google_start(cfg, "new" if known == "new" else "yt-a", "http://127.0.0.1/x")
    said = connect.google_callback(cfg, parse_qs(url.split("?")[1])["state"][0], "code", None)
    good = UPLOAD in ticked and (READ in ticked or known == "channel not known")
    assert ("connected=" in said) == good, said
    accts = accounts.list(cfg, "youtube")
    assert len(accts) == (1 if good or known != "new" else 0)
    if accts:
        assert json.loads(secrets.get(accts[0]["secret"]))["refresh_token"] == ("r2" if good else "r"), "a sign-in of a channel nobody could check replaces nothing"
        old = {**json.loads(secrets.get(accts[0]["secret"])), "expiry": "2026-12-01T00:00:00Z"}
        secrets.set(accts[0]["secret"], json.dumps(old))
        assert youtube.credentials_for(cfg, accts[0]).token == "new", "and posting goes on"
        assert insights.allowed(accts[0]) == (good and STATS in ticked)


def test_a_library_that_does_not_say_what_was_given():
    c = Credentials("t", refresh_token="r", token_uri="u", client_id="i", client_secret="s", scopes=[UPLOAD])
    assert youtube.granted(c)[1] == [UPLOAD]


# ---------------------------------------------------------------- the answers
def table(names, rows):
    return {"kind": "youtubeAnalytics#resultTable", "columnHeaders": [{"name": n, "columnType": "METRIC", "dataType": "INTEGER"} for n in names], **({"rows": rows} if rows else {})}


@pytest.fixture
def w(world, cfg, monkeypatch):  # noqa: F811
    w = world()
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json=stored([UPLOAD, READ, STATS]), scopes=[UPLOAD, READ, STATS], mode="auto")
    monkeypatch.setattr(youtube, "credentials_for", lambda c, a: "creds")
    for i in range(30):
        put(w.store, i, w.now - 10 * DAY + i, None)
    put(w.store, 99, w.now - 1 * DAY, None)
    put(w.store, 98, w.now - 40 * DAY, None)
    w.calls = []

    def call(creds, p):
        w.calls.append(p)
        d = p["dimensions"]
        if d == "video":
            ids = p["filters"].removeprefix("video==").split(",")
            return table(["video", *p["metrics"].split(",")], [[v, 100 + i, 50, 10, 60.5 + i, 3, 0, 0, 1][:1 + len(p["metrics"].split(","))] for i, v in enumerate(ids) if i != 5])
        if d == "elapsedVideoTimeRatio":
            assert "," not in p["filters"]
            return table([d, "audienceWatchRatio"], [[x / 100, 1.15 - x / 200] for x in range(1, 101)])
        return table([d, p["metrics"]], {"country": [["CA", 10], ["IN", 90]], "ageGroup": [["age18-24", 30.0], ["age25-34", 38.3]], "deviceType": [["MOBILE", 80], ["TV", 20]], "gender": [["male", 74.2], ["female", 25.8]]}.get(d))
    monkeypatch.setattr(insights, "_call", call)
    return w


def test_numbers_once_a_day_curves_for_20_and_viewers_once_a_week(w, cfg):
    insights.daily(cfg, w.store, w.now)
    dims = [c["dimensions"] for c in w.calls]
    # every day: the numbers of the clips. Once: 20 curves. Once a week: the viewers (5 questions, one is the country), and for "are they others than
    # the chosen ones" the views by country, by clip, and by country of the best clip (insights._where)
    assert dims.count("elapsedVideoTimeRatio") == 20 and len(insights.VIEWERS) == 5
    assert dims.count("video") == 1 + 1 and dims.count("country") == 1 + 1 + 1 and len(dims) == 1 + 20 + 5 + 3 + 1      # and what people searched, once a day
    best = [c["filters"] for c in w.calls if c["dimensions"] == "country" and c.get("filters")]
    assert len(best) == 1 and best[0].startswith("video==") and "," not in best[0]
    assert w.calls[0]["ids"] == "channel==MINE" and "video000099" not in w.calls[0]["filters"], "a clip of yesterday has no numbers yet"
    assert not w.store._run("SELECT 1 FROM insights WHERE video_id='video000005'", (), "all"), "no row = not enough data, never 0"
    insights.daily(cfg, w.store, w.now + 3600)
    assert len(w.calls) == 30
    insights.daily(cfg, w.store, w.now + DAY)
    assert len(w.calls) == 32 and w.calls[-2]["dimensions"] == "video", "the curves are there, the week is not over"
    v = insights.view(cfg, w.store)
    assert v["ask"] == [] and v["n"] == 29 and v["best"][0]["watched"] == 90 and v["best"][0]["leave"]["end"] < 60
    who = {x["id"]: x["text"] for x in viewers.load(cfg)["lines"] if x["from"] == "youtube" and x["field"] == "who"}
    assert who["yt-country"] == "Views come from India 90%, Canada 10%" and who["yt-device"] == "Watched on phone 80%, TV 20%" and len(who) == 4


def test_a_corrected_or_removed_viewer_line_stays(w, cfg):
    insights.daily(cfg, w.store, w.now)
    viewers.change(cfg, "indian-gaming", "yt-country", "Mostly India")
    viewers.change(cfg, "indian-gaming", "yt-device", "")
    insights.daily(cfg, w.store, w.now + 8 * DAY)
    who = {x["id"]: x["text"] for x in viewers.load(cfg)["lines"]}
    assert who["yt-country"] == "Mostly India" and "yt-device" not in who and "yt-age" in who


def error(status, reason, detail=""):
    return HttpError(Response({"status": status}), json.dumps({"error": {"code": status, "message": detail or reason, "errors": [{"reason": reason}], "status": "X"}}).encode())


@pytest.mark.parametrize("e, problem", [(error(403, "accessNotConfigured", "YouTube Analytics API has not been used in project 1 before or it is disabled."), "off"),
                                        (error(403, "insufficientPermissions"), "permission"), (error(401, "authError"), "permission"), (error(403, "quotaExceeded"), "later"),
                                        (error(500, "backendError"), "later"), (TimeoutError("slow"), "later"), (ValueError("odd"), "later")])
def test_what_is_in_the_way_is_said_and_posting_goes_on(w, cfg, monkeypatch, e, problem):
    monkeypatch.setattr(insights, "_call", lambda *a: (_ for _ in ()).throw(e))
    insights.daily(cfg, w.store, w.now)
    assert [a["problem"] for a in insights.view(cfg, w.store)["ask"]] == [problem]
    assert accounts.state(cfg, accounts.get(cfg, "yt-a"), w.now) == "connected" and not accounts.runtime(cfg, "yt-a").get("error")
    clip = w.clip()
    w.worker.tick()
    assert [i for _, i in w.sent] == [clip]


def test_no_rows_at_all_is_not_enough_data(w, cfg, monkeypatch):
    monkeypatch.setattr(insights, "_call", lambda c, p: table(["video", "views"], None))
    insights.daily(cfg, w.store, w.now)
    v = insights.view(cfg, w.store)
    assert v == {"ask": [], "n": 0, "watched": None, "best": [], "worst": [], "searched": []}


def test_without_the_permission_nothing_is_asked(w, cfg):
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json=stored([UPLOAD]), scopes=[UPLOAD])
    insights.daily(cfg, w.store, w.now)
    assert w.calls == [] and insights.view(cfg, w.store)["ask"][0]["problem"] == "permission"


def test_each_kind_of_number_replaces_only_its_own_line(w, cfg, own_numbers):
    viewers.change(cfg, "indian-gaming", "yt-age", "Mostly students")
    before = {x["id"]: x["text"] for x in viewers.load(cfg)["lines"]}
    insights._profile(cfg, {"audience": "indian-gaming"}, {"age": [["age18-24", 60.0]], "country": [["IN", 90.0]]})
    now = viewers.load(cfg)["lines"]
    after = {x["id"]: x["text"] for x in now}
    assert after == {**before, "yt-country": "Views come from India 90%"} and len(now) == len(before)      # device and gender did not come: they stay


def test_a_guess_about_the_age_makes_room_for_the_number(w, cfg, own_numbers):
    d = viewers.load(cfg)
    next(x for x in d["lines"] if x["id"] == "yt-age").update({"from": "guess", "text": "Age: 16 and older"})
    viewers._save(cfg, "indian-gaming", d)
    insights._profile(cfg, {"audience": "indian-gaming"}, {"age": [["age18-24", 60.0]]})
    assert [(x["text"], x["from"]) for x in viewers.load(cfg)["lines"] if x["text"].startswith("Age")] == [("Age: 18-24 60%", "youtube")]


# ---------------------------------------------------------------- where a clip loses people
def curves(w, cfg, n, extra=()):
    w.store._run("DELETE FROM insights")
    line = lambda a, b, at, d: [[x / 100, 1.2 * (1 - a * min(1, x / 10) - b * x / 100 - (d if x / 100 * 30 >= at else 0))] for x in range(1, 101)]      # noqa: E731
    for i, (a, b, at, d) in enumerate([(0.2, 0.2, 99, 0)] * n + list(extra)):
        cid = w.store._run("SELECT clip_id FROM posts WHERE remote_id=?", (f"video{i:06d}",), "one")["clip_id"]
        w.store._run("UPDATE clips SET duration=30 WHERE id=?", (cid,))
        w.store._run("INSERT INTO insights(video_id, clip_id, numbers, curve, read_wall) VALUES(?,?,?,?,0)", (f"video{i:06d}", cid, "{}", json.dumps(line(a, b, at, d))))
        (cfg.clips_dir / cid).mkdir(parents=True, exist_ok=True)
        (cfg.clips_dir / cid / "analysis.json").write_text(json.dumps({"decision": {"start": 40.0}, "words": [["before", 41.0, 41.3], ["now", 54.0, 54.3], ["subscribe", 54.5, 55.0], ["later", 58.0, 58.3]]}))


def test_a_curve_becomes_one_finding(w, cfg):
    curves(w, cfg, 17, [(0.6, 0.1, 99, 0), (0.2, 0.2, 15.3, 0.4), (0.2, 0.6, 99, 0)])
    r = insights.losses(cfg, w.store)
    kinds = [r["clips"][f"video{i:06d}"]["kind"] for i in range(20)]
    assert r["n"] == 20 and kinds == ["fine"] * 17 + ["start", "drop", "slow"]
    assert "after “now subscribe”" in r["clips"]["video000018"]["text"] and "second 1" in r["clips"]["video000018"]["text"]
    assert "17 had no weak spot" in r["text"] and "“now subscribe”" in r["text"] and "20 clips" in r["text"]


def test_under_15_curves_nothing_is_said(w, cfg):
    curves(w, cfg, 13, [(0.6, 0.1, 99, 0)])
    assert insights.losses(cfg, w.store) == {"n": 14, "clips": {}, "text": ""}
    curves(w, cfg, 14, [(0.6, 0.1, 99, 0)])
    assert insights.losses(cfg, w.store)["text"]


@pytest.mark.parametrize("sql", ["DELETE FROM posts WHERE clip_id='p98'", "UPDATE insights SET numbers=json_set(numbers,'$.views',24400) WHERE clip_id='p1'"])
def test_a_young_channel_or_one_hit_does_not_say_who_the_viewers_are(w, cfg, sql):
    insights.daily(cfg, w.store, w.now)
    acct = accounts.get(cfg, "yt-a")
    assert insights._settled(w.store, acct, w.now)
    w.store._run(sql)
    assert not insights._settled(w.store, acct, w.now)


# ---------------------------------------------------------------- what people searched to find us
def test_search_words_that_led_to_us(w, cfg, monkeypatch):
    normal, words = insights._call, [["bau  meaning\n", 40], ["see http://spam.example", 30], ["x" * 200, 3]]
    asked = []

    def call(creds, p):
        if p["dimensions"] != "insightTrafficSourceDetail":
            return normal(creds, p)
        asked.append(p)
        return table(["insightTrafficSourceDetail", "views"], words)
    monkeypatch.setattr(insights, "_call", call)
    monkeypatch.setattr(insights.time, "time", lambda: w.now)
    assert insights.searched(cfg) == [] and insights.view(cfg, w.store)["searched"] == []
    insights.daily(cfg, w.store, w.now)
    assert (asked[0]["filters"], asked[0]["maxResults"], asked[0]["sort"], asked[0]["metrics"]) == ("insightTrafficSourceType==YT_SEARCH", 25, "-views", "views")
    assert insights.searched(cfg) == [["bau meaning", 40], ["x" * 80, 3]] == insights.view(cfg, w.store)["searched"]
    assert insights.searched(cfg, "another-setup") == []
    words = None
    insights.daily(cfg, w.store, w.now + DAY)
    assert len(asked) == 2 and insights.searched(cfg) == [], "no rows = nothing, no error"


def test_refused_search_words_put_nothing_in_the_way(w, cfg, monkeypatch):
    normal = insights._call

    def call(creds, p):
        if p["dimensions"] == "insightTrafficSourceDetail":
            raise HttpError(Response({"status": 400}), b"not supported")
        return normal(creds, p)
    monkeypatch.setattr(insights, "_call", call)
    insights.daily(cfg, w.store, w.now)
    v = insights.view(cfg, w.store)
    assert v["ask"] == [] and v["n"] == 29 and v["searched"] == []
