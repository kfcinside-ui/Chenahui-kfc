"""The whole app on headless hardware, fake audio and a fake clock."""

from PIL import ImageChops

from pocketplayer.app import App
from pocketplayer.audio.fake import FakeAudio
from pocketplayer.config import Config
from pocketplayer.events import Btn, Quit
from pocketplayer.hal.headless import make_headless
from pocketplayer.ui.screens import afisha as A


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def add_files(cfg, names):
    for n in names:
        p = cfg.music_dir / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"not really audio")     # no tags: titles come from file names


class Rig:
    def __init__(self, tmp_path, files=("Band/Album/01 One.flac", "Band/Album/02 Two.flac",
                                       "Band/Album/03 Three.flac"), clock=None, finder=None):
        self.cfg = Config(data_dir=tmp_path)
        self.cfg.ensure_dirs()
        add_files(self.cfg, files)
        self.hal = make_headless(self.cfg)
        self.clock = clock or Clock()
        self.app = App(self.cfg, self.hal, self.clock,
                       audio_factory=lambda post: FakeAudio(post, self.clock),
                       cover_finder=finder or (lambda path: ((200, 40, 40), (40, 200, 200))))
        self.app.hal.buttons.start(self.app._on_raw_button)
        self.app.boot()
        self.app.scanner.join(10)
        self.run(0.05)

    def run(self, seconds, dt=0.01):
        end = self.clock.t + seconds
        while self.clock.t < end - 1e-9:
            self.clock.t = round(self.clock.t + dt, 6)
            self.app.step(0)

    def press(self, b, hold=0.08):
        self.hal.buttons.set(b, True)
        self.run(hold)
        self.hal.buttons.set(b, False)
        self.run(0.06)

    def turn(self, clicks):
        self.app.knob.step()
        self.hal.knob.turn(clicks)
        self.app.knob.step()
        self.run(0.03)

    def battery(self, soc, crate=-5.0, reads=1):
        self.hal.gauge.set(soc, crate)
        for _ in range(reads):
            self.app.power.step(force_gauge=True)
            self.run(0.02)

    def lbo(self, low):
        self.hal.lbo.low = low
        self.app.power.step()
        self.run(0.02)

    def shows(self, img):
        return ImageChops.difference(self.hal.display.image, img).getbbox() is None

    def open_path(self, *labels):
        """From Now Playing: open the menu and walk to entries by label."""
        if not self.app.ui.in_menu:
            self.press(Btn.MENU)
        for label in labels:
            view = self.app.ui.stack[-1]
            names = [e.label for e in view.node.entries()]
            view.index = names.index(label)
            self.press(Btn.NEXT)


def test_first_boot_scans_and_menus_play_a_track(tmp_path):
    r = Rig(tmp_path)
    assert r.app.library.count() == 3
    assert r.app.player.current is None
    r.open_path("Исполнители", "Неизвестный исполнитель", "Album", "Two")
    p = r.app.player
    assert p.current.title == "Two" and p.playing
    assert not r.app.ui.in_menu
    assert r.hal.display.image.size == (128, 128)


