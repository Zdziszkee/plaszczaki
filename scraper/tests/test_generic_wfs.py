"""Generic WFS adapter tests (recorded capabilities, no network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from plaszczaki_scraper.plans.generic_wfs import (
    CapabilitiesCache,
    FeatureType,
    _status_from_type_name,
    fetch_capabilities,
    get_feature_params,
    parse_feature_types,
    resolve_plans,
    resolve_zones,
    select_act_types,
    select_zone_types,
)
from plaszczaki_scraper.ratelimit import HostRateLimiter

FIXTURES = Path(__file__).parent / "fixtures" / "generic_wfs"
BBOX = (2173569.0, 6457907.0, 2174569.0, 6458907.0)

IGEOMAP_URL = "https://vmpzp.igeomap.pl/cgi-bin/plany/120301"
INSPIRE_URL = "https://mapa.inspire-hub.pl/ows/gmina_bobowa"
VOXLY_URL = "https://voxly.pl/geoserver/voxly_app_1263011/wfs"
GEODP_URL = "https://geodp.pl/geoserver/dobczyce/wfs"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def client_for(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def static_client(body: bytes) -> httpx.Client:
    return client_for(lambda request: httpx.Response(200, content=body))


def routing_client(capabilities: bytes, feature: bytes = b"") -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, content=capabilities)
        return httpx.Response(200, content=feature)

    return client_for(handler)


def capabilities_xml(types: list[str], *, version: str = "2.0.0") -> bytes:
    entries = "".join(
        f"<wfs:FeatureType><wfs:Name>{name}</wfs:Name><wfs:Title>{name}</wfs:Title>"
        "</wfs:FeatureType>"
        for name in types
    )
    return (
        f'<wfs:WFS_Capabilities version="{version}" '
        'xmlns:wfs="http://www.opengis.net/wfs/2.0">'
        f"<wfs:FeatureTypeList>{entries}</wfs:FeatureTypeList>"
        "</wfs:WFS_Capabilities>"
    ).encode()


def test_parse_recorded_capabilities_per_provider() -> None:
    igeomap = parse_feature_types(fixture("igeomap-capabilities.xml"))
    inspire = parse_feature_types(fixture("inspire-hub-capabilities.xml"))
    voxly = parse_feature_types(fixture("voxly-capabilities.xml"))
    geodp = parse_feature_types(fixture("geodp-capabilities.xml"))

    assert [item.name for item in igeomap][:3] == [
        "ms:app.AktPlanowaniaPrzestrzennego.MPZP",
        "ms:app.DokumentFormalny.MPZP",
        "ms:app.RysunekAktuPlanowaniaPrzestrzennego.MPZP",
    ]
    assert igeomap[0].title.startswith("Zasięgi obowiązujących")
    assert igeomap[0].local_name == "app.AktPlanowaniaPrzestrzennego.MPZP"

    assert "app.AktPlanowaniaPrzestrzennego.MPZP.legalForce" in {item.name for item in inspire}
    assert any(item.name == "mpzp_meta" for item in inspire)
    assert any(item.name.startswith("voxly_app_1263011:") for item in voxly)
    # Lizmap/GeoServer 1.1 uses a default WFS namespace, no prefix on the tag.
    assert geodp[0].name == "Zbior_APP_Dobczyce_MPZP___AktPlanowaniaPrzestrzennego"
    assert geodp[0].title.startswith("Zbior_APP_Dobczyce_MPZP")


@pytest.mark.parametrize("body", [b"", b"  \n\t "])
def test_parse_feature_types_empty(body: bytes) -> None:
    assert parse_feature_types(body) == []


def test_parse_feature_types_malformed() -> None:
    assert parse_feature_types(b"<wfs:WFS_Capabilities") == []


def test_select_act_types_igeomap() -> None:
    types = parse_feature_types(fixture("igeomap-capabilities.xml"))

    selected = select_act_types(types, "mpzp")

    assert [item.name for item in selected] == ["ms:app.AktPlanowaniaPrzestrzennego.MPZP"]


def test_select_act_types_inspire_hub() -> None:
    types = parse_feature_types(fixture("inspire-hub-capabilities.xml"))

    mpzp = {item.name for item in select_act_types(types, "mpzp")}
    suikzp = {item.name for item in select_act_types(types, "suikzp")}

    # The bare ``mpzp`` layer is only a boundary geometry; the explicit INSPIRE
    # act layers win when both are advertised.
    assert mpzp == {
        "app.AktPlanowaniaPrzestrzennego.MPZP.legalForce",
        "app.AktPlanowaniaPrzestrzennego.MPZP.adoption",
        "app.AktPlanowaniaPrzestrzennego.MPZP.obsolete",
    }
    assert suikzp == {"app.AktPlanowaniaPrzestrzennego.SUIKZP.legalForce"}


def test_select_act_types_voxly_by_kind() -> None:
    types = parse_feature_types(fixture("voxly-capabilities.xml"))
    mpzp = select_act_types(types, "mpzp")
    pog = select_act_types(types, "pog")

    assert [item.name for item in mpzp] == [
        "voxly_app_1263011:app.AktPlanowaniaPrzestrzennego.MPZP.elaboration",
        "voxly_app_1263011:app.AktPlanowaniaPrzestrzennego.MPZP",
    ]
    assert [item.name for item in pog] == ["voxly_app_1263011:app.AktPlanowaniaPrzestrzennego.POG"]


def test_select_act_types_geodp_by_kind() -> None:
    types = parse_feature_types(fixture("geodp-capabilities.xml"))

    mpzp = select_act_types(types, "mpzp")
    suikzp = select_act_types(types, "suikzp")

    assert [item.name for item in mpzp] == ["Zbior_APP_Dobczyce_MPZP___AktPlanowaniaPrzestrzennego"]
    assert [item.name for item in suikzp] == [
        "Zbior_APP_Dobczyce_SUIKZP___AktPlanowaniaPrzestrzennego"
    ]


def test_select_act_types_universemapmaker_and_jocgis() -> None:
    universemapmaker = [
        FeatureType("SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_651788"),
        FeatureType("SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_249808"),
        FeatureType("SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_1_meta"),
    ]
    jocgis = [
        FeatureType("app_jejkowice_pog:AktPlanowaniaPrzestrzennego"),
        FeatureType("app_jejkowice_pog:DokumentFormalny"),
        FeatureType("app_jejkowice_pog:RysunekAktuPlanowaniaPrzestrzennego"),
    ]

    assert [item.name for item in select_act_types(universemapmaker, "mpzp")] == [
        "SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_651788",
        "SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_249808",
    ]
    assert [item.name for item in select_act_types(jocgis, "pog")] == [
        "app_jejkowice_pog:AktPlanowaniaPrzestrzennego"
    ]


def test_select_act_types_hyperview_excludes_metadata_and_zones() -> None:
    types = [
        FeatureType("default:app-mpzp-metadane"),
        FeatureType("default:POG_Akt_Planowania_Przestrzennego"),
        FeatureType("default:POG_Strefy_Planistyczne"),
        FeatureType("default:POG_Dokument_Formalny"),
        FeatureType("default:Zbior_APP_MPZP_obowiazujace_Zabrze"),
    ]

    assert [item.name for item in select_act_types(types, "mpzp")] == [
        "default:Zbior_APP_MPZP_obowiazujace_Zabrze"
    ]
    assert [item.name for item in select_act_types(types, "pog")] == [
        "default:POG_Akt_Planowania_Przestrzennego"
    ]


def test_select_act_types_keeps_bare_kind_when_only_option() -> None:
    types = [FeatureType("mpzp"), FeatureType("mpzp_meta")]

    assert [item.name for item in select_act_types(types, "mpzp")] == ["mpzp"]


def test_select_act_types_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError):
        select_act_types([], cast("Any", "wz"))


def test_select_zone_types() -> None:
    types = [
        FeatureType("ms:app.StrefaPlanistyczna"),
        FeatureType("default:POG_Strefy_Planistyczne"),
        FeatureType("voxly:app.AktPlanowaniaPrzestrzennego.MPZP"),
        FeatureType("app.StrefaPlanistyczna_metadane"),
    ]

    assert [item.name for item in select_zone_types(types)] == [
        "ms:app.StrefaPlanistyczna",
        "default:POG_Strefy_Planistyczne",
    ]


def test_status_from_type_name_suffixes() -> None:
    assert _status_from_type_name("app.AktPlanowaniaPrzestrzennego.MPZP.legalForce") == (
        "prawnie wiążący lub realizowany"
    )
    assert _status_from_type_name("app.AktPlanowaniaPrzestrzennego.MPZP.adoption") == (
        "w trakcie przyjmowania"
    )
    assert _status_from_type_name("app.AktPlanowaniaPrzestrzennego.MPZP.elaboration") == (
        "w opracowaniu"
    )
    assert _status_from_type_name("app.AktPlanowaniaPrzestrzennego.MPZP.obsolete") == (
        "nieaktualny"
    )
    assert _status_from_type_name("Zbior_APP_MPZP_obowiazujace_Zabrze") == (
        "prawnie wiążący lub realizowany"
    )
    assert _status_from_type_name("app.AktPlanowaniaPrzestrzennego.MPZP") == ""


def test_resolve_igeomap_act_from_recorded_response() -> None:
    with routing_client(fixture("igeomap-capabilities.xml"), fixture("igeomap-act.gml")) as http:
        acts = resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind="mpzp")

    assert len(acts) == 1
    act = acts[0]
    assert act.id == "120301-MPZP/XIII.106.2015_P1/00001"
    assert act.title.startswith("w sprawie miejscowego planu")
    assert act.uchwala == "XIII/106/2015"
    assert act.status == "prawnie wiążący lub realizowany"
    assert act.valid_from == "2016-01-06"
    assert act.valid_to is None
    assert act.kind == "mpzp"
    assert act.source_url == "https://example.test/pln/001.pdf"
    assert act.raster_urls == ("https://example.test/tiff/001",)


def test_resolve_inspire_act_from_recorded_response() -> None:
    with routing_client(
        fixture("inspire-hub-capabilities.xml"), fixture("inspire-hub-act.gml")
    ) as http:
        acts = resolve_plans(http, INSPIRE_URL, bbox_3857=BBOX, kind="mpzp")

    assert len(acts) == 1
    act = acts[0]
    assert act.id == "PL.ZIPPZP.5339_120503-MPZP_GRANICA_F2_20220525T094034"
    assert (
        act.title
        == "Miejscowy plan zagospodarowania przestrzennego Gminy Bobowa (uchwała nr IV/25/03)"
    )
    assert act.uchwala == "IV/25/03"
    assert act.status == "prawnie wiążący lub realizowany"
    assert act.valid_from == "2003-04-03"
    assert act.source_url == "https://example.test/dokument/IV_25_03"
    assert act.raster_urls == ("https://example.test/a.tif", "https://example.test/b.tif")


def test_resolve_plans_uses_comma_separated_typenames() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, content=fixture("inspire-hub-capabilities.xml"))
        return httpx.Response(200, content=fixture("inspire-hub-act.gml"))

    with client_for(handler) as http:
        resolve_plans(http, INSPIRE_URL, bbox_3857=BBOX, kind="mpzp", limit=50)

    feature_request = next(
        request for request in requests if request.url.params.get("REQUEST") == "GetFeature"
    )
    assert feature_request.url.params["TYPENAMES"].split(",") == [
        "app.AktPlanowaniaPrzestrzennego.MPZP.legalForce",
        "app.AktPlanowaniaPrzestrzennego.MPZP.adoption",
        "app.AktPlanowaniaPrzestrzennego.MPZP.obsolete",
    ]
    assert feature_request.url.params["COUNT"] == "50"
    assert feature_request.url.params["SRSNAME"] == "EPSG:3857"
    assert feature_request.url.params["BBOX"].endswith(",EPSG:3857")


def test_resolve_plans_batches_large_type_sets() -> None:
    names = [f"SzczawnicaMPZP:aktplanowaniaprzestrzennego_id_{index}" for index in range(45)]
    requests: list[httpx.Request] = []
    empty = b'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" numberMatched="0"/>'

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, content=capabilities_xml(names))
        return httpx.Response(200, content=empty)

    with client_for(handler) as http:
        acts = resolve_plans(
            http,
            "https://geo.universemapmaker.online/geoserver/SzczawnicaMPZP/wfs",
            bbox_3857=BBOX,
            kind="mpzp",
            batch_size=20,
        )

    assert acts == []
    feature_requests = [
        request for request in requests if request.url.params.get("REQUEST") == "GetFeature"
    ]
    assert len(feature_requests) == 3
    batches = [request.url.params["TYPENAMES"].split(",") for request in feature_requests]
    assert [len(batch) for batch in batches] == [20, 20, 5]
    assert [name for batch in batches for name in batch] == names


def test_resolve_plans_derives_status_from_type_suffix() -> None:
    capabilities = capabilities_xml(["app.AktPlanowaniaPrzestrzennego.MPZP.adoption"])
    gml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection
        xmlns:wfs="http://www.opengis.net/wfs/2.0"
        xmlns:gml="http://www.opengis.net/gml/3.2"
        xmlns:app="http://example.test/app">
      <wfs:member>
        <app:app.AktPlanowaniaPrzestrzennego.MPZP.adoption gml:id="act.1">
          <app:gml_id>PL.ZIPPZP.1</app:gml_id>
          <app:tytul>Projekt planu</app:tytul>
        </app:app.AktPlanowaniaPrzestrzennego.MPZP.adoption>
      </wfs:member>
    </wfs:FeatureCollection>
    """

    with routing_client(capabilities, gml) as http:
        acts = resolve_plans(http, INSPIRE_URL, bbox_3857=BBOX, kind="mpzp")

    assert len(acts) == 1
    assert acts[0].status == "w trakcie przyjmowania"


