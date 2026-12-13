"""AI visual check: look at one frame of every shot (cropped as the viewer will see it), ask the AI
whether it fits the narration, and replace shots that don't (a swimming pool for a submarine, the Moon
for Venus, logos or talking heads). Also picks the best thumbnail frame."""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from .media import ShotRequest, StockFootage
from .render import FPS, Shot, choose_offset, photo_layout, uses_band
from .utils import log, run_ffmpeg

BATCH = 35  # at most this many frames per AI request; a long video's requests run in parallel (see _judge)
LEND_MAX = 2  # a well-fitting clip fills at most this many other shots too (7 Dec 2026: one clip filled 19 of 23)
# A shot is "too dark to see" when its frame averages under 16 of 255 and under 5% of it is brighter than 60:
# starfields, night launches shown as a speck, the Moon on black, all-black clips. Measured 25 Nov 2026 on finished
# videos: those shots were 2-12, normal dim shots 22 and up. Checked without the AI, so it works when it's busy.
DARK_MEAN, DARK_SHARE = 16, 0.05


def too_dark(jpeg: bytes) -> bool:
    try:
        im = Image.open(io.BytesIO(jpeg)).convert("L")
    except Exception:
        return False
    hist = im.histogram()
    n = sum(hist) or 1
    mean = sum(v * c for v, c in enumerate(hist)) / n
    return mean < DARK_MEAN and sum(hist[60:]) / n < DARK_SHARE


def _frame(shot: Shot, index: int, seed: int, workdir: Path, width: int, height: int) -> bytes | None:
    """One small JPEG from the middle of the part of the clip this shot will show."""
    if not (shot.clip and shot.clip.path):
        return None
    needed = shot.frames / FPS
    duration = shot.clip.duration or 0
    at = choose_offset(shot, seed + index) + needed / 2
    if duration and at > duration - 0.2:  # short clips loop; stay inside the first pass
        at = max(0.0, duration / 2)
    # Big enough for the AI to see blur and soft focus; Gemini charges the same up to 768 px on each side.
    small = (360, 640) if height > width else (640, 360)
    out = workdir / "check" / f"shot_{index:04d}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    if shot.clip.kind == "image":  # a photo, laid out as it will be shown
        args = ["-i", str(shot.clip.path), "-frames:v", "1",
                "-vf", f"{photo_layout(shot.clip, width, height, moving=False)},scale={small[0]}:{small[1]}",
                "-q:v", "4", str(out)]
    else:
        layout = (photo_layout(shot.clip, width, height, moving=False) if uses_band(shot.clip, width, height)
                  else f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}")
        args = (["-rw_timeout", "30000000"] if str(shot.clip.path).startswith("http") else []) + [
            "-ss", f"{at:.2f}", "-i", str(shot.clip.path), "-frames:v", "1",
            "-vf", f"{layout},scale={small[0]}:{small[1]}",
            "-q:v", "4", str(out)]
    try:
        run_ffmpeg(args)
        return out.read_bytes() if out.exists() else None
    except RuntimeError:
        return None


def _frames(shots: list[Shot], indices: list[int], seed: int, workdir: Path, width: int, height: int) -> dict:
    with ThreadPoolExecutor(max_workers=4) as pool:
        data = pool.map(lambda i: _frame(shots[i], i, seed, workdir, width, height), indices)
    return {i: d for i, d in zip(indices, data) if d}


