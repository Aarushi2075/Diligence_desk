import type { Finding, Review, RunDetail } from "../../api/types";
import { DecisionForm } from "../../components/DecisionForm";
import { ReviewIcon, ReviewWord } from "../../components/StatusBadge";
import { EMPTY_DRAFT, sortReviews, type Draft } from "../../lib/rules";
import { ACTIONS, REVIEW_TEXT, issueWords, plainLimit, quoted } from "../../lib/wording";
import { formatTime } from "../../lib/utils";
import { Calcs, Fold, KeyValues, Quotes, type Sources } from "./parts";

const settled = (r: Review) => r.status === "CONFIRMED" || r.status === "DISPUTED";

export function Issues({ caseId, d, titles, sources, open, onOpen, drafts, onDraft }: {
  caseId: string; d: RunDetail; titles: Map<string, string>; sources: Sources; open: string | null; onOpen: (id: string | null) => void;
  drafts: Record<string, Draft>; onDraft: (id: string, draft: Draft | undefined) => void;
}) {
  const all = sortReviews(d.reviews);
  const todo = all.filter((r) => r.status === "OPEN").length;
  const findings = new Map(d.findings.map((f) => [f.finding_id, f]));
  const groups: [string, string, string, Review[]][] = [
    ["Serious problems", "Any one of these is enough to fail the check.", "c-red", all.filter((r) => r.blocking && !settled(r))],
    ["Worth checking", "These won't fail the company on their own, but you should know about them.", "", all.filter((r) => !r.blocking && !settled(r))],
    ["Already answered", "You've dealt with these.", "c-muted", all.filter(settled)],
  ];
  if (all.length === 0) {
    return (
      <main id="main" tabIndex={-1} className="page narrow center">
        <h2>No issues</h2>
        <p style={{ maxWidth: "34em" }}>{d.run.status === "COMPLETE" ? "The check found nothing that needs your answer." : "No issues were saved. The check didn't finish, so there may be problems it never found."}</p>
      </main>
    );
  }
  return (
    <main id="main" tabIndex={-1} className="page narrow">
      <h2 style={{ fontSize: 26 }}>{todo ? `${todo} ${todo === 1 ? "issue" : "issues"} for you to answer` : "You've answered every issue"}</h2>
      <p style={{ marginTop: 6, maxWidth: "42em" }}>Read each one, then say whether you agree. Your answers are saved in the report. They don't change the automated result.</p>
      {groups.filter((g) => g[3].length).map(([name, about, tone, items]) => (
        <section key={name} style={{ marginTop: 32 }} aria-label={name}>
          <h3 className={`gh ${tone}`}>{name}</h3><p className="sub">{about}</p>
          <ul className="acc">
            {items.map((r) => (
              <IssueRow key={r.review_id} caseId={caseId} d={d} r={r} f={r.finding_id ? findings.get(r.finding_id) : undefined} titles={titles} sources={sources}
                open={open === r.review_id} onToggle={() => onOpen(open === r.review_id ? null : r.review_id)} draft={drafts[r.review_id]} onDraft={(x) => onDraft(r.review_id, x)} />
            ))}
          </ul>
        </section>
      ))}
    </main>
  );
}

function IssueRow({ caseId, d, r, f, titles, sources, open, onToggle, draft, onDraft }: {
  caseId: string; d: RunDetail; r: Review; f: Finding | undefined; titles: Map<string, string>; sources: Sources; open: boolean; onToggle: () => void;
  draft: Draft | undefined; onDraft: (d: Draft | undefined) => void;
}) {
  const w = issueWords(r, f, d, titles);
  const missing = w.codes.includes("MISSING_REQUIRED_DOCUMENT");
  return (
    <Fold open={open} onToggle={onToggle} icon={<ReviewIcon status={r.status} blocking={r.blocking} />} title={w.title} found={w.short} end={<ReviewWord status={r.status} />}>
      <dl className="qa">
        {f?.statement && <div><dt>The company says</dt><dd>{quoted(f.statement)}</dd></div>}
        <div><dt>What we found</dt><dd>{w.found}{w.also.length > 0 && ` Also in this issue: ${w.also.join("; ")}.`}</dd></div>
        <div><dt>Why it matters</dt><dd>{w.matters}</dd></div>
        <div><dt>What to ask</dt><dd>{w.ask}</dd></div>
      </dl>
      {f && <Quotes finding={f} sources={sources} none={missing ? "The file is missing, so there is nothing to open." : "There is no document to show for this one. Check it yourself before you rely on it."} />}
      {[...r.history].reverse().map((h) => (
        <p key={h.at} className="keep" style={{ overflowWrap: "anywhere" }}><b>{REVIEW_TEXT[h.to_status]}</b> <span className="sub">{formatTime(h.at)}</span>{h.reason && <><br />{h.reason}</>}</p>
      ))}
      {draft ? <DecisionForm caseId={caseId} review={r} draft={draft} onDraft={onDraft} onClose={() => onDraft(undefined)} />
        : r.status === "OPEN" ? (
          <div className="row wrap" style={{ marginTop: 18 }}>
            {ACTIONS.map((a) => <button key={a.value} type="button" className="btn" onClick={() => onDraft({ ...EMPTY_DRAFT, action: a.value })}>{a.label}</button>)}
          </div>
        ) : <button type="button" className="btn" style={{ marginTop: 18 }} onClick={() => onDraft(EMPTY_DRAFT)}>Change your answer</button>}
      <details className="tech">
        <summary>Technical details</summary>
        <KeyValues rows={[
          ["Policy rules", <span key="c" className="mono">{w.codes.join(", ") || "none"}</span>], ["Priority", r.priority], ["Causes a FAIL by itself", r.blocking ? "Yes" : "No"],
          ["Limits of this check", f?.limitations.length ? [...new Set(f.limitations.map(plainLimit))].join(" ") : "None recorded"],
          ["Recorded as", f ? [f.title, f.detail].filter(Boolean).join(". ") : r.title],
        ]} />
        {!!f && <Calcs items={f.calculations} />}
      </details>
    </Fold>
  );
}
