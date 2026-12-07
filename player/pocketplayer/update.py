"""Updating the player by copying a new version in upload mode.

Folders in /data/app (owned by the player user; the venv next to them is root's):

  src/        the version that runs (the service's working directory)
  new/        copy a new ``player`` folder here over SFTP
  prev/       the version before the last update, for a rollback
  rejected/   a new version that failed its self-test

On leaving upload mode the app finds ``new/``, byte-compiles it and runs
``python -m pocketplayer --selftest`` from it. If that passes: src -> prev,
new -> src, mark src/.fresh, exit; systemd starts the new version. After a
couple of minutes of normal running the new version removes .fresh.

If the new version keeps failing, the root helper player-rescue (OnFailure of
the service) sees .fresh, puts prev back and leaves a ``rolled-back`` mark that
the app turns into a toast. It never runs anything from /data.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

FRESH = ".fresh"
ROLLED_BACK = "rolled-back"
GOOD_AFTER_S = 120.0
CHECK_TIMEOUT_S = 120.0


class Updater:
    def __init__(self, app_dir: Path, python: str = sys.executable, run=subprocess.run,
                 timeout: float = CHECK_TIMEOUT_S):
        self.dir = Path(app_dir)
        self.python = python
        self.run = run
        self.timeout = timeout

    @property
    def src(self) -> Path:
        return self.dir / "src"

    @property
    def new(self) -> Path:
        return self.dir / "new"

    def pending(self) -> bool:
        """A new version waits, and we run from src/ (not from a dev checkout)."""
        return (self.new / "pocketplayer" / "__main__.py").is_file() and self.src.is_dir()

    def check(self) -> tuple[bool, str]:
        """Byte-compile the new version and let it test itself. Runs in a worker thread."""
        env = dict(os.environ, PYTHONPATH=str(self.new))
        steps = ([self.python, "-m", "compileall", "-q", "pocketplayer"],
                 [self.python, "-m", "pocketplayer", "--selftest"])
        for cmd in steps:
            try:
                r = self.run(cmd, cwd=self.new, env=env, capture_output=True, text=True,
                             timeout=self.timeout)
            except (OSError, subprocess.TimeoutExpired) as e:
                return False, f"{cmd[-1]}: {e}"
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["?"]
                return False, f"{cmd[-1]}: {tail[0]}"
        return True, ""

    def apply(self) -> None:
        prev = self.dir / "prev"
        if prev.exists():
            shutil.rmtree(prev)
        os.replace(self.src, prev)
        os.replace(self.new, self.src)
        (self.src / FRESH).write_text("")
        log.warning("updated: the new version starts after a restart")

    def reject(self, reason: str) -> None:
        rejected = self.dir / "rejected"
        if rejected.exists():
            shutil.rmtree(rejected)
        os.replace(self.new, rejected)
        (rejected / "WHY.txt").write_text(reason + "\n")
        log.error("update rejected: %s", reason)

    def mark_good(self) -> None:
        try:
            (self.src / FRESH).unlink()
            log.info("the new version runs fine; prev/ kept for a manual rollback")
        except FileNotFoundError:
            pass

    def rolled_back(self) -> bool:
        """True once after player-rescue put the previous version back."""
        mark = self.dir / ROLLED_BACK
        if not mark.exists():
            return False
        try:
            mark.unlink()
        except OSError:
            pass
        return True
