"""Player Skins: skins."""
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


class SpotifySkin(Skin):
    key = "spotify"
    FONT = "spotify"
    TITLE = (19, 700)
    ARTIST = (15, 400)
    SOURCE = (12, 700)
    TIME = (11.5, 400)
    always_dark = True
    fade_main = ("lyric", "lcard", "dislike")
    like_icons = ("plus_circle", "icon", "check_circle", "accent", True)
    back_to_main = True

    @_t("SpotifySkin.__init__")
    def __init__(self, ctrl):
        super().__init__(ctrl)
        self.timer_slot = None
        self.canvas_on = False
        self.line = None
        self.lyrics_state = -1
        self.live = None
        self.vibe_form = None

    @_t("SpotifySkin.release")
    def release(self):
        if self.live is not None:
            self.live.release()

    @_t("SpotifySkin.active_changed")
    def active_changed(self, active):
        if self.live is not None:
            self.live.active_changed(active)

    @_t("SpotifySkin.palette")
    def palette(self, stats, dark):
        if stats is None:
            card = rgb(0x404040)
        elif stats["neutral"]:
            card = with_lum(stats["dom"], 0.045, max_s=0.12)
        else:
            card = with_lum(stats["dom"], 0.045)
        return {
            "background": rgb(0x121212), "bg_top": mix(card, rgb(0x121212), 0.3), "bg_bottom": rgb(0x121212),
            "card": card, "surface": rgb(0x282828), "status": with_alpha(BLACK, 0.2),
            "text": WHITE, "text2": with_alpha(WHITE, 0.7), "icon": WHITE,
            "accent": rgb(0x1ED760), "on_accent": BLACK,
            "fill": WHITE, "track": with_alpha(WHITE, 0.3), "thumb": WHITE,
            "play_bg": WHITE, "play_icon": BLACK,
            "placeholder": rgb(0x282828), "placeholder_icon": rgb(0x7F7F7F), "dark": True,
        }

    @_t("SpotifySkin.build")
    def build(self):
        c = self.c
        p = c.p
        if p.timer_enabled():
            self.timer_slot = "row"
        c.make_gradient_bg(status=True)
        c.make_scrims()
        c.make_thumb()
        c.text("caption", 11, 500, gravity=17, color="text", spacing=0.0)
        c.restyle("collapse", "chevron_down", 28.4, tint="icon")
        c.restyle("more", "more_v", 24.8, tint="icon")
        c.restyle("shuffle", "shuffle", 29, keep_bg=True, tint=None)
        if self.timer_slot == "repeat":
            c.hidden_extra.append("repeatButton")
        else:
            c.restyle("repeat", "repeat", 29, keep_bg=True, tint=None)
        c.add("prev", "prev", 39, 48, c.act_prev)
        c.add("play", "pause", 33, 64, c.act_play, bg="oval", tint="play_icon", bg_key="play_bg")
        c.add("next", "next", 39, 48, c.act_next)
        c.add("like", "plus_circle", 34.6, 44, c.act_like)
        c.add("dislike", "x", 38.4, 44, c.act_dislike)
        c.want("dislike", False)
        c.add("devices", "devices", 25.5, 40, c.act_cast)
        c.add("share", "share", 24, 40, c.act_share)
        c.add("queue", "queue", 21, 40, c.act_queue)
        if self.timer_slot is not None:
            c.add("timer", "timer", 28.4, 40, c.act_timer)
        c.text("lyric", 15, 700, color="text")
        c.make_lcard()
        c.make_seek(track_dp=3, fill_dp=3, thumb_dp=12)
        if c.vibe_enabled():
            self.vibe_form = SPOTIFY_VIBE_FORM
            if self.vibe_form == "pill":
                c.make_vibe_pill()
            else:
                c.make_vibe_spotify_card()
            self.fade_main = SpotifySkin.fade_main + ("vibe",)
        try:
            self.live = LiveLyrics(c)
        except Exception:
            self.live = None
            log_exc("live lyrics")

    @property
    def menu_items(self):
        return ("playlist", "speed", "order") if self.timer_slot == "repeat" else ("playlist", "speed")

    @_t("SpotifySkin.geometry")
    def geometry(self, e):
        cl, ct, W, cb, H = e["cl"], e["ct"], e["cw"], e["cb"], e["h"]
        mid = cl + W / 2.0
        g = {}
        hc = ct + P(33)
        g["collapse"] = C(cl + P(32), hc, P(40), P(40))
        g["more"] = C(cl + W - P(32), hc, P(40), P(40))
        g["caption"] = C(mid, ct + P(25), W - P(150), P(16))
        g["source"] = C(mid, ct + P(38.5), W - P(150), P(20))
        g["status"] = (0, 0, e["w"], ct)
        card_top = cb - P(32)
        g["lcard"] = (cl + P(16), card_top, W - P(32), H - card_top + P(24))
        row = cb - P(69)
        g["devices"] = C(cl + P(31), row, P(40), P(40))
        g["queue"] = C(cl + W - P(33), row, P(40), P(40))
        g["share"] = C(cl + W - P(83.3), row, P(40), P(40))
        tr = cb - P(142.2)
        outer = W / 2.0 - P(36.4)
        inner = outer * 0.5075
        g["shuffle"] = C(mid - outer, tr, P(40), P(40))
        right_slot = C(mid + outer, tr, P(40), P(40))
        if self.timer_slot == "repeat":
            g["timer"] = right_slot
        else:
            g["repeat"] = right_slot
            if self.timer_slot == "row":
                g["timer"] = C(cl + W - P(133.5), row, P(40), P(40))
        g["prev"] = C(mid - inner, tr, P(48), P(48))
        g["next"] = C(mid + inner, tr, P(48), P(48))
        g["play"] = C(mid, tr, P(64), P(64))
        sy = cb - P(214.9)
        g["seek"] = (cl + P(24), sy - P(16), W - P(48), P(32))
        ty = cb - P(197.5)
        g["time"] = (cl + P(24), ty - P(9), P(90), P(18))
        g["duration"] = (cl + W - P(24) - P(90), ty - P(9), P(90), P(18))
        rc = cb - P(258.6)
        g["like"] = C(cl + W - P(40), rc, P(44), P(44))
        g["dislike"] = C(cl + W - P(96), rc, P(44), P(44))
        right = cl + W - (P(124) if self.c.wants.get("dislike", False) else P(68))
        g["title"] = (cl + P(24), cb - P(267.8) - P(14), right - cl - P(24), P(28))
        g["artist"] = (cl + P(18), cb - P(248) - P(13), right - cl - P(12), P(26))
        g["thumb"] = (cl + P(24), rc - P(24), P(48), P(48))
        g["lyric"] = (cl + P(24), cb - P(332.7) - P(12), W - P(48), P(24))
        top = ct + P(99.3)
        bottom = cb - P(332.7) - P(93.1)
        if self.vibe_form == "card":
            vh = P(56)
            vy = cb - P(332.7) - P(12) - P(10) - vh
            g["vibe"] = (cl + P(24), vy, W - P(48), vh)
            bottom = min(bottom, vy - P(14))
        elif self.vibe_form == "pill":
            left = cl + P(31) + P(20) + P(10)
            right = (cl + W - P(133.5) if self.timer_slot == "row" else cl + W - P(83.3)) - P(20) - P(10)
            pw = max(P(96), right - left)  # the whole free stretch of the row, so the streak fits comfortably
            g["vibe"] = (left + (right - left - pw) / 2.0, row - P(16), pw, P(32))
        size = max(0, min(W - P(48), bottom - top))
        g["cover"] = (mid - size / 2.0, top + (bottom - top - size) / 2.0, size, P(7.5))
        side = max(H, e["w"])
        g["cover_full"] = (mid - side / 2.0, (H - side) / 2.0, side, 0)
        g["scrim_top"] = (0, 0, e["w"], ct + P(110))
        g["scrim_bottom"] = (0, int(H * 0.42), e["w"], H - int(H * 0.42))
        ry = ct + P(64)
        g["cover_c"] = (cl + P(24), ry, P(48), P(4))
        g["title_c"] = (cl + P(84), ry - P(4), W - P(84) - P(64), P(28))
        g["artist_c"] = (cl + P(78), ry + P(22), W - P(84) - P(64) + P(12), P(26))
        g["like_c"] = C(cl + W - P(40), ry + P(24), P(44), P(44))
        st, sb = ry + P(48) + P(18), sy - P(30)
        g["stage"] = (cl, st, W, max(P(64), sb - st))
        if self.live is not None:
            g["live_bg"] = (0, 0, e["w"], H)
            g["live"] = g["stage"]
        return g

    @_t("SpotifySkin.canvas")
    def canvas(self):
        return self.c.anim.get("canvas", 0.0)

    @_t("SpotifySkin.cover_rect")
    def cover_rect(self, g):
        return lerp_rect(g["cover"], g["cover_full"], smooth(self.canvas()))

    @_t("SpotifySkin.title_shift")
    def title_shift(self):
        return P(61) * smooth(self.canvas())

    @_t("SpotifySkin.moving")
    def moving(self, g):
        return {"like": (g["like"], g["like_c"])}

    @_t("SpotifySkin.colors")
    def colors(self, pal, pc):
        c = self.c
        if c.lcard_bg is not None:
            c.lcard_bg.setColor(jint(int(pc.buffer)))
        if self.vibe_form == "card" and c.vibe_bg is not None:
            c.vibe_bg.setColor(jint(mix(int(pc.buffer), WHITE, 0.08)))
        if self.vibe_form:
            c.refresh_vibe_text()

    @_t("SpotifySkin.dynamic")
    def dynamic(self):
        c = self.c
        wave = c.p.mywave()
        on = bool(wave is not None and getattr(wave, "active", False))
        if on != c.wants.get("dislike", False):
            c.want("dislike", on)
            c.L.requestLayout()
        timer = c.btn.get("timer")
        if timer is not None and c.pal is not None:
            timer.set_tint(c.pal["accent"] if c.p.timer.active() else c.pal["icon"])
        if self.vibe_form:
            c.set_vibe_locked(c.p.mywave() is None)

    @_t("SpotifySkin.track_changed")
    def track_changed(self, mo):
        c = self.c
        if self.live is not None:
            self.live.reset()
        self.canvas_on = False
        c.anim_set("canvas", 0.0)
        self.line = None
        c.want("lyric", False)
        c.want("thumb", True)
        thumb = c.el.get("thumb")
        if thumb is not None:
            thumb.setImageDrawable(None)
        try:
            caption = c.txt.get("caption")
            if caption is not None and mo is not None:
                caption.setText(T(c.source_kind(mo)))
        except Exception:
            log_exc("caption")
        if self.vibe_form:
            c.refresh_vibe_text(str(mo.getMusicTitle() or "") if mo is not None else "")
        if mo is not None and c.mode() != 1:
            try:
                call(c.sheet, SHEET, "loadLyrics", False)
            except Exception:
                log_exc("load lyrics")

    @_t("SpotifySkin.cover_loaded")
    def cover_loaded(self, mo, bmp):
        thumb = self.c.el.get("thumb")
        if thumb is not None and bmp is not None:
            thumb.setImageBitmap(cover_copy(bmp, 160))
        if self.live is not None and bmp is not None:
            self.live.set_cover(bmp)

    @_t("SpotifySkin.progress", True)
    def progress(self):
        c = self.c
        ready = c.motion_ready()
        if ready != self.canvas_on:
            self.canvas_on = ready
            c.animate("canvas", 1.0 if ready else 0.0, 450)
        if self.live is not None and self.live.shown():
            return
        lv = c.o["lyricsView"]
        state = as_int(get_private_field(lv, "state"), 0)
        if state != self.lyrics_state:
            self.lyrics_state = state
            if state in (1, 3, 4, 5, 6, 0):
                c.want("lcard", state in (1, 3))
        text = None
        if state == 3:
            lyr = get_private_field(lv, "lyrics")
            if lyr is not None and as_bool(lyr.synced):
                mo = playing()
                if mo is not None:
                    idx = as_int(lyr.indexAt(jlong(position_ms(mo))), -1)
                    text = str(lyr.lines.get(idx).text).strip() if idx >= 0 else ""
                    if not text:
                        text = "♪"
        if text != self.line:
            self.line = text
            if text is not None:
                c.txt["lyric"].setText(text)
            c.want("lyric", text is not None)

    @_t("SpotifySkin.transitions")
    def transitions(self, g, f):
        c = self.c
        cv = smooth(self.canvas()) * (1.0 - f)
        for name in ("scrim_top", "scrim_bottom", "thumb"):
            c.set_alpha(name, cv)
        c.set_alpha("status", 1.0 - cv)
        if self.live is not None:
            try:
                self.live.transitions(f)
            except Exception:
                log_exc("live transitions")


