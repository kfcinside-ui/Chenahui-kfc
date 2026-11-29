"""Abstract «frosted» glyphs for the vibe carousel: one per genre label, mood and language.

Each glyph is drawn as a flat mask from a few primitives (shapes, stencil letters, symbols) on a 0..1 canvas, then
rounded off (blur + soft threshold, which gives the organic, slightly melted look) and lit like matte glass. The
result is white/grey with alpha: the app tints it with the dome's colour (multiply), so one file fits every colour.
"""
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_BLACK = "/usr/share/fonts/opentype/inter/Inter-Black.otf"
FONT_DISPLAY = "/usr/share/fonts/opentype/inter/InterDisplay-Black.otf"


class Pen:
    """Drawing on a supersampled mask with 0..1 coordinates; `cut=True` erases."""

    def __init__(self, size):
        self.S = size
        self.im = Image.new("L", (size, size), 0)
        self.d = ImageDraw.Draw(self.im)

    def _c(self, cut):
        return 0 if cut else 255

    def p(self, x, y):
        return (x * self.S, y * self.S)

    def circ(self, cx, cy, r, cut=False):
        self.d.ellipse((self.S * (cx - r), self.S * (cy - r), self.S * (cx + r), self.S * (cy + r)), fill=self._c(cut))

    def ell(self, x0, y0, x1, y1, cut=False):
        self.d.ellipse((x0 * self.S, y0 * self.S, x1 * self.S, y1 * self.S), fill=self._c(cut))

    def rect(self, x0, y0, x1, y1, r=0.0, cut=False):
        self.d.rounded_rectangle((x0 * self.S, y0 * self.S, x1 * self.S, y1 * self.S), int(r * self.S), fill=self._c(cut))

    def poly(self, pts, cut=False):
        self.d.polygon([self.p(x, y) for x, y in pts], fill=self._c(cut))

    def line(self, pts, w, cut=False):
        self.d.line([self.p(x, y) for x, y in pts], fill=self._c(cut), width=max(1, int(w * self.S)), joint="curve")
        for x, y in (pts[0], pts[-1]):
            self.circ(x, y, w / 2, cut)

    def arc(self, x0, y0, x1, y1, a0, a1, w, cut=False):
        self.d.arc((x0 * self.S, y0 * self.S, x1 * self.S, y1 * self.S), a0, a1, fill=self._c(cut), width=max(1, int(w * self.S)))

    def star(self, cx, cy, R, r, n, rot=-90.0, cut=False):
        pts = []
        for i in range(2 * n):
            rr = R if i % 2 == 0 else r
            a = math.radians(rot) + i * math.pi / n
            pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        self.poly(pts, cut)

    def curve(self, fn, x0, x1, w, steps=60, cut=False):
        pts = [(x0 + (x1 - x0) * i / steps, fn(x0 + (x1 - x0) * i / steps)) for i in range(steps + 1)]
        self.line(pts, w, cut)

    def text(self, ch, cx, cy, size, skew=0.0, rot=0.0, font=FONT_BLACK, cut=False):
        """A letter, centred, optionally slanted and turned (stencil letters like the reference)."""
        f = ImageFont.truetype(font, int(size * self.S))
        tmp = Image.new("L", (self.S, self.S), 0)
        td = ImageDraw.Draw(tmp)
        bb = td.textbbox((0, 0), ch, font=f)
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        td.text(((self.S - w) / 2 - bb[0], (self.S - h) / 2 - bb[1]), ch, font=f, fill=255)
        if skew:
            tmp = tmp.transform(tmp.size, Image.AFFINE, (1, skew, -skew * self.S / 2, 0, 1, 0), Image.BICUBIC)
        if rot:
            tmp = tmp.rotate(rot, Image.BICUBIC)
        dx, dy = int((cx - 0.5) * self.S), int((cy - 0.5) * self.S)
        layer = Image.new("L", (self.S, self.S), 0)
        layer.paste(tmp, (dx, dy))
        a = np.asarray(self.im, dtype=np.int16)
        b = np.asarray(layer, dtype=np.int16)
        self.im = Image.fromarray((np.maximum(a - b, 0) if cut else np.maximum(a, b)).astype(np.uint8))
        self.d = ImageDraw.Draw(self.im)

    def blobs(self, spots, thr=0.5):
        """Metaballs: a smooth union of round spots [(cx, cy, r)]."""
        yy, xx = np.mgrid[0:self.S, 0:self.S].astype(np.float32) / self.S
        f = np.zeros_like(xx)
        for cx, cy, r in spots:
            f += np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (r * r))
        m = (np.clip((f - thr) / 0.04 + 0.5, 0, 1) * 255).astype(np.uint8)
        a = np.asarray(self.im)
        self.im = Image.fromarray(np.maximum(a, m))
        self.d = ImageDraw.Draw(self.im)


# ---------------------------------------------------------------- the glyphs

