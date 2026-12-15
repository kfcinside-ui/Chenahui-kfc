import hashlib
import json
import math
import os
import queue
import random
import re
import threading
import time
import traceback
import zipfile
from collections import OrderedDict
from base_plugin import BasePlugin, MethodHook, MenuItemData, MenuItemType
try:
    from base_plugin import AppEvent
except Exception:
    AppEvent = None
from android_utils import log as _sdk_log, run_on_ui_thread, R as JRunnable
from client_utils import send_request, get_last_fragment
from ui.settings import Header, Divider, Switch, Selector, Input, Text
from ui.bulletin import BulletinHelper
from ui.alert import AlertDialogBuilder
from hook_utils import find_class
from file_utils import get_plugins_dir, ensure_dir_exists
from java import jfloat, jint, jlong, jarray
from java.lang import Integer, Long, Boolean
from java.util import ArrayList, Locale
from org.telegram.tgnet import TLRPC
from org.telegram.messenger import (
    ApplicationLoader,
    ChatObject,
    LocaleController,
    MediaController,
    MessageObject,
    MessagesController,
    MessagesStorage,
    NotificationCenter,
    SharedConfig,
    UserConfig,
)
from .core import *
from .storage import *
from .net import *
from .engine import *
from .tg import *
from .hooks import *
from .panel import *


EN.update({
    "Настроение волны — листайте ниже": "The wave's mood: swipe below",
    "Выберите настроение": "Pick a mood",
    "Волна подстроится под него": "The wave will follow it",
    "Нет каналов-источников": "No source channels",
    "Добавьте канал — волна возьмёт треки оттуда": "Add a channel and the wave will take tracks from it",
    "Серия · %s": "Streak · %s",
    "Выберите вайб ниже": "Pick a vibe below",
    "Настроить волну": "Customize wave", "по занятию": "by activity", "по настроению": "by mood", "по языку": "by language",
    "Русский": "Russian", "Зарубежный": "Foreign", "Сбросить": "Reset",
    "Волна сразу начнёт его играть": "The wave will play it right away",
    "Выше уровня нет · рекорд %d": "Top level · record %d",
    "до «{name}» {left} · рекорд {best}": "{left} to «{name}» · record {best}",
})
WAVE_KEYS = {"Любое": "any", "Грустное": "sad", "Бодрое": "energetic", "Спокойное": "calm", "Мрачное": "dark"}
def wave_asset(name):
    return asset_bitmap("wave/" + name)
WAVE_ASSETS = ["wave/" + n for n in (
    "bg_smoke_a.webp", "bg_smoke_b.webp", "spark.png", "bubble.png", "plate_deep.png", "vdome_body.png", "vdome_sheen.png",
    "glyph_any.png")]
MOOD_COLORS = {None: 0xFFB9BECB, "Грустное": 0xFF4A5CFF, "Бодрое": 0xFFFF7A1A, "Спокойное": 0xFF14BEC8, "Мрачное": 0xFF8A2EC0}
SCREEN_BG = 0xFF06060A
ABYSS_INK, ABYSS_HI, ABYSS_DIM = 0xFF4E9CCB, 0xFF7DBDE3, 0xFF56778C
def _sgn(c):
    c = int(c) & 0xFFFFFFFF
    return c - 0x100000000 if c & 0x80000000 else c
def _with_alpha(c, a):
    return _sgn((max(0, min(255, int(a * 255))) << 24) | (int(c) & 0xFFFFFF))
def _mix(c1, c2, t):
    out = 0xFF000000
    for sh in (16, 8, 0):
        a, b = (int(c1) >> sh) & 255, (int(c2) >> sh) & 255
        out |= int(a + (b - a) * t) << sh
    return _sgn(out)
def _mood_color(engine):
    try:
        i = engine.mood()
        return _sgn(MOOD_COLORS.get(MOODS[i][0] if i is not None else None, MOOD_COLORS[None]))
    except Exception:
        return _sgn(MOOD_COLORS[None])
