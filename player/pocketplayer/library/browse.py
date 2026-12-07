"""Read side of the library: the lists the menus show."""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..playback.queue import Item
from . import db

_COLS = "path, title, artist, album_artist, album, duration, group_artist"


def _item(row) -> Item:
    return Item(kind="local", ref=row["path"], title=row["title"],
                artist=row["artist"] or row["album_artist"] or db.UNKNOWN_ARTIST,
                album=row["album"] or db.UNKNOWN_ALBUM, duration=row["duration"],
                album_key=db.album_key(row["group_artist"], row["album"]))


@dataclass(frozen=True)
class AlbumRef:
    group: str
    album: str | None
    year: int | None
    tracks: int


class Library:
    def __init__(self, con):
        self.con = con

    def count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]

    def artists(self) -> list[tuple[str, int]]:
        rows = self.con.execute(
            """SELECT group_artist, MIN(artist_sort) AS s, COUNT(DISTINCT IFNULL(album, '')) AS n
               FROM tracks GROUP BY group_artist ORDER BY s""").fetchall()
        return [(r["group_artist"], r["n"]) for r in rows]

    def albums(self, group: str | None = None) -> list[AlbumRef]:
        where, args = ("WHERE group_artist=?", (group,)) if group is not None else ("", ())
        order = "MIN(year), MIN(album_sort)" if group is not None else "MIN(album_sort), group_artist"
        rows = self.con.execute(
            f"""SELECT group_artist, album, MIN(year) AS year, COUNT(*) AS n FROM tracks {where}
                GROUP BY group_artist, album ORDER BY {order}""", args).fetchall()
        return [AlbumRef(r["group_artist"], r["album"], r["year"], r["n"]) for r in rows]

    def album_tracks(self, group: str, album: str | None) -> list[Item]:
        rows = self.con.execute(
            f"""SELECT {_COLS} FROM tracks WHERE group_artist=? AND album IS ?
                ORDER BY IFNULL(disc_no, 1), IFNULL(track_no, 9999), title_sort, path""",
            (group, album)).fetchall()
        return [_item(r) for r in rows]

    def artist_tracks(self, group: str) -> list[Item]:
        out: list[Item] = []
        for a in self.albums(group):
            out += self.album_tracks(a.group, a.album)
        return out

    def folder(self, folder: str) -> tuple[list[str], list[Item]]:
        """Immediate subfolders (names) and tracks directly inside ``folder``."""
        prefix = folder + "/" if folder else ""
        subs: set[str] = set()
        for (f,) in self.con.execute(
                "SELECT DISTINCT folder FROM tracks WHERE folder LIKE ? ESCAPE '\\'",
                (_like_prefix(prefix) + "%",)):
            rest = f[len(prefix):]
            if rest:
                subs.add(rest.split("/", 1)[0])
        rows = self.con.execute(
            f"SELECT {_COLS} FROM tracks WHERE folder=? ORDER BY path", (folder,)).fetchall()
        return sorted(subs, key=db.sort_key), [_item(r) for r in rows]

    def folder_tracks_recursive(self, folder: str) -> list[Item]:
        if folder:
            rows = self.con.execute(
                f"""SELECT {_COLS} FROM tracks WHERE folder=? OR folder LIKE ? ESCAPE '\\'
                    ORDER BY path""", (folder, _like_prefix(folder + "/") + "%")).fetchall()
        else:
            rows = self.con.execute(f"SELECT {_COLS} FROM tracks ORDER BY path").fetchall()
        return [_item(r) for r in rows]

    def track(self, path: str) -> Item | None:
        r = self.con.execute(f"SELECT {_COLS} FROM tracks WHERE path=?", (path,)).fetchone()
        return _item(r) if r else None

    # favourites -------------------------------------------------------------

    def favorites(self) -> list[Item]:
        rows = self.con.execute(
            f"""SELECT {', '.join('t.' + c.strip() for c in _COLS.split(','))}
                FROM favorites f JOIN tracks t ON t.path=f.path ORDER BY f.added DESC""").fetchall()
        return [_item(r) for r in rows]

    def is_favorite(self, path: str) -> bool:
        return self.con.execute("SELECT 1 FROM favorites WHERE path=?", (path,)).fetchone() is not None

    def toggle_favorite(self, path: str) -> bool:
        """Returns True if the track is a favourite afterwards."""
        if self.is_favorite(path):
            self.con.execute("DELETE FROM favorites WHERE path=?", (path,))
            self.con.commit()
            return False
        self.con.execute("INSERT INTO favorites(path, added) VALUES(?, ?)", (path, time.time()))
        self.con.commit()
        return True

    # cover inks -------------------------------------------------------------

    def get_inks(self, album_key: str):
        r = self.con.execute("SELECT ink1, ink2 FROM album_inks WHERE album_key=?", (album_key,)).fetchone()
        if r is None:
            return None
        if not r["ink1"]:
            return ()                   # looked before, cover had no usable colour
        return _hex(r["ink1"]), _hex(r["ink2"])

    def set_inks(self, album_key: str, inks) -> None:
        a, b = (("#%02x%02x%02x" % inks[0]), ("#%02x%02x%02x" % inks[1])) if inks else (None, None)
        self.con.execute("INSERT OR REPLACE INTO album_inks(album_key, ink1, ink2) VALUES(?,?,?)",
                         (album_key, a, b))
        self.con.commit()


def _hex(s: str):
    return tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))


def _like_prefix(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
