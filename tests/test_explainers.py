"""3D explainer scenes inside footage videos: only the scenes the script marks, never the hook, footage otherwise."""
import re
from pathlib import Path
from types import SimpleNamespace

from autotube import anim_spec, blender_engine as be
from autotube import pipeline as pl
from autotube.llm import EXPLAIN_SCRIPT_SCHEMA, SCRIPT_SCHEMA, Scene, VideoScript
from autotube.render import plan_shots


def _script(marks: dict[int, dict]) -> VideoScript:
    scenes = []
    for i in range(5):
        scenes.append(Scene(narration=f"Line {i} " * 6, visual_queries=["black hole"], **marks.get(i, {})))
    return VideoScript(title="t", description="d", tags=[], hashtags=[], thumbnail_text="x", scenes=scenes)


STRETCH = dict(diagram="stretch", diagram_subject="black_hole", diagram_second="astronaut",
               diagram_labels=["GRAVITY", "FEET PULLED HARDER", ""])


def _run(tmp_path, monkeypatch, marks, slots=2, fail=()):
    monkeypatch.setattr(be, "available", lambda cfg=None: (True, "/x/blender"))
    calls = []

    def fake_render(exe, scene, frames, out, w, h, seed, index, s):
        calls.append((index, frames, scene))
        if index in fail:
            raise RuntimeError("Blender crashed")
        out.write_bytes(b"mp4")
        return out

    monkeypatch.setattr(be, "render_scene", fake_render)
    spans = [(i * 4.0, (i + 1) * 4.0) for i in range(5)]
    shots = plan_shots(spans, [["q"]] * 5, 1.5, [])
    before = sum(s.frames for s in shots)
    stub = SimpleNamespace(cfg={}, _step=lambda *a: None)
    new, done = pl.Pipeline._explain_in_3d(stub, _script(marks), shots, tmp_path, 1080, 1920, 1, slots)
    assert sum(s.frames for s in new) == before  # the voiceover and the cuts stay in step
    return new, done, calls


def test_marked_scenes_become_one_3d_shot(tmp_path, monkeypatch):
    new, done, calls = _run(tmp_path, monkeypatch, {2: STRETCH})
    assert done == [2]
    mine = [s for s in new if s.scene == 2]
    assert len(mine) == 1 and mine[0].clip.kind == "anim" and mine[0].clip.provider == "anim"
    assert all(s.clip is None for s in new if s.scene != 2)  # the rest is left for footage
    index, frames, spec = calls[0]
    assert frames == mine[0].frames == 120 and spec["diagram_labels"] == ["GRAVITY", "FEET PULLED HARDER"]


def test_never_the_hook_never_unknown_models_and_capped(tmp_path, monkeypatch):
    marks = {0: STRETCH, 1: dict(STRETCH, diagram_subject="unicorn"), 2: STRETCH, 3: STRETCH, 4: STRETCH}
    _, done, _ = _run(tmp_path, monkeypatch, marks, slots=2)
    assert done == [2, 3]
    _, done, calls = _run(tmp_path, monkeypatch, {2: dict(STRETCH, diagram="none")})
    assert done == [] and calls == []


def test_failed_render_keeps_the_footage(tmp_path, monkeypatch):
    new, done, _ = _run(tmp_path, monkeypatch, {2: STRETCH, 3: STRETCH}, fail=(2,))
    assert done == [3]
    assert len([s for s in new if s.scene == 2]) > 1 and all(s.clip is None for s in new if s.scene == 2)


def test_slots():
    on = SimpleNamespace(cfg={"blender": {"explainers": True, "explainers_per_short": 2}})
    off = SimpleNamespace(cfg={"blender": {"explainers": False}})
    be_available = be.available
    try:
        be.available = lambda cfg=None: (True, "x")
        assert pl.Pipeline.explainer_slots(on, "short", "footage") == 2
        assert pl.Pipeline.explainer_slots(on, "long", "footage") == 4
        assert pl.Pipeline.explainer_slots(on, "short", "animated") == 0  # drawn videos are drawn throughout
        assert pl.Pipeline.explainer_slots(off, "short", "footage") == 0
        be.available = lambda cfg=None: (False, "not installed")
        assert pl.Pipeline.explainer_slots(on, "short", "footage") == 0  # no Blender: plain footage scripts
    finally:
        be.available = be_available


def test_schema_and_rules_match_blender():
    item = EXPLAIN_SCRIPT_SCHEMA["properties"]["scenes"]["items"]
    assert item["properties"]["diagram"]["enum"] == ["none", *anim_spec.DIAGRAMS]
    assert set(SCRIPT_SCHEMA["properties"]["scenes"]["items"]["properties"]) < set(item["properties"])
    assert "up to 2 scene(s)" in anim_spec.explain_rules(2)
    src = (Path(pl.__file__).with_name("blender_scene.py")).read_text(encoding="utf-8")
    in_blender = re.search(r"^DIAGRAMS = \((.*?)\)", src, re.M).group(1)
    assert [x.strip(' "') for x in in_blender.split(",")] == anim_spec.DIAGRAMS


def test_clean_script_keeps_diagram_marks():
    from autotube.llm import Scene, VideoScript, clean_script

    def sc(n, **kw):
        return Scene(narration=n, visual_queries=["space"], **kw)

    script = VideoScript(title="T", description="d", tags=[], hashtags=[], thumbnail_text="X", scenes=[
        sc("hook", diagram="pull", diagram_subject="black_hole"),  # never the hook
        sc("one", diagram="Stretch", diagram_subject="black_hole", diagram_second="astronaut",
           diagram_labels=["gravity", " feet pulled harder ", "", "a", "b"]),
        sc("two", diagram="zoom", diagram_subject="toaster"),  # no 3D model of it
        sc("three", diagram="none", diagram_subject="none")])
    out = clean_script(script).scenes
    assert out[0].diagram == ""
    assert (out[1].diagram, out[1].diagram_subject, out[1].diagram_second) == ("stretch", "black_hole", "astronaut")
    assert out[1].diagram_labels == ["GRAVITY", "FEET PULLED HARDER", "A"]
    assert out[2].diagram == "" and out[3].diagram == ""
