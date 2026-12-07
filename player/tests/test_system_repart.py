"""pp-repart on a real card image (loop device with partitions). Needs root and
the partition tools; skipped otherwise, e.g. on a PC without sudo."""

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "system" / "sbin" / "pp-repart"
TOOLS = ("losetup", "sfdisk", "mke2fs", "e2fsck", "resize2fs", "dumpe2fs", "blockdev", "partx", "blkid")

pytestmark = pytest.mark.skipif(
    os.geteuid() != 0 or not all(shutil.which(t) for t in TOOLS),
    reason="needs root and util-linux/e2fsprogs to work on a loop device")


def sh(*cmd, check=True):
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def node(dev):
    for _ in range(30):
        if Path(dev).exists():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def card(tmp_path):
    """A 2.5 GB card: p1 FAT-ish (256 MB), p2 ext4 with files, disk id 0x1234abcd."""
    img = tmp_path / "card.img"
    sh("truncate", "-s", "2560M", str(img))
    layout = "label: dos\nlabel-id: 0x1234abcd\nstart=8192, size=524288, type=c\nstart=532480, type=83\n"
    subprocess.run(["sfdisk", "-q", str(img)], input=layout, text=True, check=True)
    try:
        loop = sh("losetup", "-fP", "--show", str(img)).stdout.strip()
    except subprocess.CalledProcessError as e:
        pytest.skip(f"no loop device: {e.stderr.strip()}")
    try:
        if not node(loop + "p2"):
            sh("partx", "-a", loop, check=False)
        if not node(loop + "p2"):
            pytest.skip("the kernel does not show loop partitions here")
        sh("mke2fs", "-t", "ext4", "-q", "-L", "rootfs", loop + "p2")
        mnt = tmp_path / "mnt"
        mnt.mkdir()
        sh("mount", loop + "p2", str(mnt))
        blob = os.urandom(1 << 20) * 64                    # 64 MiB
        (mnt / "blob").write_bytes(blob)
        (mnt / "etc").mkdir()
        (mnt / "etc" / "hostname").write_text("pocket\n")
        sh("umount", str(mnt))
        yield loop, mnt, hashlib.sha256(blob).hexdigest()
    finally:
        sh("umount", str(tmp_path / "mnt"), check=False)
        sh("losetup", "-d", loop, check=False)


def run(loop, mib):
    return subprocess.run(["sh", str(SCRIPT), loop, str(mib)], capture_output=True, text=True)


def table(loop):
    return sh("sfdisk", "--dump", loop).stdout


def assert_root_intact(loop, mnt, digest):
    assert sh("e2fsck", "-fn", loop + "p2", check=False).returncode == 0
    sh("mount", "-o", "ro", loop + "p2", str(mnt))
    try:
        assert hashlib.sha256((mnt / "blob").read_bytes()).hexdigest() == digest
        assert (mnt / "etc" / "hostname").read_text() == "pocket\n"
    finally:
        sh("umount", str(mnt))


def test_shrinks_root_and_makes_data(card):
    loop, mnt, digest = card
    r = run(loop, 1024)
    assert r.returncode == 0, r.stdout + r.stderr
    dump = table(loop)
    assert "label-id: 0x1234abcd" in dump                  # PARTUUIDs stay the same
    assert f"{loop}p2 : start=      532480, size=     2097152" in dump
    p3 = [line for line in dump.splitlines() if line.startswith(loop + "p3")]
    assert p3 and int(p3[0].split("start=")[1].split(",")[0]) % 8192 == 0
    assert sh("blkid", "-o", "value", "-s", "LABEL", loop + "p3").stdout.strip() == "data"
    assert sh("blkid", "-o", "value", "-s", "PARTUUID", loop + "p2").stdout.strip() == "1234abcd-02"
    assert_root_intact(loop, mnt, digest)
    again = run(loop, 1024)
    assert again.returncode == 0 and "exists already" in again.stdout
    assert table(loop) == dump


def test_refuses_when_the_root_does_not_fit(card):
    loop, mnt, digest = card
    before = table(loop)
    r = run(loop, 256)
    assert r.returncode == 1 and "nothing changed" in r.stdout
    assert table(loop) == before
    assert_root_intact(loop, mnt, digest)


def test_next_boot_finishes_an_interrupted_run(card):
    """The table was written but the kernel never showed p3 (power cut, old kernel)."""
    loop, mnt, digest = card
    sh("e2fsck", "-fy", loop + "p2", check=False)
    sh("resize2fs", loop + "p2", "1008M")
    start = 532480 + 1024 * 2048
    sh("dd", "if=/dev/zero", f"of={loop}", "bs=512", f"seek={start}", "count=2048", "conv=notrunc")
    subprocess.run(["sfdisk", "-q", "--no-reread", "-N", "2", loop], input=",2097152\n", text=True, check=True)
    subprocess.run(["sfdisk", "-q", "--no-reread", "--append", loop], input=f"{start},,83\n", text=True,
                   check=True)
    sh("partx", "-u", loop, check=False)                    # what the next boot sees
    assert node(loop + "p3")
    r = run(loop, 1024)
    assert r.returncode == 0 and "finishing" in r.stdout, r.stdout + r.stderr
    assert sh("blkid", "-o", "value", "-s", "LABEL", loop + "p3").stdout.strip() == "data"
    assert_root_intact(loop, mnt, digest)


def test_leaves_a_foreign_third_partition_alone(card):
    loop, mnt, digest = card
    sh("e2fsck", "-fy", loop + "p2", check=False)
    sh("resize2fs", loop + "p2", "1008M")
    start = 532480 + 1024 * 2048
    subprocess.run(["sfdisk", "-q", "--no-reread", "-N", "2", loop], input=",2097152\n", text=True, check=True)
    subprocess.run(["sfdisk", "-q", "--no-reread", "--append", loop], input=f"{start},,83\n", text=True,
                   check=True)
    sh("partx", "-u", loop, check=False)
    assert node(loop + "p3")
    sh("mke2fs", "-t", "ext4", "-q", "-L", "mine", loop + "p3")
    r = run(loop, 1024)
    assert r.returncode == 0 and "exists already" in r.stdout
    assert sh("blkid", "-o", "value", "-s", "LABEL", loop + "p3").stdout.strip() == "mine"
