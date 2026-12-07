"""Persistent player state (queue, position, volume, settings) as JSON on /data."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


class StateStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict:
        try:
            with self.path.open(encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("state unreadable (%s), starting fresh", e)
            return {}

    def save(self, data: dict) -> None:
        """Atomic: write a temp file, fsync, rename over the old one."""
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError as e:
            log.error("cannot save state: %s", e)


def write_clock(path: Path) -> None:
    """Remember wall time: the Pi has no RTC, so boot restores the clock from here."""
    import time
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(str(int(time.time())))
        os.replace(tmp, path)
    except OSError as e:
        log.warning("cannot save clock: %s", e)


def read_clock(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None
