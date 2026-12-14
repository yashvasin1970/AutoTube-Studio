"""Freeing disk space on its own, before each scheduled job (Pipeline.maintenance), on top of what other modules
already tidy (stopped videos' work folders, uploaded videos' local files, the voice and footage caches, old
making-of pages):

- What the old Blender 3D engine left on disk (removed 14 Dec 2026): its cache of rendered scenes and the frames of
  its renders. Nothing makes them any more, so they are deleted whatever their age.
- Job logs older than `cleanup.log_days` days.
- A size cap on everything under <data home>/cache (`cleanup.max_cache_gb`): over it, the least recently used
  files go first.

Nothing here touches a finished video, its folder in output/, the history or the settings.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .utils import data_home, log

DEFAULTS = {"log_days": 30, "max_cache_gb": 15.0}


def settings(cfg: dict | None) -> dict:
    return {**DEFAULTS, **((cfg or {}).get("cleanup") or {})}


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def old_blender_files(root: Path) -> int:
    """The Blender cache and the work folders of Blender renders (Blender isn't used any more)."""
    removed = 0
    for d in [root / "cache" / "blender", root / "blender_test", *(root / "work").glob("*/anim/blender_*")]:
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    return removed


def old_logs(root: Path, days: float) -> int:
    removed, cutoff = 0, time.time() - days * 86400
    for f in (root / "logs").glob("job_*.log"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def cap_cache(root: Path, max_gb: float) -> tuple[int, int]:
    """Delete the least recently used cache files until the cache fits. Returns (files removed, bytes freed)."""
    cache = root / "cache"
    if max_gb <= 0 or not cache.is_dir():
        return 0, 0
    files = [f for f in cache.rglob("*") if f.is_file()]
    total = sum(_size(f) for f in files)
    limit = int(max_gb * 1024 ** 3)
    if total <= limit:
        return 0, 0

    def last_used(f: Path) -> float:
        try:
            st = f.stat()
            return max(st.st_atime, st.st_mtime)
        except OSError:
            return 0.0

    removed = freed = 0
    for f in sorted(files, key=last_used):
        if total - freed <= limit * 0.9:  # a little headroom, so this doesn't run on every job
            break
        size = _size(f)
        try:
            f.unlink()
            removed += 1
            freed += size
        except OSError:
            pass
    return removed, freed


def run(cfg: dict | None = None) -> dict:
    """Everything above. Returns what was removed."""
    s = settings(cfg)
    root = data_home()
    out = {"old_3d_files": old_blender_files(root), "logs": old_logs(root, float(s["log_days"]))}
    out["cache_files"], freed = cap_cache(root, float(s["max_cache_gb"]))
    out["cache_mb_freed"] = round(freed / 1024 ** 2)
    if any(out.values()):
        log.info("Housekeeping: %s", ", ".join(f"{k} {v}" for k, v in out.items() if v))
    return out
