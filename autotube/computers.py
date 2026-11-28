"""Two (or more) computers sharing this folder through OneDrive, splitting the daily videos between them.

* Who makes what: autopilot.computers in config.yaml, by Windows computer name (e.g. YASHVASIN: [short]); any
  computer not listed makes autopilot.other_computers (e.g. [long]). No `computers` at all = every computer makes
  everything, as before.
* Talking: every computer running the autopilot writes a small note, shared/computers/<NAME>.json (who it is, what it
  makes, when it was last on, what it's making now, its latest videos). OneDrive syncs it, and the others read it:
  AutoTube Studio shows the other computer, and Shorts find their related long video even if the other PC made it.
* Until another computer has written a note (or if none has been seen for autopilot.computer_gone_days), this one
  makes everything, so no videos stop while the second PC isn't set up yet.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import threading
from pathlib import Path

from .utils import ROOT, log

SHARED = ROOT / "shared" / "computers"
NOTE_MINUTES = 5  # how often the autopilot refreshes this computer's note
FORMATS = ("short", "long")


def computer_name() -> str:
    return (os.environ.get("COMPUTERNAME") or socket.gethostname() or "PC").strip().upper()


def _configured(cfg: dict, name: str) -> list[str] | None:
    """The formats config.yaml gives this computer, or None when no split is set up."""
    ap = cfg.get("autopilot") or {}
    given = {str(k).strip().upper(): v for k, v in (ap.get("computers") or {}).items()}
    if not given:
        return None
    formats = given.get(name, ap.get("other_computers") or list(FORMATS))
    return [f for f in (formats or []) if f in FORMATS]


def others(now: dt.datetime | None = None) -> list[dict]:
    """The other computers' notes, most recently seen first (each with `minutes_ago`)."""
    now = now or dt.datetime.now().astimezone()
    me = computer_name()
    notes = []
    for path in SHARED.glob("*.json") if SHARED.exists() else []:
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
            if str(note.get("name", "")).upper() == me:
                continue
            seen = dt.datetime.fromisoformat(note["last_seen"])
            note["minutes_ago"] = max(0, round((now - seen).total_seconds() / 60))
            notes.append(note)
        except (OSError, ValueError, KeyError, TypeError):
            continue  # half-synced or old file: ignore it this time
    return sorted(notes, key=lambda n: n["minutes_ago"])


def active_others(cfg: dict) -> list[dict]:
    """Other computers seen within autopilot.computer_gone_days (0 = forever)."""
    gone_days = float((cfg.get("autopilot") or {}).get("computer_gone_days", 7) or 0)
    return [n for n in others() if gone_days <= 0 or n["minutes_ago"] < gone_days * 24 * 60]


def my_formats(cfg: dict) -> set[str]:
    """What this computer's autopilot makes right now."""
    mine = _configured(cfg, computer_name())
    if mine is None or not active_others(cfg):
        return set(FORMATS)  # no split, or no other computer yet: make everything
    return set(mine)


def my_schedule(cfg: dict) -> list[dict]:
    fm = my_formats(cfg)
    return [item for item in cfg["autopilot"]["schedule"] if item.get("format", "short") in fm]


def write_note(cfg: dict) -> None:
    """This computer's note for the others (written to a temp file first, so OneDrive never syncs half a file)."""
    from . import history

    rows = history.recent(60)
    running = next((r for r in rows if r.get("status") == "running"), None)
    note = {
        "name": computer_name(),
        "makes": sorted(_configured(cfg, computer_name()) or FORMATS),
        "making_now": sorted(my_formats(cfg)),
        "last_seen": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "job": {"title": running.get("title") or running.get("topic"), "format": running.get("format"),
                "started": running.get("created_at")} if running else None,
        "videos": [{k: r.get(k) for k in ("created_at", "format", "status", "title", "topic", "pillar", "youtube_id",
                                          "publish_at")}
                   for r in rows if r.get("status") in ("rendered", "uploaded")][:30],
    }
    SHARED.mkdir(parents=True, exist_ok=True)
    target = SHARED / f"{computer_name()}.json"
    part = target.with_suffix(".part")
    part.write_text(json.dumps(note, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, target)


def keep_writing_notes(stop: threading.Event, load_cfg) -> threading.Thread:
    """While the autopilot runs (also during a long render), refresh this computer's note every few minutes."""
    def loop():
        while not stop.is_set():
            try:
                write_note(load_cfg())
            except Exception as exc:  # OneDrive busy, disk full...: try again next time
                log.debug("Couldn't write this computer's note: %s", exc)
            stop.wait(NOTE_MINUTES * 60)

    thread = threading.Thread(target=loop, daemon=True, name="computer-note")
    thread.start()
    return thread


def other_videos() -> list[dict]:
    """The other computers' latest videos (from their notes)."""
    return [{**v, "computer": n.get("name")} for n in others() for v in (n.get("videos") or [])]


def summary(cfg: dict) -> dict:
    """For AutoTube Studio: who makes what, and what the other computers are doing."""
    return {
        "me": computer_name(),
        "split": _configured(cfg, computer_name()) is not None,
        "makes": sorted(_configured(cfg, computer_name()) or FORMATS),
        "making_now": sorted(my_formats(cfg)),
        "others": [{"name": n.get("name"), "makes": n.get("makes"), "minutes_ago": n["minutes_ago"],
                    "job": n.get("job"), "latest": (n.get("videos") or [])[:3]} for n in others()],
    }
