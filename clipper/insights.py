"""YouTube's own numbers about our videos (YouTube Analytics API, read only): how much of a clip people watch and where they leave,
shares, new subscribers, and who the viewers are. Once a day, 2 to 3 days late, only for accounts whose sign-in gave the permission.

There is no "stayed or swiped away" in this API, so nothing here is called that. An answer without rows means "not enough data",
never 0. Nothing here touches the account's state: posting goes on whatever Google answers."""
from __future__ import annotations

import json
import logging
import statistics
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import accounts, audience, config as C, secrets, youtube
from .platform_utils import file_lock

log = logging.getLogger("clipper.insights")
DAY = 86400.0
EVERY_S, WEEK_S = 20 * 3600.0, 7 * DAY
PACIFIC = ZoneInfo("America/Los_Angeles")
LATE_D, BACK_D = 3, 28              # the numbers come 48 to 72 hours late
START_S, NEED = 3.0, 15              # the start of a clip in seconds; fewer curves than this say nothing about what is usual for us
WORDS = 25                          # search words, the most this report gives
CURVES, CURVE_VIEWS = 10, 100       # curves of the 10 best and 10 weakest clips with this many views, one call each
METRICS = ("views", "engagedViews", "averageViewDuration", "averageViewPercentage", "likes", "shares", "comments", "subscribersGained")
VIEWERS = {"country": ("country", "views"), "device": ("deviceType", "estimatedMinutesWatched"), "age": ("ageGroup", "viewerPercentage"),
           "gender": ("gender", "viewerPercentage"), "source": ("insightTrafficSourceType", "views")}
OFF, NOT_ALLOWED, LATER = "off", "permission", "later"      # what is in the way: see TEXT
TEXT = {OFF: "Switch on “YouTube Analytics API” in your Google Cloud project, then wait a few minutes.",
        NOT_ALLOWED: "Clipper may not read how long people watch. Connect this channel again and leave that permission ticked. Posting goes on either way.",
        LATER: "YouTube did not give the numbers the last time. Clipper tries again tomorrow."}
_COUNTRY = {"IN": "India", "US": "United States", "CA": "Canada", "GB": "United Kingdom", "PK": "Pakistan", "BD": "Bangladesh", "NP": "Nepal", "AU": "Australia",
            "MY": "Malaysia", "ZA": "South Africa", "AE": "United Arab Emirates", "NZ": "New Zealand", "DE": "Germany", "PH": "Philippines", "ID": "Indonesia"}
_DEVICE = {"MOBILE": "phone", "TV": "TV", "DESKTOP": "computer", "TABLET": "tablet", "GAME_CONSOLE": "game console"}


class Refused(Exception):
    """args[0]: OFF, NOT_ALLOWED or LATER."""


def allowed(acct: dict) -> bool:
    return youtube.SCOPE_STATS in (acct.get("scopes") or [])


def _call(creds, params: dict) -> dict:
    from googleapiclient.discovery import build
    return build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False).reports().query(**params).execute(num_retries=1)


def _weeks(now: float) -> tuple[float, float]:
    """(start, end) of the last 28 whole days YouTube has numbers for, at noon there: a day of 23 or 25 hours moves no date."""
    end = datetime.fromtimestamp(now, PACIFIC).replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=LATE_D)
    return (end - timedelta(days=BACK_D - 1)).timestamp(), end.timestamp()


def _query(creds, start: float, end: float, metrics, dimensions: str, filters: str = "", **more) -> list[dict]:
    """The rows as dicts, [] = not enough data."""
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.errors import HttpError
    day = lambda t: datetime.fromtimestamp(t, PACIFIC).strftime("%Y-%m-%d")      # YouTube counts its days there      # noqa: E731
    try:
        d = _call(creds, {"ids": "channel==MINE", "startDate": day(start), "endDate": day(end), "metrics": ",".join(metrics), "dimensions": dimensions, **({"filters": filters} if filters else {}), **more})
    except HttpError as e:
        said = (e.content or b"").decode("utf-8", "replace") if isinstance(e.content, bytes) else str(e.content)
        log.info("YouTube Analytics: %s %s", e.resp.status, secrets.scrub(said)[:200])
        if e.resp.status in (401, 403):
            if "accessNotConfigured" in said or "SERVICE_DISABLED" in said:
                raise Refused(OFF) from None
            if "uota" not in said and "ateLimit" not in said:       # quotaExceeded, rateLimitExceeded
                raise Refused(NOT_ALLOWED) from None
        raise Refused(LATER) from None
    except (GoogleAuthError, OSError) as e:
        log.info("YouTube Analytics: %s", secrets.scrub(e)[:200])
        raise Refused(LATER) from None
    names = [h.get("name") for h in d.get("columnHeaders") or []]
    return [dict(zip(names, r)) for r in d.get("rows") or [] if len(r) == len(names)]


