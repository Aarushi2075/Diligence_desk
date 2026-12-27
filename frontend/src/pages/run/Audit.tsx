import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Copy, Download, ExternalLink } from "lucide-react";
import { useState } from "react";
import { api } from "../../api/client";
import type { Run, RunDetail } from "../../api/types";
import { DispositionDialog } from "../../components/DispositionDialog";
import { Alert, ErrorText, Ic, Skeleton } from "../../components/ui";
import { eventActor, eventText } from "../../lib/plain";
import { DECISION } from "../../lib/wording";
import { formatTime } from "../../lib/utils";
import { KeyValues } from "./parts";

function save(data: BlobPart, type: string, deliver: (url: string) => void) {
  const url = URL.createObjectURL(new Blob([data], { type }));
  deliver(url);
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function Audit({ caseId, d, titles }: { caseId: string; d: RunDetail; titles: Map<string, string> }) {
  const qc = useQueryClient();
  const { run } = d;
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [history, setHistory] = useState(false);

  async function report(make: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setNote("");
    try {
      await make();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
      // Saving a report snapshot changes the run's version and adds an audit entry.
      void qc.invalidateQueries({ queryKey: ["run", caseId, run.run_id] });
      void qc.invalidateQueries({ queryKey: ["audit", caseId] });
    }
  }
  const html = () => report(async () => {
    const [record, { buildReport }] = await Promise.all([api.report(caseId, run.run_id), import("../../report/build")]);
    save(buildReport(d, record, titles), "text/html", (url) => window.open(url, "_blank", "noopener,noreferrer"));
  });
  const json = () => report(async () => {
    const data = await api.report(caseId, run.run_id);
    save(JSON.stringify(data, null, 2), "application/json", (url) => {
      const a = document.createElement("a");
      a.href = url;
      a.download = `diligence-report-${run.run_id}.json`;
      a.click();
    });
  });
  const now = DECISION[run.disposition];
  return (
    <main id="main" tabIndex={-1} className="page narrow">
      {note && <div style={{ marginBottom: 24 }}><Alert tone="green" icon={CircleCheck}>{note}</Alert></div>}
      <section className="panel" style={{ padding: "26px 28px" }}>
        <p className="sub">Your decision</p>
        <h2 style={{ fontSize: 26 }} data-testid="disposition">{now.label}</h2>
        <p style={{ margin: "6px 0 18px", maxWidth: "40em" }}>{now.about}</p>
        <button type="button" className="btn pri" onClick={() => { setNote(""); setOpen(true); }}>{run.disposition === "PENDING" ? "Make a decision" : "Change decision"}</button>
      </section>
      <section style={{ marginTop: 36 }}>
        <h2>Report</h2>
        <p style={{ margin: "6px 0 14px", maxWidth: "40em" }}>
          One page to read, share or print: the result, the claims, what to look into, the proof, and your answers. To keep a copy, print it and choose "Save as PDF".{run.status !== "COMPLETE" && " This check did not finish, so the report is partial and says so."}
        </p>
        <button type="button" className="btn" disabled={busy} onClick={() => void html()}><Ic icon={ExternalLink} />Open the report</button>
        {error != null && <div style={{ marginTop: 14 }}><Alert tone="red" title="The report could not be made."><ErrorText error={error} /></Alert></div>}
      </section>
      <details className="more" onToggle={(e) => setHistory(e.currentTarget.open)}>
        <summary>History: who did what, and when</summary>
        {!!run.disposition_history?.length && (
          <><h3 style={{ marginTop: 8 }}>Your decisions</h3>
          <ul className="hist">
            {[...run.disposition_history].reverse().map((h) => <li key={h.at}><span className="sub">{formatTime(h.at)}</span><span style={{ overflowWrap: "anywhere" }}><b>{DECISION[h.disposition].label}</b>{h.reason && <><br />{h.reason}</>}</span></li>)}
          </ul><h3 style={{ marginTop: 20 }}>Everything</h3></>
        )}
        {history && <History caseId={caseId} d={d} titles={titles} />}
      </details>
      <details className="more">
        <summary>Technical details</summary>
        <Provenance run={run} />
        <button type="button" className="btn" style={{ marginTop: 14 }} disabled={busy} onClick={() => void json()}><Ic icon={Download} />Download the raw data (JSON)</button>
      </details>
      {open && <DispositionDialog caseId={caseId} d={d} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); setNote(`Your decision is saved. The automated result is still ${run.gate ?? "not set"}.`); }} />}
    </main>
  );
}

function History({ caseId, d, titles }: { caseId: string; d: RunDetail; titles: Map<string, string> }) {
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors[cursors.length - 1];
  const q = useQuery({ queryKey: ["audit", caseId, cursor ?? null], queryFn: () => api.audit(caseId, cursor), placeholderData: keepPreviousData });
  const next = q.data?.next_cursor;
  if (q.isPending) return <Skeleton label="Loading the history" />;
  if (q.isError) return <Alert tone="red" title="The history could not load." action={<button type="button" className="btn" onClick={() => void q.refetch()}>Try again</button>}><ErrorText error={q.error} /></Alert>;
  return (
    <>
      <ul className="hist">
        {q.data.events.map((e) => {
          const t = eventText(e, d, titles);
          return <li key={e.id}><span className="sub">{formatTime(e.at)}</span><span><b>{t.name}</b> <span className="sub">by {eventActor(e, e.run_id === d.run.run_id ? d.run.policy_version : undefined)}</span>{t.detail && <><br />{t.detail}</>}</span></li>;
        })}
      </ul>
      <div className="row between wrap" style={{ marginTop: 10 }}>
        <span className="sub">Newest first. History can't be edited or removed.</span>
        {(cursors.length > 0 || next) && (
          <span className="row">
            <button type="button" className="btn" disabled={cursors.length === 0} onClick={() => setCursors(cursors.slice(0, -1))}>Newer</button>
            <button type="button" className="btn" disabled={!next || q.isPlaceholderData} onClick={() => next && setCursors([...cursors, next])}>Older</button>
          </span>
        )}
      </div>
    </>
  );
}

function Provenance({ run }: { run: Run }) {
  const [copied, setCopied] = useState("");
  const rows: [string, string | undefined | null][] = [
    ["Automated result", run.gate], ["Check ID", run.run_id], ["AI model", run.model_id], ["Region", run.region], ["Policy", run.policy_version], ["Policy hash", run.policy_hash],
    ["Prompt", run.prompt_version], ["Document reader", run.parser_version], ["Personal details masking", run.redactor_version], ["Documents hash", run.manifest_hash],
  ];
  const copy = (k: string, v: string) => void navigator.clipboard.writeText(v).then(() => setCopied(k), () => setCopied(""));
  return (
    <KeyValues rows={rows.map(([k, v]) => [k, (
      <span key={k} className="row"><span className="mono">{v || "unknown"}</span>
        {v && <button type="button" aria-label={copied === k ? `${k} copied` : `Copy ${k.toLowerCase()}`} style={{ padding: 6, flex: "none" }} onClick={() => copy(k, v)}><Ic icon={copied === k ? CircleCheck : Copy} className="c-muted" /></button>}
      </span>
    )])} />
  );
}
