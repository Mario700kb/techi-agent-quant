import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AiContextView, ControlState, HoldAnalytics, SchedulerView } from "../api/types";
import { MODE_LABEL } from "../components/ControlState";
import { NAV_GROUPS } from "../components/Layout";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;

function view(): SchedulerView {
  return JSON.parse(JSON.stringify(scenarios.loaded.scheduler)) as SchedulerView;
}

function context(state: AiContextView["state"], extra: Partial<AiContextView> = {}): AiContextView {
  const actionable = state === "ACTIONABLE";
  return {
    context_id: `c-${state}`, symbol: "XAUUSD", state, request_id: `r-${state}`,
    body: {
      format: "techi-ai-context/1", context_id: `c-${state}`, symbol: "XAUUSD", analysis_id: `r-${state}`, regime: "trending_down",
      trend: "down", momentum: "down", volatility: "normal", preferred_direction: state === "HOLD" ? "none" : "sell",
      allowed_directions: actionable ? ["sell"] : [], state, confidence: 0.55, market_data_at: "2026-11-26T09:00:02Z",
      analysed_at: "2026-11-26T09:01:00Z", expires_at: "2099-11-26T09:46:00Z", invalidation: { price_above: actionable ? 3577.68 : null, price_below: null },
    },
    details: {
      hold_reasons: actionable ? [] : state === "WATCH" ? ["fusion_regime_disagreement"] : ["fusion_unanimous_hold"],
      risk_status: actionable ? "risk_passed" : "risk_not_evaluated", conditional_setup: [], agent_hold_themes: {},
      provenance: { verified: true, problems: [] }, ttl_minutes: 45, units_check: null,
    },
    delivery: null, expires_at: "2099-11-26T09:46:00Z", analysed_at: "2026-11-26T09:01:00Z", expired: false,
    executable: actionable, created_at: "2026-11-26T09:01:01Z", ...extra,
  };
}

function busy(): SchedulerView {
  const data = view();
  data.settings = { ...data.settings, mode: "ADAPTIVE_HYBRID", dry_run: true, context_enabled: true };
  data.schedule.enabled = true;
  data.contexts.latest = [context("WATCH")];
  data.contexts.recent = [context("WATCH"), context("ACTIONABLE", { expired: true, executable: false }), context("HOLD")];
  data.events = [
    { id: 2, kind: "breakout", symbol: "XAUUSD", timeframe: "M15", direction: "down", at: "2026-11-26T09:00:00Z", bar_time: "2026-11-26T08:45:00Z", detail: {}, decision: "dry_run", mode: "ADAPTIVE_HYBRID" },
    { id: 1, kind: "candle_closed", symbol: "XAUUSD", timeframe: "M15", direction: null, at: "2026-11-26T09:00:00Z", bar_time: "2026-11-26T08:45:00Z", detail: {}, decision: null, mode: "ADAPTIVE_HYBRID" },
  ];
  data.state.last_decision = { at: "2026-11-26T09:00:05Z", code: "dry_run", detail: "dry run: no AI call", trigger: { kind: "breakout", timeframe: "M15", direction: "down", version_id: null, key: "k" } };
  data.quota.accounts = [{ agent: "gpt", account: "OpenAI", used: 37, limit: 48, reserved_for_schedule: 10, left: 11, left_for_manual: 1, selected: true }];
  return data;
}

const actualRun = "2026-11-25T09:00:00Z";
const controlState: ControlState = {
  scheduler: {
    mode: "ADAPTIVE_HYBRID",
    dry_run: true,
    master_switch: true,
    status: "dry_run",
    last_actual_run_at: actualRun,
  },
  paid_execution_enabled: true,
  kill_switch_engaged: false,
  ea_bridge_status: "inert",
  mt5_login_masked: "*****234",
  release: "v03.5.0",
  build: "0.1.0+gabcdef123456",
  commit: "abcdef1234567890abcdef1234567890abcdef12",
};

