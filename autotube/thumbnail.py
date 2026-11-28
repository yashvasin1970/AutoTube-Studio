"""Thumbnail generator (Pillow): video frame + contrast boost + big outlined text."""
from __future__ import annotations

import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

WINDOWS_FONTS = [r"C:\Windows\Fonts\impact.ttf", r"C:\Windows\Fonts\ariblk.ttf", r"C:\Windows\Fonts\arialbd.ttf"]


def _font(path: Path | None, size: int) -> ImageFont.FreeTypeFont:
    for candidate in ([str(path)] if path else []) + WINDOWS_FONTS:
        try:
            if candidate and Path(candidate).exists():
                return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)) if len(c) == 6 else (255, 212, 0)


def _vignette(img: Image.Image, strength: int = 150) -> Image.Image:
    """Darken the corners and edges a little, which pulls the eye to the middle (and the text)."""
    w, h = img.size
    small = Image.new("L", (64, 64), 0)
    px = small.load()
    for y in range(64):
        for x in range(64):
            d = (((x - 31.5) / 31.5) ** 2 + ((y - 31.5) / 31.5) ** 2) ** 0.5
            px[x, y] = int(strength * max(0.0, min(1.0, (d - 0.55) / 0.85)) ** 1.5)
    mask = small.resize((w, h), Image.Resampling.BICUBIC)
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, mask)


def _gradient(size: tuple[int, int]) -> Image.Image:
    w, h = size
    top, bottom = (20, 30, 60), (10, 90, 120)
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        draw.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img


def make_thumbnail(base: Path | None, text: str, out: Path, *, font_path: Path | None,
                   accent: str = "#FFD400", size: tuple[int, int] = (1280, 720)) -> Path:
    w, h = size
    if base and Path(base).exists():
        img = ImageOps.fit(Image.open(base).convert("RGB"), size, Image.Resampling.LANCZOS)
    else:
        img = _gradient(size)
    img = ImageEnhance.Contrast(img).enhance(1.15)
    img = ImageEnhance.Color(img).enhance(1.25)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))  # crisp at phone size
    img = _vignette(img)

    vertical = h > w
    shade = Image.new("L", size, 0)
    sd = ImageDraw.Draw(shade)
    if vertical:  # darken the top third where the text goes
        for y in range(int(h * 0.55)):
            sd.line([(0, y), (w, y)], fill=int(190 * (1 - y / (h * 0.55))))
    else:  # darken the left side where the text goes
        for x in range(int(w * 0.75)):
            sd.line([(x, 0), (x, h)], fill=int(200 * (1 - x / (w * 0.75)) ** 1.2))
    img = Image.composite(Image.new("RGB", size, (0, 0, 0)), img, shade)

    words = " ".join(text.upper().split()) or "WATCH THIS"
    lines = textwrap.wrap(words, width=11 if not vertical else 10)[:3]
    box_w = int(w * (0.88 if vertical else 0.6))
    box_h = int(h * (0.36 if vertical else 0.78))

    size_px = int(h * (0.12 if vertical else 0.3))
    while size_px > 24:
        font = _font(font_path, size_px)
        widths = [font.getbbox(line)[2] - font.getbbox(line)[0] for line in lines]
        line_h = int(size_px * 1.05)
        if max(widths) <= box_w and line_h * len(lines) <= box_h:
            break
        size_px -= 4
    font = _font(font_path, size_px)
    line_h = int(size_px * 1.05)
    total_h = line_h * len(lines)
    x0 = int(w * 0.06)
    y0 = int(h * 0.07) if vertical else (h - total_h) // 2
    draw = ImageDraw.Draw(img)
    accent_rgb = _hex(accent)
    stroke = max(4, size_px // 11)
    for i, line in enumerate(lines):
        y = y0 + i * line_h
        if i == len(lines) - 1 and len(lines) > 1:
            # The punchline sits on a solid accent box in dark text, like a highlighter: it reads at a glance.
            left, top, right, bottom = draw.textbbox((x0, y), line, font=font)
            pad = max(8, size_px // 9)
            draw.rounded_rectangle([left - pad + 6, top - pad + 6, right + pad + 6, bottom + pad + 6],
                                   radius=pad, fill=(0, 0, 0))  # shadow under the box
            draw.rounded_rectangle([left - pad, top - pad, right + pad, bottom + pad], radius=pad, fill=accent_rgb)
            draw.text((x0, y), line, font=font, fill=(15, 15, 15))
            continue
        draw.text((x0 + stroke, y + stroke), line, font=font, fill=(0, 0, 0))  # drop shadow
        draw.text((x0, y), line, font=font, fill=(255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90, optimize=True)
    return out
