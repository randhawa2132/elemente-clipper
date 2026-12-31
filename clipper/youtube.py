"""YouTube Shorts upload: credentials from the secret store, per-account upload, pacing helpers, dry-run.
The per-account posting threads live in posting.py."""
from __future__ import annotations

import json
import os
import re
import logging
import time
import zlib
from datetime import datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from zoneinfo import ZoneInfo

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
SCOPE_STATS = "https://www.googleapis.com/auth/yt-analytics.readonly"             # what YouTube knows about our own videos (insights.py)
SCOPES_SIGNIN = SCOPES + ["https://www.googleapis.com/auth/youtube.readonly", SCOPE_STATS]   # + read the channel name
log = logging.getLogger("clipper.youtube")
from . import secrets
from .store import INTERRUPTED


class QuotaExceeded(Exception):
    pass


class SetupNeeded(Exception):
    pass


class ChannelFull(QuotaExceeded):
    """The channel's own upload limit (YouTube does not say when it ends), not the daily limit of the API."""


class RateLimited(QuotaExceeded):
    """Too many requests: YouTube takes videos again after a break."""


class ChannelRefused(SetupNeeded):
    """YouTube takes no videos for this channel, whatever the clip. Only the user can solve it."""


class BadVideo(RuntimeError):
    """YouTube looked at this video or its texts and said no."""


class NotReached(Exception):
    """Google did not answer before anything was uploaded. The clip can simply go later."""


class Unclear(RuntimeError):
    """The video was sent but no answer came back, so it may be on the channel. Counted like a post, never repeated by itself."""

    def __init__(self):
        super().__init__(INTERRUPTED)


# answers of Google that only a new sign-in (or a new Google client file) can fix; anything else passes by itself
UPLOAD_PAUSE_S = 5.0          # after a short fault in the middle of an upload, longer each time
REJECTED = ("invalid_grant", "invalid_client", "unauthorized_client", "deleted_client", "disabled_client", "invalid_scope")


SETUP_STEPS = """
YouTube is not connected yet: no Google sign-in file (client_secret.json) was found.

Create it once (about 10 minutes):
  1. https://console.cloud.google.com/  ->  create a project (any name)
  2. APIs & Services -> Library -> enable "YouTube Data API v3" and "YouTube Analytics API"
  3. OAuth consent screen (Google Auth Platform): External, app name + your email,
     add yourself under Audience -> Test users, then click "Publish app"
     (otherwise the login expires after 7 days)
  4. Clients (Credentials) -> Create client -> Application type "Desktop app" -> Create
     -> Download JSON
  5. Run this again. The downloaded client_secret_....json in ~/Downloads is picked up
     automatically (or save it as {target}).
"""


