"""Normalise EZiUDP registry entries into the plan source catalog.

The registry is a flat list of data-set records. This module turns each record
into a compact :class:`PlanSource`: a plan kind, the gmina identity, a provider
family derived from the service host and the WMS/WFS/ATOM/CSW endpoints split by
service type. Duplicate rows for the same gmina and kind collapse to the newest
publication.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from plaszczaki_scraper.plans.config import PLAN_KINDS, PLAN_SERVICES
from plaszczaki_scraper.plans.eziudp import (
    BASE_URL,
    DEFAULT_PAGE_SIZE,
    PLAN_SETS,
    EziudpClient,
    EziudpEntry,
)

SERVICE_TYPES: tuple[str, ...] = PLAN_SERVICES

# Preferred access order: vector WFS first, then bulk ATOM, then raster WMS.
ADAPTER_PRIORITY: tuple[str, ...] = ("wfs", "atom", "wms", "csw", "download", "other")

# Service buckets map to the INSPIRE service class they publish.
_BUCKET_SERVICE: dict[str, str] = {
    "wyszukiwania": "csw",
    "przegladania": "wms",
}


@dataclass(frozen=True, slots=True)
class Voivodeship:
    id: str
    name: str
    teryt: str


VOIVODESHIPS: tuple[Voivodeship, ...] = (
    Voivodeship("malopolskie", "małopolskie", "12"),
    Voivodeship("slaskie", "śląskie", "24"),
)

# Host suffix -> provider family. Suffix matching is boundary aware, so
# "geomapmaker.online" never matches a rule for "mapmaker.online".
PROVIDER_RULES: tuple[tuple[str, str], ...] = (
    ("rastry.gison.pl", "gison"),
    ("administracja.gison.pl", "gison"),
    ("metadane.gison.pl", "gison"),
    ("gison.pl", "gison"),
    ("igeomap.pl", "igeomap"),
    ("inspire-hub.pl", "inspire-hub"),
    ("geo.universemapmaker.online", "universemapmaker"),
    ("universemapmaker.online", "universemapmaker"),
    ("geomapmaker.online", "universemapmaker"),
    ("mapmaker.online", "universemapmaker"),
    ("voxly.pl", "voxly"),
    ("geodp.pl", "geodp"),
    ("geoportal2.pl", "geoportal2"),
    ("hyperview.pl", "hyperview"),
    ("jocgis.pl", "jocgis"),
    ("sip.mikolow.eu", "mikolow"),
    ("ipmap.pl", "ipmap"),
    ("e-mpzp.pl", "e-mpzp"),
    ("gisportal.pl", "gisportal"),
    ("imapcity.pl", "imapcity"),
    ("xaris.cloud", "xaris"),
    ("geoportal.gov.pl", "geoportal"),
    ("podgik.pl", "podgik"),
    ("odgik.pl", "odgik"),
)

_NO_SERVICE_PROVIDER = "none"
_NO_SERVICE_ADAPTER = "none"


@dataclass(frozen=True, slots=True)
class PlanSource:
    """One plan data set, ready to serialise into ``plans.json``."""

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

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "voivodeship": self.voivodeship,
            "teryt": self.teryt,
            "teryt_gmina": self.teryt_gmina,
            "gmina": self.gmina,
            "powiat": self.powiat,
            "organ": self.organ,
            "jednostka": self.jednostka,
            "regon": self.regon,
            "numer": self.numer,
            "provider": self.provider,
            "adapter": self.adapter,
            "services": {
                service: list(self.services[service])
                for service in SERVICE_TYPES
                if self.services.get(service)
            },
            "data_zgloszenia": self.data_zgloszenia,
            "data_dodania": self.data_dodania,
        }


def _host_part(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def provider_for_url(url: str) -> str:
    """Classify the publishing platform by service host."""
    host = _host_part(url)
    if not host:
        return "other"
    for suffix, provider in PROVIDER_RULES:
        if host == suffix or host.endswith(f".{suffix}"):
            return provider
    return "other"


def _download_service(url: str, prefix: str) -> str:
    if prefix in {"wfs", "wms", "atom"}:
        return prefix

    lower = url.lower()
    if "atom" in lower:
        return "atom"
    if "wfs" in lower:
        return "wfs"
    if "wms" in lower:
        return "wms"

    host = _host_part(url)
    path = urlsplit(url).path.lower()
    if (
        host == "administracja.gison.pl"
        or host.endswith(".igeomap.pl")
        or "/ows" in path
        or "geoserver" in path
        or "service" in path
    ):
        return "wfs"
    return "download"


def classify_service_url(raw: str, bucket: str) -> tuple[str, str]:
    """Split one raw service value into ``(service_type, url)``.

    Download values may carry an explicit ``WFS=``/``ATOM=`` prefix; the prefix
    wins over host heuristics. Unknown buckets become ``other``.
    """
    url = raw.strip()
    prefix = ""
    head, separator, tail = url.partition("=")
    if separator and "://" not in head and head.upper() in {"WMS", "WFS", "ATOM", "CSW"}:
        prefix = head.lower()
        url = tail.strip()

    if bucket == "pobierania":
        return _download_service(url, prefix), url
    if bucket in _BUCKET_SERVICE:
        return _BUCKET_SERVICE[bucket], url
    if prefix in {"wms", "wfs", "atom", "csw"}:
        return prefix, url
    return "other", url


def split_services(
    uslugi: Mapping[str, Sequence[str]],
) -> dict[str, tuple[str, ...]]:
    """Group and deduplicate every service URL by type."""
    grouped: dict[str, list[str]] = {service: [] for service in SERVICE_TYPES}
    for bucket, urls in uslugi.items():
        for raw in urls:
            service, url = classify_service_url(raw, bucket)
            if url and url not in grouped[service]:
                grouped[service].append(url)
    return {service: tuple(grouped[service]) for service in SERVICE_TYPES if grouped[service]}


def _primary_access(services: Mapping[str, Sequence[str]]) -> tuple[str, str]:
    for service in ADAPTER_PRIORITY:
        urls = services.get(service)
        if urls:
            provider = provider_for_url(urls[0])
            return provider, f"{provider}-{service}"
    return _NO_SERVICE_PROVIDER, _NO_SERVICE_ADAPTER


def gmina_from_obszar(obszar: str) -> str:
    """Strip the gmina type prefix from the registry's ``obszar`` field."""
    text = obszar.strip()
    for prefix in ("gmina miejsko-wiejska ", "gmina miejska ", "gmina wiejska ", "gmina "):
        if text.casefold().startswith(prefix):
            return text[len(prefix) :].strip()
    return text


