/**
 * The report people read, share and print: one page in the same plain words as the results on screen. It is a finished
 * document, so everything is visible at once. The full technical record is the JSON file.
 */
import type { DocStatus, Evidence, Finding, ReportRecord, Review, RunDetail, Verdict } from "../api/types";
import { groupEvidence } from "../lib/evidence";
import { evidenceDoc, stopReason } from "../lib/plain";
import { sortReviews } from "../lib/rules";
import { formatTime } from "../lib/utils";
import { DECISION, REVIEW_TEXT, VERDICT_TEXT, answer, claimWords, issueWords, plainLimit, quoted } from "../lib/wording";

const TONE: Record<Verdict, string> = { SUPPORTED: "good", CONTRADICTED: "bad", PARTIALLY_SUPPORTED: "unsure", CONFLICTING: "unsure", UNVERIFIED: "unsure" };
const MEANING: Record<Verdict, string> = {
  SUPPORTED: "The documents show the same thing as the claim.",
  CONTRADICTED: "The documents show something different.",
  PARTIALLY_SUPPORTED: "Some of the claim is shown in the documents, but not all of it.",
  CONFLICTING: "Two or more documents say different things.",
  UNVERIFIED: "There isn't enough proof either way. This doesn't mean the claim is false.",
};
/** The report may be read by someone else, so it doesn't say "you". */
const ANSWERS: Record<Review["status"], string> = { ...REVIEW_TEXT, CONFIRMED: "Agreed", DISPUTED: "Disagreed" };
const QUOTES_SHOWN = 3;

const Result = ({ verdict }: { verdict: Verdict | null }) => {
  const v = verdict ?? "UNVERIFIED";
  return <span className={TONE[v]}>{VERDICT_TEXT[v]}</span>;
};

export function Report({ d, record, titles, css }: { d: RunDetail; record: ReportRecord; titles: Map<string, string>; css: string }) {
  const { run } = d;
  const top = answer(d);
  const claims = d.findings.filter((f) => f.kind === "CLAIM");
  const evidence = new Map(d.evidence.map((e) => [e.eid, e]));
  const proof = (f: Finding | undefined) => groupEvidence((f?.evidence ?? []).flatMap((id) => evidence.get(id) ?? []));
  return (
    <html lang="en">
      <head>
        <meta charSet="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <title>{`Report: ${d.case_name}`}</title>
        <style>{css}</style>
      </head>
      <body>
        {record.mock && <p className="test"><b>This is a test run.</b> The real AI wasn't used, so don't rely on these results.</p>}
        <p className="muted">Due diligence report</p>
        <h1>{d.case_name}</h1>
        <p className="muted">Checked {formatTime(run.started_at ?? run.created_at)}. Report made {formatTime(record.generated_at)}.</p>
        <section className={`answer ${top.kind}`}>
          <h2>{top.title}</h2>
          <p>{top.text}</p>
          {run.status !== "COMPLETE" && <p>This report is partial. Reason: {stopReason(run)}.</p>}
        </section>
        <Decision d={d} />

        <h2>The claims at a glance</h2>
        {claims.length === 0 ? <p>No claims were found to check.</p> : (
          <table>
            <thead><tr><th>What the company says</th><th>What its documents show</th><th>Result</th></tr></thead>
            <tbody>{claims.map((f) => <tr key={f.finding_id}><td>{said(f)}</td><td>{claimWords(f, run).short}</td><td><Result verdict={f.verdict} /></td></tr>)}</tbody>
          </table>
        )}

        <Issues d={d} titles={titles} proof={proof} />

        {claims.length > 0 && <h2>The proof behind each claim</h2>}
        {claims.map((f) => <Proof key={f.finding_id} f={f} d={d} pages={proof(f)} />)}

        <Documents record={record} />

        <h2>How to read this report</h2>
        <ul>{(Object.keys(MEANING) as Verdict[]).map((v) => <li key={v}><b>{VERDICT_TEXT[v]}:</b> {MEANING[v]}</li>)}</ul>
        <p style={{ marginTop: 12 }}>The AI finds passages in the documents. The sums and the overall result come from fixed rules, not from the AI. An issue is something to check, not proof that anyone did something wrong.</p>
        <footer className="muted">
          <p>This report helps a person decide. It is not legal, financial or investment advice.</p>
          <p>Check {run.run_id}. Automated result {run.gate ?? "not set"}, policy {run.policy_version ?? "unknown"}, AI model {run.model_id}. The full technical record can be downloaded from Diligence Desk.</p>
        </footer>
      </body>
    </html>
  );
}

const said = (f: Finding) => (f.statement ? quoted(f.statement) : f.title);

function Decision({ d }: { d: RunDetail }) {
  const last = d.run.disposition_history?.at(-1);
  return (
    <>
      <h2>Decision</h2>
      <p><b>{DECISION[d.run.disposition].label}</b>{last && <span className="muted"> {formatTime(last.at)}</span>}</p>
      {last?.reason && <p>{last.reason}</p>}
    </>
  );
}

