"""Animated "what if" videos, drawn in code (no AI images, no cost).

The look follows the viral "what if" animation channels: a flat pitch-black shadow figure with big white oval
eyes ("you"), in simple illustrated 2D settings, with flat icons and big number callouts popping in, and soft
sound effects. The script writer picks, for every scene, a setting, what the figure does, its mood, up to two
icons and an optional callout; this module turns each scene into an mp4 clip at the video's exact size and length,
which the normal renderer then joins with the voice, captions and music.
"""
from __future__ import annotations

import math
import random
import re
import subprocess
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from .utils import ROOT, find_tool, log

FPS = 30
SS = 2  # drawn at twice the size, then scaled down: smooth edges

from .anim_spec import ACTIONS, MOODS, PROPS, SETTINGS  # noqa: F401  (the script writer's vocabulary)

DARK = {"space", "moon", "launch_pad", "mission_control", "void", "city", "underwater", "body"}  # the figure gets a soft backlight there

INK = (13, 13, 19)        # the figure: flat pitch black, no outlines
INK_BACK = (34, 34, 44)   # its far arm and leg, a touch lighter, so the pose reads
WHITE = (250, 250, 246)
ACCENT = (255, 212, 0)    # callouts


def _font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("Anton-Regular.ttf", "Poppins-ExtraBold.ttf"):
        p = ROOT / "assets" / "fonts" / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _gradient(w: int, h: int, stops: list[tuple[float, tuple]]) -> Image.Image:
    """Vertical gradient through (position 0-1, colour) stops."""
    y = np.linspace(0, 1, h)[:, None]
    out = np.zeros((h, 1, 3), dtype=np.float32)
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        m = (y >= p0) & (y <= p1)
        t = np.clip((y - p0) / max(1e-6, p1 - p0), 0, 1)
        for k in range(3):
            out[:, :, k] = np.where(m, c0[k] + (c1[k] - c0[k]) * t, out[:, :, k])
    return Image.fromarray(np.repeat(out, w, axis=1).astype(np.uint8), "RGB")


def _glow(img: Image.Image, cx: float, cy: float, r: float, color, strength: float = 0.6) -> None:
    """A soft radial light blended onto img."""
    w, h = img.size
    x0, y0, x1, y1 = int(max(0, cx - r)), int(max(0, cy - r)), int(min(w, cx + r)), int(min(h, cy + r))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r
    a = (np.clip(1 - d, 0, 1) ** 2 * strength)[..., None]
    region = np.asarray(img.crop((x0, y0, x1, y1)), dtype=np.float32)
    region = region * (1 - a) + np.array(color, dtype=np.float32) * a
    img.paste(Image.fromarray(region.astype(np.uint8)), (x0, y0))


# ------------------------------------------------------------------ backgrounds

def _stars(d: ImageDraw.ImageDraw, rng, w, h, n, y_max=1.0):
    for _ in range(n):
        x, y = rng.uniform(0, w), rng.uniform(0, h * y_max)
        r = rng.choice([1, 1, 1.5, 2, 3]) * w / 1500
        c = int(rng.uniform(150, 255))
        d.ellipse((x - r, y - r, x + r, y + r), fill=(c, c, min(255, c + 20)))


def _skyline(d, rng, w, ground, h_min, h_max, color, windows=None, step=(0.06, 0.13)):
    x = -rng.uniform(0, 0.05) * w
    while x < w:
        bw = rng.uniform(*step) * w
        bh = rng.uniform(h_min, h_max) * ground
        d.rectangle((x, ground - bh, x + bw - 2, ground), fill=color)
        if rng.random() < 0.3:  # antenna
            d.rectangle((x + bw * 0.45, ground - bh - 0.04 * ground, x + bw * 0.5, ground - bh), fill=color)
        if windows:
            ww, gap = bw * 0.12, bw * 0.08
            for wy in np.arange(ground - bh + gap * 2, ground - gap * 2, ww * 1.6):
                for wx in np.arange(x + gap, x + bw - ww - gap, ww + gap):
                    if rng.random() < 0.35:
                        d.rectangle((wx, wy, wx + ww, wy + ww * 0.9), fill=windows)
        x += bw


def background(setting: str, w: int, h: int, seed: int, ground_frac: float, fig_x: float = 0.5) -> Image.Image:
    """One illustrated setting, drawn once per video (same seed = the same place across scenes). In dark places a
    soft light sits behind where the figure stands, so the black figure stays easy to see."""
    img = _background(setting, w, h, seed, ground_frac)
    if setting in DARK:
        _glow(img, fig_x * w, (ground_frac - 0.17) * h, max(w, h) * 0.32, (120, 110, 170), 0.5)
    return img


