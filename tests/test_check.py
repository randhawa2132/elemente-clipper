"""The check on every finished video: a frozen start is found, a calm scene is not blamed, and a clip that fails twice is never posted."""
from __future__ import annotations

import json
import subprocess
import time

import numpy as np
import pytest

from clipper import captions, check, cutter, posting, senses
from test_pace import World


def scene(moves: float, n=90, still=(0, 0)):
    """n pictures with a small bright patch that moves; `still` = the pictures (from, to) that repeat the first of them."""
    v = np.full((n, 64, 90), 100, np.int16)
    for i in range(n):
        k = still[0] if still[0] <= i < still[1] else i
        v[i, 20:26, 20:26] = 100 + int(moves * (1 + np.sin(k)))
    return v


def test_only_the_recording_decides_what_is_frozen():
    assert check.frozen(scene(40), scene(40)) == ("", 0.0)
    why, start = check.frozen(scene(40, still=(0, 30)), scene(40))
    assert "stands still for 1.0 seconds at the start" in why and start == 1.0
    assert check.frozen(scene(40, still=(0, 30)), scene(40, still=(0, 30))) == ("", 1.0), "the stream itself stood still"
    assert check.frozen(scene(0.4), scene(0.9))[0] == "", "a calm scene that the encoder smoothed"
    assert check.frozen(scene(40, still=(0, 8)), scene(40))[0] == "", "under 0.3 seconds"
    assert "at second 2" in check.frozen(scene(40, still=(65, 85)), scene(40))[0]
    assert check.frozen(scene(40, still=(65, 78)), scene(40))[0] == "", "under half a second later on"


@pytest.fixture(scope="module")
def films(tmp_path_factory):
    d = tmp_path_factory.mktemp("films")
    run = lambda *a: subprocess.run([cutter.FFMPEG(), "-v", "error", "-y", *a], check=True)      # noqa: E731
    run("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=20", "-f", "lavfi", "-i", "sine=d=20", "-c:v", "libx264", "-preset", "ultrafast", "-g", "150", "-c:a", "aac", "-shortest", str(d / "s.ts"))
    run("-f", "lavfi", "-i", "mandelbrot=s=1080x1152:r=30", "-f", "lavfi", "-i", "sine=f=200", "-t", "8", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(d / "g.mp4"))
    return d


def make(cfg, films, monkeypatch, tmp_path, pre):
    monkeypatch.setattr(cutter, "PRE_ROLL", pre)
    r = cutter.render(films / "s.ts", 7.3, 6.0, tmp_path / "o.mp4", tmp_path / "o.jpg", tmp_path / "w", cfg, [("hello", 0.2, 0.9), ("there", 1.0, 1.6)], pieces=[films / "g.mp4"])
    return check.clip(tmp_path / "o.mp4", films / "s.ts", 7.3, 6.0, top=r["top"], bands=check.bands(r["cap_y"], 768))


@pytest.mark.slow
def test_a_real_frozen_top_is_found_above_moving_gameplay(cfg, films, monkeypatch, tmp_path):
    good = make(cfg, films, monkeypatch, tmp_path, 10.0)
    assert good["why"] == "" and good["frozen"] == 0 and len(good["loud"]) == 8
    assert "at the start, but the stream moves" in make(cfg, films, monkeypatch, tmp_path, 0.0)["why"]
    check.strip(tmp_path / "o.mp4", tmp_path / "opening" / "a.jpg")
    assert 2000 < (tmp_path / "opening" / "a.jpg").stat().st_size < 80000


@pytest.mark.slow
def test_made_once_more_and_then_held(cfg, films, monkeypatch, tmp_path):
    from clipper import ai, gameplay, thumbs
    w = World(cfg, monkeypatch)
    monkeypatch.setattr(gameplay, "take", lambda *a, **k: ([], "none"))
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: None)
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    monkeypatch.setattr(ai, "heuristic_range", lambda ctx, c: (7.3, 13.3))
    tries, real = [], cutter.render

    def render(*a, again=False, broken=1, **k):
        tries.append(again)
        monkeypatch.setattr(cutter, "PRE_ROLL", 10.0 if again and fixed else 0.0)
        return real(*a, again=again, **k)
    monkeypatch.setattr(cutter, "render", render)
    for cid, fixed in (("one", True), ("two", False)):
        ctx = cutter.make_ctx(cfg, "a", "youtube", "A", "", "", "u", {"channel": "a", "wall_ts": w.now, "source": "sound"}, "a")
        ctx.update(words=[], given_words=([], {}), note={"source": "ai", "banger": True, "score": 9})
        cutter.analyse_and_render(cfg, w.store, cid, ctx, films / "s.ts", 0.0, 20.0, no_ai=True)
        w.store._run("UPDATE clips SET score=9, ai_json=json_set(ai_json,'$.source','ai') WHERE id=?", (cid,))
    assert tries == [False, True, False, True]
    assert [n for n in w.notices if n in ("banger", "clip")] == ["banger"], "good news only about the clip that is good"
    why = {c["id"]: why for c, _p, why in posting.queue(cfg, w.acct(), w.store, w.now)}
    assert why["one"] == "" and "stands still" in why["two"] and "made it twice" in why["two"]
    r = posting.post_now(cfg, w.store, "two", ["yt-a"], queue=True)
    assert not r["accepted"] and "stands still" in r["rejected"][0]["reason"], "also not by hand"
    assert check.kept(cfg, "one").exists() and json.loads(w.store.get("one")["ai_json"])["check"]["why"] == ""


