"""WMS GetFeatureInfo plan resolver tests with synthetic fixtures (no network)."""

from __future__ import annotations

from pathlib import Path

import httpx

from plaszczaki_scraper.plans.wms import PlanSourceDiagnostic, resolve_wms_plans

WMS_URL = "https://gmina.test/wms"

FIXTURES = Path(__file__).parent / "fixtures" / "plan-wms"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


CAPABILITIES_130 = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">
  <Capability>
    <Layer>
      <Title>Gmina testowa</Title>
      <Layer queryable="1">
        <Name>mpzp</Name>
        <Title>Miejscowy plan zagospodarowania przestrzennego</Title>
        <CRS>EPSG:3857</CRS>
      </Layer>
      <Layer queryable="1">
        <Name>uzytki</Name>
        <Title>Uzytki gruntowe</Title>
        <CRS>EPSG:3857</CRS>
      </Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>
"""

CAPABILITIES_111 = """<?xml version="1.0" encoding="UTF-8"?>
<WMT_MS_Capabilities version="1.1.1">
  <Capability>
    <Layer>
      <Title>Gmina testowa</Title>
      <Layer queryable="1">
        <Name>strefy_planu</Name>
        <Title>Strefy planu</Title>
        <SRS>EPSG:2180</SRS>
      </Layer>
    </Layer>
  </Capability>
</WMT_MS_Capabilities>
"""

GFI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<msGMLOutput>
  <mpzp_layer>
    <mpzp_feature>
      <uchwala>XXXVII/458/2017</uchwala>
      <tytul>Miejscowy plan zagospodarowania przestrzennego</tytul>
      <status>obowiazujacy</status>
      <obowiazujeod>2017-12-07</obowiazujeod>
    </mpzp_feature>
  </mpzp_layer>
</msGMLOutput>
"""

GFI_HTML = """<html><body><table>
  <tr><th>Uchwała</th><td>XLV/532/2014</td></tr>
  <tr><th>Tytuł</th><td>Plan miejscowy</td></tr>
  <tr><th>Status</th><td>obowiązujący</td></tr>
</table></body></html>
"""

GFI_PLAIN = """GetFeatureInfo results
Layer: mpzp
Uchwała: XII/900/2025
Tytuł: Plan ogólny gminy
Status: w opracowaniu
"""


def client_for(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, follow_redirects=True)


def capabilities_client(
    handler,
    *,
    capabilities: str = CAPABILITIES_130,
) -> httpx.Client:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, text=capabilities)
        return handler(request)

    return client_for(httpx.MockTransport(wrapped))


def test_resolve_xml_feature_info_returns_act() -> None:
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(200, text=GFI_XML, headers={"content-type": "text/xml"})

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            provider="gmina-wms",
            diagnostics=diagnostics,
        )

    assert len(acts) == 1
    act = acts[0]
    assert act.id == "XXXVII/458/2017"
    assert act.uchwala == "XXXVII/458/2017"
    assert act.title == "Miejscowy plan zagospodarowania przestrzennego"
    assert act.status == "obowiazujacy"
    assert act.valid_from == "2017-12-07"
    assert act.kind == "mpzp"
    assert act.source_url == WMS_URL
    assert seen[0]["INFO_FORMAT"] == "text/xml"
    assert seen[0]["LAYERS"] == "mpzp"
    assert seen[0]["CRS"] == "EPSG:3857"
    assert diagnostics[-1].status == "ok"
    assert diagnostics[-1].provider == "gmina-wms"


def test_html_feature_info_is_used_when_xml_is_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["INFO_FORMAT"] == "text/xml":
            return httpx.Response(200, text="", headers={"content-type": "text/xml"})
        return httpx.Response(200, text=GFI_HTML, headers={"content-type": "text/html"})

    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.135, lng=19.633, kind="mpzp")

    assert [act.uchwala for act in acts] == ["XLV/532/2014"]
    assert acts[0].title == "Plan miejscowy"


def test_plain_text_feature_info_is_used_as_last_resort() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["INFO_FORMAT"] == "text/plain":
            return httpx.Response(200, text=GFI_PLAIN, headers={"content-type": "text/plain"})
        return httpx.Response(404, text="unsupported")

    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.135, lng=19.633, kind="pog")

    assert [act.uchwala for act in acts] == ["XII/900/2025"]
    assert acts[0].kind == "pog"
    assert acts[0].status == "w opracowaniu"


def test_blank_answer_returns_no_plan_and_an_empty_diagnostic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="brak szczegółowych informacji dla wskazanego punktu",
            headers={"content-type": "text/plain"},
        )

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "empty"
    assert "blank" in diagnostics[-1].reason


def test_no_identity_is_never_fabricated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<msGMLOutput><layer><nazwa>MPZP</nazwa></layer></msGMLOutput>",
            headers={"content-type": "text/xml"},
        )

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "empty"


