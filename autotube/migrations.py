"""One-time edits to this PC's config.yaml.

Updates from GitHub never overwrite config.yaml (it holds this PC's own settings, see ghupdate.py), so a change the
user asked for that lives in config.yaml would never reach the PC. A migration here makes that one change once:
it backs the file up first (<data home>/config.before-<id>.yaml), edits only the parts it names, keeps every other
line and comment as it is, and checks the result still loads; if anything looks wrong it puts the file back and
leaves it alone. Each migration runs once per PC (recorded in <data home>/config_migrations.json).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Callable

import yaml

from .utils import ROOT, data_home, log

DEFENCE_ID = "2026-12-16-defence-niche"

# 16 Dec 2026, at the user's request after the vidIQ channel audit (views up 9x in 30 days, all from jet, engine and
# missile Shorts; space, animal and nature Shorts mostly under 30 views): one niche, Indian aerospace and defence.
DEFENCE_CHANNEL = '''  audience: "viewers in India and around the world, mostly men aged 25-44, who follow Indian aerospace and defence technology: fighter jets, jet and scramjet engines, missiles, warships, submarines and the engineering behind them"
  tone: "confident, cinematic and clear: open with one specific number or surprising fact, explain the engineering with verified evidence and simple comparisons, factual and respectful, never jingoistic and never mocking another country"
  # Indian aerospace & defence technology since 16 Dec 2026 (vidIQ audit: views up 9x in 30 days, all from jet,
  # engine and missile Shorts; space, animal and nature Shorts mostly got under 30 views). One niche: no animals.
  # Set by AutoTube's update; the file as it was is kept as config.before-2026-12-16-defence-niche.yaml in the
  # AutoTube data folder. category_id: 27 = Education, 28 = Science & Technology
  pillars:
    - name: "Engines & Propulsion"
      description: "How India's engines actually work and what makes them hard to build: scramjets, ramjets, jet engines (Kaveri, the Tejas and AMCA engines), rocket engines and hypersonic propulsion. One mechanism per video, with its real numbers."
      category_id: 28
      fallback_visuals: ["jet engine test", "rocket engine test", "afterburner", "hypersonic missile", "engine turbine"]
      short_seconds: 50
      follow_text: "Follow for Indian aerospace tech"
      weight: 2                    # the channel's two best Shorts are scramjet engines (1.5K and 1.4K views)
      short_style: footage
      providers: ["commons", "pixabay", "pexels", "nasa"]
      series: "Engine Files"
      playlist_title: "Engines & Propulsion"
      playlist_description: "Scramjets, jet engines and rocket engines: how India's propulsion actually works."
    - name: "Fighter Jets & Aircraft"
      description: "The engineering behind Indian military aircraft: Tejas, AMCA, Su-30MKI, Rafale in Indian service, helicopters and drones. Why a design choice was made, what it costs and what it makes possible."
      category_id: 28
      fallback_visuals: ["fighter jet takeoff", "fighter jet cockpit", "jet formation flight", "aircraft carrier jet", "military drone"]
      short_seconds: 50
      follow_text: "Follow for Indian aerospace tech"
      weight: 2                    # Tejas and stealth-fighter videos are the channel's next best
      short_style: footage
      providers: ["commons", "pixabay", "pexels"]
      series: "Jet Files"
      playlist_title: "Fighter Jets & Aircraft"
      playlist_description: "Tejas, AMCA, Sukhoi and more: the engineering behind India's military aircraft."
    - name: "Missiles & Strategic Systems"
      description: "How Indian missiles and strategic systems work: BrahMos, Agni, Prithvi, Akash, air-breathing and hypersonic missiles, MIRVs and air defence. The physics and engineering, from public sources only, never operational or targeting detail."
      category_id: 28
      fallback_visuals: ["missile launch", "missile test", "air defence system", "launch vehicle", "radar dish"]
      short_seconds: 50
      follow_text: "Follow for Indian aerospace tech"
      weight: 2
      short_style: footage
      providers: ["commons", "pixabay", "pexels"]
      series: "Missile Files"
      playlist_title: "Missiles & Strategic Systems"
      playlist_description: "BrahMos, Agni and more: how India's missiles work, explained from public sources."
    - name: "Navy & Launch Vehicles"
      description: "The engineering of Indian warships, submarines and carriers (INS Vikrant, INS Arihant), and of ISRO's launch vehicles and Gaganyaan where it is hardware and propulsion, not astronomy."
      category_id: 28
      fallback_visuals: ["aircraft carrier", "warship at sea", "submarine surfacing", "rocket launch", "naval helicopter"]
      short_seconds: 50
      follow_text: "Follow for Indian aerospace tech"
      weight: 1
      short_style: footage
      providers: ["commons", "nasa", "pixabay", "pexels"]
      series: "Sea & Launch Files"
      playlist_title: "Navy & Launch Vehicles"
      playlist_description: "Carriers, submarines and rockets: the engineering behind India's navy and launch vehicles."
'''
NEWS_SEARCHES = ["DRDO test", "Tejas Mk1A", "AMCA fighter", "BrahMos", "Indian Navy commissioning", "scramjet India",
                 "HAL helicopter", "Agni missile test", "Kaveri engine", "ISRO launch vehicle"]
GOLD_SEARCHES = ["Indian defence technology", "fighter jet explained", "jet engine explained", "hypersonic missile",
                 "scramjet engine", "Indian Navy", "Tejas fighter jet"]
LONG_DAYS = "[mon, wed, fri]"
PILLAR_NAMES = ["Engines & Propulsion", "Fighter Jets & Aircraft", "Missiles & Strategic Systems",
                "Navy & Launch Vehicles"]
SPACE_ID = "2026-12-16-space-pillar"
SPACE_NAME = "Space & ISRO Missions"
# 16 Dec 2026, the user: "switch to defence ... but also make space related things". Defence stays the main niche;
# space comes back as one smaller pillar (weight 1 of 8: about one video in 8, plus the timely space events).
SPACE_PILLAR = '''    - name: "Space & ISRO Missions"
      description: "How space missions actually work, India's first: Chandrayaan, Mangalyaan, Aditya-L1 and Gaganyaan, the great missions of NASA and others (Apollo, Voyager, Webb), and the dated sky events and space mysteries viewers ask about. One mechanism or one surprising true fact per video, with its real numbers."
      category_id: 28
      fallback_visuals: ["rocket launch", "spacecraft in orbit", "moon surface", "mission control", "earth from space"]
      short_seconds: 50
      follow_text: "Follow for aerospace and space tech"
      weight: 1                    # space Shorts drew fewer views in the 16 Dec 2026 audit, so a smaller share
      short_style: footage
      providers: ["nasa", "commons", "pixabay", "pexels"]
      series: "Space Files"
      playlist_title: "Space & ISRO Missions"
      playlist_description: "Chandrayaan, Mangalyaan, Apollo and more: how space missions actually work."
'''
SPACE_AUDIENCE = ", and India's space missions"
_KEEP_KEYS = ("name", "language", "language_name")  # the channel's own identity stays as the user set it


def _record_path() -> Path:
    return data_home() / "config_migrations.json"


def _done() -> dict:
    try:
        return json.loads(_record_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember(mig_id: str, outcome: str) -> None:
    data = _done()
    data[mig_id] = outcome
    path = _record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")


def _block(text: str, key: str) -> tuple[int, int] | None:
    """Start and end offsets of a top-level `key:` block (up to the next top-level line)."""
    m = re.search(rf"^{re.escape(key)}:[^\n]*\n", text, re.M)
    if not m:
        return None
    nxt = re.compile(r"^\S[^\n]*$", re.M).search(text, m.end())  # the next line at column 0, comments too
    return m.start(), (nxt.start() if nxt else len(text))


def _flow_list(items: list[str]) -> str:
    return "[" + ", ".join(json.dumps(i) for i in items) + "]"


def _set_list(block: str, key: str, items: list[str]) -> tuple[str, bool]:
    """Replace `  key: [...]` (one line or wrapped) inside a block."""
    pat = re.compile(rf"^(\s+){re.escape(key)}:[ \t]*\[.*?\][^\n]*$", re.M | re.S)
    m = pat.search(block)
    if not m:
        return block, False
    return block[:m.start()] + f"{m.group(1)}{key}: {_flow_list(items)}" + block[m.end():], True


def defence_niche(text: str) -> tuple[str, list[str]]:
    """config.yaml's text with the defence-tech niche: the channel's audience, tone and pillars, the news and
    gold-mine searches, and long videos on Mon, Wed and Fri only. Returns the text and what changed."""
    changes: list[str] = []
    data = yaml.safe_load(text) or {}
    channel = data.get("channel") or {}

    span = _block(text, "channel")
    keep = "".join(f"  {k}: {json.dumps(channel[k], ensure_ascii=False)}\n" for k in _KEEP_KEYS if k in channel)
    new_channel = "channel:\n" + keep + DEFENCE_CHANNEL + "\n"
    if span:
        text = text[:span[0]] + new_channel + text[span[1]:]
    else:
        text = new_channel + text
    changes.append("topics: Indian aerospace and defence tech (4 pillars)")

    span = _block(text, "growth")
    if span:
        block = text[span[0]:span[1]]
        block, news = _set_list(block, "news_searches", NEWS_SEARCHES)
        block, gold = _set_list(block, "gold_searches", GOLD_SEARCHES)
        text = text[:span[0]] + block + text[span[1]:]
        if news or gold:
            changes.append("news and gold-mine searches: defence tech")

    span = _block(text, "autopilot")
    if span:
        block = text[span[0]:span[1]]
        lines = block.split("\n")
        seen_long = False
        for i, line in enumerate(lines):
            if not re.match(r"^\s*-\s*\{[^}]*\bformat:\s*long\b[^}]*\}", line):
                continue
            if not seen_long:
                seen_long = True
                if "days:" not in line:
                    lines[i] = re.sub(r"\s*\}", f", days: {LONG_DAYS} }}", line, count=1)
                    changes.append("long videos: Mon, Wed and Fri only")
            else:  # one long video on those days is the plan; further daily long slots are switched off
                indent = re.match(r"^(\s*)", line).group(1)
                lines[i] = f"{indent}# {line.strip()}   # off since 16 Dec 2026: long videos Mon, Wed, Fri only"
                changes.append("an extra daily long-video slot switched off")
        text = text[:span[0]] + "\n".join(lines) + text[span[1]:]
    return text, changes


def space_pillar(text: str) -> tuple[str, list[str]]:
    """config.yaml's text with the space pillar added after the channel's last pillar, and the audience naming
    India's space missions. A channel that already has it is left as it is."""
    data = yaml.safe_load(text) or {}
    channel = data.get("channel") or {}
    names = [p.get("name") for p in channel.get("pillars") or [] if isinstance(p, dict)]
    if SPACE_NAME in names or not names:
        return text, []
    span = _block(text, "channel")
    if not span:
        return text, []
    block = text[span[0]:span[1]]
    # the pillars list ends at the last line that's indented deeper than "  pillars:"
    lines = block.split("\n")
    start = next(i for i, line in enumerate(lines) if re.match(r"^\s+pillars:", line))
    base = len(lines[start]) - len(lines[start].lstrip())
    end = start + 1
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.strip() and len(line) - len(line.lstrip()) <= base:
            break
        if line.strip():
            end = i + 1
    lines[end:end] = SPACE_PILLAR.rstrip("\n").split("\n")
    block = "\n".join(lines)
    changes = ["a space pillar (Space & ISRO Missions, about one video in 8)"]
    audience = channel.get("audience")
    if isinstance(audience, str) and not re.search(r"\bspace\b", audience, re.I):
        m = re.search(r"^(\s+audience:\s*)(\"[^\n]*\")[ \t]*$", block, re.M)
        if m:
            new = json.dumps(audience + SPACE_AUDIENCE, ensure_ascii=False)
            block = block[:m.start(2)] + new + block[m.end(2):]
            changes.append("audience: adds India's space missions")
    return text[:span[0]] + block + text[span[1]:], changes