def test_resolve_plans_tolerates_gml_31_feature_member() -> None:
    name = "Zbior_APP_Test_MPZP___AktPlanowaniaPrzestrzennego"
    capabilities = (
        f'<wfs:WFS_Capabilities version="1.1.0" xmlns:wfs="http://www.opengis.net/wfs">'
        f"<wfs:FeatureTypeList><wfs:FeatureType><wfs:Name>{name}</wfs:Name>"
        f"</wfs:FeatureType></wfs:FeatureTypeList></wfs:WFS_Capabilities>"
    ).encode()
    gml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection
        xmlns:wfs="http://www.opengis.net/wfs"
        xmlns:gml="http://www.opengis.net/gml"
        xmlns:app="http://example.test/app">
      <gml:featureMember>
        <app:{name} gml:id="act.1">
          <app:gml_id>PL.ZIPPZP.31</app:gml_id>
          <app:tytul>Plan GML 3.1</app:tytul>
          <app:obowiazujeOd>2020-01-01</app:obowiazujeOd>
        </app:{name}>
      </gml:featureMember>
    </wfs:FeatureCollection>
    """.encode()

    with routing_client(capabilities, gml) as http:
        acts = resolve_plans(http, GEODP_URL, bbox_3857=BBOX, kind="mpzp")

    assert len(acts) == 1
    assert acts[0].id == "PL.ZIPPZP.31"
    assert acts[0].title == "Plan GML 3.1"
    assert acts[0].valid_from == "2020-01-01"


def test_resolve_plans_supports_suikzp_kind() -> None:
    name = "Zbior_APP_Dobczyce_SUIKZP___AktPlanowaniaPrzestrzennego"
    gml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection
        xmlns:wfs="http://www.opengis.net/wfs/2.0"
        xmlns:gml="http://www.opengis.net/gml/3.2"
        xmlns:app="http://example.test/app">
      <wfs:member>
        <app:{name} gml:id="act.1">
          <app:gml_id>PL.ZIPPZP.5332_SUIKZP_XV.109.11</app:gml_id>
          <app:tytul>Studium uwarunkowań (uchwała nr XV/109/11)</app:tytul>
        </app:{name}>
      </wfs:member>
    </wfs:FeatureCollection>
    """.encode()

    with routing_client(fixture("geodp-capabilities.xml"), gml) as http:
        acts = resolve_plans(http, GEODP_URL, bbox_3857=BBOX, kind="suikzp")

    assert len(acts) == 1
    assert acts[0].kind == "suikzp"
    assert acts[0].uchwala == "XV/109/11"


