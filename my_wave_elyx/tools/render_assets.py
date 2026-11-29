"""Renders the wave screen's images into ../assets/wave/. Run from anywhere: python3 render_assets.py [out_dir]

Everything is drawn here from noise and simple shapes (numpy + Pillow); nothing is taken from other apps.
Sizes are for xxhdpi (3 px per dp); Android scales them for other screens.
"""
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "assets", "wave")

MOODS = {  # file key: (name, main colour, light colour, dark colour)
    "any": ("Любое", (255, 255, 255), (255, 255, 255), (40, 40, 60)),
    "sad": ("Грустное", (74, 92, 255), (150, 175, 255), (18, 22, 110)),
    "energetic": ("Бодрое", (255, 122, 26), (255, 205, 90), (150, 45, 0)),
    "calm": ("Спокойное", (20, 190, 200), (150, 250, 235), (0, 80, 100)),
    "dark": ("Мрачное", (138, 46, 192), (215, 160, 255), (45, 8, 70)),
}
ANY_COLORS = [(255, 122, 26), (20, 190, 200), (74, 92, 255), (138, 46, 192), (255, 60, 160), (255, 122, 26)]
ANY_ACROSS = [(255, 140, 40), (255, 70, 150), (150, 70, 230), (70, 110, 255), (20, 200, 210)]


# ---------------------------------------------------------------- noise

def value_noise(h, w, cell, rng):
    """Random values on a grid, blended with a quintic curve: smooth everywhere, no seams."""
    gh, gw = h // cell + 2, w // cell + 2
    g = rng.random((gh + 1, gw + 1)).astype(np.float32)
    ys, xs = np.arange(h, dtype=np.float32) / cell, np.arange(w, dtype=np.float32) / cell
    y0, x0 = ys.astype(np.int32), xs.astype(np.int32)
    fy, fx = ys - y0, xs - x0
    sy = fy * fy * fy * (fy * (fy * 6 - 15) + 10)
    sx = fx * fx * fx * (fx * (fx * 6 - 15) + 10)
    a, b = g[y0][:, x0], g[y0][:, x0 + 1]
    c, d = g[y0 + 1][:, x0], g[y0 + 1][:, x0 + 1]
    top = a + (b - a) * sx[None, :]
    bot = c + (d - c) * sx[None, :]
    return top + (bot - top) * sy[:, None]


def fbm(h, w, cell, octaves, rng, gain=0.5):
    out = np.zeros((h, w), np.float32)
    amp, total = 1.0, 0.0
    for _ in range(octaves):
        out += amp * value_noise(h, w, max(2, int(cell)), rng)
        total += amp
        amp *= gain
        cell /= 2.0
    out /= total
    return (out - out.min()) / max(1e-6, out.max() - out.min())


def sample(field, ys, xs):
    """Bilinear lookup with clamped edges."""
    h, w = field.shape
    xs = np.clip(xs, 0, w - 1.001)
    ys = np.clip(ys, 0, h - 1.001)
    x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
    fx, fy = xs - x0, ys - y0
    a, b = field[y0, x0], field[y0, x0 + 1]
    c, d = field[y0 + 1, x0], field[y0 + 1, x0 + 1]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def _box(a, k, axis):
    if k < 1:
        return a
    pad = [(0, 0), (0, 0)]
    pad[axis] = (k + 1, k)
    p = np.pad(a, pad, mode="edge")
    c = np.cumsum(p, axis=axis, dtype=np.float64)
    if axis == 0:
        out = (c[2 * k + 1:] - c[:-2 * k - 1]) / (2 * k + 1)
    else:
        out = (c[:, 2 * k + 1:] - c[:, :-2 * k - 1]) / (2 * k + 1)
    return out.astype(np.float32)


def blur(a, r):
    """Gaussian-like blur of a float array (three box passes per axis)."""
    a = a.astype(np.float32)
    if r <= 0:
        return a
    k = max(1, int(round(math.sqrt(12.0 * r * r / 3.0 + 1.0) / 2.0)))
    for _ in range(3):
        a = _box(_box(a, k, 0), k, 1)
    return a


# ---------------------------------------------------------------- smoke background

