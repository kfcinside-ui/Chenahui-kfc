"""--check-yandex: a quick, honest answer about the token."""

from yfakes import FakeYandex

from pocketplayer.config import Config
from pocketplayer.hal.headless import FakeSystem
from pocketplayer.yandex.check import run


class Ticker:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def check(tmp_path, fake=None, system=None, token=""):
    cfg = Config(data_dir=tmp_path)
    cfg.yandex.token = token
    lines = []
    t = Ticker()
    code = run(cfg, system, fake, out=lines.append, sleep=t.sleep, clock=t)
    return code, lines, cfg


def test_works_and_cleans_up(tmp_path):
    fake = FakeYandex(named=True)
    code, lines, cfg = check(tmp_path, fake)
    assert code == 0
    assert lines[0] == "Токен подходит. Лайков: 3, плейлистов: 2."
    assert lines[-1].startswith("Скачал «") and lines[-1].endswith("Всё работает.")
    assert ("download", "3") in fake.calls
    assert list(cfg.cache_dir.iterdir()) == []                  # the test track is gone


def test_no_token(tmp_path):
    code, lines, _ = check(tmp_path)
    assert code == 2 and "Нет токена" in lines[0]


def test_bad_token_and_no_network(tmp_path):
    fake = FakeYandex()
    fake.mode = "token"
    assert check(tmp_path, fake)[1] == ["Токен не подходит: проверь [yandex] token в player.toml."]
    fake.mode = "net"
    code, lines, _ = check(tmp_path, fake)
    assert code == 1 and lines[0].startswith("Нет связи с Яндексом")


def test_never_prints_the_token(tmp_path):
    fake = FakeYandex()
    fake.mode = "token"
    _, lines, _ = check(tmp_path, fake, token="y0_secret-token-value")
    assert not any("secret" in line for line in lines)


def test_turns_wifi_on_for_the_check_and_off_again(tmp_path):
    sys_ = FakeSystem()
    code, _, _ = check(tmp_path, FakeYandex(), sys_)
    assert code == 0
    assert [c for c in sys_.calls if c[0] == "wifi"] == [("wifi", True), ("wifi", False)]
    assert ("timesync",) in sys_.calls


def test_leaves_wifi_alone_if_it_was_on(tmp_path):
    sys_ = FakeSystem()
    sys_.wifi(True)
    sys_.calls.clear()
    check(tmp_path, FakeYandex(), sys_)
    assert not [c for c in sys_.calls if c[0] == "wifi"]


def test_no_wifi(tmp_path):
    sys_ = FakeSystem()
    sys_.connect_ok = False
    code, lines, _ = check(tmp_path, FakeYandex(), sys_)
    assert code == 1 and lines[-1] == "Нет Wi-Fi: проверь wifi.conf."
    assert sys_.calls[-1] == ("wifi", False)
