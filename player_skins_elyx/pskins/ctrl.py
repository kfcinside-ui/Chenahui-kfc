"""Player Skins: ctrl."""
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
from .widgets import *  # noqa
from .skin_base import *  # noqa
from .lyrics import *  # noqa
from .skins import *  # noqa


# ---------------------------------------------------------------- full-screen player controller

class Ctrl:
    ORIGINALS = ("collapseButton", "moreButton", "headerTitle", "headerSubtitle", "lyricsView", "queueView", "coverView",
                 "titleView", "artistView", "profileButton", "seekBar", "timeView", "durationView", "controlsView",
                 "shuffleButton", "repeatButton", "speedButton", "lyricsButton", "queueButton")
    SHORT = {"collapse": "collapseButton", "more": "moreButton", "shuffle": "shuffleButton", "repeat": "repeatButton",
             "source": "headerTitle", "time": "timeView", "duration": "durationView"}
    HIDDEN = ("seekBar", "controlsView", "speedButton", "lyricsButton", "queueButton", "profileButton", "headerSubtitle")

    @_t("Ctrl.__init__")
    def __init__(self, plugin, sheet, style):
        A.init()
        self.p = plugin
        self.sheet = sheet
        self.style = style
        self.L = get_private_field(sheet, "playerLayout")
        if self.L is None:
            raise RuntimeError("playerLayout not found")
        self.ctx = sheet.getContext()
        self.o = {}
        for name in self.ORIGINALS:
            view = get_private_field(sheet, name)
            if view is None:
                raise RuntimeError("player field %s not found" % name)
            self.o[name] = view
        self.v = {short: self.o[full] for short, full in self.SHORT.items()}
        self.rhythm = get_private_field(sheet, "rhythmBackground")
        self.actions = get_private_field(sheet, "actions")
        self.mine = []
        self.el = {}
        self.wants = {}
        self.alphas = {}
        self.vis_state = {}
        self.btn = {}
        self.txt = {}
        self.txt_spec = {}
        self.txt_color = {}
        self.hidden_extra = []
        self.seek = None
        self.wave = None
        self.bg_draw = None
        self.lcard_bg = None
        self.vibe_bg = None
        self.vibe_line2 = None
        self.vibe_col = None
        self.vibe_lock = None
        self.vibe_locked = False
        self.vibe_render = None
        self.vibe_w = 0
        self.streak = None
        self.wave_on = None
        self.streak_on = False
        self.vibe_tap_at = 0.0
        self.streak_born = 0.0
        self.swoosh = None
        self.peek_bg = None
        self.anchor = None
        self.geo = None
        self.active = True
        self.closed = False
        self.controls_shown = True
        self.pal = None
        self.track_id = None
        self.title_w = self.artist_w = None
        self.art_for = None
        self.anim = {}
        self.anim_tok = {}
        self.child_count = -1
        self.fails = 0
        self.foreign = []
        self.guard = None
        self.gesture = None
        self.touch_view = None
        self.pinned = []
        self.pin_rect = {}
        self.pin_tr = {}
        self.mine_set = None
        self.skin = make_skin(style, self)
        self.dark = True if self.skin.always_dark else plugin.is_dark()
        self.skin.build()
        for name in ("headerTitle", "collapseButton", "moreButton"):
            try:
                self.o[name].bringToFront()
            except Exception:
                log_exc("bring to front")
        if self.skin.back_to_main:
            self.install_collapse()
            try:
                self.gesture = SwipeGesture(self)
                self.touch_view = plugin.touch_target(self.L, sheet)
            except Exception:
                self.gesture = None
                log_exc("swipe")
        self.make_anchor()
        self.apply_static()
        self.refresh_all()
        self.refresh_colors(False)
        self.update_state()

    # ---- element registry
    @_t("Ctrl.add_view")
    def add_view(self, view, lp, index=None, above_cover=False):
        if above_cover:
            index = int(self.L.indexOfChild(self.o["coverView"])) + 1
        if index is None:
            self.L.addView(view, lp)
        else:
            self.L.addView(view, int(index), lp)
        self.mine.append(view)
        self.mine_java().add(view)

    @_t("Ctrl.mine_java")
    def mine_java(self):
        if self.mine_set is None:
            from java.util import HashSet
            self.mine_set = HashSet()
        return self.mine_set

    @_t("Ctrl.want")
    def want(self, name, on):
        if self.wants.get(name, True) != on:
            self.wants[name] = on
            self.refresh_el(name)

    @_t("Ctrl.set_alpha")
    def set_alpha(self, name, a):
        a = clamp01(a)
        if abs(self.alphas.get(name, 1.0) - a) > 0.001 or name not in self.alphas:
            self.alphas[name] = a
            self.refresh_el(name)

    @_t("Ctrl.refresh_el")
    def refresh_el(self, name):
        view = self.el.get(name)
        if view is None:
            return
        a = self.alphas.get(name, 1.0)
        show = self.active and self.controls_shown and self.wants.get(name, True) and a > 0.01
        vis = VISIBLE if show else INVISIBLE
        if self.vis_state.get(name) != vis:
            self.vis_state[name] = vis
            view.setVisibility(vis)
            if name == "streak" and self.streak is not None:
                self.streak.set_visible(show)
        view.setAlpha(F(a))

    @_t("Ctrl.refresh_all")
    def refresh_all(self):
        for name in list(self.el.keys()):
            self.refresh_el(name)

    # ---- construction helpers used by skins
    @_t("Ctrl.make_gradient_bg")
    def make_gradient_bg(self, status=False):
        self.bg = A.View(self.ctx)
        self.bg_draw = A.GradientDrawable()
        self.bg_draw.setOrientation(A.GradientDrawable.Orientation.TOP_BOTTOM)
        self.bg.setBackground(self.bg_draw)
        self.add_view(self.bg, flp(-1, -1), index=0)
        self.el["bg"] = self.bg
        if status:
            band = A.View(self.ctx)
            band.setBackgroundColor(jint(with_alpha(BLACK, 0.2)))
            self.add_view(band, flp(-1, P(24)), above_cover=True)
            self.el["status"] = band

    @_t("Ctrl.make_scrims")
    def make_scrims(self):
        for name, colors in (("scrim_top", [with_alpha(BLACK, 0.45), with_alpha(BLACK, 0.0)]),
                             ("scrim_bottom", [with_alpha(BLACK, 0.0), with_alpha(BLACK, 0.55), with_alpha(BLACK, 0.85)])):
            view = A.View(self.ctx)
            d = A.GradientDrawable()
            d.setOrientation(A.GradientDrawable.Orientation.TOP_BOTTOM)
            d.setColors(jarray(jint)(colors))
            view.setBackground(d)
            self.add_view(view, flp(-1, P(100)), above_cover=True)
            self.el[name] = view
            self.alphas[name] = 0.0

    @_t("Ctrl.make_thumb")
    def make_thumb(self):
        view = A.ImageView(self.ctx)
        view.setScaleType(A.ImageView.ScaleType.CENTER_CROP)
        view.setBackground(round_bg(rgb(0x282828), radius=P(4)))
        view.setClipToOutline(True)
        self.add_view(view, flp(P(48), P(48)), above_cover=True)
        self.el["thumb"] = view
        self.alphas["thumb"] = 0.0

    @_t("Ctrl.make_lcard")
    def make_lcard(self):
        box = A.FrameLayout(self.ctx)
        r = P(16)
        self.lcard_bg = round_bg(rgb(0x404040), radii=[r, r, r, r, 0, 0, 0, 0])
        box.setBackground(self.lcard_bg)
        tv = self._new_text(15, 700)
        tv.setText(T("lyrics_preview"))
        box.addView(tv, flp(-2, -2, 51, (P(17), P(17.5), P(17), 0)))
        self.txt["lcard_text"] = tv
        self.txt_spec["lcard_text"] = (15, 700)
        self.txt_color["lcard_text"] = "text"
        box.setOnClickListener(on_click(self.act_lyrics))
        self.add_view(box, flp(-1, P(80)))
        self.el["lcard"] = box
        self.wants["lcard"] = False

    @_t("Ctrl.make_avatars")
    def make_avatars(self):
        for i in range(2):
            view = A.ImageView(self.ctx)
            view.setScaleType(A.ImageView.ScaleType.CENTER_CROP)
            view.setBackground(round_bg(rgb(0x303030), oval=True))
            view.setClipToOutline(True)
            self.add_view(view, flp(P(52), P(52)))
            self.el["avatar%d" % i] = view
        self.wants["avatar1"] = False

    @_t("Ctrl.make_vibe_card")
    def make_vibe_card(self):
        box = A.FrameLayout(self.ctx)
        self.vibe_bg = A.GradientDrawable()
        self.vibe_bg.setOrientation(A.GradientDrawable.Orientation.LEFT_RIGHT)
        self.vibe_bg.setCornerRadius(F(P(20)))
        box.setBackground(self.vibe_bg)
        box.setClipToOutline(True)
        self.swoosh = A.ImageView(self.ctx)
        self.swoosh.setScaleType(A.ImageView.ScaleType.FIT_XY)
        box.addView(self.swoosh, flp(-1, -1))
        col = A.LinearLayout(self.ctx)
        col.setOrientation(A.LinearLayout.VERTICAL)
        col.setGravity(17)
        l1 = self._new_text(13, 400, gravity=17)
        l1.setText(T("vibe_by_track"))
        l2 = self._new_text(19, 700, gravity=17)
        col.addView(l1, A.LinearLayout.LayoutParams(-2, -2))
        col.addView(l2, A.LinearLayout.LayoutParams(-2, -2))
        box.addView(col, flp(-1, -2, 17, (P(16), 0, P(16), 0)))
        for name, tv, spec, colkey in (("vibe1", l1, (13, 400), "vibe1"), ("vibe2", l2, (19, 700), "vibe2")):
            self.txt[name] = tv
            self.txt_spec[name] = spec
            self.txt_color[name] = colkey
        self.vibe_line2 = l2
        self.vibe_col = col
        box.setOnClickListener(on_click(self.act_vibe))
        self.add_view(box, flp(-1, P(52)))
        self.el["vibe"] = box
        self.make_streak(False, P(20))

    @_t("Ctrl.vibe_enabled")
    def vibe_enabled(self):
        """The wave card; Yandex always has it, Spotify and SoundCloud have a switch. The streak comes with it."""
        if self.skin.key == "yandex":
            return True
        return bool(self.p.per_style("vibe"))

    @_t("Ctrl._press")
    def _press(self, view, action):
        try:
            view.setScaleX(F(0.96))
            view.setScaleY(F(0.96))
            view.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(160)).start()
        except Exception:
            _dexc("Ctrl._press:L3993")
            pass
        action()

    @_t("Ctrl.make_vibe_spotify_card")
    def make_vibe_spotify_card(self):
        """Spotify: a rounded card in the cover colour, like Spotify's own cards, with a green play circle."""
        box = A.FrameLayout(self.ctx)
        self.vibe_bg = round_bg(rgb(0x404040), radius=P(8))
        box.setBackground(self.vibe_bg)
        box.setClipToOutline(True)
        col = A.LinearLayout(self.ctx)
        col.setOrientation(A.LinearLayout.VERTICAL)
        col.setGravity(16)
        l1 = self._new_text(12, 700)
        l1.setText(T("vibe_by_track"))
        l2 = self._new_text(15, 700)
        col.addView(l1, A.LinearLayout.LayoutParams(-1, -2))
        col.addView(l2, A.LinearLayout.LayoutParams(-1, -2))
        box.addView(col, flp(-1, -1, 19, (P(14), 0, P(60), 0)))
        circle = A.ImageView(self.ctx)
        circle.setScaleType(A.ImageView.ScaleType.CENTER)
        circle_bg = round_bg(rgb(0x1ED760), oval=True)
        circle.setBackground(circle_bg)
        box.addView(circle, flp(P(36), P(36), 21, (0, 0, P(12), 0)))
        for name, tv, spec, colkey in (("vibe1", l1, (12, 700), "text2"), ("vibe2", l2, (15, 700), "text")):
            self.txt[name] = tv
            self.txt_spec[name] = spec
            self.txt_color[name] = colkey

        def render(locked, title):
            pal = self.pal or {}
            l2.setText(title or T("vibe_short"))
            circle.setImageBitmap(icon_bitmap("lock" if locked else "play", P(17 if locked else 19)))
            circle.setColorFilter(color_filter(with_alpha(WHITE, 0.85) if locked else pal.get("on_accent", BLACK)))
            circle_bg.setColor(jint(rgb(0x3E3E3E) if locked else pal.get("accent", rgb(0x1ED760))))
            col.setAlpha(F(0.6 if locked else 1.0))
        self._finish_vibe(box, render, flp(-1, P(56)))

    @_t("Ctrl.make_vibe_pill")
    def make_vibe_pill(self):
        """Spotify: a small pill in the bottom row, a green play mark and the name."""
        box = A.LinearLayout(self.ctx)
        box.setOrientation(A.LinearLayout.HORIZONTAL)
        box.setGravity(17)
        box.setPadding(P(12), 0, P(14), 0)
        box.setBackground(round_bg(with_alpha(WHITE, 0.10), radius=P(16)))
        box.setClipToOutline(True)
        icon = A.ImageView(self.ctx)
        icon.setScaleType(A.ImageView.ScaleType.CENTER)
        tv = self._new_text(13, 700)
        tv.setText(T("vibe_short"))
        lp = A.LinearLayout.LayoutParams(-2, -2)
        lp.leftMargin = P(6)
        box.addView(icon, A.LinearLayout.LayoutParams(P(16), P(16)))
        box.addView(tv, lp)
        self.txt["vibe2"] = tv
        self.txt_spec["vibe2"] = (13, 700)
        self.txt_color["vibe2"] = "text"

        def render(locked, title):
            pal = self.pal or {}
            icon.setImageBitmap(icon_bitmap("lock" if locked else "play", P(14)))
            icon.setColorFilter(color_filter(with_alpha(WHITE, 0.8) if locked else pal.get("accent", rgb(0x1ED760))))
            box.setAlpha(F(0.65 if locked else 1.0))
        self._finish_vibe(box, render, flp(-2, P(32)))

    @_t("Ctrl.make_vibe_label")
    def make_vibe_label(self):
        """SoundCloud: a black box over the artwork, like the title and artist ones, with an orange play mark."""
        from android.graphics.drawable import BitmapDrawable
        tv = self._new_text(13, 500)
        tv.setBackgroundColor(jint(BLACK))
        tv.setPadding(P(6), 0, P(8), 0)
        self.txt["vibe2"] = tv
        self.txt_spec["vibe2"] = (13, 500)
        self.txt_color["vibe2"] = "text"
        res = self.ctx.getResources()

        def render(locked, title):
            pal = self.pal or {}
            text = T("vibe_by_track")
            if locked:
                size = P(13)
                lock = BitmapDrawable(res, icon_bitmap("lock", size))
                lock.setBounds(0, 0, size, size)
                lock.setColorFilter(color_filter(with_alpha(WHITE, 0.85)))
                tv.setCompoundDrawables(lock, None, None, None)
                tv.setCompoundDrawablePadding(P(5))
                tv.setText(text)
                tv.setAlpha(F(0.8))
            else:
                tv.setCompoundDrawables(None, None, None, None)
                s = A.SpannableString("▶  " + text)
                s.setSpan(A.ForegroundColorSpan(jint(pal.get("accent", rgb(0xFF5500)))), 0, 1, 33)
                tv.setText(s)
                tv.setAlpha(F(1.0))
            w = self.vibe_label_width()
            if w != self.vibe_w:
                self.vibe_w = w
                self.L.requestLayout()
        self._finish_vibe(tv, render, flp(-2, P(23)))

    @_t("Ctrl.vibe_label_width")
    def vibe_label_width(self):
        tv = self.el.get("vibe")
        if tv is None:
            return 0
        w = float(tv.getPaint().measureText(str(tv.getText()))) + int(tv.getPaddingLeft()) + int(tv.getPaddingRight())
        if self.vibe_locked:
            w += P(13) + P(5)
        return int(w) + 2

    @_t("Ctrl._finish_vibe")
    def _finish_vibe(self, view, render, lp):
        view.setOnClickListener(on_click(lambda: self._press(view, self.act_vibe)))
        self.add_view(view, lp)
        self.el["vibe"] = view
        h = int(lp.height)
        self.make_streak(h < P(44), P(8) if h >= P(44) else (h / 2.0 if h >= P(30) else 0.0))
        self.vibe_render = render
        self.vibe_locked = self.p.mywave() is None
        self.refresh_vibe_text()

    @_t("Ctrl.set_vibe_locked")
    def set_vibe_locked(self, locked):
        if locked != self.vibe_locked:
            self.vibe_locked = locked
            self.refresh_vibe_text()

    @_t("Ctrl.refresh_vibe_text")
    def refresh_vibe_text(self, title=None):
        try:
            self._vibe_text(title)
        except Exception:
            log_exc("wave card")

    @_t("Ctrl._vibe_text")
    def _vibe_text(self, title):
        if self.vibe_render is not None:
            if title is None:
                mo = playing()
                title = str(mo.getMusicTitle() or "") if mo is not None else ""
            self.vibe_render(self.vibe_locked, title)
            return
        tv = self.vibe_line2
        if tv is None:
            return
        if title is None:
            mo = playing()
            title = str(mo.getMusicTitle() or "") if mo is not None else ""
        if self.vibe_locked:
            if self.vibe_lock is None:
                from android.graphics.drawable import BitmapDrawable
                size = P(17)
                self.vibe_lock = BitmapDrawable(self.ctx.getResources(), icon_bitmap("lock", size))
                self.vibe_lock.setBounds(0, 0, size, size)
                if self.pal is not None:
                    self.vibe_lock.setColorFilter(color_filter(self.pal["vibe2"]))
            tv.setCompoundDrawables(self.vibe_lock, None, None, None)
            tv.setCompoundDrawablePadding(P(6))
            tv.setText(title)
        else:
            tv.setCompoundDrawables(None, None, None, None)
            tv.setText("▶ " + title)
        if self.vibe_col is not None:
            self.vibe_col.setAlpha(F(0.55 if self.vibe_locked else 1.0))

    @_t("Ctrl.make_peek")
    def make_peek(self):
        view = A.View(self.ctx)
        r = P(16)
        self.peek_bg = round_bg(with_alpha(WHITE, 0.05), radii=[r, r, r, r, 0, 0, 0, 0])
        view.setBackground(self.peek_bg)
        self.add_view(view, flp(-1, P(60)))
        self.el["peek"] = view

    @_t("Ctrl.make_art")
    def make_art(self):
        view = A.ImageView(self.ctx)
        view.setScaleType(A.ImageView.ScaleType.CENTER_CROP)
        view.setBackground(round_bg(rgb(0x1E1E1E), radius=P(24)))
        view.setClipToOutline(True)
        self.add_view(view, flp(-1, -1), index=0)
        self.el["art"] = view

    @_t("Ctrl.make_wave")
    def make_wave(self):
        self.wave = ScWave(self)

    @_t("Ctrl.make_time_pill")
    def make_time_pill(self):
        tv = self._new_text(11, 400, gravity=17)
        tv.setBackgroundColor(jint(BLACK))
        tv.setPadding(P(8), 0, P(8), 0)
        self.add_view(tv, flp(-2, P(20)))
        self.el["tpill"] = tv
        self.txt["tpill"] = tv
        self.txt_spec["tpill"] = (11, 400)
        self.txt_color["tpill"] = "text"

    @_t("Ctrl.make_comment_bar")
    def make_comment_bar(self):
        box = A.FrameLayout(self.ctx)
        box.setBackground(round_bg(with_alpha(BLACK, 0.7), radius=P(28.9), stroke=(max(1, P(1)), with_alpha(WHITE, 0.22))))
        hint = self._new_text(11, 400)
        hint.setText(T("comment_hint"))
        box.addView(hint, flp(-2, -2, 19, (P(32), 0, 0, 0)))
        emoji = A.TextView(self.ctx)
        emoji.setText("\U0001F525   \U0001F44F   \U0001F972")
        emoji.setTextSize(SP, F(17))
        box.addView(emoji, flp(-2, -2, 21, (0, 0, P(22), 0)))
        self.txt["comment_hint"] = hint
        self.txt_spec["comment_hint"] = (11, 400)
        self.txt_color["comment_hint"] = "text"
        box.setOnClickListener(on_click(self.act_comment))
        self.add_view(box, flp(-1, P(58)))
        self.el["comment_bar"] = box

    @_t("Ctrl.make_anchor")
    def make_anchor(self):
        self.anchor = A.View(self.ctx)
        self.add_view(self.anchor, flp(P(40), P(40)))

    @_t("Ctrl.make_seek")
    def make_seek(self, track_dp=3, fill_dp=3, thumb_dp=12):
        self.seek = LineSeek(self, track_dp, fill_dp, thumb_dp)

    @_t("Ctrl._new_text")
    def _new_text(self, sp, weight, gravity=19):
        tv = A.TextView(self.ctx)
        tv.setTextSize(SP, F(sp))
        tv.setTypeface(self.font(weight))
        tv.setGravity(gravity)
        tv.setSingleLine(True)
        tv.setEllipsize(A.TextUtils.TruncateAt.END)
        tv.setIncludeFontPadding(False)
        return tv

    @_t("Ctrl.text")
    def text(self, name, sp, weight, gravity=19, color="text", spacing=0.0):
        tv = self._new_text(sp, weight, gravity)
        if spacing:
            tv.setLetterSpacing(F(spacing))
        self.add_view(tv, flp(-1, P(24)))
        self.el[name] = tv
        self.txt[name] = tv
        self.txt_spec[name] = (sp, weight)
        self.txt_color[name] = color
        return tv

    @_t("Ctrl.add")
    def add(self, name, icon, icon_dp, box, action, bg=None, tint="icon", bg_key=None):
        b = Btn(self, name, icon, icon_dp, box, action, bg=bg, tint=tint, bg_key=bg_key)
        self.btn[name] = b
        if name == "like":
            try:
                class _LongClick(dynamic_proxy(A.View.OnLongClickListener)):
                    def __init__(self, fn):
                        super().__init__()
                        self.fn = fn
                    def onLongClick(self, v):
                        self.fn()
                        return True
                b.view.setOnLongClickListener(_LongClick(lambda: self.p.show_playlist_sheet(self)))
            except Exception:
                pass

    @_t("Ctrl.restyle")
    def restyle(self, name, icon, icon_dp, box=40, keep_bg=False, bg=None, tint="icon", bg_key=None):
        """Keeps an original button (with its click handlers and menus) and only changes its look."""
        view = self.v[name]
        if not keep_bg and bg is None:
            view.setBackground(None)
        self.btn[name] = Btn(self, name, icon, icon_dp, box, None, bg=bg, own=False, view=view, tint=tint, bg_key=bg_key)

    @_t("Ctrl.title_views")
    def title_views(self):
        sw = self.o["titleView"]
        return [sw.getTextView(), sw.getNextTextView()]

    @_t("Ctrl.artist_views")
    def artist_views(self):
        sw = self.o["artistView"]
        return [sw.getTextView(), sw.getNextTextView()]

    @_t("Ctrl.font")
    def font(self, weight):
        return self.p.fonts.get(self.skin.FONT, weight, self.p.fonts_enabled())

    @_t("Ctrl.apply_static")
    def apply_static(self):
        """Typography and visibility that do not depend on layout."""
        s = self.skin
        pad = P(9) if s.cover_hidden else None
        for views, spec in ((self.title_views(), s.TITLE), (self.artist_views(), s.ARTIST)):
            for tv in views:
                if tv is not None:
                    tv.setTextSize(SP, F(spec[0]))
                    tv.setTypeface(self.font(spec[1]))
                    if pad is not None:
                        tv.setPadding(pad, 0, pad, 0)
        src = self.v["source"]
        src.setTextSize(SP, F(s.SOURCE[0]))
        src.setTypeface(self.font(s.SOURCE[1]))
        for key, gravity in (("time", 19), ("duration", 21)):
            tv = self.v[key]
            tv.setTextSize(SP, F(s.TIME[0]))
            tv.setTypeface(self.font(s.TIME[1]))
            tv.setGravity(gravity)
        for name, tv in self.txt.items():
            spec = self.txt_spec.get(name)
            if spec is not None:
                tv.setTypeface(self.font(spec[1]))
        for name in list(self.HIDDEN) + list(s.hide) + self.hidden_extra:
            self.o[name].setVisibility(GONE)

    # ---- colors
    @_t("Ctrl.stats")
    def stats(self):
        mo = playing()
        return self.p.stats.get(msg_key(mo)) if mo is not None else None

    @_t("Ctrl.refresh_colors")
    def refresh_colors(self, animated):
        pal = self.skin.palette(self.stats(), self.dark or self.skin.force_dark())
        self.pal = pal
        base = get_private_field(self.sheet, "colors")
        pc = base.copy()
        pc.background = pal["background"]
        pc.surfaceContainer = pal["surface"]
        pc.text = pal["text"]
        pc.textSecondary = pal["text2"]
        pc.icon = pal["icon"]
        pc.accent = pal["accent"]
        pc.onAccent = pal["on_accent"]
        pc.tonal = pal["placeholder"]
        pc.onTonal = pal["placeholder_icon"]
        pc.wave = pal["fill"]
        pc.track = pal["track"]
        pc.buffer = pal["card"]
        pc.divider = with_alpha(pal["text"], 0.12)
        glow = pc.glow
        glow[0] = pal["bg_top"]
        glow[1] = pal["bg_bottom"]
        glow[2] = pal["play_bg"]
        glow[3] = pal["play_icon"]
        pc.dark = bool(pal["dark"])
        pc.fromCover = True
        call(self.sheet, SHEET, "animateColors", pc, bool(animated))

    @_t("Ctrl.on_colors")
    def on_colors(self, pc):
        """Runs after the player applied a (possibly mid-animation) palette to its own views."""
        if not self.active or self.pal is None:
            return
        pal = self.pal
        glow = pc.glow
        top, bottom, play_bg, play_icon = int(glow[0]), int(glow[1]), int(glow[2]), int(glow[3])
        if self.bg_draw is not None:
            self.bg_draw.setColors(jarray(jint)([top, bottom]))
        if self.seek is not None:
            self.seek.colors(int(pc.track), int(pc.wave), pal["thumb"])
        live = {"play_bg": play_bg, "play_icon": play_icon}
        for name, b in self.btn.items():
            if b.bg_key is not None:
                b.set_bg(live.get(b.bg_key, pal.get(b.bg_key, 0)))
            if b.tint_key is not None and name != "like":
                b.set_tint(live.get(b.tint_key, pal.get(b.tint_key, pal["icon"])))
        for name, key in self.txt_color.items():
            self.txt[name].setTextColor(jint(pal.get(key, pal["text"])))
        self.paint_like()
        self.skin.colors(pal, pc)
        self.skin.dynamic()
        if self.streak is not None:
            self.streak.colors(pal)
            self.sync_streak()

    @_t("Ctrl.paint_like", True)
    def paint_like(self):
        b = self.btn.get("like")
        if b is None or self.pal is None:
            return
        off, off_key, on, on_key, bicolor = self.skin.like_icons
        liked = bool(self.p.heart_on(self))
        prev, prev_track = getattr(b, "liked", None), getattr(b, "liked_track", None)
        b.liked, b.liked_track = liked, self.track_id
        # animate only a change the user just made on this same track, not a track switch or a recolor
        anim = (prev is not None and prev != liked and prev_track == self.track_id
                and time.time() - getattr(self, "like_touch", 0.0) < 30.0)
        if liked:
            if bicolor:
                if anim:
                    b.pop(on, self.pal[on_key], self.pal["on_accent"])
                else:
                    b.set_icon(on, self.pal[on_key], self.pal["on_accent"])
            else:
                if anim:
                    b.pop(on)
                else:
                    b.set_icon(on)
                b.set_tint(self.pal[on_key])
        else:
            b.set_icon(off)
            b.set_tint(self.pal[off_key])
            if anim:
                b.bump()

    @_t("Ctrl.install_collapse")
    def install_collapse(self):
        """The stock ⌄ closes the whole player. With lyrics or the queue open it returns to the player first."""
        def handler(view, event):
            if self.closed or not self.active or self.mode() == 0:
                return False
            if int(event.getActionMasked()) == 1:
                ui(self.to_main)
            return True
        try:
            self.v["collapse"].setOnTouchListener(touch_listener(handler))
        except Exception:
            log_exc("collapse")

    @_t("Ctrl.to_main")
    def to_main(self):
        if not self.closed and self.mode() != 0:
            call(self.sheet, SHEET, "selectMode", jint(0))

    @_t("Ctrl.lyrics_area")
    def lyrics_area(self):
        live = getattr(self.skin, "live", None)
        if live is not None and live.shown():
            return live.sv
        return self.o["lyricsView"]

    @_t("Ctrl.in_seek")
    def in_seek(self, x, y):
        box = getattr(self.seek, "box", None) if self.seek is not None else None
        try:
            if box is None or not bool(box.isShown()):
                return False
            loc = jarray(jint)([0, 0])
            box.getLocationOnScreen(loc)
            pad = P(12)
            return (loc[0] - pad <= x <= loc[0] + int(box.getWidth()) + pad
                    and loc[1] - pad <= y <= loc[1] + int(box.getHeight()) + pad)
        except Exception:
            _dexc("Ctrl.in_seek:L4415")
            return False

    # ---- state
    @_t("Ctrl.mode")
    def mode(self):
        try:
            return int(jfield(SHEET, "mode").getInt(self.sheet))
        except Exception:
            _dexc("Ctrl.mode:L4424")
            return 0

    @_t("Ctrl.noforwards")
    def noforwards(self):
        try:
            return bool(jfield(SHEET, "noforwards").getBoolean(self.sheet))
        except Exception:
            _dexc("Ctrl.noforwards:L4432")
            return False

    @_t("Ctrl.update_state")
    def update_state(self):
        """Play/pause picture, like, repeat picture, mode buttons."""
        if not self.active:
            return
        mc = MediaController.getInstance()
        paused = as_bool(mc.isMessagePaused())
        play = self.btn.get("play")
        if play is not None:
            play.set_icon("play" if paused else "pause", animate=True)
        rep = self.btn.get("repeat")
        if rep is not None:
            mode = int(SharedConfig.repeatMode)
            rep.set_icon("repeat_one" if mode == 2 else "repeat", force=True)
            last = getattr(rep, "mode", None)
            rep.mode = mode
            if last is not None and last != mode:
                rep.spin()
        sh = self.btn.get("shuffle")
        if sh is not None:
            sh.set_icon("shuffle", force=True)
        self.hide_stock_header()
        mo = mc.getPlayingMessageObject()
        track = msg_key(mo) if mo is not None else None
        if track != self.track_id:
            self.track_id = track
            self.on_track_changed(mo)
        pc = get_private_field(self.sheet, "colors")
        if pc is not None and self.pal is not None:
            self.on_colors(pc)

    @_t("Ctrl.hide_stock_header")
    def hide_stock_header(self):
        if not self.active:
            return
        for name in ("profileButton", "headerSubtitle"):
            view = self.o[name]
            if int(view.getVisibility()) != GONE:
                view.setVisibility(GONE)

    @_t("Ctrl.current_cover")
    def current_cover(self):
        """Bitmap of the cover the player shows, if it already belongs to the playing track."""
        try:
            cover = self.o["coverView"]
            cmo = cover.getMessageObject()
            receiver = cover.getImageReceiver()
            if cmo is None or receiver is None or msg_key(cmo) != self.track_id:
                return None
            if as_bool(get_private_field(cover, "placeholders")[as_int(get_private_field(cover, "current"), 0)]):
                return None
            bmp = receiver.getBitmap()
            if bmp is None or as_bool(bmp.isRecycled()):
                return None
            return bmp
        except Exception:
            log_exc("current cover")
            return None

    @_t("Ctrl.on_track_changed")
    def on_track_changed(self, mo):
        self.art_for = None
        bmp = self.current_cover() if mo is not None else None
        if bmp is not None and self.track_id not in self.p.stats:
            try:
                self.p.stats[self.track_id] = cover_stats(bmp)
            except Exception:
                log_exc("stats on track change")
        self.skin.track_changed(mo)
        if bmp is not None:
            self.skin.cover_loaded(mo, bmp)
        if self.pal is not None:
            self.refresh_colors(True)

    @_t("Ctrl.cover_loaded")
    def cover_loaded(self, mo, receiver):
        key = msg_key(mo)
        bmp = receiver.getBitmap() if receiver is not None else None
        if bmp is None or as_bool(bmp.isRecycled()):
            return
        fresh = key not in self.p.stats
        if fresh:
            self.p.stats[key] = cover_stats(bmp)
            if len(self.p.stats) > 60:
                for old in list(self.p.stats.keys())[:20]:
                    self.p.stats.pop(old, None)
        if key == self.track_id:
            self.skin.cover_loaded(mo, bmp)
            if fresh:
                self.refresh_colors(True)

    @_t("Ctrl.update_art")
    def update_art(self):
        """Artwork as the full-bleed SoundCloud card."""
        art = self.el.get("art")
        if art is None or self.art_for == self.track_id:
            return
        try:
            bmp = self.current_cover()
            if bmp is None:
                return
            art.setImageBitmap(cover_copy(bmp))
            self.art_for = self.track_id
        except Exception:
            log_exc("art")

    @_t("Ctrl.motion_ready")
    def motion_ready(self):
        """True once the player shows the first frame of a live (motion) cover."""
        try:
            cover = self.o["coverView"]
            cur = as_int(get_private_field(cover, "current"), 0)
            paths = get_private_field(cover, "motionPaths")
            shown = get_private_field(cover, "motionShownAt")
            if paths is None or shown is None:
                return False
            return paths[cur] is not None and int(shown[cur]) != 0
        except Exception:
            log_exc("motion state")
            return False

    @_t("Ctrl.source_kind")
    def source_kind(self, mo):
        try:
            if get_private_field(self.sheet, "savedMusicList") is not None:
                return "from_profile"
            if as_bool(MediaController.getInstance().currentPlaylistIsGlobalSearch()):
                return "from_search"
            did = int(mo.getDialogId())
            acc = int(mo.currentAccount)
            if did == int(UserConfig.getInstance(acc).getClientUserId()):
                return "from_saved"
            if did < 0:
                from org.telegram.messenger import MessagesController, ChatObject
                chat = MessagesController.getInstance(acc).getChat(A.Long.valueOf(-did))
                if chat is not None and as_bool(ChatObject.isChannel(chat)) and not as_bool(chat.megagroup):
                    return "from_channel"
                return "from_group"
            if did > 0:
                return "from_chat"
        except Exception:
            log_exc("source kind")
        return "from_music"

    # ---- animation
    @_t("Ctrl.anim_set", True)
    def anim_set(self, key, value):
        self.anim_tok.pop(key, None)
        self.anim[key] = value
        self.on_transitions()

    @_t("Ctrl.animate", True)
    def animate(self, key, target, ms):
        start = self.anim.get(key, 0.0)
        t0 = time.time()
        token = object()
        self.anim_tok[key] = token

        def step():
            if self.closed or self.anim_tok.get(key) is not token:
                return
            k = clamp01((time.time() - t0) * 1000.0 / ms)
            self.anim[key] = lerp(start, target, k)
            self.on_transitions()
            if k < 1.0:
                ui(step, 16)
            else:
                self.anim_tok.pop(key, None)
        step()

    # ---- layout
    @_t("Ctrl.env")
    def env(self):
        L = self.L
        h = int(L.getHeight())
        try:
            nav = as_int(call(L, LAYOUT, "getNavigationBottomInset"))
        except Exception:
            log_exc("nav inset")
            nav = 0
        return {
            "cl": int(jfield(LAYOUT, "contentLeft").getInt(L)),
            "ct": int(jfield(LAYOUT, "contentTop").getInt(L)),
            "cw": int(jfield(LAYOUT, "contentWidth").getInt(L)),
            "cb": h - nav,
            "w": int(L.getWidth()), "h": h,
        }

    @_t("Ctrl.usable")
    def usable(self):
        L = self.L
        return bool(jfield(LAYOUT, "fullscreen").getBoolean(L)) and not bool(jfield(LAYOUT, "landscape").getBoolean(L))

    @_t("Ctrl.set_active")
    def set_active(self, active):
        if active == self.active:
            return
        self.active = active
        log("skin %s" % ("active" if active else "passive (landscape/tablet)"))
        if not active and self.streak is not None:
            self.streak.set_visible(False)
        for view in self.mine:
            view.setVisibility(VISIBLE if active else GONE)
        self.vis_state.clear()
        hidden = list(self.HIDDEN) + list(self.skin.hide) + self.hidden_extra
        for name in hidden:
            if name in ("profileButton", "headerSubtitle"):
                continue
            self.o[name].setVisibility(GONE if active else VISIBLE)
        for name, view in self.o.items():
            view.setTranslationX(F(0))
            view.setTranslationY(F(0))
        self.child_count = -1
        if not active:
            self.release_foreign()
        if active:
            self.refresh_all()
        else:
            call(self.sheet, SHEET, "updateProfileState", False)
            call(self.sheet, SHEET, "updateHeader")
        try:
            self.skin.active_changed(active)
        except Exception:
            log_exc("skin active")
        self.sync_canvas()
        self.L.requestLayout()

    @_t("Ctrl.sync_canvas")
    def sync_canvas(self):
        """Lets exteraGram 13.2.2+ re-check its track video background after the skin turned on or off."""
        try:
            call(self.sheet, SHEET, "syncCanvas")
        except Exception:
            _dexc("Ctrl.sync_canvas")

    @_t("Ctrl.on_layout", True)
    def on_layout(self):
        if self.closed:
            return
        usable = self.usable()
        if usable != self.active:
            self.set_active(usable)
        if not self.active:
            return
        e = self.env()
        if e["cw"] <= 0 or e["h"] <= 0:
            return
        g = self.skin.geometry(e)
        self.geo = g
        if "bg" in self.el:
            place(self.el["bg"], 0, 0, e["w"], e["h"])
        for name, rect in g.items():
            if not isinstance(rect, tuple) or len(rect) < 4:
                continue
            if name in self.btn:
                self.btn[name].place(rect)
            elif name == "seek" and self.seek is not None:
                self.seek.place(rect[:4])
            elif name == "wave" and self.wave is not None:
                self.wave.place(rect[:4], g["wave_center"] - rect[0])
            elif name in self.el:
                v_el = self.el[name]
                rx, ry, rw, rh = int(rect[0]), int(rect[1]), max(0, int(rect[2])), max(0, int(rect[3]))
                if name == "live":
                    lp = v_el.getLayoutParams()
                    if lp is not None and (int(lp.width) != rw or int(lp.height) != rh or int(lp.leftMargin) != rx or int(lp.topMargin) != ry):
                        lp.width = rw
                        lp.height = rh
                        lp.leftMargin = rx
                        lp.topMargin = ry
                        v_el.setLayoutParams(lp)
                if int(v_el.getLeft()) != rx or int(v_el.getTop()) != ry or int(v_el.getWidth()) != rw or int(v_el.getHeight()) != rh:
                    place(v_el, *rect[:4])
            elif name in ("source", "time", "duration"):
                place(self.v[name], *rect[:4])
        if "vibe" in g:
            g["vibe_size"] = (int(g["vibe"][2]), int(g["vibe"][3]))
            if self.streak is not None:
                vx, vy, vw, vh = (int(v) for v in g["vibe"][:4])
                if self.streak.compact and self.skin.key == "soundcloud":
                    vw = max(vw, P(170))  # the SoundCloud label is only as wide as its own text
                sb = self.streak.box
                if int(sb.getLeft()) != vx or int(sb.getTop()) != vy or int(sb.getWidth()) != vw or int(sb.getHeight()) != vh:
                    place(sb, vx, vy, vw, vh)
        if "more" in g:
            place(self.anchor, *g["more"][:4])
        if not bool(jfield(LAYOUT, "keyboardLayout").getBoolean(self.L)):
            sx, sy, sw, sh = g["stage"]
            ix, iy, iw, ih = int(sx), int(sy), max(0, int(sw)), max(0, int(sh))
            for k_stage in ("lyricsView", "queueView"):
                sv_stage = self.o[k_stage]
                if int(sv_stage.getLeft()) != ix or int(sv_stage.getTop()) != iy or int(sv_stage.getWidth()) != iw or int(sv_stage.getHeight()) != ih:
                    place(sv_stage, sx, sy, sw, sh)
        pins, rects = [], {}
        for name, rect in g.items():
            if not isinstance(rect, tuple) or len(rect) < 4:
                continue
            if name in self.btn and not self.btn[name].own:
                view = self.btn[name].view
            elif name in ("source", "time", "duration"):
                view = self.v[name]
            else:
                continue
            rects[name] = (int(rect[0]), int(rect[1]), max(0, int(rect[2])), max(0, int(rect[3])))
            pins.append((name, view))
        self.pinned, self.pin_rect = pins, rects
        self.title_w = self.artist_w = None
        self.scan_foreign()
        self.place_time_pill()
        self.on_transitions()
        self.refresh_progress()

    @_t("Ctrl.place_time_pill")
    def place_time_pill(self):
        tv = self.el.get("tpill")
        g = self.geo
        if tv is None or g is None or "tpill_base" not in g:
            return
        cx, base = g["tpill_base"]
        w = int(tv.getPaint().measureText(str(tv.getText()))) + P(20)
        place(tv, cx - w / 2.0, base - P(20), w, P(20))

    @_t("Ctrl.scan_foreign")
    def scan_foreign(self):
        """Finds the views other plugins put into the player, My Wave's likes and streak bar for example.

        They are laid out for the stock player, so on a skin they land on top of its buttons. The skin has its
        own buttons for the same things, placed as in the original app (likes go through My Wave as well),
        so while the skin is shown those views stay hidden and the buttons the skin moved stay where it put them.
        """
        try:
            L = self.L
            count = int(L.getChildCount())
            if count == self.child_count:
                return
            self.child_count = count
            own = self.own_views()
            mine = self.mine_java()
            cast = get_private_field(self.sheet, "castButton")
            found = []
            for i in range(count):
                child = L.getChildAt(i)
                if child is None or bool(own.contains(child)) or bool(mine.contains(child)):
                    continue
                if cast is not None and child.equals(cast):
                    continue
                if str(child.getClass().getName()).endswith("HintView2"):
                    continue
                found.append(child)
            entries = []
            for view in found:
                old = next((e for e in self.foreign if e[0].equals(view)), None)
                entries.append(old if old is not None else [view, None])
            if len(entries) != len(self.foreign) or any(e[1] is None for e in entries):
                log("views of other plugins in the player: %s" %
                    (", ".join(str(e[0].getClass().getName()) for e in entries) or "none"))
            self.foreign = entries
            self.update_guard()
            self.enforce()
        except Exception:
            log_exc("other plugins' views")

    @_t("Ctrl.own_views")
    def own_views(self):
        """exteraGram's own player views. The layout keeps them in a set; if a later version renames it,
        every view the player sheet holds in a field counts as its own."""
        try:
            return jfield(LAYOUT, "ownViews").get(self.L)
        except Exception:
            _dexc("Ctrl.own_views:L4767")
            pass
        from java.util import HashSet
        known = HashSet()
        try:
            for f in jclass_obj(SHEET).getDeclaredFields():
                try:
                    f.setAccessible(True)
                    value = f.get(self.sheet)
                    if isinstance(value, A.View):
                        known.add(value)
                except Exception:
                    _dexc("Ctrl.own_views:L4779")
                    pass
        except Exception:
            log_exc("player fields")
        for view in self.o.values():
            known.add(view)
        return known

    @_t("Ctrl.update_guard")
    def update_guard(self):
        need = self.active and not self.closed and (bool(self.foreign) or self.p.mywave() is not None)
        if need and self.guard is None:
            self.guard = predraw_listener(self.enforce)
            self.L.getViewTreeObserver().addOnPreDrawListener(self.guard)
        elif not need and self.guard is not None:
            self.remove_guard()

    @_t("Ctrl.remove_guard")
    def remove_guard(self):
        guard, self.guard = self.guard, None
        if guard is not None:
            try:
                self.L.getViewTreeObserver().removeOnPreDrawListener(guard)
            except Exception:
                log_exc("remove guard")

    _ho = True
    _ho_at = 0.0

    @_t("Ctrl.enforce", True)
    def enforce(self):
        """Runs before every frame while another plugin shares the player: the last word on what is shown where.
        Never requests a new layout pass, so two plugins can not keep each other busy."""
        if self.closed or not self.active:
            return
        now = time.time()
        if now - self._ho_at > 1.0:
            self._ho_at = now
            self._ho = self.p.hide_others()
        if self._ho:
            for e in self.foreign:
                view = e[0]
                vis = int(view.getVisibility())
                if vis == VISIBLE:
                    e[1] = VISIBLE
                    view.setVisibility(INVISIBLE)
                elif vis == GONE:
                    e[1] = GONE
        for name, view in self.pinned:
            rect = self.pin_rect.get(name)
            if rect is not None:
                x, y, w, h = rect
                if int(view.getLeft()) != x or int(view.getTop()) != y or int(view.getWidth()) != w \
                        or int(view.getHeight()) != h:
                    view.measure(exact(w), exact(h))
                    view.layout(x, y, x + w, y + h)
            tx, ty = self.pin_tr.get(name, (0.0, 0.0))
            if abs(float(view.getTranslationX()) - tx) > 0.5:
                view.setTranslationX(F(tx))
            if abs(float(view.getTranslationY()) - ty) > 0.5:
                view.setTranslationY(F(ty))
        o = self.o
        for group in (self.HIDDEN, self.skin.hide, self.hidden_extra):
            for name in group:
                if name == "profileButton" or name == "headerSubtitle":
                    continue
                view = o[name]
                if int(view.getVisibility()) == VISIBLE:
                    view.setVisibility(INVISIBLE)

    @_t("Ctrl.release_foreign")
    def release_foreign(self):
        """Gives other plugins their views back (landscape, the skin turned off, the plugin unloaded)."""
        self.remove_guard()
        for e in self.foreign:
            try:
                if e[1] == VISIBLE and int(e[0].getVisibility()) == INVISIBLE:
                    e[0].setVisibility(VISIBLE)
            except Exception:
                log_exc("release")
        self.foreign = []
        self.child_count = -1

    @_t("Ctrl.on_transitions")
    def on_transitions(self):
        """Runs after every frame of the player's own mode animation and re-asserts the skin geometry."""
        if self.closed or not self.active or self.geo is None:
            return
        g = self.geo
        sheet, L = self.sheet, self.L
        keyboard = bool(jfield(LAYOUT, "keyboardLayout").getBoolean(L))
        self.show_controls(not keyboard)
        if keyboard:
            return
        f = clamp01(float(jfield(SHEET, "modeProgress").getFloat(sheet)))
        cover = self.o["coverView"]
        a, b = self.skin.cover_rect(g), g["cover_c"]
        rect = (lerp(a[0], b[0], f), lerp(a[1], b[1], f), lerp(a[2], b[2], f), lerp(a[3], b[3], f))
        cover.setCoverRect(F(rect[0]), F(rect[1]), F(rect[2]), F(rect[3]), F(f))
        cover.setHideProgress(F(1.0 if self.skin.cover_hidden else 0.0))
        self.skin.canvas_layout(rect, f)
        shift = self.skin.title_shift() * (1.0 - f)
        t, ar = g["title"], g["artist"]
        main_t = (t[0] + shift, t[1], t[2] - shift, t[3])
        main_a = (ar[0] + shift, ar[1], ar[2] - shift, ar[3])
        self.move(self.o["titleView"], main_t, g["title_c"], f, "title_w")
        self.move(self.o["artistView"], main_a, g["artist_c"], f, "artist_w")
        tr = {}
        for name, (main, comp) in self.skin.moving(g).items():
            view = self.btn[name].view if name in self.btn else self.el.get(name)
            if view is None:
                if name == "seek" and self.seek is not None:
                    view = self.seek.box
                else:
                    view = self.v.get(name)
            if view is not None:
                tx, ty = (comp[0] - main[0]) * f, (comp[1] - main[1]) * f
                tr[name] = (tx, ty)
                view.setTranslationX(F(tx))
                view.setTranslationY(F(ty))
        self.pin_tr = tr
        for name in self.skin.fade_main:
            self.set_alpha(name, 1.0 - smooth(f * 1.6))
            if name == "vibe" and self.streak is not None:
                self.set_alpha("streak", 1.0 - smooth(f * 1.6))
        self.skin.transitions(g, f)

    @_t("Ctrl.move")
    def move(self, view, main, compact, f, width_attr):
        x, y = lerp(main[0], compact[0], f), lerp(main[1], compact[1], f)
        w = int(lerp(main[2], compact[2], f))
        if getattr(self, width_attr) != w or int(view.getWidth()) != w or int(view.getLeft()) != int(main[0]) \
                or int(view.getTop()) != int(main[1]):
            setattr(self, width_attr, w)
            place(view, main[0], main[1], w, main[3])
        view.setTranslationX(F(x - main[0]))
        view.setTranslationY(F(y - main[1]))

    @_t("Ctrl.show_controls")
    def show_controls(self, shown):
        if shown == self.controls_shown:
            return
        self.controls_shown = shown
        self.refresh_all()

    # ---- progress
    @_t("Ctrl.refresh_progress", True)
    def refresh_progress(self):
        if not self.active:
            return
        try:
            p = float(self.o["seekBar"].getProgress())
            if self.seek is not None and not self.seek.dragging:
                self.seek.set(p)
            if self.wave is not None and not self.wave.dragging:
                self.wave.set(p)
            self.skin.progress()
        except Exception:
            log_exc("progress")

    @_t("Ctrl.seek_preview")
    def seek_preview(self, p):
        mo = playing()
        if mo is not None:
            self.v["time"].setText(str(AndroidUtilities.formatShortDuration(int(float(mo.getDuration()) * p))))
            self.skin.progress()

    @_t("Ctrl.seek_to")
    def seek_to(self, p):
        mc = MediaController.getInstance()
        mo = mc.getPlayingMessageObject()
        if mo is None:
            return
        mc.seekToProgress(mo, F(p))
        jfield(SHEET, "lastTime").setInt(self.sheet, -1)
        call(self.sheet, SHEET, "updateProgress", mo)

    # ---- actions
    @_t("Ctrl.act_play")
    def act_play(self):
        call(self.sheet, SHEET, "togglePlay")

    @_t("Ctrl.act_prev")
    def act_prev(self):
        if playing() is None:
            return
        jfield(SHEET, "pendingDirection").setInt(self.sheet, -1)
        MediaController.getInstance().playPreviousMessage()

    @_t("Ctrl.act_next")
    def act_next(self):
        if playing() is None:
            return
        jfield(SHEET, "pendingDirection").setInt(self.sheet, 1)
        MediaController.getInstance().playNextMessage()

    @_t("Ctrl.act_lyrics")
    def act_lyrics(self):
        call(self.sheet, SHEET, "selectMode", jint(0 if self.mode() == 1 else 1))

    @_t("Ctrl.act_queue")
    def act_queue(self):
        call(self.sheet, SHEET, "selectMode", jint(0 if self.mode() == 2 else 2))

    @_t("Ctrl.act_share")
    def act_share(self):
        mo = playing()
        if mo is None or self.actions is None:
            return
        if self.noforwards():
            self.bulletin(T("protected"))
            return
        self.actions.forward(mo, False)

    @_t("Ctrl.act_like")
    def act_like(self):
        self.like_touch = time.time()
        self.p.show_playlist_sheet(self)

    @_t("Ctrl.act_dislike")
    def act_dislike(self):
        self.like_touch = time.time()
        self.p.dislike(self)

    @_t("Ctrl.act_timer")
    def act_timer(self):
        opts = call(self.sheet, SHEET, "makeMenu", self.btn["timer"].view, False, True)
        self.p.fill_timer_menu(opts, opts.dismiss)
        opts.setGravity(5)
        opts.show()

    @_t("Ctrl.act_cast")
    def act_cast(self):
        try:
            if not bool(jfield(SHEET, "castAvailable").getBoolean(self.sheet)):
                self.bulletin(T("no_cast"))
                return
            btn = get_private_field(self.sheet, "castButton")
            AndroidUtilities.removeFromParent(btn)
            btn.setVisibility(INVISIBLE)
            self.L.addView(btn, flp(P(1), P(1)))
            from org.telegram.messenger.chromecast import ChromecastController
            ChromecastController.getInstance().setCurrentMediaAndCastIfNeeded(MediaController.getInstance().getCurrentChromecastMedia())
            ui(lambda: btn.performClick(), 80)
        except Exception:
            log_exc("cast")
            self.bulletin(T("no_cast"))

    @_t("Ctrl.act_download")
    def act_download(self):
        mo = playing()
        if mo is None or self.actions is None:
            return
        if self.noforwards():
            self.bulletin(T("protected"))
            return
        self.actions.saveToMusic(mo)
        self.p.mark_saved()
        self.skin.dynamic()

    # ---- My Wave streak in place of the wave card
    @_t("Ctrl.make_streak")
    def make_streak(self, compact, radius):
        try:
            sv = StreakView(self, compact, radius)
            self.add_view(sv.box, flp(-1, P(32 if compact else 52)))
            self.el["streak"] = sv.box
            self.wants["streak"] = False
            self.streak = sv
            self.streak_born = time.time()
            self.refresh_el("streak")
        except Exception:
            self.streak = None
            log_exc("streak view")

    @_t("Ctrl.sync_streak")
    def sync_streak(self):
        """While My Wave plays, the card that starts it goes away; the streak takes its place when the wave
        plugin has its streak switched on. Runs with every state/colour update, so it only acts on changes."""
        sv = self.streak
        card = self.el.get("vibe")
        if sv is None or card is None:
            return
        wave = self.p.mywave()
        on = bool(wave is not None and getattr(wave, "active", False))
        try:
            show = on and bool(wave.get_setting("show_streak", True))
        except Exception:
            show = on
        now = time.time()
        animate = now - self.streak_born > 0.8
        # let the tap effect play on the card before it leaves
        wait = int(max(0.0, 0.45 - (now - self.vibe_tap_at)) * 1000) if animate else 0
        if on != self.wave_on:
            first = self.wave_on is None
            self.wave_on = on
            if on:
                self._card_out(card, animate and not first, wait)
            else:
                self._card_in(card, animate and not first)
        if show != self.streak_on:
            self.streak_on = show
            if show:
                def go():
                    if not self.streak_on or self.closed:
                        return
                    sv.reset_look()
                    self.want("streak", True)
                    self.refresh_el("streak")
                    w = self.p.mywave()
                    if w is not None:
                        sv.update(w, entering=True)
                ui(go, wait + (180 if animate else 0))
            else:
                if animate:
                    sv.leave()

                def gone():
                    if self.streak_on or self.closed:
                        return
                    self.want("streak", False)
                    sv.reset_look()
                    self.refresh_el("streak")
                ui(gone, 210 if animate else 0)
        elif show and bool(self.vis_state.get("streak") == VISIBLE):
            sv.update(wave)

    def _card_out(self, card, animate, wait):
        def fin():
            if not self.wave_on or self.closed:
                return
            self.want("vibe", False)
            try:
                card.setScaleX(F(1.0))
                card.setScaleY(F(1.0))
            except Exception:
                _dexc("Ctrl._card_out")
            self.refresh_el("vibe")
        if not animate:
            fin()
            return

        def fade():
            if not self.wave_on or self.closed:
                return
            try:
                card.animate().cancel()
                card.animate().alpha(F(0.0)).scaleX(F(0.9)).scaleY(F(0.9)).setDuration(jlong(200)).start()
            except Exception:
                _dexc("Ctrl._card_out.fade")
            ui(fin, 210)
        ui(fade, wait)

    def _card_in(self, card, animate):
        self.want("vibe", True)
        self.refresh_el("vibe")
        if animate:
            try:
                from android.view.animation import OvershootInterpolator
                card.animate().cancel()
                card.setScaleX(F(0.9))
                card.setScaleY(F(0.9))
                card.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(380)).setInterpolator(OvershootInterpolator(F(2.0))).start()
            except Exception:
                _dexc("Ctrl._card_in")

    @_t("Ctrl.act_vibe")
    def act_vibe(self):
        self.vibe_tap_at = time.time()
        self.p.mywave_miss_at = 0.0
        wave = self.p.mywave()
        card = self.el.get("vibe")
        if wave is not None:
            self.set_vibe_locked(False)
            self.wave_burst().play(card, (self.pal or {}).get("accent", WHITE), self.swoosh)
            wave.action_track_wave()
            return
        self.set_vibe_locked(True)
        self.wave_burst().shake(card)
        self.show_wave_needed()

    @_t("Ctrl.wave_burst")
    def wave_burst(self):
        fx = getattr(self, "_wave_fx", None)
        if fx is None:
            fx = self._wave_fx = WaveBurst(self)
        return fx

    @_t("Ctrl.activity")
    def activity(self):
        act = get_private_field(self.actions, "activity") if self.actions is not None else None
        return act if act is not None else self.ctx

    @_t("Ctrl.show_wave_needed")
    def show_wave_needed(self):
        """Explains the lock and offers the post where My Wave is published."""
        try:
            from org.telegram.ui.ActionBar import AlertDialog
            b = AlertDialog.Builder(self.activity())
            b.setTitle(T("wave_needed"))
            b.setMessage(T("wave_needed_text"))
            b.setPositiveButton(T("open_post"), dialog_button(self.open_post))
            b.setNegativeButton(T("close"), dialog_button(lambda: None))
            b.show()
        except Exception:
            log_exc("wave dialog")
            self.bulletin(T("wave_needed"))

    @_t("Ctrl.open_post")
    def open_post(self):
        act = self.activity()
        try:
            self.sheet.dismiss()
        except Exception:
            log_exc("dismiss player")

        def go():
            try:
                from org.telegram.messenger.browser import Browser
                Browser.openUrl(act, MYWAVE_POST)
            except Exception:
                log_exc("open post")
        ui(go, 250)

    @_t("Ctrl.act_follow")
    def act_follow(self):
        mo = playing()
        if mo is not None and self.actions is not None:
            self.actions.searchArtist(str(mo.getMusicAuthor() or ""))

    @_t("Ctrl.act_comment")
    def act_comment(self):
        mo = playing()
        if mo is None or self.actions is None:
            return
        if int(mo.getId()) <= 0:
            self.bulletin(T("no_chat"))
            return
        self.actions.showInChat(mo)

    @_t("Ctrl.bulletin")
    def bulletin(self, text):
        try:
            from org.telegram.messenger import R as R_tg
            call(self.sheet, SHEET, "bulletins").createSimpleBulletin(R_tg.raw.info, text).show()
        except Exception:
            _dexc("Ctrl.bulletin:L5098")
            toast(text)

    @_t("Ctrl.menu_action")
    def menu_action(self, kind):
        if kind == "speed":
            call(self.sheet, SHEET, "showSpeedMenu", self.anchor)
        elif kind == "order":
            call(self.sheet, SHEET, "showOrderMenu", self.anchor)
        elif kind == "lyrics":
            self.act_lyrics()
        elif kind == "dislike":
            self.act_dislike()
        elif kind == "playlist":
            self.p.show_playlist_sheet(self)

    @_t("Ctrl.close")
    def close(self):
        if self.streak is not None:
            try:
                self.streak.set_visible(False)
            except Exception:
                log_exc("streak stop")
        if not self.closed:
            try:
                self.release_foreign()
            except Exception:
                log_exc("close")
            try:
                self.skin.release()
            except Exception:
                log_exc("skin release")
            self.closed = True
            self.sync_canvas()
        self.closed = True


__all__ = [
    'Ctrl',
]
