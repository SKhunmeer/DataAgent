# DataAgent RAG evaluation report: `rag-v4` (100 queries)

## Scope and baseline

`rag-v4` is the expanded retrieval benchmark. It has **100 queries** and
**99 documents**. The original datasets are unchanged and remain separate
baselines:

| Dataset | Documents | Queries | Role |
|---|---:|---:|---|
| `rag-v1` | 22 | 11 | Original development baseline |
| `rag-v2` | 27 | 14 | Original 14-query baseline (`R@5 = 0.857`, `nDCG@5 = 0.818` for PostgreSQL sparse) |
| `rag-v3` | 20 | 13 | Earlier held-out set |
| `rag-v4` | 99 | 100 | Expanded benchmark with documented dev and held-out splits |

All `rag-v4` results below use the PostgreSQL production path with deterministic
test embedding and test reranking doubles. No paid LLM provider is used.
This measures retrieval only. It does not measure live embedding quality,
answer generation, or production generalization.

## Dataset summary

- **Validated queries:** 100 (all labels pass the loader checks).
- **Queries with labelled evidence:** 98.
- **Unanswerable queries with no labels:** 2 (`v4-amb-04`, `v4-amb-06`).
- **Relevant documents:** 98 of 99 documents have at least one label.
  `org-b-private-sql` is an unlabelled tenant-isolation distractor.
- **Relevance judgments:** 120: 95 grade 3, 8 grade 2, 17 grade 1.
- **Multi-label queries:** 22 (one or two labels each).
- **Splits:** 70 development queries and 30 held-out queries.
- **Cross-split leakage check:** no exact duplicate query text. All 70 × 30
  dev/held-out pairs have token Jaccard similarity below `0.45`.

### Category distribution

| Category | Dev | Held-out | Total |
|---|---:|---:|---:|
| SQL and database errors | 10 | 5 | 15 |
| Pipeline execution failures | 8 | 4 | 12 |
| Data quality violations | 9 | 3 | 12 |
| Infrastructure and connectivity | 9 | 3 | 12 |
| Schema and migration problems | 7 | 3 | 10 |
| Worker and job-processing failures | 7 | 3 | 10 |
| Authentication and permissions | 5 | 3 | 8 |
| Configuration and environment errors | 6 | 2 | 8 |
| Performance and timeout problems | 5 | 2 | 7 |
| Ambiguous and insufficient-evidence queries | 4 | 2 | 6 |
| **Total** | **70** | **30** | **100** |

## Construction and labelling methodology

1. I wrote a synthetic corpus of 99 technical documents: runbooks, architecture
   notes, schema documentation, data contracts, transformation documentation
   and troubleshooting guides. The corpus covers 10 incident categories, two
   tenants, distractors, prompt-injection text and one long document
   (`sql-lock-guide-long`, 2,625 characters, with `SQLSTATE 55P03` after
   character 2,000 to require parent-context expansion).
2. Each query has a unique `query_id`, a category, a tenant, optional technical
   identifiers, and an explicit `insufficient_knowledge` flag. Queries include
   exact SQLSTATE codes, PostgreSQL errors, missing objects, constraints,
   connection failures, migration failures, ETL failures, null/duplicate/type
   problems, worker/lease/Redis issues, auth/permission errors, configuration
   mistakes, slow queries, OOM errors, multi-symptom questions, similar-looking
   root causes, parent-context questions and vague descriptions.
3. Every non-empty label records `chunk_id`, `document_id`, `relevance_grade`
   and a short `rationale`:
   - **3:** directly relevant and contains the key evidence.
   - **2:** strongly relevant and gives useful supporting context.
   - **1:** partially relevant background.
   - **0:** irrelevant (never listed).
4. The two unanswerable queries have no labels. They test false-positive
   retrieval, not recall.
5. The dev/held-out split uses `random.Random(20260101)` and a stratified
   shuffle per category, with every category in both splits.
6. A label audit removed four weak grade-1 labels that shared keywords but did
   not answer the query: `v4-sql-03/sql-not-null`, `v4-pipe-09/pe-sensor-timeout`,
   `v4-infra-10/in-dns` and `v4-schema-04/sm-registry-incompat`. Three were dev
   queries and one (`v4-sql-03`) was held-out. No retrieval thresholds,
   reranker weights or MMR settings were tuned on held-out results.
