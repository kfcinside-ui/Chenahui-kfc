"""The Yandex service on a fake client: bursts, no network, timeouts, a bad token, the outbox."""

import pytest
from yfakes import Disk, FakeYandex, ytrack

from pocketplayer.config import Config
from pocketplayer.events import DownloadReady, NetState, WaveTracks, YandexData, YandexError
from pocketplayer.hal.headless import FakeSystem
from pocketplayer.yandex.client import RejectedError
from pocketplayer.yandex.service import YandexService


class Svc:
    def __init__(self, tmp_path, min_free_gb=0.1):
        self.cfg = Config(data_dir=tmp_path)
        self.cfg.ensure_dirs()
        self.cfg.yandex.min_free_gb = min_free_gb
        self.sys = FakeSystem()
        self.events = []
        self.t = 0.0
        self.fake = FakeYandex()
        self.disk = Disk(self.cfg.cache_dir / "yandex", total=10**9, used_elsewhere=10**8)
        self.s = YandexService(self.cfg, self.sys, self.events.append, clock=lambda: self.t,
                               client=self.fake, wall=lambda: 1.7e9 + self.t, disk=self.disk)
        self.s.open()
        self.store = self.s.store

    def run(self, seconds, dt=0.5):
        end = self.t + seconds
        while self.t < end - 1e-9:
            self.t += dt
            for _ in range(200):
                if not self.s.step(self.t):
                    break

    def of(self, cls):
        return [e for e in self.events if isinstance(e, cls)]

    def wifi(self):
        return [c[1] for c in self.sys.calls if c[0] == "wifi"]


@pytest.fixture
def svc(tmp_path):
    return Svc(tmp_path)


def test_a_burst_fetches_then_switches_off(svc):
    svc.store.put_tracks([ytrack(5)])
    svc.s.want_download("5", urgent=True)
    svc.run(2)
    assert svc.wifi() == [True] and ("timesync",) in svc.sys.calls
    assert svc.of(NetState) == [NetState(True)]
    assert svc.of(DownloadReady) == [DownloadReady("5", True)]
    assert svc.s.cache.has("5") and svc.s.cache.path("5").stat().st_size == svc.fake.size
    assert (svc.cfg.cache_dir / "covers" / "y1001.jpg").is_file()
    svc.run(25)
    assert svc.wifi() == [True, False] and not svc.s.radio


def test_no_network_backs_off_and_answers_everyone(svc):
    svc.sys.connect_ok = False
    svc.s.want_download("5", urgent=True)
    svc.s.want_wave(None, [])
    svc.run(21)
    assert svc.of(NetState) == [NetState(False)]
    assert DownloadReady("5", False) in svc.events and WaveTracks(ok=False) in svc.events
    assert svc.wifi() == [True, False]
    assert svc.s.offline()
    svc.s.want_download("6")                          # not urgent: waits for the backoff
    svc.run(30)
    assert svc.wifi() == [True, False]
    svc.s.want_download("7", urgent=True)             # the user picked it: try now
    svc.run(1)
    assert svc.wifi() == [True, False, True]


@pytest.mark.parametrize("mode", ["net", "timeout"])
def test_trouble_mid_burst_goes_offline_without_crashing(svc, mode):
    svc.fake.mode = mode
    svc.s.want_download("5", urgent=True)
    svc.s.want_download("6")
    svc.run(3)
    assert svc.of(NetState) == [NetState(True), NetState(False)]
    assert set(svc.of(DownloadReady)) == {DownloadReady("5", False), DownloadReady("6", False)}
    assert svc.wifi() == [True, False] and svc.s.offline()
    svc.fake.mode = "ok"
    svc.t += 61
    svc.s.want_download("5", urgent=True)
    svc.run(2)
    assert DownloadReady("5", True) in svc.events


def test_bad_token_turns_yandex_off(svc):
    svc.fake.mode = "token"
    svc.s.want_download("5", urgent=True)
    svc.run(2)
    assert svc.of(YandexError) == [YandexError("token")]
    assert DownloadReady("5", False) in svc.events
    assert not svc.s.enabled and svc.wifi() == [True, False]
    svc.s.want_download("6", urgent=True)
    svc.s.want_meta(force=True)
    svc.run(30)
    assert svc.wifi() == [True, False]


