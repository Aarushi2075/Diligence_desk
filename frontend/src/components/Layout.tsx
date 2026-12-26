import { ChevronRight } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { localUser, signOut } from "../auth";
import { config } from "../config";
import { Ic } from "./ui";

/** Page frame: navy bar with the breadcrumb. */
export function Layout({
  children, title, caseId, run,
}: { children: ReactNode; title: string; caseId?: string; run?: boolean }) {
  useEffect(() => {
    document.title = `${title} | Diligence Desk`;
  }, [title]);
  return (
    <div className="dd">
      <div className="app">
        {/* Not a plain #main link: the app uses hash routes, so that would navigate away. */}
        <button type="button" className="skip" onClick={() => document.getElementById("main")?.focus()}>Skip to content</button>
        <header className="top">
          <span className="brand">Diligence Desk</span>
          <nav aria-label="Breadcrumb">
            <Link to="/" aria-current={caseId ? undefined : "page"}>Companies</Link>
            {caseId && (
              <>
                <Ic icon={ChevronRight} />
                <Link to={`/cases/${caseId}`} aria-current={run ? undefined : "page"}>Documents</Link>
              </>
            )}
            {run && (
              <>
                <Ic icon={ChevronRight} className="last" />
                <span className="last" aria-current="page">Results</span>
              </>
            )}
          </nav>
          {config.mode === "local" && <span className="tag">Local, {localUser()}</span>}
          <button type="button" className="out" onClick={signOut}>Sign out</button>
        </header>
        {children}
      </div>
    </div>
  );
}
