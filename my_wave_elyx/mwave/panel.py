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


class WaveItem:
    __slots__ = ("pk", "tk", "ak", "mo", "acc")
    def __init__(self, pk, tk, ak, mo, acc):
        self.pk = pk
        self.tk = tk
        self.ak = ak
        self.mo = mo
        self.acc = acc
SHAKE_TIER = 4
BREATH_TIER = 5
TRACK_SCALE = (1.0, 1.0, 1.5, 1.5, 2.0, 2.0)
def fx_bump(view, scale):
    view.setScaleX(jfloat(scale))
    view.setScaleY(jfloat(scale))
    view.animate().scaleX(jfloat(1.0)).scaleY(jfloat(1.0)).setDuration(jlong(300)).start()
def fx_rise(view, distance):
    view.setTranslationY(jfloat(float(distance)))
    view.animate().translationY(jfloat(0.0)).setDuration(jlong(300)).start()
def fx_shake(view, step):
    for i, x in enumerate((step, -step, step / 2.0, 0.0)):
        ui(lambda x=x: view.animate().translationX(jfloat(float(x))).setDuration(jlong(50)).start(), 60 * i)
def fx_growth(view, tier, dp):
    if tier <= 0:
        return
    fx_bump(view, 1.2 if tier == 1 else 1.35)
    if tier == 3:
        fx_rise(view, dp(8))
    if tier >= SHAKE_TIER:
        fx_shake(view, dp(4))
class Breath:
    PERIOD = 1000
    def __init__(self, views, alive):
        self.views = views
        self.alive = alive
        self.running = False
        self.low = False
    def start(self):
        if not self.running:
            self.running = True
            self.low = False
            self._tick()
    def stop(self):
        if self.running:
            self.running = False
            for view in self.views():
                view.animate().cancel()
                view.setAlpha(jfloat(1.0))
    def _tick(self):
        if not self.running:
            return
        try:
            if not self.alive():
                self.stop()
                return
            self.low = not self.low
            for view in self.views():
                view.animate().alpha(jfloat(0.45 if self.low else 1.0)).setDuration(jlong(900)).start()
            run_on_ui_thread(self._tick, self.PERIOD)
        except Exception:
            self.running = False
            wlog_exc("breath")
