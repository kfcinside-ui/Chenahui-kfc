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


class WaveBurst:
    """'My Wave' start effect around a card: rings and a soft glow spread from it, a light sweep runs across it,
    the card springs. Everything is a drawable in a view overlay moved by native ObjectAnimators, so no Python
    runs per frame and no layout pass happens; the drawables are removed once the effect is over."""

    RING_MS = 950
    RINGS = 3
    STAGGER = 150

    @_t("WaveBurst.__init__")
    def __init__(self, ctrl):
        self.c = ctrl
        self.busy_until = 0.0
        self.glow_bmp = None
        self.sweep_bmp = None

    def _glow(self):
        if self.glow_bmp is None:
            n = 96
            bmp = A.Bitmap.createBitmap(n, n, A.Bitmap.Config.ARGB_8888)
            from android.graphics import RadialGradient, Shader
            paint = A.Paint(1)
            colors = jarray(jint)([sgn(0xFFFFFFFF), sgn(0x66FFFFFF), sgn(0x00FFFFFF)])
            stops = jarray(jfloat)([0.0, 0.45, 1.0])
            paint.setShader(RadialGradient(F(n / 2.0), F(n / 2.0), F(n / 2.0), colors, stops, Shader.TileMode.CLAMP))
            A.Canvas(bmp).drawCircle(F(n / 2.0), F(n / 2.0), F(n / 2.0), paint)
            self.glow_bmp = bmp
        return self.glow_bmp

    def _sweep(self):
        if self.sweep_bmp is None:
            w, h = 64, 4
            bmp = A.Bitmap.createBitmap(w, h, A.Bitmap.Config.ARGB_8888)
            from android.graphics import LinearGradient, Shader
            paint = A.Paint(1)
            colors = jarray(jint)([sgn(0x00FFFFFF), sgn(0x59FFFFFF), sgn(0x00FFFFFF)])
            paint.setShader(LinearGradient(F(0), F(0), F(w), F(0), colors, None, Shader.TileMode.CLAMP))
            A.Canvas(bmp).drawRect(F(0), F(0), F(w), F(h), paint)
            self.sweep_bmp = bmp
        return self.sweep_bmp

    @staticmethod
    def _bounds(d, r0, r1, ms, delay, interp):
        from android.animation import ObjectAnimator, RectEvaluator
        an = ObjectAnimator.ofObject(d, "bounds", RectEvaluator(), r0, r1)
        an.setDuration(jlong(ms))
        an.setStartDelay(jlong(delay))
        an.setInterpolator(interp)
        an.start()

    @staticmethod
    def _float(d, prop, v0, v1, ms, delay):
        from android.animation import ObjectAnimator
        from android.view.animation import DecelerateInterpolator
        an = ObjectAnimator.ofFloat(d, prop, jarray(jfloat)([float(v0), float(v1)]))
        an.setDuration(jlong(ms))
        an.setStartDelay(jlong(delay))
        an.setInterpolator(DecelerateInterpolator(F(1.2)))
        an.start()

    @staticmethod
    def _alpha(d, a0, a1, ms, delay):
        from android.animation import ObjectAnimator
        an = ObjectAnimator.ofInt(d, "alpha", jarray(jint)([int(a0), int(a1)]))
        an.setDuration(jlong(ms))
        an.setStartDelay(jlong(delay))
        an.start()

    @_t("WaveBurst.play")
    def play(self, card, color, swoosh=None):
        now = time.time()
        if now < self.busy_until or card is None:
            self.spring(card)
            return
        self.spring(card)
        try:
            self._play(card, color, swoosh)
            self.busy_until = now + (self.RING_MS + self.STAGGER * self.RINGS) / 1000.0
        except Exception:
            log_exc("wave burst")

    def _play(self, card, color, swoosh):
        from android.graphics import Rect
        from android.graphics.drawable import BitmapDrawable
        from android.view.animation import DecelerateInterpolator, AccelerateDecelerateInterpolator
        host = self.c.L
        over = host.getOverlay()
        res = card.getResources()
        l, t, r, b = int(card.getLeft()), int(card.getTop()), int(card.getRight()), int(card.getBottom())
        w, h = max(1, r - l), max(1, b - t)
        cx, cy = (l + r) // 2, (t + b) // 2
        reach = int(max(w * 0.62, h * 2.2, P(90)))
        added = []

        def box(rx, ry):
            return Rect(cx - int(rx), cy - int(ry), cx + int(rx), cy + int(ry))

        glow = BitmapDrawable(res, self._glow())
        glow.setTint(jint(color))
        glow.setBounds(box(h * 0.5, h * 0.5))
        over.add(glow)
        added.append((over, glow))
        self._bounds(glow, box(h * 0.5, h * 0.5), box(reach * 0.9, reach * 0.62), 700, 0, DecelerateInterpolator(F(1.4)))
        self._alpha(glow, 150, 0, 700, 0)

        radius = float(min(h / 2.0, P(20)))
        grow = reach * 0.5
        for i in range(self.RINGS):
            ring = A.GradientDrawable()
            ring.setColor(jint(0))
            ring.setStroke(jint(max(1, P(1.8 - 0.4 * i))), jint(color))
            ring.setCornerRadius(F(radius))
            ring.setBounds(Rect(l, t, r, b))
            ring.setAlpha(jint(0))
            over.add(ring)
            added.append((over, ring))
            delay = i * self.STAGGER
            m = int(grow * (1.0 - 0.18 * i))
            self._bounds(ring, Rect(l, t, r, b), Rect(l - m, t - m, r + m, b + m), self.RING_MS, delay,
                         DecelerateInterpolator(F(1.2)))
            self._float(ring, "cornerRadius", radius, radius + m, self.RING_MS, delay)
            self._alpha(ring, 170 - 40 * i, 0, self.RING_MS, delay)

        sweep = BitmapDrawable(res, self._sweep())
        sw = int(max(h * 1.6, w * 0.35))
        r0 = Rect(-sw, 0, 0, h)
        r1 = Rect(w, 0, w + sw, h)
        sweep.setBounds(r0)
        card_over = card.getOverlay()
        card_over.add(sweep)
        added.append((card_over, sweep))
        self._bounds(sweep, r0, r1, 620, 60, AccelerateDecelerateInterpolator())

        if swoosh is not None:
            try:
                swoosh.animate().cancel()
                swoosh.setScaleX(F(1.18))
                swoosh.setAlpha(F(0.35))
                swoosh.animate().scaleX(F(1.0)).alpha(F(1.0)).setDuration(jlong(900)) \
                    .setInterpolator(DecelerateInterpolator(F(1.5))).start()
            except Exception:
                _dexc("WaveBurst.swoosh")

        def cleanup():
            for ov, d in added:
                try:
                    ov.remove(d)
                except Exception:
                    _dexc("WaveBurst.cleanup")
        ui(cleanup, self.RING_MS + self.STAGGER * self.RINGS + 120)

    @_t("WaveBurst.spring")
    def spring(self, card):
        if card is None:
            return
        try:
            from android.view.animation import OvershootInterpolator
            card.animate().cancel()
            card.setScaleX(F(0.94))
            card.setScaleY(F(0.94))
            card.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(420)) \
                .setInterpolator(OvershootInterpolator(F(2.6))).start()
        except Exception:
            _dexc("WaveBurst.spring")

    @_t("WaveBurst.shake")
    def shake(self, card):
        """No My Wave plugin: a short 'no' shake before the explanation."""
        if card is None:
            return
        try:
            from android.view.animation import CycleInterpolator
            card.animate().cancel()
            card.setTranslationX(F(0.0))
            card.animate().translationX(F(P(6))).setDuration(jlong(360)) \
                .setInterpolator(CycleInterpolator(F(2.0))).start()
        except Exception:
            _dexc("WaveBurst.shake")


