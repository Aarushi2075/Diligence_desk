import { useQuery } from "@tanstack/react-query";
import { LoaderCircle, X } from "lucide-react";
import type { PDFPageProxy } from "pdfjs-dist";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import type { Evidence } from "../api/types";
import { locateQuote, type Box, type TextPiece } from "../lib/highlight";
import { evidenceDoc, evidencePlace } from "../lib/plain";
import { loadPdf, noteText, parseCsv, sourceQuery, type CsvRecord, type Pdf } from "../lib/source";
import { readable } from "../lib/wording";
import { Alert, ErrorText, Ic } from "./ui";

/** Drawer with the cited PDF page or CSV row highlighted. Focus moves in and stays in; it returns to the quote on close. */
export function SourceDrawer({ caseId, runId, evidence, onClose }: { caseId: string; runId: string; evidence: Evidence; onClose: () => void }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.querySelector("button")?.focus();
    return () => opener?.focus();
  }, []);
  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "Escape") return onClose();
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("button")].filter((x) => !x.hasAttribute("disabled"));
    const last = all[all.length - 1];
    if (e.shiftKey ? document.activeElement === all[0] : document.activeElement === last) {
      e.preventDefault();
      (e.shiftKey ? last : all[0])?.focus();
    }
  };
  return createPortal(
    <div className="dd dd-layer">
      <div className="shade" onClick={(e) => e.target === e.currentTarget && onClose()}>
        <aside ref={ref} className="drawer" role="dialog" aria-modal="true" aria-label="Source document" onKeyDown={onKeyDown}>
          <div className="srchead">
            <div className="row between" style={{ alignItems: "flex-start" }}>
              <div><h2>{evidence.title ? readable(evidence.title) : evidenceDoc(evidence)}</h2><p className="sub">Document {evidence.doc_id ?? evidence.doc_ref}, {evidencePlace(evidence).toLowerCase()}</p></div>
              <button type="button" className="btn" onClick={onClose}><Ic icon={X} />Close</button>
            </div>
            <blockquote>{readable(evidence.quote)}</blockquote>
            {evidence.limited && <p className="sub" style={{ marginTop: 8 }}>This document is a draft, unsigned or unaudited, so it is weaker proof.</p>}
          </div>
          <SourceBody key={evidence.eid} caseId={caseId} runId={runId} evidence={evidence} />
        </aside>
      </div>
    </div>,
    document.body,
  );
}

function SourceBody({ caseId, runId, evidence }: { caseId: string; runId: string; evidence: Evidence }) {
  const q = useQuery(sourceQuery(caseId, runId, evidence));
  return (
    <div className="srcbody">
      {q.isPending && <Opening />}
      {q.isError && (
        <Alert tone="red" title="The document could not load." action={<button type="button" className="btn" onClick={() => void q.refetch()}>Try again</button>}>
          <ErrorText error={q.error} /> Check the quote against the original before you rely on it.
        </Alert>
      )}
      {q.data && evidence.kind === "pdf" && <PdfPage data={q.data} evidence={evidence} />}
      {q.data && evidence.kind === "csv" && <CsvRows data={q.data} row={evidence.row ?? 0} />}
    </div>
  );
}

function Opening() {
  return (
    <div className="paper" role="status">
      <p className="row sub" style={{ marginBottom: 24 }}><Ic icon={LoaderCircle} spin />Opening the document</p>
      {[60, 90, 75].map((w) => <span key={w} className="sk" style={{ width: `${w}%`, marginBottom: 18 }} />)}
    </div>
  );
}

type Six = [number, number, number, number, number, number];

async function textPieces(lib: Pdf, page: PDFPageProxy): Promise<TextPiece[]> {
  const { items, styles } = await page.getTextContent();
  const toTopLeft = page.getViewport({ scale: 1 }).transform;
  return items.flatMap((item) => {
    if (!("str" in item) || !item.str.trim()) return [];
    const [, , c, d, x, baseline] = lib.Util.transform(toTopLeft, item.transform) as Six;
    const height = Math.hypot(c, d);
    return [{ text: item.str, x, top: baseline - height * (1 + (styles[item.fontName]?.descent || 0)), width: item.width, height }];
  });
}

/**
 * The quote's own place in the page text. The box stored with the evidence is only the fallback: for table rows it is
 * often missing, and it can belong to a similar row.
 */
async function quoteBoxes(lib: Pdf, page: PDFPageProxy, { quote, start, bbox }: Evidence): Promise<Box[]> {
  const found = locateQuote(quote, start, await textPieces(lib, page));
  if (found.length > 0 || bbox?.length !== 4) return found;
  const [x0, top, x1, bottom] = bbox as [number, number, number, number];
  return [{ x0, top, x1, bottom }];
}

const MARGIN = 3;
function markStyle(b: Box, page: { width: number; height: number }): CSSProperties {
  const pc = (v: number, of: number) => `${(v / of) * 100}%`;
  return {
    left: pc(b.x0 - MARGIN, page.width), top: pc(b.top - MARGIN, page.height),
    width: pc(b.x1 - b.x0 + 2 * MARGIN, page.width), height: pc(b.bottom - b.top + 2 * MARGIN, page.height),
  };
}