7. The evaluation runner now gives each synthetic document and chunk a stable
   UUID derived from the dataset version, tenant, document ID and insertion
   order. This removes random UUID tie-break drift: two consecutive PostgreSQL
   runs produced identical rankings (0 differing query/strategy pairs) while
   production defaults still use random UUIDs.

## Evaluation settings

- **Mode:** `postgres_production_path_test_double`
- **Path:** `IngestionService` → `KnowledgeRepository` → `RetrievalService`
- **Top K:** 5
- **Evaluation timestamp:** `2026-01-01T00:00:00Z`
- **Embedding double:** `deterministic-test-hash-v1-128d`
- **Reranker double:** `deterministic-test-reranker-v1`
- **Retrieval configuration:** `rrf_k=60`, `mmr_lambda=0.7`,
  `dense_batch_size=128`, `min_dense_score=0.15`, `strong_dense_score=0.50`,
  `min_sparse_score=0.10`, `strong_sparse_score=1.0`,
  `min_sparse_coverage=0.30`, metadata identifier boost enabled.
- **Strategies:** `dense`, `sparse`, `hybrid`, `hybrid_reranked`, `mmr`.
  All five use the same 100 queries, labels and settings. Each strategy calls
  its intended retrieval component.

## Results: all 100 queries

| Strategy | Precision@5 | Recall@5 | nDCG@5 | MRR | Hit Rate@5 | Avg Latency (ms) | P95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dense | 0.212 | 0.900 | 0.884 | 0.883 | 0.960 | 10.85 | 20.12 |
| Keyword (sparse) | 0.214 | 0.905 | 0.935 | 0.955 | 0.960 | 16.16 | 33.81 |
| Hybrid | 0.212 | 0.900 | 0.929 | 0.940 | 0.960 | 22.47 | 36.98 |
| Hybrid + Reranking | 0.212 | 0.900 | 0.939 | 0.955 | 0.960 | 22.15 | 34.11 |
| Hybrid + Reranking + MMR | 0.212 | 0.900 | 0.918 | 0.927 | 0.960 | 25.23 | 41.94 |

Insufficient-knowledge accuracy: dense `0.980` (both false positives are on
unanswerable queries), all other strategies `1.000`. Tenant-filter correctness:
`1.000` for all strategies.

## Results: development split (70 queries)

| Strategy | Precision@5 | Recall@5 | nDCG@5 | MRR | Hit Rate@5 | Avg Latency (ms) | P95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dense | 0.209 | 0.886 | 0.872 | 0.875 | 0.957 | 11.34 | 20.12 |
| Keyword (sparse) | 0.214 | 0.900 | 0.925 | 0.950 | 0.957 | 15.72 | 32.28 |
| Hybrid | 0.211 | 0.893 | 0.927 | 0.943 | 0.957 | 22.12 | 36.98 |
| Hybrid + Reranking | 0.211 | 0.893 | 0.937 | 0.957 | 0.957 | 22.13 | 34.11 |
| Hybrid + Reranking + MMR | 0.211 | 0.893 | 0.912 | 0.925 | 0.957 | 26.31 | 45.72 |

## Results: held-out split (30 queries)

| Strategy | Precision@5 | Recall@5 | nDCG@5 | MRR | Hit Rate@5 | Avg Latency (ms) | P95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dense | 0.220 | 0.933 | 0.911 | 0.901 | 0.967 | 9.71 | 22.64 |
| Keyword (sparse) | 0.213 | 0.917 | 0.958 | 0.967 | 0.967 | 17.17 | 44.20 |
| Hybrid | 0.213 | 0.917 | 0.935 | 0.933 | 0.967 | 23.28 | 39.38 |
| Hybrid + Reranking | 0.213 | 0.917 | 0.945 | 0.950 | 0.967 | 22.18 | 34.57 |
| Hybrid + Reranking + MMR | 0.213 | 0.917 | 0.933 | 0.933 | 0.967 | 22.73 | 36.38 |

Machine-readable reports:

- `evals/reports/rag-v4-postgres.json` (reproducible metrics, no latency)
- `evals/reports/rag-v4-postgres-latency.json` (with wall-clock latency)
- `evals/reports/rag-v4-fixture.json` (offline in-memory fixture mode)
- Text summaries: `evals/reports/rag-v4-*-summary.txt`

