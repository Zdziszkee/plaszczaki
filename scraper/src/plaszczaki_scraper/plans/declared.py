"""Curated, declared plan facts that no spatial service publishes yet.

Some gminas have started a plan procedure and published the fact only as a BIP
announcement or a registry entry without spatial data. The resolver records
those as ``declared`` rows so the popup can say "procedure in progress" instead
of "no data" — without inventing a zone or a binding plan.

The registry lives in ``scraper/config/plan_declared_sources.json``:

    {
        "sources": [
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "project",
                "title": "Plan ogólny gminy Niepołomice - w opracowaniu",
                "status": "w opracowaniu",
                "url": "https://bip...",
                "notes": "uchwała XV/163/25; verified 2026-12-02",
            }
        ]
    }

Invalid entries are skipped with a warning so one typo cannot disable the rest.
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

DECLARED_FILENAME = "plan_declared_sources.json"
DECLARED_RELATIVE_PATH = Path("config") / DECLARED_FILENAME

DECLARED_KINDS = frozenset({"mpzp", "pog", "suikzp"})
DECLARED_ROLES = frozenset({"project", "binding", "archived", "study"})


@dataclass(frozen=True, slots=True)
class DeclaredSource:
    teryt: str
    kind: str
    role: str
    title: str
    status: str
    url: str
    notes: str = ""


def default_declared_path() -> Path:
    try:
        return find_config_path(DECLARED_RELATIVE_PATH)
    except ConfigError:
        return repo_root() / "scraper" / DECLARED_RELATIVE_PATH


def _valid_teryt(value: Any) -> str | None:
    if isinstance(value, str) and len(value.strip()) == 6 and value.strip().isdigit():
        return value.strip()
    return None


def _valid_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return value.strip()


def _parse(raw: Any, index: int) -> DeclaredSource | None:
    context = f"sources[{index}]"
    if not isinstance(raw, dict):
        logger.warning("Skipping declared plan %s: entry is not an object", context)
        return None
    teryt = _valid_teryt(raw.get("teryt"))
    if teryt is None:
        logger.warning("Skipping declared plan %s: teryt must be 6 digits", context)
        return None
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in DECLARED_KINDS:
        logger.warning("Skipping declared plan %s (%s): invalid kind", context, teryt)
        return None
    role = raw.get("role")
    if not isinstance(role, str) or role not in DECLARED_ROLES:
        logger.warning("Skipping declared plan %s (%s): invalid role", context, teryt)
        return None
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        logger.warning("Skipping declared plan %s (%s): missing title", context, teryt)
        return None
    status = raw.get("status", "")
    if not isinstance(status, str):
        logger.warning("Skipping declared plan %s (%s): status must be a string", context, teryt)
        return None
    url = _valid_url(raw.get("url"))
    if url is None:
        logger.warning(
            "Skipping declared plan %s (%s): url must be absolute http(s)", context, teryt
        )
        return None
    notes = raw.get("notes", "")
    if not isinstance(notes, str):
        notes = ""
    return DeclaredSource(
        teryt=teryt,
        kind=kind,
        role=role,
        title=title.strip(),
        status=status.strip(),
        url=url,
        notes=notes.strip(),
    )


def load_declared_sources(path: Path | str | None = None) -> list[DeclaredSource]:
    """Load and validate the curated declared-plan registry."""
    config_path = Path(path) if path is not None else default_declared_path()
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.warning("Declared plan registry not found: %s", config_path)
        return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read declared plan registry %s: %s", config_path, exc)
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
        logger.warning("Declared plan registry has no 'sources' array: %s", config_path)
        return []
    sources: list[DeclaredSource] = []
    seen: set[tuple[str, str, str, str]] = set()
    for index, raw in enumerate(payload["sources"]):
        source = _parse(raw, index)
        if source is None:
            continue
        key = (source.teryt, source.kind, source.role, source.url)
        if key in seen:
            continue
        seen.add(key)
        sources.append(source)
    return sources


def declared_for(
    sources: Iterable[DeclaredSource],
    teryt: str,
    kind: str,
) -> list[DeclaredSource]:
    return [source for source in sources if source.teryt == teryt and source.kind == kind]
