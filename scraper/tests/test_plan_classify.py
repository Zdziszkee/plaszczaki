"""Plan symbol interpretation tests: MPZP / POG categories, labels, conflicts."""

from __future__ import annotations

import pytest

from plaszczaki_scraper.plans.classify import (
    MPZP_BUILDING,
    MPZP_OPEN,
    POG_BUILDING,
    POG_OPEN,
    _symbol,
    classify_mpzp,
    classify_pog,
    conflict,
    mpzp_zone_label,
    pog_zone_label,
)

# ---------------------------------------------------------------------------
# _symbol
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("9MNW", "MNW"),
        ("217SO", "SO"),
        ("32SK", "SK"),
        ("0R", "R"),
        ("134SW", "SW"),
        ("mn", "MN"),
        ("  217so  ", "SO"),
        ("MNW.1", "MNW"),
        (None, ""),
        ("", ""),
    ],
)
def test_symbol_strips_numeric_prefixes(raw: str | None, expected: str) -> None:
    assert _symbol(raw) == expected


def test_symbol_of_pure_digits_is_not_an_empty_symbol() -> None:
    # A purely numeric symbol cannot be normalized, so the raw digits survive.
    # Classification still treats it as unknown, which is the safe default.
    assert _symbol("123") == "123"
    assert classify_mpzp("123") == "unknown"
    assert classify_pog("123") == "unknown"


# ---------------------------------------------------------------------------
# classify_mpzp / classify_pog
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("symbol", ["MN", "MNW", "9MNW", "MW", "U", "217U", "P", "B"])
def test_classify_mpzp_building(symbol: str) -> None:
    assert classify_mpzp(symbol) == "building"


@pytest.mark.parametrize("symbol", ["R", "0R", "RM", "ZL", "ZN", "KD", "KDG", "KDD"])
def test_classify_mpzp_open(symbol: str) -> None:
    assert classify_mpzp(symbol) == "open"


@pytest.mark.parametrize("symbol", ["SO", "SW", "XX", "", None])
def test_classify_mpzp_unknown(symbol: str | None) -> None:
    assert classify_mpzp(symbol) == "unknown"


@pytest.mark.parametrize("symbol", ["SW", "SJ", "SZ", "SU", "SH", "SP", "SI", "134SW"])
def test_classify_pog_building(symbol: str) -> None:
    assert classify_pog(symbol) == "building"


@pytest.mark.parametrize("symbol", ["SO", "217SO", "SR", "SN", "SC", "SK", "32SK", "SG"])
def test_classify_pog_open(symbol: str) -> None:
    assert classify_pog(symbol) == "open"


@pytest.mark.parametrize("symbol", ["MN", "MNW", "R", "XX", "", None])
def test_classify_pog_unknown(symbol: str | None) -> None:
    assert classify_pog(symbol) == "unknown"


def test_classification_sets_do_not_overlap() -> None:
    assert MPZP_BUILDING.isdisjoint(MPZP_OPEN)
    assert POG_BUILDING.isdisjoint(POG_OPEN)


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def test_pog_zone_label_normalizes_the_symbol() -> None:
    assert pog_zone_label("217SO") == "strefa otwarta"
    assert pog_zone_label("SW") == "strefa wielofunkcyjna z zabudową mieszkaniową wielorodzinną"
    assert pog_zone_label("SK") == "strefa komunikacyjna"


def test_mpzp_zone_label_normalizes_the_symbol() -> None:
    assert mpzp_zone_label("9MNW") == "zabudowa mieszkaniowa jednorodzinna wolnostojąca"
    assert mpzp_zone_label("0R") == "tereny rolnicze"
    assert mpzp_zone_label("mn") == "zabudowa mieszkaniowa jednorodzinna"


@pytest.mark.parametrize("symbol", ["XX", "", None, "123"])
def test_unknown_symbols_have_no_label(symbol: str | None) -> None:
    assert pog_zone_label(symbol) is None
    assert mpzp_zone_label(symbol) is None


# ---------------------------------------------------------------------------
# conflict
# ---------------------------------------------------------------------------


def test_mpzp_building_and_pog_open_is_a_warning() -> None:
    warning = conflict("9MNW", "217SO")

    assert warning is not None
    assert warning["type"] == "mpzp_building_pog_open"
    assert "plan ogólny" in warning["message"]
    assert "zabudowa" in warning["message"]


def test_mpzp_open_and_pog_building_is_a_warning() -> None:
    warning = conflict("0R", "134SW")

    assert warning is not None
    assert warning["type"] == "mpzp_open_pog_building"
    assert "MPZP" in warning["message"]
    assert "plan ogólny" in warning["message"]


@pytest.mark.parametrize(
    ("mpzp", "pog"),
    [
        ("MN", "SW"),  # both buildable
        ("R", "SO"),  # both open
        ("MN", "MN"),  # same-looking but different vocabularies
    ],
)
def test_agreeing_categories_do_not_conflict(mpzp: str, pog: str) -> None:
    assert conflict(mpzp, pog) is None


@pytest.mark.parametrize(
    ("mpzp", "pog"),
    [
        (None, None),
        ("XX", "SO"),
        ("MN", "XX"),
        ("XX", "YY"),
        ("", ""),
    ],
)
def test_unknown_symbols_never_conflict(mpzp: str | None, pog: str | None) -> None:
    assert conflict(mpzp, pog) is None
