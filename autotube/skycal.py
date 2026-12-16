"""Timely Shorts: defence days, real dated sky events and anniversaries, and the one-time starter batch of topics.

"Urgency or timeliness" is one of the boxes in Codie Sanchez's viral checklist (16 Dec 2026): a Short about Air
Force Day lands best in the days before it. A few days before each event below, its topic goes to the top of
topics.txt (once per event, and at most one every ideas.timely_gap_days), so it's the next Short made. The research
and fact-check steps still verify every detail, so the angles here only point the writer the right way.

Since 16 Dec 2026 the channel is Indian aerospace and defence tech first, with space as one smaller pillar (the
user's choice): most events are defence days and anniversaries, and a few are the biggest space ones.

The starter batch is ten topics adapted from "100 Viral Video Ideas" (Jon Youshaei): each takes the concept or title
shape of a video that beat its channel's average many times over and moves it into the channel's subjects, never its
title. It is added to the END of topics.txt once, skipping any topic the channel already made."""
from __future__ import annotations

import datetime as dt
import json

from .utils import data_home, log

ENGINES = "Engines & Propulsion"
JETS = "Fighter Jets & Aircraft"
MISSILES = "Missiles & Strategic Systems"
NAVY = "Navy & Launch Vehicles"
SPACE = "Space & ISRO Missions"

# (month, day, lead days, name, topic, angle, pillar): every year
ANNUAL = [
    (1, 15, 4, "Army Day", "How the Pinaka launcher fires a full salvo of rockets in under a minute",
     "Army Day marks 15 January 1949, when Field Marshal Cariappa became the first Indian commander-in-chief; the "
     "Army's own Pinaka rocket system fires its 12 rockets in about 44 seconds, then drives away", MISSILES),
    (1, 26, 4, "Republic Day", "How IAF jets fly the Republic Day flypast in perfect formation",
     "Timing a formation of different aircraft to pass over Kartavya Path within seconds of the plan", JETS),
    (5, 11, 4, "National Technology Day", "Why 11 May is India's National Technology Day",
     "On 11 May 1998 India carried out the Pokhran-II tests, the Hansa-3 trainer aircraft flew and a Trishul "
     "missile was tested, on the same day", MISSILES),
    (7, 26, 4, "Kargil Vijay Diwas", "How the IAF hit targets on Kargil's high peaks",
     "Mirage 2000s used laser-guided bombs in the thin air of 1999's high-altitude fighting, where ordinary bombing "
     "missed", JETS),
    (8, 12, 5, "Perseids", "Why the Perseid meteors come back every August",
     "Earth ploughs through the dust trail of Comet Swift-Tuttle on the same dates each year, and each speck hits "
     "the air at about 59 km/s", SPACE),
    (8, 23, 3, "National Space Day", "What really happened in Chandrayaan-3's last minutes before landing",
     "India marks 23 August as National Space Day for the 2023 landing near the Moon's south pole; the lander "
     "braked from orbital speed on its own, with no help from Earth", SPACE),
    (10, 8, 4, "Air Force Day", "How the Indian Air Force went from four biplanes to supersonic jets",
     "The IAF was formed on 8 October 1932, and its first flight had a handful of Westland Wapiti biplanes", JETS),
    (12, 4, 4, "Navy Day", "How small missile boats pulled off Operation Trident in 1971",
     "Navy Day marks 4 December 1971, when Indian missile boats towed close to Karachi fired anti-ship missiles, "
     "the first use of such missiles in the region", NAVY),
    (12, 14, 4, "Geminids", "The meteor shower that comes from an asteroid, not a comet",
     "The Geminids come from asteroid 3200 Phaethon, which sheds dust when it passes close to the Sun", SPACE),
]

# (year, month, day, name, topic, angle, pillar): a first flight, launch or landing, remembered on round anniversaries
ANNIVERSARIES = [
    (2001, 1, 4, "Tejas's first flight", "Why India designed the Tejas to be unstable on purpose",
     "The Tejas first flew on 4 January 2001; its relaxed stability makes it agile, and only its fly-by-wire "
     "computers keep it steady", JETS),
    (2001, 6, 12, "BrahMos's first test", "Why BrahMos is so hard to stop",
     "BrahMos was first test-fired on 12 June 2001; it flies at about Mach 2.8, close to the sea, which leaves a "
     "ship's defences seconds to react", MISSILES),
    (2012, 4, 19, "Agni-V's first test", "How Agni-V's canister launch works",
     "Agni-V was first tested on 19 April 2012; later tests fired it from a sealed canister on a road vehicle, so "
     "it can be stored ready and moved",
     MISSILES),
    (2022, 9, 2, "INS Vikrant's commissioning", "How a 45,000-tonne carrier launches jets without a catapult",
     "INS Vikrant was commissioned on 2 September 2022; its ski-jump throws the jet upward so it leaves the deck "
     "climbing", NAVY),
    (1980, 7, 18, "SLV-3's first orbit", "How India first put a satellite in orbit with its own rocket",
     "SLV-3 placed Rohini RS-1 in orbit on 18 July 1980, after a failed first try in 1979", SPACE),
    (1969, 7, 20, "Apollo 11 landing", "The alarms that nearly stopped the first Moon landing",
     "The 1202 and 1201 computer alarms during Apollo 11's descent, and why the landing went on", SPACE),
    (1977, 9, 5, "Voyager 1 launch", "How Voyager 1 still talks to Earth",
     "A signal from Voyager 1 takes most of a day to reach us, and it runs on a power source that fades each year",
     SPACE),
    (2014, 9, 24, "Mangalyaan at Mars", "How India reached Mars on its first try",
     "Mangalyaan's long, fuel-saving route and the engine burn that put it in orbit around Mars", SPACE),
]
ANNIVERSARY_LEAD = 3

