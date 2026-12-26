import { describe, expect, it } from "vitest";
import type { DocumentsOut } from "../api/types";
import { fileProblem, readiness } from "../lib/rules";

const base: DocumentsOut = {
  case_name: "Example case",
  documents: [],
  inventory: [],
  completeness: { listed: 0, supplied: 0, missing: [], unlisted: [], conflicts: [], failed: 0, parsing: 0, inventory_status: "NONE" },
};

describe("run readiness", () => {
  it("needs at least one parsed document", () => {
    expect(readiness(base).ready).toBe(false);
  });
  it("waits for parsing to finish", () => {
    const d = { ...base, documents: [{ doc_key: "k", doc_id: null, filename: "a.pdf", status: "PARSED" as const }], completeness: { ...base.completeness, parsing: 1 } };
    expect(readiness(d)).toEqual({ ready: false, reasons: ["One file is still being read."] });
  });
  it("is ready with parsed documents even if some are missing (gaps stay visible in the run)", () => {
    const d = { ...base, documents: [{ doc_key: "k", doc_id: null, filename: "a.pdf", status: "PARSED" as const }], completeness: { ...base.completeness, missing: [{ doc_id: "03", title: "x" }] } };
    expect(readiness(d).ready).toBe(true);
  });
});

describe("file checks before upload", () => {
  it("accepts PDF and CSV in any letter case", () => {
    expect(fileProblem({ name: "Accounts.PDF", size: 10 })).toBeNull();
    expect(fileProblem({ name: "ledger.csv", size: 10 })).toBeNull();
  });
  it("explains a wrong type, an empty file and an oversized file", () => {
    expect(fileProblem({ name: "deck.xlsx", size: 10 })).toMatch(/Only PDF and CSV/);
    expect(fileProblem({ name: "a.pdf", size: 0 })).toMatch(/empty/);
    expect(fileProblem({ name: "a.pdf", size: 11 * 1024 * 1024 })).toMatch(/larger than 10 MB/);
  });
});
