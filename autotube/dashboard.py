"""Local web dashboard: create videos, watch progress, browse the library, toggle autopilot."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

from . import computers, history, making, pause, posts, updates, uploader, wikimedia
from .autopilot import BUSY, SingleInstance, _spawn_detached, coming_up, ensure_running, next_run, run_forever
from .config import load_config
from .desktop import ICON_ICO, ICON_PNG
from .llm import writer_status
from .pipeline import JobOptions, Pipeline
from .utils import data_home, find_tool, is_temporary_error, log

WEB_DIR = Path(__file__).resolve().parent / "web"
app = Flask(__name__)


class JobRunner:
    """Single worker so manual and autopilot jobs never render at the same time."""

    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue()
        self.state = {"running": False, "message": "Idle", "progress": 0.0, "queued": 0, "current": None,
                      "last_error": None}
        self.uploading: set[int] = set()  # library videos with an upload queued or running
        self.upload_lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True, name="job-runner").start()

    def submit(self, kind: str, params: dict) -> tuple[threading.Event, dict]:
        done, result = threading.Event(), {"ok": False}
        self.queue.put((kind, params, done, result))
        self.state["queued"] = self.queue.qsize()
        return done, result

    def run_sync(self, kind: str, params: dict) -> bool:
        done, result = self.submit(kind, params)
        done.wait()
        return result["ok"]

    def _progress(self, message: str, frac: float) -> None:
        self.state.update(message=message, progress=round(max(0.0, min(1.0, frac)), 3))

    def _loop(self) -> None:
        while True:
            kind, params, done, result = self.queue.get()
            self.state.update(running=True, message="Starting", progress=0.0, last_error=None,
                              current={"kind": kind, **params}, queued=self.queue.qsize())
            try:
                pipe = Pipeline(load_config(), self._progress)
                if kind == "make":
                    pipe.run(JobOptions(**params))
                elif kind == "retry_uploads":
                    pipe.maintenance()  # failed uploads first, then free disk space
                elif (history.get(params["vid"]) or {}).get("status") != "uploaded":  # never the same video twice
                    pipe.upload_existing(params["vid"], privacy=params.get("privacy"))
                result["ok"] = True
                self.state.update(message="Done", progress=1.0)
            except Exception as exc:
                log.error("Dashboard job failed: %s", exc)
                result["error"] = exc
                self.state.update(message="Failed", last_error=str(exc))
            finally:
                if kind == "upload":
                    self.uploading.discard(params["vid"])
                self.state.update(running=False, current=None, queued=self.queue.qsize())
                done.set()


runner = JobRunner()
autopilot = {"on": False, "next_run": None, "next_format": None, "running": False, "last_run": None,
             "last_ok": None, "error": None}
_autopilot_stop: threading.Event | None = None


youtube = {"connecting": False, "error": None, "attempt": 0}


def _connect_youtube(attempt: int) -> None:
    """Runs the Google sign-in in the user's browser (blocks until done or 5 minutes pass).
    Clicking Connect again starts a fresh attempt; an older, abandoned one is then ignored."""
    try:
        title = uploader.authorize(fresh=True)
        youtube.update(connecting=False, error=None)  # any successful sign-in wins
        log.info("YouTube connected: %s", title)
        runner.submit("retry_uploads", {})  # upload anything that was waiting for a login
    except Exception as exc:
        if attempt == youtube["attempt"]:
            youtube.update(connecting=False, error=str(exc))
            log.error("YouTube sign-in failed: %s", exc)


def _autopilot_thread(stop: threading.Event) -> None:
    def execute(item: dict) -> bool | str:
        runner.run_sync("retry_uploads", {})  # catch up on uploads that failed earlier
        done, result = runner.submit("make", {"fmt": item.get("format", "short"), "topic": item.get("topic"),
                                              "pillar": item.get("pillar"), "origin": "autopilot"})
        done.wait()
        if result["ok"]:
            return True
        return BUSY if is_temporary_error(result.get("error")) else False
    try:  # a stuck video: AutoTube Studio (the desktop app) restarts itself to free it
        run_forever(stop=stop, execute=execute, status=autopilot,
                    on_stuck=(lambda: _restart_studio("to free a stuck video")) if _restarts["on"] else None)
    except Exception as exc:
        autopilot["error"] = str(exc)
        log.error("Autopilot stopped: %s", exc)
    finally:
        autopilot["on"] = False


_activity = {"last": time.monotonic()}  # when a page last talked to us (an open window polls every 1.5 s)


@app.before_request
def _seen() -> None:
    _activity["last"] = time.monotonic()


@app.before_request
def _csrf_guard():
    # Browsers cannot send this custom header cross-site without a CORS preflight we never approve,
    # so other websites cannot trigger (paid) jobs on this local server.
    if request.method == "POST" and request.headers.get("X-AutoTube") != "1":
        abort(403)


@app.get("/")
def index():
    return send_file(WEB_DIR / "index.html")


def _asset(path: Path):
    if not path.exists():
        abort(404)
    return send_file(path, max_age=3600)


@app.get("/favicon.ico")
def favicon():
    return _asset(ICON_ICO)  # also the app window's taskbar icon


@app.get("/icon.png")
def icon_png():
    return _asset(ICON_PNG)


@app.post("/api/open-url")
def open_url():
    """App window: open a web link (like "Open on YouTube") in the user's normal browser, where they are
    signed in, instead of the app window's own empty browser profile."""
    url = str((request.get_json(force=True, silent=True) or {}).get("url", ""))
    if not re.fullmatch(r"https://[^\s\"'<>\\^`{|}]+", url):
        abort(400)
    webbrowser.open(url)
    return jsonify({"ok": True})


