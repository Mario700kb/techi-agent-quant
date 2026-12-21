// The preregistered scalping study in Strategy Research. Synthetic data only.
import { screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const row = (variant: string, scenario: string, extra: object) => ({
  job_id: `${variant}-${scenario}`, variant, hypothesis: variant, strategy_version: `sha-${variant}`, scenario, cost_model: "c", stage: "development", state: "completed", backend_state: "succeeded",
  attempts: 1, worker: null, error: null, created_at: null, started_at: null, finished_at: null, run_seconds: 370, peak_memory_bytes: null, evidence_id: `ev-${variant}-${scenario}`, trades: 120,
  net: -12.5, financial_verdict: "negative", engineering_verdict: "PASS", ...extra,
});
const stage = (name: string, extra: object) => ({
  stage: name, window: { start: "2018-01-01T00:00:00Z", end: "2020-01-01T00:00:00Z" }, status: "in_progress", planned: 90, planned_basis: "", submitted: 90,
  counts: { queued: 86, leased: 2, succeeded: 1, failed: 1, stale: 0 }, finished: 2, running: 2, progress_pct: 2.2, remaining: 88, ...extra,
});
const study = (extra: object = {}) => ({
  format: "techi-scalp-study-view/1", at: "2026-12-21T13:00:00Z",
  study: { format: "f", prereg_path: "p", prereg_sha256: "da0ad45a2d73ffff", instrument: "XAUUSD", timeframe: "M1", is_campaign: false, scenarios: ["base", "spread_x2"], blocked: {},
    variants: ["B0", "S8"].map((id) => ({ id, hypothesis: id, strategy_version: `sha-${id}` })) },
  status: "running", current_stage: "development", progress_pct: 2.2, stages: [stage("development", {}), stage("robustness", { submitted: 0, planned: null, finished: 0, progress_pct: null })],
  totals: { queued: 86, leased: 2, succeeded: 1, failed: 1, stale: 0, submitted: 90 }, parallel: { study_running: 2, all_running: 2, stale_leases: 0 }, eta_projection: null,
  datasets: [{ sha256: "d1", stages: ["development"], detail: { partition: "HISTDATA_2018_2019", first_bar: "2018-01-01T23:01:00Z", last_bar: "2019-12-31T21:59:00Z" } }],
  cost_models: [], cost_profiles: [{ profile: "cp-0004", version: 1 }], resources: null, resources_note: "", decision: { status: "pending", note: "" }, notice: "",
  rows: [row("B0", "base", {}), row("B0", "spread_x2", { backend_state: "queued", state: "queued", evidence_id: null, trades: null, net: null }),
    row("S8", "base", { backend_state: "leased", state: "running", evidence_id: null, trades: null, net: null }), row("S8", "spread_x2", { backend_state: "failed", state: "failed", error: "synthetic failure", evidence_id: null, net: null, trades: null })],
  ...extra,
});
const card = async () => (await screen.findByText("Preregistered scalping study")).closest("section")!;

it("shows the counts, the records and that nothing is decided yet", async () => {
  mockApi(scenarios.loaded, { "research/scalp-study": study() });
  renderApp("/research?view=history");
  const scope = await card();
  expect(await within(scope).findByText("Incomplete research: per-run records, not a decision")).toBeInTheDocument();
  expect(within(scope).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2.2");
  expect(within(scope).getByText("shown while jobs run, after 3 finished jobs")).toBeInTheDocument(); // no projection is invented
  expect(within(scope).getByRole("link", { name: /12\.50 · 120/ })).toHaveAttribute("href", "/advanced?tab=evidence&evidence=ev-B0-base");
  expect(within(scope).getByText("S8 · spread_x2: synthetic failure")).toBeInTheDocument();
  expect(scope).toHaveTextContent("HISTDATA_2018_2019");
  expect(scope).toHaveTextContent("cp-0004");
});

it("names a finish time only as a projection", async () => {
  mockApi(scenarios.loaded, { "research/scalp-study": study({ eta_projection: { kind: "projection", remaining: 88, finished_used: 10, rate_per_hour: 9.6, seconds_remaining: 33000, projected_finish_at: "2026-12-21T22:00:00Z", basis: "" } }) });
  renderApp("/research?view=history");
  const scope = await card();
  expect(await within(scope).findByText("Expected finish (projection)")).toBeInTheDocument();
  expect(scope).toHaveTextContent("9.6 jobs per hour, from the latest finished jobs");
});

it("shows no card before the study is submitted", async () => {
  mockApi(scenarios.loaded, { "research/scalp-study": study({ status: "not_submitted", rows: [], stages: [stage("development", { submitted: 0 })] }) });
  renderApp("/research?view=history");
  await screen.findByRole("heading", { name: "History" });
  await vi.waitFor(() => expect(screen.queryByText("Preregistered scalping study")).not.toBeInTheDocument());
});

it("in the second stage says what the first one decided, and still shows its records", async () => {
  const second = { ...row("S8", "base", { evidence_id: "ev-rob", net: 3, trades: 90 }), job_id: "rob", stage: "robustness" };
  const base = study();
  mockApi(scenarios.loaded, { "research/scalp-study": { ...base, current_stage: "robustness", rows: [...base.rows, second],
    stages: [stage("development", { status: "finished" }), stage("robustness", { planned: 10, submitted: 10, finished: 1, progress_pct: 10 })] } });
  const { default: userEvent } = await import("@testing-library/user-event");
  renderApp("/research?view=history");
  const scope = await card();
  expect(await within(scope).findByText(/^The development evaluation chose which variants/)).toBeInTheDocument();
  expect(within(scope).getByRole("link", { name: /3\.00 · 90/ })).toBeInTheDocument();
  await userEvent.click(within(scope).getByRole("button", { name: /Development/ }));
  expect(within(scope).getByRole("link", { name: /12\.50 · 120/ })).toBeInTheDocument();
});