@pytest.mark.parametrize("body", [b"", b"  \n\t ", b"<wfs:FeatureCollection"])
def test_resolve_plans_empty_or_malformed_returns_no_acts(body: bytes) -> None:
    with routing_client(fixture("igeomap-capabilities.xml"), body) as http:
        assert resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind="mpzp") == []


def test_resolve_plans_skips_bare_boundary_feature_without_attributes() -> None:
    capabilities = capabilities_xml(["mpzp"])
    gml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection
        xmlns:wfs="http://www.opengis.net/wfs/2.0"
        xmlns:gml="http://www.opengis.net/gml/3.2"
        xmlns:app="http://example.test/app">
      <wfs:member>
        <app:mpzp gml:id="mpzp.1">
          <app:id>1</app:id>
        </app:mpzp>
      </wfs:member>
    </wfs:FeatureCollection>
    """

    with routing_client(capabilities, gml) as http:
        acts = resolve_plans(http, INSPIRE_URL, bbox_3857=BBOX, kind="mpzp")

    assert acts == []


def test_resolve_plans_without_matching_types_skips_get_feature() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=fixture("geodp-capabilities.xml"))

    with client_for(handler) as http:
        acts = resolve_plans(http, GEODP_URL, bbox_3857=BBOX, kind="pog")

    assert acts == []
    assert [request.url.params["REQUEST"] for request in requests] == ["GetCapabilities"]


def test_resolve_plans_http_error_propagates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, content=fixture("igeomap-capabilities.xml"))
        return httpx.Response(500, text="boom")

    with client_for(handler) as http, pytest.raises(httpx.HTTPStatusError):
        resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind="mpzp")


def test_resolve_plans_capabilities_http_error_propagates() -> None:
    with (
        client_for(lambda request: httpx.Response(502, text="bad gateway")) as http,
        pytest.raises(httpx.HTTPStatusError),
    ):
        resolve_plans(http, "https://sip.mikolow.eu/wfs", bbox_3857=BBOX, kind="mpzp")


def test_resolve_zones_from_strefa_layer() -> None:
    capabilities = capabilities_xml(["app.StrefaPlanistyczna"])
    zone_gml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <wfs:FeatureCollection
        xmlns:wfs="http://www.opengis.net/wfs/2.0"
        xmlns:gml="http://www.opengis.net/gml/3.2"
        xmlns:app="http://example.test/app">
      <wfs:member>
        <app:app.StrefaPlanistyczna gml:id="zone.1">
          <app:geometry>
            <gml:Polygon>
              <gml:exterior>
                <gml:LinearRing>
                  <gml:posList>2189000 6471000 2189100 6471000 2189100 6471100
                    2189000 6471000</gml:posList>
                </gml:LinearRing>
              </gml:exterior>
              <gml:interior>
                <gml:LinearRing>
                  <gml:posList>2189020 6471020 2189040 6471020 2189030 6471040
                    2189020 6471020</gml:posList>
                </gml:LinearRing>
              </gml:interior>
            </gml:Polygon>
          </app:geometry>
          <app:symbol>MN</app:symbol>
          <app:oznaczenie>1MN</app:oznaczenie>
          <app:nazwa>zabudowa mieszkaniowa</app:nazwa>
        </app:app.StrefaPlanistyczna>
      </wfs:member>
      <wfs:member>
        <app:app.StrefaPlanistyczna gml:id="zone.2">
          <app:geom>
            <gml:Polygon>
              <gml:exterior>
                <gml:LinearRing>
                  <gml:pos>2188000 6470000</gml:pos>
                  <gml:pos>2188100 6470000</gml:pos>
                  <gml:pos>2188000 6470000</gml:pos>
                </gml:LinearRing>
              </gml:exterior>
            </gml:Polygon>
          </app:geom>
          <app:symbol>U</app:symbol>
        </app:app.StrefaPlanistyczna>
      </wfs:member>
    </wfs:FeatureCollection>
    """

    with routing_client(capabilities, zone_gml) as http:
        zones = resolve_zones(http, INSPIRE_URL, bbox_3857=BBOX)

    assert len(zones) == 2
    zone = zones[0]
    assert zone.symbol == "MN"
    assert zone.designation == "1MN"
    assert zone.properties["nazwa"] == "zabudowa mieszkaniowa"
    assert zone.geometry is not None
    assert len(zone.geometry) == 2
    assert zone.geometry[0][0] == (2189000.0, 6471000.0)
    assert zone.geometry[1][1] == (2189040.0, 6471020.0)

    # The pos-only fallback also produces a usable ring.
    assert zones[1].symbol == "U"
    assert zones[1].geometry == (
        ((2188000.0, 6470000.0), (2188100.0, 6470000.0), (2188000.0, 6470000.0)),
    )


