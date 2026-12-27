"""Focused deterministic tests for evaluation contracts and model-input projection."""

import json
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.evaluation.loader import load_dataset, validate_prediction_claims
from app.evaluation.metrics import evaluate_predictions
from app.evaluation.schemas import (
    DownstreamImpact,
    EvaluationPrediction,
    PredictionFile,
    RankedRootCause,
)
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY
from app.schemas.investigation_model_input import project_investigation_context
from app.security.redaction import redact_json, redact_text

ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = ROOT / "evals/datasets/v1/scenarios.json"


def _fixture():
    return load_dataset(DATASET_PATH)


def _pred(scenario, **overrides):
    values = {
        "scenario_id": scenario.scenario_id,
        "predicted_root_cause_id": scenario.ground_truth.primary_root_cause_id,
        "ranked_root_causes": [
            RankedRootCause(
                root_cause_id=scenario.ground_truth.primary_root_cause_id,
                rank=1,
            )
        ],
        "model_name": "offline-test",
        "prompt_version": "prompt-v1",
        "execution_status": "success",
    }
    values.update(overrides)
    return EvaluationPrediction(**values)


def test_public_redaction_boundary_sanitizes_text_and_nested_json() -> None:
    assert "[REDACTED]" in redact_text("Authorization: Bearer demo-token-123")
    safe = redact_json({"password": "demo-password", "nested": "token=demo-token"})
    assert safe["password"] == "[REDACTED]"
    assert "demo-token" not in json.dumps(safe)


def test_model_input_projection_is_deterministic_and_removes_internal_ids() -> None:
    scenario = _fixture().scenarios[0]
    context = scenario.investigation_context
    original = context.model_dump(mode="json")
    first = project_investigation_context(context)
    second = project_investigation_context(context.model_dump(mode="json"))
    first_json = first.model_input.model_dump_json()
    assert first_json == second.model_input.model_dump_json()
    assert context.model_dump(mode="json") == original
    assert context.incident["organization_id"] not in first_json
    assert context.incident["id"] not in first_json
    assert all(str(item.id) not in first_json for item in context.evidence_references)
    assert first.evidence_handle_to_uuid
    assert all(
        item["task_id"] for item in first.model_input.failed_tasks.items if "task_id" in item
    )


def test_model_input_projection_redacts_credentials_without_changing_context() -> None:
    scenario = _fixture().scenarios[0]
    raw = scenario.investigation_context.model_dump(mode="json")
    raw["logs"]["items"][0]["message"] = "Authorization: Bearer projection-secret"
    projected = project_investigation_context(raw)
    assert "projection-secret" not in projected.model_input.model_dump_json()
    assert "[REDACTED]" in projected.model_input.model_dump_json()


def test_model_input_projection_removes_nested_tenant_and_resource_identifiers() -> None:
    scenario = _fixture().scenarios[0]
    raw = scenario.investigation_context.model_dump(mode="json")
    raw["pipeline"]["items"][0]["metadata"].update(
        {"tenant_uuid": "tenant-local-value", "resource_identifier": "host-local-value"}
    )
    serialized = project_investigation_context(raw).model_input.model_dump_json()
    assert "tenant-local-value" not in serialized
    assert "host-local-value" not in serialized


def test_taxonomy_only_accepts_explicit_equivalents() -> None:
    taxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY
    assert taxonomy.approved_equivalents("source_column_removed") == frozenset(
        {"source_column_removed", "required_source_column_dropped"}
    )
    assert taxonomy.resolve_legacy("Required source column removed") == "source_column_removed"
    assert taxonomy.resolve_legacy("schema issue") is None


def test_exact_and_approved_equivalent_root_cause_score_correct() -> None:
    dataset = _fixture()
    scenario = dataset.scenarios[0]
    expected = scenario.ground_truth.primary_root_cause_id
    equivalent = next(
        item
        for item in DEFAULT_ROOT_CAUSE_TAXONOMY.approved_equivalents(expected)
        if item != expected
    )
    prediction = _pred(
        scenario,
        predicted_root_cause_id=equivalent,
        ranked_root_causes=[RankedRootCause(root_cause_id=equivalent, rank=1)],
    )
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[prediction]),
    )
    assert report.scenario_results[0].root_cause_correct is True
    assert report.scenario_results[0].predicted_root_cause_id == equivalent


