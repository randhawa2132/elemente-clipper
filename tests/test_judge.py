"""What the clip judge is asked, and what happens with its answer: the streamer's name in the title, advice for one streamer,
misheard names, finished shows, and the line that gives a reason to follow."""
from __future__ import annotations

import json
import re

import pytest

from clipper import ai, audience, brain, cutter, languages, names, niches, vod, youtube
from tests.test_names import ask, ctx, known, pack, reply  # noqa: F401

ENGLISH = "wait how you say smell in Malaysia yeah bau the food here just smells good"


def speed(**k):
    return ctx(**{"display_name": "IShowSpeed", "handle": "IShowSpeed", "stream_title": "irl stream in Malaysia", "lang": "en", "said": ENGLISH,
                  "key": "youtube-ishowspeed", "url": "https://www.youtube.com/@IShowSpeed", **k})


# ---------------------------------------------------------------------------------------------- the streamer's name
@pytest.mark.parametrize("who, title, ok", [
    ("MortaL", "only 3 left, who are you convincing", False), ("IShowSpeed", '"that is so many people"', False), ("IShowSpeed", "they told Speed no backflips up here", True),
    ("IShowSpeed", "Speed's dance floor was hiding art", True), ("CarryisLive", "Carry's lobby voted with zero logic", True), ("CarryisLive", "कैरी ने मैच जीत लिया", True),
    ("CarryisLive", "उसने मैच जीत लिया", False), ("KaiCenat", "Kai asked a cop for directions", True), ("KaiCenat", "he asked a cop for directions", False),
    ("jasontheween", "Jason got stuck", True), ("TheBurntPeanut", "the door was open", False), ("KaiCenat", "उसने मैच जीत लिया", True), ("GamerFleet", "speeding with a fleeting idea", False)])
def test_a_title_names_the_streamer(known, who, title, ok):  # noqa: F811
    c = ctx(display_name=who, handle=who.lower(), url="", platform="twitch", subjects=[])
    assert (3 not in ai.title_problems(title, c, known)) is ok
    assert 3 not in ai.title_problems(title, {**c, "whole": True}, known)       # an import


def test_a_rewrite_never_loses_the_name(cfg, ask):  # noqa: F811
    c = speed(recent_titles=[f"Speed does thing {i}" for i in range(9)])
    raw = reply(title="Speed learned a new word", subjects=[])
    ask["title"] = "a new word for the smell"
    d = ai.check_title(cfg, c, ai.validate(raw, c, cfg))
    assert d["title"] == "Speed learned a new word" and "keep the name" in ask["prompts"][0] and "Streamer: Speed\n" in ask["prompts"][0]
    ask["title"] = "they taught Speed a word for smell"
    assert ai.check_title(cfg, c, ai.validate(raw, c, cfg))["title"] == ask["title"]


# ---------------------------------------------------------------------------------------------- the prompt
def test_advice_for_speed_reaches_only_speed(cfg):
    p = ai.build_prompt(speed(), cfg)
    assert "31 December" in p and "help, kindness, a friend" in p and "a person and a verb" in p and "shows how it ends" in p
    q = ai.build_prompt(ctx(), cfg)
    assert "31 December" not in q and "kindness" not in q
    c = cutter.make_ctx(cfg, "youtube-ishowspeed", "youtube", "IShowSpeed", "", "irl stream in Dubai", "u", {"source": "chat"}, "IShowSpeed", source_niche="indian-gaming")
    assert c["niche"] == "indian-gaming"        # needs the niche on the stream: without it the title "irl" picks the irl pack


def test_an_english_clip_gets_an_english_title(cfg):
    p = ai.build_prompt(speed(recent_titles=["Speed wins"] * 9), cfg)
    assert "in simple English" in p and "next one due" not in p and "Hinglish:" not in p
    assert "next one due" in ai.build_prompt(ctx(), cfg) and "next one due" in ai.build_prompt(speed(said="bhai ye kya kar raha hai tu"), cfg)


def test_the_judge_asks_three_questions_and_says_each_rule_once(cfg):
    p = ai.build_prompt(speed(), cfg)
    assert "follow it from the first sentence, is there a turn in it, does it end on a finished line" in p
    assert p.lower().count("profanity") == 2 and p.count("@names") == 1 and p.count("reaction lands") == 1       # once here, once in thumbs.PROMPT
    assert "a minor on camera" not in p and "children who are simply there, crowds" in p and "a child as the main person" not in p


