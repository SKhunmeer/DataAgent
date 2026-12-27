from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.ai.investigation.schemas import (
    InvestigationResult,
    ModelInvestigationDraft,
    ProviderResponse,
)
from app.config import Settings
from app.evaluation.live import (
    EvaluationConfigurationError,
    check_provider_readiness,
    load_live_dataset,
    predictions_from_live_report,
    run_live_evaluation,
    serialize_live_report,
)
from app.evaluation.live_runner import main
from app.evaluation.schemas import PredictionFile

DATASET = Path(__file__).resolve().parents[2] / "evals" / "datasets" / "v1" / "scenarios.json"
FIXED_TIME = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class FakeProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def investigate(self, *_args, **_kwargs):
        self.calls += 1
        raise AssertionError("the orchestration fake investigator should handle this test")


class FakeGraphProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def investigate(self, context, **_kwargs):
        self.calls += 1
        assert context.projection_version == "model-input-v1"
        return ProviderResponse(
            draft=ModelInvestigationDraft(
                ranked_root_causes=[],
                primary_root_cause_id=None,
                overall_confidence=0.1,
                abstained=True,
                insufficient_information=True,
                investigation_summary="Synthetic test abstention.",
                localization={"status": "unknown"},
                downstream_impact={"status": "unknown"},
            ),
            model_name="synthetic-model",
            input_tokens=None,
            output_tokens=None,
            retries=0,
            request_latency_ms=1.0,
        )


def _settings(key: str = "synthetic-test-key") -> Settings:
    return Settings(
        openai_api_key=key,
        openai_model="synthetic-model",
        openai_base_url="https://provider.invalid/v1",
    )


def _abstention_result(model_name: str = "synthetic-model") -> InvestigationResult:
    return InvestigationResult(
        investigation_id=UUID(int=42),
        execution_status="success",
        model_name=model_name,
        overall_confidence=0.2,
        abstained=True,
        insufficient_information=True,
        investigation_summary="Evidence is insufficient to choose a cause.",
        latency_ms=12.0,
        input_tokens=123,
        output_tokens=27,
    )


def test_dataset_load_and_context_projection_keeps_ground_truth_separate() -> None:
    dataset = load_live_dataset(DATASET)
    assert len(dataset.scenarios) == 10
    assert {item.scenario_id for item in dataset.scenarios} == {
        f"pipeline-failure-v1-{index:02d}" for index in range(1, 11)
    }
    context = dataset.scenarios[0].model_visible_context()
    encoded = json.dumps(context, sort_keys=True)
    assert "ground_truth" not in encoded
    assert "expected_evidence_ids" not in encoded
    assert "explanation" not in encoded


def test_readiness_reports_names_without_values() -> None:
    readiness = check_provider_readiness(_settings(""))
    assert not readiness.ready
    assert readiness.missing_settings == ["OPENAI_API_KEY"]
    assert "synthetic-test-key" not in readiness.model_dump_json()


@pytest.mark.asyncio
async def test_missing_credentials_fail_before_provider_or_scenario_calls() -> None:
    dataset = load_live_dataset(DATASET)
    provider = FakeProvider()
    scenario_calls = 0

    async def investigator(*_args, **_kwargs):
        nonlocal scenario_calls
        scenario_calls += 1
        return _abstention_result()

    with pytest.raises(EvaluationConfigurationError) as exc_info:
        await run_live_evaluation(
            dataset,
            settings=_settings(""),
            provider=provider,
            investigator=investigator,
        )
    assert exc_info.value.code == "provider_configuration_missing"
    assert provider.calls == 0
    assert scenario_calls == 0


