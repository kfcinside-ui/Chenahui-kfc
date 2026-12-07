"""Button gestures from raw edges: debounce, short press, holds, repeats, combo.

Pure logic with an injected clock: call ``on_raw`` for every edge the HAL
reports and ``tick`` regularly; both return the gestures that happened.
A state is accepted only after it has been stable for ``debounce_ms``.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import ButtonsCfg
from ..events import Btn, ComboLock, HoldEnd, HoldRepeat, HoldStart, LongHold, Press

PAIR = (Btn.BACK, Btn.NEXT)


@dataclass
class _State:
    raw: bool = False
    raw_t: float = 0.0
    down: bool = False
    down_t: float = 0.0
    held: bool = False
    consumed: bool = False
    repeats: int = 0
    next_repeat: float = 0.0


class ButtonMachine:
    def __init__(self, cfg: ButtonsCfg | None = None):
        self.cfg = cfg or ButtonsCfg()
        self._s = {b: _State() for b in Btn}
        self._combo_t: float | None = None
        self._combo_fired = False

    # -- public -------------------------------------------------------------

    def on_raw(self, button: Btn, pressed: bool, t: float) -> list:
        s = self._s[button]
        if s.raw != pressed:
            s.raw = pressed
            s.raw_t = t
        return self.tick(t)

    def tick(self, t: float) -> list:
        out: list = []
        deb = self.cfg.debounce_ms / 1000.0
        for b, s in self._s.items():
            if s.raw != s.down and t - s.raw_t >= deb:
                if s.raw:
                    self._on_down(b, s.raw_t, out)
                else:
                    self._on_up(b, out)
        self._timers(t, out)
        return out

    def busy(self) -> bool:
        """True while something needs frequent ticks (debounce or a hold)."""
        return any(s.raw != s.down or s.down for s in self._s.values())

    def is_down(self, button: Btn) -> bool:
        return self._s[button].down

    def is_raw(self, button: Btn) -> bool:
        """The last edge seen, before debounce."""
        return self._s[button].raw

    def held_for(self, button: Btn, t: float) -> float:
        """Seconds the button has been down (0 when up or used up by a combo)."""
        s = self._s[button]
        return t - s.down_t if s.down and not s.consumed else 0.0

    def hold_progress(self, button: Btn, t: float) -> float:
        """0..1 progress of the menu shutdown hold (for the on-screen ring)."""
        s = self._s[button]
        if not s.down or s.consumed:
            return 0.0
        return max(0.0, min(1.0, (t - s.down_t) / self.cfg.menu_hold_s))

    # -- internals ----------------------------------------------------------

    def _on_down(self, b: Btn, t: float, out: list) -> None:
        s = self._s[b]
        s.down, s.down_t = True, t
        s.held, s.consumed, s.repeats = False, False, 0
        if b in PAIR:
            other = self._s[PAIR[1] if b == PAIR[0] else PAIR[0]]
            if other.down:
                if other.held and not other.consumed:
                    out.append(HoldEnd(PAIR[1] if b == PAIR[0] else PAIR[0]))
                other.consumed = True
                s.consumed = True
                self._combo_t = t
                self._combo_fired = False

    def _on_up(self, b: Btn, out: list) -> None:
        s = self._s[b]
        s.down = False
        if b in PAIR and self._combo_t is not None:
            self._combo_t = None   # releasing either button ends the combo
            return
        if s.consumed:
            return
        out.append(HoldEnd(b) if s.held else Press(b))

    def _timers(self, t: float, out: list) -> None:
        c = self.cfg
        if self._combo_t is not None and not self._combo_fired \
                and t - self._combo_t >= c.lock_combo_s:
            self._combo_fired = True
            out.append(ComboLock())

        for b, s in self._s.items():
            if not s.down or s.consumed:
                continue
            age = t - s.down_t
            if b == Btn.MENU:
                if not s.held and age >= c.menu_arm_s:
                    s.held = True
                    out.append(HoldStart(b))
                if s.held and age >= c.menu_hold_s:
                    s.consumed = True
                    out.append(LongHold(b))
            elif b == Btn.PLAY:
                if not s.held and age >= c.like_hold_s:
                    s.held = True
                    out.append(HoldStart(b))
            else:  # BACK / NEXT: seek with auto-repeat
                if not s.held and age >= c.seek_hold_s:
                    s.held = True
                    s.next_repeat = s.down_t + c.seek_hold_s + c.seek_repeat_s
                    out.append(HoldStart(b))
                while s.held and t >= s.next_repeat:
                    s.repeats += 1
                    s.next_repeat += c.seek_repeat_s
                    out.append(HoldRepeat(b, s.repeats))
