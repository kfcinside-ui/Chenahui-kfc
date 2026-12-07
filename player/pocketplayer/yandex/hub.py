"""Yandex on the main loop: resolving queue items, prefetch, the wave, likes, pins.

The service thread does the network; this side only reads the store, asks the
service for things and reacts to its events. Everything here runs on the main
loop thread.
"""

from __future__ import annotations

import logging
import random
import shutil
import time

from ..events import DownloadReady, NetState, WaveTracks, YandexData, YandexError
from ..playback.controller import PENDING
from .cache import Cache
from .model import YTrack
from .service import YandexService, cover_path, iso_now
from .store import Store

log = logging.getLogger(__name__)

NEED_TOKEN = ("Нужен токен", "добавь в player.toml", "в папке /data/config")
BAD_TOKEN = ("Токен не подходит", "проверь player.toml", "в папке /data/config")
YA_LIKED = ("Лайк", "в «Мне нравится»")
YA_UNLIKED = ("Убрано", "из «Мне нравится»")
NO_NET = ("Нет сети", "играю скачанное")
AHEAD_MIN = 2           # fewer cached tracks than this ahead starts a burst


class Wave:
    """«Моя волна»: a linear queue that grows by batches, with listening feedback."""

    def __init__(self, hub: "YandexHub"):
        self.hub = hub
        self.active = False
        self.session: str | None = None
        self.batch = ""
        self.fallback = False          # playing downloaded tracks while there is no network
        self.asked = False
        self.extra: set[str] = set()   # refs added by the fallback: no feedback for them
        self._last: tuple[str, float | None] | None = None
        self._pos = 0.0
        self._dur: float | None = None         # what the decoder says, else the catalogue

    # -- state ------------------------------------------------------------------------

    def snapshot(self) -> dict:
        return {"active": self.active, "session": self.session, "batch": self.batch, "fallback": self.fallback}

    def restore(self, d: dict) -> None:
        q = self.hub.app.player.queue
        self.active = bool(d.get("active")) and q.linear
        self.session = d.get("session") or None
        self.batch = d.get("batch") or ""
        self.fallback = bool(d.get("fallback")) and self.active

    def stop(self) -> None:
        self.active = self.fallback = self.asked = False
        self._last = None

    # -- actions ----------------------------------------------------------------------

    def start(self, now: float):
        h = self.hub
        if not h.enabled:
            return BAD_TOKEN if h.service.disabled == "token" else NEED_TOKEN
        self.active, self.session, self.batch, self.fallback = True, None, "", False
        self.extra.clear()
        self._last = None
        if h.service.offline():
            self._fall_back(now, first=True)
            return None
        self.request()
        return ("Моя волна", "подключаюсь")

    def request(self) -> None:
        q = self.hub.app.player.queue
        recent = [i.ref for i in q.items[-20:]] if q.linear else []
        self.asked = True
        self.hub.service.want_wave(self.session, recent)

    def on_tracks(self, ev: WaveTracks, now: float) -> None:
        self.asked = False
        if not self.active:
            return
        p = self.hub.app.player
        if not ev.ok or not ev.tracks:
            playing_wave = p.queue.linear and p.current is not None
            if not self.fallback and (not playing_wave or len(p.queue.upcoming()) < 1):
                self._fall_back(now, first=not playing_wave)
            return
        new_session = ev.session_id != self.session
        self.session, self.batch = ev.session_id, ev.batch_id
        if new_session:
            self.hub.feedback("radioStarted")         # before the first trackStarted
        items = [t.item() for t in ev.tracks]
        if not (p.queue.linear and p.current is not None):
            p.play_items(items, 0, linear=True)
        elif self.fallback:
            p.queue.drop_upcoming()
            p.queue.extend(items)
            p.refresh_next()
        else:
            p.queue.extend(items)
            p.refresh_next()
        self.fallback = False
        self.hub.prefetch()

    def back_online(self) -> None:
        if self.active and self.fallback and not self.asked:
            self.request()

    def _fall_back(self, now: float, first: bool) -> None:
        h = self.hub
        p = h.app.player
        have = {i.ref for i in p.queue.items} if p.queue.linear else set()
        pool = [t for t in h.store.cached_tracks() if t.id not in have and h.cache.has(t.id)]
        random.shuffle(pool)
        if not pool and first:
            self.active = False
            h.app.ui.toast("Нет сети", now, "скачанного из Яндекса пока нет", 3.0)
            return
        self.fallback = True
        self.extra.update(t.id for t in pool)
        items = [t.item() for t in pool]
        if first or not (p.queue.linear and p.current is not None):
            if items:
                p.play_items(items, 0, linear=True)
        else:
            p.queue.extend(items)
            p.refresh_next()
        h.app.ui.toast(NO_NET, now)

    # -- following playback -------------------------------------------------------------

    def track_changed(self) -> None:
        p = self.hub.app.player
        cur = p.current
        if self._last is not None and (cur is None or cur.ref != self._last[0]):
            ref, dur = self._last
            dur = self._dur or dur
            done = dur is not None and self._pos >= dur - 5
            if ref not in self.extra:
                self.hub.feedback("trackFinished" if done else "skip", ref, played=round(self._pos, 1))
        if cur is not None and cur.kind == "yandex":
            if self._last is None or self._last[0] != cur.ref:
                if cur.ref not in self.extra:
                    self.hub.feedback("trackStarted", cur.ref)
            if self._last is None or self._last[0] != cur.ref:
                self._dur = None
            self._last = (cur.ref, cur.duration)
            self._pos = p.position
        short = len(p.queue.upcoming()) < self.hub.cfg.yandex.prefetch
        if not self.asked and (self.fallback or short):
            self.request()             # in the fallback: try the wave again (the service paces it)

    def tick(self) -> None:
        p = self.hub.app.player
        if self._last is not None and p.current is not None and p.current.ref == self._last[0]:
            self._pos = max(self._pos, p.position)
            if not p.waiting and p.audio.duration:
                self._dur = p.audio.duration


