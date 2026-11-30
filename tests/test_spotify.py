import json
import random

from bot.main import run
from bot.sampler import Sampler
from bot.spotify import API, Spotify, SpotifyError


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.headers = {}
        self.responses = list(responses)
        self.requests = []

    def request(self, method, url, timeout=None, **kw):
        self.requests.append((method, url, kw))
        return self.responses.pop(0)


def client(responses):
    sess = FakeSession(responses)
    return Spotify("tok", session=sess, sleep=lambda s: None), sess


def test_search_caps_limit_and_uses_market():
    sp, sess = client([Resp(body={"tracks": {"items": [], "total": 0}})])
    sp.search("a", "track", offset=5, limit=50)
    method, url, kw = sess.requests[0]
    assert url == API + "/search"
    assert kw["params"]["limit"] == 10
    assert kw["params"]["market"] == "from_token"
    assert sess.headers["Authorization"] == "Bearer tok"


def test_retries_on_429_and_500():
    sp, sess = client(
        [
            Resp(429, {"e": 1}, {"Retry-After": "2"}),
            Resp(502, {"e": 1}),
            Resp(body={"tracks": {"items": [1], "total": 1}}),
        ]
    )
    assert sp.search("a", "track")["items"] == [1]
    assert len(sess.requests) == 3


def test_raises_on_client_error():
    sp, _ = client([Resp(403, {"error": "forbidden"})])
    try:
        sp.search("a", "track")
    except SpotifyError as e:
        assert e.status == 403
    else:
        raise AssertionError("expected SpotifyError")


def test_playlist_item_ids_paginates_items_route():
    sp, sess = client(
        [
            Resp(body={"items": [{"item": {"id": "x"}}, {"item": None}], "next": "https://api.spotify.com/v1/next"}),
            Resp(body={"items": [{"item": {"id": "y"}}], "next": None}),
        ]
    )
    assert sp.playlist_item_ids("P") == {"x", "y"}
    assert sess.requests[0][1] == API + "/playlists/P/items"
    assert sess.requests[1][1] == "https://api.spotify.com/v1/next"


def test_add_items_batches_by_100_on_items_route():
    sp, sess = client([Resp(201, {"snapshot_id": "s"})] * 3)
    sp.add_items("P", [f"spotify:track:{i}" for i in range(250)])
    assert [len(kw["json"]["uris"]) for _, _, kw in sess.requests] == [100, 100, 50]
    assert all(url == API + "/playlists/P/items" and m == "POST" for m, url, _ in sess.requests)


def test_create_playlist_uses_me_route():
    sp, sess = client([Resp(201, {"id": "new"})])
    assert sp.create_playlist("X")["id"] == "new"
    assert sess.requests[0][:2] == ("POST", API + "/me/playlists")


class RunApi:
    def __init__(self):
        self.added = None
        self.n = 0

    def playlist_item_ids(self, pid):
        return {"t1"}

    def search(self, q, type_, offset=0, limit=10):
        if type_ == "album":
            return {"items": [{"id": "a", "name": "A"}], "total": 1}
        self.n += 1
        return {"items": [{"id": "t1", "uri": "u1", "artists": [{"name": "Old"}]},
                          {"id": f"n{self.n}", "uri": f"new{self.n}", "artists": [{"name": f"A{self.n}"}]}],
                "total": 2}

    def album_tracks(self, album_id, limit=50):
        self.n += 1
        return [{"id": f"h{self.n}", "uri": f"h{self.n}", "artists": [{"name": f"H{self.n}"}]}]

    def add_items(self, pid, uris):
        self.added = list(uris)


def test_run_adds_new_tracks_only():
    api = RunApi()
    picks = run(api, "P", 10, Sampler(api, rng=random.Random(1)))
    assert len(picks) == 10 and len(api.added) == 10
    assert "u1" not in api.added


def test_run_dry_run_adds_nothing():
    api = RunApi()
    run(api, "P", 3, Sampler(api, rng=random.Random(1)), dry_run=True)
    assert api.added is None
