"""Bounded RAG evaluation dataset loader and cross-reference validation."""

import json
from pathlib import Path

from pydantic import ValidationError

from app.rag.evaluation.schemas import RetrievalDataset
from app.security.redaction import redact_text


class RAGEvaluationDataError(ValueError):
    pass


def load_retrieval_dataset(path: str | Path) -> RetrievalDataset:
    source = Path(path)
    if source.stat().st_size > 10_000_000:
        raise RAGEvaluationDataError("RAG evaluation dataset exceeds size limit")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        dataset = RetrievalDataset.model_validate(raw)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        raise RAGEvaluationDataError("RAG evaluation dataset is invalid") from exc
    chunk_ids = [item.chunk_id for item in dataset.documents]
    query_ids = [item.query_id for item in dataset.queries]
    issues: list[str] = []
    if len(chunk_ids) != len(set(chunk_ids)):
        issues.append("duplicate chunk_id values")
    if len(query_ids) != len(set(query_ids)):
        issues.append("duplicate query_id values")
    known = set(chunk_ids)
    documents_by_chunk = {item.chunk_id: item for item in dataset.documents}
    for query in dataset.queries:
        expected = [item.chunk_id for item in query.relevant_chunks]
        if len(expected) != len(set(expected)):
            issues.append(f"{query.query_id}: duplicate relevant chunk IDs")
        if set(expected) - known:
            issues.append(f"{query.query_id}: relevant chunk IDs absent from corpus")
        if any(
            item.tenant_key != query.tenant_key
            for item in dataset.documents
            if item.chunk_id in expected
        ):
            issues.append(f"{query.query_id}: relevant chunk belongs to a different tenant")
        for item in query.relevant_chunks:
            document = documents_by_chunk.get(item.chunk_id)
            if document is None:
                continue
            if item.document_id is not None and item.document_id != document.document_id:
                issues.append(f"{query.query_id}: relevant chunk document_id does not match corpus")
            if dataset.dataset_version in {"rag-v4", "rag-v5"}:
                if item.document_id is None:
                    issues.append(f"{query.query_id}: relevant chunk requires document_id")
                if not item.rationale:
                    issues.append(f"{query.query_id}: relevant chunk requires rationale")
        if dataset.dataset_version in {"rag-v4", "rag-v5"} and query.split not in {
            "dev",
            "heldout",
        }:
            issues.append(f"{query.query_id}: query requires a dev or heldout split")
        if redact_text(query.query, max_length=len(query.query) + 1) != query.query:
            issues.append(f"{query.query_id}: credential-shaped query is not allowed")
    for document in dataset.documents:
        if redact_text(document.content, max_length=len(document.content) + 1) != document.content:
            issues.append(f"{document.chunk_id}: credential-shaped corpus content is not allowed")
    if issues:
        raise RAGEvaluationDataError(
            "RAG evaluation dataset validation failed: " + "; ".join(issues)
        )
    return dataset