def test_play_pause_next_and_prev(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    p = r.app.player
    assert p.current.title == "One"
    r.press(Btn.NEXT)
    assert p.current.title == "Two"
    r.press(Btn.PLAY)
    assert p.paused
    r.press(Btn.BACK)
    assert p.current.title == "One"


def test_screen_sleeps_and_first_press_only_wakes(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY)                       # pause: screen goes dark after ~5 s
    r.run(5.5)
    assert not r.app.screen.on and not r.hal.display.awake
    r.press(Btn.NEXT)
    assert r.app.screen.on and r.hal.display.awake
    assert r.app.player.current.title == "One"          # swallowed
    r.press(Btn.NEXT)
    assert r.app.player.current.title == "Two"


def test_play_button_works_on_dark_screen(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY)
    r.run(5.5)
    assert not r.app.screen.on
    r.press(Btn.PLAY)
    assert r.app.player.playing


def test_knob_changes_volume_blind_without_waking(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY)
    r.run(5.5)
    before = r.app.player.volume
    frames = r.hal.display.frames
    r.turn(3)
    assert r.app.player.volume == before + 6
    assert not r.app.screen.on and r.hal.display.frames == frames


def test_knob_scrolls_menu_and_back_goes_up(tmp_path):
    r = Rig(tmp_path)
    r.press(Btn.MENU)
    ui = r.app.ui
    assert ui.in_menu and ui.stack[-1].index == 0
    r.turn(-2)                              # counter-clockwise = down the list
    assert ui.stack[-1].index == 2
    r.press(Btn.NEXT)
    assert len(ui.stack) == 2
    r.press(Btn.BACK)
    assert len(ui.stack) == 1
    r.press(Btn.BACK)
    assert not ui.in_menu


def test_menu_remembers_where_it_was(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Исполнители", "Неизвестный исполнитель")
    r.press(Btn.MENU)
    assert not r.app.ui.in_menu
    r.press(Btn.MENU)
    assert r.app.ui.stack[-1].node.title == "Неизвестный исполнитель"


def test_lock_blocks_buttons_but_not_volume(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.hal.buttons.set(Btn.BACK, True)
    r.hal.buttons.set(Btn.NEXT, True)
    r.run(2.2)
    r.hal.buttons.set(Btn.BACK, False)
    r.hal.buttons.set(Btn.NEXT, False)
    r.run(0.1)
    assert r.app.locked
    assert r.app.player.current.title == "One"     # neither button acted
    r.press(Btn.NEXT)
    assert r.app.player.current.title == "One"
    assert r.app.ui.overlay.kind == "lock"
    vol = r.app.player.volume
    r.turn(2)
    assert r.app.player.volume == vol + 4
    r.hal.buttons.set(Btn.BACK, True)
    r.hal.buttons.set(Btn.NEXT, True)
    r.run(2.2)
    r.hal.buttons.set(Btn.BACK, False)
    r.hal.buttons.set(Btn.NEXT, False)
    r.run(0.1)
    assert not r.app.locked


def test_menu_hold_shuts_down_even_when_locked(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.app.locked = True
    r.hal.buttons.set(Btn.MENU, True)
    r.run(1.0)
    assert r.app.ui.overlay.kind == "hold"
    r.run(2.2)
    r.hal.buttons.set(Btn.MENU, False)
    r.run(0.6)
    assert r.app.halted
    assert r.hal.system.calls[-1] == ("poweroff",)
    assert r.hal.display.persisted


def test_released_menu_hold_cancels(tmp_path):
    r = Rig(tmp_path)
    r.hal.buttons.set(Btn.MENU, True)
    r.run(1.5)
    r.hal.buttons.set(Btn.MENU, False)
    r.run(0.5)
    assert not r.app.halted and r.app.ui.overlay is None
    assert not r.app.ui.in_menu             # a long press is not a menu press


def test_hold_play_adds_to_favourites(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY, hold=1.0)
    assert r.app.player.playing             # the hold did not pause
    assert [i.title for i in r.app.library.favorites()] == ["One"]
    assert r.app.ui.overlay.title == "Лайк"


def test_state_survives_restart_with_capped_volume(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.NEXT)
    r.app.player.set_volume(90)
    r.run(12)
    r.app.stop()
    r2 = Rig(tmp_path, clock=r.clock)
    p = r2.app.player
    assert p.current.title == "Two" and p.playing
    assert abs(p.position - 12) < 1.5
    assert p.volume == 50


def test_cover_inks_are_found_in_background_and_stored(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    key = r.app.player.current.album_key
    assert r.app.library.get_inks(key) is None
    job = r.app.covers.q.get_nowait()
    r.app.covers.process(*job)
    r.run(0.05)
    assert r.app.current_inks() == ((200, 40, 40), (40, 200, 200))


def test_rescan_finds_new_files(tmp_path):
    r = Rig(tmp_path)
    add_files(r.cfg, ["Other/New.mp3"])
    r.open_path("Настройки", "Пересканировать")
    r.app.scanner.join(10)
    r.run(0.05)
    assert r.app.library.count() == 4
    assert r.app.ui.overlay.title == "Готово"


def test_empty_library_says_where_to_put_music(tmp_path):
    r = Rig(tmp_path, files=())
    assert r.app.library.count() == 0
    r.run(0.1)
    assert r.hal.display.image is not None


def test_lost_magnet_is_reported(tmp_path):
    r = Rig(tmp_path)
    r.app.knob.step()
    r.hal.knob.ok = False
    r.clock.t += 3
    r.app.knob.step()
    r.run(0.05)
    assert r.app.magnet is False
    assert r.app.ui.overlay.title == "Нет магнита"


# -- power (stage 3) ---------------------------------------------------------------

def test_battery_warning_lights_dark_screen_and_next_press_acts(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY)
    r.run(5.5)
    assert not r.app.screen.on
    r.battery(14)
    assert r.app.screen.on and r.hal.display.awake
    assert r.app.ui.overlay.kind == "battery"
    r.press(Btn.NEXT)                       # not swallowed: the screen was lit by the alert
    assert r.app.player.current.title == "Two"
    assert r.app.ui.overlay is None


def test_battery_warning_dips_music_while_playing(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.app.player.set_volume(60)
    r.battery(14)
    assert r.app.audio.volume < 25
    r.run(1.0)
    assert r.app.audio.volume == 60
    r.run(4.0)
    assert r.app.ui.overlay is None         # the warning goes away by itself


def test_low_battery_counts_down_and_powers_off(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.press(Btn.PLAY)                       # paused: the screen would normally sleep after 5 s
    r.battery(5, reads=2)
    assert r.app.auto_off_left(r.clock()) is None
    r.battery(4.9)
    assert r.app.auto_off_left(r.clock()) == 10
    r.press(Btn.NEXT)                       # buttons don't cancel or skip
    assert r.app.player.current.title == "One"
    r.run(8)
    assert r.app.screen.on and not r.app.halted
    r.run(2.6)
    assert r.app.halted
    assert r.hal.system.calls[-1] == ("poweroff",)
    assert r.hal.display.persisted
    assert (r.cfg.state_dir / "clock").read_text().isdigit()
    assert r.app.state.load()["player"]["queue"]["items"]


def test_countdown_fades_music_out(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.app.player.set_volume(60)
    r.battery(4, reads=3)
    r.run(8.5)
    assert 10 < r.app.audio.volume < 60
    assert r.app.player.volume == 60        # the user's volume is kept for next boot


def test_lbo_powers_off_quickly_even_while_charging(tmp_path):
    r = Rig(tmp_path)
    r.open_path("Папки", "Играть всё")
    r.battery(40, crate=25)
    r.lbo(True)
    r.run(1.0)
    r.lbo(False)                            # a glitch: ignored
    r.run(3.0)
    assert r.app.auto_off_left(r.clock()) is None
    r.lbo(True)
    r.run(2.1)
    assert r.app.auto_off_left(r.clock()) == 3
    assert r.app.auto_reason == "lbo"
    r.run(3.6)
    assert r.app.halted


def test_menu_hold_hurries_the_countdown(tmp_path):
    r = Rig(tmp_path)
    r.battery(4, reads=3)
    r.hal.buttons.set(Btn.MENU, True)
    r.run(3.2)
    r.hal.buttons.set(Btn.MENU, False)
    r.run(0.6)
    assert r.app.halted


def test_sigterm_while_system_stops_leaves_shutdown_screen(tmp_path):
    r = Rig(tmp_path)
    r.hal.system.is_stopping = True
    r.app.post(Quit("sigterm"))
    r.run(0.02)
    assert not r.app.running
    r.app.stop()
    assert r.hal.display.persisted and r.shows(A.shutting_down())


def test_plain_service_restart_does_not_persist_screen(tmp_path):
    r = Rig(tmp_path)
    r.app.post(Quit("sigterm"))
    r.run(0.02)
    r.app.stop()
    assert not r.hal.display.persisted
    assert (r.cfg.state_dir / "state.json").exists()


def test_failed_poweroff_on_pi_says_so(tmp_path):
    r = Rig(tmp_path)
    r.hal.kind = "pi"
    r.hal.system.poweroff_ok = False
    r.app.request_shutdown()
    r.run(0.6)
    assert r.app.halted
    assert r.shows(A.message("Не выключилось", "Всё сохранено, можно сдвигать ползунок"))
