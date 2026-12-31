"""Progress reporting: desktop notifications (macOS, Windows, Linux), run counters, AI health, status.json, hourly summary."""
from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import recorder
from .platform_utils import LockBusy, file_lock, popen_kwargs, replace_file

log = logging.getLogger("clipper.notify")
_lock = threading.Lock()
_last_sent: dict[str, float] = {}

# counters for this run and for the current hour
STATS = {"moments": 0, "ready": 0, "bangers": 0, "review": 0, "skipped": 0, "rejected": 0, "uploaded": 0, "upload_failed": 0,
         "ai_fail": 0}
HOUR = dict.fromkeys(STATS, 0)
PER_STREAM: dict[str, dict] = {}
AI = {"ok": True, "consecutive_fail": 0, "last_error": "", "down_since": None}


# Instagram events. ig_failed / ig_login are always on (like failures). ig_uploaded follows "uploaded".
IG_ALIAS = {"ig_uploaded": "uploaded", "ig_failed": "upload_failed", "ig_login": "login"}
IG_ALWAYS = {"ig_failed", "ig_login", "storage", "transcripts"}      # storage: videos cannot be saved, at most once a day (janitor)


def _ncfg(cfg):
    return getattr(cfg, "notify", None)


def count(key: str, stream: str | None = None, n: int = 1):
    with _lock:
        STATS[key] = STATS.get(key, 0) + n
        HOUR[key] = HOUR.get(key, 0) + n
        if stream:
            d = PER_STREAM.setdefault(stream, dict.fromkeys(STATS, 0))
            d[key] = d.get(key, 0) + n


