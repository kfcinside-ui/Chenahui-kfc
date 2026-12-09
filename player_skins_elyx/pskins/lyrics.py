"""Player Skins: lyrics."""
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
from .tempo import *  # noqa


# ---------------------------------------------------------------- live lyrics (Spotify)

LINE_TIME_FIELDS = ("time", "startTime", "start", "timeMs", "startMs", "begin", "timestamp", "position", "offset")
DOTS_GAP_MS = 3000
DOTS_TEXT = "• • •"
LIVE_BG_SIDE = 8


def lyric_index(starts, pos):
    """Index of the line playing at pos (ms): the last one that has started, -1 before the first."""
    return bisect.bisect_right(starts, pos) - 1


def search_starts(index_at, n, dur_ms):
    """Line start times recovered from the player's own indexAt(ms), for lyrics whose time field is unknown.
    Galloping from the previous start keeps it to roughly fifteen calls a line."""
    limit = int(dur_ms) + 600000 if dur_ms and dur_ms > 0 else 3600000
    starts = []
    lo = 0
    for i in range(n):
        if index_at(limit) < i:
            starts.extend([limit] * (n - i))
            break
        step = 512
        hi = lo + step
        while hi < limit and index_at(hi) < i:
            lo = hi + 1
            step *= 2
            hi = min(limit, lo + step)
        a, b = lo, hi
        while a < b:
            m = (a + b) // 2
            if index_at(m) >= i:
                b = m
            else:
                a = m + 1
        starts.append(a)
        lo = a
    return starts


