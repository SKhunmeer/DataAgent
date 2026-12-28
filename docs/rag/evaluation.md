# DataSentinel RAG evaluation methodology

## Purpose and separation

This package evaluates historical-knowledge retrieval, not root-cause
diagnosis. It is separate from `backend/app/evaluation`, which scores
investigation predictions. Retrieval ground truth is used only by this offline
runner and is not used to build a query or production retrieval response.

The versioned dataset is
`backend/app/rag/evaluation/datasets/v1/retrieval.json`. It includes ten
pipeline-failure categories plus an insufficient-knowledge query, exact
technical identifiers, irrelevant and similar-but-incorrect material,
conflicting historical material, and tenant distractors. IDs are stable fixture
identifiers. Dataset validation rejects invalid references and obvious
credential-shaped content.

## Metrics

For a query with ranked IDs `R` and the labelled relevant set `G`:

- **Precision@K** = `|R[:K] ∩ G| / K` (missing result slots count as non-relevant).
- **Recall@K** = `|R[:K] ∩ G| / |G|`; it is unavailable if there are no relevant
  labels.
- **MRR** is the reciprocal rank of the first relevant result, or zero if none
  was retrieved.
- **nDCG@K** uses the dataset's graded relevance labels and logarithmic rank
  discount, normalized against ideal order.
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

`--measure-latency` records wall-clock mean latency per strategy. It is off by
default so default reports stay byte-for-byte reproducible; baseline latency was
not captured with the old report contract, so the comparison table uses N/A for
that baseline.

## Recorded baseline and optimized results

Dataset `rag-v1`, `top_k=5`, deterministic hash embedder, same configuration.
PostgreSQL mode exercises ingestion, repository and production retrieval. The
remaining gap to perfect retrieval is the insufficient-knowledge query: metrics
that average over all queries include it with zero relevance recall.

| Strategy | Mode | Metric | Before | After |
| --- | --- | --- | ---: | ---: |
| sparse | PostgreSQL | MRR | 0.864 | 0.909 |
| sparse | PostgreSQL | nDCG@5 | 0.876 | 0.909 |
| sparse | PostgreSQL | MAP | 0.950 | 1.000 |
| sparse | PostgreSQL | insufficient-knowledge accuracy | 0.909 | 1.000 |
| hybrid | PostgreSQL | MRR | 0.864 | 0.909 |
| hybrid | PostgreSQL | nDCG@5 | 0.876 | 0.909 |
| hybrid | PostgreSQL | MAP | 0.950 | 1.000 |
| hybrid | PostgreSQL | insufficient-knowledge accuracy | 0.909 | 1.000 |
| hybrid_reranked | PostgreSQL | MRR | 0.818 | 0.864 |
| mmr | PostgreSQL | MRR | 0.848 | 0.864 |
| dense | PostgreSQL | MRR / recall@5 / insufficient | 0.818 / 0.909 / 0.909 | unchanged |
| hybrid | PostgreSQL | mean retrieval latency | N/A | 8.88 ms (measured once) |
| hybrid | fixture | mean retrieval latency | N/A | 0.58 ms (measured once) |

Recall@5 and Precision@5 stayed unchanged: Precision@5 is capped by one
labelled relevant document per five slots, and the dense-only fixture embedder
cannot distinguish the insufficient query from the schema-drift query without
losing recall. Dense was therefore left unchanged rather than weakened.
Answer faithfulness and citation correctness need a live LLM judge or live
provider run and remain unmeasured here; `semantic_entailment_evaluated` stays
false.

ID overlap does not prove semantic support or entailment. There is no semantic
judge in this task. Retrieval latency, embedding latency, provider token usage
and costs are not produced by this offline fixture runner; absent measurements
remain null in the report.

## Run and reproduce

From `backend/`:

```sh
python -m app.rag.evaluation.runner --output /tmp/datasentinel-rag-report.json \
  --evaluated-at 2025-01-01T00:00:00Z
```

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
