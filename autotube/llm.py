"""Script writing with an LLM: topic ideas, optional web research, and the script itself.

Two interchangeable backends, chosen with `llm.provider` in config.yaml:
* gemini - Google's Gemini API (has a free tier)
* claude - Anthropic's Claude API (paid; strongest writing and research)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import variety
from .anim_spec import ACTIONS, ANIM_RULES, MOODS, PROPS, SETTINGS
from .utils import TemporaryError, log

# ---------------------------------------------------------------- data models


class Scene(BaseModel):
    narration: str
    visual_queries: list[str] = []
    subject: str = ""  # the exact machine, place or animal the line is about ("HAL Tejas Mk1A"), or ""
    chapter: str = ""
    # animated "what if" videos (anim_spec.py): how the scene is drawn
    setting: str = ""
    action: str = ""
    mood: str = ""
    props: list[str] = []
    callout: str = ""
    others: int = 0
    rank: int = 0  # ranked-list videos: this scene introduces item #rank (0 = not a ranked item)
    rank_label: str = ""  # that item's short name, shown under the rank badge


class VideoScript(BaseModel):
    title_options: list[str] = []  # 5 different titles written first; `title` is the strongest of them
    title: str
    description: str
    tags: list[str]
    hashtags: list[str]
    thumbnail_text: str
    thumbnail_text_options: list[str] = []  # 3 cover texts; the first is thumbnail_text (long videos: A/B/C test)
    scenes: list[Scene]
    ranking_title: str = ""  # ranked-list videos: short title shown at the top ("TOP 5 FASTEST JETS")
    hook_text: str = ""  # big on-screen text for the first seconds ("HEAT SHIELD SHREDDED / HOUSTON: FINE")
    end_question: str = ""  # on screen for the last seconds, to get comments ("Would you land a Rafale on a highway?")
    post_text: str = ""  # a YouTube channel post (Posts tab) announcing the video; link and hashtags are added
    music_mood: str = ""  # "tense", "epic" or "curious": the background music is picked to match
    versus_winner: str = ""  # "X vs Y" videos: "first" or "second" (the one the answer favours), else "none"
    turn_scene: int = -1  # the scene where the story turns (the answer or solution starts); the voice pauses before it
    # How this video was packaged (title form, opening, story shape, thumbnail kind), set by the app, not the AI: the
    # channel's own results then show which packaging keeps viewers (insights.packaging_weights).
    packaging: dict = {}

    def word_count(self) -> int:
        return sum(len(s.narration.split()) for s in self.scenes)


class TopicIdea(BaseModel):
    topic: str
    angle: str
    thumbnail: str = ""  # the cover pictured before the topic was settled ("Top 100 Thumbnails": storyboard first)


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": {"type": "string"}}

SCRIPT_SCHEMA = _obj({
    "title_options": _STR_LIST,
    "title": _STR,
    "description": _STR,
    "tags": _STR_LIST,
    "hashtags": _STR_LIST,
    "thumbnail_text": _STR,
    "thumbnail_text_options": _STR_LIST,
    "ranking_title": _STR,
    "hook_text": _STR,
    "end_question": _STR,
    "post_text": _STR,
    "music_mood": {"type": "string", "enum": ["tense", "epic", "curious"]},
    "versus_winner": {"type": "string", "enum": ["first", "second", "none"]},
    "turn_scene": {"type": "integer"},
    "scenes": {"type": "array", "items": _obj({
        "narration": _STR,
        "visual_queries": _STR_LIST,
        "subject": _STR,
        "callout": _STR,
        "chapter": _STR,
        "rank": {"type": "integer"},
        "rank_label": _STR,
    })},
})

def _enum(values: list[str]) -> dict:
    return {"type": "string", "enum": list(values)}


# Animated videos: each scene says how it's drawn instead of what footage to search for.
ANIM_SCRIPT_SCHEMA = _obj({**{k: v for k, v in SCRIPT_SCHEMA["properties"].items() if k != "scenes"},
                           "scenes": {"type": "array", "items": _obj({
                               "narration": _STR,
                               "setting": _enum(SETTINGS),
                               "action": _enum(ACTIONS),
                               "mood": _enum(MOODS),
                               "props": {"type": "array", "items": _enum(PROPS)},
                               "callout": _STR,
                               "others": {"type": "integer"},
                               "chapter": _STR,
                               "rank": {"type": "integer"},
                               "rank_label": _STR,
                           })}})

TOPIC_SCHEMA = _obj({"topic": _STR, "angle": _STR, "thumbnail": _STR})

WRITER_SYSTEM = (
    "You write scripts for a faceless YouTube channel: a narrator's voice over stock footage, "
    "with captions on screen. You are known for hooks that stop the scroll, tight pacing, "
    "and facts that are actually true."
)

# The channel's repeatable format: one specific science/space question, one clear answer, evidence, and a payoff.
WINNING_FORMAT = """Use the same recognizable storytelling format across all of the channel's pillars:
- Build each video around ONE specific question a curious viewer would genuinely ask. Avoid broad overviews,
  generic "X explained" titles and routine news recaps.
- Open with the most surprising verified detail or the exact question. Name the subject immediately; no greeting,
  generic "did you know", or vague claims.
- Turn launches and announcements into questions about the engineering, science, risk, record or consequence.
  The news itself is context, not the whole story.
- Keep ISRO and Indian space achievements in the mix, alongside NASA, ESA and other missions when the science
  or story is genuinely compelling. Do not reject a topic just because it concerns another country's mission.
- Explain unfamiliar science with plain language and a useful everyday comparison. Define technical terms only
  when the viewer needs them to understand the answer.
- Separate established facts from hypotheses, estimates and unanswered questions. Never present speculation as
  fact, invent numbers, exaggerate danger, or promise certainty scientists do not have.
