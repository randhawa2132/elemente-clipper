"""Stories in parts: what may become one, the order of posting through crashes, and what happens when a part is lost."""
from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from clipper import cutter, growth, posting, senses, series, store as S, story, youtube
from test_pace import DAY, HOUR, World
from test_story import BET, END, END2, FILL, KEY, SETUP, T0, answer, ff, media, pipeline, single, st, store, window, ws      # noqa: F401  (fixtures)

Q = "Kya Carry karela khayega?"


def parts(store, of=2, gap=3 * HOUR, at=None, base="s", key="youtube-a", now=None, missing=(), extra=None, **row):
    ids = [f"{base}-part{k}-story" for k in range(1, of + 1)]
    for k, i in enumerate(ids, 1):
        if k in missing:
            continue
        ai_ = {"source": "ai", "story": {"parts": [{"clip": "x", "at": T0 + 1000 * k, "dur": 20}], "series": {"ids": ids, "n": k, "gap": gap, "question": Q}}, **((extra or {}).get(k) or {})}
        store.add_clip(i, key, "clip.mp4", "", f"T{k} (Part {k})", "About it.", {}, created_wall=now or time.time(), stream_key=key, score=8.0, duration=20, ai_json=json.dumps(ai_), **row)
    return ids


@pytest.fixture
def world(cfg, monkeypatch):
    growth._kept.clear()
    return lambda **k: World(cfg, monkeypatch, **k)


# ------------------------------------------------------------------------------ what becomes a series
LONG = "phir usne bola ki dekho karela kitna bada hai aur maine kaha theek hai dekhte hain kya hota hai aage chal ke isme."
BIG = "ab sab log dekho ye karela saamne rakha hai aur mera haath kaanp raha hai yaar kya karun main ab batao mujhe."


@pytest.fixture
def long():
    return story.lines([window(1, 0, FILL, BET, SETUP, LONG, FILL), window(2, 1500, FILL, END, "Ye karela dekho bhai.", BIG, END2, FILL)])


def asked(**kw):
    a = answer(series=True, question=Q, answer="zindagi mein dobara kabhi aisi shart nahi lagaunga", score=9)
    a["stories"][0].update(kw)
    return a


def cut(rows, a):
    good, bad = story.check(a, rows, "Carry")
    return good[0] if good else bad[0]


def spans(a, first, second):
    for p, (x, y) in zip(a["stories"][0]["parts"], (first, second)):
        p.update({"from": x, "to": y})
    return a


def test_two_moments_with_an_open_question_become_two_parts(long):
    n = {r["text"]: r["n"] for r in long}
    a = spans(asked(), (n[BET], n[LONG]), (n[END], n[END2]))
    s = cut(long, a)
    assert s["series"] == {"question": Q} and all(15 <= p["dur"] <= 45 for p in s["parts"])
    for p in s["parts"]:
        assert p["words"][-1][0].endswith(".") and p["words"][0][1] >= p["start"]


@pytest.mark.parametrize("change", [{"series": False}, {"score": 7.5}, {"question": ""}, {"question": "Dekho kya hua"}, {"question": "a " * 12 + "?"}, {"link": "running joke"}])
def test_without_a_real_question_it_stays_one_video(long, change):
    n = {r["text"]: r["n"] for r in long}
    s = cut(long, spans(asked(**change), (n[BET], n[SETUP]), (n[END], n["Ye karela dekho bhai."])))
    assert not s["series"] and s["single"]


@pytest.mark.parametrize("change, first, last, why", [
    ({"answer": ""}, None, None, "does not answer"), ({"answer": "haan poora kha gaya"}, None, None, "does not answer"),
    ({"answer": "agar main ye match haar gaya"}, None, None, "does not answer"),
    ({"question": "Kya hua? Kaun haara?"}, None, None, "no clear question"),
    ({}, "Aur ab ek baat batata hoon jo kisi ko nahi pata hai abhi tak.", None, "middle of a thought"),
    ({}, "Because I said it.", None, "middle of a thought"),
    ({}, None, "Main haar gaya aur.", "finished line"), ({}, None, "Main dobara kabhi aisi shart nahi lagaunga zindagi mein dobara kabhi aisi shart nahi lagaunga.", "given away")])
