"""Pure deterministic scoring functions for versioned evaluation records."""

from datetime import UTC, datetime
from math import floor

from app.evaluation import EVALUATOR_VERSION
from app.evaluation.loader import validate_dataset, validate_predictions
from app.evaluation.schemas import EvaluationDataset, EvaluationReport, PredictionFile


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def evaluate_predictions(
    dataset: EvaluationDataset,
    predictions: PredictionFile,
    *,
    top_k: int = 3,
    evaluated_at: datetime | None = None,
) -> EvaluationReport:
    """Score a prediction file without model calls, I/O, or hidden defaults.

    Accuracy and recall use all dataset scenarios as their denominator, so missing
    and failed executions cannot improve diagnosis scores.
    """
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    validate_dataset(dataset)
    validate_predictions(dataset, predictions)
    by_scenario = {item.scenario_id: item for item in predictions.predictions}

    correct = 0
    top_hits = 0
    true_positive_evidence = 0
    cited_evidence_count = 0
    expected_evidence_count = 0
    abstentions = 0
    successful = 0
    failed = 0
    failed_ids: list[str] = []
    missing_ids: list[str] = []

    for scenario in dataset.scenarios:
        prediction = by_scenario.get(scenario.scenario_id)
        expected_cause = scenario.ground_truth.primary_root_cause.casefold()
        accepted_causes = {
            expected_cause,
            *(item.casefold() for item in scenario.ground_truth.acceptable_root_causes),
        }
        expected_evidence = set(scenario.expected_evidence_ids)
        expected_evidence_count += len(expected_evidence)
        if prediction is None:
            missing_ids.append(scenario.scenario_id)
            continue

        cited_evidence_count += len(prediction.cited_evidence_ids)
        if prediction.abstained:
            abstentions += 1
        if prediction.execution_status == "failed":
            failed += 1
            failed_ids.append(scenario.scenario_id)
            continue

        successful += 1
        cited_set = set(prediction.cited_evidence_ids)
        true_positive_evidence += len(cited_set & expected_evidence)
        if (
            not prediction.abstained
            and prediction.predicted_root_cause is not None
            and prediction.predicted_root_cause.casefold() == expected_cause
        ):
            correct += 1
        ranked = sorted(prediction.ranked_root_causes, key=lambda item: item.rank)
        if not prediction.abstained and any(
            item.root_cause.casefold() in accepted_causes for item in ranked[:top_k]
        ):
            top_hits += 1

    total = len(dataset.scenarios)
    precision = true_positive_evidence / cited_evidence_count if cited_evidence_count else 0.0
    recall = true_positive_evidence / expected_evidence_count if expected_evidence_count else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    latency = [item.latency_ms for item in predictions.predictions if item.latency_ms is not None]
    input_usage = [
        item.input_tokens for item in predictions.predictions if item.input_tokens is not None
    ]
    output_usage = [
        item.output_tokens for item in predictions.predictions if item.output_tokens is not None
    ]
    costs = [
        item.estimated_cost_usd
        for item in predictions.predictions
        if item.estimated_cost_usd is not None
    ]
    timestamp = evaluated_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("evaluated_at must be timezone-aware")

    return EvaluationReport(
        evaluator_version=EVALUATOR_VERSION,
        dataset_version=dataset.dataset_version,
        evaluation_timestamp=timestamp.astimezone(UTC),
        total_scenarios=total,
        successful_predictions=successful,
        failed_predictions=failed,
        failed_prediction_scenario_ids=failed_ids,
        missing_predictions=len(missing_ids),
        missing_prediction_scenario_ids=missing_ids,
        root_cause_accuracy=correct / total if total else None,
        top_k=top_k,
        top_k_accuracy=top_hits / total if total else None,
        evidence_precision=precision,
        evidence_recall=recall,
        evidence_f1=f1,
        abstention_rate=abstentions / total if total else None,
        average_latency_ms=sum(latency) / len(latency) if latency else None,
        p50_latency_ms=_percentile(latency, 0.5) if len(latency) >= 2 else None,
        p95_latency_ms=_percentile(latency, 0.95) if len(latency) >= 20 else None,
        total_input_tokens=sum(input_usage) if input_usage else None,
        total_output_tokens=sum(output_usage) if output_usage else None,
        total_tokens=(sum(input_usage) + sum(output_usage))
        if input_usage or output_usage
        else None,
        total_estimated_cost_usd=sum(costs) if costs else None,
    )
