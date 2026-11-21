// Dashboard translations (2026-11-21). The English text is the key: a missing Albanian entry
// shows the English text, never an empty label. Trading terms (BUY, SELL, HOLD, DEMO, PAPER,
// EMA, SL/TP, P&L) and anything the server writes stay as they are.
import type { ReactNode } from "react";
import { usePreferences } from "./preferences";
import { SQ } from "./i18n-sq";

export type Language = "en" | "sq";
export type Vars = Record<string, string | number>;

export function translate(language: Language | undefined, text: string, vars?: Vars): string {
  const base = language === "sq" ? SQ[text] ?? text : text;
  return vars ? base.replace(/\{(\w+)\}/g, (_, key: string) => String(vars[key] ?? `{${key}}`)) : base;
}

export function useLanguage(): Language {
  return usePreferences().language === "sq" ? "sq" : "en";
}

export function useT(): (text: string, vars?: Vars) => string {
  const language = useLanguage();
  return (text, vars) => translate(language, text, vars);
}

/** Translates a plain-text child: <T>Open signal details</T>. */
export function T({ children, vars }: { children: string; vars?: Vars }) {
  const t = useT();
  return <>{t(children, vars)}</>;
}

/** Translates a node when it is plain text; other nodes pass through unchanged. */
export function useTr(): (node: ReactNode) => ReactNode {
  const t = useT();
  return (node) => (typeof node === "string" ? t(node) : node);
}

/** "4h ago" / "in 5m" / "just now" in the chosen language. */
export function localizeRelative(language: Language, text: string): string {
  if (language !== "sq") return text;
  if (text === "just now") return "tani";
  if (text.endsWith(" ago")) return `para ${text.slice(0, -4)}`;
  if (text.startsWith("in ")) return `pas ${text.slice(3)}`;
  return text;
}
