"""Shared pytest configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_plan_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the shared plan caches in memory / under ``tmp_path`` per test."""
    from plaszczaki_scraper.plans import enrich
    from plaszczaki_scraper.plans.generic_wfs import CapabilitiesCache
    from plaszczaki_scraper.plans.pog_wfs import PogObservation
    from plaszczaki_scraper.plans.service_cache import ServiceFailureCache

    monkeypatch.setattr(enrich, "_CAPABILITIES_CACHE", CapabilitiesCache(cache_dir=None))
    monkeypatch.setattr(
        enrich,
        "_WMS_CAPABILITIES_CACHE",
        CapabilitiesCache(cache_dir=None, prefix="wms"),
    )
    monkeypatch.setattr(
        enrich,
        "_SERVICE_FAILURES",
        ServiceFailureCache(tmp_path / "service-failures.json"),
    )
    # National WMS calls are exercised explicitly by the national tests; every
    # other test must stay offline.
    monkeypatch.setattr(enrich, "resolve_kimpzp", lambda *args, **kwargs: [])
    monkeypatch.setattr(enrich, "resolve_pog", lambda *args, **kwargs: [])
    monkeypatch.setattr(enrich, "_EXTRA_SOURCES", [])
    monkeypatch.setattr(enrich, "_DECLARED_SOURCES", [])
    monkeypatch.setattr(enrich, "_POG_DIRECTORY", {})
    monkeypatch.setattr(enrich, "resolve_pog_wfs", lambda *args, **kwargs: PogObservation())
