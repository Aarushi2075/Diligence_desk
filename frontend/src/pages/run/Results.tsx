import { ChevronRight, CircleCheck } from "lucide-react";
import type { RunDetail } from "../../api/types";
import { ResultIcon, VerdictIcon, VerdictWord } from "../../components/StatusBadge";
import { Alert, Ic } from "../../components/ui";
import { DECISION, answer, claimWords, quoted } from "../../lib/wording";
import { formatCount } from "../../lib/utils";
import { ActivityLog } from "./feed";
import { Calcs, Fold, KeyValues, Limits, Quotes, type Sources } from "./parts";

export function Results({ d, titles, sources, open, onOpen, onIssue, onDecision, justDone }: {
  d: RunDetail; titles: Map<string, string>; sources: Sources; open: string | null; onOpen: (id: string | null) => void;
  onIssue: (findingId?: string) => void; onDecision: () => void; justDone: boolean;
}) {
  const { run } = d;
  const a = answer(d);
  const claims = d.findings.filter((f) => f.kind === "CLAIM");
  return (
    <main id="main" tabIndex={-1} className="page mid">
      {justDone && <div style={{ marginBottom: 24 }}><Alert tone="blue" icon={CircleCheck}>The check has finished. Here is what it found.</Alert></div>}
      <section className={`answer ${a.kind === "UNFINISHED" ? "NONE" : a.kind}`} aria-label="Result">
        <ResultIcon kind={a.kind} />
        <div><h2>{a.title}</h2><p>{a.text}</p></div>
      </section>
      <div className="cols2">
        <section>
          <h2>What the company says, and what its documents show</h2>
          {claims.length === 0 ? <p style={{ marginTop: 14 }}>No claims were found. Make sure the documents include the one where the company makes its claims, then check again.</p> : (
            <ul className="acc">
              {claims.map((f) => {
                const w = claimWords(f, run);
                const on = open === f.finding_id;
                const hasIssue = d.reviews.some((r) => r.finding_id === f.finding_id);
                return (
                  <Fold key={f.finding_id} open={on} onToggle={() => onOpen(on ? null : f.finding_id)} icon={<VerdictIcon verdict={f.verdict} />}
                    title={f.statement ? quoted(f.statement) : f.title} found={<><VerdictWord verdict={f.verdict} /> {w.short}</>}>
                    {w.bars && (
                      <div className="cmp">
                        <div><span>Company says</span><span className="track"><i style={{ width: `${100 / Math.max(1, w.bars.share)}%`, background: "var(--navy-800)" }} /></span><b>{w.bars.claimed}</b></div>
                        <div><span>Documents show</span><span className="track"><i style={{ width: `${(100 * w.bars.share) / Math.max(1, w.bars.share)}%`, background: "var(--red)" }} /></span><b>{w.bars.found}</b></div>
                      </div>
                    )}
                    {w.why !== w.short && <p>{w.why}</p>}
                    <Quotes finding={f} sources={sources} none="There is no document to show for this one." />
                    <Limits items={f.limitations} />
                    {hasIssue && <p style={{ marginTop: 14 }}><button type="button" className="link" style={{ fontSize: 14 }} onClick={() => onIssue(f.finding_id)}>Answer the issue about this claim</button></p>}
                    {f.calculations.length > 0 && (
                      <details className="tech">
                        <summary>How we worked this out</summary>
                        <Calcs items={f.calculations} />
                        <p className="sub" style={{ marginTop: 8 }}>{f.basis && `${f.basis}. `}The sums are done by ordinary code, not by the AI.</p>
                      </details>
                    )}
                  </Fold>
                );
              })}
            </ul>
          )}
        </section>
        <Next d={d} titles={titles} onIssue={onIssue} onDecision={onDecision} />
      </div>
      <Technical d={d} titles={titles} />
    </main>
  );
}

function Next({ d, titles, onIssue, onDecision }: { d: RunDetail; titles: Map<string, string>; onIssue: (findingId?: string) => void; onDecision: () => void }) {
  const missing = d.findings.filter((f) => f.rule_ids.includes("MISSING_REQUIRED_DOCUMENT"));
  const names = missing.map((f) => { const id = /Document (\S+) listed/.exec(f.title)?.[1]; return (id && titles.get(id)) || (id ? `Document ${id}` : f.title); });
  const open = d.reviews.filter((r) => r.status === "OPEN").length;
  const decided = d.run.disposition !== "PENDING";
  const step = (title: string, sub: string, go: () => void) => (
    <li><button type="button" onClick={go}><span><b>{title}</b><span className="sub">{sub}</span></span><Ic icon={ChevronRight} /></button></li>
  );
  return (
    <aside className="next" aria-labelledby="next">
      <h2 id="next">What to do next</h2>
      <ol>
        {missing.length > 0 && step(missing.length === 1 ? "Ask for the missing document" : `Ask for ${missing.length} missing documents`, names.join(", "), () => onIssue(missing[0]!.finding_id))}
        {d.reviews.length > 0 && step(open ? `Answer ${open} ${open === 1 ? "issue" : "issues"}` : "All issues answered", open ? "Start with the serious ones" : "You can still change an answer", () => onIssue())}
        {step(decided ? `Your decision: ${DECISION[d.run.disposition].label}` : "Record your decision", "The result doesn't decide for you", onDecision)}
      </ol>
    </aside>
  );
}

function Technical({ d, titles }: { d: RunDetail; titles: Map<string, string> }) {
  const { run } = d;
  const policy = run.gate_detail?.policy_version ?? run.policy_version ?? "(version unknown)";
  const codes = run.gate_detail?.blocking_rules.length ? run.gate_detail.blocking_rules : [...new Set((run.gate_detail?.reasons ?? []).map((r) => r.code))];
  const rejected = run.invalid_citations?.length ?? 0;
  const rows: [string, string][] = [
    ["AI calls", formatCount(run.usage?.model_calls)], ["Pages and tables opened", formatCount(run.usage?.tool_calls)],
    ["Text read by the AI", `${formatCount(run.usage?.input_tokens)} tokens`], ["Text written by the AI", `${formatCount(run.usage?.output_tokens)} tokens`],
    ["AI quotes rejected", rejected ? `${rejected}, because they didn't match the document. They were not used.` : "None"],
    ["Estimated cost", run.model_mode === "fake" ? "None, this is a test run" : run.cost?.usd ? `US$${run.cost.usd}` : "unknown"],
  ];
  return (
    <details className="more">
      <summary>Technical details</summary>
      <p style={{ margin: "4px 0 14px", maxWidth: "44em" }}>
        Automated result: {run.gate ?? "not set"}. {run.gate ? `Fixed rules in policy ${policy} decide this, not the AI.` : "Fixed rules decide the result, not the AI."}
        {codes.length > 0 && <> {run.gate === "FAIL" ? "The rules that caused it" : "The reasons"}: <span className="mono">{codes.join(", ")}</span>.</>}
      </p>
      <KeyValues rows={rows} />
      {!!run.coverage_gaps?.length && <><h3 style={{ margin: "22px 0 4px" }}>Proof that is still missing</h3><ul className="dots" style={{ fontSize: 14 }}>{run.coverage_gaps.map((g) => <li key={g}>{g}</li>)}</ul></>}
      <h3 style={{ margin: "22px 0 4px" }}>Everything the check opened</h3>
      <ActivityLog run={run} titles={titles} />
    </details>
  );
}