function Issues({ d, titles, proof }: { d: RunDetail; titles: Map<string, string>; proof: (f: Finding | undefined) => Evidence[][] }) {
  const findings = new Map(d.findings.map((f) => [f.finding_id, f]));
  const reviews = sortReviews(d.reviews);
  const open = reviews.filter((r) => r.status === "OPEN").length;
  if (reviews.length === 0) {
    return <><h2>What to look into</h2><p>{d.run.status === "COMPLETE" ? "The check found no issues." : "No issues were saved, but the check didn't finish, so there may be problems it never found."}</p></>;
  }
  const card = (r: Review) => {
    const f = r.finding_id ? findings.get(r.finding_id) : undefined;
    const w = issueWords(r, f, d, titles);
    const last = r.history.at(-1);
    const where = places(proof(f).flat());
    return (
      <div key={r.review_id} className={`card ${r.blocking ? "serious" : ""}`}>
        <h3>{w.title}</h3>
        <p>{w.found}{w.also.length > 0 && ` Also in this issue: ${w.also.join("; ")}.`} {w.matters}</p>
        <p><b>Ask:</b> {w.ask}</p>
        {last && <p><b>Answer:</b> {ANSWERS[r.status]}, {formatTime(last.at)}.{last.reason && ` ${last.reason}`}</p>}
        {where && <p className="muted">See {where}.</p>}
      </div>
    );
  };
  const groups: [string, string, Review[]][] = [
    ["Serious problems", "Any one of these is enough to fail the check.", reviews.filter((r) => r.blocking)],
    ["Worth checking", "These don't fail the check on their own.", reviews.filter((r) => !r.blocking)],
  ];
  return (
    <>
      {groups.filter(([, , items]) => items.length).map(([name, about, items]) => (
        <section key={name}><h2>{name}</h2><p className="muted">{about}</p>{items.map(card)}</section>
      ))}
      {open > 0 && <p>{open === reviews.length ? "None of these issues has been answered yet." : `${open} of these ${reviews.length} issues ${open === 1 ? "has" : "have"} not been answered yet.`}</p>}
    </>
  );
}

const place = (e: Evidence) => `${evidenceDoc(e)}${e.page ? `, page ${e.page}` : ""}`;

/** Each document once, with its pages. The one that makes the claim is left out: it proves nothing by itself. */
function places(evidence: Evidence[]): string {
  const pages = new Map<string, Set<number>>();
  for (const e of evidence.filter((x) => x.role !== "ASSERTION")) {
    const seen = pages.get(evidenceDoc(e)) ?? new Set();
    if (e.page) seen.add(e.page);
    pages.set(evidenceDoc(e), seen);
  }
  return [...pages].map(([doc, n]) => (n.size ? `${doc} (page ${[...n].sort((a, b) => a - b).join(", ")})` : doc)).join("; ");
}

/** A line of text as it is, or the cells of a spreadsheet row with space between them. */
const shown = (e: Evidence) => (e.kind === "csv" ? e.quote.split(",").map((cell) => cell.trim()).filter(Boolean).join("  |  ") : quoted(e.quote));

function Proof({ f, d, pages }: { f: Finding; d: RunDetail; pages: Evidence[][] }) {
  const limits = [...new Set(f.limitations.map(plainLimit))];
  const claimedIn = pages.flat().find((e) => e.role === "ASSERTION");
  const shows = pages.filter(([e]) => e!.role !== "ASSERTION");
  return (
    <div className="card">
      <h3>{said(f)}</h3>
      {claimedIn && <p className="muted">Claimed in {place(claimedIn)}</p>}
      <p><Result verdict={f.verdict} />. {claimWords(f, d.run).why}</p>
      {limits.length > 0 && <><p><b>Keep in mind</b></p><ul>{limits.map((x) => <li key={x}>{x}</li>)}</ul></>}
      {shows.length === 0 && <p className="muted">There is no document to show for this one.</p>}
      {shows.map((quotes) => (
        <div key={quotes[0]!.eid}>
          <p className="source">{place(quotes[0]!)}</p>
          {quotes.slice(0, QUOTES_SHOWN).map((e) => <p key={e.eid} className="quote">{e.row && <span className="muted">Row {e.row}: </span>}{shown(e)}</p>)}
          {quotes.length > QUOTES_SHOWN && <p className="muted">And {quotes.length - QUOTES_SHOWN} more from here. Open the check in Diligence Desk to see them all.</p>}
        </div>
      ))}
    </div>
  );
}

function Documents({ record }: { record: ReportRecord }) {
  const { listed, missing } = record.inventory;
  const title = new Map(listed.map((x) => [x.doc_id, x.title]));
  const files = (status: DocStatus) => record.documents.filter((x) => x.status === status).map((x) => x.filename).sort();
  const group = (heading: string, items: string[]) => items.length > 0 && <><p className="source">{heading}</p><ul>{items.map((x) => <li key={x}>{x}</li>)}</ul></>;
  return (
    <>
      <h2>Documents</h2>
      {group("Listed by the company but not supplied", missing.map((id) => `Document ${id}${title.has(id) ? `, ${title.get(id)}` : ""}`))}
      {group("Supplied but could not be read", files("FAILED"))}
      {group("Read in this check", files("PARSED"))}
    </>
  );
}
