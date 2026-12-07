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


VOWELS = set("аеёиоуыэюяaeiouy")
_NO_LINE_START = set("ьъй")
_STOPS = set("бгдкпт")          # stop + р starts a syllable: за-гру-жа-юсь, ме-тро


def _onset(c1: str, c2: str) -> bool:
    return c1 in _STOPS and c2 == "р"


def hyphen_points(word: str) -> list[int]:
    """Where a word may break: both parts keep a vowel and two letters, no part
    starts with ь/ъ/й, a consonant stays with the vowel after it, and two
    consonants after a vowel are not split from it (из-бран-ном, Испол-нители),
    except a stop + р, which is never split and may start the line (Переза-гружаюсь)."""
    low = word.casefold()
    out = []
    for i in range(2, len(word) - 1):
        left, right = low[:i], low[i:]
        if not (left[-1].isalpha() and right[0].isalpha()) or right[0] in _NO_LINE_START:
            continue
        if not (VOWELS & set(left) and VOWELS & set(right)):
            continue
        a, b = left[-1], right[0]
        if a not in VOWELS and b in VOWELS:            # C|V
            continue
        if a not in VOWELS and _onset(a, b):           # з-аг|ру: keep «гр» together
            continue
        if a in VOWELS and b not in VOWELS and len(right) > 1 and right[1] not in VOWELS \
                and right[1] not in _NO_LINE_START and not _onset(b, right[1]):    # V|CC
            continue
        out.append(i)
    return out


class _Tail(str):
    """The second half of a hyphenated word: never hyphenated again."""


def _break(words, fnt, limit: float, hyphenate: bool) -> list[str] | None:
    lines, cur = [], ""
    todo = list(words)
    while todo:
        w = todo.pop(0)
        trial = (cur + " " + w).strip()
        if width(trial, fnt) <= limit:
            cur = trial
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if width(w, fnt) <= limit:
            cur = w
            continue
        if not hyphenate or isinstance(w, _Tail):
            return None
        cut = [i for i in hyphen_points(w)
               if width(w[:i] + "-", fnt) <= limit and width(w[i:], fnt) <= limit]
        if not cut:
            return None
        i = cut[-1]
        lines.append(w[:i] + "-")
        todo.insert(0, _Tail(w[i:]))
    if cur or not lines:
        lines.append(cur)
    return lines


def _forced(words, fnt, limit: float) -> list[str]:
    """Last resort: greedy lines, a word too wide even when hyphenated is cut with «…»."""
    lines, cur = [], ""
    for w in words:
        if width(w, fnt) > limit:
            parts = _break([w], fnt, limit, True) or [_ellipsis_line(w, fnt, limit)]
        else:
            parts = [w]
        for part in parts:
            trial = (cur + " " + part).strip()
            if cur and width(trial, fnt) > limit:
                lines.append(cur)
                cur = part
            else:
                cur = trial
    if cur or not lines:
        lines.append(cur)
    return lines


def _ellipsis_line(line: str, fnt, limit: float) -> str:
    line = line.rstrip("-")
    while line and width(line + "…", fnt) > limit:
        line = line[:-1]
    return line.rstrip(" ,.;:-") + "…"


def poster_lines(text: str, font_name: str, box_w: int = W, max_lines=3,
                 sizes=(60, 52, 46, 40, 34, 30, 26, 22), bleed: float = 1.22,
                 hyphen_below: int = 20):
    """Choose a size and split words into lines for giant type.

    Lines may run past the edge by up to ``bleed`` (cropping is part of the
    look) but no further. ``max_lines`` is a number or a function of the size.
    Long single words get hyphenated when unbroken text would need a size
    under ``hyphen_below``. If nothing fits, the last line ends with «…»:
    words are never dropped silently. Returns (font, lines).
    """
    words = text.split() or [""]
    limit = box_w * bleed
    cap = max_lines if callable(max_lines) else (lambda size: max_lines)

    def first_fit(hyphenate):
        for size in sizes:
            fnt = theme.font(font_name, size)
            lines = _break(words, fnt, limit, hyphenate)
            if lines is not None and len(lines) <= cap(size):
                return fnt, lines
        return None

    plain = first_fit(False)
    if plain and plain[0].size >= hyphen_below:
        return plain
    hyph = first_fit(True)
    if hyph and (plain is None or hyph[0].size > plain[0].size):
        return hyph
    if plain:
        return plain
    fnt = theme.font(font_name, sizes[-1])
    n = max(1, cap(sizes[-1]))
    lines = _break(words, fnt, limit, True) or _forced(words, fnt, limit)
    if len(lines) > n:
        lines = lines[:n - 1] + [_ellipsis_line(lines[n - 1], fnt, limit)]
    elif width(lines[-1], fnt) > limit:
        lines[-1] = _ellipsis_line(lines[-1], fnt, limit)
    return fnt, lines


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
        if int(cut) > 0:             # x can be negative (text bleeds off the left edge)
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


def _icon_w(fnt, part: str = "") -> int:
    if part == "‖":
        return max(8, int(fnt.size * 0.75))     # two bars must not merge into one
    return max(5, int(fnt.size * 0.55))


def icon_text_width(text: str, fnt) -> int:
    w = 0
    for part in _split_icons(text):
        w += _icon_w(fnt, part) if part in ICONS else width(part, fnt)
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
            w = _icon_w(fnt, part)
            pad = 1
            if part == "◀":
                d.polygon([(x + w - pad, top), (x + w - pad, bottom), (x + pad, (top + bottom) / 2)], fill=fill)
            elif part == "▶":
                d.polygon([(x + pad, top), (x + pad, bottom), (x + w - pad, (top + bottom) / 2)], fill=fill)
            else:
                bw = max(2, (w - 2 * pad) // 3)
                gap = max(2, w - 2 * pad - 2 * bw)
                d.rectangle((x + pad, top, x + pad + bw - 1, bottom), fill=fill)
                d.rectangle((x + pad + bw + gap, top, x + pad + 2 * bw + gap - 1, bottom), fill=fill)
            x += w
        else:
            d.text((x, y), part, font=fnt, fill=fill, anchor="ls")
            x += width(part, fnt)


def tiny_lock(d: ImageDraw.ImageDraw, x: int, y: int, color) -> None:
    """7x10 pixel padlock for the status row (the big one turns into a blob this small)."""
    d.rectangle((x + 1, y, x + 5, y + 4), outline=color)
    d.rectangle((x, y + 4, x + 6, y + 9), fill=color)


_WIFI = (".#######.", "#.......#", "..#####..", ".#.....#.", "...###...", "....#....", "....#....")


def tiny_wifi(d: ImageDraw.ImageDraw, x: int, y: int, color) -> None:
    """9x7 pixel Wi-Fi fan for the status row, drawn per pixel to stay crisp."""
    for j, row in enumerate(_WIFI):
        for i, c in enumerate(row):
            if c == "#":
                d.point((x + i, y + j), fill=color)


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
