"""Plain data the rest of the player sees; nothing here depends on yandex-music."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..playback.queue import Item

WAVE_STATION = "user:onyourwave"


@dataclass(frozen=True)
class YTrack:
    id: str                    # numeric track id, as text
    title: str
    artist: str
    album: str = ""
    album_id: str = ""
    duration: float | None = None
    cover_uri: str = ""        # avatars.yandex.net/...%% (size goes in place of %%)
    available: bool = True

    @property
    def full_id(self) -> str:
        """'track:album', the form likes and wave feedback want."""
        return f"{self.id}:{self.album_id}" if self.album_id else self.id

    def item(self) -> Item:
        return Item("yandex", self.id, self.title, self.artist, self.album, self.duration,
                    album_key(self.album_id) if self.album_id else "")


@dataclass(frozen=True)
class YPlaylist:
    kind: int
    title: str
    count: int
    revision: int = 0


@dataclass(frozen=True)
class WaveBatch:
    session_id: str
    batch_id: str
    tracks: list[YTrack] = field(default_factory=list)


def album_key(album_id: str) -> str:
    return f"y:{album_id}"
