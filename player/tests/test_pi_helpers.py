"""Pure helpers of the Pi HAL (no hardware needed)."""

import pytest

from pocketplayer.hal.pi import PiSystem, decode_as5600_angle, decode_max17048, retry


def test_decoders():
    assert decode_as5600_angle(0xFF, 0xFF) == 4095
    r = decode_max17048(bytes([0xD0, 0x00]), bytes([50, 128]), bytes([0xFF, 0xFF]))
    assert round(r.voltage, 2) == 4.16 and r.soc == 50.5 and r.crate < 0


class Ticker:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_retry_waits_for_udev_then_gives_up():
    t = Ticker()
    tries = []

    def opens_on_third():
        tries.append(t.t)
        if len(tries) < 3:
            raise PermissionError("/dev/spidev0.0")
        return "dev"
    assert retry(opens_on_third, sleep=t.sleep, clock=t) == "dev"

    def never():
        raise PermissionError("nope")
    with pytest.raises(PermissionError):
        retry(never, seconds=1.0, sleep=t.sleep, clock=t)


def test_retry_lets_other_errors_through_unless_asked():
    def bad():
        raise ValueError("bug")
    with pytest.raises(ValueError):
        retry(bad, sleep=lambda s: None)


def test_maintenance_flag_lives_on_data(tmp_path):
    s = PiSystem(tmp_path)
    assert not s.maintenance()
    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "maint").write_text("")
    assert s.maintenance()


def test_waits_for_the_sound_card(tmp_path):
    from pocketplayer.audio.mpv_backend import wait_for_sound_card
    t = Ticker()
    pcm = tmp_path / "pcmC0D0p"

    def sleep(s):
        t.sleep(s)
        if t.t >= 1.0:
            pcm.write_text("")                    # the driver loaded
    assert wait_for_sound_card(5.0, str(tmp_path / "pcmC*D*p"), sleep, t)
    assert 1.0 <= t.t < 1.2
    assert not wait_for_sound_card(0.5, str(tmp_path / "nothing*"), t.sleep, t)
