// F8 / F14 (fusion plan, 2026-12-09) and V3.1 (2026-12-21): nine areas with their pages as tabs; every former route still resolves (table below); MT5 appears once, as Accounts and terminals with
// the account card of the former /mt5 page; the strategy page reads the dossier and the manager only.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ManagerVersionDetail, StrategyDossier } from "../api/types";
import { NAV, NAV_GROUPS, currentArea, currentNavItem } from "../components/Layout";
import { applyQueryPolicy, followsLiveUpdates } from "../lib/queryPolicy";
import { json, mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const VID = "e".repeat(64);

const AREAS = ["Overview", "Trading Terminal", "Research & Learning", "Strategies", "AI & Fusion", "Risk Management", "System", "Operator Actions", "Settings"];

describe("navigation (V3.1: nine areas)", () => {
  it("lists every page once, in one of the nine areas", () => {
    expect(NAV_GROUPS.map((g) => g.group)).toEqual(AREAS);
    const paths = NAV.map((i) => i.to);
    expect(new Set(paths).size).toBe(paths.length);
    expect(paths).toEqual(expect.arrayContaining(["/settings/security", "/router", "/advanced", "/control", "/health", "/actions", "/scheduler"]));
  });

  it("the sidebar is the nine areas; the pages of the open area are tabs, with only the current one marked", async () => {
    mockApi(scenarios.loaded);
    renderApp("/advanced?tab=legacy");
    const navs = await screen.findAllByRole("navigation", { name: "Main" });
    for (const nav of navs) expect(within(nav).getAllByRole("link")).toHaveLength(9);
    const full = navs[navs.length - 1]!;
    expect(within(full).getByRole("link", { name: "Research & Learning" })).toHaveAttribute("aria-current", "page");
    expect(within(full).getByRole("link", { name: "Settings" })).not.toHaveAttribute("aria-current");
    const tabs = screen.getByRole("navigation", { name: "Pages of this area" });
    expect(within(tabs).getAllByRole("link").map((l) => l.textContent)).toEqual([
      "Overview", expect.stringMatching(/^Campaigns/), "Lifecycle", "Lessons and hypotheses", expect.stringMatching(/^Candidates/), "Backtests and datasets", "History", "Tools and archive",
    ]);
    expect(within(tabs).getByRole("link", { name: "Tools and archive" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Overview" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "New campaign" })).toHaveAttribute("href", "/research/new");
  });

  it("an area of one page has no tabs, and its title is written once", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Overview", level: 1 })).toHaveClass("sr-only"); // the header shows it
    expect(screen.queryByRole("navigation", { name: "Pages of this area" })).toBeNull();
  });

  it("finds the page and the area of a sub-path", () => {
    const none = new URLSearchParams();
    expect(currentNavItem("/advanced", new URLSearchParams("tab=jobs"))?.label).toBe("Tools and archive");
    expect(currentNavItem("/settings/ai-models", none)?.label).toBe("AI Models");
    expect(currentNavItem("/strategies/abc", none)?.label).toBe("Versions");
    expect(currentArea("/runs/run-1", none)?.group).toBe("AI & Fusion");
    expect(currentArea("/no-such-page", none)).toBeUndefined();
  });
});

// Every route of the dashboard before F8/F9/F14 (App.tsx at 1e14368), the ones V3.1 replaced and the legacy ?tab= links: each resolves to one of
// the nine areas (the header names it) and to one of its views (the row above the content), never to "Page not found".
const ROUTES: Array<[string, string, string]> = [
  ["/", "Overview", ""],
  ["/actions", "Operator Actions", ""],
  ["/agents", "AI & Fusion", "Agents"],
  ["/agents/gpt", "AI & Fusion", "Agents"],
  ["/diagnostics", "AI & Fusion", "Controls"],
  ["/runs/run-1", "AI & Fusion", "Agents"],
  ["/factory", "Strategies", "Strategy manager"],
  ["/factory?tab=lab", "Research & Learning", "Overview"],
  ["/factory?tab=strategies", "Strategies", "Strategy manager"],
  ["/factory?tab=cost-profiles", "Research & Learning", "Tools and archive"],
  ["/factory?tab=evidence", "Research & Learning", "Tools and archive"],
  ["/research", "Research & Learning", "Overview"],
  ["/research?campaign=rc-1", "Research & Learning", "Campaigns"],
  ["/research?tab=jobs", "Research & Learning", "Tools and archive"],
  ["/research?tab=learning", "Strategies", "Strategy manager"],
  ["/research?tab=legacy", "Research & Learning", "Tools and archive"],
  ["/strategies", "Strategies", "Versions"],
  ["/learning", "Strategies", "Strategy manager"],
  ["/advanced", "Research & Learning", "Tools and archive"],
  ["/mt5", "System", ""],
  ["/charts", "Trading Terminal", ""],
  ["/charts/scalping", "Trading Terminal", ""],
  ["/router", "Strategies", "Assignment"],
  ["/terminals", "System", ""],
  ["/scheduler", "AI & Fusion", "Scheduler"],
  ["/signals", "AI & Fusion", "Decision chain"],
  ["/signals?outcome=BUY", "AI & Fusion", "Signal history"],
  ["/signals/sig-1", "AI & Fusion", "Signal history"],
  ["/risk", "Risk Management", ""],
  ["/trading", "Trading Terminal", ""],
  ["/control", "Strategies", "EA PAPER portfolios"],
  ["/health", "System", ""],
  ["/settings", "Settings", ""],
  ["/settings/assistant", "Settings", ""],
  ["/settings/ai-providers", "Settings", ""],
  ["/settings/ai-models", "Settings", ""],
  ["/settings/ai-profiles", "Settings", ""],
  ["/settings/config-history", "Settings", ""],
  ["/settings/mt5-accounts", "Settings", ""],
  ["/settings/security", "Settings", ""],
];

describe("every former route still resolves (F9: no route lost)", () => {
  it.each(ROUTES)("%s -> %s %s", async (route, area, tab) => {
    mockApi(scenarios.loaded);
    renderApp(route);
    await waitFor(() => expect(screen.getByTestId("current-area")).toHaveTextContent(area));
    if (tab) await waitFor(() => expect(screen.getByRole("navigation", { name: "Pages of this area" }).querySelector("[aria-current=page]")).toHaveTextContent(tab));
    expect(screen.queryByText("Page not found")).toBeNull();
  });

  it("an unknown path is still a 404 page", async () => {
    mockApi(scenarios.loaded);
    renderApp("/no-such-page");
    expect(await screen.findByRole("heading", { name: "Page not found", level: 1 })).toBeInTheDocument();
  });
});

describe("Accounts and terminals (F8)", () => {
  it("belong to System; credentials stay in Settings", () => {
    expect(currentArea("/terminals", new URLSearchParams())?.group).toBe("System");
    expect(NAV.map((i) => i.to)).not.toContain("/mt5");
    expect(NAV.filter((i) => /MT5/.test(i.label)).map((i) => i.to)).toEqual(["/settings/mt5-accounts"]);
  });

  it("/mt5 redirects to the MT5 gateway tab, with the account card on top", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Record<string, any>;
    data.broker.terminal_connected = true;
    data.broker.terminal_build = 6323;
    mockApi(data);
    renderApp("/mt5");
    expect(await screen.findByRole("heading", { name: "Accounts and terminals" })).toBeInTheDocument();
    expect(await screen.findByTestId("mt5-account-card")).toBeInTheDocument();
    expect(screen.getByText("Open P/L")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "MT5 gateway and broker activity" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Terminal & gateway")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage DEMO accounts" })).toHaveAttribute("href", "/settings/mt5-accounts");
  });

  it("/terminals shows the account card and the terminals tab (old ?terminal= links keep working)", async () => {
    mockApi(scenarios.loaded);
    renderApp("/terminals");
    expect(await screen.findByTestId("mt5-account-card")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Terminals" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Explicit routing, fail closed")).toBeInTheDocument();
  });
});

