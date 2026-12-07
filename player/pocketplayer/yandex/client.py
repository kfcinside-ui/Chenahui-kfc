"""Thin wrapper over yandex-music: timeouts, plain dataclasses out, two kinds of error.

Only the Yandex service thread calls this. The library is imported lazily, the
first time a burst needs it, so it costs nothing at boot.

Errors:
  TokenError    the token is missing or refused (401/403): Yandex is off until restart
  RejectedError the server refused this one request (400/404, no full version): drop it
  NetError      anything else (no network, timeouts, 5xx, odd answers): try again later
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from .model import WAVE_STATION, WaveBatch, YPlaylist, YTrack

log = logging.getLogger(__name__)

TRACKS_CHUNK = 100
DOWNLOAD_CHUNK = 64 * 1024
MAX_KBPS = 320


class NetError(Exception):
    pass


class TokenError(Exception):
    pass


class RejectedError(Exception):
    pass


def _default_factory(token: str, timeout: float):
    from yandex_music import Client
    from yandex_music.utils.request import Request
    return Client(token, request=Request(timeout=timeout)).init()


def _artist(track) -> str:
    names = [a.name for a in (getattr(track, "artists", None) or []) if getattr(a, "name", None)]
    return ", ".join(names)


def to_ytrack(track) -> YTrack:
    albums = getattr(track, "albums", None) or []
    album = albums[0] if albums else None
    ms = getattr(track, "duration_ms", None)
    return YTrack(
        id=str(getattr(track, "id")),
        title=getattr(track, "title", None) or "Без названия",
        artist=_artist(track),
        album=(getattr(album, "title", None) or "") if album else "",
        album_id=str(album.id) if album is not None and getattr(album, "id", None) is not None else "",
        duration=ms / 1000 if ms else None,
        cover_uri=getattr(track, "cover_uri", None) or "",
        available=getattr(track, "available", True) is not False,
    )


def max_kbps(quality: str) -> int:
    """'mp3-320' -> 320; anything odd -> 320."""
    try:
        return int(str(quality).rsplit("-", 1)[-1])
    except ValueError:
        return MAX_KBPS


def pick_mp3(infos, limit: int = MAX_KBPS) -> object | None:
    """The best full-length MP3 up to ``limit`` kbit/s."""
    mp3 = [i for i in infos or [] if getattr(i, "codec", "") == "mp3" and not getattr(i, "preview", False)
           and (getattr(i, "bitrate_in_kbps", 0) or 0) <= limit]
    return max(mp3, key=lambda i: i.bitrate_in_kbps) if mp3 else None


class YandexClient:
    def __init__(self, token: str, timeout: float = 15.0, factory: Callable | None = None,
                 http_get: Callable | None = None, quality: str = "mp3-320"):
        self.token = token
        self.timeout = timeout
        self.limit = max_kbps(quality)
        self._factory = factory or _default_factory
        self._http_get = http_get
        self._c = None

    # -- plumbing ----------------------------------------------------------------------

    def _client(self):
        if not self.token:
            raise TokenError("no token")
        if self._c is None:
            self._c = self._factory(self.token, self.timeout)
        return self._c

    def _call(self, fn):
        try:
            return fn(self._client())
        except (TokenError, RejectedError, NetError):
            raise
        except Exception as e:
            raise self._map(e) from e

    @staticmethod
    def _map(e: Exception) -> Exception:
        try:
            from yandex_music.exceptions import BadRequestError, NotFoundError, UnauthorizedError
        except ImportError:                       # tests without the library
            BadRequestError = NotFoundError = UnauthorizedError = ()  # noqa: N806
        name = type(e).__name__
        if (UnauthorizedError and isinstance(e, UnauthorizedError)) or name == "UnauthorizedError":
            return TokenError(str(e) or "unauthorized")
        if (BadRequestError and isinstance(e, (BadRequestError, NotFoundError))) \
                or name in ("BadRequestError", "NotFoundError"):
            return RejectedError(str(e) or name)
        return NetError(f"{name}: {e}")

    # -- reading -------------------------------------------------------------------------

    def check(self) -> None:
        """Log in (account status). Raises TokenError for a bad token."""
        self._call(lambda c: None)

    def like_ids(self) -> list[tuple[str, str]]:
        """(track id, album id), newest first."""
        def go(c):
            likes = c.users_likes_tracks()
            return [(str(t.id), str(t.album_id or "")) for t in (likes.tracks if likes else [])]
        return self._call(go)

    def tracks(self, ids: list[str]) -> list[YTrack]:
        out: list[YTrack] = []
        for k in range(0, len(ids), TRACKS_CHUNK):
            chunk = ids[k:k + TRACKS_CHUNK]
            out += [to_ytrack(t) for t in self._call(lambda c: c.tracks(chunk)) or []]
        return out

    def playlists(self) -> list[YPlaylist]:
        def go(c):
            return [YPlaylist(int(p.kind), p.title or "Без названия", int(p.track_count or 0), int(p.revision or 0))
                    for p in c.users_playlists_list() or [] if p.kind is not None]
        return self._call(go)

    def playlist_tracks(self, kind: int) -> tuple[int, list[YTrack], list[str]]:
        """(revision, tracks that came with metadata, ids of all tracks in order)."""
        def go(c):
            pl = c.users_playlists(kind)
            if pl is None:
                raise RejectedError(f"playlist {kind} not found")
            full, ids = [], []
            for ts in pl.tracks or []:
                ids.append(str(ts.id))
                if getattr(ts, "track", None) is not None:
                    full.append(to_ytrack(ts.track))
            return int(pl.revision or 0), full, ids
        return self._call(go)

    # -- the wave ------------------------------------------------------------------------

    def wave(self, session_id: str | None, queue: list[str]) -> WaveBatch:
        """Next tracks of «Моя волна». Starts a session when there is none or it expired."""
        def go(c):
            if session_id:
                r = c.rotor_session_tracks(session_id, queue=queue)
                if r is not None and not r.unknown_session and r.sequence:
                    return WaveBatch(session_id, r.batch_id or "", self._seq(r.sequence))
            s = c.rotor_session_new(WAVE_STATION, queue=queue or None, include_tracks_in_response=True)
            if s is None or not s.radio_session_id:
                raise NetError("no wave session")
            return WaveBatch(s.radio_session_id, s.batch_id or "", self._seq(s.sequence or []))
        return self._call(go)

    @staticmethod
    def _seq(sequence) -> list[YTrack]:
        return [to_ytrack(s.track) for s in sequence if getattr(s, "track", None) is not None]

    def feedback(self, p: dict) -> None:
        """One wave event from the outbox: radioStarted, trackStarted, trackFinished or skip."""
        sid, ev, batch, ts = p["session"], p["event"], p.get("batch") or None, p.get("ts")

        def go(c):
            if ev == "radioStarted":
                return c.rotor_session_feedback_radio_started(sid, batch_id=batch, from_="pocketplayer",
                                                              timestamp=ts)
            if ev == "trackStarted":
                return c.rotor_session_feedback_track_started(sid, p["track"], batch_id=batch, timestamp=ts)
            if ev == "trackFinished":
                return c.rotor_session_feedback_track_finished(sid, p["track"], p.get("played", 0),
                                                               batch_id=batch, timestamp=ts)
            if ev == "skip":
                return c.rotor_session_feedback_skip(sid, p["track"], p.get("played", 0), batch_id=batch,
                                                     timestamp=ts)
            raise RejectedError(f"unknown event {ev}")
        self._call(go)

    def like(self, full_id: str, on: bool) -> None:
        self._call(lambda c: c.users_likes_tracks_add(full_id) if on else c.users_likes_tracks_remove(full_id))

    # -- files ---------------------------------------------------------------------------

    def download(self, track_id: str, dest: Path, should_stop: Callable[[], bool] = lambda: False) -> int:
        """Stream the MP3 into ``dest`` (a .part file). Returns its size."""
        info = self._call(lambda c: pick_mp3(c.tracks_download_info(track_id, get_direct_links=True), self.limit))
        if info is None:
            raise RejectedError(f"no full mp3 for {track_id}")
        url = getattr(info, "direct_link", None) or self._call(lambda c: info.get_direct_link())
        return self._fetch(url, dest, should_stop)

    def cover(self, cover_uri: str, dest: Path, size: str = "200x200") -> int:
        url = "https://" + cover_uri.replace("%%", size)
        return self._fetch(url, dest)

    def _fetch(self, url: str, dest: Path, should_stop: Callable[[], bool] = lambda: False) -> int:
        get = self._http_get
        if get is None:
            import requests
            get = requests.get
        n = 0
        try:
            with get(url, stream=True, timeout=self.timeout) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(DOWNLOAD_CHUNK):
                        if should_stop():
                            raise NetError("stopped")
                        f.write(chunk)
                        n += len(chunk)
        except NetError:
            raise
        except OSError as e:
            if getattr(e, "errno", None) == 28:     # ENOSPC
                raise RejectedError("disk full") from e
            raise NetError(f"{type(e).__name__}: {e}") from e
        except Exception as e:
            raise NetError(f"{type(e).__name__}: {e}") from e
        if n == 0:
            raise NetError("empty download")
        return n
