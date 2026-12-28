import { Menu, X } from "lucide-react";
import { CredentialStoreBanner, SessionControls } from "../lib/auth";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useAgents, useBroker, useHealth, useLiveTicks, useLiveUpdates, useManagerList, useMarketState } from "../api/hooks";
import { managementNote } from "../api/types";
import { localZoneName } from "../lib/format";
import { useLanguage, useT } from "../lib/i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { statusStyle, type Tone } from "../lib/status";
import { shortName } from "../lib/terminals";
import { Badge, cx, ExecutionDisabledBadge, PageTitles, StatusDot } from "./ui";
import { ControlStateBanner } from "./ControlState";
import { Icon, type IconName } from "./icons";
import { SettingsNav } from "./kit";
import { SessionWarning } from "./SessionWarning";
import { BrandMark } from "./BrandMark";
import { useAssistantDock } from "./assistant/dock";
import { useOperatorActions } from "../pages/Actions";

export interface NavItem {
  to: string;
  label: string;
  /** Active-state rule for a link that shares its path with another (e.g. two views of one page); default: the path. */
  match?: (pathname: string, search: URLSearchParams) => boolean;
  /** a number after the name of the view */
  count?: "campaigns" | "candidates" | "agents";
}

/** One of the nine areas of the sidebar. Its views stand as one row of choices above the content (none when the area is one page). */
export interface NavGroup {
  group: string;
  icon: IconName;
  items: NavItem[];
}

const under = (base: string) => (p: string) => p === base || p.startsWith(`${base}/`);
/** One view of a page that has several: ``?view=``; the first one has none. */
const view = (base: string, id: string | null) => (p: string, q: URLSearchParams) => p === base && (q.get("view") ?? null) === id;

