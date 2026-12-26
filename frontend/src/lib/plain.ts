/** Plain-language wording for progress, activity and history. Wording for results is in wording.ts. */
import type { Activity, AuditEvent, Disposition, Evidence, ReviewStatus, Run, RunDetail } from "../api/types";
import { humanise } from "./rules";
import { DECISION, REVIEW_TEXT, issueWords, lower, readable } from "./wording";
import { formatCount } from "./utils";

export function stopReason(run: Run): string {
  const r = run.abort_reason ?? run.error_code ?? "";
  if (r === "INTERRUPTED") return "the check was interrupted";
  if (r === "KILL_SWITCH") return "checks are turned off at the moment";
  if (r === "ENQUEUE_FAILED") return "the check could not be started";
  if (r === "SOFT_DEADLINE") return "the time limit was reached";
  if (r.startsWith("BUDGET_")) return `the ${humanise(r.slice(7)).toLowerCase().replace(/s$/, "")} limit was reached`;
  if (r === "MODEL_ThrottlingException") return "the AI service was too busy";
  if (r.startsWith("MODEL_")) return "the AI service returned an error";
  if (r.startsWith("STAGE_ERROR:")) return `the "${humanise(r.slice(12))}" step failed`;
  return r ? "there was an unexpected error" : "not recorded";
}

// ---- stages ------------------------------------------------------------------------------------
export const PHASES = ["Reading the documents", "Finding what the company claims", "Looking for proof", "Checking the numbers and quotes", "Preparing the results"];
interface StageText { phase: number; now: string }
export const STAGES: Record<string, StageText> = {
  prepare: { phase: 0, now: "Reading each file and hiding personal details" },
  claims: { phase: 1, now: "Picking out the claims to check" },
  investigate: { phase: 2, now: "Opening documents to find proof" },
  assess: { phase: 3, now: "Working out the figures and checking every quote" },
  decide: { phase: 4, now: "Working out the result" },
  report: { phase: 4, now: "Preparing the report" },
};
export const STAGE_ORDER = Object.keys(STAGES);

// ---- activity ----------------------------------------------------------------------------------
export interface Line { text: string; tool: string; where: string; outcome: string; tone: "muted" | "amber"; at: string }

const docId = (ref: unknown): string | null => (typeof ref === "string" ? ref.replace(/^DOC/, "") : null);

export function activityLine(a: Activity, titles: Map<string, string>): Line {
  if (a.kind === "model") {
    const text = a.purpose === "claims" ? "Asked the AI for the claims" : "The AI chose what to do next";
    return { at: a.at, text, tool: "model", where: `${formatCount(a.input_tokens)} tokens in, ${formatCount(a.output_tokens)} out`, outcome: "Done", tone: "muted" };
  }
  const id = docId(a.locator?.doc);
  const doc = id ? `document ${id}${titles.get(id) ? `, ${titles.get(id)}` : ""}` : "";
  const text =
    a.tool_name === "record_evidence" ? "Handed in the proof it found"
    : a.tool_name === "search_documents" ? "Searched all documents"
    : doc ? `Read ${doc}` : "Looked through the documents";
  const ok = a.outcome === "OK";
  return {
    at: a.at, text, tool: a.tool_name ?? "tool", where: id ? `doc ${id}` : "data room",
    outcome: ok ? "Done" : `Refused: ${humanise(a.outcome ?? "unknown").toLowerCase()}`,
    tone: ok ? "muted" : "amber",
  };
}

// ---- evidence ------------------------------------------------------------------------------------
export const evidencePlace = (e: Evidence): string => (e.page ? `Page ${e.page}` : e.row ? `Row ${e.row}` : "Location unknown");
export const evidenceDoc = (e: Evidence): string => `Document ${e.doc_id ?? e.doc_ref}${e.title ? `, ${readable(e.title)}` : ""}`;

// ---- history --------------------------------------------------------------------------------------
const EVENTS: Record<string, string> = {
  CASE_CREATED: "Company added", UPLOADS_ISSUED: "Upload started", UPLOADS_COMPLETED: "Files uploaded", DOCUMENTS_PARSED: "Documents read",
  RUN_QUEUED: "Check requested", RUN_STARTED: "Check started", RUN_RESULT: "Result set", RUN_FINISHED: "Check finished", RUN_INTERRUPTED: "Check interrupted",
  RUN_ENQUEUE_FAILED: "Check could not start", REVIEW_DECISION: "Issue answered", DISPOSITION_SET: "Decision recorded", REPORT_SNAPSHOT: "Report saved",
};
export const eventActor = (e: AuditEvent, policy?: string): string =>
  e.type === "RUN_RESULT" ? `policy${policy ? ` ${policy}` : ""}` : e.actor.startsWith("user:") ? "you" : "the system";

export function eventText(e: AuditEvent, d: RunDetail, titles: Map<string, string>): { name: string; detail: string } {
  const v = e.data;
  const n = (k: string) => formatCount(typeof v[k] === "number" ? (v[k] as number) : null);
  const s = (k: string) => (typeof v[k] === "string" ? (v[k] as string) : "");
  const name = e.type === "RUN_RESULT" ? `Result set to ${String(v.gate ?? "unknown")}` : (EVENTS[e.type] ?? humanise(e.type));
  const choice = (k: string) => DECISION[s(k) as Disposition]?.label ?? "unknown";
  let detail = "";
  if (e.type === "UPLOADS_ISSUED" || e.type === "UPLOADS_COMPLETED") detail = `Files: ${n("count")}.`;
  else if (e.type === "DOCUMENTS_PARSED") detail = `${n("parsed")} could be read, ${n("failed")} could not.`;
  else if (e.type === "RUN_QUEUED") detail = v.model_mode === "fake" ? "Test run, without the real AI." : "";
  else if (e.type === "RUN_FINISHED") detail = s("status") === "COMPLETE" ? "It ran to the end." : "It stopped early, so the results are partial.";
  else if (e.type === "RUN_RESULT") detail = `Issues found: ${n("reviews")}. AI quotes rejected: ${n("invalid_citations")}.`;
  else if (e.type === "REVIEW_DECISION") {
    const r = d.reviews.find((x) => x.review_id === v.review_id);
    const f = r && d.findings.find((x) => x.finding_id === r.finding_id);
    detail = `${REVIEW_TEXT[s("to_status") as ReviewStatus] ?? "Answered"}${r ? `: ${issueWords(r, f, d, titles).title}` : ", in another check"}.`;
  } else if (e.type === "DISPOSITION_SET") detail = `${choice("disposition")}. Before that: ${lower(choice("previous"))}.`;
  else if (e.type === "REPORT_SNAPSHOT") detail = "A copy of the report was stored.";
  if (e.run_id && e.run_id !== d.run.run_id) detail = `${detail} From another check of this company.`.trim();
  return { name, detail };
}
