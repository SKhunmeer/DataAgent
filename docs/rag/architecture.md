# DataSentinel RAG architecture

DataSentinel RAG is an optional historical-knowledge subsystem under
`backend/app/rag/`. It supplements current incident evidence with separately
labelled runbooks, architecture notes, historical incident material, schemas,
contracts, transformation documentation, lineage documentation and
troubleshooting guides. Retrieved material is untrusted historical context. It
is never represented as direct proof about the current run.

## Components

- `ingestion/` validates bounded source documents, redacts common credentials,
  normalizes text, parses Markdown/HTML/SQL/JSON-like schema documents, and
  computes content and metadata hashes. Ingestion is idempotent for identical
  content, metadata and embedding configuration. Changed input is versioned;
  replacement occurs transactionally. A failed re-index records an error while
  retaining the last known-good version and its searchable chunks.
- `ingestion/chunking/` keeps heading/section-aware parent chunks and smaller
  child chunks. Recursive overlap splitting is used within sections, while SQL,
  code and schema sections retain their type. An optional semantic chunker is
  injectable and is not required for offline use.
- `embeddings/` defines batch/query contracts and validates count, dimension,
  finiteness and vector values. The OpenAI-compatible adapter uses existing
  `OPENAI_API_KEY`, `OPENAI_BASE_URL` and RAG model settings. It has bounded
  retries and timeouts. The deterministic hash embedder is explicitly for
  tests and the offline fixture evaluator; it is not a production fallback.
- `indexing/` stores tenant-owned document/chunk versions in PostgreSQL and
  applies organization and access-role filters in repository queries. Owners
  see all tenant documents consistently in API and retrieval paths. Migration
  `e9f0a1b2c3d4` adds a dense-scan composite index and backfills metadata
  identifiers into existing search vectors.
- `retrieval/` provides bounded exact cosine dense ranking, PostgreSQL full-text
  sparse ranking, weighted reciprocal-rank fusion, conservative query
  normalization/identifier-preserving variants, an optional HTTP reranker,
  duplicate suppression, MMR and parent-context expansion.
- `service.py` joins retrieval to the existing investigation API. RAG is off by
  default. When enabled, failures fall back to the existing live-evidence-only
  investigation path. Retrieved citations and claims remain separate from live
  incident evidence in the investigation result.

## Storage and indexing decision

The configured PostgreSQL instance was checked and did not have the `vector`
extension installed. `RAG_VECTOR_BACKEND` accepts `auto|jsonb|pgvector` as a
reserved setting, but only the JSONB scan implementation exists today; setting
`pgvector` does not change the query path and is not a supported backend yet.
Vectors are therefore stored as JSONB. Exact cosine
ranking uses tenant-filtered, keyset-paged batches and retains only the best
candidates in application memory. Memory use is bounded by the batch size and
candidate count, but CPU and database I/O remain O(N); this fallback is safer
than loading the whole corpus or silently stopping at a fixed row cap, but is
not the right scaling path for a large corpus. PostgreSQL full-text search uses
a `tsvector` column with a GIN index and is available without embedding
credentials. Before scaling dense retrieval, install and verify pgvector in
the target PostgreSQL environment, add a dimension-specific vector index and
query implementation, and migrate/re-index existing vectors. No approximate
index is claimed or configured here.

## Retrieval and context policy

Sparse retrieval is important for SQLSTATEs, table/column names, pipeline names
and exact identifiers. Document metadata identifiers (`pipeline_identifier`,
`dataset_identifier`, `schema_identifier`) are included in the full-text search
vector and identifier boost. Dense and sparse rankings are combined with
reciprocal rank fusion when an embedder is configured; tied fusion ranks prefer
stronger sparse evidence, then dense evidence, then a stable chunk ID.

Every strategy applies configurable relevance floors (`RAG_MIN_DENSE_SCORE`,
`RAG_STRONG_DENSE_SCORE`, `RAG_MIN_SPARSE_SCORE`, `RAG_STRONG_SPARSE_SCORE`,
`RAG_MIN_SPARSE_COVERAGE`). A candidate passes when either signal clears its
calibrated floor: dense at `min_dense_score`, or sparse at `min_sparse_score`
with coverage (or an exact identifier boost at `strong_sparse_score`). Hybrid
therefore preserves dense-only semantic matches that dense retrieval accepts,
as well as sparse-only matches. Candidates below the floors are dropped before
reranking/MMR, and the trace reports `relevance_filtered_count` and
`executed_components`.
PostgreSQL `ts_rank_cd` with the `simple` configuration gives about `0.1` per
matched query term, so the sparse floor defaults to `0.10`. Exact technical
identifier boosts add `1.0` per matched identifier and pass at
`strong_sparse_score` (`1.0`). Because a single common word overlap also scores
`0.10`, ordinary natural-language matches must also cover at least
`min_sparse_coverage` (`0.30`) of the non-stopword query terms. The dense
defaults are calibrated against the deterministic fixture embedder and must be
recalibrated for a live embedding model.

