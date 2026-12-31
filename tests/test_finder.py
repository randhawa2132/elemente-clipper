"""The gameplay finder with a fake YouTube, a fake downloader and a fake clock. The drive is a temp folder."""
from __future__ import annotations

import json
import os
import random
import threading
import time
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from clipper import ai, cutter, finder, gameplay, senses, stock, trends, vod
from clipper.store import Store
from test_gameplay import CC, fill, stick, store, url      # noqa: F401  (fixtures)

DAY, HOUR = 86400.0, 3600.0
SILENT, NOBODY = [{"speech": 0.0, "music": 0.0}], [{"faces_n": 0, "faces": []}]
MON = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc).timestamp()       # a Monday, noon


def video(vid="v" * 11, title="Subway Surfers gameplay no commentary", secs=95, w=720, h=1280, chan="UC" + "a" * 22, **kw):
    v = {"id": vid, "snippet": {"title": title, "channelId": chan, "channelTitle": "Maker " + chan[2:6], "description": "", "liveBroadcastContent": "none"},
         "contentDetails": {"duration": f"PT{secs}S"}, "status": {"license": "creativeCommon", "privacyStatus": "public", "uploadStatus": "processed"},
         "player": {"embedWidth": str(w), "embedHeight": str(h)}}
    for k, x in kw.items():
        a, b = k.split("__")
        v[a][b] = x
    return v


def channel(cid="UC" + "a" * 22, videos=80, born="2020-01-01T00:00:00Z", handle="@maker"):
    return {"id": cid, "snippet": {"publishedAt": born, "customUrl": handle}, "statistics": {"videoCount": str(videos)}}


@pytest.fixture
def world(cfg, store, stick, monkeypatch):      # noqa: F811
    """YouTube, the downloader and the clock. w.videos: what a search finds, by its words."""
    w = SimpleNamespace(now=MON, cfg=cfg, store=store, stick=stick, down=False, videos=lambda q, length: [], chans={}, asked=[], got=[], loaded=[], looked=[], sees={}, pages=[], uploads={}, menus={}, parts=[], music=set(), pieces={}, bad={}, broken=set(), stop=threading.Event())
    monkeypatch.setattr(time, "time", lambda: w.now)
    monkeypatch.setattr(os, "fsync", lambda fd: None)     # weeks of small files would take minutes
    real = Store._conn

    def conn(self):
        c = real(self)
        c.execute("PRAGMA synchronous=OFF")
        c.execute("PRAGMA journal_mode=MEMORY")
        return c
    monkeypatch.setattr(Store, "_conn", conn)
    monkeypatch.setattr(trends, "_today", lambda: datetime.fromtimestamp(w.now, timezone.utc).strftime("%Y-%m-%d"))
    monkeypatch.setattr(trends, "api_key", lambda c: "k" * 30)
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(ai, "status", lambda c: {"ready": True})
    monkeypatch.setattr(finder, "_next", 0.0)
    monkeypatch.setattr(stock, "commons", lambda words, after="": ([], ""))        # tests/test_stock.py has a library of its own
    known = {}
    w.size = lambda v: v.get("size") or ((1920, 1080) if int(v["player"]["embedWidth"]) >= int(v["player"]["embedHeight"]) else (720, 1280))

    def api(key, endpoint, params):
        if w.down:
            raise trends.ApiError("URLError: no internet")
        if endpoint == "search":
            assert params["videoLicense"] == "creativeCommon"
            w.asked.append((w.now, params["q"]))
            hits = w.videos(params["q"], params["videoDuration"])
            known.update({v["id"]: v for v in hits})
            return {"items": [{"id": {"videoId": v["id"]}} for v in hits]}
        if endpoint == "playlistItems":
            w.pages.append((params["playlistId"], params.get("pageToken")))
            vs = w.uploads.get(params["playlistId"], [])
            at = int(params.get("pageToken") or 0)
            known.update({v["id"]: v for v in vs})
            return {"items": [{"contentDetails": {"videoId": v["id"]}} for v in vs[at:at + 50]], **({"nextPageToken": str(at + 50)} if len(vs) > at + 50 else {})}
        ids = params["id"].split(",")
        assert len(ids) <= 50
        return {"items": [known[i] for i in ids] if endpoint == "videos" else [w.chans.get(i) or channel(i) for i in ids]}
    monkeypatch.setattr(trends, "_api", api)

    def look_up(vid):
        if w.down:
            raise gameplay.TryLater("The server could not reach YouTube.")
        w.got.append(vid)
        v = known[vid]
        sec = trends.parse_iso_duration(v["contentDetails"]["duration"])
        cc = v["status"].get("page", True)
        return {"title": v["snippet"]["title"], "channel": v["snippet"]["channelTitle"], "channel_id": v["snippet"]["channelId"], "duration": sec, "bytes": 1,
                "size": w.size(v), "license": CC if cc else "Standard YouTube licence", "cc": cc}
    monkeypatch.setattr(gameplay, "look_up", look_up)

    def download(c, ctl, vid, meta, work):
        ctl.check()
        if vid in w.broken:
            raise gameplay.TryLater("The download failed.")
        w.loaded.append(vid)
        w.parts.append(meta.get("part"))
        (work / "src.mp4").write_text(json.dumps([meta["part"][1] * 30 + 5 if meta.get("part") else meta["duration"], *meta["size"]]))
        return work / "src.mp4"
    monkeypatch.setattr(gameplay, "_download", download)
    monkeypatch.setattr(cutter, "probe", lambda f: (lambda d, x, y: {"streams": [{"codec_type": "video", "width": x, "height": y, "duration": d}], "format": {}})(*json.loads(f.read_text())))
    monkeypatch.setattr(gameplay, "_cut", lambda c, ctl, src, n, h, a, out, *k: bool(out.write_bytes(b"x")))
    monkeypatch.setattr(gameplay, "_picture", lambda *a: None)
    monkeypatch.setattr(gameplay, "_panels", lambda *a: [])
    monkeypatch.setattr(gameplay, "_stills", lambda f: [])

    def inspect(c, src, size, dur, cat, work, alive=None, start=0.0, about="", free=False, known=False):
        w.looked.append((start, dur))
        if why := w.bad.get(work.name and w.got[-1]):
            raise finder.Skip(why)
        return w.sees.get(w.got[-1], ""), w.menus.get(w.got[-1], set()), w.got[-1] in w.music, {"pieces": w.pieces.get(w.got[-1], [])}
    monkeypatch.setattr(finder, "inspect", inspect)

    def tick(limit=600):
        """What the queue worker does until nothing is left to do right now."""
        for _ in range(limit):
            jid = vod._claim_next(cfg)
            if jid:
                vod.run_job(cfg, w.store, jid, w.stop)
            elif not finder.step(cfg, w.store, w.now) and not vod._claim_next_peek(cfg):
                return
        raise AssertionError("the finder does not come to an end")
    monkeypatch.setattr(vod, "_claim_next_peek", lambda c: any(j["status"] == "queued" for j in vod.list_jobs(c, None)), raising=False)
    w.tick = tick
    w.view = lambda: finder.view(cfg, w.store, gameplay.view(cfg, w.store))
    w.states = lambda: {r["id"]: r["state"] for r in w.store._run("SELECT id, state FROM gameplay_found", (), "all")}
    w.reasons = lambda: {r["id"]: r["reason"] for r in w.store._run("SELECT id, reason FROM gameplay_found", (), "all")}
    return w


def look_at(*a, **k):
    return finder.inspect(*a, about="A title\nThis is free to use for everybody.", **k)[:3]


@pytest.fixture(autouse=True)
def _made_up_pictures(monkeypatch):
    real, dark = finder._sheet, finder._dark
    monkeypatch.setattr(finder, "_dark", lambda files: files[0].stat().st_size > 10 and dark(files))
    monkeypatch.setattr(finder, "_sheet", lambda files, each, out: real(files, each, out) if files[0].stat().st_size > 10 else out.write_bytes(b"jpg"))


def ask(w):
    finder.act(w.cfg, w.store, {"action": "now"})
    w.tick()


def one(w, *vids):
    w.videos = lambda q, length: list(vids) if q.startswith(finder.WORDS["subway"]) else []


# ------------------------------------------------------------------------------ which results are used
NEW = "2026-08-01T00:00:00Z"


@pytest.mark.parametrize("v,c,why", [
    (video(), channel(), ""),
    (video(status__license="youtube"), channel(), "not Creative Commons"),
    (video(status__license=None), channel(), "not Creative Commons"),
    (video(w=1280, h=720), channel(), ""), (video(w=720, h=720), channel(), ""),
    (video(secs=29), channel(), "too short or too long"), (video(secs=30), channel(), ""), (video(secs=7201), channel(), "too short or too long"),
    (video(snippet__liveBroadcastContent="live"), channel(), "live stream"),
    (video(status__privacyStatus="unlisted"), channel(), "not open to everyone"),
    (video(contentDetails__regionRestriction={"blocked": ["US"]}), channel(), "not open to everyone"),
    (video(contentDetails__contentRating={"ytRating": "ytAgeRestricted"}), channel(), "not open to everyone"),
    (video(), None, "owner unknown"), (video(snippet__channelTitle=""), channel(), "owner unknown"),
    (video(contentDetails__licensedContent=True), channel(), "maybe not the owner's"),
    (video(title="Subway Surfers compilation"), channel(), "maybe not the owner's"),
    (video(snippet__description="Credits to the owner"), channel(), "maybe not the owner's"),
    (video(snippet__description="I do not own this video"), channel(), "maybe not the owner's"),
    (video(title="Subway Surfers by @other"), channel(), "maybe not the owner's"),
    (video(title="Subway Surfers @Maker"), channel(), ""),
    (video(title="Subway Surfers no copyright gameplay"), channel(), ""),                                          # honest makers write this too
    (video(title="Subway Surfers no copyright gameplay"), channel(born=NEW), "maybe not the owner's"),
    (video(title="Subway Surfers free to use", snippet__description="follow @someone"), channel(), "maybe not the owner's"),
    (video(), channel(videos=4), "channel too new"), (video(), channel(born="2026-12-20T00:00:00Z"), "channel too new"),
    (video(title="Subway Surfers with commentary"), channel(), "someone talks"), (video(title="Subway Surfers live stream"), channel(), "someone talks"),
    (video(title="My cat in the garden"), channel(), "something else"), (video(title="Cat", snippet__tags=["subway surfers"]), channel(), "")])
def test_judge(v, c, why):
    assert finder.judge(v, c, "subway", finder.WORDS["subway"] + " vertical", MON) == why


@pytest.mark.parametrize("cat,title,why", [("asmr", "Soap cutting ASMR", ""), ("roblox", "Roblox obby", ""), ("subway", "Subway Surfers", ""), ("gta", "GTA 5 drive", "")])
def test_wide_results_for_every_kind(cat, title, why):
    assert finder.judge(video(title=title, w=1280, h=720), channel(), cat, finder.WORDS[cat], MON) == why


def test_own_search_words_count_as_the_topic():
    v = video(title="Blox fruits grinding")
    assert finder.judge(v, channel(), "roblox", "blox fruits", MON) == "" and finder.judge(v, channel(), "roblox", finder.WORDS["roblox"], MON) == "something else"


def test_the_same_video_on_two_channels_is_not_used(world):
    title = "Subway Surfers night run"
    one(world, video("a" * 11, title), video("b" * 11, title + " #shorts", chan="UC" + "b" * 22), video("c" * 11, "Subway Surfers day run", chan="UC" + "c" * 22))
    ask(world)
    assert world.states() == {"a" * 11: "skipped", "b" * 11: "skipped", "c" * 11: "used"}


