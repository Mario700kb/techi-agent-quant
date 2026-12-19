import { type LucideIcon, Activity, Archive, Bot, CalendarClock, ChartLine, ChartNoAxesCombined, CandlestickChart, ChevronDown, ChevronRight, ChevronsLeft, Cpu, FileClock, Fingerprint, FlaskConical, Microscope, Gauge, Inbox, KeyRound, LayoutDashboard, Menu, MonitorCog, MoreHorizontal, Settings, ShieldCheck, Signal, SlidersHorizontal, Waypoints, Server, Wrench, X } from "lucide-react";
import { CredentialStoreBanner, SessionControls } from "../lib/auth";
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { useBroker, useCryptoHealth, useHealth, useLiveUpdates } from "../api/hooks";
import { managementNote } from "../api/types";
import { localZoneName } from "../lib/format";
import { usePreferences } from "../lib/preferences";
import { useLanguage, useT } from "../lib/i18n";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ActiveExecutionsIndicator } from "./ExecutionsIndicator";
import { Badge, cx, ExecutionDisabledBadge, StatusPill } from "./ui";
import { ControlStateRibbon } from "./ControlState";
import { BrandMark } from "./BrandMark";
import { InstallAppButton } from "./InstallApp";
import { useOperatorActions } from "../pages/Actions";
import { ADVANCED_ARCHIVE_TABS } from "../lib/advancedTabs";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Active-state rule for a link that shares its path with another (e.g. two tabs of one page); default: the path. */
  match?: (pathname: string, search: URLSearchParams) => boolean;
}

export interface NavGroup {
  group: string;
  items: NavItem[];
  /** F9: a secondary area (Diagnostics, Settings), collapsed by default; its links are not default links. */
  secondary?: boolean;
  icon?: LucideIcon;
}

const archiveTab = (search: URLSearchParams) => ADVANCED_ARCHIVE_TABS.includes(search.get("tab") ?? "");

/** F9 (A6 §3): five operator areas with at most nine default links, then Diagnostics and Settings (collapsed). Every
 * former route still resolves: /mt5 opens Accounts and terminals, /learning the Learning tab of the Strategy Manager,
 * /factory and /research?tab= links redirect (FACTORY_LEGACY_TABS, RESEARCH_LEGACY_TABS). The Strategy Router stays
 * reachable under Diagnostics as a legacy read-only page until its retirement (F7). */
export const NAV_GROUPS: NavGroup[] = [
  { group: "System status", items: [
    { to: "/", label: "Overview", icon: LayoutDashboard },
    { to: "/health", label: "System Health", icon: Activity },
    { to: "/risk", label: "Risk Center", icon: ShieldCheck },
  ] },
  { group: "Research campaigns", items: [{ to: "/research", label: "Strategy Research", icon: Microscope }] },
  { group: "Strategy lifecycle", items: [{ to: "/strategies", label: "Strategy Manager", icon: FlaskConical }] },
  { group: "PAPER & DEMO", items: [
    { to: "/control", label: "Trading Control Center", icon: Gauge },
    { to: "/trading", label: "Trading terminal", icon: CandlestickChart },
    { to: "/charts/intraday", label: "Trading charts", icon: ChartLine, match: (p) => p === "/charts" || p.startsWith("/charts/") },
    { to: "/terminals", label: "Accounts and terminals", icon: Server },
  ] },
  { group: "Required actions", items: [{ to: "/actions", label: "Operator actions", icon: Inbox }] },
  { group: "Diagnostics", secondary: true, icon: Wrench, items: [
    { to: "/signals", label: "Signals & Fusion", icon: Signal },
    { to: "/agents", label: "AI Agents", icon: Bot, match: (p) => p === "/agents" || p.startsWith("/agents/") || p.startsWith("/runs/") },
    { to: "/diagnostics", label: "AI Diagnostics", icon: ChartNoAxesCombined },
    { to: "/executions", label: "Execution Monitor", icon: Activity },
    { to: "/scheduler", label: "AI Scheduler", icon: CalendarClock },
    { to: "/advanced", label: "Advanced Tools", icon: Wrench, match: (p, q) => p === "/advanced" && !archiveTab(q) },
    { to: `/advanced?tab=${ADVANCED_ARCHIVE_TABS[0]}`, label: "History archive", icon: Archive, match: (p, q) => p === "/advanced" && archiveTab(q) },
    { to: "/router", label: "Strategy Router (legacy)", icon: Waypoints },
  ] },
  { group: "Settings", secondary: true, icon: Settings, items: [
    { to: "/settings", label: "Settings", icon: Settings, match: (p) => p === "/settings" },
    { to: "/settings/ai-providers", label: "AI Providers", icon: KeyRound },
    { to: "/settings/ai-models", label: "AI Models", icon: Cpu },
    { to: "/settings/ai-profiles", label: "AI Profiles", icon: SlidersHorizontal },
    { to: "/settings/config-history", label: "Configuration history", icon: FileClock },
    { to: "/settings/mt5-accounts", label: "MT5 Accounts", icon: MonitorCog },
    { to: "/settings/security", label: "Security", icon: Fingerprint },
  ] },
];

