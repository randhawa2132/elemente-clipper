"""Transcripts: sounds go to the judge and never into captions, the same audio is sent once, one notice while they fail."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest
from test_names import ctx, reply

from clipper import ai, brain, captions, cutter, notify, vod
from clipper import config as C
from clipper.store import Store

ANSWER = {"language_code": "hin", "language_probability": 0.97, "words": [
    {"text": "arre", "type": "word", "start": 1.0, "end": 1.3}, {"text": " ", "type": "spacing", "start": 1.3, "end": 1.4},
    {"text": "(laughter)", "type": "audio_event", "start": 2.0, "end": 3.0}, {"text": "[screaming]", "type": "word", "start": 4.0, "end": 5.0},
    {"text": "(footsteps)", "type": "audio_event", "start": 6.0, "end": 7.0}, {"text": "bhai", "type": "word", "start": 8.0, "end": 8.4}]}


@pytest.fixture
def eleven(cfg, monkeypatch, tmp_path):
    """A fake ElevenLabs. box["fail"] = (code, body) or an exception."""
    box = {"calls": [], "fail": None, "sent": []}

    def urlopen(req, timeout=0):
        box["calls"].append(b"".join(req.data))
        f = box["fail"]
        if isinstance(f, Exception):
            raise f
        if f:
            raise urllib.error.HTTPError(req.full_url, f[0], "no", {}, io.BytesIO(f[1].encode()))
        return io.BytesIO(json.dumps(ANSWER).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(captions, "find_bin", lambda n: None)
    monkeypatch.setattr(captions, "_elevenlabs_key", lambda: "k")
    monkeypatch.setattr(captions, "_full_cfg", lambda: cfg)
    monkeypatch.setattr(notify, "send", lambda c, event, title, msg, **k: box["sent"].append((event, msg)))
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFFone")
    box["run"] = lambda info=None, data=b"RIFFone", lang="hi": (wav.write_bytes(data), captions.transcribe(wav, cfg.captions, tmp_path, lang, info=info))[1]
    return box


def test_sounds_are_kept_apart_from_the_words(eleven):
    info = {}
    assert [w[0] for w in eleven["run"](info)] == ["arre", "bhai"] and b'name="tag_audio_events"\r\n\r\ntrue' in eleven["calls"][0]
    assert [e[0] for e in info["events"]] == ["(laughter)", "[screaming]", "(footsteps)"]
    assert (info["lang"], info["sure"]) == ("hi", 0.97) and [w[0] for w in info["raw"]] == ["arre", "bhai"]
    info = {}
    eleven["run"](info, lang="en")
    assert len(eleven["calls"]) == 1 and b"language_code" not in eleven["calls"][0]        # it always tells us what it hears


def test_the_same_audio_is_sent_once(eleven):
    one, two = {}, {}
    assert eleven["run"](one) == eleven["run"](two) and len(eleven["calls"]) == 1
    assert [tuple(e) for e in two["events"]] == one["events"] and two["lang"] == "hi"
    eleven["run"](data=b"RIFFtwo")
    assert len(eleven["calls"]) == 2
    for f in (C.data_dir() / "stt_cache").glob("*.json"):
        f.write_text("{broken")
    assert eleven["run"]() and len(eleven["calls"]) == 3


def test_old_answers_are_deleted(eleven):
    import os
    eleven["run"]()
    f = next((C.data_dir() / "stt_cache").glob("*.json"))
    os.utime(f, (1, 1))
    eleven["run"](data=b"RIFFtwo")
    assert not f.exists() and len(list((C.data_dir() / "stt_cache").glob("*.json"))) == 1


@pytest.mark.parametrize("fail, says", [
    ((401, '{"detail":{"status":"quota_exceeded"}}'), "credits"), ((402, '{"detail":{"code":"insufficient_credits"}}'), "credits"), ((401, "invalid_api_key"), "refused the key"),
    ((403, ""), "refused the key"), ((429, ""), "too many"), ((500, ""), "not working"), (OSError("no route"), "could not be reached")])
def test_one_notice_until_the_next_good_answer(eleven, api, fail, says):
    def shown():
        return json.loads(api_get("/api/clips?status=pending"))["transcripts"]
    api_get = lambda p: api.get(p)[1]           # noqa: E731
    eleven["fail"] = None
    assert captions.stt_state() is None
    eleven["fail"] = fail
    assert eleven["run"]() == [] and eleven["run"]() == [] and says in captions.stt_state()["reason"]
    assert [e for e, _m in eleven["sent"]] == ["transcripts"] and not list((C.data_dir() / "stt_cache").glob("*"))
    real, urllib.request.urlopen = urllib.request.urlopen, REAL_OPEN
    try:
        assert says in shown()["reason"]
    finally:
        urllib.request.urlopen = real
    eleven["fail"] = None
    assert eleven["run"]() and captions.stt_state() is None


REAL_OPEN = urllib.request.urlopen


def test_one_refused_file_and_no_key(eleven, monkeypatch):
    eleven["fail"] = (422, "audio too short")
    assert eleven["run"]() == [] and captions.stt_state() is None
    monkeypatch.setattr(captions, "_elevenlabs_key", lambda: None)
    assert eleven["run"]() == [] and "No ElevenLabs key" in captions.stt_state()["reason"]
    assert "transcripts" in notify.IG_ALWAYS


def test_the_judge_hears_them(cfg):
    c = ctx(audio_events=[("(laughter)", 12.0, 13.0), ("(footsteps)", 20.0, 21.0)])
    assert "(laughter) t=12, (footsteps) t=20" in ai.build_prompt(c, cfg)
    cfg.senses.enabled = False
    brain.analyse_window(cfg, c, "none.mp4", 0, 60, [], None)
    assert c["senses_events"] == [{"t": 12.0, "label": "laughter", "s": 1.0}]
    assert brain.senses_for_clip(c, 10, 20)["why"] == [{"t": 2.0, "label": "laughter"}]
    assert "SOUNDS HEARD" not in ai.build_prompt(ctx(), cfg)


@pytest.fixture
def make(cfg, monkeypatch):
    """The cutter up to the render, with a fake AI that says no: the row then holds the decision."""
    seen = {}
    monkeypatch.setattr(cutter, "extract_wav", lambda src, ss, dur, wav: (wav.write_bytes(b"RIFFone"), seen.setdefault("wav", True))[1])
    monkeypatch.setattr(brain, "make_judge_sheet", lambda *a: 1 / 0)
    monkeypatch.setattr(ai, "run_claude", lambda cfg, prompt, **k: seen.update(prompt=prompt) or reply(post=False))
    cfg.senses.enabled = False
    st = Store(cfg.db_path)

    def go(**k):
        c = ctx(**k)
        cutter.analyse_and_render(cfg, st, "c1", c, "x.mp4", 0.0, 60.0)
        return c, json.loads(st.get("c1")["ai_json"]), seen
    return go


def test_a_clip_keeps_the_heard_language(eleven, make):
    c, d, seen = make()
    assert d["heard"] == {"lang": "hi", "sure": 0.97} and "(laughter) t=2" in seen["prompt"]
    assert not any("laugh" in w[0] for w in c["words"])


def test_a_transcribed_past_stream_is_not_sent_again(eleven, make):
    words, info = [("a", 5.0, 5.5), ("b", 101.0, 101.5), ("c", 159.9, 160.4), ("d", 99.8, 100.3)], {"events": [("(laughter)", 110.0, 111.0)], "lang": "hi", "sure": 0.9}
    given = vod._window_words(words, info, 100.0, 160.0)
    assert [(w, round(s, 1), round(e, 1)) for w, s, e in given[0]] == [("b", 1.0, 1.5), ("c", 59.9, 60.0), ("d", 0.0, 0.3)] and given[1]["events"] == [("(laughter)", 10.0, 11.0)]
    c, d, seen = make(given_words=given)
    assert not eleven["calls"] and "wav" not in seen and d["heard"]["sure"] == 0.9 and "(laughter) t=10" in seen["prompt"]
    make(given_words=([], {}))                                  # a silent part is not sent either
    assert not eleven["calls"]


def test_a_whole_stream_becomes_captions_window_by_window(eleven, make, cfg, monkeypatch):
    from clipper import hinglish
    cfg.captions.hindi = "english"
    monkeypatch.setattr(hinglish, "_ask_map", lambda c, p, items: {k: "english words" for k in items})
    raw = [("नमस्ते", i * 1.0, i + 0.4) for i in range(3600)]           # far over MAX_PHRASES
    c, _d, _s = make(given_words=vod._window_words(raw, {"raw": raw}, 1000.0, 1060.0))
    assert c["words"] and {w[0] for w in c["words"]} == {"english", "words"}


def test_the_whole_stream_stays_raw(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(captions, "_transcribe", lambda *a: [("नमस्ते", 0.0, 1.0)])
    monkeypatch.setattr(brain.subprocess, "run", lambda *a, **k: ((tmp_path / "full_audio.wav").write_bytes(b"x"), type("R", (), {"returncode": 0}))[1])
    assert brain.transcribe_full(cfg, "x", 10, tmp_path) == [("नमस्ते", 0.0, 1.0)]


def test_times_stay_right_after_missing_parts(cfg, monkeypatch, tmp_path):
    """Beeps at 1, 21 and 41 s in a .ts that has nothing from 5 to 20 and 25 to 40 s."""
    import struct
    import subprocess
    import wave
    ff, whole, src = ["ffmpeg", "-v", "error", "-y"], tmp_path / "whole.ts", tmp_path / "gaps.ts"
    subprocess.run([*ff, "-f", "lavfi", "-i", "color=black:s=160x90:r=10:d=45", "-f", "lavfi", "-i", "aevalsrc='if(between(mod(t,20),1,1.2),sin(2500*t),0)':d=45:s=48000",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-c:a", "aac", str(whole)], check=True)
    parts = b""
    for start, end in ((0, 5), (20, 25), (40, 45)):
        subprocess.run([*ff, "-ss", str(start), "-i", str(whole), "-t", str(end - start), "-c", "copy", "-output_ts_offset", str(start), str(tmp_path / "part.ts")], check=True)
        parts += (tmp_path / "part.ts").read_bytes()
    src.write_bytes(parts)
    heard = {}

    def listen(wav, *a):
        with wave.open(str(wav)) as w:
            d = struct.unpack(f"<{w.getnframes()}h", w.readframes(w.getnframes()))
        loud = [i / 100 for i in range(len(d) // 160) if max(map(abs, d[i * 160:i * 160 + 160])) > 5000]
        heard["at"] = [t for i, t in enumerate(loud) if not i or t - loud[i - 1] > 1]
        return []
    monkeypatch.setattr(captions, "_transcribe", listen)
    brain.transcribe_full(cfg, src, 45, tmp_path)
    assert [round(t) for t in heard["at"]] == [1, 21, 41]
    cfg.captions.enabled = cfg.audio.loudnorm = False
    clip = tmp_path / "clip.mp4"
    cutter.render(src, 20.0, 4.0, clip, tmp_path / "t.jpg", tmp_path / "work", cfg, [])           # starts right after a gap of 15 s
    wav = tmp_path / "clip.wav"
    subprocess.run([*ff, "-i", str(clip), "-ac", "1", "-ar", "16000", str(wav)], check=True)
    listen(wav)
    assert [round(t) for t in heard["at"]] == [1]


def test_long_audio_is_not_copied_and_old_answers_are_not_used(eleven):
    import os
    import tracemalloc
    big = b"\0" * 20_000_000
    tracemalloc.start()
    real = urllib.request.urlopen
    urllib.request.urlopen = lambda req, timeout=0: io.BytesIO(json.dumps(ANSWER).encode())
    try:
        eleven["run"](data=big)
        assert tracemalloc.get_traced_memory()[1] < 1.3 * len(big)
    finally:
        urllib.request.urlopen = real
        tracemalloc.stop()
    f = next((C.data_dir() / "stt_cache").glob("*.json"))
    os.utime(f, (1, 1))
    eleven["run"](data=big)
    assert len(eleven["calls"]) == 1


def test_the_janitor_drops_old_answers(cfg):
    import os
    import threading
    from clipper.janitor import Janitor
    f = C.data_dir() / "stt_cache" / "a.json"
    C.write_json_atomic(f, {})
    os.utime(f, (1, 1))
    Janitor(cfg, Store(cfg.db_path), threading.Event()).sweep()
    assert not f.exists()


def _w(text, start, end=1, kind="word"):
    return {"text": text, "type": kind, "start": start, "end": end}


@pytest.mark.parametrize("answer", [[], None, "x", {}, {"words": None}, {"words": "hello"}, {"words": [None]}, {"words": ["hi"]}, {"words": [_w("a", "abc")]}, {"words": [_w(5, 1)]},
                                    {"words": [_w("a", float("nan"))]}, TimeoutError("t"), "html"])
def test_a_broken_answer_never_loses_the_clip(eleven, make, monkeypatch, answer):
    def urlopen(req, timeout=0):
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(b"<html>" if answer == "html" else json.dumps(answer).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    c, d, _seen = make()
    assert c["words"] == [] and d["source"] == "ai" and captions.stt_state() and not list((C.data_dir() / "stt_cache").glob("*"))


def test_one_broken_word_costs_only_that_word(eleven, monkeypatch):
    data = {"language_code": 5, "language_probability": "high", "words": [_w("a", 1, None), None, _w("b", "2.0", 1)]}
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(json.dumps(data).encode()))
    info = {}
    assert eleven["run"](info) == [("a", 1.0, 1.0), ("b", 2.0, 2.0)] and info["sure"] == 0.0 and captions.stt_state() is None


@pytest.mark.parametrize("code, body, says", [(404, "", "model"), (400, '{"detail":{"status":"model_not_found"}}', "model"), (400, "invalid_model_id", "model")])
def test_a_wrong_model_gives_the_notice(eleven, code, body, says):
    eleven["fail"] = (code, body)
    assert eleven["run"]() == [] and says in captions.stt_state()["reason"]


def test_an_error_that_cannot_be_read(eleven, monkeypatch):
    class Body(io.BytesIO):
        def read(self, *a):
            raise TimeoutError("body")

    def urlopen(req, timeout=0):
        raise urllib.error.HTTPError("u", 500, "x", {}, Body())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert eleven["run"]() == [] and "not working" in captions.stt_state()["reason"]


@pytest.mark.parametrize("text", ['"abc"', "5", '{"words":5}', '{"words":[["a"]],"events":[]}', '{"words":[]}', "[]"])
def test_a_damaged_saved_answer_is_asked_again(eleven, text):
    eleven["run"]()
    next((C.data_dir() / "stt_cache").glob("*.json")).write_text(text)
    assert [w[0] for w in eleven["run"]()] == ["arre", "bhai"] and len(eleven["calls"]) == 2
