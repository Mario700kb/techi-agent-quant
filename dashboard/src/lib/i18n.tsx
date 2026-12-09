// Dashboard translations (2026-11-21). The English text is the key: a missing Albanian entry
// shows the English text, never an empty label. Trading terms (BUY, SELL, HOLD, DEMO, PAPER,
// EMA, SL/TP, P&L) and anything the server writes stay as they are.
// P2-04: the Albanian dictionary is loaded on demand (lib/i18nDictionary.ts); DictionaryGate holds the page until it is.
import { Loader2 } from "lucide-react";
import { Fragment, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { usePreferences } from "./preferences";
import { loadSq, sqDictionary, sqEntries, subscribeSq } from "./i18nDictionary";

export type Language = "en" | "sq";
export type Vars = Record<string, string | number>;

/** A key may carry a context suffix, "DISABLED@ai-account", when Albanian needs another form (gender,
 *  number) than the plain key. English always shows the text without the suffix; Albanian uses the
 *  context entry, else the plain key's entry, else the English text. */
const CONTEXT = /@[a-z][a-z0-9-]*$/;

export function translate(language: Language | undefined, text: string, vars?: Vars): string {
  const plain = text.replace(CONTEXT, "");
  const sq = language === "sq" ? sqEntries() : null;
  const base = sq ? sq[text] ?? sq[plain] ?? plain : plain;
  return vars ? base.replace(/\{(\w+)\}/g, (_, key: string) => String(vars[key] ?? `{${key}}`)) : base;
}

/** Holds the page while the dictionary of the language loads (English: never). The children stay mounted (their state
 * survives a switch to Albanian) but are not displayed until the Albanian chunk is there, so an Albanian operator never
 * sees English keys; if the chunk cannot be loaded, the English text is shown. */
export function DictionaryGate({ language, children }: { language: Language; children: ReactNode }) {
  const dictionary = useSyncExternalStore(subscribeSq, sqDictionary, sqDictionary);
  const [failed, setFailed] = useState(false);
  const missing = language === "sq" && dictionary === null;
  useEffect(() => {
    if (!missing) return;
    let live = true;
    setFailed(false);
    loadSq().catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [missing]);
  const waiting = missing && !failed;
  return (
    <>
      {waiting && (
        <div className="flex min-h-[50vh] items-center justify-center text-ink-3" role="status" aria-live="polite" aria-label="Loading" data-testid="dictionary-loading">
          <Loader2 className="size-5 animate-spin" aria-hidden />
        </div>
      )}
      <div style={{ display: waiting ? "none" : "contents" }}>{children}</div>
    </>
  );
}

export function useLanguage(): Language {
  // re-render the text of this component when the Albanian dictionary arrives (P2-04)
  useSyncExternalStore(subscribeSq, sqDictionary, sqDictionary);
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

/** Translates a sentence that embeds elements: <TN text="Run {cmd} on the host." nodes={{ cmd: <code>…</code> }} />.
 *  The English text with its {placeholders} is the key; each placeholder is replaced by its node
 *  (or by a string/number), so the translation may move the elements to where its grammar needs them. */
export function TN({ text, nodes }: { text: string; nodes: Record<string, ReactNode> }) {
  const t = useT();
  const parts = t(text).split(/\{(\w+)\}/);
  return (
    <>
      {parts.map((part, i) => (i % 2 === 0
        ? (part ? <Fragment key={i}>{part}</Fragment> : null)
        : <Fragment key={i}>{part in nodes ? nodes[part] : `{${part}}`}</Fragment>))}
    </>
  );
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
