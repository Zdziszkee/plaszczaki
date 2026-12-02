"""POG WFS parsing tests against synthetic Rejestr Urbanistyczny GML (no network).

The fixtures mimic the real ``app-pog`` WFS: a ``wfs:FeatureCollection`` with
``wfs:member`` features, direct-child attributes, ``status`` carrying an
``xlink:title``, and ``gml:posList`` coordinates in EPSG:2180 authority order
(northing, easting).
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from lxml import etree  # ty: ignore[missing-module-member]

from plaszczaki_scraper.parcels.uldk import point_to_2180
from plaszczaki_scraper.plans.pog_wfs import (
    RU_POG_WFS_URL,
    PogObservation,
    PogZone,
    _bbox,
    _contains,
    parse_ouz,
    parse_zones,
    resolve_pog,
)

# A real plot near Kraków; projects to about (easting 569500, northing 285540).
LAT = 50.432852389452336
LNG = 19.97887869855676
EASTING, NORTHING = point_to_2180(LAT, LNG)

FIXTURES = Path(__file__).parent / "fixtures" / "plan-pog"
ZONE_TYPE = "app-pog:StrefaPlanistyczna"
OUZ_TYPE = "app-pog:ObszarUzupelnieniaZabudowy"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def load_features(name: str) -> list[etree._Element]:
    """Return the feature elements of a fixture, mirroring ``_query``."""
    root = etree.fromstring(fixture(name).encode("utf-8"))
    features: list[etree._Element] = []
    for member in root.iter():
        if _local(member.tag) != "member":
            continue
        feature = next((child for child in member if isinstance(child.tag, str)), None)
        if feature is not None:
            features.append(feature)
    return features


def wfs_client(
    *,
    zones: str = "zones.xml",
    ouz: str = "ouz-inside.xml",
    status: int = 200,
    request_log: list[httpx.Request] | None = None,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request_log is not None:
            request_log.append(request)
        if status != 200:
            return httpx.Response(status, text="service unavailable")
        type_name = request.url.params.get("TYPENAMES", "")
        name = zones if type_name == ZONE_TYPE else ouz
        return httpx.Response(
            200,
            content=fixture(name).encode("utf-8"),
            headers={"content-type": "application/gml+xml"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# Coordinate sanity
# ---------------------------------------------------------------------------


def test_real_point_projects_to_the_expected_2180_position() -> None:
    assert pytest.approx(569_500.0, abs=0.01) == EASTING
    assert pytest.approx(285_540.0, abs=0.01) == NORTHING


def test_bbox_is_easting_northing_in_epsg_2180() -> None:
    assert _bbox(LAT, LNG, 80.0) == "569420.00,285460.00,569580.00,285620.00,EPSG:2180"
    assert _bbox(LAT, LNG, 120.0) == "569380.00,285420.00,569620.00,285660.00,EPSG:2180"


# ---------------------------------------------------------------------------
# parse_zones
# ---------------------------------------------------------------------------


def test_parse_zones_flags_the_containing_zone_and_leaves_the_neighbour_out() -> None:
    zones = parse_zones(load_features("zones.xml"), lat=LAT, lng=LNG)

    assert [zone.symbol for zone in zones] == ["SO", "MNW"]
    assert [zone.oznaczenie for zone in zones] == ["217SO", "32MNW"]
    assert [zone.containing for zone in zones] == [True, False]


def test_parse_zones_maps_planning_parameters_and_polish_decimals() -> None:
    zones = parse_zones(load_features("zones.xml"), lat=LAT, lng=LNG)
    containing, neighbour = zones

    assert containing.params == {
        "maxCoveragePct": 35.5,
        "maxIntensity": 1.8,
        "maxHeightM": 12.0,
        "minBioPct": 30.0,
    }
    # Missing parameters are reported as None, never fabricated as 0.
    assert neighbour.params == {
        "maxCoveragePct": None,
        "maxIntensity": None,
        "maxHeightM": None,
        "minBioPct": None,
    }


def test_parse_zones_keeps_geometry_in_northing_easting_order() -> None:
    zones = parse_zones(load_features("zones.xml"), lat=LAT, lng=LNG)

    assert zones[0].geometry == (
        (285300.0, 569200.0),
        (285300.0, 569800.0),
        (285800.0, 569800.0),
        (285800.0, 569200.0),
        (285300.0, 569200.0),
    )
    assert zones[1].geometry[0] == (285820.0, 569200.0)


def test_parse_zones_with_an_empty_collection_returns_nothing() -> None:
    assert parse_zones(load_features("zones-empty.xml"), lat=LAT, lng=LNG) == ()
    assert parse_zones([], lat=LAT, lng=LNG) == ()


def test_parse_zones_does_not_invent_a_symbol() -> None:
    assert parse_zones(load_features("zones-unnamed.xml"), lat=LAT, lng=LNG) == ()


def test_parse_zones_raises_on_a_broken_poslist() -> None:
    with pytest.raises(ValueError):
        parse_zones(load_features("zones-bad-poslist.xml"), lat=LAT, lng=LNG)


def test_parse_zones_excludes_a_point_inside_a_hole() -> None:
    zones = parse_zones(load_features("zones-with-hole.xml"), lat=LAT, lng=LNG)

    assert zones[0].containing is False


# ---------------------------------------------------------------------------
# _contains / parse_ouz
# ---------------------------------------------------------------------------


def test_contains_uses_even_odd_for_a_concave_ring() -> None:
    ring = ((0.0, 0.0), (0.0, 3.0), (1.0, 3.0), (1.0, 1.0), (3.0, 1.0), (3.0, 0.0))

    assert _contains(ring, 0.5, 2.5) is True  # inside the tall arm
    assert _contains(ring, 2.5, 0.5) is True  # inside the long arm
    assert _contains(ring, 2.5, 2.5) is False  # the notch
    assert _contains(ring, -1.0, 2.0) is False
    assert _contains((), 0.0, 0.0) is False


def test_parse_ouz_is_true_only_inside_an_ouz_polygon() -> None:
    assert parse_ouz(load_features("ouz-inside.xml"), lat=LAT, lng=LNG) is True
    assert parse_ouz(load_features("ouz-outside.xml"), lat=LAT, lng=LNG) is False
    assert parse_ouz(load_features("ouz-empty.xml"), lat=LAT, lng=LNG) is False
    assert parse_ouz([], lat=LAT, lng=LNG) is False


def test_parse_ouz_is_true_when_any_feature_contains_the_point() -> None:
    assert parse_ouz(load_features("ouz-mixed.xml"), lat=LAT, lng=LNG) is True


# ---------------------------------------------------------------------------
# PogObservation
# ---------------------------------------------------------------------------


def test_as_details_flattens_zones_and_params() -> None:
    zones = parse_zones(load_features("zones.xml"), lat=LAT, lng=LNG)
    observation = PogObservation(
        zones=zones,
        ouz=True,
        status="obowiązujący",
        valid_from="2026-04-14",
        version="2026-04-14T00:00:00",
    )

    assert observation.as_details() == {
        "zones": [
            {
                "symbol": "SO",
                "oznaczenie": "217SO",
                "containing": True,
                "maxCoveragePct": 35.5,
                "maxIntensity": 1.8,
                "maxHeightM": 12.0,
                "minBioPct": 30.0,
            },
            {
                "symbol": "MNW",
                "oznaczenie": "32MNW",
                "containing": False,
                "maxCoveragePct": None,
                "maxIntensity": None,
                "maxHeightM": None,
                "minBioPct": None,
            },
        ],
        "ouz": True,
        "status": "obowiązujący",
        "version": "2026-04-14T00:00:00",
        "validFrom": "2026-04-14",
    }


def _zone(symbol: str, *, containing: bool) -> PogZone:
    return PogZone(
        symbol=symbol,
        oznaczenie=symbol,
        params={},
        containing=containing,
    )


def test_dominant_prefers_the_containing_zone() -> None:
    observation = PogObservation(
        zones=(_zone("MNW", containing=False), _zone("SO", containing=True))
    )

    assert observation.dominant == _zone("SO", containing=True)


def test_dominant_returns_a_single_non_containing_zone() -> None:
    assert PogObservation(zones=(_zone("SO", containing=False),)).dominant == _zone(
        "SO", containing=False
    )


def test_dominant_is_none_when_ambiguous_or_empty() -> None:
    ambiguous = (_zone("SO", containing=False), _zone("MNW", containing=False))
    assert PogObservation(zones=ambiguous).dominant is None
    assert PogObservation().dominant is None


# ---------------------------------------------------------------------------
# resolve_pog over httpx.MockTransport
# ---------------------------------------------------------------------------


def test_resolve_pog_queries_zones_then_ouz_in_epsg_2180() -> None:
    requests: list[httpx.Request] = []
    with wfs_client(request_log=requests) as client:
        observation = resolve_pog(client, lat=LAT, lng=LNG)

    assert len(requests) == 2
    assert [request.url.params["TYPENAMES"] for request in requests] == [ZONE_TYPE, OUZ_TYPE]
    for request in requests:
        assert str(request.url).startswith(RU_POG_WFS_URL)
        assert request.url.params["SERVICE"] == "WFS"
        assert request.url.params["VERSION"] == "2.0.0"
        assert request.url.params["REQUEST"] == "GetFeature"
        assert request.url.params["BBOX"].endswith(",EPSG:2180")
        assert request.headers["User-Agent"]
    assert requests[0].url.params["BBOX"] == "569420.00,285460.00,569580.00,285620.00,EPSG:2180"
    assert requests[0].url.params["COUNT"] == "50"
    assert requests[1].url.params["COUNT"] == "10"

    assert [zone.symbol for zone in observation.zones] == ["SO", "MNW"]
    assert [zone.containing for zone in observation.zones] == [True, False]
    assert observation.ouz is True
    assert observation.status == "obowiązujący"
    assert observation.valid_from == "2026-04-14"
    assert observation.version == "2026-04-14T00:00:00"


def test_resolve_pog_respects_a_custom_radius() -> None:
    requests: list[httpx.Request] = []
    with wfs_client(request_log=requests) as client:
        resolve_pog(client, lat=LAT, lng=LNG, radius_m=120.0)

    assert requests[0].url.params["BBOX"] == ("569380.00,285420.00,569620.00,285660.00,EPSG:2180")


def test_resolve_pog_ouz_is_false_when_the_point_is_outside_every_ouz() -> None:
    with wfs_client(ouz="ouz-outside.xml") as client:
        observation = resolve_pog(client, lat=LAT, lng=LNG)

    assert observation.ouz is False
    assert observation.zones


def test_resolve_pog_without_zones_reports_nothing_and_does_not_invent_metadata() -> None:
    with wfs_client(zones="zones-empty.xml") as client:
        observation = resolve_pog(client, lat=LAT, lng=LNG)

    assert observation.zones == ()
    assert observation.ouz is False
    assert observation.status is None
    assert observation.valid_from is None
    assert observation.version is None


def test_resolve_pog_propagates_http_errors_without_querying_ouz() -> None:
    requests: list[httpx.Request] = []
    with (
        wfs_client(status=500, request_log=requests) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        resolve_pog(client, lat=LAT, lng=LNG)

    assert len(requests) == 1


def test_resolve_pog_propagates_malformed_xml() -> None:
    with wfs_client(zones="broken.xml") as client, pytest.raises(etree.XMLSyntaxError):
        resolve_pog(client, lat=LAT, lng=LNG)


def test_well_formed_exception_report_is_not_turned_into_zones() -> None:
    # A GML exception report carries no zone data; it must raise instead of
    # being reported as "no POG here".
    with (
        wfs_client(zones="exception-report.xml", ouz="zones-empty.xml") as client,
        pytest.raises(RuntimeError, match="RU WFS exception"),
    ):
        resolve_pog(client, lat=LAT, lng=LNG)