HEALTH_RECENT = 5  # finished video attempts the "Recent videos" check looks at
_health_cache: dict = {"at": 0.0, "data": None}


def _short_reason(error: str) -> str:
    """The first sentence of a failure, short enough for the sidebar."""
    first = re.split(r" \(|\. |; ", " ".join(str(error or "").split()), maxsplit=1)[0].rstrip(".")
    return first[:90] + ("…" if len(first) > 90 else "")


def _health(cfg: dict, checks: dict, writer_name: str, autopilot_running: bool, pending: int) -> dict:
    """The sidebar's health bar (user request, 9 Dec 2026): one score from 0 to 100 and the checks behind it.
    Each check is ok (full weight), warn (half) or bad (none); the weights say how much it stops videos going out.
    The slower parts (history, disk) are read at most every 10 seconds; the page asks every 1.5 s."""
    items: list[dict] = []

    def add(key: str, name: str, weight: int, level: str, note: str) -> None:
        items.append({"key": key, "name": name, "weight": weight, "level": level, "note": note})

    if pause.is_paused():
        add("autopilot", "Autopilot", 25, "warn", "Paused by you: press Resume to make videos again.")
    elif autopilot.get("error"):
        add("autopilot", "Autopilot", 25, "bad", f"Stopped: {_short_reason(autopilot['error'])}")
    elif autopilot_running:
        add("autopilot", "Autopilot", 25, "ok", "On: videos are made on the schedule.")
    else:
        add("autopilot", "Autopilot", 25, "bad", "Off: no videos will be made. Turn it on in Autopilot.")

    if not checks["youtube"]:
        add("youtube", "YouTube", 20, "bad", "Not connected: uploads can't go out. Click Connect YouTube.")
    elif pending:
        add("youtube", "YouTube", 20, "warn", f"{pending} upload{'s' if pending != 1 else ''} failed and will be retried.")
    else:
        add("youtube", "YouTube", 20, "ok", "Connected.")

    add("writer", f"AI writer ({writer_name})", 15, "ok" if checks["writer"] else "bad",
        "Ready." if checks["writer"] else "No API key: scripts can't be written. Add it to .env.")

    if time.monotonic() - _health_cache["at"] > 10 or _health_cache["data"] is None:
        slow: dict = {"recent": None, "free_gb": None}
        try:
            done = [r for r in history.recent(30) if r.get("status") in ("rendered", "uploaded", "failed")]
            slow["recent"] = done[:HEALTH_RECENT]
        except Exception as exc:
            log.debug("Health: couldn't read the history: %s", exc)
        try:
            slow["free_gb"] = shutil.disk_usage(data_home()).free / 1e9
        except OSError:
            pass
        _health_cache.update(at=time.monotonic(), data=slow)
    slow = _health_cache["data"]

    recent = slow["recent"]
    if recent is None:
        add("recent", "Recent videos", 20, "warn", "Couldn't read the video history.")
    elif not recent:
        add("recent", "Recent videos", 20, "ok", "No videos made yet.")
    else:
        failed = [r for r in recent if r.get("status") == "failed"]
        n = len(recent)
        streak = next((i for i, r in enumerate(recent) if r.get("status") != "failed"), n)  # failures in a row, newest first
        why = _short_reason(failed[0].get("error") or "unknown error") if failed else ""
        if not failed:
            add("recent", "Recent videos", 20, "ok", f"The last {n} were made without errors." if n > 1
                else "The last one was made without errors.")
        elif streak >= 2 or len(failed) * 2 > n:
            add("recent", "Recent videos", 20, "bad", (f"The last {streak} tries failed: {why}." if streak >= 2
                else f"{len(failed)} of the last {n} failed: {why}."))
        elif streak == 1:
            add("recent", "Recent videos", 20, "warn", f"The latest try failed: {why}. It is tried again later.")
        else:  # it went wrong before, but the newest one worked
            add("recent", "Recent videos", 20, "ok", f"The latest was made fine ({len(failed)} of the last {n} "
                f"failed earlier: {why}).")

    free = slow["free_gb"]
    if free is None:
        add("disk", "Disk space", 10, "warn", "Couldn't read the free space.")
    else:
        level = "ok" if free >= 20 else "warn" if free >= 5 else "bad"
        add("disk", "Disk space", 10, level, f"{free:.0f} GB free" + ("." if level == "ok" else
            ": old videos already on YouTube are cleared automatically; free up more if it keeps dropping."))

    add("ffmpeg", "FFmpeg", 10, "ok" if checks["ffmpeg"] else "bad",
        "Ready." if checks["ffmpeg"] else "Not found: videos can't be rendered.")
    add("footage", "Stock footage", 5, "ok" if checks["footage"] else "warn",
        "Pixabay/Pexels key found." if checks["footage"] else "No Pixabay or Pexels key: fewer clips to choose from.")

    rest = max(wikimedia.resting("api"), wikimedia.resting("files"))
    add("wikimedia", "Wikimedia photos", 5, "warn" if rest > 0 else "ok",
        f"Asked to slow down: back in {max(1, round(rest / 60))} min." if rest > 0 else "Available.")

    total = sum(i["weight"] for i in items)
    got = sum(i["weight"] * {"ok": 1.0, "warn": 0.5}.get(i["level"], 0.0) for i in items)
    score = round(100 * got / total) if total else 0
    problems = [i for i in items if i["level"] != "ok"]
    return {"score": score, "level": "ok" if score >= 85 else "warn" if score >= 60 else "bad",
            "problems": len(problems), "items": items}


