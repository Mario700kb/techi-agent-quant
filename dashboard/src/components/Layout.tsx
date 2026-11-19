import { Activity, Bot, Gauge, KeyRound, LayoutDashboard, LineChart, Menu, Monitor, MonitorCog, Settings, ShieldCheck, Signal, X } from "lucide-react";
import { CredentialStoreBanner, SessionControls } from "../lib/auth";
import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import { useBroker, useHealth, useLiveUpdates } from "../api/hooks";
import { managementNote } from "../api/types";
import { localZoneName } from "../lib/format";
import { usePreferences } from "../lib/preferences";
import { Badge, cx, ExecutionDisabledBadge, StatusPill } from "./ui";

export const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/agents", label: "AI Agents", icon: Bot },
  { to: "/signals", label: "Signals & Fusion", icon: Signal },
  { to: "/risk", label: "Risk Center", icon: ShieldCheck },
  { to: "/trading", label: "Trading Monitor", icon: LineChart },
  { to: "/mt5", label: "MT5", icon: Monitor },
  { to: "/health", label: "System Health", icon: Activity },
  { to: "/settings", label: "Settings", icon: Settings },
  { to: "/settings/ai-providers", label: "AI Providers", icon: KeyRound },
  { to: "/settings/mt5-accounts", label: "MT5 Accounts", icon: MonitorCog },
] as const;

function Brand() {
  return (
    <div className="flex items-center gap-2.5 px-4 py-4">
      <div className="grid size-8 place-items-center rounded-lg bg-sky-500/15 ring-1 ring-sky-500/30">
        <Gauge className="size-4 text-sky-400" aria-hidden />
      </div>
      <div className="leading-tight">
        <div className="text-sm font-bold tracking-wide text-ink">TECHI</div>
        <div className="text-[11px] font-medium tracking-wider text-ink-3">AGENT QUANT</div>
      </div>
    </div>
  );
}

function NavItems({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex flex-col gap-0.5 px-2">
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink
          key={to}
          to={to}
          end={to === "/" || to === "/settings"}
          onClick={onNavigate}
          className={({ isActive }) =>
            cx(
              "flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors",
              isActive ? "bg-sky-500/12 font-medium text-ink ring-1 ring-inset ring-sky-500/25" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
            )
          }
        >
          <Icon className="size-4 shrink-0" aria-hidden />
          {label}
        </NavLink>
      ))}
    </nav>
  );
}

/** A live UTC clock (2026-11-20): the paper day, the trade limits and the schedule count in UTC. */
export function UtcClock({ now: fixed }: { now?: Date } = {}) {
  const [now, setNow] = useState(() => fixed ?? new Date());
  useEffect(() => {
    if (fixed) return;
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, [fixed]);
  const time = now.toISOString().slice(11, 19);
  const date = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", weekday: "short", day: "2-digit", month: "short" }).format(now);
  const local = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(now);
  return (
    <span
      className="inline-flex items-baseline gap-1.5 rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-xs text-ink"
      title={`UTC ${date} ${time} · local ${local} (${localZoneName()}). The paper day, its daily loss and trade limits and the scheduled runs reset at 00:00 UTC.`}
      aria-label={`UTC time ${time}, ${date}`}
      data-testid="utc-clock"
    >
      <span className="num font-semibold">{time}</span>
      <span className="text-[10px] font-medium text-ink-3">UTC</span>
      <span className="hidden text-[10px] text-ink-3 sm:inline">{date}</span>
    </span>
  );
}

function SidebarFooter() {
  return (
    <div className="mt-auto space-y-2 border-t border-line p-4 text-[11px] text-ink-3">
      <ExecutionDisabledBadge compact />
      <p>Monitoring, paper and AI analysis only. No order can be sent from this dashboard.</p>
    </div>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const live = useLiveUpdates();
  const broker = useBroker();
  const health = useHealth();
  // A label about the dashboard's link to its own API -- never about trading.
  const api = health.isError
    ? { tone: "bad" as const, text: "API OFFLINE", title: "The dashboard cannot reach maq-api" }
    : health.data
      ? { tone: "ok" as const, text: "API CONNECTED", title: live === "live" ? "Connected; receiving change notifications" : "Connected; refreshing on an interval" }
      : { tone: "neutral" as const, text: "API …", title: "Checking the API" };
  const location = useLocation();
  const { timezone } = usePreferences();
  const build = health.data?.build;
  const current = NAV.find((item) => (item.to === "/" ? location.pathname === "/" : location.pathname.startsWith(item.to)));
  return (
    <div className="flex min-h-full">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-surface lg:flex">
        <Brand />
        <NavItems />
        <SidebarFooter />
      </aside>

      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-black/50" onClick={() => setOpen(false)} />
          <aside className="relative flex h-full w-64 flex-col border-r border-line bg-surface">
            <div className="flex items-center justify-between pr-3">
              <Brand />
              <button type="button" aria-label="Close navigation" onClick={() => setOpen(false)} className="rounded-md p-1.5 text-ink-2 hover:bg-surface-2">
                <X className="size-4" />
              </button>
            </div>
            <NavItems onNavigate={() => setOpen(false)} />
            <SidebarFooter />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-canvas/85 px-4 py-2.5 backdrop-blur md:px-6">
          <button type="button" aria-label="Open navigation" onClick={() => setOpen(true)} className="rounded-md p-1.5 text-ink-2 hover:bg-surface-2 lg:hidden">
            <Menu className="size-5" />
          </button>
          <div className="text-sm font-medium text-ink-2">{current?.label ?? "TECHI Agent Quant"}</div>
          <UtcClock />
          <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5 sm:gap-2">
            <span className="hidden md:inline-flex"><ExecutionDisabledBadge /></span>
            <span className="md:hidden"><ExecutionDisabledBadge compact /></span>
            <span className="hidden lg:inline-flex"><Badge tone="neutral">MONITORING ONLY</Badge></span>
            <span className="hidden xl:inline-flex">
              <Badge tone="neutral" title="Times are shown in this zone; hover a time for both UTC and local">{timezone === "utc" ? "UTC" : localZoneName()}</Badge>
            </span>
            <StatusPill
              state={broker.data?.state ?? (broker.isError ? "error" : null)}
              label={broker.data ? `MT5 ${broker.data.state.replace("_", " ")}${managementNote(broker.data) ? ` · ${managementNote(broker.data)}` : ""}` : "MT5 …"}
              title={managementNote(broker.data) === "not managed"
                ? "No MT5 account is active in Settings → MT5 Accounts: the terminal keeps its last login"
                : broker.data?.detail ?? undefined}
            />
            <Badge tone={api.tone} title={api.title}>{api.text}</Badge>
            <SessionControls />
          </div>
        </header>
        <CredentialStoreBanner />
        <main className="mx-auto w-full max-w-[1500px] flex-1 px-4 py-5 md:px-6">{children}</main>
        <footer className="flex flex-wrap gap-x-2 border-t border-line px-6 py-3 text-[11px] text-ink-3">
          <span>TECHI Agent Quant</span>
          <span>·</span>
          <span className="font-mono" title={build?.commit ?? "no git metadata"}>
            {build ? `${build.build}${build.branch ? ` (${build.branch})` : ""}` : health.data ? "build UNKNOWN" : "build …"}
          </span>
          {health.data?.restart_required && <span className="text-amber-500">· restart required</span>}
          <span>· based on multi-agent-quant (MIT) · trading execution disabled</span>
        </footer>
      </div>
    </div>
  );
}
