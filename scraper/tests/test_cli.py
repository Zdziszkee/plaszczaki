from __future__ import annotations

import json
from typing import Any

import pytest

from plaszczaki_scraper import cli
from plaszczaki_scraper.cli import _full_pass_order, _parser
from plaszczaki_scraper.config import SourceConfig, load_sources_config
from plaszczaki_scraper.geocode import GeocodeStore
from plaszczaki_scraper.models import Listing


def _sources() -> tuple[SourceConfig, SourceConfig, SourceConfig]:
    catalog = load_sources_config()
    return (
        catalog.sources["gratka"],
        catalog.sources["morizon"],
        catalog.sources["poczta-polska"],
    )


def test_facts_command_options_replace_signals_and_score() -> None:
    parser = _parser()
    facts = parser.parse_args(["facts", "--pending", "--limit", "5"])

    assert facts.command == "facts"
    assert facts.pending is True
    assert facts.limit == 5

    for legacy in ("signals", "score"):
        with pytest.raises(SystemExit):
            parser.parse_args([legacy])


def test_geocode_enqueuer_drains_worker_batches(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLASZCZAKI_CACHE_DIR", str(tmp_path))
    enqueuer = cli._GeocodeEnqueuer()
    listing = Listing(
        source_id="fake",
        external_id="one",
        url="https://example.test/one",
        voivodeship="malopolskie",
        city="Kraków",
        street="Floriańska 1",
    )

    enqueuer([listing])
    enqueuer.close()

    with GeocodeStore(tmp_path / "geocode.db") as store:
        pending = store.pending(10)
    assert [job["external_id"] for job in pending] == ["one"]


def test_full_pass_order_runs_never_seen_sources_first() -> None:
    gratka, morizon, poczta = _sources()

    ordered = _full_pass_order(
        [gratka, morizon, poczta],
        {"gratka": 100, "morizon": None, "poczta-polska": 50},
        {"gratka": 22, "morizon": 22, "poczta-polska": 4},
    )

    assert [source.id for source in ordered] == ["morizon", "poczta-polska", "gratka"]


def test_full_pass_order_breaks_never_seen_ties_by_query_count() -> None:
    gratka, morizon, _ = _sources()

    ordered = _full_pass_order(
        [gratka, morizon],
        {"gratka": None, "morizon": None},
        {"gratka": 22, "morizon": 2},
    )

    assert [source.id for source in ordered] == ["morizon", "gratka"]


def test_sync_sources_and_bounded_scheduler_options_are_exposed() -> None:
    parser = _parser()

    assert parser.parse_args(["sync-sources"]).command == "sync-sources"
    assert parser.parse_args(["cycle"]).deadline_seconds == cli.DEFAULT_DEADLINE_SECONDS
    assert parser.parse_args(["watch", "--once"]).deadline_seconds == cli.DEFAULT_DEADLINE_SECONDS
    assert parser.parse_args(["cycle", "--deadline-seconds", "12.5"]).deadline_seconds == 12.5


def test_sync_sources_command_ensures_the_cycle_lane_schedule(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[Any, Any]] = []

    class FakeDatabase:
        def verify_schema(self) -> None:
            pass

        def sync_source_catalog(self, catalog: Any) -> None:
            calls.append(("catalog", catalog))

        def close(self) -> None:
            pass

    def fake_ensure(**kwargs: Any) -> list[Any]:
        calls.append(("schedules", kwargs))
        return []

    monkeypatch.setattr(cli, "Database", lambda *_: FakeDatabase())
    monkeypatch.setattr(cli, "ensure_source_schedules", fake_ensure)

    assert cli._cmd_sync_sources() == 0
    assert [kind for kind, _ in calls] == ["catalog", "schedules"]
    schedule_args = calls[1][1]
    assert schedule_args["catalog"] is calls[0][1]
    assert schedule_args["regions"].default_regions
    report = json.loads(capsys.readouterr().out)
    assert report["scheduled_jobs"] == 0


def test_postprocess_uses_geocoder_policy_default_and_isolates_stage_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[str] = []
    worker_options: list[dict[str, Any]] = []

    class FakeDatabase:
        def verify_schema(self) -> None:
            pass

        def close(self) -> None:
            pass

    class FakeStore:
        def close(self) -> None:
            pass

    class FakeGeocodeWorker:
        def __init__(self, **kwargs: Any) -> None:
            worker_options.append(kwargs)

        def run(self, *, limit: int, dry_run: bool) -> dict[str, Any]:
            events.append("geocode")
            assert limit == 3
            assert dry_run is False
            return {"jobs": 0, "failed": 0}

    def fake_facts(_db: Any, *, limit: int, **_: Any) -> dict[str, Any]:
        events.append("facts")
        assert limit == 4
        raise RuntimeError("facts unavailable")

    monkeypatch.setattr(cli, "Database", lambda *_: FakeDatabase())
    monkeypatch.setattr(cli, "GeocodeStore", lambda: FakeStore())
    monkeypatch.setattr(cli, "GeocodeWorker", FakeGeocodeWorker)
    monkeypatch.setattr(cli, "extract_facts_database", fake_facts)
    monkeypatch.setattr(cli, "place_parcels", lambda *_, **__: {"placed": 0, "failed": 0})
    args = _parser().parse_args(["postprocess", "--geocode-limit", "3", "--facts-limit", "4"])

    assert cli._cmd_postprocess(args) == 1
    assert events == ["geocode", "facts"]
    assert "rps" not in worker_options[0]
    report = json.loads(capsys.readouterr().out)
    assert report["geocode"]["failed"] == 0
    assert "facts unavailable" in report["errors"]["facts"]


def test_postprocess_rps_override_is_forwarded(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    worker_options: list[dict[str, Any]] = []

    class FakeDatabase:
        def verify_schema(self) -> None:
            pass

        def close(self) -> None:
            pass

    class FakeStore:
        def close(self) -> None:
            pass

    class FakeParcelClient:
        def __enter__(self) -> FakeParcelClient:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    class FakeGeocodeWorker:
        def __init__(self, **kwargs: Any) -> None:
            worker_options.append(kwargs)

        def run(self, **_: Any) -> dict[str, Any]:
            return {"jobs": 0, "failed": 0}

    monkeypatch.setattr(cli, "Database", lambda *_: FakeDatabase())
    monkeypatch.setattr(cli, "GeocodeStore", lambda: FakeStore())
    monkeypatch.setattr(cli, "GeocodeWorker", FakeGeocodeWorker)
    monkeypatch.setattr(cli, "ParcelStore", lambda: FakeStore())
    monkeypatch.setattr(cli, "ParcelClient", lambda *_, **__: FakeParcelClient())
    monkeypatch.setattr(
        cli,
        "place_parcels",
        lambda *_, **__: {"placed": 0, "failed": 0},
    )
    monkeypatch.setattr(
        cli,
        "refresh_parcels",
        lambda *_, **__: {"processed": 0, "failed": 0},
    )
    monkeypatch.setattr(
        cli,
        "refresh_plans",
        lambda *_, **__: {"processed": 0, "failed": 0},
    )
    monkeypatch.setattr(cli, "watch_plans", lambda *_, **__: {"changed": 0})
    monkeypatch.setattr(
        cli,
        "extract_facts_database",
        lambda *_, **__: {"processed": 0, "updated": 0},
    )
    args = _parser().parse_args(["postprocess", "--rps", "0.25"])

    assert cli._cmd_postprocess(args) == 0
    assert worker_options[0]["rps"] == 0.25
    capsys.readouterr()


def test_postprocess_runs_llm_as_the_last_stage(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[tuple[str, int, bool]] = []

    class FakeDatabase:
        def verify_schema(self) -> None:
            pass

        def close(self) -> None:
            pass

    class FakeStore:
        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "Database", lambda *_: FakeDatabase())
    monkeypatch.setattr(cli, "GeocodeStore", lambda: FakeStore())

    def fake_facts(*_: Any, **__: Any) -> dict[str, Any]:
        events.append(("facts", 0, False))
        return {"processed": 0}

    monkeypatch.setattr(cli, "extract_facts_database", fake_facts)

    def fake_llm(_db: Any, *, limit: int, dry_run: bool) -> dict[str, Any]:
        events.append(("llm", limit, dry_run))
        return {"processed": 1, "enriched": 1}

    monkeypatch.setattr(cli, "enrich_listings", fake_llm)
    args = _parser().parse_args(
        [
            "postprocess",
            "--geocode-limit",
            "0",
            "--facts-limit",
            "0",
            "--parcels-limit",
            "0",
            "--parcels-points-limit",
            "0",
            "--plans-limit",
            "0",
            "--skip-plan-watch",
            "--llm-limit",
            "7",
        ]
    )

    assert cli._cmd_postprocess(args) == 0
    assert events == [("facts", 0, False), ("llm", 7, False)]
    report = json.loads(capsys.readouterr().out)
    assert report["llm"]["enriched"] == 1


def test_postprocess_skips_llm_without_configuration(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeDatabase:
        def verify_schema(self) -> None:
            pass

        def close(self) -> None:
            pass

    class FakeStore:
        def close(self) -> None:
            pass

    def fake_llm(*_: Any, **__: Any) -> dict[str, Any]:
        raise cli.LLMConfigError("OPENCODE_API_KEY is not set")

    monkeypatch.setattr(cli, "Database", lambda *_: FakeDatabase())
    monkeypatch.setattr(cli, "GeocodeStore", lambda: FakeStore())
    monkeypatch.setattr(cli, "extract_facts_database", lambda *_, **__: {})
    monkeypatch.setattr(cli, "enrich_listings", fake_llm)
    args = _parser().parse_args(
        [
            "postprocess",
            "--geocode-limit",
            "0",
            "--facts-limit",
            "0",
            "--parcels-limit",
            "0",
            "--parcels-points-limit",
            "0",
            "--plans-limit",
            "0",
            "--skip-plan-watch",
            "--llm-limit",
            "5",
        ]
    )

    assert cli._cmd_postprocess(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert "OPENCODE_API_KEY" in report["llm"]["skipped"]
    assert "llm" not in report["errors"]
