"""Pause / resume video making (the Pause button in AutoTube Studio).

A small file in the data folder says "paused", so it works across processes: the Studio, the background
autopilot and a command-line run all see it. A video that is being made stops at the next safe point (between
steps, or between shots while rendering) and waits there, keeping everything it has done so far; nothing is
cut off mid-download, mid-encode or mid-upload. The autopilot doesn't start new videos while paused. Resume
carries on exactly where it stopped."""
from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Callable

from .utils import data_home, log

_lock = threading.Lock()


def _file():
    return data_home() / "paused"


def is_paused() -> bool:
    return _file().exists()


def paused_since() -> str | None:
    try:
        return _file().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def set_paused(paused: bool) -> None:
    if paused:
        _file().write_text(dt.datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        log.info("Video making paused (press Resume in AutoTube Studio to carry on)")
    else:
        _file().unlink(missing_ok=True)
        log.info("Video making resumed")


def wait_if_paused(on_wait: Callable[[], None] | None = None, stop: threading.Event | None = None,
                   poll: float = 2.0) -> bool:
    """Block while paused. Calls on_wait once when the wait starts (e.g. to show "Paused" in the Studio).
    Returns True if it had to wait. Stops waiting early if `stop` is set."""
    if not is_paused():
        return False
    with _lock:  # one log line per pause, even when several render threads reach a safe point together
        if on_wait:
            try:
                on_wait()
            except Exception:
                pass
    while is_paused():
        if stop is not None:
            if stop.wait(poll):
                return True
        else:
            time.sleep(poll)
    return True
