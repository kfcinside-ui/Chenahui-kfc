"""When to warn about the battery and when to power off. Pure logic, no clock of its own.

Feed it gauge readings and LBO edges; it answers with actions for the app.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import BatteryCfg
from ..events import BatteryReading


@dataclass(frozen=True)
class Warn:
    soc: float
    level: int


@dataclass(frozen=True)
class PowerOff:
    reason: str            # 'battery' | 'lbo'
    countdown_s: float


class BatteryPolicy:
    def __init__(self, cfg: BatteryCfg | None = None):
        self.cfg = cfg or BatteryCfg()
        self.levels = sorted(set(int(x) for x in self.cfg.warn_levels), reverse=True)
        self.warned: set[int] = set()
        self.low_reads = 0
        self.lbo_since: float | None = None
        self.fired: PowerOff | None = None
        self.lbo_fired = False

    def charging(self, r: BatteryReading | None) -> bool:
        return r is not None and r.crate > self.cfg.charging_crate

    # -- gauge ------------------------------------------------------------------

    def reading(self, r: BatteryReading | None, t: float) -> list:
        if r is None:                     # failed read: keep counting from where we were
            return []
        out: list = []
        charging = self.charging(r)

        for level in list(self.warned):   # re-arm after charging or a clear rise
            if charging or r.soc >= level + self.cfg.warn_rearm:
                self.warned.discard(level)
        crossed = [lv for lv in self.levels if r.soc <= lv and lv not in self.warned]
        if crossed and not charging:
            self.warned.update(lv for lv in self.levels if r.soc <= lv)
            if r.soc > self.cfg.shutdown_soc:
                out.append(Warn(r.soc, min(crossed)))

        if r.soc <= self.cfg.shutdown_soc and not charging:
            self.low_reads += 1
        else:
            self.low_reads = 0
        if self.low_reads >= self.cfg.confirm_reads and self.fired is None:
            self.fired = PowerOff("battery", self.cfg.countdown_s)
            out.append(self.fired)
        return out

    # -- LBO pin -----------------------------------------------------------------

    def lbo(self, low: bool, t: float) -> list:
        if low and self.lbo_since is None:
            self.lbo_since = t
        elif not low:
            self.lbo_since = None
        return self.tick(t)

    def tick(self, t: float) -> list:
        if self.lbo_fired or self.lbo_since is None:
            return []
        if t - self.lbo_since >= self.cfg.lbo_hold_s:
            self.lbo_fired = True         # fires even during a battery countdown: it may shorten it
            self.fired = PowerOff("lbo", self.cfg.lbo_countdown_s)
            return [self.fired]
        return []
