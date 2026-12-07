"""The wrapper turns library objects into plain data and library errors into three kinds."""

from types import SimpleNamespace as NS

import pytest

from pocketplayer.yandex.client import (NetError, RejectedError, TokenError, YandexClient, max_kbps, pick_mp3,
                                        to_ytrack)


def lib_track(n, album=55):
    return NS(id=n, title=f"T{n}", artists=[NS(name="Кино"), NS(name="Гость")],
              albums=[NS(id=album, title="Группа крови")], duration_ms=233_500,
              cover_uri="avatars.yandex.net/x/%%", available=True)


class LibClient:
    def __init__(self):
        self.asked = []

    def users_likes_tracks(self):
        return NS(tracks=[NS(id=2, album_id=55), NS(id=1, album_id=None)])

    def tracks(self, ids):
        self.asked.append(list(ids))
        return [lib_track(int(i)) for i in ids]

    def users_playlists_list(self):
        return [NS(kind=3, title="В дорогу", track_count=2, revision=9), NS(kind=None, title="x",
                                                                          track_count=0, revision=0)]

    def users_playlists(self, kind):
        return NS(revision=9, tracks=[NS(id=1, track=lib_track(1)), NS(id=4, track=None)])

    def rotor_session_new(self, station, queue=None, include_tracks_in_response=None):
        assert station == "user:onyourwave"
        return NS(radio_session_id="S", batch_id="B", sequence=[NS(track=lib_track(7)), NS(track=None)])

    def rotor_session_tracks(self, sid, queue=None):
        return NS(unknown_session=True, sequence=None, batch_id=None)

    def tracks_download_info(self, track_id, get_direct_links=False):
        return [NS(codec="mp3", bitrate_in_kbps=192, preview=False, direct_link="u192"),
                NS(codec="mp3", bitrate_in_kbps=320, preview=False, direct_link="u320"),
                NS(codec="aac", bitrate_in_kbps=256, preview=False, direct_link="aac")]


def test_plain_data_out():
    c = YandexClient("tok", factory=lambda token, timeout: LibClient())
    t = to_ytrack(lib_track(5))
    assert (t.id, t.artist, t.album_id, t.duration, t.full_id) == ("5", "Кино, Гость", "55", 233.5, "5:55")
    assert c.like_ids() == [("2", "55"), ("1", "")]
    assert [p.kind for p in c.playlists()] == [3]
    rev, full, ids = c.playlist_tracks(3)
    assert rev == 9 and [x.id for x in full] == ["1"] and ids == ["1", "4"]


def test_expired_wave_session_starts_a_new_one():
    c = YandexClient("tok", factory=lambda token, timeout: LibClient())
    batch = c.wave("old", ["1"])
    assert batch.session_id == "S" and [t.id for t in batch.tracks] == ["7"]


def test_tracks_are_asked_in_chunks():
    lib = LibClient()
    c = YandexClient("tok", factory=lambda token, timeout: lib)
    c.tracks([str(i) for i in range(250)])
    assert [len(a) for a in lib.asked] == [100, 100, 50]


def test_best_mp3_up_to_320():
    infos = LibClient().tracks_download_info("1")
    assert pick_mp3(infos).direct_link == "u320"
    assert pick_mp3(infos, max_kbps("mp3-192")).direct_link == "u192"
    assert max_kbps("lossless?") == 320
    assert pick_mp3([NS(codec="mp3", bitrate_in_kbps=320, preview=True)]) is None


def test_download_streams_to_part(tmp_path):
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield b"ab"
            yield b"cd"

    got = {}

    def get(url, stream, timeout):
        got["url"], got["timeout"] = url, timeout
        return Resp()

    c = YandexClient("tok", timeout=7, factory=lambda token, timeout: LibClient(), http_get=get)
    dest = tmp_path / "1.mp3.part"
    assert c.download("1", dest) == 4
    assert dest.read_bytes() == b"abcd" and got == {"url": "u320", "timeout": 7}


def test_no_token_is_a_token_error():
    with pytest.raises(TokenError):
        YandexClient("").check()


def test_library_errors_map_to_three_kinds():
    ex = pytest.importorskip("yandex_music.exceptions")
    cases = [(ex.UnauthorizedError("401"), TokenError), (ex.NotFoundError("404"), RejectedError),
             (ex.BadRequestError("400"), RejectedError), (ex.TimedOutError(), NetError),
             (ex.NetworkError("502"), NetError), (ConnectionError("reset"), NetError),
             (ValueError("odd json"), NetError)]
    for err, kind in cases:
        def boom(token, timeout, err=err):
            raise err
        with pytest.raises(kind):
            YandexClient("tok", factory=boom).check()
