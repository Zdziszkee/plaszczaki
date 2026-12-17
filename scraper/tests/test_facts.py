from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

import pytest

from plaszczaki_scraper.facts import (
    FACTS_VERSION,
    PriceModel,
    extract_facts_row,
    load_facts_config,
)
from plaszczaki_scraper.geodata import GeoContext

CONFIG = load_facts_config()

FACT_KEYS = {"version", "geo", "metrics", "features", "priceEvidence"}
GEO_KEYS = {
    "rail_station",
    "rail_station_name",
    "tram_stop",
    "tram_stop_name",
    "lake",
    "river",
    "forest",
}
FEATURE_KEYS = {
    "insulation",
    "new_windows",
    "charm",
    "building_plot",
    "utilities",
    "mountains",
    "tourist_area",
}


def _row(**overrides: Any) -> sqlite3.Row:
    values: dict[str, Any] = {
        "id": 1,
        "source_id": "test",
        "external_id": "1",
        "offer_type": "sale",
        "property_type": "flat",
        "market": "secondary",
        "price_kind": "asking",
        "price_pln": 800_000,
        "rent_pln": None,
        "price_per_m2_pln": 20_000,
        "area_m2": 40,
        "land_area_m2": None,
        "rooms": 2,
        "build_year": 1925,
        "condition": "good",
        "building_type": "tenement",
        "building_material": "brick",
        "heating": "district",
        "windows_type": "plastic",
        "ceiling_height_m": 3.2,
        "parking": None,
        "elevator": 0,
        "balcony": 1,
        "terrace": 0,
        "garden": 0,
        "internet": 0,
        "air_conditioning": 0,
        "fenced": 0,
        "city": "Kraków",
        "district": "Stare Miasto",
        "county": "krakowski",
        "commune": "Kraków",
        "voivodeship": "małopolskie",
        "lat": 50.061,
        "lng": 19.936,
        "title": "Klimatyczna kamienica",
        "description": (
            "Ocieplony budynek, nowe okna, przedwojenna kamienica z wysokimi sufitami."
        ),
        "published_at": None,
        "first_seen_at": 1,
        "auction_round": None,
        "estimate_pln": None,
        "canonical_key": "test:1",
        "extra": "{}",
    }
    values.update(overrides)
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(f"CREATE TABLE row ({', '.join(values)})")
    placeholders = ",".join("?" for _ in values)
    connection.execute(f"INSERT INTO row VALUES ({placeholders})", tuple(values.values()))
    result = connection.execute("SELECT * FROM row").fetchone()
    connection.close()
    assert result is not None
    return result


def _rcn_row(**overrides: Any) -> sqlite3.Row:
    values: dict[str, Any] = {
        "key": "rcn:1",
        "kind": "flat",
        "lat": 50.061,
        "lng": 19.936,
        "area": 40,
        "ppm": 20_000,
        "market": "secondary",
        "rooms": 2,
        "document_date": date.today().isoformat(),
    }
    values.update(overrides)
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(f"CREATE TABLE row ({', '.join(values)})")
    placeholders = ",".join("?" for _ in values)
    connection.execute(f"INSERT INTO row VALUES ({placeholders})", tuple(values.values()))
    result = connection.execute("SELECT * FROM row").fetchone()
    connection.close()
    assert result is not None
    return result


def _extract(
    row: sqlite3.Row,
    *,
    rows: list[sqlite3.Row] | None = None,
    geo: GeoContext | None = None,
) -> dict[str, Any]:
    return extract_facts_row(
        row,
        CONFIG,
        geo or GeoContext(),
        PriceModel(rows or [row]),
    )


def test_payload_has_neutral_fact_shape() -> None:
    payload = _extract(
        _row(
            title="Mieszkanie",
            description="",
            windows_type=None,
            ceiling_height_m=None,
        )
    )

    assert payload["version"] == FACTS_VERSION
    assert set(payload) == FACT_KEYS
    assert "score" not in payload
    assert "profiles" not in payload
    assert set(payload["geo"]) == GEO_KEYS
    assert payload["geo"] == dict.fromkeys(GEO_KEYS)
    assert set(payload["features"]) == FEATURE_KEYS
    assert all(value is None for value in payload["features"].values())
    assert json.loads(json.dumps(payload)) == payload
    assert "topEligible" not in (payload["priceEvidence"] or {})


