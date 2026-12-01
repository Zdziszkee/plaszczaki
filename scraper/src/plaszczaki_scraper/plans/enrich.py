"""Resolve plan documents for plot listings and persist ``listing_plan`` rows.

Two independent sources feed the table:

* the national Rejestr Urbanistyczny (RU) through
  :func:`plaszczaki_scraper.parcels.plans.lookup_plans`,
* the gmina WFS advertised in ``config/plans.json`` (GISon today) through
  :mod:`plaszczaki_scraper.plans.gison`.

MPZP and POG are resolved separately, so a plot covered by both a binding local
plan and a general-plan project keeps both rows. The RU registry is the
authoritative act list; the gmina WFS usually carries the richer status and
raster drawing, so a gmina row replaces its RU duplicate when both describe the
same uchwała.

``config/plan_overrides.json`` is an operator escape hatch for parcels where
the published service is incomplete (for example a zone read from the raster
plan drawing). Overrides are merged into the resolved rows and are also able to
create a row when the service returns nothing. ``notes`` stays config-only: the
``listing_plan`` schema has no notes column yet.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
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
from plaszczaki_scraper.plans.config import (
    PLAN_KINDS,
    PlanSourcesConfig,
)
from plaszczaki_scraper.plans.gison import (
    DEFAULT_RADIUS_M,
    PlanAct,
    PlanKind,
    PlanZone,
    covering_plans_for_point,
    point_to_3857,
    resolve_zones,
)
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

PLAN_OVERRIDES_RELATIVE_PATH = Path("config") / "plan_overrides.json"

RU_SOURCE = "Rejestr Urbanistyczny"
GMINA_SOURCE = "gmina WFS"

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
# Gmina WFS
# ---------------------------------------------------------------------------


def gmina_wfs_sources(plan_config: PlanSourcesConfig, teryt: str) -> list[tuple[str, str]]:
    """Pick one WFS URL per plan kind for a gmina, preferring a GISon adapter."""
    selected: dict[str, tuple[int, str]] = {}
    for source in plan_config.sources.values():
        if source.teryt_gmina != teryt or source.kind not in {"mpzp", "pog"}:
            continue
        urls = source.services.get("wfs")
        if not urls:
            continue
        rank = 0 if source.adapter == "gison-wfs" else 1
        current = selected.get(source.kind)
        if current is None or rank < current[0]:
            selected[source.kind] = (rank, urls[0])
    return [(kind, url) for kind, (_rank, url) in sorted(selected.items())]


def _gmina_entries(act: PlanAct) -> list[_PlanEntry]:
    status = _gmina_status(act.status)
    status_text = act.status.strip() or plan_status_label(status)
    return [
        _PlanEntry(
            kind=act.kind,
            plan_key=_stable_plan_key(act),
            role=_role_for_status(status),
            status=status_text,
            method="coverage_only",
            confidence="high" if status == "binding" else "medium",
            source=GMINA_SOURCE,
            source_url=act.source_url or None,
            valid_from=act.valid_from,
            valid_to=act.valid_to,
            match_keys=_match_keys(act.uchwala, act.title, _stable_plan_key(act)),
        )
    ]


def _assign_zones(entries: list[_PlanEntry], zones: list[PlanZone]) -> None:
    """Attach a vector zone when the match is unambiguous; otherwise leave null."""
    gmina = [entry for entry in entries if entry.source == GMINA_SOURCE]
    if not gmina or not zones:
        return
    usable = [zone for zone in zones if zone.symbol or zone.designation]
    if len(usable) != 1:
        return
    zone = usable[0]
    target: _PlanEntry | None = None
    if len(gmina) == 1:
        target = gmina[0]
    else:
        haystack = " ".join(str(value) for value in zone.properties.values())
        haystack = haystack.casefold()
        target = next((entry for entry in gmina if entry.plan_key.casefold() in haystack), None)
    if target is None:
        return
    target.zone_symbol = target.zone_symbol or zone.symbol
    target.zone_label = target.zone_label or zone.designation


def _zones_for_point(
    client: httpx.Client,
    urls: list[str],
    lat: float,
    lng: float,
    *,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> list[PlanZone]:
    if not urls:
        return []
    x, y = point_to_3857(lat, lng)
    bbox = (
        x - DEFAULT_RADIUS_M,
        y - DEFAULT_RADIUS_M,
        x + DEFAULT_RADIUS_M,
        y + DEFAULT_RADIUS_M,
    )
    zones: list[PlanZone] = []
    for url in urls:
        try:
            zones.extend(resolve_zones(client, url, bbox_3857=bbox, limiter=limiter, rps=rps))
        except Exception:
            logger.warning("plan zone lookup failed for %s", url, exc_info=True)
    return zones


# ---------------------------------------------------------------------------
# Deduplication and overrides
# ---------------------------------------------------------------------------


def _dedupe(entries: list[_PlanEntry]) -> list[_PlanEntry]:
    """Drop RU duplicates of a gmina act; never merge MPZP with POG."""
    gmina_keys: dict[str, set[str]] = {}
    for entry in entries:
        if entry.source == GMINA_SOURCE:
            gmina_keys.setdefault(entry.kind, set()).update(entry.match_keys)

    seen: set[tuple[str, str]] = set()
    result: list[_PlanEntry] = []
    for entry in entries:
        if entry.source == RU_SOURCE and any(
            key in gmina_keys.get(entry.kind, set()) for key in entry.match_keys
        ):
            continue
        identity = (entry.kind, _normalize_key(entry.plan_key))
        if identity in seen:
            continue
        seen.add(identity)
        result.append(entry)
    return result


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
) -> list[dict[str, Any]]:
    """Resolve every MPZP/POG document covering one plot listing.

    Both sources are queried independently. A source failure is logged and the
    other source still contributes rows; only when every attempted source fails
    does :class:`PlanResolveError` propagate, so the writer can keep the
    previous rows instead of deleting them.
    """
    current = _ms_now() if now is None else now
    entries: list[_PlanEntry] = []
    attempts = 0
    successes = 0
    failures = 0

    if listing.parcel_id:
        observation = _cached_observation(store, parcel_config, listing.parcel_id, current)
        if observation is None:
            attempts += 1
            try:
                observation = lookup_plans(client, parcel_config, listing.parcel_id)
            except Exception:
                failures += 1
                logger.warning("RU plan lookup failed for %s", listing.parcel_id, exc_info=True)
            else:
                successes += 1
                entries.extend(_ru_entries(observation))
        else:
            attempts += 1
            successes += 1
            entries.extend(_ru_entries(observation))

    http = wfs_client if wfs_client is not None else resolve_http_client(client)
    if http is not None and listing.parcel_id:
        teryt = parcel_teryt(listing.parcel_id)
        rps = plan_config.defaults.rps if limiter is not None else None
        used_urls: list[str] = []
        for kind, url in gmina_wfs_sources(plan_config, teryt):
            attempts += 1
            try:
                acts = covering_plans_for_point(
                    http,
                    url,
                    listing.lat,
                    listing.lng,
                    kind=cast("PlanKind", kind),
                    limiter=limiter,
                    rps=rps,
                )
            except Exception:
                failures += 1
                logger.warning("gmina WFS lookup failed for %s", url, exc_info=True)
                continue
            successes += 1
            if url not in used_urls:
                used_urls.append(url)
            for act in acts:
                entries.extend(_gmina_entries(act))
        if used_urls:
            zones = _zones_for_point(
                http,
                used_urls,
                listing.lat,
                listing.lng,
                limiter=limiter,
                rps=rps,
            )
            _assign_zones(entries, zones)

    if attempts and not successes:
        raise PlanResolveError(
            f"no plan source answered for {listing.parcel_id or listing.listing_id}"
        )

    entries = _dedupe(entries)
    _apply_overrides(entries, overrides or {}, listing.parcel_id)
    if failures and not entries:
        # Keep the previous rows rather than erasing them on a transient failure.
        raise PlanResolveError(f"plan sources failed for {listing.parcel_id or listing.listing_id}")
    return [entry.as_row(current) for entry in entries]


def _candidate_from_row(row: Any) -> PlanCandidate:
    return PlanCandidate(
        listing_id=int(row["id"]),
        parcel_id=str(row["parcel_id"]),
        lat=float(row["lat"]),
        lng=float(row["lng"]),
    )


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
) -> dict[str, Any]:
    """Write ``listing_plan`` rows for stale plot listings.

    The work queue is the SQLite staleness query: listings without plan rows or
    whose newest observation is older than the configured plan TTL. Parcels
    listed in ``plan_overrides.json`` are always refreshed so an operator edit
    takes effect without waiting for the TTL.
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
    }
    if dry_run:
        report["due"] = len(
            db.iter_plan_candidates(
                limit=budget, before=cutoff, force_parcel_ids=resolved_overrides
            )
        )
        return report

    candidates = db.iter_plan_candidates(
        limit=budget,
        before=cutoff,
        force_parcel_ids=resolved_overrides,
    )
    report["due"] = len(candidates)
    if not candidates:
        return report

    http = wfs_client if wfs_client is not None else resolve_http_client(client)
    limiter = HostRateLimiter(plan_config.defaults.rps)
    for row in candidates:
        listing = _candidate_from_row(row)
        try:
            rows = resolve_listing_plans(
                plan_config,
                parcel_config,
                client,
                listing,
                current,
                overrides=resolved_overrides,
                store=store,
                wfs_client=http,
                limiter=limiter,
            )
        except Exception as exc:
            report["failed"] += 1
            report["errors"][type(exc).__name__] = str(exc)[:200]
            continue
        report["processed"] += 1
        report["rows"] += db.replace_listing_plans(listing.listing_id, rows, now=current)
    return report


__all__ = [
    "GMINA_SOURCE",
    "PLAN_CONFIDENCES",
    "PLAN_METHODS",
    "PLAN_ROLES",
    "RU_SOURCE",
    "PlanCandidate",
    "PlanOverride",
    "PlanResolveError",
    "gmina_wfs_sources",
    "load_plan_overrides",
    "parcel_teryt",
    "parse_plan_overrides",
    "refresh_plans",
    "resolve_http_client",
    "resolve_listing_plans",
]
