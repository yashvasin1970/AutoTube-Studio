"""16 Dec 2026, from Jon Youshaei's "10 Intro Templates", "100 Viral Video Ideas" and "Top 100 Thumbnails" and Codie
Sanchez's toolkit: new openings and title forms, packaging that learns from the channel's own results, timely and
starter topics, viewer interest, new thumbnail kinds with the 18% rule, the viral checklist, sayings and the viral
ranking."""
import datetime as dt
import json
import random
from pathlib import Path

import pytest
from PIL import Image

from autotube import growth, insights, llm, pipeline, scriptcheck, skycal, thumbnail, variety
from autotube.llm import Scene, VideoScript

FONT = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "Anton-Regular.ttf"


@pytest.fixture
def home(tmp_path, monkeypatch):
    for module in (skycal, variety):
        monkeypatch.setattr(module, "data_home", lambda: tmp_path)
    monkeypatch.setattr(growth, "_folder", lambda: tmp_path)
    monkeypatch.setattr(insights, "OPENINGS_FILE", tmp_path / "openings.json")
    monkeypatch.setattr(insights, "PROFILE_FILE", tmp_path / "profile.json")
    monkeypatch.setattr(pipeline, "TOPICS_FILE", tmp_path / "topics.txt")
    return tmp_path


def _script(**kw):
    base = dict(title="How Webb Sees the First Galaxies", description="d", tags=["space"], hashtags=["space"],
                thumbnail_text="WEBB SEES THE PAST",
                thumbnail_text_options=["WEBB SEES THE PAST", "13.5 BILLION YEARS", "THIS SHOULDN'T EXIST"],
                scenes=[Scene(narration="Webb is colder than Pluto.")])
    base.update(kw)
    return VideoScript(**base)


# ---------------------------------------------------------------- openings and titles

def test_the_new_openings_and_title_forms_are_there():
    for name in ("guess", "if_then", "unknown", "quick_promise"):
        assert name in llm.OPENINGS
    assert {"what_happened", "wrong_about", "beneath"} <= set(llm.TITLE_FORMS)
    assert abs(sum(w for w, _ in llm.TITLE_FORMS.values()) - 1.0) < 1e-9


@pytest.mark.parametrize("title,form,fits", [
    ("What Happened When the USA Nuked Space", "what_happened", True),
    ("Why the USA Nuked Space", "what_happened", False),
    ("We Were Wrong About Where Gold Comes From", "wrong_about", True),
    ("Gold Comes From Dead Stars", "wrong_about", False),
    ("What Lies Beneath Europa's Ice", "beneath", True),
    ("Europa Is an Ocean World", "beneath", False),
])
def test_the_new_title_forms_are_checked(title, form, fits):
    assert llm._fits_form(title, form) is fits


def test_packaging_learns_which_openings_keep_viewers(home):
    shorts = {}
    for i in range(4):
        shorts[f"a{i}"] = {"opening": "guess", "stayed_pct": 70, "views": 500}
        shorts[f"b{i}"] = {"opening": "number", "stayed_pct": 40, "views": 500}
    shorts["c0"] = {"opening": "myth", "stayed_pct": 90, "views": 500}  # one Short says little
    insights.OPENINGS_FILE.write_text(json.dumps({"shorts": shorts}), encoding="utf-8")
    w = insights.packaging_weights("opening", llm.OPENINGS)
    assert w["guess"] > 1 > w["number"] >= 0.4
    assert w["myth"] == 1.0 and w["scene"] == 1.0


def test_packaging_weights_without_results_are_even(home):
    assert set(insights.packaging_weights("shape", llm.SHAPES).values()) == {1.0}


# ---------------------------------------------------------------- timely and starter topics

def test_sky_events_come_up_in_their_window():
    names = [e["name"] for e in skycal.upcoming(dt.date(2027, 8, 8))]
    assert names[0] == "Perseids" and "Voyager 1 launch, 50 years on" in names
    assert "Total eclipse of 2 Aug 2027" in [e["name"] for e in skycal.upcoming(dt.date(2027, 7, 25))]
    assert not [e for e in skycal.upcoming(dt.date(2027, 8, 8)) if e["name"].startswith("Apollo 11")]  # 58 years


