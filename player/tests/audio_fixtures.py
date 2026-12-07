import shutil
import subprocess
from pathlib import Path

import pytest

HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def make_audio(path: Path, seconds: float = 1.0, **tags) -> Path:
    """Tiny real audio file with tags (needs ffmpeg)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = []
    for k, v in tags.items():
        meta += ["-metadata", f"{k}={v}"]
    codec = {".flac": ["-c:a", "flac"], ".mp3": ["-c:a", "libmp3lame", "-b:a", "64k"],
             ".ogg": ["-c:a", "libvorbis"], ".opus": ["-c:a", "libopus"],
             ".m4a": ["-c:a", "aac", "-b:a", "64k"]}[path.suffix]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", *codec, *meta, str(path)], check=True)
    return path


needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")