def _adopt_downloaded_secret(target: Path) -> Path:
    """Find a Google-downloaded client_secret_*.json and copy it into place."""
    import shutil
    candidates = []
    for d in (target.parent, Path.home() / "Downloads", Path.home() / "Desktop"):
        candidates += d.glob("client_secret*.json")
    for c in sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(c.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "installed" in data:
            shutil.copyfile(c, target)
            print(f"Using Google client file {c} -> {target}")
            return target
        if "web" in data:
            print(f"Skipping {c}: it is a 'Web application' client. Create a 'Desktop app' client instead.")
    raise SetupNeeded(SETUP_STEPS.format(target=target))


def channel_names(cfg) -> list[str]:
    return [c["name"] for c in getattr(cfg, "yt_channels", [])] or ["main"]


def channel_info(cfg, name: str | None) -> dict:
    for c in getattr(cfg, "yt_channels", []):
        if c["name"] == (name or "main"):
            return c
    raise ValueError(f"unknown YouTube channel {name!r}; configured: {channel_names(cfg)}")


def clip_channel(clip: dict) -> str:
    """The channel a clip is meant for: yt_channel saved by the cutter (ai_json), else main."""
    try:
        d = json.loads(clip.get("ai_json") or "{}") or {}
    except ValueError:
        d = {}
    return str(clip.get("yt_channel") or d.get("yt_channel") or "main")


def _sign_in_error(acct: dict, e) -> Exception:
    if not any(w in str(e) for w in REJECTED):
        return NotReached("Google did not answer.")
    log.warning("sign-in of %s refused: %s", acct["id"], secrets.scrub(e)[:200])
    return SetupNeeded(f"Google rejected the saved sign-in for {acct.get('name') or acct['id']} (revoked or expired). Reconnect it.")


def _refusal(acct: dict, e, opened: bool) -> Exception:
    """What an HTTP error of an upload means: for the account, for this clip, or nothing certain."""
    try:
        err = json.loads(e.content.decode())["error"]
        reasons, said = {x.get("reason") for x in err.get("errors") or []}, secrets.scrub(err.get("message") or "")[:160].rstrip(".")
    except (ValueError, KeyError, TypeError, AttributeError):
        reasons, said = set(), ""
    status, name, said = e.resp.status, acct.get("name") or acct["id"], f" It says: {said}." if said else ""
    if "uploadLimitExceeded" in reasons:                         # comes back as 400
        return ChannelFull("YouTube takes no more videos from this channel for now: it reached YouTube's own upload limit. Try again in an hour or two.")
    if "quotaExceeded" in reasons:
        return QuotaExceeded("YouTube's daily limit is used up. It starts anew at midnight in California.")
    if status == 429 or reasons & {"rateLimitExceeded", "userRateLimitExceeded", "uploadRateLimitExceeded"}:
        return RateLimited("YouTube asked for a break: too many requests.")
    if status == 401:
        return SetupNeeded(f"Google rejected the sign-in for {name}. Reconnect it.")
    if status == 403:
        return ChannelRefused(f"YouTube takes no videos for {name} now.{said} Look at the channel in YouTube Studio.")
    if status >= 500:
        return Unclear() if opened else NotReached("YouTube had a problem on its side.")
    return BadVideo(f"YouTube did not accept this video.{said} Change its title or description, then post it again.")


def granted(creds) -> tuple[str, list[str]]:
    """(what to store, permissions) of a finished sign-in, with only the permissions the user really gave. Google refuses to
    renew a sign-in that asks for one that was unticked, and then nothing could be posted any more."""
    got = getattr(creds, "granted_scopes", None) or creds.scopes or SCOPES_SIGNIN
    got = got.split() if isinstance(got, str) else [str(s) for s in got]
    return json.dumps({**json.loads(creds.to_json()), "scopes": got}), got


def credentials_for(cfg, acct: dict):
    """google-auth Credentials for an account from its secret (refreshed and written back when expired).
    Raises SetupNeeded when there is no sign-in or Google revoked it, NotReached when Google did not answer."""
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    try:
        raw = secrets.get(acct["secret"]) if acct.get("secret") else None
    except secrets.SecretError as e:
        raise NotReached(f"The sign-in could not be read: {e}.") from None
    if not raw:
        raise SetupNeeded(f"{acct.get('name') or acct['id']} is not connected to Google yet. Connect it on the Accounts page.")
    try:
        creds = Credentials.from_authorized_user_info(json.loads(raw), None)
    except (ValueError, KeyError):
        raise SetupNeeded(f"The saved Google sign-in for {acct.get('name') or acct['id']} is unreadable. Reconnect it.") from None
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except (RefreshError, TransportError) as e:
            if secrets.has(acct["secret"]) and secrets.get(acct["secret"]) != raw:      # the user signed in again meanwhile
                return credentials_for(cfg, acct)
            raise _sign_in_error(acct, e) from None
        # not over a new sign-in, and not back after the account was removed: then what is stored now counts
        return creds if secrets.replace(acct["secret"], raw, creds.to_json()) else credentials_for(cfg, acct)
    raise SetupNeeded(f"{acct.get('name') or acct['id']} needs to be reconnected to Google.")


def legacy_account(cfg, channel: str | None):
    """Account for an old channel name ("main", "india"): id yt-<name>."""
    from . import accounts
    name = channel or "main"
    for a in accounts.list(cfg, "youtube"):
        if a["id"] in (name, "yt-" + name):
            return a
    return None


def get_credentials(cfg, interactive: bool = False, channel: str | None = None):
    """Compatibility: credentials for the account of an old channel name. interactive=True runs the browser
    sign-in once (CLI `auth`) and stores the result in the secret store + accounts.json."""
    from . import accounts
    ch = channel_info(cfg, channel)
    acct = legacy_account(cfg, ch["name"])
    if acct and secrets.has(acct["secret"]):
        try:
            return credentials_for(cfg, acct)
        except SetupNeeded:
            if not interactive:
                raise
    if not interactive:
        flag = f" --channel {ch['name']}" if ch["name"] != "main" else ""
        raise RuntimeError(f"YouTube channel {ch['name']!r} not authorised: run `python -m clipper auth{flag}` "
                           "or connect it on the Accounts page")
    from google_auth_oauthlib.flow import InstalledAppFlow
    raw = secrets.get("google:client_secret")
    if not raw:
        secret = Path(cfg.youtube.client_secret)
        if not secret.exists():
            secret = _adopt_downloaded_secret(secret)
        raw = secret.read_text(encoding="utf-8")
        secrets.set("google:client_secret", raw)
    flow = InstalledAppFlow.from_client_config(json.loads(raw), scopes=SCOPES_SIGNIN)
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")     # an unticked permission is no crash, it is looked at below
    creds = flow.run_local_server(port=0)
    stored, got = granted(creds)
    if SCOPES[0] not in got:
        raise RuntimeError("Nothing was changed: without the permission to upload videos Clipper cannot post. Sign in again and leave it ticked.")
    title, remote_id, handle = ch["title"], "", ""
    try:
        from googleapiclient.discovery import build
        items = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
            part="snippet", mine=True).execute().get("items") or []
        if items:
            sn = items[0].get("snippet") or {}
            title, remote_id, handle = sn.get("title") or title, items[0].get("id", ""), sn.get("customUrl", "")
    except Exception:  # noqa: BLE001  (name lookup is a bonus)
        pass
    aid = acct["id"] if acct else ("yt-main" if ch["name"] == "main" else "yt-" + ch["name"])
    accounts.add_youtube(cfg, name=title, remote_id=remote_id, handle=handle, credentials_json=stored,
                         scopes=got, account_id=aid)
    return creds