# ------------------------------------------------------------------------------ a run
def test_a_run_from_the_search_to_the_page(world):
    one(world, video("a" * 11, secs=95), video("b" * 11, "Subway Surfers two", secs=600), {**video("c" * 11, "Subway Surfers small", w=1280, h=720), "size": (1280, 720)}, video("d" * 11, "Subway Surfers voice", secs=40),
        video("e" * 11, "Subway Surfers page says no", secs=41, status__page=False))
    world.bad["d" * 11] = "someone talks"
    ask(world)
    d = world.view()
    f = d["finder"]
    assert {s["id"]: len(s["pieces"]) for s in d["sources"]} == {"a" * 11: 3, "b" * 11: 18}           # without the first and last 30 s
    assert [p["n"] for p in next(s for s in d["sources"] if s["id"] == "b" * 11)["pieces"]] == list(range(1, 19))
    assert sorted((a["title"], a["channel"], a["pieces"]) for a in f["added"]) == [("Subway Surfers gameplay no commentary", "Maker aaaa", 3), ("Subway Surfers two", "Maker aaaa", 18)]
    assert {x["reason"]: x["n"] for x in f["skipped"]} == {"not sharp enough": 1, "someone talks": 1, "not Creative Commons": 1}
    assert not f["busy"] and f["why"] == "No more suitable videos were found." and d["jobs"] == [] and vod.list_jobs(world.cfg, None) == []
    assert len(world.asked) == 7 and trends._quota(world.cfg)["by"]["gameplay"]["used"] <= 1500
    p = gameplay.pick(world.store, 1)
    assert gameplay.credits(json.dumps(gameplay.settle(world.store, p, "", "split", ""))).endswith("(CC BY, cropped)")


def test_starts_by_itself_every_day_and_only_at_its_hour(world):
    one(world, video())
    starts = []
    for h in range(0, 24 * 14, 3):
        world.now = MON + h * HOUR
        n = len(world.asked)
        world.tick()
        if len(world.asked) > n:
            starts.append(datetime.fromtimestamp(world.now).strftime("%a %H"))
        world.videos = lambda q, length, h=h: [video(f"{h:05d}{abs(hash(q + length)) % 10**6:06d}", f"Subway Surfers {h} {q} {length}", chan=f"UC{h:022d}")] if "subway" in q else []
    assert starts == [f"{d} 21" for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")] * 2


def test_a_missed_hour_waits_for_the_next_night(world):
    world.tick()
    world.now = MON + 9 * HOUR + 20 * HOUR          # the server was off from Monday 21:00 to Tuesday 17:00
    world.tick()
    assert not world.asked and world.view()["finder"]["next"] == MON + 33 * HOUR


def test_switched_off_does_nothing_but_the_button_works(world):
    world.cfg.gameplay.auto_find = False
    one(world, video())
    for h in range(0, 24 * 8, 3):
        world.now = MON + h * HOUR
        world.tick()
    assert not world.asked and not world.view()["finder"]["on"]
    ask(world)
    assert world.view()["left"] == 3


def test_switched_off_in_the_middle_ends_the_run(world):
    world.now = MON + 9 * HOUR
    finder._put(world.cfg, plan="daily 21:00", next=world.now)
    one(world, video())
    for _ in range(4):
        finder.step(world.cfg, world.store, world.now)
    world.cfg.gameplay.auto_find = False
    world.tick()
    assert world.view()["finder"]["why"] == "Stopped." and not world.got


def test_stop_button(world):
    one(world, video(), video("b" * 11, "Subway Surfers b"))
    finder.act(world.cfg, world.store, {"action": "now"})
    while not vod.list_jobs(world.cfg, "gameplay"):
        finder.step(world.cfg, world.store, world.now)
    finder.act(world.cfg, world.store, {"action": "stop"})
    world.tick()
    assert not world.got and set(world.states().values()) == {"found"} and not world.view()["finder"]["busy"]


def test_a_full_library_is_not_filled_up(world):
    fill(world.cfg, world.store, world.stick, mine=("gta", 120), run=("subway", 50), calm=("asmr", 25))
    ask(world)
    assert not world.asked and "enough gameplay" in world.view()["finder"]["why"]


def _slime_and_games(w, games):
    slime = [video(f"s{i:010d}", f"Slime ASMR {i}", secs=360, chan=f"UCs{i:021d}") for i in range(9)]
    w.videos = lambda q, length: slime if q.startswith(finder.WORDS["asmr"]) else games if q.startswith(finder.WORDS["subway"]) else []


def test_games_first_and_asmr_only_as_a_reserve(world):
    """The owner's order of 31 December: "make asmr last option mostly gameplay"."""
    _slime_and_games(world, [video(f"g{i:010d}", f"Subway Surfers {i}", secs=600, chan=f"UCg{i:021d}") for i in range(3)])
    ask(world)
    kinds = [v[0] for v in world.loaded]
    assert kinds == sorted(kinds) and kinds.count("g") == 3             # every game before the first ASMR
    have = finder._stock(world.store)
    assert 25 <= have["asmr"] < 25 + finder.PIECES                      # one day, at most the last video over it


def test_with_enough_games_only_asmr_is_searched(world):
    fill(world.cfg, world.store, world.stick, mine=("gta", 125), run=("subway", 50))
    _slime_and_games(world, [])
    ask(world)
    assert world.asked and all(q.startswith(finder.WORDS["asmr"]) for _, q in world.asked) and finder._stock(world.store)["asmr"] >= 25


def test_games_switched_off_asmr_fills_the_week(world):
    finder._put(world.cfg, off=[c for c in finder.WORDS if c != "asmr"])
    _slime_and_games(world, [])
    ask(world)
    assert len(world.loaded) == 9 and all(q.startswith(finder.WORDS["asmr"]) for _, q in world.asked)


def test_size_limit(world, monkeypatch):
    monkeypatch.setattr(finder, "LIBRARY", 50)
    fill(world.cfg, world.store, world.stick, mine=("gta", 25))
    one(world, *[video(f"{i:011d}", f"Subway Surfers {i}", secs=30 + i % 5 * 30, chan=f"UC{i:022d}") for i in range(40)])
    ask(world)
    assert 50 <= world.store._run("SELECT COUNT(*) n FROM gameplay_pieces", (), "one")["n"] <= 54        # at most the last video over it


@pytest.mark.parametrize("what,words", [("key", "API key"), ("models", "Run the installer"), ("ai", "Settings, AI")])
def test_missing_parts_are_named_and_cost_no_search(world, monkeypatch, what, words):
    if what == "key":
        monkeypatch.setattr(trends, "api_key", lambda c: None)
    elif what == "models":
        monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "no models")
    else:
        monkeypatch.setattr(ai, "status", lambda c: {"ready": False})
    ask(world)
    f = world.view()["finder"]
    assert words in f["why"] and not world.asked and f["next"] == MON + 9 * HOUR


# ------------------------------------------------------------------------------ things that go wrong
def test_no_internet_waits_then_gives_up_until_the_next_day(world):
    world.down = True
    world.now = MON + 9 * HOUR
    finder._put(world.cfg, plan="daily 21:00", next=world.now)
    for m in range(0, 180, 5):
        world.now = MON + 9 * HOUR + m * 60
        world.tick()
        if m == 5:
            assert "Tries again at {time}" in world.view()["finder"]["text"]
    f = world.view()["finder"]
    assert f["why"] == "YouTube did not answer the search." and f["next"] == MON + 33 * HOUR
    assert trends._quota(world.cfg)["by"]["gameplay"]["searches"] == 3


def test_search_limit_uses_what_was_found(world, monkeypatch):
    monkeypatch.setattr(trends, "SEARCH_LIMIT", 6)
    one(world, video())
    ask(world)
    assert len(world.asked) == 6 and world.view()["left"] == 3 and "search limit" in world.view()["finder"]["why"]


def test_without_the_drive_it_waits_and_goes_on(world):
    one(world, video())
    finder.act(world.cfg, world.store, {"action": "now"})
    finder.step(world.cfg, world.store, world.now)
    world.stick.on = False
    world.tick()
    assert not world.asked and "USB drive" in world.view()["finder"]["text"]
    with pytest.raises(gameplay.GameplayError, match="not connected"):
        finder.act(world.cfg, world.store, {"action": "now"})
    world.stick.on = True
    world.tick()
    assert world.view()["left"] == 3


def test_less_than_the_wanted_space_stops_it(world):
    world.cfg.storage.min_free_gb = 0                    # never under 5 GB, whatever the setting says
    world.stick.free = 4.9e9
    with pytest.raises(gameplay.GameplayError, match="too full"):
        finder.act(world.cfg, world.store, {"action": "now"})


def test_a_download_that_fails_is_tried_three_times(world):
    one(world, video())
    world.broken.add("v" * 11)
    for _ in range(2):                                   # two days later it gets another chance: test_a_full_disk_...
        ask(world)
        for _ in range(4):
            world.now += 2 * HOUR
            world.tick()
        world.now += DAY
    assert world.states() == {"v" * 11: "skipped"} and world.reasons() == {"v" * 11: "download failed"} and len(world.got) == 3


def test_killed_at_every_step_and_started_again(world, monkeypatch):
    """Each step is followed by a restart; a job that ran is found again by recover()."""
    one(world, video(), video("b" * 11, "Subway Surfers b", secs=130, chan="UC" + "b" * 22))
    finder.act(world.cfg, world.store, {"action": "now"})
    real, n = gameplay._add_piece, []

    def die(*a):
        n.append(1)
        if len(n) == 2:
            raise KeyboardInterrupt                      # the process is gone, nothing is tidied
        return real(*a)
    monkeypatch.setattr(gameplay, "_add_piece", die)
    for _ in range(60):
        world.store = Store(world.cfg.db_path)
        if jid := vod._claim_next(world.cfg):
            try:
                vod.run_job(world.cfg, world.store, jid)
            except KeyboardInterrupt:
                vod.recover(world.cfg)
                with vod._txn(world.cfg) as jobs:        # recover() leaves the jobs of this very process alone
                    for j in jobs.values():
                        j["status"] = "queued"
        else:
            finder.step(world.cfg, world.store, world.now)
    assert set(world.states().values()) == {"used"} and world.view()["left"] == 7 and len(world.asked) == 7
    assert set(world.got) == {"b" * 11, "v" * 11}


def test_two_processes_never_run_it_twice(world, monkeypatch):
    one(world, video())
    finder.act(world.cfg, world.store, {"action": "now"})
    inside, most = [], []
    real = finder.step

    def step(*a):
        inside.append(1)
        most.append(len(inside))
        try:
            return real(*a)
        finally:
            inside.pop()
    monkeypatch.setattr(finder, "step", step)

    def run():
        end = time.monotonic() + 60                      # a turn that meets the lock does nothing, so turns are not counted
        while time.monotonic() < end and not vod.list_jobs(world.cfg, "gameplay"):
            finder._next = 0.0
            finder.idle(world.cfg, Store(world.cfg.db_path))
    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert max(most) == 1 and len(world.asked) == 6 and len(vod.list_jobs(world.cfg, "gameplay")) == 1


