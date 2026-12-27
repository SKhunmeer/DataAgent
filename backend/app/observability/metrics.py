import threading
from collections import defaultdict


class MetricsRegistry:
    """Small in-process Prometheus-style counter registry (no external dependency)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

    def incr(self, name: str, amount: float = 1.0, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._counters[key] += amount

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            items = sorted(self._counters.items())
        for (name, labels), value in items:
            if labels:
                label_text = ",".join(f'{key}="{val}"' for key, val in labels)
                lines.append(f"{name}{{{label_text}}} {value:g}")
            else:
                lines.append(f"{name} {value:g}")
        return "\n".join(lines) + ("\n" if lines else "")


metrics = MetricsRegistry()