def test_a_timely_topic_is_queued_once_and_spaced_out(home):
    pipeline.TOPICS_FILE.write_text("short: Something else\n", encoding="utf-8")
    cfg = {}
    event = skycal.queue_timely(cfg, dt.date(2027, 8, 9))
    assert event["name"] == "Perseids"
    lines = pipeline.TOPICS_FILE.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("short: Why the Perseid meteors") and "12 August 2027" in lines[0]
    assert skycal.queue_timely(cfg, dt.date(2027, 8, 10)) is None  # within timely_gap_days
    pipeline.TOPICS_FILE.write_text("short: Something else\n", encoding="utf-8")  # the video got made
    assert skycal.queue_timely(cfg, dt.date(2027, 8, 12)) is None  # the Perseids were done; nothing else is near
    assert skycal.queue_timely({"ideas": {"timely": False}}, dt.date(2027, 7, 30)) is None


def test_the_starter_topics_go_to_the_end_once(home):
    pipeline.TOPICS_FILE.write_text("short: Mine first\n", encoding="utf-8")
    added = skycal.queue_starter({}, made=["How a rocket lands itself"])
    lines = pipeline.TOPICS_FILE.read_text(encoding="utf-8").splitlines()
    assert added == len(skycal.STARTER) - 1 and lines[0] == "short: Mine first"
    assert not any("How a rocket lands itself" in x for x in lines)
    assert skycal.queue_starter({}, made=[]) == 0


# ---------------------------------------------------------------- ideas: gold mines and viewer interest

class FakeYT:
    def __init__(self, views):
        self.views, self.queries = views, []

    def search(self):
        return self

    def videos(self):
        return self

    def channels(self):
        return self

    def list(self, **kw):
        self.kw = kw
        if "q" in kw:
            self.queries.append(kw["q"])
        return self

    def execute(self):
        kw = self.kw
        if "q" in kw:
            return {"items": [{"id": {"videoId": f"{kw['q']}-{i}"}} for i in range(3)]}
        if "statistics" in kw.get("part", "") and "id" in kw and "snippet" not in kw["part"]:
            ids = kw["id"].split(",")
            return {"items": [{"id": i, "statistics": {"viewCount": str(self.views(i))}} for i in ids]}
        return {"items": []}


def test_viewer_interest_is_measured_and_given_to_the_writer(home, monkeypatch):
    yt = FakeYT(lambda i: 2_000_000 if i.startswith("black hole") else 300_000)
    cfg = {"growth": {"interest_subjects": ["black hole", "neutron star", "Mars"]}}
    got = growth.measure_interest(cfg, yt=yt)
    assert got == {"black hole": 2_000_000, "neutron star": 300_000, "Mars": 300_000}
    block = growth.interest_block()
    assert block.index("black hole 2.0M") < block.index("neutron star 300K")
    assert growth.measure_interest(cfg, yt=yt) == {}  # measured again only after interest_every_days


def test_gold_mines_also_search_formats_from_other_niches(monkeypatch):
    yt = FakeYT(lambda i: 0)
    monkeypatch.setattr("autotube.uploader.channel_id", lambda: "me")
    growth.find_gold_mines({"growth": {"gold_searches": ["ISRO mission"]}}, yt)
    assert yt.queries[0] == "ISRO mission" and "what happened when" in yt.queries


# ---------------------------------------------------------------- thumbnails

def test_cover_text_keeps_to_four_words():
    assert thumbnail.fewer_words("BRAHMOS: HARD TO STOP AT ALL") == "BRAHMOS: HARD TO STOP"
    assert thumbnail.fewer_words("REAL GOLD") == "REAL GOLD"
    assert len(thumbnail.fewer_words("HOW WEBB SEES THE FIRST GALAXIES", 3).split()) == 3


def test_the_accent_contrasts_with_the_photo(tmp_path):
    blue = tmp_path / "blue.jpg"
    Image.new("RGB", (64, 36), (20, 60, 200)).save(blue)
    w = thumbnail.contrast_accents(blue)
    assert max(w, key=w.get) in ("#FF8A00", "#FFD400") and w["#00C2FF"] < 0.5
    grey = tmp_path / "grey.jpg"
    Image.new("RGB", (64, 36), (90, 90, 90)).save(grey)
    assert set(thumbnail.contrast_accents(grey).values()) == {1.0}