def test_flat_extracts_objective_text_facts_and_metrics() -> None:
    payload = _extract(_row())

    assert payload["metrics"] == {"ceiling_height_m": 3.2, "large_windows": None}
    assert payload["features"]["insulation"] is True
    assert payload["features"]["new_windows"] is True
    assert payload["features"]["charm"] is True
    assert payload["features"]["building_plot"] is None
    assert payload["features"]["utilities"] is None


def test_canonical_ceiling_height_takes_precedence_over_description() -> None:
    payload = _extract(
        _row(
            ceiling_height_m=3.2,
            title="Mieszkanie",
            description="wysokosc sufitow 2,5 m",
        )
    )

    assert payload["metrics"]["ceiling_height_m"] == 3.2


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("wysokosc sufitow 3,2 m", 3.2),
        ("sufity o wysokosci 3.1 m", 3.1),
        ("wysokie sufity (3,4 m)", 3.4),
        ("wysokość sufitów wynosi 3,25 m", 3.25),
    ],
)
def test_explicit_ceiling_dimensions_are_parsed(description: str, expected: float) -> None:
    payload = _extract(
        _row(
            ceiling_height_m=None,
            title="Mieszkanie",
            description=description,
        )
    )

    assert payload["metrics"]["ceiling_height_m"] == expected


def test_generic_high_ceiling_text_does_not_invent_height_or_charm() -> None:
    payload = _extract(
        _row(
            ceiling_height_m=None,
            title="Mieszkanie",
            description="Wysokie sufity w salonie.",
        )
    )

    assert payload["metrics"]["ceiling_height_m"] is None
    assert payload["features"]["charm"] is None


@pytest.mark.parametrize(
    ("description", "metric"),
    [
        ("bardzo duze okna", True),
        ("okna od podlogi", True),
        ("portfenetrowe", True),
        ("panoramiczne okna", True),
        ("wysokie okna", True),
        ("duze okna", True),
        ("standardowe okna", False),
        ("niewielkie okna", False),
        ("nowe okna", None),
    ],
)
def test_large_windows_require_explicit_text_evidence(
    description: str, metric: bool | None
) -> None:
    payload = _extract(_row(title="Mieszkanie", description=description))

    assert payload["metrics"]["large_windows"] is metric


def test_old_charming_house_has_character_mountain_and_tourist_facts() -> None:
    payload = _extract(
        _row(
            property_type="house",
            price_pln=900_000,
            price_per_m2_pln=9000,
            area_m2=100,
            build_year=1920,
            building_type="house",
            building_material="wood",
            title="Przedwojenny dom",
            description="Zabytkowy drewniany dom z klimatem do odnowienia.",
            city="Zakopane",
            district="Zakopane",
            lat=49.299,
            lng=19.95,
        )
    )

    assert payload["features"]["charm"] is True
    assert payload["features"]["mountains"] is True
    assert payload["features"]["tourist_area"] is True
    assert payload["features"]["building_plot"] is None
    assert payload["features"]["utilities"] is None


def test_modern_house_without_character_keeps_neutral_null_charm() -> None:
    payload = _extract(
        _row(
            property_type="house",
            price_pln=900_000,
            price_per_m2_pln=9000,
            area_m2=100,
            build_year=2015,
            building_type="house",
            building_material="other",
            title="Nowoczesny dom",
            description="Nowoczesny dom z garażem.",
            city="Zakopane",
            district="Zakopane",
            lat=49.299,
            lng=19.95,
        )
    )

    assert payload["features"]["charm"] is None
    assert payload["features"]["mountains"] is True
    assert payload["features"]["tourist_area"] is True


