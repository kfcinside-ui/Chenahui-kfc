"""The one thread that talks to Yandex, and decides when the Wi-Fi radio is on.

The main loop asks for things (``want_*``, thread-safe) and gets events back:
DownloadReady, WaveTracks, YandexData, NetState, YandexError. Work is done in
bursts; each burst starts by sending queued likes and wave feedback.

Order of work while online:
  1. the track that should be playing now
  2. likes and feedback (first thing in every burst)
  3. more tracks for the wave
  4. the next few tracks of the queue
  5. lists: likes, playlists, tracks of opened or pinned playlists
  6. pinned tracks (likes, pinned playlists), only while charging
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..events import DownloadReady, NetState, WaveTracks, YandexData, YandexError
from ..net.wifi import Burst
from .cache import Cache
from .client import NetError, RejectedError, TokenError, YandexClient
from .store import Store

log = logging.getLogger(__name__)

OUTBOX_EVERY_S = 900.0      # likes and feedback alone switch the radio on at most this often
META_MAX_AGE_S = 3600.0     # lists are refreshed when the Yandex menu opens and they're older
PINNED_CHECK_S = 60.0
URGENT, UPCOMING = 0, 1


def iso_now(wall: float) -> str:
    return datetime.fromtimestamp(wall, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def cover_path(covers_dir: Path, album_id: str) -> Path:
    return covers_dir / f"y{album_id}.jpg"


class YandexService:
    def __init__(self, cfg, system, post, clock=time.monotonic, client=None, wall=time.time,
                 disk=shutil.disk_usage):
        y = cfg.yandex
        self.cfg = cfg
        self.system = system
        self.post = post
        self.clock = clock
        self.wall = wall
        self.disk = disk
        self.client = client if client is not None else YandexClient(y.token, y.timeout_s, quality=y.quality)
        self.disabled = "" if (y.token or client is not None) else "no_token"
        self.burst = Burst(y.wifi_idle_off_s)
        self.db_path = cfg.state_dir / "yandex.db"
        self.covers_dir = cfg.cache_dir / "covers"
        self._lock = threading.Lock()
        self._downloads: dict[str, int] = {}
        self._wave: tuple[str | None, list[str]] | None = None
        self._meta = False
        self._playlists: set[int] = set()
        self.protect: frozenset = frozenset()
        self.charging = False
        self.hold = False
        self._fresh = False
        self._last_flush = -1e18
        self._pinned_todo: list[str] = []
        self._pinned_checked = -1e18
        self.meta_at = 0.0                  # wall time of the last list refresh
        self.store: Store | None = None
        self.cache: Cache | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()

    # -- asked by the main loop (any thread) ---------------------------------------------

    @property
    def enabled(self) -> bool:
        return not self.disabled

    def offline(self) -> bool:
        return self.burst.offline(self.clock())

    @property
    def radio(self) -> bool:
        return self.burst.radio

    def want_download(self, track_id: str, urgent: bool = False) -> None:
        if not self.enabled:
            return
        with self._lock:
            prio = URGENT if urgent else UPCOMING
            self._downloads[track_id] = min(prio, self._downloads.get(track_id, prio))
            if urgent:
                self.burst.kick()
        self._wake.set()

    def keep_downloads(self, wanted: set[str]) -> None:
        """Forget queued downloads that are no longer upcoming."""
        with self._lock:
            for k in [k for k in self._downloads if k not in wanted]:
                del self._downloads[k]

    def want_wave(self, session_id: str | None, queue: list[str]) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._wave = (session_id, list(queue))
        self._wake.set()

    def want_meta(self, force: bool = False) -> None:
        if not self.enabled:
            return
        if not force and self.wall() - self.meta_at < META_MAX_AGE_S:
            return
        with self._lock:
            self._meta = True
        self._wake.set()

    def want_playlist(self, kind: int) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._playlists.add(kind)
        self._wake.set()

    def set_charging(self, on: bool) -> None:
        if on != self.charging:
            self.charging = on
            self._pinned_checked = -1e18
            self._wake.set()

    def set_hold(self, on: bool) -> None:
        """Upload mode: keep the radio on regardless of work."""
        self.hold = on
        if not on:
            self.burst.release(self.clock())
        self._wake.set()

    def kick(self) -> None:
        self.burst.kick()
        self._wake.set()

    def pinned_changed(self) -> None:
        self._pinned_checked = -1e18
        self._wake.set()

    # -- thread --------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="yandex", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def open(self) -> None:
        if self.store is None:
            self.store = Store(self.db_path)
            y = self.cfg.yandex
            self.cache = Cache(self.store, self.cfg.cache_dir / "yandex", self.cfg.data_dir, y.cache_share,
                               y.min_free_gb, disk=self.disk, clock=self.wall)
            self.cache.clean_parts()
            self.covers_dir.mkdir(parents=True, exist_ok=True)
            self.meta_at = float(self.store.meta("meta_at", "0") or 0)

    def run(self) -> None:
        self.open()
        while not self._stop.is_set():
            try:
                busy = self.step(self.clock())
            except Exception:                       # never let this thread die
                log.exception("yandex step failed")
                busy = False
            if not busy:
                self._wake.wait(1.0)
                self._wake.clear()
        if self.burst.radio and not self.hold:
            self.system.wifi(False)

    # -- one step ------------------------------------------------------------------------

    def has_work(self, now: float) -> bool:
        if not self.enabled:
            return False
        with self._lock:
            if self._downloads or self._wave or self._meta or self._playlists:
                return True
        if self.store.outbox_count() and (self.burst.state == "online"       # radio's on anyway
                                          or now - self._last_flush >= OUTBOX_EVERY_S):
            return True
        return bool(self._pinned_work(now))

    def step(self, now: float) -> bool:
        """Do at most one piece of work. Returns True if it did something (call again soon)."""
        self.open()
        work = self.has_work(now)
        connected = self.burst.state in ("connecting", "online") and self.system.wifi_connected()
        action = self.burst.step(now, work, connected, hold=self.hold)
        if action == "on":
            self.system.wifi(True)
            return False
        if action == "online":
            self._fresh = True
            self.system.timesync()
            self.post(NetState(True))
            return True
        if action == "failed":
            self._went_offline()
            return False
        if action == "off":
            self.system.wifi(False)
            return False
        if self.burst.state != "online" or not work and not self._fresh:
            return False
        try:
            did = self._work(now)
        except TokenError as e:
            log.error("yandex token refused: %s", e)
            self._disable()
            return False
        except NetError as e:
            log.warning("yandex: %s", e)
            self.burst.broke(now)
            self._went_offline()
            return False
        if did:
            self.burst.worked(self.clock())
        return did

    def _work(self, now: float) -> bool:
        if not self.enabled:
            return False
        job = self._take(URGENT)
        if job:
            self._download(job, urgent=True)
            return True
        if self._fresh:
            self._fresh = False
            self._flush_outbox(now)
            return True
        with self._lock:
            wave, self._wave = self._wave, None
        if wave is not None:
            self._fetch_wave(*wave)
            return True
        job = self._take(UPCOMING)
        if job:
            self._download(job, urgent=False)
            return True
        with self._lock:
            meta, self._meta = self._meta, False
            kind = self._playlists.pop() if self._playlists else None
        if meta:
            self._fetch_meta()
            return True
        if kind is not None:
            self._fetch_playlist(kind)
            return True
        if self.store.outbox_count():
            self._flush_outbox(now)
            return True
        todo = self._pinned_work(now)
        if todo:
            self._sync_pinned(todo[0])
            return True
        return False

    def _take(self, prio: int) -> str | None:
        with self._lock:
            for k, p in sorted(self._downloads.items(), key=lambda kv: kv[1]):
                if p == prio:
                    del self._downloads[k]
                    return k
        return None

    def _went_offline(self) -> None:
        with self._lock:
            downloads = list(self._downloads)
            wave = self._wave
            self._downloads.clear()
            self._wave = None
            self._meta = False
            self._playlists.clear()
        if not self.hold:
            self.system.wifi(False)
        self.post(NetState(False))
        for k in downloads:
            self.post(DownloadReady(k, False))
        if wave is not None:
            self.post(WaveTracks(ok=False))

    def _disable(self) -> None:
        self.disabled = "token"
        with self._lock:
            downloads = list(self._downloads)
            wave = self._wave
            self._downloads.clear()
            self._wave = None
            self._meta = False
            self._playlists.clear()
        self.post(YandexError("token"))
        for k in downloads:
            self.post(DownloadReady(k, False))
        if wave is not None:
            self.post(WaveTracks(ok=False))
        if not self.hold:
            self.burst.state = "off"
            self.system.wifi(False)

    # -- jobs ------------------------------------------------------------------------------

    def _download(self, track_id: str, urgent: bool) -> None:
        cache = self.cache
        if cache.has(track_id):
            self.post(DownloadReady(track_id, True))
            return
        if not cache.room_to_play(set(self.protect)):
            log.error("no room on /data for %s", track_id)
            self.post(DownloadReady(track_id, False))
            return
        try:
            self._fetch_file(track_id)
        except RejectedError as e:
            log.warning("track %s: %s", track_id, e)
            self.post(DownloadReady(track_id, False))
            return
        except (NetError, TokenError):
            self.post(DownloadReady(track_id, False))     # nobody keeps waiting for it
            raise
        cache.evict(set(self.protect) | {track_id})
        self.post(DownloadReady(track_id, True))

    def _fetch_file(self, track_id: str) -> None:
        cache = self.cache
        part = cache.part(track_id)
        try:
            self.client.download(track_id, part, should_stop=self._stop.is_set)
            cache.commit(track_id)
        finally:
            if part.exists():
                part.unlink()
        t = self.store.track(track_id)
        if t is not None and t.album_id and t.cover_uri:
            dest = cover_path(self.covers_dir, t.album_id)
            if not dest.exists():
                tmp = dest.with_suffix(".part")
                try:
                    self.client.cover(t.cover_uri, tmp)
                    tmp.replace(dest)
                except (NetError, RejectedError) as e:
                    log.info("cover for %s: %s", t.album_id, e)
                finally:
                    if tmp.exists():
                        tmp.unlink()

    def _fetch_wave(self, session_id: str | None, queue: list[str]) -> None:
        try:
            batch = self.client.wave(session_id, queue)
        except RejectedError as e:
            log.warning("wave: %s", e)
            self.post(WaveTracks(ok=False))
            return
        except (NetError, TokenError):
            self.post(WaveTracks(ok=False))
            raise
        tracks = [t for t in batch.tracks if t.available]
        self.store.put_tracks(tracks)
        self.post(WaveTracks(batch.session_id, batch.batch_id, tuple(tracks)))

    def _fetch_meta(self) -> None:
        likes = self.client.like_ids()
        ids = [i for i, _ in likes]
        missing = self.store.missing_tracks(ids)
        if missing:
            self.store.put_tracks(self.client.tracks(missing))
        self.store.set_likes(ids)
        self.store.set_playlists(self.client.playlists())
        for kind in self.store.stale_playlists(only_pinned=True):
            self._fetch_playlist(kind, notify=False)
        self.meta_at = self.wall()
        self.store.set_meta("meta_at", self.meta_at)
        self._pinned_checked = -1e18
        self.post(YandexData("meta"))

    def _fetch_playlist(self, kind: int, notify: bool = True) -> None:
        try:
            revision, tracks, ids = self.client.playlist_tracks(kind)
        except RejectedError as e:
            log.warning("playlist %s: %s", kind, e)
            return
        self.store.put_tracks(tracks)
        missing = self.store.missing_tracks(ids)
        if missing:
            self.store.put_tracks(self.client.tracks(missing))
        self.store.set_playlist_tracks(kind, revision, ids)
        self._pinned_checked = -1e18
        if notify:
            self.post(YandexData("playlist"))

    def _flush_outbox(self, now: float) -> None:
        self._last_flush = now
        while True:
            batch = self.store.outbox(50)
            if not batch:
                return
            done = []
            try:
                for oid, kind, p in batch:
                    try:
                        if kind == "like":
                            self.client.like(p["track"], True)
                        elif kind == "unlike":
                            self.client.like(p["track"], False)
                        elif kind == "feedback":
                            self.client.feedback(p)
                    except RejectedError as e:      # stale session, unknown track: drop it
                        log.info("outbox %s dropped: %s", kind, e)
                    done.append(oid)
            finally:
                self.store.outbox_done(done)

    def _pinned_work(self, now: float) -> list[str]:
        if not self.charging or not self.enabled:
            return []
        if now - self._pinned_checked >= PINNED_CHECK_S:
            self._pinned_checked = now
            todo = [i for i in self.store.pinned_ids() if not self.store.is_cached(i)]
            if todo and not self.cache.room_for_pinned():
                if self.store.meta("low_space") != "1":
                    log.warning("pinned sync stopped: /data is nearly full (%d left)", len(todo))
                    self.store.set_meta("low_space", 1)
                    self.post(YandexData("pinned"))
                todo = []
            elif not todo and self.store.meta("low_space") == "1":
                self.store.set_meta("low_space", 0)
                self.post(YandexData("pinned"))
            self._pinned_todo = todo
        return self._pinned_todo

    def _sync_pinned(self, track_id: str) -> None:
        self._pinned_todo = self._pinned_todo[1:]
        if self.cache.has(track_id):
            return
        if not self.cache.room_for_pinned():
            self._pinned_checked = -1e18          # recheck: sets «Мало места»
            return
        try:
            self._fetch_file(track_id)
        except RejectedError as e:
            log.info("pinned %s: %s", track_id, e)
            return
        if not self._pinned_todo:
            self._pinned_checked = -1e18
            self.post(YandexData("pinned"))
