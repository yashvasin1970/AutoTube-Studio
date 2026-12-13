"""Blender as an optional second engine for animated Shorts: the same story, drawn as lit 3D scenes.

AutoTube has two ways to draw an animated Short. Both take the same per-scene spec the script writer already
produces (anim_spec.py: setting, action, mood, props, callout, others), so nothing upstream changes:

  - "2d" (default): animate.py draws each scene in Python. Free, fast, no extra install.
  - "blender": blender_scene.py builds each scene in 3D inside Blender (free, blender.org) and renders it. Slower
    and needs Blender installed, but gives depth, lighting and a moving camera.

Choose it per video (`main.py make --engine blender`), per content pillar (`animation_engine:` on the pillar) or
for all Shorts (`formats.short.animation_engine` in config.yaml). Settings live under `blender:` in config.yaml.
Whenever Blender is missing or a scene fails to render, that scene is drawn by the 2D engine instead (unless
blender.fallback_to_2d is false), so a video is never lost to the 3D engine.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .utils import ROOT, find_tool, log

FPS = 30
SCENE_SCRIPT = Path(__file__).with_name("blender_scene.py")
ENGINES = ("2d", "blender")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


# speed presets: what `blender.speed` sets unless the setting is given on its own
PRESETS = {
    "draft":    {"render_engine": "workbench", "samples": 4, "scale": 0.5, "on_twos": True},   # a quick look
    "balanced": {"render_engine": "eevee", "samples": 16, "scale": 1.0, "on_twos": False},  # the default
    "best":     {"render_engine": "eevee", "samples": 48, "scale": 1.0, "on_twos": False},
}


def settings(cfg: dict | None) -> dict:
    b = dict((cfg or {}).get("blender") or {})
    preset = PRESETS.get(str(b.get("speed") or "balanced").lower(), PRESETS["balanced"])

    def get(key):
        v = b.get(key)
        return preset[key] if v is None or v == "" else v

    return {
        "path": str(b.get("path") or "").strip().strip('"'),
        "speed": str(b.get("speed") or "balanced").lower(),
        "render_engine": str(get("render_engine")).lower(),
        "samples": int(get("samples")),
        "scale": max(0.25, min(1.0, float(get("scale")))),
        "on_twos": bool(get("on_twos")),
        "gpu": bool(b.get("gpu", True)),
        "parallel": max(1, int(b.get("parallel") or 1)),
        "timeout_per_scene": int(b.get("timeout_per_scene") or 900),
        "fallback_to_2d": bool(b.get("fallback_to_2d", True)),
        "cache": bool(b.get("cache", True)),
        "cache_days": int(b.get("cache_days") or 14),
        "thumbnail": bool(b.get("thumbnail", True)),
        "thumbnail_samples": int(b.get("thumbnail_samples") or 64),
    }


def _cache_dir() -> Path:
    from .utils import data_home

    return data_home() / "cache" / "blender"


def cache_key(spec: dict, w: int, h: int) -> str:
    """Same scene, length, size and settings, drawn by the same version of blender_scene.py: the same video."""
    import hashlib

    body = {k: v for k, v in spec.items() if k not in ("out_dir", "font")}
    body.update(out_w=w, out_h=h, script=hashlib.sha1(SCENE_SCRIPT.read_bytes()).hexdigest())
    return hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]


def prune_cache(days: int = 14) -> int:
    """Delete cached 3D scenes not used for `days` days. Returns how many were removed."""
    d, removed = _cache_dir(), 0
    if not d.is_dir():
        return 0
    cutoff = time.time() - days * 86400
    for f in d.glob("*.mp4"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def find_blender(cfg: dict | None = None) -> str | None:
    """blender.path in config.yaml > BLENDER_PATH > PATH > the usual install folders (newest version first)."""
    s = settings(cfg)
    for c in (s["path"], os.environ.get("BLENDER_PATH", "").strip().strip('"')):
        if c:
            p = Path(c)
            if p.is_dir():
                p = p / ("blender.exe" if os.name == "nt" else "blender")
            if p.is_file():
                return str(p)
            log.warning("Blender not found at %s", c)
    found = shutil.which("blender")
    if found:
        return found
    patterns = []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            if base:
                patterns += [os.path.join(base, "Blender Foundation", "Blender*", "blender.exe"),
                             os.path.join(base, "Programs", "Blender Foundation", "Blender*", "blender.exe")]
        patterns.append(r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe")
    else:
        patterns += ["/Applications/Blender.app/Contents/MacOS/Blender", "/snap/bin/blender",
                     "/opt/blender*/blender", os.path.expanduser("~/blender*/blender")]
    hits: list[str] = []
    for pat in patterns:
        hits += glob.glob(pat)

    def version(path: str) -> tuple:
        digits = [int(x) for x in "".join(ch if ch.isdigit() else " " for ch in Path(path).parent.name).split()]
        return tuple(digits)

    hits = sorted((h for h in hits if Path(h).is_file()), key=version, reverse=True)
    return hits[0] if hits else None


def available(cfg: dict | None = None) -> tuple[bool, str]:
    exe = find_blender(cfg)
    if not exe:
        return False, ("Blender isn't installed (or blender.path in config.yaml doesn't point at it). "
                       "Get it free from blender.org.")
    return True, exe


def version(cfg: dict | None = None) -> str | None:
    """The installed Blender's version ("Blender 5.3.1"), or None when it isn't found or doesn't answer."""
    exe = find_blender(cfg)
    if not exe:
        return None
    if Path(exe).stem.lower().startswith("python"):  # the bpy module in a Python (tests, servers)
        cmd = [exe, "-c", "import bpy; print('Blender', bpy.app.version_string)"]
    else:
        cmd = [exe, "--version"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                             creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    line = next((ln.strip() for ln in out.splitlines() if ln.strip().startswith("Blender ")), "")
    return line or None


def choose_engine(cfg: dict, pillar: dict | None = None, wanted: str | None = None) -> str:
    """Chosen on the command line > the pillar's animation_engine > formats.short.animation_engine > "2d"."""
    for v in (wanted, (pillar or {}).get("animation_engine"),
              ((cfg.get("formats") or {}).get("short") or {}).get("animation_engine")):
        if v:
            v = str(v).lower().strip()
            if v in ("3d",):
                v = "blender"
            if v in ENGINES:
                return v
            log.warning("Unknown animation engine %r; using the 2D engine", v)
    return "2d"


def _command(exe: str, spec_path: Path) -> list[str]:
    # A Python with the `bpy` module (pip install bpy) also works as blender.path: handy for tests and servers.
    if "python" in Path(exe).name.lower():
        return [exe, str(SCENE_SCRIPT), "--", str(spec_path)]
    return [exe, "-b", "--factory-startup", "-noaudio", "-P", str(SCENE_SCRIPT), "--", str(spec_path)]


def _font() -> str | None:
    for name in ("Anton-Regular.ttf", "Poppins-ExtraBold.ttf"):
        p = ROOT / "assets" / "fonts" / name
        if p.exists():
            return str(p)
    return None


def render_scene(exe: str, scene: dict, frames: int, out: Path, w: int, h: int, seed: int, index: int,
                 s: dict) -> Path:
    """One scene: Blender renders PNG frames, FFmpeg turns them into an mp4 of exactly `frames` frames at w x h."""
    work = out.parent / f"blender_{index:03d}"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    frames_dir = work / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    rw, rh = max(2, int(w * s["scale"]) // 2 * 2), max(2, int(h * s["scale"]) // 2 * 2)
    step = 2 if s["on_twos"] else 1  # "on twos": every other frame is rendered and shown twice (cartoon style)
    fade = int(scene.get("_fade") or 0)
    spec = {"scene": {k: v for k, v in scene.items() if not k.startswith("_")}, "frames": frames, "fps": FPS,
            "width": rw, "height": rh, "seed": seed, "index": index, "out_dir": str(frames_dir),
            "engine": s["render_engine"], "samples": s["samples"], "font": _font(), "frame_step": step,
            "gpu": s["gpu"], "fade": fade}
    key = cache_key(spec, w, h) if s["cache"] else ""
    cached = _cache_dir() / f"{key}.mp4" if key else None
    if cached and cached.is_file():
        shutil.copyfile(cached, out)
        os.utime(cached)  # recently used: kept by prune_cache
        log.info("Blender scene %d: reused from the cache", index)
        return out
    spec_path = work / "spec.json"
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    t0 = time.time()
    proc = subprocess.run(_command(exe, spec_path), cwd=str(work), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=s["timeout_per_scene"], creationflags=_NO_WINDOW)
    pngs = sorted(frames_dir.glob("frame_*.png"))
    if proc.returncode != 0 or not pngs:
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-8:])
        raise RuntimeError(f"Blender couldn't render scene {index} (exit {proc.returncode}, "
                           f"{len(pngs)} of {frames} frames):\n{tail}")
    expected = (frames + step - 1) // step
    if len(pngs) < expected:
        log.warning("Blender rendered %d of %d frames for scene %d; holding the last one", len(pngs), expected, index)
    for i, png in enumerate(pngs, 1):  # numbered 1, 2, 3... (on twos Blender writes 1, 3, 5...)
        png.rename(frames_dir / f"seq_{i:04d}.png")
    # read at FPS/step, so on twos each rendered frame is held for two video frames
    vf = [f"fps={FPS}", f"scale={w}:{h}:flags=lanczos", "setsar=1",
          f"tpad=stop_mode=clone:stop={max(0, frames - len(pngs) * step)}"]
    if fade:
        vf.append(f"fade=t=in:st=0:n={fade}:color=0x08080e")
    cmd = [find_tool("ffmpeg"), "-v", "error", "-y", "-framerate", f"{FPS}/{step}", "-start_number", "1",
           "-i", str(frames_dir / "seq_%04d.png"), "-vf", ",".join(vf), "-frames:v", str(frames),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-r", str(FPS), str(out)]
    enc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if enc.returncode != 0 or not out.exists():
        raise RuntimeError(f"FFmpeg couldn't encode Blender scene {index}: {enc.stderr.strip()[-300:]}")
    shutil.rmtree(frames_dir, ignore_errors=True)  # PNG frames are large: keep only the mp4 (and the spec)
    if cached:
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out, cached)
        except OSError as exc:
            log.debug("Couldn't cache Blender scene %d: %s", index, exc)
    log.info("Blender scene %d: %d frames in %.0f s", index, frames, time.time() - t0)
    return out


