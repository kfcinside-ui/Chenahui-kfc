"""Pick a hardware implementation: pi, emu or headless."""

from __future__ import annotations

from .base import Hal


def make_hal(kind: str, cfg, scale: int = 4) -> Hal:
    if kind == "auto":
        from .pi import is_raspberry_pi
        kind = "pi" if is_raspberry_pi() else "emu"
    if kind == "pi":
        from .pi import make_pi
        return make_pi(cfg)
    if kind == "emu":
        from .emu import make_emu
        return make_emu(cfg, scale)
    if kind == "headless":
        from .headless import make_headless
        return make_headless(cfg)
    raise ValueError(f"unknown hal {kind!r}")
