"""What goes wrong while a clip is cut: one moment that Claude never answers, a stop in the middle, memory that runs out, a gap in the recording."""
from __future__ import annotations

import json
import os
import random
import re
import signal
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from clipper import ai, brain, check, cutter, finder, gameplay, imports, notify, platform_utils as pu, review, scout, second, stock, story, thumbs, vod
from clipper.store import Store
from test_transcripts import ctx, eleven, reply      # noqa: F401  (eleven is a fixture)

WORDS = [(f"w{i}", i * .5, i * .5 + .4) for i in range(100)] + [("done.", 50.2, 50.6)]
REFUSED = "claude error: API Error: Claude Code is unable to respond to this request, which appears to violate our Usage Policy"
TIMEOUT = TimeoutError("claude timed out after 120s")


@pytest.fixture
def rig(cfg, monkeypatch, eleven):      # noqa: F811
    """The real cutter with stand-ins for the pictures and the render. box.rendered = (start, length) of each."""
    box = SimpleNamespace(rendered=[], store=Store(cfg.db_path))
    cfg.senses.enabled = False
    monkeypatch.setattr(brain, "make_judge_sheet", lambda *a: 1 / 0)
    monkeypatch.setattr(cutter, "extract_wav", lambda *a: False)
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: None)
    monkeypatch.setattr(gameplay, "take", lambda *a, **k: ([], "none"))
    monkeypatch.setattr(second, "sheet", lambda *a: True)
    monkeypatch.setattr(check, "strip", lambda *a: None)
    monkeypatch.setattr(check, "clip", lambda *a, **k: {"why": "", "frozen": 0, "moves": 1, "loud": []})
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    monkeypatch.setattr(story, "keep", lambda *a: None)

    def render(src, ss, dur, mp4, th, work, cfg, words, **k):
        box.rendered.append((round(ss, 2), round(dur, 2)))
        mp4.write_bytes(b"x")
        return {"layout": "crop", "top": 1.0, "cap_y": 1344, "captions": 1, "note": "", "card": None}
    monkeypatch.setattr(cutter, "render", render)

    def go(words=WORDS, cid="c1", **k):
        c = ctx(given_words=(words, {"lang": "en", "sure": .99, "raw": words}), lang="en", **k)
        return cutter.analyse_and_render(cfg, box.store, cid, c, "x.mp4", 0.0, 60.0)
    box.go = go
    return box


def claude(monkeypatch, answer):
    """answer(prompt) for the big question; the small one is always answered unless it raises for everything. Returns the big ones."""
    asked = []

    def run(cfg, p, image=None, raw=False, **k):
        if p.startswith("Answer with this JSON only"):
            return {"ok": True}
        if raw:
            return ""
        asked.append(p)
        return answer(p)
    monkeypatch.setattr(ai, "run_claude", run)
    return asked


def fails(e):
    def f(_p):
        raise e
    return f


# ---------------------------------------------------------------- 1: one moment that always fails
@pytest.mark.parametrize("answer", [fails(TIMEOUT), fails(RuntimeError(REFUSED)), lambda p: reply(tags=5), fails(ValueError("no JSON"))], ids=["timeout", "refused", "tags", "no json"])
def test_a_moment_that_is_never_answered_ends_and_is_no_outage(cfg, rig, monkeypatch, answer):
    asked, down = claude(monkeypatch, answer), []
    monkeypatch.setattr(notify, "ai_failed", lambda *a: down.append(a))
    c = cutter.Cutter(cfg, rig.store, {}, threading.Event(), {})
    v = cfg.clips_dir / "v.ts"
    v.write_bytes(b"v")
    x = {**ctx(ai_wait=True), "spike": {"channel": "youtube-carry", "wall_ts": 5, "source": "chat"}}
    x.pop("given_words", None)
    c._park("a-20261231-000001", json.dumps({"ctx": x, "a_off": 0.0, "wlen": 60.0, "wall": time.time(), "key": "youtube-carry", "session": "s", "tries": 0}), v)
    for i in range(6):
        c.again(time.time() + i * 600)
    assert len(asked) <= 6 and not down and not list((cfg.data_dir / "waiting").iterdir())
    assert rig.store.get("a-20261231-000001")["status"] == "failed"


@pytest.mark.parametrize("err", [TIMEOUT, RuntimeError("usage limit reached")])
def test_when_claude_is_really_down_nothing_is_given_up(cfg, rig, monkeypatch, err):
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: fails(err)(0))
    with pytest.raises(cutter.NoAnswer) as e:
        rig.go(ai_wait=True)
    assert not e.value.this_clip


