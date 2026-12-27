"""Human-readable rendering for machine-readable evaluation reports."""

from app.evaluation.schemas import EvaluationReport


def _percentage(value: float | None) -> str:
    return "not measured" if value is None else f"{value:.1%}"


def render_summary(report: EvaluationReport) -> str:
    return "\n".join(
        (
            "DataSentinel evaluation "
            f"{report.evaluator_version} / dataset {report.dataset_version}",
            f"Scenarios: {report.total_scenarios} | successful: {report.successful_predictions} "
            f"| failed: {report.failed_predictions} | missing: {report.missing_predictions}",
            f"Failed scenario IDs: {', '.join(report.failed_prediction_scenario_ids) or 'none'}",
            f"Missing scenario IDs: {', '.join(report.missing_prediction_scenario_ids) or 'none'}",
            f"Root-cause accuracy: {_percentage(report.root_cause_accuracy)}",
            f"Top-{report.top_k} accuracy: {_percentage(report.top_k_accuracy)}",
            f"Evidence citation validity: {_percentage(report.evidence_citation_validity)}",
            "Evidence precision/recall/F1: "
            f"{_percentage(report.evidence_precision)} / "
            f"{_percentage(report.evidence_recall)} / {_percentage(report.evidence_f1)}",
            f"Abstention rate: {_percentage(report.abstention_rate)}",
            f"Abstention accuracy: {_percentage(report.abstention_accuracy)}",
            "Failure localization / false attribution / downstream impact: "
            f"{_percentage(report.failure_localization_accuracy)} / "
            f"{_percentage(report.false_attribution_rate)} / "
            f"{_percentage(report.downstream_impact_accuracy)}",
            f"Latency average/p50/p95 ms: {report.average_latency_ms} / "
            f"{report.p50_latency_ms} / {report.p95_latency_ms}",
            f"Tokens input/output/total: {report.total_input_tokens} / "
            f"{report.total_output_tokens} / {report.total_tokens}",
            f"Estimated cost USD: {report.total_estimated_cost_usd}",
            "Unavailable metrics: "
            f"{', '.join(sorted(report.unavailable_metric_reasons)) or 'none'}",
            f"Scenario results: {len(report.scenario_results)}",
            f"Evaluation timestamp: {report.evaluation_timestamp.isoformat()}",
        )
    )
