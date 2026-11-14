import { AlertTriangle, Inbox, Loader2, Lock, RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { ApiError } from "../api/client";
import { DASH, formatPercent, formatTimestamp, relativeTime, titleCase } from "../lib/format";
import { actionTone, usePreferences } from "../lib/preferences";
import { DOT_CLASSES, originStyle, statusStyle, TONE_CLASSES, type Tone } from "../lib/status";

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
  return (
    <section className={cx("rounded-xl border border-line bg-surface shadow-sm shadow-black/5", className)}>
      {(title || actions) && (
        <header className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
          <div className="min-w-0">
            {title && <h2 className="truncate text-sm font-semibold tracking-tight text-ink">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-ink-3">{subtitle}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={padded ? "p-4" : undefined}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-ink-3">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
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
  return (
    <span
      title={title}
      className={cx(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[11px] font-semibold tracking-wide ring-1 ring-inset",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function StatusDot({ tone }: { tone: Tone }) {
  return <span aria-hidden className={cx("inline-block size-2 rounded-full", DOT_CLASSES[tone])} />;
}

export function StatusPill({ state, label, title }: { state: string | null | undefined; label?: string; title?: string }) {
  const style = statusStyle(state);
  return (
    <Badge tone={style.tone} title={title}>
      <StatusDot tone={style.tone} />
      {label ?? style.label}
    </Badge>
  );
}

export function OriginBadge({ origin }: { origin: string | null | undefined }) {
  const style = originStyle(origin);
  return (
    <Badge tone={style.tone} title={`Data origin: ${style.label}`} className="font-mono">
      {style.label}
    </Badge>
  );
}

export function ActionBadge({ action }: { action: string | null | undefined }) {
  const { price_colors } = usePreferences();
  if (!action) return <span className="text-ink-3">{DASH}</span>;
  return <span className={cx("font-mono text-xs font-bold tracking-wider", actionTone(action, price_colors))}>{action}</span>;
}

export function ExecutionDisabledBadge({ compact = false }: { compact?: boolean }) {
  return (
    <Badge tone="bad" title="Phase 1: broker writes are locked in code. No order can be sent.">
      <Lock className="size-3" aria-hidden />
      {compact ? "EXECUTION DISABLED" : "TRADING EXECUTION: DISABLED"}
    </Badge>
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
  return (
    <div className="min-w-0">
      <div className="text-[11px] font-medium uppercase tracking-wider text-ink-3">{label}</div>
      <div className={cx("mt-1 text-lg font-semibold text-ink", tone && "num")}>{value}</div>
      {hint && <div className="mt-0.5 truncate text-xs text-ink-3">{hint}</div>}
      {children}
    </div>
  );
}

export function KeyValue({ items }: { items: Array<[ReactNode, ReactNode]> }) {
  return (
    <dl className="divide-y divide-line text-sm">
      {items.map(([key, value], index) => (
        <div key={index} className="flex items-start justify-between gap-4 py-2 first:pt-0 last:pb-0">
          <dt className="text-ink-3">{key}</dt>
          <dd className="min-w-0 text-right text-ink">{value ?? DASH}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Timestamp({ iso, relative = true }: { iso: string | null | undefined; relative?: boolean }) {
  const { timezone } = usePreferences();
  if (!iso) return <span className="text-ink-3">{DASH}</span>;
  const absolute = formatTimestamp(iso, timezone);
  return (
    <time dateTime={iso} title={absolute} className="whitespace-nowrap">
      {relative ? relativeTime(iso) : absolute}
    </time>
  );
}

export function ConfidenceBar({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="text-ink-3">{DASH}</span>;
  const pct = Math.max(0, Math.min(1, value));
  return (
    <div className="flex items-center gap-2" title={`Confidence ${formatPercent(pct)}`}>
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-surface-2" role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={1}>
        <div className="h-full rounded-full bg-accent" style={{ width: `${pct * 100}%` }} />
      </div>
      <span className="num text-xs text-ink-2">{formatPercent(pct)}</span>
    </div>
  );
}

// --------------------------------------------------------------------------- states
export function EmptyState({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-4 py-10 text-center" role="status">
      <div className="text-ink-3">{icon ?? <Inbox className="size-6" aria-hidden />}</div>
      <div className="text-sm font-medium text-ink-2">{title}</div>
      {children && <div className="max-w-md text-xs text-ink-3">{children}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message =
    error instanceof ApiError
      ? error.status === 0 || error.status >= 500
        ? "The API answered with an error."
        : `The API answered ${error.status}.`
      : "The API is not reachable. Is `uv run maq-api serve` running?";
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-8 text-center" role="alert">
      <AlertTriangle className="size-6 text-rose-500" aria-hidden />
      <div className="text-sm font-medium text-ink">Could not load this data</div>
      <div className="max-w-md text-xs text-ink-3">{message}</div>
      {onRetry && (
        <button type="button" onClick={onRetry} className="mt-1 inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-ink-2 hover:bg-surface-2">
          <RefreshCw className="size-3" aria-hidden /> Retry
        </button>
      )}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-sm text-ink-3" role="status" aria-live="polite">
      <Loader2 className="size-4 animate-spin" aria-hidden /> {label}…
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
}

export function DataTable<T>({ rows, columns, rowKey, empty, onRowClick, dense }: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  empty?: ReactNode;
  onRowClick?: (row: T) => void;
  dense?: boolean;
}) {
  if (rows.length === 0) return <>{empty ?? <EmptyState title="Nothing recorded yet" />}</>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-max border-collapse text-sm">
        <thead>
          <tr className="border-b border-line text-left text-[11px] uppercase tracking-wider text-ink-3">
            {columns.map((column) => (
              <th key={column.key} scope="col" className={cx("px-3 py-2 font-medium", column.align === "right" && "text-right", column.align === "center" && "text-center")}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr
              key={rowKey(row)}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              onKeyDown={onRowClick ? (event) => { if (event.key === "Enter") onRowClick(row); } : undefined}
              tabIndex={onRowClick ? 0 : undefined}
              className={cx(onRowClick && "cursor-pointer hover:bg-surface-2 focus:bg-surface-2 focus:outline-none")}
            >
              {columns.map((column) => (
                <td key={column.key} className={cx("px-3 align-middle text-ink-2", dense ? "py-1.5" : "py-2.5", column.align === "right" && "text-right", column.align === "center" && "text-center", column.className)}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Notice({ tone = "info", title, children }: { tone?: Tone; title: string; children?: ReactNode }) {
  return (
    <div className={cx("rounded-lg px-3 py-2 text-xs ring-1 ring-inset", TONE_CLASSES[tone])} role="note">
      <div className="font-semibold">{title}</div>
      {children && <div className="mt-0.5 opacity-90">{children}</div>}
    </div>
  );
}

export function Label({ text }: { text: string | null | undefined }) {
  return <>{titleCase(text)}</>;
}
