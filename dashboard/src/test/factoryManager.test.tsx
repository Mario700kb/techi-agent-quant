// v03.5.0 Strategy Manager + lifecycle panel: list, archived view, drafts, compare, transitions with reason +
// reauth, blocked actions with the server's reason, no promotion button for a failed version, counters, Albanian.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DraftDetail, LifecycleView, ManagerList, ManagerVersionDetail, ResearchOverview } from "../api/types";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;
const PASSED = "a".repeat(64);
const FAILED = "b".repeat(64);
const DRAFT = "c".repeat(32);

function row(id: string, over: Partial<ManagerList["versions"][number]>): ManagerList["versions"][number] {
  return {
    version_id: id, strategy_id: "SF-XAU-M15-MOM-001-C07-01", version: "0.4", program: "SF-XAU-M15-MOM-001", program_family: "SF-XAU-MOM-001",
    family: "trend_following", campaign: "campaign-5", instrument: "XAUUSD", timeframe: "M15", engine: "agent_quant_mt5", source: "generated",
    registered_at: "2026-11-26T00:39:00Z", state: "qualification_failed", state_source: "evidence", archived: false, trials: 1,
    verdict: "FAIL", trial_row: 150, dsr_max: 0.00064, ...over,
  };
}

const LIST: ManagerList = {
  view: "active", total: 3, archived: 1, reauth_expires_at: null,
  versions: [
    row(FAILED, {}),
    row(PASSED, { strategy_id: "SF-SYN-PASS-001", state: "qualification_passed", verdict: "PASS", trial_row: 9, dsr_max: 0.97, campaign: "campaign-syn" }),
  ],
  facets: { state: ["qualification_failed", "qualification_passed"], family: ["trend_following"], timeframe: ["M15"], campaign: ["campaign-5", "campaign-syn"], verdict: ["FAIL", "PASS"] },
  drafts: [{ id: DRAFT, strategy_id: "SF-XAU-M15-MOM-001-C07-01", version: "0.5", spec_sha256: "d".repeat(64), source_version_id: FAILED,
             source_draft_id: null, note: "tighter stop", created_by: "op", created_at: "2026-11-26T02:00:00Z", state: "draft", registered: false }],
};

function lifecycle(id: string, failed: boolean): LifecycleView {
  return {
    version_id: id, state: failed ? "qualification_failed" : "qualification_passed", source: "evidence",
    derived: failed
      ? { state: "qualification_failed", basis: "backtest FAIL recorded (trial #150)", basis_msg: { code: "lifecycle.basis_failed", params: { rows: "#150" } },
          trial_rows: [150], passing_trial: null, campaign: null, results_event: null }
      : { state: "qualification_passed", basis: "trial #9 PASS, listed as PASS in the recorded results of campaign-syn (event 4)",
          basis_msg: { code: "lifecycle.basis_passed", params: { row: 9, campaign: "campaign-syn", event: 4 } }, trial_rows: [9], passing_trial: 9, campaign: "campaign-syn", results_event: 4 },
    actions: failed
      ? [{ action: "disable", to: "disabled", allowed: true, blocked: null }, { action: "archive", to: "archived", allowed: true, blocked: null }]
      : [{ action: "request_holdout", to: "holdout_pending", allowed: false, blocked: "the one-time hold-out evaluation of this version is already used",
           blocked_msg: { code: "lifecycle.holdout_already_used", params: {} } },
         { action: "start_experimental_paper", to: "experimental_paper", allowed: true, blocked: null },
         { action: "disable", to: "disabled", allowed: true, blocked: null },
         { action: "archive", to: "archived", allowed: false, blocked: "the version has 1 active runtime assignment(s): unassign it first",
           blocked_msg: { code: "lifecycle.active_assignment", params: { count: 1 } } }],
    events: [], holdout: [],
    paper: { started_at: null, active_weeks: 0, closed_trades: null, trades_source: "not_started", min_weeks: 8, min_closed_trades: 100, met: false },
    assignments: failed ? [] : [{ source: "ea_bridge" }], runtime: false,
  };
}

function detail(id: string, failed: boolean): ManagerVersionDetail {
  return {
    version_id: id, strategy_id: failed ? "SF-XAU-M15-MOM-001-C07-01" : "SF-SYN-PASS-001", version: "0.4", status: "RESEARCH", engine: "agent_quant_mt5",
    instrument: "XAUUSD", timeframe: "M15", type: "momentum", backtest_ready: true, blockers: [], open_conventions: 0,
    registered_at: "2026-11-26T00:39:00Z", registered_by: "op", source_file: "generated:campaign-5", spec: {} as ManagerVersionDetail["spec"],
    family: "trend_following", campaign: failed ? "campaign-5" : "campaign-syn", lifecycle: lifecycle(id, failed), backtests: [],
  } as unknown as ManagerVersionDetail;
}

