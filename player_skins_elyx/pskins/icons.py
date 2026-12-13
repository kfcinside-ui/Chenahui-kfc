"""Player Skins: icons."""
import bisect
import colorsys
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from base_plugin import BasePlugin
from android_utils import run_on_ui_thread, OnClickListener, R as JRunnable
from ui.settings import Header, Divider, Switch, Selector, Text
from ui.bulletin import BulletinHelper
from hook_utils import find_class, get_private_field
from file_utils import get_plugins_dir
from java import jfloat, jint, jlong, jarray, dynamic_proxy
from java.util import Locale
from org.telegram.messenger import ApplicationLoader, AndroidUtilities, MediaController, UserConfig, LocaleController, SharedConfig
from .core import *  # noqa
from .util import *  # noqa


# ---------------------------------------------------------------- icons

def _mirror(ops):
    out = []
    for op in ops:
        k = op[0]
        if k in ("M", "L"):
            out.append((k, 24 - op[1], op[2]))
        elif k == "C":
            out.append((k, 24 - op[1], op[2], 24 - op[3], op[4], 24 - op[5], op[6]))
        elif k == "R":
            out.append((k, 24 - op[3], op[2], 24 - op[1], op[4], op[5]))
        elif k == "O":
            out.append((k, 24 - op[1], op[2], op[3]))
        else:
            out.append(op)
    return out


_HEART = [("M", 12, 20.3), ("C", 12, 20.3, 3.2, 14.6, 3.2, 8.9), ("C", 3.2, 6.1, 5.4, 4.2, 7.9, 4.2),
          ("C", 9.6, 4.2, 11.1, 5.1, 12, 6.5), ("C", 12.9, 5.1, 14.4, 4.2, 16.1, 4.2),
          ("C", 18.6, 4.2, 20.8, 6.1, 20.8, 8.9), ("C", 20.8, 14.6, 12, 20.3, 12, 20.3), ("Z",)]
_NEXT = [("M", 5.5, 4.6), ("L", 16.4, 12), ("L", 5.5, 19.4), ("Z",), ("R", 16.9, 4.6, 19.3, 19.4, 0.5)]
_NEXT_Y = [("M", 5, 4.6), ("L", 16.8, 12), ("L", 5, 19.4), ("Z",), ("R", 16.6, 4.6, 19.2, 19.4, 0.2)]
_REPEAT_A = [("M", 4, 11.2), ("L", 4, 9.6), ("C", 4, 7.6, 5.6, 6, 7.6, 6), ("L", 19.2, 6),
             ("M", 16.6, 3.4), ("L", 19.2, 6), ("L", 16.6, 8.6)]
_REPEAT_B = [("M", 20, 12.8), ("L", 20, 14.4), ("C", 20, 16.4, 18.4, 18, 16.4, 18), ("L", 4.8, 18),
             ("M", 7.4, 15.4), ("L", 4.8, 18), ("L", 7.4, 20.6)]