def _clean_desc(desc) -> str:
    from .ai import strip_promo
    return strip_promo(desc)


def _watched(cfg, clip: dict) -> list[str]:
    """What people call three of the streamers this channel really watches: the one of the clip first, then the starred ones."""
    from . import names, niches, sources
    known, rows = names.load(cfg, niches.get(cfg)), []
    for s in sources.parse_all(cfg):
        n = next((n for n, e in known.items() if e["channel_id"] == s.handle), "")       # a link with the channel's number
        name = names.everyday(n, known[n]) if n else names.called({"display_name": sources.derive_display_name(s), "handle": s.handle, "platform": s.platform}, known)
        if name != s.handle or not re.fullmatch(r"UC[\w-]{20,}", name):
            rows.append((s.key != str(clip.get("stream_key") or "").removeprefix("vod-"), not s.star, name))
    return list(dict.fromkeys(n for _a, _b, n in sorted(rows, key=lambda r: r[:2])))[:3]


def follow_line(cfg, clip: dict, titles) -> str:
    """Why to follow, without "subscribe", in the language these viewers read: one of the wordings of the language (languages.py) or the
    setup's own ([export] follow_lines). The same one for the same clip. "" when nobody is watched."""
    from . import languages, niches
    lang = languages.LANGS["en" if not titles or "english" in titles else languages.OF_FORM.get(titles[0], "en")]
    and_, *lines = lang.follow or languages.LANGS["en"].follow
    who, lines = _watched(cfg, clip), niches.get(cfg).get("export", "follow_lines") or lines
    if not who:
        return ""
    last = ", " if and_ == "," else f" {and_} "
    return lines[zlib.crc32(str(clip.get("id") or "").encode()) % len(lines)].replace("{}", last.join(filter(None, [", ".join(who[:-1]), who[-1]])))


