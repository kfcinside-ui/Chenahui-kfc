"""install.sh: the dry run on a copy of the boot partition, and that it installs
every system file the repository has."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_system_config import CMDLINE, CONFIG

PLAYER = Path(__file__).resolve().parents[1]
INSTALL = PLAYER / "install.sh"


@pytest.fixture
def boot(tmp_path):
    b = tmp_path / "boot"
    b.mkdir()
    (b / "config.txt").write_text(CONFIG)
    (b / "cmdline.txt").write_text(CMDLINE)
    return b


def dry(boot, phase):
    env = dict(os.environ, PP_BOOT=str(boot))
    return subprocess.run(["bash", str(INSTALL), "--dry-run", "--phase", str(phase)],
                          capture_output=True, text=True, env=env, timeout=60)


def test_phase_one_preview(boot):
    r = dry(boot, 1)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "apt-get install -y --no-install-recommends libmpv2" in out
    assert "useradd -M -d /data -s /bin/bash -U -c Pocket\\ player player" in out
    assert "install /etc/initramfs-tools/hooks/pocketplayer-repart (0755)" in out
    assert "config.txt: would change" in out and "cmdline.txt" not in out.split("== Repartitioning")[1]
    assert "update-initramfs -u -k all" in out
    assert (boot / "config.txt").read_text() == CONFIG and sorted(p.name for p in boot.iterdir()) == [
        "cmdline.txt", "config.txt"]


def test_phase_two_preview(boot):
    r = dry(boot, 2)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    for line in ("install /sbin/overlay-init (0755)", "install /etc/systemd/system/player.service (0644)",
                 "install /etc/sudoers.d/pocketplayer (0440)", "systemctl enable systemd-networkd.service",
                 "ln -sfn /run/pocketplayer/wpa.conf /etc/wpa_supplicant/wpa_supplicant-wlan0.conf",
                 "add to /etc/fstab: PARTUUID=", "cmdline.txt: would change"):
        assert line in out, line
    masked = next(line for line in out.splitlines() if "systemctl mask" in line)
    for unit in ("NetworkManager.service", "bluetooth.service", "getty@tty1.service", "systemd-rfkill.service"):
        assert unit in masked
    assert "player.service" not in masked and "ssh.service" not in masked
    assert (boot / "config.txt").read_text() == CONFIG and (boot / "cmdline.txt").read_text() == CMDLINE


def test_bad_options():
    assert subprocess.run(["bash", str(INSTALL), "--phase", "3"], capture_output=True).returncode == 64
    assert subprocess.run(["bash", str(INSTALL), "--frobnicate"], capture_output=True).returncode == 64


def test_every_system_file_is_installed_and_exists():
    text = INSTALL.read_text()
    used = set(re.findall(r'"\$SYS/([^"$]+)"', text))
    for rel in used:
        assert (PLAYER / "system" / rel).is_file(), rel
    units = {f"units/{f.name}" for f in (PLAYER / "system" / "units").glob("*.service")}
    sbin = {f"sbin/{f}" for f in re.findall(r"for f in (player-sys[^;]*);", text)[0].split()}
    shipped = {str(p.relative_to(PLAYER / "system")) for p in (PLAYER / "system").rglob("*")
               if p.is_file() and "__pycache__" not in p.parts}
    assert shipped <= used | units | sbin, shipped - used - units - sbin


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_shellcheck_install():
    r = subprocess.run(["shellcheck", str(INSTALL)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
