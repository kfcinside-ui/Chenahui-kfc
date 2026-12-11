import hashlib
import json
import math
import os
import queue
import random
import re
import sys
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
from mwave.core import *
from mwave.storage import *
from mwave.net import *
from mwave.engine import *
from mwave.tg import *
from mwave.hooks import *
from mwave.panel import *
from mwave.screen import *
from mwave.bits import *

__id__ = "my_wave"


class MyWavePlugin(BasePlugin):
    def on_plugin_load(self):
        self._shutdown_threads()
        try:
            if sys.getswitchinterval() > 0.002:
                sys.setswitchinterval(0.002)
        except Exception:
            pass
        _DEBUG["on"] = bool(self.get_setting("debug", False))
        _DEBUG["logger"] = getattr(self, "logger", None)
        self.data_dir = os.path.join(get_plugins_dir(), "my_wave_data")
        try:
            ensure_dir_exists(self.data_dir)
        except Exception:
            os.makedirs(self.data_dir, exist_ok=True)
        self.f_catalog = JsonFile(os.path.join(self.data_dir, "catalog.json"), {}).load()
        self.f_profile = JsonFile(os.path.join(self.data_dir, "profile.json"), {}).load()
        self.f_cache = JsonFile(os.path.join(self.data_dir, "cache.json"), {}).load()
        self.f_genres = JsonFile(os.path.join(self.data_dir, "genres.json"), {}).load()
        self.f_moods = JsonFile(os.path.join(self.data_dir, "moods.json"), {}).load()
        self.f_vibes = JsonFile(os.path.join(self.data_dir, "vibes.json"), {}).load()
        self.catalog = Catalog(self.f_catalog)
        self.profile = Profile(self.f_profile)
        self.lastfm = LastFm(self.get_setting)
        self.deezer = Deezer()
        self.yandex = Yandex()
        self.itunes = ITunes()
        self.sim = Similarity(self.f_cache, self.lastfm, self.deezer, self._deezer_on)
        self.genres = TrackGenres(self.f_genres)
        self.moods = MoodBook(self.f_moods)
        self.engine = WaveEngine(self.catalog, self.profile, self.sim, self.get_setting, self.genres, self.moods)
        self.vibes = VibeBook(self.f_vibes)
        self._photo_bmps = {}
        self._photo_wait = {}
        try:
            self.engine.migrate_profile()
        except Exception:
            wlog_exc("migrate")
        self.tg = TgApi()
        self.wave_q = TaskRunner("wave")
        self.index_q = TaskRunner("index")
        self.net_q = TaskRunner("net")
        self.genre_q = TaskRunner("genre")
        self.photo_q = TaskRunner("photo")
        for runner in (self.wave_q, self.index_q, self.net_q, self.genre_q, self.photo_q):
            runner.start()
        self.active = False
        self.timeline = []
        self.ptr = -1
        self.tentative = []
        self.wave_acc = 0
        self.play_when_ready = False
        self.tracks_in_session = 0
        self.cur = None
        self.cur_lock = threading.RLock()
        self._final_key = None
        self._last_music_ts = time.time()
        self.alerts = []
        self.hook_status = {}
        self.hook_status["Ассеты"] = asset_check()
        self.index_state = {}
        self.genre_progress = (0, 0)
        self.mood_wait = 150.0
        self._mood_retry_at = 0.0
        self._panel = None
        self._bar = None
        self._btns = None
        self._genre_retry_at = 0.0
        self._index_retry_at = 0.0
        self._refill_tries = 0
        self._wait_by_stop = False
        self._mode_gen = 0
        self._settings_ts = 0.0
        self._m3_last = None
        self._getmsg_retry_at = 0.0
        self._getmsg_status = "ещё не вызывался"
        self._install_hooks()
        self._install_menus()
        self._stop_ev = threading.Event()
        self._ticker = threading.Thread(target=self._tick_loop, name="MyWave-tick", daemon=True)
        self._ticker.start()
        preload_assets(WAVE_ASSETS)
        self._fg = True
        ui(self._tab_watch_start, 1200)
        ui(lambda: self._vibes_kick(), 15000)
        wlog("загружен, треков в каталоге: %d, каналов: %d" % (len(self.catalog.items), len(self.catalog.channels)))
        if not self.get_setting("setup_shown", False):
            self._onboard_tries = 0
            ui(self._onboard_try, 2500)
    def _onboard_try(self):
        if self.get_setting("setup_shown", False):
            return
        if self._activity() is None:
            self._onboard_tries += 1
            if self._onboard_tries < 20:
                ui(self._onboard_try, 3000)
            return
        self.set_setting("setup_shown", True)
        self._md3_notice()
    def _md3_notice(self):
        self._md3_opened = False
        try:
            from org.telegram.messenger import R as R_tg
            BulletinHelper.show_with_button(tl("«Моя волна» работает только с MD3-плеером exteraGram"), R_tg.raw.info,
                                            tl("Включить"), lambda *a: ui(self._md3_from_notice))
        except Exception:
            wlog_exc("md3 notice")
        ui(self._setup_after_notice, 4500)
    def _setup_after_notice(self):
        if not self._md3_opened:
            self.ui_quick_setup()
    def _md3_from_notice(self):
        self._md3_opened = True
        self._md3_before = get_last_fragment()
        self._md3_frag = None
        self._md3_wait = 0
        self.open_md3()
        ui(self._md3_wait_back, 1200)
    def _md3_wait_back(self):
        frag = get_last_fragment()
        before = self._md3_before
        self._md3_wait += 1
        if self._md3_frag is None:
            self._md3_frag = frag
            if frag is None or before is None or frag.equals(before):
                ui(self.ui_quick_setup, 400)
                return
        back = frag is not None and before is not None and frag.equals(before)
        if back or self._md3_wait > 180:
            ui(self.ui_quick_setup, 400)
            return
        ui(self._md3_wait_back, 1000)
    def open_md3(self, *args):
        act = self._activity()
        try:
            from org.telegram.messenger.browser import Browser
            if act is not None:
                Browser.openUrl(act, MD3_URL)
                return
        except Exception:
            wlog_exc("md3 link")
        try:
            self._open_url(MD3_URL)
        except Exception:
            wlog_exc("md3 link intent")
            toast_err(tl("Не удалось открыть настройку MD3"))
    def ui_quick_setup(self, *args):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title(tl("Моя волна: быстрая настройка"))
        b.set_message(tl("Шаг 1 из 3. Откуда брать музыку?\n\n"
                      "Волна играет треки из ваших источников и учится на прослушиваниях. "
                      "Источники можно добавить и позже в настройках или через ⋮ внутри канала."))
        def saved(bld, w):
            bld.dismiss()
            self.add_saved()
            ui(self._setup_lfm, 600)
        def channel(bld, w):
            bld.dismiss()
            ui(lambda: self.ui_add_channel_dialog(after=self._setup_lfm))
        b.set_positive_button(tl("Избранное"), saved)
        b.set_neutral_button(tl("Пропустить"), self._setup_skip)
        b.set_negative_button(tl("Канал"), channel)
        b.show()
    def _setup_lfm(self):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title("Last.fm")
        b.set_message(tl("Шаг 2 из 3. Подключить Last.fm?\n\n"
                      "С ним точнее подбираются похожие исполнители и работает скробблинг. "
                      "Нужен бесплатный ключ: кнопка «Получить API key» в настройках, затем вход в аккаунт.\n\n"
                      "Без Last.fm похожих исполнителей подскажет Deezer."))
        def yes(bld, w):
            bld.dismiss()
            self.set_setting("lfm_enabled", True)
            ui(lambda: self._setup_done(True), 300)
        def no(bld, w):
            bld.dismiss()
            self.set_setting("lfm_enabled", False)
            ui(lambda: self._setup_done(False), 300)
        b.set_positive_button(tl("Подключить"), yes)
        b.set_neutral_button(tl("Пропустить"), self._setup_skip)
        b.set_negative_button(tl("Без Last.fm"), no)
        b.show()
    def _setup_skip(self, bld, w):
        bld.dismiss()
        toast_info(tl("Настройка пропущена — всё есть в настройках плагина"))
    def _setup_done(self, lfm):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title(tl("Готово"))
        msg = tl("Шаг 3 из 3. Волна запускается вкладкой «Волна» внизу или через меню ⋮ плеера.\n\n"
               "Дослушали трек — волна запомнит, что он нравится. Пропустили в начале — будет реже такое ставить.")
        if lfm:
            msg += tl("\n\nОсталось ввести API key и Shared secret в настройках и нажать «Войти в аккаунт Last.fm».")
        b.set_message(msg)
        def go(bld, w):
            bld.dismiss()
            if lfm:
                self.open_settings()
            else:
                ui(self.ui_wave_panel)
        b.set_positive_button(tl("Настроить Last.fm") if lfm else tl("Открыть волну"), go)
        b.set_neutral_button(tl("Закрыть"), lambda bld, w: bld.dismiss())
        b.show()
    def on_plugin_unload(self):
        self._tab_watch_stop()
        try:
            scr = getattr(self, "_screen", None)
            if scr is not None and scr.is_open():
                ui(scr.close)
            tabs = list(getattr(self, "_tabs", []))
            if tabs:
                ui(self._tab_detach_all)
        except Exception:
            wlog_exc("tab unload")
        try:
            self.active = False
            bar = getattr(self, "_bar", None)
            if bar is not None:
                self._bar = None
                ui(lambda: self._bar_safe(bar.close))
            btns = getattr(self, "_btns", None)
            if btns is not None:
                self._btns = None
                ui(lambda: self._bar_safe(btns.close))
            self._shutdown_threads()
            self._flush()
        except Exception:
            wlog_exc("unload")
    def on_app_event(self, event_type):
        try:
            if AppEvent is None:
                return
            if event_type in (AppEvent.PAUSE, AppEvent.STOP):
                self._fg = False
                ui(self._tab_watch_stop)
                threading.Thread(target=self._flush, name="MyWave-flush", daemon=True).start()
            elif event_type in (AppEvent.RESUME, getattr(AppEvent, "START", None)):
                self._fg = True
                for delay in (0, 300, 1200):
                    ui(self._tab_check, delay)
                ui(self._tab_watch_start, 1500)
                preload_assets(WAVE_ASSETS)
                if self.get_setting("lfm_pending_token", ""):
                    self.net_q.submit("lfm_session", self._lfm_finish_bg)
        except Exception:
            wlog_exc("app event")
    def _shutdown_threads(self):
        for name in ("_stop_ev",):
            ev = getattr(self, name, None)
            if ev is not None:
                ev.set()
        for r in ("wave_q", "index_q", "net_q", "genre_q", "photo_q"):
            runner = getattr(self, r, None)
            if runner is not None:
                runner.stop()
    def _flush(self):
        for f in (getattr(self, "f_catalog", None), getattr(self, "f_profile", None),
                  getattr(self, "f_cache", None), getattr(self, "f_genres", None), getattr(self, "f_moods", None),
                  getattr(self, "f_vibes", None)):
            if f is not None:
                f.save()
    def _tick_loop(self):
        n = 0
        while not self._stop_ev.wait(1.0):
            n += 1
            try:
                self._poll()
            except Exception:
                wlog_exc("poll")
            if n % 20 == 0:
                self._flush()
            if n == 25 and not self.active:
                self.wave_q.submit("warm", self._warm_engine)
            if n == 25 or n % 120 == 0:
                self._ml_sync_kick()
            if n == 15 or n % 120 == 0:
                self._genre_kick()
                self._index_kick()
                self._mood_refresh()
            if n % 300 == 0 and self.profile.jf.data.get("sq"):
                self.net_q.submit("scrobble", self._scrobble_flush_bg)
    def _warm_engine(self):
        if self.active or not self.catalog.items:
            return
        t0 = time.time()
        try:
            self.engine.recompute()
            wlog("прогрев волны: %d мс" % int((time.time() - t0) * 1000), debug=True)
        except Exception:
            wlog_exc("warm")
    def _install_hooks(self):
        st = self.hook_status
        mc_cls = java_class(MC_CLASS)
        mo_cls = java_class("org.telegram.messenger.MessageObject")
        if mc_cls is None:
            st["MediaController"] = tl("класс не найден")
            wlog("MediaController не найден — плагин не сможет управлять плеером")
            return
        try:
            m = mc_cls.getDeclaredMethod("playNextMessageWithoutOrder", Boolean.TYPE)
            m.setAccessible(True)
            self.hook_method(m, _NextHook(self))
            st["next"] = "ok"
        except Exception as e:
            st["next"] = tl("нет (%s) — режим плейлиста") % e
        try:
            m = mc_cls.getDeclaredMethod("playMessage", mo_cls, Boolean.TYPE)
            m.setAccessible(True)
            self.hook_method(m, _PlayHook(self))
            st["play"] = "ok"
        except Exception as e:
            st["play"] = tl("нет (%s) — опрос раз в секунду") % e
        alert_cls = java_class("org.telegram.ui.Components.AudioPlayerAlert")
        if alert_cls is not None:
            try:
                try:
                    self.hook_all_constructors(alert_cls, _AlertCtorHook(self))
                except Exception:
                    for ctor in alert_cls.getDeclaredConstructors():
                        self.hook_method(ctor, _AlertCtorHook(self))
                m = alert_cls.getDeclaredMethod("updateTitle", Boolean.TYPE)
                m.setAccessible(True)
                self.hook_method(m, _AlertTitleHook(self))
                m = alert_cls.getDeclaredMethod("onSubItemClick", Integer.TYPE)
                m.setAccessible(True)
                self.hook_method(m, _AlertClickHook(self))
                st["AudioPlayerAlert"] = "ok"
            except Exception as e:
                st["AudioPlayerAlert"] = tl("нет (%s)") % e
        else:
            st["AudioPlayerAlert"] = tl("класс не найден")
        st["M3-плеер"] = self._install_m3_hook()
        st["Серия в плеере"] = self._install_player_bar()
        st["Вкладка внизу"] = self._install_tab_hook()
        wlog("хуки: " + ", ".join("%s=%s" % kv for kv in st.items()))
    def _install_tab_hook(self):
        self._tabs = []
        res = "ok"
        cls = java_class(TABS_CLASS)
        if cls is None:
            res = tl("класс не найден") + " (MainTabsActivity)"
        else:
            try:
                m = cls.getDeclaredMethod("createView", java_class("android.content.Context"))
                m.setAccessible(True)
                self.hook_method(m, _TabsHook(self))
            except Exception as e:
                res = tl("нет (%s)") % e
        if res == "ok":
            try:
                m = cls.getDeclaredMethod("onViewPagerScrollEnd")
                m.setAccessible(True)
                self.hook_method(m, _PagerEndHook(self))
            except Exception:
                wlog_exc("pager end hook")
        for delay in (0, 200, 500, 1000, 2000, 4000, 9000):
            ui(self._tab_attach_current, delay)
        return res
    def _tab_note(self, text):
        try:
            self.hook_status["Вкладка внизу"] = text
        except Exception:
            pass
    def _find_tab_bar(self, root):
        stack = [root]
        seen = 0
        while stack and seen < 4000:
            v = stack.pop()
            seen += 1
            try:
                n = int(v.getChildCount())
            except Exception:
                continue
            first = None
            for i in range(n):
                c = v.getChildAt(i)
                if c is None:
                    continue
                if first is None and str(c.getClass().getName()).endswith("GlassTabView"):
                    first = c
                stack.append(c)
            if first is not None and n >= 2:
                return v, first
        return None, None
    def _tab_clues(self, root):
        names, stack, seen = set(), [root], 0
        while stack and seen < 4000:
            v = stack.pop()
            seen += 1
            try:
                name = str(v.getClass().getName())
                if re.search(r"tab|bottom|navigation", name, re.I):
                    names.add(name.split(".")[-1])
                for i in range(int(v.getChildCount())):
                    stack.append(v.getChildAt(i))
            except Exception:
                continue
        return (": " + ", ".join(sorted(names)[:8])) if names else ""
    def _tab_attach_current(self):
        if not self.get_setting("main_tab", True):
            return
        try:
            frag = get_last_fragment()
            act = frag.getParentActivity() if frag is not None else None
            if act is None:
                self._tab_note(tl("нет активности"))
                return
            self._tab_attach_root(act.getWindow().getDecorView(), None)
        except Exception as e:
            self._tab_note(tl("ошибка: %s") % e)
            wlog_exc("tab attach current")
    def _tab_attach(self, act):
        if not self.get_setting("main_tab", True):
            return
        try:
            from hook_utils import get_private_field
            bar = get_private_field(act, "tabsView")
            tabs = get_private_field(act, "tabs")
            first = tabs[0] if tabs is not None and len(tabs) > 0 else None
            if bar is not None and first is not None:
                self._tab_add(bar, first, act.getResourceProvider())
                return
            view = act.getFragmentView()
            if view is not None:
                self._tab_attach_root(view, act.getResourceProvider())
        except Exception as e:
            self._tab_note(tl("ошибка: %s") % e)
            wlog_exc("tab attach")
    def _tab_attach_root(self, root, provider):
        bar, first = self._find_tab_bar(root)
        if bar is None:
            if not any(t.getParent() is not None for _, t in getattr(self, "_tabs", [])):
                self._tab_note(tl("панель вкладок не найдена") + self._tab_clues(root))
            return
        self._tab_add(bar, first, provider)
    def _tab_add(self, bar, first, provider):
        from java import jclass, dynamic_proxy
        self._tabs = [(b, t) for b, t in getattr(self, "_tabs", []) if t.getParent() is not None]
        if any(b.equals(bar) for b, _ in self._tabs):
            return
        tab_cls_name = str(first.getClass().getName())
        tab_cls = jclass(tab_cls_name)
        anim_cls = jclass(tab_cls_name + "$TabAnimation")
        icon = None
        for name in ("MUSIC", "CHATS"):
            try:
                icon = getattr(anim_cls, name)
                break
            except Exception:
                continue
        label_res = jclass("org.telegram.messenger.R$string").MainTabsChats
        make = getattr(tab_cls, "createMainNavigationTab", None) or tab_cls.createMainTab
        tab = make(bar.getContext(), provider, icon, label_res)
        tab.setText(tl("Волна"))
        tab.setContentDescription(tl("Волна"))
        plugin = self
        if getattr(self, "_tab_click", None) is None:
            class _Click(dynamic_proxy(jclass("android.view.View$OnClickListener"))):
                def onClick(self, v):
                    ui(plugin.ui_wave_screen)
            self._tab_click = _Click()
        tab.setOnClickListener(self._tab_click)
        class _OtherTab(dynamic_proxy(jclass("android.view.View$OnTouchListener"))):
            def onTouch(self, v, event):
                try:
                    if int(event.getActionMasked()) == 1:
                        scr = getattr(plugin, "_screen", None)
                        if scr is not None and scr.is_open():
                            ui(scr.close)
                except Exception:
                    pass
                return False
        closer = _OtherTab()
        self._tab_keep = [closer]
        for i in range(int(bar.getChildCount())):
            c = bar.getChildAt(i)
            if c is not None and str(c.getClass().getName()).endswith("GlassTabView"):
                try:
                    c.setOnTouchListener(closer)
                except Exception:
                    pass
        index = int(bar.indexOfChild(first)) + 1
        bar.addView(tab, index)
        self._tab_bind(bar, tab)
        self._tabs.append((bar, tab))
        self._tab_note("ok (%s)" % str(bar.getClass().getSimpleName()))
    def _tab_bind(self, bar, tab):
        if getattr(self, "_tab_click", None) is not None:
            try:
                tab.setOnClickListener(self._tab_click)
            except Exception:
                wlog_exc("tab bind")
        for call in (lambda: bar.addTabToIgnoreClick(tab), lambda: bar.setViewVisible(tab, True, False),
                     lambda: bar.requestLayout()):
            try:
                call()
            except Exception:
                pass
    def _tab_check(self):
        if not self.get_setting("main_tab", True):
            return
        try:
            scr = getattr(self, "_screen", None)
            if scr is not None and scr.is_open() and not scr.alive():
                scr.drop()
                self._screen = None
            live = [(b, t) for b, t in getattr(self, "_tabs", []) if t.getParent() is not None and bool(b.isAttachedToWindow())]
            if live:
                for b, t in live:
                    self._tab_bind(b, t)
                return
            self._tab_attach_current()
        except Exception:
            wlog_exc("tab check")
    def _tab_watch_start(self):
        self._tab_watch_stop()
        if not getattr(self, "_fg", True) or not self.get_setting("main_tab", True):
            return
        from android.os import Handler, Looper
        from android_utils import R as JRunnable
        self._tw_handler = Handler(Looper.getMainLooper())
        def tick():
            if not getattr(self, "_fg", True):
                return
            self._tab_check()
            try:
                self._tw_handler.postDelayed(self._tw_runner, jlong(3000))
            except Exception:
                pass
        self._tw_runner = JRunnable(tick)
        self._tw_handler.postDelayed(self._tw_runner, jlong(3000))
    def _tab_watch_stop(self):
        try:
            h, r = getattr(self, "_tw_handler", None), getattr(self, "_tw_runner", None)
            if h is not None and r is not None:
                h.removeCallbacks(r)
        except Exception:
            pass
        self._tw_runner = None
    def _tab_detach_all(self):
        for bar, tab in list(getattr(self, "_tabs", [])):
            try:
                bar.removeView(tab)
            except Exception:
                wlog_exc("tab detach")
        self._tabs = []
    def _main_tab_changed(self, on):
        if on:
            ui(self._tab_attach_current, 100)
        else:
            ui(self._tab_detach_all)
        self._sync_drawer(not on)
    def _sync_drawer(self, want):
        have = bool(getattr(self, "_drawer_on", False))
        if want == have:
            return
        if want:
            try:
                self.add_menu_item(MenuItemData(
                    menu_type=MenuItemType.DRAWER_MENU,
                    text=tl("Моя волна"),
                    on_click=lambda ctx: ui(self.ui_wave_panel),
                    icon="msg_filled_data_music",
                    item_id="my_wave_drawer",
                    priority=50,
                ))
                self._drawer_on = True
            except Exception:
                wlog_exc("drawer menu")
        else:
            try:
                self.remove_menu_item("my_wave_drawer")
            except Exception:
                wlog_exc("drawer menu remove")
            self._drawer_on = False
    def _install_m3_hook(self):
        if java_class(M3_CLASS) is None or java_class(ITEM_OPTIONS) is None:
            return tl("класс не найден — кнопки через боковое меню и плашку")
        try:
            m = java_class(ITEM_OPTIONS).getDeclaredMethod("show")
            m.setAccessible(True)
            self.hook_method(m, _M3MenuHook(self))
            return "ok"
        except Exception as e:
            return tl("нет (%s) — кнопки через боковое меню и плашку") % e
    def _install_player_bar(self):
        sheet = find_class(M3_CLASS)
        layout = find_class(M3_CLASS + "$PlayerLayout")
        if sheet is None or layout is None:
            return tl("класс не найден")
        try:
            from hook_utils import get_static_private_field
            self.hook_all_constructors(sheet, after=lambda p: ui(lambda: self._player_attach(p.thisObject), 60))
            self.hook_all_methods(layout, "onLayout", after=self._bar_layout)
            self.hook_all_methods(layout, "layoutModeSegments", after=self._bar_layout)
            self.hook_all_methods(sheet, "applyTransitions", after=self._bar_style)
            self.hook_all_methods(layout, "onDetachedFromWindow", after=self._bar_detached)
            existing = get_static_private_field(sheet, "instance")
            if existing is not None:
                ui(lambda: self._player_attach(existing))
            return "ok"
        except Exception as e:
            wlog_exc("player bar")
            return tl("нет (%s)") % e
    def _player_attach(self, sheet):
        self._bar_attach(sheet)
        self._btns_attach(sheet)
    def _btns_attach(self, sheet):
        btns = None
        try:
            if sheet.isDismissed():
                return
            if self._btns is not None and not self._btns.closed and self._btns.sheet.equals(sheet):
                return
            if self._btns is not None:
                self._btns.close()
            btns = WaveButtons(self, sheet)
            self._btns = btns
            btns.install()
        except Exception:
            wlog_exc("wave buttons attach")
            self._btns = None
            if btns is not None:
                self._bar_safe(btns.close)
    def _bar_attach(self, sheet):
        bar = None
        try:
            if sheet.isDismissed():
                return
            if self._bar is not None and not self._bar.closed and self._bar.sheet.equals(sheet):
                return
            if self._bar is not None:
                self._bar.close()
            bar = StreakBar(self, sheet)
            self._bar = bar
            bar.install()
        except Exception:
            wlog_exc("player bar attach")
            self._bar = None
            if bar is not None:
                self._bar_safe(bar.close)
    def _bar_safe(self, fn):
        try:
            fn()
        except Exception:
            wlog_exc("player bar")
    def _bar_layout(self, param):
        bar = self._bar
        if bar is not None and bar.root.equals(param.thisObject):
            self._bar_safe(bar.layout)
        btns = self._btns
        if btns is not None and btns.root.equals(param.thisObject):
            self._bar_safe(btns.layout)
    def _bar_style(self, param):
        bar = self._bar
        if bar is not None and bar.sheet.equals(param.thisObject):
            self._bar_safe(bar.style)
        btns = self._btns
        if btns is not None and btns.sheet.equals(param.thisObject):
            self._bar_safe(btns.style)
    def _bar_detached(self, param):
        bar = self._bar
        if bar is not None and bar.root.equals(param.thisObject) and bar.sheet.isDismissed():
            self._bar = None
            self._bar_safe(bar.close)
        btns = self._btns
        if btns is not None and btns.root.equals(param.thisObject) and btns.sheet.isDismissed():
            self._btns = None
            self._bar_safe(btns.close)
    def _install_menus(self):
        self._drawer_on = False
        self._sync_drawer(not self.get_setting("main_tab", True))
        try:
            self.add_menu_item(MenuItemData(
                menu_type=MenuItemType.CHAT_ACTION_MENU,
                text=tl("Моя волна: источник"),
                subtext=tl("Добавить / убрать канал"),
                on_click=lambda ctx: ui(lambda: self.ui_toggle_channel_from_ctx(ctx)),
                icon="msg_channel",
                item_id="my_wave_channel",
                priority=10,
            ))
        except Exception:
            wlog_exc("chat menu")
    def _playing(self):
        try:
            mo = MediaController.getInstance().getPlayingMessageObject()
            if mo is not None and mo.isMusic():
                return mo
        except Exception:
            pass
        return None
    def _is_wave_key(self, key):
        if not key:
            return False
        return any(it.pk == key for it in self.timeline) or any(it.pk == key for it in self.tentative)
    def _start_play_record(self, mo, in_wave):
        meta = mo_meta(mo) or {"a": "", "t": "", "d": 0}
        try:
            acc = int(mo.currentAccount)
        except Exception:
            acc = UserConfig.selectedAccount
        p = Play(mo_key(mo), meta.get("a"), meta.get("t"), meta.get("d"), in_wave, acc)
        with self.cur_lock:
            self.cur = p
            self._final_key = None
        if self._should_scrobble(p) and p.d >= 30 and p.t:
            self.net_q.submit("np", lambda: self._now_playing_bg(p))
    def _finalize(self, reason, progress=None, explicit=None):
        with self.cur_lock:
            p = self.cur
            self.cur = None
            if p is not None:
                self._final_key = p.key
        if p is None:
            return None
        if progress is not None:
            p.prog = max(p.prog, float(progress))
        outcome = explicit or classify_outcome(reason, p.prog, p.listened, self.engine.skip_threshold())
        if outcome == "none" and p.listened >= 10:
            outcome = "seen"
        learn = explicit is not None or p.in_wave or bool(self.get_setting("learn_all", True))
        if learn:
            self.profile.add_time(p.ak, p.a, p.listened)
        if p.in_wave:
            self._streak_after(outcome)
        if p.tk and p.t and learn and outcome != "none":
            self.profile.record(p.tk, p.ak, p.a, p.t, outcome)
            changed = self.engine.on_feedback(p.tk, p.ak, outcome, p.in_wave and self.active)
            if changed:
                toast_info(tl("Меняю направление волны"))
                self._invalidate_tentative()
        wlog("итог: %s — %s → %s (%.0f%%, %ds)" % (p.a, p.t, outcome, p.prog * 100, p.listened), debug=True)
        return outcome
    def _poll(self):
        mc = MediaController.getInstance()
        mo = mc.getPlayingMessageObject()
        now = time.time()
        with self.cur_lock:
            p = self.cur
        if mo is None:
            if p is not None and now - p.last_seen > 3:
                self._finalize("stop")
            if self.active and now - self._last_music_ts > 5:
                wlog("плеер закрыт — волна остановлена", debug=True)
                ui(lambda: self.stop_wave(silent=True))
            return
        self._last_music_ts = now
        if not mo.isMusic():
            return
        key = mo_key(mo)
        if p is None or p.key != key:
            if p is None and key == self._final_key:
                return
            ui(lambda: self.on_play_started(mo))
            return
        dt = min(2.0, now - p.last_seen)
        p.last_seen = now
        if not mc.isMessagePaused():
            p.listened += dt
        try:
            p.prog = max(p.prog, float(mo.audioProgress))
        except Exception:
            pass
        if not p.scrobbled and p.d >= 30 and p.t and self._should_scrobble(p):
            if p.listened >= min(p.d * 0.5, 240):
                p.scrobbled = True
                with self.profile.jf.lock:
                    sq = self.profile.jf.data["sq"]
                    sq.append([p.a or "Unknown", p.t, int(p.start), p.d])
                    del sq[:-500]
                    self.profile.jf.touch()
                self.net_q.submit("scrobble", self._scrobble_flush_bg)
    def on_next(self, by_stop):
        mo = self._playing()
        if mo is not None:
            if not (by_stop and SharedConfig.repeatMode == 2):
                try:
                    prog = float(mo.audioProgress)
                except Exception:
                    prog = None
                self._finalize("end" if by_stop else "next", prog)
        if not self.active or mo is None or not self._is_wave_key(mo_key(mo)):
            return False
        if by_stop and SharedConfig.repeatMode == 2:
            return False
        item = self._next_item(by_stop)
        if item is None:
            self.play_when_ready = True
            self._refill_tries = 0
            self._wait_by_stop = by_stop
            self.wave_q.submit("refill", self._refill_bg)
            toast_info(tl("Подбираю следующий трек…"))
            return True
        self._play_item(item)
        return True
    def on_play_started(self, mo):
        if mo is None:
            return
        try:
            if not mo.isMusic():
                return
        except Exception:
            return
        key = mo_key(mo)
        with self.cur_lock:
            same = self.cur is not None and self.cur.key == key
        if same:
            return
        if self.cur is not None:
            self._finalize("other" if self.hook_status.get("next") == "ok" else "next")
        in_wave = False
        if self.active:
            idx = self._timeline_index(key)
            if idx >= 0:
                self.ptr = idx
                in_wave = True
            else:
                j = next((i for i, it in enumerate(self.tentative) if it.pk == key), -1)
                if j >= 0:
                    item = self.tentative.pop(j)
                    self.timeline = self.timeline[: self.ptr + 1] + [item]
                    self.ptr = len(self.timeline) - 1
                    in_wave = True
                else:
                    self.active = False
                    self.tentative = []
                    toast_info(tl("Волна остановлена — играет другая музыка"))
        self._start_play_record(mo, in_wave)
        if in_wave:
            it = self.timeline[self.ptr]
            self.engine.on_track_started(it.tk, it.ak)
            self.tracks_in_session += 1
            self._sync_playlist()
            ui(lambda: self.wave_q.submit("refill", self._refill_bg), 2500)
            if self.tracks_in_session % 8 == 0:
                self.net_q.submit("enrich", self._enrich_bg)
            if self.get_setting("track_bulletin", self._bulletin_default()):
                self._track_bulletin(mo)
        for a in list(self.alerts):
            try:
                self.alert_refresh(a)
            except Exception:
                pass
        self._panel_refresh()
    def _ready(self, pk):
        return self.catalog.has_msg(pk)
    def _used_items(self):
        if self.engine.repeating:
            has_cur = 0 <= self.ptr < len(self.timeline) and self.engine.eligible_count > 1
            return ([self.timeline[self.ptr]] if has_cur else []) + list(self.tentative)
        return list(self.timeline) + list(self.tentative)
    def _used_pks(self):
        return {it.pk for it in self._used_items()}
    def _used_tks(self):
        return {it.tk for it in self._used_items()}
    def _timeline_index(self, key):
        if 0 <= self.ptr < len(self.timeline) and self.timeline[self.ptr].pk == key:
            return self.ptr
        for i in range(len(self.timeline) - 1, -1, -1):
            if self.timeline[i].pk == key:
                return i
        return -1
    def _still_wanted(self, it):
        if (it.ak and self.profile.is_banned(it.ak)) or self.profile.is_disliked(it.tk):
            return False
        tr = self.catalog.items.get(it.pk)
        return not (self.engine.played_in_session(tr) if tr is not None else it.tk in self.engine.session_played)
    def _make_item(self, pk):
        tr = self.catalog.items.get(pk)
        msg = self.catalog.get_msg(pk)
        if tr is None or msg is None:
            return None
        ch = self.catalog.channel(tr.cid) or {}
        acc = int(ch.get("acc", self.wave_acc))
        mo = MessageObject(acc, msg, False, True)
        return WaveItem(pk, tr.tk, tr.ak, mo, acc)
    def _next_item(self, by_stop):
        if self.ptr < len(self.timeline) - 1:
            return self.timeline[self.ptr + 1]
        if by_stop:
            while self.tentative:
                it = self.tentative.pop(0)
                if self._still_wanted(it):
                    return it
        pk = self.engine.pick(self._ready, self._used_pks(), ready_only=True, exclude_tks=self._used_tks())
        if pk is not None:
            item = self._make_item(pk)
            if item is not None:
                self.tentative = []
                return item
        if self.tentative:
            return self.tentative.pop(0)
        return None
    def _invalidate_tentative(self):
        def _do():
            self.tentative = []
            self.wave_q.submit("refill", self._refill_bg)
        ui(_do)
    def _play_item(self, item):
        mc = MediaController.getInstance()
        if item in self.timeline:
            self.ptr = self.timeline.index(item)
        else:
            self.timeline = self.timeline[: self.ptr + 1] + [item]
            self.ptr = len(self.timeline) - 1
        if len(self.timeline) > HISTORY_KEEP + 10:
            cut = len(self.timeline) - HISTORY_KEEP
            self.timeline = self.timeline[cut:]
            self.ptr -= cut
        cur = mc.getPlayingMessageObject()
        if cur is not None:
            try:
                cur.resetPlayingProgress()
            except Exception:
                pass
        try:
            mc_set_bool("playMusicAgain", True)
        except Exception:
            pass
        self._sync_playlist()
        mc.playMessage(item.mo)
    def _next_direction(self):
        try:
            return int(MediaController.getInstance().getNextTrackDirection())
        except Exception:
            return 1 if SharedConfig.playOrderReversed and not SharedConfig.shuffleMusic else -1
    def _sync_playlist(self):
        if not self.active or not self.timeline:
            return
        try:
            forward = self.timeline[max(0, self.ptr - HISTORY_KEEP):] + self.tentative
            cur_index = forward.index(self.timeline[self.ptr])
            reversed_order = self._next_direction() > 0
            items = forward if reversed_order else forward[::-1]
            idx = cur_index if reversed_order else len(forward) - 1 - cur_index
            pl = mc_get("playlist")
            pmap = mc_get("playlistMap")
            pl.clear()
            pmap.clear()
            for it in items:
                pl.add(it.mo)
                pmap.put(Integer(int(it.mo.getId())), it.mo)
            try:
                sh = mc_get("shuffledPlaylist")
                sh.clear()
                sh.addAll(pl)
            except Exception:
                pass
            mc_set_int("currentPlaylistNum", idx)
            try:
                NotificationCenter.getInstance(self.wave_acc).postNotificationName(NotificationCenter.moreMusicDidLoad, Integer(0))
            except Exception:
                pass
            self.hook_status["playlist"] = "ok"
        except Exception as e:
            self.hook_status["playlist"] = tl("ошибка: %s") % e
            wlog_exc("sync playlist")
    def start_wave(self, seed_mo=None, seed_artist=None):
        if not self.catalog.channels:
            toast_err(tl("Сначала добавьте каналы-источники"))
            self.open_settings()
            return
        if self.wave_q.busy("start") or getattr(self, "_meme_on", False):
            toast_info(tl("Волна уже настраивается…"))
            return
        seed_ak = seed_tk = None
        if seed_mo is not None:
            meta = mo_meta(seed_mo)
            if meta:
                seed_ak = artist_key(meta.get("a"))
                seed_tk = track_key(meta.get("a"), meta.get("t"))
                self.net_q.submit("seed_sim", lambda: self._safe_net(lambda: self.sim.fetch_similar(meta.get("a"))))
        if seed_artist:
            seed_ak, name = seed_artist
            self.net_q.submit("seed_sim", lambda: self._safe_net(lambda: self.sim.fetch_similar(name)))
        toast_info(tl("Настраиваю волну…"))
        self.wave_q.submit("start", lambda: self._start_bg(seed_ak, seed_tk))
    def stop_wave(self, silent=False):
        self.active = False
        self.play_when_ready = False
        self.tentative = []
        self.timeline = []
        self.ptr = -1
        if not silent:
            toast_info(tl("Волна остановлена"))
        self._panel_refresh()
    def _refresh_stale_channels(self):
        stale = [ch for ch in list(self.catalog.channels.values()) if not ch.get("ml")
                 and time.time() - ch.get("ts", 0) > (1800 if is_profile_ch(ch) else 6 * 3600)]
        if not stale:
            return
        def bg():
            for ch in stale:
                self._index_channel(ch, quick=bool(ch.get("ts")) and not self._needs_deep(ch))
            self.catalog.rebuild()
            self._genre_kick()
        self.index_q.submit("refresh", bg)
    def _index_depth(self):
        return INDEX_ALL
    def _needs_deep(self, ch):
        if ch.get("ml") or is_profile_ch(ch):
            return False
        depth = self._index_depth()
        if depth > int(ch.get("depth_seen", 0)):
            return True
        return not ch.get("end") and self.catalog.channel_count(int(ch["id"])) < depth
    def _index_kick(self):
        if time.time() < self._index_retry_at:
            return
        todo = [ch for ch in list(self.catalog.channels.values()) if self._needs_deep(ch)]
        if not todo:
            return
        def bg():
            for ch in todo:
                self._index_channel(ch, quick=False)
            self.catalog.rebuild()
            self._vibes_kick(force=True)
            if any(ch.get("err") for ch in todo):
                self._index_retry_at = time.time() + 600
            self._refresh_settings()
            self._genre_kick()
        self.index_q.submit("deep", bg)
    def _mood_kick(self):
        if (self.moods.ready() and not self.moods.stale()) or time.time() < self._mood_retry_at:
            return
        self.net_q.submit("moods", self._moods_bg)
    def _mood_refresh(self):
        if self.engine.mood() is not None:
            self._mood_kick()
    def _deezer_on(self):
        if not self.get_setting("lfm_enabled", LFM_DEFAULT):
            return True
        return bool(self.get_setting("use_deezer", True))
    def _moods_bg(self):
        use_deezer = self._deezer_on()
        by_mood = []
        try:
            for i, (_, y_tags, dz_queries, _) in enumerate(MOODS):
                rows = []
                for tag in y_tags:
                    try:
                        rows += self.yandex.mood_tracks(tag)
                    except NetError:
                        if i < MOOD_CORE:
                            raise
                for query in dz_queries if use_deezer else ():
                    try:
                        rows += self.deezer.mood_tracks(query)
                    except NetError:
                        pass
                by_mood.append(rows)
        except NetError as e:
            self._mood_retry_at = time.time() + 600
            wlog("настроения: пауза 10 минут (%s)" % e)
            return
        if min(len(rows) for rows in by_mood[:MOOD_CORE]) < MOOD_MIN_TRACKS:
            self._mood_retry_at = time.time() + 600
            wlog("настроения: площадки вернули слишком мало треков")
            return
        self.moods.replace(by_mood)
        self._vibes_kick(force=True)
        wlog("настроения загружены: " + ", ".join("%s %d" % (m[0], c) for m, c in zip(MOODS, self.moods.counts(), strict=True)))
        self._panel_refresh()
    def _wait_moods(self):
        self._mood_kick()
        if self.mood_wait > 0:
            toast_info(tl("Загружаю настроения, это около двух минут…"))
        deadline = time.time() + self.mood_wait
        while time.time() < deadline and self.net_q.busy("moods"):
            time.sleep(1.0)
        return self.engine.recompute()
    def _recompute_for_mood(self):
        mood = self.engine.mood()
        if mood is None:
            return self.engine.recompute()
        self._mood_kick()
        return self._wait_moods() if not self.moods.ready() else self.engine.recompute()
    def _no_mood_text(self, mood):
        if not self.moods.ready() and mood is not None:
            return tl("Не удалось загрузить настроения — проверьте соединение")
        vid = str(self.get_setting("vibe", "") or "")
        if vid:
            v = vibe_parse(vid)
            return tl("Нет треков для «%s» — выберите другое") % vibe_name(v, self._vibe_artist_name(v))
        return tl("Нет треков с настроением «%s» — выберите другое") % tl(MOODS[mood][0])
    def _vibe_artist_name(self, v):
        if not v.get("a"):
            return None
        return next((it.get("name") for it in self.vibes.items() if it["id"] == vibe_id(v)), None)
    def _start_bg(self, seed_ak, seed_tk=None):
        self.wave_acc = UserConfig.selectedAccount
        ui(self._refresh_stale_channels, 12000)
        if not self.catalog.items:
            indexing = bool(self.index_state) or self.index_q.busy("refresh")
            toast_err(tl("Каналы ещё индексируются — попробуйте через минуту") if indexing else tl("В каналах-источниках не нашлось музыки"))
            return
        self.engine.new_session(seed_ak, seed_tk)
        cnt = self._recompute_for_mood()
        mood = self.engine.mood()
        if (mood is not None or self.engine.vibe()) and cnt == 0:
            toast_err(self._no_mood_text(mood))
            return
        self._prefetch(limit=12)
        pks = self.engine.pick_many(TENTATIVE, self._ready, ready_only=True)
        items = [it for it in (self._make_item(pk) for pk in pks) if it is not None]
        if not items:
            toast_err(tl("Telegram не отдал треки — проверьте соединение и запустите ещё раз"))
            return
        if self.get_setting("cassette_meme", False) and random.random() < MEME_CHANCE and meme_ready():
            ui(lambda: self._meme_then(lambda: self._begin(items)))
        else:
            ui(lambda: self._begin(items))
        ui(self._after_start, 3000)
    def _after_start(self):
        if self._stop_ev.is_set():
            return
        self.net_q.submit("enrich", self._enrich_bg)
        self._genre_kick()
    def _meme_then(self, go):
        act = self._activity()
        if act is None:
            go()
            return
        self._meme_on = True
        self._panel_refresh()

        def after():
            self._meme_on = False
            go()
        play_meme(act, after)
    def _begin(self, items):
        mc = MediaController.getInstance()
        self._last_music_ts = time.time()
        self.active = True
        self.timeline = [items[0]]
        self.ptr = 0
        self.tentative = items[1:]
        self.tracks_in_session = 0
        self.play_when_ready = False
        lst = ArrayList()
        for it in items:
            lst.add(it.mo)
        try:
            mc.setPlaylist(lst, items[0].mo, 0, False, None)
        except Exception:
            wlog_exc("setPlaylist(5)")
            mc.setPlaylist(lst, items[0].mo, 0)
        try:
            mc_set_bool("forceLoopCurrentPlaylist", False)
        except Exception:
            pass
        self._sync_playlist()
        mode = character_names()[self.engine.character()] if self.engine.warm() else tl("Знакомство")
        mood = self.engine.mood()
        if mood is not None:
            mode += " · " + tl(MOODS[mood][0])
        toast_ok(tl("Моя волна: ") + mode)
        self._panel_refresh()
    def _safe_net(self, fn):
        try:
            return fn()
        except NetError as e:
            wlog(str(e), debug=True)
            return None
        except Exception:
            wlog_exc("net")
            return None
    def _refill_bg(self):
        if not self.active:
            return
        urgent = self.play_when_ready
        if not (urgent and time.time() - getattr(self, "_rc_ts", 0.0) < 5):
            self.engine.recompute()
        self._prefetch(limit=12 if urgent else None)
        need = TENTATIVE - len(self.tentative)
        new_items = []
        if need > 0:
            for pk in self.engine.pick_many(need, self._ready, self._used_pks(), ready_only=True, exclude_tks=self._used_tks()):
                it = self._make_item(pk)
                if it is not None:
                    new_items.append(it)
        def _apply():
            if not self.active:
                return
            pks, tks = self._used_pks(), self._used_tks()
            for it in new_items:
                if it.pk in pks or it.tk in tks or len(self.tentative) >= TENTATIVE:
                    continue
                self.tentative.append(it)
                pks.add(it.pk)
                tks.add(it.tk)
            if not self.play_when_ready:
                self._sync_playlist()
            elif self.tentative:
                self.play_when_ready = False
                self._play_item(self.tentative.pop(0))
            else:
                self._refill_empty()
        ui(_apply)
    def _refill_empty(self):
        self._refill_tries += 1
        nothing = self.engine.eligible_count == 0
        if nothing or self._refill_tries >= 3:
            self._end_wave(nothing)
            return
        ui(lambda: self.wave_q.submit("refill", self._refill_bg), 2000)
    def _end_wave(self, nothing):
        ended = self._wait_by_stop
        mood = self.engine.mood()
        vid = str(self.get_setting("vibe", "") or "")
        self.stop_wave(silent=True)
        if nothing and vid:
            v = vibe_parse(vid)
            toast_info(tl("Треки для «%s» закончились — волна остановлена") % vibe_name(v, self._vibe_artist_name(v)))
        elif nothing and mood is not None:
            toast_info(tl("Треки с настроением «%s» закончились — волна остановлена") % tl(MOODS[mood][0]))
        elif nothing:
            toast_info(tl("Подходящие треки закончились — волна остановлена"))
        else:
            toast_err(tl("Не удалось загрузить следующий трек — волна остановлена"))
        if ended:
            try:
                MediaController.getInstance().cleanupPlayer(True, True)
            except Exception:
                wlog_exc("cleanup")
    def _prefetch(self, limit=None):
        cands = self.engine.prefetch_candidates(45, self._used_pks())
        if limit:
            cands = cands[:limit]
        pks = [pk for pk in cands if not self.catalog.has_msg(pk)]
        by_cid = {}
        for pk in pks:
            cid, mid = pk.split(":")
            by_cid.setdefault(int(cid), []).append(int(mid))

        def one(cid, mids):
            ch = self.catalog.channel(cid)
            if not ch:
                return
            acc = int(ch.get("acc", 0))
            if is_profile_ch(ch):
                self._index_profile(ch)
                return
            try:
                chat = self.tg.get_chat(acc, ch)
                if chat is None:
                    return
                if chat == SAVED_PEER or not self._prefetch_direct(cid, acc, chat, mids):
                    self._prefetch_by_search(cid, acc, chat, mids)
            except TgError as e:
                wlog("prefetch %s: %s" % (ch.get("title"), e.text))
            except Exception:
                wlog_exc("prefetch")
        jobs = list(by_cid.items())
        if len(jobs) <= 1:
            for cid, mids in jobs:
                one(cid, mids)
            return
        threads = [threading.Thread(target=one, args=job, name="MyWave-prefetch", daemon=True) for job in jobs[:6]]
        for t in threads:
            t.start()
        for cid, mids in jobs[6:]:
            one(cid, mids)
        for t in threads:
            t.join(20.0)
    def _prefetch_direct(self, cid, acc, chat, mids):
        if time.time() < self._getmsg_retry_at:
            return False
        try:
            msgs = self.tg.get_messages(acc, chat, mids)
        except TgError as e:
            self._getmsg_fail(e.text)
            return False
        got = set()
        for msg in msgs:
            if extract_meta(msg) is not None:
                got.add(int(msg.id))
                self.catalog.remember("%d:%d" % (cid, int(msg.id)), msg)
        if not got:
            self._getmsg_fail("пустой ответ")
            return False
        for mid in mids:
            if mid not in got:
                self.catalog.remove_entry("%d:%d" % (cid, mid))
        self._getmsg_status = "ok"
        return True
    def _getmsg_fail(self, why):
        self._getmsg_status = tl("сбой (%s), загрузка через поиск") % tl(why)
        self._getmsg_retry_at = time.time() + 600
        wlog("getMessages: %s — загружаю через поиск" % why)
    def _prefetch_by_search(self, cid, acc, chat, mids, pages=4):
        peer = self.tg.input_peer(chat)
        left = sorted(set(mids), reverse=True)
        for _ in range(pages):
            if not left:
                break
            msgs, _count = self.tg.search_music(acc, peer, offset_id=left[0] + 1)
            ids = []
            for msg in msgs:
                if extract_meta(msg) is not None:
                    ids.append(int(msg.id))
                    self.catalog.remember("%d:%d" % (cid, int(msg.id)), msg)
            if not ids:
                break
            lowest = min(ids)
            left = [m for m in left if m < lowest]
    def _index_channel(self, ch, quick=False):
        if ch.get("ml"):
            return 0
        if is_profile_ch(ch):
            return self._index_profile(ch)
        acc = int(ch.get("acc", 0))
        cid = int(ch["id"])
        depth = self._index_depth()
        state = {"total": 0, "pages": 0}
        self.index_state[cid] = state
        try:
            chat = self.tg.get_chat(acc, ch)
            if chat is None:
                ch["err"] = "канал недоступен"
                self.catalog.jf.touch()
                return 0
            peer = self.tg.input_peer(chat)
            total_new = 0
            def consume(msgs, count):
                state["total"] = max(state["total"], int(count or 0))
                entries = []
                for msg in msgs:
                    meta = extract_meta(msg)
                    if meta is None:
                        continue
                    mid = int(msg.id)
                    entries.append((mid, meta))
                    self.catalog.remember("%d:%d" % (cid, mid), msg)
                added = self.catalog.add_entries(cid, entries)
                state["pages"] += 1
                if state["pages"] == 3 or state["pages"] % 20 == 0:
                    self.catalog.rebuild()
                self._refresh_settings(throttle=True)
                return added
            if ch.get("max_id"):
                offset = 0
                for _ in range(20):
                    msgs, count = self.tg.search_music(acc, peer, offset_id=offset, min_id=int(ch["max_id"]))
                    if not msgs:
                        break
                    total_new += consume(msgs, count)
                    ids = [int(m.id) for m in msgs]
                    ch["max_id"] = max(int(ch.get("max_id", 0)), max(ids))
                    offset = min(ids)
                    if len(msgs) < 100:
                        break
                    time.sleep(0.1)
            if not quick or not ch.get("max_id"):
                if depth > int(ch.get("depth_seen", 0)):
                    ch["depth_seen"] = depth
                    ch["end"] = False
                while not ch.get("end") and self.catalog.channel_count(cid) < depth and not self._stop_ev.is_set():
                    before = int(ch.get("min_id") or 0)
                    msgs, count = self.tg.search_music(acc, peer, offset_id=before)
                    if not msgs:
                        ch["end"] = True
                        break
                    total_new += consume(msgs, count)
                    ids = [int(m.id) for m in msgs]
                    ch["max_id"] = max(int(ch.get("max_id", 0)), max(ids))
                    lowest = min(ids)
                    if before and lowest >= before:
                        ch["end"] = True
                    ch["min_id"] = min(before, lowest) if before else lowest
                    time.sleep(0.1)
            ch["ts"] = int(time.time())
            ch.pop("err", None)
            self.catalog.jf.touch()
            wlog("индекс %s: +%d, всего %d" % (ch.get("title"), total_new, self.catalog.channel_count(cid)))
            return total_new
        except TgError as e:
            ch["err"] = e.text
            self.catalog.jf.touch()
            wlog("индекс %s: ошибка %s" % (ch.get("title"), e.text))
            return 0
        except Exception:
            ch["err"] = "сбой индексации"
            wlog_exc("index")
            return 0
        finally:
            self.index_state.pop(cid, None)
    def _index_profile(self, ch):
        acc = int(ch.get("acc", 0))
        cid = int(ch["id"])
        state = {"total": 0, "pages": 0}
        self.index_state[cid] = state
        try:
            docs = self.tg.saved_music(acc, state)
            uid = self_user_id(acc)
            now = int(time.time())
            entries = []
            msgs = {}
            for i, doc in enumerate(docs):
                msg = profile_msg(acc, doc, uid)
                meta = extract_meta(msg)
                if meta is None:
                    continue
                meta["dt"] = now - i
                did = int(doc.id)
                entries.append((did, meta))
                msgs[did] = msg
            prev = {int(e[0]) for e in self.catalog.jf.data["tracks"].get(str(cid), [])}
            added, removed = self.catalog.set_entries(cid, entries)
            for did, msg in msgs.items():
                self.catalog.remember("%d:%d" % (cid, did), msg)
            ch["ts"] = now
            ch["end"] = True
            ch.pop("err", None)
            self.catalog.jf.touch()
            self.catalog.rebuild()
            self._profile_likes([m for did, m in entries if did not in prev])
            wlog("музыка профиля: %d треков, +%d, -%d" % (len(entries), added, removed))
            return added
        except TgError as e:
            ch["err"] = e.text
            self.catalog.jf.touch()
            wlog("музыка профиля: ошибка %s" % e.text)
            return 0
        except Exception:
            ch["err"] = "сбой индексации"
            wlog_exc("profile music")
            return 0
        finally:
            self.index_state.pop(cid, None)
    def _profile_likes(self, metas):
        liked = 0
        for m in metas:
            a, t = m.get("a", ""), m.get("t", "")
            tk, ak = track_key(a, t), artist_key(a)
            if not tk or self.profile.is_liked(tk) or self.profile.is_disliked(tk):
                continue
            self.profile.record(tk, ak, a, t, "like")
            with self.engine.lock:
                self.engine._learn(tk, ak, "like")
            liked += 1
        if liked:
            with self.engine.lock:
                self.engine._refresh_sv()
            if self.active:
                self._invalidate_tentative()
        return liked
    def add_profile_music(self, *args):
        acc = UserConfig.selectedAccount
        cid = profile_cid(acc)
        if self.catalog.channel(cid):
            toast_info(tl("Музыка профиля уже в источниках"))
            return
        ch = self.catalog.add_channel(cid, acc, "Музыка профиля", "")
        ch["kind"] = PROFILE_KIND
        self.catalog.jf.touch()
        self._start_index(ch)
        self._panel_refresh()
    def _warm_similar(self, limit=10):
        if not self.sim.source():
            return
        names = [name for ak, _, name in self.profile.top_artists(30, 0.2) if not self.sim.has_similar(ak)][:limit]
        for name in names:
            self._safe_net(lambda n=name: self.sim.fetch_similar(n))
    def _enrich_top_candidates(self, limit=15):
        if not self.sim.lfm_ok():
            return
        seen = set()
        for _, pk in self.engine.base_rank[:200]:
            tr = self.catalog.items.get(pk)
            if not tr or not tr.ak or tr.ak in seen or self.sim.has_info(tr.ak):
                continue
            seen.add(tr.ak)
            name = primary_artist(tr.a)
            self._safe_net(lambda n=name: self.sim.fetch_info(n))
            if len(seen) >= limit:
                break
    def _enrich_bg(self):
        if not self.sim.source():
            return
        self._warm_similar(limit=5)
        names = {}
        for i, tr in enumerate(list(self.catalog.items.values())):
            if not i & 127:
                breathe()
            if tr.ak and tr.ak not in names:
                names[tr.ak] = primary_artist(tr.a)
        with self.engine.lock:
            hot = sorted(((v, ak) for ak, v in self.engine.session.items() if v > 0.5), reverse=True)[:4]
        for _, ak in hot:
            if ak in names and not self.sim.has_similar(ak):
                self._safe_net(lambda n=names[ak]: self.sim.fetch_similar(n))
        if self.engine.effective_character() in (3, COLD_CHARACTER):
            self._enrich_top_candidates(15)
    def _genre_kick(self):
        if self.get_setting("track_genres", True) and self.catalog.items:
            self.genre_q.submit("genres", self._genres_bg)
    def _tag_track(self, tr):
        labels, year = self.yandex.track_info(tr.a, tr.t)
        if not labels and tr.ak and not self.genres.has_artist(tr.ak):
            self.genres.put_artist(tr.ak, self.yandex.artist_labels(tr.a))
        if not labels and not self.genres.artist_known(tr.ak):
            try:
                labels = self.itunes.track_labels(tr.a, tr.t)
            except NetError:
                labels = []
        self.genres.put(tr.tk, labels, year)
    def _genres_bg(self):
        if time.time() < self._genre_retry_at:
            return
        fails = 0
        while not self._stop_ev.is_set():
            batch, done, total = self.genres.pending(list(self.catalog.items.values()))
            self.genre_progress = (done, total)
            if not batch:
                return
            for tr in batch:
                if self._stop_ev.is_set():
                    return
                try:
                    self._tag_track(tr)
                except NetError as e:
                    fails += 1
                    if fails >= 5:
                        self._genre_retry_at = time.time() + 300
                        wlog("жанры: пауза 5 минут (%s)" % e)
                        return
                    continue
                fails = 0
                done += 1
                self.genre_progress = (done, total)
    def _should_scrobble(self, p):
        if not self.get_setting("scrobble", True) or not self.lastfm.can_scrobble():
            return False
        if int(self.get_setting("scrobble_scope", 0)) == 1 and not p.in_wave:
            return False
        return True
    def _now_playing_bg(self, p):
        try:
            self.lastfm.now_playing(p.a or "Unknown", p.t, p.d)
        except LastFmError as e:
            self._lfm_error(e)
        except Exception:
            wlog_exc("now playing")
    def _scrobble_flush_bg(self):
        if not self.lastfm.can_scrobble():
            return
        with self.profile.jf.lock:
            batch = list(self.profile.jf.data["sq"][:50])
        if not batch:
            return
        try:
            self.lastfm.scrobble(batch)
            with self.profile.jf.lock:
                del self.profile.jf.data["sq"][: len(batch)]
                self.profile.jf.touch()
            wlog("скробблов отправлено: %d" % len(batch), debug=True)
        except LastFmError as e:
            self._lfm_error(e)
        except Exception:
            wlog_exc("scrobble")
    def _lfm_error(self, e):
        wlog(str(e))
        if e.code == 9:
            self.set_setting("lfm_session", "")
            toast_err(tl("Last.fm: сессия истекла, войдите заново"))
    def lfm_login(self, *args):
        if not self.lastfm.key or not self.lastfm.secret:
            toast_err(tl("Сначала введите API key и Shared secret Last.fm"))
            return
        def bg():
            try:
                token = self.lastfm.get_token()
            except Exception as e:
                toast_err("Last.fm: %s" % e)
                return
            self.set_setting("lfm_pending_token", token)
            self.set_setting("lfm_token_ts", int(time.time()))
            url = "https://www.last.fm/api/auth/?api_key=%s&token=%s" % (self.lastfm.key, token)
            ui(lambda: self._open_url(url))
            toast_info(tl("Разрешите доступ в браузере и вернитесь в Telegram"))
        self.net_q.submit("lfm_token", bg)
    def lfm_finish(self, *args):
        self.net_q.submit("lfm_session", self._lfm_finish_bg)
    def _lfm_finish_bg(self):
        token = self.get_setting("lfm_pending_token", "")
        if not token:
            return
        if time.time() - int(self.get_setting("lfm_token_ts", 0) or 0) > 3600:
            self.set_setting("lfm_pending_token", "")
            return
        try:
            key, name = self.lastfm.get_session(token)
        except LastFmError as e:
            if e.code == 14:
                return
            toast_err(str(e))
            return
        except Exception:
            wlog_exc("lfm session")
            return
        if key:
            self.set_setting("lfm_session", key)
            self.set_setting("lfm_user", name or "")
            self.set_setting("lfm_pending_token", "")
            self._refresh_settings()
            toast_ok(tl("Last.fm: вошли как %s") % (name or "?"))
    def lfm_logout(self, *args):
        self.set_setting("lfm_session", "")
        self.set_setting("lfm_user", "")
        self._refresh_settings()
        toast_info(tl("Вы вышли из Last.fm"))
    def _open_url(self, url):
        from android.content import Intent
        from android.net import Uri
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ApplicationLoader.applicationContext.startActivity(intent)
    def _current_keys(self):
        mo = self._playing()
        if mo is None:
            return None, None
        meta = mo_meta(mo)
        if not meta:
            return mo, None
        return mo, meta
    def action_like(self):
        mo, meta = self._current_keys()
        if not meta:
            toast_err(tl("Сейчас не играет музыка"))
            return
        self._toggle_like(meta["a"], meta["t"], mo)
    def api_toggle_like(self, artist, title):
        if not title:
            return False
        return self._toggle_like(str(artist or ""), str(title), None)
    def _toggle_like(self, artist, title, mo):
        tk, ak = track_key(artist, title), artist_key(artist)
        if self.profile.is_liked(tk):
            self.profile.record(tk, ak, artist, title, "unlike")
            self.engine.on_feedback(tk, ak, "unlike", False)
            toast_info(tl("Убрано из «Нравится»"))
            return False
        self.profile.record(tk, ak, artist, title, "like")
        self.engine.on_feedback(tk, ak, "like", self.active and mo is not None and self._is_wave_key(mo_key(mo)))
        toast_ok(tl("Нравится: %s") % title)
        if ak and not self.sim.has_similar(ak):
            self.net_q.submit("sim_" + ak, lambda: self._safe_net(lambda: self.sim.fetch_similar(artist)))
        if self.active:
            self._invalidate_tentative()
        return True
    def wave_neighbor(self, d):
        if not self.active:
            return None
        mo = self._playing()
        if mo is None:
            return None
        key = mo_key(mo)
        if not self._is_wave_key(key):
            return None
        i = self._timeline_index(key)
        if i < 0:
            return None
        it = None
        if d < 0:
            it = self.timeline[i - 1] if i > 0 else None
        elif i < len(self.timeline) - 1:
            it = self.timeline[i + 1]
        else:
            it = next((x for x in self.tentative if self._still_wanted(x)), None)
        if it is None:
            return None
        tr = self.catalog.items.get(it.pk)
        name = (tr.a if tr is not None else "") or ""
        if not name:
            try:
                name = str(it.mo.getMusicAuthor() or "")
            except Exception:
                name = ""
        return it, name.strip() or "…"
    def swipe_track(self, d, item=None):
        mc = MediaController.getInstance()
        mo = self._playing()
        if mo is None:
            return False
        if not (self.active and self._is_wave_key(mo_key(mo))):
            if d > 0:
                mc.playNextMessage()
            else:
                mc.playPreviousMessage()
            return True
        if d > 0:
            if item is None:
                mc.playNextMessage()
                return True
            try:
                prog = float(mo.audioProgress)
            except Exception:
                prog = None
            self._finalize("next", prog)
            if item in self.tentative:
                self.tentative.remove(item)
            self._play_item(item)
            return True
        if item is None:
            return False
        try:
            item.mo.resetPlayingProgress()
        except Exception:
            pass
        self._play_item(item)
        return True
    def seek_to(self, frac):
        mc = MediaController.getInstance()
        mo = mc.getPlayingMessageObject()
        if mo is not None:
            mc.seekToProgress(mo, jfloat(max(0.0, min(1.0, float(frac)))))
    def action_dislike(self):
        mo, meta = self._current_keys()
        if not meta:
            toast_err(tl("Сейчас не играет музыка"))
            return
        self._record_explicit(mo, meta, "dislike")
        toast_info(tl("Больше не поставлю этот трек"))
        MediaController.getInstance().playNextMessage()
    def _record_explicit(self, mo, meta, outcome):
        key = mo_key(mo)
        with self.cur_lock:
            p = self.cur
        if p is not None and p.key == key:
            self._finalize("dislike", explicit=outcome)
            return
        tk, ak = track_key(meta["a"], meta["t"]), artist_key(meta["a"])
        self.profile.record(tk, ak, meta["a"], meta["t"], outcome)
        in_wave = self.active and self._is_wave_key(key)
        self.engine.on_feedback(tk, ak, outcome, in_wave)
        if in_wave:
            self._streak_after(outcome)
    def _streak_after(self, outcome):
        before = self.profile.streak()[0]
        after = self.profile.streak_update(outcome)
        tier = streak_tier(after)
        if tier > streak_tier(before) and self.get_setting("show_streak", True):
            toast_ok(tl("Серия %d: %s") % (after, tier_name(tier)))
    def action_ban(self):
        mo, meta = self._current_keys()
        if not meta or not meta.get("a"):
            toast_err(tl("Не удалось определить исполнителя"))
            return
        ak = artist_key(meta["a"])
        self.profile.ban(ak, primary_artist(meta["a"]))
        self._record_explicit(mo, meta, "dislike")
        toast_info(tl("%s скрыт(а) из волны") % primary_artist(meta["a"]))
        MediaController.getInstance().playNextMessage()
    def action_track_wave(self):
        mo = self._playing()
        if mo is None:
            toast_err(tl("Сейчас не играет музыка"))
            return
        self.start_wave(seed_mo=mo)
    def alert_attach(self, alert):
        opts = self._alert_options(alert)
        if opts is None:
            return
        opts.addSubItem(ALERT_LIKE, icon_id("msg_fave"), tl("Нравится"))
        opts.addSubItem(ALERT_DISLIKE, icon_id("msg_block"), tl("Не нравится"))
        opts.addSubItem(ALERT_BAN, icon_id("msg_cancel"), tl("Не предлагать исполнителя"))
        opts.addSubItem(ALERT_PANEL, icon_id("msg_filled_data_music"), tl("Моя волна"))
        if alert not in self.alerts:
            self.alerts.append(alert)
            del self.alerts[:-3]
        self.alert_refresh(alert)
    def _alert_options(self, alert):
        try:
            f = java_class("org.telegram.ui.Components.AudioPlayerAlert").getDeclaredField("optionsButton")
            f.setAccessible(True)
            return f.get(alert)
        except Exception:
            return None
    def alert_refresh(self, alert):
        opts = self._alert_options(alert)
        if opts is None:
            return
        music = self._playing() is not None
        try:
            opts.setSubItemShown(ALERT_LIKE, music)
            opts.setSubItemShown(ALERT_DISLIKE, music)
            opts.setSubItemShown(ALERT_BAN, music)
        except Exception:
            pass
    def alert_click(self, item_id):
        actions = {
            ALERT_LIKE: self.action_like,
            ALERT_DISLIKE: self.action_dislike,
            ALERT_BAN: self.action_ban,
            ALERT_PANEL: self.ui_wave_panel,
        }
        fn = actions.get(item_id)
        if fn is None:
            return False
        fn()
        return True
    def _bulletin_default(self):
        return self.hook_status.get("M3-плеер") != "ok"
    def _wave_menu_items(self):
        _, meta = self._current_keys()
        items = [("msg_filled_data_music", tl("Моя волна"), self.ui_wave_panel)]
        if meta:
            liked = self.profile.is_liked(track_key(meta["a"], meta["t"]))
            items.append(("msg_unfave" if liked else "msg_fave", tl("Убрать из «Нравится»") if liked else tl("Нравится"), self.action_like))
        if self.active and meta:
            items.append(("msg_block", tl("Не нравится"), self.action_dislike))
            items.append(("msg_cancel", tl("Не предлагать исполнителя"), self.action_ban))
        return items
    def m3_menu(self, opts):
        sheet = _field(M3_CLASS, "instance").get(None)
        if sheet is None:
            return
        more = _field(M3_CLASS, "moreButton").get(sheet)
        anchor = _field(ITEM_OPTIONS, "scrimView").get(opts)
        if more is None or anchor is None or not anchor.equals(more):
            return
        if self._m3_last is not None and opts.equals(self._m3_last):
            return
        self._m3_last = opts
        opts.addGap()
        for icon, text, fn in self._wave_menu_items():
            opts.add(icon_id(icon), text, JRunnable(lambda f=fn: ui(f)))
    def _track_bulletin(self, mo):
        meta = mo_meta(mo) or {}
        text = "%s — %s" % (meta.get("a") or "?", meta.get("t") or "?")
        try:
            from org.telegram.messenger import R as R_tg
            BulletinHelper.show_with_button(text, R_tg.raw.info, tl("Не нравится"), lambda *a: ui(self.action_dislike))
        except Exception:
            toast_info(text)
    def ui_toggle_channel_from_ctx(self, ctx):
        chat = ctx_get(ctx, "chat")
        did = ctx_get(ctx, "dialog_id")
        acc = ctx_get(ctx, "account")
        try:
            acc = int(acc) if acc is not None else UserConfig.selectedAccount
        except Exception:
            acc = UserConfig.selectedAccount
        if chat is None and did:
            try:
                chat = MessagesController.getInstance(acc).getChat(Long.valueOf(-int(did)))
            except Exception:
                chat = None
        if chat is None or not ChatObject.isChannel(chat):
            toast_err(tl("Источником может быть только канал или супергруппа"))
            return
        cid = int(chat.id)
        if self.catalog.channel(cid) and not self.catalog.channel(cid).get("ml"):
            self.catalog.remove_channel(cid)
            toast_info(tl("Канал «%s» убран из Моей волны") % chat.title)
            self._refresh_settings()
            return
        self._add_channel_chat(acc, chat)
    def _chat_username(self, chat):
        try:
            u = ChatObject.getPublicUsername(chat)
            if u:
                return str(u)
        except Exception:
            pass
        try:
            return str(chat.username or "")
        except Exception:
            return ""
    def _add_channel_chat(self, acc, chat):
        ch = self.catalog.add_channel(int(chat.id), acc, str(chat.title or ""), self._chat_username(chat))
        if ch.pop("ml", None):
            ch["end"] = False
            ch["depth_seen"] = 0
            ch["ts"] = 0
        self._start_index(ch)
    def add_saved(self, *args):
        acc = UserConfig.selectedAccount
        cid = saved_cid(acc)
        if self.catalog.channel(cid):
            toast_info(tl("Избранное уже в источниках"))
            return
        ch = self.catalog.add_channel(cid, acc, "Избранное", "")
        self._start_index(ch)
        self._panel_refresh()
    def _start_index(self, ch):
        toast_info(tl("«%s» добавлен, индексирую музыку…") % ch_title(ch))
        self._refresh_settings()
        def bg():
            n = self._index_channel(ch)
            self.catalog.rebuild()
            cnt = self.catalog.channel_count(ch["id"])
            if ch.get("err"):
                toast_err("«%s»: %s" % (ch_title(ch), tl(str(ch["err"]))))
            else:
                toast_ok(tl("«%s»: %d треков (+%d)") % (ch_title(ch), cnt, n))
            self._refresh_settings()
            self._genre_kick()
        self.index_q.submit("index_%s" % ch["id"], bg)
    def add_channel_by_text(self, text):
        u = (text or "").strip()
        if not u:
            return
        if "joinchat" in u or "/+" in u or u.startswith("+") or "/c/" in u:
            toast_err(tl("Приватный канал добавьте через ⋮ внутри самого канала"))
            return
        username = parse_channel_ref(u)
        if not username:
            toast_err(tl("Не похоже на @username канала"))
            return
        acc = UserConfig.selectedAccount
        def bg():
            try:
                chat = self.tg.resolve_username(acc, username)
            except TgError as e:
                toast_err("@%s: %s" % (username, e.text))
                return
            if chat is None or not ChatObject.isChannel(chat):
                toast_err(tl("@%s — это не канал") % username)
                return
            ui(lambda: self._add_channel_chat(acc, chat))
        self.wave_q.submit("resolve_" + username, bg)
    def music_library(self):
        try:
            inst = getattr(self, "_ml_inst", None)
            if inst is not None:
                if inst.api_alive():
                    return inst
                self._ml_inst = None
            now = time.time()
            if now - getattr(self, "_ml_miss_at", 0.0) < 5.0:
                return None
            self._ml_miss_at = now
            module = next((m for m in list(sys.modules.values()) if getattr(m, "__id__", None) == "music_library"), None)
            cls = getattr(module, "MusicLibraryPlugin", None) if module is not None else None
            if cls is None:
                return None
            import gc
            for obj in gc.get_referrers(cls):
                if type(obj) is cls and hasattr(obj, "api_lists"):
                    try:
                        if obj.api_alive():
                            self._ml_inst = obj
                            return obj
                    except Exception:
                        pass
        except Exception:
            wlog_exc("music library lookup")
        return None
    def _ml_selected(self):
        return self.catalog.jf.data.setdefault("ml_lists", {})
    def _ml_summary(self):
        if not hasattr(self, "catalog"):
            return ""
        n = len(self._ml_selected())
        if self.music_library() is None:
            return tl("Нужен плагин Music Library") + ((" · " + tl("подключено %d") % n) if n else "")
        return tl("Плейлисты и каналы вашей библиотеки") + ((" · " + tl("подключено %d") % n) if n else "")
    def _ml_source_usernames(self):
        return {str(c.get("username") or "").lower() for c in self.catalog.channels.values() if not c.get("ml") and c.get("username")}
    def _ml_page(self):
        ml = self.music_library()
        if ml is None:
            return [Text(text=tl("Нужен плагин Music Library"), icon="msg_info",
                         subtext=tl("Установите и включите Music Library, чтобы подключать её плейлисты"))]
        try:
            live, lists = ml.api_live(), ml.api_lists()
        except Exception:
            wlog_exc("music library api")
            live, lists = [], []
        sel = self._ml_selected()
        have = self._ml_source_usernames()
        rows = [Header(text=tl("Каналы библиотеки"))]
        if not live:
            rows.append(Text(text=tl("Список пуст")))
        for x in live:
            on = str(x["u"]).lower() in have
            sub = "@%s · %s" % (x["u"], tl("%d треков") % max(0, int(x.get("count", 0))))
            if on:
                sub += " · ✓ " + tl("источник")
            rows.append(Text(text=str(x["title"]), subtext=sub, icon="msg_channel",
                             on_click=lambda v, u=x["u"], on=on: ui(lambda: self._ml_add_channel(u, on))))
        rows.append(Header(text=tl("Мои плейлисты")))
        if not lists:
            rows.append(Text(text=tl("Список пуст")))
        for x in lists:
            on = x["id"] in sel
            sub = tl("%d треков") % len(x["tracks"]) + " · " + (("✓ " + tl("в волне")) if on else tl("нажмите, чтобы подключить"))
            rows.append(Text(text=str(x["name"]), subtext=sub, icon="msg_filled_data_music",
                             on_click=lambda v, lid=x["id"], name=x["name"]: ui(lambda: self._ml_toggle(lid, name))))
        rows.append(Divider(text=tl("Канал из библиотеки становится обычным источником. Плейлист добавляет в волну только свои треки и сам обновляется вместе с библиотекой.")))
        return rows
    def _ml_add_channel(self, u, on):
        if on:
            toast_info(tl("Уже источник волны"))
            return
        self.add_channel_by_text("@" + str(u))
    def _ml_toggle(self, lid, name):
        sel = self._ml_selected()
        if lid in sel:
            sel.pop(lid, None)
            toast_info(tl("Плейлист «%s» отключён от волны") % name)
        else:
            sel[lid] = name
            toast_ok(tl("Плейлист «%s» подключён к волне") % name)
        self.catalog.jf.touch()
        self._ml_sync_kick(force=True)
        self._refresh_settings()
    def _ml_sync_kick(self, force=False):
        if not hasattr(self, "catalog"):
            return
        if not self._ml_selected() and not any(c.get("ml") for c in self.catalog.channels.values()):
            return
        self.index_q.submit("ml_sync", lambda: self._ml_sync(force))
    def _ml_sync(self, force=False):
        import hashlib as _h
        sel = self._ml_selected()
        ml = self.music_library()
        if ml is None:
            return
        try:
            lists = {x["id"]: x for x in ml.api_lists()}
        except Exception:
            wlog_exc("music library api")
            return
        for lid in [k for k in sel if k not in lists]:
            sel.pop(lid, None)
            self.catalog.jf.touch()
        want = {}
        for lid in sel:
            for t in lists[lid]["tracks"]:
                cid = int(t.get("c") or 0)
                if cid:
                    want.setdefault(cid, {})[int(t["m"])] = t
        fp = _h.md5(repr(sorted((c, m) for c in want for m in want[c])).encode()).hexdigest()
        if not force and fp == self.catalog.jf.data.get("ml_fp"):
            return
        acc = UserConfig.selectedAccount
        changed = False
        for ch in list(self.catalog.channels.values()):
            if ch.get("ml") and int(ch["id"]) not in want:
                self.catalog.remove_channel(int(ch["id"]))
                changed = True
        for cid, mids in want.items():
            ch = self.catalog.channel(cid)
            if ch is None:
                u = str(next(iter(mids.values())).get("u") or "")
                username = "" if (u.startswith("c") and u[1:].isdigit()) else u
                ch = self.catalog.add_channel(cid, acc, "Music Library · " + ("@" + username if username else str(cid)), username)
                ch["ml"] = True
                ch["end"] = True
                ch["ts"] = int(time.time())
                changed = True
            if ch.get("ml"):
                with self.catalog.jf.lock:
                    lst = self.catalog.jf.data["tracks"].get(str(cid), [])
                    keep = [e for e in lst if int(e[0]) in mids]
                    if len(keep) != len(lst):
                        self.catalog.jf.data["tracks"][str(cid)] = keep
                        self.catalog.jf.touch()
                        changed = True
            entries = [(mid, {"a": t.get("a", ""), "t": t.get("t", ""), "d": int(t.get("d") or 0)}) for mid, t in mids.items()]
            if self.catalog.add_entries(cid, entries):
                changed = True
        self.catalog.jf.data["ml_fp"] = fp
        self.catalog.jf.touch()
        if changed:
            self.catalog.rebuild()
            self._vibes_kick(force=True)
            self._refresh_settings()
    def reindex_all(self, *args):
        def bg():
            for ch in [c for c in list(self.catalog.channels.values()) if not c.get("ml")]:
                self._index_channel(ch, quick=False)
            self.catalog.rebuild()
            toast_ok(tl("Каналы обновлены: %d треков") % len(self.catalog.items))
            self._refresh_settings()
            self._genre_kick()
        if self.index_q.submit("reindex", bg):
            toast_info(tl("Обновляю каналы…"))
    def _activity(self):
        frag = get_last_fragment()
        return frag.getParentActivity() if frag is not None else None
    def _items_dialog(self, title, items, handlers):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title(title)
        def on_item(bld, which):
            bld.dismiss()
            fn = handlers[which] if 0 <= which < len(handlers) else None
            if fn:
                ui(fn)
        b.set_items(items, on_item)
        b.set_negative_button(tl("Закрыть"), lambda bld, w: bld.dismiss())
        b.show()
    def _message_dialog(self, title, message, copy_text=None):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title(title)
        b.set_message(message)
        b.set_positive_button("OK", lambda bld, w: bld.dismiss())
        if copy_text:
            def _copy(bld, w):
                try:
                    from android_utils import copy_to_clipboard
                    copy_to_clipboard(copy_text)
                except Exception:
                    pass
                bld.dismiss()
            b.set_neutral_button(tl("Копировать"), _copy)
        b.show()
    def _jfield(self, obj, name):
        cache = self.__dict__.setdefault("_jfields", {})
        try:
            key = (str(obj.getClass().getName()), name)
        except Exception:
            return None
        f = cache.get(key, False)
        if f is False:
            f = None
            k = obj.getClass()
            while k is not None:
                try:
                    f = k.getDeclaredField(name)
                    f.setAccessible(True)
                    break
                except Exception:
                    f = None
                    k = k.getSuperclass()
            cache[key] = f
        try:
            return f.get(obj) if f is not None else None
        except Exception:
            return None
    def _wave_pair(self):
        return next(((b, t) for b, t in getattr(self, "_tabs", []) if t.getParent() is not None), None)
    def _pager_end(self, act):
        scr = getattr(self, "_screen", None)
        if scr is not None and scr.is_open():
            scr._select_tab(True)
    def ui_wave_screen(self, *args):
        scr = getattr(self, "_screen", None)
        if scr is not None and scr.is_open():
            if scr.alive():
                scr.close()
                return
            scr.drop()
            scr = None
        pair = next(((b, t) for b, t in getattr(self, "_tabs", []) if t.getParent() is not None and bool(b.isAttachedToWindow())), None)
        host = None
        if pair is not None:
            wrapper = pair[0].getParent()
            host = wrapper.getParent() if wrapper is not None else None
        if host is None:
            self.hook_status["Экран волны"] = tl("панель вкладок не на экране — открыта панель")
            self.ui_wave_panel()
            return
        t0 = time.time()
        try:
            reused = scr is not None and scr.can_reuse(host, pair[0], pair[1])
            if not reused:
                if scr is not None:
                    scr.drop()
                scr = WaveScreen(self, host, pair[0], pair[1])
            self._screen = scr
            scr.show()
            self.hook_status["Экран волны"] = "ok, %d ms%s" % (int((time.time() - t0) * 1000), tl(" (готовый)") if reused else "")
        except Exception as e:
            wlog_exc("wave screen")
            try:
                if self._screen is not None:
                    self._screen.drop()
            except Exception:
                pass
            self._screen = None
            self.hook_status["Экран волны"] = tl("ошибка: %s") % ("%s: %s" % (type(e).__name__, e))
            toast_err(tl("Экран волны не открылся: %s") % e)
            self.ui_wave_panel()
    def ui_wave_panel(self, *args):
        act = self._activity()
        if act is None:
            return
        try:
            if self._panel is not None:
                self._panel.close()
            self._panel = WavePanel(self, act)
            self._panel.show()
        except Exception:
            wlog_exc("panel")
            self._panel = None
            toast_err(tl("Панель волны не открылась — открываю настройки"))
            self.open_settings()
    def panel_status(self):
        if self.wave_q.busy("start"):
            lines = [tl("Настраиваю волну…")]
        else:
            lines = [tl("Волна играет") if self.active else tl("Волна не запущена")]
        _, meta = self._current_keys()
        if meta:
            lines.append("%s — %s" % (meta.get("a") or "?", meta.get("t") or "?"))
        if self.engine.mood() is not None and not self.moods.ready():
            lines.append(tl("Загружаю настроения…") if self.net_q.busy("moods") else tl("Настроения загрузятся при запуске волны"))
        return "\n".join(lines)
    def _panel_refresh(self):
        if getattr(self, "_pr_queued", False):
            return
        self._pr_queued = True
        def _do():
            self._pr_queued = False
            panel = self._panel
            if panel is not None and panel.is_open():
                panel.render()
            scr = getattr(self, "_screen", None)
            if scr is not None and scr.is_open():
                scr.refresh()
            bar = self._bar
            if bar is not None:
                self._bar_safe(bar.update)
            btns = self._btns
            if btns is not None:
                self._bar_safe(btns.refresh)
        try:
            ui(_do)
        except Exception:
            self._pr_queued = False
            raise
    def _set_mode(self, key, value):
        self.set_setting(key, value)
        if key == "mood":
            self._fresh_played = True
            self.set_setting("vibe", ("m:%d" % (int(value) - 1)) if value else "")
        if key == "mood" and value:
            self._mood_kick()
        self.on_mode_changed()
    def _on_mood_setting(self, value):
        self._set_mode("mood", int(value))
    def on_mode_changed(self, *args):
        self._mode_gen += 1
        gen = self._mode_gen
        if not self.active:
            return
        def later():
            if gen == self._mode_gen and self.active:
                self.wave_q.submit("mode", self._mode_bg)
        ui(later, 800)
    def _mode_bg(self):
        if getattr(self, "_fresh_played", False):
            self._fresh_played = False
            self.engine.reset_played()
        cnt = self._recompute_for_mood()
        self._rc_ts = time.time()
        mood = self.engine.mood()
        if (mood is not None or self.engine.vibe()) and cnt == 0:
            toast_err(self._no_mood_text(mood))
            return
        play_now, self._play_now = getattr(self, "_play_now", False), False
        def _apply():
            if not self.active:
                return
            self.timeline = self.timeline[: self.ptr + 1]
            self.tentative = []
            if play_now:
                self.play_when_ready = True
                self._refill_tries = 0
                self._wait_by_stop = False
            else:
                self._sync_playlist()
            self.wave_q.submit("refill", self._refill_bg)
        ui(_apply)
        toast_info(tl("Волна перестроена"))
        self.net_q.submit("enrich", self._enrich_bg)
    def _vibes_kick(self, force=False):
        vb = getattr(self, "vibes", None)
        if vb is None or vb.building or not self.catalog.items:
            return
        if not force and vb.items() and vb.age() < 600:
            return
        vb.building = True
        def bg():
            try:
                items = vb.build(self.engine, self.catalog, self.profile)
                preload_assets(["wave/glyph_%s.png" % vibe_glyph(vibe_parse(it["id"])) for it in items])
                scr = getattr(self, "_screen", None)
                if scr is not None and scr.is_open():
                    ui(lambda: scr.refresh(force=True))
            except Exception:
                wlog_exc("vibes")
            finally:
                vb.building = False
        threading.Thread(target=bg, name="MyWave-vibes", daemon=True).start()
    def _set_vibe(self, vid, artist_name=None):
        v = vibe_parse(vid)
        self.set_setting("vibe", vibe_id(v))
        self.set_setting("mood", (v["m"] + 1) if v.get("m") is not None else 0)
        if v.get("m") is not None:
            self._mood_kick()
        seed = (v["a"], artist_name or v["a"]) if v.get("a") else None
        if not self.active:
            self.start_wave(seed_artist=seed)
            return
        if seed:
            self.engine.new_session(seed[0])
            self.net_q.submit("seed_sim", lambda: self._safe_net(lambda: self.sim.fetch_similar(seed[1])))
        self._play_now = True
        self._fresh_played = True
        self._mode_gen += 1
        self.wave_q.submit("mode", self._mode_bg)
    def artist_photo(self, ak, name, done):
        bmp = self._photo_bmps.get(ak)
        if bmp is not None:
            done(bmp)
            return
        import hashlib as _h
        folder = os.path.join(self.data_dir, "artists")
        path = os.path.join(folder, _h.sha1(ak.encode("utf-8")).hexdigest()[:16] + ".jpg")
        miss = path + ".none"
        waiters = self._photo_wait.setdefault(ak, [])
        waiters.append(done)
        if len(waiters) > 1:
            return

        def deliver():
            b = None
            try:
                from android.graphics import BitmapFactory
                b = BitmapFactory.decodeFile(path)
            except Exception:
                wlog_exc("artist photo")
            if b is not None:
                self._photo_bmps[ak] = b

            def give():
                for fn in self._photo_wait.pop(ak, []):
                    if b is not None:
                        try:
                            fn(b)
                        except Exception:
                            pass
            ui(give)
        if os.path.exists(path):
            self.photo_q.submit("decode:" + ak, deliver)
            return
        try:
            if os.path.exists(miss) and time.time() - os.path.getmtime(miss) < 3 * 86400:
                self._photo_wait.pop(ak, None)
                return
        except Exception:
            pass

        def bg():
            url = None
            for src in ("yandex", "deezer"):
                try:
                    if src == "yandex":
                        url = self.yandex.artist_cover(name)
                    elif self._deezer_on():
                        url = self.deezer.artist_picture(name)
                except Exception as e:
                    wlog("фото %s (%s): %s" % (name, src, e), debug=True)
                if url:
                    break
            try:
                os.makedirs(folder, exist_ok=True)
                if url:
                    import requests
                    r = requests.get(url, timeout=(6, 15), headers=UA)
                    if r.status_code == 200 and r.content:
                        with open(path + ".tmp", "wb") as f:
                            f.write(r.content)
                        os.replace(path + ".tmp", path)
                if not os.path.exists(path):
                    with open(miss, "w") as f:
                        f.write(url or "")
            except Exception as e:
                wlog("фото %s: %s" % (name, e), debug=True)
            deliver()
        self.photo_q.submit("photo:" + ak, bg)
    def ui_add_channel_dialog(self, *args, after=None):
        act = self._activity()
        if act is None:
            return
        from android.widget import EditText
        et = EditText(act)
        et.setHint(tl("@channel или t.me/channel"))
        et.setSingleLine(True)
        try:
            from org.telegram.ui.ActionBar import Theme
            et.setTextColor(Theme.getColor(Theme.key_dialogTextBlack))
            et.setHintTextColor(Theme.getColor(Theme.key_dialogTextHint))
        except Exception:
            pass
        try:
            from org.telegram.messenger import AndroidUtilities
            pad = AndroidUtilities.dp(20)
            et.setPadding(pad, pad // 2, pad, pad // 2)
        except Exception:
            pass
        b = AlertDialogBuilder(act)
        b.set_title(tl("Добавить канал"))
        b.set_message(tl("Публичный канал по @username или ссылке. Приватный — через ⋮ внутри канала."))
        b.set_view(et)
        def ok(bld, w):
            text = str(et.getText())
            bld.dismiss()
            self.add_channel_by_text(text)
            if after:
                ui(after, 600)
        def cancel(bld, w):
            bld.dismiss()
            if after:
                ui(after, 300)
        b.set_positive_button(tl("Добавить"), ok)
        b.set_negative_button(tl("Отмена"), cancel)
        b.show()
    def ui_channel_dialog(self, cid):
        ch = self.catalog.channel(cid)
        if not ch:
            return
        def remove():
            self.catalog.remove_channel(cid)
            toast_info(tl("Канал убран"))
            self._refresh_settings()
        def reindex_bg():
            self._index_channel(ch)
            self.catalog.rebuild()
            toast_ok(tl("«%s»: %d треков") % (ch_title(ch), self.catalog.channel_count(cid)))
            self._refresh_settings()
        def reindex():
            ch["end"] = False
            self.index_q.submit("index_%s" % cid, reindex_bg)
        self._items_dialog(ch_title(ch) or str(cid), [tl("Переиндексировать"), tl("Убрать из волны")], [reindex, remove])
    def ui_stats(self, *args):
        with self.profile.jf.lock:
            tracks = dict(self.profile.tracks)
        plays = sum(int(t.get("p", 0)) for t in tracks.values())
        likes = sum(1 for t in tracks.values() if t.get("l"))
        dislikes = sum(1 for t in tracks.values() if t.get("x"))
        top = self.profile.top_artists(10)
        lines = [
            tl("Треков в каталоге: %d (каналов: %d)") % (len(self.catalog.items), len(self.catalog.channels)),
            tl("Прослушиваний учтено: %d") % plays,
            tl("Нравится: %d · Не нравится: %d · Скрыто исполнителей: %d") % (likes, dislikes, len(self.profile.bans())),
            tl("Жанры определены: %d из %d") % self.genre_progress,
            tl("Источник похожих: %s") % {"lfm": "Last.fm", "dz": "Deezer", None: tl("нет")}[self.sim.source()],
            "",
            tl("Топ-10 по времени:"),
        ]
        by_time = self.profile.top_by_time(10)
        lines += ["%s %s — %s" % (MEDALS[i] if i < len(MEDALS) else "%d." % (i + 1), name, format_duration(sec))
                  for i, (name, sec) in enumerate(by_time)] or [tl("пока пусто — послушайте волну")]
        if self.profile.jf.data.get("time_est"):
            lines.append(tl("Время до версии 1.4.0 оценено по длине треков."))
        lines += ["", tl("Топ по оценке волны:")]
        lines += ["%d. %s (%.1f)" % (i + 1, name, sc) for i, (ak, sc, name) in enumerate(top)] or [tl("пока пусто — послушайте волну")]
        self._message_dialog(tl("Статистика волны"), "\n".join(lines))
    def ui_diagnostics(self, *args):
        lines = [tl("Версия: ") + VERSION, "", tl("Хуки:")] + ["  %s: %s" % (tl(k), v) for k, v in self.hook_status.items()]
        done, total = self.genre_progress
        indexing = [tl("%s: %d из %d") % (
            ch_title(self.catalog.channel(cid)), self.catalog.channel_count(cid), st.get("total", 0),
        ) for cid, st in list(self.index_state.items())]
        lines += [
            "",
            tl("Волна активна: %s, в плейлисте %d, готово следующих %d") % (tl("да") if self.active else tl("нет"), len(self.timeline), len(self.tentative)),
            tl("Подходящих треков: %d%s") % (self.engine.eligible_count, tl(" (новые закончились — берутся слышанные раньше)") if self.engine.exhausted else ""),
            tl("Сообщений в памяти: %d") % len(self.catalog.memory),
            tl("Жанры определены: %d из %d%s") % (done, total, tl(" (идёт)") if self.genre_q.busy("genres") else ""),
            tl("Настроения: ") + self._mood_report(),
            tl("Характеры: ") + (tl("открыты") if self.engine.warm() else tl("знакомство, %d из %d треков") % (self.profile.listened(), WARM_PLAYS)),
            tl("Индексация: ") + ("; ".join(indexing) if indexing else tl("не идёт")),
            tl("Last.fm: ключ %s, сессия %s, в очереди скробблов %d") % (
                tl("есть") if self.lastfm.key else tl("нет"), tl("есть") if self.lastfm.session else tl("нет"), len(self.profile.jf.data.get("sq", []))),
            "",
            tl("Сеть:"),
        ]
        lines += ["  " + h.report() for h in (self.yandex.http, self.itunes.http, self.lastfm.http, self.deezer.http)]
        lines += [
            tl("  Telegram: таймаутов %d, FLOOD_WAIT %d, getMessages: %s") % (TG_STATS["timeout"], TG_STATS["flood"], tl(self._getmsg_status)),
            "",
            tl("Последние события:"),
        ] + _LOG_RING[-15:]
        text = "\n".join(lines)
        self._message_dialog(tl("Диагностика"), text, copy_text=text)
    def _mood_report(self):
        if self.moods.ready():
            return ", ".join("%s %d" % (tl(m[0]), c) for m, c in zip(MOODS, self.moods.counts(), strict=True))
        return tl("загружаются") if self.net_q.busy("moods") else tl("не загружены")
    def export_for_eval(self, *args):
        def bg():
            try:
                from client_utils import send_document
                self._flush()
                path = os.path.join(self.data_dir, "my_wave_export.zip")
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                    for name in ("profile.json", "catalog.json", "genres.json", "cache.json"):
                        src = os.path.join(self.data_dir, name)
                        if os.path.exists(src):
                            z.write(src, name)
                me = int(UserConfig.getInstance(UserConfig.selectedAccount).getClientUserId())
                send_document(me, path, caption=tl("Моя волна: данные для оценки подбора"))
                toast_ok(tl("Архив отправлен в Избранное"))
            except Exception:
                wlog_exc("export")
                toast_err(tl("Не удалось выгрузить данные"))
        self.net_q.submit("export", bg)
    def ui_reset(self, *args):
        act = self._activity()
        if act is None:
            return
        b = AlertDialogBuilder(act)
        b.set_title(tl("Сбросить историю?"))
        b.set_message(tl("Оценки исполнителей, лайки и история прослушиваний будут удалены. Каналы и кэш Last.fm останутся."))
        def ok(bld, w):
            bld.dismiss()
            self.profile.reset()
            self.engine.new_session()
            if self.active:
                self._invalidate_tentative()
            toast_ok(tl("История сброшена"))
        b.set_positive_button(tl("Сбросить"), ok)
        b.set_negative_button(tl("Отмена"), lambda bld, w: bld.dismiss())
        b.show()
        try:
            b.make_button_red(AlertDialogBuilder.BUTTON_POSITIVE)
        except Exception:
            pass
    def open_settings(self, *args):
        try:
            from com.exteragram.messenger.plugins import PluginsController
            from com.exteragram.messenger.plugins.ui import PluginSettingsActivity
            ctrl = PluginsController.getInstance()
            p = (ctrl.getPlugins() if hasattr(ctrl, "getPlugins") else ctrl.plugins).get(__id__)
            frag = get_last_fragment()
            if p is not None and frag is not None:
                ui(lambda: frag.presentFragment(PluginSettingsActivity(p)))
                return
        except Exception:
            wlog_exc("open settings")
        toast_info(tl("Откройте: Настройки → Плагины → Моя волна"))
    def _refresh_settings(self, throttle=False):
        now = time.time()
        if throttle and now - self._settings_ts < 3.0:
            return
        self._settings_ts = now
        def _do():
            self.set_setting("_rev", int(self.get_setting("_rev", 0) or 0) + 1, reload_settings=True)
        ui(_do)
    def _on_debug(self, value):
        _DEBUG["on"] = bool(value)
    def _liked_page(self):
        items = self.profile.liked_tracks() if hasattr(self, "profile") else []
        rows = [Header(text=tl("Нравится (%d)") % len(items))]
        if not items:
            rows.append(Text(text=tl("Список пуст"), subtext=tl("Нажмите сердечко в плеере, чтобы добавить трек")))
            return rows
        for tk, name, _ts in items:
            rows.append(Text(
                text=name,
                subtext=tl("Нажмите, чтобы убрать из «Нравится»"),
                icon="msg_fave",
                on_click=lambda v, tk=tk: (self.profile.unlike(tk), toast_info(tl("Убрано из «Нравится»")), self._refresh_settings()),
            ))
        return rows
    def _banned_page(self):
        rows = [Header(text=tl("Скрытые исполнители"))]
        bans = self.profile.bans()
        if not bans:
            rows.append(Text(text=tl("Список пуст")))
        for ak, name in sorted(bans.items(), key=lambda kv: kv[1].lower()):
            rows.append(Text(text=name, subtext=tl("Нажмите, чтобы вернуть в волну"), icon="msg_block",
                             on_click=lambda v, ak=ak, name=name: (self.profile.unban(ak), toast_ok(tl("%s снова в волне") % name), self._refresh_settings())))
        return rows
    def _data_page(self):
        return [
            Header(text=tl("Данные")),
            Text(text=tl("Статистика"), icon="msg_stats", on_click=lambda v: ui(self.ui_stats)),
            Text(text=tl("Скрытые исполнители (%d)") % (len(self.profile.bans()) if hasattr(self, "profile") else 0),
                 icon="msg_block", create_sub_fragment=self._banned_page),
            Text(text=tl("Диагностика"), icon="msg_info", on_click=lambda v: ui(self.ui_diagnostics)),
            Text(text=tl("Выгрузить данные подбора в Избранное"), icon="msg_saved",
                 subtext=tl("История, каталог и жанры для оценки алгоритма. Ключей там нет"),
                 on_click=lambda v: self.export_for_eval()),
            Switch(key="debug", text=tl("Подробный лог"), default=False, on_change=self._on_debug),
            Text(text=tl("Сбросить историю"), red=True, on_click=lambda v: ui(self.ui_reset)),
        ]
    def _lfm_rows(self, lfm_user, pending):
        rows = [
            Header(text="Last.fm"),
            Switch(key="lfm_enabled", text=tl("Last.fm и скробблинг"), default=LFM_DEFAULT,
                   subtext=tl("Выключено — похожие исполнители берутся из Deezer"),
                   on_change=self._on_lfm_toggle),
        ]
        if not self.get_setting("lfm_enabled", LFM_DEFAULT):
            rows.append(Divider())
            return rows
        rows += [
            Text(text=tl("Получить API key"), icon="msg_link", accent=True,
                 subtext=tl("Откроет страницу last.fm, где выдают API key и Shared secret"),
                 on_click=lambda v: ui(self._open_lfm_create)),
            Input(key="lfm_key", text="API key", default="", subtext=tl("Строка «API key» со страницы last.fm")),
            Input(key="lfm_secret", text="Shared secret", default="", subtext=tl("Строка «Shared secret» с той же страницы")),
            Divider(text=tl("После ввода API key и Shared secret останется только войти в аккаунт кнопкой ниже. "
                            "Без входа авторизация будет незавершённой и скробблинг не заработает.")),
        ]
        if lfm_user and self.get_setting("lfm_session", ""):
            rows.append(Text(text=tl("Вошли как ") + lfm_user, subtext=tl("Нажмите, чтобы выйти"), on_click=lambda v: self.lfm_logout()))
        else:
            rows.append(Text(text=tl("Войти в аккаунт Last.fm"), accent=True, on_click=lambda v: self.lfm_login()))
            if pending:
                rows.append(Text(text=tl("Я подтвердил доступ — завершить вход"), on_click=lambda v: self.lfm_finish()))
        rows += [
            Switch(key="scrobble", text=tl("Скробблинг"), default=True, subtext=tl("Отправлять прослушанное в Last.fm")),
            Selector(key="scrobble_scope", text=tl("Что скробблить"), default=0, items=[tl("Всю музыку"), tl("Только волну")]),
            Switch(key="use_deezer", text=tl("Deezer, если нет ключа Last.fm"), default=True,
                   subtext=tl("Похожие исполнители без ключа")),
            Divider(),
        ]
        return rows
    def _on_lfm_toggle(self, *args):
        self._refresh_settings()
    def _open_lfm_create(self):
        try:
            self._open_url(LFM_CREATE_URL)
        except Exception:
            wlog_exc("lfm create url")
            toast_err(tl("Не удалось открыть last.fm"))
    def create_settings(self):
        _LANG["ru"] = None
        lfm_user = self.get_setting("lfm_user", "")
        pending = self.get_setting("lfm_pending_token", "")
        rows = [
            Header(text=tl("Моя волна")),
            Text(text=tl("Остановить волну") if getattr(self, "active", False) else tl("Запустить волну"),
                 icon="msg_filled_data_music",
                 on_click=lambda v: ui(self.stop_wave if self.active else self.start_wave)),
            Text(text=tl("Нравится (%d)") % (len(self.profile.liked_tracks()) if hasattr(self, "profile") else 0),
                 icon="msg_fave",
                 subtext=tl("Сохранённые понравившиеся треки"),
                 create_sub_fragment=self._liked_page),
            Selector(key="mood", text=tl("Настроение"), default=0, items=mood_names(), icon="msg_media",
                     on_change=self._on_mood_setting),
        ]
        engine = getattr(self, "engine", None)
        if engine is not None and engine.warm():
            rows.append(Selector(key="character", text=tl("Характер"), default=0, items=character_names(), icon="msg_reactions",
                                 on_change=self.on_mode_changed))
        else:
            listened = engine.profile.listened() if engine is not None else 0
            rows.append(Text(text=tl("Характер волны"), icon="msg_reactions",
                             subtext=tl("Откроется, когда волна узнает ваш вкус: %d из %d треков") % (listened, WARM_PLAYS)))
        rows += [
            Selector(key="skip_threshold", text=tl("Ранний пропуск — раньше"), default=1,
                     items=[tl("15% трека"), tl("30% трека"), tl("50% трека")], icon="msg_played"),
            Switch(key="learn_all", text=tl("Учиться на всей музыке"), default=True,
                   subtext=tl("Учитывать прослушивания и вне волны")),
            Switch(key="duration_filter", text=tl("Только треки 1–15 минут"), default=True,
                   subtext=tl("Отсекает джинглы, подкасты и часовые миксы")),
            Switch(key="track_genres", text=tl("Определять жанры треков"), default=True,
                   subtext=tl("Нужны подбору похожих треков. Уходят только имя исполнителя и название")),
            Switch(key="track_bulletin", text=tl("Плашка при смене трека"), default=self._bulletin_default() if hasattr(self, "hook_status") else True,
                   subtext=tl("С кнопкой «Не нравится». Те же действия есть в меню ⋮ плеера")),
            Switch(key="main_tab", text=tl("Вкладка «Волна» внизу"), default=True, icon="msg_filled_data_music",
                   subtext=tl("Кнопка в нижней панели приложения открывает панель волны"), on_change=self._main_tab_changed),
            Switch(key="show_streak", text=tl("Серия на панели волны"), default=True,
                   subtext=tl("Счётчик прослушанных подряд внизу панели и в плеере")),
            Switch(key="fun_facts", text=tl("Фан-факты у звёздочки"), default=True,
                   subtext=tl("Короткий факт об исполнителе на экране волны, по нажатию — полный текст")),
            Switch(key="cassette_meme", text=tl("Мужик с кассетой"), default=False,
                   subtext=tl("Иногда при запуске волны (примерно в 1 из 10 раз) показывается короткий мем, музыка начинается, когда кассета падает")),
            Divider(),
        ]
        rows += self._lfm_rows(lfm_user, pending)
        rows += [
            Header(text=tl("Каналы-источники")),
            Text(text=tl("Добавить канал"), icon="msg_add", on_click=lambda v: ui(self.ui_add_channel_dialog)),
        ]
        if hasattr(self, "catalog") and not self.catalog.channel(saved_cid(UserConfig.selectedAccount)):
            rows.append(Text(text=tl("Добавить Избранное"), icon="msg_saved",
                             subtext=tl("Музыка из ваших «Избранных» станет источником волны"),
                             on_click=lambda v: ui(self.add_saved)))
        if hasattr(self, "catalog") and not self.catalog.channel(profile_cid(UserConfig.selectedAccount)):
            rows.append(Text(text=tl("Добавить музыку профиля"), icon="msg_openprofile",
                             subtext=tl("Треки, закреплённые в вашем профиле, станут источником волны и попадут в «Нравится»"),
                             on_click=lambda v: ui(self.add_profile_music)))
        rows.append(Text(text=tl("Из Music Library"), icon="msg_filled_data_music", subtext=self._ml_summary(),
                         create_sub_fragment=self._ml_page))
        channels = sorted([c for c in self.catalog.channels.values() if not c.get("ml")],
                          key=lambda c: str(c.get("title", "")).lower()) if hasattr(self, "catalog") else []
        for ch in channels:
            cid = int(ch["id"])
            sub = tl("%d треков") % self.catalog.channel_count(cid)
            st = self.index_state.get(cid)
            if st:
                sub = tl("индексируется: %d из %d") % (self.catalog.channel_count(cid), st.get("total", 0))
            if is_profile_ch(ch) and not st:
                sub = tl("%d треков · синхронизируется с профилем") % self.catalog.channel_count(cid)
            if ch.get("username"):
                sub = "@%s · %s" % (ch["username"], sub)
            if ch.get("err"):
                sub += " · " + tl(str(ch["err"]))
            rows.append(Text(text=str(ch_title(ch) or cid), subtext=sub, icon="msg_openprofile" if is_profile_ch(ch) else "msg_saved" if cid < 0 else "msg_channel",
                             on_click=lambda v, cid=cid: ui(lambda: self.ui_channel_dialog(cid))))
        rows += [
            Text(text=tl("Обновить все каналы"), on_click=lambda v: self.reindex_all()),
            Divider(text=tl("Каналы также добавляются через ⋮ → «Моя волна: источник» внутри канала. Наружу уходят только имена исполнителей и названия треков. Сообщения и чаты не передаются.")),
            Text(text=tl("Данные"), icon="msg_stats", subtext=tl("Статистика, диагностика, скрытые исполнители, сброс"),
                 create_sub_fragment=self._data_page),
        ]
        return rows
