from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from plaszczaki_scraper.wibor import (
    merge_wibor_points,
    parse_bankier_wibor,
    parse_wibor_delayed,
    parse_wibor_pdf,
    parse_wibor_pdf_text,
    write_wibor_history,
    yearly_pdf_urls,
)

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

# Text layer shape shared by the GPW yearly PDFs: the tenor header repeats
# WIBID and WIBOR, then one row per day (2000-2005 archives) or per month
# (2006+ archives). The last row is the document average and must be skipped.
PDF_TEXT = """
WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR
ON ON TN TN SW SW 2W 2W 1M 1M 3M 3M 6M 6M 9M 9M 1Y 1Y
2000-01-03 - - 16.16 16.65 16.21 16.95 - - 16.51 17.15 16.40 17.60 16.33 17.66 - - - -
2000-01-04 - - 16.24 16.53 16.26 16.74 - - 16.51 17.00 16.41 17.51 16.27 17.61 - - - -
2000-01-05 - - 16.20 16.50 16.30 16.70 - - 16.50 17.10 16.40 17,55 16.30 17.60 - - - -
styczeń 2020 1.12 1.42 1.19 1.49 1.34 1.54 1.38 1.58 1.43 1.63 1.51 1.71 1.59 1.79 1.60 1.80 1.64 1.84
luty 2020 1.22 1.51 1.23 1.52 1.34 1.54 1.38 1.58 1.43 1.63 1.51 1.71 1.59 1.79 1.60 1.80 1.64 1.84
marzec 2020 0.93 1.23 0.95 1.25 1.11 1.31 1.13 1.33 1.20 1.40 1.25 1.45 1.29 1.49 - - 1.33 1.53
Średnia 0.28 0.49 0.29 0.51 0.36 0.54 0.38 0.58 0.43 0.63 0.47 0.67 0.50 0.70 1.60 1.80 0.53 0.73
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


def test_parse_wibor_pdf_text_daily_monthly_and_comma_values() -> None:
    assert parse_wibor_pdf_text(PDF_TEXT) == [
        ("2000-01-03", 17.6),
        ("2000-01-04", 17.51),
        ("2000-01-05", 17.55),
        # Monthly averages are anchored to the last day of the month; 2020 is
        # a leap year, and the March row skips the missing 3M value.
        ("2020-01-31", 1.71),
        ("2020-02-29", 1.71),
        ("2020-03-31", 1.45),
    ]


def test_parse_wibor_pdf_text_defaults_to_wibor_3m_column() -> None:
    line = "2000-01-03 - - 16.16 16.65 16.21 16.95 - - 16.51 17.15 16.40 17.60 16.33 17.66 - - - -"
    assert parse_wibor_pdf_text(line) == [("2000-01-03", 17.6)]


def test_parse_wibor_pdf_text_empty() -> None:
    assert parse_wibor_pdf_text("") == []
    assert parse_wibor_pdf_text("Średnia 1.0 2.0 3.0") == []


def _tiny_pdf(lines: list[str]) -> bytes:
    """Build a one-page text PDF so the pdfplumber path is tested offline."""
    stream = (
        "BT /F1 8 Tf 12 TL 40 700 Td\n" + "\n".join(f"({line}) Tj T*" for line in lines) + "\nET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


def test_parse_wibor_pdf_reads_text_layer() -> None:
    header = [
        "WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR "
        "WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR WIBID WIBOR",
        "ON ON TN TN SW SW 2W 2W 1M 1M 3M 3M 6M 6M 9M 9M 1Y 1Y",
        "2000-01-03 - - 16.16 16.65 16.21 16.95 - - 16.51 17.15 16.40 17.60 16.33 17.66 - - - -",
        "2000-01-04 - - 16.24 16.53 16.26 16.74 - - 16.51 17.00 16.41 17.51 16.27 17.61 - - - -",
    ]
    assert parse_wibor_pdf(_tiny_pdf(header)) == [
        ("2000-01-03", 17.6),
        ("2000-01-04", 17.51),
    ]


def test_parse_wibor_pdf_handles_empty_and_invalid_documents() -> None:
    assert parse_wibor_pdf(b"") == []
    with pytest.raises(ValueError):
        parse_wibor_pdf(b"not a pdf")


def test_merge_wibor_points_html_wins_recent_overlap() -> None:
    html_points = [("2020-01-31", 1.5), ("2026-12-10", 3.87)]
    pdf_points = [("2000-01-03", 17.6), ("2020-01-31", 1.71)]
    bankier_points = [("2001-01-29", 18.92), ("2020-01-31", 1.68), ("2022-06-30", 6.1)]
    assert merge_wibor_points(html_points, pdf_points, bankier_points) == [
        ("2000-01-03", 17.6),
        ("2001-01-29", 18.92),
        ("2020-01-31", 1.5),
        ("2022-06-30", 6.1),
        ("2026-12-10", 3.87),
    ]
    # Without Bankier the merge behaves exactly as before.
    assert merge_wibor_points(html_points, pdf_points) == [
        ("2000-01-03", 17.6),
        ("2020-01-31", 1.5),
        ("2026-12-10", 3.87),
    ]


BANKIER_HTML = """
<script>
var dane_nazwa=[];
dane_nazwa = [{"y":18.92,"x":980809200000},{"y":18.86,"x":980895600000},{"y":3.87,"x":1796857200000}];
</script>
"""


def test_parse_bankier_wibor_reads_embedded_series() -> None:
    points = parse_bankier_wibor(BANKIER_HTML)
    # Stamps are local midnight, so the UTC date must not shift a day back.
    assert points == [
        ("2001-01-30", 18.92),
        ("2001-01-31", 18.86),
        ("2026-12-10", 3.87),
    ]


def test_parse_bankier_wibor_empty_or_invalid() -> None:
    assert parse_bankier_wibor("") == []
    assert parse_bankier_wibor("dane_nazwa = [not json];") == []
    assert parse_bankier_wibor("dane_nazwa = [];") == []


def test_yearly_pdf_urls_cover_daily_and_monthly_archives() -> None:
    urls = yearly_pdf_urls(datetime(2026, 12, 12, tzinfo=UTC))
    assert len(urls) == 26
    assert urls[0].endswith("/FIXINGI_2000.pdf")
    assert urls[5].endswith("/FIXINGI_2005.pdf")
    assert urls[6].endswith("/WIBID_WIBOR_Fixing_2006.pdf")
    assert urls[-1].endswith("/WIBID_WIBOR_Fixing_2025.pdf")
    assert all(url.startswith("https://gpwbenchmark.pl/pub/BENCHMARK/") for url in urls)
