"""Trending tags of the day, the shared YouTube search counter, and old snapshots."""
from __future__ import annotations

import io
import json
import threading
import time
import urllib.error

import pytest
from test_names import SAID, ctx, reply

from clipper import ai, names, niches, tags, trends
from clipper import config as C

NOW = time.time()
OWN = "UC" + "o" * 22


@pytest.fixture
def prof(cfg):
    cfg.niche.default = "indian-gaming"
    return trends._profiles(cfg)[0]


def short(n, title, ch=None, rate=100.0, **k):
    return {"video_id": f"v{n:010d}", "title": title + " bgmi", "is_short": True, "source": "search", "channel_id": ch or f"UC{n:022d}",
            "channel_title": f"chan {n}", "velocity": rate, "gain_per_hour": None, "niche": "indian-gaming", **k}


def snap(cfg, items, hours=0.1):
    ts = time.time() - hours * 3600
    C.write_json_atomic(trends.tdir(cfg) / "snapshots" / (time.strftime("%Y-%m-%dT%H%M", time.localtime(ts)) + ".json"),
                        {"ran_at": trends.datetime.fromtimestamp(ts).astimezone().isoformat(), "items": items})


def got(cfg, prof, own=()):
    return {t["tag"]: t for t in tags.update(cfg, prof, own)}


def trending(cfg, *names_):
    C.write_json_atomic(trends.tdir(cfg) / "tags.json", {"indian-gaming": {"updated": time.time(), "tags": [
        {"tag": t, "score": 9, "vph": 1000, "channels": 5, "videos": 6, "rising": False} for t in names_]}})


# ---------------------------------------------------------------------------------- what trends
def test_one_viral_video_or_one_busy_channel_makes_no_trend(cfg, prof):
    snap(cfg, [short(1, "#onehit", rate=900000), *(short(10 + i, "#busy", ch="UC" + "b" * 22, rate=50000) for i in range(9)),
               short(30, "#hit3", rate=900000), short(31, "#hit3", rate=1), short(32, "#hit3", rate=1),
               *(short(40 + i, "#many", rate=80) for i in range(5)), *(short(60 + i, "#ours", ch=OWN) for i in range(5))])
    t = got(cfg, prof, {OWN})
    assert "onehit" not in t and "busy" not in t and "ours" not in t and t["many"]["channels"] == 5
    assert t["many"]["score"] > 5 * t["hit3"]["score"]


def test_tags_come_from_titles_descriptions_and_video_tags(cfg, prof):
    snap(cfg, [short(1, "x #Sq-Uad!", description="fun #clutch"), short(2, "x", tags=["clutch", "carry minati", "गेमिंग"]), short(3, "#clutch #shorts #viral #sexy", tags=["Carry Minati", "गेमिंग"]),
               short(4, "#carryminati", tags=["गेमिंग", "sexy", "viral"]), short(5, "#sexy #viral"), {**short(6, "#clutch"), "title": "#clutch off topic"}])
    t = got(cfg, prof)
    assert t["clutch"]["channels"] == 3 and "carryminati" in t and "गेमिंग" in t and not {"viral", "sexy", "shorts"} & set(t)


def test_a_clip_channels_own_name_is_not_a_tag(cfg, prof):
    snap(cfg, [short(i, "#clipkings #ishowspeed", channel_title="Clip Kings" if i == 1 else "IShowSpeed") for i in range(1, 5)])
    assert set(got(cfg, prof)) == {"ishowspeed", } | ({"bgmi"} & set(got(cfg, prof)))


def test_rising_and_age(cfg, prof):
    snap(cfg, [short(i, "#steady #growing", rate=100) for i in range(4)], hours=24)
    snap(cfg, [*(short(i, "#steady #growing", rate=100) for i in range(4)), *(short(10 + i, "#growing #fresh", rate=100) for i in range(4))])
    t = got(cfg, prof)
    assert t["growing"]["rising"] and t["fresh"]["rising"] and not t["steady"]["rising"]
    assert [x["tag"] for x in tags.today(cfg, "indian-gaming")]
    d = json.loads((trends.tdir(cfg) / "tags.json").read_text(encoding="utf-8"))
    d["indian-gaming"]["updated"] -= 3.1 * 86400
    C.write_json_atomic(trends.tdir(cfg) / "tags.json", d)
    assert tags.today(cfg, "indian-gaming") == [] and tags.view(cfg)["niches"]["indian-gaming"]["fresh"] is False


