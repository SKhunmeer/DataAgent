import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  formatLatencyMs,
  formatMetric,
  normalizeRagReport,
  splitLabel,
  strategyLabel,
} from "../lib/evaluation";

function readFirstExisting(relativePaths: string[]): string | null {
  const roots = [process.cwd(), path.resolve(process.cwd(), ".."), path.resolve(__dirname, "../../..")];
  for (const root of roots) {
    for (const relativePath of relativePaths) {
      try {
        return readFileSync(path.join(root, relativePath), "utf8");
      } catch {
        // Try the next candidate path.
      }
    }
  }
  return null;
}

test("normalizeRagReport handles array and record strategy payloads", () => {
  const report = normalizeRagReport(
    {
      dataset_version: "test-v1",
      evaluation_mode: "fixture",
      embedding_is_synthetic: true,
      embedding_provider_kind: "synthetic_test_double",
      embedding_model: "hash",
      reranker_model: null,
      query_count: 2,
      top_k: 5,
      strategies: [
        {
          strategy: "dense",
          executed_components: ["dense"],
          query_count: 2,
          precision_at_k: 0.5,
          recall_at_k: 1,
          mrr: 0.75,
          ndcg_at_k: 0.8,
          hit_rate_at_k: 1,
          insufficient_knowledge_accuracy: 0.5,
          mean_retrieval_latency_ms: 10,
          p95_retrieval_latency_ms: 12,
        },
      ],
      split_results: {
        first: {
          split: "dev",
          strategy: "dense",
          query_count: 2,
          precision_at_k: 0.5,
          recall_at_k: 1,
          mrr: 0.75,
          ndcg_at_k: 0.8,
          hit_rate_at_k: 1,
          insufficient_knowledge_accuracy: 0.5,
          mean_retrieval_latency_ms: 10,
          p95_retrieval_latency_ms: 12,
        },
      },
    },
    {
      documents: [{ chunk_id: "a" }, { chunk_id: "b" }],
      queries: [
        { split: "dev", relevant_chunks: [{}, {}], insufficient_knowledge: false },
        { split: "heldout", relevant_chunks: [], insufficient_knowledge: true },
      ],
    },
    "fixture.json",
  );

  assert.equal(report.dataset_version, "test-v1");
  assert.equal(report.embedding_is_synthetic, true);
  assert.equal(report.strategies.length, 1);
  assert.equal(report.split_results.length, 1);
  assert.equal(report.split_results[0]?.split, "dev");
  assert.deepEqual(report.dataset, {
    document_count: 2,
    query_count: 2,
    label_count: 2,
    unanswerable_query_count: 1,
    splits: { dev: 1, heldout: 1 },
  });
  assert.equal(report.source_file, "fixture.json");
});

test("normalizeRagReport rejects reports without strategy metrics", () => {
  assert.throws(() => normalizeRagReport({ strategies: [] }, null), /no strategy metrics/i);
  assert.throws(() => normalizeRagReport("not-an-object", null), /not a JSON object/i);
});

test("metric formatting and labels are stable", () => {
  assert.equal(formatMetric(0.885613), "0.886");
  assert.equal(formatLatencyMs(10.445), "10.45 ms");
  assert.equal(formatLatencyMs(100.4), "100 ms");
  assert.equal(strategyLabel("hybrid_reranked_mmr"), "Hybrid + rerank + MMR");
  assert.equal(splitLabel("dev"), "Development");
  assert.equal(splitLabel("heldout"), "Held-out");
});

test("actual saved rag-v5 report loads with all six strategies and dataset counts", (context) => {
  const reportText = readFirstExisting(["evals/reports/rag-v5-postgres-latency.json"]);
  const datasetText = readFirstExisting([
    "backend/app/rag/evaluation/datasets/v5/retrieval.json",
  ]);
  if (reportText === null || datasetText === null) {
    context.skip("Saved rag-v5 report or dataset not present in this checkout.");
    return;
  }
  const report = normalizeRagReport(
    JSON.parse(reportText) as unknown,
    JSON.parse(datasetText) as unknown,
    "evals/reports/rag-v5-postgres-latency.json",
  );

  assert.equal(report.dataset_version, "rag-v5");
  assert.equal(report.embedding_is_synthetic, true);
  assert.equal(report.strategies.length, 6);
  assert.ok(report.strategies.some((item) => item.strategy === "hybrid_reranked_mmr"));
  assert.ok(report.split_results.some((item) => item.split === "heldout"));
  assert.equal(report.dataset.document_count, 99);
  assert.equal(report.dataset.query_count, 163);
  assert.equal(report.dataset.splits.dev, 115);
  assert.equal(report.dataset.splits.heldout, 48);
  assert.equal(report.dataset.label_count, 187);
  assert.equal(report.dataset.unanswerable_query_count, 10);
});