- Prefer stories with reliable primary sources and visuals that can genuinely illustrate the narration."""

# Short-form storytelling rules for the channel's question-led science format.
OUTLIER_RULES = """How every Short should hold attention:
- Start with a concrete, verified fact or a sharp question that names the subject in the first sentence.
- By the first few seconds, make the central question unmistakable and create a reason to keep watching.
- Move quickly from the surprising detail to the explanation. Each scene should add a new fact, visual or twist.
- Translate scale into relatable comparisons only when the comparison is accurate and useful.
- Show the mechanism: explain how something works, why it happens, or what makes the engineering difficult.
- For uncertain science, say what is known, what scientists infer and what is still unknown.
- Finish with the answer the opening promised. A short comment question is optional; never use fake cliffhangers
  or tell viewers to wait, watch till the end, subscribe or follow."""

# A channel check on 7 Dec 2026 rated the channel "looks mass produced": 22 of 30 titles opened with Why or How, and
# every script opened with a fact and then repeated the title's question, in one skeleton. So each Short now gets
# its own title form, opening and story shape, never the same as the last one or two (picked in write_script;
# see variety.py). The named system and the one mechanism stay in every Short: only the packaging changes.
TITLE_FORMS = {  # name: (weight, rule)
    "why_how": (0.3, """a Why or How question about the named subject, answered by the mechanism, e.g. "Why
  Chandrayaan-3 Landed Near the Moon's South Pole", "How the James Webb Telescope Stays Colder Than Pluto". The
  question mark is optional. No added promise or second sentence ("The Reason Is Genius")."""),
    "statement": (0.2, """a plain statement of what the named subject does that sounds impossible, NOT a question
  and not starting with Why or How, e.g. "Voyager 1 Runs on Less Power Than a Fridge", "A Neutron Star Spins 700
  Times a Second"."""),
    "number": (0.15, """built on the one striking real number from the research notes, with the subject named,
  NOT starting with Why or How, e.g. "A Message to Voyager 1 Takes 23 Hours", "The 1.5 Million km Trip That Keeps
  Webb in the Dark"."""),
    "story": (0.1, """a real, documented moment or story from the research notes, NOT a question, e.g. "The Day
  Chandrayaan-3 Touched the Moon", "The Night ISRO Lost Contact With Vikram"."""),
    # 16 Dec 2026, from "100 Viral Video Ideas" (Jon Youshaei): title shapes that beat their channels' averages.
    "what_happened": (0.1, """starts "What Happens When", "What Happened When" or "What Happens Inside", about
  one real event or place, e.g. "What Happens Inside a Jet Engine When a Bird Hits It", "What Happened When the
  USA Nuked Space". Only about something that really happened or really happens."""),
    "wrong_about": (0.07, """says experts changed their minds, "We Were Wrong About ..." or "Engineers Were Wrong
  About ...", e.g. "We Were Wrong About Where Gold Comes From". ONLY when the research notes show a real change in
  what experts think; otherwise use a plain statement of what the subject does that sounds impossible."""),
    "beneath": (0.08, """reveals what's hidden under, inside or behind the subject: "What Lies Beneath INS
  Vikrant's Flight Deck", "What's Inside a Scramjet", "What Lies Beneath Europa's Ice". The video must show it."""),
}
OPENINGS = {  # how the first line works
    "object": """Point at the thing itself with one concrete claim, as if it's on screen: "This telescope is colder
  than anything on Pluto." """,
    "scene": """Drop the viewer into one real moment, in the present tense, as it happens: where, what, and what's at
  stake. Only a moment the research notes support.""",
    "myth": """Start from what most people believe about it, then say that isn't how it works: "Most people think
  black holes suck everything in." """,
    "number": """Lead with the one striking real number, sized against something everyday: "A teaspoon of this star
  weighs as much as a mountain." """,
    "person": """Start with a real, named person in the story (a pilot, scientist, engineer, commander) and what they
  faced, only if the research notes name one; if they don't, open on a real moment instead.""",
    "question": """Ask one sharp question that names the subject, in different words from the title.""",
    # 16 Dec 2026, from "10 Intro Templates" (Jon Youshaei): hook types the channel hadn't used yet.
    "guess": """Challenge the viewer to guess: "Guess which Indian fighter was designed to be unstable." or
  "Guess which planet would float in a bathtub." Then show the answer by the end, never right away. Only for a
  guess with one clear, true answer.""",
    "if_then": """One "if X, then Y" insight that flips how the viewer sees the subject: "When a pilot pulls 9 G,
  the pilot's blood weighs nine times as much." or "If the Sun vanished right now, you'd still see it for eight minutes."
  True, with the reason given in the video.""",
    "unknown": """Start from what experts still can't explain or solve, or what they got wrong until recently:
  "Scientists still can't say where Earth's gold came from." Only an open question, an unsolved engineering
  problem or a real change of view the research notes support.""",
    "quick_promise": """Promise a quick, concrete understanding: "In 40 seconds you'll know how a scramjet keeps
  its flame lit." Use the Short's real length, and the video must fully deliver it.""",
}
SHAPES = {  # how the story is built around the one mechanism
    "turn": """Around the middle (40-60% of the way in) comes ONE "wait, HOW?" turn: a short line that flips what the
  viewer assumed. E.g. Chandrayaan-3's landing: everyone assumes it flew straight down. "It came in sideways."
  Then: it braked horizontally at 1.7 km/s and only turned upright in the last minutes. Or a black hole: everyone
  thinks it sucks everything in. "From far away, it pulls no harder than the star it was." Before the turn, every line
  sets up the puzzle; after it, every line explains the mechanism in concrete steps with real numbers.""",
    "problem_fix": """Problem, then fix: why this was hard or dangerous, the obvious idea that doesn't work, then the
  mechanism that solved it and what it made possible. The turn is the moment the fix is revealed, about two-thirds
  of the way in.""",
    "myth_reality": """What it looks like it does, then what really happens, step by step, each step a small
  surprise. The turn is the line that breaks the obvious explanation, early (about a third of the way in).""",
    "seconds": """One event told in order as it happens (second by second or minute by minute, with the real timings
  from the research), the mechanism explained as each stage happens. The turn is the stage nobody expects.""",
    "follow": """Follow one thing through the mechanism from start to end (one radar pulse, one drop of fuel, one
  command from the sensor to the launcher), so the viewer watches how it works. The turn is where that thing does
  something unexpected.""",
}

LONG_FROM_HITS = """
For this long video, prefer the full story behind one of the channel's recent winning Shorts (listed above, if
any): the same subject, gone deeper, from a new angle. That isn't a repeat: viewers of that Short see the long
video linked from it and click through."""

# Picked for about half of the long videos: a ranked countdown reuses the rank badges that already work in Shorts,
# and "Top 7 ... Ranked" titles get searched for months.
LONG_COUNTDOWN = """
Make this long video a ranked countdown with one clear measure: e.g. "Top 7 Indian Missiles Ranked by Speed", "The
5 Fastest Jets the IAF Has Ever Flown, Ranked", "6 Deadliest Warships of the Indian Navy". 5-7 items counted down
to #1, mostly Indian hardware (a world record holder can be the #1 for scale), each item with its real number."""

# Picked for about a quarter of the Shorts: comparisons make people argue in the comments, and
# comments push reach.
SHORT_VERSUS = """
Make this Short a comparison of two specific missions, objects or technologies with one clear question, e.g.
"BrahMos vs Tomahawk: Why Is One So Hard to Intercept?", "Scramjet vs Ramjet: Why Is One So Much
Faster?", "Tejas vs Gripen: Why Did India Build Its Own?". Name both in the topic; the answer rests on real numbers; fair and
respectful, never mocking another country's programme; viewers are asked which they'd pick."""

# Topic picking for Shorts (7 Dec 2026, from the channel review): a named system plus the one mechanism behind it.
SHORT_TOPIC = """
For a Short: the topic is a Why/How question about ONE named mission, object or technology ("Why Chandrayaan-3
landed near the Moon's south pole", "How Webb sees light from the first galaxies"), and the angle names the ONE
mechanism that answers it, the "wait, HOW?" part (e.g. "it sees infrared, so it must stay colder than -220 °C").
Skip ideas that are only one fact, a list of facts or a news update with no mechanism to explain."""

RESEARCH_SYSTEM = (
    "You are a meticulous researcher preparing fact-checked notes for a YouTube scriptwriter. "
    "You verify claims with web search and prefer primary and reputable sources."
)


# ---------------------------------------------------------------- provider helpers


