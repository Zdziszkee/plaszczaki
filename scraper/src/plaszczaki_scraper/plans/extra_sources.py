"""Curated extra plan sources that complement the EZiUDP registry.

``scraper/config/plans.json`` is generated from EZiUDP and therefore only knows
about services that gminas reported to that registry. A handful of gminas
publish official WMS/WFS endpoints that EZiUDP either does not list at all or
lists without a service URL. The resolver merges this hand-curated registry on
top of ``plans.json`` so those services are still usable.

The registry lives in ``scraper/config/plan_service_sources.json`` and has a
small, deliberately forgiving format::

    {
        "sources": [
            {
                "teryt": "247301",
                "kind": "mpzp",
                "service": "wfs",
                "url": "https://example.gov.pl/wfs",
                "provider": "example",
                "adapter": "example-wfs",
                "notes": "verified ...",
            }
        ]
    }

Invalid entries are skipped with a warning instead of failing the whole load.
A typo in one row must not disable every other extra source.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from plaszczaki_scraper.config import ConfigError, find_config_path, repo_root

logger = logging.getLogger(__name__)

EXTRA_SOURCES_FILENAME = "plan_service_sources.json"
EXTRA_SOURCES_RELATIVE_PATH = Path("config") / EXTRA_SOURCES_FILENAME

EXTRA_PLAN_KINDS = frozenset({"mpzp", "pog", "suikzp"})
EXTRA_PLAN_SERVICES = frozenset({"wms", "wfs"})


@dataclass(frozen=True, slots=True)
class ExtraSource:
    """One manually verified plan service for a single gmina."""

    teryt: str
    kind: str
    service: str
    url: str
    provider: str
    adapter: str
    notes: str = ""


def default_extra_sources_path() -> Path:
    """Return the registry path, preferring the packaged/CWD config dir."""
    try:
        return find_config_path(EXTRA_SOURCES_RELATIVE_PATH)
    except ConfigError:
        return repo_root() / "scraper" / EXTRA_SOURCES_RELATIVE_PATH


def _valid_teryt(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) != 6 or not text.isdigit():
        return None
    return text


def _valid_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return text


def _parse_source(raw: Any, index: int) -> ExtraSource | None:
    context = f"sources[{index}]"
    if not isinstance(raw, dict):
        logger.warning("Skipping extra plan source %s: entry is not an object", context)
        return None

    teryt = _valid_teryt(raw.get("teryt"))
    if teryt is None:
        logger.warning("Skipping extra plan source %s: teryt must be 6 digits", context)
        return None

    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in EXTRA_PLAN_KINDS:
        logger.warning(
            "Skipping extra plan source %s (%s): kind must be one of %s",
            context,
            teryt,
            sorted(EXTRA_PLAN_KINDS),
        )
        return None

    service = raw.get("service")
    if not isinstance(service, str) or service not in EXTRA_PLAN_SERVICES:
        logger.warning(
            "Skipping extra plan source %s (%s/%s): service must be one of %s",
            context,
            teryt,
            kind,
            sorted(EXTRA_PLAN_SERVICES),
        )
        return None

    url = _valid_url(raw.get("url"))
    if url is None:
        logger.warning(
            "Skipping extra plan source %s (%s/%s): url must be absolute http(s)",
            context,
            teryt,
            kind,
        )
        return None

    provider = raw.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        logger.warning(
            "Skipping extra plan source %s (%s/%s): provider must be a non-empty string",
            context,
            teryt,
            kind,
        )
        return None

    adapter = raw.get("adapter")
    if not isinstance(adapter, str) or not adapter.strip():
        logger.warning(
            "Skipping extra plan source %s (%s/%s): adapter must be a non-empty string",
            context,
            teryt,
            kind,
        )
        return None

    notes = raw.get("notes", "")
    if not isinstance(notes, str):
        logger.warning(
            "Skipping extra plan source %s (%s/%s): notes must be a string",
            context,
            teryt,
            kind,
        )
        return None

    return ExtraSource(
        teryt=teryt,
        kind=kind,
        service=service,
        url=url,
        provider=provider.strip(),
        adapter=adapter.strip(),
        notes=notes.strip(),
    )


def load_extra_sources(path: Path | str | None = None) -> list[ExtraSource]:
    """Load and validate the curated extra-source registry.

    Missing, unreadable or malformed files yield an empty list and a warning.
    Individual invalid entries are skipped, and exact duplicates (same teryt,
    kind, service and URL) are collapsed to the first entry.
    """
    config_path = Path(path) if path is not None else default_extra_sources_path()
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.warning("Extra plan source registry not found: %s", config_path)
        return []
    except OSError as exc:
        logger.warning("Could not read extra plan source registry %s: %s", config_path, exc)
        return []
    except json.JSONDecodeError as exc:
        logger.warning("Extra plan source registry is not valid JSON %s: %s", config_path, exc)
        return []

    if not isinstance(payload, dict):
        logger.warning("Extra plan source registry must be a JSON object: %s", config_path)
        return []

    raw_sources = payload.get("sources")
    if not isinstance(raw_sources, list):
        logger.warning("Extra plan source registry has no 'sources' array: %s", config_path)
        return []

    sources: list[ExtraSource] = []
    seen: set[tuple[str, str, str, str]] = set()
    for index, raw in enumerate(raw_sources):
        source = _parse_source(raw, index)
        if source is None:
            continue
        key = (source.teryt, source.kind, source.service, source.url)
        if key in seen:
            logger.warning(
                "Skipping duplicate extra plan source %s/%s/%s: %s",
                source.teryt,
                source.kind,
                source.service,
                source.url,
            )
            continue
        seen.add(key)
        sources.append(source)

    return sources


def sources_for(
    sources: Iterable[ExtraSource],
    teryt: str,
    kind: str,
) -> list[ExtraSource]:
    """Return the extra sources matching a gmina TERYT and plan kind."""
    return [source for source in sources if source.teryt == teryt and source.kind == kind]
