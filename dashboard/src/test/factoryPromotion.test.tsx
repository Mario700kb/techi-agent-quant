// v03.5.1 Strategy Manager promotion: the gating chain per version (what is met, what is missing, the hold-out status),
// "Request approval" for the two promotion transitions (reason + reauth), and the Approvals panel (pending / decided;
// approve / reject with a reason and ALWAYS a fresh password + code, naming the evidence sha256). No control evaluates
// the hold-out or trades.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ApprovalList, ApprovalRequest, LifecycleView, ManagerList, ManagerVersionDetail, PromotionChain } from "../api/types";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock|evaluate)\b/i;
const VID = "e".repeat(64);
const SHA = "f".repeat(64);

const LIST: ManagerList = {
  view: "active", total: 1, archived: 0, reauth_expires_at: "2999-01-01T00:00:00Z", drafts: [],
  versions: [{
    version_id: VID, strategy_id: "SF-SYN-HOLD-001", version: "0.4", program: "SF-XAU-M5-MOM-001", program_family: "SF-XAU-MOM-001",
    family: "trend_following", campaign: "campaign-syn", instrument: "XAUUSD", timeframe: "M5", engine: "agent_quant_mt5", source: "generated",
    registered_at: "2026-11-26T00:39:00Z", state: "holdout_validated", state_source: "recorded", archived: false, trials: 1,
    verdict: "PASS", trial_row: 9, dsr_max: 0.97,
  }],
  facets: { state: ["holdout_validated"], family: ["trend_following"], timeframe: ["M5"], campaign: ["campaign-syn"], verdict: ["PASS"] },
};

const LIFECYCLE: LifecycleView = {
  version_id: VID, state: "holdout_validated", source: "recorded",
  derived: { state: "qualification_passed", basis: "trial #9 PASS, listed as PASS in the recorded results of campaign-syn (event 4)",
             basis_msg: { code: "lifecycle.basis_passed", params: { row: 9, campaign: "campaign-syn", event: 4 } },
             trial_rows: [9], passing_trial: 9, campaign: "campaign-syn", results_event: 4 },
  actions: [
    { action: "mark_paper_eligible", to: "qualified_paper_eligible", allowed: true, blocked: null, approval: true },
    { action: "disable", to: "disabled", allowed: true, blocked: null, approval: false },
  ],
  events: [], holdout: [{ kind: "claimed", outcome: null, synthetic: false, at: "2026-11-26T01:00:00Z" },
                        { kind: "completed", outcome: "validated", synthetic: false, at: "2026-11-26T01:05:00Z" }],
  paper: { started_at: null, active_weeks: 0, closed_trades: null, trades_source: "not_started", min_weeks: 8, min_closed_trades: 100, met: false },
  assignments: [], runtime: false,
};

const DETAIL = {
  version_id: VID, strategy_id: "SF-SYN-HOLD-001", version: "0.4", status: "RESEARCH", engine: "agent_quant_mt5", instrument: "XAUUSD",
  timeframe: "M5", type: "momentum", backtest_ready: true, blockers: [], open_conventions: 0, registered_at: "2026-11-26T00:39:00Z",
  registered_by: "op", source_file: "generated:campaign-syn", spec: {}, family: "trend_following", campaign: "campaign-syn",
  lifecycle: LIFECYCLE, backtests: [],
} as unknown as ManagerVersionDetail;

const POLICY = { self_approval: "allowed" as const, operators: 1, synthetic_seam: false };
const step = (key: PromotionChain["steps"][number]["key"], status: PromotionChain["steps"][number]["status"], detail: string,
  code: string, params: Record<string, string | number> = {}) => ({ key, status, detail, detail_msg: { code, params } });

