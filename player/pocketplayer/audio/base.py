"""Audio output interface. Implementations post AudioStarted/AudioEnded events
through the callback given at construction (possibly from another thread)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

EQ_PRESETS = {
    "flat": "",
    "bass": "volume=-6dB,equalizer=f=60:t=q:w=0.9:g=6,equalizer=f=140:t=q:w=1:g=3",
    "voice": "volume=-4dB,equalizer=f=120:t=q:w=1:g=-3,equalizer=f=1800:t=q:w=1:g=3,equalizer=f=3500:t=q:w=1.2:g=2",
    "bright": "volume=-5dB,equalizer=f=6000:t=q:w=1:g=3,equalizer=f=11000:t=q:w=1:g=4",
}
EQ_NAMES = {"flat": "Ровно", "bass": "Басы", "voice": "Голос", "bright": "Ярко"}


class Audio(ABC):
    def __init__(self, post: Callable[[object], None]):
        self.post = post

    @abstractmethod
    def load(self, path: str, start: float = 0.0, paused: bool = False,
             duration: float | None = None) -> None:
        """Replace whatever plays with ``path``."""

    @abstractmethod
    def set_next(self, path: str | None, duration: float | None = None) -> None:
        """Preload the track that follows (gapless); None clears it."""

    @abstractmethod
    def pause(self, paused: bool) -> None: ...

    @abstractmethod
    def seek(self, seconds: float) -> None:
        """Absolute position in seconds."""

    @abstractmethod
    def stop(self) -> None:
        """Stop and release the output device."""

    @abstractmethod
    def set_volume(self, volume: float) -> None:
        """0..100, mpv's cubic scale."""

    def set_eq(self, preset: str) -> None:
        pass

    @property
    @abstractmethod
    def position(self) -> float | None: ...

    @property
    @abstractmethod
    def duration(self) -> float | None: ...

    def tick(self, now: float) -> None:
        """Called from the main loop (only the fake backend needs it)."""

    def close(self) -> None:
        pass