## Failure analysis

The report marks queries as weak when any strategy misses a labelled document
or answers an unanswerable query incorrectly. There are **19 weak queries**.
`failed_query_ids` is empty because every answerable query returned at least one
result; `weak_query_ids` lists these 19 queries. Detailed per-query retrieved
IDs, missing IDs and metrics are in the machine-readable report.

| Query | Split | Missing label(s) | Weakness |
|---|---|---|---|
| `v4-sql-07` | dev | `sql-serialization` (grade 1) | Sparse retrieves both labels (R=1.0). Dense misses the grade-1 doc (R=0.5), and hybrid/reranked/MMR drop it (R=0.5). |
| `v4-pipe-02` | dev | `pe-task-dependency` (grade 1) | Sparse R=1.0. Dense R=0.5, MRR=0.5; hybrid/reranked/MMR R=0.5. |
| `v4-schema-01` | dev | `sql-lock-guide-long` (grade 2) | Dense misses the long parent-context guide (R=0.5). Sparse, hybrid, reranked and MMR retrieve both labels (parent expansion works). |
| `v4-schema-08` | held-out | `sm-drift-removed` (grade 1) | Dense R=1.0. Sparse and all hybrid variants miss the secondary doc (R=0.5). |
| `v4-worker-02` | dev | `wj-idempotency` (grade 1) | Sparse R=1.0. Dense/hybrid/reranked/MMR R=0.5; MMR also demotes the grade-3 doc to rank 2 (MRR 0.5). |
| `v4-worker-06` | dev | `wj-crashloop` (grade 1) | All strategies R=0.5; primary doc is rank 1 (MRR 1.0). Top 5 fills with related documents. |
| `v4-worker-08` | held-out | `wj-lease-expired` (grade 1) | All strategies R=0.5. Dense MRR=0.2, hybrid/MMR MRR=0.5, reranked MRR=1.0. |
| `v4-auth-01` | dev | `au-revoked-grant` (grade 2) | Sparse misses the supporting doc (R=0.5); dense and hybrid variants retrieve both (R=1.0). |
| `v4-auth-02` | dev | `au-42501` (grade 1) | Sparse misses the background doc (R=0.5); dense and hybrid variants retrieve both (R=1.0). |
| `v4-auth-07` | dev | `dq-log-redaction` (grade 1) | All strategies R=0.5. Dense MRR=0.5, sparse/hybrid/reranked MRR=1.0, MMR MRR=0.5. |
| `v4-config-07` | dev | `wj-crashloop` (grade 1) | All strategies R=0.5, primary doc rank 1 (MRR 1.0). |
| `v4-config-08` | dev | `au-redaction` (grade 1) | All strategies R=0.5, primary doc rank 1 (MRR 1.0). |
| `v4-perf-03` | held-out | `pt-seqscan` (grade 1) | All strategies R=0.5, primary doc rank 1 (MRR 1.0). |
| `v4-perf-07` | dev | `pt-missing-index` (grade 1) | All strategies R=0.5, primary doc rank 1 (MRR 1.0). |
| `v4-amb-01` | held-out | `amb-general-triage` (grade 2) | All strategies R=0, MRR=0. No exact identifiers; sparse coverage gate rejects weak overlap; dense/hybrid return unrelated docs. |
| `v4-amb-02` | dev | `amb-general-triage` (grade 2) | All strategies R=0.5, MRR=1.0; general triage doc is found at rank 1. |
| `v4-amb-03` | dev | `amb-general-triage` (grade 1) | All strategies R=0, MRR=0. Same vague-query failure as `v4-amb-01`. |
| `v4-amb-04` | dev | none (unanswerable) | Sparse/hybrid/reranked/MMR correctly return nothing. Dense returns 5 unrelated docs (false positive). |
| `v4-amb-06` | dev | none (unanswerable) | Sparse/hybrid/reranked/MMR correctly return nothing. Dense returns 4 unrelated docs (false positive). |

### Root-cause groups

- **Corpus missing evidence:** none of the labelled failures comes from a
  missing document. Both unanswerable queries are intentional.
