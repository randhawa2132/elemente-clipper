"""Finished videos on the USB drive. The drive is a temp folder; `stick.on` says whether it counts as mounted."""
from __future__ import annotations

import errno
import json
import os
import threading
import time
import urllib.request
from types import SimpleNamespace

import pytest

from clipper import accounts, janitor, posting, storage, watermark, youtube
from clipper.store import ClipKept, Store

DATA = bytes(range(128)) * 80
T0 = 1_800_000_000.0


@pytest.fixture
def stick(cfg, tmp_path, monkeypatch):
    mount = tmp_path / "stick"
    mount.mkdir()
    s = SimpleNamespace(on=True, free=500e9, flag=0, mount=mount, saved=mount / "clipper" / "saved")
    cfg.storage.usb_mount = str(mount)
    monkeypatch.setattr(storage, "_is_mount", lambda fd, m: s.on)
    monkeypatch.setattr(storage.os, "fstatvfs", lambda fd: SimpleNamespace(
        f_bavail=int(s.free), f_frsize=1, f_blocks=int(1e12), f_flag=s.flag))
    return s


@pytest.fixture
def store(cfg):
    return Store(cfg.db_path)


def add(cfg, store, cid="c1", status="uploaded", data=DATA, **kw):
    f = cfg.clips_dir / cid / "clip.mp4"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    (f.parent / "thumb.jpg").write_bytes(b"jpg")
    store.add_clip(cid, "twitch-x", f, f.parent / "thumb.jpg", "Title " + cid, "text", {}, status=status, score=7, **kw)
    return f


def run(cfg, store, *times):
    j = janitor.Janitor(cfg, store, threading.Event())
    for t in times:
        j.sweep(T0 + t)
    return j


def good_copies(cfg, stick, cid="c1"):
    return [p for p in (cfg.clips_dir / cid / "clip.mp4", stick.saved / f"{cid}.mp4") if p.is_file() and p.read_bytes() == DATA]


def test_move_waits_and_keeps_the_original_for_a_minute(cfg, store, stick):
    f = add(cfg, store)
    j = run(cfg, store, 0, 599)
    assert not stick.saved.exists()
    j.sweep(T0 + 601)
    row = store.get("c1")
    assert row["path"] == str(stick.saved / "c1.mp4") and row["video_bytes"] == len(DATA)
    assert f.is_file() and (stick.saved / "c1.mp4").read_bytes() == DATA
    j.sweep(T0 + 650)
    assert f.is_file()
    j.sweep(T0 + 662)
    assert not f.exists() and (f.parent / "thumb.jpg").is_file()
    assert storage.clip_video(cfg, store.get("c1")) == stick.saved / "c1.mp4"
    assert os.listdir(stick.saved) == ["c1.mp4"]


@pytest.mark.parametrize("status,ig,post", [("pending", None, None), ("failed", None, None), ("uploaded", "posting", None),
                                            ("uploaded", None, "posting"), ("rejected", None, "queued")])
def test_clip_in_use_is_never_moved_or_deleted(cfg, store, stick, status, ig, post):
    f = add(cfg, store, status=status)
    if ig:
        store.claim_ig("c1")
    if post:
        (store.claim_post if post == "posting" else store.queue_post)("c1", "yt-b", "youtube", True)
    run(cfg, store, 0, 700, 1400)
    assert f.is_file() and not stick.saved.exists()
    with pytest.raises(ValueError):
        janitor.delete_video(cfg, store, "c1")
    assert not store.set_video("c1", str(f), "")            # the same rule inside the UPDATE itself


