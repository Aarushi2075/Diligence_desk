import { useEffect, useState } from "react";

/**
 * Polling interval for an in-flight run: 3 s, backing off to at most 15 s after failures, and `false`
 * (stop) when the run is terminal or the tab is hidden. TanStack Query uses the value as refetchInterval.
 */
export const BASE_INTERVAL = 3000;
export const MAX_INTERVAL = 15000;

export function nextInterval(active: boolean, hidden: boolean, failures: number): number | false {
  if (!active || hidden) return false;
  return Math.min(BASE_INTERVAL * 2 ** Math.max(0, failures), MAX_INTERVAL);
}

export function useDocumentHidden(): boolean {
  const [hidden, setHidden] = useState(() => typeof document !== "undefined" && document.visibilityState === "hidden");
  useEffect(() => {
    const on = () => setHidden(document.visibilityState === "hidden");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return hidden;
}

export function usePollingInterval(active: boolean, failures: number): number | false {
  const hidden = useDocumentHidden();
  return nextInterval(active, hidden, failures);
}

export const TERMINAL = new Set(["COMPLETE", "INCOMPLETE", "FAILED"]);
