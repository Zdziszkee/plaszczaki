"""Syndyk Sprzeda adapter tests. The Wix pages are reduced to their visible text."""

from __future__ import annotations

from lxml import html as lxml_html

from plaszczaki_scraper.adapters.syndyksprzeda import (
    SyndyksprzedaAdapter,
    _active_links,
)
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

INDEX_HTML = """
<html><head><title>Nieruchomości | syndyksprzeda</title></head><body>
<nav><a href="/">GŁÓWNA</a><a href="/kontakt">KONTAKT</a></nav>
<main>
  <p>DOMY I MIESZKANIA</p>
  <a href="/mieszkanie-nowy-sacz">Mieszkanie Nowy Sącz</a>
  <a href="/bytom">Bytom</a>
  <p>DZIAŁKI I NIERUCHOMOŚCI INWESTYCYJNE</p>
  <a href="/gorka-narodowa">Kraków - Górka Narodowa</a>
  <p>ARCHIWUM</p>
  <a href="/stary-dom">Dom w Górkach - SPRZEDANY</a>
  <p>WKRÓTCE W OFERCIE:</p>
  <a href="/nowy-dom">Nowy dom</a>
</main></body></html>
"""

NOWY_SACZ_HTML = """
<html><head><meta property="og:title" content="Mieszkanie Nowy Sącz | syndyksprzeda"></head><body>
<main>
  LOKAL MIESZKALNY W NOWYM SĄCZU. Syndyk ogłasza przetarg pisemny na sprzedaż
  nieruchomości położonego w Nowym Sączu przy ulicy Małeckiego 3.
  Cena wywoławcza w przetargu wynosi 118.000,00 zł. Powierzchnia użytkowa lokalu
  wynosi 36,18 m2. Oferty do 30 czerwca 2026 r.
</main></body></html>
"""

BYTOM_HTML = """
<html><head><meta property="og:title" content="Bytom | syndyksprzeda"></head><body>
<main>
  ATRAKCYJNA DZIAŁKA BUDOWLANA W BYTOMIU. Syndyk ogłasza przetarg pisemny na
  sprzedaż niezabudowanej działki o powierzchni 2366 m2 położonej w Bytomiu
  przy ul. Świętochłowickiej 8. Cena wywoławcza wynosi 320.000,00 zł netto.
</main></body></html>
"""

OUT_OF_SCOPE_HTML = """
<html><head><meta property="og:title" content="Tarnawa Górna | syndyksprzeda"></head><body>
<main>
  NIERUCHOMOŚCI W TARNAWIE GÓRNEJ. Syndyk ogłasza przetarg na sprzedaż
  nieruchomości położonej w Tarnawie Górnej gmina Zagórz, powiat bieszczadzki.
  Cena wywoławcza wynosi 29.000,00 zł.
</main></body></html>
"""


def _adapter() -> SyndyksprzedaAdapter:
    return SyndyksprzedaAdapter(
        source_id="syndyksprzeda",
        regions=RegionRegistry(load_regions_config()),
    )


def test_active_links_exclude_the_archive_and_upcoming_sections() -> None:
    links = _active_links(lxml_html.fromstring(INDEX_HTML))

    assert [url for url, _ in links] == [
        "https://www.syndyksprzeda.com/mieszkanie-nowy-sacz",
        "https://www.syndyksprzeda.com/bytom",
        "https://www.syndyksprzeda.com/gorka-narodowa",
    ]


def test_locative_city_is_resolved_and_price_area_extracted() -> None:
    listing = _adapter()._listing(
        "https://www.syndyksprzeda.com/mieszkanie-nowy-sacz",
        NOWY_SACZ_HTML,
        "Mieszkanie Nowy Sącz",
    )

    assert listing is not None
    assert listing.city == "Nowy Sącz"
    assert listing.voivodeship == "malopolskie"
    assert listing.property_type == "flat"
    assert listing.offer_type == "auction"
    assert listing.price_kind == "starting"
    assert listing.price_pln == 118_000
    assert listing.area_m2 == 36.18
    assert listing.address_text == "Małeckiego 3, Nowy Sącz"
    assert listing.external_id == "mieszkanie-nowy-sacz"


def test_plot_area_moves_to_land_area() -> None:
    listing = _adapter()._listing(
        "https://www.syndyksprzeda.com/bytom",
        BYTOM_HTML,
        "Bytom",
    )

    assert listing is not None
    assert listing.city == "Bytom"
    assert listing.voivodeship == "slaskie"
    assert listing.property_type == "plot"
    assert listing.area_m2 is None
    assert listing.land_area_m2 == 2366


def test_out_of_scope_property_is_skipped() -> None:
    assert (
        _adapter()._listing(
            "https://www.syndyksprzeda.com/tarnawa",
            OUT_OF_SCOPE_HTML,
            "Tarnawa Górna",
        )
        is None
    )
