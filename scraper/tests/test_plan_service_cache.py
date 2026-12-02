"""Tests for the plan service negative cache."""

from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper.plans.service_cache import ServiceFailureCache

URL = "https://gmina.test/wfs"


def test_records_and_returns_a_failure(tmp_path: Path) -> None:
    cache = ServiceFailureCache(tmp_path / "failures.json")

    assert cache.get(URL) is None
    cache.record(URL, "ConnectTimeout: timed out")

    failure = cache.get(URL)
    assert failure is not None
    assert failure.url == URL
    assert "timed out" in failure.reason


def test_failure_expires_after_the_ttl(tmp_path: Path) -> None:
    now = [1_000.0]
    cache = ServiceFailureCache(
        tmp_path / "failures.json",
        ttl_seconds=60,
        clock=lambda: now[0],
    )
    cache.record(URL, "ReadTimeout")

    now[0] += 59
    assert cache.get(URL) is not None
    now[0] += 2
    assert cache.get(URL) is None


def test_failures_persist_between_instances(tmp_path: Path) -> None:
    path = tmp_path / "failures.json"
    ServiceFailureCache(path).record(URL, "HTTP 403")

    assert ServiceFailureCache(path).get(URL) is not None


def test_clear_forgets_the_failure(tmp_path: Path) -> None:
    path = tmp_path / "failures.json"
    cache = ServiceFailureCache(path)
    cache.record(URL, "HTTP 502")

    cache.clear(URL)

    assert cache.get(URL) is None
    assert ServiceFailureCache(path).get(URL) is None


def test_corrupt_cache_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "failures.json"
    path.write_text("not json", encoding="utf-8")

    cache = ServiceFailureCache(path)
    assert cache.get(URL) is None

    cache.record(URL, "boom")
    assert ServiceFailureCache(path).get(URL) is not None
