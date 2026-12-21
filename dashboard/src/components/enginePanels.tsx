// Small parts shared by the engine pages: the identity colours, the panel of one engine, its own window.
import { Icon } from "./icons";
import { type ReactNode } from "react";
import { useT } from "../lib/i18n";
import { cx } from "./ui";

export const LINK = "text-[13px] text-ink underline decoration-field underline-offset-2 hover:decoration-ink";
export type Engine = "intraday" | "scalping" | "crypto";
export const EDGE: Record<Engine, string> = { intraday: "border-t-intraday", scalping: "border-t-scalping", crypto: "border-t-field" };
export const SWATCH: Record<Engine, string> = { intraday: "bg-intraday", scalping: "bg-scalping", crypto: "bg-ink-3" };

/** One engine's charts in a window of its own, for a second monitor (V3.1 R1). The same address without the navigation. */
export function OwnWindow({ engine }: { engine: "intraday" | "scalping" }) {
  const t = useT();
  return (
    <a href={`/trading/${engine}?window=1`} target={`techi-${engine}`} className="inline-flex items-center gap-2 text-[13px] text-ink-3 hover:text-ink"
      onClick={(event) => { if (window.open(`/trading/${engine}?window=1`, `techi-${engine}`, "popup,width=1600,height=1000")) event.preventDefault(); }}>
      <Icon name="pop" />{t(engine === "scalping" ? "Open Scalping in its own window" : "Open Intraday in its own window")}
    </a>
  );
}

/** An engine's own panel: its colour is only the top edge (identity, never a state). */
export function EnginePanel({ engine, id, title, subtitle, state, actions, children }: { engine: Engine; id: string; title: string; subtitle?: ReactNode; state?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const t = useT();
  return (
    <section aria-labelledby={id} className={cx("min-w-0 rounded-xl border border-t-[3px] border-line bg-surface", EDGE[engine])}>
      <header className="flex min-h-14 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-2">
        <div className="min-w-0">
          <h2 id={id} className="text-[15px] font-semibold text-ink">{t(title)}</h2>
          {subtitle && <p className="flex flex-wrap gap-x-1.5 text-xs text-ink-3">{subtitle}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">{state}{actions}</div>
      </header>
      <div className="space-y-4 p-4">{children}</div>
    </section>
  );
}

const EVIDENCE: Record<string, [string, string]> = {
  reliable: ["Reliable", "bg-emerald-500"], recorded: ["Recorded", "bg-ink-3"], inconclusive: ["Inconclusive", "border-2 border-amber-400"],
  administrative: ["Administrative", "rounded-none border border-ink-3"], unknown: ["Unknown", "border border-ink-3"],
};
export function EvidenceMark({ evidence }: { evidence: string | null }) {
  const t = useT();
  const [label, mark] = EVIDENCE[evidence ?? "unknown"] ?? EVIDENCE.unknown!;
  return <span className="inline-flex items-center gap-2 whitespace-nowrap"><i className={cx("size-2.5 rounded-full", mark)} aria-hidden />{t(label)}</span>;
}

