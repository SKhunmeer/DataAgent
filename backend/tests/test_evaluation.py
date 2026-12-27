import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.evaluation.loader import (
    EvaluationDataError,
    load_dataset,
    load_predictions,
    validate_dataset,
    validate_predictions,
)
from app.evaluation.metrics import evaluate_predictions
from app.evaluation.schemas import EvaluationPrediction, PredictionFile, RankedRootCause

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DATASET_PATH = ROOT / "evals/datasets/v1/scenarios.json"
FIXED_TIME = datetime(2025, 3, 16, 12, 0, tzinfo=UTC)


def _dataset():
    return load_dataset(DATASET_PATH)


def _prediction_file(dataset, *, abstain_first: bool = False) -> PredictionFile:
    predictions = []
    for index, scenario in enumerate(dataset.scenarios):
        abstained = abstain_first and index == 0
        predictions.append(
            EvaluationPrediction(
                scenario_id=scenario.scenario_id,
                predicted_root_cause=(
                    None if abstained else scenario.ground_truth.primary_root_cause_id
                ),
                ranked_root_causes=(
                    []
                    if abstained
                    else [
                        RankedRootCause(
                            root_cause_id=scenario.ground_truth.primary_root_cause_id,
                            root_cause_label=scenario.ground_truth.primary_root_cause_label,
                            rank=1,
                        )
                    ]
                ),
                cited_evidence_ids=scenario.expected_evidence_ids.copy(),
                confidence=0.9,
                abstained=abstained,
                model_name="synthetic-test-model",
                model_version=None,
                prompt_version="test-prompt-v1",
                latency_ms=None,
                input_tokens=None,
                output_tokens=None,
                estimated_cost_usd=None,
                execution_status="success",
            )
        )
    return PredictionFile(dataset_version=dataset.dataset_version, predictions=predictions)


def test_v1_dataset_loads_with_ten_categories_and_production_contexts() -> None:
    dataset = _dataset()
    assert dataset.dataset_version == "v1"
    assert len(dataset.scenarios) == 10
    assert len({item.failure_category for item in dataset.scenarios}) == 10
    assert all(item.investigation_context.schema_version == "1.0" for item in dataset.scenarios)


def test_dataset_rejects_duplicate_scenario_ids() -> None:
    dataset = _dataset()
    invalid = dataset.model_copy(
        update={"scenarios": [*dataset.scenarios[:-1], dataset.scenarios[0]]}
    )
    with pytest.raises(EvaluationDataError, match="duplicate scenario_id"):
        validate_dataset(invalid)


def test_dataset_rejects_expected_evidence_missing_from_context() -> None:
    dataset = _dataset()
    scenario = dataset.scenarios[0].model_copy(
        update={"expected_evidence_ids": [UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")]}
    )
    invalid = dataset.model_copy(update={"scenarios": [scenario, *dataset.scenarios[1:]]})
    with pytest.raises(EvaluationDataError, match="absent from investigation_context"):
        validate_dataset(invalid)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda raw: raw["scenarios"][0]["investigation_context"]["incident"].update(
                {"title": raw["scenarios"][0]["ground_truth"]["primary_root_cause_label"]}
            ),
            "leaks ground_truth",
        ),
        (
            lambda raw: raw["scenarios"][0]["investigation_context"]["pipeline"]["items"][0].update(
                {"metadata": {"password": "demo-secret-value"}}
            ),
            "credential-shaped content",
        ),
    ],
)
def test_dataset_rejects_ground_truth_leaks_and_credentials(tmp_path, mutate, message) -> None:
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    mutate(raw)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(EvaluationDataError, match=message):
        load_dataset(path)


def test_root_cause_top_k_and_evidence_metrics() -> None:
    dataset = _dataset()
    predictions = _prediction_file(dataset, abstain_first=True)
    # Include one unsupported citation: it counts as a false positive.
    predictions.predictions[1].cited_evidence_ids.append(
        UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    )
    report = evaluate_predictions(dataset, predictions, top_k=1, evaluated_at=FIXED_TIME)
    assert report.root_cause_accuracy == pytest.approx(0.9)
    assert report.top_k_accuracy == pytest.approx(0.9)
    assert report.evidence_precision == pytest.approx(30 / 31)
    assert report.evidence_recall == 1.0
    assert report.evidence_f1 == pytest.approx(2 * (30 / 31) / (1 + (30 / 31)))
    assert report.abstention_rate == pytest.approx(0.1)


def test_failed_prediction_is_not_scored_as_correct() -> None:
    dataset = _dataset()
    predictions = _prediction_file(dataset)
    first = predictions.predictions[0]
    first.execution_status = "failed"
    first.error_category = "provider_error"
    report = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    assert report.root_cause_accuracy == pytest.approx(0.9)
    assert report.top_k_accuracy == pytest.approx(0.9)
    assert report.failed_predictions == 1
    assert report.failed_prediction_scenario_ids == [dataset.scenarios[0].scenario_id]
    assert report.successful_predictions == 9


