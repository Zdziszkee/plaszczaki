from __future__ import annotations

import json
from types import SimpleNamespace

from plaszczaki_scraper.adapters.dglp import DglpAdapter
from plaszczaki_scraper.adapters.kbsbank import KbsbankAdapter
from plaszczaki_scraper.adapters.luxuryestate import LuxuryEstateAdapter
from plaszczaki_scraper.adapters.orlen import OrlenAdapter, _split_location
from plaszczaki_scraper.adapters.syndyk_org import SyndykOrgAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry


def _regions() -> RegionRegistry:
    return RegionRegistry(load_regions_config())


def test_syndyk_org_parses_card_and_detail() -> None:
    adapter = SyndykOrgAdapter(source_id="syndyk-org", regions=_regions())
    query = adapter.queries(("malopolskie", "slaskie"))[0]
    listing_html = """
    <div class="entry-content-wrap">
      <h2 class="entry-title">
        <a href="https://syndyk.org/syndyk-sprzeda-lokal-mieszkalny-krakow/">
          Syndyk sprzeda lokal mieszkalny w Krakowie
        </a>
      </h2>
      <div class="entry-summary">
        Lokal mieszkalny przy ul. Długiej 5 w Krakowie, cena 500 000 zł.
      </div>
    </div>
    """
    page = adapter.parse_search(listing_html, query)
    assert len(page.items) == 1
    item = page.items[0]
    assert item.city == "Kraków"
    assert item.price_pln == 500_000
    assert item.property_type == "flat"

    detail_html = """
    <article>
      <div class="entry-content">
        Syndyk sprzeda udział w lokalu mieszkalnym położonym w Krakowie
        przy ul. Długiej 5, o powierzchni 45 m2.
        Cena wywoławcza wynosi 480 000,00 zł.
      </div>
    </article>
    """
    detail = adapter.parse_detail(detail_html, item)
    assert detail.street == "Długiej"
    assert detail.city == "Kraków"
    assert detail.price_pln == 480_000
    assert detail.area_m2 == 45
    assert detail.price_kind == "starting"


def test_luxuryestate_reads_hydration_json() -> None:
    properties = [
        {
            "url": "/p131596912-apartment-for-sale-krakow",
            "title": "Apartament w Kraków, Województwo małopolskie",
            "type": "Apartment",
            "transaction": "sale",
            "price": {"raw": 1_250_000, "amount": "1 250 000"},
            "area": {"internal": {"amount": 68}},
            "plotData": {"latitude": 50.06, "longitude": 19.94},
            "geoInfo": {"city": "Kraków", "region": "Lesser Poland Voivodeship"},
            "rooms": 3,
        },
    ]
    payload = json.dumps({"propertiesList": properties})
    item_list = json.dumps({"@type": "ItemList", "numberOfItems": 30})
    page_html = (
        f'<script type="application/json" id="tracking-hydration">{payload}</script>'
        f'<script type="application/ld+json">{item_list}</script>'
    )
    adapter = LuxuryEstateAdapter(source_id="luxuryestate", regions=_regions())
    query = adapter.queries(("malopolskie", "slaskie"))[0]
    page = adapter.parse_search(page_html, query)
    assert len(page.items) == 1
    assert page.total_pages == 30
    item = page.items[0]
    assert item.city == "Kraków"
    assert item.voivodeship == "malopolskie"
    assert item.property_type == "flat"
    assert item.price_pln == 1_250_000
    assert item.area_m2 == 68
    assert item.lat == 50.06


def test_orlen_table_rows_and_location_split() -> None:
    adapter = OrlenAdapter(source_id="orlen", regions=_regions())
    document = SimpleNamespace(
        pages=[
            SimpleNamespace(
                tables=[
                    [
                        ["Lp.", "Lokalizacja", "Województwo/powiat"],
                        [
                            "8",
                            "Oświęcim ul. Rynek Główny 1",
                            "Małopolskie",
                            "KR1E/1",
                            "Oświęcim",
                            "W",
                            "2342",
                            "127",
                            "1 555 000,00",
                            "155 500,00",
                            "Link",
                        ],
                    ],
                ],
            ),
        ],
    )
    listings = adapter._rows(
        document, "https://www.orlen.pl/x/Nieruchomosci_zabudowane.pdf", "commercial"
    )
    assert len(listings) == 1
    listing = listings[0]
    assert listing.city == "Oświęcim"
    assert listing.street == "Rynek Główny"
    assert listing.area_m2 == 127
    assert listing.price_pln == 1_555_000
    assert listing.voivodeship == "malopolskie"
    assert _split_location("Oświęcim ul. Rynek Główny 1") == ("Oświęcim", "ul. Rynek Główny 1")


def test_kbsbank_extracts_address_and_area_from_pdf_text() -> None:
    adapter = KbsbankAdapter(source_id="kbsbank", regions=_regions())
    listing = adapter._listing(
        "https://www.kbsbank.com.pl/media/1/regulamin.pdf",
        "Regulamin sprzedaży nieruchomości położonej w Wojkowicach ul.Jana III Sobieskiego 119",
        "Nieruchomość położona w Wojkowicach ul. Jana III Sobieskiego 119, "
        "obręb 0001, gmina Wojkowice, woj. śląskie, "
        "budynek usługowy o powierzchni użytkowej 176,37 m2.",
    )
    assert listing is not None
    assert listing.city == "Wojkowice"
    assert listing.street == "Jana III Sobieskiego"
    assert listing.area_m2 == 176.37
    assert listing.voivodeship == "slaskie"


def test_dglp_extracts_address_from_the_table_row() -> None:
    adapter = DglpAdapter(source_id="dglp", regions=_regions())
    document = SimpleNamespace(
        pages=[
            SimpleNamespace(
                tables=[
                    [
                        [
                            "Nadleśnictwo\nObręb leśny\nOddział\ni pododdział",
                            "Nazwa obrębu\newidencyjnego\nGmina\nAdres nieruchomości",
                            "Numer ewidencyjny\ndziałki\nNumer KW\nPow. działki (m2)",
                            "Rodzaj zabudowy i sposób\nzagospodarowania",
                        ],
                        [
                            "Kobiór\nKobiór\n458 h",
                            "Pawłowice\nPawłowice\nul. Aleja Lipowa 9\n43-250 Pawłowice",
                            "123\nKA1M/00066912/0\n1016",
                            "Budynek mieszkalny.\nPustostan.",
                        ],
                    ]
                ]
            )
        ],
        text="",
    )
    listings, candidates = adapter._listings(
        "https://www.gov.pl/attachment/abc",
        "wykaz nieruchomości - art. 40a ustawy o lasach, RDLP Katowice, Nadleśnictwo Kobiór",
        "Katowice",
        document,
    )
    assert candidates == 1
    assert len(listings) == 1
    listing = listings[0]
    assert listing.property_type == "house"
    assert listing.city == "Pawłowice"
    assert listing.land_area_m2 == 1016
    assert listing.voivodeship == "slaskie"
    assert listing.street == "Aleja Lipowa"
