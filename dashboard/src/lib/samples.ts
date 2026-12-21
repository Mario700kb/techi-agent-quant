// Values this browser tab has seen itself, for charts of a figure whose history the server does not keep. Real readings only: nothing is drawn
// between two of them that was not read, nothing from before the page was opened, and a reload starts again.
import { useEffect, useReducer } from "react";

const HOUR = 3_600_000;
const kept = new Map<string, Array<{ t: number; v: number }>>();

/** Records ``value`` under ``key`` whenever ``at`` (the time of the reading) moves on; returns the last hour of it. */
export function useSamples(key: string, value: number | null | undefined, at: string | null | undefined): Array<{ t: number; v: number }> {
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    if (value === null || value === undefined || !at) return;
    const t = Date.parse(at), old = kept.get(key) ?? [];
    if (!Number.isFinite(t) || (old.length && old.at(-1)!.t >= t)) return;
    kept.set(key, [...old.filter((p) => p.t >= t - HOUR), { t, v: value }]);
    redraw();
  }, [key, value, at]);
  return kept.get(key) ?? [];
}