@pytest.mark.parametrize("layout", ["arrow", "spotlight"])
@pytest.mark.parametrize("size", [(1280, 720), (1080, 1920)])
def test_the_new_layouts_render_and_read_at_18_percent(tmp_path, layout, size):
    photo = tmp_path / "p.jpg"
    img = Image.new("RGB", (640, 360), (5, 5, 15))
    img.paste((230, 200, 150), (400, 200, 470, 260))  # the "subject"
    img.save(photo)
    out = thumbnail.make_thumbnail(photo, "REAL GOLD", tmp_path / f"{layout}.jpg", font_path=FONT, size=size,
                                   layout=layout)
    assert Image.open(out).size == size
    assert thumbnail.readable_at_18()


def test_tiny_text_fails_the_18_percent_rule():
    assert not thumbnail.readable_at_18(40) and thumbnail.readable_at_18(80)


def test_each_cover_kind_gets_its_text_and_layout():
    s = _script()
    assert pipeline.cover_for_kind("scale", s) == ("scale", "13.5 BILLION YEARS", "outline")
    assert pipeline.cover_for_kind("mystery", s) == ("mystery", "THIS SHOULDN'T EXIST", "spotlight")
    assert pipeline.cover_for_kind("arrow", s) == ("arrow", "WEBB SEES THE PAST", "arrow")
    plain = _script(thumbnail_text_options=["WEBB SEES THE PAST"])
    assert pipeline.cover_for_kind("scale", plain) == ("plain", "WEBB SEES THE PAST", None)


# ---------------------------------------------------------------- viral checklist, sayings, ranking

class FakeWriter:
    def __init__(self, ticked):
        self.backend = self
        self.ticked = ticked

    def json_call(self, messages, schema, cls, **kw):
        return cls(ticked=self.ticked + ["not-a-box"], missing_fix="Name Webb's real temperature."), ""


def test_the_viral_checklist_counts_real_boxes_only():
    r = scriptcheck.viral_check(FakeWriter(["curiosity", "specific", "curiosity"]), _script(), "Webb")
    assert r == {"ran": True, "ticked": ["curiosity", "specific"], "score": 2, "fix": "Name Webb's real temperature."}
    assert len(scriptcheck.VIRAL_BOXES) == 9


def test_sayings_rotate_and_can_be_off(home):
    pipe = pipeline.Pipeline.__new__(pipeline.Pipeline)
    pipe.cfg = {"channel": {"sayings": ["A", "B", "C"], "sayings_every": 1}}
    said = [pipe._saying(random.Random(i)) for i in range(6)]
    assert all(said) and all(a != b for a, b in zip(said, said[1:]))
    pipe.cfg = {"channel": {"sayings": ["A"], "sayings_every": 0}}
    assert pipe._saying() == ""


def test_viral_ranking_compares_with_the_usual_for_the_format():
    data = {"views_by_id": {"x": 4200, "y": 50}, "usual_views": {"short": 1000.0}}
    assert insights.viral_ranking({"youtube_id": "x", "format": "short"}, data) == 4.2
    assert insights.viral_ranking({"youtube_id": "x", "format": "long"}, data) is None
    assert insights.viral_ranking({"youtube_id": None, "format": "short"}, data) is None
    vids = [{"seconds": 40, "views": v} for v in (10, 30, 20)] + [{"seconds": 600, "views": 5}]
    assert insights.usual_views(vids) == {"short": 20.0}


# ---------------------------------------------------------------- outro lines

def _pipe(**channel):
    pipe = pipeline.Pipeline.__new__(pipeline.Pipeline)
    pipe.cfg = {"channel": channel}
    return pipe


def test_space_only_outros_stay_in_space_videos(home):
    pipe = _pipe(outros=[{"text": "The universe isn't done surprising us.", "pillars": ["Space & ISRO Missions"]},
                         "Keep looking up."], outro_every=1)
    for i in range(5):
        assert pipe.add_outro(_script(title="Tejas Is Unstable"), random.Random(i), pillar="Fighter Jets & Aircraft") \
            == "Keep looking up."
    said = {pipe.add_outro(_script(), random.Random(i), pillar="Space & ISRO Missions") for i in range(8)}
    assert "The universe isn't done surprising us." in said


