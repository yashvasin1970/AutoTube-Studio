"""Caption timing and ASS subtitle generation.

The TTS engine reports when each word is spoken. We align those timings back to the
script text (to keep punctuation, numbers and casing), then emit an .ass file that
FFmpeg/libass burns into the video:

* word_pop  - Shorts style: 1-3 big centered words, the spoken word highlighted.
* subtitles - long-form style: one clean line at the bottom.

Ranked countdown videos also get a title bar at the top and a big "#5" badge that pops in as
each item starts, with the item's name under it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .tts import Word


@dataclass
class Token:
    text: str
    start: float
    end: float


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def align(text: str, words: list[Word]) -> list[Token]:
    """Map engine word timings onto the whitespace tokens of `text`."""
    raw = text.split()
    tokens: list[str] = []
    for tok in raw:  # glue punctuation-only tokens ("—", "&") onto the previous word
        if not _norm(tok) and tokens:
            tokens[-1] += " " + tok
        else:
            tokens.append(tok)
    norms = [_norm(t) for t in tokens]
    times: list[list[float] | None] = [None] * len(tokens)

    ti = 0
    remaining = norms[0] if norms else ""

    def advance():
        nonlocal ti, remaining
        ti += 1
        remaining = norms[ti] if ti < len(norms) else ""

    for w in words:
        nw = _norm(w.text)
        if not nw or ti >= len(tokens):
            continue
        # Find the token this engine-word belongs to (allow skipping a few unmatched tokens).
        target = None
        for look in range(ti, min(ti + 4, len(tokens))):
            rem = remaining if look == ti else norms[look]
            if rem and (rem.startswith(nw) or nw.startswith(rem)):
                target = look
                break
        if target is None:
            continue
        if target != ti:
            ti, remaining = target, norms[target]
        while nw and ti < len(tokens):
            span = times[ti] or [w.start, w.end]
            span[1] = max(span[1], w.end)
            times[ti] = span
            if remaining.startswith(nw):
                remaining = remaining[len(nw):]
                nw = ""
            elif nw.startswith(remaining):
                nw = nw[len(remaining):]
                remaining = ""
            else:
                nw = ""
            if not remaining:
                advance()

    # Interpolate tokens that never matched.
    out: list[Token] = []
    n = len(tokens)
    i = 0
    while i < n:
        if times[i] is not None:
            out.append(Token(tokens[i], times[i][0], times[i][1]))
            i += 1
            continue
        j = i
        while j < n and times[j] is None:
            j += 1
        left = out[-1].end if out else (words[0].start if words else 0.0)
        right = times[j][0] if j < n else (words[-1].end if words else left + 0.4 * (j - i))
        if right <= left:
            right = left + 0.3 * (j - i)
        step = (right - left) / (j - i)
        for k in range(i, j):
            a = left + step * (k - i)
            out.append(Token(tokens[k], a, a + step * 0.9))
        i = j
    return out


# ---------------------------------------------------------------- ASS helpers


def _ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _bgr(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    if len(h) != 6:
        h = "FFFFFF"
    return f"{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def _style_colour(hex_rgb: str, alpha: str = "00") -> str:
    return f"&H{alpha}{_bgr(hex_rgb)}"


def _escape(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def _clean_for_pop(text: str) -> str:
    # Big centered captions read better without trailing commas/periods.
    return re.sub(r"[.,;:!?\"“”]+$", "", re.sub(r"^[\"“”(]+", "", text)) or text


def _chunks(tokens: list[Token], max_words: int, max_chars: int, pause: float) -> list[list[Token]]:
    chunks: list[list[Token]] = []
    cur: list[Token] = []
    for i, tok in enumerate(tokens):
        projected = len(" ".join(t.text for t in cur + [tok]))
        if cur and projected > max_chars:
            chunks.append(cur)
            cur = []
        cur.append(tok)
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        sentence_end = tok.text.rstrip("\"”')").endswith((".", "!", "?", ":", ";"))
        gap = (nxt.start - tok.end) if nxt else 0
        if len(cur) >= max_words or sentence_end or gap > pause:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def _rank_styles(font_name: str, width: int, height: int, highlight_color: str, rank_color: str) -> list[str]:
    vertical = height > width
    u = (width if vertical else height) / 1080
    # BorderStyle 3 draws an opaque box (OutlineColour) behind the text; Outline is the box padding.
    return [
        f"Style: RankTitle,{font_name},{round((64 if vertical else 40) * u)},&H00FFFFFF,&H000000FF,&H4D000000,"
        f"&H00000000,0,0,0,0,100,100,1,0,3,{round(16 * u, 1)},0,8,{round(70 * u)},{round(70 * u)},0,1",
        f"Style: Rank,{font_name},{round((178 if vertical else 104) * u)},&H00FFFFFF,&H000000FF,"
        f"{_style_colour(rank_color)},&H8C000000,0,0,0,0,100,100,0,0,3,{round(20 * u, 1)},{round(6 * u, 1)},5,0,0,0,1",
        f"Style: RankLabel,{font_name},{round((84 if vertical else 54) * u)},{_style_colour(highlight_color)},"
        f"&H000000FF,&H00000000,&H8C000000,0,0,0,0,100,100,1,0,1,{round(6.5 * u, 1)},{round(2.5 * u, 1)},5,"
        f"{round(60 * u)},{round(60 * u)},0,1",
    ]


def _rank_events(ranks: list[tuple[float, float, int, str]], ranking_title: str, width: int, height: int) -> list[str]:
    """Title bar for the whole countdown, plus a popping "#N" badge and the item name for each item."""
    vertical = height > width
    u = (width if vertical else height) / 1080
    events: list[str] = []
    if ranking_title:
        x, y, an = (width // 2, round(0.125 * height), 8) if vertical else (round(40 * u), round(30 * u), 7)
        events.append(f"Dialogue: 2,{_ass_time(0)},{_ass_time(max(e for _, e, _, _ in ranks))},RankTitle,,0,0,0,,"
                      f"{{\\an{an}\\pos({x},{y})\\fad(250,250)}}{_escape(ranking_title.upper())}")
    if vertical:  # under the title, well above the captions (63% down)
        badge, label, label_an = (width // 2, round(0.265 * height)), (width // 2, round(0.37 * height)), 5
    else:  # top-left corner, clear of the subtitles at the bottom
        badge, label, label_an = (round(150 * u), round(190 * u)), (round(40 * u), round(285 * u)), 7
    pop = "\\fscx30\\fscy30\\t(0,170,\\fscx115\\fscy115)\\t(170,260,\\fscx100\\fscy100)"
    for start, end, rank, name in ranks:
        events.append(f"Dialogue: 3,{_ass_time(start)},{_ass_time(end)},Rank,,0,0,0,,"
                      f"{{\\an5\\pos({badge[0]},{badge[1]})\\fad(60,180){pop}}}#{rank}")
        if name:
            lx, ly = label
            events.append(f"Dialogue: 3,{_ass_time(start + 0.12)},{_ass_time(end)},RankLabel,,0,0,0,,"
                          f"{{\\an{label_an}\\move({lx},{ly + round(36 * u)},{lx},{ly},0,220)\\fad(120,180)}}"
                          f"{_escape(name.upper())}")
    return events


def _hook_style(font_name: str, width: int, height: int) -> str:
    vertical = height > width
    u = (width if vertical else height) / 1080
    # White capitals on a dark box (BorderStyle 3; Outline is the box padding), anchored top centre.
    # Big on purpose: the breakout Shorts in this niche open with hook text that fills the upper screen.
    return (f"Style: Hook,{font_name},{round((122 if vertical else 100) * u)},&H00FFFFFF,&H000000FF,&H26000000,"
            f"&H00000000,0,0,0,0,100,100,1,0,3,{round(20 * u, 1)},0,8,{round(60 * u)},{round(60 * u)},0,1")


def _hook_events(text: str, end: float, width: int, height: int, highlight_color: str,
                 ranks: list | None, ranking_title: str) -> list[str]:
    """The opening hook ("HEAT SHIELD SHREDDED / HOUSTON: FINE"): pops in, stays for the first scene, and
    leaves before the first rank badge appears. A second line (after "/") is in the highlight colour."""
    lines = [_escape(part.strip()) for part in re.split(r"\s+/\s+", text) if part.strip()][:2]  # "KM/H" stays
    if ranks:
        end = min(end, ranks[0][0])
    if not lines or end < 1.0:
        return []
    vertical = height > width
    # Shorts: under the countdown title bar if there is one; long videos: upper middle, clear of the corner badge.
    y = round((0.21 if ranking_title else 0.16) * height) if vertical else round(0.22 * height)
    body = lines[0] + (f"\\N{{\\c&H{_bgr(highlight_color)}&}}{lines[1]}" if len(lines) > 1 else "")
    # Full size from the very first frame (the frame the feed shows before anyone taps), then a small punch.
    pop = "\\t(0,120,\\fscx107\\fscy107)\\t(120,240,\\fscx100\\fscy100)"
    return [f"Dialogue: 4,{_ass_time(0)},{_ass_time(end)},Hook,,0,0,0,,"
            f"{{\\an8\\pos({width // 2},{y})\\fad(0,220){pop}}}{body}"]


def _follow_style(font_name: str, width: int, height: int, colour: str) -> str:
    vertical = height > width
    u = (width if vertical else height) / 1080
    # White capitals on a box in the channel's accent colour, anchored top centre.
    return (f"Style: Follow,{font_name},{round(58 * u)},&H00FFFFFF,&H000000FF,&H00{_bgr(colour)},&H00000000,"
            f"0,0,0,0,100,100,1,0,3,{round(16 * u, 1)},0,8,{round(70 * u)},{round(70 * u)},0,1")


def _follow_events(start: float, end: float, text: str, width: int, height: int, ranked: bool,
                   y_share: float | None = None) -> list[str]:
    """The follow card: slides in over the last seconds of a Short, under where the hook text sat (lower when a
    countdown's title bar and badge fill the top, or when the end question is above it)."""
    text = _escape(" ".join(text.split()).upper())
    if not text or end - start < 1.0:
        return []
    y = round((y_share if y_share is not None else 0.43 if ranked else 0.17) * height)
    move = f"\\move({width // 2},{y - 40},{width // 2},{y},0,220)\\fad(160,0)"
    pulse = "\\t(900,1100,\\fscx106\\fscy106)\\t(1100,1300,\\fscx100\\fscy100)"
    return [f"Dialogue: 5,{_ass_time(start)},{_ass_time(end)},Follow,,0,0,0,,{{\\an8{move}{pulse}}}{text}"]


def _ask_style(font_name: str, width: int, height: int) -> str:
    vertical = height > width
    u = (width if vertical else height) / 1080
    # Like the hook (white on a dark box), a little smaller: a question is longer than a hook.
    return (f"Style: Ask,{font_name},{round((84 if vertical else 70) * u)},&H00FFFFFF,&H000000FF,&H26000000,"
            f"&H00000000,0,0,0,0,100,100,1,0,3,{round(18 * u, 1)},0,8,{round(70 * u)},{round(70 * u)},0,1")


def _ask_events(start: float, end: float, text: str, width: int, height: int, highlight_color: str,
                y_share: float) -> list[str]:
    """The end question ("Would you ride Gaganyaan on its first flight?"): over a Short's last seconds, to get comments.
    Its last word is in the highlight colour."""
    words = _escape(" ".join(text.split()).upper()).split()
    if not words or end - start < 1.0:
        return []
    body = " ".join(words[:-1] + [f"{{\\c&H{_bgr(highlight_color)}&}}{words[-1]}"])
    y = round(y_share * height)
    move = f"\\move({width // 2},{y - 40},{width // 2},{y},0,220)\\fad(160,0)"
    return [f"Dialogue: 5,{_ass_time(start)},{_ass_time(end)},Ask,,0,0,0,,{{\\an8{move}}}{body}"]


def _series_events(text: str, end: float, width: int, height: int) -> list[str]:
    """The series badge ("INDIA'S WAR MACHINES #14"): small, at the top, while the hook is on screen."""
    text = _escape(" ".join(text.split()).upper())
    if not text or end < 1.0:
        return []
    y = round((0.09 if height > width else 0.08) * height)
    return [f"Dialogue: 5,{_ass_time(0)},{_ass_time(end)},Follow,,0,0,0,,{{\\an8\\pos({width // 2},{y})"
            f"\\fscx62\\fscy62\\fad(0,220)}}{text}"]


def _callout_style(font_name: str, width: int, height: int, colour: str) -> str:
    vertical = height > width
    u = (width if vertical else height) / 1080
    # Big, bold, in the highlight colour with a thick dark outline, so it reads over any footage.
    return (f"Style: Callout,{font_name},{round((150 if vertical else 120) * u)},{_style_colour(colour)},&H000000FF,"
            f"&H00000000,&H64000000,-1,0,0,0,100,100,2,0,1,{round(9 * u, 1)},{round(4 * u, 1)},5,0,0,0,1")


_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)")


