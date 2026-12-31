"""Gemini before a download (clipper/gemini.py), against a server of our own."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from clipper import connect, finder, gameplay, gemini, secrets, trends

KEY = "AIza" + "k" * 35
VID = "v" * 11
PLAIN = {"coins_start": 3, "coins_end": 9, "score_start": 100, "score_end": 900, "avoids_coins": True, "power_ups": [], "letters": [], "crashes": [], "voice": False, "menu_or_loading": False}
GOOD = {**PLAIN, "power_ups": [{"t": "0:04", "what": "jetpack"}, {"t": "0:09", "what": "magnet"}]}

# real answers of Google, seen on 31 December 2026
NO_VIDEO = {"error": {"code": 403, "message": "The caller does not have permission", "status": "PERMISSION_DENIED"}}
NO_SECONDS = {"error": {"code": 400, "message": "Unable to process input: the file or media data is empty, corrupted, or malformed.", "status": "INVALID_ARGUMENT"}}
_INFO = "type.googleapis.com/google.rpc.ErrorInfo"
BAD_KEY = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT", "details": [{"@type": _INFO, "reason": "API_KEY_INVALID", "domain": "googleapis.com"}]}}
NO_RIGHTS = {"error": {"code": 403, "message": "Forbidden", "status": "PERMISSION_DENIED", "details": [{"@type": _INFO, "reason": "ACCESS_DENIED"}]}}


@pytest.fixture
def google(cfg, monkeypatch):
    w = SimpleNamespace(asked=[], keys=[], answer=lambda piece: PLAIN, code=200, text="", cfg=cfg)

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            v = body["contents"][0]["parts"][0]
            w.asked.append((v["fileData"]["fileUri"], int(v["videoMetadata"]["startOffset"][:-1]) // 30))
            w.keys.append(self.headers["x-goog-api-key"])
            w.body, w.path = body, self.path
            code = w.code(len(w.asked)) if callable(w.code) else w.code
            out = {"candidates": [{"content": {"parts": [{"text": json.dumps(w.answer(w.asked[-1][1]))}]}}]} if code == 200 else {"error": w.text} if isinstance(w.text, str) else w.text
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(out).encode())

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(gemini, "URL", f"http://127.0.0.1:{s.server_port}/m")
    monkeypatch.setattr(gemini, "PAUSE", 0)
    box = {"key:gemini": KEY}
    monkeypatch.setattr(secrets, "get", box.get)
    monkeypatch.setattr(secrets, "set", box.__setitem__)
    w.box = box
    yield w
    s.shutdown()


def part(w, tmp_path, secs=300, cat="subway", name="part.json"):
    return gemini.best_part(w.cfg, VID, cat, secs, 20, tmp_path / name)


def test_the_best_neighbours_are_taken_and_only_the_link_is_sent(google, tmp_path):
    google.answer = lambda i: GOOD if 3 <= i < 8 else PLAIN
    assert part(google, tmp_path) == (3, 5)
    assert google.asked == [(f"https://www.youtube.com/watch?v={VID}", i) for i in range(10)] and set(google.keys) == {KEY}
    assert KEY not in json.dumps(google.body) + google.path and set(google.body) == {"contents", "generationConfig"}
    assert part(google, tmp_path) == (3, 5) and len(google.asked) == 10         # after a restart: the same part, no question


def test_a_long_video_skips_its_intro_and_stops_at_thirty(google, tmp_path):
    google.answer = lambda i: GOOD if i >= 5 else PLAIN
    first, n = part(google, tmp_path, 7200)
    assert [i for _, i in google.asked] == list(range(1, 31)) and first >= 5 and n == 20


@pytest.mark.parametrize("a,b", [((0, 0, 10, 90), True), ((14, 68, 10, 90), False), ((5, 5, 90, 90), False), ((None, 0, 1, 2), False), (("0", "0", 1, 2), False)])
def test_avoids_coins_is_counted_here(a, b):
    x = {**PLAIN, "avoids_coins": not b, **dict(zip(("coins_start", "coins_end", "score_start", "score_end"), a))}
    assert (gemini.worth(x) > 0) is b


def test_talk_menus_and_crashes_are_avoided():
    assert gemini.worth({**GOOD, "voice": True}) < -1 and gemini.worth({**GOOD, "menu_or_loading": True}) < -1
    assert gemini.worth({**GOOD, "crashes": ["0:03"]}) < gemini.worth(GOOD) and gemini.worth({}) < 0
    assert gemini.best_run([-1.0] * 9, 20) is None and gemini.best_run([5.0], 20) is None


@pytest.mark.parametrize("change", ["no key", "asmr", "short"])
def test_nothing_is_asked(google, tmp_path, change):
    if change == "no key":
        google.box.clear()
    assert part(google, tmp_path, 100 if change == "short" else 300, "asmr" if change == "asmr" else "subway") is None and not google.asked


def test_busy_google_changes_nothing(google, tmp_path, monkeypatch):
    google.code = 503
    assert part(google, tmp_path) is None and len(google.asked) == 2 * gemini.FAILS         # each one is tried twice
    google.code, google.answer = 200, lambda i: ["not", "ours"]
    assert part(google, tmp_path, name="b") is None
    google.code, google.answer = lambda n: 503 if n % 2 else 200, lambda i: GOOD       # one that fails now and then does no harm
    google.asked.clear()
    assert part(google, tmp_path, name="c") == (0, 10)
    monkeypatch.setattr(gemini.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    assert part(google, tmp_path, name="d") is None


def test_a_refused_key_is_said_once_and_never_logged(google, tmp_path, caplog):
    google.code, google.text = 400, {**BAD_KEY, "echo": KEY}
    with caplog.at_level("DEBUG"):
        assert part(google, tmp_path) is None and part(google, tmp_path, name="b") is None
    assert len(google.asked) == 2 and gemini.view(google.cfg)["note"] == gemini.REFUSED
    assert KEY not in caplog.text and KEY not in json.dumps(gemini.view(google.cfg)) and caplog.text.count(gemini.REFUSED) == 1
    connect.set_key(google.cfg, "gemini", "AQ." + "n" * 40)
    assert google.box["key:gemini"].startswith("AQ.") and gemini.view(google.cfg)["note"] == ""
    assert "n" * 40 not in secrets.scrub("x AQ." + "n" * 40)
    with pytest.raises(connect.ConnectError):
        connect.set_key(google.cfg, "gemini", "hello")


@pytest.mark.parametrize("code,text", [(403, NO_VIDEO), (400, NO_SECONDS), (403, "<html>")])
def test_a_missing_video_or_second_is_not_a_bad_key(google, tmp_path, code, text, caplog):
    google.code, google.text = code, text
    assert part(google, tmp_path) is None and gemini.view(google.cfg)["note"] == "" and len(google.asked) == gemini.FAILS
    assert caplog.text.count(f"no answer about {VID}") == gemini.FAILS and "permission" not in caplog.text      # seen, without the text
    google.code, google.answer = 200, lambda i: GOOD                    # the next video is asked about as usual
    assert part(google, tmp_path, name="next") == (0, 10)


@pytest.mark.parametrize("code,text", [(403, NO_RIGHTS), (401, "x"), (400, BAD_KEY)])
def test_a_key_without_rights_is_said(google, tmp_path, code, text):
    google.code, google.text = code, text
    assert part(google, tmp_path) is None and gemini.view(google.cfg)["note"] == gemini.REFUSED and len(google.asked) == 1


def test_one_missing_answer_does_not_break_a_good_part(google, tmp_path):
    google.answer = lambda i: ["no"] if i == 5 else GOOD if 2 <= i < 8 else PLAIN
    assert part(google, tmp_path) == (2, 6) and len(google.asked) == 10
    assert gemini.best_run([2.0, None, 2.0, 2.0], 20) is None           # three answers are too few to choose by


def test_the_answers_before_a_breakdown_count(google, tmp_path):
    google.answer, google.code = lambda i: GOOD, lambda n: 200 if n <= 5 else 503
    assert part(google, tmp_path) == (0, 5) and len(google.asked) == 5 + 2 * gemini.FAILS


def test_an_answer_in_a_list_counts(google, tmp_path):
    google.answer = lambda i: [GOOD]                                    # the form of 3 real answers of 4
    assert part(google, tmp_path) == (0, 10)
    form = google.body["generationConfig"]["responseJsonSchema"]
    assert set(form["required"]) == set(form["properties"]) == set(PLAIN) | {"best_10_seconds"}


def test_a_score_that_starts_again_is_a_crash():
    a = {**GOOD, "coins_start": 0, "coins_end": 0, "score_start": 172063, "score_end": 10346}
    assert gemini.worth(a) == gemini.worth({**a, "crashes": ["0:10"]}) == gemini.worth({**a, "score_start": None}) - 2


@pytest.mark.parametrize("cat", ["minecraft", "gta", "gta_mini", "roblox"])
def test_of_the_other_games_the_bad_parts_are_left_out(google, tmp_path, cat):
    good = {"what_happens": "x", "game": gemini.GAMES[cat], "idle_seconds": 0, "voice": False, "menu_or_loading": False}
    bad = {0: {**good, "menu_or_loading": True}, 1: {**good, "idle_seconds": 12}, 7: {**good, "voice": True}, 9: {**good, "game": "other"}}
    google.answer = lambda i: bad.get(i, {**good, "idle_seconds": None})
    assert part(google, tmp_path, cat=cat) == (2, 5)
    assert set(google.body["generationConfig"]["responseJsonSchema"]["required"]) == set(good)
    for n, answer in enumerate((lambda i: {**good, "game": "other"}, lambda i: {**good, "game": "other" if i == 6 else "Temple Run"},
                                lambda i: {**good, "game": "Temple Run"} if i < 3 else ["no"])):       # not sure, mixed, too few answers: without Gemini
        google.answer = answer
        assert part(google, tmp_path, cat=cat, name=f"unclear{n}") is None
    google.asked.clear()
    google.answer = lambda i: {**good, "game": "Temple Run"}
    for _ in range(2):                                                  # after a restart it still knows
        with pytest.raises(gemini.OtherGame, match="Temple Run"):
            part(google, tmp_path, cat=cat, name="wrong")
    assert len(google.asked) == 10


def test_the_question_does_not_name_the_game_that_is_hoped_for():
    """Asked "is this GTA?" it said yes to a Roblox video, 6 times of 6."""
    assert len({gemini.question(c)[0] for c in ("minecraft", "gta", "gta_mini", "roblox")}) == 1
    assert all(g in gemini.ASK_OTHER for g in gemini.GAMES.values())


def test_the_daily_limit(google, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(gemini, "DAY_S", 6 * 30)
    google.answer = lambda i: GOOD
    assert part(google, tmp_path) == (0, 6) and len(google.asked) == 6
    assert part(google, tmp_path, name="b") is None and len(google.asked) == 6 and caplog.text.count(gemini.LIMIT) == 1
    monkeypatch.setattr(trends, "_today", lambda: "2099-01-01")
    assert part(google, tmp_path, name="c") == (0, 6) and gemini.view(google.cfg)["note"] == gemini.LIMIT
    for f in google.cfg.data_dir.glob("gemini.json*"):
        f.write_text("broken")
    assert part(google, tmp_path, name="d") is None and len(google.asked) == 12


def test_the_finder_downloads_that_part(google, tmp_path, monkeypatch):
    google.answer = lambda i: GOOD if 4 <= i < 12 else PLAIN
    got = []
    monkeypatch.setattr(gameplay, "ingest", lambda cfg, store, ctl, job, work, check: got.append(check(None, (1920, 1080), 3600.0)) or {})
    finder.fetch(google.cfg, None, SimpleNamespace(check=lambda: None), {"vid": VID, "category": "subway"}, tmp_path)
    google.box.clear()
    (tmp_path / "part.json").unlink()
    finder.fetch(google.cfg, None, SimpleNamespace(check=lambda: None), {"vid": VID, "category": "subway"}, tmp_path)
    assert got == [(4, 8), (1, finder.PIECES)]
    google.box["key:gemini"] = KEY
    google.answer = lambda i: {"what_happens": "x", "game": "Roblox", "idle_seconds": 0, "voice": False, "menu_or_loading": False}
    marks = []
    monkeypatch.setattr(finder, "_drop", lambda cfg, store, vid, why: marks.append((vid, why)))
    with pytest.raises(finder.Skip, match="shows Roblox"):              # not downloaded, and not taken as Roblox
        finder.fetch(google.cfg, None, SimpleNamespace(check=lambda: None, get=lambda: {}), {"vid": VID, "category": "gta"}, tmp_path)
    assert marks == [(VID, "shows Roblox")]
