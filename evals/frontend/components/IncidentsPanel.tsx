"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { IncidentDetailView } from "@/components/IncidentDetailView";
import {
  ArrowUpRightIcon,
  IncidentsIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
} from "@/components/icons";
import {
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
import { ApiError, errorMessage } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import {
  addIncidentEvidence,
  changeIncidentStatus,
  createIncident,
  getIncident,
  getJob,
  getLatestInvestigationJob,
  getPipelineRun,
  listIncidents,
  listInvestigations,
  listPipelines,
  startInvestigation,
  type EvidenceCreateInput,
} from "@/lib/resources";
import type {
  IncidentDetailOut,
  IncidentOut,
  InvestigationResult,
  JobOut,
  PipelineOut,
  PipelineRunOut,
} from "@/lib/types";
import { formatStatus, isTerminalJobStatus } from "@/lib/workflows";

const PAGE_SIZE = 25;
const POLL_INTERVAL_MS = 1500;
const SEVERITIES = ["low", "medium", "high", "critical"];
const STATUSES = [
  "new",
  "investigating",
  "needs_info",
  "awaiting_approval",
  "approved",
  "rejected",
  "recovering",
  "needs_attention",
  "resolved",
  "closed",
];

interface ListQuery {
  offset: number;
  status: string;
  severity: string;
  pipelineId: string;
}

export function IncidentsPanel({
  role,
  initialIncidentId = null,
}: {
  role: string;
  initialIncidentId?: string | null;
}) {
  const canWrite = role === "owner" || role === "admin";
  const [incidents, setIncidents] = useState<IncidentOut[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingList, setLoadingList] = useState(true);
  const [filterStatus, setFilterStatus] = useState("");
  const [filterSeverity, setFilterSeverity] = useState("");
  const [filterPipeline, setFilterPipeline] = useState("");
  const [offset, setOffset] = useState(0);
  const [pipelines, setPipelines] = useState<PipelineOut[]>([]);

  const [showCreate, setShowCreate] = useState(false);
  const [pipelineId, setPipelineId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [severity, setSeverity] = useState("medium");
  const [errorSummary, setErrorSummary] = useState("");
  const [busy, setBusy] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IncidentDetailOut | null>(null);
  const [linkedRun, setLinkedRun] = useState<PipelineRunOut | null>(null);
  const [linkedRunError, setLinkedRunError] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [investigations, setInvestigations] = useState<InvestigationResult[]>([]);
  const [selectedResult, setSelectedResult] = useState<InvestigationResult | null>(null);
  const [job, setJob] = useState<JobOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [investigating, setInvestigating] = useState(false);
  const selectionRef = useRef(0);
  const listRequestRef = useRef(0);

  const fetchIncidents = useCallback(async (query: ListQuery) => {
    const sequence = ++listRequestRef.current;
    setLoadingList(true);
    try {
      const page = await listIncidents({
        status: query.status || undefined,
        severity: query.severity || undefined,
        pipelineId: query.pipelineId || undefined,
        limit: PAGE_SIZE,
        offset: query.offset,
      });
      if (listRequestRef.current !== sequence) return;
      setIncidents(page.items);
      setTotal(page.total);
    } catch (caught) {
      if (listRequestRef.current === sequence) setError(errorMessage(caught));
    } finally {
      if (listRequestRef.current === sequence) setLoadingList(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void fetchIncidents({
        offset,
        status: filterStatus,
        severity: filterSeverity,
        pipelineId: filterPipeline,
      });
    }, 0);
    return () => clearTimeout(timer);
  }, [fetchIncidents, offset, filterStatus, filterSeverity, filterPipeline]);

  useEffect(() => {
    let active = true;
    listPipelines()
      .then((items) => {
        if (!active) return;
        setPipelines(items);
        setPipelineId((current) => current || items[0]?.id || "");
      })
      .catch((caught) => {
        if (active) setError(errorMessage(caught));
      });
    return () => {
      active = false;
    };
  }, []);

  const selectIncident = useCallback(async (id: string) => {
    const sequence = ++selectionRef.current;
    setSelectedId(id);
    setDetail(null);
    setLinkedRun(null);
    setLinkedRunError(null);
    setInvestigations([]);
    setSelectedResult(null);
    setJob(null);
    setNotice(null);
    setError(null);
    setLoadingDetail(true);
    try {
      const [incidentDetail, history, latestJob] = await Promise.all([
        getIncident(id),
        listInvestigations(id),
        getLatestInvestigationJob(id),
      ]);
      let run: PipelineRunOut | null = null;
      let runError: string | null = null;
      if (incidentDetail.pipeline_run_id) {
        try {
          run = await getPipelineRun(incidentDetail.pipeline_id, incidentDetail.pipeline_run_id);
        } catch (caught) {
          runError = errorMessage(caught);
        }
      }
      if (selectionRef.current !== sequence) return;
      setDetail(incidentDetail);
      setLinkedRun(run);
      setLinkedRunError(runError);
      setInvestigations(history);
      setSelectedResult(history[0] ?? null);
      setJob(latestJob);
    } catch (caught) {
      if (selectionRef.current === sequence) setError(errorMessage(caught));
    } finally {
      if (selectionRef.current === sequence) setLoadingDetail(false);
    }
  }, []);

  const handledInitialRef = useRef<string | null>(null);
  useEffect(() => {
    if (!initialIncidentId || handledInitialRef.current === initialIncidentId) return;
    handledInitialRef.current = initialIncidentId;
    const timer = setTimeout(() => {
      void selectIncident(initialIncidentId);
    }, 0);
    return () => clearTimeout(timer);
  }, [initialIncidentId, selectIncident]);

  const activeJobId = job?.id ?? null;
  const activeJobStatus = job?.status ?? null;

  useEffect(() => {
    if (
      selectedId === null ||
      activeJobId === null ||
      activeJobStatus === null ||
      isTerminalJobStatus(activeJobStatus)
    ) {
      return;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let consecutiveFailures = 0;

    const poll = async () => {
      try {
        const next = await getJob(activeJobId);
        if (cancelled) return;
        consecutiveFailures = 0;
        setError(null);
        if (isTerminalJobStatus(next.status)) {
          let history: InvestigationResult[] | null = null;
          try {
            history = await listInvestigations(selectedId);
          } catch (caught) {
            if (!cancelled) setError(`Could not load investigation results: ${errorMessage(caught)}`);
          }
          if (cancelled) return;
          if (history !== null) {
            setInvestigations(history);
            setSelectedResult(history[0] ?? null);
          }
          setJob(next);
          if (next.status === "succeeded") {
            setNotice("Investigation completed and was saved.");
          } else {
            setError(
              `Investigation job failed${next.last_error ? `: ${next.last_error}` : "."}`,
            );
          }
          return;
        }
        setJob(next);
        timer = setTimeout(poll, POLL_INTERVAL_MS);
      } catch (caught) {
        if (cancelled) return;
        if (caught instanceof ApiError && (caught.status === 401 || caught.status === 404)) return;
        consecutiveFailures += 1;
        if (consecutiveFailures >= 5) {
          setError("Could not refresh investigation status. Select the incident again to retry.");
          return;
        }
        setError(`Could not refresh investigation status (${errorMessage(caught)}). Retrying...`);
        timer = setTimeout(poll, Math.min(5000, POLL_INTERVAL_MS * consecutiveFailures));
      }
    };

    timer = setTimeout(poll, 1000);
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [selectedId, activeJobId, activeJobStatus]);

  async function handleCreateIncident(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createIncident({
        pipeline_id: pipelineId,
        title: title.trim(),
        description: description.trim() || undefined,
        severity,
        error_summary: errorSummary.trim() || undefined,
      });
      setTitle("");
      setDescription("");
      setErrorSummary("");
      setShowCreate(false);
      setNotice("Incident created.");
      setFilterStatus("");
      setFilterSeverity("");
      setFilterPipeline("");
      setOffset(0);
      await fetchIncidents({ offset: 0, status: "", severity: "", pipelineId: "" });
      await selectIncident(created.id);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleAddEvidence(payload: EvidenceCreateInput): Promise<boolean> {
    if (!selectedId || !canWrite) return false;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await addIncidentEvidence(selectedId, payload);
      const refreshed = await getIncident(selectedId);
      setDetail(refreshed);
      setNotice("Evidence attached.");
      return true;
    } catch (caught) {
      setError(errorMessage(caught));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleStatusChange(targetStatus: string) {
    if (!selectedId || !canWrite) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await changeIncidentStatus(selectedId, targetStatus);
      setDetail((current) => (current ? { ...current, ...updated } : current));
      setIncidents((items) =>
        items.map((item) => (item.id === updated.id ? { ...item, ...updated } : item)),
      );
      setNotice(`Incident status changed to ${formatStatus(updated.status)}.`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleInvestigate() {
    if (!selectedId) return;
    if (job !== null && !isTerminalJobStatus(job.status)) return;
    setInvestigating(true);
    setError(null);
    setNotice(null);
    try {
      const accepted = await startInvestigation(selectedId);
      setJob(accepted);
      setNotice(
        accepted.status === "queued"
          ? "Investigation queued. Status updates automatically."
          : "Investigation is running. Status updates automatically.",
      );
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setInvestigating(false);
    }
  }

  function clearFilters() {
    setFilterStatus("");
    setFilterSeverity("");
    setFilterPipeline("");
    setOffset(0);
  }

  const pipelineById = new Map(pipelines.map((pipeline) => [pipeline.id, pipeline]));
  const pipelineName = detail ? pipelineById.get(detail.pipeline_id)?.name ?? null : null;
  const hasFilters = Boolean(filterStatus || filterSeverity || filterPipeline);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Incidents"
        title="Incident management"
        description="Triage pipeline incidents, attach verified technical evidence, and run grounded AI investigations."
        actions={
          <>
            <Button
              onClick={() =>
                void fetchIncidents({
                  offset,
                  status: filterStatus,
                  severity: filterSeverity,
                  pipelineId: filterPipeline,
                })
              }
              disabled={loadingList}
            >
              <RefreshIcon className="h-4 w-4" />
              Refresh
            </Button>
            {canWrite ? (
              <Button variant="primary" onClick={() => setShowCreate((value) => !value)}>
                <PlusIcon className="h-4 w-4" />
                {showCreate ? "Close form" : "Report incident"}
              </Button>
            ) : null}
          </>
        }
      />

      {!canWrite ? (
        <NoticeBanner tone="info">
          Read-only incident controls: workspace owners and admins can create incidents, attach
          evidence, and change lifecycle status. Any member can start an investigation.
        </NoticeBanner>
      ) : null}

      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      {notice ? <NoticeBanner>{notice}</NoticeBanner> : null}

      {showCreate && canWrite ? (
        <Card>
          <SectionHeading
            title="Report an incident"
            description="Create a manual incident for a registered pipeline. Add evidence after creating it."
          />
          {pipelines.length === 0 ? (
            <p className="mt-3 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-sm text-slate-600">
              Register a pipeline first in the Pipelines section, then report an incident here.
            </p>
          ) : (
            <form onSubmit={handleCreateIncident} className="mt-4 grid gap-4 md:grid-cols-2">
              <label className={labelClass}>
                Pipeline
                <select
                  required
                  value={pipelineId}
                  onChange={(event) => setPipelineId(event.target.value)}
                  className={inputClass}
                >
                  {pipelines.map((pipeline) => (
                    <option key={pipeline.id} value={pipeline.id}>
                      {pipeline.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className={labelClass}>
                Severity
                <select
                  value={severity}
                  onChange={(event) => setSeverity(event.target.value)}
                  className={inputClass}
                >
                  {SEVERITIES.map((item) => (
                    <option key={item} value={item}>
                      {formatStatus(item)}
                    </option>
                  ))}
                </select>
              </label>
              <label className={`${labelClass} md:col-span-2`}>
                Title
                <input
                  required
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="Daily customer mart load failed"
                  className={inputClass}
                />
              </label>
              <label className={`${labelClass} md:col-span-2`}>
                Description
                <textarea
                  rows={2}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="What happened and what was observed?"
                  className={inputClass}
                />
              </label>
              <label className={`${labelClass} md:col-span-2`}>
                Error summary
                <input
                  value={errorSummary}
                  onChange={(event) => setErrorSummary(event.target.value)}
                  placeholder="ERROR: column customers.customer_tier does not exist"
                  className={`${inputClass} font-mono text-xs`}
                />
              </label>
              <div className="flex flex-wrap gap-2 md:col-span-2">
                <Button type="submit" variant="primary" disabled={busy}>
                  {busy ? <Spinner /> : <PlusIcon className="h-4 w-4" />}
                  {busy ? "Creating..." : "Create incident"}
                </Button>
                <Button onClick={() => setShowCreate(false)} disabled={busy}>
                  Cancel
                </Button>
              </div>
            </form>
          )}
        </Card>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-[minmax(320px,0.78fr)_minmax(0,1.7fr)]">
        <Card padding="p-0">
          <div className="space-y-3 p-4">
            <SectionHeading title="Incidents" count={total} />
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-1">
              <select
                value={filterStatus}
                onChange={(event) => {
                  setFilterStatus(event.target.value);
                  setOffset(0);
                }}
                aria-label="Filter by status"
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 shadow-sm outline-none focus:border-blue-500"
              >
                <option value="">All statuses</option>
                {STATUSES.map((item) => (
                  <option key={item} value={item}>
                    {formatStatus(item)}
                  </option>
                ))}
              </select>
              <select
                value={filterSeverity}
                onChange={(event) => {
                  setFilterSeverity(event.target.value);
                  setOffset(0);
                }}
                aria-label="Filter by severity"
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 shadow-sm outline-none focus:border-blue-500"
              >
                <option value="">All severities</option>
                {SEVERITIES.map((item) => (
                  <option key={item} value={item}>
                    {formatStatus(item)}
                  </option>
                ))}
              </select>
              <select
                value={filterPipeline}
                onChange={(event) => {
                  setFilterPipeline(event.target.value);
                  setOffset(0);
                }}
                aria-label="Filter by pipeline"
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 shadow-sm outline-none focus:border-blue-500 sm:col-span-2 xl:col-span-1"
              >
                <option value="">All pipelines</option>
                {pipelines.map((pipeline) => (
                  <option key={pipeline.id} value={pipeline.id}>
                    {pipeline.name}
                  </option>
                ))}
              </select>
            </div>
            {hasFilters ? (
              <button
                type="button"
                onClick={clearFilters}
                className="text-xs font-medium text-blue-600 hover:text-blue-700 hover:underline"
              >
                Clear filters
              </button>
            ) : null}
          </div>

          {loadingList ? (
            <div className="border-t border-slate-100 px-4 py-3">
              <LoadingRows label="Loading incidents..." />
            </div>
          ) : incidents.length === 0 ? (
            <div className="border-t border-slate-100 p-4">
              <EmptyState
                compact
                icon={<IncidentsIcon className="h-6 w-6" />}
                title={hasFilters ? "No matching incidents" : "No incidents yet"}
                description={
                  hasFilters
                    ? "No incidents match the current status, severity, and pipeline filters."
                    : "Report a pipeline failure to start collecting evidence and investigating."
                }
                action={
                  hasFilters ? (
                    <Button size="sm" onClick={clearFilters}>
                      Clear filters
                    </Button>
                  ) : canWrite ? (
                    <Button size="sm" variant="primary" onClick={() => setShowCreate(true)}>
                      Report incident
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : (
            <>
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {incidents.map((incident) => {
                  const selected = selectedId === incident.id;
                  const pipeline = pipelineById.get(incident.pipeline_id);
                  return (
                    <li key={incident.id}>
                      <button
                        type="button"
                        onClick={() => void selectIncident(incident.id)}
                        className={`w-full px-4 py-3 text-left transition ${
                          selected ? "bg-blue-50/70" : "hover:bg-slate-50"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="min-w-0 text-sm font-medium text-slate-900">
                            {incident.title}
                          </span>
                          <ArrowUpRightIcon
                            className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                              selected ? "text-blue-500" : "text-slate-300"
                            }`}
                          />
                        </div>
                        <p className="mt-1 truncate text-xs text-slate-500">
                          {pipeline?.name ?? incident.pipeline_id}
                        </p>
                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                          <StatusBadge value={incident.severity} />
                          <StatusBadge value={incident.status} dot />
                          <span className="text-[11px] text-slate-400">
                            {formatRelativeTime(incident.created_at)}
                          </span>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <div className="px-4 pb-3">
                <Pagination
                  total={total}
                  limit={PAGE_SIZE}
                  offset={offset}
                  loading={loadingList}
                  onChange={(nextOffset) => {
                    setOffset(nextOffset);
                  }}
                />
              </div>
            </>
          )}
        </Card>

        <Card>
          {loadingDetail ? (
            <LoadingRows label="Loading incident details..." />
          ) : detail !== null ? (
            <IncidentDetailView
              key={detail.id}
              detail={detail}
              pipelineName={pipelineName}
              linkedRun={linkedRun}
              linkedRunError={linkedRunError}
              canWrite={canWrite}
              busy={busy}
              investigating={investigating}
              job={job}
              investigations={investigations}
              selectedResult={selectedResult}
              onSelectResult={setSelectedResult}
              onStatusChange={(status) => void handleStatusChange(status)}
              onAddEvidence={handleAddEvidence}
              onInvestigate={() => void handleInvestigate()}
            />
          ) : (
            <EmptyState
              icon={<SearchIcon className="h-7 w-7" />}
              title="Select an incident"
              description="Choose an incident from the list to review evidence, inspect its linked execution, and run an investigation."
              action={
                selectedId ? (
                  <Button size="sm" onClick={() => void selectIncident(selectedId)}>
                    <RefreshIcon className="h-3.5 w-3.5" />
                    Retry loading incident
                  </Button>
                ) : undefined
              }
            />
          )}
        </Card>
      </div>
    </div>
  );
}