def smoke(w, h, seed):
    """Soft silk smoke on transparency: long ribbons along iso-lines of a smoothly warped, low-frequency noise
    field, each with a thin brighter core and a wide glow; strongest in the upper part of the screen."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    q1 = fbm(h, w, 560, 3, rng)
    q2 = fbm(h, w, 560, 3, rng)
    base = fbm(h, w, 520, 3, rng, gain=0.42)
    k = 300.0
    n = sample(base, yy + k * (q2 - 0.5), xx + k * (q1 - 0.5))
    n = (n - n.min()) / (n.max() - n.min())
    ribbons = np.zeros_like(n)
    cores = np.zeros_like(n)
    for lvl, gain, wid in ((0.24, 0.55, 0.035), (0.38, 1.0, 0.028), (0.52, 0.8, 0.04), (0.66, 0.9, 0.03), (0.80, 0.45, 0.045)):
        ribbons += gain * np.exp(-((n - lvl) / wid) ** 2)
        cores += gain * np.exp(-((n - lvl) / (wid * 0.2)) ** 2)
    presence = fbm(h, w, 420, 3, rng)       # ribbons fade in and out along their length
    pres = np.clip((presence - 0.16) * 1.8, 0, 1) ** 1.5
    v = blur(ribbons, 7) * 0.24 + blur(cores, 1.6) * 0.45 + blur(cores, 10) * 0.45 + blur(ribbons, 34) * 0.30
    v *= pres
    v += fbm(h, w, 700, 2, rng) * 0.16 * np.clip(1.2 - yy / h, 0, 1)   # faint fog, more of it up top
    fade = np.clip(1.12 - yy / (h * 0.80), 0.0, 1.0) ** 1.2   # the lower part stays dark for the carousel
    v = np.clip(v * fade, 0, 1)
    a = (v ** 0.9 * 185).astype(np.uint8)
    rgb = np.empty((h, w, 3), np.uint8)
    rgb[..., 0], rgb[..., 1], rgb[..., 2] = 214, 222, 238
    return Image.fromarray(np.dstack([rgb, a]), "RGBA")


# ---------------------------------------------------------------- puffy 3D shading

def shade(mask, base, light, dark, inflate=(6, 14, 26), spec=0.75, gloss=40.0, sweep=None, linear=False):
    """Lights a flat mask as if it were inflated: height from blurred copies of the mask, normals from its slope,
    one key light from the top left, specular highlight and a darker rim. `sweep` colours by angle instead."""
    m = np.asarray(mask, dtype=np.float32) / 255.0
    h = sum(blur(m, r) for r in inflate) / len(inflate)
    h = h * m
    gy, gx = np.gradient(h * 60.0)
    nz = np.ones_like(h)
    nrm = np.sqrt(gx * gx + gy * gy + nz * nz)
    nx, ny, nz = -gx / nrm, -gy / nrm, nz / nrm
    L = np.array([-0.55, -0.65, 0.75])
    L /= np.linalg.norm(L)
    diff = np.clip(nx * L[0] + ny * L[1] + nz * L[2], 0, 1)
    H = L + np.array([0, 0, 1.0])
    H /= np.linalg.norm(H)
    sp = np.clip(nx * H[0] + ny * H[1] + nz * H[2], 0, 1) ** gloss
    rows, cols = m.shape
    if sweep is not None:
        yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float32)
        if linear:
            ang = np.clip(xx / cols * 0.8 + yy / rows * 0.35, 0, 0.999) * (len(sweep) - 1)
        else:
            ang = (np.arctan2(yy - rows * 0.5, xx - cols * 0.5) / (2 * np.pi) + 0.5) * (len(sweep) - 1)
        i0 = np.clip(ang.astype(np.int32), 0, len(sweep) - 2)
        f = (ang - i0)[..., None]
        sw = np.array(sweep, np.float32)
        col = sw[i0] * (1 - f) + sw[i0 + 1] * f
    else:
        col = np.empty((rows, cols, 3), np.float32)
        col[:] = base
    lightc, darkc = np.array(light, np.float32), np.array(dark, np.float32)
    t = diff[..., None]
    rgb = col * (0.45 + 0.75 * t)
    rgb = rgb * (1 - 0.35 * (1 - t)) + darkc * 0.35 * (1 - t)
    rgb = rgb + (lightc - rgb) * np.clip((t - 0.75) * 2.2, 0, 1) * 0.55
    rgb = rgb + 255 * spec * sp[..., None]
    rim = np.clip(m - blur(m, 2.5) * 1.0, 0, 1)
    rgb = rgb * (1 - 0.25 * rim[..., None])
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    return Image.fromarray(np.dstack([rgb, (m * 255).astype(np.uint8)]), "RGBA")


def with_shadow(img, offset=(0, 10), radius=14, alpha=0.55):
    w, h = img.size
    pad = radius * 3
    out = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", out.size, (0, 0, 0, 0))
    a = img.split()[3].point(lambda v: int(v * alpha))
    sh.paste((0, 0, 0, 255), (pad + offset[0], pad + offset[1]), a)
    sh = sh.filter(ImageFilter.GaussianBlur(radius))
    out.alpha_composite(sh)
    out.alpha_composite(img, (pad, pad))
    return out


def supersampled(size, draw_fn, ss=3):
    big = Image.new("L", (size * ss, size * ss), 0)
    draw_fn(ImageDraw.Draw(big), size * ss)
    return big.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- mood icons

def icon_mask(key, n):
    def sun(d, s):
        c = s / 2
        rays = []
        for i in range(16):
            r = s * (0.47 if i % 2 == 0 else 0.30)
            a = i * math.pi / 8 - math.pi / 2
            rays.append((c + r * math.cos(a), c + r * math.sin(a)))
        d.polygon(rays, fill=255)
        d.ellipse((c - s * 0.27, c - s * 0.27, c + s * 0.27, c + s * 0.27), fill=255)

    def wave(d, s):
        pts_top, pts_bot = [], []
        for i in range(61):
            x = s * (0.06 + 0.88 * i / 60.0)
            y = s * (0.50 + 0.13 * math.sin(i / 60.0 * 2 * math.pi * 1.25 + 0.6))
            pts_top.append((x, y - s * 0.13))
            pts_bot.append((x, y + s * 0.13))
        d.polygon(pts_top + pts_bot[::-1], fill=255)
        for (x, y) in (pts_top[0], pts_top[-1]):
            d.ellipse((x - s * 0.13, y, x + s * 0.13, y + s * 0.26), fill=255)

    def drop(d, s):
        c = s / 2
        r = s * 0.27
        cy = s * 0.62
        d.ellipse((c - r, cy - r, c + r, cy + r), fill=255)
        d.polygon([(c - r * 0.96, cy - r * 0.28), (c, s * 0.08), (c + r * 0.96, cy - r * 0.28)], fill=255)
        r2 = s * 0.09
        d.ellipse((s * 0.80 - r2, s * 0.30 - r2, s * 0.80 + r2, s * 0.30 + r2), fill=255)

    def moon(d, s):
        c = s / 2
        r = s * 0.38
        d.ellipse((c - r, c - r, c + r, c + r), fill=255)
        d.ellipse((c - r + s * 0.20, c - r - s * 0.10, c + r + s * 0.20, c + r - s * 0.10), fill=0)
        for (x, y, rr) in ((0.78, 0.22, 0.07), (0.86, 0.48, 0.045)):
            cx, cy, R = s * x, s * y, s * rr
            d.polygon([(cx, cy - R * 2), (cx + R * 0.5, cy - R * 0.5), (cx + R * 2, cy), (cx + R * 0.5, cy + R * 0.5),
                       (cx, cy + R * 2), (cx - R * 0.5, cy + R * 0.5), (cx - R * 2, cy), (cx - R * 0.5, cy - R * 0.5)], fill=255)

    def orb(d, s):
        c = s / 2
        r = s * 0.42
        d.ellipse((c - r, c - r, c + r, c + r), fill=255)

    return supersampled(n, {"energetic": sun, "calm": wave, "sad": drop, "dark": moon, "any": orb}[key])


def mood_icon(key, n=180):
    _, base, light, dark = MOODS[key]
    mask = icon_mask(key, n)
    if key == "any":
        img = shade(mask, base, (255, 255, 255), (30, 30, 50), inflate=(10, 24, 40), spec=0.9, gloss=30, sweep=ANY_COLORS)
        # milky core, like the 1.7.1 orb
        core = Image.new("L", (n, n), 0)
        ImageDraw.Draw(core).ellipse((n * 0.30, n * 0.30, n * 0.70, n * 0.70), fill=150)
        core = core.filter(ImageFilter.GaussianBlur(n * 0.08))
        white = Image.new("RGBA", (n, n), (255, 255, 255, 0))
        white.putalpha(Image.fromarray(np.minimum(np.asarray(core), np.asarray(mask.split()[0] if mask.mode != "L" else mask))))
        img.alpha_composite(white)
    else:
        img = shade(mask, base, light, dark)
    return with_shadow(img, offset=(0, int(n * 0.05)), radius=int(n * 0.06), alpha=0.5)


# ---------------------------------------------------------------- carousel domes

def dome(key, w=300, h=500):
    """A tall arch in the mood colour: lit from the top left, glowing, fading into the dark towards the bottom."""
    _, base, light, dark = MOODS[key]
    pad = 60
    W, H = w + pad * 2, h + pad
    m = Image.new("L", (W * 2, H * 2), 0)
    d = ImageDraw.Draw(m)
    x0, x1, y0 = pad * 2, (pad + w) * 2, pad * 2
    r = w  # half width, doubled scale
    d.ellipse((x0, y0, x1, y0 + 2 * r), fill=255)
    d.rectangle((x0, y0 + r, x1, H * 2), fill=255)
    m = m.resize((W, H), Image.LANCZOS)
    sweep = ANY_ACROSS if key == "any" else None
    body = shade(m, base, light, dark, inflate=(18, 40, 70), spec=0.35, gloss=18, sweep=sweep, linear=True)
    arr = np.asarray(body, dtype=np.float32)
    yy = np.mgrid[0:H, 0:W][0].astype(np.float32)
    fade = np.clip(1.0 - (yy - pad - h * 0.28) / (h * 0.62), 0, 1) ** 1.4
    arr[..., 3] *= fade
    body = Image.fromarray(arr.astype(np.uint8), "RGBA")
    glow_col = (200, 200, 220) if key == "any" else base
    glow = Image.new("RGBA", (W, H), glow_col + (0,))
    ga = np.asarray(m, dtype=np.float32) * fade * 0.55
    glow.putalpha(Image.fromarray(ga.astype(np.uint8)).filter(ImageFilter.GaussianBlur(26)))
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(glow)
    out.alpha_composite(body)
    return out


# ---------------------------------------------------------------- small things

def sparkle(n=150):
    """The hint row's spark: two four-point stars on a soft dark-blue glow."""
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    g = Image.new("L", (n, n), 0)
    ImageDraw.Draw(g).ellipse((n * 0.24, n * 0.24, n * 0.76, n * 0.76), fill=140)
    g = g.filter(ImageFilter.GaussianBlur(n * 0.10))
    glow = Image.new("RGBA", (n, n), (40, 70, 200, 0))
    glow.putalpha(g)
    img.alpha_composite(glow)

    def star(d, s):
        for (cx, cy, R) in ((0.44, 0.56, 0.20), (0.66, 0.36, 0.09)):
            cx, cy, R = s * cx, s * cy, s * R
            k = 0.22
            d.polygon([(cx, cy - R), (cx + R * k, cy - R * k), (cx + R, cy), (cx + R * k, cy + R * k), (cx, cy + R),
                       (cx - R * k, cy + R * k), (cx - R, cy), (cx - R * k, cy - R * k)], fill=255)
    m = supersampled(n, star)
    white = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    white.putalpha(m)
    img.alpha_composite(white)
    return img


