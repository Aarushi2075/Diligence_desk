import { describe, expect, it } from "vitest";
import type { Evidence } from "../api/types";
import { runDetail } from "../test/fixtures";
import { groupEvidence } from "./evidence";

const [pdf, csv] = runDetail().evidence as [Evidence, Evidence];
const onPage = (eid: string, start: number, end: number, over: Partial<Evidence> = {}): Evidence => ({ ...pdf, eid, start, end, ...over });
const ids = (evidence: Evidence[]) => groupEvidence(evidence).map((g) => g.map((e) => e.eid));

describe("grouping the quotes behind a finding", () => {
  it("makes one group per document page and one per CSV file", () => {
    const rows = [3, 9].map((row) => ({ ...csv, eid: `row${row}`, row }));
    expect(ids([onPage("a", 0, 20), rows[0]!, onPage("b", 30, 50), onPage("other page", 0, 20, { page: 3 }), rows[1]!]))
      .toEqual([["a", "b"], ["row3", "row9"], ["other page"]]);
  });

  it("drops only quotes whose text another quote already shows", () => {
    expect(ids([onPage("part", 5, 10), onPage("whole", 0, 20), onPage("same again", 0, 20), onPage("overlaps", 15, 30)])).toEqual([["whole", "overlaps"]]);
  });

  it("keeps the same words when they come from another place", () => {
    expect(ids([onPage("first", 0, 20), onPage("repeated", 40, 60), onPage("next page", 0, 20, { page: 3 })])).toEqual([["first", "repeated"], ["next page"]]);
  });

  it("puts the document that makes the claim last", () => {
    expect(ids([onPage("claim", 0, 20, { doc_ref: "DOC01", role: "ASSERTION" }), onPage("proof", 0, 20)])).toEqual([["proof"], ["claim"]]);
  });
});
