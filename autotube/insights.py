"""Channel insights: learn from the channel's existing videos (topics, formats, views) so new topics
and scripts double down on what this audience actually watches."""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics

from pydantic import BaseModel

from .utils import data_home, log

PROFILE_FILE = data_home() / "channel_profile.json"
REFRESH_DAYS = 3  # the channel adds 4 videos a day, so its numbers move fast
RECENT_DAYS = (2, 30)  # Shorts this many days old count as recent results (younger ones are still collecting views)


class PillarIdea(BaseModel):
    name: str
    description: str


class ChannelProfile(BaseModel):
    summary: str
    what_works: list[str]
    what_to_avoid: list[str]
    title_style: str
    hook_style: str
    pillars: list[PillarIdea]


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}
PROFILE_SCHEMA = _obj({
    "summary": _STR,
    "what_works": _STR_LIST,
    "what_to_avoid": _STR_LIST,
    "title_style": _STR,
    "hook_style": _STR,
    "pillars": {"type": "array", "items": _obj({"name": _STR, "description": _STR})},
})

ANALYST_SYSTEM = ("You are a YouTube growth analyst. You find what a specific audience responds to by reading "
                  "the channel's own numbers, and you give concrete, honest advice.")


def _seconds(iso: str | None) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    d, h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0, 0)
    return d * 86400 + h * 3600 + mi * 60 + s


def clean_title(title: str) -> str:
    """Title without hashtags/emoji, for topic de-duplication."""
    t = re.sub(r"#\S+", " ", title)
    t = re.sub(r"[^\w\s'’?!:,.-]", " ", t)
    return " ".join(t.split())