const CHAIN: PromotionChain = {
  version_id: VID, state: "holdout_validated", next: "approval_paper",
  steps: [
    step("qualification", "met", "trial #9 PASS in the recorded results of campaign-syn", "promotion.step_qualification_met", { row: 9, campaign: "campaign-syn" }),
    step("holdout", "met", "validated (non-synthetic)", "promotion.step_holdout_validated"),
    step("approval_paper", "missing", "no approval requested", "promotion.step_approval_none"),
    step("qualified_paper_eligible", "missing", "not reached", "promotion.step_not_reached"),
    step("paper_active", "missing", "not reached", "promotion.step_not_reached"),
    step("paper_requirement", "missing", "0.0 of 8 weeks active, n/a of 100 closed qualified PAPER trades", "promotion.step_paper_progress",
         { weeks: 0, min_weeks: 8, trades: "n/a", min_trades: 100 }),
    step("paper_completed", "missing", "not reached", "promotion.step_not_reached"),
    step("approval_demo", "missing", "no approval requested", "promotion.step_approval_none"),
    step("demo_eligible", "missing", "not reached", "promotion.step_not_reached"),
    step("execution", "locked", "execution stays locked: DEMO eligibility is a record and never enables an order", "promotion.step_execution_locked"),
  ],
  holdout: { status: "validated", synthetic: false, claimed_at: "2026-11-26T01:00:00Z", completed_at: "2026-11-26T01:05:00Z", verdict: "PASS",
             dataset: { dataset_id: "d".repeat(64), instrument: "XAUUSD", timeframe: "M5", server: "Test-Demo",
                        window: { start: "2026-08-11T01:30:00Z", end: "2026-11-01T00:00:00Z" }, data_sha256: "9".repeat(64), bytes: 1000,
                        rows: 2000, synthetic: false, provenance: null, registered_by: null, audit_event_id: 3, registered_at: "2026-11-25T00:00:00Z" } },
  paper: LIFECYCLE.paper, locks: { broker_writes_locked: true, manual_demo_writes_enabled: false, auto_demo_writes_enabled: false },
  policy: POLICY, approvals: [],
};

const REQUEST: ApprovalRequest = {
  id: 7, version_id: VID, strategy_id: "SF-SYN-HOLD-001", version: "0.4", action: "mark_paper_eligible", from: "holdout_validated",
  to: "qualified_paper_eligible", reason: "hold-out validated", requested_by: "op", requested_at: "2026-11-26T02:00:00Z",
  evidence: {}, evidence_sha256: SHA, policy: POLICY, audit_event_id: 11, status: "pending", decision: null,
};
const APPROVALS: ApprovalList = { approvals: [REQUEST], policy: POLICY, reauth_expires_at: "2999-01-01T00:00:00Z" };

function load(scenario: Scenario = scenarios.loaded) {
  return mockApi(scenario, {
    "factory/manager": LIST, [`factory/manager/versions/${VID}`]: DETAIL, [`factory/promotion/${VID}`]: CHAIN,
    "factory/approvals": APPROVALS, [`factory/approvals/${REQUEST.id}/decision`]: { ...REQUEST, status: "approved" },
  });
}

