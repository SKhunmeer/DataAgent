"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  CheckCircleIcon,
  DatabaseIcon,
  FileTextIcon,
  KnowledgeIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  TrashIcon,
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
import { formatDateTime } from "@/lib/format";
import {
  deleteKnowledgeDocument,
  ingestKnowledgeDocument,
  inspectKnowledgeDocument,
  listKnowledgeDocuments,
} from "@/lib/resources";
import type {
  KnowledgeDocumentInspection,
  KnowledgeDocumentSummary,
  KnowledgeChunkInspection,
} from "@/lib/types";
import { formatStatus } from "@/lib/workflows";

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
const DOC_PAGE_SIZE = 25;
const CHUNK_PAGE_SIZE = 20;

function ChunkCard({ chunk }: { chunk: KnowledgeChunkInspection }) {
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs font-semibold text-slate-800">
          #{chunk.sequence}
        </span>
        {chunk.is_parent ? <Badge tone="purple">parent</Badge> : <Badge tone="blue">chunk</Badge>}
        <Badge>{chunk.content_kind}</Badge>
        {chunk.section_path.length > 0 ? (
          <span className="text-xs text-slate-500">{chunk.section_path.join(" / ")}</span>
        ) : null}
        {chunk.location ? (
          <span className="font-mono text-[11px] text-slate-400">{chunk.location}</span>
        ) : null}
      </div>
      <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-md bg-slate-50 p-2.5 font-mono text-xs leading-5 text-slate-700">
        {chunk.content}
      </pre>
      <p className="mt-1.5 break-all font-mono text-[10px] text-slate-400">
        hash {chunk.content_hash}
      </p>
    </li>
  );
}