def build_body(cfg, clip: dict, acct: dict | None = None) -> dict:
    yt = cfg.youtube
    ay = (acct or {}).get("youtube") or {}
    try:
        tags = json.loads(clip.get("tags_json") or "null")
    except ValueError:
        tags = None
    try:
        ai = json.loads(clip.get("ai_json") or "{}") or {}
    except ValueError:
        ai = {}
    from . import audience, gameplay, languages, tags as tagmod
    from .ai import title_language
    tags = tagmod.clean(cfg, tags or yt.tags)
    desc = re.sub(r"(?m)^#.*$", lambda m: " ".join(tagmod.clean(cfg, m[0].split())), clip.get("description") or "")
    titles = (ai.get("audience") or {}).get("titles") or audience.current(cfg)["titles"]
    line = follow_line(cfg, clip, titles)
    desc = gameplay.add_credits(_clean_desc(desc), clip.get("ai_json"), 5000, lambda s: len(s.encode()),      # YouTube counts bytes
                                first="" if line in desc else line)
    plain = lambda s: re.sub(r"<3|[<>]", "", s)      # noqa: E731  (YouTube refuses a video with < or > in its title or description)
    lang = ay.get("default_language") or getattr(yt, "default_language", "en")
    spoken = ai.get("speech_lang") or lang
    if ai.get("title_lang"):            # the title as it is now, so an edited one counts too; Hinglish is Hindi for YouTube
        now_ = title_language(clip["title"], titles)
        lang = languages.OF_FORM.get(now_, lang)
    return {"snippet": {"title": plain(clip["title"]).strip()[:100], "description": plain(desc), "tags": tags,
                        "categoryId": str(ay.get("category_id") or yt.category_id), "defaultLanguage": lang,
                        "defaultAudioLanguage": spoken},
            "status": {"privacyStatus": ay.get("privacy") or yt.privacy, "selfDeclaredMadeForKids": False}}


# ---------------------------------------------------------------- pacing (look human, not like a bot)
def clip_source(clip: dict) -> str:
    try:
        return (json.loads(clip.get("ai_json") or "{}") or {}).get("source", "")
    except ValueError:
        return ""


def quiet_until(yt, now: float | None = None) -> float | None:
    """If now is inside quiet_hours ("HH:MM-HH:MM" in quiet_tz), return when they end, else None."""
    qh = str(getattr(yt, "quiet_hours", "") or "").strip()
    if not qh:
        return None
    try:
        a, b = [x.strip() for x in qh.split("-")]
        tz = ZoneInfo(getattr(yt, "quiet_tz", "America/New_York"))
        dt = datetime.fromtimestamp(now or time.time(), tz)
        ah, am = map(int, a.split(":"))
        bh, bm = map(int, b.split(":"))
        start = dt.replace(hour=ah % 24, minute=am, second=0, microsecond=0)        # 24:00 is midnight
        end = dt.replace(hour=bh % 24, minute=bm, second=0, microsecond=0)
    except Exception:
        return None
    if start <= end:
        inside = start <= dt < end
    else:  # wraps midnight
        inside = dt >= start or dt < end
        if dt >= start:
            end = end + timedelta(days=1)
    return end.timestamp() if inside else None


