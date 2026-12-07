"""Background thread that polls the knob angle and posts KnobTurn events."""

from __future__ import annotations

import threading
import time

from ..events import KnobStatus, KnobTurn
from .knob import KnobDecoder


class KnobPoller(threading.Thread):
    NOISE = 3            # counts; below this the knob counts as idle
    MAGNET_CHECK_S = 2.0

    def __init__(self, sensor, cfg, post, clock=time.monotonic):
        super().__init__(name="knob", daemon=True)
        self.sensor = sensor
        self.cfg = cfg
        self.post = post
        self.clock = clock
        self.decoder = KnobDecoder(cfg.clicks_per_rev, cfg.hysteresis, cfg.invert)
        self._stop = threading.Event()
        self._last_active = -1e9
        self._magnet: bool | None = None
        self._next_magnet = 0.0

    def step(self) -> float:
        """One poll; returns the delay until the next one."""
        now = self.clock()
        if now >= self._next_magnet:
            self._next_magnet = now + self.MAGNET_CHECK_S
            ok = self.sensor.magnet_ok()
            if ok != self._magnet:
                self._magnet = ok
                self.post(KnobStatus(ok))
                if ok:
                    self.decoder.reset()
        if self._magnet is False:
            return 1 / self.cfg.poll_idle_hz
        clicks = self.decoder.feed(self.sensor.read())
        if abs(self.decoder.last_delta) > self.NOISE:
            self._last_active = now
        if clicks:
            self.post(KnobTurn(clicks, now))
        active = now - self._last_active < self.cfg.active_window_s
        return 1 / (self.cfg.poll_active_hz if active else self.cfg.poll_idle_hz)

    def run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self.step())

    def stop(self) -> None:
        self._stop.set()
