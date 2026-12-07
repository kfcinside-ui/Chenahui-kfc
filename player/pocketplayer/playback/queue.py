"""Play queue with shuffle and repeat. Pure logic, serialisable."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass

REPEAT_MODES = ("off", "all", "one")


@dataclass(frozen=True)
class Item:
    kind: str                 # 'local' | 'yandex'
    ref: str                  # relative path, or yandex track id
    title: str
    artist: str
    album: str
    duration: float | None = None
    album_key: str = ""


class Queue:
    def __init__(self, rng: random.Random | None = None):
        self.items: list[Item] = []
        self.order: list[int] = []
        self.pos = 0
        self.shuffle = False
        self.repeat = "off"
        self.linear = False       # a radio-like stream (the wave): no shuffle, no repeat
        self.rng = rng or random.Random()

    # -- building -------------------------------------------------------------

    def replace(self, items: list[Item], start: int = 0, linear: bool = False) -> Item | None:
        self.items = list(items)
        self.linear = linear
        if not self.items:
            self.order, self.pos = [], 0
            return None
        start = max(0, min(start, len(self.items) - 1))
        self.order = list(range(len(self.items)))
        if self.shuffle and not linear:
            self._shuffle_keep(start)
        else:
            self.pos = start
        return self.current()

    def extend(self, items: list[Item]) -> None:
        """Append at the end of the play order (the wave grows this way)."""
        n = len(self.items)
        self.items.extend(items)
        self.order.extend(range(n, n + len(items)))

    def drop_upcoming(self) -> None:
        """Forget everything after the current track (linear queues only)."""
        if not self.linear or not self.items:
            return
        keep = self.order[: self.pos + 1]
        self.items = [self.items[i] for i in keep]
        self.order = list(range(len(self.items)))

    def upcoming(self) -> list[Item]:
        """Tracks after the current one, in play order (no wrap-around)."""
        return [self.items[i] for i in self.order[self.pos + 1:]]

    def _shuffle_keep(self, first: int) -> None:
        rest = [i for i in range(len(self.items)) if i != first]
        self.rng.shuffle(rest)
        self.order = [first] + rest
        self.pos = 0

    def set_shuffle(self, on: bool) -> None:
        if on == self.shuffle:
            return
        self.shuffle = on
        if not self.items or self.linear:
            return
        cur = self.order[self.pos]
        if on:
            self._shuffle_keep(cur)
        else:
            self.order = list(range(len(self.items)))
            self.pos = cur

    def cycle_repeat(self) -> str:
        self.repeat = REPEAT_MODES[(REPEAT_MODES.index(self.repeat) + 1) % len(REPEAT_MODES)]
        return self.repeat

    # -- navigation ---------------------------------------------------------------

    def current(self) -> Item | None:
        if not self.items:
            return None
        return self.items[self.order[self.pos]]

    def _next_pos(self, auto: bool) -> int | None:
        if not self.items:
            return None
        repeat = "off" if self.linear else self.repeat
        if auto and repeat == "one":
            return self.pos
        if self.pos + 1 < len(self.order):
            return self.pos + 1
        if repeat in ("all", "one"):
            return 0
        return None

    def peek_next(self) -> Item | None:
        """What plays after the current track ends by itself (for gapless preloading)."""
        p = self._next_pos(auto=True)
        return None if p is None else self.items[self.order[p]]

    def advance(self, auto: bool = True) -> Item | None:
        """Move on. auto=True: the track ended; False: the user pressed next."""
        p = self._next_pos(auto)
        if p is None:
            return None
        self.pos = p
        return self.current()

    def back(self) -> Item | None:
        if not self.items:
            return None
        if self.pos > 0:
            self.pos -= 1
        elif self.repeat in ("all", "one") and not self.linear:
            self.pos = len(self.order) - 1
        return self.current()

    def __len__(self) -> int:
        return len(self.items)

    # -- persistence --------------------------------------------------------------

    def to_dict(self) -> dict:
        return {"items": [asdict(i) for i in self.items], "order": self.order, "pos": self.pos,
                "shuffle": self.shuffle, "repeat": self.repeat, "linear": self.linear}

    @classmethod
    def from_dict(cls, d: dict, rng: random.Random | None = None) -> "Queue":
        q = cls(rng)
        try:
            q.items = [Item(**i) for i in d.get("items", [])]
            q.order = [int(i) for i in d.get("order", [])]
            q.pos = int(d.get("pos", 0))
            q.shuffle = bool(d.get("shuffle", False))
            q.repeat = d.get("repeat", "off") if d.get("repeat") in REPEAT_MODES else "off"
            q.linear = bool(d.get("linear", False))
            if sorted(q.order) != list(range(len(q.items))) or not 0 <= q.pos < max(1, len(q.order)):
                q.order = list(range(len(q.items)))
                q.pos = 0
        except (TypeError, ValueError):
            return cls(rng)
        return q
