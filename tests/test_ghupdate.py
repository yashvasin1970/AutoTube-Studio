"""AutoTube updates itself from GitHub between videos: new files in, your settings kept, local changes never lost,
a version that doesn't load skipped."""
import datetime as dt
import json

import pytest

from autotube import ghupdate

SHA1, SHA2 = "a" * 40, "b" * 40
V1 = {"main.py": b"print(1)\n", "autotube/x.py": b"X = 1\n", "autotube/old.py": b"OLD = 1\n",
      "config.yaml": b"from: github\n", "assets/music/.gitkeep": b"", "assets/music/song.mp3": b"no"}
V2 = {"main.py": b"print(2)\n", "autotube/x.py": b"X = 2\n", "autotube/new.py": b"NEW = 1\n",
      "config.yaml": b"from: github 2\n", ".claude/skills/yt-a/SKILL.md": b"skill\n"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    root, home = tmp_path / "app", tmp_path / "home"
    root.mkdir()
    home.mkdir()
    monkeypatch.setattr(ghupdate, "data_home", lambda: home)
    (root / "config.yaml").write_text("mine: true\n")
    (root / ".env").write_text("KEY=secret\n")
    remote = {"sha": SHA1, "files": V1, "loads": True, "load_checks": 0}
    monkeypatch.setattr(ghupdate, "latest_version", lambda cfg: remote["sha"])
    monkeypatch.setattr(ghupdate, "download", lambda cfg, sha: dict(remote["files"]))

    def loads(files, r):
        remote["load_checks"] += 1
        return (True, "") if remote["loads"] else (False, "SyntaxError: bad")
    monkeypatch.setattr(ghupdate, "_loads", loads)
    return root, remote


def run(root, minutes=0):
    return ghupdate.check({}, root=root, force=True, now=dt.datetime(2026, 12, 15, 10, minutes))


def test_installs_the_new_version_and_keeps_your_settings(app):
    root, remote = app
    assert run(root).startswith("installed")
    assert (root / "autotube/x.py").read_bytes() == b"X = 1\n"
    assert (root / "config.yaml").read_text() == "mine: true\n"
    assert (root / ".env").read_text() == "KEY=secret\n"
    assert not (root / "assets/music/song.mp3").exists()
    assert json.loads((root / ghupdate.MANIFEST).read_text())["sha"] == SHA1
    assert run(root) == "up to date"

    remote.update(sha=SHA2, files=V2)
    assert run(root).startswith("installed")
    assert (root / "autotube/x.py").read_bytes() == b"X = 2\n"
    assert (root / ".claude/skills/yt-a/SKILL.md").exists()
    assert not (root / "autotube/old.py").exists()  # dropped upstream
    assert (root / "config.yaml").read_text() == "mine: true\n"


def test_a_file_changed_on_this_pc_is_never_overwritten(app):
    root, remote = app
    run(root)
    (root / "autotube/x.py").write_bytes(b"X = 'my fix'\n")
    remote.update(sha=SHA2, files=V2)
    assert run(root).startswith("skipped: changed on this PC: autotube/x.py")
    assert (root / "autotube/x.py").read_bytes() == b"X = 'my fix'\n"
    assert json.loads((root / ghupdate.MANIFEST).read_text())["sha"] == SHA1


def test_a_version_that_doesnt_load_is_skipped_until_a_newer_one(app):
    root, remote = app
    run(root)
    remote.update(sha=SHA2, files=V2, loads=False)
    assert run(root).startswith("skipped: doesn't load")
    assert (root / "autotube/x.py").read_bytes() == b"X = 1\n"
    checks = remote["load_checks"]
    assert run(root).startswith("skipped")
    assert remote["load_checks"] == checks  # not downloaded and checked again


def test_a_folder_already_on_that_version_is_just_noted(app):
    root, remote = app
    for rel, data in V1.items():
        if ghupdate.managed(rel):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(data)
    assert run(root) == "up to date"
    assert remote["load_checks"] == 0
    assert json.loads((root / ghupdate.MANIFEST).read_text())["sha"] == SHA1


def test_asks_github_only_every_few_hours(app):
    root, _ = app
    t = dt.datetime(2026, 12, 15, 10, 0)
    assert ghupdate.check({}, root=root, now=t).startswith("installed")
    assert ghupdate.check({}, root=root, now=t + dt.timedelta(hours=1)) == "not yet"
    assert ghupdate.check({}, root=root, now=t + dt.timedelta(hours=7)) == "up to date"


def test_off_for_a_git_clone_or_when_switched_off(app):
    root, _ = app
    assert ghupdate.check({"updates": {"from_github": False}}, root=root) == "off"
    (root / ".git").mkdir()
    assert run(root).startswith("off")
    assert not (root / "main.py").exists()


def test_offline_is_not_an_error(app, monkeypatch):
    root, _ = app

    def offline(cfg):
        raise OSError("no internet")
    monkeypatch.setattr(ghupdate, "latest_version", offline)
    assert run(root).startswith("failed")


def test_never_touches_the_real_folder_in_tests():
    assert ghupdate.check({}) == "off: tests"
