// UI v3 building blocks shared by the pages: KPI tiles, the status ribbon, a side drawer,
// limit meters, stacked outcome bars and collapsible technical details.
import { ChevronRight, X } from "lucide-react";
import { Children, useEffect, useState, type ReactNode } from "react";
import { NavLink } from "react-router";
import { useT, useTr } from "../lib/i18n";
import { cx, OriginBadge } from "./ui";

export function KpiTile({ label, value, hint, origin, unit, className }: { label: string; value: ReactNode; hint?: ReactNode; origin?: string; unit?: string; className?: string }) {
  const tr = useTr();
  return (
    <section className={cx("min-w-0 rounded-lg bg-surface-2 p-3", className)}>
      <div className="flex items-center justify-between gap-2 text-xs leading-4 text-ink-3"><span className="truncate">{tr(label)}</span>{origin && <OriginBadge origin={origin} />}</div>
      <div className="num mt-1 truncate text-xl font-semibold leading-7 text-ink">{tr(value)}{unit && value !== "—" && <small className="ml-1 text-xs font-medium text-ink-3">{unit}</small>}</div>
      {hint && <div className="truncate text-xs leading-5 text-ink-3" title={typeof hint === "string" ? hint : undefined}>{tr(hint)}</div>}
    </section>
  );
}

export function KpiRow({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx("grid grid-cols-2 gap-2 lg:grid-cols-4", className)}>{children}</div>;
}

/** A row of labelled states (the first thing to read on a page). */
export function Ribbon({ items, label }: { items: Array<{ label: string; value: ReactNode; hint?: ReactNode }>; label: string }) {
  const tr = useTr();
  const t = useT();
  return (
    <section aria-label={t(label)} className="grid grid-cols-1 overflow-hidden rounded-xl border border-line bg-surface min-[480px]:grid-cols-2 lg:grid-cols-4">
      {items.map((item, i) => (
        <div key={item.label} className={cx("min-w-0 border-line p-3", i > 0 && "border-t min-[480px]:border-t-0", i % 2 === 1 && "min-[480px]:border-l", i >= 2 && "min-[480px]:border-t lg:border-t-0", i % 4 !== 0 && "lg:border-l")}>
          <div className="text-xs text-ink-3">{tr(item.label)}</div>
          <div className="mt-1">{tr(item.value)}</div>
          {item.hint && <div className="mt-1 truncate text-xs text-ink-3">{tr(item.hint)}</div>}
        </div>
      ))}
    </section>
  );
}

/** A right-hand panel on wide screens, a full-height sheet on phones. Escape or the backdrop closes it. */
export function Drawer({ title, subtitle, actions, onClose, children, label }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode; onClose: () => void; children: ReactNode; label: string }) {
  const tr = useTr();
  const t = useT();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label={t(label)}>
      <button type="button" aria-label={t("Close panel backdrop")} className="absolute inset-0 bg-black/55" onClick={onClose} />
      <aside className="absolute inset-y-0 right-0 flex w-full flex-col border-l border-line bg-surface shadow-2xl sm:max-w-2xl">
        <header className="flex items-start gap-3 border-b border-line px-4 py-3 sm:px-5 sm:py-4">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2 text-lg font-semibold text-ink">{tr(title)}</div>
            {subtitle && <div className="mt-0.5 text-xs text-ink-3">{tr(subtitle)}</div>}
          </div>
          {actions}
          <button type="button" onClick={onClose} aria-label={t("Close details")} className="grid size-10 shrink-0 place-items-center rounded-md text-ink-2 hover:bg-surface-2">
            <X className="size-5" />
          </button>
        </header>
        <div className="flex-1 space-y-5 overflow-y-auto px-4 py-4 pb-[calc(1rem+env(safe-area-inset-bottom))] sm:px-5">{children}</div>
      </aside>
    </div>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  const tr = useTr();
  return <h3 className="mb-2 text-sm font-semibold text-ink-2">{Children.map(children, (c) => tr(c))}</h3>;
}

/** Used share of a limit: amber from 80 %, red at the limit (V3.1). The two marks stand at 50 % and 80 %. Unknown is said, never drawn as 0. */
export function Meter({ label, used, limit, format, note, detail }: { label: string; used: number | null | undefined; limit: number | null | undefined; format: (v: number) => string; note?: string; detail?: ReactNode }) {
  const known = used !== null && used !== undefined && Number.isFinite(used) && limit !== null && limit !== undefined && limit > 0;
  const r = known ? Math.min(1, Math.max(0, used / limit)) : 0;
  const fill = r >= 1 ? "bg-rose-500" : r >= 0.8 ? "bg-amber-400" : "bg-emerald-500";
  const t = useT();
  const tr = useTr();
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-[13px]">
        <span className="text-ink-3">{t(label)}</span>
        <span className="num text-ink-3"><b className="text-ink">{known ? format(used) : "—"}</b> / {limit !== null && limit !== undefined ? format(limit) : "—"}{note && ` ${t(note).replace(/ %/g, "\u00a0%")}`}</span>
      </div>
      <div className="relative mt-2 h-2 overflow-hidden rounded-full bg-surface-2" role="meter" aria-label={t(label)} aria-valuenow={known ? used : undefined} aria-valuemin={0} aria-valuemax={limit ?? undefined}>
        {known && r > 0 && <div className={cx("h-full rounded-full", fill)} style={{ width: `${Math.max(r * 100, 1)}%` }} />}
        <i className="absolute inset-y-0 left-1/2 w-0.5 bg-canvas" aria-hidden /><i className="absolute inset-y-0 left-[80%] w-0.5 bg-canvas" aria-hidden />
      </div>
      {detail && <div className="mt-2 text-xs text-ink-3">{tr(detail)}</div>}
    </div>
  );
}

