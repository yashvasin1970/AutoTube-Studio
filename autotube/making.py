"""The making-of of each video, shown under the progress bar in AutoTube Studio: what is happening right
now, the topic and script, the shots the AI looked at (small frames, including the ones it threw out),
the thumbnail and how it ended.

Whichever process makes the video (the studio or the background autopilot) saves it in the data folder
(making/<video id>/), so the studio can show the autopilot's videos too. A heartbeat keeps it fresh while
the video is being made, so a video cut off by closing the app or PC shows as stopped. Recording the
making-of never stops a video: errors here are only logged."""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import history
from .utils import data_home, log, run_ffmpeg

KEEP = 30              # making-of folders kept, newest first
MAX_FRAMES = 120       # frames of AI-checked shots kept per video
MAX_RENDERED = 40      # frames grabbed from the finished shots when the AI check didn't run
HEARTBEAT = 30         # seconds between saves while a video is being made
STALE = 5 * 60         # a "running" making-of older than this was cut off
IMAGE_NAME = re.compile(r"[sr]\d{4}\.jpg")


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def folder_of(vid: int) -> Path:
    return data_home() / "making" / str(int(vid))


def _sample(items: list, n: int) -> list:
    """At most n items, evenly spread."""
    if len(items) <= n:
        return list(items)
    return [items[int(k * len(items) / n)] for k in range(n)]


