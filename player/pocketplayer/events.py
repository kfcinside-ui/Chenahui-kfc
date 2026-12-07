"""Events that flow through the single app queue.

Hardware threads and callbacks only ever post these; all state changes happen
on the main loop thread.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Btn(str, Enum):
    BACK = "back"
    PLAY = "play"
    NEXT = "next"
    MENU = "menu"


# Raw input -----------------------------------------------------------------

@dataclass(frozen=True)
class RawButton:
    button: Btn
    pressed: bool
    t: float


@dataclass(frozen=True)
class KnobTurn:
    clicks: int          # signed, + is clockwise
    t: float


@dataclass(frozen=True)
class KnobStatus:
    ok: bool             # magnet present


# Gestures produced by input.buttons.ButtonMachine ---------------------------

@dataclass(frozen=True)
class Press:
    button: Btn


@dataclass(frozen=True)
class HoldStart:
    button: Btn


@dataclass(frozen=True)
class HoldRepeat:
    button: Btn
    count: int


@dataclass(frozen=True)
class HoldEnd:
    button: Btn
    completed: bool = False   # menu: True when the long hold fired


@dataclass(frozen=True)
class LongHold:
    """Menu held for the full shutdown time."""
    button: Btn


@dataclass(frozen=True)
class ComboLock:
    pass


# Power ------------------------------------------------------------------------

@dataclass(frozen=True)
class BatteryReading:
    soc: float           # percent 0..100
    voltage: float       # volts
    crate: float         # %/hour, + charging


@dataclass(frozen=True)
class BatteryUpdate:
    reading: BatteryReading | None
    t: float


@dataclass(frozen=True)
class LowBatteryPin:
    low: bool
    t: float


@dataclass(frozen=True)
class Quit:
    reason: str = ""