def test_waits_while_a_clip_is_rendered(world):
    finder.act(world.cfg, world.store, {"action": "now"})
    finder.step(world.cfg, world.store, world.now)
    with cutter.render_lock(world.cfg):
        assert finder.step(world.cfg, world.store, world.now) is False
    assert world.view()["finder"]["busy"] and finder.step(world.cfg, world.store, world.now) is True


def test_jobs_of_the_user_and_past_streams_go_first(world):
    one(world, video())
    finder.act(world.cfg, world.store, {"action": "now"})
    while not vod.list_jobs(world.cfg, "gameplay"):
        finder.step(world.cfg, world.store, world.now)
    with vod._txn(world.cfg) as jobs:
        past = vod.add_job(jobs, kind="vod", prio=2, auto=True)
    mine = gameplay.submit(world.cfg, world.store, [url("m" * 11)], "gta")["added"][0]
    assert [vod._claim_next(world.cfg) for _ in range(2)] == [mine, past]


# ------------------------------------------------------------------------------ keep, remove, block
def test_a_removed_video_never_comes_back(world):
    one(world, video(), video("b" * 11, "Subway Surfers b"))
    fill(world.cfg, world.store, world.stick, mine=("gta", 1))
    world.view()
    gameplay.set_piece(world.cfg, world.store, "g-minexxxxxxx-000", "delete")        # pasted by hand, gone with its last piece
    ask(world)
    gameplay.remove_source(world.cfg, world.store, "v" * 11)
    one(world, video(), video("minexxxxxxx"))
    world.now += 3 * DAY
    ask(world)
    assert sorted(world.got) == ["b" * 11, "v" * 11] and world.states() == {"v" * 11: "removed", "b" * 11: "used", "minexxxxxxx": "removed"}


def test_block_and_unblock(world):
    one(world, video(), video("b" * 11, "Subway Surfers b"), video("c" * 11, "Subway Surfers c", chan="UC" + "c" * 22))
    ask(world)
    finder.act(world.cfg, world.store, {"action": "block", "id": "v" * 11})
    d = world.view()
    assert [s["id"] for s in d["sources"]] == ["c" * 11] and d["finder"]["blocked"] == [{"id": "UC" + "a" * 22, "channel": "Maker aaaa"}]
    one(world, video("n" * 11, "Subway Surfers new"))
    world.now += DAY
    ask(world)
    assert world.reasons()["n" * 11] == "blocked channel"
    finder.act(world.cfg, world.store, {"action": "unblock", "id": "UC" + "a" * 22})
    assert world.view()["finder"]["blocked"] == []


def _used(world, **sources_):
    """Used pieces of videos that Clipper found; mine… is pasted by the user."""
    fill(world.cfg, world.store, world.stick, **sources_)
    world.view()
    world.store._run("INSERT OR IGNORE INTO gameplay_found(id,state,keep,at) SELECT id,'used',id LIKE 'keep%',0 FROM gameplay_sources WHERE id NOT LIKE 'mine%'")
    world.store._run("UPDATE gameplay_pieces SET uses=1, last_used=1+n WHERE source_id NOT LIKE 'new%'")


def _left(world):
    return Counter(p["source_id"].rstrip("x") for p in world.store._run("SELECT source_id FROM gameplay_pieces", (), "all"))


def _clip(world, cid, status, *pieces):
    world.store.add_clip(id=cid, channel="x", path="", thumb="", title="t", description="", spike={}, status=status, ai_json=json.dumps({"gameplay": [{"id": p} for p in pieces]}))


def test_used_pieces_go_when_their_clips_are_finished(world, monkeypatch):
    monkeypatch.setattr(finder, "NEWEST", 0)
    _used(world, new=("subway", 50), a=("gta", 8), keep=("gta", 3), mine=("gta", 3))
    p = [f"g-axxxxxxxxxx-{n:03d}" for n in range(8)]
    for n, status in enumerate(["uploaded", "rejected", "pending", "uploading", "failed", "uploaded"]):
        _clip(world, f"c{n}", status, p[n])
    _clip(world, "c6", "pending", p[0])                                     # a second clip with it still waits
    world.store._run("INSERT INTO posts(clip_id,account_id,status) VALUES('c5','two','queued')")
    world.store._run("UPDATE gameplay_pieces SET last_used=? WHERE id=?", (world.now - 60, p[6]))             # the clip is being made
    others = {world.stick.dir / "my own.mp4", world.stick.dir / "g-strangerxxx-000.mp4", world.stick.dir.parent / "saved" / "axxxxxxxxxx.mp4"}
    for f in others:
        f.parent.mkdir(exist_ok=True), f.write_bytes(b"x")
    finder.step(world.cfg, world.store, world.now)                         # no run is needed for it
    assert {r["id"] for r in world.store._run("SELECT id FROM gameplay_pieces WHERE source_id LIKE 'a%'", (), "all")} == {p[0], *p[2:7]}
    assert _left(world) == {"new": 50, "a": 6, "keep": 3, "mine": 3} and all(f.exists() for f in others) and not (world.stick.dir / f"{p[1]}.mp4").exists()
    world.store._run("UPDATE clips SET status='uploaded'"), world.store._run("UPDATE posts SET status='posted'")
    world.now += 2 * HOUR
    finder.retire(world.cfg, world.store, world.now)
    assert _left(world) == {"new": 50, "keep": 3, "mine": 3} and world.states()["axxxxxxxxxx"] == "removed"          # known: it is not downloaded again


def test_used_pieces_stay_while_subway_surfers_are_low(world):
    _used(world, new=("subway", 20), a=("subway", 60))
    assert finder.retire(world.cfg, world.store, world.now) == 30 and _left(world) == {"new": 20, "a": 30}
    assert world.store._run("SELECT MIN(n) n FROM gameplay_pieces WHERE source_id LIKE 'a%'", (), "one")["n"] == 30           # the longest used went first
    fill(world.cfg, world.store, world.stick, new2=("subway", 15))
    assert finder.retire(world.cfg, world.store, world.now) == 15 and _left(world) == {"new": 20, "new2": 15, "a": 15}
    fill(world.cfg, world.store, world.stick, new3=("subway", 40))
    finder.retire(world.cfg, world.store, world.now)
    assert _left(world)["a"] == finder.NEWEST


def test_nothing_is_deleted_without_the_drive_but_a_full_one_is_cleaned(world):
    _used(world, new=("subway", 50), a=("gta", 30))
    world.stick.on = False
    assert finder.retire(world.cfg, world.store, world.now) == 0 and _left(world)["a"] == 30
    world.stick.on, world.stick.free = True, 1e9
    assert finder.retire(world.cfg, world.store, world.now) == 20


# ------------------------------------------------------------------------------ the check of the downloaded file
@pytest.mark.parametrize("case,why", [("good", ""), ("bars", "black bars"), ("talk", "someone talks"), ("face", "shows a person"), ("text", "text or a logo on it"),
                                      ("other", "something else"), ("odd", "no clear answer"), ("ai down", "did not answer")])
def test_inspect(cfg, tmp_path, monkeypatch, case, why):
    from test_gameplay import ff
    src = tmp_path / "s.mp4"
    if case in ("good", "bars"):                         # the picture part for real, once each way
        ff("-f", "lavfi", "-i", "testsrc2=s=360x640:r=5:d=32", "-vf", "drawbox=0:0:360:150:black:fill,drawbox=0:490:360:150:black:fill" if case == "bars" else "null", "-preset", "ultrafast", src)
    else:
        monkeypatch.setattr(finder, "_ffmpeg", lambda *a: a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=360:640:0:0")
    rows = lambda k: [{"speech": 0.9 * (k == "talk"), "music": 0.9 * (k == "music")}]      # noqa: E731
    monkeypatch.setattr(senses, "sound_events", lambda *a: rows(case) * 64)
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [{"faces_n": int(case == "face")}])
    seen = []

    def claude(c, prompt, image=None):
        seen.append(image.stat().st_size)
        if case == "ai down":
            raise RuntimeError("401 key")
        return {} if case == "odd" else {"shows": "gta" if case == "other" else "subway", "person": False, "text": case == "text", "bars": False, "copied": False, "allowed": "unclear", "pieces": []}
    monkeypatch.setattr(ai, "run_claude", claude)
    if not why:
        assert look_at(cfg, src, (360, 640), 32.0, "subway", tmp_path) == ("", set(), False) and seen[0] > 3000
        return
    with pytest.raises(gameplay.GameplayError, match=why) as e:
        look_at(cfg, src, (360, 640), 32.0, "subway", tmp_path)
    assert isinstance(e.value, gameplay.TryLater) == (case in ("odd", "ai down")) and len(seen) == (case in ("text", "other", "odd", "ai down"))


def test_a_video_with_music_is_cut_without_sound_and_says_so(world, monkeypatch):
    v, u = "v" * 11, "u" * 11
    one(world, video(v), video(u, "Subway Surfers other run", secs=130, chan="UC" + "b" * 22))
    world.music = {v}
    monkeypatch.setattr(cutter, "has_sound", lambda info, src: True)      # the file here is only a line of text
    monkeypatch.setattr(cutter, "probe", lambda f: (lambda d, x, y: {"streams": [{"codec_type": "video", "width": x, "height": y, "duration": d}, {"codec_type": "audio"}], "format": {}})(*json.loads(f.read_text())))
    cut = []
    monkeypatch.setattr(gameplay, "_cut", lambda c, ctl, src, n, h, a, out, *k: cut.append((world.got[-1], a)) or bool(out.write_bytes(b"x")))
    ask(world)
    assert set(cut) == {(v, False), (u, True)}
    assert {s["id"]: s["silent"] for s in world.view()["sources"]} == {v: True, u: False}


# ------------------------------------------------------------------------------ wide videos for two kinds
def test_wide_videos_come_first(world):
    slime = [video("w" * 11, "Slime wide long", secs=900, w=1280, h=720), video("p" * 11, "Slime tall", secs=65, chan="UC" + "b" * 22),
             video("q" * 11, "Slime wide 720p", secs=800, w=1280, h=720, chan="UC" + "c" * 22), video("r" * 11, "Slime tall but not told", secs=60, chan="UC" + "d" * 22)]
    slime[2]["size"], slime[3]["size"] = (1280, 720), (1920, 1080)
    world.videos = lambda q, length: slime if q == finder.WORDS["asmr"] else []
    ask(world)
    assert world.loaded[0] == "w" * 11 and set(world.loaded[1:]) == {"r" * 11, "p" * 11}
    assert world.reasons()["q" * 11] == "not sharp enough" and world.states()["w" * 11] == "used"       # not sharp: not even downloaded
    d = {s["id"]: s for s in world.view()["sources"]}
    assert d["w" * 11]["portrait"] is False and len(d["w" * 11]["pieces"]) == finder.PIECES


def test_only_the_part_that_is_cut_is_judged(world):
    one(world, video(secs=3600))
    ask(world)
    assert world.looked == [(0.0, finder.PIECES * 30.0)] and world.parts == [(1, finder.PIECES)] and world.view()["left"] == finder.PIECES


