"""Pure deterministic scoring of diagnosis, evidence, localization, and uncertainty."""

from datetime import UTC, datetime
from math import floor
from uuid import UUID

from app.evaluation import EVALUATOR_VERSION
from app.evaluation.loader import (
    validate_dataset,
    validate_prediction_claims,
    validate_predictions,
)
from app.evaluation.schemas import (
    EvaluationDataset,
    EvaluationPrediction,
    EvaluationReport,
    EvaluationScenario,
    EvidenceAttributionResult,
    PredictionFile,
    RankedRootCause,
    ScenarioEvaluationResult,
)
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY, RootCauseTaxonomy


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _prediction_cause_id(
    prediction: EvaluationPrediction, taxonomy: RootCauseTaxonomy
) -> str | None:
    return prediction.predicted_root_cause_id or taxonomy.resolve_legacy(
        prediction.predicted_root_cause
    )


def _ranked_cause_id(value: RankedRootCause, taxonomy: RootCauseTaxonomy) -> str | None:
    return value.root_cause_id or taxonomy.resolve_legacy(value.root_cause)


def _expected_cause_id(scenario: EvaluationScenario, taxonomy: RootCauseTaxonomy) -> str | None:
    return scenario.ground_truth.primary_root_cause_id or taxonomy.resolve_legacy(
        scenario.ground_truth.primary_root_cause
    )


def _accepted_cause_ids(
    scenario: EvaluationScenario, taxonomy: RootCauseTaxonomy
) -> frozenset[str]:
    primary = _expected_cause_id(scenario, taxonomy)
    accepted = set(taxonomy.approved_equivalents(primary)) if primary else set()
    for root_cause_id in scenario.ground_truth.acceptable_root_cause_ids:
        accepted.update(taxonomy.approved_equivalents(root_cause_id))
    for legacy in scenario.ground_truth.acceptable_root_causes:
        resolved = taxonomy.resolve_legacy(legacy)
        if resolved:
            accepted.update(taxonomy.approved_equivalents(resolved))
    return frozenset(accepted)


def _expected_attribution_pairs(scenario: EvaluationScenario) -> set[tuple[str, UUID, str]]:
    return {
        (item.root_cause_id, item.evidence_id, item.relationship.value)
        for item in scenario.ground_truth.expected_evidence_attributions
    }


