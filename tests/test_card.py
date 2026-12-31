"""Renders on the NVIDIA card: when it is used, what happens when it fails, and that the picture stays the same."""
from __future__ import annotations

import shutil
import subprocess
import types

import pytest

from clipper import cutter
from clipper import platform_utils as pu

PLAIN = {"codec_type": "video", "pix_fmt": "yuv420p", "color_space": "bt709", "color_range": "tv"}


@pytest.fixture(autouse=True)
def fresh():
    pu.reset_encoder_cache()
    yield
    pu.reset_encoder_cache()


def test_only_plain_sources_go_to_the_card():
    can = lambda **k: cutter._card_can({"streams": [{"codec_type": "audio"}, {**PLAIN, **k}]})  # noqa: E731
    assert can() and can(color_space="unknown") and can(side_data_list=[{"rotation": 0}])
    assert not can(pix_fmt="yuv420p10le") and not can(color_space="smpte170m") and not can(color_range="pc")
    assert not can(side_data_list=[{"rotation": -90}]) and not cutter._card_can({})


def test_card_graph_has_the_same_positions():
    a = (768, [("a.png", 1, 2)], 2, True)
    g, sound = cutter.build_filter(*a, crops=(0, 1), tag=True, card=True)
    n, plain = cutter.build_filter(*a, crops=(0, 1), tag=True)
    assert sound and "hwupload_cuda" not in g                                    # that one opens a new device for every picture
    for x in ("overlay{}=(W-w)/2:768-h/2:enable='gte(t,1.000)*lt(t,2.000)'", "overlay{}=48:150", "crop=1080:1152:0:(ih-oh)*0", "crop=1080:1152:0:(ih-oh)*1"):
        assert x.format("_cuda") in g and x.format("") in n
    assert sound == plain and "cuda" not in n + sound    # the sound is not touched


def runner(monkeypatch, broken):
    seen = []

    def run(cmd, what="", **k):
        kind = cmd[-1]
        seen.append(kind)
        return types.SimpleNamespace(returncode=int(kind in broken), stderr="CUDA_ERROR_OUT_OF_MEMORY", stdout="")
    monkeypatch.setattr(pu, "run_ffmpeg", run)
    monkeypatch.setattr(pu, "hw_codec", lambda cfg: "h264_nvenc")
    return seen, lambda: pu.run_encode(None, lambda hw: ["nvenc" if hw else "x264"], card=lambda: ["card"]).returncode


def test_card_first_then_the_normal_way(monkeypatch):
    broken = set()
    seen, go = runner(monkeypatch, broken)
    assert go() == 0 and seen == ["card"]
    broken.add("card")
    assert go() == 0 and seen == ["card", "card", "nvenc"]
    broken.add("nvenc")
    seen.clear()
    assert go() == 0 and seen == ["card", "nvenc", "x264"]


@pytest.mark.parametrize("code", [-11, 139])
def test_a_crash_on_the_card_goes_straight_to_software_without_a_second_try(monkeypatch, code):
    seen = []

    def run(cmd, **k):
        seen.append(cmd[-1])
        return types.SimpleNamespace(returncode=code if cmd[-1] == "card" else 0, stderr="", stdout="")
    monkeypatch.setattr(pu.subprocess, "run", run)
    monkeypatch.setattr(pu.time, "sleep", lambda s: pytest.fail("waited before the next try"))
    monkeypatch.setattr(pu, "hw_codec", lambda cfg: "h264_nvenc")
    r = pu.run_encode(None, lambda hw: ["nvenc" if hw else "x264"], card=lambda: ["card"])
    assert r.returncode == 0 and seen == ["card", "x264"]


def test_card_rests_an_hour_after_two_failures_in_a_row(monkeypatch):
    broken = {"card"}
    seen, go = runner(monkeypatch, broken)
    go(), broken.clear(), go(), broken.add("card"), go()
    assert seen.count("card") == 3                                               # one failure, a success, one failure: still in use
    go(), seen.clear(), go()
    assert seen == ["nvenc"]
    broken.clear()
    monkeypatch.setitem(pu._card, "until", 0.0)                                  # an hour later
    seen.clear(), go()
    assert seen == ["card"]


def test_two_busy_moments_far_apart_do_not_switch_the_encoder_off(monkeypatch):
    monkeypatch.setitem(pu._hw_failures, "h264_nvenc", 1)
    _, go = runner(monkeypatch, {"card"})
    assert go() == 0 and "h264_nvenc" not in pu._hw_failures


