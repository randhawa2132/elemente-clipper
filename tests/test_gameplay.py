"""Gameplay library: links, the queue job with a fake downloader, pieces for clips, the page. The drive is a temp folder."""
from __future__ import annotations

import errno
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from clipper import cutter, gameplay, sources, storage, trends, vod
from clipper.store import Store

A, B, C_ = "aaaaaaaaaaa", "-bbbbbbbbb_", "ccccccccccc"
FAKE = """#!{py}
import json, os, shutil, sys, time
d, a = os.path.dirname(os.path.abspath(__file__)), sys.argv[1:]
open(d + "/calls", "a").write(json.dumps(a) + "\\n")
vid = a[-1].split("v=")[1]
info = json.load(open(d + "/info.json"))
if "error" in info:
    sys.exit(info["error"])
if "-J" in a:
    print(json.dumps(dict(dict(id=vid, title="Run " + vid, channel="Maker", channel_id="UC1", duration=62, width=720, height=1280,
                               license="Creative Commons Attribution license (reuse allowed)"), **info)))
elif info.get("hang"):
    open(a[a.index("-o") + 1] + ".part", "w").write("x")
    time.sleep(60)
elif info.get("too_big"):
    print("[download] File is larger than max-filesize (9 bytes > 1 bytes). Aborting.")
else:
    shutil.copy(d + "/" + info.get("file", "tall.mp4"), a[a.index("-o") + 1])
"""


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], check=True)


