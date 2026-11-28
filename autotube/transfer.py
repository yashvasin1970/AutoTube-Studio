"""Moving AutoTube to another computer.

The video history (history.db) lives outside OneDrive on purpose (a live database in a synced folder can get
corrupted), so it doesn't travel with the project folder. Instead a copy is kept in the project's "backup" folder,
refreshed by the autopilot, and "Install AutoTube.bat" restores it on a new PC."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

from .utils import ROOT, data_home, desktop_dir, log

BACKUP_DIR = ROOT / "backup"
EXTRA_FILES = ("autopilot_state.json", "channel_profile.json")  # the schedule's memory, the channel study
README = ("Copies of AutoTube's video history, kept up to date automatically, so 'Install AutoTube.bat' can bring\n"
          "it to another computer. Don't edit these files.\n")


def _mine() -> Path:
    """This computer's copy (backup\\<COMPUTER NAME>), so two computers sharing the folder never overwrite each other."""
    from .computers import computer_name

    return BACKUP_DIR / computer_name()


def backup() -> Path | None:
    """Copy the video history (a consistent copy, even while it's in use) into backup\\<COMPUTER NAME>\\. None if
    there's none yet."""
    home = data_home()
    db = home / "history.db"
    if not db.exists():
        return None
    folder = _mine()
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "history.db.part"
    src = sqlite3.connect(db, timeout=30)
    try:
        dst = sqlite3.connect(part)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    os.replace(part, folder / "history.db")
    for name in EXTRA_FILES:
        if (home / name).is_file():
            shutil.copy2(home / name, folder / name)
    (folder / "info.json").write_text(json.dumps({"root": str(ROOT), "desktop": str(desktop_dir())}),
                                      encoding="utf-8")
    (BACKUP_DIR / "README.txt").write_text(README, encoding="utf-8")
    for name in ("history.db", "info.json", *EXTRA_FILES):  # the first, one-computer layout (now per computer)
        (BACKUP_DIR / name).unlink(missing_ok=True)
    return folder / "history.db"


def _source() -> Path | None:
    """Which copy a new computer restores: its own (a reinstall), else the newest one, else the old layout
    (e.g. from AutoTube Setup.zip)."""
    if (_mine() / "history.db").is_file():
        return _mine()
    copies = sorted((p.parent for p in BACKUP_DIR.glob("*/history.db")), key=lambda d: (d / "history.db").stat().st_mtime)
    if copies:
        return copies[-1]
    return BACKUP_DIR if (BACKUP_DIR / "history.db").is_file() else None


def _rows(db: Path) -> int:
    try:
        con = sqlite3.connect(db)
        try:
            return int(con.execute("SELECT COUNT(*) FROM videos").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def restore() -> str:
    """On a new computer: bring the video history from backup\\, unless this PC already has one with videos in it.
    The old PC's folder paths are switched to this PC's. Returns "restored", "kept" or "none"."""
    home = data_home()
    target = home / "history.db"
    if target.exists() and _rows(target):
        return "kept"
    folder = _source() if BACKUP_DIR.exists() else None
    if folder is None:
        return "none"
    shutil.copy2(folder / "history.db", target)
    for name in EXTRA_FILES:
        if (folder / name).is_file() and not (home / name).exists():
            shutil.copy2(folder / name, home / name)
    try:
        info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    # Longest first: the project folder is inside the Desktop folder.
    swaps = [(old, str(new)) for old, new in ((info.get("root"), ROOT), (info.get("desktop"), desktop_dir()))
             if old and old != str(new)]
    con = sqlite3.connect(target)
    try:
        for vid, *paths in con.execute("SELECT id, folder, video_path, thumbnail_path FROM videos").fetchall():
            moved = []
            for path in paths:
                for old, new in swaps:
                    if path and path.startswith(old):
                        path = new + path[len(old):]
                        break
                moved.append(path)
            con.execute("UPDATE videos SET folder = ?, video_path = ?, thumbnail_path = ? WHERE id = ?", (*moved, vid))
        # A video that was being made on the old PC can't finish here: its next try starts it again.
        con.execute("UPDATE videos SET status = 'failed', error = 'Stopped before it finished (AutoTube moved to "
                    "another computer).' WHERE status = 'running'")
        con.commit()
    finally:
        con.close()
    log.info("Brought the video history from %s", folder)
    return "restored"