def _background(setting: str, w: int, h: int, seed: int, ground_frac: float) -> Image.Image:
    rng = random.Random(f"{setting}-{seed}")
    W, H = w * SS, h * SS
    g = ground_frac * H  # where the figure stands
    s = setting if setting in SETTINGS else "void"

    if s in ("space", "moon"):
        img = _gradient(W, H, [(0, (6, 8, 26)), (0.6, (14, 16, 44)), (1, (24, 20, 52))])
        d = ImageDraw.Draw(img)
        _stars(d, rng, W, H, 420 if s == "space" else 260, 0.8 if s == "moon" else 1.0)
        _glow(img, W * 0.25, H * 0.3, W * 0.6, (70, 40, 120), 0.35)
        if s == "space":
            pr = int(W * 0.34)
            px, py = W * 0.78, H * 0.3
            planet = Image.new("RGBA", (pr * 2, pr * 2), (214, 120, 70, 255))
            pd = ImageDraw.Draw(planet)
            for k in range(7):  # bands
                y = (k + 0.5) * pr * 2 / 7
                pd.rectangle((0, y, pr * 2, y + pr * 0.08), fill=(186, 96, 62, 255))
            pd.ellipse((-pr * 0.5, -pr * 0.2, pr * 1.4, pr * 2.2), fill=(0, 0, 0, 0))  # placeholder, replaced below
            planet = Image.new("RGBA", (pr * 2, pr * 2), (214, 120, 70, 255))
            pd = ImageDraw.Draw(planet)
            for k in range(7):
                y = (k + 0.5) * pr * 2 / 7
                pd.rectangle((0, y, pr * 2, y + pr * 0.08), fill=(186, 96, 62, 255))
            shade = Image.new("RGBA", planet.size, (0, 0, 0, 0))
            ImageDraw.Draw(shade).ellipse((pr * 0.55, -pr * 0.35, pr * 2.9, pr * 2.4), fill=(6, 8, 30, 170))
            planet = Image.alpha_composite(planet, shade)
            mask = Image.new("L", planet.size, 0)
            ImageDraw.Draw(mask).ellipse((0, 0, pr * 2 - 1, pr * 2 - 1), fill=255)
            img.paste(planet, (int(px - pr), int(py - pr)), mask)
            d = ImageDraw.Draw(img)
            d.ellipse((px - pr * 1.65, py - pr * 0.2, px + pr * 1.65, py + pr * 0.2), outline=(236, 196, 150),
                      width=int(W * 0.007))
            sr_ = W * 0.05  # a small moon
            d.ellipse((W * 0.18 - sr_, H * 0.55 - sr_, W * 0.18 + sr_, H * 0.55 + sr_), fill=(200, 200, 214))
        else:
            er = W * 0.07
            ex, ey = W * 0.78, H * 0.18
            d.ellipse((ex - er, ey - er, ex + er, ey + er), fill=(60, 130, 220))
            d.ellipse((ex - er * 0.6, ey - er * 0.5, ex + er * 0.2, ey + er * 0.1), fill=(90, 170, 90))
            d.ellipse((ex - er * 0.2, ey + er * 0.2, ex + er * 0.7, ey + er * 0.6), fill=(240, 240, 250))
            _glow(img, ex, ey, er * 2.2, (90, 150, 255), 0.25)
            d = ImageDraw.Draw(img)
            d.polygon([(0, g - H * 0.06), (W * 0.35, g - H * 0.09), (W * 0.7, g - H * 0.05), (W, g - H * 0.08),
                       (W, H), (0, H)], fill=(118, 118, 126))
            d.rectangle((0, g, W, H), fill=(104, 104, 112))
            for _ in range(14):  # craters
                cx, cy = rng.uniform(0, W), rng.uniform(g - H * 0.05, H)
                cr = rng.uniform(0.02, 0.07) * W
                d.ellipse((cx - cr, cy - cr * 0.35, cx + cr, cy + cr * 0.35), fill=(86, 86, 94))
                d.ellipse((cx - cr * 0.8, cy - cr * 0.2, cx + cr * 0.9, cy + cr * 0.3), fill=(96, 96, 104))
        return img.resize((w, h), Image.BOX)

    if s == "underwater":
        img = _gradient(W, H, [(0, (30, 140, 190)), (0.55, (12, 70, 130)), (1, (6, 30, 70))])
        rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rd = ImageDraw.Draw(rays)
        for k in range(5):  # light from the surface
            x = W * (0.1 + k * 0.22 + rng.uniform(-0.05, 0.05))
            rd.polygon([(x, 0), (x + W * 0.08, 0), (x + W * 0.25, g), (x + W * 0.05, g)], fill=(200, 240, 255, 28))
        img = Image.alpha_composite(img.convert("RGBA"), rays).convert("RGB")
        d = ImageDraw.Draw(img)
        d.polygon([(0, g - H * 0.03), (W * 0.3, g - H * 0.05), (W * 0.7, g - H * 0.02), (W, g - H * 0.04), (W, H), (0, H)],
                  fill=(150, 130, 90))
        d.rectangle((0, g, W, H), fill=(128, 110, 76))
        for k in range(6):  # seaweed and rocks
            x = rng.uniform(0, W)
            pts = [(x + math.sin(j * 0.8) * W * 0.02, g - j * H * 0.03) for j in range(int(rng.uniform(5, 11)))]
            d.line(pts, fill=(40, 140, 90), width=int(W * 0.012), joint="curve")
            rx = rng.uniform(0, W)
            d.ellipse((rx - W * 0.06, g - H * 0.03, rx + W * 0.06, g + H * 0.02), fill=(90, 84, 80))
        return img.resize((w, h), Image.BOX)
    if s == "body":
        img = _gradient(W, H, [(0, (110, 14, 40)), (0.6, (70, 8, 30)), (1, (40, 4, 18))])
        d = ImageDraw.Draw(img)
        for k in range(4):  # the walls of a blood vessel
            y = H * (0.1 + k * 0.25)
            d.ellipse((-W * 0.4, y - H * 0.08, W * 1.4, y + H * 0.08), outline=(150, 30, 60), width=int(W * 0.02))
        for _ in range(16):  # red cells
            cx, cy, cr = rng.uniform(0, W), rng.uniform(0, g), rng.uniform(0.03, 0.06) * W
            d.ellipse((cx - cr, cy - cr * 0.6, cx + cr, cy + cr * 0.6), fill=(200, 40, 60))
            d.ellipse((cx - cr * 0.5, cy - cr * 0.25, cx + cr * 0.5, cy + cr * 0.25), fill=(160, 24, 44))
        d.ellipse((W * 0.1, g - H * 0.02, W * 0.9, g + H * 0.04), fill=(60, 6, 24))
        return img.resize((w, h), Image.BOX)

    palettes = {
        "desert": [(0, (240, 150, 90)), (0.5, (255, 200, 130)), (1, (255, 225, 170))],
        "ice": [(0, (120, 180, 230)), (0.6, (200, 230, 250)), (1, (230, 245, 255))],
        "city": [(0, (36, 28, 78)), (0.45, (190, 84, 120)), (0.7, (250, 160, 90)), (1, (250, 190, 110))],
        "park": [(0, (110, 180, 240)), (0.7, (190, 226, 250)), (1, (220, 240, 250))],
        "mountains": [(0, (44, 36, 96)), (0.5, (210, 100, 110)), (0.75, (250, 170, 110)), (1, (255, 205, 140))],
        "sea": [(0, (80, 150, 230)), (0.55, (200, 225, 250)), (1, (220, 235, 250))],
        "ship_deck": [(0, (60, 110, 200)), (0.5, (170, 205, 240)), (1, (225, 235, 245))],
        "airbase": [(0, (50, 90, 170)), (0.5, (240, 150, 100)), (1, (255, 200, 140))],
        "launch_pad": [(0, (10, 14, 40)), (0.6, (40, 30, 80)), (1, (120, 60, 90))],
    }
    if s in palettes:
        img = _gradient(W, H, palettes[s])
        d = ImageDraw.Draw(img)
        if s in ("city", "mountains", "airbase", "desert"):
            sx, sy, sr = W * 0.7, H * (0.42 if s != "airbase" else 0.4), W * 0.13
            _glow(img, sx, sy, sr * 3, (255, 220, 150), 0.45)
            d = ImageDraw.Draw(img)
            d.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(255, 236, 190))
        if s == "launch_pad":
            _stars(d, rng, W, H, 200, 0.6)
        if s in ("park", "sea", "ship_deck"):
            for _ in range(4):  # clouds
                cx, cy, cw = rng.uniform(0, W), rng.uniform(0.08, 0.35) * H, rng.uniform(0.15, 0.3) * W
                for k in range(4):
                    r = cw * rng.uniform(0.18, 0.3)
                    ox = cx + (k - 1.5) * cw * 0.22
                    d.ellipse((ox - r, cy - r * 0.8, ox + r, cy + r * 0.6), fill=(250, 252, 255))
        if s == "desert":
            for k, (col, top) in enumerate([((226, 170, 100), 0.16), ((210, 150, 84), 0.1), ((194, 132, 70), 0.05)]):
                pts = [(0, H)] + [(x, g - H * top + math.sin(x / W * 6 + k * 2) * H * 0.03) for x in
                                  np.linspace(0, W, 24)] + [(W, H)]
                d.polygon(pts, fill=col)
            d.polygon([(W * 0.05, g - H * 0.16), (W * 0.1, g - H * 0.24), (W * 0.22, g - H * 0.24),
                       (W * 0.27, g - H * 0.16)], fill=(186, 120, 80))  # a mesa
        elif s == "ice":
            for k, col in enumerate([(210, 230, 248), (236, 246, 255)]):
                pts, x = [(0, H)], 0.0
                while x <= W:
                    pts.append((x, g - H * rng.uniform(0.05, 0.16) * (1 - k * 0.5)))
                    x += W * rng.uniform(0.1, 0.2)
                pts += [(W, g - H * 0.05), (W, H)]
                d.polygon(pts, fill=col)
            d.rectangle((0, g, W, H), fill=(244, 250, 255))
            for _ in range(8):
                cx = rng.uniform(0, W)
                d.line((cx, g + H * 0.01, cx + W * 0.08, g + H * 0.02), fill=(190, 220, 240), width=SS * 2)
        elif s == "city":
            _skyline(d, rng, W, g - H * 0.02, 0.35, 0.6, (120, 70, 120))
            _skyline(d, rng, W, g, 0.2, 0.45, (60, 34, 84), windows=(255, 210, 120))
            d.rectangle((0, g, W, H), fill=(34, 22, 52))
            d.rectangle((0, g + H * 0.035, W, g + H * 0.04), fill=(250, 200, 120))
            for x in np.arange(W * 0.1, W, W * 0.45):  # street lamps
                d.rectangle((x, g - H * 0.22, x + W * 0.008, g), fill=(30, 20, 46))
                d.ellipse((x - W * 0.02, g - H * 0.235, x + W * 0.028, g - H * 0.215), fill=(255, 220, 150))
        elif s == "park":
            d.ellipse((-W * 0.3, g - H * 0.12, W * 0.8, g + H * 0.25), fill=(120, 190, 110))
            d.ellipse((W * 0.3, g - H * 0.09, W * 1.4, g + H * 0.3), fill=(100, 175, 95))
            d.rectangle((0, g, W, H), fill=(92, 160, 86))
            for x in (W * 0.12, W * 0.82, W * 0.58):
                th = H * rng.uniform(0.16, 0.24)
                d.rectangle((x - W * 0.015, g - th, x + W * 0.015, g), fill=(110, 74, 50))
                for k in range(3):
                    r = W * rng.uniform(0.08, 0.12)
                    d.ellipse((x - r + (k - 1) * r * 0.6, g - th - r * 1.4 + k % 2 * r * 0.3, x + r + (k - 1) * r * 0.6,
                               g - th + r * 0.4), fill=(60 + k * 12, 140 + k * 10, 70))
            d.polygon([(W * 0.4, H), (W * 0.6, H), (W * 0.55, g), (W * 0.45, g)], fill=(214, 196, 150))
        elif s == "mountains":
            for layer, (col, top) in enumerate([((150, 90, 130), 0.25), ((100, 60, 110), 0.35), ((60, 36, 80), 0.5)]):
                pts, x = [(0, H)], 0.0
                while x <= W:
                    pts.append((x, g - H * rng.uniform(top * 0.4, top)))
                    x += W * rng.uniform(0.12, 0.25)
                pts += [(W, g - H * top * 0.5), (W, H)]
                d.polygon(pts, fill=col)
                if layer == 0:
                    for px, py in pts[1:-2]:
                        d.polygon([(px - W * 0.04, py + H * 0.03), (px, py), (px + W * 0.04, py + H * 0.03)],
                                  fill=(250, 240, 245))
            d.rectangle((0, g, W, H), fill=(48, 28, 64))
        elif s in ("sea", "ship_deck"):
            hz = g - H * (0.18 if s == "sea" else 0.25)
            sea = _gradient(W, int(H - hz), [(0, (40, 110, 190)), (1, (10, 50, 110))])
            img.paste(sea, (0, int(hz)))
            d = ImageDraw.Draw(img)
            for _ in range(60):
                y = rng.uniform(hz + H * 0.01, H)
                x = rng.uniform(0, W)
                lw = W * rng.uniform(0.02, 0.07)
                d.rectangle((x, y, x + lw, y + H * 0.003), fill=(120, 180, 230))
            if s == "ship_deck":
                d.polygon([(-W * 0.2, H), (W * 1.2, H), (W * 0.9, g - H * 0.06), (W * 0.1, g - H * 0.06)],
                          fill=(78, 84, 92))
                d.polygon([(W * 0.46, H), (W * 0.54, H), (W * 0.505, g - H * 0.06), (W * 0.495, g - H * 0.06)],
                          fill=(240, 240, 240))
                for k in range(5):
                    y = g - H * 0.04 + k * H * 0.025
                    d.rectangle((W * 0.47, y, W * 0.53, y + H * 0.006), fill=(250, 210, 60))
                d.rectangle((W * 0.78, g - H * 0.32, W * 0.92, g - H * 0.06), fill=(96, 100, 110))  # the island
                d.rectangle((W * 0.82, g - H * 0.4, W * 0.86, g - H * 0.32), fill=(96, 100, 110))
                for k in range(3):
                    d.rectangle((W * 0.8, g - H * (0.28 - k * 0.06), W * 0.9, g - H * (0.26 - k * 0.06)),
                                fill=(170, 210, 240))
        elif s == "airbase":
            d.rectangle((0, g - H * 0.1, W, H), fill=(110, 120, 100))
            d.polygon([(W * 0.3, H), (W * 0.7, H), (W * 0.52, g - H * 0.1), (W * 0.48, g - H * 0.1)], fill=(70, 72, 80))
            for k in range(6):
                t = k / 6
                y0, y1 = g - H * 0.1 + (H - g + H * 0.1) * t ** 1.6, g - H * 0.1 + (H - g + H * 0.1) * (t + 0.08) ** 1.6
                d.rectangle((W * 0.497 - t * W * 0.01, y0, W * 0.503 + t * W * 0.01, y1), fill=(240, 240, 240))
            d.chord((W * 0.02, g - H * 0.28, W * 0.32, g - H * 0.02), 180, 360, fill=(84, 90, 100))
            d.rectangle((W * 0.02, g - H * 0.15, W * 0.32, g - H * 0.1), fill=(84, 90, 100))
            d.rectangle((W * 0.8, g - H * 0.34, W * 0.84, g - H * 0.1), fill=(84, 90, 100))
            d.rectangle((W * 0.77, g - H * 0.38, W * 0.87, g - H * 0.33), fill=(140, 200, 230))
        elif s == "launch_pad":
            d.rectangle((0, g, W, H), fill=(30, 26, 44))
            d.polygon([(0, g), (W, g), (W, g - H * 0.03), (0, g - H * 0.02)], fill=(40, 34, 58))
            tx = W * 0.62
            for side in (0, 1):
                x = tx + side * W * 0.1
                d.rectangle((x, g - H * 0.62, x + W * 0.012, g), fill=(70, 60, 90))
            for k in range(14):
                y = g - H * 0.62 + k * H * 0.044
                d.line((tx, y, tx + W * 0.11, y + H * 0.044), fill=(70, 60, 90), width=int(W * 0.006))
            rx = tx + W * 0.2
            _glow(img, rx + W * 0.04, g - H * 0.25, W * 0.4, (255, 140, 80), 0.3)
            d = ImageDraw.Draw(img)
            d.rectangle((rx, g - H * 0.5, rx + W * 0.08, g - H * 0.04), fill=(235, 235, 240))
            d.polygon([(rx, g - H * 0.5), (rx + W * 0.08, g - H * 0.5), (rx + W * 0.04, g - H * 0.58)], fill=(220, 70, 60))
            d.rectangle((rx, g - H * 0.3, rx + W * 0.08, g - H * 0.28), fill=(255, 150, 50))
        return img.resize((w, h), Image.BOX)

    # indoor settings and the plain stage
    walls = {"classroom": ((236, 226, 196), (210, 196, 160)), "room": ((236, 190, 140), (196, 140, 100)), "office": ((190, 205, 220), (120, 130, 150)),
             "lab": ((200, 232, 230), (150, 190, 200)), "hospital": ((214, 236, 226), (170, 200, 190)),
             "mission_control": ((24, 30, 52), (16, 20, 36)), "void": ((60, 40, 100), (20, 14, 40))}
    top, low = walls.get(s, walls["void"])
    img = _gradient(W, H, [(0, top), (1, low)])
    d = ImageDraw.Draw(img)
    if s == "void":
        img = _gradient(W, H, [(0, (26, 18, 50)), (1, (10, 8, 22))])
        _glow(img, W * 0.5, g - H * 0.25, W * 0.9, (110, 70, 170), 0.55)
        d = ImageDraw.Draw(img)
        d.ellipse((W * 0.15, g - H * 0.02, W * 0.85, g + H * 0.03), fill=(40, 28, 70))
        return img.resize((w, h), Image.BOX)
    floor = {"classroom": (170, 120, 80), "room": (150, 96, 62), "office": (90, 96, 110), "lab": (120, 150, 160), "hospital": (160, 180, 175),
             "mission_control": (12, 14, 26)}[s]
    d.rectangle((0, g - H * 0.02, W, H), fill=floor)
    d.rectangle((0, g - H * 0.025, W, g - H * 0.015), fill=_lerp(floor, (0, 0, 0), 0.3))
    if s == "classroom":
        d.rectangle((W * 0.08, H * 0.1, W * 0.92, H * 0.34), fill=(120, 84, 50))
        d.rectangle((W * 0.1, H * 0.115, W * 0.9, H * 0.325), fill=(40, 84, 60))
        f = _font(int(W * 0.06))
        d.text((W * 0.18, H * 0.16), "E = mc²", fill=(235, 240, 230), font=f)
        d.text((W * 0.55, H * 0.23), "a² + b² = c²", fill=(235, 240, 230), font=_font(int(W * 0.04)))
        d.line((W * 0.2, H * 0.28, W * 0.45, H * 0.28), fill=(235, 240, 230), width=SS * 3)
        for x in (W * 0.05, W * 0.62):
            d.rectangle((x, g - H * 0.09, x + W * 0.32, g - H * 0.075), fill=(150, 100, 60))
            d.rectangle((x + W * 0.02, g - H * 0.075, x + W * 0.035, g), fill=(110, 74, 46))
            d.rectangle((x + W * 0.285, g - H * 0.075, x + W * 0.3, g), fill=(110, 74, 46))
    elif s == "room":
        for k in range(8):
            d.line((0, g + k * H * 0.02, W, g + k * H * 0.02), fill=_lerp(floor, (0, 0, 0), 0.15), width=SS * 2)
        wx0, wy0, wx1, wy1 = W * 0.08, H * 0.12, W * 0.42, H * 0.36
        win = _gradient(int(wx1 - wx0), int(wy1 - wy0), [(0, (30, 40, 90)), (1, (240, 150, 110))])
        img.paste(win, (int(wx0), int(wy0)))
        d = ImageDraw.Draw(img)
        d.rectangle((wx0, wy0, wx1, wy1), outline=(250, 240, 230), width=int(W * 0.012))
        d.line(((wx0 + wx1) / 2, wy0, (wx0 + wx1) / 2, wy1), fill=(250, 240, 230), width=int(W * 0.008))
        d.rectangle((W * 0.6, H * 0.16, W * 0.85, H * 0.3), fill=(110, 80, 60))
        d.rectangle((W * 0.62, H * 0.17, W * 0.83, H * 0.29), fill=(90, 150, 170))
        d.rounded_rectangle((W * 0.55, g - H * 0.14, W * 1.05, g), radius=W * 0.04, fill=(170, 70, 70))
        d.rounded_rectangle((W * 0.55, g - H * 0.2, W * 1.05, g - H * 0.1), radius=W * 0.04, fill=(190, 84, 84))
        d.polygon([(W * 0.08, g), (W * 0.16, g), (W * 0.15, g - H * 0.06), (W * 0.09, g - H * 0.06)], fill=(200, 110, 70))
        for k in range(5):
            a = -math.pi / 2 + (k - 2) * 0.45
            d.ellipse((W * 0.12 + math.cos(a) * W * 0.06 - W * 0.03, g - H * 0.07 + math.sin(a) * H * 0.05 - H * 0.02,
                       W * 0.12 + math.cos(a) * W * 0.06 + W * 0.03, g - H * 0.07 + math.sin(a) * H * 0.05 + H * 0.02),
                      fill=(70, 150, 80))
    elif s == "office":
        for k in range(9):
            y = H * 0.1 + k * H * 0.025
            d.rectangle((W * 0.08, y, W * 0.48, y + H * 0.016), fill=(220, 230, 240))
        d.rectangle((W * 0.55, g - H * 0.12, W * 1.0, g - H * 0.1), fill=(120, 84, 60))
        d.rectangle((W * 0.6, g - H * 0.1, W * 0.62, g), fill=(90, 64, 50))
        d.rectangle((W * 0.95, g - H * 0.1, W * 0.97, g), fill=(90, 64, 50))
        d.rectangle((W * 0.65, g - H * 0.25, W * 0.9, g - H * 0.13), fill=(30, 34, 44))
        d.rectangle((W * 0.67, g - H * 0.235, W * 0.88, g - H * 0.145), fill=(70, 140, 220))
        d.rectangle((W * 0.76, g - H * 0.13, W * 0.79, g - H * 0.12), fill=(30, 34, 44))
        for k in range(3):
            d.rectangle((W * 0.58, H * (0.42 + k * 0.07), W * 0.95, H * (0.425 + k * 0.07)), fill=(140, 110, 90))
            for j in range(6):
                d.rectangle((W * (0.6 + j * 0.05), H * (0.37 + k * 0.07), W * (0.63 + j * 0.05), H * (0.42 + k * 0.07)),
                            fill=[(200, 80, 80), (80, 120, 200), (230, 180, 60)][(j + k) % 3])
    elif s == "lab":
        for y in np.arange(0, g, H * 0.04):
            d.line((0, y, W, y), fill=(185, 215, 214), width=SS)
        for x in np.arange(0, W, W * 0.08):
            d.line((x, 0, x, g), fill=(185, 215, 214), width=SS)
        d.rectangle((0, g - H * 0.13, W, g - H * 0.11), fill=(60, 70, 80))
        d.rectangle((0, g - H * 0.11, W, g), fill=(90, 110, 120))
        for k, col in enumerate([(80, 200, 120), (230, 90, 120), (90, 160, 240), (250, 200, 70)]):
            x = W * (0.55 + k * 0.1)
            d.rectangle((x, g - H * 0.2, x + W * 0.03, g - H * 0.13), fill=(220, 240, 245))
            d.polygon([(x - W * 0.02, g - H * 0.13), (x + W * 0.05, g - H * 0.13), (x + W * 0.03, g - H * 0.17),
                       (x, g - H * 0.17)], fill=col)
        d.rectangle((W * 0.06, H * 0.12, W * 0.46, H * 0.32), fill=(30, 40, 50))
        pts = [(W * 0.08 + k * W * 0.036, H * 0.3 - (math.sin(k * 0.9) + 1.2) * H * 0.06) for k in range(11)]
        d.line(pts, fill=(90, 230, 160), width=int(W * 0.006))
    elif s == "hospital":
        d.rectangle((W * 0.5, g - H * 0.1, W * 1.0, g - H * 0.06), fill=(240, 244, 246))
        d.rectangle((W * 0.5, g - H * 0.06, W * 1.0, g - H * 0.045), fill=(120, 140, 160))
        d.rectangle((W * 0.52, g - H * 0.045, W * 0.535, g), fill=(120, 140, 160))
        d.rectangle((W * 0.95, g - H * 0.045, W * 0.965, g), fill=(120, 140, 160))
        d.rectangle((W * 0.08, H * 0.2, W * 0.4, H * 0.36), fill=(30, 40, 50))
        x = W * 0.1
        pts = []
        for k in range(14):
            pts.append((x + k * W * 0.021, H * 0.29 - (H * 0.06 if k % 5 == 2 else (H * -0.02 if k % 5 == 3 else 0))))
        d.line(pts, fill=(110, 240, 150), width=int(W * 0.006))
        d.rectangle((W * 0.0, H * 0.05, W * 0.03, g), fill=(170, 210, 220))
    elif s == "mission_control":
        for k, x in enumerate((W * 0.04, W * 0.36, W * 0.68)):
            d.rectangle((x, H * 0.1, x + W * 0.28, H * 0.3), fill=(14, 40, 70))
            if k == 1:
                for j in range(7):
                    y = H * 0.12 + j * H * 0.025
                    d.line((x + W * 0.02, y, x + W * 0.26, y + math.sin(j) * H * 0.01), fill=(60, 140, 220), width=SS * 2)
                d.ellipse((x + W * 0.12, H * 0.18, x + W * 0.15, H * 0.2), fill=(250, 90, 90))
            else:
                pts = [(x + W * 0.02 + j * W * 0.024, H * 0.27 - abs(math.sin(j * 0.7 + k)) * H * 0.12) for j in range(11)]
                d.line(pts, fill=(80, 230, 170), width=int(W * 0.005))
        for row in range(2):
            y = g - H * (0.14 - row * 0.06)
            d.rectangle((0, y, W, y + H * 0.02), fill=(30, 36, 60))
            for x in np.arange(W * 0.05, W, W * 0.2):
                d.rectangle((x, y - H * 0.05, x + W * 0.12, y - H * 0.005), fill=(20, 24, 40))
                d.rectangle((x + W * 0.01, y - H * 0.045, x + W * 0.11, y - H * 0.012), fill=(50, 120, 200))
    return img.resize((w, h), Image.BOX)