def until(ready, seconds=60):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "it did not start"
        time.sleep(0.05)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """tall: 62 s portrait, top red, middle green, bottom blue. wide: 31 s. turned: portrait stored lying down."""
    d = tmp_path_factory.mktemp("yt")
    bars = "color=red:s=720x426:r=10:d={0}[a];color=lime:s=720x428:r=10:d={0}[b];color=blue:s=720x426:r=10:d={0}[c];[a][b][c]vstack=3"
    ff("-f", "lavfi", "-i", bars.format(62), "-f", "lavfi", "-i", "sine=f=900:d=62,volume=0.1", "-shortest", d / "tall.mp4")
    ff("-f", "lavfi", "-i", "testsrc=s=1280x720:r=10:d=31", d / "wide.mp4")
    ff("-display_rotation", 90, "-i", d / "wide.mp4", "-c", "copy", d / "turned.mp4")
    exe = d / "yt-dlp"
    exe.write_text(FAKE.format(py=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return d


@pytest.fixture
def yt(media, monkeypatch):
    (media / "calls").unlink(missing_ok=True)
    real = gameplay.find_bin
    monkeypatch.setattr(gameplay, "find_bin", lambda n: str(media / "yt-dlp") if n == "yt-dlp" else real(n))
    s = SimpleNamespace(set=lambda **k: (media / "info.json").write_text(json.dumps(k)),
                        calls=lambda: [json.loads(x) for x in (media / "calls").read_text().splitlines()] if (media / "calls").exists() else [])
    s.set()
    return s


@pytest.fixture
def stick(cfg, tmp_path, monkeypatch):
    mount = tmp_path / "stick"
    mount.mkdir()
    s = SimpleNamespace(on=True, free=500e9, dir=mount / "clipper" / "gameplay")
    cfg.storage.usb_mount = str(mount)
    monkeypatch.setattr(gameplay, "_stuck", [])
    real = cutter.damaged
    monkeypatch.setattr(cutter, "damaged", lambda f: real(f) if f.stat().st_size > 1000 else "")       # most tests use made-up files of a few bytes
    monkeypatch.setattr(storage, "_is_mount", lambda fd, m: s.on)
    monkeypatch.setattr(storage.os, "fstatvfs", lambda fd: SimpleNamespace(f_bavail=int(s.free), f_frsize=1, f_blocks=int(1e12), f_flag=0))
    return s


@pytest.fixture
def store(cfg):
    return Store(cfg.db_path)


@pytest.fixture
def quick(monkeypatch):
    """Cutting without ffmpeg, for the tests about the steps around it."""
    monkeypatch.setattr(gameplay, "_cut", lambda cfg, ctl, src, n, h, a, out, *k: bool(out.write_bytes(b"piece%d" % n * 50)))
    monkeypatch.setattr(gameplay, "_picture", lambda *a: None)


def url(vid):
    return "https://www.youtube.com/watch?v=" + vid


def go(cfg, store, stop=None):
    jid = vod._claim_next(cfg)
    return vod.run_job(cfg, store, jid, stop) if jid else None


def add(cfg, store, vid=A, cat="minecraft", **kw):
    r = gameplay.submit(cfg, store, [url(vid)], cat, **kw)
    assert not r["refused"], r
    return r["added"][0]


def fill(cfg, store, stick, **sources_):
    """{video id with 11 letters: (category, number of pieces)} straight into the library."""
    stick.dir.mkdir(parents=True, exist_ok=True)
    for name, (cat, count) in sources_.items():
        vid = name.ljust(11, "x")
        store._run("INSERT INTO gameplay_sources(id,url,title,channel,license,category,done,height) VALUES(?,?,?,?,?,?,1,1920)",
                   (vid, url(vid), "T " + name, "Ch", "CC", cat))
        for n in range(count):
            (stick.dir / f"g-{vid}-{n:03d}.mp4").write_bytes(b"x" * 100)
            store._run("INSERT INTO gameplay_pieces(id,source_id,n,bytes) VALUES(?,?,?,100)", (f"g-{vid}-{n:03d}", vid, n))


def uses(store):
    return {r["id"]: r["uses"] for r in store._run("SELECT id, uses FROM gameplay_pieces", (), "all")}


# ------------------------------------------------------------------------------ the encoder
@pytest.mark.parametrize("card_works", [True, False])
def test_pieces_are_encoded_like_the_clips(cfg, tmp_path, monkeypatch, card_works):
    from clipper import platform_utils as pu
    ran, out = [], tmp_path / "p.mp4"
    monkeypatch.setattr(pu, "hw_codec", lambda c: "h264_nvenc")
    monkeypatch.setattr(pu, "run_ffmpeg", lambda cmd, *a, **k: ran.append(cmd) or subprocess.CompletedProcess(cmd, int("h264_nvenc" in cmd and not card_works), "", "" if card_works or "libx264" in cmd else "no card"))
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": k, "duration": "30"} for k in ("video", "audio")]})
    assert gameplay._cut(cfg, SimpleNamespace(check=lambda: None), tmp_path / "wide.mp4", 1, 1152, True, out)
    assert [next(x for x in c if x in ("h264_nvenc", "libx264")) for c in ran] == ["h264_nvenc"] + ["libx264"] * (not card_works)
    for c in ran:
        last = lambda k: c[len(c) - c[::-1].index(k)]      # noqa: E731,B023  (ffmpeg takes the last one)
        assert "setsar=1,format=yuv420p" in last("-vf") and last("-maxrate") == "7M" and last("-t") == "30"      # 30 s must fit in one block of the drive
        assert "libx264" not in c or last("-crf") == "23"


def test_a_part_is_downloaded_with_yt_dlp_sections(cfg, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(vod, "_run", lambda cmd, *a, **k: ran.append(cmd) or (tmp_path / "src.mp4").write_text("x") and 0)
    monkeypatch.setattr(gameplay, "find_bin", lambda n: n)
    gameplay._download(cfg, None, A, {"bytes": 1, "part": [1, 20]}, tmp_path)
    c = ran[0]
    assert c[c.index("--download-sections") + 1] == "*30-635" and "-http_proxy" in c[c.index("--downloader-args") + 1] and "--force-keyframes-at-cuts" not in c


def test_endless_hashtags_do_not_push_the_credit_out():
    ai = json.dumps({"gameplay": [{"id": "g", "title": "T", "channel": "Bob", "url": url(A), "license": "CC"}]})
    for text in ("#abc " * 1500, "#1 " + "reason to watch " * 600, "#" + "a" * 6000, "Hello\n" + "#abc " * 1500):
        out = gameplay.add_credits(text, ai, 5000, lambda s: len(s.encode()))
        assert "by Bob" in out and len(out.encode()) <= 5000


# ------------------------------------------------------------------------------ links
@pytest.mark.parametrize("link", [url(A), "youtu.be/" + A, "https://m.youtube.com/watch?v=" + A + "&t=9s", "https://youtube.com/shorts/" + A,
                                  "https://www.youtube.com/live/" + A, url(A) + "&list=PL123"])
def test_good_links(link):
    assert gameplay.parse_link(link) == A


@pytest.mark.parametrize("link", [
    "", "https://evilyoutube.com/watch?v=" + A, "https://youtube.com.evil.com/watch?v=" + A, "https://youtube.com@evil.com/watch?v=" + A,
    "https://user@youtube.com/watch?v=" + A, "https://youtube.com:8080/watch?v=" + A, "file:///etc/passwd", "http://127.0.0.1/watch?v=" + A,
    "http://localhost:8765/watch?v=" + A, "https://youtube.com/playlist?list=PL1", "https://youtube.com/@someone", "https://youtu.be/short",
    "https://vimeo.com/123", "ftp://youtube.com/watch?v=" + A, "--exec=id", "http://[youtube.com/watch?v=" + A, "https://youtube.com/watch?v=" + A + "/../x"])
def test_bad_links(link):
    with pytest.raises(ValueError):
        gameplay.parse_link(link)


def test_submit_answers_per_link(cfg, store, stick):
    r = gameplay.submit(cfg, store, [url(A), "https://youtu.be/" + A, "https://example.com/x", url(B)], "asmr")
    assert len(r["added"]) == 2 and [x["reason"] for x in r["refused"]] == ["This video is already being added.", "This is not a YouTube link."]
    for links, cat in (([], "asmr"), ([url(A)], "nope"), ([url(f"{i:011d}") for i in range(11)], "asmr"), ([" ", ""], ""), (["hello"], "nope")):
        with pytest.raises(gameplay.GameplayError):
            gameplay.submit(cfg, store, links, cat)
    with pytest.raises(gameplay.GameplayError, match="Paste at least one"):         # an empty form asks for a link, not for a category
        gameplay.submit(cfg, store, [""], "")
    stick.on = False
    with pytest.raises(gameplay.GameplayError, match="not connected"):
        gameplay.submit(cfg, store, [url(C_)], "asmr")


@pytest.mark.parametrize("text,links", [
    (f"Watch this: {url(A)}.", [url(A)]), (f"{url(A)},{url(B)}, {url(A)}", [url(A), url(B)]), (f"<{url(A)}>\r\n(youtu.be/{C_})", [url(A), "youtu.be/" + C_]),
    ("just words", ["just words"]), (" \n ", []), ("file:///etc/passwd", ["file:///etc/passwd"])])
def test_links_are_found_in_text(text, links):
    assert gameplay._links(text) == links


def test_same_link_from_two_processes(cfg, store, stick):
    got = []
    ts = [threading.Thread(target=lambda: got.append(gameplay.submit(cfg, Store(cfg.db_path), [url(A)], "asmr"))) for _ in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert sum(len(g["added"]) for g in got) == 1 and len(vod.list_jobs(cfg, "gameplay")) == 1


# ------------------------------------------------------------------------------ the job, with real pieces
def test_portrait_link_to_stored_pieces(cfg, store, stick, yt, tmp_path, monkeypatch):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text(".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret\n")
    monkeypatch.setenv("CLIPPER_YT_COOKIES", str(cookies))
    assert "--cookies" in sources.yt_ytdlp_args()                 # the user's own past streams still get them
    jid = add(cfg, store)
    j = go(cfg, store)
    assert (j["status"], j["error"], j["stage"]) == ("done", None, "Done: 2 pieces")
    assert not (cfg.data_dir / "vods" / jid).exists()
    for c in yt.calls():
        assert "--cookies" not in c and str(cookies) not in c and {"--no-cookies", "--ignore-config", "-4", "--no-playlist"} <= set(c)
    f = sorted(stick.dir.iterdir())
    assert [x.name for x in f] == [f"g-{A}-000.mp4", f"g-{A}-001.mp4"]
    v = {s["codec_type"]: s for s in cutter.probe(f[0])["streams"]}
    assert (v["video"]["width"], v["video"]["height"]) == (1080, 1920) and abs(float(v["video"]["duration"]) - 30) < 0.1
    loud = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(f[0]), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    assert -15.5 < float(re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", loud, re.M)[-1]) < -12.5
    d = gameplay.view(cfg, store)
    s = d["sources"][0]
    assert (d["left"], s["left"], s["used"], s["portrait"], s["position"], s["category"]) == (2, 2, 0, True, "middle", "Minecraft")
    assert s["license"].startswith("Creative Commons") and not s["permission"] and gameplay.picture(cfg, A).stat().st_size > 500
    r = gameplay.submit(cfg, store, [url(A)], "asmr")
    assert r["refused"][0]["reason"] == "This video is already in your library."


@pytest.mark.parametrize("order", ["silent first", "silent last", "only silent"])
def test_a_piece_without_sound_leaves_the_streamer_alone(cfg, tmp_path, monkeypatch, order):
    """The streamer is a 1000 Hz tone, the game 200 Hz. In every tenth of a second the tone is as loud as without any gameplay."""
    import numpy as np
    monkeypatch.setattr(cutter, "PIECE_SECONDS", 3)
    ff("-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=4", "-f", "lavfi", "-i", "sine=200:d=4", "-preset", "ultrafast", tmp_path / "game.mp4")
    for name, sound in (("silent", False), ("loud", True)):
        assert gameplay._cut(cfg, SimpleNamespace(check=lambda: None), tmp_path / "game.mp4", 0, 1152, sound, tmp_path / f"{name}.mp4")
    ff("-f", "lavfi", "-i", "color=gray:s=640x360:r=30:d=7", "-f", "lavfi", "-i", "sine=1000:d=7", tmp_path / "s.mp4")
    use = {"silent first": ["silent", "loud"], "silent last": ["loud", "silent"], "only silent": ["silent", "silent"]}[order]

    def levels(pieces, hz):
        out = tmp_path / "out.mp4"
        r = cutter.render(tmp_path / "s.mp4", 0.5, 5.8, out, tmp_path / "t.jpg", tmp_path / "w", cfg, [], pieces=pieces)
        assert r["layout"] == ("split" if pieces else r["layout"]) and not cutter.length_problem(out, 5.8, True)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
        x = np.frombuffer(raw, np.float32)
        x = x[:len(x) // 1600 * 1600].reshape(-1, 1600)[:57]
        tone = lambda f: 20 * np.log10(np.abs((x * np.exp(-2j * np.pi * f * np.arange(1600) / 16000)).mean(1)) + 1e-6)      # noqa: E731
        return tone(1000), tone(hz)
    alone, _ = levels([], 200)
    voice, game = levels([tmp_path / f"{u}.mp4" for u in use], 200)
    assert len(voice) == 57 and np.abs(voice - alone).max() < 0.5
    for u, part in zip(use, (game[2:28], game[32:56])):
        assert (part.min() > -50) if u == "loud" else (part.max() < -70), part


def test_the_chosen_part_of_a_portrait_piece_is_shown(cfg, store, stick, yt, tmp_path, media):
    add(cfg, store)
    go(cfg, store)
    ff("-f", "lavfi", "-i", "color=white:s=1280x720:r=30:d=2", tmp_path / "s.mp4")
    seen = {}
    for pos in ("upper", "middle", "lower"):
        gameplay.set_position(store, A, pos)
        pieces, why = gameplay.take(cfg, store, 2, tmp_path)
        assert why == ""
        out = tmp_path / f"{pos}.mp4"
        r = cutter.render(tmp_path / "s.mp4", 0, 2, out, tmp_path / "t.jpg", tmp_path / "w", cfg, [], pieces=[p["file"] for p in pieces],
                          crops=[gameplay.POSITIONS[p["position"]] for p in pieces])
        assert r["layout"] == "split" and r["note"] == ""
        px = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(out), "-frames:v", "1", "-vf", "crop=1080:1152:0:768,scale=1:48:flags=area",
                             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        rows = [px[i:i + 3] for i in range(0, len(px), 3)]
        name = ["RGB"[max(range(3), key=lambda k: p[k])] for p in rows]
        seen[pos] = (name[1], round(name.count("G") / 48, 2), name[-2])
    # bars of 640 px each: nothing is squeezed, so the green one is always 640 of 1152 px (or what is left of it)
    assert seen["upper"][0] == "R" and seen["upper"][2] == "G" and seen["lower"][0] == "G" and seen["lower"][2] == "B"
    assert seen["middle"][0] == "R" and seen["middle"][2] == "B" and 0.52 < seen["middle"][1] < 0.6


def test_a_video_without_the_licence_asks_first(cfg, store, stick, yt):
    yt.set(width=1280, height=720, file="wide.mp4", duration=31, license=None)
    jid = add(cfg, store)
    j = go(cfg, store)
    assert j["status"] == "failed" and j["needs"] == ["permission"]
    assert not any("-o" in c for c in yt.calls()) and not gameplay.view(cfg, store)["sources"]       # nothing downloaded yet
    with pytest.raises(gameplay.GameplayError, match="Tick"):
        gameplay.retry(cfg, jid)
    gameplay.retry(cfg, jid, permission=True)
    assert go(cfg, store)["status"] == "done"
    s = gameplay.view(cfg, store)["sources"][0]
    assert s["permission"] and not s["portrait"] and s["license"] == "Standard YouTube licence"
    v = {x["codec_type"]: x for x in cutter.probe(stick.dir / f"g-{A}-000.mp4")["streams"]}
    assert (v["video"]["width"], v["video"]["height"]) == (1080, 1152) and "audio" in v             # silent source: silent track


def test_rotation_counts(cfg, store, stick, yt):
    assert gameplay._shown_size({"width": 1280, "height": 720, "side_data_list": [{"rotation": -90}]}) == (720, 1280)
    assert gameplay._shown_size({"width": 1280, "height": 720, "side_data_list": [{"rotation": 180}]}) == (1280, 720)
    yt.set(width=None, height=None, file="turned.mp4", duration=31)
    add(cfg, store)
    assert go(cfg, store)["status"] == "done" and gameplay.view(cfg, store)["sources"][0]["portrait"]
    assert cutter.probe(stick.dir / f"g-{A}-000.mp4")["streams"][0]["height"] == 1920


def test_the_file_decides_when_youtube_said_portrait(cfg, store, stick, yt):
    yt.set(file="wide.mp4", duration=31)
    add(cfg, store)
    assert go(cfg, store)["status"] == "done" and not gameplay.view(cfg, store)["sources"][0]["portrait"]


@pytest.mark.parametrize("w,h,want", [(720, 1280, 1920), (1080, 1350, 1350), (1080, 1080, 1152), (1920, 1080, 1152), (1080, 2400, 1920)])
def test_piece_height(w, h, want):
    assert gameplay._piece_height(w, h) == want


@pytest.mark.parametrize("info,words", [
    ({"license": None}, "need permission"), ({"duration": 20}, "too short"), ({"channel": None}, "owner cannot be named"), ({"duration": 3700}, "too long"), ({"filesize_approx": 4e9}, "too big"),
    ({"width": 360, "height": 640}, "not sharp"), ({"width": 2160, "height": 3840}, "larger than 1080p"), ({"is_live": True}, "live"),
    ({"live_status": "is_upcoming"}, "live"), ({"_type": "playlist"}, "one YouTube video"), ({"id": C_}, "one YouTube video"),
    ({"error": "ERROR: Private video. Sign in"}, "private"), ({"error": "Sign in to confirm you're not a bot"}, "for now"),
    ({"error": "Requested format is not available. Use --list-formats"}, "in a format"), ({"error": "Join this channel to get access to members-only content"}, "paying members"),
    ({"error": "The uploader has not made this video available in your country"}, "blocked in the server's country"),
    ({"error": "<urlopen error [Errno -3] Temporary failure in name resolution>"}, "internet connection"),
    ({"error": "webpage: Video unavailable"}, "removed"), ({"error": "boom"}, "Check that the video plays"), ({"too_big": True}, "too big")])
def test_refused_videos_say_why(cfg, store, stick, yt, quick, info, words):
    yt.set(**info)
    jid = add(cfg, store)
    j = go(cfg, store)
    assert j["status"] == "failed" and words in j["error"] and "Error" not in j["error"] and "http" not in j["error"]
    assert not stick.dir.exists() and not (cfg.data_dir / "vods" / jid).exists()


# ------------------------------------------------------------------------------ interruptions
def test_full_drive_halfway_keeps_the_pieces_and_continues(cfg, store, stick, yt, quick, monkeypatch):
    real, left = storage.put, [1]

    def put(*a):
        if not left[0]:
            raise OSError(errno.ENOSPC, "No space left on device")
        left[0] -= 1
        return real(*a)
    monkeypatch.setattr(storage, "put", put)
    jid = add(cfg, store)
    j = go(cfg, store)
    assert j["status"] == "failed" and "1 of 2 pieces are stored" in j["error"]
    assert list(uses(store)) == [f"g-{A}-000"] and len(list(stick.dir.iterdir())) == 1
    left[0] = 9
    gameplay.retry(cfg, jid)
    assert go(cfg, store)["status"] == "done" and len(uses(store)) == 2


@pytest.mark.parametrize("where", ["before_file", "before_row"])
def test_killed_while_storing_continues(cfg, store, stick, yt, quick, monkeypatch, where):
    class Killed(BaseException):
        pass
    real_put, real_row = storage.put, gameplay._add_piece

    def put(cfg_, src, sub, name):
        if where == "before_file" and name.endswith("-001.mp4"):
            (stick.dir / (name + ".part")).write_bytes(b"half")
            raise Killed
        return real_put(cfg_, src, sub, name)

    def add_piece(*a):
        if where == "before_row" and a[4][2] == 1:
            raise Killed
        return real_row(*a)
    monkeypatch.setattr(storage, "put", put)
    monkeypatch.setattr(gameplay, "_add_piece", add_piece)
    jid = add(cfg, store)
    with pytest.raises(Killed):
        go(cfg, store)
    assert list(uses(store)) == [f"g-{A}-000"]
    monkeypatch.setattr(storage, "put", real_put)
    monkeypatch.setattr(gameplay, "_add_piece", real_row)
    monkeypatch.setattr(vod, "_pid_alive", lambda pid: False)
    assert vod.recover(cfg) == 1
    assert go(cfg, store)["status"] == "done"
    assert sorted(p.name for p in stick.dir.iterdir()) == [f"g-{A}-000.mp4", f"g-{A}-001.mp4"] and len(uses(store)) == 2
    assert not (cfg.data_dir / "vods" / jid).exists()


def test_no_room_or_no_drive_is_said_before_the_download(cfg, store, stick, yt, quick):
    jid = add(cfg, store)
    stick.free = 50.01e9
    assert "no room" in go(cfg, store)["error"] and not any("-o" in c for c in yt.calls())
    gameplay.retry(cfg, jid)
    stick.on = False
    assert "not connected" in go(cfg, store)["error"]


def test_a_past_stream_goes_first_and_the_download_resumes(cfg, store, stick, yt, quick, monkeypatch):
    yt.set(hang=True)
    g = add(cfg, store)
    out = []
    t = threading.Thread(target=lambda: out.append(go(cfg, store)))
    t.start()
    until(lambda: list((cfg.data_dir / "vods").glob("*/src.mp4.part")))
    v = vod.submit(cfg, "https://www.twitch.tv/videos/123456")
    t.join(8)
    assert out and out[0]["status"] == "queued" and "Paused" in out[0]["stage"]
    assert (cfg.data_dir / "vods" / g / "src.mp4.part").exists()                 # yt-dlp can carry on from here
    monkeypatch.setattr(vod, "_pipeline", lambda *a: {"clips_made": 0, "rejected": 0})
    assert go(cfg, store)["id"] == v
    yt.set()
    assert go(cfg, store)["id"] == g and len(uses(store)) == 2


def test_queue_order_and_lists(cfg, store, stick, monkeypatch):
    g = add(cfg, store)
    v = vod.submit(cfg, "https://www.twitch.tv/videos/123456")
    assert [j["id"] for j in vod.list_jobs(cfg)] == [v] and [j["id"] for j in vod.list_jobs(cfg, "gameplay")] == [g]
    assert vod._claim_next(cfg) == v
    with vod._txn(cfg) as jobs:                                                  # the command line runs a past stream right now
        jobs[v]["owner_pid"] = os.getppid()
    monkeypatch.setattr(vod, "_pid_alive", lambda pid: True)
    assert vod._claim_next(cfg) is None
    assert gameplay.view(cfg, store)["jobs"][0]["stage"].startswith("Waits for: ")


def test_cancel_stops_and_leaves_nothing_on_the_server(cfg, store, stick, yt, quick):
    yt.set(hang=True)
    g = add(cfg, store)
    t = threading.Thread(target=go, args=(cfg, store))
    t.start()
    until(lambda: list((cfg.data_dir / "vods").glob("*/src.mp4.part")))
    vod.cancel(cfg, g)
    t.join(8)
    assert vod.get_job(cfg, g)["status"] == "cancelled" and not (cfg.data_dir / "vods" / g).exists() and not gameplay.view(cfg, store)["jobs"]


# ------------------------------------------------------------------------------ pieces for clips
def test_categories_and_sources_take_turns(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 6), two=("gta", 6), three=("asmr", 6))
    got = [gameplay.pick(store, 1)[0] for _ in range(12)]
    assert [p["source_id"][:3] for p in got] == ["one", "two"] * 6 and sorted(uses(store).values()) == [0] * 6 + [1] * 12
    assert [gameplay.pick(store, 1)[0]["category"] for _ in range(6)] == ["asmr"] * 6


def test_long_clip_takes_the_pieces_that_follow(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta", 2), two=("asmr", 4))
    p, why = gameplay.take(cfg, store, 74, tmp_path)
    assert [(x["source_id"][:3], x["n"]) for x in p] == [("one", 0), ("one", 1), ("two", 2)] and why == "" and all(x["file"].exists() for x in p)
    p, _ = gameplay.take(cfg, store, 30.0, tmp_path)
    assert len(p) == 1 and p[0]["category"] == "asmr"
    p = gameplay.pick(store, 5)
    assert len({x["id"] for x in p}) == 5 and [x["uses"] for x in p] == [0, 0, 1, 1, 1]
    assert len(gameplay.pick(store, 8)) == 8                                     # more than the library has: repeats


PICK = "import sys; from clipper import gameplay; from clipper.store import Store; s = Store(sys.argv[1]); [print(gameplay.pick(s, 1)[0]['id']) for _ in range(20)]"


def test_two_processes_never_get_the_same_piece(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 20), two=("asmr", 20))
    ps = [subprocess.Popen([sys.executable, "-c", PICK, str(cfg.db_path)], stdout=subprocess.PIPE, text=True, cwd=os.getcwd()) for _ in range(2)]
    ids = "".join(p.communicate(timeout=60)[0] for p in ps).split()
    assert len(ids) == 40 == len(set(ids))


def test_no_gameplay_says_why_and_counts_nothing(cfg, store, stick, tmp_path, monkeypatch):
    assert gameplay.take(cfg, store, 20, tmp_path) == ([], gameplay.NO_PIECES)
    fill(cfg, store, stick, one=("gta", 3))
    stick.on = False
    assert gameplay.take(cfg, store, 20, tmp_path) == ([], gameplay.NO_DRIVE)
    stick.on = True
    other = stick.dir.with_name("moved")                                         # another drive in the same place
    stick.dir.rename(other)
    assert gameplay.take(cfg, store, 20, tmp_path) == ([], gameplay.OTHER_DRIVE)
    other.rename(stick.dir)
    assert set(uses(store).values()) == {0} and gameplay.view(cfg, store)["left"] == 3


def test_slow_drive_cannot_hold_up_a_clip(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 3))
    done = threading.Event()
    monkeypatch.setattr(gameplay, "COPY_S", 0.2)
    monkeypatch.setattr(gameplay, "open_piece", lambda *a: done.wait(20))
    t = time.time()
    assert gameplay.take(cfg, store, 20, tmp_path) == ([], gameplay.NO_DRIVE)
    monkeypatch.setattr(gameplay, "COPY_S", 10)
    assert gameplay.take(cfg, store, 20, tmp_path) == ([], gameplay.NO_DRIVE)    # still stuck: the next clip does not wait
    assert time.time() - t < 3 and set(uses(store).values()) == {0}
    done.set()


def test_lost_or_short_file_is_replaced_by_another_piece(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta", 3))
    f = sorted(stick.dir.iterdir())
    f[0].unlink()
    f[1].write_bytes(b"x")
    p, why = gameplay.take(cfg, store, 20, tmp_path)
    assert p[0]["n"] == 2 and why == "" and list(uses(store).values()) == [0, 0, 1] and states(store) == ["on", "broken", "on"]
    s = gameplay.view(cfg, store)["sources"][0]
    assert (s["broken"], s["missing"], s["left"]) == (1, 1, 0)


def states(store):
    return [r["state"] for r in store._run("SELECT state FROM gameplay_pieces ORDER BY id", (), "all")]


def clips(cfg, store, tmp_path, n, dur=20):
    out = []
    for _ in range(n):
        w = tmp_path / str(time.monotonic_ns())
        w.mkdir()
        p, why = gameplay.take(cfg, store, dur, w)
        out.append([x["n"] for x in p] or why)
    return out


def unreadable(monkeypatch, bad, how):
    real = gameplay.open_piece

    def op(c, pid):
        if bad(pid):
            return how()
        return real(c, pid)
    monkeypatch.setattr(gameplay, "open_piece", op)


def eio():
    raise OSError(errno.EIO, "Input/output error")


@pytest.mark.parametrize("count", [1, 5])
def test_unreadable_pieces_are_replaced_and_not_tried_again(cfg, store, stick, tmp_path, monkeypatch, count):
    fill(cfg, store, stick, one=("gta", 8))
    unreadable(monkeypatch, lambda p: int(p[-3:]) < count, eio)
    assert clips(cfg, store, tmp_path, 3) == [[count], [count + 1], [count + 2]]
    assert states(store) == ["broken"] * count + ["on"] * (8 - count) and list(uses(store).values())[:count] == [0] * count


def test_a_piece_broken_inside_is_replaced_by_the_next_one(cfg, store, stick, tmp_path):
    """The size is right, the picture is not: the clip still gets gameplay (it came out full screen before)."""
    fill(cfg, store, stick, one=("gta", 4))
    good = tmp_path / "good.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=320x340:r=10:d=30", "-preset", "ultrafast", good)
    data = good.read_bytes()
    for n in range(4):
        (stick.dir / f"g-onexxxxxxxx-{n:03d}.mp4").write_bytes(data if n > 1 else data[:len(data) // 3] + b"\x55" * (len(data) // 3) + data[len(data) // 3 * 2:])
    store._run("UPDATE gameplay_pieces SET bytes=?", (len(data),))
    for n in range(2):
        b = (stick.dir / f"g-onexxxxxxxx-{n:03d}.mp4").stat().st_size
        store._run("UPDATE gameplay_pieces SET bytes=? WHERE n=?", (b, n))
    assert clips(cfg, store, tmp_path, 2) == [[2], [3]] and states(store) == ["broken", "broken", "on", "on"]


def test_a_clip_without_sound_gets_a_piece_with_sound(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta", 2), two=("subway", 1))
    store._run("UPDATE gameplay_sources SET silent=1 WHERE category='subway'")
    turn = lambda: gameplay.take(cfg, store, 20, tmp_path)[0][0]["category"]      # noqa: E731
    assert turn() == "subway"                                                    # with a voice of its own: the usual turn
    store._run("UPDATE gameplay_pieces SET uses=0, last_used=0")
    cfg.gameplay.volume = 1.0
    assert [turn() for _ in range(3)] == ["gta", "gta", "subway"]                # none with sound left: any piece


def test_more_unreadable_pieces_than_one_clip_tries_do_not_block_the_rest(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 14))
    unreadable(monkeypatch, lambda p: int(p[-3:]) < 12, eio)
    got = clips(cfg, store, tmp_path, 3)
    assert got[0] == gameplay.NO_DRIVE and got[1:] == [[12], [13]]


def test_a_piece_that_always_hangs(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 4))
    end = threading.Event()
    monkeypatch.setattr(gameplay, "COPY_S", 0.3)
    unreadable(monkeypatch, lambda p: p.endswith("000"), lambda: end.wait(30))
    assert clips(cfg, store, tmp_path, 3) == [[1], [2], [3]] and states(store) == ["on"] * 4      # once: the drive may have been busy
    assert clips(cfg, store, tmp_path, 1) == [[1]] and states(store) == ["broken", "on", "on", "on"]
    end.set()


def test_a_slow_or_failing_drive_marks_nothing(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 4), two=("asmr", 4))
    end = threading.Event()
    monkeypatch.setattr(gameplay, "COPY_S", 0.1)
    unreadable(monkeypatch, lambda p: True, lambda: end.wait(30))
    assert clips(cfg, store, tmp_path, 4) == [gameplay.NO_DRIVE] * 4
    end.set()
    [t.join() for t in list(gameplay._stuck)]
    monkeypatch.undo()


def test_a_drive_with_io_errors_everywhere_marks_nothing(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 4), two=("asmr", 4))
    unreadable(monkeypatch, lambda p: True, eio)
    assert clips(cfg, store, tmp_path, 4) == [gameplay.NO_DRIVE] * 4
    assert states(store) == ["on"] * 8 and set(uses(store).values()) == {0}


def test_another_stick_changes_nothing_and_broken_pieces_get_a_new_chance(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta", 3))
    gameplay._spoil(store, "g-onexxxxxxxx-000")
    first = stick.dir.with_name("first")
    stick.dir.rename(first)
    stick.dir.mkdir()                                                            # the other stick has the folder too
    assert clips(cfg, store, tmp_path, 3) == [gameplay.OTHER_DRIVE] * 3 and states(store) == ["on"] * 3
    d = gameplay.view(cfg, store)
    assert (d["left"], d["ready"], d["missing"]) == (0, 0, 3)
    stick.dir.rmdir()
    first.rename(stick.dir)
    assert clips(cfg, store, tmp_path, 3) == [[0], [1], [2]]


def test_unplugging_is_noticed_while_nothing_runs(cfg, store, stick, monkeypatch):
    fill(cfg, store, stick, one=("gta", 2))
    gameplay._spoil(store, "g-onexxxxxxxx-000")
    monkeypatch.setattr(gameplay, "_next", {"look": 0, "tidy": 1e18})
    gameplay.idle(cfg, store)
    assert states(store) == ["broken", "on"]
    stick.on = False
    monkeypatch.setattr(gameplay, "_next", {"look": 0, "tidy": 1e18})
    gameplay.idle(cfg, store)
    assert states(store) == ["on", "on"]


def test_saved_videos_keep_their_own_warning(cfg, store, stick, tmp_path, monkeypatch):
    f = tmp_path / "x"
    f.write_bytes(b"x")
    storage.note_error(cfg, OSError("the copy was damaged"))
    storage.put(cfg, f, "gameplay", "g-a.mp4")
    assert "the copy was damaged" in storage.status(cfg)["why"]
    storage.put(cfg, f, "saved", "a.mp4")
    assert storage.status(cfg)["why"] == ""
    monkeypatch.setattr(storage.os, "replace", lambda *a, **k: eio())
    with pytest.raises(OSError):
        storage.put(cfg, f, "gameplay", "g-b.mp4")
    assert storage.status(cfg)["why"] == ""


def pause_at_second_piece(monkeypatch):
    real, n = gameplay._cut, [0]

    def cut(*a):
        n[0] += 1
        if n[0] == 2:
            raise vod.Paused("x")
        return real(*a)
    monkeypatch.setattr(gameplay, "_cut", cut)


def test_resumed_job_needs_no_second_look_up(cfg, store, stick, yt, quick, monkeypatch):
    add(cfg, store)
    pause_at_second_piece(monkeypatch)
    assert go(cfg, store)["status"] == "queued"
    yt.set(error="ERROR: Sign in to confirm you're not a bot")
    assert go(cfg, store)["status"] == "done" and len(uses(store)) == 2 and len(yt.calls()) == 2


def test_room_counts_only_what_is_still_to_come(cfg, store, stick, yt, quick, monkeypatch):
    add(cfg, store)
    pause_at_second_piece(monkeypatch)
    stick.free = 50e9 + 2.5 * gameplay.PIECE_BYTES
    assert go(cfg, store)["status"] == "queued"
    stick.free -= gameplay.PIECE_BYTES
    assert go(cfg, store)["status"] == "done"


def test_a_row_left_behind_by_this_process_does_not_block(cfg, store, stick, yt, quick):
    g = add(cfg, store)
    v = vod.submit(cfg, "https://www.twitch.tv/videos/123456")
    with vod._txn(cfg) as jobs:
        jobs[v].update(status="rendering", owner_pid=os.getpid())
    assert (go(cfg, store) or {}).get("id") == g and vod.get_job(cfg, g)["status"] == "done"


def test_files_nobody_lists_are_tidied(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 1))
    old = time.time() - 3600
    names = [f"g-{A}-000.mp4", f"g-{A}-000.mp4.part", f"g-{A}-00.mp4", "g-x-000.mp4", f"x-g-{A}-000.mp4", "holiday.mp4", f"g-{A}-000.MP4"]
    for n in names:
        (stick.dir / n).write_bytes(b"x")
        os.utime(stick.dir / n, (old, old))
    (stick.dir / f"g-{B}-000.mp4").write_bytes(b"fresh")
    os.utime(stick.dir / "g-onexxxxxxxx-000.mp4", (old, old))
    end = threading.Event()
    t = threading.Thread(target=end.wait)
    t.start()
    gameplay._stuck.append(t)                                                    # a copy may still be going on
    gameplay.tidy(cfg, store)
    assert (stick.dir / names[0]).exists()
    end.set(), t.join()
    gameplay.tidy(cfg, store)
    assert sorted(p.name for p in stick.dir.iterdir()) == sorted([*names[1:], f"g-{B}-000.mp4", "g-onexxxxxxxx-000.mp4"])


def test_copy_that_ends_too_late_leaves_nothing_after_remove(cfg, store, stick, yt, quick, monkeypatch):
    real, late = storage._check_write, []

    def slow(c, fd, size=0):
        if size and list(stick.dir.glob("*.mp4")):
            late.append(threading.current_thread())
            time.sleep(0.8)
        return real(c, fd, size)
    monkeypatch.setattr(storage, "_check_write", slow)
    monkeypatch.setattr(gameplay, "STORE_S", 0.3)
    add(cfg, store)
    assert "1 of 2 pieces" in go(cfg, store)["error"]
    late[0].join()
    assert len(list(stick.dir.iterdir())) == 2 and len(uses(store)) == 1
    gameplay.remove_source(cfg, store, A)
    assert not list(stick.dir.iterdir())


def test_removed_video_does_not_come_back(cfg, store, stick, yt, quick, monkeypatch):
    j = add(cfg, store)
    pause_at_second_piece(monkeypatch)
    go(cfg, store)
    real = gameplay._check_limits

    def limits(dur, size, sides):                                                # after the download, right before the pieces
        if sides == (720, 1280):
            gameplay.remove_source(cfg, store, A)
            monkeypatch.setattr(vod.JobCtl, "check", lambda self: None)          # the check is only made once a second
            monkeypatch.setattr(vod.JobCtl, "tick", lambda *a: None)
        return real(dur, size, sides)
    monkeypatch.setattr(gameplay, "_check_limits", limits)
    assert go(cfg, store)["status"] == "cancelled" and vod.get_job(cfg, j)["status"] == "cancelled"
    assert not store._run("SELECT 1 FROM gameplay_sources", (), "all") and not list(stick.dir.iterdir()) and not gameplay.picture(cfg, A).exists()


def test_removed_after_its_last_piece_is_cancelled_not_done(cfg, store, stick, yt, quick, monkeypatch):
    j = add(cfg, store)
    real = gameplay._add_piece

    def add_piece(*a):
        ok = real(*a)
        if a[4][2] == 1:
            gameplay.remove_source(cfg, store, A)
        return ok
    monkeypatch.setattr(gameplay, "_add_piece", add_piece)
    go(cfg, store)
    assert vod.get_job(cfg, j)["status"] == "cancelled" and gameplay.view(cfg, store)["sources"] == []


def test_a_video_goes_with_its_last_piece(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 2))
    for n in range(2):
        assert len(gameplay.view(cfg, store)["sources"]) == 1
        gameplay.set_piece(cfg, store, f"g-onexxxxxxxx-{n:03d}", "delete")
    assert gameplay.view(cfg, store)["sources"] == []


def test_no_piece_repeats_while_an_unused_one_is_left(cfg, store, stick):
    fill(cfg, store, stick, few=("subway", 3), one=("gta", 5), two=("gta", 4))
    got = [gameplay.pick(store, 1, 1000 + i)[0] for i in range(36)]
    ids = [p["id"] for p in got]
    assert len(set(ids[:12])) == 12                                              # as many clips as the page promises
    assert [p["category"] for p in got[:4]] == ["subway", "subway", "gta", "subway"]
    v = [i[2:5] for i in ids[:12] if "few" not in i]
    assert all(a != b for a, b in zip(v, v[1:]))                                 # the two videos take turns
    assert ids[12:24] == ids[:12] and ids[24:] == ids[:12]                       # then the one used longest ago


def test_a_piece_without_an_owner_is_never_used(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 2), two=("asmr", 2))
    store._run("UPDATE gameplay_sources SET channel='' WHERE category='gta'")
    assert {gameplay.pick(store, 1)[0]["category"] for _ in range(4)} == {"asmr"}


def test_unplugged_in_the_middle_of_a_long_clip_blames_no_piece(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 6))
    unreadable(monkeypatch, lambda p: not p.endswith("000"), eio)
    gameplay.take(cfg, store, 50, tmp_path)
    assert states(store) == ["on"] * 6


