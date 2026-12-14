"""Self-heal: AutoTube fixes the problems it can fix by itself, instead of failing and waiting for you.

After a video fails, the error is read and, where the cause is one AutoTube can fix, it is fixed before the next
try (which then comes sooner, with the growing gaps of autopilot.busy_retry_hours):
- the disk is full: old work folders of stopped videos and the least-used half of the cache are deleted;
- a Python package is missing (often right after an update): requirements.txt is installed again;
- a cached clip, picture or voice file is broken (cut off by a crash, a full disk or OneDrive): it is deleted, so
  the next try downloads or records it again.

And at other times:
- an update whose code needs a package this PC doesn't have yet gets it installed, then loads (updates.py);
- a config.yaml that can't be read (a typo, or OneDrive caught it half-written) is replaced, for this run, by the
  last copy that could be read, and you get a warning (config.py); your file itself is left as it is;
- the background autopilot starts itself again after an unexpected crash (main.py autopilot).

Nothing here touches a finished video, the history or your settings file. Turn it off with self_heal: false in
config.yaml.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

from .utils import ROOT, data_home, log

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
PIP_EVERY_SECONDS = 3600  # requirements.txt is installed at most this often, so a package that can't install
                          # doesn't turn every try into a long pip run
WORK_KEEP_SECONDS = 1800  # on a full disk, work folders untouched this long are deleted (not the running video's)

_DISK_FULL = re.compile(r"no space left on device|not enough space on the disk|disk (is )?full|errno 28\b"
                        r"|winerror 112\b|database or disk is full", re.IGNORECASE)
_MISSING_MODULE = re.compile(r"No module named '?([\w.]+)'?|cannot import name '?(\w+)'? from '?([\w.]+)'?")
_BROKEN_MEDIA = re.compile(r"moov atom not found|invalid data found when processing input|end of file"
                           r"|could not find codec parameters|error while decoding|truncated|corrupt"
                           r"|file is not a zip file|unexpected end of file|cannot identify image file"
                           r"|file does not start with riff id|not a wav file", re.IGNORECASE)


def enabled(cfg: dict | None) -> bool:
    return bool((cfg or {}).get("self_heal", True))


def error_text(error: BaseException | str) -> str:
    """The whole story of an error: its traceback and every error it came from (ffmpeg's message is often there)."""
    if isinstance(error, BaseException):
        return "".join(traceback.format_exception(type(error), error, error.__traceback__))
    return str(error)


# ---------------------------------------------------------------- the fixes

def install_requirements(root: Path | None = None, force: bool = False) -> bool:
    """pip install -r requirements.txt with the app's own Python. At most once an hour unless forced."""
    root = root or ROOT
    req = root / "requirements.txt"
    if not req.exists():
        return False
    stamp = data_home() / "selfheal_pip.stamp"
    try:
        if not force and time.time() - stamp.stat().st_mtime < PIP_EVERY_SECONDS:
            log.info("Self-heal: packages were installed less than an hour ago; not again yet")
            return False
    except OSError:
        pass
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    exe = Path(sys.executable)
    python = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe  # pip needs a console
    if not python.exists():
        python = exe
    log.info("Self-heal: installing the packages AutoTube needs (requirements.txt)")
    try:
        res = subprocess.run([str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r",
                              str(req)], cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=1200, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("Self-heal: couldn't install the packages: %s", exc)
        return False
    if res.returncode != 0:
        last = [line for line in (res.stderr or res.stdout or "").splitlines() if line.strip()][-1:]
        log.warning("Self-heal: installing the packages failed: %s", last[0] if last else res.returncode)
        return False
    log.info("Self-heal: packages installed")
    return True


def free_disk_space(root: Path | None = None, cfg: dict | None = None) -> int:
    """Old work folders of stopped videos, then the least-used half of the cache. Returns MB freed."""
    from . import housekeeping

    root = root or data_home()
    freed = 0
    cutoff = time.time() - WORK_KEEP_SECONDS
    work = root / "work"
    if work.is_dir():
        for d in work.iterdir():
            if not d.is_dir():
                continue
            try:  # when its newest file was written (a folder's own date also moves when it's listed or tidied)
                files = [f for f in d.rglob("*") if f.is_file()]
                newest = max(f.stat().st_mtime for f in files) if files else d.stat().st_mtime
            except (OSError, ValueError):
                continue
            if newest < cutoff:
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                shutil.rmtree(d, ignore_errors=True)
                if not d.exists():
                    freed += size
    cache = root / "cache"
    if cache.is_dir():
        used = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file())
        cap = float(housekeeping.settings(cfg)["max_cache_gb"])
        target_gb = min(cap, used / 1024 ** 3) / 2  # half of what's there now (or of the cap)
        if target_gb > 0:
            _, bytes_freed = housekeeping.cap_cache(root, target_gb)
            freed += bytes_freed
    mb = round(freed / 1024 ** 2)
    log.info("Self-heal: the disk was full; freed %d MB (old work folders and the least-used cache)", mb)
    return mb


def broken_files(text: str, root: Path | None = None) -> list[Path]:
    """Files under the data folder's cache that an error message names (they're the ones ffmpeg choked on)."""
    root = (root or data_home()).resolve()
    cache = root / "cache"
    found: list[Path] = []
    for m in re.finditer(r"([A-Za-z]:[\\/][^\s'\"<>|:*?]+|/[^\s'\"<>|:*?]+)", text):
        raw = m.group(1).rstrip(".,;)]")
        try:
            p = Path(raw).resolve()
        except (OSError, ValueError):
            continue
        if p.is_file() and cache in p.parents and p not in found:
            found.append(p)
    return found


# ---------------------------------------------------------------- after a failure

def heal(error: BaseException | str, cfg: dict | None = None, root: Path | None = None) -> list[str]:
    """Read why a video failed and fix what can be fixed. Returns what was done, in plain words (empty: nothing
    to fix here, or self-heal is off)."""
    if not enabled(cfg):
        return []
    text = error_text(error)
    done: list[str] = []
    try:
        if _DISK_FULL.search(text):
            mb = free_disk_space(root, cfg)
            done.append(f"freed {mb} MB of disk space")
        missing = _MISSING_MODULE.search(text)
        if missing and install_requirements():
            done.append(f"installed the missing package ({next(g for g in missing.groups() if g)})")
        if _BROKEN_MEDIA.search(text):
            for f in broken_files(text, root):
                try:
                    f.unlink()
                    done.append(f"deleted a broken cached file ({f.name})")
                except OSError:
                    pass
    except Exception as exc:  # noqa: BLE001 - healing must never be the thing that breaks
        log.warning("Self-heal couldn't finish: %s", exc)
    if done:
        log.info("Self-heal: %s", "; ".join(done))
    return done
