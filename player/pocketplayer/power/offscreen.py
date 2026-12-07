"""The picture left on the panel after power off, prepared ahead of time.

At the very end of shutdown /data (and so this package) is already unmounted.
install.sh runs ``python -m pocketplayer.power.offscreen OUT`` once; the systemd
shutdown hook (``system/shutdown/player-offscreen``) only pushes these bytes.
Run it again after changing ``display.rotate``.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

W = H = 128
DEFAULT_OUT = "/usr/local/share/pocketplayer/off.rgb565"


def rgb565_bytes(img, rotate: int = 0) -> bytes:
    """Exactly what luma's ssd1351.display() sends for a full frame (BGR is a panel setting)."""
    img = img.convert("RGB")
    if rotate % 4:
        img = img.rotate((rotate % 4) * -90, expand=True).crop((0, 0, W, H))
    raw = img.tobytes()
    buf = bytearray(W * H * 2)
    for i in range(W * H):
        r, g, b = raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]
        buf[2 * i] = (r & 0xF8) | (g >> 5)
        buf[2 * i + 1] = ((g << 3) & 0xE0) | (b >> 3)
    return bytes(buf)


def build(rotate: int = 0) -> bytes:
    from ..ui.screens.afisha import safe_to_switch_off
    return rgb565_bytes(safe_to_switch_off(), rotate)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pocketplayer.power.offscreen")
    ap.add_argument("out", nargs="?", default=DEFAULT_OUT)
    ap.add_argument("--rotate", type=int, help="default: display.rotate from player.toml")
    args = ap.parse_args(argv)
    rotate = args.rotate
    if rotate is None:
        from .. import config
        rotate = config.load().display.rotate
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(build(rotate))
    os.replace(tmp, out)
    print(f"{out}: {W}x{H} RGB565, rotate {rotate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