def test_flat_geo_facts_use_raw_nearest_distances_and_names() -> None:
    row = _row(build_year=2021, title="Nowe mieszkanie", description="Mieszkanie w centrum.")
    geo = GeoContext(
        pois=[
            {"lat": 50.061, "lng": 19.936, "cat": "grocery"},
            {"lat": 50.0611, "lng": 19.9361, "cat": "transit"},
            {"lat": 50.0612, "lng": 19.9362, "cat": "tram_stop", "name": "Dworzec Główny"},
        ],
        stations=[
            {
                "name": "Kraków Główny",
                "lat": 50.062,
                "lng": 19.937,
                "destinations": {"warszawa": 20},
                "weekly_trips": 40,
            }
        ],
    )
    geo.poi_index.add(0, 50.061, 19.936, 50.061, 19.936)
    geo.poi_index.add(1, 50.0611, 19.9361, 50.0611, 19.9361)
    geo.poi_index.add(2, 50.0612, 19.9362, 50.0612, 19.9362)
    geo.station_index.add(0, 50.062, 19.937, 50.062, 19.937)
    payload = _extract(row, geo=geo)

    assert payload["geo"]["rail_station"] == pytest.approx(0.13, abs=0.01)
    assert payload["geo"]["rail_station_name"] == "Kraków Główny"
    assert payload["geo"]["tram_stop"] == pytest.approx(0.02, abs=0.01)
    assert payload["geo"]["tram_stop_name"] == "Dworzec Główny"


def test_missing_geodata_leaves_geo_facts_unknown() -> None:
    payload = _extract(
        _row(property_type="house", area_m2=100, title="Dom", description="Dom z ogrodem.")
    )

    assert payload["geo"] == dict.fromkeys(GEO_KEYS)


def test_nature_geo_facts_are_raw_distances() -> None:
    row = _row(
        property_type="house",
        area_m2=100,
        title="Dom",
        description="Dom w okolicy.",
        city="Zakopane",
        district="Zakopane",
        lat=49.299,
        lng=19.95,
    )
    ring = [[19.95, 49.299], [19.951, 49.299], [19.951, 49.3], [19.95, 49.3]]
    geo = GeoContext(forest=[ring], lake=[ring], river=[ring], water=[ring])
    geo.forest_index.add(0, 49.299, 19.95, 49.3, 19.951)
    geo.lake_index.add(0, 49.299, 19.95, 49.3, 19.951)
    geo.river_index.add(0, 49.299, 19.95, 49.3, 19.951)
    geo.water_index.add(0, 49.299, 19.95, 49.3, 19.951)
    payload = _extract(row, geo=geo)

    assert payload["geo"]["forest"] == 0.0
    assert payload["geo"]["lake"] == 0.0
    assert payload["geo"]["river"] == 0.0
    assert payload["features"]["mountains"] is True
    assert payload["features"]["tourist_area"] is True


def test_building_plot_extracts_building_rights_and_utilities() -> None:
    row = _row(
        property_type="plot",
        price_pln=250_000,
        price_per_m2_pln=250,
        area_m2=None,
        land_area_m2=1000,
        build_year=None,
        building_type=None,
        building_material=None,
        heating=None,
        windows_type=None,
        ceiling_height_m=None,
        fenced=1,
        title="Działka budowlana MPZP",
        description="Działka budowlana z MPZP, media przy działce.",
    )
    geo = GeoContext(
        stations=[
            {
                "name": "Kraków Główny",
                "lat": 50.067,
                "lng": 19.947,
                "destinations": {"warszawa": 40},
                "weekly_trips": 80,
            }
        ]
    )
    geo.station_index.add(0, 50.067, 19.947, 50.067, 19.947)
    payload = _extract(row, geo=geo)

    assert payload["features"]["building_plot"] is True
    assert payload["features"]["utilities"] is True
    assert payload["geo"]["rail_station_name"] == "Kraków Główny"


def test_plot_without_confirmed_building_rights_keeps_null_fact() -> None:
    unknown = _extract(
        _row(
            property_type="plot",
            area_m2=None,
            land_area_m2=1500,
            title="Działka w Tatrach",
            description="Działka w górach, blisko lasu i jeziora.",
            lat=49.299,
            lng=19.95,
            city="Zakopane",
        )
    )
    negative = _extract(
        _row(
            property_type="plot",
            area_m2=None,
            land_area_m2=1500,
            title="Działka rolna",
            description="Działka rolna przy lesie.",
        )
    )

    assert unknown["features"]["building_plot"] is None
    assert unknown["features"]["utilities"] is False
    assert unknown["features"]["mountains"] is True
    assert negative["features"]["building_plot"] is False


