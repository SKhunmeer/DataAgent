import re
import threading
from collections import defaultdict

_METRIC_NAME = re.compile(r"^[A-Za-z_:][A-Za-z0-9_:]*$")
_LABEL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SAFE_LABEL_VALUE = re.compile(r"[^A-Za-z0-9_.:/-]")
_MAX_LABEL_VALUE_LENGTH = 64
_MAX_LABELS = 8
_UNKNOWN_LABEL_VALUE = "other"


def _safe_label_value(value: object) -> str:
    """Sanitize and bound a label value to prevent metric injection or unbounded cardinality."""
    text = _SAFE_LABEL_VALUE.sub("_", str(value))[:_MAX_LABEL_VALUE_LENGTH].strip("_")
    return text or _UNKNOWN_LABEL_VALUE


class MetricsRegistry:
    """Small in-process Prometheus-style counter registry (no external dependency).

    Metric names are fixed in code; label values are sanitized and bounded because some
    originate from request data (for example incident source strings).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

    def incr(self, name: str, amount: float = 1.0, **labels: str) -> None:
        if not _METRIC_NAME.fullmatch(name):
            raise ValueError(f"Invalid metric name: {name!r}")
        safe_labels = tuple(
            sorted(
                (key, _safe_label_value(value))
                for key, value in list(labels.items())[:_MAX_LABELS]
                if _LABEL_NAME.fullmatch(key)
            )
        )
        key = (name, safe_labels)
        with self._lock:
            self._counters[key] += amount
            # Cap total series to prevent unbounded memory growth in long-lived processes.
            if len(self._counters) > 2_000:
                # Oldest series first (dicts preserve insertion order).
                for stale_key in list(self._counters)[:200]:
                    del self._counters[stale_key]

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
