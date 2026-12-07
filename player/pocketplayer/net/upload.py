"""Upload mode: Wi-Fi and SSH on so music can be copied with rsync or scp.

rsync and scp run over SSH, so "someone is copying" means "an SSH connection
is open". The mode ends by itself after ``idle_s`` without one.
"""

from __future__ import annotations

import math

IDLE_S = 30 * 60.0
NOWIFI_AFTER_S = 30.0
POLL_S = 2.0


class UploadMode:
    def __init__(self, system, hold_wifi, now: float, idle_s: float = IDLE_S):
        self.system = system
        self.hold_wifi = hold_wifi
        self.idle_s = idle_s
        self.started = now
        self.last_activity = now
        self.ip: str | None = None
        self.clients = 0
        self._next_poll = now
        hold_wifi(True)
        system.ssh(True)

    def poll(self, now: float) -> bool:
        """Look at the network now and then; True when what's shown changed."""
        if now < self._next_poll:
            return False
        self._next_poll = now + POLL_S
        before = (self.ip, self.clients, self.left_min(now))
        self.ip = self.system.ip_address()
        self.clients = self.system.ssh_clients()
        if self.clients:
            self.last_activity = now
        return (self.ip, self.clients, self.left_min(now)) != before

    def phase(self, now: float) -> str:
        if self.ip:
            return "ready"
        return "nowifi" if now - self.started >= NOWIFI_AFTER_S else "connecting"

    def left_min(self, now: float) -> int:
        return max(1, math.ceil((self.idle_s - (now - self.last_activity)) / 60))

    def expired(self, now: float) -> bool:
        return self.clients == 0 and now - self.last_activity >= self.idle_s

    def close(self) -> None:
        self.system.ssh(False)
        self.hold_wifi(False)


class ServiceMode:
    """Maintenance boot: player-early already turned Wi-Fi and SSH on.

    Keeps Wi-Fi up (the Yandex bursts must not switch it off) and shows the
    address. It ends only by rebooting into normal mode.
    """

    def __init__(self, system, hold_wifi, now: float):
        self.system = system
        self.started = now
        self.ip: str | None = None
        self._next_poll = now
        hold_wifi(True)
        system.wifi(True)                   # no-op if already on; covers a PC run
        system.ssh(True)

    def poll(self, now: float) -> bool:
        if now < self._next_poll:
            return False
        self._next_poll = now + POLL_S
        before = self.ip
        self.ip = self.system.ip_address()
        return self.ip != before

    def phase(self, now: float) -> str:
        if self.ip:
            return "ready"
        return "nowifi" if now - self.started >= NOWIFI_AFTER_S else "connecting"
