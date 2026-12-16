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
    _wkt_centroid,
    lookup_land_use_kieg,
    lookup_land_use_wfs,
    lookup_parcel_point,
    lookup_parcel_point_by_number,
    parcel_number_from_title,
    parcel_references,
    resolve_land_use,
)
from plaszczaki_scraper.parcels.enrich import place_parcels
from plaszczaki_scraper.parcels.uldk import lookup_parcels_by_number, point_to_2180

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


def test_parcel_references_are_tolerant_of_wording() -> None:
    assert parcel_references("Sprzedam grunt, dziala 1034").numbers == ("1034",)
    assert parcel_references("Numer geodezyjny 591/27 w Sierszy").numbers == ("591/27",)
    assert parcel_references("Działka nr 446/3").numbers == ("446/3",)
    assert parcel_references("Same 591/27 bez słowa kluczowego").numbers == ("591/27",)


def test_parcel_references_extract_obreb() -> None:
    reference = parcel_references("Działka nr 446/3, obręb Siersza")
    assert reference.numbers == ("446/3",)
    assert reference.obreb == "Siersza"
    assert reference.obreb_variants == ("Siersza",)

    reverse = parcel_references("Siersza (obręb ewidencyjny), 446/3")
    assert reverse.obreb == "Siersza"

    multiword = parcel_references("obręb Stara Wieś, działka 12")
    assert multiword.obreb == "Stara Wieś"
    assert multiword.obreb_variants == ("Stara Wieś", "Stara")


def test_parcel_references_ignore_shares_units_prices_and_dates() -> None:
    assert parcel_references("udział 2/3 w nieruchomości, działka nr 12").numbers == ("12",)
    assert parcel_references("Udział wynoszący 1/4 nieruchomości:").numbers == ()
    assert parcel_references("udział wynoszący 5/32 części w prawie własności").numbers == ()
    assert parcel_references("cena 1034 zł, powierzchnia 0,1444 ha, działka 591/27").numbers == (
        "591/27",
    )
    assert parcel_references("licytacja 12.03.2024 r., działka 1034").numbers == ("1034",)
    assert parcel_references("Lokal mieszkalny nr 14").numbers == ()
    assert parcel_references("2 500 000 zł, 1034 m2, udział 1/2").numbers == ()


def test_parcel_references_merge_llm_extraction() -> None:
    reference = parcel_references(
        "Nieruchomość w Trzebini",
        extracted_facts={"parcel": {"numbers": ["446/3"], "obreb": "Siersza"}},
    )
    assert reference.numbers == ("446/3",)
    assert reference.obreb == "Siersza"

    fallback = parcel_references(
        "tekst bez numeru",
        extracted_facts={"parcel": {"numbers": ["dz. 446/3", "591/27"], "obreb": ""}},
    )
    assert fallback.numbers == ("591/27",)


