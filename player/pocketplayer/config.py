"""Configuration: defaults in dataclasses, overrides from <data>/config/player.toml.

Every tunable number from the design lives here so it can be changed on the
device without touching code.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - old Python on a dev PC
    tomllib = None

log = logging.getLogger(__name__)


@dataclass
class Pins:
    back: int = 5
    play: int = 6
    next: int = 13
    menu: int = 26
    lbo: int = 16
    oled_dc: int = 25
    oled_rst: int = 24


@dataclass
class DisplayCfg:
    spi_port: int = 0
    spi_device: int = 0
    spi_hz: int = 16_000_000
    bgr: bool = False
    rotate: int = 0
    brightness: int = 2            # 0..2, three levels
    off_paused_s: float = 5.0      # screen off this long after pause
    off_playing_s: float = 30.0    # screen off this long after last input while playing
    shift_px: int = 2              # burn-in shift radius
    shift_period_s: float = 120.0
    max_fps: int = 20


@dataclass
class KnobCfg:
    bus: int = 3
    address: int = 0x36
    clicks_per_rev: int = 24
    hysteresis: float = 0.25       # fraction of a click
    invert: bool = False
    poll_active_hz: int = 50
    poll_idle_hz: int = 20
    active_window_s: float = 2.0
    volume_step: int = 2           # percent per click


@dataclass
class ButtonsCfg:
    debounce_ms: int = 25
    menu_arm_s: float = 0.5        # shutdown progress becomes visible
    menu_hold_s: float = 3.0       # shutdown fires
    seek_hold_s: float = 0.6
    seek_repeat_s: float = 0.3
    seek_step_s: float = 10.0
    like_hold_s: float = 0.8
    lock_combo_s: float = 2.0


@dataclass
class BatteryCfg:
    bus: int = 1
    address: int = 0x36
    poll_s: float = 10.0
    warn_levels: list = field(default_factory=lambda: [15, 10])
    shutdown_soc: float = 5.0
    confirm_reads: int = 3
    lbo_hold_s: float = 2.0
    countdown_s: float = 10.0      # warning before powering off at shutdown_soc
    lbo_countdown_s: float = 3.0   # LBO means the cell is about to cut out: be quick
    charging_crate: float = 0.5    # %/h above which we consider it charging
    warn_rearm: float = 3.0        # a warning fires again only after SOC rose this much
    warn_show_s: float = 4.0
    warn_cue: bool = True          # dip the music twice so it is noticed in a pocket


@dataclass
class AudioCfg:
    device: str = "auto"
    max_boot_volume: int = 50
    anti_click: bool = True
    release_after_pause_s: float = 300.0
    gapless: bool = True
    eq: str = "flat"
    buffer_s: float = 0.25          # bigger = fewer underruns, but volume/pause lag behind


@dataclass
class YandexCfg:
    token: str = ""
    quality: str = "mp3-320"
    cache_share: float = 0.25      # of /data size
    min_free_gb: float = 1.0
    prefetch: int = 4
    wifi_idle_off_s: float = 20.0
    timeout_s: float = 15.0


@dataclass
class Config:
    data_dir: Path = Path("/data")
    pins: Pins = field(default_factory=Pins)
    display: DisplayCfg = field(default_factory=DisplayCfg)
    knob: KnobCfg = field(default_factory=KnobCfg)
    buttons: ButtonsCfg = field(default_factory=ButtonsCfg)
    battery: BatteryCfg = field(default_factory=BatteryCfg)
    audio: AudioCfg = field(default_factory=AudioCfg)
    yandex: YandexCfg = field(default_factory=YandexCfg)

    # Derived paths -----------------------------------------------------
    @property
    def music_dir(self) -> Path:
        return self.data_dir / "music"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def config_dir(self) -> Path:
        return self.data_dir / "config"

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "state"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_dirs(self) -> None:
        for p in (self.music_dir, self.cache_dir / "yandex", self.cache_dir / "covers",
                  self.config_dir, self.state_dir, self.logs_dir):
            p.mkdir(parents=True, exist_ok=True)


def _apply(obj, values: dict, prefix: str = "") -> None:
    known = {f.name: f for f in fields(obj)}
    for key, value in values.items():
        if key not in known:
            log.warning("config: unknown key %s%s", prefix, key)
            continue
        current = getattr(obj, key)
        if is_dataclass(current) and isinstance(value, dict):
            _apply(current, value, prefix + key + ".")
        else:
            setattr(obj, key, value)


def default_data_dir() -> Path:
    env = os.environ.get("PLAYER_DATA")
    if env:
        return Path(env)
    if Path("/data/config").is_dir():
        return Path("/data")
    return Path.cwd() / "devdata"


def load(data_dir: Path | None = None) -> Config:
    cfg = Config(data_dir=Path(data_dir) if data_dir else default_data_dir())
    path = cfg.config_dir / "player.toml"
    if path.is_file():
        if tomllib is None:
            log.error("config: tomllib unavailable, ignoring %s", path)
        else:
            try:
                with path.open("rb") as f:
                    _apply(cfg, tomllib.load(f))
            except (OSError, ValueError) as e:
                log.error("config: cannot read %s: %s", path, e)
    return cfg