@pytest.mark.parametrize("change", ["restore", "post", "delete"])
def test_change_during_the_copy_wins(cfg, store, stick, monkeypatch, change):
    f = add(cfg, store, status="rejected")
    real = storage.put

    def put(*a):
        r = real(*a)
        if change == "restore":
            store.restore("c1")
        elif change == "post":
            store.claim_post("c1", "yt-b", "youtube", True)
        else:
            janitor.delete_video(cfg, store, "c1")
        return r
    monkeypatch.setattr(storage, "put", put)
    run(cfg, store, 0, 700)
    assert os.listdir(stick.saved) == []
    assert f.is_file() == (change != "delete") and store.get("c1")["path"] == ("" if change == "delete" else str(f))


# ---------------------------------------------------------------- crashes: the process really dies at that step
def die_at(fn, where, after):
    """Run fn in a child that is killed before / after the call `where` = (object, name)."""
    pid = os.fork()
    if pid == 0:
        try:
            real = getattr(*where)

            def boom(*a, **k):
                if after:
                    real(*a, **k)
                os._exit(9)
            setattr(*where, boom)
            fn()
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9, "the step was never reached"


STEPS = [((os, "fsync"), False), ((os, "replace"), False), ((os, "replace"), True), ((storage, "put"), True),
         ((Store, "set_video"), False), ((Store, "set_video"), True)]


@pytest.mark.parametrize("where,after", STEPS)
def test_killed_while_moving(cfg, store, stick, where, after):
    f = add(cfg, store)
    die_at(lambda: run(cfg, store, 0, 700), where, after)
    assert f.read_bytes() == DATA and good_copies(cfg, stick)
    assert storage.clip_video(cfg, store.get("c1"))
    run(cfg, store, 1000, 1700, 1800)
    assert not f.exists() and good_copies(cfg, stick) and os.listdir(stick.saved) == ["c1.mp4"]
    assert store.get("c1")["path"] == str(stick.saved / "c1.mp4")


def test_killed_while_writing_leaves_a_part_that_is_cleaned(cfg, store, stick):
    f = add(cfg, store)
    stick.saved.mkdir(parents=True)
    (stick.saved / "c1.mp4.part").write_bytes(DATA[:50])
    (stick.saved / "other.txt").write_text("not ours")
    (stick.saved / "unknown.mp4").write_bytes(b"no row for this")
    store.restore("c1")
    run(cfg, store, 0)
    assert sorted(os.listdir(stick.saved)) == ["other.txt", "unknown.mp4"] and f.is_file()


@pytest.mark.parametrize("where,after,moved", [((Store, "set_video"), True, True), ((Store, "set_video"), True, False),
                                               ((storage, "remove"), True, True)])
def test_killed_while_deleting_never_brings_it_back(cfg, store, stick, where, after, moved):
    f = add(cfg, store)
    if moved:
        run(cfg, store, 0, 700)                              # both copies exist now
    die_at(lambda: janitor.delete_video(cfg, store, "c1"), where, after)
    assert storage.clip_video(cfg, store.get("c1")) is None
    run(cfg, store, 1000)
    assert not f.exists() and not (stick.saved / "c1.mp4").exists()
    assert store.get("c1")["title"] == "Title c1" and (f.parent / "thumb.jpg").is_file()


def test_original_stays_when_the_copy_is_lost_or_short(cfg, store, stick):
    f = add(cfg, store)
    j = run(cfg, store, 0, 700)
    (stick.saved / "c1.mp4").write_bytes(DATA[:10])
    j.sweep(T0 + 800)
    assert f.is_file() and store.get("c1")["path"] == str(f)
    j.sweep(T0 + 1401)
    j.sweep(T0 + 1500)
    assert not f.exists() and good_copies(cfg, stick)


# ---------------------------------------------------------------- the drive
def test_empty_mount_folder_is_never_written(cfg, store, stick):
    f = add(cfg, store)
    stick.on = False
    run(cfg, store, 0, 700, 1400)
    assert f.is_file() and os.listdir(stick.mount) == []
    st = storage.status(cfg)
    assert not st["connected"] and "not connected" in st["why"]


