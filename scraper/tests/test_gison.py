"""GISon WFS resolver tests against a recorded Krzeszowice response."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import httpx
import pytest

from plaszczaki_scraper.plans.gison import (
    MPZP_LAYER,
    POG_LAYER,
    ZONE_LAYER,
    BBox,
    PlanAct,
    PlanKind,
    _uchwala_from,
    covering_plans_for_point,
    get_feature_params,
    point_to_3857,
    resolve_plans,
    resolve_zones,
)
from plaszczaki_scraper.ratelimit import HostRateLimiter

FIXTURE = Path(__file__).parent / "fixtures" / "gison" / "krzeszowice-mpzp.gml"
WFS_URL = "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/krzeszowice"
BBOX: BBox = (2188912.0, 6470716.0, 2189912.0, 6471716.0)

ZONE_GML = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:gml="http://www.opengis.net/gml/3.2"
    xmlns:ms="http://mapserver.gis.umn.edu/mapserver">
  <wfs:member>
    <ms:app.StrefaPlanistyczna gml:id="app.StrefaPlanistyczna.1">
      <ms:msGeometry>
        <gml:Polygon srsName="urn:ogc:def:crs:EPSG::3857">
          <gml:exterior>
            <gml:LinearRing>
              <gml:posList>2189000 6471000 2189100 6471000 2189100 6471100 2189000 6471000</gml:posList>
            </gml:LinearRing>
          </gml:exterior>
          <gml:interior>
            <gml:LinearRing>
              <gml:posList srsDimension="2">2189020 6471020 2189040 6471020 2189020 6471020</gml:posList>
            </gml:LinearRing>
          </gml:interior>
        </gml:Polygon>
      </ms:msGeometry>
      <ms:strefaid>app.StrefaPlanistyczna.1</ms:strefaid>
      <ms:Typ>strefa funkcjonalna</ms:Typ>
      <ms:oznaczenie>1MN</ms:oznaczenie>
      <ms:Symbol>MN</ms:Symbol>
      <ms:nazwa>zabudowa mieszkaniowa</ms:nazwa>
    </ms:app.StrefaPlanistyczna>
  </wfs:member>
  <wfs:member>
    <ms:app.StrefaPlanistyczna gml:id="app.StrefaPlanistyczna.2">
      <ms:msGeometry/>
    </ms:app.StrefaPlanistyczna>
  </wfs:member>
</wfs:FeatureCollection>
"""

MINIMAL_ACT_GML = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:gml="http://www.opengis.net/gml/3.2"
    xmlns:ms="http://mapserver.gis.umn.edu/mapserver">
  <wfs:member>
    <ms:app.AktPlanowaniaPrzestrzennego.MPZP gml:id="act.42">
      <ms:status>obowiązujący</ms:status>
      <ms:obowiazujeOd>2020-01-01</ms:obowiazujeOd>
    </ms:app.AktPlanowaniaPrzestrzennego.MPZP>
  </wfs:member>
