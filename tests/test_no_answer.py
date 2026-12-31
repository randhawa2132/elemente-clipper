"""The AI does not answer: the moment waits and is made later, instead of lying in the review list as a clip without a title."""
from __future__ import annotations

import json
import threading
import time

import pytest

from clipper import ai, cutter, notify, story, vod
from clipper.store import Store
from test_transcripts import ctx, eleven, make      # noqa: F401  (fixtures)

KEY = "youtube-carry"


@pytest.fixture
def c(cfg, monkeypatch):
    monkeypatch.setattr(story, "keep", lambda *a: None)
    return cutter.Cutter(cfg, Store(cfg.db_path), {}, threading.Event(), {})


def park(c, cid, ago=0.0):
    v = c.cfg.clips_dir / f"{cid}.ts"
    v.write_bytes(b"v")
    c._park(cid, json.dumps({"ctx": {"key": KEY, "spike": {"channel": KEY, "wall_ts": 5}}, "a_off": 1.5, "wlen": 60.0, "wall": time.time() - ago, "key": KEY, "session": "s", "tries": 0}), v)


def waiting(c):
    return sorted(f.name for f in (c.cfg.data_dir / "waiting").iterdir())


@pytest.mark.parametrize("err,this_clip", [(RuntimeError("usage limit reached"), False), (ValueError("no JSON"), True), (RuntimeError("Claude declined this request"), True)])
def test_no_clip_without_an_answer_when_it_can_wait(eleven, make, cfg, monkeypatch, err, this_clip):      # noqa: F811
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: (_ for _ in ()).throw(err))
    with pytest.raises(cutter.NoAnswer) as e:
        make(ai_wait=True)
    assert e.value.this_clip is this_clip and Store(cfg.db_path).list() == []


def test_a_waiting_moment_is_made_when_the_ai_is_back(c, monkeypatch):
    up, made = [False], []

    def analyse(cfg, store, cid, ctx, src, off, wlen, created_wall=None):
        assert src.read_bytes() == b"v" and off == 1.5
        if not up[0]:
            made.append("no " + cid)
            raise cutter.NoAnswer("limit")
        made.append(cid)
    monkeypatch.setattr(cutter, "analyse_and_render", analyse)
    park(c, "a-20261231-000001")
    park(c, "a-20261231-000002")
    c.again()
    assert len(made) == 1 and len(waiting(c)) == 4, "one question is enough to know that it is still down"
    up[0] = True
    c.again()
    assert sorted(made[1:]) == ["a-20261231-000001", "a-20261231-000002"] and waiting(c) == [] and not c.store.list()


def test_what_cannot_be_made_ends_and_does_not_hold_the_others(c, monkeypatch):
    made = []

    def analyse(cfg, store, cid, *a, **k):
        if "bad" in cid:
            raise cutter.NoAnswer("no JSON", True)
        if "broken" in cid:
            raise OSError("cut off")
        made.append(cid)
    monkeypatch.setattr(cutter, "analyse_and_render", analyse)
    park(c, "bad-1-1")
    park(c, "broken-1-1")
    park(c, "old-1-1", ago=21 * 3600)
    park(c, "good-1-1")
    c.again()
    assert made == ["good-1-1"] and waiting(c) == ["bad-1-1.json", "bad-1-1.ts"]
    c.again()
    c.again()
    assert waiting(c) == [] and {x["id"]: x["status"] for x in c.store.list()} == {"bad-1-1": "failed", "broken-1-1": "failed", "old-1-1": "failed"}


def test_a_past_stream_waits_for_the_ai_and_lets_others_go_first(cfg, monkeypatch):
    st, out = Store(cfg.db_path), [cutter.NoAnswer("limit")]
    add = lambda v, **k: vod.add_job(jobs, url=v, input_url=v, platform="youtube", vid=v, **k)      # noqa: E731
    with vod._txn(cfg) as jobs:
        one, two = add("one"), add("two", prio=5)

    def pipeline(*a):
        if out:
            raise out[0]
        return {"clips_made": 1, "rejected": 0}
    monkeypatch.setattr(vod, "_pipeline", pipeline)
    assert vod._claim_next(cfg) == one
    assert vod.run_job(cfg, st, one)["status"] == "queued"
    assert vod._claim_next(cfg) == two, "the waiting job blocks nothing"
    with vod._txn(cfg) as jobs:
        assert not vod._more_urgent(jobs, jobs[two])
    out.clear()
    assert vod.run_job(cfg, st, two)["status"] == "done" and vod._claim_next(cfg) is None
    real = time.time
    monkeypatch.setattr(vod.time, "time", lambda: real() + 1801)
    assert vod._claim_next(cfg) == one and vod.run_job(cfg, st, one)["status"] == "done"
    out.append(cutter.NoAnswer("limit"))
    with vod._txn(cfg) as jobs:
        jobs[one].update(status="queued", waits=8)
    assert vod._claim_next(cfg) == one and vod.run_job(cfg, st, one)["status"] == "failed"


def test_posting_starts_later_when_the_start_fails(cfg, monkeypatch):
    from clipper import accounts, posting
    tries, real = [], accounts.migrate_if_needed
    monkeypatch.setattr(accounts, "migrate_if_needed", lambda *a: tries.append(1) or (1 / 0 if len(tries) == 1 else real(*a)))
    monkeypatch.setattr(posting, "SYNC_EVERY_S", 0.05)
    monkeypatch.setattr(accounts, "list", lambda *a, **k: [{"id": "yt-a", "platform": "youtube", "enabled": True, "mode": "manual"}])
    monkeypatch.setattr(accounts, "connections", lambda c: [])
    stop = threading.Event()
    e = posting.PostingEngine(cfg, Store(cfg.db_path), stop)
    e.start()
    end = time.time() + 5
    while not e.workers and time.time() < end:
        time.sleep(0.05)
    stop.set()
    e._thread.join(5)
    assert "yt-a" in e.workers and len(tries) > 1


def test_one_error_does_not_end_the_search_for_moments(monkeypatch):
    from clipper import spikes
    d = spikes.Detector.__new__(spikes.Detector)
    d.channel, d._stop, n = "x", threading.Event(), []

    def tick():
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("one bad second")
        d._stop.set()
    d.tick = tick
    monkeypatch.setattr(d._stop, "wait", lambda s: d._stop.is_set())
    d._tick_loop()
    assert len(n) == 2
