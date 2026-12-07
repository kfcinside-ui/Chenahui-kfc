"""Incremental scan of the music folder into SQLite.

Only files whose (mtime, size) changed are re-read with mutagen, so a rescan
of an unchanged library is just a directory walk.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import db

log = logging.getLogger(__name__)

AUDIO_EXT = {".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac"}


@dataclass
class Tags:
    title: str | None = None
    artist: str | None = None
    album_artist: str | None = None
    album: str | None = None
    track_no: int | None = None
    disc_no: int | None = None
    year: int | None = None
    duration: float | None = None
    compilation: bool = False


def _first(tags, *keys):
    for k in keys:
        try:
            v = tags.get(k)
        except (KeyError, ValueError):
            v = None
        if v:
            v = v[0] if isinstance(v, list) else v
            v = str(v).strip()
            if v:
                return v
    return None


def _num(value) -> int | None:
    if not value:
        return None
    m = re.match(r"\s*(\d+)", str(value))
    return int(m.group(1)) if m else None


def read_tags(path: Path) -> Tags:
    """Read tags with mutagen's 'easy' interface; never raises."""
    import mutagen

    try:
        f = mutagen.File(str(path), easy=True)
    except Exception as e:  # mutagen raises many types on broken files
        log.warning("cannot read %s: %s", path, e)
        return Tags()
    if f is None:
        return Tags()
    t = f.tags or {}
    comp = _first(t, "compilation")
    return Tags(
        title=_first(t, "title"),
        artist=_first(t, "artist"),
        album_artist=_first(t, "albumartist", "album artist", "album_artist"),
        album=_first(t, "album"),
        track_no=_num(_first(t, "tracknumber")),
        disc_no=_num(_first(t, "discnumber")),
        year=_num(_first(t, "date", "year", "originaldate")),
        duration=getattr(getattr(f, "info", None), "length", None),
        compilation=comp in ("1", "true", "True"),
    )


_TRACK_PREFIX = re.compile(r"^\s*\d{1,3}(?:\s*[-._)]\s*|\s+)")


def title_from_filename(name: str) -> str:
    stem = Path(name).stem
    cleaned = _TRACK_PREFIX.sub("", stem).strip()
    return cleaned or stem


def walk(root: Path):
    """Yield (relative_path, mtime, size) for audio files, skipping hidden entries."""
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError as e:
            log.warning("cannot list %s: %s", d, e)
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                elif e.is_file() and Path(e.name).suffix.lower() in AUDIO_EXT:
                    st = e.stat()
                    rel = Path(e.path).relative_to(root).as_posix()
                    yield rel, int(st.st_mtime), st.st_size
            except OSError:
                continue


@dataclass
class ScanResult:
    total: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0


def scan(con, root: Path, reader: Callable[[Path], Tags] = read_tags,
         progress: Callable[[int], None] | None = None, should_stop=lambda: False) -> ScanResult:
    res = ScanResult()
    known = {r["path"]: (r["mtime"], r["size"])
             for r in con.execute("SELECT path, mtime, size FROM tracks")}
    gen_row = con.execute("SELECT value FROM meta WHERE key='scan_gen'").fetchone()
    gen = int(gen_row["value"]) + 1 if gen_row else 1
    batch = 0
    for rel, mtime, size in walk(root):
        if should_stop():
            con.commit()
            return res
        res.total += 1
        prev = known.get(rel)
        if prev == (mtime, size):
            con.execute("UPDATE tracks SET seen=? WHERE path=?", (gen, rel))
        else:
            tags = reader(root / rel)
            _upsert(con, rel, mtime, size, tags, gen)
            if prev is None:
                res.added += 1
            else:
                res.updated += 1
        batch += 1
        if batch >= 200:
            con.commit()
            batch = 0
            if progress:
                progress(res.total)
    cur = con.execute("DELETE FROM tracks WHERE seen<>?", (gen,))
    res.removed = cur.rowcount
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('scan_gen', ?)", (str(gen),))
    con.commit()
    return res


def _upsert(con, rel: str, mtime: int, size: int, t: Tags, gen: int) -> None:
    folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
    name = rel.rsplit("/", 1)[-1]
    title = t.title or title_from_filename(name)
    track_no = t.track_no
    if track_no is None:                # "03 Song.flac" without tags still sorts right
        m = _TRACK_PREFIX.match(Path(name).stem)
        track_no = _num(m.group(0)) if m else None
    album = t.album or (folder.rsplit("/", 1)[-1] if folder else None)
    group = db.group_artist(t.artist, t.album_artist, t.compilation)
    con.execute(
        """INSERT INTO tracks(path, folder, mtime, size, title, artist, album_artist, album,
                              track_no, disc_no, year, duration, compilation, group_artist,
                              artist_sort, album_sort, title_sort, seen)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(path) DO UPDATE SET
              folder=excluded.folder, mtime=excluded.mtime, size=excluded.size,
              title=excluded.title, artist=excluded.artist, album_artist=excluded.album_artist,
              album=excluded.album, track_no=excluded.track_no, disc_no=excluded.disc_no,
              year=excluded.year, duration=excluded.duration, compilation=excluded.compilation,
              group_artist=excluded.group_artist, artist_sort=excluded.artist_sort,
              album_sort=excluded.album_sort, title_sort=excluded.title_sort, seen=excluded.seen""",
        (rel, folder, mtime, size, title, t.artist, t.album_artist, album, track_no, t.disc_no,
         t.year, t.duration, int(t.compilation), group, db.sort_key(group), db.sort_key(album),
         db.sort_key(title), gen))
