"""Moves a clip's video to the USB drive once it is posted or rejected (clipper/storage.py), and deletes videos the user
picked under Saved videos. The title, thumbnail, score and post links always stay.

A clip must stay finished for GRACE_S first. Clips that are pending, failed, or queued / posting on any account are never
touched. The server file goes only when the copy is recorded, KEEP_S old and still on the drive with the same content, so a
crash or a pulled drive at any step leaves a good copy and the next sweep carries on from the row and the files.

Also deletes raw live recordings older than record.keep_hours on every channel (the recorder itself only prunes a channel
while that channel is live)."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from . import accounts, captions, notify, secrets, storage, thumbs
from .config import write_json_atomic
from . import platform_utils as pu
from .recorder import MIN_FREE
from .storage import DONE

log = logging.getLogger("clipper.janitor")
GRACE_S = 600
ROOM = 2 * MIN_FREE          # without a USB drive: under this the oldest finished videos are deleted
KEEP_S = 60
EVERY_S = 60
MAKING_S = 7200     # longer than any render with its retries; an older work folder was left by a crash
NOTICE_S = 86400


def finished(store, clip: dict | None) -> bool:
    return bool(clip) and clip["status"] in DONE and clip.get("ig_status") != "posting" and not any(
        p["status"] in ("queued", "posting") for p in store.posts_for_clip(clip["id"]))


def copies(cfg, clip_id: str) -> list[Path]:
    """The clip's watermarked copies. They can be made again at any time."""
    d = storage.clip_dir(cfg, clip_id)
    return [f for f in (d / "wm").glob("*.mp4") if f.is_file()] if d else []


def being_made(cfg, clip_id: str, now: float) -> bool:
    """The cutter keeps a work folder from the first look at a moment until its clip.mp4 is complete."""
    d = storage.clip_dir(cfg, clip_id)
    try:
        return bool(d) and now - (d / "work").stat().st_mtime < MAKING_S
    except OSError:
        return False


def delete_video(cfg, store, clip_id: str) -> int:
    """The user deletes one finished video, wherever it is. Disk space freed. Raises ValueError / OSError with the reason, and
    then the video is still there. The row goes first: after a crash the next sweep finishes the job."""
    clip = store.get(clip_id)
    if not finished(store, clip):
        raise ValueError("Only posted or rejected videos can be deleted, and not while one is being posted.")
    old, name, f = clip["path"], f"{clip_id}.mp4", storage.server_file(cfg, clip_id)
    if not old:
        return 0
    if being_made(cfg, clip_id, time.time()):
        raise ValueError("This video is being made again right now. Try again later.")
    usb = storage.on_usb(cfg, clip)
    if clip.get("saved_wall") and not usb and not f:
        raise storage.Unavailable(storage.NOT_CONNECTED)
    size = storage.size(cfg, "saved", name) if usb else None       # raises when the drive is gone: nothing changed yet
    if usb and size is None:                   # another drive is connected, or the file was taken away
        raise ValueError("This video is not on the USB drive that is connected.")
    if size is None:
        size = f.stat().st_size if f else 0
    freed = storage.space(size, storage.status(cfg)["cluster"]) if usb else 0
    if not store.set_video(clip_id, old, "", video_bytes=size):
        raise ValueError("This video changed just now. Try again.")
    if usb:
        try:
            storage.remove(cfg, "saved", name)
        except storage.Late:
            log.warning("the USB drive is slow: %s is deleted later", name)         # the row stays deleted; _repair finishes it
        except OSError:
            store.set_video(clip_id, "", old, idle=False)
            raise
    for x in [f, *copies(cfg, clip_id), cfg.clips_dir / clip_id / thumbs.BASE]:
        try:
            if x:
                b = x.stat().st_size
                x.unlink()
                freed += b
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("could not delete %s yet: %s", x, e)       # sweep tries again
    return freed


# ---------------------------------------------------------------- a copy of the clip list and the settings every night (data/backups)
BACKUPS = 7
BACKUP_HOUR = 3
DAMAGED = ".damaged"
BACKUP_FILES = ("settings.json", "streams.json", "accounts.json", "audiences.json", "names.json")       # accounts.json holds the names of the secrets, never one of them


