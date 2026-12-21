import { type LucideIcon, Activity, Archive, Bot, CalendarClock, CandlestickChart, ChartLine, ChartNoAxesCombined, ChevronsLeft, Cpu, FileClock, Fingerprint, FlaskConical, Gauge, Inbox, KeyRound, LayoutDashboard, Menu, Microscope, MonitorCog, Server, Settings, ShieldCheck, Signal, SlidersHorizontal, Waypoints, Wrench, X } from "lucide-react";
import { CredentialStoreBanner, SessionControls } from "../lib/auth";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useBroker, useCryptoHealth, useHealth, useLiveTicks, useLiveUpdates } from "../api/hooks";
import { managementNote } from "../api/types";
import { localZoneName } from "../lib/format";
import { useLanguage, useT } from "../lib/i18n";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ActiveExecutionsIndicator } from "./ExecutionsIndicator";
import { statusStyle } from "../lib/status";
import { Badge, cx, ExecutionDisabledBadge, PageTitles, StatusDot } from "./ui";
import { ControlStateRibbon } from "./ControlState";
import { SettingsNav } from "./kit";
import { SessionWarning } from "./SessionWarning";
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

/** V3.1: one primary area of the sidebar. Its pages are the tabs under the header (none when the area is one page). */
export interface NavGroup {
  group: string;
  icon: LucideIcon;
  items: NavItem[];
}

const archiveTab = (search: URLSearchParams) => ADVANCED_ARCHIVE_TABS.includes(search.get("tab") ?? "");

/** V3.1 (Figma "V3.1", operator approval 2026-12-21): nine areas, no duplicate entry. Every former route still resolves: /mt5 opens Accounts and
 * terminals, /learning the Learning tab of the Strategy Manager, /factory and /research?tab= links redirect (FACTORY_LEGACY_TABS,
 * RESEARCH_LEGACY_TABS). */
export const NAV_GROUPS: NavGroup[] = [
  { group: "Overview", icon: LayoutDashboard, items: [{ to: "/", label: "Overview", icon: LayoutDashboard }] },
  { group: "Trading Terminal", icon: CandlestickChart, items: [
    { to: "/trading", label: "Trading terminal", icon: CandlestickChart },
    { to: "/charts/intraday", label: "Trading charts", icon: ChartLine, match: (p) => p === "/charts" || p.startsWith("/charts/") },
  ] },
  { group: "Research & Learning", icon: Microscope, items: [
    { to: "/research", label: "Strategy Research", icon: Microscope },
    { to: "/advanced", label: "Advanced Tools", icon: Wrench, match: (p, q) => p === "/advanced" && !archiveTab(q) },
    { to: `/advanced?tab=${ADVANCED_ARCHIVE_TABS[0]}`, label: "History archive", icon: Archive, match: (p, q) => p === "/advanced" && archiveTab(q) },
  ] },
  { group: "Strategies", icon: FlaskConical, items: [
    { to: "/strategies", label: "Strategy Manager", icon: FlaskConical },
    { to: "/control", label: "Trading Control Center", icon: Gauge },
    { to: "/router", label: "Strategy Router (legacy)", icon: Waypoints },
  ] },
  { group: "AI & Fusion", icon: Cpu, items: [
    { to: "/signals", label: "Signals & Fusion", icon: Signal },
    { to: "/agents", label: "AI Agents", icon: Bot, match: (p) => p === "/agents" || p.startsWith("/agents/") || p.startsWith("/runs/") },
    { to: "/diagnostics", label: "AI Diagnostics", icon: ChartNoAxesCombined },
    { to: "/scheduler", label: "AI Scheduler", icon: CalendarClock },
  ] },
  { group: "Risk Management", icon: ShieldCheck, items: [{ to: "/risk", label: "Risk Center", icon: ShieldCheck }] },
  { group: "System", icon: Activity, items: [
    { to: "/health", label: "System Health", icon: Activity },
    { to: "/terminals", label: "Accounts and terminals", icon: Server },
    { to: "/executions", label: "Execution Monitor", icon: Activity },
  ] },
  { group: "Operator Actions", icon: Inbox, items: [{ to: "/actions", label: "Operator actions", icon: Inbox }] },
  { group: "Settings", icon: Settings, items: [
    { to: "/settings", label: "Settings", icon: Settings, match: (p) => p === "/settings" },
    { to: "/settings/security", label: "Security", icon: Fingerprint },
    { to: "/settings/mt5-accounts", label: "MT5 Accounts", icon: MonitorCog },
    { to: "/settings/ai-providers", label: "AI Providers", icon: KeyRound },
    { to: "/settings/ai-models", label: "AI Models", icon: Cpu },
    { to: "/settings/ai-profiles", label: "AI Profiles", icon: SlidersHorizontal },
    { to: "/settings/config-history", label: "Configuration history", icon: FileClock },
  ] },
];

