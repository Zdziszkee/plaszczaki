from __future__ import annotations

from typing import Any

import pytest

from plaszczaki_scraper.geocode import GeocodeResolver, _query_variants, build_address_query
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


def test_same_road_ambiguity_without_close_unique_hint_is_rejected() -> None:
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

    assert isinstance(result, str)
    assert "ambiguous" in result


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
