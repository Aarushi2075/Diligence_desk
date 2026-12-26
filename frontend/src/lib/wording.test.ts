import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { Finding, Review } from "../api/types";
import { runDetail } from "../test/fixtures";
import { answer, claimWords, issueWords, plainLimit, plainMoney, quoted, resultKind } from "./wording";

const base = runDetail();
const claim = (over: Partial<Finding>): Finding => ({ ...base.findings[0]!, ...over });
const review = (code: string): Review => ({ ...base.reviews[0]!, rule_ids: [code], title: `${code}: x`, finding_id: null });
const none = new Map<string, string>();

describe("money", () => {
  it("only shortens a figure when that is exact, and never shows a missing one as zero", () => {
    expect(plainMoney("1860000", "AUD")).toBe("A$1.86 million");
    expect(plainMoney("1857350", "AUD")).toBe("A$1,857,350");
    expect(plainMoney("-50000", "USD")).toBe("-US$50,000");
    expect(plainMoney(null, "AUD")).toBe("an unknown amount");
  });
});

describe("result", () => {
  it("treats only a finished check as an answer, but a FAIL always stands", () => {
    expect(resultKind("COMPLETE", "PASS")).toBe("PASS");
    expect(resultKind("INCOMPLETE", "PASS")).toBe("UNFINISHED");
    expect(resultKind("INCOMPLETE", "FAIL")).toBe("FAIL");
    expect(resultKind("FAILED", null)).toBe("UNFINISHED");
    expect(resultKind(null, null)).toBe("NONE");
  });
  it("names the serious problems on a FAIL", () => {
    const rules = ["INVALID_CAP_TOTAL", "MATERIAL_ARR_GAP", "MATERIAL_IP_ASSIGNMENT_GAP"];
    const d = runDetail({ gate: "FAIL", gate_detail: { gate: "FAIL", blocking_rules: rules, reasons: [], rules: [], policy_version: "1.1" } });
    expect(answer(d)).toMatchObject({ kind: "FAIL", title: "Serious problems found" });
    expect(answer(d).text).toMatch(/^The ownership table doesn't add up to 100%, and .+\. There is 1 more serious problem\. Out of 1 claim/);
  });
});

describe("claims", () => {
  const run = { ...base.run, claims: [{ claim_id: "C1", text: "", category: "revenue", metric: "arr", value: "2400000", currency: "AUD", parent_id: null }] };
  const calc = (operation: string, result: string) => ({ operation, inputs: [], formula: "", result, currency: "AUD" });
  it("compares revenue with the claim and says which one is higher", () => {
    const f = claim({ verdict: "CONTRADICTED", observed: { amount: "1860000", currency: "AUD", as_of: "2026-10" }, calculations: [calc("annualise", "1860000"), calc("gap_pct", "22.50")] });
    const w = claimWords(f, run);
    expect(w.short).toBe("Their documents show A$1.86 million a year.");
    expect(w.why).toContain("The claim is higher than that, by 22.5% of the claimed figure.");
    expect(w.bars?.share).toBeCloseTo(0.775);
  });
  it("draws no comparison when the currencies differ", () => {
    expect(claimWords(claim({ verdict: "CONTRADICTED", observed: { amount: "1", currency: "USD" }, calculations: [] }), run).bars).toBeNull();
  });
  it("says what is missing when nothing was found", () => {
    expect(claimWords(claim({ observed: null, title: "No recurring revenue evidence found" }), run).short).toBe("No document shows the company's monthly revenue.");
  });
});

describe("issues", () => {
  it("has plain wording for every rule in the policy", () => {
    const yaml = readFileSync("../config/policy.yaml", "utf8");
    const codes = [...yaml.slice(yaml.indexOf("\nrules:")).matchAll(/^ {2}([A-Z_]+):/gm)].map((m) => m[1]!);
    expect(codes.length).toBeGreaterThan(25);
    for (const code of codes) {
      const w = issueWords(review(code), undefined, base, none);
      expect(w.title, code).not.toMatch(/_|DOC\d/);
      expect(w.ask, code).toBeTruthy();
    }
  });
  it("names an issue after what was found, not after missing proof", () => {
    const f = claim({ rule_ids: ["UNVERIFIED_CLAIM", "SHARE_COUNT_MISMATCH"] });
    expect(issueWords(base.reviews[0]!, f, base, none).title).toBe("The share numbers don't match");
  });
  it("lists every document that is shorter than promised, in new and older checks", () => {
    const short = (title: string) => issueWords(review("INCOMPLETE_DOCUMENT"), claim({ kind: "GAP", title, rule_ids: ["INCOMPLETE_DOCUMENT"] }), base, none).short;
    expect(short("Fewer pages supplied than the inventory lists: DOC09 (1 of 3), DOC11 (2 of 4)")).toBe(
      "Document 09 has 1 page but the company's list says 3. Document 11 has 2 pages but the company's list says 4.",
    );
    expect(short("DOC09 has 1 page(s) but the inventory lists 3")).toBe("Document 09 has 1 page but the company's list says 3.");
  });
  it("names the missing document", () => {
    const f = claim({ kind: "GAP", rule_ids: ["MISSING_REQUIRED_DOCUMENT"], title: "Document 06 listed in the inventory but not supplied" });
    expect(issueWords(base.reviews[0]!, f, base, new Map([["06", "Customer contracts"]])).title).toBe("Missing document: Customer contracts");
  });
  it("keeps a limitation it has no wording for", () => {
    expect(plainLimit("DOC03 is marked draft, unsigned or unaudited, so it is weaker proof.")).toBe("Document 03 is marked draft, unsigned or unaudited, so it is weaker proof.");
    expect(plainLimit("Something new.")).toBe("Something new.");
  });
});

describe("quote marks", () => {
  it("never doubles the marks a document already has, and leaves inner ones alone", () => {
    expect(quoted('"We have three contracts."')).toBe("“We have three contracts.”");
    expect(quoted("Plain text")).toBe("“Plain text”");
    expect(quoted('(cid:127) "Plain text"')).toBe("“Plain text”");
    expect(quoted('The "Company" and the "Customer"')).toBe('“The "Company" and the "Customer"”');
  });
});
