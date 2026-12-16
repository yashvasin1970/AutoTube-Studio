"""Loads config.yaml (merged over safe defaults) and .env."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from .utils import ROOT

DEFAULTS: dict[str, Any] = {
    "channel": {
        "name": "My Channel",
        "language": "en",
        "language_name": "English",
        "audience": "curious people who like learning something new",
        "tone": "energetic, clear and conversational",
        "pillars": [
            {"name": "Facts & explainers",
             "description": "Surprising, verifiable facts explained simply.",
             "category_id": 27,
             "fallback_visuals": ["nature landscape", "space stars"]},
        ],
        # Brand sayings (16 Dec 2026, Codie Sanchez: "words that identify them, like a sports team"): one of these
        # closes the description of about one video in sayings_every, never the same one twice in a row. A line
        # repeated on every video reads as mass produced (channel check, 7 Dec 2026), so they rotate. [] = off.
        "sayings": ["Look up. Then look closer.", "Every machine has a story.", "Stay curious, Horizon Crew."],
        "sayings_every": 3,
        # Outro lines (16 Dec 2026, user's pick): one is spoken as the last line of about one video in
        # outro_every (0 turns them off), never the same one twice in a row. A line with "you know why" is used
        # only after a "Why..." title. A Short with an outro ends on its payoff instead of looping back.
        # A line can be {"text": ..., "pillars": [...]} to be used only in those topic areas.
        "outros": [{"text": "The universe isn't done surprising us. Neither are we.",
                    "pillars": ["Space & ISRO Missions"]},
                   "Keep looking up.", "Somewhere out there, the next answer is waiting.",
                   "That's one more secret the sky gave up.", "The horizon is just where the next question starts.",
                   "Now you know why. Next time, we find out how."],
        "outro_every": 3,
        # What the channel calls its viewers (16 Dec 2026, the user's pick): used now and then in the channel's
        # posts, polls, comment replies and milestone posts, never in the videos themselves. "" = none.
        "viewer_name": "Horizon Crew",
    },
    "llm": {"provider": "claude", "research": True,
            "gemini_model": "gemini-3.6-flash", "gemini_fallback_models": ["gemini-3.5-flash-lite", "gemini-3.8-flash"],
            "gemini_thinking": "medium",
            "model": "claude-opus-5-5", "effort": "high", "fallbacks": "default", "max_searches": 5},
    "voice": {"provider": "edge", "name": "en-US-AndrewMultilingualNeural",
              "rate_short": "+10%", "rate_long": "+3%", "pitch": "+0Hz", "expressive": True},
    "formats": {
        "short": {"width": 1080, "height": 1920, "target_seconds": 50, "shot_seconds": 2.8,
                  "captions": "word_pop", "words_per_caption": 3, "uppercase_captions": True,
                  "thumbnail_last_frame": True,
                  # Shorts take turns at these lengths, so the weekly insights can compare them (16 Dec 2026: the
                  # channel's best Shorts ran 46-50 s). [] in config.yaml turns the test off.
                  "length_test": [35, 50]},
        "long": {"width": 1920, "height": 1080, "target_minutes": 8, "shot_seconds": 5.5,
                 "captions": "subtitles", "uppercase_captions": False},
    },
    "captions": {"font_file": "assets/fonts/Poppins-ExtraBold.ttf",
                 "highlight_color": "#FFE135", "text_color": "#FFFFFF"},
    "visuals": {"providers": ["nasa", "pixabay", "pexels"]},
    "music": {"enabled": True, "folder": "assets/music", "volume_db": -20},
    "thumbnail": {"font_file": "assets/fonts/Anton-Regular.ttf", "accent_color": "#FFD400", "versus_split": True},
    "posts": {"daily": True, "poll_time": "11:00", "video_time": "19:30"},
    "upload": {"enabled": False, "privacy": "private", "made_for_kids": False, "min_footage_match": 0.6,
               "notify_subscribers": True, "contains_synthetic_media": False, "shorts_publish_times": []},
    "autopilot": {"schedule": [{"time": "09:00", "format": "short"}],
                  "retry_failed_after_minutes": 20, "catch_up_hours": 24, "busy_retry_hours": 4,
                  "computers": {}, "other_computers": ["short", "long"], "computer_gone_days": 7,
                  "restart_on_update": True, "stuck_minutes": 45},
    "updates": {"from_github": True, "check_hours": 6, "repo": "yashvasin1970/AutoTube-Studio", "branch": "main"},
    "failed_videos": {"delete_after_failures": 2, "max_requeues": 2},
    # skycal.py: timely Shorts before sky events and round anniversaries, and the one-time starter topics
    "ideas": {"timely": True, "timely_gap_days": 3, "starter_topics": True},
    "youtube_skills": {"enabled": True, "humanize": True, "fix_titles": True, "fix_description": True},
    "output": {"keep_work_files": False, "desktop_folder": "AutoTube Videos", "delete_uploaded_after_days": 3},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _last_good() -> Path:
    from .utils import data_home

    return data_home() / "config.last_good.yaml"


def _read_settings(cfg_path: Path, last_good: bool) -> dict[str, Any]:
    """config.yaml's settings. Self-heal: if the file can't be read (a typo, or OneDrive caught it half-written),
    the last copy that could be read is used instead, so the autopilot keeps going; your file is left as it is.
    Each good read is kept as that copy (in the data folder, outside OneDrive)."""
    text = cfg_path.read_text(encoding="utf-8")
    try:
        user = yaml.safe_load(text) or {}
        if not isinstance(user, dict):
            raise yaml.YAMLError("config.yaml doesn't hold settings")
    except yaml.YAMLError as exc:
        backup = _last_good() if last_good else None
        if backup is None or not backup.exists() or user_self_heal_off(text):
            raise
        from .utils import log

        where = getattr(exc, "problem_mark", None)
        log.warning("config.yaml can't be read (%s%s); using the last copy that could be read until it's fixed",
                    str(getattr(exc, "problem", "") or exc).strip(), f", line {where.line + 1}" if where else "")
        return yaml.safe_load(backup.read_text(encoding="utf-8")) or {}
    if last_good:
        try:
            backup = _last_good()
            if not backup.exists() or backup.read_text(encoding="utf-8") != text:
                backup.parent.mkdir(parents=True, exist_ok=True)
                tmp = backup.with_name(backup.name + ".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(backup)
        except OSError:
            pass
    return user


def user_self_heal_off(text: str) -> bool:
    """A broken config.yaml can't be parsed, so look for the switch as plain text."""
    import re

    return bool(re.search(r"^self_heal:\s*(false|no|off)\b", text, re.IGNORECASE | re.MULTILINE))


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    load_dotenv(ROOT / ".env", override=False)
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    user: dict[str, Any] = {}
    if cfg_path.exists():
        user = _read_settings(cfg_path, last_good=path is None)
    cfg = _merge(DEFAULTS, user)
    if not cfg["channel"].get("pillars"):
        cfg["channel"]["pillars"] = DEFAULTS["channel"]["pillars"]
    return cfg


def resolve(path_str: str) -> Path:
    """Resolve a config path relative to the project folder."""
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p