def g_lines(p):          # «Моя волна»: three gently bowed lines, the widest on top
    for y, w in ((0.30, 0.82), (0.50, 0.66), (0.70, 0.48)):
        p.curve(lambda x, y=y, w=w: y + 0.05 * math.sin(math.pi * (x - (0.5 - w / 2)) / w), 0.5 - w / 2, 0.5 + w / 2, 0.085)


def g_rusrap(p):         # stencil «Р», slanted, a diagonal cut through the bowl
    p.text("Р", 0.52, 0.5, 0.98, skew=-0.14)
    p.line([(0.30, 0.62), (0.78, 0.30)], 0.035, cut=True)

def g_foreignrap(p):     # stencil «R», slanted, the leg cut off
    p.text("R", 0.5, 0.5, 0.95, skew=-0.18)
    p.poly([(0.55, 0.62), (0.95, 0.62), (0.95, 0.70), (0.55, 0.70)], cut=True)


def g_rap(p):            # a microphone: grille head, neck, stand
    p.rect(0.32, 0.04, 0.68, 0.50, r=0.18)
    for y in (0.18, 0.28, 0.38):
        p.line([(0.38, y), (0.62, y)], 0.035, cut=True)
    p.arc(0.20, 0.20, 0.80, 0.70, 0, 180, 0.07)
    p.rect(0.46, 0.68, 0.54, 0.86)
    p.rect(0.28, 0.84, 0.72, 0.94, r=0.05)

def g_phonk(p):          # stencil «Ф», slanted, cut across
    p.text("Ф", 0.5, 0.52, 0.98, skew=-0.12)
    p.line([(0.06, 0.62), (0.94, 0.62)], 0.035, cut=True)

def g_trap(p):           # a «T» with a drip
    p.text("T", 0.5, 0.44, 0.9, skew=-0.1)
    p.blobs([(0.56, 0.80, 0.07), (0.53, 0.66, 0.05)])


def g_rock(p):           # a fat zigzag bolt
    p.poly([(0.42, 0.04), (0.86, 0.04), (0.62, 0.38), (0.88, 0.38), (0.30, 0.96), (0.46, 0.54), (0.14, 0.54)])


def g_rusrock(p):        # «Ы», tilted
    p.text("Ы", 0.5, 0.52, 0.92, rot=8)


def g_hardrock(p):       # a flame with two licks
    outer = []
    for i in range(61):
        t = i / 60.0
        a = math.pi * 2 * t
        r = 0.30 * (1 - 0.55 * math.sin(a / 2) ** 6)
        outer.append((0.5 + r * math.sin(a) * (1.0 + 0.2 * math.cos(3 * a)), 0.62 - 0.45 * math.cos(a) * (0.5 + 0.5 * math.cos(a / 2))))
    p.circ(0.5, 0.66, 0.27)
    p.poly([(0.23, 0.66), (0.30, 0.38), (0.40, 0.48), (0.48, 0.06), (0.62, 0.40), (0.70, 0.28), (0.77, 0.66)])
    p.circ(0.5, 0.72, 0.11, cut=True)
    p.poly([(0.40, 0.72), (0.50, 0.46), (0.60, 0.72)], cut=True)

def g_postrock(p):       # a spiral
    pts = []
    for i in range(160):
        t = i / 159.0
        a = t * 3.6 * math.pi
        r = 0.04 + 0.36 * t
        pts.append((0.5 + r * math.cos(a), 0.5 + r * math.sin(a)))
    p.line(pts, 0.085)


def g_folkrock(p):       # a leaf on a stem, with a vein
    q = Pen(p.S)
    q.ell(0.30, 0.04, 0.70, 0.80)
    q.line([(0.50, 0.12), (0.50, 0.70)], 0.035, cut=True)
    for y in (0.30, 0.48):
        q.line([(0.50, y + 0.08), (0.62, y)], 0.03, cut=True)
        q.line([(0.50, y + 0.08), (0.38, y)], 0.03, cut=True)
    q.line([(0.50, 0.78), (0.50, 0.96)], 0.06)
    m = q.im.rotate(-35, Image.BICUBIC)
    p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
    p.d = ImageDraw.Draw(p.im)

def g_rnr(p):            # a vinyl record
    p.circ(0.5, 0.5, 0.42)
    p.arc(0.20, 0.20, 0.80, 0.80, 200, 320, 0.025, cut=True)
    p.circ(0.5, 0.5, 0.12, cut=True)
    p.circ(0.5, 0.5, 0.04)


def g_prog(p):           # an infinity loop
    pts = []
    for i in range(121):
        t = 2 * math.pi * i / 120
        pts.append((0.5 + 0.38 * math.cos(t) / (1 + math.sin(t) ** 2), 0.5 + 0.38 * math.sin(t) * math.cos(t) / (1 + math.sin(t) ** 2)))
    p.line(pts, 0.11)


def g_newwave(p):        # a prism
    p.poly([(0.5, 0.08), (0.92, 0.84), (0.08, 0.84)])
    p.poly([(0.5, 0.36), (0.68, 0.70), (0.32, 0.70)], cut=True)