def test_every_part_is_whole_and_only_the_last_one_answers(change, first, last, why):
    one = [FILL, *([first] if first else []), BET, SETUP, *([] if first else [LONG]), *([last] if last else []), FILL]
    rows = story.lines([window(1, 0, *one, step=0.3), window(2, 1500, FILL, END, BIG, END2, FILL, step=0.3)])
    n = {r["text"]: r["n"] for r in rows}
    a = spans(asked(**change), (n[first or BET], n[last or (SETUP if first else LONG)]), (n[END], n[END2]))
    s = cut(rows, a)
    s = s if isinstance(s, str) else (assert_none(s) or s["no_series"])
    assert why in s
    fine = spans(asked(), (n[BET], n[SETUP if first else LONG]), (n[END], n[END2]))
    assert first or cut(rows, fine)["series"], "only this one fault"


def assert_none(s):
    assert not s["series"]


def test_a_short_part_or_one_talk_cut_in_two_is_no_series(long):
    n = {r["text"]: r["n"] for r in long}
    assert not cut(long, spans(asked(), (n[BET], n[LONG]), (n[END], n[END])))["series"]              # 8 seconds are no part
    near = story.lines([window(1, 0, FILL, BET, SETUP, LONG, FILL), window(2, 130, FILL, END, END2, BIG, FILL)])
    m = {r["text"]: r["n"] for r in near}
    got = cut(near, spans(asked(), (m[BET], m[LONG]), (m[END], m[BIG])))
    assert isinstance(got, str) or not got["series"]                                                # under two minutes later: the same talk


def test_a_look_back_is_one_whole_short_sentence_of_the_part_before(long):
    n = {r["text"]: r["n"] for r in long}
    short = story.lines([window(1, 0, FILL, BET, SETUP, "Karela main khaunga pakka.", LONG, FILL), window(2, 1500, FILL, END, BIG, END2, FILL)])
    m = {r["text"]: r["n"] for r in short}
    a = spans(asked(), (m[BET], m["Karela main khaunga pakka."]), (m[END], m[END2]))
    a["stories"][0]["parts"][1]["recap"] = m["Karela main khaunga pakka."]
    s = cut(short, a)
    assert [w[0] for w in s["parts"][1]["recap"]["words"]] == ["Karela", "main", "khaunga", "pakka."] and 0.8 <= s["parts"][1]["recap"]["dur"] <= 2.6
    for wrong in (m[BET], m[LONG], m[END], 999, "3"):           # too long, not in part 1, not there
        a["stories"][0]["parts"][1]["recap"] = wrong
        assert cut(short, a)["parts"][1]["recap"] is None
    assert n


# ------------------------------------------------------------------------------ the order of posting
def test_parts_go_out_in_order_with_their_gap_and_before_everything_else(world):
    w = world()
    a, b, c = parts(w.store, 3, now=w.now)
    for _ in range(12):
        w.clip("youtube-b", score=9.5)
    w.run(1)
    at = {i: t for t, i in w.sent}
    assert at[a] < at[b] < at[c]
    for x, y in ((a, b), (b, c)):
        assert 3 * HOUR <= at[y] - at[x] <= 3 * HOUR + 40 * 60, "the next part waits for no other clip"
    ts = sorted(at.values())
    assert min(y - x for x, y in zip(ts, ts[1:])) >= 25 * 60 and len(w.sent) == len(set(i for _t, i in w.sent))


def test_a_part_follows_although_the_streamer_has_enough_posts_and_the_day_is_long(world):
    w = world(per_streamer_daily=2)
    ids = parts(w.store, 2, gap=26 * HOUR, now=w.now)                       # older than the 24 hours a clip may have
    w.run(1.3)
    assert [i for _t, i in w.sent] == ids


@pytest.mark.parametrize("bad", ["missing", "rejected", "check", "score", "sensitive", "posted elsewhere"])
def test_nothing_goes_out_while_one_part_is_not_good(world, bad):
    w = world()
    ids = parts(w.store, 3, now=w.now, missing=[3] if bad == "missing" else [],
                extra={3: {"check": {"why": "the picture stands still"}} if bad == "check" else {"sensitive": True} if bad == "sensitive" else {}})
    if bad == "rejected":
        w.store.reject(ids[2])
    if bad == "score":
        w.store._run("UPDATE clips SET score=1 WHERE id=?", (ids[2],))
    if bad == "posted elsewhere":
        w.clip("youtube-a", id="same", at=w.now)
        w.store._run("UPDATE clips SET duration=20, ai_json=? WHERE id='same'", (json.dumps({"at": T0 + 3005}),))
        w.store.claim_post("same", "yt-z", "youtube")
        w.store.mark_post_done("same", "yt-z", "v", "u")
    w.run(0.5)
    assert not w.sent
    if bad not in ("score", "sensitive"):                # these two are the account's own rules, by hand the user may
        assert w.store.claim_post(ids[0], "yt-a", "youtube", True) is None and not w.store.queue_post(ids[0], "yt-a", "youtube")


