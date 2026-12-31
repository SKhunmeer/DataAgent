"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";

import { InvestigationView } from "@/components/InvestigationView";
import { apiFetch, errorMessage } from "@/lib/api";
import type {
  IncidentDetailOut,
  IncidentOut,
  IncidentPage,
  InvestigationResult,
  PipelineOut,
} from "@/lib/types";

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

function formatDate(value: string): string {
  return new Date(value).toLocaleString();
}

function Badge({ value }: { value: string }) {
  const styles: Record<string, string> = {
    open: "bg-red-100 text-red-800",
    investigating: "bg-amber-100 text-amber-800",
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
      {value}
    </span>
  );
}

export function IncidentsPanel() {
  const [incidents, setIncidents] = useState<IncidentOut[]>([]);
  const [pipelines, setPipelines] = useState<PipelineOut[]>([]);
  const [pipelineId, setPipelineId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [severity, setSeverity] = useState("medium");
  const [errorSummary, setErrorSummary] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IncidentDetailOut | null>(null);
  const [investigations, setInvestigations] = useState<InvestigationResult[]>([]);
  const [selectedResult, setSelectedResult] = useState<InvestigationResult | null>(null);
  const [evidenceType, setEvidenceType] = useState("error_message");
  const [evidenceTitle, setEvidenceTitle] = useState("");
  const [evidenceSource, setEvidenceSource] = useState("manual");
  const [evidenceContent, setEvidenceContent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [investigating, setInvestigating] = useState(false);

  const loadIncidents = useCallback(async () => {
    try {
      const page = await apiFetch<IncidentPage>("/incidents?limit=100");
      setIncidents(page.items);
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }, []);

  useEffect(() => {
    apiFetch<IncidentPage>("/incidents?limit=100")
      .then((page) => setIncidents(page.items))
      .catch((caught) => setError(errorMessage(caught)));
    apiFetch<PipelineOut[]>("/pipelines")
      .then((items) => {
        setPipelines(items);
        setPipelineId((current) => current || items[0]?.id || "");
      })
      .catch((caught) => setError(errorMessage(caught)));
  }, []);

  const selectIncident = useCallback(async (id: string) => {
    setSelectedId(id);
    setError(null);
    setNotice(null);
    try {
      const [incidentDetail, history] = await Promise.all([
        apiFetch<IncidentDetailOut>(`/incidents/${id}`),
        apiFetch<InvestigationResult[]>(`/incidents/${id}/investigations`),
      ]);
      setDetail(incidentDetail);
      setInvestigations(history);
      setSelectedResult(history[0] ?? null);
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }, []);

  async function handleCreateIncident(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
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
      await loadIncidents();
      await selectIncident(created.id);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleAddEvidence(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedId) return;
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

  async function handleInvestigate() {
    if (!selectedId) return;
    setInvestigating(true);
    setError(null);
    setNotice(null);
    try {
      const result = await apiFetch<InvestigationResult>(
        `/incidents/${selectedId}/investigate`,
        { method: "POST" },
      );
      const history = await apiFetch<InvestigationResult[]>(
        `/incidents/${selectedId}/investigations`,
      );
      setInvestigations(history);
      setSelectedResult(result);
      setNotice("Investigation finished and was saved.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setInvestigating(false);
    }
  }

  return (
    <div className="space-y-6">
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

      {error ? (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="rounded-md bg-green-50 px-3 py-2 text-sm text-green-700">{notice}</p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[340px_1fr]">
        <section className="rounded-xl border border-zinc-200 bg-white p-4">
          <h2 className="text-base font-semibold text-zinc-900">
            Incidents <span className="text-sm font-normal text-zinc-500">({incidents.length})</span>
          </h2>
          {incidents.length === 0 ? (
            <p className="mt-2 text-sm text-zinc-600">No incidents yet.</p>
          ) : (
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
          )}
        </section>

        <section className="rounded-xl border border-zinc-200 bg-white p-5">
          {detail === null ? (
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
              </div>

              <div>
                <h3 className="text-base font-semibold text-zinc-900">
                  Evidence <span className="text-sm font-normal text-zinc-500">({detail.evidence.length})</span>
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
                          {item.evidence_type} · source: {item.source} ·{" "}
                          {formatDate(item.collected_at)}
                        </p>
                        {item.content ? (
                          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-zinc-50 p-2 text-xs text-zinc-800">
                            {item.content}
                          </pre>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                )}

                <form onSubmit={handleAddEvidence} className="mt-3 grid gap-2 rounded-md bg-zinc-50 p-3 md:grid-cols-2">
                  <label className="block text-sm font-medium text-zinc-800">
                    Evidence type
                    <select
                      value={evidenceType}
                      onChange={(event) => setEvidenceType(event.target.value)}
                      className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-zinc-900"
                    >
                      {EVIDENCE_TYPES.map((item) => (
                        <option key={item} value={item}>
                          {item}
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
              </div>

              <div>
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => void handleInvestigate()}
                    disabled={investigating}
                    className="rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
                  >
                    {investigating ? "Investigating..." : "Run investigation"}
                  </button>
                  {investigating ? (
                    <span className="text-sm text-zinc-600">
                      This can take up to a minute when an AI provider is configured.
                    </span>
                  ) : null}
                </div>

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
                        {item.grounding_status.replaceAll("_", " ")}
                      </button>
                    ))}
                  </div>
                ) : null}

                <div className="mt-4 rounded-md border border-zinc-200 p-4">
                  {selectedResult ? (
                    <InvestigationView result={selectedResult} />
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
