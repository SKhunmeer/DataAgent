"""Shared pattern-based credential redaction and bounded JSON sanitization."""

import json
import re
from typing import Any

_SECRET_NAMES = (
    r"password|passwd|secret|token|api[_-]?key|authorization|credential|private[_-]?key|"
    r"access[_-]?key|client[_-]?secret|connection[_-]?string"
)
SECRET_KEY_PATTERN = re.compile(rf"(?i)(?:{_SECRET_NAMES})")
_SECRET_VALUE_PATTERN = re.compile(
    rf"(?i)((?:[\"']?(?:{_SECRET_NAMES})[\"']?)\s*[:=]\s*)"
    r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\r\n,;}\]]+)"
)
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)
_URL_CREDENTIAL_PATTERN = re.compile(r"(?i)(://[^:/\s]+:)[^@/\s]+(@)")
_AWS_ACCESS_KEY_PATTERN = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_OPENAI_KEY_PATTERN = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")
DEFAULT_TEXT_LIMIT = 500
DEFAULT_JSON_LIMIT = 32_000


def contains_sensitive_key(value: str) -> bool:
    return bool(SECRET_KEY_PATTERN.search(value))


def redact_text(value: str, max_length: int = DEFAULT_TEXT_LIMIT) -> str:
    """Redact common credential patterns and safely truncate text.

    This is pattern-based detection and does not guarantee discovery of every secret.
    """
    redacted = _PRIVATE_KEY_PATTERN.sub("[REDACTED_PRIVATE_KEY]", value)
    redacted = _BEARER_PATTERN.sub(r"\1 [REDACTED]", redacted)
    redacted = _URL_CREDENTIAL_PATTERN.sub(r"\1[REDACTED]\2", redacted)
    redacted = _AWS_ACCESS_KEY_PATTERN.sub("[REDACTED_AWS_KEY]", redacted)
    redacted = _OPENAI_KEY_PATTERN.sub("[REDACTED_API_KEY]", redacted)
    redacted = _SECRET_VALUE_PATTERN.sub("[REDACTED]", redacted)
    if len(redacted) > max_length:
        return redacted[:max_length] + "…[truncated]"
    return redacted


def redact_json(value: Any, depth: int = 0) -> Any:
    """Return a JSON-compatible, recursively redacted and bounded value."""
    if depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:50]:
            if contains_sensitive_key(str(key)):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = redact_json(item, depth + 1)
        if len(value) > 50:
            result["_truncated_keys"] = len(value) - 50
        return result
    if isinstance(value, list):
        return [redact_json(item, depth + 1) for item in value[:50]]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))


def bounded_json(data: dict[str, Any], max_length: int = DEFAULT_JSON_LIMIT) -> dict[str, Any]:
    safe = redact_json(data)
    encoded = json.dumps(safe, sort_keys=True, separators=(",", ":"), default=str)
    if len(encoded) > max_length:
        safe = {"_truncated": True, "preview": encoded[: max_length // 2]}
    return safe
