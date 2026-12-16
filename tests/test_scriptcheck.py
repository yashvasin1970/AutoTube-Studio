"""Repeat check, best-of-N pick and fact-check fixes (the AI is a stand-in)."""
import json

from autotube import scriptcheck as sc
from autotube.llm import Scene, VideoScript


def make_script(lines, title="Why Webb Stays So Cold", hook="COLDER THAN PLUTO", callouts=None):
    callouts = callouts or [""] * len(lines)
    return VideoScript(title=title, hook_text=hook, thumbnail_text="WEBB: ICE COLD", description="", tags=[], hashtags=[],
                       scenes=[Scene(narration=t, callout=c) for t, c in zip(lines, callouts)])


class FakeBackend:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def json_call(self, messages, schema, model_cls, **kw):
        self.prompts.append(messages[0]["content"])
        if isinstance(self.answer, Exception):
            raise self.answer
        return model_cls.model_validate(self.answer), json.dumps(self.answer)


class FakeWriter:
    def __init__(self, answer):
        self.backend = FakeBackend(answer)


def test_similarity_and_repeat():
    past = ["Why Chandrayaan-3 Landed Near the Moon's South Pole", "How Black Holes Bend Light"]
    assert sc.find_repeat("Why did Chandrayaan 3 land near the south pole of the Moon?", past)
    assert sc.find_repeat("How the James Webb Telescope Stays Cold", past) is None
    assert sc.similarity("", "anything") == 0.0
    assert sc.similarity("Black holes bend light", "How black holes bend light") > 0.9


def test_fact_check_fixes_contradicted_line_and_drops_wrong_callout():
    script = make_script(["Webb sits 2 million km from Earth.", "Its mirror is 6.5 metres wide."],
                         callouts=["2M KM", "6.5 M"])
    answer = {"claims": [
        {"scene": 0, "claim": "2 million km", "verdict": "contradicted", "evidence": "1.5 million km",
         "fixed_line": "Webb sits 1.5 million km from Earth."},
        {"scene": 1, "claim": "6.5 metres", "verdict": "supported", "evidence": "6.5 m", "fixed_line": ""}],
        "fixed_title": "", "fixed_hook": ""}
    rep = sc.fact_check(FakeWriter(answer), script, "Webb orbits L2, 1.5 million km away. Mirror 6.5 m.", "Webb")
    assert rep["ran"] and rep["checked"] == 2 and rep["supported"] == 1 and len(rep["fixed"]) == 1
    assert script.scenes[0].narration == "Webb sits 1.5 million km from Earth."
    assert script.scenes[0].callout == ""          # "2M KM" no longer matches the line
    assert script.scenes[1].callout == "6.5 M"
    assert sc.needs_hold(rep, {}) is None


def test_unfixable_contradiction_holds_video():
    script = make_script(["Webb launched in 2019."])
    answer = {"claims": [{"scene": 0, "claim": "launched in 2019", "verdict": "contradicted",
                          "evidence": "launched 25 Dec 2021", "fixed_line": ""}], "fixed_title": "", "fixed_hook": ""}
    rep = sc.fact_check(FakeWriter(answer), script, "Launched 25 December 2021.", "Webb")
    assert rep["unfixed"] and "Not scheduled" in sc.needs_hold(rep, {})
    assert sc.needs_hold(rep, {"quality": {"hold_on_unfixed": False}}) is None


def test_title_fix_and_failures():
    script = make_script(["Fine line."], title="Webb Is 2 Million km Away")
    answer = {"claims": [{"scene": -1, "claim": "2 Million km", "verdict": "contradicted", "evidence": "1.5",
                          "fixed_line": ""}], "fixed_title": "Webb Is 1.5 Million km Away", "fixed_hook": ""}
    rep = sc.fact_check(FakeWriter(answer), script, "1.5 million km", "Webb")
    assert script.title == "Webb Is 1.5 Million km Away" and not rep["unfixed"]
    broken = sc.fact_check(FakeWriter(RuntimeError("busy")), make_script(["x"]), "notes", "t")
    assert not broken["ran"] and sc.needs_hold(broken, {}) is None
    assert sc.needs_hold(broken, {"quality": {"hold_if_unchecked": True}})
    assert not sc.fact_check(FakeWriter({}), make_script(["x"]), "", "t")["ran"]  # no notes: nothing to check


def test_pick_best():
    drafts = [make_script(["a"], title="One"), make_script(["b"], title="Two")]
    answer = {"scores": [{"hook": 5, "clarity": 6, "payoff": 5, "accuracy": 9, "reason": "ok"},
                         {"hook": 9, "clarity": 8, "payoff": 9, "accuracy": 9, "reason": "better"}]}
    best, rows = sc.pick_best(FakeWriter(answer), drafts, "notes", "topic")
    assert best == 1 and rows[1]["title"] == "Two"
    assert sc.pick_best(FakeWriter(RuntimeError("x")), drafts, "", "t") == (0, [])
    assert sc.pick_best(FakeWriter(answer), drafts[:1], "", "t") == (0, [])
    # accuracy weighs double: a gripping but wrong draft loses
    wrong = {"scores": [{"hook": 10, "clarity": 10, "payoff": 10, "accuracy": 2, "reason": ""},
                        {"hook": 7, "clarity": 7, "payoff": 7, "accuracy": 9, "reason": ""}]}
    assert sc.pick_best(FakeWriter(wrong), drafts, "", "t")[0] == 1


def test_repeat_check_sees_past_topics_not_only_titles(tmp_path, monkeypatch):
    from autotube import history

    monkeypatch.setattr(history, "DB_PATH", tmp_path / "history.db")
    history.init()
    history.add(created_at="2026-12-01T09:00:00", format="short", topic="Why octopuses have three hearts",
                title="Three Hearts", status="uploaded")
    history.add(created_at="2026-12-02T09:00:00", format="short", topic="A failed one", status="failed")
    past = history.past_subjects()
    assert past == ["Why octopuses have three hearts", "Three Hearts"]
    assert sc.find_repeat("Why octopuses have three hearts (the heart that stops when it swims)", past, 0.6)


def test_fixes_that_mention_the_notes_are_not_used():
    from autotube.scriptcheck import mentions_notes

    assert mentions_notes("What 9G Refers To According to the Notes")  # went out as a title on 15 Dec 2026
    assert mentions_notes("Based on the research, Tejas reaches Mach 1.6")
    assert not mentions_notes("How India's Scramjet Engine Survives 2,000°C Heat")
    assert not mentions_notes("The pilot notes the warning light")
