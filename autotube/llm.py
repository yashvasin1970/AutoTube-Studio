"""Script writing with an LLM: topic ideas, optional web research, and the script itself.

Two interchangeable backends, chosen with `llm.provider` in config.yaml:
* gemini - Google's Gemini API (has a free tier)
* claude - Anthropic's Claude API (paid; strongest writing and research)
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from .anim_spec import ACTIONS, ANIM_RULES, MOODS, PROPS, SETTINGS
from .utils import TemporaryError, log

# ---------------------------------------------------------------- data models


class Scene(BaseModel):
    narration: str
    visual_queries: list[str] = []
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
    post_text: str = ""  # a YouTube channel post (Posts tab) announcing the video; link and hashtags are added

    def word_count(self) -> int:
        return sum(len(s.narration.split()) for s in self.scenes)


class TopicIdea(BaseModel):
    topic: str
    angle: str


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
    "post_text": _STR,
    "scenes": {"type": "array", "items": _obj({
        "narration": _STR,
        "visual_queries": _STR_LIST,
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

TOPIC_SCHEMA = _obj({"topic": _STR, "angle": _STR})

WRITER_SYSTEM = (
    "You write scripts for a faceless YouTube channel: a narrator's voice over stock footage, "
    "with captions on screen. You are known for hooks that stop the scroll, tight pacing, "
    "and facts that are actually true."
)

# What breaks out for small faceless channels in this niche (YouTube research, November 2026): Shorts built
# around ONE surprising question or problem, with question or problem titles. News recaps and "X Explained"
# titles did worst.
WINNING_FORMAT = """What gets views in this niche (from research on what breaks out for small faceless channels):
- Build the whole video around ONE specific, surprising question or problem, not an overview or a news recap.
  Examples that went viral: "Why is India's Tejas built to be unstable?", "How did Atlantis survive a shredded
  heat shield?", "The Mars Rover That May Have to Rip Off Its Own Wheels", "Why the Indian Navy Is So Feared".
- If the topic is news (a test, a deal, a launch), find the surprising question inside it: what makes it hard,
  dangerous, record-breaking or strange. Use the news facts as the evidence, not as the headline.
- On this channel, India's missiles, warships and space programme (DRDO, Indian Navy, ISRO, Indian space
  startups) and universal why/how questions anyone would ask (why crows pass grudges, how CAPTCHAs spot bots,
  why a message to Voyager takes 48 hours) get the most views. Updates about other countries' space hardware
  (a NASA probe manoeuvre, a SpaceX catch, a Chinese or US rocket plan) get almost none, so cover one only as a
  wonder question an ordinary viewer would ask.
- Curiosity, not exaggeration: the question is real and the answer is true. Never claim more than the facts
  support ("unstoppable", "impossible to track", "invincible", "can't be stopped" only if literally true)."""

# Learned on 25 Nov 2026 from the transcripts of breakout Shorts in this niche (vidIQ outliers: "This Missile Is
# Faster Than a Bullet" 8.9x its channel's usual views, "Why India Launched Its Own Space Atomic Clock" 76x, a Hindi
# Astra explainer 3.3x), following the "study what already works" method.
OUTLIER_RULES = """How the breakout Shorts in this niche are written (follow these):
- Open on the thing itself, as if pointing at it on screen, with one concrete claim: "This missile flies faster
  than a rifle bullet, just 10 metres above the sea." / "This rocket is rescuing India's satellite navigation."
  A question works too, but it must name the subject and be concrete.
- Within the first 10 seconds, say the video's one question out loud (the title's question). If the answer has
  parts, promise them with rising stakes ("three tricks, and the third is the scariest") and deliver them in order.
- Size every big number against something everyday: "3 tonnes, about as heavy as two cars", "lower than a
  three-storey building above the waves", "it tracks over 10,000 trains".
- Show the catch and how it was solved: the weak spot, the trade-off or the failure, then the clever fix.
- Once, put the viewer inside it in plain words: "If you were the pilot, would you turn back?" (never "Imagine").
- End on the payoff, or on one short question a viewer can answer in a comment. Never ask them to subscribe."""

LONG_FROM_HITS = """
For this long video, prefer the full story behind one of the channel's recent winning Shorts (listed above, if
any): the same subject, gone deeper, from a new angle. That isn't a repeat: viewers of that Short see the long
video linked from it and click through."""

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
        "fit": {"type": "string", "enum": ["good", "ok", "bad"]},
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
        return f"\n{block}\n" if block else ""

    def judge_frames(self, title: str, topic: str, fmt: str,
                     items: list[tuple[int, str, bytes]]) -> FrameJudgement:
        """Look at one frame per shot (as the viewer will see it) and rate how well it fits its narration."""
        kind = "vertical YouTube Short" if fmt == "short" else "long-form YouTube video"
        content: list = [f"""Video: {kind} titled "{title}" about: {topic}