describe("Strategy promotion (v03.5.1)", () => {
  it("shows the gating chain of a version: what is met, the next missing link, the hold-out status and the locks", async () => {
    load();
    renderApp(`/factory?tab=manager&version=${VID}`);
    const chain = await screen.findByRole("region", { name: "Promotion chain" });
    expect(within(chain).getByText("Operator approval: Qualified PAPER")).toBeInTheDocument();
    expect(within(chain).getByText("Next missing link: Operator approval: Qualified PAPER")).toBeInTheDocument();
    expect(within(chain).getByText("validated (non-synthetic)")).toBeInTheDocument();
    expect(within(chain).getByText(/execution stays locked/)).toBeInTheDocument();
    expect(within(chain).getByText(/Test-Demo · XAUUSD M5 · 2000/)).toBeInTheDocument();
    expect(within(chain).queryAllByRole("button")).toHaveLength(0); // the chain is read only: nothing evaluates or trades
  });

  it("a promotion transition is a REQUEST for approval (reason + reauth), never a direct transition", async () => {
    const { calls } = load();
    renderApp(`/factory?tab=manager&version=${VID}`);
    const panel = await screen.findByRole("region", { name: /^Lifecycle of SF-SYN-HOLD-001/ });
    const request = within(panel).getByRole("button", { name: "Request approval: Mark Qualified PAPER eligible" });
    expect(request).toBeDisabled(); // a reason first
    await userEvent.type(within(panel).getByLabelText(/^Reason \(required/), "hold-out validated");
    await userEvent.click(request);
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Request approval" })); // inside the reauth window
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals")!;
    expect(post.body).toEqual({ version_id: VID, action: "mark_paper_eligible", reason: "hold-out validated" });
    expect(calls.some((c) => c.method === "POST" && c.url.startsWith("/api/v1/factory/lifecycle/"))).toBe(false);
  });

  it("the Approvals panel decides with a reason and always a fresh password + code, naming the evidence", async () => {
    const { calls } = load();
    renderApp("/factory?tab=manager&mview=approvals");
    const panel = await screen.findByRole("region", { name: "Approvals" });
    expect(await within(panel).findByText("hold-out validated")).toBeInTheDocument();
    const approve = within(panel).getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    await userEvent.type(within(panel).getByLabelText("Reason for the decision"), "evidence reviewed");
    await userEvent.click(approve);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(`Evidence sha256: ${SHA}`)).toBeInTheDocument();
    expect(within(dialog).getByText(/always needs your password and a new code/)).toBeInTheDocument(); // the window never counts
    await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals/7/decision")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals/7/decision")!;
    expect(post.body).toEqual({ decision: "approved", reason: "evidence reviewed", evidence_sha256: SHA, password: "operator-password-1", code: "123456" });
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    for (const button of screen.getAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("decision OD-P1 on: the chain asks for the hold-out evaluation approval (reason + reauth), never evaluates", async () => {
    const decisions = { holdout_needs_approval: true, holdout_timeframes: ["M5"], holdout_min_trades: 100, self_approval: "allowed" as const };
    const chain: PromotionChain = {
      ...CHAIN, state: "qualification_passed", next: "approval_holdout", decisions,
      holdout: { status: "unused", synthetic: null, claimed_at: null, completed_at: null, verdict: null, dataset: null },
      steps: [CHAIN.steps[0]!, step("approval_holdout", "missing", "no approval requested", "promotion.step_approval_none"),
              step("holdout", "missing", "not evaluated: the one-time evaluation is a host command with the operator's authorization",
                   "promotion.step_holdout_unused"), ...CHAIN.steps.slice(2)],
    };
    const { calls } = mockApi(scenarios.loaded, {
      "factory/manager": LIST, [`factory/manager/versions/${VID}`]: DETAIL, [`factory/promotion/${VID}`]: chain, "factory/approvals": APPROVALS,
    });
    renderApp(`/factory?tab=manager&version=${VID}`);
    const panel = await screen.findByRole("region", { name: "Promotion chain" });
    expect(within(panel).getByText("Operator approval: hold-out evaluation")).toBeInTheDocument();
    expect(within(panel).getByText(/hold-out approval: required · timeframes: M5 · hold-out minimum trades: 100/)).toBeInTheDocument();
    const button = within(panel).getByRole("button", { name: "Request approval: Evaluate the one-time hold-out" });
    expect(button).toBeDisabled();
    await userEvent.type(within(panel).getByLabelText("Reason for the hold-out approval request"), "evaluate once");
    await userEvent.click(button);
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Request approval" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/v1/factory/approvals")!.body)
      .toEqual({ version_id: VID, action: "evaluate_holdout", reason: "evaluate once" });
  });

  it("Albanian: the chain, the approvals and the server's step texts are translated", async () => {
    const sq = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (sq.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    load(sq);
    renderApp(`/factory?tab=manager&version=${VID}`);
    const chain = await screen.findByRole("region", { name: "Zinxhiri i promovimit" });
    expect(within(chain).getByText("i validuar (jo sintetik)")).toBeInTheDocument();
    expect(within(chain).getAllByText("asnjë miratim i kërkuar")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Kërko miratim: Shëno të pranueshëm për PAPER të kualifikuar" })).toBeInTheDocument();
  });
});