def _count_text(text: str, frac: float) -> str:
    """The callout with its number counted up to `frac` of the way ("45,000 TONNES" at 0.5 -> "22,500 TONNES").
    Years and whole numbers under 10 ("3X") don't count up (they'd look odd); decimals keep their places."""
    m = _NUMBER.search(text)
    if not m or frac >= 1:
        return text
    raw = m.group(1)
    try:
        value = float(raw.replace(",", ""))
    except ValueError:
        return text
    rest = text[m.end():].strip().upper()
    if (value < 10 and "." not in raw) or (1800 <= value <= 2100 and "," not in raw and not rest):
        return text
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    now = value * frac
    shown = f"{now:,.{decimals}f}" if "," in raw else f"{now:.{decimals}f}"
    return text[:m.start()] + shown + text[m.end():]


def _callout_events(callouts: list[tuple[float, float, str]], width: int, height: int, y_share: float) -> list[str]:
    """Key numbers ("MACH 2.8", "45,000 TONNES"): they pop in big as the narrator says them, the number counting
    up over half a second, then hold and fade."""
    events = []
    x, y = width // 2, round(y_share * height)
    steps, count_s = 9, 0.5
    for start, end, text in callouts:
        text = _escape(" ".join(text.split()).upper())
        if not text or end - start < 0.8:
            continue
        counts = _NUMBER.search(text) is not None and _count_text(text, 0.0) != text
        n = steps if counts else 1
        for k in range(n):
            a = start + count_s * k / steps if counts else start
            b = start + count_s * (k + 1) / steps if counts else min(end, start + 0.12)
            ease = 1 - (1 - (k + 1) / steps) ** 3 if counts else 1.0
            scale = round(72 + 28 * ease)
            events.append(f"Dialogue: 6,{_ass_time(a)},{_ass_time(b)},Callout,,0,0,0,,"
                          f"{{\\an5\\pos({x},{y})\\fscx{scale}\\fscy{scale}}}{_count_text(text, ease if counts else 1)}")
        hold_from = start + (count_s if counts else 0.12)
        events.append(f"Dialogue: 6,{_ass_time(hold_from)},{_ass_time(end)},Callout,,0,0,0,,"
                      f"{{\\an5\\pos({x},{y})\\fad(0,180)}}{text}")
    return events