Each numbered frame below comes from one shot, cropped exactly as viewers will see it, with the narration
heard over it. Rate every frame:
- good: clearly shows what the line or the video is about.
- ok: generic but believable footage for this video (e.g. open ocean in a submarine video, a rocket launch
  in a space-mission video, a fighter jet in an air-force video).
- bad: misleading or unrelated (wrong object, vehicle or place - e.g. a swimming pool for a submarine, the Moon
  for Venus, a passenger airliner for a missile, a toy or model for the real thing), or it shows prominent on-screen
  text, captions, logos or watermarks, or a person talking to the camera, or it is blank or a title card, or it
  looks blurry, out of focus, pixelated or smeared (soft focus on the subject, only a blurred background, the
  subject cut off by the frame edge). Calm empty sky or space is fine if it is sharp.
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

Suggest {count} fresh, specific video ideas this audience would click, spread across the pillars. Mostly Shorts
("short"); at most one in five can be a long video ("long"). Each "topic" is the video's question or problem in a
few words (e.g. "Why Tejas is built to be unstable"); "angle" is one sentence with the surprising answer or
takeaway. Prefer well-documented facts and subjects that stock footage can show.
Factual and brand-safe: no misinformation, no inflammatory or partisan takes on wars or conflicts."""
        result, _ = self.backend.json_call([{"role": "user", "content": prompt}], IDEAS_SCHEMA, IdeaList,
                                           system=WRITER_SYSTEM, max_tokens=12000, effort="low")
        return result.ideas[:count]

    def pick_topic(self, pillar: dict, fmt: str, recent_topics: list[str]) -> TopicIdea:
        ch = self.cfg["channel"]
        brief = format_brief(fmt, self.cfg)
        recent = self._covered(recent_topics)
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
Prefer topics whose key facts are well established and verifiable, and that ordinary stock footage can illustrate.{LONG_FROM_HITS if fmt == 'long' else ''}
"topic" is the video's question or problem in a few words (e.g. "Why Tejas is built to be unstable").
"angle" is one sentence with the surprising answer or takeaway."""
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
and find one or two surprising details most people don't know.

Reply with concise research notes: bullet points of verified facts (with numbers where useful), each
ending with its source URL in parentheses. Then a short "Uncertain or disputed" list for anything shaky.
No intro or outro."""
        return self.backend.research(prompt)

    def write_script(self, topic: str, angle: str, pillar: dict, fmt: str, notes: str,
                     style: str = "footage") -> VideoScript:
        """style "animated": a "what if" story drawn in code (anim_spec.ANIM_RULES); else narration over footage."""
        ch = self.cfg["channel"]
        animated = style == "animated"
        schema = ANIM_SCRIPT_SCHEMA if animated else SCRIPT_SCHEMA
        brief = format_brief(fmt, self.cfg, pillar)
        if fmt == "short":
            structure = f"""Format: YouTube Short, vertical, about {brief['seconds']} seconds = about {brief['words']} spoken words in total.
- 8 to 14 scenes. Each scene's narration is one or two short sentences.
- Scene 1 is the hook: one line of at most 10 words (under 2 seconds spoken) that asks the video's question or
  states its problem, creating instant curiosity or tension. Viewers decide to swipe in the first second, so the
  most surprising concrete detail goes first. No greeting, no "did you know", no "in this video".
- Every line must earn its place: if a line only adds background, cut it. No slow start, no recap at the end.
- Scenes 2-4 (seconds 2 to 12) are where this channel loses most viewers (measured: winners keep about 90% there,
  the rest drop to 30-60%). Right after the hook, give the most surprising concrete detail or raise the stakes
  ("Five calves. Buried at night. Legs up."), never background, definitions or history. Each of these lines should
  open a new small question the next line answers.
- Around the middle, add a twist or a new surprising fact, so viewers don't drift off halfway.
- Keep momentum: a new fact, twist or image every few seconds, building toward the most surprising point.
- The last line pays the video off and flows naturally back into the first line, so the Short loops; or it
  asks the viewer one short question that's easy to answer in a comment.
