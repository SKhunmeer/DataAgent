/** Normalization and presentation helpers for saved RAG evaluation reports. */

export interface RagStrategyMetric {
  strategy: string;
  executed_components: string[];
  query_count: number;
  precision_at_k: number;
  recall_at_k: number;
  mrr: number;
  ndcg_at_k: number;
  hit_rate_at_k: number;
  insufficient_knowledge_accuracy: number;
  mean_retrieval_latency_ms: number;
  p95_retrieval_latency_ms: number;
  retrieval_failure_rate?: number;
  source_diversity?: number;
  duplicate_retrieval_rate?: number;
  context_coverage?: number;
  context_relevance?: number;
  tenant_filter_correctness?: number;
}

export interface RagSplitMetric {
  split: string;
  strategy: string;
  query_count: number;
  precision_at_k: number;
  recall_at_k: number;
  mrr: number;
  ndcg_at_k: number;
  hit_rate_at_k: number;
  insufficient_knowledge_accuracy: number;
  mean_retrieval_latency_ms: number;
  p95_retrieval_latency_ms: number;
  retrieval_failure_rate?: number;
  source_diversity?: number;
  duplicate_retrieval_rate?: number;
  context_coverage?: number;
  context_relevance?: number;
  tenant_filter_correctness?: number;
}

export interface RagDatasetStats {
  document_count: number;
  query_count: number;
  label_count: number;
  unanswerable_query_count: number;
  splits: Record<string, number>;
}

