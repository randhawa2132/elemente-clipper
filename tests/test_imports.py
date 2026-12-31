"""TikTok import (clipper/imports.py). A fake yt-dlp and generated video: nothing is downloaded, posted or asked of an AI."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading

import pytest

from clipper import accounts, ai, audience, captions, cutter, export, gameplay, imports, instagram, story, vod, watermark, youtube
from clipper.store import Store
from conftest import ROOT
from test_pace import World

VID = "7300000000000000001"
CID = "tiktok-" + VID
LINK = f"https://www.tiktok.com/@some.one/video/{VID}"
MINE = {"platform": "tiktok", "stream_key": "tiktok-some.one", "origin": "tiktok"}


def ff(*args):
    subprocess.run([cutter.FFMPEG(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], check=True)


@pytest.fixture
def store(cfg):
    return Store(cfg.db_path)


# ------------------------------------------------------------------------------ the link
@pytest.mark.parametrize("bad", [
    "https://www.tiktok.com.evil.com/@a/video/7300000000000000001", "https://evil.com/www.tiktok.com/@a/video/7300000000000000001",
    "http://www.tiktok.com/@a/video/7300000000000000001", "https://u@www.tiktok.com/@a/video/7300000000000000001",
    "https://www.tiktok.com@evil.com/@a/video/7300000000000000001", "https://www.tiktok.com:8080/@a/video/7300000000000000001",
    "https://eviltiktok.com/@a/video/7300000000000000001", "file:///etc/passwd", "--exec=x", "", "https://[::1", "https://127.0.0.1/x",
    "https://www.tiktok.com/@a", "https://www.tiktok.com/@a/photo/7300000000000000001", "https://www.tiktok.com/login"])
def test_only_tiktok_videos_are_accepted(bad, monkeypatch):
    monkeypatch.setattr(imports, "_next_hop", lambda link: pytest.fail("opened " + link))
    with pytest.raises(imports.Refused):
        imports.resolve(bad)


@pytest.mark.parametrize("vid", ["0730000000000001", "7٣٠٠٠٠٠٠", "73", "7" * 26])
def test_a_video_number_is_plain_digits(vid):
    with pytest.raises(imports.Refused):
        imports.resolve("https://www.tiktok.com/@a/video/" + vid)


def test_short_links_are_checked_at_every_step(monkeypatch):
    way = {"https://vm.tiktok.com/ZMabc/": "https://www.tiktok.com/t/ZTabc/", "https://www.tiktok.com/t/ZTabc/": LINK + "?_r=1&_t=x",
           "https://vt.tiktok.com/ZSevil/": "https://evil.com/@a/video/7300000000000000001",
           "https://vt.tiktok.com/ZShttp/": LINK.replace("https", "http"), "https://vt.tiktok.com/ZSloop/": "https://vt.tiktok.com/ZSloop/"}
    seen = []
    monkeypatch.setattr(imports, "_next_hop", lambda link: seen.append(link) or way[link])
    assert imports.resolve("vm.tiktok.com/ZMabc/") == ("some.one", VID)
    for name in ("ZSevil", "ZShttp", "ZSloop"):
        with pytest.raises(imports.Refused):
            imports.resolve(f"https://vt.tiktok.com/{name}/")
    assert seen.count("https://vt.tiktok.com/ZSloop/") == imports.HOPS


def test_the_next_step_is_read_but_not_followed():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    asked = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Cookie")))
            self.send_response(302 if self.path in ("/a", "/bad") else 200)
            self.send_header("Location", "/b" if self.path == "/a" else "https://[::1")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert imports._next_hop(base + "/a") == base + "/b"
        assert asked == [("/a", None)]
        with pytest.raises(imports.Refused, match="does not work"):
            imports._next_hop(base + "/c")
        with pytest.raises(imports.Refused, match="does not work"):
            imports._next_hop(base + "/bad")
    finally:
        srv.shutdown()
        srv.server_close()
    with pytest.raises(imports.Refused, match="did not answer"):
        imports._next_hop(base + "/a")


# ------------------------------------------------------------------------------ the page and the queue
def test_permission_account_and_duplicates(api):
    cfg, st = api.srv.cfg, api.srv.store

    def say(**p):
        code, body = api.post("/api/import", {"url": LINK, "permission": True, **p})
        return code, json.loads(body)
    for no in (False, "true", 1, None):
        assert say(permission=no)[0] == 400
    assert say(url="https://evil.com/")[0] == 400 and say(post=True)[0] == 400 and say(post=True, account="nobody")[0] == 400
    assert vod.list_jobs(cfg, "tiktok") == []
    code, d = say()
    assert code == 200
    code2, d2 = say()
    assert code2 == 409 and "already being imported" in d2["error"]
    jobs = json.loads(api.get("/api/vod")[1])["jobs"]
    assert [(j["id"], j["streamer"], j["url"]) for j in jobs] == [(d["id"], "@some.one", LINK)]
    assert vod.cancel(cfg, d["id"])
    st.add_clip(CID, "x", "first.mp4", "", "first", "", {}, **MINE)
    code3, d3 = say()
    assert code3 == 409 and "Up next" in d3["error"] and st.get(CID)["title"] == "first"


# ------------------------------------------------------------------------------ the job
@pytest.fixture
def tiktok(cfg, monkeypatch, tmp_path):
    """yt-dlp and the AI, as far as an import needs them. Change .info, .error or .reply; .calls are the commands."""
    class T:
        info = {"id": VID, "uploader": "real.name", "description": "my caption #fun", "duration": 5}
        error = ""
        reply = {"post": True, "score": 7, "start": 1, "end": 2, "title": "Dog opens the door", "description": "A dog opens a door.", "tags": ["dog"]}
        video = tmp_path / "their.mp4"

        @property
        def calls(self):
            f = tmp_path / "calls"
            return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    t = T()
    t.prompts = []
    fake = tmp_path / "yt-dlp"
    fake.write_text(f"""#!{sys.executable}