@pytest.mark.slow
@pytest.mark.skipif(not pu.probe_encoder("h264_nvenc"), reason="needs an NVIDIA card and an ffmpeg that can use it")
def test_same_picture_on_the_card(cfg, tmp_path, monkeypatch):
    src, game, tag = tmp_path / "s.mp4", tmp_path / "g.mp4", tmp_path / "tag.png"
    ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True)  # noqa: E731
    for f, size in ((src, "1280x720"), (game, "1080x1920")):
        ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=5", "-f", "lavfi", "-i", "sine=d=5", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_range", "tv", f)
    ff("-f", "lavfi", "-i", "color=c=red:s=200x60", "-frames:v", 1, tag)
    used, real, real_run = [], pu.run_encode, pu.run_ffmpeg

    def run_ffmpeg(cmd, what="", **k):
        r = real_run(cmd, what, **k)
        if what == "render" and want:
            used.append("card" if "cuda=card" in cmd and r.returncode == 0 else "other")
        return r
    monkeypatch.setattr(pu, "run_ffmpeg", run_ffmpeg)
    monkeypatch.setattr(pu, "run_encode", lambda *a, card=None, **k: real(*a, card=card if want else None, **k))
    outs = []
    for want in (True, False):
        out = tmp_path / f"{want}.mp4"
        r = cutter.render(src, 1.0, 3.0, out, tmp_path / "t.jpg", tmp_path / "w", cfg, [("hello", 0.5, 2.0)], face=[0.7, 0.6, 0.2, 0.3],
                          pieces=[game], crops=(1,), tag=tag)
        assert r["layout"] == "split" and not r["note"]
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", "scale=54:96:flags=area,format=rgb24", "-f", "rawvideo", "-"],
                             capture_output=True).stdout
        outs.append(raw)
    assert used == ["card"]                                                      # else the two pictures say nothing about the card
    a, b = outs
    assert len(a) == len(b) == 90 * 54 * 96 * 3
    assert sum(abs(x - y) for x, y in zip(a, b)) / len(a) < 3


@pytest.mark.slow
@pytest.mark.parametrize("split", [True, False], ids=["split", "alone"])
@pytest.mark.parametrize("first, second", [("640x360,1", "640x360,4/3"), ("640x360,1", "426x240,1"), ("426x240,1", "1280x720,1")],
                         ids=["pixel shape", "smaller", "larger"])
