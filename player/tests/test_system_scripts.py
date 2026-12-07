"""player-sys, player-early, player-rescue and overlay-init against stub commands,
plus shellcheck / bash -n on every script and systemd-analyze on the units."""

import getpass
import os
import shutil
import stat
import subprocess

import pytest
from sysstubs import SYSTEM, Stubs

WIFI = '[[network]]\nname = "Дом"\npassword = "12345678"\n'


@pytest.fixture
def stubs(tmp_path):
    s = Stubs(tmp_path)
    for name in ("systemctl", "rfkill", "networkctl", "ip", "sync", "mount", "sleep"):
        s.add(name)
    return s


# -- player-sys ------------------------------------------------------------------------------

def sys_env(tmp_path):
    return {"PLAYER_SYS_DATA": str(tmp_path / "data"), "PLAYER_SYS_RUN": str(tmp_path / "run"),
            "PLAYER_SYS_LIB": str(SYSTEM / "lib")}


@pytest.fixture
def psys(tmp_path, stubs):
    (tmp_path / "data" / "config").mkdir(parents=True)
    script = stubs.script("sbin/player-sys", tmp_path / "player-sys")
    return lambda *a: stubs.run(script, *a, env=sys_env(tmp_path))


@pytest.mark.parametrize("args", [(), ("wifi-on", "x"), ("rm",), ("--help",), ("wifi-on;reboot",)])
def test_player_sys_takes_one_known_word(psys, stubs, args):
    assert psys(*args).returncode == 64 and stubs.calls() == []


def test_wifi_on_builds_the_config_and_starts_wpa(tmp_path, psys, stubs):
    (tmp_path / "data" / "config" / "wifi.conf").write_text(WIFI)
    assert psys("wifi-on").returncode == 0
    wpa = tmp_path / "run" / "wpa.conf"
    assert stat.S_IMODE(wpa.stat().st_mode) == 0o600 and "ssid=" + "Дом".encode().hex() in wpa.read_text()
    assert stubs.calls() == ["rfkill unblock wifi", "networkctl up wlan0",
                             "systemctl restart wpa_supplicant@wlan0.service"]


def test_wifi_on_with_a_bad_file_keeps_the_radio_off(tmp_path, psys, stubs):
    (tmp_path / "data" / "config" / "wifi.conf").write_text("[[network]]\n")
    r = psys("wifi-on")
    assert r.returncode == 2 and "not usable" in r.stderr and stubs.calls() == []


def test_wifi_off_ssh_and_time(psys, stubs):
    for word in ("wifi-off", "ssh-on", "ssh-off", "timesync", "poweroff", "reboot"):
        assert psys(word).returncode == 0
    assert stubs.calls() == [
        "systemctl stop wpa_supplicant@wlan0.service", "networkctl down wlan0", "rfkill block wifi",
        "systemctl start ssh.service", "systemctl stop ssh.socket ssh.service",
        "systemctl start --no-block systemd-timesyncd.service", "systemctl poweroff", "systemctl reboot"]


@pytest.mark.skipif(os.geteuid() != 0, reason="maint-on makes a root-owned folder")
def test_maintenance_flag(tmp_path, psys, stubs):
    flag = tmp_path / "data" / "system" / "maint"
    assert psys("maint-on").returncode == 0 and flag.exists()
    assert psys("maint-off").returncode == 0 and not flag.exists()
    assert stubs.calls() == ["sync", "systemctl reboot", "sync", "systemctl reboot"]


# -- player-early ----------------------------------------------------------------------------

@pytest.fixture
def early(tmp_path, stubs):
    stubs.add("date", 'case "$1" in -s) ;; *) exec /bin/date "$@" ;; esac')
    helper = tmp_path / "helper"
    helper.write_text(f'#!/bin/sh\necho "player-sys $*" >> "{stubs.log}"\n')
    helper.chmod(0o755)
    for d in ("data/state", "boot"):
        (tmp_path / d).mkdir(parents=True)
    script = stubs.script("sbin/player-early", tmp_path / "player-early")
    env = {"PLAYER_SYS_DATA": str(tmp_path / "data"), "PLAYER_SYS_BOOT": str(tmp_path / "boot"),
           "PLAYER_SYS_LIB": str(SYSTEM / "lib"), "PLAYER_SYS_HELPER": str(helper),
           "PLAYER_SYS_OWNER": getpass.getuser()}
    return lambda: stubs.run(script, env=env)


