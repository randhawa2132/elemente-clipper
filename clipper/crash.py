"""Did the program go down while it worked on something? Whatever is tried again after a restart writes down the process that worked on it,
and is left out after TIMES crashes: otherwise one bad video stops everything else for ever.

A stop by the user or by the service is not a crash. When the memory limit is hit the service kills one child (ffmpeg) and then stops the
rest in the normal way, so that looks like a normal stop: the counter of the control group tells them apart."""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from .config import write_json_atomic

log = logging.getLogger("clipper.crash")
TIMES = 3
KILL_S = 10.0       # a stop that comes this soon after a kill, or up to twice as long, belongs to it


def _killed() -> int:
    """How often the memory limit of our service killed something, 0 where there is no such counter."""
    try:
        group = Path("/proc/self/cgroup").read_text().split("::", 1)[1].split("\n")[0]
        return int(dict(ln.split() for ln in Path(f"/sys/fs/cgroup{group}/memory.events").read_text().splitlines())["oom_kill"])
    except (OSError, ValueError, LookupError):
        return 0


_before = _killed()


def out_of_memory() -> bool:
    """Did the memory limit just kill something? Ask when the stop came: then the service stops because of it."""
    return _killed() > _before


def forget_kills(stop: threading.Event) -> None:
    """Until the stop: a kill that the service survived (OOMPolicy=continue) has nothing to do with a stop hours later."""
    global _before
    seen = _before
    while not stop.wait(KILL_S):
        _before, seen = seen, _killed()


def _file(cfg) -> Path:
    return Path(cfg.data_dir) / "clean_stops.json"


def _clean(cfg) -> list[int]:
    try:
        return [int(x) for x in json.loads(_file(cfg).read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def note_stop(cfg) -> None:
    if not out_of_memory():
        write_json_atomic(_file(cfg), [*_clean(cfg), os.getpid()][-5:])


def watch_stop(cfg, stop: threading.Event) -> threading.Thread:
    """Written at the moment the stop is asked for: a job that takes too long to end is killed later, and that is no crash either.
    Join it before the program ends after a stop."""
    def wait():
        forget_kills(stop)
        try:
            note_stop(cfg)
        except OSError as e:
            log.warning("the stop could not be written down: %s", e)
    t = threading.Thread(target=wait, daemon=True, name="note-stop")
    t.start()
    return t


def was(cfg, pid) -> bool:
    """The process that worked on it is gone, and not because it was asked to stop."""
    return bool(pid) and pid != os.getpid() and pid not in _clean(cfg)
