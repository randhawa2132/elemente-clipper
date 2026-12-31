"""Spanish, French and Punjabi from the speech to the post, with the mixed speech of the USA, Quebec and Punjab."""
from __future__ import annotations

import json
import re

import pytest
from test_any_audience import words
from test_audience import clip, st  # noqa: F401
from test_names import ctx, reply
from test_setups import running, world  # noqa: F401
from test_transcripts import eleven, make  # noqa: F401

from clipper import ai, audience, captions, hinglish, languages, message, scout, series, setups, story, tags, thumbs, youtube

ES = "wey no puedo creer que hiciste eso oh my god that was crazy ¿qué onda güey?"
FR = "ben voyons donc c'est full malade ce game là I can't believe it t'es sérieux garçon"
PA = "ਯਾਰ ਇਹ game ਬਹੁਤ hard ਹੈ 100 ਵਾਰ try ਕੀਤਾ ਮੈਨੂੰ ਦੱਸ ਤੂੰ ਕਿੱਥੇ ਗਿਆ"
ES_T, FR_T, PA_L = "Bob no puede creer lo que hiciste", "Bob n'a pas compris ce que tu as fait", "Bob nu pata hi nahi si ki hoya"
EN_T = "Bob could not believe what they said to him"
#        country region audio text said title time zone, rest of the hashtag, end of part 1
CASES = {**{c: (c, "", "es", "spanish", ES, ES_T, tz, "directo", "PARTE 2 EN ESTE CANAL") for c, tz in
            {"MX": "America/Mexico_City", "ES": "Europe/Madrid", "AR": "America/Argentina/Buenos_Aires", "CO": "America/Bogota", "US": "America/New_York"}.items()},
         "FR": ("FR", "", "fr", "french", FR, FR_T, "Europe/Paris", "endirect", "PARTIE 2 SUR CETTE CHAÎNE"),
         "CA-fr": ("CA", "", "fr", "french", FR, FR_T, "America/Toronto", "endirect", "PARTIE 2 SUR CETTE CHAÎNE"),
         "Quebec": ("CA", "Quebec", "fr", "french", FR, FR_T, "America/Toronto", "endirect", "PARTIE 2 SUR CETTE CHAÎNE"),
         "IN-pa": ("IN", "Punjab", "pa", "punjabi", PA, PA_L, "Asia/Kolkata", "punjabi", "PART 2 ISE CHANNEL TE"),
         "CA-pa": ("CA", "", "pa", "punjabi", PA, PA_L, "America/Toronto", "punjabi", "PART 2 ISE CHANNEL TE"),
         "CA-lat": ("CA", "British Columbia", "pa", "punjabi", PA, PA_L, "America/Vancouver", "punjabi", "PART 2 ISE CHANNEL TE"),
         "CA-eng": ("CA", "", "pa", "english", PA, "Bob finds out what happened", "America/Toronto", "punjabi", "PART 2 ON THIS CHANNEL")}