def g_stoner(p):         # curls of smoke rising
    for cx, cy, r, w in ((0.38, 0.70, 0.18, 0.09), (0.60, 0.42, 0.15, 0.08), (0.44, 0.18, 0.10, 0.07)):
        p.arc(cx - r, cy - r, cx + r, cy + r, 120, 400, w)

def g_metal(p):          # a spiky crown
    p.poly([(0.06, 0.88), (0.06, 0.30), (0.26, 0.54), (0.38, 0.06), (0.52, 0.50), (0.68, 0.14), (0.94, 0.56), (0.94, 0.88)])


def g_numetal(p):        # two chain links
    p.rect(0.08, 0.30, 0.56, 0.62, r=0.16)
    p.rect(0.18, 0.40, 0.46, 0.52, r=0.06, cut=True)
    p.rect(0.44, 0.40, 0.92, 0.72, r=0.16)
    p.rect(0.54, 0.50, 0.82, 0.62, r=0.06, cut=True)


def g_metalcore(p):      # shards
    p.poly([(0.10, 0.20), (0.46, 0.08), (0.36, 0.52)])
    p.poly([(0.54, 0.14), (0.92, 0.36), (0.58, 0.58)])
    p.poly([(0.20, 0.62), (0.62, 0.66), (0.40, 0.94)])


def g_deathmetal(p):     # a thorn burst
    p.star(0.5, 0.5, 0.48, 0.14, 8, rot=-90)
    p.circ(0.5, 0.5, 0.18)
    p.circ(0.5, 0.5, 0.07, cut=True)

def g_industrial(p):     # a gear
    p.star(0.5, 0.5, 0.46, 0.36, 10, rot=0)
    p.circ(0.5, 0.5, 0.36)
    p.circ(0.5, 0.5, 0.14, cut=True)


def g_doom(p):           # a heavy slab with a crack
    p.rect(0.12, 0.24, 0.88, 0.80, r=0.06)
    p.line([(0.30, 0.24), (0.44, 0.48), (0.38, 0.60), (0.56, 0.80)], 0.04, cut=True)


def g_punk(p):           # a safety pin
    p.arc(0.18, 0.10, 0.82, 0.90, 300, 240, 0.08)
    p.circ(0.50, 0.14, 0.08)
    p.line([(0.30, 0.78), (0.70, 0.78)], 0.1)


def g_postpunk(p):       # an eye
    p.poly([(0.06, 0.5)] + [(0.06 + 0.88 * t, 0.5 - 0.32 * math.sin(math.pi * t)) for t in [i / 30 for i in range(31)]]
           + [(0.94 - 0.88 * t, 0.5 + 0.32 * math.sin(math.pi * t)) for t in [i / 30 for i in range(31)]])
    p.circ(0.5, 0.5, 0.16, cut=True)
    p.circ(0.5, 0.5, 0.08)


def g_alt(p):            # a splat
    p.blobs([(0.5, 0.52, 0.22), (0.24, 0.30, 0.09), (0.78, 0.26, 0.08), (0.84, 0.70, 0.07), (0.20, 0.76, 0.06), (0.60, 0.88, 0.05)])


def g_indie(p):          # a paper plane
    p.poly([(0.06, 0.48), (0.94, 0.12), (0.62, 0.90), (0.48, 0.58)])
    p.poly([(0.48, 0.58), (0.94, 0.12), (0.40, 0.80)], cut=False)
    p.line([(0.48, 0.58), (0.92, 0.14)], 0.03, cut=True)


def g_posthardcore(p):   # a cracked heart
    p.circ(0.32, 0.36, 0.22)
    p.circ(0.68, 0.36, 0.22)
    p.poly([(0.11, 0.44), (0.89, 0.44), (0.5, 0.92)])
    p.line([(0.5, 0.20), (0.42, 0.42), (0.56, 0.56), (0.48, 0.80)], 0.045, cut=True)


def g_pop(p):            # a puffy star
    p.star(0.5, 0.52, 0.46, 0.22, 5)


def g_ruspop(p):         # «Ё»
    p.text("Ё", 0.5, 0.54, 0.95, skew=-0.1)


def g_kpop(p):           # a heart with a sparkle
    p.circ(0.34, 0.40, 0.2)
    p.circ(0.66, 0.40, 0.2)
    p.poly([(0.15, 0.46), (0.85, 0.46), (0.5, 0.90)])
    p.star(0.82, 0.16, 0.12, 0.03, 4)


def g_disco(p):          # a mirror ball on a string
    p.circ(0.5, 0.56, 0.38)
    for y in (0.40, 0.56, 0.72):
        p.line([(0.10, y), (0.90, y)], 0.045, cut=True)
    for x in (0.36, 0.64):
        p.line([(x, 0.18), (x, 0.94)], 0.045, cut=True)
    p.line([(0.5, 0.02), (0.5, 0.18)], 0.04)
    p.star(0.84, 0.20, 0.10, 0.025, 4)

