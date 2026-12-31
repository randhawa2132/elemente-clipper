"""Multi-account posting engine: per-account eligibility, caps and pacing, one worker thread per account, and the
manual "post this clip to these accounts" path used by the review page.

Rules in short: a clip is posted to an account at most once (the posts table claim is atomic). Auto accounts pick the
best eligible clip when their gap, quiet hours and daily cap allow. When that is (next_slot) follows from the posts table
alone, so a restart, a second process and the page all work out the same time. Manual posts ignore criteria, gaps, quiet hours and
the user's own daily number, but never the platform ceiling.
"""
from __future__ import annotations

import contextlib
import json
import logging
import random
import sqlite3
import threading
import time
from collections import Counter
from datetime import datetime
from types import SimpleNamespace

from . import accounts, audience, captions, growth, instagram, levels, makers, notify, secrets, series, storage, watermark, youtube
from . import platform_utils as pu
from .config import write_text_atomic
from .store import may_be_there

log = logging.getLogger("clipper.posting")

TICK_S = {"youtube": 15.0, "instagram": 30.0}
IG_PAUSE_S = 3600.0
SETUP_PAUSE_S = 3600.0
BAD_PAUSE_S = 6 * 3600.0
FAIL_BACKOFF_S = 600.0
FAIL_BACKOFF_MAX_S = 7200.0
SYNC_EVERY_S = 10.0
DAY = 86400.0
SENSITIVE = "sensitive: check it, then post it by hand"
FULL_STREAMER = "this streamer already has"
KEPT = 0.15                 # of the daily number: 3 of 20 places only for strong clips, while others would go out ahead of their time
FULL_PAUSE_S = 3600.0       # the channel's own upload limit: tried again every hour
FAR_BEHIND = 0.6            # under this part of the daily number in 24 hours, posts come faster (a fresh start, or after a time without internet)
USUAL_A_DAY = 4          # posts a day of one streamer, whatever the account allows: only hot clips and a streamer whose clip is doing well get the account's number
FOLLOW_MORE = 10         # posts a day more for a streamer whose clip is doing well: with 4, a replay of 29 December left out clips that got 1,804 and 2,884 views
FEW = 3                  # past streams start when fewer clips than this can go out now (fill.py)
MIN_SCORE = 5.0          # never posted by itself below this, whatever the account says
MIN_GAP_MIN = 25.0       # between two automatic posts on YouTube, whatever the account says
NO_AI = "no AI title: check it, then post it by hand"
CHECK_FIRST = "Check your channel first, this video may already be there"
WAITS = (storage.Unavailable, youtube.NotReached)       # nothing was sent and nothing is wrong with the clip


class Withdrawn(Exception):
    """The account was switched off, removed or set to Manual before the upload began, or another try took over. Nothing was sent."""


class PostError(RuntimeError):
    """A post failed; the message is already scrubbed of secrets."""


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def account_lock(account_id: str) -> threading.Lock:
    """One upload at a time per account (manual posts and the auto worker share it)."""
    with _locks_guard:
        return _locks.setdefault(account_id, threading.Lock())


STUCK_S = 60.0           # from the claim until post_one holds the lock


def _upload_file(cfg, clip_id: str, account_id: str):
    return cfg.data_dir / "posting" / f"{clip_id}@{account_id}.lock"


@contextlib.contextmanager
def _uploading(cfg, clip_id: str, account_id: str):
    """Held while a post runs. The system lets go of it when the process ends, whatever happened, so free_stuck can tell. The file is never
    deleted: one that waits for it would then hold a lock that nobody else sees."""
    # shortcut: one empty file stays for each post, delete those of last year when there are 100,000
    with pu.file_lock(_upload_file(cfg, clip_id, account_id)):
        yield


def free_stuck(cfg, store) -> int:
    """Posts still marked "posting" that no process is working on (it was killed, or could not write down the result): from now on
    "check your channel first". They keep counting for the daily number and the gap."""
    n = 0
    for p in store.posting():
        if abs(time.time() - (p["created_wall"] or 0)) < STUCK_S:      # one from the future: the clock was set back
            continue
        try:
            with pu.file_lock(_upload_file(cfg, p["clip_id"], p["account_id"]), blocking=False):
                if store.reset_stuck_posts(p):
                    n += 1
                    c = store.get(p["clip_id"]) or {}
                    notify.send(cfg, "upload_failed", "A post was cut off", f"“{(c.get('title') or p['clip_id'])[:80]}” was on its way when Clipper stopped. "
                                "It is not sent again by itself, so it never appears twice. Look at your channel: if it is missing, post it again on the start page.", phone=True, once=f"cut {p['clip_id']}")
        except OSError as e:                 # held, or the disk is full: asked again in a moment
            if not isinstance(e, pu.LockBusy):
                log.warning("cannot tell whether %s is still being posted: %s", p["clip_id"], e)
    if n:
        log.warning("%d post(s) ended without a result: check the channel before posting them again", n)
    return n


def find_unclear(cfg, store, acct: dict, now: float) -> int:
    """Uploads that ended without an answer: when the channel's own public list shows one, it is written down as posted. Not found proves
    nothing (a new video can be missing there for a while), so then the page asks the user. Nothing is ever posted again from here."""
    rows = [r for r in store.unclear(acct["id"]) if now - r["created_wall"] < 2 * DAY]
    if not rows or acct["platform"] != "youtube" or not str(acct.get("remote_id") or "").startswith("UC"):
        return 0
    from . import trends
    n, feed = 0, trends.parse_feed(trends._fetch(trends.FEED_URL.format(acct["remote_id"]), timeout=15))
    names = [trends.clean(r["title"][:100], 150) for r in rows]
    for r, name in zip(rows, names):
        if names.count(name) > 1:               # nobody can say which of them it is
            continue
        hit = [e for e in feed["entries"] if e["title"] == name and not store.has_video(e["video_id"]) and -600 <= (trends.parse_ts(e["published"]) or 0) - r["created_wall"] <= 6 * 3600]
        if len(hit) == 1 and store.is_there(r["clip_id"], acct["id"], hit[0]["video_id"], f"https://youtube.com/shorts/{hit[0]['video_id']}", legacy_channel(acct)):
            log.info("%s: the upload of %s did arrive", acct["id"], r["clip_id"])
            n += 1
    return n


def forecast(cfg, acct: dict, store, now: float) -> str:
    """What the rules of this account and the lowest score for a clip would have done with the clips of the last 7 days, as one sentence.
    shortcut: the shortest gap is used and what growth.py and levels.py hold back is left out, so it is an upper limit."""
    lim, crit, cap = acct.get("limits") or {}, acct.get("criteria") or {}, cap_today(acct, store, now)
    clips = [c for c in store.list() if (c.get("created_wall") or 0) > now - 7 * DAY and c.get("origin") != "tiktok" and not series.of(c)
             and (c["status"] in ("pending", "uploaded") or c["status"] == "rejected" and str(c.get("error") or "").startswith("score "))]
    if len(clips) < 5:
        return ""
    left = [c for c in clips if (c.get("score") or 0) >= cfg.ai.min_score and eligible(cfg, acct, {**c, "status": "pending"}, store, c["created_wall"], [], past=True)[0]]
    left.sort(key=lambda c: -(c.get("score") or 0))
    t, sent, gap, age = now - 7 * DAY, [], _lim(acct).min_minutes_between_posts * 60, 3600.0 * float(crit.get("max_age_hours", 24))
    while t < now and left:
        day = [k for at, k in sent if at > t - DAY]
        c = None if len(day) >= cap else next((c for c in left if 0 <= t - c["created_wall"] <= age and day.count(streamer_key(c)) < int(lim.get("per_streamer_daily", 5))), None)
        if (end := quiet_until(acct, t)) or not c:
            t = max(end or 0, t + 300)
            continue
        left.remove(c)
        sent.append((t, streamer_key(c)))
        t += max(gap, 300)
    return f"With these rules {'about ' if sent else ''}{len(sent)} of {len(clips)} clips from the last 7 days would have gone out{' by themselves' if sent else ', so nothing would be posted'}."


def hot_held(cfg, acct: dict, store, now: float, rows=None) -> list[dict]:
    """Hot clips that only wait for a look of the user: [{id, name, why}]. A clip with a fault is not one, nobody can post that."""
    if stopped(cfg) or acct.get("mode") != "auto" or not acct.get("enabled", True):
        return []
    follow, out = growth.follows(store, now, audience.of(acct)), []
    for c, _p, why in queue(cfg, acct, store, now) if rows is None else rows:
        ai = _ai(c)
        if not why or (ai.get("check") or {}).get("why") or not growth.hot(c, now, follow):
            continue
        f = youtube.clip_flags(c)
        if f["sensitive"]:
            why = f["sensitive_reason"] or "it may be sensitive"
        elif why == NO_AI:
            why = "it has no AI title"
        elif why != (ai.get("audience") or {}).get("held") or not (ai.get("audience") or {}).get("ask"):
            continue
        why = str(why).strip().rstrip(".")
        out.append({"id": c["id"], "name": c.get("display_name") or c.get("channel") or "", "why": why[:1].lower() + why[1:160] if why[1:2].islower() or why[1:2] == " " else why[:160]})
    return out


def tell_hot(cfg, acct: dict, store, now: float) -> None:
    """One message for each of them, also over a restart."""
    told = accounts.runtime(cfg, acct["id"]).get("told_hot") or []
    new = [h for h in hot_held(cfg, acct, store, now) if h["id"] not in told]
    if new:
        for h in new:
            if not notify.phone_room(cfg, notify.HOT):      # asked when there is a place again
                break
            told.append(h["id"])
            notify.send(cfg, "run", f"{h['name']} clip waits for your check", h["why"][:1].upper() + h["why"][1:] + ". It is fresh, so look soon: the start page shows it.", phone=True, once=notify.HOT + h["id"],
                        click=f"/?clip={h['id']}")
        accounts.set_runtime(cfg, acct["id"], told_hot=told[-100:])


TOLD_S = 30 * 60            # a place within half an hour needs no question
BIG_S, WAIT_S = 600.0, 2 * 3600.0      # big moments within 10 minutes share one message; the others at most one every 2 hours


