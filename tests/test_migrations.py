"""One-time config.yaml edits (migrations.py): the defence-tech niche reaches a PC whose config.yaml updates never
overwrite, keeping every other setting and comment."""
from pathlib import Path

import yaml

from autotube import migrations

SPACE = (Path(__file__).parent / "fixtures_config_space.yaml").read_text(encoding="utf-8")


def _setup(tmp_path, monkeypatch, text):
    monkeypatch.setattr(migrations, "data_home", lambda: tmp_path / "data")
    cfg = tmp_path / "config.yaml"
    cfg.write_text(text, encoding="utf-8")
    return cfg


def test_space_config_becomes_defence(tmp_path, monkeypatch):
    cfg = _setup(tmp_path, monkeypatch, SPACE)
    assert migrations.run(cfg) == [migrations.DEFENCE_ID, migrations.SPACE_ID]
    new = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    old = yaml.safe_load(SPACE)
    assert [p["name"] for p in new["channel"]["pillars"]] == migrations.PILLAR_NAMES + [migrations.SPACE_NAME]
    assert new["channel"]["name"] == old["channel"]["name"]
    assert new["growth"]["news_searches"] == migrations.NEWS_SEARCHES
    assert new["growth"]["gold_searches"] == migrations.GOLD_SEARCHES
    longs = [s for s in new["autopilot"]["schedule"] if s["format"] == "long"]
    assert longs == [{"time": "12:00", "format": "long", "days": ["mon", "wed", "fri"]}]
    for key in ("upload", "voice", "llm", "formats", "alerts", "quality"):  # everything else untouched
        assert new[key] == old[key]
    assert "# Local times (24h)" in cfg.read_text(encoding="utf-8")  # comments kept
    backup = tmp_path / "data" / f"config.before-{migrations.DEFENCE_ID}.yaml"
    assert backup.read_text(encoding="utf-8") == SPACE
    assert migrations.run(cfg) == []  # once only


def test_extra_daily_long_slots_are_switched_off(tmp_path, monkeypatch):
    text = SPACE.replace('    - { time: "12:00", format: long }\n',
                         '    - { time: "12:00", format: long }\n    - { time: "15:00", format: long }\n')
    cfg = _setup(tmp_path, monkeypatch, text)
    migrations.run(cfg)
    sched = yaml.safe_load(cfg.read_text(encoding="utf-8"))["autopilot"]["schedule"]
    assert [s for s in sched if s["format"] == "long"] == [
        {"time": "12:00", "format": "long", "days": ["mon", "wed", "fri"]}]
    assert "# - { time: \"15:00\", format: long }" in cfg.read_text(encoding="utf-8")


def test_already_switched_config_is_left_alone(tmp_path, monkeypatch):
    current = (Path(__file__).parent.parent / "config.yaml").read_text(encoding="utf-8")
    cfg = _setup(tmp_path, monkeypatch, current)
    assert migrations.run(cfg) == []
    assert cfg.read_text(encoding="utf-8") == current


def test_unreadable_config_is_left_alone(tmp_path, monkeypatch):
    cfg = _setup(tmp_path, monkeypatch, "channel: [unclosed\n")
    assert migrations.run(cfg) == []
    assert cfg.read_text(encoding="utf-8") == "channel: [unclosed\n"


def test_a_defence_config_gets_the_space_pillar_once(tmp_path, monkeypatch):
    """16 Dec 2026: the PCs that already had the defence niche get space back as one smaller pillar."""
    current = (Path(__file__).parent.parent / "config.yaml").read_text(encoding="utf-8")
    space = current.index('    - name: "Space & ISRO Missions"')
    defence_only = current[:space] + current[current.index("\n\n", space) + 1:]
    defence_only = defence_only.replace(", and India's space missions\"", '"')
    monkeypatch.setattr(migrations, "data_home", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "config_migrations.json").write_text('{"%s": "applied"}' % migrations.DEFENCE_ID)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(defence_only, encoding="utf-8")
    assert migrations.run(cfg) == [migrations.SPACE_ID]
    new = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    pillars = new["channel"]["pillars"]
    assert [p["name"] for p in pillars] == migrations.PILLAR_NAMES + [migrations.SPACE_NAME]
    assert pillars[-1]["weight"] == 1 and pillars[-1]["series"] == "Space Files"
    assert new["channel"]["audience"].endswith("and India's space missions")
    assert cfg.read_text(encoding="utf-8") == current  # the same as the shipped example
    assert migrations.run(cfg) == []