ICONS = {
    "chevron_down": [("s", 1.6, [("M", 5, 9), ("L", 12, 16), ("L", 19, 9)])],
    "more_v": [("f", 0, [("O", 12, 5, 1.8), ("O", 12, 12, 1.8), ("O", 12, 19, 1.8)])],
    "more_h": [("f", 0, [("O", 5, 12, 1.8), ("O", 12, 12, 1.8), ("O", 19, 12, 1.8)])],
    "play": [("f", 0, [("M", 7.4, 4.3), ("L", 20, 12), ("L", 7.4, 19.7), ("Z",)])],
    "pause": [("f", 0, [("R", 6, 4.5, 10, 19.5, 0.6), ("R", 14, 4.5, 18, 19.5, 0.6)])],
    "next": [("f", 0, _NEXT)],
    "prev": [("f", 0, _mirror(_NEXT))],
    "next_y": [("f", 0, _NEXT_Y)],
    "prev_y": [("f", 0, _mirror(_NEXT_Y))],
    "shuffle": [("s", 1.9, [("M", 3, 7), ("L", 6, 7), ("C", 9.4, 7, 10.6, 9.4, 12, 12), ("C", 13.4, 14.6, 14.6, 17, 18, 17),
                            ("L", 20.6, 17), ("M", 18.2, 14.4), ("L", 20.8, 17), ("L", 18.2, 19.6),
                            ("M", 3, 17), ("L", 6, 17), ("C", 8, 17, 9.2, 16.2, 10.2, 14.9),
                            ("M", 13.8, 9.1), ("C", 14.8, 7.8, 16, 7, 18, 7), ("L", 20.6, 7),
                            ("M", 18.2, 4.4), ("L", 20.8, 7), ("L", 18.2, 9.6)])],
    "repeat": [("s", 1.9, _REPEAT_A + _REPEAT_B)],
    "repeat_one": [("s", 1.9, _REPEAT_A + _REPEAT_B), ("s", 1.7, [("M", 10.6, 10.6), ("L", 12.4, 9.5), ("L", 12.4, 14.7)])],
    "heart": [("s", 1.9, _HEART)],
    "wave1": [("s", 2.2, [("M", 3.5, 12), ("C", 6.3, 7.6, 9.1, 7.6, 12, 12), ("C", 14.9, 16.4, 17.7, 16.4, 20.5, 12)])],
    "wave2": [("s", 2.0, [("M", 3.5, 9.6), ("C", 6.3, 5.6, 9.1, 5.6, 12, 9.6), ("C", 14.9, 13.6, 17.7, 13.6, 20.5, 9.6),
                          ("M", 3.5, 15.4), ("C", 6.3, 11.4, 9.1, 11.4, 12, 15.4), ("C", 14.9, 19.4, 17.7, 19.4, 20.5, 15.4)])],
    "wave3": [("s", 1.8, [("M", 3.5, 7.4), ("C", 6.3, 3.8, 9.1, 3.8, 12, 7.4), ("C", 14.9, 11, 17.7, 11, 20.5, 7.4),
                          ("M", 3.5, 12.6), ("C", 6.3, 9, 9.1, 9, 12, 12.6), ("C", 14.9, 16.2, 17.7, 16.2, 20.5, 12.6),
                          ("M", 3.5, 17.8), ("C", 6.3, 14.2, 9.1, 14.2, 12, 17.8), ("C", 14.9, 21.4, 17.7, 21.4, 20.5, 17.8)])],
    "heart_fill": [("f", 0, _HEART)],
    "note": [("f", 0, [("O", 8.6, 17.4, 3.3)]), ("s", 1.9, [("M", 11.7, 17.4), ("L", 11.7, 4.4), ("C", 14.6, 5.4, 17.2, 6.9, 18.6, 9.4)])],
    "heart_off": [("s", 1.9, _HEART), ("s", 1.9, [("M", 4.2, 3.6), ("L", 19.8, 20.4)])],
    "plus_circle": [("s", 1.3, [("O", 12, 12, 10.2), ("M", 12, 7.2), ("L", 12, 16.8), ("M", 7.2, 12), ("L", 16.8, 12)])],
    "check_circle": [("f", 0, [("O", 12, 12, 10.8)]), ("s", 1.8, [("M", 7.2, 12.4), ("L", 10.5, 15.6), ("L", 16.8, 9.2)], "bg")],
    "x": [("s", 1.5, [("M", 5.5, 5.5), ("L", 18.5, 18.5), ("M", 18.5, 5.5), ("L", 5.5, 18.5)])],
    "timer": [("s", 1.8, [("O", 12, 13.6, 7.6), ("M", 12, 13.6), ("L", 12, 9.4), ("M", 9.6, 3.2), ("L", 14.4, 3.2),
                          ("M", 12, 3.2), ("L", 12, 6)])],
    "devices": [("s", 1.7, [("M", 10, 5.2), ("L", 4.2, 5.2), ("C", 3.3, 5.2, 2.6, 5.9, 2.6, 6.8), ("L", 2.6, 15.6),
                            ("R", 12.6, 5.2, 21.4, 19.6, 1.4), ("O", 17, 14.6, 2.2)]),
                ("f", 0, [("O", 17, 8.9, 0.9), ("R", 5, 17.6, 8, 19.6, 0.3)])],
    "share": [("s", 1.6, [("O", 17.4, 5.6, 2.6), ("O", 6.6, 12, 2.6), ("O", 17.4, 18.4, 2.6),
                          ("M", 8.9, 10.7), ("L", 15.1, 6.9), ("M", 8.9, 13.3), ("L", 15.1, 17.1)])],
    "queue": [("s", 1.8, [("R", 3.6, 4.4, 20.4, 10.4, 3.0), ("M", 3.6, 14.6), ("L", 20.4, 14.6), ("M", 3.6, 19.2), ("L", 20.4, 19.2)])],
    "queue_list": [("s", 1.9, [("M", 4, 6.5), ("L", 20, 6.5), ("M", 4, 12), ("L", 20, 12), ("M", 4, 17.5), ("L", 13, 17.5)]),
                   ("f", 0, [("M", 16, 14.6), ("L", 21, 17.5), ("L", 16, 20.4), ("Z",)])],
    "list_bullets": [("f", 0, [("O", 5, 6.5, 1.7), ("O", 5, 12, 1.7), ("O", 5, 17.5, 1.7)]),
                     ("s", 2.0, [("M", 9.8, 6.5), ("L", 20.5, 6.5), ("M", 9.8, 12), ("L", 20.5, 12), ("M", 9.8, 17.5), ("L", 20.5, 17.5)])],
    "cast_y": [("s", 1.7, [("M", 11, 18.5), ("L", 5, 18.5), ("C", 3.9, 18.5, 3, 17.6, 3, 16.5), ("L", 3, 6.5),
                           ("C", 3, 5.4, 3.9, 4.5, 5, 4.5), ("L", 18.5, 4.5), ("C", 19.6, 4.5, 20.5, 5.4, 20.5, 6.5),
                           ("L", 20.5, 8.6), ("M", 5.5, 21), ("L", 10, 21)]),
               ("f", 0, [("R", 13.2, 11, 21.6, 21.6, 2.4)])],
    "upload": [("s", 1.8, [("M", 5, 13), ("L", 5, 18.4), ("C", 5, 19.3, 5.7, 20, 6.6, 20), ("L", 17.4, 20),
                           ("C", 18.3, 20, 19, 19.3, 19, 18.4), ("L", 19, 13), ("M", 12, 15.2), ("L", 12, 4),
                           ("M", 7.8, 8.2), ("L", 12, 4), ("L", 16.2, 8.2)])],
    "lyrics_y": [("s", 2.0, [("M", 4.5, 6), ("C", 4.5, 5, 5, 4.5, 6, 4.5), ("L", 14, 4.5), ("C", 15, 4.5, 15.5, 5, 15.5, 6),
                             ("M", 10, 4.5), ("L", 10, 19.5), ("M", 14.2, 10.5), ("L", 20, 10.5),
                             ("M", 14.2, 15), ("L", 20, 15), ("M", 10, 19.5), ("L", 20, 19.5)])],
    "download": [("s", 1.8, [("M", 12, 3.8), ("L", 12, 16), ("M", 6.8, 10.8), ("L", 12, 16), ("L", 17.2, 10.8),
                             ("M", 4.6, 20.2), ("L", 19.4, 20.2)])],
    "check": [("s", 1.9, [("M", 4.6, 12.6), ("L", 9.6, 17.6), ("L", 19.4, 6.8)])],
    "lock": [("s", 2.2, [("M", 8, 11), ("L", 8, 7.6), ("C", 8, 5.4, 9.8, 3.6, 12, 3.6), ("C", 14.2, 3.6, 16, 5.4, 16, 7.6),
                         ("L", 16, 11)]),
             ("f", 0, [("R", 4.8, 10.4, 19.2, 21, 2.4)])],
    "person": [("s", 1.7, [("O", 12, 8, 3.8), ("M", 5.2, 20), ("C", 5.2, 15.9, 8.2, 13.6, 12, 13.6),
                           ("C", 15.8, 13.6, 18.8, 15.9, 18.8, 20)])],
    "person_add": [("s", 1.7, [("O", 10, 8, 3.8), ("M", 3.2, 20), ("C", 3.2, 15.9, 6.2, 13.6, 10, 13.6),
                               ("C", 13.8, 13.6, 16.8, 15.9, 16.8, 20), ("M", 19.4, 6.2), ("L", 19.4, 12.2),
                               ("M", 16.4, 9.2), ("L", 22.4, 9.2)])],
    "comment": [("s", 1.8, [("M", 6, 16.6), ("L", 5.6, 16.6), ("C", 4.4, 16.6, 3.4, 15.6, 3.4, 14.4), ("L", 3.4, 6.6),
                            ("C", 3.4, 5.4, 4.4, 4.4, 5.6, 4.4), ("L", 18.4, 4.4), ("C", 19.6, 4.4, 20.6, 5.4, 20.6, 6.6),
                            ("L", 20.6, 14.4), ("C", 20.6, 15.6, 19.6, 16.6, 18.4, 16.6), ("L", 11.4, 16.6),
                            ("L", 6, 20.6), ("Z",), ("M", 8.2, 9), ("L", 15.8, 9), ("M", 8.2, 12.2), ("L", 15.8, 12.2)])],
}
_ICON_CACHE = {}