@pytest.mark.parametrize("box,harm", [([0.02, 0.1, 0.08, 0.15], False), ([0.9, 0.7, 0.08, 0.2], False), ([0.2, 0.1, 0.12, 0.2], True), ([0.45, 0.4, 0.1, 0.2], True), ([0.17, 0.1, 0.06, 0.1], True)])
def test_a_face_beside_the_kept_part(cfg, tmp_path, monkeypatch, box, harm):
    seen = []
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: seen.append(a) or (a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=1012:1080:0:0"))
    monkeypatch.setattr(senses, "sound_events", lambda *a: SILENT)
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "faces", lambda *a, crop=None, **k: NOBODY if crop else [{"faces_n": 1, "faces": [{"box": box}]}])
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"shows": "asmr", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": [], "cut": False, "look": ["soap"]})
    if harm:
        with pytest.raises(finder.Skip, match="shows a person"):
            look_at(cfg, tmp_path / "s", (1920, 1080), 60.0, "asmr", tmp_path)
    else:
        assert look_at(cfg, tmp_path / "s", (1920, 1080), 60.0, "asmr", tmp_path)[0] == "Soap"
    assert any("crop=1012:1080:454:0,cropdetect" in str(a) for a in seen)


@pytest.mark.parametrize("side,harm", [(580, True), (400, False)])
def test_real_bars_count_only_inside_the_kept_part(cfg, tmp_path, monkeypatch, side, harm):
    from test_gameplay import ff
    src = tmp_path / "s.mp4"                             # the kept part starts at 454
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=2:d=30", "-vf", f"drawbox=0:0:{side}:1080:black:fill,drawbox={1920 - side}:0:{side}:1080:black:fill", "-preset", "ultrafast", src)
    monkeypatch.setattr(senses, "sound_events", lambda *a: SILENT)
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "faces", lambda *a, **k: NOBODY)
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"shows": "roblox", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": [], "cut": False})
    if harm:
        with pytest.raises(finder.Skip, match="black bars"):
            look_at(cfg, src, (1920, 1080), 30.0, "roblox", tmp_path)
    else:
        look_at(cfg, src, (1920, 1080), 30.0, "roblox", tmp_path)


def test_the_clip_shows_the_exact_middle(cfg, store, stick, tmp_path, monkeypatch):      # noqa: F811
    """Red, green, blue columns: the sides go. A white line marks the middle. Checked in the piece, its picture and both layouts."""
    import subprocess
    from test_gameplay import ff
    src = tmp_path / "in.mp4"
    ff("-f", "lavfi", "-i", "color=lime:s=1920x1080:r=5:d=30", "-vf", "drawbox=0:0:440:1080:red:fill,drawbox=1480:0:440:1080:blue:fill,drawbox=950:0:20:1080:white:fill", "-preset", "ultrafast", src)
    monkeypatch.setattr(gameplay, "look_up", lambda v: {"title": "Soap", "channel": "Maker", "channel_id": "UC1", "duration": 30, "bytes": 1, "size": (1920, 1080), "license": CC, "cc": True})
    monkeypatch.setattr(gameplay, "_download", lambda *a: src)
    monkeypatch.setattr(finder, "inspect", lambda *a, **k: ("", set(), False, {}))
    monkeypatch.setattr(gameplay, "_stills", lambda f: [])          # the test picture never moves
    finder._tables(store)
    gameplay.submit(cfg, store, [url("w" * 11)], "asmr", found=True, wide=True)
    vod.run_job(cfg, store, vod._claim_next(cfg))
    pieces, why = gameplay.take(cfg, store, 3, tmp_path)
    assert pieces, why

    def columns(f, y, h):                                # the colours of a strip from left to right, 108 of them
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-frames:v", "1", "-vf", f"crop=iw:{h}:0:{y},scale=108:1:flags=area,format=rgb24", "-f", "rawvideo", "-"],
                             capture_output=True, check=True).stdout
        return "".join("w" if min(raw[i:i + 3]) > 110 else max(zip(raw[i:i + 3], "rgb"))[1] for i in range(0, 324, 3))
    stream = tmp_path / "stream.mp4"
    ff("-f", "lavfi", "-i", "color=gray:s=1280x720:r=10:d=4", stream)
    shown = [columns(pieces[0]["file"], 0, 1152), columns(gameplay.picture(cfg, "w" * 11), 0, 300)]
    for top in (0.4, 0.5):
        out = tmp_path / f"o{top}.mp4"
        r = cutter.render(stream, 0, 3, out, tmp_path / "t.jpg", tmp_path, cfg, [], pieces=[pieces[0]["file"]], crops=[0.5], top=top)
        assert r["layout"] == "split", r["note"]
        y = round(1920 * top)
        shown.append(columns(out, y + 200, 1920 - y - 300))
    for c in shown:
        assert set(c) == {"g", "w"} and abs(c.index("w") + c.rindex("w") - 107) <= 2, c


# ------------------------------------------------------------------------------ different characters
def test_searches_take_turns_through_characters_and_cities(world):
    seen = []
    for _ in range(4):
        n = len(world.asked)
        ask(world)
        mine = [q for _, q in world.asked[n:] if q.startswith(finder.WORDS["subway"])]
        assert len(world.asked) - n == 7 and len(mine) == 2
        seen.append(tuple(q.split(" ", 5)[5] for q in mine))
        world.now += 2 * DAY
    who, where = finder.LOOKS["subway"]
    assert [a.removeprefix("no coin challenge ").removeprefix("vertical ") for a, _ in seen] == list(who[1:5]) and [b.removeprefix("vertical ") for _, b in seen] == list(where[1:5])
    assert len(who) % 2 and len(where) % 2               # each name meets both orders of the results


@pytest.mark.parametrize("answer,look", [(["jake"], "Jake"), (["Jake dark outfit", "TRICKY"], "Jake, Tricky"), (["Tokyo", "Jake"], "Jake"), (["tokyo"], "Tokyo"), (["Coco"], "Coco"),
                                         (["unknown"], ""), ([], ""), (None, ""), ("Jake", ""), ([1, {"a": 2}], ""), (["a, b"], "A  b")])
def test_what_the_ai_recognised(answer, look):
    assert finder._look(answer, "subway") == look


def subway(n, name, secs=700):
    return video(f"{name[:3].lower()}{n:08d}", f"Subway Surfers {name} {n}", secs, chan=f"UC{name[:3]}{n:019d}")


def test_no_character_gets_more_than_a_third_while_others_can_be_had(world):
    vids = [subway(i, "Jake") for i in range(6)] + [subway(i, "run") for i in range(6)] + [subway(i, n) for n in ("Tricky", "Yutani") for i in range(2)]
    world.sees = {v["id"]: "Jake" if v["id"][:3] in ("jak", "run") and v["id"] != "run00000005" else v["snippet"]["title"].split()[2] for v in vids}
    world.sees["run00000005"] = ""                       # not recognised, a group of its own
    one(world, *vids)
    left, real = [], finder._collect

    def collect(*a):
        r = real(*a)
        left.append((finder._looks(world.store).get("subway", Counter()), sum(finder._stock(world.store).values()), {x["look"] for x in world.store._run("SELECT look FROM gameplay_found WHERE state='found'", (), "all")}))
        return r
    finder._collect = collect
    try:
        ask(world)
    finally:
        finder._collect = real
    for have, total, still in left:
        if still - {"Jake"}:
            assert have["Jake"] <= max(finder.LOOK_LEAST, total / 3), (have, total)
    st = world.states()
    assert {"used"} == {st[v["id"]] for v in vids if v["id"][:3] in ("tri", "yut")} | {st["run00000005"]}
    assert set(st.values()) <= {"used", "found"} and max(Counter(world.loaded).values()) <= 2        # put back, never lost
    assert next(s for s in world.view()["sources"] if s["id"].startswith("tri"))["look"] == "Tricky"


def test_one_character_only_is_better_than_nothing(world):
    one(world, *[subway(i, "Jake") for i in range(5)])
    world.sees = {f"jak{i:08d}": "Jake" for i in range(5)}
    ask(world)
    assert set(world.states().values()) == {"used"} and len(world.loaded) == 5 and world.view()["left"] == 5 * 20


def test_two_clips_in_a_row_show_different_characters(cfg, store, stick):      # noqa: F811
    fill(cfg, store, stick, a=("subway", 6), b=("subway", 6), c=("subway", 3), d=("subway", 3))
    for k, look in (("a", "Jake"), ("b", "Jake, Spike"), ("c", "Tricky"), ("d", "")):
        store._run("UPDATE gameplay_sources SET look=? WHERE id LIKE ?", (look, k + "%"))
    seen = [gameplay.pick(store, 1, MON + i)[0] for i in range(18)]
    assert all(p["uses"] == 0 for p in seen)             # unused first stays above it
    twice = [i for i, (p, q) in enumerate(zip(seen, seen[1:])) if set(p["look"].split(", ")) & set(q["look"].split(", "))]
    assert twice and min(twice) >= 11, [p["look"] for p in seen]         # only when the others are used up
    fill(cfg, store, stick, e=("subway", 4))
    assert [p["source_id"][0] for p in gameplay.pick(store, 2, MON + 99)] == ["e", "e"]       # one clip stays in one video


def test_older_test_copies_get_the_new_columns(cfg, store):      # noqa: F811
    store._run("DROP TABLE gameplay_sources")
    store._run("CREATE TABLE gameplay_sources(id TEXT PRIMARY KEY, title TEXT, channel TEXT, channel_id TEXT, category TEXT)")
    store._run("CREATE TABLE gameplay_found(id TEXT PRIMARY KEY, title TEXT, channel TEXT, channel_id TEXT, category TEXT, seconds REAL, state TEXT)")
    s = Store(cfg.db_path)
    finder._tables(s), finder._tables(s)
    s._run("SELECT look FROM gameplay_sources"), s._run("SELECT look, wide FROM gameplay_found")


def test_few_channels_with_long_videos_are_enough(world, capsys):
    """The supply seen on Dec 29: five channels make most of it, 10 to 75 minutes long; Roblox and ASMR are mostly wide. 4 weeks, 28 pieces a day."""
    r, nr, shown = random.Random(3), iter(range(10**6)), []
    name = {"asmr": "Slime ASMR", "subway": "Subway Surfers", "minecraft": "Minecraft parkour", "gta_mini": "GTA 5 ramp", "roblox": "Roblox obby"}

    def results(q, length):
        cat = next((c for c in name if q.startswith(finder.WORDS[c])), None)
        out = []
        for _ in range(r.randint(2, 4) if cat and length == "any" else 0):
            vid = f"{next(nr):011d}"
            wide = r.random() < 0.8
            out.append(video(vid, f"{name[cat]} {vid}", r.randint(600, 4500), *((1280, 720) if wide else (720, 1280)), chan=f"UC{r.choice([1, 1, 2, 2, 3, 4, 5]):022d}"))
            world.sees[vid] = r.choice(["Jake", "Jake", "Tricky", "Spike", ""]) if cat == "subway" else ""
        return out
    world.videos = results
    again = 0
    for h in range(0, 24 * 28, 3):
        world.now = MON + h * HOUR
        world.tick()
        if h > 72:
            p = gameplay.pick(world.store, 3 + h % 2, world.now)
            again += sum(x["uses"] > 0 for x in p)
            shown.append(p[0])
            world.store.add_clip(id=f"c{h}", channel="x", path="", thumb="", title="t", description="", spike={}, created_wall=world.now, status="uploaded",
                                 ai_json=json.dumps(gameplay.settle(world.store, p, "", "split", "")))
    got = world.store._run("SELECT COUNT(*) n, COUNT(DISTINCT channel_id) c, COUNT(DISTINCT category) k FROM gameplay_found WHERE state='used'", (), "one")
    runs = [p["look"] for p in shown if p["category"] == "subway"]
    with capsys.disabled():
        print(f"\n4 weeks, few channels: {got['n']} videos of {got['c']} channels, {got['k']} kinds, {world.view()['left']} unused, {again} used again, "
              f"{len({p['source_id'] for p in shown})} videos in {len(shown)} clips, Subway Surfers {Counter(runs)}, same character twice {sum(bool(a) and a == b for a, b in zip(runs, runs[1:]))}")
    assert again == 0 and got["c"] >= 4 and got["k"] == 4 and all(a["source_id"] != b["source_id"] for a, b in zip(shown, shown[1:]))


