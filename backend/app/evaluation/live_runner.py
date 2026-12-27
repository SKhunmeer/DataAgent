"""CLI for preflight and real-provider evaluation of the synthetic v1 scenarios."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.evaluation.live import (
    EvaluationConfigurationError,
    check_provider_readiness,
    load_live_dataset,
    predictions_from_live_report,
    render_live_summary,
    run_live_evaluation,
    serialize_live_report,
)
from app.evaluation.loader import EvaluationDataError


def _default_dataset_path() -> Path:
    return Path(__file__).resolve().parents[3] / "evals" / "datasets" / "v1" / "scenarios.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the production LangGraph investigator on the synthetic evaluation dataset."
    )
    parser.add_argument("--dataset", type=Path, default=_default_dataset_path())
    parser.add_argument("--output", type=Path, help="Versioned live report JSON output")
    parser.add_argument("--summary", type=Path, help="Optional human-readable report output")
    parser.add_argument(
        "--predictions-output",
        type=Path,
        help="Optional prediction JSON output for the standalone offline evaluator",
    )
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--evaluated-at", help="Fixed timezone-aware ISO timestamp")
    parser.add_argument(
        "--preflight",
        action="store_true",
        help=(
            "Validate dataset and provider configuration without constructing a provider "
            "or calling a model"
        ),
    )
    return parser


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        dataset = load_live_dataset(args.dataset)
        settings = get_settings()
        readiness = check_provider_readiness(settings)
        if args.preflight:
            print(
                json.dumps(
                    {
                        "preflight_version": "live-evaluation-preflight-v1",
                        "dataset_version": dataset.dataset_version,
                        "scenario_count": len(dataset.scenarios),
                        "provider": readiness.provider,
                        "model_name": readiness.model_name,
                        "ready": readiness.ready,
                        "missing_settings": readiness.missing_settings,
                        "model_calls_made": 0,
                    },
                    sort_keys=True,
                    indent=2,
                )
            )
            return 0 if readiness.ready else 3
        if not readiness.ready:
            raise EvaluationConfigurationError(
                "provider_configuration_missing", readiness.missing_settings
            )
        if args.output is None:
            raise EvaluationDataError("--output is required unless --preflight is used.")
        evaluated_at = datetime.fromisoformat(args.evaluated_at) if args.evaluated_at else None
        report = asyncio.run(
            run_live_evaluation(
                dataset,
                settings=settings,
                execution_timestamp=evaluated_at,
                top_k=args.top_k,
            )
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialize_live_report(report), encoding="utf-8")
        prediction_path = args.predictions_output or args.output.with_name(
            f"{args.output.stem}.predictions.json"
        )
        _write_json(prediction_path, predictions_from_live_report(report).model_dump(mode="json"))
        summary = render_live_summary(report)
        if args.summary:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(summary + "\n", encoding="utf-8")
        print(summary)
        print(f"Live report JSON: {args.output}")
        print(f"Prediction file: {prediction_path}")
        return 0
    except EvaluationConfigurationError as exc:
        suffix = (
            f" Missing configuration: {', '.join(exc.missing_settings)}."
            if exc.missing_settings
            else ""
        )
        print(f"live evaluation preflight failed: {exc.code}.{suffix}", file=sys.stderr)
        return 3
    except (EvaluationDataError, ValueError, OSError) as exc:
        print(f"live evaluation failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
