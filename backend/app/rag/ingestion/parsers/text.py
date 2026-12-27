"""Text normalization and lightweight structure-aware extraction."""

import hashlib
import json
import re
from html.parser import HTMLParser
from typing import Any

from app.rag.schemas import DocumentSection, KnowledgeDocumentInput, ParsedDocument
from app.security.redaction import redact_text

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_IDENTIFIER = re.compile(r"\b(?:[A-Za-z_][\w$]*\.)?[A-Za-z_][\w$]*\b")
_FENCE = re.compile(r"^\s*```\s*([\w+-]*)\s*$")


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() in {"script", "style", "noscript"}:
            self._ignored_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if data.strip() and not self._ignored_depth:
            self.parts.append(data)


def normalize_text(content: str) -> str:
    normalized = content.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    normalized = "\n".join(line.rstrip() for line in normalized.splitlines())
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    return redact_text(normalized, max_length=len(normalized) + 1)


def _sections(text: str, media_type: str) -> list[DocumentSection]:
    if media_type in {"text/html", "application/xhtml+xml"}:
        parser = _HTMLTextExtractor()
        parser.feed(text)
        text = "\n".join(parser.parts)
    if media_type in {"application/json", "application/schema+json"}:
        try:
            parsed = json.loads(text)
            text = json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=False)
            kind = "schema" if "schema" in media_type else "structured"
        except json.JSONDecodeError:
            kind = "structured"
        return [DocumentSection(heading_path=[], text=text, location="line:1", content_kind=kind)]

    if media_type in {"application/sql", "text/x-sql"}:
        return [DocumentSection(heading_path=[], text=text, location="line:1", content_kind="sql")]

    sections: list[DocumentSection] = []
    heading_stack: list[str] = []
    body: list[str] = []
    start_line = 1
    fence_language: str | None = None
    section_kind = "prose"

    def flush(end_line: int) -> None:
        nonlocal body, start_line
        value = "\n".join(body).strip()
        if value:
            sections.append(
                DocumentSection(
                    heading_path=heading_stack.copy(),
                    text=value,
                    location=f"lines:{start_line}-{max(start_line, end_line)}",
                    content_kind=section_kind,  # type: ignore[arg-type]
                )
            )
        body = []

    for line_number, line in enumerate(text.splitlines(), start=1):
        fence = _FENCE.match(line)
        if fence:
            if fence_language is None:
                flush(line_number - 1)
                fence_language = fence.group(1).casefold()
                section_kind = (
                    "sql" if fence_language in {"sql", "postgres", "postgresql"} else "code"
                )
                start_line = line_number + 1
            else:
                flush(line_number - 1)
                fence_language = None
                section_kind = "prose"
                start_line = line_number + 1
            continue
        if fence_language is None:
            heading = _HEADING.match(line)
            if heading:
                flush(line_number - 1)
                level = len(heading.group(1))
                heading_stack = heading_stack[: level - 1]
                heading_stack.append(heading.group(2).strip())
                start_line = line_number + 1
                continue
        body.append(line)
    flush(len(text.splitlines()))
    return sections or [DocumentSection(text=text, location="lines:1-1")]


def parse_document(
    document: KnowledgeDocumentInput,
    *,
    max_bytes: int = 2_000_000,
) -> ParsedDocument:
    encoded_size = len(document.content.encode("utf-8"))
    if encoded_size > max_bytes:
        raise ValueError("document exceeds configured byte limit")
    text = normalize_text(document.content)
    if not text:
        raise ValueError("document is empty after normalization")
    sections = _sections(text, document.media_type.casefold())
    identifiers = sorted(set(_IDENTIFIER.findall(text)))[:500]
    metadata: dict[str, Any] = {
        **document.metadata,
        "technical_identifiers": identifiers,
        "source_type": document.source_type,
    }
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return ParsedDocument(
        title=redact_text(document.title, 500),
        normalized_text=text,
        sections=sections,
        media_type=document.media_type,
        content_hash=content_hash,
        metadata=metadata,
    )