function PdfPage({ data, evidence }: { data: ArrayBuffer; evidence: Evidence }) {
  const page = evidence.page ?? 1;
  const canvas = useRef<HTMLCanvasElement>(null);
  const mark = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<{ ready: boolean; marks: CSSProperties[]; missing: boolean; error: boolean }>({ ready: false, marks: [], missing: false, error: false });
  useEffect(() => {
    let cancelled = false;
    let cleanup = () => {};
    (async () => {
      try {
        const { lib, worker } = await loadPdf();
        if (cancelled) return;
        // PDF.js takes ownership of the buffer it is given, so the cached copy must be cloned.
        const task = lib.getDocument({ data: data.slice(0), worker, enableXfa: false });
        cleanup = () => void task.destroy();
        const doc = await task.promise;
        if (page < 1 || page > doc.numPages) {
          if (!cancelled) setState({ ready: false, marks: [], missing: true, error: false });
          return;
        }
        const p = await doc.getPage(page);
        const el = canvas.current;
        if (cancelled || !el) return;
        const size = p.getViewport({ scale: 1 });
        const vp = p.getViewport({ scale: Math.min(3, (900 / size.width) * Math.min(2, Math.max(1, window.devicePixelRatio))) });
        el.width = vp.width;
        el.height = vp.height;
        await p.render({ canvas: el, canvasContext: el.getContext("2d")!, viewport: vp }).promise;
        const boxes = await quoteBoxes(lib, p, evidence);
        if (!cancelled) setState({ ready: true, marks: boxes.map((b) => markStyle(b, size)), missing: false, error: false });
      } catch {
        if (!cancelled) setState({ ready: false, marks: [], missing: false, error: true });
      }
    })();
    return () => {
      cancelled = true;
      cleanup();
    };
  }, [data, page, evidence]);
  useEffect(() => {
    mark.current?.scrollIntoView?.({ block: "center" });
  }, [state.marks]);
  if (state.error) return <Alert tone="amber" title="This PDF page could not be drawn.">Check the quote above against the original before you rely on it.</Alert>;
  if (state.missing) return <Alert tone="red" title={`Page ${page} is not in this document.`}>Don't rely on this quote until you have checked the original.</Alert>;
  return (
    <>
      {!state.ready && <Opening />}
      <div className="pdf" data-testid="pdf-page" hidden={!state.ready}>
        <canvas ref={canvas} role="img" aria-label={`PDF page ${page}`} />
        {state.marks.map((style, i) => <div key={i} ref={i === 0 ? mark : undefined} data-testid="citation-highlight" className="mark" style={style} />)}
      </div>
      {state.ready && state.marks.length === 0 && <p className="sub" style={{ marginTop: 10 }}>The exact position of the quote on this page is unknown.</p>}
    </>
  );
}

function RowCells({ record, columns }: { record: CsvRecord; columns: number }) {
  const style = record.line === 1 ? { fontWeight: 600 } : undefined;
  const note = noteText(record.cells);
  if (note !== null) return <td className="note" colSpan={columns} style={style}>{note}</td>;
  return <>{record.cells.map((c, i) => <td key={i} style={style}>{c}</td>)}</>;
}

const AROUND = 40;

export function CsvRows({ data, row }: { data: ArrayBuffer; row: number }) {
  const [all, setAll] = useState(false);
  const target = useRef<HTMLTableRowElement>(null);
  const records = useMemo(() => parseCsv(new TextDecoder().decode(data)), [data]);
  const cited = records.findIndex((r) => r.line === row);
  useEffect(() => {
    target.current?.scrollIntoView?.({ block: "center" });
  }, [records]);
  if (cited < 0) return <Alert tone="red" title={`Row ${row || "unknown"} is not in this file.`}>Don't rely on this quote until you have checked the original.</Alert>;
  const [first, ...rest] = records;
  const columns = records.reduce((most, r) => (noteText(r.cells) === null ? Math.max(most, r.cells.length) : most), 1);
  const near = all ? rest : rest.slice(Math.max(0, cited - 1 - AROUND), cited + AROUND);
  return (
    <>
      <div style={{ overflowX: "auto" }}>
        <table className="csv">
          <tbody>
            {[first!, ...near].map((r) => (
              <tr key={r.line} ref={r.line === row ? target : undefined} data-testid={r.line === row ? "cited-row" : undefined} className={r.line === row ? "hit" : ""}>
                <td className="num"><span className="sub">{r.line === row ? `Row ${r.line}` : r.line}</span></td>
                <RowCells record={r} columns={columns} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {near.length < rest.length && (
        <p className="sub" style={{ marginTop: 10 }}>
          Showing row 1 and rows {near[0]?.line} to {near[near.length - 1]?.line} of {rest[rest.length - 1]?.line}. <button type="button" className="link" onClick={() => setAll(true)}>Show all rows</button>
        </p>
      )}
    </>
  );
}
