"""One polite client for every request to Wikimedia (Wikipedia, Commons, Wikidata).

Since November 2026 Wikimedia's API gateway allows apps that send no contact details 10 requests a minute, and apps
whose User-Agent names a contact (an email or a web address) 200 a minute, counted together across all its sites
(https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits). The app sends `visuals.wikimedia_contact` in its
User-Agent, spaces its API requests to stay under the limit, sends one at a time, and when Wikimedia still says
"too many requests" it waits as long as asked (at least 5 s, doubling while it keeps happening, at most 15 min).

Picture downloads (upload.wikimedia.org) have their own limits, so a pause there doesn't stop the API and the other
way round."""
from __future__ import annotations

import json
import threading
import time

import requests

from .utils import data_home, log

PER_MINUTE_WITH_CONTACT = 170  # Wikimedia allows 200; some room for the Studio and retries
PER_MINUTE_WITHOUT = 9         # Wikimedia allows 10
MIN_PAUSE = 5.0
MAX_PAUSE = 900.0

_LOCK = threading.Lock()
_last = [0.0]
_contact = [""]


class Busy(Exception):
    """Wikimedia asked the app to wait; `seconds` is how long is left."""

    def __init__(self, seconds: float):
        super().__init__(f"Wikimedia asked for a pause ({seconds:.0f} s left)")
        self.seconds = seconds


def configure(cfg: dict) -> None:
    _contact[0] = str((cfg.get("visuals") or {}).get("wikimedia_contact") or "").strip()


def user_agent() -> str:
    """Wikimedia's format: name/version (contact) library/version."""
    contact = _contact[0] or "personal low-volume video tool"
    return f"AutoTubeStudioBot/1.2 ({contact}) python-requests/{requests.__version__}"


def gap() -> float:
    """Seconds between API requests."""
    return 60.0 / (PER_MINUTE_WITH_CONTACT if _contact[0] else PER_MINUTE_WITHOUT)


def _state_file(kind: str):
    return data_home() / "cache" / f"wikimedia_{kind}_pause.json"


def _state(kind: str) -> dict:
    try:
        return json.loads(_state_file(kind).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def resting(kind: str = "api") -> float:
    """Seconds left in a pause Wikimedia asked for ("api" requests or "files" downloads); 0 if none."""
    return max(0.0, float(_state(kind).get("until") or 0) - time.time())


def pause(kind: str, retry_after: str | float | None) -> float:
    """Wikimedia said "too many requests": wait what it asked (at least 5 s), twice as long each time in a row."""
    try:
        asked = float(retry_after or 0)
    except ValueError:
        asked = 0.0
    st = _state(kind)
    strikes = int(st.get("strikes") or 0) + 1 if time.time() - float(st.get("until") or 0) < 600 else 1
    seconds = min(MAX_PAUSE, max(MIN_PAUSE, asked) * 2 ** (strikes - 1))
    f = _state_file(kind)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"until": time.time() + seconds, "strikes": strikes}), encoding="utf-8")
    what = "picture downloads" if kind == "files" else "requests"
    log.info("Wikimedia asked the app to slow down; pausing its %s for %s", what,
             f"{seconds:.0f} s" if seconds < 120 else f"{seconds / 60:.0f} min")
    return seconds


def _ok(kind: str) -> None:
    if _state(kind).get("strikes"):
        try:
            _state_file(kind).unlink()
        except OSError:
            pass


def get(url: str, params: dict | None = None, session: requests.Session | None = None, timeout: float = 25,
        wait: float = 0.0) -> requests.Response:
    """An API request, paced and in the app's single queue. A pause shorter than `wait` seconds is waited out;
    a longer one raises Busy. A "too many requests" answer starts a pause and raises Busy."""
    http = session or requests
    with _LOCK:
        left = resting("api")
        if left > 0:
            if left > wait:
                raise Busy(left)
            time.sleep(left)
        time.sleep(max(0.0, _last[0] + gap() - time.monotonic()))
        try:
            resp = http.get(url, params=params, timeout=timeout, headers={"User-Agent": user_agent()})
        finally:
            _last[0] = time.monotonic()
    if resp.status_code == 429:
        raise Busy(pause("api", resp.headers.get("Retry-After")))
    _ok("api")
    return resp


def file_ok() -> None:
    _ok("files")
