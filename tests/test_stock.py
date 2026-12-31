"""Free video libraries (clipper/stock.py), against a server of our own with the answers of Commons and Pexels."""
from __future__ import annotations

import io
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image

from clipper import ai, connect, cutter, finder, gameplay, secrets, stock, trends, vod
from test_finder import world      # noqa: F401  (fixture)
from test_gameplay import stick, store      # noqa: F401  (fixtures)

real_commons = stock.commons


def page(n, title="Wood lathe", secs=60, lic="CC BY 4.0", who='<a href="//x">Ann</a>', w=1920, h=1080, size=1000, restricted="", at=None):
    """A video as Commons describes it."""
    return {"pageid": n, "title": f"File:{title}.webm", "index": at or n, "videoinfo": [{
        "url": f"https://upload.wikimedia.org/{n}.webm", "descriptionurl": f"https://commons.wikimedia.org/wiki/{n}", "thumburl": f"https://thumb.wikimedia.org/{n}.jpg",
        "width": w, "height": h, "duration": secs, "size": size,
        "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": who}, "Restrictions": {"value": restricted}}}]}


@pytest.fixture
def lib(monkeypatch):
    """The internet: w.pages for a search, w.files for everything else, w.codes: what goes wrong first."""
    w = SimpleNamespace(pages={}, files={}, asked=[], codes=[], headers=[], more={})

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            w.headers.append(dict(self.headers))
            code, extra = w.codes.pop(0) if w.codes else (200, {})
            host, _, path = self.path[1:].partition("/")
            q = {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}
            if host in ("commons.wikimedia.org", "api.pexels.com"):
                w.asked.append(q)
                words = q.get("gsrsearch") or q.get("gcmtitle") or q.get("query") or q.get("titles") or ""
                body = json.dumps(next((v for k, v in w.pages.items() if words.endswith(k)), {"batchcomplete": True})).encode()
            else:
                body = w.files.get(path.split("?")[0], b"")
                code = code if body or code != 200 else 404
            self.send_response(code)
            for k, v in extra.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    real = stock.urllib.request.Request
    monkeypatch.setattr(stock.urllib.request, "Request", lambda url, **k: real(f"http://127.0.0.1:{s.server_port}/" + url.removeprefix("https://"), **k))
    host = stock._host
    monkeypatch.setattr(stock, "_host", lambda url: url.startswith(f"http://127.0.0.1:{s.server_port}/") or host(url))
    monkeypatch.setattr(stock, "PAUSE", 0)
    yield w
    s.shutdown()


def jpg():
    b = io.BytesIO()
    Image.new("RGB", (330, 186), "red").save(b, "JPEG")
    return b.getvalue()


def results(*pages, **more):
    return {"batchcomplete": True, "query": {"pages": list(pages)}, **more}


@pytest.mark.parametrize("change,ok", [
    ({}, True), ({"lic": "CC0"}, True), ({"lic": "Public domain"}, True), ({"lic": "CC BY-SA 3.0 de"}, True), ({"lic": "CC BY 2.0"}, True), ({"w": 1080, "h": 1920}, True),
    ({"lic": "CC BY-NC 4.0"}, False), ({"lic": "CC BY-ND 4.0"}, False), ({"lic": "CC BY-NC-SA 4.0"}, False), ({"lic": "GFDL"}, False), ({"lic": ""}, False), ({"lic": "Fair use"}, False),
    ({"lic": "Pexels"}, False), ({"who": ""}, False), ({"who": "Unknown author"}, False), ({"restricted": "trademarked"}, False),
    ({"h": 720, "w": 1280}, False), ({"secs": 3}, False), ({"secs": 5000}, False), ({"size": 10 ** 9}, False)])
def test_what_may_be_used(lib, change, ok):
    lib.pages["lathe"] = results(page(1, **change))
    got, _ = real_commons("wood lathe")
    assert bool(got) is ok
    if ok:
        assert got[0]["channel"] == "Ann" and got[0]["title"] == "Wood lathe" and got[0]["url"].endswith("/wiki/1")


def test_a_search_goes_on_where_it_stopped(lib):
    lib.pages["lathe"] = results(page(1), **{"continue": {"gsroffset": 24, "continue": "-||"}})
    lib.pages["Videos of lathes"] = results(page(2), **{"continue": {"gcmcontinue": "file|X", "continue": "-||"}})
    assert real_commons("wood lathe")[1] == "24" and real_commons("Videos of lathes")[1] == "file|X"
    real_commons("wood lathe", "24"), real_commons("Videos of lathes", "file|X")
    assert lib.asked[2]["gsroffset"] == "24" and lib.asked[3]["gcmcontinue"] == "file|X" and lib.asked[3]["gcmtype"] == "file"
    assert {h["User-Agent"] for h in lib.headers} == {stock.AGENT}


