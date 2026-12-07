from pocketplayer.config import ButtonsCfg
from pocketplayer.events import Btn, ComboLock, HoldEnd, HoldRepeat, HoldStart, LongHold, Press
from pocketplayer.input.buttons import ButtonMachine


class Sim:
    """Drives a ButtonMachine with a fake clock, ticking every 5 ms."""

    def __init__(self, **cfg):
        self.m = ButtonMachine(ButtonsCfg(**cfg))
        self.t = 0.0
        self.out = []

    def edge(self, b, pressed):
        self.out += self.m.on_raw(b, pressed, self.t)

    def wait(self, seconds):
        end = self.t + seconds
        while self.t < end - 1e-9:
            self.t = round(self.t + 0.005, 6)
            self.out += self.m.tick(self.t)

    def tap(self, b, length=0.1):
        self.edge(b, True)
        self.wait(length)
        self.edge(b, False)
        self.wait(0.05)


def test_short_press():
    s = Sim()
    s.tap(Btn.PLAY)
    assert s.out == [Press(Btn.PLAY)]


def test_contact_bounce_gives_one_press():
    s = Sim()
    for pressed in (True, False, True, False, True):
        s.edge(Btn.NEXT, pressed)
        s.wait(0.002)
    s.wait(0.1)
    for pressed in (False, True, False):
        s.edge(Btn.NEXT, pressed)
        s.wait(0.002)
    s.wait(0.1)
    assert s.out == [Press(Btn.NEXT)]


def test_glitch_shorter_than_debounce_is_ignored():
    s = Sim(debounce_ms=25)
    s.edge(Btn.BACK, True)
    s.wait(0.01)
    s.edge(Btn.BACK, False)
    s.wait(0.1)
    assert s.out == []


def test_seek_hold_repeats_and_ends_without_press():
    s = Sim(seek_hold_s=0.6, seek_repeat_s=0.3)
    s.edge(Btn.NEXT, True)
    s.wait(1.6)
    s.edge(Btn.NEXT, False)
    s.wait(0.05)
    assert s.out[0] == HoldStart(Btn.NEXT)
    repeats = [e for e in s.out if isinstance(e, HoldRepeat)]
    assert [r.count for r in repeats] == [1, 2, 3]
    assert s.out[-1] == HoldEnd(Btn.NEXT)
    assert Press(Btn.NEXT) not in s.out


def test_play_hold_is_like():
    s = Sim(like_hold_s=0.8)
    s.edge(Btn.PLAY, True)
    s.wait(1.0)
    s.edge(Btn.PLAY, False)
    s.wait(0.05)
    assert s.out == [HoldStart(Btn.PLAY), HoldEnd(Btn.PLAY)]


def test_menu_released_early_cancels_shutdown():
    s = Sim(menu_arm_s=0.5, menu_hold_s=3.0)
    s.edge(Btn.MENU, True)
    s.wait(1.5)
    assert 0.45 < s.m.hold_progress(Btn.MENU, s.t) < 0.55
    s.edge(Btn.MENU, False)
    s.wait(0.05)
    assert s.out == [HoldStart(Btn.MENU), HoldEnd(Btn.MENU)]


def test_menu_long_hold_fires_once():
    s = Sim(menu_arm_s=0.5, menu_hold_s=3.0)
    s.edge(Btn.MENU, True)
    s.wait(4.0)
    s.edge(Btn.MENU, False)
    s.wait(0.05)
    assert s.out == [HoldStart(Btn.MENU), LongHold(Btn.MENU)]


def test_menu_short_press():
    s = Sim()
    s.tap(Btn.MENU, 0.2)
    assert s.out == [Press(Btn.MENU)]


def test_lock_combo():
    s = Sim(lock_combo_s=2.0)
    s.edge(Btn.BACK, True)
    s.wait(0.1)
    s.edge(Btn.NEXT, True)
    s.wait(2.1)
    s.edge(Btn.BACK, False)
    s.edge(Btn.NEXT, False)
    s.wait(0.1)
    assert s.out == [ComboLock()]


def test_lock_combo_released_early_does_nothing():
    s = Sim(lock_combo_s=2.0)
    s.edge(Btn.NEXT, True)
    s.edge(Btn.BACK, True)
    s.wait(1.0)
    s.edge(Btn.NEXT, False)
    s.wait(0.5)
    s.edge(Btn.BACK, False)
    s.wait(0.1)
    assert s.out == []


def test_combo_during_seek_ends_the_seek():
    s = Sim(seek_hold_s=0.6, lock_combo_s=2.0)
    s.edge(Btn.BACK, True)
    s.wait(0.7)
    s.edge(Btn.NEXT, True)
    s.wait(2.1)
    s.edge(Btn.BACK, False)
    s.edge(Btn.NEXT, False)
    s.wait(0.1)
    assert s.out[0] == HoldStart(Btn.BACK)
    assert HoldEnd(Btn.BACK) in s.out
    assert s.out[-1] == ComboLock()
    assert not any(isinstance(e, Press) for e in s.out)


def test_busy_flag():
    s = Sim()
    assert not s.m.busy()
    s.edge(Btn.PLAY, True)
    assert s.m.busy()
    s.wait(0.1)
    s.edge(Btn.PLAY, False)
    s.wait(0.1)
    assert not s.m.busy()