def test_unknown_incorrect_failed_missing_and_abstained_causes_are_not_correct() -> None:
    dataset = _fixture()
    scenario = dataset.scenarios[0]
    wrong = _pred(
        scenario,
        predicted_root_cause_id="unregistered_database_issue",
        ranked_root_causes=[RankedRootCause(root_cause_id="unregistered_database_issue", rank=1)],
    )
    failed = _pred(dataset.scenarios[1], execution_status="failed")
    missing = PredictionFile(dataset_version="v1", predictions=[wrong, failed])
    report = evaluate_predictions(dataset, missing)
    assert report.scenario_results[0].root_cause_correct is False
    assert report.scenario_results[1].root_cause_correct is False
    assert report.scenario_results[2].execution_status == "missing"
    with pytest.raises(ValidationError, match="abstained predictions"):
        # Unknown cause is schema-valid; abstaining with a primary cause is not.
        EvaluationPrediction(
            scenario_id=scenario.scenario_id,
            predicted_root_cause_id="unknown_but_well_formed",
            abstained=True,
            model_name="offline-test",
            prompt_version="p1",
            execution_status="success",
        )


def test_evidence_claim_validation_rejects_unknown_references_and_empty_citations() -> None:
    scenario = _fixture().scenarios[0]
    claim = {
        "claim_id": "c1",
        "root_cause_id": scenario.ground_truth.primary_root_cause_id,
        "cited_evidence_ids": [UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")],
        "relationship": "supports",
        "reasoning": "This synthetic record describes the changed source schema.",
    }
    prediction = _pred(scenario, claims=[claim])
    issues = validate_prediction_claims(scenario, prediction)
    assert any("absent from context" in item for item in issues)
    claim["cited_evidence_ids"] = []
    prediction = _pred(scenario, claims=[claim])
    assert any(
        "no evidence citations" in item for item in validate_prediction_claims(scenario, prediction)
    )


def test_evidence_claim_schema_rejects_duplicate_claims_and_invalid_relationship() -> None:
    scenario = _fixture().scenarios[0]
    evidence_id = scenario.expected_evidence_ids[0]
    claim = {
        "claim_id": "c1",
        "root_cause_id": scenario.ground_truth.primary_root_cause_id,
        "cited_evidence_ids": [evidence_id],
        "relationship": "supports",
        "reasoning": "The evidence records the relevant failure.",
    }
    with pytest.raises(ValidationError, match="duplicate evidence claims"):
        _pred(
            scenario,
            claims=[
                claim,
                {**claim, "claim_id": "c2", "reasoning": "A different phrasing."},
            ],
        )
    with pytest.raises(ValidationError):
        _pred(scenario, claims=[{**claim, "relationship": "maybe"}])


def test_localization_false_attribution_and_downstream_unknown_are_distinct() -> None:
    dataset = _fixture()
    scenario = dataset.scenarios[1]
    healthy_id = scenario.ground_truth.known_healthy_component_ids[0]
    prediction = _pred(
        scenario,
        failure_localization_id=scenario.ground_truth.failure_localization.component_id,
        attributed_component_ids=[healthy_id],
        downstream_impact=DownstreamImpact(status="unknown"),
    )
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[prediction]),
    )
    result = report.scenario_results[1]
    assert result.failure_localization_correct is True
    assert result.false_attributed_component_ids == [healthy_id]
    assert result.downstream_impact_correct is None
    assert report.failure_localization_accuracy is not None