def test_a_bad_part_gives_all_single_clips_back(world):
    """Only after a stop in the middle of making them: otherwise make_parts takes them all away."""
    w = world()
    parts(w.store, 2, now=w.now, extra={2: {"check": {"why": "the picture stands still"}}})
    w.clip("youtube-a", id="same", at=w.now)
    w.store._run("UPDATE clips SET duration=20, ai_json=? WHERE id='same'", (json.dumps({"source": "ai", "at": T0 + 5}),))
    story.settle(w.store, w.now)
    assert w.store.get("same")["status"] == "pending"


def test_the_claims_know_the_order(world):
    w = world()
    a, b = parts(w.store, 2, now=w.now)
    s = w.store
    for f in (lambda: s.claim_post(b, "yt-a", "youtube", True), lambda: s.queue_post(b, "yt-a", "youtube"), lambda: s.claim_auto(b, "yt-a", "youtube", 20, 0, w.now)):
        assert not f()
    t = s.claim_post(a, "yt-a", "youtube", True)
    assert t == w.now and not s.claim_post(b, "yt-a", "youtube", True), "part 1 is still on its way"
    s.mark_post_done(a, "yt-a", "v1", "u1")
    assert s.claim_auto(b, "yt-a", "youtube", 20, 0, w.now + 3 * HOUR - 1) is None
    assert s.claim_auto(b, "yt-other", "youtube", 20, 0, w.now + 9 * HOUR) is None, "the same channel"
    assert s.claim_auto(b, "yt-a", "youtube", 20, 0, w.now + 3 * HOUR + 1) == w.now + 3 * HOUR + 1
    assert "part 1" in s.part_waits(b, "yt-other", w.now, False)


@pytest.mark.parametrize("seen, goes", [(1, True), (2, False)])
def test_no_part_follows_one_that_was_removed_from_youtube(world, seen, goes):
    w = world()
    a, b, c = parts(w.store, 3, now=w.now, gap=4 * HOUR)
    def vanish():
        w.store._run("UPDATE posts SET features=? WHERE clip_id=?", (json.dumps({"gone": {"since": w.now, "n": seen}}), a))
    w.run(1, at={w.now + 2 * HOUR: vanish})
    assert [i for _t, i in w.sent] == ([a, b, c] if goes else [a])
    if not goes:
        assert "not on YouTube any more" in w.store.part_waits(b, "yt-a", w.now, False) and not w.store.part_waits(b, "yt-a", w.now, True), "by hand it is the user's choice"


def test_a_part_whose_first_part_is_perhaps_on_the_channel_waits_for_the_user(world):
    w = world()
    a, b = parts(w.store, 2, now=w.now)
    w.store.claim_post(a, "yt-a", "youtube")
    w.store.reset_stuck_posts()
    w.run(0.5)
    assert not w.sent and w.store.claim_post(b, "yt-a", "youtube", True)


def test_a_place_is_kept_for_the_part_that_was_promised(world):
    w = world(posts_per_day=2, ramp=[])
    ids = parts(w.store, 2, now=w.now)
    for _ in range(6):
        w.clip("youtube-b", score=6.0)
    w.run(0.9)
    assert [i for _t, i in w.sent][-1] == ids[1] and len(w.sent) == 2


def test_another_clip_cannot_take_the_moment_of_a_promised_part(world):
    w = world()
    a, b = parts(w.store, 2, now=w.now)
    w.clip("youtube-a", id="same", at=w.now)
    w.store._run("UPDATE clips SET duration=20, touched=1, ai_json=? WHERE id='same'", (json.dumps({"at": T0 + 2005}),))
    w.store.claim_post(a, "yt-a", "youtube")
    assert not w.store.claim_post("same", "yt-a", "youtube", True)
    w.store.mark_post_done(a, "yt-a", "v", "u")
    story.settle(w.store, w.now)
    assert st(w.store, b)[0] == "pending" and not w.store.claim_post("same", "yt-a", "youtube", True)


