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
from .screen import *


HEART_PATH = [("M", 12.0, 21.35), ("L", 10.55, 20.03), ("C", 5.4, 15.36, 2.0, 12.28, 2.0, 8.5),
              ("C", 2.0, 5.42, 4.42, 3.0, 7.5, 3.0), ("C", 9.24, 3.0, 10.91, 3.81, 12.0, 5.09),
              ("C", 13.09, 3.81, 14.76, 3.0, 16.5, 3.0), ("C", 19.58, 3.0, 22.0, 5.42, 22.0, 8.5),
              ("C", 22.0, 12.28, 18.6, 15.36, 13.45, 20.04), ("Z",)]
SLASH_PATH = [("M", 4.2, 3.6), ("L", 19.8, 20.4)]
def _field_ref(obj, name):
    k = obj.getClass()
    while k is not None:
        try:
            f = k.getDeclaredField(name)
            f.setAccessible(True)
            return f
        except Exception:
            k = k.getSuperclass()
    return None
def _read(f, obj):
    try:
        return f.get(obj) if f is not None else None
    except Exception:
        return None
class WaveButtons:
    def __init__(self, plugin, sheet):
        from hook_utils import get_private_field
        self.field = get_private_field
        self.plugin, self.sheet = plugin, sheet
        self._colors_f = _field_ref(sheet, "colors")
        self._refresh_ts = 0.0
        self.context = sheet.getContext()
        self.root = get_private_field(sheet, "playerLayout")
        self.shuffle = get_private_field(sheet, "shuffleButton")
        self.repeat = get_private_field(sheet, "repeatButton")
        self.heart = get_private_field(sheet, "profileButton")
        self.title_view = get_private_field(sheet, "titleView")
        if self.root is None or self.shuffle is None or self.repeat is None:
            raise RuntimeError("не найдены кнопки плеера")
        self.closed = False
        self.dislike = self.like = None
        self.on = False
        self.hidden = {}
        self.native = None
        self.moved = None
        self.look = None
    def dp(self, value):
        return int(self.context.getResources().getDisplayMetrics().density * value + 0.5)
    def install(self):
        self.dislike = self._button(lambda: self.plugin.action_dislike())
        self.like = self._button(self._toggle_like)
        self.refresh()
    def _button(self, fn):
        from android.widget import FrameLayout, ImageView
        from android_utils import OnClickListener
        v = ImageView(self.context)
        v.setScaleType(ImageView.ScaleType.CENTER)
        v.setVisibility(4)
        def handler(view):
            try:
                fn()
            except Exception:
                wlog_exc("wave button")
            ui(self.plugin._panel_refresh, 150)
        v.setOnClickListener(OnClickListener(handler))
        self.root.addView(v, FrameLayout.LayoutParams(self.dp(48), self.dp(48)))
        return v
    def _toggle_like(self):
        self.plugin.action_like()
    def _icon(self, cmds, color, fill):
        from android.graphics import Paint, Path
        from android.graphics.drawable import ShapeDrawable
        from android.graphics.drawable.shapes import PathShape
        path = Path()
        for c in cmds:
            if c[0] == "M":
                path.moveTo(jfloat(c[1]), jfloat(c[2]))
            elif c[0] == "L":
                path.lineTo(jfloat(c[1]), jfloat(c[2]))
            elif c[0] == "C":
                path.cubicTo(*[jfloat(x) for x in c[1:]])
            else:
                path.close()
        d = ShapeDrawable(PathShape(path, jfloat(24.0), jfloat(24.0)))
        d.setIntrinsicWidth(jint(self.dp(24)))
        d.setIntrinsicHeight(jint(self.dp(24)))
        paint = d.getPaint()
        paint.setAntiAlias(True)
        paint.setColor(jint(color))
        paint.setStrokeWidth(jfloat(1.9))
        paint.setStrokeCap(Paint.Cap.ROUND)
        paint.setStrokeJoin(Paint.Join.ROUND)
        paint.setStyle(Paint.Style.FILL_AND_STROKE if fill else Paint.Style.STROKE)
        return d
    def _colors(self):
        colors = _read(self._colors_f, self.sheet)
        if colors is None:
            return -1, -1
        return int(colors.text), int(colors.accent)
    def _liked(self):
        try:
            _, meta = self.plugin._current_keys()
            if meta:
                return self.plugin.profile.is_liked(track_key(meta["a"], meta["t"]))
        except Exception:
            pass
        return False
    def wanted(self):
        return bool(self.plugin.active)
    def refresh(self):
        if self.closed or self.like is None:
            return
        self._refresh_ts = time.time()
        text, accent = self._colors()
        liked = self._liked()
        look = (text, accent, liked)
        if look != self.look:
            self.look = look
            self.dislike.setImageDrawable(self._icon(HEART_PATH + SLASH_PATH, text, False))
            self.like.setImageDrawable(self._icon(HEART_PATH, accent if liked else text, liked))
            self.like.setContentDescription(tl("Убрать из «Нравится»") if liked else tl("Нравится"))
            self.dislike.setContentDescription(tl("Не нравится"))
        want = self.wanted()
        if want != self.on:
            self.on = want
            if not want:
                self._restore()
            self.root.requestLayout()
    def _hide(self, view, key):
        if key not in self.hidden:
            self.hidden[key] = int(view.getVisibility())
        if int(view.getVisibility()) != 4:
            view.setVisibility(4)
    def _restore(self):
        for key, vis in list(self.hidden.items()):
            view = self.shuffle if key == "shuffle" else self.heart
            if view is not None:
                view.setVisibility(vis)
        self.hidden = {}
        self.native = self.moved = None
        if self.dislike is not None:
            self.dislike.setVisibility(4)
            self.like.setVisibility(4)
    def _place(self, view, l, t, r, b):
        from android.view import View
        exact = 1073741824
        view.measure(View.MeasureSpec.makeMeasureSpec(r - l, exact), View.MeasureSpec.makeMeasureSpec(b - t, exact))
        view.layout(l, t, r, b)
    @staticmethod
    def _box(v):
        return int(v.getLeft()), int(v.getTop()), int(v.getRight()), int(v.getBottom())
    def layout(self):
        if self.closed or self.like is None:
            return
        if not self.on:
            return
        if int(self.shuffle.getWidth()) <= 0 or int(self.repeat.getWidth()) <= 0:
            return
        cur = self._box(self.repeat)
        if cur != self.moved:
            self.native = cur
        l, t, r, b = self.native
        rw, rh = r - l, b - t
        if self.heart is not None and int(self.heart.getWidth()) > 0:
            hl, ht, hr, hb = self._box(self.heart)
            cx, cy = (hl + hr) // 2, (ht + hb) // 2
        elif self.title_view is not None and int(self.title_view.getHeight()) > 0:
            cx = (l + r) // 2
            cy = (int(self.title_view.getTop()) + int(self.title_view.getBottom())) // 2
        else:
            return
        self._place(self.dislike, *self._box(self.shuffle))
        self._place(self.like, l, t, r, b)
        self.moved = (cx - rw // 2, cy - rh // 2, cx - rw // 2 + rw, cy - rh // 2 + rh)
        self.repeat.layout(*self.moved)
        self._hide(self.shuffle, "shuffle")
        if self.heart is not None:
            self._hide(self.heart, "heart")
        self.style()
    def style(self):
        if self.closed or self.like is None:
            return
        if not self.on:
            return
        self._hide(self.shuffle, "shuffle")
        if self.heart is not None:
            self._hide(self.heart, "heart")
        for mine, orig in ((self.dislike, self.shuffle), (self.like, self.repeat)):
            mine.setVisibility(0)
            mine.setAlpha(jfloat(float(orig.getAlpha())))
            mine.setTranslationY(jfloat(float(orig.getTranslationY())))
        if time.time() - self._refresh_ts > 0.3:
            self.refresh()
    def close(self):
        if self.closed:
            return
        self.closed = True
        self._restore()
        for v in (self.dislike, self.like):
            if v is not None:
                self.root.removeView(v)
        self.dislike = self.like = None
        self.root.requestLayout()
class StreakBar:
    def __init__(self, plugin, sheet):
        from hook_utils import get_private_field
        self.field = get_private_field
        self.plugin, self.sheet = plugin, sheet
        self._colors_f = _field_ref(sheet, "colors")
        self._want = (0.0, False)
        self.context = sheet.getContext()
        self.root = get_private_field(sheet, "playerLayout")
        self.speed = get_private_field(sheet, "speedButton")
        self.lyrics = get_private_field(sheet, "lyricsButton")
        if self.root is None or self.speed is None or self.lyrics is None:
            raise RuntimeError("не найдены элементы плеера")
        self.closed = False
        self.box = self.title = self.track = self.fill = None
        self.shown = None
        self.palette = None
        self.level_token = 0
        self.breath = Breath(lambda: [self.track, self.title], lambda: not self.closed and self.wanted())
    def dp(self, value):
        return int(self.context.getResources().getDisplayMetrics().density * value + 0.5)
    def install(self):
        from android.view import Gravity, View
        from android.widget import FrameLayout, LinearLayout, TextView
        self.box = LinearLayout(self.context)
        self.box.setOrientation(LinearLayout.VERTICAL)
        self.box.setGravity(Gravity.CENTER)
        self.title = TextView(self.context)
        self.title.setTextSize(13.0)
        self.title.setGravity(Gravity.CENTER)
        self.title.setSingleLine(True)
        self.track = FrameLayout(self.context)
        self.fill = View(self.context)
        self.fill.setPivotX(jfloat(0.0))
        self.track.addView(self.fill, FrameLayout.LayoutParams(-1, -1))
        self.box.addView(self.title, LinearLayout.LayoutParams(-1, -2))
        params = LinearLayout.LayoutParams(-1, self.dp(3))
        params.topMargin = self.dp(4)
        self.box.addView(self.track, params)
        self.root.addView(self.box, FrameLayout.LayoutParams(self.dp(64), self.dp(48)))
        self.update(animate=False)
        self.style()
        self.root.requestLayout()
    def wanted(self):
        ts, val = self._want
        now = time.time()
        if now - ts > 0.5:
            val = bool(self.plugin.active) and bool(self.plugin.get_setting("show_streak", True))
            self._want = (now, val)
        return val
    def layout(self):
        if self.closed or self.box is None or int(self.lyrics.getWidth()) <= 0:
            return
        from android.view import View
        top = int(self.lyrics.getTop())
        left = int(self.speed.getRight())
        lyrics_left = int(self.lyrics.getLeft())
        right = lyrics_left
        for i in range(int(self.root.getChildCount())):
            child = self.root.getChildAt(i)
            if child.equals(self.box) or int(child.getVisibility()) != 0 or int(child.getTop()) != top:
                continue
            if left <= int(child.getLeft()) < right:
                right = int(child.getLeft())
        left += self.dp(12)
        right -= self.dp(12)
        if right - left < self.dp(40):
            self.box.setVisibility(4)
            return
        exact = 1073741824
        height = self.dp(48)
        self.box.measure(View.MeasureSpec.makeMeasureSpec(right - left, exact), View.MeasureSpec.makeMeasureSpec(height, exact))
        self.box.layout(left, top, right, top + height)
    def style(self):
        if self.closed or self.box is None:
            return
        colors = _read(self._colors_f, self.sheet)
        if colors is not None:
            palette = (int(colors.text), int(colors.track), int(colors.accent))
            if palette != self.palette:
                self.palette = palette
                self.title.setTextColor(palette[0])
                self.track.setBackgroundColor(jint(palette[1]))
                self.fill.setBackgroundColor(jint(palette[2]))
        self.box.setVisibility(int(self.lyrics.getVisibility()) if self.wanted() else 4)
        self.box.setAlpha(jfloat(float(self.lyrics.getAlpha())))
    def update(self, animate=True):
        if self.closed or self.box is None:
            return
        n = self.plugin.profile.streak()[0]
        tier = streak_tier(n)
        low = STREAK_TIERS[tier][0]
        name = tier_name(tier)
        progress = 1.0
        if tier + 1 < len(STREAK_TIERS):
            progress = (n - low) / float(STREAK_TIERS[tier + 1][0] - low)
        label = "%s %d" % (name, n)
        first = not animate or self.shown is None
        if first:
            self.title.setText(label)
            self.fill.setScaleX(jfloat(progress))
        elif tier > streak_tier(self.shown):
            self._level_up(label, progress)
        elif n != self.shown:
            self.title.setText(label)
            self.fill.animate().scaleX(jfloat(progress)).setDuration(jlong(350)).start()
            if n > self.shown:
                fx_growth(self.title, tier, self.dp)
        self.track.setScaleY(jfloat(TRACK_SCALE[tier]))
        self.shown = n
        if tier >= BREATH_TIER:
            self.breath.start()
        else:
            self.breath.stop()
        self.style()
    def _level_up(self, label, progress):
        self.level_token += 1
        token = self.level_token
        self.fill.animate().scaleX(jfloat(1.0)).setDuration(jlong(250)).start()
        def flash():
            if self.closed or self.box is None or token != self.level_token:
                return
            self.title.setText(label)
            self.title.setAlpha(jfloat(0.2))
            self.title.animate().alpha(jfloat(1.0)).setDuration(jlong(300)).start()
            self.fill.setScaleX(jfloat(0.0))
            self.fill.animate().scaleX(jfloat(progress)).setDuration(jlong(300)).start()
        ui(lambda: self.plugin._bar_safe(flash), 300)
    def close(self):
        self.closed = True
        if self.box is not None:
            self.root.removeView(self.box)
            self.box = None


__all__ = [
    'HEART_PATH',
    'SLASH_PATH',
    'WaveButtons',
    'StreakBar',
]
