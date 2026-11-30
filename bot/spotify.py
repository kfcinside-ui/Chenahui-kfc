"""Thin Spotify Web API client (requests only).

Uses the routes that remain available to Development Mode apps after the
February/March 2026 changes: /search (limit <= 10), /albums/{id}/tracks,
/me/playlists, /playlists/{id}/items.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Iterable

import requests

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
SEARCH_LIMIT_MAX = 10
ADD_BATCH = 100


class SpotifyError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"Spotify API {status}: {message}")
        self.status = status


def _basic_auth(client_id: str, client_secret: str) -> str:
    raw = f"{client_id}:{client_secret}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def refresh_access_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    session: requests.Session | None = None,
) -> str:
    s = session or requests.Session()
    resp = s.post(
        TOKEN_URL,
        data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        headers={"Authorization": _basic_auth(client_id, client_secret)},
        timeout=30,
    )
    if resp.status_code != 200:
        raise SpotifyError(resp.status_code, resp.text)
    return resp.json()["access_token"]


class Spotify:
    def __init__(
        self,
        access_token: str,
        session: requests.Session | None = None,
        max_retries: int = 5,
        sleep=time.sleep,
    ):
        self.session = session or requests.Session()
        self.session.headers["Authorization"] = f"Bearer {access_token}"
        self.max_retries = max_retries
        self._sleep = sleep

    # --- low level -------------------------------------------------------
    def _request(self, method: str, path: str, **kwargs) -> Any:
        url = path if path.startswith("http") else API + path
        for attempt in range(self.max_retries + 1):
            resp = self.session.request(method, url, timeout=30, **kwargs)
            if resp.status_code == 429 and attempt < self.max_retries:
                self._sleep(int(resp.headers.get("Retry-After", "1")) + 1)
                continue
            if resp.status_code >= 500 and attempt < self.max_retries:
                self._sleep(2**attempt)
                continue
            if resp.status_code >= 400:
                raise SpotifyError(resp.status_code, resp.text)
            if resp.status_code == 204 or not resp.content:
                return None
            return resp.json()
        raise SpotifyError(resp.status_code, resp.text)  # pragma: no cover

    # --- endpoints -------------------------------------------------------
    def search(self, q: str, type_: str, offset: int = 0, limit: int = SEARCH_LIMIT_MAX) -> dict:
        """Returns the paging object for `type_` (e.g. {"items": [...], "total": N}).

        market=from_token keeps only items playable in the user's country.
        """
        params = {
            "q": q,
            "type": type_,
            "offset": offset,
            "limit": min(limit, SEARCH_LIMIT_MAX),
            "market": "from_token",
        }
        data = self._request("GET", "/search", params=params)
        return data.get(type_ + "s", {"items": [], "total": 0})

    def album_tracks(self, album_id: str, limit: int = 50) -> list[dict]:
        data = self._request("GET", f"/albums/{album_id}/tracks", params={"limit": limit, "market": "from_token"})
        return data.get("items", [])

    def playlist_item_ids(self, playlist_id: str) -> set[str]:
        """All track ids currently in a playlist the user owns."""
        ids: set[str] = set()
        url: str | None = f"/playlists/{playlist_id}/items"
        params: dict | None = {"limit": 50, "fields": "next,items(item(id))"}
        while url:
            data = self._request("GET", url, params=params)
            for row in data.get("items", []):
                item = row.get("item") or row.get("track") or {}
                if item.get("id"):
                    ids.add(item["id"])
            url = data.get("next")
            params = None  # `next` already carries the query string
        return ids

    def add_items(self, playlist_id: str, uris: Iterable[str]) -> None:
        uris = list(uris)
        for i in range(0, len(uris), ADD_BATCH):
            self._request(
                "POST",
                f"/playlists/{playlist_id}/items",
                json={"uris": uris[i : i + ADD_BATCH]},
            )

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> dict:
        return self._request(
            "POST",
            "/me/playlists",
            json={"name": name, "description": description, "public": public},
        )
