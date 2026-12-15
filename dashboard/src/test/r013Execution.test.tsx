// v03.21.2: the one-time confirmatory look in Advanced Tools -> Factor discovery: the execution card lists every
// check, stays disabled until the claim key is typed back and the irreversible consumption is acknowledged, and a
// consumed claim shows its verdict, the report download and that it can never be executed again.
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ConfirmatoryClaim, ConfirmatoryExecution, ConfirmatoryView } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const H = (c: string) => c.repeat(64);

const CLAIM: ConfirmatoryClaim = {
  key: "g4c-0001", format: "techi-g4c/1", status: "approved", family: "r013-ev", mechanism: "OCO",
  hypothesis: "Scheduled US macro releases start a directional XAUUSD move.", strategy_version: H("5"),
  parameters_sha256: H("f"), cost_model_sha256: H("c"),
  primary_endpoint: { statistic: "mean_r_per_event", direction: "positive", min_t: 100 },
  windows: [{ start: "2010-01-01T00:00:00+00:00", end: "2017-12-01T00:00:00+00:00" }], null_controls: [],
  data: { source: "histdata", dataset_id: "tds-ff6d1bc1f864f635" }, preregistration_sha256: H("a"),
  approved_at: "2026-12-15T10:00:00Z",
};

function view(claim: ConfirmatoryClaim): ConfirmatoryView {
  return {
    ledger: { n_conf: 1, claims_counted: 1, alpha_spent: 0.0304, lifetime_alpha: 0.05, binding_active: true,
      families: [{ family: "r013-ev", index: 1, alpha: 0.0304, units: 1, members: ["g4c-0001"] }],
      burned_windows: [], rule: "N_conf never resets" },
    claims: [claim], binding_active: true,
    activation: { status: "active", activated_at: "2026-12-15T09:00:00Z", activated_by: "op", acceptance_sha256: H("7") },
    acceptance: { evidence: "docs/evidence/g4c/x.json", sha256: H("7"), rule: "techi-g4c/1", hac_method: "hac/2",
      dsr_threshold: 0.95, lifetime_alpha: 0.05 },
    notice: "G4-C is separate from the exploratory G4.",
  };
}

const PREFLIGHT: ConfirmatoryExecution = {
  format: "techi-g4c-exec/1", claim: "g4c-0001", status: "approved", ready: true,
  checks: [{ id: "g4c_active", ok: true, detail: "operator activation" }, { id: "host_register", ok: true, detail: "no consumption" }],
  protocol: {
    protocol_sha256: H("f"), claim: "g4c-0001", engine_sha256: H("5"), cost_model_sha256: H("c"), cost_recomputed: H("c"),
    dataset_id: "tds-ff6d1bc1f864f635", source: "histdata", symbol: "XAUUSD", partitions: 95, first_partition: "2010-01",
    last_partition: "2017-11", rows: 136971356, primary_events: 253, control_events: 253,
    primary_by_kind: { CPI: 95, NFP: 95, FOMC: 63 }, read_window: { pre_s: 7200, post_s: 2400 },
    read_span: ["2010-01-08T11:30:00+00:00", "2017-11-15T14:10:00+00:00"], parameters: { entry_k: 0.5 },
    cost_scenarios: { stress: { point: 0.01, rebuild_ask_spread_points: 50, event_spread_add_points: 100, slippage_points: 30,
      latency_ms: 500, cancel_latency_ms: 1000, commission_per_side_price: 0.042 } },
    endpoint_scenario: "stress", endpoint: { statistic: "mean_r_per_event", min_t: 100 },
    statistics: { alpha: 0.0304, family_index_expected: 1, dsr_threshold: 0.95, n_conf_after_approval: 1 },
  },
  confirm: { claim: "g4c-0001", protocol_sha256: H("f"), engine_sha256: H("5"), dataset_id: "tds-ff6d1bc1f864f635", cost_model_sha256: H("c") },
  warning: "IRREVERSIBLE: the execution consumes the confirmatory span E for this claim once and for all.",
  host_register: { reported_at: "2026-12-15T10:00:00Z", entries: [] },
};

it("keeps the one-time look disabled until the key is typed back and the consumption is acknowledged", async () => {
  mockApi(scenarios.loaded, { "research/confirmatory": view(CLAIM), "research/confirmatory/g4c-0001/look-preflight": PREFLIGHT });
  renderApp("/advanced?tab=factor-studies&section=confirmatory");
  fireEvent.click(await screen.findByRole("button", { name: "Execution" }));
  const go = await screen.findByRole("button", { name: "Execute One-Time Confirmatory Look" });
  expect(go).toBeDisabled();
  expect(screen.getByText("Irreversible action")).toBeInTheDocument();
  expect(screen.getByText(/253 primary/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Type the claim key g4c-0001/), { target: { value: "g4c-0002" } });
  fireEvent.click(screen.getByRole("checkbox"));
  expect(go).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Type the claim key g4c-0001/), { target: { value: "g4c-0001" } });
  await waitFor(() => expect(go).toBeEnabled());
});

