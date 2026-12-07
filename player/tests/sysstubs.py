"""Run the root-side shell scripts against stub commands.

A copy of the script gets the stub folder in front of its fixed PATH; every
stub appends "name args" to a log, so a test can check what would have run.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SYSTEM = Path(__file__).resolve().parents[1] / "system"
FIXED_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"


class Stubs:
    def __init__(self, tmp: Path):
        self.dir = tmp / "stubs"
        self.dir.mkdir()
        self.log = tmp / "calls.log"
        self.log.write_text("")

    def add(self, name: str, body: str = "exit 0") -> None:
        f = self.dir / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n{body}\n')
        f.chmod(0o755)

    def calls(self) -> list[str]:
        return [line.rstrip() for line in self.log.read_text().splitlines()]

    def script(self, rel: str, dest: Path) -> Path:
        text = (SYSTEM / rel).read_text()
        assert FIXED_PATH in text, rel
        dest.write_text(text.replace(FIXED_PATH, f"{self.dir}:{FIXED_PATH}", 1))
        dest.chmod(0o755)
        return dest

    def run(self, script: Path, *args: str, env: dict | None = None, shell: str = "bash"):
        e = dict(os.environ, **(env or {}))
        return subprocess.run([shell, str(script), *args], capture_output=True, text=True, env=e, timeout=30)
