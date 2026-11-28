"""Alerts on your phone through ntfy (a free push-notification app): when a Short takes off, when a video fails for
good, and when a comment has waited more than an hour for your reply - so you can act while it matters.

Off until you set alerts.ntfy_topic in config.yaml: install the ntfy app (Android or iPhone), subscribe to a topic
name nobody could guess (it works like a password, e.g. "autotube-7f3k9q-alerts"), and put the same name here.
Each alert's text (a video title, the first words of a comment) goes through the ntfy.sh server to your phone.
Every alert is sent once (state in <data home>/alerts.json).
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import urllib.request

from .utils import data_home, log

_LOCK = threading.Lock()


def _settings(cfg: dict) -> dict:
    a = cfg.get("alerts") or {}
    return {"topic": str(a.get("ntfy_topic") or "").strip(), "server": str(a.get("ntfy_server") or "https://ntfy.sh")
            .rstrip("/"), "hits": a.get("hits", True), "failures": a.get("failures", True),
            "comments": a.get("comments", True), "comment_wait_minutes": int(a.get("comment_wait_minutes", 60))}


def enabled(cfg: dict) -> bool:
    return bool(_settings(cfg)["topic"])


def _state() -> dict:
    try:
        return json.loads((data_home() / "alerts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember(key: str) -> bool:
    """True the first time a key is seen (then it's remembered for 30 days)."""
    with _LOCK:
        st = _state()
        if key in st:
            return False
        cutoff = (dt.datetime.now() - dt.timedelta(days=30)).isoformat()
        st = {k: v for k, v in st.items() if v >= cutoff}
        st[key] = dt.datetime.now().isoformat()
        (data_home() / "alerts.json").write_text(json.dumps(st), encoding="utf-8")
        return True


def send(cfg: dict, title: str, message: str, tags: list[str] | None = None, click: str = "",
         priority: int = 3, key: str = "", post=None) -> bool:
    """Push one alert (once per `key`). Never raises; False when off, already sent or it failed."""
    s = _settings(cfg)
    if not s["topic"] or (key and not _remember(key)):
        return False
    body = {"topic": s["topic"], "title": title[:120], "message": message[:600], "tags": tags or [],
            "priority": priority}
    if click:
        body["click"] = click
    try:
        if post:
            post(body)
        else:
            req = urllib.request.Request(s["server"], data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=15).read()
        log.info("Alert sent to your phone: %s", title)
        return True
    except Exception as exc:
        log.info("Couldn't send the phone alert (%s): %s", title, exc)
        return False


def hit(cfg: dict, video: dict, typical: float, post=None) -> bool:
    if not _settings(cfg)["hits"]:
        return False
    return send(cfg, "🔥 A Short is taking off",
                f"\"{video['title']}\" has {video['views']:,} views, about {video['views'] / max(typical, 1):.0f}x a "
                "typical Short. Reply to its comments now; a follow-up is queued.",
                ["fire"], f"https://www.youtube.com/shorts/{video['id']}", 4, f"hit:{video['id']}", post)


def failed(cfg: dict, what: str, error: str, post=None) -> bool:
    if not _settings(cfg)["failures"]:
        return False
    return send(cfg, "⚠️ A video failed", f"{what}: {error[:300]}", ["warning"], "", 4,
                f"failed:{what}:{dt.date.today().isoformat()}", post)


def comments_waiting(cfg: dict, waiting: list[dict], post=None) -> int:
    """One alert for the comments that have waited longer than comment_wait_minutes (each comment counted once)."""
    s = _settings(cfg)
    if not s["topic"] or not s["comments"]:
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    old = []
    for c in waiting:
        try:
            age = (now - dt.datetime.fromisoformat(c["published"])).total_seconds() / 60
        except (KeyError, ValueError):
            continue
        if c.get("status") == "draft" and s["comment_wait_minutes"] <= age <= 48 * 60:
            old.append(c)
    fresh = [c for c in old if f"comment:{c['id']}" not in _state()]
    if not fresh:
        return 0
    for c in fresh:
        _remember(f"comment:{c['id']}")
    first = fresh[0]
    more = f" (+{len(fresh) - 1} more)" if len(fresh) > 1 else ""
    ok = send(cfg, f"💬 {len(fresh)} comment{'s' if len(fresh) > 1 else ''} waiting for your reply",
              f"{first.get('author', '')}: \"{first.get('text', '')[:140]}\"{more}. A reply draft is ready in "
              "AutoTube Studio > Comments.", ["speech_balloon"], "", 3, "", post)
    return len(fresh) if ok else 0


def watch(cfg_loader, stop: threading.Event, every_minutes: float = 15) -> None:
    """Background loop while AutoTube Studio runs: new comments (and alerts about waiting ones) every 15 minutes,
    hit Shorts every 3 hours. Only runs when alerts or comment replies are on."""
    from . import growth

    last_hits = 0.0
    import time as _time
    while not stop.wait(60 if last_hits == 0 else every_minutes * 60):
        try:
            cfg = cfg_loader()
            g = growth.settings(cfg)
            if g["comment_replies"]:
                growth.fetch_comments(cfg)  # at most every 20 minutes by itself
                if enabled(cfg):
                    comments_waiting(cfg, growth.waiting_comments())
            if enabled(cfg) and _time.monotonic() - last_hits > 3 * 3600:
                last_hits = _time.monotonic()
                from .insights import fetch_videos

                hits, typical = growth.find_hits(fetch_videos(), cfg)
                for h in hits[:3]:
                    hit(cfg, h, typical)
            elif last_hits == 0:
                last_hits = _time.monotonic()
        except Exception as exc:
            log.debug("Alert check skipped: %s", exc)
