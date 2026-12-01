"""TLS fallback helper and plan-adapter integration tests (no network)."""

from __future__ import annotations

from typing import Any, cast

import httpx
import pytest

from plaszczaki_scraper.plans import generic_wfs, probe, wms
from plaszczaki_scraper.plans import http as plan_http

URL = "https://gmina.test/wfs"
CERT_ERROR = "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate"

WFS_CAPABILITIES = b"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0">
  <wfs:FeatureTypeList>
    <wfs:FeatureType>
      <wfs:Name>app.AktPlanowaniaPrzestrzennego.MPZP</wfs:Name>
      <wfs:Title>MPZP</wfs:Title>
    </wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>
"""

WMS_CAPABILITIES = b"""<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">
  <Capability>
    <Layer>
      <Title>Gmina testowa</Title>
      <Layer queryable="1">
        <Name>mpzp</Name>
        <Title>Miejscowy plan zagospodarowania przestrzennego</Title>
        <CRS>EPSG:3857</CRS>
      </Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>
"""


class FailingClient:
    """A minimal client stand-in that always raises one transport error."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls: list[tuple[str, str]] = []
        self.timeout = 30.0
        self.headers = httpx.Headers({"user-agent": "plaszczaki-test"})

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, url))
        raise self.error


def mock_client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_certificate_error_retries_once_without_verification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FailingClient(httpx.ConnectError(CERT_ERROR))
    created: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> httpx.Client:
        created.append(kwargs)
        return mock_client(lambda request: httpx.Response(200, text="ok"))

    caplog.set_level("WARNING", logger="plaszczaki_scraper.plans.http")
    response = plan_http.request_with_tls_fallback(
        cast("httpx.Client", fake),
        "GET",
        URL,
        params={"REQUEST": "GetCapabilities"},
        timeout=5.0,
        client_factory=factory,
    )

    assert response.status_code == 200
    assert response.text == "ok"
    assert fake.calls == [("GET", URL)]
    assert len(created) == 1
    assert created[0]["verify"] is False
    assert created[0]["timeout"] == 5.0
    assert created[0]["follow_redirects"] is True
    assert "gmina.test" in caplog.text
    assert "without verification" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectTimeout("timed out"),
        httpx.ConnectError("[Errno 111] Connection refused"),
        httpx.ConnectError("Name or service not known"),
    ],
)
def test_non_certificate_error_never_falls_back(error: httpx.TransportError) -> None:
    fake = FailingClient(error)
    created: list[dict[str, Any]] = []

    def factory(**kwargs: Any) -> httpx.Client:  # pragma: no cover - must not run
        created.append(kwargs)
        return mock_client(lambda request: httpx.Response(200))

    with pytest.raises(type(error)):
        plan_http.request_with_tls_fallback(
            cast("httpx.Client", fake),
            "GET",
            URL,
            client_factory=factory,
        )

    assert fake.calls == [("GET", URL)]
    assert created == []


def test_successful_request_does_not_create_a_fallback_client() -> None:
    def factory(**kwargs: Any) -> httpx.Client:  # pragma: no cover - must not run
        raise AssertionError("fallback client must not be created")

    with mock_client(lambda request: httpx.Response(200, text="ok")) as client:
        response = plan_http.request_with_tls_fallback(
            client,
            "GET",
            URL,
            client_factory=factory,
        )

    assert response.status_code == 200
    assert response.text == "ok"


def test_fallback_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_http, "ALLOW_INSECURE_TLS", False)
    fake = FailingClient(httpx.ConnectError(CERT_ERROR))

    with pytest.raises(httpx.ConnectError):
        plan_http.request_with_tls_fallback(cast("httpx.Client", fake), "GET", URL)

    assert fake.calls == [("GET", URL)]


def test_generic_wfs_uses_the_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_helper(
        client: httpx.Client,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> httpx.Response:
        calls.append((method, url, kwargs))
        return httpx.Response(200, content=WFS_CAPABILITIES, request=httpx.Request(method, url))

    monkeypatch.setattr(generic_wfs, "request_with_tls_fallback", fake_helper)
    types = generic_wfs.fetch_capabilities(cast("httpx.Client", object()), URL)

    assert [item.name for item in types] == ["app.AktPlanowaniaPrzestrzennego.MPZP"]
    assert calls[0][0:2] == ("GET", URL)
    assert calls[0][2]["params"]["REQUEST"] == "GetCapabilities"


def test_generic_wfs_get_feature_uses_the_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_helper(
        client: httpx.Client,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> httpx.Response:
        request_name = kwargs["params"]["REQUEST"]
        calls.append(request_name)
        body = WFS_CAPABILITIES if request_name == "GetCapabilities" else b""
        return httpx.Response(200, content=body, request=httpx.Request(method, url))

    monkeypatch.setattr(generic_wfs, "request_with_tls_fallback", fake_helper)
    acts = generic_wfs.resolve_plans(
        cast("httpx.Client", object()),
        URL,
        bbox_3857=(1.0, 2.0, 3.0, 4.0),
        kind="mpzp",
    )

    assert acts == []
    assert calls == ["GetCapabilities", "GetFeature"]


def test_wms_uses_the_helper_for_capabilities_and_feature_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_helper(
        client: httpx.Client,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> httpx.Response:
        request_name = kwargs["params"]["REQUEST"]
        calls.append(request_name)
        if request_name == "GetCapabilities":
            return httpx.Response(
                200,
                content=WMS_CAPABILITIES,
                request=httpx.Request(method, url),
            )
        return httpx.Response(
            200,
            text="Uchwała: XII/1/2025\nTytuł: Plan miejscowy\n",
            headers={"content-type": "text/plain"},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(wms, "request_with_tls_fallback", fake_helper)
    acts = wms.resolve_wms_plans(
        cast("httpx.Client", object()),
        "https://gmina.test/wms",
        lat=50.0,
        lng=19.0,
        kind="mpzp",
    )

    assert [act.uchwala for act in acts] == ["XII/1/2025"]
    assert calls == ["GetCapabilities", "GetFeatureInfo"]


def test_probe_wms_capabilities_use_the_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_helper(
        client: httpx.Client,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> httpx.Response:
        calls.append(kwargs["params"]["REQUEST"])
        return httpx.Response(200, content=WMS_CAPABILITIES, request=httpx.Request(method, url))

    monkeypatch.setattr(probe, "request_with_tls_fallback", fake_helper)
    layers = probe.fetch_wms_layers(cast("httpx.Client", object()), "https://gmina.test/wms")

    assert layers == ["mpzp"]
    assert calls == ["GetCapabilities"]