_JEDNOSTKA_PREFIXES: tuple[str, ...] = (
    "gmina miasta ",
    "gmina miasto ",
    "gmina ",
    "miasto ",
    "urząd miejski w ",
    "urząd miasta ",
    "urząd gminy ",
    "urząd gminy w ",
)


def gmina_from_jednostka(jednostka: str) -> str:
    """Fallback gmina name from the publishing office name."""
    text = jednostka.strip()
    for prefix in _JEDNOSTKA_PREFIXES:
        if text.casefold().startswith(prefix):
            return text[len(prefix) :].strip()
    return text


def _gmina(entry: EziudpEntry) -> str:
    return gmina_from_obszar(entry.obszar) or gmina_from_jednostka(entry.jednostka)


def normalize_entry(entry: EziudpEntry, voivodeship: Voivodeship) -> PlanSource:
    """Convert one registry record into a catalog entry."""
    kind = entry.kind
    if kind is None:
        raise ValueError(f"not a plan data set: {entry.zbior!r}")

    services = split_services(entry.uslugi)
    provider, adapter = _primary_access(services)
    source_id = entry.idiip or f"{kind}-{entry.teryt}-{entry.numer}"
    return PlanSource(
        id=source_id,
        kind=kind,
        voivodeship=voivodeship.id,
        teryt=entry.teryt,
        teryt_gmina=entry.gmina_teryt,
        gmina=_gmina(entry),
        powiat=None,
        organ=entry.organ,
        jednostka=entry.jednostka,
        regon=entry.regon,
        numer=entry.numer,
        provider=provider,
        adapter=adapter,
        services=services,
        data_zgloszenia=entry.data_zgloszenia,
        data_dodania=entry.data_dodania,
    )


def _freshness(source: PlanSource) -> tuple[str, str, str]:
    return (source.data_dodania or "", source.data_zgloszenia or "", source.id)


def dedupe_sources(sources: Iterable[PlanSource]) -> list[PlanSource]:
    """Keep one source per ``(teryt, kind)``, preferring the newest publication."""
    best: dict[tuple[str, str], PlanSource] = {}
    for source in sources:
        key = (source.teryt, source.kind)
        current = best.get(key)
        if current is None or _freshness(source) > _freshness(current):
            best[key] = source
    return sorted(
        best.values(),
        key=lambda source: (
            source.voivodeship,
            source.kind,
            source.gmina.casefold(),
            source.id,
        ),
    )