function analytics(): HoldAnalytics {
  return {
    window: { days: 7, since: "2026-11-19T00:00:00Z", until: "2026-11-26T00:00:00Z", instrument: null, runs: 160, truncated: false },
    fused: { total: 160, decided: 160, hold: 127, hold_pct: 79.4, by_reason: { fusion_unanimous_hold: 60, fusion_single_vote: 52, directional_sell: 31, fusion_regime_disagreement: 12 } },
    agents: [{ agent: "gpt", ok: 158, failed: 1, buy: 0, sell: 4, hold: 154, hold_pct: 97.5, confidence_hold: 0.41, confidence_directional: 0.59, latency_p50_s: 8.8, latency_p90_s: 12.1 }],
    risk: { risk_not_evaluated: 127, risk_passed: 33, risk_rejected: 0 },
    paper: { opened: 22, "a PAPER SELL XAUUSD position is already open": 11 },
    timing: { samples: 155, after_close_p50_s: 361, after_close_p90_s: 645, over_5_min: 103 },
    hold_themes: { hold_outputs: 440, themes: { no_edge: 297, poor_risk_reward: 263 } },
  };
}

describe("AI Scheduler page", () => {
  it("is in the navigation under AI & Fusion", () => {
    const group = NAV_GROUPS.find((g) => g.group === "AI & Fusion")!;
    expect(group.items.find((i) => i.to === "/scheduler")!.label).toBe("Scheduler");
  });

  it("shows the default fixed interval mode with explicit empty states", async () => {
    mockApi(scenarios.loaded);
    renderApp("/scheduler");
    const status = await screen.findByRole("region", { name: "Scheduler status" });
    expect(within(status).getByText("Fixed interval")).toBeInTheDocument();
    expect(within(status).getByText("OFF")).toBeInTheDocument();
    expect(screen.getByLabelText(/Dry run/)).toBeDisabled();
    expect(screen.getByRole("link", { name: "Open AI analysis schedule" })).toHaveAttribute(
      "href", "/settings/schedule#analysis-schedule",
    );
    expect(within(status).getByText("No context yet")).toBeInTheDocument();
    expect(screen.getByText("AI contexts are not built")).toBeInTheDocument();
    expect(screen.getByText("The scanner runs only in the event-driven and adaptive modes")).toBeInTheDocument();
    expect(await screen.findByText("No real analysis in this window")).toBeInTheDocument();
    expect(screen.getByText("NOT ACTIVE")).toBeInTheDocument(); // the stored test profile
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled(); // nothing changed yet
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("never shows a refused start as started", async () => {
    const data = busy();
    data.state.last_decision = { ...data.state.last_decision!, code: "start:market_closed" };
    data.events = [{ ...data.events[0]!, id: 5, decision: "start:refused" }, { ...data.events[0]!, id: 4, decision: "start" }];
    mockApi(scenarios.loaded, { scheduler: data, "scheduler/hold-analytics": analytics(), "control-state": controlState });
    renderApp("/scheduler");
    expect(await screen.findByText(/^Market closed · /)).toBeInTheDocument();
    expect(screen.getByText("Start refused")).toBeInTheDocument();
    expect(screen.getAllByText("Started")).toHaveLength(1);
  });

  it("shows context states as text, the dry run, decisions and quotas", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      scheduler: busy(), "scheduler/hold-analytics": analytics(), "control-state": controlState,
    });
    renderApp("/scheduler");
    const status = await screen.findByRole("region", { name: "Scheduler status" });
    expect(within(status).getByText("Adaptive hybrid")).toBeInTheDocument();
    expect(within(status).getByText("DRY RUN")).toBeInTheDocument();
    const ribbon = screen.getByRole("region", { name: "Effective system state" });
    expect(within(ribbon).getByRole("link", { name: "Dry run · Adaptive hybrid" })).toBeInTheDocument();
    expect(within(ribbon).getByText("Paid AI · ON")).toBeInTheDocument();
    expect(within(ribbon).getByText("EA bridge · Inert")).toBeInTheDocument();
    expect(within(ribbon).getByText("MT5 *****234")).toBeInTheDocument();
    expect(within(ribbon).getByText("v03.5.0 · abcdef123456")).toBeInTheDocument();
    const lastRun = screen.getByText(/Last actual scheduler run/).querySelector("time");
    expect(lastRun).toHaveAttribute("datetime", actualRun);
    expect(calls.filter(({ url }) => url.endsWith("/control-state")).map(({ method }) => method)).toEqual(["GET"]);
    expect(within(status).getByText("WATCH")).toBeInTheDocument();
    expect(screen.getAllByText("ACTIONABLE").length).toBeGreaterThan(0);
    expect(screen.getAllByText("EXPIRED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Regime agreement not reached").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Every agent said HOLD").length).toBeGreaterThan(0);
    expect(screen.getByText("Risk passed")).toBeInTheDocument();
    expect(screen.getAllByText("Risk not evaluated").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Dry run: no AI call").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("cell", { name: "Breakout" }).length).toBe(1);
    expect(screen.queryAllByRole("cell", { name: "Candle closed" })).toHaveLength(0); // hidden by default
    expect(screen.getByText("37 / 48")).toBeInTheDocument();
    expect(await screen.findByText("Only one directional vote")).toBeInTheDocument();
    expect(screen.getByText("97.5")).toBeInTheDocument();
    expect(screen.getByText("No edge / range / waiting for confirmation")).toBeInTheDocument();
    expect(screen.getByText("6.0 min")).toBeInTheDocument();
  });

  it("asks for the admin confirmation before a change is saved", async () => {
    mockApi(scenarios.loaded, { scheduler: busy() });
    renderApp("/scheduler");
    await screen.findByRole("region", { name: "Scheduler status" });
    await userEvent.click(screen.getByLabelText(/Event-driven/));
    expect(screen.getByText("UNSAVED CHANGES")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Change the scheduler settings")).toBeInTheDocument();
    expect(screen.getByLabelText(/Password/)).toBeInTheDocument();
  });

  it("shows an error state when the API fails", async () => {
    mockApi(scenarios.loaded, { scheduler: new Response("{}", { status: 500 }) });
    renderApp("/scheduler");
    expect((await screen.findAllByText("Could not load this data")).length).toBeGreaterThan(0);
  });

  it("is fully localized in Albanian", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data, { scheduler: busy(), "scheduler/hold-analytics": analytics(), "control-state": controlState });
    renderApp("/scheduler");
    expect((await screen.findAllByText("Planifikuesi")).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getAllByText("Pajtimi i regjimit nuk u arrit").length).toBeGreaterThan(0));
    expect(screen.getAllByText("Hibrid adaptiv").length).toBeGreaterThan(0);
    expect(screen.getByText("PROVË PA THIRRJE")).toBeInTheDocument();
    expect(screen.getByText("Ngjarjet e skanerit")).toBeInTheDocument();
    expect(screen.getAllByText("WATCH").length).toBeGreaterThan(0); // trading state codes stay as they are
  });
});

