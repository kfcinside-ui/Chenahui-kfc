"""Player Skins: widgets."""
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
from .icons import *  # noqa
from .media import *  # noqa
from .services import *  # noqa


# ---------------------------------------------------------------- widgets

class Btn:
    """An ImageView button: white-mask icon tinted with a color filter, optional shaped background."""

    @_t("Btn.__init__")
    def __init__(self, ctrl, name, icon, icon_dp, box, action=None, bg=None, own=True, view=None, tint="icon", bg_key=None):
        self.c = ctrl
        self.name = name
        self.icon_dp = icon_dp
        bw, bh = box if isinstance(box, tuple) else (box, box)
        self.box_w, self.box_h = P(bw), P(bh)
        self.own = own
        self.tint_key = tint
        self.bg_key = bg_key
        self.tint = None
        self.icon = None
        self.bg = None
        self.born = time.time()
        if view is None:
            view = A.ImageView(ctrl.ctx)
            view.setScaleType(A.ImageView.ScaleType.CENTER)
            ctrl.add_view(view, flp(self.box_w, self.box_h))
            ctrl.el[name] = view
        self.view = view
        if bg is not None:
            self.bg = round_bg(0, oval=(bg == "oval"), radius=self.box_h / 2.0)
            view.setBackground(self.bg)
        if action is not None:
            view.setOnClickListener(on_click(lambda: self._clicked(action)))
        elif own:
            view.setClickable(False)
        self.set_icon(icon)

    @_t("Btn._clicked")
    def _clicked(self, action):
        try:
            v = self.view
            v.setScaleX(F(0.9))
            v.setScaleY(F(0.9))
            v.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(160)).start()
        except Exception:
            _dexc("Btn._clicked:L1754")
            pass
        action()

    @_t("Btn.set_icon")
    def set_icon(self, icon, color=None, color2=None, force=False, animate=False):
        key = (icon, color, color2)
        if key == self.icon and not force:
            return
        prev = self.icon
        self.icon = key
        if not (animate and self._morph(prev, key)):
            self.view.setImageBitmap(icon_bitmap(icon, P(self.icon_dp), color, color2))
        if color is not None:
            self.tint = None
            self.view.clearColorFilter()
        elif self.tint is not None:
            self.view.setColorFilter(color_filter(self.tint))

    def _morph(self, prev, key):
        """play <-> pause: the halves of the triangle slide into the bars. Skipped right after the button
        appears, so opening the player does not animate."""
        if prev is None or prev[1:] != (None, None) or key[1:] != (None, None):
            return False
        pair = (prev[0], key[0])
        if pair not in (("play", "pause"), ("pause", "play")) or time.time() - self.born < 0.6:
            return False
        try:
            return self.play_frames(morph_frames(pair[0], pair[1], P(self.icon_dp)), 18)
        except Exception:
            log_exc("btn morph")
            return False

    @_t("Btn.pop")
    def pop(self, icon, color=None, color2=None):
        """Shows icon with the 'liked' pop and burst."""
        self.icon = (icon, color, color2)
        try:
            side = min(self.box_w, self.box_h)
            if self.play_frames(pop_frames(icon, P(self.icon_dp), side, color, color2), 22):
                if color is not None:
                    self.tint = None
                    self.view.clearColorFilter()
                return
        except Exception:
            log_exc("btn pop")
        self.set_icon(icon, color, color2, force=True)

    @_t("Btn.bump")
    def bump(self, scale_from=0.82):
        try:
            v = self.view
            v.setScaleX(F(scale_from))
            v.setScaleY(F(scale_from))
            v.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(220)).start()
        except Exception:
            _dexc("Btn.bump")

    @_t("Btn.spin")
    def spin(self, degrees=-180.0):
        """Turns the icon into place, used when the repeat mode changes."""
        try:
            from android.view.animation import DecelerateInterpolator
            v = self.view
            v.animate().cancel()
            v.setRotation(F(degrees))
            v.animate().rotation(F(0.0)).setDuration(jlong(380)).setInterpolator(DecelerateInterpolator(F(1.6))).start()
        except Exception:
            _dexc("Btn.spin")

    @_t("Btn.play_frames")
    def play_frames(self, frames, frame_ms):
        """Plays bitmaps once through a native AnimationDrawable; the last frame stays as the icon."""
        from android.graphics.drawable import AnimationDrawable, BitmapDrawable
        res = self.view.getResources()
        ad = AnimationDrawable()
        for bmp in frames:
            ad.addFrame(BitmapDrawable(res, bmp), jint(int(frame_ms)))
        ad.setOneShot(True)
        self.view.setImageDrawable(ad)
        ad.start()
        return True

    @_t("Btn.set_tint")
    def set_tint(self, color):
        if self.icon is not None and self.icon[1] is not None:
            return
        if color != self.tint or not self.own:
            self.tint = color
            self.view.setColorFilter(color_filter(color))

    @_t("Btn.set_bg")
    def set_bg(self, color):
        if self.bg is not None:
            self.bg.setColor(jint(color))

    @_t("Btn.place")
    def place(self, rect):
        place(self.view, rect[0], rect[1], rect[2], rect[3])


