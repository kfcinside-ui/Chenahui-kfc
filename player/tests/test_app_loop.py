from pocketplayer.app import App
from pocketplayer.config import Config
from pocketplayer.events import Btn
from pocketplayer.hal.headless import make_headless


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(tmp_path):
    cfg = Config(data_dir=tmp_path)
    hal = make_headless(cfg)
    clock = Clock()
    app = App(cfg, hal, clock)
    app.hal.buttons.start(app._on_raw_button)
    return app, hal, clock


def run_for(app, clock, seconds):
    end = clock.t + seconds
    while clock.t < end:
        clock.t = round(clock.t + 0.005, 6)
        app.step(0)


def test_button_press_reaches_handler_and_screen(tmp_path):
    app, hal, clock = make(tmp_path)
    hal.buttons.set(Btn.PLAY, True)
    run_for(app, clock, 0.1)
    hal.buttons.set(Btn.PLAY, False)
    run_for(app, clock, 0.1)
    assert app.log_lines[-1] == "Press play"
    assert hal.display.frames >= 1
    assert hal.display.image.size == (128, 128)


def test_knob_poller_posts_clicks(tmp_path):
    app, hal, clock = make(tmp_path)
    app.knob.step()            # anchor
    hal.knob.turn(3)
    app.knob.step()
    run_for(app, clock, 0.05)
    assert app.knob_total == 3


def test_lost_magnet_is_reported(tmp_path):
    app, hal, clock = make(tmp_path)
    app.knob.step()
    hal.knob.ok = False
    clock.t += 3
    app.knob.step()
    run_for(app, clock, 0.05)
    assert app.magnet is False
