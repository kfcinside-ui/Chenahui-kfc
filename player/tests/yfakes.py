"""Test helpers for Yandex: the fake client lives in the package; a fake disk here."""

from __future__ import annotations

from collections import namedtuple
from pathlib import Path

from pocketplayer.yandex.fake import FakeYandex, ytrack

__all__ = ["Disk", "FakeYandex", "ytrack"]

Usage = namedtuple("usage", "total used free")


class Disk:
    """shutil.disk_usage stand-in: free space follows what's in the cache folder."""

    def __init__(self, folder: Path, total: int, used_elsewhere: int):
        self.folder = folder
        self.total = total
        self.used_elsewhere = used_elsewhere

    def __call__(self, path):
        used = self.used_elsewhere + sum(p.stat().st_size for p in self.folder.glob("*") if p.is_file())
        return Usage(self.total, used, self.total - used)
