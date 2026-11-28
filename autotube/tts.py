"""Voiceover: synthesizes each scene with word timings and builds narration.wav."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from .utils import TemporaryError, data_home, find_tool, log, run, wav_duration

SAMPLE_RATE = 48000
# The free Edge voice sometimes answers "No audio was received" for a while, even for ordinary
# sentences (in a test, one failed 4 times in a row, then worked). So each sentence gets 8 tries,
# with these waits between them: about 2 minutes in all.
EDGE_WAITS = (2, 4, 8, 15, 20, 30, 30)


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Narration:
    wav: Path
    duration: float
    scene_spans: list[tuple[float, float]]  # visual span per scene; contiguous, covers 0..duration
    scene_words: list[list[Word]]           # word timings per scene, absolute seconds


# ---------------------------------------------------------------- recorded-line cache
# Every line the Edge voice records is kept for a while, so when a video stops halfway (the voice service
# failed on a few lines, or the PC was shut down) the next try only asks for the lines still missing.

VOICE_CACHE_DAYS = 14  # a recorded line is deleted after this many days without use


def _cache_files(text: str, voice: str, rate: str, pitch: str) -> tuple[Path, Path]:
    key = hashlib.sha1(f"{voice}|{rate}|{pitch}|{text}".encode("utf-8")).hexdigest()
    folder = data_home() / "cache" / "tts"
    return folder / f"{key}.mp3", folder / f"{key}.json"


def _from_cache(text: str, voice: str, rate: str, pitch: str, mp3_path: Path) -> list[Word] | None:
    mp3, meta = _cache_files(text, voice, rate, pitch)
    try:
        if mp3.stat().st_size == 0:
            return None
        words = [Word(t, s, e) for t, s, e in json.loads(meta.read_text(encoding="utf-8"))]
        shutil.copyfile(mp3, mp3_path)
        now = time.time()
        for p in (mp3, meta):
            os.utime(p, (now, now))  # recently used lines stay
        return words
    except (OSError, ValueError, TypeError):
        return None


def _to_cache(text: str, voice: str, rate: str, pitch: str, mp3_path: Path, words: list[Word]) -> None:
    mp3, meta = _cache_files(text, voice, rate, pitch)
    try:
        mp3.parent.mkdir(parents=True, exist_ok=True)
        part = mp3.with_suffix(".part")
        shutil.copyfile(mp3_path, part)
        os.replace(part, mp3)
        meta.write_text(json.dumps([[w.text, w.start, w.end] for w in words]), encoding="utf-8")  # last: marks it complete
    except OSError as exc:
        log.debug("Couldn't keep a recorded line for later: %s", exc)


def prune_cache(days: float = VOICE_CACHE_DAYS) -> int:
    """Delete recorded lines not used for `days` days. Returns how many files were removed."""
    folder = data_home() / "cache" / "tts"
    if not folder.is_dir():
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for p in folder.iterdir():
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


# ---------------------------------------------------------------- engines


async def _edge_once(text: str, voice: str, rate: str, pitch: str, mp3_path: Path) -> list[Word]:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    words: list[Word] = []
    with open(mp3_path, "wb") as fh:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append(Word(chunk["text"], start, start + chunk["duration"] / 1e7))
    if mp3_path.stat().st_size == 0:
        raise RuntimeError("edge-tts returned no audio")
    return words


class _EdgeRun:
    """Shared by the lines of one voiceover: at most 6 at a time, and once one line has run out of
    tries, the others get only one more try each (whatever works is kept for the next attempt)."""

    def __init__(self) -> None:
        self.sem = asyncio.Semaphore(6)  # 6 lines recorded at a time (was 4): a long video's voice in about half the time
        self.failed: Exception | None = None


async def _edge_synth(text: str, voice: str, rate: str, pitch: str, mp3_path: Path, job: _EdgeRun) -> list[Word]:
    cached = _from_cache(text, voice, rate, pitch, mp3_path)
    if cached is not None:
        return cached
    last_exc: Exception | None = None
    async with job.sem:
        for attempt in range(len(EDGE_WAITS) + 1):
            try:
                words = await _edge_once(text, voice, rate, pitch, mp3_path)
                _to_cache(text, voice, rate, pitch, mp3_path, words)
                return words
            except Exception as exc:  # network hiccups, throttling, "No audio was received"
                last_exc = exc
                if job.failed is not None or attempt == len(EDGE_WAITS):
                    break
                await asyncio.sleep(EDGE_WAITS[attempt])
    error = TemporaryError(f"edge-tts failed after {attempt + 1} tries: {last_exc}")
    if job.failed is None:
        job.failed = error
    raise error


def _sapi_synth(text: str, wav_path: Path, rate_pct: int) -> None:
    """Offline fallback using the built-in Windows speech engine."""
    if os.name != "nt":
        raise RuntimeError("The SAPI voice is only available on Windows.")
    rate = max(-10, min(10, round(rate_pct / 10)))
    target = str(wav_path).replace("'", "''")
    script = (
        "[Console]::InputEncoding = [Text.Encoding]::UTF8;"
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.Rate = {rate};"
        f"$s.SetOutputToWaveFile('{target}');"
        "$s.Speak([Console]::In.ReadToEnd());"
        "$s.Dispose()"
    )
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], input_text=text)


def _estimate_words(text: str, duration: float) -> list[Word]:
    """Approximate word timings when the engine gives none (SAPI fallback)."""
    tokens = text.split()
    if not tokens:
        return []
    weights = []
    for tok in tokens:
        w = len(re.sub(r"\W", "", tok)) + 2
        if tok[-1] in ".!?":
            w += 5
        elif tok[-1] in ",;:":
            w += 3
        weights.append(w)
    usable = max(0.2, duration - 0.15)
    total = float(sum(weights))
    t = 0.05
    out = []
    for tok, w in zip(tokens, weights):
        d = usable * w / total
        out.append(Word(tok, t, t + d * 0.85))
        t += d
    return out


def _to_wav(src: Path, dst: Path) -> None:
    run([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(dst)])


def _rate_pct(rate: str) -> int:
    m = re.match(r"([+-]?\d+)", rate or "0")
    return int(m.group(1)) if m else 0


# ---------------------------------------------------------------- public API


def synthesize(texts: list[str], workdir: Path, cfg: dict, fmt: str) -> Narration:
    voice_cfg = cfg["voice"]
    provider = (voice_cfg.get("provider") or "edge").lower()
    rate = voice_cfg.get("rate_short" if fmt == "short" else "rate_long") or "+0%"
    pitch = voice_cfg.get("pitch") or "+0Hz"
    voice = voice_cfg.get("name") or "en-US-AndrewMultilingualNeural"
    audio_dir = workdir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    scene_words: list[list[Word]] = []
    wavs: list[Path] = []
    if provider == "edge":
        kept = sum(1 for t in texts if _cache_files(t, voice, rate, pitch)[1].exists())
        log.info("Voiceover: %d scenes with %s (%s)%s", len(texts), voice, rate,
                 f"; {kept} already recorded in an earlier try" if kept else "")

        async def _all():
            job = _EdgeRun()
            results = await asyncio.gather(*[
                _edge_synth(t, voice, rate, pitch, audio_dir / f"scene_{i:03d}.mp3", job)
                for i, t in enumerate(texts)
            ], return_exceptions=True)
            return job, results

        try:
            job, results = asyncio.run(_all())
            failed = [r for r in results if isinstance(r, BaseException)]
            if failed:  # every line got its tries, so the ones that worked are kept for the next attempt
                done = len(texts) - len(failed)
                raise TemporaryError(f"{job.failed or failed[0]} ({done} of {len(texts)} lines are recorded "
                                     "and kept for the next try)")
        except Exception as exc:
            if not voice_cfg.get("fallback_to_sapi", False):
                raise TemporaryError(
                    f"{exc}. The free Edge voice service or the internet had a problem; the autopilot tries "
                    "again later. If it keeps happening, set voice.provider: sapi (offline Windows voice) "
                    "in config.yaml."
                ) from exc
            log.warning("Edge voice failed (%s); falling back to the offline Windows voice.", exc)
            provider = "sapi"
        else:
            for i, words in enumerate(results):
                wav = audio_dir / f"scene_{i:03d}.wav"
                _to_wav(audio_dir / f"scene_{i:03d}.mp3", wav)
                wavs.append(wav)
                scene_words.append(words or _estimate_words(texts[i], wav_duration(wav)))
    if provider == "sapi":
        log.info("Voiceover: %d scenes with the offline Windows voice", len(texts))
        wavs, scene_words = [], []
        for i, text in enumerate(texts):
            raw = audio_dir / f"scene_{i:03d}_sapi.wav"
            _sapi_synth(text, raw, _rate_pct(rate))
            wav = audio_dir / f"scene_{i:03d}.wav"
            _to_wav(raw, wav)
            wavs.append(wav)
            scene_words.append(_estimate_words(text, wav_duration(wav)))
    elif provider != "edge":
        raise ValueError(f"Unknown voice provider: {provider}")

    return _assemble(wavs, scene_words, workdir / "narration.wav", fmt)


def _assemble(wavs: list[Path], scene_words: list[list[Word]], out: Path, fmt: str) -> Narration:
    """Trim each scene's silence, join with short pauses, and shift word times to absolute."""
    gap = 0.14 if fmt == "short" else 0.4
    lead_in = 0.08
    tail = 0.5 if fmt == "short" else 1.8

    frames_out = bytearray()
    starts: list[float] = []
    abs_words: list[list[Word]] = []

    def silence(seconds: float) -> bytes:
        return b"\x00\x00" * int(round(seconds * SAMPLE_RATE))

    frames_out += silence(lead_in)
    for i, (wav_path, words) in enumerate(zip(wavs, scene_words)):
        with wave.open(str(wav_path), "rb") as w:
            n = w.getnframes()
            data = w.readframes(n)
        dur = n / SAMPLE_RATE
        if words:
            cut_start = max(0.0, words[0].start - 0.06)
            cut_end = min(dur, max(words[-1].end + 0.22, cut_start + 0.3))
        else:
            cut_start, cut_end = 0.0, dur
        a, b = int(cut_start * SAMPLE_RATE), int(cut_end * SAMPLE_RATE)
        if i > 0:
            frames_out += silence(gap)
        start = len(frames_out) / 2 / SAMPLE_RATE
        starts.append(start)
        frames_out += data[a * 2:b * 2]
        abs_words.append([Word(wd.text, start + wd.start - cut_start, start + wd.end - cut_start)
                          for wd in words])
    frames_out += silence(tail)

    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(bytes(frames_out))
    total = len(frames_out) / 2 / SAMPLE_RATE

    spans = []
    for i, s in enumerate(starts):
        begin = 0.0 if i == 0 else s - 0.05
        end = total if i == len(starts) - 1 else starts[i + 1] - 0.05
        spans.append((begin, end))
    log.info("Voiceover ready: %.1f seconds", total)
    return Narration(wav=out, duration=total, scene_spans=spans, scene_words=abs_words)


async def _list_voices(prefix: str) -> list[dict]:
    import edge_tts

    voices = await edge_tts.list_voices()
    return [v for v in voices if v["ShortName"].lower().startswith(prefix.lower())]


def list_voices(prefix: str = "en-") -> list[dict]:
    return asyncio.run(_list_voices(prefix))
