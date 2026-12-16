"""Timely Shorts: real dated sky events and space anniversaries, and the one-time starter batch of topics.

"Urgency or timeliness" is one of the boxes in Codie Sanchez's viral checklist (16 Dec 2026): a Short about the
Perseids lands best in the days before they peak. A few days before each event below, its topic goes to the top
of topics.txt (once per event, and at most one every ideas.timely_gap_days), so it's the next Short made. The
research and fact-check steps still verify every detail, so the angles here only point the writer the right way.

The starter batch is the ten topics adapted from "100 Viral Video Ideas" (Jon Youshaei): each takes the concept of
a video that beat its channel's average many times over and moves it into space, never its title. It is added to
the END of topics.txt once, skipping any topic the channel already made."""
from __future__ import annotations

import datetime as dt
import json

from .utils import data_home, log

MISSIONS = "Space Missions & Exploration"
MYSTERIES = "Cosmic Mysteries & Astronomy"
FUTURE = "Future Science & Technology"

# (month, day, lead days, name, topic, angle, pillar): every year
ANNUAL = [
    (1, 3, 4, "Quadrantids", "Why the Quadrantid meteors only last a few hours",
     "Their peak is unusually short because Earth crosses a narrow, young stream of dust from 2003 EH1, probably a "
     "dead comet", MYSTERIES),
    (4, 22, 4, "Lyrids", "Why people have watched the Lyrid meteors for thousands of years",
     "Comet Thatcher's dust comes back to the same point of Earth's orbit every April, so it is one of the oldest "
     "recorded meteor showers", MYSTERIES),
    (5, 6, 4, "Eta Aquariids", "How Halley's Comet gives us meteors every May",
     "Earth crosses the dust Halley's Comet left along its orbit twice a year: the Eta Aquariids in May and the "
     "Orionids in October", MYSTERIES),
    (8, 12, 5, "Perseids", "Why the Perseid meteors come back every August",
     "Earth ploughs through the dust trail of Comet Swift-Tuttle on the same dates each year, and each speck hits "
     "the air at about 59 km/s", MYSTERIES),
    (8, 23, 3, "National Space Day", "What really happened in Chandrayaan-3's last minutes before landing",
     "India marks 23 August as National Space Day for the 2023 landing near the Moon's south pole; the lander "
     "braked from orbital speed on its own, with no help from Earth", MISSIONS),
    (10, 21, 4, "Orionids", "The meteors you can see in October are pieces of Halley's Comet",
     "The Orionids are the second time each year Earth crosses Halley's Comet's dust", MYSTERIES),
    (11, 17, 4, "Leonids", "Why the Leonid meteors once fell like rain",
     "Comet Tempel-Tuttle's dust hits the air at about 71 km/s, and in years when Earth crosses a fresh trail, "
     "as in 1833 and 1966, the shower becomes a storm", MYSTERIES),
    (12, 14, 4, "Geminids", "The meteor shower that comes from an asteroid, not a comet",
     "The Geminids come from asteroid 3200 Phaethon, which sheds dust when it passes close to the Sun", MYSTERIES),
]

# (year, month, day, name, topic, angle, pillar): a launch, landing or first, remembered on round anniversaries
ANNIVERSARIES = [
    (1957, 10, 4, "Sputnik 1", "How a 58 cm metal ball started the space race",
     "Sputnik 1 only beeped, yet tracking its orbit taught scientists about the upper atmosphere", MISSIONS),
    (1961, 4, 12, "Gagarin's flight", "How Yuri Gagarin's capsule brought him home",
     "Vostok 1 had no way to land softly, so Gagarin ejected and came down by parachute", MISSIONS),
    (1969, 7, 20, "Apollo 11 landing", "The alarms that nearly stopped the first Moon landing",
     "The 1202 and 1201 computer alarms during Apollo 11's descent, and why the landing went on", MISSIONS),
    (1975, 4, 19, "Aryabhata launch", "How India built its first satellite", "Aryabhata, launched in 1975", MISSIONS),
    (1977, 9, 5, "Voyager 1 launch", "How Voyager 1 still talks to Earth",
     "A signal from Voyager 1 takes most of a day to reach us, and it runs on a power source that fades each year",
     MISSIONS),
    (1990, 4, 24, "Hubble launch", "How Hubble's blurry first photos were fixed in space",
     "Hubble's main mirror was ground to the wrong shape, and astronauts fitted corrective optics in 1993",
     MISSIONS),
    (2014, 9, 24, "Mangalyaan at Mars", "How India reached Mars on its first try",
     "Mangalyaan's long, fuel-saving route and the engine burn that put it in orbit around Mars", MISSIONS),
    (2021, 12, 25, "Webb launch", "How the James Webb Telescope unfolded in space",
     "Webb had to unfold its mirror and sunshield on its own, far from Earth, with many steps that couldn't fail",
     MISSIONS),
]
ANNIVERSARY_LEAD = 3

