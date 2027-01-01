"""The Anthropic key routes mirror the write-only YouTube key pattern: the key goes in, is never returned."""
from __future__ import annotations

import http.client
import json

import pytest

from clipper import ai, secrets, sources, vod

KEY = "sk-ant-api03-" + "Zq8Xw7Vv6Uu5Tt4Ss3Rr2Pp1Oo" * 2


def test_set_status_remove_never_returns_the_key(api, cfg):
    st, body = api.get("/api/ai")
    assert st == 200 and json.loads(body)["configured"] is False

    st, body = api.post("/api/keys/anthropic", {"value": KEY})
    assert st == 200 and KEY not in body
    assert json.loads(body) == {"ok": True, "name": "anthropic", "set": True}
    assert secrets.get(ai.KEY_SECRET) == KEY                      # stored under the documented name

    st, body = api.get("/api/ai")
    d = json.loads(body)
    assert st == 200 and KEY not in body
    assert d["configured"] is True and d["backend"] == "api" and d["ready"] is True

    st, body = api.get("/api/accounts")
    assert KEY not in body and json.loads(body)["keys"]["anthropic"] is True

    st, body = api.post("/api/keys/anthropic/remove", {})
    assert st == 200 and KEY not in body and json.loads(body)["set"] is False
    assert secrets.get(ai.KEY_SECRET) is None
    assert json.loads(api.get("/api/ai")[1])["configured"] is False


def test_bad_key_is_rejected_without_echoing_it(api):
    bad = "not-a-key-" + "x" * 30
    st, body = api.post("/api/keys/anthropic", {"value": bad})
    assert st == 400 and bad not in body and "sk-ant-" in body
    st, _ = api.post("/api/keys/anthropic", {})
    assert st == 400
    st, _ = api.post("/api/keys/nope", {"value": KEY})
    assert st == 400


def test_post_requires_the_review_header(api):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(api.base + "/api/keys/anthropic", data=b'{"value": "x"}', method="POST",
                                 headers={"Cookie": f"clipper_ui={api.srv.ui_key}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
        assert False, "expected 403"
    except urllib.error.HTTPError as e:
        assert e.code == 403


def test_ai_test_route_ok_and_scrubbed_error(api, cfg, monkeypatch):
    secrets.set(ai.KEY_SECRET, KEY)
    monkeypatch.setattr(ai, "check_connection", lambda c: {"ok": True, "backend": "api", "model": "claude-opus-5-5", "reply": "pong"})
    st, body = api.post("/api/ai/test")
    assert st == 200 and json.loads(body) == {"ok": True, "backend": "api", "model": "claude-opus-5-5"}

    def boom(c):
        raise RuntimeError(f"upstream said no for {KEY}")
    monkeypatch.setattr(ai, "check_connection", boom)
    st, body = api.post("/api/ai/test")
    d = json.loads(body)
    assert st == 502 and d["ok"] is False and KEY not in body and d["backend"] == "api"


def test_settings_route_saves_backend_and_model(api):
    st, body = api.post("/api/settings", {"ai": {"backend": "api", "api_model": "claude-sonnet-5-5"}})
    assert st == 200, body
    d = json.loads(api.get("/api/settings")[1])
    assert d["settings"]["ai"]["backend"] == "api" and d["settings"]["ai"]["api_model"] == "claude-sonnet-5-5"
    assert api.post("/api/settings", {"ai": {"backend": "gpt"}})[0] == 400


def test_a_new_secret_wins_when_the_keychain_did_not_take_it(cfg, monkeypatch):
    """The old value stays readable in a keychain that refuses to write (found by Codex)."""
    import sys
    import types
    from clipper import secrets
    chain, open_ = {}, [True]

    def put(_s, name, value):
        if not open_[0]:
            raise RuntimeError("locked")
        chain[name] = value
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(set_password=put, get_password=lambda _s, n: chain.get(n)))
    monkeypatch.setattr(secrets, "backend", lambda: "keychain")
    secrets.set("key:youtube_api", "old-value-1")
    open_[0] = False
    secrets.set("key:youtube_api", "new-value-2")
    assert chain["key:youtube_api"] == "old-value-1" and secrets.get("key:youtube_api") == "new-value-2"
    open_[0] = True
    secrets.set("key:youtube_api", "newer-value-3")
    assert secrets.get("key:youtube_api") == chain["key:youtube_api"] == "newer-value-3" and secrets._file_get("key:youtube_api") is None


@pytest.mark.parametrize("path", ["/", "/accounts", "//evil.example/a", "/\\evil.example/a", "/\\/\\evil.example", "///evil.example"])
def test_the_sign_in_link_never_leads_to_another_website(api, path):
    c = http.client.HTTPConnection(api.base.removeprefix("http://"), timeout=20)
    c.request("GET", f"{path}?key={api.srv.ui_key}&a=1")
    r = c.getresponse()
    to = r.getheader("Location")
    assert r.status == 302 and api.srv.ui_key not in to and to.endswith("?a=1")
    assert to.startswith("/") and to[1] not in "/\\"


def test_a_website_that_only_sounds_like_youtube_is_not_youtube():
    for host in ("youtube.com", "www.youtube.com", "m.youtube.com", "gaming.youtube.com"):
        assert sources.parse_source(f"https://{host}/@carry").platform == "youtube"
        assert vod.parse_vod_url(f"https://{host}/watch?v=abcdefghijk")["platform"] == "youtube"
    for host, rest in (("notyoutube.com", "@carry"), ("faketwitch.tv", "carry"), ("evilkick.com", "carry"), ("youtube.com.evil.example", "@carry")):
        assert sources.parse_source(f"https://{host}/{rest}").platform not in ("youtube", "twitch", "kick")
    for url in ("https://notyoutube.com/watch?v=abcdefghijk", "https://faketwitch.tv/videos/123456", "https://evilkick.com/video/12345678-1234-1234-1234-123456789012"):
        with pytest.raises(ValueError):
            vod.parse_vod_url(url)