# (date, lead days, name, topic, angle, pillar): one-off events
DATED = [
    (dt.date(2027, 8, 2), 10, "Total eclipse of 2 Aug 2027", "Why the 2 August 2027 eclipse lasts so long",
     "Over six minutes of totality near Luxor: the Moon is near its closest to Earth while Earth is near its "
     "farthest from the Sun", SPACE),
    (dt.date(2028, 7, 22), 10, "Total eclipse of 22 Jul 2028", "How the Moon covers the Sun exactly",
     "The total eclipse of 22 July 2028 over Australia: the Sun is about 400 times wider than the Moon and about "
     "400 times farther away", SPACE),
    (dt.date(2029, 4, 13), 14, "Apophis flyby", "The asteroid that will pass closer than our satellites",
     "On 13 April 2029, Apophis passes about 32,000 km from Earth, inside the ring of geostationary satellites, "
     "and is safe", SPACE),
]

# 16 Dec 2026, from "100 Viral Video Ideas" (Jon Youshaei): (topic, angle, pillar, the outlier or title shape it
# adapts). Seven defence topics and three space ones.
STARTER = [
    ("Every time the Tejas programme almost died",
     "Sanctions after 1998, an engine that never made enough thrust, and the delays it survived to reach squadrons",
     JETS, "Every Time I Almost Died on Mount Everest"),
    ("What happened when India tested Agni-V with several warheads",
     "Mission Divyastra on 11 March 2024: one missile carrying warheads that can each be aimed separately (MIRV)",
     MISSILES, "What Happened When The USA Nuked Space"),
    ("The secret economics of keeping a fighter jet flying",
     "Over a fighter's life, fuel, spare parts and engine overhauls can cost more than buying it", JETS,
     "The secret economics of Google Street View"),
    ("What lies beneath INS Vikrant's flight deck",
     "The hangar, the lifts that carry jets up and the ski-jump: how a carrier is built under its deck", NAVY,
     "Title shape: What Lies Beneath"),
    ("The small rocket under every fighter pilot's seat",
     "An ejection seat fires a charge and then a rocket to throw the pilot clear of the tail in under a second",
     JETS, "How This Pen Changed The World"),
    ("How much air a jet engine swallows every second",
     "A fighter's engine pulls in tens of kilograms of air a second at full power, and why it needs that much",
     ENGINES, "How Many Solar Panels Are Needed to Power the Entire World"),
    ("How cheap drones changed air defence",
     "Swarms of low-cost drones forced radars and guns to change, because a missile can cost far more than its "
     "target", MISSILES, "How 2024 Changed Mt Everest Climbing FOREVER"),
    ("How a rocket lands itself",
     "The guidance, engine throttling and timing a booster needs to land upright", SPACE,
     "I Landed A Rocket Like SpaceX"),
    ("We were wrong about where gold comes from",
     "Colliding neutron stars make gold, but scientists still debate whether they made all of it", SPACE,
     "We Were Wrong About Gold's Origin"),
    ("What the Moon rocks prove about the landings",
     "Apollo's 382 kg of samples have features no lab on Earth could have faked in 1969", SPACE,
     "Moon Astronaut Reacts to Moon Landing Deniers"),
]
# The first batch (16 Dec 2026, all space, from before the defence niche): its lines still waiting in topics.txt are
# taken out when the batch above is added, since their topic areas are gone.
OLD_STARTER_TOPICS = [
    "What happened when the USA nuked space", "We were wrong about where gold comes from",
    "A map of the solar system in travel time, not distance", "Every time Apollo almost failed",
    "How the launch boom changed Earth's orbit", "The secret economics of a rocket launch",
    "How many solar panels would a Mars base need", "What the Moon rocks prove about the landings",
    "The small part that brought Apollo 13 home", "How a rocket lands itself",
]
STARTER_BATCH = "2026-12-16-defence"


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
    removed = drop_old_starter()
    added = 0
    for topic, angle, pillar, _source in STARTER:
        if " ".join(topic.lower().split()) not in made_keys and requeue(queue_line("short", topic, angle, pillar)):
            added += 1
    data["starter"] = STARTER_BATCH
    _save(data)
    if removed:
        log.info("Took %d topics of the earlier, all-space starter batch out of topics.txt.", removed)
    if added:
        log.info("Added %d starter topics (adapted from proven viral videos) to the end of topics.txt.", added)
    return added


def drop_old_starter() -> int:
    """Take the first (all-space) starter batch's lines out of topics.txt where they still wait. Returns how many."""
    from . import pipeline

    old = {" ".join(t.lower().split()) for t in OLD_STARTER_TOPICS}
    try:
        lines = pipeline.TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return 0
    kept = []
    for line in lines:
        parsed = pipeline.parse_queue_line(line)
        if parsed and " ".join(parsed[1].lower().split()) in old and (parsed[3] or "") not in (
                ENGINES, JETS, MISSILES, NAVY, SPACE):
            continue
        kept.append(line)
    if len(kept) != len(lines):
        pipeline.TOPICS_FILE.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return len(lines) - len(kept)
