"""New videos of own streamers and of big creators (makers.py): fake YouTube, fake clock, no downloads."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from clipper import accounts, ai, audience, growth, imports, makers, notify, posting, story, trends, vod, youtube
from clipper import config as C
from test_cut_faults import claude, rig      # noqa: F401  (rig is a fixture)
from test_transcripts import eleven, reply      # noqa: F401
from test_pace import DAY, HOUR, START, World

BEAST = trends.SETTERS["MrBeast"]
OTHER = "UC" + "o" * 22


@pytest.fixture
def w(cfg, monkeypatch):
    w = World(cfg, monkeypatch)
    w.now = START + 5 * HOUR
    w.feeds = {BEAST: feed(w.now, new=20e6), OTHER: feed(w.now, "o", new=30e6)}
    w.meta, w.told = {}, []

    def fetch(row):
        f = w.feeds.get(row["channel_id"])
        return row, f, "" if f else "HTTPError: 503"

    def meta(info):
        m = w.meta.get(info["vid"], {})
        if isinstance(m, Exception):
            raise m
        cid = OTHER if info["vid"].startswith("o") else BEAST
        return {"platform": "youtube", "url": info["url"], "vid": info["vid"], "title": "T", "duration": 1300.0, "streamer": "MrBeast", "handle": "MrBeast", "channel_id": cid, "uploaded": True, **m}
    monkeypatch.setattr(trends, "_fetch_feed", fetch)
    monkeypatch.setattr(vod, "resolve_meta", meta)
    monkeypatch.setattr(notify, "send", lambda c, ev, title, text, **k: w.told.append((title, text, k)))
    w.look = lambda: makers.look(cfg, w.store, w.now)
    w.jobs = lambda: vod.list_jobs(cfg)
    w.why = lambda i: posting.eligible(cfg, w.acct(), w.store.get(i), w.store, w.now)[1]
    return w


def feed(now, n="b", new=20e6, age=1.0, short=False):
    e = lambda i, views, days, s=False: {"video_id": (n + str(i) + "x" * 11)[:11], "title": "t", "description": "", "views": views, "is_short": s,      # noqa: E731
                                        "published": datetime.fromtimestamp(now - days * DAY, timezone.utc).isoformat()}
    return {"channel_id": "", "title": "", "entries": [e(0, new, age, short), e(1, 100e6, 14), e(2, 120e6, 30), e(3, 110e6, 45), e(4, 500e6, 2, True)]}


def found(cfg, now, *rows, viewers=None):
    C.write_json_atomic(trends._p(cfg, "setters.json"), {"at": now, "viewers": viewers or audience.key(cfg), "rows": [
        {"channel_id": c, "handle": "h", "title": c[:4], "lang": lang, "auto": True} for c, lang in rows]})


def finish(cfg, status="done"):
    with vod._txn(cfg) as jobs:
        for j in jobs.values():
            j["status"] = status if j["status"] == "queued" else j["status"]


def test_a_new_video_that_does_well_is_queued_once(w, cfg):
    assert w.look() and not w.look(), "one at a time"
    j, = w.jobs()
    assert (j["vid"][:2], j["start"], j["end"], j["max_clips"], j["auto"], j["maker"], j["lang"]) == ("b0", 0, 1300, makers.CLIPS, False, True, None)
    finish(cfg)
    w.now += 1.2 * DAY
    assert not w.look(), "never the same video again"
    assert vod._claim_next(cfg) is None


@pytest.mark.parametrize("change", [dict(new=9e6), dict(new=20e6, age=2.5), dict(age=3.2), dict(short=True), dict(age=-0.1)])
def test_not_every_upload(w, change):
    w.feeds[BEAST] = feed(w.now, **change)
    assert not w.look()


@pytest.mark.parametrize("meta, later", [(dict(duration=170.0), False), (dict(uploaded=False), False), (dict(channel_id="UCx"), False), (ValueError("members only"), False),
                                         (ValueError("that YouTube video is live or upcoming: wait"), True), (ValueError("Sign in to confirm you're not a bot"), True)])
def test_what_is_no_finished_long_video(w, meta, later):
    w.meta["b0xxxxxxxxx"] = meta
    assert not w.look()
    w.meta.clear()
    assert bool(w.look()) is later, "a premiere is used when it is over"


def test_two_videos_a_day_one_of_each_creator_the_best_first(w, cfg):
    found(cfg, w.now, (OTHER, "es"), ("UC" + "p" * 22, ""))
    w.feeds["UC" + "p" * 22] = feed(w.now, "p", new=15e6)
    w.look()
    assert w.jobs()[0]["vid"][0] == "o" and w.jobs()[0]["lang"] == "es"
    finish(cfg)
    w.feeds[OTHER] = feed(w.now, "o9", new=90e6)
    w.now += 60
    w.look()
    assert w.jobs()[0]["vid"][0] == "b"
    finish(cfg)
    assert not w.look()
    w.now += DAY + 1
    assert w.look()


def silent(w, monkeypatch, key):
    """Every public feed says 503; the lists of the API are what the feeds would say. Returns what the API was asked."""
    asked = []

    def api(self, k, what, q, units):
        self.charge(units)
        asked.append(what)
        if what == "playlistItems":
            cid = "UC" + q["playlistId"][2:]
            return {"items": [{"contentDetails": {"videoId": e["video_id"]}} for e in w.feeds[cid]["entries"]]}
        es = {e["video_id"]: (cid, e) for cid, f in w.feeds.items() for e in f["entries"]}
        return {"items": [{"id": v, "snippet": {"title": "t", "channelId": es[v][0], "channelTitle": "c", "publishedAt": es[v][1]["published"]}, "statistics": {"viewCount": str(int(es[v][1]["views"]))},
                           "contentDetails": {"duration": "PT40S" if es[v][1]["is_short"] else "PT22M"}} for v in q["id"].split(",")]}
    monkeypatch.setattr(trends, "_fetch_feed", lambda r: (r, None, "HTTPError: 503"))
    monkeypatch.setattr(trends, "api_key", lambda c: key)
    monkeypatch.setattr(trends.Budget, "api", api)
    return asked


def test_with_silent_feeds_the_key_is_asked_every_two_hours(w, cfg, monkeypatch):
    found(cfg, w.now, *(("UC" + c * 22, "") for c in "pqrst"))
    w.feeds = {r["channel_id"]: feed(w.now, r["channel_id"][3], new=1) for r in makers.creators(cfg, w.now)}
    asked = silent(w, monkeypatch, "k")
    for _ in range(12):                         # 6 hours
        assert not w.look() and makers.view(cfg, w.store)["quiet"] == ""
        w.now += 1801
    q = trends._quota(cfg)["by"]
    assert asked.count("playlistItems") == 3 * 6 and q["creators"]["used"] == len(asked) == 3 * 7 and "trends" not in q
    assert 4 * len(asked) < trends.PURPOSES["creators"][0]
    w.feeds[BEAST] = feed(w.now, "b8", new=90e6)
    assert w.look() and w.jobs()[0]["vid"][:2] == "b8"


def test_silent_feeds_without_a_key_are_said_on_the_page(w, cfg, monkeypatch):
    fetch = trends._fetch_feed
    assert silent(w, monkeypatch, "") == [] and not w.look()
    assert "does not answer right now for 1 of 1 creators, next try at" in makers.view(cfg, w.store)["quiet"]
    monkeypatch.setattr(trends, "_fetch_feed", fetch)
    assert w.look() and makers.view(cfg, w.store)["quiet"] == ""


def test_a_key_that_gets_no_answer_is_said_too(w, cfg, monkeypatch):
    silent(w, monkeypatch, "k")
    monkeypatch.setattr(trends.Budget, "api", lambda *a: (_ for _ in ()).throw(trends.BudgetExceeded("used up")))
    assert not w.look() and "next try at" in makers.view(cfg, w.store)["quiet"]


def test_the_list_follows_the_viewers_and_the_user(w, cfg):
    ids = lambda: [r["channel_id"] for r in makers.creators(cfg, w.now)]      # noqa: E731
    assert ids() == [BEAST], "before the first trend run"
    found(cfg, w.now, (OTHER, ""), viewers="canada")
    assert ids() == [BEAST]
    found(cfg, w.now, (OTHER, ""))
    assert ids() == [BEAST, OTHER]
    w.look()
    makers.remove(cfg, BEAST)
    assert ids() == [OTHER] and w.jobs()[0]["status"] == "queued", "the video of the other one stays"
    makers.remove(cfg, OTHER)
    assert w.jobs()[0]["status"] == "cancelled"
    found(cfg, w.now, (OTHER, ""), (BEAST, ""))
    assert ids() == [], "the next run does not bring them back"
    with pytest.raises(ValueError):
        makers.remove(cfg, OTHER)
    C.write_json_atomic(trends._p(cfg, "seeded.json"), [*makers._seeded(cfg), "trendsetters"])
    trends.save_watchlist(cfg, [{"channel_id": BEAST, "handle": "MrBeast", "setter": True}, {"channel_id": OTHER, "handle": "x"}])
    assert ids() == [BEAST], "the user added them again; a channel that is only studied is not cut"
    w.now += 9 * DAY
    found(cfg, w.now - 9 * DAY, ("UC" + "q" * 22, ""))
    assert ids() == [BEAST], "an old list"


def test_off_means_off(w, cfg):
    i = maker(w)
    w.look()
    cfg.youtube.big_creators = False
    makers.withdraw(cfg)
    assert not w.look() and w.jobs()[0]["status"] == "cancelled" and "switched off" in w.why(i)


def maker(w, vid="b0", cid=BEAST, name="MrBeast", **k):
    return w.clip("vod-youtube-" + name.lower(), origin="vod", maker={"id": cid, "vid": vid, "name": name}, **k)


def test_they_go_out_by_themselves_but_few_and_never_two_of_one_video(w, cfg):
    a, b, c, d = maker(w, score=9), maker(w, score=8.5), maker(w, "b1", score=8), maker(w, "o0", OTHER, "Other", score=8)
    live = [w.clip("youtube-a", score=5.5) for _ in range(3)]
    assert w.why(a) == ""
    w.run(0.9)
    sent = [i for _t, i in w.sent]
    assert len(set(sent) & {a, b, c, d}) == 2 and a in sent and b not in sent and set(live) <= set(sent)
    assert "less than 24 hours ago" in w.why(b) and "which is the most" in w.why(next(i for i in (c, d) if i not in sent))


def test_a_big_moment_of_a_live_stream_goes_first(w, cfg):
    big = w.clip("youtube-a", score=6, star=True, setting="outside")
    m = maker(w, score=10, star=True, setting="outside", event="x", at=w.now)
    follow = {"youtube-mrbeast": {"run": True}}
    c = w.store.get(m)
    assert not growth.hot(c, w.now, follow) and growth.hot({**c, "ai_json": json.dumps({**json.loads(c["ai_json"]), "maker": None})}, w.now, follow)
    assert posting.queue(cfg, w.acct(), w.store, w.now)[0][0]["id"] == big


def test_a_plan_speaks_of_what_is_still_to_come(w, cfg):
    a, b, c = maker(w, score=9), maker(w, "o0", OTHER, "Other", score=8), maker(w, "t0", "UC" + "t" * 22, "Third", score=7)
    plan = posting.plan(cfg, w.acct(), w.store, w.now, w.now + DAY)
    assert "at" in plan[a] and "at" in plan[b] and plan[c]["why"] == "2 other clips from videos of big creators go first, and that is the most for one day"
    posted(w, b)
    w.now += 20 * HOUR
    seen(w)
    ask = lambda later: makers.waits(cfg, w.store, w.acct(), w.store.get(a), w.now + later)      # noqa: E731
    assert ask(25 * HOUR) == "", "our numbers were read just now, whatever hour the plan is at"


def test_what_the_judge_flags_stays_held(w):
    assert w.why(maker(w, sensitive=True)) == posting.SENSITIVE


def posted(w, i, **features):
    w.store.claim_auto(i, "yt-a", "youtube", 99, 0, w.now)
    w.store.mark_post_done(i, "yt-a", "v-" + i, "u")
    feature(w, i, **features)


def feature(w, i, **features):
    w.store._run("UPDATE posts SET features=? WHERE clip_id=?", (json.dumps({"x": 1, **features}), i))


def seen(w):
    """YouTube answered just now."""
    w.store._run("INSERT OR REPLACE INTO results(video_id, clip_id, account_id, age, read_wall) VALUES('any','any','yt-a',-1,?)", (w.now,))


GONE = {"gone": {"since": 1, "n": 2}}


@pytest.mark.parametrize("no", [GONE, {"blocked": "42 countries"}])
def test_the_first_one_that_youtube_takes_down_stops_it_for_good(w, cfg, no):
    bad, waits, plain = maker(w, "b1"), maker(w, "o7", OTHER, "Other"), w.clip("youtube-a")
    w.look()
    posted(w, bad, **no)
    makers.watch(cfg, w.store)
    makers.watch(cfg, w.store)
    (title, text, k), = w.told
    assert "MrBeast" in text and "Start" not in title and k["phone"] is True and w.jobs()[0]["status"] == "cancelled"
    feature(w, bad)                                                   # a later answer shows it as if nothing had been
    w.now += 1.2 * DAY
    seen(w)
    assert "posts no more" in w.why(waits) and w.why(plain) == "" and not w.look(), "also for another creator"
    accounts.update(cfg, "yt-a", {"youtube": {"privacy": "unlisted"}})
    w.restart()
    assert "posts no more" in w.why(waits)
    acct = w.acct()
    assert makers._stop_of(cfg, {"id": "new", "remote_id": acct.get("remote_id") or "?"}) is None, "no channel id, no match"
    assert "stopped" in makers.view(cfg, w.store) and len(makers.view(cfg, w.store)["stopped"]) == 1
    makers.again(cfg, w.store)
    w.feeds[BEAST] = feed(w.now, "b8")
    assert w.why(waits) == "" and w.look() and makers.view(cfg, w.store)["stopped"] == []


@pytest.mark.parametrize("text", ["", "{", "[]", '{"stops": []}', '{"stops": {"yt-a": 1}}', '{"stops": {"yt-a": {"why": "removed"}}}', '{"since": "x"}'])
def test_a_damaged_note_of_the_stop_means_stopped(w, cfg, text):
    i, plain = maker(w), w.clip("youtube-a")
    w.look()
    makers._file(cfg).write_text(text)
    assert "cannot read" in w.why(i) and w.why(plain) == ""
    makers.watch(cfg, w.store)
    assert "cannot read" in w.told[0][1] and w.told[0][2]["phone"] is True and w.jobs()[0]["status"] == "cancelled" and not w.look()
    makers.stop(cfg, w.acct(), {"vid": "v", "name": "n"}, "removed")
    assert makers._file(cfg).read_text() == text and "cannot read" in makers.view(cfg, w.store)["stopped"][0]
    makers.again(cfg, w.store)
    assert w.why(i) == "" and not makers.off(cfg)


def test_the_stop_goes_with_the_channel_and_not_to_other_accounts(w, cfg):
    accounts.add_youtube(cfg, name="B", account_id="yt-b", credentials_json="{}", remote_id="UCb")
    makers.stop(cfg, {"id": "yt-old", "name": "Old", "remote_id": "UCb"}, {"vid": "b1", "name": "MrBeast"}, "removed")
    i = maker(w)
    why = lambda a: makers.waits(cfg, w.store, accounts.get(cfg, a), w.store.get(i), w.now)      # noqa: E731
    assert why("yt-a") == "" and "posts no more" in why("yt-b") and w.look(), "the first account goes on"
    makers.stop(cfg, w.acct(), {"vid": "b1", "name": "MrBeast"}, "blocked")
    assert makers.off(cfg)


@pytest.mark.parametrize("no", [youtube.ChannelRefused("YouTube takes no videos for A now."), youtube.BadVideo("YouTube did not accept this video.")])
def test_a_refusal_is_remembered_although_the_next_clip_goes_out(w, cfg, no):
    bad, other = maker(w, "b1", score=9), maker(w, "o1", OTHER, "Other", score=8)
    w.answer = lambda clip: no if clip["id"] == bad else None
    w.run(0.3)
    plain = w.clip("youtube-a", score=6)
    w.run(1.5)
    assert plain in [i for _t, i in w.sent] and other not in [i for _t, i in w.sent] and "refused" in w.why(other)


def test_posts_from_before_start_again_are_still_watched(w, cfg):
    first, second = maker(w, "b1"), maker(w, "o1", OTHER, "Other")
    posted(w, second)
    posted(w, first, **GONE)
    makers.note(cfg, w.store)
    w.now += 60
    makers.again(cfg, w.store)
    makers.note(cfg, w.store)
    assert not makers._stops(cfg), "the one the user knows about"
    w.now += DAY
    feature(w, second, **GONE)
    makers.note(cfg, w.store)
    assert makers._stops(cfg)["yt-a"]["name"] == "Other"
    makers.again(cfg, w.store)
    makers.note(cfg, w.store)
    assert not makers._stops(cfg)


def test_a_full_disk_stops_only_these_clips(w, cfg, monkeypatch):
    bad = maker(w, "b1")
    posted(w, bad, **GONE)
    i, plain = maker(w, "o1", OTHER, "Other"), w.clip("youtube-a")
    real = C.write_json_atomic

    def full(path, *a, **k):
        if path == makers._file(cfg):
            raise OSError(28, "No space left on device")
        return real(path, *a, **k)
    monkeypatch.setattr(C, "write_json_atomic", full)
    assert [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)] == [plain]
    feature(w, bad)                             # a later answer looks fine again
    assert "posts no more" in w.why(i) and not makers._file(cfg).exists()
    feature(w, bad, **GONE)
    monkeypatch.setattr(C, "write_json_atomic", real)
    makers.note(cfg, w.store)
    assert "yt-a" in makers._mem(cfg)["stops"]
    w.now += 60
    makers.again(cfg, w.store)
    assert "posts no more" not in w.why(i)


def test_waiting_clips_of_creators_do_not_keep_past_streams_away(w, cfg):
    for n in range(4):
        maker(w, f"b{n}", score=9)
    assert makers.fill._short(cfg, w.store, w.now), "still too few clips"
    for _ in range(4):
        w.clip("youtube-a", score=9)
    assert not makers.fill._short(cfg, w.store, w.now)


# ---------------------------------------------------------------- new videos of the user's own streamers
OWN = "UC" + "a" * 22


@pytest.fixture
def mine(w, cfg, monkeypatch):
    """The user follows @Aa, who has a new finished video. Another creator does much better."""
    cfg.streams[:] = ["https://www.youtube.com/@Aa", "https://www.twitch.tv/cc"]
    found(cfg, w.now, (OTHER, ""))
    w.feeds.update({OWN: feed(w.now, "a", new=15e6), OTHER: feed(w.now, "o", new=90e6)})
    w.meta = {f"{v}xxxxxxxxx": {"channel_id": OWN, "handle": "Aa", "streamer": "Aa"} for v in ("a0", "c0")}
    w.asked = []
    monkeypatch.setattr(trends, "resolve_handle", lambda h: w.asked.append(h) or OWN)
    w.rows = lambda: {r["channel_id"]: bool(r.get("own")) for r in makers.view(cfg, w.store)["rows"]}
    return w


def test_a_new_video_of_an_own_streamer_goes_first_and_takes_no_place_of_the_others(mine, cfg):
    w = mine
    assert OWN not in w.rows()
    w.look()
    j = w.jobs()[0]
    assert (j["vid"][:2], j["max_clips"], j["maker"]) == ("a0", makers.OWN_CLIPS, True) and w.rows() == {BEAST: False, OTHER: False, OWN: True}
    finish(cfg)
    w.feeds[OWN] = feed(w.now, "c", new=99e6)
    for want in ("o0", "b0"):
        w.now += 60
        assert w.look() and w.jobs()[0]["vid"][:2] == want, "one video a day of each"
        finish(cfg)
    w.now += 60
    assert not w.look()
    w.now += DAY - 60
    assert w.look() and w.jobs()[0]["vid"][:2] == "c0" and w.asked == ["Aa"], "its number is asked for once"


def test_the_streamer_of_a_running_hit_comes_before_the_others(mine, cfg, monkeypatch):
    cfg.streams.append("https://www.youtube.com/channel/" + BEAST)
    mine.feeds[BEAST] = feed(mine.now, new=99e6)
    monkeypatch.setattr(growth, "follows", lambda *a: {"youtube-aa": {"run": True}})
    assert mine.look() and mine.jobs()[0]["vid"][:2] == "a0"


def test_the_user_takes_an_own_streamer_off_and_adds_them_again(mine, cfg):
    mine.look()
    makers.remove(cfg, OWN)
    assert OWN not in mine.rows() and mine.jobs()[0]["status"] == "cancelled"
    mine.now += 60
    assert mine.look() and mine.jobs()[0]["vid"][:2] == "o0"
    C.write_json_atomic(trends._p(cfg, "seeded.json"), [*makers._seeded(cfg), "trendsetters"])          # as after a trend run
    trends.save_watchlist(cfg, [*trends.load_watchlist(cfg), {"channel_id": OWN, "handle": "Aa", "title": "Aa", "setter": True}])
    assert mine.rows()[OWN], "in the list again, with the rules of an own streamer"


def test_a_streamer_who_was_taken_off_does_not_come_back_when_the_number_is_forgotten(mine, cfg, monkeypatch):
    mine.look()
    makers.remove(cfg, OWN)
    finish(cfg)
    makers.again(cfg, mine.store)
    monkeypatch.setattr(trends, "resolve_handle", lambda h: 1 / 0)
    mine.now += 60
    assert mine.look() and mine.jobs()[0]["vid"][:2] == "o0", "YouTube does not answer: nothing of them, and the others go on"
    finish(cfg)
    monkeypatch.setattr(trends, "resolve_handle", lambda h: OWN)
    mine.now += 60
    assert mine.look() and mine.jobs()[0]["vid"][:2] == "b0" and OWN not in mine.rows()


def test_clips_of_an_own_streamers_video_go_out_like_clips_of_their_streams(mine, cfg):
    w = mine
    own = [w.clip("vod-youtube-aa", origin="vod", score=7, maker={"id": OWN, "vid": "a0", "name": "Aa", "own": True}) for _ in range(3)]
    others = [maker(w, score=9), maker(w, "b1", score=8.5), maker(w, "o0", OTHER, "Other", score=8)]
    assert not makers.fill._short(cfg, w.store, w.now), "they count as ready, so no past stream is needed"
    c = w.store.get(own[0])
    assert growth.hot(c, w.now, {"youtube-aa": {"run": True}}) and not growth.hot(w.store.get(others[0]), w.now, {"youtube-mrbeast": {"run": True}})
    w.run(0.9)
    sent = [i for _t, i in w.sent]
    assert {*own} < {*sent} and len({*sent} & {*others}) == 2, "three of one video in a day, and still two of the others"
    makers.stop(cfg, w.acct(), {"id": OWN, "vid": "a0", "name": "Aa"}, "removed")
    assert "YouTube removed" in w.why(w.clip("vod-youtube-aa", origin="vod", maker={"id": OWN, "vid": "c0", "name": "Aa", "own": True}))


def captions(monkeypatch, segs, lang="hi"):
    """yt-dlp that writes this track (None = the video has none). Returns the commands."""
    ran = []

    def run(cmd, **k):
        ran.append(cmd)
        if segs is not None:
            open(cmd[cmd.index("-o") + 1].replace("%(ext)s", f"{lang}-orig.json3"), "w").write(json.dumps({"events": [
                {"tStartMs": 0, "id": 1}, {"tStartMs": 900, "aAppend": 1, "segs": [{"utf8": "\n"}]}, *segs]}))
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(vod.subprocess, "run", run)
    return ran


def test_youtubes_own_captions_are_read_with_their_times(monkeypatch, tmp_path):
    ran = captions(monkeypatch, [{"tStartMs": 10000, "segs": [{"utf8": "[संगीत]"}, {"utf8": ">> आई", "tOffsetMs": 500}, {"utf8": " एम", "tOffsetMs": 700}, {"utf8": " [ __ ]", "tOffsetMs": 900}]},
                                 {"tStartMs": 20000, "segs": [{"utf8": "वाला"}]}, {"tStartMs": 99000, "segs": [{"utf8": "late"}]}])
    words, lang = vod.youtube_words({"url": "u", "vid": "v"}, tmp_path, 5.0, 60.0)
    assert (words, lang) == ([("आई", 5.5, 5.7), ("एम", 5.7, 6.3), ("वाला", 15.0, 15.6)], "hi")
    assert ran[0][ran[0].index("--sub-langs") + 1] == ".*-orig" and "--skip-download" in ran[0]
    captions(monkeypatch, None)
    assert vod.youtube_words({"url": "u", "vid": "v"}, tmp_path / "none", 0.0, 60.0) == ([], "")


@pytest.mark.parametrize("segs", [[{"tStartMs": 1000, "segs": [{"utf8": "word"}]}], None])
def test_a_creator_video_is_searched_by_its_words_in_every_niche(cfg, monkeypatch, tmp_path, segs):
    from clipper import brain, niches
    pack = niches.get(cfg, "gaming")
    assert not pack.transcript_scan
    captions(monkeypatch, segs)
    monkeypatch.setattr(brain, "transcribe_full", lambda *a: pytest.fail("a whole video is never paid for"))
    monkeypatch.setattr(brain, "budget", lambda *a: "off")
    asked = []
    monkeypatch.setattr(brain, "transcript_scan", lambda c, p, words, dur, lang, **k: asked.append((words, lang)) or [{"start": 0, "end": 20, "score": 8}])
    ctl = SimpleNamespace(tick=lambda *a: None, check=lambda: None)
    scan = lambda free: vod._brain_scan(cfg, ctl, {"id": "j"}, pack, tmp_path / "v", 0.0, 60.0, "k", "en", [], [], tmp_path, free)      # noqa: E731
    out = scan({"url": "u", "vid": "v"})
    assert asked == ([([("word", 1.0, 1.6)], "hi")] if segs else []) and bool(out["kw"].get("transcript")) is bool(segs)
    assert out["words"] == [], "the captions of a clip come from its sound as before"
    assert scan(None)["kw"] == {} and len(asked) == bool(segs)


def test_a_place_that_is_watched_again_lifts_the_segment_over_it(cfg):
    seg = lambda a, score: {"start": a, "end": a + 25.0, "hook": "h", "why": "w", "score": score}      # noqa: E731
    got = vod.build_candidates([], [], [], [], key="k", dl_start=0.0, dl_end=1386.0, dcfg=cfg.detect, max_clips=3, transcript=[seg(100, 8), seg(310, 7.5), seg(600, 10), seg(860, 10)],
                               replayed=[(319.0, 333.0, 1.0), (859.0, 873.0, 0.6)])
    assert [(c["offset"], c["pre_score"]) for c in got[:4]] == [(860, 10), (600, 10), (310, 9.0), (100, 8)]


@pytest.mark.parametrize("score, clear, payoff, left, status", [(7, "yes", "inside", 7, "pending"), (4, "yes", "inside", 4, "pending"), (7, "partly", "unsure", 5, "pending"),
                                                                (8, "partly", "inside", 7, "pending"), (8, "yes", "unsure", 7, "pending"), (5, "no", "unsure", 3, "rejected")])
def test_each_doubt_costs_a_clip_of_a_creator_a_point_and_the_bar_is_the_usual_one(rig, monkeypatch, score, clear, payoff, left, status):      # noqa: F811
    from clipper import second
    claude(monkeypatch, lambda p: reply(score=score))
    monkeypatch.setattr(second, "look", lambda *a: {"clear": clear, "payoff": payoff, "note": "nobody knows who he is", "why": "", "end": "clean", "stop": None})
    rig.go(cid="mine", vod={"uploaded": True, "maker": True}, note={"maker": {"id": BEAST, "vid": "b0", "name": "MrBeast"}})
    c = rig.store.get("mine")
    assert (c["score"], c["status"]) == (left, status) and json.loads(c["ai_json"])["score"] == left
    rig.go(cid="stream")
    assert (rig.store.get("stream")["score"], rig.store.get("stream")["status"]) == (score, "pending"), "a stream is judged as before"


# what the real AI found in YouTube's captions of two videos on 31 December: (from, to, score); the replayed places are YouTube's
BEAST_VIDEO = [(97, 130, 7), (694, 727, 7), (1042, 1073, 7), (63, 92, 6), (452, 480, 6), (1299, 1327, 6), (729, 752, 5), (994, 1027, 5), (565, 589, 4), (1250, 1274, 4)]
BEAST_AGAIN = [(305, 319, .812), (319, 333, 1.0), (485, 499, .467), (707, 721, .696), (721, 735, .722), (845, 859, .497), (859, 873, .744), (1026, 1040, .789)]
HINDI_VLOG = [(435, 474, 7), (738, 765, 6), (975, 1006, 6), (1055, 1075, 6), (120, 147, 5), (619, 638, 5), (856, 888, 5), (1150, 1177, 5), (404, 419, 4), (1014, 1038, 4), (1120, 1141, 4)]


def order(cfg, segs, again, moving, end):
    """[(offset, source)] for a video in which something moves strongly at these seconds."""
    curve = [{"t": float(t), "v": 0.95 if t in moving else 0.1} for t in range(end)]
    return [(c["offset"], c["source"]) for c in vod.build_candidates([], [], [], [], key="k", dl_start=0.0, dl_end=float(end), dcfg=cfg.detect, max_clips=3, curve=curve, replayed=again, edited=True,
            senses_peaks=[{"t": float(t), "v": 0.95, "why": []} for t in moving], transcript=[{"start": float(a), "end": float(b), "score": s, "hook": "h", "why": "w"} for a, b, s in segs])]


def test_complete_stories_go_before_places_where_only_something_moves(cfg):
    got = order(cfg, BEAST_VIDEO, BEAST_AGAIN, (57, 325, 436, 605, 1201, 1314), 1386)
    assert {694, 1042} <= {t for t, _s in got[:3]} and all(s == "transcript" for _t, s in got[:3])
    assert (325, "senses") in got, "the hottest place is still looked at"
    assert next(t for t, s in got if s == "senses") == 325
    hindi = order(cfg, HINDI_VLOG, [], (40, 300, 550, 700), 1210)
    assert hindi[0] == (435, "transcript") and {t for t, _s in hindi[1:4]} == {738, 975, 1055}
    assert order(cfg, [], BEAST_AGAIN, (325, 605), 1386)[0] == (325, "senses"), "without words as before"


def test_a_vanished_video_counts_only_on_a_public_channel_and_after_the_second_look(w, cfg):
    accounts.update(cfg, "yt-a", {"youtube": {"privacy": "private"}})
    posted(w, maker(w), gone={"since": 1, "n": 2})
    makers.note(cfg, w.store)
    assert not makers._stops(cfg)
    accounts.update(cfg, "yt-a", {"youtube": {"privacy": "public"}})
    makers.again(cfg, w.store)
    w.now += 60
    posted(w, maker(w, "b2"), gone={"since": 1, "n": 1})
    makers.note(cfg, w.store)
    assert not makers._stops(cfg)


def test_after_one_a_day_streams_go_first_whatever_the_score(w, cfg, monkeypatch):
    a, b = maker(w, score=10), maker(w, "o1", OTHER, "Other", score=9.5)
    live = [w.clip("youtube-a", score=5.5) for _ in range(3)] + [w.clip("vod-youtube-b", score=5.5, origin="vod")]
    order = lambda: [c["id"] for c, _p in posting.rank(cfg, w.acct(), w.store, w.now)]      # noqa: E731
    assert order()[0] == a and set(order()[1:5]) == {*live} and order()[5] == b
    real = growth.explores
    monkeypatch.setattr(growth, "explores", lambda *x: True)
    assert order()[0] == a and set(order()[1:5]) == {*live}, "also in the 1 in 5"
    monkeypatch.setattr(growth, "explores", real)
    w.run(0.9)
    sent = [i for _t, i in w.sent]
    assert sent[0] == a and set(sent[1:5]) == {*live} and len(sent) == 6, "not even to have another streamer than the last post"


def test_no_job_starts_or_goes_on_after_the_switch(w, cfg, monkeypatch):
    jid = w.look()
    ran = []
    monkeypatch.setattr(vod, "_pipeline", lambda *a: ran.append(1))
    vod._claim_next(cfg)
    ctl = vod.JobCtl(cfg, jid, threading.Event())
    ctl.check()
    cfg.youtube.big_creators = False
    ctl._last_chk = 0
    with pytest.raises(vod.Cancelled):
        ctl.check()
    assert vod.run_job(cfg, w.store, jid)["status"] == "cancelled" and not ran


def test_the_worker_takes_a_waiting_job_back_before_it_claims(w, cfg, monkeypatch):
    w.look()
    makers.stop(cfg, w.acct(), {"vid": "b1", "name": "MrBeast"}, "removed")
    stop, ran = threading.Event(), []
    monkeypatch.setattr(vod, "run_job", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(vod, "_claim_next", lambda c, real=vod._claim_next: (stop.set(), real(c))[1])
    vod.VodWorker(cfg, w.store, stop).run()
    assert not ran and w.jobs()[0]["status"] == "cancelled"


def test_a_stream_of_the_user_is_cut_first(w, cfg, monkeypatch):
    jid = w.look()
    vod._claim_next(cfg)
    ctl = vod.JobCtl(cfg, jid, threading.Event())
    with vod._txn(cfg) as jobs:
        vod.add_job(jobs, url="u", platform="youtube", vid="mine", max_clips=1)
    with pytest.raises(vod.Paused):
        ctl.check()
    monkeypatch.setattr(makers, "_next", 0.0)
    monkeypatch.setattr(makers, "look", lambda *a: pytest.fail("a past stream was found"))
    monkeypatch.setattr(makers.fill, "look", lambda *a: "job")
    makers.idle(cfg, w.store)


def test_the_switch_is_asked_again_right_before_the_upload(w, cfg):
    i = maker(w)
    w.store.claim_auto(i, "yt-a", "youtube", 99, 0, w.now)
    assert w.worker._may_send(w.store.get(i), False), "its own claim does not count"
    makers.stop(cfg, w.acct(), {"vid": "b1", "name": "MrBeast"}, "blocked")
    assert not w.worker._may_send(w.store.get(i), False) and w.worker._may_send(w.store.get(w.clip()), False)


def test_nothing_goes_out_when_youtube_could_not_be_read_for_a_day(w, cfg):
    posted(w, maker(w, "b1"))
    i, plain = maker(w, "b2"), w.clip("youtube-a")
    w.now += DAY - 60
    assert w.why(i) == ""
    w.now += 120
    assert "could not read" in w.why(i) and w.why(plain) == ""
    seen(w)
    assert w.why(i) == ""


def test_start_again_is_not_lost_while_the_feeds_are_read(w, cfg, monkeypatch):
    makers.stop(cfg, {"id": "other"}, {"vid": "b1", "name": "x"}, "removed")
    real = trends._fetch_feed
    monkeypatch.setattr(trends, "_fetch_feed", lambda r: (makers.again(cfg, w.store), real(r))[1])
    assert w.look() and not makers._stops(cfg)


def test_one_video_without_an_answer_does_not_hold_up_the_others(w, cfg):
    found(cfg, w.now, (OTHER, ""))
    w.meta["o0xxxxxxxxx"] = RuntimeError("network")
    assert w.look() and w.jobs()[0]["vid"][0] == "b" and "o0xxxxxxxxx" not in makers._mem(cfg)["seen"]


def test_members_only_takes_no_daily_place(w, cfg):
    found(cfg, w.now, (OTHER, ""))
    w.meta["o0xxxxxxxxx"] = {"closed": "Join this channel"}
    assert w.look() and w.jobs()[0]["vid"][0] == "b" and "o0xxxxxxxxx" in makers._mem(cfg)["seen"]


@pytest.mark.parametrize("play, closed", [({"status": "OK"}, ""), ({"status": "UNPLAYABLE", "reason": "Join this channel"}, "Join this channel"), ({"status": "LOGIN_REQUIRED"}, "LOGIN_REQUIRED")])
def test_what_youtube_says_about_playing_it(monkeypatch, play, closed):
    monkeypatch.setattr(vod.srcmod, "http_get", lambda *a, **k: "")
    monkeypatch.setattr(vod.srcmod, "yt_initial", lambda h: ({}, {"playabilityStatus": play, "videoDetails": {"title": "t", "lengthSeconds": "900", "author": "A", "isLiveContent": False}}))
    assert vod._youtube_meta({"url": "u"})["closed"] == closed


def test_the_name_in_the_credit_is_clean(cfg):
    c = makers.credit(cfg, {"handle": "", "streamer": "I <3 Food\nhttps://x.y #1 @me", "vid": "v"})
    assert c.count("\n") == 1 and not set("<>#@") & set(c) and "https://x.y" not in c


@pytest.mark.parametrize("rule, blocked", [(None, ""), ({"blocked": ["KP"]}, ""), ({"blocked": ["IN"]}, "1 countries"), ({"blocked": [f"A{i}" for i in range(10)]}, "10 countries"),
                                           ({"allowed": []}, "most countries"), ({"allowed": ["IN", "US"]}, "")])
def test_a_block_is_seen_in_the_numbers_we_read_anyway(w, cfg, monkeypatch, rule, blocked):
    i = maker(w)
    posted(w, i)
    asked = []

    def api(self, key, what, q, units):
        asked.append(q)
        return {"items": [{"id": v, "statistics": {"viewCount": "5"}, "contentDetails": {"regionRestriction": rule} if rule else {}} for v in q["id"].split(",")]}
    monkeypatch.setattr(trends, "api_key", lambda c: "k")
    monkeypatch.setattr(trends.Budget, "api", api)
    w.now += 1.5 * HOUR
    growth.read(cfg, w.store, w.now)
    assert ["v-" + i in q["id"] for q in asked] == [True], "one call for all posts, as before"
    assert json.loads(w.store.get_post(i, "yt-a")["features"]).get("blocked", "") == blocked
    makers.note(cfg, w.store)
    assert bool(makers._stops(cfg)) is bool(blocked)


def test_the_judge_knows_it_and_the_description_links_the_video(cfg):
    from test_names import ctx, reply
    c = ctx(vod={"uploaded": True, "maker": True}, credit=makers.credit(cfg, {"handle": "MrBeast", "vid": "hUYP14z7zOQ", "streamer": "MrBeast"}))
    d = ai.validate({**reply(), "setting": "show"}, c, cfg)
    assert not d["sensitive"] and "From: @MrBeast\nFull video: https://youtu.be/hUYP14z7zOQ" in d["description"]
    assert "https://youtu.be/hUYP14z7zOQ" in ai.strip_promo(d["description"]), "it is still there when the clip leaves"
    assert "finished, edited video" in ai.build_prompt(c, cfg)
    c = ctx(vod={"uploaded": True})
    assert "finished, edited video" not in ai.build_prompt(c, cfg)
    cfg.youtube.mention_channels = False
    assert makers.credit(cfg, {"handle": "MrBeast", "vid": "v", "streamer": "MrBeast"}).startswith("From: MrBeast\n")


def test_the_link_is_added_when_the_description_lost_it(cfg):
    from clipper import gameplay
    raw = json.dumps({"maker": {"credit": "From: @MrBeast\nFull video: https://youtu.be/v1"}})
    assert gameplay.add_credits("Text\n\n#shorts", raw, 5000) == "Text\n\nFrom: @MrBeast\nFull video: https://youtu.be/v1\n\n#shorts"
    whole = "Text\n\nFrom: @MrBeast\nFull video: https://youtu.be/v1\n\n#shorts"
    assert gameplay.add_credits(whole, raw, 5000) == whole and gameplay.add_credits("a", "{}", 5000) == "a"


def test_full_screen_waits_for_the_user(w):
    assert "most of the picture is cut off" in w.why(maker(w, layout="crop")) and w.why(maker(w, "b2", layout="split")) == ""


@pytest.mark.parametrize("own", [True, False])
def test_the_way_through_the_past_stream_job(cfg, w, monkeypatch, tmp_path, own):
    from clipper import cutter, vodchat
    seen = []
    monkeypatch.setattr(vodchat, "fetch", lambda *a: (_ for _ in ()).throw(vodchat.ChatUnavailable("no chat")))
    monkeypatch.setattr(vod, "download", lambda c, ctl, m, s, e, d, p: {"file": tmp_path / "v.mp4", "dl_start": 0.0, "dl_dur": 1300.0, "how": "test"})
    monkeypatch.setattr(vod, "loudness", lambda *a: [(float(i), -20.0) for i in range(1300)])
    monkeypatch.setattr(vod, "_brain_scan", lambda *a: {"kw": {}, "info": {}, "words": [], "heard": {}})
    monkeypatch.setattr(vod, "build_candidates", lambda *a, **k: [{"offset": 100.0 * i, "source": "senses", "pre_score": 5, "spike": {"source": "senses"}} for i in (2, 4)])
    monkeypatch.setattr(imports, "_look", lambda *a: ((1, 1), [[(0.4 - i / 50, 0.8, 0.6 + i / 50, 0.85)] if own else [] for i in range(14)], []))
    monkeypatch.setattr(story, "from_vod", lambda *a: pytest.fail("a story is one more clip of the same video"))

    def cut(c, store, cid, ctx, *a):
        seen.append((c.captions.enabled, ctx))
        return {"status": "pending", "score": 7, "title": "t"}
    monkeypatch.setattr(cutter, "analyse_and_render", cut)
    jid = w.look()
    vod._claim_next(cfg)
    j = vod.run_job(cfg, w.store, jid)
    assert j["status"] == "done", j["error"]
    assert [on for on, _c in seen] == [not own] * 2 and cfg.captions.enabled
    c = seen[0][1]
    assert c["note"]["maker"] == {"id": BEAST, "vid": "b0xxxxxxxxx", "name": "MrBeast", "credit": c["credit"]} and c["vod"]["maker"] and "youtu.be/b0xxxxxxxxx" in c["credit"]
    assert c["face"] == [0.5, 0.5, 0, 0]


def test_the_page(w, cfg, api):
    got = json.loads(api.get("/api/vod")[1])["makers"]
    assert got["on"] and [r["title"] for r in got["rows"]] == ["MrBeast"]
    code, body = api.post("/api/makers", {"remove": BEAST})
    assert code == 200 and json.loads(body)["makers"]["rows"] == [] and api.post("/api/makers", {"remove": BEAST})[0] == 400
    assert api.post("/api/makers", {"again": True})[0] == 200
    assert api.post("/api/settings", {"youtube": {"big_creators": False}})[0] == 200 and not json.loads(api.get("/api/vod")[1])["makers"]["on"]


def test_an_error_does_not_stop_the_queue(w, cfg, monkeypatch):
    monkeypatch.setattr(makers, "_next", 0.0)
    monkeypatch.setattr(makers, "look", lambda *a: 1 / 0)
    makers.idle(cfg, w.store)