class StreakView:
    """My Wave's streak in place of the wave card while the wave plays: an emblem that gains waves with the tier,
    the tier name, a big count and a bar to the next tier. Tall cards get two lines, short ones a single row.
    Every change is a one-shot native animation (count slides in, bar fills, +1 floats up, a level-up sends
    the WaveBurst rings); nothing loops, so an idle streak costs nothing."""

    @_t("StreakView.__init__")
    def __init__(self, ctrl, compact, radius):
        self.c = ctrl
        self.compact = compact
        self.n = None
        self.tier = None
        self.best = 0
        self.progress = 0.0
        self.pal_key = None
        self.inverted = False
        self.abyss = False
        self.deep = None
        self.deep_anims = []
        self.running = False
        self.visible = False
        ctx = ctrl.ctx
        box = A.FrameLayout(ctx)
        self.bg = A.GradientDrawable()
        self.bg.setOrientation(A.GradientDrawable.Orientation.LEFT_RIGHT)
        self.bg.setCornerRadius(F(radius))
        box.setBackground(self.bg)
        box.setClipToOutline(True)
        box.setClipChildren(False)
        self.box = box
        e = P(20 if compact else 38)
        self.emblem_bg = round_bg(0, oval=True)
        self.emblem = A.ImageView(ctx)
        self.emblem.setScaleType(A.ImageView.ScaleType.CENTER)
        self.emblem.setBackground(self.emblem_bg)
        self.emblem_px = P(14 if compact else 24)
        row = A.LinearLayout(ctx)
        row.setOrientation(A.LinearLayout.HORIZONTAL)
        row.setGravity(16)
        pad = P(8 if compact else 12)
        row.setPadding(pad, 0, pad, 0)
        row.addView(self.emblem, A.LinearLayout.LayoutParams(e, e))
        col = A.LinearLayout(ctx)
        col.setOrientation(A.LinearLayout.VERTICAL)
        col.setGravity(16)
        lp = A.LinearLayout.LayoutParams(0, -1, F(1.0))
        lp.leftMargin = P(8 if compact else 12)
        row.addView(col, lp)
        self.name = ctrl._new_text(11 if compact else 12, 700)
        self.name.setLetterSpacing(F(0.06))
        self.num = ctrl._new_text(13 if compact else 22, 800)
        self.sub = ctrl._new_text(11 if compact else 12, 500)
        self.bar_bg = round_bg(0, radius=P(2))
        self.bar_fill = round_bg(0, radius=P(2))
        bar = A.FrameLayout(ctx)
        bar.setBackground(self.bar_bg)
        self.fill = A.View(ctx)
        self.fill.setBackground(self.bar_fill)
        self.fill.setPivotX(F(0.0))
        self.fill.setScaleX(F(0.0))
        bar.addView(self.fill, flp(-1, -1))
        self.bar = bar
        if compact:
            line = A.LinearLayout(ctx)
            line.setOrientation(A.LinearLayout.HORIZONTAL)
            line.setGravity(16)
            line.addView(self.name, A.LinearLayout.LayoutParams(-2, -2))
            nlp = A.LinearLayout.LayoutParams(-2, -2)
            nlp.leftMargin = P(6)
            line.addView(self.num, nlp)
            blp = A.LinearLayout.LayoutParams(0, P(3), F(1.0))
            blp.leftMargin = P(8)
            line.addView(bar, blp)
            col.addView(line, A.LinearLayout.LayoutParams(-1, -2))
        else:
            top = A.LinearLayout(ctx)
            top.setOrientation(A.LinearLayout.HORIZONTAL)
            top.setGravity(80)
            top.addView(self.num, A.LinearLayout.LayoutParams(-2, -2))
            nlp = A.LinearLayout.LayoutParams(-2, -2)
            nlp.leftMargin = P(6)
            nlp.bottomMargin = P(2)
            top.addView(self.name, nlp)
            slp = A.LinearLayout.LayoutParams(0, -2, F(1.0))
            slp.leftMargin = P(8)
            slp.bottomMargin = P(2)
            self.sub.setGravity(21)
            top.addView(self.sub, slp)
            col.addView(top, A.LinearLayout.LayoutParams(-1, -2))
            blp = A.LinearLayout.LayoutParams(-1, P(4))
            blp.topMargin = P(6)
            col.addView(bar, blp)
        box.addView(row, flp(-1, -1))
        self.plus = ctrl._new_text(13, 800, gravity=17)
        self.plus.setText("+1")
        self.plus.setAlpha(F(0.0))
        box.addView(self.plus, flp(P(40), P(20), 17))
        for key, tv, spec in (("streak_name", self.name, (11 if compact else 12, 700)),
                              ("streak_num", self.num, (13 if compact else 22, 800)),
                              ("streak_sub", self.sub, (11 if compact else 12, 500)),
                              ("streak_plus", self.plus, (13, 800))):
            ctrl.txt[key] = tv
            ctrl.txt_spec[key] = spec

    # ---- data from My Wave
    FALLBACK_TIERS = ((0, "Штиль", "Calm"), (7, "Рябь", "Ripple"), (30, "Прибой", "Surf"), (50, "Волна", "Wave"),
                      (100, "Шторм", "Storm"), (200, "Цунами", "Tsunami"))

    def _module(self, wave):
        """My Wave's module. It renames itself (__name__ is its display name), so type(wave).__module__ does
        not lead to sys.modules; the plugin keeps the module it found the instance in."""
        import sys as _sys
        mod = getattr(self.c.p, "mywave_mod", None)
        if mod is not None and hasattr(mod, "STREAK_TIERS"):
            return mod
        for cand in (_sys.modules.get("my_wave"), _sys.modules.get(type(wave).__module__)):
            if cand is not None and hasattr(cand, "STREAK_TIERS"):
                return cand
        for cand in list(_sys.modules.values()):
            if getattr(cand, "__id__", None) == "my_wave" and hasattr(cand, "STREAK_TIERS"):
                return cand
        return None

    def read(self, wave):
        """(n, best, tier, tier name, (next name, left) or None, progress 0..1) or None."""
        try:
            n, best = wave.profile.streak()
            n, best = int(n), int(best)
        except Exception:
            log_exc("streak read")
            return None
        mod = self._module(wave)
        tiers = getattr(mod, "STREAK_TIERS", None) if mod is not None else None
        if tiers:
            lows = [int(row[0]) for row in tiers]

            def tname(i):
                try:
                    return str(mod.tier_name(i))
                except Exception:
                    return str(tiers[i][1])
        else:
            lows = [row[0] for row in self.FALLBACK_TIERS]

            def tname(i):
                return self.FALLBACK_TIERS[i][1 if is_ru() else 2]
        tier = max(i for i, low in enumerate(lows) if n >= low)
        if tier + 1 < len(lows):
            low, high = lows[tier], lows[tier + 1]
            return n, best, tier, tname(tier), (tname(tier + 1), high - n), (n - low) / float(max(1, high - low))
        return n, best, tier, tname(tier), None, 1.0

    # ---- look
    @_t("StreakView.colors")
    def colors(self, pal, force=False):
        if self.abyss:
            if self.pal_key != "abyss" or force:
                self.pal_key = "abyss"
                self._abyss_colors()
            return
        if pal is None:
            return
        inv = self.inverted
        acc = pal.get("accent", WHITE)
        key = (acc, pal.get("text"), inv)
        if key == self.pal_key and not force:
            return
        self.pal_key = key
        if inv:
            ink, ink2 = pal.get("on_accent", BLACK), with_alpha(pal.get("on_accent", BLACK), 0.7)
            self.bg.setColors(jarray(jint)([acc, mix(acc, WHITE, 0.25)]))
            self.emblem_bg.setColor(jint(with_alpha(ink, 0.12)))
            self.emblem.setColorFilter(color_filter(ink))
            self.bar_bg.setColor(jint(with_alpha(ink, 0.18)))
            self.bar_fill.setColor(jint(ink))
        else:
            ink, ink2 = pal.get("text", WHITE), pal.get("text2", with_alpha(WHITE, 0.6))
            self.bg.setColors(jarray(jint)([with_alpha(acc, 0.22), with_alpha(acc, 0.07)]))
            self.emblem_bg.setColor(jint(with_alpha(acc, 0.22)))
            self.emblem.setColorFilter(color_filter(acc))
            self.bar_bg.setColor(jint(with_alpha(ink, 0.14)))
            self.bar_fill.setColor(jint(acc))
        self.bg.setStroke(0, jint(0))
        self.emblem_bg.setStroke(0, jint(0))
        self.num.setShadowLayer(F(0), F(0), F(0), jint(0))
        self.name.setLetterSpacing(F(0.06))
        self.num.setTextColor(jint(ink))
        self.name.setTextColor(jint(acc if not inv else ink))
        self.sub.setTextColor(jint(ink2))
        self.plus.setTextColor(jint(acc if not inv else ink))

    def _emblem(self, tier):
        icon = "wave1" if tier < 2 else ("wave2" if tier < 4 else "wave3")
        self.emblem.setImageBitmap(icon_bitmap(icon, self.emblem_px))

    def _texts(self, d):
        n, best, tier, name, nxt, _ = d
        self.num.setText(str(n))
        self.name.setText(name.upper() if not self.compact else name)
        if not self.compact:
            if nxt is not None:
                self.sub.setText(T("streak_next").format(name=nxt[0], left=nxt[1]))
            else:
                self.sub.setText(T("streak_best") % max(best, n))

    # ---- Tsunami: the abyss
    ABYSS_BG = (0xFF010308, 0xFF020A12, 0xFF03131C)
    INK = 0xFF4E9CCB          # the abyss ink: a slightly dark sky blue (named INK for history only)
    INK_HI = 0xFF7DBDE3       # the count: the same blue, a step lighter
    DEEP_TEXT = 0xFF56778C
    BUBBLE = 0xFF9ED4F2
    WAVE_LAYERS = ((0x4A0E5866, 0.62, 14000), (0x3A178694, 0.44, 9500), (0x2A6FD0D4, 0.28, 6500))

    def _abyss_colors(self):
        ink, hi = sgn(self.INK), sgn(self.INK_HI)
        self.bg.setColors(jarray(jint)([sgn(c) for c in self.ABYSS_BG]))
        self.bg.setStroke(max(1, P(1)), jint(with_alpha(ink, 0.55)))
        self.emblem_bg.setColor(jint(with_alpha(ink, 0.10)))
        self.emblem_bg.setStroke(max(1, P(1.2)), jint(with_alpha(ink, 0.8)))
        self.emblem.setColorFilter(color_filter(ink))
        self.bar_bg.setColor(jint(with_alpha(WHITE, 0.07)))
        self.bar_fill.setColor(jint(ink))
        self.num.setTextColor(jint(hi))
        self.num.setShadowLayer(F(P(6)), F(0), F(0), jint(with_alpha(ink, 0.55)))
        self.name.setTextColor(jint(ink))
        self.name.setLetterSpacing(F(0.32 if not self.compact else 0.18))
        self.sub.setTextColor(jint(sgn(self.DEEP_TEXT)))
        self.plus.setTextColor(jint(hi))

    @_t("StreakView.set_abyss")
    def set_abyss(self, on):
        if on == self.abyss:
            return
        self.abyss = on
        if on:
            if self.deep is None:
                try:
                    self._build_deep()
                except Exception:
                    log_exc("abyss build")
                    self.deep = None
            if self.deep is not None:
                self.deep.setVisibility(VISIBLE)
        else:
            self.stop_deep()
            if self.deep is not None:
                self.deep.setVisibility(GONE)
        self.pal_key = None
        try:
            # nothing left to fill at the top tier: the bar goes, the count and name sit in the middle
            self.bar.setVisibility(GONE if on else VISIBLE)
        except Exception:
            _dexc("StreakView.set_abyss.bar")
        self._sync_running()

    def _build_deep(self):
        """Layers behind the text, drawn once: faint far stars and three bands of slow waves. Each wave band is
        a bitmap two periods wider than the plate, slid by exactly one period in a loop, so it never seams."""
        ctx = self.c.ctx
        deep = A.FrameLayout(ctx)
        deep.setClipChildren(True)
        sw, sh = P(420), P(60)
        stars = A.Bitmap.createBitmap(sw, sh, A.Bitmap.Config.ARGB_8888)
        cv = A.Canvas(stars)
        paint = A.Paint(1)
        import random as _r
        rnd = _r.Random(214)
        for i in range(34):
            x, y = rnd.random() * sw, rnd.random() * sh * 0.6
            r = P(0.35 + rnd.random() * 0.55)
            a = 0.18 + rnd.random() * 0.45
            paint.setColor(jint(with_alpha(sgn(self.BUBBLE) if i % 5 else WHITE, a * 0.8)))
            cv.drawCircle(F(x), F(y), F(max(0.6, r)), paint)
        sv = A.ImageView(ctx)
        sv.setScaleType(A.ImageView.ScaleType.CENTER)
        sv.setImageBitmap(stars)
        deep.addView(sv, flp(-1, -1))
        self.stars = sv
        band_h = P(13) if self.compact else P(30)
        self.waves = []
        for idx, (col, frac, ms) in enumerate(self.WAVE_LAYERS):
            period = P(150 - idx * 30)
            n = int((P(440) + period) / period) + 2
            bw, bh = period * n, band_h
            bmp = A.Bitmap.createBitmap(bw, bh, A.Bitmap.Config.ARGB_8888)
            c2 = A.Canvas(bmp)
            path = A.Path()
            amp = bh * (0.16 - 0.03 * idx)
            top = bh * (1.0 - frac - 0.05 * idx) + amp
            path.moveTo(F(0), F(bh))
            steps = n * 24
            for j in range(steps + 1):
                x = bw * j / float(steps)
                y = top + amp * math.sin(x / period * 2.0 * math.pi + idx * 1.7)
                path.lineTo(F(x), F(y))
            path.lineTo(F(bw), F(bh))
            path.close()
            p2 = A.Paint(1)
            p2.setColor(jint(sgn(col)))
            c2.drawPath(path, p2)
            iv = A.ImageView(ctx)
            iv.setScaleType(A.ImageView.ScaleType.FIT_XY)
            iv.setImageBitmap(bmp)
            deep.addView(iv, flp(bw, bh, 83))
            self.waves.append((iv, period, ms if idx % 2 == 0 else int(ms * 1.1), -1 if idx % 2 else 1))
        self.box.addView(deep, 0, flp(-1, -1))
        self.deep = deep

    def _sync_running(self):
        want = self.abyss and self.visible and self.deep is not None
        if want and not self.running:
            self.start_deep()
        elif not want and self.running:
            self.stop_deep()

    def set_visible(self, on):
        self.visible = bool(on)
        self._sync_running()

    @_t("StreakView.start_deep")
    def start_deep(self):
        """Native, linear, endless: the bands slide, the stars breathe. Runs only while the plate is on screen."""
        try:
            from android.animation import ObjectAnimator, ValueAnimator
            from android.view.animation import LinearInterpolator, AccelerateDecelerateInterpolator
            self.stop_deep()
            for iv, period, ms, direction in self.waves:
                a0, a1 = (0.0, -float(period)) if direction > 0 else (-float(period), 0.0)
                an = ObjectAnimator.ofFloat(iv, "translationX", jarray(jfloat)([a0, a1]))
                an.setDuration(jlong(ms))
                an.setRepeatCount(ValueAnimator.INFINITE)
                an.setInterpolator(LinearInterpolator())
                an.start()
                self.deep_anims.append(an)
            tw = ObjectAnimator.ofFloat(self.stars, "alpha", jarray(jfloat)([1.0, 0.45]))
            tw.setDuration(jlong(3200))
            tw.setRepeatCount(ValueAnimator.INFINITE)
            tw.setRepeatMode(ValueAnimator.REVERSE)
            tw.setInterpolator(AccelerateDecelerateInterpolator())
            tw.start()
            self.deep_anims.append(tw)
            self.running = True
        except Exception:
            log_exc("abyss start")

    @_t("StreakView.stop_deep")
    def stop_deep(self):
        anims, self.deep_anims = self.deep_anims, []
        for an in anims:
            try:
                an.cancel()
            except Exception:
                _dexc("StreakView.stop_deep")
        self.running = False

    # ---- updates
    @_t("StreakView.update")
    def update(self, wave, entering=False):
        d = self.read(wave)
        if d is None:
            return
        n, best, tier, name, nxt, progress = d
        if not entering and n == self.n and tier == self.tier:
            return
        prev_n, prev_tier = self.n, self.tier
        self.n, self.tier, self.best, self.progress = n, tier, best, progress
        abyss = nxt is None
        inv = tier >= 4 and not abyss
        if inv != self.inverted or abyss != self.abyss:
            self.inverted = inv
            self.set_abyss(abyss)
            self.colors(self.c.pal, force=True)
        self._emblem(tier)
        self._texts(d)
        if entering or prev_n is None:
            self.enter()
        elif prev_tier is not None and tier > prev_tier:
            self.level_up()
        elif n > prev_n:
            self.grow()
        elif n < prev_n:
            self.lost()

    def _bar_to(self, p, ms, delay=0):
        self.fill.animate().cancel()
        self.fill.animate().scaleX(F(max(0.0, min(1.0, p)))).setStartDelay(jlong(delay)).setDuration(jlong(ms)) \
            .setInterpolator(self._decel(1.5)).start()

    @staticmethod
    def _decel(f):
        from android.view.animation import DecelerateInterpolator
        return DecelerateInterpolator(F(f))

    @staticmethod
    def _over(f):
        from android.view.animation import OvershootInterpolator
        return OvershootInterpolator(F(f))

    @_t("StreakView.enter")
    def enter(self):
        """The card has just left: the streak rises into its place, the emblem pops, the bar fills."""
        try:
            b = self.box
            b.setTranslationY(F(P(10)))
            b.setScaleX(F(0.94))
            b.setScaleY(F(0.94))
            b.animate().translationY(F(0)).scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(420)) \
                .setInterpolator(self._over(1.6)).start()
            e = self.emblem
            e.setScaleX(F(0.3))
            e.setScaleY(F(0.3))
            e.setRotation(F(-40))
            e.animate().scaleX(F(1.0)).scaleY(F(1.0)).rotation(F(0)).setStartDelay(jlong(120)).setDuration(jlong(460)) \
                .setInterpolator(self._over(2.4)).start()
            self.num.setAlpha(F(0.0))
            self.num.setTranslationY(F(P(8)))
            self.num.animate().alpha(F(1.0)).translationY(F(0)).setStartDelay(jlong(180)).setDuration(jlong(320)).start()
            self.fill.setScaleX(F(0.0))
            self._bar_to(self.progress, 700, 260)
        except Exception:
            log_exc("streak enter")

    @_t("StreakView.bubbles")
    def bubbles(self, count=None):
        """Tsunami +1: bubbles rise from the deep and fade near the surface. Drawables in the plate's overlay,
        moved by native ObjectAnimators and removed afterwards; nothing runs in Python per frame."""
        try:
            import random as _r
            from android.animation import ObjectAnimator, RectEvaluator
            from android.graphics import Rect
            from android.view.animation import AccelerateInterpolator
            box = self.box
            w, h = int(box.getWidth()), int(box.getHeight())
            if w <= 0 or h <= 0:
                return
            over = box.getOverlay()
            col = sgn(self.BUBBLE)
            if count is None:
                count = 8 if self.compact else 14
            added = []
            longest = 0
            for i in range(count):
                r = P(1.4 + _r.random() * (2.0 if self.compact else 3.4))
                x = int(w * (0.08 + 0.88 * _r.random()))
                sway = P(4 + _r.random() * 7) * (1 if i % 2 else -1)
                ms = int(650 + _r.random() * 500)
                delay = int(_r.random() * 260)
                b = A.GradientDrawable()
                b.setShape(1)
                b.setColor(jint(with_alpha(col, 0.16)))
                b.setStroke(max(1, P(0.9)), jint(with_alpha(col, 0.9)))

                def rect(cx, cy, rr):
                    rr = int(rr)
                    return Rect(int(cx) - rr, int(cy) - rr, int(cx) + rr, int(cy) + rr)
                # zigzag up, growing a little as the pressure drops
                keys = [rect(x, h + r, r),
                        rect(x + sway, h * 0.68, r * 1.1),
                        rect(x - sway * 0.7, h * 0.36, r * 1.22),
                        rect(x + sway * 0.4, -r * 1.4, r * 1.35)]
                b.setBounds(keys[0])
                b.setAlpha(jint(0))
                over.add(b)
                added.append(b)
                mv = ObjectAnimator.ofObject(b, "bounds", RectEvaluator(), keys[0], keys[1], keys[2], keys[3])
                mv.setDuration(jlong(ms))
                mv.setStartDelay(jlong(delay))
                mv.setInterpolator(AccelerateInterpolator(F(1.1)))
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
                        _dexc("StreakView.bubbles.cleanup")
            ui(cleanup, longest + 100)
        except Exception:
            log_exc("streak bubbles")

    @_t("StreakView.grow")
    def grow(self):
        """One more track in a row: the count rolls up, +1 floats away, the bar moves on."""
        if self.abyss:
            self.bubbles()
        try:
            self.num.animate().cancel()
            self.num.setTranslationY(F(P(10)))
            self.num.setAlpha(F(0.0))
            self.num.animate().translationY(F(0)).alpha(F(1.0)).setDuration(jlong(300)).setInterpolator(self._decel(1.5)).start()
            p = self.plus
            p.animate().cancel()
            p.setAlpha(F(1.0))
            p.setTranslationY(F(0))
            p.animate().alpha(F(0.0)).translationY(F(-P(22))).setDuration(jlong(800)).setInterpolator(self._decel(1.2)).start()
            e = self.emblem
            e.setScaleX(F(1.25))
            e.setScaleY(F(1.25))
            e.animate().scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(380)).setInterpolator(self._over(3.0)).start()
            self._bar_to(self.progress, 450)
        except Exception:
            log_exc("streak grow")

    @_t("StreakView.level_up")
    def level_up(self):
        """A new tier: the bar runs full, the rings of the wave burst spread, the new emblem spins in."""
        try:
            self.fill.animate().cancel()
            self.fill.animate().scaleX(F(1.0)).setDuration(jlong(260)).start()
            acc = (self.c.pal or {}).get("accent", WHITE)
            self.c.wave_burst().play(self.box, acc)
            e = self.emblem
            e.setRotation(F(-180))
            e.setScaleX(F(0.4))
            e.setScaleY(F(0.4))
            e.animate().rotation(F(0)).scaleX(F(1.0)).scaleY(F(1.0)).setDuration(jlong(620)).setInterpolator(self._over(2.0)).start()
            self.name.setAlpha(F(0.0))
            self.name.animate().alpha(F(1.0)).setStartDelay(jlong(200)).setDuration(jlong(400)).start()

            def refill():
                try:
                    self.fill.setScaleX(F(0.0))
                    self._bar_to(self.progress, 500)
                except Exception:
                    _dexc("StreakView.refill")
            ui(refill, 320)
        except Exception:
            log_exc("streak level up")

    @_t("StreakView.lost")
    def lost(self):
        """The streak broke: a short shake and the bar drains."""
        try:
            from android.view.animation import CycleInterpolator
            self.num.animate().cancel()
            self.num.setTranslationX(F(0))
            self.num.animate().translationX(F(P(4))).setDuration(jlong(380)).setInterpolator(CycleInterpolator(F(2.5))).start()
            self._bar_to(self.progress, 600)
        except Exception:
            log_exc("streak lost")

    @_t("StreakView.leave")
    def leave(self):
        self.set_visible(False)
        try:
            self.box.animate().cancel()
            self.box.animate().alpha(F(0.0)).scaleX(F(0.94)).scaleY(F(0.94)).setDuration(jlong(200)).start()
        except Exception:
            _dexc("StreakView.leave")

    def reset_look(self):
        """Undoes leave() so the next show starts from a clean view."""
        try:
            b = self.box
            b.animate().cancel()
            b.setAlpha(F(1.0))
            b.setScaleX(F(1.0))
            b.setScaleY(F(1.0))
        except Exception:
            _dexc("StreakView.reset_look")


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
    'StreakView',
    'WaveBurst',
    'Btn',
    'LineSeek',
    'ScWave',
]