class LineSeek:
    """A thin line with a round thumb, made of plain views."""

    @_t("LineSeek.__init__")
    def __init__(self, ctrl, track_dp=3, fill_dp=3, thumb_dp=12):
        self.c = ctrl
        self.progress = 0.0
        self.w = 0
        self.dragging = False
        self.track_h, self.fill_h, self.thumb_size = P(track_dp), P(fill_dp), P(thumb_dp)
        ctx = ctrl.ctx
        self.box = A.FrameLayout(ctx)
        self.box.setClipChildren(False)
        ctrl.add_view(self.box, flp(-1, P(32)))
        ctrl.el["seek"] = self.box
        self.track_bg = round_bg(0, radius=self.track_h / 2.0)
        self.fill_bg = round_bg(0, radius=self.fill_h / 2.0)
        self.thumb_bg = round_bg(0, oval=True)
        self.track, self.fill, self.thumb = A.View(ctx), A.View(ctx), A.View(ctx)
        self.track.setBackground(self.track_bg)
        self.fill.setBackground(self.fill_bg)
        self.thumb.setBackground(self.thumb_bg)
        self.fill.setPivotX(F(0.0))
        self.box.addView(self.track, flp(-1, self.track_h, 16))
        self.box.addView(self.fill, flp(-1, self.fill_h, 16))
        self.box.addView(self.thumb, flp(self.thumb_size, self.thumb_size, 19))
        self.box.setOnTouchListener(touch_listener(self._touch))

    @_t("LineSeek.place")
    def place(self, rect):
        place(self.box, *rect)
        self.w = int(rect[2])
        self._apply()

    @_t("LineSeek.colors")
    def colors(self, track, fill, thumb):
        self.track_bg.setColor(jint(track))
        self.fill_bg.setColor(jint(fill))
        self.thumb_bg.setColor(jint(thumb))

    @_t("LineSeek.set")
    def set(self, progress):
        progress = clamp01(float(progress))
        if abs(progress - self.progress) < 0.0005:
            return
        self.progress = progress
        self._apply()

    @_t("LineSeek._apply")
    def _apply(self):
        if self.w <= 0:
            return
        self.fill.setScaleX(F(max(0.0001, self.progress)))
        self.thumb.setTranslationX(F(self.w * self.progress - self.thumb_size / 2.0))

    @_t("LineSeek._touch", True)
    def _touch(self, view, event):
        action = int(event.getActionMasked())
        if self.w <= 0:
            return False
        p = clamp01(float(event.getX()) / self.w)
        if action == 0:
            self.dragging = True
            parent = view.getParent()
            if parent is not None:
                parent.requestDisallowInterceptTouchEvent(True)
        if action in (0, 2) and self.dragging:
            self.progress = p
            self._apply()
            self.c.seek_preview(p)
            return True
        if action in (1, 3) and self.dragging:
            self.dragging = False
            parent = view.getParent()
            if parent is not None:
                parent.requestDisallowInterceptTouchEvent(False)
            if action == 1:
                self.c.seek_to(p)
            else:
                self.c.refresh_progress()
            return True
        return False


