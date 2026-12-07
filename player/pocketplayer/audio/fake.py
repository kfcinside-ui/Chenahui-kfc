"""Silent audio backend with a simulated clock: PC without libmpv, and tests."""

from __future__ import annotations

import time

from ..events import AudioEnded, AudioStarted
from .base import Audio

DEFAULT_DURATION = 180.0


class FakeAudio(Audio):
    def __init__(self, post, clock=time.monotonic):
        super().__init__(post)
        self.clock = clock
        self.path: str | None = None
        self._dur: float | None = None
        self._base = 0.0            # position at _t0
        self._t0 = 0.0
        self.paused = True
        self.next: tuple[str, float | None] | None = None
        self.volume = 50.0
        self.eq = "flat"
        self.loads: list[str] = []

    def _now_pos(self) -> float:
        if self.path is None:
            return 0.0
        if self.paused:
            return self._base
        return self._base + (self.clock() - self._t0)

    def load(self, path, start=0.0, paused=False, duration=None):
        if self.path is not None:
            self.post(AudioEnded("stop"))
        self.path = path
        self._dur = duration or DEFAULT_DURATION
        self._base = start
        self._t0 = self.clock()
        self.paused = paused
        self.next = None
        self.loads.append(path)
        self.post(AudioStarted(path))

    def set_next(self, path, duration=None):
        self.next = (path, duration) if path else None

    def pause(self, paused):
        if paused == self.paused:
            return
        self._base = self._now_pos()
        self._t0 = self.clock()
        self.paused = paused

    def seek(self, seconds):
        self._base = max(0.0, min(seconds, self._dur or seconds))
        self._t0 = self.clock()

    def stop(self):
        if self.path is not None:
            self.post(AudioEnded("stop"))
        self.path = None
        self.next = None
        self.paused = True

    def set_volume(self, volume):
        self.volume = volume

    def set_eq(self, preset):
        self.eq = preset

    @property
    def position(self):
        return None if self.path is None else min(self._now_pos(), self._dur or 0)

    @property
    def duration(self):
        return self._dur if self.path else None

    def tick(self, now):
        if self.path is None or self.paused or self._now_pos() < (self._dur or 0):
            return
        overrun = self._now_pos() - self._dur
        self.post(AudioEnded("eof"))
        if self.next:
            path, dur = self.next
            self.next = None
            self.path, self._dur = path, dur or DEFAULT_DURATION
            self._base, self._t0 = overrun, now
            self.post(AudioStarted(path))
        else:
            self.path = None
            self.paused = True