def _esc(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


_PS_TOAST = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$esc = { param($s) [System.Security.SecurityElement]::Escape([string]$s) }
$audio = if ($env:CLIPPER_TOAST_SOUND -eq '1') { '' } else { '<audio silent="true"/>' }
$xml = '<toast><visual><binding template="ToastGeneric"><text>' + (& $esc $env:CLIPPER_TOAST_TITLE) + '</text><text>' +
       (& $esc $env:CLIPPER_TOAST_BODY) + '</text></binding></visual>' + $audio + '</toast>'
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = New-Object Windows.UI.Notifications.ToastNotification $doc
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
"""


def build_notification(platform: str, title: str, message: str, subtitle: str = "", sound: str = ""):
    """(argv, extra_env) that shows one desktop notification on `platform` (a sys.platform value), or None when the
    platform has no notifier we can use. macOS: osascript. Windows: a PowerShell toast through the built-in
    Windows.UI.Notifications API (no module to install). Linux: notify-send."""
    if platform == "darwin":
        script = f'display notification "{_esc(message[:220])}" with title "{_esc(title[:80])}"'
        if subtitle:
            script += f' subtitle "{_esc(subtitle[:80])}"'
        if sound:
            script += f' sound name "{_esc(sound)}"'
        return ["osascript", "-e", script], {}
    if platform.startswith("win"):
        head = f"{title[:80]} - {subtitle[:80]}" if subtitle else title[:80]
        env = {"CLIPPER_TOAST_TITLE": head, "CLIPPER_TOAST_BODY": message[:220], "CLIPPER_TOAST_SOUND": "1" if sound else "0"}
        exe = shutil.which("powershell") or "powershell.exe"   # not pwsh 7: no WinRT projection
        return [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
                "-Command", _PS_TOAST], env
    exe = shutil.which("notify-send")
    if exe:
        return [exe, "-a", "Elemente Clipper", title[:80], (f"{subtitle[:80]}\n" if subtitle else "") + message[:220]], {}
    return None


def _show(argv, env):
    try:
        e = {**os.environ, **env} if env else None
        subprocess.run(argv, capture_output=True, timeout=10, env=e, stdin=subprocess.DEVNULL, **popen_kwargs(low=False))
    except Exception as ex:  # noqa: BLE001  (never raise from a notification)
        log.debug("notification failed: %s", ex)


# ---------------------------------------------------------------- messages on the phone, through an ntfy server
PHONE_URL = "http://10.0.0.224:8090"        # the ntfy server that already runs on this machine
PHONE_TOPIC = "ntfy:topic"                  # where the topic is kept (secrets): whoever knows it can read the messages
PHONE_EVENTS = {"login", "ig_login", "storage", "transcripts", "ai"}      # what needs the user; other callers say phone=True
PHONE_ALWAYS = {"login", "ig_login", "stopped", "storage"}     # nothing goes on without the user: sent also when the places of the day are taken
PHONE_A_DAY = 5
HOT = "hot:"                                # `once` of a clip that waits for a look starts with this: at most PHONE_HOT of the places
PHONE_HOT = 2
BIG, WAIT = "big:", "wait:"                 # questions about clips over the daily number (posting.tell_no_place): not counted among the others
PHONE_BIG = 10                              # a day; WAIT comes at most every 2 hours
NIGHT = "23:00-08:00"


def phone_state(cfg) -> dict:
    """data/phone.json: {on, url, sent: {title: time}, wait: [{at, title, message}], failed: {at, why}}. wait = the server has not taken it yet.
    again = collected messages that were dropped because the night or 2 hours came between; posting.tell_no_place makes them anew.
    Both processes write it, so only inside _phone_edit."""
    try:
        d = json.loads((Path(cfg.data_dir) / "phone.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError, TypeError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"on": d.get("on") is True, "url": str(d.get("url") or PHONE_URL), "sent": d["sent"] if isinstance(d.get("sent"), dict) else {},
            "wait": d["wait"] if isinstance(d.get("wait"), list) else [], "failed": d.get("failed"),
            "page": str(d.get("page") or ""), "tz": str(d.get("tz") or ""), "night": str(d.get("night") or NIGHT),
            "again": d["again"] if isinstance(d.get("again"), list) else []}


def _phone_edit(cfg, change) -> dict:
    from .config import write_json_atomic
    with file_lock(Path(cfg.data_dir) / "phone.lock"):
        d = phone_state(cfg)
        if change(d) is not False:
            write_json_atomic(Path(cfg.data_dir) / "phone.json", d)
        return d


def phone_view(cfg) -> dict:
    from . import secrets
    d = phone_state(cfg)
    return {"on": d["on"], "url": d["url"], "topic": secrets.get(PHONE_TOPIC) or "" if d["on"] else "", "failed": d["failed"], "a_day": PHONE_A_DAY, "page": d["page"], "night": d["night"]}


def _origin(url: str) -> bool:
    try:
        p = urlsplit(url)
        return bool(p.scheme in ("http", "https") and p.hostname and not (p.path or p.query or p.fragment or p.username) and (p.port or 1) and not any(c.isspace() for c in url))
    except ValueError:
        return False


NEEDS_TLS = "A server on the internet needs an address that starts with https, else others can read your messages. Only one in your own network may start with http."


def _open_line(url: str) -> bool:
    """http to a server outside the home network: everybody on the way could read the topic and the messages."""
    p = urlsplit(url)
    host = (p.hostname or "").rstrip(".")
    with contextlib.suppress(OSError):
        host = socket.inet_ntoa(socket.inet_aton(host))         # http://134744072 is 8.8.8.8
    try:
        far = ipaddress.ip_address(host).is_global
    except ValueError:
        far = "." in host and not host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa", ".localhost", ".ts.net"))
    return p.scheme == "http" and far


def zone(cfg):
    """The user's own time zone: what their browser said, else notify.tz, else the computer's."""
    for name in (phone_state(cfg)["tz"], getattr(_ncfg(cfg), "tz", "") or ""):
        try:
            if name:
                return ZoneInfo(name)
        except (ValueError, OSError, KeyError):
            continue
    return None


def night(cfg, now: float) -> bool:
    a, b = phone_state(cfg)["night"].split("-")
    t = f"{datetime.fromtimestamp(now, zone(cfg)):%H:%M}"
    return a <= t < b if a <= b else t >= a or t < b


def phone_set(cfg, on: bool, url: str = "", page: str = "", tz: str = "", hours: str = "") -> dict:
    """The user switches messages on or off. The topic is made once and then stays, so the phone need not subscribe again.
    page, tz: the address and time zone of the browser, for links and times in messages. hours: the night, like 23:00-08:00."""
    from . import secrets
    from secrets import token_urlsafe
    url = (url or phone_state(cfg)["url"]).strip().rstrip("/")
    if hours and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d", hours):
        raise ValueError("The night needs two times, like 23:00 and 08:00.")
    try:
        ZoneInfo(tz or "UTC")
    except (ValueError, OSError, KeyError):
        tz = ""
    more = {k: v for k, v in (("page", page if _origin(page) else ""), ("tz", tz), ("night", hours)) if v}
    if not _origin(url):
        raise ValueError("The address must look like http://10.0.0.224:8090, without anything after it.")
    if on and _open_line(url):
        raise ValueError(NEEDS_TLS)
    if on and not secrets.get(PHONE_TOPIC):
        secrets.set(PHONE_TOPIC, "clipper-" + token_urlsafe(24))
    if on and not phone_state(cfg)["on"]:       # what was asked while no phone listened is asked again
        from . import accounts
        for a in accounts.list(cfg):
            accounts.set_runtime(cfg, a["id"], told_hot=None, asked=None)
    _phone_edit(cfg, lambda d: d.update(more, on=bool(on), url=url, failed=None, wait=d["wait"] if on else []))
    return phone_view(cfg)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _phone_post(cfg, title: str, message: str, click: str = "") -> str:
    """Hand one message to the server. "" = it took it, which does not say that a phone showed it. Else why not, in plain words."""
    from . import secrets
    topic = secrets.get(PHONE_TOPIC)
    if not topic:
        return "Messages are not set up yet."
    if _open_line(phone_state(cfg)["url"]):
        return NEEDS_TLS
    body = {"topic": topic, "title": secrets.scrub(title)[:100], "message": secrets.scrub(message)[:400], "priority": 4, "tags": ["clapper"]}
    if page := phone_state(cfg)["page"]:
        body["click"] = page + (click or "/")
    req = urllib.request.Request(phone_state(cfg)["url"], json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({})).open(req, timeout=6) as r:
            got = json.loads(r.read(20000))
        return "" if isinstance(got, dict) and got.get("id") else "The server answered, but not like an ntfy server. Check the address."
    except urllib.error.HTTPError as e:
        return f"The message server refused it (error {e.code})."
    except ValueError:
        return "The server answered, but not like an ntfy server. Check the address."
    except OSError:
        return "The message server does not answer. Check the address, and that the ntfy server is running."


def phone_test(cfg) -> str:
    why = _phone_post(cfg, "Test from Clipper", "Messages from Clipper arrive on this phone.")
    _phone_edit(cfg, lambda d: d.update(failed={"at": time.time(), "why": why} if why else None))
    return why


def _full(d: dict, once: str) -> bool:
    """Are the places of the last 24 hours for this kind of message taken?"""
    sent = [k for k, t in d["sent"].items() if 0 <= time.time() - t < 86400]
    if once.startswith(WAIT):
        return False
    if once.startswith(BIG):
        return sum(k.startswith(BIG) for k in sent) >= PHONE_BIG
    return sum(not k.startswith((BIG, WAIT)) for k in sent) >= PHONE_A_DAY or once.startswith(HOT) and sum(k.startswith(HOT) for k in sent) >= PHONE_HOT


def phone_room(cfg, once: str) -> bool:
    """False = messages are on, but one like this would not be taken now, so ask again later."""
    d = phone_state(cfg)
    return not d["on"] or not _full(d, once)


def _phone_put(cfg, title: str, message: str, once: str = "", always: bool = False, click: str = "") -> bool:
    """Write a message down for the phone: the same thing once a day, and PHONE_A_DAY in all. False = none to send."""
    from . import secrets
    now, once, new = time.time(), once or title, []

    def take(d):
        d["sent"] = {k: t for k, t in d["sent"].items() if 0 <= now - t < 86400}
        if not d["on"] or once in d["sent"] or _full(d, once) and not always:
            return False
        d["sent"][once] = now
        d["wait"].append({"at": now, "title": secrets.scrub(title), "message": secrets.scrub(message), "click": click, "once": once, "always": always})
        new.append(once)
    try:
        if phone_state(cfg)["on"]:
            _phone_edit(cfg, take)
    except Exception as e:  # noqa: BLE001  (never raise from a notification)
        log.warning("no message on the phone: %s", e.__class__.__name__)
    return bool(new)


def phone_flush(cfg):
    """Send what waits. A message leaves the list before it is sent and comes back when the server did not take it: so a dead server loses nothing
    for a day, and a restart in between loses one message rather than sending it twice. One that nothing goes on without (PHONE_ALWAYS) leaves it
    after that: rather twice than never. A message the server refuses for what is in it is dropped, else all others wait behind it. No collected message goes out in the night or 2 hours late."""
    try:
        with file_lock(Path(cfg.data_dir) / "phone-send.lock", blocking=False):
            while (d := phone_state(cfg))["on"] and d["wait"]:
                m, now = d["wait"][0], time.time()
                late, once = not 0 <= now - m["at"] < 86400, str(m.get("once") or "")
                stale = once.startswith(WAIT) and (now - m["at"] >= 7200 or night(cfg, now))
                out = lambda d: d.update(wait=[x for x in d["wait"] if x != m], again=[*d["again"], once][-20:] if stale else d["again"])      # noqa: E731
                _phone_edit(cfg, out if late or stale or not m.get("always") else lambda d: None)      # written in every case: with a full disk it would be sent every 30 seconds
                if late or stale:
                    continue
                try:
                    why = _phone_post(cfg, m["title"], m["message"], m.get("click") or "")
                except Exception as e:  # noqa: BLE001
                    why = f"The message could not be sent ({e.__class__.__name__})."
                if why:
                    if not d["failed"]:
                        log.warning("no message on the phone: %s", why)
                    refused = why.endswith(("(error 400).", "(error 413)."))
                    _phone_edit(cfg, lambda d: d.update(wait=[*([] if refused or not d["on"] else [m]), *(x for x in d["wait"] if x != m)], failed={"at": now, "why": why}))      # switched off meanwhile: nothing waits
                    if refused:
                        continue
                    return
                if m.get("always"):
                    _phone_edit(cfg, out)
                if d["failed"]:
                    _phone_edit(cfg, lambda d: d.update(failed=None))
    except LockBusy:
        pass                        # the one who sends now reads the list again after each message
    except Exception as e:  # noqa: BLE001  (never raise from a notification)
        log.warning("no message on the phone: %s", e.__class__.__name__)


STOPPED_S = 600             # longer than any restart


def watch_the_watcher(cfg, stop: threading.Event):
    """Runs in the page's process: a clipper that has stopped cannot say so itself. It also tries again what did not reach the phone."""
    path, since, told = Path(cfg.data_dir) / "status.json", time.time(), 0.0
    while not stop.wait(30):
        phone_flush(cfg)
        try:
            since = max(since, path.stat().st_mtime)
        except OSError:
            pass
        if time.time() - since > STOPPED_S and told != since:
            told = since
            send(cfg, "stopped", "Clipper has stopped", "Nothing is recorded or posted until it runs again. Restart the computer it runs on: Clipper starts with it.", phone=True)


def crashed(cfg):
    """The program ended by itself and is started again. The third time within an hour it is told, because then it hardly ever runs."""
    from .config import write_json_atomic
    path, now = Path(cfg.data_dir) / "crashes.json", time.time()
    try:
        old = [t for t in json.loads(path.read_text(encoding="utf-8")) if 0 <= now - t < 3600]
    except (OSError, ValueError, TypeError):
        old = []
    try:
        write_json_atomic(path, [*old, now])
    except OSError:
        pass
    if len(old) >= 2:
        _phone_put(cfg, "Clipper keeps stopping", "It stopped 3 times within an hour and starts again each time. Open Settings, Help and copy the problem report.", always=True)
        t = threading.Thread(target=phone_flush, args=(cfg,), daemon=True)
        t.start()
        t.join(15)


def clock(cfg, t: float) -> str:
    """A time as the user reads it: in their own zone (notify.tz), and how far away it is."""
    own, h = zone(cfg), (t - time.time()) / 3600
    d = datetime.fromtimestamp(t, own) if own else datetime.fromtimestamp(t).astimezone()
    return f"{d:%H:%M}{'' if own else f' {d:%Z}'} (in about {f'{max(1, round(h * 60))} minutes' if h < 1.5 else f'{round(h)} hours'})"


def send(cfg, event: str, title: str, message: str, subtitle: str = "", dedupe_s: float = 0.0, phone: bool | str = False, once: str = "", click: str = ""):
    """Log the event, send it to the phone when it needs the user (PHONE_EVENTS, or phone=True or its own text, once a day per title or per `once`) and, if enabled for it, show a desktop
    notification (macOS / Windows / Linux, whichever applies). Never raises and never blocks the caller."""
    log.info("NOTIFY %s: %s | %s %s", event, title, subtitle, message)
    if (phone or event in PHONE_EVENTS) and _phone_put(cfg, title, phone if isinstance(phone, str) else message, once, event in PHONE_ALWAYS, click):
        threading.Thread(target=phone_flush, args=(cfg,), daemon=True, name="phone").start()
    n = _ncfg(cfg)
    if not n or not n.enabled:
        return
    events = set(n.events)
    if event not in events and IG_ALIAS.get(event) not in events and event not in IG_ALWAYS:
        return
    key = f"{event}:{title}:{message}"
    now = time.time()
    with _lock:
        if dedupe_s and now - _last_sent.get(key, 0) < dedupe_s:
            return
        _last_sent[key] = now
    loud = bool(n.sound and (event in set(n.sound_events) or IG_ALIAS.get(event) in set(n.sound_events)
                             or event in IG_ALWAYS))
    try:
        built = build_notification(sys.platform, title, message, subtitle, n.sound if loud else "")
    except Exception as e:  # noqa: BLE001
        log.debug("notification failed: %s", e)
        return
    if built:
        threading.Thread(target=_show, args=built, daemon=True, name="notify").start()


# ---------------------------------------------------------------- AI health
def ai_ok(cfg):
    with _lock:
        was_down = not AI["ok"]
        AI.update(ok=True, consecutive_fail=0, down_since=None)
    if was_down:
        send(cfg, "ai", "Elemente Clipper: Claude is back", "AI titles and cuts are working again.")


def ai_failed(cfg, err: str):
    count("ai_fail")
    with _lock:
        AI["consecutive_fail"] += 1
        AI["last_error"] = err[:300]
        fails = AI["consecutive_fail"]
        newly_down = AI["ok"] and fails >= 2
        if newly_down:
            AI.update(ok=False, down_since=time.time())
    if newly_down:
        send(cfg, "ai", "Elemente Clipper: Claude unavailable",
             "Clips are still cut but held for your review (no AI title). Possibly the plan usage limit. "
             + err[:120], dedupe_s=1800, phone="New clips wait until Claude answers again. Clipper tries by itself. If it lasts, check the plan and the sign-in.")


# ---------------------------------------------------------------- status file + hourly summary
def disk_usage_gb(path: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e9


class Reporter(threading.Thread):
    """Writes data/status.json every 15 s, logs + notifies an hourly summary."""

    def __init__(self, cfg, store, recorders, cutter, sources, stop, uploader_ref):
        super().__init__(daemon=True, name="reporter")
        self.cfg, self.store, self.recorders, self.cutter = cfg, store, recorders, cutter
        self.sources, self.stop_evt, self.uploader_ref = sources, stop, uploader_ref
        self.started = time.time()
        self._disk, self._disk_at = 0.0, 0.0
        self._live_before: set[str] = set()
        self._told: set[str] = set()          # _troubles that last

    def snapshot(self) -> dict:
        now = time.time()
        live, watched = [], []
        for s in list(self.sources):
            rec = self.recorders.get(s.key)
            sess = rec.current_session() if rec else None
            info = rec.info if rec else None
            watched.append({"key": s.key, "url": s.url, "platform": s.platform, "lang": s.lang, "star": bool(s.star),
                            "name": (info.display_name if info else "") or s.name_hint or s.handle,
                            "live": bool(sess), "title": (info.title if info and sess else ""),
                            "game": (info.game if info and sess else "")})
            if sess:
                info = rec.info
                live.append({"key": s.key, "name": (info.display_name if info else "") or s.name_hint or s.handle,
                             "game": info.game if info else "", "title": info.title if info else "",
                             "since": sess.start_wall, "lang": s.lang})
        if now - self._disk_at > 60:
            self._disk, self._disk_at = disk_usage_gb(self.cfg.sessions_dir), now
        up = self.uploader_ref()
        blind, low = recorder.no_answer([r for k, r in list(self.recorders.items())], now), recorder.disk_low(self.cfg)
        with _lock:
            stats, per, ai = dict(STATS), {k: dict(v) for k, v in PER_STREAM.items()}, dict(AI)
        return {"updated": now, "started": self.started, "pid": os.getpid(), "autopost": bool(getattr(up, "autopost", self.cfg.youtube.autopost) if up else self.cfg.youtube.autopost),
                "streams_total": len(watched), "streams": watched, "live": live, "stats": stats, "per_stream": per, "ai": ai,
                "queue": self.cutter.q.qsize(), "busy_workers": getattr(self.cutter, "busy", 0),
                "workers": int(getattr(self.cfg.clip, "workers", 3)),
                "disk_gb": round(self._disk, 1), "blind": blind, "disk_low": low}

    def _troubles(self, snap: dict):
        """Told once each time it begins, not again while it lasts."""
        now = {}
        if snap["blind"]:
            now["blind"] = (f"{snap['blind']['platform']} does not answer, so live streams may be missed.", "Clipper keeps trying. If it lasts, check the internet connection of the computer it runs on.")
        if snap["disk_low"]:
            now["disk"] = ("The server disk is almost full", "Nothing is recorded until there is space again. Delete files that you do not need.")
        for k, (title, text) in now.items():
            if k not in self._told:
                send(self.cfg, "storage" if k == "disk" else "run", title, text, phone=True)
        self._told = set(now)

    def run(self):
        path = self.cfg.data_dir / "status.json"
        last_hour = time.time()
        while not self.stop_evt.wait(15):
            try:
                snap = self.snapshot()
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(snap, indent=1, default=str))
                replace_file(tmp, path)
                self._troubles(snap)
                live_now = {x["key"] for x in snap["live"]}
                for x in snap["live"]:
                    if x["key"] not in self._live_before:
                        send(self.cfg, "live", f"{x['name']} is live", x["title"][:120] or x["game"], dedupe_s=600)
                self._live_before = live_now
                if time.time() - last_hour >= 3600:
                    last_hour = time.time()
                    self.hourly(snap)
            except Exception:
                log.exception("reporter error")
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def hourly(self, snap: dict):
        with _lock:
            h = dict(HOUR)
            for k in HOUR:
                HOUR[k] = 0
        msg = (f"{h['moments']} moments, {h['ready']} clips ready ({h['bangers']} 🔥), {h['review']} need review, "
               f"{h['skipped'] + h['rejected']} skipped, {h['uploaded']} posted")
        live = ", ".join(x["name"] for x in snap["live"][:6]) + ("…" if len(snap["live"]) > 6 else "")
        log.info("HOURLY SUMMARY: %s | live %d/%d: %s | queue %d | disk %.1f GB | AI %s",
                 msg, len(snap["live"]), snap["streams_total"], live, snap["queue"], snap["disk_gb"],
                 "ok" if snap["ai"]["ok"] else "DOWN")
        send(self.cfg, "hourly", "Elemente Clipper: last hour", msg, subtitle=f"{len(snap['live'])} streamers live")