class ScWave:
    """SoundCloud waveform: the playhead stays in the middle and the waveform scrolls under it."""

    @_t("ScWave.__init__")
    def __init__(self, ctrl):
        self.c = ctrl
        ctx = ctrl.ctx
        self.box = A.FrameLayout(ctx)
        ctrl.add_view(self.box, flp(-1, P(124)))
        ctrl.el["wave"] = self.box
        self.back, self.front = A.ImageView(ctx), A.ImageView(ctx)
        for v in (self.back, self.front):
            v.setScaleType(A.ImageView.ScaleType.FIT_XY)
            self.box.addView(v, flp(1, 1, 51))
        self.vals = None
        self.bmp_w = 0
        self.bmp_h = 0
        self.w = 0
        self.center = 0
        self.progress = 0.0
        self.dragging = False
        self.drag_x = 0.0
        self.drag_p = 0.0
        self.up, self.down = P(76), P(46)
        self.box.setOnTouchListener(touch_listener(self._touch))

    @_t("ScWave.set_wave")
    def set_wave(self, vals):
        self.vals = vals
        bmp, w, h = sc_wave_bitmap(vals, self.up, self.down)
        self.bmp_w, self.bmp_h = w, h
        for v in (self.back, self.front):
            v.setImageBitmap(bmp)
            v.setLayoutParams(flp(w, h, 51))
            place(v, 0, 0, w, h)
        self._apply()

    @_t("ScWave.place")
    def place(self, rect, center):
        place(self.box, *rect)
        self.w = int(rect[2])
        self.center = int(center)
        if self.bmp_w:
            for v in (self.back, self.front):
                place(v, 0, 0, self.bmp_w, self.bmp_h)
        self._apply()

    @_t("ScWave.colors")
    def colors(self, unplayed, played):
        self.back.setColorFilter(color_filter(unplayed))
        self.front.setColorFilter(color_filter(played))

    @_t("ScWave.set")
    def set(self, progress):
        progress = clamp01(float(progress))
        if abs(progress - self.progress) < 0.0002:
            return
        self.progress = progress
        self._apply()

    @_t("ScWave._apply")
    def _apply(self):
        if not self.bmp_w:
            return
        tx = self.center - self.progress * self.bmp_w
        self.back.setTranslationX(F(tx))
        self.front.setTranslationX(F(tx))
        self.front.setClipBounds(A.Rect(0, 0, max(0, int(self.progress * self.bmp_w)), self.bmp_h))

    @_t("ScWave._touch", True)
    def _touch(self, view, event):
        if not self.bmp_w:
            return False
        action = int(event.getActionMasked())
        x = float(event.getX())
        if action == 0:
            self.dragging = True
            self.drag_x, self.drag_p = x, self.progress
            parent = view.getParent()
            if parent is not None:
                parent.requestDisallowInterceptTouchEvent(True)
            return True
        if not self.dragging:
            return False
        p = clamp01(self.drag_p - (x - self.drag_x) / float(self.bmp_w))
        if action == 2:
            self.progress = p
            self._apply()
            self.c.seek_preview(p)
            return True
        if action in (1, 3):
            self.dragging = False
            parent = view.getParent()
            if parent is not None:
                parent.requestDisallowInterceptTouchEvent(False)
            if action == 1 and abs(x - self.drag_x) > P(4):
                self.c.seek_to(p)
            else:
                self.c.refresh_progress()
            return True
        return False


__all__ = [
    'Btn',
    'LineSeek',
    'ScWave',
]
