from pocketplayer.ui.burnin import PixelShift
from pocketplayer.ui.screen_power import ScreenPower


def test_off_after_30s_without_input_while_playing():
    s = ScreenPower(5, 30)
    s.input(0)
    assert not s.update(29.9, playing=True, paused_since=None)
    assert s.update(30.0, playing=True, paused_since=None)
    assert not s.on
    assert not s.update(31, playing=True, paused_since=None)   # reports the change once


def test_off_5s_after_pause():
    s = ScreenPower(5, 30)
    s.input(0)
    assert not s.update(10, playing=True, paused_since=None)
    assert not s.update(14.9, playing=False, paused_since=10)
    assert s.update(15, playing=False, paused_since=10)


def test_pause_long_ago_counts_from_last_input():
    s = ScreenPower(5, 30)
    s.input(100)
    assert not s.update(104, playing=False, paused_since=0)
    assert s.update(105, playing=False, paused_since=0)


def test_menu_keeps_screen_longer():
    s = ScreenPower(5, 30, menu_s=30)
    s.input(0)
    assert not s.update(20, playing=False, paused_since=0, in_menu=True)
    assert s.update(30, playing=False, paused_since=0, in_menu=True)


def test_input_wakes_and_reports_swallow():
    s = ScreenPower(5, 30)
    s.input(0)
    s.update(40, True, None)
    assert s.input(41) is True        # this press only wakes
    assert s.on
    assert s.input(42) is False       # next one acts


def test_force_on():
    s = ScreenPower(5, 30)
    s.input(0)
    s.update(40, True, None)
    s.force_on(50)
    assert s.on and not s.update(60, True, None)


def test_pixel_shift_stays_within_radius_and_moves():
    p = PixelShift(radius=2, period_s=120)
    seen = {p.offset(t * 120) for t in range(40)}
    assert all(abs(dx) <= 2 and abs(dy) <= 2 for dx, dy in seen)
    assert len(seen) == 17
    assert p.offset(0) == p.offset(119)
    assert PixelShift(radius=0).offset(1000) == (0, 0)
