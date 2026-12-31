"""Past streams that start by themselves: fake YouTube, fake clock, no downloads."""
from __future__ import annotations

import json
import threading

import pytest

from clipper import accounts, fill, vod
from clipper import config as C
from test_pace import DAY, HOUR, START, World


@pytest.fixture
def w(cfg, monkeypatch):
    cfg.streams[:] = ["https://www.youtube.com/@aa", "https://www.youtube.com/@bb", "https://www.twitch.tv/cc"]
    w = World(cfg, monkeypatch)
    w.now = START + 5 * HOUR
    w.lists = {"aa": [vid("a1"), vid("a2")], "bb": [vid("b1")]}
    w.meta, w.opened = {}, []

    def ended(url):
        assert "twitch" not in url
        r = w.lists[url.split("@")[1]]
        if isinstance(r, Exception):
            raise r
        return r

    def meta(info):
        w.opened.append(info["vid"])
        m = w.meta.get(info["vid"], {})
        if isinstance(m, Exception):
            raise m
        return {"platform": "youtube", "url": info["url"], "vid": info["vid"], "title": "T " + info["vid"], "duration": 5 * HOUR, "streamer": "S", "handle": "aa", "air_start": w.now - 2 * DAY, **m}
    monkeypatch.setattr(fill, "_ended_streams", ended)
    monkeypatch.setattr(vod, "resolve_meta", meta)
    w.look = lambda: fill.look(cfg, w.store, w.now)
    w.jobs = lambda: vod.list_jobs(cfg)
    w.finish = lambda status="done": [_set(cfg, j["id"], status) for j in w.jobs() if j["status"] == "queued"]
    return w


def vid(n):
    return {"id": (n + "x" * 11)[:11]}


def _set(cfg, jid, status):
    with vod._txn(cfg) as jobs:
        jobs[jid]["status"] = status


def test_one_job_with_the_agreed_limits(w, cfg):
    assert w.look()
    j, = w.jobs()
    assert (j["vid"], j["start"], j["end"], j["max_clips"], j["auto"]) == ("a1xxxxxxxxx", 0, 3 * HOUR, 8, True)
    assert not w.look()                         # one at a time
    assert "cutting a past stream" in w.pace()["why"]


def test_two_a_day_then_again_the_next_day(w):
    for _ in range(4):
        w.look()
        w.finish()
        w.now += HOUR
    assert [j["vid"][:2] for j in w.jobs()] == ["a2", "a1"] and "limit" in w.pace()["why"]
    w.now += DAY
    assert w.look() and w.jobs()[0]["vid"][:2] == "b1"


def test_the_streamer_with_the_fewest_posts_goes_first(w):
    i = w.clip("vod-youtube-aa")
    w.store.claim_auto(i, "yt-a", "youtube", 20, 0, w.now - DAY)
    w.store.mark_post_done(i, "yt-a", "v", "u")
    w.now += HOUR
    w.look()
    assert w.jobs()[0]["vid"][:2] == "b1"


@pytest.mark.parametrize("change", ["off", "manual", "disabled", "three clips", "cap", "live only", "queue", "disconnected"])
def test_nothing_starts_unless_everything_holds(w, cfg, change):
    up = lambda p: accounts.update(cfg, "yt-a", p)
    {"off": lambda: setattr(cfg.youtube, "fill_from_past", False), "manual": lambda: up({"mode": "manual"}),
     "disabled": lambda: up({"enabled": False}), "three clips": lambda: [w.clip(f"youtube-{i}") for i in range(3)],
     "cap": lambda: (up({"limits": {"posts_per_day": 1}}), w.store.claim_auto(w.clip(), "yt-a", "youtube", 1, 0, w.now)),
     "live only": lambda: up({"criteria": {"origins": ["live"]}}),
     "queue": lambda: vod.submit(cfg, "https://www.youtube.com/watch?v=uuuuuuuuuuu"),
     "disconnected": lambda: accounts.set_runtime(cfg, "yt-a", error="x")}[change]()
    assert not w.look() and not w.opened and not [j for j in w.jobs() if j["auto"]]


def test_clips_that_may_not_go_out_do_not_count(w):
    for _ in range(9):
        w.clip(score=4.0)
    assert w.look()


def test_never_a_stream_we_clipped_live(w):
    w.clip("youtube-aa", at=w.now - 2 * DAY + 4 * HOUR)       # inside a1 and a2, after the first three hours
    w.look()
    assert w.jobs()[0]["vid"][:2] == "b1"


def test_never_the_same_stream_twice(w):
    w.look()
    vod.cancel(w.cfg, w.jobs()[0]["id"])
    w.look()
    assert sorted(j["vid"][:2] for j in w.jobs()) == ["a1", "a2"]