def test_the_first_day_calls_nothing_rising(cfg, prof):
    snap(cfg, [short(i, "#clutch") for i in range(6)])
    assert not got(cfg, prof)["clutch"]["rising"]


def test_api_tags_are_kept_in_the_snapshot():
    m = trends._video_meta({"snippet": {"title": "t", "tags": ["a b"] * 50}})
    assert len(m["tags"]) == 30 and trends._trim_item({"tags": m["tags"]})["tags"]


# ---------------------------------------------------------------------------------- does it fit
def why(cfg, tag, about=(), said=SAID, theme="funny", **k):
    pack = niches.get(cfg, "indian-gaming")
    c = ctx(said=said, **k)
    return bool(tags.Fit(c, names.load(cfg, pack), pack, c["words"], about, theme).why(tag))


@pytest.mark.parametrize("tag, k, fits", [
    ("bgmi", {}, False), ("bgmi", {"about": ["BGMI"]}, True), ("bgmifunny", {"about": ["BGMI"]}, True), ("bgmijapan", {"about": ["BGMI"]}, False),
    ("gta", {"stream_title": "GTA live"}, False), ("gta", {"said": "GTA khelo"}, True), ("japan", {}, False), ("japan", {"said": "hum Japan ja rahe hain"}, True), ("bigg boss", {}, False), ("srk", {"about": ["BGMI"]}, False),
    ("christmas", {}, False), ("christmas", {"stream_title": "CHRISTMAS LIVE"}, False), ("ishowspeed", {}, False), ("speed", {"said": "full speed mein"}, False),
    ("speed", {"about": ["IShowSpeed"]}, True), ("carryminati", {"about": ["CarryMinati"]}, True), ("speedvscarryminati", {"about": ["IShowSpeed"]}, False),
    ("gaming", {}, True), ("indiangaming", {}, True), ("indiangaming", {"said": "what is this game bro", "lang": "en"}, False),
    ("funny", {}, True), ("funny", {"theme": "wholesome"}, False), ("hindi", {}, True), ("tamil", {}, False), ("hindigaming", {}, True), ("viral", {}, False),
    ("sexy", {"said": "sexy car"}, False), ("modi", {"said": "modi ji"}, False), ("पुलिस", {"said": "पुलिस आ गई"}, True), ("police", {"said": "police aa gayi"}, True), ("", {}, False)])
def test_fit(cfg, tag, k, fits):
    assert why(cfg, tag, **k) is fits


def decide(cfg, c=None, **k):
    cfg.niche.default = "indian-gaming"
    return ai.validate(reply(**k), c or ctx(), cfg)


def test_a_clip_gets_up_to_five_true_hashtags(cfg):
    trending(cfg, "japan", "funnymoments", "gaming", "streamer", "ishowspeed")
    d = decide(cfg, trend_tags=["japan", "ishowspeed", "gaming", "#notlisted", "funnymoments"], hashtags=["#srk", "#christmas"], theme="funny", setting="game")
    assert d["hashtags"] == ["#CarryisLive", "#SouravJoshi", "#gaming", "#funnymoments", "#shorts"] and d["trend_tags"] == ["gaming", "funnymoments"]
    assert "gaming" in d["tags"] and "#SouravJoshi" in d["description"] and not {"srk", "japan"} & {t.lower() for t in d["tags"]}
    d = decide(cfg, trend_tags="gaming", hashtags=None, subjects=[], setting="show", theme="wholesome", )
    assert d["hashtags"] == ["#CarryisLive", "#shorts"] and d["trend_tags"] == []          # said, but the AI names no subject


