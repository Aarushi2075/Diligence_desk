import {
  ArrowRightLeft, ArrowUpRight, Ban, CircleCheck, CircleQuestionMark, CircleX, Contrast, FileQuestionMark, LoaderCircle, Minus, OctagonX, TriangleAlert, type LucideIcon,
} from "lucide-react";
import type { ReviewStatus, Verdict } from "../api/types";
import { RESULT_TEXT, REVIEW_TEXT, VERDICT_TEXT, type ResultKind } from "../lib/wording";
import { Ic } from "./ui";

type Look = [string, LucideIcon];
const RESULT: Record<ResultKind, Look> = {
  FAIL: ["c-red", OctagonX], FLAG: ["c-amber", TriangleAlert], PASS: ["c-green", CircleCheck], RUNNING: ["c-blue", LoaderCircle], UNFINISHED: ["c-amber", TriangleAlert], NONE: ["c-muted", Minus],
};
export function ResultIcon({ kind }: { kind: ResultKind }) {
  return <Ic icon={RESULT[kind][1]} spin={kind === "RUNNING"} />;
}
export function ResultText({ kind }: { kind: ResultKind }) {
  return <span className={`st ${RESULT[kind][0]}`} data-testid="result"><ResultIcon kind={kind} />{RESULT_TEXT[kind]}</span>;
}

const VERDICT: Record<Verdict, Look> = {
  SUPPORTED: ["c-green", CircleCheck], CONTRADICTED: ["c-red", CircleX], PARTIALLY_SUPPORTED: ["c-amber", Contrast],
  CONFLICTING: ["c-amber", ArrowRightLeft], UNVERIFIED: ["c-muted", CircleQuestionMark],
};
export function VerdictIcon({ verdict }: { verdict: Verdict | null }) {
  const [tone, icon] = VERDICT[verdict ?? "UNVERIFIED"];
  return <span className={`big2 ${tone}`}><Ic icon={icon} /></span>;
}
export function VerdictWord({ verdict }: { verdict: Verdict | null }) {
  const v = verdict ?? "UNVERIFIED";
  return <b className={VERDICT[v][0]}>{VERDICT_TEXT[v]}.</b>;
}

const REVIEW: Partial<Record<ReviewStatus, LucideIcon>> = { CONFIRMED: CircleCheck, DISPUTED: Ban, EVIDENCE_REQUESTED: FileQuestionMark, ESCALATED: ArrowUpRight };
export function ReviewIcon({ status, blocking }: { status: ReviewStatus; blocking: boolean }) {
  const tone = status === "CONFIRMED" || status === "DISPUTED" ? "c-muted" : blocking ? "c-red" : "c-amber";
  return <span className={`big2 ${tone}`}><Ic icon={REVIEW[status] ?? (blocking ? OctagonX : TriangleAlert)} /></span>;
}
export function ReviewWord({ status }: { status: ReviewStatus }) {
  return <span className="pill">{REVIEW_TEXT[status]}</span>;
}
