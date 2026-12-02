"""WMS GetFeatureInfo plan resolver tests with synthetic fixtures (no network)."""

from __future__ import annotations

import httpx

from plaszczaki_scraper.plans.wms import PlanSourceDiagnostic, resolve_wms_plans

WMS_URL = "https://gmina.test/wms"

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