# ------------------------------------------------------------------ icons

def icon(name: str, size: int) -> Image.Image:
    """A flat, colourful icon (no outlines), size x size, transparent background."""
    S = size * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, r = S / 2, S / 2

    def E(cx, cy, rx, ry, fill):
        d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=fill)

    def P(pts, fill):
        d.polygon([(c + x * r, c + y * r) for x, y in pts], fill=fill)

    def R(x0, y0, x1, y1, fill, rad=0.0):
        d.rounded_rectangle((c + x0 * r, c + y0 * r, c + x1 * r, c + y1 * r), radius=rad * r, fill=fill)

    n = name if name in PROPS else "question"
    if n == "rocket":
        P([(-0.22, 0.5), (0.22, 0.5), (0.22, -0.35), (0, -0.85), (-0.22, -0.35)], (240, 240, 245))
        P([(-0.22, -0.35), (0, -0.85), (0.22, -0.35)], (230, 70, 60))
        P([(-0.22, 0.1), (-0.5, 0.55), (-0.22, 0.5)], (230, 70, 60))
        P([(0.22, 0.1), (0.5, 0.55), (0.22, 0.5)], (230, 70, 60))
        E(c, c - 0.12 * r, 0.11 * r, 0.11 * r, (80, 170, 240))
        P([(-0.15, 0.5), (0.15, 0.5), (0, 0.95)], (255, 170, 40))
    elif n == "jet":
        P([(-0.9, 0.05), (0.75, -0.05), (0.95, 0.02), (0.75, 0.1), (-0.9, 0.12)], (150, 160, 175))
        P([(-0.1, 0.05), (0.25, 0.05), (-0.45, 0.6), (-0.6, 0.6)], (120, 130, 145))
        P([(-0.1, 0.0), (0.25, 0.0), (-0.45, -0.5), (-0.6, -0.5)], (130, 140, 155))
        P([(-0.85, 0.05), (-0.6, 0.05), (-0.85, -0.35)], (120, 130, 145))
        P([(0.4, -0.06), (0.62, -0.05), (0.5, -0.16)], (80, 170, 240))
    elif n == "missile":
        R(-0.8, -0.1, 0.55, 0.1, (220, 222, 228), 0.08)
        P([(0.55, -0.1), (0.95, 0), (0.55, 0.1)], (230, 70, 60))
        P([(-0.8, -0.1), (-0.95, -0.35), (-0.6, -0.1)], (90, 100, 110))
        P([(-0.8, 0.1), (-0.95, 0.35), (-0.6, 0.1)], (90, 100, 110))
        P([(-0.8, -0.06), (-1.0, 0), (-0.8, 0.06)], (255, 170, 40))
    elif n in ("ship",):
        P([(-0.9, 0.1), (0.9, 0.1), (0.7, 0.45), (-0.75, 0.45)], (110, 118, 130))
        R(-0.3, -0.25, 0.25, 0.1, (140, 148, 160))
        R(-0.05, -0.55, 0.05, -0.25, (140, 148, 160))
        R(-0.25, -0.18, 0.2, -0.08, (170, 210, 240))
        R(-1.0, 0.45, 1.0, 0.6, (60, 130, 210), 0.05)
    elif n == "satellite":
        R(-0.2, -0.2, 0.2, 0.2, (220, 190, 80), 0.05)
        R(-0.95, -0.15, -0.3, 0.15, (60, 90, 190))
        R(0.3, -0.15, 0.95, 0.15, (60, 90, 190))
        R(-0.3, -0.03, -0.2, 0.03, (180, 180, 190))
        R(0.2, -0.03, 0.3, 0.03, (180, 180, 190))
        E(c, c - 0.35 * r, 0.12 * r, 0.12 * r, (230, 230, 235))
    elif n == "moon":
        E(c, c, 0.8 * r, 0.8 * r, (226, 226, 232))
        for x, y, s in ((-0.3, -0.2, 0.18), (0.25, 0.2, 0.14), (0.1, -0.4, 0.1), (-0.2, 0.35, 0.09)):
            E(c + x * r, c + y * r, s * r, s * r, (190, 190, 200))
    elif n == "planet":
        E(c, c, 0.6 * r, 0.6 * r, (226, 130, 80))
        d.ellipse((c - 0.95 * r, c - 0.2 * r, c + 0.95 * r, c + 0.2 * r), outline=(240, 200, 140), width=int(0.08 * r))
        E(c, c - 0.1 * r, 0.6 * r, 0.12 * r, (200, 100, 66))
    elif n == "sun":
        for k in range(12):
            a = k * math.pi / 6
            P([(math.cos(a - 0.12) * 0.55, math.sin(a - 0.12) * 0.55), (math.cos(a) * 0.95, math.sin(a) * 0.95),
               (math.cos(a + 0.12) * 0.55, math.sin(a + 0.12) * 0.55)], (255, 190, 40))
        E(c, c, 0.55 * r, 0.55 * r, (255, 214, 60))
    elif n == "earth":
        E(c, c, 0.82 * r, 0.82 * r, (60, 130, 220))
        E(c - 0.2 * r, c - 0.2 * r, 0.35 * r, 0.25 * r, (90, 180, 90))
        E(c + 0.3 * r, c + 0.25 * r, 0.25 * r, 0.3 * r, (90, 180, 90))
        E(c + 0.05 * r, c - 0.55 * r, 0.3 * r, 0.1 * r, (245, 245, 250))
    elif n == "brain":
        for x, y, s in ((-0.3, -0.15, 0.42), (0.3, -0.15, 0.42), (-0.35, 0.2, 0.36), (0.35, 0.2, 0.36), (0, -0.3, 0.38)):
            E(c + x * r, c + y * r, s * r, s * r * 0.85, (240, 150, 170))
        d.line((c, c - 0.6 * r, c, c + 0.45 * r), fill=(210, 110, 140), width=int(0.06 * r))
        for x, y in ((-0.45, -0.1), (0.45, -0.1), (-0.25, 0.3), (0.25, 0.3)):
            d.arc((c + (x - 0.15) * r, c + (y - 0.1) * r, c + (x + 0.15) * r, c + (y + 0.1) * r), 0, 180,
                  fill=(210, 110, 140), width=int(0.05 * r))
    elif n == "heart":
        E(c - 0.3 * r, c - 0.2 * r, 0.38 * r, 0.38 * r, (235, 60, 80))
        E(c + 0.3 * r, c - 0.2 * r, 0.38 * r, 0.38 * r, (235, 60, 80))
        P([(-0.66, -0.05), (0.66, -0.05), (0, 0.8)], (235, 60, 80))
    elif n == "clock":
        E(c, c, 0.85 * r, 0.85 * r, (250, 250, 248))
        d.ellipse((c - 0.85 * r, c - 0.85 * r, c + 0.85 * r, c + 0.85 * r), outline=(60, 130, 220), width=int(0.12 * r))
        d.line((c, c, c, c - 0.55 * r), fill=INK, width=int(0.08 * r))
        d.line((c, c, c + 0.4 * r, c + 0.15 * r), fill=INK, width=int(0.08 * r))
    elif n == "lightning":
        P([(0.15, -0.95), (-0.45, 0.1), (-0.02, 0.1), (-0.2, 0.95), (0.45, -0.15), (0.02, -0.15)], (255, 206, 40))
    elif n == "phone":
        R(-0.42, -0.85, 0.42, 0.85, (40, 44, 56), 0.15)
        R(-0.34, -0.7, 0.34, 0.6, (90, 170, 240), 0.05)
        E(c, c + 0.73 * r, 0.06 * r, 0.06 * r, (140, 140, 150))
    elif n == "coins":
        for k in range(4):
            y = 0.45 - k * 0.22
            E(c, c + (y + 0.08) * r, 0.62 * r, 0.2 * r, (200, 150, 20))
            E(c, c + y * r, 0.62 * r, 0.2 * r, (255, 200, 40))
        d.text((c, c - 0.25 * r), "$", fill=(200, 150, 20), font=_font(int(0.35 * r)), anchor="mm")
    elif n == "radar":  # a dish on a pedestal, tilted up to the right, sending out waves
        P([(-0.1, 0.0), (0.1, 0.0), (0.34, 0.88), (-0.34, 0.88)], (120, 130, 145))
        R(-0.45, 0.78, 0.45, 0.9, (100, 108, 122), 0.04)
        dish = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dish)
        dd.chord((c - 0.66 * r, c - 0.62 * r, c + 0.66 * r, c + 0.22 * r), 0, 180, fill=(220, 224, 232))
        dd.chord((c - 0.66 * r, c - 0.3 * r, c + 0.66 * r, c - 0.1 * r), 180, 360, fill=(190, 196, 208))
        dd.line((c, c - 0.2 * r, c, c - 0.58 * r), fill=(150, 156, 170), width=int(0.06 * r))
        dd.ellipse((c - 0.07 * r, c - 0.65 * r, c + 0.07 * r, c - 0.51 * r), fill=(235, 80, 70))
        img.alpha_composite(dish.rotate(-32, center=(c, c - 0.1 * r), resample=Image.BICUBIC))
        d = ImageDraw.Draw(img)
        for k in range(3):
            rr = (0.2 + k * 0.2) * r
            d.arc((c + 0.42 * r - rr, c - 0.62 * r - rr, c + 0.42 * r + rr, c - 0.62 * r + rr), 285, 345,
                  fill=(80, 220, 150), width=int(0.07 * r))
    elif n == "shield":
        P([(-0.7, -0.75), (0.7, -0.75), (0.7, 0.05), (0, 0.9), (-0.7, 0.05)], (60, 120, 220))
        P([(-0.5, -0.58), (0.5, -0.58), (0.5, 0.02), (0, 0.66), (-0.5, 0.02)], (90, 160, 250))
        P([(-0.25, 0), (-0.08, 0.2), (0.3, -0.25), (0.38, -0.15), (-0.08, 0.35), (-0.33, 0.1)], (250, 250, 250))
    elif n == "explosion":
        for scale, col in ((1.0, (240, 80, 40)), (0.7, (255, 170, 40)), (0.4, (255, 240, 140))):
            pts = []
            for k in range(16):
                a = k * math.pi / 8
                rr = scale * (0.95 if k % 2 == 0 else 0.55)
                pts.append((math.cos(a) * rr, math.sin(a) * rr))
            P(pts, col)
    elif n == "question":
        E(c, c, 0.85 * r, 0.85 * r, (120, 90, 230))
        d.text((c, c + 0.03 * r), "?", fill=WHITE, font=_font(int(1.2 * r)), anchor="mm")
    elif n == "warning":
        P([(0, -0.85), (0.9, 0.75), (-0.9, 0.75)], (255, 196, 30))
        d.text((c, c + 0.2 * r), "!", fill=INK, font=_font(int(0.95 * r)), anchor="mm")
    elif n == "thermometer":
        R(-0.15, -0.85, 0.15, 0.4, (240, 240, 245), 0.15)
        E(c, c + 0.55 * r, 0.3 * r, 0.3 * r, (235, 60, 60))
        R(-0.07, -0.3, 0.07, 0.5, (235, 60, 60), 0.07)
    elif n == "eye":
        d.chord((c - 0.95 * r, c - 0.6 * r, c + 0.95 * r, c + 0.6 * r), 0, 360, fill=WHITE)
        E(c, c, 0.38 * r, 0.38 * r, (70, 150, 230))
        E(c, c, 0.18 * r, 0.18 * r, INK)
    elif n == "fire":
        P([(0, -0.95), (0.55, -0.1), (0.6, 0.45), (0.3, 0.85), (-0.3, 0.85), (-0.6, 0.45), (-0.5, -0.05), (-0.25, 0.1)],
          (245, 90, 40))
        P([(0.05, -0.35), (0.35, 0.25), (0.25, 0.75), (-0.25, 0.75), (-0.35, 0.35)], (255, 200, 60))
    elif n == "snowflake":
        for k in range(6):
            a = k * math.pi / 3
            d.line((c, c, c + math.cos(a) * 0.85 * r, c + math.sin(a) * 0.85 * r), fill=(150, 210, 255), width=int(0.1 * r))
            for s in (0.45, 0.65):
                bx, by = c + math.cos(a) * s * r, c + math.sin(a) * s * r
                for da in (-0.6, 0.6):
                    d.line((bx, by, bx + math.cos(a + da) * 0.2 * r, by + math.sin(a + da) * 0.2 * r),
                           fill=(150, 210, 255), width=int(0.07 * r))
    elif n == "bed":
        R(-0.9, 0.05, 0.9, 0.35, (90, 110, 200), 0.05)
        R(-0.9, -0.35, -0.75, 0.6, (120, 80, 60))
        R(0.75, -0.1, 0.9, 0.6, (120, 80, 60))
        R(-0.72, -0.12, -0.35, 0.05, WHITE, 0.08)
        d.text((c + 0.35 * r, c - 0.55 * r), "z z", fill=(150, 170, 250), font=_font(int(0.4 * r)), anchor="mm")
    elif n == "battery":
        R(-0.82, -0.47, 0.72, 0.47, (220, 224, 232), 0.12)
        R(-0.75, -0.4, 0.65, 0.4, (40, 44, 56), 0.08)
        R(0.72, -0.17, 0.86, 0.17, (220, 224, 232))
        R(-0.65, -0.3, 0.1, 0.3, (80, 220, 120), 0.04)
    elif n == "star":
        pts = []
        for k in range(10):
            a = -math.pi / 2 + k * math.pi / 5
            rr = 0.9 if k % 2 == 0 else 0.4
            pts.append((math.cos(a) * rr, math.sin(a) * rr))
        P(pts, (255, 206, 40))
    elif n == "submarine":
        R(-0.9, -0.15, 0.9, 0.3, (60, 66, 80), 0.22)
        R(-0.2, -0.45, 0.2, -0.1, (70, 76, 90), 0.06)
        R(0.02, -0.7, 0.07, -0.45, (70, 76, 90))
        R(0.02, -0.7, 0.2, -0.64, (70, 76, 90))
        for x in (-0.5, -0.2, 0.1, 0.4):
            E(c + x * r, c + 0.07 * r, 0.06 * r, 0.06 * r, (250, 220, 120))
        P([(-0.9, 0.0), (-1.0, -0.25), (-1.0, 0.35), (-0.9, 0.2)], (50, 56, 70))
    elif n == "helicopter":
        body, dark = (104, 116, 104), (62, 70, 64)
        P([(-0.35, -0.04), (-0.95, -0.1), (-0.95, 0.02), (-0.35, 0.16)], body)       # tail boom
        P([(-0.97, -0.36), (-0.86, -0.36), (-0.84, 0.03), (-0.97, 0.03)], dark)        # tail fin
        E(c - 0.9 * r, c - 0.16 * r, 0.05 * r, 0.2 * r, (170, 176, 170))               # tail rotor
        E(c + 0.02 * r, c + 0.06 * r, 0.5 * r, 0.3 * r, body)                          # cabin
        d.pieslice((c - 0.02 * r, c - 0.2 * r, c + 0.5 * r, c + 0.3 * r), 270, 360, fill=(170, 210, 240))  # window
        R(-0.06, -0.38, 0.04, -0.22, dark)                                              # mast
        R(-0.95, -0.45, 0.85, -0.38, dark, 0.03)                                        # main rotor
        R(-0.28, 0.32, -0.22, 0.48, dark)                                               # skid struts
        R(0.2, 0.32, 0.26, 0.48, dark)
        R(-0.48, 0.46, 0.5, 0.53, dark, 0.03)                                           # skid
    elif n == "tank":
        R(-0.92, 0.12, 0.92, 0.52, (58, 64, 54), 0.2)                                   # tracks
        for x in (-0.66, -0.33, 0.0, 0.33, 0.66):
            E(c + x * r, c + 0.32 * r, 0.12 * r, 0.12 * r, (120, 128, 108))
        P([(-0.88, 0.14), (0.88, 0.14), (0.72, -0.1), (-0.76, -0.1)], (98, 112, 76))  # hull
        R(-0.42, -0.4, 0.3, -0.08, (108, 124, 84), 0.14)                                # turret
        R(0.24, -0.3, 0.98, -0.21, (84, 96, 66), 0.03)                                  # gun
        R(-0.2, -0.5, -0.04, -0.4, (84, 96, 66), 0.02)                                  # hatch
    elif n == "atom":
        for ang in (0, 60, 120):
            orbit = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            ImageDraw.Draw(orbit).ellipse((c - 0.9 * r, c - 0.32 * r, c + 0.9 * r, c + 0.32 * r),
                                          outline=(90, 180, 250, 255), width=int(0.07 * r))
            img.alpha_composite(orbit.rotate(ang, resample=Image.BICUBIC))
        d = ImageDraw.Draw(img)
        E(c, c, 0.18 * r, 0.18 * r, (240, 90, 90))
    elif n == "dna":
        for k in range(13):
            y = -0.85 + k * 0.14
            x1, x2 = math.sin(k * 0.6) * 0.45, -math.sin(k * 0.6) * 0.45
            d.line((c + x1 * r, c + y * r, c + x2 * r, c + y * r), fill=(200, 200, 220), width=int(0.05 * r))
            E(c + x1 * r, c + y * r, 0.1 * r, 0.1 * r, (90, 160, 250))
            E(c + x2 * r, c + y * r, 0.1 * r, 0.1 * r, (240, 100, 140))
    elif n == "virus":
        for k in range(10):
            a = k * math.pi / 5
            x, y = math.cos(a) * 0.62, math.sin(a) * 0.62
            d.line((c + x * r * 0.8, c + y * r * 0.8, c + x * 1.3 * r, c + y * 1.3 * r), fill=(120, 200, 90), width=int(0.08 * r))
            E(c + x * 1.32 * r, c + y * 1.32 * r, 0.1 * r, 0.1 * r, (240, 120, 80))
        E(c, c, 0.6 * r, 0.6 * r, (120, 200, 90))
        for x, y in ((-0.2, -0.15), (0.2, 0.1), (-0.05, 0.3)):
            E(c + x * r, c + y * r, 0.1 * r, 0.1 * r, (90, 160, 70))
    elif n == "water":
        P([(0, -0.9), (0.55, 0.05), (0.6, 0.35), (0.35, 0.75), (0, 0.85), (-0.35, 0.75), (-0.6, 0.35), (-0.55, 0.05)],
          (70, 160, 240))
        E(c - 0.2 * r, c + 0.25 * r, 0.12 * r, 0.18 * r, (170, 220, 255))
    elif n == "flag_india":
        d.rectangle((c - 0.95 * r, c - 0.62 * r, c + 0.95 * r, c - 0.2 * r), fill=(255, 153, 51))
        d.rectangle((c - 0.95 * r, c - 0.2 * r, c + 0.95 * r, c + 0.22 * r), fill=(255, 255, 255))
        d.rectangle((c - 0.95 * r, c + 0.22 * r, c + 0.95 * r, c + 0.64 * r), fill=(19, 136, 8))
        d.ellipse((c - 0.19 * r, c - 0.19 * r, c + 0.19 * r, c + 0.19 * r), outline=(0, 0, 128), width=int(0.04 * r))
        for k in range(24):  # the Ashoka Chakra's 24 spokes
            a = k * math.pi / 12
            d.line((c, c, c + math.cos(a) * 0.18 * r, c + math.sin(a) * 0.18 * r), fill=(0, 0, 128), width=max(1, int(0.012 * r)))
    elif n in ("arrow_up", "arrow_down"):
        col = (60, 200, 110) if n == "arrow_up" else (235, 70, 70)
        pts = [(0, -0.9), (0.7, -0.1), (0.25, -0.1), (0.25, 0.85), (-0.25, 0.85), (-0.25, -0.1), (-0.7, -0.1)]
        P(pts if n == "arrow_up" else [(x, -y) for x, y in pts], col)
    elif n in ("check", "cross"):
        E(c, c, 0.85 * r, 0.85 * r, (60, 190, 100) if n == "check" else (230, 70, 70))
        if n == "check":
            d.line((c - 0.4 * r, c, c - 0.1 * r, c + 0.32 * r, c + 0.45 * r, c - 0.35 * r), fill=WHITE,
                   width=int(0.16 * r), joint="curve")
        else:
            for a, b in (((-0.38, -0.38), (0.38, 0.38)), ((-0.38, 0.38), (0.38, -0.38))):
                d.line((c + a[0] * r, c + a[1] * r, c + b[0] * r, c + b[1] * r), fill=WHITE, width=int(0.16 * r))
    elif n == "skull":
        E(c, c - 0.15 * r, 0.65 * r, 0.6 * r, (245, 245, 240))
        R(-0.35, 0.25, 0.35, 0.65, (245, 245, 240), 0.08)
        E(c - 0.25 * r, c - 0.15 * r, 0.17 * r, 0.2 * r, INK)
        E(c + 0.25 * r, c - 0.15 * r, 0.17 * r, 0.2 * r, INK)
        P([(0, 0.05), (-0.08, 0.2), (0.08, 0.2)], INK)
    elif n == "black_hole":  # a glowing, tilted accretion disk around a pitch-black shadow
        for k, col in enumerate(((255, 120, 20), (255, 170, 50), (255, 225, 140))):
            w_ = 0.95 - k * 0.12
            d.ellipse((c - w_ * r, c - 0.3 * r + k * 0.04 * r, c + w_ * r, c + 0.3 * r - k * 0.04 * r),
                      outline=col, width=int((0.12 - k * 0.03) * r))
        E(c, c, 0.42 * r, 0.42 * r, (255, 190, 90))
        E(c, c, 0.36 * r, 0.36 * r, (4, 4, 8))
        d.arc((c - 0.95 * r, c - 0.3 * r, c + 0.95 * r, c + 0.3 * r), 0, 180, fill=(255, 150, 40), width=int(0.1 * r))
    elif n == "galaxy":  # a glowing disc with three spiral arms of stars around a bright core
        E(c, c, 0.92 * r, 0.62 * r, (60, 40, 120))
        E(c, c, 0.6 * r, 0.4 * r, (100, 70, 170))
        for arm in range(3):
            for k in range(30):
                t = k / 30
                a_ = arm * 2 * math.pi / 3 + t * 3.0
                rr = 0.1 + t * 0.78
                dot = (0.12 - t * 0.07) * r
                col = _lerp((255, 240, 210), (190, 160, 255), t)
                E(c + math.cos(a_) * rr * r, c + math.sin(a_) * rr * r * 0.65, dot, dot * 0.8, col)
        E(c, c, 0.24 * r, 0.17 * r, (255, 248, 230))
    elif n == "space_station":
        R(-0.12, -0.5, 0.12, 0.5, (200, 200, 210), 0.05)
        R(-0.9, -0.05, 0.9, 0.05, (170, 170, 180))
        for x in (-0.85, -0.55, 0.35, 0.65):
            R(x, -0.45, x + 0.22, -0.08, (60, 90, 190))
            R(x, 0.08, x + 0.22, 0.45, (60, 90, 190))
        E(c, c, 0.16 * r, 0.16 * r, (230, 230, 235))
    elif n == "telescope":  # a gold-mirrored space telescope (hexagon segments) on a sunshield
        P([(-0.95, 0.45), (0.95, 0.45), (0.7, 0.7), (-0.7, 0.7)], (200, 130, 200))
        for gx, gy in ((0, -0.2), (-0.26, -0.05), (0.26, -0.05), (-0.26, -0.35), (0.26, -0.35), (0, -0.5), (0, 0.1)):
            P([(gx + 0.15 * math.cos(math.pi / 3 * k), gy + 0.15 * math.sin(math.pi / 3 * k)) for k in range(6)],
              (235, 180, 40))
        R(-0.04, 0.1, 0.04, 0.45, (90, 90, 100))
    elif n == "astronaut":
        R(-0.35, -0.05, 0.35, 0.65, (240, 240, 245), 0.18)
        E(c, c - 0.35 * r, 0.38 * r, 0.38 * r, (240, 240, 245))
        E(c, c - 0.35 * r, 0.26 * r, 0.22 * r, (40, 60, 110))
        E(c + 0.08 * r, c - 0.42 * r, 0.07 * r, 0.05 * r, (160, 200, 255))
        R(-0.6, 0.0, -0.35, 0.45, (230, 230, 235), 0.1)
        R(0.35, 0.0, 0.6, 0.45, (230, 230, 235), 0.1)
        R(-0.15, 0.15, 0.15, 0.32, (230, 80, 60), 0.04)
    elif n == "rover":
        R(-0.6, -0.15, 0.6, 0.2, (225, 225, 230), 0.05)
        R(-0.05, -0.65, 0.07, -0.15, (150, 150, 160))
        R(-0.2, -0.78, 0.22, -0.6, (200, 200, 210), 0.05)
        E(c + 0.08 * r, c - 0.69 * r, 0.06 * r, 0.06 * r, (40, 40, 50))
        for x in (-0.5, 0.0, 0.5):
            E(c + x * r, c + 0.45 * r, 0.18 * r, 0.18 * r, (50, 50, 60))
            E(c + x * r, c + 0.45 * r, 0.07 * r, 0.07 * r, (150, 150, 160))
    elif n == "comet":
        P([(0.35, -0.35), (-0.95, 0.6), (-0.7, 0.85), (0.5, -0.2)], (120, 190, 255))
        P([(0.3, -0.25), (-0.95, 0.85), (0.45, -0.15)], (190, 225, 255))
        E(c + 0.42 * r, c - 0.3 * r, 0.2 * r, 0.2 * r, (240, 250, 255))
    elif n == "asteroid":
        rng_ = random.Random(11)
        P([(0.7 * math.cos(a_) * rng_.uniform(0.75, 1.0), 0.6 * math.sin(a_) * rng_.uniform(0.75, 1.0))
           for a_ in [k * math.pi / 6 for k in range(12)]], (130, 115, 100))
        for x, y, rr in ((-0.2, -0.15, 0.14), (0.25, 0.1, 0.1), (-0.05, 0.25, 0.08)):
            E(c + x * r, c + y * r, rr * r, rr * r, (95, 85, 75))
    elif n == "mars":
        E(c, c, 0.65 * r, 0.65 * r, (200, 85, 45))
        for x, y, rx, ry in ((-0.2, -0.2, 0.2, 0.1), (0.25, 0.15, 0.15, 0.08), (-0.1, 0.3, 0.12, 0.06)):
            E(c + x * r, c + y * r, rx * r, ry * r, (160, 60, 35))
        E(c, c - 0.58 * r, 0.2 * r, 0.06 * r, (245, 240, 235))
    return img.resize((size, size), Image.BOX)


