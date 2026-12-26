import { Clock } from "lucide-react";
import { useEffect, useState, useSyncExternalStore, type FormEvent } from "react";
import { HashRouter, Link, Route, Routes } from "react-router-dom";
import { isSessionExpired, isSignedIn, localUser, onSessionChange, openCognito, setLocalUser, signInProblem, warmUp } from "./auth";
import { Layout } from "./components/Layout";
import { Alert } from "./components/ui";
import { config } from "./config";
import { CasePage } from "./pages/CasePage";
import { CasesPage } from "./pages/CasesPage";
import { RunPage } from "./pages/RunPage";

function useSignedIn(): boolean {
  return useSyncExternalStore(onSessionChange, isSignedIn, isSignedIn);
}

/** Local development only: a made-up name. */
function LocalName() {
  const [name, setName] = useState(localUser);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setLocalUser(name);
  };
  return (
    <form className="stack" style={{ gap: 16 }} onSubmit={submit} noValidate>
      <div>
        <label className="lab" htmlFor="username">Local analyst name</label>
        <input id="username" className="in" autoComplete="username" autoCapitalize="none" spellCheck={false} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <button type="submit" className="btn big">Continue</button>
    </form>
  );
}

export function SignIn() {
  const local = config.mode === "local";
  const error = signInProblem();
  useEffect(() => {
    document.title = "Sign in | Diligence Desk";
    warmUp();
  }, []);
  return (
    <div className="dd">
      <main className="signin">
        <div className="signin-box">
          <h1>Diligence Desk</h1>
          <p className="lead">Check a startup's claims against its own documents.</p>
          <div className="stack" style={{ gap: 16 }}>
            {isSessionExpired() && !error && <div className="note"><Alert tone="blue" icon={Clock}>You were signed out. Sign in again to continue.</Alert></div>}
            {error && <div className="note"><Alert tone="red">{error}</Alert></div>}
            {local ? <LocalName /> : (
              <>
                <button type="button" className="btn big" onClick={() => void openCognito("signIn")}>Sign in</button>
                <button type="button" className="btn big plain" onClick={() => void openCognito("signUp")}>Create an account</button>
                <button type="button" className="link" onClick={() => void openCognito("forgotPassword")}>Forgot your password?</button>
              </>
            )}
          </div>
          {local && <p style={{ marginTop: 12, fontSize: 13, color: "#c3cede" }}>Local development only. This name is a made-up identity.</p>}
        </div>
      </main>
    </div>
  );
}

function NotFound() {
  return (
    <Layout title="Page not found">
      <main id="main" tabIndex={-1} className="center"><h2>Page not found</h2><Link className="link" to="/">Go to companies</Link></main>
    </Layout>
  );
}

export function App() {
  if (!useSignedIn()) return <SignIn />;
  return (
    <HashRouter>
      <Routes>
        <Route path="/" element={<CasesPage />} />
        <Route path="/cases/:caseId" element={<CasePage />} />
        <Route path="/cases/:caseId/runs/:runId" element={<RunPage />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </HashRouter>
  );
}