@app.get("/api/status")
def status():
    cfg = load_config()
    try:
        find_tool("ffmpeg")
        ffmpeg_ok = True
    except FileNotFoundError:
        ffmpeg_ok = False
    writer_ok, writer_name = writer_status(cfg)
    background = None
    if not autopilot["on"]:  # is an autopilot already running in another process (e.g. started with Windows)?
        lock = SingleInstance("autopilot")
        if lock.acquire():
            lock.release()
        else:
            try:
                when, item = next_run(computers.my_schedule(cfg), dt.datetime.now())  # this computer's slots
                background = {"next_run": when.isoformat(timespec="minutes"), "next_format": item.get("format", "short")}
            except Exception:
                background = {"next_run": None, "next_format": None}
    checks = {
        "writer": writer_ok,
        "footage": bool(os.environ.get("PEXELS_API_KEY", "").strip() or os.environ.get("PIXABAY_API_KEY", "").strip()),
        "youtube": uploader.is_authorized(),
        "ffmpeg": ffmpeg_ok,
    }
    pending = len(history.pending_uploads())
    try:
        health = _health(cfg, checks, writer_name, bool(autopilot["on"] or background), pending)
    except Exception as exc:  # the bar is extra: never let it break the page
        log.warning("Couldn't work out the health bar: %s", exc)
        health = None
    return jsonify({
        "autopilot_background": background,
        "job": runner.state,
        "autopilot": autopilot,
        "schedule": cfg["autopilot"]["schedule"],
        "pillars": [p["name"] for p in cfg["channel"]["pillars"]],
        "upload_default": bool(cfg["upload"].get("enabled")),
        "privacy_default": cfg["upload"].get("privacy", "private"),
        "writer_name": writer_name,
        "youtube": {"connected": uploader.is_authorized(), "channel": uploader.channel_name(),
                    "connecting": youtube["connecting"], "error": youtube["error"],
                    "client_file": uploader.has_client_file(),
                    "pending_uploads": pending},
        "checks": checks,
        "health": health,
        "making": making.current(),  # the video being made now (here or by the background autopilot), or the last one
        "computers": _computers(cfg),
        "version": updates.VERSION,  # the page reloads itself when AutoTube Studio restarted with a new version
        "paused": pause.is_paused(),
    })


_stats_cache: dict = {"at": 0.0, "data": None}
STATS_MAX_AGE = 15 * 60  # seconds: the Stats tab refreshes from YouTube at most every 15 minutes


YPP_GOALS = {"subs": 1000, "shorts": 10_000_000, "hours": 4000}  # YouTube Partner Program (ads), Nov 2026


def _monetization(ya, end: dt.date, out: dict) -> dict:
    """Progress towards the YouTube Partner Program: 1,000 subscribers plus either 10 million engaged Shorts views
    in 90 days or 4,000 hours of long-video watch time in 12 months (Shorts-feed time doesn't count). Engaged views
    are the Shorts views YouTube counts for eligibility. Also the pace of the last 28 days, to show how long it takes."""
    def by_type(days: int) -> dict:
        start = end - dt.timedelta(days=days - 1)
        rows = ya.reports().query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                                  metrics="engagedViews,estimatedMinutesWatched",
                                  dimensions="creatorContentType").execute().get("rows") or []
        return {str(kind).lower(): (int(views), float(mins)) for kind, views, mins in rows}

    d90, d365, d28 = by_type(90), by_type(365), by_type(28)

    def long_hours(d: dict) -> float:  # long videos and lives: everything that isn't a Short
        return sum(mins for kind, (_, mins) in d.items() if kind != "shorts") / 60

    subs_28 = (out.get("last28") or {}).get("subs", 0)
    return {"subs": out.get("subscribers", 0), "subs_goal": YPP_GOALS["subs"], "subs_per_day": subs_28 / 28,
            "shorts": d90.get("shorts", (0, 0))[0], "shorts_goal": YPP_GOALS["shorts"],
            "shorts_per_day": d28.get("shorts", (0, 0))[0] / 28,
            "hours": round(long_hours(d365), 1), "hours_goal": YPP_GOALS["hours"],
            "hours_per_day": long_hours(d28) / 28}


