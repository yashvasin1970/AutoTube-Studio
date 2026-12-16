"""End-to-end job: topic -> research -> script -> voice -> footage -> captions -> render -> upload."""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import logging
import os
import random
import re
import shutil
import time
import traceback
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import (computers, history, insights, jobwatch, pause, scriptcheck, transfer, uploader, variety, visualcheck,
               wikimedia, ytskills)
from .captions import align, build_ass
from .config import load_config, resolve
from .demo import demo_script
from .llm import (ScriptWriter, VideoScript, clean_hook, clean_post, clean_script, missing_key_message,
                  writer_status)
from .making import Making
from .media import Clip, ShotRequest, StockFootage, credits, exact_tokens, shows_exact, subject_score
from .render import FPS, Shot, grab_frame, plan_shots, render_video
from .thumbnail import (LAYOUTS, contrast_accents, fewer_words, make_thumbnail, make_versus_thumbnail,
                        readable_at_18, versus_names)
from .tts import Narration, prune_cache, synthesize
from .utils import (OUTPUT_DIR, ROOT, data_home, desktop_dir, fmt_timestamp, font_family_name,
                    is_temporary_error, log, safe_filename, slugify, stay_awake)

ProgressFn = Callable[[str, float], None]  # (message, overall progress 0..1)

MUSIC_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"}
WINDOWS_CAPTION_FONTS = [r"C:\Windows\Fonts\ariblk.ttf", r"C:\Windows\Fonts\impact.ttf",
                         r"C:\Windows\Fonts\arialbd.ttf"]
TOPICS_FILE = ROOT / "topics.txt"
_RESEARCH_HEADER = re.compile(r"#\s*(?:Daily|Weekly) topic research\s+(\d{4}-\d{2}-\d{2})", re.IGNORECASE)


def parse_queue_line(line: str) -> tuple[str | None, str, str, str | None] | None:
    """One topics.txt line, like "short: Topic || optional angle || optional pillar", as
    (format, topic, angle, pillar name). The format is None when the line has no "short:"/"long:"
    prefix (it then suits both). None for comments and blank lines."""
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    fmt = None
    prefix, _, rest = text.partition(":")
    if prefix.lower() in ("short", "long") and rest.strip():
        fmt, text = prefix.lower(), rest.strip()
    parts = [p.strip() for p in text.split("||")]
    if not parts[0]:
        return None
    return fmt, parts[0], parts[1] if len(parts) > 1 else "", (parts[2] if len(parts) > 2 else "") or None


def read_queue() -> tuple[list[dict], str | None]:
    """The topics waiting in topics.txt, in the order they get used, and the date (YYYY-MM-DD) of the
    latest weekly topic research noted there, if any. Changes nothing."""
    try:
        lines = TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return [], None
    topics, research = [], []
    for line in lines:
        parsed = parse_queue_line(line)
        if parsed:
            fmt, topic, angle, pillar = parsed
            topics.append({"format": fmt, "topic": topic, "angle": angle, "pillar": pillar})
        elif m := _RESEARCH_HEADER.match(line.strip()):
            research.append(m.group(1))
    return topics, max(research, default=None)


def queue_line(fmt: str, topic: str, angle: str = "", pillar: str | None = None) -> str:
    """A topic as a topics.txt line (see parse_queue_line)."""
    def clean(text) -> str:
        return " ".join(str(text or "").replace("||", "|").split())
    return f"{fmt}: {clean(topic)} || {clean(angle)} || {clean(pillar)}"


def put_back(line: str) -> bool:
    """Insert a topics.txt line above the first queued topic, so it's used next.
    False when that topic is already queued."""
    new = parse_queue_line(line)
    if not new:
        return False
    try:
        lines = TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    for old in filter(None, map(parse_queue_line, lines)):
        if old[1].casefold() == new[1].casefold() and (old[0] == new[0] or None in (old[0], new[0])):
            return False
    first = next((i for i, text in enumerate(lines) if parse_queue_line(text)), len(lines))
    lines.insert(first, line.strip())
    TOPICS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def requeue(line: str) -> bool:
    """Add a topics.txt line at the end of the queue (after every other topic). False when it's already queued."""
    new = parse_queue_line(line)
    if not new:
        return False
    try:
        lines = TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    for old in filter(None, map(parse_queue_line, lines)):
        if old[1].casefold() == new[1].casefold() and (old[0] == new[0] or None in (old[0], new[0])):
            return False
    while lines and not lines[-1].strip():
        lines.pop()
    lines.append(line.strip())
    TOPICS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


# Kinds of cover (16 Dec 2026, from "Top 100 Thumbnails" by Jon Youshaei: the best thumbnails each play on one of
# a few emotions): plain (the subject named, in the rotating layouts), arrow (a red arrow at the subject with a short
# label), mystery (the subject in a spotlight, the rest dark, the "what's hidden" text) and scale (the striking real
# number, big). Comparison is the "X vs Y" split-screen cover, used whenever a title compares two things.
THUMB_KINDS = {"plain": 1.0, "arrow": 1.0, "mystery": 0.8, "scale": 0.8}


def cover_for_kind(kind: str, script) -> tuple[str, str, str | None]:
    """(kind, cover text, layout or None for the rotation) for that kind of cover. Falls back to "plain" when the
    script has no text for it (no number for scale, no third option for mystery). The text has at most 4 words."""
    options = [" ".join(str(t).split()) for t in script.thumbnail_text_options if str(t).strip()]
    main = fewer_words(script.thumbnail_text or (options[0] if options else ""))
    if kind == "scale":
        nums = [t for t in options[1:] if re.search(r"\d", t) and len(t.split()) <= 4]
        if nums:
            return "scale", nums[0], "outline"
    elif kind == "mystery":
        if len(options) >= 3 and len(options[2].split()) <= 4:
            return "mystery", options[2], "spotlight"
    elif kind == "arrow":
        return "arrow", main, "arrow"
    return "plain", main, None


