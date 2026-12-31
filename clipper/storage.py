"""Finished videos live on a USB drive, only in <usb_mount>/clipper/<sub>. The database says where each video is.

The drive is shared with other programs. Every step works through a folder handle opened after checking that a drive is
really mounted, so an unplugged drive makes the call fail instead of filling the empty mount folder on the system disk.
Names are checked, links are never followed, and nothing here deletes a folder."""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import threading
import time
from pathlib import Path

ROOT_DIR = "clipper"
SUB = ("saved", "gameplay")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.mp4")
DONE = ("uploaded", "rejected")
GB = 1e9
MIN_FREE_GB = 5          # never less, whatever the setting says: the camera recorder on the same drive stops under 2 GiB
BLOCK = 4 * 1024 * 1024
WAIT_S = 2.0             # how long a page or a post waits for the drive
NOT_CONNECTED = "The USB drive is not connected, so this video cannot be opened."


class Unavailable(OSError):
    """The drive cannot be used now. The message is shown to the user as it is."""


def _is_mount(fd: int, mount: str) -> bool:
    return os.fstat(fd).st_dev != os.stat(os.path.dirname(os.path.abspath(mount))).st_dev


def _min_free(cfg) -> float:
    return max(float(cfg.storage.min_free_gb), MIN_FREE_GB)


def _check_write(cfg, fd: int, size: int = 0):
    v = os.fstatvfs(fd)
    if v.f_flag & os.ST_RDONLY:
        raise Unavailable("The USB drive is read-only. Saved videos play but cannot be deleted. New ones stay on the server.")
    if v.f_bavail * v.f_frsize - size < _min_free(cfg) * GB:
        raise Unavailable(f"The USB drive has less than {_min_free(cfg):g} GB free. New videos stay on the server until there is space.")


@contextlib.contextmanager
def _mount(cfg):
    mount = os.path.expanduser(str(cfg.storage.usb_mount or "").strip())
    if not mount:
        raise Unavailable("No USB drive is set up. Videos stay on the server.")
    if os.open not in os.supports_dir_fd:
        raise Unavailable("Saving to a USB drive does not work on this system. Videos stay on the server.")
    try:
        fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise Unavailable("The USB drive is not connected. Saved videos cannot be opened, and new ones stay on the server.") from None
    try:
        if not _is_mount(fd, mount):
            raise Unavailable("The USB drive is not connected. Saved videos cannot be opened, and new ones stay on the server.")
        yield fd
    finally:
        os.close(fd)


_gate = threading.Lock()
_since = 0.0             # when the read that is running now started, 0 = none


class Late(Unavailable):
    """No answer in time, but the drive has the order and may still carry it out."""


def _ask(fn, wait: float | None = None):
    """fn() in a background thread, one at a time in the whole process. A drive that hangs blocks that thread and no other:
    the caller gets Unavailable after WAIT_S, and everybody else at once until the drive answers again."""
    global _since
    wait = wait or WAIT_S
    silent = Unavailable("The USB drive does not answer. Saved videos cannot be opened, and new ones stay on the server.")
    since = _since
    if (since and time.monotonic() - since > wait) or not _gate.acquire(timeout=wait):
        raise silent
    _since, box = time.monotonic(), []

    def work():
        global _since
        try:
            box.append((fn(), None))
        except BaseException as e:  # noqa: BLE001  (raised again in the caller)
            box.append((None, e))
        finally:
            _since = 0.0
            _gate.release()
    t = threading.Thread(target=work, daemon=True, name="usb-read")
    t.start()
    t.join(wait)
    if not box:
        raise Late(*silent.args)
    if box[0][1]:
        raise box[0][1]
    return box[0][0]


@contextlib.contextmanager
def usb(cfg, sub: str, need: int | None = None):
    """Handle of <usb_mount>/clipper/<sub>. need = bytes about to be written: checks the space and creates the folders."""
    if sub not in SUB:
        raise ValueError(f"unknown folder {sub!r}")
    with _mount(cfg) as fd:
        if need is not None:
            _check_write(cfg, fd, need)
        fds = []
        try:
            for name in (ROOT_DIR, sub):
                if need is not None:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(name, 0o700, dir_fd=fd)
                fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                fds.append(fd)
            yield fd
        finally:
            for f in fds:
                os.close(f)


