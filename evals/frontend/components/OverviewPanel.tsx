"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { AppView } from "@/components/AppShell";
import {
  ActivityIcon,
  AlertIcon,
  ArrowUpRightIcon,
  CheckCircleIcon,
  ClockIcon,
  DatabaseIcon,
  FileTextIcon,
  IncidentsIcon,
  PipelinesIcon,
  RefreshIcon,
} from "@/components/icons";
import {
  Button,
  Card,
  EmptyState,
  ErrorAlert,
  LoadingRows,
  PageHeader,
  SectionHeading,
  StatCard,
  StatusBadge,
} from "@/components/ui";
import { errorMessage } from "@/lib/api";
import { formatDateTime, formatDuration, formatRelativeTime, truncateId } from "@/lib/format";
import {
  getPipelineRun,
  listIncidents,
  listKnowledgeDocuments,
  listPipelines,
} from "@/lib/resources";
import type {
  IncidentOut,
  KnowledgeDocumentPage,
  PipelineOut,
  PipelineRunOut,
} from "@/lib/types";

const OPEN_STATUSES = [
  "new",
  "investigating",
  "needs_info",
  "awaiting_approval",
  "approved",
  "rejected",
  "recovering",
  "needs_attention",
] as const;

interface OverviewData {
  pipelines: PipelineOut[];
  recentIncidents: IncidentOut[];
  incidentTotal: number;
  statusCounts: Record<string, number>;
  knowledge: KnowledgeDocumentPage;
  linkedRuns: Array<{ incident: IncidentOut; run: PipelineRunOut }>;
}

