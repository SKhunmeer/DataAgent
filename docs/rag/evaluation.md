# DataSentinel RAG evaluation methodology

## Purpose and separation

This package evaluates historical-knowledge retrieval, not root-cause
diagnosis. It is separate from `backend/app/evaluation`, which scores
investigation predictions. Retrieval ground truth is used only by the offline
runner and is not used to build a query or production retrieval response.

Versioned datasets live under `backend/app/rag/evaluation/datasets/`. The
loader validates references, tenant ownership, query splits, rationale text,
and credential-shaped content. Existing baseline reports under
`evals/reports/` are preserved as historical artifacts.

| Dataset | Documents | Queries | Splits | Role |
| --- | ---: | ---: | --- | --- |
| `rag-v1` | 22 | 11 | none | Original development baseline. |
| `rag-v2` | 27 | 14 | none | Original expanded baseline (`sparse` Recall@5 `0.857`, nDCG@5 `0.818`). |
| `rag-v3` | 20 | 13 | held-out | Earlier held-out set. |
| `rag-v4` | 99 | 100 | 70 dev / 30 held-out | Prior expanded benchmark (120 labels, 2 unanswerable). |
| `rag-v5` | 99 | 163 | 115 dev / 48 held-out | Current benchmark: v4 baseline plus 63 new stress queries. |

## `rag-v5` dataset composition

`rag-v5` keeps the 99-document corpus and all 100 original `rag-v4` queries.
It adds 63 queries with explicit rationale-backed labels. Total: **163 queries**
(**115 development**, **48 held-out**), **99 documents**, **187 relevance
judgments** (grades: 146 grade 3, 23 grade 2, 18 grade 1), and **33 multi-label
queries**.

Exact counts for the requested query families:

| Query family | Total | Dev | Held-out |
| --- | ---: | ---: | ---: |
| Long incident-style (`long_incident_style`) | 8 | 6 | 2 |
| Noisy contextual (`noisy_context`) | 7 | 5 | 2 |
| Paraphrased failures (`paraphrased_failure`) | 7 | 5 | 2 |
| No-error-code queries (`no_exact_error_code`) | 7 | 5 | 2 |
| Similar but incorrect failures (`similar_but_incorrect`) | 7 | 5 | 2 |
| Unanswerable (`unanswerable`) | 8 | 6 | 2 |
| Ambiguous (`ambiguous`) | 5 | 3 | 2 |
| Identifier-heavy (`identifier_heavy`) | 7 | 5 | 2 |
| Multi-document evidence (`multi_document`) | 7 | 5 | 2 |

Total unanswerable coverage across `rag-v5` is **10 queries**: the 8 new
`unanswerable` queries plus the 2 original `ambiguous_insufficient` queries with
`insufficient_knowledge=true` (`v4-amb-04`, `v4-amb-06`). Ambiguous queries have
explicit labels or are marked insufficient; unanswerable queries have no labels.

Every relevance judgment has a non-empty `rationale` and matching `document_id`.
The loader enforces this for `rag-v4` and `rag-v5`. Labels are based on the
document content (for example `orders_pk` duplicate key, migration `0042`
`ACCESS EXCLUSIVE` lock, `ReadTimeout` after request send). Held-out labels were
not changed to improve scores during this verification. New queries cover both
dev and held-out splits, and no exact query text is shared across splits.

## Metrics

For a query with ranked IDs `R` and labelled relevant set `G`:

- **Precision@5** = `|R[:5] ∩ G| / 5`; empty slots count as non-relevant.
- **Recall@5** = `|R[:5] ∩ G| / |G|`; unavailable when there are no labels.
- **MRR** is the reciprocal rank of the first relevant result, or 0.
- **nDCG@5** uses graded labels, logarithmic rank discount, and ideal ordering.
  Repeated IDs gain relevance only once.
- **Hit Rate@5** is 1 when at least one relevant result is in the top 5.
- **Insufficient-information accuracy** compares empty-result detection with the
  explicit `insufficient_knowledge` flag. It is a deterministic threshold
  behavior, not a calibrated confidence estimate.
- **Tenant-filter correctness** checks that every returned document belongs to
  the query tenant.
- **Retrieval latency** is wall-clock mean and nearest-rank P95 milliseconds,
  recorded only with `--measure-latency`. It excludes external provider calls
  and varies between runs and machines.