def _safe(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:  # a nice extra: never fail a video over it
            log.debug("Making-of not updated (%s): %s", method.__name__, exc)
    return wrapper


class Making:
    """Records one video's making-of. Every method is safe to call: it never raises."""

    def __init__(self, vid: int, fmt: str, origin: str = "") -> None:
        self.dir = folder_of(vid)
        self.data: dict = {"vid": vid, "format": fmt, "origin": origin, "status": "running", "started": _now(),
                           "updated": _now(), "finished": None, "message": "Starting", "progress": 0.0,
                           "steps": {}, "shots": [], "rejected": [], "shots_total": 0,
                           "rev": 0}  # bumped when frame images change (the studio adds it to their URLs)
        self._saved = 0.0
        self._dirty = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._open()

    @_safe
    def _open(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.save()
        _prune()
        threading.Thread(target=self._beat, daemon=True, name=f"making-{self.data['vid']}").start()

    def _beat(self) -> None:
        """Saves progress within a second, and at least every HEARTBEAT seconds (proof of life)."""
        while not self._stop.wait(1.0):
            if self._dirty or time.monotonic() - self._saved >= HEARTBEAT:
                self.save()

    @_safe
    def save(self) -> None:
        with self._lock:
            self._dirty = False
            self.data["updated"] = _now()
            text = json.dumps(self.data, ensure_ascii=False)
            tmp = self.dir / "making.json.tmp"
            tmp.write_text(text, encoding="utf-8")
            for _ in range(5):
                try:
                    os.replace(tmp, self.dir / "making.json")
                    break
                except PermissionError:  # the studio was reading it at this very moment (Windows)
                    time.sleep(0.05)
            self._saved = time.monotonic()

    @_safe
    def set(self, **fields) -> None:
        with self._lock:
            self.data.update(fields)
        self.save()

    @_safe
    def step(self, name: str, state: str = "active", note: str | None = None) -> None:
        """state: active, done, skipped or failed. Starting a step finishes the one before it."""
        with self._lock:
            if state == "active":
                for other in self.data["steps"].values():
                    if other["state"] == "active":
                        other["state"] = "done"
            self.data["steps"][name] = {"state": state, "note": note}
        self.save()

    @_safe
    def progress(self, message: str, frac: float) -> None:
        with self._lock:  # saved by the heartbeat within a second
            self.data.update(message=message, progress=round(max(0.0, min(1.0, frac)), 3))
            self._dirty = True

    @_safe
    def preview_frames(self, check_dir: Path, indices: list[int], n_shots: int) -> None:
        """The frames the AI check is about to look at, shown while it looks."""
        shots = []
        for i in _sample(sorted(indices), MAX_FRAMES):
            src = check_dir / f"shot_{i:04d}.jpg"
            if src.exists():
                shutil.copyfile(src, self.dir / f"s{i:04d}.jpg")
                shots.append({"i": i, "img": f"s{i:04d}.jpg", "swapped": False})
        with self._lock:
            self.data.update(shots=shots, shots_total=n_shots, rev=self.data["rev"] + 1)
        self.save()

    @_safe
    def checked_frames(self, check_dir: Path, n_shots: int, visual: dict) -> None:
        """The frames the AI check looked at (each cropped as viewers see it), and the ones it threw out."""
        swapped, blank = set(visual.get("swapped", [])), set(visual.get("blank", []))
        donors = visual.get("donors", {})
        shots = []
        for i in _sample(list(range(n_shots)), MAX_FRAMES):
            item: dict = {"i": i, "swapped": i in swapped}
            src = check_dir / f"shot_{donors.get(i, i):04d}.jpg"
            if i not in blank and src.exists():
                shutil.copyfile(src, self.dir / f"s{i:04d}.jpg")
                item["img"] = f"s{i:04d}.jpg"
            shots.append(item)
        rejected = []
        for i, why in sorted(visual.get("reasons", {}).items())[:24]:
            src = check_dir / f"shot_{i:04d}_rejected.jpg"
            if src.exists():
                shutil.copyfile(src, self.dir / f"r{i:04d}.jpg")
                rejected.append({"i": i, "img": f"r{i:04d}.jpg", "why": why})
        with self._lock:
            self.data.update(shots=shots, rejected=rejected, shots_total=n_shots, rev=self.data["rev"] + 1)
        self.save()

    @_safe
    def rendered_frames(self, shots_dir: Path, shots: list, fps: int, portrait: bool) -> None:
        """When the AI check didn't run: a small frame from the middle of each finished shot."""
        if self.data["shots"]:
            return
        size = "180:320" if portrait else "320:180"

        def grab(i: int) -> dict:
            out = self.dir / f"s{i:04d}.jpg"
            try:
                run_ffmpeg(["-ss", f"{shots[i].frames / fps / 2:.2f}", "-i", str(shots_dir / f"shot_{i:04d}.mp4"),
                            "-frames:v", "1", "-vf", f"scale={size}", "-q:v", "5", str(out)])
            except Exception:
                pass
            return {"i": i, "swapped": False, **({"img": out.name} if out.exists() else {})}

        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(grab, _sample(list(range(len(shots))), MAX_RENDERED)))
        with self._lock:
            self.data.update(shots=items, shots_total=len(shots), rev=self.data["rev"] + 1)
        self.save()

    @_safe
    def finish(self, ok: bool, **fields) -> None:
        with self._lock:
            for other in self.data["steps"].values():
                if other["state"] == "active":
                    other["state"] = "done" if ok else "failed"
            self.data.update(fields, status="done" if ok else "failed", finished=_now(),
                             message="Done" if ok else "Failed", progress=1.0 if ok else self.data["progress"])
        self.save()

    def stop(self) -> None:
        self._stop.set()


def _prune() -> None:
    root = data_home() / "making"
    vids = sorted((int(p.name) for p in root.iterdir() if p.name.isdigit()), reverse=True)
    for vid in vids[KEEP:]:
        shutil.rmtree(root / str(vid), ignore_errors=True)


def load(vid: int) -> dict | None:
    """A video's making-of, with how it really ended when its maker stopped without saying so."""
    try:
        data = json.loads((folder_of(vid) / "making.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    row = history.get(vid) or {}
    if data.get("status") == "running":
        try:
            age = (dt.datetime.now() - dt.datetime.fromisoformat(data["updated"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            age = STALE + 1
        if row.get("status") == "failed":
            data.update(status="failed", error=row.get("error"))
        elif age > STALE:
            if row.get("status") in ("rendered", "uploaded"):
                data.update(status="done")
            else:
                data.update(status="failed", error="It stopped before it finished (the app or PC was closed).")
        if data["status"] != "running":
            for step in data.get("steps", {}).values():
                if step.get("state") == "active":
                    step["state"] = "done" if data["status"] == "done" else "failed"
    video = row.get("video_path")
    data.update(youtube_id=row.get("youtube_id"), playable=bool(video) and Path(video).exists())
    return data


def current() -> dict | None:
    """The video being made now (the newest one if several are), or else the last one made."""
    root = data_home() / "making"
    try:
        vids = sorted((int(p.name) for p in root.iterdir() if p.name.isdigit()), reverse=True)[:3]
    except OSError:
        return None
    records = [r for r in map(load, vids) if r]
    running = [r for r in records if r["status"] == "running"]
    return (running or records or [None])[0]
