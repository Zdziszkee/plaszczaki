"""Persistent negative cache for plan services that are known to fail.

A single broken or unreachable gmina service otherwise costs a full timeout for
every listing in that gmina. The backfill resolves dozens of listings per
gmina, so remembering a transport-level failure (timeout, refused, 403, 5xx)
for a few hours turns a repeated 60-second stall into an instant skip.

Only failures are cached. Successful answers, partial answers and empty
answers are handled by the capabilities caches and by the resolve pipeline
itself, because an empty answer is location-dependent.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 6 * 3600
MAX_ENTRIES = 5000


def default_service_failure_path() -> Path:
    """Return the on-disk location for the service failure cache."""
    return default_cache_dir() / "plans" / "service-failures.json"


@dataclass(frozen=True, slots=True)
class ServiceFailure:
    """One remembered service failure."""

    url: str
    reason: str
    failed_at: float

    def is_expired(self, ttl_seconds: float, now: float) -> bool:
        return self.failed_at + ttl_seconds <= now


class ServiceFailureCache:
    """Remember which plan endpoints failed recently, on disk and in memory."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Any = time.time,
    ) -> None:
        self.path = Path(path) if path is not None else default_service_failure_path()
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] | None = None

    def _load_locked(self) -> dict[str, dict[str, Any]]:
        if self._entries is not None:
            return self._entries
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            payload = {}
        self._entries = payload if isinstance(payload, dict) else {}
        return self._entries

    def _prune_locked(self, entries: dict[str, dict[str, Any]], now: float) -> None:
        expired = [
            url
            for url, entry in entries.items()
            if not isinstance(entry, dict)
            or float(entry.get("failed_at") or 0) + self.ttl_seconds <= now
        ]
        for url in expired:
            entries.pop(url, None)
        if len(entries) > MAX_ENTRIES:
            newest = sorted(
                entries.items(),
                key=lambda item: float(item[1].get("failed_at") or 0),
                reverse=True,
            )
            entries.clear()
            entries.update(dict(newest[:MAX_ENTRIES]))

    def _persist_locked(self, entries: dict[str, dict[str, Any]]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(entries, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            temporary.replace(self.path)
        except OSError:
            logger.debug("could not persist plan service failures", exc_info=True)

    def get(self, url: str) -> ServiceFailure | None:
        """Return the remembered failure for ``url`` or ``None`` when expired."""
        now = float(self._clock())
        with self._lock:
            entries = self._load_locked()
            entry = entries.get(url)
            if not isinstance(entry, dict):
                return None
            failure = ServiceFailure(
                url=url,
                reason=str(entry.get("reason") or "known failure"),
                failed_at=float(entry.get("failed_at") or 0),
            )
            if failure.is_expired(self.ttl_seconds, now):
                entries.pop(url, None)
                self._persist_locked(entries)
                return None
            return failure

    def record(self, url: str, reason: str) -> None:
        """Remember that ``url`` failed just now."""
        now = float(self._clock())
        with self._lock:
            entries = self._load_locked()
            self._prune_locked(entries, now)
            entries[url] = {"reason": str(reason)[:200], "failed_at": now}
            self._persist_locked(entries)

    def clear(self, url: str) -> None:
        """Forget a failure after the service answers again."""
        with self._lock:
            entries = self._load_locked()
            if entries.pop(url, None) is not None:
                self._persist_locked(entries)