## Strategies and execution traces

All six strategies use the same 163 queries, labels, top-5 cutoff, PostgreSQL
production ingestion/repository path, and retrieval configuration:

| Strategy | Intended components | Reported `executed_components` |
| --- | --- | --- |
| `dense` | Exact cosine dense scan | `dense` |
| `sparse` | PostgreSQL full-text sparse search | `sparse` |
| `hybrid` | Dense + sparse + weighted RRF | `dense`, `sparse`, `rrf` |
| `hybrid_reranked` | Hybrid + reranker | `dense`, `sparse`, `rrf`, `reranker` |
| `hybrid_mmr` | Hybrid + MMR | `dense`, `sparse`, `rrf`, `mmr` |
| `hybrid_reranked_mmr` | Hybrid + reranker + MMR | `dense`, `sparse`, `rrf`, `reranker`, `mmr` |

Each per-query metric in the report records the actual `RetrievalService` trace
components. Example from `v4-sql-01` in `rag-v5-postgres.json`:

```text
dense                -> ['dense']
sparse               -> ['sparse']
hybrid               -> ['dense', 'sparse', 'rrf']
hybrid_reranked      -> ['dense', 'sparse', 'rrf', 'reranker']
hybrid_mmr           -> ['dense', 'sparse', 'rrf', 'mmr']
hybrid_reranked_mmr  -> ['dense', 'sparse', 'rrf', 'reranker', 'mmr']
```

The legacy strategy name `mmr` maps to `hybrid_mmr` and reports the actual
strategy name. In tests, a recording reranker asserts one invocation for each
reranked strategy and zero invocations for non-reranked strategies; MMR sets
selected candidates to `retrieval_method="mmr"`.

### Why `hybrid_reranked_mmr` matches `hybrid_reranked` in the table

The rounded aggregate metrics are identical, but the strategies are not
identical executions. On `rag-v5`, MMR changes the returned ranking on **69 of
163 queries** when applied after reranking. It does not change the top-5 set
(Precision@5, Recall@5, Hit@5) or the first relevant rank (MRR) for any query.
It changes per-query nDCG@5 on 4 queries:

- `v4-sql-06`: 0.9558 -> 0.9324
- `v4-sql-07`: 0.9828 -> 0.9738
- `v4-dq-08`: 1.0000 -> 0.9828
- `v5-amb-03`: 0.8772 -> 0.9197

Net exact nDCG@5 difference is tiny: overall `0.885613 -> 0.885569`, dev
`0.882789 -> 0.883079`, held-out `0.892380 -> 0.891535`. At three decimal
places the table therefore shows `0.886` (overall), `0.883` (dev), and `0.892`
(held-out) for both strategies. No improvement is manufactured.

## Measured results on `rag-v5`

Run: PostgreSQL production path, `--mode postgres --measure-latency`,
`top_k=5`, evaluator version `rag-retrieval-evaluator-v1.0`,
`embedding=deterministic-test-hash-v1-128d`,
`reranker=deterministic-test-reranker-v1`,
report timestamp `2026-01-01T00:00:00Z`.

**Development split (115 queries)**:

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.198 | 0.841 | 0.821 | 0.819 | 0.896 | 0.930 | 10.58 | 14.38 |
| sparse | 0.205 | 0.857 | 0.878 | 0.861 | 0.896 | 0.974 | 26.35 | 71.56 |
| hybrid | 0.207 | 0.865 | 0.881 | 0.871 | 0.913 | 0.930 | 28.83 | 78.11 |
| hybrid_reranked | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 37.55 | 80.62 |
| hybrid_mmr | 0.205 | 0.861 | 0.878 | 0.863 | 0.913 | 0.930 | 42.81 | 95.99 |
| hybrid_reranked_mmr | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 32.14 | 60.44 |

**Held-out split (48 queries)**:

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.208 | 0.885 | 0.831 | 0.840 | 0.917 | 0.958 | 10.12 | 21.47 |
| sparse | 0.208 | 0.885 | 0.896 | 0.891 | 0.917 | 0.958 | 25.32 | 56.56 |
| hybrid | 0.208 | 0.885 | 0.896 | 0.887 | 0.917 | 0.958 | 27.91 | 67.19 |
| hybrid_reranked | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 37.08 | 100.41 |
| hybrid_mmr | 0.204 | 0.875 | 0.892 | 0.872 | 0.917 | 0.958 | 41.17 | 98.10 |
| hybrid_reranked_mmr | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 35.14 | 87.17 |

