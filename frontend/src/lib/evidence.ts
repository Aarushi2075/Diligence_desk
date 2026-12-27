import type { Evidence } from "../api/types";

const covers = (a: Evidence, b: Evidence): boolean =>
  a.doc_ref === b.doc_ref && a.page === b.page && a.row === b.row && a.start <= b.start && a.end >= b.end;

/** Drops a quote only when another one from the same place already shows all of its text. */
const distinct = (evidence: Evidence[]): Evidence[] =>
  evidence.filter((e, i) => !evidence.some((other, j) => i !== j && covers(other, e) && (j < i || !covers(e, other))));

/**
 * The quotes behind a finding, one group per document page (a CSV has no pages, so one per file).
 * The document that makes the claim comes last, because it proves nothing by itself.
 */
export function groupEvidence(evidence: Evidence[]): Evidence[][] {
  const groups = new Map<string, Evidence[]>();
  for (const e of distinct(evidence)) {
    const key = `${e.doc_ref}|${e.page}`;
    groups.set(key, [...(groups.get(key) ?? []), e]);
  }
  const isClaim = ([e]: Evidence[]) => e?.role === "ASSERTION";
  const all = [...groups.values()];
  return [...all.filter((g) => !isClaim(g)), ...all.filter(isClaim)];
}
