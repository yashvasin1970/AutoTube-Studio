"""Video assembly with FFmpeg: per-shot clips -> concat -> captions + mixed audio."""
from __future__ import annotations

import json
import random
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import pause
from .media import Clip
from .utils import find_tool, log, run, run_ffmpeg

FPS = 30
FINAL_PRESET = "veryfast"  # x264 speed for the final encode (was "medium")
_GPU: list[bool] = []      # cached answer: can this PC's NVIDIA card encode (NVENC)?


def gpu_encoder() -> bool:
    """True if the NVIDIA card can encode video here (checked once with a tiny test encode). Needs a complete
    NVIDIA driver install (610+); until then everything is encoded on the processor, as before."""
    if not _GPU:
        try:
            run([find_tool("ffmpeg"), "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                 "color=black:s=256x256:r=30:d=0.5", "-c:v", "h264_nvenc", "-f", "null", "-"], timeout=60)
            _GPU.append(True)
            log.info("Encoding on the NVIDIA graphics card (much faster)")
        except Exception:
            _GPU.append(False)
    return _GPU[0]


def video_codec(quality: int, preset: str) -> list[str]:
    """Encoder arguments: the NVIDIA card when it works (constant-quality VBR at about the same quality as x264's
    CRF), else x264 on the processor."""
    if gpu_encoder():
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(quality + 1),
                "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(quality)]

# Calm, readable gradient palettes for shots that have no stock footage.
PALETTES = [
    ("0x0f2027", "0x203a43", "0x2c5364"),
    ("0x141e30", "0x243b55", "0x3a6073"),
    ("0x232526", "0x414345", "0x1c3d5a"),
    ("0x0b132b", "0x1c2541", "0x3a506b"),
    ("0x1a1a2e", "0x16213e", "0x0f3460"),
    ("0x2b1055", "0x3d1e6d", "0x0f4c75"),
]


@dataclass
class Shot:
    start: float
    end: float
    frames: int
    queries: list[str]
    scene: int
    clip: Clip | None = None
    fallback: list[str] = field(default_factory=list)
    offset: float | None = None   # where in the clip this shot starts (fixed before the AI visual check)
    punch: bool = False           # the first shot of a scene: it opens with a quick zoom that settles


def choose_offset(shot: Shot, seed: int) -> float:
    """Pick (once) where in the clip the shot starts, so the frame the AI checks is the one shown."""
    if shot.offset is not None:
        return shot.offset
    rng = random.Random(seed)
    needed = shot.frames / FPS
    if shot.clip and shot.clip.kind in ("image", "anim"):  # a photo has no timeline; a drawn scene starts at 0
        shot.offset = 0.0
        return shot.offset
    clip_dur = (shot.clip.duration if shot.clip else 0) or 0
    nasa = bool(shot.clip and shot.clip.provider in ("nasa", "commons"))  # agency films: titles at both ends
    offset = 0.0
    if clip_dur > needed + 1.0:
        # NASA videos open with logos/titles and end with credits: use the middle part.
        earliest = clip_dur * 0.12 if nasa else 0.0
        latest = min(clip_dur - needed - 0.5, clip_dur * (0.85 if nasa else 0.6))
        if latest > earliest:
            offset = rng.uniform(earliest, latest)
        elif latest > 0:
            offset = rng.uniform(0, latest)
    shot.offset = round(offset, 2)
    return shot.offset


def plan_shots(scene_spans: list[tuple[float, float]], scene_queries: list[list[str]],
               shot_seconds: float, fallback_queries: list[str], hook_shot_seconds: float = 0.0) -> list[Shot]:
    """hook_shot_seconds: faster cuts during the first scene (the hook), where most viewers decide to stay."""
    shots: list[Shot] = []
    for i, (s, e) in enumerate(scene_spans):
        dur = max(0.05, e - s)
        n = max(1, round(dur / (hook_shot_seconds if i == 0 and hook_shot_seconds > 0 else shot_seconds)))
        qs = scene_queries[i] or fallback_queries
        for k in range(n):
            a = s + dur * k / n
            b = s + dur * (k + 1) / n
            primary = qs[k % len(qs)]
            others = [q for q in qs if q != primary]
            shots.append(Shot(a, b, 0, [primary] + others, i, fallback=list(fallback_queries), punch=k == 0))
    # Exact frame counts so the cuts never drift away from the narration.
    for sh in shots:
        sh.frames = max(1, round(sh.end * FPS) - round(sh.start * FPS))
    return shots


# Every shot gets the same colour labels, whatever its source clip had. A shot labelled differently (for example
# a full-range clip among limited-range ones) used to make the final encode restart its filters mid-video, and
# the voice-levelling filter lost the ~3 s of sound it was holding each time (Shorts lost 3-6 s, long videos up
# to 20 s, Nov 2026).
SHOT_PARAMS = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
SHOT_COLOUR = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
# Broadcast-style voice: cut rumble, lift the presence range that makes speech crisp, add a little low warmth, and
# even out the loud and quiet words so the narration sounds punchy rather than flat.
VOICE_POLISH = ("highpass=f=80,equalizer=f=180:t=q:w=1:g=1.5,equalizer=f=3200:t=q:w=1.2:g=3,"
                "acompressor=threshold=0.1:ratio=3:attack=5:release=120:makeup=1.5")
# Time limits, so one bad clip can't hold the whole video at "Rendering" forever. A normal shot takes seconds to
# a minute; past the limit the shot falls back to a plain background like any other clip that fails.
SHOT_TIMEOUT = 120         # seconds, plus SHOT_TIMEOUT_PER_SECOND for each second of the shot
SHOT_TIMEOUT_PER_SECOND = 30
FINAL_STALL_SECONDS = 300  # the final encode is stopped when it makes no progress for this long
VOICE_TOLERANCE = 0.3  # seconds of sound a finished video may lack (encoder padding) before it counts as broken


def audio_seconds(video: Path) -> float:
    """How much sound a finished video really holds (its AAC frames), whatever its header says."""
    out = run([find_tool("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries",
               "stream=nb_frames,sample_rate", "-of", "json", str(video)]).stdout
    stream = (json.loads(out or "{}").get("streams") or [{}])[0]
    try:
        return int(stream["nb_frames"]) * 1024 / int(stream["sample_rate"])
    except (KeyError, ValueError, ZeroDivisionError):
        return 0.0


CAMERA_MOVE = "look3"  # changes when the look changes, so shots from an earlier try aren't reused with the old one
# One film look for every shot, whatever site it came from: gentle contrast, cool shadows and warm highlights, soft
# dark corners and a fine film grain (which also hides the softness of upscaled footage).
LOOK = ("curves=r='0/0 0.25/0.225 0.75/0.785 1/1':g='0/0 0.25/0.238 0.75/0.762 1/1':"
        "b='0/0.025 0.25/0.265 0.75/0.725 1/0.965',eq=saturation=1.08,vignette=angle=PI/7:eval=init,"
        "noise=alls=3:allf=t+u")
# Footage blown up a lot (720p in a 1080p frame, or a wide clip cropped to vertical) gets a light sharpen.
SHARPEN = "unsharp=5:5:0.5:5:5:0"
PUNCH_ZOOM, PUNCH_SECONDS = 0.10, 0.35  # a new scene opens 10% zoomed in and settles in a third of a second


def _punch(width: int, height: int) -> str:
    p = f"min(t/{PUNCH_SECONDS},1)"
    return (f"scale=w='trunc(iw*(1+{PUNCH_ZOOM}*pow(1-{p},2))/2)*2':h=-2:eval=frame:flags=bicubic,"
            f"crop={width}:{height}")


_BORDERS: dict[str, str] = {}
_BORDERS_LOCK = threading.Lock()


def _borders(path: str, offset: float) -> str:
    """A crop that removes black bars burned into a clip (a 4:3 film inside a 16:9 frame, a letterboxed trailer),
    or "" if it has none. Measured once per clip on a second and a half of it."""
    key = f"{path}|{round(offset)}"
    with _BORDERS_LOCK:
        if key in _BORDERS:
            return _BORDERS[key]
    crop = ""
    try:
        args = [find_tool("ffmpeg"), "-hide_banner", "-nostats"]
        if path.startswith("http"):
            args += ["-rw_timeout", "30000000"]
        out = run(args + ["-ss", f"{offset + 0.3:.2f}", "-t", "1.5", "-i", path, "-an",
                          "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"], timeout=90)
        found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", (out.stderr or "") + (out.stdout or ""))
        size = re.search(r"Stream #.*Video:.*?(\d{3,5})x(\d{3,5})", out.stderr or "")
        if found and size:
            w, h, x, y = map(int, found[-1])
            iw, ih = int(size.group(1)), int(size.group(2))
            # only real bars: at least 4% of a side, and keep at least half the picture
            if (w < iw * 0.96 or h < ih * 0.96) and w >= iw * 0.5 and h >= ih * 0.5:
                crop = f"crop={w}:{h}:{x}:{y},"
    except Exception:
        crop = ""
    with _BORDERS_LOCK:
        _BORDERS[key] = crop
    return crop
MOVE_ZOOM = 1.10      # the clip is scaled 10% larger than the frame, and the frame glides across that margin


def _camera_move(width: int, height: int, seconds: float, seed: int, zoom: float = MOVE_ZOOM) -> str:
    """A slow, steady camera glide across the clip (a different direction for each shot), so footage never sits
    still. Cheap: the clip is scaled up 10% once and a moving crop window does the rest."""
    rng = random.Random(seed * 7919 + 13)
    sw, sh = (int(round(v * zoom / 2)) * 2 for v in (width, height))
    a, b = rng.choice([(0.0, 1.0), (1.0, 0.0), (0.5, 0.5)]), rng.choice([(0.0, 1.0), (1.0, 0.0), (0.5, 0.5)])
    if a == (0.5, 0.5) and b == (0.5, 0.5):  # never a still shot
        a = (0.0, 1.0)
    d = max(0.5, seconds)

    def pos(start: float, end: float, size: str) -> str:
        return f"({size})*({start}+({end - start})*min(t/{d:.3f},1))"  # inside '...' quotes, so the comma is fine

    return (f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos:out_range=tv,"
            f"crop={width}:{height}:x='{pos(a[0], a[1], 'iw-ow')}':y='{pos(b[0], b[1], 'ih-oh')}'")


PHOTO_ZOOM = 1.2  # photos get a wider glide than video (nothing else moves in them)
# A clip that would have to be blown up more than this to fill the frame (a 720p wide clip cropped to a vertical
# sliver is enlarged about 3x) looks blurry and loses its subject at the edges: it's shown whole across the
# middle over a blurred copy of itself instead, like a wide photo.
MAX_FILL_ZOOM = 2.0


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def fill_zoom(clip: Clip, width: int, height: int) -> float:
    """How much a clip is enlarged to fill the frame (camera glide included)."""
    cw, ch = clip.width or width, clip.height or height
    return max(width / cw, height / ch) * MOVE_ZOOM


def uses_band(clip: Clip, width: int, height: int) -> bool:
    """A wide video clip in a vertical video (or a tall one in a wide video) too small to fill the frame sharply."""
    if not (clip.width and clip.height) or clip.kind == "image":
        return False
    aspect = clip.width / clip.height
    crossed = (height > width and aspect > (width / height) * 1.35) or \
              (width > height and aspect < (width / height) / 1.35)
    return crossed and fill_zoom(clip, width, height) > MAX_FILL_ZOOM


def band_zoom(clip: Clip, width: int, height: int) -> float:
    """How much a clip shown as a band (see photo_layout) is enlarged."""
    aspect = clip.width / clip.height
    if height > width:
        return max(height * 0.5, width / aspect * 1.12) / clip.height
    return max(width * 0.45, height * aspect * 1.12) / clip.width


def photo_layout(clip: Clip, width: int, height: int, seconds: float = 0.0, seed: int = 0,
                 moving: bool = True) -> str:
    """Filters that turn a photo into a shot. A wide photo in a vertical video isn't cropped down to a sliver (a jet
    would lose its nose and tail): it sits across the middle over a blurred, darkened copy of itself, and the
    camera slides along it. A tall photo in a wide video does the same sideways, tilting up or down it.
    Otherwise the photo fills the frame and the camera glides over it.
    moving=False: the still frame the AI check and the thumbnail look at."""
    aspect = clip.width / clip.height if clip.width and clip.height else 1.5
    if width > height and aspect < (width / height) / 1.35:  # a tall photo in a wide video: the camera tilts
        fg_w = _even(max(width * 0.45, height * aspect * 1.12))
        fg_h = _even(fg_w / aspect)
        a, b = random.Random(seed * 31 + 7).choice([(0.0, 1.0), (1.0, 0.0)])
        d = max(0.5, seconds)
        y = f"(ih-oh)*({a}+({b - a})*min(t/{d:.3f},1))" if moving else "(ih-oh)/2"
        bw, bh = _even(width / 4), _even(height / 4)
        return (f"split=2[bg][fg];"
                f"[bg]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=10:2,"
                f"scale={width}:{height},eq=brightness=-0.18:saturation=0.85[bgb];"
                f"[fg]scale={fg_w}:{fg_h}:flags=lanczos:out_range=tv,crop={fg_w}:{height}:x=0:y='{y}'[fgc];"
                f"[bgb][fgc]overlay=(W-w)/2:0")
    if height > width and aspect > (width / height) * 1.35:
        fg_h = _even(max(height * 0.5, width / aspect * 1.12))
        fg_w = _even(fg_h * aspect)
        a, b = random.Random(seed * 31 + 7).choice([(0.0, 1.0), (1.0, 0.0)])
        d = max(0.5, seconds)
        x = f"(iw-ow)*({a}+({b - a})*min(t/{d:.3f},1))" if moving else "(iw-ow)/2"
        bw, bh = _even(width / 4), _even(height / 4)
        return (f"split=2[bg][fg];"
                f"[bg]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=10:2,"
                f"scale={width}:{height},eq=brightness=-0.18:saturation=0.85[bgb];"
                f"[fg]scale={fg_w}:{fg_h}:flags=lanczos:out_range=tv,crop={width}:{fg_h}:x='{x}':y=0[fgc];"
                f"[bgb][fgc]overlay=0:(H-h)/2")
    if moving:
        return _camera_move(width, height, seconds, seed, zoom=PHOTO_ZOOM)
    return f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}"


def _render_shot(shot: Shot, out: Path, width: int, height: int, seed: int) -> None:
    needed = shot.frames / FPS
    punch = f"{_punch(width, height)}," if shot.punch else ""
    if shot.clip and shot.clip.path and shot.clip.kind == "anim":  # drawn at the exact size: just join it
        args = ["-i", str(shot.clip.path), "-vf",
                f"fps={FPS},{punch}setsar=1,tpad=stop=-1:stop_mode=clone,format=yuv420p,{SHOT_PARAMS}"]
    elif shot.clip and shot.clip.path and shot.clip.kind == "image":
        vf = (f"{photo_layout(shot.clip, width, height, needed, seed)},{punch}setsar=1,{LOOK},"
              f"format=yuv420p,{SHOT_PARAMS}")
        args = ["-loop", "1", "-framerate", str(FPS), "-i", str(shot.clip.path), "-vf", vf]
    elif shot.clip and shot.clip.path:
        args: list[str] = []
        clip_dur = shot.clip.duration or 0
        remote = str(shot.clip.path).startswith("http")
        if remote:
            args += ["-rw_timeout", "30000000"]  # give up on a stalled stream after 30 s
        if clip_dur and clip_dur < needed + 0.2 and not remote:
            args += ["-stream_loop", "-1"]
        else:
            offset = choose_offset(shot, seed)
            if offset > 0:
                args += ["-ss", f"{offset:.2f}"]
        bars = _borders(str(shot.clip.path), shot.offset or 0.0)
        if uses_band(shot.clip, width, height):  # too small to fill the frame sharply: show it whole as a band
            layout, zoom = photo_layout(shot.clip, width, height, needed, seed), band_zoom(shot.clip, width, height)
        else:
            layout, zoom = _camera_move(width, height, needed, seed), fill_zoom(shot.clip, width, height)
        sharpen = f"{SHARPEN}," if zoom > 1.3 else ""
        vf = (f"{bars}fps={FPS},{layout},{sharpen}{punch}setsar=1,{LOOK},"
              f"tpad=stop=-1:stop_mode=clone,format=yuv420p,{SHOT_PARAMS}")
        args += ["-i", str(shot.clip.path), "-vf", vf]
    else:
        c0, c1, c2 = PALETTES[seed % len(PALETTES)]
        src = (f"gradients=s={width}x{height}:r={FPS}:c0={c0}:c1={c1}:c2={c2}:n=3:"
               f"speed=0.012:seed={seed}")
        args = ["-f", "lavfi", "-i", src, "-vf", f"format=yuv420p,{SHOT_PARAMS}"]
    args += ["-frames:v", str(shot.frames), "-an", *video_codec(18, "veryfast"), "-pix_fmt", "yuv420p",
             "-r", str(FPS), *SHOT_COLOUR, str(out)]
    try:
        run_ffmpeg(args, timeout=SHOT_TIMEOUT + SHOT_TIMEOUT_PER_SECOND * needed)
    except RuntimeError as exc:
        if not (shot.clip and shot.clip.path):
            raise
        # A broken/odd clip should not kill the whole video: use a gradient instead.
        log.warning("Clip %s failed to render (%s); using a background instead.", shot.clip.key,
                    str(exc).splitlines()[0])
        shot.clip = None
        _render_shot(shot, out, width, height, seed)


def _shot_print(shot: Shot, width: int, height: int, seed: int) -> str:
    """Everything a rendered shot depends on. A shot finished in an earlier try is reused only if all of
    this is unchanged."""
    if shot.clip and shot.clip.path:
        choose_offset(shot, seed)
    source = shot.clip.key if shot.clip and shot.clip.path else "background"
    return f"{source}|{shot.offset}|{shot.frames}|{width}x{height}|{seed}|{CAMERA_MOVE}|{int(shot.punch)}"


def render_video(*, shots: list[Shot], workdir: Path, narration_wav: Path, total: float,
                 width: int, height: int, ass_path: Path | None, font_file: Path | None,
                 music: Path | None, music_db: float, out_path: Path, fmt: str,
                 on_progress: Callable[[float, str], None] | None = None, seed: int = 0,
                 end_card: Callable[[], Path | None] | None = None, end_card_seconds: float = 0.1,
                 sfx: Path | None = None) -> Path:
    """end_card: called once the shots are rendered; the picture it returns (the thumbnail) becomes the video's
    last frames, covering the captions, so it can be picked as a Short's cover in the YouTube app."""
    shots_dir = workdir / "shots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    progress = on_progress or (lambda p, msg: None)

    done = reused = 0
    total_shots = len(shots)

    def work(item: tuple[int, Shot]) -> None:
        nonlocal done, reused
        idx, shot = item
        pause.wait_if_paused(lambda: progress(0.6 * done / total_shots, "Paused while rendering. Press Resume to carry on."))
        out = shots_dir / f"shot_{idx:04d}.mp4"
        marker = out.with_suffix(".done")  # written only after a complete encode
        fingerprint = _shot_print(shot, width, height, seed + idx)
        try:
            finished = out.stat().st_size > 0 and marker.read_text(encoding="utf-8") == fingerprint
        except OSError:
            finished = False
        if finished:  # rendered in an earlier try that stopped before the end
            reused += 1
        else:
            marker.unlink(missing_ok=True)
            _render_shot(shot, out, width, height, seed + idx)
            marker.write_text(fingerprint, encoding="utf-8")
        done += 1
        progress(0.6 * done / total_shots, f"Rendering shots {done}/{total_shots}")

    log.info("Rendering %d shots at %dx%d", total_shots, width, height)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(work, enumerate(shots)))
    if reused:
        log.info("Reused %d of %d shots already rendered in an earlier try", reused, total_shots)

    (workdir / "shots.txt").write_text(
        "".join(f"file 'shots/shot_{i:04d}.mp4'\n" for i in range(total_shots)), encoding="utf-8")

    # -reinit_filter 0: never restart the filters when a shot's settings differ from the others (a restart
    # throws away the ~3 s of voice the levelling filter is holding).
    args = ["-reinit_filter", "0", "-f", "concat", "-safe", "0", "-i", "shots.txt", "-i", narration_wav.name]
    next_input = 2
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
        next_input += 1
    sfx_input = None
    if sfx and Path(sfx).exists():  # animated videos: whooshes and pops timed to the drawing
        args += ["-i", str(sfx)]
        sfx_input, next_input = next_input, next_input + 1

    if ass_path and font_file:
        fonts_dir = workdir / "fonts"
        fonts_dir.mkdir(exist_ok=True)
        shutil.copy2(font_file, fonts_dir / font_file.name)
        base = f"[0:v]subtitles={ass_path.name}:fontsdir=fonts"
    elif ass_path:
        base = f"[0:v]subtitles={ass_path.name}"
    else:
        base = "[0:v]null"
    card = None
    if end_card:
        try:
            card = end_card()
        except Exception as exc:  # the cover frame is a bonus: never let it fail the video
            log.warning("Couldn't add the thumbnail as the last frame: %s", exc)
    extra = 0.0
    if card and Path(card).exists():
        extra = max(1, round(end_card_seconds * FPS)) / FPS
        args += ["-loop", "1", "-framerate", str(FPS), "-i", str(card)]
        vchain = (f"{base},tpad=stop_mode=clone:stop_duration={extra:.3f}[main];"
                  f"[{next_input}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                  f"crop={width}:{height},setsar=1[card];"
                  f"[main][card]overlay=enable='gte(t,{total:.3f})',format=yuv420p[v]")
    else:
        vchain = f"{base}[v]"

    fade = 0.4 if fmt == "short" else 1.6
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    fx = (f"[{sfx_input}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=-9dB[fx];"
          if sfx_input is not None else "")
    if music:
        achain = (
            f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,{VOICE_POLISH},asplit=2[voice][key];"
            f"[2:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={music_db}dB,"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={max(0.0, total - fade):.2f}:d={fade}[bed];"
            "[bed][key]sidechaincompress=threshold=0.05:ratio=4:attack=25:release=450[duck];" + fx +
            (f"[voice][duck][fx]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,{loud}[a]" if fx else
             f"[voice][duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,{loud}[a]")
        )
    elif fx:
        achain = (f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,{VOICE_POLISH}[voice];" + fx +
                  f"[voice][fx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,{loud}[a]")
    else:
        achain = f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,{VOICE_POLISH},{loud}[a]"

    gop = FPS // 2
    args += [
        "-filter_complex", f"{vchain};{achain}",
        "-map", "[v]", "-map", "[a]",
        # Long videos a bit more compressed (~40% smaller files); YouTube re-encodes everything anyway.
        # veryfast: about twice as fast as medium (measured 20 Nov 2026) at a similar size; YouTube re-encodes anyway
        *video_codec(20 if fmt == "short" else 23, FINAL_PRESET), "-profile:v", "high",
        "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(gop), "-bf", "2",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", f"{total + extra:.3f}", "-movflags", "+faststart",
        str(out_path),
    ]
    pause.wait_if_paused(lambda: progress(0.6, "Paused before the final encode. Press Resume to carry on."))
    log.info("Final encode with captions and audio mix")
    for attempt in (1, 2):
        run_ffmpeg(args, cwd=workdir, total_seconds=total, stall_seconds=FINAL_STALL_SECONDS,
                   on_progress=lambda p: progress(0.6 + 0.4 * p, "Encoding final video"))
        missing = total - audio_seconds(out_path)  # never upload a video whose voice lost a piece
        if missing <= VOICE_TOLERANCE:
            return out_path
        if attempt == 1:
            log.warning("The finished video is missing %.1f s of its voice; encoding it again", missing)
    raise RuntimeError(f"The finished video is missing {missing:.1f} s of its voice, so it wasn't uploaded. "
                       "The next try makes it again.")


def grab_frame(video: Path, at: float, out: Path, width: int, height: int) -> Path | None:
    try:
        run_ffmpeg(["-ss", f"{max(0.0, at):.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
                    "-q:v", "2", str(out)])
        return out if out.exists() else None
    except RuntimeError:
        return None
