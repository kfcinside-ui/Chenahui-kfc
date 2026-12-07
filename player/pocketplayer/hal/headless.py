"""In-memory hardware for tests, scripted runs and canvas rendering."""

from __future__ import annotations

from pathlib import Path

from ..events import BatteryReading, Btn
from ..input.knob import COUNTS
from .base import AngleSensor, Buttons, ButtonCallback, Display, FuelGauge, Hal, LowBatteryPin, System


class MemoryDisplay(Display):
    def __init__(self):
        self.image = None
        self.awake = True
        self.brightness = 2
        self.frames = 0
        self.persisted = False

    def show(self, image) -> None:
        self.image = image.copy()
        self.frames += 1

    def sleep(self) -> None:
        self.awake = False

    def wake(self) -> None:
        self.awake = True

    def set_brightness(self, level: int) -> None:
        self.brightness = level

    def persist(self) -> None:
        self.persisted = True

    def save(self, path: Path, scale: int = 1) -> None:
        img = self.image
        if scale != 1:
            from PIL import Image
            img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
        img.save(path)


class FakeButtons(Buttons):
    def __init__(self):
        self._cb: ButtonCallback | None = None

    def start(self, callback: ButtonCallback) -> None:
        self._cb = callback

    def set(self, button: Btn, pressed: bool) -> None:
        if self._cb:
            self._cb(button, pressed)


class FakeAngle(AngleSensor):
    def __init__(self, clicks_per_rev: int = 24):
        self.angle = 0
        self.ok = True
        self.step = COUNTS / clicks_per_rev
        self._pos = 0.0

    def turn(self, clicks: float) -> None:
        self._pos += clicks * self.step
        self.angle = int(round(self._pos)) % COUNTS

    def read(self) -> int | None:
        return self.angle if self.ok else None

    def magnet_ok(self) -> bool:
        return self.ok


class FakeGauge(FuelGauge):
    def __init__(self, soc: float = 82.0, voltage: float = 3.9, crate: float = -4.0):
        self.reading: BatteryReading | None = BatteryReading(soc, voltage, crate)

    def set(self, soc: float | None = None, crate: float | None = None) -> None:
        r = self.reading or BatteryReading(50.0, 3.7, -4.0)
        soc = r.soc if soc is None else max(0.0, min(100.0, soc))
        crate = r.crate if crate is None else crate
        voltage = 3.3 + 0.9 * soc / 100.0
        self.reading = BatteryReading(soc, voltage, crate)

    def read(self) -> BatteryReading | None:
        return self.reading


class FakeLbo(LowBatteryPin):
    def __init__(self):
        self.low = False

    def is_low(self) -> bool:
        return self.low


class FakeSystem(System):
    def __init__(self):
        self.calls: list[tuple] = []
        self.wifi_on = False
        self.ssh_on = False
        self.is_stopping = False
        self.poweroff_ok = True
        self.connect_ok = True        # False: the radio is on but no network joins
        self.clients = 0              # established SSH connections
        self.maint = False
        self.maint_ok = True

    def poweroff(self) -> bool:
        self.calls.append(("poweroff",))
        return self.poweroff_ok

    def stopping(self) -> bool:
        return self.is_stopping

    def wifi(self, on: bool) -> bool:
        self.calls.append(("wifi", on))
        self.wifi_on = on
        return True

    def wifi_connected(self) -> bool:
        return self.wifi_on and self.connect_ok

    def ssh(self, on: bool) -> bool:
        self.calls.append(("ssh", on))
        self.ssh_on = on
        return True

    def ip_address(self) -> str | None:
        return "192.168.1.42" if self.wifi_connected() else None

    def ssh_clients(self) -> int:
        return self.clients if self.ssh_on else 0

    def timesync(self) -> bool:
        self.calls.append(("timesync",))
        return True

    def reboot(self) -> bool:
        self.calls.append(("reboot",))
        return True

    def maintenance(self) -> bool:
        return self.maint

    def set_maintenance(self, on: bool) -> bool:
        self.calls.append(("maint", on))
        if self.maint_ok:
            self.maint = on
        return self.maint_ok


def make_headless(cfg=None) -> Hal:
    cpr = cfg.knob.clicks_per_rev if cfg else 24
    return Hal(kind="headless", display=MemoryDisplay(), buttons=FakeButtons(),
               knob=FakeAngle(cpr), gauge=FakeGauge(), lbo=FakeLbo(), system=FakeSystem())
