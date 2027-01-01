"""Local clip review page: watch queued clips, edit title/description, post, reject or restore.

Standard library only. Binds to 127.0.0.1. Run with `serve(cfg, port=8765)`.
"""
from __future__ import annotations

import base64
import contextlib
import errno
import hmac
import json
import logging
import math
import os
import re
import sys
import threading
import time
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from . import accounts, audience, captions, export, fill, finder, gameplay, growth, imports, instagram, janitor, makers, names, niches, notify, posting, review_accounts, scout, series, setups, storage, thumbs, youtube, watermark
from . import config as C
from . import secrets as _secrets
from .platform_utils import secure_chmod
from .store import Store

log = logging.getLogger("clipper.review")

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MEDIA_FILES = {"clip.mp4": "video/mp4", "thumb.jpg": "image/jpeg"}
MAX_BODY = 64 * 1024
PLAYBOOK_MAX_BODY = 256 * 1024
DELETE_MAX = 500
DELETE_MAX_BODY = 256 * 1024
DELETE_WAIT_S = 2.0      # a player that was just closed needs a moment to let go of its video
PLAYBOOK_MAX_CHARS = 100_000
JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
VOD_HOSTS = ("youtube.com", "youtu.be", "twitch.tv", "kick.com")
TITLE_MAX = 100
DESC_MAX = 5000
POSTABLE = ("pending", "rejected", "failed")
STATUS_TABS = ("pending", "uploaded", "rejected", "skipped", "failed")
_inflight: set[str] = set()
_inflight_lock = threading.Lock()
CLIENT_SECRET_MAX_BODY = 24 * 1024
DISK = "Clipper could not write to its data folder. The disk may be full."
COOKIE = "clipper_ui"
UI_KEY_FILE = "ui_key"
SEC_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
               "Content-Security-Policy": "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"}
UNAUTH_MSG = "Open your personal Clipper link. It ends with ?key= and a long code."


# ---------------------------------------------------------------- UI key: only whoever has the Terminal link gets in
def ui_key_path(cfg) -> Path:
    return Path(cfg.data_dir) / UI_KEY_FILE


def load_ui_key(cfg, rotate: bool = False) -> str:
    """data/ui_key (0600): 32 random url-safe bytes, created once. rotate=True replaces it."""
    p = ui_key_path(cfg)
    if not rotate:
        try:
            k = p.read_text(encoding="utf-8").strip()
            if len(k) >= 32:
                return k
        except OSError:
            pass
    k = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
    C.write_text_atomic(p, k + "\n")
    secure_chmod(p, 0o600)
    return k


def ui_url(cfg, port: int) -> str:
    """The local link that sets the cookie. Printed in Terminal; never logged elsewhere."""
    return f"http://127.0.0.1:{port}/?key={load_ui_key(cfg)}"


def save_text(store: Store, clip_id: str, title: str, description: str) -> bool:
    old = store.get(clip_id)
    ok = store.edit_text(clip_id, title, description)
    if ok and old and (old["title"] or "") != title:
        thumbs.retitle(store, old, title)
    return ok


def _clean_text(payload: dict, clip: dict) -> tuple[str, str]:
    title = payload.get("title", clip.get("title") or "")
    desc = payload.get("description", clip.get("description") or "")
    if not isinstance(title, str) or not isinstance(desc, str):
        raise ValueError("title and description must be strings")
    title = " ".join(title.split())
    if not title:
        raise ValueError("title cannot be empty")
    if len(title) > TITLE_MAX:
        raise ValueError(f"title is {len(title)} chars (max {TITLE_MAX})")
    if len(desc) > DESC_MAX:
        raise ValueError(f"description too long (max {DESC_MAX})")
    return title, desc


BRAIN_KEYS = ("scroll_stop", "emotion", "surprise", "humor", "clarity", "payoff", "talkability", "shareability", "rewatch")


def _obj(v):
    """A JSON object from a DB cell (str) or an already parsed dict; None when missing or malformed."""
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8", "replace")
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return v if isinstance(v, dict) else None