# ------------------------------------------------------------------------------ when a part is lost
def test_rejecting_one_part_takes_all_back_and_restoring_brings_them_back(store):
    ids = parts(store, 3, key=KEY)
    single(store, "c", T0 + 2005)
    story.settle(store)
    assert st(store, "c") == ("rejected", story.MARK)
    store.reject(ids[1])
    story.settle(store)
    assert [st(store, i)[0] for i in ids] == ["rejected"] * 3 and "Part 2" in st(store, ids[0])[1] and st(store, "c")[0] == "pending"
    store.restore(ids[1])
    story.settle(store)
    assert [st(store, i)[0] for i in ids] == ["pending"] * 3 and st(store, "c") == ("rejected", story.MARK)


def test_after_part_1_a_rejected_part_stops_only_what_is_still_to_come(store):
    ids = parts(store, 3, key=KEY)
    store.claim_post(ids[0], "a", "youtube")
    store.mark_post_done(ids[0], "a", "v", "u")
    store.reject(ids[2])
    story.settle(store)
    assert [st(store, i)[0] for i in ids] == ["uploaded", "rejected", "rejected"], "part 2 promises part 3"
    assert store.get(ids[0])["touched"] is None


def test_parts_left_by_a_crash_while_they_were_made_are_taken_back(store):
    now = time.time()
    ids = parts(store, 2, key=KEY, missing=[2], now=now)
    story.settle(store, now + 60)
    assert st(store, ids[0])[0] == "pending"                # perhaps part 2 is being made in the other process
    assert not store.claim_auto(ids[0], "a", "youtube", 20, 0, now)
    story.settle(store, now + 3 * HOUR)
    assert st(store, ids[0])[0] == "rejected"


# ------------------------------------------------------------------------------ what the viewer reads
def test_part_2_links_part_1_and_part_1_says_what_comes(world, cfg):
    w, got = world(), []
    ids = parts(w.store, 2, now=w.now)
    up = youtube.upload_to
    w_upload = lambda c, a, clip: (got.append(youtube.build_body(cfg, clip, a)["snippet"]), up(c, a, clip))[1]      # noqa: E731
    youtube.upload_to, keep = w_upload, youtube.upload_to
    try:
        w.run(0.5)
    finally:
        youtube.upload_to = keep
    one, two = (g["description"] for g in got)
    assert "Part 2" in one and "http" not in one and one.startswith("About it.")
    assert f"Part 1: https://youtu.be/{ids[0]}" in two and [g["title"][-8:] for g in got] == ["(Part 1)", "(Part 2)"]
    assert "http" not in w.store.get(ids[1])["description"]


def test_a_long_title_keeps_its_end():
    t = series.title("Carry ne " + "karela " * 20, 2)
    assert t.endswith("(Part 2)") and len(t) <= 100 and series.title(t, 2) == t and "karel (" not in t


def test_posting_part_1_by_hand_lets_the_others_follow_on_a_manual_account(world, monkeypatch):
    w = world(mode="manual")
    a, b = parts(w.store, 2, now=w.now)
    w.clip("youtube-b", score=9.9)
    r = posting.post_now(w.cfg, w.store, b, ["yt-a"])
    assert not r["accepted"] and "part 1" in r["rejected"][0]["reason"]
    posting.post_now(w.cfg, w.store, a, ["yt-a"])["wait"](10)
    w.run(0.5)
    assert [i for _t, i in w.sent] == [a, b] and w.sent[1][0] - w.sent[0][0] >= 3 * HOUR