def test_early_restores_the_clock_only_forward(tmp_path, early, stubs):
    clock = tmp_path / "data" / "state" / "clock"
    clock.write_text("4102444800")                          # 2100-01-01: ahead of now
    assert early().returncode == 0
    assert "date -s @4102444800" in stubs.calls() and "rfkill block wifi" in stubs.calls()
    stubs.log.write_text("")
    clock.write_text("946684800")                           # 2000: behind, keep the clock
    early()
    assert not [c for c in stubs.calls() if c.startswith("date -s")]


def test_early_moves_files_from_the_boot_partition(tmp_path, early, stubs):
    boot = tmp_path / "boot"
    (boot / "wifi.conf").write_bytes(b"\xef\xbb\xbf" + WIFI.replace("\n", "\r\n").encode())
    (boot / "player.toml").write_text('[yandex]\ntoken = "y0_abc"\n')
    (boot / "authorized_keys").write_text("ssh-ed25519 AAAAC3Nza me@pc\n")
    (boot / "pocketplayer-error.txt").write_text("old problem")
    assert early().returncode == 0
    cfg = tmp_path / "data" / "config"
    assert (cfg / "wifi.conf").read_text() == WIFI                     # BOM and CRLF gone
    assert stat.S_IMODE((cfg / "player.toml").stat().st_mode) == 0o600
    assert sorted(p.name for p in boot.iterdir()) == []                # all moved, old error gone
    calls = stubs.calls()
    assert calls.index(f"mount -o remount,rw {boot}") < calls.index(f"mount -o remount,ro {boot}")


def test_early_leaves_a_bad_file_and_says_why(tmp_path, early, stubs):
    boot = tmp_path / "boot"
    (boot / "wifi.conf").write_text('[[network]]\nname = "Дом"\npassword = "123"\n')
    (boot / "authorized_keys").write_text("not a key\n")
    (boot / "player.toml").write_text('[audio]\nmax_volume = 80\n')
    early()
    err = (boot / "pocketplayer-error.txt").read_text()
    assert "wifi.conf: " in err and "от 8 до 63" in err and "authorized_keys: ни одного ключа" in err
    assert (boot / "wifi.conf").exists() and not (boot / "player.toml").exists()
    assert not (tmp_path / "data" / "config" / "wifi.conf").exists()


def test_early_without_files_does_not_touch_the_boot_partition(early, stubs):
    early()
    assert not [c for c in stubs.calls() if c.startswith("mount")]
    assert not [c for c in stubs.calls() if c.startswith("player-sys")]


def test_early_maintenance_boot_turns_on_wifi_and_ssh(tmp_path, early, stubs):
    (tmp_path / "data" / "system").mkdir()
    (tmp_path / "data" / "system" / "maint").write_text("")
    early()
    assert stubs.calls()[-2:] == ["player-sys wifi-on", "player-sys ssh-on"]


# -- player-rescue ---------------------------------------------------------------------------

@pytest.fixture
def rescue(tmp_path, stubs):
    app = tmp_path / "data" / "app"
    for d in ("src", "prev"):
        (app / d).mkdir(parents=True)
        (app / d / "version").write_text(d)
    script = stubs.script("sbin/player-rescue", tmp_path / "player-rescue")
    env = {"PLAYER_SYS_DATA": str(tmp_path / "data"), "PLAYER_RESCUE_WAIT": "0"}
    return app, lambda: stubs.run(script, env=env)


def test_rescue_rolls_back_a_fresh_update(rescue, stubs):
    app, run = rescue
    (app / "src" / ".fresh").write_text("")
    (app / "broken-old").mkdir()
    assert run().returncode == 0
    assert (app / "src" / "version").read_text() == "prev" and not (app / "prev").exists()
    broken = [p for p in app.iterdir() if p.name.startswith("broken-")]
    assert len(broken) == 1 and (broken[0] / "version").read_text() == "src"
    assert not (app / "src" / ".fresh").exists() and (app / "rolled-back").exists()
    assert stubs.calls() == ["systemctl reset-failed player.service", "systemctl start --no-block player.service"]


