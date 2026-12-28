"""Heading-aware parent-child chunking with specialized technical boundaries."""

import hashlib
import re
from collections.abc import Iterable

from app.rag.config import RAGConfig
from app.rag.schemas import ChunkDraft, DocumentSection, ParsedDocument


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _split_unit(text: str, kind: str) -> list[str]:
    if kind == "sql":
        statements = [part.strip() for part in re.split(r"(?<=;)\s*", text) if part.strip()]
        return statements or [text]
    if kind == "code":
        lines = text.splitlines()
        groups: list[str] = []
        current: list[str] = []
        for line in lines:
            if (
                current
                and line
                and not line[:1].isspace()
                and re.match(
                    r"(?:def |async def |class |function |export |CREATE |ALTER |WITH )", line
                )
            ):
                groups.append("\n".join(current))
                current = []
            current.append(line)
        if current:
            groups.append("\n".join(current))
        return groups
    blocks = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    return blocks or [text]


def recursive_split(text: str, *, max_chars: int, overlap: int, kind: str) -> list[str]:
    if max_chars <= overlap:
        raise ValueError("chunk size must exceed overlap")
    units = _split_unit(text, kind)
    chunks: list[str] = []
    current = ""
    for unit in units:
        if len(unit) > max_chars:
            if current:
                chunks.append(current.strip())
                current = ""
            separator = "\n" if kind in {"code", "sql", "schema", "structured"} else " "
            start = 0
            while start < len(unit):
                end = min(len(unit), start + max_chars)
                if end < len(unit):
                    boundary = unit.rfind(separator, start, end)
                    if boundary > start + max_chars // 2:
                        end = boundary
                piece = unit[start:end].strip()
                if piece:
                    chunks.append(piece)
                if end >= len(unit):
                    break
                start = max(start + 1, end - overlap)
            continue
        candidate = f"{current}\n\n{unit}" if current else unit
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current.strip())
            available_overlap = max(0, max_chars - len(unit) - 2)
            tail_length = min(overlap, available_overlap) if overlap and available_overlap else 0
            tail = current[-tail_length:] if tail_length else ""
            current = f"{tail}\n\n{unit}".strip() if tail else unit
        else:
            current = unit
    if current.strip():
        chunks.append(current.strip())
    return chunks


class StructureAwareChunker:
    def __init__(self, config: RAGConfig | None = None) -> None:
        self.config = config or RAGConfig()

    def chunk(self, document: ParsedDocument) -> list[ChunkDraft]:
        results: list[ChunkDraft] = []
        for section_index, section in enumerate(document.sections):
            results.extend(self._section_chunks(section, section_index, document))
        for index, draft in enumerate(results):
            results[index] = draft.model_copy(update={"sequence": index})
        return results

    def _section_chunks(
        self, section: DocumentSection, section_index: int, document: ParsedDocument
    ) -> list[ChunkDraft]:
        parent_texts = recursive_split(
            section.text,
            max_chars=self.config.max_parent_chars,
            overlap=min(self.config.chunk_overlap_chars, self.config.max_parent_chars // 4),
            kind=section.content_kind,
        )
        results: list[ChunkDraft] = []
        for parent_index, parent_text in enumerate(parent_texts):
            parent_key = _digest(
                document.content_hash,
                "/".join(section.heading_path),
                str(section_index),
                str(parent_index),
            )
            results.append(
                ChunkDraft(
                    parent_key=parent_key,
                    child_key=parent_key,
                    sequence=0,
                    text=parent_text,
                    heading_path=section.heading_path,
                    location=section.location,
                    content_kind=section.content_kind,
                    metadata=document.metadata,
                    is_parent=True,
                )
            )
            children = recursive_split(
                parent_text,
                max_chars=self.config.max_chunk_chars,
                overlap=self.config.chunk_overlap_chars,
                kind=section.content_kind,
            )
            for child_index, child in enumerate(children):
                results.append(
                    ChunkDraft(
                        parent_key=parent_key,
                        child_key=_digest(parent_key, str(child_index), child),
                        sequence=0,
                        text=child,
                        heading_path=section.heading_path,
                        location=section.location,
                        content_kind=section.content_kind,
                        metadata=document.metadata,
                    )
                )
        return results


def deduplicate_chunks(
    chunks: Iterable[ChunkDraft], *, overlap_threshold: float = 0.94
) -> list[ChunkDraft]:
    """Suppress exact and near-contained repeated chunks deterministically."""
    kept: list[ChunkDraft] = []
    seen_hashes: set[str] = set()
    for chunk in chunks:
        digest = hashlib.sha256(chunk.text.casefold().encode()).hexdigest()
        if chunk.is_parent:
            kept.append(chunk)
            continue
        if digest in seen_hashes:
            continue
        duplicates = [
            item.text
            for item in kept
            if not item.is_parent and (chunk.text in item.text or item.text in chunk.text)
        ]
        if duplicates:
            if any(
                min(len(chunk.text), len(item)) / max(len(chunk.text), len(item))
                >= overlap_threshold
                for item in duplicates
            ):
                continue
        seen_hashes.add(digest)
        kept.append(chunk)
    return [item.model_copy(update={"sequence": index}) for index, item in enumerate(kept)]