def test_plain_folder_is_not_a_mount(cfg, tmp_path):
    cfg.storage.usb_mount = str(tmp_path)
    assert not storage.status(cfg)["connected"] and storage.names(cfg, "saved") is None
    cfg.storage.usb_mount = str(tmp_path / "missing")
    assert "not connected" in storage.status(cfg)["why"]


def test_no_drive_set_up_keeps_everything(cfg, store):
    f = add(cfg, store)
    run(cfg, store, 0, 700, 9000)
    assert f.is_file() and storage.clip_video(cfg, store.get("c1")) == f
    assert "No USB drive is set up" in storage.status(cfg)["why"]


@pytest.mark.parametrize("free,flag,floor,why", [(49e9, 0, 50, "50 GB"), (4e9, 0, 0, "5 GB"), (500e9, os.ST_RDONLY, 50, "read-only")])
def test_full_or_read_only_drive_keeps_videos_on_the_server(cfg, store, stick, free, flag, floor, why):
    f = add(cfg, store)
    stick.free, stick.flag, cfg.storage.min_free_gb = free, flag, floor
    run(cfg, store, 0, 700)
    st = storage.status(cfg)
    assert f.is_file() and not stick.saved.exists()
    assert st["connected"] and not st["can_save"] and why in st["why"]


def test_write_error_is_shown_and_retried(cfg, store, stick, monkeypatch):
    f = add(cfg, store)
    real = os.fsync
    monkeypatch.setattr(storage.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(errno.EIO, "Input/output error")))
    j = run(cfg, store, 0, 700)
    assert f.is_file() and os.listdir(stick.saved) == [] and store.get("c1")["path"] == str(f)
    assert "Input/output error" in storage.status(cfg)["why"]
    monkeypatch.setattr(storage.os, "fsync", real)
    j.sweep(T0 + 1400)
    assert good_copies(cfg, stick) and storage.status(cfg)["why"] == ""


def test_unplugged_after_the_move_uses_the_server_copy_then_says_so(cfg, store, stick):
    f = add(cfg, store)
    j = run(cfg, store, 0, 700)
    stick.on = False
    j.sweep(T0 + 5000)
    row = store.get("c1")
    assert f.is_file() and storage.clip_video(cfg, row) == f and storage.video_state(cfg, row, None) == "server"
    stick.on = True
    run(cfg, store, 6000, 6700)
    stick.on = False
    assert storage.clip_video(cfg, row) is None and storage.video_state(cfg, row, None) == "usb_missing"
    assert storage.video_state(cfg, row, set()) == "lost"
    cfg.storage.usb_mount = ""
    assert storage.video_state(cfg, row, None) == "usb_missing"      # not "deleted"


# ---------------------------------------------------------------- names, links, paths
@pytest.mark.parametrize("name", ["../x.mp4", "a/b.mp4", "/etc/x.mp4", "x.txt", ".mp4", "", "x.mp4\n", "-x.mp4"])
def test_bad_names_are_refused(cfg, stick, name):
    (stick.mount / "x.mp4").write_bytes(b"camera")
    for call in (lambda: storage.remove(cfg, "saved", name), lambda: storage.put(cfg, stick.mount / "x.mp4", "saved", name)):
        with pytest.raises(ValueError):
            call()
    with pytest.raises(ValueError):
        storage.remove(cfg, "../saved", "x.mp4")
    assert (stick.mount / "x.mp4").is_file()


def test_links_are_not_followed(cfg, store, stick, tmp_path):
    other = tmp_path / "camera"
    other.mkdir()
    (other / "c1.mp4").write_bytes(b"camera")
    (stick.mount / "clipper").mkdir()
    stick.saved.symlink_to(other)
    f = add(cfg, store)
    run(cfg, store, 0, 700)
    assert f.is_file() and (other / "c1.mp4").read_bytes() == b"camera"
    with pytest.raises(OSError):
        storage.remove(cfg, "saved", "c1.mp4")
    stick.saved.unlink()
    stick.saved.mkdir()
    (stick.saved / "c1.mp4").symlink_to(other / "c1.mp4")
    store._run("UPDATE clips SET path=? WHERE id='c1'", (str(stick.saved / "c1.mp4"),))
    f.unlink()
    assert storage.clip_video(cfg, store.get("c1")) is None