</wfs:FeatureCollection>
"""


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def fixture_body() -> bytes:
    return FIXTURE.read_bytes()


def static_client(body: bytes) -> httpx.Client:
    return client_for(lambda request: httpx.Response(200, content=body))


def rename_prefix(body: bytes, old: str, new: str) -> bytes:
    """Rename an XML namespace prefix in both its declaration and its uses."""
    return body.replace(b"xmlns:" + old.encode(), b"xmlns:" + new.encode()).replace(
        old.encode() + b":", new.encode() + b":"
    )


def test_resolve_mpzp_acts_from_recorded_response() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=fixture_body(), headers={"content-type": "text/xml"})

    with client_for(handler) as client:
        acts = resolve_plans(client, WFS_URL, bbox_3857=BBOX, kind="mpzp")

    assert [act.id for act in acts] == [
        "PL.ZIPPZP.6066_120606-MPZP_2014_532_XLV_14116_20261126T025245",
        "PL.ZIPPZP.6066_120606-MPZP_2017_458_XXXVII_14120_20261126T025245",
    ]
    assert [act.uchwala for act in acts] == ["XLX/532/2014", "XXXVII/458/2017"]
    assert [act.status for act in acts] == [
        "prawnie wiążący lub realizowany",
        "prawnie wiążący lub realizowany",
    ]
    assert [act.valid_from for act in acts] == ["2014-11-05", "2017-12-07"]
    assert [act.valid_to for act in acts] == [None, None]
    assert [act.kind for act in acts] == ["mpzp", "mpzp"]
    assert all("Krzeszowice" in act.title for act in acts)
    assert acts[0].source_url.endswith("/2014_532_XLV_14116")
    assert acts[1].source_url.endswith("/2017_458_XXXVII_14120")
    assert acts[0].raster_urls == (
        "https://rastry.gison.pl/tiff/krzeszowice_2000/Z01_1_2014_532_XLV_nowy.tif",
        "https://rastry.gison.pl/tiff/krzeszowice_2000/Z01_2_2014_532_XLV_nowy.tif",
    )
    assert len(acts[1].raster_urls) == 3
    assert requests[0].url.params["TYPENAMES"] == MPZP_LAYER


def test_pog_query_ignores_mpzp_features() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=fixture_body())

    with client_for(handler) as client:
        acts = resolve_plans(client, WFS_URL, bbox_3857=BBOX, kind="pog")

    assert acts == []
    assert requests[0].url.params["TYPENAMES"] == POG_LAYER


def test_zones_empty_for_fixture() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=fixture_body())

    with client_for(handler) as client:
        zones = resolve_zones(client, WFS_URL, bbox_3857=BBOX)

    assert zones == []
    assert requests[0].url.params["TYPENAMES"] == ZONE_LAYER


def test_zone_parsing_from_synthetic_gml() -> None:
    with static_client(ZONE_GML.encode()) as client:
        zones = resolve_zones(client, WFS_URL, bbox_3857=BBOX)

    assert len(zones) == 1
    zone = zones[0]
    assert zone.symbol == "MN"
    assert zone.designation == "1MN"
    assert zone.properties["Typ"] == "strefa funkcjonalna"
    assert zone.properties["strefaid"] == "app.StrefaPlanistyczna.1"
    assert zone.geometry is not None
    assert len(zone.geometry) == 2
    exterior, interior = zone.geometry
    assert exterior[0] == (2189000.0, 6471000.0)
    assert exterior[-1] == exterior[0]
    assert len(exterior) == 4
    assert len(interior) == 3


def test_act_without_idIIP_falls_back_to_gml_id() -> None:
    with static_client(MINIMAL_ACT_GML.encode()) as client:
        acts = resolve_plans(client, WFS_URL, bbox_3857=BBOX)

    assert len(acts) == 1
    assert acts[0].id == "act.42"
    assert acts[0].uchwala is None
    assert acts[0].title == ""
    assert acts[0].status == "obowiązujący"
    assert acts[0].valid_from == "2020-01-01"
    assert acts[0].source_url == WFS_URL


def test_parser_tolerates_different_namespace_prefixes() -> None:
    body = rename_prefix(fixture_body(), "ms", "gison")
    body = rename_prefix(body, "gml", "g")
    with static_client(body) as client:
        acts = resolve_plans(client, WFS_URL, bbox_3857=BBOX)

    assert [act.uchwala for act in acts] == ["XLX/532/2014", "XXXVII/458/2017"]


@pytest.mark.parametrize("body", [b"", b"  \n\t "])
def test_empty_response_returns_no_acts(body: bytes) -> None:
    with static_client(body) as client:
        assert resolve_plans(client, WFS_URL, bbox_3857=BBOX) == []
        assert resolve_zones(client, WFS_URL, bbox_3857=BBOX) == []


def test_empty_feature_collection_returns_no_acts() -> None:
    empty = """<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" numberMatched="0"/>
    """
    with static_client(empty.encode()) as client:
        assert resolve_plans(client, WFS_URL, bbox_3857=BBOX) == []
        assert resolve_zones(client, WFS_URL, bbox_3857=BBOX) == []


def test_malformed_gml_returns_no_acts() -> None:
    with static_client(b"<wfs:FeatureCollection") as client:
        assert resolve_plans(client, WFS_URL, bbox_3857=BBOX) == []


def test_http_error_propagates() -> None:
    with (
        client_for(lambda request: httpx.Response(500, text="boom")) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        resolve_plans(client, WFS_URL, bbox_3857=BBOX)


def test_get_feature_params_bbox_and_count() -> None:
    params = get_feature_params(MPZP_LAYER, bbox_3857=BBOX, limit=10)

    assert params == {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": MPZP_LAYER,
        "COUNT": "10",
        "SRSNAME": "EPSG:3857",
        "BBOX": "2188912.000,6470716.000,2189912.000,6471716.000,EPSG:3857",
    }


def test_request_headers_and_params_are_polite() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=b"")

    with client_for(handler) as client:
        resolve_plans(client, WFS_URL, bbox_3857=BBOX, kind="mpzp", limit=7)

    request = requests[0]
    assert dict(request.url.params) == get_feature_params(MPZP_LAYER, bbox_3857=BBOX, limit=7)
    assert request.headers["user-agent"].startswith("plaszczaki-scraper/")
    assert "application/gml+xml" in request.headers["accept"]


def test_invalid_arguments() -> None:
    with pytest.raises(ValueError):
        get_feature_params(MPZP_LAYER, bbox_3857=(1.0, 1.0, 0.0, 2.0), limit=5)
    with pytest.raises(ValueError):
        get_feature_params(MPZP_LAYER, bbox_3857=BBOX, limit=0)
    with client_for(lambda request: httpx.Response(200)) as client:
        with pytest.raises(ValueError):
            resolve_plans(client, WFS_URL, bbox_3857=BBOX, kind=cast("PlanKind", "wz"))
        with pytest.raises(ValueError):
            covering_plans_for_point(client, WFS_URL, 50.13, 19.63, radius_m=0)


def test_covering_plans_for_point_builds_metre_bbox() -> None:
    captured: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.url.params["BBOX"])
        return httpx.Response(200, content=fixture_body())

    lat, lng = 50.135, 19.633
    x, y = point_to_3857(lat, lng)
    with client_for(handler) as client:
        acts = covering_plans_for_point(client, WFS_URL, lat, lng, radius_m=250.0)

    assert len(acts) == 2
    minx, miny, maxx, maxy, srs = captured[0].split(",")
    assert srs == "EPSG:3857"
    assert float(minx) == pytest.approx(x - 250.0, abs=0.001)
    assert float(miny) == pytest.approx(y - 250.0, abs=0.001)
    assert float(maxx) == pytest.approx(x + 250.0, abs=0.001)
    assert float(maxy) == pytest.approx(y + 250.0, abs=0.001)


class RecordingLimiter(HostRateLimiter):
    def __init__(self) -> None:
        super().__init__(rps=1000.0)
        self.calls: list[tuple[str, float | None]] = []

    def wait(self, url: str, rps: float | None = None) -> None:
        self.calls.append((url, rps))


def test_host_rate_limiter_is_used() -> None:
    limiter = RecordingLimiter()
    with static_client(b"") as client:
        resolve_plans(client, WFS_URL, bbox_3857=BBOX, limiter=limiter, rps=0.5)
        resolve_zones(client, WFS_URL, bbox_3857=BBOX, limiter=limiter)

    assert limiter.calls == [(WFS_URL, 0.5), (WFS_URL, None)]


def test_uchwala_from_title_stops_at_space() -> None:
    assert (
        _uchwala_from("Miejscowy plan (uchwała nr XII/100/2021 z dnia 1 stycznia 2021)")
        == "XII/100/2021"
    )
    assert _uchwala_from("Plan bez numeru uchwały") is None


def test_plan_act_is_frozen() -> None:
    act = PlanAct(
        id="x",
        title="t",
        uchwala=None,
        status="",
        valid_from=None,
        valid_to=None,
        kind="mpzp",
        source_url=WFS_URL,
    )
    with pytest.raises(AttributeError):
        act.__setattr__("id", "y")
