"""Local plans and general-plan projects from the Rejestr Urbanistyczny (MRiT).

Two plan families matter for a plot:

* ``LOCAL_SPATIAL_DEVELOPMENT_PLAN`` - the binding miejscowy plan (MPZP),
* ``MUNICIPAL_GENERAL_PLAN`` - the plan ogólny gminy (POG), including the
  project/draft published with status ``w opracowaniu`` or ``w trakcie
  przyjmowania``.

The registry republishes a version whenever its dataset changes, which is the
signal used by the gmina watermark to refresh affected parcels.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from plaszczaki_scraper.parcels.client import ParcelClient
from plaszczaki_scraper.parcels.codes import MpzpStatus, plan_status
from plaszczaki_scraper.parcels.config import ParcelConfig, PlanGroup

DETAILS_PAGE = "https://rejestr-urbanistyczny.gov.pl/published/details"


@dataclass(frozen=True, slots=True)
class PlanRecord:
    id: str
    title: str
    status: MpzpStatus
    valid_from: str | None
    valid_to: str | None
    publish_date: str | None
    url: str


@dataclass(frozen=True, slots=True)
class PlanGroupObservation:
    key: str
    group: str
    label: str
    status: MpzpStatus
    plans: tuple[PlanRecord, ...] = ()
    source_date: str | None = None
    teryt: str | None = None

    @property
    def in_progress(self) -> bool:
        return self.status in {"in_progress", "adoption"} or any(
            plan.status in {"in_progress", "adoption"} for plan in self.plans
        )


@dataclass(slots=True)
class PlansObservation:
    groups: dict[str, PlanGroupObservation] = field(default_factory=dict)

    def get(self, key: str) -> PlanGroupObservation | None:
        return self.groups.get(key)

    @property
    def has_in_progress(self) -> bool:
        return any(group.in_progress for group in self.groups.values())

    @property
    def source_dates(self) -> list[str]:
        return [group.source_date for group in self.groups.values() if group.source_date]


def _criteria(group: str, **overrides: Any) -> dict[str, Any]:
    criteria: dict[str, Any] = {
        "query": None,
        "parcelIdentifier": None,
        "statusList": [],
        "publishedActVersions": "CURRENT",
        "tercCodeList": [],
        "publishDateFrom": None,
        "publishDateTo": None,
        "planValidFrom": None,
        "planValidTo": None,
        "planTypeList": [group],
        "plansGroup": group,
    }
    criteria.update(overrides)
    return criteria


def _query(client: ParcelClient, config: ParcelConfig, criteria: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "page": {
            "number": 1,
            "size": config.plans_page_size,
            "sort": {"sortBy": "publishDate", "direction": "desc"},
        },
        "criteria": criteria,
    }
    data = client.post_json(config.plans_query_url, payload)
    return data if isinstance(data, dict) else {}


def _parse_plan(raw: dict[str, Any], plan_group: PlanGroup) -> PlanRecord | None:
    act_id = raw.get("publishedActId")
    if act_id is None:
        return None
    return PlanRecord(
        id=str(act_id),
        title=str(raw.get("title") or "").strip(),
        status=plan_status(raw.get("spatialPlanningActStatus")),
        valid_from=str(raw.get("validFrom") or "") or None,
        valid_to=str(raw.get("validTo") or "") or None,
        publish_date=str(raw.get("publishDate") or "") or None,
        url=f"{DETAILS_PAGE}/{plan_group.key}/{act_id}",
    )


def _aggregate_status(plans: list[PlanRecord]) -> MpzpStatus:
    statuses = {plan.status for plan in plans}
    order: tuple[MpzpStatus, ...] = ("binding", "adoption", "in_progress", "obsolete")
    for candidate in order:
        if candidate in statuses:
            return candidate
    return "none" if not plans else "unknown"


def lookup_plans(
    client: ParcelClient,
    config: ParcelConfig,
    parcel_id: str,
) -> PlansObservation:
    """Return every configured plan family covering ``parcel_id``.

    The registry accepts ``plansGroup: "ALL"`` and returns MPZP and POG acts in
    one response, which halves the number of requests per parcel.
    """
    teryt = parcel_id.split("_", 1)[0][:6] or None
    by_group = {group.group: group for group in config.plan_groups}
    data = _query(
        client,
        config,
        _criteria(
            "ALL",
            parcelIdentifier=parcel_id,
            planTypeList=[group.group for group in config.plan_groups],
        ),
    )
    collected: dict[str, list[PlanRecord]] = {group.key: [] for group in config.plan_groups}
    for raw in data.get("publishedActs") or []:
        if not isinstance(raw, dict):
            continue
        plan_group = by_group.get(str(raw.get("planType") or ""))
        if plan_group is None:
            continue
        plan = _parse_plan(raw, plan_group)
        if plan is not None:
            collected[plan_group.key].append(plan)

    observation = PlansObservation()
    for plan_group in config.plan_groups:
        plans = collected[plan_group.key]
        dates = [plan.publish_date for plan in plans if plan.publish_date]
        observation.groups[plan_group.key] = PlanGroupObservation(
            key=plan_group.key,
            group=plan_group.group,
            label=plan_group.label,
            status=_aggregate_status(plans),
            plans=tuple(plans),
            source_date=max(dates) if dates else None,
            teryt=teryt,
        )
    return observation


def latest_publication(
    client: ParcelClient,
    config: ParcelConfig,
    teryt: str,
    plan_group: PlanGroup,
) -> tuple[str | None, int]:
    """Newest publication date and total plan count for one gmina and family."""
    data = _query(
        client,
        config,
        _criteria(plan_group.group, tercCodeList=[teryt]),
    )
    acts = [raw for raw in data.get("publishedActs") or [] if isinstance(raw, dict)]
    page_info = data.get("pageInfo") or {}
    total = int(page_info.get("totalElements") or len(acts))
    dates = [str(raw.get("publishDate")) for raw in acts if raw.get("publishDate")]
    return (max(dates) if dates else None), total
