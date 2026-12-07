from __future__ import annotations

from typing import Any

import pytest

from plaszczaki_scraper.geocode import (
    AddressQuery,
    GeocodeResolver,
    _query_variants,
    _road_matches,
    _split_street,
    _without_flat,
    build_address_query,
)
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry


def _registry() -> RegionRegistry:
    return RegionRegistry.load()


def _listing(**overrides: Any) -> Listing:
    values: dict[str, Any] = {
        "source_id": "test",
        "external_id": "1",
        "url": "https://example.test/1",
        "voivodeship": "malopolskie",
        "city": "Kraków",
        "street": "ul. Długa 5",
    }
    values.update(overrides)
    return Listing(**values)


def _candidate(
    *,
    road: str = "Długa",
    house_number: str | None = "5",
    city: str = "Kraków",
    lat: float = 50.0614,
    lng: float = 19.9366,
    state: str = "województwo małopolskie",
    place_id: int = 1,
    address_type: str = "house",
) -> dict[str, Any]:
    address: dict[str, Any] = {
        "road": road,
        "city": city,
        "state": state,
        "country": "Polska",
        "country_code": "pl",
    }
    if house_number is not None:
        address["house_number"] = house_number
    return {
        "place_id": place_id,
        "lat": str(lat),
        "lon": str(lng),
        "display_name": f"{road} {house_number or ''}, {city}, {state}, Polska",
        "addresstype": address_type,
        "type": address_type,
        "address": address,
    }


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"road": "Inna"}, "road mismatch"),
        ({"city": "Warszawa"}, "city mismatch"),
        ({"house_number": "6"}, "house number mismatch"),
        ({"house_number": None}, "house number missing"),
    ],
)
def test_single_result_must_agree_on_requested_address(
    overrides: dict[str, Any],
    reason: str,
) -> None:
    listing = _listing()
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [_candidate(**overrides)],
        address,
        require_house_number=True,
    )

    assert isinstance(result, str)
    assert reason in result


@pytest.mark.parametrize(
    ("requested", "result"),
    [
        ("Kraszewskiego", "Józefa Ignacego Kraszewskiego"),
        ("Kaspra del Bufalo", "Świętego Kaspra del Bufalo"),
        ("Pułaskiego", "Generała Kazimierza Pułaskiego"),
        ("Bł. Karoliny", "Błogosławionej Karoliny"),
        ("Św. Wawrzyńca", "Świętego Wawrzyńca"),
        ("Ks. Strzody", "Księdza Marcina Strzody"),
        ("J. Piłsudskiego", "Marszałka Józefa Piłsudskiego"),
        ("dr. Henryka Jordana", "Doktora Henryka Jordana"),
        ("MB Fatimskiej", "Matki Bożej Fatimskiej"),
        ("Długa", "Długa"),
        ("ul. Długa", "Długa"),
        ("Rynek", "Rynek Główny"),
    ],
)
def test_road_names_match_on_patronymic_suffix(requested: str, result: str) -> None:
    assert _road_matches(result, requested)


def test_road_names_still_reject_different_roads() -> None:
    assert not _road_matches("Inna", "Długa")
    assert not _road_matches("Ogrodowa", "Zielona")
    assert not _road_matches("Nowogrodzka", "Grodzka")


def test_patronymic_road_name_is_accepted() -> None:
    listing = _listing(street="Kraszewskiego 2/14")
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [_candidate(road="Józefa Ignacego Kraszewskiego", house_number="2")],
        address,
        require_house_number=True,
    )

    assert not isinstance(result, str)


def test_abbreviated_road_name_is_accepted() -> None:
    listing = _listing(street="Bł. Karoliny")
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [_candidate(road="Błogosławionej Karoliny", house_number=None, address_type="road")],
        address,
    )

    assert not isinstance(result, str)


def test_truncated_city_name_is_accepted() -> None:
    listing = _listing(city="Bielsko-", voivodeship="slaskie")
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [
            _candidate(
                road="Długa",
                house_number="5",
                city="Bielsko-Biała",
                lat=49.82,
                lng=19.03,
                state="województwo śląskie",
            )
        ],
        address,
    )

    assert not isinstance(result, str)


def test_settlement_name_in_street_field_is_accepted() -> None:
    listing = _listing(street="2 Pułku Lotniczego")
    address = build_address_query(listing, _registry())
    assert address is not None
    candidate = _candidate(house_number="2", address_type="place")
    candidate["address"].pop("road")
    candidate["address"]["neighbourhood"] = "Osiedle 2 Pułku Lotniczego"

    result = GeocodeResolver(_registry()).evaluate(listing, [candidate], address)

    assert not isinstance(result, str)


def test_unrelated_settlement_does_not_excuse_a_missing_road() -> None:
    listing = _listing(street="Długa")
    address = build_address_query(listing, _registry())
    assert address is not None
    candidate = _candidate(house_number=None, address_type="residential")
    candidate["address"].pop("road")
    candidate["address"]["neighbourhood"] = "Osiedle Podwawelskie"

    result = GeocodeResolver(_registry()).evaluate(listing, [candidate], address)

    assert isinstance(result, str)
    assert "road missing" in result


