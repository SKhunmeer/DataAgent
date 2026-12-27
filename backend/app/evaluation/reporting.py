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
            "Evidence precision/recall/F1: "
            f"{_percentage(report.evidence_precision)} / "
            f"{_percentage(report.evidence_recall)} / {_percentage(report.evidence_f1)}",
            f"Abstention rate: {_percentage(report.abstention_rate)}",
            f"Latency average/p50/p95 ms: {report.average_latency_ms} / "
            f"{report.p50_latency_ms} / {report.p95_latency_ms}",
            f"Tokens input/output/total: {report.total_input_tokens} / "
            f"{report.total_output_tokens} / {report.total_tokens}",
            f"Estimated cost USD: {report.total_estimated_cost_usd}",
            f"Evaluation timestamp: {report.evaluation_timestamp.isoformat()}",
        )
    )