const SIGNAL_FILTERS = ["instrument", "timeframe", "agent", "outcome", "risk", "date_from", "date_to"];
/** The approved design (Figma V3.1): nine areas and the views of each, in its order. Every earlier address still opens (App.tsx). */
export const NAV_GROUPS: NavGroup[] = [
  { group: "Overview", icon: "grid", items: [{ to: "/", label: "Overview" }] },
  { group: "Trading Terminal", icon: "candle", items: [{ to: "/trading", label: "Trading terminal", match: (p) => under("/trading")(p) || under("/charts")(p) }] },
  { group: "Research & Learning", icon: "flask", items: [
    { to: "/research", label: "Overview@research", match: (p, q) => view("/research", null)(p, q) && !q.get("campaign") },
    { to: "/research?view=campaigns", label: "Campaigns", count: "campaigns", match: (p, q) => view("/research", "campaigns")(p, q) || (p === "/research" && !!q.get("campaign") && !q.get("view")) || under("/research/campaigns")(p) },
    { to: "/research?view=lifecycle", label: "Lifecycle", match: view("/research", "lifecycle") },
    { to: "/research?view=lessons", label: "Lessons and hypotheses", match: view("/research", "lessons") },
    { to: "/research?view=candidates", label: "Candidates", count: "candidates", match: view("/research", "candidates") },
    { to: "/research?view=backtests", label: "Backtests and datasets", match: view("/research", "backtests") },
    { to: "/research?view=history", label: "History", match: view("/research", "history") },
    { to: "/advanced", label: "Tools and archive" },
    { to: "/research/new", label: "New campaign" },
  ] },
  { group: "Strategies", icon: "layers", items: [
    { to: "/strategies", label: "Versions", match: (p, q) => under("/strategies")(p) && !["research", "manager", "versions", "learning"].includes(q.get("tab") ?? "") },
    { to: "/strategies?tab=research", label: "Research results", match: (p, q) => p === "/strategies" && q.get("tab") === "research" },
    { to: "/control", label: "EA PAPER portfolios" },
    { to: "/strategies?tab=manager", label: "Strategy manager", match: (p, q) => p === "/strategies" && ["manager", "versions", "learning"].includes(q.get("tab") ?? "") },
    { to: "/router", label: "Assignment" },
  ] },
  { group: "AI & Fusion", icon: "cpu", items: [
    { to: "/signals", label: "Decision chain", match: (p, q) => view("/signals", null)(p, q) && !SIGNAL_FILTERS.some((k) => q.get(k)) },
    { to: "/agents", label: "Agents", count: "agents", match: (p) => under("/agents")(p) || under("/runs")(p) },
    { to: "/signals?view=history", label: "Signal history", match: (p, q) => view("/signals", "history")(p, q) || p.startsWith("/signals/") || (view("/signals", null)(p, q) && SIGNAL_FILTERS.some((k) => q.get(k))) },
    { to: "/signals?view=usage", label: "Usage and cost", match: view("/signals", "usage") },
    { to: "/scheduler", label: "Scheduler" },
    { to: "/diagnostics", label: "Controls" },
  ] },
  { group: "Risk Management", icon: "shield", items: [{ to: "/risk", label: "Risk Center" }] },
  { group: "System", icon: "pulse", items: [{ to: "/health", label: "System Health", match: (p) => p === "/health" || p === "/terminals" || p === "/executions" }] },
  { group: "Operator Actions", icon: "inbox", items: [{ to: "/actions", label: "Operator actions" }] },
  { group: "Settings", icon: "gear", items: [
    { to: "/settings", label: "Preferences", match: (p) => p === "/settings" }, { to: "/settings/security", label: "Security" }, { to: "/settings/mt5-accounts", label: "MT5 accounts" },
    { to: "/settings/scalping", label: "Scalping configuration" }, { to: "/settings/assistant", label: "AI Assistant" }, { to: "/settings/ai-providers", label: "AI Providers" }, { to: "/settings/ai-models", label: "AI Models" }, { to: "/settings/ai-profiles", label: "AI Profiles" },
    { to: "/settings/schedule", label: "Analysis and schedule" }, { to: "/settings/config-history", label: "Configuration history" }, { to: "/settings/maintenance", label: "Maintenance" },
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
        <div>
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

/** The same number on the phone tab bar. */
function PhoneActions() {
  const count = useOperatorActions().data?.count ?? 0;
  return count > 0 ? <span className="num absolute -right-3.5 -top-2 grid h-4 min-w-4 place-items-center rounded-full bg-surface-2 px-1 text-[10px] font-semibold text-ink" aria-hidden>{count > 99 ? "99+" : count}</span> : null;
}

function NavItems({ onNavigate, collapsed = false }: { onNavigate?: () => void; collapsed?: boolean }) {
  const t = useT();
  const location = useLocation();
  const active = currentArea(location.pathname, new URLSearchParams(location.search));
  return (
    <nav aria-label={t("Main")} className="flex flex-1 flex-col gap-1 overflow-y-auto px-3 py-4">
      {NAV_GROUPS.map((area) => {
        const { group, items, icon } = area;
        const current = area === active;
        return (
          <Link key={group} to={items[0]!.to} onClick={onNavigate} aria-current={current ? "page" : undefined}
            title={collapsed ? t(group) : undefined} aria-label={collapsed ? t(group) : undefined}
            className={cx("relative flex h-10 shrink-0 items-center gap-3 rounded-lg px-3 text-sm font-medium", collapsed && "justify-center px-0",
              current ? "bg-surface-2 text-ink" : "text-ink-3 hover:bg-surface-2 hover:text-ink")}>
            <Icon name={icon} className="shrink-0" />
            {!collapsed && <span className="truncate">{t(group)}</span>}
            {group === "Operator Actions" && <ActionsBadge collapsed={collapsed} />}
          </Link>
        );
      })}
    </nav>
  );
}

/** The views of the current area, above its content: one row of choices (Figma "seg"). */
const COUNT = { campaigns: CampaignCount, candidates: CandidateCount, agents: AgentCount } as const;
function ViewCount({ of }: { of: keyof typeof COUNT }) {
  const Count = COUNT[of];
  return <Count />;
}
const shownCount = (n: number | string | undefined) => (n === undefined ? null : <span className="num">&nbsp;· {n}</span>);
function CampaignCount() {
  return shownCount(useQuery({ queryKey: ["research-campaigns"], queryFn: api.researchCampaigns, staleTime: 60_000 }).data?.campaigns.filter((c) => c.status !== "cancelled").length);
}
function CandidateCount() {
  return shownCount(useManagerList({ view: "active" }).data?.versions.filter((v) => v.research?.development === "pass").length);
}
function AgentCount() {
  const enabled = useAgents().data?.filter((a) => a.role === "research" && a.enabled);
  return shownCount(enabled && `${enabled.filter((a) => a.activity !== "error").length}/${enabled.length}`);
}

function AreaTabs() {
  const t = useT();
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const area = currentArea(location.pathname, search);
  if (!area || area.items.length < 2 || area.group === "Settings") return null; // the settings have their own grouped navigation
  const items = area.items.filter((i) => i.to !== "/research/new" || location.pathname === "/research/new"); // the form is a view only while it is open
  const action = area.group === "Research & Learning" && location.pathname !== "/research/new";
  return (
    <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">
      <nav aria-label={t("Pages of this area")} className={cx("h-8 max-w-full max-sm:h-11 overflow-x-auto rounded-lg border border-line bg-surface-2 p-0.5 [scrollbar-width:none]", action ? "inline-flex" : "flex w-full")}>
        {items.map((item) => {
          const active = isNavActive(item, location.pathname, search);
          return (
            <Link key={item.to} to={item.to} aria-current={active ? "page" : undefined}
              className={cx("inline-flex items-center whitespace-nowrap rounded-md px-3 text-[13px] font-medium", active ? "bg-surface text-ink ring-1 ring-inset ring-line" : "text-ink-3 hover:text-ink")}>
              {t(item.label)}{item.count && <ViewCount of={item.count} />}
            </Link>
          );
        })}
      </nav>
      {action && <Link to="/research/new" className="ml-auto inline-flex h-8 items-center rounded-lg bg-action px-3 max-sm:h-11 text-[13px] font-medium text-on-action hover:bg-action-hover">{t("New campaign")}</Link>}
    </div>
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
    </span>
  );
}

/** The header's status pills share one shape (V3.1 §4: 32 px, fully round). */
const PILL = "inline-flex h-8 shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-line bg-surface px-3 text-[13px] text-ink-3 max-sm:gap-1 max-sm:px-2";

function SidebarFooter({ collapsed, onToggle }: { collapsed: boolean; onToggle?: () => void }) {
  const t = useT();
  return (
    <div className={cx("space-y-3 border-t border-line py-4 text-xs text-ink-3", collapsed ? "px-2" : "px-5")}>
      {!collapsed && (
        <div>
          <div className="mb-1 font-medium text-ink">{t("Broker writes locked in code")}</div>
          <p>{t("PAPER and monitoring only. No order can be sent to a broker.")}</p>
        </div>
      )}
      {onToggle && (
        <button type="button" onClick={onToggle} aria-label={t(collapsed ? "Expand sidebar" : "Collapse sidebar")}
          className={cx("flex h-8 w-full items-center gap-2 rounded-md text-xs text-ink-3 hover:text-ink", collapsed && "justify-center")}>
          <Icon name="back" className={collapsed ? "rotate-180" : undefined} />
          {!collapsed && t("Collapse")}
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

function useNow(everyMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), everyMs);
    return () => window.clearInterval(id);
  }, [everyMs]);
  return now;
}

/** One format for both terminals (operator 2026-12-22: "0.1 s" next to "3 s" read as two units and moved the bar): whole
 *  seconds, "<1 s" below one second, then minutes and hours. */
export const ageText = (seconds: number) => (seconds < 1 ? "<1 s" : seconds < 120 ? `${Math.round(seconds)} s` : seconds < 7200 ? `${Math.round(seconds / 60)} min` : `${Math.round(seconds / 3600)} h`);

/** Whether XAUUSD trades now, from the primary terminal's own classification of its quote. */
function MarketPill() {
  const t = useT();
  const quote = useMarketState().data?.instruments.find((q) => q.instrument === "XAUUSD");
  const state = quote?.freshness;
  const [tone, words]: [Tone | "closed", string] = state === "fresh" ? ["ok", "XAUUSD open"] : state === "market_closed" ? ["closed", "Market closed"] : state === "stale" ? ["warn", "XAUUSD quote stale"] : ["neutral", "XAUUSD unknown"];
  return <span className={cx(PILL, "max-xl:hidden")}>{tone === "closed" ? <i className="size-2 shrink-0 rounded-full border-[1.5px] border-dotted border-ink-3" aria-hidden /> : <StatusDot tone={tone} />}{t(words)}</span>;
}

/** One price terminal: its short name, its state and the age of what it says. The words are in the title and for a screen reader. */
function TerminalPill({ name, state, age, freshFor, title, stale = false }: { stale?: boolean; name: string; state: string | null; age: number | null; freshFor: number; title: string }) {
  const t = useT();
  const style = statusStyle(state);
  const old = state === "connected" && ((age !== null && age > freshFor) || stale);
  return (
    <span className={PILL} title={title}>
      <StatusDot tone={old ? "warn" : style.tone} />{name}
      {/* a fixed width: the bar never moves when the age changes length ("<1 s", "12 s", "2 min") */}
      <b data-age className={cx("num font-medium", state === "connected" && age !== null && "inline-block min-w-[3.25rem] text-right", old ? "text-amber-300" : "text-ink")}>{state === "connected" && age !== null ? ageText(age) : t(style.label)}</b>
      <span className="sr-only">{title}</span>
    </span>
  );
}

/** The primary terminal (Intraday): how long ago the API last read it (it polls every 2 s). */
function PrimaryPill() {
  const t = useT();
  const broker = useBroker();
  const now = useNow();
  const quote = useMarketState().data?.instruments.find((q) => q.instrument === "XAUUSD");
  const data = broker.data;
  const note = managementNote(data);
  const age = data?.checked_at ? Math.max(0, (now - Date.parse(data.checked_at)) / 1000) : null;
  const words = data ? `MT5 ${t(`${data.state.replace("_", " ")}@mt5`)}${note ? ` · ${t(note)}` : ""}` : "MT5 …";
  const more = note === "not managed" ? ` · ${t("No MT5 account is active in Settings → MT5 Accounts: the terminal keeps its last login")}` : data?.detail ? ` · ${data.detail}` : "";
  return <TerminalPill name={shortName("primary", data?.account?.login_masked)} state={data?.state ?? (broker.isError ? "error" : null)} age={age === null ? null : Math.max(1, Math.round(age))} freshFor={10} stale={quote?.freshness === "stale"} title={`${words} · ${t("time since the server last read this terminal")}${quote?.freshness === "stale" ? ` · ${t("the XAUUSD quote is stale")}` : ""}${more}`} />;
}

/** The scalping terminal: the age of its latest quote. The live stream moves it; the read is only its base. Nothing when the server has no such source. */
function ScalpingPill() {
  const t = useT();
  const quotes = useLiveTicks(60_000, "ea-scalping");
  const now = useNow();
  const data = quotes.data;
  if (!data?.source) return null;
  const time = data.ticks.find((x) => x.instrument === "XAUUSD")?.time;
  const age = time ? Math.max(0.1, (now - Date.parse(time)) / 1000) : null;
  return <TerminalPill name={shortName("ea-scalping", data.source.account_login_masked)} state={data.state} age={age} freshFor={75} title={t("age of the latest XAUUSD quote")} />;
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
      <span className={language === "en" ? "font-medium text-ink" : "text-ink-3"}>EN</span>
      <span className="text-ink-3">/</span>
      <span className={language === "sq" ? "font-medium text-ink" : "text-ink-3"}>SQ</span>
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
  const search = new URLSearchParams(location.search);
  const current = currentNavItem(location.pathname, search);
  const area = currentArea(location.pathname, search);
  useEffect(() => setOpen(false), [location.pathname]);
  const alone = search.get("window") === "1"; // an engine's own window: no navigation and no assistant
  const { frame, ...assistant } = useAssistantDock({ path: location.pathname, area: area?.group ?? null, view: current?.label ?? null, campaign: search.get("campaign") }, !alone);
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
  if (alone) {
    return (
      <div className="min-h-full">
        <header className="sticky top-0 z-30 flex min-h-12 flex-wrap items-center gap-2 border-b border-line bg-canvas px-4 py-1.5">
          <BrandMark className="size-7 shrink-0" glow={false} />
          <span className="mr-auto text-[15px] font-semibold text-ink" data-testid="current-area">{current ? t(current.label) : "TECHI Quant"}</span>
          <UtcClock /><PrimaryPill /><ScalpingPill /><ExecutionDisabledBadge />
        </header>
        <main className="px-4 py-4"><SessionWarning /><ControlStateBanner /><PageTitles.Provider value={[current?.label ?? ""]}>{children}</PageTitles.Provider></main>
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
            <div className="flex items-center gap-3 border-t border-line px-3 py-2" aria-label={t("Session")}><LanguageSwitch /><SessionControls /></div>
            <SidebarFooter collapsed={false} />
          </aside>
        </div>
      )}

      <div className={cx("flex min-w-0 flex-1 flex-col", frame.column)}>
        <header className="sticky top-0 z-30 border-b border-line bg-canvas">
          <div className="flex min-h-14 items-center gap-x-3 gap-y-2 px-4 py-2 max-sm:gap-x-1 max-sm:pl-1.5 sm:flex-wrap md:min-h-[63px] lg:px-6 2xl:px-7">
            <button type="button" aria-label={t("Open navigation")} onClick={() => setOpen(true)} className="grid h-10 w-9 shrink-0 place-items-center rounded-md text-ink-2 hover:bg-surface-2 md:hidden">
              <Menu className="size-5" />
            </button>
            <div className="min-w-0 truncate" data-testid="current-area">
              <span className="text-xl font-semibold text-ink max-sm:text-[17px]">{area ? t(area.group) : "TECHI Quant"}</span>
              {current && current.label.toLowerCase() !== area?.group.toLowerCase() && <span className="sr-only"> {t(current.label)}</span>}
            </div>
            <div className="ml-auto flex max-w-full items-center gap-2 overflow-x-auto max-sm:shrink-0 max-sm:gap-1.5 max-sm:pl-1.5 [scrollbar-width:none]">
              {assistant.launcher}
              <span className="hidden 2xl:inline-flex"><UtcClock /></span>
              <MarketPill />
              <PrimaryPill />
              <ScalpingPill />
              <ExecutionDisabledBadge />
              <span className="hidden sm:inline-flex"><LanguageSwitch /></span>
              {/* a working link to the API needs no attention: its words are for a screen reader, a broken one is shown to everybody */}
              {api.tone === "bad" ? <Badge tone="bad" title={api.title}>{api.text}</Badge> : <span className="sr-only" title={api.title}>{api.text}</span>}
            </div>
          </div>
        </header>
        <CredentialStoreBanner />
        <div className={frame.row}>
        <main {...frame.main} className={cx("w-full min-w-0 px-4 py-4 pb-24 md:pb-6 lg:px-6 lg:py-6 2xl:p-7", frame.size)}><div ref={frame.content}>
          <div data-keep="stop" data-banner="" className={frame.banners}><SessionWarning /><ControlStateBanner /></div>
          <AreaTabs />
          <PageTitles.Provider value={[area?.group ?? "", current?.label ?? ""]}>
            {area?.group === "Settings" ? <div className="grid items-start gap-4 2xl:grid-cols-12"><div className="min-w-0 2xl:col-span-3"><SettingsNav foot={<SessionControls />} /></div><div className="min-w-0 2xl:col-span-9">{children}</div></div> : children}
          </PageTitles.Provider>
        </div></main>
        {assistant.panel}
        </div>
      </div>

      {/* phone tab bar */}
      <nav aria-label={t("Quick navigation")} className={cx("fixed inset-x-0 bottom-0 z-40 grid border-t border-line bg-sidebar pb-[env(safe-area-inset-bottom)] md:hidden", assistant.tab ? "grid-cols-6" : "grid-cols-5")}>
        {MOBILE_TABS.map(({ area: name, label }) => {
          const target = NAV_GROUPS.find((g) => g.group === name)!;
          const active = target === area;
          return (
            <Link key={name} to={target.items[0]!.to} aria-current={active ? "page" : undefined}
              className={cx("flex min-h-16 flex-col items-center justify-center gap-1 text-[11px] font-medium", active ? "text-ink shadow-[inset_0_2px_0_var(--action)]" : "text-ink-3")}>
              <span className="relative"><Icon name={target.icon} />{name === "Operator Actions" && <PhoneActions />}</span>
              {t(label)}
            </Link>
          );
        })}
        {assistant.tab}
      </nav>
    </div>
  );
}
