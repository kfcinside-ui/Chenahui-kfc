"""Main loop: one queue, one thread doing all state changes and drawing.

Stage 1 only wires input and a diagnostic screen; later stages plug the
player controller and real screens into ``handle`` / ``render``.
"""

from __future__ import annotations

import logging
import queue
import time

from PIL import Image, ImageDraw, ImageFont

from . import sdnotify
from .events import BatteryUpdate, KnobStatus, KnobTurn, Quit, RawButton
from .input.buttons import ButtonMachine
from .input.poller import KnobPoller

log = logging.getLogger(__name__)


class App:
    def __init__(self, cfg, hal, clock=time.monotonic):
        self.cfg = cfg
        self.hal = hal
        self.clock = clock
        self.q: queue.Queue = queue.Queue()
        self.buttons = ButtonMachine(cfg.buttons)
        self.knob = KnobPoller(hal.knob, cfg.knob, self.post, clock)
        self.running = False
        self.dirty = True
        self._last_render = 0.0
        self._wd_interval = sdnotify.watchdog_interval()
        self._next_wd = 0.0
        self._next_battery = 0.0
        # diagnostic state (stage 1)
        self.log_lines: list[str] = []
        self.knob_total = 0
        self.battery = None
        self.magnet = True

    # -- plumbing -----------------------------------------------------------

    def post(self, event) -> None:
        self.q.put(event)

    def _on_raw_button(self, button, pressed) -> None:
        self.post(RawButton(button, pressed, self.clock()))

    def start(self) -> None:
        self.running = True
        self.hal.buttons.start(self._on_raw_button)
        self.knob.start()
        sdnotify.notify("READY=1")

    def stop(self) -> None:
        self.running = False
        self.knob.stop()

    def step(self, max_wait: float) -> None:
        """Process whatever is queued (waiting at most max_wait), then timers and drawing."""
        self.hal.poll()
        try:
            events = [self.q.get(timeout=max_wait)]
        except queue.Empty:
            events = []
        while True:
            try:
                events.append(self.q.get_nowait())
            except queue.Empty:
                break
        now = self.clock()
        for ev in events:
            if isinstance(ev, RawButton):
                for g in self.buttons.on_raw(ev.button, ev.pressed, ev.t):
                    self.handle(g, now)
            else:
                self.handle(ev, now)
        for g in self.buttons.tick(now):
            self.handle(g, now)
        self.timers(now)
        self._maybe_render(now)

    def wait_time(self) -> float:
        if self.hal.frame_interval:
            return self.hal.frame_interval
        return 0.01 if self.buttons.busy() else 0.25

    def run(self) -> None:
        self.start()
        try:
            while self.running:
                self.step(self.wait_time())
        finally:
            self.stop()

    def timers(self, now: float) -> None:
        if self._wd_interval and now >= self._next_wd:
            sdnotify.notify("WATCHDOG=1")
            self._next_wd = now + self._wd_interval
        if now >= self._next_battery:
            self._next_battery = now + (2.0 if self.hal.kind != "pi" else self.cfg.battery.poll_s)
            self.post(BatteryUpdate(self.hal.gauge.read(), now))

    def _maybe_render(self, now: float) -> None:
        if not self.dirty or now - self._last_render < 1 / self.cfg.display.max_fps:
            return
        self.dirty = False
        self._last_render = now
        self.hal.display.show(self.render(now))

    # -- stage 1 behaviour: diagnostics ------------------------------------

    def handle(self, ev, now: float) -> None:
        if isinstance(ev, Quit):
            self.running = False
            return
        if isinstance(ev, BatteryUpdate):
            if ev.reading != self.battery:
                self.battery = ev.reading
                self.dirty = True
            return
        if isinstance(ev, KnobTurn):
            self.knob_total += ev.clicks
        elif isinstance(ev, KnobStatus):
            self.magnet = ev.ok
        self.log_lines = (self.log_lines + [_short(ev)])[-6:]
        self.dirty = True

    def render(self, now: float) -> Image.Image:
        img = Image.new("RGB", (128, 128), (8, 8, 10))
        d = ImageDraw.Draw(img)
        font = ImageFont.load_default()
        d.text((4, 3), "DIAG / stage 1", fill=(255, 176, 0), font=font)
        b = self.battery
        d.text((4, 16), f"bat {b.soc:5.1f}% {b.crate:+.1f}%/h" if b else "bat --", fill=(200, 200, 200), font=font)
        d.text((4, 28), f"knob {self.knob_total:+d}" + ("" if self.magnet else "  NO MAGNET"),
               fill=(200, 200, 200), font=font)
        d.text((4, 40), f"lbo {'LOW' if self.hal.lbo.is_low() else 'ok'}", fill=(200, 200, 200), font=font)
        for i, line in enumerate(self.log_lines):
            d.text((4, 56 + i * 11), line, fill=(120, 200, 255), font=font)
        return img


def _short(ev) -> str:
    name = type(ev).__name__
    btn = getattr(ev, "button", None)
    if btn is not None:
        return f"{name} {btn.value}"
    if hasattr(ev, "clicks"):
        return f"{name} {ev.clicks:+d}"
    return name