def test_recording_that_changes_in_the_middle(cfg, tmp_path, split, first, second):
    """With NVENC when it is there. Gameplay, tag, the late caption and the sound all go on after the change."""
    rec, game, tag, out = (tmp_path / n for n in ("live.ts", "g.mp4", "tag.png", "c.mp4"))
    ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True)  # noqa: E731
    with open(rec, "wb") as w:
        for i, (shape, colour) in enumerate(((first, "0x204020"), (second, "0x202060"))):
            size, sar = shape.split(",")
            ff("-f", "lavfi", "-i", f"color={colour}:s={size}:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4", "-vf", f"setsar={sar}", "-c:v", "libx264",
               "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_range", "tv", "-output_ts_offset", i * 4, tmp_path / f"{i}.ts")
            w.write((tmp_path / f"{i}.ts").read_bytes())
    ff("-f", "lavfi", "-i", "color=0x602020:s=1080x1152:r=30:d=8", "-f", "lavfi", "-i", "anullsrc", "-shortest", "-pix_fmt", "yuv420p", game)
    ff("-f", "lavfi", "-i", "color=yellow:s=200x60", "-frames:v", 1, tag)
    codes, real = [], pu.run_ffmpeg
    with pytest.MonkeyPatch.context() as m:
        m.setattr(pu, "run_ffmpeg", lambda *a, **k: (r := real(*a, **k), codes.append(r.returncode))[0])
        r = cutter.render(rec, 1.0, 6.0, out, tmp_path / "t.jpg", tmp_path / "w", cfg, [("hello", 0.2, 1.5), ("there", 4.0, 5.9)],
                          pieces=[game] if split else [], tag=tag)
    assert not any(pu.crashed(c) for c in codes) and not r["note"] and r["layout"] == ("split" if split else "crop")
    v = next(s for s in cutter.probe(out)["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"], v["sample_aspect_ratio"]) == (1080, 1920, "1:1") and not cutter.length_problem(out, 6.0, True)

    def look(t, x, y, w=20, h=20):
        px = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-vf", f"crop={w}:{h}:{x}:{y},format=rgb24",
                             "-f", "rawvideo", "-"], capture_output=True).stdout
        return [sum(px[i::3]) / (w * h) for i in range(3)], max(min(px[i:i + 2]) for i in range(0, len(px), 3))
    for t, strong in ((1.0, 1), (5.0, 2)):                                       # the change comes at 3 s
        rgb = look(t, 900, 400)[0]
        assert rgb.index(max(rgb)) == strong and rgb[strong] > 45
        assert min(look(t, 120, 170)[0][:2]) > 200                               # the yellow tag
        assert look(t, 240, r["cap_y"] - 40, 600, 80)[1] > 180                   # letters of the caption (white or yellow)
        low = look(t, 100, 1700)[0]
        assert low.index(max(low)) == (0 if split else strong)
    assert look(3.7, 240, r["cap_y"] - 40, 600, 80)[1] < 120                     # and none in between
    for t in (1.0, 3.5, 5.0):
        e = subprocess.run(["ffmpeg", "-ss", str(t), "-t", "0.8", "-i", str(out), "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
        assert float(e.split("mean_volume: ")[1].split()[0]) > -35


def test_every_graph_ends_with_one_pixel_shape():
    for card in (True, False):
        g = cutter.build_filter(768, [("a.png", 1, 2)], 1, True, tag=True, card=card)[0]
        assert "[tagged]setsar=1" in g and "[vout]" in g.split("[tagged]setsar=1")[1].split(";")[0]


def script(monkeypatch, answers):
    """run_encode with made-up ffmpeg answers: {kind: (exit code, stderr)}, everything else works. (tried, seconds allowed)."""
    seen, limits = [], []

    def run(cmd, what="", **k):
        seen.append(cmd[-1])
        limits.append(k["timeout"])
        code, err = answers.get(cmd[-1], (0, ""))
        if code == 124:
            raise pu.subprocess.TimeoutExpired(cmd, k["timeout"])
        return types.SimpleNamespace(returncode=code, stderr=err, stdout="")
    monkeypatch.setattr(pu, "run_ffmpeg", run)

    def go(cfg, check=None):
        seen.clear(), limits.clear()
        return pu.run_encode(cfg, lambda hw: ["nvenc" if hw else "x264"], card=lambda: ["card"], check=check)
    return seen, limits, go


NVENC = types.SimpleNamespace(clip=types.SimpleNamespace(encoder="nvenc"))
AUTO = types.SimpleNamespace(clip=types.SimpleNamespace(encoder="auto"))


def test_a_decoder_that_dies_in_the_middle_is_no_success(monkeypatch):
    seen, _, go = script(monkeypatch, {"card": (0, "[h264] hardware accelerator failed to decode picture")})
    assert go(NVENC).returncode == 0 and seen == ["card", "nvenc"]


def test_card_gets_less_time_and_a_hang_goes_straight_to_software(monkeypatch):
    seen, limits, go = script(monkeypatch, {"card": (124, "")})
    assert go(NVENC).returncode == 0 and seen == ["card", "x264"] and limits == [600, 1800]


def test_encoder_is_tried_again_after_an_hour(monkeypatch):
    answers = {"card": (1, ""), "nvenc": (1, "CUDA_ERROR_OUT_OF_MEMORY")}
    seen, _, go = script(monkeypatch, answers)
    go(NVENC), go(NVENC), go(NVENC)
    assert seen == ["x264"]
    answers.clear()
    now = pu.time.time()
    monkeypatch.setattr(pu.time, "time", lambda: now + 3700)
    assert go(NVENC).returncode == 0 and seen == ["card"]


def test_card_that_was_not_ready_at_the_start_is_probed_again_after_an_hour(monkeypatch):
    ready, probes = [], []
    monkeypatch.setattr(pu, "is_macos", lambda: False)
    monkeypatch.setattr(pu, "list_encoders", lambda ff: " V....D h264_nvenc x")
    monkeypatch.setattr(pu, "probe_encoder", lambda c, ff: probes.append(c) or bool(ready))
    assert pu.hw_codec(AUTO) is None and pu.hw_codec(AUTO) is None and len(probes) == 1
    ready.append(1)
    now = pu.time.time()
    monkeypatch.setattr(pu.time, "time", lambda: now + 3700)
    assert pu.hw_codec(AUTO) == "h264_nvenc"


def test_a_recording_that_changes_does_not_count_against_the_card(monkeypatch):
    seen, _, go = script(monkeypatch, {"card": (218, "Impossible to convert between the formats supported by the filter")})
    go(NVENC), go(NVENC), go(NVENC)
    assert seen == ["card", "nvenc"]


def test_wrong_length_is_a_failure_on_every_way(monkeypatch):
    seen, _, go = script(monkeypatch, {})
    r = go(NVENC, check=lambda: "" if seen[-1] == "x264" else "the picture is 4.0 s long, not 8.0")
    assert r.returncode == 0 and seen == ["card", "nvenc", "x264"]
    r = go(NVENC, check=lambda: "the picture is 4.0 s long, not 8.0")
    assert r.returncode != 0 and "4.0 s" in r.stderr


def test_length_problem(monkeypatch):
    has = {}
    monkeypatch.setattr(cutter, "probe", lambda p: {"streams": [{"codec_type": k, "duration": str(v)} for k, v in has.items()]})
    for has, sound, bad in (({"video": 8.0, "audio": 8.02}, True, ""), ({"video": 4.0, "audio": 8}, True, "picture"), ({"video": 8, "audio": 12}, True, "sound"),
                            ({"video": 8}, True, "sound"), ({"video": 8}, False, ""), ({}, False, "picture")):
        assert bad in cutter.length_problem("x", 8.0, sound) and bool(cutter.length_problem("x", 8.0, sound)) == bool(bad)


@pytest.mark.skipif(not (shutil.which("setpriv") and shutil.which("choom")), reason="Linux only")
def test_the_kernel_stops_ffmpeg_first_and_not_the_recording():
    r = pu.run_ffmpeg(["cat", "/proc/self/oom_score_adj"], capture_output=True, text=True)
    assert r.stdout.strip() == "1000"