def test_rescue_without_a_fresh_update_waits_and_retries(rescue, stubs):
    app, run = rescue
    run()
    assert (app / "src" / "version").read_text() == "src" and not (app / "rolled-back").exists()
    assert stubs.calls() == ["sleep 0", "systemctl reset-failed player.service",
                             "systemctl start --no-block player.service"]


def test_rescue_ignores_a_linked_prev(rescue, tmp_path, stubs):
    app, run = rescue
    (app / "src" / ".fresh").write_text("")
    shutil.rmtree(app / "prev")
    (app / "prev").symlink_to(tmp_path)
    run()
    assert (app / "src" / "version").read_text() == "src"


# -- overlay-init ----------------------------------------------------------------------------

@pytest.fixture
def overlay(tmp_path, stubs):
    root = tmp_path / "root"
    for d in ("proc", "dev", "sbin", "mnt/lower/etc", "mnt/newroot/etc"):
        (root / d).mkdir(parents=True)
    (root / "dev" / "null").write_text("")
    (root / "sbin" / "init").write_text(f'#!/bin/sh\necho "init" >> "{stubs.log}"\n')
    (root / "sbin" / "init").chmod(0o755)
    (root / "proc" / "cmdline").write_text("console=serial0,115200 root=PARTUUID=1234abcd-02 rootwait ro "
                                           "init=/sbin/overlay-init\n")
    (root / "mnt" / "lower" / "etc" / "fstab").write_text(
        "proc            /proc           proc    defaults          0       0\n"
        "PARTUUID=1234abcd-01  /boot/firmware  vfat    defaults          0       2\n"
        "PARTUUID=1234abcd-02  /               ext4    defaults,noatime  0       1\n"
        "PARTUUID=1234abcd-03  /data           ext4    noatime,commit=60  0       2\n")
    stubs.add("findfs", 'case "$1" in *-02) echo /dev/mmcblk0p2 ;; *-03) echo /dev/mmcblk0p3 ;; *) exit 1 ;; esac')
    for name in ("umount", "pivot_root", "chroot"):
        stubs.add(name)
    script = stubs.script("sbin/overlay-init", tmp_path / "overlay-init")
    return root, lambda: stubs.run(script, env={"OI_PREFIX": str(root)}, shell="sh")


def test_overlay_goes_up(overlay, stubs):
    root, run = overlay
    assert run().returncode == 0
    calls = stubs.calls()
    m = f"{root}/mnt"
    assert f"mount -t ext4 -o ro /dev/mmcblk0p2 {m}/lower" in calls
    assert f"mount -t tmpfs -o size=64m,mode=0755 root-rw {m}/rw" in calls
    assert (f"mount -t overlay -o lowerdir={m}/lower,upperdir={m}/rw/upper,workdir={m}/rw/work "
            f"overlay {m}/newroot") in calls
    assert "pivot_root . mnt" in calls
    chroot = stubs.log.read_text().split("chroot . /bin/sh -c ", 1)[1]
    assert "mount --move /mnt/mnt/lower /media/root-ro" in chroot
    assert chroot.rstrip().endswith("exec /sbin/init")
    assert "init" not in calls
    fstab = (root / "mnt" / "newroot" / "etc" / "fstab").read_text().splitlines()
    assert not [line for line in fstab if line.split()[1] == "/"]
    assert [line.split()[3] for line in fstab if line.split()[1] == "/boot/firmware"] == ["defaults,ro"]
    assert [line.split()[3] for line in fstab if line.split()[1] == "/data"] == ["noatime,commit=60"]


def test_maintenance_flag_boots_without_overlay(overlay, stubs):
    root, run = overlay
    (root / "mnt" / "data" / "system").mkdir(parents=True)
    (root / "mnt" / "data" / "system" / "maint").write_text("")
    run()
    calls = stubs.calls()
    assert f"mount -t ext4 -o ro,noload /dev/mmcblk0p3 {root}/mnt/data" in calls
    assert calls[-1] == "init" and not [c for c in calls if "overlay" in c]
    assert "maintenance flag" in (root / "dev" / "kmsg").read_text()


