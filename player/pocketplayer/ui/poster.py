"""Drawing primitives for the poster style: giant cropped type, ink layers,
progress filling the letters, additive overprint and a print-like dither.
"""

from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw

from . import theme

W = H = 128
BAYER4 = [
    [0, 8, 2, 10],
    [12, 4, 14, 6],
    [3, 11, 1, 9],
    [15, 7, 13, 5],
]


def canvas() -> Image.Image:
    return Image.new("RGB", (W, H), theme.PAPER)


def dim(color, k: float = 0.3):
    return tuple(int(c * k) for c in color)


def mix(a, b, k: float):
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def screen(a: Image.Image, b: Image.Image) -> Image.Image:
    """Additive-looking overprint: overlapping inks glow brighter, like light."""
    return ImageChops.screen(a, b)


def layer(mask: Image.Image, color) -> Image.Image:
    return Image.composite(Image.new("RGB", mask.size, color), Image.new("RGB", mask.size, 0), mask)


def text_mask(text: str, fnt, xy, size=(W, H), anchor="ls") -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).text(xy, text, font=fnt, fill=255, anchor=anchor)
    return m


def width(text: str, fnt) -> int:
    return int(fnt.getlength(text))


def poster_lines(text: str, font_name: str, box_w: int = W, max_lines: int = 3,
                 sizes=(60, 52, 46, 40, 34, 30, 26, 22), bleed: float = 1.22):
    """Choose a size and split words into lines for giant type.

    Lines may run past the edge by up to ``bleed`` (cropping is part of the
    look) but no further. Returns (font, lines).
    """
    words = text.split()
    fnt = None
    lines: list[str] = []
    for size in sizes:
        fnt = theme.font(font_name, size)
        lines, cur = [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if cur and width(trial, fnt) > box_w * bleed:
                lines.append(cur)
                cur = w
            else:
                cur = trial
        if cur:
            lines.append(cur)
        if len(lines) <= max_lines and all(width(l, fnt) <= box_w * bleed for l in lines):
            return fnt, lines
    return fnt, lines[:max_lines]


def filled_lines(lines, fnt, x: int, baselines, inks, progress: float,
                 dim_k: float = 0.28, size=(W, H)) -> Image.Image:
    """Giant lines in alternating inks; the read part of the text is lit,
    the rest is dim. Lines are screen-blended so overlaps glow."""
    widths = [min(width(l, fnt), size[0] - x) for l in lines]
    total = sum(widths) or 1
    lit = progress * total
    out = Image.new("RGB", size, 0)
    for i, (line, base) in enumerate(zip(lines, baselines)):
        ink = inks[i % len(inks)]
        m = text_mask(line, fnt, (x, base), size)
        cut = x + max(0, min(widths[i], lit))
        lit -= widths[i]
        full = layer(m, ink)
        low = layer(m, dim(ink, dim_k))
        split = Image.new("L", size, 0)
        if cut > x:
            ImageDraw.Draw(split).rectangle((0, 0, int(cut) - 1, size[1]), fill=255)
        out = screen(out, Image.composite(full, low, split))
    return out


def ellipsize(text: str, fnt, max_w: int) -> str:
    if width(text, fnt) <= max_w:
        return text
    while text and width(text + "…", fnt) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def dither3(img: Image.Image, dark, light, size=(W, H)) -> Image.Image:
    """Cover as a two-ink print on black: 3 levels with a 4x4 ordered dither."""
    g = img.convert("L").resize(size, Image.BILINEAR)
    px = g.load()
    out = Image.new("RGB", size, 0)
    po = out.load()
    for y in range(size[1]):
        row = BAYER4[y & 3]
        for x in range(size[0]):
            v = px[x, y] / 255 * 2           # 0..2
            level = int(v)
            frac = v - level
            if frac * 16 > row[x & 3] + 0.5:
                level += 1
            if level >= 2:
                po[x, y] = light
            elif level == 1:
                po[x, y] = dark
    return out


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


def shift(img: Image.Image, dx: int, dy: int) -> Image.Image:
    """Burn-in protection: move the whole picture by a pixel or two."""
    if not dx and not dy:
        return img
    out = Image.new(img.mode, img.size, 0)
    out.paste(img, (dx, dy))
    return out


ICONS = {"◀": "back", "▶": "next", "‖": "pause"}


def _icon_w(fnt) -> int:
    return max(5, int(fnt.size * 0.55))


def icon_text_width(text: str, fnt) -> int:
    w = 0
    for part in _split_icons(text):
        w += _icon_w(fnt) if part in ICONS else width(part, fnt)
    return w


def _split_icons(text: str):
    buf = ""
    for ch in text:
        if ch in ICONS:
            if buf:
                yield buf
                buf = ""
            yield ch
        else:
            buf += ch
    if buf:
        yield buf


def icon_text(d: ImageDraw.ImageDraw, xy, text: str, fnt, fill, anchor: str = "ls") -> None:
    """Text where ◀ ▶ ‖ are drawn as shapes (UI fonts rarely carry them).

    Supports anchors 'ls', 'ms' and 'rs' (baseline anchored).
    """
    x, y = xy
    total = icon_text_width(text, fnt)
    if anchor[0] == "m":
        x -= total / 2
    elif anchor[0] == "r":
        x -= total
    cap = fnt.getbbox("Н", anchor="ls")[1]          # negative: cap height above baseline
    top, bottom = y + cap, y
    for part in _split_icons(text):
        if part in ICONS:
            w = _icon_w(fnt)
            pad = 1
            if part == "◀":
                d.polygon([(x + w - pad, top), (x + w - pad, bottom), (x + pad, (top + bottom) / 2)], fill=fill)
            elif part == "▶":
                d.polygon([(x + pad, top), (x + pad, bottom), (x + w - pad, (top + bottom) / 2)], fill=fill)
            else:
                bw = max(1, w // 4)
                d.rectangle((x + pad, top, x + pad + bw, bottom), fill=fill)
                d.rectangle((x + w - pad - bw, top, x + w - pad, bottom), fill=fill)
            x += w
        else:
            d.text((x, y), part, font=fnt, fill=fill, anchor="ls")
            x += width(part, fnt)


def padlock(d: ImageDraw.ImageDraw, x: int, y: int, s: int, body, shackle=None, keyhole=(0, 0, 0)) -> None:
    """Geometric padlock, s = body width."""
    shackle = shackle or body
    t = max(3, s // 6)
    sx0, sx1 = x + s * 0.2, x + s * 0.8
    d.arc((sx0, y, sx1, y + (sx1 - sx0)), 180, 360, fill=shackle, width=t)
    mid = y + (sx1 - sx0) / 2
    body_top = y + s * 0.5
    d.rectangle((sx0, mid, sx0 + t - 1, body_top), fill=shackle)
    d.rectangle((sx1 - t + 1, mid, sx1, body_top), fill=shackle)
    d.rectangle((x, body_top, x + s, body_top + s * 0.72), fill=body)
    if keyhole is not None:
        cx, cy = x + s / 2, body_top + s * 0.3
        r = max(2, s // 12)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=keyhole)
        d.rectangle((cx - r / 2, cy, cx + r / 2, cy + s * 0.2), fill=keyhole)
