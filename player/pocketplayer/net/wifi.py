"""When the Wi-Fi radio is on: short bursts, then off. Pure logic with an injected time.

off ──work──> connecting ──connected──> online ──idle_off_s without work──> off
                   │                       │
                   └──connect_s──> backoff <┘ network trouble
backoff waits 1, 2, 5, then 10 minutes between tries (``kick`` retries at once).
"""

from __future__ import annotations

CONNECT_S = 20.0
BACKOFF_S = (60.0, 120.0, 300.0, 600.0)


class Burst:
    def __init__(self, idle_off_s: float = 20.0, connect_s: float = CONNECT_S, backoff=BACKOFF_S):
        self.idle_off_s = idle_off_s
        self.connect_s = connect_s
        self.backoff = tuple(backoff)
        self.state = "off"          # off | connecting | online | backoff
        self.since = 0.0
        self.fails = 0
        self.retry_at = 0.0
        self.last_work = 0.0

    @property
    def radio(self) -> bool:
        return self.state in ("connecting", "online")

    def offline(self, now: float) -> bool:
        """Known to have no network right now (a try failed and the next is later)."""
        return self.state == "backoff" and now < self.retry_at

    def kick(self) -> None:
        """The user asked for something that needs the network: retry without waiting."""
        if self.state == "backoff":
            self.retry_at = 0.0

    def step(self, now: float, has_work: bool, connected: bool, hold: bool = False) -> str | None:
        """Advance; returns what to do: 'on', 'off', 'online', 'failed' or None.

        ``hold``: something else keeps the radio on (upload mode): never time out or switch off.
        """
        if self.state in ("off", "backoff"):
            if hold or (has_work and now >= self.retry_at):
                self.state, self.since = "connecting", now
                return "on"
            return None
        if self.state == "connecting":
            if connected:
                self.state, self.fails, self.last_work = "online", 0, now
                return "online"
            if not hold and now - self.since >= self.connect_s:
                return self._fail(now)
            return None
        # online
        if not connected:
            return self._fail(now) if not hold else self._reconnect(now)
        if has_work:
            self.last_work = now
            return None
        if not hold and now - self.last_work >= self.idle_off_s:
            self.state = "off"
            return "off"
        return None

    def worked(self, now: float) -> None:
        self.last_work = now

    def broke(self, now: float) -> str:
        """A request failed for network reasons while online."""
        return self._fail(now)

    def release(self, now: float) -> str | None:
        """The hold ended: go back to the normal rules (switch off when idle)."""
        if self.state == "online":
            self.last_work = now
        return None

    def _reconnect(self, now: float) -> str:
        self.state, self.since = "connecting", now
        return "lost"

    def _fail(self, now: float) -> str:
        self.fails += 1
        self.state = "backoff"
        self.retry_at = now + self.backoff[min(self.fails, len(self.backoff)) - 1]
        return "failed"
