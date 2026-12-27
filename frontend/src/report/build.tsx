import { renderToStaticMarkup } from "react-dom/server";
import type { ReportRecord, RunDetail } from "../api/types";
import { Report } from "./Report";
import css from "./report.css?inline";

/** The report as one self-contained HTML page. React escapes all document text. Loaded only when a report is opened. */
export function buildReport(d: RunDetail, record: ReportRecord, titles: Map<string, string>): string {
  return `<!DOCTYPE html>${renderToStaticMarkup(<Report d={d} record={record} titles={titles} css={css} />)}`;
}