def test_stored_path_cannot_point_elsewhere(cfg, store, tmp_path):
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"s")
    assert storage.clip_video(cfg, {"id": "c1", "path": str(secret)}) is None
    for cid in ("..", "../data", "", ".", str(tmp_path)):
        assert storage.server_file(cfg, cid) is None


# ---------------------------------------------------------------- posting and copies
def test_restored_clip_posts_from_the_drive(cfg, store, stick, monkeypatch):
    f = add(cfg, store, status="rejected", ai_json=json.dumps({"source": "ai"}))
    run(cfg, store, 0, 700, 800)
    assert not f.exists() and store.restore("c1")
    acct = {"id": "yt-a", "platform": "youtube", "enabled": True, **accounts._defaults(cfg, "youtube")}
    clip = store.get("c1")
    ok, why = posting.eligible(cfg, acct, clip, store)
    assert ok, why
    sent = []
    monkeypatch.setattr(youtube, "upload_to", lambda c, a, clip: sent.append(clip["path"]) or ("v", "u"))
    stick.on = False
    assert posting.eligible(cfg, acct, clip, store) == (False, storage.NOT_CONNECTED)
    with pytest.raises(storage.Unavailable, match="not connected"):
        posting.post_one(cfg, store, acct, clip)
    assert store.get_post("c1", "yt-a") is None and not sent      # automatic: not marked as failed
    stick.on = True
    posting.post_one(cfg, store, acct, clip)
    assert sent == [str(stick.saved / "c1.mp4")]


def test_watermark_copy_stays_on_the_server(cfg, store, stick, monkeypatch):
    add(cfg, store)
    run(cfg, store, 0, 700, 800)
    cfg.watermark.enabled, cfg.watermark.text = True, "@me"
    monkeypatch.setattr(watermark, "apply", lambda cfg, src, text, out, centre: out)
    out = watermark.path_for(cfg, dict(store.get("c1")), None)
    assert out.parent == cfg.clips_dir / "c1" / "wm"


def test_watermark_copies_go_after_ten_minutes_even_without_a_drive(cfg, store):
    f = add(cfg, store)
    wm = f.parent / "wm"
    wm.mkdir()
    for n, age in (("old.mp4", 5000), ("new.part.mp4", 5)):
        (wm / n).write_bytes(b"w")
        os.utime(wm / n, (T0 + 700 - age,) * 2)
    run(cfg, store, 0, 700)
    assert os.listdir(wm) == ["new.part.mp4"] and f.is_file()


# ---------------------------------------------------------------- the page
def test_saved_list_and_delete(cfg, api, stick):
    store = api.srv.store
    add(cfg, store, "c1")
    add(cfg, store, "c2", status="rejected")
    add(cfg, store, "c3", status="pending")
    run(cfg, store, 0, 700, 800)
    add(cfg, store, "c4", status="rejected")
    d = json.loads(api.get("/api/saved")[1])
    assert {c["id"]: c["video_state"] for c in d["clips"]} == {"c1": "usb", "c2": "usb", "c4": "server"}
    assert d["total_bytes"] == 3 * len(DATA) and d["storage"]["can_save"] and d["counts"]["saved"] == 3
    assert api.get("/media/c1/clip.mp4")[0] == 200
    code, body = api.post("/api/saved/delete", {"ids": ["c1", "c3", "c4", "nope", "c1"]})
    d = json.loads(body)
    assert code == 200 and d["deleted"] == ["c1", "c4"] and [x["id"] for x in d["failed"]] == ["c3", "nope"]
    assert d["freed"] == 2 * len(DATA) and os.listdir(stick.saved) == ["c2.mp4"]
    row = next(c for c in json.loads(api.get("/api/clips?status=uploaded")[1])["clips"] if c["id"] == "c1")
    assert row["video_state"] == "deleted" and not row["has_video"] and row["title"] == "Title c1"
    assert api.get("/media/c1/clip.mp4") == (404, '{"ok": false, "error": "This video was deleted."}')
    assert api.get("/media/c1/thumb.jpg")[0] == 200
    assert api.post("/api/clips/c4/restore")[0] == 409
    assert api.post("/api/clips/c2/restore")[0] == 200