export const NAV: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);
/** The links shown without opening a secondary area (F9: at most nine). */
export const DEFAULT_NAV: NavItem[] = NAV_GROUPS.filter((g) => !g.secondary).flatMap((g) => g.items);

/** Is this navigation link the current page? A path matches itself and its sub-paths (/strategies/:id). */
export function isNavActive(item: NavItem, pathname: string, search: URLSearchParams): boolean {
  if (item.match) return item.match(pathname, search);
  const path = item.to.split("?")[0] ?? item.to;
  return path === "/" ? pathname === "/" : pathname === path || pathname.startsWith(`${path}/`);
}

/** The navigation link of the current page, if any. */
export function currentNavItem(pathname: string, search: URLSearchParams): NavItem | undefined {
  return NAV.find((item) => isNavActive(item, pathname, search));
}

/** The phone tab bar: the four daily pages, everything else under "More". */
const MOBILE_TABS = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/trading", label: "Trading", icon: CandlestickChart },
  { to: "/signals", label: "Signals", icon: Signal },
  { to: "/risk", label: "Risk", icon: ShieldCheck },
] as const;

const COLLAPSE_KEY = "techi.sidebar.collapsed";

function Brand({ collapsed = false }: { collapsed?: boolean }) {
  return (
    <div className={cx("flex h-14 items-center gap-2.5 border-b border-line", collapsed ? "justify-center px-2" : "px-4")}>
      <BrandMark className="size-9 shrink-0" glow={false} />
      {!collapsed && (
        <div className="leading-tight">
          <div className="text-sm font-bold tracking-wide text-ink">TECHI</div>
          <div className="text-[11px] font-medium tracking-wider text-ink-3">AGENT QUANT</div>
        </div>
      )}
    </div>
  );
}

/** F4: the number of open operator actions (blocked ones excluded); nothing while unknown or zero. */
export function ActionsBadge({ collapsed = false }: { collapsed?: boolean }) {
  const t = useT();
  const count = useOperatorActions().data?.count ?? 0;
  if (count <= 0) return null;
  const label = t("{n} operator actions waiting", { n: count });
  return collapsed
    ? <span className="absolute right-1.5 top-1.5 size-2 rounded-full bg-amber-500" aria-label={label} title={label} data-testid="nav-actions-badge" />
    : <span className="ml-auto rounded-full bg-amber-500/15 px-1.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300" aria-label={label} title={label} data-testid="nav-actions-badge">{count > 99 ? "99+" : count}</span>;
}

const OPEN_KEY = "techi.nav.open";