def _channel_stats() -> dict:
    """Numbers for the Stats tab, from YouTube (read-only): channel totals, the last 28 days, daily views, where
    views come from, and the top videos with how much of them people watch."""
    if not uploader.is_authorized():
        return {"error": "YouTube isn't connected: click Connect YouTube."}
    yt = uploader.client()
    ch = yt.channels().list(part="statistics,snippet", mine=True).execute()["items"][0]
    st = ch["statistics"]
    out: dict = {"channel": ch["snippet"]["title"], "subscribers": int(st.get("subscriberCount", 0)),
                 "total_views": int(st.get("viewCount", 0)), "videos": int(st.get("videoCount", 0)),
                 "updated": dt.datetime.now().isoformat(timespec="minutes")}
    if not uploader.has_analytics():
        out["analytics_error"] = "Click Reconnect YouTube to allow analytics (watch time, % watched)."
        return out
    ya = uploader.analytics_client()
    end = dt.date.today()
    start = end - dt.timedelta(days=27)
    q = dict(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat())

    def rows(**kw):
        return ya.reports().query(**q, **kw).execute().get("rows") or []

    tot = rows(metrics="views,estimatedMinutesWatched,averageViewPercentage,subscribersGained,subscribersLost,"
                       "likes,comments,shares")
    if tot:
        v, mins, pct, gained, lost, likes, comments, shares = tot[0]
        out["last28"] = {"views": int(v), "hours": round(float(mins) / 60, 1), "viewed_pct": round(float(pct)),
                         "subs": int(gained) - int(lost), "likes": int(likes), "comments": int(comments),
                         "shares": int(shares)}
    try:
        out["ypp"] = _monetization(ya, end, out)
    except Exception as exc:  # the tracker is extra: never let it break the Stats tab
        log.warning("Couldn't read the monetization progress: %s", exc)
    out["daily"] = [{"day": d, "views": int(n)} for d, n in rows(metrics="views", dimensions="day", sort="day")]
    names = {"SHORTS": "Shorts feed", "YT_SEARCH": "YouTube search", "YT_CHANNEL": "Your channel page",
             "SUBSCRIBER": "Subscribers' feeds", "RELATED_VIDEO": "Suggested videos", "YT_OTHER_PAGE": "Other YouTube pages",
             "EXT_URL": "Outside links", "PLAYLIST": "Playlists", "NOTIFICATION": "Notifications"}
    out["sources"] = [{"name": names.get(s, s.replace("_", " ").title()), "views": int(n)}
                      for s, n in rows(metrics="views", dimensions="insightTrafficSourceType", sort="-views")[:6]]
    top = rows(metrics="views,averageViewPercentage", dimensions="video", sort="-views", maxResults=10)
    titles = {}
    if top:
        for it in yt.videos().list(part="snippet,contentDetails", id=",".join(r[0] for r in top)).execute()["items"]:
            titles[it["id"]] = it["snippet"]["title"]
    out["top"] = [{"id": vid, "title": titles.get(vid, vid), "views": int(n), "viewed_pct": round(float(p))}
                  for vid, n, p in top]
    return out


@app.get("/api/stats")
def stats():
    """The Stats tab. Cached for 15 minutes (?refresh=1 forces a fresh read)."""
    fresh = time.monotonic() - _stats_cache["at"] < STATS_MAX_AGE and _stats_cache["data"]
    if not fresh or request.args.get("refresh"):
        try:
            _stats_cache.update(at=time.monotonic(), data=_channel_stats())
        except Exception as exc:
            log.warning("Couldn't read the channel's stats: %s", exc)
            return jsonify({"error": f"Couldn't read the numbers from YouTube right now ({str(exc)[:120]})."})
    return jsonify(_stats_cache["data"])


def _computers(cfg: dict) -> dict | None:
    try:  # two PCs sharing the folder: who makes what, and what the other one is doing
        return computers.summary(cfg)
    except Exception as exc:
        log.debug("Couldn't read the other computers' notes: %s", exc)
        return None


@app.get("/making/<int:vid>/<name>")
def making_image(vid: int, name: str):
    """A shot frame from a video's making-of."""
    if not making.IMAGE_NAME.fullmatch(name):
        abort(404)
    return _asset(making.folder_of(vid) / name)