def bubble(n=48):
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ring = supersampled(n, lambda d, s: d.ellipse((s * 0.08, s * 0.08, s * 0.92, s * 0.92), outline=255, width=max(2, int(s * 0.07))))
    fill = supersampled(n, lambda d, s: d.ellipse((s * 0.08, s * 0.08, s * 0.92, s * 0.92), fill=60))
    hi = supersampled(n, lambda d, s: d.ellipse((s * 0.26, s * 0.22, s * 0.46, s * 0.40), fill=230))
    for m, col in ((fill, (158, 212, 242)), (ring, (158, 212, 242)), (hi, (255, 255, 255))):
        layer = Image.new("RGBA", (n, n), col + (0,))
        layer.putalpha(m)
        img.alpha_composite(layer)
    return img


def deep_plate(w=990, h=330, seed=7):
    """Background of the top streak stage («Бездна»): dark blue depth, light caustics from above, no gold."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    t = yy / h
    top, bottom = np.array([20, 52, 92], np.float32), np.array([3, 8, 20], np.float32)
    rgb = top * (1 - t[..., None]) + bottom * t[..., None]
    q = fbm(h, w, 220, 2, rng)
    n = sample(fbm(h, w, 160, 3, rng), yy + 60 * (q - 0.5), xx + 90 * (q - 0.5))
    n = (n - n.min()) / (n.max() - n.min())
    caustic = blur(np.exp(-((n - 0.5) / 0.03) ** 2) + 0.6 * np.exp(-((n - 0.3) / 0.025) ** 2), 1.5)
    caustic *= np.clip(1.0 - t * 1.6, 0, 1) ** 1.5
    rgb += caustic[..., None] * np.array([70, 140, 190], np.float32) * 0.55
    rays = (np.sin(xx / w * 9.0 + yy / h * 1.5) * 0.5 + 0.5) ** 6 * np.clip(1 - t * 1.3, 0, 1)
    rgb += blur(rays, 6)[..., None] * np.array([60, 120, 170], np.float32) * 0.35
    out = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    m = supersampled_rect(w, h, 72)
    out.putalpha(m)
    return out


def supersampled_rect(w, h, r, ss=3):
    big = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), r * ss, fill=255)
    return big.resize((w, h), Image.LANCZOS)


# ---------------------------------------------------------------- vibe carousel (Yandex-like domes and glyphs)

VIBE_COLORS = {  # dome colour per mood; «neutral» is a vibe without a mood, «artist» an artist's vibe
    "sad": (22, 20, 178), "energetic": (214, 70, 8), "calm": (0, 128, 146), "dark": (176, 0, 44),
    "neutral": (84, 104, 146), "artist": (84, 44, 178),
}


def vibe_dome(key, w=360, h=600):
    """An asymmetric hill: the top rises to a peak right of the middle and falls steeply on the right, where a thin
    light rim runs along the edge; to the left and to the bottom the colour sinks into black."""
    col = np.array(VIBE_COLORS[key], np.float32)
    ss = 2
    W, H = w * ss, h * ss
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    xc, yb = W * 0.60, H * 0.36
    ar, al, b = W * 0.34, W * 0.75, H * 0.26
    a = np.where(xx >= xc, ar, al)
    t = np.clip((xx - xc) / a, -1, 1)
    top = yb - b * np.sqrt(np.clip(1 - t * t, 0, 1))
    right = xc + ar
    inside = (yy >= top) & (xx <= right)
    # soft edge (anti-aliased) from the distance to the top curve and to the right side
    edge = np.minimum(np.clip((yy - top) / 3.0, 0, 1), np.clip((right - xx) / 3.0, 0, 1))
    m = np.where(inside, edge, 0.0)
    m[yy < top - 1] = 0
    # light: strongest just under the top-right edge, darker towards the left and the bottom
    lx, ly = W * 0.74, H * 0.20
    d = np.sqrt(((xx - lx) / (W * 0.62)) ** 2 + ((yy - ly) / (H * 0.62)) ** 2)
    light = np.clip(1.15 - d, 0, 1) ** 1.3
    left_fade = np.clip((xx - W * 0.04) / (W * 0.52), 0, 1) ** 1.6
    down_fade = np.clip(1.0 - (yy - H * 0.30) / (H * 0.66), 0, 1) ** 1.5
    a_ = m * left_fade * down_fade
    rgb = col[None, None, :] * (0.35 + 0.9 * light[..., None])
    rgb = rgb + (255 - rgb) * np.clip(light - 0.85, 0, 1)[..., None] * 0.4
    # the rim: a thin bright line along the top-right edge
    dist_top = np.abs(yy - top)
    dist_right = np.abs(xx - right)
    on_curve = np.exp(-(dist_top / 2.2) ** 2) * (xx > W * 0.38) * (xx <= right + 1)
    on_side = np.exp(-(dist_right / 2.2) ** 2) * (yy > yb - 2)
    rim = np.maximum(on_curve * np.clip((xx - W * 0.38) / (W * 0.25), 0, 1), on_side * np.clip(1 - (yy - yb) / (H * 0.10), 0, 1))
    rim *= down_fade
    rim_col = np.array([255, 255, 255], np.float32) * 0.55 + col * 0.45
    out_a = np.clip(a_ + rim * 0.75, 0, 1)
    out_rgb = (rgb * a_[..., None] + rim_col * (rim * 0.75)[..., None]) / np.maximum(out_a[..., None], 1e-4)
    glow = blur(m * down_fade * left_fade, 18) * 0.35
    ga = np.clip(glow * (1 - out_a), 0, 1)
    fin_a = out_a + ga
    fin_rgb = (out_rgb * out_a[..., None] + col * ga[..., None]) / np.maximum(fin_a[..., None], 1e-4)
    img = Image.fromarray(np.dstack([np.clip(fin_rgb, 0, 255), np.clip(fin_a, 0, 1) * 255]).astype(np.uint8), "RGBA")
    return img.resize((w, h), Image.LANCZOS)


def _glyph_mask(kind, n):
    s = n * 3
    im = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(im)
    P = lambda pts: [(x * s, y * s) for x, y in pts]
    if kind == "any":            # three gently bowed lines, the widest on top
        for y, w in ((0.30, 0.86), (0.50, 0.70), (0.70, 0.52)):
            pts = [(0.5 - w / 2 + w * i / 30.0, y + 0.035 * math.sin(math.pi * i / 30.0)) for i in range(31)]
            d.line(P(pts), fill=255, width=int(0.075 * s), joint="curve")
    elif kind == "rap":          # a stencil letter with a cut
        d.polygon(P([(0.18, 0.12), (0.62, 0.12), (0.80, 0.30), (0.62, 0.48), (0.84, 0.88), (0.60, 0.88), (0.44, 0.54), (0.40, 0.54), (0.40, 0.88), (0.18, 0.88)]), fill=255)
        d.rectangle((0.40 * s, 0.27 * s, 0.56 * s, 0.38 * s), fill=0)
    elif kind == "rock":         # a zigzag bolt
        d.polygon(P([(0.40, 0.06), (0.86, 0.06), (0.62, 0.40), (0.84, 0.40), (0.28, 0.94), (0.44, 0.52), (0.16, 0.52)]), fill=255)
    elif kind == "pop":          # a puffy four-point burst
        d.polygon(P([(0.5, 0.04), (0.62, 0.38), (0.96, 0.5), (0.62, 0.62), (0.5, 0.96), (0.38, 0.62), (0.04, 0.5), (0.38, 0.38)]), fill=255)
        d.ellipse((0.30 * s, 0.30 * s, 0.70 * s, 0.70 * s), fill=255)
    elif kind == "electro":      # stepped blocks
        for x0, y0, x1, y1 in ((0.12, 0.56, 0.36, 0.88), (0.38, 0.34, 0.62, 0.88), (0.64, 0.12, 0.88, 0.88)):
            d.rounded_rectangle((x0 * s, y0 * s, x1 * s, y1 * s), int(0.05 * s), fill=255)
    elif kind == "metal":        # a jagged crown
        d.polygon(P([(0.08, 0.90), (0.08, 0.30), (0.28, 0.52), (0.40, 0.10), (0.54, 0.48), (0.70, 0.18), (0.92, 0.56), (0.92, 0.90)]), fill=255)
    elif kind == "punk":         # an angular N-bolt
        d.polygon(P([(0.14, 0.88), (0.30, 0.12), (0.52, 0.56), (0.64, 0.12), (0.90, 0.12), (0.70, 0.88), (0.50, 0.46), (0.40, 0.88)]), fill=255)
    elif kind == "alt":          # a splat
        for cx, cy, r in ((0.5, 0.52, 0.30), (0.26, 0.30, 0.15), (0.76, 0.26, 0.13), (0.82, 0.70, 0.12), (0.22, 0.76, 0.11)):
            d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), fill=255)
    elif kind == "jazz":         # a hook with a ball
        d.arc((0.20 * s, 0.30 * s, 0.70 * s, 0.92 * s), 20, 200, fill=255, width=int(0.15 * s))
        d.rectangle((0.55 * s, 0.10 * s, 0.70 * s, 0.62 * s), fill=255)
        d.ellipse((0.62 * s, 0.04 * s, 0.90 * s, 0.30 * s), fill=255)
    elif kind == "classic":      # an arch on columns
        d.rectangle((0.14 * s, 0.40 * s, 0.86 * s, 0.90 * s), fill=255)
        d.pieslice((0.14 * s, 0.10 * s, 0.86 * s, 0.72 * s), 180, 360, fill=255)
        d.rounded_rectangle((0.38 * s, 0.50 * s, 0.62 * s, 0.92 * s), int(0.1 * s), fill=0)
    elif kind == "rnb":          # a split heart
        d.ellipse((0.08 * s, 0.14 * s, 0.52 * s, 0.56 * s), fill=255)
        d.ellipse((0.48 * s, 0.14 * s, 0.92 * s, 0.56 * s), fill=255)
        d.polygon(P([(0.10, 0.44), (0.90, 0.44), (0.50, 0.92)]), fill=255)
        d.rectangle((0.47 * s, 0.10 * s, 0.53 * s, 0.62 * s), fill=0)
    elif kind == "chill":        # a cloud
        for cx, cy, r in ((0.32, 0.58, 0.20), (0.52, 0.42, 0.25), (0.72, 0.58, 0.19)):
            d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), fill=255)
        d.rounded_rectangle((0.14 * s, 0.56 * s, 0.88 * s, 0.78 * s), int(0.11 * s), fill=255)
    elif kind == "ru":           # a stencil «Я»
        d.polygon(P([(0.84, 0.10), (0.84, 0.90), (0.62, 0.90), (0.62, 0.62), (0.46, 0.62), (0.28, 0.90), (0.06, 0.90), (0.30, 0.56),
                     (0.16, 0.44), (0.16, 0.24), (0.32, 0.10)]), fill=255)
        d.rectangle((0.38 * s, 0.27 * s, 0.62 * s, 0.44 * s), fill=0)
    elif kind == "foreign":      # a stencil «A»
        d.polygon(P([(0.38, 0.08), (0.62, 0.08), (0.92, 0.92), (0.68, 0.92), (0.60, 0.70), (0.40, 0.70), (0.32, 0.92), (0.08, 0.92)]), fill=255)
        d.polygon(P([(0.50, 0.32), (0.56, 0.52), (0.44, 0.52)]), fill=0)
    elif kind == "sad":          # a drop with a smaller one
        d.ellipse((0.18 * s, 0.38 * s, 0.70 * s, 0.90 * s), fill=255)
        d.polygon(P([(0.19, 0.58), (0.44, 0.06), (0.69, 0.58)]), fill=255)
        d.ellipse((0.70 * s, 0.20 * s, 0.90 * s, 0.40 * s), fill=255)
    elif kind == "energetic":    # a burst of rays
        pts = []
        for i in range(14):
            r = 0.47 if i % 2 == 0 else 0.20
            a = i * math.pi / 7 - math.pi / 2
            pts.append((0.5 + r * math.cos(a), 0.5 + r * math.sin(a)))
        d.polygon(P(pts), fill=255)
    elif kind == "calm":         # a soft wave blob
        pts = []
        for i in range(41):
            x = 0.06 + 0.88 * i / 40
            pts.append((x, 0.46 + 0.12 * math.sin(i / 40 * 2 * math.pi * 1.2)))
        d.polygon(P(pts + [(0.94, 0.86), (0.06, 0.86)]), fill=255)
    elif kind == "dark":         # a crescent
        d.ellipse((0.10 * s, 0.10 * s, 0.86 * s, 0.86 * s), fill=255)
        d.ellipse((0.34 * s, 0.00 * s, 1.06 * s, 0.70 * s), fill=0)
    return im.resize((n, n), Image.LANCZOS)


GLYPHS = ("any", "rap", "rock", "pop", "electro", "metal", "punk", "alt", "jazz", "classic", "rnb", "chill", "ru", "foreign",
          "sad", "energetic", "calm", "dark")


def glyph(kind, color, n=210):
    """A frosted abstract figure: lighter than its dome, soft blurred edges, a faint light rim and a glow."""
    pad = int(n * 0.18)
    N = n + pad * 2
    m = Image.new("L", (N, N), 0)
    m.paste(_glyph_mask(kind, n), (pad, pad))
    ma = np.asarray(m, dtype=np.float32) / 255.0
    soft = blur(ma, n * 0.006)
    col = np.array(color, np.float32)
    white = kind == "any"
    base = np.array([255, 255, 255], np.float32) if white else col + (255 - col) * 0.38
    yy, xx = np.mgrid[0:N, 0:N].astype(np.float32) / N
    shade = 1.0 + 0.18 * (1 - yy) - 0.10 * xx
    rgb = np.clip(base[None, None, :] * shade[..., None], 0, 255)
    rim = np.clip(soft - blur(ma, n * 0.03), 0, 1) * 1.6
    rgb = rgb + (255 - rgb) * np.clip(rim, 0, 1)[..., None] * 0.45
    a = np.clip(soft * (1.0 if white else 0.9), 0, 1)
    glow = blur(ma, n * 0.07) * (0.0 if white else 0.32)
    fa = np.clip(a + glow * (1 - a), 0, 1)
    frgb = (rgb * a[..., None] + base * (glow * (1 - a))[..., None]) / np.maximum(fa[..., None], 1e-4)
    return Image.fromarray(np.dstack([np.clip(frgb, 0, 255), fa * 255]).astype(np.uint8), "RGBA")


# ---- tintable dome: a light body the app multiplies by the vibe colour, and an untinted sheen + rim layer

VIBE_TINTS = {  # vibe colour per mood (the app keeps the same table)
    "sad": (40, 44, 210), "energetic": (236, 96, 20), "calm": (0, 150, 168), "dark": (120, 30, 170),
    "happy": (230, 190, 20), "love": (226, 40, 96), "nostalgia": (196, 130, 60), "aggressive": (200, 16, 40),
    "drive": (240, 70, 30), "bold": (214, 30, 150), "night": (36, 40, 140), "dreamy": (150, 110, 230),
    "melancholy": (80, 110, 160), "workout": (120, 190, 30), "focus": (0, 160, 130), "road": (220, 150, 30),
    "party": (230, 40, 200), "sleep": (60, 70, 150), "neutral": (92, 112, 156), "artist": (96, 52, 196),
}


def vibe_dome_layers(w=360, h=600):
    """(body, sheen): the body is light grey with alpha (brightest under the top-right edge, sinking into black to
    the left and down); the sheen is the white rim and the soft highlight, laid over the tinted body."""
    ss = 2
    W, H = w * ss, h * ss
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    xc, yb = W * 0.60, H * 0.36
    ar, al, b = W * 0.34, W * 0.75, H * 0.26
    a = np.where(xx >= xc, ar, al)
    t = np.clip((xx - xc) / a, -1, 1)
    top = yb - b * np.sqrt(np.clip(1 - t * t, 0, 1))
    right = xc + ar
    edge = np.minimum(np.clip((yy - top) / 3.0, 0, 1), np.clip((right - xx) / 3.0, 0, 1))
    m = np.where((yy >= top) & (xx <= right), edge, 0.0)
    lx, ly = W * 0.74, H * 0.20
    d = np.sqrt(((xx - lx) / (W * 0.62)) ** 2 + ((yy - ly) / (H * 0.62)) ** 2)
    light = np.clip(1.15 - d, 0, 1) ** 1.3
    left_fade = np.clip((xx - W * 0.04) / (W * 0.52), 0, 1) ** 1.6
    down_fade = np.clip(1.0 - (yy - H * 0.30) / (H * 0.66), 0, 1) ** 1.5
    body_a = m * left_fade * down_fade
    lum = np.clip(0.30 + 0.75 * light, 0, 1)
    glow = blur(m * down_fade * left_fade, 18) * 0.35
    ga = np.clip(glow * (1 - body_a), 0, 1)
    fa = body_a + ga
    fl = (lum * body_a + 0.6 * ga) / np.maximum(fa, 1e-4)
    g = (np.clip(fl, 0, 1) * 255).astype(np.uint8)
    body = Image.fromarray(np.dstack([g, g, g, (np.clip(fa, 0, 1) * 255).astype(np.uint8)]), "RGBA").resize((w, h), Image.LANCZOS)
    on_curve = np.exp(-(np.abs(yy - top) / 2.2) ** 2) * (xx > W * 0.38) * (xx <= right + 1)
    on_side = np.exp(-(np.abs(xx - right) / 2.2) ** 2) * (yy > yb - 2)
    rim = np.maximum(on_curve * np.clip((xx - W * 0.38) / (W * 0.25), 0, 1), on_side * np.clip(1 - (yy - yb) / (H * 0.10), 0, 1))
    hot = np.clip(light - 0.85, 0, 1) * 1.6 * m
    sa = np.clip(rim * 0.6 * down_fade + hot * 0.35, 0, 1)
    sheen = Image.fromarray(np.dstack([np.full((H, W), 255, np.uint8)] * 3 + [(sa * 255).astype(np.uint8)]), "RGBA").resize((w, h), Image.LANCZOS)
    return body, sheen


def multiply(img, rgb):
    """What the app's multiply colour filter does, for mockups."""
    arr = np.asarray(img, dtype=np.float32).copy()
    arr[..., :3] = arr[..., :3] * (np.array(rgb, np.float32) / 255.0)
    return Image.fromarray(arr.astype(np.uint8), "RGBA")


