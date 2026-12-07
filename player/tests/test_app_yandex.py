"""Yandex inside the whole app: menus, waiting for downloads, the wave, likes, upload mode.

The service runs in step with the fake clock (no thread) against FakeYandex.
"""

import pytest
from test_app_loop import Clock, Rig
from yfakes import Disk, FakeYandex

from pocketplayer.app import App
from pocketplayer.audio.fake import FakeAudio
from pocketplayer.config import Config
from pocketplayer.events import Btn
from pocketplayer.hal.headless import make_headless
from pocketplayer.ui.ymenus import BAD_TOKEN, NEED_TOKEN
from pocketplayer.yandex.hub import NO_NET, YA_LIKED


class YRig(Rig):
    def __init__(self, tmp_path, fake=None, clock=None):
        self.cfg = Config(data_dir=tmp_path)
        self.cfg.ensure_dirs()
        self.cfg.yandex.min_free_gb = 0.1
        self.hal = make_headless(self.cfg)
        self.clock = clock or Clock()
        self.fake = fake or FakeYandex()
        disk = Disk(self.cfg.cache_dir / "yandex", total=10**9, used_elsewhere=10**8)
        self.app = App(self.cfg, self.hal, self.clock,
                       audio_factory=lambda post: FakeAudio(post, self.clock),
                       cover_finder=lambda path: ((200, 40, 40), (40, 200, 200)),
                       yandex_client=self.fake, disk=disk, wall=lambda: 1.7e9 + self.clock.t)
        self.svc = self.app.yandex.service
        self.svc.open()
        self.app.hal.buttons.start(self.app._on_raw_button)
        self.app.boot()
        self.app.scanner.join(10)
        self.run(0.05)

    def run(self, seconds, dt=0.02):
        end = self.clock.t + seconds
        while self.clock.t < end - 1e-9:
            self.clock.t = round(self.clock.t + dt, 6)
            for _ in range(50):
                if not self.svc.step(self.clock.t):
                    break
            self.app.step(0)

    def labels(self):
        return [e.label for e in self.app.ui.stack[-1].node.entries()]

    def toast(self):
        o = self.app.ui.overlay
        return (o.title, o.sub) if o is not None and o.kind == "toast" else None

    def downloads(self):
        return [c[1] for c in self.fake.calls if c[0] == "download"]

    def outbox(self):
        return [(k, p.get("event"), p.get("track")) for _, k, p in self.app.yandex.store.outbox()]

    def wifi(self):
        return [c[1] for c in self.hal.system.calls if c[0] == "wifi"]


@pytest.fixture
def y(tmp_path):
    return YRig(tmp_path)


def test_root_menu_has_yandex_and_upload(y):
    y.press(Btn.MENU)
    names = y.labels()
    assert names.index("Яндекс") == names.index("Избранное") + 1
    assert names.index("Режим загрузки") == names.index("Выключить") - 1


def test_without_a_token_yandex_says_so(tmp_path):
    r = Rig(tmp_path)
    r.press(Btn.MENU)
    entry = [e for e in r.app.ui.stack[-1].node.entries() if e.label == "Яндекс"][0]
    assert entry.sub == "нужен токен"
    r.open_path("Яндекс")
    o = r.app.ui.overlay
    assert (o.title, o.sub, o.sub2) == NEED_TOKEN


def test_lists_arrive_and_a_liked_track_waits_then_plays(y):
    y.open_path("Яндекс")
    y.run(1)
    assert y.labels() == ["Моя волна", "Мне нравится", "Плейлисты"]
    y.open_path("Мне нравится")
    assert y.labels() == ["Песня 3", "Песня 2", "Песня 1"]
    entry = y.app.ui.stack[-1].node.entries()[1]
    assert entry.sub.startswith("не скачан")
    y.press(Btn.NEXT)
    p = y.app.player
    assert p.current.title == "Песня 3"
    y.app.step(0)
    if p.waiting:                                  # downloads in the same tick on a fast fake
        assert y.app.render(y.clock()).size == (128, 128)
    y.run(1)
    assert not p.waiting and p.playing
    assert y.downloads()[0] == "3" and set(y.downloads()) >= {"2", "1"}   # the next ones too
    assert y.app.yandex.cache.has("3")


def test_waiting_screen_says_loading(y):
    y.hal.system.connect_ok = False
    y.app.yandex.store.put_tracks([y.fake.catalog["5"]])
    y.app.yandex.play([y.fake.catalog["5"]], 0)
    y.run(0.2)
    assert y.app.player.waiting
    from pocketplayer.ui.screens import afisha as A
    p = y.app.player
    expect = A.now_playing(A.Now(p.current.title, p.current.artist, 0.0, p.duration, False,
                                 waiting="Загружаю…"), y.app.current_inks(), y.app.status(y.clock()))
    assert y.app.render(y.clock()).tobytes() == expect.tobytes()
    y.run(21)                                      # the network never comes: give up, say why
    assert not y.app.player.waiting
    assert y.toast() == ("Нет сети", "этот трек не скачан")


