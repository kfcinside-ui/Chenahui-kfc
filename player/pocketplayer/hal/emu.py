"""PC emulator: luma.emulator pygame window, keyboard instead of buttons and knob.

Keys:
  Left / Right      back / next          Space   play/pause
  Enter or M        menu                 Up/Down or mouse wheel  knob 1 click
  PageUp/PageDown   knob 6 clicks        [ / ]   battery -5 / +5 %
  C                 charger on/off       L       LBO pin low/high
  K                 magnet lost/found    Esc     quit
"""

from __future__ import annotations

import os

from ..events import Btn
from .base import Display, Hal
from .headless import FakeAngle, FakeButtons, FakeGauge, FakeLbo, FakeSystem

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

BRIGHTNESS = (90, 170, 255)


class EmuDisplay(Display):
    def __init__(self, scale: int = 4):
        from luma.emulator.device import pygame as pg_device

        self.dev = pg_device(width=128, height=128, mode="RGB", transform="identity",
                             scale=scale, frame_rate=60)
        self.dev._pygame.display.set_caption("Pocket player — emulator")
        self._level = 255
        self._awake = True

    def show(self, image) -> None:
        if self._awake:
            self.dev.display(image)
        else:
            self.dev._last_image = image

    def sleep(self) -> None:
        self._awake = False
        self.dev.contrast(0)

    def wake(self) -> None:
        self._awake = True
        self.dev.contrast(self._level)

    def set_brightness(self, level: int) -> None:
        self._level = BRIGHTNESS[max(0, min(2, level))]
        if self._awake:
            self.dev.contrast(self._level)


def make_emu(cfg, scale: int = 4) -> Hal:
    import pygame

    display = EmuDisplay(scale)
    buttons = FakeButtons()
    knob = FakeAngle(cfg.knob.clicks_per_rev)
    gauge = FakeGauge()
    lbo = FakeLbo()
    system = FakeSystem()

    keymap = {
        pygame.K_LEFT: Btn.BACK, pygame.K_RIGHT: Btn.NEXT, pygame.K_SPACE: Btn.PLAY,
        pygame.K_RETURN: Btn.MENU, pygame.K_m: Btn.MENU,
    }
    knob_keys = {pygame.K_UP: 1, pygame.K_DOWN: -1, pygame.K_PAGEUP: 6, pygame.K_PAGEDOWN: -6}
    down: set = set()
    pygame.key.set_repeat(300, 45)   # held Up/Down keeps turning the knob

    def poll() -> None:
        if not pygame.display.get_init() or pygame.display.get_surface() is None:
            return
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                raise SystemExit(0)
            if ev.type == pygame.MOUSEWHEEL:
                knob.turn(ev.y)
            elif ev.type in (pygame.KEYDOWN, pygame.KEYUP):
                pressed = ev.type == pygame.KEYDOWN
                if ev.key in keymap:
                    b = keymap[ev.key]
                    if pressed and b in down:
                        continue           # ignore auto-repeat for buttons
                    (down.add if pressed else down.discard)(b)
                    buttons.set(b, pressed)
                elif not pressed:
                    continue
                elif ev.key == pygame.K_ESCAPE:
                    raise SystemExit(0)
                elif ev.key in knob_keys:
                    knob.turn(knob_keys[ev.key])
                elif ev.key == pygame.K_LEFTBRACKET:
                    gauge.set(soc=gauge.reading.soc - 5)
                elif ev.key == pygame.K_RIGHTBRACKET:
                    gauge.set(soc=gauge.reading.soc + 5)
                elif ev.key == pygame.K_c:
                    gauge.set(crate=-gauge.reading.crate if gauge.reading.crate else 8.0)
                elif ev.key == pygame.K_l:
                    lbo.low = not lbo.low
                elif ev.key == pygame.K_k:
                    knob.ok = not knob.ok

    return Hal(kind="emu", display=display, buttons=buttons, knob=knob, gauge=gauge,
               lbo=lbo, system=system, poll=poll, frame_interval=1 / 60)
