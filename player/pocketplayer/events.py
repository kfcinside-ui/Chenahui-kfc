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


@dataclass(frozen=True)
class UpdateChecked:
    """A new version in /data/app/new passed (or failed) its self-test."""
    ok: bool
    reason: str = ""


# Audio ----------------------------------------------------------------------------

@dataclass(frozen=True)
class AudioStarted:
    path: str


@dataclass(frozen=True)
class AudioEnded:
    reason: str          # 'eof' | 'stop' | 'error' | 'quit' | 'redirect'


@dataclass(frozen=True)
class AudioError:
    message: str


# Background workers ------------------------------------------------------------------

@dataclass(frozen=True)
class InksReady:
    album_key: str
    inks: tuple | None       # None: cover missing or colourless


@dataclass(frozen=True)
class ScanDone:
    added: int = 0
    updated: int = 0
    removed: int = 0
    total: int = 0
    error: str = ""
    manual: bool = False


# Yandex and the network ------------------------------------------------------------------

@dataclass(frozen=True)
class NetState:
    online: bool


@dataclass(frozen=True)
class DownloadReady:
    track_id: str
    ok: bool


@dataclass(frozen=True)
class WaveTracks:
    session_id: str = ""
    batch_id: str = ""
    tracks: tuple = ()           # YTrack, in play order
    ok: bool = True


@dataclass(frozen=True)
class YandexData:
    what: str                    # meta | playlist | pinned


@dataclass(frozen=True)
class YandexError:
    kind: str                    # token