it("shows a consumed claim as permanent, with its verdict and the report", async () => {
  const done: ConfirmatoryClaim = { ...CLAIM, status: "evaluated", verdict: "fail", look_claimed_at: "2026-12-15T10:05:00Z",
    execution: { format: "techi-g4c-exec/1", phase: "recorded", authorized_at: "2026-12-15T10:05:00Z", protocol_sha256: H("f"),
      engine_sha256: H("5"), dataset_id: "tds-ff6d1bc1f864f635", cost_model_sha256: H("c"), execution_id: "a".repeat(24),
      launched_at: "2026-12-15T10:05:30Z", recorded_at: "2026-12-15T10:25:00Z" },
    result: { decision: "fail", t: 240, binding: true, status: "binding" },
    evidence: { file: "confirmatory/g4c-0001-x.json", sha256: H("e"), bytes: 1000 } };
  mockApi(scenarios.loaded, { "research/confirmatory": view(done),
    "research/confirmatory/g4c-0001/look-preflight": { ...PREFLIGHT, status: "evaluated", ready: false } });
  renderApp("/advanced?tab=factor-studies&section=history&claim=g4c-0001");
  expect(await screen.findByText("This claim can never be executed again.")).toBeInTheDocument();
  expect(screen.getByText(/Technical PASS/)).toBeInTheDocument();
  expect(screen.getByText(/FAIL · binding/)).toBeInTheDocument();
  expect(screen.getByText("Span E consumed for this claim: permanent")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Download report" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Execute One-Time Confirmatory Look" })).toBeNull();
  expect(screen.queryByText("Not executed")).toBeNull();  // the stale pre-execution text of v03.21.2 never shows
});

it("a stale list never shows the pre-execution screen for a claim the server reports consumed", async () => {
  mockApi(scenarios.loaded, { "research/confirmatory": view(CLAIM),
    "research/confirmatory/g4c-0001/look-preflight": { ...PREFLIGHT, status: "looking", ready: false } });
  renderApp("/advanced?tab=factor-studies&section=confirmatory");
  fireEvent.click(await screen.findByRole("button", { name: "Execution" }));
  expect(await screen.findByText("This claim is no longer awaiting execution")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Execute One-Time Confirmatory Look" })).toBeNull();
});

it("the Execution Monitor separates the technical outcome from the verdict and shows missing telemetry", async () => {
  mockApi(scenarios.loaded, { monitor: {
    format: "techi-execution-monitor/1", at: "2026-12-15T01:00:00Z", states: [], active: 1,
    counts: { draft: 0, awaiting_approval: 0, queued: 0, preparing: 0, running: 1, waiting: 0, finalizing: 0, completed: 1, failed: 0, interrupted: 0, cancelled: 0, inconclusive: 0, stale: 0 },
    items: [
      { id: "claim:g4c-0001", type: "confirmatory", ref: "g4c-0001", title: "g4c-0001 · r013-ev", state: "completed", backend_state: "evaluated", phase: "recorded",
        started_at: "2026-12-15T00:32:59Z", finished_at: "2026-12-15T00:44:13Z", elapsed_s: 674, heartbeat_at: null, worker: "w", progress: null, telemetry: null,
        queue_position: null, wait_reason: null, last_event: null, technical_outcome: "completed", financial_verdict: "fail", verdict_basis: "G4-C", link: null, irreversible: true },
      { id: "job:abc", type: "backtest_job", ref: "abc", title: "backtest abc", state: "running", backend_state: "leased", phase: null, started_at: null, finished_at: null,
        elapsed_s: null, heartbeat_at: null, worker: "w", progress: null, telemetry: null, queue_position: null, wait_reason: null, last_event: null,
        technical_outcome: null, financial_verdict: null, verdict_basis: null, link: null, irreversible: null },
    ],
    worker: { last_seen: "2026-12-15T00:59:00Z", stale: false, sandbox: null, leases: { active: 1, expired: 0, stuck: false } },
    ai_schedule: { enabled: true, interval_minutes: 30, max_runs_per_day: 44, runs_today: 3, instruments: ["XAUUSD"] }, recent_sandboxes: [], notice: "n" },
    "monitor/active": { format: "x", at: "x", active: 1, jobs_queued: 0, jobs_running: 1, analysis: 0, confirmatory_looks: [], campaigns_running: 0, studies_running: 0 } });
  renderApp("/executions");
  expect(await screen.findByText("1 executing")).toBeInTheDocument();
  expect(await screen.findByText("g4c-0001 · r013-ev")).toBeInTheDocument();
  expect(screen.getByText("fail")).toBeInTheDocument();
  fireEvent.click(screen.getByText("backtest abc"));
  expect((await screen.findAllByText("Not available")).length).toBeGreaterThan(3);
});