# ------------------------------------------------------------------------------ the reviewer's points
def other(c):
    return "UC" + c * 22


def test_every_copy_on_another_channel_is_refused_even_months_later(world):
    t = "Subway Surfers night run"
    one(world, video("a" * 11, t), video("b" * 11, t, chan=other("b")), video("c" * 11, t, chan=other("c")))
    ask(world)
    assert set(world.states().values()) == {"skipped"}
    world.now += 90 * DAY
    one(world, video("x" * 11, "Subway Surfers day", chan=other("x")))
    ask(world)                                           # the clean-up at the end of a run
    world.now += DAY
    one(world, video("d" * 11, t, chan=other("d")))
    ask(world)
    assert world.states()["d" * 11] == "skipped" and world.states()["x" * 11] == "used"


def test_a_used_video_found_to_be_a_copy_is_taken_out(world):
    t = "Subway Surfers night run"
    one(world, video("a" * 11, t))
    ask(world)
    p = gameplay.pick(world.store, 1)
    world.store.add_clip(id="c1", channel="x", path="", thumb="", title="t", description="", spike={}, created_wall=world.now, status="pending",
                         ai_json=json.dumps(gameplay.settle(world.store, p, "", "split", "")))
    world.now += 4 * DAY
    one(world, video("b" * 11, t, chan=other("b")))
    ask(world)
    left = world.store._run("SELECT id, state FROM gameplay_pieces", (), "all")
    assert [(r["id"], r["state"]) for r in left] == [(p[0]["id"], "off")] and not gameplay.pick(world.store, 1)      # the waiting clip keeps its piece
    assert world.states()["b" * 11] == "skipped"
    world.store._run("UPDATE clips SET status='uploaded'")
    world.now += 4 * DAY
    ask(world)
    assert not world.view()["sources"] and world.states()["a" * 11] == "removed"
    one(world, video("d" * 11, t, chan=other("d")))
    world.now += 4 * DAY
    ask(world)
    assert world.states()["d" * 11] == "skipped"


def test_a_copy_of_a_pasted_video_is_refused(world):
    fill(world.cfg, world.store, world.stick, mine=("subway", 3))
    world.store._run("UPDATE gameplay_sources SET title='Subway Surfers night run', channel_id='UCmine'")
    one(world, video("b" * 11, "Subway Surfers night run #shorts"))
    ask(world)
    assert world.states() == {"b" * 11: "skipped"} and len(world.view()["sources"]) == 1


@pytest.mark.parametrize("text", ["All credit @slimequeen, DM me for removal", "Cr: @slimequeen", "Video by @slimequeen", "Credit - Slime Queen", "credits: x", "Source: TikTok slimequeen",
                                  "via @slimequeen on TikTok", "DM for credit or removal", "Credits to the owner", "Credit goes to Slime Queen", "clip from @slimequeen", "CREDIT:\nSlime Queen"])
def test_words_of_a_re_upload(text):
    assert finder.judge(video(snippet__description="Enjoy!\n" + text), channel(), "subway", finder.WORDS["subway"], MON) == "maybe not the owner's"


@pytest.mark.parametrize("text", ["credit me", "Credit required", "Please credit me in the description", "Free to use, credit: @maker", "Credit: Dope Gameplays", "Credit - https://www.youtube.com/@maker",
                                  "Give credit to my channel", "No credit needed", "credits to me please", "Gameplay by @Maker", "Recorded by me", "Credit: DopeGameplays +", "You can credit the channel if you want",
                                  "Free no copyright gameplay by Dope Gameplays. Credit is not required."])
def test_owners_may_ask_for_credit(text):
    v = video(snippet__description=text, snippet__channelTitle="Dope Gameplays")
    assert finder.judge(v, channel(), "subway", finder.WORDS["subway"], MON) == ""


def test_a_pasted_video_never_belongs_to_the_finder(world):
    one(world, video(secs=305))
    finder.act(world.cfg, world.store, {"action": "now"})
    while not vod.list_jobs(world.cfg, "gameplay"):
        finder.step(world.cfg, world.store, world.now)
    vod.cancel(world.cfg, vod.list_jobs(world.cfg, "gameplay")[0]["id"])
    gameplay.submit(world.cfg, world.store, [url("v" * 11)], "subway")
    world.tick()
    s = world.view()["sources"][0]
    assert not s["found"] and world.states()["v" * 11] != "used"
    world.store._run("UPDATE gameplay_pieces SET uses=3, last_used=1")
    before = len(s["pieces"])
    finder.retire(world.cfg, world.store, world.now)
    assert len(world.view()["sources"][0]["pieces"]) == before == 10


def test_a_video_begun_by_the_finder_and_pasted_then_is_the_users(world, monkeypatch):
    one(world, video(secs=305))
    real, n = gameplay._add_piece, []
    monkeypatch.setattr(gameplay, "_add_piece", lambda *a: n.append(1) or (real(*a) if len(n) != 3 else (_ for _ in ()).throw(gameplay.TryLater("drive"))))
    finder.act(world.cfg, world.store, {"action": "now"})
    world.tick()
    assert len(world.view()["sources"][0]["pieces"]) == 2
    gameplay.submit(world.cfg, world.store, [url("v" * 11)], "subway")
    world.now += DAY
    world.tick()
    ask(world)
    assert world.states()["v" * 11] == "skipped" and len(world.view()["sources"][0]["pieces"]) == 10 and not world.view()["sources"][0]["found"]


def test_a_video_refused_at_the_end_leaves_nothing(world, monkeypatch):
    from clipper import storage
    one(world, video(secs=125))
    real, n = storage.put, []
    monkeypatch.setattr(storage, "put", lambda *a: n.append(1) or (real(*a) if len(n) != 3 else (_ for _ in ()).throw(OSError(5, "EIO"))))
    finder.act(world.cfg, world.store, {"action": "now"})
    world.tick()
    assert len(world.view()["sources"][0]["pieces"]) == 2
    world.bad["v" * 11] = "someone talks"
    world.now += 700
    world.tick()
    assert not world.view()["sources"] and world.reasons()["v" * 11] == "someone talks" and not list(world.stick.dir.iterdir())


def test_block_stops_the_running_download_of_that_channel(world, monkeypatch):
    one(world, video("a" * 11, secs=95), video("b" * 11, "Subway Surfers two", secs=65), video("c" * 11, "Subway Surfers three", secs=35, chan=other("c")))
    real = gameplay._download

    def download(c, ctl, vid, meta, work):
        if vid == "b" * 11:
            finder.act(world.cfg, world.store, {"action": "block", "id": "a" * 11})
        return real(c, ctl, vid, meta, work)
    monkeypatch.setattr(gameplay, "_download", download)
    ask(world)
    assert [s["id"] for s in world.view()["sources"]] == ["c" * 11] and "b" * 11 not in world.loaded and world.states()["b" * 11] == "skipped"


@pytest.mark.parametrize("gone", ["models", "sound", "faces"])
def test_a_check_that_gives_no_answer_is_not_a_good_answer(cfg, tmp_path, monkeypatch, gone):
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=720:1280:0:0")
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video"}, {"codec_type": "audio"}]})
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "no models" if gone == "models" else "")
    monkeypatch.setattr(senses, "sound_events", lambda *a: [] if gone in ("sound", "models") else SILENT)
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [] if gone in ("faces", "models") else NOBODY)
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"shows": "subway", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": [], "cut": False})
    with pytest.raises(gameplay.TryLater):
        look_at(cfg, tmp_path / "s", (720, 1280), 60.0, "subway", tmp_path)


def test_a_video_without_sound_is_fine(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=720:1280:0:0")
    monkeypatch.setattr(cutter, "probe", lambda f: {"streams": [{"codec_type": "video"}]})
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "sound_events", lambda *a: [])
    monkeypatch.setattr(senses, "faces", lambda *a, **k: NOBODY)
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"shows": "subway", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": []})
    assert look_at(cfg, tmp_path / "s", (720, 1280), 60.0, "subway", tmp_path) == ("", set(), False)


def test_a_clip_stays_in_one_video_when_all_are_used(store):      # noqa: F811
    for v, c in (("a" * 11, "subway"), ("b" * 11, "minecraft")):
        store._run("INSERT INTO gameplay_sources(id,url,title,channel,license,category,done) VALUES(?,?,'t','c','x',?,1)", (v, url(v), c))
        for n in range(4):
            store._run("INSERT INTO gameplay_pieces(id,source_id,n,bytes) VALUES(?,?,?,1)", (f"g-{v}-{n:03d}", v, n))
    for i in range(8):
        gameplay.pick(store, 1, MON + i * 100)
    for i in range(3):
        assert len({p["source_id"] for p in gameplay.pick(store, 2, MON + 9000 + i)}) == 1


def test_twenty_bad_videos_in_a_row_end_the_run_until_the_next_normal_day(world):
    world.videos = lambda q, length: [video(f"{i:011d}", f"Subway Surfers {i}", chan=f"UC{i:022d}") for i in range(50)] if "subway" in q else []
    world.bad = {f"{i:011d}": "someone talks" for i in range(50)}
    ask(world)
    f = world.view()["finder"]
    assert len(world.got) == 20 and f["next"] == finder._slot(world.cfg, world.now) and "in a row" in f["why"]


def test_one_good_video_starts_the_count_again(world):
    world.videos = lambda q, length: [video(f"{i:011d}", f"Subway Surfers {i}", chan=f"UC{i:022d}") for i in range(30)] if "subway" in q else []
    world.bad = {f"{i:011d}": "someone talks" for i in range(30) if i != 15}
    ask(world)
    assert len(world.got) == 30


def test_a_file_that_cannot_be_deleted_does_not_stop_the_run(world, monkeypatch):
    from clipper import storage
    fill(world.cfg, world.store, world.stick, a=("gta", 60))
    world.view()
    world.store._run("INSERT INTO gameplay_found(id,state,at) SELECT id,'used',0 FROM gameplay_sources")
    world.store._run("UPDATE gameplay_pieces SET uses=2, last_used=1")
    real = storage.remove

    def remove(c, sub, name):
        if name.endswith("-000.mp4"):
            raise OSError(5, "EIO")
        return real(c, sub, name)
    monkeypatch.setattr(storage, "remove", remove)
    monkeypatch.setattr(finder, "LIBRARY", 200)
    one(world, video())
    ask(world)
    assert world.states()["v" * 11] == "used"
    assert {r["n"] for r in world.store._run("SELECT n FROM gameplay_pieces WHERE source_id LIKE 'a%'", (), "all")} >= {0} and len(list(world.stick.dir.iterdir())) < 60


@pytest.mark.parametrize("name", ["#@", "@", '"<>"'])
def test_a_channel_without_a_name_to_credit_is_refused(world, name):
    assert finder.judge(video(snippet__channelTitle=name), channel(), "subway", finder.WORDS["subway"], MON) == "owner unknown"


