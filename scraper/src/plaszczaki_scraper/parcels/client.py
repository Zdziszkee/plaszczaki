"""Polite HTTP access to the parcel registers."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from plaszczaki_scraper.parcels.config import ParcelConfig
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

USER_AGENT = "plaszczaki-scraper/0.1 (+https://github.com/zdziszkee/plaszczaki)"
RETRY_STATUSES = {429, 500, 502, 503, 504}


class ParcelFetchError(RuntimeError):
    """Raised when a public register cannot answer a request."""


class ParcelClient:
    """Small httpx wrapper with pacing, retries and a consistent user agent."""

    def __init__(
        self,
        config: ParcelConfig,
        *,
        limiter: HostRateLimiter | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.limiter = limiter or HostRateLimiter(config.rps)
        self._sleep = sleep
        self._client = client or httpx.Client(
            follow_redirects=True,
            timeout=config.timeout_seconds,
            headers={"user-agent": USER_AGENT},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ParcelClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_error: Exception | None = None
        host = HostRateLimiter.host_of(url)
        for attempt in range(self.config.retries):
            self.limiter.wait(url, self.config.host_rps.get(host))
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if response.status_code not in RETRY_STATUSES:
                    response.raise_for_status()
                    return response
                last_error = ParcelFetchError(f"{method} {url} returned {response.status_code}")
                if response.status_code == 429:
                    self.limiter.backoff(url, 1.0 + attempt)
            self._sleep(min(8.0, 0.5 * (2**attempt)))
        raise ParcelFetchError(f"{method} {url} failed after retries: {last_error}")

    def get_text(self, url: str, params: dict[str, Any] | None = None) -> str:
        response = self._request("GET", url, params=params)
        return response.text

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        response = self._request("GET", url, params=params)
        try:
            return response.json()
        except ValueError as exc:
            raise ParcelFetchError(f"invalid JSON from {url}") from exc

    def post_json(self, url: str, payload: dict[str, Any]) -> Any:
        response = self._request("POST", url, json=payload)
        try:
            return response.json()
        except ValueError as exc:
            raise ParcelFetchError(f"invalid JSON from {url}") from exc
