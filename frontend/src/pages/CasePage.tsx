import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, CircleCheck, CircleX, Copy, FileX, LoaderCircle, TriangleAlert, Upload, type LucideIcon } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, uploadToSignedForm } from "../api/client";
import type { DocStatus, DocumentOut, DocumentsOut, Run } from "../api/types";
import { Layout } from "../components/Layout";
import { ResultText } from "../components/StatusBadge";
import { Alert, ErrorText, Ic, Skeleton } from "../components/ui";
import { TERMINAL, useDocumentHidden } from "../hooks/usePolling";
import { fileProblem, readiness } from "../lib/rules";
import { formatCount, formatTime, newIdempotencyKey } from "../lib/utils";
import { resultKind } from "../lib/wording";

const LIMITS = "PDF and CSV files, up to 10 MB each. At most 20 files and 50 MB in total.";
const typeOf = (f: File) => (f.name.toLowerCase().endsWith(".csv") ? "text/csv" : "application/pdf");

interface Progress { name: string; pct: number; state: "uploading" | "done" | "error"; message?: string }

const DOC: Record<DocStatus, [string, LucideIcon, string]> = {
  UPLOADED: ["c-blue", LoaderCircle, "Reading"], PARSED: ["c-green", CircleCheck, "Ready"],
  FAILED: ["c-red", CircleX, "Can't be read"], DUPLICATE: ["c-muted", Copy, "Copy of another file"], MISSING: ["c-amber", FileX, "Missing"],
};
function DocState({ status }: { status: DocStatus }) {
  const [tone, icon, text] = DOC[status];
  return <span className={`st ${tone}`}><Ic icon={icon} spin={status === "UPLOADED"} />{text}</span>;
}

const size = (d: DocumentOut) =>
  d.page_count ? `${formatCount(d.page_count)} ${d.page_count === 1 ? "page" : "pages"}` : d.row_count ? `${formatCount(d.row_count)} ${d.row_count === 1 ? "row" : "rows"}` : "size unknown";

const WARNING: Record<string, string> = { UNREADABLE_PAGE: "has no readable text" };
/** Things the analyst should know about a supplied file. `listed` is the page count in the company's own list. */
function notes(d: DocumentOut, listed: number | null | undefined): string[] {
  return [
    d.error_message,
    d.duplicate_of && `Same content as ${d.duplicate_of}`,
    d.conflict && "Another file uses the same document number",
    d.page_count && listed && d.page_count < listed && `The company's list says ${listed} pages, but this file has ${d.page_count}`,
    ...(d.warnings ?? []).map((w) => (w.page ? `Page ${w.page} ${WARNING[w.code] ?? "may not have been read correctly"}` : (w.detail ?? "Part of this file may not have been read correctly"))),
  ].filter((x): x is string => !!x);
}

const listedPages = (docs: DocumentsOut) => new Map(docs.inventory.map((i) => [i.doc_id, i.expected_pages]));