@pytest.mark.parametrize("ids", [None, [], "c1", [1], ["../c1"], ["c1/../c2"], ["/etc/passwd"], ["c"] * 501])
def test_delete_refuses_bad_input(api, stick, ids):
    assert api.post("/api/saved/delete", {"ids": ids})[0] == 400


def test_drive_missing_or_refusing_keeps_the_row(cfg, api, stick, monkeypatch):
    store = api.srv.store
    add(cfg, store)
    run(cfg, store, 0, 700, 800)
    before = store.get("c1")
    stick.on = False
    d = json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])
    assert not d["deleted"] and "not connected" in d["failed"][0]["reason"] and store.get("c1") == before
    assert "not connected" in api.get("/media/c1/clip.mp4")[1]
    assert json.loads(api.get("/api/saved")[1])["clips"][0]["video_state"] == "usb_missing"
    stick.on = True

    def refuse(*a, **k):
        raise OSError(errno.EROFS, "Read-only file system")
    monkeypatch.setattr(storage, "remove", refuse)
    d = json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])
    assert "Read-only file system" in d["failed"][0]["reason"] and store.get("c1") == before
    assert (stick.saved / "c1.mp4").is_file()


def test_video_being_watched_is_not_deleted(cfg, api, stick, monkeypatch):
    from clipper import review
    monkeypatch.setattr(review, "DELETE_WAIT_S", 0.3)
    store = api.srv.store
    big = DATA * 3000                                        # more than the socket buffers hold, so the player keeps reading
    add(cfg, store, data=big)
    run(cfg, store, 0, 700, 800)
    req = urllib.request.Request(api.base + "/media/c1/clip.mp4", headers={"Cookie": f"clipper_ui={api.srv.ui_key}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        got = r.read(1000)
        d = json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])
        assert "being watched" in d["failed"][0]["reason"] and (stick.saved / "c1.mp4").is_file()
        assert got + r.read() == big
    time.sleep(0.1)
    assert json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])["deleted"] == ["c1"]