def no_place(cfg, acct: dict, store, now: float, rows=None) -> list[tuple[dict, float | None]]:
    """Clips that nothing holds but the daily number, best first, each with the time it may go out by itself (None = not known). A strong clip is
    in it too when places are free but the clips before it, the usual pace or the quiet hours keep it over half an hour, or when it is still waiting after 8 minutes."""
    if stopped(cfg) or acct.get("mode") != "auto" or not acct.get("enabled", True):
        return []
    cap, walls = cap_today(acct, store, now), store.post_walls(acct["id"], now - DAY, True)
    out, late = [], set()
    at, usual, gap, i = next_slot(acct, store, now, hot=True)[0], next_slot(acct, store, now)[0], _lim(acct).min_minutes_between_posts * 60, 0
    follow = growth.follows(store, now, audience.of(acct))
    for c, _p, why in queue(cfg, acct, store, now) if rows is None else rows:
        if FULL_STREAMER in why:
            out.append((c, None))
        elif not why:
            k = cap - 1 - i                     # the place it gets is the one of the k-th newest post, when that is 24 hours old
            t = max((at if growth.urgent(c, now, follow) else usual) + i * gap, walls[k] + DAY if 0 <= k < len(walls) else 0)
            made = c.get("created_wall") or 0
            if strong(c) and t - now > 300 and (t - made > TOLD_S or now - made > 480):      # after 8 minutes no longer trusting t: newer ones can come before it again and again
                late.add(c["id"])
            if k < len(walls) or c["id"] in late:
                out.append((c, t if k >= 0 else None))
            i += 1
    return [(c, t) for c, t in out if t is None or t - now > TOLD_S or c["id"] in late]


def _in_words(c: dict) -> str:
    return f"“{(c.get('title') or c['id'])[:70]}” ({c.get('display_name') or c.get('channel') or ''}, {c.get('duration') or 0:.0f} s, score {c.get('score') or 0:.0f})"


def tell_no_place(cfg, acct: dict, store, now: float) -> None:
    """Over the daily number the user decides. A big moment is asked at once, those of the next 10 minutes together. The others are collected: one
    message every 2 hours, none at night, and only when there is a new one."""
    rt = accounts.runtime(cfg, acct["id"])
    if float(rt.get("paused_until") or 0) > now or accounts.state(cfg, acct, now) != "connected":
        return                                      # YouTube takes nothing now, also not by hand
    told, rows = rt.get("asked") or [], no_place(cfg, acct, store, now)
    again = rt.get("asked_once") in notify.phone_state(cfg)["again"]        # the last collected message did not go out in time: what still waits comes in a new one
    new = [(c, t) for c, t in rows if c["id"] not in told]
    n = store.posts_since(acct["id"], now - DAY, True)
    full = f"{n} went out by themselves in the last 24 hours."
    big = [(c, t) for c, t in new if strong(c) and now - (c.get("created_wall") or 0) < DAY]
    if big and now - float(rt.get("asked_big") or 0) >= BIG_S and notify.phone_room(cfg, notify.BIG):
        c, t = big[0]
        if len(big) == 1:
            title, text = f"{c.get('display_name') or 'A streamer'}: post this one too?", f"{_in_words(c)}. {full} " + (f"If you do nothing, it may go out at {notify.clock(cfg, t)}." if t else "It waits in Up next.")
        else:
            title, text = f"{len(big)} big moments: post them too?", " ".join(_in_words(c) + "." for c, _t in big[:3]) + f" {full} They wait in Up next."
        accounts.set_runtime(cfg, acct["id"], asked=[*told, *(c["id"] for c, _t in big)][-300:], asked_big=round(now))      # first: a restart in between must not ask twice
        notify.send(cfg, "run", title, text, phone=True, once=notify.BIG + c["id"], click=f"/?clip={c['id']}" if len(big) == 1 else "/?clip=")
        return
    rest = [c for c, _t in rows] if again else [c for c, _t in new if not strong(c) or now - (c.get("created_wall") or 0) >= DAY]
    if rest and now - float(rt.get("asked_rest") or 0) >= WAIT_S and not notify.night(cfg, now):
        k, once = len(rows), f"{notify.WAIT}{now:.0f}"
        accounts.set_runtime(cfg, acct["id"], asked=[*told, *(c["id"] for c in rest if c["id"] not in told)][-300:], asked_rest=round(now), asked_once=once)
        notify.send(cfg, "run", f"{k} clip{'s wait' if k > 1 else ' waits'} for you", f"Best: {_in_words(rows[0][0])}. {full} Post the ones you like.", phone=True, once=once, click="/?clip=")


# ---------------------------------------------------------------- "Stop posting" on the start page
TAKEN_BACK = "You stopped posting before this one went out. Press Post to send it."


def _stop_file(cfg):
    return cfg.data_dir / "posting_stopped"


def stopped(cfg) -> bool:
    """The user stopped everything that goes out by itself: automatic posts, imports with "Post when ready" and the next parts of stories."""
    return _stop_file(cfg).exists()


def _stopped_at(cfg) -> float:
    try:
        return float(_stop_file(cfg).read_text(encoding="utf-8"))
    except ValueError:                      # made by hand with touch (docs/FAQ.md, putting back a backup)
        return _stop_file(cfg).stat().st_mtime


def too_late(cfg, asked: float) -> bool:
    """Was this post by hand asked for before the user stopped everything? One asked for after that goes out."""
    try:
        return asked < _stopped_at(cfg)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def take_back(cfg, store) -> None:
    """Posts by hand from before the stop stay in the list, also those that come back unsent later, even after the user started again."""
    with contextlib.suppress(OSError):
        store.take_back(_stopped_at(cfg), TAKEN_BACK)


def set_stopped(cfg, store, on: bool) -> None:
    if on == stopped(cfg):
        return
    if on:
        write_text_atomic(_stop_file(cfg), repr(time.time()))
        take_back(cfg, store)
    else:
        take_back(cfg, store)
        for a in accounts.list(cfg):          # a silent day is counted from here
            accounts.set_runtime(cfg, a["id"], auto_since=time.time())
        _stop_file(cfg).unlink(missing_ok=True)


# ---------------------------------------------------------------- clip facts
def _ai(clip: dict) -> dict:
    try:
        return json.loads(clip.get("ai_json") or "{}") or {}
    except ValueError:
        return {}


_lang_cache: dict = {"key": None, "at": 0.0, "map": {}}


def _stream_langs(cfg) -> dict[str, str]:
    """stream_key -> spoken language from the configured streams (cached 30 s)."""
    key = (tuple(cfg.streams), id(cfg))
    now = time.time()
    if _lang_cache["key"] == key and now - _lang_cache["at"] < 30:
        return _lang_cache["map"]
    m: dict[str, str] = {}
    try:
        from .sources import parse_all
        for s in parse_all(cfg):
            m[s.key] = str(s.lang or "en").lower()
    except Exception:  # noqa: BLE001
        pass
    _lang_cache.update(key=key, at=now, map=m)
    return m


def clip_lang(cfg, clip: dict) -> str:
    """Spoken language of the clip's stream: the AI record if it has one, else the stream's configured lang."""
    d = _ai(clip)
    if d.get("lang"):
        return str(d["lang"]).lower()
    return _stream_langs(cfg).get(str(clip.get("stream_key") or clip.get("channel") or ""), "en")


def _streamer_names(clip: dict) -> set[str]:
    out = {str(clip.get(k) or "").strip().lower() for k in ("display_name", "stream_key", "channel")}
    key = streamer_key(clip)
    if "-" in key:
        out.add(key.split("-", 1)[1].lower())
    out.discard("")
    return out


def streamer_key(clip: dict) -> str:
    """One key for a streamer's live and past streams."""
    return str(clip.get("stream_key") or clip.get("channel") or "").removeprefix("vod-")


def legacy_channel(acct: dict) -> str:
    """Old channel name for a YouTube account id (yt-main -> main)."""
    return acct["id"][3:] if acct["id"].startswith("yt-") else acct["id"]


# ---------------------------------------------------------------- eligibility / ranking / caps
def eligible(cfg, acct: dict, clip: dict, store, now: float | None = None, posts: list[dict] | None = None, past: bool = False) -> tuple[bool, str]:
    """May this account auto-post this clip? Criteria only: caps, gaps and quiet hours are the worker's business. past: an old clip, for
    forecast, whose video may be deleted."""
    now = now or time.time()
    crit = acct.get("criteria") or {}
    if clip.get("status") != "pending":
        return False, f"clip is {clip.get('status')}"
    imported = clip.get("origin") == "tiktok"
    if imported and clip.get("auto_post") != acct["id"]:
        return False, "it goes out on another account" if clip.get("auto_post") else "imported: post it by hand"
    if not past and not storage.clip_video(cfg, clip):
        return False, storage.no_video(cfg, clip)
    if fault := (_ai(clip).get("check") or {}).get("why"):
        return False, fault
    posts = store.posts_for_clip(clip["id"]) if posts is None else posts
    mine = next((p for p in posts if p["account_id"] == acct["id"]), None)
    if mine and mine["status"] in ("posted", "posting", "queued"):
        return False, f"already {mine['status']} on this account"
    if mine and mine["status"] == "skipped":
        return False, "YouTube refused it, so another clip is tried first"
    if mine and mine["status"] == "failed":
        return False, CHECK_FIRST if may_be_there(mine) else "a previous attempt failed: post it by hand"
    other = [p for p in posts if p["platform"] == acct["platform"] and may_be_there(p)]
    if other and not crit.get("skip_if_on_platform", True):      # an account that was removed here may be this same channel
        here = {a["id"]: a.get("remote_id") for a in accounts.list(cfg)}
        other = [p for p in other if p["account_id"] not in here or here[p["account_id"]] and here[p["account_id"]] == acct.get("remote_id")]
    if other:
        return False, CHECK_FIRST if any(p["status"] == "failed" for p in other) else f"already on another {acct['platform']} account"
    waits = store.part_waits(clip["id"], acct["id"], now, False)
    if series.promised(store, clip, acct["id"]):       # part 1 announced it: the account's wishes were asked before part 1 went out
        waits = waits or audience.why_not(acct, clip, _ai(clip))
        return not waits, waits
    f = youtube.clip_flags(clip)
    if f["sensitive"]:
        return False, SENSITIVE
    if missing := (_ai(clip).get("second") or {}).get("why"):
        return False, missing
    if _ai(clip).get("maker") and not past and (wait := makers.waits(cfg, store, acct, clip, now)):
        return False, wait
    if youtube.clip_source(clip) != "ai" and not getattr(cfg.youtube, "autopost_heuristic", False):
        return False, NO_AI
    wrong = audience.why_not(acct, clip, _ai(clip))
    if imported:                        # "Post when ready" is the user's own choice: the account's wishes do not count
        return not wrong, wrong
    least = max(MIN_SCORE, float(crit.get("min_score", 0)))
    if not float(clip.get("score") or 0.0) >= least:
        return False, f"scored under {least:g}"
    if crit.get("bangers_only") and not f["banger"]:
        return False, "not a banger"
    streamers = [s.lower() for s in crit.get("streamers") or []]
    if streamers and not (_streamer_names(clip) & set(streamers)):
        return False, "the streamer is not in this account's list"
    lang = clip_lang(cfg, clip)
    langs = [x.lower() for x in crit.get("langs") or []]
    if langs and lang not in langs:
        return False, f"the language ({lang}) is not in this account's list"
    if lang in [x.lower() for x in crit.get("exclude_langs") or []]:
        return False, f"the language ({lang}) is excluded for this account"
    age_h, most = (now - (clip.get("created_wall") or now)) / 3600.0, float(crit.get("max_age_hours", 24))
    if age_h > most:                    # before the language, which the page asks about: a yes would not help here
        return False, f"older than {most:g} hours"
    if wrong:
        return False, wrong
    origin = clip.get("origin") or "live"
    if origin not in accounts.ORIGINS:
        return False, "imported: post it by hand"
    if origin not in (crit.get("origins") or accounts.ORIGINS):
        return False, f"clips from {'past' if origin == 'vod' else 'live'} streams are off for this account"
    return not waits, waits