def build_path(ops):
    path = A.Path()
    cw = A.Path.Direction.CW
    for op in ops:
        k = op[0]
        if k == "M":
            path.moveTo(F(op[1]), F(op[2]))
        elif k == "L":
            path.lineTo(F(op[1]), F(op[2]))
        elif k == "C":
            path.cubicTo(F(op[1]), F(op[2]), F(op[3]), F(op[4]), F(op[5]), F(op[6]))
        elif k == "Z":
            path.close()
        elif k == "O":
            path.addCircle(F(op[1]), F(op[2]), F(op[3]), cw)
        elif k == "R":
            path.addRoundRect(F(op[1]), F(op[2]), F(op[3]), F(op[4]), F(op[5]), F(op[5]), cw)
    return path


def icon_bitmap(name, size_px, color=None, color2=None):
    """White mask when color is None (tint it with a color filter), otherwise final colors."""
    key = (name, size_px, color, color2)
    bmp = _ICON_CACHE.get(key)
    if bmp is not None:
        return bmp
    bmp = A.Bitmap.createBitmap(max(1, size_px), max(1, size_px), A.Bitmap.Config.ARGB_8888)
    canvas = A.Canvas(bmp)
    s = size_px / 24.0
    canvas.scale(F(s), F(s))
    paint_layers(canvas, name, color, color2)
    if len(_ICON_CACHE) > 200:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = bmp
    return bmp