/** Outcomes of a set of calls as one stacked bar with a legend (counts, never colour alone). */
export function StackBar({ parts, label }: { parts: Array<{ label: string; value: number; className: string }>; label: string }) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  const t = useT();
  return (
    <div>
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full bg-surface-2" role="img" aria-label={`${t(label)}: ${parts.map((p) => `${p.value} ${t(p.label)}`).join(", ")}`}>
        {total > 0 && parts.filter((p) => p.value > 0).map((p) => <span key={p.label} className={p.className} style={{ flex: p.value }} />)}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ink-3">
        {parts.map((p) => <span key={p.label} className="inline-flex items-center gap-1"><i className={cx("size-2 rounded-full", p.className)} />{p.value} {t(p.label)}</span>)}
      </div>
    </div>
  );
}

/** Technical details, folded away by default. */
export function TechDetails({ summary, children, defaultOpen = false, lazy = false }: { summary: ReactNode; children: ReactNode; defaultOpen?: boolean; /** build (and read) the content only once it is opened */ lazy?: boolean }) {
  const tr = useTr();
  const [opened, setOpened] = useState(defaultOpen || !lazy);
  return (
    <details data-fold={lazy ? "lazy" : undefined} className="group rounded-lg border border-line bg-surface-2/60" open={defaultOpen} onToggle={(e) => { if (e.currentTarget.open) setOpened(true); }}>
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm font-medium text-ink-2 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden />
        {tr(summary)}
      </summary>
      <div className="px-3 pb-3 text-sm">{opened && children}</div>
    </details>
  );
}

/** One step of a decision path (e.g. Fusion → Risk → Outcome). */
export function PathStep({ step, title, value, detail }: { step: number; title: string; value: ReactNode; detail?: ReactNode }) {
  const tr = useTr();
  return (
    <div className="min-w-0 rounded-lg border border-line bg-surface-2/50 p-3">
      <div className="text-xs text-ink-3">{step} · {tr(title)}</div>
      <div className="mt-1.5">{value}</div>
      {detail && <div className="mt-1.5 text-xs text-ink-3 [overflow-wrap:anywhere]">{tr(detail)}</div>}
    </div>
  );
}

const SETTINGS: Array<{ group: string; items: Array<{ to: string; label: string }> }> = [
  { group: "Account", items: [{ to: "/settings/security", label: "Account and security" }, { to: "/settings", label: "Preferences" }] },
  { group: "Trading", items: [{ to: "/settings/mt5-accounts", label: "MT5 accounts" }, { to: "/settings/scalping", label: "Scalping configuration" }] },
  { group: "AI", items: [
    { to: "/settings/assistant", label: "AI Assistant" },
    { to: "/settings/ai-providers", label: "AI providers" }, { to: "/settings/ai-models", label: "AI models" }, { to: "/settings/ai-profiles", label: "AI profiles" }, { to: "/settings/schedule", label: "Analysis and schedule" },
  ] },
  { group: "Audit", items: [{ to: "/settings/config-history", label: "Configuration history" }, { to: "/settings/maintenance", label: "Maintenance" }] },
];

/** The settings, grouped (Figma V3.1): a card beside the open one. ``foot`` holds the sign-out. */
export function SettingsNav({ foot }: { foot?: ReactNode }) {
  const t = useT();
  return (
    <nav aria-label={t("Settings sections")} className="min-w-0 rounded-xl border border-line bg-surface">
      <h2 className="flex min-h-14 items-center border-b border-line px-4 text-[15px] font-semibold text-ink">{t("Settings")}</h2>
      <div className="p-2">
        {SETTINGS.map(({ group, items }) => (
          <div key={group}>
            <div className="px-3 pb-1 pt-3 text-xs leading-5 text-ink-3">{t(group)}</div>
            {items.map((item) => (
              <NavLink key={item.to} to={item.to} end className={({ isActive }) => cx("flex h-10 items-center rounded-lg px-3 text-sm font-medium", isActive ? "bg-surface-2 text-ink" : "text-ink-3 hover:bg-surface-2 hover:text-ink")}>
                {t(item.label)}
              </NavLink>
            ))}
          </div>
        ))}
        {foot && <div className="mt-2 border-t border-line px-2 pt-2">{foot}</div>}
      </div>
    </nav>
  );
}

/** Kept for the Security page only: the navigation stands in the layout now (SettingsNav). */
export function SettingsTabs() {
  return null;
}
