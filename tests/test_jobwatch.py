"""A stuck video (no progress for autopilot.stuck_minutes) is stopped, noted and tried again later; a slow one that
keeps making progress is left alone."""
import datetime as dt
import json
import sys
import threading
import time

from autotube import autopilot, jobwatch
from autotube.utils import log, run

FAST = dict(poll=0.1, grace=1.0)
SECOND = 1 / 60  # stuck_minutes for one second


def test_a_normal_video_returns_its_outcome():
    assert autopilot._run_watched(lambda item: True, {}, 1, **FAST) is True
    assert autopilot._run_watched(lambda item: autopilot.BUSY, {}, 1, **FAST) == autopilot.BUSY


def test_off_runs_it_directly():
    assert autopilot._run_watched(lambda item: threading.current_thread().name, {}, 0) == "MainThread"


def test_stuck_on_a_program_stops_it_and_the_video_fails_normally():
    def job(item):
        try:
            run([sys.executable, "-c", "import time; time.sleep(120)"])
        except RuntimeError:
            return False
        return True

    started = time.monotonic()
    assert autopilot._run_watched(job, {}, SECOND, **FAST) is False
    assert time.monotonic() - started < 30


def test_stuck_inside_python_asks_for_a_fresh_autopilot(caplog):
    never = threading.Event()
    assert autopilot._run_watched(lambda item: never.wait(), {}, SECOND, **FAST) == autopilot.STUCK
    assert "stuck" in caplog.text and "never.wait" in caplog.text  # where it was waiting is in the log
    never.set()


def test_a_slow_video_that_keeps_going_is_left_alone():
    def job(item):
        for i in range(15):
            log.info("step %d", i)
            time.sleep(0.2)
        return True

    assert autopilot._run_watched(job, {}, SECOND * 1.5, **FAST) is True


def test_progress_from_the_pipeline_counts(monkeypatch):
    def job(item):
        for i in range(15):
            jobwatch.beat(f"Rendering shot {i}")
            time.sleep(0.2)
        return True

    assert autopilot._run_watched(job, {}, SECOND * 1.5, **FAST) is True


def test_the_autopilot_counts_a_stuck_video_as_a_failed_try(tmp_path, monkeypatch):
    now = dt.datetime.now()
    when = (now - dt.timedelta(minutes=5)).strftime("%H:%M")
    cfg = {"autopilot": {"schedule": [{"time": when, "format": "short"}], "catch_up_hours": 24,
                         "retry_failed_after_minutes": 20, "busy_retry_hours": 4, "stay_awake": False},
           "updates": {"from_github": False}}
    monkeypatch.setattr(autopilot, "data_home", lambda: tmp_path)
    monkeypatch.setattr(autopilot, "load_config", lambda: cfg)
    monkeypatch.setattr(autopilot.computers, "my_schedule", lambda c: c["autopilot"]["schedule"])
    monkeypatch.setattr(autopilot.computers, "keep_writing_notes", lambda *a: None)
    monkeypatch.setattr(autopilot, "_wait_for_internet", lambda stop: True)
    monkeypatch.setattr(autopilot, "system_awake", lambda on: None)
    monkeypatch.setattr(autopilot, "_run_watched", lambda execute, item, minutes: autopilot.STUCK)
    import autotube.phonesync as phonesync
    monkeypatch.setattr(phonesync, "start", lambda *a: None)
    (tmp_path / autopilot.STATE_FILE).write_text(json.dumps({"slots": {}}))

    assert autopilot.run_forever(execute=lambda item: True, restart_on_update=False) == autopilot.STUCK
    slots = json.loads((tmp_path / autopilot.STATE_FILE).read_text())["slots"]
    (rec,) = slots.values()
    assert rec["result"] == "failed" and rec["stuck"] == 1 and rec["retry_at"]  # tried again later, like a failure
    assert (tmp_path / autopilot.HANDOVER_FILE).exists()

    called = []
    (tmp_path / autopilot.STATE_FILE).write_text(json.dumps({"slots": {}}))
    assert autopilot.run_forever(execute=lambda item: True, on_stuck=lambda: called.append(1)) is None
    assert called == [1]  # AutoTube Studio restarts itself instead
