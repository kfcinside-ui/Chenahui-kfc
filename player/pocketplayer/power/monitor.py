"""Background thread: samples the LBO pin often and the fuel gauge now and then."""

from __future__ import annotations

import threading
import time

from ..events import BatteryUpdate, LowBatteryPin

LBO_PERIOD_S = 0.2


class PowerMonitor(threading.Thread):
    def __init__(self, gauge, lbo, post, clock=time.monotonic, gauge_period: float = 10.0):
        super().__init__(name="power", daemon=True)
        self.gauge = gauge
        self.lbo = lbo
        self.post = post
        self.clock = clock
        self.gauge_period = gauge_period
        self._stop = threading.Event()
        self._lbo_low: bool | None = None
        self._next_gauge = 0.0

    def step(self, force_gauge: bool = False) -> float:
        """One sample; returns the delay until the next one."""
        now = self.clock()
        try:
            low = bool(self.lbo.is_low())
        except Exception:          # a flaky pin read must not stop the thread
            low = False
        if low != self._lbo_low:
            self._lbo_low = low
            self.post(LowBatteryPin(low, now))
        if force_gauge or now >= self._next_gauge:
            self._next_gauge = now + self.gauge_period
            try:
                reading = self.gauge.read()
            except Exception:
                reading = None
            self.post(BatteryUpdate(reading, now))
        return LBO_PERIOD_S

    def run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self.step())

    def stop(self) -> None:
        self._stop.set()