@pytest.fixture
def past(cfg, monkeypatch, tmp_path):
    """past(offsets) = (a claimed-able job of the real past-stream way, the clip ids). Stand-ins for the download and the search."""
    vid, at = "aaaaaaaaaaa", []
    monkeypatch.setattr(vod, "resolve_meta", lambda info: {"platform": "youtube", "vid": vid, "url": f"https://www.youtube.com/watch?v={vid}", "title": "T", "duration": 1300.0, "streamer": "A", "handle": "a", "air_start": 1.7e9})
    monkeypatch.setattr(vod.vodchat, "fetch", lambda *a: (_ for _ in ()).throw(vod.vodchat.ChatUnavailable("no chat")))
    monkeypatch.setattr(vod, "download", lambda *a: {"file": tmp_path / "v.mp4", "dl_start": 0.0, "dl_dur": 1300.0, "how": "test"})
    monkeypatch.setattr(vod, "loudness", lambda *a: [(float(i), -20.0) for i in range(1300)])
    monkeypatch.setattr(vod, "_brain_scan", lambda *a: {"kw": {}, "info": {}, "words": [], "heard": {}})
    monkeypatch.setattr(vod, "build_candidates", lambda *a, **k: [{"offset": o, "source": "senses", "pre_score": 5, "spike": {"source": "senses", "channel": "a"}} for o in at])
    monkeypatch.setattr(story, "per_day", lambda c: 0)
    monkeypatch.setattr(story, "from_vod", lambda *a: None)

    def go(offsets):
        at.extend(offsets)
        with vod._txn(cfg) as jobs:
            j = vod.add_job(jobs, url=f"https://www.youtube.com/watch?v={vid}", input_url="u", platform="youtube", vid=vid, max_clips=20)
        return j, [vod._clip_id("vod-youtube-a", 1.7e9 + o, o) for o in offsets]
    return go


def test_a_stream_that_has_just_ended_is_tried_again_until_youtube_has_it(cfg, past, monkeypatch):
    """For an hour or more YouTube gives only small pieces: a link pasted in that time said "Failed" with the words of ffmpeg."""
    store, ended = Store(cfg.db_path), [600.0]
    j, _ids = past([])
    meta = vod.resolve_meta({})
    monkeypatch.setattr(vod, "resolve_meta", lambda info: {**meta, "air_end": time.time() - ended[0]})
    monkeypatch.setattr(vod, "download", lambda *a: (_ for _ in ()).throw(RuntimeError("YouTube download (yt-dlp) failed: 110.70KiB")))
    for _ in range(5):                      # more tries than a video that does not come at all
        assert vod._claim_next(cfg) == j and vod.run_job(cfg, store, j)["status"] == "queued"
        with vod._txn(cfg) as jobs:
            assert "still preparing" in jobs[j]["stage"] and 1700 < jobs[j]["not_before"] - time.time() < 1900 and not jobs[j].get("misses")
            jobs[j]["not_before"] = 0
    ended[0] = 2 * 86400.0
    assert vod._claim_next(cfg) == j and vod.run_job(cfg, store, j)["status"] == "failed"
    ended[0], (j, _ids) = 600.0, past([])
    monkeypatch.setattr(vod, "find_bin", lambda name: None)
    monkeypatch.setattr(vod, "download", lambda *a: vod._streamlink_bin())
    assert vod._claim_next(cfg) == j and "streamlink not found" in vod.run_job(cfg, store, j)["error"], "a program that is missing does not come by waiting"