def _scenario_result(
    scenario: EvaluationScenario,
    prediction: EvaluationPrediction | None,
    taxonomy: RootCauseTaxonomy,
) -> tuple[ScenarioEvaluationResult, dict[str, int | float]]:
    expected_cause = _expected_cause_id(scenario, taxonomy)
    expected_equivalents = _accepted_cause_ids(scenario, taxonomy)
    expected_evidence = set(scenario.expected_evidence_ids)
    expected_pairs = _expected_attribution_pairs(scenario)
    status = "missing" if prediction is None else prediction.execution_status
    predicted_cause = _prediction_cause_id(prediction, taxonomy) if prediction else None
    successful = prediction is not None and prediction.execution_status == "success"
    root_correct = bool(
        successful and not prediction.abstained and predicted_cause in expected_equivalents
    )

    citation_ids: set[UUID] = set()
    claim_pairs: set[tuple[str, UUID, str]] = set()
    attribution_issues: list[str] = []
    if prediction is not None:
        citation_ids.update(prediction.cited_evidence_ids)
        for claim in prediction.claims:
            citation_ids.update(claim.cited_evidence_ids)
            claim_pairs.update(
                (claim.root_cause_id, evidence_id, claim.relationship.value)
                for evidence_id in claim.cited_evidence_ids
            )
        attribution_issues = validate_prediction_claims(scenario, prediction, taxonomy)

    context_evidence = {item.id for item in scenario.investigation_context.evidence_references}
    valid_citation_ids = citation_ids & context_evidence
    if successful:
        scored_evidence = set(prediction.cited_evidence_ids)
        for claim in prediction.claims:
            scored_evidence.update(claim.cited_evidence_ids)
        matched_evidence = scored_evidence & expected_evidence
        evidence_recall = (
            len(matched_evidence) / len(expected_evidence) if expected_evidence else 0.0
        )
    else:
        matched_evidence = set()
        evidence_recall = 0.0 if expected_evidence else None

    attribution_hits = 0
    for predicted_id, evidence_id, relationship in claim_pairs:
        matched = any(
            evidence_id == expected_evidence_id
            and relationship == expected_relationship
            and predicted_id in taxonomy.approved_equivalents(expected_id)
            for expected_id, expected_evidence_id, expected_relationship in expected_pairs
        )
        if successful and matched:
            attribution_hits += 1
    attr_precision = (
        attribution_hits / len(claim_pairs) if claim_pairs else (0.0 if expected_pairs else None)
    )
    attr_recall = attribution_hits / len(expected_pairs) if expected_pairs else None
    attr_f1 = (
        2 * attr_precision * attr_recall / (attr_precision + attr_recall)
        if attr_precision is not None and attr_recall is not None and attr_precision + attr_recall
        else (0.0 if expected_pairs and attr_precision is not None else None)
    )

    localization = scenario.ground_truth.failure_localization
    predicted_localization = prediction.failure_localization_id if prediction else None
    localization_correct = (
        bool(successful and predicted_localization == localization.component_id)
        if localization is not None
        else None
    )
    healthy = set(scenario.ground_truth.known_healthy_component_ids)
    attributed = set(prediction.attributed_component_ids) if prediction and successful else set()
    false_attributed = sorted(healthy & attributed)

    impact_expectation = scenario.ground_truth.downstream_impact
    impact_correct: bool | None = None
    if impact_expectation.status != "unknown":
        impact_correct = bool(
            successful
            and prediction.downstream_impact is not None
            and prediction.downstream_impact.status == impact_expectation.status
            and set(prediction.downstream_impact.affected_targets)
            == set(impact_expectation.affected_targets)
        )
    abstention_correct = (
        bool(successful and prediction.abstained == scenario.ground_truth.should_abstain)
        if scenario.ground_truth.should_abstain is not None
        else None
    )

    result = ScenarioEvaluationResult(
        scenario_id=scenario.scenario_id,
        execution_status=status,
        expected_root_cause_id=expected_cause,
        predicted_root_cause_id=predicted_cause,
        root_cause_correct=root_correct if expected_cause else None,
        evidence_citation_validity=(
            None
            if prediction is None
            else (len(valid_citation_ids) / len(citation_ids) if citation_ids else 0.0)
        ),
        evidence_coverage=evidence_recall,
        evidence_attribution_precision=attr_precision,
        evidence_attribution_recall=attr_recall,
        evidence_attribution_f1=attr_f1,
        prediction_validation_issues=attribution_issues,
        expected_evidence_attributions=[
            EvidenceAttributionResult(
                root_cause_id=root_cause_id,
                evidence_id=evidence_id,
                relationship=relationship,
            )
            for root_cause_id, evidence_id, relationship in sorted(
                expected_pairs, key=lambda item: (item[0], str(item[1]), item[2])
            )
        ],
        predicted_evidence_attributions=[
            EvidenceAttributionResult(
                root_cause_id=root_cause_id,
                evidence_id=evidence_id,
                relationship=relationship,
            )
            for root_cause_id, evidence_id, relationship in sorted(
                claim_pairs, key=lambda item: (item[0], str(item[1]), item[2])
            )
        ],
        expected_failure_localization_id=localization.component_id if localization else None,
        predicted_failure_localization_id=predicted_localization,
        failure_localization_correct=localization_correct,
        false_attributed_component_ids=false_attributed,
        expected_downstream_impact_status=impact_expectation.status,
        expected_downstream_impact_targets=impact_expectation.affected_targets,
        predicted_downstream_impact_status=(
            prediction.downstream_impact.status
            if prediction and prediction.downstream_impact
            else None
        ),
        predicted_downstream_impact_targets=(
            prediction.downstream_impact.affected_targets
            if prediction and prediction.downstream_impact
            else []
        ),
        downstream_impact_correct=impact_correct,
        abstention_correct=abstention_correct,
    )
    counts: dict[str, int | float] = {
        "root_correct": int(root_correct),
        "evidence_tp": len(matched_evidence),
        "evidence_expected": len(expected_evidence),
        "evidence_cited": len(citation_ids),
        "citation_valid": len(valid_citation_ids),
        "attr_tp": attribution_hits,
        "attr_expected": len(expected_pairs),
        "attr_predicted": len(claim_pairs),
        "localization_labeled": int(localization is not None),
        "localization_correct": int(localization_correct is True),
        "healthy_labeled": int(bool(healthy)),
        "healthy_attributions": len(attributed & healthy),
        "attribution_count": len(attributed) if healthy else 0,
        "impact_labeled": int(impact_expectation.status != "unknown"),
        "impact_correct": int(impact_correct is True),
        "abstention_labeled": int(scenario.ground_truth.should_abstain is not None),
        "abstention_correct": int(abstention_correct is True),
        "abstained": int(bool(successful and prediction.abstained)),
    }
    return result, counts