def test_two_processes_can_add_the_new_columns(cfg, tmp_path):
    import sqlite3
    p = tmp_path / "old.sqlite"
    with sqlite3.connect(p) as c:
        c.execute("CREATE TABLE clips(id TEXT PRIMARY KEY, channel TEXT, created_wall REAL, path TEXT, thumb TEXT, title TEXT, "
                  "description TEXT, status TEXT, spike_json TEXT, video_id TEXT, url TEXT, uploaded_wall REAL, error TEXT)")
    errs = []
    ts = [threading.Thread(target=lambda: errs.extend(_open(p))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs and "video_bytes" in {r["name"] for r in Store(p)._run("PRAGMA table_info(clips)", (), "all")}


def _open(p):
    try:
        Store(p)
        return []
    except Exception as e:  # noqa: BLE001
        return [e]


# ---------------------------------------------------------------- the same clip made again
def age(f, seconds, now=T0):
    os.utime(f, (now - seconds,) * 2)


def test_deleted_clip_that_is_rendered_again_keeps_the_new_file(cfg, store, stick):
    f = add(cfg, store, status="rejected")
    janitor.delete_video(cfg, store, "c1")
    f.write_bytes(b"half a video")
    age(f, 30)
    run(cfg, store, 0)
    assert f.is_file()
    age(f, 5000)
    (f.parent / "work").mkdir()                        # a long render: the file is old, the work folder is there
    age(f.parent / "work", 3000)
    run(cfg, store, 0, 700)
    assert f.is_file()
    age(f.parent / "work", 90_000)                     # left behind by a crash
    run(cfg, store, 0)
    assert not f.exists()


def test_rendered_again_never_replaces_the_saved_video(cfg, store, stick):
    f = add(cfg, store)
    run(cfg, store, 0, 700, 800)
    f.write_bytes(b"other cut")
    age(f, 30, T0 + 9000)
    j = run(cfg, store, 9000, 9001)
    assert f.is_file() and good_copies(cfg, stick) and store.get("c1")["path"] == str(stick.saved / "c1.mp4")
    j.sweep(T0 + 11_000)
    assert not f.exists() and good_copies(cfg, stick)  # nobody's file: the row belongs to the saved video


def test_video_being_made_is_not_moved_or_deleted(cfg, store, stick):
    f = add(cfg, store, status="rejected")
    (f.parent / "work").mkdir()
    age(f.parent / "work", 60, T0 + 700)
    run(cfg, store, 0, 700)
    assert not stick.saved.exists()
    os.utime(f.parent / "work")
    with pytest.raises(ValueError, match="being made"):
        janitor.delete_video(cfg, store, "c1")
    assert f.is_file()


@pytest.mark.parametrize("kind", ["posted", "saved", "restored", "queued", "waiting"])
def test_add_clip_never_replaces_a_posted_or_saved_row(cfg, store, stick, kind):
    f = add(cfg, store, status={"posted": "uploaded", "waiting": "pending"}.get(kind, "rejected"))
    if kind == "posted":
        store.mark_uploaded("c1", "vid", "https://youtu.be/vid")
    if kind in ("saved", "restored"):
        run(cfg, store, 0, 700, 800)
    if kind == "restored":
        store.restore("c1")
    if kind == "queued":
        store.queue_post("c1", "yt-a", "youtube")
    before = store.get("c1")
    with pytest.raises(ClipKept):                      # "waiting": a video on the server, replaced by a row without one
        store.add_clip("c1", "k", "" if kind == "waiting" else f, "", "again", "d", {}, status="skipped")
    assert store.kept("c1") == (kind != "waiting") and store.get("c1") == before


def test_add_clip_still_replaces_other_rows(cfg, store):
    f = add(cfg, store, status="rejected", error="score 4 < min_score 5: dull")      # by the judge; what the user decides: test_pace.py
    store.add_clip("c1", "k", f, "", "again", "d", {}, status="pending")
    assert store.get("c1")["title"] == "again"


# ---------------------------------------------------------------- a drive that hangs
@pytest.fixture
def hang(monkeypatch):
    """Every look at the drive blocks until the test ends."""
    go, calls = threading.Event(), []

    def stuck(fd, m):
        calls.append(1)
        go.wait(20)
        return True
    monkeypatch.setattr(storage, "WAIT_S", 0.3)

    def start():
        monkeypatch.setattr(storage, "_is_mount", stuck)
        return calls
    yield start
    go.set()
    end = time.time() + 5
    while storage._since and time.time() < end:
        time.sleep(0.01)


def test_hanging_drive_does_not_freeze_the_page_or_pile_up_threads(cfg, api, stick, hang):
    store = api.srv.store
    add(cfg, store)
    run(cfg, store, 0, 700, 800)
    calls = hang()
    t = time.time()
    for path in ["/api/clips?status=pending", "/api/clips?status=uploaded", "/api/saved"] * 3:
        assert api.get(path)[0] == 200
    d = json.loads(api.get("/api/saved")[1])
    assert api.get("/media/c1/clip.mp4")[0] == 404
    assert json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])["failed"]
    assert time.time() - t < 3 and len(calls) == 1
    assert d["clips"][0]["video_state"] == "usb_missing" and "does not answer" in d["storage"]["why"]
    assert not d["storage"]["connected"]