# ---------------------------------------------------------------------------------------------- names
def test_kerry_is_corrected_only_for_carry(known):  # noqa: F811
    said = [("KERRY,", 0.0, 0.5), ("is", 0.5, 0.6), ("Kerry", 1.0, 1.4), ("Minaj.", 1.4, 2.0), ("Kerry's", 3.0, 3.5)]
    assert [w[0] for w in names.fix_words(said, ["CarryMinati"], known)] == ["Carry,", "is", "CarryMinati.", "Carry's"]
    assert names.fix_words(said, ["MrBeast"], known) == said
    assert names.fix_text("Kerry Minaj laughs, Kerry too", ["CarryMinati"], known) == "CarryMinati laughs, Carry too"
    assert names.lookup("Kerry", known, "creator") is None and names.lookup("Kerry Minaj", known, "creator") == "CarryMinati"
    c = speed(said="Kerry come here Kerry", stream_title="Speed meets Kerry")   # another person
    assert names.in_stream_title(c, known) == [] and not any(s["sure"] and s["name"] == "CarryMinati" for s in names.subjects([{"name": "CarryMinati", "kind": "creator", "in_clip": True}], c, known))
    assert names.unproven("CarryMinati is here", c, known) == ["CarryMinati"]


def test_a_misheard_streamer_is_corrected_in_the_title(cfg):
    assert ai.validate(reply(title="Kerry, is your fly open?", subjects=[]), ctx(said="Kerry is your fly open"), cfg)["title"] == "Carry, is your fly open?"


@pytest.mark.parametrize("text, found", [
    ("CarryMinati Shocked as Scout OP Out | Kaashvi React Yung DSA", ["CarryMinati", "Scout", "Kaashvi"]), ("ek MrBeast aur dusra Technical Guruji", ["MrBeast", "Technical Guruji"]),
    ("hum ja rahe hain Beast Games three ke set pe", ["Beast Games"]), ("Kashvi toh Ferrari hai", ["Kaashvi"]),
    ("guruji ne bola technical problem hai", []), ("this beast of a game", []), ("Akash vibes only", []), ("Kerry Washington interview", [])])
def test_new_names(known, text, found):  # noqa: F811
    assert names.in_stream_title({"stream_title": text, "display_name": "x"}, known) == found


# ---------------------------------------------------------------------------------------------- what is held
def test_only_music_is_flagged_and_the_hard_list_is_short(cfg):
    p = ai.build_prompt(speed(), cfg)
    hard, flag = (re.search(rf"^{k}.*$", p, re.M)[0] for k in ("HARD SKIP", "FLAG FOR REVIEW"))
    assert all(x in hard for x in ("against a group", "under 18", "a child who is hurt", "explicit nudity", "graphic gore", "a private address", "real gambling", "to hurt oneself or others"))
    assert "dangerous acts" not in p and "bullying" not in p and "or plates" not in p and "music of others as the main sound" in flag and "Nothing else is flagged: innuendo" in flag
    assert '"avoid"' not in p and "doubtful passage" not in p


@pytest.mark.parametrize("setting", ["game", "chat", "show", "outside", "", None])
def test_a_finished_show_goes_out_like_any_other(cfg, monkeypatch, setting):
    asked = []
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: asked.append(a) or {})
    c = ctx(vod={"job": "j", "uploaded": True})
    d = ai.validate(reply(setting=setting, avoid=[[2, 4]]), c, cfg)
    assert d["post"] and not d["sensitive"] and d["sensitive_reason"] == "" and "avoid" not in d and "@CarryisLive" in d["description"]
    held = ai.check_title(cfg, c, ai.validate(reply(sensitive=True, sensitive_reason="A concert is the main sound at 5 s"), c, cfg))
    assert held["sensitive"] and held["sensitive_reason"] == "A concert is the main sound at 5 s" and not any("held" in a[1] for a in asked)


HINGLISH = "bhai yeh kya kar raha hai tu mujhe nahi pata"
CARRY = {"display_name": "CarryMinati", "handle": "CarryisLive", "key": "youtube-carryislive", "url": "https://www.youtube.com/@CarryisLive"}
OTHER = {"display_name": "Someone New", "handle": "someonenew", "key": "youtube-someonenew", "url": "https://www.youtube.com/@someonenew"}