def test_no_fresh_list_means_the_fixed_tags_and_they_change(cfg):
    seen, recent = [], []
    for _ in range(4):
        d = decide(cfg, ctx(stream_title="live", said="chalo", recent_hashtags=[h for r in recent[:3] for h in r]), subjects=[], hashtags=[], setting="game")
        assert len(d["hashtags"]) == 4 and d["trend_tags"] == []
        recent.insert(0, d["hashtags"])
        seen.append(tuple(d["hashtags"][1:3]))
    assert len(set(seen)) == 4


def test_the_ai_chooses_from_a_checked_list(cfg):
    trending(cfg, "japan", "gaming", "souravjoshi", "ishowspeed", "streamer")
    cfg.niche.default = "indian-gaming"
    p = ai.build_prompt(ctx(recent_hashtags=["#streamer"]), cfg)
    line = p[p.index("TREND_TAGS"):p.index("PLATFORM POLICY")]
    assert "#gaming" in line and "#souravjoshi" in line and "japan" not in line and "ishowspeed" not in line and "#streamer" not in line
    (trends.tdir(cfg) / "tags.json").unlink()
    assert "TREND_TAGS" not in ai.build_prompt(ctx(), cfg)


def test_a_game_on_the_screen_needs_no_words(cfg):
    game = {"name": "Free Fire", "kind": "game", "relation": "playing", "in_clip": True}
    assert "#FreeFire" in decide(cfg, subjects=[game], hashtags=["#freefire"])["hashtags"]
    assert "#freefire" not in decide(cfg, subjects=[], hashtags=["#freefire"])["hashtags"]


def test_the_tag_field_stays_under_500_characters(cfg):
    out = ai.fix_tags([f"tag number {i} is quite long indeed {i}" for i in range(40)], ctx(subjects=[]))
    assert len(", ".join(out)) < 500 and sum(len(t) + 3 for t in out) <= 480


def test_own_posts_are_compared_with_and_without_trending_tags():
    def post(v, t):
        return {"age_hours": 100, "views": v, "title": "x", "duration_s": 20, "ours": trends._ours({"created_wall": 2e9, "ai_json": json.dumps({} if t is None else {"trend_tags": t})})}
    by = trends.own_summary([*(post(900, ["bgmi"]) for _ in range(5)), *(post(100, []) for _ in range(5)), *(post(5, None) for _ in range(5))])["by"]["trending tags"]
    assert by["used"]["n"] == by["none"]["n"] == 5 and by["used"]["ratio"] > by["none"]["ratio"]


# ---------------------------------------------------------------------------------- switches and page
def test_block_and_always(api, cfg):
    trending(cfg, "gaming", "streamer")
    post = lambda **k: api.post("/api/trends/tags", k)          # noqa: E731
    assert post(tag="#Gaming", action="block")[0] == 200 and [t["tag"] for t in tags.today(cfg, "indian-gaming")] == ["streamer"]
    assert "#gaming" not in decide(cfg, trend_tags=["gaming"], hashtags=["#gaming"], setting="game")["hashtags"]
    assert post(tag="japan", action="always")[0] == 200
    assert "#japan" not in decide(cfg)["hashtags"] and "#japan" in decide(cfg, ctx(said=SAID + " Japan"))["hashtags"]      # still has to be true
    v = json.loads(api.get("/api/trends")[1])["tags"]
    assert v["block"] == ["gaming"] and v["always"] == ["japan"] and [t["use"] for t in v["niches"]["indian-gaming"]["tags"]] == ["On gaming clips", "On clips of live streams"]
    post(tag="gaming", action="always")
    assert tags.rules(cfg) == {"block": [], "always": ["japan", "gaming"]}
    post(tag="gaming", action="clear")
    assert tags.rules(cfg)["always"] == ["japan"]
    assert [post(tag=t, action=a)[0] for t, a in (("", "block"), ("x" * 40, "block"), ("a1", "maybe"), ("sexy", "always"), (["x"], None))] == [400] * 5


# ---------------------------------------------------------------------------------- the shared counter
@pytest.fixture
def answer(monkeypatch):
    calls = []
    monkeypatch.setattr(trends, "_api", lambda key, ep, params: calls.append(ep) or {"items": []})
    return calls


