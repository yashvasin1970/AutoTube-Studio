"""The YouTube skills (.claude/skills/yt-*) used by the app itself, on every video it makes.

The skills' own scripts do the checking, so the app and a Claude chat apply the same rules:
  - yt-human (humanizer.py): takes the AI tells out of the narration, description and channel post
    (em dashes, stock AI words like "delve" or "leverage", filler like "in today's video", hidden
    characters), and scores how human the script reads;
  - yt-title (titlecheck.py): a title YouTube would refuse (over 100 characters, < or >) is swapped for one
    of the script's other titles that passes, and so is one a phone cuts off (over 60), when one fits;
  - yt-seo (seocheck.py): a description over 5000 characters or with < or > is fixed, chapters YouTube
    wouldn't show are taken out, hashtags are kept to 15, and tags to YouTube's 500 characters.
Nothing here stops a video: a check that can't run is skipped and logged. Turn it off with
`youtube_skills: enabled: false` in config.yaml."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from .utils import ROOT, log

SKILLS = ROOT / ".claude" / "skills"
_SCRIPTS = {"human": "yt-human/humanizer.py", "title": "yt-title/titlecheck.py", "seo": "yt-seo/seocheck.py"}
_loaded: dict[str, ModuleType | None] = {}

HASHTAGS_MAX = 15  # over this reads as spam (yt-seo); YouTube ignores all of them past 60


def settings(cfg: dict) -> dict:
    out = {"enabled": True, "humanize": True, "fix_titles": True, "fix_description": True}
    out.update(cfg.get("youtube_skills") or {})
    return out


def skill(name: str, root: Path | None = None) -> ModuleType | None:
    """One skill's script as a module, or None if this folder doesn't have it (loaded once)."""
    key = f"{name}:{root or ''}"
    if key not in _loaded:
        path = (root or SKILLS) / _SCRIPTS[name]
        mod = None
        if path.is_file():
            try:
                spec = importlib.util.spec_from_file_location(f"autotube_skill_{name}", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception as exc:  # noqa: BLE001 - a broken skill must not stop a video
                log.warning("Couldn't load the %s skill (%s): %s", name, path, exc)
                mod = None
        _loaded[key] = mod
    return _loaded[key]


# ---------------------------------------------------------------- yt-human


def humanize(text: str, root: Path | None = None) -> tuple[str, list[str]]:
    """The text with its AI tells taken out, and what changed (plain words)."""
    mod = skill("human", root)
    if mod is None or not (text or "").strip():
        return text, []
    try:
        new, rep = mod.clean(text)
    except Exception as exc:  # noqa: BLE001
        log.warning("The humanizer couldn't clean a text: %s", exc)
        return text, []
    new = new.strip()
    if text.endswith("\n"):
        new += "\n"
    if not new.strip():
        return text, []
    notes = [f'"{old}" -> "{rep_}"' for _, old, rep_ in rep.get("swaps", [])]
    notes += [f'cut "{c}"' for _, c in rep.get("cuts", [])]
    for key, word in (("dashes", "dash"), ("hidden", "hidden character"), ("quotes", "curly quote")):
        if rep.get(key):
            notes.append(f"{rep[key]} {word}{'es' if word == 'dash' and rep[key] != 1 else ''}"
                         f"{'s' if word != 'dash' and rep[key] != 1 else ''} fixed")
    return new, notes


def score(text: str, root: Path | None = None) -> dict | None:
    """yt-human's verdict on how human the text reads: PASS, REVIEW or FLAGGED, with the weakest check."""
    mod = skill("human", root)
    if mod is None or not (text or "").strip():
        return None
    try:
        checks, overall, weakest, verdict = mod.score(text)
    except Exception as exc:  # noqa: BLE001
        log.warning("The humanizer couldn't score the script: %s", exc)
        return None
    return {"verdict": verdict.split(":")[0], "overall": round(overall), "weakest": weakest,
            "note": checks[weakest][1]}


def humanize_script(script, cfg: dict, root: Path | None = None) -> tuple[object, list[str]]:
    """A copy of the script with the narration, description, post and end question cleaned by yt-human."""
    s = settings(cfg)
    if not (s["enabled"] and s["humanize"]):
        return script, []
    notes: list[str] = []
    scenes = []
    for scene in script.scenes:
        text, n = humanize(scene.narration, root)
        notes += n
        scenes.append(scene.model_copy(update={"narration": text}) if text != scene.narration else scene)
    update: dict = {"scenes": scenes}
    for field in ("description", "post_text", "end_question"):
        value = getattr(script, field, "") or ""
        text, n = humanize(value, root)
        notes += n
        if text != value:
            update[field] = text
    if notes:
        log.info("YouTube skills (yt-human): %d AI tells taken out of the script: %s", len(notes),
                 "; ".join(notes[:8]) + (" ..." if len(notes) > 8 else ""))
    return script.model_copy(update=update), notes


# ---------------------------------------------------------------- yt-title


def title_problems(title: str, root: Path | None = None) -> tuple[bool, list[str]] | None:
    mod = skill("title", root)
    if mod is None:
        return None
    try:
        return mod.check(title)
    except Exception as exc:  # noqa: BLE001
        log.warning("The title check couldn't run: %s", exc)
        return None


