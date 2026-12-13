"""Cut to the beat: find the background music's beat, move each shot change onto the nearest beat (if one is close),
and measure each track's mood (tense, epic or curious) so the music can match the script.

The beat is found with a plain onset-strength + autocorrelation tempo estimate (numpy only), cached per music file.
Music with no clear beat (ambient pads) is left alone: cuts stay where the narration put them.
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import numpy as np

from .utils import data_home, find_tool, log

SR = 11025          # analysis sample rate
HOP = 128           # ~11.6 ms per onset frame
WIN = 1024
MIN_BPM, MAX_BPM = 70, 180
MIN_STRENGTH = 1.25  # how much the best tempo must stand out from the rest to count as a clear beat
SNAP = 0.22         # a cut moves onto a beat at most this far (seconds)
MIN_SHOT = 0.8      # no shot gets shorter than this by moving a cut


def _decode(path: Path, seconds: float = 1200) -> np.ndarray:  # the whole track: its length sets the loop
    cmd = [find_tool("ffmpeg"), "-v", "error", "-t", str(seconds), "-i", str(path), "-ac", "1", "-ar", str(SR),
           "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def analyse(samples: np.ndarray, sr: int = SR) -> dict:
    """{"period": seconds per beat, "phase": first beat (s), "length": track seconds, "strength": clarity}."""
    length = len(samples) / sr
    if length < 4:
        return {"period": 0.0, "phase": 0.0, "length": length, "strength": 0.0}
    frames = 1 + (len(samples) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(frames)[:, None]
    spec = np.abs(np.fft.rfft(samples[idx] * np.hanning(WIN)[None, :], axis=1))
    spec = np.log1p(spec * 10)
    flux = np.maximum(spec[1:] - spec[:-1], 0).sum(axis=1)  # onset strength: how much louder each band got
    flux = np.concatenate([[0.0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, "same")  # remove the slow loudness trend
    flux = np.maximum(flux, 0)
    if not flux.any():
        return {"period": 0.0, "phase": 0.0, "length": length, "strength": 0.0}
    fps = sr / HOP
    lo, hi = int(fps * 60 / MAX_BPM), int(fps * 60 / MIN_BPM)
    ac = np.correlate(flux, flux, "full")[len(flux) - 1:][: hi + 2]
    lags = np.arange(lo, hi + 1)
    # a gentle preference for tempos near 120 BPM, as people tap along
    bpm = 60 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpm / 120) / 0.9) ** 2)
    scores = ac[lags] * weight
    k = int(np.argmax(scores))
    best = float(lags[k])
    if 0 < k < len(scores) - 1:  # between two lags: a parabola through the peak gives the fractional period
        a, b, c = scores[k - 1], scores[k], scores[k + 1]
        if a - 2 * b + c:
            best += 0.5 * (a - c) / (a - 2 * b + c)
    strength = float(scores.max() / (np.median(scores) + 1e-9))
    # the beat's phase: where pulses `best` frames apart line up with the most onset energy (in tenths of a frame)
    n = len(flux)
    pulses = np.arange(0, n - best, best)
    cands = np.arange(0, best, 0.1)
    phases = [flux[np.minimum((pulses + p).round().astype(int), n - 1)].sum() for p in cands]
    phase = float(cands[int(np.argmax(phases))])
    # a frame's flux peaks when the onset is mid-window: half a window later than the frame's start
    return {"period": best / fps, "phase": (phase / fps + WIN / 2 / sr) % (best / fps), "length": length,
            "strength": strength}


def beat_info(music: Path) -> dict | None:
    """The music file's beat (cached). None when it has no clear beat or can't be read."""
    cache_dir = data_home() / "cache" / "beats"
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        stat = music.stat()
    except OSError:
        return None
    key = cache_dir / f"{music.stem[:60]}-{stat.st_size}-{int(stat.st_mtime)}.json"
    try:
        info = json.loads(key.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        try:
            info = analyse(_decode(music))
        except Exception as exc:
            log.info("Couldn't find the beat of %s: %s", music.name, exc)
            return None
        key.write_text(json.dumps(info), encoding="utf-8")
    if info["period"] <= 0 or info["strength"] < MIN_STRENGTH:
        return None
    return info


MOODS = ("tense", "epic", "curious")


def track_mood(music: Path) -> str:
    """A track's mood from how it sounds (cached): loud = "epic", dark and quieter = "tense", brighter and quieter
    = "curious". Measured on the first 90 s. config music.moods can override it per track."""
    cache_dir = data_home() / "cache" / "beats"
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        stat = music.stat()
    except OSError:
        return ""
    key = cache_dir / f"{music.stem[:60]}-{stat.st_size}-{int(stat.st_mtime)}-mood.json"
    try:
        return json.loads(key.read_text(encoding="utf-8"))["mood"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        x = _decode(music, 90)
    except Exception as exc:
        log.info("Couldn't measure %s: %s", music.name, exc)
        return ""
    loud = 20 * math.log10(float(np.sqrt(np.mean(x ** 2))) + 1e-9)
    seg = x[: len(x) // 2048 * 2048].reshape(-1, 2048)
    spec = np.abs(np.fft.rfft(seg * np.hanning(2048), axis=1))
    freqs = np.fft.rfftfreq(2048, 1 / SR)
    centroid = float((spec * freqs).sum() / (spec.sum() + 1e-9))
    mood = "epic" if loud > -16 else "tense" if centroid < 950 else "curious"
    key.write_text(json.dumps({"mood": mood, "loudness_db": round(loud, 1), "centroid_hz": round(centroid)}),
                   encoding="utf-8")
    return mood


def beat_times(info: dict, total: float) -> list[float]:
    """Beat times across the whole video; the music loops from its start (as the render plays it)."""
    out, start = [], 0.0
    length = info["length"] or total
    while start < total + 1:
        t = start + info["phase"]
        while t < min(start + length, total + 1):
            out.append(t)
            t += info["period"]
        start += length
    return out


def snap_cuts(shots: list, beats: list[float], fps: int) -> int:
    """Move each cut between two shots onto the nearest beat within SNAP seconds, keeping every shot at least
    MIN_SHOT long (and the first shot's start and the last shot's end fixed). Returns how many cuts moved."""
    if not beats or len(shots) < 2:
        return 0
    arr = np.asarray(beats)
    moved = 0
    for k in range(len(shots) - 1):
        cut = shots[k].end
        j = int(np.argmin(np.abs(arr - cut)))
        target = float(arr[j])
        if abs(target - cut) > SNAP or abs(target - cut) < 1 / fps:
            continue
        if target - shots[k].start < MIN_SHOT or shots[k + 1].end - target < MIN_SHOT:
            continue
        shots[k].end = shots[k + 1].start = target
        moved += 1
    for sh in shots:  # exact frame counts again, so nothing drifts
        sh.frames = max(1, round(sh.end * fps) - round(sh.start * fps))
    return moved
