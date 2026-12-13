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
    voice_used: str = ""                    # the voice that recorded it ("sapi" = the offline Windows voice)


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


def _sapi_synth(text: str, wav_path: Path, rate_pct: int, voice_name: str = "") -> None:
    """Offline fallback using the built-in Windows speech engine."""
    if os.name != "nt":
        raise RuntimeError("The SAPI voice is only available on Windows.")
    rate = max(-10, min(10, round(rate_pct / 10)))
    target = str(wav_path).replace("'", "''")
    pick = voice_name.replace("'", "''")
    script = (
        "[Console]::InputEncoding = [Text.Encoding]::UTF8;"
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        + (f"try {{ $s.SelectVoice('{pick}') }} catch {{}};" if pick else "")
        + f"$s.Rate = {rate};"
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


# ---------------------------------------------------------------- delivery
# Every line used to be read at one speed with the same 0.14 s between lines, which sounds like a machine reading
# a list. A narrator speeds through set-up, slows for a short punchy line, stops for a beat after a question and
# before the reveal, and lands the last line slower. voice.expressive: false brings back the even reading.

# A line starting like this turns the story ("But...", "Here's the trick...") - a beat of silence before it.
TURN = re.compile(r"^\s*(but|yet|however|instead|here'?s|here is|the (answer|secret|trick|catch|reason|twist)|"
                  r"it turns out|turns out|that'?s (why|how)|that is (why|how)|so here|the real|now here)\b", re.I)


def delivery(texts: list[str], rate: str, pitch: str, fmt: str, expressive: bool = True, turn: int = -1
             ) -> tuple[list[tuple[str, str]], list[float]]:
    """(rate, pitch) for each line and the pause before each line (the first is 0). turn: the line where the story
    turns, as the script writer marked it; without one, the first line from the third on that starts like a turn."""
    short = fmt == "short"
    gap = 0.14 if short else 0.4
    base_rate, base_pitch = _rate_pct(rate), _rate_pct(pitch)
    n = len(texts)
    if not expressive or n == 0:
        return [(rate, pitch)] * n, [0.0] + [gap] * (n - 1)
    if not (isinstance(turn, int) and 2 <= turn < n):
        turn = next((i for i in range(2, n) if TURN.match(texts[i])), -1)
    styles, gaps = [], [0.0]
    for i, text in enumerate(texts):
        words = len(text.split())
        r, p = base_rate, base_pitch
        if i == 0:
            p += 3                       # the hook: a little brighter
        elif i == n - 1 and n > 2:
            r -= 8                       # the payoff: slower, so it lands
            p -= 2
        elif i == turn:
            r -= 4                       # the reveal: a touch slower
        elif words <= 7:
            r -= 5                       # a short punchy line: give each word its weight
        elif words >= 16:
            r += 3                       # a long set-up line moves along
        styles.append((f"{r:+d}%", f"{p:+d}Hz"))
        if i == 0:
            continue
        before = gap
        if texts[i - 1].rstrip().endswith("?"):
            before = gap + (0.22 if short else 0.3)   # let the question hang for a moment
        if i == turn:
            before = max(before, gap + (0.3 if short else 0.45))  # a breath before the reveal
        if i == n - 1 and n > 2:
            before = max(before, gap + (0.16 if short else 0.3))
        gaps.append(round(before, 2))
    return styles, gaps


# ---------------------------------------------------------------- public API


def pronounce(text: str, cfg: dict) -> str:
    """The narration as the voice should say it: voice.pronunciations rewrites names it gets wrong ("BrahMos" ->
    "Brah-Moss"). Whole words only, any case; captions keep the real spelling."""
    fixes = (cfg.get("voice") or {}).get("pronunciations") or {}
    for word, say in sorted(fixes.items(), key=lambda kv: -len(str(kv[0]))):  # longest first: "Su-30MKI" before "Su"
        word, say = str(word).strip(), str(say).strip()
        if word and say:
            # not inside a longer word; a hyphen after is fine ("BrahMos-ER" -> "Brah-Moss-ER")
            text = re.sub(rf"(?<![\w-]){re.escape(word)}(?!\w)", lambda _m, s=say: s, text, flags=re.IGNORECASE)
    return text


def synthesize(texts: list[str], workdir: Path, cfg: dict, fmt: str, turn: int = -1) -> Narration:
    """Record every line. Edge (Microsoft's free neural voices) first; if it fails, the whole video is recorded
    again with a backup Edge voice (never two voices in one video); if Edge itself is down, the offline Windows
    voice (voice.fallback_to_sapi), so the slot isn't lost."""
    voice_cfg = cfg["voice"]
    provider = (voice_cfg.get("provider") or "edge").lower()
    rate = voice_cfg.get("rate_short" if fmt == "short" else "rate_long") or "+0%"
    pitch = voice_cfg.get("pitch") or "+0Hz"
    voice = voice_cfg.get("name") or "en-US-AndrewMultilingualNeural"
    audio_dir = workdir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    spoken = [pronounce(t, cfg) for t in texts]
    if spoken != list(texts):
        log.info("Pronunciation fixes applied to %d lines", sum(a != b for a, b in zip(spoken, texts)))
    styles, gaps = delivery(spoken, rate, pitch, fmt, voice_cfg.get("expressive", True), turn)

    scene_words: list[list[Word]] = []
    wavs: list[Path] = []
    used = ""
    if provider == "edge":
        voices = [voice] + [v for v in (voice_cfg.get("backup_names") or []) if v and v != voice][:1]
        last_exc: Exception | None = None
        for v in voices:
            kept = sum(1 for t, (r, p) in zip(spoken, styles) if _cache_files(t, v, r, p)[1].exists())
            log.info("Voiceover: %d scenes with %s (%s)%s", len(spoken), v, rate,
                     f"; {kept} already recorded in an earlier try" if kept else "")

            async def _all(v=v):
                job = _EdgeRun()
                results = await asyncio.gather(*[
                    _edge_synth(t, v, r, p, audio_dir / f"scene_{i:03d}.mp3", job)
                    for i, (t, (r, p)) in enumerate(zip(spoken, styles))
                ], return_exceptions=True)
                return job, results

            try:
                job, results = asyncio.run(_all())
                failed = [r for r in results if isinstance(r, BaseException)]
                if failed:  # every line got its tries, so the ones that worked are kept for the next attempt
                    done = len(spoken) - len(failed)
                    raise TemporaryError(f"{job.failed or failed[0]} ({done} of {len(spoken)} lines are recorded "
                                         "and kept for the next try)")
            except Exception as exc:
                last_exc = exc
                if v != voices[-1]:
                    log.warning("Edge voice %s failed (%s); recording the whole video with the backup voice %s.",
                                v, exc, voices[-1])
                continue
            for i, words in enumerate(results):
                wav = audio_dir / f"scene_{i:03d}.wav"
                _to_wav(audio_dir / f"scene_{i:03d}.mp3", wav)
                wavs.append(wav)
                scene_words.append(words or _estimate_words(spoken[i], wav_duration(wav)))
            used = v
            break
        if not used:
            if not voice_cfg.get("fallback_to_sapi", False):
                raise TemporaryError(
                    f"{last_exc}. The free Edge voice service or the internet had a problem; the autopilot tries "
                    "again later. If it keeps happening, set voice.provider: sapi (offline Windows voice) "
                    "in config.yaml."
                ) from last_exc
            log.warning("Edge voices failed (%s); recording with the offline Windows voice instead.", last_exc)
            provider = "sapi"
    if provider == "sapi":
        sapi_name = voice_cfg.get("sapi_name") or ""
        log.info("Voiceover: %d scenes with the offline Windows voice%s", len(spoken),
                 f" ({sapi_name})" if sapi_name else "")
        wavs, scene_words = [], []
        for i, text in enumerate(spoken):
            raw = audio_dir / f"scene_{i:03d}_sapi.wav"
            _sapi_synth(text, raw, _rate_pct(styles[i][0]), sapi_name)
            wav = audio_dir / f"scene_{i:03d}.wav"
            _to_wav(raw, wav)
            wavs.append(wav)
            scene_words.append(_estimate_words(text, wav_duration(wav)))
        used = "sapi"
    elif provider != "edge":
        raise ValueError(f"Unknown voice provider: {provider}")

    narration = _assemble(wavs, scene_words, workdir / "narration.wav", fmt, gaps)
    narration.voice_used = used
    return narration


def _assemble(wavs: list[Path], scene_words: list[list[Word]], out: Path, fmt: str,
              gaps: list[float] | None = None) -> Narration:
    """Trim each scene's silence, join with pauses (gaps[i] before line i), and shift word times to absolute."""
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
            frames_out += silence(gaps[i] if gaps and i < len(gaps) else gap)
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