export function OverviewPanel({
  onNavigate,
  onOpenIncident,
}: {
  onNavigate: (view: AppView) => void;
  onOpenIncident: (incidentId: string) => void;
}) {
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [pipelines, recentPage, knowledge, ...statusPages] = await Promise.all([
        listPipelines(),
        listIncidents({ limit: 6, offset: 0 }),
        listKnowledgeDocuments(100, 0),
        ...OPEN_STATUSES.map((status) => listIncidents({ status, limit: 1, offset: 0 })),
      ]);
      const statusCounts: Record<string, number> = {};
      OPEN_STATUSES.forEach((status, index) => {
        statusCounts[status] = statusPages[index]?.total ?? 0;
      });

      const runCandidates = recentPage.items
        .filter((incident) => incident.pipeline_run_id)
        .slice(0, 5);
      const runResults = await Promise.allSettled(
        runCandidates.map((incident) =>
          getPipelineRun(incident.pipeline_id, incident.pipeline_run_id as string),
        ),
      );
      const linkedRuns: Array<{ incident: IncidentOut; run: PipelineRunOut }> = [];
      runResults.forEach((result, index) => {
        if (result.status === "fulfilled") {
          linkedRuns.push({ incident: runCandidates[index], run: result.value });
        }
      });

      setData({
        pipelines,
        recentIncidents: recentPage.items,
        incidentTotal: recentPage.total,
        statusCounts,
        knowledge,
        linkedRuns,
      });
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

  const pipelineById = useMemo(
    () => new Map((data?.pipelines ?? []).map((pipeline) => [pipeline.id, pipeline])),
    [data],
  );

  const activity = useMemo(() => {
    if (!data) return [];
    const events: Array<{
      id: string;
      timestamp: string;
      title: string;
      detail: string;
      tone: "incident" | "knowledge" | "pipeline";
    }> = [];
    for (const incident of data.recentIncidents) {
      const pipeline = pipelineById.get(incident.pipeline_id);
      events.push({
        id: `incident-${incident.id}`,
        timestamp: incident.created_at,
        title: `Incident opened: ${incident.title}`,
        detail: `${incident.severity} severity${pipeline ? ` · ${pipeline.name}` : ""}`,
        tone: "incident",
      });
    }
    for (const document of data.knowledge.items.slice(0, 5)) {
      events.push({
        id: `knowledge-${document.id}`,
        timestamp: document.updated_at ?? document.ingested_at,
        title: `Knowledge ${document.status}: ${document.title}`,
        detail: `${document.source_type.replaceAll("_", " ")} · ${document.chunk_count} chunks`,
        tone: "knowledge",
      });
    }
    for (const pipeline of data.pipelines.slice(0, 5)) {
      events.push({
        id: `pipeline-${pipeline.id}`,
        timestamp: pipeline.created_at,
        title: `Pipeline registered: ${pipeline.name}`,
        detail: `${pipeline.orchestrator} · ${pipeline.warehouse_type}`,
        tone: "pipeline",
      });
    }
    return events
      .sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime())
      .slice(0, 7);
  }, [data, pipelineById]);

  if (loading && data === null) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="Overview"
          title="Workspace overview"
          description="Operational visibility across pipelines, incidents, investigations, and knowledge."
        />
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[0, 1, 2, 3].map((item) => (
            <Card key={item}>
              <LoadingRows label="Loading workspace data..." />
            </Card>
          ))}
        </div>
      </div>
    );
  }

  if (error && data === null) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="Overview"
          title="Workspace overview"
          description="Operational visibility across pipelines, incidents, investigations, and knowledge."
        />
        <ErrorAlert className="items-center">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>{error}</span>
            <Button size="sm" onClick={() => void load()}>
              <RefreshIcon className="h-3.5 w-3.5" />
              Try again
            </Button>
          </div>
        </ErrorAlert>
      </div>
    );
  }

  if (!data) return null;

  const activePipelines = data.pipelines.filter((pipeline) => pipeline.is_active).length;
  const openIncidents = OPEN_STATUSES.reduce(
    (total, status) => total + (data.statusCounts[status] ?? 0),
    0,
  );
  const investigating = data.statusCounts.investigating ?? 0;
  const awaitingReview =
    (data.statusCounts.awaiting_approval ?? 0) + (data.statusCounts.needs_attention ?? 0);
  const readyDocs = data.knowledge.items.filter((item) => item.status === "ready").length;
  const failedDocs = data.knowledge.items.filter((item) => item.status === "failed").length;
  const knowledgeHint =
    data.knowledge.total > data.knowledge.items.length
      ? `${readyDocs} ready in latest ${data.knowledge.items.length}`
      : `${readyDocs} ready · ${failedDocs} failed`;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Overview"
        title="Workspace overview"
        description="Real-time operational picture built from your workspace's pipelines, incidents, linked runs, and knowledge documents."
        actions={
          <>
            <Button onClick={() => void load()} disabled={loading}>
              <RefreshIcon className="h-4 w-4" />
              Refresh
            </Button>
            <Button variant="primary" onClick={() => onNavigate("incidents")}>
              <IncidentsIcon className="h-4 w-4" />
              Open incidents
            </Button>
          </>
        }
      />

      {error ? <ErrorAlert>{error}</ErrorAlert> : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Active pipelines"
          value={activePipelines}
          hint={`${data.pipelines.length} registered in total`}
          tone="blue"
          icon={<PipelinesIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Open incidents"
          value={openIncidents}
          hint={`${data.incidentTotal} incidents recorded`}
          tone={openIncidents > 0 ? "amber" : "green"}
          icon={<IncidentsIcon className="h-5 w-5" />}
        />
        <StatCard
          label="In investigation / review"
          value={`${investigating} / ${awaitingReview}`}
          hint="Investigating / awaiting review"
          tone={awaitingReview > 0 ? "amber" : "slate"}
          icon={<ActivityIcon className="h-5 w-5" />}
        />
        <StatCard
          label="Knowledge documents"
          value={data.knowledge.total}
          hint={knowledgeHint}
          tone={failedDocs > 0 ? "red" : "green"}
          icon={<DatabaseIcon className="h-5 w-5" />}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
        <Card padding="p-0">
          <div className="p-5">
            <SectionHeading
              title="Recent incidents"
              description="Newest incidents in this workspace, newest first."
              count={data.incidentTotal}
              actions={
                <Button size="sm" onClick={() => onNavigate("incidents")}>
                  View all
                  <ArrowUpRightIcon className="h-3.5 w-3.5" />
                </Button>
              }
            />
          </div>
          {data.recentIncidents.length === 0 ? (
            <div className="px-5 pb-5">
              <EmptyState
                compact
                icon={<CheckCircleIcon className="h-6 w-6" />}
                title="No incidents recorded"
                description="When a pipeline failure is reported, it will appear here for investigation."
                action={
                  <Button size="sm" variant="primary" onClick={() => onNavigate("incidents")}>
                    Go to incidents
                  </Button>
                }
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-y border-slate-100 bg-slate-50/70 text-[11px] uppercase tracking-wide text-slate-500">
                    <th className="px-5 py-2.5 font-semibold">Incident</th>
                    <th className="px-3 py-2.5 font-semibold">Pipeline</th>
                    <th className="px-3 py-2.5 font-semibold">Severity</th>
                    <th className="px-3 py-2.5 font-semibold">Status</th>
                    <th className="px-5 py-2.5 text-right font-semibold">Opened</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.recentIncidents.map((incident) => {
                    const pipeline = pipelineById.get(incident.pipeline_id);
                    return (
                      <tr
                        key={incident.id}
                        className="group cursor-pointer transition hover:bg-slate-50"
                        onClick={() => onOpenIncident(incident.id)}
                      >
                        <td className="max-w-[280px] px-5 py-3">
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              onOpenIncident(incident.id);
                            }}
                            className="block w-full truncate text-left font-medium text-slate-800 group-hover:text-blue-700"
                          >
                            {incident.title}
                          </button>
                          {incident.failure_classification ? (
                            <p className="mt-0.5 truncate text-xs text-slate-500">
                              {incident.failure_classification}
                            </p>
                          ) : null}
                        </td>
                        <td className="max-w-[190px] px-3 py-3">
                          <span className="block truncate text-slate-600">
                            {pipeline?.name ?? truncateId(incident.pipeline_id)}
                          </span>
                        </td>
                        <td className="px-3 py-3">
                          <StatusBadge value={incident.severity} />
                        </td>
                        <td className="px-3 py-3">
                          <StatusBadge value={incident.status} dot />
                        </td>
                        <td className="whitespace-nowrap px-5 py-3 text-right text-xs text-slate-500">
                          {formatRelativeTime(incident.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card>
          <SectionHeading
            title="Linked pipeline executions"
            description="Runs referenced by recent incidents."
          />
          <p className="mt-2 rounded-md bg-slate-50 px-3 py-2 text-xs leading-5 text-slate-500">
            Run-level history is exposed per run ID. This list shows executions linked to recent
            incidents; use a pipeline or incident to inspect its linked run.
          </p>
          {data.linkedRuns.length === 0 ? (
            <div className="mt-3">
              <EmptyState
                compact
                icon={<ClockIcon className="h-6 w-6" />}
                title="No linked executions in recent incidents"
                description="Incidents without a linked pipeline run ID do not show execution details."
              />
            </div>
          ) : (
            <ul className="mt-3 divide-y divide-slate-100">
              {data.linkedRuns.map(({ incident, run }) => {
                const pipeline = pipelineById.get(run.pipeline_id);
                const failedTasks = run.task_runs.filter(
                  (task) => task.status === "failed" || task.status === "upstream_failed",
                ).length;
                return (
                  <li key={`${incident.id}-${run.id}`} className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenIncident(incident.id)}
                        className="min-w-0 text-left"
                      >
                        <p className="truncate text-sm font-medium text-slate-800 hover:text-blue-700">
                          {pipeline?.name ?? truncateId(run.pipeline_id)}
                        </p>
                        <p className="truncate font-mono text-[11px] text-slate-500">
                          {run.external_run_id}
                        </p>
                      </button>
                      <StatusBadge value={run.status} dot />
                    </div>
                    <p className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                      <span>Started {formatDateTime(run.started_at)}</span>
                      <span>Duration {formatDuration(run.started_at, run.ended_at)}</span>
                      {failedTasks > 0 ? (
                        <span className="inline-flex items-center gap-1 text-red-600">
                          <AlertIcon className="h-3 w-3" />
                          {failedTasks} failed task{failedTasks === 1 ? "" : "s"}
                        </span>
                      ) : null}
                    </p>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <SectionHeading
            title="Recent activity"
            description="Derived from incident, knowledge, and pipeline records in this workspace."
          />
          {activity.length === 0 ? (
            <div className="mt-3">
              <EmptyState
                compact
                icon={<ActivityIcon className="h-6 w-6" />}
                title="No workspace activity yet"
                description="Register a pipeline or create an incident to populate this timeline."
                action={
                  <Button size="sm" variant="primary" onClick={() => onNavigate("pipelines")}>
                    Register pipeline
                  </Button>
                }
              />
            </div>
          ) : (
            <ol className="mt-4 space-y-0">
              {activity.map((event, index) => (
                <li key={event.id} className="relative flex gap-3 pb-4 last:pb-0">
                  {index < activity.length - 1 ? (
                    <span className="absolute left-[13px] top-6 h-full w-px bg-slate-200" />
                  ) : null}
                  <span
                    className={`relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border ${
                      event.tone === "incident"
                        ? "border-amber-200 bg-amber-50 text-amber-600"
                        : event.tone === "knowledge"
                          ? "border-blue-200 bg-blue-50 text-blue-600"
                          : "border-slate-200 bg-slate-50 text-slate-500"
                    }`}
                  >
                    {event.tone === "incident" ? (
                      <IncidentsIcon className="h-3.5 w-3.5" />
                    ) : event.tone === "knowledge" ? (
                      <FileTextIcon className="h-3.5 w-3.5" />
                    ) : (
                      <PipelinesIcon className="h-3.5 w-3.5" />
                    )}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-slate-800">{event.title}</p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {event.detail} · {formatRelativeTime(event.timestamp)}
                    </p>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </Card>

        <Card>
          <SectionHeading
            title="Knowledge base"
            description="Ingestion status from the latest knowledge documents."
            actions={
              <Button size="sm" onClick={() => onNavigate("knowledge")}>
                Manage
                <ArrowUpRightIcon className="h-3.5 w-3.5" />
              </Button>
            }
          />
          {data.knowledge.items.length === 0 ? (
            <div className="mt-3">
              <EmptyState
                compact
                icon={<DatabaseIcon className="h-6 w-6" />}
                title="No knowledge documents yet"
                description="Add runbooks and schema docs to give investigations optional historical context."
                action={
                  <Button size="sm" variant="primary" onClick={() => onNavigate("knowledge")}>
                    Add knowledge
                  </Button>
                }
              />
            </div>
          ) : (
            <>
              <div className="mt-4 grid grid-cols-3 gap-2">
                <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                  <p className="text-[11px] uppercase tracking-wide text-slate-500">Documents</p>
                  <p className="mt-0.5 text-lg font-semibold text-slate-900">
                    {data.knowledge.total}
                  </p>
                </div>
                <div className="rounded-lg border border-emerald-200 bg-emerald-50/60 px-3 py-2">
                  <p className="text-[11px] uppercase tracking-wide text-emerald-700">Ready</p>
                  <p className="mt-0.5 text-lg font-semibold text-emerald-800">{readyDocs}</p>
                </div>
                <div className="rounded-lg border border-red-200 bg-red-50/60 px-3 py-2">
                  <p className="text-[11px] uppercase tracking-wide text-red-700">Failed</p>
                  <p className="mt-0.5 text-lg font-semibold text-red-800">{failedDocs}</p>
                </div>
              </div>
              <ul className="mt-4 divide-y divide-slate-100">
                {data.knowledge.items.slice(0, 5).map((document) => (
                  <li key={document.id} className="flex items-start justify-between gap-3 py-2.5">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-slate-800">
                        {document.title}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                        {document.source_reference}
                      </p>
                    </div>
                    <StatusBadge value={document.status} />
                  </li>
                ))}
              </ul>
              {data.knowledge.total > data.knowledge.items.length ? (
                <p className="mt-3 text-xs text-slate-500">
                  Counts above cover the most recent {data.knowledge.items.length} documents.
                </p>
              ) : null}
            </>
          )}
        </Card>
      </div>
    </div>
  );
}
