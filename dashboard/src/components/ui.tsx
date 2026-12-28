import { AlertTriangle, ChevronRight, Inbox, Loader2, Lock, RefreshCw } from "lucide-react";
import { useDensity } from "../lib/tableView";
import { Children, createContext, useContext, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { DASH, formatPercent, formatTimestamp, localZoneName, relativeTime, titleCase } from "../lib/format";
import { actionTone, usePreferences } from "../lib/preferences";
import { localizeRelative, useLanguage, useT, useTr } from "../lib/i18n";
import { DOT_CLASSES, FRESHNESS, originStyle, readinessStyle, statusStyle, TONE_CLASSES, type Tone } from "../lib/status";

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

// --------------------------------------------------------------------------- layout primitives
export function Card({ title, subtitle, actions, children, className, padded = true }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  padded?: boolean;
}) {
  const tr = useTr();
  return (
    <section className={cx("min-w-0 rounded-xl border border-line bg-surface", className)}>
      {(title || actions) && (
        <header className="flex min-h-14 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-2">
          <div className="min-w-0">
            {title && <h2 className="truncate text-[15px] font-semibold text-ink">{tr(title)}</h2>}
            {subtitle && <p className="text-xs text-ink-3 [overflow-wrap:anywhere]">{tr(subtitle)}</p>}
          </div>
          {actions && <div className="flex min-w-0 flex-wrap items-center gap-2 sm:shrink-0">{actions}</div>}
        </header>
      )}
      <div className={padded ? "p-4" : undefined}>{children}</div>
    </section>
  );
}

/** What the header already says (the area, and its tab): a page title that repeats it stays for a screen reader only. */
export const PageTitles = createContext<readonly string[]>([]);

