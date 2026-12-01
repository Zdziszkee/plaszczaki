"""Read-only coverage probe for the EZiUDP plan source registry.

``config/plans.json`` lists 976 gmina plan sources, but many advertise a WMS or
WFS endpoint that is stale, empty or does not expose any planning-act layer.
This module asks every selected source for its capabilities only and reports
whether the WFS publishes act/zone layers or whether the WMS publishes at least
one plan-like layer. It never queries ``GetFeature``/``GetFeatureInfo`` and
never touches the listings database, so it is safe to run before a backfill.

WFS capabilities are parsed by :mod:`plaszczaki_scraper.plans.generic_wfs`;
WMS capabilities get a deliberately small local parser that looks for layer
names/titles containing ``plan``, ``mpzp``, ``pog``, ``strefa`` or ``akt``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from lxml import etree  # ty: ignore[missing-module-member]

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.config import (
    PLAN_KINDS,
    PlanSourceConfig,
    PlanSourcesConfig,
    load_plans_config,
)
from plaszczaki_scraper.plans.generic_wfs import (
    CapabilitiesCache,
    fetch_capabilities,
    select_act_types,
    select_zone_types,
)
from plaszczaki_scraper.plans.http import request_with_tls_fallback
from plaszczaki_scraper.ratelimit import HostRateLimiter

DEFAULT_TIMEOUT = 30.0

ProbeStatus = Literal["wfs_ok", "wms_ok", "no_service", "error", "empty"]
PROBE_STATUSES: tuple[ProbeStatus, ...] = ("wfs_ok", "wms_ok", "no_service", "error", "empty")

#: Case-insensitive fragments that mark a WMS layer as a plan or zone layer.
_WMS_LAYER_TOKENS = ("plan", "mpzp", "pog", "strefa", "strefy", "akt")
_WMS_CAPABILITIES_PARAMS = {"SERVICE": "WMS", "REQUEST": "GetCapabilities"}
_WMS_HEADERS = {
    "Accept": "text/xml, application/xml;q=0.9, */*;q=0.1",
}


@dataclass(frozen=True, slots=True)
class SourceProbe:
    """The capabilities-only verdict for one plan source."""

    id: str
    teryt: str
    teryt_gmina: str
    gmina: str
    kind: str
    provider: str
    status: ProbeStatus
    wfs_url: str | None = None
    wms_url: str | None = None
    wfs_act_types: tuple[str, ...] = ()
    wfs_zone_types: tuple[str, ...] = ()
    wms_plan_layers: tuple[str, ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to a JSON-serializable mapping."""
        return {
            "id": self.id,
            "teryt": self.teryt,
            "teryt_gmina": self.teryt_gmina,
            "gmina": self.gmina,
            "kind": self.kind,
            "provider": self.provider,
            "status": self.status,
            "wfs_url": self.wfs_url,
            "wms_url": self.wms_url,
            "wfs_act_types": list(self.wfs_act_types),
            "wfs_zone_types": list(self.wfs_zone_types),
            "wms_plan_layers": list(self.wms_plan_layers),
            "error": self.error,
        }


class WmsLayerCache:
    """A small in-memory WMS layer cache with an optional JSON disk layer."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._memory: dict[str, tuple[str, ...]] = {}

    def get(self, wms_url: str) -> tuple[str, ...] | None:
        cached = self._memory.get(wms_url)
        if cached is not None:
            return cached
        if self.cache_dir is None:
            return None
        try:
            payload = json.loads(self._path(wms_url).read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
            return None
        layers = tuple(payload)
        self._memory[wms_url] = layers
        return layers

    def put(self, wms_url: str, layers: tuple[str, ...]) -> None:
        self._memory[wms_url] = layers
        if self.cache_dir is None:
            return
        path = self._path(wms_url)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_text(json.dumps(list(layers), ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
        except OSError:
            # The probe stays useful without a writable cache.
            pass

    def _path(self, wms_url: str) -> Path:
        if self.cache_dir is None:  # pragma: no cover - guarded by callers
            raise RuntimeError("disk cache is disabled")
        digest = hashlib.sha256(wms_url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"wms-{digest}.json"


class ProbeCache:
    """Capabilities caches shared by one probe run."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.wfs = CapabilitiesCache(cache_dir)
        self.wms = WmsLayerCache(cache_dir)


