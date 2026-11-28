"""AutoTube Studio as a desktop app.

The Desktop and Start-menu icons run `main.py app` with pythonw.exe, so no console window appears. That
starts the dashboard in this process and shows it in its own window: Microsoft Edge (or Chrome) in "app
mode", with no tabs or address bar and its own taskbar button. Clicking the icon again brings that window
to the front. A few minutes after the window is closed, once no video is being made, the dashboard quits
by itself. (A homemade .exe would be blocked by Windows Smart App Control; this way only signed programs
run.)"""
from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from .utils import ASSETS_DIR, ROOT, data_home, desktop_dir, log, run

APP_NAME = "AutoTube Studio"
PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"
APP_URL = URL + "?app=1"  # tells the page it is inside the app window
ICON_PNG = ASSETS_DIR / "autotube.png"
ICON_ICO = ASSETS_DIR / "autotube.ico"
IDLE_EXIT_SECONDS = 300  # quit this long after the window was closed (never while a video is being made)
WINDOW_TITLES = (APP_NAME, "127.0.0.1_")  # the page's title, and the browser's title for it while loading

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # always talk to this PC directly


# ---------------------------------------------------------------- icon


def make_icon() -> Path:
    """Red rounded square with a white play button, like the logo inside the app."""
    from PIL import Image, ImageDraw

    s = 1024  # drawn large, then scaled down, for smooth edges
    top, bottom = (255, 99, 114), (226, 43, 66)
    column = Image.new("RGBA", (1, s))
    for y in range(s):
        t = y / (s - 1)
        column.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([40, 40, s - 40, s - 40], radius=230, fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(column.resize((s, s)), (0, 0), mask)

    draw = ImageDraw.Draw(img)
    triangle = [(392, 300), (392, 724), (752, 512)]  # its centroid is the icon's center
    r = 34  # corner rounding
    draw.polygon(triangle, fill="white")
    for a, b in zip(triangle, triangle[1:] + triangle[:1]):
        draw.line([a, b], fill="white", width=2 * r)
    for x, y in triangle:
        draw.ellipse([x - r, y - r, x + r, y + r], fill="white")

    icon = img.resize((256, 256), Image.Resampling.LANCZOS)
    ASSETS_DIR.mkdir(exist_ok=True)
    icon.save(ICON_PNG)
    icon.save(ICON_ICO, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    return ICON_ICO


# ---------------------------------------------------------------- Windows helpers

_U32 = None
_ENUM_PROC = None


def _user32():
    """user32.dll with argument types declared (a private copy: other ctypes users are unaffected)."""
    global _U32, _ENUM_PROC
    if _U32 is None:
        from ctypes import wintypes

        _ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.EnumWindows.argtypes = [_ENUM_PROC, wintypes.LPARAM]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        u.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        _U32 = u
    return _U32


def find_window() -> int | None:
    """The open AutoTube Studio window, if any (Edge and Chrome windows have class Chrome_WidgetWin_*)."""
    if os.name != "nt":
        return None
    u = _user32()
    found: list[int] = []

    def check(hwnd, _lparam):
        if hwnd and u.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, title, 256)
            if title.value.startswith(WINDOW_TITLES):
                cls = ctypes.create_unicode_buffer(64)
                u.GetClassNameW(hwnd, cls, 64)
                if cls.value.startswith("Chrome_WidgetWin"):
                    found.append(hwnd)
                    return False  # stop looking
        return True

    u.EnumWindows(_ENUM_PROC(check), 0)
    return found[0] if found else None


def _focus(hwnd: int) -> None:
    u = _user32()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    u.SetForegroundWindow(hwnd)


def _work_area() -> tuple[int, int, int, int]:
    """Screen area without the taskbar: left, top, width, height."""
    if os.name == "nt":
        from ctypes import wintypes

        rect = wintypes.RECT()
        if _user32().SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    return 0, 0, 1366, 728


def _message(text: str) -> None:
    """Show an error in a Windows message box (the app has no console to print to)."""
    try:
        _user32().MessageBoxW(None, text, APP_NAME, 0x10 | 0x40000)  # MB_ICONERROR | MB_TOPMOST
    except Exception:
        print(text, file=sys.stderr)


# ---------------------------------------------------------------- the app window


def server_up() -> bool:
    """Is AutoTube Studio already being served on this PC (by an open app window or Start Dashboard.bat)?"""
    try:
        with _NO_PROXY.open(URL, timeout=3) as resp:
            return APP_NAME.encode() in resp.read(4000)
    except Exception:
        return False


def _browser() -> str | None:
    """Microsoft Edge (built into Windows 11) or Google Chrome: both can show a page as an app window."""
    roots = [os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")]
    for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for root in roots:
            if root and (Path(root) / exe).is_file():
                return str(Path(root) / exe)
    return None


def _opened_marker() -> Path:
    return data_home() / "app-window.opened"  # when a window was last asked to open


def _await_window() -> int | None:
    """If a click a moment ago is still opening the window, wait for it instead of opening a second one."""
    window = find_window()
    try:
        age = time.time() - float(_opened_marker().read_text())
    except (OSError, ValueError):
        return window
    deadline = time.monotonic() + max(0.0, 20 - age)
    while not window and time.monotonic() < deadline:
        time.sleep(0.2)
        window = find_window()
    return window


def open_window() -> None:
    try:
        _opened_marker().write_text(f"{time.time():.1f}")
    except OSError:
        pass
    browser = _browser()
    if not browser:
        webbrowser.open(APP_URL)
        return
    profile = data_home() / "app-window"  # the window's own browser profile: no tabs, extensions or sync
    args = [browser, f"--app={APP_URL}", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--hide-crash-restore-bubble"]
    if not profile.exists():
        # First launch: a comfortable size in the middle of the screen. Afterwards the browser remembers
        # the size and place the user left it at (passing these again would override that).
        left, top, width, height = _work_area()
        w, h = min(1320, width - 60), min(900, height - 40)
        args += [f"--window-size={w},{h}", f"--window-position={left + (width - w) // 2},{top + (height - h) // 2}"]
    subprocess.Popen(args, close_fds=True)


def _show(window: int | None) -> None:
    if window:
        _focus(window)
    else:
        open_window()


def _claim_port(wait: float = 0.0) -> socket.socket | None:
    """Bind the app's port (no SO_REUSEADDR: it must be free), retrying for up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", PORT))
            return sock
        except OSError:
            sock.close()
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.25)


def launch(reopen: bool = False, autopilot_on: bool = False) -> int:
    """What the AutoTube Studio icon runs. With `reopen`, AutoTube Studio is restarting itself to load a new
    version of AutoTube: wait for the old process to let go of the port, and keep the window that's open
    (its page reconnects by itself). `autopilot_on`: turn the Autopilot switch back on."""
    try:
        window = find_window()
        # Claim the port first: that's instant, while asking a server that isn't there takes Windows ~2 s.
        sock = _claim_port(wait=60 if reopen else 0)
        if sock is None and reopen:
            log.warning("%s couldn't restart: port %d is still in use", APP_NAME, PORT)
            return 1
        if sock is None:
            # Taken: normally AutoTube Studio itself is already running, or starting from a click a moment ago.
            window = window or _await_window()
            if window:
                _focus(window)
                return 0
            for _ in range(20):
                if server_up():
                    open_window()
                    return 0
                time.sleep(0.5)
            _message(f"{APP_NAME} can't start because another program is using port {PORT} on this PC.\n\n"
                     "Restart the PC and try again.")
            return 1
        sock.listen(64)
        # Show the window right away. A request that arrives before the dashboard has loaded waits in the
        # socket's queue, so the page appears as soon as the dashboard is ready (about 2 seconds).
        if not reopen:
            _show(window)
        from .dashboard import serve

        serve(port=PORT, open_browser=False, idle_exit=IDLE_EXIT_SECONDS, sock=sock, autopilot_on=autopilot_on,
              restart_on_update=True)
        return 0
    except Exception as exc:
        log.exception("%s could not start", APP_NAME)
        _message(f"{APP_NAME} stopped because of an error:\n\n{exc}\n\n"
                 f"Details are in {data_home() / 'logs' / 'autotube.log'}")
        return 1


# ---------------------------------------------------------------- shortcuts


def _shortcut(path: Path) -> None:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    target = pythonw if pythonw.exists() else Path(sys.executable)

    def q(p) -> str:
        return str(p).replace("'", "''")

    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + q(path) + "');"
        "$s.TargetPath = '" + q(target) + "';"
        "$s.Arguments = '\"" + q(ROOT / "main.py") + "\" app';"
        "$s.WorkingDirectory = '" + q(ROOT) + "';"
        "$s.IconLocation = '" + q(ICON_ICO) + ",0';"
        "$s.Description = 'AutoTube Studio: make and upload YouTube videos';"
        "$s.Save()"
    )
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def install() -> list[Path]:
    """Create the icon, plus AutoTube Studio shortcuts on the Desktop and in the Start menu."""
    make_icon()
    links = []
    for folder in (desktop_dir(), start_menu_dir()):
        folder.mkdir(parents=True, exist_ok=True)
        link = folder / f"{APP_NAME}.lnk"
        _shortcut(link)
        links.append(link)
    return links