def test_too_busy_is_not_no_results(lib):
    lib.pages["lathe"] = {"error": {"code": "cirrussearch-too-busy-error"}}
    with pytest.raises(gameplay.TryLater):
        real_commons("wood lathe")
    lib.pages["lathe"] = results(page(1))
    lib.codes = [(429, {"Retry-After": "0"})]           # asked to slow down: once more after that time
    assert len(real_commons("wood lathe")[0]) == 1
    lib.codes = [(429, {"Retry-After": "9000"})]
    with pytest.raises(gameplay.TryLater):
        real_commons("wood lathe")


def test_pexels_needs_the_key_that_was_typed_in(lib, monkeypatch):
    monkeypatch.setattr(secrets, "get", {stock.SECRET: "p" * 40}.get)
    lib.pages["slime"] = {"next_page": "x", "videos": [{"id": 7, "url": "https://www.pexels.com/video/hands-in-slime-7/", "duration": 12, "image": "https://images.pexels.com/7.jpg", "user": {"name": "Bo"},
                          "video_files": [{"file_type": "video/mp4", "width": w, "height": h, "link": f"https://videos.pexels.com/{h}.mp4", "size": 5} for w, h in ((4096, 2160), (1920, 1080), (960, 540))]}]}
    got, after = stock.pexels("slime")
    assert (got[0]["title"], got[0]["channel"], got[0]["license"], got[0]["file"], after) == ("Hands in slime", "Bo", "Pexels", "https://videos.pexels.com/1080.mp4", "2")
    assert lib.headers[-1]["Authorization"] == "p" * 40
    lib.codes = [(401, {})]
    with pytest.raises(stock.BadKey):
        stock.pexels("slime")


def part(n, secs, kind="glass", **kw):
    return {"id": f"commons:{n}", "kind": kind, "look": "", "title": f"T{n}", "channel": f"A{n}", "url": f"https://commons.wikimedia.org/wiki/{n}", "license": "CC0", "restricted": "",
            "file": f"https://upload.wikimedia.org/{n}.mp4", "bytes": 1000, "seconds": secs, "size": [1920, 1080], "thumb": "", **kw}


def test_short_videos_of_one_kind_are_joined_without_a_repeat():
    e = stock.entries([part(1, 12), part(2, 90), part(3, 12, "wood"), part(4, 12), part(4, 12), part(5, 12), part(6, 12)])
    assert [[p["id"][-1] for p in x["parts"]] for x in e] == [["2"], ["1", "4", "5"]]           # 3 and 6 wait for others of their kind
    assert all(gameplay.OURS.fullmatch(f"g-{x['id']}-000.mp4") for x in e) and len({x["id"] for x in e}) == 2
    assert sum(n for _, _, n in stock._used(e[1])) == pytest.approx(cutter.PIECE_SECONDS + 0.2)
    assert [(a, n) for _, a, n in stock._used(e[0])] == [(3.0, 60.0)] and stock._used({"parts": [part(9, 91)]})[0][1:] == (0.8, 90.0)
    assert stock.entries([part(i, 5) for i in range(20, 27)]) == []                             # seven tiny ones make no piece


