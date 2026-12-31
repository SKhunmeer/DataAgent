"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";

import { apiFetch, errorMessage } from "@/lib/api";
import type {
  IngestionOutcome,
  KnowledgeDocumentPage,
  KnowledgeDocumentSummary,
} from "@/lib/types";

const SOURCE_TYPES = [
  "runbook",
  "troubleshooting_guide",
  "architecture",
  "schema_documentation",
  "data_contract",
  "transformation_documentation",
  "lineage_documentation",
  "historical_incident",
  "historical_resolution",
];

export function KnowledgePanel({ canWrite }: { canWrite: boolean }) {
  const [documents, setDocuments] = useState<KnowledgeDocumentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [sourceType, setSourceType] = useState("runbook");
  const [sourceReference, setSourceReference] = useState("");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const page = await apiFetch<KnowledgeDocumentPage>("/knowledge-documents?limit=100");
      setDocuments(page.items);
      setTotal(page.total);
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }, []);

  useEffect(() => {
    apiFetch<KnowledgeDocumentPage>("/knowledge-documents?limit=100")
      .then((page) => {
        setDocuments(page.items);
        setTotal(page.total);
      })
      .catch((caught) => setError(errorMessage(caught)))
      .finally(() => setLoading(false));
  }, []);

  async function handleDelete(document: KnowledgeDocumentSummary) {
    if (!canWrite) return;
    if (!window.confirm(`Delete "${document.title}" and its indexed chunks?`)) return;
    setDeletingId(document.id);
    setError(null);
    setNotice(null);
    try {
      await apiFetch(`/knowledge-documents/${document.id}`, { method: "DELETE" });
      setNotice(`Deleted "${document.title}".`);
      await load();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setDeletingId(null);
    }
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const outcome = await apiFetch<IngestionOutcome>("/knowledge-documents", {
        method: "POST",
        body: JSON.stringify({
          source_type: sourceType,
          source_reference: sourceReference,
          title,
          content,
          media_type: "text/markdown",
        }),
      });
      if (outcome.status === "failed") {
        setError(`Ingestion failed: ${outcome.error_category ?? "unknown_error"}`);
      } else {
        setNotice(
          `Document ${outcome.status} (version ${outcome.document_version}, ${outcome.chunk_count} chunks).`,
        );
      }
      setTitle("");
      setContent("");
      setSourceReference("");
      await load();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[420px_1fr]">
      <section className="rounded-xl border border-zinc-200 bg-white p-5">
        <h2 className="text-lg font-semibold text-zinc-900">Add knowledge</h2>
        {!canWrite ? (
          <p className="mt-2 text-sm text-zinc-600">
            Only workspace owners and admins can add or delete knowledge documents.
          </p>
        ) : (
          <>
        <p className="mt-1 text-sm text-zinc-600">
          Historical runbooks, schemas and guides used as optional context during
          investigations. Text is normalized and credentials are redacted.
        </p>
        <form onSubmit={handleCreate} className="mt-4 space-y-3">
          <label className="block text-sm font-medium text-zinc-800">
            Source type
            <select
              value={sourceType}
              onChange={(event) => setSourceType(event.target.value)}
              className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-zinc-900"
            >
              {SOURCE_TYPES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            Source reference
            <input
              required
              value={sourceReference}
              onChange={(event) => setSourceReference(event.target.value)}
              placeholder="runbook://warehouse/select-grants"
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900"
            />
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            Title
            <input
              required
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Warehouse SELECT grants"
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900"
            />
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            Content
            <textarea
              required
              rows={6}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              placeholder="Markdown runbook content..."
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 font-mono text-sm text-zinc-900"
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
            {busy ? "Ingesting..." : "Ingest document"}
          </button>
        </form>
          </>
        )}
      </section>

      <section className="rounded-xl border border-zinc-200 bg-white p-5">
        <h2 className="text-lg font-semibold text-zinc-900">
          Knowledge documents{" "}
          <span className="text-sm font-normal text-zinc-500">({total})</span>
        </h2>
        {loading ? (
          <p className="mt-3 text-sm text-zinc-600">Loading knowledge documents...</p>
        ) : error && documents.length === 0 ? (
          <p role="alert" className="mt-3 text-sm text-red-700">
            {error}
          </p>
        ) : documents.length === 0 ? (
          <p className="mt-3 text-sm text-zinc-600">No knowledge documents yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-zinc-100">
            {documents.map((document) => (
              <li key={document.id} className="py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="font-medium text-zinc-900">{document.title}</p>
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs ${
                      document.status === "ready"
                        ? "bg-green-100 text-green-800"
                        : "bg-red-100 text-red-800"
                    }`}
                  >
                    {document.status}
                  </span>
                  {canWrite ? (
                    <button
                      type="button"
                      onClick={() => void handleDelete(document)}
                      disabled={deletingId === document.id}
                      className="ml-auto rounded border border-zinc-300 px-2 py-0.5 text-xs text-zinc-700 hover:bg-zinc-50 disabled:opacity-60"
                    >
                      {deletingId === document.id ? "Deleting..." : "Delete"}
                    </button>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-zinc-500">
                  {document.source_type} · v{document.version} · {document.chunk_count} chunks ·{" "}
                  <span className="font-mono">{document.source_reference}</span>
                </p>
                {document.last_error_category ? (
                  <p className="mt-1 text-xs text-red-700">
                    Last error: {document.last_error_category}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