def test_searches_of_everything_stop_at_80(cfg, answer):
    cfg.trends.api_daily_budget = 9500
    find, radar = trends.Budget(cfg, "gameplay"), trends.Budget(cfg)
    for _ in range(14):
        find.api("k", "search", {}, 100)
    with pytest.raises(trends.BudgetExceeded):
        find.api("k", "search", {}, 100)                         # the finder's own part
    find.api("k", "videos", {}, 1)
    for _ in range(66):
        radar.api("k", "search", {}, 100)
    with pytest.raises(trends.BudgetExceeded):
        radar.api("k", "search", {}, 100)
    radar.api("k", "videos", {}, 1)                              # other calls have their own limit
    assert answer.count("search") == 80
    q = trends.quota_status(cfg)
    assert q["searches"] == 80 and q["used"] == 6601 and trends.Budget(cfg, "gameplay").used == 1401


def test_two_programs_do_not_lose_counts(cfg, answer):
    cfg.trends.api_daily_budget = 9500

    def work(p):
        b = trends.Budget(cfg, p)
        for _ in range(10):
            b.api("k", "search", {}, 100)
    ts = [threading.Thread(target=work, args=(p,)) for p in ("trends", "gameplay", "trends")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert trends.quota_status(cfg)["searches"] == 30


def test_the_radars_unit_budget_still_holds_and_old_files_count(cfg, answer):
    C.write_json_atomic(trends.tdir(cfg) / "quota.json", {"date": trends._today(), "used": 2934, "budget": 3000})
    b = trends.Budget(cfg)
    assert b.used == 2934 and trends.quota_status(cfg)["searches"] == 29
    with pytest.raises(trends.BudgetExceeded):
        b.api("k", "search", {}, 100)
    C.write_json_atomic(trends.tdir(cfg) / "quota.json", {"date": "2020-01-01", "used": 2934, "searches": 80})
    assert trends.Budget(cfg).used == 0 and trends.quota_status(cfg)["searches"] == 0


def test_youtubes_own_no_is_remembered(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(trends, "api_key", lambda c: "K" * 30)

    def refuse(req, timeout):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}'))
    monkeypatch.setattr(trends.urllib.request, "urlopen", refuse)
    info = {"error": ""}
    b = trends.Budget(cfg)
    assert trends._api_pass(b, "K" * 30, "search", [("search", {}, 100)] * 5, info) == [] and b.exhausted and b.skipped == ["search"] and not info["error"]
    with pytest.raises(trends.BudgetExceeded):
        trends.Budget(cfg, "gameplay").api("K" * 30, "search", {}, 100)
    assert len(calls) == 1 and trends.quota_status(cfg)["full"]
    monkeypatch.setattr(trends.urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(
        urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b'{"reason":"rateLimitExceeded"}'))))
    with pytest.raises(trends.ApiError):                         # too fast is not used up
        b.api("K" * 30, "videos", {}, 1)


def test_the_day_is_youtubes_day(monkeypatch):
    class D(trends.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 5, 0, tzinfo=trends.timezone.utc).astimezone(tz)
    monkeypatch.setattr(trends, "datetime", D)
    assert trends._today() == "2026-12-28"


# ---------------------------------------------------------------------------------- old snapshots
def test_snapshots_go_after_30_days_and_the_playbook_stays(cfg, prof):
    snap(cfg, [], hours=24 * 31)
    snap(cfg, [], hours=24 * 29)
    sd = trends.tdir(cfg) / "snapshots"
    (sd / "my notes.json").write_text("{}")
    learned = niches.playbooks_dir(cfg) / "indian-gaming.titles.json"
    C.write_json_atomic(learned, {"shares": {"english": 80}})
    assert trends.prune_snapshots(cfg) == 1 and len(list(sd.glob("20*.json"))) == 1 and (sd / "my notes.json").exists() and learned.exists()
    snap(cfg, [], hours=24 * 40)
    trends._save_snapshot(cfg, trends.now_iso(), [])
    assert len(list(sd.glob("20*.json"))) == 2


