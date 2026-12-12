from __future__ import annotations

import json
from pathlib import Path

from plaszczaki_scraper.nbp_rates import parse_nbp_rates, write_nbp_rates

# Trimmed copy of the NBP archive table shape: year separator rows mixed with
# dated rows, comma decimals, "*" for rates that did not exist yet.
HTML = """
<table>
  <tr><th>Obowiązuje od dnia</th><th>Stopa referencyjna</th><th>Stopa lombardowa</th></tr>
  <tr><td>1998</td></tr>
  <tr><td>1998-02-26</td><td>24,00</td><td>27,00</td></tr>
  <tr><td>2025-05-07</td><td>5,25</td><td>5,75</td></tr>
  <tr><td>2026-03-05</td><td>3,75</td><td>4,25</td></tr>
  <tr><td>2026-04-01</td><td>*</td><td>4,25</td></tr>
</table>
"""


def test_parse_nbp_rates_skips_year_rows_and_missing_values() -> None:
    assert parse_nbp_rates(HTML) == [
        ("1998-02-26", 24.0),
        ("2025-05-07", 5.25),
        ("2026-03-05", 3.75),
    ]


def test_parse_nbp_rates_empty() -> None:
    assert parse_nbp_rates("") == []
    assert parse_nbp_rates("<p>brak tabeli</p>") == []


def test_write_nbp_rates_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PLASZCZAKI_CACHE_DIR", str(tmp_path))
    path = write_nbp_rates([("1998-02-26", 24.0), ("2026-03-05", 3.75)])
    assert path == tmp_path / "nbp-rates.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["source"] == "https://nbp.pl/podstawowe-stopy-procentowe-archiwum/"
    assert payload["points"] == [
        {"period": "1998-02-26", "value": 24.0},
        {"period": "2026-03-05", "value": 3.75},
    ]
    assert payload["updatedAt"]
