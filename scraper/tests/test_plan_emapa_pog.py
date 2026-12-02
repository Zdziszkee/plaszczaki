"""e-mapa plan-ogólny directory tests (offline)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from plaszczaki_scraper.plans.emapa_pog import (
    EMAPA_POG_URL,
    PogEntry,
    load_pog_directory,
    parse_directory,
    reset_cache,
)


@pytest.fixture(autouse=True)
def _fresh_directory_cache() -> Iterator[None]:
    reset_cache()
    yield
    reset_cache()


DIRECTORY_HTML = """
<html><body>
<a class='button obowiazujacy inne' title='Wręczyca Wielka' href='240609-wreczynca-wielka'>Plan ogólny gminy Wręczyca Wielka</a>
<a class='button projekt inne' title='Orzesze' href='240803-orzesze'>Plan ogólny miasta Orzesze</a>
<a class='button opublikowane inne' title='Racławice' href='120806-raclawice'>Plan ogólny gminy Racławice</a>
<a class='button archiwalny' title='Niepełny' href='999999-bez-statusu'>Bez statusu</a>
</body></html>
"""


def test_parse_directory_maps_status_and_role() -> None:
    entries = parse_directory(DIRECTORY_HTML)

    assert set(entries) == {"240609", "240803", "120806"}
    assert entries["240609"].role == "binding"
    assert entries["240609"].status_text == "uchwalony"
    assert entries["240803"].role == "project"
    assert entries["240803"].status_text == "w opracowaniu"
    assert entries["120806"].role == "binding"
    assert entries["120806"].status_text == "opublikowany"
    assert entries["240803"].url == "https://e-mapa.net/plan_ogolny/240803-orzesze"
    assert entries["240803"].plan_key == "emapa-pog:240803"


def test_directory_is_cached_on_disk(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=DIRECTORY_HTML)

    cache = tmp_path / "emapa-pog.json"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = load_pog_directory(client=client, cache_path=cache, refresh=True)
        second = load_pog_directory(client=client, cache_path=cache)
        load_pog_directory(client=client, cache_path=cache)

    assert first == second
    assert len(calls) == 1
    assert cache.exists()
    payload = json.loads(cache.read_text(encoding="utf-8"))
    assert {item["teryt"] for item in payload["entries"]} == {"240609", "240803", "120806"}


def test_stale_cache_is_refreshed(tmp_path: Path) -> None:
    cache = tmp_path / "emapa-pog.json"
    cache.write_text(
        json.dumps(
            {
                "fetched_at": 0,
                "entries": [{"teryt": "240803", "slug": "x", "status": "projekt", "title": "old"}],
            }
        ),
        encoding="utf-8",
    )
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=DIRECTORY_HTML)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = load_pog_directory(client=client, cache_path=cache)

    assert len(calls) == 1
    assert entries["240609"].status == "obowiazujacy"


def test_fetch_failure_returns_empty(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = load_pog_directory(client=client, cache_path=tmp_path / "x.json", refresh=True)

    assert entries == {}


def test_entry_url_uses_the_directory_host() -> None:
    entry = PogEntry(teryt="121502", slug="sucha-beskidzka", status="projekt", title="Plan")
    assert entry.url.startswith(EMAPA_POG_URL)
