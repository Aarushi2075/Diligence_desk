import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleX, Flag, WifiOff } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { Evidence, RunDetail } from "../api/types";
import { Layout } from "../components/Layout";
import { SourceDrawer } from "../components/SourceViewer";
import { Alert, ErrorText, Skeleton } from "../components/ui";
import { TERMINAL, nextInterval, useDocumentHidden } from "../hooks/usePolling";
import { stopReason } from "../lib/plain";
import { sortReviews, type Draft } from "../lib/rules";
import { loadPdf, sourceQuery } from "../lib/source";
import { formatTime } from "../lib/utils";
import { Audit } from "./run/Audit";
import { Issues } from "./run/Issues";
import { LiveRun } from "./run/LiveRun";
import { Results } from "./run/Results";

type Tab = "results" | "issues" | "decision";
const TABS: [Tab, string][] = [["results", "Results"], ["issues", "Issues"], ["decision", "Decision and report"]];

export function RunPage() {
  const { caseId = "", runId = "" } = useParams();
  const hidden = useDocumentHidden();
  const q = useQuery({
    queryKey: ["run", caseId, runId],
    queryFn: () => api.run(caseId, runId),
    refetchInterval: (query) => nextInterval(!TERMINAL.has(query.state.data?.run.status ?? "QUEUED"), hidden, query.state.fetchFailureCount),
    retry: (n, e) => !(e instanceof ApiError && e.status >= 400 && e.status < 500) && n < 1,
  });
  if (!q.data) {
    return (
      <Layout title="Results" caseId={caseId} run>
        <main id="main" tabIndex={-1} className="page">
          {q.isError ? (
            <Alert tone="red" title="This check could not load." action={<button type="button" className="btn" onClick={() => void q.refetch()}>Try again</button>}><ErrorText error={q.error} /></Alert>
          ) : <Skeleton label="Loading the results" />}
        </main>
      </Layout>
    );
  }
  return <RunView key={runId} caseId={caseId} d={q.data} updatedAt={q.dataUpdatedAt} lost={q.isRefetchError || q.failureCount > 0} />;
}

function RunView({ caseId, d, updatedAt, lost }: { caseId: string; d: RunDetail; updatedAt: number; lost: boolean }) {
  const { run } = d;
  const qc = useQueryClient();
  const live = !TERMINAL.has(run.status);
  const [sawLive, setSawLive] = useState(live);
  if (live && !sawLive) setSawLive(true);
  const [params, setParams] = useSearchParams();
  const asked = params.get("tab");
  const tab: Tab = live ? "results" : (TABS.find(([k]) => k === asked)?.[0] ?? "results");
  // Kept here, so changing tabs never closes what was open or loses a half-written answer.
  const [claim, setClaim] = useState<string | null>(null);
  const [issue, setIssue] = useState<string | null | undefined>(undefined);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [source, setSource] = useState<Evidence | null>(null);

  // The document titles make activity readable. They are already cached when the analyst came from the documents page.
  const docs = useQuery({ queryKey: ["documents", caseId], queryFn: () => api.documents(caseId), staleTime: 60_000 });
  const titles = useMemo(() => {
    const m = new Map<string, string>();
    docs.data?.documents.forEach((x) => x.doc_id && m.set(x.doc_id, x.filename));
    docs.data?.inventory.forEach((x) => m.set(x.doc_id, x.title));
    return m;
  }, [docs.data]);

  useEffect(() => {
    if (live) return;
    // Results are ready: refresh the lists that show this run, and fetch the PDF viewer before the first quote is opened.
    if (sawLive) {
      void qc.invalidateQueries({ queryKey: ["cases"] });
      void qc.invalidateQueries({ queryKey: ["runs", caseId] });
    }
    if (d.evidence.some((e) => e.kind === "pdf")) void loadPdf().catch(() => undefined);
  }, [live, sawLive, qc, caseId, d.evidence]);

  const warm = useCallback((e: Evidence) => void qc.prefetchQuery(sourceQuery(caseId, run.run_id, e)), [qc, caseId, run.run_id]);
  const sources = useMemo(() => ({ byId: new Map(d.evidence.map((e) => [e.eid, e])), open: setSource, warm }), [d.evidence, warm]);
  const show = (t: Tab) => {
    setParams(t === "results" ? {} : { tab: t });
    window.scrollTo?.(0, 0);
  };
  const toIssue = (findingId?: string) => {
    const r = findingId ? d.reviews.find((x) => x.finding_id === findingId) : sortReviews(d.reviews).find((x) => x.status === "OPEN");
    if (r) setIssue(r.review_id);
    show("issues");
  };
  const firstOpen = sortReviews(d.reviews).find((r) => r.status === "OPEN")?.review_id ?? null;
  const todo = d.reviews.filter((r) => r.status === "OPEN").length;
  const again = <Link className="btn" to={`/cases/${caseId}`}>Go to documents</Link>;
  return (
    <Layout title={d.case_name} caseId={caseId} run>
      {run.model_mode === "fake" && <Alert tone="blue" icon={Flag} strip title="This is a test run.">The real AI wasn't used, so don't rely on these results.</Alert>}
      <div className="runhead"><div className="inner">
        <h1>{d.case_name}</h1>
        <p className="sub">{live ? "Check in progress" : <>Checked {formatTime(run.started_at ?? run.created_at)}. Automated result: <span data-testid="gate">{run.gate ?? "not set"}</span></>}</p>
        <nav className="tabs" aria-label="Sections">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" aria-current={tab === k ? "page" : undefined} disabled={live && k !== "results"} onClick={() => show(k)}>
              {label}{k === "issues" && !live && todo > 0 && <span className="count"><span className="vh">, </span>{todo}<span className="vh"> to answer</span></span>}
            </button>
          ))}
        </nav>
      </div></div>
      {!live && lost && <Alert tone="amber" icon={WifiOff} strip title="Connection problem.">The latest changes may not be shown.</Alert>}
      {!live && run.status !== "COMPLETE" && (
        d.interrupted || run.status === "FAILED" ? (
          <Alert tone="red" icon={CircleX} strip title={d.interrupted ? "This check stopped and can't be continued." : "This check failed."} action={again}>
            Reason: {stopReason(run)}. Your documents are safe, so you can start a new check.
          </Alert>
        ) : (
          <Alert tone="amber" strip title="This check stopped early, so the results are only partial." action={again}>
            Reason: {stopReason(run)}. Anything not checked is shown as not checked.
          </Alert>
        )
      )}
      {live && <LiveRun d={d} titles={titles} updatedAt={updatedAt} lost={lost} />}
      {!live && tab === "results" && <Results d={d} titles={titles} sources={sources} open={claim} onOpen={setClaim} onIssue={toIssue} onDecision={() => show("decision")} justDone={sawLive} />}
      {tab === "issues" && (
        <Issues
          caseId={caseId} d={d} titles={titles} sources={sources} drafts={drafts}
          open={issue === undefined ? firstOpen : issue} onOpen={setIssue}
          onDraft={(id, draft) => {
            setIssue(id); // stay on this issue, even when saving the answer moves it to another group
            setDrafts((all) => Object.fromEntries([...Object.entries(all).filter(([k]) => k !== id), ...(draft ? [[id, draft] as const] : [])]));
          }}
        />
      )}
      {!live && tab === "decision" && <Audit caseId={caseId} d={d} titles={titles} />}
      {source && <SourceDrawer caseId={caseId} runId={run.run_id} evidence={source} onClose={() => setSource(null)} />}
    </Layout>
  );
}