class WavePanel:
    MATCH, WRAP = -1, -2
    def __init__(self, plugin, activity):
        self.p = plugin
        self.act = activity
        self.sheet = None
        self.root = None
        self._shown_streak = None
        self._number = None
        self._sig = None
        self._colors = {}
        self._dens = None
        self.breath = Breath(lambda: [self._number] if self._number is not None else [], self.is_open)
    def show(self):
        from android.widget import LinearLayout, ScrollView
        from org.telegram.ui.ActionBar import BottomSheet
        self.root = LinearLayout(self.act)
        self.root.setOrientation(LinearLayout.VERTICAL)
        self.render(force=True)
        scroll = ScrollView(self.act)
        scroll.addView(self.root)
        builder = BottomSheet.Builder(self.act)
        builder.setCustomView(scroll)
        builder.setApplyTopPadding(False)
        builder.setApplyBottomPadding(False)
        self.sheet = builder.show()
        self._breath_sync()
    def _breath_sync(self):
        tier = streak_tier(self.p.profile.streak()[0])
        if self._number is not None and tier >= BREATH_TIER and self.is_open():
            self.breath.start()
        else:
            self.breath.stop()
    def is_open(self):
        try:
            return self.sheet is not None and bool(self.sheet.isShowing())
        except Exception:
            return False
    def close(self):
        if self.is_open():
            self.sheet.dismiss()
    def _signature(self):
        p, eng = self.p, self.p.engine
        _, meta = p._current_keys()
        meta = meta or {}
        liked = False
        if meta:
            try:
                liked = bool(p.heart_on())
            except Exception:
                pass
        streak = tuple(p.profile.streak()) if p.get_setting("show_streak", True) else None
        return (p.panel_status(), bool(p.active), len(p.catalog.channels), meta.get("a"), meta.get("t"), liked, p.like_mode(),
                eng.mood(), eng.character(), bool(eng.warm()), p.profile.listened(),
                bool(p.get_setting("duration_filter", True)), bool(p.get_setting("learn_all", True)),
                bool(p.get_setting("track_bulletin", p._bulletin_default())), streak)
    def render(self, force=False):
        p, eng = self.p, self.p.engine
        sig = self._signature()
        if not force and sig == self._sig:
            return
        self._sig = sig
        self._colors = {}
        self._dens = dp_density(refresh=True)
        self.root.removeAllViews()
        self._number = None
        self._add(self._text(tl("Моя волна"), 20, "key_dialogTextBlack", bold=True), top=16)
        self._add(self._text(p.panel_status(), 14, "key_dialogTextGray3"), top=4, bottom=12)
        if not p.catalog.channels:
            self._button(tl("Добавить канал-источник"), p.ui_add_channel_dialog, primary=True)
            self._row(tl("Взять музыку из Избранного"), p.add_saved)
            self._row(tl("Все настройки"), self._open_settings)
            return
        self._button(tl("Остановить волну") if p.active else tl("Запустить волну"), self._toggle, primary=True)
        self._track_actions()
        self._header(tl("Настроение"))
        self._chips(mood_names(), (eng.mood() + 1) if eng.mood() is not None else 0,
                    lambda i: p._set_mode("mood", i), 3)
        self._header(tl("Характер"))
        if eng.warm():
            self._chips(character_names(), eng.character(), lambda i: p._set_mode("character", i), 2)
        else:
            self._add(self._text(tl("Волна знакомится с вами: %d из %d треков. Потом здесь можно будет выбрать её характер.")
                                 % (p.profile.listened(), WARM_PLAYS), 14, "key_dialogTextGray3"))
        self._header(tl("Настройки"))
        self._switch(tl("Только треки 1–15 минут"), "duration_filter", True)
        self._switch(tl("Учиться на всей музыке"), "learn_all", True)
        self._switch(tl("Плашка при смене трека"), "track_bulletin", p._bulletin_default())
        self._row(tl("Все настройки и каналы"), self._open_settings)
        if p.get_setting("show_streak", True):
            self._streak()
        self._breath_sync()
    def _streak(self):
        from android.widget import LinearLayout
        n, best = self.p.profile.streak()
        tier = streak_tier(n)
        low = STREAK_TIERS[tier][0]
        name, line = tier_name(tier), tier_line(tier)
        inverted = tier >= STREAK_INVERT_FROM
        ink = "key_featuredStickers_buttonText" if inverted else "key_dialogTextBlack"
        box = LinearLayout(self.act)
        box.setOrientation(LinearLayout.VERTICAL)
        box.setBackground(self._rounded("key_featuredStickers_addButton" if inverted else "key_dialogBackgroundGray"))
        box.setPadding(self._dp(16), self._dp(14), self._dp(16), self._dp(14))
        box.addView(self._text(name, 16, ink, bold=True))
        number = self._text(str(n), 34 + tier * 6, ink, bold=True)
        box.addView(number)
        box.addView(self._text(line, 14, ink))
        if tier + 1 < len(STREAK_TIERS):
            high = STREAK_TIERS[tier + 1][0]
            next_name = tier_name(tier + 1)
            box.addView(self._bar(n - low, high - n, ink), self._bar_params())
            footer = tl("До уровня «%s» осталось %d. Рекорд: %d") % (next_name, high - n, best)
        else:
            footer = tl("Рекорд: %d") % best
        box.addView(self._text(footer, 13, ink))
        self._add(box, top=8, bottom=20)
        if self._shown_streak is not None and n > self._shown_streak:
            self._pulse(number, tier)
        self._number = number
        self._shown_streak = n
    def _bar_params(self):
        lp = self._params(self.MATCH, top=10, bottom=8)
        lp.height = self._dp(6)
        return lp
    def _bar(self, done, left, ink):
        from android.view import View
        from android.widget import LinearLayout
        bar = LinearLayout(self.act)
        bar.setOrientation(LinearLayout.HORIZONTAL)
        for weight, color in ((done, ink), (left, "key_dialogTextGray3")):
            if weight > 0:
                part = View(self.act)
                part.setBackground(self._rounded(color))
                lp = LinearLayout.LayoutParams(0, self._dp(6), float(weight))
                bar.addView(part, lp)
        return bar
    def _pulse(self, view, tier):
        try:
            view.setScaleX(jfloat(1.3))
            view.setScaleY(jfloat(1.3))
            view.animate().scaleX(jfloat(1.0)).scaleY(jfloat(1.0)).setDuration(jlong(350)).start()
            if tier >= SHAKE_TIER:
                fx_shake(view, self._dp(4))
        except Exception:
            wlog_exc("panel pulse")
    def _track_actions(self):
        p = self.p
        _, meta = p._current_keys()
        if not meta:
            return
        lit = p.heart_on()
        hold = []
        buttons = [(p.like_label(lit), lambda: p.action_like(anchor=hold[0] if hold else None))]
        if p.active:
            buttons += [(tl("Не то"), p.action_dislike), (tl("Скрыть"), p.action_ban)]
        else:
            buttons.append((tl("По этому треку"), p.action_track_wave))
        hold.extend(self._button_row(buttons)[:1])
    def _toggle(self):
        if self.p.active:
            self.p.stop_wave()
        else:
            self.p.start_wave()
    def _open_settings(self):
        self.close()
        self.p.open_settings()
    def _dp(self, value):
        return dp_px(value, self._dens)
    def _color(self, key):
        c = self._colors.get(key)
        if c is None:
            from org.telegram.ui.ActionBar import Theme
            c = self._colors[key] = Theme.getColor(getattr(Theme, key))
        return c
    def _click(self, fn):
        from android_utils import OnClickListener
        def handler(view):
            try:
                fn()
            except Exception:
                wlog_exc("panel click")
            if self.is_open():
                self.render()
        return OnClickListener(handler)
    def _params(self, width, weight=None, side=0, top=0, bottom=0):
        from android.widget import LinearLayout
        lp = (LinearLayout.LayoutParams(width, self.WRAP) if weight is None
              else LinearLayout.LayoutParams(width, self.WRAP, float(weight)))
        lp.setMargins(self._dp(side), self._dp(top), self._dp(side), self._dp(bottom))
        return lp
    def _add(self, view, side=16, top=0, bottom=0):
        self.root.addView(view, self._params(self.MATCH, side=side, top=top, bottom=bottom))
    def _text(self, text, size, color, bold=False, center=False):
        from android.view import Gravity
        from android.widget import TextView
        tv = TextView(self.act)
        tv.setText(text)
        tv.setTextSize(float(size))
        tv.setTextColor(self._color(color))
        if center:
            tv.setGravity(Gravity.CENTER)
        if bold:
            from org.telegram.messenger import AndroidUtilities
            tv.setTypeface(AndroidUtilities.bold())
        return tv
    def _rounded(self, color):
        from org.telegram.ui.ActionBar import Theme
        return Theme.createSimpleSelectorRoundRectDrawable(self._dp(10), self._color(color), self._color("key_listSelector"))
    def _pill(self, text, fn, active):
        tv = self._text(text, 14, "key_featuredStickers_buttonText" if active else "key_dialogTextBlack", center=True)
        tv.setBackground(self._rounded("key_featuredStickers_addButton" if active else "key_dialogBackgroundGray"))
        tv.setPadding(self._dp(6), self._dp(10), self._dp(6), self._dp(10))
        tv.setOnClickListener(self._click(fn))
        return tv
    def _button(self, text, fn, primary=False):
        self._add(self._pill(text, fn, primary), bottom=8)
    def _strip(self, per_row):
        from android.widget import LinearLayout
        row = LinearLayout(self.act)
        row.setOrientation(LinearLayout.HORIZONTAL)
        row.setWeightSum(float(per_row))
        self._add(row, side=12, bottom=4)
        return row
    def _button_row(self, buttons):
        row = self._strip(len(buttons))
        pills = []
        for text, fn in buttons:
            pill = self._pill(text, fn, False)
            pills.append(pill)
            row.addView(pill, self._params(0, weight=1.0, side=4))
        return pills
    def _chips(self, names, selected, pick, per_row):
        row = None
        for i, name in enumerate(names):
            if i % per_row == 0:
                row = self._strip(per_row)
            row.addView(self._pill(name, lambda i=i: pick(i), i == selected), self._params(0, weight=1.0, side=4))
    def _header(self, text):
        self._add(self._text(text, 15, "key_windowBackgroundWhiteBlueHeader", bold=True), top=12, bottom=8)
    def _switch(self, text, key, default):
        from org.telegram.ui.ActionBar import Theme
        from org.telegram.ui.Cells import TextCheckCell
        cell = TextCheckCell(self.act)
        cell.setTextAndCheck(text, bool(self.p.get_setting(key, default)), False)
        cell.setBackground(Theme.getSelectorDrawable(False))
        def toggle():
            self.p.set_setting(key, not bool(self.p.get_setting(key, default)))
        cell.setOnClickListener(self._click(toggle))
        self._add(cell, side=0)
    def _row(self, text, fn):
        from org.telegram.ui.ActionBar import Theme
        tv = self._text(text, 16, "key_dialogTextBlack")
        tv.setBackground(Theme.getSelectorDrawable(False))
        tv.setPadding(self._dp(21), self._dp(14), self._dp(21), self._dp(14))
        tv.setOnClickListener(self._click(fn))
        self._add(tv, side=0, top=4, bottom=8)


__all__ = [
    'WaveItem',
    'SHAKE_TIER',
    'BREATH_TIER',
    'TRACK_SCALE',
    'fx_bump',
    'fx_rise',
    'fx_shake',
    'fx_growth',
    'Breath',
    'WavePanel',
]
