"""Two channel posts a day for YouTube's Posts tab: a poll the AI writes about the channel's recent topics, and the
ready-made post of the newest public video that hasn't had its post yet. YouTube doesn't let apps publish posts,
so AutoTube Studio shows them ready to paste (Copy, then Open my Posts tab). One file per day in posts/."""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path

from pydantic import BaseModel

from . import history
from .utils import data_home, log

RETRY_MINUTES = 15  # after the AI couldn't write the poll, wait this long before asking again
POLL_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["question", "options"],
               "properties": {"question": {"type": "string"},
                              "options": {"type": "array", "items": {"type": "string"}}}}

_LOCK = threading.Lock()
_writing = threading.Event()


class Poll(BaseModel):
    question: str
    options: list[str]


def _folder() -> Path:
    path = data_home() / "posts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load(day: str | None = None) -> dict | None:
    try:
        return json.loads((_folder() / f"{day or dt.date.today().isoformat()}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(data: dict) -> None:
    path = _folder() / f"{data['day']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _earlier(days: int = 30) -> list[dict]:
    files = sorted(_folder().glob("????-??-??.json"), reverse=True)
    out = []
    for f in files[:days + 1]:
        if f.stem != dt.date.today().isoformat():
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
    return out


def is_public(row: dict, now: dt.datetime | None = None) -> bool:
    """Has the video gone public? AutoTube knows only for videos it scheduled to go public (publish_at)."""
    when = row.get("publish_at")
    if not (row.get("youtube_id") and when):
        return False
    try:
        at = dt.datetime.fromisoformat(str(when).replace("Z", "+00:00"))
    except ValueError:
        return False
    return at <= (now or dt.datetime.now(dt.timezone.utc))


def pick_video(exclude: set[int]) -> dict | None:
    """The newest public video with a ready-made post that no earlier day used."""
    for row in history.recent(200):
        if row.get("status") != "uploaded" or row["id"] in exclude or not is_public(row) or not row.get("folder"):
            continue
        try:
            meta = json.loads((Path(row["folder"]) / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("post_text"):
            return row
    return None


def clean_poll(poll: Poll) -> Poll | None:
    """YouTube's limits: 2 to 5 answers of at most 65 characters."""
    question = " ".join(poll.question.split())[:300]
    options, seen = [], set()
    for o in poll.options:
        o = " ".join(str(o).split())[:65]
        if o and o.casefold() not in seen:
            seen.add(o.casefold())
            options.append(o)
    return Poll(question=question, options=options[:5]) if question and len(options) >= 2 else None


def write_poll(cfg: dict, writer=None) -> Poll:
    from .llm import WRITER_SYSTEM, ScriptWriter, topic_areas, viewer_name_rule

    ch = cfg["channel"]
    recent = [r.get("title") or r.get("topic") for r in history.recent(40)
              if r.get("status") in ("rendered", "uploaded") and (r.get("title") or r.get("topic"))][:12]
    before = [d["poll"]["question"] for d in _earlier(14) if d.get("poll")]
    prompt = f"""You run the community posts of the YouTube channel "{ch['name']}".
Audience: {ch['audience']}
Tone: {ch['tone']}
Language: {ch.get('language_name', 'English')}

The channel's latest videos:
{chr(10).join(f'- {t}' for t in recent) or '- (none yet)'}

Write ONE poll for today's post on the channel's Posts tab. It should make viewers want to tap an answer and then
comment, and keep them thinking about the channel's subjects.
- question: under 100 characters; a specific, fun guess or opinion question tied to one of the videos above or to
  the channel's topic areas ({topic_areas(cfg)}). At most one
  emoji. If it asks for a fact, the facts must be true and well known.
- options: 3 or 4 answers, each under 40 characters, no emojis, clearly different from each other.
- No politics, no hostile takes on any country or conflict, no "comment below" or "subscribe" lines.
- Don't repeat or closely copy these earlier polls: {'; '.join(before) or 'none'}
{viewer_name_rule(cfg, "poll")}"""
    writer = writer or ScriptWriter(cfg)
    poll, _ = writer.backend.json_call([{"role": "user", "content": prompt}], POLL_SCHEMA, Poll,
                                       system=WRITER_SYSTEM, max_tokens=2000, effort="low")
    cleaned = clean_poll(poll)
    if not cleaned:
        raise RuntimeError("the AI's poll had too few answers")
    return cleaned


def ensure_today(cfg: dict, writer=None) -> dict:
    """Today's two posts, filling in what's missing: the video post (once a new video is public) and the poll."""
    with _LOCK:
        today = dt.date.today().isoformat()
        data = load(today) or {"day": today, "poll": None, "video": None, "posted": {}}
        if data.get("video") is None:
            used = {d.get("video") for d in _earlier()}
            row = pick_video({u for u in used if u})
            data["video"] = row["id"] if row else None
        if data.get("poll") is None and time.time() - float(data.get("poll_tried", 0)) > RETRY_MINUTES * 60:
            data["poll_tried"] = time.time()
            try:
                data["poll"] = write_poll(cfg, writer).model_dump()
                data.pop("poll_error", None)
                log.info("Today's channel poll is ready: %s", data["poll"]["question"])
            except Exception as exc:
                data["poll_error"] = str(exc)[:300]
                log.warning("Couldn't write today's channel poll (tries again in %d min): %s", RETRY_MINUTES, exc)
        _save(data)
        return data


def ensure_in_background(cfg: dict) -> bool:
    """Start filling in today's posts unless that's already running. True if it started."""
    if _writing.is_set():
        return False
    _writing.set()

    def work():
        try:
            ensure_today(cfg)
        except Exception as exc:
            log.warning("Today's posts: %s", exc)
        finally:
            _writing.clear()

    threading.Thread(target=work, daemon=True, name="daily-posts").start()
    return True


def writing() -> bool:
    return _writing.is_set()


def mark_posted(which: str, done: bool = True) -> dict:
    with _LOCK:
        today = dt.date.today().isoformat()
        data = load(today) or {"day": today, "poll": None, "video": None, "posted": {}}
        data.setdefault("posted", {})[which] = bool(done)
        _save(data)
        return data