@pytest.mark.parametrize("who, words, english", [({}, "", True), ({}, ENGLISH, True), ({"key": "vod-youtube-ishowspeed"}, "", True), ({"lang": "hi"}, HINGLISH, False), (CARRY, "", False),
                                                 (CARRY, ENGLISH, True), ({**CARRY, "lang": "hi"}, "", False), (OTHER, "", False)])
def test_a_streamer_who_speaks_english_gets_an_english_title_without_words(cfg, who, words, english):
    rule = ai._language_rule(speed(**{**who, "said": words}), cfg, niches.get(cfg, "indian-gaming"))
    assert ("in simple English that people everywhere understand" in rule) is english and ("The next one due is" in rule) is not english


@pytest.mark.parametrize("spoken, english", [("en", True), ("hi", False), ("", False)])
def test_what_the_scout_heard_counts_for_a_streamer_nobody_listed(cfg, spoken, english):
    cfg.stream_opts = {OTHER["url"]: {"lang": "en", "spoken": spoken}, CARRY["url"]: {"lang": "en"}}
    for key in (OTHER["key"], "vod-" + OTHER["key"]):
        assert ("simple English" in ai._language_rule({**speed(**{**OTHER, "key": key}), "words": []}, cfg, niches.get(cfg, "indian-gaming"))) is english
    assert "simple English" not in ai._language_rule({**speed(**CARRY), "words": []}, cfg, niches.get(cfg, "indian-gaming"))


def test_a_small_weakness_costs_one_point_at_most(cfg):
    p = ai.build_prompt(speed(), cfg)
    assert "Every no lowers" not in p and '"reason" names every no' in p and "A missing turn or an unfinished last line, or both, lower \"score\" by one point at most." in p
    assert "4 or lower is only for a cut that a stranger cannot follow or in which nothing happens." in p


@pytest.mark.parametrize("live, uploaded", [(False, True), (True, False), (None, False)])
def test_an_uploaded_video_is_told_from_a_past_stream(monkeypatch, live, uploaded):
    monkeypatch.setattr(vod.srcmod, "yt_vod_headers", lambda: {})
    monkeypatch.setattr(vod.srcmod, "http_get", lambda *a, **k: "")
    monkeypatch.setattr(vod.srcmod, "yt_initial", lambda html: ({}, {"videoDetails": {"title": "t", "lengthSeconds": "9", "isLiveContent": live},
                                                                      "microformat": {"playerMicroformatRenderer": {"liveBroadcastDetails": {"startTimestamp": "2026-12-30T10:00:00+00:00"}}}}))
    assert vod._youtube_meta({"url": "u"})["uploaded"] is uploaded


# ---------------------------------------------------------------------------------------------- a reason to follow
TEXT = "Speed learns a word.\n\nStreamer: @IShowSpeed\n\n#IShowSpeed #shorts"
WATCHED = ["https://www.youtube.com/@mortalyt", "https://www.youtube.com/@CarryisLive", "https://www.twitch.tv/kaicenat", "https://www.youtube.com/@IShowSpeed",
           "https://www.youtube.com/channel/UCWxcAUWjF3B_S6fFLqOh7Rw", "https://www.youtube.com/channel/UC0000000000000000000000"]


def text(cfg, i=0, desc=TEXT, titles=("english",), key="youtube-ishowspeed", title="t"):
    return youtube.build_body(cfg, {"id": f"c{i}", "title": title, "description": desc, "stream_key": key, "ai_json": json.dumps({"title_lang": "x", "audience": {"titles": list(titles)}})})["snippet"]


