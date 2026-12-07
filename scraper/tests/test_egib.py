"""Offline tests for the EGiB land-use lookups (WFS + KIEG)."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from plaszczaki_scraper.parcels.client import ParcelClient
from plaszczaki_scraper.parcels.codes import land_category
from plaszczaki_scraper.parcels.config import ParcelConfig, parse_parcels_config
from plaszczaki_scraper.parcels.egib import (
    _first_land_use,
    lookup_land_use_kieg,
    lookup_land_use_wfs,
    lookup_parcel_point,
    lookup_parcel_point_by_number,
    parcel_number_from_title,
    resolve_land_use,
)
from plaszczaki_scraper.parcels.enrich import place_parcels
from plaszczaki_scraper.parcels.uldk import point_to_2180

FIXTURES = Path(__file__).parent / "fixtures" / "egib"
PARCEL_ID = "120604_2.0003.227/1"


def build_config() -> ParcelConfig:
    return parse_parcels_config(
        {
            "rps": 1000,
            "retries": 1,
            "uldk": {"url": "https://uldk.test/"},
            "egib_wfs": {"url": "https://egib.test/wfs", "type_name": "ms:dzialki"},
            "kieg_wms": {"url": "https://kieg.test/wms", "layers": ["uzytki", "kontury"]},
        }
    )


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_json(name: str) -> dict:
    return json.loads(fixture_text(name))


def wfs_feature(land_use: str) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "ID_DZIALKI": PARCEL_ID,
                    "KLASOUZYTKI_EGIB": land_use,
                    "POLE_EWIDENYJNE": "1.25",
                    "DATA": "2026-12-01",
                    "NAZWA_OBREBU": "Jerzmanowice",
                    "NAZWA_GMINY": "Jerzmanowice-Przeginia",
                },
                "geometry": None,
            }
        ],
    }


def kieg_xml(uzytek: str, kontur: str, parcel_id: str = PARCEL_ID) -> str:
    return (
        '<?xml version="1.0"?>\n'
        '<FeatureCollection xmlns="http://www.intergraph.com/geomedia/gml">\n'
        '  <gml:featureMember xmlns:gml="http://www.opengis.net/gml">\n'
        '    <Layer Name="integracja">\n'
        f'      <Attribute Name="Identyfikator działki">{parcel_id}</Attribute>\n'
        f'      <Attribute Name="Oznaczenie użytku">{uzytek}</Attribute>\n'
        f'      <Attribute Name="Oznaczenie konturu">{kontur}</Attribute>\n'
        '      <Attribute Name="Pole pow. w ewidencji gruntów (ha)">1.25</Attribute>\n'
        '      <Attribute Name="Data publikacji danych">2026-12-02</Attribute>\n'
        '      <Attribute Name="Nazwa obrębu">Jerzmanowice</Attribute>\n'
        '      <Attribute Name="Nazwa gminy">Jerzmanowice-Przeginia</Attribute>\n'
        "    </Layer>\n"
        "  </gml:featureMember>\n"
        "</FeatureCollection>\n"
    )


@contextmanager
def parcel_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Generator[ParcelClient]:
    config = build_config()
    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    client = ParcelClient(config, client=http, sleep=lambda _: None)
    try:
        yield client
    finally:
        client.close()


def route(wfs_json: dict | None = None, kieg_text: str | None = None) -> Callable:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "egib.test" and wfs_json is not None:
            return httpx.Response(200, json=wfs_json)
        if request.url.host == "kieg.test" and kieg_text is not None:
            return httpx.Response(200, text=kieg_text)
        return httpx.Response(404)

    return handler


def test_first_land_use_reads_egib_class_list() -> None:
    assert _first_land_use("Ls") == "Ls"
    assert _first_land_use("RIVa") == "R"
    assert _first_land_use("RV,RVI,ŁV,Br/RV") == "R"
    assert _first_land_use("Bi,Bz") == "Bi"
    assert _first_land_use("W/ŁIV,ŁIV") == "W"
    assert _first_land_use("LsV,LsVI,N,W") == "Ls"
    assert _first_land_use("brak uprawnień") is None
    assert _first_land_use("brak_uprawnień") is None
    assert _first_land_use("") is None
    assert _first_land_use(None) is None


def test_wfs_parses_multi_class_list() -> None:
    with parcel_client(route(wfs_json=fixture_json("wfs_multiclass.json"))) as client:
        observation = lookup_land_use_wfs(client, build_config(), "080104_2.0001.387/2")

    assert observation is not None
    assert observation.land_use == "R"
    assert observation.source == "egib_wfs"
    assert observation.raw["KLASOUZYTKI_EGIB"] == "RV,RVI,ŁV,Br/RV"
    assert observation.area_ha == pytest.approx(3.4821)
    assert land_category(observation.land_use) == "agricultural"


def test_wfs_queries_id_dzialki_attribute() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=wfs_feature("Ls"))

    with parcel_client(handler) as client:
        lookup_land_use_wfs(client, build_config(), PARCEL_ID)

    sent = captured[0].url.params
    assert sent["VERSION"] == "2.0.0"
    assert sent["TYPENAMES"] == "ms:dzialki"
    assert sent["OUTPUTFORMAT"] == "application/json"
    assert "<PropertyName>ID_DZIALKI</PropertyName>" in sent["FILTER"]
    assert PARCEL_ID in sent["FILTER"]


def test_wfs_empty_class_returns_none() -> None:
    with parcel_client(route(wfs_json=fixture_json("wfs_120604_2.0003.227-1.json"))) as client:
        assert lookup_land_use_wfs(client, build_config(), PARCEL_ID) is None


def test_wfs_unavailable_class_returns_none() -> None:
    with parcel_client(route(wfs_json=wfs_feature("brak uprawnień"))) as client:
        assert lookup_land_use_wfs(client, build_config(), PARCEL_ID) is None


def test_kieg_parses_multi_class_list() -> None:
    with parcel_client(route(kieg_text=fixture_text("kieg_multiclass.xml"))) as client:
        observation = lookup_land_use_kieg(
            client, build_config(), 52.73, 15.23, parcel_id="080104_2.0001.387/2"
        )

    assert observation is not None
    assert observation.land_use == "R"
    assert observation.source == "kieg_wms"
    assert observation.raw["Oznaczenie konturu"] == "RV,RVI,ŁV,Br/RV"


def test_kieg_prefers_oznaczenie_uzytku() -> None:
    with parcel_client(route(kieg_text=kieg_xml("Bi", "RIVa"))) as client:
        observation = lookup_land_use_kieg(client, build_config(), 50.2, 19.7, parcel_id=PARCEL_ID)

    assert observation is not None
    assert observation.land_use == "Bi"
    assert land_category(observation.land_use) == "built_up"


def test_kieg_empty_class_returns_none() -> None:
    with parcel_client(route(kieg_text=fixture_text("kieg_120604_2.0003.227-1.xml"))) as client:
        assert lookup_land_use_kieg(client, build_config(), 50.2, 19.7, parcel_id=PARCEL_ID) is None


def test_kieg_ignores_a_different_parcel() -> None:
    payload = kieg_xml("R", "RIVa", parcel_id="126105_9.0002.152/1")
    with parcel_client(route(kieg_text=payload)) as client:
        assert lookup_land_use_kieg(client, build_config(), 50.2, 19.7, parcel_id=PARCEL_ID) is None


def test_resolve_prefers_wfs_over_kieg() -> None:
    handler = route(
        wfs_json=wfs_feature("Bi,Bz"),
        kieg_text=kieg_xml("R", "RIVa"),
    )
    with parcel_client(handler) as client:
        observation = resolve_land_use(
            client, build_config(), parcel_id=PARCEL_ID, lat=50.2, lng=19.7
        )

    assert observation is not None
    assert observation.land_use == "Bi"
    assert observation.source == "egib_wfs"


def test_resolve_falls_back_to_kieg_for_listed_classes() -> None:
    handler = route(
        wfs_json=wfs_feature(""),
        kieg_text=kieg_xml("", "ŁIV,W/ŁIV"),
    )
    with parcel_client(handler) as client:
        observation = resolve_land_use(
            client, build_config(), parcel_id=PARCEL_ID, lat=50.2, lng=19.7
        )

    assert observation is not None
    assert observation.land_use == "Ł"
    assert observation.source == "kieg_wms"
    assert land_category(observation.land_use) == "agricultural"


def test_resolve_returns_none_when_no_source_publishes_a_class() -> None:
    """The concrete report: both registers know the parcel but publish no class."""
    handler = route(
        wfs_json=fixture_json("wfs_120604_2.0003.227-1.json"),
        kieg_text=fixture_text("kieg_120604_2.0003.227-1.xml"),
    )
    with parcel_client(handler) as client:
        observation = resolve_land_use(
            client,
            build_config(),
            parcel_id=PARCEL_ID,
            lat=50.2039916,
            lng=19.7365724,
        )

    assert observation is None


# --- exact parcel points --------------------------------------------------

KRZCZONOW = (49.7373756, 19.9324827)


def _square(x: float, y: float, half: float = 50.0) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [x - half, y - half],
                [x + half, y - half],
                [x + half, y + half],
                [x - half, y + half],
                [x - half, y - half],
            ]
        ],
    }


def _feature(number: str, x: float, y: float) -> dict:
    return {
        "type": "Feature",
        "properties": {"NUMER_DZIALKI": number},
        "geometry": _square(x, y),
    }


def test_parcel_number_from_title() -> None:
    assert parcel_number_from_title("Działka nr 90") == "90"
    assert parcel_number_from_title("działka ewidencyjna nr 12/3") == "12/3"
    assert parcel_number_from_title("Lokal mieszkalny nr 14") is None
    assert parcel_number_from_title(None) is None


def test_lookup_parcel_point_uses_the_polygon_centroid() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    wfs = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {}, "geometry": _square(x, y)}],
    }
    with parcel_client(route(wfs_json=wfs)) as client:
        point = lookup_parcel_point(client, build_config(), PARCEL_ID)

    assert point is not None
    assert point[0] == pytest.approx(lat, abs=1e-6)
    assert point[1] == pytest.approx(lng, abs=1e-6)


def test_lookup_parcel_point_by_number_needs_one_exact_match() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    uldk_text = "0\n120908_2.0002.5124/1|5124/1|Krzczonów|Tokarnia|powiat myślenicki|małopolskie"

    def handler_for(features: list[dict]) -> Callable:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "uldk.test":
                return httpx.Response(200, text=uldk_text)
            return httpx.Response(200, json={"type": "FeatureCollection", "features": features})

        return handler

    exact = [_feature("90", x, y), _feature("900", x + 500, y)]
    with parcel_client(handler_for(exact)) as client:
        point = lookup_parcel_point_by_number(client, build_config(), lat, lng, "90")
    assert point is not None
    assert point[0] == pytest.approx(lat, abs=1e-6)

    # Two parcels with the same number: refuse to guess.
    with parcel_client(handler_for([_feature("90", x, y), _feature("90", x + 50, y)])) as client:
        assert lookup_parcel_point_by_number(client, build_config(), lat, lng, "90") is None

    # Only sub-parcels (90/1) exist: not the auctioned 90.
    with parcel_client(handler_for([_feature("90/1", x, y)])) as client:
        assert lookup_parcel_point_by_number(client, build_config(), lat, lng, "90") is None


class _PointDb:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.updated: list[dict] = []

    def parcel_point_candidates(self, limit: int) -> list[dict]:
        return self.rows[:limit]

    def update_listing_geo(self, **kwargs) -> bool:
        self.updated.append(kwargs)
        return True


def test_place_parcels_updates_the_listing_point() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    wfs = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {}, "geometry": _square(x, y)}],
    }
    db = _PointDb(
        [
            {
                "id": 1,
                "source_id": "komornik",
                "external_id": "96062",
                "title": "Działka nr 90",
                "parcel_id": PARCEL_ID,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "geocoded_address",
            }
        ]
    )
    with parcel_client(route(wfs_json=wfs)) as client:
        report = place_parcels(db, client, build_config(), limit=10)

    assert report["placed"] == 1
    assert db.updated[0]["source_id"] == "komornik"
    assert db.updated[0]["external_id"] == "96062"
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)
    assert db.updated[0]["geo_source"] == "egib_parcel"