Reranking is optional and requires an explicitly configured compatible endpoint.
`hybrid_reranked` invokes reranking; `hybrid_mmr` invokes MMR; and
`hybrid_reranked_mmr` invokes both in that order. Legacy `mmr` maps to
`hybrid_mmr`. MMR reduces near-duplicates while retaining source provenance.
Exact duplicate hashes and near-duplicate text
(token Jaccard at `min(RAG_DUPLICATE_SIMILARITY_THRESHOLD, 0.85)`) are suppressed
before parent-context expansion. Parent context is fetched in a batch. Context
budgeting uses a conservative character-to-token estimate; it is not
tokenizer-exact.

Every result has an opaque `rk_` evidence handle and document reference,
version, chunk reference, source type, section/location, retrieval method,
ranking information and retrieval timestamp. The database identifiers remain
in backend provenance and the model sees only the projected safe fields and
opaque handles. Historical knowledge is marked as historical and cannot
replace the live evidence path. Investigation results include a deterministic
`grounding_status` (`supported`, `partially_supported`, `insufficient_evidence`,
`retrieval_failed`, `generation_failed`). A primary hypothesis supported only by
historical knowledge is marked `partially_supported` and gets an explicit
limitation. Prompt blocks escape `<` and `>` in untrusted JSON so retrieved
content cannot close its delimiter block.

## Tenant and content security

Every retrieval SQL query constrains both document and chunk organization IDs,
current document version and ready status. Optional role filters are enforced
in SQL. Source content is treated as untrusted; parser redaction removes common
credential-shaped values, and prompts label retrieved content as untrusted
historical reference material. Retrieved SQL, shell and code are never
executed. Pattern redaction is best-effort and cannot detect every secret
format. Logs include bounded categories and counts, not raw content or keys.

## Configuration

The feature remains disabled unless `RAG_ENABLED=true`. Sparse retrieval can
run without an embedding provider. Dense/hybrid retrieval needs the existing
OpenAI-compatible key and model settings:

```dotenv
RAG_ENABLED=true
OPENAI_API_KEY=<configure locally; do not commit>
RAG_EMBEDDING_MODEL=<provider-supported embedding model>
RAG_EMBEDDING_DIMENSIONS=1536
```

The embedding dimension must match the selected model's output and the
configured index. Optional reranking uses `RAG_RERANKER_ENABLED`,
`RAG_RERANKER_URL`, `RAG_RERANKER_API_KEY`, `RAG_RERANKER_MODEL`, and timeout
settings. No credentials were added or used for this milestone. The provider
adapter was not live-tested.

## Evaluation

See [evaluation methodology](evaluation.md). The dedicated package and CLI are
under `backend/app/rag/evaluation/`. The current `rag-v5` synthetic benchmark
has 163 queries (115 development, 48 held-out), 99 documents and 187
rationale-backed labels. It compares six strategies (`dense`, `sparse`,
`hybrid`, `hybrid_reranked`, `hybrid_mmr`, `hybrid_reranked_mmr`) through the
PostgreSQL production path with deterministic test vectors and a local
deterministic reranker, and records per-query component traces. Its output is a
reproducible test of the implementation against the fixture labels; it is not
evidence of live embedding quality, production retrieval quality or AI
diagnosis accuracy.

## Limitations and follow-up

- Dense retrieval is exact, paged O(N) scanning until pgvector is installed
  and indexed.
- Reranker interoperability depends on a provider implementing the documented
  compatible HTTP request/response shape; it has not been called here.
- Semantic chunking is an optional injected strategy, not configured for
  production.
- Token budgeting is approximate.
- Pattern-based redaction and prompt-injection safeguards are not complete
  defenses.
- The synthetic corpus is small, curated and not representative of production
  knowledge or tenant distributions.
- No live embeddings, reranking or LLM calls were made.