def paint_layers(canvas, name, color=None, color2=None):
    """Draws an icon on a canvas already scaled to the 24-unit icon grid."""
    paint = A.Paint(1)
    for layer in ICONS[name]:
        kind, width, ops = layer[0], layer[1], layer[2]
        role = layer[3] if len(layer) > 3 else "fg"
        fg = WHITE if color is None else color
        paint.setColor(jint(fg if role == "fg" else (BLACK if color2 is None else color2)))
        if kind == "f":
            paint.setStyle(A.Paint.Style.FILL)
        else:
            paint.setStyle(A.Paint.Style.STROKE)
            paint.setStrokeWidth(F(width))
            paint.setStrokeCap(A.Paint.Cap.ROUND)
            paint.setStrokeJoin(A.Paint.Join.ROUND)
        canvas.drawPath(build_path(ops), paint)


# ---- animation frames (played by Btn through a native AnimationDrawable, no Python per frame)

_FRAME_CACHE = {}
MORPH_FRAMES = 10
POP_FRAMES = 18


def _inset_triangle(pts, d):
    """Moves a triangle's corners toward its incenter so that a stroke of width 2*d gives the original size."""
    (ax, ay), (bx, by), (cx, cy) = pts
    a = math.hypot(cx - bx, cy - by)
    b = math.hypot(ax - cx, ay - cy)
    c = math.hypot(bx - ax, by - ay)
    per = a + b + c
    ix, iy = (a * ax + b * bx + c * cx) / per, (a * ay + b * by + c * cy) / per
    area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2.0
    k = max(0.0, (area / (per / 2.0) - d) / (area / (per / 2.0)))
    return [(ix + (x - ix) * k, iy + (y - iy) * k) for x, y in pts]


