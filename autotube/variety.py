"""Keeping each video from looking like the last ones.

A channel check on 7 Dec 2026 rated the channel "looks mass produced" (risk 69 of 100): all 20 thumbnails shared one
layout, 22 of 30 titles opened with Why or How, and every script and opening followed one skeleton. So the
thumbnail layout and colour, the title's form, the opening and the story's shape are now picked per video, never the
same as the last one or two. The recent picks are kept in <data home>/variety.json."""
from __future__ import annotations

import json
import random
import threading

from .utils import data_home, log

KEEP = 20  # picks remembered per kind
_LOCK = threading.Lock()


def _path():
    return data_home() / "variety.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def recent(kind: str) -> list[str]:
    """This kind's picks, newest last."""
    with _LOCK:
        return [str(v) for v in _load().get(kind, [])]


def remember(kind: str, value: str) -> None:
    with _LOCK:
        data = _load()
        data[kind] = ([str(v) for v in data.get(kind, [])] + [str(value)])[-KEEP:]
        try:
            _path().write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError as exc:
            log.debug("Couldn't save the variety picks: %s", exc)


def pick(kind: str, choices: dict[str, float], avoid: int = 1, rng: random.Random | None = None,
         keep: bool = True) -> str:
    """A weighted random choice that isn't one of this kind's last `avoid` picks (when another is left), remembered
    for next time unless keep=False."""
    rng = rng or random.Random()
    last = recent(kind)[-avoid:] if avoid > 0 else []
    options = {k: w for k, w in choices.items() if w > 0 and k not in last} or \
        {k: w for k, w in choices.items() if w > 0}
    names = list(options)
    choice = rng.choices(names, weights=[options[n] for n in names])[0]
    if keep:
        remember(kind, choice)
    return choice
