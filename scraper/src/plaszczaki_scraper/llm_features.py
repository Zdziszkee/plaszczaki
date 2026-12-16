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
import re
import time
from typing import Any

import httpx

from plaszczaki_scraper.attributes import normalize_extracted_attributes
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

PROMPT_VERSION = "facts-v3"
_PARCEL_NUMBER = re.compile(r"\d{1,4}(?:/\d{1,4})?")

FEATURE_SYSTEM_PROMPT = """You extract objective facts from a public Polish real-estate listing.
Return exactly one JSON object and nothing else. Use true only when explicitly
stated or unambiguously described; false only when explicitly excluded; null
when unknown. Never guess. Schema:
{
  "insulation": true|false|null,
  "new_windows": true|false|null,
  "charm": true|false|null,
  "building_plot": true|false|null,
  "parcel": {
    "numbers": ["446/3"],
    "obreb": "Siersza"|null
  },
  "evidence": ["short Polish quote 1", "short Polish quote 2"],
  "attributes": {
    "condition": "to_finish|to_renovate|to_refresh|move_in_ready|shell_closed|shell_open|developer|very_good|good|high_standard|very_high_standard"|null,
    "building_type": "block|apartment_building|tenement|detached_house|semi_detached_house|row_house|office_building|warehouse|shopping_centre|other"|null,
    "building_material": "brick|concrete|aerated_concrete|prefabricated_concrete|reinforced_concrete|silicate|cellular_concrete|wood|mixed|other"|null,
    "heating": "district|gas|electric|own_boiler_room|heat_pump|solid_fuel_stove|coal|other"|null,
    "windows_type": "plastic|wood|aluminium|partially_new|new"|null,
    "ownership": "full_ownership|limited_ownership|share|usufruct|cooperative"|null,
    "parking": ["garage","underground","surface","street","guarded","parking","none"]|null,
    "security": ["intercom","monitoring","security_doors","gated_area","alarm","security_shutters","window_grilles","security_guard","24_7","unspecified"]|null,
    "elevator": true|false|null,
    "balcony": true|false|null,
    "terrace": true|false|null,
    "garden": true|false|null,
    "furnished": true|false|null,
    "pets_allowed": true|false|null,
    "air_conditioning": true|false|null,
    "internet": true|false|null,
    "fenced": true|false|null
  }
}
Charm means original/old character: pre-war tenement, original details,
traditional wooden/brick house, or similar. High ceilings alone are not charm.
Do not mark charm merely
because the listing uses marketing words like 'premium' or 'modern'.
building_plot means MPZP/WZ, building-land designation, utilities and a
realistic right to build, not an agricultural/forest/recreational plot. Evidence
quotes must come from the text.
For attributes use only values explicitly stated in the text. Never infer
building type, heating or amenities from the price, location or marketing tone.
Use null when the text does not state the attribute.
For parcel, extract cadastral parcel numbers (e.g. "446/3", "1034") and the
obręb name (e.g. "Siersza") whenever the text refers to them, even if the
words "działka", "działki" or "nr" are absent (e.g. "dziala 1034", bare
"591/27"). List every parcel number explicitly tied to the offered land,
including multiple parcels. Never include shares (udział 1/2), areas, prices,
dates, case numbers, street numbers or phone numbers. Use an empty numbers
list and null obręb when none is stated."""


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


def _validate_parcel(value: Any) -> dict[str, Any]:
    numbers: list[str] = []
    obreb: str | None = None
    if isinstance(value, dict):
        raw_numbers = value.get("numbers")
        if isinstance(raw_numbers, list):
            for item in raw_numbers[:6]:
                text = "".join(str(item or "").split())
                if _PARCEL_NUMBER.fullmatch(text) and text not in numbers:
                    numbers.append(text)
        raw_obreb = value.get("obreb")
        if isinstance(raw_obreb, str) and raw_obreb.strip():
            obreb = raw_obreb.strip()[:100]
    return {"numbers": numbers, "obreb": obreb}


def _validate_features(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("insulation", "new_windows", "charm", "building_plot"):
        value = payload.get(key)
        result[key] = value if isinstance(value, bool) else None
    result["parcel"] = _validate_parcel(payload.get("parcel"))
    evidence = payload.get("evidence")
    result["evidence"] = (
        [str(item)[:240] for item in evidence[:6]] if isinstance(evidence, list) else []
    )
    return result


def _validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "facts": _validate_features(payload),
        "attributes": normalize_extracted_attributes(payload.get("attributes")),
    }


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
            payload = _validate_payload(_parse_object(_response_content(response)))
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
    """Extract listing facts and missing attributes with an approved free model."""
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
          AND (
            coalesce(json_extract(extra, '$.extracted_facts'), '') = ''
            OR (
              property_type = 'plot'
              AND json_extract(extra, '$.extracted_facts.parcel') IS NULL
            )
            OR (
              property_type IN ('flat', 'house', 'commercial')
              AND coalesce(json_extract(extra, '$.attribute_extraction.version'), '') != ?
              AND (
                condition IS NULL
                OR building_type IS NULL
                OR building_material IS NULL
                OR heating IS NULL
                OR windows_type IS NULL
                OR ownership IS NULL
                OR parking IS NULL
                OR security IS NULL
                OR elevator IS NULL
                OR balcony IS NULL
                OR terrace IS NULL
                OR garden IS NULL
                OR furnished IS NULL
                OR pets_allowed IS NULL
                OR air_conditioning IS NULL
                OR internet IS NULL
                OR fenced IS NULL
              )
            )
          )
        ORDER BY first_seen_at DESC
        LIMIT ?
        """.format(placeholders=",".join("?" for _ in property_types)),
        (*property_types, PROMPT_VERSION, limit),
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
        facts = payload.get("facts")
        if not isinstance(facts, dict):
            facts = _validate_features(payload)
        attributes = payload.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}
        extra = json.loads(row["extra"]) if row["extra"] else {}
        if not isinstance(extra, dict):
            extra = {}
        extra["extracted_facts"] = facts
        extra["extracted_facts_model"] = model
        extra["extracted_attributes"] = attributes
        extra["attribute_extraction"] = {"version": PROMPT_VERSION, "model": model}
        listing = db.get_listing(source_id, str(row["external_id"]))
        if listing is None:
            continue
        listing.extra = extra
        db.update_listing_backfill(listing, include_extra=True)
        changed_ids.append(int(row["id"]))
        report["enriched"] += 1
    if changed_ids and not dry_run:
        db.invalidate_facts(changed_ids)
        report["facts"] = _extract_facts(db)
    return report


def _extract_facts(db: Any) -> dict[str, Any]:
    return extract_facts_database(db, pending_only=True)