# ------------------------------------------------------------------ the figure

POSES = {  # shoulder and hip angles in degrees from straight down; + is forward
    "stand": dict(fs=12, fe=-8, bs=-10, be=-6, fh=4, fk=0, bh=-4, bk=0),
    "point": dict(fs=92, fe=0, bs=-8, be=-10, fh=4, fk=0, bh=-6, bk=0),
    "shock": dict(fs=150, fe=25, bs=-150, be=-25, fh=8, fk=0, bh=-8, bk=0),
    "cheer": dict(fs=160, fe=-15, bs=-160, be=15, fh=6, fk=0, bh=-6, bk=0),
    "think": dict(fs=35, fe=135, bs=-8, be=-10, fh=4, fk=0, bh=-4, bk=0),
    "look_up": dict(fs=10, fe=-6, bs=-12, be=-6, fh=4, fk=0, bh=-4, bk=0),
    "float": dict(fs=110, fe=20, bs=-110, be=-20, fh=25, fk=-20, bh=-25, bk=20),
}


def _pose(action: str, t: float) -> dict:
    """Joint angles at time t (seconds into the scene)."""
    if action in ("walk", "run"):
        sp, amp = (2.0, 28) if action == "walk" else (3.2, 42)
        ph = math.sin(t * sp * math.pi)
        p = dict(fs=-ph * amp * 0.8, fe=-(25 if action == "walk" else 75), bs=ph * amp * 0.8,
                 be=-(25 if action == "walk" else 75),
                 fh=ph * amp, fk=max(0, -ph) * amp * 1.2, bh=-ph * amp, bk=max(0, ph) * amp * 1.2)
        p["tilt"] = 4 if action == "walk" else 12
        p["bob"] = abs(math.sin(t * sp * math.pi)) * (0.012 if action == "walk" else 0.03)
        return p
    p = dict(POSES.get(action, POSES["stand"]))
    breathe = math.sin(t * 2.2)
    p["bob"] = 0.004 * breathe
    p["tilt"] = 0
    if action == "shock":
        p["bob"] = 0.02 * max(0, 1 - t * 3) * math.sin(t * 40)  # a jolt at the start
    if action == "cheer":
        p["bob"] = 0.04 * abs(math.sin(t * 5))
        p["fs"] += 10 * math.sin(t * 10)
        p["bs"] -= 10 * math.sin(t * 10)
    if action == "point":
        p["fs"] += 3 * math.sin(t * 3)
    if action == "think":
        p["tilt"] = -3
    if action == "float":
        p["tilt"] = 10 * math.sin(t * 1.3)
        p["bob"] = 0.02 * math.sin(t * 1.6)
        p["fs"] += 8 * math.sin(t * 2)
        p["bs"] -= 8 * math.sin(t * 2.2)
    return p


