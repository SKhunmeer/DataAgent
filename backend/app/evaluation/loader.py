"""Safe JSON loading and structural validation for offline evaluation files."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.evaluation.schemas import EvaluationDataset, FailureCategory, PredictionFile
from app.services.incidents import _SECRET_KEY_PATTERN, _redact_text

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
            if _SECRET_KEY_PATTERN.search(str(key)) or _redact_text(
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
        if _redact_text(value, max_length=len(value) + 1) != value:
            return path
    return None


def validate_dataset(dataset: EvaluationDataset) -> EvaluationDataset:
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

    for scenario in dataset.scenarios:
        prefix = f"scenario {scenario.scenario_id}"
        if scenario.dataset_version != dataset.dataset_version:
            issues.append(
                f"{prefix} has dataset_version {scenario.dataset_version}; "
                f"expected {dataset.dataset_version}"
            )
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
        visible = json.dumps(scenario.model_visible_context(), sort_keys=True).casefold()
        for label_name, label in (
            ("primary_root_cause", scenario.ground_truth.primary_root_cause),
            ("explanation", scenario.ground_truth.explanation),
            *[
                ("acceptable_root_cause", item)
                for item in scenario.ground_truth.acceptable_root_causes
            ],
        ):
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


def load_dataset(path: str | Path) -> EvaluationDataset:
    source = Path(path)
    raw = _read_json(source, MAX_DATASET_BYTES)
    try:
        dataset = EvaluationDataset.model_validate(raw)
    except ValidationError as exc:
        raise EvaluationDataError(
            f"Dataset schema validation failed for {source}:\n{_safe_validation_summary(exc)}"
        ) from exc
    return validate_dataset(dataset)


def load_predictions(path: str | Path) -> PredictionFile:
    source = Path(path)
    raw = _read_json(source, MAX_PREDICTION_FILE_BYTES)
    try:
        return PredictionFile.model_validate(raw)
    except ValidationError as exc:
        raise EvaluationDataError(
            f"Prediction schema validation failed for {source}:\n{_safe_validation_summary(exc)}"
        ) from exc


def validate_predictions(dataset: EvaluationDataset, predictions: PredictionFile) -> None:
    if predictions.dataset_version != dataset.dataset_version:
        raise EvaluationDataError(
            "Prediction dataset_version does not match the loaded dataset "
            f"({predictions.dataset_version} != {dataset.dataset_version})."
        )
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
