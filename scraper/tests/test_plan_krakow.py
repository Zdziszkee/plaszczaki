"""Kraków MSIP plan resolver tests (synthetic GML, no network)."""

from __future__ import annotations

import httpx

from plaszczaki_scraper.plans.gison import point_to_3857
from plaszczaki_scraper.plans.krakow import (
    KRAKOW_WFS_URL,
    parse_krakow_plans,
    plan_teryt,
    resolve_krakow_plans,
)

LAT = 50.07138268590283
LNG = 19.86101048314513


def square(cx: float, cy: float, half: float = 10.0) -> str:
    points = [
        (cx - half, cy - half),
        (cx + half, cy - half),
        (cx + half, cy + half),
        (cx - half, cy + half),
        (cx - half, cy - half),
    ]
    return " ".join(f"{x:.3f} {y:.3f}" for x, y in points)


def feature(
    *,
    title: str,
    designation: str,
    kind: str,
    description: str,
    pos_list: str | None = None,
    valid_from: str = "2021-11-13T00:00:00",
) -> str:
    geometry = ""
    if pos_list:
        geometry = (
            "<BP_MPZP_POBIERANIE:geom><gml:MultiSurface><gml:surfaceMember>"
            "<gml:Polygon><gml:exterior><gml:LinearRing>"
            f'<gml:posList srsDimension="2">{pos_list}</gml:posList>'
            "</gml:LinearRing></gml:exterior></gml:Polygon>"
            "</gml:surfaceMember></gml:MultiSurface></BP_MPZP_POBIERANIE:geom>"
        )
    return (
        "<gml:featureMember>"
        '<BP_MPZP_POBIERANIE:Przeznaczenia_MPZP gml:id="x">'
        f"<BP_MPZP_POBIERANIE:nazwa_mpzp>{title}</BP_MPZP_POBIERANIE:nazwa_mpzp>"
        f"<BP_MPZP_POBIERANIE:oznaczenie>{designation}</BP_MPZP_POBIERANIE:oznaczenie>"
        f"<BP_MPZP_POBIERANIE:rodzaj_oznaczenia>{kind}</BP_MPZP_POBIERANIE:rodzaj_oznaczenia>"
        f"<BP_MPZP_POBIERANIE:opis_oznaczenia>{description}</BP_MPZP_POBIERANIE:opis_oznaczenia>"
        f"<BP_MPZP_POBIERANIE:data_obowiazywania>{valid_from}</BP_MPZP_POBIERANIE:data_obowiazywania>"
        f"{geometry}"
        "</BP_MPZP_POBIERANIE:Przeznaczenia_MPZP>"
        "</gml:featureMember>"
    )


def collection(*features: str) -> bytes:
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs" '
        'xmlns:gml="http://www.opengis.net/gml" '
        'xmlns:BP_MPZP_POBIERANIE="https://example.test/wfs">'
        f"{''.join(features)}"
        "</wfs:FeatureCollection>"
    )
    return body.encode()


def test_plan_teryt_folds_districts_onto_the_city() -> None:
    assert plan_teryt("126104") == "126101"
    assert plan_teryt("126101") == "126101"
    assert plan_teryt("120606") == "120606"


def test_parse_keeps_the_designation_that_contains_the_point() -> None:
    x, y = point_to_3857(LAT, LNG)
    payload = collection(
        feature(
            title="MORELOWA",
            designation="MN.2",
            kind="MN",
            description="Tereny zabudowy mieszkaniowej jednorodzinnej MN.2",
            pos_list=square(x + 40, y),
        ),
        feature(
            title="MORELOWA",
            designation="MN.1",
            kind="MN",
            description="Tereny zabudowy mieszkaniowej jednorodzinnej MN.1",
            pos_list=square(x, y),
        ),
    )

    plans = parse_krakow_plans(payload, lat=LAT, lng=LNG)

    assert len(plans) == 1
    assert plans[0].zone_symbol == "MN.1"
    assert plans[0].zone_label == "Tereny zabudowy mieszkaniowej jednorodzinnej MN.1"
    assert plans[0].title == "MORELOWA"
    assert plans[0].valid_from == "2021-11-13"
    assert plans[0].plan_key.startswith("krakow:")


def test_parse_drops_adjacent_plans_that_do_not_cover_the_point() -> None:
    x, y = point_to_3857(LAT, LNG)
    payload = collection(
        feature(
            title="SASIEDNI",
            designation="U.1",
            kind="U",
            description="Usługi",
            pos_list=square(x + 200, y),
        ),
        feature(
            title="MORELOWA",
            designation="MN.1",
            kind="MN",
            description="Zabudowa",
            pos_list=square(x, y),
        ),
    )

    plans = parse_krakow_plans(payload, lat=LAT, lng=LNG)

    assert [plan.title for plan in plans] == ["MORELOWA"]


def test_attribute_only_feature_is_usable() -> None:
    payload = collection(
        feature(
            title="BEZ GEOMETRII",
            designation="MW.3",
            kind="MW",
            description="Zabudowa wielorodzinna",
            pos_list=None,
        )
    )

    plans = parse_krakow_plans(payload, lat=LAT, lng=LNG)

    assert len(plans) == 1
    assert plans[0].zone_symbol == "MW.3"


def test_resolve_ignores_non_mpzp_kinds() -> None:
    assert resolve_krakow_plans(httpx.Client(), lat=LAT, lng=LNG, kind="pog") == []


def test_resolve_requests_the_point_bbox() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        x, y = point_to_3857(LAT, LNG)
        return httpx.Response(
            200,
            content=collection(
                feature(
                    title="MORELOWA",
                    designation="MN.1",
                    kind="MN",
                    description="Zabudowa",
                    pos_list=square(x, y),
                )
            ),
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        plans = resolve_krakow_plans(client, lat=LAT, lng=LNG, kind="mpzp")

    assert len(plans) == 1
    assert str(seen[0].url).startswith(KRAKOW_WFS_URL)
    assert seen[0].url.params["TYPENAME"].endswith("Przeznaczenia_MPZP")
    assert seen[0].url.params["SRSNAME"] == "EPSG:3857"
