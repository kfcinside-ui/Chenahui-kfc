#!/usr/bin/python3
"""config.txt and cmdline.txt for the player. Standard library only; safe to run again.

config.txt: our lines live in one block between markers at the end (the block
starts with its own [all]); lines elsewhere that fight them are commented out with a mark (never
deleted), so the file can be read and undone by hand.

cmdline.txt: one line; we drop the HDMI console and the splash, add the serial
console, quiet boot, a read-only root and (phase 2) the overlay init.

  bootcfg.py BOOT_DIR PHASE [--keep-initramfs] [--dry-run]
      PHASE 1: before repartitioning (initramfs on), 2: final (initramfs off, unless
      --keep-initramfs: the kernel cannot mount the root without one)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

BEGIN = "# --- pocketplayer begin (install.sh writes this block; edit player/system/lib/bootcfg.py) ---"
END = "# --- pocketplayer end ---"
MARK = "#pocketplayer# "

# From the spec, then the system decisions (BT, LED, CPU cap, no HDMI console, fast boot).
BLOCK = [
    "dtparam=i2c_arm=on",
    "dtparam=spi=on",
    "dtparam=audio=off",
    "dtoverlay=hifiberry-dac",
    "dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=22,i2c_gpio_scl=23",
    "dtoverlay=disable-bt",
    "enable_uart=1",
    "dtparam=act_led_trigger=none",
    "dtparam=act_led_activelow=on",
    "arm_freq=800",
    "gpu_mem=16",
    "disable_splash=1",
    "boot_delay=0",
    "camera_auto_detect=0",
    "display_auto_detect=0",
]

# Active lines outside our block that would undo it.
CONFLICTS = [
    r"dtparam=audio=on",
    r"dtoverlay=vc4-(f)?kms-v3d.*",
    r"camera_auto_detect=1",
    r"display_auto_detect=1",
    r"arm_boost=1",
    r"auto_initramfs=\d",
    r"enable_uart=0",
    r"gpu_mem=\d+",
    r"arm_freq=\d+",
]

DROP_TOKENS = [r"console=tty\d+", r"splash", r"plymouth\..*", r"quiet", r"loglevel=\d+",
               r"init=/usr/lib/raspberrypi-sys-mods/firstboot", r"init=/sbin/overlay-init", r"ro", r"rw"]


def apply_config(text: str, initramfs: bool) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out, inside = [], False
    for line in lines:
        if line.strip() == BEGIN:
            inside = True
            continue
        if line.strip() == END:
            inside = False
            continue
        if inside:
            continue
        bare = line.strip()
        if bare and not bare.startswith("#") and any(re.fullmatch(p, bare) for p in CONFLICTS):
            line = MARK + line
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    block = BLOCK + [f"auto_initramfs={1 if initramfs else 0}"]
    return "\n".join(out + ["", BEGIN, "[all]", *block, END]) + "\n"


def apply_cmdline(text: str, overlay: bool) -> str:
    tokens = text.split()
    keep = [t for t in tokens if not any(re.fullmatch(p, t) for p in DROP_TOKENS)]
    if not any(t.startswith("console=serial0") or t.startswith("console=ttyAMA0") for t in keep):
        keep.insert(0, "console=serial0,115200")
    if "rootwait" not in keep:
        keep.append("rootwait")
    keep += ["ro", "quiet", "loglevel=3"]
    if overlay:
        keep.append("init=/sbin/overlay-init")
    return " ".join(keep) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[2] not in ("1", "2"):
        print(__doc__, file=sys.stderr)
        return 64
    boot, phase, dry = Path(argv[1]), int(argv[2]), "--dry-run" in argv
    initramfs = phase == 1 or "--keep-initramfs" in argv
    changes = [(boot / "config.txt", lambda t: apply_config(t, initramfs=initramfs))]
    if phase == 2:
        changes.append((boot / "cmdline.txt", lambda t: apply_cmdline(t, overlay=True)))
    for path, fn in changes:
        old = path.read_text()
        new = fn(old)
        if new == old:
            print(f"{path}: already set")
            continue
        print(f"{path}: {'would change' if dry else 'changed'}")
        if not dry:
            backup = path.with_name(path.name + ".pocketplayer-orig")
            if not backup.exists():
                backup.write_text(old)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(new)
            tmp.replace(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
