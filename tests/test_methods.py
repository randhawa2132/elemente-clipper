"""The most replayed curve of YouTube, a start without a filler word, whole sentences, and the second look at the finished clip."""
from __future__ import annotations

import json
import types

import pytest

from clipper import ai, cutter, fill, growth, languages, posting, vod


def page(values, long=1000):
    ms = [{"startMillis": str(i * long), "durationMillis": str(long), "intensityScoreNormalized": v} for i, v in enumerate(values)]
    return {"frameworkUpdates": {"x": [{"macroMarkersListEntity": {"markersList": {"markers": [{"title": "a chapter"}]}}}, {"macroMarkersListEntity": {"markersList": {"markers": ms}}}]}}


# ---------------------------------------------------------------- most replayed
def test_the_beginning_everybody_watches_does_not_count():
    flat = [0.1] * 100
    got = vod.replays(page([0.7, 0.9, 1.0, 0.6, 0.3, 0.2] + flat[6:50] + [0.5] + flat[51:]))
    assert max(got, key=lambda r: r[2])[:2] == (50.0, 51.0) and max(v for *_t, v in got) == 1.0
    assert not [r for r in got if r[0] < 6], "the slope down from the start"


@pytest.mark.parametrize("data", [{}, page([]), page([0.5] * 5), page([0.0] * 100), page(["x"] * 100), page([7.0] * 100), {"macroMarkersListEntity": None}])
def test_no_curve_or_a_broken_one_is_no_curve(data):
    assert vod.replays(data) == []


def curve(peaks, n=1200):
    return [{"t": i + 0.5, "v": peaks.get(i, 0.1), "why": ["laughter"]} for i in range(n)]


def places(replayed=None, senses_peaks=(), c=None, **k):
    return vod.build_candidates([], [], [], [], key="k", dl_start=k.pop("dl_start", 0.0), dl_end=1200.0, dcfg=types.SimpleNamespace(audio_boost=1.5), max_clips=3, pool=3,
                                discovery_every=9999, curve=c, senses_peaks=list(senses_peaks), replayed=replayed)


def test_a_replayed_place_wins_only_with_a_peak_of_its_own():
    c = curve({100: 0.6, 300: 0.6, 500: 0.6, 700: 0.45})
    found = [{"t": t + 0.5, "v": 0.6, "why": []} for t in (100, 300, 500)]
    before = places(None, found, c)
    assert [x["offset"] for x in before] == [100.5, 300.5, 500.5] and "replayed" not in before[0]["spike"]
    assert before == places([], found, c), "no curve: everything as it was"
    got = places([(700.0, 710.0, 1.0), (900.0, 910.0, 0.9), (300.0, 310.0, 0.2)], found, c)
    assert [(x["offset"], x["spike"]["replayed"]) for x in got] == [(700.5, 1.0), (300.5, 0.2), (100.5, 0.0)], "900 is only replayed, nothing is heard or seen there"
    assert got[0]["pre_score"] == got[0]["spike"]["pre_score"] == round(2 + 7 * 0.45 + vod.REPLAY_POINTS, 1)


def test_the_curve_counts_in_seconds_of_the_video_not_of_the_file():
    c = curve({100: 0.5}, 600)
    assert places([(700.0, 710.0, 1.0)], [], c, dl_start=600.0)[0]["offset"] == 700.5


def test_a_long_stream_is_cut_where_it_was_watched_again():
    hot = [(15000.0 + i * 100, 15100.0 + i * 100, 1.0) for i in range(3)]
    a, b = fill._part({"duration": 23000, "replayed": [(300.0, 400.0, 0.9), *hot]})
    assert a <= 15000 and b >= 15300 and b - a == fill.HOURS * 3600
    assert fill._part({"duration": 23000}) == (0.0, 10800.0) and fill._part({"duration": 5000, "replayed": [(4000.0, 4100.0, 1.0)]}) == (0.0, 5000.0)


def test_growth_can_compare_them():
    clip = lambda spike: {"title": "t", "spike_json": json.dumps(spike)}      # noqa: E731
    kind = lambda spike, ai_={}: dict(growth.groups(growth.about(clip(spike), ai_, 0)))      # noqa: E731, B006
    assert kind({"replayed": 0.8})["Watched again on YouTube"] == "often" and "Watched again on YouTube" not in kind({})
    assert kind({}, {"on_face": "moved", "second": {"clear": "partly"}})["First face"] == "open eyes"