def test_every_description_says_what_the_channel_brings(cfg):
    cfg.streams = WATCHED
    cfg.stream_opts = {WATCHED[4]: {"star": True}}
    got = [text(cfg, i)["description"] for i in range(60)]
    lines = {g.split("\n\n")[2] for g in got}
    assert lines == {"More clips of Speed, Fleet and MortaL on this channel.", "New clips of Speed, Fleet and MortaL all the time.", "Speed, Fleet and MortaL: more live moments on this channel."}
    assert all(g.startswith("Speed learns a word.\n\nStreamer: @IShowSpeed\n\n") and g.endswith("\n\n#IShowSpeed #shorts") for g in got) and got[0] == text(cfg)["description"]
    assert text(cfg, desc=got[0])["description"] == got[0]                      # text that was copied back keeps one
    long = text(cfg, desc="कैरी " * 2000 + "\n\n#shorts")["description"]
    assert len(long.encode()) <= 5000 and any(ln in long for ln in lines)
    for ln in lines:                                                            # our own clean-up leaves it alone
        assert "subscribe" not in ln.lower() and ai.strip_promo(ln) == ln and ln in ai.fix_description(f"Speed wins. {ln}", ctx(), [])
    cfg.streams = WATCHED[2:3]                                                  # somebody else is watched now: never a name that is not
    assert "Kaicenat" in text(cfg)["description"] and "Speed, " not in text(cfg)["description"]
    cfg.streams = []
    assert text(cfg)["description"] == TEXT


@pytest.mark.parametrize("titles, code, words", [(["portuguese"], "pt", "neste canal|Sempre novos"), (["spanish"], "es", "en este canal|todo el tiempo"), (["english"], "en", "on this channel|all the time"),
                                                 (["english", "hinglish", "hindi"], "en", "on this channel|all the time"), (["german"], "de", "auf diesem Kanal|Immer neue"), (["telugu"], "te", "ఈ ఛానెల్‌లో")])
def test_the_line_and_the_language_belong_to_the_viewers(cfg, titles, code, words):
    cfg.streams = WATCHED[2:4]
    s = text(cfg, titles=titles, title="O streamer caiu" if code == "pt" else "Speed falls")
    assert s["defaultLanguage"] == code and any(w in s["description"] for w in words.split("|"))


def test_every_language_on_offer_can_say_why_to_follow():
    assert all(len(v.follow) > 1 and all("{}" in x and "subscribe" not in x and "every day" not in x for x in v.follow[1:]) for k, v in languages.READY.items() if k != "hi")      # Hindi setups read English too


# ---------------------------------------------------------------------------------------------- other viewers
INDIA = r"(?i)hindi|hinglish|india|bgmi|devanagari|carry|bhai|mythpat|s8ul|mummy|gurujii?"


def other(cfg, monkeypatch, titles, lang):
    d = cfg.data_dir / "niches" / "other"
    d.mkdir(parents=True)
    monkeypatch.setattr(niches, "TITLE_LANGS", (*niches.TITLE_LANGS, titles))
    monkeypatch.setitem(audience.TITLES, titles, titles.capitalize())
    (d / "pack.toml").write_text(f"""[pack]
id = "other"
name = "Other"
extends = "irl"
[ai]
language_audience = "viewers who read {titles.capitalize()}"
title_mix = {{ {titles} = 100, hinglish = 0, hindi = 0 }}
[audience]
country = "XX"
audio = "{lang}"
text = "{titles}"
tz = "UTC"
likes = ["irl"]
[names]
"Casimiro Live" = {{ kind = "streamer", spellings = ["casimiro live"], short = ["casimiro"] }}
""")
    return audience.as_if(cfg, "other", "english" if titles == "english" else "")


@pytest.mark.parametrize("titles, lang, name", [("english", "en", "English"), ("portuguese", "pt", "Portuguese"), ("spanish", "es", "Spanish")])
def test_nothing_of_india_is_left_for_other_viewers(cfg, monkeypatch, titles, lang, name):
    c = other(cfg, monkeypatch, titles, lang)
    x = {"key": "k", "platform": "twitch", "display_name": "Casimiro Live", "handle": "casimiro", "game": "", "stream_title": "ao vivo", "url": "u", "niche": "other", "spike": {"source": "chat"},
         "spike_rel": 20.0, "window_len": 60.0, "timeline": [], "lang": lang, "words": [("olha", 1, 2), ("isso", 2, 3)], "audience": audience.current(c), "recent_titles": ["Carry wins"]}
    p = ai.build_prompt(x, c)
    rest = p.replace("Carry wins", "").replace("Speed, Kai", "")
    assert f"All titles are in {name}." in p and "(people say Casimiro)" in p and not re.search(INDIA, rest), re.findall(".{40}" + INDIA + ".{20}", rest)
    assert (f"Spoken language: {name}." in p) is (lang != "en")
    assert "name of a language alone" in p
    if lang != "en":
        assert ai.title_language("O streamer caiu", audience.current(c)["titles"]) == titles