export const NAV: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);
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

/** The area that holds the current page, if any. */
export function currentArea(pathname: string, search: URLSearchParams): NavGroup | undefined {
  return NAV_GROUPS.find((g) => g.items.some((item) => isNavActive(item, pathname, search)));
}

/** The phone tab bar: the five areas an operator watches from a phone (V3.1 D9); the others are in the menu. */
const MOBILE_TABS = [
  { area: "Overview", label: "Overview" }, { area: "Trading Terminal", label: "Trading" }, { area: "Operator Actions", label: "Actions" },
  { area: "Risk Management", label: "Risk" }, { area: "System", label: "System" },
] as const;

const COLLAPSE_KEY = "techi.sidebar.collapsed";

function Brand({ collapsed = false }: { collapsed?: boolean }) {
  const t = useT();
  return (
    <div className={cx("flex h-16 items-center gap-3 border-b border-line", collapsed ? "justify-center px-2" : "px-5")}>
      <BrandMark className="size-9 shrink-0" glow={false} />
      {!collapsed && (
        <div className="leading-tight">
          <div className="text-[15px] font-semibold text-ink">TECHI Quant</div>
          <div className="text-xs text-ink-3">{t("Operator console")}</div>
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
    ? <span className="absolute right-3 top-2 size-2 rounded-full bg-amber-500" aria-label={label} title={label} data-testid="nav-actions-badge" />
    : <span className="ml-auto grid h-5 min-w-6 place-items-center rounded-full border border-line bg-surface-2 px-2 text-xs font-semibold text-ink" aria-label={label} title={label} data-testid="nav-actions-badge">{count > 99 ? "99+" : count}</span>;
}

function NavItems({ onNavigate, collapsed = false }: { onNavigate?: () => void; collapsed?: boolean }) {
  const t = useT();
  const location = useLocation();
  const active = currentArea(location.pathname, new URLSearchParams(location.search));
  return (
    <nav aria-label={t("Main")} className="flex flex-1 flex-col gap-1 overflow-y-auto px-3 py-4">
      {NAV_GROUPS.map((area) => {
        const { group, items, icon: Icon } = area;
        const current = area === active;
        return (
          <Link key={group} to={items[0]!.to} onClick={onNavigate} aria-current={current ? "page" : undefined}
            title={collapsed ? t(group) : undefined} aria-label={collapsed ? t(group) : undefined}
            className={cx("relative flex h-10 shrink-0 items-center gap-3 rounded-lg px-3 text-sm font-medium", collapsed && "justify-center px-0",
              current ? "bg-surface-2 text-ink shadow-[inset_3px_0_0_var(--action)]" : "text-ink-3 hover:bg-surface-2 hover:text-ink")}>
            <Icon className="size-5 shrink-0" strokeWidth={1.75} aria-hidden />
            {!collapsed && <span className="truncate">{t(group)}</span>}
            {group === "Operator Actions" && <ActionsBadge collapsed={collapsed} />}
          </Link>
        );
      })}
    </nav>
  );
}

/** The pages of the current area, above its content. */
function AreaTabs() {
  const t = useT();
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const area = currentArea(location.pathname, search);
  if (!area || area.items.length < 2 || area.group === "Settings") return null; // the settings have their own grouped navigation
  return (
    <nav aria-label={t("Pages of this area")} className="mb-4 overflow-x-auto [scrollbar-width:none]">
      <div className="inline-flex min-w-max rounded-lg border border-line bg-surface p-0.5">
        {area.items.map((item) => {
          const active = isNavActive(item, location.pathname, search);
          return (
            <Link key={item.to} to={item.to} aria-current={active ? "page" : undefined}
              className={cx("inline-flex h-8 items-center whitespace-nowrap rounded-md px-3 text-sm", active ? "bg-surface-2 text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
              {t(item.label)}
            </Link>
          );
        })}
      </div>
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
      className={PILL}
      title={t("UTC {date} {time} · local {local} ({zone}). The paper day, its daily loss and trade limits and the scheduled runs reset at 00:00 UTC.", { date, time, local, zone: localZoneName() })}
      aria-label={t("UTC time {time}, {date}", { time, date })}
      data-testid="utc-clock"
    >
      <span className="num font-medium text-ink">{time}</span>
      <span>UTC</span>
      <span className="hidden 2xl:inline">{date}</span>
    </span>
  );
}

/** The header's status pills share one shape (V3.1 §4: 32 px, fully round). */
const PILL = "inline-flex h-8 shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-line bg-surface px-3 text-[13px] text-ink-3";

function SidebarFooter({ collapsed, onToggle }: { collapsed: boolean; onToggle?: () => void }) {
  const t = useT();
  return (
    <div className={cx("space-y-3 border-t border-line py-4 text-xs text-ink-3", collapsed ? "px-2" : "px-5")}>
      {!collapsed && <InstallAppButton />}
      {!collapsed && (
        <div>
          <div className="mb-1 font-medium text-ink">{t("Broker writes locked in code")}</div>
          <p>{t("Monitoring, paper and AI analysis only. No order can be sent from this dashboard.")}</p>
        </div>
      )}
      {onToggle && (
        <button type="button" onClick={onToggle} aria-label={t(collapsed ? "Expand sidebar" : "Collapse sidebar")}
          className={cx("flex h-8 w-full items-center gap-2 rounded-md text-xs text-ink-3 hover:text-ink", collapsed && "justify-center")}>
          <ChevronsLeft className={cx("size-4", collapsed && "rotate-180")} aria-hidden />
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
  if (!data) return <span className={PILL}><StatusDot tone={health.isError ? "bad" : "neutral"} />{"Binance …"}</span>;
  if (!data.enabled) {
    return <span className={PILL} title={t("The Binance public market-data feed is off on the server")}><StatusDot tone="neutral" />{t("Binance off")}</span>;
  }
  const stopped = data.halt?.halted ? ` · ${t("crypto engine stopped")}` : "";
  const answered = data.last_success_at ? ` · ${t("last answer")} ${new Date(data.last_success_at).toISOString().slice(11, 19)} UTC` : "";
  return (
    <span className={PILL} title={`${data.detail}${answered}`}>
      <StatusDot tone={data.halt?.halted ? "bad" : statusStyle(data.state).tone} />
      {`Binance ${t(data.state.replace("_", " "))}${stopped}`}
    </span>
  );
}

const seconds = (age: number) => (age < 600 ? `${age} s` : `${Math.round(age / 60)} min`);

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

/** One price source: its state, its name and how old what it says is. The words are always there, never only a colour. */
function SourcePill({ state, name, age, freshFor, title }: { state: string | null; name: string; age: number | null; freshFor: number; title?: string }) {
  const t = useT();
  const style = statusStyle(state);
  const old = state === "connected" && age !== null && age > freshFor;
  return (
    <span className={PILL} title={title}>
      <StatusDot tone={old ? "warn" : style.tone} />
      {name}
      <span className={cx("num", old ? "text-amber-300" : "text-ink")}>{state === "connected" && age !== null ? seconds(age) : t(style.label)}</span>
    </span>
  );
}

/** The primary terminal (Intraday): how long ago the API last read it (it polls every 2 s). */
function PrimaryPill() {
  const t = useT();
  const broker = useBroker();
  const now = useNow();
  const data = broker.data;
  const note = managementNote(data);
  const checked = data?.checked_at ? Math.max(0, Math.round((now - Date.parse(data.checked_at)) / 1000)) : null;
  const words = data ? `MT5 ${t(`${data.state.replace("_", " ")}@mt5`)}${note ? ` · ${t(note)}` : ""}` : "MT5 …";
  const read = checked === null ? "" : ` · ${t("Last read from the broker {s}s ago (read every 2 s)", { s: checked })}`;
  return (
    <>
      <SourcePill state={data?.state ?? (broker.isError ? "error" : null)} name={note ? words : "MT5 · Intraday"} age={checked} freshFor={10}
        title={`${words}${read}${note === "not managed" ? ` · ${t("No MT5 account is active in Settings → MT5 Accounts: the terminal keeps its last login")}` : data?.detail ? ` · ${data.detail}` : ""}`} />
      <span className="sr-only">{note ? "" : words}</span>
    </>
  );
}

/** The scalping terminal: the age of its latest quote. The live stream moves it; the read is only its base. Nothing when the server has no such source. */
function ScalpingPill() {
  const t = useT();
  const quotes = useLiveTicks(60_000, "ea-scalping");
  const now = useNow();
  const data = quotes.data;
  if (!data?.source) return null;
  const time = data.ticks.find((x) => x.instrument === "XAUUSD")?.time;
  const age = time ? Math.max(0, Math.round((now - Date.parse(time)) / 1000)) : null;
  return <SourcePill state={data.state} name="MT5 · Scalping" age={age} freshFor={75} title={`${data.source.account_login_masked ?? ""} · ${t("age of the latest XAUUSD quote")}`} />;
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
      className={cx(PILL, "gap-1 hover:border-field")}>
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
  const health = useHealth();
  // A label about the dashboard's link to its own API -- never about trading.
  const api = health.isError
    ? { tone: "bad" as const, text: "API OFFLINE", title: t("The dashboard cannot reach maq-api") }
    : health.data
      ? { tone: "ok" as const, text: "API CONNECTED", title: t(live === "live" ? "Connected; receiving change notifications" : "Connected; refreshing on an interval") }
      : { tone: "neutral" as const, text: "API …", title: t("Checking the API") };
  const location = useLocation();
  const build = health.data?.build;
  const search = new URLSearchParams(location.search);
  const current = currentNavItem(location.pathname, search);
  const area = currentArea(location.pathname, search);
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
  if (search.get("window") === "1") {
    return (
      <div className="min-h-full">
        <header className="sticky top-0 z-30 flex min-h-12 flex-wrap items-center gap-2 border-b border-line bg-canvas px-4 py-1.5">
          <BrandMark className="size-7 shrink-0" glow={false} />
          <span className="mr-auto text-[15px] font-semibold text-ink" data-testid="current-area">{current ? t(current.label) : "TECHI Quant"}</span>
          <UtcClock /><PrimaryPill /><ScalpingPill /><ExecutionDisabledBadge />
        </header>
        <ControlStateRibbon />
        <main className="px-4 py-4"><SessionWarning /><PageTitles.Provider value={[current?.label ?? ""]}>{children}</PageTitles.Provider></main>
      </div>
    );
  }
  return (
    <div className="flex min-h-full">
      {/* tablet: icon rail; desktop: full sidebar unless collapsed */}
      <aside className={cx("sticky top-0 hidden h-screen shrink-0 flex-col border-r border-line bg-sidebar md:flex", collapsed ? "w-20" : "w-20 xl:w-62")}>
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
          <aside className="relative flex h-full w-72 max-w-[85vw] flex-col border-r border-line bg-sidebar pb-[env(safe-area-inset-bottom)]">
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
        <header className="sticky top-0 z-30 border-b border-line bg-canvas">
          <div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2 md:min-h-16 lg:px-6 2xl:px-7">
            <button type="button" aria-label={t("Open navigation")} onClick={() => setOpen(true)} className="grid size-10 place-items-center rounded-md text-ink-2 hover:bg-surface-2 md:hidden">
              <Menu className="size-5" />
            </button>
            <div className="min-w-0 truncate" data-testid="current-area">
              <span className="text-xl font-semibold text-ink">{area ? t(area.group) : "TECHI Quant"}</span>
              {current && current.label.toLowerCase() !== area?.group.toLowerCase() && <span className="sr-only"> {t(current.label)}</span>}
            </div>
            <div className="ml-auto flex items-center gap-2 sm:order-last sm:ml-0">
              <ExecutionDisabledBadge />
              <LanguageSwitch />
              <span className="hidden sm:inline-flex"><SessionControls /></span>
            </div>
            {/* the link states: their own scrollable row on a phone, inline from sm up; never hidden */}
            <div className="order-last -mx-1 flex w-full items-center gap-2 overflow-x-auto px-1 [scrollbar-width:none] sm:order-none sm:mx-0 sm:ml-auto sm:w-auto sm:px-0">
              <UtcClock />
              <PrimaryPill />
              <ScalpingPill />
              <BinancePill />
              <ActiveExecutionsIndicator />
              {/* a working link to the API needs no attention: its words are for a screen reader, a broken one is shown to everybody */}
              {api.tone === "bad" ? <Badge tone="bad" title={api.title}>{api.text}</Badge> : <span className="sr-only" title={api.title}>{api.text}</span>}
            </div>
          </div>
        </header>
        {location.pathname !== "/health" && location.pathname !== "/scheduler" && <ControlStateRibbon />}{/* those two list the whole state */}
        <CredentialStoreBanner />
        <main className="w-full flex-1 px-4 py-4 pb-24 md:pb-6 lg:px-6 lg:py-6 2xl:px-7">
          <SessionWarning />
          <AreaTabs />
          <PageTitles.Provider value={[area?.group ?? "", current?.label ?? ""]}>
            {area?.group === "Settings" ? <div className="grid items-start gap-4 xl:grid-cols-[17rem_minmax(0,1fr)]"><SettingsNav /><div className="min-w-0">{children}</div></div> : children}
          </PageTitles.Provider>
        </main>
        <footer className="hidden flex-wrap gap-x-2 border-t border-line px-6 py-3 text-[11px] text-ink-3 md:flex">
          <span>TECHI Quant</span>
          <span>·</span>
          <span className="font-mono" title={build?.commit ?? t("no git metadata")}>
            {build ? `${build.build}${build.branch ? ` (${build.branch})` : ""}` : health.data ? t("build UNKNOWN") : t("build …")}
          </span>
          {health.data?.restart_required && <span className="text-amber-500">· {t("restart required")}</span>}
          <span>· {t("based on multi-agent-quant (MIT) · trading execution disabled")}</span>
        </footer>
      </div>

      {/* phone tab bar */}
      <nav aria-label={t("Quick navigation")} className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-line bg-sidebar pb-[env(safe-area-inset-bottom)] md:hidden">
        {MOBILE_TABS.map(({ area: name, label }) => {
          const target = NAV_GROUPS.find((g) => g.group === name)!;
          const active = target === area;
          return (
            <Link key={name} to={target.items[0]!.to} aria-current={active ? "page" : undefined}
              className={cx("flex min-h-16 flex-col items-center justify-center gap-1 text-[11px] font-medium", active ? "text-ink shadow-[inset_0_2px_0_var(--action)]" : "text-ink-3")}>
              <target.icon className="size-5" strokeWidth={1.75} aria-hidden />
              {t(label)}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
