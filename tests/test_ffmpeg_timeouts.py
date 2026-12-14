"""A broken clip must not hold a render forever: ffmpeg runs get time limits."""
import shutil
import subprocess
import time

import pytest

from autotube.utils import run_ffmpeg

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def broken_clip(tmp_path):
    """A clip with a valid header but no decodable frames: looped, ffmpeg never ends on its own."""
    good = tmp_path / "good.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x120:r=30:d=1",
                    "-movflags", "+faststart", str(good)], check=True)
    data = bytearray(good.read_bytes())
    start = data.find(b"mdat") + 8
    data[start:] = bytes(len(data) - start)
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(data)
    return bad


def _looped(clip, out):
    return ["-stream_loop", "-1", "-i", str(clip), "-vf", "fps=30,tpad=stop=-1:stop_mode=clone",
            "-frames:v", "90", "-an", str(out)]


def test_timeout_stops_a_stuck_shot(broken_clip, tmp_path):
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="still running"):
        run_ffmpeg(_looped(broken_clip, tmp_path / "out.mp4"), timeout=3)
    assert time.monotonic() - t0 < 30


def test_stall_stops_a_stuck_encode_with_progress(broken_clip, tmp_path):
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="no progress"):
        run_ffmpeg(_looped(broken_clip, tmp_path / "out.mp4"), total_seconds=3, on_progress=lambda p: None,
                   stall_seconds=3)
    assert time.monotonic() - t0 < 30


def test_a_normal_run_is_untouched(tmp_path):
    seen = []
    run_ffmpeg(["-f", "lavfi", "-i", "testsrc=s=160x120:r=30:d=2", str(tmp_path / "ok.mp4")],
               total_seconds=2, on_progress=seen.append, timeout=60, stall_seconds=30)
    assert (tmp_path / "ok.mp4").stat().st_size > 0 and seen


def test_a_stuck_clip_becomes_a_background(broken_clip, tmp_path, monkeypatch):
    from autotube import render
    from autotube.media import Clip

    monkeypatch.setattr(render, "SHOT_TIMEOUT", 3)
    monkeypatch.setattr(render, "SHOT_TIMEOUT_PER_SECOND", 0)
    clip = Clip(provider="test", id="bad", url="", width=160, height=120, duration=1.0, path=broken_clip)
    shot = render.Shot(start=0.0, end=3.0, frames=90, queries=[], scene=0, clip=clip)
    out = tmp_path / "shot.mp4"
    render._render_shot(shot, out, 320, 180, seed=1)
    assert shot.clip is None and out.stat().st_size > 0