def save(img, name, webp=False):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    if webp:
        img.save(path, "WEBP", quality=88, method=6)
    else:
        img.save(path, optimize=True)
    return path


def save_la(img, name):
    """Grey + alpha pictures (glyphs, domes) as two-channel PNG: the app tints them, colour is not needed."""
    os.makedirs(OUT, exist_ok=True)
    r, g, b, a = img.split()
    Image.merge("LA", (r, a)).save(os.path.join(OUT, name), optimize=True)


def main():
    import glyphs
    save(smoke(540, 1200, 77), "bg_smoke_a.webp", webp=True)
    save(smoke(540, 1200, 23), "bg_smoke_b.webp", webp=True)
    save(sparkle(), "spark.png")
    save(bubble(), "bubble.png")
    save(deep_plate(), "plate_deep.png")
    body, sheen = vibe_dome_layers(430, 600)
    save_la(body, "vdome_body.png")
    save_la(sheen, "vdome_sheen.png")
    for kind in glyphs.GLYPHS:
        save_la(glyphs.render(kind, 128, white=(kind == "any")), "glyph_%s.png" % kind)
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT))
    print("assets in %s: %d files, %.0f KB" % (OUT, len(os.listdir(OUT)), total / 1024.0))


if __name__ == "__main__":
    main()