- The title makes people watch to the end: the question or problem, plus a short promise that the answer comes at
  the end, e.g. "Why Is Tejas Built to Be Unstable? The Reason Is Genius" or "ISRO Tried This Twice. The Second
  Time Was Wild". The final scene must deliver exactly that payoff. Never "wait for it", "watch till the end",
  "don't skip" or "don't click the sound".
- No calls to action ("subscribe", "follow for more").
- "chapter" is an empty string for every scene.

{OUTLIER_RULES}"""
        else:
            scenes_hint = max(30, brief["words"] // 24)
            structure = f"""Format: long-form video of about {brief['seconds'] // 60} minutes = about {brief['words']} spoken words in total.
This length matters: write the complete script, not a summary - at least {int(brief['words'] * 0.9)} words of
narration in total. Aim for roughly {scenes_hint} scenes.
- Open with a 2-4 sentence hook that sets up the video's one big question or problem, then promise the payoff.
- Then 4 to 7 sections. The first scene of each section has a 2-5 word "chapter" title; all other scenes
  use an empty string. The very first scene's chapter is "Intro".
- Each scene's narration is 1-3 sentences (roughly 15-35 words).
- Use open loops and smooth transitions; vary the rhythm; add concrete examples, comparisons and mini-stories.
- Once, right after the first big reveal (about a third of the way in), one short natural sentence inviting
  viewers to subscribe for more on this subject, e.g. "If India's defence tech is your thing, subscribe: there's a
  new one every week." Never in the opening minute.
- End with a short recap and one natural sentence inviting viewers to subscribe."""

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
  - The first line is a concrete, specific hook: a number, a striking fact, or the question itself ("In 1986, a
    Soviet sub surfaced with a hole in its side."). Never open with "Imagine...", "Did you know...", "Have you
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
- title: under 70 characters. Either the question itself ("Why Is India's Tejas Built to Be Unstable?") or a
  dramatic problem ("The Mars Rover That May Have to Rip Off Its Own Wheels"). Never use "Explained",
  "Everything about", "All you need to know" or news-headline wording ("signs deal", "successful test",
  "just launched"). A ranked countdown may keep its ranking, ideally with stakes ("Which Indian Missile Is
  Fastest? Top 5 Ranked"). Honest: the video must pay the title off, with no absolute claims the facts don't
  back up ("Why Pralay Is So Hard to Intercept", not "Why Nothing Can Stop Pralay"). No hashtags or emojis.
- hook_text: the big text on screen for the first two seconds: 2-7 words, in capitals, that state the tension.
  Optionally a second line after " / " that twists it, e.g. "HEAT SHIELD SHREDDED / HOUSTON: FINE" or
  "BUILT TO BE UNSTABLE". It must be literally true (tension, not hype: "HARD TO INTERCEPT / BY DESIGN", not
  "UNSTOPPABLE"). Different from the title; no emojis.
- description: 2-3 sentences summarising the video for search; no hashtags or links.
- tags: 10-15 search tags, mixing broad and specific.
- hashtags: 3 hashtags without the "#" sign.
- thumbnail_text_options: 3 different cover texts (each 2-4 words, following the thumbnail_text rule below),
  each from a different angle; the first one is exactly thumbnail_text.
- thumbnail_text: 2-4 punchy words for the thumbnail that NAME the subject, so the cover alone says what the video
  is about, e.g. "BRAHMOS: HARD TO STOP", "PRALAY DODGES RADAR", "CROWS NEVER FORGET". Literally true, like the
  hook. The last word or two are highlighted, so put the strongest word last.
- post_text: a post for the channel's Posts tab that tells subscribers about this video: 2-3 short lines, under
  280 characters. Open with the video's question or its most surprising true fact, tease the answer without
  giving it away, and end with a question that invites comments. Plain text, at most one emoji, no hashtags,
  links or "link below" (the link and hashtags are added automatically). Literally true, like the title."""

        messages = [{"role": "user", "content": prompt}]
        script, raw = self.backend.json_call(messages, schema, VideoScript, system=WRITER_SYSTEM,
                                             max_tokens=32000)
        words = script.word_count()
        tells = ai_tells(" ".join(s.narration for s in script.scenes))
        if tells:
            log.info("Script still has phrases that sound AI-written: %s", ", ".join(tells))
        target = brief["words"]
        too_short = fmt == "long" and words < 0.85 * target  # models tend to write long scripts short
        too_long = words > 2.0 * target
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
        return clean_script(script, pillar)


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
    return script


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
