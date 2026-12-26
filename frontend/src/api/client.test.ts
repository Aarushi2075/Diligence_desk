import { afterEach, describe, expect, it, vi } from "vitest";
import * as auth from "../auth";
import { jsonResponse } from "../test/utils";
import { api, ApiError } from "./client";

afterEach(() => vi.unstubAllGlobals());

describe("api client errors", () => {
  it("surfaces the error envelope message, code and request id", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: { code: "CONFLICT", message: "Run already active", request_id: "r" } }, 409)));
    const err = (await api.listCases().catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(409);
    expect(err.code).toBe("CONFLICT");
    expect(err.message).toBe("Run already active");
    expect(err.requestId).toBe("req-1");
  });
  it("marks the session expired on 401", async () => {
    const spy = vi.spyOn(auth, "markExpired");
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: { code: "UNAUTHENTICATED", message: "x", request_id: "r" } }, 401)));
    await expect(api.listCases()).rejects.toMatchObject({ status: 401 });
    expect(spy).toHaveBeenCalled();
  });
  it("reports network failures without leaking details", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(api.listCases()).rejects.toMatchObject({ status: 0, code: "NETWORK" });
  });
  it("sends the idempotency key when starting a run", async () => {
    const f = vi.fn(async () => jsonResponse({ run_id: "run_1" }, 202));
    vi.stubGlobal("fetch", f);
    await api.startRun("case_1", "abc123");
    const init = (f.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect((init.headers as Record<string, string>)["idempotency-key"]).toBe("abc123");
    expect(init.method).toBe("POST");
  });
});