/** Supplied files and missing ones in one list, in document order, so a gap sits where the document should be. */
function DocumentTable({ docs }: { docs: DocumentsOut }) {
  const pages = listedPages(docs);
  const rows = [
    ...docs.documents.map((d) => ({ key: d.doc_key, id: d.doc_id, name: d.filename, status: d.status, size: size(d), note: notes(d, pages.get(d.doc_id ?? "")).join(". ") })),
    ...docs.completeness.missing.map((m) => ({ key: `missing-${m.doc_id}`, id: m.doc_id, name: m.title, status: "MISSING" as const, size: "not supplied", note: "On the company's list, but not sent" })),
  ].sort((a, b) => (a.id ?? "~").localeCompare(b.id ?? "~", "en", { numeric: true }) || a.name.localeCompare(b.name));
  return (
    <table className="t">
      <thead><tr><th scope="col" style={{ width: "40%" }}>File</th><th scope="col" style={{ width: "20%" }}>Status</th><th scope="col" style={{ width: "40%" }}>Notes</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <th scope="row">{r.name}<br /><span className="sub">{r.id ? `Document ${r.id}` : "No document number"}, {r.size}</span></th>
            <td data-l="Status"><DocState status={r.status} /></td>
            <td data-l="Notes"><span className={r.status === "FAILED" ? "c-red" : "sub"}>{r.note || "None"}</span></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** What is wrong with the set as a whole. Missing documents always stay in view; the rest points to the list below. */
function Gaps({ docs, attention }: { docs: DocumentsOut; attention: boolean }) {
  const c = docs.completeness;
  const one = c.missing.length === 1;
  const names = c.missing.map((m) => m.title).join(", ");
  return (
    <>
      {c.missing.length > 0 && (
        <div style={{ marginTop: 16 }}><Alert tone="amber" icon={FileX} title={one ? `One document is missing: ${names}.` : `${c.missing.length} documents are missing: ${names}.`}>
          The company listed {one ? "it" : "them"} but didn't send {one ? "it" : "them"}. You can go ahead, but claims that depend on {one ? "it" : "them"} can't be checked.
        </Alert></div>
      )}
      {c.inventory_status !== "OK" && c.parsing === 0 && (
        <div style={{ marginTop: 12 }}><Alert tone="amber" title="We can't tell whether any documents are missing.">There is no readable list of documents from the company to compare with.</Alert></div>
      )}
      {(attention || c.conflicts.length > 0) && (
        <div style={{ marginTop: 12 }}><Alert tone="amber" title="Some files need your attention.">
          See the notes in the list below.{c.conflicts.length > 0 && ` More than one file is numbered ${c.conflicts.join(", ")}.`}
        </Alert></div>
      )}
    </>
  );
}

function PastChecks({ caseId, runs }: { caseId: string; runs: Run[] }) {
  return (
    <section style={{ marginTop: 36 }}>
      <h2 style={{ marginBottom: 8 }}>Past checks</h2>
      <ul className="stack" style={{ gap: 8 }}>
        {runs.map((r) => (
          <li key={r.run_id}><Link className="past" to={`/cases/${caseId}/runs/${r.run_id}`}><span>{formatTime(r.created_at)}</span><ResultText kind={resultKind(r.status, r.gate)} /><Ic icon={ChevronRight} /></Link></li>
        ))}
      </ul>
    </section>
  );
}

export function CasePage() {
  const { caseId = "" } = useParams();
  const qc = useQueryClient();
  const nav = useNavigate();
  const hidden = useDocumentHidden();
  const fileInput = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<Progress[]>([]);
  const [uploadError, setUploadError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const idemKey = useRef(newIdempotencyKey());

  const docs = useQuery({
    queryKey: ["documents", caseId],
    queryFn: () => api.documents(caseId),
    refetchInterval: (q) => (!hidden && (q.state.data?.completeness.parsing ?? 0) > 0 ? 2_000 : false),
  });
  const runs = useQuery({
    queryKey: ["runs", caseId],
    queryFn: () => api.listRuns(caseId),
    refetchInterval: (q) => (!hidden && q.state.data?.some((r) => !TERMINAL.has(r.status)) ? 5_000 : false),
  });
  const start = useMutation({
    mutationFn: () => api.startRun(caseId, idemKey.current),
    onSuccess: (run) => {
      idemKey.current = newIdempotencyKey();
      void qc.invalidateQueries({ queryKey: ["runs", caseId] });
      void qc.invalidateQueries({ queryKey: ["cases"] });
      nav(`/cases/${caseId}/runs/${run.run_id}`);
    },
  });

  async function onFiles(list: FileList | null) {
    if (!list || list.length === 0 || busy) return;
    const all = Array.from(list);
    const good = all.map((f, i) => ({ f, i })).filter(({ f }) => !fileProblem(f));
    const patch = (i: number, next: Partial<Progress>) => setProgress((p) => p.map((x, j) => (j === i ? { ...x, ...next } : x)));
    setUploadError(null);
    setProgress(all.map((f) => {
      const message = fileProblem(f);
      return message ? { name: f.name, pct: 0, state: "error", message } : { name: f.name, pct: 0, state: "uploading" };
    }));
    if (good.length === 0) return;
    setBusy(true);
    try {
      const tickets = await api.requestUploads(caseId, good.map(({ f }) => ({ filename: f.name, content_type: typeOf(f), size: f.size })));
      const ok: string[] = [];
      await Promise.all(
        tickets.map(async (t, n) => {
          const { f, i } = good[n]!;
          try {
            await uploadToSignedForm(t, f, (pct) => patch(i, { pct }));
            ok.push(t.upload_id);
            patch(i, { pct: 100, state: "done" });
          } catch (e) {
            patch(i, { state: "error", message: (e as Error).message });
          }
        }),
      );
      if (ok.length) await api.completeUploads(caseId, ok);
    } catch (e) {
      setUploadError(e);
      setProgress((p) => p.map((x) => (x.state === "uploading" ? { ...x, state: "error", message: "Not uploaded" } : x)));
    } finally {
      await qc.invalidateQueries({ queryKey: ["documents", caseId] });
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  const drag = {
    onDragOver: (e: DragEvent) => { e.preventDefault(); setOver(true); },
    onDragLeave: (e: DragEvent) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false); },
    onDrop: (e: DragEvent) => { e.preventDefault(); setOver(false); void onFiles(e.dataTransfer.files); },
  };
  const ready = readiness(docs.data);
  const sending = progress.filter((p) => p.state === "uploading").length;
  const why = busy ? (sending ? `${sending} ${sending === 1 ? "file is" : "files are"} still uploading.` : "Finishing the upload.")
    : !ready.ready ? ready.reasons.join(" ") : "You can start the check now. It can take a few minutes.";
  const files = (docs.data?.documents ?? []).filter((x) => x.status !== "DUPLICATE");
  const has = (docs.data?.documents.length ?? 0) > 0;
  const total = files.length + (docs.data?.completeness.missing.length ?? 0);
  const pages = docs.data ? listedPages(docs.data) : new Map<string, number | null | undefined>();
  const attention = (docs.data?.documents ?? []).some((x) => notes(x, pages.get(x.doc_id ?? "")).length > 0);
  const upload = (primary: boolean) => (
    <button type="button" className={`btn ${primary ? "pri" : ""}`} onClick={() => fileInput.current?.click()} disabled={busy}><Ic icon={Upload} />{primary ? "Choose files" : "Add files"}</button>
  );
  return (
    <Layout title={docs.data?.case_name ?? "Documents"} caseId={caseId}>
      <main id="main" tabIndex={-1} className={`page narrow ${over ? "drop" : ""}`} {...drag}>
        <h1 style={{ fontSize: 26 }}>{docs.data?.case_name ?? "Documents"}</h1>
        <input ref={fileInput} type="file" multiple accept=".pdf,.csv,application/pdf,text/csv" hidden id="file-input" onChange={(e) => void onFiles(e.target.files)} />
        {has && (
          <section className="ready">
            <div><h2>{files.filter((x) => x.status === "PARSED").length} of {total} documents are ready</h2><p id="why">{why}</p></div>
            <div className="row wrap">
              {upload(false)}
              <button type="button" className="btn pri" disabled={!ready.ready || busy || start.isPending} aria-describedby="why" onClick={() => start.mutate()}>{start.isPending ? "Starting" : "Check this company"}</button>
            </div>
          </section>
        )}
        {start.error && <div style={{ marginTop: 16 }}><Alert tone="red" title="The check didn't start."><ErrorText error={start.error} /></Alert></div>}
        {docs.isPending && <div style={{ marginTop: 32 }}><Skeleton label="Loading the documents" /></div>}
        {docs.isError && (
          <div style={{ marginTop: 32 }}>
            <Alert tone="red" title="The documents could not load." action={<button type="button" className="btn" onClick={() => void docs.refetch()}>Try again</button>}><ErrorText error={docs.error} /></Alert>
          </div>
        )}
        {docs.data && has && <Gaps docs={docs.data} attention={attention} />}

        {uploadError != null && <div style={{ marginTop: 28 }}><Alert tone="red" title="The upload failed."><ErrorText error={uploadError} /></Alert></div>}
        {progress.length > 0 && (
          <section style={{ marginTop: 28 }}>
            <h2 style={{ marginBottom: 8 }}>{busy ? "Uploading" : "Last upload"}</h2>
            <ul className="panel" style={{ padding: "4px 18px" }} aria-label="Upload progress">
              {progress.map((p, i) => (
                <li key={i} className="row wrap" style={{ padding: "11px 0", gap: 14, fontSize: 14 }}>
                  <span style={{ flex: "1 1 180px" }}>{p.name}</span>
                  {p.state === "uploading" && <progress value={p.pct} max={100} aria-label={p.name} style={{ width: 180, accentColor: "#12305a" }} />}
                  <span className={`st ${p.state === "done" ? "c-green" : p.state === "error" ? "c-red" : "c-blue"}`} style={{ whiteSpace: "normal" }}>
                    <Ic icon={p.state === "done" ? CircleCheck : p.state === "error" ? CircleX : Upload} />
                    {p.state === "done" ? "Uploaded" : p.state === "error" ? p.message : `${p.pct}%`}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {docs.data && !has && (
          <div className="center" style={{ border: "1.5px dashed #76859a", borderRadius: 6, background: "#fff", marginTop: 24 }}>
            <h2>Upload the company's documents</h2><p>Drop files here, or choose them from your computer.<br />{LIMITS}</p>{upload(true)}
          </div>
        )}
        {runs.isError && <div style={{ marginTop: 28 }}><Alert tone="amber" icon={TriangleAlert} title="Past checks could not load."><ErrorText error={runs.error} /></Alert></div>}
        {!!runs.data?.length && <PastChecks caseId={caseId} runs={runs.data} />}
        {docs.data && has && (
          <details className="more" key={String(attention)} open={attention || undefined}>
            <summary>See all {docs.data.documents.length + docs.data.completeness.missing.length} documents</summary>
            <DocumentTable docs={docs.data} />
            <p className="sub" style={{ marginTop: 8 }}>{LIMITS} You can also drop files on this page.{docs.data.completeness.unlisted.length > 0 && ` Sent but not on the company's list: ${docs.data.completeness.unlisted.join(", ")}.`}</p>
          </details>
        )}
      </main>
    </Layout>
  );
}
