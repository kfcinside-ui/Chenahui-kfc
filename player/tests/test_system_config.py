"""config.txt / cmdline.txt (bootcfg.py) and wifi.conf (wificonf.py)."""

import importlib.util
import os
import stat
import subprocess
import sys

import pytest
from sysstubs import SYSTEM


def load(name):
    spec = importlib.util.spec_from_file_location(name, SYSTEM / "lib" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bootcfg = load("bootcfg")
wificonf = load("wificonf")

# What Raspberry Pi OS Lite (Bookworm) ships, shortened.
CONFIG = """\
# For more options and information see
# http://rptl.io/configtxt
#dtparam=i2c_arm=on
#dtparam=spi=on

# Enable audio (loads snd_bcm2835)
dtparam=audio=on

camera_auto_detect=1
display_auto_detect=1
auto_initramfs=1

# Enable DRM VC4 V3D driver
dtoverlay=vc4-kms-v3d
max_framebuffers=2
disable_fw_kms_setup=1
arm_64bit=1
disable_overscan=1
arm_boost=1

[cm4]
otg_mode=1

[all]
"""

CMDLINE = ("console=serial0,115200 console=tty1 root=PARTUUID=1234abcd-02 rootfstype=ext4 "
           "fsck.repair=yes rootwait quiet splash plymouth.ignore-serial-consoles "
           "cfg80211.ieee80211_regdom=RU\n")


def test_config_block_and_conflicts():
    out = bootcfg.apply_config(CONFIG, initramfs=True)
    lines = out.splitlines()
    for spec in ("dtparam=i2c_arm=on", "dtparam=spi=on", "dtparam=audio=off", "dtoverlay=hifiberry-dac",
                 "dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=22,i2c_gpio_scl=23"):
        assert lines.count(spec) == 1, spec
    i = lines.index(bootcfg.BEGIN)
    assert lines[i + 1] == "[all]" and lines[-1] == bootcfg.END
    assert "auto_initramfs=1" in lines[i:]
    for old in ("dtparam=audio=on", "camera_auto_detect=1", "display_auto_detect=1", "auto_initramfs=1",
                "dtoverlay=vc4-kms-v3d", "arm_boost=1"):
        assert bootcfg.MARK + old in lines, old              # commented, not deleted
    assert "#dtparam=i2c_arm=on" in lines and "otg_mode=1" in lines and "arm_64bit=1" in lines


def test_config_is_idempotent_and_phase_two_turns_initramfs_off():
    one = bootcfg.apply_config(CONFIG, initramfs=True)
    assert bootcfg.apply_config(one, initramfs=True) == one
    two = bootcfg.apply_config(one, initramfs=False)
    assert bootcfg.apply_config(two, initramfs=False) == two
    assert two.count(bootcfg.BEGIN) == 1 and two.count("[all]") == 2
    assert "auto_initramfs=0" in two and "\nauto_initramfs=1" not in two
    assert two.count(bootcfg.MARK + bootcfg.MARK) == 0       # no double marks


def test_config_with_crlf_from_windows():
    out = bootcfg.apply_config(CONFIG.replace("\n", "\r\n"), initramfs=False)
    assert "\r" not in out and bootcfg.MARK + "dtparam=audio=on" in out


def test_cmdline():
    out = bootcfg.apply_cmdline(CMDLINE, overlay=True)
    assert out == ("console=serial0,115200 root=PARTUUID=1234abcd-02 rootfstype=ext4 fsck.repair=yes "
                   "rootwait cfg80211.ieee80211_regdom=RU ro quiet loglevel=3 init=/sbin/overlay-init\n")
    assert bootcfg.apply_cmdline(out, overlay=True) == out
    plain = bootcfg.apply_cmdline(out, overlay=False)
    assert "init=" not in plain and " ro " in plain
    assert bootcfg.apply_cmdline("root=PARTUUID=ab-02 rw\n", overlay=False).startswith("console=serial0,115200 ")


def test_bootcfg_cli(tmp_path):
    (tmp_path / "config.txt").write_text(CONFIG)
    (tmp_path / "cmdline.txt").write_text(CMDLINE)
    cli = [sys.executable, str(SYSTEM / "lib" / "bootcfg.py"), str(tmp_path)]
    r = subprocess.run(cli + ["2", "--dry-run"], capture_output=True, text=True)
    assert "would change" in r.stdout and (tmp_path / "config.txt").read_text() == CONFIG
    subprocess.run(cli + ["1"], check=True, capture_output=True)
    assert (tmp_path / "cmdline.txt").read_text() == CMDLINE          # phase 1: config.txt only
    subprocess.run(cli + ["2"], check=True, capture_output=True)
    assert "init=/sbin/overlay-init" in (tmp_path / "cmdline.txt").read_text()
    assert (tmp_path / "config.txt.pocketplayer-orig").read_text() == CONFIG     # the first original
    r = subprocess.run(cli + ["2"], capture_output=True, text=True)
    assert r.stdout.count("already set") == 2
    assert subprocess.run(cli + ["3"], capture_output=True).returncode == 64
    subprocess.run(cli + ["2", "--keep-initramfs"], check=True, capture_output=True)
    assert "auto_initramfs=1" in (tmp_path / "config.txt").read_text().split(bootcfg.BEGIN)[1]


# -- wifi.conf ------------------------------------------------------------------------------

def test_psk_matches_the_802_11i_test_vector():
    assert wificonf.psk(b"IEEE", "password") == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    raw = "AB" * 32
    assert wificonf.psk(b"x", raw) == raw.lower()            # a ready 64-hex key is used as is


def test_notepad_file_with_quotes_and_cyrillic(tmp_path):
    text = 'country = "ru"\r\n\r\n[[network]]\r\nname = "Дом \\"5G\\""\r\npassword = "пароль с пробелом"\r\n'
    f = tmp_path / "wifi.conf"
    f.write_bytes(b"\xef\xbb\xbf" + text.encode())
    country, nets = wificonf.parse(wificonf.read_text(f))
    assert country == "RU" and nets[0]["ssid"] == 'Дом "5G"'.encode()
    conf = wificonf.wpa_config(country, nets)
    assert "country=RU" in conf
    assert "ssid=" + nets[0]["ssid"].hex() in conf                         # hex: nothing to escape
    assert f"psk={wificonf.psk(nets[0]['ssid'], 'пароль с пробелом')}" in conf
    assert '"' not in conf.split("country=RU")[1]


def test_open_hidden_and_priority():
    country, nets = wificonf.parse('[[network]]\nname = "Кафе"\n\n[[network]]\nname = "Дом"\n'
                                   'password = "12345678"\nhidden = true\n')
    conf = wificonf.wpa_config(country, nets)
    blocks = conf.split("network={")[1:]
    assert "key_mgmt=NONE" in blocks[0] and "priority=2" in blocks[0]
    assert "scan_ssid=1" in blocks[1] and "key_mgmt=WPA-PSK" in blocks[1] and "priority=1" in blocks[1]
    assert "country=" not in conf


@pytest.mark.parametrize("text, words", [
    ("", "нет ни одной сети"),
    ('[[network]]\npassword = "12345678"\n', "нет name"),
    ('[[network]]\nname = "a"\npassword = "short"\n', "от 8 до 63"),
    ('[[network]]\nname = "a"\npassword = 12345678\n', "в кавычках"),
    ('country = "Russia"\n[[network]]\nname = "a"\n', "двух букв"),
    ('[[network]]\nname = "' + "я" * 17 + '"\n', "32 байт"),
    ('[[network]]\nname = Дом\n', "не читается"),
])
def test_bad_files_say_why(text, words):
    with pytest.raises(wificonf.WifiConfError, match=words):
        wificonf.parse(text)


def test_wpa_cli_writes_a_private_file(tmp_path):
    (tmp_path / "wifi.conf").write_text('[[network]]\nname = "a"\npassword = "12345678"\n')
    out = tmp_path / "run" / "wpa.conf"
    out.parent.mkdir()
    cli = [sys.executable, str(SYSTEM / "lib" / "wificonf.py")]
    assert subprocess.run(cli + ["wpa", str(tmp_path / "wifi.conf"), str(out)]).returncode == 0
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600 and "psk=" in out.read_text()
    (tmp_path / "bad.conf").write_text("[[network]]\n")
    r = subprocess.run(cli + ["check", str(tmp_path / "bad.conf")], capture_output=True, text=True)
    assert r.returncode == 1 and r.stderr.startswith("wifi.conf: ")


def test_from_networkmanager(tmp_path):
    run = tmp_path / "run"                     # Trixie: netplan writes its profiles to /run
    run.mkdir()
    (run / "netplan-wlan0-Dom.nmconnection").write_text(
        "[connection]\nid=netplan\ntype=wifi\n\n[wifi]\nssid=Дом\n\n[wifi-security]\nkey-mgmt=wpa-psk\npsk=other\n")
    (run / "netplan-wlan0-Phone.nmconnection").write_text(
        "[connection]\nid=p\ntype=wifi\nautoconnect-priority=-5\n\n[wifi]\nssid=Телефон\n\n"
        "[wifi-security]\nkey-mgmt=wpa-psk\npsk-flags=1\n")
    (tmp_path / "preconfigured.nmconnection").write_text(
        "[connection]\nid=preconfigured\ntype=wifi\n\n[wifi]\nmode=infrastructure\nssid=Дом\nhidden=true\n\n"
        "[wifi-security]\nkey-mgmt=wpa-psk\npsk=pa\"ss word\n")
    (tmp_path / "wired.nmconnection").write_text("[connection]\nid=w\ntype=ethernet\n")
    text = wificonf.from_nm([tmp_path, run], "ru")
    country, nets = wificonf.parse(text)
    assert country == "RU"
    assert nets == [{"ssid": "Дом".encode(), "password": 'pa"ss word', "hidden": True},      # first one wins
                    {"ssid": "Телефон".encode(), "password": "", "hidden": False}]
    assert 'password = ""    # пароль не нашёлся: впиши его' in text
    empty = wificonf.from_nm([tmp_path / "nothing"])
    assert 'name = "Имя сети"' in empty
    cli = subprocess.run([sys.executable, str(SYSTEM / "lib" / "wificonf.py"), "from-nm", "", str(run)],
                         capture_output=True, text=True, check=True)
    assert '# country = "RU"' in cli.stdout and 'name = "Дом"' in cli.stdout
