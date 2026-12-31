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
| `rag-v4` | 99 | 100 | Expanded benchmark: 70 development and 30 held-out queries across 10 categories, 120 labelled relevance judgments, two unanswerable queries, two tenants and a long parent-context document. |

`rag-v1` and `rag-v2` were used while developing the retrieval code. `rag-v3`
was written after those changes and should not be used to tune thresholds; use
it as a held-out report. The original `rag-v2` 14-query baseline is unchanged.
`rag-v4` is the expanded 100-query benchmark. All datasets remain available so
prior results stay reproducible.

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

## Expanded `rag-v4` benchmark (100 queries)

`rag-v4` has 99 documents and 100 queries (70 `dev`, 30 `heldout`). Each
category appears in both splits. A deterministic stratified shuffle
(`random.Random(20260101)`) assigns the splits. No exact query text repeats
across splits, and every dev/held-out pair has token Jaccard similarity below
`0.45`. The category totals are: SQL/database 15, pipeline execution 12, data
quality 12, infrastructure 12, schema/migration 10, worker/job 10,
auth/permissions 8, config/environment 8, performance/timeout 7, and
ambiguous/insufficient 6.

### Dataset and label construction

Queries cover SQLSTATE codes, PostgreSQL errors, missing tables/columns,
constraints, pool exhaustion, connection timeouts, migration failures, ETL and
null/duplicate/type violations, dependency failures, worker crashes, expired
leases, Redis outages, retries, auth/permission errors, configuration mistakes,
slow queries, resource exhaustion, multi-symptom and vague descriptions. The
corpus has 99 technical documents, including tenant-B distractors and a
2,625-character lock guide whose `SQLSTATE 55P03` text is after character 2,000
to require parent-context expansion.

Every relevance label records `chunk_id`, `document_id`, `relevance_grade` and
a short `rationale`. The graded scale is 3 (direct key evidence), 2 (strong
supporting context), 1 (partial background) and 0 (irrelevant, not listed).
There are 120 judgments: 95 grade 3, 8 grade 2 and 17 grade 1. Ninety-eight of
the 99 documents have a label; `org-b-private-sql` is an unlabelled tenant
isolation distractor. Two queries (`v4-amb-04`, `v4-amb-06`) are unanswerable
and have no labels; they test false-positive retrieval. The dev and held-out
sets were kept separate during development, and no retrieval threshold,
reranker weight or MMR setting was tuned on held-out results.

A label audit removed four weak grade-1 labels that shared keywords but did not
answer the query: `v4-sql-03/sql-not-null`, `v4-pipe-09/pe-sensor-timeout`,
`v4-infra-10/in-dns` and `v4-schema-04/sm-registry-incompat`. Three were dev
queries and one (`v4-sql-03`) was held-out. These were relevance corrections,
not score tuning. The runner also uses stable UUIDs for synthetic evaluation
records, so random UUID tie-breaks cannot change rankings between runs.

### Five strategies and settings

All five strategies use the same 100 queries, labels, top-k and retrieval
configuration: `dense`, `sparse` (keyword), `hybrid` (RRF), `hybrid_reranked`
and `mmr`. Each strategy calls its intended retrieval component. PostgreSQL
production path, `top_k=5`, deterministic test doubles:
`deterministic-test-hash-v1-128d` embedding and `deterministic-test-reranker-v1`.
The report stores `dataset_version`, `evaluator_version`, `retrieval_configuration`
(`rrf_k=60`, `mmr_lambda=0.7`, dense/sparse floors and coverage, metadata
identifier boost), model names, per-query results and weak-query IDs.

### PostgreSQL results (with latency)

All 100 queries (`evals/reports/rag-v4-postgres-latency.json`):

| Strategy | P@5 | R@5 | nDCG@5 | MRR | Hit@5 | Avg ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.212 | 0.900 | 0.884 | 0.883 | 0.960 | 10.85 | 20.12 |
| sparse | 0.214 | 0.905 | 0.935 | 0.955 | 0.960 | 16.16 | 33.81 |
| hybrid | 0.212 | 0.900 | 0.929 | 0.940 | 0.960 | 22.47 | 36.98 |
| hybrid_reranked | 0.212 | 0.900 | 0.939 | 0.955 | 0.960 | 22.15 | 34.11 |
| mmr | 0.212 | 0.900 | 0.918 | 0.927 | 0.960 | 25.23 | 41.94 |

Development split (`n=70`):

