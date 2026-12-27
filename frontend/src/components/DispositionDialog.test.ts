import { describe, expect, it } from "vitest";
import { canClear } from "../lib/rules";
import { runDetail } from "../test/fixtures";

const open = runDetail().reviews;
const confirmed = open.map((r) => ({ ...r, status: "CONFIRMED" as const }));

describe("clear for next stage", () => {
  it("is blocked unless the gate is PASS", () => {
    expect(canClear(runDetail({ gate: "FLAG" }).run, confirmed)).toMatch(/the check passes \(the result is FLAG\)/);
    expect(canClear(runDetail({ gate: "FAIL" }).run, [])).toMatch(/the check passes \(the result is FAIL\)/);
    expect(canClear(runDetail({ gate: null }).run, [])).toMatch(/the check passes \(the result is not set\)/);
  });
  it("is blocked while any review is not confirmed, including decided ones", () => {
    expect(canClear(runDetail({ gate: "PASS" }).run, open)).toMatch(/1 of 1 left/);
    expect(canClear(runDetail({ gate: "PASS" }).run, open.map((r) => ({ ...r, status: "DISPUTED" as const })))).toMatch(/1 of 1 left/);
  });
  it("is allowed for a clean PASS", () => {
    expect(canClear(runDetail({ gate: "PASS" }).run, confirmed)).toBeNull();
  });
});
