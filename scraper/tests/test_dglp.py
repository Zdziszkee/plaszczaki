"""DGLP art. 40a wykaz parser tests. No network or PDF files are used."""

from __future__ import annotations

from types import SimpleNamespace

from plaszczaki_scraper.adapters.dglp import (
    DglpAdapter,
    _address_parts,
    _layout_offset,
    _postal_region,
    _property_type,
)
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

LABEL = (
    "wykaz nieruchomości - art. 40a ustawy o lasach, RDLP Katowice, Nadleśnictwo Kobiór "
    "- opublikowano w dniu 24 listopada 2026 r."
)

FOUR_COLUMN_HEADER: list[str | None] = [
    "Nadleśnictwo\nObręb leśny\nOddział\ni pododdział",
    "Nazwa obrębu\newidencyjnego\nGmina\nAdres nieruchomości",
    "Numer ewidencyjny\ndziałki\nNumer KW\nPow. działki (m2)",
    "Rodzaj zabudowy i sposób\nzagospodarowania",
]
FIVE_COLUMN_HEADER: list[str | None] = ["Lp.", *FOUR_COLUMN_HEADER]

KOBIOR_ROW: list[str | None] = [
    "Kobiór\nKobiór\n458 h",
    "Woszczyce\nOrzesze\n43-188 Orzesze-Woszczyce\nul. Centralna 98a",
    "158/2\nKA1M/00066912/0\n1340",
    "Budynek mieszkalny.\nPustostan.",
]
OPOLE_ROW: list[str | None] = [
    "Kluczbork\nLasowice Wielkie\n49 c",
    "Jasienie\nLasowice Wielkie\nul. Opolska 32/4\n46-282 Jasienie",
    "49/2\nOP1U/00071229/9\n2508",
    "Lokal mieszkalny w budynku czterorodzinnym. Pustostan.",
]


def _adapter() -> DglpAdapter:
    return DglpAdapter(
        source_id="dglp",
        regions=RegionRegistry(load_regions_config()),
    )


def _document(rows: list[list[str | None]]) -> SimpleNamespace:
    return SimpleNamespace(pages=[SimpleNamespace(tables=[rows])], text="")


def test_layout_offset_handles_both_published_table_shapes() -> None:
    assert _layout_offset([FOUR_COLUMN_HEADER, KOBIOR_ROW]) == 0
    assert _layout_offset([FIVE_COLUMN_HEADER, ["1", *KOBIOR_ROW]]) == 1
    assert _layout_offset([["something", "else"]]) is None


def test_postal_region_uses_the_border_safe_ranges() -> None:
    assert _postal_region("34-106") == "malopolskie"  # Mucharz
    assert _postal_region("34-332") == "slaskie"  # Koszarawa
    assert _postal_region("43-188") == "slaskie"
    assert _postal_region("46-282") == "opolskie"
    assert _postal_region("35-001") == "podkarpackie"
    assert _postal_region(None) is None


def test_address_parts_split_postal_city_and_street() -> None:
    postal, city, street, _ = _address_parts(
        ["43-188 Orzesze-Woszczyce", "ul. Centralna 98a"],
    )
    assert postal == "43-188"
    assert city == "Orzesze-Woszczyce"
    assert street == "ul. Centralna 98a"


def test_four_column_kobior_row_becomes_a_house_listing() -> None:
    adapter = _adapter()
    listings, candidates = adapter._listings(
        "https://www.gov.pl/attachment/kobior",
        LABEL,
        "Katowice",
        _document([FOUR_COLUMN_HEADER, KOBIOR_ROW]),
    )

    assert candidates == 1
    assert len(listings) == 1
    listing = listings[0]
    assert listing.voivodeship == "slaskie"
    assert listing.property_type == "house"
    assert listing.city == "Orzesze-Woszczyce"
    assert listing.street == "Centralna"
    assert listing.land_area_m2 == 1340
    assert listing.address_text == "ul. Centralna 98a, Orzesze-Woszczyce"
    assert listing.published_at is not None
    assert listing.price_pln is None
    assert listing.price_kind == "call"


def test_five_column_opole_row_is_skipped_as_out_of_scope() -> None:
    adapter = _adapter()
    listings, candidates = adapter._listings(
        "https://www.gov.pl/attachment/opole",
        LABEL,
        "Katowice",
        _document([FIVE_COLUMN_HEADER, ["1", *OPOLE_ROW]]),
    )

    assert candidates == 1
    assert listings == []
    assert adapter.stats["skipped_region"] == 1


def test_property_type_prefers_flat_over_the_building_phrase() -> None:
    assert _property_type("Lokal mieszkalny w budynku czterorodzinnym", "") == "flat"
    assert _property_type("Budynek mieszkalny, jednorodzinny", "") == "house"
    assert _property_type("Nieruchomość gruntowa - działka leśna", "") == "plot"
