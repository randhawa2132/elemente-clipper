"""The playbook decides the title language: shares from the winners, a minimum for each language, moved by own results."""
from __future__ import annotations

import json

import pytest

from clipper import ai, niches, trends
from clipper import config as C

T = {"english": "Speed barks at a dog", "hinglish": "Mahi maar raha hai", "hindi": "कैरी ने मैच जीत लिया"}


@pytest.fixture
def prof(cfg):
    cfg.niche.default = "indian-gaming"
    return trends._profiles(cfg)[0]


def wins(**n):
    return [{"title": T[k], "views": 100000} for k, c in n.items() for _ in range(c)]


def own(**by):
    return {"by": {"title language": {k: {"n": n, "ratio": r} for k, (n, r) in by.items()}}}


def shares(cfg):
    return ai.title_mix(cfg, niches.get(cfg, "indian-gaming"), True)


def test_shares_start_from_the_winners_by_views(cfg, prof):
    d = trends.update_titles(cfg, prof, wins(english=6, hinglish=3, hindi=1), {})
    assert d["shares"] == {"english": 60, "hinglish": 30, "hindi": 10} == shares(cfg)
    w = wins(english=5, hinglish=5)
    w[0]["views"] = 600000                                      # one big Short weighs more
    assert trends.update_titles(cfg, prof, w, {})["shares"]["english"] > 45


def test_every_language_the_audience_reads_keeps_ten_percent(cfg, prof):
    d = trends.update_titles(cfg, prof, wins(english=20), {})
    assert d["shares"] == {"english": 80, "hinglish": 10, "hindi": 10}
    d = trends.update_titles(cfg, prof, wins(english=20), own(english=(40, 0.1), hindi=(40, 9), hinglish=(40, 0.1)))
    assert min(d["shares"].values()) >= 10 and sum(d["shares"].values()) == 100


def test_own_results_move_a_language_from_15_posts(cfg, prof):
    w = wins(english=5, hinglish=4, hindi=1)
    assert trends.update_titles(cfg, prof, w, own(hinglish=(14, 2.0)))["shares"] == {"english": 50, "hinglish": 40, "hindi": 10}
    d = trends.update_titles(cfg, prof, w, own(hinglish=(15, 2.0)))
    assert d["shares"]["hinglish"] > 50 > d["shares"]["english"] and "Hinglish" in d["note"] and "15 posts" in d["note"]
    assert trends.update_titles(cfg, prof, w, own(hinglish=(15, 2.0)))["shares"] == d["shares"]      # the same results do not count twice


def test_too_few_winners_keep_the_last_shares_and_styles(cfg, prof):
    first = trends.update_titles(cfg, prof, wins(english=5, hinglish=5), {})
    kept = trends.update_titles(cfg, prof, wins(hindi=7), {})
    assert kept["shares"] == first["shares"] and kept["styles"] == first["styles"]
    assert trends.update_titles(cfg, {**prof, "niche": "podcast"}, wins(hindi=9), {}) == {}         # a niche without a language list: nothing is stored


def test_before_the_first_run_and_for_other_audiences(cfg):
    assert shares(cfg)["english"] >= 50 and min(shares(cfg).values()) >= 10
    assert ai.title_mix(cfg, niches.get(cfg, "podcast"), False) is None
    (niches.playbooks_dir(cfg)).mkdir(parents=True, exist_ok=True)
    (niches.playbooks_dir(cfg) / "indian-gaming.titles.json").write_text("{broken", encoding="utf-8")
    assert shares(cfg)["english"] >= 50


def test_a_fixed_language_and_old_settings(cfg):
    C.update_settings({"ai": {"title_language": "hinglish"}}, cfg.path)
    new = C.load(cfg.path)
    assert shares(new) == shares(cfg) and "All titles are in Hinglish" not in ai._language_rule({"lang": "hi"}, new, niches.get(new, "indian-gaming")), \
        "Settings, Your viewers decides, not a second setting"
    with pytest.raises(ValueError):
        C.update_settings({"ai": {"title_language": "french"}}, cfg.path)
    C.write_json_atomic(C.settings_path(), {"ai": {"title_mix": {"hinglish": 100, "english": 0, "hindi": 0}, "min_score": 5}})
    old = C.load(cfg.path)
    assert old.ai.min_score == 5 and shares(old)["english"] >= 50 and "ai.title_mix" not in C.SETTINGS_SCHEMA
    C.update_settings({"ai": {"min_score": 6}}, cfg.path)       # and saving still works


def test_working_styles_reach_the_title_prompt_with_evidence(cfg, prof):
    w = ([{"title": f"URMILA ANGRY ON MYTHPAT {i}", "views": 3000000 - i} for i in range(4)] + [{"title": f"Techno Gamerz vs IShowSpeed {i}", "views": 900000} for i in range(3)]
         + [{"title": "did he really do that?", "views": 60000}] + [{"title": f"plain {i}", "views": 50000} for i in range(3)])
    d = trends.update_titles(cfg, prof, w, {})
    got = {s["style"]: s for s in d["styles"]}
    assert got["quarrel or name against name"]["n"] == 7 and got["two known names"]["n"] == 3 and "question" not in got
    assert got["quarrel or name against name"]["example"] == "URMILA ANGRY ON MYTHPAT 0"
    p = ai.build_prompt({"key": "k", "platform": "youtube", "display_name": "Carry", "handle": "c", "game": "", "stream_title": "", "url": "u", "niche": "indian-gaming",
                         "spike": {"source": "chat"}, "spike_rel": 20.0, "window_len": 60.0, "timeline": [], "lang": "hi", "words": []}, cfg)
    assert "two known names: 3 of 11 winners" in p and '"shocking" or "breaking"' in p


def test_a_run_updates_and_shows_them(cfg, prof, monkeypatch, api):
    items = [{"video_id": f"v{i}", "title": T["english"] + f" ishowspeed {i}" if i < 2 else f"bgmi clutch {i}", "is_short": True, "topic": True, "source": "search",
              "views": 90000, "outlier": 5.0, "score": 9, "channel_id": f"c{i}", "duration_s": 20, "age_hours": 30, "velocity": 1.0} for i in range(9)]
    bud = trends.Budget(cfg)
    monkeypatch.setattr(trends, "collect", lambda *a, **k: {"budget": bud, "profiles": [{**prof, "items": items, "queries": [], "found": {}, "plan_mode": ""}], "own": [], "own_ids": [],
                                                            "sources": {}, "instagram": []})
    monkeypatch.setattr(trends, "api_key", lambda c: "")
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: "no json")
    trends.run(cfg, None)
    assert trends.load_titles(cfg, "indian-gaming")["shares"]["english"] == 80
    assert "80% English" in json.loads(api.get("/api/playbook")[1])["titles"]


@pytest.mark.parametrize("mix", [{"english": 80, "hinglish": 10, "hindi": 10}, {"english": 60, "hinglish": 30, "hindi": 10}, {"hinglish": 80, "english": 10, "hindi": 10}])
def test_every_language_gets_its_share_over_200_posts(cfg, monkeypatch, mix):
    monkeypatch.setattr(ai, "title_mix", lambda *a: mix)
    posted = []
    for _ in range(200):
        rule = ai._language_rule({"lang": "hi", "recent_titles": posted[:ai.MIX_OVER]}, cfg, niches.get(cfg, "indian-gaming"))
        posted.insert(0, T[next(k for k, v in ai.LANG_NAMES.items() if f"next one due is {v}" in rule)])
    assert all(abs(posted.count(T[k]) / 2 - v) <= 1 for k, v in mix.items())