@pytest.mark.parametrize("case", CASES)
def test_from_the_speech_to_the_post(cfg, eleven, make, world, monkeypatch, st, case):  # noqa: F811
    land, region, audio, text, said, title, tz, tag, end = CASES[case]
    world.lang, cfg.ai.min_score = audio, 5
    monkeypatch.setattr(audience, "reads", lambda item, hears: True)          # the fake Shorts have English titles
    c = {"country": land, "region": region, "audio": audio, "text": text, "likes": ["gaming"]}
    sid, answers = running(cfg, c), []
    assert setups.setup_id(c) == sid and audience.current(cfg)["tz"] == tz and all(x in languages.LANGS[audio].short["gaming"][0] for x in ("",))
    asked = [p["q"] for e, p in world.asked if e == "search"]
    assert set(languages.LANGS[audio].short["gaming"]) <= {q.removesuffix(f" {region}") if region else q for q in asked}

    def ask(cfg_, prompt, items):               # the AI that writes words in other letters or translates
        return {k: "what happened to you" if "natural spoken English" in " ".join(prompt.split()) else hinglish.romanize(k) for k in items} if text in ("english", "punjabi") else {}
    monkeypatch.setattr(hinglish, "_ask_map", ask)
    monkeypatch.setattr(captions, "_full_cfg", lambda: cfg)
    for heard in (audio, *languages.LANGS[audio].mix):
        monkeypatch.setattr(captions, "_transcribe", lambda wav, c, w, lang, t, info: (info.update(lang=heard, sure=0.97, events=[], unsure=[], raw=words(said)), words(said))[1])
        answers[:] = [reply(title=title, subjects=[], start=0, end=9, post=False)]
        monkeypatch.setattr(ai, "run_claude", lambda c, p, **k: answers.append(p) or answers[0])
        _c, d, _seen = make(lang=audio, niche=sid, stream_title="live")          # the cutter, up to the render
        assert not d["audience"]["held"] and d["audience"]["text"] == text, d["audience"]
        assert (audience.TITLES[text]) in answers[1]
    # the title: right is not held, English is noticed (Punjabi viewers read English too)
    for t, again in ((title, None), (EN_T, title)):
        answers[:] = [reply(title=t, subjects=[], start=0, end=9, description=title)]
        monkeypatch.setattr(ai, "run_claude", lambda c, p, **k: answers.append(p) or (answers[0] if "Write a better YouTube Shorts title" not in p else {"proof": "", "title": again}))
        x = ctx(audience=audience.current(cfg), lang=audio, said=said, stream_title="live", niche=sid, display_name="Bob", handle="bob")
        d = ai.check_title(cfg, x, ai.validate(answers[0], x, cfg))
        if audio != "pa":
            assert (len(answers) > 1) == bool(again) and d["title"] == title
        row = clip(cfg, st, f"{case}{bool(again)}", sid, title=d["title"], titles=audience.current(cfg)["titles"])
        assert not audience.why_not({"audience": sid}, {**row, "description": title}, json.loads(row["ai_json"])), d["title"]
        body = youtube.build_body(cfg, {**row, "ai_json": json.dumps({**json.loads(row["ai_json"]), "title_lang": d["title_lang"]})})
        if not again:
            assert body["snippet"]["defaultLanguage"] == ("en" if text == "english" else audio)
    # hashtags, end line of part 1, message card
    from clipper import niches
    assert tag in tags.general_tags(niches.get(cfg, sid)) and series.next_line(text, 2) == end and re.search(r"20 ", story._LATER.get(text, story._LATER["english"]).format(20))
    note = {"es": "¿Señor, me das una canción?", "fr": "Garçon, ta sœur a vu ça ?", "pa": "tu ki kar ditta yaar"}[audio]
    assert not message.refused(note) and message.draw(note, "", cfg.data_dir / "m.png")
    clean, piece = {"es": ("Mira. Esa jugada fue una locura.", "una locura"), "fr": ("Regarde. C'est vraiment fou ce match.", "vraiment fou"), "pa": ("ਵੇਖ. ਗੱਡੀ ਬਹੁਤ ਵਧੀਆ ਹੈ", "gaddi bahut vadhiya")}[audio]
    # without ਇਹ: it is "this" and "he", and out of a sentence about somebody no piece is taken
    c = {"words": words(clean), "audience": {"titles": [text]}}
    assert [t for t, _ in thumbs.words([piece, piece + " 50"], title, c, {})] == [piece]


@pytest.mark.parametrize("lang", ["es", "fr", "pa"])
def test_plain_english_is_still_another_language(lang):
    for t in ("I cannot believe you just did that to me bro", "this is so good let's go chat", "vamos let's go this is a new record for the team"):
        assert audience.speech({"hears": [lang], "unheard": "hold"}, {"lang": "en", "sure": 0.95, "raw": words(t)}, 0, 30)[0] == "wrong", t
    assert lang == "pa" or not audience.captions_ok(words("I cannot believe you just did that to me bro"), {"es": "spanish", "fr": "french"}[lang])