def _play_quads(d):
    """The play triangle cut down the middle into two quads (TL, TR, BR, BL) to morph into the pause bars."""
    (ax, ay), (bx, by), (cx, cy) = _inset_triangle([(7.4, 4.3), (20, 12), (7.4, 19.7)], d)
    mx = (ax + bx) / 2.0
    t = (mx - ax) / (bx - ax)
    top = (mx, ay + (by - ay) * t)
    bot = (mx, cy + (by - cy) * t)
    return (((ax, ay), top, bot, (cx, cy)), (top, (bx, by), (bx, by), bot))


def _pause_quads(d):
    return tuple(((x0 + d, 4.5 + d), (x1 - d, 4.5 + d), (x1 - d, 19.5 - d), (x0 + d, 19.5 - d))
                 for x0, x1 in ((6, 10), (14, 18)))


def morph_frames(src, dst, size_px):
    """Bitmaps (white masks) for play <-> pause: each half of the triangle slides into a bar."""
    key = ("morph", src, dst, size_px)
    got = _FRAME_CACHE.get(key)
    if got is not None:
        return got
    d = 0.6
    qa = _play_quads(d) if src == "play" else _pause_quads(d)
    qb = _play_quads(d) if dst == "play" else _pause_quads(d)
    s = size_px / 24.0
    paint = A.Paint(1)
    paint.setColor(jint(WHITE))
    paint.setStyle(A.Paint.Style.FILL_AND_STROKE)
    paint.setStrokeWidth(F(2 * d))
    paint.setStrokeJoin(A.Paint.Join.ROUND)
    frames = []
    for i in range(1, MORPH_FRAMES):
        t = smooth(i / float(MORPH_FRAMES))
        bmp = A.Bitmap.createBitmap(max(1, size_px), max(1, size_px), A.Bitmap.Config.ARGB_8888)
        canvas = A.Canvas(bmp)
        canvas.scale(F(s), F(s))
        for q0, q1 in zip(qa, qb):
            path = A.Path()
            for j in range(4):
                x = q0[j][0] + (q1[j][0] - q0[j][0]) * t
                y = q0[j][1] + (q1[j][1] - q0[j][1]) * t
                if j == 0:
                    path.moveTo(F(x), F(y))
                else:
                    path.lineTo(F(x), F(y))
            path.close()
            canvas.drawPath(path, paint)
        frames.append(bmp)
    frames.append(icon_bitmap(dst, size_px))
    _cache_frames(key, frames)
    return frames


def _pop_scale(t):
    """Squash, overshoot, settle: 0.6 -> 1.2 -> 0.95 -> 1.0."""
    if t < 0.35:
        u = 1.0 - (1.0 - t / 0.35) ** 2
        return 0.6 + 0.6 * u
    if t < 0.7:
        return 1.2 - 0.25 * smooth((t - 0.35) / 0.35)
    return 0.95 + 0.05 * smooth((t - 0.7) / 0.3)


