"""The YouTube skills (.claude/skills) check every video: AI tells out of the script, titles YouTube would refuse
or a phone cuts off swapped, descriptions, chapters, hashtags and tags kept to YouTube's rules."""
from autotube import ytskills
from autotube.llm import Scene, VideoScript

ON = {}
OFF = {"youtube_skills": {"enabled": False}}


def _script(**kw):
    base = dict(title="Black Holes Explained", description="We delve into black holes — the strangest things.",
                tags=["space"], hashtags=["space"], thumbnail_text="WHAT",
                scenes=[Scene(narration="In today's video, we delve into a black hole."),
                        Scene(narration="It pulls in light. Nothing escapes it.")])
    base.update(kw)
    return VideoScript(**base)


def test_the_skills_are_in_the_repo():
    for name in ("human", "title", "seo"):
        assert ytskills.skill(name) is not None


def test_humanizer_takes_the_ai_tells_out_of_the_script():
    script, notes = ytskills.humanize_script(_script(), ON)
    first = script.scenes[0].narration
    assert "delve" not in first.lower() and "today's video" not in first.lower()
    assert script.scenes[1].narration == "It pulls in light. Nothing escapes it."
    assert "—" not in script.description and "delve" not in script.description
    assert notes


def test_switched_off_changes_nothing():
    original = _script()
    script, notes = ytskills.humanize_script(original, OFF)
    assert script == original and notes == []
    meta = {"title": "x" * 120, "description": "<b>", "tags": ["a"]}
    ytskills.check_metadata(meta, [], 30, OFF)
    assert meta["title"] == "x" * 120 and meta["description"] == "<b>"


def test_without_the_skills_folder_nothing_breaks(tmp_path):
    assert ytskills.humanize("We delve in.", tmp_path) == ("We delve in.", [])
    assert ytskills.fix_title("x" * 120, [], ON, tmp_path) == ("x" * 120, [])


def test_a_title_youtube_would_refuse_gets_a_good_one():
    long = "The " + "really " * 20 + "big black hole"
    title, notes = ytskills.fix_title(long, ["Too <bad>", "The Biggest Black Hole Ever Found"], ON)
    assert title == "The Biggest Black Hole Ever Found" and notes


def test_a_refused_title_with_no_other_is_cut_to_fit():
    long = "Space " * 30
    title, _ = ytskills.fix_title(long, [], ON)
    assert 0 < len(title) <= 100 and "<" not in title


def test_a_title_a_phone_cuts_off_is_swapped_only_for_one_that_fits():
    long = "What Happens When Two Supermassive Black Holes Finally Collide In Space"  # over 60
    title, _ = ytskills.fix_title(long, ["Two Black Holes Collide"], ON)
    assert title == "Two Black Holes Collide"
    title, notes = ytskills.fix_title(long, [], ON)
    assert title == long and notes  # nothing shorter: kept, with a note


def test_a_good_title_stays():
    assert ytskills.fix_title("Two Black Holes Collide", ["Other"], ON)[0] == "Two Black Holes Collide"


def test_description_rules():
    desc = ("Black holes <explained>.\n\nChapters:\n0:05 Start\n0:30 End\n\n"
            + " ".join(f"#tag{i}" for i in range(20)))
    text, notes = ytskills.fix_description(desc, 90, ON)
    assert "<" not in text and ">" not in text
    assert "Chapters:" not in text  # the first chapter isn't at 0:00 and there are only two
    assert text.count("#") == ytskills.HASHTAGS_MAX
    assert len(notes) == 3


def test_good_chapters_stay():
    desc = "About it.\n\nChapters:\n0:00 Intro\n0:40 Middle\n1:20 End\n\nSources:\n- x: https://a.b/c"
    text, notes = ytskills.fix_description(desc, 150, ON)
    assert text == desc and notes == []


def test_tags_fit_youtubes_limit():
    tags = [f"black hole fact {i}" for i in range(60)] + ["Space", "space"]
    out, notes = ytskills.fix_tags(tags, ON)
    assert ytskills.tag_length(out) <= 500 and notes
    assert out[0] == tags[0]
    assert ytskills.fix_tags(["space", "Space", "nasa"], ON)[0] == ["space", "nasa"]


def test_score_gives_a_verdict():
    rep = ytskills.score("I watched it fall. We saw 3 stars vanish on Tuesday near Sagittarius A*. "
                         "You won't believe how fast. It took 16 years. Then it was gone.")
    assert rep["verdict"] in {"PASS", "REVIEW", "FLAGGED", "TOO SHORT TO SCORE"}
