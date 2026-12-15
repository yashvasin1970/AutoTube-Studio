"""Shared helpers: paths, FFmpeg discovery, subprocess wrappers, logging."""
from __future__ import annotations

import collections
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import wave
import weakref
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"
ASSETS_DIR = ROOT / "assets"
CREDENTIALS_DIR = ROOT / "credentials"

# On Windows, keep child processes (ffmpeg, powershell) from flashing console windows
# when the app runs in the background (pythonw / autopilot).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class stay_awake:
    """While a video is being made, ask Windows not to go to sleep on its own (15 videos in a week were cut off by
    sleep, mostly the 25-minute long ones). The screen may still turn off; closing the lid, Sleep or shutting down
    still work; nothing changes once the video is done. Per thread, so use it in the thread that makes the video."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self, on: bool = True):
        self.on = on and os.name == "nt"

    def __enter__(self):
        if self.on:
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED)
            except Exception:
                self.on = False
        return self

    def __exit__(self, *exc):
        if self.on:
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)
            except Exception:
                pass
        return False


def system_awake(on: bool) -> None:
    """Hold (on) or release (off) this thread's request that Windows doesn't go to sleep on its own. The autopilot
    holds it from just before a video's time until the video is made: when Windows wakes the PC from sleep for a
    video, it falls back asleep within about 2 minutes unless a program asks it to stay up."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(
            stay_awake.ES_CONTINUOUS | (stay_awake.ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def full_speed(handle=None) -> bool:
    """Ask Windows not to run this process (or a child, by handle) in power-saving "efficiency mode".
    Windows 11 does that to background programs with no window, like the autopilot and its ffmpeg runs: on
    this laptop it made rendering 3-7x slower (measured 20 Nov 2026). Harmless no-op elsewhere."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _State(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.SetProcessInformation.restype = wintypes.BOOL
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        target = wintypes.HANDLE(int(handle)) if handle is not None else k32.GetCurrentProcess()
        # ProcessPowerThrottling (4): control EXECUTION_SPEED (1), state 0 = never throttle.
        state = _State(1, 1, 0)
        return bool(k32.SetProcessInformation(target, 4, ctypes.byref(state), ctypes.sizeof(state)))
    except Exception:  # older Windows without power throttling, or no access: just run as before
        return False


_CHILDREN: "weakref.WeakSet[subprocess.Popen]" = weakref.WeakSet()  # programs started by run()/run_ffmpeg()


def _child_full_speed(proc: subprocess.Popen) -> None:
    _CHILDREN.add(proc)  # so a stuck video's programs can be stopped (jobwatch.py)
    handle = getattr(proc, "_handle", None)
    if handle is not None:
        full_speed(handle)


def kill_children() -> int:
    """Stop every program this process started through run() or run_ffmpeg() that is still running (a stuck
    video's ffmpeg). The step waiting on it then fails like any failed step. Returns how many were stopped."""
    stopped = 0
    for proc in list(_CHILDREN):
        try:
            if proc.poll() is None:
                proc.kill()
                stopped += 1
        except OSError:
            pass
    return stopped


full_speed()  # this process too (the app, the autopilot and the command line all import utils)


_HOME: Path | None = None


def data_home() -> Path:
    """Machine-local folder for the Python environment, cache, temp renders, logs and history DB.

    C:\\Users\\<you>\\AutoTube: outside OneDrive (syncing gigabytes of temp video or a live SQLite file is
    slow and can corrupt things) and outside AppData (packaged apps such as the Claude desktop app get
    their AppData writes silently redirected into a private folder that other programs can't see).
    """
    global _HOME
    if _HOME is not None:
        return _HOME
    override = os.environ.get("AUTOTUBE_HOME")
    home = Path(override) if override else Path.home() / "AutoTube"
    home.mkdir(parents=True, exist_ok=True)
    # One-time move of the small files from the old location (%LOCALAPPDATA%\AutoTube).
    old = Path(os.environ.get("LOCALAPPDATA", "")) / "AutoTube"
    if not override and old.is_dir() and not (home / "history.db").exists():
        import shutil

        for name in ("history.db", "channel_profile.json"):
            if (old / name).is_file():
                shutil.copy2(old / name, home / name)
    _HOME = home
    return home


def desktop_dir() -> Path:
    """The real Desktop folder (on this PC it's redirected into OneDrive)."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, "Desktop")
            path = Path(os.path.expandvars(value))
            if path.is_dir():
                return path
        except OSError:
            pass
    return Path.home() / "Desktop"


def safe_filename(text: str, max_len: int = 90) -> str:
    """Readable file name: keeps spaces and capitals, drops characters Windows forbids."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f#]+', " ", text)
    text = " ".join(text.split()).strip(" .")
    return text[:max_len].rstrip(" .") or "video"


# ---------------------------------------------------------------- logging

LOG_BUFFER: collections.deque[str] = collections.deque(maxlen=400)


class _BufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            LOG_BUFFER.append(self.format(record))
        except Exception:  # pragma: no cover - logging must never crash the app
            pass


def get_logger() -> logging.Logger:
    logger = logging.getLogger("autotube")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S")
    if sys.stdout is not None:  # None under pythonw.exe
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        logger.addHandler(console)
    log_dir = data_home() / "logs"
    log_dir.mkdir(exist_ok=True)
    file_handler = logging.FileHandler(log_dir / "autotube.log", encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s"))
    logger.addHandler(file_handler)
    buf = _BufferHandler()
    buf.setFormatter(fmt)
    logger.addHandler(buf)
    return logger


log = get_logger()


# ---------------------------------------------------------------- temporary failures


class TemporaryError(RuntimeError):
    """A free online service (the AI, the voice) or the internet failed for now; trying later usually works."""


_TEMPORARY_HINTS = ("probably busy", "No audio was received", "getaddrinfo failed", "forcibly closed",
                    "timed out", "Temporary failure in name resolution", "Failed to establish a new connection",
                    "Connection aborted", "RemoteDisconnected", "Name or service not known")


def is_temporary_error(err) -> bool:
    """Did a job fail only because an online service or the internet was down for a while?
    `err` is the exception (its causes are checked too) or just its text."""
    seen: set[int] = set()
    exc = err
    while isinstance(exc, BaseException) and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, (TemporaryError, ConnectionError, TimeoutError, socket.gaierror)):
            return True
        exc = exc.__cause__ or exc.__context__
    return any(hint in str(err or "") for hint in _TEMPORARY_HINTS)


# ---------------------------------------------------------------- ffmpeg

_TOOL_CACHE: dict[str, str] = {}


def find_tool(name: str = "ffmpeg") -> str:
    """Locate ffmpeg/ffprobe even when PATH was not refreshed after installing."""
    if name in _TOOL_CACHE:
        return _TOOL_CACHE[name]
    exe = name + (".exe" if os.name == "nt" else "")
    candidates: list[Path] = []
    override = os.environ.get("FFMPEG_PATH", "").strip().strip('"')
    if override:
        p = Path(override)
        candidates.append(p.parent / exe if p.is_file() or p.suffix else p / exe)
    found = shutil.which(name)
    if found:
        candidates.append(Path(found))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Microsoft" / "WinGet" / "Links" / exe)
        pkg_root = Path(local) / "Microsoft" / "WinGet" / "Packages"
        if pkg_root.exists():
            for pkg in sorted(pkg_root.glob("*FFmpeg*"), reverse=True):
                candidates.extend(sorted(pkg.glob(f"*/bin/{exe}"), reverse=True))
    for base in (r"C:\ffmpeg\bin", r"C:\Program Files\ffmpeg\bin", r"C:\ProgramData\chocolatey\bin"):
        candidates.append(Path(base) / exe)
    for c in candidates:
        if c and c.is_file():
            _TOOL_CACHE[name] = str(c)
            return str(c)
    raise FileNotFoundError(
        f"{name} was not found. Install FFmpeg (winget install Gyan.FFmpeg) "
        "or set FFMPEG_PATH in .env to the full path of ffmpeg.exe."
    )


def run(cmd: list[str], cwd: str | Path | None = None, input_text: str | None = None,
        timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run a command, raising a readable error that includes the tail of stderr."""
    child = subprocess.Popen(
        cmd, cwd=cwd, stdin=subprocess.PIPE if input_text is not None else None, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    _child_full_speed(child)
    try:
        out, err = child.communicate(input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()
        raise
    proc = subprocess.CompletedProcess(cmd, child.returncode, out, err)
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-25:])
        raise RuntimeError(f"Command failed ({Path(cmd[0]).name}, exit {proc.returncode}):\n{tail}")
    return proc


def run_ffmpeg(args: list[str], cwd: str | Path | None = None, total_seconds: float | None = None,
               on_progress: Callable[[float], None] | None = None, timeout: float | None = None,
               stall_seconds: float | None = None) -> None:
    """Run ffmpeg; optionally report progress (0..1) parsed from -progress output.

    timeout: stop it after this many seconds. stall_seconds (with progress): stop it when its output time
    hasn't moved for this long. Either way it raises RuntimeError, so a caller's fallback still runs: a broken
    clip looped with -stream_loop -1 once kept ffmpeg busy forever and the render never finished."""
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    if on_progress and total_seconds:
        cmd += ["-progress", "pipe:1", "-nostats"]
    cmd += args
    if not (on_progress and total_seconds):
        try:
            run(cmd, cwd=cwd, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ffmpeg was still running after {timeout:.0f} s, so it was stopped") from None
        return
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    _child_full_speed(proc)
    err_lines: list[str] = []
    reader = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)
    reader.start()
    started = last_move = time.monotonic()
    last_secs = -1.0
    finished = threading.Event()
    why: list[str] = []

    def watchdog() -> None:  # the stdout loop below blocks while ffmpeg is silent, so watch from here
        while not finished.wait(5):
            now = time.monotonic()
            if timeout and now - started > timeout:
                why.append(f"was still running after {timeout:.0f} s")
            elif stall_seconds and now - last_move > stall_seconds:
                why.append(f"made no progress for {stall_seconds:.0f} s")
            else:
                continue
            proc.kill()
            return

    guard = threading.Thread(target=watchdog, daemon=True)
    guard.start()
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if secs > last_secs:
                    last_secs, last_move = secs, time.monotonic()
                on_progress(max(0.0, min(1.0, secs / total_seconds)))
        proc.wait()
    finally:
        finished.set()
    reader.join(timeout=5)
    if why and proc.returncode != 0:  # (a run that finished just as the watchdog fired still counts)
        raise RuntimeError(f"ffmpeg {why[0]}, so it was stopped")
    if proc.returncode != 0:
        tail = "".join(err_lines[-25:]).strip()
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")


def media_duration(path: str | Path) -> float:
    """Duration of any media file in seconds (via ffprobe). Web addresses get time limits, so a server
    that stops answering can't hang the job (it did once, for 5 hours)."""
    remote = str(path).startswith(("http://", "https://"))
    cmd = [find_tool("ffprobe"), "-v", "error"]
    if remote:
        cmd += ["-rw_timeout", "30000000"]  # give up after 30 s without data
    cmd += ["-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    out = run(cmd, timeout=120 if remote else None).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def media_size(path: str | Path) -> tuple[int, int]:
    """Width and height of a video's picture (via ffprobe), or (0, 0) if unknown. Same time limits as
    media_duration for web addresses."""
    remote = str(path).startswith(("http://", "https://"))
    cmd = [find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0"]
    if remote:
        cmd += ["-rw_timeout", "30000000"]
    cmd += ["-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(path)]
    try:
        w, h = run(cmd, timeout=120 if remote else None).stdout.strip().split("x")[:2]
        return int(w), int(h)
    except (ValueError, RuntimeError):
        return 0, 0


def wav_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


# ---------------------------------------------------------------- text helpers

def slugify(text: str, max_len: int = 48) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return (text[:max_len].rstrip("-")) or "video"


def fmt_timestamp(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def chunked(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def font_family_name(path: str | Path) -> str | None:
    """Read the family name (nameID 1, or full name nameID 4) from a TTF/OTF file.

    libass matches fonts loaded via `fontsdir` by these names, so captions must
    reference exactly this string.
    """
    import struct

    try:
        data = Path(path).read_bytes()
        num_tables = struct.unpack(">H", data[4:6])[0]
        name_offset = None
        for i in range(num_tables):
            rec = data[12 + 16 * i: 28 + 16 * i]
            if rec[:4] == b"name":
                name_offset = struct.unpack(">I", rec[8:12])[0]
                break
        if name_offset is None:
            return None
        _, count, str_offset = struct.unpack(">HHH", data[name_offset:name_offset + 6])
        found: dict[int, str] = {}
        for i in range(count):
            base = name_offset + 6 + 12 * i
            platform, encoding, _lang, name_id, length, offset = struct.unpack(">HHHHHH", data[base:base + 12])
            if name_id not in (1, 4) or name_id in found:
                continue
            raw = data[name_offset + str_offset + offset: name_offset + str_offset + offset + length]
            if platform == 3 or (platform == 0):
                found[name_id] = raw.decode("utf-16-be", errors="ignore")
            elif platform == 1 and encoding == 0:
                found.setdefault(name_id, raw.decode("latin-1", errors="ignore"))
        return found.get(1) or found.get(4)
    except Exception:
        return None
