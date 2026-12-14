"""Self-heal fixes a full disk, missing packages, broken cached files, an unreadable config.yaml and a crashed
autopilot, and leaves everything else alone."""
import os
import subprocess
import time
import types

import pytest
import yaml

from autotube import autopilot, config, selfheal, updates


def _touch(path, size=10, age_s=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = time.time() - age_s
    os.utime(path, (t, t))
    os.utime(path.parent, (t, t))
    return path


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(selfheal, "data_home", lambda: tmp_path)
    return tmp_path


def test_disk_full_frees_old_work_and_cache(home):
    mb = 1024 ** 2
    old = _touch(home / "work/v1/shots/shot_0001.mp4", mb, age_s=7200)
    running = _touch(home / "work/v2/shots/shot_0001.mp4", mb)  # the video that just failed stays
    a = _touch(home / "cache/clips/a.mp4", 2 * mb, age_s=300)
    b = _touch(home / "cache/voice/b.wav", 2 * mb, age_s=200)
    c = _touch(home / "cache/clips/c.mp4", 2 * mb, age_s=100)
    done = selfheal.heal(OSError(28, "No space left on device"), {}, root=home)
    assert done and "disk space" in done[0]
    assert not old.exists() and running.exists()
    assert not a.exists() and not b.exists() and c.exists()  # about half the cache, least-used first


def test_broken_cached_file_named_in_the_error_is_deleted(home):
    bad = _touch(home / "cache/clips/nasa_123.mp4")
    good = _touch(home / "cache/clips/nasa_456.mp4")
    outside = _touch(home / "output/video.mp4")
    err = RuntimeError(f"ffmpeg failed on {bad}: moov atom not found (also read {outside})")
    done = selfheal.heal(err, {}, root=home)
    assert done == ["deleted a broken cached file (nasa_123.mp4)"]
    assert not bad.exists() and good.exists() and outside.exists()


def test_missing_package_installs_requirements_once_an_hour(home, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd) or types.SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    done = selfheal.heal(ModuleNotFoundError("No module named 'edge_tts'"), {})
    assert done == ["installed the missing package (edge_tts)"]
    assert calls and calls[0][1:4] == ["-m", "pip", "install"]
    assert selfheal.heal(ModuleNotFoundError("No module named 'edge_tts'"), {}) == []  # not again within the hour
    assert len(calls) == 1


def test_nothing_to_fix_or_switched_off(home):
    bad = _touch(home / "cache/clips/x.mp4")
    assert selfheal.heal(RuntimeError("The script came back empty."), {}) == []
    assert selfheal.heal(RuntimeError(f"{bad}: moov atom not found"), {"self_heal": False}) == []
    assert bad.exists()


def test_unreadable_config_uses_the_last_good_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_last_good", lambda: tmp_path / "home" / "config.last_good.yaml")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("channel:\n  name: Beyond Horizon\n", encoding="utf-8")
    assert config._read_settings(cfg_file, last_good=True)["channel"]["name"] == "Beyond Horizon"
    broken = "channel:\n  name: Beyond Horizon\n   bad: [\n"
    cfg_file.write_text(broken, encoding="utf-8")
    assert config._read_settings(cfg_file, last_good=True)["channel"]["name"] == "Beyond Horizon"
    assert cfg_file.read_text(encoding="utf-8") == broken  # the user's file is left as it is
    with pytest.raises(yaml.YAMLError):  # a config file named on purpose gets no stand-in
        config._read_settings(cfg_file, last_good=False)
    cfg_file.write_text("self_heal: false\n" + broken, encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        config._read_settings(cfg_file, last_good=True)


def test_autopilot_retries_sooner_after_a_fix(monkeypatch):
    import autotube.pipeline as pipeline

    class Boom:
        def __init__(self, cfg):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(pipeline, "Pipeline", Boom)
    monkeypatch.setattr(autopilot, "load_config", lambda: {})
    monkeypatch.setattr(selfheal, "heal", lambda exc, cfg: ["freed 300 MB of disk space"])
    assert autopilot._default_execute({"format": "short"}) == autopilot.BUSY
    monkeypatch.setattr(selfheal, "heal", lambda exc, cfg: [])
    assert autopilot._default_execute({"format": "short"}) is False


def test_update_needing_a_package_gets_it(tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text("v2", encoding="utf-8")
    w = updates.Watcher(settle=0, root=tmp_path, version="old")
    results = iter([(False, "ModuleNotFoundError: No module named 'pydub'"), (True, "")])
    monkeypatch.setattr(updates, "loads_ok", lambda root=None: next(results))
    monkeypatch.setattr(updates, "self_heal_on", lambda: True)
    installed = []
    monkeypatch.setattr(selfheal, "install_requirements", lambda root=None, force=False: installed.append(force) or True)
    assert w.ready() is False  # first sight of the new code: wait for it to settle
    assert w.ready() is True
    assert installed == [True]


def test_autopilot_starts_again_after_a_crash(monkeypatch):
    import main

    runs = iter([RuntimeError("boom"), None])

    def run_forever(**kw):
        r = next(runs)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(autopilot, "run_forever", run_forever)
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(selfheal, "heal", lambda exc, cfg: [])
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert main.cmd_autopilot(types.SimpleNamespace(handover=False)) == 0