# ------------------------------------------------------------------------------ killed at the worst moments
CHILD = """
import json, os, signal, sys, time
from pathlib import Path
base, where, at_part = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
from clipper import accounts, config as C, posting, secrets, storage, store as S, thumbs, watermark, youtube, notify
clock = base / "clock"
now = [float(clock.read_text())]
time.time = lambda: now[0]
cfg = C.load(sys.argv[4])
storage.clip_video = lambda c, clip: Path("clip.mp4")
watermark.path_for = lambda c, clip, a: clip["path"]
notify.send = lambda *a, **k: None
def die(here, cid):
    if here == where and f"part{at_part}-" in cid and not (base / "died").exists():
        (base / "died").write_text(here); os.sync(); os.kill(os.getpid(), signal.SIGKILL)
def upload(c, a, clip):
    die("before the upload", clip["id"])
    with open(base / "sent", "a") as f:
        f.write(f"{now[0]} {clip['id']}\\n"); f.flush(); os.fsync(f.fileno())
    die("after the upload", clip["id"])
    return "v-" + clip["id"], "https://youtu.be/" + clip["id"]
youtube.upload_to = upload
real = S.Store.mark_post_done
def done(self, cid, *a, **k):
    real(self, cid, *a, **k); die("after it was written down", cid)
S.Store.mark_post_done = done
claim = S.Store.claim_auto
def auto(self, cid, *a, **k):
    die("before the claim", cid)
    r = claim(self, cid, *a, **k)
    if r: die("after the claim", cid)
    return r
S.Store.claim_auto = auto
store = S.Store(cfg.db_path)
w = posting.AccountWorker(cfg, store, "yt-a")
end = float((base / "end").read_text())
while now[0] < end:
    w.tick(); now[0] += 240; clock.write_text(str(now[0]))
"""


@pytest.mark.parametrize("where", ["before the claim", "after the claim", "before the upload", "after the upload", "after it was written down"])
@pytest.mark.parametrize("part", [1, 2])
def test_killed_and_started_again_the_order_holds(world, cfg, tmp_path, where, part):
    w = world()
    ids = parts(w.store, 3, now=w.now)
    for i in range(4):
        w.clip("youtube-b", score=6.0)
    base = tmp_path / "kill"
    base.mkdir()
    (base / "clock").write_text(str(w.now))
    (base / "end").write_text(str(w.now + 0.75 * DAY))
    root = Path(S.__file__).parent.parent
    for n in range(2):
        r = subprocess.run([sys.executable, "-c", CHILD, str(base), where, str(part), str(root / "config.example.toml")], cwd=root, capture_output=True, text=True, timeout=300)
        assert r.returncode == (-signal.SIGKILL if n == 0 else 0), r.stderr[-1500:]
    sent = [(float(t), i) for t, i in (ln.split() for ln in (base / "sent").read_text().splitlines())]
    mine = [i for _t, i in sent if i in ids]
    assert mine == ids[:len(mine)] and len(sent) == len({i for _t, i in sent}), "in order, and none twice"
    clear = where in ("before the claim", "after it was written down")
    assert len(mine) == (3 if clear else part if where == "after the upload" else part - 1), "what may be on the channel is never guessed"
    ts = [t for t, _i in sent]
    assert all(y - x >= 25 * 60 for x, y in zip(ts, ts[1:]))
    t = dict((i, t) for t, i in sent)
    assert all(t[y] - t[x] >= 3 * HOUR for x, y in zip(mine, mine[1:]))


# ------------------------------------------------------------------------------ made for real
def verdicts(log, bad=0):
    def reply(p):
        if "You edit Shorts" in p:
            return json.dumps(log["answer"])
        log.setdefault("asked", []).append(p)
        return {"post": f"part {bad} of 2 of" not in p, "score": 8, "title": "Carry ka karela challenge", "description": "Carry karela khane wala hai.", "tags": [], "hashtags": [], "proof": "karela khana padega"}
    return reply


def windows(cfg, media, monkeypatch, log, bad=0):
    pipeline(cfg, media, monkeypatch, verdicts(log, bad))
    out = [window(1, 0, FILL, BET, SETUP, "Karela main khaunga pakka.", LONG, FILL, step=0.3), window(2, 1500, FILL, END, BIG, END2, FILL, step=0.3)]
    for w in out:
        w.update(file=media / "s.ts", off=0.0)
    n = {r["text"]: r["n"] for r in story.lines(out)}
    log["answer"] = spans(asked(), (n[BET], n["Karela main khaunga pakka."]), (n[END], n[END2]))
    log["answer"]["stories"][0]["parts"][1]["recap"] = n["Karela main khaunga pakka."]
    return out