def test_new_database_does_not_empty_the_drive(cfg, store, stick):
    stick.dir.mkdir(parents=True)
    f = stick.dir / f"g-{A}-000.mp4"
    f.write_bytes(b"x")
    os.utime(f, (1e9, 1e9))
    gameplay.tidy(cfg, store)
    assert f.exists()


def test_download_that_takes_too_long(cfg, store, stick, yt, quick, monkeypatch):
    def run(*a, **k):
        raise RuntimeError("download timed out after 7200s")
    monkeypatch.setattr(vod, "_run", run)
    add(cfg, store)
    assert go(cfg, store)["error"] == "The download took longer than 2 hours, so it was stopped. Try again later or choose a shorter video."


def test_settle(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta_mini", 3))
    p, _ = gameplay.take(cfg, store, 50, tmp_path)
    ai = gameplay.settle(store, p, "", "split", "")
    assert ai["gameplay"][0] == {"id": p[0]["id"], "source": "onexxxxxxxx", "category": "GTA minigames", "title": "T one", "channel": "Ch",
                                 "url": url("onexxxxxxxx"), "license": "CC", "what": ""} and ai["gameplay_note"] == "" and len(ai["gameplay"]) == 2
    assert trends._ours({"ai_json": json.dumps(ai)})["gameplay"] == ["GTA minigames"]
    p, _ = gameplay.take(cfg, store, 20, tmp_path)
    ai = gameplay.settle(store, p, f"gameplay could not be used: {p[0]['id']}.mp4 is damaged: x", "crop", "")
    assert ai == {"gameplay": [], "gameplay_note": gameplay.DAMAGED}
    assert store._run("SELECT state, uses FROM gameplay_pieces WHERE id=?", (p[0]["id"],), "one")["state"] == "broken"


# ------------------------------------------------------------------------------ removing
def test_remove_while_a_clip_uses_a_piece(cfg, store, stick, tmp_path):
    fill(cfg, store, stick, one=("gta", 3), two=("asmr", 1))
    p, _ = gameplay.take(cfg, store, 20, tmp_path)
    p, _ = gameplay.take(cfg, store, 20, tmp_path)
    assert p[0]["source_id"] == "onexxxxxxxx"
    assert gameplay.remove_source(cfg, store, "onexxxxxxxx") == 300
    assert p[0]["file"].read_bytes() == b"x" * 100
    assert gameplay.settle(store, p, "", "split", "")["gameplay"][0]["title"] == "T one"        # the credit survives
    gameplay.give_back(store, p)
    assert [s["id"] for s in gameplay.view(cfg, store)["sources"]] == ["twoxxxxxxxx"] and len(list(stick.dir.iterdir())) == 1


def test_remove_between_picking_and_copying(cfg, store, stick, tmp_path, monkeypatch):
    fill(cfg, store, stick, one=("gta", 2), two=("asmr", 1))
    real = gameplay._copy

    def copy(c, p):
        if p["source_id"].startswith("one"):
            gameplay.remove_source(cfg, store, p["source_id"])
        return real(c, p)
    monkeypatch.setattr(gameplay, "_copy", copy)
    p, why = gameplay.take(cfg, store, 20, tmp_path)
    assert p[0]["source_id"].startswith("two") and why == "" and uses(store) == {"g-twoxxxxxxxx-000": 1}


def test_remove_while_the_video_is_still_being_cut(cfg, store, stick, yt, quick, monkeypatch):
    real = storage.put

    def put(*a):
        r = real(*a)
        if a[3].endswith("-001.mp4"):
            gameplay.remove_source(cfg, store, A)
        return r
    monkeypatch.setattr(storage, "put", put)
    add(cfg, store)
    assert go(cfg, store)["status"] == "cancelled"
    assert not list(stick.dir.iterdir()) and not uses(store) and not gameplay.view(cfg, store)["sources"]
    monkeypatch.setattr(storage, "put", real)
    add(cfg, store)
    assert go(cfg, store)["status"] == "done"


def test_remove_without_the_drive_changes_nothing(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 2))
    stick.on = False
    with pytest.raises(gameplay.GameplayError, match="Plug it in"):
        gameplay.remove_source(cfg, store, "onexxxxxxxx")
    stick.on = True
    assert gameplay.view(cfg, store)["left"] == 2


