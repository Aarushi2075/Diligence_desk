import { CircleCheck, FileText, LoaderCircle, TriangleAlert } from "lucide-react";
import type { Activity, Run } from "../../api/types";
import { Ic } from "../../components/ui";
import { STAGES, activityLine } from "../../lib/plain";
import { humanise } from "../../lib/rules";
import { formatTime } from "../../lib/utils";

const ICON = { muted: CircleCheck, amber: TriangleAlert };

function ActivityItem({ a, titles, fresh }: { a: Activity; titles: Map<string, string>; fresh?: boolean }) {
  const l = activityLine(a, titles);
  return (
    <li className={fresh ? "new" : ""}>
      <Ic icon={l.tool === "model" ? FileText : ICON[l.tone]} className={`c-${l.tone}`} />
      <div>{l.text}{l.tool === "model" && <><br /><span className="sub">{l.where}</span></>}</div>
      <span className={`out st c-${l.tone}`}>{l.outcome}</span>
    </li>
  );
}

/** Newest first: what is running now, then finished steps and the tool and model calls inside them. */
export function LiveFeed({ run, titles, current, now, stalled }: { run: Run; titles: Map<string, string>; current: string | null; now: string; stalled: boolean }) {
  const entries = [
    ...(run.stages ?? []).filter((s) => s.name !== current).map((s) => ({ at: s.at, key: `s-${s.name}`, node: (
      <li key={`s-${s.name}`} className="stage new">
        <Ic icon={s.status === "DONE" ? CircleCheck : TriangleAlert} className={s.status === "DONE" ? "c-muted" : "c-red"} />
        <div>{STAGES[s.name]?.now ?? humanise(s.name)}</div>
        <span className={`out st ${s.status === "DONE" ? "c-muted" : "c-red"}`}>{s.status === "DONE" ? "Done" : "Didn't finish"}</span>
      </li>
    ) })),
    ...(run.activity ?? []).map((a, i) => ({ at: a.at, key: `a-${a.at}-${i}`, node: <ActivityItem key={`a-${a.at}-${i}`} a={a} titles={titles} fresh /> })),
  ].map((e, i) => ({ ...e, i })).sort((a, b) => b.at.localeCompare(a.at) || b.i - a.i);
  return (
    <ol className="feed">
      {current && (
        <li className="running">
          <Ic icon={LoaderCircle} spin={!stalled} className="c-blue" />
          <div>{now}</div>
          <span className="out st c-blue">{stalled ? "No update" : "Now"}</span>
        </li>
      )}
      {entries.map((e) => e.node)}
    </ol>
  );
}

export function ActivityLog({ run, titles }: { run: Run; titles: Map<string, string> }) {
  const items = run.activity ?? [];
  if (items.length === 0) return <p className="sub" style={{ marginTop: 12 }}>No activity was recorded.</p>;
  return (
    <>
      <p className="sub" style={{ marginTop: 12 }}>Oldest first. The log keeps the most recent calls; the last one was at {formatTime(items[items.length - 1]?.at)}.</p>
      <ol className="feed" style={{ maxWidth: 860 }}>{items.map((a, i) => <ActivityItem key={i} a={a} titles={titles} />)}</ol>
    </>
  );
}