def test_empty_predictions_and_missing_measurements_are_explicit() -> None:
    dataset = _dataset()
    predictions = PredictionFile(dataset_version="v1", predictions=[])
    report = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    assert report.missing_predictions == 10
    assert report.missing_prediction_scenario_ids == [
        item.scenario_id for item in dataset.scenarios
    ]
    assert report.root_cause_accuracy == 0.0
    assert report.evidence_precision == 0.0
    assert report.evidence_recall == 0.0
    assert report.average_latency_ms is None
    assert report.total_tokens is None
    assert report.total_estimated_cost_usd is None


def test_latency_percentiles_usage_and_cost_are_reported_when_supplied() -> None:
    dataset = _dataset()
    predictions = _prediction_file(dataset)
    for index, prediction in enumerate(predictions.predictions):
        prediction.latency_ms = float((index + 1) * 100)
        prediction.input_tokens = 10
        prediction.output_tokens = 4
        prediction.estimated_cost_usd = 0.001
    report = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    assert report.average_latency_ms == 550.0
    assert report.p50_latency_ms == 550.0
    assert report.p95_latency_ms is None  # Fewer than 20 latency observations.
    assert report.total_input_tokens == 100
    assert report.total_output_tokens == 40
    assert report.total_tokens == 140
    assert report.total_estimated_cost_usd == pytest.approx(0.01)


def test_p95_is_reported_when_twenty_latency_samples_are_available() -> None:
    source = _dataset()
    scenarios = [
        scenario.model_copy(
            update={"scenario_id": f"percentile-{index:02d}", "dataset_version": "v2"}
        )
        for index in range(20)
        for scenario in [source.scenarios[index % len(source.scenarios)]]
    ]
    dataset = source.model_copy(update={"dataset_version": "v2", "scenarios": scenarios})
    predictions = PredictionFile(
        dataset_version="v2",
        predictions=[
            EvaluationPrediction(
                scenario_id=scenario.scenario_id,
                predicted_root_cause_id=scenario.ground_truth.primary_root_cause_id,
                predicted_root_cause_label=scenario.ground_truth.primary_root_cause_label,
                ranked_root_causes=[
                    RankedRootCause(
                        root_cause_id=scenario.ground_truth.primary_root_cause_id,
                        root_cause_label=scenario.ground_truth.primary_root_cause_label,
                        rank=1,
                    )
                ],
                model_name="test-model",
                prompt_version="p1",
                execution_status="success",
                latency_ms=float(index + 1),
            )
            for index, scenario in enumerate(scenarios)
        ],
    )
    report = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    assert report.p95_latency_ms == pytest.approx(19.05)


def test_prediction_dataset_version_must_match() -> None:
    dataset = _dataset()
    predictions = PredictionFile(dataset_version="v2", predictions=[])
    with pytest.raises(EvaluationDataError, match="does not match"):
        validate_predictions(dataset, predictions)


def test_invalid_prediction_error_does_not_echo_input_values(tmp_path) -> None:
    path = tmp_path / "invalid-predictions.json"
    path.write_text(
        '{"schema_version":"1.0","dataset_version":"v1","predictions":['
        '{"scenario_id":"fixture","model_name":"private-context-value",'
        '"prompt_version":"p1","execution_status":"success",'
        '"unexpected_secret_field":"do-not-print-this-value"}]}',
        encoding="utf-8",
    )
    with pytest.raises(EvaluationDataError) as exc_info:
        load_predictions(path)
    assert "do-not-print-this-value" not in str(exc_info.value)
    assert "private-context-value" not in str(exc_info.value)


def test_report_is_deterministic_for_frozen_inputs_and_timestamp() -> None:
    dataset = _dataset()
    predictions = _prediction_file(dataset)
    first = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    second = evaluate_predictions(dataset, predictions, evaluated_at=FIXED_TIME)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_cli_writes_deterministic_json_report(tmp_path) -> None:
    predictions_path = tmp_path / "predictions.json"
    predictions_path.write_text(
        json.dumps({"schema_version": "1.0", "dataset_version": "v1", "predictions": []}),
        encoding="utf-8",
    )
    reports = [tmp_path / "one.json", tmp_path / "two.json"]
    for report_path in reports:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.evaluation.runner",
                "--dataset",
                str(DATASET_PATH),
                "--predictions",
                str(predictions_path),
                "--output",
                str(report_path),
                "--evaluated-at",
                FIXED_TIME.isoformat(),
            ],
            cwd=BACKEND,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert "missing: 10" in result.stdout
    assert reports[0].read_text(encoding="utf-8") == reports[1].read_text(encoding="utf-8")
    assert load_predictions(predictions_path).predictions == []
