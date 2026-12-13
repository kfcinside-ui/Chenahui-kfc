"""Player Skins: entry module. The plugin class lives here, everything else in pskins/."""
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
from base_plugin import BasePlugin
from pskins.core import *  # noqa
from pskins.util import *  # noqa
from pskins.icons import *  # noqa
from pskins.media import *  # noqa
from pskins.services import *  # noqa
from pskins.widgets import *  # noqa
from pskins.skin_base import *  # noqa
from pskins.lyrics import *  # noqa
from pskins.skins import *  # noqa
from pskins.ctrl import *  # noqa

__id__ = "player_skins"


# ---------------------------------------------------------------- plugin

def theme_sheet_colors():
    """Colors of the current Telegram theme for sheets opened outside the player."""
    def col(name, fallback):
        try:
            from org.telegram.ui.ActionBar import Theme
            return sgn(int(Theme.getColor(getattr(Theme, name))))
        except Exception:
            return rgb(fallback)
    bg = col("key_dialogBackground", 0x1C1C1E)
    fg = col("key_dialogTextBlack", 0xFFFFFF)
    return {
        "bg": bg,
        "fg": fg,
        "sub": col("key_dialogTextGray3", 0x8E8E93),
        "box": mix(bg, fg, 0.08),
        "accent": col("key_windowBackgroundWhiteBlueText", 0x4FA3F7),
        "ink": col("key_featuredStickers_buttonText", 0xFFFFFF),
    }


class _LiteCtrl:
    """Stand-in for the player controller when the «Save to» sheet is opened outside the player."""
    def __init__(self, plugin, act, mo, notify=None):
        self.p = plugin
        self.act = act
        self.mo = mo
        self.notify = notify
        self.pal = {}
        self.actions = None
        self.sheet = None

    def bind_sheet(self, sheet):
        self.sheet = sheet

    def activity(self):
        return self.act

    def font(self, weight):
        return self.p.fonts.get(SpotifySkin.FONT, weight, self.p.fonts_enabled())

    def bulletin(self, text):
        sheet = self.sheet
        try:
            if sheet is not None and sheet.isShowing():
                from org.telegram.ui.Components import BulletinFactory
                from org.telegram.messenger import R as R_tg
                try:
                    factory = sheet.getBulletinFactory()
                except Exception:
                    factory = BulletinFactory.of(sheet.getContainer(), None)
                factory.createSimpleBulletin(R_tg.raw.info, text).show()
                return
        except Exception:
            log_exc("lite bulletin")
        if self.notify is not None:
            try:
                self.notify(text)
                return
            except Exception:
                log_exc("lite notify")
        try:
            from android.widget import Toast
            Toast.makeText(self.act, str(text), 0).show()
        except Exception:
            log_exc("lite toast")
            toast(text)

    def noforwards(self):
        try:
            if bool(getattr(self.mo.messageOwner, "noforwards", False)):
                return True
            did = int(self.mo.getDialogId())
            if did < 0:
                from org.telegram.messenger import MessagesController
                chat = MessagesController.getInstance(UserConfig.selectedAccount).getChat(A.Long.valueOf(-did))
                return bool(chat is not None and getattr(chat, "noforwards", False))
        except Exception:
            log_exc("lite noforwards")
        return False

    def update_state(self):
        pass


MINI_LINE_TAG = "pskins_mini_line"
MINI_STEP_MS = 100
MINI_IDLE_MS = 1000
MINI_KEEP = 6


class _MiniLine:
    """The progress line of one mini player: a plain view at the bottom of the panel, drawn by Android.
    exteraGram redraws the panel on every progress tick (every 17 ms while music plays), so nothing of the
    plugin may run per frame. A slow ticker moves the line instead, about one pixel per step: 100 ms to 1 s
    apart while it plays and is on screen, once a second otherwise (a seek on pause still shows up)."""

    def __init__(self, plugin, helper, host):
        self.p = plugin
        self.helper = helper
        self.host = host
        self.gen = plugin.mini_gen
        self.view = None
        self.track = None
        self.fill = None
        self.clip = None
        self.level = -1
        self.delay = None
        self.on = False
        self.runnable = JRunnable(self.tick)

    @_t("_MiniLine.build")
    def build(self, pal):
        from android.graphics.drawable import ColorDrawable, ClipDrawable, LayerDrawable, Drawable
        host = self.host
        old = host.findViewWithTag(MINI_LINE_TAG)
        if old is not None:
            host.removeView(old)
        self.track = ColorDrawable(jint(pal["track"]))
        self.fill = ColorDrawable(jint(pal["line"]))
        self.clip = ClipDrawable(self.fill, jint(int(A.Gravity.LEFT)), jint(int(ClipDrawable.HORIZONTAL)))
        view = A.View(host.getContext())
        view.setTag(MINI_LINE_TAG)
        view.setBackground(LayerDrawable(jarray(Drawable)([self.track, self.clip])))
        view.setClickable(False)
        view.setFocusable(False)
        view.setImportantForAccessibility(jint(2))
        host.addView(view, flp(-1, max(2, P(2)), A.Gravity.BOTTOM, (P(10), 0, P(10), P(2))))
        self.view = view
        self.level = -1

    @_t("_MiniLine.show")
    def show(self, pal):
        view = self.view
        parent = view.getParent() if view is not None else None
        if parent is None or not parent.equals(self.host):
            self.build(pal)
        else:
            self.track.setColor(jint(pal["track"]))
            self.fill.setColor(jint(pal["line"]))
            if int(view.getVisibility()) != 0:
                view.setVisibility(0)
        self.on = True

    @_t("_MiniLine.hide")
    def hide(self):
        self.on = False
        self.stop()
        if self.view is not None:
            self.view.setVisibility(8)

    @_t("_MiniLine.start")
    def start(self):
        """Moves the line to the current position now and keeps it moving."""
        self.stop()
        self.tick()

    @_t("_MiniLine.stop")
    def stop(self):
        try:
            self.host.removeCallbacks(self.runnable)
        except Exception:
            _dexc("_MiniLine.stop")

    @_t("_MiniLine.tick", True)
    def tick(self):
        if self.gen != self.p.mini_gen or not self.on or self.clip is None:
            return
        try:
            host = self.host
            if not bool(host.isAttachedToWindow()):
                self.delay = None
                return
            mc = MediaController.getInstance()
            mo = mc.getPlayingMessageObject()
            level = int(clamp01(float(mo.audioProgress)) * 10000 + 0.5) if mo is not None else 0
            if level != self.level:
                self.level = level
                self.clip.setLevel(jint(level))
            delay = MINI_IDLE_MS
            if mo is not None and not bool(mc.isMessagePaused()) and bool(host.isShown()):
                width = int(self.view.getWidth())
                dur = float(mo.getDuration()) * 1000.0
                delay = int(min(MINI_IDLE_MS, max(MINI_STEP_MS, dur / width))) if width > 0 and dur > 0 else 2 * MINI_STEP_MS
            self.delay = delay
            host.postDelayed(self.runnable, jlong(delay))
        except Exception:
            self.delay = None
            log_exc("mini line tick")

    @_t("_MiniLine.remove")
    def remove(self):
        self.on = False
        self.stop()
        view, self.view = self.view, None
        if view is not None:
            parent = view.getParent()
            if parent is not None:
                parent.removeView(view)
        self.p.mini_ring(self.helper, self.host, False)