def g_hyperpop(p):       # a cluster of bubbles
    for cx, cy, r in ((0.34, 0.60, 0.22), (0.66, 0.40, 0.18), (0.70, 0.76, 0.11), (0.30, 0.24, 0.09)):
        p.circ(cx, cy, r)
        p.circ(cx - r * 0.3, cy - r * 0.3, r * 0.22, cut=True)


def g_electro(p):        # equaliser bars
    for i, h in enumerate((0.36, 0.70, 0.52, 0.86, 0.44)):
        x = 0.08 + i * 0.18
        p.rect(x, 0.5 - h / 2, x + 0.11, 0.5 + h / 2, r=0.055)

def g_dance(p):          # a sparkle burst
    p.star(0.42, 0.56, 0.38, 0.09, 4, rot=-90)
    p.star(0.78, 0.22, 0.16, 0.04, 4, rot=-90)


def g_techno(p):         # a 3x3 grid with a missing cell
    for i in range(3):
        for j in range(3):
            if (i, j) != (2, 0):
                x, y = 0.10 + i * 0.28, 0.10 + j * 0.28
                p.rect(x, y, x + 0.22, y + 0.22, r=0.05)


def g_house(p):          # a house with a round window
    p.poly([(0.5, 0.06), (0.94, 0.46), (0.82, 0.46), (0.82, 0.92), (0.18, 0.92), (0.18, 0.46), (0.06, 0.46)])
    p.circ(0.5, 0.62, 0.12, cut=True)


def g_trance(p):         # concentric rings
    for r, w in ((0.44, 0.07), (0.28, 0.07)):
        p.arc(0.5 - r, 0.5 - r, 0.5 + r, 0.5 + r, 0, 360, w)
    p.circ(0.5, 0.5, 0.09)


def g_breakbeat(p):      # a broken zigzag
    p.line([(0.06, 0.70), (0.28, 0.30), (0.46, 0.66)], 0.1)
    p.line([(0.56, 0.36), (0.74, 0.70), (0.94, 0.30)], 0.1)


def g_bass(p):           # a speaker
    p.rect(0.18, 0.06, 0.82, 0.94, r=0.12)
    p.circ(0.5, 0.62, 0.20, cut=True)
    p.circ(0.5, 0.62, 0.08)
    p.circ(0.5, 0.24, 0.07, cut=True)


def g_dnb(p):            # a double chevron
    for x in (0.10, 0.44):
        p.poly([(x, 0.10), (x + 0.20, 0.10), (x + 0.46, 0.5), (x + 0.20, 0.90), (x, 0.90), (x + 0.26, 0.5)])


def g_dubstep(p):        # a wobbly wave
    p.curve(lambda x: 0.5 + 0.28 * math.sin((x - 0.08) * 2.2 * math.pi) * (0.4 + 0.6 * x), 0.08, 0.92, 0.12)


def g_triphop(p):        # a drop in a ring
    p.arc(0.08, 0.08, 0.92, 0.92, 0, 360, 0.07)
    p.circ(0.5, 0.60, 0.16)
    p.poly([(0.35, 0.56), (0.5, 0.24), (0.65, 0.56)])


def g_idm(p):            # a maze
    p.arc(0.06, 0.06, 0.94, 0.94, 30, 330, 0.08)
    p.arc(0.22, 0.22, 0.78, 0.78, 210, 150, 0.08)
    p.circ(0.5, 0.5, 0.09)


def g_experimental(p):   # an atom
    for rot in (0, 60, 120):
        m = Image.new("L", (p.S, p.S), 0)
        ImageDraw.Draw(m).ellipse((p.S * 0.06, p.S * 0.34, p.S * 0.94, p.S * 0.66), outline=255, width=int(0.06 * p.S))
        m = m.rotate(rot, Image.BICUBIC)
        p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
        p.d = ImageDraw.Draw(p.im)
    p.circ(0.5, 0.5, 0.09)


def g_jazz(p):           # a sax-like hook with a bell
    p.arc(0.16, 0.30, 0.66, 0.92, 20, 200, 0.14)
    p.rect(0.54, 0.08, 0.68, 0.62, r=0.05)
    p.ell(0.50, 0.02, 0.92, 0.26)


def g_classical(p):      # an arch on columns
    p.rect(0.10, 0.40, 0.90, 0.92)
    p.d.pieslice((0.10 * p.S, 0.08 * p.S, 0.90 * p.S, 0.72 * p.S), 180, 360, fill=255)
    for x in (0.26, 0.50, 0.74):
        p.rect(x - 0.06, 0.48, x + 0.06, 0.92, r=0.03, cut=True)


