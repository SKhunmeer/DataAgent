import { apiFetch } from "@/lib/api";
import type {
  EvidenceOut,
  IncidentDetailOut,
  IncidentOut,
  IncidentPage,
  IngestionOutcome,
  InvestigationResult,
  JobOut,
  KnowledgeDocumentInspection,
  KnowledgeDocumentPage,
  PipelineDetailOut,
  PipelineOut,
  PipelineRunOut,
} from "@/lib/types";

export interface IncidentFilters {
  status?: string;
  severity?: string;
  pipelineId?: string;
  limit?: number;
  offset?: number;
}

export function buildIncidentQuery(filters: IncidentFilters): string {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.severity) params.set("severity", filters.severity);
  if (filters.pipelineId) params.set("pipeline_id", filters.pipelineId);
  params.set("limit", String(filters.limit ?? 25));
  params.set("offset", String(filters.offset ?? 0));
  return params.toString();
}

export interface TaskDefinitionInput {
  external_task_id: string;
  task_type?: string;
  depends_on_task_ids: string[];
}

export interface PipelineCreateInput {
  name: string;
  external_dag_id: string;
  external_connection_ref: string;
  orchestrator: string;
  warehouse_type: string;
  tasks?: TaskDefinitionInput[];
}

export interface IncidentCreateInput {
  pipeline_id: string;
  title: string;
  description?: string;
  severity: string;
  error_summary?: string;
}

export interface EvidenceCreateInput {
  evidence_type: string;
  source: string;
  title: string;
  content?: string;
}

export interface KnowledgeCreateInput {
  source_type: string;
  source_reference: string;
  title: string;
  content: string;
  media_type: string;
}

export function listPipelines(): Promise<PipelineOut[]> {
  return apiFetch<PipelineOut[]>("/pipelines");
}

export function createPipeline(payload: PipelineCreateInput): Promise<PipelineDetailOut> {
  return apiFetch<PipelineDetailOut>("/pipelines", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getPipeline(pipelineId: string): Promise<PipelineDetailOut> {
  return apiFetch<PipelineDetailOut>(`/pipelines/${pipelineId}`);
}

export function getPipelineRun(pipelineId: string, runId: string): Promise<PipelineRunOut> {
  return apiFetch<PipelineRunOut>(`/pipelines/${pipelineId}/runs/${runId}`);
}

export function listIncidents(filters: IncidentFilters = {}): Promise<IncidentPage> {
  return apiFetch<IncidentPage>(`/incidents?${buildIncidentQuery(filters)}`);
}

export function getIncident(incidentId: string): Promise<IncidentDetailOut> {
  return apiFetch<IncidentDetailOut>(`/incidents/${incidentId}`);
}

export function createIncident(payload: IncidentCreateInput): Promise<IncidentOut> {
  return apiFetch<IncidentOut>("/incidents", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function changeIncidentStatus(incidentId: string, status: string): Promise<IncidentOut> {
  return apiFetch<IncidentOut>(`/incidents/${incidentId}/status`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });
}

export function addIncidentEvidence(
  incidentId: string,
  payload: EvidenceCreateInput,
): Promise<EvidenceOut> {
  return apiFetch<EvidenceOut>(`/incidents/${incidentId}/evidence`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function startInvestigation(incidentId: string): Promise<JobOut> {
  return apiFetch<JobOut>(`/incidents/${incidentId}/investigations`, { method: "POST" });
}

export function listInvestigations(incidentId: string): Promise<InvestigationResult[]> {
  return apiFetch<InvestigationResult[]>(`/incidents/${incidentId}/investigations`);
}

export function getLatestInvestigationJob(incidentId: string): Promise<JobOut | null> {
  return apiFetch<JobOut | null>(`/incidents/${incidentId}/investigation-job`);
}

export function getJob(jobId: string): Promise<JobOut> {
  return apiFetch<JobOut>(`/jobs/${jobId}`);
}

export function listKnowledgeDocuments(
  limit = 25,
  offset = 0,
): Promise<KnowledgeDocumentPage> {
  return apiFetch<KnowledgeDocumentPage>(
    `/knowledge-documents?limit=${limit}&offset=${offset}`,
  );
}

export function inspectKnowledgeDocument(
  documentId: string,
  limit = 20,
  offset = 0,
): Promise<KnowledgeDocumentInspection> {
  return apiFetch<KnowledgeDocumentInspection>(
    `/knowledge-documents/${documentId}?limit=${limit}&offset=${offset}`,
  );
}

export function ingestKnowledgeDocument(payload: KnowledgeCreateInput): Promise<IngestionOutcome> {
  return apiFetch<IngestionOutcome>("/knowledge-documents", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteKnowledgeDocument(documentId: string): Promise<void> {
  return apiFetch<void>(`/knowledge-documents/${documentId}`, { method: "DELETE" });
}