def has_claude_credentials() -> bool:
    """True if the Anthropic SDK has something to authenticate with."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    # Profiles created with `ant auth login` are also picked up by the SDK.
    return (Path.home() / ".config" / "anthropic").exists()


def _gemini_key() -> str:
    return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()


def provider_of(cfg: dict) -> str:
    return (cfg["llm"].get("provider") or "claude").strip().lower()


def writer_status(cfg: dict) -> tuple[bool, str]:
    """(credentials present?, display name) for the configured script writer."""
    provider = provider_of(cfg)
    if provider == "gemini":
        return bool(_gemini_key()), "Gemini"
    if provider == "claude":
        return has_claude_credentials(), "Claude"
    return False, provider


def missing_key_message(cfg: dict) -> str:
    if provider_of(cfg) == "gemini":
        return ("No Gemini API key found. Add GEMINI_API_KEY to .env (free at https://aistudio.google.com), "
                "or test the pipeline with --demo.")
    return "No Claude API key found. Add ANTHROPIC_API_KEY to .env (or test the pipeline with --demo)."


def format_brief(fmt: str, cfg: dict, pillar: dict | None = None) -> dict[str, Any]:
    """pillar.short_seconds overrides a Short's length for that pillar (India defence and space breakout Shorts
    run 75-90 s; animal and everyday-science ones 20-45 s, measured with vidIQ on 25 Nov 2026)."""
    f = cfg["formats"][fmt]
    if fmt == "short":
        secs = int((pillar or {}).get("short_seconds") or f.get("target_seconds", 50))
        return {"label": f"YouTube Short (vertical video, about {secs} seconds)",
                "seconds": secs, "words": int(secs * 2.6)}
    minutes = float(f.get("target_minutes", 8))
    return {"label": f"long-form YouTube video (about {minutes:g} minutes)",
            "seconds": int(minutes * 60), "words": int(minutes * 60 * 2.5)}


def short_length_test(brief: dict[str, Any], cfg: dict) -> dict[str, Any]:
    """formats.short.length_test: [35, 50] (the default) makes Shorts take turns at these lengths (seconds), so the
    weekly insights can compare them (its length groups: under 30 s, 30-44 s, 45-59 s). [] = no test."""
    lengths = [int(x) for x in (cfg["formats"]["short"].get("length_test") or []) if int(x) > 0]
    if len(lengths) < 2:
        return brief
    secs = int(variety.pick("short_length", {str(x): 1.0 for x in lengths}, avoid=1))
    return {**brief, "label": f"YouTube Short (vertical video, about {secs} seconds)",
            "seconds": secs, "words": int(secs * 2.6)}


# ---------------------------------------------------------------- Claude backend


class ClaudeBackend:
    name = "Claude"

    def __init__(self, cfg: dict):
        import anthropic

        llm = cfg["llm"]
        self.model: str = llm.get("model") or "claude-opus-5-5"
        self.effort: str | None = llm.get("effort") or None
        self.fallbacks = llm.get("fallbacks") or None
        self.max_searches = int(llm.get("max_searches") or 5)
        self.client = anthropic.Anthropic(max_retries=4)

    def _request(self, *, system: str, messages: list, max_tokens: int, effort: str | None = None,
                 schema: dict | None = None, tools: list | None = None):
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        output_config: dict[str, Any] = {}
        if effort:
            output_config["effort"] = effort
        if schema:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        if output_config:
            params["output_config"] = output_config
        if tools:
            params["tools"] = tools
        if self.fallbacks:
            # Server-side fallback: if the model declines, the API reruns the request on a
            # fallback model inside the same call.
            params["betas"] = ["server-side-fallback-2026-07-01"]
            params["fallbacks"] = self.fallbacks
            with self.client.beta.messages.stream(**params) as stream:
                return stream.get_final_message()
        with self.client.messages.stream(**params) as stream:
            return stream.get_final_message()

    @staticmethod
    def _final_text(message) -> str:
        blocks = list(message.content)
        last_fallback = max((i for i, b in enumerate(blocks) if getattr(b, "type", "") == "fallback"), default=-1)
        return "".join(b.text for b in blocks[last_fallback + 1:] if getattr(b, "type", "") == "text")

    @staticmethod
    def _check_stop(message, allow_pause: bool = False) -> None:
        reason = message.stop_reason
        if reason == "refusal":
            details = getattr(message, "stop_details", None)
            why = getattr(details, "explanation", None) or "no details"
            raise RuntimeError(f"Claude declined this request ({why}). Try a different topic.")
        if reason == "max_tokens":
            raise RuntimeError("Claude ran out of output tokens before finishing.")
        if reason == "pause_turn" and not allow_pause:
            raise RuntimeError("Claude paused unexpectedly.")

    @staticmethod
    def _blocks(messages: list[dict]) -> list[dict]:
        """Turn mixed text/JPEG-bytes content into Claude content blocks."""
        import base64

        out = []
        for m in messages:
            content = m["content"]
            if not isinstance(content, str):
                content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                        "data": base64.standard_b64encode(bytes(c)).decode()}}
                           if isinstance(c, (bytes, bytearray)) else {"type": "text", "text": str(c)}
                           for c in content]
            out.append({"role": m["role"], "content": content})
        return out

    def json_call(self, messages: list[dict], schema: dict, model_cls, *, system: str, max_tokens: int,
                  effort: str | None = None):
        last_err: Exception | None = None
        messages = self._blocks(messages)
        for attempt in range(2):
            msg = self._request(system=system, messages=messages, max_tokens=max_tokens,
                                effort=effort or self.effort, schema=schema)
            self._check_stop(msg)
            text = self._final_text(msg)
            try:
                return model_cls.model_validate_json(text), text
            except ValidationError as exc:
                last_err = exc
                log.warning("Claude returned JSON that did not validate (attempt %d): %s", attempt + 1, exc)
        raise RuntimeError(f"Claude returned invalid JSON twice: {last_err}")

    def research(self, prompt: str) -> tuple[str, list[dict]]:
        tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": self.max_searches}]
        messages: list[dict] = [{"role": "user", "content": prompt}]
        assistant_content: list = []
        texts: list[str] = []
        cited: dict[str, str] = {}
        seen: dict[str, str] = {}
        for _ in range(5):
            msg = self._request(system=RESEARCH_SYSTEM, messages=messages, max_tokens=16000,
                                effort=self.effort, tools=tools)
            self._check_stop(msg, allow_pause=True)
            texts.append(self._final_text(msg))
            for block in msg.content:
                btype = getattr(block, "type", "")
                if btype == "text":
                    for cit in getattr(block, "citations", None) or []:
                        url = getattr(cit, "url", None)
                        if url:
                            cited.setdefault(url, getattr(cit, "title", None) or url)
                elif btype == "web_search_tool_result":
                    content = getattr(block, "content", None)
                    if isinstance(content, list):  # an error is an object, results are a list
                        for res in content:
                            url = getattr(res, "url", None)
                            if url:
                                seen.setdefault(url, getattr(res, "title", None) or url)
            if msg.stop_reason != "pause_turn":
                break
            # Server-side tool loop paused: resend the turn so far and the server resumes.
            assistant_content.extend(msg.content)
            messages = [{"role": "user", "content": prompt},
                        {"role": "assistant", "content": assistant_content}]
        notes = "\n".join(t.strip() for t in texts if t.strip())
        pool = cited or seen
        return notes, [{"title": title, "url": url} for url, title in list(pool.items())[:6]]


# ---------------------------------------------------------------- Gemini backend


class _DailyLimit(Exception):
    pass


class _ModelMissing(Exception):
    pass


class _Unavailable(Exception):
    """The model is too slow, overloaded or rate-limited right now: try the next one."""


class _BadThinking(Exception):
    pass


class AIBusyError(TemporaryError):
    """The AI service is overloaded or too slow right now; trying again in a while usually works."""


def _retry_seconds(text: str) -> int | None:
    m = re.search(r"retry[_ ]?delay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", text, re.I)
    return int(float(m.group(1))) + 1 if m else None


class GeminiBackend:
    """Google Gemini via the google-genai SDK. Built for the free tier: it waits out per-minute
    limits, and when a model's daily quota is used up it moves on to the next configured model."""

    name = "Gemini"
    _BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}

    def __init__(self, cfg: dict):
        from google import genai
        from google.genai import errors, types

        self.types, self.errors = types, errors
        llm = cfg["llm"]
        self.client = genai.Client(api_key=_gemini_key())
        primary = llm.get("gemini_model") or "gemini-3.6-flash"
        extra = [m for m in (llm.get("gemini_fallback_models") or []) if m and m != primary]
        self.models = [primary] + extra
        # How hard the model "thinks" before writing scripts (minimal | low | medium | high).
        # Topic picks always use "low". Higher is slower on the free tier.
        self.thinking = (llm.get("gemini_thinking") or "medium").lower()
        self._available: list[str] | None = None
        self._resolved: dict[str, str] = {}
        self._no_thinking: set[str] = set()  # models that rejected a thinking level

    # -- model resolution ---------------------------------------------------

    def _list_models(self) -> list[str]:
        if self._available is None:
            names = []
            for m in self.client.models.list():
                if "generateContent" in (getattr(m, "supported_actions", None) or []):
                    names.append(str(m.name).split("/", 1)[-1])
            self._available = names
        return self._available

    def _substitute(self, wanted: str) -> str | None:
        """Newest available Flash (or Flash-Lite) text model, for when a configured name is retired."""
        lite = "lite" in wanted
        unwanted = ("image", "tts", "audio", "live", "embedding", "robotics", "computer", "native")
        candidates = [n for n in self._list_models()
                      if "gemini" in n and "flash" in n and ("lite" in n) == lite
                      and not any(u in n for u in unwanted)]
        if not candidates:
            return None

        def rank(name: str):
            # Aliases first, then stable over preview (previews get tighter free limits), then newest.
            m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
            version = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
            return ("latest" in name, "preview" not in name and "exp" not in name, version)

        return max(candidates, key=rank)

    # -- calls ----------------------------------------------------------------

    def _call(self, model: str, contents: list, config, patient: bool = True):
        """patient=False (optional steps like research): give up on the first rate limit instead of waiting."""
        for attempt in range(4):
            try:
                return self.client.models.generate_content(model=model, contents=contents, config=config)
            except self.errors.APIError as exc:
                code = getattr(exc, "code", None)
                text = str(exc)
                if code == 429:
                    quota = re.search(r"quotaId['\"]?\s*:\s*['\"]([\w-]+)", text)
                    which = quota.group(1) if quota else "unknown quota"
                    if re.search(r"PerDay|per day|daily", text, re.I):
                        raise _DailyLimit(text) from exc
                    if attempt >= 2 or not patient:
                        raise _Unavailable(text) from exc
                    wait = min(90, _retry_seconds(text) or 20 * (attempt + 1))
                    log.info("Gemini per-minute limit reached on %s (%s); waiting %ds", model, which, wait)
                    time.sleep(wait)
                    continue
                if code == 404:
                    raise _ModelMissing(text) from exc
                if code == 504 or "DEADLINE_EXCEEDED" in text:
                    raise _Unavailable(text) from exc  # it already used the whole timeout
                if code in (500, 502, 503):
                    if attempt >= 2:
                        raise _Unavailable(text) from exc
                    log.info("Gemini is busy (%s); retrying shortly", code)
                    time.sleep(8 * (attempt + 1))
                    continue
                if code in (400, 401, 403) and re.search(r"api[ _]?key|permission|unauthenticated", text, re.I):
                    raise RuntimeError("Gemini rejected the API key. Check GEMINI_API_KEY in .env "
                                       "(create one at https://aistudio.google.com).") from exc
                if code == 400 and re.search(r"thinking", text, re.I):
                    raise _BadThinking(text) from exc
                raise RuntimeError(f"Gemini error {code}: {getattr(exc, 'message', None) or text}") from exc
            except Exception as exc:  # transport errors from the HTTP library
                name = type(exc).__name__.lower()
                if "timeout" in name:
                    raise _Unavailable(str(exc)) from exc
                if ("connect" in name or "protocol" in name or "network" in name) and attempt < 2:
                    log.info("Network problem talking to Gemini (%s); retrying", type(exc).__name__)
                    time.sleep(5 * (attempt + 1))
                    continue
                raise
        raise _Unavailable("no answer after retries")

    def _checked(self, resp):
        candidates = resp.candidates or []
        if not candidates:
            feedback = getattr(resp, "prompt_feedback", None)
            reason = getattr(feedback, "block_reason", None)
            raise RuntimeError(f"Gemini returned no answer{f' ({reason})' if reason else ''}. Try a different topic.")
        finish = candidates[0].finish_reason
        reason = getattr(finish, "name", str(finish or ""))
        if reason == "MAX_TOKENS":
            raise RuntimeError("Gemini ran out of output tokens before finishing.")
        if reason in self._BLOCKED:
            raise RuntimeError(f"Gemini blocked the response ({reason}). Try a different topic.")
        return resp

    def _generate(self, messages: list[dict], *, system: str, schema: dict | None = None,
                  tools: list | None = None, max_tokens: int = 8192, thinking: str | None = None,
                  timeout_s: int = 300, models: list[str] | None = None, patient: bool = True):
        types = self.types

        def parts(content) -> list:
            """A message is plain text, or a list mixing text and JPEG bytes (images)."""
            if isinstance(content, str):
                return [types.Part.from_text(text=content)]
            return [types.Part.from_bytes(data=bytes(c), mime_type="image/jpeg")
                    if isinstance(c, (bytes, bytearray)) else types.Part.from_text(text=str(c)) for c in content]

        contents = [types.Content(role="model" if m["role"] == "assistant" else "user", parts=parts(m["content"]))
                    for m in messages]

        def config_for(model: str):
            kwargs: dict[str, Any] = {
                "system_instruction": system,
                "max_output_tokens": max_tokens,
                # Without a timeout a stalled free-tier request would wait forever.
                "http_options": types.HttpOptions(timeout=int(timeout_s * 1000)),
            }
            if schema:
                kwargs.update(response_mime_type="application/json", response_json_schema=schema)
            if tools:
                kwargs["tools"] = tools
            if thinking and model not in self._no_thinking:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking.upper())
            return types.GenerateContentConfig(**kwargs)

        def attempt(model: str):
            try:
                return self._checked(self._call(model, contents, config_for(model), patient))
            except _BadThinking:
                log.info("Gemini %s doesn't accept thinking level %r; retrying without it.", model, thinking)
                self._no_thinking.add(model)
                return self._checked(self._call(model, contents, config_for(model), patient))

        problems: list[str] = []
        for wanted in (models or self.models):
            model = self._resolved.get(wanted, wanted)
            try:
                try:
                    return attempt(model)
                except _ModelMissing:
                    substitute = self._substitute(wanted)
                    if not substitute or substitute == model:
                        problems.append(f"{wanted}: model not available")
                        log.warning("Gemini model %s is not available to this key.", wanted)
                        continue
                    log.info("Gemini model %s not found; using %s instead.", wanted, substitute)
                    self._resolved[wanted] = model = substitute
                    return attempt(substitute)
            except _DailyLimit:
                problems.append(f"{model}: free daily limit reached")
                log.warning("Gemini %s reached its free daily limit; trying the next model.", model)
            except _Unavailable:
                problems.append(f"{model}: overloaded or too slow")
                log.warning("Gemini %s is overloaded or too slow right now; trying the next model.", model)
        if problems and all("daily limit" in p for p in problems):
            raise RuntimeError("Gemini's free daily limit is used up for every configured model. "
                               "It resets at midnight Pacific time.")
        if any("overloaded" in p for p in problems):
            raise AIBusyError("No Gemini model could answer right now (" + "; ".join(problems)
                              + "). The free tier is probably busy; the autopilot retries later.")
        raise RuntimeError("No Gemini model could answer (" + "; ".join(problems)
                           + "). Check gemini_model and gemini_fallback_models in config.yaml.")

    def json_call(self, messages: list[dict], schema: dict, model_cls, *, system: str, max_tokens: int,
                  effort: str | None = None):
        # effort="low" marks quick steps (topic picks): little thinking, short timeout.
        quick = effort == "low"
        thinking = "low" if quick else self.thinking
        # A healthy model answers in seconds to a couple of minutes; past this it's overloaded,
        # so move on to the next model instead of waiting.
        timeout_s = 120 if quick and max_tokens <= 8000 else 300
        last_err: Exception | None = None
        for attempt in range(2):
            resp = self._generate(messages, system=system, schema=schema, max_tokens=max_tokens,
                                  thinking=thinking, timeout_s=timeout_s)
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (resp.text or "").strip())
            try:
                return model_cls.model_validate_json(text), text
            except ValidationError as exc:
                last_err = exc
                log.warning("Gemini returned JSON that did not validate (attempt %d): %s", attempt + 1, exc)
        raise RuntimeError(f"Gemini returned invalid JSON twice: {last_err}")

    def research(self, prompt: str) -> tuple[str, list[dict]]:
        """Grounded with Google Search (may need a paid tier, depending on Google's current limits).
        Optional step: one model, short timeout, no waiting on rate limits - if it can't run right
        away, the script is written without it instead of delaying the whole video."""
        types = self.types
        resp = self._generate([{"role": "user", "content": prompt}], system=RESEARCH_SYSTEM,
                              tools=[types.Tool(google_search=types.GoogleSearch())], max_tokens=8192,
                              thinking=self.thinking, timeout_s=150, models=self.models[:1], patient=False)
        sources: list[dict] = []
        meta = getattr(resp.candidates[0], "grounding_metadata", None)
        for chunk in getattr(meta, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            uri = getattr(web, "uri", None)
            if uri and "grounding-api-redirect" not in uri:  # redirect links are useless in descriptions
                sources.append({"title": getattr(web, "title", None) or uri, "url": uri})
        return resp.text or "", sources[:6]


# ---------------------------------------------------------------- script writer


class Idea(BaseModel):
    topic: str
    angle: str
    pillar: str
    format: str


class IdeaList(BaseModel):
    ideas: list[Idea]


IDEAS_SCHEMA = _obj({"ideas": {"type": "array", "items": _obj({
    "topic": _STR, "angle": _STR, "pillar": _STR, "format": {"type": "string", "enum": ["short", "long"]},
})}})


class FrameVerdict(BaseModel):
    index: int
    fit: str
    reason: str


class FrameJudgement(BaseModel):
    frames: list[FrameVerdict]
    best_thumbnail: int


JUDGE_SCHEMA = _obj({
    "frames": {"type": "array", "items": _obj({
        "index": {"type": "integer"},
        "fit": {"type": "string", "enum": ["good", "ok", "close", "bad"]},
        "reason": _STR,
    })},
    "best_thumbnail": {"type": "integer"},
})

EDITOR_SYSTEM = ("You are the picture editor of a faceless YouTube channel. You check that every shot shows something "
                 "that fits what the narrator is saying, and you reject misleading or unprofessional footage.")


class ScriptWriter:
    def __init__(self, cfg: dict, profile: dict | None = None):
        self.cfg = cfg
        self.profile = profile  # learned channel profile (see insights.py), if any
        provider = provider_of(cfg)
        if provider == "gemini":
            self.backend = GeminiBackend(cfg)
        elif provider == "claude":
            self.backend = ClaudeBackend(cfg)
        else:
            raise ValueError(f"Unknown llm.provider {provider!r} in config.yaml (use gemini or claude)")
        self.name = self.backend.name

    def _covered(self, recent_topics: list[str]) -> str:
        """Topics already done: this app's own videos plus everything already on the channel."""
        seen, out = set(), []
        for t in list(recent_topics) + list((self.profile or {}).get("past_titles", [])):
            key = t.lower().strip()
            if key and key not in seen:
                seen.add(key)
                out.append(t)
        return "\n".join(f"- {t}" for t in out[:120]) or "- (nothing yet)"

    def _profile_text(self) -> str:
        from .insights import prompt_block

        block = prompt_block(self.profile)
        try:  # the weekly report's lessons: do more of what worked on this channel
            from .report import lessons_block

            lessons = lessons_block()
        except Exception:
            lessons = ""
        try:  # topics viewers asked for in the comments
            from .growth import requests_block

            asked = requests_block()
        except Exception:
            asked = ""
        try:  # proven ideas from small channels' breakout videos
            from .growth import gold_block

            gold = gold_block()
        except Exception:
            gold = ""
        try:  # how much viewers want each subject ("market cap")
            from .growth import interest_block

            interest = interest_block()
        except Exception:
            interest = ""
        block = "\n\n".join(b for b in (block, lessons, asked, gold, interest) if b)
        return f"\n{block}\n" if block else ""

    def judge_frames(self, title: str, topic: str, fmt: str,
                     items: list[tuple[int, str, bytes]]) -> FrameJudgement:
        """Look at one frame per shot (as the viewer will see it) and rate how well it fits its narration."""
        kind = "vertical YouTube Short" if fmt == "short" else "long-form YouTube video"
        content: list = [f"""Video: {kind} titled "{title}" about: {topic}

Each numbered frame below comes from one shot, cropped exactly as viewers will see it, with the narration
heard over it. Rate every frame:
- good: clearly shows what the line or the video is about.
- ok: generic but believable footage of the video's own world (e.g. open ocean in a submarine video, a rocket
  launch in a space-mission video, a fighter jet in an air-force video, a starfield or telescope in an astronomy
  video).
- bad: misleading or unrelated (wrong object, vehicle or place - e.g. a swimming pool for a submarine, the Moon
  for Venus, a passenger airliner for a missile, a toy or model for the real thing). Pretty everyday scenery is
  bad too when the line isn't about it: a forest, lake, beach, sunset over water, city street, flowers or
  people's daily life over a line about planets, an astronomer's discovery, a missile or a warship - viewers see
  it as filler and swipe away. Also bad: prominent on-screen text, captions, logos or watermarks, a person
  talking to the camera, a blank frame or a title card, or a blurry, out-of-focus, pixelated or smeared picture
  (soft focus on the subject, only a blurred background, the subject cut off by the frame edge). Calm empty sky
  or space is fine if it is sharp.
- When a line starts with "[shows: NAME]", that shot should show that exact machine, place or animal. A clearly
  different model of the same kind is close, not good (an F-16 or a MiG-21 for "HAL Tejas", a Tomahawk for
  "BrahMos", an American carrier for "INS Vikrant", another truck-mounted rocket launcher for "Pinaka"); viewers
  who know the subject notice, so it's swapped when something better exists. A different kind of thing is bad
  (a space rocket or a submarine for a truck-mounted launcher). If you can't tell which model it is, judge it as
  usual.
Also give best_thumbnail: the index of the most striking frame that clearly shows the video's main subject
(use a "good" frame). Return each index exactly once."""]
        for index, line, jpeg in items:
            content += [f"Frame {index}. Narration: \"{line}\"", jpeg]
        result, _ = self.backend.json_call([{"role": "user", "content": content}], JUDGE_SCHEMA, FrameJudgement,
                                           system=EDITOR_SYSTEM, max_tokens=16000, effort="low")
        return result

    def brainstorm(self, count: int, recent_topics: list[str]) -> list[Idea]:
        """A batch of fresh topic ideas tailored to the channel (one AI request)."""
        ch = self.cfg["channel"]
        pillars = "\n".join(f"- {p['name']}: {p['description']}" for p in ch["pillars"])
        makes_long = any(i.get("format") == "long" for i in (self.cfg.get("autopilot") or {}).get("schedule") or [])
        formats = ('Mostly Shorts ("short"); at most one in five can be a long video ("long").' if makes_long else
                   'All Shorts ("short"): long videos are paused for now.')
        prompt = f"""You plan content for the faceless YouTube channel "{ch['name']}".
Audience: {ch['audience']}
Tone: {ch['tone']}
Language: {ch.get('language_name', 'English')}
{self._profile_text()}
Content pillars (use these exact names in "pillar"):
{pillars}

Already covered on the channel (do not repeat or overlap closely):
{self._covered(recent_topics)}

{WINNING_FORMAT}

Suggest {count} fresh, specific video ideas this audience would click, spread across the pillars. {formats}
Each "topic" is the video's question or problem in a few words (e.g. "Why Tejas is built to be unstable");
"angle" is one sentence with the surprising answer or takeaway. Prefer well-documented facts and subjects that
stock footage can show.{SHORT_TOPIC}
Factual and brand-safe: no misinformation, no inflammatory or partisan takes on wars or conflicts."""
        result, _ = self.backend.json_call([{"role": "user", "content": prompt}], IDEAS_SCHEMA, IdeaList,
                                           system=WRITER_SYSTEM, max_tokens=12000, effort="low")
        return result.ideas[:count]

    def revise_packaging(self, script: VideoScript, fix: str, pillar: dict, animated: bool = False) -> VideoScript:
        """The script with its title, hook, cover text and first lines reworked as the viral checklist's editor
        suggests (scriptcheck.viral_check); facts, scenes and length stay."""
        schema = ANIM_SCRIPT_SCHEMA if animated else SCRIPT_SCHEMA
        current = script.model_dump(exclude={"packaging"})
        messages = [{"role": "user", "content": _revise_note(fix) + "\n\nTHE SCRIPT:\n"
                     + json.dumps(current, ensure_ascii=False)}]
        revised, _ = self.backend.json_call(messages, schema, VideoScript, system=WRITER_SYSTEM, max_tokens=32000)
        revised = clean_script(revised, pillar)
        revised.packaging = dict(script.packaging)
        if len(revised.scenes) != len(script.scenes):  # the rewrite went further than asked: keep the original
            raise ValueError("the revision changed the scenes")
        return revised

    def pick_topic(self, pillar: dict, fmt: str, recent_topics: list[str]) -> TopicIdea:
        ch = self.cfg["channel"]
        brief = format_brief(fmt, self.cfg)
        recent = self._covered(recent_topics)
        import random

        kinds = self.cfg.get("topics") or {}
        hardware = re.search(r"missile|jet|warship|navy|air force|space|isro|rocket", pillar["name"], re.I)
        if fmt == "long":
            shape = LONG_COUNTDOWN if random.random() < float(kinds.get("long_countdown_share", 0.5)) \
                else LONG_FROM_HITS
        else:
            shape = SHORT_VERSUS if hardware and random.random() < float(kinds.get("short_versus_share", 0.25)) \
                else ""
        prompt = f"""You run content for a faceless YouTube channel called "{ch['name']}".

Content pillar: {pillar['name']}: {pillar['description']}
Audience: {ch['audience']}
Format: {brief['label']}
Language: {ch.get('language_name', 'English')}
{self._profile_text()}
Topics the channel already covered (do not repeat them or overlap closely):
{recent}

{WINNING_FORMAT}

Pick ONE fresh, specific topic for this pillar that would make the audience stop scrolling and suits the format.
Prefer topics whose key facts are well established and verifiable, and that ordinary stock footage can illustrate.{shape}
"topic" is the video's question or problem in a few words (e.g. "Why Tejas is built to be unstable").
"angle" is one sentence with the surprising answer or takeaway.{SHORT_TOPIC if fmt == "short" else ""}
Picture the thumbnail BEFORE you settle on the topic (MrBeast sketches it before an idea goes on the calendar: if
the thumbnail is weak, the idea is weak). "thumbnail" is one line: the one striking thing on the cover (a real
object, place or image stock footage can show) and a 1-4 word label, e.g. "a Tejas banking hard, label: UNSTABLE
ON PURPOSE" or "Saturn's rings edge-on, label: RINGS VANISHING". If no strong thumbnail comes to mind for a topic, pick a different topic."""
        idea, _ = self.backend.json_call([{"role": "user", "content": prompt}], TOPIC_SCHEMA, TopicIdea,
                                         system=WRITER_SYSTEM, max_tokens=8000, effort="low")
        return idea

    def research(self, topic: str, angle: str) -> tuple[str, list[dict]]:
        """Web-search the topic. Returns (notes, sources[{title,url}])."""
        today = dt.date.today().isoformat()
        prompt = f"""Research this topic for a YouTube video script: "{topic}"
Angle: {angle}
Today's date: {today}

Use web search to verify the key facts, numbers and dates, check whether anything changed recently,
and find one or two surprising details most people don't know. Explain the mechanism behind the topic step by
step: how the thing actually works, in plain words, with the numbers that show it (this is what the video is built
on).

Reply with concise research notes: bullet points of verified facts (with numbers where useful), each
ending with its source URL in parentheses. Then a short "Uncertain or disputed" list for anything shaky.
No intro or outro."""
        return self.backend.research(prompt)

    def write_script(self, topic: str, angle: str, pillar: dict, fmt: str, notes: str,
                     style: str = "footage", cover: str = "", outro: bool = False) -> VideoScript:
        """style "animated": a "what if" story drawn in code (anim_spec.ANIM_RULES); else narration over footage."""
        ch = self.cfg["channel"]
        animated = style == "animated"
        schema = ANIM_SCRIPT_SCHEMA if animated else SCRIPT_SCHEMA
        brief = format_brief(fmt, self.cfg, pillar)
        if fmt == "short":
            brief = short_length_test(brief, self.cfg)
            # This Short's own packaging (see TITLE_FORMS): never the same title form as the last Short, nor the
            # same opening or story shape as the last two. Drawn Shorts keep their what-if opening and shape.
            form = variety.pick("title_form", {k: w for k, (w, _) in TITLE_FORMS.items()}, avoid=1)
            # Openings and story shapes this channel's own Shorts measured as better come up more often.
            from .insights import packaging_weights
            opening = "" if animated else variety.pick("opening", packaging_weights("opening", OPENINGS), avoid=2)
            shape = "" if animated else variety.pick("shape", packaging_weights("shape", SHAPES), avoid=2)
            log.info("This Short: %s title, %s opening, %s story", form, opening or "what-if", shape or "what-if")
            try:
                from . import history
                recent_titles = [r["title"] for r in history.recent(40) if r.get("title")][:25]
            except Exception:
                recent_titles = []
            avoid_titles = ("\n  Recent titles on this channel: don't start yours with the same first three words as"
                            " any of these, and don't copy their pattern:\n"
                            + "\n".join(f"  - {t}" for t in recent_titles[:15])) if recent_titles else ""
            packaging = (f"""- This video's opening (scene 1): {OPENINGS[opening]}
- This video's story shape: {SHAPES[shape]}
""" if not animated else "")
            structure = f"""Format: YouTube Short, vertical, about {brief['seconds']} seconds = about {brief['words']} spoken words in total.
- 8 to 14 scenes. Each scene's narration is one or two short sentences.
- Scene 1 is the hook: one line of at most 10 words (under 2 seconds spoken), in this video's opening style
  (below), creating instant curiosity or tension. Viewers decide to swipe in the first second, so the most
  surprising concrete detail goes first. No greeting, no "did you know", no "in this video".
  Before you write it, draft five different hooks for this video (the most surprising number; a danger or close
  call; a contradiction of what people assume; a sharp question; the strangest concrete detail), then use the one
  a scrolling viewer could least ignore that the video fully pays off.
- Scene 1 SHOWS the main subject from the very first frame, in action: the jet, the missile, the crow, not a slow
  scene that builds up to it (footage: its first visual_queries phrase names the subject doing something, e.g.
  "Rafale takeoff", "BrahMos missile launch", "crow close up"; a drawn scene: the subject's prop or icon is in it).
  It's the main reason viewers stay past the first second (measured on this channel: 54% stay on the best Shorts,
  41% on the rest).
- Every line must earn its place: if a line only adds background, cut it. No slow start, no recap at the end.
- Scenes 2-4 (seconds 2 to 12) are where this channel loses most viewers (measured: winners keep about 90% there,
  the rest drop to 30-60%). Right after the hook, give the most surprising concrete detail or raise the stakes
  ("Five calves. Buried at night. Legs up."), never background, definitions or history. Each of these lines should
  open a new small question the next line answers.
- ONE MECHANISM, NOT ONE FACT. The Short explains how one thing actually works, the mechanism behind the
  topic's question, instead of piling up facts about the subject, with ONE "wait, HOW?" turn: a short line that
  flips what the viewer assumed. Where the turn comes and how the story builds to it follows this video's story
  shape (below). turn_scene is the scene with that turn line. Only one turn: no second twist, no list of unrelated
  facts.
{packaging}- Keep momentum: a new detail or image every few seconds, building toward the most surprising point.
- The last line pays the video off and flows naturally back into the first line, so the Short loops; or it
  asks the viewer one short question that's easy to answer in a comment.
- Title (this replaces the general title rule below for Shorts): name the system or thing exactly as it's known
  (BrahMos, Tejas, Akashteer, Rudram, INS Vikrant, Chandrayaan-3), with "India's" before it when that helps, in
  this form: {TITLE_FORMS[form][1]}
  An "X vs Y" comparison keeps its two names first, whatever the form. All 5 title_options follow this form,
  each built on a different detail. The final scene must fully pay the title off. Never "wait for it", "watch
  till the end", "don't skip" or "don't click the sound".{avoid_titles}
- No calls to action ("subscribe", "follow for more").
- Loop ending: Shorts replay automatically, and replays count as views. After the final scene delivers the
  payoff, its last words lead straight back into the first line, so the end flows into the start without a
  seam. E.g. first line "India lands fighter jets on public highways." and last line "...and that's exactly
  why" (the video restarts:) "India lands fighter jets on public highways." The last line must still make sense
  on its own; never end on "watch again" or a cliffhanger the video doesn't answer.
- "chapter" is an empty string for every scene.

{OUTLIER_RULES}"""
            try:  # what this channel's own Shorts measured: which openings kept viewers, which lost them
                from .insights import openings_block
                measured = openings_block()
            except Exception:
                measured = ""
            if measured:
                structure += "\n\n" + measured
        else:
            form = ""
            opening = long_opening = variety.pick("long_opening", {k: 1.0 for k in OPENINGS}, avoid=2)
            shape = ""
            scenes_hint = max(30, brief["words"] // 24)
            structure = f"""Format: long-form video of about {brief['seconds'] // 60} minutes = about {brief['words']} spoken words in total.
This length matters: write the complete script, not a summary - at least {int(brief['words'] * 0.9)} words of
narration in total. Aim for roughly {scenes_hint} scenes.
- Open with a 2-4 sentence hook that sets up the video's one big question or problem, then promise the payoff.
  The first sentence follows this video's opening style: {OPENINGS[long_opening]}
- Then 4 to 7 sections. The first scene of each section has a 2-5 word "chapter" title; all other scenes
  use an empty string. The very first scene's chapter is "Intro".
- Each scene's narration is 1-3 sentences (roughly 15-35 words).
- Use open loops and smooth transitions; vary the rhythm; add concrete examples, comparisons and mini-stories.
- Don't ask viewers to subscribe anywhere in the narration (a channel check on 7 Dec 2026 flagged the same
  subscribe line in every script as a mass-production sign; the description already has the link).
- End on the payoff and one specific question for the comments about this video's subject, in your own words.
  No recap of what was just said.

Long videos are found through YouTube search, not the Shorts feed, and keep getting found for months. So for
this video the metadata rules below change like this:
- title: built on the exact phrase people type into YouTube search, with the subject's name in the first few
  words: "How Does BrahMos Work?", "Why Is Tejas Built to Be Unstable?", "How India's Agni-5 Hits a Target 5,000
  km Away". A clear how/why question beats a clever one; still under 70 characters and still honest. A video
  that covers a complete set may be titled "Every ...": "Every Fighter Jet the IAF Has Flown", "Every Moon
  Landing Attempt Since 1959" (it must really cover every one).
- description: 4-6 sentences. The first sentence contains the main search phrase word for word (e.g. "How does
  BrahMos work?") and says what the video answers. Then work in 3-5 related things people also search for,
  naturally (other names, the numbers, comparisons such as "BrahMos vs Tomahawk"). Still no hashtags or links.
- tags: start with the exact search phrases (the main one first), then the broad ones."""

        if animated:
            structure += "\n\n" + ANIM_RULES
        prompt = f"""Write a video script.

Topic: {topic}
Angle: {angle}
Channel: {ch['name']} | pillar: {pillar['name']}: {pillar['description']}
Audience: {ch['audience']}
Tone: {ch['tone']}
Language: write everything in {ch.get('language_name', 'English')}.
{self._profile_text()}
Research notes:
{notes.strip() if notes else "(none: use only facts you are certain of)"}

{WINNING_FORMAT}

{structure}

Writing rules:
- Write for the ear: short sentences, plain words, concrete images, natural spoken rhythm. Contractions are good.
  Vary the rhythm so the narrator doesn't sound flat: mix short punchy lines ("Here's the catch.") with longer
  ones, ask the viewer a question now and then, and end each line on its most important word. Use commas where a
  narrator would naturally pause.
- Sound like a person who knows this subject, not like an AI. Viewers swipe away the moment a video "sounds AI":
  - The first line is a concrete, specific hook (a Short: in its opening style above), e.g. "In 1986, a Soviet
    sub surfaced with a hole in its side." Never open with "Imagine...", "Did you know...", "Have you
    ever wondered...", "In a world where...", "Picture this", "Welcome back" or "In this video".
  - Never use these AI tells: delve, testament, tapestry, game-changer, unleash, unveil, embark, realm,
    captivating, fascinating, remarkable, intricate, meticulous, pivotal, groundbreaking, revolutionary, cutting-edge,
    "stands as", "a true marvel", "buckle up", "let's dive in", "the answer may surprise you", "but here's the twist",
    "not just X, but Y", "it's not just about", "in today's world", "ever-evolving", "in conclusion".
  - Prefer plain verbs and specifics over adjectives: say what it does and the number, not how "incredible" it is.
  - No neat summary at the end of every line, and no list of three adjectives. Talk to one viewer.
- Accuracy first. Use the research notes for facts and numbers. Never invent statistics, quotes or studies.
  If you are not sure something is true, leave it out.
- Write numbers the way a narrator would say them ("about 3,000", "in 1969", "40 percent").
- No emojis, hashtags, stage directions, URLs or speaker labels inside narration.
- visual_queries: 1-3 footage search phrases per scene, each 1-4 plain words naming something real and
  visible that matches the line. When the line is about a specific aircraft, missile, ship, submarine, rocket,
  spacecraft, place or animal, the FIRST phrase names it the way an encyclopedia would ("HAL Tejas",
  "BrahMos missile launch", "INS Vikrant", "PSLV launch", "Chandrayaan-3 lander", "Sukhoi Su-30MKI"): that finds
  real footage and photos of it. The other phrases are generic stock footage ("fighter jet takeoff", "warship sea",
  "octopus underwater", "city night timelapse"). No logos, politicians, celebrities, on-screen text or abstract
  ideas.
- subject: when the line is about one specific aircraft, missile, ship, submarine, rocket, spacecraft, vehicle,
  place or animal, its exact name with the variant if the line names one ("HAL Tejas Mk1A", "BrahMos-ER", "INS
  Arihant", "Antonov An-225"); viewers notice when a different jet or missile is shown. "" when the line isn't
  about one specific thing.
- callout: the one key number of the line, shown big on screen as the narrator says it: the number with its
  unit in capitals, 1-3 words ("MACH 2.8", "45,000 TONNES", "290 KM", "3X FASTER", "-40°C"). The number must be
  in that scene's narration. Only for numbers that make the point hit harder; at most one scene in three; never
  in scene 1; "" everywhere else. (Animated videos: follow the animated rules above instead.)
- Ranked lists: if the video counts down a ranked list ("top 5", "deadliest", "ranked by"), set ranking_title
  to a short on-screen title of 2-6 words (e.g. "TOP 5 FASTEST FIGHTER JETS"). On the first scene of each item,
  set rank to its place in the countdown (count down: 5, 4, 3, 2, 1) and rank_label to the item's short name
  (1-3 words, e.g. "Rafale"). Every other scene has rank 0 and rank_label "".
  If the video is not a ranked list, ranking_title is "" and every scene has rank 0.

Metadata rules:
- title_options: before choosing the title, write 5 genuinely different titles for this video, each from a
  different angle: the question itself; a number; the single most surprising concrete detail; the stakes or
  danger; a contrast ("India's Rafale does this, France's can't"). Each follows the title rule below. Then pick
  the strongest as "title": the one that gives the most specific reason to click and that the video fully pays
  off. Prefer titles with one unexpected concrete detail that makes the subject far more interesting (MrBeast's
  example: "I spent 50 hours in ketchup" beats "I spent 50 hours in my front yard" for the same effort).
  Idea, title and thumbnail decide most of a video's views, so take the most care here.
- Words that pull clicks (secret, mistake, wrong, hidden, lost, never, first) only when literally true: "NASA's
  $125 Million Unit Mistake" (the Mars Climate Orbiter really was lost to a units mix-up), never as hype. A famous
  name people search for (SpaceX, Elon Musk, Einstein, Neil Armstrong, Kalpana Chawla, APJ Abdul Kalam, Hubble,
  Webb) goes in the title when that person or thing is really part of the story, never added for clicks.
- title: under 70 characters. Either the question itself ("Why Is India's Tejas Built to Be Unstable?") or a
  dramatic problem ("The Mars Rover That May Have to Rip Off Its Own Wheels"). (A Short follows the Short title
  rule above: always a Why/How question about one named system.) Never use "Explained",
  "Everything about", "All you need to know" or news-headline wording ("signs deal", "successful test",
  "just launched"). A ranked countdown may keep its ranking, ideally with stakes ("Which Indian Missile Is
  Fastest? Top 5 Ranked"). Honest: the video must pay the title off, with no absolute claims the facts don't
  back up ("Why Pralay Is So Hard to Intercept", not "Why Nothing Can Stop Pralay"). No hashtags or emojis.
- hook_text: the big text on screen for the first two seconds: 2-7 words, in capitals, that NAME the subject and
  state the tension, so a viewer knows what this is in one glance. Optionally a second line after " / " that
  twists it, e.g. "RAFALE ON A HIGHWAY / ON PURPOSE", "TEJAS: BUILT UNSTABLE" or "CROWS NEVER FORGET / A FACE".
  It must be literally true (tension, not hype: "BRAHMOS: HARD TO INTERCEPT", not "UNSTOPPABLE"). Different from
  the title; no emojis.
- end_question: one specific question shown big on screen during the last seconds, to get viewers commenting:
  4-10 words about this video's subject, easy to answer with a word or an opinion, e.g. "Would you land a Rafale
  on a highway?", "Which missile would you pick: BrahMos or Pralay?". Never "like and subscribe", "comment below"
  or a question about the channel. It also becomes the channel's first comment under the video.
- description: 2-3 sentences summarising the video for search; no hashtags or links.
- tags: 10-15 search tags, mixing broad and specific.
- hashtags: 3 hashtags without the "#" sign.
- thumbnail_text_options: 3 different cover texts (each 2-4 words, following the thumbnail_text rule below), in
  this order: 1) exactly thumbnail_text; 2) SCALE: built on the most striking real number from the narration,
  with its unit ("1.5 MILLION KM", "-220°C COLD", "$10 BILLION EYE"), or another angle if the video has no striking
  number; 3) MYSTERY: what's hidden, unknown or sounds impossible, still literally true ("THIS SHOULDN'T EXIST",
  "NOT A STAR", "WHERE DID IT GO?").
- thumbnail_text: 2-4 punchy words (never more: a cover must still read at phone size) for the thumbnail that NAME
  the subject, so the cover alone says what the video
  is about, e.g. "BRAHMOS: HARD TO STOP", "PRALAY DODGES RADAR", "CROWS NEVER FORGET". Literally true, like the
  hook. The last word or two are highlighted, so put the strongest word last.
- music_mood: the background music that fits the story: "tense" (danger, stealth, a close call, hard to stop),
  "epic" (power, records, launches, national pride) or "curious" (a puzzle, nature, everyday science).
- versus_winner: only when the title compares two things ("BrahMos vs Tomahawk: ..."): "first" or "second" for
  the one the video's answer clearly favours (first = named first in the title); "none" for a tie, an answer that
  depends, or any video that isn't an "X vs Y" comparison. The thumbnail ticks the winner.
- turn_scene: the number of the scene (counting from 0) where the story turns: the first line of the answer,
  solution or reveal ("India just solved this...", "Here's the trick..."). The narrator takes a breath before it.
  Never 0 or 1; -1 if there's no clear turn.
- post_text: a post for the channel's Posts tab that tells subscribers about this video: 2-3 short lines, under
  280 characters. Open with the video's question or its most surprising true fact, tease the answer without
  giving it away, and end with a question that invites comments. Plain text, at most one emoji, no hashtags,
  links or "link below" (the link and hashtags are added automatically). Literally true, like the title."""

        if cover:
            prompt += f"\n- The cover planned for this video when its topic was picked: {cover}. Build thumbnail_text on it."
        rule = viewer_name_rule(self.cfg, "post")
        if rule:
            prompt += "\n" + rule.replace("- ", "- In post_text only: ", 1)
        if outro and fmt == "short":
            prompt += ("\n- This Short ends with the channel's outro line, which the app adds after your last line. So end"
                       " on the payoff itself: no loop back to the first line and no question for the comments.")
        messages = [{"role": "user", "content": prompt}]
        script, raw = self.backend.json_call(messages, schema, VideoScript, system=WRITER_SYSTEM,
                                             max_tokens=32000)
        words = script.word_count()
        tells = ai_tells(" ".join(s.narration for s in script.scenes))
        if tells:
            log.info("Script still has phrases that sound AI-written: %s", ", ".join(tells))
        target = brief["words"]
        too_short = fmt == "long" and words < 0.85 * target  # models tend to write long scripts short
        too_long = words > (1.35 if fmt == "short" else 2.0) * target  # a Short's length is tested: keep it near
        if too_short or too_long:
            log.info("Script length %d words vs target %d; asking %s to revise.", words, target, self.name)
            fix = (f"That draft has {words} spoken words but the target is about {target}. "
                   + ("Expand it to full length with more depth, examples and sections. "
                      if too_short else "Tighten it to the target length. ")
                   + "Return the complete revised script in the same JSON format.")
            revised, _ = self.backend.json_call(
                messages + [{"role": "assistant", "content": raw}, {"role": "user", "content": fix}],
                schema, VideoScript, system=WRITER_SYSTEM, max_tokens=32000)
            if abs(revised.word_count() - target) < abs(words - target):
                script = revised
        script = clean_script(script, pillar)
        if fmt == "short":
            script.title = vary_title(script.title, script.title_options, form, recent_titles)
        script.packaging = {k: v for k, v in (("title_form", form), ("opening", opening), ("shape", shape)) if v}
        return script


def _revise_note(fix: str) -> str:
    return f"""Improve this script's packaging so it ticks more boxes of a viral checklist. The editor says:
{fix}

Change only what that needs: the title (keep its form: a question stays a question, a statement a statement),
title_options, hook_text, thumbnail_text and its options, and the first two or three scenes' narration. Keep every
fact, number and name exactly as true as it is now: add nothing the research didn't support, no hype. Keep the
same scenes, visuals and length. Return the complete script in the same JSON format."""


def _versus(title: str) -> bool:
    return bool(re.search(r"\bvs\.?\b|\bversus\b", title.lower()))


def _asks_why_how(title: str) -> bool:
    """A Why/How question title, or an "X vs Y" comparison (which asks its question after the names)."""
    t = title.strip().lower()
    return t.startswith(("why ", "how ")) or _versus(t)


def _opening_words(title: str) -> str:
    """The first three words, for spotting titles that all start alike ("how did india", "why does india")."""
    return " ".join(re.sub(r"[^\w\s'-]", " ", title.lower()).split()[:3])


def _fits_form(title: str, form: str) -> bool:
    if _versus(title):
        return True  # a comparison keeps its "X vs Y" title whatever the form
    if title.strip().lower().startswith("what if"):
        return False  # a hypothetical names no real system (channel review, 7 Dec 2026)
    if form == "why_how":
        return _asks_why_how(title)
    t = title.strip().lower()
    if t.startswith(("why ", "how ")):
        return False
    if form == "number":
        return bool(re.search(r"\d", title))
    if form == "what_happened":
        return t.startswith(("what happens", "what happened", "what really happens", "what really happened"))
    if form == "wrong_about":
        return "wrong about" in t
    if form == "beneath":
        return bool(re.search(r"\b(beneath|inside|under|hidden|behind)\b", t))
    return True


def vary_title(title: str, options: list[str] | None, form: str, recent_titles: list[str] | None = None) -> str:
    """A Short's title in this video's title form (TITLE_FORMS) that doesn't start like a recent title (channel
    check, 7 Dec 2026: 22 of 30 titles opened with Why or How, often "How Did India" / "Why Does India"). The
    writer's pick if it fits; else the first of its other options that does; else the best compromise. An added
    second sentence after a question ("Why Is Tejas Unstable? The Reason Is Genius") is cut."""
    picks: list[str] = []
    for p in [title] + list(options or []):
        p = " ".join(str(p or "").split())
        if p and p not in picks:
            picks.append(p)
    if not picks:
        return title
    used = {_opening_words(t) for t in recent_titles or [] if t}
    fresh = [p for p in picks if _opening_words(p) not in used]
    real = [p for p in picks if not p.lower().startswith("what if")]  # titles that name a real thing
    best = (next((p for p in fresh if _fits_form(p, form)), None) or next((p for p in picks if _fits_form(p, form)), None)
            or next((p for p in fresh if p in real), None) or (real or picks)[0])
    if best != picks[0]:
        log.info("Short title changed to fit the %s form and differ from recent titles: %r -> %r", form, title, best)
    m = re.match(r"(.+?\?)\s+\S.*$", best)  # "Question? Promise." -> "Question?"
    return m.group(1) if m and not _versus(best) else best


def clean_hook(text: str) -> str:
    """At most two short lines of plain capitals, joined by " / " (empty if nothing usable)."""
    lines = []
    # Lines are separated by " / " (with spaces), so "240 KM/H TO ZERO" stays one line.
    for part in re.split(r"\s+/\s+", str(text or ""))[:2]:
        words = re.sub(r"[^\w\s'’:!?.,&%$#+/-]", " ", part).upper().split()
        line = ""
        for w in words:  # cut at a word boundary
            if len(line) + len(w) + 1 > 30:
                break
            line = f"{line} {w}".strip()
        if line:
            lines.append(line)
    return " / ".join(lines)


AI_TELLS = ("delve", "testament", "tapestry", "game-changer", "game changer", "unleash", "unveil", "embark", "realm",
            "captivating", "fascinating", "remarkable", "intricate", "meticulous", "pivotal", "groundbreaking",
            "revolutionary", "cutting-edge", "stands as", "true marvel", "buckle up", "dive in", "may surprise you",
            "here's the twist", "it's not just", "in today's world", "ever-evolving", "in conclusion", "imagine a",
            "did you know", "have you ever wondered", "in a world where", "picture this")


def ai_tells(text: str) -> list[str]:
    """Words and phrases that make narration sound machine-written (logged so the prompt can be tuned)."""
    low = text.lower()
    return [t for t in AI_TELLS if re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", low)]


def clean_script(script: VideoScript, pillar: dict | None = None) -> VideoScript:
    fallback = (pillar or {}).get("fallback_visuals") or ["abstract background"]
    scenes: list[Scene] = []
    last_rank = 0
    for i, scene in enumerate(script.scenes):
        text = " ".join(scene.narration.replace("\n", " ").split())
        if not text:
            continue
        queries = [" ".join(q.split()[:4]) for q in scene.visual_queries if q and q.strip()][:3]
        if not queries:
            queries = [fallback[i % len(fallback)]]
        rank = scene.rank if 0 < scene.rank <= 20 and scene.rank != last_rank else 0  # one badge per item
        last_rank = rank or last_rank
        scenes.append(Scene(narration=text, visual_queries=queries, chapter=(scene.chapter or "").strip(),
                            subject=" ".join(str(scene.subject or "").split())[:48],
                            rank=rank, rank_label=" ".join(scene.rank_label.split())[:28] if rank else "",
                            setting=scene.setting if scene.setting in SETTINGS else "",
                            action=scene.action if scene.action in ACTIONS else "",
                            mood=scene.mood if scene.mood in MOODS else "",
                            props=[p for p in scene.props if p in PROPS][:2],
                            callout=" ".join(str(scene.callout or "").split())[:24] if i else "",
                            others=max(0, min(2, int(scene.others or 0)))))
    if not scenes:
        raise RuntimeError("The script came back empty.")
    if sum(1 for s in scenes if s.rank) < 2:  # only real ranked lists get badges (a lone "#3" looks odd)
        for s in scenes:
            s.rank, s.rank_label = 0, ""
        script.ranking_title = ""
    script.ranking_title = " ".join(script.ranking_title.split())[:40]
    script.hook_text = clean_hook(script.hook_text or script.thumbnail_text)
    script.scenes = scenes
    script.title = " ".join(script.title.split())[:100]
    script.hashtags = [h.lstrip("#").replace(" ", "") for h in script.hashtags if h.strip()][:5]
    script.tags = [t.strip() for t in script.tags if t.strip()]
    script.post_text = clean_post(script.post_text)
    script.end_question = clean_end_question(script.end_question)
    mood = (script.music_mood or "").strip().lower()
    script.music_mood = mood if mood in ("tense", "epic", "curious") else ""
    winner = (script.versus_winner or "").strip().lower()
    script.versus_winner = winner if winner in ("first", "second") else ""
    turn = script.turn_scene if isinstance(script.turn_scene, int) else -1
    script.turn_scene = turn if 2 <= turn < len(script.scenes) else -1
    return script


def clean_end_question(text: str) -> str:
    """One question of at most 12 words, no links, hashtags, emojis or "subscribe/like" lines ("" if none fits)."""
    text = " ".join(re.sub(r"https?://\S+|#\w+|[^\w\s'’:,?!&%-]", " ", str(text or "")).split())
    if not text or re.search(r"\b(subscribe|like this|comment below|follow)\b", text, re.I):
        return ""
    words = text.split()[:12]
    text = " ".join(words).rstrip(",:;-")
    return text if text.endswith("?") else (text.rstrip(".!") + "?" if len(words) >= 3 else "")


def viewer_name_rule(cfg: dict, what: str) -> str:
    """A prompt line for the name the channel calls its viewers (channel.viewer_name), used now and then; "" when
    none is set."""
    name = " ".join(str((cfg.get("channel") or {}).get("viewer_name") or "").split())
    if not name:
        return ""
    return (f'- The channel calls its viewers "{name}". Now and then (about one {what} in 4, never in every one), '
            f'address them by it, e.g. "{name}, which one would you pick?". Never as a call to subscribe.')


def topic_areas(cfg: dict) -> str:
    """The channel's topic areas (its pillar names), for prompts: "Engines & Propulsion, Fighter Jets ..."."""
    names = [str(p.get("name")) for p in (cfg.get("channel") or {}).get("pillars") or [] if p.get("name")]
    return ", ".join(names) or "the channel's subjects"


def clean_post(text: str) -> str:
    """The channel post's own words: links and hashtags removed (added automatically), tidy lines."""
    text = re.sub(r"https?://\S+|www\.\S+", "", str(text or ""))
    text = re.sub(r"(^|\s)#\w+", " ", text)
    # "Link below:", "Watch here 👇", "full video in the description" would point at nothing (the link is added)
    text = re.sub(r"(?i)\b(?:link|watch(?: it)?|full video|video)\s+(?:is\s+)?(?:below|here|in (?:the )?(?:description|bio|"
                  r"comments))\b\s*[:.!]*\s*[👇⬇️⤵️]*", "", text)
    lines = [" ".join(line.split()) for line in text.replace("\r", "").split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):  # keep single blank lines between paragraphs
            out.append(line)
    return "\n".join(out).strip()[:600]
