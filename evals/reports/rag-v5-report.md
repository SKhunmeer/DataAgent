# DataAgent RAG evaluation report: `rag-v5` (163 queries)

## Scope

`rag-v5` is the current retrieval benchmark: **99 documents**, **163 queries**
(**115 development**, **48 held-out**), **187 relevance judgments**, and **10
unanswerable queries**. It keeps all 100 `rag-v4` queries and adds 63 stress
queries with explicit labels and rationales.

All results use the PostgreSQL production path
(`IngestionService` + `KnowledgeRepository` + `RetrievalService`) with
deterministic test doubles: `deterministic-test-hash-v1-128d` embeddings and
`deterministic-test-reranker-v1`. These are synthetic measurements, not live
semantic retrieval quality.

## Added query families (63 new queries)

| Family | Total | Dev | Held-out |
| --- | ---: | ---: | ---: |
| Long incident-style | 8 | 6 | 2 |
| Noisy contextual | 7 | 5 | 2 |
| Paraphrased failures | 7 | 5 | 2 |
| No-error-code | 7 | 5 | 2 |
| Similar but incorrect | 7 | 5 | 2 |
| Unanswerable | 8 | 6 | 2 |
| Ambiguous | 5 | 3 | 2 |
| Identifier-heavy | 7 | 5 | 2 |
| Multi-document evidence | 7 | 5 | 2 |

Every judgment has a `chunk_id`, `document_id`, `relevance_grade` (3/2/1) and a
written `rationale`. Held-out labels were not modified to raise scores.

## Strategies and execution traces

| Strategy | Executed components |
| --- | --- |
| `dense` | `['dense']` |
| `sparse` | `['sparse']` |
| `hybrid` | `['dense', 'sparse', 'rrf']` |
| `hybrid_reranked` | `['dense', 'sparse', 'rrf', 'reranker']` |
| `hybrid_mmr` | `['dense', 'sparse', 'rrf', 'mmr']` |
| `hybrid_reranked_mmr` | `['dense', 'sparse', 'rrf', 'reranker', 'mmr']` |

Each per-query entry in the JSON report records the actual `RetrievalService`
trace components. Reranking ranked changed on 138 of 163 queries versus hybrid;
MMR changed rankings on 142 queries versus hybrid.

`hybrid_reranked_mmr` and `hybrid_reranked` have identical rounded aggregate
metrics, but MMR actually ran and changed rankings on 69 of 163 queries. MMR
left the top-5 set and first relevant rank unchanged, changed per-query nDCG@5
on 4 queries, and changed exact overall nDCG@5 from `0.885613` to `0.885569`.
The small change rounds to the same three-decimal value; no improvement is
manufactured.

## Results: development split (115 queries)

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.198 | 0.841 | 0.821 | 0.819 | 0.896 | 0.930 | 10.58 | 14.38 |
| sparse | 0.205 | 0.857 | 0.878 | 0.861 | 0.896 | 0.974 | 26.35 | 71.56 |
| hybrid | 0.207 | 0.865 | 0.881 | 0.871 | 0.913 | 0.930 | 28.83 | 78.11 |
| hybrid_reranked | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 37.55 | 80.62 |
| hybrid_mmr | 0.205 | 0.861 | 0.878 | 0.863 | 0.913 | 0.930 | 42.81 | 95.99 |
| hybrid_reranked_mmr | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 32.14 | 60.44 |

## Results: held-out split (48 queries)

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.208 | 0.885 | 0.831 | 0.840 | 0.917 | 0.958 | 10.12 | 21.47 |
| sparse | 0.208 | 0.885 | 0.896 | 0.891 | 0.917 | 0.958 | 25.32 | 56.56 |
| hybrid | 0.208 | 0.885 | 0.896 | 0.887 | 0.917 | 0.958 | 27.91 | 67.19 |
| hybrid_reranked | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 37.08 | 100.41 |
| hybrid_mmr | 0.204 | 0.875 | 0.892 | 0.872 | 0.917 | 0.958 | 41.17 | 98.10 |
| hybrid_reranked_mmr | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 35.14 | 87.17 |

Tenant-filter correctness is `1.000` for all strategies. Latency is from one
machine run and is not reproducible across environments.

## Reports and reproduction

- Stable JSON: `evals/reports/rag-v5-postgres.json`
- Latency JSON: `evals/reports/rag-v5-postgres-latency.json`
- Summaries: `evals/reports/rag-v5-postgres-summary.txt`,
  `evals/reports/rag-v5-postgres-latency-summary.txt`

From `backend/`:

```sh
uv run python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres.json \
  --summary ../evals/reports/rag-v5-postgres-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z

uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres-latency.json \
  --summary ../evals/reports/rag-v5-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

Saved report execution environment: Python `3.12.16` (CPython), `Darwin`,
`arm64`. Reports record dataset/evaluator versions, configuration, embedding
implementation, strategy components, per-query traces and environment.

## Resume-safe interpretation

Safe to claim: a 163-query synthetic retrieval benchmark (115 dev / 48 held-out)
with 187 rationale-backed labels and 99 documents, six evaluated strategies,
measured Recall@5/nDCG@5/MRR/Hit@5 on held-out queries with deterministic test
doubles, and tenant-filter correctness `1.000` in evaluated runs.

Do not claim: live semantic retrieval quality, production-ready RAG, pgvector
performance, or generalizable improvements from the small reranking/MMR
differences. The hash embedder is not a semantic model.