def _has_space(text: str) -> bool:
    try:
        pillars = ((yaml.safe_load(text) or {}).get("channel") or {}).get("pillars") or []
    except yaml.YAMLError:
        return False
    return SPACE_NAME in [p.get("name") for p in pillars if isinstance(p, dict)]


MIGRATIONS: list[tuple[str, Callable[[str], tuple[str, list[str]]]]] = [(DEFENCE_ID, defence_niche),
                                                                        (SPACE_ID, space_pillar)]


def _already_defence(text: str) -> bool:
    try:
        pillars = ((yaml.safe_load(text) or {}).get("channel") or {}).get("pillars") or []
    except yaml.YAMLError:
        return False
    names = [p.get("name") for p in pillars if isinstance(p, dict)]
    return names[:len(PILLAR_NAMES)] == PILLAR_NAMES  # the space pillar may follow (SPACE_ID)


def run(path: Path | None = None) -> list[str]:
    """Apply each migration this PC hasn't had yet. Never raises: config.yaml is left as it was on any problem."""
    path = path or ROOT / "config.yaml"
    applied: list[str] = []
    done = _done()
    for mig_id, edit in MIGRATIONS:
        if mig_id in done or not path.exists():
            continue
        try:
            before = path.read_text(encoding="utf-8")
            yaml.safe_load(before)  # a file that doesn't load now is left for the user (and self-heal)
        except (OSError, yaml.YAMLError) as exc:
            log.warning("Config update %s not applied: config.yaml can't be read (%s)", mig_id, exc)
            continue
        if (mig_id == DEFENCE_ID and _already_defence(before)) or (mig_id == SPACE_ID and _has_space(before)):
            _remember(mig_id, "already set")
            continue
        backup = data_home() / f"config.before-{mig_id}.yaml"
        try:
            after, changes = edit(before)
            loaded = yaml.safe_load(after)
            if not isinstance(loaded, dict) or (mig_id == DEFENCE_ID and not _already_defence(after)) or (
                    mig_id == SPACE_ID and not _has_space(after)):
                raise ValueError("the edited file didn't load as expected")
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(after, encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:  # noqa: BLE001
            try:
                if path.read_text(encoding="utf-8") != before:
                    path.write_text(before, encoding="utf-8")
            except OSError:
                pass
            log.warning("Config update %s not applied (%s); config.yaml is unchanged", mig_id, exc)
            _remember(mig_id, f"failed: {exc}"[:200])
            continue
        _remember(mig_id, "applied")
        applied.append(mig_id)
        log.info("Config updated (%s): %s. The previous file is kept as %s", mig_id, "; ".join(changes), backup)
    return applied
