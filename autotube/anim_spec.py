"""The vocabulary of animated "what if" videos: the settings, actions, moods and icons the script writer may pick
for each scene, and the rules it follows. Kept apart from animate.py (which needs numpy) so writing scripts never
depends on the drawing code."""

SETTINGS = ["city", "room", "office", "lab", "hospital", "mission_control", "park", "mountains", "sea", "ship_deck",
            "airbase", "launch_pad", "space", "moon", "desert", "ice", "underwater", "body", "classroom", "void"]
ACTIONS = ["stand", "walk", "run", "point", "shock", "cheer", "think", "look_up", "float"]
MOODS = ["neutral", "happy", "sad", "scared", "angry", "surprised", "sleepy"]
PROPS = ["rocket", "jet", "missile", "ship", "helicopter", "tank", "satellite", "moon", "planet", "sun", "earth",
         "brain", "heart", "clock", "lightning", "phone", "coins", "radar", "shield", "explosion", "question",
         "warning", "thermometer", "eye", "fire", "snowflake", "bed", "battery", "star", "skull", "submarine", "atom",
         "dna", "virus", "water", "flag_india", "arrow_up", "arrow_down", "check", "cross",
         # space subjects (Space + Science channel, Dec 2026)
         "black_hole", "galaxy", "space_station", "telescope", "astronaut", "rover", "comet", "asteroid", "mars"]

ANIM_RULES = f"""This video is an ANIMATED "WHAT IF" story. On screen, a flat black shadow figure with big white eyes is
"you", acting out each line in simple illustrated scenes, with icons and big numbers popping in. Write it the way
the viral what-if animation channels do:
- The story inside is a what-if that puts "you" in it, but the title names the real thing the story is about and
  follows this video's title form (given above), like every Short on this channel since 7 Dec 2026: e.g. "Why
  Can't Some People Feel Pain?" or "Some People Can't Feel Pain at All" (the story: what if you never felt pain).
  Never "What If" in the title. The first line and the hook text open the what-if itself ("YOU CAN'T FEEL PAIN").
- The story turns on ONE mechanism (how the real thing works), with one "wait, HOW?" turn around the middle where
  the viewer's assumption flips; the second half explains that mechanism with real numbers.
- Second person, present tense: the viewer IS the character ("You grab the pan bare-handed. You don't flinch.").
  Short, punchy lines: one or two short sentences per scene, about 3-6 seconds of speech each.
- Open on the what-if itself, made concrete in the first line. Then escalate: the fun upside first, then the
  catch, then what happens at the extreme; end on a one-line truth or a question to the viewer.
- The what-if is the only invented part. Everything that follows obeys real science, engineering or biology, with
  real numbers ("heat nerves fire at 43 degrees", "the lunar night lasts about 14 Earth days").
- For every scene choose how it's drawn:
  - setting: where it happens, one of: {", ".join(SETTINGS)}. ("body" is inside the human body, "void" a plain
    stage for ideas in the mind.) Stay in one setting for a few scenes while the story stays there.
  - action: what "you" does, one of: {", ".join(ACTIONS)}.
  - mood: your face, one of: {", ".join(MOODS)}.
  - props: 0-2 icons that show the key thing in that line, from: {", ".join(PROPS)}. They are drawn big, so
    show the video's own subject whenever the line is about it (a helicopter video shows "helicopter").
  - callout: a big number or 1-3 word label that flashes on screen ("43°C", "MACH 3", "14 DAYS"), only when the
    line has one key number or word; leave it empty in about half the scenes, and always in scene 1. Start it
    with "+" for something that goes up ("+122 DAYS") or "-" for something that falls ("-40% OXYGEN"): it gets a
    green or red arrow.
  - others: how many other people are in the scene (0-2): friends, family, scientists, crew.
- visual_queries can stay empty: nothing is searched for, everything is drawn."""