def test_siedlisko_plot_counts_as_building_plot() -> None:
    payload = _extract(
        _row(
            property_type="plot",
            area_m2=None,
            land_area_m2=1500,
            title="Działka siedliskowa",
            description="Siedlisko z domem, stodołą i media.",
        )
    )

    assert payload["features"]["building_plot"] is True


def test_extracted_facts_extra_can_confirm_objective_features() -> None:
    payload = _extract(
        _row(
            property_type="house",
            area_m2=100,
            title="Dom",
            description="Dom z ogrodem.",
            extra=json.dumps(
                {
                    "extracted_facts": {
                        "insulation": True,
                        "new_windows": True,
                        "charm": False,
                        "building_plot": False,
                    }
                }
            ),
        )
    )

    assert payload["features"]["insulation"] is True
    assert payload["features"]["new_windows"] is True
    assert payload["features"]["charm"] is False


def test_comparable_sales_produce_price_evidence_without_scores() -> None:
    comps = [
        _row(
            id=index + 2,
            external_id=str(index + 2),
            price_pln=800_000,
            price_per_m2_pln=20_000,
            canonical_key=f"comp:{index}",
        )
        for index in range(8)
    ]
    cheap = _row(
        id=100,
        external_id="cheap",
        price_pln=400_000,
        price_per_m2_pln=10_000,
        canonical_key="price-cheap",
    )
    expensive = _row(
        id=101,
        external_id="expensive",
        price_pln=1_200_000,
        price_per_m2_pln=30_000,
        canonical_key="price-expensive",
    )
    prices = PriceModel([cheap, expensive, *comps])
    cheap_payload = extract_facts_row(cheap, CONFIG, GeoContext(), prices)
    expensive_payload = extract_facts_row(expensive, CONFIG, GeoContext(), prices)

    assert cheap_payload["priceEvidence"]["listing"] is not None
    assert cheap_payload["priceEvidence"]["effectiveDiscount"] > 0
    assert cheap_payload["priceEvidence"]["overpriced"] is False
    assert "topEligible" not in cheap_payload["priceEvidence"]
    assert "score" not in cheap_payload["priceEvidence"]
    assert expensive_payload["priceEvidence"]["overpriced"] is True


def test_comparables_prefer_nearest_similar_offers_over_cheapest() -> None:
    target = _row(
        price_pln=600_000,
        price_per_m2_pln=15_000,
        canonical_key="target",
    )
    cheap_far = [
        _row(
            id=index + 2,
            external_id=str(index + 2),
            price_pln=400_000,
            price_per_m2_pln=10_000,
            lat=50.08,
            lng=19.936,
            canonical_key=f"far:{index}",
        )
        for index in range(35)
    ]
    expensive_near = [
        _row(
            id=index + 40,
            external_id=str(index + 40),
            price_pln=840_000,
            price_per_m2_pln=21_000,
            lat=50.062,
            lng=19.936,
            canonical_key=f"near:{index}",
        )
        for index in range(10)
    ]
    prices = PriceModel([target, *cheap_far, *expensive_near])

    comparable, count = prices.comparable(target, CONFIG["comps"])
    assert count == 30
    assert comparable == 21_000


def test_rcn_transactions_are_used_for_price_evidence() -> None:
    target = _row(price_pln=600_000, price_per_m2_pln=15_000, canonical_key="target")
    listings = [
        _row(
            id=index + 2,
            external_id=str(index + 2),
            price_pln=800_000,
            price_per_m2_pln=20_000,
            canonical_key=f"listing:{index}",
        )
        for index in range(8)
    ]
    prices = PriceModel([target, *listings])
    prices.load_rcn(_rcn_row(key=f"rcn:{index}", ppm=20_000) for index in range(8))

    evidence = prices.evidence(target, CONFIG["comps"], CONFIG["rcn"], CONFIG["value"])
    assert evidence.rcn is not None
    assert evidence.rcn.count == 8
    assert evidence.benchmark_source == "rcn"
    assert evidence.effective_discount == 0.25
    assert "topEligible" not in evidence.as_json()

    payload = extract_facts_row(target, CONFIG, GeoContext(), prices)
    assert payload["priceEvidence"] == evidence.as_json()


