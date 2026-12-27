import { describe, expect, it } from "vitest";
import type { ReportRecord, RunDetail } from "../api/types";
import { runDetail } from "../test/fixtures";
import { buildReport } from "./build";

const record: ReportRecord = {
  generated_at: "2026-01-02T00:00:00Z", mock: false,
  inventory: { listed: [{ doc_id: "09", title: "Customer contract" }], missing: ["09"] },
  documents: [{ filename: "05 - Agreement.pdf", status: "PARSED" }, { filename: "scan.pdf", status: "FAILED" }],
};
const page = (d: RunDetail = runDetail(), over: Partial<ReportRecord> = {}) =>
  new DOMParser().parseFromString(buildReport(d, { ...record, ...over }, new Map([["09", "Customer contract"]])), "text/html");

describe("report", () => {
  it("gives the answer first, then the claims, the issues, the proof and the documents", () => {
    const headings = [...page().querySelectorAll("h1, h2")].map((h) => h.textContent);
    expect(headings).toEqual([
      "Example case", "Some things need checking", "Decision", "The claims at a glance", "Worth checking", "The proof behind each claim", "Documents", "How to read this report",
    ]);
  });
  it("uses plain words and leaves rule codes out", () => {
    const text = page().body.textContent;
    expect(text).toContain("An agreement isn't signed by everyone");
    expect(text).toContain("None of these issues has been answered yet.");
    expect(text).toContain("See Document 05 (page 2).");
    expect(text).toContain("Row 3: 2025-02  |  10");
    expect(text).toContain("Document 09, Customer contract");
    expect(text).toContain("scan.pdf");
    expect(text).not.toMatch(/[A-Z]+_[A-Z]+/);
  });
  it("shows answers and decisions, with or without a reason", () => {
    const d = runDetail({
      disposition: "DECLINE",
      disposition_history: [{ disposition: "DECLINE", reason: "Too risky for us", actor: "user:a", at: "2026-01-02T00:00:00Z", previous: "PENDING" }],
    });
    d.reviews[0] = { ...d.reviews[0]!, status: "CONFIRMED", history: [{ action: "CONFIRM", reason: "", actor: "user:a", at: "2026-01-02T00:00:00Z", from_status: "OPEN", to_status: "CONFIRMED" }] };
    const text = page(d).body.textContent;
    expect(text).toContain("Too risky for us");
    expect(text).toContain("Agreed");
  });
  it("never runs what a document contains", () => {
    const d = runDetail();
    d.case_name = "<script>alert(1)</script>";
    d.evidence[0]!.quote = '<img src="x" onerror="alert(1)">';
    const doc = page(d);
    expect(doc.querySelectorAll("script, img")).toHaveLength(0);
    expect(doc.body.textContent).toContain("<script>alert(1)</script>");
  });
  it("says when a run is a test or did not finish", () => {
    const text = page(runDetail({ status: "INCOMPLETE", abort_reason: "BUDGET_TOOL_CALLS" }), { mock: true }).body.textContent;
    expect(text).toContain("This is a test run.");
    expect(text).toContain("This report is partial. Reason: the tool call limit was reached.");
  });
});
