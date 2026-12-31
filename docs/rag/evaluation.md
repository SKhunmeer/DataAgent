# DataSentinel RAG evaluation methodology

## Purpose and separation

This package evaluates historical-knowledge retrieval, not root-cause
diagnosis. It is separate from `backend/app/evaluation`, which scores
investigation predictions. Retrieval ground truth is used only by this offline
runner and is not used to build a query or production retrieval response.

The versioned datasets live under `backend/app/rag/evaluation/datasets/`.
Dataset validation rejects invalid references, cross-tenant labels and obvious
credential-shaped content.

| Dataset | Documents | Queries | Role |
| --- | ---: | ---: | --- |
| `rag-v1` | 22 | 11 | Original development baseline: ten pipeline-failure categories plus one insufficient-knowledge query. Used to calibrate the sparse relevance floor. |
| `rag-v2` | 27 | 14 | Expanded benchmark: adds duplicate/updated/conflicting guidance, prompt injection, tenant isolation, weak lexical overlap and an ambiguous natural-language query. |
| `rag-v3` | 20 | 13 | Held-out benchmark: every query is marked `split="heldout"`. Adds migration lock timeout, SQLSTATE 40P01 deadlock, worker crash loop, not-null data quality, missing DAG configuration variable, role schema USAGE permission, SQLSTATE 08006 connection failure, ConnectTimeout, malformed date input, natural-language wording, a similar-but-unrelated schema case, a second tenant and an insufficient-knowledge query. |

`rag-v1` and `rag-v2` were used while developing the retrieval code. `rag-v3`
was written after those changes and should not be used to tune thresholds; use
it as a held-out report. All three datasets remain available so prior results
stay reproducible.

## Resume baseline claim verification

The previously reported figures use the **`rag-v2` 14-query dataset** with the
PostgreSQL production retrieval path and deterministic provider doubles
(`--mode postgres`). They are not `rag-v1` results (that dataset has 11 queries)
and they are not fixture-mode results.

- Five strategies are compared on the same queries and ground truth: `dense`,
  `sparse` (keyword), `hybrid`, `hybrid_reranked`, and `mmr`.
- `sparse` Recall@5 = `0.857`, which rounds to **0.86**.
- `sparse` nDCG@5 = `0.818`, which rounds to **0.82**.
- Reproduce with
  `python -m app.rag.evaluation.runner --mode postgres --dataset app/rag/evaluation/datasets/v2/retrieval.json --output /tmp/rag-v2.json --evaluated-at 2026-01-01T00:00:00Z`.
- The saved report is `evals/reports/rag-v2-postgres.json`.

These numbers come from a small curated synthetic corpus and deterministic
test doubles (hash embedder and local fixture reranker). They do not measure
live embedding or LLM quality and must not be presented as production-grade
retrieval quality.

## Metrics

For a query with ranked IDs `R` and the labelled relevant set `G`:

- **Precision@K** = `|R[:K] ∩ G| / K` (missing result slots count as non-relevant).
- **Recall@K** = `|R[:K] ∩ G| / |G|`; it is unavailable if there are no relevant
  labels.
- **MRR** is the reciprocal rank of the first relevant result, or zero if none
  was retrieved.
- **nDCG@K** uses the dataset's graded relevance labels and logarithmic rank
  discount, normalized against ideal order. Repeated IDs in a ranking keep their
  rank positions but gain relevance only once; duplicates therefore cannot push
  nDCG above 1.0.
- **Hit Rate@K** is one if at least one relevant result occurs in the first K.
- **MAP** averages precision at each relevant hit; the aggregate excludes
  queries with no labelled relevant documents.
- **Context relevance** is the sum of returned graded labels divided by
  `3*K`, capped by the grade scale and fixed slots.
- **Context coverage** is recall at K. Duplicate rate is repeated content hashes
  divided by returned results. Source diversity is unique documents divided by
  returned results.
- **Insufficient-knowledge accuracy** compares a deterministic score-threshold
  decision with the query's explicit insufficient-knowledge label. The
  threshold is a fixture heuristic, not a calibrated confidence estimate.
- **Tenant-filter correctness** checks that every returned fixture document
  belongs to the query's tenant.

The runner compares dense, sparse, reciprocal-rank-fused hybrid, hybrid plus
local deterministic reranking, and hybrid plus MMR. It applies the same
configurable relevance floors and metadata-identifier lexical boost as
`RetrievalService`. The reranking and test embedding implementations are
deterministic fixture doubles. Their results must not be interpreted as model
or production retrieval quality. The current dataset is small and curated, and
every strategy can overfit its limited technical vocabulary.

`--measure-latency` records wall-clock mean and nearest-rank P95 latency per
strategy (P95 is reported only when the sample supports it; with 11-14 queries
it is a noisy summary). It is off by default so default reports stay
byte-for-byte reproducible; baseline latency was not captured with the old
report contract, so the comparison tables use N/A for that baseline.