def starts_agree(index_at, starts):
    """Checks candidate start times against indexAt on a few lines: the line must begin right there."""
    n = len(starts)
    if n == 0 or any(starts[i] > starts[i + 1] for i in range(n - 1)):
        return False
    probes = [i for i in range(n - 1) if starts[i] < starts[i + 1]]
    if not probes:
        return False
    for i in (probes[0], probes[len(probes) // 2], probes[-1]):
        idx = index_at(starts[i] + 1)
        if idx < 0 or idx >= n or starts[idx] != starts[i]:
            return False
        if starts[i] > 2 and index_at(starts[i] - 2) >= i and (i == 0 or starts[i - 1] < starts[i] - 2):
            return False
    return True


def plan_lines(texts, starts, dur_ms):
    """Per line: kind (text / dots / gap), shown text, start, and the end used for the word fill.
    Singing usually stops before the next line starts, so the fill runs for about 0.6 s a word at most."""
    n = len(texts)
    out = []
    if starts is not None and n and starts[0] >= DOTS_GAP_MS and (texts[0] or "").strip():
        out.append({"kind": "dots", "text": DOTS_TEXT, "start": 0, "end": starts[0] - 400})
    for i in range(n):
        text = (texts[i] or "").strip()
        start = starts[i] if starts is not None else 0
        nxt = None
        if starts is not None:
            for j in range(i + 1, n):
                if starts[j] > start:
                    nxt = starts[j]
                    break
            if nxt is None:
                nxt = max(start + 5000, int(dur_ms or 0))
        if not text:
            same = i > 0 and starts is not None and starts[i - 1] == start
            if starts is not None and not same and nxt - start >= DOTS_GAP_MS:
                out.append({"kind": "dots", "text": DOTS_TEXT, "start": start, "end": max(start + 1, nxt - 400)})
            else:
                out.append({"kind": "gap", "text": "", "start": start, "end": start + 1})
            continue
        end = start + 1
        if starts is not None:
            est = max(1500, syllables(text) * 320)
            span = nxt - start
            end = start + int(min(span * 0.92, est)) if span > 0 else start + est
        out.append({"kind": "text", "text": text, "start": start, "end": max(start + 1, end)})
    return out


VOWELS = frozenset("aeiouyAEIOUYаеёиоуыэюяАЕЁИОУЫЭЮЯіїєІЇЄáéíóúàèìòùäöüâêîôûÁÉÍÓÚÀÈÌÒÙÄÖÜÂÊÎÔÛ")


def syllables(text):
    """Rough syllable count: vowel groups; scripts without such vowels count each character."""
    n = 0
    prev = False
    for ch in text:
        v = ch in VOWELS
        if v and not prev:
            n += 1
        prev = v
    if n == 0:
        n = sum(1 for ch in text if ch.isalnum())
    return max(1, n)


def sweep_weights(text):
    """Cumulative fill weights shaped like singing: vowels are held, consonants pass quickly,
    a word start adds a short beat, punctuation almost nothing, spaces nothing."""
    cum = [0.0]
    prev_space = True
    for ch in text:
        if ch.isspace():
            w = 0.0
        elif ch in VOWELS:
            w = 1.6
        elif ch.isalnum():
            w = 0.55
        else:
            w = 0.2
        if w > 0 and prev_space:
            w += 0.6
        prev_space = ch.isspace()
        cum.append(cum[-1] + w)
    return cum


def sweep_at(cum, p):
    """(characters fully lit, how far the next one is lit 0..1) for line progress p."""
    total = cum[-1]
    if total <= 0 or p <= 0:
        return 0, 0.0
    if p >= 1:
        return len(cum) - 1, 0.0
    target = p * total
    k = bisect.bisect_right(cum, target) - 1
    k = max(0, min(k, len(cum) - 2))
    w = cum[k + 1] - cum[k]
    frac = (target - cum[k]) / w if w > 0 else 0.0
    return k, max(0.0, min(1.0, frac))


def corner_pixels(tones, side):
    """A soft four-colour square, the background while no cover is loaded yet."""
    out = []
    for y in range(side):
        ty = y / float(side - 1)
        for x in range(side):
            tx = x / float(side - 1)
            top = mix(tones[0], tones[1], tx)
            bottom = mix(tones[2], tones[3], tx)
            out.append(mix(top, bottom, ty))
    return out


class LiveLyrics:
    """Spotify: an animated full-screen lyrics view in the spirit of Spicy Lyrics, shown over the stock one.

    The text comes from the player's own lyrics view, which is synced by line. Words are lit by spreading the
    line's time over its letters, so the fill is approximate. Inactive lines are dimmed, smaller and blurred
    (Android 12+), the list glides to the current line, a tap on a line seeks there, and a blurred copy of the
    cover slowly turns behind the text. Own code: nothing is taken from the Spicy Lyrics project.

    Built to stay cheap: the background is one tiny bitmap stretched over the screen and turned by a native
    animator; the lit part of a line is a pair of reused spans on one Spannable (no setText, no relayout);
    only lines near the current one are restyled; the Python tick runs often only while a line is filling."""

    TEXT_SP = 24
    DIM = 0.42
    PAUSE_AFTER_TOUCH = 3.0
    WINDOW = 8
    ALPHAS = (1.0, 0.82, 0.66, 0.5, 0.4)
    ANCHOR = 0.34
    SHARP_DP = 44
    BLUR_STEP_DP = 40
    BLUR_LEVELS = 5
    BLUR_DP = 1.7
    FADE_DP = 64
    SHAKE_BPM = 130.0
    SHAKE_STRENGTH = 7.0
    SHAKE_DOUBLED_MID = 0.85
    SWAY_X_DP, SWAY_Y_DP, SWAY_DEG = 1.8, 1.4, 0.25
    SWAY_BEATS = (9.1, 7.15, 11.7)
    KICK_DP = 2.4
    KICK_SIDE_DP = 0.8
    KICK_MS = 260
    KICK_EASE = 1.3

    @_t("LiveLyrics.__init__")
    def __init__(self, ctrl):
        self.c = ctrl
        self.lines = []
        self.starts = []
        self.src = None
        self.synced = False
        self.active = -2
        self.vis = 0.0
        self.lyrics_mode = False
        self.ticking = False
        self.handler = None
        self.runner = None
        self.clock = None
        self.speed = 1.0
        self.orig_at = 0.0
        self.free = False
        self.user_until = 0.0
        self.scroll_anim = None
        self.scroll_pending = False
        self.bg_anims = []
        self.color_key = None
        self.cover_bmp = None
        self.made = 0
        self.sig = None
        self.copy_spans = False
        self.pad_h = -1
        self.hid = None
        self.on_cache = (0.0, True)
        self.sync_at = 0.0
        self.trans_key = None
        self.fields = {}
        self.dim = with_alpha(WHITE, self.DIM)
        self.lit_span = None
        self.edge_spans = []
        self.painted = None
        self.blur_fx = {}
        self.near = set()
        self.blur_rough = False
        self.rough_at = 0.0
        self.motion_cache = (0.0, True)
        self.tempo_key = None
        self.tempo_at = 0.0
        self.tempo_jobs = set()
        self.grid = None
        self.shake = False
        self.sway = []
        self.sway_bpm = None
        self.sway_paused = False
        self.sway_at = 0.0
        self.last_beat = None
        self.kick_side = 1
        try:
            from android.os import Build
            self.blur_ok = int(Build.VERSION.SDK_INT) >= 31
        except Exception:
            _dexc("LiveLyrics.__init__:L2273")
            self.blur_ok = False
        self.build_views()

    # ---- views
    @_t("LiveLyrics.build_views")
    def build_views(self):
        from android.widget import ScrollView, TextView
        c = self.c
        ctx = c.ctx
        dm = ctx.getResources().getDisplayMetrics()
        w, h = int(dm.widthPixels), int(dm.heightPixels)
        diag = int(math.sqrt(w * w + h * h) * 1.06) + 2
        bg = A.FrameLayout(ctx)
        bg.setBackgroundColor(jint(rgb(0x121212)))
        art = A.ImageView(ctx)
        art.setScaleType(A.ImageView.ScaleType.FIT_XY)
        bg.addView(art, flp(diag, diag, 17))
        c.add_view(bg, flp(-1, -1), index=1)
        c.el["live_bg"] = bg
        c.alphas["live_bg"] = 0.0
        self.bg, self.art = bg, art
        sv = ScrollView(ctx)
        sv.setVerticalScrollBarEnabled(False)
        sv.setOverScrollMode(2)
        try:
            sv.setNestedScrollingEnabled(False)
        except Exception:
            pass
        box = A.LinearLayout(ctx)
        box.setOrientation(1)
        sv.addView(box, flp(-1, -2))
        sv.setOnTouchListener(touch_listener(self.on_touch))
        try:
            from android.view import ViewOutlineProvider
            sv.setOutlineProvider(ViewOutlineProvider.BOUNDS)
            sv.setClipToOutline(True)
        except Exception:
            log_exc("live clip")
        try:
            sv.setVerticalFadingEdgeEnabled(True)
            sv.setFadingEdgeLength(int(P(self.FADE_DP)))
        except Exception:
            log_exc("live fade")
        c.add_view(sv, flp(-1, -1))
        c.el["live"] = sv
        c.alphas["live"] = 0.0
        self.sv, self.box = sv, box
        self.spannable = TextView.BufferType.SPANNABLE
        self.click = on_click_view(self.on_line_click)
        self.lit_span = A.ForegroundColorSpan(jint(WHITE))
        self.edge_spans = [A.ForegroundColorSpan(jint(mix(self.dim, WHITE, (q + 0.5) / 4.0))) for q in range(4)]
        if self.blur_ok:
            try:
                from android.graphics import RenderEffect, Shader
                for lvl in range(1, self.BLUR_LEVELS + 1):
                    r = F(P(self.BLUR_DP * lvl))
                    self.blur_fx[lvl] = RenderEffect.createBlurEffect(r, r, Shader.TileMode.DECAL)
            except Exception:
                self.blur_ok = False
                log_exc("live blur")

    @_t("LiveLyrics.enabled")
    def enabled(self):
        ts, on = self.on_cache
        now = time.time()
        if now - ts > 1.0:
            on = bool(self.c.p.get_setting("spicy_lyrics", True))
            self.on_cache = (now, on)
        return on

    @_t("LiveLyrics.shown")
    def shown(self):
        return self.vis > 0.0 and bool(self.lines)

    # ---- mode / visibility
    @_t("LiveLyrics.transitions")
    def transitions(self, f):
        c = self.c
        mode = c.mode()
        if mode == 1:
            self.lyrics_mode = True
        elif mode == 2:
            self.lyrics_mode = False
        on = self.enabled() and self.lyrics_mode and c.active
        vis = smooth(f) if on else 0.0
        key = (round(vis, 3), bool(self.lines), int(self.sv.getHeight()))
        if key != self.trans_key:
            self.trans_key = key
            self.vis = vis
            if vis > 0.0:
                self.sync(force=not self.lines)
            has = bool(self.lines)
            c.set_alpha("live_bg", vis)
            c.set_alpha("live", vis if has else 0.0)
            c.set_alpha("bg", 0.0 if vis >= 0.999 else 1.0)
            if vis > 0.0:
                self.layout_parts()
                self.start_bg()
            else:
                self.stop_bg()
                self.stop_motion()
        self.keep_original(self.vis > 0.0 and bool(self.lines))
        if self.vis > 0.0:
            self.kick()

    @_t("LiveLyrics.keep_original")
    def keep_original(self, hide):
        """Hides the stock lyrics while ours are shown and gives it back exactly as it was."""
        lv = self.c.o["lyricsView"]
        try:
            if hide:
                if self.hid is None:
                    self.hid = (int(lv.getVisibility()), float(lv.getAlpha()))
                if float(lv.getAlpha()) != 0.0:
                    lv.setAlpha(F(0.0))
                if int(lv.getVisibility()) == VISIBLE:
                    lv.setVisibility(INVISIBLE)
            elif self.hid is not None:
                vis, alpha = self.hid
                self.hid = None
                lv.setVisibility(vis)
                lv.setAlpha(F(alpha))
        except Exception:
            log_exc("live original")

    @_t("LiveLyrics.active_changed")
    def active_changed(self, active):
        if not active:
            self.stop_motion()
            self.stop_tick()
            self.vis = 0.0
            self.trans_key = None
            self.stop_bg()
            self.keep_original(False)
            self.c.set_alpha("bg", 1.0)

    @_t("LiveLyrics.release")
    def release(self):
        self.stop_motion()
        self.stop_tick()
        self.vis = 0.0
        self.stop_bg()
        self.cancel_scroll()
        self.keep_original(False)
        self.c.set_alpha("bg", 1.0)

    @_t("LiveLyrics.layout_parts", True)
    def layout_parts(self):
        h = int(self.sv.getHeight())
        if h > 0 and h != self.pad_h:
            self.pad_h = h
            self.box.setPadding(0, int(h * self.ANCHOR), 0, int(h * (0.94 - self.ANCHOR)))
            self.scroll_pending = True
        self.recolor()

    # ---- background: one tiny blurred bitmap, stretched and slowly turned
    @_t("LiveLyrics.set_cover")
    def set_cover(self, bmp):
        """Blurred, darker, a bit more saturated copy of the cover, made natively: a few downscales with
        filtering average the colours, one upscale smooths them, a colour matrix darkens. No Python pixel loops."""
        try:
            from android.graphics import Canvas, ColorMatrix, ColorMatrixColorFilter, Paint
            B = A.Bitmap
            if int(bmp.getWidth()) <= 0 or int(bmp.getHeight()) <= 0:
                return
            small = bmp
            for side in (128, 32, 8):
                small = B.createScaledBitmap(small, side, side, True)
            soft = B.createScaledBitmap(small, 64, 64, True)
            out = B.createBitmap(64, 64, B.Config.ARGB_8888)
            cm = ColorMatrix()
            cm.setSaturation(F(1.3))
            dim = ColorMatrix()
            dim.setScale(F(0.55), F(0.55), F(0.55), F(1.0))
            cm.postConcat(dim)
            paint = Paint()
            paint.setFilterBitmap(True)
            paint.setColorFilter(ColorMatrixColorFilter(cm))
            Canvas(out).drawBitmap(soft, F(0), F(0), paint)
            self.cover_bmp = out
            self.color_key = None
            if self.vis > 0.0:
                self.recolor()
        except Exception:
            log_exc("live cover")

    @_t("LiveLyrics.recolor")
    def recolor(self):
        st = self.c.stats()
        dom = st["dom"] if st else rgb(0x535353)
        key = (dom, self.cover_bmp is not None)
        if key == self.color_key:
            return
        self.color_key = key
        n = LIVE_BG_SIDE
        art = self.cover_bmp
        if art is None:
            avg = st.get("avg", dom) if st else dom
            h, s, v = hsv_of(dom)
            s = max(s, 0.45) if st and not st.get("neutral") else s * 0.35
            tones = [with_lum(from_hsv(h, s, v), 0.09), with_lum(from_hsv(h + 0.07, s, v), 0.05),
                     with_lum(avg, 0.04), with_lum(from_hsv(h - 0.07, s, v), 0.11)]
            px = corner_pixels(tones, n)
        try:
            if art is None:
                tiny = A.Bitmap.createBitmap(jarray(jint)(px), n, n, A.Bitmap.Config.ARGB_8888)
                art = A.Bitmap.createScaledBitmap(tiny, 64, 64, True)
            self.art.setImageBitmap(art)
            self.bg.setBackground(None)
        except Exception:
            log_exc("live recolor")

    @_t("LiveLyrics.start_bg")
    def start_bg(self):
        if self.bg_anims:
            return
        try:
            from android.animation import ObjectAnimator, PropertyValuesHolder, ValueAnimator
            from android.view.animation import LinearInterpolator, AccelerateDecelerateInterpolator
            turn = ObjectAnimator.ofFloat(self.art, "rotation", jarray(jfloat)([0.0, 360.0]))
            turn.setDuration(jlong(80000))
            turn.setRepeatCount(ValueAnimator.INFINITE)
            turn.setInterpolator(LinearInterpolator())
            holders = [PropertyValuesHolder.ofFloat("scaleX", jarray(jfloat)([1.0, 1.18])),
                       PropertyValuesHolder.ofFloat("scaleY", jarray(jfloat)([1.0, 1.18]))]
            breathe = ObjectAnimator.ofPropertyValuesHolder(self.art, jarray(PropertyValuesHolder)(holders))
            breathe.setDuration(jlong(17000))
            breathe.setRepeatCount(ValueAnimator.INFINITE)
            breathe.setRepeatMode(ValueAnimator.REVERSE)
            breathe.setInterpolator(AccelerateDecelerateInterpolator())
            turn.start()
            breathe.start()
            self.bg_anims = [turn, breathe]
        except Exception:
            log_exc("live bg anim")

    @_t("LiveLyrics.stop_bg")
    def stop_bg(self):
        for an in self.bg_anims:
            try:
                an.cancel()
            except Exception:
                _dexc("LiveLyrics.stop_bg:L2497")
                pass
        self.bg_anims = []

    # ---- lyrics data
    @_t("LiveLyrics.reset")
    def reset(self):
        self.src = None
        self.color_key = None
        self.clear()

    @_t("LiveLyrics.clear")
    def clear(self):
        self.lines = []
        self.starts = []
        self.active = -2
        self.painted = None
        self.near = set()
        self.blur_rough = False
        self.made = 0
        self.sig = None
        self.trans_key = None
        self.cancel_scroll()
        try:
            self.box.removeAllViews()
            self.sv.setScrollY(0)
        except Exception:
            log_exc("live clear")

    @_t("LiveLyrics.lv_field")
    def lv_field(self, lv, name):
        """Private field of the stock lyrics view through a cached Field (no lookup every time)."""
        f = self.fields.get(name)
        if f is False:
            return get_private_field(lv, name)
        try:
            if f is None:
                k = lv.getClass()
                while k is not None and f is None:
                    try:
                        f = k.getDeclaredField(name)
                        f.setAccessible(True)
                    except Exception:
                        _dexc("LiveLyrics.lv_field:L2539")
                        f = None
                        k = k.getSuperclass()
                self.fields[name] = f if f is not None else False
                if f is None:
                    return get_private_field(lv, name)
            return f.get(lv)
        except Exception:
            _dexc("LiveLyrics.lv_field:L2547")
            self.fields[name] = False
            return get_private_field(lv, name)

    @_t("LiveLyrics.sync")
    def sync(self, force=False):
        """Picks up lyrics the stock view loaded. Checked twice a second, not every frame."""
        now = time.time()
        if not force and now < self.sync_at:
            return bool(self.lines)
        self.sync_at = now + 0.5
        lv = self.c.o["lyricsView"]
        state = as_int(self.lv_field(lv, "state"), 0)
        lyr = self.lv_field(lv, "lyrics") if state == 3 else None
        if lyr is None:
            if self.lines:
                self.clear()
            self.src = None
            return False
        if self.src is not None and lyr.equals(self.src):
            return bool(self.lines)
        sig = self.signature(lyr)
        self.src = lyr
        if self.lines and sig == self.sig:
            return True
        self.build(lyr)
        self.sig = sig
        return bool(self.lines)

    @_t("LiveLyrics.signature")
    def signature(self, lyr):
        try:
            jl = lyr.lines
            n = int(jl.size())
            if n <= 0:
                return (0,)
            return (n, as_bool(lyr.synced), str(jl.get(0).text), str(jl.get(n - 1).text))
        except Exception:
            _dexc("LiveLyrics.signature:L2585")
            return None

    @_t("LiveLyrics.build")
    def build(self, lyr):
        self.clear()
        jl = lyr.lines
        n = int(jl.size())
        if n <= 0:
            return
        items = [jl.get(i) for i in range(n)]
        texts = [str(it.text) if it.text is not None else "" for it in items]
        synced = as_bool(lyr.synced)
        mo = playing()
        dur_ms = int(float(mo.getDuration()) * 1000.0) if mo is not None else 0
        starts = None
        if synced:
            def index_at(ms):
                return as_int(lyr.indexAt(jlong(int(ms))), -1)
            starts = self.field_starts(items, index_at)
            if starts is None:
                starts = search_starts(index_at, n, dur_ms)
        self.synced = starts is not None
        plan = plan_lines(texts, starts, dur_ms)
        for ln in plan:
            ln["view"] = None
            ln["cum"] = sweep_weights(ln["text"])
            ln["mark"] = None
            ln["drawn"] = (0, -1)
            ln["style"] = None
            ln["span"] = None
        self.lines = plan
        self.starts = [ln["start"] for ln in plan]
        self.active = -2
        self.made = 0
        self.scroll_pending = True
        self.trans_key = None
        self.make_views(20)
        log("live lyrics: %d lines, synced=%s" % (n, self.synced))

    @_t("LiveLyrics.make_views")
    def make_views(self, count):
        """Creates the next few line views. Spread over frames, so a new track does not freeze the player."""
        c = self.c
        face = c.font(700)
        far = self.ALPHAS[-1] if self.synced else 1.0
        color = jint(self.dim if self.synced else with_alpha(WHITE, 0.9))
        lp_w, lp_h = -1, -2
        pad = P(24)
        end = min(len(self.lines), self.made + count)
        for i in range(self.made, end):
            ln = self.lines[i]
            tv = A.TextView(c.ctx)
            tv.setTextSize(SP, F(self.TEXT_SP))
            tv.setTypeface(face)
            tv.setIncludeFontPadding(False)
            tv.setPadding(pad, P(10), pad, P(10))
            tv.setTextColor(color)
            tv.setText(ln["text"], self.spannable)
            tv.setPivotX(F(pad))
            if ln["kind"] == "gap":
                tv.setVisibility(GONE)
            elif self.synced:
                tv.setTag(A.Integer(i))
                tv.setOnClickListener(self.click)
                tv.setAlpha(F(far))
                tv.setScaleX(F(0.94))
                tv.setScaleY(F(0.94))
            self.box.addView(tv, A.LinearLayout.LayoutParams(lp_w, lp_h))
            ln["view"] = tv
            ln["style"] = (len(self.ALPHAS) - 1, False) if self.synced else None
        self.made = end
        if self.synced and self.active >= -1:
            self.restyle()

    @_t("LiveLyrics.field_starts")
    def field_starts(self, items, index_at):
        first = items[0]
        for name in LINE_TIME_FIELDS:
            try:
                v = getattr(first, name)
                if callable(v):
                    v = v()
                int(v)
            except Exception:
                _dexc("LiveLyrics.field_starts:L2670")
                continue
            try:
                vals = []
                for it in items:
                    v = getattr(it, name)
                    vals.append(int(v() if callable(v) else v))
            except Exception:
                _dexc("LiveLyrics.field_starts:L2678")
                continue
            for k in (1, 1000):
                cand = [x * k for x in vals]
                if starts_agree(index_at, cand):
                    return cand
        return None

    # ---- frame
    @_t("LiveLyrics.kick")
    def kick(self):
        """Starts the ticker: one Handler and one Runnable for the whole lyrics mode, nothing new per frame."""
        if self.ticking:
            return
        self.ticking = True
        if self.handler is None:
            try:
                from android.os import Handler, Looper
                self.handler = Handler(Looper.getMainLooper())
                self.runner = JRunnable(self.tick)
            except Exception:
                log_exc("live ticker")
                self.handler = None
        self.schedule(16)

    @_t("LiveLyrics.schedule")
    def schedule(self, delay):
        try:
            if self.handler is not None:
                self.handler.postDelayed(self.runner, jlong(int(delay)))
            else:
                ui(self.tick, int(delay))
        except Exception:
            self.ticking = False
            log_exc("live schedule")

    @_t("LiveLyrics.stop_tick", True)
    def stop_tick(self):
        self.ticking = False
        if self.handler is not None:
            try:
                self.handler.removeCallbacks(self.runner)
            except Exception:
                _dexc("LiveLyrics.stop_tick:L2721")
                pass

    @_t("LiveLyrics.tick", True)
    def tick(self):
        c = self.c
        if not self.ticking:
            return
        if c.closed or not c.active or self.vis <= 0.0:
            self.ticking = False
            return
        delay = 250
        try:
            delay = self.frame()
        except Exception:
            log_exc("live frame")
        self.schedule(delay)

    @_t("LiveLyrics.position")
    def position(self):
        """(ms, paused). The player is asked at most every 0.4 s; in between the time runs on the monotonic
        clock at the playback speed. Small jitter of the player clock is smoothed, a seek is taken at once."""
        t = time.monotonic()
        clk = self.clock
        if clk is not None and t - clk[1] < 0.4:
            pos, t0, paused = clk
            return (pos if paused else pos + (t - t0) * 1000.0 * self.speed), paused
        mo = playing()
        if mo is None:
            self.clock = None
            return None, True
        try:
            mc = MediaController.getInstance()
            paused = as_bool(mc.isMessagePaused())
            try:
                self.speed = max(0.25, min(4.0, float(mc.getPlaybackSpeed(True))))
            except Exception:
                _dexc("LiveLyrics.position:L2758")
                self.speed = 1.0
        except Exception:
            _dexc("LiveLyrics.position:L2761")
            paused = False
        pos = float(position_ms(mo))
        try:
            dur_ms = float(mo.getDuration()) * 1000.0
            if dur_ms > 0.0 and pos > dur_ms:
                pos = dur_ms
        except Exception:
            pass
        if clk is not None and not paused and not clk[2]:
            pred = clk[0] + (t - clk[1]) * 1000.0 * self.speed
            if abs(pos - pred) < 120:
                pos = pred + (pos - pred) * 0.25
            elif clk[0] <= pos < pred and (pred - pos) < 600:
                pos = max(pos, clk[0])
        self.clock = (pos, t, paused)
        return pos, paused

    @_t("LiveLyrics.next_wake")
    def next_wake(self, ln, pos):
        """Milliseconds until the fill of the line visibly moves (the next quarter of a character)."""
        cum = ln["cum"]
        total = cum[-1]
        span = float(max(1, ln["end"] - ln["start"]))
        if total <= 0:
            return 120
        k, frac = sweep_at(cum, (pos - ln["start"]) / span)
        n = len(cum) - 1
        while k < n and cum[k + 1] - cum[k] <= 0:
            k += 1
            frac = 0.0
        if k >= n:
            return 120
        w = cum[k + 1] - cum[k]
        target = cum[k] + w * min(1.0, (int(frac * 4) + 1) / 4.0)
        at = ln["start"] + span * target / total
        return max(16, min(120, (at - pos) / max(0.25, self.speed) + 2))

    @_t("LiveLyrics.frame", True)
    def frame(self):
        """One update; returns how long to sleep: ~30 fps only while a line is being filled."""
        had = bool(self.lines)
        has = self.sync()
        if has != had:
            self.trans_key = None
            self.c.set_alpha("live", self.vis if has else 0.0)
            self.keep_original(has)
        now = time.time()
        if now >= self.orig_at:
            self.orig_at = now + 0.5
            self.keep_original(has)
        if not has:
            return 250
        building = self.made < len(self.lines)
        if building:
            self.make_views(12)
        if self.free and time.time() > self.user_until:
            self.free = False
            self.restyle()
            self.scroll_pending = True
        if not self.synced:
            if not self.motion_enabled():
                self.stop_motion()
                return 250
            pos, paused = self.position()
            return self.motion(pos, paused, 250 if paused and not building else (16 if building else 250))
        pos, paused = self.position()
        if pos is None:
            return 250
        idx = lyric_index(self.starts, pos)
        if idx != self.active:
            self.active = idx
            if self.painted is not None:
                self.unpaint(self.painted)
            self.restyle()
            self.scroll_pending = True
        if self.blur_rough and not self.free and time.time() >= self.rough_at:
            self.rough_at = time.time() + 0.2
            self.restyle()
        if self.scroll_pending and not self.free and self.scroll_to_active():
            self.scroll_pending = False
        nxt = self.starts[idx + 1] if idx + 1 < len(self.starts) else None
        wait = 250 if nxt is None else max(16, min(250, (nxt - pos) / max(0.25, self.speed) + 2))
        if building:
            wait = 16
        if 0 <= idx < len(self.lines):
            ln = self.lines[idx]
            if ln["kind"] != "gap" and ln["view"] is not None:
                p = (pos - ln["start"]) / float(max(1, ln["end"] - ln["start"]))
                self.paint(ln, p)
                if p < 1.0 and not paused:
                    wait = min(wait, self.next_wake(ln, pos))
        wait = 250 if paused and not building else wait
        if self.motion_enabled():
            wait = self.motion(pos, paused, wait)
        else:
            self.stop_motion()
        return wait

    # ---- motion: a handheld sway at the tempo, and a light kick on every beat of fast tracks
    @_t("LiveLyrics.motion_enabled")
    def motion_enabled(self):
        ts, on = self.motion_cache
        now = time.time()
        if now - ts > 1.0:
            on = bool(self.c.p.get_setting("lyrics_motion", True))
            self.motion_cache = (now, on)
        return on

    @_t("LiveLyrics.motion", True)
    def motion(self, pos, paused, wait):
        """Runs from the frame; returns the sleep, shortened so the next beat is not missed."""
        now = time.time()
        if now >= self.tempo_at:
            self.tempo_at = now + 1.0
            self.check_track()
        if pos is None:
            return wait
        if not self.sway and now >= self.sway_at:
            self.start_sway(self.grid.bpm if self.grid else None)
        if paused != self.sway_paused:
            self.sway_paused = paused
            for an in self.sway:
                try:
                    if paused:
                        an.pause()
                    else:
                        an.resume()
                except Exception:
                    _dexc("LiveLyrics.motion:pause")
        g = self.grid
        if not g or not self.shake or paused:
            return wait
        t = pos / 1000.0
        nb = g.next_beat(t - 0.06)
        if nb <= t + 0.008:
            if nb != self.last_beat:
                self.last_beat = nb
                if not self.free:
                    self.kick_beat()
            nb = g.next_beat(t + 0.009)
        return max(8, min(wait, (nb - t) * 1000.0 / max(0.25, self.speed) + 1))

    @_t("LiveLyrics.kick_beat", True)
    def kick_beat(self):
        box = self.box
        try:
            from android.view.animation import DecelerateInterpolator
            self.kick_side = -self.kick_side
            box.animate().cancel()
            box.setTranslationY(F(P(self.KICK_DP)))
            box.setTranslationX(F(P(self.KICK_SIDE_DP) * self.kick_side))
            box.animate().translationY(F(0)).translationX(F(0)).setDuration(jlong(self.KICK_MS)) \
                .setInterpolator(DecelerateInterpolator(F(self.KICK_EASE))).start()
        except Exception:
            log_exc("live kick")

    @_t("LiveLyrics.start_sway")
    def start_sway(self, bpm):
        """Three slow native animators on the list (sideways, up-down, a hair of turn) with periods that do
        not line up, so it drifts like a camera in hand. Periods follow the tempo; nothing runs in Python."""
        self.cancel_sway(False)
        try:
            from android.animation import ObjectAnimator, ValueAnimator
            from android.view.animation import AccelerateDecelerateInterpolator
            beat = 60.0 / max(70.0, min(150.0, float(bpm or 100.0)))
            sv = self.sv
            parts = (("translationX", float(P(self.SWAY_X_DP))), ("translationY", float(P(self.SWAY_Y_DP))),
                     ("rotation", self.SWAY_DEG))
            anims = []
            for (prop, amp), beats in zip(parts, self.SWAY_BEATS):
                ms = int(beat * beats * 1000)
                an = ObjectAnimator.ofFloat(sv, prop, jarray(jfloat)([-amp, amp]))
                an.setDuration(jlong(ms))
                an.setRepeatCount(ValueAnimator.INFINITE)
                an.setRepeatMode(ValueAnimator.REVERSE)
                an.setInterpolator(AccelerateDecelerateInterpolator())
                an.start()
                an.setCurrentPlayTime(jlong(ms // 2))
                anims.append(an)
            self.sway = anims
            self.sway_bpm = bpm
            self.sway_paused = False
        except Exception:
            self.sway_at = time.time() + 5.0
            log_exc("live sway")

    @_t("LiveLyrics.cancel_sway")
    def cancel_sway(self, settle=True):
        for an in self.sway:
            try:
                an.cancel()
            except Exception:
                _dexc("LiveLyrics.cancel_sway")
        self.sway = []
        self.sway_bpm = None
        if settle:
            try:
                self.sv.animate().translationX(F(0)).translationY(F(0)).rotation(F(0)).setDuration(jlong(450)).start()
            except Exception:
                _dexc("LiveLyrics.cancel_sway:settle")

    @_t("LiveLyrics.stop_motion")
    def stop_motion(self):
        if self.sway:
            self.cancel_sway(True)
        self.last_beat = None

    @_t("LiveLyrics.check_track")
    def check_track(self):
        """Finds the tempo of the track that plays: from the saved ones, else decoded in the background
        once the file is fully on the device."""
        mo = playing()
        if mo is None:
            return
        try:
            key = "%s|%s|%d" % (str(mo.getMusicAuthor() or ""), str(mo.getMusicTitle() or ""), int(float(mo.getDuration())))
        except Exception:
            return
        if key != self.tempo_key:
            self.tempo_key = key
            self.grid = None
            self.shake = False
            self.last_beat = None
            store = getattr(self.c.p, "tempos", None)
            res = store.data.get(key) if store is not None else None
            if res and res.get("v") != TEMPO_V:
                res = None
            if res:
                self.set_grid(res)
            elif self.sway:
                self.cancel_sway(True)
                self.sway_at = time.time() + 0.5
        if self.grid is not None or key in self.tempo_jobs:
            return
        try:
            f = find_class(PLAYER_ACTIONS).getLocalFile(mo)
            if f is None or not bool(f.exists()) or int(f.length()) <= 0:
                return
            size = int(mo.getSize())
            if size > 0 and int(f.length()) < size:
                return
            path = str(f.getAbsolutePath())
        except Exception:
            _dexc("LiveLyrics.check_track:path")
            return
        self.tempo_jobs.add(key)
        _DThread(target=self.tempo_job, args=(key, path), name="PlayerSkins-tempo", daemon=True).start()

    @_t("LiveLyrics.tempo_job")
    def tempo_job(self, key, path):
        res = None
        try:
            res = track_tempo(path)
        except Exception:
            log_exc("tempo")
        store = getattr(self.c.p, "tempos", None)
        if store is not None:
            store.data[key] = res or {"bpm": 0, "v": TEMPO_V}
            if len(store.data) > 400:
                for old in list(store.data.keys())[:80]:
                    store.data.pop(old, None)
            store.save()

        def apply():
            if self.tempo_key == key:
                self.set_grid(res or {"bpm": 0})
        ui(apply)

    @_t("LiveLyrics.set_grid")
    def set_grid(self, res):
        try:
            grid = BeatGrid(res) if res and float(res.get("bpm", 0)) > 0 and res.get("anchors") else None
        except Exception:
            log_exc("beat grid")
            grid = None
        self.grid = grid if grid is not None else False
        if grid is None:
            return
        self.shake = (grid.bpm >= self.SHAKE_BPM and grid.strength >= self.SHAKE_STRENGTH
                      and (not grid.doubled or grid.mid >= self.SHAKE_DOUBLED_MID))
        log("tempo %.1f bpm, strength %.1f%s -> %s" % (grid.bpm, grid.strength, " (doubled)" if grid.doubled else "",
                                                     "beat kicks" if self.shake else "sway only"))
        if self.sway:
            self.cancel_sway(True)
            self.sway_at = time.time() + 0.5

    @_t("LiveLyrics.paint", True)
    def paint(self, ln, p):
        k, frac = sweep_at(ln["cum"], p)
        q = int(frac * 4) if frac > 0 else -1
        mark = (k, q)
        if mark == ln["mark"]:
            return
        ln["mark"] = mark
        if self.painted is not None and self.painted is not ln:
            self.unpaint(self.painted)
        self.painted = ln
        n = len(ln["text"])
        if not self.copy_spans:
            try:
                self.paint_spans(ln, k, q, n)
                return
            except Exception:
                self.copy_spans = True
                log_exc("live spans")
        edge = q if k < n else -1
        s = A.SpannableString(ln["text"])
        if k > 0:
            s.setSpan(self.lit_span, 0, min(k, n), 33)
        if edge >= 0:
            s.setSpan(self.edge_spans[edge], k, k + 1, 33)
        ln["view"].setText(s)
        ln["drawn"] = (k, edge)

    @_t("LiveLyrics.paint_spans", True)
    def paint_spans(self, ln, k, q, n):
        """Moves two reused spans on the line's own Spannable: no setText, no new layout."""
        sp = ln["span"]
        if sp is None:
            tv = ln["view"]
            tv.setText(ln["text"], self.spannable)
            sp = tv.getText()
            try:
                from java import cast
                from android.text import Spannable
                sp = cast(Spannable, sp)
            except Exception:
                _dexc("LiveLyrics.paint_spans:L2881")
                pass
            ln["span"] = sp
        pk, pq = ln["drawn"]
        if k != pk:
            if k > 0:
                sp.setSpan(self.lit_span, 0, min(k, n), 33)
            elif pk > 0:
                sp.removeSpan(self.lit_span)
        edge = q if k < n else -1
        if edge != pq and pq >= 0:
            sp.removeSpan(self.edge_spans[pq])
        if edge >= 0 and (edge != pq or k != pk):
            sp.setSpan(self.edge_spans[edge], k, k + 1, 33)
        ln["drawn"] = (k, edge)

    @_t("LiveLyrics.unpaint", True)
    def unpaint(self, ln):
        if ln["mark"] is None:
            return
        ln["mark"] = None
        sp = ln["span"]
        pk, pq = ln["drawn"]
        try:
            if self.copy_spans or sp is None:
                if ln["view"] is not None and (pk > 0 or pq >= 0):
                    ln["view"].setText(ln["text"])
                    ln["span"] = None
            else:
                if pk > 0:
                    sp.removeSpan(self.lit_span)
                if pq >= 0:
                    sp.removeSpan(self.edge_spans[pq])
        except Exception:
            log_exc("live unpaint")
        ln["drawn"] = (0, -1)
        if self.painted is ln:
            self.painted = None

    @_t("LiveLyrics.restyle")
    def restyle(self):
        """Styles the lines around the current one; the rest keep the far style they were built with."""
        idx = self.active
        n = len(self.lines)
        if idx < 0:
            lo, hi = 0, min(n, self.WINDOW + 1)
        else:
            lo, hi = max(0, idx - self.WINDOW - 1), min(n, idx + self.WINDOW + 2)
        last = len(self.ALPHAS) - 1
        levels = self.blur_levels(lo, hi, idx)
        near = set()
        for i in range(lo, hi):
            ln = self.lines[i]
            if ln["kind"] == "gap" or ln["view"] is None:
                continue
            d = min(abs(i - idx), last) if idx >= 0 else last
            if d < last:
                near.add(i)
            style = (d, self.free, levels.get(i, self.BLUR_LEVELS))
            if style == ln["style"]:
                continue
            ln["style"] = style
            self.style_line(ln, d, self.free, style[2])
        for i in self.near - near:
            if lo <= i < hi or i >= n or self.lines[i]["view"] is None:
                continue
            ln = self.lines[i]
            ln["style"] = (last, self.free, self.BLUR_LEVELS)
            self.style_line(ln, last, self.free, self.BLUR_LEVELS)
        self.near = near

    @_t("LiveLyrics.blur_levels")
    def blur_levels(self, lo, hi, idx):
        """Blur by distance on screen from the current line: a sharp band around it, then stronger and
        stronger towards the edges. Measured in pixels, so long wrapped lines count for what they take."""
        self.blur_rough = False
        if not self.blur_ok:
            return {}
        a = idx if 0 <= idx < len(self.lines) else 0
        k = a
        while k > 0 and self.lines[k]["kind"] == "gap":
            k -= 1
        if self.lines[k]["kind"] == "gap":
            k = a
            while k < len(self.lines) - 1 and self.lines[k]["kind"] == "gap":
                k += 1
        a = k
        sharp, step = float(P(self.SHARP_DP)), float(P(self.BLUR_STEP_DP))
        guess = float(P(self.TEXT_SP + 30))
        box = {}
        for i in set(range(lo, hi)) | {a}:
            tv = self.lines[i]["view"]
            try:
                if tv is not None and bool(tv.isLaidOut()):
                    top = int(tv.getTop())
                    box[i] = (top, top + int(tv.getHeight()))
            except Exception:
                _dexc("LiveLyrics.blur_levels")
        out = {}
        for i in range(lo, hi):
            ln = self.lines[i]
            if ln["kind"] == "gap" or ln["view"] is None:
                continue
            if i == a:
                out[i] = 0
                continue
            if i in box and a in box:
                (t0, b0), (t1, b1) = box[a], box[i]
                gap = float(t1 - b0) if t1 >= b0 else float(t0 - b1)
            else:
                self.blur_rough = True
                gap = (abs(i - a) - 1) * guess
            if gap < sharp:
                out[i] = 0
            else:
                out[i] = min(self.BLUR_LEVELS, 1 + int((gap - sharp) / step))
        return out

    @_t("LiveLyrics.style_line")
    def style_line(self, ln, d, free, lvl):
        """Scale and alpha animate natively. Blur takes one of a few prepared effects, so a line change only
        swaps the effect on the lines whose level changed."""
        tv = ln["view"]
        sc = 1.0 if d == 0 else 0.94
        tv.animate().scaleX(F(sc)).scaleY(F(sc)).alpha(F(self.ALPHAS[d])).setDuration(jlong(380)).start()
        if self.blur_ok:
            want = 0 if free else int(lvl)
            if ln.get("blur", 0) != want:
                ln["blur"] = want
                try:
                    tv.setRenderEffect(self.blur_fx.get(want) if want > 0 else None)
                except Exception:
                    self.blur_ok = False
                    log_exc("live blur")

    # ---- scrolling and touches
    @_t("LiveLyrics.cancel_scroll")
    def cancel_scroll(self):
        an = self.scroll_anim
        self.scroll_anim = None
        if an is not None:
            try:
                an.cancel()
            except Exception:
                _dexc("LiveLyrics.cancel_scroll:L2977")
                pass

    @_t("LiveLyrics.scroll_to_active")
    def scroll_to_active(self):
        """Glides to the current line. False while that line is not laid out yet (try again next frame)."""
        idx = self.active
        if idx < 0:
            target = 0
        elif idx < len(self.lines) and self.lines[idx]["kind"] != "gap":
            view = self.lines[idx]["view"]
            if view is None or int(view.getHeight()) <= 0 or int(self.sv.getHeight()) <= 0:
                return False
            target = int(view.getTop()) - int(int(self.sv.getHeight()) * self.ANCHOR)
        else:
            return True
        max_scroll = max(0, int(self.box.getHeight()) - int(self.sv.getHeight()))
        target = max(0, min(target, max_scroll))
        cur = int(self.sv.getScrollY())
        if abs(cur - target) < 2:
            return True
        if self.scroll_anim is not None and getattr(self, "scroll_target", None) == target:
            try:
                if bool(self.scroll_anim.isRunning()):
                    return True
            except Exception:
                pass
        self.cancel_scroll()
        self.scroll_target = target
        try:
            from android.animation import ObjectAnimator
            from android.view.animation import DecelerateInterpolator
            an = ObjectAnimator.ofInt(self.sv, "scrollY", jarray(jint)([cur, target]))
            an.setDuration(jlong(600))
            an.setInterpolator(DecelerateInterpolator(F(1.8)))
            an.start()
            self.scroll_anim = an
        except Exception:
            log_exc("live scroll")
            self.sv.scrollTo(0, target)
        return True

    @_t("LiveLyrics.on_touch", True)
    def on_touch(self, view, event):
        action = int(event.getActionMasked())
        if action == 0 or (action == 2 and self.user_until != float("inf")):
            self.cancel_scroll()
            self.user_until = float("inf")
            if not self.free:
                self.free = True
                self.restyle()
        elif action in (1, 3):
            self.user_until = time.time() + self.PAUSE_AFTER_TOUCH
            self.kick()
        return False

    @_t("LiveLyrics.on_line_click")
    def on_line_click(self, view):
        try:
            tag = view.getTag()
            self.seek_line(tag if isinstance(tag, int) else int(tag.intValue()))
        except Exception:
            log_exc("live tap")

    @_t("LiveLyrics.seek_line")
    def seek_line(self, i):
        if not self.synced or not (0 <= i < len(self.lines)):
            return
        mo = playing()
        if mo is None:
            return
        dur = float(mo.getDuration()) * 1000.0
        if dur <= 0:
            return
        self.c.seek_to(clamp01((self.lines[i]["start"] + 30) / dur))
        self.user_until = 0.0
        self.free = False
        self.active = -2
        self.clock = None
        self.scroll_pending = True
        self.kick()


SPOTIFY_VIBE_FORM = "pill"


__all__ = [
    'LINE_TIME_FIELDS',
    'DOTS_GAP_MS',
    'DOTS_TEXT',
    'LIVE_BG_SIDE',
    'lyric_index',
    'search_starts',
    'starts_agree',
    'plan_lines',
    'VOWELS',
    'syllables',
    'sweep_weights',
    'sweep_at',
    'corner_pixels',
    'LiveLyrics',
    'SPOTIFY_VIBE_FORM',
]
