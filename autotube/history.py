"""Video history (SQLite): topic de-duplication, pillar rotation and the dashboard library."""
from __future__ import annotations

import contextlib
import sqlite3
import threading
from typing import Any

from .utils import data_home

_LOCK = threading.Lock()
DB_PATH = data_home() / "history.db"
FIELDS = {"created_at", "format", "pillar", "topic", "title", "status", "folder", "video_path",
          "thumbnail_path", "duration", "youtube_id", "error", "publish_at",
          "topic_line",  # the topic as a topics.txt line, so a video that fails can give it back
          "pid"}  # the process making it, so a video cut off by a shutdown is noticed right after a restart
_ADDED_COLUMNS = (("topic_line", "TEXT"), ("pid", "INTEGER"))  # columns newer than the first databases


@contextlib.contextmanager
def _db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init() -> None:
    with _LOCK, _db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            format TEXT, pillar TEXT, topic TEXT, title TEXT, status TEXT,
            folder TEXT, video_path TEXT, thumbnail_path TEXT, duration REAL,
            youtube_id TEXT, error TEXT, publish_at TEXT, topic_line TEXT, pid INTEGER)""")
        have = {r["name"] for r in con.execute("PRAGMA table_info(videos)")}
        for column, kind in _ADDED_COLUMNS:
            if column not in have:
                try:  # databases made before the column existed
                    con.execute(f"ALTER TABLE videos ADD COLUMN {column} {kind}")
                except sqlite3.OperationalError:  # the dashboard or autopilot added it a moment ago
                    pass


def add(**fields: Any) -> int:
    fields = {k: v for k, v in fields.items() if k in FIELDS}
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    with _LOCK, _db() as con:
        cur = con.execute(f"INSERT INTO videos ({cols}) VALUES ({marks})", list(fields.values()))
        return int(cur.lastrowid)


def update(video_id: int, **fields: Any) -> None:
    fields = {k: v for k, v in fields.items() if k in FIELDS}
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _LOCK, _db() as con:
        con.execute(f"UPDATE videos SET {sets} WHERE id = ?", [*fields.values(), video_id])


def delete(video_ids: list[int]) -> None:
    """Take videos out of the history (and so out of AutoTube Studio's library)."""
    ids = [int(i) for i in video_ids]
    if not ids:
        return
    with _LOCK, _db() as con:
        con.execute(f"DELETE FROM videos WHERE id IN ({', '.join('?' for _ in ids)})", ids)


def get(video_id: int) -> dict | None:
    with _db() as con:
        row = con.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return dict(row) if row else None


def recent(limit: int = 60) -> list[dict]:
    with _db() as con:
        rows = con.execute("SELECT * FROM videos ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def past_subjects(limit: int = 150) -> list[str]:
    """The topic AND the title of each video made, newest first: a repeated subject can show in either (a title is
    a catchy rewrite, so "Why octopuses have three hearts" may be titled "Three Hearts")."""
    with _db() as con:
        rows = con.execute(
            "SELECT topic, title FROM videos WHERE status IN ('rendered', 'uploaded') "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out: list[str] = []
    for r in rows:
        for text in (r["topic"], r["title"]):
            if text and text not in out:
                out.append(text)
    return out


def recent_topics(limit: int = 80) -> list[str]:
    with _db() as con:
        rows = con.execute(
            "SELECT topic, title FROM videos WHERE status IN ('rendered', 'uploaded') "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        text = r["title"] or r["topic"]
        if text:
            out.append(text)
    return out


def pending_uploads(limit: int = 20) -> list[dict]:
    """Rendered videos whose automatic upload failed (e.g. while the YouTube login was expired)."""
    with _db() as con:
        rows = con.execute(
            "SELECT * FROM videos WHERE status = 'rendered' AND error LIKE 'Upload failed%' "
            "ORDER BY id ASC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def pillar_last_used(fmt: str) -> dict[str, str]:
    with _db() as con:
        rows = con.execute(
            "SELECT pillar, MAX(created_at) AS last FROM videos WHERE format = ? AND pillar IS NOT NULL "
            "AND status != 'failed' GROUP BY pillar", (fmt,)).fetchall()
        return {r["pillar"]: r["last"] for r in rows}
