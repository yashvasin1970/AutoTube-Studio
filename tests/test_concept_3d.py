"""formats.short.concepts_in_3d: a Short that explains a concept is animated in 3D; news keeps footage."""
from types import SimpleNamespace

import pytest

from autotube import blender_engine as be
from autotube import pipeline as pl


@pytest.mark.parametrize("topic", ["How do black holes form", "Why is Mars red", "How rockets work",
                                   "What happens if you fall into a black hole", "James Webb telescope explained"])
def test_concepts(topic):
    assert pl.is_concept(topic)


@pytest.mark.parametrize("topic", ["ISRO launches Gaganyaan crew module today", "Chandrayaan-3 landing news",
                                   "Voyager 1", "The biggest star ever found"])
def test_not_concepts(topic):
    assert not pl.is_concept(topic)


def _pipe(on=True):
    stub = SimpleNamespace(cfg={"formats": {"short": {"style": "footage", "concepts_in_3d": on}}})
    stub.concept_3d = lambda *a: pl.Pipeline.concept_3d(stub, *a)
    return stub


def style(stub, topic, fmt="short", **opts):
    return pl.Pipeline.short_style(stub, SimpleNamespace(style=opts.get("style")), fmt,
                                   {"short_style": "footage"}, topic=topic)


def test_concept_short_is_animated_even_in_a_footage_pillar():
    assert style(_pipe(), "How do black holes form") == "animated"
    assert style(_pipe(), "ISRO launches Gaganyaan today") == "footage"
    assert style(_pipe(False), "How do black holes form") == "footage"           # switched off
    assert style(_pipe(), "How do black holes form", style="footage") == "footage"  # your choice wins
    assert style(_pipe(), "How do black holes form", fmt="long") == "footage"   # long videos stay footage


def test_concept_short_is_rendered_in_3d():
    stub, cfg = _pipe(), {"formats": {"short": {"animation_engine": "2d"}}}
    wanted = "blender" if pl.Pipeline.concept_3d(stub, "short", "Why is Mars red") else None
    assert be.choose_engine(cfg, {"animation_engine": "2d"}, wanted) == "blender"
    assert be.choose_engine(cfg, {"animation_engine": "2d"}, "2d") == "2d"  # --engine 2d still wins
