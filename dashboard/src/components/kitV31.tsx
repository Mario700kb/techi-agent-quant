// The remaining parts of the approved design (Figma V3.1): tabs in a card's header, a segmented choice, the summary row, lists and value pairs.
import { useId, type ReactNode } from "react";
import { useT, useTr } from "../lib/i18n";
import { cx, StatusDot } from "./ui";

/** A segmented choice (32 px). */
export function Seg<K extends string>({ options, value, onChange, label }: { options: ReadonlyArray<readonly [K, string, ReactNode?]>; value: K; onChange: (k: K) => void; label: string }) {
  const t = useT();
  return (
    <div className="inline-flex h-8 max-w-full overflow-x-auto rounded-lg border border-line bg-surface-2 p-0.5 [scrollbar-width:none] max-sm:h-11" role="group" aria-label={t(label)}>
      {options.map(([k, l, count]) => (
        <button key={k} type="button" aria-pressed={value === k} onClick={() => onChange(k)}
          className={cx("whitespace-nowrap rounded-md px-3 text-[13px] font-medium", value === k ? "bg-surface text-ink ring-1 ring-inset ring-line" : "text-ink-3 hover:text-ink")}>{t(l)}{count ? " " : null}{count}</button>
      ))}
    </div>
  );
}

export interface CardTab<K extends string> { id: K; label: string; count?: number | null }