const DRAFT_DETAIL: DraftDetail = { ...LIST.drafts[0]!, spec: {}, deletion: { eligible: false, reasons: ["1 draft(s) were cloned from this draft"],
  reasons_msg: [{ code: "lifecycle.delete_has_dependents", params: { count: 1 } }] } };

function load(extra: Record<string, unknown> = {}, scenario: Scenario = scenarios.loaded) {
  return mockApi(scenario, {
    "factory/manager": LIST, [`factory/manager/versions/${FAILED}`]: detail(FAILED, true), [`factory/manager/versions/${PASSED}`]: detail(PASSED, false),
    "factory/manager/compare": { versions: [
      { version_id: FAILED, strategy_id: "SF-XAU-M15-MOM-001-C07-01", version: "0.4", instrument: "XAUUSD", timeframe: "M15", state: "qualification_failed",
        indicators: ["ema20:ema(20)"], entries: 2, exits: null, risk: null, trials: 1,
        latest: { row: 150, verdict: "FAIL", campaign: "campaign-5", gate_runs: 6, gates_passed: { G1_expectancy: 6, G2_benchmark: 0, G3_drawdown: 6, G4_dsr: 0, G5_trades: 6 },
                  net_min: 509.68, net_max: 695.69, trades_min: 249, max_drawdown_max: 0.027, expectancy_min: 2.0, dsr_corrected_max: 0.00064, dsr_n: 270 } },
      { version_id: PASSED, strategy_id: "SF-SYN-PASS-001", version: "0.4", instrument: "XAUUSD", timeframe: "M15", state: "qualification_passed",
        indicators: [], entries: 1, exits: null, risk: null, trials: 1, latest: null },
    ] },
    [`factory/drafts/${DRAFT}`]: DRAFT_DETAIL,
    ...extra,
  });
}

async function openManager() {
  renderApp("/factory?tab=manager");
  return screen.findByRole("region", { name: "Strategy versions" });
}

