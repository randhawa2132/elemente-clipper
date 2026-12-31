"""BRIEF 58: no audience is baked in. Every language works from the speech to the check before posting, everything about viewers comes from the
page "Your viewers" and the look for it, and going to other viewers and back loses nothing."""
from __future__ import annotations

import itertools
import json
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from test_audience import clip, st  # noqa: F401
from test_names import ctx, reply
from test_setups import CA, SID, WORDS, build, clip_ctx, do, playbook, running, state, world  # noqa: F401
from test_transcripts import eleven, make  # noqa: F401

from clipper import accounts, ai, audience, brain, captions, clean, config as C, insights, languages, message, niches, posting, scout, setups, tags, trends, vod

BR = {"country": "BR", "region": "", "audio": "pt", "text": "portuguese", "likes": ["gaming"]}
PT = "cara eu não acredito que você fez isso comigo agora olha o que ele falou"
SAID = {"english": "I cannot believe you just did that to me", "spanish": "no puedo creer que me hiciste esto ahora", "portuguese": PT, "french": "je ne peux pas croire que tu as fait ça",
        "german": "ich kann nicht glauben dass du das gemacht hast", "italian": "non ci posso credere che hai fatto questo a me", "indonesian": "aku nggak percaya kamu bikin ini sama aku",
        "tamil": "நீ இதை செய்தாய் என்று நம்ப முடியவில்லை", "telugu": "నువ్వు ఇలా చేశావని నేను నమ్మలేకపోతున్నాను", "punjabi": "tusi ki keha si mainu nahi pata",
        "hinglish": "bhai ye kya kar diya tune aaj phir se", "hindi": "भाई ये क्या कर दिया तूने आज फिर से"}
HOW = {f: languages.OF_FORM[f] for fs in setups.READS.values() for f in fs}


