"""Configuration for parcel enrichment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plaszczaki_scraper.config import PARCELS_RELATIVE_PATH, load_json_config


@dataclass(frozen=True, slots=True)
class ParcelTtl:
    parcel_days: int
    egib_days: int
    plan_days: int
    plan_in_progress_days: int
    missing_days: int

    def seconds(self, kind: str) -> int:
        days = {
            "parcel": self.parcel_days,
            "egib": self.egib_days,
            "plan": self.plan_days,
            "plan_in_progress": self.plan_in_progress_days,
            "missing": self.missing_days,
        }.get(kind, self.missing_days)
        return max(0, days) * 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class PlanGroup:
    key: str
    group: str
    label: str


@dataclass(frozen=True, slots=True)
class ParcelConfig:
    enabled: bool
    rps: float
    timeout_seconds: float
    retries: int
    per_run: int
    workers: int
    plan_watch_minutes: int
    max_gminas_per_run: int
    ttl: ParcelTtl
    host_rps: dict[str, float]
    uldk_url: str
    egib_url: str
    egib_type_name: str
    kieg_url: str
    kieg_layers: tuple[str, ...]
    plans_query_url: str
    plans_details_url: str
    plans_page_size: int
    plan_groups: tuple[PlanGroup, ...]

    @property
    def plan_watch_seconds(self) -> int:
        return max(1, self.plan_watch_minutes) * 60


def load_parcels_config(root: Path | None = None) -> ParcelConfig:
    payload = load_json_config(PARCELS_RELATIVE_PATH, root=root)
    return parse_parcels_config(payload)


def _parse_plan_groups(raw: Any) -> tuple[PlanGroup, ...]:
    defaults = (
        PlanGroup("mpzp", "LOCAL_SPATIAL_DEVELOPMENT_PLAN", "miejscowy plan"),
        PlanGroup("pog", "MUNICIPAL_GENERAL_PLAN", "plan ogólny gminy"),
    )
    if not isinstance(raw, list):
        return defaults
    groups = tuple(
        PlanGroup(
            key=str(item.get("key") or "").strip(),
            group=str(item.get("group") or "").strip(),
            label=str(item.get("label") or item.get("group") or "").strip(),
        )
        for item in raw
        if isinstance(item, dict) and item.get("key") and item.get("group")
    )
    return groups or defaults


def parse_parcels_config(payload: dict[str, Any]) -> ParcelConfig:
    ttl = payload.get("ttl_days", {})
    budget = payload.get("budget", {})
    uldk = payload.get("uldk", {})
    egib = payload.get("egib_wfs", {})
    kieg = payload.get("kieg_wms", {})
    plans = payload.get("plans", {})
    layers = kieg.get("layers", ["uzytki", "kontury"])
    return ParcelConfig(
        enabled=bool(payload.get("enabled", True)),
        rps=float(payload.get("rps", 1.0)),
        timeout_seconds=float(payload.get("timeout_seconds", 45)),
        retries=max(1, int(payload.get("retries", 3))),
        per_run=max(1, int(budget.get("per_run", 25))),
        workers=max(1, int(budget.get("workers", 1))),
        plan_watch_minutes=max(1, int(budget.get("plan_watch_minutes", 60))),
        max_gminas_per_run=max(1, int(budget.get("max_gminas_per_run", 40))),
        ttl=ParcelTtl(
            parcel_days=int(ttl.get("parcel", 180)),
            egib_days=int(ttl.get("egib", 30)),
            plan_days=int(ttl.get("mpzp", ttl.get("plan", 7))),
            plan_in_progress_days=int(ttl.get("mpzp_in_progress", ttl.get("plan_in_progress", 1))),
            missing_days=int(ttl.get("missing", 7)),
        ),
        host_rps={
            str(host): float(rate)
            for host, rate in (payload.get("host_rps") or {}).items()
            if float(rate) > 0
        },
        uldk_url=str(uldk.get("url", "https://uldk.gugik.gov.pl/")),
        egib_url=str(
            egib.get(
                "url",
                "https://mapy.geoportal.gov.pl/wss/service/PZGIK/EGIB/WFS/UslugaZbiorcza",
            )
        ),
        egib_type_name=str(egib.get("type_name", "ms:dzialki")),
        kieg_url=str(
            kieg.get(
                "url",
                "https://integracja.gugik.gov.pl/cgi-bin/KrajowaIntegracjaEwidencjiGruntow",
            )
        ),
        kieg_layers=tuple(str(layer) for layer in layers) or ("uzytki", "kontury"),
        plans_query_url=str(
            plans.get(
                "query_url",
                "https://rejestr-urbanistyczny.gov.pl/api/public/published/query",
            )
        ),
        plans_details_url=str(
            plans.get(
                "details_url",
                "https://rejestr-urbanistyczny.gov.pl/api/public/published-details",
            )
        ),
        plans_page_size=max(1, int(plans.get("page_size", 10))),
        plan_groups=_parse_plan_groups(plans.get("groups")),
    )
