from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from plaszczaki_scraper import llm_features
from plaszczaki_scraper.config import repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.llm import LLMResponse, ModelInfo
from plaszczaki_scraper.models import Listing


def _database(tmp_path: Path) -> Database:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle listing migrations are missing"
    path = tmp_path / "llm.db"
    connection = sqlite3.connect(path)
    connection.executescript("\n".join(item.read_text(encoding="utf-8") for item in migrations))
    columns = {row[1] for row in connection.execute("PRAGMA table_info(listing)").fetchall()}
    for name in ("listing_facts", "listing_facts_version", "listing_facts_at"):
        if name not in columns:
            declaration = "integer" if name == "listing_facts_at" else "text"
            connection.execute(f"ALTER TABLE listing ADD COLUMN {name} {declaration}")
    connection.commit()
    connection.close()
    db = Database(path)
    db.upsert_source(
        source_id="otodom",
        label="Otodom",
        homepage_url="https://www.otodom.pl",
        adapter="otodom",
    )
    return db


def _listing(external_id: str) -> Listing:
    return Listing(
        source_id="otodom",
        external_id=external_id,
        url=f"https://example.test/{external_id}",
        title="Mieszkanie w kamienicy",
        description="Opis nieruchomości. " * 20,
        offer_type="sale",
        property_type="flat",
        price_pln=600_000,
        area_m2=55,
        rooms=2,
        city="Kraków",
    )


def _model(model_id: str) -> ModelInfo:
    return ModelInfo(
        id=model_id,
        name=model_id,
        context=32_000,
        structured_output=True,
        pricing=None,
        owned_by=None,
    )


def _chat_reply(content: str) -> LLMResponse:
    return LLMResponse(
        status=200,
        body={"choices": [{"message": {"content": content}}]},
        text="",
    )


def _failure(status: int) -> LLMResponse:
    return LLMResponse(status=status, body={"error": "unavailable"}, text="unavailable")


def _prepare(monkeypatch, models: list[ModelInfo], chat: Any) -> list[str]:
    calls: list[str] = []

    def fake_chat(**kwargs):
        calls.append(kwargs["model"])
        return chat(kwargs["model"])

    monkeypatch.setenv("OPENCODE_API_KEY", "test-key")
    monkeypatch.setattr(llm_features, "fetch_models", lambda: models)
    monkeypatch.setattr(llm_features, "chat", fake_chat)
    monkeypatch.setattr(llm_features, "_extract_facts", lambda _db: {"stub": True})
    return calls


def test_enrich_moves_to_next_free_model(monkeypatch, tmp_path: Path) -> None:
    db = _database(tmp_path)
    db.upsert_listing(_listing("1"))
    models = [_model("first-free"), _model("second-free")]
    calls = _prepare(
        monkeypatch,
        models,
        lambda model: (
            _failure(403)
            if model == "first-free"
            else _chat_reply('{"charm": true, "evidence": ["klasyczna kamienica"]}')
        ),
    )

    report = llm_features.enrich_listings(db, limit=10)

    assert calls == ["first-free", "second-free"]
    assert report["enriched"] == 1
    assert report["failed"] == 0
    assert report["model"] == "second-free"
    row = db.conn.execute("SELECT extra FROM listing").fetchone()
    extra = json.loads(row["extra"])
    assert extra["extracted_facts"]["charm"] is True
    assert extra["extracted_facts_model"] == "second-free"


def test_enrich_uses_remaining_free_models_after_failure(monkeypatch, tmp_path: Path) -> None:
    db = _database(tmp_path)
    db.upsert_listing(_listing("2"))
    models = [_model("first-free"), _model("second-free"), _model("third-free")]
    calls = _prepare(
        monkeypatch,
        models,
        lambda model: (
            _failure(429)
            if model != "third-free"
            else _chat_reply('{"insulation": false, "evidence": []}')
        ),
    )

    report = llm_features.enrich_listings(db, limit=10)

    assert calls == ["first-free", "second-free", "third-free"]
    assert report["model"] == "third-free"
    assert report["enriched"] == 1


def test_enrich_stops_after_the_chain_is_exhausted(monkeypatch, tmp_path: Path) -> None:
    db = _database(tmp_path)
    db.upsert_listings([_listing("3"), _listing("4"), _listing("5")])
    models = [_model("first-free"), _model("second-free")]
    calls = _prepare(monkeypatch, models, lambda _model: _failure(429))

    report = llm_features.enrich_listings(db, limit=10)

    assert calls == ["first-free", "second-free"]
    assert report["failed"] == 1
    assert report["skipped"] == 2
    assert report["exhausted"] is True


def test_enrich_dry_run_makes_no_requests(monkeypatch, tmp_path: Path) -> None:
    db = _database(tmp_path)
    db.upsert_listing(_listing("6"))
    calls = _prepare(
        monkeypatch,
        [_model("first-free")],
        lambda _model: _chat_reply('{"charm": true, "evidence": []}'),
    )

    report = llm_features.enrich_listings(db, limit=10, dry_run=True)

    assert calls == []
    assert report["enriched"] == 0
    assert report["dry_run"] is True
