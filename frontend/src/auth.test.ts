import { beforeEach, describe, expect, it } from "vitest";
import { authHeaders, isSignedIn, markExpired, setLocalUser, signOut } from "./auth";

describe("local synthetic identity", () => {
  beforeEach(() => localStorage.clear());
  it("asks for a name on first visit and sends it as the local header", () => {
    expect(isSignedIn()).toBe(false);
    setLocalUser("analyst 1!");
    expect(isSignedIn()).toBe(true);
    expect(authHeaders()).toEqual({ "x-dd-local-user": "analyst1" });
  });
  it("sign-out and expiry both require signing in again", () => {
    setLocalUser("a1");
    signOut();
    expect(isSignedIn()).toBe(false);
    setLocalUser("a1");
    markExpired();
    expect(isSignedIn()).toBe(false);
    setLocalUser("a1");
    expect(isSignedIn()).toBe(true);
  });
});