describe("Strategy lifecycle: Learning tab (F9)", () => {
  it("/learning opens the Learning tab of the Strategy Manager", async () => {
    mockApi(scenarios.loaded);
    renderApp("/learning");
    expect(await screen.findByRole("tab", { name: "Learning" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("heading", { name: "Strategy manager" })).toBeInTheDocument();
  });
});

// ------------------------------------------------------------------------------------------ F14
const DETAIL = {
  version_id: VID, strategy_id: "SF-SYN-001", version: "0.4", status: "RESEARCH", engine: "agent_quant_mt5", instrument: "XAUUSD",
  timeframe: "M5", type: "momentum", backtest_ready: true, blockers: [], open_conventions: 0, registered_at: "2026-11-26T00:39:00Z",
  registered_by: "op", source_file: "generated:campaign-syn", spec: {}, family: "trend_following", campaign: "campaign-syn",
  lifecycle: {
    version_id: VID, state: "backtested", source: "evidence",
    derived: { state: "backtested", basis: "trial #9", basis_msg: null, trial_rows: [9], passing_trial: null, campaign: null, results_event: null },
    actions: [], events: [], holdout: [],
    paper: { started_at: null, active_weeks: 0, closed_trades: null, trades_source: "not_started", min_weeks: 8, min_closed_trades: 100, met: false },
    assignments: [], runtime: false,
  },
  backtests: [{ row: 9, verdict: "FAIL", campaign: "campaign-syn", corrected_dsr_n: 3, corrected_dsr_max: 0.2 }],
} as unknown as ManagerVersionDetail;

const DOSSIER = {
  strategy_version: VID, lifecycle_state: "backtested", promotion: "not eligible", lessons: [], experiments: [], hypotheses: [],
  validations: {}, dsr: {}, qualification: null, generator_context: { preview: {}, firewall: {}, sent: false },
  comparison: { strategies: [] }, lifecycle_trace: null,
} as unknown as StrategyDossier;

const MANAGER_LIST = {
  view: "active", total: 0, archived: 0, reauth_expires_at: null, drafts: [], versions: [],
  facets: { state: [], family: [], timeframe: [], campaign: [], verdict: [] },
};

describe("one strategy page (F14)", () => {
  it("reads only the dossier and the manager endpoints, never /factory/research or /factory/strategies", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      [`factory/manager/versions/${VID}`]: DETAIL, [`research/strategies/${VID}`]: DOSSIER, "factory/manager": MANAGER_LIST,
      [`factory/promotion/${VID}`]: json({ detail: "Not Found" }, 404),
    });
    renderApp(`/strategies/${VID}`);
    expect((await screen.findAllByText("SF-SYN-001 v0.4")).length).toBeGreaterThan(0);
    expect(await screen.findByText("not eligible")).toBeInTheDocument(); // the dossier
    expect(screen.getAllByText("#9 FAIL").length).toBeGreaterThan(0);  // the manager detail
    expect(screen.getByText("No specification in this record")).toBeInTheDocument();
    expect(screen.getByTestId("current-area")).toHaveTextContent("Strategies");
    const paths = calls.map((c) => c.url.split("?")[0]);
    expect(paths).toContain(`/api/v1/research/strategies/${VID}`);
    expect(paths).toContain(`/api/v1/factory/manager/versions/${VID}`);
    expect(paths.filter((p) => p === "/api/v1/factory/research" || p === "/api/v1/factory/strategies")).toEqual([]);
  });

  it("says a version without accepted evidence has no dossier yet (a 404 is not an error)", async () => {
    mockApi(scenarios.loaded, { [`factory/manager/versions/${VID}`]: DETAIL, "factory/manager": MANAGER_LIST });
    renderApp(`/strategies/${VID}`);
    expect(await screen.findByText("No research dossier yet")).toBeInTheDocument();
  });

  it("refuses a malformed id without a request and an unknown one as unknown", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/strategies/not-a-hash");
    expect(await screen.findByText("Unknown strategy version")).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("factory/manager/versions"))).toBe(false);
  });

  it("the Strategy Manager list links each version to its page and does not request /factory/research", async () => {
    const list = { ...MANAGER_LIST, total: 1, versions: [{
      version_id: VID, strategy_id: "SF-SYN-001", version: "0.4", program: "p", program_family: "x", family: null, campaign: null, instrument: "XAUUSD",
      timeframe: "M5", engine: "agent_quant_mt5", source: "generated", registered_at: "2026-11-26T00:39:00Z", state: "backtested",
      state_source: "evidence", archived: false, trials: 1, verdict: "FAIL", trial_row: 9, dsr_max: 0.2 }] };
    const { calls } = mockApi(scenarios.loaded, { "factory/manager": list, [`factory/manager/versions/${VID}`]: DETAIL });
    renderApp("/strategies?tab=manager");
    await userEvent.click(await screen.findByRole("button", { name: /SF-SYN-001 v0.4/ }));
    expect(await screen.findByRole("link", { name: "Open strategy page" })).toHaveAttribute("href", `/strategies/${VID}`);
    expect(calls.some((c) => c.url.startsWith("/api/v1/factory/research"))).toBe(false);
  });

  it("the dossier query is never polled and not refreshed by the change stream", () => {
    const out = applyQueryPolicy({ queryKey: ["research-dossier", VID], refetchInterval: 60_000, staleTime: 0 });
    expect((out.refetchInterval as unknown as (q: unknown) => unknown)({ state: {} })).toBe(false);
    expect(out.staleTime).toBeGreaterThanOrEqual(5 * 60_000);
    expect(followsLiveUpdates(["research-dossier", VID])).toBe(false);
  });
});