def render_still(scene: dict, frames: int, out: Path, w: int, h: int, seed: int, index: int,
                 cfg: dict | None = None, at: float = 0.7) -> Path:
    """The thumbnail's picture: one frame of a 3D scene (`at` = how far into the scene, after the icons have popped
    in), rendered at full size with more samples than the video, without the callout (the cover has its own text).
    The flat draft look is never used for it: Cycles then, which works on any PC. Raises when Blender can't."""
    s = settings(cfg)
    ok, exe = available(cfg)
    if not ok:
        raise RuntimeError(exe)
    engine = "cycles" if s["render_engine"] == "workbench" else s["render_engine"]
    work = out.parent / f"blender_still_{index:03d}"
    shutil.rmtree(work, ignore_errors=True)
    frames_dir = work / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    frame = max(1, min(frames, round(frames * at)))
    spec = {"scene": {k: v for k, v in scene.items() if not k.startswith("_")}, "frames": frames, "fps": FPS,
            "width": w // 2 * 2, "height": h // 2 * 2, "seed": seed, "index": index, "out_dir": str(frames_dir),
            "engine": engine, "samples": max(s["samples"], s["thumbnail_samples"]), "font": _font(),
            "frame_step": 1, "gpu": s["gpu"], "fade": 0, "still": frame, "no_callout": True}
    spec_path = work / "spec.json"
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    t0 = time.time()
    proc = subprocess.run(_command(exe, spec_path), cwd=str(work), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=s["timeout_per_scene"], creationflags=_NO_WINDOW)
    pngs = sorted(frames_dir.glob("frame_*.png"))
    if proc.returncode != 0 or not pngs:
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-6:])
        raise RuntimeError(f"Blender couldn't render the thumbnail (exit {proc.returncode}):\n{tail}")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pngs[-1]), out)
    shutil.rmtree(work, ignore_errors=True)
    log.info("Blender thumbnail: scene %d, frame %d of %d, %s %d samples, in %.0f s", index, frame, frames,
             engine, spec["samples"], time.time() - t0)
    return out


