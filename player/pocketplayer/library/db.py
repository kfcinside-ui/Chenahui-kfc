"""SQLite media library: schema, sort keys, connections.

Each thread opens its own connection; WAL lets the scanner write while the
UI reads.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL,          -- relative to the music dir, '/' separated
    folder TEXT NOT NULL,               -- relative dir, '' for the root
    mtime INTEGER NOT NULL,
    size INTEGER NOT NULL,
    title TEXT NOT NULL,
    artist TEXT,
    album_artist TEXT,
    album TEXT,
    track_no INTEGER,
    disc_no INTEGER,
    year INTEGER,
    duration REAL,
    compilation INTEGER NOT NULL DEFAULT 0,
    group_artist TEXT NOT NULL,         -- what the Artists list groups by
    artist_sort TEXT NOT NULL,
    album_sort TEXT NOT NULL,
    title_sort TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tracks_artist ON tracks(artist_sort);
CREATE INDEX IF NOT EXISTS tracks_album ON tracks(group_artist, album);
CREATE INDEX IF NOT EXISTS tracks_folder ON tracks(folder);
CREATE TABLE IF NOT EXISTS favorites(
    path TEXT PRIMARY KEY,
    added REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS album_inks(
    album_key TEXT PRIMARY KEY,
    ink1 TEXT,
    ink2 TEXT
);
CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

UNKNOWN_ARTIST = "Неизвестный исполнитель"
UNKNOWN_ALBUM = "Без альбома"
COMPILATIONS = "Сборники"
VARIOUS = {"various artists", "various", "va", "сборник", "разные исполнители", "разные"}


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema', ?)", (str(SCHEMA_VERSION),))
    con.commit()
    return con


def _script_rank(ch: str) -> str:
    if ch.isdigit():
        return "0"
    if "a" <= ch <= "z":
        return "1"
    if "а" <= ch <= "я" or ch == "ё":
        return "2"
    return "3"


def sort_key(text: str | None) -> str:
    """Case-insensitive key: digits, then Latin, then Cyrillic; 'The ' ignored; ё == е."""
    s = unicodedata.normalize("NFC", (text or "").strip()).casefold()
    if s.startswith("the "):
        s = s[4:]
    s = s.lstrip(" .,'\"«»([{-_!?¿¡")
    s = s.replace("ё", "е")
    if not s:
        return "9"
    return _script_rank(s[0]) + s


def group_artist(artist: str | None, album_artist: str | None, compilation: bool) -> str:
    name = (album_artist or "").strip() or (artist or "").strip()
    if compilation or name.casefold() in VARIOUS:
        return COMPILATIONS
    return name or UNKNOWN_ARTIST


def album_key(group: str, album: str | None) -> str:
    return f"{group}\x1f{album or UNKNOWN_ALBUM}"
