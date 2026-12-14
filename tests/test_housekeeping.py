"""Housekeeping deletes only stale caches, the old Blender files and old logs."""
import os
import time

from autotube import housekeeping as hk


def _touch(path, size=10, age_s=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def test_old_blender_files_and_logs(tmp_path):
    frames = _touch(tmp_path / "work/v1/anim/blender_000/frames/frame_0001.png")
    cached = _touch(tmp_path / "cache/blender/abc.mp4")
    scene = _touch(tmp_path / "work/v1/anim/scene_000.mp4")  # a 2D drawn scene stays
    clip = _touch(tmp_path / "cache/clips/a.mp4")
    assert hk.old_blender_files(tmp_path) == 2
    assert not frames.exists() and not cached.exists() and scene.exists() and clip.exists()
    assert hk.old_blender_files(tmp_path) == 0
    stale_log = _touch(tmp_path / "logs/job_1.log", age_s=40 * 86400)
    new_log = _touch(tmp_path / "logs/job_2.log")
    keep = _touch(tmp_path / "logs/autotube.log", age_s=40 * 86400)
    assert hk.old_logs(tmp_path, 30) == 1
    assert not stale_log.exists() and new_log.exists() and keep.exists()


def test_cap_cache_removes_least_recent_first(tmp_path):
    mb = 1024 ** 2
    a = _touch(tmp_path / "cache/clips/a.mp4", 4 * mb, age_s=300)
    b = _touch(tmp_path / "cache/blender/b.mp4", 4 * mb, age_s=200)
    c = _touch(tmp_path / "cache/voice/c.wav", 4 * mb, age_s=100)
    removed, freed = hk.cap_cache(tmp_path, 10 / 1024)  # 10 MB cap, 12 MB used
    assert removed == 1 and freed == 4 * mb and not a.exists() and b.exists() and c.exists()
    assert hk.cap_cache(tmp_path, 10 / 1024) == (0, 0)
    assert hk.cap_cache(tmp_path, 0) == (0, 0)  # 0 = no cap
