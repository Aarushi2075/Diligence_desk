/**
 * Loads source documents for the viewer. Bytes are cached in memory by content hash (never on disk), so moving between
 * citations in one document needs one download. The cache lives in the query client and is emptied on sign-out.
 */
import { queryOptions } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Evidence } from "../api/types";

export const sourceQuery = (caseId: string, runId: string, e: Evidence) =>
  queryOptions({
    queryKey: ["source", caseId, e.sha256],
    queryFn: async (): Promise<ArrayBuffer> => {
      const { url } = await api.evidence(caseId, runId, e.eid); // short-lived signed URL: used once, never rendered or stored
      const r = await fetch(url, { referrerPolicy: "no-referrer" });
      if (!r.ok) throw new Error(`Source request failed (${r.status}).`);
      return r.arrayBuffer();
    },
    staleTime: Infinity,
    gcTime: 10 * 60_000,
    structuralSharing: false,
    retry: 1,
  });

export type Pdf = typeof import("pdfjs-dist");
let pdf: Promise<{ lib: Pdf; worker: InstanceType<Pdf["PDFWorker"]> }> | null = null;

/** PDF.js and one shared worker, loaded once. */
export function loadPdf() {
  pdf ??= (async () => {
    const [lib, src] = await Promise.all([import("pdfjs-dist"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")]);
    lib.GlobalWorkerOptions.workerSrc = src.default;
    const worker = new lib.PDFWorker();
    await worker.promise;
    return { lib, worker };
  })().catch((e: unknown) => {
    pdf = null;
    throw e;
  });
  return pdf;
}

export interface CsvRecord { line: number; cells: string[] }

/** Splits a CSV into records. A quoted cell can run over several lines, so each record keeps the number of its first line. */
export function parseCsv(text: string): CsvRecord[] {
  const src = text.replace(/\r\n?/g, "\n").replace(/\n$/, "");
  const records: CsvRecord[] = [];
  let record: CsvRecord = { line: 1, cells: [] };
  let line = 1;
  let cell = "";
  let inQuotes = false;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (c === "\n") line++;
    if (inQuotes) {
      if (c !== '"') cell += c;
      else if (src[i + 1] === '"') { cell += '"'; i++; }
      else inQuotes = false;
    } else if (c === '"' && cell === "") inQuotes = true;
    else if (c === "," || c === "\n") {
      record.cells.push(cell);
      cell = "";
      if (c === "\n") { records.push(record); record = { line, cells: [] }; }
    } else cell += c;
  }
  record.cells.push(cell);
  return [...records, record];
}

/** The whole text of a title or note row, whose commas are punctuation and not columns. Null for a row of data. */
export function noteText(cells: string[]): string | null {
  const isNote = cells.filter((c) => c.trim()).length === 1 || /^\s*(notes?|source|footnote)\s*:/i.test(cells[0] ?? "");
  return isNote ? cells.join(",").replace(/^[\s,]+|[\s,]+$/g, "") : null;
}
