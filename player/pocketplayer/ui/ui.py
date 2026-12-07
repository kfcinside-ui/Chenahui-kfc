"""Screen state machine: Now Playing, the menu stack and short overlays."""

from __future__ import annotations

from dataclasses import dataclass

from ..events import Btn, HoldRepeat, HoldStart, Press
from ..input.knob import Accelerator
from . import theme as T
from .menus import Menus, Node
from .screens import afisha as A

VOLUME_S = 1.5
TOAST_S = 1.8
LOCK_S = 2.0
LETTER_S = 0.6
LETTER_MIN_ITEMS = 40


@dataclass
class ListView:
    node: Node
    index: int = 0


@dataclass
class Overlay:
    kind: str           # volume | toast | lock | unlock | letter | hold | battery
    until: float
    title: str = ""
    sub: str = ""
    sub2: str = ""


class UI:
    def __init__(self, app):
        self.app = app
        self.menus = Menus(app)
        self.stack: list[ListView] = []
        self.saved: list[ListView] = []
        self.overlay: Overlay | None = None
        self.accel = Accelerator()

    # -- navigation -----------------------------------------------------------------

    @property
    def in_menu(self) -> bool:
        return bool(self.stack)

    def open_menu(self) -> None:
        self.stack = self.saved or [ListView(self.menus.root())]
        self._clamp(self.stack[-1])

    def close_menu(self) -> None:
        if self.stack:
            self.saved = self.stack
        self.stack = []

    def invalidate(self) -> None:
        """Library changed: rebuild lists, keep the user roughly where they were."""
        for view in self.stack + self.saved:
            view.node._cache = None
            self._clamp(view)

    def _clamp(self, view: ListView) -> None:
        n = len(view.node.entries())
        view.index = max(0, min(view.index, n - 1)) if n else 0

    # -- overlays ---------------------------------------------------------------------

    def toast(self, msg, now: float, sub: str = "", seconds: float = TOAST_S) -> None:
        """``msg`` is a title, or a (title, sub[, sub2]) tuple as menu actions return it."""
        sub2 = ""
        if isinstance(msg, tuple):
            msg, sub, sub2 = (msg + ("",))[:3]
        self.overlay = Overlay("toast", now + seconds, msg, sub, sub2)

    def show(self, kind: str, now: float, seconds: float) -> None:
        self.overlay = Overlay(kind, now + seconds)

    def expire(self, now: float) -> bool:
        if self.overlay and self.overlay.kind != "hold" and now >= self.overlay.until:
            self.overlay = None
            return True
        return False

    # -- input ----------------------------------------------------------------------------

    def knob(self, clicks: int, now: float, screen_on: bool) -> None:
        if not self.in_menu or not screen_on:
            self.app.player.change_volume(clicks)
            if screen_on:
                self.show("volume", now, VOLUME_S)
            return
        view = self.stack[-1]
        entries = view.node.entries()
        if not entries:
            return
        steps = self.accel.apply(clicks, now)
        view.index = max(0, min(len(entries) - 1, view.index - steps))   # clockwise = down the list
        if len(entries) >= LETTER_MIN_ITEMS and abs(steps) > abs(clicks):
            self.show("letter", now, LETTER_S)
        elif self.overlay and self.overlay.kind == "letter":
            self.overlay.until = min(self.overlay.until, now + 0.25)

    def gesture(self, g, now: float) -> None:
        if isinstance(g, (Press, HoldStart)) and self.overlay \
                and self.overlay.kind in ("toast", "volume", "letter", "lock", "unlock", "battery"):
            self.overlay = None
        if self.in_menu:
            self._menu_gesture(g, now)
        else:
            self._now_gesture(g, now)

    def _menu_gesture(self, g, now: float) -> None:
        view = self.stack[-1]
        entries = view.node.entries()
        entry = entries[view.index] if entries else None
        if isinstance(g, Press):
            if g.button in (Btn.NEXT, Btn.PLAY) and entry is not None:
                self._select(entry, now)
            elif g.button == Btn.BACK:
                if len(self.stack) > 1:
                    self.stack.pop()
                    self._clamp(self.stack[-1])
                else:
                    self.close_menu()
            elif g.button == Btn.MENU:
                self.close_menu()
        elif isinstance(g, HoldStart) and g.button == Btn.PLAY and entry is not None and entry.hold:
            msg = entry.hold()
            if msg:
                self.toast(msg, now)
            view.node._cache = None if not view.node.dynamic else view.node._cache
            self._clamp(view)

    def _select(self, entry, now: float) -> None:
        if entry.open is not None:
            self.stack.append(ListView(entry.open()))
        elif entry.act is not None:
            msg = entry.act()
            if msg:
                self.toast(msg, now)

    def _now_gesture(self, g, now: float) -> None:
        p = self.app.player
        if isinstance(g, Press):
            if g.button == Btn.PLAY:
                p.toggle_pause()
            elif g.button == Btn.NEXT:
                p.next()
            elif g.button == Btn.BACK:
                p.prev()
            elif g.button == Btn.MENU:
                self.open_menu()
        elif isinstance(g, HoldStart):
            if g.button == Btn.PLAY:
                msg = self.app.like_current()
                if msg:
                    self.toast(msg, now)
            elif g.button in (Btn.BACK, Btn.NEXT):
                self._seek(g.button, 0)
        elif isinstance(g, HoldRepeat) and g.button in (Btn.BACK, Btn.NEXT):
            self._seek(g.button, g.count)

    def _seek(self, button: Btn, count: int) -> None:
        step = self.app.cfg.buttons.seek_step_s * (3 if count >= 6 else 1)
        self.app.player.seek_by(step if button == Btn.NEXT else -step)

    # -- drawing --------------------------------------------------------------------------

    def render(self, now: float, status: A.Status):
        p = self.app.player
        inks = self.app.current_inks()
        o = self.overlay
        if o is not None:
            if o.kind == "volume":
                return A.volume(p.volume, inks)
            if o.kind == "toast":
                return A.message(o.title, o.sub, inks[0], o.sub2)
            if o.kind in ("lock", "unlock"):
                return A.lock_hint(inks, unlocking=o.kind == "unlock")
            if o.kind == "hold":
                return A.hold_progress(o.title, self.app.hold_progress(now), T.WARN)
            if o.kind == "battery":
                b = self.app.battery
                return A.battery_low(b.soc if b else 0, self.app.auto_off_left(now),
                                     self.app.auto_reason)
            if o.kind == "letter" and self.in_menu:
                view = self.stack[-1]
                entries = view.node.entries()
                if entries:
                    label = entries[view.index].label.lstrip("«\"'(")
                    return A.letter(label[:1] or "?", inks)
        if self.in_menu:
            view = self.stack[-1]
            rows = [A.Row(e.label, e.sub) for e in view.node.entries()]
            return A.list_screen(view.node.title, rows, view.index, inks, status)
        cur = p.current
        if cur is None:
            if self.app.library.count() == 0:
                return A.message("Пусто", "Положи музыку в /data/music", T.INK_PAIRS[0][0],
                                 "через «Режим загрузки» и выбери «Пересканировать»")
            return A.message("Тишина", "Нажми «меню» и выбери, что играть", inks[0])
        info = A.Now(cur.title, cur.artist, p.position, p.duration, p.paused, p.finished,
                     waiting="Загружаю…" if p.waiting else "")
        return A.now_playing(info, inks, status)
