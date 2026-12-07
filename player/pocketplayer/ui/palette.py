"""Two inks from a cover image, tuned to glow well on a black OLED."""

from __future__ import annotations

import colorsys

from PIL import Image


def _boost(rgb, min_light=0.55, min_sat=0.55):
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    l = max(l, min_light)
    l = min(l, 0.72)
    s = max(s, min_sat) if s > 0.08 else s
    return tuple(int(round(c * 255)) for c in colorsys.hls_to_rgb(h, l, s))


def _hue_dist(a, b) -> float:
    ha = colorsys.rgb_to_hsv(*(c / 255 for c in a))[0]
    hb = colorsys.rgb_to_hsv(*(c / 255 for c in b))[0]
    d = abs(ha - hb)
    return min(d, 1 - d)


def inks_from_cover(img: Image.Image) -> tuple | None:
    """Pick the two most vivid, mutually distinct colours of the cover."""
    small = img.convert("RGB").resize((48, 48))
    q = small.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[:24]
    counts = sorted(q.getcolors(), reverse=True)
    cands = []
    for count, idx in counts:
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        score = (s * 0.7 + v * 0.3) * (count ** 0.5)
        cands.append((score, rgb, s))
    cands.sort(reverse=True)
    vivid = [c for c in cands if c[2] > 0.15]
    if not vivid:
        return None          # greyscale cover: caller falls back to a stock pair
    first = vivid[0][1]
    second = next((c[1] for c in vivid[1:] if _hue_dist(c[1], first) > 0.12), None)
    if second is None:
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in first))
        second = tuple(int(c * 255) for c in colorsys.hsv_to_rgb((h + 0.5) % 1, max(s, 0.6), 0.9))
    return _boost(first), _boost(second, min_light=0.5)
