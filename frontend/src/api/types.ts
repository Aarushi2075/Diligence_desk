/** API contract types. Kept in step with backend/api/schemas.py; CI checks the generated OpenAPI types (schema.d.ts). */
export type Gate = "PASS" | "FLAG" | "FAIL";
export type RunStatus = "QUEUED" | "RUNNING" | "COMPLETE" | "INCOMPLETE" | "FAILED";
export type Verdict = "SUPPORTED" | "CONTRADICTED" | "PARTIALLY_SUPPORTED" | "CONFLICTING" | "UNVERIFIED";
export type ReviewStatus = "OPEN" | "CONFIRMED" | "DISPUTED" | "EVIDENCE_REQUESTED" | "ESCALATED";
export type ReviewAction = "CONFIRM" | "DISPUTE" | "REQUEST_EVIDENCE" | "ESCALATE";
export type Disposition = "PENDING" | "REQUEST_EVIDENCE" | "ESCALATE" | "DECLINE" | "CLEAR_FOR_NEXT_STAGE";
export type DocStatus = "UPLOADED" | "PARSED" | "FAILED" | "DUPLICATE" | "MISSING";

export interface CaseSummary {
  case_id: string;
  name: string;
  created_at: string;
  latest_run_id: string | null;
  latest_status: RunStatus | null;
  latest_gate: Gate | null;
  latest_disposition: Disposition | null;
}

export interface UploadTicket {
  upload_id: string;
  filename: string;
  url: string;
  fields: Record<string, string>;
  max_bytes: number;
  expires_at: string;
}

export interface DocumentOut {
  doc_key: string;
  doc_id: string | null;
  filename: string;
  status: DocStatus;
  size?: number | null;
  sha256?: string | null;
  page_count?: number | null;
  row_count?: number | null;
  error_code?: string | null;
  error_message?: string | null;
  duplicate_of?: string | null;
  conflict?: boolean;
  warnings?: { code: string; page?: number; detail?: string }[];
}

export interface InventoryItem {
  doc_id: string;
  title: string;
  expected_pages?: number | null;
}

export interface DocumentsOut {
  case_name: string;
  documents: DocumentOut[];
  inventory: InventoryItem[];
  completeness: {
    listed: number;
    supplied: number;
    missing: InventoryItem[];
    unlisted: string[];
    conflicts: string[];
    failed: number;
    parsing: number;
    inventory_status: string;
  };
}

export interface Stage {
  name: string;
  status: "RUNNING" | "DONE" | "FAILED" | "BLOCKED";
  at: string;
  counts?: Record<string, unknown>;
}

export interface Activity {
  at: string;
  kind: "tool" | "model";
  tool_name?: string;
  locator?: Record<string, unknown>;
  outcome?: string;
  purpose?: string;
  input_tokens?: number;
  output_tokens?: number;
}

export interface Money {
  amount: string;
  currency: string | null;
  as_of?: string;
}

export interface GateDetail {
  gate: Gate;
  blocking_rules: string[];
  reasons: { code: string; detail: string }[];
  rules: { rule_id: string; priority: string; blocking: boolean; known?: boolean; verified?: boolean; finding_id: string | null; detail: string }[];
  policy_version: string;
}

export interface Run {
  run_id: string;
  status: RunStatus;
  created_at: string;
  started_at?: string;
  finished_at?: string;
  stage?: string | null;
  stages?: Stage[];
  activity?: Activity[];
  gate: Gate | null;
  gate_detail?: GateDetail;
  disposition: Disposition;
  disposition_history?: { disposition: Disposition; reason: string; actor: string; at: string; previous: Disposition }[];
  model_mode: "fake" | "bedrock";
  model_id: string;
  region?: string;
  policy_version?: string;
  policy_hash?: string;
  usage?: { model_calls: number; tool_calls: number; input_tokens: number; output_tokens: number };
  cost?: { usd: string | null; status: string; rate_date: string | null; model_id?: string; region?: string; input_tokens?: number; output_tokens?: number };
  prompt_version?: string;
  parser_version?: string;
  redactor_version?: string;
  manifest_hash?: string;
  invalid_citations?: { code: string; detail?: string }[];
  summary?: {
    claimed_arr: Money | null;
    annualised_mrr: Money | null;
    founder_pct_as_entered: string | null;
    runway_months: string | null;
    cap_total_pct: string | null;
  };
  claims?: { claim_id: string; text: string; category: string; metric: string; value: string | null; currency: string | null; parent_id: string | null }[];
  coverage_gaps?: string[];
  counts?: Record<string, number>;
  abort_reason?: string | null;
  error_code?: string | null;
  version: number;
}

export interface Calculation {
  operation: string;
  inputs: string[];
  formula: string;
  result: string;
  currency: string | null;
  extra?: Record<string, unknown>;
}

export interface Finding {
  finding_id: string;
  kind: "CLAIM" | "RISK" | "GAP";
  title: string;
  detail?: string;
  rule_ids: string[];
  priority: string | null;
  claim_id: string | null;
  category: string | null;
  statement: string | null;
  verdict: Verdict | null;
  basis: string | null;
  observed: Record<string, unknown> | null;
  calculations: Calculation[];
  evidence: string[];
  limitations: string[];
  requires_review: boolean;
}

export interface Evidence {
  eid: string;
  doc_id: string | null;
  doc_ref: string;
  doc_key?: string;
  title?: string;
  masked_quote?: string;
  independent?: boolean;
  kind: "pdf" | "csv";
  page: number | null;
  row: number | null;
  /** Where the quote sits in the text of its page or row. */
  start: number;
  end: number;
  quote: string;
  role: string;
  limited?: boolean;
  bbox?: number[] | null;
  sha256: string;
}

export interface Review {
  review_id: string;
  run_id: string;
  finding_id: string | null;
  title: string;
  kind: string;
  rule_ids: string[];
  priority: string;
  blocking: boolean;
  status: ReviewStatus;
  automated: Record<string, unknown>;
  history: { action: ReviewAction; reason: string; actor: string; at: string; from_status: ReviewStatus; to_status: ReviewStatus }[];
  version: number;
  created_at: string;
}

export interface RunDetail {
  case_name: string;
  /** Null when the run used a different policy version from the one now deployed. */
  arr_gap_limit_pct: string | null;
  run: Run;
  findings: Finding[];
  evidence: Evidence[];
  reviews: Review[];
  interrupted: boolean;
}

/** The stored record of a run (backend/diligence/report.py). Only the fields the report page uses are listed. */
export interface ReportRecord {
  generated_at: string;
  mock: boolean;
  inventory: { listed: InventoryItem[]; missing: string[] };
  documents: { filename: string; status: DocStatus }[];
}

export interface EvidenceOut {
  evidence: Evidence;
  url: string;
  url_expires_in: number;
  content_type: string;
  filename: string;
}

export interface AuditEvent {
  id: string;
  at: string;
  type: string;
  actor: string;
  run_id: string | null;
  data: Record<string, unknown>;
}
