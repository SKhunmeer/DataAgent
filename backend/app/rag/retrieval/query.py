"""Conservative query normalization and technical-identifier preserving expansion."""

import re
from dataclasses import dataclass

_IDENTIFIER = re.compile(
    r"(?i:\bSQLSTATE\s+\d{5}\b)|"
    r"\b[A-Za-z_][A-Za-z0-9_$-]*(?:\.[A-Za-z_][A-Za-z0-9_$-]*)+\b|"
    r"\b[A-Z][A-Z0-9_]{2,}\b|"
    r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b|"
    r"\b\d{4,}\b"
)
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class TransformedQuery:
    original: str
    normalized: str
    technical_identifiers: tuple[str, ...]
    variants: tuple[str, ...]


class ConservativeQueryTransformer:
    """Normalize only; variants quote identifiers and add no inferred incident facts."""

    def transform(self, query: str, *, max_variants: int = 8) -> TransformedQuery:
        normalized = _SPACE.sub(" ", query).strip()
        if not normalized:
            raise ValueError("retrieval query must not be blank")
        identifiers = tuple(
            dict.fromkeys(match.group(0) for match in _IDENTIFIER.finditer(normalized))
        )
        variants = [normalized]
        for identifier in identifiers:
            variant = f'"{identifier}"'
            if variant not in variants:
                variants.append(variant)
            if len(variants) >= max_variants:
                break
        return TransformedQuery(query, normalized, identifiers, tuple(variants))
