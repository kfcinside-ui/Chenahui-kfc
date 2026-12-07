"""Boot splash shown before heavy imports. Placeholder until the design is chosen."""

from __future__ import annotations

from PIL import Image, ImageDraw


def splash() -> Image.Image:
    img = Image.new("RGB", (128, 128), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((60, 60, 67, 67), fill=(255, 176, 0))
    return img