def _progress_style(font_name: str, width: int, height: int) -> str:
    u = height / 1080
    return (f"Style: Prog,{font_name},{round(34 * u)},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,"
            f"1,0,1,{round(2.5 * u, 1)},{round(1.5 * u, 1)},1,0,0,0,1")


def _progress_events(total: float, chapters: list[tuple[float, str]], width: int, height: int,
                     colour: str) -> list[str]:
    """Long videos: a thin bar along the bottom that fills up over the whole video, a tick where each chapter
    starts, and "3 OF 7 · CHAPTER NAME" for a few seconds as each chapter begins. Knowing how far along they
    are and what's next keeps viewers from leaving midway."""
    if total < 20:
        return []
    u = height / 1080
    bar_h = max(4, round(6 * u))
    y = height - bar_h
    end = _ass_time(total)
    rect = f"m 0 0 l {width} 0 l {width} {bar_h} l 0 {bar_h}"
    events = [
        # the track (dim), then the fill: the same bar scaled from 0 to full width over the whole video
        f"Dialogue: 7,{_ass_time(0)},{end},Prog,,0,0,0,,{{\\an7\\pos(0,{y})\\bord0\\shad0\\1c&H000000&\\1a&H90&\\p1}}"
        f"{rect}{{\\p0}}",
        f"Dialogue: 8,{_ass_time(0)},{end},Prog,,0,0,0,,{{\\an7\\pos(0,{y})\\bord0\\shad0\\1c&H{_bgr(colour)}&"
        f"\\fscx0\\t(0,{round(total * 1000)},\\fscx100)\\p1}}{rect}{{\\p0}}",
    ]
    marks = [(t, name) for t, name in chapters if 0 <= t < total - 5]
    tick_w, tick_h = max(2, round(3 * u)), round(16 * u)
    for t, _ in marks[1:]:
        x = round(width * t / total)
        events.append(f"Dialogue: 9,{_ass_time(0)},{end},Prog,,0,0,0,,{{\\an1\\pos({x},{height})\\bord0\\shad0"
                      f"\\1c&HFFFFFF&\\1a&H20&\\p1}}m 0 0 l {tick_w} 0 l {tick_w} {tick_h} l 0 {tick_h}{{\\p0}}")
    n = len(marks)
    for k, (t, name) in enumerate(marks):
        if k == 0:
            continue  # the intro needs no label
        label = _escape(f"{k + 1} OF {n} · {' '.join(name.split()).upper()}")
        events.append(f"Dialogue: 9,{_ass_time(t + 0.2)},{_ass_time(min(total, t + 4.0))},Prog,,0,0,0,,"
                      f"{{\\an7\\pos({round(40 * u)},{round(36 * u)})\\fad(250,400)}}{label}")  # clear of subtitles
    return events