def quiet_minutes(yt) -> float:
    qh = str(getattr(yt, "quiet_hours", "") or "").strip()
    try:
        a, b = [x.strip() for x in qh.split("-")]
        ah, am = map(int, a.split(":"))
        bh, bm = map(int, b.split(":"))
    except Exception:
        return 0.0
    return float(((bh * 60 + bm) - (ah * 60 + am)) % 1440)


def next_gap_seconds(yt, cap: int, rnd: float, pace: float = 1.0) -> float:
    """Gap that spreads `cap` uploads over the posting hours of a day (24 h minus quiet hours), so posts never come in
    a burst: posting minutes / cap x pace, +-40%, kept within [min_minutes_between_posts, max_minutes_between_posts].
    rnd (0 to 1) picks a place in that range, so posts far behind do not all come exactly at the minimum."""
    lo = float(yt.min_minutes_between_posts)
    hi = max(lo, float(getattr(yt, "max_minutes_between_posts", lo)))
    avg = (1440.0 - quiet_minutes(yt)) / max(1, int(cap)) * pace
    a, b = (min(hi, max(lo, avg * f)) for f in (0.6, 1.4))
    return (a + (b - a) * rnd) * 60.0


# ---------------------------------------------------------------- ranking
def clip_flags(clip: dict) -> dict:
    try:
        d = json.loads(clip.get("ai_json") or "{}") or {}
    except ValueError:
        d = {}
    return {"banger": bool(d.get("banger")), "star": bool(d.get("star")), "source": d.get("source", ""),
            "sensitive": bool(d.get("sensitive")), "sensitive_reason": str(d.get("sensitive_reason", "")),
            "yt_channel": str(clip.get("yt_channel") or d.get("yt_channel") or "main")}


def priority(clip: dict, yt) -> float:
    """score x banger_boost for bangers and x star_boost for top streamers."""
    f = clip_flags(clip)
    boost = (float(getattr(yt, "banger_boost", 1.3)) if f["banger"] else 1.0) * \
            (float(getattr(yt, "star_boost", 1.2)) if f["star"] else 1.0)
    return float(clip.get("score") or 0.0) * boost


