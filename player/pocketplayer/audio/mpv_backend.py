"""libmpv through python-mpv: gapless via a two-entry playlist [current, next]."""

from __future__ import annotations

import logging

from ..events import AudioEnded, AudioError, AudioStarted
from .base import EQ_PRESETS, Audio

log = logging.getLogger(__name__)

_END_REASONS = {0: "eof", 1: "restarted", 2: "stop", 3: "quit", 4: "error", 5: "redirect"}


class MpvAudio(Audio):
    def __init__(self, post, cfg, ao: str | None = None):
        super().__init__(post)
        import mpv

        opts = dict(
            video=False, ytdl=False, idle=True, terminal=False,
            input_default_bindings=False, input_vo_keyboard=False,
            gapless_audio="yes" if cfg.gapless else "no",
            prefetch_playlist=True,
            audio_buffer=cfg.buffer_s,
            audio_stream_silence=cfg.anti_click,
            demuxer_max_bytes="8MiB", demuxer_max_back_bytes="1MiB",
            volume_max=100, replaygain="no", hr_seek="yes",
        )
        if ao:
            opts["ao"] = ao
        self.m = mpv.MPV(log_handler=self._log, loglevel="warn", **opts)
        if cfg.device and cfg.device != "auto":
            self.m["audio-device"] = cfg.device

        @self.m.event_callback("file-loaded")
        def _loaded(_event):
            try:
                self.m["start"] = "none"
                path = self.m.path
            except Exception as e:  # mpv shutting down
                log.debug("file-loaded: %s", e)
                return
            self.post(AudioStarted(path))

        @self.m.event_callback("end-file")
        def _ended(event):
            data = getattr(event, "data", None)
            reason = _END_REASONS.get(getattr(data, "reason", 0), "eof")
            self.post(AudioEnded(reason))
            if reason == "error":
                self.post(AudioError(f"mpv error {getattr(data, 'error', '?')}"))

    @staticmethod
    def _log(level, prefix, text):
        log.warning("mpv %s: %s", prefix, text.strip())

    def load(self, path, start=0.0, paused=False, duration=None):
        self.m["start"] = f"{start:.3f}" if start > 0 else "none"
        self.m.pause = paused
        self.m.command("loadfile", path, "replace")

    def set_next(self, path, duration=None):
        self.m.command("playlist-clear")          # keeps the current entry
        if path:
            self.m.command("loadfile", path, "append")

    def pause(self, paused):
        self.m.pause = paused

    def seek(self, seconds):
        try:
            self.m.command("seek", f"{max(0.0, seconds):.3f}", "absolute")
        except Exception as e:  # nothing loaded
            log.debug("seek: %s", e)

    def stop(self):
        self.m.command("stop")

    def set_volume(self, volume):
        self.m.volume = max(0.0, min(100.0, volume))

    def set_eq(self, preset):
        chain = EQ_PRESETS.get(preset, "")
        self.m["af"] = f"lavfi=[{chain}]" if chain else ""

    @property
    def position(self):
        try:
            pos = self.m.time_pos
        except Exception:
            return None
        return None if pos is None else max(0.0, pos)

    @property
    def duration(self):
        try:
            return self.m.duration
        except Exception:
            return None

    def close(self):
        try:
            self.m.terminate()
        except Exception:
            pass


def make_audio(post, cfg, clock=None, prefer: str = "auto"):
    """mpv if libmpv is available, else the silent fake (PC without mpv)."""
    if prefer != "fake":
        try:
            return MpvAudio(post, cfg, ao="null" if prefer == "null" else None)
        except (OSError, ImportError) as e:
            log.warning("libmpv unavailable (%s), using silent audio", e)
    from .fake import FakeAudio
    import time
    return FakeAudio(post, clock or time.monotonic)