def _num(v, lo=0.0, hi=10.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else max(lo, min(hi, x))


def _brain_fields(c: dict, ai: dict) -> dict:
    """brain / brain_score / senses / niche for the page: read defensively (old clips have none of them), clamp and trim."""
    ai = ai if isinstance(ai, dict) else {}
    out = {"brain": None, "brain_score": None, "senses": None, "niche": str(c.get("niche") or ai.get("niche") or "")[:60]}
    b = _obj(c.get("brain")) or _obj(ai.get("brain"))
    if b:
        vals = {k: _num(b.get(k)) for k in BRAIN_KEYS}
        if any(v is not None for v in vals.values()):
            out["brain"] = {k: (None if v is None else round(v, 1)) for k, v in vals.items()}
    bs = _num(c.get("brain_score"))
    if bs is None and out["brain"]:
        bs = _num(ai.get("brain_score"))
    out["brain_score"] = None if bs is None else round(bs, 2)
    s = _obj(c.get("senses")) or _obj(ai.get("senses"))
    if s:
        why = []
        for w in (s.get("why") if isinstance(s.get("why"), list) else [])[:12]:
            if isinstance(w, dict) and _num(w.get("t"), 0, 3600) is not None and str(w.get("label") or "").strip():
                why.append({"t": round(_num(w.get("t"), 0, 3600), 1), "label": str(w["label"]).strip()[:40]})
        out["senses"] = {"why": why, "peak_t": _num(s.get("peak_t"), 0, 3600),
                         "budget": str(s.get("budget") or "")[:40], "reason": str(s.get("reason") or "")[:400]}
    return out


def _public(c: dict, now: float, state: str, held: str = "", rank: int | None = None) -> dict:
    ai = {}
    try:
        ai = json.loads(c.get("ai_json") or "{}") or {}
    except ValueError:
        pass
    reason = c.get("reason") or ai.get("reason") or ""
    d = {k: c.get(k) for k in ("id", "channel", "stream_key", "display_name", "platform", "title", "description",
                               "status", "score", "duration", "url", "error", "created_wall", "uploaded_wall", "game", "auto_post")}
    d["reason"] = reason
    d["error"] = _plain(c)
    if str(c.get("title") or "").startswith("Cut failed: "):
        d["title"] = "This clip could not be made"
    d["gameplay_note"] = str(ai.get("gameplay_note") or "")[:200] if ai.get("layout") == "crop" else ""
    d["credit"] = gameplay.credits(c.get("ai_json"))
    d["held"] = held
    d["fault"] = str((ai.get("check") or {}).get("why") or "")
    d["thumb_v"] = int((ai.get("thumb") if isinstance(ai.get("thumb"), dict) else {}).get("v") or 0)      # a new address when it was drawn again
    d["rank"] = rank
    d["age_s"] = max(0, now - (c.get("created_wall") or now))
    try:
        _ai = json.loads(c.get("ai_json") or "{}") or {}
    except ValueError:
        _ai = {}
    lang = _ai.get("audience") if isinstance(_ai.get("audience"), dict) else {}
    d["ask_lang"] = audience.said(lang.get("hears") or []) if held and held == lang.get("held") and lang.get("ask") else ""
    d["lang_held"] = bool(held) and held == audience.why_not({"audience": c.get("audience")}, c, _ai)
    d["banger"], d["star"] = bool(_ai.get("banger")), bool(_ai.get("star"))
    d["story"] = len((_ai.get("story") or {}).get("parts") or [])
    d["event"], d["theme"] = str(c.get("event") or _ai.get("event") or ""), str(c.get("theme") or _ai.get("theme") or "")
    f = youtube.clip_flags(c)
    d["sensitive"], d["sensitive_reason"], d["yt_channel"] = f["sensitive"], f["sensitive_reason"], f["yt_channel"]
    d["ig_status"], d["ig_url"], d["ig_error"] = c.get("ig_status") or "", c.get("ig_url") or "", c.get("ig_error") or ""
    d["ig_progress"] = instagram.PROGRESS.get(c["id"], "") if d["ig_status"] == "posting" else ""
    d["video_state"], d["has_video"] = state, state in ("server", "usb")
    d.update(_brain_fields(c, _ai))
    return d


def _plain(c: dict) -> str:
    """Why a clip was not made or not kept, in the user's words. The exact error is in the log."""
    e = str(c.get("error") or "")
    if m := re.match(r"score ([\d.]+) < min_score ([\d.]+): ?(.*)", e, re.S):
        return f"Scored {m[1]}. Clips under {float(m[2]):g} are not kept. {m[3]}".strip()
    if c.get("status") == "skipped":
        return "Too old to post: it waited for more than a week, so its video was deleted." if e == "too old to post" else e
    if c.get("status") != "failed" or c.get("path"):
        return e
    if re.search(r"no segments cover|concat failed|Invalid data found", e):
        return "The recording has a gap here, so no clip could be made."
    if e.startswith("interrupted"):
        return "Clipper was restarted while it made this clip."
    if "three times" in e:
        return "This moment stopped Clipper three times, so it was left out."
    if re.search(r"No space left|ENOSPC", e):
        return "The server disk was full."
    if "too much memory" in e:
        return "This clip needed too much memory, so it was not made."
    return "Something went wrong while this clip was made. The problem report under Settings, Help has the details."


class Handler(BaseHTTPRequestHandler):
    server_version = "ClipReview/1"
    protocol_version = "HTTP/1.1"

    # -------- plumbing
    @property
    def cfg(self):
        return self.server.cfg

    @property
    def store(self) -> Store:
        return self.server.store

    def log_message(self, fmt, *args):
        # route only: never a query string (it can carry ?key=) and never a body
        log.debug("%s %s %s", self.address_string(), self.command, (getattr(self, "path", "") or "").partition("?")[0])

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in SEC_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, location: str):
        self._send(302, b"", "text/plain", {"Location": location})

    # -------- security gate: Host check, UI key cookie
    def _reject(self, code: int, text: str, api: bool = False):
        self.close_connection = True
        if api:
            return self._json({"ok": False, "error": text}, code)
        body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Locked · Elemente Clipper</title>"
                f"<link rel=icon href=\"{ICON}\"><body style='font:16px system-ui;padding:40px;"
                f"max-width:560px'><h2>Elemente Clipper is locked</h2><p>{review_accounts._esc(text)}</p>").encode()
        return self._send(code, body, "text/html; charset=utf-8")

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").strip().lower()
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _cookie_ok(self) -> bool:
        from http.cookies import SimpleCookie
        raw = self.headers.get("Cookie") or ""
        try:
            jar = SimpleCookie(raw)
        except Exception:  # noqa: BLE001
            return False
        m = jar.get(COOKIE)
        return bool(m) and hmac.compare_digest(m.value.encode(), self.server.ui_key.encode())

    def _gate(self, post: bool = False) -> bool:
        """True when the request may continue. Otherwise the response (421 / 302 cookie / 401) is already sent."""
        if not self._host_ok():
            self.close_connection = True
            self._send(421, b"Misdirected request: open the review page at http://127.0.0.1:<port>/", "text/plain")
            return False
        path, _, query = self.path.partition("?")
        if not post and "key=" in query:
            from urllib.parse import parse_qsl, urlencode
            pairs = parse_qsl(query, keep_blank_values=True)
            given = next((v for k, v in pairs if k == "key"), "")
            if given and hmac.compare_digest(given.encode(), self.server.ui_key.encode()):
                rest = urlencode([(k, v) for k, v in pairs if k != "key"])
                loc = "/" + path.lstrip("/\\") + ("?" + rest if rest else "")      # browsers read "//" and "/\" as another website
                # Max-Age keeps the cookie across browser restarts (a bare session cookie is dropped
                # on close, which looked like the login "not working"). Secure only when served over
                # HTTPS via the reverse proxy, so plain http://127.0.0.1 keeps working.
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                self._send(302, b"", "text/plain", {
                    "Location": loc,
                    "Set-Cookie": f"{COOKIE}={self.server.ui_key}; Max-Age=31536000; HttpOnly; SameSite=Lax; Path=/{secure}"})
                return False
        if not self._cookie_ok():
            self._reject(401, UNAUTH_MSG, api=path.startswith("/api/"))
            return False
        return True

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, default=str).encode(), "application/json; charset=utf-8")

    def _err(self, code: int, msg: str):
        self._json({"ok": False, "error": msg}, code)

    def _sync_cfg(self):
        """Pick up data/settings.json changes (e.g. caps shown in the header) without restarting this server."""
        try:
            st = C.override_stamp()
            if st != getattr(self.server, "stamp", None):
                self.server.stamp = st
                C.refresh(self.server.cfg)
        except Exception:  # noqa: BLE001
            log.exception("config refresh failed")

    # -------- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            if not self._gate():
                return
            path, _, query = self.path.partition("?")
            self._sync_cfg()
            if path == "/":
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if path == "/api/saved":
                return self._api_saved()
            if path == "/api/clips":
                return self._api_clips(query)
            if path == "/api/settings":
                return self._get_settings()
            if path == "/api/streams":
                return self._get_streams()
            if path == "/api/playbook":
                return self._get_playbook()
            if path == "/api/niches":
                return self._get_niches()
            if path == "/api/phone":
                return self._json({"ok": True, **notify.phone_view(self.cfg)})
            if path == "/api/growth":
                return self._json(_growth.get(self.cfg, self.store))
            if path == "/api/viewers":
                return self._json(_viewers.get(self.cfg, query.removeprefix("id=")))
            if path == "/api/viewers-setup":
                try:
                    return self._json(_setups.get(self.cfg))
                except RuntimeError as e:
                    return self._err(500, str(e))
            if path == "/api/names":
                return self._get_names()
            mn = re.fullmatch(r"/api/niches/([a-z0-9_-]{1,40})/playbook", path)
            if mn:
                return self._get_niche_playbook(mn.group(1))
            if path == "/api/vod":
                return self._get_vod()
            if path == "/api/gameplay":
                return self._json({"ok": True, "running": self._watcher()["running"], **finder.view(self.cfg, self.store, gameplay.view(self.cfg, self.store))})
            mg = re.fullmatch(r"/gameplay/([A-Za-z0-9_-]{1,40})\.(mp4|jpg)", path)
            if mg:
                return self._gameplay_file(*mg.groups())
            if path == "/api/trends":
                return self._get_trends()
            if path == "/api/accounts":
                return review_accounts.get_accounts(self)
            if path == "/api/ai":
                return review_accounts.get_ai(self)
            if path == "/api/setup":
                return review_accounts.get_setup(self)
            if path == "/api/diagnostics":
                return self._send(200, review_accounts.diagnostics_text(self.cfg, self.store, self._watcher()).encode(),
                                  "text/plain; charset=utf-8")
            if path == "/oauth/google/start":
                return review_accounts.google_start(self, query)
            if path == "/oauth/google/callback":
                return review_accounts.google_callback(self, query)
            m = re.fullmatch(r"/api/meta/([^/]+)/accounts", path)
            if m:
                return review_accounts.meta_accounts(self, m.group(1))
            m = re.fullmatch(r"/media/([^/]+)/([^/]+)", path)
            if m:
                if m.group(2) == "download":
                    return self._media(m.group(1), "clip.mp4", download=True)
                return self._media(m.group(1), m.group(2))
            m = re.fullmatch(r"/api/clips/([^/]+)/caption", path)
            if m:
                return self._caption(m.group(1))
            self._err(404, "not found")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            log.exception("GET failed")
            self._err(500, str(e))

    def _saved(self, stored) -> list[tuple[dict, str]]:
        """Posted and rejected clips whose video still exists somewhere, with the place (storage.video_state).
        shortcut: reads every finished row on each poll, fine for some thousands. Then count in SQL and page the list."""
        rows = [c for s in storage.DONE for c in self.store.list(s)]
        rows.sort(key=lambda c: -(c.get("uploaded_wall") or c.get("created_wall") or 0))
        return [(c, st) for c in rows if (st := storage.video_state(self.cfg, c, stored)) not in ("deleted", "none")]

    def _counts(self, now: float, stored) -> dict:
        posting.free_stuck(self.cfg, self.store)        # also when no clipper is running
        rows = self.store._run("SELECT status, COUNT(*) n FROM clips GROUP BY status", (), "all")
        counts = {r["status"]: r["n"] for r in rows}
        counts["saved"] = len(self._saved(stored))
        accts, w = accounts.list(self.cfg), self._watcher()
        chans, light = [], []
        for a in accts:
            pc = posting.pace(self.cfg, a, self.store, now, w["running"])
            today, cap = pc["posted"], pc["cap"]
            st = accounts.state(self.cfg, a, now)
            light.append({"id": a["id"], "name": a.get("name"), "platform": a["platform"], "handle": a.get("handle"),
                          "mode": a.get("mode"), "enabled": a.get("enabled", True), "state": st, "error": accounts.runtime(self.cfg, a["id"]).get("error") or "", "today": today, "cap": cap,
                          "pace": pc if a.get("enabled", True) else None, "thumbs": posting.thumb_trouble(self.cfg, self.store, a, now)})
            if a["platform"] == "youtube":
                chans.append({"name": posting.legacy_channel(a), "id": a["id"], "title": a.get("name") or a["id"],
                              "today": today, "cap": cap})
        yts = [x for x in light if x["platform"] == "youtube"]
        igs = [x for x in light if x["platform"] == "instagram"]
        ig_on = any(x["state"] in ("connected", "error") for x in igs)
        ig = {"connected": ig_on, "username": str((igs[0].get("handle") or igs[0].get("name") or "")).lstrip("@") if igs else "",
              "today": sum(x["today"] for x in igs), "cap": sum(x["cap"] for x in igs)}
        return {"page": PAGE_ID, "running": w["running"], "watching": len(w["streams"] or []), "live": [x.get("name") or k for k, x in w["live"].items()],
                "ig": ig, "counts": counts, "transcripts": captions.stt_state(), "minutes": captions.minutes(self.cfg.captions), "uploads_today": sum(x["today"] for x in yts),
                "cap": sum(x["cap"] for x in yts), "channels": chans, "accounts": light, "now": now, "need": setups.need(self.cfg), "ai_since": w.get("ai_since"), "blind": w.get("blind"), "disk_low": w.get("disk_low"), "backup": janitor.backup_trouble(self.cfg), "stopped": posting.stopped(self.cfg),
                "unclear": self._unclear(accts), "ask_phone": not (Path(self.cfg.data_dir) / "phone.json").exists(), "phone_failed": ((ph := notify.phone_state(self.cfg))["on"] and ph["failed"] or {}).get("why"), "gone": len(growth.gone(self.store, now - 7 * 86400)), "news": _levels.news(self.store, now),
                "watermark": {"on": bool(self.cfg.watermark.enabled), "text": watermark.text_for(self.cfg, None) or ""}}

    def _unclear(self, accts: list[dict]) -> list[dict]:
        names = {a["id"]: a.get("name") or a["id"] for a in accts}
        return [{"id": r["clip_id"], "account": r["account_id"], "name": names[r["account_id"]], "platform": r["platform"], "title": r["title"] or r["clip_id"], "at": r["created_wall"]}
                for r in self.store.unclear() if r["account_id"] in names]

    def _do_there(self, clip, payload):
        """The user looked: the upload without an answer did arrive."""
        acct = accounts.get(self.cfg, str(payload.get("account") or ""))
        if not acct or not self.store.is_there(clip["id"], acct["id"], "", "", posting.legacy_channel(acct) if acct["platform"] == "youtube" else None):
            return self._err(409, "This clip changed just now. Load the page again.")
        self._json({"ok": True})

    def _post_phone(self, payload):
        try:
            self._json({"ok": True, **notify.phone_set(self.cfg, payload.get("on") is True, *(str(payload.get(k) or "") for k in ("url", "page", "tz", "night")))})
        except ValueError as e:
            self._err(400, str(e))

    def _api_clips(self, query: str):
        from urllib.parse import parse_qs
        status = (parse_qs(query).get("status") or ["pending"])[0]
        if status not in STATUS_TABS and status != "uploading":
            return self._err(400, "bad status")
        now, stored = time.time(), storage.names(self.cfg, "saved")
        d, plan, newest = self._counts(now, stored), {}, True
        if status == "pending":
            acct = min((a for a in accounts.list(self.cfg) if a.get("enabled", True)), key=lambda a: a["platform"] != "youtube", default=None)
            ranked = posting.queue(self.cfg, acct, self.store, now) if acct else [(c, 0, "") for c in sorted(self.store.list(status), key=lambda c: (-(c["score"] or 0), -(c["created_wall"] or 0)))]
            if acct and (pc := next((a["pace"] for a in d["accounts"] if a["id"] == acct["id"]), None)):       # what waits for the user's look and gets old, then in the order they go out, then the others
                plan, newest = posting.planned(self.cfg, acct, self.store, now, ranked, pc)
                look = {h["id"] for h in pc["hot"]}
                ranked.sort(key=lambda r: (r[0]["id"] not in look, plan.get(r[0]["id"], {}).get("at", math.inf)))
            elif not acct:
                plan = {c["id"]: {"why": "no account is connected and turned on"} for c, _pr, _reason in ranked}
            pairs = [(c, _public(c, now, storage.video_state(self.cfg, c, stored), reason, i + 1)) for i, (c, _pr, reason) in enumerate(ranked)]
        else:
            rows = self.store.list(status)
            key = "uploaded_wall" if status == "uploaded" else "created_wall"
            rows.sort(key=lambda c: -(c.get(key) or 0))
            pairs = [(c, _public(c, now, storage.video_state(self.cfg, c, stored))) for c in rows]
        for c, p in pairs:
            p["series"] = series.public(self.store, c)
        self._json({**d, "status": status, "plan": plan, "planning": not newest, "clips": self._with_posts(pairs, now)})

    def _api_saved(self):
        now, stored = time.time(), storage.names(self.cfg, "saved")
        usb = storage.status(self.cfg)
        pairs = [(c, _public(c, now, st)) for c, st in self._saved(stored)]
        for c, d in pairs:
            f = storage.server_file(self.cfg, c["id"]) if d["video_state"] == "server" else None
            # the space it takes, for the page
            d["video_bytes"] = f.stat().st_size if f else storage.space(c.get("video_bytes") or 0, usb["cluster"])
        clips = self._with_posts(pairs, now)
        self._json({**self._counts(now, stored), "status": "saved", "clips": clips,
                    "total_bytes": sum(d["video_bytes"] for d in clips), "storage": usb})

    @contextlib.contextmanager
    def _reading(self, clip_id: str):
        """Marks a video as being watched or downloaded, so it is not deleted meanwhile. Yields False while it is being deleted."""
        srv = self.server
        with srv.video_lock:
            ok = clip_id not in srv.deleting
            if ok:
                srv.reading[clip_id] = srv.reading.get(clip_id, 0) + 1
        try:
            yield ok
        finally:
            if ok:
                with srv.video_lock:
                    srv.reading[clip_id] -= 1
                    if not srv.reading[clip_id]:
                        del srv.reading[clip_id]

    def _post_saved_delete(self, payload):
        ids = payload.get("ids")
        if not isinstance(ids, list) or not 0 < len(ids) <= DELETE_MAX or not all(isinstance(i, str) and ID_RE.match(i) for i in ids):
            return self._err(400, f"choose 1 to {DELETE_MAX} videos")
        srv, ids = self.server, list(dict.fromkeys(ids))
        deleted, failed, freed = [], [], 0
        end = time.time() + DELETE_WAIT_S
        for i in ids:
            while True:
                with srv.video_lock:
                    free = i not in srv.reading and i not in srv.deleting
                    if free:
                        srv.deleting.add(i)
                if free or time.time() > end:
                    break
                time.sleep(0.05)
            if not free:
                failed.append({"id": i, "reason": "It is being watched or downloaded. Close the player and try again."})
                continue
            try:
                freed += janitor.delete_video(self.cfg, self.store, i)
                deleted.append(i)
            except (ValueError, storage.Unavailable) as e:
                failed.append({"id": i, "reason": str(e)})
            except OSError as e:
                failed.append({"id": i, "reason": f"The USB drive refused it: {e.strerror or e}"})
            finally:
                with srv.video_lock:
                    srv.deleting.discard(i)
        self._json({"ok": True, "deleted": deleted, "failed": failed, "freed": freed})

    def _with_posts(self, pairs, now: float) -> list[dict]:
        posts = self.store.posts_for_clips([c["id"] for c, _ in pairs])
        accts = accounts.list(self.cfg)
        live = [a for a in accts if a.get("enabled", True)]
        names = {a["id"]: a.get("name") or a["id"] for a in accts}
        waits = {a["id"]: accounts.runtime(self.cfg, a["id"]) for a in accts}
        for c, d in pairs:
            mine = posts.get(c["id"], [])
            d["posts"] = [{"account_id": p["account_id"], "account_name": names.get(p["account_id"], p["account_id"]),
                           "platform": p["platform"], "status": p["status"], "url": p.get("url") or "",
                           "error": _secrets.scrub(p.get("error") or ""), "thumb": posting.thumb_note(p, waits.get(p["account_id"]) or {}, now)} for p in mine]
            d["eligible_accounts"] = [a["id"] for a in live if posting.eligible(self.cfg, a, c, self.store, now, mine)[0]] \
                if c["status"] == "pending" else []
        return [d for _c, d in pairs]

    def _caption(self, clip_id: str):
        clip = self.store.get(clip_id) if ID_RE.match(clip_id) else None
        if not clip:
            return self._err(404, "no such clip")
        self._json({"caption": export.social_caption(clip, self.cfg)})

    def _media(self, clip_id: str, name: str, download: bool = False):
        if not ID_RE.match(clip_id) or name not in MEDIA_FILES:
            return self._err(404, "not found")
        if name != "clip.mp4":
            return self._send_media(clip_id, name, download)
        with self._reading(clip_id) as ok:
            return self._send_media(clip_id, name, download) if ok else self._err(404, "This video was deleted.")

    def _send_media(self, clip_id: str, name: str, download: bool):
        clip = self.store.get(clip_id)
        if not clip:
            return self._err(404, "not found")
        base = Path(self.cfg.clips_dir).resolve()
        if name == "clip.mp4":
            f = storage.clip_video(self.cfg, clip)
            if not f:
                return self._err(404, storage.no_video(self.cfg, clip))
        else:
            f = (base / clip_id / name).resolve()
            if f.parent.parent != base or not f.is_file():
                return self._err(404, "not found")
        if download and name == "clip.mp4" and watermark.text_for(self.cfg, None):
            try:  # the global watermark goes on downloads too (posts get each account's own text)
                w = Path(watermark.path_for(self.cfg, dict(clip, path=str(f)), None)).resolve()
                if w.is_file() and base in w.parents:
                    f = w
            except Exception as e:  # noqa: BLE001
                log.warning("watermark for download failed, sending the clean clip: %s", e)
        try:
            fh = open(f, "rb")
        except OSError:          # the drive was pulled out a moment ago
            return self._err(404, storage.no_video(self.cfg, clip))
        with fh:
            self._stream(clip, name, fh, download)

    def _stream(self, clip: dict, name: str, fh, download: bool):
        size = os.fstat(fh.fileno()).st_size
        ctype = MEDIA_FILES[name]
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:  # suffix range
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start >= size or start > end:
                return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
            code = 206
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "private, max-age=300")
        for k, v in SEC_HEADERS.items():
            self.send_header(k, v)
        if download:
            fn = re.sub(r'[^A-Za-z0-9._-]', "_", export.clip_filename(clip)) + ".mp4"
            self.send_header("Content-Disposition", f'attachment; filename="{fn}"')
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(256 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        except OSError:          # the player closed, or the drive was pulled out: too late for an error page
            left = 1
        if left:
            self.close_connection = True

    # -------- POST
    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def do_POST(self):
        try:
            if not self._gate(post=True):
                return
            if self.headers.get("X-Review") != "1":
                self.close_connection = True
                return self._err(403, "missing X-Review header")
            if not self._origin_ok():
                self.close_connection = True
                return self._err(403, "bad origin")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._err(400, "bad content-length")
            route = self.path.partition("?")[0]
            if n > (PLAYBOOK_MAX_BODY if route == "/api/playbook" else DELETE_MAX_BODY if route == "/api/saved/delete" else
                    CLIENT_SECRET_MAX_BODY if route == "/api/google/client-secret" else MAX_BODY):
                self.close_connection = True
                return self._err(413, "body too large")
            raw = self.rfile.read(n) if n else b""
            try:
                payload = json.loads(raw.decode() or "{}")
            except ValueError:
                return self._err(400, "invalid JSON")
            if not isinstance(payload, dict):
                return self._err(400, "JSON object expected")
            self._sync_cfg()
            if route == "/api/saved/delete":
                return self._post_saved_delete(payload)
            if route == "/api/phone":
                return self._post_phone(payload)
            if route == "/api/phone/test":
                why = notify.phone_test(self.cfg)
                return self._err(502, why) if why else self._json({"ok": True})
            if route == "/api/gone":
                growth.deleted_by_user(self.store)
                return self._json({"ok": True})
            if route == "/api/posting":
                if not isinstance(payload.get("stop"), bool):
                    return self._err(400, "stop must be true or false")
                posting.set_stopped(self.cfg, self.store, payload["stop"])
                return self._json({"ok": True, "stopped": posting.stopped(self.cfg)})
            if route == "/api/export":
                return self._do_export()
            if route == "/api/settings":
                return self._post_settings(payload)
            if route == "/api/streams":
                return self._post_streams(payload)
            if route == "/api/growth/undo":
                i = payload.get("id")
                return self._json(_growth.get(self.cfg, self.store)) if isinstance(i, int) and _levels.undo(self.store, i, cfg=self.cfg) else self._err(409, "This change is not in force any more.")
            if route == "/api/viewers":
                try:
                    return self._json(_viewers.post(self.cfg, payload))
                except ValueError as e:
                    return self._err(400, str(e))
            if route == "/api/viewers-setup":
                try:
                    return self._json(_setups.post(self.cfg, payload))
                except (ValueError, RuntimeError) as e:
                    return self._err(400, str(e))
            if route == "/api/names":
                return self._post_names(payload)
            if route == "/api/playbook":
                return self._post_playbook(payload)
            if route == "/api/vod":
                return self._post_vod(payload)
            if route == "/api/makers":
                try:
                    makers.again(self.cfg, self.store) if payload.get("again") is True else makers.remove(self.cfg, str(payload.get("remove") or ""))
                except ValueError as e:
                    return self._err(400, str(e))
                except OSError as e:
                    return self._err(500, f"could not save: {e.__class__.__name__}")
                return self._json({"ok": True, "makers": makers.view(self.cfg, self.store)})
            if route == "/api/import":
                return self._post_import(payload)
            if route.startswith("/api/gameplay"):
                return self._post_gameplay(route.removeprefix("/api/gameplay"), payload)
            if route.startswith("/api/trends/"):
                return self._post_trends(route, payload)
            mv = re.fullmatch(r"/api/vod/([^/]+)/cancel", route)
            if mv:
                return self._post_vod_cancel(mv.group(1))
            if route == "/api/ai/test":
                return review_accounts.post_ai_test(self)
            if route == "/api/google/client-secret":
                return review_accounts.post_client_secret(self, payload)
            if route == "/api/meta/connect":
                return review_accounts.meta_connect(self, payload)
            if route == "/api/instagram/add":
                return review_accounts.instagram_add(self, payload)
            m = re.fullmatch(r"/api/meta/([^/]+)/remove", route)
            if m:
                return review_accounts.meta_remove(self, m.group(1), payload)
            m = re.fullmatch(r"/api/accounts/([^/]+)(?:/(remove|test))?", route)
            if m:
                if m.group(2) == "remove":
                    return review_accounts.remove_account(self, m.group(1))
                if m.group(2) == "test":
                    return review_accounts.test_account(self, m.group(1))
                return review_accounts.post_account(self, m.group(1), payload)
            m = re.fullmatch(r"/api/keys/([^/]+?)(/remove)?", route)
            if m:
                return review_accounts.post_key(self, m.group(1), payload, bool(m.group(2)))
            m = re.fullmatch(r"/api/clips/([^/]+)/(post|post-ig|post-to|reject|restore|save|language|there)", route)
            if not m or not ID_RE.match(m.group(1)):
                return self._err(404, "not found")
            clip = self.store.get(m.group(1))
            if not clip:
                return self._err(404, "no such clip")
            getattr(self, "_do_" + m.group(2).replace("-", "_"))(clip, payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            log.exception("POST failed")
            self._err(500, DISK if getattr(e, "errno", None) in (errno.ENOSPC, errno.EDQUOT, errno.EROFS) else str(e))

    def _typed(self, clip, payload) -> bool:
        """What was typed in the card counts for every button that sends it. False = refused, and already answered."""
        if all(payload.get(k, clip.get(k) or "") == (clip.get(k) or "") for k in ("title", "description")):
            return True
        try:
            title, desc = _clean_text(payload, clip)
        except ValueError as e:
            self._err(400, str(e))
            return False
        if not save_text(self.store, clip["id"], title, desc):
            self._err(409, review_accounts.BUSY)
            return False
        return True

    def _do_language(self, clip, payload):
        """The user listened to a clip whose language was unclear, and it is right."""
        if not self._typed(clip, payload):
            return
        if not audience.confirm(self.store, clip["id"]):
            return self._err(409, "this clip has changed meanwhile")
        self._json({"ok": True})

    # -------- control panel: settings, streams, playbook, past streams
    def _watcher(self) -> dict:
        """Is `clipper watch` running? (data/status.json is rewritten every 15 s by its reporter.)"""
        try:
            st = json.loads((Path(self.cfg.data_dir) / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"running": False, "live": {}, "streams": None}
        running = time.time() - float(st.get("updated", 0) or 0) < 60
        live = {x.get("key"): x for x in st.get("live", []) if isinstance(x, dict)} if running else {}
        return {"running": running, "live": live, "streams": st.get("streams") if running else None, "ai_since": (st.get("ai") or {}).get("down_since") if running else None,
                "blind": st.get("blind") if running else None, "disk_low": bool(st.get("disk_low")) and running,
                "pid": st.get("pid"), "updated": st.get("updated")}

    def _connections(self) -> dict:
        """Connection state from the accounts registry: never a token, never a secret."""
        yt = []
        for a in accounts.list(self.cfg, "youtube"):
            st = accounts.state(self.cfg, a)
            yt.append({"name": posting.legacy_channel(a), "id": a["id"], "title": a.get("name"),
                       "state": "not_signed_in" if st == "not_connected" else "signed_in"})
        igs = accounts.list(self.cfg, "instagram")
        ig = {"connected": any(accounts.state(self.cfg, a) in ("connected", "error") for a in igs),
              "username": str((igs[0].get("handle") or igs[0].get("name") or "") if igs else "").lstrip("@"),
              "enabled": bool(getattr(self.cfg.instagram, "enabled", True))}
        return {"youtube": yt, "instagram": ig}

    def _get_settings(self):
        eff = C.load(self.cfg.path)
        base = C.load(self.cfg.path, overrides=False)
        over = C.read_settings_overrides()

        def pick(c):
            out = {}
            for path in C.SETTINGS_SCHEMA:
                sec, key = path.split(".", 1)
                out.setdefault(sec, {})[key] = getattr(getattr(c, sec), key, None)
            return out
        w = self._watcher()
        pack = niches.get(eff)
        top = int(pack.get("clip", "max_seconds", 90))
        self._json({"ok": True, "settings": pick(eff), "defaults": pick(base),
                    "longest": {"niche": pack.name, "seconds": top} if top > niches.clip_limits(eff, pack)[0] else None,       # None: the shortest clip is longer, then the niche has no say
                    "overrides": over, "from_override": sorted(p for p in C.SETTINGS_SCHEMA if C._get_path(over, p) is not None),
                    "connections": self._connections(), "minutes": captions.minutes(eff.captions),
                    "watcher": {"running": w["running"]}, "restart_paths": sorted(C.RESTART_PATHS)})

    def _get_niches(self):
        self._json({"ok": True, "default": niches.default_id(self.cfg), "packs": [p for p in niches.list_packs(self.cfg) if p["id"] == niches.default_id(self.cfg) or p["source"] != "user"
                                      or not niches.get(self.cfg, p["id"]).description.startswith("Made by Clipper")]})          # a setup needs its switch

    def _get_names(self):
        """The name list of the default niche (names.load), for Settings > Niches."""
        known = names.load(self.cfg, niches.get(self.cfg))
        self._json({"ok": True, "names": [{"name": n, "handle": names.handle(n, known), **{k: e[k] for k in ("kind", "spellings", "heard", "mention")}}
                                          for n, e in known.items()]})

    def _post_names(self, payload):
        """Add or change one name: what is sent replaces the old, the rest stays. {"off": true} takes it off the list."""
        name = " ".join(str(payload.get("name") or "").split())
        fields = {k: payload[k] for k in ("kind", "spellings", "heard", "mention", "off") if k in payload}
        if not 2 <= len(name) <= 40:
            return self._err(400, "a name has 2 to 40 characters")
        for k in ("spellings", "heard"):
            v = fields.get(k, [])
            if not isinstance(v, list) or len(v) > 20 or not all(isinstance(x, str) and 3 <= len(x.strip()) <= 60 for x in v):
                return self._err(400, "every spelling needs 3 to 60 characters, at most 20 of them")
        if not all(isinstance(fields.get(k, False), bool) for k in ("mention", "off")):
            return self._err(400, "mention and off must be true or false")
        if fields.get("kind", "creator") not in niches.NAME_KINDS:
            return self._err(400, "type must be one of " + ", ".join(niches.NAME_KINDS))
        known = names.load(self.cfg, niches.get(self.cfg))
        listed = niches.get(self.cfg).sec("names")
        name = names.exact(name, known) or names.same_name(name, listed)
        if not payload.get("off"):
            fields = {"off": False, **fields}
            if "spellings" in fields or name not in {**listed, **known}:
                sp, everyday = fields.get("spellings", []), (known.get(name) or listed.get(name) or {}).get("short") or []
                if not niches.phrase_rx([*sp, *everyday]).fullmatch(name):      # "Scout" alone is not safe to search for
                    sp = [name, *sp]
                fields["spellings"] = sp
        names.save(self.cfg, name, **fields)
        self._get_names()

    def _get_niche_playbook(self, niche_id):
        """Read-only view of one niche's live playbook (data/playbooks/<id>.md, seeded on first use)."""
        if not niches.exists(self.cfg, niche_id):
            return self._err(404, "no such niche")
        pack = niches.get(self.cfg, niche_id)
        text = niches.read_playbook(self.cfg, niche_id)
        self._json({"ok": True, "id": pack.id, "name": pack.name, "text": text, "chars": len(text),
                    "path": str(niches.playbook_path(self.cfg, niche_id))})

    def _post_settings(self, payload):
        patch = payload.get("settings") if isinstance(payload.get("settings"), dict) else payload
        nd = (patch.get("niche") or {}).get("default") if isinstance(patch.get("niche"), dict) else None
        if isinstance(nd, str) and nd.strip() and not niches.exists(self.cfg, nd):
            return self._err(400, f"unknown niche '{nd.strip()[:40]}'")
        try:
            r = C.update_settings(patch, self.cfg.path)
        except ValueError as e:
            return self._err(400, str(e))
        except OSError as e:
            log.error("settings not saved: %s", e)
            return self._err(500, DISK + " Nothing was changed.")
        self.server.stamp = None   # force this server to re-read next request
        self._propagate_old_settings(r["changed"])
        self._sync_cfg()
        fill.withdraw(self.cfg)
        running = self._watcher()["running"]
        if r["restart_needed"]:
            msg = "Saved. It works after Clipper restarts."
        elif running:
            msg = "Saved. It works in about 10 seconds."
        else:
            msg = "Saved. Clipper is stopped, so it works when Clipper runs again."
        if "ai.min_score" in r["changed"] and (a := next((a for a in accounts.list(self.cfg, "youtube") if a.get("mode") == "auto" and a.get("enabled", True)), None)):
            msg += " " + posting.forecast(self.cfg, a, self.store, time.time())
        self._json({"ok": True, "changed": r["changed"], "restart_needed": r["restart_needed"], "notes": r["notes"],
                    "live": running and not r["restart_needed"], "message": msg})

    OLD_KEY_MAP = {"youtube.autopost": ("youtube", "mode"), "instagram.autopost": ("instagram", "mode"),
                   "youtube.max_uploads_per_day": ("youtube", "limits", "posts_per_day"),
                   "instagram.max_posts_per_day": ("instagram", "limits", "posts_per_day"),
                   "youtube.min_score_autopost": ("youtube", "criteria", "min_score"),
                   "instagram.min_score_autopost": ("instagram", "criteria", "min_score"),
                   "instagram.min_minutes_between_posts": ("instagram", "limits", "min_gap_min")}

    def _propagate_old_settings(self, changed):
        """The Settings panel's old posting boxes keep working: a changed value is applied to every account of that
        platform (each account's own page is the better place now)."""
        eff = C.load(self.cfg.path)
        for path in changed:
            spec = self.OLD_KEY_MAP.get(path)
            if not spec:
                continue
            plat, group, *key = spec if len(spec) == 3 else (spec[0], spec[1])
            sec, k = path.split(".", 1)
            v = getattr(getattr(eff, sec), k)
            for a in accounts.list(self.cfg, plat):
                if group == "mode":
                    patch = {"mode": "auto" if v else "manual"}
                else:
                    patch = {group: {key[0]: v}}
                try:
                    accounts.update(self.cfg, a["id"], patch)
                except accounts.AccountError as e:
                    log.info("old setting %s not applied to %s: %s", path, a["id"], e)

    def _streams_view(self) -> dict:
        from .sources import parse_source
        entries, from_file = C.read_stream_entries(self.cfg)
        w = self._watcher()
        out = []
        for e in entries:
            try:
                src = parse_source(e["url"])
                key, plat, handle = src.key, src.platform, src.handle
            except ValueError:
                key, plat, handle = e["url"], "other", ""
            lv = w["live"].get(key) or {}
            out.append({"key": key, "url": e["url"], "name": e.get("name") or "", "lang": str(e.get("lang") or "en"),
                        "niche": niches.clean_id(e.get("niche")),
                        "star": bool(e.get("star", False)), "min_messages": e.get("min_messages"),
                        "enabled": bool(e.get("enabled", True)), "platform": plat, "handle": handle,
                        "live": (bool(lv) if w["running"] else None), "title": lv.get("title") or "", "game": lv.get("game") or "",
                        "auto": e.get("by") == "auto", "why": e.get("why") or "", "note": e.get("note") or "", "off_why": e.get("off_why") or ""})
        return {"ok": True, "streams": out, "scout": scout.view(self.cfg), "source": "streams.json" if from_file else "config.toml",
                "watcher": {"running": w["running"]}}

    def _get_streams(self):
        self._json(self._streams_view())

    def _waiting_of(self, key: str) -> list[str]:
        """Clips of a streamer that still wait and were not asked for one by one."""
        return [c["id"] for c in self.store.list("pending") if posting.streamer_key(c) == key and c.get("origin") != "tiktok"]

    def _post_streams(self, payload):
        action = payload.get("action")
        if action == "reject_waiting":
            n = sum(self.store.reject(i) for i in self._waiting_of(str(payload.get("key") or "")))
            return self._json({"ok": True, "n": n, "message": f"{n} waiting clip{'' if n == 1 else 's'} rejected."})
        try:
            if action == "find":
                return self._json({"ok": True, "found": scout.find(self.cfg, payload.get("text"))})
            for src in (payload, payload.get("changes") if isinstance(payload.get("changes"), dict) else {}):
                nv = niches.clean_id(src.get("niche")) if src.get("niche") is not None else ""
                if nv and not niches.exists(self.cfg, nv):
                    raise ValueError(f"unknown niche '{nv[:40]}'")
            if action == "add":
                fields = {k: payload[k] for k in ("name", "lang", "niche", "star", "min_messages") if k in payload}
                if "star" in fields and fields["star"] is None:
                    fields.pop("star")
                if fields.get("lang") in ("", None):
                    fields.pop("lang", None)
                e, gone = scout.change(self.cfg, self.store, "add", url=payload.get("url"), fields=fields)
                done = f"added {e.get('name') or e['url']}"
            elif action == "update":
                key = payload.get("key")
                if not isinstance(key, str) or not key:
                    raise ValueError("key is required")
                ch = payload.get("changes")
                if not isinstance(ch, dict):
                    raise ValueError("changes must be an object")
                e, gone = scout.change(self.cfg, self.store, "update", key, fields=ch)
                done = f"{scout._title(e)} is {'on' if e['enabled'] else 'off'}" if set(ch) == {"enabled"} else "saved"
            elif action == "delete":
                key = payload.get("key")
                if not isinstance(key, str) or not key:
                    raise ValueError("key is required")
                gone = scout.change(self.cfg, self.store, "delete", key)[1]
                done = "removed"
            else:
                raise ValueError("action must be find, add, update or delete")
        except ValueError as e:
            return self._err(400, str(e))
        except OSError as e:
            log.error("streamers not saved: %s", e)
            return self._err(500, DISK + " Nothing was changed.")
        self.server.stamp = None
        v = self._streams_view()
        off = action == "delete" or action == "update" and payload["changes"].get("enabled") is False
        left = self._waiting_of(payload["key"]) if off else []
        v["left"], v["left_part"] = len(left), any((s := series.of(self.store.get(i) or {})) and s["n"] > 1 for i in left)
        v["message"] = done[0].upper() + done[1:] + (". It works in about 10 seconds" if v["watcher"]["running"]
                               else ". It works when Clipper runs again") + (f". Taken out to make room: {gone}." if gone else ".")
        self._json(v)

    # playbook
    def _playbook_path(self) -> Path | None:
        """The default niche's live playbook (the one most clips use; other niches are read-only in Settings > Niches)."""
        return niches.playbook_path(self.cfg, niches.default_id(self.cfg))

    def _backup_dir(self) -> Path:
        from . import trends
        return trends.backup_dir(self.cfg)

    def _get_playbook(self):
        p = self._playbook_path()
        if p is None:
            return self._err(409, "no playbook_file is set under [ai] in config.toml")
        try:
            text = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        except OSError as e:
            return self._err(500, f"cannot read the playbook: {e.__class__.__name__}")
        backups = sorted((b.name for b in self._backup_dir().glob("playbook-*.md")), reverse=True)[:10]
        from . import trends
        self._json({"ok": True, "text": text, "chars": len(text), "path": str(p), "backups": backups,
                    "prompt_limit": 3500, "titles": trends.load_titles(self.cfg, niches.default_id(self.cfg)).get("note", "")})

    def _post_playbook(self, payload):
        p = self._playbook_path()
        if p is None:
            return self._err(409, "no playbook_file is set under [ai] in config.toml")
        text = payload.get("text")
        if not isinstance(text, str):
            return self._err(400, "text must be a string")
        if "\x00" in text:
            return self._err(400, "text contains an invalid character")
        if len(text) > PLAYBOOK_MAX_CHARS:
            return self._err(400, f"playbook too long ({len(text)} characters, max {PLAYBOOK_MAX_CHARS})")
        text = text.replace("\r\n", "\n")
        backup = None
        try:
            if p.exists():
                bd = self._backup_dir()
                bd.mkdir(parents=True, exist_ok=True)
                backup = bd / time.strftime("playbook-%Y%m%d-%H%M%S.md")
                n = 1
                while backup.exists():
                    backup = bd / time.strftime(f"playbook-%Y%m%d-%H%M%S-{n}.md")
                    n += 1
                backup.write_bytes(p.read_bytes())
            from . import trends
            trends.remember(self.cfg)
            C.write_text_atomic(p, text)
        except OSError as e:
            return self._err(500, f"could not save the playbook: {e.__class__.__name__}")
        note = "" if len(text.strip()) <= 3500 else f" The AI reads only the first 3500 characters ({len(text.strip())} written)."
        self._json({"ok": True, "message": "Saved. The next clip uses it." + note,
                    "backup": backup.name if backup else None, "chars": len(text)})

    # trend radar (clipper/trends.py): the Trends section of the settings panel
    def _get_trends(self):
        from . import tags, trends
        tc = self.cfg.trends
        prop = trends.load_proposal(self.cfg)
        out = {"ok": True, "latest": trends.load_latest(self.cfg), "watchlist": trends.load_watchlist(self.cfg),
               "proposal": prop, "has_api_key": trends.has_api_key(self.cfg),
               "next_run": trends.next_run(self.cfg),
               "running": trends.bg_active() or trends.is_running(self.cfg),
               "watcher": {"running": self._watcher()["running"]},
               "settings": {"enabled": bool(tc.enabled), "mode": tc.mode, "run_at": tc.run_at,
                            "max_watchlist": tc.max_watchlist, "api_daily_budget": int(tc.api_daily_budget),
                            "planner": tc.planner, "max_queries": int(tc.max_queries)},
               "quota": trends.quota_status(self.cfg),
               "backups": len(trends.list_backups(self.cfg)), "playbook_current": None, "tags": tags.view(self.cfg)}
        if prop:
            out["playbook_current"] = trends.read_playbook(self.cfg)
        self._json(out)

    def _post_trends(self, route, payload):
        from . import trends
        try:
            if route == "/api/trends/run":
                if not trends.start_background(self.cfg, self.store):
                    return self._err(409, "An update is already running.")
                return self._json({"ok": True, "message": "Update started. It takes about a minute.", "running": True})
            if route == "/api/trends/proposal":
                action = payload.get("action")
                if action == "apply":
                    r = trends.apply_proposal(self.cfg)
                    return self._json({"ok": True, "message": "Changes used. The next clip follows them.", "latest": r})
                if action == "discard":
                    r = trends.discard_proposal(self.cfg)
                    return self._json({"ok": True, "message": "Changes thrown away.", "latest": r})
                return self._err(400, "action must be apply or discard")
            if route == "/api/trends/revert":
                r = trends.revert(self.cfg)
                return self._json({"ok": True, "message": "The previous version is back.", **r})
            if route == "/api/trends/tags":
                from . import tags
                t = tags.set_rule(self.cfg, payload.get("tag") or "", payload.get("action"))
                return self._json({"ok": True, "message": {"block": f"#{t} is blocked", "always": f"#{t} is used when it is true for the clip"}.get(payload.get("action"), f"#{t} follows the trends again"), "tags": tags.view(self.cfg)})
            if route == "/api/trends/watch":
                if isinstance(payload.get("add"), str):
                    row = trends.add_watch(self.cfg, payload["add"], payload.get("setter") is True)
                    return self._json({"ok": True, "message": "Added.", "row": row,
                                       "watchlist": trends.load_watchlist(self.cfg)})
                if isinstance(payload.get("remove"), str):
                    trends.remove_watch(self.cfg, payload["remove"])
                    return self._json({"ok": True, "message": "Removed.",
                                       "watchlist": trends.load_watchlist(self.cfg)})
                return self._err(400, "give add or remove")
        except trends.TrendBusy as e:
            return self._err(409, str(e))
        except ValueError as e:
            return self._err(400, str(e))
        except OSError as e:
            return self._err(500, f"could not save: {e.__class__.__name__}")
        self._err(404, "not found")

    # past streams (clipper/vod.py, built separately: imported lazily)
    @staticmethod
    def _vod_module():
        try:
            from . import vod
            for fn in ("submit", "list_jobs", "cancel"):
                if not hasattr(vod, fn):
                    return None
            return vod
        except ImportError:
            return None

    @staticmethod
    def _plain(o):
        if isinstance(o, dict):
            return o
        try:
            import dataclasses
            if dataclasses.is_dataclass(o):
                return dataclasses.asdict(o)
        except Exception:  # noqa: BLE001
            pass
        return {k: v for k, v in getattr(o, "__dict__", {}).items() if not k.startswith("_")}

    def _get_vod(self):
        vod = self._vod_module()
        if vod is None:
            return self._json({"ok": True, "available": False, "jobs": [],
                               "message": "Past-stream clipping not installed yet"})
        try:
            jobs = [self._plain(j) for j in (vod.list_jobs(self.cfg, None) or []) if self._plain(j).get("kind") != "gameplay"]
        except Exception as e:  # noqa: BLE001
            log.exception("vod.list_jobs failed")
            return self._err(500, f"could not list jobs: {e.__class__.__name__}: {e}")
        self._json({"ok": True, "available": True, "jobs": jobs, "makers": makers.view(self.cfg, self.store)})

    @staticmethod
    def _clean_hms(v, label):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        s = str(v).strip()
        if not re.fullmatch(r"\d{1,3}(:[0-5]?\d){0,2}", s):
            raise ValueError(f"{label} must look like hh:mm:ss (or mm:ss, or seconds)")
        parts = [int(x) for x in s.split(":")]
        sec = 0
        for x in parts:
            sec = sec * 60 + x
        return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}", sec

    def _post_vod(self, payload):
        vod = self._vod_module()
        if vod is None:
            return self._err(501, "Past-stream clipping not installed yet")
        try:
            url = payload.get("url")
            if not isinstance(url, str):
                raise ValueError("paste the link of the past stream")
            url = url.strip()
            from urllib.parse import urlparse
            u = urlparse(url)
            host = (u.hostname or "").lower()
            if u.scheme not in ("http", "https") or not any(host == h or host.endswith("." + h) for h in VOD_HOSTS):
                raise ValueError("paste a YouTube video, Twitch VOD or Kick video link (http or https)")
            if len(url) > 400:
                raise ValueError("link is too long")
            f = C.clean_stream_fields({k: payload[k] for k in ("name", "lang", "niche") if k in payload and payload[k] not in (None, "")})
            if f.get("niche") and not niches.exists(self.cfg, f["niche"]):
                raise ValueError(f"unknown niche '{f['niche'][:40]}'")
            st, en = self._clean_hms(payload.get("start"), "start"), self._clean_hms(payload.get("end"), "end")
            if st and en and st[1] >= en[1]:
                raise ValueError("end must be after start")
            mc = payload.get("max_clips", 10)
            if mc in (None, ""):
                mc = 10
            if isinstance(mc, bool) or not isinstance(mc, (int, float)) or int(mc) != mc or not 1 <= mc <= 50:
                raise ValueError("max clips must be a whole number from 1 to 50")
        except ValueError as e:
            return self._err(400, str(e))
        try:
            res = vod.submit(self.cfg, url, name=f.get("name"), lang=f.get("lang", "en"),
                             start=st[0] if st else None, end=en[0] if en else None, max_clips=int(mc),
                             niche=f.get("niche"))
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("vod.submit failed")
            return self._err(500, f"could not queue the job: {e.__class__.__name__}: {e}")
        job = self._plain(res) if isinstance(res, (dict,)) or hasattr(res, "__dict__") else {"id": res}
        running = self._watcher()["running"]
        first = (vod.get_job(self.cfg, str(job.get("id"))) or {}).get("waits_for")
        of = f" of {first['streamer']}" if first and first["streamer"] else ""
        self._json({"ok": True, "job": job,
                    "message": f"Queued. Your job waits for the past stream{of} that Clipper added by itself. "
                               "To start yours now, cancel that one in the list below." if first
                    else "Queued. The running clipper will pick it up." if running
                    else "Added. Clipper is stopped, so it waits until Clipper runs again."})

    def _post_import(self, p: dict):
        try:
            jid = imports.submit(self.cfg, self.store, p.get("url"), p.get("permission") is True, p.get("post") is True, str(p.get("account") or ""))
        except imports.Refused as e:
            return self._err(409 if isinstance(e, imports.Duplicate) else 400, str(e))
        self._json({"ok": True, "id": jid, "message": "Added. The clip will be in Up next in a few minutes." if self._watcher()["running"]
                    else "Added. Clipper is not running, so it waits until you start it."})

    def _post_vod_cancel(self, job_id):
        vod = self._vod_module()
        if vod is None:
            return self._err(501, "Past-stream clipping not installed yet")
        if not JOB_ID_RE.match(job_id):
            return self._err(400, "bad job id")
        try:
            res = vod.cancel(self.cfg, job_id)
        except (KeyError, ValueError) as e:
            return self._err(404, f"no such job ({e})")
        except Exception as e:  # noqa: BLE001
            log.exception("vod.cancel failed")
            return self._err(500, f"could not cancel: {e.__class__.__name__}: {e}")
        self._json({"ok": True, "id": job_id, "result": res if isinstance(res, (bool, str, int, type(None))) else str(res)})

    # gameplay library (clipper/gameplay.py)
    def _gameplay_file(self, name: str, kind: str):
        """A piece from the USB drive or a video's small picture. The name must be in the database."""
        table = "gameplay_pieces" if kind == "mp4" else "gameplay_sources"
        if not self.store._run(f"SELECT 1 FROM {table} WHERE id=?", (name,), "one"):
            return self._err(404, "not found")
        try:
            fh = gameplay.open_piece(self.cfg, name) if kind == "mp4" else open(gameplay.picture(self.cfg, name), "rb")
        except OSError:
            return self._err(404, "This video cannot be opened. Check the USB drive.")
        with fh:
            self._stream({}, "clip.mp4" if kind == "mp4" else "thumb.jpg", fh, False)

    def _post_gameplay(self, what: str, p: dict):
        i, action = str(p.get("id") or ""), p.get("action")
        out: dict = {}
        try:
            if what == "":
                links = p.get("links")
                if not isinstance(links, list):
                    raise ValueError("Paste at least one YouTube link.")
                out = gameplay.submit(self.cfg, self.store, links, str(p.get("category")), p.get("permission") is True)
            elif (what, action) == ("/job", "retry"):
                gameplay.retry(self.cfg, i, p.get("permission") is True)
            elif (what, action) == ("/job", "cancel"):
                self._vod_module().cancel(self.cfg, i)
            elif (what, action) == ("/job", "dismiss"):
                gameplay.dismiss(self.cfg, i)
            elif (what, action) == ("/source", "remove"):
                out = {"freed": gameplay.remove_source(self.cfg, self.store, i)}
            elif (what, action) == ("/source", "position"):
                gameplay.set_position(self.store, i, p.get("position"))
            elif what == "/finder":
                out = finder.act(self.cfg, self.store, p)
            elif what == "/piece":
                out = {"freed": gameplay.set_piece(self.cfg, self.store, i, action)}
            else:
                return self._err(404, "not found")
        except ValueError as e:
            return self._err(400, str(e))
        self._json({"ok": True, **out})

    def _do_export(self):
        paths = export.export_clips(self.cfg, self.store, None)
        folder = str(paths[0].parent) if paths else str(export.default_dest())
        self._json({"ok": True, "count": len(paths), "folder": folder})

    def _do_save(self, clip, payload):
        try:
            title, desc = _clean_text(payload, clip)
        except ValueError as e:
            return self._err(400, str(e))
        if not save_text(self.store, clip["id"], title, desc):
            return self._err(409, review_accounts.BUSY)
        self._json({"ok": True, "id": clip["id"], "title": title})

    def _do_reject(self, clip, payload):
        if clip["status"] not in ("pending", "failed"):
            return self._err(409, f"cannot reject a {clip['status']} clip")
        if not self.store.reject(clip["id"]):
            return self._err(409, review_accounts.BUSY)
        self._json({"ok": True, "id": clip["id"], "status": "rejected"})

    def _do_restore(self, clip, payload):
        if clip["status"] not in ("rejected", "failed"):
            return self._err(409, f"cannot restore a {clip['status']} clip")
        if not storage.clip_video(self.cfg, clip):
            return self._err(409, storage.no_video(self.cfg, clip))
        if self.store.same_moment(clip["id"]):
            return self._err(409, "This moment is already in another video that is posted or waits to be posted.")
        if not self._typed(clip, payload):
            return
        if not self.store.restore(clip["id"]):
            return self._err(409, "This clip changed just now. Try again.")
        self._json({"ok": True, "id": clip["id"], "status": "pending"})

    def _do_post_ig(self, clip, payload):
        """Compatibility alias: post to the first Instagram account (async; the page follows ig_status)."""
        review_accounts.legacy_post_ig(self, clip, payload, save_text, _clean_text)

    def _do_post(self, clip, payload):
        """Compatibility alias: post to the clip's YouTube account (waits for the upload, like it always did)."""
        review_accounts.legacy_post(self, clip, payload, save_text, _clean_text, POSTABLE)

    def _do_post_to(self, clip, payload):
        review_accounts.post_to(self, clip, payload, save_text, _clean_text)


class ReviewServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, cfg, store, ui_key: str | None = None):
        super().__init__(addr, Handler)
        self.cfg = cfg
        self.store = store
        self.ui_key = ui_key or load_ui_key(cfg)
        self.stamp = C.override_stamp()
        self.video_lock = threading.Lock()
        self.reading: dict[str, int] = {}      # clip id -> open players and downloads
        self.deleting: set[str] = set()

    def _watcher_running(self) -> bool:
        try:
            st = json.loads((Path(self.cfg.data_dir) / "status.json").read_text(encoding="utf-8"))
            return time.time() - float(st.get("updated", 0) or 0) < 60
        except (OSError, ValueError):
            return False

    def handle_error(self, request, client_address):
        # Browsers drop video connections all the time (seeking, scrolling past a player): not an error.
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def make_server(cfg, port: int = 8765, rotate_key: bool = False) -> ReviewServer:
    """Build (but do not start) the server; bound to 127.0.0.1 only. port=0 picks a free port."""
    store = Store(cfg.db_path)
    try:
        accounts.migrate_if_needed(cfg, store)
    except Exception:  # noqa: BLE001
        log.exception("accounts migration failed (the page still opens)")
    return ReviewServer(("127.0.0.1", port), cfg, store, load_ui_key(cfg, rotate=rotate_key))


def shown(url: str) -> str:
    """The link for the terminal. In a log file or the system log the key is left out: it opens the whole page."""
    return url if sys.stdout.isatty() else url.split("?key=")[0] + "?key=(see data/ui_key)"


def serve(cfg, port: int = 8765, open_browser: bool = True, rotate_key: bool = False) -> int:
    srv = make_server(cfg, port, rotate_key=rotate_key)
    threading.Thread(target=notify.watch_the_watcher, args=(cfg, threading.Event()), daemon=True, name="watch-the-watcher").start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/?key={srv.ui_key}"
    print(f"Elemente Clipper review page: {shown(url)}  (Ctrl+C to stop)")
    print("Open exactly this link (it holds your access key). The key is stored in data/ui_key.")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nstopping review server")
    finally:
        srv.server_close()
    return 0


# own mark: a play sign cut in two (page header and tab icon)
MARK = "<path d='M2 1.2 8 4.5 5 13.2 2 14.8z'/><path d='M10.2 5.7 14.6 8 7.4 11.9z'/>"
ICON = "data:image/svg+xml," + quote(f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='#8d7dff'>{MARK}</svg>", safe="/:=' ")
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Elemente Clipper</title>
<link rel="icon" href="@@ICON@@">
<script>try{const t=localStorage.getItem("reviewTheme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}</script>
<style>
/* Dark is the base; light follows the system or the button. Colours are those of the server dashboard. */
:root{color-scheme:dark;
 --bg:#0f0f12;--panel:#1a1a1f;--sunk:#141418;--field:#141418;--chip:#2d2d34;--btn:#34343c;--btn-ink:#f5f5f7;
 --line:#2d2d34;--line2:#24242a;--edge:#6f6f7a;--txt:#f5f5f7;--dim:#b9b9c0;
 --acc:#8d7dff;--acc-ink:#0f0f12;--acc-text:#a99dff;--acc-bg:#26233f;
 --ok:#0aac23;--ok-bg:#12381c;--ok-ink:#6fdc85;--bad:#dc3c3d;--bad-bg:#3b1719;--bad-ink:#ff9a9b;
 --warn:#fbb315;--warn-bg:#3a2b08;--warn-ink:#ffd06b;--sel:#26233f;--vio-bg:#26233f;--vio-ink:#cfc6ff;
 --fire:#d9682f;--fire-ink:#0f0f12;--muted-fill:#55555e;--hdr:#0f0f12E6;--shadow:0 18px 48px #000000b3,0 2px 6px #00000080;
 --radius-sm:7px;--radius:10px;--radius-lg:14px;
 --f-ui:Roboto,system-ui,"Segoe UI",sans-serif;--f-disp:var(--f-ui)}
:root[data-theme="light"]{color-scheme:light;
 --bg:#f3f3f5;--panel:#ffffff;--sunk:#f3f3f5;--field:#ffffff;--chip:#e4e4ea;--btn:#e4e4ea;--btn-ink:#17171b;
 --line:#e2e2e7;--line2:#ececf0;--edge:#82828c;--txt:#17171b;--dim:#55555e;
 --acc:#5c46dd;--acc-ink:#ffffff;--acc-text:#5c46dd;--acc-bg:#e6e4fb;
 --ok:#0aac23;--ok-bg:#d9f5e0;--ok-ink:#0b6b28;--bad:#dc3c3d;--bad-bg:#fde3e3;--bad-ink:#a3191b;
 --warn:#fbb315;--warn-bg:#fff0cc;--warn-ink:#7a5000;--sel:#e6e4fb;--vio-bg:#e6e4fb;--vio-ink:#4a37c0;
 --fire:#c2541d;--fire-ink:#ffffff;--muted-fill:#55555e;--hdr:#f3f3f5E8;--shadow:0 18px 48px #17171b29,0 2px 6px #17171b1a}
@media (prefers-color-scheme:light){:root:not([data-theme="dark"]){color-scheme:light;
 --bg:#f3f3f5;--panel:#ffffff;--sunk:#f3f3f5;--field:#ffffff;--chip:#e4e4ea;--btn:#e4e4ea;--btn-ink:#17171b;
 --line:#e2e2e7;--line2:#ececf0;--edge:#82828c;--txt:#17171b;--dim:#55555e;
 --acc:#5c46dd;--acc-ink:#ffffff;--acc-text:#5c46dd;--acc-bg:#e6e4fb;
 --ok:#0aac23;--ok-bg:#d9f5e0;--ok-ink:#0b6b28;--bad:#dc3c3d;--bad-bg:#fde3e3;--bad-ink:#a3191b;
 --warn:#fbb315;--warn-bg:#fff0cc;--warn-ink:#7a5000;--sel:#e6e4fb;--vio-bg:#e6e4fb;--vio-ink:#4a37c0;
 --fire:#c2541d;--fire-ink:#ffffff;--muted-fill:#55555e;--hdr:#f3f3f5E8;--shadow:0 18px 48px #17171b29,0 2px 6px #17171b1a}}
*{box-sizing:border-box}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 var(--f-ui);-webkit-font-smoothing:antialiased}
button,input,select,textarea{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
a{color:var(--acc-text)}
/* ---------- header */
body>header{position:sticky;top:0;z-index:5;background:var(--hdr);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.hrow{display:flex;align-items:center;gap:4px 22px;flex-wrap:wrap;padding:10px 20px 0;max-width:1560px;margin:0 auto}
.brand{display:flex;align-items:center;gap:9px;flex:none;padding-bottom:10px}
.logo{width:22px;height:22px;color:var(--acc);flex:none}
.brand .wm{font-family:var(--f-disp);font-weight:700;font-size:19px;letter-spacing:-.01em}
.tabs{display:flex;gap:2px;flex-wrap:wrap;align-self:flex-end}
.tab{background:none;border:0;border-bottom:2px solid transparent;color:var(--dim);padding:8px 10px 10px;cursor:pointer;font-size:14px;font-weight:500;display:inline-flex;gap:7px;align-items:center}
.tab:hover{color:var(--txt)}
.tab.on{color:var(--txt);border-bottom-color:var(--acc);font-weight:600}
.tab b{font-weight:600;font-size:12px;background:var(--chip);color:var(--dim);border-radius:999px;padding:0 7px;min-width:22px;text-align:center;font-variant-numeric:tabular-nums}
.tab.on b{background:var(--acc-bg);color:var(--acc-text)}
.hact{margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding-bottom:10px}
.hbtn{background:var(--panel);border:1px solid var(--line);color:var(--txt);padding:6px 13px;border-radius:999px;cursor:pointer;font-size:13px;font-weight:500;display:inline-flex;align-items:center;gap:6px}
.hbtn:hover{border-color:var(--dim)}
.hbtn.on{background:var(--acc);border-color:var(--acc);color:var(--acc-ink)}
.hbtn:disabled{opacity:.55;cursor:default}
.hbtn.icon{padding:6px;width:32px;height:32px;justify-content:center}
.hbtn.icon svg{width:16px;height:16px}
.tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;padding:10px 20px;border-top:1px solid var(--line2);max-width:1560px;margin:0 auto}
#q{flex:1 1 240px;min-width:0;background:var(--field);border:1px solid var(--line);border-radius:999px;padding:7px 14px 7px 34px;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='none' stroke='%238a91ab' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='7' cy='7' r='5'/%3E%3Cpath d='m11 11 3.5 3.5'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:12px 50%}
#q:focus{outline:2px solid var(--acc);outline-offset:0;border-color:transparent}
.tools select{background:var(--field);border:1px solid var(--line);border-radius:999px;padding:6px 10px;font-size:13px;max-width:200px;cursor:pointer}
.qf{display:inline-flex;gap:6px;flex-wrap:wrap}
.filt{background:none;border:1px solid var(--line);color:var(--dim);padding:5px 12px;border-radius:999px;cursor:pointer;font-size:13px;font-weight:500}
.filt:hover{color:var(--txt);border-color:var(--dim)}
body.cp .tab.on{color:var(--dim);border-color:transparent;font-weight:inherit}body.cp .tab.on b{background:var(--chip);color:var(--dim)}
#flt{display:none;align-items:center}
.filt.on{background:var(--acc-bg);border-color:var(--acc);color:var(--acc-text)}
#shown{color:var(--dim);font-size:12px;font-variant-numeric:tabular-nums;margin-left:auto}
button.clr{background:none;border:0;color:var(--acc-text);cursor:pointer;font-size:12px;padding:0;font-weight:600}
.seg2{display:inline-flex;background:var(--sunk);border:1px solid var(--line);border-radius:999px;padding:2px;flex:none}
.seg2 button{border:0;background:none;color:var(--dim);padding:4px 13px;font-size:13px;font-weight:600;cursor:pointer;border-radius:999px}
.seg2 button.on{background:var(--panel);color:var(--txt);box-shadow:0 1px 3px #0003}
/* ---------- clip list */
main{padding:20px;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,600px),1fr));gap:18px;max-width:1560px;margin:0 auto}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg);overflow:hidden;display:grid;grid-template-columns:minmax(160px,200px) 1fr;min-width:0}
.card.banger{border-color:var(--fire)}
.parts{display:grid;gap:12px;min-width:0;border:1px solid var(--line);border-radius:var(--radius-lg);padding:12px}
.parts h3{margin:0;font-size:1rem}.parts p{margin:4px 0 0}
.card.sens{border-color:var(--warn)}
.media{background:#000;display:flex;align-items:flex-start;justify-content:center}
.vid{aspect-ratio:9/16;background:#000;width:100%;display:block;object-fit:contain;position:sticky;top:120px}
.novid{aspect-ratio:9/16;width:100%;display:flex;align-items:center;justify-content:center;text-align:center;padding:12px;color:var(--dim);background:var(--sunk);font-size:13px}
.body{padding:14px 16px;display:flex;flex-direction:column;gap:10px;min-width:0}
.top{display:flex;gap:12px;align-items:flex-start;justify-content:space-between}
.meta{display:flex;flex-wrap:wrap;gap:3px 12px;color:var(--dim);font-size:12.5px;align-items:center;min-width:0}
.meta .who{color:var(--txt);font-weight:600;font-size:14px}
.score{flex:none;text-align:right;line-height:1;cursor:help}
.score b{display:block;font-family:var(--f-disp);font-weight:700;font-size:30px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.score small{display:block;color:var(--dim);font-size:11.5px;margin-top:4px;white-space:nowrap}
.score i{display:block;height:3px;border-radius:2px;margin:6px 0 0 auto;width:44px;background:var(--chip);overflow:hidden}
.score i::after{content:"";display:block;height:100%;width:var(--w);background:var(--c)}
.tags{display:flex;flex-wrap:wrap;gap:5px}
.chip{background:var(--chip);border-radius:var(--radius-sm);padding:1px 8px;color:var(--txt);font-size:12px}
.fire{background:var(--fire);color:var(--fire-ink);border-radius:var(--radius-sm);padding:1px 8px;font-weight:600;font-size:12px}
.chip.nichec{background:var(--vio-bg);color:var(--vio-ink)}
.chip.brainc{background:var(--acc-bg);color:var(--acc-text);font-weight:600}
.warnb{background:var(--warn-bg);border:1px solid var(--warn);color:var(--warn-ink);border-radius:var(--radius);padding:7px 10px;font-weight:600;font-size:13px}
.ttl{font-family:var(--f-disp);font-weight:600;font-size:17px;line-height:1.3;overflow-wrap:anywhere}
.tw{position:relative}
textarea.t{display:block;min-height:0;resize:none;overflow:hidden;field-sizing:content;width:100%;background:transparent;border:1px solid transparent;border-radius:var(--radius-sm);padding:4px 6px;margin:0 -7px;width:calc(100% + 14px);font-family:var(--f-disp);font-weight:600;font-size:17px;line-height:1.3;color:var(--txt)}
textarea.t:hover{border-color:var(--line)}
textarea.t:focus{outline:0;border-color:var(--acc);background:var(--field)}
.cnt{position:absolute;right:0;top:-16px;font-size:11px;color:var(--dim);opacity:0;transition:opacity .15s}
.tw:focus-within .cnt{opacity:1}.cnt.warn,.cnt.over{position:static;display:block;text-align:right;opacity:1}.cnt.warn{color:var(--warn-ink)}.cnt.over{color:var(--bad-ink)}
.reason{color:var(--dim);font-size:13px}
.when{color:var(--acc-text);background:var(--acc-bg);border-radius:var(--radius-sm);padding:4px 8px;font-size:13px;font-weight:600;font-variant-numeric:tabular-nums;align-self:flex-start}
.held{color:var(--warn-ink);background:var(--warn-bg);border-radius:var(--radius-sm);padding:4px 8px;font-size:12px;align-self:flex-start}
.err{color:var(--bad-ink);background:var(--bad-bg);border-radius:var(--radius-sm);padding:5px 8px;font-size:12px;word-break:break-word}
.sensech{display:flex;flex-wrap:wrap;gap:5px}
button.sn{border:1px solid var(--line);background:none;color:var(--txt);border-radius:999px;padding:2px 10px 2px 8px;font-size:12px;cursor:pointer;display:inline-flex;gap:5px;align-items:center}
button.sn::before{content:"";width:0;height:0;border-left:6px solid var(--acc);border-top:4px solid transparent;border-bottom:4px solid transparent}
button.sn:hover{border-color:var(--acc);background:var(--acc-bg)}
button.sn .tm{color:var(--dim);font-variant-numeric:tabular-nums}
.more-info{display:flex;flex-direction:column;border-top:1px solid var(--line2)}
.more-info details{border-bottom:1px solid var(--line2)}
.more-info summary{cursor:pointer;list-style:none;padding:8px 0;font-size:13px;color:var(--dim);display:flex;gap:8px;align-items:center}
.more-info summary::-webkit-details-marker{display:none}
.more-info summary::before{content:"";width:6px;height:6px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:rotate(-45deg);transition:transform .15s;flex:none;margin:0 2px}
.more-info details[open]>summary::before{transform:rotate(45deg)}
.more-info summary:hover{color:var(--txt)}
.more-info summary .s{color:var(--txt);font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.more-info details>div,.more-info details>textarea{margin-bottom:10px}
.brain{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px 14px}
.bz{display:grid;grid-template-columns:auto 1fr auto;gap:6px;align-items:center;font-size:12px;color:var(--dim);cursor:help;min-width:0}
.bz .bt{height:5px;border-radius:3px;background:var(--chip);overflow:hidden;min-width:18px}
.bz .bt i{display:block;height:100%;border-radius:3px}
.bz b{color:var(--txt);font-weight:600;font-variant-numeric:tabular-nums;min-width:1.6em;text-align:right}
textarea{width:100%;background:var(--field);border:1px solid var(--line);border-radius:var(--radius);padding:9px 10px;min-height:110px;resize:vertical;line-height:1.45}
textarea:focus{outline:2px solid var(--acc);outline-offset:0;border-color:transparent}
.pchips{display:flex;flex-wrap:wrap;gap:6px}
.links{display:flex;flex-direction:column;gap:6px;background:var(--ok-bg);border-radius:var(--radius);padding:8px}
.lk{display:grid;grid-template-columns:auto minmax(0,auto) minmax(0,1fr) auto;gap:8px;align-items:center;font-size:12.5px;min-width:0}
.lk .pb{font-size:11px;font-weight:600;color:#fff;border-radius:var(--radius-sm);padding:1px 7px;background:var(--muted-fill)}
.lk .pb.youtube{background:#d33}.lk .pb.instagram{background:#833ab4}
.lk .ln{color:var(--ok-ink);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:140px}
.lk .u{color:var(--txt);padding:4px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;font-variant-numeric:tabular-nums}
button.cpy{border:1px solid var(--line);background:var(--panel);color:var(--txt);border-radius:999px;padding:3px 12px;font-size:12px;font-weight:600;cursor:pointer}
button.cpy:hover{border-color:var(--ok)}button.cpy.done{background:var(--ok);border-color:var(--ok);color:#0f0f12}
button.cpy.all{align-self:flex-start;background:none;border-color:transparent;color:var(--ok-ink);padding:2px 4px;text-decoration:underline;text-underline-offset:3px}
.pchip{display:inline-flex;align-items:center;gap:5px;background:var(--chip);border-radius:999px;padding:2px 10px;color:var(--txt);font-size:12px;text-decoration:none;max-width:100%}
.pchip.ok{background:var(--ok-bg);color:var(--ok-ink)}.pchip.bad{background:var(--bad-bg);color:var(--bad-ink);cursor:help}.pchip.wait{background:var(--warn-bg);color:var(--warn-ink)}
.pchip .pn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:160px}
.spin{display:inline-block;width:10px;height:10px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:spn .8s linear infinite}
@keyframes spn{to{transform:rotate(360deg)}}
.row{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:auto;padding-top:2px}
button.b,a.lnk{border:1px solid transparent;border-radius:var(--radius);padding:8px 12px;font-weight:600;font-size:13.5px;cursor:pointer;color:var(--btn-ink);background:var(--btn);text-decoration:none;text-align:center;line-height:1.3}
a.lnk{display:inline-flex;align-items:center;justify-content:center}
button.b:hover,a.lnk:hover{border-color:var(--line)}
button.post,a.post{background:var(--acc);color:var(--acc-ink)}
button.post:hover,a.post:hover{filter:brightness(1.06);border-color:transparent}
button.rej{background:none;color:var(--bad-ink);border-color:var(--line);margin-left:auto}
button.rej:hover{background:var(--bad-bg);border-color:var(--bad-bg)}
button.ig{background:linear-gradient(45deg,#f09433,#dc2743,#833ab4);color:#fff}
button.b.save{background:none;border-color:var(--line);color:var(--dim)}
.card:not(.dirty) button.b.save{display:none}
.card.dirty button.b.save{background:var(--acc-bg);border-color:var(--acc);color:var(--acc-text)}
button.b:disabled{opacity:.5;cursor:default}
/* ---------- first-run "Get set up" card */
#setup{max-width:1560px;margin:16px auto 0;padding:0 20px}
#setup[hidden],body.cp #setup,body.feed #setup{display:none}
/* ---------- start page: is it working, what went out, does it need anything */
#home{max-width:1560px;margin:16px auto 0;padding:0 20px}
#home[hidden],body.cp #home,body.feed #home{display:none}
#home .hm{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg);display:grid;grid-template-columns:repeat(3,minmax(0,1fr));overflow:hidden}
#home .hm>div{padding:16px 20px;min-width:0;display:flex;flex-direction:column;gap:6px;align-items:flex-start}
#home .hm>div+div{border-left:1px solid var(--line)}
#home h2{margin:0;font-size:18px;font-weight:600;line-height:1.3;display:flex;gap:9px;align-items:center}
#home h2 i{width:11px;height:11px;border-radius:50%;background:var(--ok);flex:none}#home h2 i.bad{background:var(--bad)}
#home p{margin:0;color:var(--dim);overflow-wrap:anywhere}
#home .hm-n{font-size:28px;font-weight:600;line-height:1.1;font-variant-numeric:tabular-nums}#home .hm-n small{font-size:15px;font-weight:400;color:var(--dim)}
#home .hm-b{width:100%;height:8px;border-radius:4px;background:var(--chip);overflow:hidden}#home .hm-b i{display:block;height:100%;background:var(--acc)}
#home ul{list-style:none;margin:0;padding:0;width:100%}#home li a{display:block;padding:3px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#home .need{background:var(--warn-bg)}#home .need h2,#home .need p,#home .need summary{color:var(--warn-ink)}
#home details{width:100%}#home summary{cursor:pointer;padding:6px 0}#home details p{margin:8px 0 6px}
@media(max-width:900px){#home .hm{grid-template-columns:minmax(0,1fr)}#home .hm>div+div{border-left:0;border-top:1px solid var(--line)}#home .hm>.need{order:-1;border-bottom:1px solid var(--line)}}
#setup .su{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg);padding:18px 20px}
#setup .su-h{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:0 0 4px}
#setup .su-h h2{margin:0;font-family:var(--f-disp);font-size:20px;font-weight:650;color:var(--txt)}
#setup .su-h span{color:var(--dim);font-size:13px}
#setup .su-d{margin:0 0 12px;color:var(--dim);font-size:13px}
#setup ol{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
#setup li{display:flex;gap:12px;align-items:flex-start;background:var(--sunk);border:1px solid var(--line2);border-radius:var(--radius);padding:12px 14px}
#setup li.done{background:var(--ok-bg);border-color:transparent}
#setup .su-n{flex:none;width:26px;height:26px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-size:13px;background:var(--acc-bg);color:var(--acc-text);border:1px solid var(--acc)}
#setup li.done .su-n{background:var(--ok);color:#0f0f12;border-color:var(--ok)}
#setup .su-t{font-weight:600;color:var(--txt);font-size:14px}
#setup li.done .su-t{color:var(--ok-ink)}
#setup .su-s{color:var(--dim);font-size:12.5px;margin-top:2px}
#setup li.done .su-s{color:var(--ok-ink)}
#setup a.su-go{display:inline-block;margin-top:8px;background:var(--acc);color:var(--acc-ink);text-decoration:none;font-weight:600;font-size:13px;border-radius:999px;padding:5px 14px}
#setup a.su-go:hover{filter:brightness(1.06)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
/* ---------- saved videos */
#saved{max-width:1560px;margin:16px auto 0;padding:0 20px;position:sticky;top:var(--hdr-h,0);z-index:4}
#saved[hidden],body.cp #saved,body.feed #saved{display:none}
#saved .sv-bar{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg);padding:12px 16px;display:flex;flex-direction:column;gap:10px}
#saved .sv-l{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;font-size:13px;color:var(--dim)}
#saved .sv-l b{color:var(--txt);font-variant-numeric:tabular-nums}
#saved .row{margin:0;padding:0}
#saved label{display:inline-flex;gap:8px;align-items:center;cursor:pointer;font-weight:600;font-size:13.5px;min-height:36px}
#saved input,.sv .tick{width:18px;height:18px;accent-color:var(--acc);flex:none;margin:0}
.card.sv{align-self:start}
.card.sv:not(.open){grid-template-columns:96px 1fr}
.card.sv.sel{border-color:var(--acc)}
.sv .pl{position:relative;border:0;padding:0;background:#000;width:100%;aspect-ratio:9/16;cursor:pointer;overflow:hidden}
.sv .pl img{width:100%;height:100%;object-fit:cover;display:block}
.sv .pl::after{content:"";position:absolute;left:50%;top:50%;transform:translate(-35%,-50%);border-left:20px solid #fff;border-top:12px solid transparent;border-bottom:12px solid transparent;filter:drop-shadow(0 1px 4px #000)}
.sv .sv-t{display:flex;gap:10px;align-items:flex-start;cursor:pointer}
.sv .tick{margin-top:3px}
.sv .ttl{font-size:15px}
.sv .novid{font-size:12px;padding:6px}
.sv.open .novid{font-size:13px}
.empty{grid-column:1/-1;text-align:center;color:var(--dim);padding:80px 0;font-size:15px}
.more{grid-column:1/-1;justify-self:center;background:var(--panel);border:1px solid var(--line);color:var(--txt);border-radius:999px;padding:9px 22px;cursor:pointer;font-weight:600}
mark{background:var(--acc);color:var(--acc-ink);border-radius:3px;padding:0 1px}
#toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:var(--txt);color:var(--bg);padding:10px 16px;border-radius:var(--radius);width:max-content;max-width:90vw;z-index:30;overflow-wrap:anywhere;box-shadow:var(--shadow);font-weight:500}
#toast:empty{padding:0;border:0;box-shadow:none}      /* never display:none, or a screen reader misses the text */
#toast.bad{background:var(--bad-bg);color:var(--bad-ink);border:1px solid var(--bad)}
/* ---------- post picker */
#pop{position:fixed;z-index:20;width:min(360px,calc(100vw - 24px));max-height:min(70vh,560px);overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg);box-shadow:var(--shadow);padding:14px;display:none;flex-direction:column;gap:10px}
#pop.on{display:flex}
#pop h3{margin:0;font-family:var(--f-disp);font-size:16px;font-weight:600}
#pop .pt{color:var(--dim);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.prow{display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-top:1px solid var(--line2)}
.prow input{width:18px;height:18px;margin-top:2px;accent-color:var(--acc);flex:none}
.prow .pi{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}
.prow .pl{display:flex;gap:6px;align-items:center;flex-wrap:wrap;cursor:pointer}
.prow .pb{font-size:11px;font-weight:600;color:#fff;border-radius:var(--radius-sm);padding:1px 6px;background:var(--muted-fill)}
.prow .pb.youtube{background:#d33}.prow .pb.instagram{background:#833ab4}
.prow .ph{font-size:12px;color:var(--dim)}.prow .pe{font-size:12px;color:var(--bad-ink);word-break:break-word}
#pop .row{margin-top:4px}
@media(max-width:560px){#pop{left:12px!important;right:12px;bottom:12px;top:auto!important;width:auto}}
/* ---------- small screens */
@media(max-width:900px){
 .tabs{order:3;width:100%}.hact{padding-bottom:4px}
 #flt{display:inline-flex}.tools:not(.open) .more-f{display:none}
}
@media(max-width:640px){
 body>header{position:relative}
 .hrow{padding:10px 14px 0;gap:4px 14px}.brand{padding-bottom:4px}.tabs{display:grid;grid-template-columns:repeat(3,auto);width:100%}body.cp .tabs{display:none}
 .tab{padding:6px 0 8px;white-space:nowrap;gap:4px;justify-content:center;font-size:clamp(13px,4vw,14px)}
 .tools{padding:8px 14px}#q{flex:1 1 100%}#home{padding:0 12px;margin-top:12px}#home .hm>div{padding:14px 16px}
 input,select,textarea,#q,textarea.t{font-size:16px!important}   /* smaller makes an iPhone zoom in */
 button,.tab,.filt,a.lnk,summary{min-height:40px}.seg2 button{min-height:34px}#setup a.su-go{padding:9px 16px}
 .tools select{flex:1 1 40%;max-width:none;min-width:0}
 main{padding:12px;gap:14px}
 .card{grid-template-columns:1fr}.card:has(.when){position:relative;padding-top:46px}.card .when{position:absolute;top:9px;left:12px}
 .media{max-height:72vh}.vid{position:static;max-height:72vh;width:auto;max-width:100%}
 .brain{grid-template-columns:repeat(2,minmax(0,1fr))}
 .lk{grid-template-columns:auto minmax(0,1fr) auto}.lk .ln{display:none}
 button.rej{margin-left:0}
 .row>*{flex:1 1 auto}
 .card.sv:not(.open){grid-template-columns:84px 1fr}
 #saved{padding:0 12px;margin-top:12px}#saved .sv-bar{padding:10px 12px;gap:8px}
}
/* feed slides reuse .card: keep their own flex layout */
@media(min-width:821px){#list.feed .slide{display:flex}}
.slide .vid{position:static}
@media(max-width:820px){.slide .ov{color:var(--txt);--txt:#f5f5f7;--dim:#b9b9c0;--chip:#ffffff22;--line:#ffffff2a;--line2:#ffffff1a;--btn:#ffffff24;--btn-ink:#f5f5f7;--acc:#8d7dff;--acc-ink:#0f0f12;--acc-text:#a99dff;--acc-bg:#8d7dff33;--bad-ink:#ff9a9b;--bad-bg:#dc3c3d33;--vio-ink:#cfc6ff;--vio-bg:#8d7dff2e;--ok-ink:#6fdc85;--ok-bg:#0aac232e;--warn-ink:#ffd06b;--warn-bg:#fbb31533}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto!important}.spin{animation-duration:2.4s}}
</style></head><body>
<header>
<div class="hrow">
<div class="brand"><svg class="logo" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">@@MARK@@</svg><span class="wm">Elemente Clipper</span></div>
<nav class="tabs" id="tabs" aria-label="Clip status"></nav>
<div class="hact"><!--gear--><button class="hbtn icon" id="theme" type="button"></button></div>
</div>
<div class="tools" id="tools"><input id="q" type="search" placeholder="Search clips" autocomplete="off" aria-label="Search clips">
<button class="filt" id="flt" type="button" aria-expanded="false" aria-controls="tools">Filters</button>
<span class="seg2 more-f" id="vseg" role="group" aria-label="View"><button type="button" data-view="grid">List</button><button type="button" data-view="feed">One by one</button></span>
<select id="who" class="more-f" aria-label="Streamer"><option value="">All streamers</option></select>
<select id="plat" class="more-f" aria-label="Platform"><option value="">All platforms</option></select>
<select id="nich" class="more-f" aria-label="Kind of clip"><option value="">All kinds</option></select>
<select id="sort" class="more-f" aria-label="Order"><option value="best">Clipper's order</option><option value="new">Newest first</option><option value="score">Highest score</option><option value="brain">Most appealing to viewers</option></select>
<span class="qf more-f"><button class="filt" id="fb" aria-pressed="false" title="Bangers are the few clips that stand out most">Bangers</button><button class="filt" id="fs" aria-pressed="false">Starred streamers</button><button class="filt" id="fr" aria-pressed="false">Needs your check</button></span>
<span id="shown"></span><button class="clr" id="clr" hidden>Clear filters</button></div>
</header>
<div id="setup" hidden></div>
<section id="home" aria-label="Overview" hidden></section>
<section id="saved" aria-label="Saved videos" hidden></section>
<main id="list"></main>
<div id="toast" role="status" aria-live="polite"></div>
<div id="pop" role="dialog" aria-label="Post to accounts"></div>
<script>
const TABS=[["pending","Up next"],["uploaded","Posted"],["saved","Saved videos"],["failed","Failed"],["rejected","Rejected"],["skipped","Skipped"]];
let cur=(location.hash||"#pending").slice(1);if(!TABS.some(t=>t[0]===cur))cur="pending";
let counts={},lastSig="",busy=false,onlyB=false,onlyS=false,onlyR=false,onlyL=false,accts=[],igPrev={},postPrev={},clips=[],q="",who="",plat="",sortBy="best",showN=48;
let nicheF="",feedSort="brain",view="grid",nicheNames={};
const PAGE_N=48;
let svShow="",svInfo={},svSel=new Set(),svVisible=[],svFiltered=false;
try{const f=JSON.parse(localStorage.getItem("reviewFilters")||"{}");who=f.who||"";plat=f.plat||"";sortBy=f.sortBy||"best";nicheF=f.nicheF||"";feedSort=["brain","score","new"].includes(f.feedSort)?f.feedSort:"brain";view=f.view==="feed"?"feed":"grid"}catch(e){}
function saveF(){try{localStorage.setItem("reviewFilters",JSON.stringify({who,plat,sortBy,nicheF,feedSort,view}))}catch(e){}}
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function ago(s){s=Math.max(0,s);if(s<60)return Math.floor(s)+" s ago";if(s<3600)return Math.floor(s/60)+" min ago";
 if(s<86400)return (s/3600).toFixed(1).replace(/\.0$/,"")+" h ago";return Math.floor(s/86400)+" d ago"}
function toast(m,bad){const t=$("#toast");t.textContent=m;t.className=bad?"bad":"";clearTimeout(toast.h);toast.h=setTimeout(()=>t.textContent="",bad||m.length>70?9000:3500)}
async function api(path,body){
 const r=await fetch(path,{method:"POST",headers:{"X-Review":"1","Content-Type":"application/json"},body:JSON.stringify(body||{})});
 let j={};try{j=await r.json()}catch(e){}
 if(!r.ok||j.ok===false)throw new Error(j.error||("HTTP "+r.status));return j}
let wmInfo={};
// how many went out, how many wait, and the one reason (posting.pace)
const fmtNext=t=>{const d=new Date(t*1000),now=new Date();return d.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})+(d.toDateString()===now.toDateString()?"":" ("+d.toLocaleDateString([],{weekday:"short"})+")")};
// when each clip of "Up next" goes out by itself, or why it does not. Filled in every second, so that no card is drawn again for it.
// shortcut: the times of the first YouTube account, like the order of the list. One line for each account when there is a second channel
let plans={},planning=false;
const inTime=s=>s<1?"any moment now":s<60?`in ${Math.floor(s)} s`:s<3600?`in ${Math.floor(s/60)} min ${Math.floor(s%60)} s`:`in ${Math.floor(s/3600)} h ${Math.floor(s%3600/60)} min`;
function whens(){for(const e of document.querySelectorAll("[data-when]")){const p=plans[e.dataset.when]||{},why=e.dataset.held||p.why||"",s=p.at-Date.now()/1000;
 const t=p.at?`Posts ${inTime(s)}${s<1?"":", about "+fmtNext(p.at)}`:why?(why.startsWith("Check")?"":"No post planned: ")+why:planning?"Working out when it goes out":"";
 if(e.textContent!==t)e.textContent=t;e.className=p.at?"when":"held";e.hidden=!t}}
setInterval(whens,1000);
const whenHtml=c=>c.status!=="pending"||c.sensitive&&c.held.startsWith("sensitive")||(c.posts||[]).some(p=>["queued","posting"].includes(p.status))?"":`<div data-when="${esc(c.id)}" data-held="${esc(c.held)}" hidden></div>`;
const withTime=(s,t)=>s.replace("{time}",t?fmtNext(t):"").replace("..",".");      // "06:48 p.m." ends with the dot of the sentence
const paceWhy=p=>withTime(p.why,p.at);
const paceSum=p=>`${p.posted} of ${p.cap} posted in 24 hours, ${p.waiting?p.waiting+(p.waiting===1?" clip":" clips"):"no clips"} waiting.`;
// ---- start page: is it working, what went out, does it need anything from me
const sent=new Set();
let hmD=null,hmLost=false,hmGp=null,hmLast=[],hmSum=-1,hmAct=[],hmSetup=false;
const gone=()=>{hmLost=true;home()};
// everything only the user can solve, most urgent first: [sentence, button, what it does (a link or a function), second button, ...]
function needs(d){const N=[],T=a=>a.platform==="instagram"?"Instagram":"YouTube";
 if(hmLost)return [["This page cannot reach Clipper, so check your internet connection.","Try again",()=>location.reload()]];
 if(!d.running&&!hmSetup)N.push(["Clipper has stopped, so nothing is recorded or posted. Restart the computer it runs on: Clipper starts with it.","Check again",()=>load(true)]);
 for(const a of accts){const p=a.pace;if(!p)continue;
  if(a.refused)N.push([a.error,"Open YouTube Studio","https://studio.youtube.com"]);
  else if(a.state!=="connected")N.push([`${a.name} must sign in to ${T(a)} again before clips can go out there.`,"Sign in again",a.platform==="youtube"?()=>googleSignIn(a.id):"#settings/accounts"]);
  else if(p.silent&&d.running)N.push([`No clip has gone out on ${a.name} since ${fmtNext(p.silent)}. ${paceWhy(p)}`,p.waiting?"See the posting rules":"Check your streamers",p.waiting?"#accounts?rules="+encodeURIComponent(a.id):"#settings/streams"]);
  else if(p.user&&a.mode!=="auto")N.push([`${a.name} is on Manual, so only clips you post yourself go out.`,"Turn on automatic posting",async()=>{
   if(!confirm(`Let Clipper post up to ${a.cap} clips a day to ${a.name}? It starts right away. You can switch back to Manual in Settings.`))return;
   try{const r=await api("/api/accounts/"+encodeURIComponent(a.id),{mode:"auto"});toast(`${a.name} now posts by itself. ${paceWhy(r.account.pace)}`)}catch(e){toast(e.message,true)}load(true)}]);
  else if(p.user)N.push([`Good clips are waiting, but the posting rules of ${a.name} hold them back.`,"See what to change","#accounts?rules="+encodeURIComponent(a.id)])}
 const H=new Map();for(const a of accts)for(const h of (a.pace||{}).hot||[])H.set(h.id,h);
 for(const h of H.values())N.push([`${h.name} clip waits for your check: ${h.why}.`,"Show the clip",()=>showClip(h.id)]);
 for(const u of d.unclear||[])N.push([`Clipper got no answer when it sent “${u.title}” to ${u.name} at ${fmtNext(u.at)}. Is the video on your channel?`,"It is there",async()=>{
   try{await api("/api/clips/"+encodeURIComponent(u.id)+"/there",{account:u.account});toast("Saved as posted.")}catch(e){toast(e.message,true)}load(true)},
  "Post it",async()=>{if(!confirm(`Post “${u.title}” to ${u.name} again? If it is on your channel already, viewers see it twice.`))return;
   try{await api("/api/clips/"+encodeURIComponent(u.id)+"/post-to",{accounts:[u.account]});toast("Posting to "+u.name)}catch(e){toast(e.message,true)}load(true)},
  ...(u.platform==="youtube"?["Open YouTube Studio","https://studio.youtube.com"]:[])]);
 if(d.disk_low)N.push(["The server disk is almost full, so nothing is recorded.","Show saved videos",()=>{$('#tabs [data-k="saved"]').click();$("#list").scrollIntoView()}]);
 if(d.blind)N.push([`${d.blind.platform} has not answered since ${fmtNext(d.blind.since)}, so live streams may be missed. Clipper keeps trying. If it lasts, check the internet connection of the computer it runs on.`,"Check again",()=>load(true)]);
 for(const a of accts){const t=a.thumbs;if(!t)continue;const n=t.n===1?"1 video":t.n+" videos",show=()=>{$('#tabs [data-k="uploaded"]').click();$("#list").scrollIntoView()};
  N.push([`${n} on ${a.name} ${t.n===1?"has":"have"} no thumbnail from Clipper. ${thumbNote(t)}`,t.verify?"Verify the phone number":"Show "+(t.n===1?"it":"them"),t.verify?"https://www.youtube.com/verify":show])}
 if(d.need)N.push(d.need);
 if(d.gone)N.push([`${d.gone===1?"1 video is":d.gone+" videos are"} no longer on YouTube. If you did not delete ${d.gone===1?"it":"them"}, look for a claim or a block.`,`I deleted ${d.gone===1?"it":"them"}`,async()=>{try{await api("/api/gone",{})}catch(e){toast(e.message,true)}load(true)},"Open YouTube Studio","https://studio.youtube.com"]);
 if(d.ai_since)N.push([`Claude has not answered since ${fmtNext(d.ai_since)}, so new clips wait. Clipper tries again every 10 minutes. If it lasts, check the plan and the sign-in.`,"Check the connection","#settings/ai"]);
 if(d.transcripts){const r=d.transcripts.reason,us=/ElevenLabs/.test(r)&&/credits|key/.test(r);
  N.push([`New clips have no captions since ${fmtNext(d.transcripts.since)}. ${r}`,us?"Open ElevenLabs":"Check again",us?"https://elevenlabs.io/app":()=>load(true)])}
 const mi=d.minutes||{};if(mi.near)N.push([`${mi.used} of ${mi.limit} caption minutes are used this month. Without them new clips have no captions.`,"Open ElevenLabs","https://elevenlabs.io/app"]);
 if(d.backup)N.push([`The nightly copy of your clip list failed. ${d.backup.why} Clipper tries again every hour.`,"Check again",()=>load(true)]);
 const g=hmGp;if(g){if(g.drive.why)N.push([g.drive.why,"Check again",()=>loadHomeGp()]);
  else if(!g.ready&&!g.jobs.length)N.push(["There are no gameplay videos, so new clips show only the streamer.","Add gameplay","#settings/gameplay"])}
 const c=cur==="pending"?clips.filter(x=>x.sensitive&&!H.has(x.id)).length:0;
 if(c)N.push([`${c===1?"1 clip needs":c+" clips need"} your check before ${c===1?"it goes":"they go"} out.`,"Show "+(c===1?"it":"them"),()=>{if(!onlyR)$("#fr").click();$("#list").scrollIntoView()}]);
 const l=cur==="pending"?clips.filter(x=>x.lang_held).length:0;
 if(l)N.push([`${l===1?"1 clip waits":l+" clips wait"} because of the language. Each one says what is wrong.`,"Show "+(l===1?"it":"them"),()=>{onlyL=true;showN=PAGE_N;render();$("#list").scrollIntoView()}]);
 if(d.phone_failed)N.push([`The last message to your phone did not get through. ${d.phone_failed}`,"Check the settings","#settings/help"]);
 if(d.ask_phone&&accts.length)N.push(["Clipper can send a message to your phone when it needs you.","Set it up","#settings/help","Not now",async()=>{try{await api("/api/phone",{on:false})}catch(e){toast(e.message,true)}load(true)}]);
 return N}
// one clip of "Up next", wherever it stands in the list
async function showClip(id){if(cur!=="pending"){cur="pending";location.hash=cur;await load(true)}
 $("#clr").click();dropR();if(view==="feed")setView("grid");showN=Math.max(PAGE_N,clips.length);render();
 const k=document.querySelector(`.card[data-id="${CSS.escape(id)}"]`);if(k){k.scrollIntoView({block:"center"});k.tabIndex=-1;k.focus({preventScroll:true})}else toast("This clip is not waiting any more.")}
async function setPosting(stop){try{await api("/api/posting",{stop});toast(stop?"Nothing goes out by itself any more. An upload that is running now still finishes.":"Clips go out by themselves again.")}catch(e){toast(e.message,true)}load(true)}
function home(){const box=$("#home");box.hidden=cur!=="pending"||(!hmD&&!hmLost)||(hmSetup&&!accts.length&&!hmLost);if(box.hidden)return;
 const d=hmD||{running:false},N=needs(d),on=d.running&&!hmLost,L=d.live||[];hmAct=N;
 const one=(n,i,k)=>typeof n[k+1]==="string"?`<a class="lnk${k>1?"":" post"}" href="${esc(n[k+1])}"${/^https/.test(n[k+1])?' target="_blank" rel="noopener"':""}>${esc(n[k])}</a>`:`<button type="button" class="b${k>1?"":" post"}" data-need="${i}.${k+1}">${esc(n[k])}</button>`;
 const btn=(n,i)=>{let h="";for(let k=1;k<n.length;k+=2)h+=one(n,i,k);return n.length>3?`<div class="row">${h}</div>`:h};
 const work=`<div><h2><i${on?"":' class="bad"'}></i>${hmLost?"No connection":on?"Clipper is working":"Clipper has stopped"}</h2>${on&&d.stopped?"<p><b>Posting is stopped.</b></p>":""}${on?`<p>Watching ${d.watching} streamer${d.watching===1?"":"s"}. ${L.length?"Live now: "+esc(L.slice(0,4).join(", "))+(L.length>4?" and "+(L.length-4)+" more":"")+".":d.blind?"Clipper cannot see who is live right now.":"None of them is live now."}</p>`:""}${d.news?`<p>${esc(fmtNext(d.news.at))}: ${esc(d.news.text)}</p>`:""}${on&&(d.stopped||accts.some(a=>a.enabled!==false&&a.state==="connected"))?`<button type="button" class="b" data-stop="${d.stopped?"":1}">${d.stopped?"Start posting again":"Stop posting"}</button>`:""}</div>`;
 const A=accts.filter(a=>a.pace),out=`<div>${A.length?A.map(a=>{const p=a.pace;return `<div class="hm-n">${p.posted} <small>of ${p.cap} posted in 24 hours${p.hand?", and "+p.hand+" by hand":""}${A.length>1?", "+esc(a.name):""}</small></div>
  <div class="hm-b" aria-hidden="true"><i style="width:${p.cap?Math.min(100,100*p.posted/p.cap):0}%"></i></div>${p.user||a.state!=="connected"||!on?"":`<p>${esc(paceWhy(p))}</p>`}`}).join("")+(Object.values(plans).some(p=>p.at)?"<p>Each card says when it goes out, or why it does not. A better new clip, or one you post yourself, moves the times.</p>":""):"<h2>Nothing posted yet</h2><p>Connect a channel to post from here.</p>"}
  ${hmLast.length?`<p>Last posted:</p><ul aria-label="Last posted">${hmLast.map(c=>`<li><a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title)}</a></li>`).join("")}</ul>`:""}</div>`;
 const need=N.length?`<div class="need"><h2>Needs you</h2><p>${esc(N[0][0])}</p>${btn(N[0],0)}${N.length>1?`<details><summary>${N.length-1} more</summary>${N.slice(1).map((n,i)=>`<p>${esc(n[0])}</p>${btn(n,i+1)}`).join("")}</details>`:""}</div>`
  :`<div><h2>${hmSetup?"Finish the set-up above":"Nothing needs you"}</h2>${hmSetup?"":"<p>Clipper goes on by itself.</p>"}</div>`;
 const h=`<div class="hm">${work}${out}${need}</div>`;if(h===home.h)return;
 const open=box.querySelector("details[open]"),f=box.contains(document.activeElement)?document.activeElement.dataset.need:"";home.h=h;box.innerHTML=h;
 if(open&&box.querySelector("details"))box.querySelector("details").open=true;if(f)box.querySelector(`[data-need="${f}"]`)?.focus()}
$("#home").addEventListener("click",e=>{const b=e.target.closest("[data-need]");if(b){const [i,k]=b.dataset.need.split(".");hmAct[i][k]()}
 const s=e.target.closest("[data-stop]");if(s){s.disabled=true;setPosting(!!s.dataset.stop)}});
async function loadHomeGp(){try{const r=await fetch("/api/gameplay");if(r.ok){hmGp=await r.json();home()}}catch(e){}}
async function loadHomeLast(n){if(n===hmSum)return;hmSum=n;if(!n){hmLast=[];return}
 try{const r=await fetch("/api/clips?status=uploaded"),t=Date.now()/1000-86400;if(!r.ok)throw 0;
  const up=(await r.json()).clips;for(const c of up)if(sent.delete(c.id))toast("Posted: "+c.title);      // it has left the list it was sent from
  hmLast=up.filter(c=>c.uploaded_wall>t).map(c=>({title:c.title,url:((c.posts||[]).find(p=>p.url)||c).url})).filter(c=>c.url).slice(0,3);home()}catch(e){hmSum=-1}}
function head(d){counts=d.counts||{};wmInfo=d.watermark||{};
 const th=TABS.map(([k,l])=>`<button class="tab ${k===cur?"on":""}" data-k="${k}"${k===cur&&!document.body.classList.contains("cp")?' aria-current="page"':""}>${l}<b>${counts[k]||0}</b></button>`).join(""),fk=$("#tabs").contains(document.activeElement)?document.activeElement.dataset.k:"";
 if(th!==head.h){head.h=th;$("#tabs").innerHTML=th;if(fk)$(`#tabs [data-k="${fk}"]`).focus()}
 accts=d.accounts||[];hmD=d;hmLost=false;loadHomeLast(accts.reduce((t,a)=>t+a.today,0))}
const dropR=()=>{onlyR=onlyL=false;$("#fr").classList.remove("on");$("#fr").setAttribute("aria-pressed","false")};   // "Show it" on the overview is for that list only
$("#tabs").onclick=e=>{const b=e.target.closest(".tab");if(!b)return;dropR();if(!leaveCards())return;cur=b.dataset.k;location.hash=cur;lastSig="";showN=PAGE_N;load(true)};
// a changed title or description that was not saved is never dropped without asking
const drafts=new Map();      // clip id: {tab, t, d}, put back whenever the list is drawn again
const keepDraft=k=>drafts.set(k.dataset.id,{tab:cur,t:k.querySelector("textarea.t").value,d:k.querySelector("textarea.d").value});
function putDrafts(){for(const [id,x] of drafts){if(x.tab!==cur)continue;const k=document.querySelector(`#list .card[data-id="${CSS.escape(id)}"]`);
 if(k&&k.querySelector("textarea.t")){k.querySelector("textarea.t").value=x.t;k.querySelector("textarea.d").value=x.d;k.classList.add("dirty")}
 else if(!clips.some(c=>c.id===id&&["pending","rejected","failed"].includes(c.status)))drafts.delete(id)}}      // it left this list
const leaveCards=()=>!drafts.size||confirm("You changed a title or description but did not save it. Leave without saving?")&&(drafts.clear(),true);
addEventListener("beforeunload",e=>{if(drafts.size)e.preventDefault()});
function cnt(el){el.style.height="auto";if(el.scrollHeight)el.style.height=el.scrollHeight+2+"px";   // the whole title is seen, also where field-sizing is unknown
 const n=el.value.length,c=el.parentElement.querySelector(".cnt");c.textContent=n+" / 100";c.className="cnt"+(n>100?" over":n>70?" warn":"")}
const BRAIN=[["scroll_stop","Opening","Does the first second or two make a stranger stop scrolling?"],["emotion","Emotion","How big is the feeling at the peak: laughter, shock, rage, awe?"],
 ["surprise","Surprise","Does it break what the viewer expected?"],["humor","Humor","Is it actually funny, not just loud?"],
 ["clarity","Clarity","Would someone with no context understand what is happening?"],["payoff","Payoff","Does the clip land and end satisfyingly?"],
 ["talkability","Comments","Would people argue or comment about it?"],["shareability","Sharing","Would a viewer send it to a friend?"],["rewatch","Watch again","Would a viewer watch it a second time?"]];
const mmss=t=>{t=Math.max(0,Math.round(Number(t)||0));return Math.floor(t/60)+":"+String(t%60).padStart(2,"0")};
const bcol=v=>"hsl("+Math.round(Math.max(0,Math.min(10,v))*12)+",68%,48%)";
function brainHtml(c){const b=c.brain;if(!b||typeof b!=="object")return "";
 const cells=BRAIN.filter(([k])=>b[k]!=null&&isFinite(Number(b[k]))).map(([k,l,tip])=>{const v=Math.max(0,Math.min(10,Number(b[k])));
  return `<div class="bz" title="${esc(l+": "+tip+" (0 to 10)")}"><span>${esc(l)}</span><span class="bt"><i style="width:${v*10}%;background:${bcol(v)}"></i></span><b>${v%1?v.toFixed(1):v}</b></div>`});
 return cells.length?`<div class="brain" aria-label="What viewers would think">${cells.join("")}</div>`:""}
function sensesHtml(c){const w=c.senses&&Array.isArray(c.senses.why)?c.senses.why.slice(0,4):[];if(!w.length)return "";
 return `<div class="sensech">${w.map(x=>!c.has_video?`<span class="chip">${esc(mmss(x.t))} ${esc(x.label)}</span>`:`<button type="button" class="sn" data-t="${Number(x.t)||0}" title="Play from ${esc(mmss(x.t))}"><span class="tm">${esc(mmss(x.t))}</span>${esc(x.label)}</button>`).join("")}</div>`}
const nName=id=>nicheNames[id]||id;
function brainTop(c){const b=c.brain;if(!b||typeof b!=="object")return "";
 return BRAIN.filter(([k])=>b[k]!=null&&isFinite(Number(b[k]))).map(([k,l])=>[l,Number(b[k])]).sort((x,y)=>y[1]-x[1]).slice(0,3)
  .map(([l,v])=>l+" "+(v%1?v.toFixed(1):v)).join(", ")}
function scoreHtml(c){const v=Number(c.score)||0;
 return `<div class="score" title="How good Clipper thinks this clip is, 0 to 10. From 5 it can go out by itself."><b>${c.score!=null?v.toFixed(1):"?"}</b><small>Score</small><i style="--w:${Math.max(0,Math.min(10,v))*10}%;--c:${bcol(v)}"></i></div>`}
function brainBadges(c){return (c.brain_score!=null?`<span class="chip brainc" title="How much viewers would like it, 0 to 10">viewers ${Number(c.brain_score).toFixed(1)}</span>`:"")
 +(c.niche?`<span class="chip nichec" title="Kind of clip">${esc(nName(c.niche))}</span>`:"")}
const PLAT={youtube:"YouTube",instagram:"Instagram"};
const shortUrl=u=>String(u||"").replace(/^https?:\/\/(www\.)?/,"").replace(/\/$/,"");
// why a posted video has no thumbnail of ours (posting.thumb_note)
const thumbNote=t=>t?withTime(t.why,t.at):"";
const ytId=u=>(/(?:shorts\/|youtu\.be\/|[?&]v=)([\w-]{6,20})/.exec(u)||[])[1]||"";
function postLinks(c){
 let ls=(c.posts||[]).filter(p=>p.status==="posted"&&p.url).map(p=>({plat:p.platform,name:p.account_name||p.account_id,url:p.url,note:thumbNote(p.thumb)}));
 if(!(c.posts||[]).length){if(c.status==="uploaded"&&c.url)ls.push({plat:"youtube",name:"YouTube",url:c.url});
  if(c.ig_status==="posted"&&c.ig_url)ls.push({plat:"instagram",name:"Instagram",url:c.ig_url})}
 if(!ls.length)return "";
 const rows=ls.map(l=>`<div class="lk"><span class="pb ${esc(l.plat)}">${esc(PLAT[l.plat]||l.plat)}</span><span class="ln" title="${esc(l.name)}">${esc(l.name)}</span>`
  +`<a class="u" href="${esc(l.url)}" target="_blank" rel="noopener" title="Open the post">${esc(shortUrl(l.url))}</a>`
  +`<button type="button" class="cpy" data-copy="${esc(l.url)}" aria-label="Copy ${esc(PLAT[l.plat]||l.plat)} link">Copy</button></div>${l.plat==="youtube"&&ytId(l.url)?`<a class="lnk" href="https://studio.youtube.com/video/${ytId(l.url)}/edit" target="_blank" rel="noopener">Change or delete on YouTube</a>`:""}${l.note?`<div class="held">${esc(l.note)}</div>`:""}`).join("");
 const all=ls.length>1?`<button type="button" class="cpy all" data-copy="${esc(ls.map(l=>l.url).join("\n"))}">Copy all links</button>`:"";
 return `<div class="links" aria-label="Posted links">${rows}${all}</div>`}
function postChips(c){
 const ps=(c.posts||[]).filter(p=>!(p.status==="posted"&&p.url));
 if(!ps.length){ // clips posted before accounts existed: fall back to the old fields
  if((c.posts||[]).length)return "";
  return (c.ig_error&&c.ig_status!=="posted"?`<div class="err">Instagram: ${esc(c.ig_error)}</div>`:"")}
 return `<div class="pchips">`+ps.map(p=>{const n=`<span class="pn">${esc(p.account_name||p.account_id)}</span>`;
  if(p.status==="posted")return p.url?`<a class="pchip ok" href="${esc(p.url)}" target="_blank" rel="noopener" title="Open the post">${n} ✓</a>`:`<span class="pchip ok">${n} ✓</span>`;
  if(p.status==="posting")return `<span class="pchip wait">${n} <span class="spin"></span> posting…${c.ig_status==="posting"&&c.ig_progress&&p.platform==="instagram"?" "+esc(c.ig_progress):""}</span>`;
  if(p.status==="queued")return `<span class="pchip wait">${n} queued</span>`;
  if(p.status==="failed")return `<span class="pchip bad" title="${esc(p.error||"failed")}">${n} failed</span>`;
  return `<span class="pchip">${n} ${esc(p.status)}</span>`}).join("")+`</div>`}
const NOVID={deleted:"Video deleted",usb_missing:"USB drive not connected",lost:"Not on this USB drive"};
const noVid=c=>c.status==="skipped"?"Clipper skipped this moment, so there is no video.":NOVID[c.video_state]||"No video";
const mb=b=>b>=1e9?(b/1e9).toFixed(1)+" GB":Math.max(b?1:0,Math.round(b/1e6))+" MB";
const nVid=n=>n+" video"+(n===1?"":"s");
const svBusy=c=>c.ig_status==="posting"||(c.posts||[]).some(p=>p.status==="posting"||p.status==="queued");
const svCan=c=>!["usb_missing","lost"].includes(c.video_state)&&!svBusy(c);
function savedCard(c){
 const base="/media/"+encodeURIComponent(c.id),on=svSel.has(c.id),can=svCan(c),usb=c.video_state!=="server";
 const place=c.video_state==="usb"?"On the USB drive":!usb?"On the server":noVid(c);
 return `<article class="card sv${on?" sel":""}" data-id="${esc(c.id)}" data-sens="${esc(c.sensitive?(c.sensitive_reason||"flagged"):"")}"><div class="media">${c.has_video?`<button type="button" class="pl" aria-label="Play ${esc(c.title)}"><img src="${base}/thumb.jpg?v=${c.thumb_v}" alt="" loading="lazy"></button>`:`<div class="novid">${esc(noVid(c))}</div>`}</div><div class="body">
 <label class="sv-t"><input type="checkbox" class="tick" aria-label="Select ${esc(c.title)}"${on?" checked":""}${can?"":" disabled"}><span class="ttl">${hl(c.title)}</span></label>
 <div class="meta"><span class="who">${hl(c.display_name||c.channel)}</span><span>${c.status==="uploaded"?"Posted":"Rejected"}</span><span>${ago(c.age_s)}</span>${c.duration?`<span>${Math.round(c.duration)} s</span>`:""}<span>${mb(c.video_bytes)}</span><span>${esc(place)}</span></div>
 ${postLinks(c)}${postChips(c)}
 ${c.has_video?`<div class="row">${c.fault?"":`<button class="b" data-a="postto">${c.status==="uploaded"?"Post again":"Post"}</button>`}<a class="lnk" href="${base}/download" download>Download video</a><a class="lnk" href="${base}/thumb.jpg?v=${c.thumb_v}" download="${esc(c.id)}.jpg">Download thumbnail</a>${c.status==="rejected"?`<button class="b" data-a="restore">Move to Up next</button>`:""}</div>`:""}</div></article>`}
function savedShown(shown){return shown.filter(c=>!svShow||c.status===svShow)}
function savedBar(shown,filtered){const box=$("#saved");box.hidden=cur!=="saved";if(box.hidden)return;
 svVisible=shown;svFiltered=filtered;
 const s=svInfo.storage||{},can=shown.filter(svCan),ids=new Set(can.map(c=>c.id));
 svSel=new Set([...svSel].filter(i=>ids.has(i)));      // only what is on the page can be deleted
 const picked=can.filter(c=>svSel.has(c.id)),size=picked.reduce((t,c)=>t+c.video_bytes,0),all=can.length>0&&picked.length===can.length;
 const f=document.activeElement&&box.contains(document.activeElement)?document.activeElement.id:"";
 box.innerHTML=`<div class="sv-bar"><div class="sv-l"><span><b>${mb(svInfo.total_bytes||0)}</b> in ${nVid(clips.length)}</span>${s.connected?`<span>USB drive: <b>${mb(s.free)}</b> free of ${mb(s.total)}</span>`:""}</div>
 ${s.why?`<div class="warnb" role="status">${esc(s.why)}</div>`:""}
 <div class="row"><span class="qf" role="group" aria-label="Show">${[["","All"],["uploaded","Posted"],["rejected","Rejected"]].map(([k,l])=>`<button type="button" class="filt${svShow===k?" on":""}" id="sv-f${k}" data-sv="${k}" aria-pressed="${svShow===k}">${l}</button>`).join("")}</span>
 <label><input type="checkbox" id="sv-all"${all?" checked":""}${can.length?"":" disabled"}>Select all${filtered||svShow?" shown":""} (${can.length})</label>
 <button type="button" class="b rej" id="sv-del"${picked.length?"":" disabled"}>${picked.length?`Delete selected (${picked.length}, ${mb(size)})`:"Delete selected"}</button></div></div>`;
 $("#sv-all").indeterminate=picked.length>0&&!all;
 if(f&&document.getElementById(f))document.getElementById(f).focus()}
async function savedDelete(){
 const picked=clips.filter(c=>svSel.has(c.id)),n=picked.length;if(!n)return;
 if(!confirm(`Delete ${nVid(n)} (${mb(picked.reduce((t,c)=>t+c.video_bytes,0))})? This cannot be undone.\n\nTitle, thumbnail, score and post links stay.`))return;
 picked.forEach(c=>stopVideos(`.card[data-id="${CSS.escape(c.id)}"]`));
 const b=$("#sv-del");b.disabled=true;b.textContent="Deleting…";busy=true;let gone=new Set(),freed=0,failed=[];
 try{for(let i=0;i<n;i+=100){const j=await api("/api/saved/delete",{ids:picked.slice(i,i+100).map(c=>c.id)});
   j.deleted.forEach(x=>gone.add(x));freed+=j.freed;failed.push(...j.failed)}
  toast((gone.size?`Deleted ${nVid(gone.size)}, ${mb(freed)} freed. `:"")+(failed.length?`${nVid(failed.length)} not deleted: ${failed[0].reason}`:""),failed.length>0)}
 catch(err){toast((gone.size?`Deleted ${nVid(gone.size)}. `:"")+err.message,true)}
 finally{busy=false;clips=clips.filter(c=>!gone.has(c.id));lastSig=sigOf(clips);render();load(false)}}
// a <video> that is only dropped from the page keeps its connection, and the server then counts the video as being watched
function stopVideos(sel,except){document.querySelectorAll(sel+" video").forEach(v=>{if(except&&except.has(v.closest(".card")))return;
 v.pause();v.removeAttribute("src");v.load()})}
// Saved videos: cards with an open player stay where they are, everything around them is drawn again
function fillList(html,open){const list=$("#list");stopVideos("#list",open);
 if(!open.size){list.innerHTML=html;return}
 const t=document.createElement("template");t.innerHTML=html;
 [...list.children].forEach(x=>{if(!open.has(x))x.remove()});
 const byId=new Map([...open].map(k=>[k.dataset.id,k]));let next=[];
 for(const n of [...t.content.children]){const k=byId.get(n.dataset.id);if(!k){next.push(n);continue}
  k.before(...next);next=[];k.querySelector(".body").replaceWith(n.querySelector(".body"));k.classList.toggle("sel",n.classList.contains("sel"))}
 list.append(...next)}
const sigOf=a=>JSON.stringify(a.map(c=>[c.id,c.status,c.title,c.description,c.held,c.ask_lang,c.error,c.url,c.rank,c.sensitive,c.yt_channel,c.ig_status,c.ig_progress,c.ig_url,c.ig_error,c.posts,c.eligible_accounts,c.brain_score,c.niche,c.video_state,c.video_bytes,c.series]));
// the parts of one story are one card: what is decided about one of them counts for all
function setsOf(a){const by=new Map(a.map(c=>[c.id,c])),out=[];
 for(const c of a){const s=c.series;if(!s||s.n>1&&by.has(s.ids[0]))continue;out.push([c,...s.n===1?s.ids.slice(1).map(i=>by.get(i)).filter(Boolean):[]])}
 const m=new Map(out.map(g=>[g[0].id,g]));return a.filter(c=>!c.series||m.has(c.id)).map(c=>m.get(c.id)||[c])}
function partSet(g){const c=g[0],s=c.series;if(!s||cur!=="pending")return g.map(card).join("");
 return `<section class="parts" aria-label="Story in ${s.ids.length} parts"><div><h3>${s.n===1?`Story in ${s.ids.length} parts`:`Part ${s.n} of ${s.ids.length}`}</h3>
 <p class="help">${s.started?"Part 1 is on your channel and tells viewers that more comes. If you reject this part, the story stays without an end.":"Post part 1 and the others follow by themselves on the same channel, a few hours apart. If you reject one part, none is posted."}</p></div>${g.map(card).join("")}</section>`}
function card(c){
 if(cur==="saved")return savedCard(c);
 const can=["pending","rejected","failed"].includes(c.status), vid=c.has_video;
 const base="/media/"+encodeURIComponent(c.id);
 const player=vid?`<video class="vid" controls preload="none" playsinline poster="${base}/thumb.jpg?v=${c.thumb_v}" src="${base}/clip.mp4"></video>`:`<div class="novid">${esc(noVid(c))}</div>`;
 const title=can?`<div class="tw"><textarea class="t" rows="1" maxlength="100" aria-label="Title">${esc(c.title)}</textarea><div class="cnt"></div></div>`:`<div class="ttl">${hl(c.title)}</div>`;
 const btns=[];
 if(vid&&!c.fault&&c.status!=="uploading"&&!(c.series&&!c.series.turn))btns.push(c.status==="uploaded"?`<button class="b" data-a="postto">Post again</button>`:`<button class="b post" data-a="postto">${c.series?"Post part "+c.series.n:"Post"}</button>`);
 if(can)btns.push(`<button class="b save" data-a="save" title="Save title and description">Save changes</button>`);
 if(vid)btns.push(`<button class="b" data-a="copycap">Copy caption</button><a class="lnk" href="${base}/download" download>Download video</a><a class="lnk" href="${base}/thumb.jpg?v=${c.thumb_v}" download="${esc(c.id)}.jpg">Download thumbnail</a>`);
 if(vid&&(c.status==="rejected"||c.status==="failed"))btns.push(`<button class="b" data-a="restore">Move to Up next</button>`);
 if(c.ask_lang)btns.push(`<button class="b" data-a="language">Yes, it is ${esc(c.ask_lang)}</button>`);
 if(c.status==="pending"||c.status==="failed")btns.push(`<button class="b rej" data-a="reject">Reject</button>`);
 const top=brainTop(c),bh=brainHtml(c);
 const tags=[c.banger?`<span class="fire">Banger</span>`:"",c.series?`<span class="chip">Part ${c.series.n} of ${c.series.ids.length}</span>`:c.story?`<span class="chip">Story from ${c.story} moments</span>`:"",c.auto_post&&c.status==="pending"?`<span class="chip">${c.series?"Follows by itself":"Post when ready"}</span>`:"",c.event?`<span class="chip">${esc(c.event)}</span>`:"",c.theme&&c.theme!=="other"?`<span class="chip">${esc(c.theme)}</span>`:""].join("");
 const more=[bh?`<details><summary>Why it scored${top?` <span class="s">${esc(top)}</span>`:""}</summary>${bh}</details>`:"",
  can?`<details><summary>Description</summary><textarea class="d" aria-label="Description">${esc(c.description||"")}</textarea>${c.credit?`<div class="help" style="white-space:pre-line;overflow-wrap:anywhere">Clipper adds this when posting:\n${esc(c.credit)}</div>`:""}</details>`:"",
  c.reason?`<details><summary>Why Clipper chose it</summary><div class="reason">${esc(c.reason)}</div></details>`:""].join("");
 return `<article class="card${c.banger?" banger":""}${c.sensitive?" sens":""}" data-sens="${esc(c.sensitive?(c.sensitive_reason||"flagged"):"")}" data-id="${esc(c.id)}"><div class="media">${player}</div><div class="body">
 <div class="top"><div class="meta"><span class="who">${c.star?"⭐ ":""}${hl(c.display_name||c.channel)}</span><span>${esc({youtube:"YouTube",twitch:"Twitch",kick:"Kick",tiktok:"TikTok"}[c.platform]||c.platform||"")}</span>${c.game?`<span title="What the stream was playing">${esc(c.game)}</span>`:""}
 <span>${ago(c.age_s)}</span>${c.duration?`<span>${Math.round(c.duration)} s</span>`:""}${c.rank?`<span title="Queue position">#${c.rank}</span>`:""}</div>${scoreHtml(c)}</div>
 ${c.sensitive?`<div class="warnb">Check before posting: ${esc(c.sensitive_reason||"flagged")}</div>`:""}
 ${title}
 ${whenHtml(c)}
 ${postLinks(c)}
 ${tags?`<div class="tags">${tags}</div>`:""}
 ${sensesHtml(c)}
 ${c.gameplay_note?`<div class="help">${esc(c.gameplay_note)}</div>`:""}
 ${c.error&&!(c.status!=="failed"&&c.error.startsWith("interrupted"))?`<div class="err">${esc(c.error)}</div>`:""}
 ${postChips(c)}
 ${more?`<div class="more-info">${more}</div>`:""}
 <div class="row">${btns.join("")}</div></div></article>`}
// after an update the open page is the old one: it loads itself again once, but only when nothing is lost by it: no text, search, filter, choice, open box or running video
const pageId="@@PAGE@@";let again="";try{again=sessionStorage.getItem("again")||""}catch(e){}
function renew(id){const a=document.activeElement;
 if(id===pageId||id===again||drafts.size||svSel.size||q||svShow||onlyB||onlyS||onlyR||onlyL||showN>PAGE_N||popId||$("body.cp")||a&&a.matches("input,textarea,select")||[...document.querySelectorAll("video")].some(v=>!v.paused))return false;
 try{sessionStorage.setItem("again",id)}catch(e){return false}
 location.reload();return true}
async function load(force){
 if(busy)return;
 const tab=cur,r=await fetch(tab==="saved"?"/api/saved":"/api/clips?status="+tab);if(!r.ok)return gone();const d=await r.json();
 if(renew(d.page||""))return;
 if(tab!==cur)return load(force);      // another tab was opened meanwhile
 if(tab==="pending"){plans=d.plan||{};planning=!!d.planning;whens()}
 head(d);svInfo={storage:d.storage,total_bytes:d.total_bytes};
 const sig=sigOf(d.clips);
 let anyPosting=false;
 for(const c of d.clips){if(c.ig_status==="posting")anyPosting=true;
  if(!(c.posts||[]).length){ // old clips without account posts keep the old Instagram toasts
   if(igPrev[c.id]==="posting"&&c.ig_status==="posted")toast("Posted to Instagram: "+(c.ig_url||""));
   if(igPrev[c.id]==="posting"&&c.ig_status!=="posted"&&c.ig_status!=="posting")toast("Instagram: "+(c.ig_error||"post did not complete"),true)}
  igPrev[c.id]=c.ig_status;
  for(const p of c.posts||[]){const k=c.id+"|"+p.account_id,was=postPrev[k];
   if(p.status==="posting"||p.status==="queued")anyPosting=true;
   if((was==="posting"||was==="queued")&&p.status==="posted")toast("Posted to "+(p.account_name||p.account_id)+(p.url?": "+p.url:""));
   if((was==="posting"||was==="queued")&&p.status==="failed")toast((p.account_name||p.account_id)+": "+(p.error||"post did not complete"),true);
   postPrev[k]=p.status}}
 clearTimeout(load.h);if(anyPosting||d.planning)load.h=setTimeout(()=>load(false).catch(()=>{}),3000);
 home();
 if(!force&&sig===lastSig){if(cur==="saved")savedBar(svVisible,svFiltered);return}
 // do not rebuild while the user is typing or a video is playing
 const ae=document.activeElement,playing=view!=="feed"&&tab!=="saved"&&[...document.querySelectorAll("video")].some(v=>!v.paused);
 if(!force&&(playing||(ae&&ae.closest&&ae.closest(".card")&&(ae.tagName==="INPUT"||ae.tagName==="TEXTAREA"||ae.tagName==="SELECT"))))return;
 lastSig=sig;clips=d.clips;render();home()}
const norm=s=>String(s??"").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g,"");
function hl(s){s=String(s??"");const words=norm(q).split(/\s+/).filter(w=>w.length>1);if(!words.length)return esc(s);
 const rx=new RegExp("("+words.map(w=>w.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")).join("|")+")","ig");
 return s.split(rx).map((p,i)=>i%2?`<mark>${esc(p)}</mark>`:esc(p)).join("")}
function hay(c){return norm([c.title,c.display_name,c.channel,c.stream_key,c.platform,c.description,c.reason,c.sensitive_reason].join(" "))}
function opts(sel,map,allLabel,curVal){const items=[...map.entries()].sort((a,b)=>b[1].n-a[1].n||a[1].label.localeCompare(b[1].label));
 const total=items.reduce((t,[,v])=>t+v.n,0);
 sel.hidden=map.size<2&&!curVal;sel.innerHTML=`<option value="">${allLabel} (${total})</option>`+items.map(([k,v])=>`<option value="${esc(k)}"${k===curVal?" selected":""}>${esc(v.label)} (${v.n})</option>`).join("");
 if(curVal&&!map.has(curVal)){sel.insertAdjacentHTML("beforeend",`<option value="${esc(curVal)}" selected>${esc(curVal)} (0)</option>`)}}
function sortList(a,mode){
 if(mode==="new")return [...a].sort((x,y)=>(x.age_s||0)-(y.age_s||0));
 if(mode==="score")return [...a].sort((x,y)=>(y.score??-1)-(x.score??-1));
 if(mode==="brain")return [...a].sort((x,y)=>(y.brain_score??-1)-(x.brain_score??-1)||(y.score??-1)-(x.score??-1));
 return a}
function render(){
 const pm=new Map(),wm=new Map(),nm=new Map();
 for(const c of clips){const k=c.niche||"__none";if(!nm.has(k))nm.set(k,{label:c.niche?nName(c.niche):"Other",n:0});nm.get(k).n++}
 opts($("#nich"),nm,"All kinds",nicheF);
 for(const c of clips){const p=c.platform||"other";if(!pm.has(p))pm.set(p,{label:p,n:0});pm.get(p).n++}
 for(const c of clips){if(plat&&(c.platform||"other")!==plat)continue;const k=c.stream_key||c.channel||"?";
  if(!wm.has(k))wm.set(k,{label:(c.star?"⭐ ":"")+(c.display_name||c.channel||k),n:0});wm.get(k).n++}
 opts($("#plat"),pm,"All platforms",plat);opts($("#who"),wm,"All streamers",who);
 const words=norm(q).split(/\s+/).filter(Boolean);
 let shown=clips.filter(c=>(!onlyB||c.banger)&&(!onlyS||c.star)&&(!onlyR||c.sensitive)&&(!onlyL||c.lang_held)
  &&(!plat||(c.platform||"other")===plat)&&(!who||(c.stream_key||c.channel||"?")===who)&&(!nicheF||(c.niche||"__none")===nicheF)
  &&(!words.length||(h=>words.every(w=>h.includes(w)))(hay(c))));
 shown=sortList(shown,view==="feed"?feedSort:sortBy);
 if(cur==="saved")shown=savedShown(shown);
 const filtered=words.length||who||plat||nicheF||onlyB||onlyS||onlyR||onlyL;
 $("#shown").textContent=filtered||(cur==="saved"&&svShow)?`${shown.length} of ${clips.length} clips`:`${clips.length} clip${clips.length===1?"":"s"}`;
 $("#clr").hidden=!filtered;{const n=[who,plat,nicheF,onlyB,onlyS,onlyR,onlyL].filter(Boolean).length;$("#flt").textContent=n?"Filters ("+n+")":"Filters";$("#flt").classList.toggle("on",n>0)}
 savedBar(shown,filtered);
 if(typeof feedSync==="function")feedSync(shown,filtered);
 if(view==="feed"&&typeof feedRender==="function"){stopVideos("#list");feedRender(shown,filtered);whens();return}
 const page=shown.slice(0,showN),sets=cur==="saved"?page.map(c=>[c]):setsOf(page);
 const ids=new Set(cur==="saved"?page.filter(c=>c.has_video).map(c=>c.id):[]);
 fillList(page.length?sets.map(partSet).join("")+(shown.length>showN?`<button class="more" id="more">Show more (${shown.length-showN} left)</button>`:"")
  :`<div class="empty">${filtered||(cur==="saved"&&svShow&&clips.length)?"No clips match these filters.":cur==="saved"?"No saved videos yet. Posted and rejected videos appear here.":cur==="pending"?"No clips are waiting. New ones appear here after your streamers go live.":cur==="uploaded"?"Nothing posted yet.":cur==="failed"?"Nothing failed.":"Nothing here."}</div>`,
  new Set([...document.querySelectorAll("#list .card.sv.open")].filter(k=>ids.has(k.dataset.id))));
 putDrafts();whens();document.querySelectorAll(".card textarea.t").forEach(cnt);
 if(popId&&!document.querySelector(`.card[data-id="${CSS.escape(popId)}"]`))closePicker()}
$("#saved").addEventListener("click",e=>{const f=e.target.closest("[data-sv]");
 if(f){svShow=f.dataset.sv;showN=PAGE_N;render()}else if(e.target.closest("#sv-del"))savedDelete()});
$("#saved").addEventListener("change",e=>{if(e.target.id!=="sv-all")return;
 svSel=new Set(e.target.checked?svVisible.filter(svCan).map(c=>c.id):[]);markSaved()});
function markSaved(){document.querySelectorAll(".card.sv").forEach(k=>{const on=svSel.has(k.dataset.id);k.classList.toggle("sel",on);k.querySelector(".tick").checked=on});savedBar(svVisible,svFiltered)}
$("#list").addEventListener("change",e=>{if(!e.target.matches(".tick"))return;const id=e.target.closest(".card").dataset.id;
 if(e.target.checked)svSel.add(id);else svSel.delete(id);markSaved()});
$("#list").addEventListener("click",e=>{const b=e.target.closest(".pl");if(!b)return;const k=b.closest(".card"),u="/media/"+encodeURIComponent(k.dataset.id);
 k.classList.add("open");b.outerHTML=`<video class="vid" controls playsinline poster="${u}/thumb.jpg" src="${u}/clip.mp4"></video>`;
 const v=k.querySelector("video");v.onerror=()=>{if(v.getAttribute("src"))toast("This video cannot be played. It may be damaged, or the USB drive was disconnected.",true)};v.focus();v.play().catch(()=>{})});
let qT;$("#q").addEventListener("input",e=>{clearTimeout(qT);qT=setTimeout(()=>{q=e.target.value;showN=PAGE_N;render()},150)});
$("#who").onchange=e=>{who=e.target.value;showN=PAGE_N;saveF();render()};
$("#plat").onchange=e=>{plat=e.target.value;who="";showN=PAGE_N;saveF();render()};
$("#nich").onchange=e=>{nicheF=e.target.value;showN=PAGE_N;saveF();render()};
$("#sort").value=sortBy;$("#sort").onchange=e=>{sortBy=e.target.value;showN=PAGE_N;saveF();render()};
function setView(v){view=v==="feed"?"feed":"grid";saveF();document.body.classList.toggle("feed",view==="feed");
 document.querySelectorAll("[data-view]").forEach(b=>b.classList.toggle("on",b.dataset.view===view));
 $("#list").classList.toggle("feed",view==="feed");$("#list").scrollTop=0;if(typeof feedStop==="function"&&view!=="feed")feedStop();lastSig="";render()}
document.addEventListener("click",e=>{const b=e.target.closest("[data-view]");if(b)setView(b.dataset.view)});
fetch("/api/niches").then(r=>r.ok?r.json():null).then(d=>{if(!d||!Array.isArray(d.packs))return;for(const p of d.packs)if(p&&p.id&&p.name)nicheNames[p.id]=String(p.name);render()}).catch(()=>{});
$("#clr").onclick=()=>{q="";who="";plat="";nicheF="";onlyB=onlyS=onlyR=onlyL=false;$("#q").value="";["#fb","#fs","#fr"].forEach(s=>{$(s).classList.remove("on");$(s).setAttribute("aria-pressed","false")});showN=PAGE_N;saveF();render()};
document.addEventListener("keydown",e=>{if(e.key==="/"&&!["INPUT","TEXTAREA","SELECT"].includes((document.activeElement||{}).tagName)){e.preventDefault();$("#q").focus()}});
$("#fb").onclick=()=>{onlyB=!onlyB;if(onlyB)toast("Bangers are the few clips that stand out most.");$("#fb").classList.toggle("on",onlyB);$("#fb").setAttribute("aria-pressed",onlyB);showN=PAGE_N;render()};
$("#fs").onclick=()=>{onlyS=!onlyS;$("#fs").classList.toggle("on",onlyS);$("#fs").setAttribute("aria-pressed",onlyS);showN=PAGE_N;render()};
$("#fr").onclick=()=>{onlyR=!onlyR;$("#fr").classList.toggle("on",onlyR);$("#fr").setAttribute("aria-pressed",onlyR);showN=PAGE_N;render()};
async function copyText(txt,what){
 try{if(!navigator.clipboard||!window.isSecureContext)throw 0;await navigator.clipboard.writeText(txt)}
 catch(e){const ta=document.createElement("textarea");ta.value=txt;ta.style.cssText="position:fixed;top:0;left:0;opacity:.01";document.body.appendChild(ta);ta.focus();ta.select();
  let ok=false;try{ok=document.execCommand("copy")}catch(e2){}ta.remove();if(!ok){window.prompt("Copy the "+what+":",txt);return false}}
 toast(what.charAt(0).toUpperCase()+what.slice(1)+" copied");return true}
async function copyCap(id){
 const j=await (await fetch("/api/clips/"+encodeURIComponent(id)+"/caption")).json();await copyText(j.caption||"","caption")}
document.addEventListener("click",e=>{if(e.target.closest('a.lnk[href$="/download"]')&&wmInfo.on&&wmInfo.text)toast("Preparing the watermarked download, this can take a few seconds")});
document.addEventListener("click",async e=>{const b=e.target.closest("button.cpy");if(!b)return;
 if(await copyText(b.dataset.copy,b.classList.contains("all")?"links":"link")){const t=b.textContent;b.textContent="Copied";b.classList.add("done");setTimeout(()=>{b.textContent=t;b.classList.remove("done")},1600)}});
$("#list").addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target.matches("textarea.t"))e.preventDefault()});
$("#list").addEventListener("input",e=>{if(e.target.matches("textarea.t"))cnt(e.target);const cd=e.target.closest(".card");if(cd&&e.target.matches("textarea.t,textarea.d")){cd.classList.add("dirty");keepDraft(cd)}});
$("#list").addEventListener("click",e=>{const b=e.target.closest("button.sn");if(!b)return;const v=b.closest(".card").querySelector("video");if(!v)return;
 const t=Math.max(0,Number(b.dataset.t)||0);if(!v.getAttribute("src")&&v.dataset.src)v.src=v.dataset.src;
 const go=()=>{try{v.currentTime=t}catch(e){}v.play().catch(()=>{})};
 if(v.readyState>0)go();else{v.addEventListener("loadedmetadata",go,{once:true});v.load()}});
$("#list").addEventListener("click",async e=>{
 if(e.target.id==="more"){showN+=PAGE_N;render();return}
 const b=e.target.closest("button.b[data-a]");if(!b)return;const card=b.closest(".card"),id=card.dataset.id,a=b.dataset.a;
 const t=card.querySelector("textarea.t"),d=card.querySelector("textarea.d");
 if(a==="copycap"){try{await copyCap(id)}catch(err){toast(err.message||"Copy failed",true)}return}
 if(a==="postto"){openPicker(b,card);return}
 const sr=(clips.find(c=>c.id===id)||{}).series;
 if(a==="reject"&&sr&&!confirm(sr.started?"Part 1 is on your channel and announces this part. Reject it and leave the story without an end?":"Reject this part? Then no part of this story is posted."))return;
 const body=t?{title:t.value,description:d.value}:{},was=drafts.get(id);
 const label=b.textContent,all=card.querySelectorAll("button.b");
 busy=true;all.forEach(x=>x.disabled=true);
 try{await api(`/api/clips/${encodeURIComponent(id)}/${a}`,body);if(drafts.get(id)===was)drafts.delete(id);      // what was typed since then stays
  toast(a==="save"?"Saved":a==="reject"?"Rejected. You find it under Rejected.":a==="language"?"Thanks. It can be posted now.":"Moved to Up next")}
 catch(err){toast(err.message,true)}
 finally{busy=false;b.textContent=label;all.forEach(x=>x.disabled=false);lastSig="";load(true)}});
// ---- "Post to..." picker (one small popover for the whole page; built from the clip's posts and the account list)
let popId="";
function closePicker(){const p=$("#pop"),back=p.contains(document.activeElement)&&popId?document.querySelector(`.card[data-id="${CSS.escape(popId)}"] [data-a=postto]`):null;p.classList.remove("on");p.replaceChildren();popId="";if(back)back.focus()}
function openPicker(btn,card){
 const id=card.dataset.id,c=clips.find(x=>x.id===id);if(!c)return;
 const p=$("#pop");if(popId===id){closePicker();return}
 popId=id;p.replaceChildren();
 const mk=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e};
 const list=accts.filter(a=>a.enabled&&["connected","error"].includes(a.state));
 const byAcc={};for(const x of c.posts||[])byAcc[x.account_id]=x;
 const elig=new Set(c.eligible_accounts||[]);
 p.append(mk("h3","","Post this clip"),mk("div","pt",(card.querySelector("textarea.t")||{}).value||c.title||""));
 const rows=[],go=mk("button","b post","Post");go.style.flex="none";
 const upd=()=>{const n=rows.filter(r=>r.cb.checked&&!r.cb.disabled).length;go.textContent=n?`Post to ${n} account${n==1?"":"s"}`:"Choose an account";go.disabled=!n};
 if(!list.length){const e=mk("div","ph","No channel is connected. ");const a=mk("a","","Connect a channel");a.href="#accounts";a.onclick=()=>closePicker();e.append(a);p.append(e)}
 for(const a of list){const ps=byAcc[a.id],st=ps?ps.status:"";
  const row=mk("div","prow"),cb=mk("input");cb.type="checkbox";cb.id="pk-"+a.id;
  const info=mk("div","pi"),lab=mk("label","pl");lab.htmlFor=cb.id;
  const bd=mk("span","pb "+a.platform,a.platform==="youtube"?"YouTube":a.platform==="instagram"?"Instagram":a.platform);
  lab.append(mk("b","",a.name||a.id),bd);info.append(lab);
  if(st==="posted"){cb.checked=true;cb.disabled=true;const h=mk("div","ph","Already posted ");if(ps.url){const l=mk("a","","view");l.href=ps.url;l.target="_blank";l.rel="noopener";h.append(l)}info.append(h)}
  else if(st==="posting"||st==="queued"){cb.checked=true;cb.disabled=true;info.append(mk("div","ph",st==="queued"?"Queued":"Posting now…"))}
  else if(st==="failed"){lab.append(mk("span","ph","(retry)"));info.append(mk("div","pe",ps.error||"The last attempt failed"))}
  else if(elig.has(a.id))cb.checked=true;
  if(c.status==="pending"&&st!=="posted"&&st!=="posting"&&st!=="queued"&&st!=="failed"&&!elig.has(a.id))info.append(mk("div","ph",c.fault?"This clip has a fault, so it cannot be posted.":"Clipper would not post this one by itself. You can."));
  if(!cb.disabled&&a.platform==="youtube"&&a.last_wall&&Date.now()/1000-a.last_wall<1500)info.append(mk("div","pe",`The last post here was ${Math.max(1,Math.round((Date.now()/1000-a.last_wall)/60))} min ago. Clipper itself keeps 25 minutes between posts. You can still post.`));
  if(a.state==="error"&&!cb.disabled){cb.checked=false;info.append(mk("div","pe",(a.error||"The last post to this account failed.")+" You can try again."))}
  cb.onchange=upd;row.append(cb,info);p.append(row);rows.push({a,cb})}
 const out=mk("div");const act=mk("div","row"),cl=mk("button","b","Close");cl.onclick=closePicker;act.append(go,cl);p.append(out,act);upd();
 go.onclick=async()=>{
  const sel=rows.filter(r=>r.cb.checked&&!r.cb.disabled).map(r=>r.a.id);if(!sel.length)return;
  const t=card.querySelector("textarea.t"),d=card.querySelector("textarea.d");
  if(card.dataset.sens&&!confirm(`This clip was flagged: ${card.dataset.sens}. Have you checked it against the rules of the platforms you chose?`))return;
  if(t&&t.value.length>100){toast("Title is over 100 characters",true);return}
  go.disabled=true;out.replaceChildren();
  const body={accounts:sel},was=drafts.get(id);if(t){body.title=t.value;body.description=d?d.value:""}
  try{const j=await api(`/api/clips/${encodeURIComponent(id)}/post-to`,body);if(drafts.get(id)===was)drafts.delete(id);
   const nm=x=>(accts.find(a=>a.id===x)||{}).name||x;
   for(const x of j.accepted||[])out.append(mk("div","ph","Started: "+nm(x)));
   for(const r of j.rejected||[])out.append(mk("div","pe",nm(r.account_id)+": "+r.reason));
   if((j.accepted||[]).length)sent.add(id);toast("Posting started. This can take a minute.");rows.forEach(r=>{if(sel.includes(r.a.id)&&(j.accepted||[]).includes(r.a.id))r.cb.disabled=true});go.textContent="Started"}
  catch(err){out.append(mk("div","pe",err.message));go.disabled=false}
  lastSig="";load(true)};
 const rb=btn.getBoundingClientRect();if(rb.top<80||rb.bottom>innerHeight-8)btn.scrollIntoView({block:"center"});
 const r=btn.getBoundingClientRect();p.classList.add("on");
 p.style.left=Math.max(12,Math.min(r.left,innerWidth-p.offsetWidth-12))+"px";
 const below=r.bottom+6,top=below+p.offsetHeight>innerHeight-8?r.top-p.offsetHeight-6:below;p.style.top=Math.max(8,Math.min(top,innerHeight-p.offsetHeight-8))+"px";(p.querySelector("input:not(:disabled)")||cl).focus({preventScroll:true})}
document.addEventListener("click",e=>{if(popId&&!e.target.closest("#pop")&&!e.target.closest("button[data-a=postto]"))closePicker()});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&popId)closePicker()});
document.querySelectorAll("[data-view]").forEach(b=>b.classList.toggle("on",b.dataset.view===view));
document.body.classList.toggle("feed",view==="feed");$("#list").classList.toggle("feed",view==="feed");
const SUN='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/></svg>';
const curTheme=()=>document.documentElement.dataset.theme||(matchMedia("(prefers-color-scheme: light)").matches?"light":"dark");
function paintTheme(){const t=curTheme(),nx=t==="dark"?"light":"dark";
 document.querySelectorAll(".themebtn").forEach(b=>{b.innerHTML=t==="dark"?SUN:MOON;b.title="Switch to "+nx+" theme";b.setAttribute("aria-label","Switch to "+nx+" theme")})}
$("#theme").classList.add("themebtn");
(()=>{const fc=$("#fcnt");if(fc){const b=document.createElement("button");b.type="button";b.className="hbtn icon themebtn";b.style.flex="none";fc.after(b)}})();
document.addEventListener("click",e=>{if(!e.target.closest(".themebtn"))return;const nx=curTheme()==="dark"?"light":"dark";
 document.documentElement.dataset.theme=nx;try{localStorage.setItem("reviewTheme",nx)}catch(err){}paintTheme()});
matchMedia("(prefers-color-scheme: light)").addEventListener("change",paintTheme);paintTheme();
(()=>{const h=document.querySelector("body>header"),set=()=>document.documentElement.style.setProperty("--hdr-h",(getComputedStyle(h).position==="sticky"?h.offsetHeight:0)+"px");
 set();if(window.ResizeObserver)new ResizeObserver(set).observe(h);addEventListener("resize",set)})();
const SU_TXT=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function loadSetup(){const box=document.getElementById("setup");if(!box)return;
 try{const r=await fetch("/api/setup");if(!r.ok)return;const d=await r.json();
  hmSetup=!!d&&Array.isArray(d.steps)&&!d.all_done;home();if(!hmSetup){box.hidden=true;box.innerHTML="";return}
  box.innerHTML=`<section class="su" aria-labelledby="su-h"><div class="su-h"><h2 id="su-h">Get set up</h2><span>${d.done} of ${d.total} done</span></div>
  <p class="su-d">Three steps, then Clipper starts to make clips.</p><ol>`+d.steps.map((s,i)=>`<li class="${s.done?"done":""}"><span class="su-n" aria-hidden="true">${s.done?"✓":i+1}</span>
  <div><div class="su-t">${SU_TXT(s.title)}${s.done?'<span class="sr"> (done)</span>':""}</div><div class="su-s">${SU_TXT(s.detail)}</div>${s.done?"":`<a class="su-go" href="${SU_TXT(s.href)}" aria-label="${SU_TXT(s.title)}">Set up</a>`}</div></li>`).join("")+`</ol></section>`;
  box.hidden=false}catch(e){}}
loadSetup();setInterval(loadSetup,30000);addEventListener("hashchange",()=>{if(!location.hash.startsWith("#settings"))loadSetup()});
// a message on the phone links to one clip (/?clip=id) or to all that wait (/?clip=)
const askd=new URLSearchParams(location.search).get("clip");if(askd!==null)history.replaceState(null,"",location.pathname+"#"+(cur="pending"));
load(true).then(()=>{if(askd)return showClip(askd);if(askd==="")$("#list").scrollIntoView()}).catch(gone);loadHomeGp();setInterval(()=>load(false).catch(gone),30000);setInterval(()=>{if(!document.hidden)loadHomeGp()},300000);
addEventListener("hashchange",()=>{const k=location.hash.slice(1);if(k!==cur&&TABS.some(t=>t[0]===k)){dropR();cur=k;lastSig="";showN=PAGE_N;load(true).catch(gone)}else if(!location.hash.startsWith("#settings"))loadHomeGp()});
$("#flt").onclick=()=>{const o=$("#tools").classList.toggle("open");$("#flt").setAttribute("aria-expanded",o)};
</script></body></html>
"""


from . import growth_page as _growth, levels as _levels, panel as _panel, setups_page as _setups, viewers_page as _viewers  # noqa: E402

PAGE = (PAGE.replace("@@ICON@@", ICON, 1).replace("@@MARK@@", MARK, 1).replace("</style>", _panel.CSS + _panel.FEED_CSS + _viewers.CSS + _setups.CSS + _growth.CSS + "</style>", 1)
        .replace('<main id="list"></main>', _panel.FEED_HTML + '<main id="list"></main>', 1)
        .replace("</script></body></html>", "</script><script>" + _panel.FEED_JS + "</script></body></html>", 1)
        .replace("<!--gear-->", _panel.BUTTON, 1)
        .replace('<main id="list"></main>', '<main id="list"></main>' + _panel.HTML, 1)
        .replace("</script></body></html>", "</script><script>" + _panel.JS + "</script><script>" + _viewers.JS + "</script><script>" + _setups.JS + "</script><script>" + _growth.JS + "</script></body></html>", 1)
        .replace("<!--viewers-nav-->", _viewers.NAV + _growth.NAV, 1).replace("<!--viewers-->", _viewers.HTML.replace("<!--setup-->", _setups.HTML, 1) + _growth.HTML, 1))
PAGE_ID = f"{zlib.crc32(PAGE.encode()):08x}"          # another one after an update: an open page sees it and loads itself again
PAGE = PAGE.replace("@@PAGE@@", PAGE_ID, 1)