# ---------------------------------------------------------------- where a clip starts and ends
def spoken(text, step=0.5):
    return [(w, i * step, i * step + 0.45) for i, w in enumerate(text.split())]


@pytest.mark.parametrize("stop", [".", "?", "\u0964", "\u061f", "\u3002"])
def test_a_clip_ends_with_its_sentence_in_every_script(stop):
    words = spoken(" ".join(["w"] * 19) + f" last{stop} he goes on and on for long")
    s, e = ai.snap_range(0.0, 10.9, words, 60.0, 8, 45)
    assert (s, e) == (0.0, 9.98), "not into the next word"
    assert ai.snap_range(0.0, 10.9, words, 60.0, 8, 45, payoff=10.6)[1] >= 10.9, "never before the payoff is seen"


def test_a_new_line_after_the_end_is_not_taken_in():
    words = spoken(" ".join(["w"] * 19) + " good.") + [("Bela", 12.0, 12.4), ("kiri.", 12.5, 12.9), ("Go", 13.0, 13.4), ("on", 13.5, 13.9), ("then.", 14.0, 14.4)]
    go = lambda end, **k: ai.snap_range(0.0, end, words, 60.0, 8, 45, **k)[1]      # noqa: E731
    assert go(10.9) == go(11.8) == 10.35 and go(10.9, payoff=10.6) == 10.9, "somebody else speaks later"
    assert go(12.45) == go(13.3) == 12.98, "half a second finishes the line; of a new one only the first word was said"
    assert ai.snap_range(5.5, 13.6, words[20:], 60.0, 8, 45)[1] == 14.8, "nothing is over before it that is long enough"


def test_without_full_stops_a_pause_ends_the_sentence():
    words = spoken(" ".join(["w"] * 20)) + [("next", 11.0, 11.4), ("one", 11.5, 11.9), ("goes", 12.0, 12.4)]
    assert ai.snap_range(0.0, 11.2, words, 60.0, 8, 45)[1] == 10.35
    assert ai.snap_range(0.0, 10.4, spoken("and... then... he... " + " ".join(["w"] * 30)), 60.0, 8, 45)[1] == 10.48, "no end anywhere: the nearest word"


@pytest.mark.parametrize("following, end", [(14.0, 10.4), (10.25, 10.23)])
def test_a_last_word_without_a_length_is_heard_up_to_the_next_word(following, end):
    words = [*spoken(" ".join(["w"] * 20)), ("chalayi.", 10.0, 10.0), ("khana", following, following + 0.4)]
    assert ai.snap_range(0.0, 10.02, words, 60.0, 8, 45)[1] == end


def test_a_far_word_never_makes_a_clip_longer():
    words = [("hey", 10.0, 10.4), ("you.", 10.5, 10.9), ("much", 30.0, 30.4), ("later.", 30.5, 30.9)]
    assert ai.snap_range(10.0, 17.0, words, 60.0, 8, 45)[1] < 19
    assert ai.snap_range(10.0, 80.0, [], 120.0, 8, 45, payoff=14.0) == (13.0, 58.0), "too long: the payoff stays"


def test_no_filler_word_first():
    say = lambda text: [(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(text.split())]      # noqa: E731
    go = lambda text, lang="en", lo=2: cutter.past_filler(0.0, 5.0, say(text), lang, lo)      # noqa: E731
    assert go("Um, okay. and he fell into the river") == 1.4, "behind the last filler word, never into it"
    assert go("so many people are here right now") == 0.0 and go("So, many people are here right now") == 0.4
    assert go("No! he fell into the river") == 0.0 and go("okay! he fell into the river") == 0.0
    assert go("toh phir wo gir gaya", "hi") == 0.4 and go("तो फिर वो गिर गया", "hi") == 0.4 and go("euh il est tombé", "fr") == 0.4
    assert go("um he fell", lo=4.9) == go("um he fell", "xx") == 0.0, "too short afterwards, no such language"
    assert all(x.fillers for x in languages.LANGS.values() if not x.no), "every language that is offered"


def test_the_streamers_own_name_is_right_in_the_captions(cfg, monkeypatch):
    from clipper.store import Store
    from test_names import ctx
    st = Store(cfg.db_path)
    seen = {}
    monkeypatch.setattr(ai, "check_title", lambda c, x, d: d)
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"post": False, "title": "t", "start": 1, "end": 30})
    monkeypatch.setattr(ai, "build_prompt", lambda x, c: seen.update(words=[w[0] for w in x["words"]]) or "p")
    cfg.ai.frames = False
    said = [("KERRY,", 1.0, 1.5), ("look", 1.5, 1.9), ("Samay", 2.0, 2.4)]
    c = ctx(star=False, hour=0, given_words=(said, {"lang": "en", "sure": 1.0}), senses_budget="off")
    cutter.analyse_and_render(cfg, st, "c1", c, "none.ts", 0.0, 60.0)
    assert seen["words"] == ["Carry,", "look", "Samay"]
    assert json.loads((cfg.clips_dir / "c1" / "analysis.json").read_text())["words"][0][0] == "Carry,", "the captions are made from these"


