import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./config", () => ({ config: { mode: "cloud", apiBase: "http://api.test", cognitoDomain: "https://login.test", cognitoClientId: "client-1" } }));
const { authHeaders, browser, completeSignIn, isSignedIn, openCognito, signInProblem, signOut } = await import("./auth");
const { SignIn } = await import("./App");
const { jsonResponse } = await import("./test/utils");

beforeEach(() => sessionStorage.clear());
afterEach(() => {
  signOut();
  vi.unstubAllGlobals();
});
describe("Cognito accounts", () => {
  /** Leaves through one of the buttons and returns the address the browser was sent to. */
  async function leave(page: Parameters<typeof openCognito>[0]): Promise<URL> {
    const go = vi.spyOn(browser, "go").mockImplementation(() => undefined);
    await openCognito(page);
    return new URL(go.mock.calls.at(-1)![0]);
  }
  const comeBack = (query: string) => window.history.replaceState(null, "", `/?${query}`);
  const cognito = (sessionStatus = 200, expires_in = 3600) => {
    const f = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) =>
      url === "https://login.test/oauth2/token" ? jsonResponse({ access_token: "cognito-token" })
      : jsonResponse({ access_token: "dd1.x.y", expires_in }, sessionStatus));
    vi.stubGlobal("fetch", f);
    return f;
  };
  afterEach(() => comeBack(""));

  it("offers sign in, sign up and forgot password", async () => {
    cognito();
    const go = vi.spyOn(browser, "go").mockImplementation(() => undefined);
    render(<SignIn />);
    expect(screen.queryByText(/team password/)).not.toBeInTheDocument();
    for (const [name, page] of [["Sign in", "/oauth2/authorize"], ["Create an account", "/signup"], ["Forgot your password?", "/forgotPassword"]] as const) {
      go.mockClear();
      fireEvent.click(screen.getByRole("button", { name }));
      await waitFor(() => expect(go).toHaveBeenCalled());
      const url = new URL(go.mock.calls[0]![0]);
      expect([url.origin, url.pathname]).toEqual(["https://login.test", page]);
      expect(url.searchParams.get("code_challenge_method")).toBe("S256");
    }
  });
  it("swaps the code for a session, keeps no Cognito token and clears the address bar", async () => {
    const f = cognito();
    const url = await leave("signIn");
    comeBack(`code=abc&state=${url.searchParams.get("state")}`);
    await completeSignIn();
    expect(isSignedIn()).toBe(true);
    expect(authHeaders()).toEqual({ authorization: "Bearer dd1.x.y" });
    expect(new Headers(f.mock.calls[1]![1]!.headers).get("authorization")).toBe("Bearer cognito-token");
    expect(JSON.stringify({ ...sessionStorage })).not.toContain("cognito-token");
    expect(window.location.search).toBe("");
    signOut();
    expect(isSignedIn()).toBe(false);
    expect(authHeaders()).toEqual({});
    expect(vi.mocked(browser.go).mock.calls.at(-1)![0]).toContain("https://login.test/logout?client_id=client-1");
  });
  it("treats an expired token as signed out", async () => {
    cognito(200, 1);
    const url = await leave("signIn");
    comeBack(`code=abc&state=${url.searchParams.get("state")}`);
    await completeSignIn();
    expect(signInProblem()).toBeNull();
    expect(isSignedIn()).toBe(false);
  });
  it("refuses a code that this tab did not ask for", async () => {
    const f = cognito();
    await leave("signIn");
    comeBack("code=abc&state=someone-elses");
    await completeSignIn();
    expect(f).not.toHaveBeenCalled();
    expect(isSignedIn()).toBe(false);
    expect(signInProblem()).toMatch(/didn't finish/);
  });
  it("says so when the session is refused or the user cancels", async () => {
    cognito(401);
    const url = await leave("signUp");
    comeBack(`code=abc&state=${url.searchParams.get("state")}`);
    await completeSignIn();
    expect(signInProblem()).toMatch(/didn't finish/);
    comeBack("error=access_denied");
    await completeSignIn();
    render(<SignIn />);
    expect(screen.getByText(/Sign-in didn't finish/)).toBeInTheDocument();
  });
});
