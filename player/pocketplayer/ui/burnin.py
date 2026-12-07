"""Slowly walk the picture around a small square so no pixel is lit forever."""

from __future__ import annotations


def _offsets(radius: int) -> list[tuple[int, int]]:
    pts = [(0, 0)]
    for r in range(1, radius + 1):
        ring = [(r, 0), (r, r), (0, r), (-r, r), (-r, 0), (-r, -r), (0, -r), (r, -r)]
        pts += ring
    return pts


class PixelShift:
    def __init__(self, radius: int = 2, period_s: float = 120.0):
        self.points = _offsets(max(0, radius))
        self.period = period_s

    def offset(self, now: float) -> tuple[int, int]:
        if len(self.points) == 1 or self.period <= 0:
            return 0, 0
        return self.points[int(now // self.period) % len(self.points)]