def fetch_videos() -> list[dict]:
    """All uploads of the connected channel with basic stats (read-only API calls)."""
    from . import uploader

    yt = uploader.client()
    ch = yt.channels().list(part="contentDetails,snippet", mine=True).execute()["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        resp = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                       pageToken=token).execute()
        ids += [it["contentDetails"]["videoId"] for it in resp.get("items", [])]
        token = resp.get("nextPageToken")
        if not token or len(ids) >= 300:
            break
    videos = []
    for i in range(0, len(ids), 50):
        resp = yt.videos().list(part="snippet,statistics,contentDetails,status", id=",".join(ids[i:i + 50])).execute()
        for v in resp.get("items", []):
            st = v.get("statistics", {})
            videos.append({
                "id": v["id"], "title": v["snippet"]["title"], "published": v["snippet"]["publishedAt"][:10],
                "seconds": _seconds(v["contentDetails"].get("duration")), "views": int(st.get("viewCount", 0)),
                "likes": int(st.get("likeCount", 0)), "privacy": v["status"]["privacyStatus"],
            })
    videos.sort(key=lambda v: v["published"], reverse=True)
    return videos


def fetch_retention(video_ids: list[str]) -> dict[str, dict]:
    """How much of each video people actually watch, from YouTube Analytics (read-only): averageViewPercentage,
    averageViewDuration (seconds) and, for Shorts, engagedViews (views that weren't an instant swipe-away).
    Empty when the login has no analytics permission yet (Reconnect YouTube adds it). Data lags ~2 days."""
    from . import uploader

    if not video_ids or not uploader.has_analytics():
        return {}
    ya = uploader.analytics_client()
    out: dict[str, dict] = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        base = dict(ids="channel==MINE", startDate="2015-01-01", endDate=dt.date.today().isoformat(),
                    dimensions="video", filters="video==" + ",".join(chunk), sort="-views", maxResults=200)
        resp, last = None, None
        for metrics in ("views,engagedViews,averageViewDuration,averageViewPercentage",
                        "views,averageViewDuration,averageViewPercentage"):  # engagedViews may not be offered
            try:
                resp = ya.reports().query(metrics=metrics, **base).execute()
                break
            except Exception as exc:
                last = exc
        if resp is None:
            raise last  # type: ignore[misc]
        cols = [h["name"] for h in resp.get("columnHeaders", [])]
        for row in resp.get("rows", []) or []:
            rec = dict(zip(cols, row))
            out[rec.pop("video")] = rec
    return out


def fetch_subscribers(days: int = 90) -> dict[str, dict]:
    """Subscribers each video brought in (and lost) over the last `days` days, with its views: {video id:
    {"gained", "lost", "views"}}. Read-only YouTube Analytics; empty without the analytics permission."""
    from . import uploader

    if not uploader.has_analytics():
        return {}
    end = dt.date.today()
    query = dict(ids="channel==MINE", startDate=(end - dt.timedelta(days=days)).isoformat(), endDate=end.isoformat(),
                 metrics="subscribersGained,subscribersLost,views", dimensions="video", sort="-subscribersGained",
                 maxResults=200)
    try:
        resp = uploader.analytics_client().reports().query(**query).execute()
    except Exception:  # YouTube Analytics sometimes answers 500 once; the same request then works
        import time

        time.sleep(2)
        resp = uploader.analytics_client().reports().query(**query).execute()
    cols = [h["name"] for h in resp.get("columnHeaders", [])]
    out = {}
    for row in resp.get("rows", []) or []:
        rec = dict(zip(cols, row))
        out[rec["video"]] = {"gained": int(rec.get("subscribersGained") or 0),
                             "lost": int(rec.get("subscribersLost") or 0), "views": int(rec.get("views") or 0)}
    return out


def _attach_retention(videos: list[dict]) -> int:
    """Add viewed_pct / stayed_pct to the Shorts that have analytics. Returns how many got numbers."""
    try:
        ret = fetch_retention([v["id"] for v in videos if 0 < v["seconds"] <= 180])
    except Exception as exc:  # analytics is a bonus: never fail the profile
        log.warning("Couldn't read YouTube analytics (%s); learning from views only.", exc)
        return 0
    for v in videos:
        r = ret.get(v["id"])
        if r:
            v["viewed_pct"] = round(float(r.get("averageViewPercentage") or 0))
            if r.get("engagedViews") is not None and r.get("views"):
                v["stayed_pct"] = round(100 * float(r["engagedViews"]) / max(1.0, float(r["views"])))
    return len(ret)


_COUNTDOWN = re.compile(r"\b(top \d+|ranked|\d+ (deadliest|fastest|biggest|largest|greatest|most))\b", re.I)


def _style_watch(videos: list[dict]) -> dict:
    """Measured, not the AI's reading: average % watched of ranked-countdown Shorts vs question/story Shorts."""
    groups: dict[str, list[int]] = {"countdown": [], "question": []}
    for v in videos:
        if v.get("viewed_pct") is None or v["views"] < 50:
            continue
        groups["countdown" if _COUNTDOWN.search(v["title"]) else "question"].append(v["viewed_pct"])
    return {k: {"avg": round(sum(x) / len(x)), "n": len(x)} for k, x in groups.items() if len(x) >= 3}


def _format_group(title: str) -> str:
    """Classify a title into a broad repeatable format for channel-level comparisons."""
    t = (title or "").lower()
    if re.search(r"\\btop\\s+\\d+|\\b\\d+\\s+(fastest|biggest|largest|greatest|most)\\b", t):
        return "countdown"
    if re.search(r"\\bwhy\\b|\\bhow\\b|\\bwhat\\b|\\bcan\\b|\\bwould\\b|\\bdoes\\b|\\bis\\b", t):
        return "question"
    return "other"


def _length_group(seconds: int) -> str:
    if seconds < 30:
        return "under_30s"
    if seconds < 45:
        return "30_44s"
    if seconds < 60:
        return "45_59s"
    if seconds < 90:
        return "60_89s"
    return "90s_plus"


def performance_patterns(videos: list[dict]) -> dict:
    """Compare format and duration groups using median views/day and available retention.

    Groups with fewer than three videos are omitted to avoid over-reading tiny samples.
    """
    groups: dict[str, list[dict]] = {}
    today = dt.date.today()
    for v in videos:
        if v.get("privacy") != "public" or not (0 < v.get("seconds", 0) <= 180):
            continue
        try:
            age = (today - dt.date.fromisoformat(v["published"])).days
        except (KeyError, ValueError):
            continue
        if age < 2:
            continue
        row = {"views_per_day": v.get("views", 0) / max(age, 1),
               "viewed_pct": v.get("viewed_pct")}
        groups.setdefault("format:" + _format_group(v.get("title", "")), []).append(row)
        groups.setdefault("length:" + _length_group(v["seconds"]), []).append(row)

    result = {}
    for name, rows in groups.items():
        if len(rows) < 3:
            continue
        item = {"videos": len(rows),
                "median_views_per_day": round(statistics.median(x["views_per_day"] for x in rows), 1)}
        retention = [x["viewed_pct"] for x in rows if x["viewed_pct"] is not None]
        if len(retention) >= 3:
            item["avg_viewed_pct"] = round(sum(retention) / len(retention))
        result[name] = item
    return result


def _watch_note(v: dict) -> str:
    parts = []
    if v.get("viewed_pct") is not None:
        parts.append(f"{v['viewed_pct']}% watched")
    if v.get("stayed_pct") is not None:
        parts.append(f"{v['stayed_pct']}% didn't swipe away")
    return (", " + ", ".join(parts)) if parts else ""


def recent_results(videos: list[dict], today: dt.date | None = None, count: int = 5) -> dict[str, list[dict]]:
    """The channel's recent Shorts that did best and worst, by views (measured, not the AI's reading), so
    new topics follow the winners and steer clear of the flops."""
    today = today or dt.date.today()
    lo, hi = RECENT_DAYS
    recent = []
    for v in videos:
        try:
            age = (today - dt.date.fromisoformat(v["published"])).days
        except (KeyError, ValueError):
            continue
        if v.get("privacy") == "public" and 0 < v["seconds"] <= 180 and lo <= age <= hi:
            recent.append({"title": clean_title(v["title"]) or v["title"], "views": v["views"], "days": age,
                           **{k: v[k] for k in ("viewed_pct", "stayed_pct") if v.get(k) is not None}})
    if len(recent) < 4:
        return {"hits": [], "flops": []}
    median = statistics.median(v["views"] for v in recent)
    ranked = sorted(recent, key=lambda v: -v["views"])
    return {"hits": [v for v in ranked[:count] if v["views"] > median],
            "flops": [v for v in ranked[::-1][:count] if v["views"] < median]}


def build(cfg: dict) -> dict:
    """Fetch the channel's videos, ask the AI writer to profile the audience, and save the result."""
    from .llm import ScriptWriter

    videos = [v for v in fetch_videos() if v["privacy"] == "public"]
    with_watch = _attach_retention(videos)
    recent = recent_results(videos)
    if len(videos) < 3:
        raise RuntimeError("The channel needs at least 3 public videos to learn from.")
    median = statistics.median(v["views"] for v in videos)
    listing = "\n".join(f"- {v['published']} | {v['seconds']}s | {v['views']} views{_watch_note(v)} | {v['likes']} likes"
                        f" | {v['title']}" for v in videos)
    if with_watch:
        listing += ("\n\n'% watched' is how much of the Short people watch on average, and '% didn't swipe away' how "
                    "many kept watching past the first moment. These decide how far YouTube pushes a Short, so treat "
                    "them as the strongest signal of what holds this audience (hooks, topics, length, pacing).")
    name = cfg["channel"]["name"]
    prompt = f"""These are all public videos on the YouTube channel "{name}" (newest first), with length and results.
Median views: {median:g}. Recent uploads have had less time to collect views; keep that in mind.

{listing}

Work out what this audience responds to, based only on these numbers:
- summary: 2-3 sentences on what the channel is about and who seems to watch.
- what_works: 3-6 concrete patterns behind the best performers (topics, angles, formats, lengths, title styles).
- what_to_avoid: 2-5 patterns behind the weakest videos.
- title_style: one sentence describing titles that fit this channel and its winners.
- hook_style: one sentence describing the kind of opening line that fits.
- pillars: exactly 3 content pillars that double down on what works. Each has a short name and a one-sentence
  description specific enough to generate many fresh topics.
Keep recommendations factual and brand-safe: respectful, no inflammatory or partisan takes on wars or conflicts."""
    writer = ScriptWriter(cfg)
    profile, _ = writer.backend.json_call([{"role": "user", "content": prompt}], PROFILE_SCHEMA, ChannelProfile,
                                          system=ANALYST_SYSTEM, max_tokens=8000)
    ranked = sorted(videos, key=lambda v: -v["views"])
    data = {
        "updated": dt.datetime.now().isoformat(timespec="seconds"),
        "channel": name,
        "video_count": len(videos),
        "median_views": median,
        # each video's views, and the usual for Shorts and long videos: the Library's "viral ranking" (how many times
        # its usual a video got; Codie Sanchez's Content Mission Control tracks the same)
        "views_by_id": {v["id"]: v["views"] for v in videos},
        "usual_views": usual_views(videos),
        "profile": profile.model_dump(),
        "top_videos": [{"title": clean_title(v["title"]) or v["title"], "views": v["views"], "seconds": v["seconds"]}
                       for v in ranked[:8]],
        "past_titles": [clean_title(v["title"]) for v in videos if clean_title(v["title"])],
        "recent_hits": recent["hits"],
        "recent_flops": recent["flops"],
        "style_watch": _style_watch(videos),
        "performance_patterns": performance_patterns(videos),
        # Shorts that held viewers best (by % watched, at least 50 views), even if few people saw them yet
        "best_held": [{"title": clean_title(v["title"]) or v["title"], "views": v["views"],
                       "viewed_pct": v["viewed_pct"], **({"stayed_pct": v["stayed_pct"]} if "stayed_pct" in v else {})}
                      for v in sorted((v for v in videos if v.get("viewed_pct") is not None and v["views"] >= 50),
                                      key=lambda v: -v["viewed_pct"])[:5]],
    }
    PROFILE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    log.info("Channel profile updated from %d videos (median %g views).", len(videos), median)
    return data


def usual_views(videos: list[dict]) -> dict[str, float]:
    """The median views of the channel's public Shorts and long videos (each needs 3 or more)."""
    out = {}
    for kind, test in (("short", lambda v: 0 < v["seconds"] <= 180), ("long", lambda v: v["seconds"] > 180)):
        views = [v["views"] for v in videos if test(v) and v.get("privacy", "public") == "public"]
        if len(views) >= 3:
            out[kind] = float(statistics.median(views))
    return out


def viral_ranking(row: dict, data: dict | None = None) -> float | None:
    """How many times its usual views (the channel's median for its format) a library video got, as of the last
    profile refresh (weekly); None when that's not known yet."""
    data = data if data is not None else load()
    if not data or not row.get("youtube_id"):
        return None
    views = (data.get("views_by_id") or {}).get(row["youtube_id"])
    usual = (data.get("usual_views") or {}).get(row.get("format") or "")
    if views is None or not usual:
        return None
    return round(views / max(1.0, usual), 1)


def load() -> dict | None:
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_stale(data: dict | None) -> bool:
    if not data:
        return True
    try:
        age = dt.datetime.now() - dt.datetime.fromisoformat(data["updated"])
    except (KeyError, ValueError):
        return True
    return age > dt.timedelta(days=REFRESH_DAYS)


def refresh_if_stale(cfg: dict) -> dict | None:
    """Re-learn about once a week (one AI request); never fails a video job."""
    from . import uploader

    data = load()
    if is_stale(data) and uploader.is_authorized():
        try:
            data = build(cfg)
        except Exception as exc:
            log.warning("Couldn't refresh the channel profile (%s); using the saved one.", exc)
    return data


# ---------------------------------------------------------------- openings: what keeps viewers past the first second

OPENINGS_FILE = data_home() / "openings.json"
OPENING_AFTER_DAYS = 2   # YouTube Analytics lags ~2 days, and a Short's first days decide its reach
OPENING_MIN_VIEWS = 30   # fewer views say little about an opening


def load_openings() -> dict:
    try:
        return json.loads(OPENINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"shorts": {}}


def learn_openings(limit: int = 300) -> int:
    """Two days after each of AutoTube's Shorts goes public, record its opening (hook text, first line, first shot)
    with how many viewers stayed past it (didn't swipe away) and how much they watched. The script writer then
    sees which openings held viewers and which lost them. Read-only YouTube calls; returns how many were added."""
    from pathlib import Path

    from . import history, uploader

    if not uploader.has_analytics():
        return 0
    data = load_openings()
    now = dt.datetime.now(dt.timezone.utc)
    todo = []
    for row in history.recent(limit):
        if row.get("format") != "short" or row.get("status") != "uploaded" or not row.get("youtube_id") \
                or row["youtube_id"] in data["shorts"] or not row.get("folder"):
            continue
        try:
            public = dt.datetime.fromisoformat(str(row.get("publish_at")).replace("Z", "+00:00"))
        except ValueError:  # published by hand ("by-you"): use when it was made
            public = dt.datetime.fromisoformat(row["created_at"]).astimezone()
        age = (now - public).days
        if OPENING_AFTER_DAYS <= age <= 45:
            todo.append((row, age))
    if not todo:
        return 0
    ret = fetch_retention([r["youtube_id"] for r, _ in todo])
    added = 0
    for row, age in todo:
        r = ret.get(row["youtube_id"]) or {}
        views = int(float(r.get("views") or 0))
        if views < OPENING_MIN_VIEWS and age < 10:
            continue  # still collecting views: measure again later
        try:
            saved = json.loads((Path(row["folder"]) / "script.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        script = saved.get("script", saved)
        first = (script.get("scenes") or [{}])[0]
        data["shorts"][row["youtube_id"]] = {
            "title": row.get("title"), "hook_text": script.get("hook_text", ""),
            "first_line": first.get("narration", ""),
            "first_shot": ", ".join(first.get("visual_queries") or []) or first.get("setting", ""),
            "views": views, "viewed_pct": round(float(r.get("averageViewPercentage") or 0)),
            "stayed_pct": round(100 * float(r["engagedViews"]) / max(1.0, float(r["views"])))
            if r.get("engagedViews") is not None and r.get("views") else None,
            "days": age, "measured": now.date().isoformat(),
            **{k: v for k, v in (script.get("packaging") or {}).items() if isinstance(v, str)}}
        added += 1
    if added:
        OPENINGS_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        log.info("Learned from %d more Short opening(s) (how many viewers stayed past the first second).", added)
    return added


PACKAGING_MEASURE = {"opening": "stayed_pct", "shape": "viewed_pct", "title_form": "views",
                     "thumb_kind": "views"}  # what each part of a Short's packaging mostly decides


def packaging_weights(kind: str, choices, min_shorts: int = 3) -> dict[str, float]:
    """Pick weights for one part of a Short's packaging (its opening, story shape, ...), from how this channel's own
    Shorts did with each: an opening that kept more viewers past the first second comes up more often, one that lost
    them less often (never dropped: tastes change). Anything tried on fewer than min_shorts Shorts keeps weight 1,
    so new styles still get their chance."""
    names = list(choices)
    measure = PACKAGING_MEASURE.get(kind, "stayed_pct")
    groups: dict[str, list[float]] = {}
    for o in load_openings()["shorts"].values():
        value, score = o.get(kind), o.get(measure)
        if value in names and isinstance(score, (int, float)) and o.get("views", 0) >= OPENING_MIN_VIEWS:
            groups.setdefault(value, []).append(float(score))
    every = [x for xs in groups.values() for x in xs]
    if not every:
        return {n: 1.0 for n in names}
    overall = max(1e-6, sum(every) / len(every))
    weights = {}
    for n in names:
        xs = groups.get(n) or []
        weights[n] = round(min(2.5, max(0.4, (sum(xs) / len(xs) / overall) ** 2)), 3) \
            if len(xs) >= min_shorts else 1.0
    return weights


def openings_block(count: int = 4) -> str:
    """The openings that kept the most and the fewest viewers, as text for the Short script prompt."""
    rows = [o for o in load_openings()["shorts"].values()
            if o.get("stayed_pct") is not None and o.get("views", 0) >= OPENING_MIN_VIEWS]
    if len(rows) < 2 * count:
        return ""
    rows.sort(key=lambda o: -o["stayed_pct"])

    def line(o: dict) -> str:
        return (f'  - {o["stayed_pct"]}% stayed: hook text "{o["hook_text"]}", first line "{o["first_line"]}", '
                f'first shot: {o["first_shot"] or "?"}')

    return ("Openings measured on this channel (\"stayed\" = viewers who didn't swipe away in the first second; "
            "it decides how far YouTube pushes a Short). Copy what the best ones do, avoid what the worst do:\n"
            "Best:\n" + "\n".join(line(o) for o in rows[:count]) + "\n"
            "Worst:\n" + "\n".join(line(o) for o in rows[-count:]))


def prompt_block(data: dict | None) -> str:
    """The profile as text for topic and script prompts."""
    if not data:
        return ""
    p = data["profile"]
    top = "\n".join(f"  - {v['title']} ({v['views']} views, {v['seconds']}s)" for v in data["top_videos"][:6])
    text = (f"What this channel's audience responds to (learned from its own {data['video_count']} videos):\n"
            f"{p['summary']}\n"
            "Works well:\n" + "\n".join(f"  - {x}" for x in p["what_works"]) + "\n"
            "Avoid:\n" + "\n".join(f"  - {x}" for x in p["what_to_avoid"]) + "\n"
            f"Best performers so far:\n{top}\n"
            f"Title style: {p['title_style']}\nHook style: {p['hook_style']}")

    def listing(items: list[dict]) -> str:
        return "\n".join(f"  - {v['title']} ({v['views']} views after {v['days']} days{_watch_note(v)})"
                         for v in items)

    patterns = data.get("performance_patterns") or {}
    if patterns:
        text += "\\nMeasured Short patterns (groups need at least 3 videos; views/day helps account for upload age):"
        for name, stats in sorted(patterns.items()):
            detail = f"{stats['videos']} videos, median {stats['median_views_per_day']} views/day"
            if "avg_viewed_pct" in stats:
                detail += f", {stats['avg_viewed_pct']}% average viewed"
            text += f"\\n  - {name}: {detail}"
        text += "\\nTreat these as directional signals, not guarantees; prefer patterns supported by enough uploads."
    sw = data.get("style_watch") or {}
    if "countdown" in sw and "question" in sw:
        text += (f"\nMeasured on this channel: ranked-countdown Shorts are watched {sw['countdown']['avg']}% through on "
                 f"average ({sw['countdown']['n']} Shorts), single-question story Shorts {sw['question']['avg']}% "
                 f"({sw['question']['n']} Shorts). Prefer the format that holds viewers longer.")
    if data.get("best_held"):
        text += ("\nShorts that held viewers best (copy their hooks, pacing and length):\n"
                 + "\n".join(f"  - {v['title']} ({v['views']} views{_watch_note(v)})" for v in data["best_held"]))

    if data.get("recent_hits"):
        text += "\nRecent Shorts that worked (make more like these):\n" + listing(data["recent_hits"])
    if data.get("recent_flops"):
        text += ("\nRecent Shorts that flopped (avoid these kinds of topics and titles):\n"
                 + listing(data["recent_flops"]))
    return text