def test_capabilities_without_plan_layers_makes_no_feature_info_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("GetFeatureInfo must not run without a plan layer")

    capabilities = CAPABILITIES_130.replace(
        "Miejscowy plan zagospodarowania przestrzennego", "Uzytki gruntowe"
    ).replace("mpzp", "uzytki")
    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler, capabilities=capabilities) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "empty"
    assert "no mpzp" in diagnostics[-1].reason


def test_capabilities_1_1_1_uses_srs_and_epsg_2180() -> None:
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, text=GFI_XML, headers={"content-type": "text/xml"})

    with capabilities_client(handler, capabilities=CAPABILITIES_111) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.135, lng=19.633, kind="mpzp")

    assert [act.uchwala for act in acts] == ["XXXVII/458/2017"]
    assert captured[0]["VERSION"] == "1.1.1"
    assert captured[0]["SRS"] == "EPSG:2180"
    assert "CRS" not in captured[0]
    bbox = [float(value) for value in captured[0]["BBOX"].split(",")]
    assert len(bbox) == 4
    assert bbox[0] < bbox[2]
    assert bbox[1] < bbox[3]


def test_broken_capabilities_are_an_error_diagnostic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>portal error")

    diagnostics: list[PlanSourceDiagnostic] = []
    with client_for(httpx.MockTransport(handler)) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "error"


def test_service_exception_is_not_a_plan() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                "<ServiceExceptionReport><ServiceException>"
                "Layer not queryable"
                "</ServiceException></ServiceExceptionReport>"
            ),
            headers={"content-type": "text/xml"},
        )

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.135,
            lng=19.633,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "error"
    assert diagnostics[-1].status != "ok"


def test_unknown_crs_falls_back_to_3857() -> None:
    capabilities = CAPABILITIES_130.replace("<CRS>EPSG:3857</CRS>", "")
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, text=GFI_XML, headers={"content-type": "text/xml"})

    with capabilities_client(handler, capabilities=capabilities) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.135, lng=19.633, kind="mpzp")

    assert acts
    assert captured[0]["CRS"] == "EPSG:3857"


def test_capabilities_are_cached_between_calls() -> None:
    from plaszczaki_scraper.plans.generic_wfs import CapabilitiesCache

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, text=CAPABILITIES_130, headers={"content-type": "text/xml"})
        return httpx.Response(200, text=GFI_XML, headers={"content-type": "text/xml"})

    cache = CapabilitiesCache(cache_dir=None, prefix="wms")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        for _ in range(2):
            acts = resolve_wms_plans(
                client,
                WMS_URL,
                lat=50.135,
                lng=19.633,
                kind="mpzp",
                cache=cache,
            )
            assert acts

    capability_calls = [
        request for request in requests if request.url.params.get("REQUEST") == "GetCapabilities"
    ]
    assert len(capability_calls) == 1


# ---------------------------------------------------------------------------
# Ruda Śląska-style ArcGIS/Geopard WMS
# ---------------------------------------------------------------------------


def test_ruda_style_130_fields_xml_returns_real_attributes_and_percent_encodes() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text=fixture("ruda-zone-fields.xml"),
            headers={"content-type": "text/xml"},
        )

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler, capabilities=fixture("ruda-capabilities.xml")) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.255,
            lng=18.855,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert diagnostics[-1].status == "ok"
    zone_act = next(act for act in acts if act.id == "RS_85")
    assert zone_act.uchwala == "PR.0007.65.2024"
    assert zone_act.status == "obowiązujący"
    assert zone_act.kind == "mpzp"

    zone_requests = [
        request
        for request in seen
        if request.url.params.get("QUERY_LAYERS") == "MPZP - przeznaczenia terenów"
    ]
    assert zone_requests, "the zone layer must be queried"
    zone_request = zone_requests[0]
    assert zone_request.url.params["CRS"] == "EPSG:2180"
    assert zone_request.url.params["VERSION"] == "1.3.0"
    assert zone_request.url.params["I"] == "50"
    assert zone_request.url.params["J"] == "50"
    # ArcGIS rejects '+' for spaces; OGC expects %20.
    assert "%20" in str(zone_request.url)
    assert "+" not in str(zone_request.url)

    bbox = [float(value) for value in zone_request.url.params["BBOX"].split(",")]
    assert 265_000 < bbox[0] < 266_000  # northing first for EPSG:2180 in 1.3.0
    assert 489_000 < bbox[1] < 490_000  # then easting
    assert bbox[0] < bbox[2]
    assert bbox[1] < bbox[3]


def test_130_epsg_2180_bbox_uses_northing_easting_axis_order() -> None:
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(
            200,
            text=fixture("ruda-zone-fields.xml"),
            headers={"content-type": "text/xml"},
        )

    with capabilities_client(handler, capabilities=fixture("capabilities-130-2180.xml")) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.255, lng=18.855, kind="mpzp")

    assert [act.id for act in acts] == ["RS_85"]
    bbox = [float(value) for value in captured[0]["BBOX"].split(",")]
    assert 265_000 < bbox[0] < 266_000
    assert 489_000 < bbox[1] < 490_000
    assert captured[0]["CRS"] == "EPSG:2180"