function readOpenGroups(): string[] {
  try {
    const value: unknown = JSON.parse(window.localStorage.getItem(OPEN_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function NavLinkItem({ item, active, collapsed, onNavigate }: { item: NavItem; active: boolean; collapsed: boolean; onNavigate?: () => void }) {
  const t = useT();
  const { to, label, icon: Icon } = item;
  return (
    <Link
      to={to}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      title={collapsed ? t(label) : undefined}
      aria-label={collapsed ? t(label) : undefined}
      className={cx(
        "relative flex min-h-10 items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors",
        collapsed && "justify-center px-0",
        active ? "bg-sky-500/12 font-medium text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
      )}
    >
      <Icon className="size-4 shrink-0" aria-hidden />
      {!collapsed && t(label)}
      {to === "/actions" && <ActionsBadge collapsed={collapsed} />}
    </Link>
  );
}

function NavItems({ onNavigate, collapsed = false }: { onNavigate?: () => void; collapsed?: boolean }) {
  const t = useT();
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const [openGroups, setOpenGroups] = useState<string[]>(readOpenGroups);
  const setGroup = (group: string, open: boolean) => {
    setOpenGroups((value) => {
      if (value.includes(group) === open) return value;
      const next = open ? [...value, group] : value.filter((g) => g !== group);
      try {
        window.localStorage.setItem(OPEN_KEY, JSON.stringify(next));
      } catch {
        /* the preference is a convenience only */
      }
      return next;
    });
  };
  // a secondary area the operator visited stays open after leaving it (until collapsed)
  const visited = NAV_GROUPS.find((g) => g.secondary && g.items.some((item) => isNavActive(item, location.pathname, search)))?.group;
  useEffect(() => {
    if (visited) setGroup(visited, true);
  }, [visited]);
  return (
    <nav aria-label={t("Main")} className="flex flex-1 flex-col overflow-y-auto px-2 py-2">
      {NAV_GROUPS.map(({ group, items, secondary, icon: GroupIcon }) => {
        const holdsCurrent = items.some((item) => isNavActive(item, location.pathname, search));
        // a secondary area opens on request, and always while one of its pages is shown
        const open = !secondary || holdsCurrent || openGroups.includes(group);
        const listId = `nav-group-${group.toLowerCase().replace(/[^a-z]+/g, "-")}`;
        return (
          <div key={group} className={cx("mb-2", secondary && "border-t border-line pt-1")}>
            {secondary ? (
              <button type="button" onClick={() => setGroup(group, !openGroups.includes(group))} aria-expanded={open} aria-controls={listId}
                title={collapsed ? t(group) : undefined} aria-label={collapsed ? t(group) : undefined}
                disabled={holdsCurrent}
                className={cx("flex w-full items-center gap-2 rounded-md px-3 pb-1 pt-2 text-[11px] font-semibold tracking-wide text-ink-3/80 hover:text-ink-2 disabled:cursor-default",
                  collapsed && "justify-center px-0")}>
                {collapsed && GroupIcon ? <GroupIcon className="size-4" aria-hidden /> : t(group)}
                {!collapsed && (open ? <ChevronDown className="ml-auto size-3.5" aria-hidden /> : <ChevronRight className="ml-auto size-3.5" aria-hidden />)}
              </button>
            ) : (
              <>
                {!collapsed && <div className="px-3 pb-1 pt-2 text-[11px] font-semibold tracking-wide text-ink-3/80">{t(group)}</div>}
                {collapsed && <div className="mx-3 my-2 border-t border-line" aria-hidden />}
              </>
            )}
            {open && (
              <div id={listId}>
                {items.map((item) => (
                  <NavLinkItem key={item.to} item={item} collapsed={collapsed} onNavigate={onNavigate}
                    active={isNavActive(item, location.pathname, search)} />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </nav>
  );
}

/** A live UTC clock (2026-11-20): the paper day, the trade limits and the schedule count in UTC. */
export function UtcClock({ now: fixed }: { now?: Date } = {}) {
  const t = useT();
  const language = useLanguage();
  const [now, setNow] = useState(() => fixed ?? new Date());
  useEffect(() => {
    if (fixed) return;
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, [fixed]);
  const time = now.toISOString().slice(11, 19);
  // weekday/month in the chosen language (Albanian: "enj 26 nën"); 24-hour local time, never "AM/PM"
  const locale = language === "sq" ? "sq-AL" : "en-GB";
  const date = new Intl.DateTimeFormat(locale, { timeZone: "UTC", weekday: "short", day: "2-digit", month: "short" }).format(now);
  const local = new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(now);
  return (
    <span
      className="inline-flex items-baseline gap-1.5 rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-xs text-ink"
      title={t("UTC {date} {time} · local {local} ({zone}). The paper day, its daily loss and trade limits and the scheduled runs reset at 00:00 UTC.", { date, time, local, zone: localZoneName() })}
      aria-label={t("UTC time {time}, {date}", { time, date })}
      data-testid="utc-clock"
    >
      <span className="num font-semibold">{time}</span>
      <span className="text-[10px] font-medium text-ink-3">UTC</span>
      <span className="hidden text-[10px] text-ink-3 sm:inline">{date}</span>
    </span>
  );
}

function SidebarFooter({ collapsed, onToggle }: { collapsed: boolean; onToggle?: () => void }) {
  const t = useT();
  return (
    <div className="space-y-2 border-t border-line p-3 text-[11px] text-ink-3">
      {!collapsed && <InstallAppButton />}
      {!collapsed && <ExecutionDisabledBadge compact />}
      {!collapsed && <p>{t("Monitoring, paper and AI analysis only. No order can be sent from this dashboard.")}</p>}
      {onToggle && (
        <button type="button" onClick={onToggle} aria-label={t(collapsed ? "Expand sidebar" : "Collapse sidebar")}
          className={cx("flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-xs text-ink-3 hover:bg-surface-2 hover:text-ink", collapsed && "justify-center")}>
          <ChevronsLeft className={cx("size-4 transition-transform", collapsed && "rotate-180")} aria-hidden />
          {!collapsed && t("Collapse sidebar")}
        </button>
      )}
    </div>
  );
}

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

/** How long ago the API last read the broker (it polls every 2 s); amber after 10 s. */
/** Crypto plan: the Binance public feed's link state, next to MT5's (two separate engines). */
export function BinancePill() {
  const t = useT();
  const health = useCryptoHealth(10_000);
  const data = health.data;
  if (!data) return <StatusPill state={health.isError ? "error" : null} label="Binance …" />;
  if (!data.enabled) {
    return <StatusPill state="not_configured" label={t("Binance off")} title={t("The Binance public market-data feed is off on the server")} />;
  }
  const stopped = data.halt?.halted ? ` · ${t("crypto engine stopped")}` : "";
  const answered = data.last_success_at ? ` · ${t("last answer")} ${new Date(data.last_success_at).toISOString().slice(11, 19)} UTC` : "";
  return (
    <StatusPill
      state={data.state}
      label={`Binance ${t(data.state.replace("_", " "))}${stopped}`}
      title={`${data.detail}${answered}`}
    />
  );
}

function BrokerAge({ checkedAt }: { checkedAt: string | null | undefined }) {
  const t = useT();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  if (!checkedAt) return null;
  const age = Math.max(0, Math.round((now - Date.parse(checkedAt)) / 1000));
  const fresh = age <= 10;
  return (
    <span title={t("Last read from the broker {s}s ago (read every 2 s)", { s: age })}
      className={cx("inline-flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[11px]", fresh ? "border-emerald-500/40 text-emerald-400" : "border-amber-500/50 text-amber-400")}>
      <i className={cx("size-1.5 rounded-full", fresh ? "bg-emerald-400" : "bg-amber-400")} />
      {age < 600 ? `${age}s` : `${Math.round(age / 60)}m`}
    </span>
  );
}

/** SQ / EN switch: stored in the operator's preferences on the server (every device follows). */
function LanguageSwitch() {
  const language = useLanguage();
  const client = useQueryClient();
  const save = useMutation({ mutationFn: api.updatePreferences, onSuccess: () => void client.invalidateQueries({ queryKey: ["settings"] }) });
  const next = language === "sq" ? "en" : "sq";
  return (
    <button type="button" onClick={() => save.mutate({ language: next })} disabled={save.isPending}
      aria-label={language === "sq" ? "Switch the dashboard to English" : "Kalo dashboard-in në shqip"}
      title={language === "sq" ? "English" : "Shqip"}
      className="inline-flex min-h-8 items-center gap-1 rounded-md border border-line px-2 font-mono text-[11px] font-semibold text-ink-2 hover:bg-surface-2">
      <span className={language === "sq" ? "text-ink" : "text-ink-3"}>SQ</span>
      <span className="text-ink-3">/</span>
      <span className={language === "en" ? "text-ink" : "text-ink-3"}>EN</span>
    </button>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const live = useLiveUpdates();
  const broker = useBroker();
  const health = useHealth();
  // A label about the dashboard's link to its own API -- never about trading.
  const api = health.isError
    ? { tone: "bad" as const, text: "API OFFLINE", title: t("The dashboard cannot reach maq-api") }
    : health.data
      ? { tone: "ok" as const, text: "API CONNECTED", title: t(live === "live" ? "Connected; receiving change notifications" : "Connected; refreshing on an interval") }
      : { tone: "neutral" as const, text: "API …", title: t("Checking the API") };
  const location = useLocation();
  const { timezone } = usePreferences();
  const build = health.data?.build;
  const current = currentNavItem(location.pathname, new URLSearchParams(location.search));
  useEffect(() => setOpen(false), [location.pathname]);
  const toggle = () => {
    setCollapsed((value) => {
      try {
        window.localStorage.setItem(COLLAPSE_KEY, value ? "0" : "1");
      } catch {
        /* the preference is a convenience only */
      }
      return !value;
    });
  };
  const brokerLabel = broker.data ? `MT5 ${t(`${broker.data.state.replace("_", " ")}@mt5`)}${managementNote(broker.data) ? ` · ${t(managementNote(broker.data)!)}` : ""}` : "MT5 …";
  return (
    <div className="flex min-h-full">
      {/* tablet: icon rail; desktop: full sidebar unless collapsed */}
      <aside className={cx("sticky top-0 hidden h-screen shrink-0 flex-col border-r border-line bg-surface md:flex", collapsed ? "w-16" : "w-16 xl:w-60")}>
        <div className={cx(!collapsed && "xl:hidden")}><Brand collapsed /></div>
        {!collapsed && <div className="hidden xl:block"><Brand /></div>}
        <div className={cx("flex flex-1 flex-col overflow-hidden", !collapsed && "xl:hidden")}>
          <NavItems collapsed />
          <SidebarFooter collapsed onToggle={collapsed ? toggle : undefined} />
        </div>
        {!collapsed && (
          <div className="hidden flex-1 flex-col overflow-hidden xl:flex">
            <NavItems />
            <SidebarFooter collapsed={false} onToggle={toggle} />
          </div>
        )}
      </aside>

      {open && (
        <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label={t("Navigation")}>
          <button type="button" aria-label={t("Close navigation")} className="absolute inset-0 bg-black/60" onClick={() => setOpen(false)} />
          <aside className="relative flex h-full w-72 max-w-[85vw] flex-col border-r border-line bg-surface pb-[env(safe-area-inset-bottom)]">
            <div className="flex items-center justify-between pr-2">
              <Brand />
              <button type="button" aria-label={t("Close navigation")} onClick={() => setOpen(false)} className="grid size-10 place-items-center rounded-md text-ink-2 hover:bg-surface-2">
                <X className="size-5" />
              </button>
            </div>
            <NavItems onNavigate={() => setOpen(false)} />
            {/* UI-1 (A7-09): the header hides session controls below sm, so the drawer carries them */}
            <div className="border-t border-line px-3 py-2 sm:hidden" aria-label={t("Session")}><SessionControls /></div>
            <SidebarFooter collapsed={false} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-line bg-canvas/90 backdrop-blur">
          <div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 sm:px-4 lg:px-6">
            <button type="button" aria-label={t("Open navigation")} onClick={() => setOpen(true)} className="grid size-10 place-items-center rounded-md text-ink-2 hover:bg-surface-2 md:hidden">
              <Menu className="size-5" />
            </button>
            <div className="min-w-0 truncate text-sm font-medium text-ink-2" data-testid="current-area">{current ? t(current.label) : "TECHI Agent Quant"}</div>
            <div className="ml-auto flex items-center gap-1.5 sm:order-last sm:ml-0">
              <span className="hidden lg:inline-flex"><ExecutionDisabledBadge /></span>
              <span className="lg:hidden"><ExecutionDisabledBadge compact /></span>
              <LanguageSwitch />
              <span className="hidden sm:inline-flex"><SessionControls /></span>
            </div>
            {/* the link states: their own scrollable row on a phone, inline from sm up; never hidden */}
            <div className="order-last -mx-1 flex w-full items-center gap-1.5 overflow-x-auto px-1 sm:order-none sm:mx-0 sm:ml-auto sm:w-auto sm:gap-2 sm:px-0">
              <UtcClock />
              <ActiveExecutionsIndicator />
              <span className="hidden 2xl:inline-flex"><Badge tone="neutral">{t("MONITORING ONLY")}</Badge></span>
              <span className="hidden xl:inline-flex">
                <Badge tone="neutral" title={t("Times are shown in this zone; hover a time for both UTC and local")}>{timezone === "utc" ? "UTC" : localZoneName()}</Badge>
              </span>
              <span className="inline-flex shrink-0">
                <StatusPill
                  state={broker.data?.state ?? (broker.isError ? "error" : null)}
                  label={brokerLabel}
                  title={managementNote(broker.data) === "not managed"
                    ? t("No MT5 account is active in Settings → MT5 Accounts: the terminal keeps its last login")
                    : broker.data?.detail ?? undefined}
                />
              </span>
              {broker.data?.state === "connected" && <BrokerAge checkedAt={broker.data.checked_at} />}
              <span className="inline-flex shrink-0"><BinancePill /></span>
              <span className="inline-flex shrink-0"><Badge tone={api.tone} title={api.title}>{api.text}</Badge></span>
            </div>
          </div>
        </header>
        <ControlStateRibbon />
        <CredentialStoreBanner />
        <main className="w-full max-w-[2400px] flex-1 px-3 py-4 pb-24 sm:px-4 md:pb-6 lg:px-6 lg:py-5">{children}</main>
        <footer className="hidden flex-wrap gap-x-2 border-t border-line px-6 py-3 text-[11px] text-ink-3 md:flex">
          <span>TECHI Agent Quant</span>
          <span>·</span>
          <span className="font-mono" title={build?.commit ?? t("no git metadata")}>
            {build ? `${build.build}${build.branch ? ` (${build.branch})` : ""}` : health.data ? t("build UNKNOWN") : t("build …")}
          </span>
          {health.data?.restart_required && <span className="text-amber-500">· {t("restart required")}</span>}
          <span>· {t("based on multi-agent-quant (MIT) · trading execution disabled")}</span>
        </footer>
      </div>

      {/* phone tab bar */}
      <nav aria-label={t("Quick navigation")} className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-line bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden">
        {MOBILE_TABS.map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} end={to === "/"}
            className={({ isActive }) => cx("flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium", isActive ? "text-sky-400" : "text-ink-3")}>
            <Icon className="size-5" aria-hidden />
            {t(label)}
          </NavLink>
        ))}
        <button type="button" onClick={() => setOpen(true)} className="flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium text-ink-3">
          <MoreHorizontal className="size-5" aria-hidden />
          {t("More")}
        </button>
      </nav>
    </div>
  );
}
