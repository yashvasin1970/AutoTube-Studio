"""Updates load by themselves.

AutoTube's code lives in the OneDrive folder, so a change made on one PC (or by Claude) reaches every PC
that runs from that folder. But a running autopilot or AutoTube Studio keeps the code it loaded when it
started. So each one restarts itself to load the new version, and only when it is safe:
  - between videos, never while one is being made or uploaded;
  - once the files have stopped changing for a while (OneDrive may still be bringing the rest, or the
    change may still be in progress);
  - once the new version loads without errors, checked first in a separate Python process. A version
    that doesn't load (for example a package is missing until setup.bat runs) is skipped and logged.
Turn it off with `autopilot.restart_on_update: false` in config.yaml."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

from .utils import ROOT, log

SETTLE_SECONDS = float(os.environ.get("AUTOTUBE_UPDATE_SETTLE", 120))  # unchanged this long before a restart
CODE_FILES = ("main.py", "requirements.txt", "autotube/*.py", "autotube/web/*")
LOAD_CHECK = "import autotube.autopilot, autotube.dashboard, autotube.desktop, autotube.pipeline"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def code_stamp(root: Path | None = None) -> str:
    """A fingerprint of the app's code (file names and contents, not config.yaml or topics)."""
    root = root or ROOT
    h = hashlib.sha1()
    for pattern in CODE_FILES:
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                try:
                    data = path.read_bytes()
                except OSError:  # OneDrive is writing it right now: try again next time
                    data = b"?"
                h.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha1(data).digest())
    return h.hexdigest()[:16]


VERSION = code_stamp()  # the code this process loaded when it started


def console_python() -> str:
    """python.exe next to pythonw.exe: the load check needs a normal interpreter to report errors."""
    exe = Path(sys.executable)
    python = exe.with_name("python.exe")
    return str(python if exe.name.lower() == "pythonw.exe" and python.exists() else exe)


def loads_ok(root: Path | None = None) -> tuple[bool, str]:
    """Does the code on disk load (every module imports) in a fresh Python?"""
    try:
        res = subprocess.run([console_python(), "-c", LOAD_CHECK], cwd=str(root or ROOT), capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if res.returncode == 0:
        return True, ""
    lines = [line for line in (res.stderr or "").strip().splitlines() if line.strip()]
    return False, lines[-1] if lines else f"exit code {res.returncode}"


def self_heal_on() -> bool:
    """self_heal in config.yaml (on unless it says false)."""
    try:
        from .config import load_config

        return bool(load_config().get("self_heal", True))
    except Exception:  # noqa: BLE001 - a config that can't be read doesn't stop a repair
        return True


def enabled(cfg: dict) -> bool:
    return bool((cfg.get("autopilot") or {}).get("restart_on_update", True))


class Watcher:
    """Answers "is a new version ready to load?" for a long-running process. Cheap to ask every minute."""

    def __init__(self, settle: float = SETTLE_SECONDS, root: Path | None = None, version: str | None = None):
        self.root = root or ROOT
        self.version = version or (VERSION if root is None else code_stamp(self.root))
        self.settle = settle
        self._seen: tuple[str, float] | None = None  # the newest code seen on disk, and since when
        self._verdict: dict[str, bool] = {}  # stamp -> loads without errors

    def ready(self) -> bool:
        stamp = code_stamp(self.root)
        if stamp == self.version:
            self._seen = None
            return False
        now = time.monotonic()
        if self._seen is None or self._seen[0] != stamp:
            if self._seen is None:
                log.info("AutoTube was updated; the new version loads once nothing is being made")
            self._seen = (stamp, now)
            return False
        if now - self._seen[1] < self.settle:
            return False
        if stamp not in self._verdict:
            ok, why = loads_ok(self.root)
            if not ok and "No module named" in why and self_heal_on():
                from . import selfheal  # the new version needs a package this PC doesn't have yet

                log.info("AutoTube was updated and needs a package this PC doesn't have (%s); installing it", why)
                if selfheal.install_requirements(self.root, force=True):
                    ok, why = loads_ok(self.root)
            self._verdict[stamp] = ok
            if not ok:
                log.warning("AutoTube was updated, but the new version doesn't load on this PC (%s); "
                            "keeping the running version. Running setup.bat usually fixes this.", why)
        return self._verdict[stamp]
