from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper import llm
from plaszczaki_scraper.llm import ModelInfo, free_models


def _model(model_id: str) -> ModelInfo:
    return ModelInfo(
        id=model_id,
        name=model_id,
        context=32_000,
        structured_output=True,
        pricing=None,
        owned_by=None,
    )


def test_free_models_keeps_preferred_order_then_remaining(monkeypatch) -> None:
    monkeypatch.delenv("LLM_MODEL_CHAIN", raising=False)
    models = [
        _model("zzz-free"),
        _model("paid-model"),
        _model("hy4-flash-free"),
        _model("new-free"),
    ]

    assert [model.id for model in free_models(models)] == [
        "hy4-flash-free",
        "new-free",
        "zzz-free",
    ]


def test_configured_chain_prefixes_remaining_free_models(monkeypatch) -> None:
    monkeypatch.setenv("LLM_MODEL_CHAIN", "new-free")
    models = [_model("zzz-free"), _model("hy4-flash-free"), _model("new-free")]

    assert [model.id for model in free_models(models)] == [
        "new-free",
        "hy4-flash-free",
        "zzz-free",
    ]


def test_check_models_tries_every_free_model_by_default(monkeypatch) -> None:
    models = [_model("first-free"), _model("second-free"), _model("third-free")]
    calls: list[str] = []

    monkeypatch.setattr(llm, "fetch_models", lambda **_kwargs: models)
    monkeypatch.setattr(llm, "api_key", lambda: "test-key")
    monkeypatch.setattr(llm, "_write_report", lambda _name, _report: Path("report.json"))

    def fake_chat(**kwargs):
        calls.append(kwargs["model"])
        return llm.LLMResponse(status=429, body={"error": "quota"}, text="quota")

    monkeypatch.setattr(llm, "chat", fake_chat)

    report = llm.check_models()

    assert calls == ["first-free", "second-free", "third-free"]
    assert report["working"] == []


def test_check_models_honours_limit(monkeypatch) -> None:
    models = [_model("first-free"), _model("second-free")]
    calls: list[str] = []

    monkeypatch.setattr(llm, "fetch_models", lambda **_kwargs: models)
    monkeypatch.setattr(llm, "api_key", lambda: "test-key")
    monkeypatch.setattr(llm, "_write_report", lambda _name, _report: Path("report.json"))

    def fake_chat(**kwargs):
        calls.append(kwargs["model"])
        return llm.LLMResponse(status=429, body={"error": "quota"}, text="quota")

    monkeypatch.setattr(llm, "chat", fake_chat)

    llm.check_models(limit=1)

    assert calls == ["first-free"]