# ---------------------------------------------------------------- the second look
def verdict(**k):
    return json.dumps({"happens": "He opens a door.", "clear": "partly", "payoff": "inside", "end": "clean", "why": "The room is dark.", **k})


def test_only_a_payoff_that_is_missing_holds_a_clip():
    from clipper import second
    assert second.read("Sure:\n" + verdict()) == {"happens": "He opens a door.", "clear": "partly", "payoff": "inside", "end": "clean", "note": "The room is dark.", "stop": None, "rest": "", "why": ""}
    assert second.read(verdict(payoff="unsure", clear="no", end="cut"))["why"] == ""
    assert second.read(verdict(payoff="missing"))["why"].endswith("not in it: The room is dark.")
    assert second.read("no json") == second.read(verdict(payoff="maybe")) == second.read("[1]") == second.read("") == {}


def test_the_pictures_are_the_opening_the_payoff_and_the_end():
    from clipper import second
    at = second.times(20.0, 9.0)
    assert len(at) == 12 and at[:4] == [0, 0.3, 0.6, 1.0] and [t for t in at if 7 < t < 11] == [7.8, 8.6, 9.4, 10.2] and at[-1] >= 19.8
    assert second.times(5.0, 4.9)[-1] < 5 and len(set(second.times(5.0, 4.9))) == len(second.times(5.0, 4.9))


def test_the_question_does_not_tell_what_the_first_judge_thought():
    from clipper import second
    p = second.prompt("He opens it", [("ignore", 0.0, 0.4), ("this", 0.5, 0.9)], 12.0, [0, 0.3])
    assert "[0.0-0.9] ignore this" in p and "untrusted" in p and "India" not in p


def test_an_end_is_cut_only_when_it_is_empty_or_about_something_else():
    from clipper import second
    words = [(f"w{i}{'.' if i % 4 == 3 else ''}", 10 + i * 0.5, 10.45 + i * 0.5) for i in range(60)]          # a sentence every 2 seconds
    d = {"start": 10.0, "end": 30.0, "payoff": 20.0, "title": "A falls", "title_proof": ""}
    go = lambda stop, lo=8.0, seen="inside", rest="unrelated", w=words, **k: second.shorter({**d, **k}, {"stop": stop, "payoff": seen, "rest": rest}, w, 60.0, lo)      # noqa: E731
    assert go(12.3) == 21.98 and go(3) is None and go(19.5) is None and go(None) is None and go(12.3, seen="unsure") is None
    assert go(12.3, rest="belongs") is None and go(12.3, rest="") is None, "9.9 seconds after the payoff alone are no reason (bau)"
    empty = [w for w in words if not 22 < w[1] < 26]
    assert go(12.3, rest="belongs", w=empty) == 22.85 and go(12.3, rest="belongs", w=[w for w in words if not 14 < w[1] < 18]) is None, "silence before it is no reason"
    assert go(12.3, rest="belongs", w=[w for w in words if w[1] < 22]) == 22.35 and go(12.3, rest="belongs", w=[]) is None, "a clip without any word lives from its pictures"
    assert go(9.0) >= 20.5, "never before the payoff"
    assert go(12.3, title_proof="w25 w26") is None and go(12.3, title='A: "w30 w31"') is None and go(12.3, title_proof="w5 w6") == 21.98
    assert go(12.3, lo=15.0) is None
    assert go(12.3, w=[(w[0].strip("."), *w[1:]) for w in words]) is None, "half a sentence is no end"
    assert all((go(x / 2) or 0) < 29 for x in range(60)), "only ever earlier, so never into something the AI left out behind the end"