def test_resolve_zones_without_zone_layer_returns_empty() -> None:
    with routing_client(fixture("inspire-hub-capabilities.xml")) as http:
        assert resolve_zones(http, INSPIRE_URL, bbox_3857=BBOX) == []


def test_capabilities_cache_reuses_memory_and_disk(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=fixture("igeomap-capabilities.xml"))

    with client_for(handler) as http:
        cache = CapabilitiesCache(tmp_path)
        first = fetch_capabilities(http, IGEOMAP_URL, cache=cache)
        second = fetch_capabilities(http, IGEOMAP_URL, cache=cache)
        assert [item.name for item in second] == [item.name for item in first]

        fresh_cache = CapabilitiesCache(tmp_path)
        disk = fetch_capabilities(http, IGEOMAP_URL, cache=fresh_cache)

    assert [item.name for item in disk] == [item.name for item in first]
    assert len(calls) == 1
    assert list(tmp_path.glob("wfs-*.xml"))


def test_fetch_capabilities_malformed_returns_empty() -> None:
    with static_client(b"not xml") as http:
        assert fetch_capabilities(http, IGEOMAP_URL) == []


def test_get_feature_params_for_wfs_2_and_1_1() -> None:
    params_2 = get_feature_params(
        ["a:one", "a:two"],
        bbox_3857=(1.0, 2.0, 3.0, 4.0),
        limit=10,
        version="2.0.0",
    )
    params_1 = get_feature_params(
        ["a:one"],
        bbox_3857=(1.0, 2.0, 3.0, 4.0),
        limit=10,
        version="1.1.0",
    )

    assert params_2["TYPENAMES"] == "a:one,a:two"
    assert "TYPENAME" not in params_2
    assert params_2["COUNT"] == "10"
    assert params_2["BBOX"] == "1.000,2.000,3.000,4.000,EPSG:3857"
    assert params_1["TYPENAME"] == "a:one"
    assert "TYPENAMES" not in params_1


