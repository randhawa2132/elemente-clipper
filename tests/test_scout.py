"""Automatic streamers: a fake YouTube, fake speech and a fake clock. No network, no AI."""
from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import os
import random
import re
import subprocess
import time
import wave
from collections import Counter
from datetime import datetime, timezone

import pytest

from clipper import growth, config as C, names, niches, scout, trends
from clipper.store import Store

DAY, START = 86400.0, 1_800_000_000.0
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


class World:
    """`people`: name -> {fans, every (days between streams, None = never), lang, posted_by (clip channels a day), views, title, text, kind}."""

    def __init__(self, cfg, monkeypatch, people=(), rows=()):
        self.cfg, self.now, self.calls, self.heard, self.dead = cfg, START, Counter(), 0, False
        monkeypatch.setattr(time, "time", lambda: self.now)
        monkeypatch.setattr(trends, "api_key", lambda c: "k" * 30)
        monkeypatch.setattr(trends, "_api", self.api)
        self.store, self.people, self.n = Store(cfg.db_path), {}, 0
        self.ids = {n: e["channel_id"] for n, e in names.load(cfg, niches.get(cfg, "indian-gaming")).items()}
        for n, p in dict(people).items():
            self.person(n, **p)
        if rows:
            C.write_stream_entries(list(rows))
        self.trend()
        self.status()

    def person(self, name, **p):
        h = scout._flat(name)
        i = len(self.people)
        self.people[name] = {"id": self.ids.get(name) or f"UC{i:022d}", "handle": h, "title": name, "fans": 2_000_000, "every": 2, "lang": "hi", "posted_by": 4,
                             "views": 1000, "text": "", "kind": "20", "until": 1e12, **p}

    def trend(self):
        items = [{"is_short": True, "views": 90_000, "title": f"{n} funny moment", "channel_id": f"clips-{n}-{k}"}
                 for n, p in self.people.items() for k in range(p["posted_by"])]
        trends._save_snapshot(self.cfg, iso(self.now), items)
        C.write_json_atomic(trends._p(self.cfg, "latest.json"), {"ran_at": iso(self.now), "status": "applied"})

    def status(self, live=(), queue=0):
        C.write_json_atomic(self.cfg.data_dir / "status.json", {"updated": self.now, "live": [{"key": k} for k in live], "queue": queue, "busy_workers": 0})

    def _res(self, p):
        return {"id": p["id"], "snippet": {"title": p["title"], "customUrl": "@" + p["handle"], "description": p["text"]}, "statistics": {"subscriberCount": str(p["fans"])}}

    def _streams(self, p):
        if not p["every"]:
            return []
        t, out = min(self.now, p["until"]) // DAY * DAY, []
        while t > self.now - 40 * DAY:
            if int(t // DAY) % p["every"] == 0 and t + 4 * 3600 < self.now:
                out.append(t)
            t -= DAY
        return out

    def api(self, key, endpoint, q):
        self.calls[endpoint] += 1
        if endpoint == "search":
            w = q["q"].lower()
            return {"items": [{"id": {"channelId": p["id"]}} for p in self.people.values() if w in p["title"].lower()]}
        if endpoint == "channels":
            ids = q.get("id", "").split(",")
            return {"items": [self._res(p) for p in self.people.values() if p["id"] in ids or "@" + p["handle"] == q.get("forHandle", "").lower()]}
        if endpoint == "channelSections":
            return {"items": [{"contentDetails": {"channels": p["links"]}} for p in self.people.values() if p["id"] == q["channelId"] and p.get("links")]}
        if endpoint == "playlistItems":
            p = next(p for p in self.people.values() if p["id"][2:] == q["playlistId"][2:])
            return {"items": [{"contentDetails": {"videoId": f"{p['id'][-3:]}-{int(t // DAY):07d}", "videoPublishedAt": iso(t)}} for t in self._streams(p)] + [{"contentDetails": {"videoId": p["id"][-3:] + "-upload"}}]}
        out = []
        for v in q["id"].split(","):
            if v.startswith("post"):
                c = self.store._run("SELECT * FROM clips WHERE video_id=?", (v,), "one")
                p = next(p for p in self.people.values() if "youtube-" + p["handle"] == c["stream_key"])
                out.append({"id": v, "snippet": {"publishedAt": iso(c["uploaded_wall"]), "channelId": "UC" + "o" * 22}, "statistics": {"viewCount": str(p["views"] + int(v[4:]) % 7)}})
            else:
                p = next(p for p in self.people.values() if p["id"][-3:] == v[:3])
                if v.endswith("-upload"):
                    out.append({"id": v, "snippet": {"categoryId": p["kind"]}, "contentDetails": {"duration": "PT9M"}})
                    continue
                out.append({"id": v, "snippet": {"categoryId": p["kind"]}, "contentDetails": {"duration": "PT3H"}, "statistics": {"viewCount": "90000"},
                            "liveStreamingDetails": {"actualStartTime": iso(int(v[4:]) * DAY), "actualEndTime": iso(int(v[4:]) * DAY + 10800)}})
        return {"items": out}

    def sampler(self, vid, at, wav):
        assert 0 < at < 10800
        wav.write_text(vid)

    def transcriber(self, cfg, wav):
        self.heard += 1
        if self.dead:
            return {"words": 0}
        p = next(p for p in self.people.values() if p["id"][-3:] == wav.read_text()[:3])
        lang = p["lang"][self.heard % len(p["lang"])] if isinstance(p["lang"], list) else p["lang"]
        return {"lang": lang or "en", "sure": 0.95 if lang else 0.3, "words": 40 if lang else 2}

    def look(self):
        return scout.look(self.cfg, self.store, self.now, self.sampler, self.transcriber)

    def rows(self):
        return C.read_stream_entries(self.cfg)[0]

    def on(self):
        return [r.get("name") or r["url"].split("@")[1] for r in self.rows() if r["enabled"]]

    def log(self):
        return [(x["kind"], x["name"]) for x in reversed(scout.view(self.cfg)["log"])]

    def clip(self, key, posted=True, score=7, lang="hi", at=None):
        self.n += 1
        self.store.add_clip(f"c{self.n}", key, "x.mp4", "", "t", "d", {}, created_wall=at or self.now, stream_key=key, score=score, ai_json=json.dumps({"heard": {"lang": lang, "sure": .95}}))
        if posted:
            self.store._run("UPDATE clips SET status='uploaded', video_id=?, uploaded_wall=? WHERE id=?", (f"post{self.n:07d}", at or self.now, f"c{self.n}"))


NAMES = ["Techno Gamerz", "Mythpat", "Raistar", "Total Gaming", "Gyan Gaming", "Live Insaan", "Triggered Insaan", "Payal Gaming", "Arpit Bala", "Tanmay Bhat", "Samay Raina"]


def mine(n, **kw):
    return {"url": f"https://www.youtube.com/@mine{n}", "lang": "hi", "star": False, "enabled": True, **kw}


@pytest.fixture
def world(cfg, monkeypatch):
    C.update_settings({"niche": {"default": "indian-gaming"}}, cfg.path)
    C.refresh(cfg)
    return lambda *a, **kw: World(cfg, monkeypatch, *a, **kw)


# ---------------------------------------------------------------- choosing
def test_first_selection_fills_all_places_and_says_why(world):
    w = world({n: {"posted_by": 12 - i} for i, n in enumerate(NAMES)})
    C.write_stream_entries([mine(1), mine(2, enabled=False)])
    assert w.look()
    rows = w.rows()
    assert w.on() == ["mine1", *NAMES[:7]] and rows[0] == mine(1) and "by" not in rows[0]
    r = rows[2]
    assert (r["by"], r["lang"], r["niche"], r["star"]) == ("auto", "hi", "indian-gaming", False)
    assert re.fullmatch(r"12 channels had a popular Short about them in the week before [A-Z][a-z]+ \d+\. Live [67] times in 14 days\. Speaks Hindi\.", r["why"])
    assert len(w.log()) == 7 and w.heard == 14          # two clear samples are enough
    w.look()
    assert len(w.on()) == 8 and w.heard == 14


@pytest.mark.parametrize("change, why", [
    ({"lang": "te"}, "They speak Telugu."), ({"lang": None}, "could not tell"), ({"lang": ["ur", "ur"]}, "could not tell"),
    ({"every": None}, "No live stream"), ({"until": START - 16 * DAY}, "No live stream"), ({"kind": "10"}, "something else"),
    ({"text": "Please do not re-upload my videos"}, "does not want clips")])
def test_one_no_is_enough(world, change, why):
    w = world({"Mythpat": change})
    w.look()
    assert not [r for r in w.rows() if r.get("by") == "auto"]
    no, = scout.view(w.cfg)["no"]
    assert why in no["why"]
    calls = sum(w.calls.values())
    w.look()
    assert sum(w.calls.values()) == calls               # not asked again for a while


def test_one_viral_video_is_not_popularity(world):
    w = world({"Mythpat": {"posted_by": 1}})
    w.look()
    assert not w.calls and not w.log()


def test_hindi_with_some_english_is_hindi(world):
    w = world({"Mythpat": {"lang": ["hi", "en"]}})
    w.look()
    assert [r["lang"] for r in w.rows() if r.get("by")] == ["hi"]


@pytest.mark.parametrize("row", [{"url": "https://www.twitch.tv/mythpat"}, {"url": "https://www.youtube.com/channel/UCx6F-rETGiz7xf_vkMmX2yQ"}, {"url": "https://www.youtube.com/@other", "name": "Mythpat"}])
@pytest.mark.parametrize("enabled", [True, False])
def test_nobody_twice_and_never_who_the_user_switched_off(world, row, enabled):
    w = world({"Mythpat": {}}, [{**row, "enabled": enabled}])
    w.look()
    assert len(w.rows()) == 1


def test_no_answer_decides_nothing(world):
    w = world({"Mythpat": {}})
    w.dead = True
    assert not w.look() and not w.log() and not scout.view(w.cfg)["no"]
    w.dead = False
    assert w.look() and w.log() == [("added", "Mythpat")]


def test_speech_is_limited(world):
    w = world({n: {"lang": None} for n in NAMES})
    for _ in range(5):
        w.look()
    assert w.heard == scout.SPEECH_DAY / scout.SAMPLE_S
    for _ in range(7):
        w.now += DAY * .99
        w.trend()
        w.look()
    assert w.heard <= scout.SPEECH_WEEK / scout.SAMPLE_S


def test_the_switch(world):
    w = world({"Mythpat": {}})
    w.cfg.scout.enabled = False
    w.look()
    assert not w.log() and not w.heard
    scout._next = 0
    assert not scout._due(w.cfg, w.now)


def test_another_setup_starts_its_own_selection(world, monkeypatch):
    w = world({"Mythpat": {}})
    w.look()
    aud = {**scout.audience.current(w.cfg), "id": "gaming", "hears": ["te"]}
    monkeypatch.setattr(scout.audience, "current", lambda cfg: aud)
    assert not scout.view(w.cfg)["log"] and not scout._load(w.cfg).get("filled")


# ---------------------------------------------------------------- taking out
def grown(w, days=30):
    """Everybody has been watched for a while, and the others deliver."""
    w.look()
    w.now += days * DAY
    w.trend()
    w.status()


def deliver(w, names, n=24):
    for name in names:
        for i in range(n):
            w.clip("youtube-" + scout._flat(name), at=w.now - (3 + i / 2) * DAY)


def test_weak_views_remove_an_automatic_one(world):
    w = world({n: {"posted_by": 9 - i} for i, n in enumerate(NAMES[:8])})
    grown(w)
    w.people["Raistar"]["views"] = 90
    deliver(w, NAMES[:8])
    w.look()
    assert ("removed", "Raistar") in w.log() and "Raistar" not in w.on() and len(w.on()) == 7
    assert "24 of 24 videos got less than half" in scout.view(w.cfg)["log"][0]["why"]


def test_few_posts_or_small_difference_prove_nothing(world):
    w = world({n: {"posted_by": 9 - i} for i, n in enumerate(NAMES[:8])})
    grown(w)
    w.people["Raistar"]["views"], w.people["Mythpat"]["views"] = 90, 700
    deliver(w, [n for n in NAMES[:8] if n != "Raistar"])
    deliver(w, ["Raistar"], 19)
    w.look()
    assert len(w.on()) == 8


@pytest.mark.parametrize("row, on", [({}, False), ({"star": True}, True), ({"keep_until": START + 60 * DAY}, True)])
def test_the_users_own_are_only_switched_off(world, row, on):
    w = world({n: {} for n in NAMES[:7]}, [mine(1, **row)])
    w.person("mine1", every=None)
    grown(w)
    deliver(w, NAMES[:7])
    w.look()
    r = w.rows()[0]
    assert r["enabled"] is on
    if on:
        return
    assert r["off_why"] == "No usable clip in the last 21 days."
    key = C.entry_key(r)
    scout.change(w.cfg, w.store, "update", key, fields={"enabled": True})
    w.now += 29 * DAY
    w.trend(), w.status(), deliver(w, NAMES[:7])
    w.look()
    assert w.rows()[0]["enabled"] and "off_why" not in w.rows()[0]


@pytest.mark.parametrize("status", [{"live": ["youtube-raistar"]}, {"queue": 1}, None])
def test_never_during_a_recording_or_a_cut(world, status):
    w = world({n: {} for n in NAMES[:8]})
    grown(w)
    deliver(w, [n for n in NAMES[:8] if n != "Raistar"])
    if status is None:
        (w.cfg.data_dir / "status.json").unlink()
    else:
        w.status(**status)
    w.look()
    assert "Raistar" in w.on()
    w.status()
    w.look()
    assert "Raistar" not in w.on()


def test_never_below_four(world):
    w = world({n: {} for n in NAMES[:4]})
    grown(w)
    deliver(w, NAMES[:3])
    w.look()
    assert len(w.on()) == 4


def test_nobody_is_weak_when_clipper_itself_stood_still(world):
    w = world({n: {} for n in NAMES[:8]})
    grown(w, 40)
    w.look()
    assert not [x for x in w.log() if x[0] != "added"]


def test_wrong_language_in_the_clips(world):
    w = world({n: {} for n in NAMES[:8]})
    w.look()
    for i in range(10):
        w.now += 3600 if i % 5 else DAY
        w.clip("youtube-raistar", lang="pa" if i % 5 < 3 else "hi", posted=False)
    w.now += 8 * DAY
    w.trend(), w.status()
    w.look()
    assert ("removed", "Raistar") in w.log()
    assert "Punjabi" in next(x for x in scout.view(w.cfg)["log"] if x["kind"] == "removed")["why"]


# ---------------------------------------------------------------- 8 weeks
def test_eight_weeks(world, monkeypatch, caplog):
    """Good, weak, silent and wrong-language channels, one run a day as in the app. Printed with -s."""
    r = random.Random(3)
    w = world({"Techno Gamerz": {"posted_by": 9}, "Mythpat": {"posted_by": 8}, "Raistar": {"posted_by": 7, "views": 80},
               "Total Gaming": {"posted_by": 6, "lang": "te"}, "Gyan Gaming": {"posted_by": 5, "until": START + 5 * DAY},
               "Live Insaan": {"posted_by": 4}, "Payal Gaming": {"posted_by": 0}, "Arpit Bala": {"posted_by": 0}, "Tanmay Bhat": {"posted_by": 0, "lang": None}},
              [mine(1, star=True), mine(2), mine(3), mine(4, enabled=False)])
    w.person("mine1", every=None)
    w.person("mine2", views=60)
    w.person("mine3")
    w.person("mine4")
    monkeypatch.setattr(scout.look, "__defaults__", (None, w.sampler, w.transcriber, True))
    sizes, weeks = [], []
    for day in range(56):
        if day == 14:
            w.people["Payal Gaming"]["posted_by"] = w.people["Arpit Bala"]["posted_by"] = w.people["Tanmay Bhat"]["posted_by"] = 6
        if day == 20:
            w.people["Live Insaan"]["lang"] = "pa"
        w.now = START + day * DAY + 8 * 3600
        w.trend()
        by = {scout._flat(n): p for n, p in w.people.items()}
        for row in w.rows():
            p = by[row["url"].split("@")[1]]
            if row["enabled"] and p["every"] and w.now < p["until"] and day % p["every"] == 0:
                for _ in range(2):
                    w.clip("youtube-" + p["handle"], score=r.choice([5, 6, 8]), lang=p["lang"], posted=p["lang"] == "hi", at=w.now - 3600)
        w.status(live=["youtube-technogamerz"] if day % 2 else [])
        scout._next = 0
        scout.idle(w.cfg, w.store)
        sizes.append(len(w.on()))
        weeks += [(day, x["kind"], x["name"], x["why"]) for x in scout.view(w.cfg)["log"] if x["at"] == w.now]
    for x in weeks:
        print("day %d: %s %s: %s" % x)
    print("watched:", sizes, "speech samples:", w.heard, "calls:", dict(w.calls))
    assert "failed" not in caplog.text
    names = [(k, n) for _d, k, n, _w in weeks]
    assert max(sizes) <= 8 and min(sizes) >= 4
    first = {d for d, *_ in weeks if d == 0}
    later = [d for d, *_ in weeks if d not in first]
    assert all(sum(a <= d < a + 7 for d in later) <= 2 for a in range(56))
    assert ("removed", "Raistar") in names and ("removed", "Gyan Gaming") in names and ("removed", "Live Insaan") in names and ("off", "mine2") in names
    assert ("added", "Payal Gaming") in names and ("added", "Arpit Bala") in names
    assert not {"Total Gaming", "Tanmay Bhat"} & {n for _k, n in names}
    assert {"mine1", "mine3", "Techno Gamerz", "Mythpat"} <= set(w.on())
    assert [r["url"][-5:] for r in w.rows()][:4] == ["mine1", "mine2", "mine3", "mine4"] and not w.rows()[3]["enabled"]


# ---------------------------------------------------------------- the file
def test_a_crash_at_any_write_leaves_a_whole_list_and_a_true_log(world, monkeypatch):
    real = os.replace
    for stop in range(1, 12):
        w = world({"Mythpat": {}, "Raistar": {}}, [mine(1), mine(2)])
        for f in w.cfg.data_dir.glob("scout-*"):
            f.unlink()
        n = 0

        def crash(a, b):
            nonlocal n
            if "streams.json" in str(b) or "scout-" in str(b):
                n += 1
                if n == stop:
                    raise KeyboardInterrupt
            return real(a, b)
        monkeypatch.setattr(os, "replace", crash)
        try:
            w.look()
        except KeyboardInterrupt:
            pass
        monkeypatch.setattr(os, "replace", real)
        rows = json.loads(C.streams_path().read_text())
        assert rows[:2] == [mine(1), mine(2)]
        auto = [r["name"] for r in rows[2:]]
        assert sorted(n for _k, n in w.log()) == sorted(auto)
        w.look()
        assert sorted(w.on()) == ["Mythpat", "Raistar", "mine1", "mine2"] and len(w.log()) == 2


def test_a_damaged_file_comes_back_from_the_copy(world):
    w = world({}, [mine(1)])
    C.add_stream(w.cfg, "https://www.youtube.com/@two", {})
    for bad in ("", "[{", "{}"):
        C.streams_path().write_text(bad)
        assert w.on() == ["mine1"]
        assert C.load(str(w.cfg.path)).streams == [mine(1)["url"]]
        C.add_stream(w.cfg, "https://www.youtube.com/@two", {})
        assert json.loads(C._backup_path().read_text()) == [mine(1)] and w.on() == ["mine1", "two"]
        C.delete_stream(w.cfg, "youtube-two")
        C.add_stream(w.cfg, "https://www.youtube.com/@two", {})


def _add(path, who):
    c = C.load(path)
    for i in range(10):
        C.add_stream(c, f"https://www.youtube.com/@{who}{i:02d}", {})


def test_two_processes_lose_nothing(world):
    w = world({}, [mine(1)])
    ps = [multiprocessing.get_context("fork").Process(target=_add, args=(str(w.cfg.path), x)) for x in ("aaa", "bbb", "ccc")]
    [p.start() for p in ps], [p.join() for p in ps]
    assert len(w.rows()) == 31


# ---------------------------------------------------------------- the user's side
def test_the_page_adds_and_makes_room(world, api):
    w = world({n: {"posted_by": 9 - i} for i, n in enumerate(NAMES[:8])})
    w.look()
    w.person("Naya Banda", lang="te", posted_by=0)
    s, t = api.post("/api/streams", {"action": "find", "text": "naya banda"})
    f, = json.loads(t)["found"]
    assert s == 200 and f["fans"] == 2_000_000 and not f["watched"] and not f["note"]
    assert json.loads(api.post("/api/streams", {"action": "find", "text": "https://youtube.com/@mythpat"})[1])["found"][0]["watched"]
    s, t = api.post("/api/streams", {"action": "add", "url": f["url"], "name": f["name"], "lang": ""})
    d = json.loads(t)
    assert s == 200 and "Taken out to make room: " in d["message"] and d["scout"]["on"] == 8
    assert scout._due(w.cfg, w.now)
    w.look()
    row = next(x for x in json.loads(api.get("/api/streams")[1])["streams"] if x["name"] == "Naya Banda")
    assert row["enabled"] and not row["auto"] and row["lang"] == "te" and "They speak Telugu" in row["note"]


def test_full_with_the_users_own(world, api):
    w = world({}, [mine(i) for i in range(8)] + [mine(9, enabled=False)])
    for body in ({"action": "add", "url": "https://www.twitch.tv/x1"}, {"action": "update", "key": "youtube-mine9", "changes": {"enabled": True}}):
        s, t = api.post("/api/streams", body)
        assert s == 400 and "Switch one off first" in t
    assert len(w.on()) == 8


def test_a_switch_works_while_a_clip_is_being_cut(world, api):
    """On 31 December every switch was refused for as long as any clip was in the making, and with a busy stream that is most of the time."""
    w = world({n: {"posted_by": 9 - i} for i, n in enumerate(NAMES[:7])}, [mine(1), mine(2, enabled=False)])
    w.look()
    assert len(w.on()) == 8 and scout._status(w.cfg)
    auto = [C.entry_key(r) for r in w.rows() if scout._auto(r)]
    for i, k in enumerate(auto[:-1]):               # all but one recorded a short time ago: their moments may still wait
        f = w.cfg.data_dir / "sessions" / k / "1" / "a.ts"
        f.parent.mkdir(parents=True)
        f.write_text("")
        os.utime(f, (time.time() - 120 * (i + 1),) * 2)
    C.write_json_atomic(w.cfg.data_dir / "status.json", {"updated": time.time(), "live": [], "queue": 1, "busy_workers": 2})
    s, t = api.post("/api/streams", {"action": "update", "key": "youtube-mine2", "changes": {"enabled": True}})
    d = json.loads(t)
    assert s == 200 and d["message"].startswith("Mine2 is on. It works") and "Taken out to make room: " in d["message"], t[:300]
    assert "mine2" in w.on() and auto[-1] not in [C.entry_key(r) for r in w.rows()] and set(auto[:-1]) <= {C.entry_key(r) for r in w.rows()}
    s, t = api.post("/api/streams", {"action": "update", "key": "youtube-mine2", "changes": {"enabled": False}})
    assert s == 200 and json.loads(t)["message"].startswith("Mine2 is off.") and "mine2" not in w.on()
    api.post("/api/streams", {"action": "add", "url": "https://www.youtube.com/@mine3"})
    s, t = api.post("/api/streams", {"action": "update", "key": "youtube-mine2", "changes": {"enabled": True}})
    assert s == 400 and "Switch one off first" in t and "mine2" not in w.on()


def test_who_the_user_removes_is_not_chosen_again(world):
    w = world({"Mythpat": {}}, [mine(1)])
    w.look()
    scout.change(w.cfg, w.store, "delete", "youtube-mythpat")
    w.now += 100 * DAY
    w.trend()
    w.look()
    assert "Mythpat" not in w.on()


def test_find_without_a_key_and_nonsense(world, api, monkeypatch):
    world({})
    monkeypatch.setattr(trends, "api_key", lambda c: None)
    assert json.loads(api.post("/api/streams", {"action": "find", "text": "twitch.tv/abc"})[1])["found"][0]["url"] == "https://www.twitch.tv/abc"
    assert json.loads(api.post("/api/streams", {"action": "find", "text": "@somebody"})[1])["found"][0]["name"] == "somebody"
    for bad in ("carry", "", "x", 5, None, "https://", "ftp://a.b/c"):
        assert api.post("/api/streams", {"action": "find", "text": bad})[0] == 400


# ---------------------------------------------------------------- the real sampler and transcriber, with stand-ins for the network
def test_sample_cuts_thirty_seconds_of_mono(tmp_path, monkeypatch):
    monkeypatch.setattr("clipper.ytproxy.proxy_url", lambda: "http://127.0.0.1:9")
    long, real = tmp_path / "long.wav", C.find_bin("ffmpeg")
    subprocess.run([real, "-v", "error", "-f", "lavfi", "-i", "sine=d=60", "-ac", "2", str(long)], check=True)
    for name, body in (("yt-dlp", "echo https://x.invalid/a"), ("ffmpeg", f'echo "$@" > {tmp_path}/said; set -- "${{@:1:3}}" "${{@:6}}"; exec {real} "${{@/https:\\/\\/x.invalid\\/a/{str(long).replace("/", chr(92) + "/")}}}"')):
        (tmp_path / name).write_text("#!/bin/bash\n" + body + "\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setattr(C, "find_bin", lambda n: str(tmp_path / n))
    out = tmp_path / "a.wav"
    scout.sample("v" * 11, 10, out)
    assert "-http_proxy http://127.0.0.1:9 -ss 10 -i https://" in (tmp_path / "said").read_text()       # IPv6 gets 403 here
    with wave.open(str(out)) as f:
        assert (f.getnchannels(), f.getframerate(), round(f.getnframes() / f.getframerate())) == (1, 16000, 30)
    (tmp_path / "yt-dlp").write_text("#!/bin/bash\necho private >&2; exit 1\n")
    with pytest.raises(RuntimeError, match="private"):
        scout.sample("v" * 11, 10, out)


def test_listen_never_uses_ai_and_tells_no_answer_from_music(cfg, tmp_path, monkeypatch):
    from clipper import captions
    monkeypatch.setattr(captions, "_elevenlabs_key", lambda: "k")
    monkeypatch.setattr(cfg.captions, "whisper_bin", "no-such-whisper")
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    ok = {"language_code": "hin", "language_probability": .97, "words": [{"text": "भाई", "type": "word", "start": 0, "end": 1}]}
    for answer, want in ((ok, ("hi", .97, 1)), ({"language_code": "eng", "language_probability": .2, "words": []}, ("en", .2, 0))):
        monkeypatch.setattr("urllib.request.urlopen", lambda *a, _d=answer, **k: contextlib.nullcontext(io.BytesIO(json.dumps(_d).encode())))
        got = scout.listen(cfg, wav)
        assert (got["lang"], got["sure"], got["words"]) == want
        wav.write_bytes(b"y")

    def down(*a, **k):
        raise OSError("down")
    monkeypatch.setattr("urllib.request.urlopen", down)
    wav.write_bytes(b"z")
    assert "lang" not in scout.listen(cfg, wav)


# ---------------------------------------------------------------- findings of the first review
def test_one_stream_without_sound_does_not_stop_the_others(world):
    w = world({n: {"posted_by": 12 - i} for i, n in enumerate(NAMES[:4])})
    bad, tries = w.people["Techno Gamerz"]["id"][-3:], []

    def sampler(vid, at, wav):
        if vid[:3] == bad and w.now < START + 1.5 * DAY:
            tries.append(vid)
            raise RuntimeError("members only")
        wav.write_text(vid)
    for h in range(50):
        w.trend()
        scout.look(w.cfg, w.store, w.now, sampler, w.transcriber)
        if h == 0:
            assert w.on() == NAMES[1:4] and w.heard == 6
        w.now += 3600
    assert len(tries) == 4 and len({*tries}) > 2 and set(w.on()) == set(NAMES[:4])          # both of their streams, once a day, and still part of the first selection


@pytest.mark.parametrize("title", ["Triggered Insaan Live", "Triggered Insaan"])
@pytest.mark.parametrize("how", ["", "text", "links"])
def test_a_second_channel_counts_only_when_the_first_names_it(world, title, how):
    w = world({"Triggered Insaan": {"every": None, "text": "Mail: hi@gmail.com. " + ("Streams: @tilive" if how == "text" else "")}})
    w.person("second", title=title, handle="tilive", fans=120_000, posted_by=0)
    if how == "links":
        w.people["Triggered Insaan"]["links"] = [w.people["second"]["id"]]
    w.look()
    assert [r["url"] for r in w.rows() if r.get("by")] == (["https://www.youtube.com/@tilive"] if how else [])


def test_a_known_channel_id_is_enough_and_an_unknown_handle_is_not(world):
    w = world({"Mythpat": {"id": "UC" + "9" * 22}, "CarryMinati": {"handle": "carryislive", "title": "Something else"}})
    w.look()
    assert [r["name"] for r in w.rows() if r.get("by")] == ["CarryMinati"]


def test_chance_seldom_removes_an_equal_streamer(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: START)
    r, hit = random.Random(1), 0
    for _ in range(300):
        clips, meta = [], {}
        for s in range(6):
            for j in range(scout.MIN_POSTS):
                v, at = f"{s:03d}{j:08d}", START - r.uniform(3, 59) * DAY
                clips.append({"video_id": v, "stream_key": f"s{s}", "uploaded_wall": at, "created_wall": growth.FIXED})
                meta[v] = {"published": iso(at), "channel_id": "me", "views": int(r.lognormvariate(3.4, 1.5))}
        monkeypatch.setattr(trends, "_api_enrich", lambda b, k, i, m=meta: m)
        hit += len(scout._few_views(clips, None, "", START))
    assert hit / 1800 < .02


def test_adding_somebody_early_does_not_use_up_the_first_selection(world, monkeypatch):
    w = world({n: {"posted_by": 0} for n in NAMES[:9]})
    monkeypatch.setattr(scout.look, "__defaults__", (None, w.sampler, w.transcriber, True))
    trends._p(w.cfg, "latest.json").unlink()
    scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@mythpat")
    assert scout._due(w.cfg, w.now) == "listen"
    scout._next = 0
    scout.idle(w.cfg, w.store)
    assert w.heard == 2 and not scout._load(w.cfg).get("filled") and not scout._load(w.cfg).get("next")
    w.look()                                            # a choosing run without trend data
    assert not scout._load(w.cfg).get("filled")
    for p in w.people.values():
        p["posted_by"] = 5
    w.trend()
    scout._next = 0
    scout.idle(w.cfg, w.store)
    assert len(w.on()) == 8


def test_the_switch_stops_before_the_next_sample(world):
    w = world({n: {"lang": "te"} for n in NAMES})

    def off(cfg, wav):
        w.cfg.scout.enabled = False
        return w.transcriber(cfg, wav)
    scout.look(w.cfg, w.store, w.now, w.sampler, off)
    assert w.heard == 1 and not w.log()
    scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@mythpat")
    w.look()
    assert w.heard == 3 and w.rows()[-1]["spoken"] == "te"            # who the user adds is still listened to


@pytest.mark.parametrize("bad", ["[]", "[{}]", '["", null]', '[{"url": "nonsense"}]'])
def test_a_list_without_a_streamer_is_damaged(world, bad):
    w = world({}, [mine(1), mine(2)])
    C.add_stream(w.cfg, "https://www.youtube.com/@two", {})
    kept = C._backup_path().read_text()
    C.streams_path().write_text(bad)
    assert w.on() == ["mine1", "mine2"] and len(C.load(str(w.cfg.path)).streams) == 2
    C.add_stream(w.cfg, "https://www.youtube.com/@three", {})
    assert C._backup_path().read_text() == kept and w.on() == ["mine1", "mine2", "three"]


def test_the_last_one_stays_and_an_empty_list_on_purpose_is_empty(world, api):
    w = world({}, [mine(1), mine(2)])
    C.delete_stream(w.cfg, "youtube-mine2")
    s, t = api.post("/api/streams", {"action": "delete", "key": "youtube-mine1"})
    assert s == 400 and "only streamer in your list" in t and w.on() == ["mine1"]
    with C.edit_streams(w.cfg) as rows:
        rows[:] = []
    assert w.rows() == []


def test_a_recording_that_just_started(world):
    w = world({n: {} for n in NAMES[:8]})
    grown(w)
    deliver(w, [n for n in NAMES[:8] if n != "Raistar"])
    f = w.cfg.data_dir / "sessions" / "youtube-raistar" / "20270101-000000" / "seg_0.ts"
    f.parent.mkdir(parents=True)
    f.write_text("x")
    os.utime(f, (w.now - 5, w.now - 5))
    w.look()
    assert "Raistar" in w.on()
    os.utime(f, (w.now - 60, w.now - 60))
    w.look()
    assert "Raistar" not in w.on()


def test_more_than_eight_come_down_to_eight(world):
    w = world({}, [mine(i) for i in range(7)] + [mine(i, by="auto", name=f"A{i}") for i in (7, 8, 9)])
    _e, gone = scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@newone")
    assert len(w.on()) == 8 and gone.count("A") == 3 and "newone" in w.on()
    C.write_stream_entries([mine(i) for i in range(9)] + [mine(9, by="auto", name="A9")])
    with pytest.raises(ValueError, match="Switch 3 off first"):
        scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@another")
    assert len(w.on()) == 10


@pytest.mark.parametrize("both", [False, True])
def test_a_damaged_note_file_never_brings_somebody_back(world, both):
    w = world({n: {} for n in NAMES[:3]}, [mine(1)])
    w.look()
    scout.change(w.cfg, w.store, "delete", "youtube-mythpat")
    scout._file(w.cfg).write_text("")
    if both:
        scout._file(w.cfg).with_suffix(".bak").write_text("{")
        with pytest.raises(ValueError, match="cannot read its notes"):
            w.look()
        assert scout.view(w.cfg)["on"] == 3
    else:
        w.look()
    assert "Mythpat" not in w.on()


def test_without_a_key_nothing_is_due(world, monkeypatch):
    w = world({"Mythpat": {}})
    scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@mythpat")
    assert scout._due(w.cfg, w.now)
    monkeypatch.setattr(trends, "api_key", lambda c: None)
    assert not scout._due(w.cfg, w.now)


# ---------------------------------------------------------------- findings of the first test
def test_a_renamed_one_that_was_removed_stays_away(world):
    w = world({n: {"posted_by": 9 - i} for i, n in enumerate(NAMES[:8])})
    grown(w)
    scout.change(w.cfg, w.store, "update", "youtube-raistar", fields={"name": "My favourite"})
    w.people["Raistar"]["views"] = 90
    deliver(w, NAMES[:8])
    for _ in range(9):
        w.look()
        w.now += DAY
        w.trend(), w.status()
    assert w.log()[-1] == ("removed", "My favourite") and "Raistar" not in w.on() and len(w.on()) == 7
    assert not scout.view(w.cfg)["no"]                  # it was added once, so it is not "checked but not added"
    w.now += 60 * DAY
    w.trend(), w.status()
    w.look()
    assert "Raistar" in w.on()


@pytest.mark.parametrize("evenings, lang, gone", [(1, "pa", False), (2, "pa", True), (2, "ur", False)])
def test_one_evening_in_another_language_is_not_enough(world, evenings, lang, gone):
    w = world({n: {} for n in NAMES[:8]})
    w.look()
    for i in range(12):
        w.now += DAY if i % (12 // evenings) == 0 else 1200
        w.clip("youtube-raistar", lang=lang, posted=False)
    w.trend(), w.status()
    w.look()
    assert ("Raistar" not in w.on()) is gone


def test_half_of_ten_clips_and_nine_clips_are_not_enough(world):
    aud = scout.audience.current(world({}).cfg)
    clip = lambda i, lang: {"created_wall": START + i * DAY, "ai_json": json.dumps({"heard": {"lang": lang, "sure": .95}})}     # noqa: E731
    assert not scout._wrong_language(aud, [clip(i, "pa") for i in range(9)])
    assert not scout._wrong_language(aud, [clip(i, "pa" if i % 2 else "hi") for i in range(10)])
    assert scout._wrong_language(aud, [clip(i, "hi" if i < 4 else "pa") for i in range(10)]).startswith("6 of the last 10 clips are not in Hindi or English.")


def test_a_missing_list_comes_back(world, api):
    w = world({}, [mine(1), mine(2)])
    C.mend_streams()                                    # the first backup, at the start of the watcher
    assert json.loads(C._backup_path().read_text()) == [mine(1), mine(2)]
    C.streams_path().unlink()
    assert w.on() == ["mine1", "mine2"] and len(C.load(str(w.cfg.path)).streams) == 2
    C.mend_streams()
    assert json.loads(C.streams_path().read_text()) == [mine(1), mine(2)]
    C.streams_path().unlink()
    C.add_stream(w.cfg, "https://www.youtube.com/@three", {})
    assert w.on() == ["mine1", "mine2", "three"]


def test_an_exact_handle_is_not_proof(world, monkeypatch):
    """Techno Gamerz has 46 million; a channel with 150,000 had the exact handle. Badges of fan channels are real too."""
    w = world({"Techno Gamerz": {"id": "UC" + "9" * 22, "fans": 150_000}, "Samay Raina": {"every": None}, "Raistar": {"every": None}})
    w.person("Samay Raina Fanclub", fans=724_000, posted_by=0)
    w.person("Raistar World", fans=276_000, posted_by=0)
    w.people["Raistar"]["links"] = [w.people["Raistar World"]["id"]]        # even when the real one names it
    w.look()
    assert not w.log()
    real = names.load
    known = lambda *a: {n: {**e, "channel_id": "" if n == "Techno Gamerz" else e["channel_id"]} for n, e in real(*a).items()}       # noqa: E731
    monkeypatch.setattr(names, "load", known)
    w.look()
    assert not w.log() and "does not know for certain which channel" in {x["name"]: x["why"] for x in scout.view(w.cfg)["no"]}["Techno Gamerz"]
    monkeypatch.setattr(names, "load", real)            # the id arrives with an update: no waiting
    w.people["Techno Gamerz"]["id"] = w.ids["Techno Gamerz"]
    w.look()
    assert w.log() == [("added", "Techno Gamerz")]


@pytest.mark.parametrize("change", [{"text": "Fan page, not official"}, {"title": "Mythpat Clips"}, {"handle": "mythpatfans"}, {"fans": 4000}])
def test_a_channel_the_real_one_names_can_still_be_a_fan(world, change):
    w = world({"Mythpat": {"every": None}})
    w.person("second", **{"title": "Mythpat", "handle": "mythpatlive", "posted_by": 0, **change})
    w.people["Mythpat"]["links"] = [w.people["second"]["id"]]
    w.look()
    assert not w.log()


def test_who_got_in_later_is_not_listed_as_left_out(world):
    w = world({"Mythpat": {}, "Raistar": {"every": None}})
    w.look()
    assert [x["name"] for x in scout.view(w.cfg)["no"]] == ["Raistar"]
    scout.change(w.cfg, w.store, "add", url="https://www.youtube.com/@raistar")
    assert not scout.view(w.cfg)["no"]


@pytest.mark.parametrize("answer", [{}, {"items": None}, [], {"items": [{}]}, {"items": [None]}, {"items": "x"},
                                    {"items": [{"id": "UCx6F-rETGiz7xf_vkMmX2yQ", "statistics": {"subscriberCount": "abc"}}]}])
@pytest.mark.parametrize("endpoint", ["channels", "playlistItems", "videos"])
def test_an_empty_or_broken_answer_decides_nothing(world, api, monkeypatch, answer, endpoint):
    w = world({"Mythpat": {}}, [mine(1, check=1.0)])
    w.person("mine1")
    monkeypatch.setattr(trends, "_api", lambda k, e, q: answer if e == endpoint else w.api(k, e, q))
    w.look()
    assert w.on() == ["mine1"] and not scout.view(w.cfg)["no"] and w.rows()[0]["check"] > w.now
    s, t = api.post("/api/streams", {"action": "find", "text": "https://youtube.com/@mythpat"})
    assert s == 200 or "YouTube did not answer" in t
    monkeypatch.setattr(trends, "_api", w.api)
    w.now += DAY / 3
    w.look()
    assert "Mythpat" in w.on() and "check" not in w.rows()[0]


def test_plain_sentences_when_the_disk_is_full_or_the_list_is_damaged(world, api, monkeypatch, own_numbers):
    w = world({}, [mine(1)])

    def full(_fd):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:        # not undo(): that would also give back the real data folder
        m.setattr(os, "fsync", full)
        s, t = api.post("/api/streams", {"action": "add", "url": "https://www.youtube.com/@two"})
        before = C.read_settings_overrides()
        for path, body, end in (("/api/settings", {"settings": {"scout": {"enabled": False}}}, "Nothing was changed."), ("/api/viewers", {"id": "indian-gaming", "line": "yt-age", "text": "x"}, "")):
            code, said = api.post(path, body)
            assert code == 500 and "The disk may be full." in said and end in said and "Errno" not in said, path
        assert C.read_settings_overrides() == before
    assert s == 500 and "The disk may be full. Nothing was changed." in t and "Errno" not in t and w.on() == ["mine1"]
    C.streams_path().write_text("[{")
    s, t = api.post("/api/streams", {"action": "add", "url": "https://www.youtube.com/@two"})
    assert s == 400 and "Your list of streamers is damaged" in t and "delimiter" not in t and C.streams_path().read_text() == "[{"


def test_a_new_handle_is_followed_by_the_id(world):
    w = world({"Mythpat": {}}, [mine(1)])
    w.look()
    w.people["Mythpat"]["handle"] = "mythpatofficial"
    w.status(live=["youtube-mythpat"])
    w.look()
    assert w.rows()[1]["url"].endswith("@mythpat")      # not while it is recorded
    w.status()
    w.look()
    assert w.rows()[1]["url"].endswith("@mythpatofficial") and w.rows()[0] == mine(1) and len(w.rows()) == 2


def test_half_written_files_of_a_crash_are_cleared(world):
    w = world({}, [mine(1)])
    old = [w.cfg.data_dir / n for n in ("streams.json.ab12.tmp", "streams.json.bak.ab12.tmp", "scout-indian-gaming.json.ab12.tmp")]
    other = w.cfg.data_dir / "names.json.ab12.tmp"
    for f in (*old, other):
        f.write_text("[")
    C.mend_streams()
    assert not any(f.exists() for f in old) and other.exists() and w.on() == ["mine1"]
