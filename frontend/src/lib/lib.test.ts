import { describe, expect, it } from "vitest";
import type { Run } from "../api/types";
import { activityLine, stopReason } from "./plain";
import { noteText, parseCsv } from "./source";
import { calcResult, formatAmount, formatCount, formatPeriod } from "./utils";

const titles = new Map([["04", "ledger"]]);
const tool = (tool_name: string, locator: Record<string, unknown>, outcome = "OK") => activityLine({ at: "t", kind: "tool", tool_name, locator, outcome }, titles);

describe("plain language", () => {
  it("turns tool calls into readable lines without claiming that evidence was found", () => {
    expect(tool("read_documents", { doc: "DOC04" })).toMatchObject({ text: "Read document 04, ledger", outcome: "Done" });
    expect(tool("search_documents", {}).text).toBe("Searched all documents");
    expect(tool("record_evidence", {}, "ERROR")).toMatchObject({ outcome: "Refused: error", tone: "amber" });
  });
  it("still reads the activity of checks made before the tools changed", () => {
    expect(tool("read_rows", { doc: "DOC04", rows: "18-23" }).text).toBe("Read document 04, ledger");
    expect(tool("list_documents", {}).text).toBe("Looked through the documents");
  });
  it("explains why a run stopped", () => {
    const why = (abort_reason: string) => stopReason({ abort_reason } as Run);
    expect(why("BUDGET_MODEL_CALLS")).toBe("the model call limit was reached");
    expect(why("SOFT_DEADLINE")).toBe("the time limit was reached");
    expect(why("STAGE_ERROR:assess")).toBe('the "Assess" step failed');
  });
});

describe("unknown values are never shown as zero or blank", () => {
  it("says unknown", () => {
    expect(formatAmount(null, "AUD")).toBe("unknown");
    expect(formatAmount("0", "AUD")).toBe("AUD 0");
    expect(formatCount(undefined)).toBe("unknown");
    expect(formatPeriod("2026-10")).toBe("October 2026");
  });
});

describe("calculation results", () => {
  it("uses the unit of the operation, not the currency, for percentages and months", () => {
    expect(calcResult({ operation: "annualise", result: "601356", currency: "AUD" })).toBe("AUD 601,356");
    expect(calcResult({ operation: "gap_pct", result: "58.16", currency: "AUD" })).toBe("58.16%");
    expect(calcResult({ operation: "runway", result: "5.50", currency: "AUD" })).toBe("5.50 months");
  });
});

describe("CSV files", () => {
  it("reads a title or note as one text, commas included, but never a row of data", () => {
    expect(noteText(["Note: leaves out setup fees", " rebates", " and credits", ""])).toBe("Note: leaves out setup fees, rebates, and credits");
    expect(noteText(["", "Monthly revenue", ""])).toBe("Monthly revenue");
    expect(noteText(["Jan", "10"])).toBeNull();
    expect(noteText([""])).toBeNull();
  });
  it("splits quoted and empty cells", () => {
    expect(parseCsv('a,"b, c","d ""e"""\r\na,,\r\n')).toEqual([{ line: 1, cells: ["a", "b, c", 'd "e"'] }, { line: 2, cells: ["a", "", ""] }]);
  });
  it("keeps a note that runs over several lines as one row, numbered by its first line", () => {
    expect(parseCsv('month,mrr\n"Note: first part,\nsecond part"\n\nJan,10')).toEqual([
      { line: 1, cells: ["month", "mrr"] }, { line: 2, cells: ["Note: first part,\nsecond part"] }, { line: 4, cells: [""] }, { line: 5, cells: ["Jan", "10"] },
    ]);
  });
});
