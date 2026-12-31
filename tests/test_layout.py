"""The split layout: graph text, real short renders, gameplay loudness, fallbacks, one render at a time."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from clipper import captions as caps
from clipper import check, cutter, senses, watermark

FF = "ffmpeg"
STEREO = ["-ar", "44100", "-ac", "2"]


def ff(*args):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], check=True)


def lufs(path) -> float:
    r = subprocess.run([FF, "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True)
    return float(re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", r.stderr, re.M)[-1])


def info(path):
    d = cutter.probe(path)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    return v["width"], v["height"], float(d["format"]["duration"]), any(s["codec_type"] == "audio" for s in d["streams"])


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    src = ["-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=6"]
    ff(*src, "-f", "lavfi", "-i", "sine=f=440:d=6,volume=0.3", *STEREO, "-shortest", d / "src.mp4")
    ff(*src, d / "mute.mp4")
    game = ["-f", "lavfi", "-i", "color=c=blue:s=1080x1152:r=30:d=6"]
    ff(*game, "-f", "lavfi", "-i", "sine=f=1200:d=6,loudnorm=I=-14:TP=-1.5:LRA=11", *STEREO, "-shortest", d / "game.mp4")
    ff(*game, d / "game_no_audio.mp4")
    ff("-i", d / "game.mp4", "-c", "copy", "-movflags", "+faststart", d / "fast.mp4")
    (d / "cut_short.mp4").write_bytes((d / "fast.mp4").read_bytes()[:(d / "fast.mp4").stat().st_size // 3])
    ff("-i", d / "game.mp4", "-t", 2, "-c", "copy", d / "too_short.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=1080x1152:r=30:d=6", "-f", "lavfi", "-i", "sine=f=1200:d=6", *STEREO, d / "busy.mp4")
    raw = bytearray((d / "busy.mp4").read_bytes())
    raw[len(raw) // 2:len(raw) // 2 + 40000] = os.urandom(40000)
    (d / "damaged.mp4").write_bytes(raw)
    (d / "broken.mp4").write_bytes((d / "game.mp4").read_bytes()[:20000])
    return d


def do(cfg, tmp_path, src, pieces=(), dur=5.0, words=(("hello", 0.5, 1.0), ("there", 1.0, 2.0)), **kw):
    out = tmp_path / "clip.mp4"
    r = cutter.render(src, 0.0, dur, out, tmp_path / "thumb.jpg", tmp_path / "work", cfg, list(words), pieces=pieces, **kw)
    return r, out


# ------------------------------------------------------------------------------ graph text
def test_crop_follows_the_face_and_stays_inside():
    assert "iw*0.1100-ow/2" in cutter._cover(768, [0, 0.05, 0.22, 0.3])
    assert "iw*0.9500-ow/2" in cutter._cover(960, [0.9, 0.7, 0.1, 0.3])
    assert "clip(iw*0.5000-ow/2,0,iw-ow)" in cutter._cover(1920)
    assert "ih*0.4000-oh/2" in cutter._cover(960, fy=0.4)
    for h in (768, 960, 1920):                                # cropped first: scaling the whole picture up takes 1 GB more
        assert cutter._cover(h).startswith("crop=") and f",scale=1080:{h}," in cutter._cover(h)


def test_long_clip_joins_pieces_and_numbers_the_captions_after_them():
    g, sound = cutter.build_filter(768, [("a.png", 1, 2), ("b.png", 2, 3)], 3, True)
    assert "[g1][g2][g3]concat=n=3[game]" in g and "[h1][h2][h3]concat=n=3:v=0:a=1[ga]" in sound
    assert "[base][4:v]overlay=(W-w)/2:768-h/2" in g and "[v0][5:v]overlay=(W-w)/2:768-h/2" in g
    assert "crop=1080:1152" in g and "volume=0.1," in sound
    assert sound.index("loudnorm") < sound.index("amix")          # the streamer is normalised before the mix, never after


def test_graph_without_sound_and_without_gameplay():
    g, sound = cutter.build_filter(768, [], 1, False)
    assert "anullsrc" in sound and "[0:a" not in sound
    g, sound = cutter.build_filter(1920, [("a.png", 0, 1)], 0, False)
    assert not sound and "vstack" not in g and "1344-h/2" in g
    _, sound = cutter.build_filter(1920, [], 0, True, loudnorm=False)
    assert "loudnorm" not in sound and sound.endswith("[aout]")


@pytest.mark.parametrize("card", [False, True])
@pytest.mark.parametrize("n", [0, 2])
def test_the_picture_never_waits_for_the_sound(n, card):
    g, sound = cutter.build_filter(768 if n else 1920, [("a.png", 1, 2)], n, True, tag=True, card=card)
    assert ":a]" not in g and ":a:0]" not in g and ":v]" not in sound


# ------------------------------------------------------------------------------ real renders
@pytest.fixture(scope="module")
def gaps(tmp_path_factory):
    """A white flash with a beep every 2 s, as a recording; then with the sound or the picture taken out for a time."""
    d = tmp_path_factory.mktemp("gaps")
    ff("-f", "lavfi", "-i", "color=gray:s=640x360:r=30:d=14", "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,2),0.1),0.8*sin(2*PI*1000*t),0)':d=14:s=44100",
       "-vf", "drawbox=w=iw:h=ih:c=white:t=fill:enable='lt(mod(t,2),0.1)'", "-c:v", "libx264", "-preset", "ultrafast", "-g", 15, "-c:a", "aac", "-muxdelay", 0, "-muxpreload", 0, d / "all.ts")
    for name, kind, when in (("empty", "a", "1"), ("late", "a", "lt(pts*tb\\,3)"), ("dark", "v", "lt(pts*tb\\,3)"), ("hole", "a", "between(pts*tb\\,3\\,9)")):
        ff("-i", d / "all.ts", "-map", 0, "-c", "copy", f"-bsf:{kind}", f"noise=drop='{when}'", "-copyts", d / f"{name}.ts")
    return d


def beeps(path):
    raw = subprocess.run([FF, "-v", "error", "-i", str(path), "-vn", "-af", "highpass=f=700", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True).stdout
    on = [max(abs(int.from_bytes(raw[i + k:i + k + 2], "little", signed=True)) for k in range(0, 160, 2)) > 9000 for i in range(0, len(raw) - 160, 160)]
    return [round(i / 100, 2) for i in range(1, len(on)) if on[i] and not on[i - 1]]


@pytest.mark.parametrize("answer", ["error", "accelerator", "hangs", "good"])
def test_the_check_reads_the_recording_on_the_card_and_else_as_before(gaps, monkeypatch, answer):
    real, ran = cutter.pu.run_ffmpeg, []

    def run(cmd, *a, **k):
        ran.append("cuda" in cmd)
        if ran[-1] and answer == "hangs":
            raise subprocess.TimeoutExpired(cmd, k["timeout"])
        r = real([x for x in cmd if x not in ("-hwaccel", "cuda")], *a, **k)
        if ran[-1] and answer != "good":        # what the card gives then is not looked at
            r.stdout, r.returncode, r.stderr = b"", int(answer == "error"), b"hardware accelerator failed to decode picture"
        return r
    cutter.pu.reset_encoder_cache()
    monkeypatch.setattr(cutter.pu, "run_ffmpeg", run)
    monkeypatch.setattr(cutter, "_card_can", lambda info: True)
    a, b = (check._frames(gaps / "all.ts", 5, 6, 5, "crop=iw:ih", 1920, card=card) for card in (True, False))
    assert (a == b).all() and len(a) > 100 and ran == ([True, False] if answer == "good" else [True, False, False])


def test_a_sound_track_without_sound_is_no_sound(gaps):
    of = lambda name, *end: cutter.has_sound(cutter.probe(gaps / f"{name}.ts"), gaps / f"{name}.ts", *end)      # noqa: E731
    assert of("all") and of("late") and of("hole") and not of("empty") and not cutter.has_sound({"streams": [{"codec_type": "video"}]}, "")


@pytest.mark.slow
@pytest.mark.parametrize("split", [True, False])
def test_a_recording_without_its_sound_still_becomes_a_clip(cfg, tmp_path, media, gaps, split):
    r, out = do(cfg, tmp_path, gaps / "empty.ts", [media / "game.mp4"] if split else ())
    assert r["layout"] == ("split" if split else "crop") and not r["note"] and info(out)[3] == split


@pytest.mark.slow
def test_after_a_hole_in_the_sound_picture_and_sound_are_together(cfg, tmp_path, gaps):
    _, out = do(cfg, tmp_path, gaps / "hole.ts", dur=13.0)
    assert len(got := beeps(out)) == 4 and all(abs(a - b) < 0.05 for a, b in zip(got, (0, 2, 10, 12)))      # 4 to 8 are missing


def test_captions_follow_a_sound_that_begins_late(gaps, tmp_path):
    assert cutter.extract_wav(gaps / "late.ts", 0, 12, tmp_path / "a.wav")
    assert abs(beeps(tmp_path / "a.wav")[0] - 4) < 0.05
    assert not cutter.extract_wav(gaps / "empty.ts", 0, 12, tmp_path / "b.wav")


def test_the_check_looks_at_the_same_second_when_the_picture_begins_late(gaps):
    for name, ss, want in (("dark", 0, 4), ("dark", 5, 1), ("all", 5, 1), ("empty", 5, 1)):
        v = check._frames(gaps / f"{name}.ts", ss, 6, min(ss, check.PRE), "crop=iw:ih", 1920)
        m = [f.mean() > 200 for f in v]
        assert abs(next(i for i in range(1, len(m)) if m[i] and not m[i - 1]) / check.FPS - want) < 0.05, (name, ss)


@pytest.mark.slow
@pytest.mark.parametrize("src,piece,layout,sound", [("src", "game", "split", True), ("mute", "game", "split", True),
                                                    ("src", None, "crop", True), ("mute", None, "crop", False)])
def test_render_sound_cases(cfg, tmp_path, media, src, piece, layout, sound):
    r, out = do(cfg, tmp_path, media / f"{src}.mp4", [media / f"{piece}.mp4"] if piece else ())
    w, h, d, a = info(out)
    assert (w, h, a, r["layout"]) == (1080, 1920, sound, layout) and abs(d - 5) < 0.15
    assert r["cap_y"] == (768 if piece else 1344) and r["captions"] == 1 and not r["note"]


@pytest.mark.slow
def test_gameplay_is_ten_percent_of_the_streamer(cfg, tmp_path, media):
    _, out = do(cfg, tmp_path, media / "src.mp4", ())
    voice = lufs(out)
    _, out = do(cfg, tmp_path, media / "mute.mp4", [media / "game.mp4"])
    assert 19 <= voice - lufs(out) <= 21


def test_only_one_caption_is_drawn_on_the_frame_where_they_change(cfg, tmp_path, media, monkeypatch):
    from PIL import Image
    pngs = []
    for name, x in (("left", 0), ("right", 540)):             # each caption fills its own half of the frame
        im = Image.new("RGBA", (1080, 100), (0, 0, 0, 0))
        im.paste((255, 255, 255, 255), (x, 0, x + 540, 100))
        im.save(tmp_path / f"{name}.png")
        pngs.append(tmp_path / f"{name}.png")
    monkeypatch.setattr(caps, "captions_from_words", lambda *a, **k: [(pngs[0], 0.5, 1.0), (pngs[1], 1.0, 1.5)])
    _, out = do(cfg, tmp_path, media / "src.mp4", [media / "game.mp4"], dur=2.0)
    for frame, want in ((29, (True, False)), (30, (False, True)), (44, (False, True)), (45, (False, False))):
        ff("-i", out, "-vf", f"select=eq(n\\,{frame}),crop=1080:20:0:758", "-frames:v", 1, tmp_path / "f.png")
        im = Image.open(tmp_path / "f.png").convert("L")
        assert tuple(min(im.crop((x + 20, 2, x + 520, 18)).getdata()) > 200 for x in (0, 540)) == want, frame


@pytest.mark.slow
@pytest.mark.parametrize("bad", ["broken.mp4", "game_no_audio.mp4", "missing.mp4", "cut_short.mp4", "too_short.mp4", "damaged.mp4"])
def test_unusable_gameplay_gives_the_full_height_clip(cfg, tmp_path, media, bad):
    r, out = do(cfg, tmp_path, media / "src.mp4", [media / bad], dur=5.0)
    assert r["layout"] == "crop" and r["cap_y"] == 1344 and r["note"].startswith("gameplay could not be used")
    assert info(out)[:2] == (1080, 1920)


@pytest.mark.slow
def test_half_and_half_moves_the_border(cfg, tmp_path, media):
    r, out = do(cfg, tmp_path, media / "src.mp4", [media / "game.mp4"], dur=3.0, top=0.5)
    assert r["cap_y"] == 960 and r["top"] == 0.5 and info(out)[:2] == (1080, 1920)


@pytest.mark.slow
def test_good_gameplay_never_shortens_or_loses_the_split(cfg, tmp_path, media, monkeypatch):
    monkeypatch.setattr(cutter, "PIECE_SECONDS", 3)
    ff("-i", media / "game.mp4", "-t", 3, *STEREO, tmp_path / "piece.mp4")
    r, out = do(cfg, tmp_path, media / "src.mp4", [tmp_path / "piece.mp4"] * 2, dur=6.0)
    v = next(s for s in cutter.probe(out)["streams"] if s["codec_type"] == "video")
    assert r["layout"] == "split" and int(v["nb_frames"]) == 180
    r = cutter.render(media / "src.mp4", 3.0, 6.0, out, tmp_path / "t.jpg", tmp_path / "work", cfg, [], pieces=[media / "game.mp4"] * 2)
    assert r["layout"] == "split" and not r["note"]           # the recording itself ends early: not the gameplay's fault


def test_a_bad_stream_still_fails(cfg, tmp_path, media):
    with pytest.raises(RuntimeError):
        do(cfg, tmp_path, media / "broken.mp4", dur=3.0)


# ------------------------------------------------------------------------------ one render at a time
def test_render_lock_works_across_processes(cfg):
    code = ("import sys,time; from pathlib import Path; from clipper import platform_utils as pu\n"
            "with pu.file_lock(Path(sys.argv[1])):\n print('in', flush=True); time.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code, str(cfg.data_dir / "render.lock")], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "in"
        with pytest.raises(cutter.pu.LockBusy), cutter.pu.file_lock(cfg.data_dir / "render.lock", blocking=False):
            pass
    finally:
        p.kill()
        p.wait()
    t = time.time()
    with cutter.render_lock(cfg):        # a killed process frees the lock
        assert time.time() - t < 40      # it would have kept the lock for 60 s


def test_a_hung_ffmpeg_is_killed_and_frees_the_lock(cfg, tmp_path, media, monkeypatch):
    fake = tmp_path / "ffmpeg"
    fake.write_text(f"#!/bin/sh\necho $$ >> {shlex.quote(str(tmp_path / "pids"))}\nexec sleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setattr(cutter, "FFMPEG", lambda: str(fake))
    monkeypatch.setattr(cutter.pu, "ENCODE_TIMEOUT", 3, raising=False)
    monkeypatch.setattr(cutter.pu, "hw_codec", lambda cfg: None)
    t = time.time()
    with pytest.raises(RuntimeError, match="timed out"):
        do(cfg, tmp_path, media / "src.mp4")
    assert time.time() - t < 50          # the fake one would run for 60 s
    for pid in (tmp_path / "pids").read_text().split():
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)
    with cutter.pu.file_lock(cfg.data_dir / "render.lock", blocking=False):
        pass


@pytest.mark.parametrize("codec", ["h264_nvenc", None])
def test_an_ffmpeg_killed_for_memory_gets_one_more_try_and_no_more(cfg, tmp_path, media, monkeypatch, codec):
    fake = tmp_path / "ffmpeg"
    fake.write_text(f'#!/bin/sh\necho "$*" >> {shlex.quote(str(tmp_path / "runs"))}\nkill -9 $$\n')
    fake.chmod(0o755)
    cutter.pu.reset_encoder_cache()
    monkeypatch.setattr(cutter, "FFMPEG", lambda: str(fake))
    monkeypatch.setattr(cutter.pu, "_KILLED_RETRY_WAIT", 0)
    monkeypatch.setattr(cutter.pu, "hw_codec", lambda cfg: codec)
    with pytest.raises(cutter.pu.TooMuchMemory, match="needed too much memory"):
        do(cfg, tmp_path, media / "src.mp4", [media / "game.mp4"])
    runs = [x for x in (tmp_path / "runs").read_text().splitlines() if "[vout]" in x]
    assert ["libx264" in x for x in runs] == [not codec, True]
    assert not cutter.pu._card["failed"] and not cutter.pu._hw_failures          # not the fault of the card


@pytest.mark.parametrize("error,tries,said", [(cutter.pu.TooMuchMemory("the render needed too much memory"), 1, "This clip needed too much memory, so it was not made."),
                                              (RuntimeError("x"), 2, "Something went wrong while this clip was made.")])
def test_a_clip_that_needs_too_much_memory_is_not_cut_again(cfg, monkeypatch, error, tries, said):
    from clipper import review
    from clipper.store import Store
    c, ran = cutter.Cutter(cfg, Store(cfg.db_path), {}, threading.Event()), []

    def process(*a):
        ran.append(1)
        raise error
    monkeypatch.setattr(c, "process", process)
    monkeypatch.setattr(c, "_requeue_later", lambda job, delay: c.q.put(job))
    real = c._record_failure
    monkeypatch.setattr(c, "_record_failure", lambda *a: (real(*a), c.stop_evt.set()))
    c.q.put(({"channel": "x", "wall_ts": 1.0, "source": "chat", "hook": ""}, None, None, None, 0))
    c._work()
    row = c.store.list()[0]
    assert len(ran) == tries and row["status"] == "failed" and review._public(dict(row), 1.0, "none")["error"].startswith(said)


# ------------------------------------------------------------------------------ face
def test_find_face_falls_back_to_the_face_seen_most(cfg, tmp_path, monkeypatch):
    rows = [{"faces": [{"id": 1, "box": [0.1, 0.1, 0.2, 0.2]}, {"id": 2, "box": [0.7, 0.7, 0.05, 0.05]}]},
            {"faces": [{"id": 1, "box": [0.3, 0.1, 0.2, 0.2]}]}, {"faces": [{"id": 1, "box": [0.12, 0.1, 0.2, 0.2]}]}]
    monkeypatch.setattr(senses, "_probe", lambda src: (1280, 720, 10.0))
    monkeypatch.setattr(senses, "faces", lambda *a, crop=None, **k: rows if crop is None else [])
    monkeypatch.setattr(cutter, "find_facecam", lambda *a, **k: None)
    assert cutter.find_face(cfg, {}, "x", 0, 10, tmp_path) == [0.12, 0.1, 0.2, 0.2]
    monkeypatch.setattr(cutter, "find_facecam", lambda *a, **k: [0, 0, 0.2, 0.3])
    assert cutter.find_face(cfg, {}, "x", 0, 10, tmp_path) == [0, 0, 0.2, 0.3]

    # nothing in the full picture, a webcam face in the bottom right corner
    cam = [{"faces": [{"id": 0, "box": [0.85, 0.76, 0.08, 0.16]}]}]
    monkeypatch.setattr(cutter, "find_facecam", lambda *a, **k: None)
    monkeypatch.setattr(senses, "faces", lambda *a, crop=None, **k: cam if crop == (768, 360, 512, 360) else [])
    assert cutter.find_face(cfg, {}, "x", 0, 10, tmp_path) == [0.85, 0.76, 0.08, 0.16]

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(cutter, "find_facecam", boom)
    monkeypatch.setattr(senses, "faces", boom)
    assert cutter.find_face(cfg, {}, "x", 0, 10, tmp_path) is None


# ------------------------------------------------------------------------------ captions and watermark
def test_captions_fit_the_frame_at_every_size(cfg, tmp_path):
    from PIL import Image
    assert (caps.stroke_width(64), caps.stroke_width(36), caps.stroke_width(92)) == (6, 4, 9)
    for size in (36, 64, 96):
        png = caps.render_png("BHAI YE KYA HO GAYA UNBELIEVABLE", caps.load_font("", size), caps.WHITE, tmp_path / "c.png")
        assert Image.open(png).width <= 1080
    for text in ("SOMETHING ABSOLUTELY UNBELIEVABLE", "KHATARNAAK ZABARDAST PRATIYOGITA", "ज़बरदस्त प्रतियोगिता मुख्यमंत्री"):
        png = caps.render_png(text, caps.load_font("", cfg.captions.font_size), caps.WHITE, tmp_path / "c.png")
        assert Image.open(png).width <= 1080 and Image.open(png).height <= 180      # two lines at most


def test_watermark_moves_down_only_on_half_and_half_clips(cfg):
    assert watermark._centre({"ai_json": json.dumps({"cap_y": 960})}) == watermark.CENTRE_50
    for ai in ({"cap_y": 768}, {"cap_y": 1344}, {"layout": "stack"}):
        assert watermark._centre({"ai_json": json.dumps(ai)}) == watermark.CENTRE
    assert watermark._centre({"ai_json": None}) == watermark._centre({"ai_json": "bad"}) == watermark.CENTRE
    assert "H*0.66-h/2" in watermark.overlay_xy("drift", watermark.CENTRE_50)[1]


@pytest.mark.slow
def test_two_posts_share_one_watermark_copy(cfg, tmp_path, media, monkeypatch):
    runs, real = [], cutter.pu.run_encode
    monkeypatch.setattr(cutter.pu, "run_encode", lambda *a, **k: (runs.append(1), real(*a, **k))[1])
    out = tmp_path / "wm" / "copy.mp4"
    out.parent.mkdir()
    out.with_name("copy.part.mp4").write_bytes(b"left over from a crash")
    with ThreadPoolExecutor(2) as ex:                         # apply() is what two processes would both reach
        list(ex.map(lambda _: watermark.apply(cfg, media / "src.mp4", "@me", out), range(2)))
    assert len(runs) == 1 and info(out)[:2] == (1280, 720) and [p.name for p in out.parent.iterdir()] == ["copy.mp4"]


# ------------------------------------------------------------------------------ awkward recordings
@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    """A .ts with a keyframe only every 8 s; white picture and a tone from 6 s to 20 s, else black and silent."""
    out = tmp_path_factory.mktemp("rec") / "live.ts"
    on = "gte(t,6)*lt(t,20)"
    ff("-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=26", "-f", "lavfi", "-i", "sine=f=440:d=26",
       "-vf", f"drawbox=c=white:t=fill:enable='{on}'", "-af", f"volume=0:enable='not({on})'", *STEREO,
       "-c:v", "libx264", "-g", 240, "-keyint_min", 240, "-sc_threshold", 0, "-f", "mpegts", out)
    return out


def levels(path, height):
    """(brightness of every frame, loudness of every 1/30 s) of the streamer's half."""
    v = subprocess.run([FF, "-v", "error", "-i", str(path), "-vf", f"crop=1080:{height}:0:0,scale=1:1,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True).stdout
    a = subprocess.run([FF, "-v", "error", "-i", str(path), "-ac", "1", "-ar", "3000", "-f", "u8", "-"], capture_output=True).stdout
    return list(v), [max(abs(x - 128) for x in a[i:i + 100]) for i in range(0, len(a), 100)]


@pytest.mark.slow
@pytest.mark.parametrize("ss, split", [(4.0, True), (18.0, True), (18.0, False)])
def test_picture_and_sound_start_together_between_keyframes(cfg, tmp_path, media, recording, ss, split):
    cfg.audio.loudnorm, cfg.gameplay.volume = False, 0
    out = tmp_path / "c.mp4"
    r = cutter.render(recording, ss, 5.0, out, tmp_path / "t.jpg", tmp_path / "w", cfg, [], pieces=[media / "game.mp4"] if split else [])
    assert r["layout"] == ("split" if split else "crop") and not r["note"]
    light, loud = levels(out, 600)
    assert len(light) == 150
    before, after = (light[30] > 128, light[90] > 128), (loud[30] > 5, loud[90] > 5)
    assert before == after == ((False, True) if ss == 4.0 else (True, False))
    turn = next(i for i in range(31, 150) if (light[i] > 128) != before[0])
    turn_a = next(i for i in range(31, 150) if (loud[i] > 5) != before[0])
    assert abs(turn - 60) <= 1 and abs(turn_a - 60) <= 2


@pytest.mark.slow
def test_low_frame_rate_and_a_recording_that_ends_early(cfg, tmp_path):
    ff("-f", "lavfi", "-i", "testsrc=s=640x360:r=6:d=6", "-f", "lavfi", "-i", "sine=d=3", *STEREO, tmp_path / "slow.mp4")
    for ss in (0.0, 3.0):                                     # sound ends early; picture and sound both end early
        cutter.render(tmp_path / "slow.mp4", ss, 5.0, tmp_path / "c.mp4", tmp_path / "t.jpg", tmp_path / "w", cfg, [])
        v, a = cutter.probe(tmp_path / "c.mp4")["streams"]
        assert int(v["nb_frames"]) == 150 and abs(float(v["duration"]) - float(a["duration"])) < 0.1
    with pytest.raises(RuntimeError):
        cutter.render(tmp_path / "slow.mp4", 30.0, 5.0, tmp_path / "c.mp4", tmp_path / "t.jpg", tmp_path / "w", cfg, [])


@pytest.mark.skipif(not shutil.which("setpriv"), reason="needs setpriv (Linux)")
def test_ffmpeg_dies_with_a_killed_clipper(tmp_path):
    fake = tmp_path / "ffmpeg"
    fake.write_text(f"#!/bin/sh\necho $$ > {shlex.quote(str(tmp_path / "pid"))}\nexec sleep 60\n")
    fake.chmod(0o755)
    code = ("import sys; from pathlib import Path; from clipper import platform_utils as pu; pu.configure_ffmpeg(slot_dir=sys.argv[2])\n"
            "pu.run_ffmpeg(pu.low_priority_cmd([sys.argv[1], '-i', 'x', 'y']))")
    p = subprocess.Popen([sys.executable, "-c", code, str(fake), str(tmp_path)])
    end = time.time() + 45
    while time.time() < end and not ((tmp_path / "pid").exists() and (tmp_path / "pid").read_text().strip()):
        time.sleep(0.05)
    pid = int((tmp_path / "pid").read_text())
    p.kill()
    p.wait()
    end = time.time() + 10
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    os.kill(pid, 9)
    pytest.fail("ffmpeg outlived the clipper")


# ------------------------------------------------------------------------------ text
def test_one_very_long_word_is_shrunk_to_the_frame(cfg, tmp_path):
    from PIL import Image
    for text in ("SUPERCALIFRAGILISTICEXPIALIDOCIOUS", "OH KHATARNAAAAAAAAAAAAAAK", "अंतरराष्ट्रीयप्रतियोगिताविश्वविद्यालय"):
        for size in (64, 96):
            assert Image.open(caps.render_png(text, caps.load_font("", size), caps.WHITE, tmp_path / "c.png")).width <= 1000


def test_every_caption_is_on_screen_for_a_moment():
    words = [("a", 1, 1.2), ("b", 1, 1.2), ("c", 1, 1.2), ("d", 1, 1.2), ("e", 1.3, 1.5), ("f", 1.31, 1.4), ("g", 1.31, 1.4), ("h", 1.31, 1.4)]
    got = caps.chunk_words(words, 3)
    assert " ".join(t for t, _, _ in got) == "A B C D E F G H"
    assert all(e - s >= 0.2 for _, s, e in got) and all(got[i][2] <= got[i + 1][1] for i in range(len(got) - 1))


def test_hindi_watermark_has_real_letters(tmp_path):
    def png(text):
        return watermark.render_png(text, tmp_path / "w.png")[0].read_bytes()
    assert png("@कखग") != png("@गकख") and png("@क") != png("#क") and png("क Ab") != png("क Cd")
