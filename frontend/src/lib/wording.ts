/**
 * Plain-language wording for results. Every sentence is built from figures and verdicts the API returned, or is fixed
 * text per policy rule: nothing here is written by the model, and nothing changes a result. Rule codes, limits and
 * exact calculations stay available under "Technical details".
 */
import type { Disposition, Finding, Gate, Review, ReviewAction, ReviewStatus, Run, RunDetail, RunStatus, Verdict } from "../api/types";
import { humanise } from "./rules";
import { formatPeriod } from "./utils";

// ---- answers and statuses ------------------------------------------------------------------------
export const VERDICT_TEXT: Record<Verdict, string> = {
  SUPPORTED: "Backed up", CONTRADICTED: "Doesn't match", PARTIALLY_SUPPORTED: "Partly true", CONFLICTING: "Documents disagree", UNVERIFIED: "Can't be checked",
};
export const REVIEW_TEXT: Record<ReviewStatus, string> = {
  OPEN: "To answer", CONFIRMED: "You agreed", DISPUTED: "You disagreed", EVIDENCE_REQUESTED: "Waiting for evidence", ESCALATED: "Passed on",
};
export const ACTIONS: { value: ReviewAction; label: string }[] = [
  { value: "CONFIRM", label: "I agree" }, { value: "DISPUTE", label: "I disagree" },
  { value: "REQUEST_EVIDENCE", label: "Ask the company for evidence" }, { value: "ESCALATE", label: "Pass to someone else" },
];
export const DECISION: Record<Disposition, { label: string; about: string }> = {
  PENDING: { label: "Not decided yet", about: "Go through the issues first, then record what you want to do." },
  REQUEST_EVIDENCE: { label: "Ask for more evidence", about: "You want more from the company before going further." },
  ESCALATE: { label: "Pass to someone else", about: "Someone more senior needs to look at this." },
  DECLINE: { label: "Decline", about: "You decided not to go ahead." },
  CLEAR_FOR_NEXT_STAGE: { label: "Go ahead", about: "You decided to move to the next stage." },
};

export type ResultKind = Gate | "RUNNING" | "UNFINISHED" | "NONE";
export const RESULT_TEXT: Record<ResultKind, string> = {
  FAIL: "Serious problems found", FLAG: "Some things need checking", PASS: "No problems found",
  RUNNING: "Checking now", UNFINISHED: "The check didn't finish", NONE: "Not checked yet",
};
/** A FAIL stands even if the check stopped early. Any other result from an unfinished check is not an answer. */
export function resultKind(status: RunStatus | null | undefined, gate: Gate | null | undefined): ResultKind {
  if (!status) return "NONE";
  if (status === "QUEUED" || status === "RUNNING") return "RUNNING";
  if (gate === "FAIL") return "FAIL";
  return status === "COMPLETE" && gate ? gate : "UNFINISHED";
}

// ---- figures -------------------------------------------------------------------------------------
const SIGN: Record<string, string> = { AUD: "A$", USD: "US$", NZD: "NZ$", GBP: "£", EUR: "€" };
/** "A$1.86 million" only when that is exact; otherwise the full figure, so nothing is rounded without saying so. */
export function plainMoney(amount: unknown, currency: unknown): string {
  const n = Number(amount);
  if (amount === null || amount === undefined || amount === "" || !Number.isFinite(n)) return "an unknown amount";
  const sign = typeof currency === "string" ? (SIGN[currency] ?? `${currency} `) : "";
  const v = Math.abs(n);
  const text = v >= 1e6 && v % 1e4 === 0 ? `${(v / 1e6).toLocaleString("en-AU", { maximumFractionDigits: 2 })} million` : v.toLocaleString("en-AU", { maximumFractionDigits: 2 });
  return `${n < 0 ? "-" : ""}${sign}${text}`;
}
const pct = (v: unknown) => {
  const n = Number(v);
  return v === null || v === undefined || !Number.isFinite(n) ? "an unknown rate" : `${n.toLocaleString("en-AU", { maximumFractionDigits: 1 })}%`;
};
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
export const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
/** Document text without the "(cid:127)" codes that stand for symbols the PDF reader couldn't decode, usually bullets. */
export const readable = (s: string) => s.replace(/\s*\(cid:\d+\)\s*/g, " ").trim();
/** The text in one pair of quote marks, even when the document already had its own. */
export const quoted = (s: string) => `“${readable(s).replace(/^["“”]([^"“”]*)["“”]$/, "$1")}”`;
const docName = (s: string) => s.replace(/\bDOCX?(\d+[a-z]?)\b/g, (_, id: string) => `document ${id}`);

