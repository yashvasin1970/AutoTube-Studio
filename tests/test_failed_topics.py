"""A video that fails to finish: the first time its topic goes back to the top of topics.txt (the next try continues
it); the second time its tries are deleted and the topic goes to the end of topics.txt, to be made again from
scratch; a topic that keeps failing that way is dropped."""
import datetime as dt

import pytest

from autotube import history, making, pipeline
from autotube.pipeline import Pipeline

LINE = "short: Why octopuses have three hearts || the blue blood angle || Ocean"
OTHER = "short: How tides work || the moon's pull || Ocean"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "history.db")
    monkeypatch.setattr(pipeline, "TOPICS_FILE", tmp_path / "topics.txt")
    monkeypatch.setattr(pipeline, "data_home", lambda: tmp_path)
    monkeypatch.setattr(making, "data_home", lambda: tmp_path)
    history.init()
    (tmp_path / "topics.txt").write_text(OTHER + "\n", encoding="utf-8")
    return tmp_path


def make_pipeline(**failed_videos) -> Pipeline:
    p = Pipeline.__new__(Pipeline)
    p.cfg = {"failed_videos": failed_videos} if failed_videos else {}
    return p


def failed_try(home, line=LINE, status="failed") -> int:
    vid = history.add(created_at=dt.datetime.now().isoformat(timespec="seconds"), format="short",
                      topic="Why octopuses have three hearts", status=status, topic_line=line)
    folder = home / "output" / f"video-{vid}"
    folder.mkdir(parents=True)
    (folder / "script.json").write_text("{}", encoding="utf-8")
    (home / "work" / folder.name).mkdir(parents=True)
    making.folder_of(vid).mkdir(parents=True)
    history.update(vid, folder=str(folder))
    return vid


def topics(home) -> list[str]:
    return [t for t in (home / "topics.txt").read_text(encoding="utf-8").splitlines() if t.strip()]


def test_the_first_failure_puts_the_topic_back_on_top(home):
    vid = failed_try(home)
    assert make_pipeline()._give_back(vid, LINE, "boom") == "back"
    assert topics(home) == [LINE, OTHER]
    assert history.get(vid)  # kept: the next try continues it


def test_the_second_failure_deletes_both_tries_and_sends_the_topic_to_the_end(home):
    p = make_pipeline()
    first = failed_try(home)
    p._give_back(first, LINE, "boom")
    pipeline.Pipeline._pop_queue("short")  # the next try takes it back out of topics.txt
    second = failed_try(home)
    assert p._give_back(second, LINE, "boom again") == "requeued"
    assert topics(home) == [OTHER, LINE]

    p.forget_tries([*p.failed_tries(second, LINE), history.get(second)], keep_making=second)
    assert history.get(first) is None and history.get(second) is None
    for vid in (first, second):
        assert not (home / "output" / f"video-{vid}").exists()
        assert not (home / "work" / f"video-{vid}").exists()
    assert not making.folder_of(first).exists()
    assert making.folder_of(second).exists()  # so AutoTube Studio can still say what happened


def test_other_topics_and_old_failures_dont_count(home):
    p = make_pipeline()
    failed_try(home, line=OTHER)
    old = failed_try(home)
    history.update(old, created_at=(dt.datetime.now() - dt.timedelta(days=10)).isoformat(timespec="seconds"))
    vid = failed_try(home)
    assert p._give_back(vid, LINE, "boom") == "back"


def test_a_topic_that_keeps_failing_is_dropped(home):
    p = make_pipeline(delete_after_failures=2, max_requeues=1)
    a = failed_try(home)
    b = failed_try(home)
    assert p._give_back(b, LINE, "x") == "requeued"
    p.forget_tries([history.get(a), history.get(b)])
    pipeline.Pipeline._pop_queue("short")  # OTHER
    assert pipeline.Pipeline._pop_queue("short")[3] == LINE
    c = failed_try(home)
    assert p._give_back(c, LINE, "x") == "back"
    pipeline.Pipeline._pop_queue("short")  # the next try takes it again
    d = failed_try(home)
    assert p._give_back(d, LINE, "x") == "dropped"
    assert LINE not in topics(home)


def test_a_success_starts_the_topic_with_a_clean_slate(home):
    pipeline._save_requeue_ledger({LINE.casefold(): 2})
    ledger = pipeline._requeue_ledger()
    ledger.pop(LINE.strip().casefold(), None)  # what run() does when the video finishes
    pipeline._save_requeue_ledger(ledger)
    a, b = failed_try(home), failed_try(home)
    assert make_pipeline(max_requeues=2)._give_back(b, LINE, "x") == "requeued"
    assert history.get(a)


def test_off_keeps_the_old_behaviour(home):
    p = make_pipeline(delete_after_failures=0)
    failed_try(home)
    vid = failed_try(home)
    assert p._give_back(vid, LINE, "x") == "back"


def test_a_video_cut_off_twice_is_deleted_and_requeued(home, monkeypatch):
    monkeypatch.setattr(pipeline, "_alive", lambda pid: False)
    first = failed_try(home)
    running = failed_try(home, status="running")
    history.update(running, pid=999999)
    assert make_pipeline().mark_interrupted() == 1
    assert history.get(first) is None and history.get(running) is None
    assert topics(home) == [OTHER, LINE]
    assert making.folder_of(running).exists() and not making.folder_of(first).exists()


def test_requeue_doesnt_add_a_topic_twice(home):
    assert pipeline.requeue(LINE) is True
    assert pipeline.requeue(LINE) is False
    assert topics(home) == [OTHER, LINE]