import json, shutil, sys
a, d = sys.argv[1:], {str(tmp_path)!r}
open(d + "/calls", "a").write(json.dumps(a) + "\\n")
err = open(d + "/err").read()
if err: sys.exit(err)
if "-J" in a: print(open(d + "/info").read())
else: shutil.copy({str(t.video)!r}, a[a.index("-o") + 1])
""")
    fake.chmod(0o755)
    monkeypatch.setattr(imports, "find_bin", lambda n: str(fake))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=5", "-f", "lavfi", "-i", "sine=f=440:d=5", "-shortest", "-preset", "ultrafast", t.video)
    piece = tmp_path / "g.mp4"
    ff("-f", "lavfi", "-i", "color=c=blue:s=1080x1152:r=30:d=8", "-f", "lavfi", "-i", "sine=f=900:d=8", "-shortest", "-preset", "ultrafast", piece)
    monkeypatch.setattr(gameplay, "take", lambda *a: ([{"file": piece, "id": "g", "source_id": "s", "category": "gta", "position": "middle", "at": 0.5, "from": 0.0,
                                                        "title": "", "channel": "", "url": "", "license": ""}], ""))
    monkeypatch.setattr(ai, "run_claude", lambda c, prompt, image=None: t.prompts.append(prompt) or dict(t.reply))
    monkeypatch.setattr(cutter.brainmod, "analyse_window", lambda *a, **k: None)
    monkeypatch.setattr(cutter.caps, "transcribe",
                        lambda *a, info=None, **k: info.update(lang="en") or [("look", 0.5, 1.0), ("at", 1.0, 1.2), ("the", 1.2, 1.4), ("dog", 1.4, 1.9)])
    monkeypatch.setattr(cutter, "find_facecam", lambda cfg, ctx, src, at, work, no_ai: None if no_ai else pytest.fail("asked the AI for a webcam"))

    def go(store, **kw):
        (tmp_path / "err").write_text(t.error)
        (tmp_path / "info").write_text(json.dumps(t.info))
        imports.submit(cfg, store, LINK, True, **kw)
        return vod.run_job(cfg, store, vod._claim_next(cfg))
    t.go = go
    return t


@pytest.mark.slow
def test_a_video_becomes_one_clip(cfg, store, tiktok, monkeypatch):
    tiktok.reply = {**tiktok.reply, "score": 2}
    first, real = [], store.add_clip
    monkeypatch.setattr(store, "add_clip", lambda *a, **k: real(*a, **k) or first.append(store.get(a[0])))
    j = tiktok.go(store)
    assert (j["status"], j["error"], j["clips_made"], j["clip_ids"], j["streamer"]) == ("done", None, 1, [CID], "@real.name")
    c = store.get(CID)
    d = json.loads(c["ai_json"])
    assert [r["origin"] for r in first] == ["tiktok"] and first[0]["auto_post"] is None, "the first write must mark it as an import"
    assert c["status"] == "pending" and abs(c["duration"] - 5) < 0.2, "the whole video, also with a low score"
    assert (d["layout"], d["top"], d["cap_y"]) == ("split", 0.5, 960)
    assert d["import"]["handle"] == "real.name" and d["import"]["permission"] is True and d["import"]["url"].endswith(f"@real.name/video/{VID}")
    assert "Credit: real.name on TikTok" in c["description"] and "Streamer:" not in c["description"]
    p = tiktok.prompts[0]
    assert "All of it is used" in p and "Pick the single best" not in p and "my caption" in p
    assert store.edit_text(c["id"], "New", "No credit") and store.get(CID)["description"] == "No credit"
    assert not list((cfg.data_dir / "vods" / j["id"]).glob("src*"))
    for call in tiktok.calls:
        assert "--cookies" not in call and {"--ignore-config", "--no-cookies", "--no-cookies-from-browser"} <= set(call) and call[-2] == "--"
    # the creator's name is in the picture, top left
    from PIL import Image
    shot = cfg.data_dir / "x.png"
    ff("-ss", "2", "-i", c["path"], "-frames:v", "1", shot)
    im = Image.open(shot).convert("RGB")
    assert im.size == (1080, 1920) and sum(min(p) > 190 for p in im.crop((48, 150, 300, 215)).getdata()) > 300


@pytest.mark.parametrize("when", ["ai", "render"])
def test_cancel_while_the_clip_is_made_leaves_nothing(cfg, store, tiktok, monkeypatch, when):
    where, name = (ai, "run_claude") if when == "ai" else (cutter, "render")
    real = getattr(where, name)

    def slow(*a, **k):
        out = real(*a, **k)
        assert vod.cancel(cfg, vod.list_jobs(cfg, "tiktok")[0]["id"])
        return out
    monkeypatch.setattr(where, name, slow)
    j = tiktok.go(store)
    assert j["status"] == "cancelled" and store.get(CID) is None and not (cfg.clips_dir / CID).exists()


def killed(store, tiktok, monkeypatch, where):
    """The import runs in a process of its own, which is killed (no clean-up at all) in the middle of `where`."""
    def die(*a, **k):
        for f in ([a[3] / "src.mp4.part"] if where == "download" else [a[3], a[4]]):
            f.write_bytes(b"half")
        os.kill(os.getpid(), signal.SIGKILL)
    pid = os.fork()
    if not pid:
        try:
            imports._look = lambda *a: ((540, 960), [], [])         # the face model does not live on in a fork
            setattr(*((imports, "_download", die) if where == "download" else (cutter, "render", die)))
            tiktok.go(store)
        finally:
            os._exit(1)
    assert os.waitpid(pid, 0)[1] == signal.SIGKILL
    (job,) = vod.list_jobs(vod_cfg(store), "tiktok")
    assert job["status"] not in vod.FINISHED and store.get(CID) is None
    return job


def vod_cfg(store):
    from clipper import config as C
    return C.load(str(ROOT / "config.example.toml"))


def left(cfg):
    return sorted(str(f.relative_to(cfg.data_dir)) for d in ("clips", "vods") for f in (cfg.data_dir / d).rglob("*") if f.is_file())


@pytest.mark.parametrize("where", ["download", "render"])
def test_killed_in_the_middle_it_starts_again_and_makes_one_clip(cfg, store, tiktok, monkeypatch, where):
    job = killed(store, tiktok, monkeypatch, where)
    assert any("half" == (cfg.data_dir / f).read_text(errors="replace") for f in left(cfg)), "the kill left something"
    assert vod.recover(cfg) == 1
    j = vod.run_job(cfg, store, vod._claim_next(cfg))
    assert (j["id"], j["status"], j["clips_made"]) == (job["id"], "done", 1) and store.get(CID)["status"] == "pending"
    assert [r["id"] for r in store.list()] == [CID] and not [f for f in left(cfg) if "src" in f or "work" in f or "part" in f.rpartition("/")[2]]


@pytest.mark.parametrize("where", ["download", "render"])
def test_killed_and_then_cancelled_nothing_is_left(cfg, store, tiktok, monkeypatch, where):
    job = killed(store, tiktok, monkeypatch, where)
    vod.recover(cfg)
    assert vod.cancel(cfg, job["id"]) and left(cfg) == [] and store.list() == []


# ------------------------------------------------------------------------------ what of the picture is shown
def test_text_is_found_in_both_scripts_and_a_plain_picture_has_none(tmp_path):
    import numpy as np
    from PIL import Image
    for words, px in (("Boss: You are fired", 48), ("WAIT FOR IT", 110), ("ये क्या है भाई", 90)):
        png = captions.render_png(words, captions.load_font("bold", px), captions.WHITE, tmp_path / "t.png")
        im, t = Image.new("RGB", (720, 1280), (120, 140, 90)), Image.open(png)
        im.paste(t, (20, 1000), t)
        rows = imports.text_lines(np.asarray(im))
        assert rows and all(1000 / 1280 - 0.02 < y0 and y1 < (1000 + t.height) / 1280 + 0.02 for _x, y0, _X, y1 in rows), words
    x, y = np.meshgrid(np.arange(720), np.arange(1280))
    waves = (128 + 100 * np.sin(x / 40) * np.cos(y / 55)).astype(np.uint8)
    assert imports.text_lines(np.dstack([waves] * 3)) == []


T, F = (0.1, 0.10, 0.9, 0.14), (0.4, 0.30, 0.6, 0.45)
LOW = (0.2, 0.83, 0.8, 0.86)


@pytest.mark.parametrize("size, texts, faces, want", [
    ((1080, 1920), [T, LOW], [], None),                                     # title and captions: the user's example
    ((1080, 1920), [LOW], [F], None),
    ((1080, 1920), [], [F], [0.5, 0.375, 0, 0]),                            # cut around the face
    ((1080, 1920), [], [(0.4, 0.02, 0.6, 0.12)], [0.5, 0.25, 0, 0]),        # not over the edge
    ((1080, 1920), [(0.1, 0.55, 0.9, 0.7)], [F], [0.5, 0.46, 0, 0]),        # moved, so that the text is in it too
    ((1080, 1920), [], [], [0.5, 0.4, 0, 0]),
    ((1920, 1080), [], [(0.1, 0.3, 0.2, 0.5)], [0.3164, 0.5, 0, 0]),
    ((1920, 1080), [(0.05, 0.9, 0.95, 0.95)], [], None)])
def test_nothing_that_is_read_or_looks_at_us_is_cut_off(size, texts, faces, want):
    assert imports.crop_for(size, [texts] * 5, [faces] * 5) == want
    assert imports.crop_for(size, [texts, *[[]] * 4], [[]] * 5) is not None, "seen once can be a mistake"


def test_a_video_with_captions_of_its_own_gets_no_second_ones():
    title = (0.1, 0.10, 0.9, 0.14)
    said = [[title, (0.5 - w, 0.80, 0.5 + w, 0.83)] for w in (.1, .2, .35, .15, .3, .25, .12, .4, .22, .33)]
    assert imports.has_captions(said) and imports.has_captions([*said, [title], [title], []])
    narrow = lambda most: [[(0.5 - most * k / 20, 0.38, 0.5 + most * k / 20, 0.4)] for k in range(4, 11)]      # noqa: E731
    assert imports.has_captions(narrow(0.36)) and not imports.has_captions(narrow(0.26)), "Hindi captions, the bars of a game"
    assert not imports.has_captions([[title]] * 10) and not imports.has_captions([])
    assert not imports.has_captions([[(0.05, 0.9, 0.05 + w, 0.93)] for w in (.1, .2, .3, .15, .25, .12)]), "a bar of a game in the corner"


@pytest.mark.slow
@pytest.mark.parametrize("words", [True, False])
def test_a_video_whose_title_would_be_cut_off_fills_the_screen(cfg, store, tiktok, tmp_path, words):
    from PIL import Image
    title = captions.render_png("Boss: You are fired", captions.load_font("bold", 40), captions.WHITE, tmp_path / "t.png")
    ff("-f", "lavfi", "-i", "color=c=0x406080:s=540x960:r=30:d=5", "-f", "lavfi", "-i", "sine=f=440:d=5", "-i", title, "-filter_complex",
       "[0:v]drawbox=x=0:y=0:w=540:h=50:c=red:t=fill,drawbox=x=0:y=910:w=540:h=50:c=lime:t=fill[a];[2:v]split[t][c];[a][t]overlay=40:80" + ("" if words else ":enable=0") + "[b];[b][c]overlay=40:800" + ("" if words else ":enable=0"),
       "-shortest", "-preset", "ultrafast", tiktok.video)
    assert tiktok.go(store)["status"] == "done"
    c = store.get(CID)
    ff("-ss", "3", "-i", c["path"], "-frames:v", "1", tmp_path / "o.png")
    im = Image.open(tmp_path / "o.png").convert("RGB")
    (r1, g1, _), (r2, g2, _) = im.getpixel((540, 12)), im.getpixel((700, 1890))
    assert ((r1 > 200 and g1 < 60), (g2 > 200 and r2 < 60)) == (words, words), "both ends of the video are in the clip"
    d = json.loads(c["ai_json"])
    assert d["check"]["why"] == "" and (d["layout"], d["top"]) == (("crop", 1.0) if words else ("split", 0.5))
    assert not words or d["gameplay_note"].startswith("Full screen") and im.getpixel((8, 1000))[2] > 100, "as wide as the screen"


@pytest.mark.slow
@pytest.mark.parametrize("sound", ["none", "empty"])
def test_a_video_without_sound_gets_the_sound_of_the_gameplay(cfg, store, tiktok, monkeypatch, sound):
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=5", *(["-an"] if sound == "none" else ["-f", "lavfi", "-i", "anullsrc=r=44100", "-shortest"]), "-preset", "ultrafast", tiktok.video)
    monkeypatch.setattr(cutter.caps, "transcribe", lambda *a, info=None, **k: [])
    monkeypatch.setattr(imports, "_look", lambda *a: ((540, 960), [[T, LOW]] * 5, [[]] * 5))        # has text at both ends
    assert tiktok.go(store)["status"] == "done"
    c = store.get(CID)
    assert json.loads(c["ai_json"])["layout"] == "split" and -18 < story.loudness(c["path"], 0, c["duration"]) < -11


def test_what_does_not_fit_a_tall_picture_either_is_shown_whole(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(imports, "_whole", lambda *a: "whole")
    for size, silent, want in (((1080, 1920), False, 1.0), ((1080, 1920), True, 0.5), ((1920, 1080), False, 0.5), ((1080, 1350), False, 0.5)):
        monkeypatch.setattr(imports, "_look", lambda *a: (size, [[(0.02, 0.1, 0.98, 0.14), (0.2, 0.83, 0.8, 0.86)]] * 5, [[]] * 5))
        src, _p, _o, top = imports.shown(cfg, tmp_path / "v.mp4", 5, tmp_path, silent)
        assert top == want and (src == "whole") == (want == 0.5), size


# ------------------------------------------------------------------------------ the watermark of any clip (watermark.py)
@pytest.mark.parametrize("sound", [5.55, None])
def test_a_clip_whose_sound_is_a_little_longer_gets_its_watermark(cfg, tmp_path, sound):
    src, out = tmp_path / "clip.mp4", tmp_path / "wm" / "w.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=5", *(["-f", "lavfi", "-i", f"sine=f=440:d={sound}"] if sound else []), "-preset", "ultrafast", src)
    was = cutter._lengths(src)
    assert not sound or was["audio"] - was["video"] > 0.5
    now = cutter._lengths(watermark.apply(cfg, src, "@me", out))
    assert now.keys() == was.keys() and all(abs(now[k] - was[k]) < 0.1 for k in was)


def test_a_watermark_copy_that_ends_early_is_still_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cutter, "_lengths", lambda p: {"video": 5.0, "audio": 3.0})
    assert watermark._changed(tmp_path, {"video": 5.0, "audio": 5.0}) == "the sound is 3.0 s long, not 5.0"
    assert watermark._changed(tmp_path, {"video": 5.0, "audio": 3.2}) == ""


def test_a_failed_import_leaves_no_files(cfg, store, tiktok, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("ffmpeg failed")
    monkeypatch.setattr(cutter, "render", broken)
    assert tiktok.go(store)["status"] == "failed" and store.get(CID) is None and not (cfg.clips_dir / CID).exists()


def test_the_clip_stays_a_short(cfg, store, tiktok, monkeypatch):
    got = []
    monkeypatch.setattr(imports, "_download", lambda *a: (tiktok.video, 180.9))
    monkeypatch.setattr(imports, "shown", lambda cfg, src, *a: (src, [0.5, 0.4, 0.0, 0.0], False, 0.5))      # their.mp4 is really 5 s long
    monkeypatch.setattr(cutter, "analyse_and_render", lambda cfg, store, cid, ctx, src, off, seconds, **k: got.append(seconds) or {"status": "pending"})
    tiktok.go(store)
    assert got == [179.5]


@pytest.mark.parametrize("name", ["real.name", "live.tv", "follow.com", "watch.live.gg"])
@pytest.mark.parametrize("line", ["", "me when the dog opens the door"])
def test_the_creator_is_named_everywhere(cfg, name, line):
    credit = f"Credit: {name} on TikTok"
    c = {"id": CID, "title": "Dog opens the door", "channel": "tiktok-x", "description": f"{'A dog. ' * 400}\n\n{credit}\n\n#dog",
         "ai_json": json.dumps({"import": {"handle": name}, "social_caption": line,
                                "gameplay": [{"url": "https://www.youtube.com/watch?v=abcdefghijk", "title": "Run", "channel": "live.tv", "license": ""}]})}
    assert credit in youtube.build_body(cfg, c)["snippet"]["description"].split("\n")
    for text in (export.social_caption(c, cfg), instagram.build_caption(c, cfg)):
        lines = text.split("\n")
        assert lines.count(credit) == 1 and any(ln.startswith("Gameplay: ") and "live.tv" in ln for ln in lines) and len(text) <= 2200
        assert lines.index(credit) < next(i for i, ln in enumerate(lines) if ln.startswith("#"))
    c["description"] = credit
    assert export.social_caption(c, cfg).count(credit) == 1


@pytest.mark.slow
def test_a_no_from_the_ai_only_asks_for_a_look(cfg, store, tiktok):
    tiktok.reply = {**tiktok.reply, "post": False}
    tiktok.go(store)
    c = store.get(CID)
    assert c["status"] == "pending" and youtube.clip_flags(c)["sensitive"]


@pytest.mark.parametrize("error, info, said", [
    ("ERROR: You do not have permission to view this post. Log into an account that has access", {}, "private"),
    ("ERROR: Your IP address is blocked from accessing this post", {}, "deleted"),
    ("ERROR: Video not available, status code 10204", {}, "removed"),
    ("ERROR: This post may not be comfortable for some audiences. Log in for access", {}, "signed-in"),
    ("ERROR: Requested format is not available", {}, "photo"),
    ("ERROR: This video is private", {}, "private"), ("ERROR: This post was removed by its author", {}, "removed"),
    ("ERROR: [TikTok] 7300429403404000001: Something new", {}, "download failed"),
    ("Extracting URL: https://www.tiktok.com/@private.login/video/7\nERROR: Something new", {}, "download failed"),
    ("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests", {}, "few hours"),
    ("", {"duration": 181}, "too long"), ("", {"duration": 2}, "too short"), ("", {"id": "1"}, "one TikTok video"), ("", {"uploader": None}, "who made")])
def test_refusals_are_in_plain_words(cfg, store, tiktok, error, info, said):
    tiktok.error, tiktok.info = error, {**tiktok.info, **info}
    j = tiktok.go(store)
    assert j["status"] == "failed" and said in j["error"] and "http" not in j["error"] and store.list() == []
    assert len(tiktok.calls) == 1, "refused before the download"


def test_too_big_or_too_long_after_the_download(cfg, store, tiktok, monkeypatch):
    tiktok.info = {k: v for k, v in tiktok.info.items() if k != "duration"}
    monkeypatch.setattr(imports, "MAX_BYTES", 1000)
    assert "too big" in tiktok.go(store)["error"]
    monkeypatch.setattr(imports, "MAX_BYTES", 10**8)
    monkeypatch.setattr(imports, "MAX_S", 3)
    assert "too long" in tiktok.go(store)["error"] and store.list() == []
    assert not list((cfg.data_dir / "vods").glob("*/src*"))


def test_the_second_of_two_jobs_leaves_the_first_clip(cfg, store, tiktok):
    imports.submit(cfg, store, LINK, True)
    store.add_clip(CID, "x", "first.mp4", "", "first", "", {}, **MINE)
    j = vod.run_job(cfg, store, vod._claim_next(cfg))
    assert j["status"] == "failed" and "already imported" in j["error"] and store.get(CID)["title"] == "first" and not tiktok.calls


def test_a_restart_after_the_clip_was_stored_is_not_a_duplicate(cfg, store, tiktok):
    jid = imports.submit(cfg, store, LINK, True)
    store.add_clip(CID, "x", "first.mp4", "", "first", "", {}, vod_job=jid, **MINE)
    j = vod.run_job(cfg, store, vod._claim_next(cfg))
    assert (j["status"], j["clips_made"]) == ("done", 1) and not tiktok.calls


# ------------------------------------------------------------------------------ posting
def imported(w, account=None, score=2.0, **kw):
    id = w.clip(key="tiktok-some.one", score=score, origin="tiktok", **kw)
    if account:
        w.store._run("UPDATE clips SET auto_post=? WHERE id=?", (account, id))
    return id


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_an_import_is_never_posted_by_itself_without_the_option(cfg, monkeypatch, mode):
    w = World(cfg, monkeypatch, mode=mode)
    imported(w, score=10)
    imported(w, account="yt-other", score=10)
    w.run(1)
    assert w.sent == []


def test_post_when_ready_on_manual_sends_only_that_clip(cfg, monkeypatch):
    w = World(cfg, monkeypatch, mode="manual")
    w.clip(score=9)
    assert "on Manual, so nothing" in w.pace()["why"]
    a, b = imported(w, "yt-a"), imported(w, "yt-a")
    imported(w, "yt-a", sensitive=True)
    imported(w, "yt-a", source="heuristic")
    p = w.pace()
    assert p["ready"] == 2 and "only your imports" in p["why"] and p["at"] and not p["user"]
    w.run(1)
    assert sorted(i for _, i in w.sent) == sorted([a, b])
    assert w.sent[1][0] - w.sent[0][0] >= accounts.get(cfg, "yt-a")["limits"]["min_gap_min"] * 60


def test_post_when_ready_waits_for_quiet_hours_and_the_daily_number(cfg, monkeypatch):
    was, hours = audience.current, ["00:00-23:59"]                         # the hours come from the viewers
    monkeypatch.setattr(audience, "current", lambda *a, **k: {**was(*a, **k), "quiet": hours[0]})
    w = World(cfg, monkeypatch, mode="manual", posts_per_day=2, ramp=[])
    for _ in range(4):
        imported(w, "yt-a")
    w.run(0.3)
    assert w.sent == []
    hours[0] = "02:00-02:00"
    w.run(0.9)
    assert len(w.sent) == 2


def test_reject_and_switching_off_stop_it(cfg, monkeypatch):
    w = World(cfg, monkeypatch, mode="manual")
    a = imported(w, "yt-a")
    assert w.store.edit_text(a, "t", "d") and w.store.get(a)["auto_post"] == "yt-a"
    assert w.store.reject(a) and w.store.restore(a) and w.store.get(a)["auto_post"] is None
    w.run(0.2)
    imported(w, "yt-a")
    accounts.update(cfg, "yt-a", {"enabled": False})
    w.run(0.2)
    assert w.sent == []


def test_auto_account_mixes_it_with_its_own_clips(cfg, monkeypatch):
    w = World(cfg, monkeypatch)
    ids = [w.clip(score=8), imported(w, "yt-a")]
    w.run(0.4)
    assert sorted(i for _, i in w.sent) == sorted(ids) and "tiktok" not in accounts.ORIGINS