@pytest.mark.parametrize("change, why", [
    ("cmdline", "pp.nooverlay"),
    ("overlay-fails", "overlay mount failed"),
    ("no-root", "root not found"),
])
def test_any_trouble_means_a_plain_boot(overlay, stubs, change, why):
    root, run = overlay
    if change == "cmdline":
        (root / "proc" / "cmdline").write_text("root=PARTUUID=1234abcd-02 pp.nooverlay\n")
    elif change == "overlay-fails":
        stubs.add("mount", 'case "$*" in *overlay*) exit 32 ;; esac')
    else:
        stubs.add("findfs", "exit 1")
    run()
    assert stubs.calls()[-1] == "init" and "pivot_root . mnt" not in stubs.calls()
    assert why in (root / "dev" / "kmsg").read_text()


def test_no_data_partition_still_gets_the_overlay(overlay, stubs):
    root, run = overlay
    stubs.add("findfs", 'case "$1" in *-02) echo /dev/mmcblk0p2 ;; *) exit 1 ;; esac')
    run()
    assert "pivot_root . mnt" in stubs.calls() and "init" not in stubs.calls()
    assert not [c for c in stubs.calls() if "ro,noload" in c]


# -- lint ------------------------------------------------------------------------------------

SCRIPTS = {"sbin/player-sys": "bash", "sbin/player-early": "bash", "sbin/player-rescue": "bash",
           "sbin/overlay-init": "sh", "sbin/pp-repart": "sh", "initramfs/hooks/pocketplayer-repart": "sh",
           "initramfs/scripts/local-premount/pocketplayer-repart": "sh"}


@pytest.mark.parametrize("rel", sorted(SCRIPTS))
def test_scripts_parse_and_are_executable(rel):
    f = SYSTEM / rel
    assert os.access(f, os.X_OK), f"{rel} is not executable"
    assert subprocess.run([SCRIPTS[rel], "-n", str(f)], capture_output=True).returncode == 0


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
@pytest.mark.parametrize("rel", sorted(SCRIPTS))
def test_shellcheck(rel):
    r = subprocess.run(["shellcheck", "-s", SCRIPTS[rel], "-e", "SC1091", str(SYSTEM / rel)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="no systemd-analyze")
def test_units_verify(tmp_path):
    units = tmp_path / "etc" / "systemd" / "system"
    units.mkdir(parents=True)
    for f in (SYSTEM / "units").iterdir():
        shutil.copy(f, units)
    (units / "data.mount").write_text("[Mount]\nWhat=/dev/disk/by-label/data\nWhere=/data\n")
    for exe in ("usr/local/sbin/player-early", "usr/local/sbin/player-rescue", "data/app/venv/bin/python"):
        p = tmp_path / exe
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("#!/bin/sh\n")
        p.chmod(0o755)
    names = sorted(f.name for f in (SYSTEM / "units").iterdir())
    r = subprocess.run(["systemd-analyze", "verify", "--man=no", f"--root={tmp_path}", *names],
                       capture_output=True, text=True, env=dict(os.environ, SYSTEMD_LOG_LEVEL="notice"))
    assert r.returncode == 0 and r.stdout + r.stderr == "", r.stdout + r.stderr


def test_unit_essentials():
    unit = (SYSTEM / "units" / "player.service").read_text()
    for line in ("Type=notify", "WatchdogSec=15", "Restart=always", "MemoryMax=300M", "User=player",
                 "OnFailure=player-rescue.service", "DefaultDependencies=no", "Requires=data.mount"):
        assert line in unit.splitlines(), line
    assert "player ALL=(root) NOPASSWD: /usr/local/sbin/player-sys" in (SYSTEM / "conf" / "sudoers").read_text()


def test_ssh_file_on_the_boot_partition_asks_for_maintenance(tmp_path, early, stubs):
    (tmp_path / "boot" / "ssh").write_text("")
    early()
    assert stubs.calls()[-1] == "player-sys maint-on" and not (tmp_path / "boot" / "ssh").exists()
    (tmp_path / "data" / "system").mkdir()
    (tmp_path / "data" / "system" / "maint").write_text("")         # already there: no second reboot
    (tmp_path / "boot" / "ssh.txt").write_text("")
    stubs.log.write_text("")
    early()
    assert "player-sys maint-on" not in stubs.calls() and stubs.calls()[-1] == "player-sys ssh-on"