def test_they_go_while_the_radar_is_off(cfg):
    cfg.trends.enabled = False
    snap(cfg, [], hours=24 * 31)
    stop = threading.Event()
    r = trends.TrendRadar(cfg, None, stop)
    stop.wait = lambda s, n=[0]: n.__setitem__(0, n[0] + 1) or n[0] > 1         # one round
    r.run()
    assert not list((trends.tdir(cfg) / "snapshots").glob("*.json"))


# ---------------------------------------------------------------------------------- the reviewer's findings
# the tester's lists
BAD_WORDS = """chutiya chutiye chutiyapa madarchod maderchod behenchod bhenchod bhosdike gandu gaandu harami haramkhor kutta kutte kamina randi randwa rand lund lauda loda lavde
    bsdk mkc bkl tatti saala saale suar fuck fucking bitch motherfucker asshole nigga nigger faggot retard whore slut dick pussy chinki jhaatu jhant chodu chakka
    hijra bakchod bakchodi चूतिया मादरचोद मादरजात बहनचोद भेनचोद भोसड़ीके गांडू गाँडू हरामी हरामखोर कुत्ता कमीना रंडी लंड लौड़ा लौड़े झाटू छक्का हिजड़ा साला भड़वा
    bhadwa bhadwe chudail hindu muslim islam allah hindutva mandir masjid quran jaishreeram jaishriram ramram allahuakbar christian sikh jesus church hinduism हिंदू
    हिन्दू मुस्लिम मुसलमान इस्लाम अल्लाह मंदिर मस्जिद कुरान जयश्रीराम सिख ईसाई हिंदुत्व हनुमान musalman ramji ramadan namaz bhagwan krishna shiva mahadev
    harharmahadev hanuman eid diwali modi modiji pmmodi narendramodi bjp congress aap rahulgandhi amitshah yogi yogiji yogiadityanath kejriwal election politics
    trump donaldtrump palestine israel gaza khalistan rss mamata pappu biden putin kashmir pakistanmurdabad मोदी मोदीजी नरेंद्रमोदी बीजेपी भाजपा कांग्रेस राहुलगांधी
    अमितशाह योगी केजरीवाल चुनाव राजनीति ट्रंप फिलिस्तीन इज़राइल गाज़ा खालिस्तान पाकिस्तानमुर्दाबाद sex sexy sexyvideo porn xxx nude nudes naked bikini boobs bhabhi
    desibhabhi hotbhabhi hotgirl onlyfans kamasutra nsfw adult 18plus nangi nanga chudai rape rapist viralmms kissing milf escort callgirl horny hentai सेक्स सेक्सी
    सेक्सीवीडियो पोर्न नंगी नंगा भाभी चुदाई बलात्कार न्यूड बिकिनी बूब्स अश्लील casino stake stakecasino betting onlinebetting 1xbet gambling gamble satta sattamatka
    matka rummy rummycircle teenpatti dream11 my11circle lottery jackpot poker aviator bet365 parimatch slots roulette कैसीनो सट्टा सट्टामटका मटका रमी तीनपत्ती
    ड्रीम11 लॉटरी जुआ जैकपॉट जुआरी desichutiya bhosdikewale modijilive sexyvideos hindumuslimfight rummygame stakecasinoindia sattaking bjpwin सेक्सीवीडियोलाइव
    मोदीसरकार चूतियापंती हिंदूमुस्लिम gandulog randikhana gaming_sexy Se-xy s.e.x mo-di सट्टाकिंग""".split()