def g_rnb(p):            # lips with a cupid's bow
    up = [(0.06, 0.52), (0.20, 0.36), (0.36, 0.24), (0.50, 0.34), (0.64, 0.24), (0.80, 0.36), (0.94, 0.52)]
    low = [(0.94, 0.52)] + [(0.94 - 0.88 * t, 0.52 + 0.30 * math.sin(math.pi * t)) for t in [i / 30 for i in range(31)]]
    p.poly(up + low)
    p.curve(lambda x: 0.54 + 0.03 * math.sin(math.pi * (x - 0.12) / 0.76), 0.14, 0.86, 0.04, cut=True)

def g_soul(p):           # a flower with separate petals
    for i in range(8):
        a = i * math.pi / 4
        p.circ(0.5 + 0.30 * math.cos(a), 0.5 + 0.30 * math.sin(a), 0.14)
    p.circ(0.5, 0.5, 0.20, cut=True)
    p.circ(0.5, 0.5, 0.14)

def g_funk(p):           # round sunglasses
    p.circ(0.27, 0.54, 0.21)
    p.circ(0.73, 0.54, 0.21)
    p.line([(0.42, 0.44), (0.50, 0.40), (0.58, 0.44)], 0.06)
    p.line([(0.08, 0.40), (0.02, 0.30)], 0.05)
    p.line([(0.92, 0.40), (0.98, 0.30)], 0.05)
    p.ell(0.14, 0.40, 0.26, 0.50, cut=True)
    p.ell(0.60, 0.40, 0.72, 0.50, cut=True)

def g_relax(p):          # a hammock-like smile between two posts... a cloud with a sun peeking
    p.circ(0.66, 0.36, 0.20)
    p.blobs([(0.30, 0.66, 0.15), (0.50, 0.54, 0.18), (0.70, 0.66, 0.14), (0.50, 0.72, 0.15)])

def g_meditation(p):     # a lotus: three pointed petals and two side leaves
    for a in (-48, -24, 0, 24, 48):
        q = Pen(p.S)
        q.poly([(0.5, 0.86)] + [(0.5 + 0.13 * math.sin(math.pi * t), 0.86 - 0.70 * t) for t in [i / 20 for i in range(21)]]
               + [(0.5 - 0.13 * math.sin(math.pi * t), 0.16 + 0.70 * t) for t in [i / 20 for i in range(21)]])
        m = q.im.rotate(a, Image.BICUBIC, center=(p.S * 0.5, p.S * 0.86))
        p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
        p.d = ImageDraw.Draw(p.im)
    for a in (-48, -24, 24, 48):
        pass

def g_lounge(p):         # a cocktail glass
    p.poly([(0.10, 0.12), (0.90, 0.12), (0.5, 0.56)])
    p.rect(0.46, 0.50, 0.54, 0.84)
    p.rect(0.26, 0.82, 0.74, 0.92, r=0.04)
    p.circ(0.76, 0.12, 0.08)


def g_ambient(p):        # mist: three soft waves
    for y, amp in ((0.28, 0.05), (0.50, 0.06), (0.72, 0.05)):
        p.curve(lambda x, y=y, amp=amp: y + amp * math.sin((x - 0.1) * 2.5 * math.pi), 0.08, 0.92, 0.09)

def g_newage(p):         # a crystal
    p.poly([(0.5, 0.04), (0.82, 0.34), (0.66, 0.96), (0.34, 0.96), (0.18, 0.34)])
    p.line([(0.18, 0.34), (0.82, 0.34)], 0.03, cut=True)
    p.line([(0.5, 0.04), (0.5, 0.96)], 0.03, cut=True)


def g_shanson(p):        # «Ш»
    p.text("Ш", 0.5, 0.52, 0.92, skew=-0.08)


def g_estrada(p):        # «Э» with a star
    p.text("Э", 0.44, 0.54, 0.90)
    p.star(0.82, 0.18, 0.14, 0.04, 4)


def g_folk(p):           # a feather
    p.poly([(0.80, 0.06)] + [(0.80 - 0.62 * t + 0.16 * math.sin(math.pi * t), 0.06 + 0.86 * t) for t in [i / 30 for i in range(31)]]
           + [(0.18 + 0.62 * t - 0.26 * math.sin(math.pi * t), 0.92 - 0.86 * t) for t in [i / 30 for i in range(31)]])
    p.line([(0.20, 0.92), (0.74, 0.14)], 0.03, cut=True)


def g_reggae(p):         # a sun over a hill
    p.circ(0.5, 0.46, 0.22)
    for i in range(8):
        a = i * math.pi / 4
        p.line([(0.5 + 0.30 * math.cos(a), 0.46 + 0.30 * math.sin(a)), (0.5 + 0.42 * math.cos(a), 0.46 + 0.42 * math.sin(a))], 0.07)
    p.rect(0.04, 0.80, 0.96, 0.96, r=0.08)


def g_country(p):        # a horseshoe
    p.arc(0.12, 0.06, 0.88, 0.82, 140, 400, 0.17)
    for x, y in ((0.20, 0.32), (0.80, 0.32), (0.14, 0.52), (0.86, 0.52)):
        p.circ(x, y, 0.025, cut=True)


