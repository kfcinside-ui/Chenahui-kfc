"""Main loop: one queue, one thread doing all state changes and drawing.

Hardware threads, mpv callbacks and background workers only post events.
Input path: raw edges -> ButtonMachine gestures -> wake/lock filters -> UI.
"""

from __future__ import annotations

import logging
import math
import queue
import shutil
import time

from . import sdnotify
from .events import (AudioEnded, AudioError, AudioStarted, BatteryUpdate, Btn, ComboLock, HoldEnd,
                     HoldStart, InksReady, KnobStatus, KnobTurn, LongHold, LowBatteryPin, Press, Quit,
                     RawButton, ScanDone)
from .input.buttons import ButtonMachine
from .input.poller import KnobPoller
from .library import db
from .library.browse import Library
from .library.workers import CoverWorker, ScanWorker
from .net.upload import UploadMode
from .playback.controller import Player
from .power.battery import BatteryPolicy, PowerOff, Warn
from .power.monitor import PowerMonitor
from .state import StateStore, write_clock
from .ui import poster as P
from .ui import theme as T
from .ui.burnin import PixelShift
from .ui.screen_power import ScreenPower
from .ui.menus import LIKED, UNLIKED, Entry
from .ui.screens import afisha as A
from .ui.ui import LOCK_S, UI
from .ui.ymenus import YandexMenus
from .yandex.hub import YandexHub

log = logging.getLogger(__name__)

SAVE_EVERY_S = 30.0
SHUTDOWN_FADE_S = 0.4
COUNTDOWN_FADE_S = 3.0          # music fades out over the end of a low-battery countdown
AUDIO_EVENTS = (AudioStarted, AudioEnded, AudioError)