def fix_title(title: str, options: list[str], cfg: dict, root: Path | None = None) -> tuple[str, list[str]]:
    """yt-title's check on the title. One YouTube would refuse, or a phone cuts off, is swapped for the
    script's next-best title that passes; a refused one with no alternative is cut to fit."""
    s = settings(cfg)
    if not (s["enabled"] and s["fix_titles"]):
        return title, []
    mod = skill("title", root)
    if mod is None:
        return title, []
    clean = " ".join((title or "").split())
    res = title_problems(clean, root)
    if res is None:
        return title, []
    ok, notes = res
    limit, phone = getattr(mod, "LIMIT", 100), getattr(mod, "PHONE", 60)
    too_long = len(clean) > phone
    if ok and not too_long:
        return clean, [f'title "{clean}": {n}' for n in notes]
    for alt in options or []:
        alt = " ".join(alt.split())
        if not alt or alt == clean:
            continue
        alt_res = title_problems(alt, root)
        if alt_res and alt_res[0] and len(alt) <= phone:
            why = "YouTube would refuse it" if not ok else f"a phone cuts it off ({len(clean)} characters)"
            log.info('YouTube skills (yt-title): title "%s" swapped for "%s": %s', clean, alt, why)
            return alt, [f'title "{clean}" -> "{alt}": {why}']
    if ok:  # only long for a phone, and no shorter title passes: keep it
        return clean, [f'title "{clean}": {n}' for n in notes]
    fixed = clean.replace("<", "").replace(">", "")
    if len(fixed) > limit:
        fixed = fixed[:limit].rsplit(" ", 1)[0].rstrip(" ,:;-")
    log.info('YouTube skills (yt-title): title "%s" fixed to "%s" (YouTube would refuse it)', clean, fixed)
    return fixed, [f'title "{clean}" -> "{fixed}": YouTube would refuse it']


# ---------------------------------------------------------------- yt-seo


def _chapter_block(text: str) -> tuple[int, int] | None:
    """Where the "Chapters:" block is in a description: (start, end) character positions."""
    m = re.search(r"(?m)^Chapters:\n(?:.*\S.*\n?)+", text)
    return (m.start(), m.end()) if m else None


def fix_description(description: str, seconds: float | None, cfg: dict,
                    root: Path | None = None) -> tuple[str, list[str]]:
    """yt-seo's rules on the finished description."""
    s = settings(cfg)
    if not (s["enabled"] and s["fix_description"]):
        return description, []
    mod = skill("seo", root)
    if mod is None:
        return description, []
    text, notes = description, []
    if "<" in text or ">" in text:
        text = text.replace("<", "").replace(">", "")
        notes.append("took out < and > (YouTube refuses them)")
    block = _chapter_block(text)
    if block:
        try:
            _, problems = mod.chapters(text[block[0]:block[1]], int(seconds) if seconds else None)
        except Exception as exc:  # noqa: BLE001
            log.warning("The chapter check couldn't run: %s", exc)
            problems = []
        if problems:
            text = (text[:block[0]] + text[block[1]:]).replace("\n\n\n", "\n\n")
            notes.append("took out chapters YouTube wouldn't show: " + "; ".join(problems))
    tags = re.findall(r"(?<![\w#])#\w+", text)
    if len(tags) > HASHTAGS_MAX:
        extra = tags[HASHTAGS_MAX:]
        for tag in extra:
            text = re.sub(r"[ \t]*(?<![\w#])" + re.escape(tag) + r"\b", "", text, count=1)
        notes.append(f"kept {HASHTAGS_MAX} of {len(tags)} hashtags (more reads as spam)")
    limit = getattr(mod, "DESC_MAX", 5000)
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0]
        notes.append(f"cut to YouTube's {limit} characters")
    if notes:
        log.info("YouTube skills (yt-seo): description: %s", "; ".join(notes))
    return text, notes


def tag_length(tags: list[str]) -> int:
    """Characters as YouTube counts tags (a tag with a space counts its quotes), as yt-seo does."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


def fix_tags(tags: list[str], cfg: dict, root: Path | None = None) -> tuple[list[str], list[str]]:
    s = settings(cfg)
    if not (s["enabled"] and s["fix_description"]) or skill("seo", root) is None:
        return tags, []
    limit = getattr(skill("seo", root), "TAGS_MAX", 500)
    out, seen = [], set()
    for t in tags or []:
        t = " ".join(str(t).replace("<", "").replace(">", "").split())
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    notes = []
    dropped = 0
    while out and tag_length(out) > limit:
        out.pop()
        dropped += 1
    if dropped:
        notes.append(f"dropped the last {dropped} tags to fit YouTube's {limit} characters")
        log.info("YouTube skills (yt-seo): %s", notes[-1])
    return out, notes


def check_metadata(meta: dict, title_options: list[str], seconds: float | None, cfg: dict,
                   root: Path | None = None) -> dict:
    """The title, description and tags checked and fixed in place; returns what happened."""
    report: dict = {"ran": settings(cfg)["enabled"], "notes": []}
    if not report["ran"]:
        return report
    meta["title"], n = fix_title(meta.get("title", ""), title_options, cfg, root)
    report["notes"] += n
    meta["description"], n = fix_description(meta.get("description", ""), seconds, cfg, root)
    report["notes"] += n
    meta["tags"], n = fix_tags(list(meta.get("tags") or []), cfg, root)
    report["notes"] += n
    return report