def g_blues(p):          # a guitar body
    p.circ(0.42, 0.64, 0.28)
    p.circ(0.52, 0.36, 0.20)
    p.circ(0.46, 0.56, 0.08, cut=True)
    p.line([(0.56, 0.36), (0.86, 0.06)], 0.07)


def g_soundtrack(p):     # a film frame
    p.rect(0.08, 0.16, 0.92, 0.84, r=0.08)
    p.rect(0.24, 0.30, 0.76, 0.70, r=0.04, cut=True)
    for y in (0.24, 0.42, 0.58, 0.76):
        p.rect(0.11, y - 0.04, 0.18, y + 0.04, cut=True)
        p.rect(0.82, y - 0.04, 0.89, y + 0.04, cut=True)


def g_videogame(p):      # a gamepad
    p.rect(0.06, 0.30, 0.94, 0.74, r=0.2)
    p.rect(0.18, 0.47, 0.38, 0.55, cut=True)
    p.rect(0.24, 0.41, 0.32, 0.61, cut=True)
    p.circ(0.66, 0.46, 0.05, cut=True)
    p.circ(0.78, 0.56, 0.05, cut=True)


def g_latin(p):          # maracas
    for cx, rot in ((0.36, 18), (0.64, -18)):
        m = Image.new("L", (p.S, p.S), 0)
        dd = ImageDraw.Draw(m)
        dd.ellipse((p.S * (cx - 0.15), p.S * 0.10, p.S * (cx + 0.15), p.S * 0.50), fill=255)
        dd.rounded_rectangle((p.S * (cx - 0.04), p.S * 0.46, p.S * (cx + 0.04), p.S * 0.92), int(0.04 * p.S), fill=255)
        m = m.rotate(rot, Image.BICUBIC, center=(p.S * cx, p.S * 0.9))
        p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
        p.d = ImageDraw.Draw(p.im)


def g_anime(p):          # a sparkling star eye
    p.star(0.5, 0.5, 0.46, 0.18, 4, rot=-90)
    p.circ(0.5, 0.5, 0.10, cut=True)


# ---- moods
def g_sad(p):            # a drop and a little one
    p.circ(0.44, 0.64, 0.26)
    p.poly([(0.19, 0.58), (0.44, 0.06), (0.69, 0.58)])
    p.circ(0.80, 0.30, 0.09)


def g_energetic(p):      # a burst of rays
    p.star(0.5, 0.5, 0.48, 0.20, 7)


def g_calm(p):           # a curling wave
    pts = []
    for i in range(80):
        t = i / 79.0
        a = math.pi * 1.6 * t
        r = 0.30 * (1 - 0.65 * t)
        pts.append((0.56 + r * math.cos(math.pi - a), 0.48 - r * math.sin(math.pi - a)))
    p.line(pts, 0.13)
    p.curve(lambda x: 0.78 + 0.05 * math.sin(x * 2 * math.pi), 0.06, 0.94, 0.13)
    p.line([(0.26, 0.48), (0.16, 0.74)], 0.13)

def g_dark(p):           # a crescent
    p.circ(0.48, 0.5, 0.40)
    p.circ(0.66, 0.40, 0.34, cut=True)


def g_happy(p):          # a smiling sun
    p.star(0.5, 0.5, 0.48, 0.38, 12)
    p.circ(0.5, 0.5, 0.36)
    p.circ(0.38, 0.42, 0.05, cut=True)
    p.circ(0.62, 0.42, 0.05, cut=True)
    p.arc(0.32, 0.36, 0.68, 0.70, 20, 160, 0.05, cut=True)


def g_love(p):           # a heart
    p.circ(0.32, 0.38, 0.22)
    p.circ(0.68, 0.38, 0.22)
    p.poly([(0.11, 0.46), (0.89, 0.46), (0.5, 0.92)])


def g_nostalgia(p):      # a cassette
    p.rect(0.06, 0.20, 0.94, 0.80, r=0.1)
    p.circ(0.32, 0.46, 0.10, cut=True)
    p.circ(0.68, 0.46, 0.10, cut=True)
    p.rect(0.22, 0.62, 0.78, 0.80, r=0.04, cut=True)


def g_aggressive(p):     # fangs
    p.poly([(0.06, 0.10), (0.94, 0.10), (0.94, 0.30), (0.06, 0.30)])
    p.poly([(0.14, 0.28), (0.40, 0.28), (0.27, 0.86)])
    p.poly([(0.60, 0.28), (0.86, 0.28), (0.73, 0.86)])


def g_drive(p):          # speed: an arrow with streaks
    p.poly([(0.40, 0.18), (0.94, 0.5), (0.40, 0.82), (0.52, 0.5)])
    for y, x0 in ((0.32, 0.06), (0.5, 0.0), (0.68, 0.06)):
        p.line([(x0 + 0.06, y), (0.38, y)], 0.07)