def _limb(d, p0, a1, a2, l1, l2, width, color, facing):
    """Two-segment limb from p0; angles in degrees from straight down, + is the facing direction."""
    def end(p, a, l):
        rad = math.radians(a)
        return (p[0] + math.sin(rad) * l * facing, p[1] + math.cos(rad) * l)
    p1 = end(p0, a1, l1)
    p2 = end(p1, a1 + a2, l2)
    d.line([p0, p1, p2], fill=color, width=int(width), joint="curve")
    for p in (p0, p1, p2):
        d.ellipse((p[0] - width / 2, p[1] - width / 2, p[0] + width / 2, p[1] + width / 2), fill=color)
    return p2


_FIG_CACHE: dict = {}


class Sprite:
    """A figure as single-colour layers (colour, mask), stamped onto the frame one after another. Much faster than
    an RGBA image: no colour conversions when scaling it down or pasting it."""

    def __init__(self, layers: list, size: tuple[int, int]):
        self.size = size
        self.width, self.height = size
        self.layers = []  # (colour, mask cropped to what it covers, its offset): only those pixels get stamped
        for colour, mask in layers:
            box = mask.getbbox()
            if box:
                self.layers.append((colour, mask.crop(box), box[:2]))

    def paste_on(self, frame: Image.Image, x: int, y: int) -> None:
        for colour, mask, (dx, dy) in self.layers:
            frame.paste(colour, (x + dx, y + dy, x + dx + mask.width, y + dy + mask.height), mask)

    def rgba(self) -> Image.Image:
        img = Image.new("RGBA", self.size, (0, 0, 0, 0))
        for colour, mask, (dx, dy) in self.layers:
            img.paste(colour + (255,), (dx, dy, dx + mask.width, dy + mask.height), mask)
        return img