class PlayerSkinsPlugin(BasePlugin):
    def set_setting(self, key, value, *a, **kw):
        k = str(key)
        if not k.startswith("_"):
            _dinfo("setting %s = %s" % (k, "***" if any(s in k.lower() for s in _SECRETISH) else _dsafe(value, 80)))
        return super().set_setting(key, value, *a, **kw)
    @_t("PlayerSkinsPlugin.on_plugin_load")
    def on_plugin_load(self):
        self.ctrl = None
        self.hooks_ok = {}
        self.mywave_inst = None
        self.mywave_miss_at = 0.0
        self.mywave_gc_at = 0.0
        self.ml_inst = None
        self.ml_miss_at = 0.0
        self.wave_jobs = set()
        self.mini_lines = []
        self.mini_gen = 0
        self.mini_cur = None
        self.mini_enabled = None
        self.mini_checked = 0.0
        self.ring_filter = None
        self.menu_for = None
        self.stats = {}
        base = os.path.join(get_plugins_dir(), "player_skins_data")
        try:
            os.makedirs(base, exist_ok=True)
        except Exception:
            log_exc("data dir")
        self.dir = base
        _dbg_start(os.path.join(base, "player_skins_session.txt"), self)
        _dbg_set_debug(self.get_setting("debug", False))
        self.fonts = Fonts(os.path.join(base, "fonts"))
        self.fonts.on_ready = self._fonts_ready
        self.likes = Store(os.path.join(base, "likes.json"), {})
        self.playlists = Store(os.path.join(base, "playlists.json"), [])
        self.saved = Store(os.path.join(base, "saved.json"), {})
        self.waves = Store(os.path.join(base, "waves.json"), {})
        self.tempos = Store(os.path.join(base, "tempos.json"), {})
        self.photos = ArtistPhotos(os.path.join(base, "artists"))
        self.timer = SleepTimer(self)
        log("load: version %s, style=%s, theme=%s" % (VERSION, self.style(), self.get_setting("theme", 0)))
        self._install_hooks()
        ui(self._attach_existing, 300)

    @_t("PlayerSkinsPlugin.on_plugin_unload")
    def on_plugin_unload(self):
        try:
            self.mini_release()
        except Exception:
            log_exc("mini unload")
        try:
            self.timer.shutdown()
            ctrl = self.ctrl
            self.ctrl = None
            if ctrl is not None:
                ctrl.close()
        except Exception:
            log_exc("unload")
        _dbg_stop()

    # ---- settings
    @_t("PlayerSkinsPlugin.style")
    def style(self):
        try:
            return int(self.get_setting("style", STYLE_SPOTIFY) or 0)
        except Exception:
            _dexc("PlayerSkinsPlugin.style:L5182")
            return STYLE_OFF

    @_t("PlayerSkinsPlugin.style_name")
    def style_name(self, style=None):
        style = self.style() if style is None else style
        return STYLE_NAMES[style] if 0 < style < len(STYLE_NAMES) else None

    @_t("PlayerSkinsPlugin.per_style")
    def per_style(self, name, style=None):
        """A switch kept separately for every style. Before 0.4 it was one for all, so that value is the default."""
        key = self.style_name(style)
        legacy = self.get_setting(name, True)
        if key is None:
            return bool(legacy)
        return bool(self.get_setting("%s_%s" % (name, key), legacy))

    @_t("PlayerSkinsPlugin.fonts_enabled")
    def fonts_enabled(self):
        return self.per_style("fonts")

    @_t("PlayerSkinsPlugin.photos_enabled")
    def photos_enabled(self):
        return bool(self.get_setting("photos", True))

    @_t("PlayerSkinsPlugin.hide_others")
    def hide_others(self):
        return self.per_style("others")

    @_t("PlayerSkinsPlugin.timer_enabled")
    def timer_enabled(self):
        return True

    @_t("PlayerSkinsPlugin.is_dark")
    def is_dark(self):
        theme = int(self.get_setting("theme", 0) or 0)
        if theme == 0:
            return True
        if theme == 1:
            return False
        try:
            from org.telegram.ui.ActionBar import Theme
            return bool(Theme.isCurrentThemeDark())
        except Exception:
            _dexc("PlayerSkinsPlugin.is_dark:L5226")
            return True

    @_t("PlayerSkinsPlugin.create_settings")
    def create_settings(self):
        """Only the selected style's settings are listed; picking another style rebuilds the page."""
        _LANG["ru"] = None
        style = self.style()
        items = [Header(text=T("hdr_main"))]
        if not self.md3_player_on():
            items.append(Text(text=T("md3"), icon="msg_info", accent=True, subtext=T("md3_sub"),
                              on_click=lambda v: ui(self.open_md3)))
        items.append(Selector(key="style", text=T("style"), default=STYLE_SPOTIFY,
                              items=[T("style_off"), "Spotify", T("style_y"), "SoundCloud"], icon="msg_filled_data_music",
                              on_change=self._style_changed))
        name = self.style_name(style)
        if name is None:
            items.append(Divider(text=T("pick_style")))
            items.append(Switch(key="debug", text=T("debug"), subtext=T("debug_sub"), default=False, on_change=self._on_debug))
            items.append(Text(text=T("log"), icon="msg_info", on_click=lambda v: self.send_log()))
            return items
        if style == STYLE_SPOTIFY:
            title = "Spotify"
        elif style == STYLE_YANDEX:
            title = T("style_y")
        else:
            title = "SoundCloud"
        items.append(Header(text=T("hdr_style") % title))
        if style == STYLE_YANDEX:
            items.append(Selector(key="theme", text=T("theme"), default=0,
                                  items=[T("theme_dark"), T("theme_light"), T("theme_tg")], on_change=self._changed))
        items.append(Switch(key="fonts_" + name, text=T("font_one"), subtext=T("font_one_sub") % FONT_NAMES[name],
                            default=self.per_style("fonts"), on_change=self._changed))
        if style == STYLE_YANDEX:
            items.append(Switch(key="photos", text=T("photos"), subtext=T("photos_sub"), default=True,
                                on_change=self._changed))
        if style == STYLE_SOUNDCLOUD:
            items.append(Switch(key="real_wave", text=T("wave"), subtext=T("wave_sub"), default=True))
        items.append(Switch(key="mini_" + name, text=T("mini"), default=self.per_style("mini"), on_change=self._changed))
        if style in (STYLE_SPOTIFY, STYLE_SOUNDCLOUD):
            items.append(Switch(key="vibe_" + name, text=T("vibe_btn"), subtext=T("vibe_btn_sub"),
                                default=self.per_style("vibe"), on_change=self._changed))
        if style == STYLE_SPOTIFY:
            items.append(Switch(key="swipe_lyrics", text=T("swipe"), subtext=T("swipe_sub"), default=True))
            items.append(Switch(key="spicy_lyrics", text=T("spicy"), subtext=T("spicy_sub"), default=True))
            items.append(Switch(key="lyrics_motion", text=T("motion"), subtext=T("motion_sub"), default=True))
        pl_cnt = len(self.playlists.data) if hasattr(self, "playlists") and isinstance(self.playlists.data, list) else 0
        items.append(Text(text=T("pl_cfg") % pl_cnt, icon="msg_add", subtext=T("pl_cfg_sub"),
                          create_sub_fragment=self._playlists_page))
        items.append(Switch(key="others_" + name, text=T("others"), subtext=T("others_sub"),
                            default=self.per_style("others"), on_change=self._changed))
        note = T("note_common")
        if style in (STYLE_SPOTIFY, STYLE_SOUNDCLOUD):
            note += " " + T("note_dark")
        items.append(Divider(text=note))
        items.append(Switch(key="debug", text=T("debug"), subtext=T("debug_sub"), default=False, on_change=self._on_debug))
        items.append(Text(text=T("log"), icon="msg_info", on_click=lambda v: self.send_log()))
        return items

    @_t("PlayerSkinsPlugin._on_debug")
    def _on_debug(self, value):
        _dbg_set_debug(value)

    def md3_player_on(self):
        """True when exteraGram's MD3 player (Appearance → Material Design 3 → player) is on; False when off or unknown.
        exteraGram keeps it in its «exteraconfig» preferences under «newPlayerStyle»."""
        try:
            from com.exteragram.messenger import ExteraConfig
            return bool(ExteraConfig.getNewPlayerStyle())
        except Exception:
            _dexc("PlayerSkinsPlugin.md3_player_on config")
        try:
            prefs = ApplicationLoader.applicationContext.getSharedPreferences("exteraconfig", 0)
            if prefs.contains("newPlayerStyle"):
                return bool(prefs.getBoolean("newPlayerStyle", False))
        except Exception:
            _dexc("PlayerSkinsPlugin.md3_player_on prefs")
        return False

    @_t("PlayerSkinsPlugin.open_md3")
    def open_md3(self, *args):
        try:
            from org.telegram.messenger.browser import Browser
            from client_utils import get_last_fragment
            frag = get_last_fragment()
            act = frag.getParentActivity() if frag is not None else None
            if act is not None:
                Browser.openUrl(act, MD3_URL)
                return
        except Exception:
            log_exc("md3 link")
        toast(T("md3_fail"), "show_error")

    @_t("PlayerSkinsPlugin._style_changed")
    def _style_changed(self, value):
        self._rebuild_on("style", value)

    @_t("PlayerSkinsPlugin._rebuild_on")
    def _rebuild_on(self, key, value):
        """Saves the value once more, this time asking exteraGram to rebuild the settings page."""
        self._changed()

        def rebuild():
            try:
                self.set_setting(key, value, reload_settings=True)
            except Exception:
                log_exc("rebuild settings")
        ui(rebuild, 50)

    @_t("PlayerSkinsPlugin._changed")
    def _changed(self, *args):
        try:
            if self.ctrl is not None and not self.ctrl.closed:
                toast(T("reopen"))
        except Exception:
            _dexc("PlayerSkinsPlugin._changed:L5319")
            pass

    @_t("PlayerSkinsPlugin.send_log")
    def send_log(self):
        def job():
            try:
                from client_utils import send_document
                path = os.path.join(self.dir, "player_skins_log.txt")
                _persist(True)
                lines = [_dbg_report()]
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                me = int(UserConfig.getInstance(UserConfig.selectedAccount).getClientUserId())
                send_document(me, path, caption=T("log_caption") % VERSION)
                toast(T("log_sent"), "show_success")
            except Exception:
                log_exc("send log")
                toast(T("log_fail"), "show_error")
        _DThread(target=job, name="PlayerSkins-log", daemon=True).start()

    @_t("PlayerSkinsPlugin._fonts_ready")
    def _fonts_ready(self):
        ctrl = self.ctrl
        if ctrl is not None and not ctrl.closed and ctrl.active:
            ctrl.apply_static()
            ctrl.L.requestLayout()

    @_t("PlayerSkinsPlugin.notify")
    def notify(self, text):
        ctrl = self.ctrl
        if ctrl is not None and not ctrl.closed:
            ui(lambda: ctrl.bulletin(text))
        else:
            toast(text)

    @_t("PlayerSkinsPlugin.timer_changed")
    def timer_changed(self):
        ctrl = self.ctrl
        if ctrl is not None and not ctrl.closed and ctrl.active:
            ui(ctrl.skin.dynamic)

    # ---- hooks
    @_t("PlayerSkinsPlugin._hook")
    def _hook(self, cls, name, before=None, after=None, sheet_only=True, layout=False):
        try:
            if before is not None:
                self.hook_all_methods(cls, name, before=self._safe(before, name, sheet_only, layout))
            else:
                self.hook_all_methods(cls, name, after=self._safe(after, name, sheet_only, layout))
            self.hooks_ok[name] = "ok"
        except Exception as e:
            self.hooks_ok[name] = "failed: %r" % (e,)
            log_exc("hook " + name)

    @_t("PlayerSkinsPlugin._install_hooks")
    def _install_hooks(self):
        sheet = find_class(SHEET)
        layout = find_class(LAYOUT)
        if sheet is None or layout is None:
            self.hooks_ok["player"] = "class not found"
            log("new player classes not found - nothing to style")
            return
        try:
            self.hook_all_constructors(sheet, after=self._safe(self._on_created, "constructor", False, False))
            self.hooks_ok["constructor"] = "ok"
        except Exception as e:
            self.hooks_ok["constructor"] = "failed: %r" % (e,)
            log_exc("hook constructor")
        self._hook(layout, "onLayout", after=lambda c, p: c.on_layout(), layout=True)
        self._hook(sheet, "applyTransitions", after=lambda c, p: c.on_transitions())
        self._hook(sheet, "applyColors", after=lambda c, p: c.on_colors(p.args[0]))
        self._hook(sheet, "updateCoverColors", before=self._cover_colors)
        self._hook(sheet, "onCoverBitmapLoaded", after=self._cover_loaded)
        self._hook(sheet, "updateProgress", after=lambda c, p: c.refresh_progress())
        self._hook(sheet, "bindMessage", after=lambda c, p: c.update_state())
        self._hook(sheet, "updateOrderButtons", after=lambda c, p: c.update_state())
        self._hook(sheet, "updateProfileState", after=lambda c, p: c.update_state())
        self._hook(sheet, "setMode", after=lambda c, p: c.update_state())
        self._hook(sheet, "updateHeader", after=lambda c, p: c.hide_stock_header())
        self._hook(sheet, "updateRhythm", after=self._no_rhythm)
        self._hook_canvas(sheet)
        self._hook(sheet, "showMenu", before=self._menu_flag, sheet_only=False)
        self._hook(layout, "onDetachedFromWindow", after=self._detached, layout=True)
        options = find_class(ITEM_OPTIONS)
        if options is not None:
            self._hook(options, "show", before=self._menu_show, sheet_only=False)
        self._hook_back()
        self.touch_hooked = set()
        try:
            A.init()
            self._hook_touch(jclass_obj(SHEET))
        except Exception:
            log_exc("sheet touch")
        mini = find_class(MINI)
        if mini is not None:
            self._hook(mini, "updateColors", after=self._mini_colors, sheet_only=False)
            self._hook(mini, "setSurfaceColor", before=self._mini_surface, sheet_only=False)
            self._hook(mini, "bind", after=self._mini_bind, sheet_only=False)
            self._hook(mini, "onStyleApplied", after=self._mini_style, sheet_only=False)
        log("hooks: %s" % self.hooks_ok)

    @_t("PlayerSkinsPlugin._hook_canvas")
    def _hook_canvas(self, sheet):
        """exteraGram 13.2.2 track video backgrounds: only the Yandex skin shows them, and none hides the controls."""
        try:
            A.init()
            own = set((str(m.getName()), len(m.getParameterTypes())) for m in jclass_obj(SHEET).getDeclaredMethods())
        except Exception:
            log_exc("canvas init")
            return
        if ("isCanvasRole", 1) in own:
            self._hook(sheet, "isCanvasRole", before=self._canvas_role)
        if ("canBeImmersive", 0) in own:
            self._hook(sheet, "canBeImmersive", before=self._no_immersive)

    @_t("PlayerSkinsPlugin._canvas_role")
    def _canvas_role(self, ctrl, param):
        if ctrl.active and not ctrl.skin.canvas_video:
            from java.lang import Boolean
            param.setResult(Boolean.FALSE)

    @_t("PlayerSkinsPlugin._no_immersive")
    def _no_immersive(self, ctrl, param):
        if ctrl.active:
            from java.lang import Boolean
            param.setResult(Boolean.FALSE)

    @_t("PlayerSkinsPlugin._hook_back")
    def _hook_back(self):
        """Back gesture and button: the player may inherit these methods, so the declaring class is hooked."""
        try:
            A.init()
        except Exception:
            log_exc("back init")
            return
        for name, boolean in (("onAttachedBackPressed", True), ("onBackPressed", False)):
            owner = None
            try:
                k = jclass_obj(SHEET)
                while k is not None and owner is None:
                    if any(str(m.getName()) == name and len(m.getParameterTypes()) == 0 for m in k.getDeclaredMethods()):
                        owner = str(k.getName())
                    k = k.getSuperclass()
            except Exception:
                log_exc("find " + name)
            cls = find_class(owner) if owner else None
            if cls is None:
                self.hooks_ok[name] = "not found"
                continue
            self._hook(cls, name, before=lambda c, p, b=boolean: self._back(c, p, b))

    @_t("PlayerSkinsPlugin._hook_touch", True)
    def _hook_touch(self, k):
        """Hooks dispatchTouchEvent of the nearest app class in k's hierarchy declaring it, once per class."""
        owner = declaring_class(k, "dispatchTouchEvent", 1)
        if owner is None:
            return False
        hooked = getattr(self, "touch_hooked", None)
        if hooked is None:
            hooked = self.touch_hooked = set()
        if owner in hooked:
            return True
        cls = find_class(owner)
        if cls is None:
            return False
        self._hook(cls, "dispatchTouchEvent", before=self._touch, sheet_only=False)
        state = self.hooks_ok.pop("dispatchTouchEvent", "?")
        self.hooks_ok["touch " + owner.rsplit(".", 1)[-1]] = state
        if state != "ok":
            return False
        hooked.add(owner)
        return True

    @_t("PlayerSkinsPlugin.touch_target", True)
    def touch_target(self, layout, sheet):
        """The lowest view around the player whose class can be hooked for touches (the sheet window is hooked too)."""
        try:
            top = get_private_field(sheet, "container")
        except Exception:
            _dexc("PlayerSkinsPlugin.touch_target:L5471")
            top = None
        view = layout
        for _ in range(8):
            if view is None:
                return None
            try:
                if self._hook_touch(view.getClass()):
                    return view
            except Exception:
                log_exc("touch target")
            if top is not None and view.equals(top):
                return None
            try:
                view = view.getParent()
            except Exception:
                _dexc("PlayerSkinsPlugin.touch_target:L5487")
                return None
        return None

    @_t("PlayerSkinsPlugin._touch", True)
    def _touch(self, param):
        ctrl = self.ctrl
        if ctrl is None or ctrl.closed or ctrl.gesture is None:
            return
        obj = param.thisObject
        if not obj.equals(ctrl.sheet) and (ctrl.touch_view is None or not obj.equals(ctrl.touch_view)):
            return
        ev = param.args[0]
        verdict = ctrl.gesture.feed(ev)
        if verdict == "cancel":
            ev.setAction(3)
        elif verdict == "eat":
            from java.lang import Boolean
            param.setResult(Boolean.TRUE)

    @_t("PlayerSkinsPlugin._back")
    def _back(self, ctrl, param, boolean):
        if not ctrl.active or not ctrl.skin.back_to_main or ctrl.mode() == 0:
            return
        ctrl.to_main()
        if boolean:
            from java.lang import Boolean
            param.setResult(Boolean.TRUE)
        else:
            param.setResult(None)

    @_t("PlayerSkinsPlugin._safe")
    def _safe(self, fn, name, sheet_only=True, layout=False):
        """Wraps a hook body: never lets an exception out, routes it to the controller of this sheet."""
        def handler(param):
            if _DEBUG["on"] and _dsample("hook " + name, 4, 5.0) and _dbudget():
                _dlog("hook %s" % name)
            try:
                A.init()
                if not sheet_only:
                    fn(param)
                    return
                ctrl = self.ctrl
                if ctrl is None or ctrl.closed:
                    return
                target = ctrl.L if layout else ctrl.sheet
                if not target.equals(param.thisObject):
                    return
                fn(ctrl, param)
            except Exception:
                log_exc(name)
                if sheet_only:
                    self._failed()
        return handler

    @_t("PlayerSkinsPlugin._failed")
    def _failed(self):
        ctrl = self.ctrl
        if ctrl is None or ctrl.closed:
            return
        ctrl.fails += 1
        if ctrl.fails < 6:
            return
        log("too many errors - switching the skin off for this player window")
        try:
            ctrl.set_active(False)
        except Exception:
            log_exc("fallback")
        ctrl.close()

    @_t("PlayerSkinsPlugin._on_created")
    def _on_created(self, param):
        self._attach(param.thisObject)

    @_t("PlayerSkinsPlugin._attach_existing")
    def _attach_existing(self):
        try:
            A.init()
            sheet = jfield(SHEET, "instance").get(None)
            if sheet is not None and self.ctrl is None and not as_bool(sheet.isDismissed()):
                self._attach(sheet)
                if self.ctrl is not None:
                    self.ctrl.L.requestLayout()
        except Exception:
            log_exc("attach existing")

    @_t("PlayerSkinsPlugin._attach")
    def _attach(self, sheet):
        style = self.style()
        if style not in SKIN_STYLES:
            return
        old = self.ctrl
        if old is not None:
            if not old.closed and old.sheet.equals(sheet):
                return
            old.close()
        self.ctrl = None
        try:
            self.ctrl = Ctrl(self, sheet, style)
            log("attached: %s, dark=%s" % (STYLE_NAMES[style], self.ctrl.dark))
        except Exception:
            self.ctrl = None
            log_exc("attach")

    @_t("PlayerSkinsPlugin._cover_colors")
    def _cover_colors(self, ctrl, param):
        if not ctrl.active:
            return
        ctrl.refresh_colors(as_bool(param.args[0]))
        param.setResult(None)

    @_t("PlayerSkinsPlugin._cover_loaded")
    def _cover_loaded(self, ctrl, param):
        if not ctrl.active:
            return
        mo, receiver = param.args[0], param.args[1]
        if mo is None or receiver is None:
            return
        ctrl.cover_loaded(mo, receiver)

    @_t("PlayerSkinsPlugin._no_rhythm")
    def _no_rhythm(self, ctrl, param):
        if not ctrl.active or ctrl.rhythm is None:
            return
        ctrl.rhythm.setActive(False)
        ctrl.rhythm.setAnimating(False)
        try:
            find_class(RHYTHM_TAP).setEnabled(False)
        except Exception:
            _dexc("PlayerSkinsPlugin._no_rhythm:L5616")
            pass

    @_t("PlayerSkinsPlugin._menu_flag")
    def _menu_flag(self, param):
        self.menu_for = param.thisObject

    @_t("PlayerSkinsPlugin._menu_show")
    def _menu_show(self, param):
        sheet = self.menu_for
        if sheet is None:
            return
        opts = param.thisObject
        scrim = jfield(ITEM_OPTIONS, "scrimView").get(opts)
        more = jfield(SHEET, "moreButton").get(sheet)
        if scrim is None or more is None or not scrim.equals(more):
            return
        self.menu_for = None
        ctrl = self.ctrl
        if ctrl is not None and (ctrl.closed or not ctrl.active or not ctrl.sheet.equals(sheet)):
            ctrl = None
        kinds = list(ctrl.skin.menu_items) if ctrl is not None else []
        if ctrl is not None and "dislike" not in ctrl.btn:
            wave = self.mywave()
            if wave is not None and getattr(wave, "active", False):
                kinds.insert(0, "dislike")
        timer = self.timer_enabled() or self.timer.active()
        if not kinds and not timer:
            return
        opts.addGap()
        icons = {"playlist": ("msg_add",), "speed": ("msg_speed_normal",), "order": ("player_new_shuffle",),
                 "lyrics": ("formatting_quote",), "dislike": ("msg_block", "msg_cancel")}
        for kind in kinds:
            def run(kind=kind):
                try:
                    opts.dismiss()
                except Exception:
                    _dexc("PlayerSkinsPlugin._menu_show.run:L5653")
                    pass
                ui(lambda: ctrl.menu_action(kind), 120)
            opts.add(res_id(*icons[kind]), T(kind), JRunnable(run))
        if timer:
            icon = res_id("msg_autodelete", "msg_timer", "msg_mute_period")
            rest = self.timer.remaining()

            def open_timer():
                try:
                    opts.dismiss()
                except Exception:
                    _dexc("PlayerSkinsPlugin._menu_show.open_timer:L5665")
                    pass
                ui(lambda: self.timer_menu(sheet, more), 150)
            if rest:
                opts.add(icon, T("timer"), rest, JRunnable(open_timer))
            else:
                opts.add(icon, T("timer"), JRunnable(open_timer))

    @_t("PlayerSkinsPlugin.timer_menu")
    def timer_menu(self, sheet, anchor):
        """Sleep timer choices in a menu of their own next to ⋮: a swipeback submenu's Back did not work there."""
        try:
            if as_bool(sheet.isDismissed()):
                return
            menu = call(sheet, SHEET, "makeMenu", anchor, False, True)
            self.fill_timer_menu(menu, menu.dismiss)
            menu.setGravity(5)
            menu.show()
        except Exception:
            log_exc("timer menu")

    @_t("PlayerSkinsPlugin.fill_timer_menu")
    def fill_timer_menu(self, opts, close):
        t = self.timer

        def choose(minutes):
            try:
                close()
            except Exception:
                _dexc("PlayerSkinsPlugin.fill_timer_menu.choose:L5694")
                pass
            t.set(minutes)
        if t.active():
            opts.add(0, T("timer_off"), t.remaining(), JRunnable(lambda: choose(0)))
        for m in SleepTimer.MINUTES:
            opts.add(0, SleepTimer.label(m), JRunnable(lambda m=m: choose(m)))
        opts.add(0, T("timer_track"), JRunnable(lambda: choose(-1)))

    @_t("PlayerSkinsPlugin._detached")
    def _detached(self, ctrl, param):
        if as_bool(ctrl.sheet.isDismissed()):
            ctrl.close()
            self.ctrl = None
            log("detached")

    # ---- playlists
    @_t("PlayerSkinsPlugin._playlists_page")
    def _playlists_page(self):
        pls = self.playlists.data if isinstance(self.playlists.data, list) else []
        rows = [
            Header(text=T("pl_cfg") % len(pls)),
            Text(text=T("pl_new"), icon="msg_add", accent=True, subtext=T("pl_new_sub"),
                 on_click=lambda v: ui(lambda: self.show_channel_picker(self._settings_activity(), on_added=self._refresh_settings))),
        ]
        if not pls:
            rows.append(Text(text=T("pl_empty")))
        for pl in pls:
            did = int(pl.get("did", 0))
            title = str(pl.get("title") or did)
            cnt = len(pl.get("tracks") or {})
            sub = (T("pl_tracks") % cnt) + " · " + T("pl_tap_remove")
            rows.append(Text(
                text=title,
                subtext=sub,
                icon="msg_channel",
                on_click=lambda v, did=did, title=title: self._remove_playlist(did, title),
            ))
        rows += self._catalog_rows()
        return rows

    def _catalog_rows(self):
        """Channels of the Music Library catalog, listed for reference under the plugin's own playlists."""
        ml = self.music_library()
        if ml is None or not hasattr(ml, "api_catalog"):
            return []
        try:
            cat = ml.api_catalog()
        except Exception:
            log_exc("music library catalog")
            return []
        if not cat:
            return []
        rows = [Header(text=T("pl_catalog") % len(cat))]
        for c in cat:
            n = int(c.get("count", -1))
            sub = (T("pl_tracks") % n) if n >= 0 else T("pl_catalog_loading")
            if c.get("u"):
                sub += " · @" + str(c["u"])
            rows.append(Text(text=str(c.get("title") or c.get("u") or ""), subtext=sub, icon="msg_channel"))
        return rows

    def _settings_activity(self):
        try:
            from client_utils import get_last_fragment
            frag = get_last_fragment()
            return frag.getParentActivity() if frag is not None else ApplicationLoader.applicationContext
        except Exception:
            return ApplicationLoader.applicationContext

    def _refresh_settings(self):
        try:
            from client_utils import get_last_fragment
            frag = get_last_fragment()
            if frag is not None and hasattr(frag, "rebuildAllFragments"):
                frag.rebuildAllFragments(True)
        except Exception:
            pass

    def _remove_playlist(self, did, title):
        if isinstance(self.playlists.data, list):
            self.playlists.data = [p for p in self.playlists.data if int(p.get("did", 0)) != int(did)]
            self.playlists.save_async()
        toast(T("pl_removed") % title)
        self._refresh_settings()

    @_t("PlayerSkinsPlugin.list_user_channels")
    def list_user_channels(self):
        out = []
        seen = set()
        try:
            from org.telegram.messenger import MessagesController, ChatObject
            acc = UserConfig.selectedAccount
            mc = MessagesController.getInstance(acc)
            dialogs = mc.getAllDialogs()
            n = int(dialogs.size()) if dialogs is not None else 0
            for i in range(n):
                d = dialogs.get(i)
                did = int(d.id)
                if did >= 0 or did in seen:
                    continue
                chat = mc.getChat(A.Long.valueOf(-did))
                if chat is None or not ChatObject.isChannel(chat) or bool(getattr(chat, "megagroup", False)):
                    continue
                try:
                    if not ChatObject.canPost(chat):
                        continue
                except Exception:
                    pass
                seen.add(did)
                out.append((did, str(chat.title or did)))
        except Exception:
            log_exc("list_user_channels")
        out.sort(key=lambda x: x[1].lower())
        return out

    @_t("PlayerSkinsPlugin.add_playlist")
    def add_playlist(self, did, title, on_added=None):
        if not isinstance(self.playlists.data, list):
            self.playlists.data = []
        if any(int(p.get("did", 0)) == did for p in self.playlists.data):
            toast(T("pl_exists"))
            return
        self.playlists.data.append({"did": did, "title": title, "tracks": {}})
        self.playlists.save_async()
        if on_added is not None:
            ui(on_added)

    @_t("PlayerSkinsPlugin.native_channel_picker")
    def native_channel_picker(self, on_added=None):
        """Telegram's own chat list in picker mode, channels only: the list holds the channels this account
        may post to (MessagesController.canAddToForward), a tap hands the channel straight back, no extra
        questions. Opened as a sheet, so it lands above the player. False if this app version can not."""
        try:
            from android.os import Bundle
            from org.telegram.ui import DialogsActivity
            from client_utils import get_last_fragment
            from org.telegram.messenger import MessagesController, ChatObject
            last = get_last_fragment()
            if last is None:
                return False
            args = Bundle()
            args.putBoolean("onlySelect", True)
            try:
                kind = int(DialogsActivity.DIALOGS_TYPE_START_ATTACH_BOT)
            except Exception:
                kind = 14
            args.putInt("dialogsType", kind)
            for key in ("allowUsers", "allowBots", "allowGroups", "allowMegagroups", "allowLegacyGroups"):
                args.putBoolean(key, False)
            args.putBoolean("allowChannels", True)
            args.putBoolean("checkCanWrite", True)
            args.putBoolean("allowGlobalSearch", False)
            args.putBoolean("resetDelegate", False)
            args.putBoolean("closeFragment", False)
            frag = DialogsActivity(args)
            plugin = self

            class _Pick(dynamic_proxy(find_class("org.telegram.ui.DialogsActivity$DialogsActivityDelegate"))):
                def didSelectDialogs(self, *a):
                    try:
                        fragment, dids = a[0], a[1]
                        key = dids.get(0) if dids is not None and int(dids.size()) > 0 else None
                        did = int(getattr(key, "dialogId", key)) if key is not None else 0
                        try:
                            fragment.finishFragment()
                        except Exception:
                            _dexc("picker finish")
                        if did >= 0:
                            return True
                        mc = MessagesController.getInstance(UserConfig.selectedAccount)
                        chat = mc.getChat(A.Long.valueOf(-did))
                        if chat is None or bool(getattr(chat, "megagroup", False)) or not ChatObject.canPost(chat):
                            toast(T("pl_no_channels"))
                            return True
                        plugin.add_playlist(did, str(chat.title or did), on_added)
                    except Exception:
                        log_exc("picker select")
                    return True
            self._picker_delegate = _Pick()
            frag.setDelegate(self._picker_delegate)
            try:
                last.showAsSheet(frag)
            except Exception:
                _dexc("picker as sheet")
                return False
            return True
        except Exception:
            log_exc("native channel picker")
            return False

    @_t("PlayerSkinsPlugin.show_channel_picker")
    def show_channel_picker(self, act, on_added=None):
        if self.native_channel_picker(on_added):
            return
        channels = self.list_user_channels()
        if not channels:
            toast(T("pl_no_channels"))
            return
        try:
            from org.telegram.ui.ActionBar import AlertDialog
            b = AlertDialog.Builder(act)
            b.setTitle(T("pl_pick_title"))
            labels = [title for _, title in channels]

            class _ItemClick(dynamic_proxy(find_class("android.content.DialogInterface$OnClickListener"))):
                def __init__(self, fn):
                    super().__init__()
                    self.fn = fn
                def onClick(self, dialog, which):
                    self.fn(int(which))
                    try:
                        dialog.dismiss()
                    except Exception:
                        pass

            def pick(idx):
                did, title = channels[idx]
                self.add_playlist(did, title, on_added)

            b.setItems(labels, _ItemClick(pick))
            b.setNegativeButton(T("close"), dialog_button(lambda: None))
            b.show()
        except Exception:
            log_exc("channel picker")

    @_t("PlayerSkinsPlugin._send_track_copy")
    def _send_track_copy(self, ctrl, mo, did):
        """Copies a music message to a playlist channel: through the open player, else through SendMessagesHelper."""
        if ctrl.actions is not None:
            try:
                ctrl.actions.forwardTo(mo, jlong(did), False)
                return True
            except Exception:
                log_exc("forward to playlist")
        return self._send_copy_direct(mo, did)

    def _send_copy_direct(self, mo, did):
        """SendMessagesHelper.sendMessage(ArrayList, long, ...) in whichever form this app version has."""
        try:
            from org.telegram.messenger import SendMessagesHelper
            from java.util import ArrayList
            smh = SendMessagesHelper.getInstance(UserConfig.selectedAccount)
            arr = ArrayList()
            arr.add(mo)
            peer = jlong(int(did))
            tries = (
                lambda: smh.sendMessage(arr, peer, True, False, True, jint(0), jlong(0)),
                lambda: smh.sendMessage(arr, peer, True, False, True, jint(0)),
                lambda: smh.sendMessage(arr, peer, True, False, True, jint(0), None, jint(-1), jlong(0)),
            )
            errors = []
            for fn in tries:
                try:
                    fn()
                    return True
                except Exception as e:
                    errors.append(str(e)[:120])
            log("send copy failed: " + " | ".join(errors))
        except Exception:
            log_exc("send copy direct")
        return False

    def remove_from_ml(self, ctrl, ml, mpl, cid, mid):
        try:
            res = ml.api_remove_track(mpl["id"], cid, mid)
        except Exception:
            log_exc("remove from music library")
            res = None
        if res == "removed":
            ctrl.bulletin(T("pl_track_removed") % mpl["name"])
        else:
            ctrl.bulletin(T("pl_remove_fail") % mpl["name"])
        return res

    def remove_from_playlist(self, ctrl, pl, mo, done):
        """Second tap on a channel playlist: deletes the track's copies from that channel."""
        mo, key = self.track_key(mo)
        if mo is None or key is None:
            return
        did = int(pl.get("did", 0))
        title = str(pl.get("title") or did)
        busy = self.__dict__.setdefault("_pl_busy", set())
        if did in busy:
            return
        busy.add(did)

        def finish(ok):
            busy.discard(did)
            if ok:
                (pl.get("tracks") or {}).pop(key, None)
                self.playlists.save_async()
                ctrl.bulletin(T("pl_track_removed") % title)
            else:
                ctrl.bulletin(T("pl_remove_fail") % title)
            try:
                done(ok)
            except Exception:
                log_exc("remove done")

        def delete_on_ui(mids):
            ok = True
            if mids:
                ok = self._delete_channel_msgs(did, mids)
            finish(ok)

        def bg():
            try:
                mids = self._find_track_msgs(did, mo, key)
            except Exception as e:
                log("remove from playlist: search failed: %s" % str(e)[:160])
                ui(lambda: finish(False))
                return
            ui(lambda: delete_on_ui(mids))
        threading.Thread(target=bg, name="PlayerSkins-remove", daemon=True).start()

    def _tl_call(self, req, timeout=15.0):
        from client_utils import send_request
        ev = threading.Event()
        box = {}

        def cb(res, err):
            box["r"] = res
            box["e"] = err
            ev.set()
        send_request(req, cb)
        if not ev.wait(timeout):
            raise RuntimeError("timeout")
        err = box.get("e")
        if err is not None:
            raise RuntimeError(str(getattr(err, "text", "") or "error"))
        return box.get("r")

    def _find_track_msgs(self, did, mo, key):
        """Ids of the messages in chat `did` that carry this track: same document, or same artist and title."""
        from org.telegram.tgnet import TLRPC
        from org.telegram.messenger import MessagesController, MessageObject
        acc = UserConfig.selectedAccount
        peer = MessagesController.getInstance(acc).getInputPeer(jlong(did))
        doc = mo.getDocument()
        doc_id = int(doc.id) if doc is not None else 0
        title = str(mo.getMusicTitle() or "").strip()

        def same(m):
            try:
                d = m.media.document
                if doc_id and d is not None and int(d.id) == doc_id:
                    return True
            except Exception:
                pass
            try:
                o = MessageObject(acc, m, False, False)
                k = str(o.getMusicAuthor() or "").strip().lower() + "|" + str(o.getMusicTitle() or "").strip().lower()
                return k == key
            except Exception:
                return False

        for q, pages in ((title, 1), ("", 5)):
            offset = 0
            found = []
            for _ in range(pages):
                req = TLRPC.TL_messages_search()
                req.peer = peer
                req.q = q
                req.filter = TLRPC.TL_inputMessagesFilterMusic()
                req.limit = 100
                req.offset_id = offset
                res = self._tl_call(req)
                msgs = []
                lst = res.messages
                for i in range(int(lst.size())):
                    msgs.append(lst.get(i))
                found += [int(m.id) for m in msgs if same(m)]
                if len(msgs) < 100:
                    break
                offset = min(int(m.id) for m in msgs)
            if found:
                return found
        return []

    def _delete_channel_msgs(self, did, mids):
        from org.telegram.messenger import MessagesController
        from java.lang import Integer
        from java.util import ArrayList
        mc = MessagesController.getInstance(UserConfig.selectedAccount)
        arr = ArrayList()
        for m in mids:
            arr.add(Integer(int(m)))
        tries = (
            lambda: mc.deleteMessages(arr, None, None, jlong(did), jint(0), True, jint(0)),
            lambda: mc.deleteMessages(arr, None, None, jlong(did), True, False),
            lambda: mc.deleteMessages(arr, None, None, jlong(did), True, jint(0)),
        )
        errors = []
        for fn in tries:
            try:
                fn()
                return True
            except Exception as e:
                errors.append(str(e)[:120])
        try:
            from org.telegram.tgnet import TLRPC
            req = TLRPC.TL_channels_deleteMessages()
            req.channel = mc.getInputChannel(jlong(-did))
            for m in mids:
                req.id.add(Integer(int(m)))
            threading.Thread(target=lambda: self._safe_tl(req), name="PlayerSkins-delete", daemon=True).start()
            return True
        except Exception as e:
            errors.append(str(e)[:120])
        log("delete from playlist failed: " + " | ".join(errors))
        return False

    def _safe_tl(self, req):
        try:
            self._tl_call(req)
        except Exception as e:
            log("delete request: %s" % str(e)[:160])

    @_t("PlayerSkinsPlugin.add_to_playlist")
    def add_to_playlist(self, ctrl, pl, mo=None):
        mo, key = self.track_key(mo)
        if mo is None or key is None:
            return False
        if ctrl.noforwards():
            ctrl.bulletin(T("protected"))
            return False
        did = int(pl.get("did", 0))
        title = str(pl.get("title") or did)
        tracks = pl.setdefault("tracks", {})
        if key in tracks:
            ctrl.bulletin(T("pl_already") % title)
            return True
        try:
            if not self._send_track_copy(ctrl, mo, did):
                ctrl.bulletin(T("pl_fail") % title)
                return False
            tracks[key] = int(time.time())
            self.playlists.save_async()
            ctrl.bulletin(T("pl_added") % title)
            return True
        except Exception:
            log_exc("add to playlist")
            return False

    @_t("PlayerSkinsPlugin.show_playlist_sheet")
    def show_playlist_sheet(self, ctrl, mo=None, style=None, colors=None):
        own_mo = mo
        mo, key = self.track_key(mo)
        if mo is None:
            return
        act = ctrl.activity()
        style = self.style() if style is None else style
        pal = ctrl.pal or {}
        is_ya = (style == STYLE_YANDEX)
        is_sc = (style == STYLE_SOUNDCLOUD)
        is_dark = bool(pal.get("dark", True)) if is_ya else True
        bg_col = pal.get("surface", rgb(0x1C1C1E)) if is_ya else (rgb(0x121212) if is_sc else rgb(0x181818))
        fg_col = pal.get("text", WHITE) if is_ya else WHITE
        sub_col = pal.get("text2", with_alpha(fg_col, 0.65)) if is_ya else with_alpha(WHITE, 0.65)
        box_col = (rgb(0x2C2C2E) if is_dark else rgb(0xEFEFF4)) if is_ya else rgb(0x282828)
        accent_col = rgb(0xFFCC00) if is_ya else (rgb(0xFF5500) if is_sc else rgb(0x1ED760))
        fav_col = rgb(0xFF4E33) if is_ya else (rgb(0xFF5500) if is_sc else rgb(0x5E4AE3))
        fav_title = T("pl_ya_fav") if is_ya else T("pl_liked")
        new_title = T("pl_ya_new") if is_ya else (T("pl_sc_new") if is_sc else T("pl_new"))
        check_ink = None
        if colors:
            bg_col = colors.get("bg", bg_col)
            fg_col = colors.get("fg", fg_col)
            sub_col = colors.get("sub", sub_col)
            box_col = colors.get("box", box_col)
            accent_col = colors.get("accent", accent_col)
            check_ink = colors.get("ink")
        try:
            from org.telegram.ui.ActionBar import BottomSheet
            from android.widget import ScrollView
            sheet = BottomSheet(act, False)
            if hasattr(ctrl, "bind_sheet"):
                ctrl.bind_sheet(sheet)
            root = A.LinearLayout(act)
            root.setOrientation(1)
            root.setPadding(0, P(10), 0, P(18))
            root.setBackground(round_bg(bg_col, radii=[P(18), P(18), P(18), P(18), 0, 0, 0, 0]))

            handle_wrap = A.FrameLayout(act)
            handle = A.View(act)
            handle.setBackground(round_bg(with_alpha(fg_col, 0.25), radius=P(2)))
            handle_wrap.addView(handle, flp(P(36), P(4), 17))
            root.addView(handle_wrap, A.LinearLayout.LayoutParams(-1, P(14)))

            def open_new_pl():
                sheet.dismiss()
                ui(lambda: self.show_channel_picker(act, on_added=lambda: self.show_playlist_sheet(ctrl, own_mo, style, colors)), 150)

            if is_ya:
                htitle = A.TextView(act)
                htitle.setText(T("pl_ya_title"))
                htitle.setTextSize(SP, F(20))
                htitle.setTypeface(ctrl.font(700))
                htitle.setTextColor(jint(fg_col))
                htitle.setGravity(17)
                htitle.setPadding(P(20), P(8), P(20), P(12))
                root.addView(htitle, A.LinearLayout.LayoutParams(-1, -2))
            elif is_sc:
                hdr = A.LinearLayout(act)
                hdr.setOrientation(0)
                hdr.setGravity(21)
                hdr.setPadding(P(20), P(6), P(16), P(10))
                done_btn = A.TextView(act)
                done_btn.setText(T("pl_done"))
                done_btn.setTextSize(SP, F(13))
                done_btn.setTypeface(ctrl.font(700))
                done_btn.setTextColor(jint(BLACK))
                done_btn.setPadding(P(16), P(7), P(16), P(7))
                done_btn.setBackground(round_bg(WHITE, radius=P(16)))
                done_btn.setOnClickListener(on_click(lambda: sheet.dismiss()))
                hdr.addView(done_btn, A.LinearLayout.LayoutParams(-2, -2))
                root.addView(hdr, A.LinearLayout.LayoutParams(-1, -2))
            else:
                hdr = A.LinearLayout(act)
                hdr.setOrientation(0)
                hdr.setGravity(16)
                hdr.setPadding(P(20), P(8), P(16), P(12))
                htitle = A.TextView(act)
                htitle.setText(T("pl_title"))
                htitle.setTextSize(SP, F(19))
                htitle.setTypeface(ctrl.font(700))
                htitle.setTextColor(jint(fg_col))
                hdr.addView(htitle, A.LinearLayout.LayoutParams(0, -2, F(1.0)))
                new_btn = A.TextView(act)
                new_btn.setText(T("pl_new"))
                new_btn.setTextSize(SP, F(13.5))
                new_btn.setTypeface(ctrl.font(700))
                new_btn.setTextColor(jint(accent_col))
                new_btn.setPadding(P(8), P(6), P(4), P(6))
                new_btn.setOnClickListener(on_click(open_new_pl))
                hdr.addView(new_btn, A.LinearLayout.LayoutParams(-2, -2))
                root.addView(hdr, A.LinearLayout.LayoutParams(-1, -2))

            sv = ScrollView(act)
            sv.setVerticalScrollBarEnabled(False)
            lst = A.LinearLayout(act)
            lst.setOrientation(1)
            sv.addView(lst, flp(-1, -2))
            root.addView(sv, A.LinearLayout.LayoutParams(-1, -2))

            def make_row(icon_name, icon_bg, icon_tint, title_txt, sub_txt, checked, on_tap):
                row = A.LinearLayout(act)
                row.setOrientation(0)
                row.setGravity(16)
                row.setPadding(P(20), P(9), P(20), P(9))

                box = A.FrameLayout(act)
                box.setBackground(round_bg(icon_bg, radius=P(8 if is_ya else 6)))
                iv = A.ImageView(act)
                iv.setScaleType(A.ImageView.ScaleType.CENTER)
                iv.setImageBitmap(icon_bitmap(icon_name, P(22), icon_tint))
                box.addView(iv, flp(P(46), P(46), 17))
                row.addView(box, A.LinearLayout.LayoutParams(P(46), P(46)))

                col = A.LinearLayout(act)
                col.setOrientation(1)
                col.setPadding(P(14), 0, P(12), 0)
                t1 = A.TextView(act)
                t1.setText(title_txt)
                t1.setTextSize(SP, F(15.5))
                t1.setTypeface(ctrl.font(600 if is_ya else 700))
                t1.setTextColor(jint(fg_col))
                t1.setSingleLine(True)
                col.addView(t1, A.LinearLayout.LayoutParams(-1, -2))
                t2 = None
                if sub_txt is not None:
                    t2 = A.TextView(act)
                    t2.setText(sub_txt)
                    t2.setTextSize(SP, F(12.5))
                    t2.setTypeface(ctrl.font(400))
                    t2.setTextColor(jint(sub_col))
                    t2.setSingleLine(True)
                    col.addView(t2, A.LinearLayout.LayoutParams(-1, -2))
                row.addView(col, A.LinearLayout.LayoutParams(0, -2, F(1.0)))

                mark = A.ImageView(act)
                mark.setScaleType(A.ImageView.ScaleType.CENTER)
                def set_checked(is_on):
                    if is_on is None:
                        mark.setVisibility(GONE)
                        return
                    mark.setVisibility(VISIBLE)
                    if is_on:
                        mark.setImageBitmap(icon_bitmap("check_circle", P(26), accent_col, check_ink))
                    else:
                        mark.setImageBitmap(icon_bitmap("plus_circle" if not is_ya else "plus_circle", P(26), with_alpha(fg_col, 0.7)))
                set_checked(checked)
                row.addView(mark, A.LinearLayout.LayoutParams(P(32), P(32)))
                row.setOnClickListener(on_click(lambda: on_tap(set_checked, t2)))
                return row

            def on_liked_tap(set_checked, sub_tv):
                self.toggle_like(ctrl, own_mo)
                ui(ctrl.update_state, 50)
                now_liked = self.is_liked(own_mo)
                set_checked(now_liked)
                if sub_tv is not None:
                    sub_tv.setText(T("pl_liked_sub_on") if now_liked else T("pl_liked_sub_off"))

            def add_new_row():
                lst.addView(make_row(
                    "plus_circle", box_col, fg_col, new_title,
                    None if (is_ya or is_sc) else T("pl_new_sub"),
                    None, lambda sc, st: open_new_pl()
                ))

            if is_ya or is_sc:
                add_new_row()

            liked_now = self.is_liked(own_mo)
            lst.addView(make_row(
                "heart", fav_col, WHITE, fav_title,
                None if (is_ya or is_sc) else (T("pl_liked_sub_on") if liked_now else T("pl_liked_sub_off")),
                liked_now, on_liked_tap
            ))

            pls = self.playlists.data if isinstance(self.playlists.data, list) else []
            for pl in pls:
                tracks = pl.get("tracks") or {}
                in_pl = key in tracks
                def on_pl_tap(set_checked, sub_tv, pl=pl):
                    if key in (pl.get("tracks") or {}):
                        def removed(ok, pl=pl, set_checked=set_checked, sub_tv=sub_tv):
                            if ok:
                                set_checked(False)
                                if sub_tv is not None:
                                    sub_tv.setText(T("pl_tracks") % len(pl.get("tracks") or {}))
                        self.remove_from_playlist(ctrl, pl, own_mo, removed)
                        return
                    if self.add_to_playlist(ctrl, pl, own_mo):
                        set_checked(True)
                        if sub_tv is not None:
                            sub_tv.setText(T("pl_tracks") % len(pl.get("tracks") or {}))
                lst.addView(make_row(
                    "queue", box_col, fg_col, str(pl.get("title") or pl.get("did")),
                    None if is_ya else (T("pl_tracks") % len(tracks)),
                    in_pl, on_pl_tap
                ))

            ml = self.music_library()
            if ml is not None:
                try:
                    ml_lists = ml.api_lists()
                except Exception:
                    ml_lists = []
                cid, mid = self._ml_ids(mo)
                for mpl in ml_lists:
                    try:
                        has = bool(cid) and bool(ml.api_has_track(mpl["id"], cid, mid))
                    except Exception:
                        has = False
                    count = {"n": len(mpl.get("tracks") or [])}

                    def on_ml_tap(set_checked, sub_tv, mpl=mpl, count=count):
                        try:
                            now_has = bool(cid) and bool(ml.api_has_track(mpl["id"], cid, mid))
                        except Exception:
                            now_has = False
                        if now_has and hasattr(ml, "api_remove_track"):
                            if self.remove_from_ml(ctrl, ml, mpl, cid, mid) == "removed":
                                set_checked(False)
                                count["n"] = max(0, count["n"] - 1)
                                if sub_tv is not None:
                                    sub_tv.setText(T("pl_ml_sub") % count["n"])
                            return
                        res = self.add_to_ml(ctrl, ml, mpl, own_mo)
                        if res in ("added", "exists"):
                            set_checked(True)
                        if res == "added":
                            count["n"] += 1
                            if sub_tv is not None:
                                sub_tv.setText(T("pl_ml_sub") % count["n"])
                    lst.addView(make_row(
                        "note", box_col, fg_col, str(mpl.get("name") or ""),
                        None if is_ya else (T("pl_ml_sub") % count["n"]),
                        has, on_ml_tap
                    ))

            if not (is_ya or is_sc):
                add_new_row()

            sheet.setCustomView(root)
            sheet.show()
        except Exception:
            log_exc("playlist sheet")

    # ---- likes
    @_t("PlayerSkinsPlugin.mywave")
    def mywave(self):
        """The running My Wave plugin instance, if that plugin is installed and enabled."""
        try:
            inst = self.mywave_inst
            if inst is not None:
                ev = getattr(inst, "_stop_ev", None)
                if ev is not None and not ev.is_set():
                    return inst
                self.mywave_inst = None
            now = time.time()
            if now - self.mywave_miss_at < 5.0:
                return None
            self.mywave_miss_at = now
            module = sys.modules.get("my_wave")
            if module is None:
                for mod in list(sys.modules.values()):
                    if getattr(mod, "__id__", None) == "my_wave":
                        module = mod
                        break
            cls = getattr(module, "MyWavePlugin", None) if module is not None else None
            if cls is None:
                return None
            if now - self.mywave_gc_at < 30.0:
                return None
            self.mywave_gc_at = now
            import gc
            for obj in gc.get_referrers(cls):
                if type(obj) is cls and hasattr(obj, "profile") and hasattr(obj, "action_like"):
                    ev = getattr(obj, "_stop_ev", None)
                    if ev is not None and not ev.is_set():
                        self.mywave_inst = obj
                        self.mywave_mod = module
                        self.mywave_gc_at = 0.0
                        return obj
        except Exception:
            log_exc("mywave lookup")
        return None

    def _is_playing(self, mo):
        cur = playing()
        if cur is None or mo is None:
            return False
        try:
            return int(cur.getDialogId()) == int(mo.getDialogId()) and int(cur.getId()) == int(mo.getId())
        except Exception:
            return False

    def api_save_sheet(self, act, mo, notify=None):
        """«Save to» sheet for any music message, used by Music Library's «+»."""
        if mo is None or act is None:
            return False
        try:
            self.show_playlist_sheet(_LiteCtrl(self, act, mo, notify), mo, STYLE_SPOTIFY, theme_sheet_colors())
            return True
        except Exception:
            log_exc("api save sheet")
            return False

    @_t("PlayerSkinsPlugin.music_library")
    def music_library(self):
        try:
            inst = self.ml_inst
            if inst is not None:
                if inst.api_alive():
                    return inst
                self.ml_inst = None
            now = time.time()
            if now - self.ml_miss_at < 5.0:
                return None
            self.ml_miss_at = now
            module = next((m for m in list(sys.modules.values()) if getattr(m, "__id__", None) == "music_library"), None)
            cls = getattr(module, "MusicLibraryPlugin", None) if module is not None else None
            if cls is None:
                return None
            import gc
            for obj in gc.get_referrers(cls):
                if type(obj) is cls and hasattr(obj, "api_lists"):
                    try:
                        if obj.api_alive():
                            self.ml_inst = obj
                            return obj
                    except Exception:
                        pass
        except Exception:
            log_exc("music library lookup")
        return None

    def _ml_ids(self, mo):
        try:
            did = int(mo.getDialogId())
            if did >= 0:
                return 0, 0
            from org.telegram.messenger import MessagesController, ChatObject
            chat = MessagesController.getInstance(UserConfig.selectedAccount).getChat(A.Long.valueOf(-did))
            if chat is None or not ChatObject.isChannel(chat):
                return 0, 0
            return -did, int(mo.getId())
        except Exception:
            return 0, 0

    @_t("PlayerSkinsPlugin.add_to_ml")
    def add_to_ml(self, ctrl, ml, mpl, mo=None):
        mo = mo if mo is not None else playing()
        cid, mid = self._ml_ids(mo) if mo is not None else (0, 0)
        if not cid:
            ctrl.bulletin(T("pl_ml_channel_only"))
            return None
        u = ""
        try:
            from org.telegram.messenger import MessagesController, ChatObject
            chat = MessagesController.getInstance(UserConfig.selectedAccount).getChat(A.Long.valueOf(cid))
            u = str(ChatObject.getPublicUsername(chat) or "") if chat is not None else ""
        except Exception:
            u = ""
        try:
            dur = int(float(mo.getDuration()))
        except Exception:
            dur = 0
        track = {"u": u or "c%d" % cid, "c": cid, "m": mid, "a": str(mo.getMusicAuthor() or ""),
                 "t": str(mo.getMusicTitle() or ""), "d": dur}
        try:
            res = ml.api_add_track(mpl["id"], track)
        except Exception:
            log_exc("add to music library")
            return None
        if res == "added":
            ctrl.bulletin(T("pl_added") % mpl["name"])
        elif res == "exists":
            ctrl.bulletin(T("pl_already") % mpl["name"])
        return res

    @_t("PlayerSkinsPlugin.track_key")
    def track_key(self, mo=None):
        mo = mo if mo is not None else playing()
        if mo is None:
            return None, None
        title = str(mo.getMusicTitle() or "")
        artist = str(mo.getMusicAuthor() or "")
        return mo, (artist.strip().lower() + "|" + title.strip().lower())

    @_t("PlayerSkinsPlugin.is_liked")
    def is_liked(self, mo=None):
        try:
            mo, key = self.track_key(mo)
            if mo is None:
                return False
            wave = self.mywave()
            if wave is not None:
                module = getattr(self, "mywave_mod", None) or sys.modules.get(type(wave).__module__)
                tk = module.track_key(str(mo.getMusicAuthor() or ""), str(mo.getMusicTitle() or ""))
                return bool(wave.profile.is_liked(tk))
            return key in self.likes.data
        except Exception:
            log_exc("is_liked")
            return False

    @_t("PlayerSkinsPlugin.is_saved")
    def is_saved(self):
        _, key = self.track_key()
        return key is not None and key in self.saved.data

    @_t("PlayerSkinsPlugin.mark_saved")
    def mark_saved(self):
        _, key = self.track_key()
        if key is not None:
            self.saved.data[key] = int(time.time())
            self.saved.save_async()

    @_t("PlayerSkinsPlugin.toggle_like")
    def toggle_like(self, ctrl, mo=None):
        other = mo is not None and not self._is_playing(mo)
        mo, key = self.track_key(mo)
        if mo is None:
            return
        wave = self.mywave()
        if wave is not None and not other:
            wave.action_like()
            return
        if wave is not None and hasattr(wave, "api_toggle_like"):
            wave.api_toggle_like(str(mo.getMusicAuthor() or ""), str(mo.getMusicTitle() or ""))
            return
        if key in self.likes.data:
            del self.likes.data[key]
            ctrl.bulletin(T("unliked"))
        else:
            self.likes.data[key] = int(time.time())
            saved = False
            try:
                if not ctrl.noforwards():
                    me = int(UserConfig.getInstance(UserConfig.selectedAccount).getClientUserId())
                    if ctrl.actions is not None and not other:
                        ctrl.actions.forwardTo(mo, jlong(me), False)
                        saved = True
                    else:
                        saved = self._send_track_copy(ctrl, mo, me)
            except Exception:
                log_exc("save to saved messages")
            ctrl.bulletin(T("saved") if saved else T("liked"))
        self.likes.save_async()

    @_t("PlayerSkinsPlugin.dislike")
    def dislike(self, ctrl):
        wave = self.mywave()
        if wave is not None:
            wave.action_dislike()
        else:
            ctrl.bulletin(T("no_wave"))

    # ---- waveform
    @_t("PlayerSkinsPlugin.request_wave")
    def request_wave(self, ctrl, mo):
        try:
            title = str(mo.getMusicTitle() or "")
            artist = str(mo.getMusicAuthor() or "")
            key = "%s|%s|%d|%d" % (artist, title, int(float(mo.getDuration())), WAVE_BINS)
            cached = self.waves.data.get(key)
            if cached:
                ctrl.wave.set_wave([v / 100.0 for v in cached])
                return
            ctrl.wave.set_wave(fake_wave(key))
            if not bool(self.get_setting("real_wave", True)) or key in self.wave_jobs:
                return
            path = None
            f = find_class(PLAYER_ACTIONS).getLocalFile(mo)
            if f is not None and bool(f.exists()) and int(f.length()) > 0:
                size = int(mo.getSize())
                if size <= 0 or int(f.length()) >= size:
                    path = str(f.getAbsolutePath())
            if path is None:
                return
            self.wave_jobs.add(key)
            track_id = ctrl.track_id
            _DThread(target=self._wave_job, args=(key, path, track_id), name="PlayerSkins-wave", daemon=True).start()
        except Exception:
            log_exc("request wave")

    @_t("PlayerSkinsPlugin._wave_job")
    def _wave_job(self, key, path, track_id):
        try:
            started = time.time()
            vals = decode_wave(path)
            self.waves.data[key] = [int(v * 100) for v in vals]
            if len(self.waves.data) > 300:
                for old in list(self.waves.data.keys())[:60]:
                    self.waves.data.pop(old, None)
            self.waves.save()
            log("waveform ready in %.1fs" % (time.time() - started))

            def apply():
                ctrl = self.ctrl
                if ctrl is not None and not ctrl.closed and ctrl.track_id == track_id and ctrl.wave is not None:
                    ctrl.wave.set_wave(vals)
            ui(apply)
        except Exception:
            log_exc("wave decode")
        finally:
            self.wave_jobs.discard(key)

    # ---- mini player
    @_t("PlayerSkinsPlugin.mini_on")
    def mini_on(self):
        return self.style() in SKIN_STYLES and self.per_style("mini")

    @_t("PlayerSkinsPlugin.mini_palette")
    def mini_palette(self, helper):
        A.init()
        style = self.style()
        stats = None
        try:
            mo = get_private_field(helper, "boundMessage")
            if mo is not None:
                stats = self.stats.get(msg_key(mo))
                if stats is None:
                    cover = get_private_field(helper, "coverView")
                    receiver = cover.getCurrentReceiver() if cover is not None else None
                    bmp = receiver.getBitmap() if receiver is not None else None
                    if bmp is not None and not as_bool(bmp.isRecycled()):
                        stats = cover_stats(bmp)
                        self.stats[msg_key(mo)] = stats
        except Exception:
            log_exc("mini stats")
        skin = make_skin(style, None)
        dark = True if skin.always_dark else self.is_dark()
        pal = skin.palette(stats, dark)
        if style == STYLE_SPOTIFY:
            surface = mix(pal["card"], BLACK, 0.25)
            line = WHITE
        elif style == STYLE_SOUNDCLOUD:
            surface = rgb(0x1A1A1A)
            line = pal["accent"]
        else:
            surface = pal["background"]
            line = pal["fill"]
        return {"surface": surface, "title": pal["text"], "sub": pal["text2"], "icon": pal.get("icon_main", pal["icon"]),
                "line": line, "track": pal["track"], "style": style}

    @_t("PlayerSkinsPlugin.mini_flag")
    def mini_flag(self):
        """mini_on(), read at most once a second: setSurfaceColor runs on every frame of a colour animation."""
        now = time.time()
        if self.mini_enabled is None or now - self.mini_checked > 1.0:
            self.mini_enabled = self.mini_on()
            self.mini_checked = now
        return self.mini_enabled

    @_t("PlayerSkinsPlugin.mini_entry")
    def mini_entry(self, helper, create):
        """The line of this mini player. Lines of panels that left the screen are dropped only when there are
        many of them, so a chat further back in the stack keeps its line and gets it cleaned up on unload."""
        found = None
        for ln in self.mini_lines:
            if ln.helper.equals(helper):
                found = ln
                break
        if found is None and create:
            host = get_private_field(helper, "host")
            if host is None:
                return None
            if len(self.mini_lines) >= MINI_KEEP:
                keep = []
                for ln in self.mini_lines:
                    try:
                        attached = bool(ln.host.isAttachedToWindow())
                    except Exception:
                        _dexc("PlayerSkinsPlugin.mini_entry:attached")
                        attached = False
                    if attached:
                        keep.append(ln)
                    else:
                        ln.stop()
                self.mini_lines = keep
            found = _MiniLine(self, helper, host)
            self.mini_lines.append(found)
        return found

    @_t("PlayerSkinsPlugin.mini_ring")
    def mini_ring(self, helper, host, hide):
        """exteraGram's wavy ring around the play button, made transparent while the line is shown. Its own
        drawing goes on in Java: a colour filter survives the setColor it does on every frame."""
        try:
            paint = jfield(MINI, "ringPaint").get(helper)
            if paint is None:
                return
            if hide:
                if self.ring_filter is None:
                    self.ring_filter = A.PorterDuffColorFilter(jint(0), A.PorterDuff.Mode.SRC)
                paint.setColorFilter(self.ring_filter)
            else:
                paint.setColorFilter(None)
            if host is not None:
                host.invalidate()
        except Exception:
            log_exc("mini ring")

    @_t("PlayerSkinsPlugin.mini_sync")
    def mini_sync(self, helper, pal=None, enabled=None):
        """Shows the line in the skin's colours and starts it, or gives the panel its stock look back."""
        if enabled is None:
            enabled = self.mini_on()
        self.mini_enabled = enabled
        self.mini_checked = time.time()
        active = enabled and bool(jfield(MINI, "active").getBoolean(helper))
        ln = self.mini_entry(helper, active)
        if ln is None:
            return
        if not active:
            if ln.on:
                ln.hide()
                self.mini_ring(helper, ln.host, False)
            return
        if pal is None:
            if self.mini_cur is None:
                self.mini_cur = self.mini_palette(helper)
            pal = self.mini_cur
        ln.show(pal)
        self.mini_ring(helper, ln.host, True)
        ln.start()

    @_t("PlayerSkinsPlugin.mini_release")
    def mini_release(self):
        """Plugin unload: every line leaves its panel and the rings come back."""
        self.mini_gen += 1
        lines, self.mini_lines = self.mini_lines, []

        def run():
            for ln in lines:
                try:
                    ln.remove()
                except Exception:
                    log_exc("mini release")
        ui(run)

    @_t("PlayerSkinsPlugin._mini_colors")
    def _mini_colors(self, param):
        helper = param.thisObject
        enabled = self.mini_on()
        if not enabled or not bool(jfield(MINI, "active").getBoolean(helper)):
            self.mini_sync(helper, enabled=enabled)
            return
        pal = self.mini_palette(helper)
        self.mini_cur = pal
        skin_key = make_skin(pal["style"], None).FONT
        for field, color, weight in (("titleView", pal["title"], 700), ("subtitleView", pal["sub"], 400)):
            sw = get_private_field(helper, field)
            if sw is None:
                continue
            tf = self.fonts.get(skin_key, weight, self.fonts_enabled())
            for tv in (sw.getTextView(), sw.getNextTextView()):
                if tv is not None:
                    tv.setTextColor(jint(color))
                    tv.setTypeface(tf)
        flt = color_filter(pal["icon"])
        for field in ("prevButton", "nextIcon", "closeIcon"):
            view = get_private_field(helper, field)
            if view is not None:
                view.setColorFilter(flt)
        ppd = get_private_field(helper, "playPauseDrawable")
        if ppd is not None:
            ppd.setColor(jint(pal["icon"]))
        for field in ("prevBackground", "playBackground", "nextBackground"):
            d = get_private_field(helper, field)
            if d is not None:
                d.setColors(jint(pal["icon"]), 0)
        surface = get_private_field(helper, "surfaceView")
        if surface is not None:
            surface.setBackgroundColor(jint(pal["surface"]))
        host = get_private_field(helper, "host")
        if host is not None:
            host.invalidate()
        self.mini_sync(helper, pal, enabled)

    @_t("PlayerSkinsPlugin._mini_surface")
    def _mini_surface(self, param):
        if not self.mini_flag():
            return
        helper = param.thisObject
        if not bool(jfield(MINI, "active").getBoolean(helper)):
            return
        # The arguments of the original call are never changed: a Python int would reach Java as a Long
        # and crash the app. The method is done here instead and the original is skipped.
        if self.mini_cur is None:
            self.mini_cur = self.mini_palette(helper)
        color = self.mini_cur["surface"]
        jfield(MINI, "surfaceColor").setInt(helper, jint(color))
        view = get_private_field(helper, "surfaceView")
        if view is not None:
            view.setBackgroundColor(jint(color))
        param.setResult(None)

    @_t("PlayerSkinsPlugin._mini_bind")
    def _mini_bind(self, param):
        """Play, pause, a new track or the panel coming back on screen: the line catches up and moves on."""
        self.mini_sync(param.thisObject)

    @_t("PlayerSkinsPlugin._mini_style")
    def _mini_style(self, param):
        """The panel turned into a call or location bar (or back into the player)."""
        self.mini_sync(param.thisObject)