class YandexHub:
    def __init__(self, app, client=None, disk=shutil.disk_usage, wall=time.time):
        self.app = app
        self.cfg = app.cfg
        self.wall = wall
        y = app.cfg.yandex
        self.service = YandexService(app.cfg, app.hal.system, app.post, clock=app.clock, client=client,
                                     wall=wall, disk=disk)
        self.store = Store(app.cfg.state_dir / "yandex.db")
        self.cache = Cache(self.store, app.cfg.cache_dir / "yandex", app.cfg.data_dir, y.cache_share,
                           y.min_free_gb, disk=disk, clock=wall)
        self.wave = Wave(self)

    @property
    def enabled(self) -> bool:
        return self.service.enabled

    def start(self) -> None:
        self.service.start()

    def stop(self) -> None:
        self.service.stop()

    # -- queue items ------------------------------------------------------------------

    def resolve(self, item):
        if self.cache.has(item.ref):
            self.cache.touch(item.ref)
            return str(self.cache.path(item.ref))
        if not self.enabled or self.service.offline():
            return None
        cur = self.app.player.current
        self.service.want_download(item.ref, urgent=cur is not None and cur.ref == item.ref)
        return PENDING

    def prefetch(self) -> None:
        """Keep the next few tracks coming; start a burst only when the cushion runs thin."""
        p = self.app.player
        cur = p.current
        ahead = [i for i in p.queue.upcoming() if i.kind == "yandex"][: self.cfg.yandex.prefetch]
        keep = {i.ref for i in ahead} | ({cur.ref} if cur is not None and cur.kind == "yandex" else set())
        self.service.protect = frozenset(keep)
        self.service.keep_downloads(keep)
        missing = [i for i in ahead if not self.cache.has(i.ref)]
        if missing and len(ahead) - len(missing) < AHEAD_MIN and not self.service.offline():
            for i in missing:
                self.service.want_download(i.ref)

    def play(self, tracks: list[YTrack], i: int) -> None:
        """The user picked a Yandex track: try the network now even after a failure."""
        self.service.kick()
        self.app.play([t.item() for t in tracks], i)

    def cover_for(self, item):
        album = item.album_key[2:] if item.album_key.startswith("y:") else ""
        path = cover_path(self.cfg.cache_dir / "covers", album) if album else None
        return path if path is not None and path.is_file() else None

    # -- likes, pins, feedback -----------------------------------------------------------

    def _full_id(self, ref: str) -> str:
        t = self.store.track(ref)
        return t.full_id if t is not None else ref

    def is_liked(self, ref: str) -> bool:
        return self.store.is_liked(ref)

    def toggle_like(self, ref: str):
        on = not self.store.is_liked(ref)
        self.store.set_liked(ref, on)
        self.store.outbox_add("like" if on else "unlike", {"track": self._full_id(ref)}, self.wall())
        self.service.pinned_changed()
        return YA_LIKED if on else YA_UNLIKED

    def toggle_pin(self, kind: int):
        pl = self.store.playlist(kind)
        if pl is None:
            return None
        on = not pl["pinned"]
        self.store.set_pinned(kind, on)
        if on and pl["fetched"] != pl["revision"]:
            self.service.want_playlist(kind)
        self.service.pinned_changed()
        return ("Держу офлайн", "скачаю на зарядке") if on else ("Больше не держу", "место освободится само")

    def feedback(self, event: str, ref: str | None = None, played: float | None = None) -> None:
        if not self.wave.session:
            return
        p = {"session": self.wave.session, "event": event, "batch": self.wave.batch, "ts": iso_now(self.wall())}
        if ref is not None:
            p["track"] = self._full_id(ref)
        if played is not None:
            p["played"] = played
        self.store.outbox_add("feedback", p, self.wall())

    # -- events from the service -----------------------------------------------------------

    def handle(self, ev, now: float) -> bool:
        a = self.app
        p = a.player
        if isinstance(ev, DownloadReady):
            cur = p.current
            mine = cur is not None and cur.ref == ev.track_id and p.waiting
            if ev.ok:
                if mine:
                    p.retry()
                else:
                    p.refresh_next()
                a.request_inks()
            elif mine:
                if self.service.offline() and not self.wave.active:
                    a.ui.toast("Нет сети", now, "этот трек не скачан")
                p.give_up()
            return True
        if isinstance(ev, WaveTracks):
            self.wave.on_tracks(ev, now)
            return True
        if isinstance(ev, NetState):
            if ev.online:
                self.wave.back_online()
                self.prefetch()
            return True
        if isinstance(ev, YandexData):
            a.ui.invalidate()
            return True
        if isinstance(ev, YandexError):
            if ev.kind == "token":
                self.wave.stop()
                a.ui.toast(BAD_TOKEN, now, seconds=4.0)
            return True
        return False

    def track_changed(self) -> None:
        if self.wave.active:
            self.wave.track_changed()
        self.prefetch()

    def finished(self, now: float) -> None:
        """The queue ran out: a wave never ends by itself."""
        if self.wave.active and not self.wave.asked:
            if self.service.offline():
                self.wave._fall_back(now, first=False)
            else:
                self.wave.request()

    # -- numbers for menus ---------------------------------------------------------------

    def likes_summary(self) -> tuple[int, int]:
        ids = self.store.like_ids()
        return len(ids), self.store.cached_count(ids)

    def playlist_summary(self, kind: int) -> tuple[int, int]:
        ids = self.store.playlist_ids(kind)
        return len(ids), self.store.cached_count(ids)

    def low_space(self) -> bool:
        return self.store.meta("low_space") == "1"

    def refresh_lists(self) -> None:
        """Opening «Яндекс»: refresh the lists if they're old (or never came)."""
        empty = not self.store.playlists() and not self.store.like_ids()
        self.service.want_meta(force=empty)
