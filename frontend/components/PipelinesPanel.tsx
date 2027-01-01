"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import {
  AlertIcon,
  ArrowUpRightIcon,
  ChevronRightIcon,
  ClockIcon,
  DatabaseIcon,
  PipelinesIcon,
  PlusIcon,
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
  NoticeBanner,
  PageHeader,
  Pagination,
  SectionHeading,
  Spinner,
  StatusBadge,
  inputClass,
  labelClass,
} from "@/components/ui";
import { errorMessage } from "@/lib/api";
import { formatDateTime, formatDuration, truncateId } from "@/lib/format";
import {
  createPipeline,
  getPipeline,
  getPipelineRun,
  listIncidents,
  listPipelines,
} from "@/lib/resources";
import type {
  IncidentOut,
  PipelineDetailOut,
  PipelineOut,
  PipelineRunOut,
} from "@/lib/types";

const PAGE_SIZE = 8;

export function PipelinesPanel({
  canWrite,
  onOpenIncident,
}: {
  canWrite: boolean;
  onOpenIncident: (incidentId: string) => void;
}) {
  const [pipelines, setPipelines] = useState<PipelineOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [activeFilter, setActiveFilter] = useState<"all" | "active" | "inactive">("all");
  const [offset, setOffset] = useState(0);
  const [showForm, setShowForm] = useState(false);

  const [name, setName] = useState("");
  const [dagId, setDagId] = useState("");
  const [connectionRef, setConnectionRef] = useState("");
  const [orchestrator, setOrchestrator] = useState("airflow");
  const [warehouseType, setWarehouseType] = useState("postgres");
  const [tasks, setTasks] = useState<
    Array<{ external_task_id: string; task_type: string; depends_on: string }>
  >([]);
  const [busy, setBusy] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<PipelineDetailOut | null>(null);
  const [detailIncidents, setDetailIncidents] = useState<IncidentOut[]>([]);
  const [linkedRuns, setLinkedRuns] = useState<
    Array<{ incident: IncidentOut; run: PipelineRunOut }>
  >([]);
  const [runLoadFailed, setRunLoadFailed] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const loadPipelines = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await listPipelines();
      setPipelines(items);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadPipelines();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadPipelines]);

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase();
    return pipelines.filter((pipeline) => {
      if (activeFilter === "active" && !pipeline.is_active) return false;
      if (activeFilter === "inactive" && pipeline.is_active) return false;
      if (!query) return true;
      return [pipeline.name, pipeline.external_dag_id, pipeline.orchestrator, pipeline.warehouse_type]
        .join(" ")
        .toLowerCase()
        .includes(query);
    });
  }, [pipelines, search, activeFilter]);

  const page = useMemo(
    () => filtered.slice(offset, offset + PAGE_SIZE),
    [filtered, offset],
  );

  const selectPipeline = useCallback(async (pipelineId: string) => {
    setSelectedId(pipelineId);
    setDetail(null);
    setDetailIncidents([]);
    setLinkedRuns([]);
    setRunLoadFailed(0);
    setDetailError(null);
    setDetailLoading(true);
    try {
      const [pipelineDetail, incidentPage] = await Promise.all([
        getPipeline(pipelineId),
        listIncidents({ pipelineId, limit: 100, offset: 0 }),
      ]);
      setDetail(pipelineDetail);
      setDetailIncidents(incidentPage.items);

      const runCandidates = incidentPage.items
        .filter((incident) => incident.pipeline_run_id)
        .slice(0, 8);
      const results = await Promise.allSettled(
        runCandidates.map((incident) =>
          getPipelineRun(pipelineId, incident.pipeline_run_id as string),
        ),
      );
      const loaded: Array<{ incident: IncidentOut; run: PipelineRunOut }> = [];
      let failed = 0;
      results.forEach((result, index) => {
        if (result.status === "fulfilled") {
          loaded.push({ incident: runCandidates[index], run: result.value });
        } else {
          failed += 1;
        }
      });
      setLinkedRuns(loaded);
      setRunLoadFailed(failed);
    } catch (caught) {
      setDetailError(errorMessage(caught));
    } finally {
      setDetailLoading(false);
    }
  }, []);

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const taskPayload = tasks
        .map((task) => ({
          external_task_id: task.external_task_id.trim(),
          task_type: task.task_type.trim() || undefined,
          depends_on_task_ids: task.depends_on
            .split(",")
            .map((value) => value.trim())
            .filter(Boolean),
        }))
        .filter((task) => task.external_task_id.length > 0);
      const created = await createPipeline({
        name: name.trim(),
        external_dag_id: dagId.trim(),
        external_connection_ref: connectionRef.trim(),
        orchestrator: orchestrator.trim(),
        warehouse_type: warehouseType.trim(),
        tasks: taskPayload,
      });
      setName("");
      setDagId("");
      setConnectionRef("");
      setTasks([]);
      setShowForm(false);
      setNotice(`Pipeline "${created.name}" registered.`);
      await loadPipelines();
      await selectPipeline(created.id);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Pipelines"
        title="Pipeline management"
        description="Review registered data pipelines, their task definitions, and incidents or runs linked to each pipeline."
        actions={
          <>
            <Button onClick={() => void loadPipelines()} disabled={loading}>
              <RefreshIcon className="h-4 w-4" />
              Refresh
            </Button>
            {canWrite ? (
              <Button variant="primary" onClick={() => setShowForm((value) => !value)}>
                <PlusIcon className="h-4 w-4" />
                {showForm ? "Close form" : "Register pipeline"}
              </Button>
            ) : null}
          </>
        }
      />

      {!canWrite ? (
        <NoticeBanner tone="info">
          Read-only view: workspace owners and admins can register pipelines. All members can
          inspect pipeline definitions and linked incidents.
        </NoticeBanner>
      ) : null}

      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      {notice ? <NoticeBanner>{notice}</NoticeBanner> : null}

      {showForm && canWrite ? (
        <Card>
          <SectionHeading
            title="Register a pipeline"
            description="The pipeline metadata and task graph are stored in your workspace for incident context."
          />
          <form onSubmit={handleCreate} className="mt-4 grid gap-4 md:grid-cols-2">
            <label className={labelClass}>
              Pipeline name
              <input
                required
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Daily customer mart"
                className={inputClass}
              />
            </label>
            <label className={labelClass}>
              External DAG ID
              <input
                required
                value={dagId}
                onChange={(event) => setDagId(event.target.value)}
                placeholder="customer_analytics_daily"
                className={inputClass}
              />
            </label>
            <label className={labelClass}>
              Connection reference
              <input
                required
                value={connectionRef}
                onChange={(event) => setConnectionRef(event.target.value)}
                placeholder="warehouse_default"
                className={inputClass}
              />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className={labelClass}>
                Orchestrator
                <input
                  required
                  value={orchestrator}
                  onChange={(event) => setOrchestrator(event.target.value)}
                  placeholder="airflow"
                  className={inputClass}
                />
              </label>
              <label className={labelClass}>
                Warehouse
                <input
                  required
                  value={warehouseType}
                  onChange={(event) => setWarehouseType(event.target.value)}
                  placeholder="postgres"
                  className={inputClass}
                />
              </label>
            </div>
            <div className="md:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-medium text-slate-700">Task definitions</p>
                  <p className="text-xs text-slate-500">
                    Optional. Register tasks so runs can attach task-level status and failure
                    details.
                  </p>
                </div>
                <Button
                  size="sm"
                  onClick={() =>
                    setTasks((current) => [
                      ...current,
                      { external_task_id: "", task_type: "", depends_on: "" },
                    ])
                  }
                >
                  <PlusIcon className="h-3.5 w-3.5" />
                  Add task
                </Button>
              </div>
              {tasks.length === 0 ? (
                <p className="mt-2 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-2.5 text-xs text-slate-500">
                  No tasks added. You can still register the pipeline and add incidents without
                  task definitions.
                </p>
              ) : (
                <div className="mt-2 space-y-2">
                  {tasks.map((task, index) => (
                    <div
                      key={index}
                      className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 sm:grid-cols-[1fr_0.8fr_1fr_auto]"
                    >
                      <input
                        value={task.external_task_id}
                        onChange={(event) =>
                          setTasks((current) =>
                            current.map((item, itemIndex) =>
                              itemIndex === index
                                ? { ...item, external_task_id: event.target.value }
                                : item,
                            ),
                          )
                        }
                        placeholder="Task ID (e.g. extract_customers)"
                        aria-label={`Task ${index + 1} external task ID`}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 outline-none focus:border-blue-500"
                      />
                      <input
                        value={task.task_type}
                        onChange={(event) =>
                          setTasks((current) =>
                            current.map((item, itemIndex) =>
                              itemIndex === index
                                ? { ...item, task_type: event.target.value }
                                : item,
                            ),
                          )
                        }
                        placeholder="Type (e.g. extract)"
                        aria-label={`Task ${index + 1} type`}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 outline-none focus:border-blue-500"
                      />
                      <input
                        value={task.depends_on}
                        onChange={(event) =>
                          setTasks((current) =>
                            current.map((item, itemIndex) =>
                              itemIndex === index
                                ? { ...item, depends_on: event.target.value }
                                : item,
                            ),
                          )
                        }
                        placeholder="Depends on (comma-separated)"
                        aria-label={`Task ${index + 1} dependencies`}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 outline-none focus:border-blue-500"
                      />
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setTasks((current) => current.filter((_, itemIndex) => itemIndex !== index))
                        }
                        aria-label={`Remove task ${index + 1}`}
                      >
                        Remove
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2 md:col-span-2">
              <Button type="submit" variant="primary" disabled={busy}>
                {busy ? <Spinner /> : <PlusIcon className="h-4 w-4" />}
                {busy ? "Saving..." : "Register pipeline"}
              </Button>
              <Button onClick={() => setShowForm(false)} disabled={busy}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.5fr)]">
        <Card padding="p-0">
          <div className="space-y-3 p-4">
            <SectionHeading title="Pipelines" count={filtered.length} />
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="relative flex-1">
                <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    setOffset(0);
                  }}
                  placeholder="Search name, DAG, warehouse..."
                  aria-label="Search pipelines"
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 shadow-sm outline-none placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20"
                />
              </div>
              <select
                value={activeFilter}
                onChange={(event) => {
                  setActiveFilter(event.target.value as "all" | "active" | "inactive");
                  setOffset(0);
                }}
                aria-label="Filter pipelines by status"
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 shadow-sm outline-none focus:border-blue-500"
              >
                <option value="all">All states</option>
                <option value="active">Active only</option>
                <option value="inactive">Inactive only</option>
              </select>
            </div>
          </div>

          {loading ? (
            <div className="border-t border-slate-100 px-4 py-3">
              <LoadingRows label="Loading pipelines..." />
            </div>
          ) : filtered.length === 0 ? (
            <div className="border-t border-slate-100 p-4">
              <EmptyState
                compact
                icon={<PipelinesIcon className="h-6 w-6" />}
                title={pipelines.length === 0 ? "No pipelines registered" : "No matching pipelines"}
                description={
                  pipelines.length === 0
                    ? "Register a pipeline to attach incidents, runs, and investigations."
                    : "Try a different search term or clear the status filter."
                }
                action={
                  pipelines.length === 0 && canWrite ? (
                    <Button size="sm" variant="primary" onClick={() => setShowForm(true)}>
                      Register pipeline
                    </Button>
                  ) : pipelines.length > 0 ? (
                    <Button
                      size="sm"
                      onClick={() => {
                        setSearch("");
                        setActiveFilter("all");
                      }}
                    >
                      Clear filters
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : (
            <>
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {page.map((pipeline) => {
                  const selected = selectedId === pipeline.id;
                  return (
                    <li key={pipeline.id}>
                      <button
                        type="button"
                        onClick={() => void selectPipeline(pipeline.id)}
                        className={`flex w-full items-start gap-3 px-4 py-3 text-left transition ${
                          selected ? "bg-blue-50/70" : "hover:bg-slate-50"
                        }`}
                      >
                        <span
                          className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
                            selected
                              ? "bg-blue-100 text-blue-700"
                              : "bg-slate-100 text-slate-500"
                          }`}
                        >
                          <PipelinesIcon className="h-4 w-4" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-2">
                            <span className="truncate text-sm font-medium text-slate-900">
                              {pipeline.name}
                            </span>
                            <Badge tone={pipeline.is_active ? "green" : "slate"}>
                              {pipeline.is_active ? "active" : "inactive"}
                            </Badge>
                          </span>
                          <span className="mt-1 block truncate font-mono text-[11px] text-slate-500">
                            {pipeline.external_dag_id}
                          </span>
                          <span className="mt-1 block text-xs text-slate-500">
                            {pipeline.orchestrator} · {pipeline.warehouse_type}
                          </span>
                        </span>
                        <ChevronRightIcon
                          className={`mt-1 h-4 w-4 shrink-0 ${
                            selected ? "text-blue-500" : "text-slate-300"
                          }`}
                        />
                      </button>
                    </li>
                  );
                })}
              </ul>
              <div className="px-4 pb-3">
                <Pagination
                  total={filtered.length}
                  limit={PAGE_SIZE}
                  offset={offset}
                  loading={loading}
                  onChange={setOffset}
                />
              </div>
            </>
          )}
        </Card>

        <Card>
          {detailLoading ? (
            <LoadingRows label="Loading pipeline details..." />
          ) : detailError ? (
            <div className="space-y-3">
              <ErrorAlert>{detailError}</ErrorAlert>
              {selectedId ? (
                <Button size="sm" onClick={() => void selectPipeline(selectedId)}>
                  <RefreshIcon className="h-3.5 w-3.5" />
                  Retry
                </Button>
              ) : null}
            </div>
          ) : detail === null ? (
            <EmptyState
              icon={<DatabaseIcon className="h-7 w-7" />}
              title="Select a pipeline"
              description="Choose a pipeline to inspect its metadata, task graph, linked incidents, and linked execution details."
            />
          ) : (
            <div className="space-y-6">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-xl font-semibold tracking-tight text-slate-900">
                      {detail.name}
                    </h2>
                    <Badge tone={detail.is_active ? "green" : "slate"}>
                      {detail.is_active ? "active" : "inactive"}
                    </Badge>
                  </div>
                  <p className="mt-1 font-mono text-xs text-slate-500">{detail.id}</p>
                </div>
                <Button size="sm" onClick={() => void selectPipeline(detail.id)}>
                  <RefreshIcon className="h-3.5 w-3.5" />
                  Refresh
                </Button>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    External DAG ID
                  </p>
                  <p className="mt-1 break-all font-mono text-sm text-slate-800">
                    {detail.external_dag_id}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Connection reference
                  </p>
                  <p className="mt-1 break-all font-mono text-sm text-slate-800">
                    {detail.external_connection_ref}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Orchestrator
                  </p>
                  <p className="mt-1 text-sm text-slate-800">{detail.orchestrator}</p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Warehouse type
                  </p>
                  <p className="mt-1 text-sm text-slate-800">{detail.warehouse_type}</p>
                </div>
              </div>

              <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                <span>Created {formatDateTime(detail.created_at)}</span>
                <span>Updated {formatDateTime(detail.updated_at)}</span>
              </div>

              <div>
                <SectionHeading
                  title="Task graph"
                  count={detail.tasks.length}
                  description="Ordered task definitions registered for this pipeline."
                />
                {detail.tasks.length === 0 ? (
                  <p className="mt-2 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-sm text-slate-500">
                    No task definitions were registered with this pipeline.
                  </p>
                ) : (
                  <ol className="mt-3 space-y-1.5">
                    {detail.task_order.map((taskId, index) => {
                      const task = detail.tasks.find(
                        (item) => item.external_task_id === taskId,
                      );
                      if (!task) return null;
                      return (
                        <li
                          key={task.id}
                          className="flex items-start gap-3 rounded-lg border border-slate-200 px-3 py-2.5"
                        >
                          <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-100 text-[11px] font-semibold text-slate-600">
                            {index + 1}
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="font-mono text-sm text-slate-800">
                                {task.external_task_id}
                              </p>
                              {task.task_type ? (
                                <Badge>{task.task_type}</Badge>
                              ) : null}
                            </div>
                            {task.depends_on_task_ids.length > 0 ? (
                              <p className="mt-1 text-xs text-slate-500">
                                Depends on:{" "}
                                <span className="font-mono">
                                  {task.depends_on_task_ids.join(", ")}
                                </span>
                              </p>
                            ) : (
                              <p className="mt-1 text-xs text-slate-500">No dependencies</p>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                )}
              </div>

              <div>
                <SectionHeading
                  title="Linked executions"
                  count={linkedRuns.length}
                  description="Pipeline runs referenced by incidents for this pipeline."
                />
                {runLoadFailed > 0 ? (
                  <p className="mt-2 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                    <AlertIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    {runLoadFailed} linked run{runLoadFailed === 1 ? "" : "s"} could not be
                    loaded.
                  </p>
                ) : null}
                {linkedRuns.length === 0 ? (
                  <p className="mt-2 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-sm text-slate-500">
                    No incident-linked pipeline runs are available for this pipeline. The backend
                    exposes run details by run ID from an incident; it does not expose a global
                    run listing.
                  </p>
                ) : (
                  <div className="mt-3 overflow-x-auto rounded-lg border border-slate-200">
                    <table className="w-full text-left text-sm">
                      <thead>
                        <tr className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500">
                          <th className="px-3 py-2 font-semibold">Run</th>
                          <th className="px-3 py-2 font-semibold">Status</th>
                          <th className="px-3 py-2 font-semibold">Started</th>
                          <th className="px-3 py-2 font-semibold">Duration</th>
                          <th className="px-3 py-2 font-semibold">Tasks</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {linkedRuns.map(({ incident, run }) => {
                          const failedTasks = run.task_runs.filter(
                            (task) =>
                              task.status === "failed" || task.status === "upstream_failed",
                          ).length;
                          return (
                            <tr key={`${incident.id}-${run.id}`}>
                              <td className="px-3 py-2.5">
                                <p className="font-mono text-xs text-slate-800">
                                  {run.external_run_id}
                                </p>
                                <button
                                  type="button"
                                  onClick={() => onOpenIncident(incident.id)}
                                  className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-600 hover:text-blue-700 hover:underline"
                                >
                                  {incident.title}
                                  <ArrowUpRightIcon className="h-3 w-3" />
                                </button>
                              </td>
                              <td className="px-3 py-2.5">
                                <StatusBadge value={run.status} dot />
                              </td>
                              <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-500">
                                {formatDateTime(run.started_at)}
                              </td>
                              <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-500">
                                {formatDuration(run.started_at, run.ended_at)}
                              </td>
                              <td className="px-3 py-2.5 text-xs text-slate-600">
                                {run.task_runs.length} tasks
                                {failedTasks > 0 ? (
                                  <span className="ml-1 text-red-600">
                                    ({failedTasks} failed)
                                  </span>
                                ) : null}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}

                {linkedRuns.length > 0 ? (
                  <div className="mt-4 space-y-2">
                    {linkedRuns.slice(0, 3).map(({ run }) => {
                      const failingTasks = run.task_runs.filter(
                        (task) => task.status === "failed" || task.status === "upstream_failed",
                      );
                      if (failingTasks.length === 0 && !run.run_metadata) return null;
                      return (
                        <div
                          key={`detail-${run.id}`}
                          className="rounded-lg border border-slate-200 p-3"
                        >
                          <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                            <ClockIcon className="h-3.5 w-3.5" />
                            {run.external_run_id}
                          </p>
                          {failingTasks.length > 0 ? (
                            <ul className="mt-2 space-y-1.5">
                              {failingTasks.map((task) => (
                                <li key={task.id} className="text-xs text-slate-600">
                                  <span className="font-mono font-medium text-red-700">
                                    {task.external_task_run_id}
                                  </span>{" "}
                                  · try {task.try_number} · {task.status}
                                  {task.error_summary ? (
                                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap rounded bg-slate-900 px-2 py-1.5 font-mono text-[11px] text-slate-100">
                                      {task.error_summary}
                                    </pre>
                                  ) : null}
                                </li>
                              ))}
                            </ul>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </div>

              <div>
                <SectionHeading
                  title="Pipeline incidents"
                  count={detailIncidents.length}
                  description="Incidents associated with this pipeline."
                />
                {detailIncidents.length === 0 ? (
                  <p className="mt-2 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-sm text-slate-500">
                    No incidents are associated with this pipeline.
                  </p>
                ) : (
                  <ul className="mt-3 divide-y divide-slate-100 rounded-lg border border-slate-200">
                    {detailIncidents.slice(0, 10).map((incident) => (
                      <li key={incident.id}>
                        <button
                          type="button"
                          onClick={() => onOpenIncident(incident.id)}
                          className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-left transition hover:bg-slate-50"
                        >
                          <span className="min-w-0">
                            <span className="block truncate text-sm font-medium text-slate-800">
                              {incident.title}
                            </span>
                            <span className="mt-0.5 block text-xs text-slate-500">
                              {formatDateTime(incident.created_at)}
                              {incident.pipeline_run_id
                                ? ` · run ${truncateId(incident.pipeline_run_id)}`
                                : ""}
                            </span>
                          </span>
                          <span className="flex shrink-0 items-center gap-1.5">
                            <StatusBadge value={incident.severity} />
                            <StatusBadge value={incident.status} dot />
                            <ArrowUpRightIcon className="h-3.5 w-3.5 text-slate-400" />
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
