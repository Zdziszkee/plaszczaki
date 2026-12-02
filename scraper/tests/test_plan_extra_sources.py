"""Offline tests for the curated extra plan-source registry."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from plaszczaki_scraper.plans.extra_sources import (
    ExtraSource,
    default_extra_sources_path,
    load_extra_sources,
    sources_for,
)

SCRAPER_ROOT = Path(__file__).parents[1]


def _entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "teryt": "247301",
        "kind": "mpzp",
        "service": "wfs",
        "url": "https://example.gov.pl/geoserver/wfs",
        "provider": "example",
        "adapter": "example-wfs",
        "notes": "verified for tests",
    }
    entry.update(overrides)
    return entry


def _write_registry(tmp_path: Path, sources: list[Any], **extra: Any) -> Path:
    payload: dict[str, Any] = {"sources": sources, **extra}
    path = tmp_path / "plan_service_sources.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_repo_registry_loads_and_is_curated() -> None:
    sources = load_extra_sources(default_extra_sources_path())

    assert sources
    assert all(len(source.teryt) == 6 and source.teryt.isdigit() for source in sources)
    assert all(source.kind in {"mpzp", "pog", "suikzp"} for source in sources)
    assert all(source.service in {"wms", "wfs"} for source in sources)
    assert all(source.url.startswith(("http://", "https://")) for source in sources)
    assert all(source.provider and source.adapter for source in sources)
    assert all(source.notes for source in sources)
    # The registry is a curated list, so duplicate rows must not survive.
    keys = [(s.teryt, s.kind, s.service, s.url) for s in sources]
    assert len(keys) == len(set(keys))


def test_loads_valid_file(tmp_path: Path) -> None:
    path = _write_registry(tmp_path, [_entry()])

    sources = load_extra_sources(path)

    assert sources == [
        ExtraSource(
            teryt="247301",
            kind="mpzp",
            service="wfs",
            url="https://example.gov.pl/geoserver/wfs",
            provider="example",
            adapter="example-wfs",
            notes="verified for tests",
        )
    ]


def test_registry_path_is_under_scraper_config() -> None:
    path = default_extra_sources_path()

    assert path.name == "plan_service_sources.json"
    assert path.parent.name == "config"
    assert path.parent.parent.name == "scraper"


@pytest.mark.parametrize(
    "overrides",
    [
        {"teryt": "24730"},
        {"teryt": "247301_1"},
        {"teryt": 247301},
        {"kind": "other"},
        {"service": "atom"},
        {"url": "ftp://example.gov.pl/wfs"},
        {"url": "example.gov.pl/wfs"},
        {"provider": ""},
        {"adapter": ""},
        {"notes": 1},
    ],
)
def test_invalid_entries_are_skipped(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    overrides: dict[str, Any],
) -> None:
    path = _write_registry(tmp_path, [_entry(**overrides), _entry(url="https://ok.gov.pl/wfs")])

    with caplog.at_level(logging.WARNING):
        sources = load_extra_sources(path)

    assert [source.url for source in sources] == ["https://ok.gov.pl/wfs"]
    assert any("Skipping extra plan source" in record.message for record in caplog.records)


def test_non_object_entries_are_skipped(tmp_path: Path) -> None:
    path = _write_registry(tmp_path, ["not an object", _entry()])

    sources = load_extra_sources(path)

    assert len(sources) == 1
    assert sources[0].teryt == "247301"


def test_duplicate_entries_are_collapsed(tmp_path: Path) -> None:
    first = _entry(notes="first")
    duplicate = _entry(notes="second")
    different_kind = _entry(kind="pog", notes="pog")
    different_service = _entry(service="wms", notes="wms")

    path = _write_registry(
        tmp_path,
        [first, duplicate, different_kind, different_service],
    )

    sources = load_extra_sources(path)

    assert len(sources) == 3
    assert sources[0].notes == "first"
    assert {source.notes for source in sources} == {"first", "pog", "wms"}


def test_sources_for_filters_by_teryt_and_kind() -> None:
    mpzp = ExtraSource(
        "247301", "mpzp", "wfs", "https://example.gov.pl/mpzp-wfs", "example", "example-wfs"
    )
    mpzp_wms = ExtraSource(
        "247301", "mpzp", "wms", "https://example.gov.pl/mpzp-wms", "example", "example-wms"
    )
    pog = ExtraSource(
        "247301", "pog", "wfs", "https://example.gov.pl/pog-wfs", "example", "example-wfs"
    )
    other_gmina = ExtraSource(
        "247201", "mpzp", "wfs", "https://example.gov.pl/other-wfs", "example", "example-wfs"
    )
    sources = [mpzp, mpzp_wms, pog, other_gmina]

    assert sources_for(sources, "247301", "mpzp") == [mpzp, mpzp_wms]
    assert sources_for(sources, "247301", "pog") == [pog]
    assert sources_for(sources, "247201", "mpzp") == [other_gmina]
    assert sources_for(sources, "247301", "suikzp") == []


def test_missing_or_malformed_registry_returns_empty(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    missing = tmp_path / "missing.json"
    malformed = tmp_path / "bad.json"
    malformed.write_text("{not json", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        assert load_extra_sources(missing) == []
        assert load_extra_sources(malformed) == []

    assert any("not found" in record.message for record in caplog.records)
    assert any("not valid JSON" in record.message for record in caplog.records)
