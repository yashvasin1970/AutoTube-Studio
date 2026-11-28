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
                  "thumbnail_last_frame": True},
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
                  "restart_on_update": True},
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


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    load_dotenv(ROOT / ".env", override=False)
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    user: dict[str, Any] = {}
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as fh:
            user = yaml.safe_load(fh) or {}
    cfg = _merge(DEFAULTS, user)
    if not cfg["channel"].get("pillars"):
        cfg["channel"]["pillars"] = DEFAULTS["channel"]["pillars"]
    return cfg


def resolve(path_str: str) -> Path:
    """Resolve a config path relative to the project folder."""
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p