def test_query_variants_strip_street_prefix_and_split_dual_names() -> None:
    dual = AddressQuery(street="Powstańców/ os. Piastów", city="Kraków")
    streets = [variant["street"] for variant in _query_variants(dual)]
    assert "Powstańców" in streets
    assert "Piastów" in streets

    prefixed = AddressQuery(street="ulica Rynek 5", city="Tarnów")
    streets = [variant["street"] for variant in _query_variants(prefixed)]
    assert "Rynek" in streets


def test_locality_query_is_built_without_a_street() -> None:
    listing = _listing(street=None, city="Krzczowów", address_text="Krzczonów, 32-435")
    address = build_address_query(listing, _registry())

    assert address is not None
    assert address.street is None
    assert address.city == "Krzczowów"
    assert address.locality_aliases == ("Krzczonów",)
    assert address.postalcode == "32-435"

    cities = [variant.get("city") for variant in _query_variants(address)]
    assert "Krzczonów" in cities


def test_street_number_is_split_from_letter_flat_and_superscript() -> None:
    assert _split_street(_without_flat("Rapackiego 22/A")) == ("Rapackiego", "22")
    assert _split_street("Krakowska 19 ¹") == ("Krakowska", "19")


def test_road_fallback_may_omit_but_never_mismatch_house_number() -> None:
    listing = _listing()
    address = build_address_query(listing, _registry())
    assert address is not None
    resolver = GeocodeResolver(_registry())

    road_result = resolver.evaluate(
        listing,
        [_candidate(house_number=None, address_type="road")],
        address,
        require_house_number=False,
    )
    wrong_number = resolver.evaluate(
        listing,
        [_candidate(house_number="6", address_type="road")],
        address,
        require_house_number=False,
    )

    assert not isinstance(road_result, str)
    assert road_result[2] == "road"
    assert isinstance(wrong_number, str)
    assert "house number mismatch" in wrong_number


def test_same_road_ambiguity_uses_unique_source_coordinates() -> None:
    listing = _listing(street="Partyzantów", extra={"source": {"lat": 50.0615, "lng": 19.9367}})
    address = build_address_query(listing, _registry())
    assert address is not None
    payload = [
        _candidate(
            road="Partyzantów",
            house_number=None,
            lat=50.0614,
            lng=19.9366,
            place_id=10,
            address_type="residential",
        ),
        _candidate(
            road="Partyzantów",
            house_number=None,
            lat=50.0712,
            lng=19.9501,
            place_id=11,
            address_type="residential",
        ),
    ]

    result = GeocodeResolver(_registry()).evaluate(listing, payload, address)

    assert not isinstance(result, str)
    assert result[0] == 50.0614
    assert result[1] == 19.9366
    assert result[3]["place_id"] == 10


def test_same_road_ambiguity_resolves_to_first_hint() -> None:
    listing = _listing(street="Partyzantów")
    address = build_address_query(listing, _registry())
    assert address is not None
    payload = [
        _candidate(
            road="Partyzantów",
            house_number=None,
            lat=50.0614,
            lng=19.9366,
            place_id=10,
            address_type="residential",
        ),
        _candidate(
            road="Partyzantów",
            house_number=None,
            lat=50.0712,
            lng=19.9501,
            place_id=11,
            address_type="residential",
        ),
    ]

    result = GeocodeResolver(_registry(), source_lat=50.2, source_lng=19.9).evaluate(
        listing,
        payload,
        address,
    )

    # Two segments of the same street are not ambiguous: any point is on the
    # requested road, so the first (relevance-ranked) one is used.
    assert not isinstance(result, str)
    assert result[3]["place_id"] == 10


def test_region_bbox_rejects_candidate_outside_listing_region() -> None:
    listing = _listing()
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [
            _candidate(
                road="Długa",
                city="Warszawa",
                lat=52.2297,
                lng=21.0122,
                state="województwo mazowieckie",
            ),
        ],
        address,
        require_house_number=True,
    )

    assert isinstance(result, str)
    assert "outside" in result


def test_region_bbox_is_sent_as_a_bounded_viewbox() -> None:
    regions = _registry()
    listing = _listing()
    address = build_address_query(listing, regions)
    assert address is not None
    resolver = GeocodeResolver(regions)

    params = _query_variants(address, resolver.bbox_for(listing, address))[0]

    assert params["bounded"] == 1
    assert params["viewbox"] == "19.08,49.17,21.42,50.61"


def test_same_point_results_are_not_ambiguous() -> None:
    listing = _listing()
    address = build_address_query(listing, _registry())
    assert address is not None

    result = GeocodeResolver(_registry()).evaluate(
        listing,
        [_candidate(place_id=1), _candidate(place_id=2)],
        address,
        require_house_number=True,
    )

    assert not isinstance(result, str)
    assert result[0] == 50.0614
    assert result[1] == 19.9366