def test_unusable_streams_are_passed_over(w):
    w.meta = {vid("a1")["id"]: ValueError("members only"), vid("a2")["id"]: {"air_start": None}, vid("b1")["id"]: {"air_start": w.now - 90 * DAY}}
    assert not w.look() and len(w.opened) == 3
    assert "none of your streamers has a new one" in w.pace()["why"]
    w.lists["bb"].insert(0, vid("b2"))
    w.now += 5 * HOUR
    assert not w.look()                                       # quiet for six hours, also after a restart
    w.now += 1.1 * HOUR
    assert w.look() and "at" not in fill._last(w.cfg) and len(w.opened) == 4


def test_one_channel_that_fails_does_not_stop_the_others(w):
    w.lists["aa"] = RuntimeError("HTTP 429")
    assert w.look() and w.jobs()[0]["vid"][:2] == "b1"
    w.finish()
    w.lists["bb"] = RuntimeError("HTTP 429")
    w.now += HOUR
    assert not w.look() and "YouTube did not answer" in w.pace()["why"]


def test_the_users_jobs_go_first(w, cfg):
    auto = w.look()
    mine = vod.submit(cfg, "https://www.youtube.com/watch?v=uuuuuuuuuuu")
    with vod._txn(cfg) as jobs:
        gp = vod.add_job(jobs, kind="gameplay", prio=1)
    assert [vod._claim_next(cfg) for _ in range(3)] == [mine, gp, auto]


def test_a_running_past_stream_is_not_paused(w, cfg):
    import threading
    w.look()
    jid = vod._claim_next(cfg)
    vod.submit(cfg, "https://www.youtube.com/watch?v=uuuuuuuuuuu")
    vod.JobCtl(cfg, jid, threading.Event()).check()           # it would start over


def test_the_list_of_ended_streams(cfg, monkeypatch):
    out = {"entries": [{"id": "live", "live_status": "is_live"}, {"id": "soon", "live_status": "is_upcoming"}, None,
                       {"id": "short", "duration": 200}, {"id": "good", "duration": 9000}, {"id": "was", "live_status": "was_live", "duration": 9000}]}
    seen = []

    class R:
        returncode, stdout, stderr = 0, json.dumps(out), ""
    monkeypatch.setattr(fill.C, "find_bin", lambda n: "yt-dlp")
    monkeypatch.setattr(fill.subprocess, "run", lambda cmd, **k: seen.append(cmd) or R)
    assert [e["id"] for e in fill._ended_streams("https://www.youtube.com/@aa")] == ["good", "was"]
    assert seen[0][-1] == "https://www.youtube.com/@aa/streams" and "-4" in seen[0] and "--flat-playlist" in seen[0]


def test_the_switch(cfg, api):
    code, body = api.post("/api/settings", {"youtube": {"fill_from_past": False}})
    assert code == 200, body
    assert json.loads(api.get("/api/settings")[1])["settings"]["youtube"]["fill_from_past"] is False


def test_three_days_with_too_few_live_clips(w, cfg):
    """12 live clips a day, past streams of 8 clips each: the gap is filled, never more than two streams a day."""
    from test_pace import check, supply
    w.lists = {k: [vid(f"{k}{i}") for i in range(9)] for k in ("aa", "bb")}

    def cut():
        fill.look(cfg, w.store, w.now)
        for j in w.jobs():
            if j["status"] == "queued":
                w.finish()
                for _ in range(8):
                    w.clip("vod-youtube-" + j["vid"][:2], 5.0)
    start = w.now
    w.run(3, supply(3, 12, start=start), at={start + h * HOUR: cut for h in range(1, 72)})
    check(w)
    auto = [j["created"] for j in w.jobs() if j["auto"]]
    assert 3 <= len(auto) <= 6 and all(sum(1 for t in auto if a <= t < a + DAY) <= 2 for a in auto)
    assert min(w.per_day(3, start)) >= 16


# ---------------------------------------------------------------- review round
OLD = {"limits": {"posts_per_day": 25, "max_gap_min": 150, "per_streamer_daily": 5}, "criteria": {"bangers_only": True, "min_score": 6, "max_age_hours": 24}}


@pytest.mark.parametrize("clip, bangers, rule", [({"score": 7}, True, "not a banger"), ({"score": 5.5, "banger": True}, True, "scored under 6"),
                                                 ({"score": 5.5}, False, "scored under 6")])
def test_no_new_stream_while_the_accounts_own_rules_block_the_clips(w, cfg, clip, bangers, rule):
    accounts.update(cfg, "yt-a", {**OLD, "criteria": {**OLD["criteria"], "bangers_only": bangers}})
    for i in range(3):
        w.clip(key=f"youtube-{i}", **clip)
    assert not w.look() and not w.opened
    p = w.pace()
    assert rule in p["why"] and "Post 20 a day" in p["why"] and p["user"]
    accounts.update(cfg, "yt-a", accounts.twenty_a_day(w.acct()))
    assert w.pace()["ready"] == 3


