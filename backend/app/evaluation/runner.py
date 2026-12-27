"""Offline command-line evaluation runner; it never calls an AI provider."""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from app.evaluation.loader import (
    EvaluationDataError,
    load_dataset,
    load_predictions,
    validate_predictions,
)
from app.evaluation.metrics import evaluate_predictions
from app.evaluation.reporting import render_summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate saved investigation predictions offline."
    )
    parser.add_argument("--dataset", type=Path, required=True, help="Versioned dataset JSON path")
    parser.add_argument(
        "--predictions", type=Path, required=True, help="Versioned prediction JSON path"
    )
    parser.add_argument("--output", type=Path, required=True, help="JSON report output path")
    parser.add_argument("--top-k", type=int, default=3, help="Rank cutoff for top-k accuracy")
    parser.add_argument(
        "--evaluated-at",
        help="Optional timezone-aware ISO timestamp for reproducible reports",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        dataset = load_dataset(args.dataset)
        predictions = load_predictions(args.predictions)
        validate_predictions(dataset, predictions)
        evaluated_at = datetime.fromisoformat(args.evaluated_at) if args.evaluated_at else None
        report = evaluate_predictions(
            dataset, predictions, top_k=args.top_k, evaluated_at=evaluated_at
        )
        output = (
            json.dumps(report.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False)
            + "\n"
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
        print(render_summary(report))
        print(f"JSON report: {args.output}")
        return 0
    except (EvaluationDataError, ValueError, OSError) as exc:
        print(f"evaluation failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