def wanted(clip: dict, account_id: str) -> bool:
    """An import with "Post when ready" for this account, or the next part of a story whose part 1 the user posted: it goes out by itself
    also when the account is on Manual."""
    return account_id in str(clip.get("auto_post") or "").split() and (clip.get("origin") == "tiktok" or series.of(clip) is not None)


def strong(clip: dict) -> bool:
    """The AI saw something big in it."""
    return bool(_ai(clip).get("banger")) or (clip.get("score") or 0) >= 7


def early(acct: dict, store, now: float):
    """Which hot clips may go out before the usual time. The last places of a day are only for strong ones: the many clips of a runaway streamer
    come every 25 minutes, and the biggest moment is often in the last hour of the stream. At the usual pace every clip may take those places, so
    a day without a big moment still gets its number. The streamer keeps some of its own places too."""
    cap, per = cap_today(acct, store, now), store.posts_by_stream_since(acct["id"], now - DAY, True)
    keep = int(cap * KEPT)
    room = store.posts_since(acct["id"], now - DAY, True) < cap - keep
    return lambda c: strong(c) or room and per.get(streamer_key(c), 0) < cap - cap // 5 - keep


def queue(cfg, acct: dict, store, now: float | None = None) -> list[tuple[dict, float, str]]:
    """All waiting clips, best first (newest first between equals), each with why it cannot go out by itself on this
    account now. "" = it can. Hot clips come before all others, then one clip a day of a big creator's video (makers.py), and 1 post in 5 is of
    the streamer with the fewest (growth.py)."""
    now = now or time.time()
    clips = store.list("pending")
    posts = store.posts_for_clips([c["id"] for c in clips])
    per = store.posts_by_stream_since(acct["id"], now - DAY, True)
    most = int((acct.get("limits") or {}).get("per_streamer_daily", 5))
    aud = audience.of(acct)
    follow, score = growth.follows(store, now, aud), growth.new_choice(cfg, store, now, aud)
    careful = bool(score) and store.posts_since(acct["id"], now - 3 * 3600) > 0 and growth.fewer(cfg, store, now, aud)
    new = growth.explores(store, acct["id"])      # the 1 in 5: the streamer with the fewest posts in 30 days
    test = getattr(cfg.youtube, "new_choice", False)          # rules the exam did not support (BRIEF 46e)
    month = store.posts_by_stream_since(acct["id"], now - 30 * DAY) if new else {}
    changed, hours = levels.rules(store, aud), levels.trial(store, "", "hours", aud)
    out, ahead, last = [], set(), set()
    due = {c["id"] for c in clips if series.promised(store, c, acct["id"])}
    kept = series.kept_places(store, acct["id"], clips, now)
    cap = cap_today(acct, store, now) if kept or any(series.of(c) for c in clips) else 0
    share = (n := cap_today(acct, store, now)) - n // 5         # one streamer never fills more than 4 of 5 places of a day
    free = cap - store.posts_since(acct["id"], now - DAY, True) - kept
    down = (captions.stt_state() or {}).get("since")
    for c in clips:
        ok, why = eligible(cfg, acct, c, store, now, posts.get(c["id"], []))
        key, ai = streamer_key(c), _ai(c)
        part = series.of(c)
        size = len(part["ids"]) if part else 1
        if c["id"] in due:
            pass                                 # promised to the viewers: only its gap and the account's gap hold it
        elif ok and (kept and free < 1 or 1 < size <= cap and free < size):
            why = "there is no room left today for all parts of this story" if size > 1 else "the last posts of the day are kept for the next part of a story"
        elif ok and c.get("origin") != "tiktok" and per.get(key, 0) >= (limit := share if follow.get(key, {}).get("run") else min(most + FOLLOW_MORE, share) if key in follow else most if growth.hot(c, c.get("created_wall") or now, follow) else min(most, USUAL_A_DAY)):       # hot when it was made: a big moment that had to wait stays one
            why = f"{FULL_STREAMER} {limit} posts in 24 hours"
        elif ok and down and c.get("origin") != "tiktok" and (c.get("created_wall") or 0) > float(down) - 1800 and not ai.get("heard") and not growth.hot(c, now, follow):
            why = "it was made while captions did not work, so it waits until they do"
        elif ok:
            why = growth.stale(c, now) if test and key not in follow else ""
            if not why and key not in follow:
                why = levels.waits(store, changed, hours, c, now)
            if not why and score and not new and (ai.get("bar") or {}).get("weaker"):
                why = "clearly weaker than your best clips"
        p = youtube.priority(c, cfg.youtube) * (growth.freshness(c, now) if test else 1.0)
        if new:
            p -= 1000.0 * month.get(key, 0)          # between streamers with as many posts the better clip
        elif score and c.get("origin") != "tiktok":
            guess = score(growth.known(c, ai, now))
            p = 10 ** guess
            if not why and careful and guess < score.base:
                why = "last week missed the goal, so clips below your usual result wait"
        if (changed["first"] or changed["wait"]) and not new:
            kinds = {*growth.groups(growth.about(c, ai, now))}
            if kinds & {*changed["first"]}:
                ahead.add(c["id"])
            if kinds & {*changed["wait"]} and key not in follow:
                last.add(c["id"])                # never blocked: when nothing better waits, it goes out
        out.append((c, p, why))
    held = {c["id"]: why for c, _p, why in out}
    for i, (c, p, why) in enumerate(out):        # part 1 goes only when nothing but its turn holds the others
        s = series.of(c) if not why else None
        if s and s["n"] == 1 and (bad := next(((k, held[x]) for k, x in enumerate(s["ids"][1:], 2) if held.get(x) and "is not on this channel yet" not in held[x]), None)):
            out[i] = (c, p, f"part {bad[0]} of this story waits: {bad[1]}")
    top = {c["id"] for c, _p, why in out if not why and growth.hot(c, now, follow) and not (new and follow.get(streamer_key(c), {}).get("run"))}
    look = {c["id"] for c, _p, why in out if why == SENSITIVE and growth.hot(c, now, follow)}       # only the user's yes is missing, and it gets old: shown right behind the hot ones
    # The score does not know the biggest ones (our record had a 5), and nothing else that we measure does. So the streamer of a runaway hit
    # takes turns: the best clip, then the newest one. Strong clips always first.
    run = {k for k, v in follow.items() if v.get("run")}
    newest = bool(run) and sum(n for k, n in store.posts_by_stream_since(acct["id"], now - 30 * DAY).items() if k in run) % 2 == 1

    def turn(c):
        if c["id"] not in top or strong(c):
            return 0, 0
        return (1, -(c.get("created_wall") or 0)) if newest and streamer_key(c) in run else (2, 0)
    # between equals first the one that opens with a face or movement, then the clip that drew these hours, so that a good hour can be told
    # from a good streamer; then the newest
    big = {c["id"] for c, _p, _why in out if makers.guest(_ai(c))}
    lead = max(((p, c["id"]) for c, p, why in out if c["id"] in big and not why), default=(0, ""))[1] if big and makers.turn(store, acct["id"], now) else ""
    out.sort(key=lambda t: (t[0]["id"] in big and t[0]["id"] != lead, t[0]["id"] not in due or bool(t[2]), t[0]["id"] not in top, t[0]["id"] not in look, t[0]["id"] != lead, turn(t[0]), t[0]["id"] in last, t[0]["id"] not in ahead, -t[1], not growth.clear(t[0]), not growth.opens_well(_ai(t[0])), growth.drawn(t[0]["id"]) != growth.block(now), -(t[0].get("created_wall") or 0)))
    return out


def rank(cfg, acct: dict, store, now: float | None = None) -> list[tuple[dict, float]]:
    """The clips that can go out by themselves on this account now, best first."""
    return [(c, p) for c, p, why in queue(cfg, acct, store, now) if not why]


def held_back(cfg, acct: dict, store, now: float, rows=None) -> list[str]:
    """Reasons of the waiting clips that could go out if this account had no minimum score of its own and no "bangers only".
    More clips from past streams would not help then: most of them would wait for the same reason."""
    free = {**acct, "criteria": {**(acct.get("criteria") or {}), "min_score": 0, "bangers_only": False}}
    ids = {c["id"] for c, _p in rank(cfg, free, store, now)}
    return [why for c, _p, why in (queue(cfg, acct, store, now) if rows is None else rows) if why and c["id"] in ids]