GOOD_WORDS = """selection teamselection trumpet islamabad hyderabad allahabad hindustan hindustani gazab gazabmoment naziya nazir nazrana peacock cocktail shuttlecock essex sussex
    middlesex assassin assassinscreed class classic glass grass bass bassi passion compass analysis assist sexagon scunthorpe matkakulfi satara sattar crummy modify
    modifiedcar modification modishirt commodity stakes mistake stakeholder steak classmate titanic titan title cocacola document basement shitake chunky
    congressional churchill sikhar shikhar shikhardhawan kuttanad rapid rapidfire rapidfires therapist grapes trapeze drape warzone war warrior warframe godofwar
    clashofclans callofduty hotel hotstar jiohotstar photo shot hotwheels gaya gayatri gaynor hometown homophone randiv randhawa random grandfinale brand brandnew
    hardik pundit pandya lundon chutney chutki parachute laudable applaud lavanya aapka aapki jews jewel jewellery religionfree ramen ramesh yogita yogurt yogesh
    pokemon pokerface election2 mandira islamic mms mma dhoni kashmiri kalkutta calcutta kolkata chota chotabheem hindi hindishorts bhabua harmless analog haramain
    ramp gambit gambler chessgambit jackpotgame betty better alphabet beta bettermoves boobytrap rasputin pushup gangsta hitman sexton dickens nigeria niger
    nigelfarage knight snigger spicy spice cumin document circumstance chaka chakka90 कुत्तागाड़ी चटनी हिंदी हिंदुस्तान गजब रैंडम होटल सलेक्शन युद्ध मोडिफाइड""".split()


def test_banned_words(cfg):
    assert [w for w in BAD_WORDS if not tags.banned(w)] == []
    assert tags.banned("latest bjp rally") and tags.banned("modi ji live") and not tags.banned("best bgmi clutch")


def test_clean_words_are_not_banned():
    # two of the tester's words stay banned: "jews" is a label for people, "jackpotgame" is gambling
    assert {w for w in GOOD_WORDS if tags.banned(w)} <= {"jews", "jackpotgame"}


@pytest.mark.parametrize("w", ["modiji", "चूतिया", "rummygame"])
def test_a_banned_word_gets_in_nowhere(cfg, w):
    trending(cfg, tags.norm(w))
    C.write_json_atomic(trends.tdir(cfg) / "tag_rules.json", {"block": [], "always": [tags.norm(w)]})
    d = decide(cfg, ctx(said=SAID + " " + w), subjects=[], trend_tags=[w], hashtags=["#" + w], tags=[w, w + " live"])
    assert not any(tags.norm(w) in tags.norm(t) for t in d["hashtags"] + d["tags"] + d["description"].split())


def test_youtube_tags_and_exports_follow_the_same_rules(cfg):
    from clipper import export, youtube
    c = ctx(said=SAID + " police")
    trending(cfg, "police")
    d = decide(cfg, c, trend_tags=["police"], setting="chat", tags=["christmas", "modi", "srk", "police", "Sourav Joshi", "trending shorts"], hashtags=["#police"])
    assert {"christmas", "modi", "srk", "trending shorts"}.isdisjoint(d["tags"]) and "police" in d["tags"] and "Sourav Joshi" in d["tags"]
    tags.set_rule(cfg, "police", "block")
    assert "police" not in decide(cfg, c, tags=["police"])["tags"]
    clip = {"id": "a", "title": "t", "description": d["description"], "tags_json": json.dumps(d["tags"]), "ai_json": json.dumps(d), "display_name": "CarryisLive", "niche": "indian-gaming"}
    body, cap = youtube.build_body(cfg, clip)["snippet"], export.social_caption({**clip, "ai_json": json.dumps({**d, "social_caption": "me when police"})}, cfg)
    assert "#police" in d["description"] and "#police" not in body["description"] + cap and "police" not in body["tags"]        # blocked after it was made
    assert "#SouravJoshi" in cap and "#bgmi" not in cap and "shorts" not in cap and "gaming" not in cap and "#streamer" in cap        # a fixed tag that names a game is not checked


def test_hashtags_are_letters_and_digits(cfg):
    names_ = {n: decide(cfg, ctx(display_name=n, stream_title="live police", handle="x"), subjects=[], hashtags=["#Ga-mi_ng!", "#पुलिस\u200d"], setting="game")["hashtags"] for n in ("कैरी", "Carry कैरी मिनाटी")}
    assert names_["Carry कैरी मिनाटी"][0] == "#Carry" and "#कैरी" not in names_["कैरी"]
    assert all(tags.norm(h) == h[1:].lower() for hs in names_.values() for h in hs) and "#Gaming" in names_["कैरी"] and "#पुलिस" not in names_["कैरी"]


