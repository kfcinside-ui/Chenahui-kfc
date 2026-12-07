"""Real hardware on the Raspberry Pi Zero 2 W.

SSD1351 on SPI0 (luma.oled), buttons and LBO via gpiozero, AS5600 on the
bit-banged I2C bus 3, MAX17048 on I2C bus 1. Imports are lazy so this module
can be imported (and its pure helpers tested) on a PC.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ..events import BatteryReading, Btn
from .base import AngleSensor, Buttons, ButtonCallback, Display, FuelGauge, Hal, LowBatteryPin, System

log = logging.getLogger(__name__)

# AS5600 registers
AS5600_RAW_ANGLE = 0x0C
AS5600_STATUS = 0x0B
AS5600_MD = 0x20          # magnet detected

# MAX17048 registers
MAX_VCELL = 0x02
MAX_SOC = 0x04
MAX_VERSION = 0x08
MAX_CRATE = 0x16

BRIGHTNESS = (0x30, 0x80, 0xFF)


def decode_as5600_angle(hi: int, lo: int) -> int:
    return ((hi & 0x0F) << 8) | lo


def decode_max17048(vcell: bytes, soc: bytes, crate: bytes) -> BatteryReading:
    v = ((vcell[0] << 8) | vcell[1]) * 78.125e-6
    pct = soc[0] + soc[1] / 256.0
    raw = (crate[0] << 8) | crate[1]
    if raw & 0x8000:
        raw -= 0x10000
    return BatteryReading(soc=min(pct, 100.0), voltage=v, crate=raw * 0.208)


def retry(fn, seconds: float = 5.0, step: float = 0.25, errors=(OSError,), sleep=time.sleep,
          clock=time.monotonic):
    """Call fn until it stops raising OSError. The service starts right after /data is
    mounted, sometimes before udev has given the player group access to SPI and GPIO."""
    end = clock() + seconds
    while True:
        try:
            return fn()
        except errors as e:
            if clock() >= end:
                raise
            log.info("device not ready yet (%s), retrying", e)
            sleep(step)


class OledSSD1351(Display):
    def __init__(self, cfg):
        from luma.core.interface.serial import spi
        from luma.oled.device import ssd1351

        d, p = cfg.display, cfg.pins
        serial = retry(lambda: spi(port=d.spi_port, device=d.spi_device, gpio_DC=p.oled_dc,
                                   gpio_RST=p.oled_rst, bus_speed_hz=d.spi_hz))
        self.dev = ssd1351(serial, width=128, height=128, rotate=d.rotate, bgr=d.bgr)
        self.set_brightness(d.brightness)

    def show(self, image) -> None:
        self.dev.display(image)

    def sleep(self) -> None:
        self.dev.hide()

    def wake(self) -> None:
        self.dev.show()

    def set_brightness(self, level: int) -> None:
        self.dev.contrast(BRIGHTNESS[max(0, min(2, level))])

    def persist(self) -> None:
        # luma clears and blanks the panel at exit unless persist is set
        self.dev.persist = True


class GpioButtons(Buttons):
    def __init__(self, cfg):
        self.cfg = cfg
        self._devs = []

    def start(self, callback: ButtonCallback) -> None:
        from gpiozero import Button

        p = self.cfg.pins
        for btn, pin in ((Btn.BACK, p.back), (Btn.PLAY, p.play), (Btn.NEXT, p.next), (Btn.MENU, p.menu)):
            # gpiozero reports a gpiochip it may not open yet as its own error, not OSError
            dev = retry(lambda pin=pin: Button(pin, pull_up=True, bounce_time=None), errors=(Exception,))
            dev.when_pressed = lambda b=btn: callback(b, True)
            dev.when_released = lambda b=btn: callback(b, False)
            self._devs.append(dev)
            if dev.is_pressed:
                callback(btn, True)

    def close(self) -> None:
        for d in self._devs:
            d.close()


class _I2C:
    """smbus2 bus that reopens itself after errors."""

    def __init__(self, bus: int):
        self.bus_no = bus
        self._bus = None
        self.lock = threading.Lock()

    def block(self, addr: int, reg: int, n: int) -> bytes:
        from smbus2 import SMBus

        with self.lock:
            try:
                if self._bus is None:
                    self._bus = SMBus(self.bus_no)
                return bytes(self._bus.read_i2c_block_data(addr, reg, n))
            except OSError:
                if self._bus is not None:
                    try:
                        self._bus.close()
                    except OSError:
                        pass
                self._bus = None
                raise


class AS5600(AngleSensor):
    def __init__(self, cfg):
        self.bus = _I2C(cfg.knob.bus)
        self.addr = cfg.knob.address

    def read(self) -> int | None:
        try:
            hi, lo = self.bus.block(self.addr, AS5600_RAW_ANGLE, 2)
        except OSError:
            return None
        return decode_as5600_angle(hi, lo)

    def magnet_ok(self) -> bool:
        try:
            (status,) = self.bus.block(self.addr, AS5600_STATUS, 1)
        except OSError:
            return False
        return bool(status & AS5600_MD)


class MAX17048(FuelGauge):
    def __init__(self, cfg):
        self.bus = _I2C(cfg.battery.bus)
        self.addr = cfg.battery.address

    def read(self) -> BatteryReading | None:
        try:
            return decode_max17048(self.bus.block(self.addr, MAX_VCELL, 2),
                                   self.bus.block(self.addr, MAX_SOC, 2),
                                   self.bus.block(self.addr, MAX_CRATE, 2))
        except OSError as e:
            log.warning("MAX17048 read failed: %s", e)
            return None


class GpioLbo(LowBatteryPin):
    def __init__(self, cfg):
        from gpiozero import DigitalInputDevice

        # pull_up=True: the device is "active" when the pin is pulled low
        self.dev = retry(lambda: DigitalInputDevice(cfg.pins.lbo, pull_up=True), errors=(Exception,))

    def is_low(self) -> bool:
        return bool(self.dev.is_active)


class PiSystem(System):
    HELPER = "/usr/local/sbin/player-sys"

    def __init__(self, data_dir: Path = Path("/data")):
        self.maint_flag = Path(data_dir) / "system" / "maint"

    def _run(self, *args: str, timeout: float = 30) -> subprocess.CompletedProcess | None:
        cmd = ["sudo", "-n", self.HELPER, *args]
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.error("player-sys %s failed: %s", args, e)
            return None

    def _ok(self, *args: str, timeout: float = 30) -> bool:
        r = self._run(*args, timeout=timeout)
        if r is not None and r.returncode != 0:
            log.error("player-sys %s: %s", args, (r.stderr or "").strip())
        return r is not None and r.returncode == 0

    def poweroff(self) -> bool:
        return self._ok("poweroff")

    def stopping(self) -> bool:
        try:
            r = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True,
                               timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.stdout.strip() == "stopping"

    def reboot(self) -> bool:
        return self._ok("reboot")

    def maintenance(self) -> bool:
        return self.maint_flag.exists()

    def set_maintenance(self, on: bool) -> bool:
        return self._ok("maint-on" if on else "maint-off")

    def wifi(self, on: bool) -> bool:
        return self._ok("wifi-on" if on else "wifi-off", timeout=40)

    def wifi_connected(self) -> bool:
        return self.ip_address() is not None

    def ssh(self, on: bool) -> bool:
        return self._ok("ssh-on" if on else "ssh-off")

    def ip_address(self) -> str | None:
        if not shutil.which("ip"):
            return None
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show", "wlan0"],
                                 capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for part in out.split():
            if "/" in part and part.count(".") == 3:
                return part.split("/")[0]
        return None

    def timesync(self) -> bool:
        return self._ok("timesync", timeout=40)

    def ssh_clients(self) -> int:
        """Counts established connections to port 22; needs no root."""
        try:
            out = subprocess.run(["ss", "-Htn", "state", "established", "( sport = :22 )"],
                                 capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return 0
        return sum(1 for line in out.splitlines() if line.strip())


def make_pi(cfg) -> Hal:
    return Hal(kind="pi", display=OledSSD1351(cfg), buttons=GpioButtons(cfg),
               knob=AS5600(cfg), gauge=MAX17048(cfg), lbo=GpioLbo(cfg), system=PiSystem(cfg.data_dir))


def is_raspberry_pi() -> bool:
    try:
        with open("/proc/device-tree/model", "rb") as f:
            return b"Raspberry Pi" in f.read()
    except OSError:
        return False
