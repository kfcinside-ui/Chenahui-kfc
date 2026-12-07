"""Background jobs for the library: rescans and cover colours.

Each job runs in its own thread with its own SQLite connection (or none) and
reports back through the app queue; the main loop owns all state.
"""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

from ..events import InksReady, ScanDone
from . import db
from .covers import inks_for_track
from .scanner import scan

log = logging.getLogger(__name__)


class ScanWorker:
    def __init__(self, db_path: Path, music_dir: Path, post):
        self.db_path = db_path
        self.music_dir = music_dir
        self.post = post
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, manual: bool = False) -> bool:
        if self.running:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(manual,), name="scan", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, manual: bool) -> None:
        try:
            con = db.connect(self.db_path)
            try:
                r = scan(con, self.music_dir, should_stop=self._stop.is_set)
            finally:
                con.close()
            self.post(ScanDone(r.added, r.updated, r.removed, r.total, manual=manual))
        except Exception as e:      # a broken file must never take the player down
            log.exception("scan failed")
            self.post(ScanDone(error=str(e) or type(e).__name__, manual=manual))


class CoverWorker(threading.Thread):
    """Turns album covers into two inks, one job at a time, newest first."""

    def __init__(self, post, finder=inks_for_track):
        super().__init__(name="covers", daemon=True)
        self.post = post
        self.finder = finder
        self.q: queue.LifoQueue = queue.LifoQueue()
        self._asked: set[str] = set()

    def request(self, album_key: str, track_path: Path) -> None:
        if album_key in self._asked:
            return
        self._asked.add(album_key)
        self.q.put((album_key, track_path))

    def run(self) -> None:
        while True:
            job = self.q.get()
            if job is None:
                return
            self.process(*job)

    def process(self, album_key: str, track_path: Path) -> None:
        try:
            inks = self.finder(track_path)
        except Exception as e:
            log.warning("cover colours for %s: %s", track_path, e)
            inks = None
        self.post(InksReady(album_key, tuple(inks) if inks else None))

    def stop(self) -> None:
        self.q.put(None)