def test_the_download_is_joined_in_the_shape_of_a_piece(lib, cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(cutter, "PIECE_SECONDS", 4)
    monkeypatch.setattr(gameplay, "SPARE_BYTES", 0), monkeypatch.setattr(stock, "SPARE_BYTES", 0)
    for n, colour, size, sound in ((1, "red", "640x360", True), (2, "blue", "360x640", False)):
        f = tmp_path / f"{n}.mp4"
        subprocess.run([cutter.FFMPEG(), "-v", "error", "-f", "lavfi", "-i", f"color={colour}:s={size}:r=25:d=3", *(["-f", "lavfi", "-i", "sine=d=3"] if sound else []), "-pix_fmt", "yuv420p", str(f)], check=True)
        lib.files[f"{n}.mp4"] = f.read_bytes()
    e = stock.entries([part(1, 3), part(2, 3)])[0]
    ctl = SimpleNamespace(tick=lambda *a: None, check=lambda: None)
    work = tmp_path / "work"
    work.mkdir()
    ran, real = [], stock.pu.run_encode
    monkeypatch.setattr(stock.pu, "run_encode", lambda c, build, *a, **k: ran.append(build(False)) or real(c, build, *a, **k))
    out = stock.download(cfg, ctl, e, work)
    picture, sound = (ran[0][i + 1] for i, x in enumerate(ran[0]) if x == "-filter_complex")        # in one graph the picture waits for the sound, in memory
    assert ":a:" not in picture and ":v:" not in sound
    s = {x["codec_type"]: x for x in cutter.probe(out)["streams"]}
    assert (s["video"]["width"], s["video"]["height"]) == (cutter.W, gameplay.PIECE_H) and float(s["video"]["duration"]) == pytest.approx(4.2, abs=0.1) and "audio" in s

    def colour(t):
        r = subprocess.run([cutter.FFMPEG(), "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        return "red" if r[0] > r[2] else "blue"
    assert [colour(t) for t in (0.2, 2.3, 2.9, 4.0)] == ["red", "red", "blue", "blue"]
    assert not list(work.glob("part*")) and stock.download(cfg, ctl, e, work) == out            # nothing is loaded twice
    silent = tmp_path / "silent"
    silent.mkdir()
    out = stock.download(cfg, ctl, {"id": "x", "parts": [part(2, 4)]}, silent)
    assert [x["codec_type"] for x in cutter.probe(out)["streams"]] == ["video"]                 # no sound is made up


def test_a_download_that_breaks_off_or_is_gone(lib, tmp_path):
    with pytest.raises(gameplay.GameplayError, match="removed"):
        stock._load(part(1, 5), tmp_path / "a.bin", lambda n: None)
    lib.files["1.mp4"], lib.codes = b"x", [(503, {})]
    with pytest.raises(gameplay.TryLater):
        stock._load(part(1, 5), tmp_path / "a.bin", lambda n: None)
    lib.codes = [(429, {"Retry-After": "700"})]
    with pytest.raises(stock.Slow) as e:
        stock._load(part(1, 5), tmp_path / "a.bin", lambda n: None)
    assert e.value.seconds == 700 and not (tmp_path / "a.bin").exists()


# ------------------------------------------------------------------------------ in a run of the finder
@pytest.fixture
def run(world, lib, monkeypatch):      # noqa: F811
    monkeypatch.setattr(stock, "commons", real_commons)
    monkeypatch.setattr(stock, "PICKED", (("Lathe", "Wood lathe.webm"),))
    monkeypatch.setattr(stock, "KINDS", ("glass",))
    monkeypatch.setattr(finder, "STOCK", 1)
    monkeypatch.setattr(trends, "api_key", lambda c: "")
    world.seen, world.good, world.lib = [], [[1, 9, "glass, blown"], [3, 8, "glass"], [4, 3, "glass"]], lib

    def claude(cfg, text, stop=None, image=None, raw=False):
        world.seen.append((text, image.read_bytes()))
        return {"good": world.good}
    monkeypatch.setattr(ai, "run_claude", claude)

    def download(cfg, ctl, e, work):
        world.got.append(e["id"])
        world.loaded.append([p["id"] for p in e["parts"]])
        (work / "src.mp4").write_text(json.dumps([stock.meta(e)["duration"], 1080, 1152]))
        return work / "src.mp4"
    monkeypatch.setattr(stock, "download", download)
    lib.pages["Wood lathe.webm"] = results(page(1, secs=70))
    lib.pages["glass"] = results(page(2, "Glass a", 20), page(3, "Bottle", 50), page(4, "Glass b", 16, "CC BY-SA 4.0", "Bo"), page(5, "Glass c", 20))
    lib.files.update({f"{n}.jpg": jpg() for n in range(1, 6)})
    return world


def go(w):
    finder.act(w.cfg, w.store, {"action": "now"})
    w.tick()


def test_free_videos_come_without_any_key_and_everybody_is_named(run):
    go(run)
    assert run.loaded == [["commons:1"], ["commons:2", "commons:4"]] and len(run.seen) == 1       # the picked one needs no AI for its choice
    assert "Glass a" in run.seen[0][0] and Image.open(io.BytesIO(run.seen[0][1])).size == (1800, 320)
    p = [dict(r) for r in run.store._run("SELECT s.category, s.title, s.license, s.more, COUNT(*) n FROM gameplay_pieces p JOIN gameplay_sources s ON s.id=p.source_id GROUP BY s.id ORDER BY s.title", (), "all")]
    assert [(x["category"], x["title"], x["license"], x["n"]) for x in p] == [("asmr", "Glass a", "CC BY 4.0", 1), ("asmr", "Wood lathe", "CC BY 4.0", 2)]
    states = run.states()
    assert states["commons:3"] == states["commons:5"] == "skipped" and states["commons:2"] == states["commons:4"] == "part"
    told = {}
    for i in range(3):
        d = run.cfg.data_dir / f"clip{i}"
        d.mkdir()
        got, why = gameplay.take(run.cfg, run.store, 20, d)
        assert got and not why
        told[got[0]["title"]] = gameplay.credits(json.dumps(gameplay.settle(run.store, got, "", "split", "")))
    assert '"Glass a" by Ann, https://commons.wikimedia.org/wiki/2 (CC BY 4.0, cropped)' in told["Glass a"] and '"Glass b" by Bo, https://commons.wikimedia.org/wiki/4 (CC BY-SA 4.0, cropped)' in told["Glass a"]
    go(run)                                             # known ones are not asked about and not loaded again
    assert len(run.loaded) == 2 and len(run.seen) == 1


def test_a_library_that_is_down_holds_nothing_up(run):
    run.lib.pages["glass"] = {"error": {"code": "busy"}}
    go(run)
    assert run.loaded == [["commons:1"]] and not run.view()["finder"]["busy"]


def test_a_library_that_asks_for_a_pause_gets_it(run, monkeypatch):
    real, calls = stock.download, []

    def slow(*a):
        calls.append(run.now)
        if len(calls) == 1:
            raise stock.Slow(900)
        return real(*a)
    monkeypatch.setattr(stock, "download", slow)
    go(run)
    assert len(calls) == 1 and "asked for a pause. Tries again" in run.view()["finder"]["text"]
    run.now += 899
    run.tick()
    assert len(calls) == 1
    run.now += 2
    run.tick()
    assert len(run.loaded) == 2 and {run.states()[i] for i in run.got} == {"used"}
    assert stock.Slow(5).seconds == 600 and stock.Slow(9e9).seconds == 3600


def test_the_pexels_key_is_typed_in_and_a_bad_one_is_said(run, monkeypatch):
    box = {}
    monkeypatch.setattr(secrets, "get", box.get)
    monkeypatch.setattr(secrets, "set", box.__setitem__)
    with pytest.raises(connect.ConnectError):
        connect.set_key(run.cfg, "pexels", "hello there")
    connect.set_key(run.cfg, "pexels", "p" * 56)
    ask = stock._ask

    def bad(url, params, headers=None):
        if url == stock.PEXELS:
            raise stock.BadKey("Pexels does not accept the key.")
        return ask(url, params, headers)
    monkeypatch.setattr(stock, "_ask", bad)
    go(run)
    assert run.view()["finder"]["pexels"] == {"on": True, "note": "Pexels does not accept the key."} and len(run.loaded) == 2       # the rest goes on
    connect.set_key(run.cfg, "pexels", "q" * 56)
    assert run.view()["finder"]["pexels"]["note"] == "" and "q" * 56 not in json.dumps(run.view())


def test_asmr_switched_off_asks_no_library(run):
    finder._put(run.cfg, off=["asmr"])
    go(run)
    assert not run.lib.asked and run.view()["finder"]["why"] == finder.NO_KEY


def test_only_files_looked_at_by_eye_are_known():
    name = stock.PICKED[0][1]
    assert len({t for _, t in stock.PICKED}) == len(stock.PICKED)
    mine, other = {"id": "commons:1", "title": name.rsplit(".", 1)[0]}, {"id": "commons:2", "title": "Something else"}
    assert stock.known({"parts": [mine]}) and not stock.known({"parts": [mine, other]}) and not stock.known({"parts": [{**mine, "id": "pexels:1"}]})


def test_a_long_list_of_authors_is_named_in_full():
    who = "Museum of Municipal Engineering; Sound recordist: Monika Widzicka, Photographer: Piotr Leszczynski"
    line = gameplay.credits(json.dumps({"gameplay": [{"title": "Forging", "channel": who, "url": "https://commons.wikimedia.org/wiki/File:F.webm", "license": "CC BY 3.0", "category": gameplay.CATEGORIES["asmr"]}]}))
    assert line == f'Video below: "Forging" by {who}, https://commons.wikimedia.org/wiki/File:F.webm (CC BY 3.0, cropped)'


def test_the_name_that_the_licence_asks_for_is_in_the_credit(lib):
    for asks, want in (("Sounds of Changes", "Ann; Sounds of Changes"), ("Ann", "Ann"), ("Ann, Museum", "Ann, Museum")):
        p = page(1)
        p["videoinfo"][0]["extmetadata"]["Attribution"] = {"value": asks}
        lib.pages["lathe"] = results(p)
        assert real_commons("wood lathe")[0][0]["channel"] == want
    assert "Attribution" in lib.asked[0]["viextmetadatafilter"]


def test_what_was_thrown_out_never_comes_back(lib):
    lib.pages["lathe"] = results(page(1, "Hydrophoby2"), page(2))
    assert [x["id"] for x in real_commons("wood lathe")[0]] == ["commons:2"] and not stock.NEVER & {t for _, t in stock.PICKED}