# (date, lead days, name, topic, angle, pillar): one-off events
DATED = [
    (dt.date(2027, 2, 6), 7, "Annular eclipse of 6 Feb 2027", "Why some solar eclipses leave a ring of fire",
     "When the Moon is far from Earth it looks too small to cover the Sun, as on 6 February 2027", MYSTERIES),
    (dt.date(2027, 8, 2), 10, "Total eclipse of 2 Aug 2027", "Why the 2 August 2027 eclipse lasts so long",
     "Over six minutes of totality near Luxor: the Moon is near its closest to Earth while Earth is near its "
     "farthest from the Sun", MYSTERIES),
    (dt.date(2028, 1, 26), 7, "Annular eclipse of 26 Jan 2028", "How a ring of fire eclipse happens",
     "The annular eclipse of 26 January 2028 and why the Moon can't cover the whole Sun", MYSTERIES),
    (dt.date(2028, 7, 22), 10, "Total eclipse of 22 Jul 2028", "How the Moon covers the Sun exactly",
     "The total eclipse of 22 July 2028 over Australia: the Sun is about 400 times wider than the Moon and about "
     "400 times farther away", MYSTERIES),
    (dt.date(2028, 12, 31), 7, "Total lunar eclipse of 31 Dec 2028", "Why the Moon turns red in a lunar eclipse",
     "During the total lunar eclipse of 31 December 2028, only sunlight bent through Earth's air, every sunrise "
     "and sunset at once, reaches the Moon", MYSTERIES),
    (dt.date(2029, 4, 13), 14, "Apophis flyby", "The asteroid that will pass closer than our satellites",
     "On 13 April 2029, Apophis passes about 32,000 km from Earth, inside the ring of geostationary satellites, "
     "and is safe", MYSTERIES),
]

# 16 Dec 2026, from "100 Viral Video Ideas" (Jon Youshaei): (topic, angle, pillar, the outlier it adapts)
STARTER = [
    ("What happened when the USA nuked space",
     "The 1962 Starfish Prime test made artificial auroras and knocked out satellites and streetlights in Hawaii",
     MISSIONS, "What Happened When The USA Nuked Space"),
    ("We were wrong about where gold comes from",
     "Colliding neutron stars make gold, but scientists still debate whether they made all of it", MYSTERIES,
     "We Were Wrong About Gold's Origin"),
    ("A map of the solar system in travel time, not distance",
     "How long it takes light, a radio message and a spacecraft to reach each planet", MYSTERIES,
     "I made maps that show time instead of space"),
    ("Every time Apollo almost failed",
     "The real close calls of the Apollo missions and how each was solved", MISSIONS,
     "Every Time I Almost Died on Mount Everest"),
    ("How the launch boom changed Earth's orbit",
     "Thousands of new satellites in a few years: crowding, collision risk and what astronomers see", FUTURE,
     "How 2024 Changed Mt Everest Climbing FOREVER"),
    ("The secret economics of a rocket launch",
     "Where the money in a launch really goes, and why reusable boosters changed the price", FUTURE,
     "The secret economics of Google Street View"),
    ("How many solar panels would a Mars base need",
     "Mars gets less than half of Earth's sunlight, and dust storms can block it for weeks", FUTURE,
     "How Many Solar Panels Are Needed to Power the Entire World"),
    ("What the Moon rocks prove about the landings",
     "Apollo's 382 kg of samples have features no lab on Earth could have faked in 1969", MISSIONS,
     "Moon Astronaut Reacts to Moon Landing Deniers"),
    ("The small part that brought Apollo 13 home",
     "Engineers taped together a square CO2 filter to fit a round socket, with only what the crew had on board",
     MISSIONS, "How This Pen Changed The World"),
    ("How a rocket lands itself",
     "The guidance, engine throttling and timing a booster needs to land upright", FUTURE,
     "I Landed A Rocket Like SpaceX"),
]
STARTER_BATCH = "2026-12-16"


