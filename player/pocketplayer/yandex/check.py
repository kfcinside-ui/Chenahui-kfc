"""``python -m pocketplayer --check-yandex``: does the token work on this player?

Logs in, counts likes and playlists, downloads one track into a temporary
folder and reports its size and rough bitrate, then deletes it. Does not touch
yandex.db, so it can run while the player service is running. On the Pi it
turns Wi-Fi on for the check (and off again if it was off). Never prints the
token.

Exit codes: 0 fine, 1 something failed, 2 no token configured.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from .client import NetError, RejectedError, TokenError, YandexClient

WIFI_WAIT_S = 30.0


def run(cfg, system=None, client=None, out=print, sleep=time.sleep, clock=time.monotonic) -> int:
    y = cfg.yandex
    if client is None:
        if not y.token:
            out("Нет токена: впиши его в player.toml (секция [yandex], token) в папке /data/config.")
            return 2
        client = YandexClient(y.token, y.timeout_s, quality=y.quality)

    turned_on = False
    if system is not None and not system.wifi_connected():
        out("Включаю Wi-Fi…")
        system.wifi(True)
        turned_on = True
        end = clock() + WIFI_WAIT_S
        while not system.wifi_connected() and clock() < end:
            sleep(0.5)
        if not system.wifi_connected():
            out("Нет Wi-Fi: проверь wifi.conf.")
            system.wifi(False)
            return 1
        system.timesync()                 # HTTPS needs a sane clock
    try:
        return _check(cfg, client, out)
    finally:
        if turned_on:
            system.wifi(False)


def _check(cfg, client, out) -> int:
    try:
        client.check()
        likes = client.like_ids()
        playlists = client.playlists()
        out(f"Токен подходит. Лайков: {len(likes)}, плейлистов: {len(playlists)}.")
        if likes:
            track_id = likes[0][0]
        else:
            batch = client.wave(None, [])
            if not batch.tracks:
                out("Не нашёл трека для пробной загрузки.")
                return 1
            track_id = batch.tracks[0].id
        meta = (client.tracks([track_id]) or [None])[0]
        cfg.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cfg.cache_dir, prefix="check-") as tmp:
            size = client.download(track_id, Path(tmp) / f"{track_id}.part")
        name = f"«{meta.title}» — {meta.artist}" if meta else f"трек {track_id}"
        rate = ""
        if meta and meta.duration:
            rate = f", около {size * 8 / 1000 / meta.duration:.0f} кбит/с"
        out(f"Скачал {name}: {size / 1e6:.1f} МБ{rate}. Всё работает.")
        return 0
    except TokenError:
        out("Токен не подходит: проверь [yandex] token в player.toml.")
    except NetError as e:
        out(f"Нет связи с Яндексом: {e}")
    except RejectedError as e:
        out(f"Яндекс отказал: {e}")
    return 1