def test_lookup_parcels_by_number_parses_multiple_rows() -> None:
    payload = (
        "2\n"
        "021302_2.0005.12|12|Dąbrowa|Krośnice|powiat milicki|dolnośląskie|egib\n"
        "120305_4.0012.12|12|Dąbrowa|Trzebinia|powiat chrzanowski|małopolskie|egib\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            assert request.url.params["request"] == "GetParcelByIdOrNr"
            assert request.url.params["id"] == "Dąbrowa 12"
            return httpx.Response(200, text=payload)
        return httpx.Response(404)

    with parcel_client(handler) as client:
        rows = lookup_parcels_by_number(client, build_config(), "Dąbrowa", "12")

    assert [row.parcel_id for row in rows] == [
        "021302_2.0005.12",
        "120305_4.0012.12",
    ]

    with parcel_client(lambda request: httpx.Response(200, text="0\n")) as client:
        assert lookup_parcels_by_number(client, build_config(), "Dąbrowa", "12") == []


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


def test_lookup_parcel_point_falls_back_to_uldk_geometry() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    half = 50.0
    wkt = (
        f"POLYGON(({x - half} {y - half},{x + half} {y - half},"
        f"{x + half} {y + half},{x - half} {y + half},{x - half} {y - half}))"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "egib.test":
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        if request.url.host == "uldk.test":
            assert request.url.params["request"] == "GetParcelById"
            assert request.url.params["id"] == PARCEL_ID
            assert "geom_wkt" in request.url.params["result"]
            return httpx.Response(200, text=f"0\n{PARCEL_ID}|SRID=2180;{wkt}\n")
        return httpx.Response(404)

    with parcel_client(handler) as client:
        point = lookup_parcel_point(client, build_config(), PARCEL_ID)

    assert point is not None
    assert point[0] == pytest.approx(lat, abs=1e-6)
    assert point[1] == pytest.approx(lng, abs=1e-6)


def test_wkt_centroid_handles_multipolygons_and_holes() -> None:
    x, y = point_to_2180(*KRZCZONOW)
    half = 10.0
    outer = (
        f"{x - half} {y - half},{x + half} {y - half},"
        f"{x + half} {y + half},{x - half} {y + half},{x - half} {y - half}"
    )
    inner = f"{x - 2} {y - 2},{x + 2} {y - 2},{x + 2} {y + 2},{x - 2} {y + 2},{x - 2} {y - 2}"
    second_x = x + 100
    second = (
        f"{second_x - half} {y - half},{second_x + half} {y - half},"
        f"{second_x + half} {y + half},{second_x - half} {y + half},"
        f"{second_x - half} {y - half}"
    )
    wkt = f"MULTIPOLYGON((({outer}),({inner})),(({second})))"

    centroid = _wkt_centroid(wkt)
    assert centroid is not None
    # Equal-area outer squares with a small hole in only the first one.
    area_outer = (2 * half) ** 2
    area_hole = 4**2
    expected_x = ((area_outer - area_hole) * x + area_outer * second_x) / (
        2 * area_outer - area_hole
    )
    assert centroid[0] == pytest.approx(expected_x, abs=0.1)
    assert centroid[1] == pytest.approx(y, abs=0.1)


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


class _Store:
    def __init__(self) -> None:
        self.scheduled: list[dict] = []

    def schedule(self, listing_id: int, due_at: int, *, force_plans: bool = False) -> None:
        self.scheduled.append(
            {"listing_id": listing_id, "due_at": due_at, "force_plans": force_plans}
        )


def _uldk_row(
    parcel_id: str,
    number: str,
    region: str,
    commune: str,
    county: str = "powiat chrzanowski",
    voivodeship: str = "małopolskie",
) -> str:
    return f"{parcel_id}|{number}|{region}|{commune}|{county}|{voivodeship}|egib"


def test_place_parcels_updates_the_listing_point() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    wfs = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"ID_DZIALKI": PARCEL_ID, "NUMER_DZIALKI": "227/1"},
                "geometry": _square(x, y),
            }
        ],
    }
    uldk_row = _uldk_row(
        PARCEL_ID,
        "227/1",
        "Jerzmanowice",
        "Jerzmanowice-Przeginia",
        county="powiat krakowski",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            param = request.url.params.get("request")
            if param == "GetParcelByXY":
                return httpx.Response(200, text=f"0\n{uldk_row}")
            if param == "GetParcelByIdOrNr":
                return httpx.Response(200, text=f"1\n{uldk_row}")
        if request.url.host == "egib.test":
            return httpx.Response(200, json=wfs)
        return httpx.Response(404)

    db = _PointDb(
        [
            {
                "id": 1,
                "source_id": "komornik",
                "external_id": "96062",
                "title": "Działka nr 227/1",
                "description": "Sprzedaż nieruchomości, obręb Jerzmanowice",
                "parcel_id": PARCEL_ID,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(handler) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 1
    assert report["from_text"] == 1
    assert db.updated[0]["source_id"] == "komornik"
    assert db.updated[0]["external_id"] == "96062"
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)
    assert db.updated[0]["lng"] == pytest.approx(lng, abs=1e-6)
    assert db.updated[0]["geo_source"] == "egib_parcel"
    assert store.scheduled == [
        {"listing_id": 1, "due_at": store.scheduled[0]["due_at"], "force_plans": True}
    ]


def test_place_parcels_prefers_text_parcel_over_coarse_xy_parcel() -> None:
    """The reported bug: Trzebinia point + conflict, text says Siersza 446/3."""
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    coarse_id = "120305_4.0012.999/1"
    target_id = "120305_4.0012.446/3"
    other_gmina_id = "021302_2.0005.446/3"
    uldk_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            param = request.url.params.get("request")
            if param == "GetParcelByXY":
                return httpx.Response(
                    200, text=f"0\n{_uldk_row(coarse_id, '999', 'Trzebinia', 'Trzebinia')}"
                )
            if param == "GetParcelByIdOrNr":
                uldk_queries.append(request.url.params["id"])
                return httpx.Response(
                    200,
                    text=(
                        "2\n"
                        + _uldk_row(
                            other_gmina_id,
                            "446/3",
                            "Siersza",
                            "Krośnice",
                            county="powiat milicki",
                            voivodeship="dolnośląskie",
                        )
                        + "\n"
                        + _uldk_row(target_id, "446/3", "Siersza", "Trzebinia")
                    ),
                )
        if request.url.host == "egib.test":
            if target_id in request.url.params.get("FILTER", ""):
                return httpx.Response(
                    200,
                    json={
                        "type": "FeatureCollection",
                        "features": [_feature("446/3", x, y)],
                    },
                )
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return httpx.Response(404)

    db = _PointDb(
        [
            {
                "id": 7,
                "source_id": "komornik",
                "external_id": "96062",
                "title": "Nieruchomość gruntowa Trzebinia",
                "description": "Sprzedam działkę nr 446/3, obręb Siersza, gmina Trzebinia",
                "parcel_id": coarse_id,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(handler) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 1
    assert report["from_text"] == 1
    assert uldk_queries == ["Siersza 446/3"]
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)
    assert db.updated[0]["lng"] == pytest.approx(lng, abs=1e-6)
    assert db.updated[0]["geo_source"] == "egib_parcel"
    assert store.scheduled[0]["listing_id"] == 7
    assert store.scheduled[0]["force_plans"] is True


def test_place_parcels_does_not_trust_a_conflicting_stored_id() -> None:
    coarse_id = "120305_4.0012.999/1"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            param = request.url.params.get("request")
            if param == "GetParcelByXY":
                return httpx.Response(
                    200, text=f"0\n{_uldk_row(coarse_id, '999', 'Trzebinia', 'Trzebinia')}"
                )
            if param == "GetParcelByIdOrNr":
                return httpx.Response(200, text="0\n")
        if request.url.host == "egib.test":
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return httpx.Response(404)

    db = _PointDb(
        [
            {
                "id": 8,
                "source_id": "komornik",
                "external_id": "96063",
                "title": "Nieruchomość gruntowa",
                "description": "działka 446/3, obręb Siersza",
                "parcel_id": coarse_id,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(handler) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 0
    assert report["skipped"] == 1
    assert db.updated == []
    assert store.scheduled == []


def test_place_parcels_uses_llm_parcel_when_text_is_vague() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    target_id = "120305_4.0012.446/3"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            param = request.url.params.get("request")
            if param == "GetParcelByXY":
                return httpx.Response(
                    200,
                    text=(
                        "0\n" + _uldk_row("120305_4.0012.999/1", "999", "Trzebinia", "Trzebinia")
                    ),
                )
            if param == "GetParcelByIdOrNr":
                assert request.url.params["id"] == "Siersza 446/3"
                return httpx.Response(
                    200,
                    text="1\n" + _uldk_row(target_id, "446/3", "Siersza", "Trzebinia"),
                )
        if request.url.host == "egib.test" and target_id in request.url.params.get("FILTER", ""):
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [_feature("446/3", x, y)],
                },
            )
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    db = _PointDb(
        [
            {
                "id": 9,
                "source_id": "komornik",
                "external_id": "96064",
                "title": "Grunt pod zabudowę",
                "description": "Atrakcyjna nieruchomość w dobrej lokalizacji.",
                "extra": json.dumps(
                    {"extracted_facts": {"parcel": {"numbers": ["446/3"], "obreb": "Siersza"}}}
                ),
                "parcel_id": None,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(handler) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 1
    assert report["from_text"] == 1
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)


def test_place_parcels_bare_number_uses_city_as_obreb_fallback() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    target_id = "120305_4.0012.591/27"
    queried: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "uldk.test":
            param = request.url.params.get("request")
            if param == "GetParcelByXY":
                return httpx.Response(
                    200,
                    text=("0\n" + _uldk_row("120305_4.0012.999/1", "999", "Centrum", "Trzebinia")),
                )
            if param == "GetParcelByIdOrNr":
                query = request.url.params["id"]
                queried.append(query)
                if query == "Trzebinia 591/27":
                    return httpx.Response(
                        200,
                        text="1\n" + _uldk_row(target_id, "591/27", "Trzebinia", "Trzebinia"),
                    )
                return httpx.Response(200, text="0\n")
        if request.url.host == "egib.test" and target_id in request.url.params.get("FILTER", ""):
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [_feature("591/27", x, y)],
                },
            )
        return httpx.Response(404)

    db = _PointDb(
        [
            {
                "id": 11,
                "source_id": "komornik",
                "external_id": "96066",
                "title": "Grunt 591/27",
                "description": "Atrakcyjna nieruchomość gruntowa.",
                "city": "Trzebinia",
                "parcel_id": None,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(handler) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 1
    assert queried == ["Centrum 591/27", "Trzebinia 591/27"]
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)
    assert db.updated[0]["geo_source"] == "egib_parcel"


def test_place_parcels_uses_stored_id_when_text_has_no_parcel() -> None:
    lat, lng = KRZCZONOW
    x, y = point_to_2180(lat, lng)
    wfs = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"ID_DZIALKI": PARCEL_ID},
                "geometry": _square(x, y),
            }
        ],
    }
    db = _PointDb(
        [
            {
                "id": 10,
                "source_id": "komornik",
                "external_id": "96065",
                "title": "Nieruchomość gruntowa",
                "description": "Dobra lokalizacja przy drodze.",
                "parcel_id": PARCEL_ID,
                "lat": 50.0,
                "lng": 20.0,
                "geo_source": "nominatim",
            }
        ]
    )
    store = _Store()
    with parcel_client(route(wfs_json=wfs)) as client:
        report = place_parcels(db, client, build_config(), limit=10, store=store)

    assert report["placed"] == 1
    assert report["from_id"] == 1
    assert db.updated[0]["lat"] == pytest.approx(lat, abs=1e-6)
    assert store.scheduled[0]["listing_id"] == 10
