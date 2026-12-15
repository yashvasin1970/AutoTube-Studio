"""Notices a video that is stuck: one that has made no progress for a long time (autopilot.stuck_minutes).

While the autopilot makes a video, every progress update and every log line from the threads making it count as a
sign of life. When none comes for stuck_minutes, the autopilot (see autopilot._run_watched):
  1. writes down where it got stuck (the step, and the line of code it was waiting in) in the log;
  2. stops the programs the video started (ffmpeg and the like), which usually lets the step fail normally;
  3. if it is still stuck after that, counts the try as failed (the retry comes later, as for any failure) and
     starts the autopilot again, which is the only way to free a step stuck inside Python (a network read that
     never ends, say)."""
from __future__ import annotations

import logging
import sys
import threading
import time
import traceback

JOB_THREADS = ("video-job", "job-runner")  # the autopilot's video, and AutoTube Studio's job queue
_WORKERS = ("ThreadPoolExecutor", "asyncio")  # helpers the video starts (footage downloads, the voice)

_lock = threading.Lock()
_state = {"active": False, "last": 0.0, "where": ""}


def begin() -> None:
    with _lock:
        _state.update(active=True, last=time.monotonic(), where="Starting")


def end() -> None:
    with _lock:
        _state["active"] = False


def beat(where: str | None = None) -> None:
    """A sign of life from the video being made."""
    with _lock:
        _state["last"] = time.monotonic()
        if where:
            _state["where"] = where


def idle_seconds() -> float:
    with _lock:
        return time.monotonic() - _state["last"] if _state["active"] else 0.0


def where() -> str:
    with _lock:
        return _state["where"]


def _counts(thread_name: str) -> bool:
    return thread_name in JOB_THREADS or thread_name.startswith(_WORKERS)


class _LogBeat(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if _state["active"] and _counts(record.threadName or ""):
            try:
                beat(record.getMessage()[:160])
            except Exception:  # noqa: BLE001 - a log line must never fail because of this
                beat()


_handler = _LogBeat(level=logging.INFO)


def install() -> None:
    """Count the app's log lines as signs of life (once per process)."""
    logger = logging.getLogger("autotube")
    if _handler not in logger.handlers:
        logger.addHandler(_handler)


def stacks() -> str:
    """Where the threads making the video are right now: the last lines of code each is in."""
    frames = sys._current_frames()
    out = []
    for t in threading.enumerate():
        if _counts(t.name) and t.ident in frames:
            lines = traceback.format_stack(frames[t.ident])[-6:]
            out.append(f"[{t.name}]\n" + "".join(lines).rstrip())
    return "\n".join(out) or "(no video thread found)"