@app.get("/api/videos")
def videos():
    # Failed tries aren't videos, so the library leaves them out: their topics go back to the list
    # ("Coming up") and the next try continues where they stopped.
    rows = [r for r in history.recent(120) if r.get("status") != "failed"][:60]
    from . import insights

    profile = insights.load()
    for row in rows:
        row["viral"] = insights.viral_ranking(row, profile or {})
        row["uploading"] = row["id"] in runner.uploading
        row["has_post"] = bool(row.get("folder")) and (Path(row["folder"]) / "post.txt").exists()
    return jsonify(rows)


@app.get("/api/post/<int:vid>")
def channel_post(vid: int):
    """A video's ready-to-paste channel post (YouTube doesn't let apps publish posts, so the user pastes it)."""
    pipe = Pipeline(load_config())
    text = pipe.write_post(vid)  # rebuilt, so it has the link once the video is uploaded
    if not text:
        abort(404)
    row = history.get(vid) or {}
    picture = Path(row["folder"]) / "post.jpg" if row.get("folder") else None
    on_desktop = pipe.desktop_post_picture(row)
    try:
        meta = json.loads((Path(row["folder"]) / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, KeyError, TypeError, ValueError):
        meta = {}
    return jsonify({"text": text, "picture": bool(picture and picture.exists()),
                    "picture_file": on_desktop.name if on_desktop else None,
                    "uploaded": bool(row.get("youtube_id")), "posts_url": uploader.posts_url(),
                    "short": row.get("format") == "short", "related": meta.get("related_video"),
                    "cover_frame": "related_video" in meta,  # Shorts made since the thumbnail became the last frame
                    "studio_url": f"https://studio.youtube.com/video/{row['youtube_id']}/edit"
                    if row.get("youtube_id") else None})


@app.post("/api/post/<int:vid>/reveal")
def reveal_post_picture(vid: int):
    """Open File Explorer with the post picture selected, ready to drag into YouTube's post editor."""
    picture = Pipeline(load_config()).desktop_post_picture(history.get(vid) or {})
    if not picture:
        abort(404)
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(picture)])
    return jsonify({"ok": True})


@app.get("/media/<int:vid>/post")
def media_post(vid: int):
    row = history.get(vid)
    path = Path(row["folder"]) / "post.jpg" if row and row.get("folder") else None
    if not path or not path.exists():
        abort(404)
    return send_file(path, conditional=True, download_name=f"post-{vid}.jpg")


@app.get("/api/daily-posts")
def daily_posts():
    """Today's two channel posts (a poll and a video's post), filled in by the AI in the background."""
    cfg = load_config()
    pcfg = cfg.get("posts") or {}
    if not pcfg.get("daily", True):
        return jsonify({"off": True})
    data = posts.load()
    if not data or data.get("poll") is None or data.get("video") is None:
        posts.ensure_in_background(cfg)
    data = data or {}
    video = None
    if data.get("video"):
        row = history.get(int(data["video"])) or {}
        text = Pipeline(cfg).write_post(int(data["video"])) if row else None
        if text:
            video = {"id": row["id"], "title": row.get("title"), "text": text,
                     "picture": bool(row.get("folder") and (Path(row["folder"]) / "post.jpg").exists())}
    return jsonify({"day": data.get("day"), "poll": data.get("poll"), "video": video,
                    "posted": data.get("posted") or {}, "writing": posts.writing(),
                    "poll_error": data.get("poll_error"), "posts_url": uploader.posts_url(),
                    "poll_time": pcfg.get("poll_time", "11:00"), "video_time": pcfg.get("video_time", "19:30")})


@app.post("/api/daily-posts/posted")
def daily_post_posted():
    body = request.get_json(force=True, silent=True) or {}
    which = body.get("which")
    if which == "milestone":
        from . import growth

        growth.mark_milestone_posted(bool(body.get("done", True)))
        return jsonify({"ok": True})
    if which not in ("poll", "video"):
        abort(400)
    posts.mark_posted(which, bool(body.get("done", True)))
    return jsonify({"ok": True})


@app.get("/api/milestone-post")
def milestone_post():
    """A celebration post with a "which topic next?" poll, ready when the channel passes a subscriber milestone."""
    from . import growth

    return jsonify({"post": growth.milestone_post()})


@app.get("/api/related")
def related():
    """Shorts and the long video picked as each one's "Related video" (set by hand in YouTube Studio)."""
    from . import growth

    return jsonify({"links": growth.related_links()})


@app.post("/api/related/done")
def related_done():
    from . import growth

    body = request.get_json(force=True, silent=True) or {}
    if not body.get("id"):
        abort(400)
    growth.mark_related(str(body["id"]), bool(body.get("done", True)))
    return jsonify({"ok": True})


_subs_cache: dict = {"at": 0.0, "data": None}


