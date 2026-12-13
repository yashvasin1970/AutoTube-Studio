"""upload.review_before_publish: held private drafts wait for the Approve button, which schedules them."""
from types import SimpleNamespace

import pytest

from autotube import history
from autotube import pipeline as pl

SLOT = "2026-12-14T14:30:00Z"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "history.db")
    history.init()
    return history


def _draft(db, **kw):
    row = dict(created_at="2026-12-13T09:00:00", format="short", title="Why Voyager is still talking",
               status="uploaded", youtube_id="abc123", error=pl.APPROVAL_NOTE)
    row.update(kw)
    return db.add(**row)


def _pipe(slot=SLOT):
    return SimpleNamespace(short_publish_at=lambda fmt: slot)


def test_waiting_draft_is_left_alone_by_auto_scheduling():
    # schedule_drafts skips every "Not scheduled" row: only you can let it out
    assert "Not scheduled" in pl.APPROVAL_NOTE


def test_approve_schedules_and_clears_the_note(db, monkeypatch):
    calls = []
    monkeypatch.setattr(pl.uploader, "schedule", lambda yid, at: calls.append((yid, at)) or True)
    vid = _draft(db)
    assert pl.Pipeline.approve(_pipe(), vid) == SLOT
    assert calls == [("abc123", SLOT)]
    row = db.get(vid)
    assert row["publish_at"] == SLOT and not row["error"]
    # a second click changes nothing and doesn't call YouTube again
    assert pl.Pipeline.approve(_pipe(), vid) == SLOT and len(calls) == 1


def test_approve_when_you_already_published_it(db, monkeypatch):
    monkeypatch.setattr(pl.uploader, "schedule", lambda yid, at: False)
    vid = _draft(db)
    assert pl.Pipeline.approve(_pipe(), vid) == "by-you"
    assert db.get(vid)["publish_at"] == "by-you"


def test_approve_refuses_what_isnt_a_draft_on_youtube(db, monkeypatch):
    monkeypatch.setattr(pl.uploader, "schedule", lambda yid, at: pytest.fail("must not call YouTube"))
    with pytest.raises(ValueError):
        pl.Pipeline.approve(_pipe(), _draft(db, status="rendered", youtube_id=None))
    with pytest.raises(ValueError):  # no publish times for this format
        pl.Pipeline.approve(_pipe(slot=None), _draft(db))


def test_dashboard_approve_endpoint(monkeypatch):
    from autotube import dashboard

    class FakePipe:
        def __init__(self, cfg):
            pass

        def approve(self, vid):
            if vid == 2:
                raise ValueError("Only a video that is already on YouTube as a private draft can be approved.")
            return SLOT if vid == 1 else "by-you"

    monkeypatch.setattr(dashboard, "Pipeline", FakePipe)
    monkeypatch.setattr(dashboard, "load_config", lambda: {})
    client, H = dashboard.app.test_client(), {"X-AutoTube": "1"}  # what Studio sends
    assert client.post("/api/approve/1").status_code == 403  # other websites can't approve
    assert client.post("/api/approve/1", headers=H).get_json() == {"ok": True, "publish_at": SLOT}
    assert client.post("/api/approve/3", headers=H).get_json() == {"ok": True, "publish_at": None}
    r = client.post("/api/approve/2", headers=H).get_json()
    assert r["ok"] is False and "private draft" in r["error"]