# ------------------------------------------------------------------------------ the page
def test_days_left(cfg, store, stick):
    fill(cfg, store, stick, one=("gta", 30))
    now = time.time()
    assert gameplay.view(cfg, store)["days"] is None
    for i in range(8):
        p = gameplay.pick(store, 1, now - 2 * 86400 + i * 3600)
        store.add_clip(id=f"c{i}", channel="x", path="", thumb="", title="t", description="", spike={}, ai_json=json.dumps(gameplay.settle(store, p, "", "split", "")),
                       created_wall=now - 2 * 86400 + i * 3600)
    d = gameplay.view(cfg, store, now)
    assert (d["left"], d["pace"], d["days"]) == (22, 4.0, 5.5)


def test_routes(api, cfg, stick):
    store = api.srv.store
    fill(cfg, store, stick, one=("gta", 2))
    s, body = api.get("/api/gameplay")
    d = json.loads(body)
    assert s == 200 and d["left"] == 2 and d["drive"]["why"] == ""
    pid = d["sources"][0]["pieces"][0]["id"]
    req = urllib.request.Request(f"{api.base}/gameplay/{pid}.mp4", headers={"Cookie": f"clipper_ui={api.srv.ui_key}", "Range": "bytes=10-19"})
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 206 and r.read() == b"x" * 10 and r.headers["Content-Range"] == "bytes 10-19/100"
    (stick.dir / "other.mp4").write_bytes(b"secret")
    for p in ("/gameplay/other.mp4", "/gameplay/..%2Fsaved%2Fx.mp4", "/gameplay/nope.jpg", "/gameplay/onexxxxxxxx.jpg"):
        assert api.get(p)[0] == 404
    assert api.post("/api/gameplay/piece", {"id": pid, "action": "off"})[0] == 200 and gameplay.view(cfg, store)["left"] == 1
    assert api.post("/api/gameplay/source", {"id": "onexxxxxxxx", "action": "position", "position": "sideways"})[0] == 400
    assert api.post("/api/gameplay/source", {"id": "onexxxxxxxx", "action": "position", "position": ["upper"]})[0] == 400
    assert api.post("/api/gameplay/source", {"id": "onexxxxxxxx", "action": "position", "position": "upper"})[0] == 200
    assert gameplay.pick(store, 1)[0]["position"] == "upper"
    assert api.post("/api/gameplay", {"links": "x", "category": "gta"})[0] == 400
    s, body = api.post("/api/gameplay", {"links": [url(A), "http://127.0.0.1/"], "category": "gta", "permission": "yes"})
    d = json.loads(body)
    assert len(d["added"]) == 1 and len(d["refused"]) == 1
    assert vod.list_jobs(cfg) == [] and json.loads(api.get("/api/vod")[1])["jobs"] == []
    assert api.post("/api/gameplay/job", {"id": d["added"][0], "action": "cancel"})[0] == 200 and gameplay.view(cfg, store)["jobs"] == []
    assert api.post("/api/gameplay/source", {"id": "onexxxxxxxx", "action": "remove"})[0] == 200
    assert [p.name for p in stick.dir.iterdir()] == ["other.mp4"]
    stick.on = False
    assert json.loads(api.get("/api/gameplay")[1])["drive"]["why"].startswith("The USB drive is not connected")


