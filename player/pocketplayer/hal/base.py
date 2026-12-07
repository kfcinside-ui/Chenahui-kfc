"""Hardware abstraction: the rest of the app only talks to these interfaces.

Implementations: ``pi`` (real hardware), ``emu`` (luma.emulator + keyboard),
``headless`` (in-memory, for tests and canvas rendering).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from ..events import BatteryReading, Btn

ButtonCallback = Callable[[Btn, bool], None]


class Display(ABC):
    width = 128
    height = 128

    @abstractmethod
    def show(self, image) -> None:
        """Push a 128x128 RGB PIL image to the panel."""

    @abstractmethod
    def sleep(self) -> None:
        """Panel off (no pixels lit), contents kept."""

    @abstractmethod
    def wake(self) -> None:
        """Panel on again."""

    def set_brightness(self, level: int) -> None:
        """0..2"""

    def persist(self) -> None:
        """Leave the current image on the panel when the process exits."""

    def close(self) -> None:
        pass


class Buttons(ABC):
    @abstractmethod
    def start(self, callback: ButtonCallback) -> None:
        """Begin reporting raw edges: callback(button, pressed). May be called from any thread."""

    def close(self) -> None:
        pass


class AngleSensor(ABC):
    @abstractmethod
    def read(self) -> int | None:
        """Raw angle 0..4095, or None when the read failed."""

    def magnet_ok(self) -> bool:
        return True


class FuelGauge(ABC):
    @abstractmethod
    def read(self) -> BatteryReading | None:
        ...


class LowBatteryPin(ABC):
    @abstractmethod
    def is_low(self) -> bool:
        ...


class System(ABC):
    """Privileged actions (on the Pi via the player-sys helper)."""

    def poweroff(self) -> bool:
        return False

    def wifi(self, on: bool) -> bool:
        return False

    def wifi_connected(self) -> bool:
        return False

    def ssh(self, on: bool) -> bool:
        return False

    def ip_address(self) -> str | None:
        return None

    def timesync(self) -> bool:
        return False

    def ssh_clients(self) -> int:
        """Established SSH connections (rsync and scp run over SSH)."""
        return 0

    def stopping(self) -> bool:
        """True while the whole system is shutting down (not a plain service restart)."""
        return False

    def reboot(self) -> bool:
        return False

    def maintenance(self) -> bool:
        """Booted for maintenance: writable root, Wi-Fi and SSH on."""
        return False

    def set_maintenance(self, on: bool) -> bool:
        """Set or clear the maintenance flag and reboot (on the Pi this call does not return)."""
        return False


@dataclass
class Hal:
    kind: str
    display: Display
    buttons: Buttons
    knob: AngleSensor
    gauge: FuelGauge
    lbo: LowBatteryPin
    system: System
    poll: Callable[[], None] = lambda: None   # main-thread input pump (emulator)
    frame_interval: float = 0.0               # main loop must spin at least this often (emulator)

    def close(self) -> None:
        for part in (self.buttons, self.display):
            try:
                part.close()
            except Exception:  # pragma: no cover - best effort on exit
                pass