@app.get("/api/subscribers")
def subscribers_by_video():
    """Which videos brought subscribers in the last 90 days (YouTube Analytics, read-only; cached for an hour)."""
    from . import insights

    if _subs_cache["data"] is not None and time.time() - _subs_cache["at"] < 3600 \
            and not request.args.get("refresh"):
        return jsonify(_subs_cache["data"])
    if not uploader.has_analytics():
        return jsonify({"videos": [], "note": "Reconnect YouTube to allow analytics."})
    try:
        subs = insights.fetch_subscribers(90)
    except Exception as exc:
        return jsonify({"videos": [], "note": f"YouTube Analytics didn't answer: {str(exc)[:160]}"})
    rows = {r["youtube_id"]: r for r in history.recent(1000) if r.get("youtube_id")}
    top = sorted(subs.items(), key=lambda kv: (-kv[1]["gained"], -kv[1]["views"]))[:15]
    missing = [vid for vid, _ in top if vid not in rows]
    titles = {}
    if missing:
        try:
            for v in uploader.client().videos().list(part="snippet", id=",".join(missing)).execute().get("items", []):
                titles[v["id"]] = v["snippet"]["title"]
        except Exception:
            pass
    videos = [{"id": vid, "title": (rows.get(vid) or {}).get("title") or titles.get(vid) or vid,
               "pillar": (rows.get(vid) or {}).get("pillar") or "", "format": (rows.get(vid) or {}).get("format") or "",
               "gained": s["gained"], "lost": s["lost"], "views": s["views"],
               "per_1000": round(1000 * s["gained"] / s["views"], 2) if s["views"] else 0}
              for vid, s in top if s["gained"] > 0]
    data = {"videos": videos, "total": sum(s["gained"] - s["lost"] for s in subs.values()), "days": 90}
    _subs_cache.update(at=time.time(), data=data)
    return jsonify(data)


_report_job = {"running": False, "error": None}


@app.get("/api/report")
def weekly_report():
    """The latest weekly "what worked" report."""
    from . import report

    return jsonify({"report": report.latest(), "making": _report_job["running"], "error": _report_job["error"]})


@app.post("/api/report/make")
def weekly_report_make():
    """Make the report now (in the background: it reads YouTube and asks the AI)."""
    from . import report

    if _report_job["running"]:
        return jsonify({"ok": True})

    def work():
        _report_job.update(running=True, error=None)
        try:
            report.build(load_config())
        except Exception as exc:
            log.warning("Weekly report failed: %s", exc)
            _report_job["error"] = str(exc)[:300]
        finally:
            _report_job["running"] = False

    threading.Thread(target=work, daemon=True, name="weekly-report").start()
    return jsonify({"ok": True})


@app.get("/api/grow")
def grow():
    """The Grow card: comment reply drafts waiting for you, breaking-news Shorts and sequels the autopilot queued,
    and the Reels folder. New comments are looked for in the background (at most every 20 minutes)."""
    from . import growth

    cfg = load_config()
    if uploader.is_authorized() and uploader.can_manage():
        growth.fetch_in_background(cfg)
    data = growth.summary(cfg)
    data["can_reply"] = uploader.can_manage()
    data["fetching"] = growth._fetching.is_set()
    return jsonify(data)


@app.post("/api/grow/reply")
def grow_reply():
    """You approved a reply (maybe edited): post it under that comment as the channel."""
    from . import growth

    body = request.get_json(force=True, silent=True) or {}
    thread, text = str(body.get("id") or ""), str(body.get("text") or "").strip()
    if not thread:
        abort(400)
    if body.get("skip"):
        growth.skip_comment(thread)
        return jsonify({"ok": True})
    if not text:
        return jsonify({"ok": False, "error": "The reply is empty."}), 400
    try:
        growth.post_reply(thread, text[:1000])
    except Exception as exc:
        log.warning("Couldn't post the reply: %s", exc)
        return jsonify({"ok": False, "error": str(exc)[:300]}), 502
    return jsonify({"ok": True})


@app.post("/api/grow/request")
def grow_request():
    """A topic viewers asked for: queue it next (as a Short or a long video) or dismiss it."""
    from . import growth

    body = request.get_json(force=True, silent=True) or {}
    key, action = str(body.get("key") or ""), body.get("action")
    if not key or action not in ("short", "long", "dismiss"):
        abort(400)
    try:
        if action == "dismiss":
            growth.dismiss_request(key)
        else:
            growth.queue_request(key, action)
    except KeyError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    return jsonify({"ok": True})


@app.post("/api/grow/gold")
def grow_gold():
    """A gold-mine idea: queue it next (as a Short or a long video) or dismiss it; or "scout" to search now."""
    from . import growth

    body = request.get_json(force=True, silent=True) or {}
    key, action = str(body.get("key") or ""), body.get("action")
    if action == "scout":
        if not uploader.is_authorized():
            return jsonify({"ok": False, "error": "Connect YouTube first."}), 400
        started = growth.scout_in_background(load_config())
        return jsonify({"ok": started, "error": None if started else
                        "Already searched in the last 6 hours (each search uses YouTube API units)."})
    if not key or action not in ("short", "long", "dismiss"):
        abort(400)
    try:
        if action == "dismiss":
            growth.dismiss_gold(key)
        else:
            growth.queue_gold(key, action)
    except KeyError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    return jsonify({"ok": True})


