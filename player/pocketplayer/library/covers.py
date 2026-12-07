"""Find an album's cover (embedded or a picture in the folder) and turn it into two inks.

The picture itself is never shown (design A), so only the two colours are
kept, cached per album in SQLite.
"""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

from PIL import Image

from ..ui.palette import inks_from_cover

log = logging.getLogger(__name__)

FOLDER_NAMES = ("cover", "folder", "front", "album", "albumart")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def embedded_picture(path: Path) -> bytes | None:
    import mutagen

    try:
        f = mutagen.File(str(path))
    except Exception:
        return None
    if f is None:
        return None
    pics = getattr(f, "pictures", None)          # FLAC
    if pics:
        return pics[0].data
    tags = getattr(f, "tags", None)
    if tags is None:
        return None
    try:
        for key in tags.keys():                  # ID3 APIC:...
            if str(key).startswith("APIC"):
                return tags[key].data
    except Exception:
        pass
    covr = tags.get("covr") if hasattr(tags, "get") else None   # MP4
    if covr:
        return bytes(covr[0])
    block = tags.get("metadata_block_picture") if hasattr(tags, "get") else None  # Ogg/Opus
    if block:
        from mutagen.flac import Picture
        try:
            return Picture(base64.b64decode(block[0])).data
        except Exception:
            return None
    return None


def folder_picture(folder: Path) -> Path | None:
    try:
        files = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXT]
    except OSError:
        return None
    for name in FOLDER_NAMES:
        for p in files:
            if p.stem.casefold() == name:
                return p
    return files[0] if len(files) == 1 else None


def load_cover(track_path: Path) -> Image.Image | None:
    """``track_path`` may also be a picture itself (Yandex covers are saved as jpg)."""
    is_picture = Path(track_path).suffix.lower() in IMAGE_EXT
    data = None if is_picture else embedded_picture(track_path)
    try:
        if is_picture:
            img = Image.open(track_path)
        elif data:
            img = Image.open(io.BytesIO(data))
        else:
            pic = folder_picture(track_path.parent)
            if pic is None:
                return None
            img = Image.open(pic)
        img.draft("RGB", (96, 96))      # JPEG: decode at reduced size, much faster on the Pi
        return img.convert("RGB")
    except Exception as e:
        log.warning("bad cover for %s: %s", track_path, e)
        return None


def inks_for_track(track_path: Path):
    img = load_cover(track_path)
    return inks_from_cover(img) if img is not None else None