def test_hindi_is_a_tag_only_when_hindi_is_spoken(cfg):
    assert why(cfg, "hindi", lang="hi") and not why(cfg, "hindi", said="what is this game bro", lang="hi") and not why(cfg, "hindi", said="", lang="hi")


def test_a_new_key_works_and_offline_costs_nothing(cfg, monkeypatch):
    def api(key, ep, params):
        e = trends.ApiError("x")
        e.quota, e.unsent = key == "old", key == "offline"
        if key != "new":
            raise e
        return {}
    monkeypatch.setattr(trends, "_api", api)
    b = trends.Budget(cfg)
    with pytest.raises(trends.ApiError):
        b.api("offline", "search", {}, 100)
    assert trends.quota_status(cfg)["searches"] == trends.quota_status(cfg)["used"] == b.used == 0
    for _ in range(2):
        with pytest.raises(trends.BudgetExceeded):
            b.api("old", "videos", {}, 1)
    assert trends.Budget(cfg).api("new", "videos", {}, 1) == {}


# ---------------------------------------------------------------------------------- the tester's findings
def test_a_free_word_of_the_ai_is_no_hashtag(cfg):
    c = ctx(said=SAID + " police riddle")
    d = decide(cfg, c, hashtags=["#police", "#riddle", "#Carry"], tags=["police"])
    assert not {"#police", "#riddle"} & set(d["hashtags"]) and "police" in d["tags"]
    trending(cfg, "police")
    assert "#police" in decide(cfg, c, trend_tags=["police"])["hashtags"] and "#police" not in decide(cfg, trend_tags=["police"])["hashtags"]


@pytest.mark.parametrize("k, sub, there", [
    ({"stream_title": "BGMI LIVE"}, None, False), ({"stream_title": "BGMI LIVE", "game": "BGMI", "key": "vod-youtube-x"}, None, False),
    ({"game": "BGMI", "key": "twitch-x"}, None, True), ({"game": "BGMI", "key": "twitch-x"}, False, False), ({"said": "arre bhai chalo BGMI khelte hain"}, None, False), ({"said": "arre bhai chalo BGMI khelte hain"}, True, True),
    ({"said": "arre bhai chalo BGMI khelte hain"}, False, False), ({"stream_title": "BGMI LIVE"}, True, True)])
def test_a_game_must_be_in_the_clip_itself(cfg, k, sub, there):
    subs = [] if sub is None else [{"name": "BGMI", "kind": "game", "relation": "playing" if sub else "stream theme", "in_clip": sub}]
    d = decide(cfg, ctx(**{"stream_title": "live", "said": "chalo bhai", **k}), subjects=subs, hashtags=["#bgmi"], tags=["BGMI"], setting=None)
    assert ("#BGMI" in d["hashtags"]) is there and ("BGMI" in d["tags"]) is there


@pytest.mark.parametrize("setting, want", [("game", {"#gaming"}), ("chat", {"#streamer"}), ("show", set()), ("nonsense", set())])
def test_gaming_and_streamer_only_where_they_are_true(cfg, setting, want):
    trending(cfg, "gaming", "streamer")
    d = decide(cfg, ctx(stream_title="live", said="chalo"), setting=setting, subjects=[], trend_tags=["gaming", "streamer"], theme="wholesome", hashtags=[])
    assert want <= set(d["hashtags"]) and ("#gaming" in d["hashtags"]) is (setting == "game") and (setting != "show" or d["hashtags"] == ["#CarryisLive", "#shorts"])