def test_111_epsg_2180_bbox_stays_easting_northing() -> None:
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, text=GFI_XML, headers={"content-type": "text/xml"})

    with capabilities_client(handler, capabilities=CAPABILITIES_111) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.255, lng=18.855, kind="mpzp")

    assert [act.uchwala for act in acts] == ["XXXVII/458/2017"]
    bbox = [float(value) for value in captured[0]["BBOX"].split(",")]
    assert 489_000 < bbox[0] < 490_000  # easting first in 1.1.1
    assert 265_000 < bbox[1] < 266_000  # then northing
    assert "SRS" in captured[0]
    assert "CRS" not in captured[0]


def test_layer_name_falls_back_to_abstract_technical_id() -> None:
    requested_layers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        layer = request.url.params["QUERY_LAYERS"]
        requested_layers.append(layer)
        if layer == "geopard.tereny":
            return httpx.Response(
                200,
                text=fixture("ruda-zone-fields.xml"),
                headers={"content-type": "text/xml"},
            )
        return httpx.Response(
            200,
            text=fixture("layer-not-defined.xml"),
            headers={"content-type": "text/xml"},
        )

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(
        handler, capabilities=fixture("capabilities-130-technical-id.xml")
    ) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.255,
            lng=18.855,
            kind="mpzp",
            diagnostics=diagnostics,
        )

    assert [act.id for act in acts] == ["RS_85"]
    assert requested_layers[0] == "MPZP - przeznaczenia terenów"
    assert "geopard.tereny" in requested_layers
    assert diagnostics[-1].status == "ok"


def test_service_exception_falls_back_to_the_next_advertised_crs() -> None:
    requested_crs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        crs = request.url.params["CRS"]
        requested_crs.append(crs)
        if crs == "EPSG:3857":
            return httpx.Response(
                200,
                text=fixture("crs-not-supported.xml"),
                headers={"content-type": "text/xml"},
            )
        return httpx.Response(
            200,
            text=fixture("ruda-zone-fields.xml"),
            headers={"content-type": "text/xml"},
        )

    with capabilities_client(
        handler, capabilities=fixture("capabilities-130-3857-2180.xml")
    ) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.255, lng=18.855, kind="mpzp")

    assert [act.id for act in acts] == ["RS_85"]
    assert requested_crs[:2] == ["EPSG:3857", "EPSG:2180"]


def test_multiple_fields_records_become_multiple_acts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=fixture("ruda-register-fields.xml"),
            headers={"content-type": "text/xml"},
        )

    with capabilities_client(handler, capabilities=fixture("capabilities-130-2180.xml")) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.255, lng=18.855, kind="mpzp")

    by_id = {act.id: act for act in acts}
    assert set(by_id) == {"RS_01", "RS_85"}
    assert by_id["RS_01"].uchwala == "1066/LXI/2006"
    assert by_id["RS_01"].status == "archiwalny"
    assert by_id["RS_01"].valid_from is None  # literal "Null" is not a date
    assert by_id["RS_85"].uchwala == "PR.0007.65.2024"
    assert by_id["RS_85"].valid_from == "2024-05-04"
    assert by_id["RS_85"].title.startswith("Miejscowy Plan Zagospodarowania")


def test_adoption_date_is_not_mistaken_for_a_uchwala_number() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=fixture("ruda-date-only-fields.xml"),
            headers={"content-type": "text/xml"},
        )

    with capabilities_client(handler, capabilities=fixture("capabilities-130-2180.xml")) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.255, lng=18.855, kind="mpzp")

    assert [act.id for act in acts] == ["RS_01_arch"]
    assert acts[0].uchwala is None
    assert acts[0].status == "archiwalny"
    assert acts[0].valid_from is None


def test_blank_html_with_a_generic_title_is_not_an_act() -> None:
    blank = (
        "<html><head><title>Geoserver GetFeatureInfo output</title></head>"
        "<body>brak danych</body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=blank, headers={"content-type": "text/html"})

    diagnostics: list[PlanSourceDiagnostic] = []
    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(
            client,
            WMS_URL,
            lat=50.065,
            lng=18.5138,
            kind="mpzp",
            provider="rejestr-wms",
            diagnostics=diagnostics,
        )

    assert acts == []
    assert diagnostics[-1].status == "empty"


def test_wrapper_title_alone_does_not_create_an_act() -> None:
    payload = (
        "<html><head><title>Geoserver GetFeatureInfo output</title></head>"
        "<body><table><tr><td>status</td><td>obowiazujacy</td></tr></table></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload, headers={"content-type": "text/html"})

    with capabilities_client(handler) as client:
        acts = resolve_wms_plans(client, WMS_URL, lat=50.065, lng=18.5138, kind="mpzp")

    assert acts == []
