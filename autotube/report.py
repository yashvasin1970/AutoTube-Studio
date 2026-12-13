"""The weekly "what worked" report: every Sunday (or when the last one is a week old), which of the week's Shorts
won and lost and why, comparing topic (pillar), opening, length, posting time and style over the last 4 weeks.
The AI turns the numbers into a few short lessons; the script writer and topic picker then see those lessons in
every prompt, so the channel does more of what worked. AutoTube Studio shows the report on the Analytics tab.

Saved in <data home>/reports/<date>.json. Read-only YouTube calls.
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
from pathlib import Path

from pydantic import BaseModel

from .utils import data_home, log

REPORT_DAY = 6       # Sunday
WINDOW_DAYS = 28     # Shorts compared
MIN_AGE_DAYS = 2     # a Short needs this long before its numbers mean anything


class Lessons(BaseModel):
    summary: str
    winners_why: list[str]
    losers_why: list[str]
    lessons: list[str]


def _folder() -> Path:
    path = data_home() / "reports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def latest() -> dict | None:
    files = sorted(_folder().glob("????-??-??.json"))
    for f in reversed(files):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def due(today: dt.date | None = None) -> bool:
    today = today or dt.date.today()
    last = latest()
    if not last:
        return True
    made = dt.date.fromisoformat(last["day"])
    return (today - made).days >= 7 or (today.weekday() == REPORT_DAY and made != today and (today - made).days >= 2)


def _bucket_len(seconds: float) -> str:
    return "under 45 s" if seconds < 45 else "45-60 s" if seconds <= 60 else "over 60 s"


def _bucket_hour(hour: int) -> str:
    return f"{hour:02d}:00"


def collect(videos: list[dict], retention: dict, rows: list[dict], openings: dict,
            today: dt.date | None = None, subs: dict | None = None) -> list[dict]:
    """The channel's Shorts of the last WINDOW_DAYS with everything the report compares (`subs`: subscribers
    gained per video, from insights.fetch_subscribers)."""
    subs = subs or {}
    today = today or dt.date.today()
    by_id = {r["youtube_id"]: r for r in rows if r.get("youtube_id")}
    out = []
    for v in videos:
        if not (0 < (v.get("seconds") or 0) <= 180) or v.get("privacy") != "public":
            continue
        try:
            age = (today - dt.date.fromisoformat(v["published"])).days
        except (KeyError, ValueError):
            continue
        if not MIN_AGE_DAYS <= age <= WINDOW_DAYS:
            continue
        row = by_id.get(v["id"]) or {}
        made = {}
        if row.get("folder"):
            try:
                made = json.loads((Path(row["folder"]) / "metadata.json").read_text(encoding="utf-8")) \
                    .get("made_with") or {}
            except (OSError, ValueError):
                made = {}
        r = retention.get(v["id"]) or {}
        o = openings.get(v["id"]) or {}
        hour = None
        if row.get("publish_at") and row["publish_at"] != "by-you":
            try:
                hour = dt.datetime.fromisoformat(row["publish_at"].replace("Z", "+00:00")).astimezone().hour
            except ValueError:
                hour = None
        out.append({
            "id": v["id"], "title": v["title"], "age": age, "views": v["views"], "likes": v.get("likes", 0),
            "subs": ((subs or {}).get(v["id"]) or {}).get("gained", 0),
            "viewed_pct": round(float(r.get("averageViewPercentage") or 0)) or None,
            "stayed_pct": o.get("stayed_pct"), "hook": o.get("hook_text") or "", "first_line": o.get("first_line", ""),
            "seconds": v["seconds"], "pillar": row.get("pillar") or "(made before AutoTube)",
            "hour": hour, "style": made.get("style") or "footage", "music_mood": made.get("music_mood") or "",
        })
    best: dict[str, dict] = {}  # the same Short uploaded twice counts once (its better copy)
    for s in out:
        key = s["title"].strip().lower()
        if key not in best or s["views"] > best[key]["views"]:
            best[key] = s
    return list(best.values())


def compare(shorts: list[dict]) -> dict[str, list[dict]]:
    """Median views (and how many Shorts) per pillar, length, posting time and style."""
    groups: dict[str, dict[str, list[int]]] = {"topic": {}, "length": {}, "posting time": {}, "style": {}}
    for s in shorts:
        groups["topic"].setdefault(s["pillar"], []).append(s["views"])
        groups["length"].setdefault(_bucket_len(s["seconds"]), []).append(s["views"])
        if s["hour"] is not None:
            groups["posting time"].setdefault(_bucket_hour(s["hour"]), []).append(s["views"])
        groups["style"].setdefault(s["style"], []).append(s["views"])
    out = {}
    for name, g in groups.items():
        rows = [{"group": k, "median_views": round(statistics.median(v)), "shorts": len(v)} for k, v in g.items()]
        out[name] = sorted(rows, key=lambda r: -r["median_views"])
    # the monetization bottleneck: how many subscribers each topic brings per 1,000 views
    per: dict[str, list[tuple[int, int]]] = {}
    for s in shorts:
        per.setdefault(s["pillar"], []).append((s.get("subs", 0), s["views"]))
    out["subscribers"] = sorted(({"group": k, "gained": sum(g for g, _ in v), "shorts": len(v),
                                  "per_1000_views": round(1000 * sum(g for g, _ in v) / max(1, sum(w for _, w in v)), 2)}
                                 for k, v in per.items()), key=lambda r: (-r["per_1000_views"], -r["gained"]))
    return out


def build(cfg: dict, writer=None, videos=None, retention=None, rows=None, openings=None,
          today: dt.date | None = None, subs: dict | None = None) -> dict:
    """Make this week's report (and save it)."""
    from . import history, insights

    today = today or dt.date.today()
    videos = videos if videos is not None else insights.fetch_videos()
    rows = rows if rows is not None else history.recent(500)
    if retention is None:
        ids = [v["id"] for v in videos if 0 < (v.get("seconds") or 0) <= 180][:200]
        try:
            retention = insights.fetch_retention(ids)
        except Exception as exc:
            log.info("Weekly report: no watch data (%s)", exc)
            retention = {}
    openings = openings if openings is not None else insights.load_openings().get("shorts", {})
    if subs is None:
        try:
            subs = insights.fetch_subscribers(WINDOW_DAYS + MIN_AGE_DAYS)
        except Exception as exc:
            log.info("Weekly report: no subscriber data (%s)", exc)
            subs = {}
    shorts = collect(videos, retention, rows, openings, today, subs)
    week = [s for s in shorts if s["age"] <= 7 + MIN_AGE_DAYS]
    week.sort(key=lambda s: -s["views"])
    typical = round(statistics.median([s["views"] for s in shorts])) if shorts else 0
    report = {"day": today.isoformat(), "shorts_compared": len(shorts), "typical_views": typical,
              "winners": week[:3], "losers": week[-3:][::-1] if len(week) > 3 else [],
              "compare": compare(shorts), "summary": "", "winners_why": [], "losers_why": [], "lessons": []}
    if len(shorts) >= 6:
        def line(s):
            return (f"- \"{s['title']}\": {s['views']} views, +{s.get('subs', 0)} subscribers, "
                    f"{s['viewed_pct'] or '?'}% watched, "
                    f"{s['stayed_pct'] if s['stayed_pct'] is not None else '?'}% stayed past the first second, "
                    f"{s['seconds']} s, {s['pillar']}, posted {_bucket_hour(s['hour']) if s['hour'] is not None else '?'}"
                    f", {s['style']}"
                    + (f", hook \"{s['hook']}\", first line \"{s['first_line']}\"" if s['hook'] or s['first_line']
                       else ", opening not recorded"))
        table = "\n".join(f"{name}: " + "; ".join(f"{r['group']} {r['median_views']} median views ({r['shorts']})"
                                                for r in rows_) for name, rows_ in report["compare"].items()
                          if name != "subscribers")
        table += "\nSubscribers gained per 1,000 views, by topic: " + "; ".join(
            f"{r['group']} {r['per_1000_views']} ({r['gained']} from {r['shorts']} Shorts)"
            for r in report["compare"]["subscribers"])
        prompt = f"""You analyse a small YouTube Shorts channel about India's defence, space programme and science
questions. A typical Short of the last 4 weeks got {typical} views.

This week's best Shorts:
{chr(10).join(line(s) for s in report['winners'])}

This week's weakest Shorts:
{chr(10).join(line(s) for s in report['losers']) or '- (too few this week)'}

Median views over the last 4 weeks, by group (Shorts in brackets; groups with 1-2 Shorts are noise). "?" and "not recorded" mean the app has no data for it, not that something was missing from the video:
{table}

Write:
- summary: 2 sentences on how the week went, in plain words.
- winners_why: one short line per best Short on what most likely made it work (topic, hook, first line, length,
  time), as concrete as the data allows.
- losers_why: the same for the weakest ones.
- lessons: 3-5 short, specific instructions for the next week's topics and scripts, each starting with "Do more"
  or "Do less" or "Keep" (e.g. "Do more Indian fighter-jet questions that name the jet in the first line").
  Only what the numbers support; say "maybe" where samples are small. No advice about thumbnails, uploading or
  posting times (the topics and scripts are what these lessons steer).
  Subscribers are this channel's bottleneck (it needs 1,000 to earn), so weigh what brings SUBSCRIBERS, not only
  views: at least one lesson is about which topics or openings bring subscribers."""
        try:
            if writer is None:
                from .llm import ScriptWriter

                writer = ScriptWriter(cfg)
            schema = {"type": "object", "additionalProperties": False,
                      "required": ["summary", "winners_why", "losers_why", "lessons"],
                      "properties": {"summary": {"type": "string"},
                                     "winners_why": {"type": "array", "items": {"type": "string"}},
                                     "losers_why": {"type": "array", "items": {"type": "string"}},
                                     "lessons": {"type": "array", "items": {"type": "string"}}}}
            result, _ = writer.backend.json_call([{"role": "user", "content": prompt}], schema, Lessons,
                                                 system="You are a careful YouTube analyst. You only claim what "
                                                        "the numbers show.", max_tokens=8000, effort="low")
            report.update(summary=result.summary.strip(), winners_why=result.winners_why[:3],
                          losers_why=result.losers_why[:3], lessons=[x.strip() for x in result.lessons if x.strip()][:5])
        except Exception as exc:
            log.info("Weekly report: the AI couldn't write the lessons now (%s); numbers only.", exc)
            report["ai_error"] = str(exc)[:200]
    (_folder() / f"{today.isoformat()}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False),
                                                         encoding="utf-8")
    log.info("Weekly report: %d Shorts compared, %d lessons.", len(shorts), len(report["lessons"]))
    return report


def weekly(cfg: dict) -> dict | None:
    """Make the report when it's due (Sunday, or a week after the last one). Returns it, or None."""
    if not (cfg.get("growth") or {}).get("weekly_report", True) or not due():
        return None
    from . import uploader

    if not uploader.is_authorized():
        return None
    return build(cfg)


def lessons_block() -> str:
    """The latest lessons, for the script writer's and topic picker's prompts."""
    rep = latest()
    if not rep or not rep.get("lessons"):
        return ""
    return ("Lessons from this channel's own Shorts (weekly report of " + rep["day"] + "):\n"
            + "\n".join(f"- {x}" for x in rep["lessons"]))