@pytest.mark.parametrize("bad", ["", "{", "null", "[]", '"x"', '{"date":5}', '{"date":"D","used":"abc"}', '{"date":"D","used":1,"by":{"trends":5}}'])
def test_a_damaged_counter_does_not_start_again(cfg, answer, api, bad):
    f, b = trends.tdir(cfg) / "quota.json", trends.Budget(cfg)
    b.api("k", "search", {}, 100)
    f.write_text(bad.replace("D", trends._today()))
    assert trends.quota_status(cfg)["searches"] == 1            # from the copy
    (trends.tdir(cfg) / "quota.json.bak").write_text(bad)
    assert trends.quota_status(cfg)["full"] and api.get("/api/trends")[0] == 200
    with pytest.raises(trends.BudgetExceeded):
        trends.Budget(cfg).api("k", "search", {}, 100)
    import os
    os.utime(f, (NOW - 2 * 86400,) * 2)                         # damaged on another day
    trends.Budget(cfg).api("k", "search", {}, 100)
    assert trends.quota_status(cfg)["searches"] == 1


def test_numbers_as_text_and_missing_parts_are_put_right(cfg, answer):
    C.write_json_atomic(trends.tdir(cfg) / "quota.json", {"date": trends._today(), "used": "7900", "searches": "79", "by": None})
    trends.Budget(cfg, "gameplay").api("k", "search", {}, 100)
    with pytest.raises(trends.BudgetExceeded):
        trends.Budget(cfg, "gameplay").api("k", "search", {}, 100)


@pytest.mark.parametrize("bad", ["{", "null", "[]", '{"indian-gaming":null}', '{"indian-gaming":{"updated":"x","tags":[]}}', '{"indian-gaming":{"updated":9e9}}',
                                 '{"indian-gaming":{"updated":9e9,"tags":[{},5,{"tag":null}]}}', '{"block":5}', '{"block":"abc","always":null}'])
def test_damaged_tag_files_crash_nothing(cfg, api, prof, bad):
    tags.set_rule(cfg, "police", "block")
    for n in ("tags.json", "tag_rules.json"):
        (trends.tdir(cfg) / n).write_text(bad)
    assert tags.rules(cfg)["block"] == ["police"]
    assert decide(cfg)["hashtags"] and api.get("/api/trends")[0] == 200
    snap(cfg, [None, "x", {}, {"video_id": "a"}, {**short(3, "#clutch"), "tags": "no"}, {**short(4, "#clutch"), "velocity": "abc"}])
    tags.update(cfg, prof)


def test_only_our_own_snapshots_are_deleted(cfg):
    sd = trends.tdir(cfg) / "snapshots"
    keep = ["notes.json", "0-notes.json", "2020-01-01.json", "2020-1-1T0101.json", "2020-13-45T9999.json", "2020-01-01T0101-copy.json"]
    for k in keep:
        C.write_json_atomic(sd / k, {})
    for i in range(61):
        snap(cfg, [], hours=i + 1)
    trends._save_snapshot(cfg, trends.now_iso(), [])
    assert all((sd / k).exists() for k in keep) and len(list(sd.glob("20*T*.json"))) - 3 == trends.MAX_SNAPSHOTS


# ---------------------------------------------------------------------------------- the reviewer's findings
def test_ordinary_words_are_no_names(cfg):
    c = ctx(stream_title="live", said="one among us has to go first bhai chalo")
    sub = {"name": "Among Us", "kind": "game", "relation": "talking about", "in_clip": True}
    assert "#AmongUs" not in decide(cfg, c, subjects=[], hashtags=["#amongus"])["hashtags"]
    assert "#AmongUs" in decide(cfg, c, subjects=[sub])["hashtags"]


@pytest.mark.parametrize("setting, there", [("game", True), ("", True), ("chat", False), ("outside", False)])
def test_the_category_counts_only_while_a_game_is_shown(cfg, setting, there):
    d = decide(cfg, ctx(stream_title="live", said="kal mera birthday tha", game="BGMI", key="twitch-x"), subjects=[], setting=setting, hashtags=[], tags=["BGMI"])
    assert ("#BGMI" in d["hashtags"]) is there and ("BGMI" in d["tags"]) is there


def test_a_tiktok_handle_is_no_hashtag(cfg):
    c = ctx(stream_title="", said="hello guys", key="tiktok-1", platform="tiktok", display_name="@user8273.xx", handle="user8273.xx")
    assert not any("user8273" in h.lower() for h in decide(cfg, c, subjects=[], setting="show", hashtags=[])["hashtags"])
