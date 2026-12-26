import type { RunDetail } from "../api/types";

/** Generic synthetic run payload for UI tests. No real company data. */
export function runDetail(over: Partial<RunDetail["run"]> = {}): RunDetail {
  return {
    case_name: "Example case", arr_gap_limit_pct: "20",
    run: {
      run_id: "run_1", status: "COMPLETE", created_at: "2026-01-01T00:00:00Z", gate: "FLAG", disposition: "PENDING",
      model_mode: "fake", model_id: "amazon.nova-lite-v1:0", version: 3,
      stages: [{ name: "prepare", status: "DONE", at: "2026-01-01T00:00:01Z" }],
      gate_detail: { gate: "FLAG", blocking_rules: [], reasons: [{ code: "OPEN_REVIEW", detail: "Reviews pending" }], rules: [], policy_version: "1.0" },
      ...over,
    },
    findings: [
      {
        finding_id: "F001", kind: "CLAIM", title: "Revenue claim", detail: "", rule_ids: [], priority: "P2", claim_id: "C1",
        category: "revenue", statement: "Recurring revenue is 100", verdict: "SUPPORTED", basis: "billing", observed: null,
        calculations: [{ operation: "annualise", inputs: ["10"], formula: "10 × 12", result: "120", currency: "AUD" }],
        evidence: ["Eaaaaaaaaaaaa", "Ebbbbbbbbbbbb"], limitations: [], requires_review: false,
      },
      {
        finding_id: "F002", kind: "RISK", title: "Unsigned agreement", rule_ids: ["UNSIGNED_EXECUTION_BLOCK"], priority: "P1", claim_id: null,
        category: null, statement: null, verdict: null, basis: null, observed: null, calculations: [], evidence: ["Eaaaaaaaaaaaa"],
        limitations: ["Signature block blank"], requires_review: true,
      },
    ],
    evidence: [
      { eid: "Eaaaaaaaaaaaa", doc_id: "05", doc_ref: "DOC05", kind: "pdf", page: 2, row: null, start: 0, end: 15, quote: "Signature: ____", role: "AGREEMENT", bbox: [10, 20, 100, 30], sha256: "x" },
      { eid: "Ebbbbbbbbbbbb", doc_id: "07", doc_ref: "DOC07", kind: "csv", page: null, row: 3, start: 0, end: 10, quote: "2025-02,10", role: "FINANCIAL", limited: true, sha256: "y" },
    ],
    reviews: [
      {
        review_id: "rev_1", run_id: "run_1", finding_id: "F002", title: "Unsigned agreement", kind: "RISK", rule_ids: ["UNSIGNED_EXECUTION_BLOCK"],
        priority: "P1", blocking: false, status: "OPEN", automated: {}, history: [], version: 1, created_at: "2026-01-01T00:00:02Z",
      },
    ],
    interrupted: false,
  };
}
