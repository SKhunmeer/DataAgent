"use client";

import { FormEvent, useState } from "react";

import { InvestigationView } from "@/components/InvestigationView";
import {
  ActivityIcon,
  AlertIcon,
  ArrowUpRightIcon,
  ClockIcon,
  FileTextIcon,
  PlusIcon,
  RefreshIcon,
  SparkIcon,
} from "@/components/icons";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorAlert,
  JobBadge,
  SectionHeading,
  Spinner,
  StatusBadge,
  inputClass,
  labelClass,
} from "@/components/ui";
import { formatDateTime, formatDuration } from "@/lib/format";
import type { EvidenceCreateInput } from "@/lib/resources";
import type {
  EvidenceOut,
  IncidentDetailOut,
  InvestigationResult,
  JobOut,
  PipelineRunOut,
} from "@/lib/types";
import {
  allowedNextStatuses,
  formatStatus,
  isTerminalJobStatus,
  jobStatusLabel,
} from "@/lib/workflows";

const EVIDENCE_TYPES = [
  "pipeline_logs",
  "task_failure",
  "error_message",
  "stack_trace",
  "execution_metadata",
  "pipeline_configuration",
  "historical_runs",
  "schema_snapshot",
  "lineage",
  "manual_note",
];

type DetailTab = "investigation" | "evidence" | "context";

function EvidenceCard({ item }: { item: EvidenceOut }) {
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-slate-900">{item.title}</p>
          <p className="mt-1 text-[11px] text-slate-500">
            {formatStatus(item.evidence_type)} · source: {item.source}
            {item.source_ref ? (
              <>
                {" "}
                · <span className="font-mono">{item.source_ref}</span>
              </>
            ) : null}
            {" "}
            · {formatDateTime(item.collected_at)}
          </p>
        </div>
        <Badge tone="green">verified incident evidence</Badge>
      </div>
      {item.content ? (
        <pre className="mt-2.5 max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-slate-50 p-2.5 font-mono text-xs leading-5 text-slate-800">
          {item.content}
        </pre>
      ) : item.content_ref ? (
        <p className="mt-2 break-all font-mono text-xs text-slate-500">
          Content reference: {item.content_ref}
        </p>
      ) : (
        <p className="mt-2 text-xs text-slate-500">No content stored for this evidence item.</p>
      )}
    </li>
  );
}