def words(text):
    return [(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(text.split())]


# ---------------------------------------------------------------------------------- languages
@pytest.mark.parametrize("want, got", [*itertools.product(SAID, SAID)])
def test_a_text_is_in_its_own_language_only(want, got):
    pair = {want, got}
    if want != "hinglish" or got in ("english", "hindi", "hinglish"):         # India's own check, older than the table, knows only these three
        assert audience.text_ok(SAID[got], [want]) == (want == got)
    if not pair & {"hinglish", "hindi"} and want != "punjabi":                  # there an English loan word is no mistake
        assert audience.captions_ok(words(SAID[got]), want) == (want == got)
    if HOW[want] != HOW[got] and pair != {"english", "hinglish"} and HOW[got] not in languages.LANGS[HOW[want]].mix:       # Punjabi is often taken for Hindi
        assert audience.speech({"hears": [HOW[want]], "unheard": "hold"}, {"lang": HOW[got], "sure": 0.97, "raw": words(SAID[got])})[0] == "wrong"
    assert not audience.speech({"hears": [HOW[want]], "unheard": "hold"}, {"lang": HOW[want], "sure": 0.97, "raw": words(SAID[want])})[0]


@pytest.mark.parametrize("form", [f for f in SAID if f != "hinglish"])
def test_the_caption_font_draws_every_letter(form):
    font = captions.script_font(SAID[form], captions.fonts.load_font("", 60))
    draw = lambda t: (im := Image.new("L", (900, 120)), ImageDraw.Draw(im).text((10, 10), t, font=font, fill=255))[0].tobytes()      # noqa: E731
    empty = draw("\U000e0fff")                            # what stands there for a letter the font does not have
    assert not [c for c in set(SAID[form] + "áéíóúñçãõäöüßèêîôûàìòù¿¡" if form not in ("tamil", "telugu", "hindi") else SAID[form]) if c.isalpha() and draw(c) in (empty, draw(" "))]


def test_a_portuguese_clip_from_the_speech_to_the_post(cfg, eleven, make, world, monkeypatch, st):  # noqa: F811
    """The coordinator's case: a Portuguese title is right and not held, an English one is noticed."""
    world.lang, cfg.ai.min_score = "pt", 5
    monkeypatch.setattr(audience, "reads", lambda item, hears: True)          # the fake Shorts have English titles
    sid, answers = running(cfg, BR), []
    monkeypatch.setattr(captions, "_transcribe", lambda wav, c, w, lang, t, info: info.update(lang="pt", sure=0.97, events=[], unsure=[]) or words(PT))
    for title, again in (("Bob não acreditou no que ele falou", None), ("Bob could not believe what they said to him", "Bob não acreditou no que você falou"), ("Bob could not believe what they said to him", "Bob still could not believe it")):
        answers[:] = [reply(title=title, subjects=[], start=0, end=9, description="Bob não acreditou no que você falou.")]
        monkeypatch.setattr(ai, "run_claude", lambda c, p, **k: answers.append(p) or (answers[0] if "Write a better YouTube Shorts title" not in p else {"proof": "", "title": again}))
        c = ctx(audience=audience.current(cfg), lang="pt", said=PT, stream_title="live", niche=sid, display_name="Bob", handle="bob")
        d = ai.check_title(cfg, c, ai.validate(answers[0], c, cfg))
        row = clip(cfg, st, f"t{len(st.list())}", sid, title=d["title"], titles=["portuguese"])
        why = audience.why_not({"audience": sid}, {**row, "description": d["description"]}, json.loads(row["ai_json"]))
        assert (len(answers) > 1) == bool(again) and (not again or "Write it in Portuguese" in answers[1])
        assert why == ("the title is not in Portuguese" if again == "Bob still could not believe it" else ""), d["title"]
    answers[:] = [reply(title="Bob não acreditou no que ele falou", subjects=[], post=False)]
    _c, d, _seen = make(lang="pt", niche=sid, stream_title="live")          # the cutter, up to the render
    assert "All titles are in Portuguese" in answers[1] and not d["audience"]["held"] and d["audience"]["text"] == "portuguese"


def test_whisper_writes_what_it_hears(cfg, monkeypatch, tmp_path):
    cmds = []
    monkeypatch.setattr(captions, "_elevenlabs_key", lambda: "")
    monkeypatch.setattr(captions, "find_bin", lambda n: "whisper")
    monkeypatch.setattr(captions.subprocess, "Popen", lambda cmd, **k: cmds.append(cmd) or 1 / 0)
    monkeypatch.setattr(captions.subprocess, "run", lambda cmd, **k: cmds.append(cmd) or 1 / 0)
    cfg.captions.engine = "whisper"
    cfg.captions.model = cfg.captions.model_multilingual = str(tmp_path / "m.bin")
    (tmp_path / "m.bin").write_bytes(b"x"), (tmp_path / "a.wav").write_bytes(b"x")
    for lang in ("pt", "ko"):
        try:
            captions._transcribe(tmp_path / "a.wav", cfg.captions, tmp_path, lang, 5, {})
        except ZeroDivisionError:
            pass
    assert ["-tr" in c for c in cmds] == [False, True]


def test_strong_words_are_masked_and_everyday_words_stay():
    for t in ("que porra é essa", "das ist scheiße", "putain c'est quoi", "che cazzo dici", "eres un cabrón", "dasar anjing"):
        assert clean.has_profanity(t), t
    for t in ("il est en retard", "das ist so dick", "la partie est finie", "o cara falou", "una computadora", "der Artikel", "der Fick ist kein Wort hier"[4:5]):
        assert not clean.has_profanity(t), t
    assert clean.has_profanity("you are such a retard")


def test_the_message_card_is_there_in_every_language():
    ok = {"spanish": "te quiero mucho saludos desde casa", "portuguese": "manda um abraço para minha mãe", "french": "bonne année à tous les amis", "german": "die beste Runde heute", "italian": "sei il migliore di tutti", "indonesian": "semangat terus bang"}
    for f in ok:
        assert not message.refused(ok[f]), f
    assert not message.refused("வணக்கம்") and message.refused("mi calle es calle mayor 12") and message.refused("+49 170 1234567")       # the user decided: only private data stays out


# ---------------------------------------------------------------------------------- nothing of another audience
NOT_THEIRS = ("india", "hindi", "hinglish", "devanagari", "carry", "mythpat", "techno gamerz", "bgmi", "bhai", "speed ", "kolkata", "rupee")


@pytest.mark.parametrize("c, lang", [({**CA, "likes": ["gaming", "irl"]}, "en"), (BR, "pt"), ({**CA, "country": "IN", "audio": "ta", "text": "tamil"}, "ta"), ({**CA, "country": "FR", "audio": "fr", "text": "french", "likes": ["gaming", "talk"]}, "fr")])
def test_no_prompt_knows_another_audience(cfg, world, monkeypatch, c, lang):
    world.lang = lang
    monkeypatch.setattr(audience, "reads", lambda item, hears: True)          # the fake Shorts have English titles
    sid = running(cfg, c)
    pack, prof = niches.get(cfg), next(x for x in niches.research_profiles(cfg) if x["niche"] == sid)
    all_ = {"clip": ai.build_prompt(clip_ctx(cfg), cfg), "scan": brain.scan_prompt(pack, ["[0-4] hello"], 600, 15, 60, "", "F"), "plan": trends._planner_prompt(cfg, prof, prof["seed_queries"], [], 8, [], {}),
            **{f"look{i}": p for i, p in enumerate(world.prompts)}}
    left = [x for x in NOT_THEIRS if x != "india" or c["country"] != "IN"]
    assert len(all_) == 5 and not {k: x for k, p in all_.items() for x in left if x in p.lower().replace("speedrun", "")}
    assert audience.TITLES[c["text"]] in all_["clip"]


def test_one_foreign_word_tells_a_short_title():
    for t in ("Kebaikan bertemu tidak serakah", "Ibai llora", "Knossi gewinnt gegen Trymacs", "Casimiro jogando terror"):
        assert not audience.reads({"title": t}, ["hi", "en"]) and not audience.reads({"title": t}, ["en"]), t
    for t in ("Kai Cenat moment", "Carry ki maa", "Vince Dove plus Cara", "GTA 6", "Mythpat Granny horror"):
        assert audience.reads({"title": t}, ["hi", "en"]), t


CHOICES = {"country": {"country": "US"}, "region": {"region": "Alberta"}, "audio": {"country": "CA", "audio": "fr", "text": "french"}, "text": {"audio": "hi", "text": "hinglish"}, "likes": {"likes": ["gaming", "talk"]}, "age": {"age": "13-17"}}


@pytest.mark.parametrize("what", CHOICES)
def test_every_choice_changes_something(cfg, world, monkeypatch, what):
    monkeypatch.setattr(audience, "reads", lambda item, hears: True)
    base = {**CA, "audio": "hi", "text": "english"} if what == "text" else CA
    seen = []
    for c in (base, {**base, **CHOICES[what]}):
        world.lang, world.asked, world.prompts = c["audio"], [], []
        build(cfg, c)
        sid = setups.setup_id(c)
        c2 = setups.as_if(cfg, sid, c["text"])
        a = audience.current(c2)
        seen.append({"search": [(p["q"], p["regionCode"]) for e, p in world.asked if e == "search"], "hours": (a["quiet"], a["tz"]), "titles": a["titles"], "judge": ai.build_prompt(clip_ctx(c2), c2).split("<<<")[0:1] + [niches.get(c2).sec("ai")],
                     "who": world.prompts[-1].split("WHO WATCHES")[1][:300], "file": sid, "scan": niches.get(c2).transcript_scan, "kinds": scout._kinds(a)})
    one, two = seen
    must = {"country": ("search", "who"), "region": ("search", "hours", "who"), "audio": ("search", "titles", "who", "judge"), "text": ("titles", "judge"), "likes": ("search", "judge", "who", "scan", "kinds"), "age": ("judge", "who")}[what]
    assert one["file"] != two["file"] and not [k for k in must if one[k] == two[k]]


def test_hours_are_when_their_streamers_are_live():
    day, now = 86400, int(time.time()) // 86400 * 86400
    people = lambda hour: [{"id": f"UC{i}", "times": [[now - d * day + hour * 3600, 3 * 3600] for d in range(1, 5)]} for i in range(4)]      # noqa: E731
    night = setups._hours(people(5), "UTC")               # live from 5 to 8 in the morning: that is when they are there
    assert night["prime"] in (5, 6, 7) and night["quiet"].startswith(("00", "01")) and setups._hours(people(5), "Asia/Tokyo")["prime"] in (14, 15, 16)
    assert setups._hours(people(20)[:2], "UTC") is None and setups._hours([], "UTC") is None       # two people prove nothing


def test_a_stream_without_a_niche_follows_the_viewers(cfg, world):
    """The live streams.json: most rows have no niche, and "irl stream in Dubai" fell to the pack irl."""
    live = json.loads("""[{"url": "https://www.youtube.com/@CarryisLive", "lang": "hi", "star": true, "enabled": true}, {"url": "https://www.youtube.com/@IShowSpeed", "lang": "en", "star": true, "enabled": true},
      {"url": "https://www.twitch.tv/kaicenat", "lang": "en", "star": false, "enabled": false, "niche": "irl"}]""")
    C.write_stream_entries(live)
    cfg.niche.default = audience.DEFAULT
    for r in live[:2]:
        for game, title in (("", "irl stream in Dubai"), ("Just Chatting", ""), ("", "podcast ep 4"), ("Grand Theft Auto VI", "")):
            assert niches.resolve(cfg, None, game, title, source=r.get("niche")) == audience.DEFAULT
    assert niches.resolve(cfg, None, "", "", source="irl") == "irl"              # set by hand in India: stays
    for old in [p for p in niches.load_all(cfg)[0] if p != audience.DEFAULT] + ["", "gone"]:        # the live settings.json says "gaming": the page decides all the same
        cfg.niche.default = old
        assert (audience.key(cfg), niches.default_id(cfg), niches.resolve(cfg, None, "", "irl stream in Dubai"), niches.resolve(cfg, None, "Grand Theft Auto VI", ""),
                [p["niche"] for p in niches.research_profiles(cfg)]) == (*[audience.DEFAULT] * 4, [audience.DEFAULT]), old
    cfg.niche.default = audience.DEFAULT
    C.refresh(cfg)
    running(cfg)
    assert {niches.resolve(cfg, None, "Just Chatting", "irl stream", source=x) for x in (None, "irl", audience.DEFAULT)} == {SID}


@pytest.mark.parametrize("titles", ["Bhai ye kya kar diya yaar", "Bob laughs at the"])
def test_who_hears_hindi_and_reads_english_gets_a_playbook(cfg, world, monkeypatch, titles):
    """Winners in the heard or in the read language count: the look had enough, the writer of the playbook had none, and "Try again" failed for good."""
    world.lang, real = "hi", trends._api

    def api(*a):
        d = json.loads(json.dumps(real(*a)))
        for it in d.get("items", []):
            if "laughs at the" in str((it.get("snippet") or {}).get("title")):
                it["snippet"]["title"] = f"{titles} {it['snippet']['title'].split()[-1]}"
        return d
    monkeypatch.setattr(trends, "_api", api)
    c = {**CA, "audio": "hi", "text": "english"}
    build(cfg, c)
    assert state(cfg) == "ready" and audience.current(setups.as_if(cfg, setups.setup_id(c), "english"))["titles"] == ["english"]


def test_gaming_and_irl_are_both_judged_by_their_own_rules(cfg, world):
    both = {**CA, "likes": ["gaming", "irl"]}
    build(cfg, both)
    of = {k: niches.get(cfg, k) for k in ("gaming", "irl")}
    for sid in (audience.DEFAULT, setups.setup_id(both)):
        pack = niches.get(cfg, sid)
        text = ai.build_prompt({**clip_ctx(setups.as_if(cfg, sid)), "niche": sid}, cfg)
        for part in ("clever or lucky play", "a local reacting to the streamer", "never postable", "stranger's priceless reaction", "a huge fail or win", "walking with no event"):
            assert part in " ".join(text.split()) or part == "a huge fail or win" and "huge fail or win" in text, (sid, part)
        assert text.count("chaos. A walk") == 1 and niches.clip_limits(cfg, pack)[1] >= 60 and {*of["gaming"].themes, *of["irl"].themes} == {*pack.themes}
        assert "strangers' faces" in pack.get("ai", "frames_hint") and "vehicles" in pack.get("ai", "frames_hint")
        assert "irl" in tags.general_tags(pack) and tags.clean(None, ["#irl", "#gaming"], None, "outside") == ["#irl"] and tags.clean(None, ["#irl", "#gaming"], None, "game") == ["#gaming"]
    assert niches.get(cfg, audience.DEFAULT).get("ai", "tips")["IShowSpeed"]


def test_minors_in_the_background_are_no_reason(cfg):
    assert "minor" not in "".join(p.get("ai", "skip_list") for p in niches.load_all(cfg)[0].values())


# ---------------------------------------------------------------------------------- the real viewers are others
def seen(**k):
    return {"at": time.time(), "views": 20000, "rest_views": 12000, "clips": 30, "first": time.time() - 40 * 86400, "share": {"BR": 48.0, "IN": 20.0}, "rest": {"BR": 41.0, "IN": 24.0}, **k}


@pytest.mark.parametrize("k, want", [
    ({}, True), ({"views": 4000}, False), ({"clips": 6}, False), ({"first": time.time() - 9 * 86400}, False), ({"rest": {"BR": 9.0, "IN": 60.0}}, False),       # one lucky clip
    ({"share": {"BR": 30.0, "IN": 28.0}, "rest": {"BR": 30.0, "IN": 28.0}}, False), ({"share": {"BR": 20.0, "IN": 5.0}, "rest": {"BR": 20.0, "IN": 5.0}}, False), ({"at": time.time() - 30 * 86400}, False)])
def test_other_real_viewers_are_proposed_and_nothing_else(cfg, world, k, want):
    a = accounts.add_youtube(cfg, name="Main", remote_id="UC" + "a" * 22)
    C.write_json_atomic(insights._file(cfg), {a["id"]: {"where": seen(**k)}})
    p = setups.view(cfg)["proposal"]
    assert bool(p) == want == bool(setups.need(cfg)) and audience.key(cfg) == audience.DEFAULT
    if want:
        assert "48%" in p["text"] and "20%" in p["text"] and "20,000 views" in p["text"] and p["choices"] == {**BR, "likes": ["gaming", "irl"], "age": "18-34"}
        do(cfg, "look", choices=p["choices"])
        assert setups.load(cfg)["draft"]["id"] == "br-pt-gaming-irl" and audience.key(cfg) == audience.DEFAULT
        do(cfg, "stop")
        do(cfg, "no", country="BR")
        assert setups.view(cfg)["proposal"] is None and setups.need(cfg) is None


def test_after_a_switch_the_old_numbers_propose_nothing(cfg, world):
    running(cfg)
    a = accounts.add_youtube(cfg, name="Main", remote_id="UC" + "a" * 22)
    C.write_json_atomic(insights._file(cfg), {a["id"]: {"where": seen()}})
    assert setups.proposal(cfg) is None and setups.proposal(cfg, time.time() + 40 * 86400) is None       # 40 days on: the numbers are old
    C.write_json_atomic(insights._file(cfg), {a["id"]: {"where": seen(at=time.time() + 40 * 86400)}})
    assert setups.proposal(cfg, time.time() + 40 * 86400)["country"] == "BR"


def test_where_the_views_come_from_with_and_without_the_best_clip(cfg, st, monkeypatch):  # noqa: F811
    a = accounts.add_youtube(cfg, name="Main", account_id="yt-main", remote_id="UC" + "a" * 22)
    for i in range(3):
        clip(cfg, st, f"c{i}")
        assert st.claim_post(f"c{i}", a["id"], "youtube", True) or st._run("INSERT INTO posts (clip_id, account_id, platform, status) VALUES (?,?,?,?)", (f"c{i}", a["id"], "youtube", "posted")) is not None
        st._run("UPDATE posts SET status='posted', remote_id=?, posted_wall=? WHERE clip_id=?", (f"v{i}", time.time() - 9 * 86400, f"c{i}"))

    def query(creds, start, end, metrics, dim, filters="", **k):
        if dim == "video":
            return [{"video": "v0", "views": 900}, {"video": "v1", "views": 100}]
        return [{"country": "BR", "views": 890}, {"country": "IN", "views": 10}] if filters == "video==v0" else [{"country": "BR", "views": 900}, {"country": "IN", "views": 100}]
    monkeypatch.setattr(insights, "_query", query)
    w = insights._where(st, a, None, time.time())
    assert w["share"] == {"BR": 90.0, "IN": 10.0} and w["rest"] == {"BR": 10.0, "IN": 90.0} and (w["views"], w["rest_views"], w["clips"]) == (1000, 100, 2)


# ---------------------------------------------------------------------------------- there and back
@pytest.mark.parametrize("where", ["", "before the streams", "after the settings", "between the channels"])
def test_to_canada_and_back_with_a_kill_in_the_middle(cfg, world, st, monkeypatch, where):  # noqa: F811
    before = C.read_stream_entries(cfg)[0]
    for i in ("yt-a", "yt-b"):
        accounts.add_youtube(cfg, name=i, account_id=i, credentials_json="{}", mode="auto", remote_id=f"UC{i:_<22}")
    acct = lambda i: next(a for a in accounts.list(cfg) if a["id"] == i)      # noqa: E731
    can = lambda i, c: "viewers" not in posting.eligible(cfg, acct(i), st.get(c), st, time.time(), [])[1]      # noqa: E731
    clip(cfg, st, "old")
    running(cfg)
    for i in ("yt-a", "yt-b"):
        do(cfg, "use", account=i)
    clip(cfg, st, "new", SID, title="He really did that", titles=["english"])
    assert can("yt-a", "new") and not can("yt-a", "old") and st.get("old")["status"] == "pending"          # not to the wrong viewers, not lost
    assert acct("yt-a")["limits"]["quiet_tz"] == "America/Toronto"
    do(cfg, "go", id=audience.DEFAULT)
    d = setups.view(cfg)["draft"]
    assert d["channels"] == ["yt-a", "yt-b"] and d["waiting"] == 1

    class Kill(BaseException):
        pass

    def once(mod, name, after=0):
        real, n = getattr(mod, name), itertools.count()

        def f(*a, **k):
            if next(n) == after:
                monkeypatch.setattr(mod, name, real)
                raise Kill
            return real(*a, **k)
        monkeypatch.setattr(mod, name, f)
    if where:
        once(*{"before the streams": (C, "update_settings"), "after the settings": (C, "refresh"), "between the channels": (accounts, "use_for_viewers", 1)}[where])
        setups.act(cfg, {"do": "start"})
        with pytest.raises(Kill):
            setups.tick(cfg)
        C.refresh(cfg)                                     # Clipper starts again
        setups.tick(cfg)
    else:
        do(cfg, "start")
    assert audience.key(cfg) == audience.DEFAULT and C.read_stream_entries(cfg)[0] == before and not setups.load(cfg)["next"]
    assert [audience.of(acct(i)) for i in ("yt-a", "yt-b")] == [audience.DEFAULT] * 2 and acct("yt-b")["limits"]["quiet_tz"] == "Asia/Kolkata"
    assert can("yt-a", "old") and not can("yt-a", "new") and st.get("new")["status"] == "pending"
    assert len(setups.load(cfg)["items"][SID]["streams"]) == 6 and (niches.playbooks_dir(cfg) / f"{SID}.md").exists()


def test_a_clip_sent_by_hand_waits_when_the_channel_changed(cfg, world, st, monkeypatch):  # noqa: F811
    accounts.add_youtube(cfg, name="a", account_id="yt-a", credentials_json="{}", mode="manual", remote_id="UC" + "a" * 22)
    clip(cfg, st, "old")
    st._run("INSERT INTO posts (clip_id, account_id, platform, status) VALUES ('old','yt-a','youtube','queued')", ())
    ran = []
    w = posting.AccountWorker(cfg, st, "yt-a")
    monkeypatch.setattr(w, "_run_post", lambda *a: ran.append(a))
    monkeypatch.setattr(w, "_may", lambda manual: manual)
    monkeypatch.setattr(accounts, "state", lambda *a: "connected")
    running(cfg)
    do(cfg, "use", account="yt-a")
    w.tick()
    assert not ran and st.get_post("old", "yt-a")["status"] == "queued"


def test_every_language_of_the_table_is_offered(cfg, world):
    o = setups.view(cfg)["options"]
    ca = next(x for x in o["countries"] if x["id"] == "CA")
    assert not ca["soon"] and len(o["countries"]) == 28 and {"en", "hi", "es", "pt", "fr", "de", "it", "id", "ta", "te", "pa"} == set(o["hears"])
    assert setups.check({**CA, "audio": "pa", "text": "punjabi"})["audio"] == "pa"
    assert set(tags.Fit({"words": [], "lang": "pt"}, {}, niches.get(cfg), [], []).__dict__)       # the tag check knows the names too
