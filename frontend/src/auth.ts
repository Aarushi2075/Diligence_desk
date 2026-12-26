/**
 * Session state. Every way of signing in ends with a session token from the API, kept in sessionStorage for this tab.
 * - Cognito: people create an account, sign in and reset their password on Cognito's own pages (OAuth code with PKCE).
 *   The Cognito token is exchanged for a session at once and is not stored.
 * - local: synthetic loopback identity (header) for development only; the API refuses it outside DD_ENV=local.
 */
import { config } from "./config";

const TOKEN_KEY = "dd.session";
const PENDING_KEY = "dd.signin";
const LOCAL_USER_KEY = "dd.localUser";
const SCOPE = "openid diligence-api/access";
const COGNITO_PAGES = { signIn: "/oauth2/authorize", signUp: "/signup", forgotPassword: "/forgotPassword" };

interface Session {
  accessToken: string;
  expiresAt: number;
}

/** Leaving the app, kept apart so that tests can watch it. */
export const browser = { go: (url: string) => window.location.assign(url) };

type Listener = () => void;
const listeners = new Set<Listener>();
let expired = false;
let problem: string | null = null;

export function onSessionChange(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
function notify() {
  listeners.forEach((l) => l());
}

export function isSessionExpired(): boolean {
  return expired;
}

/** Why coming back from Cognito did not end in a session, if it didn't. */
export function signInProblem(): string | null {
  return problem;
}

export function markExpired(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  expired = true;
  notify();
}

export function localUser(): string {
  return localStorage.getItem(LOCAL_USER_KEY) || "analyst";
}

export function setLocalUser(name: string): void {
  localStorage.setItem(LOCAL_USER_KEY, name.replace(/[^A-Za-z0-9-]/g, "").slice(0, 32) || "analyst");
  expired = false;
  notify();
}

function getSession(): Session | null {
  const raw = sessionStorage.getItem(TOKEN_KEY);
  if (!raw) return null;
  try {
    const s = JSON.parse(raw) as Session;
    return s.expiresAt > Date.now() + 10_000 ? s : null;
  } catch {
    return null;
  }
}

export function isSignedIn(): boolean {
  if (config.mode === "local") return !expired && localStorage.getItem(LOCAL_USER_KEY) !== null;
  return !expired && getSession() !== null;
}

export function authHeaders(): Record<string, string> {
  if (config.mode === "local") return { "x-dd-local-user": localUser() };
  const s = getSession();
  return s ? { authorization: `Bearer ${s.accessToken}` } : {};
}

async function startSession(response: Response): Promise<void> {
  const body = (await response.json()) as { access_token: string; expires_in: number };
  const session: Session = { accessToken: body.access_token, expiresAt: Date.now() + body.expires_in * 1000 };
  sessionStorage.setItem(TOKEN_KEY, JSON.stringify(session));
  expired = false;
  notify();
}

// ---- Cognito -------------------------------------------------------------------------------------
function base64url(bytes: Uint8Array): string {
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
const random = (length: number) => base64url(crypto.getRandomValues(new Uint8Array(length)));
const appUrl = () => `${window.location.origin}/`;

/** Open one of Cognito's pages. It sends the user back here with a one-time code. */
export async function openCognito(page: keyof typeof COGNITO_PAGES): Promise<void> {
  const verifier = random(32);
  const state = random(16);
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  sessionStorage.setItem(PENDING_KEY, JSON.stringify({ verifier, state, back: window.location.hash }));
  const query = new URLSearchParams({
    response_type: "code", client_id: config.cognitoClientId, redirect_uri: appUrl(), scope: SCOPE, state,
    code_challenge: base64url(new Uint8Array(digest)), code_challenge_method: "S256",
  });
  browser.go(`${config.cognitoDomain}${COGNITO_PAGES[page]}?${query}`);
}

export function isReturning(): boolean {
  const query = new URLSearchParams(window.location.search);
  return config.mode === "cloud" && (query.has("code") || query.has("error"));
}

async function redeem(code: string, verifier: string): Promise<Response> {
  const form = { grant_type: "authorization_code", client_id: config.cognitoClientId, code, redirect_uri: appUrl(), code_verifier: verifier };
  const granted = await fetch(`${config.cognitoDomain}/oauth2/token`, { method: "POST", body: new URLSearchParams(form) });
  if (!granted.ok) throw new Error("code refused");
  const { access_token } = (await granted.json()) as { access_token: string };
  const session = await fetch(`${config.apiBase}/session/cognito`, { method: "POST", headers: { authorization: `Bearer ${access_token}` } });
  if (!session.ok) throw new Error("token refused");
  return session;
}

/** Finish signing in after Cognito sent the user back. Never throws: a failure is kept for the sign-in screen. */
export async function completeSignIn(): Promise<void> {
  if (!isReturning()) return;
  const query = new URLSearchParams(window.location.search);
  const pending = JSON.parse(sessionStorage.getItem(PENDING_KEY) ?? "{}") as { verifier?: string; state?: string; back?: string };
  sessionStorage.removeItem(PENDING_KEY);
  window.history.replaceState(null, "", `${window.location.pathname}${pending.back ?? ""}`); // the code must not stay in the address bar
  const code = query.get("code");
  try {
    if (!code || !pending.verifier || query.get("state") !== pending.state) throw new Error("not started in this tab");
    await startSession(await redeem(code, pending.verifier));
    problem = null;
  } catch {
    problem = "Sign-in didn't finish. Please try again.";
  }
}

/** Wake the API while the user is still typing, so the first screen doesn't wait for a cold start. */
export function warmUp(): void {
  void fetch(`${config.apiBase}/health`).catch(() => undefined);
}

export function signOut(): void {
  const session = getSession();
  sessionStorage.removeItem(TOKEN_KEY);
  if (config.mode === "local") localStorage.removeItem(LOCAL_USER_KEY);
  expired = false;
  problem = null;
  notify();
  // Cognito remembers the browser for a while; without this, the next person would be signed in as this one.
  if (session) browser.go(`${config.cognitoDomain}/logout?${new URLSearchParams({ client_id: config.cognitoClientId, logout_uri: appUrl() })}`);
}