@pytest.mark.asyncio
async def test_all_scenarios_run_with_partial_failures_and_ground_truth_isolated() -> None:
    dataset = load_live_dataset(DATASET)
    provider = FakeProvider()
    received_contexts = []
    call_count = 0

    async def investigator(context, *, provider, settings):
        nonlocal call_count
        call_count += 1
        received_contexts.append(context.model_dump(mode="json"))
        if call_count == 4:
            raise TimeoutError("synthetic provider timeout")
        return _abstention_result(settings.openai_model)

    report = await run_live_evaluation(
        dataset,
        settings=_settings(),
        provider=provider,
        investigator=investigator,
        execution_timestamp=FIXED_TIME,
    )
    assert call_count == 10
    assert provider.calls == 0
    assert report.total_scenarios == 10
    assert report.successful_investigations == 9
    assert report.failed_investigations == 1
    assert report.missing_predictions == 0
    assert report.scenarios[3].execution_status == "failed"
    assert report.scenarios[3].error_category == "runner_error"
    assert all("ground_truth" not in context for context in received_contexts)
    assert all("expected_evidence_ids" not in context for context in received_contexts)
    assert all("explanation" not in context for context in received_contexts)
    prediction_file = predictions_from_live_report(report)
    assert isinstance(prediction_file, PredictionFile)
    assert len(prediction_file.predictions) == 10
    assert prediction_file.predictions[3].execution_status == "failed"
    assert report.offline_evaluation.schema_version == "1.1"


@pytest.mark.asyncio
async def test_runner_uses_production_langgraph_workflow_with_fake_provider() -> None:
    dataset = load_live_dataset(DATASET)
    provider = FakeGraphProvider()
    report = await run_live_evaluation(
        dataset,
        settings=_settings(),
        provider=provider,
        execution_timestamp=FIXED_TIME,
    )
    assert provider.calls == 10
    assert report.successful_investigations == 10
    assert report.failed_investigations == 0
    assert all(item.abstained for item in report.scenarios)
    assert all(item.input_tokens is None for item in report.scenarios)


@pytest.mark.asyncio
async def test_report_serialization_is_stable_and_preserves_unknown_measurements() -> None:
    dataset = load_live_dataset(DATASET)

    async def investigator(context, *, settings, **_kwargs):
        return _abstention_result(settings.openai_model)

    report = await run_live_evaluation(
        dataset,
        settings=_settings(),
        provider=FakeProvider(),
        investigator=investigator,
        execution_timestamp=FIXED_TIME,
    )
    first = serialize_live_report(report)
    second = serialize_live_report(report)
    assert first == second
    payload = json.loads(first)
    assert payload["offline_evaluation"]["total_estimated_cost_usd"] is None
    assert payload["scenarios"][0]["prediction"]["estimated_cost_usd"] is None
    assert payload["scenarios"][0]["input_tokens"] == 123


@pytest.mark.asyncio
async def test_report_redacts_secret_shaped_claim_text() -> None:
    dataset = load_live_dataset(DATASET)
    cause = "source_partition_absent"
    evidence_id = dataset.scenarios[0].expected_evidence_ids[0]

    from app.ai.investigation.schemas import InvestigationHypothesis
    from app.evaluation.schemas import EvidenceClaim

    result = InvestigationResult(
        investigation_id=UUID(int=43),
        execution_status="success",
        model_name="synthetic-model",
        ranked_root_causes=[
            InvestigationHypothesis(
                root_cause_id=cause,
                root_cause_label="Expected source partition absent",
                explanation="The upstream partition was not produced.",
                confidence=0.8,
                rank=1,
                missing_information=[],
            )
        ],
        primary_root_cause_id=cause,
        overall_confidence=0.8,
        evidence_claims=[
            EvidenceClaim(
                claim_id="token=claim-secret-value",
                root_cause_id=cause,
                cited_evidence_ids=[evidence_id],
                relationship="supports",
                reasoning="token=local-secret-value confirms absent partition",
            )
        ],
    )

    async def investigator(*_args, **_kwargs):
        return result

    report = await run_live_evaluation(
        dataset,
        settings=_settings(),
        provider=FakeProvider(),
        investigator=investigator,
        execution_timestamp=FIXED_TIME,
    )
    serialized = serialize_live_report(report)
    assert "local-secret-value" not in serialized
    assert "token=local-secret-value" not in serialized
    assert "claim-secret-value" not in serialized


def test_cli_preflight_missing_credentials_makes_no_live_call(capsys, monkeypatch) -> None:
    from app.evaluation import live_runner

    monkeypatch.setattr(live_runner, "get_settings", lambda: _settings(""))
    result = main(["--dataset", str(DATASET), "--preflight"])
    captured = capsys.readouterr()
    assert result == 3
    assert '"scenario_count": 10' in captured.out
    assert '"model_calls_made": 0' in captured.out
    assert "OPENAI_API_KEY" in captured.out
    assert "api key" not in captured.out.casefold() or "OPENAI_API_KEY" in captured.out