def test_get_feature_params_rejects_invalid_arguments() -> None:
    with pytest.raises(ValueError):
        get_feature_params([], bbox_3857=BBOX, limit=10)
    with pytest.raises(ValueError):
        get_feature_params(["a:one"], bbox_3857=(1.0, 1.0, 0.0, 2.0), limit=10)
    with pytest.raises(ValueError):
        get_feature_params(["a:one"], bbox_3857=BBOX, limit=0)


def test_resolve_plans_rejects_invalid_arguments() -> None:
    with static_client(b"") as http:
        with pytest.raises(ValueError):
            resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind=cast("Any", "wz"))
        with pytest.raises(ValueError):
            resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind="mpzp", limit=0)
        with pytest.raises(ValueError):
            resolve_zones(http, IGEOMAP_URL, bbox_3857=BBOX, limit=0)


class RecordingLimiter(HostRateLimiter):
    def __init__(self) -> None:
        super().__init__(rps=1000.0)
        self.calls: list[tuple[str, float | None]] = []

    def wait(self, url: str, rps: float | None = None) -> None:
        self.calls.append((url, rps))


def test_host_rate_limiter_is_used() -> None:
    limiter = RecordingLimiter()

    with static_client(b"") as http:
        fetch_capabilities(http, IGEOMAP_URL, limiter=limiter, rps=0.5)
        resolve_plans(http, IGEOMAP_URL, bbox_3857=BBOX, kind="mpzp", limiter=limiter)
        resolve_zones(http, IGEOMAP_URL, bbox_3857=BBOX, limiter=limiter)

    assert limiter.calls == [
        (IGEOMAP_URL, 0.5),
        (IGEOMAP_URL, None),
        (IGEOMAP_URL, None),
    ]
