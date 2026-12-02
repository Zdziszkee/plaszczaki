"""Powiat EGiB WMS land-use lookup tests (offline)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from plaszczaki_scraper.parcels.egib_powiat import (
    PowiatService,
    load_powiat_services,
    lookup_land_use_powiat,
    parse_services,
    reset_cache,
)

API_PAYLOAD = {
    "data": [
        {
            "teryt": "1211",
            "obszar": "powiat nowotarski",
            "uslugi": {
                "przegladania": ["https://nowotarski.example/wms"],
                "pobierania": ["https://nowotarski.example/wfs"],
            },
        },
        {
            "teryt": "1202",
            "obszar": "powiat brzeski",
            "uslugi": {"przegladania": ["https://brzeski.example/wms"], "pobierania": []},
        },
        {"teryt": "12", "obszar": "województwo", "uslugi": {}},
    ]
}


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    reset_cache()
    yield
    reset_cache()


def test_parse_services_keeps_powiats_only() -> None:
    services = parse_services(API_PAYLOAD)

    assert set(services) == {"1211", "1202"}
    assert services["1211"].wms == "https://nowotarski.example/wms"
    assert services["1202"].wfs is None


def test_catalogue_is_cached(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=API_PAYLOAD)

    cache = tmp_path / "powiaty.json"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = load_powiat_services(
            client=client,
            cache_path=cache,
            refresh=True,
            voivodeships=("12",),
        )
        second = load_powiat_services(
            client=client,
            cache_path=cache,
            voivodeships=("12",),
        )

    assert first == second
    assert len(calls) == 1
    assert cache.exists()


class FakeParcelClient:
    def __init__(self, bodies: dict[str, str]) -> None:
        self.bodies = bodies
        self.calls: list[tuple[str, str]] = []

    def get_text(self, url: str, params: dict[str, Any] | None = None) -> str:
        layer = (params or {}).get("LAYERS", "")
        self.calls.append((url, layer))
        return self.bodies.get(layer, "<GETFEATUREINFO/>")


def test_lookup_reads_the_uzytki_layer() -> None:
    client = FakeParcelClient(
        {"uzytki": "<GETFEATUREINFO><OZNACZENIE>R</OZNACZENIE></GETFEATUREINFO>"}
    )
    services = {"1211": PowiatService("1211", "nowotarski", "https://wms.example", None)}

    observation = lookup_land_use_powiat(
        client,  # type: ignore[arg-type]
        parcel_id="121105_2.0001.1",
        lat=49.5,
        lng=20.0,
        services=services,
    )

    assert observation is not None
    assert observation.land_use == "R"
    assert observation.source == "egib_powiat_wms"
    assert client.calls[0][1] == "uzytki"


def test_lookup_falls_back_to_classification_contours() -> None:
    client = FakeParcelClient(
        {
            "uzytki": "<GETFEATUREINFO><OZNACZENIE></OZNACZENIE></GETFEATUREINFO>",
            "kontury_klasyfikacyjne": "<GETFEATUREINFO><OZNACZENIE>Br/RV</OZNACZENIE></GETFEATUREINFO>",
        }
    )
    services = {"1202": PowiatService("1202", "brzeski", "https://wms.example", None)}

    observation = lookup_land_use_powiat(
        client,  # type: ignore[arg-type]
        parcel_id="120201_1.0001.1",
        lat=49.9,
        lng=20.6,
        services=services,
    )

    assert observation is not None
    assert observation.land_use == "Br"
    assert [layer for _url, layer in client.calls] == ["uzytki", "kontury_klasyfikacyjne"]


def test_lookup_returns_none_for_empty_attributes() -> None:
    client = FakeParcelClient(
        {"uzytki": "<GETFEATUREINFO><OZNACZENIE></OZNACZENIE></GETFEATUREINFO>"}
    )
    services = {"1206": PowiatService("1206", "krakowski", "https://wms.example", None)}

    assert (
        lookup_land_use_powiat(
            client,  # type: ignore[arg-type]
            parcel_id="120601_1.0001.1",
            lat=50.1,
            lng=19.9,
            services=services,
        )
        is None
    )


def test_lookup_without_a_powiat_service_returns_none() -> None:
    client = FakeParcelClient({})
    assert (
        lookup_land_use_powiat(
            client,  # type: ignore[arg-type]
            parcel_id="999901_1.0001.1",
            lat=50.0,
            lng=20.0,
            services={},
        )
        is None
    )
