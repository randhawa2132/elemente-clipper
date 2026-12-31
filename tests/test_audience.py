"""The setup in use, the language checks of every clip, and separate results for separate viewers."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from test_names import ctx, reply
from test_transcripts import eleven, make  # noqa: F401

from clipper import accounts, ai, audience, captions, names, niches, posting, storage, trends
from clipper import config as C
from clipper.store import Store

CANADA = """name = "Canada"
[audience]
country = "CA"
audio = "en"
text = "english"
likes = ["gaming", "irl"]
tz = "America/Toronto"
[ai]
title_mix = {english = 100}
"""


@pytest.fixture
def canada(cfg):
    d = niches._dirs(cfg)[1] / "canada"
    d.mkdir(parents=True)
    (d / "pack.toml").write_text(CANADA)
    cfg.niche.default = "canada"
    return cfg


def heard(lang, sure=0.97, text=""):
    return {"lang": lang, "sure": sure, "raw": [(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(text.split())]}


HI = "अरे भाई ये क्या कर दिया तूने आज फिर से देख"
EN = "what are you doing bro this is so bad look at him go"


def test_an_old_installation_is_the_india_setup(cfg):
    a = audience.current(cfg)
    assert (a["id"], a["hears"], a["text"], a["unheard"]) == ("indian-gaming", ["hi", "en"], "hinglish", "post")
    cfg.captions.hindi = "english"
    assert audience.current(cfg)["text"] == "english"


def test_a_new_setup(canada):
    a = audience.current(canada)
    assert (a["id"], a["hears"], a["text"], a["titles"], a["unheard"]) == ("canada", ["en"], "english", ["english"], "hold")


@pytest.mark.parametrize("h, want", [
    (heard("hi", text=HI), ""), (heard("en", text=EN), ""), (heard("pa", text="ਕੀ ਕਰ ਰਿਹਾ ਹੈ ਤੂੰ ਯਾਰ"), "wrong"), (heard("te", text=EN), "wrong"), (heard("ur", text=HI), ""), (heard("ur", text="یہ کیا کر دیا تم نے آج پھر"), ""), (heard("hi", text=HI + " ਕੀ ਕਰ"), ""),
    (heard("pa", 0.5, EN), ""), (heard("te", 0.6, EN), "wrong"), (heard("te", 0.59, EN), ""), (heard("ur", 0.6, HI), ""), (heard("hi", 0.5, HI), ""), ({}, ""), (heard("hi", text="ਕੀ ਕਰ ਰਿਹਾ ਹੈ ਤੂੰ ਯਾਰ"), "wrong")])
def test_india_speech(cfg, h, want):
    assert audience.speech(audience.current(cfg), h, 0, 60)[0] == want


@pytest.mark.parametrize("h, want", [(heard("en", text=EN), ""), (heard("hi", text=HI), "wrong"), (heard("en", 0.6, EN), "unsure"), ({}, "unsure"),
                                     (heard("en", text=HI), "wrong"), (heard("en", text="arre bhai kya kar raha hai tu yaar dekh na"), "wrong")])
def test_canada_speech(canada, h, want):
    assert audience.speech(audience.current(canada), h, 0, 60)[0] == want


def test_a_change_of_language_inside_the_window(canada):
    a, h = audience.current(canada), heard("en", text=EN + " " + EN + " " + HI)
    assert audience.speech(a, h, 0, 10) == ("", "") and audience.speech(a, h, 12.9, 20)[0] == "wrong"


def test_titles_and_captions():
    assert audience.text_ok("He really did that 😂 #shorts @CarryMinati", ["english"]) and not audience.text_ok("Bhai ye kya kar diya tune", ["english"])
    assert not audience.text_ok("ये क्या हो गया", ["english"]) and audience.text_ok("ये क्या हो गया", ["hindi"]) and audience.text_ok("CarryMinati", ["hinglish"])
    said = [(w, 0, 1) for w in "ਕੀ ਕਰ ਰਿਹਾ hello".split()]
    assert not audience.captions_ok(said, "hinglish") and audience.captions_ok([(w, 0, 1) for w in EN.split()], "english")
    assert not audience.captions_ok([("भाई", 0, 1)], "english") and audience.captions_ok([("भाई", 0, 1)], "hindi")


def test_wrong_speech_costs_no_ai(eleven, make, monkeypatch, canada):  # noqa: F811
    monkeypatch.setattr(captions, "_transcribe", lambda wav, c, w, lang, t, info: info.update(lang="te", sure=0.95, events=[]) or [("hello", 1.0, 2.0)] * 8)
    _c, d, seen = make()
    assert "prompt" not in seen and d["source"] == "language" and "Telugu" in d["reason"] and d["audience"]["id"] == "canada"


def test_india_makes_wrong_speech_but_holds_it(eleven, make, monkeypatch, st):  # noqa: F811
    monkeypatch.setattr(captions, "_transcribe", lambda wav, c, w, lang, t, info: info.update(lang="te", sure=0.95, events=[], raw=[]) or [("hello", 1.0, 2.0)] * 8)
    _c, d, seen = make()
    assert "prompt" in seen and "they speak Telugu" in d["audience"]["held"] and d["source"] == "ai"
    acct = {"id": "a"}
    assert "Telugu" in audience.why_not(acct, st.get("c1"), d)


def test_a_few_stray_words_hold_nothing():
    said = [(w, 0, 1) for w in (EN + " ਕੀ ਕਰ").split()]
    assert audience.captions_ok(said, "hinglish") and audience.text_ok("What did Carry do ਕੀ", ["english"]) and not audience.text_ok("ਕੀ", ["english"])


def clip(cfg, st, cid, setup=None, held="", title="Bhai ye kya kar diya", titles=("hinglish", "english", "hindi"), **more):
    st.add_clip(cid, "x", "clip.mp4", "", title, "He did it" + chr(10) * 2 + "#shorts", {}, stream_key="twitch-x", score=8.0, audience=setup, ai_json=json.dumps(
        {"source": "ai", "audience": {"id": setup or audience.DEFAULT, "hears": ["hi", "en"], "text": "hinglish", "titles": list(titles), "held": held, "ask": "language they speak" in held}}), **more)
    return st.get(cid)


def account(cfg):
    return accounts.add_youtube(cfg, name="Main", account_id="yt-main", credentials_json="{}", mode="auto")


@pytest.fixture
def st(cfg, monkeypatch):
    monkeypatch.setattr(storage, "clip_video", lambda c, clip: Path("clip.mp4"))
    return Store(cfg.db_path)


def test_unclear_speech_waits_for_the_user(cfg, st, api):
    acct = account(cfg)
    c = clip(cfg, st, "c1", held="we could not tell which language they speak")
    assert posting.eligible(cfg, acct, c, st, time.time(), [])[1] == "we could not tell which language they speak"
    row = json.loads(api.get("/api/clips?status=pending")[1])["clips"][0]
    assert row["ask_lang"] == "Hindi or English" and "language" in row["held"]
    assert api.post("/api/clips/c1/language")[0] == 200 and api.post("/api/clips/c1/language")[0] == 409
    assert "language" not in posting.eligible(cfg, acct, st.get("c1"), st, time.time(), [])[1]


def test_an_edited_title_is_checked_again(canada, st):
    acct = {**account(canada), "audience": "canada"}
    c = clip(canada, st, "c1", "canada", title="He really did that", titles=["english"])
    assert not audience.why_not(acct, c, json.loads(c["ai_json"]))
    assert audience.why_not(acct, {**c, "title": "Bhai ye kya kar diya tune"}, json.loads(c["ai_json"])) == "the title is not in English"


def test_clips_go_only_to_accounts_with_the_same_viewers(canada, st):
    acct = accounts.update(canada, account(canada)["id"], {"audience": audience.DEFAULT})[0]
    assert "other viewers" in posting.eligible(canada, acct, clip(canada, st, "c1", "canada"), st, time.time(), [])[1]
    assert "other viewers" in posting._manual_block(canada, st, acct, st.get("c1"))
    assert accounts.update(canada, acct["id"], {"audience": "canada"})[0]["audience"] == "canada"
    with pytest.raises(ValueError):
        accounts.update(canada, acct["id"], {"audience": "nowhere"})


def test_learned_names_stay_with_their_viewers(cfg, canada):
    names.save(cfg, "Shroud", kind="creator")
    assert "Shroud" in names.load(cfg, niches.get(cfg))
    cfg.niche.default = "indian-gaming"
    assert "Shroud" not in names.load(cfg, niches.get(cfg))


def test_results_and_last_run_stay_apart(canada, st):
    C.write_json_atomic(trends._p(canada, "latest.json"), {"niche": "indian-gaming", "new_queries": ["bgmi"], "niches": {"canada": {"x": 1}}})
    assert trends._prev_run(canada, "canada") == {"niches": {"canada": {"x": 1}}} and trends._prev_run(canada, "indian-gaming")["new_queries"] == ["bgmi"]


def test_a_hindi_title_for_english_viewers_is_written_again(canada, monkeypatch):
    asked = []
    monkeypatch.setattr(ai, "run_claude", lambda c, p, **k: asked.append(p) or {"proof": "", "title": "He really lost it on stream"})
    c = ctx(audience=audience.current(canada), lang="en", said=EN, stream_title="live", niche="canada")
    d = ai.check_title(canada, c, ai.validate(reply(title="Bhai ye kya kar diya tune", subjects=[]), c, canada))
    assert d["title"] == "He really lost it on stream" and "Write it in" in asked[0]


# ---------------------------------------------------------------------------------- the reviewer's findings
def test_an_import_is_checked_too(canada, st):
    acct = {**account(canada), "audience": "canada"}
    imp = {"origin": "tiktok", "auto_post": acct["id"], "titles": ["english"]}
    ask = lambda c: posting.eligible(canada, acct, c, st, time.time(), [])      # noqa: E731
    assert ask(clip(canada, st, "ok", "canada", title="He really did that", **imp))[0]
    assert "not in English" in ask(clip(canada, st, "t", "canada", **imp))[1]
    assert "not complete" in ask(clip(canada, st, "c", "canada", title="He did", held="the captions are not complete in English", **imp))[1]
    assert "other viewers" in ask(clip(canada, st, "s", title="He did", **imp))[1]


def test_yes_is_only_for_speech(cfg, st, api):
    account(cfg)
    clip(cfg, st, "c1", held="the captions are not complete in Hinglish")
    row = json.loads(api.get("/api/clips?status=pending")[1])["clips"][0]
    assert row["ask_lang"] == "" and row["lang_held"] is True and api.post("/api/clips/c1/language")[0] == 409


def test_yes_does_not_hide_broken_captions(cfg, st):
    clip(cfg, st, "c1")
    d = json.loads(st.get("c1")["ai_json"])
    d["audience"] = audience.stamp(audience.current(cfg), "they speak Telugu", "the captions are not complete in Hinglish")
    st.set_ai_json("c1", json.dumps(d))
    assert audience.confirm(st, "c1") and "captions" in audience.why_not({}, st.get("c1"), json.loads(st.get("c1")["ai_json"]))


def test_no_yes_on_a_clip_that_is_too_old(cfg, st, api):
    account(cfg)
    clip(cfg, st, "c1", held="we could not tell which language they speak", created_wall=time.time() - 90 * 3600)
    row = json.loads(api.get("/api/clips?status=pending")[1])["clips"][0]
    assert row["ask_lang"] == "" and "older than" in row["held"]


def test_fancy_letters_are_letters():
    assert audience.text_ok("𝗖𝗮𝗿𝗿𝘆 𝗱𝗶𝗱 𝗶𝘁 𝗮𝗴𝗮𝗶𝗻 😂", ["english"]) and not audience.text_ok("𝗕𝗵𝗮𝗶 𝘆𝗲 𝗸𝘆𝗮 𝗸𝗮𝗿 𝗱𝗶𝘆𝗮 𝘁𝘂𝗻𝗲", ["english"])


def test_the_start_page_has_one_line_for_them(api):
    assert "lang_held" in api.get("/")[1].split("function needs")[1][:6000]


def test_urdu_letters_become_hinglish_captions(cfg, monkeypatch):
    said = [(w, i, i + 1) for i, w in enumerate("یہ کیا کر دیا bro".split())]
    monkeypatch.setattr(captions, "_full_cfg", lambda: cfg)
    monkeypatch.setattr(ai, "run_claude_raw", lambda c, p: json.dumps(dict(zip("یہ کیا کر دیا".split(), "ye kya kar diya".split()))))
    out = captions.captions_of(said, cfg.captions)
    assert [w[0] for w in out] == "ye kya kar diya bro".split() and audience.captions_ok(out, "hinglish")
    monkeypatch.setattr(ai, "run_claude_raw", lambda c, p: (_ for _ in ()).throw(RuntimeError("down")))
    out = captions.captions_of(said, cfg.captions)
    assert not audience.captions_ok(out, "hinglish") and "Urdu letters" in audience.captions_why(out, "hinglish")
