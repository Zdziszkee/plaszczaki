"""Orchestrate parcel lookups and persist the current profile."""

from __future__ import annotations

import logging
import queue
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from plaszczaki_scraper.parcels.client import ParcelClient, ParcelFetchError
from plaszczaki_scraper.parcels.codes import (
    LandCategory,
    MpzpStatus,
    land_category,
    plan_status,
)
from plaszczaki_scraper.parcels.config import ParcelConfig
from plaszczaki_scraper.parcels.egib import (
    LandObservation,
    lookup_parcel_point,
    lookup_parcel_point_by_number,
    parcel_number_from_title,
    resolve_land_use,
)
from plaszczaki_scraper.parcels.plans import (
    PlanGroupObservation,
    PlanRecord,
    PlansObservation,
    latest_publication,
    lookup_plans,
)
from plaszczaki_scraper.parcels.store import ParcelStore
from plaszczaki_scraper.parcels.uldk import lookup_parcel

logger = logging.getLogger(__name__)

PARCELS_VERSION = "parcels-v1"
PARCEL_POINT_SOURCE = "egib_parcel"
_EPOCH = date(1970, 1, 1)


def place_parcels(
    db: Any,
    client: ParcelClient,
    config: ParcelConfig,
    *,
    limit: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Move plot listings from a coarse point to their exact parcel centroid.

    A stored parcel id is authoritative; otherwise the number in a
    ``Działka nr N`` title is resolved inside the obręb that contains the
    listing's current point. Only unambiguous parcels are used.
    """
    rows = db.parcel_point_candidates(limit or config.per_run)
    report: dict[str, Any] = {
        "candidates": len(rows),
        "placed": 0,
        "skipped": 0,
        "failed": 0,
        "dry_run": dry_run,
        "errors": {},
    }
    for row in rows:
        parcel_id = str(row["parcel_id"] or "").strip() or None
        try:
            point = lookup_parcel_point(client, config, parcel_id) if parcel_id else None
            if point is None and row["lat"] is not None and row["lng"] is not None:
                number = parcel_number_from_title(row["title"])
                if number:
                    point = lookup_parcel_point_by_number(
                        client,
                        config,
                        float(row["lat"]),
                        float(row["lng"]),
                        number,
                    )
        except Exception as exc:
            report["failed"] += 1
            report["errors"][type(exc).__name__] = str(exc)[:200]
            logger.warning("parcel point lookup failed for listing %s", row["id"], exc_info=True)
            continue

        if point is None:
            report["skipped"] += 1
            continue

        report["placed"] += 1
        if dry_run:
            continue
        db.update_listing_geo(
            source_id=str(row["source_id"]),
            external_id=str(row["external_id"]),
            lat=point[0],
            lng=point[1],
            geo_source=PARCEL_POINT_SOURCE,
        )
    return report


@dataclass(slots=True)
class ParcelProfile:
    parcel_id: str | None
    region: str | None
    commune: str | None
    land_use: str | None
    land_category: LandCategory
    land_source: str | None
    land_source_date: str | None
    area_ha: float | None
    plans: dict[str, PlanGroupObservation]
    checked_at: int = 0
    source_updated_at: int | None = None
    confidence: str = "low"
    notes: list[str] = field(default_factory=list)

    def facts(self) -> dict[str, Any]:
        return {
            "version": PARCELS_VERSION,
            "parcelId": self.parcel_id,
            "region": self.region,
            "commune": self.commune,
            "landUse": self.land_use,
            "landCategory": self.land_category,
            "landSource": self.land_source,
            "landSourceDate": self.land_source_date,
            "areaHa": self.area_ha,
            "plans": {
                key: {
                    "key": group.key,
                    "group": group.group,
                    "label": group.label,
                    "status": group.status,
                    "sourceDate": group.source_date,
                    "plans": [
                        {
                            "id": plan.id,
                            "title": plan.title,
                            "status": plan.status,
                            "validFrom": plan.valid_from,
                            "validTo": plan.valid_to,
                            "publishDate": plan.publish_date,
                            "url": plan.url,
                        }
                        for plan in group.plans
                    ],
                }
                for key, group in self.plans.items()
            },
            "checkedAt": self.checked_at,
            "sourceUpdatedAt": self.source_updated_at,
            "confidence": self.confidence,
            "notes": self.notes,
        }


def _ms_now() -> int:
    return int(time.time() * 1000)


def _iso_to_ms(value: str | None) -> int | None:
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return (parsed - _EPOCH).days * 86_400_000


def _ttl_seconds(config: ParcelConfig, kind: str, *, missing: bool = False) -> int:
    return config.ttl.seconds("missing" if missing else kind)


def _identity_payload(identity: Any) -> dict[str, Any] | None:
    if identity is None:
        return None
    return {
        "parcel_id": identity.parcel_id,
        "parcel_number": identity.parcel_number,
        "region": identity.region,
        "commune": identity.commune,
        "county": identity.county,
        "voivodeship": identity.voivodeship,
        "datasource": identity.datasource,
    }


def _land_payload(land: LandObservation | None) -> dict[str, Any] | None:
    if land is None:
        return None
    return {
        "land_use": land.land_use,
        "source": land.source,
        "source_date": land.source_date,
        "area_ha": land.area_ha,
        "parcel_id": land.parcel_id,
        "region": land.region,
        "commune": land.commune,
    }


def _land_from_payload(payload: dict[str, Any] | None) -> LandObservation | None:
    if payload is None:
        return None
    return LandObservation(
        land_use=payload.get("land_use"),
        source=str(payload.get("source") or "egib_wfs"),
        source_date=payload.get("source_date"),
        area_ha=payload.get("area_ha"),
        parcel_id=payload.get("parcel_id"),
        region=payload.get("region"),
        commune=payload.get("commune"),
    )


def _plans_payload(plans: PlansObservation) -> dict[str, Any]:
    return {
        "groups": {
            key: {
                "key": group.key,
                "group": group.group,
                "label": group.label,
                "status": group.status,
                "source_date": group.source_date,
                "teryt": group.teryt,
                "plans": [
                    {
                        "id": plan.id,
                        "title": plan.title,
                        "status": plan.status,
                        "validFrom": plan.valid_from,
                        "validTo": plan.valid_to,
                        "publishDate": plan.publish_date,
                        "url": plan.url,
                    }
                    for plan in group.plans
                ],
            }
            for key, group in plans.groups.items()
        }
    }


def _plans_from_payload(config: ParcelConfig, payload: dict[str, Any] | None) -> PlansObservation:
    groups: dict[str, PlanGroupObservation] = {}
    raw_groups = (payload or {}).get("groups") or {}
    for plan_group in config.plan_groups:
        raw = raw_groups.get(plan_group.key) if isinstance(raw_groups, dict) else None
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


def _empty_plans(config: ParcelConfig, *, status: MpzpStatus = "none") -> PlansObservation:
    return PlansObservation(
        groups={
            plan_group.key: PlanGroupObservation(
                key=plan_group.key,
                group=plan_group.group,
                label=plan_group.label,
                status=status,
            )
            for plan_group in config.plan_groups
        }
    )


def enrich_parcel(
    client: ParcelClient,
    store: ParcelStore,
    config: ParcelConfig,
    lat: float,
    lng: float,
    *,
    force_plans: bool = False,
    now: int | None = None,
) -> ParcelProfile:
    """Resolve one point to a parcel, its land-use class and its local plans."""
    current = _ms_now() if now is None else now
    notes: list[str] = []

    identity_key = f"uldk:{lat:.4f},{lng:.4f}"
    identity = store.cache_get(identity_key, now=current)
    if identity is None:
        resolved = lookup_parcel(client, config, lat, lng)
        identity = _identity_payload(resolved)
        store.cache_set(
            identity_key,
            identity,
            _ttl_seconds(config, "parcel", missing=resolved is None),
            now=current,
        )
    parcel_id = identity.get("parcel_id") if identity else None
    region = identity.get("region") if identity else None
    commune = identity.get("commune") if identity else None
    if parcel_id is None:
        notes.append("Nie udało się ustalić numeru działki (ULDK).")

    land: LandObservation | None = None
    if parcel_id:
        land_key = f"land:{parcel_id}"
        cached_land = store.cache_get(land_key, now=current)
        if cached_land is None:
            land = resolve_land_use(client, config, parcel_id=parcel_id, lat=lat, lng=lng)
            store.cache_set(
                land_key,
                _land_payload(land),
                _ttl_seconds(config, "egib", missing=land is None),
                now=current,
            )
        else:
            land = _land_from_payload(cached_land)
    if land is None or land.land_use is None:
        notes.append("Brak klasy użytku gruntowego w EGiB/KIEG dla tej działki.")

    plans = _empty_plans(config)
    if parcel_id:
        plans_key = f"plans:{parcel_id}"
        cached_plans = None if force_plans else store.cache_get(plans_key, now=current)
        if cached_plans is None:
            try:
                plans = lookup_plans(client, config, parcel_id)
            except ParcelFetchError:
                logger.warning("plan lookup failed for %s", parcel_id, exc_info=True)
                notes.append("Nie udało się odczytać Rejestru Urbanistycznego.")
                plans = _empty_plans(config, status="unknown")
            else:
                store.cache_set(
                    plans_key,
                    _plans_payload(plans),
                    _ttl_seconds(
                        config,
                        "plan_in_progress" if plans.has_in_progress else "plan",
                        missing=not any(group.plans for group in plans.groups.values()),
                    ),
                    now=current,
                )
        else:
            plans = _plans_from_payload(config, cached_plans)
    else:
        notes.append("Brak identyfikatora działki — pominięto wyszukiwanie planów.")

    for group in plans.groups.values():
        if parcel_id is None or group.status == "unknown":
            continue
        if not group.plans:
            notes.append(f"Brak planu: {group.label}.")
        elif group.in_progress:
            notes.append(f"Projekt planu jest w przygotowaniu: {group.label}.")

    land_use = land.land_use if land is not None else None
    source_dates = [
        value
        for value in (
            land.source_date if land is not None else None,
            *plans.source_dates,
        )
        if value
    ]
    confidence = "low"
    if land is not None and land.land_use:
        confidence = "high" if land.source == "egib_wfs" else "medium"

    return ParcelProfile(
        parcel_id=parcel_id,
        region=region or (land.region if land is not None else None),
        commune=commune or (land.commune if land is not None else None),
        land_use=land_use,
        land_category=land_category(land_use),
        land_source=land.source if land is not None else None,
        land_source_date=land.source_date if land is not None else None,
        area_ha=land.area_ha if land is not None else None,
        plans=plans.groups,
        checked_at=current,
        source_updated_at=max((_iso_to_ms(value) or 0 for value in source_dates), default=0)
        or None,
        confidence=confidence,
        notes=notes,
    )


def refresh_parcels(
    db: Any,
    store: ParcelStore,
    client: ParcelClient,
    config: ParcelConfig,
    *,
    limit: int | None = None,
    dry_run: bool = False,
    now: int | None = None,
) -> dict[str, Any]:
    """Drain the refresh queue for plot listings.

    Listings that share the same coordinates are one work item: the registers
    only need one lookup per point, and the resulting profile is copied to
    every sibling listing. Independent points are fetched concurrently, while
    a single ``HostRateLimiter`` keeps each public register at its configured
    request rate.
    """
    current = _ms_now() if now is None else now
    listing_ids = db.iter_parcel_listing_ids()
    queued = store.job_stats(now=current)["total"]
    last_full_sync = store.meta_get_int("last_full_sync")
    if len(listing_ids) != queued or current - last_full_sync > 6 * 60 * 60 * 1000:
        store.sync_jobs(listing_ids, now=current)
        store.meta_set_int("last_full_sync", current)
    due = store.due_jobs(limit or config.per_run, now=current)
    report: dict[str, Any] = {
        "queued": len(listing_ids),
        "due": len(due),
        "unique": 0,
        "processed": 0,
        "updated": 0,
        "changed": 0,
        "failed": 0,
        "workers": config.workers,
        "dry_run": dry_run,
        "errors": {},
    }
    if not due:
        return report

    rows = {int(row["id"]): row for row in db.parcel_rows([job.listing_id for job in due])}
    groups: dict[tuple[float, float], list[tuple[Any, Any]]] = {}
    for job in due:
        row = rows.get(job.listing_id)
        if row is None or row["lat"] is None or row["lng"] is None:
            if not dry_run:
                store.mark_done(job.listing_id)
            continue
        key = (float(row["lat"]), float(row["lng"]))
        groups.setdefault(key, []).append((job, row))
    report["unique"] = len(groups)
    if dry_run:
        return report

    # sqlite3 connections are bound to their creating thread, so each worker
    # needs its own. Open them here, serially, rather than lazily inside the
    # workers: ParcelStore.__init__ creates the schema and runs migrations, and
    # two threads racing on that can fail intermittently. Reusing a fixed pool
    # also avoids opening a connection per group.
    worker_stores = [ParcelStore() for _ in range(config.workers)]
    available: queue.SimpleQueue[ParcelStore] = queue.SimpleQueue()
    for worker_store in worker_stores:
        available.put(worker_store)

    def enrich_group(key: tuple[float, float], members: list[tuple[Any, Any]]) -> Any:
        worker_store = available.get()
        try:
            return enrich_parcel(
                client,
                worker_store,
                config,
                key[0],
                key[1],
                force_plans=any(job.force_plans for job, _row in members),
                now=current,
            )
        finally:
            available.put(worker_store)

    try:
        with ThreadPoolExecutor(max_workers=config.workers) as pool:
            futures = {
                pool.submit(enrich_group, key, members): key for key, members in groups.items()
            }
            for future in as_completed(futures):
                key = futures[future]
                members = groups[key]
                try:
                    profile = future.result()
                except Exception as exc:
                    report["failed"] += 1
                    report["errors"][type(exc).__name__] = str(exc)[:200]
                    for job, _row in members:
                        store.mark_failed(job.listing_id, str(exc), now=current)
                    continue

                report["processed"] += 1
                facts = profile.facts()
                in_progress = any(group.in_progress for group in profile.plans.values())
                next_due = (
                    current
                    + (
                        config.ttl.seconds("plan_in_progress")
                        if in_progress
                        else config.ttl.seconds("plan")
                    )
                    * 1000
                )
                for job, _row in members:
                    change = db.update_parcel_profile(job.listing_id, facts)
                    report["updated"] += 1
                    if change["kind"] != "unchanged":
                        report["changed"] += 1
                        store.add_observation(
                            job.listing_id,
                            profile.parcel_id,
                            change["kind"],
                            {"before": change["before"], "after": change["after"]},
                            now=current,
                        )
                    store.schedule(job.listing_id, next_due, force_plans=False)
    finally:
        for created in worker_stores:
            try:
                created.close()
            except Exception:  # pragma: no cover - best effort cleanup
                logger.debug("could not close a worker parcel store", exc_info=True)
        worker_stores.clear()

    store.prune_cache(now=current)
    store.prune_observations(now=current)
    return report


def watch_plans(
    db: Any,
    store: ParcelStore,
    client: ParcelClient,
    config: ParcelConfig,
    *,
    limit: int | None = None,
    dry_run: bool = False,
    now: int | None = None,
) -> dict[str, Any]:
    """Detect newly published plan versions per gmina and force parcel rechecks."""
    current = _ms_now() if now is None else now
    gminas = db.parcel_gminas()
    report: dict[str, Any] = {
        "gminas": len(gminas),
        "checks": 0,
        "changed": 0,
        "enqueued": 0,
        "failed": 0,
        "dry_run": dry_run,
        "errors": {},
    }
    budget = limit or config.max_gminas_per_run
    enqueued: set[int] = set()
    for terc, _count in gminas[:budget]:
        for plan_group in config.plan_groups:
            previous = store.watermark_get(terc, plan_group.key)
            if (
                previous is not None
                and previous.checked_at + config.plan_watch_seconds * 1000 > current
            ):
                continue
            try:
                latest, total = latest_publication(client, config, terc, plan_group)
            except Exception as exc:
                report["failed"] += 1
                report["errors"][type(exc).__name__] = str(exc)[:200]
                if not dry_run:
                    store.watermark_set(
                        terc,
                        plan_group.key,
                        last_publish_date=previous.last_publish_date if previous else None,
                        last_total=previous.last_total if previous else None,
                        error=str(exc)[:500],
                        now=current,
                    )
                continue
            report["checks"] += 1
            changed = previous is not None and (
                latest != previous.last_publish_date
                or (previous.last_total is not None and total != previous.last_total)
            )
            if changed:
                report["changed"] += 1
                if not dry_run:
                    for listing_id in db.parcel_listing_ids_for_terc(terc):
                        if listing_id not in enqueued:
                            store.schedule(listing_id, current, force_plans=True)
                            enqueued.add(listing_id)
                            report["enqueued"] += 1
            if not dry_run:
                store.watermark_set(
                    terc,
                    plan_group.key,
                    last_publish_date=(
                        latest
                        if latest is not None
                        else (previous.last_publish_date if previous else None)
                    ),
                    last_total=total,
                    error=None,
                    now=current,
                )
    return report
