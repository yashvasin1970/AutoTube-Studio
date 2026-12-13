"""Sound effects under matching shots: a jet roar under a fighter jet, a launch rumble under a rocket or missile
launch, a sonar ping under a submarine, a blast under an explosion, radar beeps under a radar or air defence line,
plus a soft whoosh as each on-screen number lands and as the opening hook gives way to the story.

Real recordings win: drop .wav/.mp3/.ogg files into assets/sfx/<kind>/ (kinds: jet, launch, sonar, explosion,
radar) and one is picked at random. Until then each kind has a built-in sound made in code (a stand-in, not a
recording). Everything goes into one quiet track that render.py mixes under the voice and music.
"""
from __future__ import annotations

import math
import random
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from .utils import ROOT, find_tool, log

SR = 48000
KINDS = {  # the words that call for each sound (in the scene's subject first, then its footage searches)
    "launch": r"launch|rocket|lift-?off|pslv|gslv|lvm3|sslv|agni|brahmos|prithvi|pralay|missile test|test-fire|"
              r"test fire|blast-?off|gaganyaan",
    "jet": r"\bjets?\b|fighter|aircraft|\bplanes?\b|rafale|tejas|sukhoi|su-30|mig-|mirage|f-16|f-35|airbase|"
           r"take-?off|afterburner|air show|flypast|an-225",
    "sonar": r"submarine|sonar|torpedo|underwater|ins arihant|ins kalvari|deep sea|ocean floor",
    "explosion": r"explosion|explodes|blast|detonat|warhead|impact|shockwave|destroyed",
    "radar": r"radar|air defen[cs]e|s-400|interceptor|tracking|akash|barak|early warning|awacs",
}
EXTS = {".wav", ".mp3", ".ogg", ".m4a", ".flac"}
MAX_EFFECTS_PER_MINUTE = 5
MIN_GAP = 5.0  # seconds between two effects


def kind_of(subject: str, queries: list[str]) -> str:
    """Which sound fits a scene ("" for none). The subject decides first; then the first footage search."""
    for text in [subject] + list(queries[:1]):
        t = (text or "").lower()
        if not t:
            continue
        for kind, pattern in KINDS.items():
            if re.search(pattern, t):
                return kind
    return ""


# ------------------------------------------------------------------ built-in sounds (stand-ins made in code)


def _smooth(x: np.ndarray, k: int) -> np.ndarray:
    return np.convolve(x, np.ones(k) / k, "same")


def _jet(rng) -> np.ndarray:
    n = int(SR * 2.2)
    t = np.linspace(0, 1, n)
    noise = rng.standard_normal(n)
    body = _smooth(noise, 9) - _smooth(noise, 120)  # a roaring band of noise
    hiss = noise - _smooth(noise, 4)
    sweep = np.exp(-((t - 0.55) / 0.22) ** 2)  # loudest as it passes
    whine = np.sin(2 * math.pi * np.cumsum(2600 - 900 * t) / SR) * 0.05  # the engine whine drops as it passes
    return (body * 0.9 + hiss * 0.15 * (1 - t) + whine) * sweep


def _launch(rng) -> np.ndarray:
    n = int(SR * 2.8)
    t = np.linspace(0, 1, n)
    noise = rng.standard_normal(n)
    rumble = _smooth(_smooth(noise, 60), 60) * 12  # deep, slow rumble
    crackle = (noise - _smooth(noise, 6)) * (rng.random(n) < 0.02) * 0.8
    env = np.minimum(1, t / 0.15) * np.exp(-np.maximum(0, t - 0.5) * 2.2)
    return (rumble + crackle) * env


def _sonar(rng) -> np.ndarray:
    n = int(SR * 1.6)
    t = np.arange(n) / SR
    ping = np.sin(2 * math.pi * 1150 * t) * np.exp(-t * 6) * np.minimum(1, t / 0.01)
    out = ping.copy()
    for delay, gain in ((0.32, 0.35), (0.64, 0.15)):  # the echo coming back
        d = int(SR * delay)
        out[d:] += ping[: n - d] * gain
    return out * 0.5


