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
  renderApp("/advanced?tab=factor-studies");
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
  renderApp("/advanced?tab=factor-studies");
  fireEvent.click(await screen.findByRole("button", { name: "Execution" }));
  expect(await screen.findByText("This claim can never be executed again.")).toBeInTheDocument();
  expect(screen.getByText("Span E consumed for this claim: permanent")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Download report" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Execute One-Time Confirmatory Look" })).toBeNull();
});
