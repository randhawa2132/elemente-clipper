"""Who and what a clip is about: the name list, the title check, titles in three languages, descriptions with checked handles."""
from __future__ import annotations

import json

import pytest

from clipper import ai, hinglish, names, niches, youtube
from clipper import config as C
from clipper.clean import has_profanity
from clipper.store import Store

SAID = "isko pata nahi hai kya main Saurabh Joshi hoon. bhai kya kar raha hai"


@pytest.fixture
def pack(cfg):
    return niches.get(cfg, "indian-gaming")


@pytest.fixture
def known(cfg, pack):
    return names.load(cfg, pack)


def ctx(**k):
    words = [(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(k.pop("said", SAID).split())]
    return {"key": "vod-youtube-carryislive", "platform": "youtube", "display_name": "CarryisLive", "handle": "carryislive", "game": "",
            "stream_title": "CARRYMINATI PLAYS SOURAV JOSHI GAME 😂", "url": "https://www.youtube.com/watch?v=cApAXPwAYVM", "niche": "indian-gaming",
            "spike": {"source": "chat"}, "spike_rel": 20.0, "window_len": 60.0, "timeline": [], "lang": "hi", "words": words, **k}


def reply(**k):
    return {"post": True, "score": 7, "start": 1, "end": 30, "title": "Carry got stopped for a riddle 😭", "description": "Police stop Carry.",
            "tags": ["CarryMinati"], "hashtags": ["#gaming"],
            "subjects": [{"name": "Sourav Joshi", "kind": "creator", "relation": "parody of", "in_clip": True}], **k}


# ---------------------------------------------------------------------------------------------- the list
@pytest.mark.parametrize("written, name", [
    ("Sourav Joshi", "Sourav Joshi"), ("saurabh joshi", "Sourav Joshi"), ("Sourabh Joshi", "Sourav Joshi"), ("सौरव जोशी", "Sourav Joshi"),
    ("Sourav Joshi Vlogs", "Sourav Joshi"), ("#SouravJoshi", "Sourav Joshi"), ("Sourav Joshi game", "Sourav Joshi"), ("CarryisLive", "CarryMinati"),
    ("carry", None), ("Sourav Joshi's brother", None), ("Joshi", None), ("carry on", None), ("fleet of cars", None), ("Rahul", None)])
def test_lookup(known, written, name):
    assert names.lookup(written, known) == name


def test_misheard_words_are_corrected_only_for_the_streams_subject(known):
    said = [("main", 0.0, 0.2), ("Saurabh", 0.2, 0.6), ("Joshi,", 0.6, 1.0), ("hoon", 1.0, 1.2)]
    assert names.fix_words(said, ["Sourav Joshi"], known) == [("main", 0.0, 0.2), ("Sourav", 0.2, 0.6), ("Joshi,", 0.6, 1.0), ("hoon", 1.0, 1.2)]
    assert names.fix_words(said, [], known) == said                         # could be anybody
    two = names.fix_words([("game", 0.0, 1.0), ("fleet!", 1.0, 2.0)], ["GamerFleet"], known)
    assert two == [("GamerFleet!", 0.0, 2.0)]                               # fewer words share the whole time


def test_subjects_need_proof(known):
    c = ctx(stream_title="road to 10M", said="aaj ka game dekho")
    got = names.subjects([{"name": "Sourav Joshi", "relation": "parody of", "in_clip": True}, {"name": "CarryMinati"}, "x", {"name": ""}], c, known)
    assert [(s["name"], s["sure"]) for s in got] == [("Sourav Joshi", False)] and names.main_subject(got) is None
    got = names.subjects([{"name": "Saurabh Joshi", "relation": "nonsense", "in_clip": True}], ctx(), known)
    assert got[0]["name"] == "Sourav Joshi" and got[0]["relation"] == "talking about" and got[0]["sure"]
    got = names.subjects([], ctx(), known)                                  # the AI forgot it: still the stream's theme
    assert got == [{"name": "Sourav Joshi", "kind": "creator", "relation": "stream theme", "in_clip": False, "sure": True}]
    got = names.subjects([{"name": "Lilyville", "kind": "game", "relation": "playing", "in_clip": True}], ctx(stream_title="LILYVILLE day 4"), known)
    assert got[0]["sure"]                                                   # new name, but written in the stream title


def test_own_entries_win_and_new_names_are_learned_once(cfg, pack):
    names.save(cfg, "Sourav Joshi", mention=False, junk=1)
    names.save(cfg, "Raistar", off=True)
    k = names.load(cfg, pack)
    assert k["Sourav Joshi"]["mention"] is False and k["Sourav Joshi"]["heard"] and "Raistar" not in k and "junk" not in k["Sourav Joshi"]
    assert names.learn(cfg, pack, "Tanvi Plays", "creator", "stream title") and not names.learn(cfg, pack, "TANVI PLAYS", "creator", "stream title")
    assert not names.learn(cfg, pack, "GTA", "game", "stream title")        # too short to be safe
    assert names.load(cfg, pack)["Tanvi Plays"]["kind"] == "creator"
    (cfg.data_dir / "names.json").write_text("{broken", encoding="utf-8")
    assert "Sourav Joshi" in names.load(cfg, pack)


# ---------------------------------------------------------------------------------------------- titles
def test_title_language():
    for t, want in (("Carry ne chacha ji ko jaga diya", "hinglish"), ("mera role kya tha??", "hinglish"), ("कैरी ने मैच जीत लिया", "hindi"),
                    ("Sourav Joshi बने Carry, बोले vlog कभी नहीं रुकेगा", "hindi"), ("bhai why did you stop at 29 😭", "english"),
                    ("3MG called it the most beautiful KO ever", "english"), ("", "english")):
        assert hinglish.language(t) == want, t


def test_fix_title_keeps_hindi_whole_and_drops_hindi_abuse():
    c = ctx(seo=None)
    assert ai.fix_title("कैरी ने सौरव जोशी की नकल की #हिंदी @carry 😂😂", c) == "कैरी ने सौरव जोशी की नकल की carry 😂"
    assert not has_profanity(ai.fix_title("Carry bola behenchod kya hai", c))
    assert has_profanity("chutiya") and not has_profanity("ganda pahaad, London, laddu, gandhi")
    long = ai.fix_title("कैरी ने " * 20, c)
    assert len(long) <= 60 and long.split()[-1] in ("कैरी", "ने")


@pytest.fixture
def ask(monkeypatch):
    box = {"title": "Carry ne Sourav Joshi ki nakal utaari 😂", "prompts": []}

    def fake(cfg, prompt, stop=None, image=None, raw=False):
        box["prompts"].append(prompt)
        if isinstance(box["title"], Exception):
            raise box["title"]
        return {"title": box["title"]}
    monkeypatch.setattr(ai, "run_claude", fake)
    return box


def test_title_without_the_subject_is_asked_again_once(cfg, ask):
    c = ctx()
    d = ai.check_title(cfg, c, ai.validate(reply(), c, cfg))
    assert d["title"] == "Carry ne Sourav Joshi ki nakal utaari 😂" and d["title_before"].startswith("Carry got stopped")
    assert d["title_lang"] == "hinglish" and len(ask["prompts"]) == 1 and "does not name Sourav Joshi" in ask["prompts"][0]
    ask["title"] = "Carry and a riddle"                                     # no better: the first title stays, no third try
    d = ai.check_title(cfg, c, ai.validate(reply(), c, cfg))
    assert d["title"].startswith("Carry got stopped") and len(ask["prompts"]) == 2
    ask["title"] = RuntimeError("claude is down")
    assert ai.check_title(cfg, c, ai.validate(reply(), c, cfg))["title"].startswith("Carry got stopped")


@pytest.mark.parametrize("change", [
    {"title": "Carry becomes Sourav Joshi for a day"}, {"title": "कैरी बना सौरव जोशी"},
    {"subjects": [{"name": "Sourav Joshi", "relation": "stream theme", "in_clip": False}]},     # only the stream's theme
    {"post": False}, {"score": 2}])
def test_no_second_question_when_the_title_is_fine_or_unused(cfg, ask, change):
    c = ctx()
    ai.check_title(cfg, c, ai.validate(reply(**change), c, cfg))
    assert not ask["prompts"]


def test_titles_do_not_repeat_wording_pattern_or_emoji(cfg, known):
    c = ctx(subjects=[], recent_titles=["कैरी ने दोस्त को हरा दिया 😭"] + [f"Carry does thing {i} 😭" for i in range(9)])
    assert "nearly the same" in ai.title_problems("कैरी ने दोस्त को हरा दिया", c, known)[2]
    assert "starts with carry" in ai.title_problems("Carry finds a door", c, known)[1]
    assert ai.title_problems("the door Carry opened all along", c, known) == {}
    assert ai._drop_worn_emoji("new one 😭", c["recent_titles"]) == "new one" and ai._drop_worn_emoji("new one 🧠", c["recent_titles"]) == "new one 🧠"


def test_prompt_asks_for_subjects_and_the_language_that_is_due(cfg):
    c = ctx(recent_titles=["Carry ne kya kiya", "Fleet ka ghar kahan hai", "Mythpat ko gussa aa gaya", "chat ne bola nahi"],
            owner_edits=[("title", "Carry needs chacha ji", "Carry needs sourav joshi chacha ji")])
    p = ai.build_prompt(c, cfg)
    assert "This stream is about: Sourav Joshi." in p and '"subjects":' in p and "The next one due is English" in p
    assert '"Carry needs chacha ji" -> "Carry needs sourav joshi chacha ji"' in p and "title and description in English" not in p
    assert "Write the title and description in English." in ai.build_prompt(ctx(niche="podcast", lang="en", said="so what did you learn from that"), cfg)


# ---------------------------------------------------------------------------------------------- descriptions
def test_description_credits_and_tags(cfg):
    cfg.streams = ["https://www.youtube.com/@CarryisLive", "https://www.youtube.com/@nonstopgaming_"]
    c = ctx(said=SAID + " gamer fleet ka phone aa raha hai")
    subs = reply()["subjects"] + [{"name": "GamerFleet", "relation": "talking about", "in_clip": True},
                                  {"name": "Mythpat", "relation": "talking about", "in_clip": True}]      # never said: no mention
    d = ai.validate(reply(setting="game", subjects=subs, description="Carry plays Saurabh Joshi's game. Hi @fakehandle https://x.y #viral"), c, cfg)
    assert d["description"] == ("Carry plays Sourav Joshi's game.\n\nStreamer: @CarryisLive\nParody of: @souravjvlogs\n"
                                "Mentioned: @gamerfleet\n\n#CarryisLive #SouravJoshi #gaming #shorts")
    assert "Sourav Joshi" in d["tags"] and youtube._clean_desc(d["description"]) == d["description"]      # posting keeps the lines
    cfg.youtube.mention_channels = False
    assert "@" not in ai.validate(reply(subjects=subs), c, cfg)["description"]


def test_stream_theme_goes_into_description_and_tags(cfg):
    d = ai.validate(reply(subjects=[]), ctx(), cfg)
    assert "Stream about: Sourav Joshi" in d["description"] and "Sourav Joshi" in d["tags"] and "Parody of" not in d["description"]
    assert "#SouravJoshi" not in d["hashtags"] and "@sourav" not in d["description"].lower()


def test_handles_are_never_guessed(cfg, pack, known):
    cfg.streams = ["https://www.youtube.com/@nonstopgaming_?si=abc"]
    who = lambda **k: names.streamer_handle(cfg, ctx(**k), known)           # noqa: E731
    assert who(handle="nonstopgaming", display_name="Nonstop") == "nonstopgaming_"      # the key form had lost the underscore
    assert who(handle="some_channel", display_name="Some Channel") == ""
    assert who(platform="twitch", handle="kaicenat", display_name="KaiCenat") == ""
    names.save(cfg, "New Person", kind="creator", spellings=["new person"], handle="@guess")
    assert names.handle("New Person", names.load(cfg, pack)) == ""        # no channel id behind it
    names.save(cfg, "New Person", handle="", channel_id="UC" + "a" * 22)
    asked = []
    names.check_handles(cfg, [pack], lambda ids: asked.extend(ids) or {ids[0]: {"handle": "@real"}})
    assert asked == ["UC" + "a" * 22] and names.handle("New Person", names.load(cfg, pack)) == "real"
    names.save(cfg, "CarryMinati", mention=False)
    assert names.credits(cfg, ctx(), [], names.load(cfg, pack)) == ["Streamer: CarryisLive"]


# ---------------------------------------------------------------------------------------------- history from the store
def test_history_reads_titles_owner_edits_and_stream_subjects(cfg):
    st = Store(cfg.db_path)
    made = {"title": "Carry needs chacha ji", "description": "d", "stream_title": "S", "subjects": [{"name": "Sourav Joshi", "sure": True}]}
    st.add_clip("a", "k", "", "", made["title"], "d", {}, created_wall=1, stream_key="vod-youtube-carryislive", ai_json=json.dumps(made))
    st.add_clip("b", "k", "", "", "same", "d", {}, created_wall=2, ai_json=json.dumps({"title": "same", "description": "d"}))
    st.add_clip("c", "k", "", "", "never posted", "d", {}, created_wall=3, status="skipped", ai_json="not json")
    st._run("UPDATE clips SET title='Carry needs Sourav Joshi chacha ji' WHERE id='a'")
    h = ai.history(st, ctx(stream_title="S"))
    assert h == {"recent_titles": ["same", "Carry needs Sourav Joshi chacha ji"], "stream_subjects": ["Sourav Joshi"], "recent_hashtags": [],
                 "owner_edits": [("title", "Carry needs chacha ji", "Carry needs Sourav Joshi chacha ji")]}
    assert ai.history(st, ctx(stream_title="another"))["stream_subjects"] == []


def test_old_playbook_parts_never_reach_a_prompt(cfg):
    old = ("# WHAT'S WORKING NOW\nupdated: x\n\nFORMAT AND LENGTH\n- 8 to 20 s\n- One line of first-frame text must explain it.\n\n"
           "PREMISE LINES THAT WON\n- Who + what\n\nCAPTIONS ON SCREEN\n- HOLD ON\n\nTITLES AND SOCIAL CAPTIONS\n- short")
    f = niches.playbooks_dir(cfg) / "gaming.md"
    C.write_text_atomic(f, old)
    p = ai.load_playbook(cfg, "gaming")
    assert "8 to 20 s" in p and "- short" in p and not any(x in p for x in ("PREMISE", "Who + what", "HOLD ON", "first-frame"))
    assert f.read_text(encoding="utf-8") == old
    for n in niches.list_packs(cfg):                                        # and no pack ships such a line any more
        text = niches.get(cfg, n["id"]).playbook_seed
        if text.is_file():
            t = text.read_text(encoding="utf-8")
            assert niches.current_playbook(t) == t.strip(), n["id"]


# ---------------------------------------------------------------------------------------------- settings and posting
def test_setting_for_mentions(cfg):
    C.update_settings({"youtube": {"mention_channels": False}}, cfg.path)
    assert C.load(cfg.path).youtube.mention_channels is False


def test_upload_language_follows_the_title(cfg):
    lang = lambda title, **k: [youtube.build_body(cfg, {"title": title, "description": "d", "ai_json": json.dumps(k)})["snippet"][x]      # noqa: E731
                               for x in ("defaultLanguage", "defaultAudioLanguage")]
    assert lang("Carry ne kya kiya", title_lang="english", speech_lang="hi") == ["hi", "hi"]      # edited by hand since
    assert lang("Carry wins", title_lang="english", speech_lang="hi") == ["en", "hi"]
    assert lang("Carry ne kya kiya") == ["en", "en"]                        # clips from before keep the setting


def test_name_list_api(api, cfg):
    get = lambda: {n["name"]: n for n in json.loads(api.get("/api/names")[1])["names"]}      # noqa: E731
    assert get()["CarryMinati"]["handle"]
    assert api.post("/api/names", {"name": "CarryMinati", "mention": False})[0] == 200 and get()["CarryMinati"]["mention"] is False
    assert api.post("/api/names", {"name": "Lilyville", "heard": ["lily will"]})[0] == 200 and get()["Lilyville"]["heard"] == ["lily will"]
    assert api.post("/api/names", {"name": "Lilyville", "off": True})[0] == 200 and "Lilyville" not in get()
    for bad in ({"name": "x"}, {"name": "Okay", "heard": "text"}, {"name": "Okay", "heard": ["a"]}, {"name": "Okay", "mention": "no"}):
        assert api.post("/api/names", bad)[0] == 400


def test_instagram_caption_carries_no_youtube_handles():
    from clipper.export import social_caption
    clip = {"title": "Carry ne kya kiya", "description": "Carry plays.\n\nStreamer: @CarryisLive\nParody of: Sourav Joshi\n\n#CarryisLive #shorts"}
    for ai_json in ("{}", '{"social_caption": "Carry plays again"}'):
        text = social_caption({**clip, "ai_json": ai_json})
        assert "@" not in text and "Parody of" not in text and "Carry plays" in text


def test_a_damaged_names_file_is_set_aside_not_overwritten(cfg):
    f = names._file(cfg)
    aside = f.with_name("names.json.damaged")
    names.save(cfg, "Mythpat", kind="creator", spellings=["mythpat"])
    names.save(cfg, "Scout", kind="creator")
    assert set(names._saved(cfg)) == {"Mythpat", "Scout"} and not aside.exists()
    f.write_text(broken := f.read_text()[:-20])
    names.save(cfg, "Jonathan", kind="creator")
    assert set(names._saved(cfg)) == {"Jonathan"} and aside.read_text() == broken