def test_two_blocked_or_old_blocked_clips_do_not_stop_it(w, cfg):
    accounts.update(cfg, "yt-a", {**OLD, "criteria": {**OLD["criteria"], "bangers_only": False}})
    for i in range(2):
        w.clip(score=5.5)
    for i in range(5):
        w.clip(score=5.5, at=w.now - 2 * DAY)
    w.clip(score=7, sensitive=True)
    assert w.look()


def test_only_streamers_that_the_account_takes(w, cfg):
    accounts.update(cfg, "yt-a", {"criteria": {"streamers": ["bb"]}})
    assert w.look() and w.jobs()[0]["vid"][:2] == "b1"


def test_a_streamer_can_be_listed_by_the_name_on_the_channel(w, cfg):
    accounts.update(cfg, "yt-a", {"criteria": {"streamers": ["Big B"]}})
    w.meta[vid("b1")["id"]] = {"streamer": "Big B"}
    assert w.look() and w.jobs()[0]["vid"][:2] == "b1"


@pytest.mark.parametrize("crit", [{"langs": ["hi"]}, {"exclude_langs": ["en"]}])
def test_old_languages_of_an_account_do_not_win_over_the_viewers(w, cfg, crit):
    """Only Settings, Your viewers decides about languages. An accounts.json from before may still have its own."""
    accounts.update(cfg, "yt-a", {"criteria": crit})
    p = accounts.path(cfg)
    d = json.loads(p.read_text())
    d["accounts"][0]["criteria"].update(crit)
    C.write_json_atomic(p, d)
    accounts._cache.clear()
    assert crit.items() <= accounts._read(cfg)["accounts"][0]["criteria"].items() and w.look()


def test_the_second_account_gets_its_turn(w, cfg):
    accounts.add_youtube(cfg, name="B", account_id="yt-b", credentials_json="{}", mode="auto")
    accounts.update(cfg, "yt-a", {"criteria": {"streamers": ["nobody"]}})
    assert w.look()


@pytest.mark.parametrize("where", ["video", "list"])
def test_a_bot_check_is_named_and_ends_the_search(w, where):
    bot = "Sign in to confirm you\u2019re not a bot"
    if where == "video":
        for v in ("a1", "a2", "b1"):
            w.meta[vid(v)["id"]] = ValueError(f"YouTube could not load that video ({bot})")
    else:
        w.lists = {"aa": RuntimeError(f"ERROR: [youtube:tab] @aa: {bot}."), "bb": RuntimeError(bot)}
    assert not w.look() and len(w.opened) == (where == "video")
    assert "robot check" in w.pace()["why"] and "has a new one" not in w.pace()["why"]


def test_a_job_of_the_user_says_that_it_waits(w, cfg, api):
    auto = w.look()
    _set(cfg, auto, "rendering")
    code, text = api.post("/api/vod", {"url": "https://www.youtube.com/watch?v=uuuuuuuuuuu"})
    assert code == 200 and "waits for the past stream" in json.loads(text)["message"] and "cancel" in text.lower()
    mine = next(j for j in w.jobs() if not j["auto"])
    assert mine["waits_for"] == {"id": auto, "streamer": "S"}
    _set(cfg, auto, "cancelled")
    assert not next(j for j in w.jobs() if not j["auto"])["waits_for"]


def test_a_restarted_job_leaves_the_users_decisions_and_counts_its_clips(w, cfg, monkeypatch, tmp_path):
    """The clip limit is per stream, not per run; moments near a clip that exists are not cut again (the AI finds them a bit elsewhere)."""
    from clipper import cutter
    w.look()
    job = w.jobs()[0]
    offs, made = [100.0, 400.0, 700.0, 1000.0, 1300.0, 1600.0], []
    monkeypatch.setattr(vod, "download", lambda *a: {"file": tmp_path / "v.mp4", "dl_start": 0, "dl_dur": 3 * HOUR, "how": "x"})
    monkeypatch.setattr(vod.vodchat, "fetch", lambda *a: [])
    monkeypatch.setattr(vod, "loudness", lambda *a: [])
    monkeypatch.setattr(vod, "_brain_scan", lambda *a: {"kw": {}, "info": {}})
    monkeypatch.setattr(vod, "build_candidates", lambda *a, **k: [{"offset": o, "source": "audio", "pre_score": 5, "spike": {}} for o in offs])

    def cut(cfg_, store, cid, ctx, *a):
        made.append(cid)
        bad = ctx["vod"]["offset"] == 400.0
        store.add_clip(cid, ctx["key"], "clip.mp4", "", "t", "", ctx["spike"], stream_key=ctx["key"], status="rejected" if bad else "pending",
                       error="score 3 < min_score 5: dull" if bad else None)
        return {"status": "rejected" if bad else "pending"}
    monkeypatch.setattr(cutter, "analyse_and_render", cut)

    def go(n):
        with vod._txn(cfg) as jobs:
            jobs[job["id"]].update(max_clips=n)
            j = dict(jobs[job["id"]])
        return vod._pipeline(cfg, w.store, vod.JobCtl(cfg, job["id"], threading.Event()), j, tmp_path)
    assert go(2)["clips_made"] == 2 and len(made) == 3            # 100, 400 (low score), 700
    w.store.reject(made[0])
    offs[:] = [103.0, 404.0, 690.0, 1000.0, 1300.0, 1600.0]
    assert go(3)["clips_made"] == 3 and len(made) == 4            # only 1000 is new
    assert w.store.get(made[0])["status"] == "rejected"
    assert len(vod.get_job(cfg, job["id"])["clip_ids"]) == 3