class App:
    def __init__(self, cfg, hal, clock=time.monotonic, audio_factory=None, cover_finder=None,
                 yandex_client=None, disk=shutil.disk_usage, wall=time.time):
        self.cfg = cfg
        self.hal = hal
        self.clock = clock
        self.q: queue.Queue = queue.Queue()
        self.buttons = ButtonMachine(cfg.buttons)
        self.knob = KnobPoller(hal.knob, cfg.knob, self.post, clock)
        self.policy = BatteryPolicy(cfg.battery)
        self.power = PowerMonitor(hal.gauge, hal.lbo, self.post, clock,
                                  gauge_period=cfg.battery.poll_s if hal.kind == "pi" else 2.0)

        self.db_path = cfg.state_dir / "library.db"
        self.con = db.connect(self.db_path)
        self.library = Library(self.con)
        self.scanner = ScanWorker(self.db_path, cfg.music_dir, self.post)
        self.covers = CoverWorker(self.post, cover_finder) if cover_finder else CoverWorker(self.post)

        if audio_factory is None:
            from .audio.mpv_backend import make_audio
            audio = make_audio(self.post, cfg.audio, clock)
        else:
            audio = audio_factory(self.post)
        self.audio = audio
        self.player = Player(cfg.audio, audio, self._resolve, clock,
                             volume_step=cfg.knob.volume_step, on_change=self._on_player_change)
        self.state = StateStore(cfg.state_dir / "state.json")
        self.yandex = YandexHub(self, client=yandex_client, disk=disk, wall=wall)
        self.ymenus = YandexMenus(self, self.yandex)
        self.upload: UploadMode | None = None

        d = cfg.display
        self.screen = ScreenPower(d.off_paused_s, d.off_playing_s)
        self.shift = PixelShift(d.shift_px, d.shift_period_s)
        self.ui = UI(self)

        self.running = False
        self.halted = False              # powered off (on a PC: waiting for the window to close)
        self.dirty = True
        self.locked = False
        self.brightness = d.brightness
        self.sleep_choice: int | None = None
        self.battery = None
        self.magnet = True
        self.scanning = False
        self.swallow: set[Btn] = set()   # buttons whose press only woke the screen
        self._inks: dict[str, tuple] = {}
        self._shown_second = -1
        self._last_render = -1e9
        self._last_saved: dict | None = None
        self._next_save = 0.0
        self._shutdown_at: float | None = None
        self._auto_off_at: float | None = None     # low-battery countdown deadline
        self.auto_reason = ""
        self._shown_left: int | None = None
        self.quit_reason = ""
        self._wd_interval = sdnotify.watchdog_interval()
        self._next_wd = 0.0

    # -- plumbing -----------------------------------------------------------

    def post(self, event) -> None:
        self.q.put(event)

    def _on_raw_button(self, button, pressed) -> None:
        self.post(RawButton(button, pressed, self.clock()))

    def boot(self) -> None:
        """Restore the saved state and start playing; then look for new files."""
        data = self.state.load()
        try:
            self.player.restore(data.get("player") or {}, self.cfg.audio.max_boot_volume)
            self.yandex.wave.restore(data.get("wave") or {})
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            log.warning("saved queue unusable: %s", e)
        self.set_brightness(int(data.get("brightness", self.brightness)) % 3, save=False)
        self.player.resume(autoplay=True)
        self._last_saved = self._snapshot()
        self.rescan(manual=False)

    def start(self) -> None:
        self.running = True
        self.hal.buttons.start(self._on_raw_button)
        self.knob.start()
        self.power.start()
        self.covers.start()
        self.yandex.start()
        self.boot()
        sdnotify.notify("READY=1")

    def stop(self) -> None:
        self.running = False
        self.knob.stop()
        self.power.stop()
        self.covers.stop()
        self.scanner.stop()
        self.yandex.stop()
        if self.upload is not None:
            self.upload.close()
            self.upload = None
        if not self.halted:
            self.save(force=True)
            if self.quit_reason == "sigterm" and self.hal.system.stopping():
                # The system is going down (e.g. poweroff over SSH): leave a calm screen.
                self.hal.display.wake()
                self.hal.display.show(A.shutting_down())
                self.hal.display.persist()
        self.audio.close()

    def step(self, max_wait: float) -> None:
        """Process whatever is queued (waiting at most max_wait), then timers and drawing."""
        self.hal.poll()
        try:
            events = [self.q.get(timeout=max_wait)]
        except queue.Empty:
            events = []
        while True:
            try:
                events.append(self.q.get_nowait())
            except queue.Empty:
                break
        now = self.clock()
        for ev in events:
            if isinstance(ev, RawButton):
                if ev.pressed:
                    self._raw_down(ev.button, now)
                for g in self.buttons.on_raw(ev.button, ev.pressed, ev.t):
                    self.gesture(g, now)
            else:
                self.handle(ev, now)
        for g in self.buttons.tick(now):
            self.gesture(g, now)
        self.swallow = {b for b in self.swallow if self.buttons.is_down(b) or self.buttons.is_raw(b)}
        self.timers(now)
        self._maybe_render(now)

    def wait_time(self) -> float:
        if self.hal.frame_interval:
            return self.hal.frame_interval
        if self.buttons.busy() or self._shutdown_at is not None:
            return 0.01
        if self.player.cue_active or self._auto_off_at is not None:
            return 0.02
        return 0.25

    def run(self) -> None:
        self.start()
        try:
            while self.running:
                self.step(self.wait_time())
        finally:
            self.stop()

    # -- input ------------------------------------------------------------------

    def _raw_down(self, button: Btn, now: float) -> None:
        if self.halted:
            return
        if self.screen.input(now):
            self._wake()
            if button != Btn.PLAY:       # ▶‖ acts even on a dark screen
                self.swallow.add(button)

    def _wake(self) -> None:
        self.hal.display.wake()
        self.dirty = True

    def gesture(self, g, now: float) -> None:
        if self.halted or self._shutdown_at is not None:
            return
        if self._auto_off_at is not None:              # nothing cancels it; a long hold just hurries it
            if isinstance(g, LongHold):
                self.request_shutdown()
            return
        b = getattr(g, "button", None)
        # Shutdown and the lock combo always work, asleep or locked.
        if b == Btn.MENU and isinstance(g, (HoldStart, HoldEnd, LongHold)):
            self._menu_hold(g, now)
            return
        if isinstance(g, ComboLock):
            self._toggle_lock(now)
            return
        if b in self.swallow:
            return
        if self.locked:
            if isinstance(g, (Press, HoldStart)):
                self.ui.show("lock", now, LOCK_S)
                self.dirty = True
            return
        if self.upload is not None:
            self._upload_gesture(g, now)
            return
        self.ui.gesture(g, now)
        self.dirty = True

    def _upload_gesture(self, g, now: float) -> None:
        if isinstance(g, (Press, HoldStart)) and self.ui.overlay is not None and self.ui.overlay.kind != "hold":
            self.ui.overlay = None
        if isinstance(g, Press):
            if g.button in (Btn.BACK, Btn.MENU):
                self.stop_upload(now)
            elif g.button == Btn.PLAY:
                self.player.toggle_pause()
            elif g.button == Btn.NEXT:
                self.player.next()
        self.dirty = True

    def _menu_hold(self, g, now: float) -> None:
        if isinstance(g, HoldStart):
            self.ui.overlay = None
            self.ui.show("hold", now, 1e9)
            self.ui.overlay.title = "Выключить"
        elif isinstance(g, LongHold):
            self.request_shutdown()
        elif isinstance(g, HoldEnd) and self.ui.overlay and self.ui.overlay.kind == "hold":
            self.ui.overlay = None
        self.dirty = True

    def _toggle_lock(self, now: float) -> None:
        self.screen.input(now)
        self.locked = not self.locked
        if self.locked:
            self.ui.close_menu()
        self.ui.show("lock" if self.locked else "unlock", now, LOCK_S if self.locked else 1.0)
        self.dirty = True

    def hold_progress(self, now: float) -> float:
        return self.buttons.hold_progress(Btn.MENU, now)

    # -- events ----------------------------------------------------------------------

    def handle(self, ev, now: float) -> None:
        if isinstance(ev, Quit):
            self.quit_reason = ev.reason
            self.running = False
        elif self.halted:
            return
        elif isinstance(ev, AUDIO_EVENTS):
            self.player.on_audio_event(ev)
        elif isinstance(ev, KnobTurn):
            self._knob(ev.clicks, now)
        elif isinstance(ev, KnobStatus):
            if self.magnet and not ev.ok:
                self.screen.force_on(now)
                self._wake()
                self.ui.toast("Нет магнита", now, "крутилка не работает, проверь магнит", 3.0)
            self.magnet = ev.ok
            self.dirty = True
        elif isinstance(ev, BatteryUpdate):
            if ev.reading is not None and ev.reading != self.battery:
                self.battery = ev.reading
                self.dirty = True
            if ev.reading is not None:
                self.yandex.service.set_charging(self.policy.charging(ev.reading))
            self._power(self.policy.reading(ev.reading, ev.t), now)
        elif isinstance(ev, LowBatteryPin):
            if ev.low:
                log.warning("LBO pin low")
            self._power(self.policy.lbo(ev.low, ev.t), now)
        elif isinstance(ev, InksReady):
            self.library.set_inks(ev.album_key, ev.inks)
            self._inks.pop(ev.album_key, None)
            self.dirty = True
        elif isinstance(ev, ScanDone):
            self._scan_done(ev, now)
        elif self.yandex.handle(ev, now):
            self.dirty = True

    def _knob(self, clicks: int, now: float) -> None:
        if self._shutdown_at is not None:
            return
        if self._auto_off_at is not None:
            self.player.change_volume(clicks)
            return
        if self.locked or not self.screen.on:
            self.player.change_volume(clicks)          # works blind and while locked
            if self.screen.on:
                self.screen.input(now)
                if not (self.ui.overlay and self.ui.overlay.kind == "hold"):
                    self.ui.show("volume", now, 1.5)
                self.dirty = True
            return
        self.screen.input(now)
        if self.ui.overlay and self.ui.overlay.kind == "hold":
            self.player.change_volume(clicks)
            return
        self.ui.knob(clicks, now, True)
        self.dirty = True

    def _power(self, actions, now: float) -> None:
        for a in actions:
            if isinstance(a, Warn):
                if self._auto_off_at is not None or self._shutdown_at is not None:
                    continue
                log.warning("battery low: %.1f %%", a.soc)
                self._light(now)
                self.ui.show("battery", now, self.cfg.battery.warn_show_s)
                if self.cfg.battery.warn_cue:
                    self.player.cue(now)
            elif isinstance(a, PowerOff):
                if self._shutdown_at is not None or self.halted:
                    continue
                deadline = now + a.countdown_s
                if self._auto_off_at is None or deadline < self._auto_off_at:
                    log.warning("powering off (%s) in %.0f s", a.reason, a.countdown_s)
                    self._auto_off_at = deadline
                    self.auto_reason = a.reason
                self.ui.close_menu()
                self.ui.show("battery", now, 1e18)
                self._light(now)

    def _light(self, now: float) -> None:
        """Alerts light the screen without making the next press a wake-only one."""
        self.screen.force_on(now)
        self._wake()

    def auto_off_left(self, now: float) -> int | None:
        if self._auto_off_at is None:
            return None
        return max(0, math.ceil(self._auto_off_at - now))

    def _scan_done(self, ev: ScanDone, now: float) -> None:
        self.scanning = False
        self.ui.invalidate()
        self.dirty = True
        if ev.error:
            log.error("scan failed: %s", ev.error)
            if ev.manual:
                self.ui.toast("Не вышло", now, "медиатеку не удалось прочитать")
            return
        log.info("scan: %d files, +%d ~%d -%d", ev.total, ev.added, ev.updated, ev.removed)
        if ev.manual:
            if ev.added or ev.removed:
                parts = [f"+{ev.added}" if ev.added else "", f"−{ev.removed}" if ev.removed else ""]
                self.ui.toast("Готово", now, " ".join(p for p in parts if p) + " треков")
            else:
                self.ui.toast("Готово", now, "новых файлов нет")

    def _on_player_change(self, what: str) -> None:
        self.dirty = True
        if what == "track":
            self.yandex.track_changed()
            self.request_inks()
            self.save()
        elif what == "finished":
            self.yandex.finished(self.clock())
            self.save()
        elif what == "pause":
            self.save()
        elif what == "sleep":
            self.sleep_choice = None
            self.save()
        elif what == "error":
            log.warning("audio error on %s", self.player.current and self.player.current.ref)

    # -- actions used by menus and UI ------------------------------------------------

    def _resolve(self, item) -> str | None:
        if item.kind == "local":
            p = self.cfg.music_dir / item.ref
            return str(p) if p.is_file() else None
        if item.kind == "yandex":
            return self.yandex.resolve(item)
        return None

    def play(self, items, start: int = 0) -> None:
        """Play a list the user picked (the wave, if it was on, stops)."""
        self.yandex.wave.stop()
        self.player.play_items(items, start)

    def like_current(self):
        cur = self.player.current
        if cur is None:
            return None
        if cur.kind == "yandex":
            return self.yandex.toggle_like(cur.ref)
        if cur.kind != "local":
            return None
        on = self.library.toggle_favorite(cur.ref)
        return LIKED if on else UNLIKED

    def rescan(self, manual: bool = True) -> str | None:
        if not self.scanner.start(manual):
            return "Уже ищу" if manual else None
        self.scanning = True
        return "Ищу новые файлы" if manual else None

    def set_brightness(self, level: int, save: bool = True) -> None:
        self.brightness = level
        self.hal.display.set_brightness(level)
        if save:
            self.save()

    def request_shutdown(self) -> None:
        if self._shutdown_at is not None or self.halted:
            return
        log.warning("shutdown requested")
        self.ui.overlay = None
        self.screen.force_on(self.clock())
        self._wake()
        self._auto_off_at = None
        if self.player.playing:
            self.player.set_gain(0.0)                  # mpv ramps over its buffer; no click
        self._shutdown_at = self.clock() + SHUTDOWN_FADE_S
        self.dirty = True

    def _do_shutdown(self) -> None:
        self.save(force=True)
        self.audio.stop()
        self.hal.display.show(A.shutting_down())
        self.hal.display.persist()
        self.halted = True
        self._shutdown_at = None
        ok = self.hal.system.poweroff()
        if self.hal.kind != "pi":
            # PC: nothing really powers off, so show the final screen ourselves.
            self.hal.display.show(A.safe_to_switch_off())
        elif not ok:
            log.error("poweroff failed")
            self.hal.display.show(A.message("Не выключилось", "Всё сохранено, можно сдвигать ползунок"))

    def extra_root_entries(self) -> list:
        return [self.ymenus.root_entry()]

    def late_root_entries(self) -> list:
        return [Entry("Режим загрузки", "копировать музыку по Wi-Fi", act=self.start_upload)]

    def extra_settings_entries(self) -> list:
        return []

    def extra_about_entries(self) -> list:
        return self.ymenus.about_entries()

    # -- upload mode ------------------------------------------------------------------

    def start_upload(self):
        if self.upload is None:
            now = self.clock()
            self.upload = UploadMode(self.hal.system, self.yandex.service.set_hold, now)
            self.upload.poll(now)
        self.ui.close_menu()
        self.dirty = True

    def stop_upload(self, now: float) -> None:
        if self.upload is None:
            return
        self.upload.close()
        self.upload = None
        log.info("upload mode off")
        self.rescan(manual=True)
        self.ui.toast("Ищу новые файлы", now)
        self.dirty = True

    # -- inks -------------------------------------------------------------------------

    def _album_key(self, item) -> str:
        return item.album_key or item.ref

    def current_inks(self) -> tuple:
        cur = self.player.current
        if cur is None:
            return T.INK_PAIRS[0]
        key = self._album_key(cur)
        inks = self._inks.get(key)
        if inks is None:
            stored = self.library.get_inks(key)
            inks = stored if stored else T.inks_for(key)
            self._inks[key] = inks
        return inks

    def request_inks(self) -> None:
        for item in (self.player.current, self.player.queue.peek_next()):
            if item is None:
                continue
            key = self._album_key(item)
            if self.library.get_inks(key) is not None:
                continue
            if item.kind == "local":
                self.covers.request(key, self.cfg.music_dir / item.ref)
            elif item.kind == "yandex":
                cover = self.yandex.cover_for(item)
                if cover is not None:
                    self.covers.request(key, cover)

    # -- state -------------------------------------------------------------------------

    def _snapshot(self) -> dict:
        return {"player": self.player.snapshot(), "brightness": self.brightness,
                "wave": self.yandex.wave.snapshot()}

    def save(self, force: bool = False) -> None:
        snap = self._snapshot()
        if force or snap != self._last_saved:
            self.state.save(snap)
            self._last_saved = snap
        write_clock(self.cfg.state_dir / "clock")    # no RTC: the next boot starts from here
        self._next_save = self.clock() + SAVE_EVERY_S

    # -- time ---------------------------------------------------------------------------

    def timers(self, now: float) -> None:
        if self._wd_interval and now >= self._next_wd:
            sdnotify.notify("WATCHDOG=1")
            self._next_wd = now + self._wd_interval
        if self.halted:
            return
        self._power(self.policy.tick(now), now)
        if self._auto_off_at is not None and self._shutdown_at is None:
            self._countdown(now)
        if self._shutdown_at is not None:
            if now >= self._shutdown_at:
                self._do_shutdown()
            return
        self.player.tick(now)
        if self.yandex.wave.active:
            self.yandex.wave.tick()
        if self.upload is not None:
            if self.upload.poll(now):
                self.dirty = True
            if self.upload.expired(now):
                log.info("upload mode: idle, leaving")
                self.stop_upload(now)
        if now >= self._next_save and self.player.playing:
            self.save()
        if self.ui.expire(now):
            self.dirty = True
        if self.ui.overlay and self.ui.overlay.kind == "hold":
            self.dirty = True                    # the word fills while the button is held
        if self.screen.on:
            sec = int(self.player.position)
            if not self.ui.in_menu and sec != self._shown_second:
                self._shown_second = sec
                self.dirty = True
            busy = (self.buttons.busy() or self._auto_off_at is not None
                    or (self.ui.overlay is not None and self.ui.overlay.kind == "hold"))
            if not busy and self.screen.update(now, self.player.playing, self.player.paused_since,
                                               self.ui.in_menu):
                self.ui.close_menu()
                self.ui.overlay = None
                self.hal.display.sleep()

    def _countdown(self, now: float) -> None:
        left = self._auto_off_at - now
        if left <= 0:
            self.request_shutdown()
            return
        if self.player.playing:
            self.player.set_gain(min(1.0, left / COUNTDOWN_FADE_S))
        if not self.screen.on:
            self._light(now)
        shown = self.auto_off_left(now)
        if shown != self._shown_left:
            self._shown_left = shown
            self.dirty = True

    def status(self, now: float) -> A.Status:
        b = self.battery
        return A.Status(battery=b.soc if b else None,
                        charging=self.policy.charging(b),
                        locked=self.locked, sleep_left=self.player.sleep_left(now),
                        wifi=self.yandex.service.radio or self.upload is not None)

    def _maybe_render(self, now: float) -> None:
        if self.halted or not self.screen.on or not self.dirty:
            return
        if now - self._last_render < 1 / self.cfg.display.max_fps:
            return
        self.dirty = False
        self._last_render = now
        img = self.render(now)
        dx, dy = self.shift.offset(now)
        self.hal.display.show(P.shift(img, dx, dy))

    def render(self, now: float):
        if self._shutdown_at is not None:
            return A.shutting_down()
        if self.upload is not None and self.ui.overlay is None:
            u = self.upload
            return A.upload(u.phase(now), u.ip, u.clients, u.left_min(now), self.current_inks())
        return self.ui.render(now, self.status(now))