## Sparse threshold recalibration

The previous `RAG_MIN_SPARSE_SCORE=0.55` floor dropped natural-language matches:
PostgreSQL `ts_rank_cd` returned about `0.1` per matched term (`0.1-0.3` for
legitimate partial matches). Lowering the floor alone admitted one-word noise,
so the gate now requires `RAG_MIN_SPARSE_SCORE=0.10` plus
`RAG_MIN_SPARSE_COVERAGE=0.30` for non-identifier matches, while an exact
technical identifier boost (`>= RAG_STRONG_SPARSE_SCORE=1.0`) passes without the
coverage check. Both fixture and PostgreSQL paths compute coverage.

`rag-v1`, `top_k=5`, PostgreSQL production path, deterministic provider doubles:

| Strategy | Metric | Before (0.55) | After (0.10 + coverage) |
| --- | --- | ---: | ---: |
| sparse | MRR / nDCG@5 / MAP | 0.909 / 0.909 / 1.000 | 0.909 / 0.909 / 1.000 |
| hybrid | MRR / nDCG@5 / MAP | 0.909 / 0.909 / 1.000 | 0.909 / 0.909 / 1.000 |
| hybrid_reranked | MRR / nDCG@5 / MAP | 0.864 / 0.876 / 0.950 | 0.818 / 0.842 / 0.900 |
| mmr | MRR / nDCG@5 / MAP | 0.864 / 0.876 / 0.950 | 0.864 / 0.876 / 0.950 |
| dense | MRR / nDCG@5 / insuff | 0.818 / 0.840 / 0.909 | unchanged |

The reranked drop is honest: the old high floor accidentally discarded a
low-scoring distractor; the deterministic fixture reranker now sees it and ranks
it above the relevant chunk on two queries. Natural-language queries with
partial overlap are now retrieved, while the insufficient-knowledge query still
returns no sparse/hybrid results because its best overlap is below the coverage
floor.

## rag-v2 and split results

`rag-v2` adds duplicate guidance, conflicting history, updated guidance,
prompt injection, tenant isolation, weak lexical memory wording and an ambiguous
natural-language query. PostgreSQL path, `top_k=5`:

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | MAP | insuff | dup rate | latency ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.314 | 0.798 | 0.821 | 0.788 | 0.857 | 0.814 | 0.929 | 0.000 | 11.68 |
| sparse | 0.343 | 0.857 | 0.821 | 0.818 | 0.857 | 0.878 | 0.929 | 0.000 | 11.38 |
| hybrid | 0.314 | 0.798 | 0.821 | 0.802 | 0.857 | 0.827 | 0.929 | 0.000 | 9.76 |
| hybrid_reranked | 0.314 | 0.798 | 0.821 | 0.771 | 0.857 | 0.801 | 0.929 | 0.000 | 9.76 |
| mmr | 0.314 | 0.798 | 0.821 | 0.776 | 0.857 | 0.769 | 0.929 | 0.000 | 9.76 |

Split by labelled query type (sparse/hybrid on PostgreSQL): technical-identifier
queries (`n=11` in `rag-v1`, `n=12` in `rag-v2`) reach MRR 0.909/0.875; the two
`rag-v2` queries without labelled identifiers (`v2-ambiguous-failure`,
`v2-tenant-b`) reach MRR 0.500. `v2-ambiguous-failure` fails across all
strategies because its only lexical overlap is the title word `pipeline`; the
`simple` text-search configuration has no stemming or synonym expansion, and the
deterministic hash embedder cannot bridge the gap. This remains a real weakness
for vague natural-language queries and needs a live embedding model or
configured stemmer/synonym support.

Duplicate suppression and parent-child expansion are covered by unit and
PostgreSQL integration tests: exact and near-duplicate content is suppressed
(`duplicate_retrieval_rate=0.000` on all three datasets, including
`v2-permission-duplicate`), and returned context is unique by parent chunk while
retaining child provenance. Mean retrieval latency is wall-clock and excludes
external embedding/reranking provider calls.

### Held-out `rag-v3` results

`rag-v3`, PostgreSQL production path, `top_k=5`, deterministic provider doubles
(saved as `evals/reports/rag-v3-postgres.json`):

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | MAP | insuff | tenant |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.185 | 0.846 | 0.885 | 0.880 | 0.923 | 0.896 | 0.923 | 1.000 |
| sparse | 0.185 | 0.846 | 0.846 | 0.846 | 0.846 | 0.917 | 0.923 | 1.000 |
| hybrid | 0.169 | 0.808 | 0.846 | 0.840 | 0.846 | 0.875 | 0.923 | 1.000 |
| hybrid_reranked | 0.169 | 0.808 | 0.846 | 0.840 | 0.846 | 0.875 | 0.923 | 1.000 |
| mmr | 0.169 | 0.808 | 0.846 | 0.840 | 0.846 | 0.875 | 0.923 | 1.000 |