def pop_frames(name, icon_px, box_px, color=None, color2=None):
    """The 'liked' icon pops in with a small burst of dots around it. White masks unless colors are given."""
    key = ("pop", name, icon_px, box_px, color, color2)
    got = _FRAME_CACHE.get(key)
    if got is not None:
        return got
    side = max(icon_px, box_px)
    mid = side / 2.0
    dots = 8
    dot_paint = A.Paint(1)
    dot_paint.setStyle(A.Paint.Style.FILL)
    dot_col = WHITE if color is None else color
    frames = []
    for i in range(1, POP_FRAMES + 1):
        t = i / float(POP_FRAMES)
        bmp = A.Bitmap.createBitmap(side, side, A.Bitmap.Config.ARGB_8888)
        canvas = A.Canvas(bmp)
        if 0.2 < t < 0.95:
            u = (t - 0.2) / 0.75
            dist = icon_px * (0.45 + 0.4 * (1.0 - (1.0 - u) ** 2))
            dist = min(dist, mid - P(2))
            rad = P(1.7) * (1.0 - u)
            dot_paint.setColor(jint(with_alpha(dot_col, 1.0 - u * u)))
            for k in range(dots):
                ang = math.pi * 2.0 * k / dots - math.pi / 2.0 + (0.2 if k % 2 else 0.0)
                rr = dist * (0.82 if k % 2 else 1.0)
                canvas.drawCircle(F(mid + math.cos(ang) * rr), F(mid + math.sin(ang) * rr), F(max(0.5, rad)), dot_paint)
        sc = 1.0 if i == POP_FRAMES else _pop_scale(t)
        s = icon_px / 24.0 * sc
        canvas.save()
        canvas.translate(F(mid - 12.0 * s), F(mid - 12.0 * s))
        canvas.scale(F(s), F(s))
        paint_layers(canvas, name, color, color2)
        canvas.restore()
        frames.append(bmp)
    _cache_frames(key, frames)
    return frames


def _cache_frames(key, frames):
    if len(_FRAME_CACHE) > 12:
        _FRAME_CACHE.clear()
    _FRAME_CACHE[key] = frames


def swoosh_bitmap(w, h):
    """Soft white wave lines for the Yandex 'My Wave by track' card."""
    bmp = A.Bitmap.createBitmap(max(1, w), max(1, h), A.Bitmap.Config.ARGB_8888)
    canvas = A.Canvas(bmp)
    paint = A.Paint(1)
    paint.setStyle(A.Paint.Style.STROKE)
    paint.setStrokeCap(A.Paint.Cap.ROUND)
    curves = [
        (-0.02, 0.95, 0.10, 0.10, 0.20, 1.10, 0.34, 0.45, 4.0, 0.07),
        (-0.02, 0.95, 0.10, 0.10, 0.20, 1.10, 0.34, 0.45, 1.6, 0.45),
        (0.00, 0.62, 0.12, 0.30, 0.22, 0.95, 0.30, 0.70, 1.0, 0.18),
        (0.62, 0.88, 0.76, 0.20, 0.88, 0.95, 1.02, 0.30, 4.0, 0.07),
        (0.62, 0.88, 0.76, 0.20, 0.88, 0.95, 1.02, 0.30, 1.6, 0.45),
        (0.70, 0.62, 0.82, 0.38, 0.92, 0.80, 1.02, 0.55, 1.0, 0.18),
    ]
    for x0, y0, c1x, c1y, c2x, c2y, x1, y1, width, alpha in curves:
        path = A.Path()
        path.moveTo(F(x0 * w), F(y0 * h))
        path.cubicTo(F(c1x * w), F(c1y * h), F(c2x * w), F(c2y * h), F(x1 * w), F(y1 * h))
        paint.setStrokeWidth(F(P(width)))
        paint.setColor(jint(with_alpha(WHITE, alpha)))
        canvas.drawPath(path, paint)
    return bmp


__all__ = [
    '_mirror',
    '_HEART',
    '_NEXT',
    '_NEXT_Y',
    '_REPEAT_A',
    '_REPEAT_B',
    'ICONS',
    '_ICON_CACHE',
    'build_path',
    'icon_bitmap',
    'swoosh_bitmap',
    'paint_layers',
    '_FRAME_CACHE',
    'MORPH_FRAMES',
    'POP_FRAMES',
    '_inset_triangle',
    '_play_quads',
    '_pause_quads',
    'morph_frames',
    '_pop_scale',
    'pop_frames',
    '_cache_frames',
]