def test_two_finished_parts(cfg, store, media, monkeypatch):       # noqa: F811
    log = {}
    ws_ = windows(cfg, media, monkeypatch, log)
    single(store, KEY + "-w2", T0 + 1512)
    made = story.look(cfg, store, ws_)
    rows = sorted(store.list("pending"), key=lambda r: r["id"])
    assert len(made) == len(rows) == 2 and [r["title"][-8:] for r in rows] == ["(Part 1)", "(Part 2)"]
    ais = [json.loads(r["ai_json"]) for r in rows]
    assert [a["story"]["series"]["n"] for a in ais] == [1, 2] and ais[0]["story"]["series"]["ids"] == [r["id"] for r in rows]
    assert 2 * HOUR <= ais[1]["story"]["series"]["gap"] <= 4 * HOUR and all(a["check"]["why"] == "" for a in ais)
    assert [len(a["story"]["parts"]) for a in ais] == [1, 1], "the look back is not a moment of its own"
    assert st(store, KEY + "-w2") == ("rejected", story.MARK)
    for r, a in zip(rows, ais):
        assert abs(float(cutter.probe(r["path"])["format"]["duration"]) - r["duration"]) < 0.1 and 15 <= r["duration"] <= 45
    one, two = (next(p for p in log["asked"] if f"part {k} of 2 of" in p) for k in (1, 2))
    assert Q in one and Q in two and "leave it open" in one and "really answer" in two
    assert store.claim_post(rows[0]["id"], "a", "youtube", True)


@pytest.mark.parametrize("bad", [1, 2])
def test_one_bad_part_means_one_video_instead(cfg, store, media, monkeypatch, bad):       # noqa: F811
    log = {}
    ws_ = windows(cfg, media, monkeypatch, log, bad)
    made = story.look(cfg, store, ws_)
    (one,) = store.list("pending")
    assert len(made) == 1 and "-part" not in one["id"] and one["id"].endswith("-story") and "(Part" not in one["title"]


def test_results_are_named_only_after_ten_series(store):
    for i in range(10):
        ids = parts(store, 2, base=f"s{i}", key=KEY)
        for k, c in enumerate(ids):
            store.backfill_post(c, "a", "youtube", c, "u", 1e9)
            store._run("INSERT INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES(?,?,?,48,?,1,1)", (c, c, "a", 100 - 40 * k))
        assert bool(series.measured(store)["ratio"]) == (i == 9)
    assert series.measured(store) == {"n": 10, "need": 10, "ratio": 0.6, "one": 100, "two": 60, "subs": None}


def test_the_page_gets_the_parts_as_one_story(cfg, api, monkeypatch):
    s = S.Store(cfg.db_path)
    ids = parts(s, 2)
    d = json.loads(api.get("/api/clips?status=pending")[1])
    assert {c["id"]: (c["series"]["n"], c["series"]["started"]) for c in d["clips"]} == {ids[0]: (1, False), ids[1]: (2, False)}
    three = parts(s, 3, base="t", key=KEY)
    s.backfill_post(three[0], "a", "youtube", "v", "u", 1e9)
    assert [series.public(s, s.get(i))["turn"] for i in three] == [True, True, False], "part 3 is offered only after part 2"
    assert "partSet" in api.get("/")[1] and json.loads(api.get("/api/growth")[1])["series"]["n"] == 0


@pytest.mark.parametrize("face, where", [([.40, .12, .2, .45], "below"), ([.40, .45, .2, .45], "above"), ([.02, .55, .2, .4], "above"), (None, "low")])
def test_the_line_about_the_other_part_leaves_the_face_free(monkeypatch, face, where):
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "audio"}, {"codec_type": "video", "width": 1920, "height": 1080}]})
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [])
    y, h = story._line_y([{"file": "x", "ss": 5.0, "dur": 20.0, "face": face}], 0.0, (900, 180)), 180
    assert 90 < y <= 930 - h
    if face:            # a 16:9 recording keeps its full height in this half
        top, low = face[1] * 1080, (face[1] + face[3]) * 1080
        assert y >= low if where == "below" else y + h <= top
    else:
        assert y == 930 - h


def test_the_face_itself_counts_when_the_webcam_fills_the_picture(monkeypatch):
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    asked = []
    monkeypatch.setattr(senses, "faces", lambda f, ss, dur, **k: asked.append((ss, dur)) or [{"faces": [{"box": [.4, .35 + i / 50, .2, .5]}]} for i in range(4)])
    part = {"file": "x", "ss": 5.0, "dur": 20.0, "face": [0.05, 0.02, .9, .96]}
    y = story._line_y([part], 17.5, (900, 180))
    assert y + 180 <= .35 * 1080 and asked == [(22.5, 2.5)], "looked for only while the line is shown"