def g_bold(p):           # a tilted crown
    m = Image.new("L", (p.S, p.S), 0)
    q = Pen(p.S)
    q.poly([(0.10, 0.80), (0.14, 0.30), (0.34, 0.52), (0.50, 0.18), (0.66, 0.52), (0.86, 0.30), (0.90, 0.80)])
    for x, y in ((0.14, 0.26), (0.50, 0.14), (0.86, 0.26)):
        q.circ(x, y, 0.06)
    m = q.im.rotate(-14, Image.BICUBIC)
    p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
    p.d = ImageDraw.Draw(p.im)


def g_night(p):          # a big moon with two stars
    p.circ(0.44, 0.54, 0.38)
    p.circ(0.62, 0.42, 0.32, cut=True)
    p.star(0.76, 0.18, 0.14, 0.04, 4)
    p.star(0.88, 0.48, 0.08, 0.025, 4)

def g_dreamy(p):         # a cloud with a star
    p.blobs([(0.30, 0.66, 0.13), (0.50, 0.54, 0.16), (0.70, 0.66, 0.13)])
    p.star(0.62, 0.20, 0.17, 0.05, 4)


def g_melancholy(p):     # a rain cloud with drops
    p.blobs([(0.30, 0.36, 0.13), (0.52, 0.28, 0.16), (0.72, 0.38, 0.12), (0.50, 0.42, 0.13)])
    for x, y in ((0.30, 0.72), (0.52, 0.80), (0.72, 0.70)):
        p.circ(x, y + 0.04, 0.06)
        p.poly([(x - 0.058, y + 0.035), (x, y - 0.08), (x + 0.058, y + 0.035)])

def g_workout(p):        # a dumbbell
    p.rect(0.04, 0.30, 0.20, 0.70, r=0.05)
    p.rect(0.80, 0.30, 0.96, 0.70, r=0.05)
    p.rect(0.18, 0.38, 0.30, 0.62, r=0.03)
    p.rect(0.70, 0.38, 0.82, 0.62, r=0.03)
    p.rect(0.28, 0.45, 0.72, 0.55)


def g_focus(p):          # a target
    for r in (0.44, 0.28):
        p.arc(0.5 - r, 0.5 - r, 0.5 + r, 0.5 + r, 0, 360, 0.08)
    p.circ(0.5, 0.5, 0.10)
    p.line([(0.5, 0.5), (0.94, 0.06)], 0.05)


def g_road(p):           # a road going into the distance
    p.poly([(0.38, 0.06), (0.62, 0.06), (0.94, 0.94), (0.06, 0.94)])
    for y0, y1, w in ((0.14, 0.26, 0.02), (0.36, 0.52, 0.03), (0.64, 0.86, 0.045)):
        p.poly([(0.5 - w / 2, y0), (0.5 + w / 2, y0), (0.5 + w, y1), (0.5 - w, y1)], cut=True)

def g_party(p):          # a party popper with confetti
    p.poly([(0.08, 0.94), (0.30, 0.42), (0.60, 0.72)])
    for cx, cy, a in ((0.52, 0.22, 30), (0.76, 0.16, -20), (0.84, 0.44, 50), (0.66, 0.36, -40)):
        q = Pen(p.S)
        q.rect(cx - 0.08, cy - 0.035, cx + 0.08, cy + 0.035, r=0.03)
        m = q.im.rotate(a, Image.BICUBIC, center=(cx * p.S, cy * p.S))
        p.im = Image.fromarray(np.maximum(np.asarray(p.im), np.asarray(m)))
        p.d = ImageDraw.Draw(p.im)
    p.circ(0.42, 0.20, 0.04)
    p.star(0.90, 0.80, 0.10, 0.03, 4)

def g_sleep(p):          # «Z z» with a tiny moon
    p.text("Z", 0.38, 0.60, 0.78, skew=-0.12)
    p.text("z", 0.78, 0.28, 0.42, skew=-0.12)
    p.circ(0.84, 0.82, 0.10)
    p.circ(0.90, 0.76, 0.08, cut=True)

def g_ru(p):             # stencil «Я», slanted, a cut across
    p.text("Я", 0.5, 0.52, 0.98, skew=-0.12)
    p.line([(0.06, 0.60), (0.94, 0.60)], 0.035, cut=True)

def g_foreign(p):        # a globe with meridians
    p.circ(0.5, 0.5, 0.44)
    p.arc(0.30, 0.06, 0.70, 0.94, 0, 360, 0.04, cut=True)
    p.line([(0.06, 0.5), (0.94, 0.5)], 0.04, cut=True)
    p.line([(0.5, 0.06), (0.5, 0.94)], 0.04, cut=True)
    p.arc(0.10, -0.30, 0.90, 0.40, 50, 130, 0.035, cut=True)
    p.arc(0.10, 0.60, 0.90, 1.30, 230, 310, 0.035, cut=True)