def upload_to(cfg, acct: dict, clip: dict, dry_run: bool = False) -> tuple[str, str] | None:
    """Upload one clip to one YouTube account. Returns (video_id, url); None for a dry run."""
    body = build_body(cfg, clip, acct)
    if dry_run:
        print(f"(account: {acct['id']} = {acct.get('name')})")
        print(f"--- DRY RUN {clip['id']} ({clip['path']}) ---")
        print(json.dumps({"part": "snippet,status", "body": body, "media": clip["path"],
                          "mimetype": "video/mp4", "resumable": True}, indent=2))
        return None
    import httplib2
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    service = build("youtube", "v3", credentials=credentials_for(cfg, acct), cache_discovery=False)
    media = MediaFileUpload(clip["path"], mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = service.videos().insert(part="snippet,status", body=body, media_body=media)
    try:
        resp, faults = None, 0
        while resp is None:
            try:
                _, resp = req.next_chunk()
            except (HttpError, OSError, httplib2.HttpLib2Error, HTTPException) as e:
                faults += 1             # a short fault once the upload is open: the same upload is asked how far it came, so this can not make a second video
                if not req.resumable_uri or faults > 3 or isinstance(e, HttpError) and e.resp.status < 500:
                    raise
                log.info("upload of %s: %s, it goes on", clip["id"], e.__class__.__name__)
                time.sleep(UPLOAD_PAUSE_S * faults)
    except GoogleAuthError as e:               # the sign-in is refreshed inside the upload too
        if not any(w in str(e) for w in REJECTED) and req.resumable_uri:
            raise Unclear from e
        raise _sign_in_error(acct, e) from None
    except HttpError as e:
        raise _refusal(acct, e, bool(req.resumable_uri)) from e
    except (OSError, httplib2.HttpLib2Error, HTTPException, ValueError) as e:      # no answer, or one that cannot be read
        # also "server not found": httplib2 connects again by itself after a lost answer, so the first try may have arrived
        if not req.resumable_uri:              # the upload was not even opened
            raise NotReached("YouTube could not be reached.") from None
        log.warning("upload of %s got no answer: %s", clip["id"], secrets.scrub(e)[:200])
        raise Unclear from e
    vid = resp.get("id")
    if not vid:
        raise Unclear
    return vid, f"https://youtube.com/shorts/{vid}"


class ThumbRefused(RuntimeError):
    """YouTube does not take our thumbnail. channel: for no video of this channel now (for example no verified phone number)."""

    def __init__(self, msg: str, channel: bool = False):
        super().__init__(msg)
        self.channel = channel


def set_thumbnail(cfg, acct: dict, video_id: str, picture: Path, sending, blind: bool = False, sent: bool = False) -> str:
    """Give a posted video its thumbnail (50 units; the upload permission is enough). Returns "done", "wait" while YouTube still works on
    the video, or "unsure". Shorts take one only after that (reference of thumbnails.set, November 2026).
    sending() is called right before the picture goes out; False = somebody else has it. sent: an earlier try got no answer, so it is
    not sent again unless YouTube says there is none. blind: the video is old enough to try when an old sign-in may not read its state."""
    import httplib2
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    try:
        yt = build("youtube", "v3", credentials=credentials_for(cfg, acct), cache_discovery=False)
        try:
            items = yt.videos().list(part="processingDetails,contentDetails", id=video_id).execute().get("items") or []
        except HttpError as e:
            if e.resp.status != 403 or "insufficient" not in str(e).lower():
                raise
            if sent:
                return "unsure"
            if not blind:
                return "wait"
        else:
            if items and (items[0].get("contentDetails") or {}).get("hasCustomThumbnail"):
                return "done"
            state = (items[0].get("processingDetails") or {}).get("processingStatus") if items else None
            if state in ("failed", "terminated"):
                raise ThumbRefused("YouTube could not process this video.")
            if state != "succeeded":
                return "wait"
        if not sending():
            return "wait"
        yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(picture), mimetype="image/jpeg")).execute()
        return "done"
    except GoogleAuthError as e:
        raise _sign_in_error(acct, e) from None
    except HttpError as e:
        why = _refusal(acct, e, False)
        if isinstance(why, (QuotaExceeded, NotReached, SetupNeeded)) and not isinstance(why, ChannelRefused):
            raise why from None
        if e.resp.status == 403:
            raise ThumbRefused("YouTube does not let this channel set its own thumbnails. Most often the phone number is not verified: "
                               "open youtube.com/verify.", True) from None
        raise ThumbRefused(f"YouTube did not take the thumbnail (error {e.resp.status}).") from None
    except (OSError, httplib2.HttpLib2Error, HTTPException, ValueError):
        raise NotReached("YouTube could not be reached.") from None


def upload(cfg, clip: dict, dry_run: bool = False, channel: str | None = None) -> tuple[str, str] | None:
    """Compatibility wrapper: upload to the account of an old channel name (default: the clip's own channel).
    The caller records the post (store.mark_post_done / mark_uploaded)."""
    channel = channel or clip_channel(clip)
    acct = legacy_account(cfg, channel)
    if acct is None:
        raise RuntimeError(f"YouTube channel {channel!r} not authorised: no such account. Connect it on the Accounts page")
    return upload_to(cfg, acct, clip, dry_run=dry_run)


def seconds_until_pacific_midnight(now: datetime | None = None) -> float:
    tz = ZoneInfo("America/Los_Angeles")
    now = (now or datetime.fromtimestamp(time.time(), tz)).astimezone(tz)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
    return nxt.timestamp() - now.timestamp()      # not nxt - now: that ignores the hour of a clock change
