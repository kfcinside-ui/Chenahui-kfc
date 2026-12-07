from pocketplayer.config import BatteryCfg
from pocketplayer.events import BatteryReading
from pocketplayer.power.battery import BatteryPolicy, PowerOff, Warn


def R(soc, crate=-5.0):
    return BatteryReading(soc=soc, voltage=3.7, crate=crate)


def feed(p, socs, crate=-5.0, t0=0.0):
    out = []
    for i, s in enumerate(socs):
        out += p.reading(None if s is None else R(s, crate), t0 + i * 10)
    return out


def test_each_warning_fires_once_while_discharging():
    p = BatteryPolicy()
    out = feed(p, [40, 16, 15, 14.6, 13, 11, 10, 9.5, 9])
    assert out == [Warn(15, 15), Warn(10, 10)]


def test_starting_below_both_levels_gives_one_warning():
    p = BatteryPolicy()
    assert feed(p, [9, 8.8]) == [Warn(9, 10)]


def test_warning_rearms_after_charging():
    p = BatteryPolicy()
    feed(p, [14])
    assert feed(p, [14.5], crate=20) == []        # charging: no warnings, re-armed
    assert feed(p, [14.2]) == [Warn(14.2, 15)]


def test_small_wobble_does_not_repeat_warning():
    p = BatteryPolicy()
    assert feed(p, [15, 16, 15, 17.5, 14.9]) == [Warn(15, 15)]


def test_poweroff_needs_three_low_reads_in_a_row():
    p = BatteryPolicy()
    assert not [a for a in feed(p, [5, 4.9]) if isinstance(a, PowerOff)]
    assert feed(p, [4.8]) == [PowerOff("battery", 10.0)]
    assert feed(p, [4.5, 4]) == []                # only once


def test_a_higher_read_resets_the_count():
    p = BatteryPolicy()
    out = feed(p, [5, 5, 6, 5, 5])
    assert not [a for a in out if isinstance(a, PowerOff)]
    assert feed(p, [5]) == [PowerOff("battery", 10.0)]


def test_failed_reads_do_not_reset_the_count():
    p = BatteryPolicy()
    out = feed(p, [5, None, 5, None, 4.9])
    assert out[-1] == PowerOff("battery", 10.0)


def test_charging_blocks_soc_poweroff():
    p = BatteryPolicy()
    assert feed(p, [3, 3, 3, 3], crate=15) == []


def test_lbo_glitch_is_ignored():
    p = BatteryPolicy()
    assert p.lbo(True, 0.0) == []
    assert p.tick(1.5) == []
    assert p.lbo(False, 1.9) == []
    assert p.tick(10) == []


def test_lbo_held_powers_off_even_while_charging():
    p = BatteryPolicy()
    feed(p, [50], crate=30)
    p.lbo(True, 100.0)
    assert p.tick(101.9) == []
    assert p.tick(102.0) == [PowerOff("lbo", 3.0)]
    assert p.tick(105.0) == []


def test_lbo_during_battery_countdown_fires_too():
    p = BatteryPolicy()
    feed(p, [5, 5, 5])
    p.lbo(True, 30.0)
    assert p.tick(32.5) == [PowerOff("lbo", 3.0)]


def test_levels_come_from_config():
    p = BatteryPolicy(BatteryCfg(warn_levels=[20], shutdown_soc=2, confirm_reads=1))
    assert feed(p, [19, 2]) == [Warn(19, 20), PowerOff("battery", 10.0)]
