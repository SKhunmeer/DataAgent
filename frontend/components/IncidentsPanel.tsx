"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { InvestigationView } from "@/components/InvestigationView";
import { ApiError, apiFetch, errorMessage } from "@/lib/api";
import type {
  IncidentDetailOut,
  IncidentOut,
  IncidentPage,
  InvestigationResult,
  JobOut,
  PipelineOut,
} from "@/lib/types";
import {
  allowedNextStatuses,
  formatStatus,
  isTerminalJobStatus,
  jobStatusLabel,
} from "@/lib/workflows";

const SEVERITIES = ["low", "medium", "high", "critical"];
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
const PAGE_SIZE = 25;
const POLL_INTERVAL_MS = 1500;

function formatDate(value: string): string {
  return new Date(value).toLocaleString();
}

function Badge({ value }: { value: string }) {
  const styles: Record<string, string> = {
    new: "bg-blue-100 text-blue-800",
    investigating: "bg-amber-100 text-amber-800",
    needs_info: "bg-purple-100 text-purple-800",
    awaiting_approval: "bg-indigo-100 text-indigo-800",
    approved: "bg-teal-100 text-teal-800",
    rejected: "bg-red-100 text-red-800",
    recovering: "bg-cyan-100 text-cyan-800",
    needs_attention: "bg-orange-100 text-orange-800",
    resolved: "bg-green-100 text-green-800",
    closed: "bg-zinc-200 text-zinc-800",
    critical: "bg-red-100 text-red-800",
    high: "bg-orange-100 text-orange-800",
    medium: "bg-amber-100 text-amber-800",
    low: "bg-zinc-100 text-zinc-700",
  };
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
        styles[value] ?? "bg-zinc-100 text-zinc-700"
      }`}
    >
      {formatStatus(value)}
    </span>
  );
}

function JobBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    queued: "bg-zinc-100 text-zinc-700",
    running: "bg-amber-100 text-amber-800",
    succeeded: "bg-green-100 text-green-800",
    failed: "bg-red-100 text-red-800",
  };
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
        styles[status] ?? "bg-zinc-100 text-zinc-700"
      }`}
    >
      {jobStatusLabel(status)}
    </span>
  );
}

