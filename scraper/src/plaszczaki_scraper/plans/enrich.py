"""Resolve plan documents for plot listings and persist ``listing_plan`` rows.

Four source families feed the table, in descending evidence order:

* the gmina vector WFS advertised in ``config/plans.json``, first through the
  generic provider adapter (:mod:`plaszczaki_scraper.plans.generic_wfs`) and
  then through the GISon-compatible layer names in
  :mod:`plaszczaki_scraper.plans.gison`,
* gmina WMS GetFeatureInfo when the gmina publishes only a rendered plan map
  (:mod:`plaszczaki_scraper.plans.wms`),
* the national Rejestr Urbanistyczny (RU) through
  :func:`plaszczaki_scraper.parcels.plans.lookup_plans`,
* curated BIP pages when no service answers
  (:mod:`plaszczaki_scraper.plans.bip`).

MPZP and POG are resolved separately, so a plot covered by both a binding local
plan and a general-plan project keeps both rows. Duplicate acts are collapsed by
uchwała/title/plan key inside one kind; the richest evidence wins, and a BIP
link never replaces a registry or service row. Zones are attached only when the
vector answer is unambiguous, and ``buildable_pct`` is left for an operator
override.

``config/plan_overrides.json`` is an operator escape hatch for parcels where
the published service is incomplete (for example a zone read from the raster
plan drawing). Overrides are merged into the resolved rows and are also able to
create a row when the service returns nothing. ``notes`` stays config-only: the
``listing_plan`` schema has no notes column yet.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, cast

import httpx

from plaszczaki_scraper.config import ConfigError, find_config_path
from plaszczaki_scraper.parcels.codes import MpzpStatus, plan_status, plan_status_label
from plaszczaki_scraper.parcels.config import ParcelConfig
from plaszczaki_scraper.parcels.plans import (
    PlanGroupObservation,
    PlanRecord,
    PlansObservation,
    lookup_plans,
)
from plaszczaki_scraper.parcels.store import ParcelStore
from plaszczaki_scraper.plans.bip import (
    BipPlanLink,
    BipSource,
    BipSourceKind,
    discover_bip,
    filter_bip_links,
    load_bip_sources,
)
from plaszczaki_scraper.plans.classify import (
    classify_mpzp,
    classify_pog,
    mpzp_zone_label,
    pog_zone_label,
)
from plaszczaki_scraper.plans.classify import (
    conflict as plan_conflict,
)
from plaszczaki_scraper.plans.config import (
    PLAN_KINDS,
    PLAN_SERVICES,
    PlanSourcesConfig,
)
from plaszczaki_scraper.plans.declared import (
    DeclaredSource,
    declared_for,
    load_declared_sources,
)
from plaszczaki_scraper.plans.emapa_pog import PogEntry, load_pog_directory
from plaszczaki_scraper.plans.extra_sources import (
    ExtraSource,
    load_extra_sources,
)
from plaszczaki_scraper.plans.extra_sources import (
    sources_for as extra_sources_for,
)
from plaszczaki_scraper.plans.generic_wfs import (
    CapabilitiesCache,
    default_capabilities_cache_dir,
)
from plaszczaki_scraper.plans.gison import (
    DEFAULT_RADIUS_M,
    PlanAct,
    PlanKind,
    PlanZone,
    point_to_3857,
)
from plaszczaki_scraper.plans.gison import resolve_plans as gison_resolve_plans
from plaszczaki_scraper.plans.gison import resolve_zones as gison_resolve_zones
from plaszczaki_scraper.plans.krakow import (
    KRAKOW_WFS_URL,
    KrakowPlan,
    resolve_krakow_plans,
)
from plaszczaki_scraper.plans.krakow import plan_teryt as krakow_plan_teryt
from plaszczaki_scraper.plans.national import (
    NationalPlan,
    resolve_kimpzp,
    resolve_pog,
)
from plaszczaki_scraper.plans.pog_wfs import RU_POG_WFS_URL
from plaszczaki_scraper.plans.pog_wfs import resolve_pog as resolve_pog_wfs
from plaszczaki_scraper.plans.service_cache import ServiceFailureCache
from plaszczaki_scraper.plans.wms import PlanSourceDiagnostic, resolve_wms_plans
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

#: Shared capabilities caches. A gmina has many listings, so caching the WFS
#: and WMS capabilities on disk removes one large download per listing.
_CAPABILITIES_CACHE: CapabilitiesCache | None = None
_WMS_CAPABILITIES_CACHE: CapabilitiesCache | None = None
_SERVICE_FAILURES: ServiceFailureCache | None = None
_EXTRA_SOURCES: list[ExtraSource] | None = None
_DECLARED_SOURCES: list[DeclaredSource] | None = None
_POG_DIRECTORY: dict[str, PogEntry] | None = None
_CACHE_LOCK = threading.Lock()

#: Browser rendering is heavy; keep only a couple of pages in flight.
_BIP_RENDER_SEMAPHORE = threading.Semaphore(2)


def _capabilities_cache() -> CapabilitiesCache:
    global _CAPABILITIES_CACHE
    with _CACHE_LOCK:
        if _CAPABILITIES_CACHE is None:
            _CAPABILITIES_CACHE = CapabilitiesCache(default_capabilities_cache_dir())
        return _CAPABILITIES_CACHE


def _wms_capabilities_cache() -> CapabilitiesCache:
    global _WMS_CAPABILITIES_CACHE
    with _CACHE_LOCK:
        if _WMS_CAPABILITIES_CACHE is None:
            _WMS_CAPABILITIES_CACHE = CapabilitiesCache(
                default_capabilities_cache_dir(), prefix="wms"
            )
        return _WMS_CAPABILITIES_CACHE


def _service_failure_cache() -> ServiceFailureCache:
    global _SERVICE_FAILURES
    with _CACHE_LOCK:
        if _SERVICE_FAILURES is None:
            _SERVICE_FAILURES = ServiceFailureCache()
        return _SERVICE_FAILURES


def _extra_sources() -> list[ExtraSource]:
    global _EXTRA_SOURCES
    with _CACHE_LOCK:
        if _EXTRA_SOURCES is None:
            _EXTRA_SOURCES = load_extra_sources()
        return _EXTRA_SOURCES


def _declared_sources() -> list[DeclaredSource]:
    global _DECLARED_SOURCES
    with _CACHE_LOCK:
        if _DECLARED_SOURCES is None:
            _DECLARED_SOURCES = load_declared_sources()
        return _DECLARED_SOURCES


def _pog_directory() -> dict[str, PogEntry]:
    global _POG_DIRECTORY
    with _CACHE_LOCK:
        cached = _POG_DIRECTORY
    if cached is not None:
        return cached
    loaded = load_pog_directory()
    with _CACHE_LOCK:
        if _POG_DIRECTORY is None:
            _POG_DIRECTORY = loaded
        return _POG_DIRECTORY


PLAN_OVERRIDES_RELATIVE_PATH = Path("config") / "plan_overrides.json"

RU_SOURCE = "Rejestr Urbanistyczny"
GMINA_SOURCE = "gmina WFS"
GMINA_WMS_SOURCE = "gmina WMS"
BIP_SOURCE = "BIP"
KRAKOW_SOURCE = "Kraków MSIP WFS"
KIMPZP_SOURCE = "KIMPZP WMS"
POG_WMS_SOURCE = "POG WMS"
EMAPA_SOURCE = "e-mapa POG"
DECLARED_SOURCE = "BIP/Rejestr (deklaracja)"
POG_WFS_SOURCE = "POG WFS"

# Evidence richness used when several sources describe the same act. A vector
# WFS row wins over a WMS attribute read, which in turn wins over the national
# registry's coverage-only record. A BIP link is declared evidence only, so it
# fills gaps but never replaces a registry or service row.
_BIP_RICHNESS = 0
_RU_RICHNESS = 1
_WMS_RICHNESS = 2
_WFS_RICHNESS = 3
_OVERRIDE_RICHNESS = 4

_WFS_ACT_KINDS = frozenset({"mpzp", "pog"})

# BIP labels are coarse; project evidence is checked before binding evidence so
# "projekt uchwały" is never promoted to an adopted plan.
_BIP_PROJECT_TOKENS = (
    "projekt",
    "opracow",
    "przyjmow",
    "sporz",
    "konsultac",
    "wyloz",
    "wyłoż",
)
_BIP_BINDING_TOKENS = (
    "uchwalon",
    "obowiaz",
    "obowiąz",
    "przyjet",
    "przyjęt",
)

PLAN_ROLES = frozenset({"binding", "project", "study", "archived"})
PLAN_METHODS = frozenset({"vector", "raster", "declared", "coverage_only"})
PLAN_CONFIDENCES = frozenset({"low", "medium", "high"})

_ROLE_BY_STATUS: dict[str, str] = {
    "binding": "binding",
    "adoption": "project",
    "in_progress": "project",
    "obsolete": "archived",
}

_OVERRIDE_KEYS = {
    "kind",
    "plan_key",
    "uchwala",
    "title",
    "role",
    "status",
    "zone_symbol",
    "zone_label",
    "buildable_pct",
    "method",
    "confidence",
    "source",
    "source_url",
    "valid_from",
    "valid_to",
    "notes",
}

# An act id carries a version suffix such as ``_20261126T025245`` that the
# service rewrites whenever the dataset is republished. Dropping it keeps a
# stable key for ``listing_plan`` and for overrides.
_ACT_VERSION = re.compile(r"_\d{8}T\d{6}$")
_UCHWALA = re.compile(r"uchwa[łl]a\s+nr\s+([^\s,;()]+)", re.IGNORECASE)
_NON_KEY_CHARS = re.compile(r"[^0-9a-ząćęłńóśźż]+")


class PlanResolveError(RuntimeError):
    """Raised when every plan source failed for one listing."""


@dataclass(frozen=True, slots=True)
class PlanCandidate:
    """The listing fields needed to resolve its plan documents."""

    listing_id: int
    parcel_id: str
    lat: float
    lng: float


@dataclass(frozen=True, slots=True)
class GminaSource:
    """One advertised gmina endpoint for a plan kind."""

    kind: str
    service: str
    url: str
    provider: str
    adapter: str


def _load_generic_wfs() -> Any:
    """Return the optional generic WFS module without making it a hard import.

    The module is developed alongside this resolver; keeping the import lazy
    lets either side land first while tests can inject a fake implementation.
    """
    try:
        return importlib.import_module("plaszczaki_scraper.plans.generic_wfs")
    except ImportError:
        return None


generic_wfs: Any = _load_generic_wfs()


@dataclass(frozen=True, slots=True)
class PlanOverride:
    """One operator override, keyed by the parcel of the listing."""

    kind: str | None = None
    plan_key: str | None = None
    uchwala: str | None = None
    title: str | None = None
    role: str | None = None
    status: str | None = None
    zone_symbol: str | None = None
    zone_label: str | None = None
    buildable_pct: float | None = None
    method: str | None = None
    confidence: str | None = None
    source: str | None = None
    source_url: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    notes: str | None = None


@dataclass(slots=True)
class _PlanEntry:
    """A plan row under construction, before it becomes a plain dict."""

    kind: str
    plan_key: str
    role: str
    status: str | None = None
    zone_symbol: str | None = None
    zone_label: str | None = None
    buildable_pct: float | None = None
    method: str | None = "coverage_only"
    confidence: str | None = "medium"
    source: str | None = None
    source_url: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    match_keys: tuple[str, ...] = ()
    uchwala: str | None = None
    details: dict[str, Any] | None = None
    richness: int = _RU_RICHNESS
    origin: str = "ru"

    def as_row(self, observed_at: int) -> dict[str, Any]:
        return {
            "plan_key": self.plan_key,
            "kind": self.kind,
            "role": self.role,
            "status": self.status,
            "zone_symbol": self.zone_symbol,
            "zone_label": self.zone_label,
            "buildable_pct": self.buildable_pct,
            "method": self.method,
            "confidence": self.confidence,
            "source": self.source,
            "source_url": self.source_url,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "details": self.details,
            "observed_at": observed_at,
        }


def _ms_now() -> int:
    return int(time.time() * 1000)


def parcel_teryt(parcel_id: str) -> str:
    """Return the six-digit gmina prefix of a cadastral parcel identifier."""
    return parcel_id.split("_", 1)[0][:6]


def _normalize_key(text: str | None) -> str:
    if not text:
        return ""
    folded = text.casefold()
    folded = folded.replace("uchwała nr", " ").replace("uchwala nr", " ")
    return _NON_KEY_CHARS.sub(" ", folded).strip()


def _uchwala_from_text(text: str | None) -> str | None:
    if not text:
        return None
    match = _UCHWALA.search(text)
    return match.group(1).strip() if match else None


def _match_keys(uchwala: str | None, title: str | None, plan_key: str | None) -> tuple[str, ...]:
    candidates = (
        _normalize_key(uchwala),
        _normalize_key(_uchwala_from_text(title)),
        _normalize_key(title),
        _normalize_key(plan_key),
    )
    return tuple(dict.fromkeys(key for key in candidates if key))


def _role_for_status(status: str, *, fallback: str = "binding") -> str:
    return _ROLE_BY_STATUS.get(status, fallback)


def _gmina_status(text: str) -> MpzpStatus:
    """Map a gmina status label to a plan status, tolerating older wording."""
    status = plan_status(text)
    if status != "unknown":
        return status
    folded = text.casefold()
    if any(token in folded for token in ("uchylon", "nieaktualn", "archiwal")):
        return "obsolete"
    if any(token in folded for token in ("opracow", "przyjmow", "projekt", "sporzadzan")):
        return "in_progress"
    if any(token in folded for token in ("obowiąz", "obowiaz", "wiążą", "wiaz")):
        return "binding"
    return "unknown"


def _stable_plan_key(act: PlanAct) -> str:
    key = act.id.strip()
    return _ACT_VERSION.sub("", key) or key


# ---------------------------------------------------------------------------
# Rejestr Urbanistyczny
# ---------------------------------------------------------------------------


def _ru_entries(observation: PlansObservation) -> list[_PlanEntry]:
    entries: list[_PlanEntry] = []
    for key, group in observation.groups.items():
        if key not in {"mpzp", "pog"}:
            continue
        for plan in group.plans:
            status = plan.status
            uchwala = _uchwala_from_text(plan.title)
            entries.append(
                _PlanEntry(
                    kind=key,
                    plan_key=plan.id,
                    role=_role_for_status(status),
                    status=plan_status_label(status),
                    method="coverage_only",
                    confidence="high" if status == "binding" else "medium",
                    source=RU_SOURCE,
                    source_url=plan.url or None,
                    valid_from=plan.valid_from,
                    valid_to=plan.valid_to,
                    match_keys=_match_keys(uchwala, plan.title, plan.id),
                )
            )
    return entries


def _cached_observation(
    store: Any,
    parcel_config: ParcelConfig,
    parcel_id: str,
    now: int,
) -> PlansObservation | None:
    """Reuse the plan observation the parcel stage already cached, if any."""
    if store is None:
        return None
    payload = store.cache_get(f"plans:{parcel_id}", now=now)
    if not isinstance(payload, dict):
        return None
    raw_groups = payload.get("groups")
    if not isinstance(raw_groups, dict):
        return None

    groups: dict[str, PlanGroupObservation] = {}
    for plan_group in parcel_config.plan_groups:
        raw = raw_groups.get(plan_group.key)
        if not isinstance(raw, dict):
            groups[plan_group.key] = PlanGroupObservation(
                key=plan_group.key,
                group=plan_group.group,
                label=plan_group.label,
                status="none",
            )
            continue
        plans = tuple(
            PlanRecord(
                id=str(item.get("id") or ""),
                title=str(item.get("title") or ""),
                status=plan_status(item.get("status")),
                valid_from=item.get("validFrom"),
                valid_to=item.get("validTo"),
                publish_date=item.get("publishDate"),
                url=str(item.get("url") or ""),
            )
            for item in raw.get("plans", [])
            if isinstance(item, dict)
        )
        groups[plan_group.key] = PlanGroupObservation(
            key=plan_group.key,
            group=plan_group.group,
            label=str(raw.get("label") or plan_group.label),
            status=plan_status(raw.get("status")),
            plans=plans,
            source_date=raw.get("source_date"),
            teryt=raw.get("teryt"),
        )
    return PlansObservation(groups=groups)


# ---------------------------------------------------------------------------
# Gmina WFS / WMS sources
# ---------------------------------------------------------------------------


def gmina_sources(
    plan_config: PlanSourcesConfig,
    teryt: str,
    kind: str,
) -> list[GminaSource]:
    """Return every WFS and WMS endpoint advertised for a gmina plan kind.

    All endpoints are kept (not just the GISon one) so the resolver can try the
    whole catalogue. Duplicate ``(service, url)`` pairs are collapsed, and the
    result is ordered WFS first, then WMS; insertion order inside each service
    follows ``plans.json`` so the output is deterministic.
    """
    sources: list[GminaSource] = []
    seen: set[tuple[str, str]] = set()
    lookup_teryt = krakow_plan_teryt(teryt)
    # Curated, live-verified services come first: the generated registry may
    # list a stale or broken URL (http timeouts, invalid certificates).
    extras = extra_sources_for(_extra_sources(), lookup_teryt, kind)
    for extra in extras:
        key = (extra.service, extra.url.rstrip("/"))
        if key in seen:
            continue
        seen.add(key)
        sources.append(
            GminaSource(
                kind=kind,
                service=extra.service,
                url=extra.url,
                provider=extra.provider,
                adapter=extra.adapter,
            )
        )
    # A curated endpoint replaces the generated one for the same service: the
    # generated URL may be the stale http/timeout variant of the same service.
    replaced_services = {extra.service for extra in extras}
    for source in plan_config.sources.values():
        if source.teryt_gmina != lookup_teryt or source.kind != kind:
            continue
        for service in ("wfs", "wms"):
            if service in replaced_services:
                continue
            for url in source.services.get(service, ()):
                key = (service, url.rstrip("/"))
                if key in seen:
                    continue
                seen.add(key)
                sources.append(
                    GminaSource(
                        kind=kind,
                        service=service,
                        url=url,
                        provider=source.provider,
                        adapter=source.adapter,
                    )
                )
    if lookup_teryt == "126101" and kind == "mpzp":
        key = ("wfs", KRAKOW_WFS_URL.rstrip("/"))
        if key not in seen:
            seen.add(key)
            sources.append(
                GminaSource(
                    kind=kind,
                    service="wfs",
                    url=KRAKOW_WFS_URL,
                    provider=KRAKOW_SOURCE,
                    adapter="krakow-wfs",
                )
            )
    sources.sort(key=lambda item: 0 if item.service == "wfs" else 1)
    return sources


def _act_entries(
    act: PlanAct,
    *,
    source: str,
    method: str,
    confidence: str,
    richness: int,
    origin: str,
    kind: str | None = None,
) -> list[_PlanEntry]:
    status = _gmina_status(act.status)
    status_text = act.status.strip() or plan_status_label(status)
    return [
        _PlanEntry(
            kind=kind or act.kind,
            plan_key=_stable_plan_key(act),
            role=_role_for_status(status),
            status=status_text,
            method=method,
            confidence=confidence,
            source=source,
            source_url=act.source_url or None,
            valid_from=act.valid_from,
            valid_to=act.valid_to,
            match_keys=_match_keys(act.uchwala, act.title, _stable_plan_key(act)),
            uchwala=act.uchwala,
            richness=richness,
            origin=origin,
        )
    ]


def _krakow_entry(plan: KrakowPlan, *, kind: str) -> _PlanEntry:
    return _PlanEntry(
        kind=kind,
        plan_key=plan.plan_key,
        role="binding",
        status="prawnie wiążący lub realizowany",
        zone_symbol=plan.zone_symbol,
        zone_label=plan.zone_label,
        method="vector",
        confidence="high",
        source=KRAKOW_SOURCE,
        source_url=plan.source_url,
        valid_from=plan.valid_from,
        match_keys=_match_keys(None, plan.title, plan.plan_key),
        richness=_WFS_RICHNESS,
        origin="wfs",
    )


def _emapa_pog_row(entry: PogEntry) -> _PlanEntry:
    return _PlanEntry(
        kind="pog",
        plan_key=entry.plan_key,
        role=entry.role,
        status=entry.status_text,
        method="declared",
        confidence="medium" if entry.role == "binding" else "low",
        source=EMAPA_SOURCE,
        source_url=entry.url,
        match_keys=_match_keys(None, entry.title, entry.plan_key),
        richness=_BIP_RICHNESS,
        origin="bip",
    )


def _declared_entries(teryt: str, kind: str) -> list[_PlanEntry]:
    entries: list[_PlanEntry] = []
    for source in declared_for(_declared_sources(), teryt, kind):
        plan_key = f"declared:{source.teryt}:{_slug_text(source.title)}"
        entries.append(
            _PlanEntry(
                kind=source.kind,
                plan_key=plan_key,
                role=source.role,
                status=source.status or None,
                method="declared",
                confidence="low",
                source=DECLARED_SOURCE,
                source_url=source.url,
                match_keys=_match_keys(None, source.title, plan_key),
                richness=_BIP_RICHNESS,
                origin="bip",
            )
        )
    return entries


def _slug_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:80]


def _national_entry(plan: NationalPlan) -> _PlanEntry:
    source = POG_WMS_SOURCE if plan.kind == "pog" else KIMPZP_SOURCE
    return _PlanEntry(
        kind=plan.kind,
        plan_key=plan.plan_key,
        role="binding",
        status="uchwalony",
        zone_symbol=plan.zone_symbol,
        zone_label=plan.zone_label,
        method="vector" if plan.zone_symbol else "coverage_only",
        confidence="medium",
        source=source,
        source_url=plan.source_url,
        valid_from=plan.valid_from,
        match_keys=_match_keys(plan.uchwala, plan.title, plan.plan_key),
        richness=_WMS_RICHNESS,
        origin="wms",
    )


def _resolve_national_entries(
    client: httpx.Client,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
    sink: list[PlanSourceDiagnostic],
) -> list[_PlanEntry]:
    """Try the national KIMPZP / POG WMS before falling back to BIP."""
    source = POG_WMS_SOURCE if kind == "pog" else KIMPZP_SOURCE
    url = (
        "https://mapy.geoportal.gov.pl/wss/ext/PlanyOgolneGmin"
        if kind == "pog"
        else "https://mapy.geoportal.gov.pl/wss/ext/"
        "KrajowaIntegracjaMiejscowychPlanowZagospodarowaniaPrzestrzennego"
    )
    resolve = resolve_pog if kind == "pog" else resolve_kimpzp
    try:
        plans = resolve(
            client,
            lat=lat,
            lng=lng,
            kind=kind,
            timeout=timeout,
            limiter=limiter,
            rps=rps,
        )
    except Exception as exc:
        logger.debug("national plan lookup failed for %s", source, exc_info=True)
        sink.append(PlanSourceDiagnostic(source, url, "error", _short_error(exc)))
        return []
    if not plans:
        # A quiet miss: most plots are simply outside every plan, and the
        # national services answer that for hundreds of listings per gmina.
        return []
    sink.append(PlanSourceDiagnostic(source, url, "ok", f"{len(plans)} act(s)"))
    return [_national_entry(plan) for plan in plans]


def _gmina_entries(act: PlanAct, *, kind: str | None = None) -> list[_PlanEntry]:
    return _act_entries(
        act,
        source=GMINA_SOURCE,
        method="vector",
        confidence="high" if _gmina_status(act.status) == "binding" else "medium",
        richness=_WFS_RICHNESS,
        origin="wfs",
        kind=kind,
    )


def _wms_entries(act: PlanAct, *, kind: str | None = None) -> list[_PlanEntry]:
    return _act_entries(
        act,
        source=GMINA_WMS_SOURCE,
        method="coverage_only",
        confidence="medium",
        richness=_WMS_RICHNESS,
        origin="wms",
        kind=kind,
    )


def _load_bip_sources_safe() -> list[BipSource]:
    try:
        return load_bip_sources()
    except Exception as exc:
        logger.warning("BIP plan source registry unavailable: %s", _short_error(exc))
        return []


def _bip_sources_for(
    sources: list[BipSource],
    teryt: str,
    kind: str,
) -> list[BipSource]:
    return [source for source in sources if source.teryt == teryt and source.kind in {kind, "both"}]


def _bip_role(link: BipPlanLink) -> str | None:
    haystack = f"{link.title} {link.status_text or ''}".casefold()
    if any(token in haystack for token in _BIP_PROJECT_TOKENS):
        return "project"
    if any(token in haystack for token in _BIP_BINDING_TOKENS):
        return "binding"
    return None


def _bip_plan_key(link: BipPlanLink, kind: str) -> str:
    identity = link.uchwala or link.url
    digest = hashlib.sha1(f"{kind}|{identity}".encode()).hexdigest()[:16]
    return f"bip:{digest}"


def _bip_entries(link: BipPlanLink, *, kind: str) -> list[_PlanEntry]:
    title = (link.title or "").strip()
    if (
        not title
        or title.casefold().startswith("http")
        or title.casefold()
        in {
            "planowanie przestrzenne",
            "planowanie przestrzenne.",
        }
    ):
        return []
    role = _bip_role(link)
    if role is None:
        return []
    plan_key = _bip_plan_key(link, kind)
    return [
        _PlanEntry(
            kind=kind,
            plan_key=plan_key,
            role=role,
            status=link.status_text,
            # BIP has no zone data; use the link title as the display heading.
            zone_label=link.title,
            method="declared",
            confidence="low",
            source=BIP_SOURCE,
            source_url=link.url,
            match_keys=_match_keys(link.uchwala, link.title, plan_key),
            richness=_BIP_RICHNESS,
            origin="bip",
        )
    ]


_BIP_SKIP_TOKENS = (
    "przystapieni",
    "przystąpieni",
    "obwieszczeni",
    "wykaz wniosk",
    "wykaz wniosków",
    "wniosk o sporz",
    "wniosków o sporz",
)

_BIP_PREFERRED_TOKENS = (
    "plan ogólny",
    "plan ogolny",
    "miejscowy plan",
    "miejscowe plany",
    "rejestr uchwał",
    "rejestr uchwal",
    "mpzp",
    "pog",
)


def _select_bip_links(links: list[BipPlanLink], *, kind: str, limit: int = 2) -> list[BipPlanLink]:
    """Prefer the main plan list over navigation/notice sub-pages."""

    def haystack(link: BipPlanLink) -> str:
        return f"{link.title} {link.status_text or ''}".casefold()

    def unusable(link: BipPlanLink) -> bool:
        title = (link.title or "").strip().casefold()
        return (
            not title
            or title.startswith("http")
            or title in {"planowanie przestrzenne", "planowanie przestrzenne."}
        )

    candidates = [link for link in links if not unusable(link)]
    preferred = [
        link
        for link in candidates
        if any(token in haystack(link) for token in _BIP_PREFERRED_TOKENS)
    ]
    selected = [
        link
        for link in (preferred or candidates)
        if not any(token in haystack(link) for token in _BIP_SKIP_TOKENS)
    ]
    if kind == "pog":
        limit = 1
    return (selected or candidates or links)[:limit]


def _discover_bip_source(
    client: httpx.Client,
    source: BipSource,
    *,
    kind: str,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
    store: Any = None,
) -> tuple[list[BipPlanLink], PlanSourceDiagnostic]:
    cache_key = f"bip:{source.url}:{kind}"
    if store is not None:
        cached = store.cache_get(cache_key)
        if isinstance(cached, dict):
            try:
                cached_links = [BipPlanLink(**item) for item in cached.get("links", [])]
                cached_diagnostic = PlanSourceDiagnostic(**cached["diagnostic"])
                return cached_links, cached_diagnostic
            except TypeError, KeyError:
                logger.debug("ignoring malformed BIP cache entry for %s", source.url)

    try:
        if getattr(source, "render", False):
            with _BIP_RENDER_SEMAPHORE:
                discovery = discover_bip(
                    client,
                    source,
                    timeout=timeout,
                    limiter=limiter,
                    rps=rps,
                )
        else:
            discovery = discover_bip(
                client,
                source,
                timeout=timeout,
                limiter=limiter,
                rps=rps,
            )
    except Exception as exc:
        diagnostic = PlanSourceDiagnostic(BIP_SOURCE, source.url, "error", _short_error(exc))
        if store is not None:
            store.cache_set(cache_key, {"links": [], "diagnostic": asdict(diagnostic)}, 86400)
        return [], diagnostic

    links = filter_bip_links(
        discovery.links,
        kind=cast("BipSourceKind", kind),
        limit=20,
    )
    links = _select_bip_links(links, kind=kind, limit=2)
    diagnostic = discovery.diagnostic
    status = diagnostic.status
    reason = diagnostic.reason
    if status == "ok" and not links:
        status = "empty"
        reason = f"{reason}; no {kind} link on the page"
    diagnostic = PlanSourceDiagnostic(BIP_SOURCE, source.url, status, reason)
    if store is not None:
        store.cache_set(
            cache_key,
            {
                "links": [asdict(link) for link in links],
                "diagnostic": asdict(diagnostic),
            },
            7 * 86400 if status != "error" else 86400,
        )
    return links, diagnostic


def _normalise_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _zones_containing(zones: list[PlanZone], x: float, y: float) -> list[PlanZone]:
    """Keep zones whose polygon contains the point.

    The WFS bbox query returns every zone intersecting a ~200 m box, so a single
    point usually yields several neighbours. Assigning a zone only when exactly
    one polygon contains the point removes that ambiguity; attribute-only zones
    (no geometry) keep the old behaviour.
    """
    containing = [zone for zone in zones if zone.geometry and _rings_contain(zone.geometry, x, y)]
    if containing:
        return containing
    return [zone for zone in zones if not zone.geometry]


def _rings_contain(rings: tuple[tuple[tuple[float, float], ...], ...], x: float, y: float) -> bool:
    """Even-odd point-in-polygon across every ring (holes cancel out)."""
    inside = False
    for ring in rings:
        if len(ring) < 3:
            continue
        for index in range(len(ring)):
            x1, y1 = ring[index - 1]
            x2, y2 = ring[index]
            if (y1 > y) != (y2 > y):
                cross = (x2 - x1) * (y - y1) / (y2 - y1) + x1
                if x < cross:
                    inside = not inside
    return inside


def _assign_zones(entries: list[_PlanEntry], zones: list[PlanZone]) -> None:
    """Attach vector zones to the act they describe.

    A point can sit in several overlapping zones (one per plan), so zones are
    matched to entries through the shared uchwała/title keys instead of relying
    on there being exactly one zone in the bbox.
    """
    gmina = [entry for entry in entries if entry.origin == "wfs"]
    usable = [zone for zone in zones if zone.symbol or zone.designation]
    if not gmina or not usable:
        return
    if len(gmina) == 1 and len(usable) == 1:
        zone = usable[0]
        gmina[0].zone_symbol = gmina[0].zone_symbol or zone.symbol
        gmina[0].zone_label = gmina[0].zone_label or zone.designation
        return
    for zone in usable:
        numbers = {
            _normalise_text(str(value))
            for key, value in zone.properties.items()
            if "uch" in key.casefold() and value
        }
        target = next(
            (
                entry
                for entry in gmina
                if entry.zone_symbol is None
                and entry.uchwala
                and _normalise_text(entry.uchwala) in numbers
            ),
            None,
        )
        if target is None:
            haystack = " ".join(str(value) for value in zone.properties.values())
            normalised = _normalise_text(haystack)
            target = next(
                (
                    entry
                    for entry in gmina
                    if entry.zone_symbol is None
                    and entry.plan_key
                    and _normalise_text(entry.plan_key) in normalised
                ),
                None,
            )
        if target is not None:
            target.zone_symbol = target.zone_symbol or zone.symbol
            target.zone_label = target.zone_label or zone.designation


def _zones_for_point(
    client: httpx.Client,
    refs: list[GminaSource],
    *,
    bbox_3857: tuple[float, float, float, float],
    limiter: HostRateLimiter | None,
    rps: float | None,
    timeout: float,
) -> list[PlanZone]:
    if not refs:
        return []
    zones: list[PlanZone] = []
    for ref in refs:
        generic = generic_wfs
        if generic is not None:
            try:
                generic_zones = list(
                    generic.resolve_zones(
                        client,
                        ref.url,
                        bbox_3857=bbox_3857,
                        limit=200,
                        cache=_capabilities_cache(),
                        limiter=limiter,
                        rps=rps,
                        timeout=timeout,
                    )
                )
                if generic_zones:
                    zones.extend(generic_zones)
                    continue
            except Exception:
                logger.debug("generic WFS zones failed for %s", ref.url, exc_info=True)
        if ref.adapter != "gison-wfs" and generic is not None:
            # The GISon layer names only make sense on a GISon endpoint.
            continue
        try:
            zones.extend(
                gison_resolve_zones(
                    client,
                    ref.url,
                    bbox_3857=bbox_3857,
                    limiter=limiter,
                    rps=rps,
                    timeout=timeout,
                )
            )
        except Exception:
            logger.warning("plan zone lookup failed for %s", ref.url, exc_info=True)
    return zones


# ---------------------------------------------------------------------------
# Deduplication and overrides
# ---------------------------------------------------------------------------


def _dedupe(entries: list[_PlanEntry]) -> list[_PlanEntry]:
    """Collapse duplicate acts by uchwała/title/key, keeping the richest row.

    Sources are visited richest first, so a vector WFS act replaces a WMS or
    Rejestr Urbanistyczny record for the same uchwała. MPZP and POG never merge
    because the match key is scoped to the plan kind.
    """
    ordered = sorted(enumerate(entries), key=lambda item: (-item[1].richness, item[0]))
    claimed: dict[tuple[str, str], _PlanEntry] = {}
    result: list[_PlanEntry] = []
    for _index, entry in ordered:
        target: _PlanEntry | None = None
        for key in entry.match_keys:
            target = claimed.get((entry.kind, key))
            if target is not None:
                break
        if target is None:
            target = entry
            result.append(entry)
        else:
            _fill_missing(target, entry)
        for key in entry.match_keys:
            claimed.setdefault((entry.kind, key), target)
    return result


def _fill_missing(target: _PlanEntry, other: _PlanEntry) -> None:
    """Copy details the richer row did not carry, never overwrite it."""
    unknown_status = plan_status_label("unknown")
    for name in (
        "status",
        "zone_symbol",
        "zone_label",
        "source_url",
        "valid_from",
        "valid_to",
    ):
        current = getattr(target, name)
        incoming = getattr(other, name)
        missing = not current or (name == "status" and current == unknown_status)
        if missing and incoming:
            setattr(target, name, incoming)
    if target.details is None and other.details is not None:
        target.details = other.details
    target.match_keys = tuple(dict.fromkeys((*target.match_keys, *other.match_keys)))


def _override_matches(override: PlanOverride, entry: _PlanEntry) -> bool:
    if override.kind and override.kind != entry.kind:
        return False
    entry_key = _normalize_key(entry.plan_key)
    if override.plan_key:
        wanted = _normalize_key(override.plan_key)
        return bool(
            wanted
            and (
                entry_key == wanted
                or wanted in entry.match_keys
                or (len(wanted) >= 8 and entry_key.endswith(wanted))
            )
        )
    if override.uchwala:
        return _normalize_key(override.uchwala) in entry.match_keys
    if override.title:
        return _normalize_key(override.title) in entry.match_keys
    return True


def _merge_override(entry: _PlanEntry, override: PlanOverride) -> None:
    for name in (
        "status",
        "zone_symbol",
        "zone_label",
        "buildable_pct",
        "method",
        "confidence",
        "source",
        "source_url",
        "valid_from",
        "valid_to",
    ):
        value = getattr(override, name)
        if value is not None:
            setattr(entry, name, value)
    if override.role is not None:
        entry.role = override.role


def _entry_from_override(override: PlanOverride) -> _PlanEntry | None:
    """Create a row from an override when the services returned nothing."""
    if not override.kind:
        return None
    plan_key = override.plan_key
    if not plan_key and override.uchwala:
        plan_key = f"uchwala:{_normalize_key(override.uchwala)}"
    if not plan_key:
        return None
    return _PlanEntry(
        kind=override.kind,
        plan_key=plan_key,
        role=override.role or "binding",
        status=override.status,
        zone_symbol=override.zone_symbol,
        zone_label=override.zone_label,
        buildable_pct=override.buildable_pct,
        method=override.method or "declared",
        confidence=override.confidence or "medium",
        source=override.source or "override",
        source_url=override.source_url,
        valid_from=override.valid_from,
        valid_to=override.valid_to,
        match_keys=_match_keys(override.uchwala, override.title, plan_key),
        richness=_OVERRIDE_RICHNESS,
        origin="override",
    )


def _apply_overrides(
    entries: list[_PlanEntry],
    overrides: dict[str, tuple[PlanOverride, ...]],
    parcel_id: str,
) -> None:
    for override in overrides.get(parcel_id, ()):
        matched = [entry for entry in entries if _override_matches(override, entry)]
        if matched:
            for entry in matched:
                _merge_override(entry, override)
            continue
        created = _entry_from_override(override)
        if created is not None:
            entries.append(created)


# ---------------------------------------------------------------------------
# Override configuration
# ---------------------------------------------------------------------------


def _overrides_path(path: Path | None, root: Path | None) -> Path | None:
    if path is not None:
        return Path(path).expanduser().resolve()
    if root is not None:
        for candidate in (
            root / PLAN_OVERRIDES_RELATIVE_PATH,
            root / PLAN_OVERRIDES_RELATIVE_PATH.name,
        ):
            if candidate.is_file():
                return candidate
        return None
    try:
        return find_config_path(PLAN_OVERRIDES_RELATIVE_PATH)
    except ConfigError:
        return None


def _optional_string(item: dict[str, Any], key: str, context: str) -> str | None:
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{context}.{key} must be a string or null")
    return value.strip() or None


def _parse_override(item: Any, context: str) -> PlanOverride:
    if not isinstance(item, dict):
        raise ConfigError(f"{context} must be an object")
    unknown = set(item) - _OVERRIDE_KEYS
    if unknown:
        raise ConfigError(f"Unknown keys in {context}: {sorted(unknown)}")

    kind = _optional_string(item, "kind", context)
    if kind is not None and kind not in PLAN_KINDS:
        raise ConfigError(f"{context}.kind must be one of {sorted(PLAN_KINDS)}")
    role = _optional_string(item, "role", context)
    if role is not None and role not in PLAN_ROLES:
        raise ConfigError(f"{context}.role must be one of {sorted(PLAN_ROLES)}")
    method = _optional_string(item, "method", context)
    if method is not None and method not in PLAN_METHODS:
        raise ConfigError(f"{context}.method must be one of {sorted(PLAN_METHODS)}")
    confidence = _optional_string(item, "confidence", context)
    if confidence is not None and confidence not in PLAN_CONFIDENCES:
        raise ConfigError(f"{context}.confidence must be one of {sorted(PLAN_CONFIDENCES)}")

    raw_pct = item.get("buildable_pct")
    buildable_pct: float | None = None
    if raw_pct is not None:
        if (
            not isinstance(raw_pct, int | float)
            or isinstance(raw_pct, bool)
            or not 0 <= float(raw_pct) <= 100
        ):
            raise ConfigError(f"{context}.buildable_pct must be a number between 0 and 100")
        buildable_pct = float(raw_pct)

    return PlanOverride(
        kind=kind,
        plan_key=_optional_string(item, "plan_key", context),
        uchwala=_optional_string(item, "uchwala", context),
        title=_optional_string(item, "title", context),
        role=role,
        status=_optional_string(item, "status", context),
        zone_symbol=_optional_string(item, "zone_symbol", context),
        zone_label=_optional_string(item, "zone_label", context),
        buildable_pct=buildable_pct,
        method=method,
        confidence=confidence,
        source=_optional_string(item, "source", context),
        source_url=_optional_string(item, "source_url", context),
        valid_from=_optional_string(item, "valid_from", context),
        valid_to=_optional_string(item, "valid_to", context),
        notes=_optional_string(item, "notes", context),
    )


def parse_plan_overrides(payload: Any) -> dict[str, tuple[PlanOverride, ...]]:
    """Validate a decoded ``plan_overrides.json`` payload."""
    if not isinstance(payload, dict):
        raise ConfigError("plan overrides must be a JSON object")
    overrides: dict[str, tuple[PlanOverride, ...]] = {}
    for raw_parcel, raw_items in payload.items():
        if not isinstance(raw_parcel, str) or not raw_parcel.strip():
            raise ConfigError("plan override keys must be parcel identifiers")
        parcel_id = raw_parcel.strip()
        items = [raw_items] if isinstance(raw_items, dict) else raw_items
        if not isinstance(items, list):
            raise ConfigError(f"plan overrides for {parcel_id} must be an object or an array")
        overrides[parcel_id] = tuple(
            _parse_override(item, f"{parcel_id}[{index}]") for index, item in enumerate(items)
        )
    return overrides


def load_plan_overrides(
    path: Path | None = None,
    *,
    root: Path | None = None,
) -> dict[str, tuple[PlanOverride, ...]]:
    """Load operator overrides; a missing file means "no overrides"."""
    resolved = _overrides_path(path, root)
    if resolved is None or not resolved.is_file():
        return {}
    payload = json.loads(resolved.read_text(encoding="utf-8"))
    return parse_plan_overrides(payload)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def resolve_http_client(client: object) -> httpx.Client | None:
    """Return the underlying httpx client of a ``ParcelClient`` (or itself)."""
    if isinstance(client, httpx.Client):
        return client
    underlying = getattr(client, "_client", None)
    return underlying if isinstance(underlying, httpx.Client) else None


def _short_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:160]


def _resolve_wfs_source(
    client: httpx.Client,
    ref: GminaSource,
    *,
    bbox_3857: tuple[float, float, float, float],
    kind: str,
    limiter: HostRateLimiter | None,
    rps: float | None,
    timeout: float,
) -> tuple[list[PlanAct], bool, str]:
    """Try the generic WFS first, then the GISon-compatible MapServer path."""
    failures = _service_failure_cache()
    known = failures.get(ref.url)
    if known is not None:
        return [], False, f"skipped after recent failure: {known.reason}"
    errors: list[str] = []
    answered = False
    generic = generic_wfs
    if generic is not None:
        try:
            acts = list(
                generic.resolve_plans(
                    client,
                    ref.url,
                    bbox_3857=bbox_3857,
                    kind=kind,
                    limit=100,
                    cache=_capabilities_cache(),
                    limiter=limiter,
                    rps=rps,
                    timeout=timeout,
                )
            )
        except Exception as exc:
            errors.append(f"generic: {_short_error(exc)}")
            logger.debug("generic WFS lookup failed for %s", ref.url, exc_info=True)
        else:
            answered = True
            if acts:
                failures.clear(ref.url)
                return acts, True, "vector WFS"
    if answered:
        failures.clear(ref.url)
    if kind not in _WFS_ACT_KINDS:
        return [], answered, "; ".join(errors) or "unsupported WFS plan kind"
    try:
        acts = list(
            gison_resolve_plans(
                client,
                ref.url,
                bbox_3857=bbox_3857,
                kind=cast("PlanKind", kind),
                limit=50,
                limiter=limiter,
                rps=rps,
            )
        )
    except Exception as exc:
        errors.append(f"gison: {_short_error(exc)}")
        logger.warning("GISon WFS lookup failed for %s", ref.url, exc_info=True)
        if not answered:
            failures.record(ref.url, "; ".join(errors))
        return [], answered, "; ".join(errors)
    if acts:
        failures.clear(ref.url)
        return acts, True, "vector WFS (GISon fallback)"
    return [], True, "no matching act"


def _resolve_wms_source(
    client: httpx.Client,
    ref: GminaSource,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> tuple[list[PlanAct], list[PlanSourceDiagnostic]]:
    failures = _service_failure_cache()
    known = failures.get(ref.url)
    if known is not None:
        return (
            [],
            [
                PlanSourceDiagnostic(
                    ref.provider,
                    ref.url,
                    "error",
                    f"skipped after recent failure: {known.reason}",
                )
            ],
        )
    if limiter is not None:
        limiter.wait(ref.url, rps)
    diagnostics: list[PlanSourceDiagnostic] = []
    acts = resolve_wms_plans(
        client,
        ref.url,
        lat=lat,
        lng=lng,
        kind=kind,
        timeout=timeout,
        provider=ref.provider,
        diagnostics=diagnostics,
        cache=_wms_capabilities_cache(),
    )
    status = diagnostics[-1].status if diagnostics else None
    if status == "error":
        failures.record(ref.url, diagnostics[-1].reason)
    elif status is not None:
        failures.clear(ref.url)
    return acts, diagnostics


def _plan_kinds(parcel_config: ParcelConfig) -> tuple[str, ...]:
    kinds = tuple(
        dict.fromkeys(group.key for group in parcel_config.plan_groups if group.key in PLAN_KINDS)
    )
    return kinds or ("mpzp", "pog")


def resolve_listing_plans(
    plan_config: PlanSourcesConfig,
    parcel_config: ParcelConfig,
    client: Any,
    listing: PlanCandidate,
    now: int | None = None,
    *,
    overrides: dict[str, tuple[PlanOverride, ...]] | None = None,
    store: Any = None,
    wfs_client: httpx.Client | None = None,
    limiter: HostRateLimiter | None = None,
    diagnostics: list[PlanSourceDiagnostic] | None = None,
    bip_sources: list[BipSource] | None = None,
) -> list[dict[str, Any]]:
    """Resolve every MPZP/POG document covering one plot listing.

    The national registry is queried first, then every WFS advertised for the
    gmina and kind. Only when no WFS yields an act are the WMS endpoints tried,
    which keeps raster-only gminas from producing a false "no plan". If neither
    service answers, the curated BIP pages for the gmina are read as declared
    coverage. A source failure is logged and the other sources still contribute
    rows; only when every attempted source fails does :class:`PlanResolveError`
    propagate, so the writer can keep the previous rows instead of deleting them.
    """
    current = _ms_now() if now is None else now
    entries: list[_PlanEntry] = []
    attempts = 0
    successes = 0
    failures = 0
    sink = diagnostics if diagnostics is not None else []

    if listing.parcel_id:
        observation = _cached_observation(store, parcel_config, listing.parcel_id, current)
        if observation is None:
            attempts += 1
            try:
                observation = lookup_plans(client, parcel_config, listing.parcel_id)
            except Exception as exc:
                failures += 1
                logger.warning("RU plan lookup failed for %s", listing.parcel_id, exc_info=True)
                sink.append(
                    PlanSourceDiagnostic(
                        RU_SOURCE,
                        parcel_config.plans_query_url,
                        "error",
                        _short_error(exc),
                    )
                )
            else:
                successes += 1
                ru_entries = _ru_entries(observation)
                entries.extend(ru_entries)
                sink.append(
                    PlanSourceDiagnostic(
                        RU_SOURCE,
                        parcel_config.plans_query_url,
                        "ok" if ru_entries else "empty",
                        f"{len(ru_entries)} act(s)",
                    )
                )
        else:
            attempts += 1
            successes += 1
            ru_entries = _ru_entries(observation)
            entries.extend(ru_entries)
            sink.append(
                PlanSourceDiagnostic(
                    RU_SOURCE,
                    parcel_config.plans_query_url,
                    "ok" if ru_entries else "empty",
                    f"{len(ru_entries)} act(s) (cached)",
                )
            )

    http = wfs_client if wfs_client is not None else resolve_http_client(client)
    if http is not None and listing.parcel_id:
        teryt = parcel_teryt(listing.parcel_id)
        rps = plan_config.defaults.rps if limiter is not None else None
        timeout = plan_config.defaults.timeout_seconds
        x, y = point_to_3857(listing.lat, listing.lng)
        bbox = (
            x - DEFAULT_RADIUS_M,
            y - DEFAULT_RADIUS_M,
            x + DEFAULT_RADIUS_M,
            y + DEFAULT_RADIUS_M,
        )
        for kind in _plan_kinds(parcel_config):
            kind_had_rows = any(entry.kind == kind for entry in entries)
            refs = gmina_sources(plan_config, teryt, kind)
            wfs_refs = [ref for ref in refs if ref.service == "wfs"]
            wms_refs = [ref for ref in refs if ref.service == "wms"]
            used_zones: list[GminaSource] = []
            wfs_found = False

            for ref in wfs_refs:
                attempts += 1
                if ref.adapter == "krakow-wfs":
                    try:
                        krakow_plans = resolve_krakow_plans(
                            http,
                            lat=listing.lat,
                            lng=listing.lng,
                            kind=kind,
                            timeout=timeout,
                            limiter=limiter,
                            rps=rps,
                        )
                    except Exception as exc:
                        failures += 1
                        logger.warning("Kraków WFS lookup failed: %s", _short_error(exc))
                        sink.append(
                            PlanSourceDiagnostic(KRAKOW_SOURCE, ref.url, "error", _short_error(exc))
                        )
                        continue
                    successes += 1
                    if krakow_plans:
                        wfs_found = True
                        for plan in krakow_plans:
                            entries.append(_krakow_entry(plan, kind=kind))
                    sink.append(
                        PlanSourceDiagnostic(
                            KRAKOW_SOURCE,
                            ref.url,
                            "ok" if krakow_plans else "empty",
                            f"{len(krakow_plans)} act(s)",
                        )
                    )
                    continue
                acts, answered, reason = _resolve_wfs_source(
                    http,
                    ref,
                    bbox_3857=bbox,
                    kind=kind,
                    limiter=limiter,
                    rps=rps,
                    timeout=timeout,
                )
                if answered:
                    successes += 1
                else:
                    failures += 1
                if acts:
                    wfs_found = True
                    used_zones.append(ref)
                    for act in acts:
                        entries.extend(_gmina_entries(act, kind=kind))
                sink.append(
                    PlanSourceDiagnostic(
                        ref.provider,
                        ref.url,
                        "ok" if acts else ("empty" if answered else "error"),
                        reason,
                    )
                )

            if used_zones:
                zones = _zones_for_point(
                    http,
                    used_zones,
                    bbox_3857=bbox,
                    limiter=limiter,
                    rps=rps,
                    timeout=timeout,
                )
                _assign_zones(entries, _zones_containing(zones, x, y))

            if wfs_found:
                continue

            wms_found = False
            for ref in wms_refs:
                attempts += 1
                try:
                    acts, local = _resolve_wms_source(
                        http,
                        ref,
                        lat=listing.lat,
                        lng=listing.lng,
                        kind=kind,
                        timeout=timeout,
                        limiter=limiter,
                        rps=rps,
                    )
                except Exception as exc:
                    failures += 1
                    logger.warning("WMS plan lookup failed for %s", ref.url, exc_info=True)
                    sink.append(
                        PlanSourceDiagnostic(ref.provider, ref.url, "error", _short_error(exc))
                    )
                    continue
                sink.extend(local)
                status = local[-1].status if local else ("ok" if acts else "empty")
                if status == "error":
                    failures += 1
                else:
                    successes += 1
                if acts:
                    wms_found = True
                    for act in acts:
                        entries.extend(_wms_entries(act, kind=kind))

            if wms_found:
                continue

            if not kind_had_rows:
                national = _resolve_national_entries(
                    http,
                    lat=listing.lat,
                    lng=listing.lng,
                    kind=kind,
                    timeout=timeout,
                    limiter=limiter,
                    rps=rps,
                    sink=sink,
                )
                if national:
                    entries.extend(national)
                    continue

                lookup_teryt = krakow_plan_teryt(teryt)
                if kind == "pog":
                    pog_entry = _pog_directory().get(lookup_teryt)
                    if pog_entry is not None:
                        attempts += 1
                        successes += 1
                        entries.append(_emapa_pog_row(pog_entry))
                        sink.append(
                            PlanSourceDiagnostic(
                                EMAPA_SOURCE,
                                pog_entry.url,
                                "ok",
                                pog_entry.status_text,
                            )
                        )
                        continue
                declared = _declared_entries(lookup_teryt, kind)
                if declared:
                    attempts += 1
                    successes += 1
                    entries.extend(declared)
                    sink.append(
                        PlanSourceDiagnostic(
                            DECLARED_SOURCE,
                            declared[0].source_url or "",
                            "ok",
                            f"{len(declared)} declared",
                        )
                    )
                    continue

            if kind_had_rows:
                # The registry already provided act(s) for this kind; BIP is a
                # declared fallback for otherwise empty kinds only.
                continue

            if bip_sources is None:
                bip_sources = _load_bip_sources_safe()
            for source in _bip_sources_for(bip_sources, teryt, kind):
                attempts += 1
                links, diagnostic = _discover_bip_source(
                    http,
                    source,
                    kind=kind,
                    timeout=timeout,
                    limiter=limiter,
                    rps=rps,
                    store=store,
                )
                sink.append(diagnostic)
                if diagnostic.status == "error":
                    failures += 1
                else:
                    successes += 1
                for link in links:
                    entries.extend(_bip_entries(link, kind=kind))

    if http is not None and listing.parcel_id:
        attempts += 1
        if _attach_pog_wfs(
            entries,
            http=http,
            teryt=parcel_teryt(listing.parcel_id),
            lat=listing.lat,
            lng=listing.lng,
            timeout=timeout,
            limiter=limiter,
            rps=rps,
            sink=sink,
        ):
            successes += 1

    if attempts and not successes:
        raise PlanResolveError(
            f"no plan source answered for {listing.parcel_id or listing.listing_id}"
        )

    entries = _dedupe(entries)
    _apply_overrides(entries, overrides or {}, listing.parcel_id)
    _apply_classification(entries)
    if failures and not entries:
        # Keep the previous rows rather than erasing them on a transient failure.
        raise PlanResolveError(f"plan sources failed for {listing.parcel_id or listing.listing_id}")
    return [entry.as_row(current) for entry in entries]


def _attach_pog_wfs(
    entries: list[_PlanEntry],
    *,
    http: httpx.Client,
    teryt: str,
    lat: float,
    lng: float,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
    sink: list[PlanSourceDiagnostic],
) -> bool:
    """Attach the adopted POG zones (and OUZ) to the POG row of this listing."""
    try:
        if limiter is not None:
            # The RU WFS is a public read-only service; 2 rps keeps the
            # backfill practical without hammering it.
            limiter.wait(RU_POG_WFS_URL, max(rps or 1.0, 2.0))
        observation = resolve_pog_wfs(http, lat=lat, lng=lng, timeout=timeout)
    except Exception as exc:
        logger.debug("POG WFS lookup failed for %.5f,%.5f", lat, lng, exc_info=True)
        sink.append(
            PlanSourceDiagnostic(POG_WFS_SOURCE, RU_POG_WFS_URL, "error", _short_error(exc))
        )
        return False
    if not observation.zones:
        return False

    details = observation.as_details()
    dominant = observation.dominant
    details["category"] = classify_pog(dominant.symbol) if dominant is not None else "unknown"
    if dominant is not None:
        details["zoneLabel"] = pog_zone_label(dominant.symbol)

    pog_entries = [entry for entry in entries if entry.kind == "pog"]
    target: _PlanEntry | None = None
    if pog_entries:
        usable = [entry for entry in pog_entries if entry.role != "archived"]
        binding = [entry for entry in usable if entry.role == "binding"]
        target = (binding or usable or pog_entries)[-1]
    if target is None:
        status = (observation.status or "").casefold()
        role = "binding" if "wiążą" in status or "legal" in status else "project"
        plan_key = f"pog-wfs:{teryt}"
        target = _PlanEntry(
            kind="pog",
            plan_key=plan_key,
            role=role,
            status=observation.status,
            method="vector",
            confidence="high",
            source=POG_WFS_SOURCE,
            source_url=RU_POG_WFS_URL,
            valid_from=observation.valid_from,
            match_keys=_match_keys(None, "Plan ogólny gminy", plan_key),
            richness=_WFS_RICHNESS,
            origin="wfs",
        )
        entries.append(target)
    if dominant is not None and target.zone_symbol is None:
        target.zone_symbol = dominant.symbol
        target.zone_label = target.zone_label or pog_zone_label(dominant.symbol)
    target.details = {**(target.details or {}), **details}
    sink.append(
        PlanSourceDiagnostic(
            POG_WFS_SOURCE,
            RU_POG_WFS_URL,
            "ok",
            f"{len(observation.zones)} zone(s)",
        )
    )
    return True


def _apply_classification(entries: list[_PlanEntry]) -> None:
    """Store the building category and the MPZP/POG conflict on the rows."""
    mpzp_entries = [entry for entry in entries if entry.kind == "mpzp"]
    for entry in mpzp_entries:
        details = dict(entry.details or {})
        details["category"] = classify_mpzp(entry.zone_symbol)
        if entry.zone_label is None and entry.zone_symbol:
            entry.zone_label = mpzp_zone_label(entry.zone_symbol)
        if entry.zone_symbol is None and entry.role in {"binding", "project"}:
            details["zoneMissing"] = True
        entry.details = details

    binding = [entry for entry in mpzp_entries if entry.role == "binding" and entry.zone_symbol]
    mpzp_symbol = binding[-1] if binding else None
    mpzp_symbol = mpzp_symbol.zone_symbol if mpzp_symbol else None
    pog_entries = [entry for entry in entries if entry.kind == "pog"]
    pog_symbol = None
    for entry in pog_entries:
        zones = (entry.details or {}).get("zones") or []
        containing = [zone for zone in zones if zone.get("containing")]
        if containing:
            pog_symbol = containing[0].get("symbol")
            break
    warning = plan_conflict(mpzp_symbol, pog_symbol)
    if warning is None:
        return
    for entry in mpzp_entries + pog_entries:
        details = dict(entry.details or {})
        details["conflict"] = warning
        entry.details = details


def _candidate_from_row(row: Any) -> PlanCandidate:
    return PlanCandidate(
        listing_id=int(row["id"]),
        parcel_id=str(row["parcel_id"]),
        lat=float(row["lat"]),
        lng=float(row["lng"]),
    )


def _diagnostics_report(counts: Counter[tuple[str, str]]) -> dict[str, Any]:
    """Aggregate source attempts without leaking one entry per listing."""
    by_status = {"ok": 0, "empty": 0, "error": 0}
    by_provider: dict[str, dict[str, int]] = {}
    for (provider, status), count in counts.items():
        if status not in by_status:
            continue
        by_status[status] += count
        row = by_provider.setdefault(
            provider,
            {"ok": 0, "empty": 0, "error": 0, "total": 0},
        )
        row[status] += count
        row["total"] += count
    return {
        "by_status": by_status,
        "by_provider": dict(sorted(by_provider.items())),
    }


def _source_matrix(plan_config: PlanSourcesConfig) -> list[dict[str, Any]]:
    """Sources grouped by kind/provider/adapter with per-service counts."""
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for source in plan_config.sources.values():
        key = (source.kind, source.provider, source.adapter)
        row = groups.setdefault(
            key,
            {
                "sources": 0,
                "services": dict.fromkeys(PLAN_SERVICES, 0),
                "urls": dict.fromkeys(PLAN_SERVICES, 0),
            },
        )
        row["sources"] += 1
        for service, urls in source.services.items():
            if urls:
                row["services"][service] += 1
                row["urls"][service] += len(urls)
    matrix = [
        {
            "kind": kind,
            "provider": provider,
            "adapter": adapter,
            "sources": row["sources"],
            "services": row["services"],
            "urls": row["urls"],
        }
        for (kind, provider, adapter), row in groups.items()
    ]
    matrix.sort(
        key=lambda row: (
            str(row["kind"]),
            -int(row["sources"]),
            str(row["provider"]),
            str(row["adapter"]),
        )
    )
    return matrix


def build_plan_coverage(
    plan_config: PlanSourcesConfig,
    database: dict[str, Any],
) -> dict[str, Any]:
    """Combine the static source catalogue with read-only DB coverage."""
    sources = plan_config.summary()
    sources["matrix"] = _source_matrix(plan_config)
    return {"sources": sources, "database": database}


_WORKER_STORES: list[ParcelStore] = []
_WORKER_STATE = threading.local()


def _worker_store(store: Any) -> Any:
    """Return a ``ParcelStore`` owned by the calling worker thread.

    ``sqlite3`` connections are bound to their creating thread, so each worker
    opens its own connection to the shared WAL database.
    """
    if store is None:
        return None
    existing = getattr(_WORKER_STATE, "store", None)
    if isinstance(existing, ParcelStore):
        return existing
    created = ParcelStore(getattr(store, "path", None))
    _WORKER_STATE.store = created
    with _CACHE_LOCK:
        _WORKER_STORES.append(created)
    return created


def _close_worker_stores() -> None:
    with _CACHE_LOCK:
        stores = list(_WORKER_STORES)
        _WORKER_STORES.clear()
    for created in stores:
        try:
            created.close()
        except Exception:  # pragma: no cover - best effort cleanup
            logger.debug("could not close a worker parcel store", exc_info=True)


def refresh_plans(
    db: Any,
    store: Any,
    client: Any,
    plan_config: PlanSourcesConfig,
    parcel_config: ParcelConfig,
    *,
    limit: int | None = None,
    dry_run: bool = False,
    now: int | None = None,
    overrides: dict[str, tuple[PlanOverride, ...]] | None = None,
    wfs_client: httpx.Client | None = None,
    workers: int = 1,
    force: bool = False,
) -> dict[str, Any]:
    """Write ``listing_plan`` rows for stale plot listings.

    The work queue is the SQLite staleness query: listings without plan rows or
    whose newest observation is older than the configured plan TTL. Parcels
    listed in ``plan_overrides.json`` are always refreshed so an operator edit
    takes effect without waiting for the TTL.

    ``workers`` runs the network-bound resolution in parallel. Listings that
    share a parcel are resolved once and the rows are copied to every listing,
    and the capabilities / negative caches turn repeated gmina lookups into
    cache hits. Database writes stay on the calling thread.
    """
    current = _ms_now() if now is None else now
    resolved_overrides = load_plan_overrides() if overrides is None else overrides
    budget = max(1, limit if limit is not None else parcel_config.per_run)
    cutoff = current - parcel_config.ttl.plan_days * 86_400_000

    report: dict[str, Any] = {
        "total": db.count_plan_candidates(),
        "due": 0,
        "processed": 0,
        "rows": 0,
        "failed": 0,
        "dry_run": dry_run,
        "errors": {},
        "diagnostics": _diagnostics_report(Counter()),
    }
    if dry_run:
        report["due"] = len(
            db.iter_plan_candidates(
                limit=budget,
                before=None if force else cutoff,
                force_parcel_ids=resolved_overrides,
            )
        )
        return report

    candidates = db.iter_plan_candidates(
        limit=budget,
        before=None if force else cutoff,
        force_parcel_ids=resolved_overrides,
    )
    report["due"] = len(candidates)
    if not candidates:
        return report

    http = wfs_client if wfs_client is not None else resolve_http_client(client)
    limiter = HostRateLimiter(plan_config.defaults.rps)
    bip_sources = _load_bip_sources_safe()
    diagnostic_counts: Counter[tuple[str, str]] = Counter()

    # Listings that share a parcel share the plan answer, so resolve it once
    # per parcel and copy the rows to every listing of that parcel.
    groups: dict[str, list[Any]] = {}
    for row in candidates:
        groups.setdefault(str(row["parcel_id"]), []).append(row)
    worker_count = max(1, min(int(workers), 32))
    report["groups"] = len(groups)
    report["workers"] = worker_count

    def resolve_group(
        rows_in_group: list[Any],
    ) -> tuple[list[dict[str, Any]], list[PlanSourceDiagnostic]]:
        listing = _candidate_from_row(rows_in_group[0])
        local: list[PlanSourceDiagnostic] = []
        resolved = resolve_listing_plans(
            plan_config,
            parcel_config,
            client,
            listing,
            current,
            overrides=resolved_overrides,
            store=store if worker_count == 1 else _worker_store(store),
            wfs_client=http,
            limiter=limiter,
            diagnostics=local,
            bip_sources=bip_sources,
        )
        return resolved, local

    def write_group(rows_in_group: list[Any], resolved: list[dict[str, Any]]) -> int:
        written = 0
        for row in rows_in_group:
            written += db.replace_listing_plans(int(row["id"]), resolved, now=current)
        return written

    def tally(
        rows_in_group: list[Any], resolved: list[dict[str, Any]], local: list[PlanSourceDiagnostic]
    ) -> None:
        _count_diagnostics(diagnostic_counts, local)
        report["processed"] += len(rows_in_group)
        report["rows"] += write_group(rows_in_group, resolved)

    def tally_failure(
        rows_in_group: list[Any], exc: Exception, local: list[PlanSourceDiagnostic]
    ) -> None:
        _count_diagnostics(diagnostic_counts, local)
        report["failed"] += len(rows_in_group)
        report["errors"][type(exc).__name__] = str(exc)[:200]

    if worker_count == 1:
        for rows_in_group in groups.values():
            try:
                resolved, local = resolve_group(rows_in_group)
            except Exception as exc:
                tally_failure(rows_in_group, exc, [])
                continue
            tally(rows_in_group, resolved, local)
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futures: dict[
                Future[tuple[list[dict[str, Any]], list[PlanSourceDiagnostic]]], list[Any]
            ] = {
                pool.submit(resolve_group, rows_in_group): rows_in_group
                for rows_in_group in groups.values()
            }
            for future in as_completed(futures):
                rows_in_group = futures[future]
                try:
                    resolved, local = future.result()
                except Exception as exc:
                    tally_failure(rows_in_group, exc, [])
                    continue
                tally(rows_in_group, resolved, local)
        _close_worker_stores()

    report["diagnostics"] = _diagnostics_report(diagnostic_counts)
    return report


def _count_diagnostics(
    counts: Counter[tuple[str, str]],
    diagnostics: list[PlanSourceDiagnostic],
) -> None:
    for diagnostic in diagnostics:
        counts[(diagnostic.provider, diagnostic.status)] += 1


__all__ = [
    "BIP_SOURCE",
    "GMINA_SOURCE",
    "GMINA_WMS_SOURCE",
    "PLAN_CONFIDENCES",
    "PLAN_METHODS",
    "PLAN_ROLES",
    "RU_SOURCE",
    "GminaSource",
    "PlanCandidate",
    "PlanOverride",
    "PlanResolveError",
    "build_plan_coverage",
    "gmina_sources",
    "load_plan_overrides",
    "parcel_teryt",
    "parse_plan_overrides",
    "refresh_plans",
    "resolve_http_client",
    "resolve_listing_plans",
]