def test_no_face_found_in_a_full_webcam_the_line_goes_to_the_chest(monkeypatch):
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [])
    assert story._line_y([{"file": "x", "ss": 5.0, "dur": 20.0, "face": [0.05, 0.02, .9, .96]}], 0.0, (900, 180)) >= 700


@pytest.mark.parametrize("bet, end, reply", [
    ("Se perder eu como a pizza inteira sozinho.", "Acabou eu comi a pizza inteira sozinho.", "eu comi a pizza inteira sozinho"),
    ("இந்த கார் உடைஞ்ச பாலம் மேல குதிக்க போகுது.", "ஆமா பாலம் தாண்டி வந்துட்டேன் நண்பர்களே.", "பாலம் தாண்டி வந்துட்டேன்"),
    ("ఈ కారు వంతెన మీద దూకుతుంది చూడండి.", "అవును వంతెన దాటి వచ్చేశాను మిత్రులారా.", "వంతెన దాటి వచ్చేశాను")])
def test_the_answer_is_found_in_every_script(bet, end, reply):
    said = lambda t: [(w, 0, 1) for w in t.split()]          # noqa: E731
    assert story._said(bet, said(bet)) and story._said(reply, said(end)) and not story._said(reply, said("x y z"))
    a, b = ({"w": {"heard": {"lang": "pt"}}, "words": said(t), "from": 1, "to": 1} for t in (bet, end))
    assert story._thread_ok("pizza" if "pizza" in bet else "பாலம்" if "பாலம்" in bet else "వంతెన", [a, b], [], "Bob") and not story._thread_ok("muito", [{**a, "words": said("muito")}] * 2, [], "Bob")
    assert story._word_for_word(reply, said(end)) and not story._word_for_word(reply, said(bet))


def test_the_line_never_lies_over_the_part_label(monkeypatch):
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video", "width": 1280, "height": 720}]})
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [{"faces": [{"box": [.38, .30, .23, .42]}]}] * 10)
    y = story._line_y([{"file": "x", "ss": 5.0, "dur": 20.0, "face": None}], 0.0, (1070, 140))
    assert not (y < 340 and y + 140 > 200), y


def test_parts_speak_every_language_that_is_offered(store):
    from clipper import languages
    for code, v in languages.READY.items():
        if code not in ("en", "hi"):
            t = story._reads({"audio": code, "text": v.forms[0]}, [])
            assert series.next_line(t, 2) == v.say[0].format(2) and story._LATER[t] == v.say[2] and code in story._JOINS
            assert series.title(series.title("Abc", 1, t), 2, t) == f"Abc ({series.name(t, 2)})"
    assert series.name("portuguese", 1) == "Parte 1" and series.name("hinglish", 1) == series.name("hindi", 1) == series.name("english", 1) == "Part 1"
    assert series.title("Abc (Part 1)", 2) == "Abc (Part 2)"


@pytest.mark.parametrize("last, fine", [("I think so.", True), ("Phone table par.", True), ("He said no and", False)])
def test_a_finished_line_may_end_on_a_small_word(last, fine):
    rows = story.lines([window(1, 0, FILL, BET, SETUP, last, FILL, step=0.4), window(2, 1500, FILL, END, BIG, END2, FILL, step=0.3)])
    n = {r["text"]: r["n"] for r in rows}
    if last in n:
        s = cut(rows, spans(asked(), (n[BET], n[last]), (n[END], n[END2])))
        assert ("finished line" in str(s if isinstance(s, str) else s["no_series"])) != fine
    else:
        assert not fine


@pytest.mark.parametrize("lang, says", [("en", "ON THIS CHANNEL"), ("hi", "ISI CHANNEL PAR")])
def test_the_line_and_the_description_speak_the_language_of_the_captions(cfg, store, media, monkeypatch, lang, says):       # noqa: F811
    log, seen, real = {}, [], story.caps.render_png
    monkeypatch.setattr(story.caps, "render_png", lambda text, *a: seen.append(text) or real(text, *a))
    ws_ = windows(cfg, media, monkeypatch, log)
    for w in ws_:
        w["heard"] = {**w["heard"], "lang": lang}
    story.look(cfg, store, ws_)
    line, = [t for t in seen if "CHANNEL" in t]
    assert says in line
    one = min(store.list("pending"), key=lambda r: r["id"])
    text = series.described(store, one, {"id": "a"})["description"]
    assert ("on this channel" in text) == (lang == "en") and ("isi channel" in text) == (lang == "hi")
