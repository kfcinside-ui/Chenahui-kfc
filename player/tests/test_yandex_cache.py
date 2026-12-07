"""Yandex store and cache: LRU, pinned tracks, free space, leftovers."""

import pytest
from yfakes import Disk, ytrack

from pocketplayer.yandex import cache as C
from pocketplayer.yandex.model import YPlaylist
from pocketplayer.yandex.store import Store

SIZE = 4000


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "TRACK_GUESS", SIZE)
    monkeypatch.setattr(C, "HARD_FLOOR", 2000)
    store = Store(tmp_path / "yandex.db")
    folder = tmp_path / "cache"
    disk = Disk(folder, total=100_000, used_elsewhere=30_000)
    t = [0.0]
    cache = C.Cache(store, folder, tmp_path, cache_share=0.25, min_free_gb=10_000 / 1e9,
                    disk=disk, clock=lambda: t[0])
    return store, cache, disk, t


def put(cache, ids, t, start=0.0):
    for n, i in enumerate(ids):
        t[0] = start + n
        cache.part(i).write_bytes(bytes(SIZE))
        cache.commit(i)


def cached(cache, ids):
    return [i for i in ids if cache.has(i)]


def test_lru_keeps_under_budget(env):
    store, cache, disk, t = env
    ids = [str(n) for n in range(1, 9)]          # 8 x 4000 = 32000 > budget 25000
    put(cache, ids, t)
    dropped = cache.evict()
    assert dropped == ["1", "2"]                 # the oldest go first
    assert cached(cache, ids) == ids[2:]
    assert not cache.path("1").exists()


def test_touch_moves_to_the_back_of_the_line(env):
    store, cache, disk, t = env
    ids = [str(n) for n in range(1, 9)]
    put(cache, ids, t)
    t[0] = 100
    cache.touch("1")
    assert cache.evict() == ["2", "3"]


def test_pinned_and_protected_stay(env):
    store, cache, disk, t = env
    ids = [str(n) for n in range(1, 11)]
    put(cache, ids, t)
    store.set_likes(["1", "2"])                  # likes are pinned for good
    store.set_playlists([YPlaylist(3, "В дорогу", 1)])
    store.set_playlist_tracks(3, 1, ["3"])
    store.set_pinned(3, True)
    dropped = cache.evict(protect={"4"})
    assert "1" not in dropped and "2" not in dropped and "3" not in dropped and "4" not in dropped
    assert dropped == ["5"]                       # 7 unpinned x 4000 > 25000: one goes
    rest = [i for i in ids if i not in {"1", "2", "3"}]
    assert sum(cache.has(i) for i in rest) * SIZE <= 25_000


def test_free_space_floor_evicts_even_under_budget(env):
    store, cache, disk, t = env
    disk.used_elsewhere = 75_000                 # little room left on /data
    put(cache, ["1", "2", "3"], t)               # 12000 < budget, but free = 13000 - ...
    cache.evict(need=SIZE)
    n, size = store.cache_total()
    assert disk(None).free - SIZE >= 10_000
    assert n < 3


def test_pinned_downloads_stop_near_the_limit(env):
    store, cache, disk, t = env
    assert cache.room_for_pinned()
    disk.used_elsewhere = 100_000 - 10_000 - SIZE + 1
    assert not cache.room_for_pinned()


def test_parts_are_cleaned_and_lost_files_forgotten(env):
    store, cache, disk, t = env
    cache.part("9").write_bytes(b"half")
    put(cache, ["1"], t)
    assert cache.clean_parts() == 1
    cache.path("1").unlink()
    assert not cache.has("1")
    assert store.cache_total() == (0, 0)


def test_store_lists_keep_pins_and_order(tmp_path):
    s = Store(tmp_path / "y.db")
    s.put_tracks([ytrack(n) for n in range(1, 8)])
    s.set_playlists([YPlaylist(3, "В дорогу", 2, 5), YPlaylist(7, "Ночное", 1, 2)])
    s.set_playlist_tracks(3, 5, ["4", "5"])
    s.set_pinned(3, True)
    s.set_playlists([YPlaylist(7, "Ночное", 1, 3), YPlaylist(3, "В дорогу!", 2, 6)])
    lists = s.playlists()
    assert [p["kind"] for p in lists] == [7, 3]
    assert lists[1]["pinned"] and lists[1]["title"] == "В дорогу!"
    assert s.stale_playlists() == [7, 3]         # new revisions on the server
    assert [t.id for t in s.playlist_tracks(3)] == ["4", "5"]
    s.set_playlists([YPlaylist(7, "Ночное", 1, 3)])
    assert s.playlist_tracks(3) == [] and s.playlist(3) is None

    s.set_likes(["2", "1"])
    s.set_liked("6", True)
    assert s.like_ids() == ["6", "2", "1"]
    s.set_liked("2", False)
    assert [t.id for t in s.liked_tracks()] == ["6", "1"]


def test_pinned_ids_likes_first_without_duplicates(tmp_path):
    s = Store(tmp_path / "y.db")
    s.set_likes(["2", "1"])
    s.set_playlists([YPlaylist(3, "a", 3)])
    s.set_playlist_tracks(3, 1, ["1", "9", "8"])
    assert s.pinned_ids() == ["2", "1"]
    s.set_pinned(3, True)
    assert s.pinned_ids() == ["2", "1", "9", "8"]


def test_outbox_in_order(tmp_path):
    s = Store(tmp_path / "y.db")
    s.outbox_add("like", {"track": "1:10"}, 1.0)
    s.outbox_add("feedback", {"event": "skip", "track": "2:10"}, 2.0)
    items = s.outbox()
    assert [k for _, k, _ in items] == ["like", "feedback"]
    assert items[1][2]["event"] == "skip"
    s.outbox_done([items[0][0]])
    assert s.outbox_count() == 1