/** A card whose header holds tabs (48 px, coral underline). Only the open tab's content exists. */
export function TabCard<K extends string>({ title, meta, tabs, value, onChange, children }: { title: string; meta?: string; tabs: ReadonlyArray<CardTab<K>>; value: K; onChange: (k: K) => void; children: ReactNode }) {
  const t = useT();
  const id = useId();
  const move = (event: React.KeyboardEvent, index: number) => {
    const last = tabs.length - 1;
    const next = event.key === "ArrowRight" ? (index === last ? 0 : index + 1) : event.key === "ArrowLeft" ? (index === 0 ? last : index - 1) : event.key === "Home" ? 0 : event.key === "End" ? last : null;
    if (next === null) return;
    event.preventDefault();
    onChange(tabs[next]!.id);
    document.getElementById(`${id}-${tabs[next]!.id}`)?.focus();
  };
  return (
    <section className="min-w-0 rounded-xl border border-line bg-surface">
      <header className="flex min-h-16 flex-wrap items-center justify-between gap-x-4 border-b border-line px-4 py-2">
        <div><h2 className="text-[15px] font-semibold leading-5 text-ink">{t(title)}</h2>{meta && <p className="text-xs text-ink-3">{t(meta)}</p>}</div>
        <div role="tablist" aria-label={t(title)} className="flex max-w-full gap-1 overflow-x-auto [scrollbar-width:none]">
          {tabs.map((tab, i) => (
            <button key={tab.id} id={`${id}-${tab.id}`} type="button" role="tab" aria-selected={value === tab.id} aria-controls={`${id}-panel`} tabIndex={value === tab.id ? 0 : -1}
              onClick={() => onChange(tab.id)} onKeyDown={(e) => move(e, i)}
              className={cx("inline-flex h-12 items-center gap-2 whitespace-nowrap px-3 text-sm font-medium", value === tab.id ? "text-ink shadow-[inset_0_-2px_0_var(--action)]" : "text-ink-3 hover:text-ink")}>
              {t(tab.label)}{tab.count !== undefined && tab.count !== null && <span className="num rounded-full bg-surface-2 px-2 text-xs leading-5 text-ink-3">{tab.count}</span>}
            </button>
          ))}
        </div>
      </header>
      <div id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${value}`}>{children}</div>
    </section>
  );
}

export interface SumItem { label: string; value: ReactNode; hint?: ReactNode; unit?: string }
const COLS: Record<number, string> = { 5: "lg:grid-cols-5", 6: "lg:grid-cols-6" };
/** The figures of an engine under its name (22 px). */
export function SumRow({ items }: { items: SumItem[] }) {
  const tr = useTr();
  return (
    <dl className={cx("grid grid-cols-2 overflow-hidden rounded-b-xl border-t border-line sm:grid-cols-3", COLS[items.length])}>
      {items.map((x, i) => (
        <div key={x.label} className={cx("min-w-0 border-line px-4 py-3 max-lg:border-b max-lg:border-r lg:max-xl:px-3", i < items.length - 1 && "lg:border-r")}>
          <dt className="truncate text-xs text-ink-3">{tr(x.label)}</dt>
          <dd className="num whitespace-nowrap text-[22px] font-semibold leading-7 text-ink lg:max-xl:text-lg">{x.value}{x.unit && x.value !== "—" && <small className="ml-1 text-xs font-medium text-ink-3">{x.unit}</small>}</dd>
          <dd className="mt-1.5 truncate text-xs text-ink-3">{x.value === "—" || !x.hint ? " " : tr(x.hint)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The facts beside an engine's name: a small label over its value. */
export function Facts({ items }: { items: Array<[string, ReactNode]> }) {
  const t = useT();
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-2 text-[13px]">
      {items.map(([label, value]) => <div key={label} className="min-w-0"><dt className="text-xs text-ink-3">{t(label)}</dt><dd className="whitespace-nowrap font-medium text-ink">{value}</dd></div>)}
    </dl>
  );
}

/** Label left, value right (13 px), no lines. */
export function Pairs({ items, className }: { items: Array<[ReactNode, ReactNode]>; className?: string }) {
  const tr = useTr();
  return <dl className={cx("grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-2 text-[13px]", className)}>{items.map(([k, v], i) => [<dt key={`k${i}`} className="text-ink-3">{tr(k)}</dt>, <dd key={`v${i}`} className="num text-right text-ink">{tr(v)}</dd>])}</dl>;
}

export type SourceState = "live" | "stale" | "closed" | "unavailable" | "idle";
/** The state of a source in words and shape (§5 of the design system). */
export function StateWord({ state, age }: { state: SourceState; age?: string | null }) {
  const t = useT();
  const base = "inline-flex items-center gap-2 whitespace-nowrap text-sm";
  const ring = (cls: string) => <i className={cx("size-2 shrink-0 rounded-full border-[1.5px]", cls)} aria-hidden />;
  if (state === "live") return <span className={cx(base, "text-ink")}><StatusDot tone="ok" />{t("Live data")}</span>;
  if (state === "stale") return <span className={cx(base, "text-amber-400")}><StatusDot tone="warn" />{t("Stale")}{age ? ` · ${age}` : ""}</span>;
  if (state === "closed") return <span className={cx(base, "text-ink-3")}>{ring("border-dotted border-ink-3")}{t("Market closed")}</span>;
  if (state === "unavailable") return <span className={cx(base, "text-rose-400")}>{ring("border-dashed border-rose-400")}{t("Unavailable")}</span>;
  return <span className={cx(base, "text-ink-3")}>{ring("border-ink-3")}{t("Inactive")}</span>;
}
/** From the connection and the freshness the server reports for one terminal's XAUUSD quote. */
export function sourceState(connection: string | null | undefined, freshness: string | null | undefined): SourceState {
  if (connection !== "connected") return "unavailable";
  return freshness === "fresh" ? "live" : freshness === "market_closed" ? "closed" : freshness === "stale" ? "stale" : "unavailable";
}

/** A mode in capitals (EXPERIMENTAL, NOT AI, DEMO). */
export const Code = ({ children, scalping = false }: { children: string; scalping?: boolean }) => {
  const t = useT();
  return <span className={cx("inline-flex h-6 items-center whitespace-nowrap rounded-md border bg-surface-2 px-2 text-[11px] font-semibold tracking-[0.03em]", scalping ? "border-scalping/45 text-scalping" : "border-line text-ink-3")}>{t(children)}</span>;
};
/** The outlined tag of a required action. */
export const TagRequired = ({ children }: { children: string }) => <span className="inline-flex h-6 items-center whitespace-nowrap rounded-full px-3 text-xs font-medium text-ink ring-1 ring-inset ring-field">{children}</span>;

/** One setting: its name, its value or control, and what can be done with it (220 px, rest, button). */
export function FieldRow({ label, action, children, htmlFor }: { label: ReactNode; action?: ReactNode; children: ReactNode; htmlFor?: string }) {
  const tr = useTr();
  const name = tr(label);
  return (
    <div className="grid items-center gap-x-4 gap-y-2 border-b border-line py-3 text-[13px] last:border-b-0 sm:grid-cols-[220px_minmax(0,1fr)_auto]">
      {htmlFor ? <label htmlFor={htmlFor} className="text-ink-3">{name}</label> : <span className="text-ink-3">{name}</span>}
      <div className="min-w-0 text-ink">{children}</div>
      <div className="flex flex-wrap justify-end gap-2 empty:hidden">{action}</div>
    </div>
  );
}