describe("Strategy Manager (v03.5.0)", () => {
  it("lists versions with their lifecycle state, sortable, with no forbidden control", async () => {
    load();
    const table = await openManager();
    expect(within(table).getByText("Qualification failed")).toBeInTheDocument();
    expect(within(table).getByText("Qualification passed")).toBeInTheDocument();
    expect(within(table).getByText("6.40e-4")).toBeInTheDocument(); // DSR, one format, right-aligned column
    await userEvent.click(within(table).getByRole("button", { name: /^Max DSR/ }));
    const names = within(table).getAllByRole("button", { expanded: false }).map((b) => b.textContent);
    expect(names[0]).toContain("SF-XAU-M15-MOM-001-C07-01"); // ascending DSR: the failed one first
    for (const button of screen.getAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("asks the API for the archived view separately (archived versions are hidden from the primary list)", async () => {
    const { calls } = load();
    await openManager();
    expect(calls.some((c) => c.url.startsWith("/api/v1/factory/manager?view=active"))).toBe(true);
    await userEvent.click(screen.getByRole("tab", { name: /^Archived/ }));
    await waitFor(() => expect(calls.some((c) => c.url.startsWith("/api/v1/factory/manager?view=archived"))).toBe(true));
  });

  it("a failed version offers no promotion: only disable and archive", async () => {
    load();
    const table = await openManager();
    await userEvent.click(within(table).getByRole("button", { name: /SF-XAU-M15-MOM-001-C07-01 v0.4/ }));
    const panel = await screen.findByRole("region", { name: /^Lifecycle of SF-XAU-M15-MOM-001-C07-01/ });
    expect(within(panel).getByText("backtest FAIL recorded (trial #150)")).toBeInTheDocument();
    const buttons = within(panel).getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(["Disable", "Archive"]);
    expect(within(panel).queryByText("Request hold-out")).toBeNull();
    expect(within(panel).queryByText("Start experimental PAPER")).toBeNull();
  });

  it("explains a blocked transition and records an allowed one with a reason and reauth", async () => {
    const { calls } = load({ [`factory/lifecycle/${PASSED}`]: { event: 1, from: "qualification_passed", to: "experimental_paper", lifecycle: lifecycle(PASSED, false) } });
    const table = await openManager();
    await userEvent.click(within(table).getByRole("button", { name: /SF-SYN-PASS-001 v0.4/ }));
    const panel = await screen.findByRole("region", { name: /^Lifecycle of SF-SYN-PASS-001/ });
    expect(within(panel).getByText(/one-time hold-out evaluation of this version is already used/)).toBeInTheDocument();
    expect(within(panel).getByText(/1 active runtime assignment/)).toBeInTheDocument();
    const start = within(panel).getByRole("button", { name: "Start experimental PAPER" });
    expect(start).toBeDisabled(); // no reason yet
    expect(within(panel).getByRole("button", { name: "Request hold-out" })).toBeDisabled();
    await userEvent.type(within(panel).getByLabelText(/^Reason \(required/), "gather more trades");
    expect(start).toBeEnabled();
    expect(within(panel).getByRole("button", { name: "Archive" })).toBeDisabled(); // blocked by the server
    await userEvent.click(start);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Reason: gather more trades")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Start experimental PAPER" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === `/api/v1/factory/lifecycle/${PASSED}`)).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === `/api/v1/factory/lifecycle/${PASSED}`)!;
    expect(post.body).toEqual({ action: "start_experimental_paper", reason: "gather more trades", password: "operator-password-1", code: "123456" });
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-test-token");
  });

  it("compares 2 to 4 selected versions", async () => {
    load();
    const table = await openManager();
    await userEvent.click(within(table).getByLabelText(/^Select SF-XAU-M15-MOM-001-C07-01/));
    expect(screen.getByRole("button", { name: "Compare" })).toBeDisabled();
    await userEvent.click(within(table).getByLabelText(/^Select SF-SYN-PASS-001/));
    await userEvent.click(screen.getByRole("button", { name: "Compare" }));
    const cmp = await screen.findByRole("region", { name: "Version comparison" });
    expect(within(cmp).getByText("509.68 … 695.69")).toBeInTheDocument();
    expect(within(cmp).getByText("270")).toBeInTheDocument();
  });

  it("drafts: a draft with dependents cannot be deleted and says why", async () => {
    load();
    await openManager();
    await userEvent.click(screen.getByRole("tab", { name: /^Drafts/ }));
    const drafts = await screen.findByRole("region", { name: "Research drafts" });
    const del = within(drafts).getByRole("button", { name: "Delete" });
    await waitFor(() => expect(del).toHaveAttribute("title", "1 draft(s) were cloned from this draft"));
    expect(del).toBeDisabled();
  });

  it("the Overview counts N once per program family and the campaigns as recorded", async () => {
    const base: ResearchOverview = { versions: [], backtests: [], artifacts: [], candidates: [], activity: [], cost_profiles: [], market_research: [],
      chain: { rows: 134, ok: true, first_bad: null, head: "h", attested: [56] },
      campaigns: ["campaign-1", "campaign-2", "campaign-4", "campaign-5"].map((name) => ({ name } as ResearchOverview["campaigns"][number])),
      accounting: ["SF-XAU-H1-MOM-001", "SF-XAU-M15-MOM-001", "SF-XAU-M5-MOM-001"].map((program) => ({ program, backtest_trials: 18, backtest_runs: 270, family: "SF-XAU-MOM-001" })) };
    base.campaigns = base.campaigns.map((c) => ({ ...c, budget: { calls_used: 0, max_calls: 2, usd_spent: 0, max_usd: 2, candidates_accepted: 0, max_candidates: 10, pending_reservations: [], frozen: true },
      candidates: { accepted: 0, refused: 0 }, results: null, snapshot: null, lifecycle: {} }));
    mockApi(scenarios.loaded, { "factory/research": base });
    renderApp("/factory?tab=overview"); // C2: the factory overview lives in Advanced Tools
    const totals = await screen.findByLabelText("Research totals");
    expect(within(totals).getByText("Configurations counted (N)").parentElement).toHaveTextContent("270");
    expect(within(totals).getByText("Configurations counted (N)").parentElement).not.toHaveTextContent("810");
    expect(within(totals).getByText("Research campaigns").parentElement).toHaveTextContent("4campaign-1, campaign-2, campaign-4, campaign-5");
  });

  it("Albanian: states, actions and the server's reasons are translated", async () => {
    const sq = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (sq.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    load({}, sq);
    renderApp("/factory?tab=manager");
    const table = await screen.findByRole("region", { name: "Versionet e strategjive" });
    expect(within(table).getByText("Kualifikimi dështoi")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: /SF-SYN-PASS-001 v0.4/ }));
    expect(await screen.findByText(/vlerësimi hold-out njëherësh i këtij versioni është përdorur tashmë/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Nis PAPER eksperimental" })).toBeInTheDocument();
  });
});
