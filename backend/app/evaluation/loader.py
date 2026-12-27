"""Safe JSON loading and structural validation for offline evaluation files."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.evaluation.schemas import (
    EvaluationDataset,
    EvaluationPrediction,
    EvaluationScenario,
    FailureCategory,
    PredictionFile,
)
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY, RootCauseTaxonomy
from app.security.redaction import contains_sensitive_key, redact_text

MAX_DATASET_BYTES = 20_000_000
MAX_PREDICTION_FILE_BYTES = 20_000_000


class EvaluationDataError(ValueError):
    """An actionable error in a dataset or prediction file."""


def _safe_validation_summary(exc: ValidationError) -> str:
    errors = exc.errors(include_url=False, include_input=False, include_context=False)
    return "\n".join(
        f"- {'.'.join(str(part) for part in item['loc'])}: {item['msg']} ({item['type']})"
        for item in errors
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EvaluationDataError(f"JSON object contains duplicate key {key!r}.")
        result[key] = value
    return result


def _read_json(path: Path, max_bytes: int) -> Any:
    try:
        size = path.stat().st_size
        if size > max_bytes:
            raise EvaluationDataError(f"{path}: file exceeds {max_bytes} byte limit.")
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvaluationDataError(f"Cannot read {path}: {exc.strerror or exc}.") from exc
    try:
        return json.loads(raw, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, EvaluationDataError) as exc:
        raise EvaluationDataError(f"Invalid JSON in {path}: {exc}") from exc


def _credential_path(value: Any, path: str = "root") -> str | None:
    if isinstance(value, dict):
        for key, item in value.items():
            if contains_sensitive_key(str(key)) or redact_text(
                str(key), max_length=len(str(key)) + 1
            ) != str(key):
                return f"{path}.{key}"
            found = _credential_path(item, f"{path}.{key}")
            if found:
                return found
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found = _credential_path(item, f"{path}[{index}]")
            if found:
                return found
    elif isinstance(value, str):
        if redact_text(value, max_length=len(value) + 1) != value:
            return path
    return None


def _context_component_ids(scenario: EvaluationScenario) -> set[str]:
    found: set[str] = set()

    def visit(value: Any, parent_key: str = "") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {
                    "task_id",
                    "component_id",
                    "pipeline_id",
                    "target_key",
                    "external_dag_id",
                    "id",
                } and isinstance(item, str):
                    found.add(item)
                visit(item, key)
        elif isinstance(value, list):
            for item in value:
                visit(item, parent_key)

    visit(scenario.model_visible_context())
    return found


def validate_dataset(
    dataset: EvaluationDataset,
    taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
) -> EvaluationDataset:
    """Validate cross-field integrity, model-input separation, and v1 coverage."""
    issues: list[str] = []
    scenario_ids = [scenario.scenario_id for scenario in dataset.scenarios]
    duplicates = sorted(item for item, count in Counter(scenario_ids).items() if count > 1)
    if duplicates:
        issues.append(f"duplicate scenario_id values: {', '.join(duplicates)}")

    required_categories = {item.value for item in FailureCategory}
    if dataset.dataset_version == "v1":
        if len(dataset.scenarios) != 10:
            issues.append(f"dataset v1 requires exactly 10 scenarios; got {len(dataset.scenarios)}")
        actual_categories = {scenario.failure_category.value for scenario in dataset.scenarios}
        missing = sorted(required_categories - actual_categories)
        if missing:
            issues.append(f"dataset v1 is missing failure categories: {', '.join(missing)}")
    if dataset.root_cause_taxonomy_version != taxonomy.version:
        issues.append(
            "dataset root_cause_taxonomy_version does not match the supplied taxonomy "
            f"({dataset.root_cause_taxonomy_version} != {taxonomy.version})"
        )
    taxonomy_ids = taxonomy.by_id()

    for scenario in dataset.scenarios:
        prefix = f"scenario {scenario.scenario_id}"
        if scenario.dataset_version != dataset.dataset_version:
            issues.append(
                f"{prefix} has dataset_version {scenario.dataset_version}; "
                f"expected {dataset.dataset_version}"
            )
        if scenario.root_cause_taxonomy_version != taxonomy.version:
            issues.append(f"{prefix} uses an unsupported root cause taxonomy version")
        primary_id = scenario.ground_truth.primary_root_cause_id or taxonomy.resolve_legacy(
            scenario.ground_truth.primary_root_cause
        )
        if primary_id not in taxonomy_ids:
            issues.append(f"{prefix} references an unknown primary root cause ID")
        elif taxonomy_ids[primary_id].category != scenario.failure_category.value:
            issues.append(f"{prefix} root cause category does not match failure_category")
        for root_cause_id in scenario.ground_truth.acceptable_root_cause_ids:
            if root_cause_id not in taxonomy_ids:
                issues.append(f"{prefix} references an unknown acceptable root cause ID")
        context_ids = [item.id for item in scenario.investigation_context.evidence_references]
        if len(context_ids) != len(set(context_ids)):
            issues.append(f"{prefix} has duplicate evidence reference IDs in its context")
        top_expected = scenario.expected_evidence_ids
        truth_expected = scenario.ground_truth.expected_evidence_ids
        if len(top_expected) != len(set(top_expected)):
            issues.append(f"{prefix} has duplicate expected_evidence_ids")
        if len(truth_expected) != len(set(truth_expected)):
            issues.append(f"{prefix} ground_truth has duplicate expected_evidence_ids")
        if set(top_expected) != set(truth_expected):
            issues.append(f"{prefix} expected_evidence_ids must match ground_truth evidence IDs")
        missing_evidence = sorted(str(item) for item in set(top_expected) - set(context_ids))
        if missing_evidence:
            issues.append(
                f"{prefix} expected evidence IDs absent from investigation_context: "
                f"{', '.join(missing_evidence)}"
            )
        for attribution in scenario.ground_truth.expected_evidence_attributions:
            if attribution.evidence_id not in context_ids:
                issues.append(f"{prefix} attribution references evidence absent from context")
            if attribution.root_cause_id not in taxonomy_ids:
                issues.append(f"{prefix} attribution references an unknown root cause ID")
        attribution_keys = [
            (item.root_cause_id, item.evidence_id, item.relationship)
            for item in scenario.ground_truth.expected_evidence_attributions
        ]
        if len(attribution_keys) != len(set(attribution_keys)):
            issues.append(f"{prefix} has duplicate expected evidence attributions")
        component_ids = _context_component_ids(scenario)
        localization = scenario.ground_truth.failure_localization
        if localization is not None and localization.component_id not in component_ids:
            issues.append(f"{prefix} failure localization target is absent from context")
        for component_id in scenario.ground_truth.known_healthy_component_ids:
            if component_id not in component_ids:
                issues.append(f"{prefix} healthy component is absent from context")
        impact = scenario.ground_truth.downstream_impact
        if impact.status == "known":
            lineage_text = json.dumps(
                scenario.investigation_context.lineage_context.model_dump(), sort_keys=True
            )
            if any(target not in lineage_text for target in impact.affected_targets):
                issues.append(f"{prefix} known downstream impact is absent from lineage context")
        elif impact.status == "no_impact":
            lineage_items = scenario.investigation_context.lineage_context.items
            if not any(
                isinstance(item.get("data"), dict)
                and item["data"].get("impact_assessment_complete") is True
                for item in lineage_items
            ):
                issues.append(
                    f"{prefix} labels no downstream impact without a completed lineage assessment"
                )
        visible = json.dumps(scenario.model_visible_context(), sort_keys=True).casefold()
        labels = [
            ("primary_root_cause_label", scenario.ground_truth.primary_root_cause_label),
            ("primary_root_cause_id", scenario.ground_truth.primary_root_cause_id),
            ("legacy_primary_root_cause", scenario.ground_truth.primary_root_cause),
            ("explanation", scenario.ground_truth.explanation),
            *[
                ("acceptable_root_cause_label", item)
                for item in scenario.ground_truth.acceptable_root_causes
            ],
        ]
        for label_name, label in ((name, value) for name, value in labels if value):
            if label.casefold() in visible:
                issues.append(
                    f"{prefix} leaks ground_truth {label_name} into investigation_context"
                )
        raw_scenario = scenario.model_dump(mode="json")
        credential_path = _credential_path(raw_scenario)
        if credential_path:
            issues.append(f"{prefix} contains credential-shaped content at {credential_path}")

    if issues:
        raise EvaluationDataError("Dataset validation failed:\n- " + "\n- ".join(issues))
    return dataset


def load_dataset(
    path: str | Path,
    taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
) -> EvaluationDataset:
    source = Path(path)
    raw = _read_json(source, MAX_DATASET_BYTES)
    try:
        dataset = EvaluationDataset.model_validate(raw)
    except ValidationError as exc:
        raise EvaluationDataError(
            f"Dataset schema validation failed for {source}:\n{_safe_validation_summary(exc)}"
        ) from exc
    return validate_dataset(dataset, taxonomy)


def load_predictions(path: str | Path) -> PredictionFile:
    source = Path(path)
    raw = _read_json(source, MAX_PREDICTION_FILE_BYTES)
    try:
        return PredictionFile.model_validate(raw)
    except ValidationError as exc:
        raise EvaluationDataError(
            f"Prediction schema validation failed for {source}:\n{_safe_validation_summary(exc)}"
        ) from exc


def validate_predictions(
    dataset: EvaluationDataset,
    predictions: PredictionFile,
    taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
) -> None:
    if predictions.dataset_version != dataset.dataset_version:
        raise EvaluationDataError(
            "Prediction dataset_version does not match the loaded dataset "
            f"({predictions.dataset_version} != {dataset.dataset_version})."
        )
    if predictions.root_cause_taxonomy_version != taxonomy.version:
        raise EvaluationDataError("Prediction root cause taxonomy version does not match.")
    scenario_ids = {scenario.scenario_id for scenario in dataset.scenarios}
    received = [item.scenario_id for item in predictions.predictions]
    duplicates = sorted(item for item, count in Counter(received).items() if count > 1)
    unknown = sorted(set(received) - scenario_ids)
    issues = []
    if duplicates:
        issues.append(f"duplicate prediction scenario IDs: {', '.join(duplicates)}")
    if unknown:
        issues.append(f"predictions reference unknown scenarios: {', '.join(unknown)}")
    if issues:
        raise EvaluationDataError("Prediction validation failed:\n- " + "\n- ".join(issues))


def validate_prediction_claims(
    scenario: EvaluationScenario,
    prediction: EvaluationPrediction,
    taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
) -> list[str]:
    """Return safe deterministic issues for citations and structured claim references."""
    issues: list[str] = []
    evidence_ids = {item.id for item in scenario.investigation_context.evidence_references}
    cause_ids = taxonomy.by_id()
    ranked_ids = {
        item.root_cause_id or taxonomy.resolve_legacy(item.root_cause)
        for item in prediction.ranked_root_causes
    }
    predicted_id = prediction.predicted_root_cause_id or taxonomy.resolve_legacy(
        prediction.predicted_root_cause
    )
    if prediction.predicted_root_cause_id and prediction.predicted_root_cause_id not in cause_ids:
        issues.append("unknown predicted root cause ID")
    if (
        prediction.predicted_root_cause
        and taxonomy.resolve_legacy(prediction.predicted_root_cause) is None
    ):
        issues.append("unknown legacy predicted root cause")
    for item in prediction.ranked_root_causes:
        root_cause_id = item.root_cause_id or taxonomy.resolve_legacy(item.root_cause)
        if root_cause_id not in cause_ids:
            issues.append("unknown ranked root cause ID")
    ranked_equivalents = {
        equivalent
        for root_cause_id in ranked_ids
        if root_cause_id
        for equivalent in taxonomy.approved_equivalents(root_cause_id)
    }
    if (
        not prediction.abstained
        and predicted_id is not None
        and predicted_id not in ranked_equivalents
    ):
        issues.append("primary root cause is absent from ranked hypotheses")
    for evidence_id in prediction.cited_evidence_ids:
        if evidence_id not in evidence_ids:
            issues.append("prediction cites evidence absent from context")
    for claim in prediction.claims:
        if claim.root_cause_id not in cause_ids:
            issues.append("claim references an unknown root cause ID")
        claim_equivalents = taxonomy.approved_equivalents(claim.root_cause_id)
        if not claim_equivalents.intersection(ranked_equivalents):
            issues.append("claim root cause is absent from ranked hypotheses")
        if not claim.cited_evidence_ids:
            issues.append("claim has no evidence citations")
        for evidence_id in claim.cited_evidence_ids:
            if evidence_id not in evidence_ids:
                issues.append("claim cites evidence absent from context")
        if claim.reasoning.casefold() == scenario.ground_truth.explanation.casefold():
            issues.append("claim contains ground-truth explanation")
    return sorted(set(issues))
