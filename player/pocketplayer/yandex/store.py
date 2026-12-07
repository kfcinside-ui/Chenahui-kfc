"""Yandex metadata, cache index and the outbox in their own SQLite file.

Kept apart from library.db so a rescan never touches it. Each thread opens
its own Store (WAL lets the service write while the menus read).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .model import YPlaylist, YTrack

SCHEMA = """
CREATE TABLE IF NOT EXISTS y_tracks(
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    artist TEXT NOT NULL DEFAULT '',
    album TEXT NOT NULL DEFAULT '',
    album_id TEXT NOT NULL DEFAULT '',
    duration REAL,
    cover_uri TEXT NOT NULL DEFAULT '',
    available INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS y_likes(
    track_id TEXT PRIMARY KEY,
    pos REAL NOT NULL                   -- smaller is newer
);
CREATE TABLE IF NOT EXISTS y_playlists(
    kind INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    fetched INTEGER NOT NULL DEFAULT -1,  -- revision whose tracks we hold
    pinned INTEGER NOT NULL DEFAULT 0,
    pos INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS y_playlist_tracks(
    kind INTEGER NOT NULL,
    pos INTEGER NOT NULL,
    track_id TEXT NOT NULL,
    PRIMARY KEY(kind, pos)
);
CREATE TABLE IF NOT EXISTS y_cache(
    track_id TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    last_used REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS y_outbox(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                 -- like | unlike | feedback
    payload TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS y_meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_TRACK_COLS = "t.id, t.title, t.artist, t.album, t.album_id, t.duration, t.cover_uri, t.available"


def _track(row) -> YTrack:
    return YTrack(row[0], row[1], row[2], row[3], row[4], row[5], row[6], bool(row[7]))


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.con.executescript(SCHEMA)
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    # -- tracks ---------------------------------------------------------------------

    def put_tracks(self, tracks: list[YTrack]) -> None:
        with self.con:
            self.con.executemany(
                "INSERT OR REPLACE INTO y_tracks(id, title, artist, album, album_id, duration, cover_uri,"
                " available) VALUES(?,?,?,?,?,?,?,?)",
                [(t.id, t.title, t.artist, t.album, t.album_id, t.duration, t.cover_uri, int(t.available))
                 for t in tracks])

    def track(self, track_id: str) -> YTrack | None:
        row = self.con.execute(f"SELECT {_TRACK_COLS} FROM y_tracks t WHERE t.id=?", (track_id,)).fetchone()
        return _track(row) if row else None

    def missing_tracks(self, ids: list[str]) -> list[str]:
        have = {r[0] for r in self.con.execute(
            f"SELECT id FROM y_tracks WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
        return [i for i in ids if i not in have]

    # -- likes ----------------------------------------------------------------------

    def set_likes(self, ids: list[str]) -> None:
        with self.con:
            self.con.execute("DELETE FROM y_likes")
            self.con.executemany("INSERT OR IGNORE INTO y_likes(track_id, pos) VALUES(?,?)",
                                 [(i, n) for n, i in enumerate(ids)])

    def like_ids(self) -> list[str]:
        return [r[0] for r in self.con.execute("SELECT track_id FROM y_likes ORDER BY pos")]

    def liked_tracks(self) -> list[YTrack]:
        return [_track(r) for r in self.con.execute(
            f"SELECT {_TRACK_COLS} FROM y_likes l JOIN y_tracks t ON t.id = l.track_id ORDER BY l.pos")]

    def is_liked(self, track_id: str) -> bool:
        return self.con.execute("SELECT 1 FROM y_likes WHERE track_id=?", (track_id,)).fetchone() is not None

    def set_liked(self, track_id: str, on: bool) -> None:
        with self.con:
            if on:
                top = self.con.execute("SELECT MIN(pos) FROM y_likes").fetchone()[0]
                self.con.execute("INSERT OR REPLACE INTO y_likes(track_id, pos) VALUES(?,?)",
                                 (track_id, (top if top is not None else 0) - 1))
            else:
                self.con.execute("DELETE FROM y_likes WHERE track_id=?", (track_id,))

    # -- playlists ------------------------------------------------------------------

    def set_playlists(self, playlists: list[YPlaylist]) -> None:
        """Replace the list; pins and fetched tracks of playlists that remain are kept."""
        kinds = [p.kind for p in playlists]
        with self.con:
            for n, p in enumerate(playlists):
                self.con.execute(
                    "INSERT INTO y_playlists(kind, title, count, revision, pos) VALUES(?,?,?,?,?)"
                    " ON CONFLICT(kind) DO UPDATE SET title=excluded.title, count=excluded.count,"
                    " revision=excluded.revision, pos=excluded.pos",
                    (p.kind, p.title, p.count, p.revision, n))
            marks = ",".join("?" * len(kinds))
            gone = f"kind NOT IN ({marks})" if kinds else "1"
            self.con.execute(f"DELETE FROM y_playlist_tracks WHERE {gone}", kinds)
            self.con.execute(f"DELETE FROM y_playlists WHERE {gone}", kinds)

    def playlists(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT kind, title, count, revision, fetched, pinned FROM y_playlists ORDER BY pos").fetchall()
        return [dict(kind=r[0], title=r[1], count=r[2], revision=r[3], fetched=r[4], pinned=bool(r[5]))
                for r in rows]

    def playlist(self, kind: int) -> dict | None:
        for p in self.playlists():
            if p["kind"] == kind:
                return p
        return None

    def stale_playlists(self, only_pinned: bool = False) -> list[int]:
        q = "SELECT kind FROM y_playlists WHERE fetched != revision"
        if only_pinned:
            q += " AND pinned=1"
        return [r[0] for r in self.con.execute(q + " ORDER BY pos")]

    def set_playlist_tracks(self, kind: int, revision: int, ids: list[str]) -> None:
        with self.con:
            self.con.execute("DELETE FROM y_playlist_tracks WHERE kind=?", (kind,))
            self.con.executemany("INSERT INTO y_playlist_tracks(kind, pos, track_id) VALUES(?,?,?)",
                                 [(kind, n, i) for n, i in enumerate(ids)])
            self.con.execute("UPDATE y_playlists SET fetched=?, revision=MAX(revision, ?), count=? WHERE kind=?",
                             (revision, revision, len(ids), kind))

    def playlist_tracks(self, kind: int) -> list[YTrack]:
        return [_track(r) for r in self.con.execute(
            f"SELECT {_TRACK_COLS} FROM y_playlist_tracks p JOIN y_tracks t ON t.id = p.track_id"
            " WHERE p.kind=? ORDER BY p.pos", (kind,))]

    def set_pinned(self, kind: int, on: bool) -> None:
        with self.con:
            self.con.execute("UPDATE y_playlists SET pinned=? WHERE kind=?", (int(on), kind))

    def pinned_ids(self) -> list[str]:
        """Tracks kept offline for good: all likes, then pinned playlists; newest likes first."""
        out, seen = [], set()
        rows = self.con.execute(
            "SELECT track_id FROM (SELECT track_id, 0 AS g, pos FROM y_likes"
            " UNION ALL SELECT p.track_id, 1 + l.pos, p.pos FROM y_playlist_tracks p"
            " JOIN y_playlists l ON l.kind = p.kind WHERE l.pinned=1) ORDER BY g, pos")
        for (i,) in rows:
            if i not in seen:
                seen.add(i)
                out.append(i)
        return out

    def cached_count(self, ids: list[str]) -> int:
        if not ids:
            return 0
        n = 0
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            n += self.con.execute(
                f"SELECT COUNT(*) FROM y_cache WHERE track_id IN ({','.join('?' * len(part))})", part).fetchone()[0]
        return n

    def playlist_ids(self, kind: int) -> list[str]:
        return [r[0] for r in self.con.execute(
            "SELECT track_id FROM y_playlist_tracks WHERE kind=? ORDER BY pos", (kind,))]

    # -- cache index -----------------------------------------------------------------

    def cache_add(self, track_id: str, size: int, now: float) -> None:
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO y_cache(track_id, size, last_used) VALUES(?,?,?)",
                             (track_id, size, now))

    def cache_touch(self, track_id: str, now: float) -> None:
        with self.con:
            self.con.execute("UPDATE y_cache SET last_used=? WHERE track_id=?", (now, track_id))

    def cache_remove(self, track_id: str) -> None:
        with self.con:
            self.con.execute("DELETE FROM y_cache WHERE track_id=?", (track_id,))

    def is_cached(self, track_id: str) -> bool:
        return self.con.execute("SELECT 1 FROM y_cache WHERE track_id=?", (track_id,)).fetchone() is not None

    def cache_rows(self) -> list[tuple[str, int, float]]:
        """Oldest first."""
        return [tuple(r) for r in self.con.execute(
            "SELECT track_id, size, last_used FROM y_cache ORDER BY last_used")]

    def cache_total(self) -> tuple[int, int]:
        n, size = self.con.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM y_cache").fetchone()
        return n, size

    def cached_tracks(self) -> list[YTrack]:
        return [_track(r) for r in self.con.execute(
            f"SELECT {_TRACK_COLS} FROM y_cache c JOIN y_tracks t ON t.id = c.track_id")]

    # -- outbox -----------------------------------------------------------------------

    def outbox_add(self, kind: str, payload: dict, now: float) -> None:
        with self.con:
            self.con.execute("INSERT INTO y_outbox(kind, payload, created) VALUES(?,?,?)",
                             (kind, json.dumps(payload, ensure_ascii=False), now))

    def outbox(self, limit: int = 100) -> list[tuple[int, str, dict]]:
        return [(r[0], r[1], json.loads(r[2])) for r in self.con.execute(
            "SELECT id, kind, payload FROM y_outbox ORDER BY id LIMIT ?", (limit,))]

    def outbox_done(self, ids: list[int]) -> None:
        with self.con:
            self.con.executemany("DELETE FROM y_outbox WHERE id=?", [(i,) for i in ids])

    def outbox_count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM y_outbox").fetchone()[0]

    # -- meta ---------------------------------------------------------------------------

    def meta(self, key: str, default: str | None = None) -> str | None:
        row = self.con.execute("SELECT value FROM y_meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value) -> None:
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO y_meta(key, value) VALUES(?,?)",
                             (key, None if value is None else str(value)))
