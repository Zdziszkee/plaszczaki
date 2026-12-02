"""Curated declared-plan registry tests."""

from __future__ import annotations

import json
from pathlib import Path

from plaszczaki_scraper.plans.declared import declared_for, load_declared_sources


def write(tmp_path: Path, sources: list[dict]) -> Path:
    path = tmp_path / "declared.json"
    path.write_text(json.dumps({"sources": sources}), encoding="utf-8")
    return path


def test_loads_and_filters(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        [
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "project",
                "title": "Plan ogólny - w opracowaniu",
                "status": "w opracowaniu",
                "url": "https://bip.example.test/pog",
            },
            {
                "teryt": "121904",
                "kind": "mpzp",
                "role": "project",
                "title": "Projekt MPZP",
                "status": "w opracowaniu",
                "url": "https://bip.example.test/mpzp",
            },
        ],
    )
    sources = load_declared_sources(path)

    assert len(sources) == 2
    assert declared_for(sources, "121904", "pog")[0].title.startswith("Plan ogólny")
    assert declared_for(sources, "121904", "mpzp")[0].title == "Projekt MPZP"
    assert declared_for(sources, "120606", "pog") == []


def test_invalid_entries_are_skipped(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        [
            {
                "teryt": "123",
                "kind": "pog",
                "role": "project",
                "title": "x",
                "url": "https://a.test",
            },
            {
                "teryt": "121904",
                "kind": "unknown",
                "role": "project",
                "title": "x",
                "url": "https://a.test",
            },
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "weird",
                "title": "x",
                "url": "https://a.test",
            },
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "project",
                "title": "",
                "url": "https://a.test",
            },
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "project",
                "title": "x",
                "url": "ftp://a.test",
            },
            {
                "teryt": "121904",
                "kind": "pog",
                "role": "project",
                "title": "ok",
                "status": "w opracowaniu",
                "url": "https://bip.example.test/pog",
            },
        ],
    )

    sources = load_declared_sources(path)

    assert len(sources) == 1
    assert sources[0].title == "ok"


def test_duplicates_are_collapsed(tmp_path: Path) -> None:
    entry = {
        "teryt": "121904",
        "kind": "pog",
        "role": "project",
        "title": "Plan",
        "status": "w opracowaniu",
        "url": "https://bip.example.test/pog",
    }
    sources = load_declared_sources(write(tmp_path, [entry, dict(entry)]))
    assert len(sources) == 1


def test_missing_file_returns_empty(tmp_path: Path) -> None:
    assert load_declared_sources(tmp_path / "missing.json") == []
