/** Pure UI rules shared by components (kept out of component files for fast refresh and unit tests). */
import type { DocumentsOut, Review, ReviewAction, Run } from "../api/types";

export interface Draft { action: ReviewAction; reason: string }
export const EMPTY_DRAFT: Draft = { action: "CONFIRM", reason: "" };

export const MAX_FILE_BYTES = 10 * 1024 * 1024;
/** Checked in the browser so one bad file doesn't fail the whole batch; the API checks again. */
export function fileProblem(f: { name: string; size: number }): string | null {
  if (!/\.(pdf|csv)$/i.test(f.name)) return "Not uploaded. Only PDF and CSV files work";
  if (f.size === 0) return "Not uploaded. The file is empty";
  if (f.size > MAX_FILE_BYTES) return "Not uploaded. The file is larger than 10 MB";
  return null;
}

export const humanise = (s: string) => s.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

/** Mirrors the API rule (the server enforces it): going ahead needs a PASS and every review confirmed. Returns why it is unavailable. */
export function canClear(run: Run, reviews: Review[]): string | null {
  const waiting = reviews.filter((r) => r.status !== "CONFIRMED").length;
  const why: string[] = [];
  if (run.gate !== "PASS") why.push(`the check passes (the result is ${run.gate ?? "not set"})`);
  if (waiting > 0) why.push(`you've agreed with every issue (${waiting} of ${reviews.length} left)`);
  return why.length ? `Only possible when ${why.join(" and ")}.` : null;
}

/** Serious first, then by priority. The order does not move while the analyst works. */
export const sortReviews = (reviews: Review[]) =>
  [...reviews].sort((a, b) => Number(b.blocking) - Number(a.blocking) || a.priority.localeCompare(b.priority) || a.created_at.localeCompare(b.created_at));

export function readiness(docs: DocumentsOut | undefined): { ready: boolean; reasons: string[] } {
  if (!docs) return { ready: false, reasons: ["Loading documents"] };
  const reasons: string[] = [];
  if (docs.documents.filter((d) => d.status === "PARSED").length === 0) reasons.push("Upload at least one readable document.");
  if (docs.completeness.parsing > 0) reasons.push(docs.completeness.parsing === 1 ? "One file is still being read." : `${docs.completeness.parsing} files are still being read.`);
  return { ready: reasons.length === 0, reasons };
}