class YandexSkin(Skin):
    key = "yandex"
    FONT = "yandex"
    TITLE = (19, 600)
    ARTIST = (15.5, 400)
    SOURCE = (13, 500)
    TIME = (13, 400)
    hide = ("shuffleButton",)
    menu_items = ("playlist", "order", "speed")
    fade_main = ("avatar0", "avatar1", "vibe")
    like_icons = ("heart", "icon2", "heart_fill", "icon_main", False)
    canvas_video = True

    @_t("YandexSkin.__init__")
    def __init__(self, ctrl):
        super().__init__(ctrl)
        self.avatar_n = 1
        self.photo_for = None
        self.avatar_src = {}
        self.swoosh_size = None
        self.page_for = None
        self.page_w = 0
        self.canvas_ok = None

    @_t("YandexSkin.canvas_layout", True)
    def canvas_layout(self, rect, f):
        """A video background fades the cover out right where it is; in lyrics/queue it stays as the small cover."""
        c = self.c
        cover = c.o["coverView"]
        if self.canvas_ok is None:
            self.canvas_ok = hasattr(cover, "setCanvasLayout")
        if not self.canvas_ok:
            return
        if self.page_for is not c.geo:
            L = c.L
            self.page_for = c.geo
            self.page_w = int(L.getMeasuredWidth()) - int(L.getPaddingLeft()) - int(L.getPaddingRight())
        cover.setCanvasLayout(F(rect[0]), F(rect[1]), F(rect[2]), F(rect[3]), F(f), F(self.page_w))

    @_t("YandexSkin.force_dark", True)
    def force_dark(self):
        """Dark palette over the video background, as exteraGram does: white text on a darkened video."""
        c = self.c
        try:
            return bool(jfield(SHEET, "canvasShown").getBoolean(c.sheet)) and c.mode() == 0
        except Exception:
            return False

    @_t("YandexSkin.palette")
    def palette(self, stats, dark):
        if dark:
            bg = scale(stats["avg"], 0.66) if stats else rgb(0x1E1E1E)
            h, s, _ = hsv_of(bg)
            return {
                "background": bg, "bg_top": bg, "bg_bottom": bg, "surface": mix(bg, WHITE, 0.1),
                "text": with_alpha(WHITE, 0.9), "text2": with_alpha(WHITE, 0.5), "icon": with_alpha(WHITE, 0.55),
                "icon_main": with_alpha(WHITE, 0.92), "icon2": with_alpha(WHITE, 0.5), "icon_dim": with_alpha(WHITE, 0.5),
                "accent": rgb(0xFFFF00), "on_accent": BLACK,
                "fill": WHITE, "track": with_alpha(WHITE, 0.2), "thumb": WHITE,
                "play_bg": rgb(0xFFFF00), "play_icon": BLACK, "card": with_alpha(WHITE, 0.07),
                "pill": with_alpha(WHITE, 0.08), "pill_on": with_alpha(WHITE, 0.16), "peek": with_alpha(WHITE, 0.05),
                "card_a": with_alpha(WHITE, 0.16), "card_b": with_alpha(WHITE, 0.06),
                "vibe1": from_hsv(h, min(s * 0.5, 0.25), 0.93), "vibe2": with_alpha(WHITE, 0.93),
                "placeholder": mix(bg, WHITE, 0.08), "placeholder_icon": with_alpha(WHITE, 0.4), "dark": True,
            }
        base = stats["avg"] if stats else rgb(0xF2F2F2)
        bg = mix(base, WHITE, 0.82)
        h, s, _ = hsv_of(bg)
        return {
            "background": bg, "bg_top": bg, "bg_bottom": bg, "surface": mix(bg, BLACK, 0.04),
            "text": with_alpha(BLACK, 0.9), "text2": with_alpha(BLACK, 0.5), "icon": with_alpha(BLACK, 0.55),
            "icon_main": with_alpha(BLACK, 0.9), "icon2": with_alpha(BLACK, 0.5), "icon_dim": with_alpha(BLACK, 0.5),
            "accent": rgb(0xD4A800), "on_accent": BLACK,
            "fill": BLACK, "track": with_alpha(BLACK, 0.14), "thumb": BLACK,
            "play_bg": rgb(0xFFDD00), "play_icon": BLACK, "card": with_alpha(BLACK, 0.05),
            "pill": with_alpha(BLACK, 0.06), "pill_on": with_alpha(BLACK, 0.12), "peek": with_alpha(BLACK, 0.04),
            "card_a": with_alpha(BLACK, 0.07), "card_b": with_alpha(BLACK, 0.03),
            "vibe1": from_hsv(h, min(s * 2.0, 0.5), 0.45), "vibe2": with_alpha(BLACK, 0.9),
            "placeholder": mix(bg, BLACK, 0.06), "placeholder_icon": with_alpha(BLACK, 0.35), "dark": False,
        }

    @_t("YandexSkin.build")
    def build(self):
        c = self.c
        c.make_peek()
        c.restyle("collapse", "chevron_down", 25.7, tint="icon_dim")
        c.restyle("more", "more_v", 26.7, tint="icon2")
        c.add("cast", "cast_y", 23.3, 40, c.act_cast, tint="icon_dim")
        c.add("qlist", "list_bullets", 26, 40, c.act_queue, tint="icon_dim")
        c.make_avatars()
        c.add("share", "upload", 26.4, 40, c.act_share, tint="icon2")
        c.make_seek(track_dp=2, fill_dp=2, thumb_dp=10)
        c.add("dislike", "heart_off", 24.5, 44, c.act_dislike, tint="icon2")
        c.add("prev", "prev_y", 31.8, 48, c.act_prev, tint="icon_main")
        c.add("play", "pause", 34.9, 64, c.act_play, bg="oval", tint="play_icon", bg_key="play_bg")
        c.add("next", "next_y", 31.8, 48, c.act_next, tint="icon_main")
        c.add("like", "heart", 24.1, 44, c.act_like)
        c.restyle("repeat", "repeat", 25.6, box=(72, 48), bg="pill", tint=None)
        c.add("lyrics", "lyrics_y", 25.5, (72, 48), c.act_lyrics, bg="pill", tint="icon2", bg_key="pill")
        c.add("download", "download", 25.5, (72, 48), c.act_download, bg="pill", tint="icon2", bg_key="pill")
        c.make_vibe_card()

    @_t("YandexSkin.geometry")
    def geometry(self, e):
        cl, ct, W, cb, H = e["cl"], e["ct"], e["cw"], e["cb"], e["h"]
        mid = cl + W / 2.0
        g = {}
        hc = ct + P(24.4)
        g["collapse"] = C(cl + P(24), hc, P(40), P(40))
        g["source"] = C(mid, hc, W - P(176), P(22))
        g["cast"] = C(cl + W - P(72), hc, P(40), P(40))
        g["qlist"] = C(cl + W - P(24), hc, P(40), P(40))
        card_top = cb - P(75.3)
        g["vibe"] = (cl + P(28), card_top, W - P(56), P(51.6))
        g["peek"] = (cl + P(28), cb + P(8.3), W - P(56), P(60))
        pills = cb - P(143.7)
        g["repeat"] = C(cl + P(64), pills, P(72), P(48))
        g["lyrics"] = C(mid, pills, P(72), P(48))
        g["download"] = C(cl + W - P(64), pills, P(72), P(48))
        tr = cb - P(270.6)
        g["dislike"] = C(cl + P(39.5), tr, P(44), P(44))
        g["prev"] = C(mid - P(72), tr, P(48), P(48))
        g["play"] = C(mid, tr, P(64), P(64))
        g["next"] = C(mid + P(72), tr, P(48), P(48))
        g["like"] = C(cl + W - P(40), tr, P(44), P(44))
        sy = cb - P(337.5)
        g["seek"] = (cl + P(28), sy - P(16), W - P(56), P(32))
        ty = cb - P(325.7)
        g["time"] = (cl + P(28), ty - P(9), P(90), P(18))
        g["duration"] = (cl + W - P(28) - P(90), ty - P(9), P(90), P(18))
        row = cb - P(392.6)
        g["avatar0"] = C(cl + P(54), row, P(52), P(52))
        g["avatar1"] = C(cl + P(86), row, P(52), P(52))
        tx = cl + (P(125.1) if self.avatar_n > 1 else P(93.1))
        right = cl + W - P(112)
        g["share"] = C(cl + W - P(88), row, P(40), P(40))
        g["more"] = C(cl + W - P(40), row, P(40), P(40))
        g["title"] = (tx, row - P(9.4) - P(15), right - tx, P(30))
        g["artist"] = (tx - P(6), row + P(9.9) - P(13), right - tx + P(12), P(26))
        top = ct + P(90.6)
        bottom = row - P(49.9)
        size = max(0, min(W - P(56), bottom - top))
        g["cover"] = (mid - size / 2.0, top + (bottom - top - size) / 2.0, size, P(12))
        ry = ct + P(56)
        g["cover_c"] = (cl + P(28), ry, P(52), P(10))
        g["title_c"] = (cl + P(93), ry + P(16.6) - P(15), W - P(93) - P(112), P(30))
        g["artist_c"] = (cl + P(87), ry + P(35.9) - P(13), W - P(93) - P(112) + P(12), P(26))
        g["share_c"] = C(cl + W - P(88), ry + P(26), P(40), P(40))
        g["more_c"] = C(cl + W - P(40), ry + P(26), P(40), P(40))
        g["drop"] = drop = card_top + P(51.6) / 2.0 - pills
        st, sb = ry + P(52) + P(16), sy + drop - P(28)
        g["stage"] = (cl, st, W, max(P(64), sb - st))
        return g

    DROP = ("seek", "time", "duration", "dislike", "prev", "play", "next", "like", "repeat", "lyrics", "download")

    @_t("YandexSkin.moving")
    def moving(self, g):
        """In lyrics and queue the wave card is gone, so the controls slide down into its place."""
        out = {"share": (g["share"], g["share_c"]), "more": (g["more"], g["more_c"])}
        drop = g.get("drop", 0.0)
        for name in self.DROP:
            rect = g.get(name)
            if rect is not None:
                out[name] = (rect, (rect[0], rect[1] + drop) + tuple(rect[2:]))
        return out

    @_t("YandexSkin.colors")
    def colors(self, pal, pc):
        c = self.c
        if c.vibe_lock is not None:
            c.vibe_lock.setColorFilter(color_filter(pal["vibe2"]))
        if c.vibe_bg is not None:
            c.vibe_bg.setColors(jarray(jint)([pal["card_a"], pal["card_b"], pal["card_a"]]))
        if c.peek_bg is not None:
            c.peek_bg.setColor(jint(pal["peek"]))
        for i in range(2):
            av = c.el.get("avatar%d" % i)
            if av is not None:
                av.getBackground().setColor(jint(pal["placeholder"]))

    @_t("YandexSkin.dynamic")
    def dynamic(self):
        c = self.c
        pal = c.pal
        if pal is None:
            return
        mode = c.mode()
        lyr = c.btn.get("lyrics")
        if lyr is not None:
            lyr.set_tint(pal["icon_main"] if mode == 1 else pal["icon2"])
            lyr.set_bg(pal["pill_on"] if mode == 1 else pal["pill"])
        rep = c.btn.get("repeat")
        if rep is not None:
            rep.set_bg(pal["pill_on"] if int(SharedConfig.repeatMode) != 0 else pal["pill"])
        dl = c.btn.get("download")
        if dl is not None:
            saved = c.p.is_saved()
            dl.set_icon("check" if saved else "download")
            dl.set_tint(pal["icon2"])
            dl.view.setAlpha(F(0.4 if c.noforwards() else 1.0))
        # The card is always shown; without My Wave it is locked and explains where to get the plugin.
        c.set_vibe_locked(c.p.mywave() is None)

    @_t("YandexSkin.track_changed")
    def track_changed(self, mo):
        c = self.c
        title = str(mo.getMusicTitle() or "") if mo is not None else ""
        c.refresh_vibe_text(title)
        names = []
        if mo is not None:
            names = [n for n in ARTIST_SPLIT.split(str(mo.getMusicAuthor() or "")) if n.strip()][:2]
        n = max(1, len(names))
        if n != self.avatar_n:
            self.avatar_n = n
            c.L.requestLayout()
        c.want("avatar1", n > 1)
        self.photo_for = c.track_id
        self.avatar_src = {}
        for i in range(2):
            c.el["avatar%d" % i].setImageDrawable(None)
        if not c.p.photos_enabled():
            return
        for i, name in enumerate(names):
            self._photo(i, name.strip())

    @_t("YandexSkin._photo")
    def _photo(self, i, name):
        c = self.c
        track = self.photo_for

        def apply(path):
            if c.closed or self.photo_for != track or not path:
                return
            try:
                bmp = A.BitmapFactory.decodeFile(path)
                if bmp is not None:
                    c.el["avatar%d" % i].setImageBitmap(bmp)
                    self.avatar_src[i] = "photo"
            except Exception:
                log_exc("avatar")
        path = c.p.photos.request(name, apply)
        if path:
            apply(path)

    @_t("YandexSkin.cover_loaded")
    def cover_loaded(self, mo, bmp):
        c = self.c
        if bmp is None:
            return
        small = None
        for i in range(2):
            av = c.el.get("avatar%d" % i)
            if av is not None and self.avatar_src.get(i) != "photo":
                if small is None:
                    small = cover_copy(bmp, 200)
                av.setImageBitmap(small)
                self.avatar_src[i] = "cover"

    @_t("YandexSkin.transitions")
    def transitions(self, g, f):
        c = self.c
        size = g.get("vibe_size")
        if c.swoosh is not None and size is not None and size != self.swoosh_size:
            self.swoosh_size = size
            c.swoosh.setImageBitmap(swoosh_bitmap(size[0], size[1]))


