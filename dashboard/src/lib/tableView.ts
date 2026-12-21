// How the operator likes the tables (V3.1): the row height for every table and the hidden columns of each one. Kept in this browser only.
import { useSyncExternalStore } from "react";

export type Density = "comfortable" | "compact";
const DENSITY = "techi.table.density";
const HIDDEN = "techi.table.hidden.";
const listeners = new Set<() => void>();
const read = (key: string): string => {
  try {
    return window.localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
};
const write = (key: string, value: string) => {
  try {
    if (value) window.localStorage.setItem(key, value);
    else window.localStorage.removeItem(key);
  } catch {
    /* private mode: a convenience only */
  }
  listeners.forEach((f) => f());
};
const subscribe = (f: () => void) => {
  listeners.add(f);
  return () => void listeners.delete(f);
};
const useStored = (key: string) => useSyncExternalStore(subscribe, () => read(key));

export function useDensity(): [Density, (next: Density) => void] {
  return [useStored(DENSITY) === "compact" ? "compact" : "comfortable", (next) => write(DENSITY, next === "compact" ? next : "")];
}

export function useHiddenColumns(table: string): [string[], (next: string[]) => void] {
  const stored = useStored(HIDDEN + table);
  return [stored ? stored.split(",") : [], (next) => write(HIDDEN + table, next.join(","))];
}
