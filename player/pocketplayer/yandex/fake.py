"""A stand-in for YandexClient: same methods, data in memory, switchable trouble.

Used by the tests, the screenshot tool and the emulator (``--fake-yandex``):
no network and no token are involved. ``audio`` makes downloads copy a real
file, so mpv has something to play.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .client import NetError, RejectedError, TokenError
from .model import WaveBatch, YPlaylist, YTrack

NAMES = [("Группа крови", "Кино"), ("Ариведерчи", "Земфира"), ("Teardrop", "Massive Attack"),
         ("Судно (Борис Рыжий)", "Molchat Doma"), ("Танцевать", "Molchat Doma"), ("Синоптик", "Земфира"),
         ("Звезда по имени Солнце", "Кино"), ("Angel", "Massive Attack"), ("Хочешь?", "Земфира"),
         ("Кукушка", "Кино")]


def ytrack(n: int, album: int | None = None, **kw) -> YTrack:
    a = album if album is not None else 1000 + n // 3
    return YTrack(str(n), kw.pop("title", f"Песня {n}"), kw.pop("artist", f"Артист {n % 4}"),
                  kw.pop("album_title", f"Альбом {a}"), str(a), kw.pop("duration", 180.0),
                  kw.pop("cover_uri", f"avatars.example/{a}/%%"), **kw)


class FakeYandex:
    def __init__(self, named: bool = False, audio: Path | None = None):
        self.catalog: dict[str, YTrack] = {str(n): ytrack(n) for n in range(1, 61)}
        if named:                     # real-looking titles for screenshots and the emulator
            for n, t in list(self.catalog.items()):
                title, artist = NAMES[int(n) % len(NAMES)]
                self.catalog[n] = YTrack(t.id, title, artist, t.album, t.album_id, t.duration, t.cover_uri)
        self.audio = audio
        self.likes: list[str] = ["3", "2", "1"]
        self.lists: dict[int, tuple[str, list[str]]] = {
            3: ("В дорогу", ["10", "11", "12", "13"]),
            7: ("Ночное", ["20", "21", "22"]),
        }
        self.revisions = {3: 5, 7: 2}
        self.wave_next = 30
        self.sessions = 0
        self.mode = "ok"              # ok | net | token
        self.rejected: set[str] = set()   # track ids without a full MP3
        self.calls: list[tuple] = []
        self.size = 4000

    def _gate(self, what):
        self.calls.append(what)
        if self.mode == "net":
            raise NetError("no route to host")
        if self.mode == "timeout":
            raise NetError("TimedOutError: read timed out")
        if self.mode == "token":
            raise TokenError("unauthorized")

    def check(self):
        self._gate(("check",))

    def like_ids(self):
        self._gate(("likes",))
        return [(i, self.catalog[i].album_id) for i in self.likes]

    def tracks(self, ids):
        self._gate(("tracks", tuple(ids)))
        return [self.catalog[i] for i in ids if i in self.catalog]

    def playlists(self):
        self._gate(("playlists",))
        return [YPlaylist(k, t, len(ids), self.revisions[k]) for k, (t, ids) in self.lists.items()]

    def playlist_tracks(self, kind):
        self._gate(("playlist", kind))
        if kind not in self.lists:
            raise RejectedError("no such playlist")
        ids = self.lists[kind][1]
        return self.revisions[kind], [self.catalog[i] for i in ids[:2]], list(ids)

    def wave(self, session_id, queue):
        self._gate(("wave", session_id, tuple(queue)))
        if not session_id:
            self.sessions += 1
            session_id = f"s{self.sessions}"
        tracks = [self.catalog[str(n)] for n in range(self.wave_next, self.wave_next + 5)]
        self.wave_next += 5
        return WaveBatch(session_id, f"b{self.wave_next}", tracks)

    def feedback(self, p):
        self._gate(("feedback", p["event"], p.get("track")))

    def like(self, full_id, on):
        self._gate(("like", full_id, on))

    def download(self, track_id, dest: Path, should_stop=lambda: False):
        self._gate(("download", track_id))
        if track_id in self.rejected:
            raise RejectedError("no full mp3")
        if self.audio is not None:
            shutil.copyfile(self.audio, dest)
            return Path(dest).stat().st_size
        Path(dest).write_bytes(b"\xff\xfb" + bytes(self.size - 2))
        return self.size

    def cover(self, cover_uri, dest: Path, size="200x200"):
        self._gate(("cover", cover_uri))
        from PIL import Image
        Image.new("RGB", (20, 20), (200, 40, 90)).save(dest, format="JPEG")
        return Path(dest).stat().st_size

