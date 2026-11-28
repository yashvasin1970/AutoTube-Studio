"""Thumbnail generator (Pillow): video frame + contrast boost + big outlined text."""
from __future__ import annotations

import re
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


# Thumbnail layouts (7 Dec 2026: a channel check found all 20 covers in one layout, which reads as mass produced).
# "highlight" is the original: big white capitals on a darkened photo, the punchline on an accent box.
LAYOUTS = ("highlight", "band", "tag", "outline", "panel")
# Accent colours to rotate through (the config's accent_color is one of them).
ACCENTS = ("#FFD400", "#FF3B30", "#00C2FF", "#7CFF4F", "#FF8A00")


def _photo(base: Path | None, size: tuple[int, int]) -> Image.Image:
    if base and Path(base).exists():
        img = ImageOps.fit(Image.open(base).convert("RGB"), size, Image.Resampling.LANCZOS)
    else:
        img = _gradient(size)
    img = ImageEnhance.Contrast(img).enhance(1.15)
    img = ImageEnhance.Color(img).enhance(1.25)
    return img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))  # crisp at phone size


def _ink(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Text colour that reads on that background: near-black on light colours, white on dark ones."""
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return (15, 15, 15) if lum > 150 else (255, 255, 255)


def _fit(lines: list[str], font_path: Path | None, box_w: int, box_h: int, start: int,
         spacing: float = 1.05) -> ImageFont.FreeTypeFont:
    """The biggest font (from `start` px down) at which the lines fit the box."""
    size_px = start
    while size_px > 24:
        font = _font(font_path, size_px)
        widest = max(font.getbbox(line)[2] - font.getbbox(line)[0] for line in lines)
        if widest <= box_w and int(size_px * spacing) * len(lines) <= box_h:
            return font
        size_px -= 4
    return _font(font_path, size_px)


def _wrap(words: str, width: int, max_lines: int) -> list[str]:
    """Lines of about `width` characters, never cutting a word and never dropping one: the lines get longer until
    they fit in max_lines."""
    while True:
        lines = textwrap.wrap(words, width=width, break_long_words=False, break_on_hyphens=False) or [words]
        if len(lines) <= max_lines or width > len(words):
            return lines
        width += 1


def _split(words: str) -> tuple[str, str]:
    """"BRAHMOS: HARD TO STOP" -> ("BRAHMOS", "HARD TO STOP"); "PRALAY DODGES RADAR" -> ("PRALAY", "DODGES RADAR")."""
    if ":" in words:
        head, _, rest = words.partition(":")
        if head.strip() and rest.strip():
            return head.strip(), rest.strip()
    parts = words.split()
    return (parts[0], " ".join(parts[1:])) if len(parts) > 1 else ("", words)


def _shade(img: Image.Image, box: tuple[int, int, int, int], strength: int, axis: str) -> Image.Image:
    """Darken a region of the picture, fading out along `axis` ("up": strongest at the bottom, "down": at the top,
    "right": at the left), so text over it reads without darkening the whole photo."""
    w, h = img.size
    x0, y0, x1, y1 = box
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    if axis in ("up", "down"):
        span = max(1, y1 - y0)
        for y in range(y0, y1):
            t = (y - y0) / span if axis == "up" else 1 - (y - y0) / span
            md.line([(x0, y), (x1, y)], fill=int(strength * t ** 1.2))
    else:
        span = max(1, x1 - x0)
        for x in range(x0, x1):
            md.line([(x, y0), (x, y1)], fill=int(strength * (1 - (x - x0) / span) ** 1.2))
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, mask)


def _outlined(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font, fill, stroke: int) -> None:
    x, y = xy
    draw.text((x + stroke, y + stroke), text, font=font, fill=(0, 0, 0))  # drop shadow
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))


def _two_tone(draw, x: int, y: int, line: str, font, accent_rgb, stroke: int, last: bool, accent_words: int) -> None:
    """One line of white outlined text whose last `accent_words` words (on the last line) are in the accent colour."""
    words = line.split()
    if not last or accent_words <= 0 or len(words) <= accent_words:
        _outlined(draw, (x, y), line, font, accent_rgb if last and len(words) <= accent_words else (255, 255, 255),
                  stroke)
        return
    head = " ".join(words[:-accent_words]) + " "
    _outlined(draw, (x, y), head, font, (255, 255, 255), stroke)
    _outlined(draw, (x + int(draw.textlength(head, font=font)), y), " ".join(words[-accent_words:]), font,
              accent_rgb, stroke)


def make_thumbnail(base: Path | None, text: str, out: Path, *, font_path: Path | None,
                   accent: str = "#FFD400", size: tuple[int, int] = (1280, 720), layout: str = "highlight") -> Path:
    """The cover: the picture with the text in one of LAYOUTS (unknown names fall back to "highlight")."""
    if layout in ("band", "tag", "outline", "panel"):
        img = {"band": _band, "tag": _tag, "outline": _outline_layout, "panel": _panel}[layout](
            base, " ".join(text.upper().split()) or "WATCH THIS", font_path, _hex(accent), size)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, "JPEG", quality=90, optimize=True)
        return out
    w, h = size
    img = _vignette(_photo(base, size))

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
    lines = _wrap(words, 11 if not vertical else 10, 3)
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


def _band(base, words: str, font_path, accent_rgb, size) -> Image.Image:
    """The photo nearly as it is, with the text on a dark strip: at the bottom of a wide cover, near the top of a
    tall one (the bottom of a Short is under YouTube's buttons). The last word is in the accent colour."""
    w, h = size
    img = _vignette(_photo(base, size), strength=90)
    vertical = h > w
    band_h = int(h * (0.22 if vertical else 0.32))
    top = int(h * 0.08) if vertical else h - band_h
    lines = [words]  # one line when it can be big enough, else two
    font = _fit(lines, font_path, int(w * 0.92), int(band_h * 0.8), int(band_h * 0.7))
    if font.size < band_h * 0.5:
        lines = _wrap(words, 12 if vertical else 16, 2)
        font = _fit(lines, font_path, int(w * 0.92), int(band_h * 0.76), int(band_h * 0.56))
    strip = Image.new("RGB", (w, band_h), (10, 12, 18))
    img.paste(Image.blend(img.crop((0, top, w, top + band_h)), strip, 0.82), (0, top))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, top, w, top + max(6, h // 120)], fill=accent_rgb)  # a thin accent rule on the strip's edge
    line_h = int(font.size * 1.05)
    y = top + (band_h - line_h * len(lines)) // 2 + max(3, h // 200)
    stroke = max(2, font.size // 16)
    for i, line in enumerate(lines):
        x = (w - int(draw.textlength(line, font=font))) // 2
        _two_tone(draw, x, y + i * line_h, line, font, accent_rgb, stroke, i == len(lines) - 1, 1)
    return img


def _tag(base, words: str, font_path, accent_rgb, size) -> Image.Image:
    """The subject's name on an accent tag, the rest big and outlined, over a photo darkened only behind the text."""
    w, h = size
    vertical = h > w
    name, rest = _split(words)
    img = _vignette(_photo(base, size), strength=100)
    lines = _wrap(rest, 10 if vertical else 12, 3)
    if vertical:
        img = _shade(img, (0, 0, w, int(h * 0.5)), 200, "down")
        main_box = (int(w * 0.06), int(h * 0.16), int(w * 0.88), int(h * 0.26))
    else:
        img = _shade(img, (0, int(h * 0.3), w, h), 210, "up")
        main_box = (int(w * 0.05), int(h * 0.42), int(w * 0.75), int(h * 0.5))
    draw = ImageDraw.Draw(img)
    font = _fit(lines, font_path, main_box[2], main_box[3], int(h * (0.1 if vertical else 0.24)))
    line_h = int(font.size * 1.02)
    stroke = max(3, font.size // 12)
    y = main_box[1] if vertical else h - int(h * 0.07) - line_h * len(lines)
    if name:
        tag_font = _fit([name], font_path, int(w * 0.7), int(h * 0.1), int(font.size * 0.55))
        tx, pad = main_box[0], max(10, tag_font.size // 4)
        ty = (int(h * 0.07) if vertical else y - tag_font.size - 3 * pad)
        l, t, r, b = draw.textbbox((tx, ty), name, font=tag_font)
        draw.rounded_rectangle([l - pad, t - pad, r + pad, b + pad], radius=pad, fill=accent_rgb)
        draw.text((tx, ty), name, font=tag_font, fill=_ink(accent_rgb))
        if vertical:
            y = max(y, b + 2 * pad)
    for i, line in enumerate(lines):
        _outlined(draw, (main_box[0], y + i * line_h), line, font, (255, 255, 255), stroke)
    return img


def _outline_layout(base, words: str, font_path, accent_rgb, size) -> Image.Image:
    """Big centred text with a thick outline and no box, the last word filled with the accent colour; only a soft
    shade behind the text."""
    w, h = size
    vertical = h > w
    img = _vignette(_photo(base, size), strength=110)
    lines = _wrap(words, 10 if vertical else 14, 3)
    if vertical:
        box = (int(w * 0.92), int(h * 0.3))
        img = _shade(img, (0, 0, w, int(h * 0.48)), 170, "down")
    else:
        box = (int(w * 0.9), int(h * 0.5))
        img = _shade(img, (0, int(h * 0.35), w, h), 180, "up")
    draw = ImageDraw.Draw(img)
    font = _fit(lines, font_path, box[0], box[1], int(h * (0.11 if vertical else 0.22)))
    line_h = int(font.size * 1.02)
    stroke = max(5, font.size // 9)
    y0 = int(h * 0.08) if vertical else h - int(h * 0.08) - line_h * len(lines)
    for i, line in enumerate(lines):
        x = (w - int(draw.textlength(line, font=font))) // 2
        _two_tone(draw, x, y0 + i * line_h, line, font, accent_rgb, stroke, i == len(lines) - 1, 1)
    return img


def _panel(base, words: str, font_path, accent_rgb, size) -> Image.Image:
    """A solid dark panel with the text (left of a wide cover, top of a tall one) and the photo, undarkened, beside
    it: the machine itself shows clearly."""
    w, h = size
    vertical = h > w
    img = Image.new("RGB", size, (12, 14, 22))
    if vertical:
        panel = int(h * 0.36)
        img.paste(_photo(base, (w, h - panel)), (0, panel))
        text_box = (int(w * 0.07), int(h * 0.06), int(w * 0.86), int(panel * 0.8))
        rule = [0, panel - max(6, h // 160), w, panel]
    else:
        panel = int(w * 0.42)
        img.paste(_photo(base, (w - panel, h)), (panel, 0))
        text_box = (int(w * 0.04), 0, int(panel * 0.88), int(h * 0.8))
        rule = [panel - max(6, w // 160), 0, panel, h]
    draw = ImageDraw.Draw(img)
    draw.rectangle(rule, fill=accent_rgb)
    lines = _wrap(words, 10 if vertical else 9, 4)
    font = _fit(lines, font_path, text_box[2], text_box[3], int(h * (0.09 if vertical else 0.2)))
    line_h = int(font.size * 1.04)
    y0 = text_box[1] + (text_box[3] - line_h * len(lines)) // 2 if vertical else (h - line_h * len(lines)) // 2
    for i, line in enumerate(lines):
        last = i == len(lines) - 1 and len(lines) > 1
        draw.text((text_box[0], y0 + i * line_h), line, font=font, fill=accent_rgb if last else (255, 255, 255))
    return img


# ---------------------------------------------------------------- "X vs Y" split-screen covers

_VS = re.compile(r"^\s*(.+?)\s+(?:vs\.?|versus)\s+(.+?)\s*(?:[:?!|–—]|\s-\s|$)", re.I)


def versus_names(title: str) -> tuple[str, str] | None:
    """The two things an "X vs Y: ..." title compares ("BrahMos", "Tomahawk"), or None."""
    m = _VS.match(title or "")
    if not m:
        return None
    a, b = (" ".join(s.strip(" '\"").split()) for s in m.groups())
    if not a or not b or len(a.split()) > 4 or len(b.split()) > 4 or a.lower() == b.lower():
        return None
    return a, b


def _mark(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, good: bool) -> None:
    """A green tick or a red cross in a circle, drawn as shapes (fonts often lack the symbols)."""
    draw.ellipse([cx - r + 5, cy - r + 7, cx + r + 5, cy + r + 7], fill=(0, 0, 0))  # shadow
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(22, 163, 74) if good else (220, 38, 38),
                 outline=(255, 255, 255), width=max(4, r // 9))
    lw = max(6, r // 4)
    if good:
        pts = [(cx - r * 0.45, cy + r * 0.02), (cx - r * 0.1, cy + r * 0.38), (cx + r * 0.5, cy - r * 0.35)]
        draw.line(pts, fill=(255, 255, 255), width=lw, joint="curve")
    else:
        d = r * 0.4
        draw.line([(cx - d, cy - d), (cx + d, cy + d)], fill=(255, 255, 255), width=lw)
        draw.line([(cx - d, cy + d), (cx + d, cy - d)], fill=(255, 255, 255), width=lw)


def _fit_text(text: str, font_path: Path | None, max_w: int, start: int) -> ImageFont.FreeTypeFont:
    size = start
    while size > 20:
        font = _font(font_path, size)
        box = font.getbbox(text)
        if box[2] - box[0] <= max_w:
            return font
        size -= 4
    return _font(font_path, size)


def make_versus_thumbnail(first: Path | None, second: Path | None, names: tuple[str, str], out: Path, *,
                          font_path: Path | None, accent: str = "#FFD400", winner: str = "",
                          size: tuple[int, int] = (1280, 720)) -> Path:
    """A split-screen cover: one picture per side (left/right, or top/bottom on a tall cover), each named, a "VS"
    badge where they meet, and, when the video has a clear answer, a green tick on the winner and a red cross on
    the other."""
    w, h = size
    tall = h > w
    half = (w, h // 2) if tall else (w // 2, h)
    img = Image.new("RGB", size)
    for k, (pic, name) in enumerate(zip((first, second), names)):
        part = ImageOps.fit(Image.open(pic).convert("RGB"), half, Image.Resampling.LANCZOS) \
            if pic and Path(pic).exists() else _gradient(half)
        part = ImageEnhance.Contrast(part).enhance(1.15)
        part = ImageEnhance.Color(part).enhance(1.25)
        part = _vignette(part.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2)), 110)
        pw, ph = half
        # Each name goes on the outer edge of its side (a tall cover's top name at the top), away from the VS badge
        at_top = tall and k == 0
        shade = Image.new("L", half, 0)  # darken where the name goes
        sd = ImageDraw.Draw(shade)
        span = int(ph * 0.45)
        for d in range(span):
            y = d if at_top else ph - 1 - d
            sd.line([(0, y), (pw, y)], fill=int(215 * (1 - d / span) ** 1.3))
        part = Image.composite(Image.new("RGB", half, (0, 0, 0)), part, shade)
        pd = ImageDraw.Draw(part)
        label = " ".join(name.upper().split())
        font = _fit_text(label, font_path, int(pw * 0.86), int(min(pw, ph) * (0.2 if tall else 0.17)))
        box = pd.textbbox((0, 0), label, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
        stroke = max(4, font.size // 11)
        x = (pw - tw) // 2 - box[0]
        y = (int(ph * 0.07) if at_top else ph - th - int(ph * 0.07)) - box[1]
        pd.text((x + stroke, y + stroke), label, font=font, fill=(0, 0, 0))
        pd.text((x, y), label, font=font, fill=(255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0))
        img.paste(part, (0, k * (h // 2)) if tall else (k * (w // 2), 0))
    draw = ImageDraw.Draw(img)
    bar = max(8, min(w, h) // 80)  # the dividing line
    if tall:
        draw.rectangle([0, h // 2 - bar // 2 - 3, w, h // 2 + bar // 2 + 3], fill=(0, 0, 0))
        draw.rectangle([0, h // 2 - bar // 2, w, h // 2 + bar // 2], fill=(255, 255, 255))
    else:
        draw.rectangle([w // 2 - bar // 2 - 3, 0, w // 2 + bar // 2 + 3, h], fill=(0, 0, 0))
        draw.rectangle([w // 2 - bar // 2, 0, w // 2 + bar // 2, h], fill=(255, 255, 255))
    if winner in ("first", "second"):  # the answer at a glance, like a before/after
        r = int(min(w, h) * (0.085 if tall else 0.1))
        for k in range(2):
            if tall:  # on the right, either side of the dividing line (the names are at the outer edges)
                cx = w - r - int(w * 0.05)
                cy = h // 2 - r - int(h * 0.03) if k == 0 else h // 2 + r + int(h * 0.03)
            else:
                cx, cy = k * (w // 2) + w // 4, r + int(h * 0.06)
            _mark(draw, cx, cy, r, good=(k == 0) == (winner == "first"))
    r = int(min(w, h) * 0.12)  # the VS badge where the two sides meet
    cx, cy = w // 2, h // 2
    draw.ellipse([cx - r + 6, cy - r + 8, cx + r + 6, cy + r + 8], fill=(0, 0, 0))
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_hex(accent), outline=(0, 0, 0), width=max(5, r // 10))
    font = _font(font_path, int(r * 0.95))
    box = draw.textbbox((0, 0), "VS", font=font)
    draw.text((cx - (box[2] + box[0]) // 2, cy - (box[3] + box[1]) // 2), "VS", font=font, fill=(15, 15, 15))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90, optimize=True)
    return out