def evaluate_predictions(
    dataset: EvaluationDataset,
    predictions: PredictionFile,
    *,
    top_k: int = 3,
    evaluated_at: datetime | None = None,
    taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
) -> EvaluationReport:
    """Score IDs and evidence without model calls or semantic entailment judgments."""
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    validate_dataset(dataset, taxonomy)
    validate_predictions(dataset, predictions, taxonomy)
    by_scenario = {item.scenario_id: item for item in predictions.predictions}

    scenario_results: list[ScenarioEvaluationResult] = []
    sums: dict[str, int | float] = {}
    failed_ids: list[str] = []
    missing_ids: list[str] = []
    correct = 0
    top_hits = 0
    successful = 0
    failed = 0
    evidence_cited = 0
    evidence_tp = 0
    evidence_expected = 0
    valid_citations = 0
    citation_count = 0
    attr_tp = 0
    attr_predicted = 0
    attr_expected = 0
    for scenario in dataset.scenarios:
        prediction = by_scenario.get(scenario.scenario_id)
        result, counts = _scenario_result(scenario, prediction, taxonomy)
        scenario_results.append(result)
        for name, value in counts.items():
            sums[name] = sums.get(name, 0) + value
        evidence_cited += int(counts["evidence_cited"])
        evidence_tp += int(counts["evidence_tp"])
        evidence_expected += int(counts["evidence_expected"])
        valid_citations += int(counts["citation_valid"])
        if prediction is not None:
            citation_ids = set(prediction.cited_evidence_ids)
            citation_ids.update(
                evidence_id
                for claim in prediction.claims
                for evidence_id in claim.cited_evidence_ids
            )
            citation_count += len(citation_ids)
        attr_tp += int(counts["attr_tp"])
        attr_predicted += int(counts["attr_predicted"])
        attr_expected += int(counts["attr_expected"])
        if prediction is None:
            missing_ids.append(scenario.scenario_id)
            continue
        if prediction.execution_status == "failed":
            failed += 1
            failed_ids.append(scenario.scenario_id)
            continue
        successful += 1
        correct += int(result.root_cause_correct is True)
        if not prediction.abstained:
            accepted = _accepted_cause_ids(scenario, taxonomy)
            ranked_ids = [
                _ranked_cause_id(item, taxonomy)
                for item in sorted(prediction.ranked_root_causes, key=lambda item: item.rank)[
                    :top_k
                ]
            ]
            top_hits += int(any(item in accepted for item in ranked_ids))

    total = len(dataset.scenarios)
    precision = evidence_tp / evidence_cited if evidence_cited else 0.0
    recall = evidence_tp / evidence_expected if evidence_expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    attr_precision = (
        attr_tp / attr_predicted if attr_predicted else (0.0 if attr_expected else None)
    )
    attr_recall = attr_tp / attr_expected if attr_expected else None
    attr_f1 = (
        2 * attr_precision * attr_recall / (attr_precision + attr_recall)
        if attr_precision is not None and attr_recall is not None and attr_precision + attr_recall
        else (0.0 if attr_expected else None)
    )

    localization_labeled = int(sums.get("localization_labeled", 0))
    healthy_labeled = int(sums.get("healthy_labeled", 0))
    impact_labeled = int(sums.get("impact_labeled", 0))
    abstention_labeled = int(sums.get("abstention_labeled", 0))
    valid_citation_rate = (
        valid_citations / citation_count
        if citation_count
        else (0.0 if predictions.predictions else None)
    )
    localization_accuracy = (
        int(sums.get("localization_correct", 0)) / localization_labeled
        if localization_labeled
        else None
    )
    false_attribution_rate = (
        int(sums.get("healthy_attributions", 0)) / int(sums.get("attribution_count", 0))
        if healthy_labeled and int(sums.get("attribution_count", 0))
        else (0.0 if healthy_labeled else None)
    )
    impact_accuracy = (
        int(sums.get("impact_correct", 0)) / impact_labeled if impact_labeled else None
    )
    abstention_accuracy = (
        int(sums.get("abstention_correct", 0)) / abstention_labeled if abstention_labeled else None
    )

    latencies = [item.latency_ms for item in predictions.predictions if item.latency_ms is not None]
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
    unavailable: dict[str, str] = {}
    if not attr_expected:
        unavailable["evidence_attribution"] = (
            "Dataset has no labelled evidence attribution expectations."
        )
    if not localization_labeled:
        unavailable["failure_localization"] = (
            "Dataset has no labelled failure localization targets."
        )
    if not healthy_labeled:
        unavailable["false_attribution_rate"] = "Dataset has no labelled healthy components."
    if not impact_labeled:
        unavailable["downstream_impact"] = "All scenarios label downstream impact as unknown."
    if not abstention_labeled:
        unavailable["abstention_accuracy"] = "Dataset has no labelled abstention expectations."
    if not latencies:
        unavailable["latency"] = "Predictions supplied no latency measurements."
    if not input_usage and not output_usage:
        unavailable["token_usage"] = "Predictions supplied no token usage measurements."
    if not costs:
        unavailable["estimated_cost"] = "Predictions supplied no cost measurements."

    timestamp = evaluated_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("evaluated_at must be timezone-aware")
    return EvaluationReport(
        evaluator_version=EVALUATOR_VERSION,
        dataset_version=dataset.dataset_version,
        root_cause_taxonomy_version=dataset.root_cause_taxonomy_version,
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
        evidence_citation_validity=valid_citation_rate,
        evidence_attribution_precision=attr_precision,
        evidence_attribution_recall=attr_recall,
        evidence_attribution_f1=attr_f1,
        failure_localization_accuracy=localization_accuracy,
        false_attribution_rate=false_attribution_rate,
        downstream_impact_accuracy=impact_accuracy,
        abstention_rate=int(sums.get("abstained", 0)) / successful if successful else None,
        abstention_accuracy=abstention_accuracy,
        average_latency_ms=sum(latencies) / len(latencies) if latencies else None,
        p50_latency_ms=_percentile(latencies, 0.5) if len(latencies) >= 2 else None,
        p95_latency_ms=_percentile(latencies, 0.95) if len(latencies) >= 20 else None,
        total_input_tokens=sum(input_usage) if input_usage else None,
        total_output_tokens=sum(output_usage) if output_usage else None,
        total_tokens=(sum(input_usage) + sum(output_usage))
        if input_usage or output_usage
        else None,
        total_estimated_cost_usd=sum(costs) if costs else None,
        unavailable_metric_reasons=unavailable,
        scenario_results=scenario_results,
    )