function LinkedRunCard({
  run,
  error,
}: {
  run: PipelineRunOut | null;
  error: string | null;
}) {
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!run) {
    return (
      <p className="rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-3 text-sm text-slate-500">
        This incident is not linked to a pipeline execution.
      </p>
    );
  }
  const failedTasks = run.task_runs.filter(
    (task) => task.status === "failed" || task.status === "upstream_failed",
  );
  return (
    <div className="rounded-lg border border-slate-200">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/70 px-3.5 py-2.5">
        <div>
          <p className="font-mono text-xs font-medium text-slate-800">{run.external_run_id}</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Started {formatDateTime(run.started_at)} · duration{" "}
            {formatDuration(run.started_at, run.ended_at)}
          </p>
        </div>
        <StatusBadge value={run.status} dot />
      </div>
      <div className="p-3.5">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Task runs ({run.task_runs.length})
        </p>
        {run.task_runs.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">No task runs were recorded for this run.</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {run.task_runs.map((task) => (
              <li key={task.id} className="rounded-md border border-slate-200 p-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="break-all font-mono font-medium text-slate-800">
                    {task.external_task_run_id}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="text-slate-500">try {task.try_number}</span>
                    <StatusBadge value={task.status} />
                  </span>
                </div>
                {task.error_summary ? (
                  <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-slate-900 px-2.5 py-2 font-mono text-[11px] leading-5 text-slate-100">
                    {task.error_summary}
                  </pre>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {failedTasks.length > 0 ? (
          <p className="mt-3 flex items-center gap-1.5 text-xs text-red-700">
            <AlertIcon className="h-3.5 w-3.5" />
            {failedTasks.length} failed task{failedTasks.length === 1 ? "" : "s"} in this execution.
          </p>
        ) : null}
      </div>
    </div>
  );
}

export function IncidentDetailView({
  detail,
  pipelineName,
  linkedRun,
  linkedRunError,
  canWrite,
  busy,
  investigating,
  job,
  investigations,
  selectedResult,
  onSelectResult,
  onStatusChange,
  onAddEvidence,
  onInvestigate,
}: {
  detail: IncidentDetailOut;
  pipelineName: string | null;
  linkedRun: PipelineRunOut | null;
  linkedRunError: string | null;
  canWrite: boolean;
  busy: boolean;
  investigating: boolean;
  job: JobOut | null;
  investigations: InvestigationResult[];
  selectedResult: InvestigationResult | null;
  onSelectResult: (result: InvestigationResult) => void;
  onStatusChange: (status: string) => void;
  onAddEvidence: (payload: EvidenceCreateInput) => Promise<boolean>;
  onInvestigate: () => void;
}) {
  const [tab, setTab] = useState<DetailTab>("investigation");
  const [evidenceType, setEvidenceType] = useState("error_message");
  const [evidenceTitle, setEvidenceTitle] = useState("");
  const [evidenceSource, setEvidenceSource] = useState("manual");
  const [evidenceContent, setEvidenceContent] = useState("");
  const [evidenceBusy, setEvidenceBusy] = useState(false);

  const jobActive = job !== null && !isTerminalJobStatus(job.status);
  const nextStatuses = allowedNextStatuses(detail.status);
  const tabs: Array<{ id: DetailTab; label: string; count?: number }> = [
    { id: "investigation", label: "AI investigation" },
    { id: "evidence", label: "Evidence", count: detail.evidence.length },
    { id: "context", label: "Context" },
  ];

  async function handleEvidenceSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite) return;
    setEvidenceBusy(true);
    try {
      const ok = await onAddEvidence({
        evidence_type: evidenceType,
        source: evidenceSource,
        title: evidenceTitle,
        content: evidenceContent || undefined,
      });
      if (ok) {
        setEvidenceTitle("");
        setEvidenceContent("");
      }
    } finally {
      setEvidenceBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-slate-900">
                {detail.title}
              </h2>
              <StatusBadge value={detail.severity} />
              <StatusBadge value={detail.status} dot />
            </div>
            <p className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
              <span>Pipeline: {pipelineName ?? detail.pipeline_id}</span>
              <span>Opened {formatDateTime(detail.opened_at)}</span>
              <span>Source: {detail.source}</span>
              {detail.external_ref ? (
                <span className="font-mono">Ref: {detail.external_ref}</span>
              ) : null}
            </p>
          </div>
        </div>

        {detail.description ? (
          <p className="mt-2.5 text-sm leading-6 text-slate-700">{detail.description}</p>
        ) : null}
        {detail.error_summary ? (
          <pre className="mt-3 overflow-x-auto whitespace-pre-wrap rounded-lg bg-slate-900 px-3.5 py-2.5 font-mono text-xs leading-5 text-slate-100">
            {detail.error_summary}
          </pre>
        ) : null}

        {canWrite && nextStatuses.length > 0 ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-slate-500">Move lifecycle to:</span>
            {nextStatuses.map((nextStatus) => (
              <Button
                key={nextStatus}
                size="sm"
                disabled={busy}
                onClick={() => onStatusChange(nextStatus)}
              >
                {formatStatus(nextStatus)}
              </Button>
            ))}
          </div>
        ) : null}
      </div>

      <div className="border-b border-slate-200">
        <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Incident sections">
          {tabs.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}
              className={`relative whitespace-nowrap px-3 pb-2.5 pt-1 text-sm font-medium transition ${
                tab === item.id
                  ? "text-blue-700"
                  : "text-slate-500 hover:text-slate-800"
              }`}
            >
              {item.label}
              {typeof item.count === "number" ? (
                <span className="ml-1.5 rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                  {item.count}
                </span>
              ) : null}
              {tab === item.id ? (
                <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-blue-600" />
              ) : null}
            </button>
          ))}
        </div>
      </div>

      {tab === "investigation" ? (
        <div className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                  <SparkIcon className="h-4 w-4 text-blue-600" />
                  AI-assisted investigation
                </p>
                <p className="mt-0.5 text-xs text-slate-500">
                  Runs asynchronously. Verified evidence stays separate from model conclusions.
                </p>
              </div>
              <Button
                variant="primary"
                onClick={onInvestigate}
                disabled={investigating || jobActive}
              >
                {investigating ? (
                  <Spinner />
                ) : jobActive ? (
                  <Spinner />
                ) : (
                  <SparkIcon className="h-4 w-4" />
                )}
                {investigating
                  ? "Starting..."
                  : job?.status === "queued"
                    ? "Queued..."
                    : job?.status === "running"
                      ? "Investigating..."
                      : selectedResult
                        ? "Run new investigation"
                        : "Run investigation"}
              </Button>
            </div>
            {job !== null ? (
              <div className="mt-2.5 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <span>Latest job:</span>
                <JobBadge status={job.status} />
                <span>
                  attempt {job.attempts}/{job.max_attempts}
                </span>
                {jobActive ? (
                  <span className="inline-flex items-center gap-1 text-slate-500">
                    <RefreshIcon className="h-3.5 w-3.5 animate-spin" />
                    Checking status automatically
                  </span>
                ) : null}
              </div>
            ) : null}
            {job?.status === "failed" && job.last_error ? (
              <p className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-2 text-xs text-amber-900">
                Job error: {job.last_error}
              </p>
            ) : null}
          </div>

          {investigations.length > 0 ? (
            <div>
              <p className="text-xs font-medium text-slate-500">
                Saved runs ({investigations.length}) — select one to inspect
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {investigations.map((item, index) => (
                  <button
                    key={item.investigation_id}
                    type="button"
                    onClick={() => onSelectResult(item)}
                    className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                      selectedResult?.investigation_id === item.investigation_id
                        ? "border-blue-300 bg-blue-50 text-blue-800"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                    }`}
                  >
                    {index === 0 ? "Latest" : `Run ${investigations.length - index}`} ·{" "}
                    {formatStatus(item.grounding_status)}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {selectedResult ? (
            <InvestigationView result={selectedResult} evidence={detail.evidence} />
          ) : jobActive ? (
            <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center">
              <Spinner className="mx-auto h-5 w-5 text-blue-600" />
              <p className="mt-2 text-sm font-medium text-slate-800">
                Investigation {jobStatusLabel(job?.status ?? "queued").toLowerCase()}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Results appear here when the background job finishes.
              </p>
            </div>
          ) : job?.status === "failed" ? (
            <EmptyState
              compact
              icon={<AlertIcon className="h-6 w-6" />}
              title="Investigation failed before saving a result"
              description="Review the job error above, then start a new investigation."
            />
          ) : (
            <EmptyState
              compact
              icon={<ActivityIcon className="h-6 w-6" />}
              title="No investigation results yet"
              description="Run an investigation to generate grounded hypotheses from this incident's evidence and historical knowledge."
            />
          )}
        </div>
      ) : null}

      {tab === "evidence" ? (
        <div className="space-y-4">
          <SectionHeading
            title="Attached evidence"
            count={detail.evidence.length}
            description="Stored technical context. These items are verified workspace records, not model output."
          />
          {detail.evidence.length === 0 ? (
            <EmptyState
              compact
              icon={<FileTextIcon className="h-6 w-6" />}
              title="No evidence attached"
              description="You can investigate without evidence, but the result will abstain. Attach logs, errors, or notes for a grounded result."
            />
          ) : (
            <ul className="space-y-2.5">
              {detail.evidence.map((item) => (
                <EvidenceCard key={item.id} item={item} />
              ))}
            </ul>
          )}

          {canWrite ? (
            <Card padding="p-4" className="bg-slate-50/70">
              <p className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                <PlusIcon className="h-4 w-4" />
                Attach evidence
              </p>
              <form onSubmit={handleEvidenceSubmit} className="mt-3 grid gap-3 md:grid-cols-2">
                <label className={labelClass}>
                  Evidence type
                  <select
                    value={evidenceType}
                    onChange={(event) => setEvidenceType(event.target.value)}
                    className={inputClass}
                  >
                    {EVIDENCE_TYPES.map((item) => (
                      <option key={item} value={item}>
                        {formatStatus(item)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  Source
                  <input
                    required
                    value={evidenceSource}
                    onChange={(event) => setEvidenceSource(event.target.value)}
                    placeholder="manual, airflow, dbt..."
                    className={inputClass}
                  />
                </label>
                <label className={`${labelClass} md:col-span-2`}>
                  Title
                  <input
                    required
                    value={evidenceTitle}
                    onChange={(event) => setEvidenceTitle(event.target.value)}
                    placeholder="Warehouse error log"
                    className={inputClass}
                  />
                </label>
                <label className={`${labelClass} md:col-span-2`}>
                  Content
                  <textarea
                    rows={4}
                    value={evidenceContent}
                    onChange={(event) => setEvidenceContent(event.target.value)}
                    placeholder="Paste relevant logs, errors, or notes..."
                    className={`${inputClass} font-mono text-xs`}
                  />
                </label>
                <div className="md:col-span-2">
                  <Button type="submit" variant="primary" disabled={busy || evidenceBusy}>
                    {evidenceBusy ? <Spinner /> : <PlusIcon className="h-4 w-4" />}
                    {evidenceBusy ? "Attaching..." : "Attach evidence"}
                  </Button>
                </div>
              </form>
            </Card>
          ) : null}
        </div>
      ) : null}

      {tab === "context" ? (
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-lg border border-slate-200 p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Incident ID
              </p>
              <p className="mt-1 break-all font-mono text-xs text-slate-700">{detail.id}</p>
            </div>
            <div className="rounded-lg border border-slate-200 p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Pipeline
              </p>
              <p className="mt-1 text-sm text-slate-800">
                {pipelineName ?? detail.pipeline_id}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Failure classification
              </p>
              <p className="mt-1 text-sm text-slate-800">
                {detail.failure_classification ?? "Not provided"}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Lifecycle
              </p>
              <p className="mt-1 text-sm text-slate-800">
                Opened {formatDateTime(detail.opened_at)}
                {detail.resolved_at ? ` · Resolved ${formatDateTime(detail.resolved_at)}` : ""}
                {detail.closed_at ? ` · Closed ${formatDateTime(detail.closed_at)}` : ""}
              </p>
            </div>
          </div>

          <div>
            <SectionHeading
              title="Linked pipeline execution"
              description="Execution details fetched by the run ID attached to this incident."
            />
            <div className="mt-3">
              <LinkedRunCard run={linkedRun} error={linkedRunError} />
            </div>
          </div>

          {Object.keys(detail.metadata).length > 0 ? (
            <div>
              <SectionHeading title="Metadata" />
              <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 font-mono text-xs leading-5 text-slate-100">
                {JSON.stringify(detail.metadata, null, 2)}
              </pre>
            </div>
          ) : null}

          <div className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs leading-5 text-slate-500">
            <ClockIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>
              Last updated {formatDateTime(detail.updated_at)}. Investigation evidence citations
              reference attached evidence IDs and historical knowledge citations reference
              document versions.
            </span>
          </div>
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <ArrowUpRightIcon className="h-3.5 w-3.5" />
            Use the Evidence and AI investigation tabs to manage this incident.
          </div>
        </div>
      ) : null}
    </div>
  );
}