def make_backup(cfg, now: float) -> Path:
    """data/backups/<day>/: it gets its name only after it was opened and read, so a folder with a name is a good copy."""
    root = Path(cfg.data_dir) / "backups"
    root.mkdir(mode=0o700, exist_ok=True)
    for d in root.glob(".new-*"):               # left by a kill
        shutil.rmtree(d, ignore_errors=True)
    new, dest = root / f".new-{os.getpid()}", root / time.strftime("%Y-%m-%d", time.localtime(now))
    new.mkdir(mode=0o700)
    try:
        with contextlib.closing(sqlite3.connect(cfg.db_path, timeout=30)) as src, contextlib.closing(sqlite3.connect(new / "clips.sqlite")) as dst:
            src.backup(dst)
        for name in BACKUP_FILES:
            with contextlib.suppress(FileNotFoundError):
                text = (Path(cfg.data_dir) / name).read_text(encoding="utf-8", errors="replace")
                try:
                    json.loads(text)
                except ValueError:
                    name += DAMAGED                 # the clip list and the other files are worth a copy all the same
                (new / name).write_text(secrets.scrub(text), encoding="utf-8")
        with contextlib.closing(sqlite3.connect(f"file:{new / 'clips.sqlite'}?mode=ro", uri=True)) as c:
            said = c.execute("PRAGMA integrity_check").fetchone()[0]
            c.execute("SELECT COUNT(*) FROM clips, (SELECT COUNT(*) FROM posts)").fetchone()
        if said != "ok":
            raise ValueError("the copied clip list is damaged")
        for f in new.iterdir():
            if f.suffix == ".json":
                json.loads(f.read_text(encoding="utf-8"))
        if dest.exists():
            shutil.rmtree(dest)
        new.rename(dest)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise
    for old in sorted(d for d in root.glob("????-??-??") if d.is_dir())[:-BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def backup_trouble(cfg) -> dict | None:
    """{at, why} while the nightly copy fails."""
    try:
        d = json.loads((Path(cfg.data_dir) / "backup_failed.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("why") else None
    except (OSError, ValueError):
        return None


class Janitor:
    def __init__(self, cfg, store, stop: threading.Event):
        self.cfg, self.store, self.stop_evt = cfg, store, stop
        self.seen: dict[str, float] = {}      # clip id -> when it was first seen finished
        self.repaired_at = 0.0
        self._warned = 0.0
        self.sweeping = 0.0                   # when the running sweep started, 0 = none
        self.backup_at = 0.0                  # not before: after a failed copy an hour later

    def _warn(self, msg, *args):
        if time.time() - self._warned > 3600:
            self._warned = time.time()
            log.warning(msg, *args)

    def sweep(self, now: float | None = None) -> int:
        try:
            with pu.file_lock(Path(self.cfg.data_dir) / "janitor.lock", blocking=False):
                self.sweeping = now or time.time()
                return self._sweep(self.sweeping)
        except pu.LockBusy:
            return 0
        finally:
            self.sweeping = 0.0

    def report(self, now: float | None = None):
        """Finished videos that cannot be saved fill the server disk: log it, and send at most one notice a day. Apart from
        sweep, which may itself be stuck on the drive."""
        now, cfg = now or time.time(), self.cfg
        usb = storage.status(cfg)
        why = usb["why"] or ("The copy to the USB drive has been stuck for over an hour."
                             if self.sweeping and now - self.sweeping > 3600 else "")
        if not why:
            return
        sizes = [f.stat().st_size for s in DONE for c in self.store.list(s) if c["path"] and not storage.on_usb(cfg, c)
                 and (f := storage.server_file(cfg, c["id"]))]
        if not sizes:
            return
        msg = f"{len(sizes)} finished video{'s' * (len(sizes) > 1)} ({sum(sizes) / 1e6:.0f} MB) waiting on the server disk. {why}" + ("" if usb["set_up"] else " When the disk is nearly full, the oldest ones are deleted.")
        self._warn("%s", msg)
        told = Path(cfg.data_dir) / "usb_notice"           # a file: the limit also holds over restarts
        if not told.exists() or now - told.stat().st_mtime > NOTICE_S:
            told.touch()
            os.utime(told, (now, now))
            notify.send(cfg, "storage", "Videos cannot be saved to the USB drive", msg)

    def drop_old(self, now: float | None = None) -> int:
        """A clip nobody posted for a week, longer when an account takes older ones, goes to Skipped and its video is deleted."""
        cfg = self.cfg
        most = max([7 * 24.0, *(float((a.get("criteria") or {}).get("max_age_hours") or 0) for a in accounts.list(cfg))])
        gone = self.store.too_old((now or time.time()) - most * 3600, "too old to post")
        for c in gone:
            for f in (cfg.clips_dir / c["id"] / "clip.mp4", *copies(cfg, c["id"]), cfg.clips_dir / c["id"] / thumbs.BASE):
                try:
                    f.unlink(missing_ok=True)
                except OSError as e:
                    log.warning("could not delete %s: %s", f, e)
        if gone:
            log.info("%d clip(s) waited more than %.0f days: skipped", len(gone), most / 24)
        return len(gone)

    def backup(self, now: float | None = None):
        """Once a night, and at once when there is none yet."""
        now, cfg = now or time.time(), self.cfg
        root, day = Path(cfg.data_dir) / "backups", time.strftime("%Y-%m-%d", time.localtime(now))
        there = {d.name for d in root.glob("????-??-??")} if root.exists() else set()
        done = day in there and not any((root / day).glob("*" + DAMAGED))        # with a damaged file it is tried again: the user may have repaired it
        if now < self.backup_at or done or there - {day} and time.localtime(now).tm_hour < BACKUP_HOUR:
            return
        note = Path(cfg.data_dir) / "backup_failed.json"
        try:
            made = make_backup(cfg, now)
            log.info("copied the clip list and the settings to %s", made)
            if bad := [f.stem for f in made.glob("*" + DAMAGED)]:
                raise ValueError(f"{' and '.join(sorted(bad))} cannot be read. Everything else was copied.")
            note.unlink(missing_ok=True)
        except (OSError, ValueError, sqlite3.Error) as e:
            self.backup_at = now + 3600
            why = "The disk is full." if getattr(e, "errno", None) == 28 or "disk is full" in str(e) else f"{e.__class__.__name__}: {e}"[:160]
            log.warning("the nightly copy failed: %s", why)
            first = not backup_trouble(cfg)
            with contextlib.suppress(OSError):
                write_json_atomic(note, {"at": now, "why": why})
            if first:
                notify.send(cfg, "storage", "The nightly copy of your clip list failed", "Clipper goes on and tries again every hour. " + why, phone="Clipper goes on and tries again every hour. The reason is on the start page.")

    def _sweep(self, now: float) -> int:
        cfg, store = self.cfg, self.store
        captions.drop_old_transcripts()
        todo = [c["id"] for s in DONE for c in store.list(s)
                if (storage.server_file(cfg, c["id"]) or copies(cfg, c["id"])) and finished(store, c)]
        self.seen = {i: self.seen.get(i, now) for i in todo}
        usb = storage.status(cfg)
        nearly_full = lambda: not usb["set_up"] and shutil.disk_usage(cfg.data_dir).free < ROOM        # noqa: E731
        if nearly_full():                      # nowhere to move them: the oldest go, before recording has to stop
            self.seen = dict(sorted(self.seen.items(), key=lambda x: (store.get(x[0]) or {}).get("created_wall") or 0))
        if usb["can_save"] and now - self.repaired_at > 3600:
            try:
                self._repair()
                self.repaired_at = now
            except OSError as e:
                self._warn("USB drive check failed: %s", e)
        n = 0
        for cid, since in list(self.seen.items()):
            if self.stop_evt.is_set():
                break
            clip = store.get(cid)              # read again: it may have changed
            if not finished(store, clip) or being_made(cfg, cid, now):
                continue
            try:
                f = storage.server_file(cfg, cid)
                if not clip["path"] and clip.get("video_bytes") is not None:      # deleted by the user: finish it
                    for x in [f, *copies(cfg, cid)]:
                        if x and now - x.stat().st_mtime > GRACE_S:      # a younger one may be the same clip made again
                            x.unlink(missing_ok=True)
                    continue
                if now - since < GRACE_S:
                    continue
                if clip["status"] == "uploaded":           # its title cannot be changed any more, so the thumbnail is final
                    (cfg.clips_dir / cid / thumbs.BASE).unlink(missing_ok=True)
                for x in copies(cfg, cid):
                    if now - x.stat().st_mtime > GRACE_S:      # a younger one may still be rendered or sent
                        x.unlink(missing_ok=True)
                if not f:
                    continue
                if storage.on_usb(cfg, clip):
                    self._drop_original(clip, f, now)
                elif clip["path"] and usb["can_save"] and storage.NAME_RE.fullmatch(cid + ".mp4"):
                    n += self._move(clip, f, now)
                elif clip["path"] and nearly_full() and store.set_video(cid, clip["path"], "", video_bytes=f.stat().st_size):
                    f.unlink()
                    log.info("deleted the video of %s: the disk is nearly full and no USB drive is set up", cid)
            except OSError as e:
                self.seen[cid] = now           # the others go first next time
                self._warn("%s stays on the server: %s", cid, e)
                if not storage.status(cfg)["can_save"]:
                    break
        if n:
            log.info("moved %d video(s) of posted or rejected clips to the USB drive", n)
        return n

    def _move(self, clip: dict, f: Path, now: float) -> int:
        name = clip["id"] + ".mp4"
        dest, size = storage.put(self.cfg, f, "saved", name)
        if self.store.set_video(clip["id"], clip["path"], str(dest), saved_wall=now, video_bytes=size):
            return 1
        self.repaired_at = 0.0                 # restored, deleted or being posted meanwhile: the copy is not wanted
        storage.remove(self.cfg, "saved", name)
        return 0

    def _drop_original(self, clip: dict, f: Path, now: float):
        if now - (clip.get("saved_wall") or 0) < KEEP_S:
            return                             # someone may just have been given the old path
        st = f.stat()
        name, bad = clip["id"] + ".mp4", None
        size = storage.size(self.cfg, "saved", name)
        if size == clip["video_bytes"] != st.st_size:
            if now - st.st_mtime > GRACE_S:    # a new cut that the store refused
                f.unlink()
            return
        if size is not None:
            try:
                if size == clip["video_bytes"] and storage.same(self.cfg, "saved", name, f):
                    f.unlink()
                    return
                bad = OSError("the copy was damaged")
            except storage.Unavailable:
                raise
            except OSError as e:
                bad = e
        # lost or damaged on the drive: the server file counts again, and is copied anew
        self.store.set_video(clip["id"], clip["path"], str(f), saved_wall=None)
        if bad:
            storage.note_error(self.cfg, bad)
            raise bad

    def _repair(self):
        """Hourly: remove cut-off copies, and copies whose clip was deleted or still counts on its server file."""
        storage.clean_parts(self.cfg, "saved")
        rows = {c["id"] + ".mp4": c for c in self.store.list()}
        for name in storage.names(self.cfg, "saved") or ():
            c = rows.get(name)                 # a file we do not know is left alone
            if c and not storage.on_usb(self.cfg, c) and (
                    c.get("video_bytes") is not None if not c["path"] else storage.server_file(self.cfg, c["id"])):
                storage.remove(self.cfg, "saved", name)

    def sweep_recordings(self, now: float | None = None) -> int:
        cutoff = (now or time.time()) - float(self.cfg.record.keep_hours) * 3600
        n = size = 0
        for f in Path(self.cfg.sessions_dir).glob("*/*/seg_*.ts"):
            try:
                st = f.stat()
                if st.st_mtime < cutoff:
                    f.unlink()
                    n, size = n + 1, size + st.st_size
            except OSError:      # the recorder may have pruned it first
                pass
        if n:
            log.info("deleted %d old recording segment(s) (%.0f MB)", n, size / 1e6)
        return n

    def _loop(self, job):
        while not self.stop_evt.wait(EVERY_S):
            try:
                job()
            except Exception:  # noqa: BLE001
                log.exception("video cleanup failed")

    def start(self):
        for job in (self.sweep, self.sweep_recordings, self.report, self.drop_old, self.backup):      # apart: a slow USB drive must not stop the others
            threading.Thread(target=self._loop, args=(job,), daemon=True, name=f"janitor-{job.__name__}").start()