def test_streamers_take_turns_and_useless_streams_are_not_opened_again(w, cfg):
    cfg.streams[:] = [f"https://www.youtube.com/@s{i}" for i in range(12)]
    w.lists = {f"s{i}": [vid(f"s{i:02d}n{j}") for j in range(15)] for i in range(12)}
    w.meta = {x["id"]: ValueError("members only") for k, v in w.lists.items() for x in v if k != "s11"}
    assert not w.look()
    first = list(w.opened)
    assert len({x[:3] for x in first}) == 8                # one of each, not eight of the first
    w.now += 7 * HOUR
    assert w.look() and not set(first) & set(w.opened[8:])
    assert w.jobs()[0]["vid"].startswith("s11")


@pytest.mark.parametrize("change", ["off", "manual", "job"])
def test_a_change_during_the_search_stops_the_job(w, cfg, monkeypatch, change):
    pick = fill._pick

    def slow(*a):
        r = pick(*a)
        {"off": lambda: setattr(cfg.youtube, "fill_from_past", False), "manual": lambda: accounts.update(cfg, "yt-a", {"mode": "manual"}),
         "job": lambda: vod.submit(cfg, "https://www.youtube.com/watch?v=uuuuuuuuuuu")}[change]()
        return r
    monkeypatch.setattr(fill, "_pick", slow)
    assert not w.look() and not [j for j in w.jobs() if j["auto"]]


# ------------------------------------------------------------------------------ off means off
@pytest.mark.parametrize("off", ["switch", "manual", "bangers", "disabled"])
def test_off_takes_back_what_is_still_queued(w, cfg, off):
    assert w.look()
    mine = vod.submit(cfg, "https://www.youtube.com/watch?v=mmmmmmmmmmm")
    assert fill.withdraw(cfg) == 0
    if off == "switch":
        cfg.youtube.fill_from_past = False
    else:
        accounts.update(cfg, "yt-a", {"manual": {"mode": "manual"}, "bangers": {"criteria": {"bangers_only": True}}, "disabled": {"enabled": False}}[off])
    assert fill.withdraw(cfg) == 1
    assert {j["id"]: j["status"] for j in w.jobs()}[mine] == "queued" and [j["status"] for j in w.jobs() if j["auto"]] == ["cancelled"]


def test_off_lets_a_running_one_finish(w, cfg):
    jid = w.look()
    _set(cfg, jid, "rendering")
    accounts.update(cfg, "yt-a", {"mode": "manual"})
    assert fill.withdraw(cfg) == 0 and not vod.get_job(cfg, jid)["cancel_requested"]


def test_the_page_takes_it_back_at_once(api):
    cfg = api.srv.cfg
    accounts.add_youtube(cfg, name="A", account_id="yt-a", credentials_json="{}", mode="auto")
    for path, body in (("/api/accounts/yt-a", {"mode": "manual"}), ("/api/settings", {"youtube": {"fill_from_past": False}})):
        accounts.update(cfg, "yt-a", {"mode": "auto"})
        with vod._txn(cfg) as jobs:
            jid = vod.add_job(jobs, url="u", vid="v", auto=True, prio=2)
        assert api.post(path, body)[0] == 200
        assert vod.get_job(cfg, jid)["status"] == "cancelled", path


def test_bangers_only_starts_nothing_and_says_so(w, cfg):
    accounts.update(cfg, "yt-a", {"criteria": {"bangers_only": True}})
    assert not w.look() and "Post 20 a day" in w.pace()["why"] and w.pace()["user"]
    w.clip()
    assert not w.look() and "1 good clip is waiting" in w.pace()["why"] and "Post 20 a day" in w.pace()["why"]
    accounts.add_youtube(cfg, name="B", account_id="yt-b", credentials_json="{}", mode="auto")
    assert w.look(), "an account that takes every good clip still gets its past stream"