def test_a_cut_that_fails_on_this_computer_does_not_wait_for_youtube(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(vod, "_streamlink_bin", lambda: "streamlink")
    monkeypatch.setattr(vod, "_run", lambda cmd, ctl, logf, out, *a, **k: out.write_bytes(b"not a video") and 0)
    with pytest.raises(OSError, match="trim failed"):          # a RuntimeError would be tried again for a day, and the page would name YouTube
        vod.download(cfg, None, {"platform": "twitch", "url": "u"}, 60.0, 120.0, tmp_path, lambda *a: None)


@pytest.mark.parametrize("opts, names", [({}, {}), ({"lang": "hi"}, {}), ({}, {"@a": "Also has a name"})])
def test_a_channel_added_by_its_number_is_one_streamer_live_and_in_past_streams(cfg, past, monkeypatch, opts, names):
    """Its live clips had another key than its past streams: the same moment could come twice, and the limits for one streamer counted apart."""
    number, store, made = "UC" + "x" * 22, Store(cfg.db_path), []
    url = f"https://www.youtube.com/channel/{number}"
    j, _ids = past([300.0])
    meta = vod.resolve_meta({})
    monkeypatch.setattr(vod, "resolve_meta", lambda info: {**meta, "channel_id": number})
    monkeypatch.setattr(cutter, "analyse_and_render", lambda cfg, store, cid, c, *a: made.append((c["key"], c["lang"])) or {"status": "rejected", "score": 1, "title": "t"})
    cfg.streams, cfg.stream_opts, cfg.names = [url], {url: opts}, names
    assert vod._claim_next(cfg) == j and vod.run_job(cfg, store, j)["status"] == "done"
    assert made == [(f"vod-{vod.srcmod.parse_all(cfg)[0].key}", opts.get("lang", "en"))]


def test_the_page_counts_the_clips_of_a_past_stream(cfg, past, monkeypatch):
    """31 December: it said "0/8 clips" for a quarter of an hour, while six were made."""
    store, seen = Store(cfg.db_path), []
    j, _ids = past([120.0, 300.0, 600.0])

    def make(cfg, store, cid, c, *a):
        seen.append(vod.get_job(cfg, j)["stage"])
        store.add_clip(cid, c["key"], "x", "", "t", "", {}, stream_key=c["key"])
        return {"status": "pending", "score": 7, "title": "t"}
    monkeypatch.setattr(cutter, "analyse_and_render", make)
    assert vod._claim_next(cfg) == j and vod.run_job(cfg, store, j)["status"] == "done"
    assert [s.split()[1] + " " + s.split()[-2] for s in seen] == ["1/3 0/20", "2/3 1/20", "3/3 2/20"]


def test_the_other_moments_of_a_past_stream_are_made(cfg, past, monkeypatch):
    store, tried, fail = Store(cfg.db_path), [], {120.0: 9, 300.0: 1}
    j, _ids = past([120.0, 300.0, 600.0, 900.0])

    def make(cfg, store, cid, c, *a):
        off = c["vod"]["offset"]
        tried.append(off)
        if fail.get(off, 0) > 0:
            fail[off] -= 1
            e = cutter.NoAnswer("TimeoutError", True)
            e.once_more = True
            raise e
        store.add_clip(cid, c["key"], "x", "", "t", "", {}, stream_key=c["key"])
        return {"status": "pending", "score": 7, "title": "t"}
    monkeypatch.setattr(cutter, "analyse_and_render", make)
    assert vod._claim_next(cfg) == j
    r = vod.run_job(cfg, store, j)
    assert r["status"] == "done" and r["clips_made"] == 3 and tried == [120.0, 300.0, 600.0, 900.0, 120.0, 300.0]
    tried.clear()
    with vod._txn(cfg) as jobs:
        jobs[j].update(status="queued", owner_pid=None)
    vod.run_job(cfg, store, j)
    assert 120.0 not in tried, "the next try of the job does not ask for it again"


@pytest.fixture
def slow(cfg, rig, monkeypatch):
    """Claude answers the tiny question always, the big one only when box.slow is off and the moment is not box.broken."""
    box, real = SimpleNamespace(slow=False, broken=None, asked=[], told=[]), cutter.analyse_and_render
    notify.AI.update(ok=True, consecutive_fail=0)

    def make(cfg, store, cid, *a, **k):
        box.asked.append(cid)
        return real(cfg, store, cid, *a, **k)

    def answer(p):
        if box.slow or box.asked[-1] == box.broken:
            raise TIMEOUT
        return reply(start=5, end=30, payoff=10, score=8)
    claude(monkeypatch, answer)
    monkeypatch.setattr(cutter, "analyse_and_render", make)
    monkeypatch.setattr(notify, "send", lambda cfg, event, title, *a, **k: box.told.append(title) if "unavailable" in title else None)
    return box


@pytest.mark.parametrize("broken", [None, 0, 5])
def test_a_past_stream_waits_while_claude_is_slow(cfg, rig, slow, past, monkeypatch, broken):
    j, ids = past([100.0 * i for i in range(1, 13)])
    slow.broken = None if broken is None else ids[broken]
    real, off = time.time, [0.0]
    monkeypatch.setattr(vod.time, "time", lambda: real() + off[0])
    make = cutter.analyse_and_render

    def later_slow(*a, **k):                    # from the fourth moment on, for the first three hours
        slow.slow = len(slow.asked) >= 3 and off[0] < 3 * 3600
        return make(*a, **k)
    monkeypatch.setattr(cutter, "analyse_and_render", later_slow)
    for _ in range(60):
        if vod._claim_next(cfg) == j and vod.run_job(cfg, rig.store, j)["status"] != "queued":
            break
        off[0] += 1200
    done = {c["id"] for c in rig.store.list() if c["status"] == "pending"}
    assert vod.get_job(cfg, j)["status"] == "done" and done == set(ids) - {slow.broken} and len(slow.told) == 1
    assert slow.asked.count(slow.broken) < 9


@pytest.mark.parametrize("broken", [None, 0])
def test_live_moments_wait_while_claude_is_slow(cfg, rig, slow, broken):
    c, ids = cutter.Cutter(cfg, rig.store, {}, threading.Event(), {}), [f"a-20261231-00000{i}" for i in range(6)]
    slow.broken, slow.slow = None if broken is None else ids[broken], True
    for i, cid in enumerate(ids):
        v = cfg.clips_dir / "v.ts"
        v.write_bytes(b"v")
        x = {**ctx(ai_wait=True), "spike": {"channel": "youtube-carry", "wall_ts": 1000.0 * i, "source": "chat"}}
        x.pop("given_words", None)
        c._park(cid, json.dumps({"ctx": x, "a_off": 0.0, "wlen": 60.0, "wall": time.time(), "key": "youtube-carry", "session": "s", "tries": 0}), v)
    for i in range(24):
        slow.slow = i < 12                      # two hours
        c.again(time.time() + i * 600)
    rows = {r["id"]: r["status"] for r in rig.store.list()}
    assert rows == {i: "failed" if i == slow.broken else "pending" for i in ids} and len(slow.told) == 1 and not list((cfg.data_dir / "waiting").iterdir())


# ---------------------------------------------------------------- 2: an import that Claude refuses
@pytest.mark.parametrize("err,clip", [(RuntimeError("Claude declined this request"), True), (RuntimeError("usage limit reached"), False)])
def test_an_import_without_an_answer_still_becomes_a_clip(cfg, rig, monkeypatch, tmp_path, err, clip):
    down = []
    monkeypatch.setattr(notify, "ai_failed", lambda *a: down.append(a))
    asked = claude(monkeypatch, fails(err)) if clip else monkeypatch.setattr(ai, "run_claude", lambda *a, **k: fails(err)(0))
    monkeypatch.setattr(imports, "_check_new", lambda *a: None)
    monkeypatch.setattr(imports, "look_up", lambda *a: {"handle": "someone", "caption": "A cat jumps"})
    monkeypatch.setattr(imports, "_download", lambda *a: (tmp_path / "src.mp4", 30.0))
    monkeypatch.setattr(imports, "shown", lambda cfg, src, *a: (src, [.5, .4, 0., 0.], False, 1.0))
    monkeypatch.setattr(imports, "_silent", lambda *a: False)
    with vod._txn(cfg) as jobs:
        j = vod.add_job(jobs, kind="tiktok", url="u", input_url="u", platform="tiktok", vid="7300000000000000001", permission_wall=1)
    assert vod._claim_next(cfg) == j
    r = vod.run_job(cfg, rig.store, j)
    row = rig.store.get(imports.clip_id("7300000000000000001"))
    if clip:
        assert r["status"] == "done" and row["status"] == "pending" and len(asked) == 1 and not down and "declined" in json.loads(row["ai_json"])["reason"]
    else:
        assert r["status"] == "queued" and not row


# ---------------------------------------------------------------- 3: filler words at the start
@pytest.mark.parametrize("words,payoff,at", [
    ([("So,", 10.0, 10.3), ("look", 20.0, 20.4)], 14.0, 10.0),              # something may be seen in the pause
    ([("So,", 10.0, 10.3), ("look", 20.0, 20.4)], None, 10.0),
    ([("So,", 10.0, 10.3), ("um,", 11.5, 11.8), ("look", 12.0, 12.4)], 20.0, 10.0),
    ([("So,", 10.0, 10.3), ("look", 10.8, 11.2)], 11.2, 10.0),              # the payoff comes at once
    ([("So,", 10.0, 10.3), ("look", 10.8, 11.2)], 20.0, 10.65)])
def test_the_start_never_jumps_over_something(words, payoff, at):
    assert cutter.past_filler(10.0, 40.0, words, "en", 8, payoff) == at


def test_the_cutter_gives_the_payoff_on(rig, monkeypatch):
    claude(monkeypatch, lambda p: reply(start=10, end=40, payoff=11.2, score=8))
    words = [("So,", 10.0, 10.3), *((f"w{i}", 10.8 + i * .5, 11.2 + i * .5) for i in range(80))]
    rig.go(words)
    assert rig.rendered[0][0] <= 10.0


# ---------------------------------------------------------------- 4: a gap in the recording
@pytest.mark.slow
def test_the_second_judge_sees_the_seconds_of_the_clip(tmp_path):
    """The time stamps jump from 20 to 37 s. A white picture comes 3 s after the jump."""
    from PIL import Image
    ff, parts = cutter.FFMPEG(), []
    for i, (n, white) in enumerate(((20, 99), (20, 3))):
        p = tmp_path / f"{i}.ts"
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s=320x240:r=30:d={n}", "-f", "lavfi", "-i", f"sine=d={n}", "-vf", f"drawbox=c=white:t=fill:enable='between(t,{white},{white + 1})'",
                        "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac", "-output_ts_offset", str(37 * i), str(p)], check=True)
        parts.append(p.read_bytes())
    src = tmp_path / "gap.ts"
    src.write_bytes(b"".join(parts))
    out = tmp_path / "s.jpg"
    assert second.sheet(src, 10.0, 40.0, out, [1.0, 13.5, 30.5, 35.0], "crop=240:240")
    im = Image.open(out).convert("L")
    w, h = im.width // second.COLS, im.height // second.ROWS
    assert [im.getpixel((w * i + w // 2, h // 2)) > 128 for i in range(4)] == [False, False, True, False]


# ---------------------------------------------------------------- 9, 10: what is written down, and the limit
def test_the_analysis_has_the_start_and_end_of_the_video(cfg, rig, monkeypatch):
    claude(monkeypatch, lambda p: reply(start=10, end=36, payoff=20, score=8))
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: [.4, .1, .2, .3])
    monkeypatch.setattr(cutter, "on_a_face", lambda cfg, src, off, start, *a: (start - .5, "moved"))
    monkeypatch.setattr(second, "wanted", lambda *a: True)
    monkeypatch.setattr(second, "look", lambda *a: {"stop": 20})
    monkeypatch.setattr(second, "shorter", lambda *a: 30.0)
    rig.go()
    d = json.loads((cfg.clips_dir / "c1" / "analysis.json").read_text())["decision"]
    assert (d["start"], round(d["end"] - d["start"], 2)) == rig.rendered[0] and d["end"] == 30.0


def test_a_payoff_in_the_last_second_does_not_break_the_limit():
    said = [("before.", 8.0, 8.3), *((f"w{i}", 8.8 + i * .5, 9.1 + i * .5) for i in range(150))]
    start, end = ai.snap_range(10.0, 70.0, said, 120.0, 8, 60, payoff=69.5)
    assert end - start <= 60.01 and end >= 69.7 and start == 10.15, "it begins on the next word"
    rnd = random.Random(5)
    for _ in range(3000):
        words, t = [], 0.0
        while t < 110:
            t += rnd.choice([.05, .2, .2, 1.5])
            words.append((rnd.choice(["yes.", "so", "bro", "no!"]), t, t := t + rnd.uniform(.1, .6)))
        a = rnd.uniform(0, 45)
        b = a + rnd.uniform(5, 70)
        pay = rnd.uniform(max(a, b - 2), b)
        start, end = ai.snap_range(a, b, words, 120.0, 8, 60, payoff=pay)
        assert 7.99 <= end - start <= 60.01 and start < pay <= end + .01


# ---------------------------------------------------------------- 5, 6, 11: a stop or a kill in the middle
def test_a_stop_during_the_second_look_parks_the_moment(cfg, rig, monkeypatch):
    def run(cfg, p, image=None, raw=False, **k):
        if raw:
            raise RuntimeError("claude exited 143: ")
        return reply(start=10, end=36, payoff=20, score=8)
    monkeypatch.setattr(ai, "run_claude", run)
    with pytest.raises(cutter.ShutdownInterrupt):
        rig.go(ai_wait=True)
    assert not rig.rendered


def test_a_moment_is_never_seen_half_parked(cfg, monkeypatch):
    c = cutter.Cutter(cfg, Store(cfg.db_path), {}, threading.Event(), {})
    real, seen = Path.replace, []

    def slow(self, to):
        if str(to).endswith(".ts"):
            c.again()
        return real(self, to)
    monkeypatch.setattr(Path, "replace", slow)
    monkeypatch.setattr(cutter, "analyse_and_render", lambda cfg, store, cid, x, video, *a, **k: seen.append(video.read_bytes()))
    monkeypatch.setattr(story, "keep", lambda *a: None)
    v = cfg.clips_dir / "v.ts"
    v.write_bytes(b"v")
    c._park("a-20261231-000001", json.dumps({"ctx": {"spike": {"channel": "a"}}, "a_off": 0, "wlen": 30, "wall": time.time(), "key": "a", "session": "s", "tries": 0}), v)
    assert not c.store.list()
    c.again()
    assert seen == [b"v"]


@pytest.fixture
def live(cfg, monkeypatch, tmp_path):
    """The real Cutter.process on a recording of one file."""
    monkeypatch.setattr(story, "keep", lambda *a: None)
    seg = tmp_path / "seg.ts"
    subprocess.run([cutter.FFMPEG(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:d=12", "-c:v", "libx264", "-preset", "ultrafast", str(seg)], check=True)
    cfg.clip.context_before, cfg.clip.context_after, cfg.clip.min_seconds = 5, 5, 2
    key, wall = "youtube-a", time.time()
    sess = SimpleNamespace(has_anchor_after=lambda t: True, rec_pos=lambda t: 6.0, start_wall=wall - 6, segments=lambda: [(seg, 0.0, 12.0)], ended=threading.Event(), meta={}, audio=None, dir=tmp_path)
    rec = SimpleNamespace(info=None, src=SimpleNamespace(platform="youtube", handle="a", url="https://www.youtube.com/@a"))
    monkeypatch.setattr(cutter, "build_timeline", lambda *a: [])
    monkeypatch.setattr(cutter.message, "live", lambda *a: [])
    c = cutter.Cutter(cfg, Store(cfg.db_path), {key: rec}, threading.Event(), {})
    spike = {"channel": key, "wall_ts": wall, "source": "chat"}
    process = c.process
    return SimpleNamespace(c=c, run=lambda: process(dict(spike), sess, rec, SimpleNamespace()), cid=c.clip_id(spike), wall=wall, wait=cfg.data_dir / "waiting")


def test_a_stop_in_the_middle_of_a_live_cut_is_no_failure(cfg, live, monkeypatch):
    def cut_off(*a, **k):
        live.c.stop_evt.set()
        raise RuntimeError("ffmpeg render failed: Exiting normally, received signal 15.")
    monkeypatch.setattr(cutter, "analyse_and_render", cut_off)
    live.run()
    assert sorted(f.name for f in live.wait.iterdir()) == [f"{live.cid}.json", f"{live.cid}.ts"] and not live.c.store.list()
    made = []
    monkeypatch.setattr(cutter, "analyse_and_render", lambda c, s, cid, *a, **k: made.append(cid))
    next_run = cutter.Cutter(cfg, live.c.store, {}, threading.Event(), {})
    next_run.mark_interrupted()
    next_run.again()
    assert made == [live.cid] and not next_run.store.list() and not list(live.wait.iterdir())


def test_a_stop_while_a_waiting_moment_is_made_keeps_it(live, monkeypatch):
    monkeypatch.setattr(cutter, "analyse_and_render", lambda *a, **k: (_ for _ in ()).throw(cutter.NoAnswer("down")))
    live.run()

    def cut_off(*a, **k):
        live.c.stop_evt.set()
        raise RuntimeError("ffmpeg render failed: received signal 15.")
    monkeypatch.setattr(cutter, "analyse_and_render", cut_off)
    live.c.again()
    assert len(list(live.wait.iterdir())) == 2 and not live.c.store.list()


def test_a_moment_that_waited_for_a_free_worker_is_made_after_the_next_start(cfg, live, monkeypatch):
    """Three workers: the fourth moment was only in memory, and a stop lost it without a trace."""
    taken, made = [], []
    c = cutter.Cutter(cfg, live.c.store, {}, threading.Event(), {})
    monkeypatch.setattr(c, "process", lambda *a: taken.append(1))
    c.q.put(({"channel": "x"}, None, None, None, 0))
    c.stop_evt.set()
    c._work()
    assert taken == [1]
    monkeypatch.setattr(cutter, "analyse_and_render", lambda c, s, cid, *a, **k: made.append(cid))
    live.c.stop_evt.set()
    live.run()
    assert not made and sorted(f.name for f in live.wait.iterdir()) == [f"{live.cid}.json", f"{live.cid}.ts"]
    cutter.Cutter(cfg, live.c.store, {}, threading.Event(), {}).again()
    assert made == [live.cid] and not list(live.wait.iterdir())


def test_a_fault_without_a_stop_is_still_a_failure(live, monkeypatch):
    monkeypatch.setattr(cutter, "analyse_and_render", fails_all)
    with pytest.raises(RuntimeError):
        live.run()
    assert not live.wait.exists() or not list(live.wait.iterdir())
    assert not list((live.c.cfg.clips_dir / live.cid).glob("*.*"))


def fails_all(*a, **k):
    raise RuntimeError("broken")


def test_killed_in_the_middle_of_a_live_cut_it_is_made_again_three_times_at_most(cfg, live, monkeypatch):
    die = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)      # noqa: E731

    def life(what):
        pid = os.fork()
        if not pid:
            cutter.analyse_and_render = die
            try:
                what()
            finally:
                os._exit(1)
        assert os.waitpid(pid, 0)[1] == signal.SIGKILL
    life(live.run)
    for _ in range(2):
        c = cutter.Cutter(cfg, live.c.store, {}, threading.Event(), {})
        c.mark_interrupted()
        assert not c.store.list() and (live.wait / f"{live.cid}.ts").exists() and not (cfg.clips_dir / live.cid).exists()
        life(c.again)
    made = []
    monkeypatch.setattr(cutter, "analyse_and_render", lambda *a, **k: made.append(1))
    c = cutter.Cutter(cfg, live.c.store, {}, threading.Event(), {})
    c.mark_interrupted()
    c.again()
    assert not made and "three times" in c.store.get(live.cid)["error"] and not list(live.wait.iterdir())


# ---------------------------------------------------------------- the disk is full (faked)
def test_a_full_disk_leaves_no_half_video_and_a_reason_on_the_page(cfg, rig, live, monkeypatch):
    claude(monkeypatch, lambda p: reply(start=1, end=11, payoff=6, score=8))
    monkeypatch.setattr(cutter.niches, "clip_limits", lambda *a: (2, 60))
    c, folder, add, rendered = live.c, cfg.clips_dir / live.cid, live.c.store.add_clip, []

    def render(src, ss, dur, mp4, *a, **k):
        rendered.append(1)
        mp4.write_bytes(b"half")
        raise RuntimeError("ffmpeg render failed: " + "x" * 700 + " No space left on device")

    def add_clip(*a, **k):
        c.stop_evt.set()
        if any(folder.rglob("*.*")):
            raise sqlite3.OperationalError("database or disk is full")
        return add(*a, **k)
    monkeypatch.setattr(cutter, "render", render)
    monkeypatch.setattr(c.store, "add_clip", add_clip)
    process = live.run

    def once(*a):
        try:
            process()
        finally:
            left.extend(f.name for f in folder.rglob("*.*"))
            c.stop_evt.set()
    left = []
    monkeypatch.setattr(c, "process", once)
    c.q.put(({"channel": "youtube-a", "wall_ts": live.wall}, None, None, None, c.MAX_RETRIES))
    c._work()
    row = c.store.get(live.cid)
    assert rendered and "clip.mp4" not in left and not folder.exists()
    assert review._plain(dict(row)) == "The server disk was full."


# ---------------------------------------------------------------- 7: a stream that is left out
def test_a_stream_that_is_left_out_leaves_no_video(cfg):
    with vod._txn(cfg) as jobs:
        j = vod.add_job(jobs, url="u", input_url="u", platform="youtube", vid="v")
        jobs[j].update(status="rendering", owner_pid=2 ** 22 + 1, crashes=1)
    d = cfg.data_dir / "vods" / j
    d.mkdir(parents=True)
    (d / "vod.ts").write_bytes(b"x")
    vod.recover(cfg)
    assert (d / "vod.ts").exists() and vod.get_job(cfg, j)["status"] == "queued"
    with vod._txn(cfg) as jobs:
        jobs[j].update(status="rendering", owner_pid=2 ** 22 + 2)
    vod.recover(cfg)
    assert vod.get_job(cfg, j)["status"] == "failed" and not d.exists()


# ---------------------------------------------------------------- 8: ffmpeg killed for memory (faked)
def done(rc, err=""):
    return subprocess.CompletedProcess([], rc, "", err)


@pytest.mark.parametrize("rc,err,spoiled", [(-9, "", []), (1, "Invalid data", ["g-abcdefghijk-001"])])
def test_a_healthy_piece_is_not_thrown_out_when_the_memory_is_full(cfg, tmp_path, monkeypatch, rc, err, spoiled):
    bad = []
    monkeypatch.setattr(gameplay, "_spoil", lambda st, i: bad.append(i))
    monkeypatch.setattr(gameplay, "give_back", lambda *a: None)
    monkeypatch.setattr(cutter, "probe", lambda *a: {"streams": [{"codec_type": "audio", "channels": 2}], "format": {}})
    monkeypatch.setattr(pu, "run_ffmpeg", lambda cmd, what="", *a, **k: done(rc, err) if what == "gameplay check" else done(0))
    monkeypatch.setattr(pu, "run_encode", lambda *a, **k: done(0))
    cfg.captions.enabled = False
    r = cutter.render(Path("x"), 0.0, 20.0, tmp_path / "o.mp4", tmp_path / "t.jpg", tmp_path / "w", cfg, [], pieces=[tmp_path / gameplay.file_name("g-abcdefghijk-001")])
    gameplay.settle(None, [{"id": "g-abcdefghijk-001"}], r["note"], r["layout"], "")
    assert r["layout"] == "crop" and bad == spoiled


def test_a_download_is_not_called_damaged_when_the_memory_is_full(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(pu, "run_encode", lambda *a, **k: done(137))
    monkeypatch.setattr(pu, "run_ffmpeg", lambda *a, **k: done(137))
    with pytest.raises(gameplay.TryLater, match="memory"):
        gameplay._cut(cfg, SimpleNamespace(check=lambda: None), tmp_path / "a.mp4", 0, 1152, True, tmp_path / "o.mp4")
    with pytest.raises(gameplay.TryLater, match="memory"):
        finder._ffmpeg("-i", "x")
    assert re.search(r"pu\.killed\(r\.returncode\):\s+raise TryLater\(NO_MEMORY\)", Path(stock.__file__).read_text())


@pytest.mark.parametrize("down, used", [(2, 0), (99, 0), (2, 8), (99, 8)])          # used: tries that the clips needed before
def test_the_story_of_a_past_stream_waits_for_the_ai_but_not_for_ever(cfg, past, monkeypatch, down, used):
    store, told = Store(cfg.db_path), []
    j, ids = past([120.0, 300.0])
    with vod._txn(cfg) as jobs:
        jobs[j]["waits"] = used

    def make(cfg, store, cid, c, *a):
        store.add_clip(cid, c["key"], "x", "", "t", "", c["spike"], stream_key=c["key"])
        return {"status": "pending", "score": 7, "title": "t"}

    def tale(*a):
        told.append(1)
        if len(told) <= down:
            raise cutter.NoAnswer("no answer", False)
    monkeypatch.setattr(cutter, "analyse_and_render", make)
    monkeypatch.setattr(story, "from_vod", tale)
    real, off = time.time, [0.0]
    monkeypatch.setattr(vod.time, "time", lambda: real() + off[0])
    for _ in range(12):
        if vod._claim_next(cfg) == j and vod.run_job(cfg, store, j)["status"] != "queued":
            break
        off[0] += 4 * 3600
    job = vod.get_job(cfg, j)
    assert job["status"] == "done" and len(told) == min(down, vod.STORY_TRIES) + 1
    assert {c["id"] for c in store.list("pending")} == set(ids) and "2 clips" in job["stage"]
    with vod._txn(cfg) as jobs:
        assert jobs[j]["waits"] == used, "the tries of the story are not tries of the clips"


def test_a_word_that_is_mostly_outside_the_cut_is_no_caption(cfg, tmp_path, monkeypatch):
    """Five of eight clips opened on the last word of the sentence before them, or ended on the first one after them."""
    words, asked = [("do.", 0.5, 1.1), ("mere", 1.1, 1.4), ("ko", 1.4, 1.6), ("bas", 4.0, 4.0), ("sofa", 5.99, 6.5)], []
    assert [w[0] for w in cutter._clip_words(words, 1.0, 6.0)] == ["mere", "ko", "bas"]
    monkeypatch.setattr(second, "sheet", lambda *a: True)
    monkeypatch.setattr(second, "read", lambda answer: answer)
    monkeypatch.setattr(second.ai, "run_claude", lambda c, prompt, **k: asked.append(prompt) or {})
    second.look(cfg, tmp_path / "x.mp4", 0.0, {"title": "t", "start": 1.0, "end": 6.0}, words, tmp_path, "")
    assert "mere" in asked[0] and "sofa" not in asked[0] and "do." not in asked[0]
    words.append(("gaya", 5.4, 6.2))
    monkeypatch.setattr(second, "prompt", lambda title, said, *a: said)
    second.look(cfg, tmp_path / "x.mp4", 0.0, {"title": "t", "start": 1.0, "end": 6.0}, words, tmp_path, "")
    assert asked[1] == cutter._clip_words(words, 1.0, 6.0) and asked[1][-1][2] == 5.0, "no word ends after the last picture"


@pytest.mark.parametrize("live", [set(), {"youtube-a"}])
def test_a_past_stream_leaves_a_place_for_the_clips_of_who_is_live(cfg, monkeypatch, live):
    """31 December: the scan of a past stream held both ffmpeg places, and a live clip took 7 minutes instead of 1."""
    seen = []
    monkeypatch.setattr(scout, "_status", lambda c: (True, live, False))
    monkeypatch.setattr(brain, "available", lambda c: True)
    monkeypatch.setattr(brain.S, "analyse", lambda *a, **k: seen.append(k.get("workers")) or {"signals": {}, "timing": {}})
    brain.scan_video(cfg, "x.ts", 1200.0, "full", None)
    assert seen == [1 if live else None] * 2
