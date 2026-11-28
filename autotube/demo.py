"""Built-in sample scripts so the whole pipeline can be tested without a Claude API key."""
from __future__ import annotations

from .llm import Scene, VideoScript

_OCTOPUS_SCENES = [
    ("Octopuses have three hearts, and one of them stops when they swim.", ["octopus underwater"], "Intro"),
    ("Two hearts push blood through the gills. The third pumps it to the rest of the body.",
     ["octopus swimming", "coral reef"], ""),
    ("When an octopus swims, that third heart pauses, which is why they'd rather crawl.",
     ["octopus crawling", "sea floor"], ""),
    ("Their blood is blue, because it carries oxygen with copper instead of iron.",
     ["blue ocean water", "deep sea"], "Blue blood"),
    ("About two thirds of an octopus's neurons sit in its arms, not its head.",
     ["octopus tentacles", "underwater"], "Thinking arms"),
    ("Each arm can taste what it touches, using sensors packed into its suckers.",
     ["octopus suckers", "tide pool"], ""),
    ("They can change color and texture in a fraction of a second.",
     ["octopus camouflage", "colorful reef"], "Living camouflage"),
    ("And yet, scientists think most octopuses are colorblind.", ["octopus eye", "reef fish"], ""),
    ("Most species live only one or two years, so all of that genius burns fast.",
     ["ocean sunset", "waves"], ""),
    ("Three hearts, blue blood, and arms that think for themselves.",
     ["octopus underwater", "deep ocean"], ""),
]


def demo_script(fmt: str) -> VideoScript:
    scenes = [Scene(narration=n, visual_queries=q, chapter=(c if fmt == "long" else ""))
              for n, q, c in _OCTOPUS_SCENES]
    return VideoScript(
        title="The Octopus Is Weirder Than You Think",
        description=("Three hearts, blue blood and arms that can taste: a quick tour of the "
                     "strangest facts about octopuses."),
        tags=["octopus", "octopus facts", "ocean animals", "marine biology", "animal facts",
              "science facts", "cephalopods", "nature"],
        hashtags=["octopus", "ocean", "sciencefacts"],
        thumbnail_text="THREE HEARTS?!",
        scenes=scenes,
    )