def test_hanging_drive_does_not_stop_a_posting_worker(cfg, store, stick, hang):
    add(cfg, store, status="rejected", ai_json=json.dumps({"source": "ai"}))
    run(cfg, store, 0, 700, 800)
    store.restore("c1")
    acct = {"id": "yt-a", "platform": "youtube", "enabled": True, **accounts._defaults(cfg, "youtube")}
    calls = hang()
    t = time.time()
    assert not posting.eligible(cfg, acct, store.get("c1"), store)[0]
    with pytest.raises(storage.Unavailable):
        posting.post_one(cfg, store, acct, store.get("c1"))
    assert time.time() - t < 2 and len(calls) == 1


def test_drive_works_again_after_a_hang(cfg, stick, monkeypatch):
    monkeypatch.setattr(storage, "WAIT_S", 0.1)
    go = threading.Event()
    monkeypatch.setattr(storage, "_is_mount", lambda fd, m: go.wait(10))
    assert not storage.status(cfg)["connected"]
    go.set()
    time.sleep(0.2)
    assert storage.status(cfg)["connected"]


# ---------------------------------------------------------------- telling the user
@pytest.fixture
def notices(monkeypatch):
    out = []
    monkeypatch.setattr(janitor.notify, "send", lambda cfg, ev, title, msg, **k: out.append((title, msg)))
    return out


@pytest.mark.parametrize("why", ["unset", "missing", "full"])
def test_one_notice_a_day_while_videos_wait(cfg, store, stick, notices, why):
    if why == "unset":
        cfg.storage.usb_mount = ""
    stick.on, stick.free = why != "missing", 1e9 if why == "full" else 500e9
    j = run(cfg, store, 0)
    j.report(T0)
    assert not notices                                 # nothing waits
    add(cfg, store)
    j.report(T0 + 60)
    j.report(T0 + 3600)
    janitor.Janitor(cfg, store, threading.Event()).report(T0 + 80_000)      # also after a restart
    assert len(notices) == 1 and "1 finished video" in notices[0][1]
    j.report(T0 + 60 + 86_401)
    assert len(notices) == 2


def test_no_notice_when_the_drive_works_but_one_when_a_copy_hangs(cfg, store, stick, notices):
    add(cfg, store)
    j = run(cfg, store, 0)
    j.report(T0)
    assert not notices
    j.sweeping = T0
    j.report(T0 + 3700)
    assert len(notices) == 1


# ---------------------------------------------------------------- posts that were queued by hand
def test_queued_post_waits_for_the_drive_but_a_click_fails(cfg, store, stick, monkeypatch, notices):
    add(cfg, store, status="rejected")
    run(cfg, store, 0, 700, 800)
    acct = {"id": "yt-a", "name": "A", "platform": "youtube", "enabled": True, "mode": "manual", **accounts._defaults(cfg, "youtube")}
    monkeypatch.setattr(accounts, "get", lambda c, i: acct)
    monkeypatch.setattr(accounts, "state", lambda *a: "connected")
    sent, tries = [], []
    monkeypatch.setattr(youtube, "upload_to", lambda c, a, clip: sent.append(clip["id"]) or ("v", "u"))
    real = posting.post_one
    monkeypatch.setattr(posting, "post_one", lambda *a, **k: tries.append(1) or real(*a, **k))
    w = posting.AccountWorker(cfg, store, "yt-a")
    stick.on = False
    store.queue_post("c1", "yt-a", "youtube")
    now = time.time()
    w.tick(now)
    w.tick(now + 15)
    assert store.get_post("c1", "yt-a")["status"] == "queued" and len(tries) == 1 and not notices
    stick.on = True
    w.tick(now + posting.FAIL_BACKOFF_S + 30)
    assert sent == ["c1"] and store.get_post("c1", "yt-a")["status"] == "posted"
    stick.on = False
    store.claim_post("c1", "yt-b", "youtube", True)
    posting._run_claimed(cfg, store, dict(acct, id="yt-b"), "c1")
    p = store.get_post("c1", "yt-b")
    assert p["status"] == "failed" and "not connected" in p["error"]


