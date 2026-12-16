"""Shorts take turns at the lengths in formats.short.length_test, so the weekly insights can compare them."""
from autotube import llm, variety


def _cfg(lengths):
    return {"formats": {"short": {"target_seconds": 45, "length_test": lengths}}}


def test_lengths_alternate(tmp_path, monkeypatch):
    monkeypatch.setattr(variety, "_path", lambda: tmp_path / "variety.json")
    brief = llm.format_brief("short", _cfg([25, 40]), {"short_seconds": 40})
    seen = [llm.short_length_test(brief, _cfg([25, 40]))["seconds"] for _ in range(6)]
    assert set(seen) == {25, 40}
    assert all(a != b for a, b in zip(seen, seen[1:]))  # never the same length twice in a row
    assert llm.short_length_test(brief, _cfg([25, 40]))["words"] in (65, 104)


def test_no_test_keeps_the_brief(tmp_path, monkeypatch):
    monkeypatch.setattr(variety, "_path", lambda: tmp_path / "variety.json")
    brief = llm.format_brief("short", _cfg([]), {"short_seconds": 40})
    assert llm.short_length_test(brief, _cfg([])) == brief
    assert llm.short_length_test(brief, _cfg([30])) == brief