class WaveScreen:
    TICK_MS = 500
    def __init__(self, plugin, host, bar, tab):
        self.p = plugin
        self.host = host
        self.bar = bar
        self.tab = tab
        self.ctx = host.getContext()
        self.root = None
        self.content = None
        self.blobs = []
        self.anims = []
        self.pulses = []
        self.sig = None
        self.color = None
        self.play_icon = None
        self.handler = None
        self.runner = None
        self.open = False
        self.prev_tab = None
        self._keep = []
        self.sec = {}
        self._pulse_lists = {"head": [], "vibes": [], "streak": []}
        self._target = None
        self._head_sig = None
        self._vib_sig = None
        self._vib_done = False
        self._vib_building = False
        self._vib_want = None
        self._vib_gen = 0
        self._vib_cells = []
        self._vib_items = []
        self._vib_sel = None
        self._vib_floats = []
        self._vib_keep = []
        self._vib_click = None
        self._cf_cache = {}
        self._dome_cs = {}
        self._streak_frac = None
        self._icons = {}
        self._dens = dp_density(refresh=True)
    def dp(self, v):
        return dp_px(v, self._dens)
    def _lp(self, w, h, gravity=None, margins=None):
        from android.widget import FrameLayout
        lp = FrameLayout.LayoutParams(int(w), int(h))
        if gravity is not None:
            lp.gravity = int(gravity)
        if margins is not None:
            lp.setMargins(*[int(m) for m in margins])
        return lp
    def _llp(self, w, h, weight=None, margins=None):
        from android.widget import LinearLayout
        lp = LinearLayout.LayoutParams(int(w), int(h)) if weight is None else LinearLayout.LayoutParams(int(w), int(h), float(weight))
        if margins is not None:
            lp.setMargins(*[int(m) for m in margins])
        return lp
    def _round(self, color, radius, stroke=None, oval=False):
        from android.graphics.drawable import GradientDrawable
        d = GradientDrawable()
        if oval:
            d.setShape(1)
        else:
            d.setCornerRadius(jfloat(float(radius)))
        d.setColor(jint(color))
        if stroke is not None:
            d.setStroke(jint(stroke[0]), jint(stroke[1]))
        return d
    def _text(self, text, sp, color, weight="regular", center=False, lines=1):
        from android.widget import TextView
        from android.view import Gravity
        from android.graphics import Typeface
        from org.telegram.messenger import AndroidUtilities
        tv = TextView(self.ctx)
        tv.setText(text)
        tv.setTextSize(float(sp))
        tv.setTextColor(jint(color))
        if weight == "black":
            tv.setTypeface(Typeface.create("sans-serif-black", Typeface.NORMAL))
        elif weight == "medium":
            tv.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL))
        elif weight == "bold":
            tv.setTypeface(AndroidUtilities.bold())
        if center:
            tv.setGravity(Gravity.CENTER)
        tv.setMaxLines(lines)
        try:
            from android.text import TextUtils
            tv.setEllipsize(TextUtils.TruncateAt.END)
        except Exception:
            pass
        return tv
    def _click(self, view, fn, refresh=True):
        from android_utils import OnClickListener
        def handler(v):
            try:
                v.animate().cancel()
                v.setScaleX(jfloat(0.94))
                v.setScaleY(jfloat(0.94))
                v.animate().scaleX(jfloat(1.0)).scaleY(jfloat(1.0)).setDuration(jlong(180)).start()
            except Exception:
                pass
            try:
                fn()
            except Exception:
                wlog_exc("wave screen click")
            if refresh:
                ui(lambda: self.refresh(force=True), 120)
        view.setOnClickListener(OnClickListener(handler))
        return view
    def _icon(self, kind, size, color):
        n = max(8, int(size))
        key = (kind, n, int(color))
        bmp = self._icons.get(key)
        if bmp is None:
            if len(self._icons) >= 40:
                self._icons.clear()
            bmp = self._icons[key] = self._icon_draw(kind, n, color)
        return bmp
    def _icon_draw(self, kind, n, color):
        from android.graphics import Bitmap, Canvas, Paint, Path
        bmp = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        cv = Canvas(bmp)
        s = n / 24.0
        cv.scale(jfloat(s), jfloat(s))
        paint = Paint(1)
        paint.setColor(jint(color))
        stroke = kind in ("wave", "close", "gear")
        if stroke:
            paint.setStyle(Paint.Style.STROKE)
            paint.setStrokeWidth(jfloat(2.2))
            paint.setStrokeCap(Paint.Cap.ROUND)
            paint.setStrokeJoin(Paint.Join.ROUND)
        path = Path()
        if kind == "wave":
            for y in (8.6, 15.4):
                path.moveTo(jfloat(3.0), jfloat(y))
                path.cubicTo(jfloat(7.0), jfloat(y - 4.6), jfloat(9.0), jfloat(y - 4.6), jfloat(12.0), jfloat(y))
                path.cubicTo(jfloat(15.0), jfloat(y + 4.6), jfloat(17.0), jfloat(y + 4.6), jfloat(21.0), jfloat(y))
        elif kind == "heart":
            path.moveTo(jfloat(12), jfloat(21))
            path.cubicTo(jfloat(5), jfloat(15.5), jfloat(2), jfloat(12.3), jfloat(2), jfloat(8.5))
            path.cubicTo(jfloat(2), jfloat(5.4), jfloat(4.4), jfloat(3), jfloat(7.5), jfloat(3))
            path.cubicTo(jfloat(9.3), jfloat(3), jfloat(10.9), jfloat(3.8), jfloat(12), jfloat(5.1))
            path.cubicTo(jfloat(13.1), jfloat(3.8), jfloat(14.7), jfloat(3), jfloat(16.5), jfloat(3))
            path.cubicTo(jfloat(19.6), jfloat(3), jfloat(22), jfloat(5.4), jfloat(22), jfloat(8.5))
            path.cubicTo(jfloat(22), jfloat(12.3), jfloat(19), jfloat(15.5), jfloat(12), jfloat(21))
            path.close()
        elif kind == "heart_line":
            paint.setStyle(Paint.Style.STROKE)
            paint.setStrokeWidth(jfloat(2.0))
            return self._icon_path_heart(bmp, cv, paint)
        elif kind == "star":
            import math as _m
            for j in range(8):
                r = 10.5 if j % 2 == 0 else 3.2
                a = j * _m.pi / 4 - _m.pi / 2
                x, y = 12 + r * _m.cos(a), 12 + r * _m.sin(a)
                if j == 0:
                    path.moveTo(jfloat(x), jfloat(y))
                else:
                    path.lineTo(jfloat(x), jfloat(y))
            path.close()
        elif kind == "bolt":
            for j, (x, y) in enumerate(((14, 2), (4.5, 13.5), (11, 13.5), (9, 22), (19.5, 10), (13, 10))):
                if j == 0:
                    path.moveTo(jfloat(x), jfloat(y))
                else:
                    path.lineTo(jfloat(x), jfloat(y))
            path.close()
        elif kind == "play":
            path.moveTo(jfloat(7.5), jfloat(4.5))
            path.lineTo(jfloat(20), jfloat(12))
            path.lineTo(jfloat(7.5), jfloat(19.5))
            path.close()
        elif kind == "pause":
            cv.drawRoundRect(jfloat(6), jfloat(4.5), jfloat(10), jfloat(19.5), jfloat(1), jfloat(1), paint)
            cv.drawRoundRect(jfloat(14), jfloat(4.5), jfloat(18), jfloat(19.5), jfloat(1), jfloat(1), paint)
            return bmp
        elif kind == "stop":
            cv.drawRoundRect(jfloat(6), jfloat(6), jfloat(18), jfloat(18), jfloat(2), jfloat(2), paint)
            return bmp
        elif kind == "close":
            path.moveTo(jfloat(6), jfloat(6))
            path.lineTo(jfloat(18), jfloat(18))
            path.moveTo(jfloat(18), jfloat(6))
            path.lineTo(jfloat(6), jfloat(18))
        elif kind == "gear":
            cv.drawCircle(jfloat(12), jfloat(12), jfloat(3.2), paint)
            import math as _m
            for j in range(8):
                a = j * _m.pi / 4
                path.moveTo(jfloat(12 + 6.2 * _m.cos(a)), jfloat(12 + 6.2 * _m.sin(a)))
                path.lineTo(jfloat(12 + 9.0 * _m.cos(a)), jfloat(12 + 9.0 * _m.sin(a)))
            cv.drawCircle(jfloat(12), jfloat(12), jfloat(6.2), paint)
        cv.drawPath(path, paint)
        return bmp
    def _icon_path_heart(self, bmp, cv, paint):
        from android.graphics import Path
        path = Path()
        path.moveTo(jfloat(12), jfloat(20.5))
        path.cubicTo(jfloat(5.2), jfloat(15.2), jfloat(2.5), jfloat(12.2), jfloat(2.5), jfloat(8.6))
        path.cubicTo(jfloat(2.5), jfloat(5.7), jfloat(4.7), jfloat(3.6), jfloat(7.5), jfloat(3.6))
        path.cubicTo(jfloat(9.3), jfloat(3.6), jfloat(10.9), jfloat(4.5), jfloat(12), jfloat(5.9))
        path.cubicTo(jfloat(13.1), jfloat(4.5), jfloat(14.7), jfloat(3.6), jfloat(16.5), jfloat(3.6))
        path.cubicTo(jfloat(19.3), jfloat(3.6), jfloat(21.5), jfloat(5.7), jfloat(21.5), jfloat(8.6))
        path.cubicTo(jfloat(21.5), jfloat(12.2), jfloat(18.8), jfloat(15.2), jfloat(12), jfloat(20.5))
        path.close()
        cv.drawPath(path, paint)
        return bmp
    def _image(self, bmp, size, gravity=None):
        from android.widget import ImageView
        iv = ImageView(self.ctx)
        iv.setScaleType(ImageView.ScaleType.CENTER)
        iv.setImageBitmap(bmp)
        return iv
    def _circle_button(self, kind, size, bg, ink, fn, refresh=True):
        from android.widget import FrameLayout
        box = FrameLayout(self.ctx)
        box.setBackground(self._round(bg, 0, oval=True))
        iv = self._image(self._icon(kind, self.dp(size * 0.46), ink), size)
        box.addView(iv, self._lp(-1, -1))
        self._click(box, fn, refresh)
        return box, iv
    def _glow_bitmap(self):
        from android.graphics import Bitmap, Canvas, Paint, RadialGradient, Shader
        n = 160
        bmp = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        paint = Paint(1)
        colors = jarray(jint)([_sgn(0xFFFFFFFF), _sgn(0x88FFFFFF), _sgn(0x22FFFFFF), _sgn(0x00FFFFFF)])
        stops = jarray(jfloat)([0.0, 0.35, 0.7, 1.0])
        paint.setShader(RadialGradient(jfloat(n / 2.0), jfloat(n / 2.0), jfloat(n / 2.0), colors, stops, Shader.TileMode.CLAMP))
        Canvas(bmp).drawCircle(jfloat(n / 2.0), jfloat(n / 2.0), jfloat(n / 2.0), paint)
        return bmp
    def _ribbon_bitmap(self, w, h, period):
        import math as _m
        from android.graphics import Bitmap, Canvas, Paint, Path, BlurMaskFilter
        bmp = Bitmap.createBitmap(int(w), int(h), Bitmap.Config.ARGB_8888)
        cv = Canvas(bmp)
        for j in range(6):
            paint = Paint(1)
            paint.setStyle(Paint.Style.STROKE)
            paint.setStrokeWidth(jfloat(self.dp(9 if j % 2 == 0 else 3)))
            paint.setColor(jint(_with_alpha(0xFFFFFFFF, 0.09 if j % 2 == 0 else 0.13)))
            try:
                paint.setMaskFilter(BlurMaskFilter(jfloat(self.dp(6 if j % 2 == 0 else 2)), BlurMaskFilter.Blur.NORMAL))
            except Exception:
                pass
            path = Path()
            base = h * (0.18 + 0.12 * j)
            amp = h * (0.07 + 0.015 * j)
            steps = int(w / self.dp(4))
            for i in range(steps + 1):
                x = w * i / float(steps)
                y = base + amp * _m.sin(x / period * 2 * _m.pi + j * 1.1)
                if i == 0:
                    path.moveTo(jfloat(x), jfloat(y))
                else:
                    path.lineTo(jfloat(x), jfloat(y))
            cv.drawPath(path, paint)
        return bmp
    def _build_background_drawn(self, root):
        from android.widget import FrameLayout, ImageView
        from android.graphics.drawable import GradientDrawable
        from org.telegram.messenger import AndroidUtilities
        w = int(AndroidUtilities.displaySize.x)
        h = int(AndroidUtilities.displaySize.y)
        bg = FrameLayout(self.ctx)
        root.addView(bg, self._lp(-1, -1))
        glow = self._glow_bitmap()
        col = self.color
        specs = ((0.15, 0.10, 1.25, 0.85, col), (0.75, 0.22, 1.0, 0.60, _mix(col, _sgn(0xFFFFFFFF), 0.25)),
                 (0.40, 0.42, 1.3, 0.40, _mix(col, _sgn(0xFF000000), 0.35)), (0.0, 0.38, 0.8, 0.55, _mix(col, _sgn(0xFFFF3CA0), 0.4)))
        self.blobs = []
        for (fx, fy, fs, alpha, c) in specs:
            size = int(w * fs)
            iv = ImageView(self.ctx)
            iv.setScaleType(ImageView.ScaleType.FIT_XY)
            iv.setImageBitmap(glow)
            iv.setColorFilter(jint(c))
            iv.setAlpha(jfloat(alpha))
            bg.addView(iv, self._lp(size, size, 51, (int(w * fx - size * 0.35), int(h * fy - size * 0.35), 0, 0)))
            self.blobs.append((iv, c))
        period = self.dp(260)
        rw = period * (int(w / period) + 3)
        ribbon = ImageView(self.ctx)
        ribbon.setScaleType(ImageView.ScaleType.FIT_XY)
        ribbon.setImageBitmap(self._ribbon_bitmap(rw, int(h * 0.42), period))
        bg.addView(ribbon, self._lp(rw, int(h * 0.42), 51, (0, int(h * 0.06), 0, 0)))
        self.ribbon = (ribbon, period)
        fade = GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                                jarray(jint)([_with_alpha(SCREEN_BG, 0.0), _with_alpha(SCREEN_BG, 0.82), _sgn(SCREEN_BG)]))
        from android.view import View
        fv = View(self.ctx)
        fv.setBackground(fade)
        bg.addView(fv, self._lp(-1, int(h * 0.62), 80))
    def _smoke_tint(self, col, i):
        return _mix(col, _sgn(0xFFFFFFFF), 0.62 if i == 0 else 0.5)
    def _build_background(self, root):
        a, b = wave_asset("bg_smoke_a.webp"), wave_asset("bg_smoke_b.webp")
        self.smoke = a is not None and b is not None
        if not self.smoke:
            return self._build_background_drawn(root)
        from android.widget import FrameLayout, ImageView
        from android.graphics.drawable import GradientDrawable
        from android.view import View
        from org.telegram.messenger import AndroidUtilities
        w = int(AndroidUtilities.displaySize.x)
        h = int(AndroidUtilities.displaySize.y) + int(AndroidUtilities.statusBarHeight)
        bg = FrameLayout(self.ctx)
        root.addView(bg, self._lp(-1, -1))
        self.blobs = []
        ow, oh = int(w * 1.16), int(h * 1.08)
        for i, (bmp, alpha) in enumerate(((a, 1.0), (b, 0.45))):
            iv = ImageView(self.ctx)
            iv.setScaleType(ImageView.ScaleType.FIT_XY)
            iv.setImageBitmap(bmp)
            c = self._smoke_tint(self.color, i)
            iv.setColorFilter(jint(c))
            iv.setAlpha(jfloat(alpha))
            bg.addView(iv, self._lp(ow, oh, 51, (-(ow - w) // 2, -(oh - h) // 3, 0, 0)))
            self.blobs.append((iv, c))
        fade = GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                                jarray(jint)([_with_alpha(SCREEN_BG, 0.0), _with_alpha(SCREEN_BG, 0.55), _sgn(SCREEN_BG)]))
        fv = View(self.ctx)
        fv.setBackground(fade)
        bg.addView(fv, self._lp(-1, int(h * 0.36), 80))
    def _start_background(self):
        from android.animation import ObjectAnimator, ValueAnimator
        from android.view.animation import LinearInterpolator, AccelerateDecelerateInterpolator
        self._stop_background()
        if getattr(self, "smoke", False):
            moves = (((-18, 14, 1.06), 23000), ((22, -16, 1.08), 17000))
            for (iv, _), ((dx, dy, sc), ms) in zip(self.blobs, moves):
                for prop, a, b in (("translationX", 0.0, float(self.dp(dx))), ("translationY", 0.0, float(self.dp(dy))),
                                   ("scaleX", 1.0, sc), ("scaleY", 1.0, sc)):
                    an = ObjectAnimator.ofFloat(iv, prop, jarray(jfloat)([a, b]))
                    an.setDuration(jlong(ms))
                    an.setRepeatCount(ValueAnimator.INFINITE)
                    an.setRepeatMode(ValueAnimator.REVERSE)
                    an.setInterpolator(AccelerateDecelerateInterpolator())
                    an.start()
                    self.anims.append(an)
            an = ObjectAnimator.ofFloat(self.blobs[1][0], "alpha", jarray(jfloat)([0.18, 0.72]))
            an.setDuration(jlong(9000))
            an.setRepeatCount(ValueAnimator.INFINITE)
            an.setRepeatMode(ValueAnimator.REVERSE)
            an.setInterpolator(AccelerateDecelerateInterpolator())
            an.start()
            self.anims.append(an)
            return
        moves = ((60, 80, 1.15, 17000), (-70, 50, 0.9, 21000), (50, -60, 1.2, 15000), (-40, -70, 1.1, 19000))
        for (iv, _), (dx, dy, sc, ms) in zip(self.blobs, moves):
            for prop, a, b in (("translationX", 0.0, float(self.dp(dx))), ("translationY", 0.0, float(self.dp(dy))),
                               ("scaleX", 1.0, sc), ("scaleY", 1.0, sc)):
                an = ObjectAnimator.ofFloat(iv, prop, jarray(jfloat)([a, b]))
                an.setDuration(jlong(ms))
                an.setRepeatCount(ValueAnimator.INFINITE)
                an.setRepeatMode(ValueAnimator.REVERSE)
                an.setInterpolator(AccelerateDecelerateInterpolator())
                an.start()
                self.anims.append(an)
        ribbon, period = self.ribbon
        an = ObjectAnimator.ofFloat(ribbon, "translationX", jarray(jfloat)([0.0, -float(period)]))
        an.setDuration(jlong(26000))
        an.setRepeatCount(ValueAnimator.INFINITE)
        an.setInterpolator(LinearInterpolator())
        an.start()
        self.anims.append(an)
    def _stop_background(self):
        anims, self.anims = self.anims, []
        for an in anims:
            try:
                an.cancel()
            except Exception:
                pass
    def _recolor(self, col):
        if col == self.color:
            return
        from android.animation import ObjectAnimator
        if getattr(self, "smoke", False):
            targets = tuple(self._smoke_tint(col, i) for i in range(len(self.blobs)))
        else:
            targets = (col, _mix(col, _sgn(0xFFFFFFFF), 0.25), _mix(col, _sgn(0xFF000000), 0.35), _mix(col, _sgn(0xFFFF3CA0), 0.4))
        for i, ((iv, old), new) in enumerate(zip(self.blobs, targets)):
            try:
                an = ObjectAnimator.ofArgb(iv, "colorFilter", jarray(jint)([int(old), int(new)]))
                an.setDuration(jlong(900))
                an.start()
            except Exception:
                iv.setColorFilter(jint(new))
            self.blobs[i] = (iv, new)
        self.color = col
    def is_open(self):
        return self.open
    def alive(self):
        try:
            return self.root is not None and self.root.getParent() is not None and bool(self.root.isAttachedToWindow())
        except Exception:
            return False
    def drop(self):
        self.open = False
        self._vib_gen += 1
        for fn in (self._stop_tick, self._stop_background, self._stop_pulses):
            try:
                fn()
            except Exception:
                pass
        try:
            if self.root is not None and self.root.getParent() is not None:
                self.root.getParent().removeView(self.root)
        except Exception:
            pass
        self.root = None
        self._icons = {}
    def _bottom_pad(self):
        try:
            a, b = jarray(jint)([0, 0]), jarray(jint)([0, 0])
            self.bar.getLocationOnScreen(a)
            self.host.getLocationOnScreen(b)
            top, h = int(a[1]) - int(b[1]), int(self.host.getHeight())
            if h > 0 and 0 < top < h:
                return h - top + self.dp(10)
        except Exception:
            pass
        return self.dp(96)
    def can_reuse(self, host, bar, tab):
        try:
            return (self.root is not None and not self.open and self.host.equals(host) and self.bar.equals(bar)
                    and self.tab.equals(tab) and self.tab.getParent() is not None)
        except Exception:
            return False
    def show(self, follow=False):
        from android.widget import FrameLayout, LinearLayout
        from android.view import View, ViewGroup
        from org.telegram.messenger import AndroidUtilities
        reuse = self.root is not None
        self._dens = dp_density(refresh=True)
        if not reuse:
            self.sig = self._head_sig = self._vib_sig = self._vib_drop = None
            self._vib_done = self._vib_building = False
            self.color = _mood_color(self.p.engine)
            root = FrameLayout(self.ctx)
            root.setBackgroundColor(jint(_sgn(SCREEN_BG)))
            root.setClickable(True)
            self._build_background(root)
            frame = FrameLayout(self.ctx)
            frame.setClipToPadding(False)
            frame.setClipChildren(False)
            frame.setPadding(0, int(AndroidUtilities.statusBarHeight) + self.dp(8), 0, self._bottom_pad())
            content = LinearLayout(self.ctx)
            content.setOrientation(1)
            content.setClipToPadding(False)
            content.setClipChildren(False)
            content.setPadding(self.dp(20), 0, self.dp(20), 0)
            for name in ("head", "vibes"):
                box = LinearLayout(self.ctx)
                box.setOrientation(1)
                box.setClipChildren(False)
                box.setClipToPadding(False)
                if name == "head":
                    box.setMinimumHeight(self.dp(self.HEAD_H))
                    self._swipe_listen([box])
                content.addView(box, self._llp(-1, -2))
                self.sec[name] = box
            self._spacer = View(self.ctx)
            content.addView(self._spacer, self._llp(-1, 0, 1.0))
            box = LinearLayout(self.ctx)
            box.setOrientation(1)
            content.addView(box, self._llp(-1, -2))
            self.sec["streak"] = box
            frame.addView(content, self._lp(-1, -1, 80 | 3))
            root.addView(frame, self._lp(-1, -1))
            self.root, self.content = root, content
            self._fit_s, self._fit_n, self._fit_wait = 1.0, 0, False
            self._fit_listen(content)
        root = self.root
        try:
            root.animate().cancel()
            par = root.getParent()
            if par is not None:
                par.removeView(root)
        except Exception:
            pass
        root.setTranslationX(jfloat(0.0))
        wrapper = self.bar.getParent()
        index = int(self.host.indexOfChild(wrapper)) if wrapper is not None else -1
        lp = ViewGroup.LayoutParams(-1, -1)
        if index >= 0:
            self.host.addView(root, index, lp)
        else:
            self.host.addView(root, lp)
        self.open = True
        ui(self.p._vibes_kick, 1500)
        self.refresh(force=True, reopen=reuse)
        self._start_background()
        if not follow:
            self._select_tab(True)
            root.setAlpha(jfloat(0.0))
            root.setTranslationY(jfloat(float(self.dp(24))))
            root.animate().alpha(jfloat(1.0)).translationY(jfloat(0.0)).setDuration(jlong(260)).start()
        else:
            root.setAlpha(jfloat(1.0))
            root.setTranslationY(jfloat(0.0))
        self._start_tick()
    def close(self, direction=0, instant=False):
        if not self.open:
            return
        self.open = False
        self._stop_tick()
        if not instant:
            self._select_tab(False)
        root = self.root
        def gone():
            if self.open:
                return
            self._stop_background()
            self._stop_pulses()
            try:
                self.host.removeView(root)
            except Exception:
                wlog_exc("wave screen remove")
        if instant:
            gone()
            return
        try:
            if direction:
                w = float(root.getWidth() or self.dp(400))
                root.animate().translationX(jfloat(w * direction)).alpha(jfloat(0.4)).setDuration(jlong(220)).start()
            else:
                root.animate().alpha(jfloat(0.0)).translationY(jfloat(float(self.dp(24)))).setDuration(jlong(200)).start()
            ui(gone, 230)
        except Exception:
            gone()
    def _select_tab(self, on):
        try:
            if on:
                self.prev_tab = None
                for i in range(int(self.bar.getChildCount())):
                    c = self.bar.getChildAt(i)
                    if c is not None and not c.equals(self.tab) and str(c.getClass().getName()).endswith("GlassTabView"):
                        if bool(c.isTabSelected()):
                            self.prev_tab = c
                            c.setSelected(False, True)
                self.tab.setSelected(True, True)
            else:
                self.tab.setSelected(False, True)
                if self.prev_tab is not None:
                    self.prev_tab.setSelected(True, True)
            try:
                self.bar.setTabSelected(self.tab if on else self.prev_tab, True)
            except Exception:
                pass
        except Exception:
            wlog_exc("wave tab select")
    def _start_tick(self):
        from android.os import Handler, Looper
        from android_utils import R as JRunnable
        self.handler = Handler(Looper.getMainLooper())
        def tick():
            if not self.open:
                return
            try:
                self.refresh()
            except Exception:
                wlog_exc("wave screen tick")
            self.handler.postDelayed(self.runner, jlong(self.TICK_MS))
        self.runner = JRunnable(tick)
        self.handler.postDelayed(self.runner, jlong(self.TICK_MS))
    def _stop_tick(self):
        try:
            if self.handler is not None and self.runner is not None:
                self.handler.removeCallbacks(self.runner)
        except Exception:
            pass
    def _signature(self):
        p, eng = self.p, self.p.engine
        mo, meta = p._current_keys()
        liked = False
        if meta:
            try:
                liked = bool(p.heart_on())
            except Exception:
                pass
        n = p.profile.streak()[0] if p.get_setting("show_streak", True) else -1
        vibes = getattr(p, "vibes", None)
        return (bool(p.active), bool(p.wave_q.busy("start")) or bool(getattr(p, "_meme_on", False)), (meta or {}).get("a"), (meta or {}).get("t"), liked,
                eng.mood(), eng.character(), bool(eng.warm()), n, len(p.catalog.channels),
                str(p.get_setting("vibe", "") or ""), vibes.version if vibes is not None else 0,
                bool(p.get_setting("fun_facts", True)))
    def _stop_pulses(self, name=None):
        for key in ([name] if name else list(self._pulse_lists)):
            for an in self._pulse_lists.get(key, []):
                try:
                    an.cancel()
                except Exception:
                    pass
            self._pulse_lists[key] = []
        if name is None:
            self._vib_floats = []
        self.pulses = self._pulse_lists["head"]
    def _section(self, name):
        self._stop_pulses(name)
        self.pulses = self._pulse_lists[name]
        box = self.sec[name]
        box.removeAllViews()
        self._target = box
    def _swipe_listen(self, views):
        if getattr(self, "_sw_keep", None) is None:
            from java import jclass, dynamic_proxy
            screen = self
            st = {"mode": None}

            class _Touch(dynamic_proxy(jclass("android.view.View$OnTouchListener"))):
                def onTouch(self, v, e):
                    try:
                        return screen._sw_touch(v, e, st)
                    except Exception:
                        wlog_exc("swipe touch")
                        return False
            self._sw_keep = _Touch()
        for v in views:
            v.setOnTouchListener(self._sw_keep)
    def _sw_width(self):
        box = getattr(self, "_sw_title", None)
        w = int(box.getWidth()) if box is not None else 0
        return float(w if w > 0 else self.dp(360))
    def _sw_touch(self, v, e, st):
        act = int(e.getActionMasked())
        rx, ry = float(e.getRawX()), float(e.getRawY())
        if act == 0:
            st.update(x0=rx, y0=ry, mode=None, base=0.0, hist=[(float(e.getEventTime()), rx)])
            if not getattr(self, "_sw_page", None) or getattr(self, "_sw_busy", False) or getattr(self, "_morph", None) is not None:
                st["mode"] = "off"
                return False
            self._sw_dir, self._sw_nb, self._sw_off = 0, None, 0.0
            return not bool(v.isClickable())
        mode = st.get("mode")
        if mode == "off":
            return False
        dx, dy = rx - st["x0"], ry - st["y0"]
        if act == 2:
            hist = st["hist"]
            hist.append((float(e.getEventTime()), rx))
            del hist[:-6]
            if mode is None:
                if abs(dx) > self.dp(10) and abs(dx) > abs(dy) * 1.3:
                    st["mode"] = "swipe"
                    st["base"] = float(self.dp(10)) * (1 if dx > 0 else -1)
                    try:
                        v.getParent().requestDisallowInterceptTouchEvent(True)
                        v.setPressed(False)
                        v.cancelLongPress()
                    except Exception:
                        pass
                elif abs(dy) > self.dp(14):
                    st["mode"] = "off"
                    return False
                else:
                    return not bool(v.isClickable())
            self._sw_drag(dx - st["base"])
            return True
        if act in (1, 3):
            st["mode"] = None
            if mode != "swipe":
                return False
            hist = st["hist"]
            vx = 0.0
            if len(hist) >= 2 and hist[-1][0] > hist[0][0]:
                vx = (hist[-1][1] - hist[0][1]) / ((hist[-1][0] - hist[0][0]) / 1000.0)
            self._sw_release(vx, act == 1)
            return True
        return mode == "swipe"
    def _sw_drag(self, off):
        d = 1 if off < 0 else -1
        if d != getattr(self, "_sw_dir", 0):
            self._sw_dir = d
            nb = None
            try:
                nb = self.p.wave_neighbor(d)
            except Exception:
                wlog_exc("wave neighbor")
            self._sw_nb = nb
            ghost = getattr(self, "_sw_ghost", None)
            if ghost is not None:
                ghost.setText(nb[1] if nb is not None else "")
        nb = getattr(self, "_sw_nb", None)
        if nb is None and d < 0:
            off *= 0.3
        w = self._sw_width()
        f = min(1.0, abs(off) / w)
        self._sw_off = off
        for v in self._sw_page:
            v.setTranslationX(jfloat(off))
            v.setAlpha(jfloat(1.0 - 0.75 * f))
        hint = getattr(self, "_sw_hint", None)
        if hint is not None:
            hint.setAlpha(jfloat(1.0 - 0.6 * f))
        ghost = getattr(self, "_sw_ghost", None)
        if ghost is not None:
            ghost.setTranslationX(jfloat(off + (w * 0.9 if off < 0 else -w * 0.9)))
            ghost.setAlpha(jfloat(0.85 * f if nb is not None else 0.0))
    def _sw_release(self, vx, up):
        from android.view.animation import DecelerateInterpolator, OvershootInterpolator
        off = float(getattr(self, "_sw_off", 0.0))
        d = getattr(self, "_sw_dir", 0)
        nb = getattr(self, "_sw_nb", None)
        w = self._sw_width()
        fling = abs(vx) > self.dp(900) and ((vx < 0) == (d == 1))
        can = d == 1 or nb is not None
        ghost = getattr(self, "_sw_ghost", None)
        hint = getattr(self, "_sw_hint", None)
        if up and can and d != 0 and (abs(off) > w * 0.28 or fling):
            self._sw_busy = True
            self._swipe_in = d
            for v in self._sw_page:
                v.animate().translationX(jfloat(-w if d == 1 else w)).alpha(jfloat(0.0)).setDuration(jlong(200)).setInterpolator(DecelerateInterpolator()).start()
            if hint is not None:
                hint.animate().alpha(jfloat(0.0)).setDuration(jlong(160)).start()
            if ghost is not None and nb is not None:
                ghost.animate().translationX(jfloat(0.0)).alpha(jfloat(1.0)).setDuration(jlong(240)).setInterpolator(DecelerateInterpolator()).start()
            try:
                self._sw_title.performHapticFeedback(4)
            except Exception:
                pass
            token = self._head_sig
            try:
                self.p.swipe_track(d, nb[0] if nb is not None else None)
            except Exception:
                wlog_exc("swipe track")

            def check():
                if self.open and self._head_sig is token and getattr(self, "_sw_busy", False):
                    self._sw_busy = False
                    self._swipe_in = 0
                    self._sw_back()
            ui(check, 2500)
            return
        self._sw_back()
    def _sw_back(self):
        from android.view.animation import OvershootInterpolator
        w = self._sw_width()
        for v in getattr(self, "_sw_page", None) or []:
            v.animate().translationX(jfloat(0.0)).alpha(jfloat(1.0)).setDuration(jlong(280)).setInterpolator(OvershootInterpolator(jfloat(1.0))).start()
        hint = getattr(self, "_sw_hint", None)
        if hint is not None:
            hint.animate().alpha(jfloat(1.0)).setDuration(jlong(200)).start()
        ghost = getattr(self, "_sw_ghost", None)
        if ghost is not None:
            off = float(getattr(self, "_sw_off", 0.0))
            ghost.animate().translationX(jfloat(w * 0.9 if off < 0 else -w * 0.9)).alpha(jfloat(0.0)).setDuration(jlong(220)).start()
        self._sw_dir, self._sw_nb, self._sw_off = 0, None, 0.0
    def _swipe_enter(self, d):
        from android.view.animation import DecelerateInterpolator
        shift = float(self.dp(56)) * (1 if d == 1 else -1)
        views = list(self._sw_page[1:])
        if getattr(self, "_sw_hint", None) is not None:
            views.append(self._sw_hint)
        for i, v in enumerate(views):
            v.setTranslationX(jfloat(shift))
            v.setAlpha(jfloat(0.0))
            v.animate().translationX(jfloat(0.0)).alpha(jfloat(1.0)).setStartDelay(jlong(40 * i)).setDuration(jlong(300)).setInterpolator(DecelerateInterpolator()).start()
    MIN_FIT = 0.5
    def _fit_listen(self, content):
        from java import jclass, dynamic_proxy
        screen = self

        class _Layout(dynamic_proxy(jclass("android.view.View$OnLayoutChangeListener"))):
            def onLayoutChange(self, v, l, t, r, b, ol, ot, orr, ob):
                if screen._fit_wait:
                    return
                screen._fit_wait = True

                def go():
                    screen._fit_wait = False
                    screen._fit()
                ui(go)
        self._fit_keep = _Layout()
        content.addOnLayoutChangeListener(self._fit_keep)
    def _fit_need(self, content):
        need = int(content.getPaddingTop()) + int(content.getPaddingBottom())
        spacer = getattr(self, "_spacer", None)
        for i in range(int(content.getChildCount())):
            ch = content.getChildAt(i)
            if ch is None or ch is spacer or int(ch.getVisibility()) == 8:
                continue
            lp = ch.getLayoutParams()
            need += int(ch.getMeasuredHeight()) + int(getattr(lp, "topMargin", 0) or 0) + int(getattr(lp, "bottomMargin", 0) or 0)
        return need
    def _fit_plan(self, w, h, need, cap=None):
        s = 1.0 if w <= 0 or h <= 0 or need <= h else max(self.MIN_FIT, h / float(need))
        if cap is not None:
            s = min(s, cap)
        if s >= 1.0:
            return -1, -1, 1.0
        return int(round(w / s)), max(int(round(h / s)), int(need)), s
    def _fit(self):
        content = self.content
        if content is None or not self.open:
            return
        frame = content.getParent()
        if frame is None:
            return
        w = int(frame.getWidth()) - int(frame.getPaddingLeft()) - int(frame.getPaddingRight())
        h = int(frame.getHeight()) - int(frame.getPaddingTop()) - int(frame.getPaddingBottom())
        if w <= 0 or h <= 0:
            return
        lw, lh, s = self._fit_plan(w, h, self._fit_need(content), self._fit_s if self._fit_n else None)
        lp = content.getLayoutParams()
        same = int(lp.width) == lw and int(lp.height) == lh and abs(s - self._fit_s) < 0.005
        if not same and lw > 0 and int(lp.width) > 0:
            same = abs(int(lp.width) - lw) <= 1 and abs(int(lp.height) - lh) <= 1 and abs(s - self._fit_s) < 0.005
        if same or self._fit_n >= 4:
            return
        self._fit_n += 1
        self._fit_s = s
        lp.width, lp.height = lw, lh
        content.setPivotX(jfloat(0.0))
        content.setPivotY(jfloat(float(lh if lh > 0 else h)))
        content.setScaleX(jfloat(s))
        content.setScaleY(jfloat(s))
        content.setLayoutParams(lp)
    def refresh(self, force=False, reopen=False):
        if not self.open:
            return
        self._sync_play_icon()
        self._sync_progress()
        sig = self._signature()
        if sig == self.sig and not force:
            return
        old = self.sig
        self.sig = sig
        self._fit_n = 0
        self._recolor(_mood_color(self.p.engine))
        head = (sig[0], sig[1] and not (sig[0] and sig[2]), sig[2], sig[3], sig[4], sig[5], sig[9], sig[10], sig[12])
        prev_head = self._head_sig
        morphing = (not force and getattr(self, "_morph", None) is not None and prev_head is not None and head[1]
                    and head[:1] + head[2:] == prev_head[:1] + prev_head[2:])
        if morphing:
            self._head_sig = head
        elif force or head != prev_head:
            self._head_sig = head
            self._morph = None
            self._section("head")
            self.play_icon = None
            self._cap_fill = None
            self._sw_page, self._sw_hint, self._sw_title, self._sw_ghost = [], None, None, None
            self._sw_busy, self._sw_dir, self._sw_nb = False, 0, None
            self._top()
            if sig[0] and sig[2]:
                self._now_playing()
            else:
                self._start_block()
            self._hint(sig)
            if getattr(self, "_swipe_in", 0) and sig[0] and sig[2]:
                self._swipe_enter(self._swipe_in)
            self._swipe_in = 0
            if prev_head is not None and not (prev_head[0] and prev_head[2]) and sig[0] and sig[2]:
                box = self.sec["head"]
                box.setAlpha(jfloat(0.0))
                box.setTranslationY(jfloat(float(self.dp(12))))
                box.animate().alpha(jfloat(1.0)).translationY(jfloat(0.0)).setDuration(jlong(340)).start()
        vib = (sig[11], sig[9])
        if vib != self._vib_sig or not (self._vib_done or self._vib_building):
            self._vib_sig = vib
            self._section("vibes")
            self._vibes()
        else:
            self._vibes_select(sig[10], restart=reopen)
        self._vibe_label_set(sig[10])
        drop = self.dp(self.LOWER) if sig[8] < 0 else 0
        if drop != getattr(self, "_vib_drop", None):
            self._vib_drop = drop
            self.sec["vibes"].setPadding(0, drop, 0, 0)
        prev = old[8] if old is not None else None
        if reopen or old is None or sig[8] != prev or sig[5] != old[5] or not self.sec["streak"].getChildCount():
            self._section("streak")
            if sig[8] >= 0:
                self._streak(None if reopen or prev is None or prev < 0 else prev)
        self._target = self.sec["head"]
        self.pulses = self._pulse_lists["head"]
    def _sync_play_icon(self):
        iv = self.play_icon
        if iv is None:
            return
        try:
            from org.telegram.messenger import MediaController
            paused = bool(MediaController.getInstance().isMessagePaused())
            kind = "play" if paused else "pause"
            if getattr(self, "_play_kind", None) != kind:
                self._play_kind = kind
                iv.setImageBitmap(self._icon(kind, self.dp(getattr(self, "_play_size", 20)), getattr(self, "_play_ink", _sgn(0xFFFFFFFF))))
        except Exception:
            pass
    def _add(self, view, h=-2, top=0, bottom=0, w=-1, gravity=None):
        lp = self._llp(w, h, margins=(0, self.dp(top), 0, self.dp(bottom)))
        if gravity is not None:
            lp.gravity = int(gravity)
        (self._target if self._target is not None else self.content).addView(view, lp)
    def _title_color(self):
        try:
            if self.p.engine.mood() is None:
                return _sgn(0xFFEBEEFF)
        except Exception:
            pass
        return _mix(self.color, _sgn(0xFFFFFFFF), 0.3)
    def _top(self):
        from android.widget import FrameLayout, LinearLayout
        bar = FrameLayout(self.ctx)
        close = FrameLayout(self.ctx)
        close.addView(self._image(self._icon("close", self.dp(24), _sgn(0xFFFFFFFF)), 24), self._lp(-1, -1))
        self._click(close, self.close, refresh=False)
        bar.addView(close, self._lp(self.dp(40), self.dp(40), 3 | 16, (-self.dp(8), 0, 0, 0)))
        bar.addView(self._text(tl("Моя волна"), 18, self._title_color(), "bold", center=True), self._lp(-2, -2, 17))
        if self.p.active:
            ink = _sgn(0xFF460A1E)
            stop = LinearLayout(self.ctx)
            stop.setOrientation(0)
            stop.setGravity(17)
            stop.setPadding(self.dp(12), 0, self.dp(16), 0)
            stop.setBackground(self._round(_sgn(0xFFFF7A96), self.dp(16)))
            stop.addView(self._image(self._icon("stop", self.dp(16), ink), 16), self._llp(self.dp(16), self.dp(16)))
            stop.addView(self._text(tl("Стоп"), 15, ink, "bold"), self._llp(-2, -2, margins=(self.dp(6), 0, 0, 0)))
            self._click(stop, lambda: self.p.stop_wave())
            bar.addView(stop, self._lp(-2, self.dp(32), 5 | 16))
        self._add(bar, h=self.dp(48), top=4)
    def _subline(self):
        eng = self.p.engine
        parts = []
        if eng.mood() is not None:
            parts.append(tl(MOODS[eng.mood()][0]))
        return " · ".join(parts) or tl("Любое")
    def _now_playing(self):
        from android.widget import LinearLayout
        from android.view import Gravity
        p = self.p
        mo, meta = p._current_keys()
        artist = (meta.get("a") or "?").strip()
        n = len(artist)
        big = self._text(artist, 46 if n <= 12 else (34 if n <= 18 else (26 if n <= 30 else 22)), _sgn(0xFFFFFFFF), "black",
                         center=True, lines=2)
        try:
            big.setLetterSpacing(jfloat(-0.02))
            big.setLineSpacing(jfloat(0.0), jfloat(0.9))
        except Exception:
            pass
        try:
            big.setAutoSizeTextTypeUniformWithConfiguration(18, 46, 1, 2)
        except Exception:
            pass
        from android.widget import FrameLayout
        title_box = FrameLayout(self.ctx)
        title_box.setClipChildren(False)
        title_box.addView(big, self._lp(-1, -1))
        ghost = self._text("", 34, _sgn(0xFFFFFFFF), "black", center=True, lines=2)
        try:
            ghost.setLetterSpacing(jfloat(-0.02))
            ghost.setLineSpacing(jfloat(0.0), jfloat(0.9))
            ghost.setAutoSizeTextTypeUniformWithConfiguration(18, 46, 1, 2)
        except Exception:
            pass
        ghost.setAlpha(jfloat(0.0))
        title_box.addView(ghost, self._lp(-1, -1))
        self._add(title_box, h=self.dp(self.TITLE_H), top=30)
        cover = self._cover(mo, radius=8)
        self._click(cover, self._open_player, refresh=False)
        self._add(cover, h=self.dp(84), w=self.dp(84), top=22, gravity=Gravity.CENTER_HORIZONTAL)
        self._sw_title, self._sw_ghost = title_box, ghost
        self._sw_page = [big, cover]
        self._swipe_listen([title_box, cover])
        glass = _with_alpha(0xFFFFFFFF, 0.09)
        white = _sgn(0xFFFFFFFF)
        row = LinearLayout(self.ctx)
        row.setOrientation(0)
        row.setGravity(16)
        self._play_size, self._play_ink = 22, white
        pb, iv = self._circle_button("pause", 48, glass, white, self._toggle_play, refresh=False)
        self.play_icon = iv
        self._play_kind = None
        row.addView(pb, self._llp(self.dp(48), self.dp(48)))
        row.addView(self._capsule(meta.get("t") or "", glass), self._llp(0, self.dp(48), 1.0, margins=(self.dp(8), 0, self.dp(8), 0)))
        liked = self.sig[4]
        hold = []
        lb, _ = self._circle_button("heart" if liked else "heart_line", 48, glass,
                                    _sgn(0xFFFF4D6A) if liked else white, lambda: p.action_like(anchor=hold[0] if hold else None))
        hold.append(lb)
        row.addView(lb, self._llp(self.dp(48), self.dp(48)))
        self._add(row, h=self.dp(48), top=18)
        self._sw_page.append(row)
        self._sync_play_icon()
        self._sync_progress()
    @staticmethod
    def _clock(sec):
        sec = max(0, int(sec))
        return "%d:%02d" % (sec // 60, sec % 60)
    def _capsule(self, text, glass):
        from android.widget import FrameLayout
        from android.view import View
        cap = FrameLayout(self.ctx)
        cap.setBackground(self._round(glass, self.dp(24)))
        cap.setClipToOutline(True)
        fill = View(self.ctx)
        fill.setBackgroundColor(jint(_with_alpha(0xFFFFFFFF, 0.13)))
        fill.setPivotX(jfloat(0.0))
        fill.setScaleX(jfloat(0.0))
        cap.addView(fill, self._lp(-1, -1))
        title = self._text(text, 15, _sgn(0xFFFFFFFF), "bold", center=True)
        title.setPadding(self.dp(16), 0, self.dp(16), 0)
        cap.addView(title, self._lp(-1, -1))
        self._cap, self._cap_fill, self._cap_title, self._cap_text = cap, fill, title, text
        self._cap_v = None
        self._cap_total = 0
        self._seeking = False
        self._seek_frac = 0.0
        self._cap_listen(cap)
        return cap
    def _cap_listen(self, cap):
        from java import jclass, dynamic_proxy
        screen = self
        st = {"x0": 0.0, "y0": 0.0, "mode": None}

        class _Touch(dynamic_proxy(jclass("android.view.View$OnTouchListener"))):
            def onTouch(self, v, e):
                try:
                    return screen._cap_touch(v, e, st)
                except Exception:
                    wlog_exc("capsule touch")
                    return False
        self._cap_keep = _Touch()
        cap.setOnTouchListener(self._cap_keep)
    def _cap_touch(self, v, e, st):
        act = int(e.getActionMasked())
        rx, ry = float(e.getRawX()), float(e.getRawY())
        if act == 0:
            st.update(x0=rx, y0=ry, mode=None)
            return True
        if act == 2:
            dx, dy = rx - st["x0"], ry - st["y0"]
            if st["mode"] is None and max(abs(dx), abs(dy)) > self.dp(6):
                if abs(dx) >= abs(dy):
                    st["mode"] = "seek"
                    self._seeking = True
                    try:
                        v.getParent().requestDisallowInterceptTouchEvent(True)
                    except Exception:
                        pass
                else:
                    st["mode"] = "scroll"
            if st["mode"] == "seek":
                self._seek_preview(float(e.getX()))
            return True
        if act in (1, 3):
            mode, st["mode"] = st["mode"], None
            if mode == "seek":
                if act == 1:
                    try:
                        self.p.seek_to(self._seek_frac)
                    except Exception:
                        wlog_exc("seek")
                self._end_seek()
            elif act == 1 and mode is None:
                self._open_player()
        return True
    def _seek_preview(self, x):
        fill = self._cap_fill
        w = float(self._cap.getWidth() or 1)
        frac = max(0.0, min(1.0, x / w))
        self._seek_frac = frac
        fill.animate().cancel()
        fill.setScaleX(jfloat(frac))
        total = self._cap_total
        self._cap_title.setText("%s / %s" % (self._clock(total * frac), self._clock(total)))
    def _end_seek(self):
        self._cap_title.setText(self._cap_text)
        self._cap_v = int(self._seek_frac * 1000)
        ui(lambda: setattr(self, "_seeking", False), 500)
    def _sync_progress(self):
        fill = getattr(self, "_cap_fill", None)
        if fill is None or getattr(self, "_seeking", False):
            return
        try:
            from org.telegram.messenger import MediaController
            mo = MediaController.getInstance().getPlayingMessageObject()
            if mo is None:
                return
            self._cap_total = int(float(mo.getDuration()))
            frac = max(0.0, min(1.0, float(mo.audioProgress)))
            v = int(frac * 1000)
            if v == self._cap_v:
                return
            jump = self._cap_v is None or abs(v - self._cap_v) > 60
            self._cap_v = v
            if jump:
                fill.animate().cancel()
                fill.setScaleX(jfloat(frac))
            else:
                lin = getattr(self, "_linear", None)
                if lin is None:
                    from android.view.animation import LinearInterpolator
                    lin = self._linear = LinearInterpolator()
                fill.animate().scaleX(jfloat(frac)).setDuration(jlong(self.TICK_MS)).setInterpolator(lin).start()
        except Exception:
            pass
    def _cover(self, mo, radius=12):
        from android.widget import FrameLayout
        box = FrameLayout(self.ctx)
        box.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.08), self.dp(radius)))
        box.setClipToOutline(True)
        box.addView(self._image(self._icon("wave", self.dp(30), _with_alpha(0xFFFFFFFF, 0.5)), 30), self._lp(-1, -1))
        try:
            from org.telegram.ui.Components import BackupImageView
            from org.telegram.messenger import ImageLocation, FileLoader
            doc = mo.getDocument() if mo is not None else None
            thumb = FileLoader.getClosestPhotoSizeWithSize(doc.thumbs, 320) if doc is not None and doc.thumbs is not None else None
            if thumb is not None:
                iv = BackupImageView(self.ctx)
                iv.setRoundRadius(self.dp(radius))
                iv.setImage(ImageLocation.getForDocument(thumb, doc), "160_160", None, None, mo)
                box.addView(iv, self._lp(-1, -1))
        except Exception:
            wlog_exc("wave screen cover")
        return box
    def _open_player(self):
        if self._player_direct():
            return
        if self._player_by_tap():
            return
        try:
            self.p.hook_status["Плеер по обложке"] = self._player_clues()
        except Exception:
            pass
        toast_info(tl("Откройте плеер с мини-плеера над чатами"))
    def _player_args(self, types):
        frag = get_last_fragment()
        act = frag.getParentActivity() if frag is not None else None
        out = []
        for t in types:
            name = str(t.getName())
            if name in ("android.content.Context", "android.app.Activity") or name.endswith("LaunchActivity"):
                if act is None:
                    return None
                out.append(act)
            elif name.endswith("BaseFragment") or name.endswith("ChatActivity") or name.endswith("DialogsActivity"):
                if frag is None or not t.isInstance(frag):
                    return None
                out.append(frag)
            elif name.endswith("ResourcesProvider"):
                out.append(None)
            elif name == "boolean":
                out.append(False)
            else:
                return None
        return out
    def _player_direct(self):
        try:
            cls = java_class(M3_CLASS)
            if cls is None:
                return False
            try:
                f = cls.getDeclaredField("instance")
                f.setAccessible(True)
                inst = f.get(None)
                if inst is not None and bool(inst.isShowing()):
                    return True
            except Exception:
                pass
            for m in cls.getDeclaredMethods():
                name = str(m.getName())
                if not (int(m.getModifiers()) & 8) or name.lower() not in ("show", "open", "showplayer", "openplayer", "present", "showsheet"):
                    continue
                args = self._player_args(list(m.getParameterTypes()))
                if args is None:
                    continue
                m.setAccessible(True)
                m.invoke(None, *args)
                return True
            for c in cls.getDeclaredConstructors():
                args = self._player_args(list(c.getParameterTypes()))
                if args is None:
                    continue
                c.setAccessible(True)
                sheet = c.newInstance(*args)
                sheet.show()
                return True
        except Exception:
            wlog_exc("open player direct")
        return False
    def _player_by_tap(self):
        try:
            stack, seen = [self.host.getRootView()], 0
            hit = None
            while stack and seen < 5000:
                v = stack.pop()
                seen += 1
                try:
                    if v.equals(self.root):
                        continue
                    name = str(v.getClass().getName())
                    if bool(v.isShown()) and int(v.getHeight()) > 0 and bool(v.isClickable()) and (
                            name.endswith("FragmentContextView") or (".player.mini." in name)):
                        hit = v
                        break
                    for i in range(int(v.getChildCount())):
                        stack.append(v.getChildAt(i))
                except Exception:
                    continue
            if hit is not None:
                hit.performClick()
                return True
        except Exception:
            wlog_exc("open player tap")
        return False
    def _player_clues(self):
        try:
            cls = java_class(M3_CLASS)
            if cls is None:
                return tl("класс не найден")
            parts = []
            for c in cls.getDeclaredConstructors():
                parts.append("new(" + ", ".join(str(t.getSimpleName()) for t in c.getParameterTypes()) + ")")
            for m in cls.getDeclaredMethods():
                if (int(m.getModifiers()) & 8):
                    parts.append(str(m.getName()) + "(" + ", ".join(str(t.getSimpleName()) for t in m.getParameterTypes()) + ")")
            return "; ".join(parts[:14]) or "-"
        except Exception as e:
            return tl("ошибка: %s") % e
    def _toggle_play(self):
        from org.telegram.messenger import MediaController
        mc = MediaController.getInstance()
        mo = mc.getPlayingMessageObject()
        if mo is None:
            return
        if bool(mc.isMessagePaused()):
            mc.playMessage(mo)
        else:
            mc.pauseMessage(mo)
        ui(self._sync_play_icon, 150)
    def _start_block(self):
        from android.view import Gravity
        p = self.p
        big = self._text(tl("Моя волна"), 46, _sgn(0xFFFFFFFF), "black", center=True)
        try:
            big.setLetterSpacing(jfloat(-0.02))
        except Exception:
            pass
        self._add(big, h=self.dp(self.TITLE_H), top=30)
        busy = p.wave_q.busy("start") or getattr(p, "_meme_on", False)
        no_src = not p.catalog.channels
        if no_src:
            pill = self._text(tl("Добавить канал-источник"), 16, _sgn(0xFF0A0A10), "bold", center=True)
            pill.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.93), self.dp(24)))
            pill.setPadding(self.dp(28), 0, self.dp(28), 0)
            self._click(pill, lambda: p.ui_add_channel_dialog())
            self._add(pill, h=self.dp(48), w=-2, top=26 + self.LOWER, gravity=Gravity.CENTER_HORIZONTAL)
        else:
            btn = self._start_button(busy)
            self._add(btn, h=self.dp(48), w=self.dp(48) if busy else -2, top=26 + self.LOWER, gravity=Gravity.CENTER_HORIZONTAL)
        _, meta = p._current_keys()
        if meta and not no_src:
            chip = self._text(tl("По этому треку") + " · " + (meta.get("t") or ""), 13, _with_alpha(0xFFFFFFFF, 0.9), "bold", center=True)
            chip.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.10), self.dp(17)))
            chip.setPadding(self.dp(16), 0, self.dp(16), 0)
            self._click(chip, p.action_track_wave)
            self._add(chip, h=self.dp(34), w=-2, top=12, gravity=Gravity.CENTER_HORIZONTAL)
    def _spinner(self):
        from android.widget import ImageView
        from android.graphics import Bitmap, Canvas, Paint, RectF
        from android.animation import ObjectAnimator, ValueAnimator
        from android.view.animation import LinearInterpolator
        n = self.dp(22)
        bmp = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        cv = Canvas(bmp)
        paint = Paint(1)
        paint.setStyle(Paint.Style.STROKE)
        paint.setStrokeCap(Paint.Cap.ROUND)
        w = float(self.dp(2.4))
        paint.setStrokeWidth(jfloat(w))
        paint.setColor(jint(_sgn(0xFF0A0A10)))
        cv.drawArc(RectF(jfloat(w), jfloat(w), jfloat(n - w), jfloat(n - w)), jfloat(-90.0), jfloat(270.0), False, paint)
        iv = ImageView(self.ctx)
        iv.setScaleType(ImageView.ScaleType.CENTER)
        iv.setImageBitmap(bmp)
        t0 = getattr(self, "_spin_t0", None)
        if t0 is None:
            t0 = self._spin_t0 = time.time()
        r0 = ((time.time() - t0) / 0.8 * 360.0) % 360.0
        an = ObjectAnimator.ofFloat(iv, "rotation", jarray(jfloat)([r0, r0 + 360.0]))
        an.setDuration(jlong(800))
        an.setRepeatCount(ValueAnimator.INFINITE)
        an.setInterpolator(LinearInterpolator())
        an.start()
        self.pulses.append(an)
        return iv
    def _start_button(self, busy):
        from android.widget import FrameLayout
        from android_utils import OnClickListener
        box = FrameLayout(self.ctx)
        box.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.93), self.dp(24)))
        if busy:
            box.addView(self._spinner(), self._lp(-1, -1))
            return box
        self._spin_t0 = None
        label = self._text(tl("Запустить волну"), 16, _sgn(0xFF0A0A10), "bold", center=True)
        label.setPadding(self.dp(28), 0, self.dp(28), 0)
        box.addView(label, self._lp(-2, -1, 17))
        box.setOnClickListener(OnClickListener(lambda v: self._launch(box, label)))
        return box
    def _launch(self, box, label):
        if getattr(self, "_morph", None) is not None:
            return
        p = self.p
        self._morph = box
        try:
            box.performHapticFeedback(6)
        except Exception:
            pass
        try:
            self._flash(box)
        except Exception:
            wlog_exc("start flash")
        try:
            from android.transition import TransitionManager, ChangeBounds
            from android.view.animation import DecelerateInterpolator
            label.animate().alpha(jfloat(0.0)).setDuration(jlong(110)).start()
            cb = ChangeBounds()
            cb.setDuration(jlong(320))
            cb.setInterpolator(DecelerateInterpolator(jfloat(1.4)))
            TransitionManager.beginDelayedTransition(self.sec["head"], cb)
            lp = box.getLayoutParams()
            lp.width = self.dp(48)
            box.setLayoutParams(lp)
            spin = self._spinner()
            spin.setAlpha(jfloat(0.0))
            box.addView(spin, self._lp(-1, -1))
            spin.animate().alpha(jfloat(1.0)).setStartDelay(jlong(180)).setDuration(jlong(200)).start()
        except Exception:
            wlog_exc("start morph")
        try:
            p.start_wave()
        except Exception:
            wlog_exc("start wave")
        self._morph_watch(box)
    def _morph_watch(self, box):
        def check():
            if getattr(self, "_morph", None) is not box or not self.open:
                return
            p = self.p
            if p.active or p.wave_q.busy("start") or getattr(p, "_meme_on", False):
                ui(check, 1000)
                return
            self._morph = None
            self.refresh(force=True)
        ui(check, 1200)
    def _flash(self, anchor, color=None, radius=None, grow_ms=760, fade_ms=820, peak=0.62):
        import math as _m
        from android.view import View
        from android.widget import FrameLayout
        from android.graphics.drawable import GradientDrawable
        from android.animation import ObjectAnimator, AnimatorSet
        from android.view.animation import DecelerateInterpolator, AccelerateInterpolator
        root = self.root
        a, r = jarray(jint)([0, 0]), jarray(jint)([0, 0])
        anchor.getLocationInWindow(a)
        root.getLocationInWindow(r)
        k = float(getattr(self, "_fit_s", 1.0) or 1.0)
        cx = int(a[0]) - int(r[0]) + int(int(anchor.getWidth()) * k) // 2
        cy = int(a[1]) - int(r[1]) + int(int(anchor.getHeight()) * k) // 2
        w, h = int(root.getWidth()), int(root.getHeight())
        rad = radius or (int(_m.hypot(max(cx, w - cx), max(cy, h - cy))) + self.dp(24))
        col = _mix(self.color if color is None else color, _sgn(0xFFFFFFFF), 0.22)
        g = GradientDrawable()
        g.setShape(GradientDrawable.OVAL)
        g.setGradientType(GradientDrawable.RADIAL_GRADIENT)
        g.setGradientRadius(jfloat(float(rad)))
        g.setColors(jarray(jint)([_with_alpha(col, peak), _with_alpha(col, peak * 0.55), _with_alpha(col, peak * 0.2), _with_alpha(col, 0.0)]))
        v = View(self.ctx)
        v.setBackground(g)
        lp = FrameLayout.LayoutParams(rad * 2, rad * 2)
        lp.gravity = 51
        lp.leftMargin = cx - rad
        lp.topMargin = cy - rad
        root.addView(v, lp)
        v.setScaleX(jfloat(0.06))
        v.setScaleY(jfloat(0.06))
        grow = AnimatorSet()
        sx = ObjectAnimator.ofFloat(v, "scaleX", jarray(jfloat)([0.06, 1.0]))
        sy = ObjectAnimator.ofFloat(v, "scaleY", jarray(jfloat)([0.06, 1.0]))
        sx.setDuration(jlong(grow_ms))
        sy.setDuration(jlong(grow_ms))
        sx.setInterpolator(DecelerateInterpolator(jfloat(1.8)))
        sy.setInterpolator(DecelerateInterpolator(jfloat(1.8)))
        fade = ObjectAnimator.ofFloat(v, "alpha", jarray(jfloat)([1.0, 0.0]))
        fade.setStartDelay(jlong(180))
        fade.setDuration(jlong(fade_ms))
        fade.setInterpolator(AccelerateInterpolator(jfloat(1.2)))
        grow.playTogether(sx, sy, fade)
        grow.start()

        def gone():
            try:
                root.removeView(v)
            except Exception:
                pass
        ui(gone, 180 + fade_ms + 100)
    def _hint(self, sig):
        from android.widget import FrameLayout, LinearLayout, ImageView
        eng = self.p.engine
        fact = None
        if not self.p.catalog.channels:
            one, two = tl("Нет каналов-источников"), tl("Добавьте канал — волна возьмёт треки оттуда")
        elif sig[0] and sig[2]:
            fact = self._fact_now(sig[2], sig[3]) if sig[12] else None
            one, two = (fact_teaser(fact[0], 105), None) if fact is not None else (None, None)
        else:
            one, two = tl("Выберите вайб ниже"), tl("Волна сразу начнёт его играть")
        row = FrameLayout(self.ctx)
        spark = wave_asset("spark.png")
        iv = ImageView(self.ctx)
        iv.setScaleType(ImageView.ScaleType.FIT_XY)
        iv.setImageBitmap(spark if spark is not None else self._icon("star", self.dp(22), _sgn(0xFFFFFFFF)))
        sz = self.dp(54 if spark is not None else 22)
        row.addView(iv, self._lp(sz, sz, 3 | 16, (-self.dp(10) if spark is not None else 0, 0, 0, 0)))
        col = LinearLayout(self.ctx)
        col.setOrientation(1)
        col.setGravity(1)
        if one:
            col.addView(self._text(one, 15, _with_alpha(0xFFFFFFFF, 0.92), "medium", center=True, lines=3 if two is None else 2), self._llp(-1, -2))
        if two:
            col.addView(self._text(two, 14, _with_alpha(0xFFFFFFFF, 0.55), "medium", center=True), self._llp(-1, -2, margins=(0, self.dp(3), 0, 0)))
        row.addView(col, self._lp(-1, -2, 16, (self.dp(40), 0, self.dp(8), 0)))
        if fact is not None:
            self._click(row, lambda: self._open_fact(sig[2]), refresh=False)
        row.setMinimumHeight(self.dp(self.HINT_H))
        self._add(row, h=-2, top=16 if not (sig[0] and sig[2]) else 16 + self.LOWER)
        self._sw_hint = row if (sig[0] and sig[2]) else None
        if self._sw_hint is not None:
            self._swipe_listen([row])
    def _fact_now(self, artist, title):
        p = self.p
        key = (artist, title)
        if getattr(p, "_fact_key", None) == key:
            return p._fact
        bound = facts_for(artist)
        fact = None
        if bound:
            pos = p.__dict__.setdefault("_fact_pos", {})
            k = norm_text(artist)
            i = pos.get(k, random.randrange(len(bound)) - 1) + 1
            pos[k] = i
            fact = (bound[i % len(bound)], True)
        p._fact_key, p._fact = key, fact
        return fact
    def _next_fact(self, artist, current):
        bound = facts_for(artist)
        if not bound:
            return current, True
        i = (bound.index(current) + 1) % len(bound) if current in bound else 0
        return bound[i], True
    def _open_fact(self, artist):
        fact = getattr(self.p, "_fact", None)
        if fact is None:
            return
        try:
            from org.telegram.ui.ActionBar import BottomSheet
            from android.widget import LinearLayout, ScrollView, ImageView
            from android.view import View
            frag = get_last_fragment()
            act = frag.getParentActivity() if frag is not None else None
            if act is None:
                act = self.ctx
            box = LinearLayout(act)
            box.setOrientation(1)
            box.setPadding(self.dp(22), self.dp(10), self.dp(22), self.dp(26))
            grip = View(act)
            grip.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.22), self.dp(2)))
            lp = self._llp(self.dp(36), self.dp(4), margins=(0, 0, 0, self.dp(16)))
            lp.gravity = 1
            box.addView(grip, lp)
            head = LinearLayout(act)
            head.setOrientation(0)
            head.setGravity(16)
            spark = wave_asset("spark.png")
            if spark is not None:
                iv = ImageView(act)
                iv.setScaleType(ImageView.ScaleType.FIT_XY)
                iv.setImageBitmap(spark)
                head.addView(iv, self._llp(self.dp(40), self.dp(40), margins=(-self.dp(8), 0, self.dp(4), 0)))
            label = self._text("", 15, _with_alpha(0xFFFFFFFF, 0.6), "medium")
            head.addView(label, self._llp(0, -2, 1.0))
            box.addView(head, self._llp(-1, -2))
            body = self._text("", 19, _sgn(0xFFFFFFFF), "medium", lines=14)
            try:
                body.setLineSpacing(jfloat(0.0), jfloat(1.15))
            except Exception:
                pass
            box.addView(body, self._llp(-1, -2, margins=(0, self.dp(12), 0, 0)))
            more = self._text(tl("Ещё факт"), 16, _sgn(0xFFFFFFFF), "medium", center=True)
            more.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.1), self.dp(24)))
            more.setPadding(self.dp(24), 0, self.dp(24), 0)
            lp = self._llp(-2, self.dp(48), margins=(0, self.dp(22), 0, 0))
            lp.gravity = 1
            if len(facts_for(artist)) > 1:
                box.addView(more, lp)
            state = {"text": fact[0], "bound": fact[1]}

            def show():
                label.setText(artist if state["bound"] else tl("Случайный факт"))
                body.setText(state["text"])

            def another():
                if state.get("busy"):
                    return
                state["busy"] = True
                nxt = self._next_fact(artist, state["text"])
                shift = float(self.dp(16))
                body.animate().alpha(jfloat(0.0)).translationY(jfloat(-shift)).setDuration(jlong(160)).start()
                if nxt[1] != state["bound"]:
                    label.animate().alpha(jfloat(0.0)).setDuration(jlong(160)).start()

                def swap():
                    try:
                        from android.transition import TransitionManager, ChangeBounds
                        from android.view.animation import DecelerateInterpolator as _Dec
                        cb = ChangeBounds()
                        cb.setDuration(jlong(260))
                        cb.setInterpolator(_Dec(jfloat(1.4)))
                        TransitionManager.beginDelayedTransition(box.getRootView(), cb)
                    except Exception:
                        pass
                    state["text"], state["bound"] = nxt
                    show()
                    body.setTranslationY(jfloat(shift))
                    body.animate().alpha(jfloat(1.0)).translationY(jfloat(0.0)).setDuration(jlong(280)).start()
                    label.animate().alpha(jfloat(1.0)).setDuration(jlong(280)).start()
                    ui(lambda: state.__setitem__("busy", False), 300)
                ui(swap, 170)
            show()
            self._click(more, another, refresh=False)
            scroll = ScrollView(act)
            scroll.addView(box)
            scroll.setBackground(self._round(_sgn(0xFF0B0B0F), self.dp(24)))
            b = BottomSheet.Builder(act)
            b.setCustomView(scroll)
            b.setApplyTopPadding(False)
            b.setApplyBottomPadding(False)
            self._fact_sheet = b.show()
        except Exception:
            wlog_exc("fact sheet")
    def _pulse(self, view):
        from android.animation import ObjectAnimator, ValueAnimator
        from android.view.animation import AccelerateDecelerateInterpolator
        for prop in ("scaleX", "scaleY"):
            an = ObjectAnimator.ofFloat(view, prop, jarray(jfloat)([0.86, 1.06]))
            an.setDuration(jlong(1400))
            an.setRepeatCount(ValueAnimator.INFINITE)
            an.setRepeatMode(ValueAnimator.REVERSE)
            an.setInterpolator(AccelerateDecelerateInterpolator())
            an.start()
            self.pulses.append(an)
    def _header(self, text):
        self._add(self._text(text, 14, _with_alpha(0xFFFFFFFF, 0.8), "bold"), top=28, bottom=10)
    def _orb(self, name, n):
        cache = getattr(self, "_orb_cache", None)
        if cache is None:
            cache = self._orb_cache = {}
        key = (name, n)
        if key in cache:
            return cache[key]
        import math as _m
        import random as _r
        from android.graphics import (Bitmap, Canvas, Paint, Path, RadialGradient, SweepGradient, Shader,
                                      BlurMaskFilter)
        bmp = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        cv = Canvas(bmp)
        clip = Path()
        clip.addCircle(jfloat(n / 2.0), jfloat(n / 2.0), jfloat(n / 2.0), Path.Direction.CW)
        cv.clipPath(clip)
        h = n / 2.0
        def radial(c_in, c_out, cx=0.35, cy=0.3, extra=None):
            paint = Paint(1)
            cols = [_sgn(c_in), _sgn(c_out)] if extra is None else [_sgn(c_in), _sgn(extra), _sgn(c_out)]
            paint.setShader(RadialGradient(jfloat(n * cx), jfloat(n * cy), jfloat(n * 0.85), jarray(jint)(cols), None, Shader.TileMode.CLAMP))
            cv.drawRect(jfloat(0), jfloat(0), jfloat(n), jfloat(n), paint)
        def stroke(color, width, blur=0.0):
            paint = Paint(1)
            paint.setStyle(Paint.Style.STROKE)
            paint.setStrokeWidth(jfloat(width))
            paint.setStrokeCap(Paint.Cap.ROUND)
            paint.setColor(jint(color))
            if blur > 0:
                try:
                    paint.setMaskFilter(BlurMaskFilter(jfloat(blur), BlurMaskFilter.Blur.NORMAL))
                except Exception:
                    pass
            return paint
        def fill(color, blur=0.0):
            paint = Paint(1)
            paint.setColor(jint(color))
            if blur > 0:
                try:
                    paint.setMaskFilter(BlurMaskFilter(jfloat(blur), BlurMaskFilter.Blur.NORMAL))
                except Exception:
                    pass
            return paint
        def wave_path(y0, amp, cycles, phase):
            path = Path()
            steps = 32
            for i in range(steps + 1):
                x = n * i / float(steps)
                y = y0 + amp * _m.sin(x / n * 2 * _m.pi * cycles + phase)
                if i == 0:
                    path.moveTo(jfloat(x), jfloat(y))
                else:
                    path.lineTo(jfloat(x), jfloat(y))
            return path
        if name == MOOD_ANY:
            sweep = Paint(1)
            cols = [0xFFFF7A1A, 0xFF14BEC8, 0xFF4A5CFF, 0xFF8A2EC0, 0xFFFF7A1A]
            sweep.setShader(SweepGradient(jfloat(h), jfloat(h), jarray(jint)([_sgn(c) for c in cols]), None))
            cv.drawRect(jfloat(0), jfloat(0), jfloat(n), jfloat(n), sweep)
            white = Paint(1)
            white.setShader(RadialGradient(jfloat(h), jfloat(h), jfloat(h * 0.9), jarray(jint)([_sgn(0xFFFFFFFF), _sgn(0x00FFFFFF)]),
                                           None, Shader.TileMode.CLAMP))
            cv.drawRect(jfloat(0), jfloat(0), jfloat(n), jfloat(n), white)
        elif name == "Бодрое":
            radial(0xFFFFEC78, 0xFFFF5A0A)
            rays = stroke(_with_alpha(0xFFFFFAC8, 0.42), n * 0.035, n * 0.01)
            for j in range(12):
                a = j * _m.pi / 6
                cv.drawLine(jfloat(h + n * 0.18 * _m.cos(a)), jfloat(h + n * 0.18 * _m.sin(a)),
                            jfloat(h + n * 0.5 * _m.cos(a)), jfloat(h + n * 0.5 * _m.sin(a)), rays)
            cv.drawCircle(jfloat(h), jfloat(h), jfloat(n * 0.17), fill(_with_alpha(0xFFFFFFDC, 0.8), n * 0.08))
        elif name == "Спокойное":
            radial(0xFFAAFFEB, 0xFF0A96AA)
            for j in range(4):
                cv.drawPath(wave_path(n * (0.38 + 0.15 * j), n * 0.035, 1.5, j), stroke(_with_alpha(0xFFFFFFFF, 0.47 - 0.08 * j), n * 0.03))
        elif name == "Грустное":
            radial(0xFF7896FF, 0xFF191E8C)
            rnd = _r.Random(3)
            for j in range(7):
                x, y, ln = n * (0.2 + 0.6 * rnd.random()), n * (0.25 + 0.55 * rnd.random()), n * 0.12
                cv.drawLine(jfloat(x), jfloat(y), jfloat(x - ln * 0.15), jfloat(y + ln), stroke(_with_alpha(0xFFC8DCFF, 0.6), n * 0.022))
        elif name == "Мрачное":
            radial(0xFF9646C8, 0xFF0C0416, cx=0.4, cy=0.35)
            for j in range(3):
                cv.drawPath(wave_path(n * (0.45 + 0.13 * j), n * 0.08, 1.0, j * 2.0), stroke(_with_alpha(0xFF000000, 0.55), n * 0.09, n * 0.04))
            rnd = _r.Random(9)
            for j in range(9):
                cv.drawCircle(jfloat(n * rnd.random()), jfloat(n * rnd.random() * 0.8), jfloat(n * (0.01 + 0.012 * rnd.random())),
                              fill(_with_alpha(0xFFE6C8FF, 0.88)))
        else:
            radial(0xFFFFFFFF, 0xFF888888)
        cv.drawOval(jfloat(n * 0.18), jfloat(n * 0.1), jfloat(n * 0.55), jfloat(n * 0.38), fill(_with_alpha(0xFFFFFFFF, 0.33), n * 0.06))
        cache[key] = bmp
        return bmp
    MOOD_HINTS = {"Любое": "всё подряд", "Бодрое": "энергия и драйв", "Спокойное": "фон и отдых",
                  "Грустное": "под настроение", "Мрачное": "тёмное и тяжёлое"}
    def _moods_orbs(self):
        from android.widget import LinearLayout, FrameLayout, ImageView, HorizontalScrollView
        from android.animation import ObjectAnimator, ValueAnimator
        from android.view.animation import AccelerateDecelerateInterpolator
        p, eng = self.p, self.p.engine
        self._header(tl("Настроение"))
        hs = HorizontalScrollView(self.ctx)
        hs.setHorizontalScrollBarEnabled(False)
        hs.setOverScrollMode(2)
        hs.setClipChildren(False)
        row = LinearLayout(self.ctx)
        row.setOrientation(0)
        row.setPadding(self.dp(14), 0, self.dp(14), 0)
        row.setClipChildren(False)
        cur = (eng.mood() + 1) if eng.mood() is not None else 0
        names = [MOOD_ANY] + [m[0] for m in MOODS]
        size = self.dp(92)
        cell_w = self.dp(118)
        for i, name in enumerate(names):
            col = _sgn(MOOD_COLORS.get(None if i == 0 else name, MOOD_COLORS[None]))
            sel = i == cur
            cell = LinearLayout(self.ctx)
            cell.setOrientation(1)
            cell.setGravity(1)
            cell.setClipChildren(False)
            stage = FrameLayout(self.ctx)
            stage.setClipChildren(False)
            if sel:
                halo = ImageView(self.ctx)
                halo.setScaleType(ImageView.ScaleType.FIT_XY)
                halo.setImageBitmap(self._glow_bitmap())
                halo.setColorFilter(jint(col))
                halo.setAlpha(jfloat(0.5))
                stage.addView(halo, self._lp(self.dp(140), self.dp(140), 17))
                ring = FrameLayout(self.ctx)
                ring.setBackground(self._round(0, 0, stroke=(self.dp(2), _sgn(0xFFFFFFFF)), oval=True))
                stage.addView(ring, self._lp(size + self.dp(12), size + self.dp(12), 17))
            orb = ImageView(self.ctx)
            orb.setScaleType(ImageView.ScaleType.FIT_XY)
            orb.setImageBitmap(self._orb(name, size))
            if not sel:
                orb.setAlpha(jfloat(0.85))
            stage.addView(orb, self._lp(size, size, 17))
            cell.addView(stage, self._llp(cell_w, self.dp(112)))
            cell.addView(self._text(tl(name), 14, _sgn(0xFFFFFFFF), "bold", center=True), self._llp(-2, -2, margins=(0, self.dp(2), 0, 0)))
            hint = self._text(tl(self.MOOD_HINTS.get(name, "")), 11, _with_alpha(0xFFFFFFFF, 0.55), center=True)
            cell.addView(hint, self._llp(-2, -2, margins=(0, self.dp(2), 0, 0)))
            self._click(cell, lambda i=i: p._set_mode("mood", i))
            row.addView(cell, self._llp(cell_w, -2))
            if sel:
                for prop in ("scaleX", "scaleY"):
                    an = ObjectAnimator.ofFloat(orb, prop, jarray(jfloat)([1.0, 1.06]))
                    an.setDuration(jlong(1800))
                    an.setRepeatCount(ValueAnimator.INFINITE)
                    an.setRepeatMode(ValueAnimator.REVERSE)
                    an.setInterpolator(AccelerateDecelerateInterpolator())
                    an.start()
                    self.pulses.append(an)
        hs.addView(row)
        self._target.addView(hs, self._llp(-1, -2, margins=(-self.dp(20), 0, -self.dp(20), 0)))
        def to_selected():
            try:
                x = max(0, cell_w * cur + self.dp(14) - (int(hs.getWidth()) - cell_w) // 2)
                hs.smoothScrollTo(int(x), 0)
            except Exception:
                pass
        ui(to_selected, 60)
    def _cf(self, color):
        f = self._cf_cache.get(int(color))
        if f is None:
            from android.graphics import PorterDuff, PorterDuffColorFilter
            f = self._cf_cache[int(color)] = PorterDuffColorFilter(jint(int(color)), PorterDuff.Mode.MULTIPLY)
        return f
    def _dome_drawable(self, tint, body, sheen):
        cs = self._dome_cs.get(int(tint))
        if cs is None:
            from android.graphics.drawable import BitmapDrawable, LayerDrawable, Drawable
            res = self.ctx.getResources()
            b = BitmapDrawable(res, body)
            b.setColorFilter(self._cf(_mix(tint, _sgn(0xFFFFFFFF), 0.12)))
            ld = LayerDrawable(jarray(Drawable)([b, BitmapDrawable(res, sheen)]))
            cs = self._dome_cs[int(tint)] = ld.getConstantState()
        d = cs.newDrawable()
        try:
            d.getDrawable(0).setColorFilter(self._cf(_mix(tint, _sgn(0xFFFFFFFF), 0.12)))
        except Exception:
            pass
        return d
    def _vib_listener(self):
        if self._vib_click is None:
            from android_utils import OnClickListener

            def handler(v):
                try:
                    idx = int(v.getTag())
                    it = self._vib_items[idx]
                except Exception:
                    return
                try:
                    self._vibe_pop(v, it)
                except Exception:
                    wlog_exc("vibe pop")
                if it.get("customize"):
                    self.open_customize()
                    return
                try:
                    self.p._set_vibe(it["id"], it.get("name"))
                except Exception:
                    wlog_exc("vibe pick")
                ui(self.refresh, 150)
            self._vib_click = OnClickListener(handler)
        return self._vib_click
    def _vibe_label_make(self):
        lab = self._text("", 19, _sgn(0xFFFFFFFF), "medium", center=True, lines=2)
        face = display_font(self.ctx)
        if face is not None:
            lab.setTypeface(face)
        try:
            lab.setLetterSpacing(jfloat(0.01))
        except Exception:
            pass
        lab.setPadding(self.dp(8), self.dp(4), self.dp(8), self.dp(8))
        self._target.addView(lab, self._llp(-1, -2))
        self._vib_label, self._vib_label_id = lab, None
    def _vibe_label_text(self, vid):
        if not vid:
            return tl("Моя волна"), VIBE_TINTS["neutral"]
        v = vibe_parse(vid)
        return vibe_name(v, self.p._vibe_artist_name(v)), vibe_tint(v)
    def _vibe_label_set(self, vid):
        lab = getattr(self, "_vib_label", None)
        if lab is None or vid == self._vib_label_id:
            return
        first = self._vib_label_id is None
        self._vib_label_id = vid
        text, tint = self._vibe_label_text(vid)
        glow = _with_alpha(_mix(tint, _sgn(0xFFFFFFFF), 0.15), 0.9)

        def put():
            lab.setText(text)
            lab.setShadowLayer(jfloat(float(self.dp(14))), jfloat(0.0), jfloat(0.0), jint(glow))
        if first:
            put()
            return
        shift = float(self.dp(10))
        lab.animate().alpha(jfloat(0.0)).translationY(jfloat(shift)).setDuration(jlong(140)).start()

        def swap():
            if self._vib_label is not lab:
                return
            put()
            lab.setTranslationY(jfloat(-shift))
            lab.animate().alpha(jfloat(1.0)).translationY(jfloat(0.0)).setDuration(jlong(240)).start()
        ui(swap, 150)
    def _vibe_pop(self, cell, it):
        from android.animation import ObjectAnimator, AnimatorSet
        from android.view.animation import DecelerateInterpolator, OvershootInterpolator
        inner = cell.getChildAt(0)
        if inner is None:
            return
        w, h = float(inner.getWidth() or 1), float(inner.getHeight() or 1)

        def prep(view):
            view.setPivotX(jfloat(w / 2.0))
            view.setPivotY(jfloat(h))

        def anim(view, prop, values, ms, interp, delay=0):
            an = ObjectAnimator.ofFloat(view, prop, jarray(jfloat)([float(x) for x in values]))
            an.setDuration(jlong(ms))
            an.setInterpolator(interp)
            if delay:
                an.setStartDelay(jlong(delay))
            return an
        prep(inner)
        lift = float(self.dp(24))
        up = AnimatorSet()
        up.playTogether(anim(inner, "translationY", (0.0, -lift), 170, DecelerateInterpolator(jfloat(1.6))),
                        anim(inner, "scaleX", (1.0, 1.12), 170, DecelerateInterpolator(jfloat(1.6))),
                        anim(inner, "scaleY", (1.0, 1.12), 170, DecelerateInterpolator(jfloat(1.6))))
        down = AnimatorSet()
        down.playTogether(anim(inner, "translationY", (-lift, 0.0), 420, OvershootInterpolator(jfloat(2.6))),
                          anim(inner, "scaleX", (1.12, 1.0), 420, OvershootInterpolator(jfloat(2.2))),
                          anim(inner, "scaleY", (1.12, 1.0), 420, OvershootInterpolator(jfloat(2.2))))
        pop = AnimatorSet()
        pop.playSequentially(up, down)
        pop.start()
        try:
            cell.performHapticFeedback(4)
        except Exception:
            pass
        icon = next((ic for _, c, ic in self._vib_cells if ic is not None and c.equals(cell)), None)
        if icon is not None:
            r0 = float(icon.getRotation())
            anim(icon, "rotation", (r0, r0 + 360.0), 640, DecelerateInterpolator(jfloat(1.7)), 60).start()
        row = cell.getParent()
        pos = int(row.indexOfChild(cell)) if row is not None else -1
        for d in (-2, -1, 1, 2):
            other = row.getChildAt(pos + d) if pos >= 0 and 0 <= pos + d < int(row.getChildCount()) else None
            body = other.getChildAt(0) if other is not None else None
            if body is None:
                continue
            prep(body)
            k = 1.0 if abs(d) == 1 else 0.5
            side = 1.0 if d > 0 else -1.0
            sway = AnimatorSet()
            sway.playTogether(
                anim(body, "translationX", (0.0, side * self.dp(12) * k, 0.0), 560, DecelerateInterpolator(jfloat(1.3)), 40 * abs(d)),
                anim(body, "rotation", (0.0, side * 5.0 * k, -side * 2.0 * k, side * 0.8 * k, 0.0), 760, DecelerateInterpolator(jfloat(1.1)), 40 * abs(d)))
            sway.start()
        if it.get("customize"):
            return
        try:
            self._flash(cell, color=vibe_tint(vibe_parse(it["id"])), radius=self.dp(250), grow_ms=620, fade_ms=700, peak=0.5)
        except Exception:
            wlog_exc("vibe glow")
        hs = getattr(self, "_vib_hs", None)
        if hs is not None:
            try:
                hs.smoothScrollTo(int(cell.getLeft()) - (int(hs.getWidth()) - int(cell.getWidth())) // 2, 0)
            except Exception:
                pass
    def _vibes(self):
        self._vib_label = None
        body, sheen = wave_asset("vdome_body.png"), wave_asset("vdome_sheen.png")
        if body is None or sheen is None:
            self._vib_done = True
            return self._moods_orbs()
        import math as _m
        from android.widget import LinearLayout, HorizontalScrollView
        from android.os import Handler, Looper
        from android_utils import R as JRunnable
        from org.telegram.messenger import AndroidUtilities
        p = self.p
        vb = getattr(p, "vibes", None)
        items = [{"id": "", "customize": True}] + (vb.items() if vb is not None else [])
        cur = str(p.get_setting("vibe", "") or "")
        sel = next((i for i, it in enumerate(items) if it["id"] == cur and not it.get("customize")), 0)
        self._vib_items, self._vib_sel, self._vib_cells, self._vib_floats, self._vib_keep = items, sel, [], [], []
        self._vib_label = None
        self._vib_done = False
        self._vib_building = True
        self._vib_want = None
        self._vib_gen += 1
        gen = self._vib_gen
        cell_w, cell_h = self.dp(122), self.dp(232)
        n = len(items)
        copy_w = cell_w * n
        screen_w = int(AndroidUtilities.displaySize.x) or self.dp(400)
        pad = int(_m.ceil(screen_w / float(cell_w))) + 10
        total = n + 2 * pad
        hs = HorizontalScrollView(self.ctx)
        hs.setHorizontalScrollBarEnabled(False)
        hs.setOverScrollMode(2)
        hs.setClipChildren(False)
        hs.setAlpha(jfloat(0.0))
        self._vib_hs = hs
        row = LinearLayout(self.ctx)
        row.setOrientation(0)
        row.setClipChildren(False)
        hs.addView(row)
        self._target.addView(hs, self._llp(-1, self.dp(232) + self.dp(50), margins=(-self.dp(20), self.dp(6), -self.dp(20), 0)))
        self._vibe_label_make()
        base = pad * cell_w
        lo = base - screen_w // 2
        handler = Handler(Looper.getMainLooper())
        arc = float(self.dp(44))
        built = {"n": 0}

        def bend():
            try:
                x, w = int(hs.getScrollX()), int(hs.getWidth()) or screen_w
                half = w / 2.0
                first = max(0, x // cell_w - 1)
                last = min(built["n"] - 1, (x + w) // cell_w + 1)
                for i in range(first, last + 1):
                    c = row.getChildAt(i)
                    if c is None:
                        continue
                    d = max(-1.4, min(1.4, (i * cell_w + cell_w / 2.0 - x - half) / half))
                    c.setTranslationY(jfloat(arc * d * d))
                    c.setRotation(jfloat(5.0 * d))
            except Exception:
                pass

        def wrap():
            try:
                x = int(hs.getScrollX())
                if x < lo or x >= lo + copy_w:
                    hs.scrollTo(int((x - lo) % copy_w + lo), 0)
            except Exception:
                pass
        runner = JRunnable(wrap)
        self._vib_keep.append(runner)
        try:
            from java import jclass, dynamic_proxy

            class _Scroll(dynamic_proxy(jclass("android.view.View$OnScrollChangeListener"))):
                def onScrollChange(self, v, x, y, ox, oy):
                    bend()
                    handler.removeCallbacks(runner)
                    handler.postDelayed(runner, jlong(180))
            self._vib_keep.append(_Scroll())
            hs.setOnScrollChangeListener(self._vib_keep[-1])
        except Exception:
            wlog_exc("vibes loop")
        listener = self._vib_listener()

        def finish(tries=0):
            if gen != self._vib_gen:
                return
            if (int(hs.getWidth()) <= 0 or int(row.getWidth()) <= 0) and tries < 20:
                ui(lambda: finish(tries + 1), 16)
                return
            self._vib_done, self._vib_building = True, False
            if self._vib_want is not None:
                want, self._vib_want = self._vib_want, None
                self._vibes_select(want)
            try:
                hs.scrollTo(int(base + self._vib_sel * cell_w - (int(hs.getWidth() or screen_w) - cell_w) // 2), 0)
                bend()
                hs.animate().alpha(jfloat(1.0)).setDuration(jlong(200)).start()
            except Exception:
                pass

        def step():
            if gen != self._vib_gen or not self.open:
                if gen == self._vib_gen:
                    self._vib_building = False
                return
            start = built["n"]
            end = min(total, start + 12)
            for k in range(start, end):
                idx = (k - pad) % n
                cell, icon = self._vibe_cell(items[idx], idx == sel, body, sheen, cell_w, idx, listener)
                row.addView(cell, self._llp(cell_w, cell_h))
                self._vib_cells.append((idx, cell, icon))
            built["n"] = end
            if end < total:
                ui(step, 16)
                return
            finish()
        step()
    def _float(self, icon):
        from android.animation import ObjectAnimator, ValueAnimator
        from android.view.animation import AccelerateDecelerateInterpolator
        an = ObjectAnimator.ofFloat(icon, "translationY", jarray(jfloat)([0.0, -float(self.dp(5))]))
        an.setDuration(jlong(1600))
        an.setRepeatCount(ValueAnimator.INFINITE)
        an.setRepeatMode(ValueAnimator.REVERSE)
        an.setInterpolator(AccelerateDecelerateInterpolator())
        an.start()
        self._vib_floats.append(an)
        self._pulse_lists["vibes"].append(an)
    def _vibes_select(self, vid, restart=False):
        if not self._vib_done:
            self._vib_want = vid
            return
        sel = next((i for i, it in enumerate(self._vib_items) if it["id"] == vid and not it.get("customize")), 0)
        if sel == self._vib_sel and not restart:
            return
        for an in self._vib_floats:
            try:
                an.cancel()
            except Exception:
                pass
        self._vib_floats = []
        self._vib_sel = sel
        for idx, cell, icon in self._vib_cells:
            sc = 1.06 if idx == sel else 1.0
            try:
                cell.setScaleX(jfloat(sc))
                cell.setScaleY(jfloat(sc))
                if icon is not None:
                    icon.setTranslationY(jfloat(0.0))
                    if idx == sel:
                        self._float(icon)
            except Exception:
                pass
    def _vibe_cell(self, it, sel, body, sheen, cell_w, idx, listener):
        from android.widget import FrameLayout, ImageView
        p = self.p
        v = vibe_parse(it["id"])
        plain = not it["id"]
        tint = vibe_tint(v)
        white = _sgn(0xFFFFFFFF)
        dome_w, dome_h = self.dp(152), self.dp(212)
        dome_top = self.dp(34)
        peak = dome_top + int(dome_h * 0.10)
        cell = FrameLayout(self.ctx)
        cell.setClipChildren(False)
        inner = FrameLayout(self.ctx)
        inner.setClipChildren(False)
        cell.addView(inner, self._lp(-1, -1))
        if not plain:
            dome = ImageView(self.ctx)
            dome.setScaleType(ImageView.ScaleType.FIT_XY)
            dome.setImageDrawable(self._dome_drawable(tint, body, sheen))
            inner.addView(dome, self._lp(dome_w, dome_h, 51, (cell_w // 2 - int(dome_w * 0.56), dome_top, 0, 0)))
        icon = None
        if v.get("a"):
            name = it.get("name") or v["a"]
            size = self.dp(54)
            ph = FrameLayout(self.ctx)
            ph.setBackground(self._round(_mix(tint, _sgn(0xFF000000), 0.35), 0, oval=True, stroke=(self.dp(1), _with_alpha(0xFFFFFFFF, 0.45))))
            ph.setClipToOutline(True)
            ph.addView(self._text((name[:1] or "?").upper(), 22, _with_alpha(0xFFFFFFFF, 0.85), "black", center=True), self._lp(-1, -1))
            photo = ImageView(self.ctx)
            photo.setScaleType(ImageView.ScaleType.CENTER_CROP)
            ph.addView(photo, self._lp(-1, -1))
            inner.addView(ph, self._lp(size, size, 49, (0, peak - int(size * 0.62), 0, 0)))
            try:
                p.artist_photo(v["a"], name, lambda bmp, photo=photo: photo.setImageBitmap(bmp))
            except Exception:
                wlog_exc("vibe photo")
            inner.addView(self._text(tl("Исполнитель"), 12, _with_alpha(0xFFFFFFFF, 0.55), "medium", center=True),
                         self._lp(-1, -2, 49, (self.dp(4), peak + self.dp(16), self.dp(4), 0)))
            label_y = peak + self.dp(32)
            icon = ph
        else:
            name = vibe_name(v) if not plain else tl("Настроить волну")
            g = wave_asset("glyph_%s.png" % vibe_glyph(v)) or wave_asset("glyph_any.png")
            if g is not None:
                icon = ImageView(self.ctx)
                icon.setScaleType(ImageView.ScaleType.FIT_XY)
                icon.setImageBitmap(g)
                if not plain:
                    icon.setColorFilter(self._cf(_mix(tint, white, 0.45)))
                size = self.dp(71 if not plain else 52)
                top = peak - int(size * 0.66) if not plain else self.dp(16)
                inner.addView(icon, self._lp(size, size, 49, (0, top, 0, 0)))
            label_y = peak + self.dp(30) if not plain else self.dp(74)
        inner.addView(self._text(name, 16, white, "medium", center=True, lines=2), self._lp(-1, -2, 49, (self.dp(6), label_y, self.dp(6), 0)))
        if sel:
            cell.setScaleX(jfloat(1.06))
            cell.setScaleY(jfloat(1.06))
            if icon is not None:
                self._float(icon)
        cell.setPivotX(jfloat(cell_w / 2.0))
        cell.setPivotY(jfloat(float(dome_top)))
        cell.setTag(idx)
        cell.setOnClickListener(listener)
        return cell, icon
    ACTIVITIES = ("workout", "focus", "road", "party", "sleep")
    LOWER = 40
    TITLE_H = 58
    HINT_H = 62
    HEAD_H = (4 + 48) + (30 + TITLE_H) + (22 + 84) + (18 + 48) + (16 + LOWER + HINT_H)

    def open_customize(self):
        try:
            from org.telegram.ui.ActionBar import BottomSheet
            from android.widget import LinearLayout, ScrollView
            frag = get_last_fragment()
            act = frag.getParentActivity() if frag is not None else None
            if act is None:
                act = self.ctx
            box = LinearLayout(act)
            box.setOrientation(1)
            box.setPadding(self.dp(16), self.dp(8), self.dp(16), self.dp(24))
            self._sheet_box = box
            self._render_customize()
            scroll = ScrollView(act)
            scroll.addView(box)
            scroll.setBackground(self._round(_sgn(0xFF0B0B0F), self.dp(24)))
            b = BottomSheet.Builder(act)
            b.setCustomView(scroll)
            b.setApplyTopPadding(False)
            b.setApplyBottomPadding(False)
            self._sheet = b.show()
            try:
                self._sheet.setBackgroundColor(jint(_sgn(0xFF0B0B0F)))
            except Exception:
                pass
        except Exception:
            wlog_exc("customize sheet")
    def _render_customize(self):
        from android.widget import LinearLayout, FrameLayout, HorizontalScrollView
        from android.view import View
        from android.graphics.drawable import GradientDrawable
        box = self._sheet_box
        box.removeAllViews()
        p = self.p
        v = vibe_parse(str(p.get_setting("vibe", "") or ""))
        avail = p.vibes.avail() if getattr(p, "vibes", None) is not None else {"m": list(range(len(MOODS))), "l": ["ru", "en"]}
        cur_m, cur_l = v.get("m"), v.get("l")

        def pick(m=False, l=False, mood=None, lang=None):
            nv = {"m": cur_m, "l": cur_l}
            if m:
                nv["m"] = None if mood == cur_m else mood
            if l:
                nv["l"] = None if lang == cur_l else lang
            p._set_vibe(vibe_id(nv))
            ui(self._render_customize, 60)

        def caption(text):
            box.addView(self._text(text, 15, _with_alpha(0xFFFFFFFF, 0.5), "medium", center=True),
                        self._llp(-1, -2, margins=(0, self.dp(26), 0, self.dp(14))))

        def chips(entries):
            hs = HorizontalScrollView(box.getContext())
            hs.setHorizontalScrollBarEnabled(False)
            row = LinearLayout(box.getContext())
            row.setOrientation(0)
            for label, selected, fn in entries:
                chip = self._text(label, 17, _sgn(0xFF0A0A10) if selected else _sgn(0xFFFFFFFF), "medium", center=True)
                chip.setBackground(self._round(_sgn(0xFFFFFFFF) if selected else _sgn(0xFF1C1C21), self.dp(28)))
                chip.setPadding(self.dp(24), 0, self.dp(24), 0)
                self._click(chip, fn, refresh=False)
                row.addView(chip, self._llp(-2, self.dp(56), margins=(0, 0, self.dp(8), 0)))
            hs.addView(row)
            box.addView(hs, self._llp(-1, -2))
        box.addView(View(box.getContext()), self._llp(self.dp(40), self.dp(4)))
        box.addView(self._text(tl("Настроить волну"), 24, _sgn(0xFFFFFFFF), "black", center=True), self._llp(-1, -2, margins=(0, self.dp(18), 0, 0)))
        acts = [i for i in avail.get("m", []) if MOOD_KEYS[i] in self.ACTIVITIES]
        moods = [i for i in avail.get("m", []) if MOOD_KEYS[i] not in self.ACTIVITIES]
        if acts:
            caption(tl("по занятию"))
            chips([(tl(MOODS[i][0]), i == cur_m, (lambda i=i: pick(m=True, mood=i))) for i in acts])
        if moods:
            caption(tl("по настроению"))
            grid = None
            for k, i in enumerate(moods):
                if k % 4 == 0:
                    grid = LinearLayout(box.getContext())
                    grid.setOrientation(0)
                    box.addView(grid, self._llp(-1, -2, margins=(0, 0, 0, self.dp(14))))
                cell = LinearLayout(box.getContext())
                cell.setOrientation(1)
                cell.setGravity(1)
                tint = _sgn(VIBE_TINTS.get(MOOD_KEYS[i], VIBE_TINTS["neutral"]))
                ring = FrameLayout(box.getContext())
                if i == cur_m:
                    ring.setBackground(self._round(0, 0, stroke=(self.dp(3), _sgn(0xFFFFFFFF)), oval=True))
                dot = View(box.getContext())
                g = GradientDrawable(GradientDrawable.Orientation.TL_BR, jarray(jint)([_mix(tint, _sgn(0xFFFFFFFF), 0.28), tint, _mix(tint, _sgn(0xFF000000), 0.25)]))
                g.setShape(1)
                dot.setBackground(g)
                ring.addView(dot, self._lp(self.dp(68), self.dp(68), 17))
                cell.addView(ring, self._llp(self.dp(80), self.dp(80)))
                cell.addView(self._text(tl(MOODS[i][0]), 14, _sgn(0xFFFFFFFF), "medium", center=True, lines=2), self._llp(-1, -2, margins=(0, self.dp(4), 0, 0)))
                self._click(cell, (lambda i=i: pick(m=True, mood=i)), refresh=False)
                grid.addView(cell, self._llp(0, -2, 1.0))
            for _ in range((-len(moods)) % 4):
                grid.addView(View(box.getContext()), self._llp(0, 1, 1.0))
        langs = [l for l in ("ru", "en") if l in avail.get("l", [])]
        if langs:
            caption(tl("по языку"))
            chips([(tl("Русский") if l == "ru" else tl("Зарубежный"), l == cur_l, (lambda l=l: pick(l=True, lang=l))) for l in langs])
        reset = self._text(tl("Сбросить"), 16, _with_alpha(0xFFFFFFFF, 0.45), "medium", center=True)
        self._click(reset, lambda: (p._set_vibe(""), ui(self._render_customize, 60)), refresh=False)
        box.addView(reset, self._llp(-1, self.dp(48), margins=(0, self.dp(22), 0, 0)))
    def _wave_icon(self, lines, size, color):
        import math as _m
        from android.graphics import Bitmap, Canvas, Paint, Path
        n = max(8, int(size))
        bmp = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        cv = Canvas(bmp)
        k = n / 24.0
        cv.scale(jfloat(k), jfloat(k))
        paint = Paint(1)
        paint.setColor(jint(color))
        paint.setStyle(Paint.Style.STROKE)
        paint.setStrokeWidth(jfloat(2.2 if lines < 3 else 1.9))
        paint.setStrokeCap(Paint.Cap.ROUND)
        for y in {1: (12.0,), 2: (9.6, 15.4), 3: (7.4, 12.6, 17.8)}[lines]:
            path = Path()
            for i in range(41):
                x = 3.5 + 17 * i / 40.0
                yy = y - 2.7 * _m.sin(i / 40.0 * 2 * _m.pi)
                if i == 0:
                    path.moveTo(jfloat(x), jfloat(yy))
                else:
                    path.lineTo(jfloat(x), jfloat(yy))
            cv.drawPath(path, paint)
        return bmp
    def _abyss_band(self, idx, band_h):
        import math as _m
        from android.graphics import Bitmap, Canvas, Paint, Path
        col, frac = ((0x4A0E5866, 0.62), (0x3A178694, 0.44), (0x2A6FD0D4, 0.28))[idx]
        period = self.dp(150 - idx * 30)
        n = int(self.dp(440) / period) + 3
        bw = period * n
        bmp = Bitmap.createBitmap(bw, band_h, Bitmap.Config.ARGB_8888)
        path = Path()
        amp = band_h * (0.16 - 0.03 * idx)
        top = band_h * (1.0 - frac - 0.05 * idx) + amp
        path.moveTo(jfloat(0), jfloat(band_h))
        for j in range(n * 24 + 1):
            x = bw * j / float(n * 24)
            path.lineTo(jfloat(x), jfloat(top + amp * _m.sin(x / period * 2 * _m.pi + idx * 1.7)))
        path.lineTo(jfloat(bw), jfloat(band_h))
        path.close()
        paint = Paint(1)
        paint.setColor(jint(_sgn(col)))
        Canvas(bmp).drawPath(path, paint)
        return bmp, period
    def _streak(self, prev_n):
        from android.widget import FrameLayout, LinearLayout, ImageView
        from android.graphics.drawable import GradientDrawable
        from android.view.animation import OvershootInterpolator, DecelerateInterpolator, CycleInterpolator
        n, best = self.p.profile.streak()
        tier = streak_tier(n)
        top = tier + 1 >= len(STREAK_TIERS)
        storm = tier >= STREAK_INVERT_FROM and not top
        acc = self.color
        box = FrameLayout(self.ctx)
        radius = self.dp(24)
        deep = wave_asset("plate_deep.png") if top else None
        if top:
            if deep is not None:
                box.setBackground(self._round(_sgn(0xFF03131C), radius))
                iv = ImageView(self.ctx)
                iv.setAdjustViewBounds(True)
                iv.setMaxHeight(self.dp(100))
                iv.setScaleType(ImageView.ScaleType.FIT_XY)
                iv.setImageBitmap(deep)
                box.addView(iv, self._lp(-1, -1))
            else:
                bg = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, jarray(jint)([_sgn(0xFF010308), _sgn(0xFF020A12), _sgn(0xFF03131C)]))
                bg.setStroke(self.dp(1), jint(_with_alpha(ABYSS_INK, 0.55)))
                bg.setCornerRadius(jfloat(float(radius)))
                box.setBackground(bg)
            ink, hi, dim = _sgn(ABYSS_INK), _sgn(ABYSS_HI), _sgn(ABYSS_DIM)
        elif storm:
            bg = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, jarray(jint)([acc, _mix(acc, _sgn(0xFFFFFFFF), 0.25)]))
            bg.setCornerRadius(jfloat(float(radius)))
            box.setBackground(bg)
            ink = hi = _sgn(0xFF101014)
            dim = _with_alpha(0xFF101014, 0.65)
        else:
            box.setBackground(self._round(_with_alpha(0xFFFFFFFF, 0.07), radius, stroke=(self.dp(1), _with_alpha(0xFFFFFFFF, 0.12))))
            ink, hi, dim = _sgn(0xFFFFFFFF), _sgn(0xFFFFFFFF), _with_alpha(0xFFFFFFFF, 0.6)
        box.setClipToOutline(True)
        col = LinearLayout(self.ctx)
        col.setOrientation(1)
        col.setPadding(self.dp(20), self.dp(11), self.dp(20), self.dp(10))
        col.addView(self._text(tl("Серия · %s") % tier_name(tier), 13, dim, "medium"), self._llp(-1, -2))
        line = LinearLayout(self.ctx)
        line.setOrientation(0)
        line.setGravity(16)
        num = self._text(str(n), 40, hi, "black")
        num.setIncludeFontPadding(False)
        if top:
            num.setShadowLayer(jfloat(float(self.dp(8))), jfloat(0.0), jfloat(0.0), jint(_with_alpha(ABYSS_INK, 0.6)))
        line.addView(num, self._llp(-2, -2))
        fill = None
        frac = 1.0
        holder = None
        if not top:
            low, high = STREAK_TIERS[tier][0], STREAK_TIERS[tier + 1][0]
            frac = max(0.02, min(1.0, (n - low) / float(max(1, high - low))))
            track = FrameLayout(self.ctx)
            track.setBackground(self._round(_with_alpha(ink, 0.16), self.dp(3)))
            fill = FrameLayout(self.ctx)
            fill.setBackground(self._round(ink, self.dp(3)))
            fill.setPivotX(jfloat(0.0))
            track.addView(fill, self._lp(-1, -1))
            line.addView(track, self._llp(0, self.dp(6), 1.0, margins=(self.dp(24), 0, 0, 0)))
        else:
            holder = FrameLayout(self.ctx)
            holder.setClipChildren(False)
            line.addView(holder, self._llp(0, self.dp(44), 1.0, margins=(self.dp(8), 0, 0, 0)))
        col.addView(line, self._llp(-1, -2))
        if top:
            sub = tl("Выше уровня нет · рекорд %d") % max(best, n)
        else:
            sub = tl("до «{name}» {left} · рекорд {best}").format(name=tier_name(tier + 1), left=STREAK_TIERS[tier + 1][0] - n, best=best)
        col.addView(self._text(sub, 12, dim, "medium"), self._llp(-1, -2))
        box.addView(col, self._lp(-1, -1))
        plus = self._text("+1", 15, hi, "black", center=True)
        plus.setAlpha(jfloat(0.0))
        box.addView(plus, self._lp(self.dp(48), self.dp(24), 53, (0, self.dp(10), self.dp(14), 0)))
        box.setMinimumHeight(self.dp(100))
        self._add(box, h=-2, top=10)
        if holder is not None:
            self._drift_bubbles(holder)
        if fill is not None:
            start = self._streak_frac if (self._streak_frac is not None and prev_n is not None and n >= prev_n
                                          and streak_tier(prev_n) == tier) else 0.0
            fill.setScaleX(jfloat(start))
            fill.animate().scaleX(jfloat(frac)).setStartDelay(jlong(120)).setDuration(jlong(650)).setInterpolator(DecelerateInterpolator(jfloat(1.5))).start()
        self._streak_frac = frac
        if prev_n is None:
            box.setAlpha(jfloat(0.0))
            box.setTranslationY(jfloat(float(self.dp(10))))
            box.animate().alpha(jfloat(1.0)).translationY(jfloat(0.0)).setStartDelay(jlong(80)).setDuration(jlong(380)).start()
        elif n > prev_n:
            num.setTranslationY(jfloat(float(self.dp(14))))
            num.setAlpha(jfloat(0.0))
            num.animate().translationY(jfloat(0.0)).alpha(jfloat(1.0)).setDuration(jlong(320)).start()
            plus.setAlpha(jfloat(1.0))
            plus.animate().alpha(jfloat(0.0)).translationY(jfloat(-float(self.dp(22)))).setDuration(jlong(900)).start()
            if streak_tier(prev_n) < tier:
                box.setScaleX(jfloat(1.05))
                box.setScaleY(jfloat(1.05))
                box.animate().scaleX(jfloat(1.0)).scaleY(jfloat(1.0)).setDuration(jlong(520)).setInterpolator(OvershootInterpolator(jfloat(2.4))).start()
            if top:
                ui(lambda: self._bubbles(box), 80)
        elif n < prev_n:
            num.animate().translationX(jfloat(float(self.dp(5)))).setDuration(jlong(400)).setInterpolator(CycleInterpolator(jfloat(2.5))).start()
    def _drift_bubbles(self, holder, count=6):
        try:
            import random as _r
            from android.widget import ImageView
            from android.animation import ObjectAnimator, ValueAnimator
            from android.view.animation import LinearInterpolator
            bmp = wave_asset("bubble.png")
            rnd = _r.Random(7)
            for i in range(count):
                s = self.dp(6 + rnd.random() * 9)
                if bmp is not None:
                    v = ImageView(self.ctx)
                    v.setScaleType(ImageView.ScaleType.FIT_XY)
                    v.setImageBitmap(bmp)
                else:
                    from android.view import View
                    v = View(self.ctx)
                    v.setBackground(self._round(_with_alpha(0xFF9ED4F2, 0.2), 0, oval=True, stroke=(max(1, self.dp(1)), _with_alpha(0xFF9ED4F2, 0.9))))
                holder.addView(v, self._lp(s, s, 83, (int(self.dp(4) + rnd.random() * self.dp(70)), 0, 0, 0)))
                ms = int(2600 + rnd.random() * 1800)
                for prop, a, b in (("translationY", float(self.dp(6)), -float(self.dp(40))), ("alpha", 0.0, 0.9)):
                    an = ObjectAnimator.ofFloat(v, prop, jarray(jfloat)([a, b] if prop == "translationY" else [0.0, 0.9, 0.0]))
                    an.setDuration(jlong(ms))
                    an.setStartDelay(jlong(int(rnd.random() * 1800)))
                    an.setRepeatCount(ValueAnimator.INFINITE)
                    an.setInterpolator(LinearInterpolator())
                    an.start()
                    self.pulses.append(an)
        except Exception:
            wlog_exc("wave screen drift bubbles")
    def _bubbles(self, box, count=14):
        try:
            import random as _r
            from android.animation import ObjectAnimator, RectEvaluator
            from android.graphics import Rect
            from android.graphics.drawable import GradientDrawable
            from android.view.animation import AccelerateInterpolator
            w, h = int(box.getWidth()), int(box.getHeight())
            if w <= 0 or h <= 0:
                return
            over = box.getOverlay()
            col = _sgn(0xFF9ED4F2)
            added, longest = [], 0
            for i in range(count):
                r = self.dp(1.5 + _r.random() * 3.4)
                x = int(w * (0.08 + 0.88 * _r.random()))
                sway = self.dp(4 + _r.random() * 7) * (1 if i % 2 else -1)
                ms = int(650 + _r.random() * 500)
                delay = int(_r.random() * 260)
                b = GradientDrawable()
                b.setShape(1)
                b.setColor(jint(_with_alpha(col, 0.16)))
                b.setStroke(max(1, self.dp(0.9)), jint(_with_alpha(col, 0.9)))
                def rect(cx, cy, rr):
                    rr = int(rr)
                    return Rect(int(cx) - rr, int(cy) - rr, int(cx) + rr, int(cy) + rr)
                keys = [rect(x, h + r, r), rect(x + sway, h * 0.68, r * 1.1), rect(x - sway * 0.7, h * 0.36, r * 1.22),
                        rect(x + sway * 0.4, -r * 1.4, r * 1.35)]
                b.setBounds(keys[0])
                b.setAlpha(jint(0))
                over.add(b)
                added.append(b)
                mv = ObjectAnimator.ofObject(b, "bounds", RectEvaluator(), keys[0], keys[1], keys[2], keys[3])
                mv.setDuration(jlong(ms))
                mv.setStartDelay(jlong(delay))
                mv.setInterpolator(AccelerateInterpolator(jfloat(1.1)))
                mv.start()
                fa = ObjectAnimator.ofInt(b, "alpha", jarray(jint)([0, 255, 235, 0]))
                fa.setDuration(jlong(ms))
                fa.setStartDelay(jlong(delay))
                fa.start()
                longest = max(longest, ms + delay)
            def cleanup():
                for d in added:
                    try:
                        over.remove(d)
                    except Exception:
                        pass
            ui(cleanup, longest + 100)
        except Exception:
            wlog_exc("wave screen bubbles")



def meme_ready():
    try:
        from android.os import Build
        if int(Build.VERSION.SDK_INT) < 28:
            return False
        return all(any(elyx_asset(n)) for n in ("wave/meme.webp", "wave/meme.m4a"))
    except Exception:
        return False


_TYPEFACES = {}


def display_font(ctx):
    if "display" not in _TYPEFACES:
        face = None
        try:
            from android.graphics import Typeface
            face = Typeface.createFromFile(_asset_path("fonts/unbounded.ttf", ctx))
        except Exception:
            wlog_exc("font")
        _TYPEFACES["display"] = face
    return _TYPEFACES["display"]


def _asset_path(name, act):
    path, data = elyx_asset(name)
    if path:
        return path
    out = os.path.join(str(act.getCacheDir().getAbsolutePath()), "my_wave_" + name.replace("/", "_"))
    if not os.path.exists(out) or os.path.getsize(out) != len(data):
        with open(out + ".tmp", "wb") as f:
            f.write(data)
        os.replace(out + ".tmp", out)
    return out


def play_meme(act, done):
    state = {"over": False, "started": False, "mp": None, "root": None}

    def start():
        if state["started"]:
            return
        state["started"] = True
        try:
            done()
        except Exception:
            wlog_exc("meme done")

    def finish():
        if state["over"]:
            return
        state["over"] = True
        mp = state["mp"]
        if mp is not None:
            try:
                mp.stop()
            except Exception:
                pass
            try:
                mp.release()
            except Exception:
                pass
        root = state["root"]
        if root is not None:
            def gone():
                try:
                    if root.getParent() is not None:
                        root.getParent().removeView(root)
                except Exception:
                    pass
            try:
                root.animate().alpha(jfloat(0.0)).setDuration(jlong(200)).start()
                ui(gone, 220)
            except Exception:
                gone()
        start()
    try:
        from android.widget import FrameLayout, ImageView
        from android.graphics import ImageDecoder
        from android.media import MediaPlayer
        from android.view import Gravity
        from android_utils import OnClickListener
        from java.io import File
        from org.telegram.messenger import MediaController
        img, snd = _asset_path("wave/meme.webp", act), _asset_path("wave/meme.m4a", act)
        decor = act.getWindow().getDecorView()
        drawable = ImageDecoder.decodeDrawable(ImageDecoder.createSource(File(img)))
        try:
            drawable.setRepeatCount(0)
        except Exception:
            pass
        mc = MediaController.getInstance()
        cur = mc.getPlayingMessageObject()
        if cur is not None and not bool(mc.isMessagePaused()):
            mc.pauseMessage(cur)
        mp = MediaPlayer()
        mp.setDataSource(snd)
        mp.prepare()
        state["mp"] = mp
        root = FrameLayout(act)
        root.setClickable(True)
        root.setOnClickListener(OnClickListener(lambda v: finish()))
        iv = ImageView(act)
        iv.setScaleType(ImageView.ScaleType.FIT_END)
        iv.setImageDrawable(drawable)
        w = int(decor.getWidth()) or int(act.getResources().getDisplayMetrics().widthPixels)
        h = int(w * drawable.getIntrinsicHeight() / float(max(1, drawable.getIntrinsicWidth())))
        root.addView(iv, FrameLayout.LayoutParams(-1, h, Gravity.BOTTOM))
        root.setAlpha(jfloat(0.0))
        decor.addView(root, FrameLayout.LayoutParams(-1, -1))
        state["root"] = root
        root.animate().alpha(jfloat(1.0)).setDuration(jlong(150)).start()
        drawable.start()
        mp.start()
        ui(start, MEME_DROP_MS)
        ui(finish, MEME_MS + 100)
    except Exception:
        wlog_exc("meme")
        finish()


__all__ = [
    'display_font',
    'meme_ready',
    'play_meme',
    'MOOD_COLORS',
    'SCREEN_BG',
    'ABYSS_INK',
    'ABYSS_HI',
    'ABYSS_DIM',
    '_sgn',
    '_with_alpha',
    '_mix',
    '_mood_color',
    'WaveScreen',
    'wave_asset',
    'WAVE_ASSETS',
]
