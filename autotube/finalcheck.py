"""The last look at a finished video before it goes to YouTube.

Nobody watches AutoTube's videos before they go public, so this does it for them: a video whose sound drops out,
that goes black or freezes, comes out the wrong size or the wrong length is held back instead of uploaded, and
AutoTube Studio shows why. One quick pass of ffmpeg over the finished file (plus the voice track on its own)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .utils import find_tool, log, run

SILENT_MIX = 3.0    # seconds of near-silence in the finished mix (voice, music and effects all quiet)
SILENT_VOICE = 2.0  # seconds of silence inside the voice track (its longest planned pause is under 1 s)
BLACK = 2.0         # seconds of an all-black picture
FROZEN = 8.0        # seconds of a picture that doesn't move at all (every shot pans or zooms)
EDGE = 1.0          # the first and last second may be quiet or still (fades, the cover frame)


def _clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _probe(video: Path) -> dict:
    out = run([find_tool("ffprobe"), "-v", "error", "-show_entries",
               "stream=codec_type,width,height:format=duration", "-of", "json", str(video)], timeout=120).stdout
    return json.loads(out or "{}")


def spans(log_text: str, kind: str, end: float) -> list[tuple[float, float]]:
    """(start, length) of each silence / black / freeze stretch ffmpeg reported. One still running when the file
    ends has no end line: it lasts to the end."""
    starts = {"silence": r"silence_start: (-?[\d.]+)", "black": r"black_start:(-?[\d.]+)",
              "freeze": r"freeze_start: (-?[\d.]+)"}[kind]
    ends = {"silence": r"silence_end: (-?[\d.]+)", "black": r"black_end:(-?[\d.]+)",
            "freeze": r"freeze_end: (-?[\d.]+)"}[kind]
    a = [max(0.0, float(x)) for x in re.findall(starts, log_text)]
    b = [float(x) for x in re.findall(ends, log_text)]
    return [(s, (b[i] if i < len(b) else end) - s) for i, s in enumerate(a)]


def _inside(spans_: list[tuple[float, float]], end: float, longest: float) -> list[tuple[float, float]]:
    """The stretches longer than `longest` once the first and last EDGE seconds are left out. Pieces with less
    than half a second between them count as one: ffmpeg splits a long freeze at each keyframe."""
    joined: list[list[float]] = []
    for start, length in sorted(spans_):
        if joined and start - joined[-1][1] <= 0.5:
            joined[-1][1] = max(joined[-1][1], start + length)
        else:
            joined.append([start, start + length])
    out = []
    for start, stop in joined:
        a, b = max(start, EDGE), min(stop, end - EDGE)
        if b - a >= longest:
            out.append((a, b - a))
    return out


def check(video: str | Path, expected: float, width: int, height: int, voice: str | Path | None = None) -> list[str]:
    """What's wrong with a finished video, in plain words ([] when it's fine). expected: the voiceover's length in
    seconds; width × height: the size it was made at; voice: the voice track alone, if there is one."""
    video = Path(video)
    problems: list[str] = []
    info = _probe(video)
    streams = info.get("streams") or []
    pic = next((s for s in streams if s.get("codec_type") == "video"), None)
    sound = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        length = float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        length = 0.0
    if not pic:
        return ["it has no picture"]
    if not sound:
        problems.append("it has no sound")
    if (pic.get("width"), pic.get("height")) != (width, height):
        problems.append(f"the picture is {pic.get('width')}×{pic.get('height')}, not {width}×{height}")
    slack = max(1.0, 0.02 * expected)
    if expected and abs(length - expected) > slack:
        problems.append(f"it's {length:.0f} s long, but its voiceover is {expected:.0f} s")

    # short pieces are found, then joined and measured in _inside
    filters = ["-vf", "scale=320:-2,blackdetect=d=0.5:pic_th=0.995:pix_th=0.06,freezedetect=n=-60dB:d=1"]
    if sound:
        filters += ["-af", "silencedetect=n=-50dB:d=1"]
    text = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", str(video), *filters, "-f", "null", "-"],
               timeout=900).stderr or ""
    for start, secs in _inside(spans(text, "black", length), length, BLACK):
        problems.append(f"the picture is black for {secs:.0f} s at {_clock(start)}")
    for start, secs in _inside(spans(text, "freeze", length), length, FROZEN):
        problems.append(f"the picture freezes for {secs:.0f} s at {_clock(start)}")
    if sound:
        for start, secs in _inside(spans(text, "silence", length), length, SILENT_MIX):
            problems.append(f"there's no sound for {secs:.0f} s at {_clock(start)}")
    if voice and Path(voice).exists():
        vtext = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", str(voice), "-af",
                     "silencedetect=n=-45dB:d=1", "-f", "null", "-"], timeout=300).stderr or ""
        vlen = expected or length
        for start, secs in _inside(spans(vtext, "silence", vlen), vlen, SILENT_VOICE):
            problems.append(f"the voice goes quiet for {secs:.0f} s at {_clock(start)}")
    if problems:
        log.warning("Final check of %s: %s", video.name, "; ".join(problems))
    return problems