def test_the_viewer_name_goes_into_posts_polls_replies_and_milestones(home, monkeypatch):
    cfg = {"channel": {"viewer_name": "Horizon Crew", "pillars": [{"name": "Engines & Propulsion"},
                                                                  {"name": "Space & ISRO Missions"}]}}
    rule = llm.viewer_name_rule(cfg, "poll")
    assert '"Horizon Crew"' in rule and "one poll in 4" in rule
    assert llm.viewer_name_rule({"channel": {"viewer_name": ""}}, "poll") == ""
    assert llm.topic_areas(cfg) == "Engines & Propulsion, Space & ISRO Missions"
    monkeypatch.setattr(growth, "_now", lambda: dt.datetime(2026, 12, 20, 12))
    growth.check_milestone(cfg, subscribers=90, upcoming=[])
    post = growth.check_milestone(cfg, subscribers=120, upcoming=["How a scramjet works"])
    assert "Thank you, Horizon Crew, for watching" in post["text"]


def test_the_old_all_space_starter_topics_leave_the_queue(home):
    pipeline.TOPICS_FILE.write_text(
        "short: Mine first\n"
        "short: Every time Apollo almost failed || close calls || Space Missions & Exploration\n"
        "short: How a rocket lands itself || guidance || Future Science & Technology\n"
        "short: How a rocket lands itself || my own angle || Space & ISRO Missions\n", encoding="utf-8")
    assert skycal.drop_old_starter() == 2
    assert pipeline.TOPICS_FILE.read_text(encoding="utf-8").splitlines() == [
        "short: Mine first", "short: How a rocket lands itself || my own angle || Space & ISRO Missions"]


def test_the_calendar_and_starters_mix_defence_and_space():
    pillars = {e[-1] for e in skycal.ANNUAL + skycal.ANNIVERSARIES} | {e[2] for e in skycal.STARTER}
    assert pillars <= {skycal.ENGINES, skycal.JETS, skycal.MISSILES, skycal.NAVY, skycal.SPACE}
    assert sum(e[2] == skycal.SPACE for e in skycal.STARTER) == 3 and len(skycal.STARTER) == 10
    assert [e["name"] for e in skycal.upcoming(dt.date(2027, 10, 5), 10)] == ["Air Force Day"]
    assert [e["name"] for e in skycal.upcoming(dt.date(2027, 1, 12), 10)] == ["Army Day"]


def test_an_outro_is_spoken_after_the_last_line_and_rotates(home):
    lines = ["Keep looking up.", "That's one more secret the sky gave up.", "Now you know why. Next time, we find out how."]
    pipe = _pipe(outros=lines, outro_every=1)
    said = []
    for i in range(6):
        s = _script(title="Why Webb Is Gold")
        said.append(pipe.add_outro(s, random.Random(i)))
        assert s.scenes[-1].narration == "Webb is colder than Pluto. " + said[-1]
        assert s.packaging["outro"] == said[-1]
    assert all(a != b for a, b in zip(said, said[1:]))
    s = _script(title="Why Webb Is Gold")
    s.scenes[-1].narration += " Keep looking up."
    assert pipe.add_outro(s) == ""  # never twice


def test_the_why_outro_only_follows_a_why_title(home):
    pipe = _pipe(outros=["Now you know why. Next time, we find out how."], outro_every=1)
    assert pipe.add_outro(_script(title="Webb Sees the First Galaxies")) == ""
    assert pipe.add_outro(_script(title="Why Webb Sees the Past")).startswith("Now you know why")


def test_outros_come_on_about_one_video_in_three_and_can_be_off():
    pipe = _pipe(outros=["Keep looking up."], outro_every=3)
    due = sum(pipe._outro_due(random.Random(i)) for i in range(300))
    assert 70 < due < 130
    assert not any(_pipe(outros=["Keep looking up."], outro_every=0)._outro_due(random.Random(i)) for i in range(50))
    assert not _pipe(outros=[], outro_every=1)._outro_due()
    from autotube.config import DEFAULTS
    assert len(DEFAULTS["channel"]["outros"]) == 6 and DEFAULTS["channel"]["outro_every"] == 3