def test_like_on_a_yandex_track_goes_to_the_outbox(y):
    y.open_path("Яндекс")
    y.run(1)
    y.open_path("Плейлисты", "Ночное")
    y.run(1)
    y.press(Btn.NEXT)
    y.run(1)
    assert y.app.player.current.ref == "20"
    y.app.yandex.store.outbox_done([i for i, _, _ in y.app.yandex.store.outbox()])
    y.svc.burst.state = "off"                      # keep it queued: radio off for this check
    y.press(Btn.PLAY, hold=1.0)
    assert y.toast() == YA_LIKED
    assert y.app.yandex.store.is_liked("20")
    assert ("like", None, "20:1006") in y.outbox()


def test_pin_a_playlist(y):
    y.open_path("Яндекс")
    y.run(1)
    y.open_path("Плейлисты")
    y.press(Btn.PLAY, hold=1.0)
    assert y.toast() == ("Держу офлайн", "скачаю на зарядке")
    assert y.app.yandex.store.playlist(3)["pinned"]
    y.battery(60, crate=20)                       # charging: pinned tracks come down
    y.run(5, dt=0.05)
    assert all(y.app.yandex.cache.has(i) for i in ("10", "11", "12", "13", "1", "2", "3"))


def test_wave_plays_grows_and_reports(y):
    y.open_path("Яндекс", "Моя волна")
    assert y.toast() == ("Моя волна", "подключаюсь")
    y.run(2)
    p = y.app.player
    assert p.queue.linear and p.current.ref == "30" and p.playing
    for _ in range(3):
        y.press(Btn.NEXT)
        y.run(1)
    assert len(p.queue.items) >= 10                # asked for more as it ran short
    sent = [c for c in y.fake.calls if c[0] == "feedback"]
    assert ("feedback", "radioStarted", None) in sent
    assert ("feedback", "trackStarted", "30:1010") in sent
    assert ("feedback", "skip", "30:1010") in sent


def test_wave_without_network_plays_downloaded_then_comes_back(y):
    for t in ("1", "2", "3"):                      # some Yandex tracks are already here
        y.app.yandex.store.put_tracks([y.fake.catalog[t]])
        y.app.yandex.cache.part(t).write_bytes(b"x" * 100)
        y.app.yandex.cache.commit(t)
    y.hal.system.connect_ok = False
    y.open_path("Яндекс", "Моя волна")
    y.run(21)
    p = y.app.player
    assert y.toast() == NO_NET
    assert p.queue.linear and p.playing and p.current.ref in {"1", "2", "3"}
    assert y.app.yandex.wave.fallback
    y.hal.system.connect_ok = True
    y.run(61, dt=0.05)                             # backoff over; the next track asks again
    y.press(Btn.NEXT)
    y.run(2)
    assert not y.app.yandex.wave.fallback
    assert any(i.ref == "30" for i in p.queue.upcoming()) or p.current.ref == "30"


def test_bad_token_mid_use(y):
    y.fake.mode = "token"
    y.open_path("Яндекс", "Моя волна")
    y.run(1)
    assert y.toast() == BAD_TOKEN[:2]
    y.press(Btn.MENU)
    entry = [e for e in y.app.ui.stack[0].node.entries() if e.label == "Яндекс"][0]
    assert entry.sub == "токен не подходит"


def test_wave_survives_a_restart(tmp_path):
    y = YRig(tmp_path)
    y.open_path("Яндекс", "Моя волна")
    y.run(2)
    y.app.save(force=True)
    y.app.stop()
    y2 = YRig(tmp_path, fake=y.fake, clock=y.clock)
    assert y2.app.yandex.wave.active and y2.app.yandex.wave.session == "s1"
    assert y2.app.player.current.ref == "30" and y2.app.player.queue.linear


# -- upload mode -------------------------------------------------------------------------------

def test_upload_mode_enter_and_leave_by_button(y):
    y.open_path("Режим загрузки")
    sys_ = y.hal.system
    assert sys_.ssh_on and y.app.upload is not None and not y.app.ui.in_menu
    y.run(3)
    assert sys_.wifi_on and y.app.upload.phase(y.clock()) == "ready"
    assert y.app.status(y.clock()).wifi
    y.run(60)
    assert sys_.wifi_on                             # held on while in the mode
    y.press(Btn.BACK)                               # the screen slept: this press only wakes it
    assert y.app.upload is not None
    y.press(Btn.BACK)
    assert y.app.upload is None and not sys_.ssh_on
    assert y.toast()[0] in ("Ищу новые файлы", "Готово")        # rescan after copying
    y.run(25)
    assert not sys_.wifi_on                         # back to bursts: idle, so off


def test_upload_mode_leaves_by_itself_after_30_idle_minutes(y):
    y.open_path("Режим загрузки")
    y.run(2)
    y.hal.system.clients = 1                       # rsync is copying
    y.run(29 * 60, dt=1.0)
    y.hal.system.clients = 0
    y.run(29 * 60, dt=1.0)
    assert y.app.upload is not None
    y.run(62, dt=1.0)
    assert y.app.upload is None and not y.hal.system.ssh_on


def test_upload_mode_without_wifi(y):
    y.hal.system.connect_ok = False
    y.open_path("Режим загрузки")
    y.run(31)
    assert y.app.upload.phase(y.clock()) == "nowifi"
    assert y.app.ui.overlay is None
