"""Per-host request pacing."""

from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit


class HostRateLimiter:
    """Simple per-host spacing with support for server-requested backoff."""

    def __init__(self, rps: float = 1.0) -> None:
        if rps <= 0:
            raise ValueError("rps must be positive")
        self.interval = 1.0 / rps
        self._next_allowed: dict[str, float] = {}
        self._intervals: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def host_of(url: str) -> str:
        return urlsplit(url).netloc.lower()

    def wait(self, url: str, rps: float | None = None) -> None:
        """Reserve the next request slot for ``url``'s host.

        Sharing one limiter between scraper workers keeps the per-host pace
        honest. When several sources on the same host ask for different rates
        the strictest interval (the largest) wins.
        """
        host = self.host_of(url)
        with self._lock:
            interval = self.interval if rps is None else 1.0 / rps
            if rps is not None:
                previous = self._intervals.get(host)
                if previous is not None:
                    interval = max(previous, interval)
                self._intervals[host] = interval
            now = time.monotonic()
            allowed_at = max(now, self._next_allowed.get(host, now))
            self._next_allowed[host] = allowed_at + interval
        delay = allowed_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def backoff(self, url: str, seconds: float) -> None:
        host = self.host_of(url)
        with self._lock:
            now = time.monotonic()
            self._next_allowed[host] = max(
                self._next_allowed.get(host, now),
                now + max(0.0, seconds),
            )