| Strategy | P@5 | R@5 | nDCG@5 | MRR | Hit@5 | Avg ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.209 | 0.886 | 0.872 | 0.875 | 0.957 | 11.34 | 20.12 |
| sparse | 0.214 | 0.900 | 0.925 | 0.950 | 0.957 | 15.72 | 32.28 |
| hybrid | 0.211 | 0.893 | 0.927 | 0.943 | 0.957 | 22.12 | 36.98 |
| hybrid_reranked | 0.211 | 0.893 | 0.937 | 0.957 | 0.957 | 22.13 | 34.11 |
| mmr | 0.211 | 0.893 | 0.912 | 0.925 | 0.957 | 26.31 | 45.72 |

Held-out split (`n=30`):

| Strategy | P@5 | R@5 | nDCG@5 | MRR | Hit@5 | Avg ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.220 | 0.933 | 0.911 | 0.901 | 0.967 | 9.71 | 22.64 |
| sparse | 0.213 | 0.917 | 0.958 | 0.967 | 0.967 | 17.17 | 44.20 |
| hybrid | 0.213 | 0.917 | 0.935 | 0.933 | 0.967 | 23.28 | 39.38 |
| hybrid_reranked | 0.213 | 0.917 | 0.945 | 0.950 | 0.967 | 22.18 | 34.57 |
| mmr | 0.213 | 0.917 | 0.933 | 0.933 | 0.967 | 22.73 | 36.38 |

Insufficient-knowledge accuracy is `0.980` for dense (two false positives on
unanswerable queries) and `1.000` for the other strategies. Tenant-filter
correctness is `1.000` for all strategies. Precision is low by construction:
most queries have one or two labels among five slots.

### Failure analysis

Nineteen queries are weak under at least one strategy (full table in
`evals/reports/rag-v4-report.md` and per-query JSON fields). No labelled failure
comes from a missing corpus document. Main groups:

- **Vague ambiguous queries:** `v4-amb-01` and `v4-amb-03` have recall 0 for all
  strategies. The corpus has a general triage document, but sparse coverage
  rejects weak overlap and the deterministic hash embedder returns unrelated
  documents.
- **Dense false positives:** dense returns documents for both unanswerable
  queries (`v4-amb-04`, `v4-amb-06`); sparse/hybrid/reranked/MMR correctly
  return nothing.
- **Sparse secondary-document misses:** sparse misses grade-1/2 supporting
  documents on `v4-auth-01`, `v4-auth-02` and `v4-schema-08`; grade-3 evidence
  is at rank 1 on every answerable non-vague query.
- **Hybrid threshold interaction:** a candidate with both weak dense and weak
  sparse scores is dropped unless one score is strong. Sparse alone recalls
  both labels on `v4-sql-07`, `v4-pipe-02` and `v4-worker-02`; hybrid variants
  recall one label (R=0.5).
- **Parent-child expansion:** `v4-sql-10` retrieves the long lock guide with all
  strategies; `v4-schema-01` retrieves it with sparse/hybrid/reranked/MMR.
  Dense misses the long guide because the hash embedder does not bridge the
  parent context.
- **Reranking and MMR:** reranking improves MRR on `v4-sql-02`, `v4-pipe-12`
  and `v4-worker-08`, with a small nDCG drop on `v4-sql-06`. MMR demotes relevant
  secondary documents for diversity (`v4-worker-02`, `v4-auth-07`, `v4-sql-06`,
  `v4-auth-01`), which lowers its nDCG/MRR.

These failures are retrieval weaknesses or intentionally hard labels, not
reasons to change ground truth to raise scores.

### Reproduction

From `backend/`, the complete main evaluation is one command:

```sh
uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v4/retrieval.json \
  --output ../evals/reports/rag-v4-postgres-latency.json \
  --summary ../evals/reports/rag-v4-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

Remove `--measure-latency` to reproduce the stable JSON report
(`evals/reports/rag-v4-postgres.json`). Fixture mode without PostgreSQL uses
`python -m app.rag.evaluation.runner --dataset app/rag/evaluation/datasets/v4/retrieval.json --output ../evals/reports/rag-v4-fixture.json --evaluated-at 2026-01-01T00:00:00Z`.
No paid LLM provider is required in any mode.

Saved reports: `evals/reports/rag-v4-postgres.json`,
`evals/reports/rag-v4-postgres-latency.json`, `evals/reports/rag-v4-fixture.json`,
summary text files and the human-readable `evals/reports/rag-v4-report.md`.
These synthetic, test-double results do not establish production retrieval
quality; live embeddings, a semantic judge, and a wider corpus remain future
work.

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

Replace `v2` with `v1`, `v3` or `v4` for the other datasets. Fixture and PostgreSQL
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