def test_the_burst_is_described_as_it_is_taken(cfg):
    p = ai.build_prompt({**ctx(), "frames": [1.0], "frames_layout": {"overview": [1.0], "burst": [2.5, 3.0], "anchor": 4}}, cfg)
    assert "2 frames half a second apart" in p


# ---------------------------------------------------------------------------------------------- where the cut lies
LINE = [(w, 2.0 * i, 2.0 * i + 0.5) for i, w in enumerate("One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten. Eleven. Twelve. Thirteen. Fourteen. Fifteen.".split())]


def cut(cfg, **k):
    c = {**ctx(), "words": LINE, "window_len": 40.0}
    return ai.validate(reply(**{"start": 8.0, "end": 18.4, "payoff": 14.0, **k}), c, cfg)


def test_the_example_gives_no_numbers_to_copy(cfg):
    p = ai.build_prompt(speed(), cfg)
    example = p[p.rindex('{"post"'):]
    assert not re.search(r'": \d', example) and example.count("<seconds>") == 3 and example.count("<0-10>") == 10
    dims = {k: 6 for k in brain.DIMS}
    assert all(f'"{k}": <0-10>' in example for k in dims)
    answer = ai.extract_json("```json\n" + json.dumps(reply(score=6, brain=dims, start=1.5, end=20.0, payoff=12.0)) + "\n```")
    d = ai.validate(answer, ctx(), cfg)
    assert d["score"] == 6 and d["brain"] == dims and d["payoff"] == 12.0


def test_a_language_alone_is_no_tag(cfg):
    d = cut(cfg, tags=["English", "Hindi", "hinglish", "CarryMinati"])
    assert not {"english", "hindi", "hinglish"} & {t.lower() for t in d["tags"]} and "CarryMinati" in d["tags"]


# ---------------------------------------------------------------------------------------------- words in every script
SAYS = {"tamil": ("நீ இதை செய்தாய் என்று நம்ப முடியவில்லை நண்பா", "இந்த விளையாட்டு மிகவும் கடினமாக இருக்கிறது அண்ணா"),
        "telugu": ("నువ్వు ఇలా చేశావంటే నమ్మలేకపోతున్నాను అన్నా నిజంగా", "ఈ ఆట చాలా కష్టంగా ఉంది తమ్ముడు"),
        "portuguese": ("ele comeu só um pedaço de pão e não gostou", "a polícia parou o carro na praça de São Paulo"),
        "french": ("l'équipe a gagné la finale à Orléans", "il a oublié son téléphone chez le garçon"),
        "hindi": ("कैरी ने आख़िरी गोली से मैच जीत लिया है।", "भाई यह गेम बहुत मुश्किल है"), "hinglish": ("Carry ne aakhri goli se match jeet liya", "bhai yeh game bahut mushkil hai")}


@pytest.mark.parametrize("lang", SAYS)
def test_words_are_compared_in_every_script(cfg, lang):
    one, two = SAYS[lang]
    c = {**speed(said=f"{two} {one}"), "proof": one, "recent_titles": [one], "subjects": []}
    assert ai._spoken(one, c) and not ai._spoken(one, speed(said=two)) and ai._same(one, one + " 😂❤️") and not ai._same(one, two)
    assert ai._true_quotes(f'"{one}"', c) == f'"{one}"' and ai._true_quotes(f'"{one}"', speed(said=two)) == one
    said, not_said = ai.title_problems(one, c, {}), ai.title_problems(two, {**c, "words": speed(said=two)["words"]}, {})
    assert 8 not in said and 2 in said and 8 in not_said and 2 not in not_said


def test_a_word_is_not_cut_at_its_accent():
    assert ai.words_of("Um PEDAÇO de pão, l'été! 1️⃣❤️ _x_") == ["um", "pedaco", "de", "pao", "l", "ete", "1", "x"]
    assert ai.words_of("pedac\u0327o") == ["pedaco"] and ai.words_of("க்\u200cஷ") == ai.words_of("க்ஷ") and ai.words_of("❤️ 😂 …") == []
    assert ai._sounds("कैरी ने मैच जीता", False) == ai._sounds("कैरी ने, मैच जीता!", False) and len(ai._sounds("कैरी ने मैच जीता", True)) == 4