def parse_wms_layers(xml_bytes: bytes) -> list[str]:
    """Return WMS layer names that look like plans or planning zones.

    Only direct ``Name``/``Title``/``Abstract`` children of ``Layer`` elements
    are read, so MapServer, GeoServer and QGIS Server documents all parse the
    same way. A layer is kept when its name or title carries one of the plan
    tokens; group layers without a ``Name`` are skipped.
    """
    if not xml_bytes.strip():
        return []
    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError:
        return []

    layers: list[str] = []
    seen: set[str] = set()
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if _local_name(element.tag) != "Layer":
            continue
        name = _direct_text(element, "Name")
        if not name:
            continue
        title = _direct_text(element, "Title") or ""
        abstract = _direct_text(element, "Abstract") or ""
        haystack = f"{name} {title} {abstract}".casefold()
        if not any(token in haystack for token in _WMS_LAYER_TOKENS):
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        layers.append(name)
    return layers


def fetch_wms_layers(
    client: httpx.Client,
    wms_url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    cache: WmsLayerCache | None = None,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> list[str]:
    """Fetch and parse a WMS ``GetCapabilities`` document."""
    if cache is not None:
        cached = cache.get(wms_url)
        if cached is not None:
            return list(cached)

    if limiter is not None:
        limiter.wait(wms_url, rps)
    response = request_with_tls_fallback(
        client,
        "GET",
        wms_url,
        params=_WMS_CAPABILITIES_PARAMS,
        headers={"User-Agent": user_agent(), **_WMS_HEADERS},
        timeout=timeout,
    )
    response.raise_for_status()
    layers = parse_wms_layers(response.content)
    if cache is not None:
        cache.put(wms_url, tuple(layers))
    return layers


def probe_source(
    client: httpx.Client,
    source: PlanSourceConfig,
    *,
    cache: ProbeCache | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> SourceProbe:
    """Probe one source's WFS/WMS capabilities (no feature requests).

    ``wfs_ok`` means the WFS advertised at least one act layer for the source's
    kind, which is what a plan backfill needs. ``wms_ok`` means the WFS was
    absent or empty but the WMS advertised plan-like layers. ``empty`` means an
    endpoint answered but exposed nothing relevant, while ``error`` means every
    attempted endpoint failed at the transport or HTTP level.
    """
    cache = cache if cache is not None else ProbeCache()
    wfs_urls = list(source.services.get("wfs", ()))
    wms_urls = list(source.services.get("wms", ()))

    base: dict[str, Any] = {
        "id": source.id,
        "teryt": source.teryt,
        "teryt_gmina": source.teryt_gmina,
        "gmina": source.gmina,
        "kind": source.kind,
        "provider": source.provider,
    }
    if not wfs_urls and not wms_urls:
        return SourceProbe(**base, status="no_service")

    errors: list[str] = []
    reachable = False
    act_names: list[str] = []
    zone_names: list[str] = []
    wms_layers: list[str] = []
    probed_wfs_url: str | None = None
    probed_wms_url: str | None = None

    for url in wfs_urls:
        try:
            types = fetch_capabilities(
                client,
                url,
                timeout=timeout,
                cache=cache.wfs,
                limiter=limiter,
                rps=rps,
            )
        except Exception as exc:
            errors.append(f"WFS {url}: {_short_error(exc)}")
            continue
        reachable = True
        probed_wfs_url = probed_wfs_url or url
        acts = [item.name for item in select_act_types(types, source.kind)]
        zones = [item.name for item in select_zone_types(types)]
        act_names.extend(acts)
        zone_names.extend(zones)
        if acts:
            return SourceProbe(
                **base,
                status="wfs_ok",
                wfs_url=url,
                wfs_act_types=tuple(dict.fromkeys(act_names)),
                wfs_zone_types=tuple(dict.fromkeys(zone_names)),
            )

    for url in wms_urls:
        try:
            layers = fetch_wms_layers(
                client,
                url,
                timeout=timeout,
                cache=cache.wms,
                limiter=limiter,
                rps=rps,
            )
        except Exception as exc:
            errors.append(f"WMS {url}: {_short_error(exc)}")
            continue
        reachable = True
        if layers:
            probed_wms_url = url
            wms_layers = layers
            break
        probed_wms_url = probed_wms_url or url

    if wms_layers:
        return SourceProbe(
            **base,
            status="wms_ok",
            wfs_url=probed_wfs_url,
            wms_url=probed_wms_url,
            wfs_act_types=tuple(dict.fromkeys(act_names)),
            wfs_zone_types=tuple(dict.fromkeys(zone_names)),
            wms_plan_layers=tuple(wms_layers),
        )

    if reachable:
        return SourceProbe(
            **base,
            status="empty",
            wfs_url=probed_wfs_url,
            wms_url=probed_wms_url,
            wfs_act_types=tuple(dict.fromkeys(act_names)),
            wfs_zone_types=tuple(dict.fromkeys(zone_names)),
        )

    return SourceProbe(**base, status="error", error="; ".join(errors)[:500])


def probe_all(
    config: PlanSourcesConfig,
    client: httpx.Client,
    *,
    kinds: Iterable[str] = ("mpzp", "pog", "suikzp"),
    providers: Iterable[str] | None = None,
    limit: int | None = None,
    rps: float = 1.0,
    cache_path: Path | str | None = None,
) -> dict[str, Any]:
    """Probe the selected sources and return a JSON-serializable report.

    ``limit`` bounds the number of sources actually fetched, after the kind and
    provider filters. Sources without a WMS/WFS endpoint are reported as
    ``no_service`` without any network request.
    """
    if limit is not None and limit < 0:
        raise ValueError("limit must not be negative")

    kind_filter = set(kinds)
    provider_filter = set(providers) if providers else None
    selected = [
        source
        for source in config.sources.values()
        if source.kind in kind_filter
        and (provider_filter is None or source.provider in provider_filter)
    ]
    selected_total = len(selected)
    if limit is not None:
        selected = selected[:limit]

    limiter = HostRateLimiter(rps)
    cache = ProbeCache(Path(cache_path) if cache_path is not None else None)
    results = [
        probe_source(client, source, cache=cache, limiter=limiter, rps=rps) for source in selected
    ]

    by_status = Counter(result.status for result in results)
    by_provider = Counter(result.provider for result in results)
    by_kind = Counter(result.kind for result in results)

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "config_generated_at": config.generated_at,
        "filters": {
            "kinds": sorted(kind_filter),
            "providers": sorted(provider_filter) if provider_filter is not None else None,
            "limit": limit,
        },
        "totals": {
            "selected": selected_total,
            "probed": len(results),
            "resolvable": by_status.get("wfs_ok", 0) + by_status.get("wms_ok", 0),
            "by_status": {status: by_status.get(status, 0) for status in PROBE_STATUSES},
            "by_provider": {provider: by_provider[provider] for provider in sorted(by_provider)},
            "by_kind": {kind: by_kind.get(kind, 0) for kind in sorted(PLAN_KINDS)},
        },
        "results": [result.to_dict() for result in results],
    }


def _print_summary(
    report: dict[str, Any],
    *,
    stream: Any = sys.stderr,
    out: Path | None = None,
) -> None:
    totals = report["totals"]
    by_status = totals["by_status"]
    print(
        f"Probed {totals['probed']}/{totals['selected']} sources; "
        f"{totals['resolvable']} resolvable",
        file=stream,
    )
    for status in PROBE_STATUSES:
        print(f"  {status:<10} {by_status[status]:>4}", file=stream)
    if out is not None:
        print(f"Report: {out}", file=stream)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m plaszczaki_scraper.plans.probe",
        description="Probe WMS/WFS capabilities of the plan source registry (read-only).",
    )
    parser.add_argument("--config", type=Path, help="path to plans.json")
    parser.add_argument("--out", type=Path, help="write the JSON report here (default: stdout)")
    parser.add_argument("--limit", type=int, help="probe at most this many sources")
    parser.add_argument(
        "--kind",
        action="append",
        choices=sorted(PLAN_KINDS),
        dest="kinds",
        help="plan kind to include (repeatable; default: all)",
    )
    parser.add_argument(
        "--provider",
        action="append",
        dest="providers",
        help="provider to include (repeatable; default: all)",
    )
    parser.add_argument("--rps", type=float, default=1.0, help="requests per second per host")
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit < 0:
        parser.error("--limit must not be negative")
    if args.rps <= 0:
        parser.error("--rps must be positive")

    config = load_plans_config(args.config) if args.config is not None else load_plans_config()
    kinds = tuple(args.kinds) if args.kinds else ("mpzp", "pog", "suikzp")

    with httpx.Client(follow_redirects=True, timeout=DEFAULT_TIMEOUT) as client:
        report = probe_all(
            config,
            client,
            kinds=kinds,
            providers=args.providers,
            limit=args.limit,
            rps=args.rps,
        )

    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded + "\n", encoding="utf-8")
        _print_summary(report, stream=sys.stdout, out=args.out)
    else:
        print(encoded)
        _print_summary(report, stream=sys.stderr)
    return 0


def _direct_text(element: etree._Element, name: str) -> str | None:
    for child in element:
        if not isinstance(child.tag, str) or _local_name(child.tag) != name:
            continue
        value = (child.text or "").strip()
        if value:
            return value
    return None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _short_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]


__all__ = [
    "DEFAULT_TIMEOUT",
    "PROBE_STATUSES",
    "ProbeCache",
    "ProbeStatus",
    "SourceProbe",
    "WmsLayerCache",
    "fetch_wms_layers",
    "main",
    "parse_wms_layers",
    "probe_all",
    "probe_source",
]


if __name__ == "__main__":
    raise SystemExit(main())
