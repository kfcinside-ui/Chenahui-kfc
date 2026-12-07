"""Playback controller: queue + audio backend + volume, sleep timer, EQ, resume.

All methods run on the main loop thread. Audio events come in through
``on_audio_event``.
"""

from __future__ import annotations

import logging
from typing import Callable

from ..events import AudioEnded, AudioError, AudioStarted
from .queue import Item, Queue

log = logging.getLogger(__name__)

SLEEP_FADE_S = 30.0
RESTART_THRESHOLD_S = 3.0
CUE = ((0.25, 0.3), (0.25, 1.0), (0.25, 0.3))   # (seconds, level): two short dips


class Player:
    def __init__(self, cfg, audio, resolve: Callable[[Item], str | None], clock,
                 volume_step: int = 2, on_change: Callable[[str], None] | None = None):
        self.cfg = cfg                      # AudioCfg
        self.audio = audio
        self.resolve = resolve
        self.clock = clock
        self.volume_step = volume_step
        self.on_change = on_change or (lambda what: None)
        self.queue = Queue()
        self.volume = 40.0
        self.paused = True
        self.paused_since: float | None = clock()
        self.position = 0.0
        self.eq = "flat"
        self.sleep_until: float | None = None
        self.suspended = False              # output released after a long pause
        self.finished = False               # reached the end of the queue
        self.errors_in_row = 0
        self._loading: str | None = None
        self._next_path: str | None = None
        self._fade = 1.0                    # sleep timer fade
        self.gain = 1.0                     # set by the app (fade before power off)
        self._cue_start: float | None = None
        self._sent: float | None = None

    # -- state ------------------------------------------------------------------

    @property
    def current(self) -> Item | None:
        return self.queue.current()

    @property
    def playing(self) -> bool:
        return not self.paused and self.current is not None

    @property
    def duration(self) -> float | None:
        d = self.audio.duration
        if d:
            return d
        cur = self.current
        return cur.duration if cur else None

    def snapshot(self) -> dict:
        return {"queue": self.queue.to_dict(), "position": round(self.position, 1),
                "volume": self.volume, "eq": self.eq}

    def restore(self, data: dict, max_boot_volume: float) -> None:
        self.queue = Queue.from_dict(data.get("queue") or {})
        self.position = float(data.get("position") or 0.0)
        self.set_volume(min(float(data.get("volume", self.volume)), max_boot_volume))
        self.set_eq(data.get("eq", "flat"))

    # -- loading -------------------------------------------------------------------

    def _set_paused(self, paused: bool) -> None:
        if paused and not self.paused:
            self.paused_since = self.clock()
        if not paused:
            self.paused_since = None
        self.paused = paused

    def _load_current(self, start: float = 0.0, paused: bool = False) -> bool:
        tried = 0
        while self.current is not None and tried < len(self.queue):
            item = self.current
            path = self.resolve(item)
            if path:
                self.finished = False
                self.suspended = False
                self._loading = path
                self.position = start
                self.audio.load(path, start=start, paused=paused, duration=item.duration)
                self._set_paused(paused)
                self._preload_next()
                self.on_change("track")
                return True
            log.warning("missing file for %s", item.ref)
            tried += 1
            start = 0.0
            if self.queue.advance(auto=False) is None:
                break
        self.audio.stop()
        self._set_paused(True)
        self.finished = True
        self.on_change("track")
        return False

    def _preload_next(self) -> None:
        nxt = self.queue.peek_next()
        path = self.resolve(nxt) if nxt else None
        self._next_path = path
        self.audio.set_next(path, nxt.duration if nxt else None)

    def play_items(self, items: list[Item], start: int = 0) -> None:
        self.queue.replace(items, start)
        self._load_current(0.0, paused=False)

    def resume(self, autoplay: bool = True) -> None:
        """After boot: continue the saved queue at the saved position."""
        if self.current is not None:
            self._load_current(self.position, paused=not autoplay)

    # -- transport -----------------------------------------------------------------

    def toggle_pause(self) -> None:
        if self.current is None:
            return
        if self.finished:
            self.queue.pos = 0
            self._load_current(0.0, paused=False)
        elif self.suspended:
            self._load_current(self.position, paused=False)
        else:
            self.audio.pause(not self.paused)
            self._set_paused(not self.paused)
            self.on_change("pause")

    def next(self) -> None:
        if self.queue.advance(auto=False) is not None:
            self._load_current(0.0, paused=self.paused and not self.finished)

    def prev(self) -> None:
        if self.current is None:
            return
        if self.position > RESTART_THRESHOLD_S:
            self.seek_to(0.0)
            return
        self.queue.back()
        self._load_current(0.0, paused=self.paused and not self.finished)

    def seek_by(self, delta: float) -> None:
        dur = self.duration or 0
        self.seek_to(max(0.0, min(self.position + delta, max(0.0, dur - 1))))

    def seek_to(self, pos: float) -> None:
        if self.current is None:
            return
        if self.suspended or self.finished:
            self.position = pos
            return
        self.position = pos
        self.audio.seek(pos)
        self.on_change("position")

    # -- volume, eq, sleep ---------------------------------------------------------

    def set_volume(self, v: float) -> None:
        self.volume = max(0.0, min(100.0, round(v)))
        self._apply_volume(self.clock())

    def _cue_level(self, now: float) -> float:
        if self._cue_start is None:
            return 1.0
        t = now - self._cue_start
        for seconds, level in CUE:
            if t < seconds:
                return level
            t -= seconds
        self._cue_start = None
        return 1.0

    def _apply_volume(self, now: float) -> None:
        """mpv volume = user volume x sleep fade x app gain x warning cue."""
        out = self.volume * self._fade * self.gain * self._cue_level(now)
        if self._sent is None or abs(out - self._sent) > 0.01:
            self._sent = out
            self.audio.set_volume(out)

    def cue(self, now: float) -> bool:
        """Dip the music twice so a warning is heard. Only while playing."""
        if not self.playing:
            return False
        self._cue_start = now
        self._apply_volume(now)
        return True

    @property
    def cue_active(self) -> bool:
        return self._cue_start is not None

    def set_gain(self, k: float) -> None:
        self.gain = max(0.0, min(1.0, k))
        self._apply_volume(self.clock())

    def change_volume(self, clicks: int) -> None:
        self.set_volume(self.volume + clicks * self.volume_step)

    def set_eq(self, name: str) -> None:
        self.eq = name
        self.audio.set_eq(name)

    def set_sleep(self, minutes: int | None) -> None:
        self.sleep_until = self.clock() + minutes * 60 if minutes else None
        self._fade = 1.0
        self._apply_volume(self.clock())

    def sleep_left(self, now: float) -> float | None:
        return None if self.sleep_until is None else max(0.0, self.sleep_until - now)

    # -- events & time -------------------------------------------------------------

    def on_audio_event(self, ev) -> None:
        if isinstance(ev, AudioStarted):
            if ev.path == self._loading:
                self._loading = None
                return
            if self._next_path is not None and ev.path == self._next_path:
                self._loading = None
                self.queue.advance(auto=True)
                self.position = 0.0
                self.errors_in_row = 0
                self._preload_next()
                self.on_change("track")
        elif isinstance(ev, AudioEnded):
            if ev.reason == "eof" and self._next_path is None and self._loading is None:
                self._set_paused(True)
                self.finished = True
                self.position = 0.0
                self.on_change("finished")
            elif ev.reason == "error":
                self.errors_in_row += 1
                if self._next_path is None:
                    self._set_paused(True)
                    self.finished = True
                    self.on_change("finished")
        elif isinstance(ev, AudioError):
            self.on_change("error")

    def tick(self, now: float) -> None:
        self.audio.tick(now)
        if not self.paused and not self.suspended:
            pos = self.audio.position
            if pos is not None:
                self.position = pos
        if self.sleep_until is not None and not self.paused:
            left = self.sleep_until - now
            if left <= 0:
                self.sleep_until = None
                self.audio.pause(True)
                self._set_paused(True)
                self._fade = 1.0
                self.on_change("sleep")
            elif left < SLEEP_FADE_S:
                self._fade = left / SLEEP_FADE_S
        self._apply_volume(now)
        if (self.paused and not self.suspended and not self.finished and self.cfg.anti_click
                and self.paused_since is not None and self.current is not None
                and now - self.paused_since >= self.cfg.release_after_pause_s):
            self.audio.stop()          # let the DAC go after a long pause
            self.suspended = True