def normalize_entries(
    entries: Iterable[EziudpEntry],
    *,
    voivodeships: Sequence[Voivodeship] = VOIVODESHIPS,
) -> list[PlanSource]:
    """Normalise raw entries, dropping non-plan sets and out-of-scope teryts."""
    by_teryt = {voivodeship.teryt: voivodeship for voivodeship in voivodeships}
    sources: list[PlanSource] = []
    for entry in entries:
        kind = entry.kind
        if kind is None:
            continue
        voivodeship = by_teryt.get(entry.teryt[:2])
        if voivodeship is None:
            continue
        sources.append(normalize_entry(entry, voivodeship))
    return dedupe_sources(sources)


def collect_sources(
    client: EziudpClient,
    *,
    voivodeships: Sequence[Voivodeship] = VOIVODESHIPS,
) -> list[PlanSource]:
    """Fetch every configured voivodeship and plan set from EZiUDP."""
    entries: list[EziudpEntry] = []
    for voivodeship in voivodeships:
        for kind, zbior in PLAN_SETS.items():
            entries.extend(
                entry
                for entry in client.fetch_all(teryt=voivodeship.teryt, zbior=zbior)
                if entry.kind == kind
            )
    return normalize_entries(entries, voivodeships=voivodeships)


def coverage_summary(
    sources: Sequence[PlanSource],
    *,
    voivodeships: Sequence[Voivodeship] = VOIVODESHIPS,
) -> dict[str, Any]:
    """Counts by voivodeship, kind, provider and service type."""
    kinds = sorted(PLAN_KINDS)
    by_kind: dict[str, int] = dict.fromkeys(kinds, 0)
    by_voivodeship: dict[str, dict[str, int]] = {
        voivodeship.id: dict.fromkeys(kinds, 0) for voivodeship in voivodeships
    }
    by_provider: Counter[str] = Counter()
    by_adapter: Counter[str] = Counter()
    by_service: dict[str, dict[str, int]] = {
        kind: dict.fromkeys(SERVICE_TYPES, 0) for kind in kinds
    }
    by_voivodeship_service: dict[str, dict[str, dict[str, int]]] = {
        voivodeship.id: {kind: dict.fromkeys(SERVICE_TYPES, 0) for kind in kinds}
        for voivodeship in voivodeships
    }

    without_services = 0
    for source in sources:
        by_kind[source.kind] += 1
        by_voivodeship.setdefault(source.voivodeship, dict.fromkeys(kinds, 0))
        by_voivodeship[source.voivodeship][source.kind] += 1
        by_provider[source.provider] += 1
        by_adapter[source.adapter] += 1
        if not source.has_services:
            without_services += 1
            continue
        services = by_voivodeship_service.setdefault(
            source.voivodeship,
            {kind: dict.fromkeys(SERVICE_TYPES, 0) for kind in kinds},
        )
        for service, urls in source.services.items():
            if urls:
                by_service[source.kind][service] += 1
                services[source.kind][service] += 1

    return {
        "total": len(sources),
        "sources_without_services": without_services,
        "by_kind": by_kind,
        "by_voivodeship": by_voivodeship,
        "by_provider": dict(sorted(by_provider.items(), key=lambda item: (-item[1], item[0]))),
        "by_adapter": dict(sorted(by_adapter.items(), key=lambda item: (-item[1], item[0]))),
        "by_service": by_service,
        "by_voivodeship_service": by_voivodeship_service,
    }


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_payload(
    sources: Iterable[PlanSource],
    *,
    generated_at: str | None = None,
    voivodeships: Sequence[Voivodeship] = VOIVODESHIPS,
) -> dict[str, Any]:
    """Build the serialisable ``plans.json`` payload."""
    deduped = dedupe_sources(sources)
    return {
        "metadata": {
            "generated_at": generated_at or utc_now(),
            "api": {
                "url": BASE_URL,
                "rodzaj": "gminy",
                "format": "json",
                "page_size": DEFAULT_PAGE_SIZE,
            },
            "plan_sets": dict(PLAN_SETS),
            "voivodeships": [
                {"id": item.id, "name": item.name, "teryt": item.teryt} for item in voivodeships
            ],
        },
        "defaults": {
            "rps": 1.0,
            "refresh_minutes": 1440,
            "timeout_seconds": 25.0,
        },
        "sources": [source.to_dict() for source in deduped],
        "coverage": coverage_summary(deduped, voivodeships=voivodeships),
    }
