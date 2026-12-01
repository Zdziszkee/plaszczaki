"""Controlled TLS fallback for public gmina planning services.

Several official MPZP endpoints (Brzesko ipmap, Wojnicz, Chorzów, Ruda Śląska,
Ciężkowice, ...) serve a valid document through an incomplete or self-signed
certificate chain. Rather than abandon those plans, the plan adapters may retry
the *same* request once without certificate verification when, and only when,
the first attempt failed with a certificate-verification error.

The fallback is deliberately narrow:

* a timeout, refused connection, DNS failure, 4xx or 5xx never triggers it;
* it is a one-shot retry, not a retry loop or a permanent client change;
* it is limited to the plan modules that call this helper, so offer scraping
  and authentication keep full certificate verification.

Set :data:`ALLOW_INSECURE_TLS` to ``False`` (or pass ``allow_insecure=False``)
to disable the fallback entirely.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: Whether a certificate-verification failure may be retried without TLS checks.
ALLOW_INSECURE_TLS = True

#: Substrings that identify a certificate-chain problem in a transport error.
_CERTIFICATE_ERROR_MARKERS = ("CERTIFICATE_VERIFY_FAILED", "SSL")

ClientFactory = Callable[..., httpx.Client]


def _default_client_factory(**kwargs: Any) -> httpx.Client:
    return httpx.Client(**kwargs)


def _is_certificate_error(exc: httpx.TransportError) -> bool:
    """Return whether ``exc`` is specifically a TLS certificate failure."""
    if isinstance(exc, httpx.TimeoutException):
        return False
    message = f"{type(exc).__name__}: {exc}".casefold()
    return any(marker.casefold() in message for marker in _CERTIFICATE_ERROR_MARKERS)


def _host(url: str) -> str:
    try:
        return httpx.URL(url).host or url
    except Exception:
        return url


def _fallback_timeout(client: httpx.Client, kwargs: dict[str, Any]) -> Any:
    timeout = kwargs.get("timeout")
    if timeout is not None:
        return timeout
    return getattr(client, "timeout", None)


def _fallback_headers(client: httpx.Client, kwargs: dict[str, Any]) -> Any:
    headers = kwargs.get("headers")
    if headers is not None:
        return headers
    return getattr(client, "headers", None)


def request_with_tls_fallback(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    allow_insecure: bool | None = None,
    client_factory: ClientFactory | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Send one request, retrying once without TLS verification on a cert error.

    ``kwargs`` are passed unchanged to :meth:`httpx.Client.request` (``params``,
    ``headers``, ``timeout``, ...). The fallback uses a temporary client with
    ``verify=False`` that is always closed, so the caller's client and every
    other request keep normal certificate verification.
    """
    try:
        return client.request(method, url, **kwargs)
    except httpx.TransportError as exc:
        if not _is_certificate_error(exc):
            raise
        enabled = ALLOW_INSECURE_TLS if allow_insecure is None else allow_insecure
        if not enabled:
            raise

        host = _host(url)
        logger.warning(
            "TLS certificate verification failed for %s; retrying without verification",
            host,
        )
        factory = client_factory or _default_client_factory
        fallback = factory(
            verify=False,
            timeout=_fallback_timeout(client, kwargs),
            follow_redirects=True,
            headers=_fallback_headers(client, kwargs),
        )
        try:
            return fallback.request(method, url, **kwargs)
        finally:
            fallback.close()


__all__ = [
    "ALLOW_INSECURE_TLS",
    "ClientFactory",
    "request_with_tls_fallback",
]
