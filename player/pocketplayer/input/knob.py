"""AS5600 absolute angle -> relative movement -> virtual detent clicks.

Pure logic, no I/O: feed raw 12-bit angles, get signed click counts back.
"""

from __future__ import annotations

COUNTS = 4096
HALF = COUNTS // 2


def wrap_delta(new: int, old: int) -> int:
    """Shortest signed distance from old to new on a 4096-count circle."""
    return ((new - old + HALF) % COUNTS) - HALF


class KnobDecoder:
    """Turns absolute angles into virtual clicks with hysteresis.

    Detent centres sit every ``COUNTS / clicks_per_rev`` counts, anchored at
    the first reading. Crossing into the next detent requires moving
    ``0.5 + hysteresis`` of a click from the current centre, so jitter
    around a boundary cannot produce click/unclick chatter.
    """

    def __init__(self, clicks_per_rev: int = 24, hysteresis: float = 0.25,
                 invert: bool = False):
        if clicks_per_rev <= 0:
            raise ValueError("clicks_per_rev must be positive")
        if not 0 <= hysteresis < 0.5:
            raise ValueError("hysteresis must be in [0, 0.5)")
        self.step = COUNTS / clicks_per_rev
        self.hysteresis = hysteresis
        self.invert = invert
        self._last: int | None = None
        self._pos = 0.0        # unwrapped position in counts
        self._detent = 0       # index of the current detent
        self.last_delta = 0

    def reset(self) -> None:
        self._last = None
        self._pos = 0.0
        self._detent = 0

    def feed(self, raw: int | None) -> int:
        """Feed one angle reading (0..4095, or None if unreadable)."""
        self.last_delta = 0
        if raw is None:
            return 0
        raw &= COUNTS - 1
        if self._last is None:
            self._last = raw
            return 0
        d = wrap_delta(raw, self._last)
        self._last = raw
        if self.invert:
            d = -d
        self.last_delta = d
        self._pos += d

        before = self._detent
        up = (0.5 + self.hysteresis) * self.step
        while self._pos >= self._detent * self.step + up:
            self._detent += 1
        while self._pos <= self._detent * self.step - up:
            self._detent -= 1
        return self._detent - before


class Accelerator:
    """Multiplies clicks when they arrive fast (for scrolling long lists)."""

    def __init__(self, tiers=((0.035, 4), (0.08, 2))):
        self.tiers = tiers
        self._last_t: float | None = None

    def apply(self, clicks: int, t: float) -> int:
        if clicks == 0:
            return 0
        mult = 1
        if self._last_t is not None:
            per_click = (t - self._last_t) / abs(clicks)
            for limit, m in self.tiers:
                if per_click < limit:
                    mult = m
                    break
        self._last_t = t
        return clicks * mult