Weak cases from the per-query report:

- `v3-natural-language` is the main failure. Sparse and hybrid return nothing
  because the query has no technical identifier and its partial word overlap
  falls below the sparse coverage gate; dense retrieves only one of two labelled
  chunks (recall 0.5). The deterministic hash embedder cannot bridge the wording
  gap, and the hybrid dense-only floor (`strong_dense_score=0.50`) drops the
  dense candidates in that mode.
- `v3-insufficient` returns no results for sparse/hybrid but dense returns one
  weakly similar chunk, so insufficient-knowledge accuracy is 0.923 rather than
  1.0.
- Precision@5 is low by construction: most queries have one or two labelled
  chunks. Recall, MRR and nDCG are the more useful signals on these small sets.

`rag-v1` saved report: `evals/reports/rag-v1-postgres.json`. `rag-v2` saved
report: `evals/reports/rag-v2-postgres.json`. All saved reports use the fixed
`--evaluated-at 2026-01-01T00:00:00Z` timestamp and no latency measurement.

## Current `rag-v1` results

`rag-v1`, `top_k=5`, PostgreSQL production path, deterministic provider doubles
(saved as `evals/reports/rag-v1-postgres.json`):

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | MAP | insuff | tenant |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.200 | 0.909 | 0.818 | 0.840 | 0.909 | 0.875 | 0.909 | 1.000 |
| sparse | 0.200 | 0.909 | 0.909 | 0.909 | 0.909 | 1.000 | 1.000 | 1.000 |
| hybrid | 0.200 | 0.909 | 0.909 | 0.909 | 0.909 | 1.000 | 1.000 | 1.000 |
| hybrid_reranked | 0.200 | 0.909 | 0.818 | 0.842 | 0.909 | 0.900 | 1.000 | 1.000 |
| mmr | 0.200 | 0.909 | 0.864 | 0.876 | 0.909 | 0.950 | 1.000 | 1.000 |

Recall@5 and Precision@5 stayed unchanged after the sparse threshold
recalibration: Precision@5 is capped by one labelled relevant document per five
slots, and the dense-only fixture embedder cannot distinguish the insufficient
query from the schema-drift query without losing recall. Latency is only
recorded when `--measure-latency` is passed and is not comparable across
machines; earlier one-off latency notes are not treated as reproducible
benchmarks. Answer faithfulness and citation correctness need a live LLM judge
or live provider run and remain unmeasured here; `semantic_entailment_evaluated`
stays false.

ID overlap does not prove semantic support or entailment. There is no semantic
judge in this task. Without `--measure-latency`, retrieval latency, embedding
latency, provider token usage and costs are not produced; absent measurements
remain null in the report.

## Run and reproduce

From `backend/`:

```sh
# Fixture mode (in-memory ranking, no database): default dataset is rag-v1
python -m app.rag.evaluation.runner --output /tmp/datasentinel-rag-report.json \
  --evaluated-at 2025-01-01T00:00:00Z

# Any dataset, PostgreSQL production path (requires the migrated database)
python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v2/retrieval.json \
  --output /tmp/rag-v2-postgres.json \
  --evaluated-at 2026-01-01T00:00:00Z
```

Replace `v2` with `v1` or `v3` for the other datasets. Fixture and PostgreSQL
modes use different sparse scoring (`lexical_score` versus PostgreSQL
`ts_rank_cd` with identifier boosts), so compare a strategy only within the same
mode. The saved `evals/reports/*.json` files were produced with `--mode postgres`.

The fixed timestamp makes serialized reports reproducible for identical code,
dataset and settings. The JSON report records dataset/evaluator versions,
strategy configuration, per-query metrics, aggregates, failed query IDs and
missing labelled documents. The command prints a concise strategy comparison.

To exercise the PostgreSQL-backed production ingestion, repository and
`RetrievalService` path with deterministic test-only provider doubles:

```sh
python -m app.rag.evaluation.runner --mode postgres \
  --output /tmp/datasentinel-rag-postgres-test-report.json \
  --evaluated-at 2025-01-01T00:00:00Z
```

This mode creates uniquely named synthetic organizations and documents, runs
all retrieval strategies, and deletes its fixture records in a `finally`
cleanup. Its report says `postgres_production_path_test_double`. It is a
PostgreSQL integration check, not a live embedding/reranking benchmark. It
does not call external providers. Production retrieval accuracy remains
unmeasured until a separately configured provider evaluation is run.

Do not compare these deterministic fixture scores with live provider results as
if they were measured on the same system. A future live benchmark should record
provider/model/index versions, actual retrieval/rerank latency and provider
usage separately, and should use a broader held-out tenant-safe corpus.