def figure(action: str, mood: str, t: float, height: int, facing: int = 1, body=INK, blink_seed: int = 0,
           look_up: bool = False) -> Sprite:
    """The shadow figure at time t (cached at 15 poses a second, which reads as smooth cartoon motion)."""
    tq = round(t * 15) / 15
    blink = ((tq + (blink_seed % 7) * 0.37) % 3.4) < 0.12
    key = (action, mood, round(tq % 12, 3), height, facing, body, blink, look_up)
    spr = _FIG_CACHE.get(key)
    if spr is None:
        if len(_FIG_CACHE) > 4000:
            _FIG_CACHE.clear()
        spr = _FIG_CACHE[key] = _draw_figure(action, mood, tq, height, facing, body, blink_seed, look_up)
    return spr


def _draw_figure(action: str, mood: str, t: float, height: int, facing: int = 1, body=INK, blink_seed: int = 0,
                 look_up: bool = False) -> Sprite:
    """The shadow figure at time t, `height` tall (plus room for raised arms), feet at the bottom centre."""
    F = height * SS
    Wc, Hc = int(F * 1.15) // SS * SS, int(F * 1.3) // SS * SS
    masks = {k: Image.new("L", (Wc, Hc), 0) for k in ("back", "body", "head", "white", "over")}
    D = {k: ImageDraw.Draw(m) for k, m in masks.items()}
    p = _pose(action, t)
    foot_y = Hc - F * 0.03
    bob = p.get("bob", 0) * F
    tilt = math.radians(p.get("tilt", 0))
    hip = (Wc / 2, foot_y - F * 0.43 - bob)
    neck = (hip[0] + math.sin(tilt) * F * 0.3 * facing, hip[1] - math.cos(tilt) * F * 0.3)
    head_r = F * 0.17
    head = (neck[0] + math.sin(tilt) * head_r * 0.9 * facing, neck[1] - head_r * 0.92)
    limb_w, arm_w = F * 0.08, F * 0.062
    back = INK_BACK if body == INK else _lerp(body, (255, 255, 255), 0.12)

    # far side first
    _limb(D["back"], (hip[0] - F * 0.02 * facing, hip[1]), p["bh"], p["bk"], F * 0.22, F * 0.21, limb_w, 255, facing)
    sh_back = (neck[0] - F * 0.08 * facing, neck[1] + F * 0.05)
    _limb(D["back"], sh_back, p["bs"], p["be"], F * 0.16, F * 0.15, arm_w, 255, facing)
    # body: a smooth capsule (rounded shoulders, slightly narrower at the hips), following the tilt
    d = D["body"]
    r_top, r_bot = F * 0.13, F * 0.11
    top = (neck[0] + (hip[0] - neck[0]) * 0.18, neck[1] + (hip[1] - neck[1]) * 0.18 + F * 0.03)
    bot = (hip[0], hip[1] - F * 0.01)
    vx, vy = bot[0] - top[0], bot[1] - top[1]
    ln = math.hypot(vx, vy) or 1
    nx, ny = -vy / ln, vx / ln  # sideways
    d.polygon([(top[0] + nx * r_top, top[1] + ny * r_top), (bot[0] + nx * r_bot, bot[1] + ny * r_bot),
               (bot[0] - nx * r_bot, bot[1] - ny * r_bot), (top[0] - nx * r_top, top[1] - ny * r_top)], fill=255)
    d.ellipse((top[0] - r_top, top[1] - r_top, top[0] + r_top, top[1] + r_top), fill=255)
    d.ellipse((bot[0] - r_bot, bot[1] - r_bot, bot[0] + r_bot, bot[1] + r_bot), fill=255)
    # near leg and arm
    fl = _limb(d, (hip[0] + F * 0.02 * facing, hip[1]), p["fh"], p["fk"], F * 0.22, F * 0.21, limb_w, 255, facing)
    x0, x1 = (fl[0] - F * 0.03, fl[0] + F * 0.1) if facing > 0 else (fl[0] - F * 0.1, fl[0] + F * 0.03)
    d.ellipse((x0, fl[1] - F * 0.025, x1, fl[1] + F * 0.03), fill=255)
    sh_front = (neck[0] + F * 0.08 * facing, neck[1] + F * 0.05)
    hand = _limb(d, sh_front, p["fs"], p["fe"], F * 0.16, F * 0.15, arm_w, 255, facing)
    d.ellipse((hand[0] - F * 0.045, hand[1] - F * 0.045, hand[0] + F * 0.045, hand[1] + F * 0.045), fill=255)
    # head
    D["head"].ellipse((head[0] - head_r, head[1] - head_r, head[0] + head_r, head[1] + head_r), fill=255)
    # eyes: big white ovals, shaped by mood; a blink now and then
    w_, o_ = D["white"], D["over"]
    blink_phase = (t + (blink_seed % 7) * 0.37) % 3.4
    blinking = blink_phase < 0.12 and mood not in ("sleepy",)
    big = 1.25 if mood in ("surprised", "scared") or action == "shock" else 1.0
    ex_off, ey = head_r * 0.38, head[1] - head_r * (0.12 if not (look_up or action == "look_up") else 0.3)
    rx, ry = head_r * 0.25 * big, head_r * 0.36 * big
    for sx in (-1, 1):
        cx = head[0] + facing * head_r * 0.18 + sx * ex_off
        if blinking:
            w_.rounded_rectangle((cx - rx, ey - ry * 0.12, cx + rx, ey + ry * 0.12), radius=ry * 0.1, fill=255)
            continue
        w_.ellipse((cx - rx, ey - ry, cx + rx, ey + ry), fill=255)
        inner = sx == facing  # the eye nearer the nose
        if mood == "happy":
            o_.ellipse((cx - rx * 1.3, ey + ry * 0.05, cx + rx * 1.3, ey + ry * 2.2), fill=255)
        elif mood == "sleepy":
            o_.rectangle((cx - rx * 1.2, ey - ry * 1.2, cx + rx * 1.2, ey + ry * 0.05), fill=255)
        elif mood == "sad":
            ox = cx + (rx if not inner else -rx)
            o_.polygon([(ox - rx * 1.3, ey - ry * 1.2), (ox + rx * 1.3, ey - ry * 1.2), (cx, ey - ry * 0.35)], fill=255)
        elif mood == "angry":
            ix = cx + (-rx if not inner else rx)
            o_.polygon([(ix - rx * 1.4, ey - ry * 1.2), (ix + rx * 1.4, ey - ry * 1.2), (cx, ey - ry * 0.25)], fill=255)
        else:
            pr = rx * (0.32 if big > 1 else 0.42)
            px = cx + facing * rx * 0.25
            py = ey - (ry * 0.35 if (look_up or action == "look_up") else 0)
            o_.ellipse((px - pr, py - pr, px + pr, py + pr), fill=255)
    masks["over"] = ImageChops.multiply(masks["over"], masks["head"])  # eyelids never poke outside the head
    order = [("back", back), ("body", body), ("head", INK), ("white", WHITE), ("over", INK)]
    return Sprite([(colour, masks[k].reduce(SS)) for k, colour in order], (Wc // SS, Hc // SS))


# ------------------------------------------------------------------ one scene

def _ease_back(x: float) -> float:
    x = min(1.0, max(0.0, x))
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _callout_text(text: str, t: float) -> str:
    """Numbers count up as the callout appears ("43°C" goes 0, 7, 15 ... 43)."""
    m = re.match(r"^([^\d]*)(\d[\d,]*(?:\.\d+)?)(.*)$", text)
    if not m or t >= 0.7 or re.fullmatch(r"1[5-9]\d\d|20\d\d", m.group(2)):  # a year doesn't count up
        return text
    pre, num, post = m.groups()
    value = float(num.replace(",", ""))
    shown = value * min(1, t / 0.7) ** 0.6
    decimals = len(num.split(".")[1]) if "." in num else 0
    s = f"{shown:,.{decimals}f}" if "," in num else f"{shown:.{decimals}f}"
    return f"{pre}{s}{post}"


_CALLOUT_CACHE: dict = {}


def _callout(text: str, t: float, width: int) -> Image.Image | None:
    if not text:
        return None
    shown = _callout_text(text, t)
    key = (text, shown, width)
    if key in _CALLOUT_CACHE:
        return _CALLOUT_CACHE[key]
    if len(_CALLOUT_CACHE) > 500:
        _CALLOUT_CACHE.clear()
    size = int(width * 0.085)
    font = _font(size)
    trend = "up" if text.startswith("+") else "down" if re.match(r"^-\d", text) and "°" not in text else ""
    label = text[1:] if trend else text
    shown_label = shown[1:] if trend else shown
    box = font.getbbox(label.upper())
    tw, th = box[2] - box[0], box[3] - box[1]
    pad = size * 0.35
    arrow = size * 0.75 if trend else 0
    img = Image.new("RGBA", (int(tw + pad * 2.4 + arrow), int(th + pad * 2)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=size * 0.3, fill=ACCENT + (255,))
    if trend:  # a green arrow up or a red arrow down
        ax, ay, s_ = pad * 0.9 + arrow * 0.4, img.height / 2, arrow * 0.42
        col = (30, 160, 80) if trend == "up" else (210, 50, 50)
        tri = [(ax, ay - s_), (ax + s_, ay + s_ * 0.2), (ax - s_, ay + s_ * 0.2)] if trend == "up" else \
            [(ax, ay + s_), (ax + s_, ay - s_ * 0.2), (ax - s_, ay - s_ * 0.2)]
        d.polygon(tri, fill=col)
        d.rectangle((ax - s_ * 0.35, ay - (s_ * -0.15 if trend == "up" else s_ * 0.95),
                     ax + s_ * 0.35, ay + (s_ * 0.95 if trend == "up" else s_ * -0.15)), fill=col)
    d.text((img.width / 2 + arrow / 2, img.height / 2), shown_label.upper(), fill=INK, font=font, anchor="mm")
    _CALLOUT_CACHE[key] = img
    return img


def ambient(setting: str, w: int, h: int, seed: int, ground: float):
    """Small things that keep moving in the background (twinkling stars, drifting clouds, sea glints, rising
    bubbles, scrolling screen readouts...): returns draw(frame, t, ox), or None. w is the background's width; ox is
    how far the background has panned."""
    rng = random.Random(f"amb-{setting}-{seed}")
    g = ground * h
    if setting in ("space", "moon", "launch_pad", "city"):
        top = 0.75 if setting in ("space",) else 0.45
        stars = [(rng.uniform(0, w), rng.uniform(0, h * top), rng.uniform(1.5, 3.5), rng.uniform(1, 3), rng.uniform(0, 6))
                 for _ in range(45)]

        def draw(frame, t, ox):
            d = ImageDraw.Draw(frame)
            for x, y, s, sp, ph in stars:
                b = math.sin(t * sp + ph)
                if b > 0.55:
                    r = s * (0.6 + b * 0.6) * w / 1200
                    d.ellipse((x - ox - r, y - r, x - ox + r, y + r), fill=(255, 255, 240))
        return draw
    if setting in ("park", "sea", "ship_deck", "mountains", "desert"):
        clouds = []
        for _ in range(2):
            cw = rng.uniform(0.18, 0.3) * w
            spr = Image.new("RGBA", (int(cw * 1.3), int(cw * 0.5)), (0, 0, 0, 0))
            cd = ImageDraw.Draw(spr)
            for k in range(4):
                rr = cw * rng.uniform(0.15, 0.24)
                ox_ = spr.width * (0.2 + k * 0.2)
                cd.ellipse((ox_ - rr, spr.height * 0.55 - rr * 0.8, ox_ + rr, spr.height * 0.55 + rr * 0.6),
                           fill=(255, 255, 255, 235))
            clouds.append((spr, rng.uniform(0, w), rng.uniform(0.06, 0.3) * h, rng.uniform(0.012, 0.025) * w))
        glints = [(rng.uniform(0, w), rng.uniform(g - h * 0.17, h), rng.uniform(0, 6)) for _ in range(30)] \
            if setting in ("sea", "ship_deck") else []

        def draw(frame, t, ox):
            for spr, x0, y, sp in clouds:
                x = (x0 + sp * t) % (w + spr.width) - spr.width - ox
                frame.paste(spr, (int(x), int(y)), spr)
            if glints:
                d = ImageDraw.Draw(frame)
                for x, y, ph in glints:
                    b = math.sin(t * 2.5 + ph)
                    if b > 0.3:
                        lw = w * 0.03 * b
                        d.rectangle((x - ox, y, x - ox + lw, y + h * 0.003), fill=(210, 240, 255))
        return draw
    if setting in ("underwater", "body", "void", "ice"):
        kind = {"underwater": "bubble", "body": "cell", "void": "spark", "ice": "snow"}[setting]
        parts = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(0.006, 0.016) * w, rng.uniform(0.04, 0.12) * h,
                  rng.uniform(0, 6)) for _ in range(22 if kind != "cell" else 10)]

        def draw(frame, t, ox):
            d = ImageDraw.Draw(frame)
            for x0, y0, r, sp, ph in parts:
                if kind == "bubble":
                    y = (y0 - sp * t) % h
                    x = x0 + math.sin(t * 2 + ph) * w * 0.01 - ox
                    d.ellipse((x - r, y - r, x + r, y + r), outline=(200, 240, 255), width=max(1, int(r * 0.25)))
                elif kind == "cell":
                    x = (x0 + sp * 0.6 * t) % (w + 4 * r) - 2 * r - ox
                    y = y0 * 0.8 + math.sin(t + ph) * h * 0.01
                    d.ellipse((x - r * 2.2, y - r * 1.3, x + r * 2.2, y + r * 1.3), fill=(210, 50, 70))
                    d.ellipse((x - r, y - r * 0.5, x + r, y + r * 0.5), fill=(170, 30, 50))
                elif kind == "snow":
                    y = (y0 + sp * t) % h
                    x = x0 + math.sin(t * 1.5 + ph) * w * 0.015 - ox
                    d.ellipse((x - r * 0.5, y - r * 0.5, x + r * 0.5, y + r * 0.5), fill=(255, 255, 255))
                else:
                    y = (y0 - sp * 0.4 * t) % g
                    b = 0.5 + 0.5 * math.sin(t * 2 + ph)
                    c = int(120 + 120 * b)
                    d.ellipse((x0 - ox - r * 0.4, y - r * 0.4, x0 - ox + r * 0.4, y + r * 0.4), fill=(c, c - 30, 255))
        return draw
    screens = {"lab": [(0.06, 0.12, 0.46, 0.32)], "hospital": [(0.08, 0.2, 0.4, 0.36)],
               "mission_control": [(0.04, 0.1, 0.32, 0.3), (0.68, 0.1, 0.96, 0.3)], "classroom": []}
    if setting in screens and screens[setting]:
        rects = screens[setting]

        def draw(frame, t, ox):
            d = ImageDraw.Draw(frame)
            for k, (x0, y0, x1, y1) in enumerate(rects):
                X0, X1, Y0, Y1 = x0 * w - ox, x1 * w - ox, y0 * h, y1 * h
                u = ((t * 0.35 + k * 0.3) % 1)
                x = X0 + (X1 - X0) * u
                y = Y1 - (Y1 - Y0) * (0.5 + 0.35 * math.sin(u * 12 + k))
                d.line((x, Y0 + 4, x, Y1 - 4), fill=(60, 200, 150), width=max(1, int(w * 0.002)))
                rr = w * 0.007
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(160, 255, 210))
        return draw
    return None


