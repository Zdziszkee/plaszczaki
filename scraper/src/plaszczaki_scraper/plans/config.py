"""Loading and validation for the EZiUDP plan source registry.

The generated registry lives in ``scraper/config/plans.json`` next to the portal
catalog. It is produced by ``plaszczaki-scraper plans sync-sources`` and is read
by the resolver to find the WMS/WFS/ATOM endpoints that cover a gmina.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plaszczaki_scraper.config import (
    CONFIG_DIR_ENV_VAR,
    ConfigError,
    find_config_path,
    load_json_config,
    repo_root,
)

PLANS_RELATIVE_PATH = Path("config") / "plans.json"

PLAN_KINDS = frozenset({"mpzp", "pog", "suikzp"})
PLAN_SERVICES = ("wms", "wfs", "atom", "csw", "download", "other")
PLAN_SERVICE_TYPES = frozenset(PLAN_SERVICES)


@dataclass(frozen=True, slots=True)
class PlanVoivodeship:
    id: str
    name: str
    teryt: str


@dataclass(frozen=True, slots=True)
class PlanDefaults:
    rps: float
    refresh_minutes: int
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class PlanSourceConfig:
    """One validated plan source entry."""

    id: str
    kind: str
    voivodeship: str
    teryt: str
    teryt_gmina: str
    gmina: str
    powiat: str | None
    organ: str
    jednostka: str
    regon: str
    numer: str
    provider: str
    adapter: str
    services: dict[str, tuple[str, ...]]
    data_zgloszenia: str | None
    data_dodania: str | None

    @property
    def has_services(self) -> bool:
        return any(self.services.values())

    def urls(self) -> list[str]:
        return [url for urls in self.services.values() for url in urls]


@dataclass(frozen=True, slots=True)
class PlanSourcesConfig:
    """The complete plan registry, with typed lookups for the resolver."""

    generated_at: str
    defaults: PlanDefaults
    voivodeships: dict[str, PlanVoivodeship]
    sources: dict[str, PlanSourceConfig]
    coverage: dict[str, Any]

    def by_kind(self) -> dict[str, int]:
        counts = Counter(source.kind for source in self.sources.values())
        return {kind: counts.get(kind, 0) for kind in sorted(PLAN_KINDS)}

    def by_provider(self) -> dict[str, int]:
        counts = Counter(source.provider for source in self.sources.values())
        return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))

    def by_adapter(self) -> dict[str, int]:
        counts = Counter(source.adapter for source in self.sources.values())
        return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))

    def service_coverage(self) -> dict[str, dict[str, int]]:
        coverage = {kind: dict.fromkeys(PLAN_SERVICES, 0) for kind in sorted(PLAN_KINDS)}
        for source in self.sources.values():
            for service, urls in source.services.items():
                if urls:
                    coverage[source.kind][service] += 1
        return coverage

    def summary(self) -> dict[str, Any]:
        """Counts used by ``plans status`` (always derived from the entries)."""
        return {
            "generated_at": self.generated_at,
            "sources": len(self.sources),
            "by_kind": self.by_kind(),
            "by_provider": self.by_provider(),
            "by_adapter": self.by_adapter(),
            "service_coverage": self.service_coverage(),
            "sources_without_services": sum(
                1 for source in self.sources.values() if not source.has_services
            ),
            "coverage_total": self.coverage.get("total"),
        }


def plans_config_path() -> Path:
    """Return the writable path of ``config/plans.json``."""
    override = os.environ.get(CONFIG_DIR_ENV_VAR)
    if override:
        return Path(override).expanduser().resolve() / PLANS_RELATIVE_PATH.name
    try:
        return find_config_path(PLANS_RELATIVE_PATH)
    except ConfigError:
        return repo_root() / "scraper" / PLANS_RELATIVE_PATH


def _require_mapping(payload: Mapping[str, Any], key: str, context: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise ConfigError(f"{context}.{key} must be an object")
    return value


def _require_string(
    payload: Mapping[str, Any],
    key: str,
    context: str,
    *,
    allow_empty: bool = False,
) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ConfigError(f"{context}.{key} must be a string")
    text = value.strip()
    if not text and not allow_empty:
        raise ConfigError(f"{context}.{key} must not be empty")
    return text


def _optional_string(
    payload: Mapping[str, Any],
    key: str,
    context: str,
) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{context}.{key} must be a string or null")
    return value.strip() or None


def _positive_number(value: Any, context: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
        raise ConfigError(f"{context} must be a positive number")
    return float(value)


def _positive_int(value: Any, context: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"{context} must be a positive integer")
    return value


def _parse_voivodeships(raw: Any) -> dict[str, PlanVoivodeship]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("metadata.voivodeships must be a non-empty array")

    voivodeships: dict[str, PlanVoivodeship] = {}
    seen_teryt: set[str] = set()
    for index, item in enumerate(raw):
        context = f"metadata.voivodeships[{index}]"
        if not isinstance(item, Mapping):
            raise ConfigError(f"{context} must be an object")
        voivodeship = PlanVoivodeship(
            id=_require_string(item, "id", context),
            name=_require_string(item, "name", context),
            teryt=_require_string(item, "teryt", context),
        )
        if voivodeship.id in voivodeships:
            raise ConfigError(f"duplicate voivodeship id '{voivodeship.id}'")
        if voivodeship.teryt in seen_teryt:
            raise ConfigError(f"duplicate voivodeship teryt '{voivodeship.teryt}'")
        voivodeships[voivodeship.id] = voivodeship
        seen_teryt.add(voivodeship.teryt)
    return voivodeships


def _parse_defaults(raw: Any) -> PlanDefaults:
    if not isinstance(raw, Mapping):
        raise ConfigError("'defaults' must be an object")
    unknown = set(raw) - {"rps", "refresh_minutes", "timeout_seconds"}
    if unknown:
        raise ConfigError(f"Unknown keys in defaults: {sorted(unknown)}")
    return PlanDefaults(
        rps=_positive_number(raw.get("rps", 1.0), "defaults.rps"),
        refresh_minutes=_positive_int(raw.get("refresh_minutes", 1440), "defaults.refresh_minutes"),
        timeout_seconds=_positive_number(
            raw.get("timeout_seconds", 25.0), "defaults.timeout_seconds"
        ),
    )


def _parse_services(raw: Any, context: str) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{context}.services must be an object")

    unknown = set(raw) - PLAN_SERVICE_TYPES
    if unknown:
        raise ConfigError(f"Unknown service types in {context}: {sorted(unknown)}")

    services: dict[str, tuple[str, ...]] = {}
    for service in PLAN_SERVICES:
        value = raw.get(service, [])
        if not isinstance(value, list):
            raise ConfigError(f"{context}.services.{service} must be an array")
        urls: list[str] = []
        for url in value:
            if not isinstance(url, str) or not url.strip():
                raise ConfigError(f"{context}.services.{service} must contain URLs")
            text = url.strip()
            if text not in urls:
                urls.append(text)
        if urls:
            services[service] = tuple(urls)
    return services


def _parse_source(
    raw: Any,
    index: int,
    voivodeships: Mapping[str, PlanVoivodeship],
) -> PlanSourceConfig:
    context = f"sources[{index}]"
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{context} must be an object")

    allowed = {
        "id",
        "kind",
        "voivodeship",
        "teryt",
        "teryt_gmina",
        "gmina",
        "powiat",
        "organ",
        "jednostka",
        "regon",
        "numer",
        "provider",
        "adapter",
        "services",
        "data_zgloszenia",
        "data_dodania",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"Unknown keys in {context}: {sorted(unknown)}")

    source_id = _require_string(raw, "id", context)
    context = f"sources.{source_id}"
    kind = _require_string(raw, "kind", context)
    if kind not in PLAN_KINDS:
        raise ConfigError(f"{context}.kind must be one of {sorted(PLAN_KINDS)}")

    voivodeship = _require_string(raw, "voivodeship", context)
    if voivodeship not in voivodeships:
        raise ConfigError(f"{context}.voivodeship is not declared in metadata")

    return PlanSourceConfig(
        id=source_id,
        kind=kind,
        voivodeship=voivodeship,
        teryt=_require_string(raw, "teryt", context),
        teryt_gmina=_require_string(raw, "teryt_gmina", context),
        gmina=_require_string(raw, "gmina", context),
        powiat=_optional_string(raw, "powiat", context),
        organ=_require_string(raw, "organ", context, allow_empty=True),
        jednostka=_require_string(raw, "jednostka", context, allow_empty=True),
        regon=_require_string(raw, "regon", context, allow_empty=True),
        numer=_require_string(raw, "numer", context, allow_empty=True),
        provider=_require_string(raw, "provider", context),
        adapter=_require_string(raw, "adapter", context),
        services=_parse_services(raw.get("services", {}), context),
        data_zgloszenia=_optional_string(raw, "data_zgloszenia", context),
        data_dodania=_optional_string(raw, "data_dodania", context),
    )


def _validate_coverage_node(value: Any, context: str) -> None:
    if not isinstance(value, Mapping):
        raise ConfigError(f"{context} must be an object")
    for key, item in value.items():
        child = f"{context}.{key}"
        if isinstance(item, Mapping):
            _validate_coverage_node(item, child)
        elif isinstance(item, int) and not isinstance(item, bool):
            if item < 0:
                raise ConfigError(f"{child} must not be negative")
        else:
            raise ConfigError(f"{child} must be a non-negative integer or an object")


def parse_plans_config(payload: dict[str, Any]) -> PlanSourcesConfig:
    """Validate a decoded ``plans.json`` payload."""
    if not isinstance(payload, dict):
        raise ConfigError("plans config must be a JSON object")

    unknown = set(payload) - {"metadata", "defaults", "sources", "coverage"}
    if unknown:
        raise ConfigError(f"Unknown keys in plans config: {sorted(unknown)}")

    metadata = _require_mapping(payload, "metadata", "config")
    generated_at = _require_string(metadata, "generated_at", "metadata")
    voivodeships = _parse_voivodeships(metadata.get("voivodeships"))

    defaults = _parse_defaults(payload.get("defaults"))

    raw_sources = payload.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ConfigError("'sources' must be a non-empty array")

    sources: dict[str, PlanSourceConfig] = {}
    for index, raw in enumerate(raw_sources):
        source = _parse_source(raw, index, voivodeships)
        if source.id in sources:
            raise ConfigError(f"duplicate source id '{source.id}'")
        sources[source.id] = source

    coverage = _require_mapping(payload, "coverage", "config")
    _validate_coverage_node(coverage, "coverage")
    total = coverage.get("total")
    if total is not None and total != len(sources):
        raise ConfigError(f"coverage.total is {total} but there are {len(sources)} sources")

    return PlanSourcesConfig(
        generated_at=generated_at,
        defaults=defaults,
        voivodeships=voivodeships,
        sources=sources,
        coverage=dict(coverage),
    )


def load_plans_config(
    path: Path | None = None,
    *,
    root: Path | None = None,
) -> PlanSourcesConfig:
    """Load and validate ``config/plans.json``."""
    if path is None:
        payload = load_json_config(PLANS_RELATIVE_PATH, root=root)
    else:
        resolved = Path(path).expanduser().resolve()
        payload = load_json_config(Path(resolved.name), root=resolved.parent)
    return parse_plans_config(payload)