def test_real_punjabi_titles_and_india_stays():
    """Titles read on YouTube's public result pages on 31 December: Gurmukhi, English letters and English all stand there."""
    forms = languages.LANGS["pa"].forms
    for t, want in (("Madam Ji Kithe Chale Oo?", "punjabi"), ("Babe Te Photoan Di Gall | Daman Singh", "punjabi"), ("ਦੋਸਤ ਕਰਕੇ ਗਿਆ ਪਹਿਲੀ ਵਾਰ ਜੇਲ੍ਹ ! Fauja Singh Nihang", "punjabi"),
                    ("GTA 6 House Party | Punjabi Commentary", "english")):
        assert ai.title_language(t, forms) == want and audience.reads({"title": t}, ["pa"]) and audience.text_ok(t, forms) == t.isascii(), t         # we never write Gurmukhi
    for t in ("Bhai ye kya kar diya yaar", "भाई ने क्या कर दिया", "Bob finds out who took it"):
        assert not audience.reads({"title": t}, ["pa"]), t
    assert audience.reads({"title": "Jatt reaction"}, ["hi", "en"]) and audience.speech({"hears": ["hi", "en"], "unheard": "post"}, {"lang": "pa", "sure": 0.97, "raw": words(PA)})[0] == "wrong"


@pytest.mark.parametrize("said, want", [("ਵੀਰ ਜੀ ਕੀ ਹਾਲ ਆ ਤੁਹਾਡਾ?", "veer ji ki haal aa tuhada?"), ("ਪਾਜੀ ਕਿੱਦਾਂ, stream ਤੇ ਕੀ ਕਰਨਾ", "paji kiddan, stream te ki karna"), ("ਯਾਰ ਇਹ game ਬਹੁਤ hard ਹੈ 100 ਵਾਰ", "yaar eh game bahut hard hai 100 vaar"),
                                        ("ਤੁਹਾਡਾ ਕੀ ਨਾਮ ਹੈ", "tuhada ki naam hai"), ("ਗੱਡੀ ਚੱਕ ਲਈ", "gaddi chakk lai"), ("ਸਤਿ ਸ੍ਰੀ ਅਕਾਲ hello", "sat sri akaal hello"), ("भाई मैनू दस्सो की होया", "bhai mainu dasso ki hoya")])
def test_punjabi_is_written_in_english_letters(said, want):
    """The user: "write punjabi as english like hinglish". Without the AI, so by the rules alone; the times stay."""
    got = hinglish.caption_words(words(said), "punjabi", None)
    assert " ".join(w[0] for w in got) == want and [w[1:] for w in got] == [w[1:] for w in words(said)] and audience.captions_ok(got, "punjabi")


def test_a_punjabi_title_is_proven_by_gurmukhi_speech():
    said = {"words": words("ਯਾਰ ਮੈਨੂੰ ਪਤਾ ਹੀ ਨਹੀਂ ਸੀ ਕਿ ਉਹਨੇ ਪੀਜ਼ਾ ਖਾ ਲਿਆ, ਤੇਰੇ ਬਾਰੇ")}
    assert all(ai._spoken(x, said) for x in ("mainu pata hi nahi si", "menu pata hi nahi c", "ohne pizza kha lya", "taire bare")) and not any(ai._spoken(x, said) for x in ("mainu sab pata si", "ohne car vech ditti"))


def test_punjabi_in_hindi_letters_is_told_from_hindi(cfg):
    """The sentence is from the user's Punjabi Studio. Streamers are heard by the same words."""
    aud, pa, hi = {"hears": ["pa"], "audio": "pa", "unheard": "hold"}, "तेरे जाण बाद मैनू की मिलना दिल दा", "भाई ये क्या कर दिया तूने मुझे बहुत हंसी आ रही है"
    assert [audience.speech(aud, {"lang": "hi", "sure": 0.9, "raw": words(x)})[0] for x in (pa, hi)] == ["", "wrong"]
    for x, want in ((pa, ("yes", "pa")), (hi, ("no", "hi"))):
        got = scout.spoken(cfg, aud, [{"id": "a", "dur": 9000}], lambda *a: None, lambda c, w, x=x: {"lang": "hi", "sure": 0.97, "words": 30, "punjabi": languages.punjabi_or_hindi(x.split())}, book=lambda c: None)
        assert got == want
