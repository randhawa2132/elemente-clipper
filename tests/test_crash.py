"""What takes the whole program down is not tried for ever: past streams, imports and gameplay jobs, live moments, stories. Real processes, kill -9."""
from __future__ import annotations

import json
import os
import signal
import threading
import time
import traceback

import pytest

from clipper import cutter, imports, story, vod
from clipper.store import Store

DIE = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)      # noqa: E731


def life(work, end="kill"):
    """One run of the program in its own process. kill: it dies in the middle; stop: asked to stop, it ends by itself; late: asked to stop,
    but killed because it took too long."""
    pid = os.fork()
    if not pid:
        try:
            if end != "kill":
                from clipper import crash
                crash.note_stop(work.cfg)
            work(end)
            os._exit(0)
        except BaseException:  # noqa: BLE001
            traceback.print_exc()
        finally:
            os._exit(1)
    how = os.waitpid(pid, 0)[1]
    assert how == (0 if end == "stop" else signal.SIGKILL), how


@pytest.mark.parametrize("kind", ["vod", "tiktok", "gameplay"])
def test_a_job_that_kills_clipper_three_times_is_left_out(cfg, monkeypatch, kind):
    store = Store(cfg.db_path)
    from clipper import gameplay

    def work(end):
        def run(*a, **k):
            if end == "stop":
                raise vod.Stopped("stopping")
            DIE()
        for mod, name in ((vod, "_pipeline"), (imports, "run"), (gameplay, "ingest")):
            setattr(mod, name, run)
        vod.recover(cfg)
        vod.run_job(cfg, store, vod._claim_next(cfg))
    work.cfg = cfg
    with vod._txn(cfg) as jobs:
        bad = vod.add_job(jobs, kind=kind, url="https://x/bad", platform="youtube", vid="7300000000000000001")
        good = vod.add_job(jobs, kind=kind, url="https://x/good", platform="youtube", vid="7300000000000000002", created=time.time() + 5)
    for end in ("kill", "stop", "late", "kill", "kill"):
        assert vod.get_job(cfg, bad)["status"] != "failed"
        life(work, end)
    vod.recover(cfg)
    j = vod.get_job(cfg, bad)
    assert (j["status"], j["error"]) == ("failed", "This video stopped Clipper three times, so it was left out.")
    assert not (cfg.data_dir / "vods" / bad).exists()
    assert vod._claim_next(cfg) == good, "the next one has its turn"


def test_a_normal_stop_never_counts(cfg):
    from clipper import crash
    with vod._txn(cfg) as jobs:
        jid = vod.add_job(jobs, url="https://x/a", platform="youtube", vid="a")
    for i in range(6):
        with vod._txn(cfg) as jobs:
            jobs[jid].update(status="rendering", owner_pid=2 ** 22 + i)        # a process that is gone
        crash.write_json_atomic(crash._file(cfg), [2 ** 22 + i])
        vod.recover(cfg)
        assert vod.get_job(cfg, jid)["status"] == "queued"


def test_the_memory_limit_counts_although_the_stop_looks_normal(cfg, monkeypatch):
    from clipper import crash
    store, stop = Store(cfg.db_path), threading.Event()
    killed = [crash._before]
    monkeypatch.setattr(crash, "_killed", lambda: killed[0])

    def run(*a):
        killed[0] += 1                      # the service killed our ffmpeg and now asks us to stop
        raise vod.Stopped("stopping")
    monkeypatch.setattr(vod, "_pipeline", run)
    with vod._txn(cfg) as jobs:
        jid = vod.add_job(jobs, url="https://x/a", platform="youtube", vid="a")
    said = []
    for _ in range(3):
        assert vod._claim_next(cfg) == jid
        said.append(vod.run_job(cfg, store, jid, stop)["status"])
    assert said == ["queued", "queued", "failed"]
    crash.note_stop(cfg)
    assert not crash._clean(cfg), "that was no clean stop"


@pytest.mark.parametrize("survived", [True, False])
def test_a_kill_that_the_service_survived_is_forgotten(cfg, monkeypatch, survived):
    from clipper import crash
    killed, stop = [0], threading.Event()
    monkeypatch.setattr(crash, "_before", 0)
    monkeypatch.setattr(crash, "KILL_S", 0.05 if survived else 60, raising=False)
    monkeypatch.setattr(crash, "_killed", lambda: killed[0])
    crash.watch_stop(cfg, stop)
    killed[0] = 1                           # one ffmpeg
    time.sleep(0.5)
    stop.set()
    [t.join(5) for t in threading.enumerate() if t.name == "note-stop"]
    assert crash.out_of_memory() is not survived and bool(crash._clean(cfg)) is survived


def test_a_live_moment_that_kills_clipper_three_times_is_left_out(cfg):
    store, d = Store(cfg.db_path), cfg.data_dir / "waiting"
    d.mkdir()
    for cid in ("a-20261231-000001", "b-20261231-000002"):
        (d / f"{cid}.json").write_text(json.dumps({"ctx": {"spike": {"channel": cid[0]}}, "a_off": 0, "wlen": 30, "wall": time.time(), "key": cid[0], "session": "s", "tries": 0}))
        (d / f"{cid}.ts").write_bytes(b"x")
        os.utime(d / f"{cid}.json", (1, int(cid[-1])))
    made = []

    def work(end):
        cutter.analyse_and_render = (lambda *a, **k: DIE()) if end != "stop" else (lambda *a, **k: (_ for _ in ()).throw(cutter.ShutdownInterrupt("stop")))
        cutter.Cutter(cfg, store, {}, threading.Event(), {}).again()
    work.cfg = cfg
    for end in ("kill", "stop", "late", "kill", "kill"):
        os.utime(d / "a-20261231-000001.json", (1, 1))
        life(work, end)
    real = cutter.analyse_and_render
    cutter.analyse_and_render = lambda c, s, cid, *a, **k: made.append(cid)
    try:
        cutter.Cutter(cfg, store, {}, threading.Event(), {}).again()
    finally:
        cutter.analyse_and_render = real
    assert made == ["b-20261231-000002"] and "three times" in store.get("a-20261231-000001")["error"] and not list(d.glob("a-*"))


def test_a_story_that_kills_clipper_three_times_is_left_out(cfg, monkeypatch):
    store, d, asked = Store(cfg.db_path), cfg.data_dir / "story" / "k" / "s", []
    d.mkdir(parents=True)
    for i in range(12):
        (d / f"w{i}@0.000.ts").write_bytes(b"x")
    monkeypatch.setattr(story, "per_day", lambda c: 3)
    monkeypatch.setattr(story, "left_today", lambda *a: 3)
    monkeypatch.setattr(story, "load_window", lambda *a, **k: {})
    t = [time.time()]

    def fresh():
        for f in d.glob("*.ts"):
            os.utime(f, (t[0], t[0]))

    def work(end):
        story.look = DIE if end != "stop" else lambda *a: os._exit(0)
        story.tick(cfg, store, t[0])
    work.cfg = cfg
    for end in ("kill", "stop", "late", "kill", "kill"):
        life(work, end)
        t[0] += 1801
        fresh()
    monkeypatch.setattr(story, "look", lambda *a: asked.append(1))
    story.tick(cfg, store, t[0])
    assert not asked and len(json.loads((d / "seen.json").read_text())["read"]) == 12
    (d / "new1@0.000.ts").write_bytes(b"x")
    for i in range(12):
        (d / f"n{i}@0.000.ts").write_bytes(b"x")
    t[0] += 1801
    fresh()
    story.tick(cfg, store, t[0])
    assert asked, "what comes later is read again"