class SoundCloudSkin(Skin):
    key = "soundcloud"
    FONT = "soundcloud"
    TITLE = (15, 500)
    ARTIST = (15, 400)
    SOURCE = (13, 500)
    TIME = (11, 400)
    always_dark = True
    cover_hidden = True
    hide = ("shuffleButton", "repeatButton", "timeView", "durationView", "headerTitle")
    menu_items = ("playlist", "lyrics", "order", "speed")
    fade_main = ("follow", "comment_bar")
    like_icons = ("heart", "icon", "heart_fill", "accent", False)

    @_t("SoundCloudSkin.__init__")
    def __init__(self, ctrl):
        super().__init__(ctrl)
        self.pill_text = None
        self.vibe_on = False

    @_t("SoundCloudSkin.palette")
    def palette(self, stats, dark):
        return {
            "background": rgb(0x121212), "bg_top": rgb(0x121212), "bg_bottom": rgb(0x121212), "surface": rgb(0x1E1E1E),
            "text": WHITE, "text2": rgb(0xC6C6C6), "icon": WHITE,
            "accent": rgb(0xFF5500), "on_accent": WHITE,
            "fill": rgb(0xFF5500), "track": rgb(0xE6E6E6), "thumb": WHITE,
            "play_bg": with_alpha(BLACK, 0.45), "play_icon": WHITE, "card": rgb(0x121212),
            "light": rgb(0xF3F3F3), "on_light": BLACK, "circle": with_alpha(BLACK, 0.45), "box": BLACK,
            "comment_bg": with_alpha(BLACK, 0.7), "comment_stroke": with_alpha(WHITE, 0.22),
            "placeholder": rgb(0x1E1E1E), "placeholder_icon": rgb(0x7A7A7A), "dark": True,
        }

    @_t("SoundCloudSkin.build")
    def build(self):
        c = self.c
        c.make_art()
        c.restyle("collapse", "chevron_down", 25, bg="oval", tint="on_light", bg_key="light")
        c.add("follow", "person_add", 25, 36, c.act_follow, bg="oval", tint="on_light", bg_key="light")
        c.add("prev", "prev", 30, 56, c.act_prev, bg="oval", tint="icon", bg_key="circle")
        c.add("play", "pause", 34, 72, c.act_play, bg="oval", tint="play_icon", bg_key="play_bg")
        c.add("next", "next", 30, 56, c.act_next, bg="oval", tint="icon", bg_key="circle")
        c.make_wave()
        c.make_time_pill()
        c.make_comment_bar()
        c.add("like", "heart", 25.5, 44, c.act_like)
        c.add("comment", "comment", 25.5, 44, c.act_comment)
        c.add("share", "share", 26.5, 44, c.act_share)
        c.add("queue", "queue_list", 24, 44, c.act_queue)
        c.restyle("more", "more_v", 23.7, tint="icon")
        if c.vibe_enabled():
            c.make_vibe_label()
            self.vibe_on = True
            self.fade_main = SoundCloudSkin.fade_main + ("vibe",)

    @_t("SoundCloudSkin.geometry")
    def geometry(self, e):
        cl, ct, W, cb, H = e["cl"], e["ct"], e["cw"], e["cb"], e["h"]
        mid = cl + W / 2.0
        g = {}
        top = ct + P(8)
        bottom = cb - P(72)
        g["art"] = (cl, top, W, bottom - top)
        g["title"] = (cl + P(16), top + P(58.9), W - P(86), P(23.6))
        g["artist"] = (cl + P(16), top + P(83.3), W - P(86), P(22.9))
        g["title_c"], g["artist_c"] = g["title"], g["artist"]
        if self.vibe_on:
            g["vibe"] = (cl + P(16), top + P(83.3) + P(22.9) + P(7), min(W - P(86), self.c.vibe_label_width()), P(23))
        bx = cl + W - P(34.2)
        g["collapse"] = C(bx, top + P(82.9), P(36), P(36))
        g["follow"] = C(bx, top + P(134.9), P(36), P(36))
        base = bottom - P(143.3)
        g["wave"] = (0, base - P(76), e["w"], P(124))
        g["wave_center"] = mid
        g["tpill_base"] = (mid, base)
        g["comment_bar"] = (cl + P(16), bottom - P(94.9), W - P(32), P(57.8))
        free_top = top + P(153)
        free_bottom = base - P(76) - P(16)
        tc = (free_top + free_bottom) / 2.0
        tc_c = base - P(76) - P(44)
        for name, dx, size in (("prev", -P(84), P(56)), ("play", 0, P(72)), ("next", P(84), P(56))):
            g[name] = C(mid + dx, tc, size, size)
            g[name + "_c"] = C(mid + dx, tc_c, size, size)
        bar = bottom + P(32.2)
        xs = [cl + P(28) + (W - P(68)) * k / 4.0 for k in range(5)]
        for name, x in zip(("like", "comment", "share", "queue"), xs):
            g[name] = C(x, bar, P(44), P(44))
        g["more"] = C(xs[4], bar, P(40), P(40))
        g["cover"] = (cl, top, P(1), 0)
        g["cover_c"] = g["cover"]
        st = top + P(83.3) + P(22.9) + P(14)
        sb = tc_c - P(36) - P(12)
        g["stage"] = (cl, st, W, max(P(64), sb - st))
        return g

    @_t("SoundCloudSkin.moving")
    def moving(self, g):
        return {name: (g[name], g[name + "_c"]) for name in ("prev", "play", "next")}

    @_t("SoundCloudSkin.colors")
    def colors(self, pal, pc):
        c = self.c
        for tv in c.title_views() + c.artist_views():
            if tv is not None:
                tv.setBackgroundColor(jint(pal["box"]))
        if c.wave is not None:
            c.wave.colors(pal["track"], pal["fill"])
        vibe = c.el.get("vibe")
        if self.vibe_on and vibe is not None:
            vibe.setBackgroundColor(jint(pal["box"]))
            c.refresh_vibe_text()
        self.pill_text = None
        self.progress()

    @_t("SoundCloudSkin.dynamic")
    def dynamic(self):
        if self.vibe_on:
            self.c.set_vibe_locked(self.c.p.mywave() is None)

    @_t("SoundCloudSkin.track_changed")
    def track_changed(self, mo):
        c = self.c
        if mo is not None and c.wave is not None:
            c.p.request_wave(c, mo)
        c.update_art()

    @_t("SoundCloudSkin.cover_loaded")
    def cover_loaded(self, mo, bmp):
        self.c.update_art()

    @_t("SoundCloudSkin.progress", True)
    def progress(self):
        c = self.c
        tv = c.txt.get("tpill")
        if tv is None or c.pal is None:
            return
        left = str(c.v["time"].getText() or "")
        right = str(c.v["duration"].getText() or "")
        text = "%s  |  %s" % (left, right)
        if text == self.pill_text:
            return
        self.pill_text = text
        span = A.SpannableString(text)
        start = len(left) + 2
        span.setSpan(A.ForegroundColorSpan(jint(c.pal["text2"])), start + 3, len(text), A.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        tv.setText(span)
        c.place_time_pill()

    @_t("SoundCloudSkin.transitions")
    def transitions(self, g, f):
        self.c.set_alpha("art", lerp(1.0, 0.25, f))


SKIN_STYLES = (STYLE_SPOTIFY, STYLE_YANDEX, STYLE_SOUNDCLOUD)


def make_skin(style, ctrl):
    """The skin of a style. Spelled out, so it is plain which code runs for which setting."""
    if style == STYLE_SPOTIFY:
        return SpotifySkin(ctrl)
    if style == STYLE_YANDEX:
        return YandexSkin(ctrl)
    return SoundCloudSkin(ctrl)


__all__ = [
    'SpotifySkin',
    'YandexSkin',
    'SoundCloudSkin',
    'SKIN_STYLES',
    'make_skin',
]