def test_no_token_means_no_yandex(tmp_path):
    cfg = Config(data_dir=tmp_path)
    cfg.ensure_dirs()
    sys_ = FakeSystem()
    s = YandexService(cfg, sys_, lambda e: None, clock=lambda: 0.0)
    assert not s.enabled and s.disabled == "no_token"
    s.want_download("5", urgent=True)
    s.open()
    assert s.step(1.0) is False and sys_.calls == []


def test_outbox_goes_first_and_in_order(svc):
    svc.store.outbox_add("like", {"track": "1:10"}, 1)
    svc.store.outbox_add("feedback", {"session": "s", "event": "skip", "track": "2:10", "played": 12}, 2)
    svc.store.outbox_add("unlike", {"track": "3:10"}, 3)
    svc.s.want_meta(force=True)
    svc.run(3)
    sent = [c for c in svc.fake.calls if c[0] in ("like", "feedback", "likes")]
    assert sent == [("like", "1:10", True), ("feedback", "skip", "2:10"), ("like", "3:10", False), ("likes",)]
    assert svc.store.outbox_count() == 0


def test_rejected_outbox_items_are_dropped(svc):
    def feedback(p):
        raise RejectedError("unknown session")
    svc.fake.feedback = feedback
    svc.store.outbox_add("feedback", {"session": "old", "event": "trackStarted", "track": "2:10"}, 1)
    svc.store.outbox_add("like", {"track": "1:10"}, 2)
    svc.run(3)
    assert svc.store.outbox_count() == 0 and ("like", "1:10", True) in svc.fake.calls


def test_outbox_alone_switches_wifi_on_rarely(svc):
    svc.store.outbox_add("like", {"track": "1:10"}, 1)
    svc.run(30)
    assert svc.wifi() == [True, False]
    svc.store.outbox_add("like", {"track": "2:10"}, 2)
    svc.run(600)
    assert svc.wifi() == [True, False] and svc.store.outbox_count() == 1
    svc.run(400)                                       # 15 min after the last send
    assert svc.wifi() == [True, False, True, False] and svc.store.outbox_count() == 0


def test_wave_batches(svc):
    svc.s.want_wave(None, [])
    svc.run(2)
    w = svc.of(WaveTracks)[0]
    assert w.ok and w.session_id == "s1" and [t.id for t in w.tracks] == ["30", "31", "32", "33", "34"]
    assert svc.store.track("31") is not None
    svc.s.want_wave("s1", ["30", "31"])
    svc.run(1)
    assert ("wave", "s1", ("30", "31")) in svc.fake.calls


def test_meta_and_pinned_playlists(svc):
    svc.s.want_meta(force=True)
    svc.run(2)
    assert YandexData("meta") in svc.events
    assert svc.store.like_ids() == ["3", "2", "1"] and len(svc.store.liked_tracks()) == 3
    assert [p["kind"] for p in svc.store.playlists()] == [3, 7]
    assert svc.store.playlist_tracks(3) == []                 # not opened, not pinned
    svc.s.want_playlist(3)
    svc.run(1)
    assert [t.id for t in svc.store.playlist_tracks(3)] == ["10", "11", "12", "13"]
    svc.store.set_pinned(7, True)
    svc.s.want_meta(force=True)
    svc.run(1)
    assert [t.id for t in svc.store.playlist_tracks(7)] == ["20", "21", "22"]


def test_meta_is_not_refetched_within_the_hour(svc):
    svc.s.want_meta(force=True)
    svc.run(2)
    n = svc.fake.calls.count(("likes",))
    svc.s.want_meta()
    svc.run(2)
    assert svc.fake.calls.count(("likes",)) == n


def test_pinned_sync_only_while_charging(svc):
    svc.s.want_meta(force=True)
    svc.run(30)
    assert svc.store.cache_total()[0] == 0
    svc.s.set_charging(True)
    svc.run(5)
    assert all(svc.s.cache.has(i) for i in ("1", "2", "3"))
    assert YandexData("pinned") in svc.events
    svc.run(25)
    assert svc.wifi()[-1] is False


def test_low_space_stops_pinned_sync(tmp_path):
    svc = Svc(tmp_path, min_free_gb=0.895)          # free 0.9 GB minus one track < 0.895 GB
    svc.s.want_meta(force=True)
    svc.run(30)
    svc.s.set_charging(True)
    svc.run(5)
    assert svc.store.cache_total()[0] == 0
    assert svc.store.meta("low_space") == "1" and YandexData("pinned") in svc.events