export function IncidentsPanel({ role }: { role: string }) {
  const canWrite = role === "owner" || role === "admin";
  const [incidents, setIncidents] = useState<IncidentOut[]>([]);
  const [total, setTotal] = useState(0);
  const [pageOffset, setPageOffset] = useState(0);
  const [loadingList, setLoadingList] = useState(true);
  const [pipelines, setPipelines] = useState<PipelineOut[]>([]);
  const [pipelineId, setPipelineId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [severity, setSeverity] = useState("medium");
  const [errorSummary, setErrorSummary] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IncidentDetailOut | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [investigations, setInvestigations] = useState<InvestigationResult[]>([]);
  const [selectedResult, setSelectedResult] = useState<InvestigationResult | null>(null);
  const [job, setJob] = useState<JobOut | null>(null);
  const [evidenceType, setEvidenceType] = useState("error_message");
  const [evidenceTitle, setEvidenceTitle] = useState("");
  const [evidenceSource, setEvidenceSource] = useState("manual");
  const [evidenceContent, setEvidenceContent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [investigating, setInvestigating] = useState(false);
  const selectionRef = useRef(0);

  const loadIncidents = useCallback(async (offset: number) => {
    setLoadingList(true);
    try {
      const page = await apiFetch<IncidentPage>(
        `/incidents?limit=${PAGE_SIZE}&offset=${offset}`,
      );
      setIncidents(page.items);
      setTotal(page.total);
      setPageOffset(page.offset);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoadingList(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    apiFetch<IncidentPage>(`/incidents?limit=${PAGE_SIZE}&offset=0`)
      .then((page) => {
        if (!active) return;
        setIncidents(page.items);
        setTotal(page.total);
        setPageOffset(page.offset);
      })
      .catch((caught) => {
        if (active) setError(errorMessage(caught));
      })
      .finally(() => {
        if (active) setLoadingList(false);
      });
    apiFetch<PipelineOut[]>("/pipelines")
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
    setInvestigations([]);
    setSelectedResult(null);
    setJob(null);
    setError(null);
    setNotice(null);
    setLoadingDetail(true);
    try {
      const [incidentDetail, history, latestJob] = await Promise.all([
        apiFetch<IncidentDetailOut>(`/incidents/${id}`),
        apiFetch<InvestigationResult[]>(`/incidents/${id}/investigations`),
        apiFetch<JobOut | null>(`/incidents/${id}/investigation-job`),
      ]);
      if (selectionRef.current !== sequence) return;
      setDetail(incidentDetail);
      setInvestigations(history);
      setSelectedResult(history[0] ?? null);
      setJob(latestJob);
    } catch (caught) {
      if (selectionRef.current === sequence) setError(errorMessage(caught));
    } finally {
      if (selectionRef.current === sequence) setLoadingDetail(false);
    }
  }, []);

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
        const next = await apiFetch<JobOut>(`/jobs/${activeJobId}`);
        if (cancelled) return;
        consecutiveFailures = 0;
        setError(null);
        if (isTerminalJobStatus(next.status)) {
          let history: InvestigationResult[] | null = null;
          try {
            history = await apiFetch<InvestigationResult[]>(
              `/incidents/${selectedId}/investigations`,
            );
          } catch (caught) {
            if (!cancelled) {
              setError(`Could not load investigation results: ${errorMessage(caught)}`);
            }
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
            setNotice(null);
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
        if (caught instanceof ApiError && (caught.status === 401 || caught.status === 404)) {
          return;
        }
        consecutiveFailures += 1;
        if (consecutiveFailures >= 5) {
          setError(
            "Could not refresh investigation status. Select the incident again to retry.",
          );
          return;
        }
        setError(
          `Could not refresh investigation status (${errorMessage(caught)}). Retrying...`,
        );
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
      const created = await apiFetch<IncidentOut>("/incidents", {
        method: "POST",
        body: JSON.stringify({
          pipeline_id: pipelineId,
          title,
          description: description || undefined,
          severity,
          error_summary: errorSummary || undefined,
        }),
      });
      setTitle("");
      setDescription("");
      setErrorSummary("");
      setNotice("Incident created.");
      await loadIncidents(0);
      await selectIncident(created.id);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleAddEvidence(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedId || !canWrite) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiFetch(`/incidents/${selectedId}/evidence`, {
        method: "POST",
        body: JSON.stringify({
          evidence_type: evidenceType,
          source: evidenceSource,
          title: evidenceTitle,
          content: evidenceContent || undefined,
        }),
      });
      setEvidenceTitle("");
      setEvidenceContent("");
      setDetail(await apiFetch<IncidentDetailOut>(`/incidents/${selectedId}`));
      setNotice("Evidence attached.");
    } catch (caught) {
      setError(errorMessage(caught));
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
      const updated = await apiFetch<IncidentOut>(`/incidents/${selectedId}/status`, {
        method: "POST",
        body: JSON.stringify({ status: targetStatus }),
      });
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
      const accepted = await apiFetch<JobOut>(
        `/incidents/${selectedId}/investigations`,
        { method: "POST" },
      );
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

  const jobActive = job !== null && !isTerminalJobStatus(job.status);
  const rangeStart = total === 0 ? 0 : pageOffset + 1;
  const rangeEnd = Math.min(total, pageOffset + incidents.length);

  return (
    <div className="space-y-6">
      {!canWrite ? (
        <p className="rounded-md bg-zinc-100 px-3 py-2 text-sm text-zinc-700">
          Read-only view: workspace owners and admins can create incidents, attach evidence, and
          change status. Any member can start an investigation.
        </p>
      ) : null}

      {canWrite ? (
        <section className="rounded-xl border border-zinc-200 bg-white p-5">
          <h2 className="text-lg font-semibold text-zinc-900">Create an incident</h2>
          {pipelines.length === 0 ? (
            <p className="mt-2 text-sm text-zinc-600">
              Register a pipeline first in the Pipelines tab, then create an incident here.
            </p>
          ) : (
            <form onSubmit={handleCreateIncident} className="mt-4 grid gap-3 md:grid-cols-2">
              <label className="block text-sm font-medium text-zinc-800">
                Pipeline
                <select
                  required
                  value={pipelineId}
                  onChange={(event) => setPipelineId(event.target.value)}
                  className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-zinc-900"
                >
                  {pipelines.map((pipeline) => (
                    <option key={pipeline.id} value={pipeline.id}>
                      {pipeline.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block text-sm font-medium text-zinc-800">
                Severity
                <select
                  value={severity}
                  onChange={(event) => setSeverity(event.target.value)}
                  className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-zinc-900"
                >
                  {SEVERITIES.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block text-sm font-medium text-zinc-800 md:col-span-2">
                Title
                <input
                  required
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="Daily customer mart load failed"
                  className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
                />
              </label>
              <label className="block text-sm font-medium text-zinc-800 md:col-span-2">
                Description
                <textarea
                  rows={2}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
                />
              </label>
              <label className="block text-sm font-medium text-zinc-800 md:col-span-2">
                Error summary
                <input
                  value={errorSummary}
                  onChange={(event) => setErrorSummary(event.target.value)}
                  placeholder="ERROR: column customers.customer_tier does not exist"
                  className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 font-mono text-sm text-zinc-900 outline-none focus:border-blue-500"
                />
              </label>
              <div className="md:col-span-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
                >
                  {busy ? "Saving..." : "Create incident"}
                </button>
              </div>
            </form>
          )}
        </section>
      ) : null}

      {error ? (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p role="status" className="rounded-md bg-green-50 px-3 py-2 text-sm text-green-700">
          {notice}
        </p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[340px_1fr]">
        <section className="rounded-xl border border-zinc-200 bg-white p-4">
          <h2 className="text-base font-semibold text-zinc-900">
            Incidents <span className="text-sm font-normal text-zinc-500">({total})</span>
          </h2>
          {loadingList ? (
            <p className="mt-2 text-sm text-zinc-600">Loading incidents...</p>
          ) : incidents.length === 0 ? (
            <p className="mt-2 text-sm text-zinc-600">No incidents yet.</p>
          ) : (
            <>
              <ul className="mt-2 space-y-1">
                {incidents.map((incident) => (
                  <li key={incident.id}>
                    <button
                      type="button"
                      onClick={() => void selectIncident(incident.id)}
                      className={`w-full rounded-md px-3 py-2 text-left text-sm ${
                        selectedId === incident.id
                          ? "bg-blue-50 ring-1 ring-blue-300"
                          : "hover:bg-zinc-50"
                      }`}
                    >
                      <span className="block font-medium text-zinc-900">{incident.title}</span>
                      <span className="mt-1 flex items-center gap-2">
                        <Badge value={incident.severity} />
                        <Badge value={incident.status} />
                        <span className="text-xs text-zinc-500">
                          {formatDate(incident.created_at)}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {total > PAGE_SIZE ? (
                <div className="mt-3 flex items-center justify-between gap-2 text-xs text-zinc-600">
                  <button
                    type="button"
                    disabled={pageOffset === 0 || loadingList}
                    onClick={() => void loadIncidents(Math.max(0, pageOffset - PAGE_SIZE))}
                    className="rounded border border-zinc-300 px-2 py-1 disabled:opacity-50"
                  >
                    Previous
                  </button>
                  <span>
                    {rangeStart}-{rangeEnd} of {total}
                  </span>
                  <button
                    type="button"
                    disabled={pageOffset + PAGE_SIZE >= total || loadingList}
                    onClick={() => void loadIncidents(pageOffset + PAGE_SIZE)}
                    className="rounded border border-zinc-300 px-2 py-1 disabled:opacity-50"
                  >
                    Next
                  </button>
                </div>
              ) : null}
            </>
          )}
        </section>

        <section className="rounded-xl border border-zinc-200 bg-white p-5">
          {loadingDetail ? (
            <p className="text-sm text-zinc-600">Loading incident...</p>
          ) : detail === null ? (
            <p className="text-sm text-zinc-600">Select an incident to see its details.</p>
          ) : (
            <div className="space-y-5">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-xl font-semibold text-zinc-900">{detail.title}</h2>
                  <Badge value={detail.severity} />
                  <Badge value={detail.status} />
                </div>
                {detail.description ? (
                  <p className="mt-1 text-sm text-zinc-700">{detail.description}</p>
                ) : null}
                {detail.error_summary ? (
                  <pre className="mt-2 overflow-x-auto rounded-md bg-zinc-900 px-3 py-2 text-xs text-zinc-100">
                    {detail.error_summary}
                  </pre>
                ) : null}
                {canWrite && allowedNextStatuses(detail.status).length > 0 ? (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <span className="text-xs font-medium text-zinc-600">Change status:</span>
                    {allowedNextStatuses(detail.status).map((nextStatus) => (
                      <button
                        key={nextStatus}
                        type="button"
                        disabled={busy}
                        onClick={() => void handleStatusChange(nextStatus)}
                        className="rounded-md border border-zinc-300 px-2 py-1 text-xs font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-60"
                      >
                        {formatStatus(nextStatus)}
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>

              <div>
                <h3 className="text-base font-semibold text-zinc-900">
                  Evidence{" "}
                  <span className="text-sm font-normal text-zinc-500">
                    ({detail.evidence.length})
                  </span>
                </h3>
                {detail.evidence.length === 0 ? (
                  <p className="mt-1 text-sm text-zinc-600">
                    No evidence attached. You can investigate without evidence, but the result
                    will abstain.
                  </p>
                ) : (
                  <ul className="mt-2 space-y-2">
                    {detail.evidence.map((item) => (
                      <li key={item.id} className="rounded-md border border-zinc-200 p-3">
                        <p className="text-sm font-medium text-zinc-900">{item.title}</p>
                        <p className="text-xs text-zinc-500">
                          {formatStatus(item.evidence_type)} · source: {item.source}
                          {item.source_ref ? ` · ref: ${item.source_ref}` : ""} ·{" "}
                          {formatDate(item.collected_at)}
                        </p>
                        {item.content ? (
                          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-zinc-50 p-2 text-xs text-zinc-800">
                            {item.content}
                          </pre>
                        ) : item.content_ref ? (
                          <p className="mt-1 break-all text-xs text-zinc-500">
                            Content reference: {item.content_ref}
                          </p>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                )}

                {canWrite ? (
                  <form
                    onSubmit={handleAddEvidence}
                    className="mt-3 grid gap-2 rounded-md bg-zinc-50 p-3 md:grid-cols-2"
                  >
                    <label className="block text-sm font-medium text-zinc-800">
                      Evidence type
                      <select
                        value={evidenceType}
                        onChange={(event) => setEvidenceType(event.target.value)}
                        className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-zinc-900"
                      >
                        {EVIDENCE_TYPES.map((item) => (
                          <option key={item} value={item}>
                            {formatStatus(item)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="block text-sm font-medium text-zinc-800">
                      Source
                      <input
                        required
                        value={evidenceSource}
                        onChange={(event) => setEvidenceSource(event.target.value)}
                        className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900"
                      />
                    </label>
                    <label className="block text-sm font-medium text-zinc-800 md:col-span-2">
                      Title
                      <input
                        required
                        value={evidenceTitle}
                        onChange={(event) => setEvidenceTitle(event.target.value)}
                        className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900"
                      />
                    </label>
                    <label className="block text-sm font-medium text-zinc-800 md:col-span-2">
                      Content
                      <textarea
                        rows={3}
                        value={evidenceContent}
                        onChange={(event) => setEvidenceContent(event.target.value)}
                        className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 font-mono text-sm text-zinc-900"
                      />
                    </label>
                    <div className="md:col-span-2">
                      <button
                        type="submit"
                        disabled={busy}
                        className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm font-semibold text-zinc-800 hover:bg-zinc-100 disabled:opacity-60"
                      >
                        {busy ? "Attaching..." : "Attach evidence"}
                      </button>
                    </div>
                  </form>
                ) : null}
              </div>

              <div>
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => void handleInvestigate()}
                    disabled={investigating || jobActive}
                    className="rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
                  >
                    {investigating
                      ? "Starting..."
                      : job?.status === "queued"
                        ? "Queued..."
                        : job?.status === "running"
                          ? "Investigating..."
                          : "Run investigation"}
                  </button>
                  {job !== null ? (
                    <span className="flex flex-wrap items-center gap-2 text-xs text-zinc-600">
                      <span>Latest job:</span>
                      <JobBadge status={job.status} />
                      <span>
                        attempt {job.attempts}/{job.max_attempts}
                      </span>
                    </span>
                  ) : null}
                </div>
                {jobActive ? (
                  <p className="mt-2 text-sm text-zinc-600">
                    The investigation runs in the background. This page checks status every{" "}
                    {POLL_INTERVAL_MS / 1000} seconds and stops when the job finishes.
                  </p>
                ) : (
                  <p className="mt-2 text-sm text-zinc-600">
                    Runs as a background job. You can leave this page and return later; saved
                    results stay attached to the incident.
                  </p>
                )}
                {job?.status === "failed" && job.last_error ? (
                  <p className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">
                    Job error: {job.last_error}
                  </p>
                ) : null}

                {investigations.length > 0 ? (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {investigations.map((item, index) => (
                      <button
                        key={item.investigation_id}
                        type="button"
                        onClick={() => setSelectedResult(item)}
                        className={`rounded-md border px-2 py-1 text-xs ${
                          selectedResult?.investigation_id === item.investigation_id
                            ? "border-blue-400 bg-blue-50 text-blue-800"
                            : "border-zinc-200 text-zinc-600 hover:bg-zinc-50"
                        }`}
                      >
                        {index === 0 ? "Latest" : `Run ${investigations.length - index}`} ·{" "}
                        {formatStatus(item.grounding_status)}
                      </button>
                    ))}
                  </div>
                ) : null}

                <div className="mt-4 rounded-md border border-zinc-200 p-4">
                  {selectedResult ? (
                    <InvestigationView result={selectedResult} evidence={detail.evidence} />
                  ) : jobActive ? (
                    <p className="text-sm text-zinc-600">
                      Investigation is {jobStatusLabel(job?.status ?? "queued").toLowerCase()}.
                      Results appear here when the job finishes.
                    </p>
                  ) : job?.status === "failed" ? (
                    <p className="text-sm text-zinc-600">
                      The investigation job failed before saving a result. Check the job error
                      above, then run a new investigation.
                    </p>
                  ) : (
                    <p className="text-sm text-zinc-600">
                      No investigation results yet. Run an investigation to see grounded
                      findings.
                    </p>
                  )}
                </div>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
