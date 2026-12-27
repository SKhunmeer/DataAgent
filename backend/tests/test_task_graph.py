import pytest

from app.errors import AppError
from app.services.task_graph import topological_order, validate_task_definitions


def test_topological_order_is_deterministic() -> None:
    tasks = [
        ("transform", ["extract"]),
        ("load", ["transform"]),
        ("extract", []),
        ("quality_check", ["extract"]),
    ]
    assert topological_order(tasks) == ["extract", "quality_check", "transform", "load"]


def test_duplicate_dependency_is_counted_once() -> None:
    tasks = [("extract", []), ("load", ["extract", "extract"])]
    assert topological_order(tasks) == ["extract", "load"]


@pytest.mark.parametrize(
    ("tasks", "code"),
    [
        ([("a", []), ("a", [])], "duplicate_task_id"),
        ([("a", ["a"])], "invalid_dependency"),
        ([("a", ["missing"])], "invalid_dependency"),
        ([("a", ["b"]), ("b", ["a"])], "dependency_cycle"),
    ],
)
def test_invalid_task_graphs_are_rejected(
    tasks: list[tuple[str, list[str]]], code: str
) -> None:
    with pytest.raises(AppError) as exc_info:
        validate_task_definitions(tasks)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == code