def _path():
    return data_home() / "timely.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    try:
        _path().write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        log.warning("Couldn't save the timely topics: %s", exc)


def upcoming(today: dt.date, horizon: int = 30) -> list[dict]:
    """The events in the next `horizon` days, soonest first: {key, name, date, lead, topic, angle, pillar}."""
    out = []
    for year in (today.year, today.year + 1):
        for month, day, lead, name, topic, angle, pillar in ANNUAL:
            out.append({"key": f"{name} {year}", "name": name, "date": dt.date(year, month, day), "lead": lead,
                        "topic": topic, "angle": angle, "pillar": pillar})
        for since, month, day, name, topic, angle, pillar in ANNIVERSARIES:
            years = year - since
            if years > 0 and years % 5 == 0:
                out.append({"key": f"{name} {year}", "name": f"{name}, {years} years on", "lead": ANNIVERSARY_LEAD,
                            "date": dt.date(year, month, day), "topic": topic, "pillar": pillar,
                            "angle": f"{angle} ({years} years ago, on {day} {dt.date(since, month, day):%B} "
                                     f"{since})"})
    for date, lead, name, topic, angle, pillar in DATED:
        out.append({"key": f"{name}", "name": name, "date": date, "lead": lead, "topic": topic, "angle": angle,
                    "pillar": pillar})
    return sorted((e for e in out if 0 <= (e["date"] - today).days <= horizon), key=lambda e: e["date"])


def settings(cfg: dict) -> dict:
    ideas = cfg.get("ideas") or {}
    return {"timely": bool(ideas.get("timely", True)), "gap": int(ideas.get("timely_gap_days", 3) or 0),
            "starter": bool(ideas.get("starter_topics", True))}


def queue_timely(cfg: dict, today: dt.date | None = None) -> dict | None:
    """Put the next sky event or anniversary that's within its lead time at the top of topics.txt (once per event,
    at most one every timely_gap_days). Returns the event queued, if any."""
    from .pipeline import put_back, queue_line

    s = settings(cfg)
    if not s["timely"]:
        return None
    today = today or dt.date.today()
    data = _load()
    done = data.setdefault("queued", {})
    last = data.get("last")
    if last and (today - dt.date.fromisoformat(last)).days < s["gap"]:
        return None
    for event in upcoming(today):
        if event["key"] in done or (event["date"] - today).days > event["lead"]:
            continue
        angle = f"{event['angle']}; timely: {event['name']} is on {event['date']:%d %B %Y}"
        added = put_back(queue_line("short", event["topic"], angle, event["pillar"]))
        done[event["key"]] = today.isoformat()
        data["last"] = today.isoformat()
        cutoff = (today - dt.timedelta(days=800)).isoformat()
        data["queued"] = {k: d for k, d in done.items() if d >= cutoff}
        _save(data)
        if added:
            log.info("Timely topic queued next, for %s on %s: %s", event["name"], event["date"], event["topic"])
        return event
    return None


def queue_starter(cfg: dict, made: list[str] | None = None) -> int:
    """Add the starter batch to the end of topics.txt, once. Topics the channel already made are left out."""
    from . import history
    from .pipeline import queue_line, requeue

    if not settings(cfg)["starter"]:
        return 0
    data = _load()
    if data.get("starter") == STARTER_BATCH:
        return 0
    if made is None:
        made = [str(r.get("topic") or "") for r in history.recent(500)]
    made_keys = {" ".join(m.lower().split()) for m in made if m}
    added = 0
    for topic, angle, pillar, _source in STARTER:
        if " ".join(topic.lower().split()) not in made_keys and requeue(queue_line("short", topic, angle, pillar)):
            added += 1
    data["starter"] = STARTER_BATCH
    _save(data)
    if added:
        log.info("Added %d starter topics (adapted from proven viral videos) to the end of topics.txt.", added)
    return added
