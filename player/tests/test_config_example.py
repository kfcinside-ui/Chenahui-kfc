"""The example config parses, uses only known keys and carries no token."""

import logging
import shutil
from pathlib import Path

from pocketplayer import config

EXAMPLE = Path(__file__).resolve().parent.parent / "config.example.toml"


def test_example_config_is_clean(tmp_path, caplog):
    (tmp_path / "config").mkdir()
    shutil.copy(EXAMPLE, tmp_path / "config" / "player.toml")
    with caplog.at_level(logging.WARNING, logger="pocketplayer.config"):
        cfg = config.load(tmp_path)
    assert not [r for r in caplog.records if "unknown key" in r.getMessage()]
    assert cfg.yandex.token == ""
    assert cfg.yandex.quality == "mp3-320"
