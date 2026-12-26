import { describe, expect, it } from "vitest";
import { BASE_INTERVAL, MAX_INTERVAL, nextInterval } from "./usePolling";

describe("polling interval", () => {
  it("polls every 3 s while a run is active and visible", () => {
    expect(nextInterval(true, false, 0)).toBe(BASE_INTERVAL);
  });
  it("stops when the run is terminal", () => {
    expect(nextInterval(false, false, 0)).toBe(false);
  });
  it("stops while the tab is hidden", () => {
    expect(nextInterval(true, true, 0)).toBe(false);
  });
  it("backs off after failures and caps at 15 s", () => {
    expect(nextInterval(true, false, 1)).toBe(6000);
    expect(nextInterval(true, false, 2)).toBe(12000);
    expect(nextInterval(true, false, 6)).toBe(MAX_INTERVAL);
  });
});