def _error_file(cfg) -> Path:
    return Path(cfg.data_dir) / "usb_error.json"


def status(cfg) -> dict:
    """What the page shows. connected = videos open; can_save = new ones are moved. Never raises."""
    out = {"set_up": bool(str(cfg.storage.usb_mount or "").strip()), "connected": False, "can_save": False, "why": "",
           "free": 0, "total": 0, "cluster": 1}

    def look():
        with _mount(cfg) as fd:
            v = os.fstatvfs(fd)
            try:
                _check_write(cfg, fd)
                why = ""
            except Unavailable as e:
                why = str(e)
            return {"connected": True, "can_save": not why, "why": why, "free": v.f_bavail * v.f_frsize, "total": v.f_blocks * v.f_frsize,
                    "cluster": v.f_frsize}
    try:
        out.update(_ask(look))
        if out["why"]:
            return out
        err = json.loads(_error_file(cfg).read_text(encoding="utf-8"))["error"]
        out["why"] = f"The last copy to the USB drive failed ({err}). The videos stay on the server and are tried again."
    except FileNotFoundError:
        pass                                   # no failed copy
    except (OSError, ValueError, KeyError) as e:
        out["why"] = str(e)
    return out


def note_error(cfg, e: OSError):
    """Remember a failed copy for the page, until a copy works again."""
    with contextlib.suppress(OSError):
        _error_file(cfg).write_text(json.dumps({"error": e.strerror or str(e), "at": time.time()}), encoding="utf-8")


