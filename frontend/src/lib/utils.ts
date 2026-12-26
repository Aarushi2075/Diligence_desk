export function formatAmount(amount: string | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined || amount === "") return "unknown";
  const n = Number(amount);
  const formatted = Number.isFinite(n) ? n.toLocaleString("en-AU", { maximumFractionDigits: 2 }) : amount;
  return currency ? `${currency} ${formatted}` : formatted;
}

/** The unit comes from the operation: percentages and months carry the claim's currency in the data but aren't money. */
export function calcResult(c: { operation: string; result: string; currency: string | null }): string {
  if (/pct/.test(c.operation)) return `${c.result}%`;
  if (c.operation === "runway") return `${c.result} months`;
  return formatAmount(c.result, c.currency);
}

export function formatCount(n: number | null | undefined): string {
  return n === null || n === undefined ? "unknown" : n.toLocaleString("en-AU");
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "unknown";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "unknown";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${formatDate(iso)}, ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** "2026-10" becomes "October 2026"; anything else is shown as given. */
export function formatPeriod(period: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})$/.exec(period ?? "");
  const name = m ? LONG[Number(m[2]) - 1] : undefined;
  return m && name ? `${name} ${m[1]}` : (period ?? "date unknown");
}

export function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID().replace(/-/g, "");
}