Tenant-filter correctness is `1.000` for every strategy. Insufficient-knowledge
accuracy is `0.930` on dev and `0.958` on held-out for all strategies except
dev sparse (`0.974`). The lower dev scores reflect hard stress queries and
dense-only false positives on unanswerable queries. Latency is single-machine
wall-clock time from this run only; do not compare it across machines.

The stable report without latency is
`evals/reports/rag-v5-postgres.json`. The latency report is
`evals/reports/rag-v5-postgres-latency.json`. Human-readable summary:
`evals/reports/rag-v5-report.md`.

## Reproducibility

From `backend/`, the stable report is byte-for-byte reproducible with a fixed
timestamp (verified by running twice and comparing with `cmp`):

```sh
uv run python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres.json \
  --summary ../evals/reports/rag-v5-postgres-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

Latency report:

```sh
uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres-latency.json \
  --summary ../evals/reports/rag-v5-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

Each report records `dataset_version`, `evaluator_version`, `evaluation_mode`,
`embedding_provider_kind`, `embedding_is_synthetic`, embedding and reranker
model names, retrieval configuration (RRF, dense/sparse floors, coverage, MMR
lambda, weights), strategy names, per-query metrics and component traces, and
`execution_environment` (Python version/implementation, system, machine). The
saved report was produced in this environment:

```json
{"machine": "arm64", "python_implementation": "CPython", "python_version": "3.12.16", "system": "Darwin"}
```

## Interpretation and resume benchmark assessment

These are **synthetic, curated benchmark results** from deterministic test
doubles. They measure whether the retrieval implementation and evaluation
contract behave correctly. They do **not** measure live embedding quality,
semantic retrieval quality, LLM answer quality, or production retrieval
performance.

Claims supported by reproducible `rag-v5` reports:

- **Dataset size:** a 163-query, 99-document synthetic benchmark with 187
  rationale-backed relevance labels and a 115/48 development/held-out split.
  This is a small curated synthetic set, not a production corpus.
- **Recall@5 on held-out split:** `0.885` for dense, sparse, hybrid,
  hybrid_reranked, and hybrid_reranked_mmr; `0.875` for hybrid_mmr. State
  clearly that this is with deterministic test doubles.
- **nDCG@5 on held-out split:** `0.840` dense, `0.891` sparse, `0.887` hybrid,
  `0.892` hybrid_reranked and hybrid_reranked_mmr, `0.872` hybrid_mmr.
- **Strategy comparisons:** hybrid with deterministic reranking improved dev
  Recall@5 from `0.865` (hybrid) to `0.878`, and hybrid MMR reduced it to
  `0.861`. Held-out Recall@5 is equal at `0.885` for most hybrid variants.
  Differences are small on this corpus and must not be presented as
  generalizable or statistically strong.
- **Tenant isolation:** report metric is `1.000` for all strategies and tests
  cover tenant and role restrictions. This supports "tenant filters are enforced
  in the evaluated path", not a security audit or production guarantee.

Claims that are **not** supported:

- "Semantic retrieval achieves X Recall@5/nDCG@5." Real semantic embeddings
  were not used; the hash embedder is lexical-like.
- "Production-ready RAG" or "live provider quality".
- "Reranking/MMR statistically improves retrieval quality" without a larger
  held-out corpus and a real embedding/reranker provider.
- pgvector vector-index performance or latency; only the JSONB exact-scan path
  exists.

## Remaining limitations and next step

- Deterministic hash embeddings and deterministic local reranker are test
  doubles only.
- The corpus is small, synthetic, and curated; 163 queries is modest for
  statistical claims.
- Latency is noisy single-machine wall-clock time and excludes provider calls.
- No semantic-entailment or answer-faithfulness judge was run;
  `semantic_entailment_evaluated` remains `false`.
- The next recommended step is a controlled live-provider evaluation on the
  same `rag-v5` split using configured real embeddings and reranker, recording
  provider/model/index versions and latency separately. Do not migrate to
  pgvector or claim semantic quality until that evaluation is complete.
