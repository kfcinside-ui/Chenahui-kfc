"""When the panel turns off and what an input does while it is off."""

from __future__ import annotations


class ScreenPower:
    def __init__(self, off_paused_s: float = 5.0, off_playing_s: float = 30.0, menu_s: float = 30.0):
        self.off_paused_s = off_paused_s
        self.off_playing_s = off_playing_s
        self.menu_s = menu_s
        self.on = True
        self.last_input = 0.0

    def input(self, now: float) -> bool:
        """Register user input. Returns True if the screen was off (the input only wakes it)."""
        woke = not self.on
        self.on = True
        self.last_input = now
        return woke

    def force_on(self, now: float) -> None:
        """Alerts (battery, errors) light the screen without counting as a swallowed press."""
        self.on = True
        self.last_input = now

    def deadline(self, playing: bool, paused_since: float | None, in_menu: bool) -> float:
        if in_menu:
            return self.last_input + self.menu_s
        if playing:
            return self.last_input + self.off_playing_s
        start = max(self.last_input, paused_since if paused_since is not None else self.last_input)
        return start + self.off_paused_s

    def update(self, now: float, playing: bool, paused_since: float | None, in_menu: bool = False) -> bool:
        """Returns True when the screen just turned off."""
        if self.on and now >= self.deadline(playing, paused_since, in_menu):
            self.on = False
            return True
        return False