@app.post("/api/grow/pinned")
def grow_pinned():
    from . import growth

    body = request.get_json(force=True, silent=True) or {}
    if not body.get("id"):
        abort(400)
    growth.mark_pinned(str(body["id"]))
    return jsonify({"ok": True})


@app.post("/api/grow/open-reels")
def grow_open_reels():
    from . import growth

    folder = growth.reels_dir(load_config())
    if not folder:
        return jsonify({"ok": False, "error": "Reels files are turned off in config.yaml"}), 400
    folder.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(folder)  # type: ignore[attr-defined]
    return jsonify({"ok": True})


@app.get("/api/topics")
def topics():
    """Coming up: the topics queued in topics.txt in the order they get used, each with the time of the
    autopilot video it goes to, assuming every video works (the page shows times while the autopilot is on)."""
    queued, last_research, _ = coming_up(load_config())
    return jsonify({"topics": queued, "last_research": last_research})


@app.post("/api/make")
def make():
    data = request.get_json(force=True, silent=True) or {}
    fmt = data.get("format", "short")
    if fmt not in ("short", "long"):
        abort(400)
    params = {"fmt": fmt, "topic": (data.get("topic") or "").strip() or None,
              "pillar": data.get("pillar") or None, "upload": bool(data.get("upload")),
              "privacy": data.get("privacy") or None, "demo": bool(data.get("demo")), "origin": "you"}
    runner.submit("make", params)
    return jsonify({"queued": True})


@app.post("/api/upload/<int:vid>")
def upload(vid: int):
    data = request.get_json(force=True, silent=True) or {}
    with runner.upload_lock:  # a second click must not upload the same video again
        if vid in runner.uploading or (history.get(vid) or {}).get("status") == "uploaded":
            return jsonify({"queued": False, "note": "Already uploading or uploaded"})
        runner.uploading.add(vid)
    runner.submit("upload", {"vid": vid, "privacy": data.get("privacy") or None})
    return jsonify({"queued": True})


_approve_lock = threading.Lock()


@app.post("/api/approve/<int:vid>")
def approve(vid: int):
    """A held private draft you watched and liked gets the next free publish time. Runs now, not behind a render in
    the job queue: it's one quick YouTube call."""
    with _approve_lock:  # two clicks (or two videos) must not take the same publish time
        try:
            slot = Pipeline(load_config()).approve(vid)
        except Exception as exc:
            log.error("Couldn't approve #%d: %s", vid, exc)
            return jsonify({"ok": False, "error": str(exc)})
    return jsonify({"ok": True, "publish_at": None if slot == "by-you" else slot})


@app.post("/api/youtube/connect")
def connect_youtube():
    if not uploader.has_client_file():
        return jsonify({"ok": False, "error": "Missing credentials\\client_secret.json (see README: Connect YouTube)."}), 400
    youtube["attempt"] += 1  # also lets the user start over while an old attempt is still waiting
    youtube.update(connecting=True, error=None)
    threading.Thread(target=_connect_youtube, args=(youtube["attempt"],), daemon=True,
                     name=f"youtube-auth-{youtube['attempt']}").start()
    return jsonify({"ok": True})


@app.post("/api/open-folder")
def open_folder():
    """Open the Desktop videos folder in File Explorer (this server only runs on the user's own PC)."""
    folder = Pipeline(load_config()).videos_folder()
    if not folder:
        return jsonify({"ok": False, "error": "output.desktop_folder is turned off in config.yaml"}), 400
    folder.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(folder)  # type: ignore[attr-defined]
    return jsonify({"ok": True, "folder": str(folder)})


def _start_autopilot() -> None:
    global _autopilot_stop
    autopilot.update(on=True, error=None)
    _autopilot_stop = threading.Event()
    threading.Thread(target=_autopilot_thread, args=(_autopilot_stop,), daemon=True, name="autopilot").start()


@app.post("/api/pause")
def toggle_pause():
    """The Pause / Resume button: video making stops at the next safe point and waits (see pause.py)."""
    data = request.get_json(force=True, silent=True) or {}
    pause.set_paused(bool(data.get("paused")))
    return jsonify({"paused": pause.is_paused(), "since": pause.paused_since()})


@app.post("/api/autopilot")
def toggle_autopilot():
    data = request.get_json(force=True, silent=True) or {}
    if data.get("on") and not autopilot["on"]:
        _start_autopilot()
    elif not data.get("on") and _autopilot_stop:
        _autopilot_stop.set()
        autopilot["on"] = False
    return jsonify(autopilot)


def _media(vid: int, key: str):
    row = history.get(vid)
    path = Path(row[key]) if row and row.get(key) else None
    if not path or not path.exists():
        abort(404)
    return send_file(path, conditional=True)


