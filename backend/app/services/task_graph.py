from collections import defaultdict, deque
from collections.abc import Sequence

from app.errors import AppError

TaskNode = tuple[str, Sequence[str]]


def _validate(task_nodes: Sequence[TaskNode]) -> None:
    task_ids = [task_id for task_id, _ in task_nodes]
    if len(task_ids) != len(set(task_ids)):
        raise AppError(
            "Task identifiers must be unique within a pipeline.",
            code="duplicate_task_id",
            status_code=422,
        )
    known = set(task_ids)
    for task_id, depends_on in task_nodes:
        for dependency in depends_on:
            if dependency == task_id:
                raise AppError(
                    f"Task '{task_id}' cannot depend on itself.",
                    code="invalid_dependency",
                    status_code=422,
                )
            if dependency not in known:
                raise AppError(
                    f"Task '{task_id}' depends on unknown task '{dependency}'.",
                    code="invalid_dependency",
                    status_code=422,
                )


def topological_order(task_nodes: Sequence[TaskNode]) -> list[str]:
    """Validate the dependency graph and return a deterministic topological order."""
    _validate(task_nodes)
    order = [task_id for task_id, _ in task_nodes]
    indegree: dict[str, int] = {}
    dependents: dict[str, list[str]] = defaultdict(list)
    for task_id, depends_on in task_nodes:
        unique_deps = list(dict.fromkeys(depends_on))
        indegree[task_id] = len(unique_deps)
        for dependency in unique_deps:
            dependents[dependency].append(task_id)

    ready = deque(sorted(task_id for task_id in order if indegree[task_id] == 0))
    result: list[str] = []
    while ready:
        current = ready.popleft()
        result.append(current)
        newly_ready: list[str] = []
        for dependent in dependents[current]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                newly_ready.append(dependent)
        for dependent in sorted(newly_ready):
            ready.append(dependent)

    if len(result) != len(order):
        raise AppError(
            "Task dependencies contain a cycle.",
            code="dependency_cycle",
            status_code=422,
        )
    return result


def validate_task_definitions(tasks: Sequence[tuple[str, Sequence[str]]]) -> None:
    topological_order(tasks)