export function KnowledgePanel({ canWrite }: { canWrite: boolean }) {
  const [documents, setDocuments] = useState<KnowledgeDocumentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [sourceType, setSourceType] = useState("runbook");
  const [sourceReference, setSourceReference] = useState("");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [inspection, setInspection] = useState<KnowledgeDocumentInspection | null>(null);
  const [inspectionLoading, setInspectionLoading] = useState(false);
  const [inspectionError, setInspectionError] = useState<string | null>(null);
  const [chunkOffset, setChunkOffset] = useState(0);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const inspectionRef = useRef(0);
  const listRef = useRef(0);

  const loadDocuments = useCallback(async (nextOffset = 0) => {
    const sequence = ++listRef.current;
    setLoading(true);
    try {
      const page = await listKnowledgeDocuments(DOC_PAGE_SIZE, nextOffset);
      if (listRef.current !== sequence) return;
      setDocuments(page.items);
      setTotal(page.total);
      setOffset(page.offset);
    } catch (caught) {
      if (listRef.current === sequence) setError(errorMessage(caught));
    } finally {
      if (listRef.current === sequence) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadDocuments(0);
    }, 0);
    return () => clearTimeout(timer);
  }, [loadDocuments]);

  const loadInspection = useCallback(async (documentId: string, nextChunkOffset: number) => {
    const sequence = ++inspectionRef.current;
    setInspectionLoading(true);
    setInspectionError(null);
    try {
      const result = await inspectKnowledgeDocument(
        documentId,
        CHUNK_PAGE_SIZE,
        nextChunkOffset,
      );
      if (inspectionRef.current !== sequence) return;
      setInspection(result);
      setChunkOffset(result.offset);
    } catch (caught) {
      if (inspectionRef.current === sequence) setInspectionError(errorMessage(caught));
    } finally {
      if (inspectionRef.current === sequence) setInspectionLoading(false);
    }
  }, []);

  function selectDocument(documentId: string) {
    setSelectedId(documentId);
    setInspection(null);
    setInspectionError(null);
    setChunkOffset(0);
    setConfirmDelete(false);
    void loadInspection(documentId, 0);
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const outcome = await ingestKnowledgeDocument({
        source_type: sourceType,
        source_reference: sourceReference.trim(),
        title: title.trim(),
        content,
        media_type: "text/markdown",
      });
      if (outcome.status === "failed") {
        setError(`Ingestion failed: ${outcome.error_category ?? "unknown_error"}`);
      } else {
        setNotice(
          `Document ${outcome.status} (version ${outcome.document_version ?? "—"}, ${outcome.chunk_count} chunks).`,
        );
      }
      setTitle("");
      setContent("");
      setSourceReference("");
      setShowForm(false);
      await loadDocuments(0);
      if (outcome.document_id) {
        setSelectedId(outcome.document_id);
        setConfirmDelete(false);
        void loadInspection(outcome.document_id, 0);
      }
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(document: KnowledgeDocumentSummary) {
    if (!canWrite) return;
    setDeleting(true);
    setError(null);
    setNotice(null);
    try {
      await deleteKnowledgeDocument(document.id);
      setNotice(`Deleted "${document.title}".`);
      setConfirmDelete(false);
      if (selectedId === document.id) {
        setSelectedId(null);
        setInspection(null);
      }
      const nextOffset = documents.length === 1 && offset > 0 ? Math.max(0, offset - DOC_PAGE_SIZE) : offset;
      await loadDocuments(nextOffset);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setDeleting(false);
    }
  }

  const selectedDocument =
    inspection?.document ?? documents.find((item) => item.id === selectedId) ?? null;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Knowledge"
        title="Knowledge & RAG management"
        description="Manage historical runbooks, schemas, and guides. Documents are normalized, chunked, and searched as optional investigation context."
        actions={
          <>
            <Button onClick={() => void loadDocuments(offset)} disabled={loading}>
              <RefreshIcon className="h-4 w-4" />
              Refresh
            </Button>
            {canWrite ? (
              <Button variant="primary" onClick={() => setShowForm((value) => !value)}>
                <PlusIcon className="h-4 w-4" />
                {showForm ? "Close form" : "Add knowledge"}
              </Button>
            ) : null}
          </>
        }
      />

      {!canWrite ? (
        <NoticeBanner tone="info">
          Read-only view: workspace owners and admins can ingest or delete knowledge documents.
          All members can inspect document metadata and indexed chunks.
        </NoticeBanner>
      ) : null}

      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      {notice ? <NoticeBanner>{notice}</NoticeBanner> : null}

      {showForm && canWrite ? (
        <Card>
          <SectionHeading
            title="Add knowledge document"
            description="Text is normalized and credentials are redacted during ingestion. Markdown is stored as text/markdown."
          />
          <form onSubmit={handleCreate} className="mt-4 grid gap-4 md:grid-cols-2">
            <label className={labelClass}>
              Source type
              <select
                value={sourceType}
                onChange={(event) => setSourceType(event.target.value)}
                className={inputClass}
              >
                {SOURCE_TYPES.map((item) => (
                  <option key={item} value={item}>
                    {formatStatus(item)}
                  </option>
                ))}
              </select>
            </label>
            <label className={labelClass}>
              Source reference
              <input
                required
                value={sourceReference}
                onChange={(event) => setSourceReference(event.target.value)}
                placeholder="runbook://warehouse/select-grants"
                className={inputClass}
              />
            </label>
            <label className={`${labelClass} md:col-span-2`}>
              Title
              <input
                required
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="Warehouse SELECT grants"
                className={inputClass}
              />
            </label>
            <label className={`${labelClass} md:col-span-2`}>
              Content
              <textarea
                required
                rows={8}
                value={content}
                onChange={(event) => setContent(event.target.value)}
                placeholder={"# Runbook\n\nDescribe the failure signature, diagnosis, and resolution..."}
                className={`${inputClass} font-mono text-xs`}
              />
            </label>
            <div className="flex flex-wrap gap-2 md:col-span-2">
              <Button type="submit" variant="primary" disabled={busy}>
                {busy ? <Spinner /> : <PlusIcon className="h-4 w-4" />}
                {busy ? "Ingesting..." : "Ingest document"}
              </Button>
              <Button onClick={() => setShowForm(false)} disabled={busy}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-[minmax(340px,0.85fr)_minmax(0,1.5fr)]">
        <Card padding="p-0">
          <div className="p-4">
            <SectionHeading title="Documents" count={total} />
          </div>
          {loading ? (
            <div className="border-t border-slate-100 px-4 py-3">
              <LoadingRows label="Loading knowledge documents..." />
            </div>
          ) : documents.length === 0 ? (
            <div className="border-t border-slate-100 p-4">
              <EmptyState
                compact
                icon={<DatabaseIcon className="h-6 w-6" />}
                title="No knowledge documents yet"
                description="Add runbooks, contracts, or schema documentation to give investigations optional historical context."
                action={
                  canWrite ? (
                    <Button size="sm" variant="primary" onClick={() => setShowForm(true)}>
                      Add knowledge
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : (
            <>
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {documents.map((document) => {
                  const selected = selectedId === document.id;
                  return (
                    <li key={document.id} className="flex">
                      <button
                        type="button"
                        onClick={() => selectDocument(document.id)}
                        className={`min-w-0 flex-1 px-4 py-3 text-left transition ${
                          selected ? "bg-blue-50/70" : "hover:bg-slate-50"
                        }`}
                      >
                        <span className="flex items-start justify-between gap-2">
                          <span className="min-w-0 text-sm font-medium text-slate-900">
                            {document.title}
                          </span>
                          <StatusBadge value={document.status} dot />
                        </span>
                        <span className="mt-1 block truncate font-mono text-[11px] text-slate-500">
                          {document.source_reference}
                        </span>
                        <span className="mt-1.5 block text-xs text-slate-500">
                          {formatStatus(document.source_type)} · v{document.version} ·{" "}
                          {document.chunk_count} chunk
                          {document.chunk_count === 1 ? "" : "s"}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <div className="px-4 pb-3">
                <Pagination
                  total={total}
                  limit={DOC_PAGE_SIZE}
                  offset={offset}
                  loading={loading}
                  onChange={(nextOffset) => void loadDocuments(nextOffset)}
                />
              </div>
            </>
          )}
        </Card>

        <Card>
          {inspectionLoading && !inspection ? (
            <LoadingRows label="Loading document inspection..." />
          ) : inspectionError ? (
            <div className="space-y-3">
              <ErrorAlert>{inspectionError}</ErrorAlert>
              {selectedId ? (
                <Button size="sm" onClick={() => void loadInspection(selectedId, chunkOffset)}>
                  <RefreshIcon className="h-3.5 w-3.5" />
                  Retry
                </Button>
              ) : null}
            </div>
          ) : selectedDocument === null ? (
            <EmptyState
              icon={<KnowledgeIcon className="h-7 w-7" />}
              title="Select a document"
              description="Inspect document metadata, ingestion status, indexed chunks, and section locations."
            />
          ) : (
            <div className="space-y-5">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-xl font-semibold tracking-tight text-slate-900">
                      {selectedDocument.title}
                    </h2>
                    <StatusBadge value={selectedDocument.status} dot />
                  </div>
                  <p className="mt-1 break-all font-mono text-xs text-slate-500">
                    {selectedDocument.source_reference}
                  </p>
                </div>
                {canWrite ? (
                  confirmDelete ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="danger"
                        onClick={() => void handleDelete(selectedDocument)}
                        disabled={deleting}
                      >
                        {deleting ? <Spinner /> : <TrashIcon className="h-3.5 w-3.5" />}
                        {deleting ? "Deleting..." : "Confirm delete"}
                      </Button>
                      <Button size="sm" onClick={() => setConfirmDelete(false)} disabled={deleting}>
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button size="sm" variant="danger" onClick={() => setConfirmDelete(true)}>
                      <TrashIcon className="h-3.5 w-3.5" />
                      Delete
                    </Button>
                  )
                ) : null}
              </div>

              {selectedDocument.status === "failed" ? (
                <div className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-3 text-sm text-red-800">
                  <p className="flex items-center gap-1.5 font-semibold">
                    <FileTextIcon className="h-4 w-4" />
                    Ingestion failed
                  </p>
                  <p className="mt-1 text-xs">
                    Error category:{" "}
                    <span className="font-mono">
                      {selectedDocument.last_error_category ?? "unknown"}
                    </span>
                  </p>
                </div>
              ) : (
                <p className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                  <CheckCircleIcon className="h-3.5 w-3.5" />
                  Indexed and ready for retrieval as optional investigation context.
                </p>
              )}

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Document version
                  </p>
                  <p className="mt-1 text-sm text-slate-800">v{selectedDocument.version}</p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Indexed chunks
                  </p>
                  <p className="mt-1 text-sm text-slate-800">{selectedDocument.chunk_count}</p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Source type
                  </p>
                  <p className="mt-1 text-sm text-slate-800">
                    {formatStatus(selectedDocument.source_type)}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Media type
                  </p>
                  <p className="mt-1 text-sm text-slate-800">{selectedDocument.media_type}</p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Ingested
                  </p>
                  <p className="mt-1 text-sm text-slate-800">
                    {formatDateTime(selectedDocument.ingested_at)}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    Last updated
                  </p>
                  <p className="mt-1 text-sm text-slate-800">
                    {formatDateTime(selectedDocument.updated_at)}
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-500">Access roles:</span>
                {selectedDocument.access_roles.length === 0 ? (
                  <Badge tone="slate">all workspace roles</Badge>
                ) : (
                  selectedDocument.access_roles.map((role) => (
                    <Badge key={role} tone="blue">
                      {role}
                    </Badge>
                  ))
                )}
              </div>

              <div>
                <SectionHeading
                  title="Indexed chunks"
                  count={inspection?.total_chunks ?? selectedDocument.chunk_count}
                  description="Actual stored chunk records returned by the document inspection endpoint."
                />
                {inspection === null ? (
                  <p className="mt-2 text-sm text-slate-500">
                    Chunks are available after the inspection request completes.
                  </p>
                ) : inspection.chunks.length === 0 ? (
                  <div className="mt-3">
                    <EmptyState
                      compact
                      icon={<SearchIcon className="h-6 w-6" />}
                      title="No chunks stored"
                      description="This document has no indexed chunk records to inspect."
                    />
                  </div>
                ) : (
                  <>
                    {inspectionLoading ? (
                      <div className="mt-2">
                        <LoadingRows label="Refreshing chunks..." />
                      </div>
                    ) : (
                      <ul className="mt-3 space-y-2.5">
                        {inspection.chunks.map((chunk) => (
                          <ChunkCard key={chunk.id} chunk={chunk} />
                        ))}
                      </ul>
                    )}
                    <div className="mt-3">
                      <Pagination
                        total={inspection.total_chunks}
                        limit={inspection.limit}
                        offset={inspection.offset}
                        loading={inspectionLoading}
                        onChange={(nextOffset) => {
                          if (selectedId) void loadInspection(selectedId, nextOffset);
                        }}
                      />
                    </div>
                  </>
                )}
              </div>

              {Object.keys(selectedDocument.metadata).length > 0 ? (
                <div>
                  <SectionHeading title="Metadata" />
                  <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 font-mono text-xs leading-5 text-slate-100">
                    {JSON.stringify(selectedDocument.metadata, null, 2)}
                  </pre>
                </div>
              ) : null}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