def _explosion(rng) -> np.ndarray:
    n = int(SR * 1.6)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    boom = _smooth(noise, 30) * 6 * np.exp(-t * 3.5)
    snap = (noise - _smooth(noise, 3)) * np.exp(-t * 30) * 0.6
    thump = np.sin(2 * math.pi * 55 * t) * np.exp(-t * 6) * 0.6
    return boom + snap + thump


def _radar(rng) -> np.ndarray:
    n = int(SR * 0.9)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for start in (0.0, 0.35):
        m = (t >= start) & (t < start + 0.09)
        out[m] = np.sin(2 * math.pi * 1900 * (t[m] - start)) * 0.35
    return out


BUILT_IN = {"jet": _jet, "launch": _launch, "sonar": _sonar, "explosion": _explosion, "radar": _radar}


def _whoosh(rng) -> np.ndarray:
    n = int(SR * 0.5)
    noise = rng.standard_normal(n)
    env = np.sin(np.linspace(0, math.pi, n)) ** 2 * np.linspace(0.6, 1.0, n)
    return (_smooth(noise, 5) - _smooth(noise, 48)) * env * 0.5


def _decode(path: Path, seconds: float = 4.0) -> np.ndarray:
    cmd = [find_tool("ffmpeg"), "-v", "error", "-t", str(seconds), "-i", str(path), "-ac", "1", "-ar", str(SR),
           "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=60).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    fade = min(len(x), int(SR * 0.4))  # recordings end on a short fade, never a click
    if fade:
        x[-fade:] *= np.linspace(1, 0, fade)
    return x


def sound(kind: str, rng, folder: Path | None = None) -> tuple[np.ndarray, str]:
    """(samples, where from): a real recording from assets/sfx/<kind>/ when there is one, else the built-in one."""
    folder = folder or ROOT / "assets" / "sfx"
    files = sorted(p for p in (folder / kind).glob("*") if p.suffix.lower() in EXTS) if (folder / kind).is_dir() \
        else []
    if files:
        pick = files[int(rng.integers(len(files)))]
        try:
            return _decode(pick), pick.name
        except Exception as exc:
            log.info("Couldn't read the sound %s: %s", pick.name, exc)
    return BUILT_IN[kind](rng), "built-in"


def build(scenes: list, spans: list[tuple[float, float]], total: float, whoosh_times: list[float], path: Path,
          folder: Path | None = None, seed: int = 0) -> tuple[Path | None, list[str]]:
    """One sound-effects track for a footage video. Returns (path or None, what was placed, for the log)."""
    rng = np.random.default_rng(seed or random.randrange(1 << 30))
    track = np.zeros(int(SR * (total + 1)), dtype=np.float32)
    placed: list[str] = []

    def put(at: float, clip: np.ndarray, gain: float) -> None:
        i = int(max(0.0, at) * SR)
        j = min(len(track), i + len(clip))
        if 0 <= i < j:
            track[i:j] += (clip[: j - i] * gain).astype(np.float32)

    budget = max(1, round(MAX_EFFECTS_PER_MINUTE * total / 60))
    last = -MIN_GAP
    for i, (scene, (a, b)) in enumerate(zip(scenes, spans)):
        if len([p for p in placed if not p.startswith("whoosh")]) >= budget:
            break
        kind = kind_of(getattr(scene, "subject", "") or "", list(getattr(scene, "visual_queries", []) or []))
        if not kind or a - last < MIN_GAP or a > total - 1.0:
            continue
        clip, source = sound(kind, rng, folder)
        peak = float(np.max(np.abs(clip))) or 1.0
        put(a + 0.05, clip / peak, 0.55)
        placed.append(f"{kind} at {a:.1f}s ({source})")
        last = a
    for t in whoosh_times:
        if 0.2 <= t < total - 0.2:
            put(t - 0.25, _whoosh(rng), 0.5)  # peaks as the moment lands
            placed.append(f"whoosh at {t:.1f}s")
    if not placed:
        return None, []
    peak = float(np.max(np.abs(track))) or 1.0
    pcm = (np.clip(track / max(peak, 1.0), -1, 1) * 32767 * 0.6).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return path, placed