GLYPHS = {
    "any": g_lines,
    # rap
    "rusrap": g_rusrap, "foreignrap": g_foreignrap, "rap": g_rap, "phonk": g_phonk, "trap": g_trap,
    # rock
    "rock": g_rock, "rusrock": g_rusrock, "hardrock": g_hardrock, "postrock": g_postrock, "folkrock": g_folkrock,
    "rnr": g_rnr, "prog": g_prog, "newwave": g_newwave, "stoner": g_stoner,
    # metal
    "metal": g_metal, "numetal": g_numetal, "metalcore": g_metalcore, "deathmetal": g_deathmetal, "industrial": g_industrial,
    "doom": g_doom,
    # punk / alternative
    "punk": g_punk, "postpunk": g_postpunk, "alt": g_alt, "indie": g_indie, "posthardcore": g_posthardcore,
    # pop
    "pop": g_pop, "ruspop": g_ruspop, "kpop": g_kpop, "disco": g_disco, "hyperpop": g_hyperpop,
    # electronic
    "electro": g_electro, "dance": g_dance, "techno": g_techno, "house": g_house, "trance": g_trance,
    "breakbeat": g_breakbeat, "bass": g_bass, "dnb": g_dnb, "dubstep": g_dubstep, "triphop": g_triphop, "idm": g_idm,
    "experimental": g_experimental,
    # others
    "jazz": g_jazz, "classical": g_classical, "rnb": g_rnb, "soul": g_soul, "funk": g_funk,
    "relax": g_relax, "meditation": g_meditation, "lounge": g_lounge, "ambient": g_ambient, "newage": g_newage,
    "shanson": g_shanson, "estrada": g_estrada, "folk": g_folk, "reggae": g_reggae, "country": g_country, "blues": g_blues,
    "soundtrack": g_soundtrack, "videogame": g_videogame, "latin": g_latin, "anime": g_anime,
    # moods
    "sad": g_sad, "energetic": g_energetic, "calm": g_calm, "dark": g_dark, "happy": g_happy, "love": g_love,
    "nostalgia": g_nostalgia, "aggressive": g_aggressive, "drive": g_drive, "bold": g_bold, "night": g_night,
    "dreamy": g_dreamy, "melancholy": g_melancholy, "workout": g_workout, "focus": g_focus, "road": g_road,
    "party": g_party, "sleep": g_sleep,
    # language
    "ru": g_ru, "foreign": g_foreign,
}


def _blur(a, r):
    return np.asarray(Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r)),
                      dtype=np.float32) / 255.0


SOFTEN = {"rusrap": 0.006, "foreignrap": 0.006, "phonk": 0.006, "rusrock": 0.006, "ruspop": 0.006,
          "shanson": 0.006, "estrada": 0.006, "ru": 0.006, "sleep": 0.006, "trap": 0.008}


def mask(kind, n=160, soften=None):
    """The glyph's mask, n x n, corners rounded off (blur + soft threshold)."""
    ss = 4
    S = n * ss
    p = Pen(S)
    GLYPHS[kind](p)
    a = np.asarray(p.im, dtype=np.float32) / 255.0
    soften = SOFTEN.get(kind, 0.013) if soften is None else soften
    if soften:
        b = _blur(a, S * soften)
        a = np.clip((b - 0.5) / 0.06 + 0.5, 0, 1)
    return Image.fromarray((a * 255).astype(np.uint8)).resize((n, n), Image.LANCZOS)


def render(kind, n=160, white=False):
    """Matte-glass glyph in light grey with alpha (the app multiplies it by the tint), with padding for the glow."""
    pad = int(n * 0.16)
    N = n + 2 * pad
    m = Image.new("L", (N, N), 0)
    m.paste(mask(kind, n), (pad, pad))
    ma = np.asarray(m, dtype=np.float32) / 255.0
    # a soft inflated height: light from the top left, a shade towards the bottom right, a light rim
    h = (_blur(ma, n * 0.03) + _blur(ma, n * 0.07)) / 2 * ma
    gy, gx = np.gradient(h * 22.0)
    nz = 1.0 / np.sqrt(gx * gx + gy * gy + 1)
    diff = np.clip((-gx * -0.55 + -gy * -0.65) * nz + nz * 0.55, 0, 1.4)
    lum = np.clip(0.62 + 0.38 * diff, 0, 1)
    rim = np.clip(ma - _blur(ma, n * 0.012), 0, 1) * 2.0
    lum = np.clip(lum + rim * 0.35, 0, 1)
    if white:
        lum = np.clip(0.92 + 0.08 * diff, 0, 1)
    alpha = ma * (1.0 if white else 0.9)
    glow = _blur(ma, n * 0.08) * (0.0 if white else 0.30)
    a = np.clip(alpha + glow * (1 - alpha), 0, 1)
    l = (lum * alpha + 0.85 * glow * (1 - alpha)) / np.maximum(a, 1e-4)
    g = (np.clip(l, 0, 1) * 255).astype(np.uint8)
    return Image.fromarray(np.dstack([g, g, g, (a * 255).astype(np.uint8)]), "RGBA")