def test_the_warning_before_a_manual_post_has_its_number(cfg, monkeypatch):
    w = World(cfg, monkeypatch)
    assert posting.summary(cfg, w.store, w.acct(), w.now)["last_wall"] is None
    w.clip()
    w.worker.tick()
    assert abs(posting.summary(cfg, w.store, w.acct(), w.now)["last_wall"] - w.now) < 120


# ---------------------------------------------------------------- captions and the first picture
def test_no_caption_for_a_word_the_service_is_not_sure_about(cfg, monkeypatch, tmp_path):
    import io
    import urllib.request
    (tmp_path / "a.wav").write_bytes(b"x")
    say = lambda t, s, p: {"text": t, "type": "word", "start": s, "end": s + 0.4, "logprob": p}      # noqa: E731
    body = json.dumps({"language_code": "en", "language_probability": 0.9, "words": [say("this", 0, -0.02), say("city", 0.5, -0.1), say("ingak", 1.0, -1.6), say("smells", 1.5, -0.3)]})
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body.encode()))
    for _ in range(2):                      # the second time from the saved answer
        info: dict = {}
        words = captions._transcribe_elevenlabs(tmp_path / "a.wav", cfg.captions, "k", 10, info)
        assert [w[0] for w in words] == ["this", "city", "ingak", "smells"], "the AI still reads every word"
        assert [w[0] for w in captions.sure_words(words, info["unsure"])] == ["this", "city", "smells"]


def test_the_start_moves_to_open_eyes_but_never_into_a_word(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(senses, "_probe", lambda p: (1920, 1080, 60.0))
    up = lambda *times: monkeypatch.setattr(senses, "faces", lambda src, start, dur, **k: [      # noqa: E731
        {"faces": [{"down": 0.1 if any(abs(start + i / 8 - t) < 0.07 for t in times) else 0.9}]} for i in range(int(dur * 8))])
    go = lambda words, lo=5, hi=30: cutter.on_a_face(cfg, tmp_path, 0.0, 10.0, 20.0, [0.4, 0.1, 0.2, 0.3], words, lo, hi)      # noqa: E731
    talk = [("before", 8.0, 9.6), ("first", 10.4, 10.8)]
    up(10.0)
    assert go(talk) == (10.0, "yes")
    up(9.75, 10.75)
    assert go(talk) == (9.75, "moved"), "10.75 would cut the first word"
    up(9.5, 10.75)
    assert go(talk) == (10.0, ""), "both would cut a word"
    up(10.25)
    assert go(talk) == (10.25, "moved") and go(talk, lo=9.9) == (10.0, "")


def faint(level: float, n=60, grain=3.0, seed=3):
    """A dark film: strong grain, and a spot that gets lighter by `level` over the time."""
    rnd = np.random.default_rng(seed)
    v = np.full((n, 40, 90), 20.0) + rnd.normal(0, grain / 10, (n, 40, 90))
    v[:, 10:14, 10:14] += np.linspace(0, level, n)[:, None, None]
    return v.round().astype(np.int16)


def test_a_frozen_dark_film_is_found_and_a_calm_one_is_not_refused():
    stands = np.repeat(faint(0)[:1], 60, axis=0)
    assert "stands still for 2.0 seconds at the start" in check.frozen(stands, faint(3.2))[0], "it moves by 3 grey levels only"
    assert check.frozen(stands, faint(1.6))[0] == "", "so little is not told from a calm scene"
    half = np.repeat(faint(0)[:1], 60, axis=0) + (faint(3.2, grain=0) - 20) // 3
    assert check.frozen(half.astype(np.int16), faint(3.2))[0] == "", "the clip follows, the encoder made it weaker"