def cap_today(acct: dict, store, now: float | None = None) -> int:
    """Daily number for the account: ramp (week 1, 2, 3+ counted from ramp_start or its first post), clamped by the
    user's posts_per_day and the platform ceiling."""
    now = now or time.time()
    lim = acct.get("limits") or {}
    ceil = accounts.CEILING.get(acct["platform"], 100)
    cap = min(int(lim.get("posts_per_day", 10)), ceil, (levels.rules(store, audience.of(acct))["cap"] if acct["platform"] == "youtube" else None) or ceil)
    ramp = [int(x) for x in lim.get("ramp") or []]
    if not ramp:
        return cap
    start = None
    rs = str(lim.get("ramp_start") or "").strip()
    if rs:
        try:
            start = datetime.fromisoformat(rs).timestamp()
        except ValueError:
            start = None
    if start is None:
        start = store.first_post_wall(acct["id"])
    if start is None:
        return min(cap, ramp[0], ceil)
    week = max(0, int((now - start) // (7 * DAY)))
    return min(cap, ramp[min(week, len(ramp) - 1)], ceil)


def _lim(acct: dict) -> SimpleNamespace:
    """The account's limits under the names youtube.quiet_until / next_gap_seconds expect."""
    lim = acct.get("limits") or {}
    least = MIN_GAP_MIN if acct.get("platform") == "youtube" else 0.0
    return SimpleNamespace(min_minutes_between_posts=max(least, float(lim.get("min_gap_min", 20))),
                           max_minutes_between_posts=float(lim.get("max_gap_min", 60)),
                           quiet_hours=lim.get("quiet_hours", ""), quiet_tz=lim.get("quiet_tz", "America/New_York"))


UPLOAD_S = 30.0              # what an upload usually takes
QUIET_SPREAD_S = 1800.0      # the first post after quiet hours comes up to this much later, not on the minute every day


def quiet_until(acct: dict, now: float | None = None) -> float | None:
    """When posting may start again if `now` is in the quiet hours or the random minutes after them, else None."""
    now, lim = now or time.time(), _lim(acct)
    end = youtube.quiet_until(lim, now) or youtube.quiet_until(lim, now - QUIET_SPREAD_S)
    if end is None:
        return None
    end += QUIET_SPREAD_S * random.Random(f"{acct['id']} quiet {end:.0f}").random()
    return end if now < end else None


def next_slot(acct: dict, store, now: float | None = None, hot: bool = False, quiet: bool | None = None) -> tuple[float, str]:
    """(earliest time of the next automatic post, what holds it: "" | "cap" | "quiet"). The random part is seeded with the clip of the last post,
    so asking again gives the same answer, and plan() knows it before that clip is out. The usual clips are spread over the posting hours: then
    the 24 hours free a place about every hour, and a big moment never finds all of them used up at once. Far behind the daily number the gap
    shrinks, down to half. hot: a clip that goes out ahead waits only for the smallest gap and the daily number, not for the quiet hours: what
    happens now is old in the morning. quiet=True: those hours hold it too."""
    now = now or time.time()
    cap, walls, last = cap_today(acct, store, now), store.post_walls(acct["id"], now - DAY, True), store.last_post(acct["id"])
    at, held = now, ""
    if last:
        rnd = random.Random(f"{acct['id']} {last['clip']}").random()
        # 0.9: aiming at the exact number loses about one post a day, because each post must wait for yesterday's to be 24 h old
        behind = 0.9 * (max(0.5, (len(walls) + 1) / cap) if len(walls) < FAR_BEHIND * cap else 1.0)
        gap = _lim(acct).min_minutes_between_posts * 60 if hot else youtube.next_gap_seconds(_lim(acct), cap, rnd, behind)
        at = max(now, last["wall"] + gap)
    if len(walls) >= cap:
        free = walls[cap - 1] + DAY
        if free >= at:
            at, held = free, "cap"
    q = quiet_until(acct, at) if quiet or quiet is None and not hot else None
    if q:
        at, held = q, held or "quiet"
    return at, held


def _run_waits(acct: dict, store, follow: dict) -> set[str]:
    """The streamer of the runaway hit, when it is the turn of the others: then one of those may go out early."""
    return {k for k, v in follow.items() if v.get("run")} if growth.explores(store, acct["id"]) else set()


def choose(cfg, acct: dict, store, now: float, auto: bool = True, rows=None) -> tuple[dict | None, bool]:
    """The clip that goes out by itself now: the best one, if possible of another streamer than the last post. And whether only a clip that goes
    ahead was wanted. The worker asks it, and plan() for the hours to come."""
    follow = growth.follows(store, now, audience.of(acct))
    first = now < next_slot(acct, store, now)[0]           # only for a hot clip
    part = now >= next_slot(acct, store, now, hot=True, quiet=True)[0]         # the promised part of a story may be early, but not in the quiet hours
    run = _run_waits(acct, store, follow) if part else set()
    spare = early(acct, store, now)
    ready = [r for r in (rank(cfg, acct, store, now) if rows is None else [(c, p) for c, p, why in rows if not why]) if (auto or wanted(r[0], acct["id"])) and (not first or spare(r[0]) and (growth.urgent(r[0], now, follow) or run and streamer_key(r[0]) not in run) or part and series.promised(store, r[0], acct["id"]))]
    ready = [r for r in ready if not store.same_moment(r[0]["id"])]           # claim_auto refuses it, and then nothing would go out
    big = [c["id"] for c, _p in ready if makers.guest(_ai(c))]          # one a day has its turn (queue), the others only take the places that nothing else wants
    ready = [r for r in ready if r[0]["id"] not in big[makers.turn(store, acct["id"], now):]] or ready
    last = streamer_key({"stream_key": (store.last_post(acct["id"]) or {}).get("key")})
    return next((c for c, _p in ready if streamer_key(c) != last or growth.hot(c, now, follow) or series.promised(store, c, acct["id"])), ready[0][0] if ready else None), first


def _later(why: str) -> str:
    """A reason why a clip waits, said about the hours to come."""
    if why.startswith(FULL_STREAMER):
        return f"{why.removeprefix(FULL_STREAMER).split()[0]} other clips of this streamer go first, and that is the most for one day"
    return {makers.ONE_A_DAY: "another clip of this video goes first, one a day",
            makers.FULL_DAY: f"{makers.POSTS_A_DAY} other clips from videos of big creators go first, and that is the most for one day"}.get(why, why)


def plan(cfg, acct: dict, store, start: float, end: float) -> dict[str, dict]:
    """{clip id: {"at": when it goes out by itself} or {"why": it does not until `end`}}, if nothing new comes: the choice of the worker, played
    forward on a copy."""
    t, out, auto = start, {}, acct.get("mode") == "auto"
    with store.copy() as copy:
        for i, r in enumerate(copy.queued_manual(acct["id"]), 1):           # what the user has ordered goes first
            copy.played(r["clip_id"], acct["id"], acct["platform"], t + i * UPLOAD_S, manual=True)
        while t < end:
            if (at := next_slot(acct, copy, t, hot=True)[0]) > t:
                t = at
                continue
            rows = queue(cfg, acct, copy, t)
            for c, _p, why in rows:
                if why:
                    out.setdefault(c["id"], {"why": _later(why)})
            clip = choose(cfg, acct, copy, t, auto, rows)[0]
            if clip:
                out[clip["id"]] = {"at": t}
                copy.played(clip["id"], acct["id"], acct["platform"], t + UPLOAD_S)
            else:                       # until more may go out, or a limit of 24 hours ends
                t = min((x for x in (next_slot(acct, copy, t, hot=True, quiet=True)[0], next_slot(acct, copy, t)[0]) if x > t), default=t + 900)
        for c in copy.list("pending"):
            out.setdefault(c["id"], {"why": "this account is on Manual" if not auto and not wanted(c, acct["id"]) else
                                     "another clip shows the same moment" if copy.same_moment(c["id"]) else "better clips go first"})
    return out


_plans: dict[str, tuple] = {}          # account: (what the plan was made from, when, the plan)
_planning: set[str] = set()


def planned(cfg, acct: dict, store, now: float, rows, pc: dict) -> tuple[dict[str, dict], bool]:
    """(plan() for 24 hours from the next post on, is it the newest one). rows = queue(), pc = pace(). It takes seconds, so it is made beside the
    page, which asks again: when a clip, a post or a rule has changed, else every 10 minutes."""
    if not rows:
        return {}, True
    if pc["off"]:
        return {c["id"]: {"why": pc["off"]} for c, _p, _why in rows}, True
    at = max(pc["at"] or 0, now)
    key = json.dumps([str(store.path), pc["at"] if at > now else 0, [(c["id"], c.get("score"), why) for c, _p, why in rows], acct.get("limits"), acct.get("criteria"), acct.get("mode")])
    made = _plans.get(acct["id"])
    if made and made[0] == key and now - made[1] < 600:
        return made[2], True

    def make():
        when = now
        try:
            got = plan(cfg, acct, store, at, at + DAY)
        except Exception:  # noqa: BLE001  (the page works without it)
            log.exception("no plan for %s", acct["id"])
            got, when = {c["id"]: {"why": "the times could not be worked out, Clipper tries again"} for c, _p, _why in rows}, now - 540       # in a minute
        _plans[acct["id"]] = key, when, got
        _planning.discard(acct["id"])
    if acct["id"] not in _planning:
        _planning.add(acct["id"])
        threading.Thread(target=make, daemon=True, name="plan").start()
    return made[2] if made else {}, False


def route_youtube(cfg, clip: dict, channel: str | None = None) -> dict | None:
    """The YouTube account a clip belongs on: the old channel name if given, else the account whose language or
    streamer list matches, else the account the cutter chose (yt_channel), else yt-main, else the first one."""
    yts = accounts.list(cfg, "youtube")
    if not yts:
        return None
    by_id = {a["id"]: a for a in yts}
    if channel:
        return by_id.get(channel) or by_id.get("yt-" + channel)
    lang = clip_lang(cfg, clip)
    names = _streamer_names(clip)
    for a in yts:
        crit = a.get("criteria") or {}
        langs = [x.lower() for x in crit.get("langs") or []]
        streamers = [x.lower() for x in crit.get("streamers") or []]
        if (langs and lang in langs) or (streamers and names & set(streamers)):
            return a
    want = youtube.clip_channel(clip)
    cand = by_id.get("yt-" + want) or by_id.get(want)
    if cand and not (cand.get("criteria") or {}).get("langs"):
        return cand
    for a in yts:
        if lang not in [x.lower() for x in (a.get("criteria") or {}).get("exclude_langs") or []] \
                and not (a.get("criteria") or {}).get("langs"):
            return a
    return by_id.get("yt-main") or yts[0]


# ---------------------------------------------------------------- one post
def _send(cfg, acct: dict, clip: dict, progress=None, still=None) -> tuple[str, str]:
    video = storage.clip_video(cfg, clip)
    if not video:
        why = storage.no_video(cfg, clip)
        raise (storage.Unavailable if why == storage.NOT_CONNECTED else RuntimeError)(why)
    clip = dict(clip, path=str(video))
    try:   # burned-in watermark is made per account at post time; the master clip stays clean
        clip = dict(clip, path=str(watermark.path_for(cfg, clip, acct)))
    except Exception as e:  # noqa: BLE001
        log.warning("watermark failed for %s on %s, posting the clean clip: %s", clip.get("id"), acct.get("id"),
                    secrets.scrub(e)[:300])
    if still and not still():       # asked last: waiting for the turn and the watermark can take minutes
        raise Withdrawn("Nothing was posted: the account was switched off, removed or set to Manual before the upload began.")
    if acct["platform"] == "youtube":
        r = youtube.upload_to(cfg, acct, clip)
    else:
        r = instagram.publish_to(cfg, acct, clip, progress=progress)
    return str(r[0]), str(r[1])


SETUP_ERRORS = (youtube.SetupNeeded, instagram.SetupNeeded, instagram.IGAuthError)


def is_setup_error(e: BaseException) -> bool:
    return isinstance(e, SETUP_ERRORS)


def post_one(cfg, store, acct: dict, clip: dict, **kw) -> tuple[str, str]:
    """See _post_one. Holds the mark that tells every process that this upload is running; without it nothing is sent."""
    held = False
    try:
        with _uploading(cfg, clip["id"], acct["id"]):
            held = True
            return _post_one(cfg, store, acct, clip, **kw)
    except OSError as e:
        if held:
            raise
        log.warning("no lock file for %s: %s", clip["id"], e)
    return _post_one(cfg, store, acct, clip, **kw, broken=storage.Unavailable(
        "Nothing was posted: Clipper cannot write to the server disk. Free some space, then try again."))


def _post_one(cfg, store, acct: dict, clip: dict, manual: bool = False, progress=None, claimed: float | bool = False,
              queued: bool = False, still=None, broken: Exception | None = None, asked: float = 0.0) -> tuple[str, str]:
    """Claim, post and record one clip on one account. claimed: what store.claim_* returned. queued: a manual post that waited for the worker, so it goes back to
    the queue when the USB drive is out or Google does not answer (after a click the user sees the failure). Raises QuotaExceeded / IGRateLimit (nothing is recorded as a
    failure), setup errors, or PostError(scrubbed message) after recording the failure and notifying."""
    cid, aid, plat = clip["id"], acct["id"], acct["platform"]
    if not claimed and not store.claim_post(cid, aid, plat, manual):
        raise PostError("this clip is already posted or being posted on that account")
    if claimed:                 # a computer that slept between the claim and the lock: free_stuck may have given the clip to another try
        row = store.get_post(cid, aid) or {}
        if row.get("status") != "posting" or claimed is not True and row["created_wall"] != claimed:
            raise Withdrawn("Nothing was posted by this try: it waited too long and another one may have taken over.")
    if plat == "instagram":
        store.mirror_ig_posting(cid)
    name = acct.get("name") or aid
    taken = lambda: manual and bool((store.get_post(cid, aid) or {}).get("error"))      # noqa: E731  (a claim has no error until take_back writes one)
    try:
        with account_lock(aid):
            if broken:
                raise broken
            remote_id, url = _send(cfg, acct, series.described(store, clip, acct), progress, lambda: (not still or still()) and not taken())
    except (youtube.QuotaExceeded, instagram.IGRateLimit) as e:
        store.release_post(cid, aid, requeue=manual, note=secrets.scrub(e)[:300])
        if plat == "instagram":
            store.clear_ig_mirror(cid, secrets.scrub(e)[:300])
            instagram.PROGRESS.pop(cid, None)
        raise
    except Exception as e:  # noqa: BLE001
        if plat == "youtube" and isinstance(e, (TimeoutError, ConnectionError)):
            e = youtube.Unclear()
        msg = secrets.scrub(e)[:500] or e.__class__.__name__
        if (maker := _ai(clip).get("maker")) and isinstance(e, (youtube.ChannelRefused, youtube.BadVideo)):
            makers.stop(cfg, acct, maker, "refused")
        if plat == "instagram":
            instagram.PROGRESS.pop(cid, None)
        waits = isinstance(e, (*WAITS, Withdrawn))
        if manual and waits and (taken() or too_late(cfg, asked or (claimed if isinstance(claimed, float) else time.time()))):
            store.mark_post_failed(cid, aid, TAKEN_BACK)
            raise Withdrawn(TAKEN_BACK) from None
        if isinstance(e, youtube.NotReached):
            msg += " Clipper tries again by itself." if queued or not manual else " Nothing was posted: post it again in a few minutes."
        if (is_setup_error(e) or waits) and not manual or waits and queued:
            store.release_post(cid, aid, requeue=queued, note=msg)      # not the clip's fault: it can go once reconnected
            if plat == "instagram":
                store.clear_ig_mirror(cid, msg)
            raise type(e)(msg) from None
        store.mark_post_failed(cid, aid, msg)
        log.warning("post to %s failed for %s: %s", aid, cid, msg)
        ev = "ig_failed" if plat == "instagram" else "upload_failed"
        notify.count("upload_failed")
        notify.send(cfg, ev, f"Post to {name}: no answer" if isinstance(e, youtube.Unclear) else f"Post to {name} failed", f"{(clip.get('title') or cid)[:80]}: {msg[:120]}")
        if is_setup_error(e) or isinstance(e, youtube.BadVideo):
            raise type(e)(msg) from None
        raise PostError(msg) from None
    try:
        store.mark_post_done(cid, aid, remote_id, url, legacy_channel(acct) if plat == "youtube" else None)
    except sqlite3.Error as e:          # free_stuck marks it "check your channel first"
        log.error("%s was posted to %s as %s, but that could not be written down: %s", cid, aid, url, e)
        raise PostError("The video was posted, but Clipper could not write that down. Check your channel.") from None
    if plat == "instagram":
        instagram.PROGRESS.pop(cid, None)
    notify.count("ig_uploaded" if plat == "instagram" else "uploaded", clip.get("stream_key") or clip.get("channel"))
    notify.send(cfg, "ig_uploaded" if plat == "instagram" else "uploaded", f"Posted to {name}",
                clip.get("title") or cid, subtitle=url)
    return remote_id, url


def _manual_block(cfg, store, acct: dict | None, clip: dict) -> str:
    """Why a manual post to this account is refused ("" = fine)."""
    if acct is None:
        return "no such account"
    if not acct.get("enabled", True):
        return "this account is turned off"
    st = accounts.state(cfg, acct)
    if st == "not_connected":
        return "account is not connected"
    if st == "expired":
        return "the sign-in has expired: reconnect it"
    if audience.of(clip) != audience.of(acct):
        return "it was made for other viewers than this account has"
    if fault := (_ai(clip).get("check") or {}).get("why"):
        return fault
    p = store.get_post(clip["id"], acct["id"])
    if p and p["status"] in ("posted", "posting"):
        return f"already {p['status']} on this account"
    ceil = accounts.CEILING.get(acct["platform"], 100)
    if store.posts_since(acct["id"], time.time() - DAY) >= ceil:
        return f"platform limit reached ({ceil} posts in 24 hours)"
    return ""


def post_now(cfg, store, clip_id: str, account_ids, queue: bool = False, progress=None) -> dict:
    """Post one clip to the chosen accounts right now. Claims each post (manual) and uploads in background threads,
    one at a time per account. Returns immediately:
        {"accepted": [ids], "rejected": [{"account_id", "reason"}], "threads": [...], "wait": callable(timeout)}
    queue=True only leaves the posts for the running clipper's account workers (they go first, ignoring gaps)."""
    clip = store.get(clip_id)
    out: dict = {"accepted": [], "rejected": [], "threads": []}
    if not clip:
        return {**out, "rejected": [{"account_id": a, "reason": "no such clip"} for a in account_ids]}
    if clip["status"] in ("skipped",) or not storage.clip_video(cfg, clip):
        return {**out, "rejected": [{"account_id": a, "reason": storage.no_video(cfg, clip)} for a in account_ids]}
    seen: set[str] = set()
    for aid in account_ids:
        if aid in seen:
            continue
        seen.add(aid)
        acct = accounts.get(cfg, aid)
        why = _manual_block(cfg, store, acct, clip)
        if not why:
            ok = (store.queue_post if queue else store.claim_post)(clip_id, aid, acct["platform"], True)
            if not ok:
                why = store.part_waits(clip_id, aid, time.time(), True) or (
                    "the same moment is already posted or queued in another video" if store.same_moment(clip_id) else "already queued, posting or posted on this account")
        if why:
            out["rejected"].append({"account_id": aid, "reason": why})
            continue
        out["accepted"].append(aid)
        series.follow_by_hand(store, clip, aid)
        if not queue and acct["platform"] == "instagram":
            store.mirror_ig_posting(clip_id)       # the page follows ig_status while the thread runs
        if not queue:
            t = threading.Thread(target=_run_claimed, args=(cfg, store, acct, clip_id, progress, ok), daemon=True,
                                 name=f"post-{aid}")
            out["threads"].append(t)
            t.start()

    def wait(timeout: float | None = None) -> bool:
        end = None if timeout is None else time.time() + timeout
        for t in out["threads"]:
            t.join(None if end is None else max(0.0, end - time.time()))
        return not any(t.is_alive() for t in out["threads"])
    out["wait"] = wait
    return out


def _run_claimed(cfg, store, acct, clip_id, progress=None, claim: float | bool = True):
    try:
        clip = store.get(clip_id)
        post_one(cfg, store, acct, clip, manual=True, progress=progress, claimed=claim,
                 still=lambda: (accounts.get(cfg, acct["id"]) or {}).get("enabled", False) and not too_late(cfg, claim))
        works(cfg, acct)
    except Exception as e:  # noqa: BLE001  (post_one already recorded it)
        if not isinstance(e, (PostError,)):
            log.warning("manual post to %s for %s did not complete: %s", acct["id"], clip_id, secrets.scrub(e)[:200])
            try:   # a quota / setup error leaves the row requeued or released: say why on the page
                if is_setup_error(e):
                    store.mark_post_failed(clip_id, acct["id"], secrets.scrub(e)[:500])
                    set_error(cfg, acct["id"], secrets.scrub(e)[:300], isinstance(e, youtube.ChannelRefused))
            except Exception:  # noqa: BLE001
                pass


def set_error(cfg, account_id: str, msg: str, refused: bool = False):
    """The account cannot post. refused: YouTube said no to the channel. After error_until it is tried again, but the error stays
    until a post or a Test succeeds."""
    accounts.set_runtime(cfg, account_id, error=msg, error_until=round(time.time() + SETUP_PAUSE_S), refused=refused or None)


def can_try(cfg, acct: dict, now: float) -> bool:
    """Connected, or refused by YouTube a while ago."""
    rt = accounts.runtime(cfg, acct["id"])
    return accounts.state(cfg, acct, now) == "connected" or bool(rt.get("error") and rt.get("refused")) and now >= float(rt.get("error_until") or 0)


def clear_error(cfg, account_id: str):
    accounts.set_runtime(cfg, account_id, error=None, error_until=None, refused=None)


def _needs_you(cfg, acct: dict, msg: str, kind: str = "sign-in"):
    """One notice when an account stops working, then one a day per kind of problem. Kept in the runtime file, so a restart does
    not send it again."""
    told, now = accounts.runtime(cfg, acct["id"]).get("told") or {}, time.time()
    if abs(now - told.get(kind, 0)) < DAY:
        return
    notify.send(cfg, "ig_login" if acct["platform"] == "instagram" else "login",
                f"Elemente Clipper: {acct.get('name') or acct['id']} needs attention", msg[:200])
    accounts.set_runtime(cfg, acct["id"], told={**told, kind: now})      # last: a kill in between must not cost the message (the phone takes it once a day)


def silent_since(cfg, acct: dict, store, now: float) -> float | None:
    """An account on Auto that posted nothing for a day: since when. Whatever the reason is, it may not stay silent about that."""
    if stopped(cfg) or acct.get("mode") != "auto" or not acct.get("enabled", True):
        return None
    rt = accounts.runtime(cfg, acct["id"])
    since = max((store.last_post(acct["id"]) or {}).get("wall") or rt.get("waits_since") or now, rt.get("auto_since") or 0)
    return since if now - since >= DAY else None


def _silent(cfg, acct: dict, store, now: float, up: float) -> None:
    """One notice with the reason that the page gives. The next one only after a post went out again. up = seconds this worker runs: right
    after a start clips may simply not have had their turn."""
    if not store.last_post(acct["id"]) and not accounts.runtime(cfg, acct["id"]).get("waits_since"):
        accounts.set_runtime(cfg, acct["id"], waits_since=now)       # nothing was ever posted: a day from now
    since = silent_since(cfg, acct, store, now)
    if not since or up < 3600 or accounts.runtime(cfg, acct["id"]).get("silent") == since:
        return
    p = pace(cfg, acct, store, now)
    if p["alert"]:                              # the sign-in: told already
        return
    accounts.set_runtime(cfg, acct["id"], silent=since)
    notify.send(cfg, "run", f"{acct.get('name') or acct['id']}: no post for a day",
                p["why"].replace("{time}", notify.clock(cfg, p["at"] or now)), phone=True)


def works(cfg, acct: dict):
    """A post or a Test succeeded: the error goes, and whoever was told about it hears that it is over."""
    told = accounts.runtime(cfg, acct["id"]).get("told")
    clear_error(cfg, acct["id"])
    if told:
        accounts.set_runtime(cfg, acct["id"], told=None)
        notify.send(cfg, "ig_login" if acct["platform"] == "instagram" else "login",
                    f"Elemente Clipper: {acct.get('name') or acct['id']} works again", "Clipper can post to this account again.")


# ---------------------------------------------------------------- thumbnails on YouTube
THUMB_TRIES = 4
THUMB_DAYS = 7


def thumb_note(post: dict, rt: dict, now: float) -> dict | None:
    """Why this posted video does not have our thumbnail, for its card: {why, at}. None = it has it, or it is on its way."""
    t = post.get("thumb") or ""
    if post.get("status") != "posted":
        return None
    if t.startswith(("refused: ", "not set: ")):
        return {"why": f"This video has no thumbnail from Clipper. {t.split(': ', 1)[1]}", "at": None}
    if t == "unsure":
        return {"why": "Clipper cannot see whether the thumbnail arrived. Check it in YouTube Studio.", "at": None}
    if t in ("wait", "sending") and now < float(rt.get("thumb_until") or 0) and rt.get("thumb_why"):
        return {"why": f"The thumbnail is not on YouTube yet. {rt['thumb_why']} Clipper tries again at {{time}}.", "at": rt["thumb_until"]}
    return None


def thumb_trouble(cfg, store, acct: dict, now: float) -> dict | None:
    """For "Needs you": how many videos of this account miss their thumbnail, and why. A single refusal is shown for one day."""
    if acct["platform"] != "youtube" or not acct.get("enabled", True):
        return None
    rt = accounts.runtime(cfg, acct["id"])
    if now < float(rt.get("thumb_until") or 0) and rt.get("thumb_why"):
        n = store.thumbs_missing(acct["id"], now - THUMB_DAYS * DAY, waiting=True)
        return {"n": n, "why": f"{rt['thumb_why']} Clipper tries again at {{time}}.", "at": rt["thumb_until"], "verify": bool(rt.get("thumb_told"))} if n else None
    n = store.thumbs_missing(acct["id"], now - DAY)
    return {"n": n, "why": "The reason is on the clip. You can set the thumbnail yourself in YouTube Studio.", "at": None, "verify": False} if n else None


def set_thumbnails(cfg, store, acct: dict, now: float):
    """One step for one posted video. The post itself is finished: nothing here changes, repeats or holds it."""
    if acct["platform"] != "youtube" or not (p := store.thumb_due(acct["id"], now)):
        return
    rt = accounts.runtime(cfg, acct["id"])
    if now < float(rt.get("thumb_until") or 0):
        return
    age, picture = now - (p["posted_wall"] or 0), cfg.clips_dir / p["clip_id"] / "thumb.jpg"
    if not picture.is_file() or age > THUMB_DAYS * DAY or (p["thumb_tries"] or 0) >= THUMB_TRIES:
        store.set_thumb(p, "not set: " + ("The picture is gone." if not picture.is_file() else f"YouTube did not take it in {THUMB_TRIES} tries." if (p["thumb_tries"] or 0) >= THUMB_TRIES
                                        else f"It did not work for {THUMB_DAYS} days."))
        return

    def sending() -> bool:              # written down before the picture goes out, so a restart knows
        if not store.set_thumb(p, "sending", now + 600):
            return False
        p.update(thumb="sending", thumb_next=now + 600)
        return True
    state, again, hold, why = p["thumb"], now + (60 if age < 900 else 600), 0.0, ""
    try:
        got = youtube.set_thumbnail(cfg, acct, p["remote_id"], picture, sending, blind=age > 1800, sent=p["thumb"] == "sending")
        if got == "wait":
            state = "wait"
        else:
            state, again = got, None
            if got == "done" and (rt.get("thumb_told") or rt.get("thumb_until")):
                accounts.set_runtime(cfg, acct["id"], thumb_told=None, thumb_until=None, thumb_why=None)
            log.info("thumbnail of %s on %s: %s", p["remote_id"], acct["id"], got)
    except youtube.ThumbRefused as e:
        log.warning("thumbnail of %s refused: %s", p["remote_id"], e)
        state, again = ("wait", now + DAY) if e.channel else (f"refused: {e}", None)
        if e.channel:
            hold, why = DAY, str(e)     # the others would be refused too: one try a day
        if not rt.get("thumb_told"):
            accounts.set_runtime(cfg, acct["id"], thumb_told=round(now))
            notify.send(cfg, "login" if e.channel else "upload_failed", f"{acct.get('name') or acct['id']}: thumbnails are missing on YouTube",
                        f"{e} Your videos stay posted.")
    except youtube.RateLimited:
        state, hold, why = "wait", 6 * 3600.0, "YouTube takes no more thumbnails from this channel for now."
    except youtube.QuotaExceeded:
        state, hold, why = "wait", youtube.seconds_until_pacific_midnight(), "The daily limit of the YouTube API is used up."
    except youtube.SetupNeeded:
        hold = 3600.0                   # the posts say it already
    except youtube.NotReached:
        state, again = p["thumb"], now + 600        # maybe it arrived: "sending" stays, and YouTube is asked first
    if hold:
        again = now + hold
        accounts.set_runtime(cfg, acct["id"], thumb_until=round(again), thumb_why=why or None)
    store.set_thumb(p, state, again)


# ---------------------------------------------------------------- the worker
class AccountWorker(threading.Thread):
    """One thread per enabled account. Each tick: queued manual posts first, then (auto mode) the next best clip."""

    def __init__(self, cfg, store, account_id: str, stop: threading.Event | None = None):
        super().__init__(daemon=True, name=f"acct-{account_id}")
        self.cfg, self.store, self.account_id = cfg, store, account_id
        self.stop_evt = stop or threading.Event()
        acct = accounts.get(cfg, account_id) or {"platform": "youtube"}
        self.tick_s = TICK_S.get(acct["platform"], 30.0)
        self.not_before = 0.0                     # after a failed post
        self.fails = 0                            # in a row
        rt = accounts.runtime(cfg, account_id)    # a pause outlives a restart
        self.paused_until = float(rt.get("paused_until") or 0)
        self.paused_reason = str(rt.get("paused_reason") or "")
        self._setup_pause = bool(rt.get("error"))
        self.began = self.looked = self.searched = self.asked = 0.0            # first tick, the last look for a silent day (_silent), for lost uploads and for hot clips that wait
        self.retry_at: dict[str, float] = {}      # queued posts that wait for the USB drive or for Google

    # -- helpers
    def _acct(self) -> dict | None:
        return accounts.get(self.cfg, self.account_id)

    def effective_mode(self, acct: dict) -> str:
        forced = acct["platform"] == "youtube" and bool((self.cfg.cli_overrides or {}).get("youtube", {}).get("autopost"))
        return "auto" if forced else acct.get("mode", "manual")

    def _may(self, manual: bool) -> bool:
        """May this account still post? Read anew before every post: the user can change it while another one is uploading."""
        a = self._acct()
        return bool(a) and a.get("enabled", True) and (manual or self.effective_mode(a) == "auto")

    def _may_send(self, clip: dict, manual: bool, asked: float = 0.0) -> bool:
        if not manual and _ai(clip).get("maker") and makers.waits(self.cfg, self.store, self._acct() or {"id": self.account_id, "platform": ""}, clip, time.time()):
            return False                        # switched off or stopped since the claim
        return not (too_late(self.cfg, asked) if manual else stopped(self.cfg)) and self._may(manual or wanted(clip, self.account_id))

    def _publish_state(self):
        """What the page needs from this worker (posting.pace works out the rest)."""
        now = time.time()
        paused = self.paused_until > now
        try:
            accounts.set_runtime(self.cfg, self.account_id, paused_until=round(self.paused_until) if paused else None,
                                 paused_reason=self.paused_reason if paused else None,
                                 retry_wall=round(self.not_before) if self.not_before > now else None)
        except Exception:  # noqa: BLE001
            log.debug("runtime state not written")

    def _pause(self, seconds: float, reason: str, error: str | None = None, refused: bool = False):
        self.paused_until = time.time() + seconds
        self.paused_reason = reason
        self._setup_pause = bool(error)
        log.warning("%s paused for %.0f min: %s", self.account_id, seconds / 60, reason)
        if error:
            try:
                set_error(self.cfg, self.account_id, error, refused)
            except Exception:  # noqa: BLE001
                pass

    def _channel_error(self, acct: dict, msg: str, refused: bool = False):
        self.store.forget_refused(acct["id"])          # no clip is to blame
        self._pause(SETUP_PAUSE_S, "needs reconnecting", error=msg or "needs reconnecting", refused=refused)
        _needs_you(self.cfg, acct, msg, "refused" if refused else "sign-in")

    def _only_that_clip(self):
        """Another clip went out after a 403, so the channel is fine and the refused clip is not tried again by itself."""
        for p in self.store.refused_once(self.account_id):
            said = p["error"].partition(" It says: ")[2].partition(" Look at the channel")[0]
            self.store.mark_post_failed(p["clip_id"], self.account_id, f"YouTube refused this video but took the next one.{' It says: ' + said if said else ''} "
                                        "Change its title or description, then post it again.")

    def _on_error(self, acct: dict, e: BaseException, clip: dict):
        msg = secrets.scrub(e)[:300]
        if isinstance(e, youtube.RateLimited):
            self._pause(IG_PAUSE_S, "YouTube asked for a break after too many requests")
            return
        if isinstance(e, youtube.QuotaExceeded):
            full, now = isinstance(e, youtube.ChannelFull), time.time()
            wait = FULL_PAUSE_S if full else youtube.seconds_until_pacific_midnight()
            self._pause(wait, "the channel reached YouTube's own upload limit" if full else "YouTube takes no more uploads today")
            if abs(now - (accounts.runtime(self.cfg, acct["id"]).get("limit_told") or 0)) >= DAY:
                accounts.set_runtime(self.cfg, acct["id"], limit_told=round(now))
                at = notify.clock(self.cfg, now + wait)
                notify.send(self.cfg, "run", f"{acct.get('name') or acct['id']}: YouTube takes no more videos for now",
                            (f"The channel reached YouTube's own upload limit. Clipper tries again at {at}, then every hour." if full else
                             f"YouTube's daily limit is used up. Posting goes on at {at}.") + " Your clips wait, you need to do nothing.", phone=True)
            return
        if isinstance(e, instagram.IGRateLimit):
            self._pause(IG_PAUSE_S, "Instagram takes no more posts for now")
            return
        if isinstance(e, youtube.ChannelRefused) and not self.store.refused_once(acct["id"]) and self.effective_mode(acct) == "auto":
            self.store.refuse_once(clip["id"], acct["id"], acct["platform"], msg)       # the next automatic post is another clip, and shows which one it is
            return
        if is_setup_error(e):
            self._channel_error(acct, msg, isinstance(e, youtube.ChannelRefused))
            return
        if isinstance(e, youtube.BadVideo) and self.fails:      # not only this clip: do not try them all
            self._pause(BAD_PAUSE_S, f"YouTube refused {self.fails + 1} videos in a row, each clip shows why")
        self.fails += 1       # post_one recorded and notified; do not hammer, and do not use up all clips on a bad day
        self.not_before = time.time() + min(FAIL_BACKOFF_S * 2 ** (self.fails - 1), 2 * FAIL_BACKOFF_S if isinstance(e, youtube.NotReached) else FAIL_BACKOFF_MAX_S)

    def _run_post(self, acct: dict, clip: dict, manual: bool, claim: float, asked: float = 0.0) -> bool:
        """Send a clip that is already claimed (claim: what the store returned). asked: when the user pressed Post."""
        try:
            _rid, url = post_one(self.cfg, self.store, acct, clip, manual=manual, claimed=claim, queued=manual, asked=asked, still=lambda: self._may_send(clip, manual, asked))
        except Withdrawn as e:
            log.info("%s: %s: %s", self.account_id, clip["id"], e)
            return False
        except Exception as e:  # noqa: BLE001
            if manual and isinstance(e, WAITS):
                self.retry_at[clip["id"]] = time.time() + FAIL_BACKOFF_S
                log.info("%s: %s waits: %s", self.account_id, clip["id"], e)
                return False
            self._on_error(acct, e, clip)
            return False
        self.fails, self.not_before = 0, 0.0
        self.paused_reason = ""
        works(self.cfg, acct)
        self._only_that_clip()
        log.info("%s posted %s -> %s", self.account_id, clip["id"], url)
        return True

    def _try_again(self, acct: dict, now: float):
        """A sign-in that works again takes its error away, also without a clip to try."""
        rt = accounts.runtime(self.cfg, acct["id"])
        if not rt.get("error") or now < float(rt.get("error_until") or 0) or acct["platform"] != "youtube" or rt.get("refused"):
            return
        try:
            youtube.credentials_for(self.cfg, acct)
            clear_error(self.cfg, acct["id"])
        except Exception:  # noqa: BLE001  (still signed out)
            accounts.set_runtime(self.cfg, acct["id"], error_until=round(now + SETUP_PAUSE_S))

    # -- one pass (called every tick; tests call it directly)
    def tick(self, now: float | None = None):
        cfg, store = self.cfg, self.store
        free_stuck(cfg, store)
        acct = self._acct()
        if not acct or not acct.get("enabled", True):
            return
        start = time.time()
        now = now or start
        take_back(cfg, store)
        self.began = self.began or now
        if now - self.looked >= 1800 and self.effective_mode(acct) == "auto":
            self.looked = now
            _silent(cfg, acct, store, now, now - self.began)
        if now - self.asked >= 60:
            self.asked = now
            tell_hot(cfg, acct, store, now)
            tell_no_place(cfg, acct, store, now)
        if now - self.searched >= 600:
            self.searched = now
            try:
                find_unclear(cfg, store, acct, now)
            except Exception as e:  # noqa: BLE001  (the page asks the user)
                log.info("could not look at the channel of %s: %s", acct["id"], secrets.scrub(e)[:200])
        try:                                    # also while posting is paused: these videos are on the channel already
            set_thumbnails(cfg, store, acct, now)
        except Exception as e:  # noqa: BLE001
            log.warning("thumbnails of %s: %s", acct["id"], secrets.scrub(e)[:200])
        if self.paused_until and now >= self.paused_until:
            self.paused_until, self.paused_reason = 0.0, ""
            accounts.set_runtime(cfg, acct["id"], paused_until=None, paused_reason=None)
        if self._setup_pause and now < self.paused_until and accounts.state(cfg, acct, now) == "connected" \
                and not accounts.runtime(cfg, acct["id"]).get("error"):
            self.paused_until, self.paused_reason, self._setup_pause = 0.0, "", False     # reconnected: resume now
            accounts.set_runtime(cfg, acct["id"], paused_until=None, paused_reason=None)
        if now < self.paused_until:
            return
        self._try_again(acct, now)
        mode = self.effective_mode(acct)
        st = accounts.state(cfg, acct, now)
        if st in ("not_connected", "expired"):
            msg = "not connected" if st == "not_connected" else "sign-in expired; reconnect it"
            self._pause(SETUP_PAUSE_S, msg, error=msg)
            if mode == "auto" or store.queued_manual(acct["id"]):
                _needs_you(cfg, acct, msg)
            self._publish_state()
            return
        ceil = accounts.CEILING.get(acct["platform"], 100)
        # 1. manual posts waiting for this worker (ignore gap, quiet hours and the user's number; never the ceiling)
        for p in store.queued_manual(acct["id"]):
            if store.posts_since(acct["id"], now - DAY) >= ceil:
                break
            if self.stop_evt.is_set() or time.time() < self.paused_until or not self._may(True):
                break
            if now < self.retry_at.get(p["clip_id"], 0) or audience.of(store.get(p["clip_id"])) != audience.of(acct):      # the channel changed its viewers: it waits for them
                continue
            self.retry_at.pop(p["clip_id"], None)
            if (store.get_post(p["clip_id"], acct["id"]) or {}).get("status") != "queued" or not store.get(p["clip_id"]) \
                    or not (claim := store.claim_post(p["clip_id"], acct["id"], acct["platform"], True, waiting=True)):
                continue
            self._run_post(acct, store.get(p["clip_id"]), True, claim, p["created_wall"])       # read after the claim: nobody can edit it any more
        if stopped(cfg):                        # what the user sent by hand since then went out above
            self._publish_state()
            return
        auto = self._may(False)
        if not (auto or self._may(True) and any(wanted(c, acct["id"]) for c in store.list("pending"))) or time.time() < self.paused_until:
            self._publish_state()
            return
        acct = self._acct() or acct
        now += time.time() - start              # the steps before can take minutes, and free_stuck frees a claim that looks old
        # 2. auto: gap, quiet hours, daily cap, then the best clip, if possible of another streamer than the last post
        at, _held = next_slot(acct, store, now, hot=True)
        if now >= max(at, self.not_before):
            clip, first = choose(cfg, acct, store, now, auto)
            if first and not clip:
                self._publish_state()
                return
            if not clip and (once := store.refused_once(acct["id"])):        # no other clip to compare with
                self._channel_error(acct, once[0]["error"], True)
            if clip and (claim := store.claim_auto(clip["id"], acct["id"], acct["platform"], cap_today(acct, store, now),
                                         _lim(acct).min_minutes_between_posts * 60, now,
                                         (acct.get("criteria") or {}).get("skip_if_on_platform", True))):
                self._run_post(acct, store.get(clip["id"]), False, claim)        # read again: an edit may have come before the claim
        self._publish_state()

    def run(self):
        failed = 0
        while not self.stop_evt.wait(self.tick_s):
            try:
                self.tick()
                failed = 0
            except Exception:  # noqa: BLE001
                log.exception("%s worker error", self.account_id)
                failed += 1
                if failed == 20:            # about 5 minutes: nothing goes out, and nothing else would say so
                    notify.send(self.cfg, "run", "Posting does not work", "Clipper fails each time it looks for the next clip. Open Settings, Help and copy the problem report.", phone=True)


# ---------------------------------------------------------------- engine (lives in the watcher)
class PostingEngine:
    """Starts and stops one AccountWorker per enabled account as data/accounts.json changes."""

    def __init__(self, cfg, store, stop: threading.Event):
        self.cfg, self.store, self.stop_evt = cfg, store, stop
        self.workers: dict[str, AccountWorker] = {}
        self._stamp = -1
        self._thread: threading.Thread | None = None

    def start(self):
        try:
            free_stuck(self.cfg, self.store)
            self.sync()
        except Exception:  # noqa: BLE001  (the loop below tries again)
            log.exception("posting could not start")
        self._thread = threading.Thread(target=self._loop, daemon=True, name="posting-engine")
        self._thread.start()
        threading.Thread(target=self._maintenance, daemon=True, name="posting-maintenance").start()

    def sync(self):
        accounts.migrate_if_needed(self.cfg, self.store)
        st = accounts.stamp(self.cfg)
        if st == self._stamp and self.workers:
            return
        self._stamp = st
        want = {a["id"] for a in accounts.list(self.cfg) if a.get("enabled", True)
                and a.get("platform") in ("youtube", "instagram")}
        for aid in sorted(want - self.workers.keys()):
            w = AccountWorker(self.cfg, self.store, aid)
            self.workers[aid] = w
            w.start()
            log.info("posting worker started for %s", aid)
        for aid in sorted(self.workers.keys() - want):
            self.workers.pop(aid).stop_evt.set()
            log.info("posting worker stopped for %s", aid)

    def _loop(self):
        while not self.stop_evt.wait(SYNC_EVERY_S):
            try:
                self.sync()
            except Exception:  # noqa: BLE001
                log.exception("posting engine sync failed")
        self.stop_all()

    def _maintenance(self):
        """Hourly: learn / check Instagram token expiry per connection and warn before it runs out."""
        first = True
        while first or not self.stop_evt.wait(3600):
            first = False
            for conn in accounts.connections(self.cfg):
                try:
                    instagram.ensure_fresh_connection(self.cfg, conn, instagram._notify_fn(self.cfg))
                except Exception as e:  # noqa: BLE001
                    log.warning("Instagram token check failed: %s", secrets.scrub(e)[:200])

    def stop_all(self):
        for w in list(self.workers.values()):
            w.stop_evt.set()

    @property
    def autopost(self) -> bool:
        return any(w.effective_mode(a) == "auto" for w in self.workers.values() if (a := w._acct()))

    def status(self) -> list[dict]:
        now = time.time()
        return [summary(self.cfg, self.store, a, now, watcher_running=True) for a in accounts.list(self.cfg)]


# ---------------------------------------------------------------- summaries for the page and the CLI
def _fill_note(cfg, acct: dict, now: float) -> str:
    if acct["platform"] != "youtube":
        return ""
    from . import fill          # fill needs this module
    return fill.note(cfg, now)


def pace(cfg, acct: dict, store, now: float | None = None, running: bool = True, rows=None) -> dict:
    """How automatic posting is doing: {posted, cap} in 24 hours, {waiting, ready} clips, `at` = the next post, and `why`:
    one sentence for the page, where {time} stands for `at` (the browser knows the viewer's time zone). off = in few words why nothing at all
    goes out by itself. user = only the user can solve it, under Settings > Accounts."""
    now = now or time.time()
    rows = queue(cfg, acct, store, now) if rows is None else rows
    rt, st = accounts.runtime(cfg, acct["id"]), accounts.state(cfg, acct, now)
    cap, posted = cap_today(acct, store, now), store.posts_since(acct["id"], now - DAY, True)
    manual = acct.get("mode") != "auto"
    ready = sum(1 for c, _p, why in rows if not why and (not manual or wanted(c, acct["id"])))
    manual_only = manual and not ready
    follow, spare = growth.follows(store, now, audience.of(acct)), early(acct, store, now)
    hot = any(not why and spare(c) and growth.urgent(c, now, follow) for c, _p, why in rows)
    run = _run_waits(acct, store, follow)
    ahead = hot or any(not why and (series.promised(store, c, acct["id"]) or run and spare(c) and streamer_key(c) not in run) for c, _p, why in rows)
    at, held = next_slot(acct, store, now, hot=ahead, quiet=not hot)
    paused, retry = float(rt.get("paused_until") or 0), float(rt.get("retry_wall") or 0)
    again = st == "error" and can_try(cfg, acct, now)
    user = not acct.get("enabled", True) or st != "connected" or manual_only
    off, short = stopped(cfg), ""
    if not acct.get("enabled", True):
        at, why, short = None, "This account is turned off.", "this account is turned off"
    elif off:
        short = "you stopped posting"
        at, why = None, "You stopped posting, so nothing goes out by itself. Clips are still made and wait here."
    elif st != "connected" and not again:
        short = "this account needs you, see above"
        at, why = None, f"Nothing can go out. {rt['error']}" if st == "error" else "Nothing can go out: this account must be reconnected."
    elif manual_only:
        short = "this account is on Manual"
        at, why = None, f"This account is on Manual, so nothing goes out by itself. Switch it to Auto to post up to {cap} a day."
    elif not running:
        at, why, short = None, "Clipper is not running, so nothing goes out.", "Clipper is not running"
    elif paused > now:
        at, why = paused, f"Paused: {rt.get('paused_reason') or 'waiting'}. Clipper goes on at {{time}}."
    elif held == "cap":
        why = f"{posted} posts in 24 hours, so the limit is reached. The next one can go out at {{time}}."
    elif not ready and acct["platform"] == "youtube" and (
            len(own := held_back(cfg, acct, store, now, rows)) >= FEW or (acct.get("criteria") or {}).get("bangers_only")):
        at, user = None, True
        why = ((f"{len(own)} good clip{'s are' if len(own) > 1 else ' is'} waiting, but this account's own rule keeps "
                f"{'them' if len(own) > 1 else 'it'} back ({Counter(own).most_common(1)[0][0]}). " if own else
                "No banger is waiting, and this account posts nothing else. ")
               + "Clipper starts no past stream for that. To change the rule, press “Post 20 a day” under Settings, Accounts.")
    elif not rows:
        at, why = None, "No clips are waiting. " + _fill_note(cfg, acct, now)
    elif not ready:
        reason, n = Counter(w for _c, _p, w in rows).most_common(1)[0]
        at = None
        why = (f"None of the {len(rows)} waiting clips can go out by itself. " if len(rows) > 1 else "The waiting clip cannot go out by itself. ") \
            + (f"Main reason: {reason} ({n} of {len(rows)})." if n < len(rows) else f"Reason: {reason}.") \
            + " " + _fill_note(cfg, acct, now)
    elif retry > max(at, now):
        at, why = retry, "The last upload failed. Clipper tries the next clip at about {time}."
    elif held == "quiet":
        why = "Clipper waits during the quiet hours, when your viewers sleep. Only a big moment goes out sooner. The next usual post comes at about {time}."
    else:
        why = "Next post at about {time}."
    if off:
        user = user and not manual_only
    if manual and at:
        why = "This account is on Manual: only your imports with “Post when ready” and the next parts of stories you posted go out by themselves. " + why
    if again and acct.get("enabled", True) and not off:
        why = "YouTube refused the last try: look at the channel in YouTube Studio. " + why
    return {"posted": posted, "hand": store.posts_since(acct["id"], now - DAY) - posted, "cap": cap, "waiting": len(rows), "ready": ready, "at": None if at is None else round(at),
            "why": why.strip(), "off": short, "user": user, "alert": acct.get("enabled", True) and st != "connected", "silent": silent_since(cfg, acct, store, now), "hot": hot_held(cfg, acct, store, now, rows)}


def summary(cfg, store, acct: dict, now: float | None = None, watcher_running: bool = False) -> dict:
    """Per-account status without secrets: state, today n / cap, pace, pause reason, warnings, ceiling."""
    now = now or time.time()
    rt = accounts.runtime(cfg, acct["id"])
    rows = queue(cfg, acct, store, now)
    pc = pace(cfg, acct, store, now, watcher_running, rows)
    out = accounts.public(cfg, acct)
    out.update(state=accounts.state(cfg, acct, now), error=rt.get("error") or "", refused=bool(rt.get("error") and rt.get("refused")), today=pc["posted"], cap=pc["cap"], pace=pc,
               ceiling=accounts.CEILING.get(acct["platform"], 100),
               paused_reason=(rt.get("paused_reason") or "") if float(rt.get("paused_until") or 0) > now else "",
               warnings=accounts.warnings_for(acct), watcher_running=bool(watcher_running),
               twenty=accounts.twenty_a_day(acct), watermark_effective=watermark.preview_text(cfg, acct) or "")
    out["last_wall"] = (store.last_post(acct["id"]) or {}).get("wall")         # the page warns before a manual post soon after it
    if acct.get("mode") == "auto":
        out["queue"] = [{"id": c["id"], "title": c.get("title") or "", "score": c.get("score"),
                         "streamer": c.get("display_name") or c.get("channel") or ""}
                        for c, _p, why in rows if not why][:5]
    return out