# ------------------------------------------------------------------------------ joined to the cutter
@pytest.mark.parametrize("case", ["good", "damaged", "render_fails"])
def test_clip_records_its_gameplay(cfg, store, stick, tmp_path, monkeypatch, case):
    cfg.captions.enabled = False
    fill(cfg, store, stick, one=("gta", 1))
    f = stick.dir / "g-onexxxxxxxx-000.mp4"
    ff("-f", "lavfi", "-i", "testsrc=s=1080x1920:r=30:d=12", "-f", "lavfi", "-i", "sine=d=12", "-shortest", "-preset", "ultrafast", f)
    if case == "damaged":
        raw = bytearray(f.read_bytes())
        raw[len(raw) // 2:len(raw) // 2 + 9000] = os.urandom(9000)
        f.write_bytes(raw)
    store._run("UPDATE gameplay_pieces SET bytes=?", (f.stat().st_size,))
    ff("-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=30", "-f", "lavfi", "-i", "sine=f=300:d=30", "-shortest", tmp_path / "s.mp4")
    ctx = cutter.make_ctx(cfg, "twitch-x", "twitch", "X", "GTA", "title", "", {"channel": "twitch-x", "wall_ts": time.time()}, "x")
    ctx["spike_rel"] = 15.0
    ctx["timeline"] = []
    monkeypatch.setattr(cutter.aimod, "heuristic_range", lambda *a: (5.0, 15.0))
    if case == "render_fails":
        monkeypatch.setattr(cutter, "render", lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            cutter.analyse_and_render(cfg, store, "c1", ctx, tmp_path / "s.mp4", 0, 30, no_ai=True)
        assert uses(store) == {"g-onexxxxxxxx-000": 0}
        return
    cutter.analyse_and_render(cfg, store, "c1", ctx, tmp_path / "s.mp4", 0, 30, no_ai=True)
    ai = json.loads(store.get("c1")["ai_json"])
    left = store._run("SELECT state, uses FROM gameplay_pieces", (), "one")
    if case == "good":
        assert ai["layout"] == "split" and ai["gameplay"][0]["category"] == "GTA gameplay" and ai["gameplay_note"] == ""
        assert tuple(left) == ("on", 1) and not (cfg.clips_dir / "c1" / "work").exists()
    else:
        assert ai["layout"] == "crop" and ai["gameplay"] == [] and ai["gameplay_note"] == gameplay.DAMAGED and tuple(left) == ("broken", 0)
        from clipper import review
        assert review._public(store.get("c1"), 0, "server")["gameplay_note"] == gameplay.DAMAGED


def test_a_damaged_part_of_the_source_is_left_out(cfg, store, stick, yt, monkeypatch):
    real = cutter.pu.run_ffmpeg

    def run(cmd, what="", *a, **k):
        if what == "gameplay piece" and cmd[cmd.index("-ss") + 1] == "0":
            return SimpleNamespace(returncode=0, stderr="[h264] error while decoding MB 3 4")
        return real(cmd, what, *a, **k)
    monkeypatch.setattr(cutter.pu, "run_ffmpeg", run)
    add(cfg, store)
    assert go(cfg, store)["stage"] == "Done: 1 piece, 1 damaged and left out" and list(uses(store)) == [f"g-{A}-001"]


# ------------------------------------------------------------------------------ small things found by the tester
def test_a_video_listed_as_30_seconds_that_is_a_bit_shorter(cfg, store, stick, yt, quick, monkeypatch):
    yt.set(duration=30)
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video", "width": 720, "height": 1280, "duration": "29.997"}], "format": {}})
    add(cfg, store)
    assert go(cfg, store)["stage"] == "Done: 1 piece"


def test_the_room_that_is_missing_is_named(cfg, store, stick, yt, quick):
    stick.free = 50e9 + 0.5 * gameplay.PIECE_BYTES                      # two pieces need 67 MB, 17 are there
    add(cfg, store)
    assert "Free about 0.1 GB" in go(cfg, store)["error"]


def test_leftover_queue_files_are_cleaned(cfg):
    f = cfg.data_dir / "vod_jobs.json.tmp99-1"
    f.write_text("{")
    vod.recover(cfg)
    assert not f.exists()


# ------------------------------------------------------------------------------ credits
CC = "Creative Commons Attribution license (reuse allowed)"


def entry(n, **kw):
    return {"id": f"g-{n}", "title": f"Run {n}", "channel": f"Maker {n}", "url": url(n * 11), "license": CC, **kw}


def test_every_owner_is_named_when_posting_and_exporting(cfg, store, stick):
    from clipper import export, instagram, review, youtube
    ai = json.dumps({"gameplay": [entry("a"), entry("a", id="g-2"), entry("b", title="Fun <b> #viral @x https://spam.example/x", license="Standard YouTube licence")]})
    clip = {"id": "c", "title": "Carry wins", "description": "Carry wins the race.\n\n#carry", "ai_json": ai, "tags_json": "[]", "channel": "x"}
    want = ['Gameplay: "Run a" by Maker a, https://youtu.be/aaaaaaaaaaa (CC BY, cropped)', 'Gameplay: "Fun b viral x" by Maker b, https://youtu.be/bbbbbbbbbbb (cropped)']
    for edit in ({}, {"title": "New title", "description": ""}, {"description": "नमस्ते " * 2000 + "\n\n#carry"}):
        c = {**clip, **edit}
        yt_, cap, ig = youtube.build_body(cfg, c)["snippet"]["description"], export.social_caption(c, cfg), instagram.build_caption(c, cfg)
        for text in (yt_, cap, ig):
            assert all(text.count(w) == 1 for w in want)
        assert len(yt_.encode()) <= 5000 and len(cap) <= 2200 and len(ig) <= 2200
        if edit.get("description") != "":
            assert yt_.endswith("#carry") and yt_.index("Gameplay:") < yt_.index("#carry")
    assert review._public({**clip, "status": "pending"}, 0, "server")["credit"] == "\n".join(want)


@pytest.mark.parametrize("ai", [None, "", "null", "[]", "{broken", '{"gameplay": null}', '{"gameplay": []}', '{"gameplay": ["x"]}'])
def test_no_gameplay_no_credit(ai):
    assert gameplay.add_credits("text\n#tag", ai, 100) == "text\n#tag"


# ------------------------------------------------------------------------------ which piece comes next (BRIEF 51)
def test_two_of_three_are_subway_surfers(cfg, store, stick):
    fill(cfg, store, stick, a=("asmr", 20), s=("subway", 20), m=("minecraft", 5), g=("gta", 10), r=("roblox", 20))
    got = [gameplay.pick(store, 1, 1e9 + i * 60)[0]["category"][:3] for i in range(24)]
    assert got == ["sub", "sub", "min", "sub", "sub", "gta", "sub", "sub", "rob"] * 2 + ["sub", "sub", "min", "sub", "sub", "gta"]
    assert Counter(gameplay.pick(store, 1, 2e9 + i * 60)[0]["category"][:3] for i in range(31)) == {"sub": 4, "min": 2, "gta": 7, "rob": 18}         # Subway runs out, no ASMR


def test_a_new_game_comes_before_the_older_ones(cfg, store, stick):
    fill(cfg, store, stick, s=("subway", 9), m=("minecraft", 9), r=("roblox", 2))
    store._run("UPDATE gameplay_sources SET created_wall=CASE category WHEN 'roblox' THEN 9e8 ELSE 8e8 END")
    assert [gameplay.pick(store, 1, 1e9 + i * 60)[0]["category"][:3] for i in range(9)] == ["sub", "sub", "rob"] * 2 + ["sub", "sub", "min"]


def test_not_the_same_video_or_character_twice_in_a_row(cfg, store, stick):
    fill(cfg, store, stick, a=("subway", 4), b=("subway", 4), c=("subway", 4))
    store._run("UPDATE gameplay_sources SET look=CASE WHEN id LIKE 'c%' THEN 'Tricky' ELSE 'Jake' END")
    store._run("UPDATE gameplay_pieces SET what='challenge', worth=9 WHERE source_id LIKE 'a%'")
    got = [gameplay.pick(store, 1, 1e9 + i * 60)[0]["source_id"][0] for i in range(12)]
    assert got[:8] == ["a", "c"] * 4 and got[8:] == ["b"] * 4


def test_asmr_comes_only_before_a_repeat(cfg, store, stick):
    """The owner's order of 31 December: "make asmr last option mostly gameplay"."""
    fill(cfg, store, stick, a=("asmr", 2), s=("subway", 2), m=("minecraft", 2))
    got = [gameplay.pick(store, 1, 1e9 + i * 60)[0] for i in range(6)]
    assert [p["category"] for p in got] == ["subway", "subway", "minecraft", "minecraft", "asmr", "asmr"] and all(p["uses"] == 0 for p in got)
    assert gameplay.pick(store, 1, 1e9 + 600)[0]["uses"] == 1
    fill(cfg, store, stick, b=("asmr", 1), t=("roblox", 1))
    assert [gameplay.pick(store, 1, 1e9 + 900 + i)[0]["category"] for i in range(2)] == ["roblox", "asmr"]


def test_one_kind_alone_still_works(cfg, store, stick):
    fill(cfg, store, stick, a=("asmr", 3))
    assert [gameplay.pick(store, 1, 1e9 + i)[0]["uses"] for i in range(4)] == [0, 0, 0, 1]


def test_the_best_pieces_first_and_never_the_same_thing_twice(cfg, store, stick):
    fill(cfg, store, stick, s=("subway", 7))
    for n, (what, worth) in enumerate([("plain", 9), ("power", 9), ("power", 8), ("challenge", 5), ("miss", 6), ("letters", 3), ("plain", 2)]):
        store._run("UPDATE gameplay_pieces SET what=?, worth=? WHERE n=?", (what, worth, n))
    got = [gameplay.pick(store, 1, 1e9 + i)[0]["what"] for i in range(7)]
    assert got[0] == "challenge" and got[-2:] == ["plain", "plain"] and all(a != b for a, b in zip(got[:-2], got[1:-2]))


def test_wide_pieces_first_old_ones_last_and_no_snow_in_july(cfg, store, stick):
    fill(cfg, store, stick, o=("subway", 1), t=("subway", 1), w=("subway", 1), x=("subway", 1))
    for v, view, season in (("o", 9, ""), ("t", 3, ""), ("w", 1, "winter"), ("x", 1, "")):
        store._run("UPDATE gameplay_sources SET view=?, season=? WHERE id=?", (view, season, v.ljust(11, "x")))
    july = time.mktime((2027, 7, 10, 12, 0, 0, 0, 0, -1))
    assert [gameplay.pick(store, 1, july + i)[0]["title"] for i in range(4)] == ["T x", "T t", "T o", "T w"]


@pytest.mark.parametrize("best,dur,still,want", [(20, 10, [], 16.0), (2, 10, [], 0.0), (29, 10, [], 20.0), (20, 10, [[16.5, 17.5]], 0.0), (20, 29, [], 1.0)])
def test_the_strongest_moment_is_in_the_clip(best, dur, still, want):
    at = gameplay._begin({"best": best, "still": json.dumps(still)}, dur)
    assert at == want and (at == 0 or at < best < at + dur)


def test_a_clip_begins_where_the_piece_is_best(cfg, tmp_path):
    ff("-f", "lavfi", "-i", "color=red:s=1080x1152:r=30:d=15", "-f", "lavfi", "-i", "color=lime:s=1080x1152:r=30:d=15", "-f", "lavfi", "-i", "anullsrc", "-filter_complex", "[0][1]concat=2[v]", "-map", "[v]", "-map", "2:a", "-t", 30, "-pix_fmt", "yuv420p", tmp_path / "p.mp4")
    ff("-f", "lavfi", "-i", "color=gray:s=1280x720:r=30:d=3", tmp_path / "s.mp4")
    r = cutter.render(tmp_path / "s.mp4", 0, 3, tmp_path / "o.mp4", tmp_path / "t.jpg", tmp_path / "w", cfg, [], pieces=[tmp_path / "p.mp4"], crops=[0.5], starts=[16.0])
    assert r["layout"] == "split" and not r["note"]
    px = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "o.mp4"), "-frames:v", "1", "-vf", "crop=100:100:500:1500,scale=1:1,format=rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    assert px[1] > 150 > px[0]


def test_a_cancelled_download_leaves_nothing_running(tmp_path):
    """yt-dlp starts ffmpeg: both have to end, after a cancel and after we were killed."""
    script = tmp_path / "dl.sh"
    script.write_text("#!/bin/bash\nsleep 300 &\necho $! > \"$1/child\"\nwait\n")
    script.chmod(0o755)
    child = tmp_path / "child"

    def alive():
        try:
            return Path(f"/proc/{child.read_text().strip()}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    def check():
        if child.exists() and child.read_text().strip():
            assert alive()
            raise vod.Cancelled("x")
    with pytest.raises(vod.Cancelled):
        vod._run([str(script), str(tmp_path)], SimpleNamespace(check=check), tmp_path / "download.log")
    time.sleep(0.2)
    assert not alive() and not (tmp_path / "download.pid").exists()
    child.unlink()
    p = subprocess.Popen([str(script), str(tmp_path)], start_new_session=True)      # as left behind by a killed server
    until(lambda: child.exists() and child.read_text().strip())
    (tmp_path / "download.pid").write_text(str(p.pid))
    vod._end_group(tmp_path / "download.pid")
    p.wait(5)
    time.sleep(0.2)
    assert not alive()


def test_pieces_of_an_old_library_have_all_that_a_clip_reads(cfg, stick, tmp_path):
    """The first version of the two tables. cutter.py reads "at" and "from" of every piece."""
    import sqlite3
    with sqlite3.connect(cfg.db_path) as c:
        c.execute("CREATE TABLE gameplay_sources(id TEXT PRIMARY KEY, url TEXT, title TEXT, channel TEXT, channel_id TEXT, license TEXT, permission INTEGER NOT NULL DEFAULT 0, category TEXT, "
                  "height INTEGER, position TEXT NOT NULL DEFAULT 'middle', done INTEGER NOT NULL DEFAULT 0, created_wall REAL)")
        c.execute("CREATE TABLE gameplay_pieces(id TEXT PRIMARY KEY, source_id TEXT, n INTEGER, bytes INTEGER, state TEXT NOT NULL DEFAULT 'on', slow INTEGER NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0, last_used REAL NOT NULL DEFAULT 0)")
    fill(cfg, Store(cfg.db_path), stick, a=("minecraft", 2), b=("asmr", 1))
    for dur in (20, 50):
        work = tmp_path / str(dur)
        work.mkdir()
        got, why = gameplay.take(cfg, Store(cfg.db_path), dur, work)
        assert got and not why and all(isinstance(p["at"], float) and isinstance(p["from"], float) and p["file"].exists() for p in got)
        assert gameplay.credits(json.dumps(gameplay.settle(Store(cfg.db_path), got, "", "split", "")))
