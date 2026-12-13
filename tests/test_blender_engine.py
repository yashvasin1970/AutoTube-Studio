"""The Blender engine's choices and fallbacks (no Blender needed: the 3D render itself is stubbed)."""
import json
import os
from pathlib import Path

import pytest

from autotube import blender_engine as be

SCENES = [dict(setting="moon", action="walk", mood="happy", props=["rocket"], callout="+14 DAYS", others=1),
          dict(setting="lab", action="point", mood="surprised", props=["atom"], callout="", others=0)]
SPANS = [(0.0, 0.4), (0.4, 0.7)]


def test_choose_engine_order():
    cfg = {"formats": {"short": {"animation_engine": "blender"}}}
    assert be.choose_engine({}) == "2d"
    assert be.choose_engine(cfg) == "blender"
    assert be.choose_engine({}, {"animation_engine": "3d"}) == "blender"
    assert be.choose_engine(cfg, {"animation_engine": "2d"}) == "2d"
    assert be.choose_engine(cfg, None, "2d") == "2d"
    assert be.choose_engine({}, None, "nonsense") == "2d"


def test_settings_defaults_and_limits():
    s = be.settings({"blender": {"scale": 9, "parallel": 0}})
    assert s["scale"] == 1.0 and s["parallel"] == 1 and s["fallback_to_2d"] is True
    assert be.settings(None)["render_engine"] == "eevee"


def test_find_blender_uses_config_path(tmp_path):
    exe = tmp_path / ("blender.exe" if os.name == "nt" else "blender")
    exe.write_text("")
    assert be.find_blender({"blender": {"path": str(exe)}}) == str(exe)
    assert be.find_blender({"blender": {"path": str(tmp_path)}}) == str(exe)  # a folder works too


def test_command_for_blender_and_bpy_python(tmp_path):
    spec = tmp_path / "spec.json"
    assert be._command("C:/Blender/blender.exe", spec)[1] == "-b"
    assert be._command("/venv/bin/python3", spec)[:2] == ["/venv/bin/python3", str(be.SCENE_SCRIPT)]


def test_missing_blender_draws_in_2d(tmp_path):
    pytest.importorskip("numpy")
    paths, rep = be.render_scenes([dict(s) for s in SCENES], SPANS, tmp_path, 180, 320, 1,
                                  {"blender": {"path": str(tmp_path / "nope")}})
    assert rep["engine"] == "2d" and rep["fallback"] == 2
    assert all(p.exists() and p.stat().st_size > 0 for p in paths)


def test_missing_blender_without_fallback_raises(tmp_path):
    with pytest.raises(RuntimeError):
        be.render_scenes([dict(s) for s in SCENES], SPANS, tmp_path, 180, 320, 1,
                         {"blender": {"path": str(tmp_path / "nope"), "fallback_to_2d": False}})


