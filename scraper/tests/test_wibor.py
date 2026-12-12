from __future__ import annotations

import json
import os
from pathlib import Path

from plaszczaki_scraper.wibor import parse_wibor_delayed, write_wibor_history

# Trimmed copy of the GPW delayed-data table shape (WIBID tenors first,
# WIBOR tenors second; the WIBOR 3M column is the second "3M").
HTML = """
<table>
  <tr><th colspan="9">WIBID</th><th colspan="8">WIBOR</th></tr>
  <tr>
    <th>Data/Termin</th><th>ON</th><th>TN</th><th>2W</th><th>1M</th><th>3M</th><th>6M</th><th>1Y</th><th>SW</th>
    <th>ON</th><th>TN</th><th>2W</th><th>1M</th><th>3M</th><th>6M</th><th>1Y</th><th>SW</th>
  </tr>
  <tr>
    <td>2026-12-10</td><td>-</td><td>-</td><td>-</td><td>3,63</td><td>3,67</td><td>3,73</td><td>-</td><td>-</td>
    <td>-</td><td>-</td><td>-</td><td>3,83</td><td>3,87</td><td>3,93</td><td>3,97</td><td>-</td>
  </tr>
  <tr>
    <td>2026-12-09</td><td>-</td><td>-</td><td>-</td><td>3,60</td><td>3,65</td><td>3,73</td><td>-</td><td>-</td>
    <td>-</td><td>-</td><td>-</td><td>3,80</td><td>-</td><td>3,93</td><td>3,99</td><td>-</td>
  </tr>
  <tr>
    <td>2026-01-02</td><td>3,55</td><td>-</td><td>-</td><td>3,84</td><td>3,77</td><td>3,65</td><td>-</td><td>3,75</td>
    <td>3,85</td><td>-</td><td>-</td><td>4,04</td><td>3,97</td><td>3,85</td><td>3,76</td><td>3,95</td>
  </tr>
</table>
"""


def test_parse_wibor_delayed_picks_wibor_3m_column() -> None:
    points = parse_wibor_delayed(HTML)
    # Sorted ascending; the row without a WIBOR 3M value is skipped, and the
    # WIBID 3M values (3,67 / 3,77) are not confused with WIBOR 3M.
    assert points == [("2026-01-02", 3.97), ("2026-12-10", 3.87)]


def test_parse_wibor_delayed_empty_html() -> None:
    assert parse_wibor_delayed("") == []
    assert parse_wibor_delayed("<p>no table</p>") == []


def test_write_wibor_history_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PLASZCZAKI_CACHE_DIR", str(tmp_path))
    path = write_wibor_history([("2026-01-02", 3.97), ("2026-12-10", 3.87)])
    assert path == tmp_path / "wibor-history.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["source"] == "https://gpwbenchmark.pl/dane-opoznione"
    assert payload["points"] == [
        {"period": "2026-01-02", "value": 3.97},
        {"period": "2026-12-10", "value": 3.87},
    ]
    assert payload["updatedAt"]
    assert not (tmp_path / "wibor-history.json.tmp").exists()
    assert os.environ["PLASZCZAKI_CACHE_DIR"] == str(tmp_path)