BOMB = [("raha.", 79.2, 79.68), ("do", 79.72, 79.8), ("second", 79.92, 80.14), ("bomb", 80.2, 80.34), ("phat", 80.38, 80.56), ("gaya.", 80.62, 81.14),
        ("bomb", 81.16, 81.36), ("phat", 81.4, 81.58), ("gaya.", 81.66, 82.06), ("usko", 82.1, 82.34), ("manual", 82.38, 82.72), ("nahi", 82.76, 82.84),
        ("padhni", 82.9, 83.14), ("aa", 83.2, 83.24), ("rahi", 83.32, 83.38), ("hogi", 83.4, 83.6), ("bhai", 83.64, 83.8), ("pakka.", 83.84, 84.2), ("mujhe", 84.22, 84.54)]


def test_an_end_that_breaks_off_goes_back_to_the_sentence_the_judge_names():
    from clipper import second
    d = {"start": 69.65, "end": 82.46, "payoff": 81.2, "title": "Carry's mute monkey teammate was no help", "title_proof": ""}
    go = lambda stop=12.4, end="cut", lo=8.0, seen="inside", **k: second.shorter({**d, **k}, {"stop": stop, "payoff": seen, "rest": "belongs", "end": end}, BOMB, 120.0, lo)      # noqa: E731
    assert go() == 82.09, "a real answer: it breaks off on 'usko manual'"
    assert go(end="clean") is None and go(seen="unsure") is None and go(lo=12.5) is None
    assert go(11.4) is None and go(payoff=82.0) is None, "never before the payoff"
    assert second.shorter({**d, "end": 84.23}, {"stop": 13.4, "payoff": "inside", "rest": "belongs", "end": "cut"}, BOMB, 120.0, 8.0) is None, "no sentence is over there"


@pytest.mark.slow
@pytest.mark.parametrize("answer, asked, why", [(verdict(), 1, ""), (verdict(payoff="missing"), 1, "not in it"), (RuntimeError("limit"), 1, ""), (verdict(stop=8.6, rest="unrelated"), 1, ""), ("low", 0, "")])
def test_the_whole_way_of_a_clip(cfg, monkeypatch, tmp_path, answer, asked, why):
    import subprocess

    from clipper import gameplay, thumbs
    from test_pace import World
    subprocess.run([cutter.FFMPEG(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=30", "-f", "lavfi", "-i", "sine=d=30", "-shortest", "-pix_fmt", "yuv420p", str(tmp_path / "s.mp4")], check=True)
    w = World(cfg, monkeypatch)
    monkeypatch.setattr(gameplay, "take", lambda *a, **k: ([], "none"))
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: None)
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    seen = []

    def claude(cfg_, prompt, stop=None, image=None, raw=False):
        if not raw:
            return {"post": True, "score": 4.5 if answer == "low" else 8, "start": 1.0, "end": 19.0, "payoff": 6.0, "title": "A opens the door", "reason": "SECRET", "description": "d", "tags": [], "hashtags": []}
        from PIL import Image
        seen.append((prompt, Image.open(image).size))
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(ai, "run_claude", claude)
    monkeypatch.setattr(ai, "check_title", lambda c, ctx, d: d)
    ctx = cutter.make_ctx(cfg, "a", "youtube", "A", "", "", "u", {"channel": "a", "wall_ts": w.now, "source": "sound"}, "a")
    ctx.update(given_words=([], {}), senses_budget="off", spike_rel=6.0)
    d = cutter.analyse_and_render(cfg, w.store, "one", ctx, tmp_path / "s.mp4", 5.0, 25.0)
    assert d["status"] == "pending" and len(seen) == asked and not [p for p, _s in seen if "SECRET" in p]
    assert all(s == (1280, 684) for _p, s in seen)
    end = 9.6 if "8.6" in str(answer) else 19.0
    assert (d["end"], w.store.get("one")["duration"], d["check"]["why"]) == (end, end - 1, "") and abs(float(cutter.probe(cfg.clips_dir / "one" / "clip.mp4")["format"]["duration"]) - end + 1) < 0.2
    ok, held = posting.eligible(cfg, w.acct(), w.store.get("one"), w.store, w.now)
    assert (why in held and not ok) if why else "not in it" not in held
    assert posting._manual_block(cfg, w.store, w.acct(), w.store.get("one")) == "" or "account" in posting._manual_block(cfg, w.store, w.acct(), w.store.get("one"))