- **Sparse failures:** sparse misses secondary or lexical-alias documents on
  `v4-auth-01`, `v4-auth-02` and `v4-schema-08`. It retrieves grade-3 evidence
  at rank 1 on every answerable query except the two vague ambiguous queries.
- **Dense failures:** dense misses secondary documents on `v4-sql-07`,
  `v4-pipe-02`, `v4-schema-01`, `v4-worker-02` and returns false positives on
  both unanswerable queries. The deterministic hash embedder is lexical-like;
  this is not a live semantic model.
- **Hybrid ranking/gate failures:** when a document has both a weak dense score
  and a weak sparse score, the threshold gate drops it unless one score is
  strong. This explains the sparse-only recall on `v4-sql-07`, `v4-pipe-02`
  and `v4-worker-02`.
- **Reranking:** improves MRR on `v4-sql-02` (0.5 → 1.0), `v4-pipe-12`
  (0.5 → 1.0) and `v4-worker-08` (0.5 → 1.0). It slightly lowers nDCG on
  `v4-sql-06` (1.000 → 0.956) by swapping two non-primary labels.
- **MMR:** lowers nDCG/MRR by demoting relevant secondary documents for
  diversity on `v4-worker-02`, `v4-auth-07`, `v4-sql-06` and `v4-auth-01`.
  This is the main reason MMR has the lowest nDCG and MRR among hybrid variants.
- **Parent-child expansion:** `v4-sql-10` retrieves the long document with all
  five strategies; `v4-schema-01` retrieves it with sparse, hybrid, reranked and
  MMR. The integration test checks the long guide splits into parent and
  children and that retrieval returns the parent-context document.
- **Ground-truth review:** labels are intentionally graded; 17 grade-1 labels
  are background context, so missing them lowers recall but does not change the
  primary evidence result. No label was changed to hide a retrieval failure.

## Reproduction commands

From `backend/`:

```sh
# Main reproducible report (no latency; byte-for-byte stable with fixed timestamp)
uv run python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v4/retrieval.json \
  --output ../evals/reports/rag-v4-postgres.json \
  --summary ../evals/reports/rag-v4-postgres-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z

# Same run with wall-clock mean and P95 latency
uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v4/retrieval.json \
  --output ../evals/reports/rag-v4-postgres-latency.json \
  --summary ../evals/reports/rag-v4-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z

# Offline fixture mode without PostgreSQL
uv run python -m app.rag.evaluation.runner \
  --dataset app/rag/evaluation/datasets/v4/retrieval.json \
  --output ../evals/reports/rag-v4-fixture.json \
  --summary ../evals/reports/rag-v4-fixture-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

The PostgreSQL modes need the local migrated database and use only deterministic
test embedding/reranking doubles. They make no external provider calls.

## Tests added

In `backend/tests/test_rag_evaluation_metrics.py`:

- `test_v4_dataset_has_100_labelled_queries_with_clear_splits`: 100 queries,
  70/30 split, category totals, both splits cover all categories, 99 documents,
  every label has a matching document/chunk, grade and rationale, and the two
  unanswerable queries have empty labels.
- `test_v4_dev_and_heldout_have_no_near_duplicate_queries`: cross-split token
  Jaccard below `0.45`.
- `test_v4_split_results_are_reported_for_all_strategies`: five strategies,
  dev/held-out results present for each, 70/30 counts, weak-query list present.
- `test_v4_postgres_parent_expansion_and_tie_breaks_are_reproducible`: long
  document splits after the key phrase; PostgreSQL retrieval returns parent
  context; two runs give identical rankings.

## Remaining limitations

- The corpus is synthetic and small (99 documents, 100 queries). Results do not
  prove production retrieval quality.
- The embedding and reranker are deterministic test doubles. Dense results show
  hash-embedding limits, not live model quality.
- The held-out split has only 30 queries, so per-category held-out estimates and
  P95 latency are noisy. Latency was measured on one local machine with
  in-process test doubles and includes no external provider calls.
- There is no semantic entailment or answer-quality metric; `semantic_entailment_evaluated`
  is false.
- Parent-child expansion and exact duplicate suppression are covered, but
  pgvector is not implemented; dense retrieval uses the exact JSONB batch scan.
- The label audit changed one held-out query. Retrieval thresholds and reranking
  parameters were not tuned on held-out results.