// ---- claims --------------------------------------------------------------------------------------
const TITLES: [RegExp, string][] = [
  [/^Revenue claim has no comparable/, "The claim doesn't give a figure that can be compared."],
  [/^No recurring revenue evidence/, "No document shows the company's monthly revenue."],
  [/^MRR evidence lacks/, "The revenue figures don't say which month they are for."],
  [/^Claimed and observed revenue are not comparable/, "The claim and the documents can't be compared, for example because the currencies differ."],
  [/^Sources disagree on MRR/, "The documents give different revenue figures for the same month."],
  [/^Growth claim has no stated rate/, "The claim doesn't say how fast the company is growing."],
  [/^(Growth could not|No consecutive)/, "The documents don't have enough monthly figures to work out growth."],
  [/^Contract claim has no stated count/, "The claim doesn't say how many contracts there are."],
  [/^No ownership register/, "No document lists who owns the company."],
  [/^Founder holdings could not/, "The documents don't make clear how much the founders own."],
  [/^Raise terms not evidenced/, "No other document confirms how much they are raising."],
  [/^Raise target matches/, "The offer documents show the same amount."],
  [/^Raise target differs/, "The offer documents show a different amount."],
  [/^Raise target currency/, "The offer documents use another currency, or don't say which."],
  [/^Raise amount matches, but/, "The amount matches, but the documents don't show that only those investors can take part."],
  [/^Documents don't show that only/, "The documents don't show that only those investors can take part."],
  [/^Documents mention the investor type/, "The documents mention these investors, but not that each one was checked."],
  [/^Claim category has no verification/, "There is no automatic check for this kind of claim, so read it yourself."],
];
const fromTitle = (t: string) => TITLES.find(([re]) => re.test(t))?.[1] ?? docName(t).replace(/([^.])$/, "$1.");

export interface Bars { claimed: string; found: string; share: number }
export interface ClaimWords { short: string; why: string; bars: Bars | null }

export function claimWords(f: Finding, run: Run): ClaimWords {
  const o = (f.observed ?? {}) as Record<string, unknown>;
  const claim = run.claims?.find((c) => c.claim_id === f.claim_id);
  const said = claim?.value === null || claim?.value === undefined ? null : Number(claim.value);
  const base = fromTitle(f.title);
  if (f.category === "revenue" && o.amount !== undefined) {
    const yearly = f.calculations.some((c) => c.operation === "annualise") || claim?.metric === "arr";
    const found = Number(o.amount);
    const amount = plainMoney(o.amount, o.currency);
    const when = formatPeriod(o.as_of as string | undefined);
    const same = said !== null && claim?.currency === o.currency;
    const gap = f.calculations.find((c) => c.operation === "gap_pct");
    const basis = yearly ? `The latest month with revenue in the documents is ${when}. Twelve months at that level is ${amount}.` : `The documents show ${amount} for ${when}.`;
    const diff = f.verdict === "SUPPORTED" ? " That matches the claim." : same && gap ? ` The claim is ${found < said ? "higher" : "lower"} than that, by ${pct(gap.result)} of the claimed figure.` : "";
    return {
      short: `Their documents show ${amount}${yearly ? " a year" : " a month"}.`, why: basis + diff,
      bars: same && said > 0 && found >= 0 && f.verdict !== "SUPPORTED" ? { claimed: plainMoney(said, claim?.currency), found: amount, share: found / said } : null,
    };
  }
  if (f.category === "growth" && o.latest_pct !== undefined) {
    const best = `The best month was ${pct(o.max_pct)}`;
    const now = `growth was ${pct(o.latest_pct)} in ${formatPeriod(o.period as string)}`;
    return { short: `${now.charAt(0).toUpperCase()}${now.slice(1)}.`, why: `Month by month, ${now}. ${best}${said === null ? "" : `, and the claim is ${pct(said)}`}.`, bars: null };
  }
  if (f.category === "contracts" && o.claimed !== undefined) {
    const ok = Number(o.verified_executed);
    const unknown = Number(o.unverifiable);
    const all = f.verdict === "SUPPORTED";
    return {
      short: all ? "The signed agreements are in the documents." : `${ok ? `Only ${ok}` : "None"} of the ${String(o.claimed)} could be confirmed.`,
      why: `${ok ? count(ok, "agreement is", "agreements are") : "No agreement is"} signed by both sides and binding.${unknown ? ` ${count(unknown, "more could not", "more could not")} be checked, because a document is missing or unclear.` : ""} The claim is ${String(o.claimed)}.`,
      bars: null,
    };
  }
  if (f.category === "capitalisation" && o.founder_pct_as_entered) {
    const total = Number(o.register_total_pct);
    const off = f.rule_ids.includes("INVALID_CAP_TOTAL");
    return {
      short: `The ownership table shows ${pct(o.founder_pct_as_entered)}${off ? ", but it doesn't add up" : ""}.`,
      why: `The ownership table lists the founders at ${pct(o.founder_pct_as_entered)} in total. All the holdings add up to ${pct(total)}.${off ? " They should add up to 100%, so the table can't be relied on yet." : ""}${f.rule_ids.includes("OUTSTANDING_INSTRUMENT") ? " A deal that could turn into shares is not counted in it." : ""}`,
      bars: null,
    };
  }
  return { short: base, why: [base, f.detail && docName(f.detail)].filter(Boolean).join(" "), bars: null };
}

const LIMITS: [RegExp, (m: RegExpExecArray) => string][] = [
  [/^Coverage gap: (.+)\.$/, (m) => `No document was found about this part: ${m[1]}.`],
  [/^Pipeline, forecasts/, () => "Forecasts and letters of intent are not counted as revenue."],
  [/^Observed through (\S+?);/, (m) => `The figures stop at ${formatPeriod(m[1])}. Nothing later was supplied.`],
  [/^Growth metric is not specified/, () => "The claim doesn't say what is growing. It was compared with monthly revenue."],
  [/^Percentages are as entered/, () => "The percentages are used exactly as the company wrote them."],
  [/^Outstanding instruments exist/, () => "A deal that could turn into shares may change who owns what."],
  [/^Letters of intent are not executed/, () => "Letters of intent don't count as signed contracts."],
  [/^(\d+) listed agreement\(s\) not supplied/, (m) => `${count(Number(m[1]), "listed agreement was", "listed agreements were")} not supplied, so ${m[1] === "1" ? "it" : "they"} couldn't be checked.`],
  [/^Source document absent/, () => "The file may exist but not have been uploaded."],
  [/^Documents show public promotion/, () => "The documents suggest the offer was public, or that investors were not checked."],
  [/^No independent document states/, () => "Only the company's own claim mentions this."],
];
export function plainLimit(text: string): string {
  for (const [re, say] of LIMITS) {
    const m = re.exec(text);
    if (m) return say(m);
  }
  const s = docName(text);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// ---- issues --------------------------------------------------------------------------------------
interface RuleWords { title: string; lead?: string; matters: string; ask: string }
const RULES: Record<string, RuleWords> = {
  MATERIAL_ARR_GAP: { title: "Revenue doesn't match the claim", lead: "revenue in the documents is well off what the company claims", matters: "The price of the deal is usually based on this number.", ask: "Can you show how you get to the claimed figure, customer by customer?" },
  INVALID_CAP_TOTAL: { title: "Ownership doesn't add up to 100%", lead: "the ownership table doesn't add up to 100%", matters: "You can't tell what share you would be buying until this is fixed.", ask: "Please send a corrected ownership table that adds up to 100%." },
  MATERIAL_IP_ASSIGNMENT_GAP: { title: "The company may not own some of its own work", lead: "the company may not own some of its own work", matters: "Without a signed agreement, the person who made the work may still own it.", ask: "Will this person sign an agreement giving their work to the company before the deal closes?" },
  CONTRADICTED_EXECUTION_COUNT: { title: "Fewer signed contracts than claimed", lead: "fewer signed contracts were found than the company claims", matters: "Signed contracts are what make future revenue dependable.", ask: "Please send the fully signed copy of every contract you counted." },
  MISSING_REQUIRED_DOCUMENT: { title: "A document is missing", matters: "Claims that depend on this document can't be checked without it.", ask: "Please send this document." },
  INCOMPLETE_DOCUMENT: { title: "A document may have pages missing", matters: "Something important could be on the pages you don't have.", ask: "Please send the complete document, or confirm that the page count in the list is wrong." },
  ARR_BASIS_INCOMPATIBLE: { title: "The revenue figures can't be compared", matters: "The claim can't be confirmed until both figures use the same currency and period.", ask: "Which currency and period does the claimed figure use?" },
  SHARE_COUNT_MISMATCH: { title: "The share numbers don't match", matters: "Some shares may be unaccounted for, or counted twice.", ask: "How many shares exist in total, and who holds each one?" },
  OUTSTANDING_INSTRUMENT: { title: "An investor deal could turn into shares", matters: "When it does, everyone else will own a smaller share, including you.", ask: "What are the terms, and who holds it?" },
  RUNWAY_BELOW_THRESHOLD: { title: "Cash is running low", matters: "The company may need new money soon, whatever you decide.", ask: "How long will the cash last, and what happens if this round is late?" },
  UNSIGNED_EXECUTION_BLOCK: { title: "An agreement isn't signed by everyone", matters: "An agreement that one side hasn't signed may not hold.", ask: "Is there a copy signed by both sides?" },
  NON_BINDING_AGREEMENT: { title: "An agreement isn't binding", matters: "The other side can walk away, so it shouldn't be counted as a contract.", ask: "Has this turned into a signed contract?" },
  SAME_COUNTERPARTY: { title: "Several agreements are with the same company", matters: "There may be fewer separate customers than it looks.", ask: "Are these separate deals, or one deal counted more than once?" },
  GROWTH_CLAIM_UNSUPPORTED: { title: "Growth is slower than claimed", matters: "Forecasts built on the claimed growth would be too high.", ask: "Which figure is growing at the claimed rate, and over what period?" },
  FUNDRAISING_REVIEW: { title: "How they are raising money needs a legal check", matters: "There are rules about who can be offered an investment, and how it is advertised.", ask: "Who was this offer shown to, and how did you check that they are allowed to invest?" },
  PERIOD_BEFORE_INCORPORATION: { title: "Some revenue is from before the company existed", matters: "That revenue may belong to a different business or person.", ask: "Who earned this revenue before the company was set up?" },
  PEP_OR_UBO_INDICATOR: { title: "Someone needs a background check", matters: "You need to know who you are really dealing with. This is a prompt to check, not proof of wrongdoing.", ask: "Who are the real owners, and has each person been checked?" },
  THIRD_PARTY_PAYMENT: { title: "Someone else may be paying the bills", matters: "Payments from an outside party can hide who the real customer is.", ask: "Who is paying, and why isn't the customer paying directly?" },
  NEGATIVE_NET_ASSETS: { title: "The company owes more than it owns", matters: "Part of your money may go to old debts.", ask: "What are the debts, and when are they due?" },
  INVALID_CITATION: { title: "Some of the AI's quotes were rejected", matters: "They didn't match the documents, so they were not used. The results rest on the quotes that did match.", ask: "Nothing to ask the company. Spot-check a few quotes yourself before you agree." },
  INCOMPLETE_COVERAGE: { title: "Some proof for a claim is missing", matters: "Part of this claim has nothing behind it yet.", ask: "Can you send a document that shows this?" },
  UNVERIFIED_CLAIM: { title: "A claim can't be checked", matters: "This doesn't mean the claim is false. There just isn't enough proof either way.", ask: "Can you send a document that shows this?" },
  STAGE_FAILED: { title: "Part of the check failed", matters: "There may be problems it never found.", ask: "Nothing to ask the company. Run the check again." },
  BUDGET_EXHAUSTED: { title: "The check stopped at its limit", matters: "There may be problems it never found.", ask: "Nothing to ask the company. Run the check again." },
  EMPTY_CLAIM_SET: { title: "No claims were found", matters: "There was nothing to check against the documents.", ask: "Please send the document that sets out your claims." },
  UNREADABLE_PAGE: { title: "A page couldn't be read", matters: "It may be a scan. Anything on it was not checked.", ask: "Can you send a copy with text that can be selected?" },
  UNCERTAIN_REDACTION: { title: "Some text was held back from the AI", matters: "It might contain personal details, so the AI never saw it.", ask: "Nothing to ask the company. Read the documents yourself for anything important." },
  PRIOR_EMPLOYER_RIGHTS: { title: "A past employer may have a claim on the work", matters: "If the work began at another job, that employer may own part of it.", ask: "When did the work begin, and has the past employer given up any rights to it?" },
  CONFLICTING_EVIDENCE: { title: "Two documents disagree", matters: "You can't rely on either figure until you know which one is right.", ask: "Which document is correct, and why is the other one different?" },
  INVALID_CLAIM_EXTRACTION: { title: "A claim couldn't be read properly", matters: "One of the company's claims may not have been checked.", ask: "Nothing to ask the company. Compare the list of claims with the original document." },
  INCOMPLETE_ANALYSIS: { title: "The check didn't finish", matters: "There may be problems it never found.", ask: "Nothing to ask the company. Run the check again." },
  CHECKS_NOT_RUN: { title: "Some checks didn't run", matters: "There may be problems they would have found.", ask: "Nothing to ask the company. Run the check again." },
};
/** Rules that only say proof is lacking come last, so an issue is named after what was actually found. */
const VAGUE = ["UNVERIFIED_CLAIM", "INCOMPLETE_COVERAGE"];
export const isBlocking = (run: Run, code: string) => !!run.gate_detail?.rules.some((r) => r.rule_id === code && r.blocking);

export interface Issue { title: string; short: string; found: string; matters: string; ask: string; also: string[]; codes: string[] }

/** Reads "DOC09 (1 of 3), ..." and, in older checks, "DOC09 has 1 page(s) but the inventory lists 3". */
const shortDocuments = (title: string) =>
  [...title.matchAll(/DOCX?(\d+[a-z]?) (?:\((\d+) of (\d+)\)|has (\d+) page\(s\) but the inventory lists (\d+))/g)].map((m) => ({
    id: m[1]!, supplied: Number(m[2] ?? m[4]), listed: Number(m[3] ?? m[5]),
  }));

export function issueWords(r: Review, f: Finding | undefined, d: RunDetail, titles: Map<string, string>): Issue {
  const rank = (c: string) => (isBlocking(d.run, c) ? 0 : VAGUE.includes(c) ? 2 : 1);
  const codes = [...(f?.rule_ids.length ? f.rule_ids : r.rule_ids)].sort((a, b) => rank(a) - rank(b));
  const code = codes[0] ?? "";
  const w = RULES[code];
  const claim = f?.kind === "CLAIM" ? claimWords(f, d.run) : null;
  const o = (f?.observed ?? {}) as Record<string, unknown>;
  const run = r.title.startsWith(`${code}:`) ? r.title.slice(code.length + 1).trim() : r.title;
  let title = w?.title ?? (claim ? (f?.verdict === "PARTIALLY_SUPPORTED" ? "A claim is only partly true" : "A claim needs a closer look") : docName(r.title));
  let found = claim?.why ?? (f ? [docName(f.title), f.detail && docName(f.detail)].filter(Boolean).join(". ").replace(/\.\. /g, ". ") : run);
  let short = claim?.short ?? "";
  if (code === "MISSING_REQUIRED_DOCUMENT") {
    const id = /Document (\S+) listed/.exec(f?.title ?? "")?.[1];
    const name = (id && titles.get(id)) || (id ? `document ${id}` : "a document");
    title = `Missing document: ${name}`;
    short = "The company listed it but didn't send it.";
    found = `${name.charAt(0).toUpperCase()}${name.slice(1)} is on the company's own list${id ? ` as document ${id}` : ""}, but the file was not supplied.`;
  } else if (code === "INCOMPLETE_DOCUMENT") {
    const documents = f ? shortDocuments(f.title) : [];
    short = documents.map((x) => `Document ${x.id} has ${count(x.supplied, "page", "pages")} but the company's list says ${x.listed}.`).join(" ");
    found = `${short} Pages may be missing.`.trim();
  } else if (code === "MATERIAL_ARR_GAP") {
    const less = claim?.bars && claim.bars.share < 1;
    if (less) title = "Revenue is much lower than claimed";
  } else if (code === "INVALID_CAP_TOTAL") {
    short = `The holdings add up to ${pct(o.register_total_pct)}, not 100%.`;
    found = claim?.bars === null && o.founder_pct_as_entered && f?.kind === "CLAIM" ? claim.why : `${short} The table can't be relied on until it is corrected.`;
  } else if (code === "RUNWAY_BELOW_THRESHOLD") {
    const months = f?.calculations.find((c) => c.operation === "runway")?.result;
    short = months ? `There is enough for about ${Number(months).toLocaleString("en-AU", { maximumFractionDigits: 1 })} months.` : "";
    found = `${short} This is the cash in the bank divided by what the company spends each month.`.trim();
  } else if (code === "NEGATIVE_NET_ASSETS") {
    short = `Net assets are ${plainMoney(o.amount, o.currency)}.`;
    found = `The balance sheet shows ${plainMoney(o.amount, o.currency)} once debts are taken away.`;
  } else if (code === "MATERIAL_IP_ASSIGNMENT_GAP") {
    short = "Someone important hasn't signed over their work.";
    found = "The documents say that a key contributor has not signed an agreement giving their work to the company.";
  } else if (code === "PRIOR_EMPLOYER_RIGHTS") {
    short = "Some work may have started at another job.";
    found = "The documents mention that a contributor's past employer, or work done there, may be involved.";
  } else if (code === "UNSIGNED_EXECUTION_BLOCK") {
    const ref = f ? /^(DOCX?\w+)/.exec(f.title)?.[1] : null;
    short = ref ? `A signature is missing in ${docName(ref)}.` : "A signature is missing.";
    found = `${short}${/describes it as signed/.test(f?.detail ?? "") ? " Yet the company describes it as signed." : ""}`;
  } else if (code === "NON_BINDING_AGREEMENT") {
    const ref = f ? /^(DOCX?\w+)/.exec(f.title)?.[1] : null;
    short = found = `${ref ? docName(ref).replace(/^d/, "D") : "The agreement"} says it is not binding.`;
  } else if (code === "SAME_COUNTERPARTY") {
    const refs = /\((.+)\)$/.exec(f?.title ?? "")?.[1];
    short = refs ? `They are ${docName(refs).replace(/, ([^,]+)$/, " and $1")}.` : "";
    found = short || found;
  } else if (code === "FUNDRAISING_REVIEW") {
    short = "The offer looks public, or investors weren't checked.";
    found = "The documents suggest that the offer was promoted to the public, or that investors were not checked first. This is not a finding that anyone broke the law.";
  } else if (code === "PEP_OR_UBO_INDICATOR") {
    short = "A politically exposed person, or an owner who isn't confirmed.";
    found = "The documents point to a politically exposed person, or to an owner whose identity has not been confirmed.";
  } else if (code === "THIRD_PARTY_PAYMENT") {
    short = found = "The documents mention payments made by someone other than the customer.";
  } else if (code === "PERIOD_BEFORE_INCORPORATION") {
    const fy = /^(FY\d{4})/.exec(f?.title ?? "")?.[1];
    short = fy ? `${fy} began before the company was set up.` : "";
    found = `The accounts report revenue${fy ? ` for ${fy}` : ""}, a period that began before the company was set up.`;
  } else if (code === "INVALID_CITATION") {
    const n = d.run.invalid_citations?.length ?? 0;
    short = `${count(n, "quote", "quotes")} didn't match the documents and ${n === 1 ? "was" : "were"} not used.`;
    found = short;
  } else if (VAGUE.includes(code) && f?.statement) {
    title = `Can't be fully checked: ${quoted(f.statement)}`;
  }
  return {
    title, short: short || (claim ? "" : found.split(/(?<=\.) /)[0]!), found,
    matters: w?.matters ?? "Part of this claim is not backed up by the documents.", ask: w?.ask ?? "Can you send a document that shows this?",
    also: codes.slice(1).filter((c) => !VAGUE.includes(c)).map((c) => RULES[c]?.title ?? humanise(c)), codes,
  };
}

// ---- the answer at the top -----------------------------------------------------------------------
export function answer(d: RunDetail): { kind: ResultKind; title: string; text: string } {
  const { run } = d;
  const kind = resultKind(run.status, run.gate);
  const claims = d.findings.filter((f) => f.kind === "CLAIM");
  const ok = claims.filter((f) => f.verdict === "SUPPORTED").length;
  const tally = claims.length ? `Out of ${count(claims.length, "claim", "claims")}, ${ok === 0 ? "none are" : ok === 1 ? "1 is" : `${ok} are`} fully backed up by documents.` : "No claims were found to check.";
  const open = d.reviews.filter((r) => r.status === "OPEN").length;
  let text: string;
  if (kind === "FAIL") {
    const leads = [...new Set((run.gate_detail?.blocking_rules ?? []).map((c) => RULES[c]?.lead).filter((x): x is string => !!x))];
    const first = leads.slice(0, 2).join(", and ");
    const more = leads.length - 2;
    text = `${first ? `${first.charAt(0).toUpperCase()}${first.slice(1)}.` : "At least one serious rule was broken."}${more > 0 ? ` There ${more === 1 ? "is 1 more serious problem" : `are ${more} more serious problems`}.` : ""} ${tally}`;
  } else if (kind === "PASS") text = `Every check passed. ${tally}`;
  else if (kind === "UNFINISHED") text = `It stopped early, so there may be problems it never found. ${tally}`;
  else text = `Nothing serious enough to fail the check was found${open ? `, but ${count(open, "issue needs", "issues need")} your answer` : ""}. ${tally}`;
  return { kind, title: RESULT_TEXT[kind], text };
}