def space(size: int, cluster: int) -> int:
    """Bytes a file really takes: the drive hands out whole clusters (32 MB on a large exFAT drive)."""
    return -(-size // cluster) * cluster


def _name(name: str) -> str:
    if not NAME_RE.fullmatch(name):
        raise ValueError(f"bad file name {name!r}")
    return name


def usb_path(cfg, sub: str, name: str) -> Path:
    return Path(os.path.expanduser(str(cfg.storage.usb_mount or ""))) / ROOT_DIR / sub / _name(name)


def put(cfg, src: Path, sub: str, name: str) -> tuple[Path, int]:
    """Copy src to the drive. (path, bytes) only once the copy is complete and on the drive; src is never touched.
    Checks the size only; same() compares the content before the original is removed."""
    dest, part = usb_path(cfg, sub, name), _name(name) + ".part"
    try:
        with open(src, "rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            with usb(cfg, sub, need=size) as d:
                try:
                    out = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600, dir_fd=d)
                    with os.fdopen(out, "wb", buffering=0) as w:
                        while chunk := fh.read(BLOCK):
                            view = memoryview(chunk)
                            while view:
                                view = view[w.write(view):]
                        os.fsync(w.fileno())
                        got = os.fstat(w.fileno()).st_size
                    if got != size:
                        raise OSError(f"copied {got} of {size} bytes")
                    os.replace(part, name, src_dir_fd=d, dst_dir_fd=d)
                    os.fsync(d)
                except BaseException:
                    with contextlib.suppress(OSError):
                        os.unlink(part, dir_fd=d)
                    raise
    except Unavailable:
        raise
    except OSError as e:
        if sub == "saved":                     # the notice is about the saved videos only
            note_error(cfg, e)
        raise
    if sub == "saved":
        _error_file(cfg).unlink(missing_ok=True)
    return dest, size


def size(cfg, sub: str, name: str) -> int | None:
    """Bytes of a stored file, None when the drive is there but the file is not. Raises Unavailable without the drive."""
    _name(name)

    def look():
        with usb(cfg, sub) as d:
            st = os.stat(name, dir_fd=d, follow_symlinks=False)
            return st.st_size if stat.S_ISREG(st.st_mode) else None
    try:
        return _ask(look)
    except FileNotFoundError:
        return None


def same(cfg, sub: str, name: str, src: Path) -> bool:
    """Compare a stored file with src, byte by byte, read from the drive and not from memory. Slow: for the janitor only."""
    with usb(cfg, sub) as d, open(src, "rb") as a, \
            os.fdopen(os.open(_name(name), os.O_RDONLY | os.O_NOFOLLOW, dir_fd=d), "rb") as b:
        os.fsync(b.fileno())                   # only written pages can be dropped from memory
        os.posix_fadvise(b.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while True:
            x, y = a.read(BLOCK), b.read(BLOCK)
            if x != y:
                return False
            if not x:
                return True


def names(cfg, sub: str) -> set[str] | None:
    """Every file name in the folder, None when the drive cannot be read."""
    def look():
        with usb(cfg, sub) as d:
            return set(os.listdir(d))
    try:
        return _ask(look)
    except FileNotFoundError:
        return set()
    except OSError:
        return None


def remove(cfg, sub: str, name: str) -> int:
    """Delete one stored video. Bytes freed; 0 when it was already gone."""
    _name(name)

    def work():
        with usb(cfg, sub) as d:
            n = os.stat(name, dir_fd=d, follow_symlinks=False).st_size
            os.unlink(name, dir_fd=d)
            with contextlib.suppress(OSError):
                os.fsync(d)
            return n
    try:
        return _ask(work, 5 * WAIT_S)
    except FileNotFoundError:
        return 0


def clean_parts(cfg, sub: str):
    """Leftovers of a copy that was cut off. Only the one process that writes into `sub` may call this."""
    with contextlib.suppress(FileNotFoundError), usb(cfg, sub) as d:
        for n in os.listdir(d):
            if n.endswith(".part") and NAME_RE.fullmatch(n[:-5]):
                os.unlink(n, dir_fd=d)


# ---------------------------------------------------------------- where is a clip's video?
def clip_dir(cfg, clip_id: str) -> Path | None:
    """The clip's own folder on the server, None for an id or a link that leads out of clips/."""
    base = Path(cfg.clips_dir).resolve()
    d = base / str(clip_id)
    return d if d.parent == base and d.name not in ("", "..") and not d.is_symlink() else None


def server_file(cfg, clip_id: str) -> Path | None:
    d = clip_dir(cfg, clip_id)
    f = d and d / "clip.mp4"
    return f if f and f.is_file() and not f.is_symlink() else None


def on_usb(cfg, clip: dict) -> bool:
    name = f"{clip['id']}.mp4"
    return bool(NAME_RE.fullmatch(name) and cfg.storage.usb_mount and clip.get("path") == str(usb_path(cfg, "saved", name)))


def clip_video(cfg, clip: dict) -> Path | None:
    """The only way from a clip row to its video. The place follows from the id; the stored path only says which one."""
    if not clip.get("path"):
        return None
    f = server_file(cfg, clip["id"])
    if not on_usb(cfg, clip):
        return f
    if f and f.stat().st_size == clip["video_bytes"]:      # the original is still here: better than an unchecked copy
        return f
    with contextlib.suppress(OSError):
        if clip["video_bytes"] is not None and size(cfg, "saved", f"{clip['id']}.mp4") == clip["video_bytes"]:
            return Path(clip["path"])
    return None


def video_state(cfg, clip: dict, stored: set[str] | None) -> str:
    """server | usb | usb_missing (no drive) | lost (drive there, file not) | deleted | none. stored = names(cfg, "saved"),
    read once for a whole list."""
    if clip.get("status") == "skipped":
        return "none"
    if not clip.get("path"):
        return "none" if clip.get("video_bytes") is None else "deleted"
    usb_row = on_usb(cfg, clip)
    if usb_row and stored is not None and f"{clip['id']}.mp4" in stored:
        return "usb"
    if server_file(cfg, clip["id"]):
        return "server"
    if usb_row or clip.get("saved_wall"):
        return "lost" if usb_row and stored is not None else "usb_missing"
    return "deleted" if clip.get("status") in DONE else "none"


def no_video(cfg, clip: dict) -> str:
    """Why clip_video gave None, for the user."""
    return {"usb_missing": NOT_CONNECTED, "lost": "This video is not on the USB drive that is connected.",
            "usb": "The video on the USB drive is damaged, so it cannot be used.",
            "deleted": "This video was deleted."}.get(video_state(cfg, clip, names(cfg, "saved")), "This clip has no video.")