def _file(cfg):
    return cfg.data_dir / "insights.json"


def _state(cfg) -> dict:
    try:
        d = json.loads(_file(cfg).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _videos(store, acct: dict, creds, now: float) -> None:
    posts = [dict(r) for r in store._run("SELECT clip_id, remote_id, posted_wall FROM posts WHERE account_id=? AND platform='youtube' AND status='posted' AND COALESCE(remote_id,'')!='' "
                                         "AND posted_wall BETWEEN ? AND ?", (acct["id"], now - BACK_D * DAY, now - LATE_D * DAY), "all")]
    if not posts:
        return
    clip, got = {p["remote_id"]: p["clip_id"] for p in posts}, []
    ids = [*clip]
    for i in range(0, len(ids), 200):
        got += _query(creds, min(p["posted_wall"] for p in posts), now, METRICS, "video", "video==" + ",".join(ids[i:i + 200]), sort="-views", maxResults=200)       # a list of videos needs both
    for r in got:
        if (v := r.pop("video", "")) in clip:
            store._run("INSERT INTO insights(video_id, clip_id, numbers, read_wall) VALUES(?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET numbers=excluded.numbers, read_wall=excluded.read_wall",
                       (v, clip[v], json.dumps(r), now))
    rows = [dict(r) for r in store._run("SELECT i.video_id, i.numbers, i.curve, p.posted_wall FROM insights i JOIN posts p ON p.remote_id=i.video_id WHERE p.account_id=? AND p.posted_wall>?",
                                        (acct["id"], now - BACK_D * DAY), "all")]
    seen = lambda r: json.loads(r["numbers"] or "{}").get("views") or 0      # noqa: E731
    rows = sorted((r for r in rows if seen(r) >= CURVE_VIEWS), key=seen)
    for r in {x["video_id"]: x for x in rows[:CURVES] + rows[-CURVES:]}.values():
        if not r["curve"]:
            c = _query(creds, r["posted_wall"], now, ("audienceWatchRatio",), "elapsedVideoTimeRatio", "video==" + r["video_id"])
            if c:
                store._run("UPDATE insights SET curve=? WHERE video_id=?", (json.dumps([[x["elapsedVideoTimeRatio"], x["audienceWatchRatio"]] for x in c]), r["video_id"]))


def _viewers(creds, now: float) -> dict:
    """{"country": [[value, percent]], ...} of the last 28 days that are complete. Only what YouTube gave."""
    out = {}
    for k, (dim, metric) in VIEWERS.items():
        rows = _query(creds, *_weeks(now), (metric,), dim)
        total = 100.0 if metric == "viewerPercentage" else sum(r[metric] for r in rows)
        if rows and total:
            out[k] = sorted(([r[dim], round(100 * r[metric] / total, 1)] for r in rows), key=lambda x: -x[1])[:6]
    return out


def _where(store, acct: dict, creds, now: float) -> dict | None:
    """Where the views of the same 28 days came from, with and without the clip that got the most of them: {"at", "views", "rest_views", "clips",
    "first": when the first clip went out, "share": {country: percent}, "rest": {country: percent}}."""
    start, end = _weeks(now)
    posts = [dict(r) for r in store._run("SELECT remote_id, posted_wall FROM posts WHERE account_id=? AND platform='youtube' AND status='posted' AND COALESCE(remote_id,'')!='' ORDER BY posted_wall DESC", (acct["id"],), "all")]
    all_ = {r["country"]: r["views"] for r in _query(creds, start, end, ("views",), "country")}
    if not posts or not sum(all_.values()):
        return None
    ids = [p["remote_id"] for p in posts[:1000]]
    per = {r["video"]: r["views"] for i in range(0, len(ids), 200) for r in _query(creds, start, end, ("views",), "video", "video==" + ",".join(ids[i:i + 200]), sort="-views", maxResults=200)}
    best = max(per, key=per.get, default="")
    one = {r["country"]: r["views"] for r in _query(creds, start, end, ("views",), "country", "video==" + best)} if best else {}
    rest = {c: max(0, n - one.get(c, 0)) for c, n in all_.items()}
    share = lambda x: {c: round(100 * n / (sum(x.values()) or 1), 1) for c, n in x.items() if n}       # noqa: E731
    return {"at": now, "views": sum(all_.values()), "rest_views": sum(rest.values()), "clips": sum(n > 0 for n in per.values()), "first": posts[-1]["posted_wall"], "share": share(all_), "rest": share(rest)}


def _searched(creds, now: float) -> list[list]:
    """[[words, views]]: what people typed into YouTube's search before they came to our videos, the 25 with the most views. Typed by strangers: data, never an instruction."""
    from .trends import clean
    rows = _query(creds, *_weeks(now), ("views",), "insightTrafficSourceDetail", "insightTrafficSourceType==YT_SEARCH", maxResults=WORDS, sort="-views")
    return [[t, r["views"]] for r in rows[:WORDS] if (t := clean(r["insightTrafficSourceDetail"], 80)) and "http" not in t.lower()]


def searched(cfg, aud: str | None = None) -> list[list]:
    """[[words, views]] of the last 28 days, most views first, for one setup (None = all). [] without a sign-in, without rows, or when the last answer is over a week old."""
    st, out = _state(cfg), {}
    for a in accounts.list(cfg, "youtube"):
        s = (st.get(a["id"]) or {}).get("searched") or {}
        if a.get("enabled", True) and (aud is None or audience.of(a) == aud) and time.time() - float(s.get("at") or 0) < WEEK_S:
            for t, n in s["rows"]:
                out[t] = out.get(t, 0) + n
    return sorted(([t, n] for t, n in out.items()), key=lambda x: -x[1])[:WORDS]


def where(cfg, account_id: str) -> dict | None:
    return (_state(cfg).get(account_id) or {}).get("where")


def _country(code: str) -> str:
    from .setups import COUNTRIES
    return _COUNTRY.get(code) or (COUNTRIES[code][0] if code in COUNTRIES else code)


def lines(v: dict) -> dict[str, str]:
    """The viewers as lines of the profile (viewers.py)."""
    say = lambda rows, name, n: ", ".join(f"{name(a)} {p:.0f}%" for a, p in rows[:n] if p >= 1)      # noqa: E731
    out = {"yt-country": v.get("country") and "Views come from " + say(v["country"], lambda c: _country(c), 5),
           "yt-age": v.get("age") and "Age: " + say(v["age"], lambda a: a.removeprefix("age").replace("65-", "65+"), 4),
           "yt-gender": v.get("gender") and "Viewers: " + say(v["gender"], lambda g: {"user_specified": "other"}.get(g, g), 3),
           "yt-device": v.get("device") and "Watched on " + say(v["device"], lambda d: _DEVICE.get(d, d.replace("_", " ").lower()), 4)}
    return {k: t for k, t in out.items() if t}


def _profile(cfg, acct: dict, v: dict) -> None:
    """Into the profile of the viewers this account has. A line you corrected or removed stays as you left it."""
    from . import viewers
    sid, new = audience.of(acct), lines(v)
    with viewers._lock(cfg):
        d = viewers._mine(cfg, sid)
        have, gone = {x["id"]: x for x in d["lines"]}, {t.split()[0] for t in d["removed"] if t.strip()}
        for i, t in new.items():
            if i in have:
                if not have[i].get("by_user"):
                    have[i].update(text=t[:viewers.MAX_LINE], **{"from": "youtube"})        # each kind of number replaces only its own line
            elif t.split()[0] not in gone:      # the numbers in it change every week
                d["lines"].append({"id": i, "field": "who", "text": t[:viewers.MAX_LINE], "from": "youtube", "n": 0, "videos": [], "by_user": False})
        d["lines"].sort(key=lambda x: list(viewers.FIELDS).index(x["field"]))
        viewers._save(cfg, sid, d)


def _settled(store, acct: dict, now: float) -> bool:
    """Do these viewers say who watches this channel? Only after three weeks of posts, and when no single video brought half of the views:
    one hit can come from another part of the world."""
    first = store._run("SELECT MIN(posted_wall) t FROM posts WHERE account_id=? AND status='posted'", (acct["id"],), "one")["t"]
    seen = [json.loads(r["numbers"] or "{}").get("views") or 0 for r in store._run(
        "SELECT i.numbers FROM insights i JOIN posts p ON p.remote_id=i.video_id WHERE p.account_id=? AND p.posted_wall>?", (acct["id"], now - BACK_D * DAY), "all")]
    return bool(first and now - first >= 3 * WEEK_S and seen and max(seen) <= sum(seen) / 2)


def daily(cfg, store, now: float | None = None) -> None:
    now, st = now or time.time(), _state(cfg)
    for acct in accounts.list(cfg, "youtube"):
        mine = st.get(acct["id"]) or {}
        if not acct.get("enabled", True) or not allowed(acct) or 0 <= now - float(mine.get("at") or 0) < (3600.0 if mine.get("problem") == OFF else EVERY_S) and mine.get("scopes") == acct.get("scopes"):
            continue
        mine = {**mine, "at": now, "scopes": acct.get("scopes"), "problem": ""}
        try:
            creds = youtube.credentials_for(cfg, acct)
            _videos(store, acct, creds, now)
            if now - float(mine.get("week") or 0) >= WEEK_S:
                v = _viewers(creds, now)
                mine["viewers"] = v
                if v and _settled(store, acct, now):
                    _profile(cfg, acct, v)
                mine.update(where=_where(store, acct, creds, now), week=now)        # last: when YouTube refuses one of them, all are asked again tomorrow
            try:
                mine["searched"] = {"at": now, "rows": _searched(creds, now)}
            except Refused:                     # only a hint: the other numbers were read, so nothing is in the way
                log.info("search words of %s not read", acct["id"])
        except Refused as e:
            mine["problem"] = e.args[0]
        except (youtube.SetupNeeded, youtube.NotReached):       # the posting worker says it, with the right words
            mine["problem"] = LATER
        except Exception as e:  # noqa: BLE001
            log.warning("numbers of %s not read: %s", acct["id"], secrets.scrub(e)[:200])
            mine["problem"] = LATER
        with file_lock(cfg.data_dir / "insights.lock"):
            C.write_json_atomic(_file(cfg), {**_state(cfg), acct["id"]: mine})


def leave_at(curve: list) -> dict | None:
    """Of those who began: % still there after a quarter and at the end. The curve can start over 100% because people watch again."""
    if len(curve) < 4 or not curve[0][1]:
        return None
    at = lambda x: min(curve, key=lambda p: abs(p[0] - x))[1]      # noqa: E731
    return {"quarter": round(100 * at(0.25) / curve[0][1]), "end": round(100 * curve[-1][1] / curve[0][1])}


def _parts(curve: list, seconds: float) -> dict | None:
    """Of 100 who began: how many left in the first 3 seconds, in the worst second after that (and when), and in the rest. The last second
    does not count: there people leave because the clip is over."""
    if len(curve) < 20 or not curve[0][1] or seconds < START_S + 3:
        return None
    pts = [(x * seconds, 100 * y / curve[0][1]) for x, y in curve]
    at = lambda t: min(pts, key=lambda p: abs(p[0] - t))[1]      # noqa: E731
    drop, when = max((y - at(t + 1), t) for t, y in pts if START_S <= t <= seconds - 2)
    return {"start": 100 - at(START_S), "drop": drop, "slow": at(START_S) - at(seconds - 1) - drop, "at": when}


def _said(cfg, clip_id: str, t: float) -> str:
    """The words spoken in the 3 seconds before second t of the clip, "" = not known (a story, or the transcript is gone)."""
    try:
        d = json.loads((cfg.clips_dir / clip_id / "analysis.json").read_text(encoding="utf-8"))
        t += float(d["decision"]["start"])
        return " ".join(" ".join(str(w) for w, s, e in d["words"] if s < t + 0.3 and e > t - 3).split())[:80]
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def losses(cfg, store, aud: str | None = None) -> dict:
    """Where our clips lose people. {"n": clips with a curve, "clips": {video id: {"kind": start|drop|slow|fine, "text"}}, "text": the findings together
    for the planner}. What is a lot comes from our own clips: more than three of four of them lose there, and 20% over the middle one.
    Under NEED clips there are no findings and "text" is ""."""
    from . import growth
    rows = [dict(r) for r in store._run("SELECT i.video_id, i.curve, c.* FROM insights i JOIN clips c ON c.id=i.clip_id WHERE COALESCE(i.curve,'')!='' AND c.created_wall>=? ORDER BY i.video_id", (growth.FIXED,), "all")]      # before that they began with a frozen picture
    got = {r["video_id"]: (r, p) for r in rows if (aud is None or audience.of(r) == aud) and (p := _parts(json.loads(r["curve"]), float(r["duration"] or 0)))}
    out: dict = {"n": len(got), "clips": {}, "text": ""}
    if len(got) < NEED:
        return out
    usual = {k: statistics.median(p[k] for _r, p in got.values()) for k in ("start", "drop", "slow")}
    limit = {k: max(statistics.quantiles([p[k] for _r, p in got.values()], n=4)[2], 1.2 * usual[k], 1.0) for k in usual}
    groups: dict[str, list] = {"start": [], "drop": [], "slow": [], "fine": []}
    for vid, (r, p) in got.items():
        kind = max(limit, key=lambda k: p[k] / limit[k])
        kind = kind if p[kind] > limit[kind] else "fine"
        said = _said(cfg, r["id"], p["at"]) if kind == "drop" else ""
        out["clips"][vid] = {"kind": kind, "text": {
            "start": f"{p['start']:.0f} of 100 left in the first 3 seconds, usual is {usual['start']:.0f}",
            "drop": f"{p['drop']:.0f} of 100 left at second {p['at']:.0f}" + (f", after “{said}”" if said else ""),
            "slow": f"people leave little by little, {p['slow']:.0f} of 100, usual is {usual['slow']:.0f}", "fine": "no weak spot"}[kind]}
        groups[kind].append((p[kind] if kind != "fine" else 0, said))
    say = [f"{len(got)} clips with a watch curve. Of 100 viewers {usual['start']:.0f} usually leave in the first {START_S:.0f} seconds, {usual['drop']:.0f} in the worst second after that, {usual['slow']:.0f} in the rest."]
    for k, t in (("start", "lost clearly more than usual in the first 3 seconds"), ("drop", "had one sharp drop"), ("slow", "lost people little by little"), ("fine", "had no weak spot")):
        if g := groups[k]:
            words = [f"“{w}”" for _v, w in sorted(g, reverse=True) if w][:5]
            say.append(f"- {len(g)} {t}" + (f" (typically {statistics.median(v for v, _w in g):.0f} of 100)" if k != "fine" else "") + (". Said just before: " + ", ".join(words) if words else "") + ".")
    return {**out, "text": "\n".join(say)}


def view(cfg, store) -> dict:
    """For the page: what is missing, and how much of the clips people watched."""
    accts, st = [a for a in accounts.list(cfg, "youtube") if a.get("enabled", True)], _state(cfg)
    ask = [{"id": a["id"], "name": a.get("name") or a["id"], "problem": p, "text": TEXT[p]} for a in accts
           if (p := (st.get(a["id"]) or {}).get("problem") or "" if allowed(a) else NOT_ALLOWED)]
    from . import growth
    aud = audience.key(cfg)
    rows, why = [], losses(cfg, store, aud)["clips"]
    for r in store._run(f"SELECT i.video_id, i.numbers, i.curve, c.title FROM insights i JOIN clips c ON c.id=i.clip_id WHERE c.created_wall>=? AND {growth.FOR}", (growth.FIXED, aud, aud), "all"):
        n = json.loads(r["numbers"] or "{}")
        if n.get("averageViewPercentage") is not None and (n.get("views") or 0) >= CURVE_VIEWS:
            rows.append({"id": r["video_id"], "title": r["title"], "views": n["views"], "watched": round(n["averageViewPercentage"]), "seconds": n.get("averageViewDuration"),
                         "shares": n.get("shares"), "leave": leave_at(json.loads(r["curve"] or "[]")), "why": (why.get(r["video_id"]) or {}).get("text", "")})
    rows.sort(key=lambda x: -x["watched"])
    return {"ask": ask, "n": len(rows), "watched": round(sum(x["watched"] for x in rows) / len(rows)) if rows else None,
            "best": rows[:3], "worst": rows[3:][-3:], "searched": searched(cfg, audience.key(cfg))[:10]}
