"""Optional embedding-based sentence grouping with a structure-aware fallback."""

import re

from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.ingestion.chunking.structure import recursive_split
from app.rag.schemas import ChunkDraft, ParsedDocument


def _cosine(left: list[float], right: list[float]) -> float:
    numerator = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = sum(item * item for item in left) ** 0.5
    right_norm = sum(item * item for item in right) ** 0.5
    return numerator / (left_norm * right_norm) if left_norm and right_norm else 0.0


class SemanticChunker:
    """Optional strategy; callers choose it explicitly and provide an embedding adapter."""

    def __init__(
        self,
        provider: EmbeddingProvider,
        config: RAGConfig | None = None,
        similarity_threshold: float = 0.62,
    ) -> None:
        self.provider = provider
        self.config = config or RAGConfig()
        self.similarity_threshold = similarity_threshold

    async def chunk(self, document: ParsedDocument) -> list[ChunkDraft]:
        results: list[ChunkDraft] = []
        sequence = 0
        for section_index, section in enumerate(document.sections):
            sentences = [
                part.strip() for part in re.split(r"(?<=[.!?])\s+", section.text) if part.strip()
            ]
            if not sentences or section.content_kind != "prose":
                parts = recursive_split(
                    section.text,
                    max_chars=self.config.max_chunk_chars,
                    overlap=self.config.chunk_overlap_chars,
                    kind=section.content_kind,
                )
            else:
                vectors = (await self.provider.embed_documents(sentences)).vectors
                parts = []
                current: list[str] = []
                previous: list[float] | None = None
                size = 0
                for sentence, vector in zip(sentences, vectors, strict=True):
                    if current and (
                        size + len(sentence) > self.config.max_chunk_chars
                        or (
                            previous is not None
                            and _cosine(previous, vector) < self.similarity_threshold
                        )
                    ):
                        parts.append(" ".join(current))
                        current = []
                        size = 0
                    current.append(sentence)
                    size += len(sentence) + 1
                    previous = vector
                if current:
                    parts.append(" ".join(current))
            parent_key = f"semantic-{document.content_hash[:24]}-{section_index}"
            for part_index, part in enumerate(parts):
                results.append(
                    ChunkDraft(
                        parent_key=parent_key,
                        child_key=f"{parent_key}-{part_index}",
                        sequence=sequence,
                        text=part,
                        heading_path=section.heading_path,
                        location=section.location,
                        content_kind=section.content_kind,
                        metadata=document.metadata,
                    )
                )
                sequence += 1
        return results
