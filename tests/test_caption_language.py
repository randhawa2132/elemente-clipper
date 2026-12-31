"""Hindi speech in the captions: Hinglish, Hindi script or English, and never two scripts in one clip."""
from __future__ import annotations

import json

import pytest

from clipper import ai, brain, captions, hinglish, niches

SPEECH = [("भाई", 0.0, 0.4), ("ये", 0.4, 0.6), ("game", 0.6, 1.0), ("देखो।", 1.0, 1.5), ("नहीं", 3.0, 3.5)]


@pytest.fixture
def answer(monkeypatch):
    box = {"reply": "", "calls": 0}

    def fake(cfg, prompt, image=None):
        box["calls"] += 1
        if isinstance(box["reply"], Exception):
            raise box["reply"]
        return json.dumps(box["reply"], ensure_ascii=False)
    monkeypatch.setattr(ai, "run_claude_raw", fake)
    return box


def text(words):
    return " ".join(w[0] for w in words)


def test_hinglish_is_the_default_and_needs_no_ai(cfg, answer):
    assert cfg.captions.hindi == "hinglish"
    answer["reply"] = RuntimeError("AI is down")
    out = hinglish.caption_words(SPEECH, cfg.captions.hindi, cfg)
    assert not hinglish.DEVANAGARI.search(text(out)) and out[0] == ("bhai", 0.0, 0.4)
    assert [w[1:] for w in out] == [w[1:] for w in SPEECH]


def test_hindi_script_also_writes_english_words_in_devanagari(cfg, answer):
    answer["reply"] = {"game": "गेम"}
    assert text(hinglish.caption_words(SPEECH, "hindi", cfg)) == "भाई ये गेम देखो। नहीं"
    answer["reply"] = {}                                     # a Latin word is left over: the whole clip becomes Hinglish
    assert not hinglish.DEVANAGARI.search(text(hinglish.caption_words(SPEECH, "hindi", cfg)))


def test_english_is_spread_over_each_phrase(cfg, answer):
    answer["reply"] = {"0": "Bro look at this game", "1": "No"}
    out = hinglish.caption_words(SPEECH, "english", cfg)
    assert text(out) == "Bro look at this game No"
    assert out[0][1] == 0.0 and out[4][2] == 1.5 and out[5] == ("No", 3.0, 3.5)
    answer["reply"] = {"0": "Bro look at this game"}         # a phrase is missing: Hinglish, not half and half
    assert "bhai" in text(hinglish.caption_words(SPEECH, "english", cfg))


@pytest.mark.parametrize("mode", ["hinglish", "hindi", "english"])
def test_english_speech_stays_english(cfg, answer, mode):
    words = [("what", 0.0, 0.3), ("happened", 0.3, 0.9)]
    assert hinglish.caption_words(words, mode, cfg) == words and answer["calls"] == 0


def test_transcribe_uses_the_setting(cfg, answer, monkeypatch, tmp_path):
    monkeypatch.setattr(captions, "_transcribe", lambda *a, **k: list(SPEECH))
    answer["reply"] = {"0": "Bro look at this game", "1": "No"}
    cfg.captions.hindi = "english"
    assert text(captions.transcribe(tmp_path / "x.wav", cfg.captions, tmp_path, "hi")).startswith("Bro look")
    cfg.captions.hindi = "hinglish"
    assert text(captions.transcribe(tmp_path / "x.wav", cfg.captions, tmp_path, "hi")).startswith("bhai")


@pytest.mark.parametrize("mode", ["hindi", "english"])
def test_a_failing_ai_is_asked_only_once(cfg, answer, mode):
    answer["reply"] = RuntimeError("timed out")
    assert "bhai" in text(hinglish.caption_words(SPEECH, mode, cfg)) and answer["calls"] == 1


@pytest.mark.parametrize("lang, mode, said, want, never", [
    ("hi", "hinglish", "bhai dekho", "Hinglish", "Devanagari"),
    ("hi", "hindi", "भाई देखो", "Devanagari", "Hinglish"),
    ("hi", "hindi", "bhai dekho", "Hinglish", "Devanagari"),           # the AI failed: the words decide, not the setting
    ("hi", "english", "bro look", "English translation", "Devanagari"),
    ("es", "hinglish", "mira esto", "Spanish", "Hindi"),
])
def test_prompts_name_the_form_the_transcript_really_has(cfg, lang, mode, said, want, never):
    cfg.captions.hindi = mode
    ctx = {"key": "k", "platform": "twitch", "display_name": "Speed", "handle": "speed", "game": "", "stream_title": "", "url": "u",
           "spike": {"source": "chat"}, "spike_rel": 20.0, "window_len": 60.0, "timeline": [], "lang": lang, "niche": "gaming",
           "words": [(w, i, i + 0.5) for i, w in enumerate(said.split())]}
    line = next(x for x in ai.build_prompt(ctx, cfg).splitlines() if "The transcript is automatic" in x).split("Single words")[0]
    assert want in line and never not in line

    seen = []
    words = [(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(said.split() * 30)]
    brain.transcript_scan(cfg, niches.get(cfg, "gaming"), words, 60.0, lang, ask=lambda p: seen.append(p) or "[]")
    line = next(x for x in seen[0].splitlines() if "The transcript is automatic" in x)
    assert want in line and never not in line
