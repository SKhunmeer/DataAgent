"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";

import { apiFetch, errorMessage } from "@/lib/api";
import type { PipelineOut } from "@/lib/types";

export function PipelinesPanel({ canWrite }: { canWrite: boolean }) {
  const [pipelines, setPipelines] = useState<PipelineOut[]>([]);
  const [name, setName] = useState("");
  const [dagId, setDagId] = useState("");
  const [connectionRef, setConnectionRef] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setPipelines(await apiFetch<PipelineOut[]>("/pipelines"));
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }, []);

  useEffect(() => {
    apiFetch<PipelineOut[]>("/pipelines")
      .then(setPipelines)
      .catch((caught) => setError(errorMessage(caught)))
      .finally(() => setLoading(false));
  }, []);

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await apiFetch<PipelineOut>("/pipelines", {
        method: "POST",
        body: JSON.stringify({
          name,
          external_dag_id: dagId,
          external_connection_ref: connectionRef,
        }),
      });
      setNotice(`Pipeline "${created.name}" registered.`);
      setName("");
      setDagId("");
      setConnectionRef("");
      await load();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[380px_1fr]">
      <section className="rounded-xl border border-zinc-200 bg-white p-5">
        <h2 className="text-lg font-semibold text-zinc-900">Register a pipeline</h2>
        {!canWrite ? (
          <p className="mt-2 text-sm text-zinc-600">
            Only workspace owners and admins can register pipelines.
          </p>
        ) : (
          <>
        <p className="mt-1 text-sm text-zinc-600">
          Incidents belong to a pipeline. Register one before creating an incident.
        </p>
        <form onSubmit={handleCreate} className="mt-4 space-y-3">
          <label className="block text-sm font-medium text-zinc-800">
            Name
            <input
              required
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Customer analytics"
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
            />
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            External DAG ID
            <input
              required
              value={dagId}
              onChange={(event) => setDagId(event.target.value)}
              placeholder="customer_analytics_daily"
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
            />
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            Connection reference
            <input
              required
              value={connectionRef}
              onChange={(event) => setConnectionRef(event.target.value)}
              placeholder="warehouse_default"
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
            />
          </label>
          {error ? (
            <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          ) : null}
          {notice ? (
            <p className="rounded-md bg-green-50 px-3 py-2 text-sm text-green-700">{notice}</p>
          ) : null}
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
          >
            {busy ? "Saving..." : "Register pipeline"}
          </button>
        </form>
          </>
        )}
      </section>

      <section className="rounded-xl border border-zinc-200 bg-white p-5">
        <h2 className="text-lg font-semibold text-zinc-900">Pipelines</h2>
        {loading ? (
          <p className="mt-3 text-sm text-zinc-600">Loading pipelines...</p>
        ) : error && pipelines.length === 0 ? (
          <p role="alert" className="mt-3 text-sm text-red-700">
            {error}
          </p>
        ) : pipelines.length === 0 ? (
          <p className="mt-3 text-sm text-zinc-600">No pipelines registered yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-zinc-100">
            {pipelines.map((pipeline) => (
              <li key={pipeline.id} className="py-3">
                <p className="font-medium text-zinc-900">{pipeline.name}</p>
                <p className="text-sm text-zinc-600">
                  DAG: <span className="font-mono">{pipeline.external_dag_id}</span> ·{" "}
                  {pipeline.orchestrator} · {pipeline.warehouse_type}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