class Layout:
    def __init__(self, w: int, h: int):
        self.w, self.h, self.vertical = w, h, h > w
        if self.vertical:
            # On a phone, YouTube covers the bottom fifth of a Short (title, channel, music) and the right edge from
            # the middle down (like, comment, share). So "you" stands with feet at 80% of the height, the big
            # icons fill the sky above (where only clouds were), the callout sits above them, and the captions
            # (pipeline: pop_y 0.50) go between the icons and the head. Until 6 Dec 2026: feet at 93%, icons a
            # quarter of the width at 43%.
            self.ground, self.fig_h, self.fig_x = 0.80, 0.235, 0.5
            self.props_y, self.callout_y = 0.335, 0.19
            self.props_x = [0.5], [0.29, 0.71]
            self.icon, self.icon2 = int(w * 0.36), int(w * 0.31)  # one icon / each of two
            # the first scene: the hook text fills the top, so its icons sit smaller, under it
            self.first_props_y, self.first_icon = 0.39, int(w * 0.26)
            self.others_x = [0.2, 0.77]
        else:
            self.ground, self.fig_h, self.fig_x = 0.9, 0.56, 0.27
            self.props_y, self.callout_y = 0.5, 0.2
            self.props_x = [0.74], [0.64, 0.86]  # people on the left half, icons on the right
            self.icon = self.icon2 = int(h * 0.3)
            self.first_props_y, self.first_icon = self.props_y, self.icon
            self.others_x = [0.1, 0.45]