@app.get("/media/<int:vid>/video")
def media_video(vid: int):
    return _media(vid, "video_path")


@app.get("/media/<int:vid>/thumb")
def media_thumb(vid: int):
    return _media(vid, "thumbnail_path")


AUTOPILOT_CHECK = 120  # seconds between checks that the autopilot is still running


def _keep_autopilot_on() -> None:
    """The autopilot is always on: whenever none is running (when the studio opens, or if it ever stops),
    start the background one, unless the studio's own Autopilot switch is running it here."""
    time.sleep(5)  # let the window load first
    while True:
        try:
            if not autopilot["on"]:
                ensure_running()
        except Exception as exc:
            log.warning("Couldn't start the autopilot: %s", exc)
        time.sleep(AUTOPILOT_CHECK)


def _exit_when_idle(seconds: float) -> None:
    """Desktop app: quit once the window has been closed for `seconds` and nothing is running.
    (An open window polls every 1.5 s, and at least once a minute while minimized.)"""
    tick = time.monotonic()
    while True:
        time.sleep(15)
        now = time.monotonic()
        if now - tick > 90:  # the PC was asleep: give the window a moment to reconnect
            _activity["last"] = now
        tick = now
        busy = runner.state["running"] or not runner.queue.empty() or autopilot["on"] or youtube["connecting"]
        if not busy and now - _activity["last"] > seconds:
            log.info("The AutoTube Studio window was closed; stopping the dashboard.")
            os._exit(0)


def _busy() -> bool:
    """Is anything being made, uploaded or signed in to right now?"""
    return bool(runner.state["running"] or not runner.queue.empty() or runner.uploading or autopilot["running"]
                or youtube["connecting"])


_restarts = {"on": False}  # this Studio may restart itself (the desktop app)


def _restart_studio(why: str) -> None:
    """Start a fresh AutoTube Studio (same window, Autopilot switch as it was) and end this one."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    cmd = [str(exe), str(Path(__file__).resolve().parent.parent / "main.py"), "app", "--reopen"]
    if autopilot["on"]:
        cmd.append("--autopilot-on")
    log.info("AutoTube Studio: restarting %s", why)
    _spawn_detached(cmd)
    os._exit(0)  # the new copy takes the port and the open window's page reconnects to it


def _restart_when_updated(check_seconds: float) -> None:
    """Desktop app: AutoTube was updated (through OneDrive, or by Claude), so restart AutoTube Studio to load
    the new version, the same way the background autopilot does (see updates.py). Only while nothing is
    being made, and only if the Studio is staying open (its window is open, or its Autopilot switch is on):
    otherwise it quits soon anyway, and the next time it opens it loads the new version."""
    watcher = updates.Watcher()
    while True:
        time.sleep(check_seconds)
        try:
            if not updates.enabled(load_config()) or not watcher.ready() or _busy():
                continue
            window_open = time.monotonic() - _activity["last"] < 90
            if not (window_open or autopilot["on"]):
                continue
            _restart_studio("to load the new version of AutoTube (nothing is being made)")
        except Exception as exc:
            log.warning("Couldn't check for a new version of AutoTube: %s", exc)


def serve(port: int = 8765, open_browser: bool = True, idle_exit: float | None = None,
          sock: socket.socket | None = None, autopilot_on: bool = False, restart_on_update: bool = False) -> None:
    """Run the dashboard. The desktop app passes `idle_exit` (quit after its window closes), `sock`
    (the port it bound early, so the window could open while this module was still loading) and
    `restart_on_update` (restart itself when AutoTube was updated). `autopilot_on` turns the Autopilot
    switch on (it was on before such a restart)."""
    load_config()
    history.init()
    url = f"http://127.0.0.1:{port}"
    log.info("Dashboard running at %s%s", url, "" if idle_exit else " (Ctrl+C to stop)")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # no log line for every poll of the page
    _restarts["on"] = restart_on_update  # the desktop app: may restart itself (a new version, a stuck video)
    if autopilot_on:
        _start_autopilot()
    if idle_exit:
        threading.Thread(target=_exit_when_idle, args=(idle_exit,), daemon=True, name="idle-exit").start()
    if restart_on_update:
        threading.Thread(target=_restart_when_updated, args=(float(os.environ.get("AUTOTUBE_UPDATE_CHECK", 60)),),
                         daemon=True, name="update-check").start()
    threading.Thread(target=_keep_autopilot_on, daemon=True, name="autopilot-keeper").start()
    from . import alerts  # new comments every 15 min; phone alerts (alerts.ntfy_topic) for hits and waiting comments

    threading.Thread(target=alerts.watch, args=(load_config, threading.Event()), daemon=True,
                     name="alerts").start()
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    if sock is None:
        app.run(host="127.0.0.1", port=port, threaded=True, debug=False, use_reloader=False)
    else:
        from werkzeug.serving import make_server

        make_server("127.0.0.1", port, app, threaded=True, fd=sock.fileno()).serve_forever()