def test_free_space_alone_never_redraws_the_saved_list():
    from clipper import review
    sig = next(x for x in review.PAGE.splitlines() if "const sig=" in x)
    assert "sigOf(d.clips)" in sig and "storage" not in sig
    assert 'if(!force&&sig===lastSig){if(cur==="saved")savedBar(svVisible,svFiltered);return}' in review.PAGE


# ---------------------------------------------------------------- damaged copies, another drive, real space
def test_damaged_copy_is_never_used_while_the_server_copy_is_good(cfg, store, stick, monkeypatch):
    f = add(cfg, store, status="rejected")
    run(cfg, store, 0, 700)
    (stick.saved / "c1.mp4").write_bytes(DATA[:10])
    assert storage.clip_video(cfg, store.get("c1")) == f
    sent = []
    monkeypatch.setattr(youtube, "upload_to", lambda c, a, clip: sent.append(clip["path"]) or ("v", "u"))
    acct = {"id": "yt-a", "platform": "youtube", "enabled": True}
    f.unlink()                                         # no good copy left
    with pytest.raises(posting.PostError, match="damaged"):
        posting.post_one(cfg, store, acct, store.get("c1"), manual=True)
    assert not sent


def test_copy_with_other_bytes_is_noticed_before_the_original_goes(cfg, store, stick):
    f = add(cfg, store)
    j = run(cfg, store, 0, 700)
    (stick.saved / "c1.mp4").write_bytes(b"\0" * len(DATA))
    assert storage.clip_video(cfg, store.get("c1")) == f
    j.sweep(T0 + 800)
    assert f.read_bytes() == DATA and store.get("c1")["path"] == str(f) and "damaged" in storage.status(cfg)["why"]
    for t in (1401, 1500):
        j.sweep(T0 + t)
    assert not f.exists() and good_copies(cfg, stick) and storage.status(cfg)["why"] == ""


def test_unreadable_copy_keeps_the_original(cfg, store, stick, monkeypatch):
    f = add(cfg, store)
    j = run(cfg, store, 0, 700)

    def eio(*a):
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(storage, "same", eio)
    j.sweep(T0 + 800)
    assert f.is_file() and store.get("c1")["path"] == str(f) and "Input/output error" in storage.status(cfg)["why"]


def test_nothing_is_deleted_while_another_drive_is_connected(cfg, api, stick):
    store = api.srv.store
    add(cfg, store)
    run(cfg, store, 0, 700, 800)
    stick.saved.rename(stick.mount / "clipper" / "away")
    stick.saved.mkdir()
    before = store.get("c1")
    d = json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])
    assert not d["deleted"] and d["freed"] == 0 and "not on the USB drive" in d["failed"][0]["reason"]
    assert store.get("c1") == before
    assert json.loads(api.get("/api/saved")[1])["clips"][0]["video_state"] == "lost"


def test_sizes_are_the_space_really_used(cfg, api, stick, monkeypatch):
    store, cluster = api.srv.store, 32 << 20
    monkeypatch.setattr(storage.os, "fstatvfs", lambda fd: SimpleNamespace(
        f_bavail=10_000, f_frsize=cluster, f_blocks=20_000, f_flag=0))
    add(cfg, store)
    add(cfg, store, "c2")
    run(cfg, store, 0, 700, 800)
    d = json.loads(api.get("/api/saved")[1])
    assert [c["video_bytes"] for c in d["clips"]] == [cluster] * 2 and d["total_bytes"] == 2 * cluster
    assert json.loads(api.post("/api/saved/delete", {"ids": ["c1"]})[1])["freed"] == cluster
    assert store.get("c2")["video_bytes"] == len(DATA)      # the row keeps the exact size for the check