def render_scene(scene: dict, duration: float, out: Path, w: int, h: int, seed: int, index: int,
                 bg_cache: dict) -> Path:
    """One scene as an mp4 at w x h, exactly `duration` seconds."""
    L = Layout(w, h)
    setting = scene.get("setting") or "void"
    key = (setting, w, h)
    if key not in bg_cache:
        bg_cache[key] = background(setting, int(w * 1.06), h, seed, L.ground, L.fig_x)
    bg = bg_cache[key]
    action = scene.get("action") or "stand"
    mood = scene.get("mood") or "neutral"
    props = [p for p in (scene.get("props") or []) if p in PROPS][:2]
    callout = " ".join(str(scene.get("callout") or "").split())[:24]
    others = max(0, min(2, int(scene.get("others") or 0)))
    rng = random.Random(seed * 100 + index)
    first = index == 0
    size = L.first_icon if first else (L.icon if len(props) <= 1 else L.icon2)
    icons = [icon(p, size) for p in props]
    props_y = L.first_props_y if first else L.props_y
    frames = max(1, round(duration * FPS))
    fig_h = int(L.fig_h * h)
    pan = (bg.width - w) * (0.0 if index % 2 else 1.0)  # alternate the drift direction scene to scene
    pan_end = (bg.width - w) - pan
    facing = 1 if L.vertical or action not in ("walk", "run") else 1
    x_start, x_end = L.fig_x, L.fig_x
    if action in ("walk", "run"):
        span = 0.22 if L.vertical else 0.12
        x_start, x_end = L.fig_x - span, L.fig_x + span
    other_spots = L.others_x[:others]
    other_cols = [(52, 44, 74), (36, 58, 76)]
    # the others react to what "you" is going through
    react = {"scared": ("shock", "scared"), "surprised": ("shock", "surprised"), "happy": ("cheer", "happy"),
             "sad": ("stand", "sad"), "angry": ("point", "angry")}
    other_poses = [react.get(mood, [("stand", "neutral"), ("think", "neutral"), ("point", "neutral")][(index + k) % 3])
                   for k in range(2)]
    amb = ambient(setting, bg.width, h, seed, L.ground)
    fade = int(scene.get("_fade") or 0)  # frames to fade in from dark (a new place)
    black = Image.new("RGB", (w, h), (8, 8, 14)) if fade else None

    ff = find_tool("ffmpeg")
    cmd = [ff, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-r", str(FPS), str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for f in range(frames):
            t = f / FPS
            u = f / max(1, frames - 1)
            ox = int(pan + (pan_end - pan) * u)
            frame = bg.crop((ox, 0, ox + w, h))
            if amb:
                amb(frame, t, ox)
            # supporting figures (behind "you")
            for k, sx in enumerate(other_spots):
                o_act, o_mood = other_poses[k]
                spr = figure(o_act, o_mood, t + k, int(fig_h * 0.88), facing=-1 if sx > 0.5 else 1,
                             body=other_cols[k % 2], blink_seed=index + k + 3)
                spr.paste_on(frame, int(sx * w - spr.width / 2), int(L.ground * h - spr.height))
            # you
            x = x_start + (x_end - x_start) * u
            spr = figure(action, mood, t, fig_h, facing=facing, blink_seed=index)
            spr.paste_on(frame, int(x * w - spr.width / 2), int(L.ground * h - spr.height))
            # icons pop in one after another, then float gently
            xs = L.props_x[0] if len(icons) <= 1 else L.props_x[1]
            for k, ic in enumerate(icons):
                appear = t - 0.15 - k * 0.25
                if appear <= 0:
                    continue
                sc = _ease_back(appear / 0.35)
                if sc <= 0.02:
                    continue
                isz = max(2, int(ic.width * sc))
                im = ic.resize((isz, isz), Image.BILINEAR) if isz != ic.width else ic
                cy = props_y * h + math.sin(t * 2.1 + k) * h * 0.008
                frame.paste(im, (int(xs[k] * w - isz / 2), int(cy - isz / 2)), im)
            # the callout
            if callout:
                ct = t - min(0.6, duration * 0.25)
                if ct > 0:
                    box = _callout(callout, ct, w if L.vertical else int(w * 0.7))
                    sc = _ease_back(ct / 0.3)
                    bw_, bh_ = max(2, int(box.width * sc)), max(2, int(box.height * sc))
                    im = box if (bw_, bh_) == box.size else box.resize((bw_, bh_), Image.BILINEAR)
                    cx = 0.5 if L.vertical else 0.72
                    frame.paste(im, (int(cx * w - bw_ / 2), int(L.callout_y * h - bh_ / 2)), im)
            if fade and f < fade:
                frame = Image.blend(black, frame, (f + 1) / (fade + 1))
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait(timeout=600) != 0:
            raise RuntimeError(f"FFmpeg couldn't encode animated scene {index}")
    finally:
        if proc.poll() is None:
            proc.kill()
    return out


def render_scenes(scenes: list[dict], spans: list[tuple[float, float]], workdir: Path, w: int, h: int, seed: int,
                  on_progress=None) -> list[Path]:
    """Every scene as an mp4, three at a time. Durations come from the voiceover's scene timings."""
    out_dir = workdir / "anim"
    out_dir.mkdir(parents=True, exist_ok=True)
    bg_cache: dict = {}
    for s in {sc.get("setting") or "void" for sc in scenes}:  # draw each place once, before the threads start
        bg_cache[(s, w, h)] = background(s, int(w * 1.06), h, seed, Layout(w, h).ground, Layout(w, h).fig_x)
    done = [0]
    for i, sc in enumerate(scenes):  # a quick fade in from dark whenever the story moves to a new place
        sc["_fade"] = 4 if i and (sc.get("setting") or "void") != (scenes[i - 1].get("setting") or "void") else 0

    def one(i: int) -> Path:
        a, b = spans[i]
        frames = max(1, round(b * FPS) - round(a * FPS))
        path = render_scene(scenes[i], frames / FPS, out_dir / f"scene_{i:03d}.mp4", w, h, seed, i, bg_cache)
        done[0] += 1
        if on_progress:
            on_progress(done[0] / len(scenes), f"Drawing scene {done[0]}/{len(scenes)}")
        return path

    with ThreadPoolExecutor(max_workers=3) as pool:
        paths = list(pool.map(one, range(len(scenes))))
    log.info("Drew %d animated scenes", len(paths))
    return paths


# ------------------------------------------------------------------ sound effects

def _whoosh(sr: int, rng) -> np.ndarray:
    n = int(sr * 0.45)
    noise = rng.standard_normal(n)
    # a band of noise that sweeps up and down: smoothed noise minus more-smoothed noise
    k1, k2 = 6, 40
    lo = np.convolve(noise, np.ones(k1) / k1, "same")
    lo2 = np.convolve(noise, np.ones(k2) / k2, "same")
    band = lo - lo2
    env = np.sin(np.linspace(0, math.pi, n)) ** 2
    return band * env * 0.5


def _pop(sr: int) -> np.ndarray:
    n = int(sr * 0.09)
    t = np.arange(n) / sr
    f = 520 + 900 * t / t[-1]
    wave_ = np.sin(2 * math.pi * np.cumsum(f) / sr)
    return wave_ * np.exp(-t * 38) * 0.45


def make_sfx(scenes: list[dict], spans: list[tuple[float, float]], total: float, path: Path) -> Path:
    """A sound-effects track as long as the video: a soft whoosh at each new scene and a pop when an icon or a
    callout appears, matching the animation's timing."""
    sr = 48000
    rng = np.random.default_rng(7)
    track = np.zeros(int(sr * (total + 1)), dtype=np.float32)

    def put(at: float, clip: np.ndarray, gain: float):
        i = int(at * sr)
        j = min(len(track), i + len(clip))
        if 0 <= i < j:
            track[i:j] += (clip[: j - i] * gain).astype(np.float32)

    pop = _pop(sr)
    for k, (scene, (a, b)) in enumerate(zip(scenes, spans)):
        if k:
            put(max(0.0, a - 0.2), _whoosh(sr, rng), 0.5)
        for j, p in enumerate([p for p in (scene.get("props") or []) if p in PROPS][:2]):
            put(a + 0.15 + j * 0.25 + 0.05, pop, 0.6)
        if scene.get("callout"):
            put(a + min(0.6, (b - a) * 0.25), pop, 0.7)
    peak = float(np.max(np.abs(track))) or 1.0
    track = np.clip(track / max(peak, 1.0), -1, 1)
    pcm = (track * 32767 * 0.7).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path