export interface RagEvaluationReport {
  dataset_version: string;
  evaluation_mode: string;
  embedding_is_synthetic: boolean;
  embedding_provider_kind: string;
  embedding_model: string;
  reranker_model: string | null;
  evaluated_at: string | null;
  evaluator_version: string | null;
  report_version: string | null;
  top_k: number;
  query_count: number;
  semantic_entailment_evaluated: boolean;
  execution_environment: Record<string, unknown>;
  retrieval_configuration: Record<string, unknown>;
  split_results: RagSplitMetric[];
  strategies: RagStrategyMetric[];
  failed_query_ids: string[];
  weak_query_ids: string[];
  dataset: RagDatasetStats;
  source_file: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function normalizeStrategy(raw: unknown): RagStrategyMetric | null {
  if (!isRecord(raw)) return null;
  const strategy = asString(raw.strategy);
  if (!strategy) return null;
  return {
    strategy,
    executed_components: asStringArray(raw.executed_components),
    query_count: asNumber(raw.query_count),
    precision_at_k: asNumber(raw.precision_at_k),
    recall_at_k: asNumber(raw.recall_at_k),
    mrr: asNumber(raw.mrr),
    ndcg_at_k: asNumber(raw.ndcg_at_k),
    hit_rate_at_k: asNumber(raw.hit_rate_at_k),
    insufficient_knowledge_accuracy: asNumber(raw.insufficient_knowledge_accuracy),
    mean_retrieval_latency_ms: asNumber(raw.mean_retrieval_latency_ms),
    p95_retrieval_latency_ms: asNumber(raw.p95_retrieval_latency_ms),
    retrieval_failure_rate:
      typeof raw.retrieval_failure_rate === "number" ? raw.retrieval_failure_rate : undefined,
    source_diversity:
      typeof raw.source_diversity === "number" ? raw.source_diversity : undefined,
    duplicate_retrieval_rate:
      typeof raw.duplicate_retrieval_rate === "number"
        ? raw.duplicate_retrieval_rate
        : undefined,
    context_coverage:
      typeof raw.context_coverage === "number" ? raw.context_coverage : undefined,
    context_relevance:
      typeof raw.context_relevance === "number" ? raw.context_relevance : undefined,
    tenant_filter_correctness:
      typeof raw.tenant_filter_correctness === "number"
        ? raw.tenant_filter_correctness
        : undefined,
  };
}

function normalizeSplit(raw: unknown): RagSplitMetric | null {
  if (!isRecord(raw)) return null;
  const strategy = asString(raw.strategy);
  const split = asString(raw.split);
  if (!strategy || !split) return null;
  const base = normalizeStrategy(raw);
  if (!base) return null;
  return { ...base, strategy, split };
}

function collectMetrics(raw: unknown): unknown[] {
  if (Array.isArray(raw)) return raw;
  if (isRecord(raw)) return Object.values(raw);
  return [];
}

export function normalizeRagReport(
  raw: unknown,
  datasetRaw: unknown,
  sourceFile = "evals/reports/rag-v5-postgres-latency.json",
): RagEvaluationReport {
  if (!isRecord(raw)) throw new Error("Evaluation report is not a JSON object.");
  const strategies = collectMetrics(raw.strategies)
    .map(normalizeStrategy)
    .filter((item): item is RagStrategyMetric => item !== null);
  if (strategies.length === 0) throw new Error("Evaluation report has no strategy metrics.");
  const splitResults = collectMetrics(raw.split_results)
    .map(normalizeSplit)
    .filter((item): item is RagSplitMetric => item !== null);

  const dataset = isRecord(datasetRaw) ? datasetRaw : {};
  const queries = Array.isArray(dataset.queries) ? dataset.queries : [];
  const documents = Array.isArray(dataset.documents) ? dataset.documents : [];
  const splitCounts: Record<string, number> = {};
  let labelCount = 0;
  let unanswerableCount = 0;
  for (const query of queries) {
    if (!isRecord(query)) continue;
    const split = asString(query.split, "unknown");
    splitCounts[split] = (splitCounts[split] ?? 0) + 1;
    if (Array.isArray(query.relevant_chunks)) labelCount += query.relevant_chunks.length;
    if (query.insufficient_knowledge === true) unanswerableCount += 1;
  }

  return {
    dataset_version: asString(raw.dataset_version, "unknown"),
    evaluation_mode: asString(raw.evaluation_mode, "unknown"),
    embedding_is_synthetic: raw.embedding_is_synthetic === true,
    embedding_provider_kind: asString(raw.embedding_provider_kind, "unknown"),
    embedding_model: asString(raw.embedding_model, "unknown"),
    reranker_model: typeof raw.reranker_model === "string" ? raw.reranker_model : null,
    evaluated_at: typeof raw.evaluated_at === "string" ? raw.evaluated_at : null,
    evaluator_version:
      typeof raw.evaluator_version === "string" ? raw.evaluator_version : null,
    report_version: typeof raw.report_version === "string" ? raw.report_version : null,
    top_k: asNumber(raw.top_k, 5),
    query_count: asNumber(raw.query_count, queries.length),
    semantic_entailment_evaluated: raw.semantic_entailment_evaluated === true,
    execution_environment: isRecord(raw.execution_environment)
      ? raw.execution_environment
      : {},
    retrieval_configuration: isRecord(raw.retrieval_configuration)
      ? raw.retrieval_configuration
      : {},
    split_results: splitResults,
    strategies,
    failed_query_ids: asStringArray(raw.failed_query_ids),
    weak_query_ids: asStringArray(raw.weak_query_ids),
    dataset: {
      document_count: documents.length,
      query_count: queries.length,
      label_count: labelCount,
      unanswerable_query_count: unanswerableCount,
      splits: splitCounts,
    },
    source_file: sourceFile,
  };
}

export function formatMetric(value: number, digits = 3): string {
  return Number.isFinite(value) ? value.toFixed(digits) : "—";
}

export function formatLatencyMs(value: number): string {
  if (!Number.isFinite(value)) return "—";
  return value >= 100 ? `${value.toFixed(0)} ms` : `${value.toFixed(2)} ms`;
}

export function strategyLabel(strategy: string): string {
  switch (strategy) {
    case "dense":
      return "Dense";
    case "sparse":
      return "Sparse";
    case "hybrid":
      return "Hybrid";
    case "hybrid_reranked":
      return "Hybrid + rerank";
    case "hybrid_mmr":
      return "Hybrid + MMR";
    case "hybrid_reranked_mmr":
      return "Hybrid + rerank + MMR";
    default:
      return strategy.replaceAll("_", " ");
  }
}

export function splitLabel(split: string): string {
  if (split === "dev") return "Development";
  if (split === "heldout" || split === "held_out" || split === "test") return "Held-out";
  return split.replaceAll("_", " ");
}
