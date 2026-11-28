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


def start_parts(n=396):
    """«Запустить волну» in three layers that the app stacks inside a circle: a dark glass disc, a strip of light
    waves two discs wide (it slides sideways in a loop, so every wave repeats exactly once per disc width) and a
    vignette that thins the waves out towards the rim."""
    ss = 2
    S = n * ss
    disc = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).ellipse((0, 0, S - 1, S - 1), fill=255)
    yy = np.mgrid[0:S, 0:S][0].astype(np.float32) / S
    rgb = np.empty((S, S, 3), np.float32)
    top, bottom = np.array([44, 48, 64], np.float32), np.array([16, 17, 24], np.float32)
    rgb[:] = top * (1 - yy[..., None]) + bottom * yy[..., None]
    disc = Image.fromarray(np.dstack([rgb.astype(np.uint8), np.asarray(m)]), "RGBA")
    hi = Image.new("L", (S, S), 0)
    ImageDraw.Draw(hi).ellipse((S * 0.18, S * 0.04, S * 0.82, S * 0.40), fill=40)
    hi = hi.filter(ImageFilter.GaussianBlur(S * 0.06))
    white = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    white.putalpha(Image.fromarray(np.minimum(np.asarray(hi), np.asarray(m))))
    disc.alpha_composite(white)
    disc = disc.resize((n, n), Image.LANCZOS)

    # each wave is a function graph, so the distance to it is |y - f(x)| / sqrt(1 + f'(x)^2): smooth edges, no
    # line-drawing artefacts
    yy2, xx2 = np.mgrid[0:n, 0:2 * n].astype(np.float32)
    acc = np.zeros((n, 2 * n, 4), np.float32)
    for amp, cyc, col, wid, ph in ((0.15, 1, (255, 255, 255, 1.0), 0.026, 0.0), (0.11, 2, (150, 200, 255, 0.8), 0.020, 1.3),
                                   (0.08, 3, (255, 160, 220, 0.7), 0.016, 2.6)):
        k = 2 * math.pi * cyc / n
        f = n * 0.5 + n * amp * np.sin(xx2 * k + ph)
        df = n * amp * k * np.cos(xx2 * k + ph)
        dist = np.abs(yy2 - f) / np.sqrt(1 + df * df)
        core = np.clip(1.0 - (dist - n * wid / 2) / 1.2, 0, 1)
        glow = np.exp(-(dist / (n * 0.035)) ** 2) * 0.55
        a_ = np.clip(core + glow * (1 - core), 0, 1) * col[3]
        rgb = np.array(col[:3], np.float32)
        acc[..., :3] = acc[..., :3] * (1 - a_[..., None]) + rgb * a_[..., None]
        acc[..., 3] = acc[..., 3] + a_ * (1 - acc[..., 3])
    strip = Image.fromarray(np.dstack([np.clip(acc[..., :3], 0, 255), acc[..., 3:] * 255]).astype(np.uint8), "RGBA")

    rr = np.hypot(*(np.mgrid[0:S, 0:S].astype(np.float32) / S - 0.5)) / 0.5
    va = np.clip((rr - 0.55) / 0.35, 0, 1) ** 1.4
    vig = np.empty((S, S, 4), np.uint8)
    vig[..., 0], vig[..., 1], vig[..., 2] = 20, 22, 30
    vig[..., 3] = (np.minimum(va, 1.0) * np.asarray(m) / 255.0 * 255).astype(np.uint8)
    vig = Image.fromarray(vig, "RGBA")
    rim = Image.new("L", (S, S), 0)
    ImageDraw.Draw(rim).ellipse((1, 1, S - 2, S - 2), outline=80, width=int(S * 0.008))
    rw = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    rw.putalpha(rim)
    vig.alpha_composite(rw)
    vig = vig.resize((n, n), Image.LANCZOS)
    return disc, strip, vig


def save(img, name, webp=False):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    if webp:
        img.save(path, "WEBP", quality=88, method=6)
    else:
        img.save(path, optimize=True)
    return path


def main():
    save(smoke(540, 1200, 77), "bg_smoke_a.webp", webp=True)
    save(smoke(540, 1200, 23), "bg_smoke_b.webp", webp=True)
    for key in MOODS:
        save(dome(key), "dome_%s.png" % key)
        save(mood_icon(key), "icon_%s.png" % key)
    save(sparkle(), "spark.png")
    save(bubble(), "bubble.png")
    save(deep_plate(), "plate_deep.png")
    disc, strip, vig = start_parts()
    save(disc, "start_disc.png")
    save(strip, "start_waves.png")
    save(vig, "start_vignette.png")
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT))
    print("assets in %s: %d files, %.0f KB" % (OUT, len(os.listdir(OUT)), total / 1024.0))


if __name__ == "__main__":
    main()