def test_rcn_comparables_match_market_and_room_count() -> None:
    target = _row(market="secondary", rooms=2, canonical_key="target")
    prices = PriceModel([target])
    rows = [
        *(_rcn_row(key=f"primary:{index}", market="primary", ppm=5_000) for index in range(5)),
        *(_rcn_row(key=f"rooms:{index}", rooms=4, ppm=7_000) for index in range(5)),
        *(_rcn_row(key=f"match:{index}", ppm=20_000) for index in range(5)),
    ]
    prices.load_rcn(rows)

    evidence = prices.evidence(target, CONFIG["comps"], CONFIG["rcn"], CONFIG["value"])
    assert evidence.rcn is not None
    assert evidence.rcn.count == 5
    assert evidence.rcn.median == 20_000


def test_effective_discount_uses_the_smaller_verified_advantage() -> None:
    target = _row(price_pln=600_000, price_per_m2_pln=15_000, canonical_key="target")
    listings = [
        _row(
            id=index + 2,
            external_id=str(index + 2),
            price_pln=1_000_000,
            price_per_m2_pln=25_000,
            canonical_key=f"listing:{index}",
        )
        for index in range(5)
    ]
    prices = PriceModel([target, *listings])
    prices.load_rcn(_rcn_row(key=f"rcn:{index}", ppm=20_000) for index in range(5))

    evidence = prices.evidence(target, CONFIG["comps"], CONFIG["rcn"], CONFIG["value"])
    assert evidence.listing is not None and evidence.listing.median == 25_000
    assert evidence.rcn is not None and evidence.rcn.median == 20_000
    assert evidence.effective_discount == 0.25


def test_rcn_plot_and_house_kinds_use_property_specific_matching() -> None:
    plot = _row(
        property_type="plot",
        area_m2=None,
        land_area_m2=1000,
        price_pln=200_000,
        price_per_m2_pln=200,
        canonical_key="plot",
    )
    prices = PriceModel([plot])
    prices.load_rcn(
        _rcn_row(key=f"plot:{index}", kind="plot", area=1800, ppm=300) for index in range(5)
    )
    plot_evidence = prices.evidence(plot, CONFIG["comps"], CONFIG["rcn"], CONFIG["value"])
    assert plot_evidence.rcn is not None
    assert plot_evidence.rcn.count == 5
    assert plot_evidence.rcn.median == 300

    house = _row(
        property_type="house",
        area_m2=100,
        price_pln=800_000,
        price_per_m2_pln=8_000,
        canonical_key="house",
    )
    prices.load_rcn(
        _rcn_row(key=f"house:{index}", kind="building", area=100, ppm=10_000) for index in range(5)
    )
    house_evidence = prices.evidence(house, CONFIG["comps"], CONFIG["rcn"], CONFIG["value"])
    assert house_evidence.rcn is not None
    assert house_evidence.rcn.count == 5
    assert house_evidence.rcn.median == 10_000


def test_baseline_excludes_the_target_listing() -> None:
    target = _row(price_pln=4_000_000, price_per_m2_pln=100_000, canonical_key="target")
    comps = [
        _row(
            id=index + 2,
            external_id=str(index + 2),
            price_pln=800_000,
            price_per_m2_pln=20_000,
            canonical_key=f"comp:{index}",
        )
        for index in range(20)
    ]
    prices = PriceModel([target, *comps])
    baseline = prices.baseline(target)

    assert baseline is not None
    assert baseline.count == 20
    assert baseline.median == 20_000


def test_unsupported_property_has_empty_facts_and_no_price_evidence() -> None:
    payload = _extract(_row(property_type="commercial"))

    assert payload["priceEvidence"] is None
    assert payload["geo"] == dict.fromkeys(GEO_KEYS)
    assert all(value is None for value in payload["features"].values())
