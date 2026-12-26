import { Circle, CircleCheck, CircleX, Clock, LoaderCircle, WifiOff } from "lucide-react";
import { useEffect, useState } from "react";
import type { RunDetail } from "../../api/types";
import { Alert, Ic } from "../../components/ui";
import { PHASES, STAGES, STAGE_ORDER } from "../../lib/plain";
import { formatCount, formatElapsed } from "../../lib/utils";
import { LiveFeed } from "./feed";

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return now;
}

const ago = (ms: number) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 5 ? "Updated just now" : `Last update ${s} seconds ago`;
};

export function LiveRun({ d, titles, updatedAt, lost }: { d: RunDetail; titles: Map<string, string>; updatedAt: number; lost: boolean }) {
  const { run } = d;
  const now = useNow();
  const stages = new Map((run.stages ?? []).map((s) => [s.name, s]));
  const connection = lost && (
    <div style={{ marginBottom: 24 }}>
      <Alert tone="amber" icon={WifiOff} title="Connection lost. Trying again.">The check is still running. This page shows the last update it received.</Alert>
    </div>
  );
  if (run.status === "QUEUED" || stages.size === 0) {
    return (
      <main id="main" tabIndex={-1} className="page narrow">
        {connection}
        <div className="center" style={{ minHeight: 420 }} role="status">
          <Ic icon={Clock} size={28} />
          <h2>{run.status === "QUEUED" ? "Waiting to start" : "Starting"}</h2>
          <p style={{ maxWidth: "34em" }}>The check starts by itself. You can leave this page.</p>
        </div>
      </main>
    );
  }
  const running = STAGE_ORDER.filter((n) => stages.get(n)?.status === "RUNNING");
  const current = running[running.length - 1] ?? STAGE_ORDER.find((n) => !stages.has(n)) ?? "report";
  const { phase, now: nowText } = STAGES[current]!;
  const calls = run.activity ?? [];
  return (
    <main id="main" tabIndex={-1} className="page narrow">
      {connection}
      <h2 style={{ fontSize: 26 }}>Checking the company's claims</h2>
      <p style={{ margin: "6px 0 28px" }}>This can take a few minutes. Short pauses are normal. You can leave this page and come back.</p>
      <ol className="steps">
        {PHASES.map((name, i) => {
          const state = i < phase ? "done" : i === phase ? "on" : "wait";
          const failed = STAGE_ORDER.some((n) => STAGES[n]!.phase === i && ["FAILED", "BLOCKED"].includes(stages.get(n)?.status ?? ""));
          const tone = failed ? "c-red" : state === "done" ? "c-green" : state === "on" ? "c-blue" : "";
          return (
            <li key={name} className={`phase ${state}`} aria-current={state === "on" ? "step" : undefined}>
              <Ic icon={failed ? CircleX : state === "done" ? CircleCheck : state === "on" ? LoaderCircle : Circle} spin={state === "on" && !failed && !lost} className={tone} />
              <div>
                <h3>{name}</h3>
                {failed ? <p className="sub">Part of this didn't finish</p> : state === "on" && <p className="sub" aria-live="polite">{nowText}</p>}
              </div>
            </li>
          );
        })}
      </ol>
      <details className="more">
        <summary>Show every step as it happens</summary>
        <div className="quiet" style={{ padding: "4px 0 8px" }}>
          <span>Time so far <b>{formatElapsed(now - Date.parse(run.started_at ?? run.created_at))}</b></span>
          <span>Searches and documents opened <b>{formatCount(run.usage?.tool_calls ?? calls.filter((a) => a.kind === "tool").length)}</b></span>
          <span>AI calls <b>{formatCount(run.usage?.model_calls ?? calls.filter((a) => a.kind === "model").length)}</b></span>
          <span>{ago(now - updatedAt)}</span>
        </div>
        <LiveFeed run={run} titles={titles} current={current} now={nowText} stalled={lost} />
      </details>
    </main>
  );
}