def build_ass(scene_tokens: list[list[Token]], path: Path, *, style: str, width: int, height: int,
              font_name: str, text_color: str, highlight_color: str, words_per_caption: int = 3,
              uppercase: bool = False, ranks: list[tuple[float, float, int, str]] | None = None,
              ranking_title: str = "", rank_color: str = "#E62E2E",
              hook: tuple[float, str] | None = None,
              follow: tuple[float, float, str] | None = None, follow_color: str = "#E62E2E",
              pop_y: float = 0.63, ask: tuple[float, float, str] | None = None,
              series: str = "", callouts: list[tuple[float, float, str]] | None = None,
              progress: tuple[float, list[tuple[float, str]]] | None = None) -> Path:
    """`ranks`: (start, end, rank, item name) for each item of a ranked countdown video.
    `hook`: (end time, text) of the big opening hook text.
    `follow`: (start, end, text) of the follow card over a Short's last seconds.
    `ask`: (start, end, question) shown over a Short's last seconds to get comments.
    `series`: the series badge shown with the hook ("India's War Machines #14")."""
    if ask and ranks:
        follow = None  # a countdown's badges fill the top: the question takes the follow card's place
    if series and not hook:
        series = ""
    tokens = [t for scene in scene_tokens for t in scene]
    scale = width / 1080 if style == "word_pop" else height / 1080
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Pop,{font_name},{round(128 * scale)},{_style_colour(text_color)},&H000000FF,&H00000000,"
        f"&H8C000000,0,0,0,0,100,100,1,0,1,{round(8.5 * scale, 1)},{round(3.5 * scale, 1)},5,"
        f"{round(60 * scale)},{round(60 * scale)},0,1",
        f"Style: Sub,{font_name},{round(70 * scale)},{_style_colour(text_color)},&H000000FF,&H00000000,"
        f"&H8C000000,0,0,0,0,100,100,0,0,1,{round(3.8 * scale, 1)},{round(1.6 * scale, 1)},2,"
        f"{round(140 * scale)},{round(140 * scale)},{round(60 * scale)},1",
        *(_rank_styles(font_name, width, height, highlight_color, rank_color) if ranks else []),
        *([_hook_style(font_name, width, height)] if hook else []),
        *([_follow_style(font_name, width, height, follow_color)] if follow or series else []),
        *([_ask_style(font_name, width, height)] if ask else []),
        *([_callout_style(font_name, width, height, highlight_color)] if callouts else []),
        *([_progress_style(font_name, width, height)] if progress else []),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events: list[str] = []

    if style == "word_pop":
        hl = _bgr(highlight_color)
        base = _bgr(text_color)
        x, y = width // 2, int(height * pop_y)
        chunks = _chunks(tokens, max(1, words_per_caption), 16, 0.32)
        for ci, chunk in enumerate(chunks):
            nxt_start = chunks[ci + 1][0].start if ci + 1 < len(chunks) else None
            chunk_end = chunk[-1].end + 0.35
            if nxt_start is not None:
                chunk_end = nxt_start if nxt_start - chunk[-1].end < 0.5 else min(chunk_end, nxt_start)
            words = [_escape(_clean_for_pop(t.text)) for t in chunk]
            if uppercase:
                words = [w.upper() for w in words]
            for k, tok in enumerate(chunk):
                start = chunk[0].start if k == 0 else tok.start
                end = chunk[k + 1].start if k + 1 < len(chunk) else chunk_end
                if end - start < 0.04:
                    continue
                parts = []
                for j, w in enumerate(words):
                    colour = hl if j == k else base
                    parts.append(f"{{\\c&H{colour}&}}{w}")
                pop = "\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)" if k == 0 else ""
                events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Pop,,0,0,0,,"
                              f"{{\\an5\\pos({x},{y}){pop}}}{' '.join(parts)}")
    elif style == "subtitles":
        chunks = _chunks(tokens, 9, 44, 0.5)
        for ci, chunk in enumerate(chunks):
            nxt_start = chunks[ci + 1][0].start if ci + 1 < len(chunks) else None
            end = chunk[-1].end + 0.6
            if nxt_start is not None:
                end = min(end, nxt_start)
            text = " ".join(_escape(t.text) for t in chunk)
            if uppercase:
                text = text.upper()
            events.append(f"Dialogue: 0,{_ass_time(chunk[0].start)},{_ass_time(end)},Sub,,0,0,0,,{text}")

    if ranks:
        events += _rank_events(ranks, ranking_title, width, height)
    if hook:
        events += _hook_events(hook[1], hook[0], width, height, highlight_color, ranks, ranking_title)
        if series and not ranks:  # a countdown's own title bar is at the top
            events += _series_events(series, hook[0], width, height)
    if ask:  # the question on top (in the middle for a countdown), the follow card under it
        events += _ask_events(*ask, width, height, highlight_color, 0.43 if ranks else 0.16)
    if follow:
        events += _follow_events(*follow, width, height, bool(ranks), 0.40 if ask and not ranks else None)
    if progress:
        events += _progress_events(progress[0], progress[1], width, height, highlight_color)
    if callouts:  # above the captions; a countdown's badges fill the top, so a little lower there
        events += _callout_events(callouts, width, height,
                                  (0.40 if ranks else 0.32) if height > width else (0.42 if ranks else 0.30))
    path.write_text("\n".join(header + events) + "\n", encoding="utf-8")
    return path