def test_an_action_that_is_not_in_the_middle_is_refused(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=1920:1920:0:0")
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "sound_events", lambda *a: SILENT)
    monkeypatch.setattr(senses, "faces", lambda *a, **k: NOBODY)
    asked = []
    monkeypatch.setattr(ai, "run_claude", lambda c, prompt, **k: asked.append(prompt) or {"shows": "asmr", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": [], "cut": True})
    with pytest.raises(finder.Skip, match="not in the middle"):
        look_at(cfg, tmp_path / "s", (1920, 1080), 60.0, "asmr", tmp_path)
    assert look_at(cfg, tmp_path / "s", (1080, 1920), 60.0, "asmr", tmp_path)[0] == "" and "cut" in asked[0]        # portrait: nothing is trimmed at the sides
    monkeypatch.setattr(ai, "run_claude", lambda *a, **k: {"shows": "asmr", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": []})
    with pytest.raises(gameplay.TryLater):
        look_at(cfg, tmp_path / "s", (1920, 1080), 60.0, "asmr", tmp_path)


# ------------------------------------------------------------------------------ what real owners write (seen on Dec 30, 2026)
@pytest.mark.parametrize("text,why", [
    ("All gameplay videos on this channel are:\nNo copyright / creative commons.\n▸Please credit this channel in the description if you use this video.\n❌ Don't re-upload as 'No Copyright Gameplay' on any channel.", ""),
    ("❌ Re-uploading these videos as \"No Copyright Gameplay\" on other channels is strictly prohibited.\nMore: https://www.youtube.com/@SpookyDope\nhttps://www.instagram.com/dopegameplays/", ""),
    ("🚫 Reuploads as “No Copyright Gameplay” are not allowed.", ""), ("• Do not re-upload or claim the footage as your own.", ""), ("Please don’t re-upload this", ""),
    ("✔️ Perfect for edits, compilations, ASMR, satisfying videos, and more.", ""), ("#asmr #soap #compilation", ""), ("Giving Credit would be appreciated, but it is Not Compulsory.", ""),
    ("Please don't use my videos without credit", ""),
    ("This is a re-upload of the original", "maybe not the owner's"), ("reuploaded from TikTok", "maybe not the owner's"), ("best soap compilation", "maybe not the owner's"),
    ("📽 by @x_y", "maybe not the owner's"), ("Not my video", "maybe not the owner's"), ("Taken from TikTok", "maybe not the owner's"),
    ("None of these images, music & video clips were created/owned by us.", "maybe not the owner's"), ("If you see a clip that you own that you did not submit, get in contact with us.", "maybe not the owner's"),
    ("the best videos from all over the world", "maybe not the owner's"),
    ("Do not use this video in your own videos.", "the owner does not allow it"), ("Please don’t use my footage", "the owner does not allow it"), ("SUBSCRIBE to get instant permission to reuse my video", "the owner does not allow it"),
    ("You must subscribe before you use it", "the owner does not allow it"), ("Contact me for permission", "the owner does not allow it"), ("Not for commercial use, non-commercial only", "the owner does not allow it"),
    ("Please link my channel in your description", ""), ("All rights reserved", "the owner does not allow it")])
def test_what_owners_write(text, why):
    v = video(title="Subway Surfers Gameplay No Copyright (Vertical)", snippet__description=text)
    assert finder.judge(v, channel(), "subway", finder.WORDS["subway"], MON) == why


@pytest.mark.parametrize("title,look", [("Subway Surfers fresh start new record", ""), ("I am the KING of Subway Surfers", ""), ("Subway Surfers ninja skills", ""), ("Subway Surfers unlocking Fresh", "Fresh"),
                                        ("Subway Surfers King outfit", "King"), ("SUBWAY SURFERS BRODY gameplay", "Brody"), ("Subway Surfers Tokyo with Yutani", "Yutani"), ("Subway Surfers Rio de Janeiro", "Rio")])
def test_everyday_words_are_no_characters(title, look):
    assert finder._names(title, "subway") == look
    assert finder._look(["King"], "subway") == "King"


def test_a_known_owner_may_be_a_new_channel():
    for c, why in ((finder.SEEDS[0], ""), ("UC" + "a" * 22, "maybe not the owner's")):
        v = video(title="Subway Surfers Gameplay No Copyright (Vertical)", chan=c)
        assert finder.judge(v, channel(c, born=NEW), "subway", finder.WORDS["subway"], MON) == why


def test_a_long_video_is_downloaded_in_part(world):
    one(world, video(secs=4043))
    ask(world)
    assert world.parts == [(1, 20)]
    assert [p["n"] for p in world.view()["sources"][0]["pieces"]] == list(range(1, 21))        # numbered as in the whole video


def test_pieces_that_begin_with_a_menu_or_stand_still_are_left_out(world, monkeypatch):
    one(world, video(secs=185))
    world.menus["v" * 11] = {0, 4}
    seen = []
    monkeypatch.setattr(gameplay, "_stills", lambda f: seen.append(1) or [[0.5, 1.5]] * (len(seen) == 2))
    ask(world)
    assert [p["n"] for p in world.view()["sources"][0]["pieces"]] == [1, 3, 5]


def test_a_video_that_only_stands_still_is_refused(world, monkeypatch):
    one(world, video())
    monkeypatch.setattr(gameplay, "_stills", lambda f: [[0.0, 2.0]])
    ask(world)
    assert world.reasons() == {"v" * 11: "starts with a still picture"} and not world.view()["sources"]


@pytest.mark.parametrize("still,hit", [(0, False), (0.4, False), (1.2, True)])
def test_a_real_still_start(tmp_path, still, hit):
    from test_gameplay import ff
    f = tmp_path / "p.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=270x288:r=30:d=4", "-vf", f"tpad=start_duration={still}:start_mode=clone", "-preset", "ultrafast", f)
    assert (gameplay._stills(f)[:1] and gameplay._stills(f)[0][0] < 1.4 or False) is hit


def test_the_ai_sees_the_start_of_every_piece(cfg, tmp_path, monkeypatch):
    at, asked = [], []
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: ("-frames:v" in a and a[a.index("-frames:v") + 1] == 1 and "-ss" in a and at.append(float(a[a.index("-ss") + 1]))) or (a[-1].write_bytes(b"jpg") and "" if a[-1] != "-" else "crop=720:1280:0:0"))
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "sound_events", lambda *a: SILENT)
    monkeypatch.setattr(senses, "faces", lambda *a, **k: NOBODY)
    monkeypatch.setattr(ai, "run_claude", lambda c, prompt, **k: asked.append(prompt) or {"shows": "subway", "person": False, "text": False, "bars": False, "copied": False, "allowed": "unclear", "pieces": [["plain", 1, "a", i in (1, 19)] for i in range(20)]})
    assert look_at(cfg, tmp_path / "s", (720, 1280), 600.0, "subway", tmp_path, start=30.0) == ("", {1, 19}, False)
    assert at[::3] == [30.5 + 30 * i for i in range(20)] and len(at) == 60 and "20 pieces" in asked[0]


# ------------------------------------------------------------------------------ small pictures
def test_small_pictures_only_when_there_is_nothing_better(world):
    big, small, tiny, other_small = video("b" * 11, "Subway Surfers a", 65), video("s" * 11, "Subway Surfers b", 600), video("t" * 11, "Subway Surfers c", 600), video("m" * 11, "Subway Surfers with Yutani", 65)
    small["size"], tiny["size"], other_small["size"] = (588, 1280), (360, 636), (590, 1280)
    one(world, big, small, tiny, other_small)
    ask(world)
    assert world.loaded == ["b" * 11, "m" * 11] and world.reasons()["t" * 11] == "not sharp enough"       # another character is worth it
    assert world.states()["s" * 11] == "found"
    world.store._run("UPDATE gameplay_pieces SET uses=1, last_used=1")
    world.now += DAY
    ask(world)
    assert world.states()["s" * 11] == "used"


# ------------------------------------------------------------------------------ the other videos of good owners
def test_the_other_videos_of_good_owners_come_first(world):
    c = finder.SEEDS[0]
    world.uploads["UU" + c[2:]] = [video(f"o{i:010d}", ("Subway Surfers Gameplay No Copyright (Vertical)", "Minecraft Parkour Gameplay", "GTA 5 (Mega Ramp) Vertical", "My holiday")[i % 4], 600 + i * 3, chan=c) for i in range(120)]
    finder.act(world.cfg, world.store, {"action": "now"})
    for _ in range(20):
        finder.step(world.cfg, world.store, world.now)
        if world.asked:
            break
    kinds = {r["category"]: r["n"] for r in world.store._run("SELECT category, COUNT(*) n FROM gameplay_found GROUP BY category", (), "all")}
    assert kinds == {"subway": 13, "minecraft": 13, "gta_mini": 12} and len(world.asked) == 1
    world.tick()
    assert not any(q.startswith((finder.WORDS["minecraft"], finder.WORDS["gta_mini"])) for _, q in world.asked) and len(world.asked) == 5
    world.now += DAY
    ask(world)
    assert [p for u, p in world.pages if u == "UU" + c[2:]] == [None, None, "50"]


def test_one_recording_shown_tall_and_wide_is_taken_once(world):
    c = "UC" + "a" * 22
    vids = [video("w" * 11, "Roblox parkour 4K", 700, 1280, 720, chan=c), video("t" * 11, "Roblox parkour vertical", 700, chan=c)]
    for order in (vids, vids[::-1]):
        finder._tables(world.store)
        world.store._run("DELETE FROM gameplay_found")
        finder._judge_all(world.cfg, world.store, "roblox", finder.WORDS["roblox"], order, {c: channel(c)}, world.now)
        assert world.states() == {"w" * 11: "found", "t" * 11: "skipped"}


# ------------------------------------------------------------------------------ outside trouble
@pytest.mark.parametrize("err", ["HTTP Error 503: Service Unavailable", "HTTP Error 429: Too Many Requests", "Read timed out.", "The read operation timed out", "HTTP Error 502: Bad Gateway"])
def test_trouble_at_youtube_means_later(err):
    assert isinstance(gameplay._refusal("ERROR: [youtube] x: " + err), gameplay.TryLater)
    assert not isinstance(gameplay._refusal("ERROR: [youtube] x: Video unavailable. This video has been removed by the uploader"), gameplay.TryLater)


def test_a_clock_that_was_ahead(world):
    one(world, video())
    world.now += 400 * DAY
    ask(world)
    world.now = MON + HOUR
    world.tick()
    assert world.view()["finder"]["next"] <= MON + 8 * DAY
    finder._put(world.cfg, run={"at": MON + 400 * DAY, "asked": True, "queries": [], "tries": 0, "fails": 1, "wait": MON + 400 * DAY})
    world.tick()
    assert not world.view()["finder"]["busy"]


@pytest.mark.parametrize("text", ["{broken", "[]", '{"run": {"at": 1}}', '{"run": 5}'])
def test_a_damaged_state_file(world, text):
    one(world, video())
    finder._file(world.cfg).write_text(text if text != '{"run": 5}' else '{"run": [5]}')
    world.view()
    ask(world)
    assert world.states() == {"v" * 11: "used"}


def test_a_left_over_folder_is_cleaned_at_the_start(world):
    d = world.cfg.data_dir / "vods" / "gameplay-20261230-000000-abcd"
    keep = world.cfg.data_dir / "vods" / "vod-1"
    for x in (d, keep):
        x.mkdir(parents=True)
        (x / "src.mp4").write_text("x")
    vod.recover(world.cfg)
    assert not d.exists() and keep.exists()


def test_block_without_the_drive_works_at_once_and_deletes_later(world):
    one(world, video())
    ask(world)
    world.stick.on = False
    assert finder.act(world.cfg, world.store, {"action": "block", "id": "v" * 11}) == {"freed": 0}
    assert not gameplay.pick(world.store, 1)
    world.stick.on = True
    world.now += DAY
    ask(world)
    assert not world.view()["sources"]
    finder.act(world.cfg, world.store, {"action": "unblock", "id": "UC" + "a" * 22})
    world.now += DAY
    ask(world)
    assert world.states() == {"v" * 11: "used"}


# ------------------------------------------------------------------------------ the page
def test_routes(api, cfg, stick):      # noqa: F811
    f = json.loads(api.get("/api/gameplay")[1])["finder"]
    assert f["on"] and [c["id"] for c in f["categories"]] == list(finder.WORDS) and all(c["on"] for c in f["categories"])
    go = lambda **b: api.post("/api/gameplay/finder", b)      # noqa: E731
    assert go(action="words", categories={"gta": {"words": " gta   drift "}, "asmr": {"words": ""}})[0] == 200
    c = {x["id"]: x for x in json.loads(api.get("/api/gameplay")[1])["finder"]["categories"]}
    assert (c["gta"]["on"], c["gta"]["words"], c["asmr"]["words"]) == (True, "gta drift", finder.WORDS["asmr"])
    for bad in ({"action": "words", "categories": ["gta"]}, {"action": "words", "categories": {"x": {"words": "a"}}}, {"action": "words", "categories": {"gta": {"words": [1]}}},
                {"action": ["now"]}, {}, {"action": "keep", "id": "x"}, {"action": "block", "id": ["x"]}):
        assert go(**bad)[0] == 400, bad
    assert go(action="now")[0] == 200 and json.loads(api.get("/api/gameplay")[1])["finder"]["busy"]
    assert go(action="stop")[0] == 200 and not json.loads(api.get("/api/gameplay")[1])["finder"]["busy"]
    assert api.post("/api/settings", {"gameplay": {"auto_find": False, "find_days": "tue_fri", "find_at": "03:30"}})[0] == 200
    assert api.post("/api/settings", {"gameplay": {"find_days": "mon_thu"}})[0] == 400


# ------------------------------------------------------------------------------ eight weeks
def test_eight_weeks(world, capsys):
    """20 clips a day. YouTube brings good, wide, copied and talking videos; the internet and the drive fail, the server restarts, the user
    removes a video and blocks a channel."""
    w, cfg, r = world, world.cfg, random.Random(7)      # noqa: F841
    truth, nr = {}, iter(range(10**6))

    def results(q, length):
        cat, out = next(c for c, x in finder.WORDS.items() if q.startswith(x)), []
        name = {"asmr": "Slime ASMR", "subway": "Subway Surfers", "minecraft": "Minecraft parkour", "gta": "GTA 5 drive", "gta_mini": "GTA 5 ramp", "roblox": "Roblox obby", "temple": "Temple Run 2"}[cat]
        for _ in range(r.randint(5, 50)):
            n, kind = next(nr), r.choices(["good", "wide", "copied", "standard", "talks", "music"], [12, 60 if length == "any" else 20, 10, 3, 8, 5])[0]
            vid = f"{n:011d}"
            truth[vid] = kind
            v = video(vid, f"{name} {n}" + (" full movie" if kind == "copied" else ""), r.randint(240, 900) if length == "any" else r.randint(20, 180), chan=f"UC{r.randint(1, 150):022d}")
            if kind == "wide":
                v["player"] = {"embedWidth": "1280", "embedHeight": "720"}
            if kind == "standard":
                v["status"]["license"] = "youtube"
            if kind in ("talks", "music"):
                w.bad[vid] = kind
            out.append(v)
        return out
    w.videos = results
    empty = again = clips = 0
    weeks, low, removed = [], 10**6, None
    for h in range(24 * 7 * 8):
        w.now = MON + h * HOUR
        day, hour = divmod(h + 12, 24)
        w.down = day in (10, 11)                         # Thursday of week 2 and the day after
        w.stick.on = not 21 <= day < 24                  # Monday to Wednesday of week 4
        if hour == 22 and day % 9 == 0:
            w.store = Store(cfg.db_path)
            vod.recover(cfg)
        if day == 30 and hour == 9:
            removed = w.view()["sources"][0]["id"]
            gameplay.remove_source(cfg, w.store, removed)
        if day == 31 and hour == 9:
            finder.act(cfg, w.store, {"action": "block", "id": w.view()["sources"][0]["id"]})
        if hour < 20:
            clips += 1
            need = 1 + (r.random() < 0.35)
            p = gameplay.pick(w.store, need, w.now) if w.stick.on else []
            empty += w.stick.on and not p
            again += sum(x["uses"] > 0 for x in p)
            w.store.add_clip(id=f"c{h}", channel="x", path="", thumb="", title="t", description="", spike={}, created_wall=w.now, status="uploaded" if r.random() < 0.9 else "pending",
                             ai_json=json.dumps(gameplay.settle(w.store, p, "", "split", "")))
            for x in p:
                assert truth.get(x["source_id"]) in ("good", "wide") and x["channel"] and "Creative" in x["license"]
        before = len(w.asked)
        w.tick()
        if len(w.asked) > before:
            assert finder._quiet(cfg, w.now)
        n = {row["id"] for row in w.store._run("SELECT id FROM gameplay_pieces", (), "all")}
        waiting = {g["id"] for row in w.store._run("SELECT ai_json FROM clips WHERE status='pending'", (), "all") for g in gameplay._pieces_of(row["ai_json"])}
        if gone := waiting - n:                          # only what the user removed
            st = w.states()
            assert all(st.get(i[2:13]) == "removed" for i in gone)
        assert len(n) <= finder.LIBRARY + finder.PIECES
        if h % 168 == 167:
            d = w.view()
            weeks.append((len(n), d["left"], round(d["days"] or 0, 1), len(w.asked), len(w.got)))
        if day > 1:
            low = min(low, w.view()["left"]) if h % 6 == 0 else low
    per_day = Counter(int(t // DAY) for t, _ in w.asked)
    assert len(set(w.got)) == len(w.got) and max(per_day.values()) <= 8 and removed not in w.states() or w.states()[removed] == "removed"
    assert {p.name for p in w.stick.dir.iterdir()} == {i + ".mp4" for i in n}
    with capsys.disabled():
        print(f"\n8 weeks, {clips} clips: weeks (pieces, unused, days, searches so far, downloads so far) {weeks}; unused at the lowest {low}, "
              f"clips without gameplay {empty}, pieces used again {again}, reasons {Counter(w.reasons().values()).most_common(6)}")
    assert empty <= 30 and weeks[-1][1] > 0


# ------------------------------------------------------------------------------ gameplay with a goal (BRIEF 51)
NO = ["No commercial use", "Free for non commercial use", "Do not monetize", "You may not use this footage", "If you want to use this, ask me first", "Use only with my written consent",
      "For educational use only", "Free to use but do not monetise it", "Not free to use", "You must not re-use this"]
# the 29 sentences of the tester
HARD = ["All credit goes to Kiloo", "\U0001f4fd by @GamerX", "Not my video", "Taken from TikTok", "I do not own this gameplay", "Clip from @GamerX", "Found on TikTok, all rights to the owner", "Re-uploaded from Tik Tok",
        "\u274c This is a re-upload, no copyright intended", "Reupload from my friend, do not strike", "Do not use my videos without my permission", "You may not use this footage in your own videos", "Do not monetize",
        "Use only with my written consent", "No commercial use", "For educational use only", "You must subscribe to use this gameplay", "Subscribe first before you use this",
        "Please put a link to my channel in your description", "Credit required: put my link in the first line of the description", "Do not download or use", "No permission to use this video",
        "You can use it only on YouTube, not on Instagram or TikTok", "Not for TikTok", "Free for non commercial use", "Don't use this without asking me", "If you want to use this, ask me first",
        "Buy the license to use this", "Voice over by me, funny commentary"]


@pytest.mark.parametrize("text", HARD)
def test_the_testers_sentences_are_refused_before_a_download(text):
    assert len(HARD) == 29 and finder.judge(video(snippet__description=text), channel(), "subway", finder.WORDS["subway"], MON) in ("the owner does not allow it", "maybe not the owner's", "someone talks")
    assert finder.judge(video(snippet__description="Subway Surfers run\n\nFree to use.\n" + text), channel(), "subway", finder.WORDS["subway"], MON)      # nor after a kind sentence


@pytest.mark.parametrize("text", NO)
def test_an_owner_who_limits_it_is_refused(text):
    assert finder.judge(video(snippet__description=text), channel(), "subway", finder.WORDS["subway"], MON) == "the owner does not allow it"


@pytest.mark.parametrize("text", ["No permission needed", "Free to use, no need to ask permission", "Subscribe for more free to use gameplay", "Link to my channel: https://youtube.com/@maker",
                                  "You can use this without asking me first", "\u274c Don't re-upload as 'No Copyright Gameplay' on any channel.", "Do not re-upload or claim the footage as your own.",
                                  "You can use this without permission", "Please credit this channel if you use this", "Do not use my videos without giving credit", "Perfect for edits, compilations", "Contact me for business",
                                  "Copyright free. Credit me: @maker", "Original gameplay recorded by me", "You can monetize your videos with it", "Footage for creators, without any copyright issues. Creative Commons / free to use"])
def test_an_owner_who_allows_it_is_not(text):
    assert finder.judge(video(snippet__description=text), channel(), "subway", finder.WORDS["subway"], MON) == ""


FREE_TEXT = "Run\nUse it in any video you like. Just credit me."


@pytest.mark.parametrize("allowed,sentence,about,ok", [
    ("yes", "Use it in any video you like.", FREE_TEXT, True), ("yes", "You may use this for everything", FREE_TEXT, False),      # it made the sentence up
    ("yes", "", FREE_TEXT, False), ("unclear", "", FREE_TEXT, False), ("unclear", "", "Run\nFree to use gameplay", True),
    ("no", "Use it in any video you like.", FREE_TEXT, False), ("no", "", "Run\nFree to use gameplay", False), ("yes", "Run", "", False)])
def test_permission_needs_the_words_of_the_owner(allowed, sentence, about, ok):
    assert finder._may({"allowed": allowed, "sentence": sentence}, about) is ok


@pytest.fixture
def looked(cfg, tmp_path, monkeypatch):
    """inspect() with made-up pictures and sound. looked.a = the AI's answer."""
    w = SimpleNamespace(a={"allowed": "unclear", "shows": "subway", "person": False, "text": False, "bars": False, "copied": False, "cut": False, "pieces": []}, sound=lambda t: (0.0, 0.0), asked=[], about="No coin challenge\nFree to use")
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: (a[-1].write_bytes(b"jpg") and "") if a[-1] != "-" else "crop=1012:1080:0:0")
    monkeypatch.setattr(senses, "unavailable_reason", lambda root=None: "")
    monkeypatch.setattr(senses, "sound_events", lambda src, start, dur, root: [dict(zip(("speech", "music"), w.sound(start + i / 2))) for i in range(int(dur * 2))])
    monkeypatch.setattr(senses, "faces", lambda *a, **k: NOBODY)
    monkeypatch.setattr(ai, "run_claude", lambda c, prompt, **k: w.asked.append(prompt) or w.a)
    w.go = lambda cat="subway", secs=600.0: finder.inspect(cfg, tmp_path / "s", (1920, 1080), secs, cat, tmp_path, about=w.about)
    return w


@pytest.mark.parametrize("cat,sound,end", [
    ("subway", lambda t: (0.9 * (t < 90), 0), "someone talks"), ("subway", lambda t: (0.9 * (30 < t < 33), 0), False), ("asmr", lambda t: (0.9 * (400 < t < 440), 0), "someone talks"),
    ("asmr", lambda t: (0, 0.9 * (t < 300)), "music"), ("asmr", lambda t: (0, 0.9 * (t < 40)), True), ("asmr", lambda t: (0, 0), False), ("subway", lambda t: (0, 0.4 * (70 < t < 72)), True)])
def test_the_whole_sound_is_heard(looked, cat, sound, end):
    looked.sound, looked.a["shows"] = sound, cat
    if isinstance(end, str):
        with pytest.raises(finder.Skip, match=end):
            looked.go(cat)
    else:
        assert looked.go(cat)[2] is end


def test_a_piece_that_begins_nearly_black_is_not_used(looked, monkeypatch):
    """Minecraft at night, 31 December: the first pieces could not be seen on a phone."""
    from PIL import Image
    light = [35, 52, 120,  60, 105, 100,  120, 30, 20,  110, 110, 110]              # three pictures of each piece

    def shot(*a):
        if a[-1] == "-":
            return "crop=1012:1080:0:0"
        Image.new("L", (170, 182), light[int(a[-1].stem[4:])]).save(a[-1])
        return ""
    monkeypatch.setattr(finder, "_ffmpeg", shot)
    assert looked.go(secs=120.0)[1] == {0}


def test_the_face_finder_does_not_refuse_what_was_looked_at_by_eye(looked, cfg, tmp_path, monkeypatch):
    """It sees faces in the rings of soap films. The AI is still asked about people."""
    monkeypatch.setattr(senses, "faces", lambda *a, **k: [{"faces_n": 1, "faces": [{"box": (0.4, 0.4, 0.2, 0.2)}]}])
    looked.a["shows"] = "asmr"
    look = lambda known: finder.inspect(cfg, tmp_path / "s", (1080, 1152), 60.0, "asmr", tmp_path, free=True, known=known)      # noqa: E731
    monkeypatch.setattr(finder, "_kept", lambda size: None)
    monkeypatch.setattr(finder, "_ffmpeg", lambda *a: (a[-1].write_bytes(b"jpg") and "") if a[-1] != "-" else "crop=1080:1152:0:0")
    with pytest.raises(finder.Skip, match="shows a person"):
        look(False)
    assert look(True)[1] == set()
    looked.a["person"] = True
    with pytest.raises(finder.Skip, match="shows a person"):
        look(True)


def test_what_happens_in_each_piece(looked):
    looked.a.update(pieces=[["challenge", 9, "b", False], ["power", 7, "c", False], ["flying", 5, "z", False], "odd", ["plain", 3, "a", True]], season="winter", player=[0.4, 0.9])
    _, menus, _, more = looked.go(secs=150.0)
    assert [p[0] for p in more["pieces"]] == ["challenge", "power", "plain", "plain", "plain"] and menus == {4}
    assert more["pieces"][0][2] == pytest.approx(13.5) and more["season"] == "winter" and more["player"] == [0.4, 0.9]
    assert len(looked.asked) == 1 and "No coin challenge" in looked.asked[0] and "5 pieces" in looked.asked[0]
    looked.about = "Fun run\nFree to use, the best challenge videos"
    assert looked.go(secs=150.0)[3]["pieces"][0][0] == "plain"      # the title names no challenge
    looked.a.update(season="rain", player=[0.9, 0.1])
    assert (looked.go(secs=150.0)[3]["season"], looked.go(secs=150.0)[3]["player"]) == ("", None)


def test_without_an_answer_nothing_is_taken(looked):
    for wrong in ({"allowed": "maybe"}, {"pieces": None}, {"text": "no"}):
        old, looked.a = looked.a, {**looked.a, **wrong}
        with pytest.raises(gameplay.TryLater):
            looked.go()
        looked.a = old
    looked.a["allowed"] = "no"
    with pytest.raises(finder.Skip, match="does not allow"):
        looked.go()


def test_wide_first_then_a_challenge(world):
    names = {"p": ("Subway Surfers tall", 720, 1280), "w": ("Subway Surfers wide", 1280, 720), "c": ("Subway Surfers no coin challenge", 1280, 720)}
    vs = [video(k * 11, t, secs=65, w=w, h=h, chan="UC" + k * 22) for k, (t, w, h) in names.items()]
    world.videos = lambda q, length: vs if q.startswith("subway") else []
    ask(world)
    assert world.loaded == ["c" * 11, "w" * 11, "p" * 11]


def test_a_part_that_broke_off_is_loaded_again(world, monkeypatch):
    one(world, video(secs=4000))
    real, n = gameplay._download, []

    def short(c, ctl, vid, meta, work):
        n.append(1)
        real(c, ctl, vid, meta, work)
        if len(n) == 1:
            (work / "src.mp4").write_text(json.dumps([44, *meta["size"]]))
        return work / "src.mp4"
    monkeypatch.setattr(gameplay, "_download", short)
    ask(world)
    assert not world.view()["sources"]
    world.now += 700
    world.tick()
    assert len(n) == 2 and world.view()["left"] == finder.PIECES and world.states()["v" * 11] == "used"


def test_a_full_disk_does_not_lose_a_video(world, monkeypatch):
    one(world, video(secs=600))
    real = gameplay._download
    monkeypatch.setattr(gameplay, "_download", lambda *a: (_ for _ in ()).throw(gameplay.TryLater("The server disk is too full for this download.")))
    ask(world)
    for _ in range(72):
        world.now += HOUR
        world.tick()
    assert not world.view()["sources"]
    monkeypatch.setattr(gameplay, "_download", real)
    for _ in range(24 * 8):
        world.now += HOUR
        world.tick()
    assert world.states()["v" * 11] == "used"


def test_block_and_unblock_with_the_drive_out(world):
    one(world, video(secs=300))
    ask(world)
    n = world.view()["left"]
    world.stick.on = False
    finder.act(world.cfg, world.store, {"action": "block", "id": "v" * 11})
    assert world.view()["sources"][0]["blocked"] and not gameplay.pick(world.store, 1, world.now)
    finder.act(world.cfg, world.store, {"action": "unblock", "id": "UC" + "a" * 22})
    world.stick.on = True
    world.tick()
    v = world.view()
    assert v["left"] == n and not v["sources"][0]["blocked"] and world.states()["v" * 11] == "used"


def test_subway_surfers_are_filled_first_then_two_thirds(world):
    vs = [video(f"{c}{i:010d}", f"{name} {i}", secs=360, chan=f"UC{c}{i:021d}") for c, name in (("s", "Subway Surfers"), ("m", "Minecraft parkour")) for i in range(30)]
    world.videos = lambda q, length: vs[:30] if q.startswith(finder.WORDS["subway"]) else vs[30:] if q.startswith(finder.WORDS["minecraft"]) else []
    ask(world)
    order = "".join(i[0] for i in world.loaded)
    n = finder._stock(world.store)
    assert order.startswith("sssssm") and 0.6 <= n["subway"] / (n["subway"] + n["minecraft"]) <= 0.75 and world.asked[0][1].startswith(finder.WORDS["subway"]), (order, n)


def test_a_full_week_without_subway_surfers_gets_only_those(world):
    fill(world.cfg, world.store, world.stick, mine=("gta", 180), calm=("asmr", 25))
    vs = [video(f"{c}{i:010d}", f"{name} {i}", secs=660, chan=f"UC{c}{i:021d}") for c, name in (("s", "Subway Surfers"), ("m", "Minecraft parkour")) for i in range(2)]
    world.videos = lambda q, length: vs
    ask(world)
    assert [i[0] for i in world.loaded] == ["s", "s"] and world.view()["finder"]["busy"] is False


def test_our_old_days_become_every_day(tmp_path):
    from clipper import config
    old = tmp_path / "config.toml"
    text = Path("config.example.toml").read_text(encoding="utf-8")
    old.write_text(text.replace('find_days = "daily"', 'find_days = "mon_thu"'), encoding="utf-8")
    assert "mon_thu" in old.read_text(encoding="utf-8") and config.load(old, overrides=False).gameplay.find_days == "daily"


def test_a_state_file_without_the_next_time(world):
    finder._put(world.cfg, plan="daily 21:00")
    assert finder.step(world.cfg, world.store, world.now) is False and finder._state(world.cfg)["next"] > world.now


def test_one_tap_switches_a_kind_off(world, tmp_path):
    fill(world.cfg, world.store, world.stick, aaa=("asmr", 3), sss=("subway", 3))
    world.view()
    finder.act(world.cfg, world.store, {"action": "kind", "id": "asmr", "on": False})
    got = [gameplay.take(world.cfg, world.store, 10, tmp_path)[0][0]["category"] for _ in range(5)]
    assert set(got) == {"subway"} and not {c["id"]: c["on"] for c in world.view()["finder"]["categories"]}["asmr"]
    finder.act(world.cfg, world.store, {"action": "kind", "id": "subway", "on": False})
    assert gameplay.take(world.cfg, world.store, 10, tmp_path) == ([], gameplay.KINDS_OFF)
    finder.act(world.cfg, world.store, {"action": "kind", "id": "asmr", "on": True})
    assert gameplay.take(world.cfg, world.store, 10, tmp_path)[0][0]["category"] == "asmr"
    with pytest.raises(gameplay.GameplayError):
        finder.act(world.cfg, world.store, {"action": "kind", "id": "nope", "on": True})


def test_results_per_kind(world):
    for i in range(4):
        world.store._run("INSERT INTO clips(id, ai_json) VALUES(?,?)", (f"c{i}", json.dumps({"gameplay": [{"category": "ASMR" if i < 3 else "Minecraft"}]})))
        world.store._run("INSERT INTO results(video_id, clip_id, account_id, age, views) VALUES(?,?,'a',48,?)", (f"y{i}", f"c{i}", 100 * (i + 1)))
    world.store._run("INSERT INTO insights(video_id, clip_id, numbers) VALUES('y0','c0','{\"averageViewPercentage\": 61.5}')")
    k = {c["id"]: c for c in world.view()["finder"]["categories"]}
    assert (k["asmr"]["posts"], k["asmr"]["views"], k["asmr"]["watched"]) == (3, 200, 62) and k["minecraft"]["watched"] is None and k["gta"]["posts"] == 0


def test_the_shared_reader_takes_the_answer_about_free_videos():
    """Real answers of 31 December were thrown away: "no JSON in claude reply"."""
    from clipper import ai
    assert ai.extract_json('{"good": [[2, 6, "making feed pellets"]]}') == {"good": [[2, 6, "making feed pellets"]]}
    assert ai.extract_json('{"good": []}') == {"good": []}
    example = next(x for x in finder.PROMPT.splitlines() if x.startswith('{"allowed"'))
    assert ai.extract_json(example)["allowed"] == "unclear"
    assert ai.extract_json('{"other": 1}') is None


def test_roblox_is_searched_only_with_the_users_own_words(world):
    ask(world)
    assert world.asked and not any("roblox" in q for _, q in world.asked)
    finder._put(world.cfg, words={"roblox": "my own roblox"})
    world.now += 2 * DAY
    ask(world)
    assert any(q.startswith("my own roblox") for _, q in world.asked)