/** The header already shows the area, so the page's own title and its description are there for a screen reader; actions stay visible. */
export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  const tr = useTr();
  const shown = useContext(PageTitles).includes(title);
  return (
    <div className={cx("flex flex-wrap items-center justify-between gap-3", (!shown || Boolean(actions)) && "mb-4")}>
      <h1 className={shown ? "sr-only" : "text-[17px] font-semibold leading-6 text-ink"}>{tr(title)}</h1>
      {description && <p className="sr-only">{tr(description)}</p>}
      {actions && <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Grid({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx("grid gap-4", className)}>{children}</div>;
}

// --------------------------------------------------------------------------- badges
export function Badge({ tone = "neutral", children, title, className }: {
  tone?: Tone;
  children: ReactNode;
  title?: string;
  className?: string;
}) {
  const tr = useTr();
  return (
    <span
      title={title}
      className={cx(
        "inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 text-xs font-medium",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {tr(children)}
    </span>
  );
}

export function StatusDot({ tone }: { tone: Tone }) {
  return <span aria-hidden className={cx("inline-block size-2 rounded-full", DOT_CLASSES[tone])} />;
}

export function StatusPill({ state, label, title }: { state: string | null | undefined; label?: string; title?: string }) {
  const style = statusStyle(state);
  const t = useT();
  return (
    <Badge tone={style.tone} title={title}>
      <StatusDot tone={style.tone} />
      {t(label ?? style.label)}
    </Badge>
  );
}

export function OriginBadge({ origin }: { origin: string | null | undefined }) {
  const style = originStyle(origin);
  const t = useT();
  return (
    <Badge tone={style.tone} title={t("Data origin: {origin}", { origin: style.label })} className="font-mono">
      {style.label}
    </Badge>
  );
}

export function ActionBadge({ action }: { action: string | null | undefined }) {
  const { price_colors } = usePreferences();
  if (!action) return <span className="text-ink-3">{DASH}</span>;
  return <span className={cx("font-mono text-xs font-bold tracking-wider", actionTone(action, price_colors))}>{action}</span>;
}

/** The safe state, so it is neutral (V3.1 §2.3). */
export function ExecutionDisabledBadge() {
  const t = useT();
  return (
    <span title={t("Broker writes are locked in code. No order can be sent.")}
      className="inline-flex h-8 shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-line bg-surface px-3 text-[13px] text-ink max-sm:w-8 max-sm:justify-center max-sm:px-0">
      <Lock className="size-3.5 text-ink-3" aria-hidden />
      <span className="max-sm:sr-only">{t("Writes locked")}</span>
    </span>
  );
}

// --------------------------------------------------------------------------- values
export function Stat({ label, value, hint, tone, children }: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: Tone;
  children?: ReactNode;
}) {
  const tr = useTr();
  return (
    <div className="min-w-0">
      <div className="text-xs font-medium text-ink-3">{tr(label)}</div>
      <div className={cx("mt-1 text-lg font-semibold text-ink", tone && "num")}>{value}</div>
      {hint && <div className="mt-0.5 line-clamp-2 text-xs text-ink-3 [overflow-wrap:anywhere]">{tr(hint)}</div>}
      {children}
    </div>
  );
}

export function KeyValue({ items }: { items: Array<[ReactNode, ReactNode]> }) {
  const tr = useTr();
  return (
    <dl className="divide-y divide-line text-sm">
      {items.map(([key, value], index) => (
        <div key={index} className="flex items-start justify-between gap-4 py-2 first:pt-0 last:pb-0">
          <dt className="shrink-0 text-ink-3">{tr(key)}</dt>
          <dd className="min-w-0 text-right text-ink [overflow-wrap:anywhere]">{value ?? DASH}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Timestamp({ iso, relative = true }: { iso: string | null | undefined; relative?: boolean }) {
  const { timezone } = usePreferences();
  const language = useLanguage();
  const t = useT();
  if (!iso) return <span className="text-ink-3">{DASH}</span>;
  const absolute = formatTimestamp(iso, timezone);
  // The tooltip always carries both zones, so a reader never has to guess which one is shown.
  const both = t("{utc} · local {local} ({zone})", { utc: formatTimestamp(iso, "utc"), local: formatTimestamp(iso, "local"), zone: localZoneName() });
  return (
    <time dateTime={iso} title={both} className="whitespace-nowrap">
      {relative ? localizeRelative(language, relativeTime(iso)) : absolute}
    </time>
  );
}

export function ConfidenceBar({ value, basis }: { value: number | null | undefined; basis?: string }) {
  const t = useT();
  if (value === null || value === undefined) return <span className="text-ink-3">{DASH}</span>;
  const pct = Math.max(0, Math.min(1, value));
  const heuristic = basis === "simulated_heuristic";
  const title = heuristic
    ? t("Simulated heuristic {p}: not a model estimate, not calibrated", { p: formatPercent(pct) })
    : t("Self-reported confidence {p} (not a calibrated probability)", { p: formatPercent(pct) });
  return (
    <div className="flex items-center gap-2" title={title}>
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-surface-2" role="meter" aria-label={t(heuristic ? "Heuristic score" : "Confidence")} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={1}>
        <div className={cx("h-full rounded-full", heuristic ? "bg-field" : "bg-ink-2")} style={{ width: `${pct * 100}%` }} />
      </div>
      <span className="num text-xs text-ink-2">{formatPercent(pct)}</span>
      {heuristic && <span className="text-[10px] font-semibold uppercase tracking-wide text-ink-3"><HeuristicLabel /></span>}
    </div>
  );
}

function HeuristicLabel() {
  const t = useT();
  return <>{t("heuristic")}</>;
}

/** Marks anything produced by simulated agents. Never omitted for simulated results. */
export function SimulatedBadge({ title }: { title?: string }) {
  const t = useT();
  return (
    <Badge tone="warn" title={t(title ?? "Simulated agents (no AI provider). Not real AI analysis.")}>
      {"SIMULATED"}
    </Badge>
  );
}

/** Quote freshness. Only FRESH is a current price. */
export function FreshnessBadge({ freshness, detail }: { freshness: string | null | undefined; detail?: string | null }) {
  const style = FRESHNESS[freshness ?? "unavailable"] ?? { tone: "bad" as const, label: "UNAVAILABLE" };
  return <Badge tone={style.tone} title={detail ?? undefined}>{style.label}</Badge>;
}

export function ReadinessPill({ state, title }: { state: string | null | undefined; title?: string | null }) {
  const style = readinessStyle(state);
  const t = useT();
  return (
    <Badge tone={style.tone} title={title ?? undefined}>
      <StatusDot tone={style.tone} />
      {t(style.label)}
    </Badge>
  );
}

// --------------------------------------------------------------------------- states
export function EmptyState({ title, children, icon, action, compact }: {
  title: string;
  children?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}) {
  const tr = useTr();
  return (
    <div className={cx("flex flex-col items-center justify-center gap-2 px-4 text-center", compact ? "py-6" : "py-10")} role="status">
      {(icon || !compact) && <div className="grid size-9 place-items-center rounded-full bg-surface-2 text-ink-3">{icon ?? <Inbox className="size-4" aria-hidden />}</div>}
      <div className="text-sm font-medium text-ink">{tr(title)}</div>
      {children && <div className="max-w-md text-xs leading-relaxed text-ink-3 [overflow-wrap:anywhere]">{tr(children)}</div>}
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const t = useT();
  const message =
    error instanceof ApiError
      ? error.status === 0 || error.status >= 500
        ? "The API answered with an error."
        : `The API answered ${error.status}.`
      : "The API is not reachable. Is `uv run maq-api serve` running?";
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-8 text-center" role="alert">
      <AlertTriangle className="size-6 text-rose-500" aria-hidden />
      <div className="text-sm font-medium text-ink">{t("Could not load this data")}</div>
      <div className="max-w-md text-xs text-ink-3">{t(message)}</div>
      {onRetry && (
        <button type="button" onClick={onRetry} className="mt-1 inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-ink-2 hover:bg-surface-2">
          <RefreshCw className="size-3" aria-hidden /> {t("Retry")}
        </button>
      )}
    </div>
  );
}

/** What stands where rows are missing: still loading, could not be read, or truly none. A failed read is never "nothing there". */
export function NoRows({ reads, title, children }: { reads: Array<{ data: unknown; isError: boolean }>; title: string; children?: ReactNode }) {
  const t = useT();
  if (reads.some((r) => r.isError)) return <EmptyState compact title="Could not be read">{t("This is unknown, not empty. It is read again by itself.")}</EmptyState>;
  if (reads.some((r) => r.data === undefined)) return <Loading />;
  return <EmptyState compact title={title}>{children}</EmptyState>;
}

export function Loading({ label = "Loading" }: { label?: string }) {
  const t = useT();
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-sm text-ink-3" role="status" aria-live="polite">
      <Loader2 className="size-4 animate-spin" aria-hidden /> {t(label)}…
    </div>
  );
}

/** Render a query: loading, error, or the children with its data. */
export function QueryView<T>({ query, children, loading }: {
  query: { data: T | undefined; isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown };
  children: (data: T) => ReactNode;
  loading?: ReactNode;
}) {
  if (query.isError && query.data === undefined) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (query.data === undefined) return <>{loading ?? <Loading />}</>;
  return <>{children(query.data)}</>;
}

// --------------------------------------------------------------------------- table
export interface Column<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  className?: string;
  /** Allow this column to wrap (long text). Other columns stay on one line and the table scrolls. */
  wrap?: boolean;
  /** Hide below this breakpoint to keep small screens readable. */
  /** left out on tablets and laptops only; a phone scrolls the whole table sideways */
  hideBelow?: "xl" | "2xl";
}

const HIDE: Record<NonNullable<Column<unknown>["hideBelow"]>, string> = {
  xl: "sm:max-xl:hidden",
  "2xl": "sm:max-2xl:hidden",
};

export function DataTable<T>({ rows, columns, rowKey, empty, onRowClick, dense, sticky, selected, expand }: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  empty?: ReactNode;
  onRowClick?: (row: T) => void;
  dense?: boolean;
  /** Sticky header inside a height-limited scroll area (long configuration tables). */
  sticky?: boolean;
  /** Key of the highlighted (selected) row. */
  selected?: string | null;
  /** What a row opens to. */
  expand?: (row: T) => ReactNode;
}) {
  const [openRows, setOpenRows] = useState<ReadonlySet<string>>(new Set());
  const tr = useTr();
  const t = useT();
  const [density] = useDensity();
  const tight = dense || density === "compact";
  return (
    <div className={cx("max-w-full overflow-x-auto overscroll-x-contain [scrollbar-width:thin]", sticky && "max-h-[70vh] overflow-y-auto")} role="region" aria-label={t("Scrollable table")} tabIndex={0}>
      <table className="w-full min-w-full border-collapse text-sm">
        <thead>
          <tr className="sticky top-0 z-[1] border-b border-line bg-surface text-left text-xs text-ink-3">
            {expand && <th scope="col" className="w-12 pl-4"><span className="sr-only">{t("Details")}</span></th>}
            {columns.map((column) => (
              <th key={column.key} scope="col" className={cx("h-10 whitespace-nowrap px-4 font-medium", sticky && "sticky top-0 z-10 bg-surface shadow-[inset_0_-1px_0_var(--color-line)]", column.align === "right" && "text-right", column.align === "center" && "text-center", column.hideBelow && HIDE[column.hideBelow])}>
                {tr(column.header)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line text-[13px]">
          {rows.map((row) => { const key = rowKey(row); const isOpen = openRows.has(key); return [
            <tr
              key={key}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              onKeyDown={onRowClick ? (event) => {
                if (event.key === "Enter") onRowClick(row);
                else if (event.key === " " && event.target === event.currentTarget) { event.preventDefault(); onRowClick(row); } // Space must not scroll the page
              } : undefined}
              tabIndex={onRowClick ? 0 : undefined}
              aria-selected={selected !== undefined ? selected === rowKey(row) : undefined}
              className={cx(onRowClick && "cursor-pointer hover:bg-surface-2 focus:bg-surface-2 focus:outline-none",
                selected !== undefined && selected === rowKey(row) && "bg-surface-2 shadow-[inset_2px_0_0_var(--accent)]")}
            >
              {expand && <td className="w-12 pl-4"><button type="button" aria-expanded={isOpen} aria-label={t("Details")} onClick={(e) => { e.stopPropagation(); setOpenRows((o) => { const next = new Set(o); if (!next.delete(key)) next.add(key); return next; }); }}
                className="grid size-6 place-items-center rounded-md border border-line text-ink-3 hover:text-ink"><ChevronRight className={cx("size-3.5", isOpen && "rotate-90")} aria-hidden /></button></td>}
              {columns.map((column) => (
                <td key={column.key} className={cx("px-4 align-middle text-ink", column.wrap ? "min-w-[12rem] [overflow-wrap:anywhere]" : "whitespace-nowrap", tight ? "h-8 py-1" : "h-11 py-1.5", column.align === "right" && "text-right", column.align === "center" && "text-center", column.hideBelow && HIDE[column.hideBelow], column.className)}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>,
            expand && isOpen && <tr key={`${key}-more`} className="bg-surface-2"><td colSpan={columns.length + 1} className="px-4 pb-4 pt-3 text-ink-3">{expand(row)}</td></tr>,
          ]; })}
        </tbody>
      </table>
      {rows.length === 0 && (empty ?? <EmptyState compact title="Nothing recorded yet" />)}
    </div>
  );
}

export function Notice({ tone = "info", title, children }: { tone?: Tone; title: string; children?: ReactNode }) {
  const tr = useTr();
  return (
    <div className={cx("rounded-lg px-4 py-3 text-[13px] ring-1 ring-inset", TONE_CLASSES[tone])} role="note">
      <div className="font-semibold">{tr(title)}</div>
      {children && <div className="mt-0.5 opacity-90">{tr(children)}</div>}
    </div>
  );
}

export function Label({ text }: { text: string | null | undefined }) {
  return <>{titleCase(text)}</>;
}

// --------------------------------------------------------------------------- V2 components
/** A money value that is never shown without its source (DEMO / PAPER / ...). */
export function Money({ value, currency, origin, signed = false }: {
  value: number | null | undefined;
  currency?: string | null;
  origin: string;
  signed?: boolean;
}) {
  const text =
    value === null || value === undefined || !Number.isFinite(value)
      ? DASH
      : `${signed && value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  return (
    <span className="inline-flex flex-wrap items-baseline justify-end gap-1.5">
      <span className="num">{text}</span>
      {currency && value !== null && value !== undefined && <span className="text-xs text-ink-3">{currency}</span>}
      <OriginBadge origin={origin} />
    </span>
  );
}

/** Age of a value, turning amber when it is older than ``staleAfter`` seconds. */
export function Freshness({ ageSeconds, staleAfter, label = "updated" }: { ageSeconds: number | null | undefined; staleAfter: number; label?: string }) {
  const t = useT();
  if (ageSeconds === null || ageSeconds === undefined) return <Badge tone="neutral">{t("NO DATA")}</Badge>;
  const stale = ageSeconds > staleAfter;
  const text = ageSeconds < 60 ? `${Math.round(ageSeconds)}s` : ageSeconds < 3600 ? `${Math.round(ageSeconds / 60)}m` : `${Math.round(ageSeconds / 3600)}h`;
  return (
    <Badge tone={stale ? "warn" : "ok"} title={t(stale ? "{label} {age} ago (stale)" : "{label} {age} ago", { label: t(label), age: text })}>
      {t(stale ? "STALE" : "FRESH")} · {text}
    </Badge>
  );
}

/** One labelled status dimension, e.g. "Configured: yes". */
export function Dimension({ label, value, tone, title }: { label: string; value: string; tone: Tone; title?: string }) {
  const t = useT();
  return (
    <div className="flex min-w-0 items-center justify-between gap-2 rounded-md bg-surface-2 px-2 py-1" title={title}>
      <span className="text-[10px] font-medium uppercase tracking-wider text-ink-3">{t(label)}</span>
      <span className={cx("inline-flex items-center gap-1 text-[11px] font-semibold", TEXT_TONE[tone])}>
        <StatusDot tone={tone} />
        {t(value)}
      </span>
    </div>
  );
}

const TEXT_TONE: Record<Tone, string> = {
  ok: "text-emerald-600 dark:text-emerald-400",
  warn: "text-amber-600 dark:text-amber-300",
  bad: "text-rose-600 dark:text-rose-300",
  info: "text-ink",
  accent: "text-violet-600 dark:text-violet-300",
  neutral: "text-ink-2",
};

/** Used fraction of a limit (0..1+), e.g. today's loss against the daily loss limit. */
export function LimitGauge({ label, used, limitLabel, detail }: { label: string; used: number | null | undefined; limitLabel: string; detail?: ReactNode }) {
  const known = used !== null && used !== undefined && Number.isFinite(used);
  const pct = known ? Math.max(0, Math.min(1, used)) : 0;
  const tone: Tone = !known ? "neutral" : pct >= 1 ? "bad" : pct >= 0.8 ? "warn" : "ok";
  const t = useT();
  const tr = useTr();
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium text-ink-2">{t(label)}</span>
        <span className="num text-ink-3">{known ? t("{p}% of {limit}", { p: Math.round((used as number) * 100), limit: t(limitLabel) }) : `${t("unknown")} · ${t(limitLabel)}`}</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-surface-2" role="meter" aria-label={t(label)} aria-valuemin={0} aria-valuemax={1} aria-valuenow={known ? pct : undefined}>
        <div className={cx("h-full rounded-full", DOT_CLASSES[tone], !known && "opacity-0")} style={{ width: `${pct * 100}%` }} />
      </div>
      {detail && <div className="text-[11px] text-ink-3">{tr(detail)}</div>}
    </div>
  );
}

export function Timeline({ items, empty }: {
  items: Array<{ id: string | number; ts: string; tone: Tone; title: ReactNode; detail?: ReactNode }>;
  empty?: ReactNode;
}) {
  const t = useT();
  const tr = useTr();
  if (!items.length) return <>{empty ?? <EmptyState title="Nothing recorded yet" compact />}</>;
  return (
    <ol className="relative space-y-3 border-l border-line pl-4" aria-label={t("Timeline")}>
      {items.map((item) => (
        <li key={item.id} className="relative">
          <span className={cx("absolute -left-[21px] top-1.5 size-2.5 rounded-full ring-4 ring-surface", DOT_CLASSES[item.tone])} aria-hidden />
          <div className="text-xs text-ink-3"><Timestamp iso={item.ts} /></div>
          <div className="text-sm text-ink [overflow-wrap:anywhere]">{tr(item.title)}</div>
          {item.detail && <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{tr(item.detail)}</div>}
        </li>
      ))}
    </ol>
  );
}

export function Modal({ title, children, onClose, labelledBy = "modal-title" }: { title: string; children: ReactNode; onClose: () => void; labelledBy?: string }) {
  const t = useT();
  return (
    <div className="fixed inset-0 z-50 grid place-items-center p-4" role="dialog" aria-modal="true" aria-labelledby={labelledBy}>
      <button type="button" aria-label={t("Close dialog")} className="absolute inset-0 bg-black/60" onClick={onClose} />
      <div className="relative max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-xl border border-line bg-surface p-4 shadow-2xl sm:p-5">
        <h2 id={labelledBy} className="text-base font-semibold text-ink"><TitleText text={title} /></h2>
        <div className="mt-3">{children}</div>
      </div>
    </div>
  );
}

function TitleText({ text }: { text: string }) {
  const t = useT();
  return <>{t(text)}</>;
}

export function Button({ children, onClick, disabled, tone = "neutral", type = "button", title, label, size = "sm" }: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  tone?: "neutral" | "primary" | "danger";
  type?: "button" | "submit";
  title?: string;
  /** The accessible name, when the words on the button are not enough. */
  label?: string;
  /** lg: the 40 px controls of an engine. */
  size?: "sm" | "lg";
}) {
  const styles = {
    neutral: "border border-field bg-surface-2 text-ink hover:border-ink-3",
    primary: "bg-action text-on-action hover:bg-action-hover",
    danger: "bg-rose-500 text-on-bad shadow-[inset_0_0_0_1px_var(--on-bad)] hover:opacity-90",
  }[tone];
  const tr = useTr();
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title} aria-label={label}
      className={cx("inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg font-medium disabled:cursor-not-allowed", size === "lg" ? "min-h-10 px-4 text-sm max-sm:min-h-12" : "min-h-8 px-3 py-1 text-[13px] max-sm:min-h-11",
        disabled && tone === "danger" ? "border border-rose-500/55 bg-surface-2 text-ink-3" : cx(styles, "disabled:opacity-45"), tone === "danger" && "font-semibold")}>
      {Children.map(children, (c) => tr(c))}
    </button>
  );
}