describe("UI-1 mirrored master switch (A7-01)", () => {
  it("turns scheduled analysis on through the same reauth-gated schedule route", async () => {
    const off = JSON.parse(JSON.stringify(scenarios.loaded["control-state"])) as ControlState;
    off.scheduler.master_switch = false;
    off.scheduler.status = "off";
    const { calls } = mockApi(scenarios.loaded, { scheduler: busy(), "control-state": off, "config/analysis-schedule": {} });
    renderApp("/scheduler");
    const bar = await screen.findByRole("region", { name: "Scheduler status" });
    await userEvent.click(within(bar).getByRole("button", { name: "Turn ON" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Turn scheduled analysis ON")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Password"), "pw");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn ON" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.endsWith("/config/analysis-schedule"))).toBe(true));
    const put = calls.find((c) => c.method === "PUT" && c.url.endsWith("/config/analysis-schedule"))!;
    expect(put.body).toMatchObject({ enabled: true });
  });
});

describe("UI-1 mobile sign-out (A7-09)", () => {
  it("the navigation drawer carries the sign-out control", async () => {
    mockApi(scenarios.loaded);
    renderApp("/scheduler");
    await userEvent.click(await screen.findByRole("button", { name: "Open navigation" }));
    const drawer = await screen.findByRole("dialog", { name: "Navigation" });
    expect(within(drawer).getByRole("button", { name: /Sign out/ })).toBeInTheDocument();
  });
});

describe("UI-1 QA finding 4", () => {
  it("shows the mode from the scheduler settings when /control-state fails", async () => {
    mockApi(scenarios.loaded, { scheduler: busy(), "control-state": new Response("{}", { status: 500 }) });
    renderApp("/scheduler");
    const bar = await screen.findByRole("region", { name: "Scheduler status" });
    expect(within(bar).getByText(MODE_LABEL[busy().settings.mode])).toBeInTheDocument();
  });
});
