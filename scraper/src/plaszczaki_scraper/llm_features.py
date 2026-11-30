"""Free-model LLM enrichment of objective listing facts.

Descriptions are public listing text. Extracted facts are cached in ``llm_job``
by input hash + prompt version + model, and merged into ``listing.extra`` under
``extracted_facts`` for the deterministic fact extractor. This module never
trains a model and can run without an API key (it then reports that enrichment
is unavailable).
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from plaszczaki_scraper.facts import extract_facts_database
from plaszczaki_scraper.llm import (
    LLMConfigError,
    LLMResponse,
    LLMStatusError,
    api_key,
    chat,
    fetch_models,
    free_models,
)

PROMPT_VERSION = "facts-v1"

FEATURE_SYSTEM_PROMPT = """You extract objective facts from a public Polish real-estate listing.
Return exactly one JSON object and nothing else. Use true only when explicitly
stated or unambiguously described; false only when explicitly excluded; null
when unknown. Never guess. Schema:
{
  "insulation": true|false|null,
  "new_windows": true|false|null,
  "charm": true|false|null,
  "building_plot": true|false|null,
  "evidence": ["short Polish quote 1", "short Polish quote 2"]
}
Charm means original/old character: pre-war tenement, original details,
traditional wooden/brick house, or similar. High ceilings alone are not charm.
Do not mark charm merely
because the listing uses marketing words like 'premium' or 'modern'.
building_plot means MPZP/WZ, building-land designation, utilities and a
realistic right to build, not an agricultural/forest/recreational plot. Evidence
quotes must come from the text."""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _parse_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response is not an object")
    return parsed


def _response_content(response: LLMResponse) -> str:
    if response.status != 200 or not response.body:
        raise LLMStatusError(response.status, response.text)
    choices = response.body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError("LLM response has no choices")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError("LLM response has no message")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("LLM response has no content")
    return content


def _cached_job(db: Any, input_hash: str) -> dict[str, Any] | None:
    row = db.conn.execute(
        """
        SELECT * FROM llm_job
        WHERE input_hash = ? AND kind = 'charm' AND prompt_version = ?
          AND status = 'done' AND response_json IS NOT NULL
        ORDER BY updated_at DESC LIMIT 1
        """,
        (input_hash, PROMPT_VERSION),
    ).fetchone()
    return dict(row) if row is not None else None


def _job_models() -> list[str]:
    """Every available ``-free`` chat model in preferred order."""
    return [model.id for model in free_models(fetch_models())]


def _save_job(
    db: Any,
    *,
    source_id: str,
    url: str,
    input_hash: str,
    model: str,
    status: str,
    response_json: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    now = _now_ms()
    with db.conn:
        db.conn.execute(
            """
            INSERT INTO llm_job (
                source_id, url, kind, input_hash, model, prompt_version,
                status, attempts, response_json, error, created_at, updated_at
            ) VALUES (?, ?, 'charm', ?, ?, ?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(input_hash, prompt_version, model) DO UPDATE SET
                status = excluded.status,
                attempts = llm_job.attempts + 1,
                response_json = excluded.response_json,
                error = excluded.error,
                updated_at = excluded.updated_at
            """,
            (
                source_id,
                url,
                input_hash,
                model,
                PROMPT_VERSION,
                status,
                _json(response_json) if response_json is not None else None,
                error,
                now,
                now,
            ),
        )


def _validate_features(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("insulation", "new_windows", "charm", "building_plot"):
        value = payload.get(key)
        result[key] = value if isinstance(value, bool) else None
    evidence = payload.get("evidence")
    result["evidence"] = (
        [str(item)[:240] for item in evidence[:6]] if isinstance(evidence, list) else []
    )
    return result


def _extract_with_chain(
    db: Any,
    *,
    source_id: str,
    url: str,
    input_hash: str,
    text: str,
    models: list[str],
    cursor: int,
) -> tuple[dict[str, Any] | None, str, int, list[str]]:
    """Try free models from ``cursor`` onwards until one answers.

    A failed model is dropped for the rest of the run, so the next listing
    starts from the next available free model instead of retrying a dead one.
    """
    errors: list[str] = []
    index = cursor
    while index < len(models):
        candidate = models[index]
        try:
            response = chat(
                model=candidate,
                messages=[
                    {"role": "system", "content": FEATURE_SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
                max_tokens=700,
                timeout=90.0,
            )
            payload = _validate_features(_parse_object(_response_content(response)))
        except (RuntimeError, ValueError, httpx.HTTPError) as exc:
            errors.append(f"{candidate}: {exc}")
            index += 1
            continue
        _save_job(
            db,
            source_id=source_id,
            url=url,
            input_hash=input_hash,
            model=candidate,
            status="done",
            response_json=payload,
        )
        return payload, candidate, index, errors
    return None, "", index, errors


def enrich_listings(
    db: Any,
    *,
    limit: int = 50,
    dry_run: bool = False,
    property_types: tuple[str, ...] = ("flat", "house", "plot"),
) -> dict[str, Any]:
    """Extract objective listing facts from descriptions using an approved free model."""
    if not api_key():
        raise LLMConfigError("OPENCODE_API_KEY is not set; LLM enrichment is unavailable")
    models = _job_models()
    if not models:
        raise LLMConfigError("no approved -free models are available")
    rows = db.conn.execute(
        """
        SELECT * FROM listing
        WHERE property_type IN ({placeholders})
          AND length(coalesce(description, '')) >= 80
          AND coalesce(json_extract(extra, '$.extracted_facts'), '') = ''
        ORDER BY first_seen_at DESC
        LIMIT ?
        """.format(placeholders=",".join("?" for _ in property_types)),
        (*property_types, limit),
    ).fetchall()
    report: dict[str, Any] = {
        "processed": 0,
        "enriched": 0,
        "failed": 0,
        "skipped": 0,
        "models": models,
        "model": None,
        "exhausted": False,
        "dry_run": dry_run,
    }
    changed_ids: list[int] = []
    cursor = 0
    for row in rows:
        report["processed"] += 1
        source_id, url = str(row["source_id"]), str(row["url"])
        text = f"{row['title'] or ''}\n{row['description'] or ''}"[:24_000]
        input_hash = hashlib.sha256(f"{row['property_type']}\n{text}".encode()).hexdigest()
        cached = _cached_job(db, input_hash)
        payload: dict[str, Any] | None = None
        model = ""
        if cached is not None:
            payload = json.loads(cached["response_json"])
            model = str(cached["model"])
        else:
            if dry_run:
                continue
            if cursor >= len(models):
                report["skipped"] += 1
                report["exhausted"] = True
                continue
            payload, model, cursor, errors = _extract_with_chain(
                db,
                source_id=source_id,
                url=url,
                input_hash=input_hash,
                text=text,
                models=models,
                cursor=cursor,
            )
            if payload is None:
                report["failed"] += 1
                _save_job(
                    db,
                    source_id=source_id,
                    url=url,
                    input_hash=input_hash,
                    model=models[max(cursor - 1, 0)],
                    status="failed",
                    error=" | ".join(errors)[:1000],
                )
                if cursor >= len(models):
                    report["exhausted"] = True
                continue
            report["model"] = model
        if dry_run:
            continue
        extra = json.loads(row["extra"]) if row["extra"] else {}
        if not isinstance(extra, dict):
            extra = {}
        extra["extracted_facts"] = payload
        extra["extracted_facts_model"] = model
        with db.conn:
            db.conn.execute(
                "UPDATE listing SET extra = ? WHERE id = ?",
                (_json(extra), int(row["id"])),
            )
        changed_ids.append(int(row["id"]))
        report["enriched"] += 1
    if changed_ids and not dry_run:
        db.invalidate_facts(changed_ids)
        report["facts"] = _extract_facts(db)
    return report


def _extract_facts(db: Any) -> dict[str, Any]:
    return extract_facts_database(db, pending_only=True)
