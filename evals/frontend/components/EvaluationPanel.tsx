"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import {
  AlertIcon,
  CheckCircleIcon,
  EvaluationIcon,
  InfoIcon,
  RefreshIcon,
  SearchIcon,
} from "@/components/icons";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorAlert,
  LoadingRows,
  PageHeader,
  SectionHeading,
  StatCard,
  cn,
} from "@/components/ui";
import { apiFetchRoot, errorMessage } from "@/lib/api";
import {
  formatLatencyMs,
  formatMetric,
  splitLabel,
  strategyLabel,
  type RagEvaluationReport,
  type RagSplitMetric,
  type RagStrategyMetric,
} from "@/lib/evaluation";
import { formatDateTime } from "@/lib/format";

function MetricCell({
  value,
  format,
  highlight = false,
}: {
  value: number;
  format: "metric" | "latency";
  highlight?: boolean;
}) {
  return (
    <td
      className={cn(
        "whitespace-nowrap px-3 py-2.5 text-right font-mono text-xs",
        highlight ? "font-semibold text-slate-900" : "text-slate-600",
      )}
    >
      {format === "metric" ? formatMetric(value) : formatLatencyMs(value)}
    </td>
  );
}

function StrategyTable({ strategies }: { strategies: RagStrategyMetric[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200">
      <table className="w-full min-w-[900px] text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500">
            <th className="px-4 py-2.5 font-semibold">Strategy</th>
            <th className="px-3 py-2.5 font-semibold">Executed components</th>
            <th className="px-3 py-2.5 text-right font-semibold">P@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">R@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">MRR</th>
            <th className="px-3 py-2.5 text-right font-semibold">nDCG@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">Hit@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">Insuff. acc</th>
            <th className="px-4 py-2.5 text-right font-semibold">Mean latency</th>
            <th className="px-4 py-2.5 text-right font-semibold">P95 latency</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {strategies.map((item) => (
            <tr key={item.strategy} className="hover:bg-slate-50/70">
              <td className="px-4 py-2.5">
                <p className="font-medium text-slate-900">{strategyLabel(item.strategy)}</p>
                <p className="font-mono text-[11px] text-slate-400">{item.strategy}</p>
              </td>
              <td className="px-3 py-2.5">
                <div className="flex flex-wrap gap-1">
                  {item.executed_components.map((component) => (
                    <Badge key={component} tone="slate">
                      {component}
                    </Badge>
                  ))}
                </div>
              </td>
              <MetricCell value={item.precision_at_k} format="metric" />
              <MetricCell value={item.recall_at_k} format="metric" highlight />
              <MetricCell value={item.mrr} format="metric" />
              <MetricCell value={item.ndcg_at_k} format="metric" highlight />
              <MetricCell value={item.hit_rate_at_k} format="metric" />
              <MetricCell value={item.insufficient_knowledge_accuracy} format="metric" />
              <MetricCell value={item.mean_retrieval_latency_ms} format="latency" />
              <MetricCell value={item.p95_retrieval_latency_ms} format="latency" />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SplitTable({ rows }: { rows: RagSplitMetric[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200">
      <table className="w-full min-w-[760px] text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500">
            <th className="px-4 py-2.5 font-semibold">Strategy</th>
            <th className="px-3 py-2.5 text-right font-semibold">Queries</th>
            <th className="px-3 py-2.5 text-right font-semibold">P@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">R@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">MRR</th>
            <th className="px-3 py-2.5 text-right font-semibold">nDCG@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">Hit@5</th>
            <th className="px-3 py-2.5 text-right font-semibold">Insuff. acc</th>
            <th className="px-4 py-2.5 text-right font-semibold">Mean</th>
            <th className="px-4 py-2.5 text-right font-semibold">P95</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((item) => (
            <tr key={`${item.split}-${item.strategy}`} className="hover:bg-slate-50/70">
              <td className="px-4 py-2.5">
                <p className="font-medium text-slate-900">{strategyLabel(item.strategy)}</p>
                <p className="font-mono text-[11px] text-slate-400">{item.strategy}</p>
              </td>
              <td className="px-3 py-2.5 text-right font-mono text-xs text-slate-600">
                {item.query_count}
              </td>
              <MetricCell value={item.precision_at_k} format="metric" />
              <MetricCell value={item.recall_at_k} format="metric" />
              <MetricCell value={item.mrr} format="metric" />
              <MetricCell value={item.ndcg_at_k} format="metric" highlight />
              <MetricCell value={item.hit_rate_at_k} format="metric" />
              <MetricCell value={item.insufficient_knowledge_accuracy} format="metric" />
              <MetricCell value={item.mean_retrieval_latency_ms} format="latency" />
              <MetricCell value={item.p95_retrieval_latency_ms} format="latency" />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function EvaluationPanel() {
  const [report, setReport] = useState<RagEvaluationReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const next = await apiFetchRoot<RagEvaluationReport>("/api/rag-evaluation");
      setReport(next);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void load();
    }, 0);
    return () => clearTimeout(timer);
  }, [load]);

  const splitGroups = useMemo(() => {
    if (!report) return [];
    const groups = new Map<string, RagSplitMetric[]>();
    for (const row of report.split_results) {
      const current = groups.get(row.split) ?? [];
      current.push(row);
      groups.set(row.split, current);
    }
    return Array.from(groups.entries()).map(([split, rows]) => ({
      split,
      rows,
    }));
  }, [report]);

  if (loading && report === null) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="RAG evaluation"
          title="Retrieval benchmark"
          description="Loaded from the saved RAG evaluation report in this repository."
        />
        <Card>
          <LoadingRows label="Loading saved RAG evaluation report..." />
        </Card>
      </div>
    );
  }

  if (error && report === null) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="RAG evaluation"
          title="Retrieval benchmark"
          description="Loaded from the saved RAG evaluation report in this repository."
        />
        <ErrorAlert>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>{error}</span>
            <Button size="sm" onClick={() => void load()}>
              <RefreshIcon className="h-3.5 w-3.5" />
              Try again
            </Button>
          </div>
        </ErrorAlert>
        <EmptyState
          icon={<SearchIcon className="h-7 w-7" />}
          title="No benchmark data is shown without a saved report"
          description="DataAgent does not fabricate evaluation metrics. Run the RAG evaluation runner to produce a report, then set RAG_EVALUATION_REPORT_PATH if it is stored outside evals/reports."
        />
      </div>
    );
  }

  if (!report) return null;

  const isSynthetic =
    report.embedding_is_synthetic ||
    report.embedding_provider_kind.includes("synthetic") ||
    report.evaluation_mode.includes("test_double");
  const splits = report.dataset.splits;
  const sortedGroupOrder = Object.keys(splits).length > 0
    ? Object.keys(splits)
    : splitGroups.map((group) => group.split);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="RAG evaluation"
        title="Retrieval benchmark"
        description="Saved benchmark results for the RAG retrieval strategies. Values are read directly from the committed evaluation report; no live evaluation is started by this page."
        actions={
          <Button onClick={() => void load()} disabled={loading}>
            <RefreshIcon className="h-4 w-4" />
            Refresh report
          </Button>
        }
      />

      {error ? <ErrorAlert>{error}</ErrorAlert> : null}

      <div
        className={cn(
          "flex items-start gap-3 rounded-xl border px-4 py-3.5 text-sm",
          isSynthetic
            ? "border-amber-300 bg-amber-50 text-amber-950"
            : "border-blue-200 bg-blue-50 text-blue-900",
        )}
      >
        {isSynthetic ? (
          <AlertIcon className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" />
        ) : (
          <InfoIcon className="mt-0.5 h-5 w-5 shrink-0 text-blue-600" />
        )}
        <div>
          <p className="font-semibold">
            {isSynthetic
              ? "Synthetic deterministic evaluation — not live semantic retrieval quality"
              : "Real-provider semantic evaluation report"}
          </p>
          <p className="mt-1 leading-6 opacity-90">
            {isSynthetic
              ? "These results use deterministic test doubles for embeddings and reranking against the PostgreSQL retrieval path. Treat them as benchmark regression data, not evidence of production semantic quality."
              : "This report records a real-provider evaluation configuration. Review the model and retrieval configuration below before drawing conclusions."}
          </p>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
            <span>
              <strong>Mode:</strong> <span className="font-mono">{report.evaluation_mode}</span>
            </span>
            <span>
              <strong>Embedding provider:</strong>{" "}
              <span className="font-mono">{report.embedding_provider_kind}</span>
            </span>
            <span>
              <strong>Embedding model:</strong>{" "}
              <span className="font-mono">{report.embedding_model}</span>
            </span>
            <span>
              <strong>Reranker:</strong>{" "}
              <span className="font-mono">{report.reranker_model ?? "none"}</span>
            </span>
          </div>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Dataset version"
          value={report.dataset_version}
          hint={report.evaluated_at ? `Evaluated ${formatDateTime(report.evaluated_at)}` : "Evaluation timestamp not recorded"}
          tone="blue"
          icon={<EvaluationIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Documents / queries"
          value={`${report.dataset.document_count || "—"} / ${report.dataset.query_count || report.query_count}`}
          hint={
            report.dataset.label_count > 0
              ? `${report.dataset.label_count} relevance labels · ${report.dataset.unanswerable_query_count} unanswerable`
              : "Dataset statistics not available"
          }
          tone="slate"
          icon={<SearchIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Evaluation splits"
          value={
            splitGroups.length > 0
              ? splitGroups
                  .map((group) => `${group.split}: ${splits[group.split] ?? group.rows[0]?.query_count ?? 0}`)
                  .join(" · ")
              : "—"
          }
          hint="Query counts by development / held-out split"
          tone="green"
          icon={<CheckCircleIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Strategies compared"
          value={report.strategies.length}
          hint={`Top K = ${report.top_k} · semantic entailment ${report.semantic_entailment_evaluated ? "evaluated" : "not evaluated"}`}
          tone="amber"
          icon={<InfoIcon className="h-5 w-5" />}
        />
      </div>

      <Card>
        <SectionHeading
          title="All retrieval strategies"
          description={`Aggregate metrics across ${report.query_count} queries, top K = ${report.top_k}. Lower latency is better; higher retrieval metrics are better.`}
          count={report.strategies.length}
        />
        <div className="mt-4">
          <StrategyTable strategies={report.strategies} />
        </div>
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500">
          <span>Report source: <span className="font-mono">{report.source_file}</span></span>
          {report.evaluator_version ? <span>Evaluator: <span className="font-mono">{report.evaluator_version}</span></span> : null}
          {report.report_version ? <span>Contract: <span className="font-mono">{report.report_version}</span></span> : null}
        </div>
      </Card>

      {sortedGroupOrder.length > 0 ? (
        <div className="space-y-5">
          <SectionHeading
            title="Development and held-out results"
            description="Per-split results from the saved report. Held-out results are the more relevant check of generalization within this benchmark."
          />
          {sortedGroupOrder.map((split) => {
            const rows =
              splitGroups.find((group) => group.split === split)?.rows ??
              report.strategies.map((strategy) => ({
                ...strategy,
                split,
              }));
            if (rows.length === 0) return null;
            return (
              <Card key={split}>
                <SectionHeading
                  title={`${splitLabel(split)} split`}
                  count={splits[split] ?? rows[0]?.query_count ?? 0}
                  description="Comparison of all strategies on this split."
                />
                <div className="mt-4">
                  <SplitTable rows={rows} />
                </div>
              </Card>
            );
          })}
        </div>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <SectionHeading
            title="Retrieval configuration"
            description="Configuration recorded with the evaluation report."
          />
          {Object.keys(report.retrieval_configuration).length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">No retrieval configuration recorded.</p>
          ) : (
            <dl className="mt-3 divide-y divide-slate-100 rounded-lg border border-slate-200">
              {Object.entries(report.retrieval_configuration).map(([key, value]) => (
                <div key={key} className="flex items-start justify-between gap-4 px-3 py-2 text-xs">
                  <dt className="font-mono text-slate-500">{key}</dt>
                  <dd className="break-all text-right font-mono text-slate-800">
                    {typeof value === "object" && value !== null
                      ? JSON.stringify(value)
                      : String(value)}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </Card>

        <Card>
          <SectionHeading
            title="Evaluation notes"
            description="Scope and known limits recorded in the report."
          />
          <div className="mt-3 space-y-3 text-sm text-slate-700">
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Semantic entailment
              </p>
              <p className="mt-1 text-sm">
                {report.semantic_entailment_evaluated
                  ? "Semantic entailment evaluation is marked as evaluated in this report."
                  : "Semantic entailment was not evaluated in this report. Retrieval metrics measure ranking against dataset labels; they do not prove that generated answers are semantically supported."}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Latency
              </p>
              <p className="mt-1 text-sm">
                Latency values come from one saved run
                {Object.keys(report.execution_environment).length > 0
                  ? ` (${Object.entries(report.execution_environment)
                      .map(([key, value]) => `${key}=${String(value)}`)
                      .join(", ")})`
                  : ""}
                . They are not comparable across machines or environments.
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Query outcomes
              </p>
              <p className="mt-1 text-sm">
                Failed queries recorded: <strong>{report.failed_query_ids.length}</strong>. Weak
                queries flagged: <strong>{report.weak_query_ids.length}</strong>.
              </p>
              {report.failed_query_ids.length > 0 ? (
                <details className="mt-2">
                  <summary className="cursor-pointer text-xs font-medium text-blue-600 hover:underline">
                    Show failed query IDs
                  </summary>
                  <p className="mt-1.5 break-all font-mono text-[11px] text-slate-600">
                    {report.failed_query_ids.join(", ")}
                  </p>
                </details>
              ) : null}
              {report.weak_query_ids.length > 0 ? (
                <details className="mt-1.5">
                  <summary className="cursor-pointer text-xs font-medium text-blue-600 hover:underline">
                    Show weak query IDs
                  </summary>
                  <p className="mt-1.5 max-h-36 overflow-auto break-all font-mono text-[11px] leading-5 text-slate-600">
                    {report.weak_query_ids.join(", ")}
                  </p>
                </details>
              ) : null}
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}