def test_one_failed_scene_falls_back_alone(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    fake = tmp_path / "blender"
    fake.write_text("")
    monkeypatch.setattr(be, "find_blender", lambda cfg=None: str(fake))

    def fake_render(exe, scene, frames, out, w, h, seed, index, s):
        if index == 1:
            raise RuntimeError("Blender crashed")
        out.write_bytes(b"x")
        return out

    monkeypatch.setattr(be, "render_scene", fake_render)
    paths, rep = be.render_scenes([dict(s) for s in SCENES], SPANS, tmp_path, 180, 320, 1, {})
    assert rep == {"engine": "blender", "blender": 1, "fallback": 1, "reason": "Blender crashed"}
    assert all(p.exists() for p in paths)


def test_scene_spec_written_for_blender(tmp_path, monkeypatch):
    """The spec handed to Blender: the scene without private keys, frames, size after scale, the font."""
    captured = {}

    class Done:
        returncode = 1
        stdout = stderr = ""

    def fake_run(cmd, **kw):
        captured["spec"] = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        return Done()

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    sc = dict(SCENES[0], _fade=4)
    with pytest.raises(RuntimeError):
        be.render_scene("/x/blender", sc, 12, tmp_path / "s.mp4", 1080, 1920, 3, 0,
                        be.settings({"blender": {"scale": 0.5, "cache": False}}))
    spec = captured["spec"]
    assert spec["frames"] == 12 and (spec["width"], spec["height"]) == (540, 960)
    assert "_fade" not in spec["scene"] and spec["scene"]["callout"] == "+14 DAYS"
    assert spec["fade"] == 4 and spec["frame_step"] == 1


def test_speed_presets():
    assert be.settings({"blender": {"speed": "draft"}})["on_twos"] is True
    assert be.settings({"blender": {"speed": "draft", "on_twos": False}})["on_twos"] is False
    assert be.settings({"blender": {"speed": "nonsense"}})["render_engine"] == "eevee"


def test_cache_reuses_identical_scene(tmp_path, monkeypatch):
    monkeypatch.setattr(be, "_cache_dir", lambda: tmp_path / "cache")
    s = be.settings({})
    sc = dict(SCENES[0])
    spec = {"scene": sc, "frames": 12, "fps": 30, "width": 1080, "height": 1920, "seed": 3, "index": 0,
            "out_dir": "x", "engine": s["render_engine"], "samples": s["samples"], "font": None, "frame_step": 1,
            "gpu": True, "fade": 0}
    key = be.cache_key(spec, 1080, 1920)
    assert key == be.cache_key(dict(spec, out_dir="elsewhere"), 1080, 1920)   # where it renders doesn't matter
    assert key != be.cache_key(dict(spec, frames=13), 1080, 1920)            # its length does
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / f"{key}.mp4").write_bytes(b"video")

    def no_blender(*a, **k):
        raise AssertionError("Blender should not run for a cached scene")

    monkeypatch.setattr(be.subprocess, "run", no_blender)
    out = be.render_scene("/x/blender", sc, 12, tmp_path / "s.mp4", 1080, 1920, 3, 0, s)
    assert out.read_bytes() == b"video"


def test_render_still_for_the_thumbnail(tmp_path, monkeypatch):
    """One full-size frame, no callout, never the flat draft look, more samples than the video."""
    fake = tmp_path / "blender"
    fake.write_text("")
    monkeypatch.setattr(be, "find_blender", lambda cfg=None: str(fake))
    captured = {}

    class Done:
        returncode = 0
        stdout = stderr = ""

    def fake_run(cmd, **kw):
        spec = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        captured["spec"] = spec
        (Path(spec["out_dir"]) / f"frame_{spec['still']:04d}.png").write_bytes(b"png")
        return Done()

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.render_still(dict(SCENES[0], _fade=4), 40, tmp_path / "thumb_3d.png", 1080, 1920, 3, 0,
                          {"blender": {"speed": "draft"}})
    spec = captured["spec"]
    assert out.read_bytes() == b"png" and not (tmp_path / "blender_still_000").exists()
    assert spec["still"] == 28 and spec["no_callout"] is True and spec["fade"] == 0
    assert (spec["width"], spec["height"]) == (1080, 1920)          # full size, even at draft speed
    assert spec["engine"] == "cycles" and spec["samples"] == 64     # never the flat look; thumbnail_samples


def test_render_still_without_blender_raises(tmp_path):
    with pytest.raises(RuntimeError):
        be.render_still(dict(SCENES[0]), 40, tmp_path / "t.png", 1080, 1920, 3, 0,
                        {"blender": {"path": str(tmp_path / "nope")}})


def test_version_reads_blender_banner(tmp_path, monkeypatch):
    fake = tmp_path / "blender"
    fake.write_text("")
    monkeypatch.setattr(be, "find_blender", lambda cfg=None: str(fake))

    class Out:
        stdout = "Read prefs: x\nBlender 5.3.1\n\tbuild date: 2026-11-20\n"

    monkeypatch.setattr(be.subprocess, "run", lambda cmd, **kw: Out())
    assert be.version({}) == "Blender 5.3.1"
    monkeypatch.setattr(be, "find_blender", lambda cfg=None: None)
    assert be.version({}) is None
