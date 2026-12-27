import { ChevronDown } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import type { Calculation, Evidence, Finding } from "../../api/types";
import { Ic } from "../../components/ui";
import { groupEvidence } from "../../lib/evidence";
import { evidenceDoc } from "../../lib/plain";
import { plainLimit, quoted } from "../../lib/wording";
import { calcResult } from "../../lib/utils";

export interface Sources { byId: Map<string, Evidence>; open: (e: Evidence) => void; warm: (e: Evidence) => void }

/** One row that opens in place. Only its heading is on screen until the analyst asks for more. */
export function Fold({ open, onToggle, icon, title, found, end, children }: {
  open: boolean; onToggle: () => void; icon: ReactNode; title: string; found: ReactNode; end?: ReactNode; children: ReactNode;
}) {
  const id = useId();
  return (
    <li>
      <button type="button" className="acch" aria-expanded={open} aria-controls={open ? id : undefined} onClick={onToggle}>
        {icon}<span className="acct"><span className="said">{title}</span><span className="found">{found}</span></span>{end}<Ic icon={ChevronDown} className="chev" />
      </button>
      {open && <div className="accb" id={id}>{children}</div>}
    </li>
  );
}

const SHOWN = 3;
/** One card per document page, with every quote taken from it. A long list is shortened until the analyst asks for all of it. */
export function Quotes({ finding, sources, none }: { finding: Finding | undefined; sources: Sources; none: string }) {
  const [all, setAll] = useState(false);
  const ids = finding?.evidence ?? [];
  const found = ids.map((id) => sources.byId.get(id)).filter((e): e is Evidence => !!e);
  const cards = groupEvidence(found);
  const shown = all ? cards : cards.slice(0, SHOWN).map((quotes) => quotes.slice(0, SHOWN));
  const total = cards.flat().length;
  const lost = ids.length - found.length;
  return (
    <div className="src2">
      <span>Where this comes from</span>
      {shown.map((quotes) => <QuoteCard key={quotes[0]!.eid} quotes={quotes} sources={sources} />)}
      {shown.flat().length < total && <button type="button" className="link" style={{ fontSize: 14 }} onClick={() => setAll(true)}>Show all {total} quotes</button>}
      {total === 0 && <p>{none}</p>}
      {lost > 0 && <p className="c-red">{lost} more {lost === 1 ? "quote" : "quotes"} could not be loaded.</p>}
    </div>
  );
}

function QuoteCard({ quotes, sources }: { quotes: Evidence[]; sources: Sources }) {
  const id = useId();
  const doc = quotes[0]!;
  return (
    <div className="quotes" role="group" aria-labelledby={id}>
      <p className="sub" id={id}>{doc.role === "ASSERTION" ? "The claim itself: " : ""}{evidenceDoc(doc)}{doc.page ? `, page ${doc.page}` : ""}</p>
      {quotes.map((e) => (
        <button key={e.eid} type="button" className="quote" onClick={() => sources.open(e)} onPointerEnter={() => sources.warm(e)} onFocus={() => sources.warm(e)}>
          <span>{quoted(e.quote)}</span>
          {e.row && <span className="sub">Row {e.row}</span>}
          <u>See it</u>
        </button>
      ))}
    </div>
  );
}

export function Calcs({ items }: { items: Calculation[] }) {
  return <>{items.map((c, i) => <div key={i} className="calc"><span>{c.formula}</span><b>{calcResult(c)}</b></div>)}</>;
}

export function Limits({ items }: { items: string[] }) {
  const all = [...new Set(items.map(plainLimit))];
  if (all.length === 0) return null;
  return all.length === 1 ? <p className="keep"><b>Keep in mind:</b> {all[0]}</p> : (
    <div className="keep"><b>Keep in mind:</b><ul className="dots">{all.map((x) => <li key={x}>{x}</li>)}</ul></div>
  );
}

export function KeyValues({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="kv">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}
