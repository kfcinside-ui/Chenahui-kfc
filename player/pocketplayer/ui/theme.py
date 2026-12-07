"""Fonts and colours shared by all screens."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

FONTS = Path(__file__).parent / "fonts"

PAPER = (0, 0, 0)            # true black: OLED pixels off
TEXT = (236, 236, 236)
TEXT_DIM = (130, 130, 130)
WARN = (255, 74, 28)

# Two-ink pairs used when there is no cover to take colours from.
INK_PAIRS = [
    ((255, 94, 168), (59, 107, 255)),    # fluoro pink + process blue
    ((255, 210, 63), (25, 198, 181)),    # sunflower + teal
    ((255, 138, 31), (143, 91, 255)),    # orange + violet
    ((111, 240, 176), (232, 51, 109)),   # mint + raspberry
    ((120, 200, 255), (255, 90, 60)),    # sky + red
]


@lru_cache(maxsize=64)
def font(name: str, size: int, basic: bool = False) -> ImageFont.FreeTypeFont:
    engine = ImageFont.Layout.BASIC if basic else None
    return ImageFont.truetype(str(FONTS / f"{name}.ttf"), size, layout_engine=engine)


def small(size: int = 11) -> ImageFont.FreeTypeFont:
    # BASIC layout: with raqm, hinted digits at 10-11 px get uneven gaps ("0:3 4")
    return font("Golos-600", size, basic=True)


def inks_for(key: str) -> tuple:
    """Stable ink pair for an album without a cover."""
    h = 0
    for ch in key:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return INK_PAIRS[h % len(INK_PAIRS)]