def _judge(writer, title: str, topic: str, fmt: str, shots: list[Shot], lines: list[str], frames: dict):
    verdicts: dict[int, tuple[str, str]] = {}
    best = None
    order = sorted(frames)
    # Equal-sized batches, judged at the same time: a 90-shot long video is 3 requests of 30 in parallel instead of
    # 70 + 20 one after the other, and smaller requests come back faster.
    parts = max(1, -(-len(order) // BATCH))
    size = -(-len(order) // parts) if order else 0
    batches = [order[k:k + size] for k in range(0, len(order), size)] if size else []

    def judge(batch):
        return writer.judge_frames(title, topic, fmt, [(i, lines[shots[i].scene], frames[i]) for i in batch])

    with ThreadPoolExecutor(max_workers=min(3, len(batches) or 1)) as pool:
        results = list(pool.map(judge, batches))
    for result in results:
        for v in result.frames:
            if v.index in frames:
                verdicts[v.index] = (v.fit, v.reason)
        if best is None and result.best_thumbnail in frames:
            best = result.best_thumbnail
    return verdicts, best


def check_and_fix(*, shots: list[Shot], requests: list[ShotRequest], stock: StockFootage, writer, title: str,
                  topic: str, fmt: str, scene_lines: list[str], context: str, orientation: str, min_side: int,
                  seed: int, workdir: Path, width: int, height: int, on_frames=None) -> dict:
    lines = [" ".join(t.split())[:160] for t in scene_lines]
    indices = [i for i, s in enumerate(shots) if s.clip and s.clip.path]
    frames = _frames(shots, indices, seed, workdir, width, height)
    if not frames:
        return {"checked": 0}
    if on_frames:  # the making-of shows these while the AI looks at them
        try:
            on_frames(sorted(frames))
        except Exception:
            pass
    verdicts, best = _judge(writer, title, topic, fmt, shots, lines, frames)
    for i, data in frames.items():  # whatever the AI said, a shot nobody can see is replaced
        if too_dark(data):
            verdicts[i] = ("bad", "too dark to see anything")
    # "close": the right kind of thing but not the one named (another launcher for Pinaka). It's swapped for
    # something better when there is one, and kept as a stand-in when there isn't.
    bad = [i for i, (fit, _) in verdicts.items() if fit in ("bad", "close")]
    for i in bad:
        log.info("AI check rejected shot %d (%s): %s", i, shots[i].clip.key, verdicts[i][1])
        try:  # keep the rejected frame for the making-of (the replacement's frame takes its name)
            (workdir / "check" / f"shot_{i:04d}.jpg").replace(workdir / "check" / f"shot_{i:04d}_rejected.jpg")
        except OSError:
            pass
    log.info("AI visual check: %d shots looked at; %d good, %d ok, %d close, %d to replace", len(verdicts),
             sum(1 for f, _ in verdicts.values() if f == "good"),
             sum(1 for f, _ in verdicts.values() if f == "ok"),
             sum(1 for f, _ in verdicts.values() if f == "close"), len(bad))
    fixed = still_bad = stand_ins = 0
    kept: list[int] = []
    donors_used: dict[int, int] = {}
    blank: list[int] = []
    if bad:
        rejected = {shots[i].clip.key for i in bad}
        in_use = {s.clip.key for s in shots if s.clip} - rejected
        redo = [ShotRequest(shots[i].queries, shots[i].frames / FPS, fallback=shots[i].fallback,
                        exact=requests[i].exact if i < len(requests) else "") for i in bad]
        stock.fill(redo, orientation, min_side, seed + 7, context=context, exclude=in_use, reject=rejected,
                   subject_from=requests)
        first = {i: (shots[i].clip, shots[i].offset) for i in bad}  # a "close" one comes back if nothing beats it
        for i, req in zip(bad, redo):
            shots[i].clip, shots[i].offset = req.clip, None
        # Check the replacements once.
        new = [i for i in bad if shots[i].clip and shots[i].clip.path]
        frames2 = _frames(shots, new, seed, workdir, width, height)
        verdicts2, _ = _judge(writer, title, topic, fmt, shots, lines, frames2) if frames2 else ({}, None)
        for i, data in frames2.items():
            if too_dark(data):
                verdicts2[i] = ("bad", "too dark to see anything")
        log.info("AI re-check of %d replacements: %d good, %d ok, %d close, %d still wrong", len(verdicts2),
                 sum(1 for f, _ in verdicts2.values() if f == "good"),
                 sum(1 for f, _ in verdicts2.values() if f == "ok"),
                 sum(1 for f, _ in verdicts2.values() if f == "close"),
                 sum(1 for f, _ in verdicts2.values() if f == "bad"))
        # on-topic shots to lend: the ones the AI called good, first time or after a swap
        good_pool = [i for i, (fit, _) in verdicts.items() if fit == "good" and i not in bad]
        good_pool += [i for i, (fit, _) in verdicts2.items() if fit == "good" and shots[i].clip]
        lent: dict[int, int] = {}
        for i in bad:
            fit = verdicts2.get(i, ("bad", ""))[0] if shots[i].clip else "bad"
            if fit in ("good", "ok"):
                fixed += 1
                continue
            # Another part of a nearby shot's clip that the AI liked (the same scene first, then the least-lent
            # one), at most LEND_MAX times each, so one clip isn't shown over and over.
            donors = sorted((d for d in good_pool if lent.get(d, 0) < LEND_MAX),
                            key=lambda d: (shots[d].scene != shots[i].scene, lent.get(d, 0), abs(d - i)))
            if donors:
                lent[donors[0]] = lent.get(donors[0], 0) + 1
                shots[i].clip, shots[i].offset = shots[donors[0]].clip, None
                donors_used[i] = donors[0]
                fixed += 1
            elif fit == "close":  # nothing better: the new clip is the right kind of thing
                stand_ins += 1
            elif verdicts[i][0] == "close":  # nothing better: the first pick was the right kind of thing
                shots[i].clip, shots[i].offset = first[i]
                kept.append(i)
                stand_ins += 1
            else:
                shots[i].clip, shots[i].offset = None, None  # a plain background beats misleading footage
                blank.append(i)
                still_bad += 1
        if stand_ins:
            log.info("AI check: %d shot(s) keep a stand-in of the same kind (no exact match found)", stand_ins)
    total = len(verdicts)
    # a stand-in counts half: fine for most viewers, but people who know the subject notice
    return {"checked": total, "rejected": len(bad), "fixed": fixed, "still_bad": still_bad, "stand_ins": stand_ins,
            "visual_ok": round((total - still_bad - 0.5 * stand_ins) / total, 2) if total else 0.0,
            "best_thumbnail": best if best is not None and best not in bad else None,
            # for the making-of: which shots were swapped, why, and what fills them now
            "swapped": [i for i in bad if i not in kept], "reasons": {i: verdicts[i][1] for i in bad},
            "donors": donors_used, "blank": blank}


def replace_dark(*, shots: list[Shot], requests: list[ShotRequest], stock: StockFootage, context: str,
                 orientation: str, min_side: int, seed: int, workdir: Path, width: int, height: int) -> int:
    """Without the AI (busy or out of quota): at least swap out shots too dark to see. Each gets new footage if
    the replacement can be seen, else another part of the nearest visible shot's clip, else a plain background.
    Returns how many shots were swapped."""
    indices = [i for i, s in enumerate(shots) if s.clip and s.clip.path]
    frames = _frames(shots, indices, seed, workdir, width, height)
    dark = [i for i, data in frames.items() if too_dark(data)]
    if not dark:
        return 0
    log.info("%d shots are too dark to see; replacing them: %s", len(dark), ", ".join(map(str, dark)))
    rejected = {shots[i].clip.key for i in dark}
    in_use = {s.clip.key for s in shots if s.clip} - rejected
    redo = [ShotRequest(shots[i].queries, shots[i].frames / FPS, fallback=shots[i].fallback,
                        exact=requests[i].exact if i < len(requests) else "") for i in dark]
    stock.fill(redo, orientation, min_side, seed + 11, context=context, exclude=in_use, reject=rejected,
               subject_from=requests)
    for i, req in zip(dark, redo):
        shots[i].clip, shots[i].offset = req.clip, None
    new = [i for i in dark if shots[i].clip and shots[i].clip.path]
    frames2 = _frames(shots, new, seed, workdir, width, height)
    visible = [i for i in indices if i not in dark]
    for i in dark:
        if i in frames2 and not too_dark(frames2[i]):
            continue
        donors = sorted(visible, key=lambda d: (shots[d].scene != shots[i].scene, abs(d - i)))
        shots[i].clip, shots[i].offset = (shots[donors[0]].clip, None) if donors else (None, None)
    return len(dark)