def _requeue_ledger() -> dict:
    """How many times each topic was sent to the end of topics.txt after failing twice (this PC's own count)."""
    try:
        return json.loads((data_home() / "requeued_topics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_requeue_ledger(ledger: dict) -> None:
    try:
        (data_home() / "requeued_topics.json").write_text(json.dumps(ledger, indent=1), encoding="utf-8")
    except OSError as exc:
        log.warning("Couldn't save the requeued topics: %s", exc)


# upload.review_before_publish: every video that would be scheduled is uploaded as a private draft with this note,
# and waits for the Approve button in AutoTube Studio (or: autotube approve <id>).
APPROVAL_NOTE = ("Not scheduled: waiting for your approval. It's a private draft: watch it, then click Approve in "
                 "AutoTube Studio to give it the next free publish time.")
CUT_OFF = "Stopped before it finished (the app or PC was closed, or it got stuck)."
# Failures that have nothing to do with the topic, besides the busy or offline services of is_temporary_error.
_NOT_THE_TOPIC = ("daily limit", "Stopped before it finished", "tries again later", "retries later",
                  "API key", "config.yaml")


def blames_topic(err) -> bool:
    """Could the topic itself be why a video failed? Not when an online service was busy or offline,
    a daily limit was used up, a setup problem got in the way or the app was closed.
    `err` is the exception or its saved text."""
    return not (is_temporary_error(err) or any(hint in str(err or "") for hint in _NOT_THE_TOPIC))


# A video that stops before the end (the voice service failed, the PC was shut down...) continues where
# it left off on its next try: same script, and the voice lines, footage plan and shots it finished.
RESUME_DAYS = 3  # how long a stopped video's work folder is kept for that
# When Google's AI is too busy to check the footage, wait and ask again (1, 3, then 5 minutes) before giving up:
# unchecked footage is how a WWII museum ship ended up on the cover of a BrahMos video.
CHECK_RETRY_WAITS = (60, 180, 300)


def _alive(pid: int) -> bool:
    """Is that process still running? A "running" video whose maker is gone was cut off."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists
        try:
            code = wintypes.DWORD()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _clip_dict(clip: Clip | None) -> dict | None:
    return None if clip is None else {**dataclasses.asdict(clip), "path": str(clip.path) if clip.path else None}


def _clip_from(data: dict | None) -> Clip | None:
    if not data:
        return None
    known = {f.name for f in dataclasses.fields(Clip)}
    clip = Clip(**{k: v for k, v in data.items() if k in known})
    if clip.path and not str(clip.path).startswith("http"):
        clip.path = Path(clip.path)
    return clip


def video_link(fmt: str | None, youtube_id: str | None) -> str | None:
    if not youtube_id:
        return None
    return f"https://youtube.com/shorts/{youtube_id}" if fmt == "short" else f"https://youtu.be/{youtube_id}"


def fallback_post(script: VideoScript) -> str:
    """A channel post for scripts written before posts existed (or when the AI left it empty)."""
    first = script.scenes[0].narration if script.scenes else ""
    return "\n\n".join(p for p in (script.title, first, "What do you think? Tell us in the comments.") if p)


def compose_post(body: str, hashtags: list[str], fmt: str | None, youtube_id: str | None) -> str:
    """The channel post exactly as it gets pasted: its words, the video's link and up to 3 hashtags."""
    body = (body or "").strip()
    if not body:
        return ""
    link = video_link(fmt, youtube_id)
    watch = "Watch the Short" if fmt == "short" else "Watch the full video"
    parts = [body, f"▶ {watch}: {link}" if link else "▶ (The video's link goes here once it's on YouTube.)"]
    tags = " ".join(f"#{h}" for h in hashtags[:3] if h)
    if tags:
        parts.append(tags)
    return "\n\n".join(parts)


def _export_text(meta: dict, post: str) -> str:
    """The .txt next to a video in the Desktop videos folder."""
    text = (f"TITLE\n{meta['title']}\n\nDESCRIPTION\n{meta['description']}\n\n"
            f"TAGS\n{', '.join(meta.get('tags', []))}\n")
    if meta.get("title_options"):
        text += ("\nOTHER TITLES TO TEST (YouTube Studio > the video > Test & compare: YouTube shows each to some "
                 "viewers and keeps the one watched most)\n" + "\n".join(meta["title_options"]) + "\n")
    related = meta.get("related_video")
    if related:
        text += (f"\nRELATED VIDEO (in the YouTube app or Studio, edit this Short and add it as its related video)\n"
                 f"{related['title']}\n{related['url']}\n")
    if "related_video" in meta:  # a Short
        text += ("\nCOVER (in the YouTube app, edit this Short, tap the thumbnail and slide to the very last frame: "
                 "it's the designed thumbnail)\n")
    if post:
        text += f"\nCHANNEL POST (paste it on your channel's Posts tab, with the post picture)\n{post}\n"
    return text


_STOPWORDS = set("the a an of to in on for and or is are was were why how what who which with its it this that by from "
                 "at as be can could does did do just your you vs than into over under after before really so".split())


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words if len(w) > 2 and w not in _STOPWORDS}


def related_long_video(about: str, pillar: str | None) -> dict | None:
    """The channel's long video that best matches a Short (shared keywords, then same pillar, then newest), to link
    as the Short's "Related video". None if no long video is on YouTube yet."""
    want = _keywords(about)
    best = None
    rows = list(history.recent(400))
    try:  # two computers: the long videos are often made on the other one
        rows += computers.other_videos()
    except Exception as exc:
        log.debug("Couldn't read the other computers' videos: %s", exc)
    for row in rows:
        if row.get("format") != "long" or row.get("status") != "uploaded" or not row.get("youtube_id"):
            continue
        score = len(want & _keywords(f"{row.get('title') or ''} {row.get('topic') or ''}"))
        key = (score, row.get("pillar") == pillar, row.get("created_at") or "")
        if best is None or key > best[0]:
            best = (key, row)
    if not best:
        return None
    row = best[1]
    return {"title": row.get("title") or row.get("topic") or "Long video", "youtube_id": row["youtube_id"],
            "url": f"https://youtu.be/{row['youtube_id']}"}


@dataclass
class JobOptions:
    fmt: str = "short"
    topic: str | None = None
    pillar: str | None = None
    upload: bool | None = None       # None = follow config.yaml
    privacy: str | None = None
    publish_at: str | None = None    # RFC3339 UTC, schedules the video to go public
    demo: bool = False
    script_path: str | None = None   # render an existing (possibly hand-edited) script.json
    origin: str = ""                 # "autopilot" or "you", shown in the studio's making-of
    style: str | None = None         # Shorts: "footage" or "animated" (a drawn "what if" story); None = config.
                                     # Long videos are always footage.
    engine: str | None = None        # animated Shorts: "2d" (drawn in Python) or "blender" (3D); None = config


CATCH_UP_BEHIND_DAYS = 1  # upload.*_catch_up_times are used while the next free normal time is further off than this


class Pipeline:
    def __init__(self, cfg: dict | None = None, on_progress: ProgressFn | None = None):
        self.cfg = cfg or load_config()
        self.progress = on_progress or (lambda msg, frac: None)
        self._mk: Making | None = None  # the making-of of the video being made
        wikimedia.configure(self.cfg)  # the contact Wikimedia's requests carry (facts lookup and footage)
        history.init()

    # ---------------------------------------------------------------- helpers

    def _report(self, msg: str, frac: float) -> None:
        jobwatch.beat(msg)  # a sign of life for the stuck-video watch (jobwatch.py)
        self.progress(msg, frac)
        if self._mk:
            self._mk.progress(msg, frac)

    def _step(self, msg: str, frac: float) -> None:
        # The Pause button: a new step only starts once video making is resumed (nothing is cut off mid-step)
        pause.wait_if_paused(lambda: self._report(f"Paused before: {msg}. Press Resume to carry on.", frac))
        log.info(msg)
        self._report(msg, frac)

    def _choose_pillar(self, wanted: str | None, fmt: str) -> dict:
        pillars = self.cfg["channel"]["pillars"]
        if wanted:
            for p in pillars:
                if wanted.lower() in p["name"].lower():
                    return p
            log.warning("Pillar %r not found in config; picking automatically.", wanted)
        weights = [max(0.0, float(p.get("weight", 1) or 0)) for p in pillars]
        if sum(weights) <= 0:
            weights = [1.0] * len(pillars)
        # Each pillar gets its share of videos of this format (pillar "weight"; 6 Dec 2026: defence 4, the others 1,
        # as defence brings most of the views). Recent videos count most (each older one 0.9 as much), and the
        # pillar furthest below its share goes next; on a tie, the one used least recently. In a simulation this
        # gave defence ~64% with never more than two in a row (counting only the last N videos made runs of 4).
        used = [r["pillar"] for r in history.recent(120)
                if r.get("format") == fmt and r.get("pillar") and r.get("status") != "failed"][:30]
        recent = {p["name"]: 0.0 for p in pillars}
        for age, name in enumerate(used):
            if name in recent:
                recent[name] += 0.9 ** age
        seen = sum(recent.values()) or 1.0
        total = sum(weights)
        last = history.pillar_last_used(fmt)
        oldest_first = sorted(range(len(pillars)), key=lambda i: last.get(pillars[i]["name"], ""))  # never used first
        candidates = [i for i, w in enumerate(weights) if w > 0]
        best = max(candidates, key=lambda i: (round(weights[i] / total - recent[pillars[i]["name"]] / seen, 6),
                                              -oldest_first.index(i)))
        return pillars[best]

    def short_style(self, opts: JobOptions, fmt: str, pillar: dict, script: VideoScript | None = None) -> str:
        """How a Short looks: "animated" (a drawn "what if" story) or "footage" (narration over real footage).
        Long videos are always footage. Chosen in Studio or on the command line > a saved script's own style
        > the pillar's short_style > formats.short.style. 6 Dec 2026: defence and ISRO Shorts are footage again
        (real jets and rockets got the views), the science questions stay drawn."""
        if fmt != "short":
            return "footage"
        if opts.style:
            return opts.style.lower()
        if script is not None:
            return "animated" if any(s.setting for s in script.scenes) else "footage"
        return str(pillar.get("short_style") or self.cfg["formats"]["short"].get("style") or "footage").lower()

    @staticmethod
    def _pop_queue(fmt: str) -> tuple[str, str, str | None, str] | None:
        """Take the next topic for `fmt` out of topics.txt (line format: see parse_queue_line).
        Returns (topic, angle, pillar name, the line itself)."""
        if not TOPICS_FILE.exists():
            return None
        lines = TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
        for i, line in enumerate(lines):
            parsed = parse_queue_line(line)
            if not parsed or parsed[0] not in (None, fmt):
                continue
            _, topic, angle, pillar = parsed
            del lines[i]
            TOPICS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            log.info("Using queued topic from topics.txt: %s", topic)
            return topic, angle, pillar, line.strip()
        return None

    def _failed_settings(self) -> tuple[int, int]:
        f = self.cfg.get("failed_videos") or {}
        return int(f.get("delete_after_failures", 2) or 0), int(f.get("max_requeues", 2) or 0)

    def _give_back(self, vid: int, line: str, err) -> str | None:
        """A video that failed returns its topic to the top of topics.txt, so the next try makes the same video
        (continuing where it stopped). Once the same topic has failed to finish twice (failed_videos.
        delete_after_failures), its tries are deleted (files and library entries: see forget_tries, done by the
        caller once the video has stopped) and the topic goes to the END of topics.txt, so other topics go first
        and it is made again later from scratch. A topic that keeps failing that way (failed_videos.max_requeues)
        is dropped for good. Returns "back", "requeued", "dropped" or None."""
        try:
            topic = (parse_queue_line(line) or (None, line))[1]
            limit, max_requeues = self._failed_settings()
            tries = self.failed_tries(vid, line)
            if limit and len(tries) + 1 >= limit:
                ledger = _requeue_ledger()
                key = line.strip().casefold()
                if ledger.get(key, 0) >= max_requeues:
                    log.warning("Dropped the topic %r: it failed to finish %d times in a row, %d times over; its "
                                "tries are deleted.", topic, limit, ledger[key] + 1)
                    ledger.pop(key, None)
                    _save_requeue_ledger(ledger)
                    return "dropped"
                ledger[key] = ledger.get(key, 0) + 1
                _save_requeue_ledger(ledger)
                requeue(line)
                log.info("The topic %r failed to finish %d times: its tries are deleted, and it went to the end of "
                         "topics.txt to be made again from scratch later.", topic, len(tries) + 1)
                return "requeued"
            if put_back(line):
                log.info("Put the topic back at the top of topics.txt, so the next try makes the same video: %s",
                         topic)
                return "back"
        except Exception as exc:  # never hide the video's own error
            log.warning("Couldn't put the topic back in topics.txt: %s", exc)
        return None

    @staticmethod
    def failed_tries(vid: int, line: str) -> list[dict]:
        """The other tries of this same topic (topics.txt line) that failed in the last week and are still in the
        library."""
        cutoff = (dt.datetime.now() - dt.timedelta(days=7)).isoformat(timespec="seconds")
        return [r for r in history.recent(300)
                if r["id"] != vid and r.get("status") == "failed" and r.get("topic_line") == line
                and (r.get("created_at") or "") >= cutoff]

    @staticmethod
    def forget_tries(rows: list[dict], keep_making: int | None = None) -> None:
        """Delete failed tries: their folders (output and work), their making-of and their library entries.
        keep_making: the try whose making-of stays, so AutoTube Studio can still say what happened to it."""
        from .making import folder_of

        for row in rows:
            folder = Path(row["folder"]) if row.get("folder") else None
            making = [folder_of(row["id"])] if row["id"] != keep_making else []
            for path in ([folder, data_home() / "work" / folder.name] if folder else []) + making:
                if path and path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
        history.delete([r["id"] for r in rows])
        if rows:
            log.info("Deleted %d failed tr%s: %s", len(rows), "y" if len(rows) == 1 else "ies",
                     ", ".join(f"#{r['id']}" for r in rows))

    @staticmethod
    def queue_ideas(ideas: list) -> int:
        """Append brainstormed ideas to topics.txt so the autopilot uses them first."""
        path = TOPICS_FILE
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        new_lines = [f"{i.format}: {i.topic} || {i.angle} || {i.pillar}" for i in ideas]
        sep = "" if not existing or existing.endswith("\n") else "\n"
        path.write_text(existing + sep + "\n".join(new_lines) + "\n", encoding="utf-8")
        return len(new_lines)

    def _caption_font(self, key: str = "captions") -> Path | None:
        path = resolve(self.cfg[key].get("font_file", ""))
        if path.is_file():
            return path
        for f in WINDOWS_CAPTION_FONTS:
            if Path(f).is_file():
                return Path(f)
        return None

    def _pick_music(self, rng: random.Random, script=None) -> Path | None:
        """A track that matches the script's mood (tense, epic or curious; each track's mood is measured once, or
        set in music.moods), else any track."""
        mcfg = self.cfg["music"]
        if not mcfg.get("enabled"):
            return None
        folder = resolve(mcfg.get("folder", "assets/music"))
        tracks = sorted(p for p in folder.glob("**/*") if p.suffix.lower() in MUSIC_EXTS) if folder.exists() else []
        if not tracks:
            return None
        wanted = (getattr(script, "music_mood", "") or "").lower()
        if wanted and mcfg.get("match_mood", True):
            from . import beats

            set_by_you = {str(k).lower(): str(v).lower() for k, v in (mcfg.get("moods") or {}).items()}
            try:
                fits = [t for t in tracks if (set_by_you.get(t.stem.lower()) or beats.track_mood(t)) == wanted]
            except Exception as exc:
                log.info("Couldn't match the music to the mood: %s", exc)
                fits = []
            if fits:
                choice = rng.choice(fits)
                log.info("Music mood: %s (%d matching tracks)", wanted, len(fits))
                return choice
        return rng.choice(tracks)

    @staticmethod
    def _chapters(script: VideoScript, narration: Narration) -> list[str]:
        marks: list[tuple[float, str]] = []
        for i, scene in enumerate(script.scenes):
            if scene.chapter:
                marks.append((0.0 if not marks else narration.scene_spans[i][0], scene.chapter))
        if not marks:
            return []
        marks[0] = (0.0, marks[0][1])
        kept = [marks[0]]
        for t, name in marks[1:]:
            if t - kept[-1][0] >= 10:
                kept.append((t, name))
        while len(kept) > 1 and narration.duration - kept[-1][0] < 10:
            kept.pop()
        if len(kept) < 3:
            return []
        return [f"{fmt_timestamp(t)} {name}" for t, name in kept]

    def _follow_card(self, fmt: str, pillar: dict, duration: float) -> tuple[float, float, str] | None:
        """growth.follow_card: a Short's last seconds show "FOLLOW FOR ..." (the pillar's follow_text). Shown only,
        never spoken, so the last line still loops back into the first."""
        gcfg = self.cfg.get("growth") or {}
        text = (pillar or {}).get("follow_text") or gcfg.get("follow_text") or ""
        if fmt != "short" or not gcfg.get("follow_card", True) or not text or duration < 8:
            return None
        seconds = float(gcfg.get("follow_seconds", 2.5))
        return (round(duration - seconds, 2), round(duration, 2), text)

    @staticmethod
    def _callouts(script, tokens, spans, hook_end: float, ask_start: float) -> list[tuple[float, float, str]]:
        """(start, end, text) for each scene's key number ("MACH 2.8"): from the moment the narrator says the
        number until a little after the scene, never over the opening hook or the end question, at least 3 s
        apart."""
        words = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                 "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]
        tens = {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
        out: list[tuple[float, float, str]] = []
        for i, (scene, toks) in enumerate(zip(script.scenes, tokens)):
            text = " ".join((scene.callout or "").split())
            number = re.search(r"\d[\d,]*(?:\.\d+)?", text)
            if i == 0 or not number or i >= len(spans):
                continue
            a, b = spans[i]
            raw = number.group(0).replace(",", "")
            lead = raw.split(".")[0]
            spoken = {words[int(lead)]} if lead.isdigit() and int(lead) <= 20 else \
                {w for w, v in tens.items() if str(v) == lead}
            # when the narrator says the number: as digits ("2.8", "3,000") or in words ("three tonnes")
            said = next((t.start for t in toks if re.sub(r"[^\d.]", "", t.text).rstrip(".") == raw
                         or re.sub(r"[^\d]", "", t.text) == lead.lstrip("0") != ""), None)
            if said is None:
                said = next((t.start for t in toks if re.sub(r"[^a-z]", "", t.text.lower()) in spoken), None)
            if said is None:
                continue  # the line doesn't say that number: no callout (it would contradict the voice)
            start = max(said, hook_end + 0.1, out[-1][1] + 0.4 if out else 0.0)
            if out and start - out[-1][0] < 3.0:
                continue
            end = min(b + 0.4, start + 2.4, ask_start - 0.05)
            if end - start >= 0.9:
                out.append((round(start, 2), round(end, 2), text))
        return out

    def _end_question(self, fmt: str, script, duration: float) -> tuple[float, float, str] | None:
        """growth.end_question: a Short's last seconds show the script's question for comments (on screen only, so
        the last line still loops back into the first)."""
        gcfg = self.cfg.get("growth") or {}
        text = getattr(script, "end_question", "") or ""
        if fmt != "short" or not gcfg.get("end_question", True) or not text or duration < 8:
            return None
        seconds = float(gcfg.get("end_question_seconds", 3.0))
        return (round(duration - seconds, 2), round(duration, 2), text)

    def _series(self, fmt: str, pillar: dict, vid: int) -> str:
        """The pillar's series name and this video's episode number ("India's War Machines #14"): the pillar's
        uploaded Shorts so far, plus this one. "" when the pillar has no series (config: pillars[].series)."""
        name = (pillar or {}).get("series") or ""
        if not name or fmt != "short":
            return ""
        done = sum(1 for r in history.recent(2000) if r["id"] != vid and r.get("format") == fmt
                   and r.get("pillar") == pillar.get("name") and r.get("status") == "uploaded")
        return f"{name} #{done + 1}"

    def _subscribe_line(self) -> str:
        """growth.subscribe_link: a link that opens the channel with YouTube's subscribe box already showing."""
        if not (self.cfg.get("growth") or {}).get("subscribe_link", True):
            return ""
        try:
            url = uploader.subscribe_url()
        except Exception as exc:
            log.debug("No subscribe link this time: %s", exc)
            return ""
        return f"New stories every day. Subscribe in one tap: {url}" if url else ""

    def _saying(self, rng: random.Random | None = None) -> str:
        """One of the channel's sayings (channel.sayings), on about one video in channel.sayings_every, never the
        same one as the last time; "" otherwise."""
        ch = self.cfg["channel"]
        sayings = [" ".join(str(x).split()) for x in ch.get("sayings") or [] if str(x).strip()]
        every = int(ch.get("sayings_every", 3) or 0)
        rng = rng or random.Random()
        if not sayings or every <= 0 or rng.random() >= 1 / every:
            return ""
        return variety.pick("saying", {x: 1.0 for x in sayings}, avoid=min(len(sayings) - 1, 2), rng=rng)

    def _outro_lines(self, pillar: str | None = None) -> list[str]:
        """channel.outros: plain lines, or {"text": ..., "pillars": [...]} for a line used only in those topic areas
        (all of them when pillar is None)."""
        out = []
        for item in self.cfg["channel"].get("outros") or []:
            text, only = (item.get("text"), item.get("pillars")) if isinstance(item, dict) else (item, None)
            text = " ".join(str(text or "").split())
            if text and (pillar is None or not only or pillar in only):
                out.append(text)
        return out

    def _outro_due(self, rng: random.Random | None = None) -> bool:
        """Whether this video ends with an outro line: about one in channel.outro_every."""
        every = int(self.cfg["channel"].get("outro_every", 3) or 0)
        return bool(self._outro_lines()) and every > 0 and (rng or random.Random()).random() < 1 / every

    def add_outro(self, script: VideoScript, rng: random.Random | None = None, pillar: str | None = None) -> str:
        """Speak one of the channel's outro lines (channel.outros) after the last line, never the same one as last
        time. A "you know why" line only follows a "Why..." title, and a line kept to some topic areas only comes in
        those. Returns the line, or "" when none fits."""
        if not script.scenes:
            return ""
        why = script.title.strip().lower().startswith("why")
        lines = [x for x in self._outro_lines(pillar or "") if why or "know why" not in x.lower()]
        last = script.scenes[-1]
        if not lines or any(last.narration.rstrip().endswith(x) for x in self._outro_lines()):
            return ""
        line = variety.pick("outro", {x: 1.0 for x in lines}, avoid=min(len(lines) - 1, 2), rng=rng)
        last.narration = last.narration.rstrip() + " " + line
        script.packaging["outro"] = line
        return line

    def _metadata(self, script: VideoScript, fmt: str, pillar: dict, narration: Narration,
                  clips: list, sources: list[dict]) -> dict:
        parts = [script.description.strip(), self._saying(), self._subscribe_line()]
        if fmt == "long":
            chapters = self._chapters(script, narration)
            if chapters:
                parts.append("Chapters:\n" + "\n".join(chapters))
        if sources:
            parts.append("Sources:\n" + "\n".join(f"- {s['title']}: {s['url']}" for s in sources[:5]))
        footage = credits(clips)
        if footage:
            more = " and others" if len(footage) > 10 else ""
            parts.append("Footage: " + ", ".join(footage[:10]) + more + ".")
        parts.append("Narrated with a synthetic voice.")
        tags = [f"#{h}" for h in script.hashtags]
        if fmt == "short":
            tags = ["#Shorts"] + tags
        parts.append(" ".join(tags))
        return {
            "title": script.title,
            "description": "\n\n".join(p for p in parts if p),
            "tags": script.tags,
            "category_id": pillar.get("category_id", 27),
            "language": self.cfg["channel"].get("language", "en"),
        }

    # ---------------------------------------------------------------- main job

    def run(self, opts: JobOptions) -> dict:
        """Make one video (see _run). The PC is kept from sleeping until it's done (autopilot.stay_awake)."""
        with stay_awake(bool(self.cfg.get("autopilot", {}).get("stay_awake", True))):
            return self._run(opts)

    def _run(self, opts: JobOptions) -> dict:
        fmt = opts.fmt
        if fmt not in ("short", "long"):
            raise ValueError("format must be 'short' or 'long'")
        if not opts.demo and not opts.script_path and not writer_status(self.cfg)[0]:
            raise RuntimeError(missing_key_message(self.cfg))  # setup problem, not a failed job
        fcfg = self.cfg["formats"][fmt]
        width, height = int(fcfg["width"]), int(fcfg["height"])
        style = (opts.style or fcfg.get("style") or "footage").lower()
        if fmt != "short":
            style = "footage"  # the animated "what if" style is for Shorts only (the user's choice, 25 Nov 2026)
        animated = style == "animated"
        rng = random.Random()
        seed = rng.randrange(1_000_000)
        now = dt.datetime.now()
        vid = history.add(created_at=now.isoformat(timespec="seconds"), format=fmt, status="running",
                          topic=opts.topic, pid=os.getpid())
        job_log = data_home() / "logs" / f"job_{vid}.log"
        handler = logging.FileHandler(job_log, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S"))
        log.addHandler(handler)
        folder: Path | None = None
        workdir: Path | None = None
        topic_line: str | None = None  # a queued or AI-picked topic, given back if this video fails
        earlier: dict | None = None    # a try of this video that stopped before the end: continued, not redone
        fact_report: dict | None = None  # scriptcheck.fact_check's report, when it ran
        fact_hold: str | None = None   # why the fact check holds this video back as a private draft
        draft_scores: list[dict] = []  # each script draft's scores (scriptcheck.pick_best)
        cover = ""  # the thumbnail the AI pictured when it picked the topic
        outro_due = False  # this video ends with one of the channel's outro lines (channel.outros)
        viral: dict | None = None  # the viral checklist's result (scriptcheck.viral_check)
        succeeded = False
        forget: list[dict] = []  # failed tries to delete once this one has stopped (see _give_back)
        mk = self._mk = Making(vid, fmt, opts.origin)
        try:
            log.info("=== Job %d: %s video ===", vid, fmt)
            mk.step("topic")
            pillar = self._choose_pillar(opts.pillar, fmt)
            history.update(vid, pillar=pillar["name"])

            # 1-3. topic, research and script ---------------------------------
            sources: list[dict] = []
            notes, angle, topic = "", "", opts.topic
            if opts.script_path:
                self._step(f"Using the script from {opts.script_path}", 0.05)
                saved = json.loads(Path(opts.script_path).read_text(encoding="utf-8"))
                if saved.get("pillar"):
                    pillar = self._choose_pillar(saved["pillar"], fmt)
                    history.update(vid, pillar=pillar["name"])
                script = clean_script(VideoScript(**saved.get("script", saved)), pillar)
                topic = topic or saved.get("topic") or script.title
                angle = saved.get("angle", "")
                sources = saved.get("sources", [])
                mk.set(topic=topic, angle=angle, pillar=pillar["name"])
                mk.step("topic", "done", "From a saved script")
                mk.step("research", "skipped", "Not needed: the script is already written")
            elif opts.demo:
                self._step("Demo mode: using the built-in sample script", 0.05)
                script = demo_script(fmt)
                topic = topic or "Octopus facts (demo)"
                mk.set(topic=topic, pillar=pillar["name"])
                mk.step("topic", "done", "Demo mode")
                mk.step("research", "skipped", "Demo mode")
            else:
                # What this channel's audience responds to (re-learned about once a week).
                profile = insights.refresh_if_stale(self.cfg)
                writer = ScriptWriter(self.cfg, profile)
                log.info("Script writer: %s%s", writer.name, " (using the channel profile)" if profile else "")
                came_from = ("Set in the autopilot schedule" if opts.origin == "autopilot" else "Typed by you") \
                    if topic else ""
                if not topic:
                    queued = self._pop_queue(fmt)
                    if queued:
                        topic, angle, queued_pillar, topic_line = queued
                        came_from = "From your topic list"
                        if queued_pillar:
                            pillar = self._choose_pillar(queued_pillar, fmt)
                            history.update(vid, pillar=pillar["name"])
                qcfg = scriptcheck.settings(self.cfg)
                past = history.past_subjects(int(qcfg["repeat_lookback"])) if qcfg["repeat_check"] else []
                if topic and topic_line and past:  # a queued topic the channel already made: skip it (only a
                    # near-identical one: you or a viewer asked for it, so a mere likeness isn't enough)
                    rep = scriptcheck.find_repeat(topic, past, max(0.85, float(qcfg["repeat_threshold"])))
                    if rep:
                        log.warning("Skipping queued topic %r: too close to %r (%.0f%% alike)", topic, rep[1],
                                    rep[0] * 100)
                        topic, angle, topic_line = None, "", None
                if not topic:
                    self._step(f"Picking a fresh {pillar['name']} topic", 0.02)
                    avoid: list[str] = []
                    for attempt in range(3):  # an AI pick that repeats an earlier video gets two more tries
                        idea = writer.pick_topic(pillar, fmt, avoid + history.recent_topics())
                        topic, angle, cover = idea.topic, idea.angle, idea.thumbnail
                        rep = scriptcheck.find_repeat(f"{topic} {angle}", past,
                                                      float(qcfg["repeat_threshold"])) if past else None
                        if not rep:
                            break
                        log.info("Topic %r is too close to %r (%.0f%% alike); picking another", topic, rep[1],
                                 rep[0] * 100)
                        avoid = [topic, rep[1]] + avoid
                    topic_line = queue_line(fmt, topic, angle, pillar["name"])
                    came_from = "Picked by the AI"
                log.info("Topic: %s%s", topic, f" ({angle})" if angle else "")
                history.update(vid, topic=topic, topic_line=topic_line)
                earlier = self._stopped_try(fmt, topic_line, vid) if topic_line else None
                if earlier:  # continue the stopped try: its script, voice lines, footage and shots are reused
                    saved = earlier["saved"]
                    if saved.get("pillar"):
                        pillar = self._choose_pillar(saved["pillar"], fmt)
                        history.update(vid, pillar=pillar["name"])
                    script = clean_script(VideoScript(**saved["script"]), pillar)
                    angle = saved.get("angle") or angle
                    notes, sources = saved.get("research_notes") or "", saved.get("sources") or []
                    history.update(earlier["id"], error=f"{earlier.get('error') or ''} Continued as #{vid}.".strip())
                    log.info("Continuing #%d from where it stopped: same script, and what it finished is reused",
                             earlier["id"])
                    came_from = f"{came_from}; continuing video #{earlier['id']} where it stopped".lstrip("; ")
                mk.set(topic=topic, angle=angle, pillar=pillar["name"])
                mk.step("topic", "done", came_from)
                if earlier:
                    mk.step("research", "skipped", "Done in the earlier try")
                elif self.cfg["llm"].get("research"):
                    mk.step("research")
                    from . import facts

                    searched = False
                    if facts.web_search_worth_trying():
                        self._step("Researching and fact-checking with web search", 0.05)
                        try:
                            notes, sources = writer.research(topic, angle)
                            searched = True
                            facts.web_search_result(True)
                        except Exception as exc:
                            log.warning("Web search failed (%s); using Wikipedia's facts.", exc)
                            facts.web_search_result(False)
                    # Wikipedia's facts and specs either way: free, and the AI's web search usually times out.
                    self._step("Reading the facts on Wikipedia", 0.07)
                    try:
                        wiki_notes, wiki_sources = facts.wikipedia_notes(topic, angle)
                    except Exception as exc:
                        log.warning("Couldn't read Wikipedia (%s).", exc)
                        wiki_notes, wiki_sources = "", []
                    if wiki_notes:
                        notes = f"{notes.strip()}\n\n{wiki_notes}".strip()
                        sources = list(sources) + wiki_sources
                        log.info("Wikipedia facts: %s", ", ".join(s["title"][11:] for s in wiki_sources))
                    if searched or wiki_notes:
                        mk.step("research", "done", ("Web search and " if searched else "")
                                + (f"Wikipedia: {', '.join(s['title'][11:] for s in wiki_sources)}" if wiki_notes
                                   else "no Wikipedia article found"))
                    else:
                        log.warning("No research notes; writing from model knowledge only.")
                        mk.step("research", "skipped", "No facts found: written from the AI's own knowledge")
                else:
                    mk.step("research", "skipped", "Off")
                mk.step("script")
                if not earlier:
                    style = self.short_style(opts, fmt, pillar)
                    animated = style == "animated"
                    qcfg = scriptcheck.settings(self.cfg)
                    n = max(1, int(qcfg["drafts_short" if fmt == "short" else "drafts_long"]))
                    drafts = []
                    outro_due = self._outro_due()
                    for d in range(n):
                        self._step("Writing the script" + (f" (draft {d + 1} of {n})" if n > 1 else ""),
                                   0.12 + 0.02 * d)
                        try:
                            drafts.append(writer.write_script(topic, angle, pillar, fmt, notes, style=style,
                                                              cover=cover, outro=outro_due))
                        except Exception:
                            if not drafts and d == n - 1:
                                raise
                            log.warning("Draft %d failed; going on with the others", d + 1, exc_info=True)
                    if not drafts:
                        raise RuntimeError("No script draft could be written")
                    if len(drafts) > 1:
                        self._step(f"Picking the strongest of {len(drafts)} scripts", 0.15)
                    best, draft_scores = scriptcheck.pick_best(writer, drafts, notes, topic)
                    script = drafts[best]
                    if draft_scores:
                        mk.set(drafts=draft_scores, draft_picked=best)
                    if qcfg.get("viral_check", True):  # Codie Sanchez's viral checklist (scriptcheck.VIRAL_BOXES)
                        self._step("Checking the script against the viral checklist", 0.16)
                        viral = scriptcheck.viral_check(writer, script, topic)
                        if viral["ran"] and viral["score"] < int(qcfg.get("viral_min", 4)) and viral["fix"]:
                            log.info("Viral checklist: %d of %d boxes (%s); reworking the packaging: %s",
                                     viral["score"], len(scriptcheck.VIRAL_BOXES), ", ".join(viral["ticked"]),
                                     viral["fix"])
                            try:
                                script = writer.revise_packaging(script, viral["fix"], pillar, animated)
                                again = scriptcheck.viral_check(writer, script, topic)
                                viral = {**again, "before": viral["score"]} if again["ran"] else viral
                            except Exception as exc:  # noqa: BLE001
                                log.warning("Couldn't rework the packaging (%s); keeping the script.", exc)
                        if viral["ran"]:
                            log.info("Viral checklist: %d of %d boxes: %s", viral["score"],
                                     len(scriptcheck.VIRAL_BOXES), ", ".join(viral["ticked"]) or "none")
                            mk.set(viral=viral)
                    if qcfg["fact_check"]:
                        mk.step("factcheck")
                        self._step("Fact-checking the script against the research", 0.17)
                        fact_report = scriptcheck.fact_check(writer, script, notes, topic)
                        script = clean_script(script, pillar)
                        fact_hold = scriptcheck.needs_hold(fact_report, self.cfg)
                        mk.set(factcheck=fact_report)
                        if not fact_report["ran"]:
                            mk.step("factcheck", "skipped", fact_report.get("reason", "Couldn't run")[:120])
                        else:
                            mk.step("factcheck", "failed" if fact_hold else "done",
                                    f"{fact_report['checked']} claims checked, {len(fact_report['fixed'])} fixed"
                                    + (f", {len(fact_report['unfixed'])} still wrong: held as a draft"
                                       if fact_report["unfixed"] else ""))
            if opts.script_path or earlier:  # a saved script is drawn or filmed the way it was written
                style = self.short_style(opts, fmt, pillar, script)
                animated = style == "animated"
            if fmt == "short":
                log.info("Style: %s", "animated (drawn)" if animated else "real footage")
            # the YouTube skills (.claude/skills): yt-human takes the AI tells out before the voice is recorded
            human_score, human_fixes = None, []
            try:
                script, human_fixes = ytskills.humanize_script(script, self.cfg)
                human_score = ytskills.score("\n".join(s.narration for s in script.scenes))
                if human_score:
                    mk.set(humanizer=human_score)
            except Exception as exc:  # a check that can't run must not stop a video
                log.warning("Couldn't run the YouTube skills on the script: %s", exc)
            if outro_due:
                outro = self.add_outro(script, pillar=pillar["name"])
                if outro:
                    log.info("Outro: %s", outro)
            log.info("Script: %r, %d scenes, %d words", script.title, len(script.scenes), script.word_count())
            mk.set(title=script.title, ranking_title=script.ranking_title, words=script.word_count(),
                   scenes=[{"text": s.narration, "rank": s.rank, "label": s.rank_label} for s in script.scenes])
            mk.step("script", "done", f"{len(script.scenes)} scenes, {script.word_count()} words"
                    + (f" · yt-human: {len(human_fixes)} AI tells taken out" if human_fixes else "")
                    + (f" · reads human: {human_score['verdict']}" if human_score else "")
                    + (f" · viral checklist: {viral['score']} of {len(scriptcheck.VIRAL_BOXES)}"
                       + (f" (was {viral['before']})" if viral.get("before") is not None else "")
                       if viral and viral.get("ran") else ""))
            if fact_report is None:
                mk.step("factcheck", "skipped", "Off" if not scriptcheck.settings(self.cfg)["fact_check"] else
                        "A saved script: not checked again" if (earlier or opts.script_path) else "Demo mode")

            stamp = now.strftime("%Y-%m-%d_%H%M")
            folder = OUTPUT_DIR / f"{stamp}_{fmt}_{slugify(script.title or topic or 'video')}"
            if earlier and earlier.get("folder") and Path(earlier["folder"]).is_dir():
                folder = Path(earlier["folder"])  # the stopped try's folders, with the work it finished
            folder.mkdir(parents=True, exist_ok=True)
            workdir = data_home() / "work" / folder.name
            workdir.mkdir(parents=True, exist_ok=True)
            (folder / "script.json").write_text(json.dumps({
                "topic": topic, "angle": angle, "pillar": pillar["name"], "format": fmt,
                "script": script.model_dump(), "sources": sources, "research_notes": notes,
                "fact_check": fact_report, "drafts": draft_scores, "humanizer": human_score,
            }, indent=2, ensure_ascii=False), encoding="utf-8")
            history.update(vid, title=script.title, folder=str(folder))

            # 4. voiceover -------------------------------------------------------
            mk.step("voice")
            self._step("Recording the voiceover", 0.2)
            narration = synthesize([s.narration for s in script.scenes], workdir, self.cfg, fmt,
                                   turn=script.turn_scene)
            mk.set(duration=round(narration.duration, 1))
            mk.step("voice", "done", f"{fmt_timestamp(narration.duration)} of narration")

            # 5. footage ---------------------------------------------------------
            mk.step("footage")
            self._step("Finding stock footage", 0.27)
            music = self._pick_music(rng, script)  # picked now, so the cuts can land on its beat
            shots = plan_shots(narration.scene_spans, [s.visual_queries for s in script.scenes],
                               float(fcfg.get("shot_seconds", 4)), pillar.get("fallback_visuals") or [],
                               hook_shot_seconds=float(fcfg.get("hook_shot_seconds") or 0))
            if music and not animated and fcfg.get("cut_to_beat", True):
                from . import beats

                info = beats.beat_info(music)
                if info:
                    moved = beats.snap_cuts(shots, beats.beat_times(info, narration.duration), FPS)
                    log.info("Cut to the beat of %s (%.0f BPM): %d of %d cuts moved onto a beat", music.stem,
                             60 / info["period"], moved, len(shots) - 1)
            stock = StockFootage(self.cfg, providers=pillar.get("providers"))  # a topic area's own sources
            footage: dict = {"score": 0.0}
            thumb_pick: int | None = None
            sfx_path: Path | None = None
            plan_key = self._plan_key(script, narration, width, height)
            reused = None if animated else self._load_plan(workdir, plan_key)
            if animated:  # a drawn "what if" story: every scene is drawn, nothing is searched for
                from . import animate  # needs numpy: only loaded for animated videos
                from . import blender_engine

                spans = narration.scene_spans
                specs = [s.model_dump() for s in script.scenes]
                engine = blender_engine.choose_engine(self.cfg, pillar, opts.engine)
                engine_note = ""
                self._blender_still = None  # how this video's cover is rendered in 3D, if it is
                if engine == "blender":
                    self._step("Rendering the animation in 3D (Blender)", 0.27)
                    paths, rep = blender_engine.render_scenes(
                        specs, spans, workdir, width, height, seed, self.cfg,
                        on_progress=lambda p, msg: self._step(msg, 0.27 + 0.1 * p))
                    if rep["engine"] == "2d":
                        engine_note = " in 2D (Blender: " + rep["reason"][:80] + ")"
                    elif rep["fallback"]:
                        engine_note = f" ({rep['blender']} in 3D, {rep['fallback']} in 2D)"
                    else:
                        engine_note = " in 3D with Blender"
                    mk.set(engine=rep["engine"])
                    if rep["blender"] and blender_engine.settings(self.cfg)["thumbnail"]:
                        def still(i: int, size: tuple[int, int], out: Path, specs=specs, spans=spans, seed=seed):
                            frames = max(1, round(spans[i][1] * FPS) - round(spans[i][0] * FPS))
                            return blender_engine.render_still(specs[i], frames, out, *size, seed, i, self.cfg)

                        self._blender_still = still
                else:
                    self._step("Drawing the animation", 0.27)
                    paths = animate.render_scenes(
                        specs, spans, workdir, width, height, seed,
                        on_progress=lambda p, msg: self._step(msg, 0.27 + 0.1 * p))
                shots = []
                for i, ((a, b), path) in enumerate(zip(spans, paths)):
                    frames = max(1, round(b * FPS) - round(a * FPS))
                    shots.append(Shot(a, b, frames, [script.scenes[i].setting or "drawn"], i,
                                      clip=Clip("anim", str(i), "", width, height, frames / FPS, path=path, kind="anim"),
                                      offset=0.0,
                                      punch=script.scenes[i].action in ("shock", "cheer")))  # a zoom on big moments
                sfx_path = animate.make_sfx(specs, spans, narration.duration, workdir / "sfx.wav")
                footage = {"score": 1.0, "shots": len(shots), "good": len(shots), "subject_needed": 0,
                           "subject_shown": 0, "missing": 0, "animated": True}
                mk.step("footage", "done", f"Drew {len(shots)} animated scenes{engine_note}")
                mk.step("check", "skipped", "Drawn by AutoTube: nothing to check")
            elif reused:  # the stopped try already found and AI-checked the footage for this exact voiceover
                shots, footage, thumb_pick, seed = reused
                log.info("Reusing the footage and AI check of the earlier try (%d shots)", len(shots))
                mk.step("footage", "done", f"Reused from the earlier try: {len(shots)} shots")
                mk.step("check", "done", "Checked in the earlier try")
            elif stock.enabled:
                stock.prune()
                requests_ = [ShotRequest(queries=s.queries, seconds=s.frames / FPS, fallback=s.fallback,
                                         exact=script.scenes[s.scene].subject if s.scene < len(script.scenes) else "")
                             for s in shots]
                # The video's visual vocabulary (concrete, filmable nouns). Narration is left out on
                # purpose: generic words like "burns fast" matched barbecue clips by accident.
                context = " ".join(" ".join(s.visual_queries) for s in script.scenes)
                footage = stock.fill(requests_, "portrait" if height > width else "landscape",
                                     min(width, height), seed, context=context)
                for shot, req in zip(shots, requests_):
                    shot.clip = req.clip
                log.info("Footage match: %d of %d shots strong, main subject shown in %d of %d, score %.0f%%",
                         footage["good"], footage["shots"], footage["subject_shown"], footage["subject_needed"],
                         footage["score"] * 100)
                mk.step("footage", "done", f"{footage['good']} of {footage['shots']} shots clearly match the script"
                        + (f", {footage['missing']} without footage" if footage["missing"] else ""))
                if self.cfg["visuals"].get("ai_check", True) and not opts.demo and writer_status(self.cfg)[0]:
                    try:  # the AI looks at a frame of every shot and replaces the ones that don't fit
                        mk.step("check")
                        self._step("AI checking every shot", 0.33)
                        for wait in (*CHECK_RETRY_WAITS, None):  # Google's AI is often busy for a few minutes
                            try:
                                visual = visualcheck.check_and_fix(
                                    shots=shots, requests=requests_, stock=stock, writer=ScriptWriter(self.cfg),
                                    title=script.title, topic=topic or script.title, fmt=fmt,
                                    # "[shows: HAL Tejas Mk1A]": a look-alike jet is rejected
                                    scene_lines=[(f"[shows: {s.subject}] " if s.subject else "") + s.narration
                                                 for s in script.scenes], context=context,
                                    orientation="portrait" if height > width else "landscape",
                                    min_side=min(width, height), seed=seed, workdir=workdir, width=width,
                                    height=height,
                                    on_frames=lambda idx: mk.preview_frames(workdir / "check", idx, len(shots)))
                                break
                            except Exception as exc:
                                if wait is None or not is_temporary_error(exc):
                                    raise
                                log.info("The AI can't check the footage right now (%s); trying again in %d min",
                                         str(exc)[:80], wait // 60)
                                self._step(f"AI busy; checking the footage again in {wait // 60} min", 0.33)
                                time.sleep(wait)
                        footage["visual"] = visual
                        if visual.get("checked"):
                            footage["score"] = visual["visual_ok"]  # what the AI saw beats tag matching
                            mk.checked_frames(workdir / "check", len(shots), visual)
                            swapped = len(visual.get("swapped", []))
                            mk.step("check", "done", f"Looked at {visual['checked']} shots: "
                                    + (f"swapped {swapped} that didn't fit" if swapped else "all of them fit"))
                        else:
                            mk.step("check", "skipped", "No shots to look at")
                        thumb_pick = visual.get("best_thumbnail")
                    except Exception as exc:
                        log.warning("AI visual check skipped (%s); using the footage as picked.", exc)
                        swapped = 0
                        try:  # no AI, but at least no shots too dark to see
                            swapped = visualcheck.replace_dark(
                                shots=shots, requests=requests_, stock=stock, context=context,
                                orientation="portrait" if height > width else "landscape",
                                min_side=min(width, height), seed=seed, workdir=workdir, width=width, height=height)
                        except Exception as exc2:
                            log.warning("Couldn't check the shots for darkness: %s", exc2)
                        mk.step("check", "skipped", "The AI couldn't look this time; the footage is used as picked"
                                + (f" (swapped {swapped} too dark to see)" if swapped else ""))
                else:
                    mk.step("check", "skipped", "Demo mode" if opts.demo else "Off")
                if footage["missing"]:
                    log.warning("%d of %d shots had no matching footage; using backgrounds there.",
                                footage["missing"], len(shots))
            else:
                log.warning("No stock footage source available: using animated backgrounds.")
                mk.step("footage", "skipped", "No footage key: animated backgrounds instead")
                mk.step("check", "skipped", "No footage to check")
            if not reused:  # so a try that stops later can skip all of the above
                self._save_plan(workdir, plan_key, seed, shots, footage, thumb_pick)

            # 6. captions --------------------------------------------------------
            series_label = self._series(fmt, pillar, vid) if (self.cfg.get("growth") or {}).get("series", True) else ""
            if series_label:
                log.info("Series: %s", series_label)
            style = (fcfg.get("captions") or "none").lower()
            ass_path = None
            callouts: list[tuple[float, float, str]] = []
            hook = None
            font_file = self._caption_font("captions")
            if style not in ("word_pop", "subtitles"):
                mk.step("captions", "skipped", "Off")
            if style in ("word_pop", "subtitles"):
                mk.step("captions")
                tokens = [align(s.narration, w) for s, w in zip(script.scenes, narration.scene_words)]
                font_name = (font_family_name(font_file) if font_file else None) or "Arial"
                ccfg = self.cfg["captions"]
                # Ranked countdowns: each item's badge shows from its first scene until the next item starts.
                ranked = [(i, s.rank, s.rank_label) for i, s in enumerate(script.scenes) if s.rank]
                rank_spans = [(narration.scene_spans[i][0],
                               narration.scene_spans[ranked[k + 1][0]][0] if k + 1 < len(ranked) else narration.duration,
                               rank, name) for k, (i, rank, name) in enumerate(ranked)]
                if rank_spans:
                    log.info("Ranked countdown %r: badges %s", script.ranking_title,
                             " ".join(f"#{r}" for _, _, r, _ in rank_spans))
                # Big opening text for the first scene (the question or problem the video answers).
                hook_text = script.hook_text or clean_hook(script.thumbnail_text)
                hook = (max(1.6, min(3.2, narration.scene_spans[0][1])), hook_text) if hook_text else None
                if hook:
                    log.info("Opening hook text: %s", hook_text)
                ask = self._end_question(fmt, script, narration.duration)
                # Key numbers pop up big as they're said (drawn videos have their own callouts)
                callouts = [] if animated else self._callouts(script, tokens, narration.scene_spans,
                                                               hook[0] if hook else 0.0,
                                                               ask[0] if ask else narration.duration)
                if callouts:
                    log.info("Numbers on screen: %s", ", ".join(c[2] for c in callouts))
                ass_path = build_ass(tokens, workdir / "captions.ass", style=style, width=width, height=height,
                                     font_name=font_name, text_color=ccfg.get("text_color", "#FFFFFF"),
                                     highlight_color=ccfg.get("highlight_color", "#FFE135"),
                                     words_per_caption=int(fcfg.get("words_per_caption", 3)),
                                     uppercase=bool(fcfg.get("uppercase_captions", False)),
                                     ranks=rank_spans, ranking_title=script.ranking_title,
                                     rank_color=ccfg.get("rank_color", "#E62E2E"), hook=hook,
                                     follow=self._follow_card(fmt, pillar, narration.duration),
                                     follow_color=ccfg.get("rank_color", "#E62E2E"),
                                     ask=ask, series=series_label, callouts=callouts,
                                     # long videos: a progress bar with "3 OF 7" chapter labels
                                     progress=(narration.duration,
                                               [(0.0 if i == 0 else narration.scene_spans[i][0], s.chapter)
                                                for i, s in enumerate(script.scenes) if s.chapter])
                                     if fmt == "long" and fcfg.get("progress_bar", True) else None,
                                     # animated Shorts: captions between the icons and the figure's head
                                     # (animate.Layout), not across its face
                                     pop_y=0.50 if animated and height > width else 0.63)
                badges = f", rank badges #{rank_spans[0][2]} to #{rank_spans[-1][2]}" if rank_spans else ""
                mk.step("captions", "done", ("Word-by-word captions" if style == "word_pop" else "Subtitles")
                        + (f', opening text "{hook_text}"' if hook_text else "") + badges)

            # 7. render ----------------------------------------------------------
            mk.step("render")
            if music:
                log.info("Music: %s", music.name)
            if sfx_path is None and fcfg.get("sound_effects", True):
                try:  # a jet roar under a jet, a launch rumble under a launch...; a whoosh as each number lands
                    from . import sfx

                    sfx_path, placed = sfx.build(
                        script.scenes, narration.scene_spans, narration.duration,
                        [c[0] for c in callouts] + ([hook[0]] if hook else []), workdir / "effects.wav", seed=seed)
                    if placed:
                        log.info("Sound effects: %s", "; ".join(placed))
                except Exception as exc:
                    log.warning("Couldn't make the sound effects: %s", exc)
            final = folder / "video.mp4"
            pictures: dict = {}

            def end_card() -> Path:  # Shorts: the thumbnail is also the last frame, to pick as the cover
                pictures["thumb"] = self._make_pictures(script, shots, workdir, folder, fmt, thumb_pick)
                return pictures["thumb"]

            render_video(
                shots=shots, workdir=workdir, narration_wav=narration.wav, total=narration.duration,
                width=width, height=height, ass_path=ass_path, font_file=font_file, music=music,
                music_db=float(self.cfg["music"].get("volume_db", -20)), out_path=final, fmt=fmt,
                on_progress=lambda p, msg: self._report(msg, 0.4 + 0.5 * p), seed=seed,
                sfx=sfx_path,
                end_card=end_card if fmt == "short" and fcfg.get("thumbnail_last_frame", True) else None,
            )
            # the last look before YouTube: nobody watches it first, so sound that drops out, a black or frozen
            # picture, or the wrong size or length holds it back (see the upload step)
            self._step("Checking the finished video", 0.9)
            try:
                from .finalcheck import check as final_check

                flaws = final_check(final, narration.duration, width, height, voice=narration.wav)
            except Exception as exc:  # a check that can't run must not stop a good video
                log.warning("Couldn't run the final check: %s", exc)
                flaws = []
            mk.step("render", "done", f"{len(shots)} shots, {width}×{height}"
                    + (f", music: {music.stem}" if music else "")
                    + (f" · final check: {'; '.join(flaws)}" if flaws else " · final check passed"))
            try:  # the next 2 weeks of videos pick other clips (regular viewers notice repeats)
                from .media import remember_used

                remember_used({s.clip.key for s in shots if s.clip and s.clip.provider != "anim"})
            except Exception as exc:
                log.debug("Couldn't note the clips used: %s", exc)

            # 8. thumbnail + metadata -------------------------------------------
            mk.step("thumbnail")
            self._step("Making the thumbnail", 0.91)
            mk.rendered_frames(workdir / "shots", shots, FPS, height > width)  # if the AI check made none
            thumb = pictures.get("thumb") or self._make_pictures(script, shots, workdir, folder, fmt, thumb_pick)
            meta = self._metadata(script, fmt, pillar, narration, [s.clip for s in shots if s.clip], sources)
            meta["footage_match"] = footage
            meta["title_options"] = [t for t in script.title_options if t.strip() and t.strip() != script.title][:4]
            meta["post_text"] = script.post_text or fallback_post(script)
            meta["post_hashtags"] = list(script.hashtags[:3])
            meta["end_question"] = getattr(script, "end_question", "") or ""
            # for the weekly "what worked" report
            meta["made_with"] = {"style": "animated" if animated else "footage", "music": music.stem if music else "",
                                 "music_mood": script.music_mood, "numbers_on_screen": len(callouts),
                                 "seconds": round(narration.duration, 1)}
            if series_label:  # "India's War Machines #14" opens the description (the badge shows it on screen)
                meta["series"] = series_label
                meta["description"] = f"{series_label}\n\n{meta['description']}"
            try:  # the YouTube skills: yt-title and yt-seo check the title, description and tags YouTube gets
                skills_report = ytskills.check_metadata(meta, script.title_options, narration.duration, self.cfg)
                if skills_report["notes"]:
                    meta["youtube_skills"] = skills_report["notes"]
                    mk.set(youtube_skills=skills_report["notes"])
                meta["title_options"] = [t for t in dict.fromkeys([script.title, *script.title_options])
                                         if t.strip() and t.strip() != meta["title"]][:4]
            except Exception as exc:
                log.warning("Couldn't run the YouTube skills on the title and description: %s", exc)
            if fmt == "short":  # the long video to link as this Short's "Related video" (set in YouTube)
                meta["related_video"] = related_long_video(f"{script.title} {topic or ''}", pillar["name"])
            (folder / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            (folder / "description.txt").write_text(meta["description"], encoding="utf-8")
            history.update(vid, status="rendered", video_path=str(final), thumbnail_path=str(thumb),
                           duration=round(narration.duration, 2), title=meta["title"])
            mk.set(title=meta["title"], thumbnail=True)
            skills_note = "; ".join(meta.get("youtube_skills") or [])
            mk.step("thumbnail", "done", "; ".join(n for n in (
                f'Text: "{script.thumbnail_text}"' if script.thumbnail_text else "",
                f"YouTube skills: {skills_note}" if skills_note else "") if n) or None)
            try:
                if self.write_post(vid):
                    log.info("Channel post ready (post.txt and post.jpg)")
            except Exception as exc:
                log.warning("Couldn't write the channel post: %s", exc)
            log.info("Video ready: %s (%.1fs)", final, narration.duration)
            try:
                placed = self.export_video(vid, move=True)
                if placed:
                    final = placed
                    log.info("Saved to your Desktop: %s", placed)
            except Exception as exc:  # a full disk or locked file must not fail the video
                log.warning("Couldn't move the video to the Desktop folder: %s", exc)
            if fmt == "short":  # the same Short, with a caption, ready for Instagram and Facebook Reels
                try:
                    from . import growth

                    reel = growth.save_reel(self.cfg, Path(final), meta["title"], list(script.hashtags),
                                            meta.get("end_question", ""))
                    if reel:
                        log.info("Ready for Reels: %s", reel)
                        meta["reel"] = str(reel)  # posted to Instagram once it's public on YouTube (instagram.py)
                        (folder / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                                              encoding="utf-8")
                except Exception as exc:
                    log.warning("Couldn't save the Reels copy: %s", exc)

            # 9. upload ----------------------------------------------------------
            do_upload = self.cfg["upload"].get("enabled") if opts.upload is None else opts.upload
            privacy = opts.privacy or self.cfg["upload"].get("privacy", "private")
            min_match = float(self.cfg["upload"].get("min_footage_match", 0.6))
            publish_at, draft_note = opts.publish_at, None
            if do_upload and not publish_at and not opts.privacy:
                publish_at = self.short_publish_at(fmt)  # your viewers' busiest time (upload.*_publish_times)
                if fmt == "short" and topic:
                    from . import growth

                    news_at = growth.news_publish_at(topic, self.cfg)  # breaking news can't wait days in line
                    if news_at:
                        publish_at = news_at
                        log.info("Breaking-news Short: goes public at %s instead of the next free time.", news_at)
                if publish_at and footage["score"] < min_match:  # weak footage: a draft to check, not scheduled
                    draft_note = (f"Not scheduled: only {footage.get('good', 0)} of {footage.get('shots', 0)} shots "
                                  f"clearly match the script (footage score {footage['score']:.0%}). It's a private "
                                  "draft: watch it, then publish it in YouTube Studio if it's fine.")
                    publish_at = None
                if publish_at and fact_hold:  # the fact check found a claim it couldn't fix: you decide
                    draft_note = fact_hold
                    publish_at = None
                if publish_at and getattr(narration, "voice_used", "") == "sapi":
                    draft_note = ("Not scheduled: Microsoft's voice service was down, so this was voiced with the "
                                  "offline Windows voice. It's a private draft: listen to it, then publish it in "
                                  "YouTube Studio if it's fine (or delete it).")
                    publish_at = None
                if publish_at and self.cfg["upload"].get("review_before_publish"):  # you watch every video first
                    draft_note = APPROVAL_NOTE
                    publish_at = None
            going_public = privacy != "private" or bool(publish_at)  # scheduled = public later
            skipped = None if do_upload else "Upload is off"
            if do_upload and going_public and footage["score"] < min_match:
                # Quality gate: never publish publicly when the footage clearly doesn't fit the script.
                note = (f"Held for review: only {footage.get('good', 0)} of {footage.get('shots', 0)} shots clearly "
                        f"match the script (footage score {footage['score']:.0%}). Watch it, then click Upload "
                        "if it's fine.")
                history.update(vid, error=note)
                log.warning(note)
                do_upload, skipped = False, "Held for review: the footage doesn't fit well enough to go public"
            if do_upload and flaws:  # the final check found it broken: never let it reach YouTube on its own
                note = (f"Held for review: the final check found that {'; '.join(flaws)}. Watch it, then click "
                        "Upload if it's fine.")
                history.update(vid, error=note)
                log.warning(note)
                do_upload, skipped = False, "Held for review: the final check found a problem"
                try:
                    from . import alerts

                    alerts.send(self.cfg, "⏸️ A video was held back", f"#{vid} {meta['title']}: {'; '.join(flaws)}",
                                ["pause_button"], "", 4, f"held:{vid}")
                except Exception as exc:
                    log.debug("Couldn't send the held-back alert: %s", exc)
            twin =self.already_uploaded(vid) if do_upload else None
            if twin:  # a re-render or a repeated topic must not become a second copy on the channel
                note = self._twin_note(twin)
                history.update(vid, error=note)
                log.warning(note)
                do_upload, skipped = False, "Not uploaded: the same video is already on your channel"
            if do_upload:
                mk.step("upload")
                try:
                    self.upload_existing(vid, privacy=opts.privacy, publish_at=publish_at)
                    if draft_note:
                        history.update(vid, error=draft_note)
                        log.warning(draft_note)
                        try:  # it waits for you: say so, so it doesn't sit there unseen
                            from . import alerts

                            alerts.send(self.cfg, "👀 A video is waiting for you", f"#{vid} {meta['title']}: "
                                        f"{draft_note} Approve it in AutoTube Studio to schedule it.",
                                        ["eyes"], "", 3, f"approve:{vid}")
                        except Exception as exc:
                            log.debug("Couldn't send the waiting-for-you alert: %s", exc)
                    mk.step("upload", "done", "Uploaded, goes public on schedule" if publish_at else
                            {"private": "Uploaded as a private draft", "unlisted": "Uploaded as unlisted"}
                            .get(privacy, "Uploaded and public"))
                except Exception as exc:  # keep the rendered video; it can be re-uploaded later
                    history.update(vid, error=f"Upload failed: {exc}"[:2000])
                    log.error("Upload failed (video kept, retry with: autotube upload %d): %s", vid, exc)
                    mk.step("upload", "failed", "Upload failed; it's tried again before the next video")
            else:
                mk.step("upload", "skipped", skipped)
            self._report("Done", 1.0)
            mk.finish(True)
            succeeded = True
            if topic_line:  # it worked: a topic that was sent to the end of the list starts with a clean slate
                ledger = _requeue_ledger()
                if ledger.pop(topic_line.strip().casefold(), None) is not None:
                    _save_requeue_ledger(ledger)
            return history.get(vid) or {}
        except Exception as exc:
            history.update(vid, status="failed", error=str(exc)[:2000])
            log.error("Job %d failed: %s", vid, exc)
            log.debug(traceback.format_exc())
            outcome = self._give_back(vid, topic_line, exc) if topic_line else None
            if outcome in ("requeued", "dropped"):  # deleted once this try has stopped (see finally)
                forget = [*self.failed_tries(vid, topic_line), history.get(vid) or {"id": vid}]
            mk.finish(False, error=str(exc)[:600], topic_outcome=outcome)
            if not is_temporary_error(exc):  # a busy AI or voice service is retried by itself: no alert for that
                try:
                    from . import alerts

                    alerts.failed(self.cfg, f"#{vid} {topic or fmt}", str(exc))
                except Exception:
                    pass
            raise
        finally:
            mk.stop()
            self._mk = None
            log.removeHandler(handler)
            handler.close()
            if folder and folder.exists() and not forget:
                shutil.copy2(job_log, folder / "log.txt")
            if forget:  # failed to finish twice: delete its tries (the topic is back in topics.txt)
                try:
                    self.forget_tries(forget, keep_making=vid)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Couldn't delete the failed tries: %s", exc)
            # A video that stopped keeps its work folder, so its next try continues where it left off
            # (cleanup_work deletes it after RESUME_DAYS).
            if succeeded and workdir and workdir.exists() and not self.cfg["output"].get("keep_work_files"):
                shutil.rmtree(workdir, ignore_errors=True)

    def videos_folder(self) -> Path | None:
        name = (self.cfg["output"].get("desktop_folder") or "").strip()
        if not name:
            return None
        return Path(name) if Path(name).is_absolute() else desktop_dir() / name

    @staticmethod
    def _export_base(row: dict) -> str:
        base = safe_filename(f"{(row.get('created_at') or '')[:10]} - {row.get('title') or 'video'}")
        return base + (" (long)" if row.get("format") == "long" else "")

    def export_video(self, vid: int, move: bool = False) -> Path | None:
        """Put a finished video (plus a .txt with its title, description and tags) in the easy-to-find
        Desktop folder, e.g. 'AutoTube Videos\\2026-11-11 - Title.mp4'. move=True keeps a single copy
        (the Desktop is synced to OneDrive, so duplicates of big videos add up fast)."""
        folder = self.videos_folder()
        row = history.get(vid)
        if not folder or not row or not row.get("video_path") or not Path(row["video_path"]).exists():
            return None
        folder.mkdir(parents=True, exist_ok=True)
        base = self._export_base(row)
        video = folder / f"{base}.mp4"
        if move and video.exists() and video.resolve() != Path(row["video_path"]).resolve():
            # A different video with the same title and date (e.g. a re-render): don't overwrite it.
            n = 2
            while (folder / f"{base} ({n}).mp4").exists():
                n += 1
            base = f"{base} ({n})"
            video = folder / f"{base}.mp4"
        if not video.exists():
            if move:
                shutil.move(row["video_path"], video)
                history.update(vid, video_path=str(video))
            else:
                shutil.copy2(row["video_path"], video)
        meta_path = Path(row["folder"]) / "metadata.json" if row.get("folder") else None
        text_path = folder / f"{base}.txt"
        if meta_path and meta_path.exists() and not text_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            post = compose_post(meta.get("post_text") or "", meta.get("post_hashtags") or [], row.get("format"),
                                row.get("youtube_id"))
            text_path.write_text(_export_text(meta, post), encoding="utf-8")
        src = Path(row["folder"]) if row.get("folder") else None
        if src and (src / "thumbnail_b.jpg").exists():  # a long video with covers to test
            for letter, name in (("A", "thumbnail.jpg"), ("B", "thumbnail_b.jpg"), ("C", "thumbnail_c.jpg")):
                target = folder / f"{base} (thumbnail {letter}).jpg"
                if (src / name).exists() and not target.exists():
                    shutil.copy2(src / name, target)
        picture = Path(row["folder"]) / "post.jpg" if row.get("folder") else None
        if picture and picture.exists() and not (folder / f"{base} (post picture).jpg").exists():
            shutil.copy2(picture, folder / f"{base} (post picture).jpg")
        return video

    def post_reels(self) -> int:
        """instagram: post the Shorts that went public on YouTube to Instagram as Reels (needs the token)."""
        from . import instagram

        return len(instagram.post_due(self.cfg))

    def cleanup_old_videos(self) -> int:
        """Delete the local video files of videos that have been safely on YouTube for a few days
        (output.delete_uploaded_after_days). Titles/descriptions and thumbnails are kept."""
        days = int(self.cfg["output"].get("delete_uploaded_after_days") or 0)
        if days <= 0:
            return 0
        cutoff = dt.datetime.now() - dt.timedelta(days=days)
        desktop = self.videos_folder()
        removed = 0
        for row in history.recent(1000):
            if row.get("status") != "uploaded" or not row.get("youtube_id"):
                continue
            try:
                if dt.datetime.fromisoformat(row["created_at"]) > cutoff:
                    continue
            except (TypeError, ValueError):
                continue
            candidates = [row.get("video_path")]
            if row.get("folder"):
                candidates.append(str(Path(row["folder"]) / "video.mp4"))
            if desktop:
                candidates.append(str(desktop / f"{self._export_base(row)}.mp4"))
            for p in {c for c in candidates if c}:
                try:
                    if Path(p).is_file():
                        Path(p).unlink()
                        removed += 1
                except OSError as exc:
                    log.warning("Couldn't delete %s: %s", p, exc)
            if row.get("video_path"):
                history.update(row["id"], video_path="")
        if removed:
            log.info("Freed space: deleted %d local video file(s) already on YouTube for %d+ days.", removed, days)
        return removed

    # ---------------------------------------------------------------- continuing stopped videos

    @staticmethod
    def _stopped_try(fmt: str, line: str, vid: int) -> dict | None:
        """The newest try of this same video (same topics.txt line and format) that stopped before the end
        in the last RESUME_DAYS days, with its saved script. None if there is none, or if the topic may be
        why it failed (then a fresh script is better than repeating the same one)."""
        cutoff = (dt.datetime.now() - dt.timedelta(days=RESUME_DAYS)).isoformat(timespec="seconds")
        for row in history.recent(300):
            if (row["id"] == vid or row.get("status") != "failed" or row.get("format") != fmt
                    or row.get("topic_line") != line or (row.get("created_at") or "") < cutoff
                    or "Continued as #" in (row.get("error") or "")):
                continue
            if blames_topic(row.get("error")) or not row.get("folder"):
                return None
            try:
                saved = json.loads((Path(row["folder"]) / "script.json").read_text(encoding="utf-8"))
                VideoScript(**saved["script"])
            except Exception:
                return None
            return {**row, "saved": saved}
        return None

    @staticmethod
    def _plan_key(script: VideoScript, narration: Narration, width: int, height: int) -> str:
        """Fingerprint of what the footage plan depends on: the script, the voiceover's timing and the size.
        (The channel post's text doesn't change the footage, so it's left out.)"""
        data = json.dumps([script.model_dump(exclude={"post_text"}), round(narration.duration, 3),
                           [[round(a, 3), round(b, 3)] for a, b in narration.scene_spans], width, height],
                          sort_keys=True, default=str)
        return hashlib.sha1(data.encode("utf-8")).hexdigest()

    @staticmethod
    def _save_plan(workdir: Path, key: str, seed: int, shots: list[Shot], footage: dict,
                   thumb_pick: int | None) -> None:
        plan = {"key": key, "seed": seed, "thumb_pick": thumb_pick, "footage": footage,
                "shots": [{"start": s.start, "end": s.end, "frames": s.frames, "queries": s.queries,
                           "scene": s.scene, "fallback": s.fallback, "offset": s.offset, "punch": s.punch,
                           "clip": _clip_dict(s.clip)}
                          for s in shots]}
        try:
            (workdir / "plan.json").write_text(json.dumps(plan, default=str), encoding="utf-8")
        except (OSError, TypeError, ValueError) as exc:
            log.warning("Couldn't save the footage plan (a stopped try would search footage again): %s", exc)

    @staticmethod
    def _load_plan(workdir: Path, key: str) -> tuple[list[Shot], dict, int | None, int] | None:
        """The footage plan of a stopped try, if it was made for this exact script and voiceover and its
        downloaded clips are still there. Returns (shots, footage summary, thumbnail shot, seed)."""
        try:
            plan = json.loads((workdir / "plan.json").read_text(encoding="utf-8"))
            if plan.get("key") != key:
                return None
            shots = []
            for s in plan["shots"]:
                clip = _clip_from(s.get("clip"))
                if clip and isinstance(clip.path, Path) and not clip.path.exists():
                    return None  # its footage was cleared from the cache since: search again
                shots.append(Shot(s["start"], s["end"], s["frames"], list(s["queries"]), s["scene"], clip,
                                  list(s.get("fallback") or []), s.get("offset"), bool(s.get("punch"))))
            return shots, plan.get("footage") or {"score": 0.0}, plan.get("thumb_pick"), int(plan["seed"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def cleanup_work(days: float = RESUME_DAYS) -> int:
        """Delete the work folders of videos that stopped more than `days` days ago (kept until then, so
        their next try can continue where they left off)."""
        root = data_home() / "work"
        if not root.is_dir():
            return 0
        cutoff = time.time() - days * 86400
        removed = 0
        for folder in root.iterdir():
            try:
                newest = max([folder.stat().st_mtime] + [p.stat().st_mtime for p in folder.rglob("*")])
            except (OSError, ValueError):
                continue
            if folder.is_dir() and newest < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        if removed:
            log.info("Freed space: deleted %d work folder(s) of videos that stopped %g+ days ago.", removed, days)
        return removed

    def mark_interrupted(self, hours: float = 3.0) -> int:
        """A video still "running" after the program making it is gone (or hours after it started) was cut
        off: the app or autopilot was closed, the PC shut down or signed out, or it got stuck. Mark it
        failed so the library tells the truth, and give its topic back to topics.txt (its next try then
        continues where it stopped)."""
        cutoff = (dt.datetime.now() - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
        stale = [r for r in history.recent(200) if r.get("status") == "running"
                 and ((r.get("pid") and not _alive(int(r["pid"]))) or (r.get("created_at") or "") < cutoff)]
        for row in stale:
            history.update(row["id"], status="failed", error=CUT_OFF)
            if row.get("topic_line"):
                if self._give_back(row["id"], row["topic_line"], CUT_OFF) in ("requeued", "dropped"):
                    self.forget_tries([*self.failed_tries(row["id"], row["topic_line"]),
                                       history.get(row["id"]) or row], keep_making=row["id"])
        if stale:
            log.info("Marked %d video(s) that were cut off as failed: %s", len(stale),
                     ", ".join(f"#{r['id']}" for r in stale))
        return len(stale)

    def housekeeping(self) -> dict:
        """Blender's cache and stray frames, old logs, and the cache size cap (housekeeping.py)."""
        from . import housekeeping

        return housekeeping.run(self.cfg)

    def maintenance(self) -> None:
        """Run before scheduled jobs: tidy up cut-off videos, catch up on failed uploads, free disk space."""
        for task in (self.mark_interrupted, self.retry_failed_uploads, self.schedule_drafts, self.post_first_comments,
                     self.fill_playlists, insights.learn_openings, self.post_reels, self.cleanup_old_videos,
                     self.cleanup_work, prune_cache, self.housekeeping, transfer.backup):
            try:
                task()
            except Exception as exc:
                log.warning("%s skipped: %s", task.__name__, exc)
        try:  # breaking news queued next, sequels to hit Shorts, comment reply drafts (growth.py)
            from . import growth

            growth.before_video(self.cfg)
        except Exception as exc:
            log.warning("Growth checks skipped: %s", exc)

    def fill_playlists(self, limit: int = 300, dry_run: bool = False) -> list[tuple[str, str]]:
        """growth.playlists: every uploaded video goes into a public playlist named after its content pillar (made
        the first time), so the channel page reads as a few clear series, which turns visitors into subscribers.
        Each video is added once (remembered in its metadata.json). Returns (video id, playlist title) pairs."""
        gcfg = self.cfg.get("growth") or {}
        if not dry_run and (not gcfg.get("playlists") or not uploader.can_manage()):
            return []
        pillars = {p["name"]: p for p in self.cfg["channel"].get("pillars") or []}
        done = []
        for row in history.recent(limit):
            pillar = pillars.get(row.get("pillar") or "")
            if row.get("status") != "uploaded" or not row.get("youtube_id") or not pillar or not row.get("folder"):
                continue
            meta_path = Path(row["folder"]) / "metadata.json"
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = None
            if meta is None or meta.get("playlist"):
                continue
            # the pillar's series playlist ("India's War Machines") for Shorts in a series, else the pillar's
            title = (meta.get("series") or "").rsplit(" #", 1)[0] or pillar.get("playlist_title") or pillar["name"]
            if not dry_run:
                try:
                    meta["playlist"] = uploader.add_to_playlist(row["youtube_id"], title,
                                                                pillar.get("playlist_description", ""))
                except Exception as exc:
                    if "videoNotFound" in str(exc) or "404" in str(exc):
                        meta["playlist"] = "gone"  # deleted on YouTube: don't try again
                    else:
                        raise
                meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
                log.info("Added #%d to the playlist %r", row["id"], title)
            done.append((row["youtube_id"], title))
        return done

    def approve(self, vid: int) -> str:
        """You watched a private draft that was held back ("Not scheduled": waiting for your approval, a fact-check
        doubt, weak footage, the offline voice) and it's fine: it gets the next free publish time, like any other
        video. Returns that time (RFC 3339 UTC), or "by-you" when you had already published or scheduled it."""
        row = history.get(vid) or {}
        if row.get("status") != "uploaded" or not row.get("youtube_id"):
            raise ValueError("Only a video that is already on YouTube as a private draft can be approved.")
        if row.get("publish_at"):
            return row["publish_at"]
        slot = self.short_publish_at(row.get("format") or "short")
        if not slot:
            raise ValueError("No publish times are set for this kind of video (upload.shorts_publish_times / "
                             "long_publish_times), so publish it yourself in YouTube Studio.")
        if uploader.schedule(row["youtube_id"], slot):
            history.update(vid, publish_at=slot, error=None)
            log.info("Approved #%d (%s): goes public at %s", vid, row.get("title"), slot)
            return slot
        history.update(vid, publish_at="by-you", error=None)  # already public or scheduled by you
        return "by-you"

    def schedule_drafts(self, days: int = 7) -> int:
        """Every AutoTube upload of the last `days` days that is still an unscheduled private draft (uploaded with the
        Upload button, or before scheduling covered its format) gets the next free publish slot. Drafts held back
        for weak footage stay drafts for the user to check. Returns how many were scheduled."""
        if not uploader.is_authorized() or not uploader.can_manage():
            return 0
        min_match = float(self.cfg["upload"].get("min_footage_match", 0.6))
        cutoff = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
        done = 0
        for row in history.recent(200):
            if (row.get("status") != "uploaded" or not row.get("youtube_id") or row.get("publish_at")
                    or row.get("format") not in ("short", "long") or (row.get("created_at") or "") < cutoff
                    or "Not scheduled" in (row.get("error") or "")):
                continue
            try:
                meta = json.loads((Path(row["folder"]) / "metadata.json").read_text(encoding="utf-8"))
                if float((meta.get("footage_match") or {}).get("score", 0)) < min_match:
                    continue
            except (OSError, TypeError, ValueError):
                continue
            slot = self.short_publish_at(row["format"])
            if slot and uploader.schedule(row["youtube_id"], slot):
                history.update(row["id"], publish_at=slot)
                log.info("Scheduled #%d (%s) to go public at %s", row["id"], row["title"], slot)
                done += 1
            elif slot:  # published or scheduled by the user already: remember, so it isn't asked again
                history.update(row["id"], publish_at="by-you")
        return done

    @staticmethod
    def first_comment_text(meta: dict) -> str | None:
        """The question the channel asks under its own video, to get viewers commenting: the channel post's closing
        question (written to invite comments), without links or hashtags."""
        if meta.get("end_question"):  # the question shown at the end of the Short
            return meta["end_question"]
        post = clean_post(meta.get("post_text") or "")
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", post) if s.strip()]
        questions = [s for s in sentences if s.endswith("?") and len(s.split()) >= 4]
        return questions[-1] if questions else None

    def post_first_comments(self, days: int = 10, dry_run: bool = False) -> list[tuple[str, str]]:
        """upload.first_comment: once one of AutoTube's videos is public, the channel posts its question as the
        first comment (YouTube's API can't pin it; pin it in the app if you like). Each video gets one, once."""
        if not dry_run and (not self.cfg["upload"].get("first_comment") or not uploader.can_manage()):
            return []
        cutoff = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
        todo = []
        for row in history.recent(200):
            if row.get("status") != "uploaded" or not row.get("youtube_id") or (row.get("created_at") or "") < cutoff:
                continue
            meta_path = Path(row["folder"]) / "metadata.json"
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            text = self.first_comment_text(meta)
            ask = (self.cfg.get("growth") or {}).get("ask_topics", True)
            if text and ask:  # viewers say what they want next: requests are collected in the Comments tab
                text += ("\n\n💡 What should we explain next? Comment a topic: we make the most-requested ones."
                         if isinstance(ask, bool) else f"\n\n{ask}")
            if text and not meta.get("first_comment"):
                todo.append((row, meta_path, meta, text))
        if not todo:
            return []
        live = uploader.public_ids([r["youtube_id"] for r, *_ in todo])
        done = []
        for row, meta_path, meta, text in todo:
            if row["youtube_id"] not in live:
                continue  # still private or scheduled: comment once it's out
            if not dry_run:
                meta["first_comment"] = uploader.post_comment(row["youtube_id"], text)
                meta["first_comment_text"] = text
                meta["first_comment_at"] = dt.datetime.now(dt.timezone.utc).isoformat()  # the Studio's pin reminder
                meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
                log.info("Asked viewers under #%d: %s", row["id"], text)
            done.append((row["youtube_id"], text))
        return done

    def retry_failed_uploads(self) -> int:
        """Upload videos whose automatic upload failed earlier (for example while the YouTube login
        was expired). Returns how many went up."""
        if not self.cfg["upload"].get("enabled") or not uploader.is_authorized():
            return 0
        done = 0
        for row in history.pending_uploads():
            twin = self.already_uploaded(row["id"])
            if twin:
                history.update(row["id"], error=self._twin_note(twin))
                continue
            publish_at = None
            if row.get("format") in ("short", "long"):  # scheduled for the viewers' busiest time, if footage is good
                try:
                    meta = json.loads((Path(row["folder"]) / "metadata.json").read_text(encoding="utf-8"))
                    score = float((meta.get("footage_match") or {}).get("score", 0))
                except (OSError, TypeError, ValueError):
                    score = 0.0
                if score >= float(self.cfg["upload"].get("min_footage_match", 0.6)):
                    publish_at = self.short_publish_at(row["format"])
            try:
                self.upload_existing(row["id"], publish_at=publish_at)
                done += 1
            except Exception as exc:
                history.update(row["id"], error=f"Upload failed: {exc}"[:2000])
                log.warning("Retrying the upload of video %d failed: %s", row["id"], exc)
                break  # likely the same problem for the rest (quota, login); try again next time
        if done:
            log.info("Uploaded %d video(s) that were waiting.", done)
        return done

    @staticmethod
    def already_uploaded(vid: int) -> dict | None:
        """An earlier video of the same format with the same title (or topic) that is already on YouTube.
        Automatic uploads skip such videos; the Upload button still works for a deliberate second copy."""
        row = history.get(vid) or {}

        def key(text: str | None) -> str:
            return re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()

        mine = {key(row.get("title")), key(row.get("topic"))} - {""}
        for other in history.recent(1000):
            if (other["id"] != vid and other.get("status") == "uploaded" and other.get("youtube_id")
                    and other.get("format") == row.get("format")
                    and mine & ({key(other.get("title")), key(other.get("topic"))} - {""})):
                return other
        return None

    @staticmethod
    def _twin_note(twin: dict) -> str:
        return (f"Not uploaded: the same video (#{twin['id']}) is already on YouTube: "
                f"https://youtu.be/{twin['youtube_id']}. Click Upload if you really want a second copy.")

    def upload_existing(self, vid: int, privacy: str | None = None, publish_at: str | None = None) -> str:
        row = history.get(vid)
        if not row or not row.get("video_path") or not Path(row["video_path"]).exists():
            raise RuntimeError(f"Video {vid} has no rendered file to upload.")
        folder = Path(row["folder"])
        meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        ucfg = self.cfg["upload"]
        self._step("Uploading to YouTube", 0.93)
        youtube_id = uploader.upload(
            Path(row["video_path"]), title=meta["title"], description=meta["description"], tags=meta["tags"],
            category_id=meta["category_id"], privacy=privacy or ucfg.get("privacy", "private"),
            made_for_kids=ucfg.get("made_for_kids", False), notify=ucfg.get("notify_subscribers", True),
            synthetic=ucfg.get("contains_synthetic_media", False), language=meta.get("language", "en"),
            publish_at=publish_at,
            thumbnail=Path(row["thumbnail_path"]) if row.get("format") == "long" and row.get("thumbnail_path") else None,
            on_progress=lambda p: self._report(f"Uploading {int(p * 100)}%", 0.93 + 0.07 * p),
        )
        history.update(vid, status="uploaded", youtube_id=youtube_id, publish_at=publish_at, error=None)
        try:  # into its topic's playlist straight away (growth.playlists)
            self.fill_playlists(limit=20)
        except Exception as exc:
            log.warning("Couldn't add the video to its playlist yet (the next run tries again): %s", exc)
        try:  # the channel post now gets the video's link
            self.write_post(vid, desktop=True)
        except Exception as exc:
            log.warning("Couldn't add the link to the channel post: %s", exc)
        return youtube_id

    def _fresh_photo(self, shots: list[Shot], scored: list, pick: int) -> int:
        """The shot for the cover, avoiding photos used on the last covers: the first choice if its photo is new,
        else the best-matching other shot whose photo is new and that shows the subject at least half as well."""
        used = set(variety.recent("thumb_photo"))
        if shots[pick].clip and shots[pick].clip.key not in used:
            return pick
        best = max(scored)[0]
        for score, _, i in sorted(scored, reverse=True):
            if i != pick and shots[i].clip and shots[i].clip.key not in used and score >= best / 2:
                log.info("Thumbnail: that photo was on a recent cover; using shot %d instead", i)
                return i
        return pick

    @staticmethod
    def _save_packaging(folder: Path, script: VideoScript) -> None:
        """Add the cover's kind to script.json's packaging, so the channel's results can show which kind works."""
        path = folder / "script.json"
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved.setdefault("script", {})["packaging"] = dict(script.packaging)
            path.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError) as exc:
            log.debug("Couldn't note the packaging in script.json: %s", exc)

    def _thumbnail_variants(self, script: VideoScript, shots: list[Shot], workdir: Path, folder: Path, pick: int,
                            scored: list, font, accent: str, size: tuple[int, int],
                            layout: str | None = None) -> list[Path]:
        """Thumbnails B and C for a long video: the other cover texts, each on another strong shot (and, with
        `layout`, in other layouts than the main cover's), so the user can run YouTube Studio's "Test & compare"
        (YouTube shows each to some viewers and keeps the best). A bonus: never fails the video."""
        texts = [t for t in script.thumbnail_text_options if t.strip() and t.strip() != script.thumbnail_text][:2]
        others = [i for _, _, i in sorted(scored, reverse=True) if i != pick and shots[i].clip]
        looks = [name for name in LAYOUTS if name != layout] if layout else ["highlight", "highlight"]
        made = []
        for k, text in enumerate(texts):
            try:
                i = others[k] if k < len(others) else pick
                frame = grab_frame(workdir / "shots" / f"shot_{i:04d}.mp4", shots[i].frames / FPS / 2,
                                   workdir / f"frame_{'bc'[k]}.jpg", *size)
                made.append(make_thumbnail(frame, text, folder / f"thumbnail_{'bc'[k]}.jpg", font_path=font,
                                           accent=accent, size=size, layout=looks[k % len(looks)]))
            except Exception as exc:
                log.warning("Couldn't make thumbnail %s: %s", "BC"[k], exc)
        if made:
            log.info("Extra thumbnails for Test & compare: %s", ", ".join(p.name for p in made))
        return made

    def _make_pictures(self, script: VideoScript, shots: list[Shot], workdir: Path, folder: Path, fmt: str,
                       thumb_pick: int | None) -> Path:
        """The thumbnail and the channel post's square picture, from the shot that best shows the subject."""
        # Thumbnail frame: the clip that best shows what the title is about (earliest on ties).
        about = f"{script.title} {' '.join(script.scenes[0].visual_queries)}"
        scored = [(subject_score(about, s.clip), -i, i) for i, s in enumerate(shots) if s.clip]
        pick = max(scored)[2] if scored else 0
        if thumb_pick is not None and 0 <= thumb_pick < len(shots) and shots[thumb_pick].clip:
            pick = thumb_pick  # the AI's choice after looking at the frames
        # Layout, colour and photo change from cover to cover (channel check, 7 Dec 2026: all 20 covers shared one
        # layout, and one circuit-board photo was on two of them). thumbnail.vary: false keeps the old fixed look.
        tcfg = self.cfg["thumbnail"]
        vary = bool(tcfg.get("vary", True))
        if vary and scored:
            pick = self._fresh_photo(shots, scored, pick)
        layout = variety.pick("thumb_layout", {name: 1.0 for name in LAYOUTS}, avoid=2) if vary else "highlight"
        kind, text = "plain", fewer_words(script.thumbnail_text)
        if vary:  # the kinds of cover from "Top 100 Thumbnails" (THUMB_KINDS); the ones that get more views come up more
            from .insights import packaging_weights
            kind = variety.pick("thumb_kind", packaging_weights("thumb_kind", THUMB_KINDS), avoid=1)
            kind, text, kind_layout = cover_for_kind(kind, script)
            layout = kind_layout or layout
            script.packaging["thumb_kind"] = kind
        if vary and shots[pick].clip:
            variety.remember("thumb_photo", shots[pick].clip.key)
        thumb_size = (1280, 720) if fmt == "long" else (1080, 1920)
        shot_file, at = workdir / "shots" / f"shot_{pick:04d}.mp4", shots[pick].frames / FPS / 2
        font = self._caption_font("thumbnail")
        clip = shots[pick].clip
        # A photo is sharper as itself than as a frame of its moving shot: use it when it fits the cover's shape.
        photo = clip.path if clip and clip.kind == "image" and clip.path and Path(clip.path).exists() else None
        still = getattr(self, "_blender_still", None)
        if still and clip and clip.kind == "anim":  # a 3D Short: its cover is a full-quality render of the scene
            try:
                log.info("Rendering the thumbnail in 3D (Blender)")
                photo = still(pick, thumb_size, workdir / "thumb_3d.png")
            except Exception as exc:  # a frame of the video does too
                log.warning("Couldn't render the 3D thumbnail, using a frame of the video: %s", exc)
        fits = photo and (clip.width >= clip.height) == (fmt == "long")
        frame = photo if fits else grab_frame(shot_file, at, workdir / "frame.jpg", *thumb_size)
        # an accent from across the colour wheel from the picture's own colour (yellow on a blue sky), as the
        # checklist in "Top 100 Thumbnails" asks; still never the same as the last two covers
        accent = (variety.pick("thumb_accent", contrast_accents(frame), avoid=2) if vary
                  else tcfg.get("accent_color", "#FFD400"))
        log.info("Thumbnail: %s cover, %s layout, accent %s, text %r", kind, layout, accent, text)
        sides = self._versus_pictures(script, shots, workdir, thumb_size)
        thumb = None
        if sides:  # "X vs Y": a split-screen cover, one side each (thumbnails B and C stay single-picture)
            try:
                thumb = make_versus_thumbnail(*sides[1], sides[0], folder / "thumbnail.jpg", font_path=font,
                                              accent=accent, winner=script.versus_winner, size=thumb_size)
                log.info("Split-screen thumbnail: %s vs %s%s", *sides[0],
                         f" (tick on the {script.versus_winner})" if script.versus_winner else "")
            except Exception as exc:
                log.warning("Couldn't make the split-screen thumbnail, using a single picture: %s", exc)
                sides = None
        if thumb is None:
            thumb = make_thumbnail(frame, text, folder / "thumbnail.jpg", font_path=font,
                                   accent=accent, size=thumb_size, layout=layout)
            for most in (3, 2):  # the 18% rule: text that can't be read in the phone feed is made shorter
                if readable_at_18() or len(text.split()) <= most:
                    break
                text = fewer_words(text, most)
                log.info("Thumbnail text too small to read at 18%% size; shorter: %r", text)
                thumb = make_thumbnail(frame, text, folder / "thumbnail.jpg", font_path=font,
                                       accent=accent, size=thumb_size, layout=layout)
        self._save_packaging(folder, script)
        if fmt == "long":
            self._thumbnail_variants(script, shots, workdir, folder, pick, scored, font, accent, thumb_size,
                                     layout if vary else None)
        try:  # a square picture for the channel post, from the same clean shot (no captions on it)
            if sides:
                make_versus_thumbnail(*sides[1], sides[0], folder / "post.jpg", font_path=font, accent=accent,
                                      winner=script.versus_winner, size=(1080, 1080))
            else:
                post_frame = photo or grab_frame(shot_file, at, workdir / "post_frame.jpg", 1080, 1080)
                make_thumbnail(post_frame, text, folder / "post.jpg", font_path=font, accent=accent,
                               size=(1080, 1080), layout=layout)
        except Exception as exc:  # the post is a bonus: never let it fail the video
            log.warning("Couldn't make the channel post picture: %s", exc)
        return thumb

    def _versus_pictures(self, script: VideoScript, shots: list[Shot], workdir: Path,
                         size: tuple[int, int]) -> tuple[tuple[str, str], tuple[Path, Path]] | None:
        """For an "X vs Y" title: the names and one picture of each (a different shot for each side), or None
        when it isn't a comparison, it's turned off, or either side has no shot that shows it."""
        names = versus_names(script.title)
        if not names or not self.cfg["thumbnail"].get("versus_split", True):
            return None

        def shows(name: str, i: int) -> int:
            """How surely shot i shows `name`: 3 its clip names it exactly, 2 its scene is about it, 1 some words
            match, 0 not at all. Photos rank a little higher (sharper than a frame of a moving shot)."""
            s = shots[i]
            subject = re.sub(r"[^a-z0-9]", "", (script.scenes[s.scene].subject if s.scene < len(script.scenes)
                                                 else "").lower())
            need = exact_tokens(name)
            if shows_exact(name, s.clip):
                return 3
            if need and all(t in subject for t in need):
                return 2
            return 1 if subject_score(name, s.clip) > 0 else 0

        used: set[int] = set()
        pictures = []
        for k, name in enumerate(names):
            ranked = sorted(((shows(name, i), s.clip.kind == "image", -i, i) for i, s in enumerate(shots)
                             if s.clip and i not in used), reverse=True)
            if not ranked or ranked[0][0] == 0:
                log.info("No shot clearly shows %s: using the normal thumbnail", name)
                return None
            i = ranked[0][3]
            used.add(i)
            clip = shots[i].clip
            if clip.kind == "image" and clip.path and Path(clip.path).exists():
                pictures.append(Path(clip.path))
                continue
            pic = grab_frame(workdir / "shots" / f"shot_{i:04d}.mp4", shots[i].frames / FPS / 2,
                             workdir / f"versus_{k}.jpg", *size)
            if not pic:
                return None
            pictures.append(pic)
        return names, (pictures[0], pictures[1])

    # ------------------------------------------------------------ publishing Shorts at the audience's peak

    def reschedule_waiting(self, fmt: str = "short", dry_run: bool = False,
                           catch_up: bool = False) -> list[tuple[int, str, str]]:
        """Move videos waiting to go public (private, scheduled in the future) to the earliest free times of the
        current publish times, oldest first, never later than they were. Used after adding publish times, so a
        backlog clears sooner. catch_up also uses upload.*_catch_up_times. Returns (library id, old time, new
        time) for each video moved."""
        def when(row):
            try:
                return dt.datetime.fromisoformat(str(row.get("publish_at")).replace("Z", "+00:00"))
            except ValueError:
                return None

        soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20)
        waiting = sorted((r for r in history.recent(500) if r.get("format") == fmt and r.get("status") == "uploaded"
                          and r.get("youtube_id") and when(r) and when(r) > soon), key=when)
        slots = self._publish_slots(fmt, catch_up)  # oldest first
        kept: set[dt.datetime] = set()  # times of waiting videos that keep their time
        i, moved = 0, []
        for row in waiting:
            old = when(row).astimezone().replace(second=0, microsecond=0)
            while i < len(slots) and slots[i] in kept:
                i += 1
            if i >= len(slots) or slots[i] >= old:
                kept.add(old)  # already as early as it can be
                continue
            slot, i = slots[i], i + 1
            new = slot.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if dry_run or uploader.reschedule(row["youtube_id"], new):
                moved.append((row["id"], row["publish_at"], new))
                if not dry_run:
                    history.update(row["id"], publish_at=new)
        return moved

    def spread_waiting(self, fmt: str = "short", dry_run: bool = False) -> list[tuple[int, str, str]]:
        """Put the videos waiting to go public one per publish time, oldest first, from the next publish time on:
        after cutting publish times, so a backlog goes out at the new pace. Unlike reschedule_waiting this can move
        a video later. Videos going public in the next 20 minutes stay as they are. Returns (library id, old time,
        new time) for each video moved."""
        def when(row):
            try:
                return dt.datetime.fromisoformat(str(row.get("publish_at")).replace("Z", "+00:00"))
            except ValueError:
                return None

        soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20)
        waiting = sorted((r for r in history.recent(500) if r.get("format") == fmt and r.get("status") == "uploaded"
                          and r.get("youtube_id") and when(r) and when(r).tzinfo and when(r) > soon), key=when)
        moved = []
        for row, slot in zip(waiting, self._publish_slots(fmt)):
            if slot == when(row).astimezone().replace(second=0, microsecond=0):
                continue
            new = slot.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if dry_run or uploader.reschedule(row["youtube_id"], new):
                moved.append((row["id"], row["publish_at"], new))
                if not dry_run:
                    history.update(row["id"], publish_at=new)
        return moved

    def _publish_times(self, fmt: str, catch_up: bool = False) -> dict[int, set[tuple[int, int]]]:
        """The publish times as {weekday (0 = Monday): {(hour, minute), ...}}. With catch_up, the extra times of
        upload.*_catch_up_times are added (see short_publish_at)."""
        key = "shorts_publish_times" if fmt == "short" else "long_publish_times"
        days_of = {d: i for i, d in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}
        by_day: dict[int, set[tuple[int, int]]] = {i: set() for i in range(7)}
        times = list(self.cfg["upload"].get(key) or [])
        if catch_up:
            times += list(self.cfg["upload"].get(self._catch_up_key(fmt)) or [])
        for t in times:
            m = re.fullmatch(r"\s*(?:([a-z,\s]+?)\s+)?(\d{1,2}):(\d{2})\s*", str(t).lower())
            if not m or int(m.group(2)) > 23 or int(m.group(3)) > 59:
                continue
            days = [days_of[d[:3]] for d in re.split(r"[,\s]+", m.group(1) or "") if d[:3] in days_of] \
                if m.group(1) else list(range(7))
            for d in days:
                by_day[d].add((int(m.group(2)), int(m.group(3))))
        return by_day

    @staticmethod
    def _catch_up_key(fmt: str) -> str:
        return "shorts_catch_up_times" if fmt == "short" else "long_catch_up_times"

    def _publish_slots(self, fmt: str, catch_up: bool = False) -> list[dt.datetime]:
        """Every time from the publish times in the next 30 days, from 20 minutes from now, oldest first (local)."""
        by_day = self._publish_times(fmt, catch_up)
        now = dt.datetime.now().astimezone()
        out = []
        for day in range(30):
            date = now + dt.timedelta(days=day)
            for h, m in sorted(by_day[date.weekday()]):
                when = date.replace(hour=h, minute=m, second=0, microsecond=0)
                if when >= now + dt.timedelta(minutes=20):
                    out.append(when)
        return out

    def short_publish_at(self, fmt: str = "short") -> str | None:
        """The next free time from upload.shorts_publish_times (or long_publish_times for long videos), as RFC 3339
        UTC for YouTube's scheduled publishing. Entries are local times: "HH:MM" (every day) or "tue 11:30" /
        "sat,sun 10:00" (only on those weekdays). None = upload as a draft, as before.
        A day is full once as many videos go public on it as it has publish times (a video moved to an odd time
        by hand still counts), so one time a day means one video a day."""
        taken = set()
        for row in history.recent(300):
            if row.get("format") == fmt and row.get("publish_at") and row.get("status") == "uploaded":
                try:
                    taken.add(dt.datetime.fromisoformat(row["publish_at"].replace("Z", "+00:00"))
                              .astimezone().replace(second=0, microsecond=0))
                except ValueError:
                    pass
        on_day = Counter(t.date() for t in taken)

        def first_free(catch_up: bool) -> dt.datetime | None:
            per_day = self._publish_times(fmt, catch_up)
            for when in self._publish_slots(fmt, catch_up):
                if when not in taken and on_day[when.date()] < len(per_day[when.weekday()]):
                    return when
            return None

        best = first_free(False)
        # Behind (the next free normal time is more than a day away): the catch-up times count too, so a backlog
        # goes out faster and the extra times stop by themselves once it has cleared (user, 9 Dec 2026).
        if self.cfg["upload"].get(self._catch_up_key(fmt)) and (
                best is None or best - dt.datetime.now().astimezone() > dt.timedelta(days=CATCH_UP_BEHIND_DAYS)):
            sooner = first_free(True)
            if sooner and (best is None or sooner < best):
                best = sooner
        return best.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if best else None

    @staticmethod
    def waiting_to_publish(fmt: str = "short") -> int:
        """How many videos are on YouTube, scheduled to go public later (not counting ones held back for you)."""
        now = dt.datetime.now(dt.timezone.utc)
        count = 0
        for row in history.recent(500):
            if row.get("format") != fmt or row.get("status") != "uploaded" or not row.get("youtube_id"):
                continue
            try:
                when = dt.datetime.fromisoformat(str(row.get("publish_at")).replace("Z", "+00:00"))
            except ValueError:
                continue  # a draft, or "by-you"
            if when.tzinfo and when > now:
                count += 1
        return count

    # ------------------------------------------------------------ channel post (YouTube's Posts tab)

    def write_post(self, vid: int, desktop: bool = False) -> str | None:
        """The video's ready-to-paste channel post: saved as post.txt in its folder (and, with desktop=True, in
        its .txt in the Desktop videos folder), with the video's link once it is on YouTube. YouTube doesn't
        let apps publish posts, so the user pastes it. Returns the text, or None if the video has no post."""
        row = history.get(vid)
        folder = Path(row["folder"]) if row and row.get("folder") else None
        meta_path = folder / "metadata.json" if folder else None
        if not meta_path or not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = compose_post(meta.get("post_text") or "", meta.get("post_hashtags") or [], row.get("format"),
                            row.get("youtube_id"))
        if not text:
            return None
        (folder / "post.txt").write_text(text, encoding="utf-8")
        if desktop:
            target = self._desktop_text(row)
            if target:
                target.write_text(_export_text(meta, text), encoding="utf-8")
        return text

    def _desktop_text(self, row: dict) -> Path | None:
        """The .txt next to the video in the Desktop videos folder (named like the video, even a "(2)" copy)."""
        desk = self.videos_folder()
        if not desk:
            return None
        video = Path(row["video_path"]) if row.get("video_path") else None
        base = video.stem if video and video.parent.resolve() == desk.resolve() else self._export_base(row)
        path = desk / f"{base}.txt"
        return path if path.exists() else None

    def desktop_post_picture(self, row: dict) -> Path | None:
        """The post picture's copy in the Desktop videos folder ("<video name> (post picture).jpg")."""
        text = self._desktop_text(row)
        picture = text.with_name(f"{text.stem} (post picture).jpg") if text else None
        return picture if picture and picture.exists() else None