def test_downstream_known_no_impact_and_unknown_are_scored_separately() -> None:
    dataset = _fixture()
    predictions = []
    for scenario in dataset.scenarios:
        impact = scenario.ground_truth.downstream_impact
        predictions.append(_pred(scenario, downstream_impact=impact))
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=predictions),
    )
    assert report.scenario_results[0].downstream_impact_correct is True
    assert report.scenario_results[5].downstream_impact_correct is True
    assert report.scenario_results[1].downstream_impact_correct is None


def test_ground_truth_leak_in_claim_is_reported() -> None:
    scenario = _fixture().scenarios[0]
    prediction = _pred(
        scenario,
        claims=[
            {
                "claim_id": "c1",
                "root_cause_id": scenario.ground_truth.primary_root_cause_id,
                "cited_evidence_ids": [scenario.expected_evidence_ids[0]],
                "relationship": "supports",
                "reasoning": scenario.ground_truth.explanation,
            }
        ],
    )
    assert any(
        "ground-truth explanation" in issue
        for issue in validate_prediction_claims(scenario, prediction)
    )


def test_attribution_expectations_reference_the_primary_cause() -> None:
    dataset = _fixture()
    for scenario in dataset.scenarios:
        assert scenario.ground_truth.expected_evidence_attributions
        assert any(
            item.root_cause_id == scenario.ground_truth.primary_root_cause_id
            and item.relationship.value == "supports"
            for item in scenario.ground_truth.expected_evidence_attributions
        )


def test_scenario_10_description_does_not_repeat_label() -> None:
    scenario = _fixture().scenarios[-1]
    assert (
        scenario.ground_truth.primary_root_cause_label.casefold()
        not in json.dumps(scenario.model_visible_context()).casefold()
    )


def test_legacy_exact_prediction_identity_remains_supported() -> None:
    dataset = _fixture()
    scenario = dataset.scenarios[0]
    prediction = _pred(
        scenario,
        predicted_root_cause_id=None,
        predicted_root_cause=scenario.ground_truth.primary_root_cause_id,
        ranked_root_causes=[
            RankedRootCause(root_cause=scenario.ground_truth.primary_root_cause_id, rank=1)
        ],
    )
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[prediction]),
    )
    assert report.scenario_results[0].root_cause_correct is True


def test_unknown_cause_identity_is_reported_and_not_awarded_credit() -> None:
    dataset = _fixture()
    scenario = dataset.scenarios[0]
    prediction = _pred(
        scenario,
        predicted_root_cause_id="unknown_pipeline_cause",
        ranked_root_causes=[RankedRootCause(root_cause_id="unknown_pipeline_cause", rank=1)],
    )
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[prediction]),
    )
    result = report.scenario_results[0]
    assert result.root_cause_correct is False
    assert any(
        "unknown predicted root cause ID" in issue for issue in result.prediction_validation_issues
    )


def test_abstention_correctness_uses_only_explicit_ground_truth() -> None:
    dataset = _fixture()
    abstain_scenario = dataset.scenarios[7]
    answer_scenario = dataset.scenarios[0]
    abstention = _pred(
        abstain_scenario,
        predicted_root_cause_id=None,
        ranked_root_causes=[],
        abstained=True,
    )
    answer = _pred(
        answer_scenario,
        predicted_root_cause_id=None,
        ranked_root_causes=[],
        abstained=True,
    )
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[abstention, answer]),
    )
    by_id = {item.scenario_id: item for item in report.scenario_results}
    assert by_id[abstain_scenario.scenario_id].abstention_correct is True
    assert by_id[answer_scenario.scenario_id].abstention_correct is False


def test_failed_execution_does_not_count_as_an_abstention() -> None:
    dataset = _fixture()
    first = dataset.scenarios[0]
    second = dataset.scenarios[1]
    failed_abstention = _pred(
        first,
        predicted_root_cause_id=None,
        ranked_root_causes=[],
        abstained=True,
        execution_status="failed",
    )
    successful_answer = _pred(second)
    report = evaluate_predictions(
        dataset,
        PredictionFile(dataset_version="v1", predictions=[failed_abstention, successful_answer]),
    )
    assert report.abstention_rate == 0.0