def render_scenes(scenes: list[dict], spans: list[tuple[float, float]], workdir: Path, w: int, h: int, seed: int,
                  cfg: dict | None = None, on_progress=None) -> tuple[list[Path], dict]:
    """Every scene as an mp4, like animate.render_scenes, plus a report:
    {"engine": "blender" | "2d", "blender": n scenes rendered in 3D, "fallback": n drawn in 2D, "reason": str}.
    Raises only when Blender fails and blender.fallback_to_2d is false."""
    s = settings(cfg)
    out_dir = workdir / "anim"
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, sc in enumerate(scenes):  # a quick fade in from dark whenever the story moves to a new place
        sc["_fade"] = 4 if i and (sc.get("setting") or "void") != (scenes[i - 1].get("setting") or "void") else 0
    ok, exe = available(cfg)
    if not ok:
        if not s["fallback_to_2d"]:
            raise RuntimeError(exe)
        log.warning("%s Drawing this video with the 2D engine instead.", exe)
        from . import animate
        return (animate.render_scenes(scenes, spans, workdir, w, h, seed, on_progress=on_progress),
                {"engine": "2d", "blender": 0, "fallback": len(scenes), "reason": exe})

    log.info("Rendering %d scenes in 3D with %s (%s speed: %s, %d samples, %d%% size%s)", len(scenes), exe,
             s["speed"], s["render_engine"], s["samples"], round(s["scale"] * 100),
             ", on twos" if s["on_twos"] else "")
    done, report = [0], {"engine": "blender", "blender": 0, "fallback": 0, "reason": ""}
    bg_cache: dict = {}

    def one(i: int) -> Path:
        a, b = spans[i]
        frames = max(1, round(b * FPS) - round(a * FPS))
        out = out_dir / f"scene_{i:03d}.mp4"
        try:
            path = render_scene(exe, scenes[i], frames, out, w, h, seed, i, s)
            report["blender"] += 1
        except Exception as exc:  # noqa: BLE001 - any failure: draw this one scene in 2D
            if not s["fallback_to_2d"]:
                raise
            log.warning("%s\nDrawing scene %d with the 2D engine instead.", exc, i)
            report["fallback"] += 1
            report["reason"] = str(exc).splitlines()[0]
            from . import animate
            path = animate.render_scene(scenes[i], frames / FPS, out, w, h, seed, i, bg_cache)
        done[0] += 1
        if on_progress:
            on_progress(done[0] / len(scenes), f"Rendering 3D scene {done[0]}/{len(scenes)}")
        return path

    with ThreadPoolExecutor(max_workers=s["parallel"]) as pool:
        paths = list(pool.map(one, range(len(scenes))))
    if report["blender"] == 0:
        report["engine"] = "2d"
    log.info("Rendered %d scenes in 3D, %d drawn in 2D", report["blender"], report["fallback"])
    return paths, report
