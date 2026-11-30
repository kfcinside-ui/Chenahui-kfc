"""One-time local helper: get a refresh token (and optionally create the playlist).

Usage (on your own computer):
  export SPOTIFY_CLIENT_ID=...  SPOTIFY_CLIENT_SECRET=...
  python -m bot.auth --create-playlist "Random Spotify"

In the app settings on developer.spotify.com add the Redirect URI exactly:
  http://127.0.0.1:8888/callback
"""

from __future__ import annotations

import argparse
import http.server
import os
import secrets
import sys
import urllib.parse
import webbrowser

import requests

from .spotify import TOKEN_URL, Spotify, _basic_auth

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-modify-private playlist-modify-public playlist-read-private"


def _wait_for_code(expected_state: str) -> str:
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if qs.get("state", [""])[0] != expected_state:
                result["error"] = "state mismatch"
            elif "error" in qs:
                result["error"] = qs["error"][0]
            else:
                result["code"] = qs.get("code", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Готово, можно закрыть вкладку.".encode())

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 8888), Handler) as srv:
        while not result:
            srv.handle_request()
    if "error" in result:
        sys.exit(f"Authorization failed: {result['error']}")
    return result["code"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--create-playlist", metavar="NAME", help="also create a private playlist with this name")
    args = parser.parse_args()

    client_id = os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET") or input("Client Secret: ").strip()

    state = secrets.token_urlsafe(16)
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
        }
    )
    print("Opening the browser for Spotify login. If it does not open, visit:\n" + url)
    webbrowser.open(url)
    code = _wait_for_code(state)

    resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI},
        headers={"Authorization": _basic_auth(client_id, client_secret)},
        timeout=30,
    )
    if resp.status_code != 200:
        sys.exit(f"Token exchange failed: {resp.status_code} {resp.text}")
    tokens = resp.json()
    print("\nSPOTIFY_REFRESH_TOKEN =", tokens["refresh_token"])

    if args.create_playlist:
        pl = Spotify(tokens["access_token"]).create_playlist(
            args.create_playlist, "Случайные треки со всего Spotify", public=False
        )
        print("SPOTIFY_PLAYLIST_ID   =", pl["id"])
        print("Playlist:", pl.get("external_urls", {}).get("spotify", ""))


if __name__ == "__main__":
    main()
