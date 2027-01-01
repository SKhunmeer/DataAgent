export interface UserOut {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
}

export interface OrganizationOut {
  id: string;
  name: string;
  slug: string;
}

export interface AuthResponse {
  user: UserOut;
  organization: OrganizationOut;
  role: string;
}

export interface PipelineOut {
  id: string;
  name: string;
  orchestrator: string;
  external_dag_id: string;
  external_connection_ref: string;
  warehouse_type: string;
  is_active: boolean;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface TaskOut {
  id: string;
  external_task_id: string;
  task_type: string | null;
  depends_on_task_ids: string[];
}

export interface PipelineDetailOut extends PipelineOut {
  tasks: TaskOut[];
  task_order: string[];
}

export interface TaskRunOut {
  id: string;
  pipeline_task_id: string;
  external_task_run_id: string;
  try_number: number;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  log_size_bytes: number | null;
  error_summary: string | null;
}

export interface PipelineRunOut {
  id: string;
  organization_id: string;
  pipeline_id: string;
  external_run_id: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  run_metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  task_runs: TaskRunOut[];
}

export interface EvidenceOut {
  id: string;
  organization_id: string;
  incident_id: string;
  evidence_type: string;
  evidence_key: string | null;
  source: string;
  source_ref: string | null;
  title: string;
  content: string | null;
  content_ref: string | null;
  data: Record<string, unknown>;
  collected_at: string;
  created_at: string;
}

export interface IncidentOut {
  id: string;
  organization_id: string;
  pipeline_id: string;
  pipeline_run_id: string | null;
  failed_task_run_id: string | null;
  title: string;
  description: string | null;
  severity: string;
  status: string;
  source: string;
  external_ref: string | null;
  error_summary: string | null;
  failure_classification: string | null;
  opened_at: string;
  resolved_at: string | null;
  closed_at: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface IncidentDetailOut extends IncidentOut {
  evidence: EvidenceOut[];
}

export interface IncidentPage {
  items: IncidentOut[];
  total: number;
  limit: number;
  offset: number;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export interface JobOut {
  id: string;
  job_type: string;
  status: JobStatus;
  incident_id: string | null;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  run_after: string;
}

export interface InvestigationHypothesis {
  root_cause_id: string;
  root_cause_label: string;
  explanation: string;
  confidence: number;
  rank: number;
  missing_information: string[];
}

export interface EvidenceClaim {
  claim_id: string;
  root_cause_id: string;
  cited_evidence_ids: string[];
  relationship: string;
  reasoning: string;
}

export interface KnowledgeCitation {
  evidence_id: string;
  source_reference: string;
  title: string;
  document_version: number;
  section_path: string[];
  location: string | null;
  retrieval_method: string;
  final_rank: number;
}

export interface KnowledgeEvidenceClaim {
  claim_id: string;
  root_cause_id: string;
  cited_knowledge_ids: string[];
  relationship: string;
  reasoning: string;
}

export interface InvestigationResult {
  result_version: string;
  investigation_id: string;
  incident_id: string | null;
  prompt_version: string;
  execution_status: "success" | "failed";
  grounding_status:
    | "supported"
    | "partially_supported"
    | "insufficient_evidence"
    | "retrieval_failed"
    | "generation_failed";
  ranked_root_causes: InvestigationHypothesis[];
  primary_root_cause_id: string | null;
  overall_confidence: number | null;
  abstained: boolean;
  insufficient_information: boolean;
  abstention_reason: string | null;
  investigation_summary: string;
  evidence_claims: EvidenceClaim[];
  knowledge_claims: KnowledgeEvidenceClaim[];
  retrieved_knowledge: KnowledgeCitation[];
  attributed_component_ids: string[];
  localization: {
    status: string;
    component_type: string | null;
    component_id: string | null;
    explanation: string;
  };
  downstream_impact: { status: string; affected_targets: string[] };
  limitations: string[];
  model_name: string;
  model_version: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  estimated_cost_usd?: number | null;
  latency_ms: number | null;
  error_category: string | null;
}

export interface KnowledgeDocumentSummary {
  id: string;
  source_type: string;
  source_reference: string;
  title: string;
  media_type: string;
  version: number;
  status: "ready" | "failed";
  content_hash: string;
  metadata: Record<string, unknown>;
  access_roles: string[];
  source_updated_at: string | null;
  ingested_at: string;
  last_error_category: string | null;
  created_at: string;
  updated_at: string;
  chunk_count: number;
}

export interface KnowledgeChunkInspection {
  id: string;
  parent_id: string | null;
  sequence: number;
  is_parent: boolean;
  content: string;
  section_path: string[];
  location: string | null;
  content_kind: string;
  content_hash: string;
}

export interface KnowledgeDocumentInspection {
  document: KnowledgeDocumentSummary;
  chunks: KnowledgeChunkInspection[];
  total_chunks: number;
  limit: number;
  offset: number;
}

export interface KnowledgeDocumentPage {
  items: KnowledgeDocumentSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface IngestionOutcome {
  status: "ingested" | "unchanged" | "failed" | "deleted";
  document_id: string | null;
  document_version: number | null;
  chunk_count: number;
  error_category: string | null;
}
