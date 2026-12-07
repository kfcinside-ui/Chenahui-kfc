"""MP3 files of Yandex tracks on /data: LRU for what was just listened to,
pinned tracks (all likes, pinned playlists) kept for good.

Limits (approximate, from player.toml):
  * unpinned files together stay under ``cache_share`` of the /data size;
  * pinned downloads stop when less than ``min_free_gb`` would stay free;
  * a track that is about to play is fetched as long as ``HARD_FLOOR`` stays free.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

from .store import Store

log = logging.getLogger(__name__)

HARD_FLOOR = 200_000_000     # bytes; never fill /data past this, whatever plays next
TRACK_GUESS = 10_000_000     # a 320 kbit/s track is ~8-12 MB


class Cache:
    def __init__(self, store: Store, folder: Path, data_dir: Path, cache_share: float, min_free_gb: float,
                 disk=shutil.disk_usage, clock=time.time):
        self.store = store
        self.folder = folder
        self.data_dir = data_dir
        self.cache_share = cache_share
        self.min_free = int(min_free_gb * 1e9)
        self.disk = disk
        self.clock = clock
        folder.mkdir(parents=True, exist_ok=True)

    # -- files -----------------------------------------------------------------------

    def path(self, track_id: str) -> Path:
        return self.folder / f"{track_id}.mp3"

    def part(self, track_id: str) -> Path:
        return self.folder / f"{track_id}.mp3.part"

    def has(self, track_id: str) -> bool:
        if not self.store.is_cached(track_id):
            return False
        if self.path(track_id).is_file():
            return True
        self.store.cache_remove(track_id)          # the file went away (copied over, fsck...)
        return False

    def clean_parts(self) -> int:
        n = 0
        for p in self.folder.glob("*.part"):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n

    def commit(self, track_id: str) -> int:
        """A finished .part becomes the cached file."""
        os.replace(self.part(track_id), self.path(track_id))
        size = self.path(track_id).stat().st_size
        self.store.cache_add(track_id, size, self.clock())
        return size

    def touch(self, track_id: str) -> None:
        self.store.cache_touch(track_id, self.clock())

    def drop(self, track_id: str) -> None:
        try:
            self.path(track_id).unlink()
        except FileNotFoundError:
            pass
        self.store.cache_remove(track_id)

    # -- room --------------------------------------------------------------------------

    def free(self) -> int:
        return self.disk(self.data_dir).free

    def budget(self) -> int:
        return int(self.disk(self.data_dir).total * self.cache_share)

    def room_for_pinned(self) -> bool:
        return self.free() - TRACK_GUESS >= self.min_free

    def room_to_play(self, protect: set[str] = frozenset()) -> bool:
        if self.free() - TRACK_GUESS >= HARD_FLOOR:
            return True
        self.evict(protect, need=TRACK_GUESS)
        return self.free() - TRACK_GUESS >= HARD_FLOOR

    def evict(self, protect: set[str] = frozenset(), need: int = 0) -> list[str]:
        """Drop the oldest unpinned files until they fit the budget and /data keeps
        ``min_free`` (plus ``need``) free. Pinned and protected files stay."""
        pinned = set(self.store.pinned_ids())
        rows = [r for r in self.store.cache_rows() if r[0] not in pinned]
        unpinned = sum(size for _, size, _ in rows)
        free = self.free()
        budget = self.budget()
        dropped = []
        for track_id, size, _ in rows:
            if unpinned <= budget and free - need >= self.min_free:
                break
            if track_id in protect:
                continue
            self.drop(track_id)
            dropped.append(track_id)
            unpinned -= size
            free += size
        if dropped:
            log.info("cache: dropped %d tracks", len(dropped))
        return dropped
