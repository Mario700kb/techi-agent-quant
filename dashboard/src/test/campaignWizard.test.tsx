// P2-02: the 3-step campaign creation wizard (/research/new): presets, the always-valid automatic allocation, the live
// server validation chip and the compatible robustness default (an MT5 export, not the reserved HistData set).
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignValidation, EffectiveAllocation } from "../api/types";
import { autoAllocation } from "../pages/CampaignWizard";
import { hybridCapacity, roundCapacity } from "../pages/ResearchCampaigns";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), HISTDATA = "h".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64);
const CONFIG: CampaignConfigView = {
  preset: null,
  defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: HISTDATA }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  generation: { available: true, reason: "ok",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 5, output_per_mtok: 25, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [{ template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) }] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  styles: null, statuses: [], actions: [],
  lifecycle_policy: { default_automatic: true } as CampaignConfigView["lifecycle_policy"],
};
const option = (key: string, sha256: string, kind: string) => ({ key, sha256, source: key, source_kind: kind, timeframe: "M1", server: null,
  first_utc: "2018-01-02T00:00:00Z", last_utc: "2021-11-30T00:00:00Z" });
/** WS-A D-2: a techi-effective-allocation/1 answer (the server's arithmetic; the test only needs its shape and values). */
function effectiveAllocation(over: Partial<EffectiveAllocation> = {}): EffectiveAllocation {
  return { format: "techi-effective-allocation/1", mode: "hybrid", backtests_per_version: 4, development_backtests_per_version: 2, robustness_enabled: true,
    initial_versions: 3, ai_rounds: 2, ai_versions_per_round: 1, ai_improvement_versions: 2, python_variants_first_opportunity: 3,
    python_room_limited_by: "versions", existing_backtests: 0, first_opportunity_planned_backtests: 6,
    first_opportunity: { left_campaign: 16, left_versions: 3, left_backtests: 4, room: 3 }, development_backtests: 16, robustness_backtests: 16,
    reserved_backtests: 8, max_backtests: 32, min_max_backtests: 18, default_max_backtests: 32, rule: "rule", ...over };
}
const VALID: CampaignValidation = {
  format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
  suggestions: { robustness: { dataset: option("ic-mt5", MT5, "mt5_export"), options: [option("ic-mt5", MT5, "mt5_export"), option("histdata", HISTDATA, "third_party")],
    current_compatible: false }, allocation: null },
  evaluation: null, effective_allocation: effectiveAllocation(),
};

function validations(calls: Array<{ method: string; url: string; body: unknown }>): CampaignInput[] {
  return calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.body as CampaignInput);
}

describe("autoAllocation", () => {
  it("is valid for every size, round count and mode the form allows (mirrors the server rules)", () => {
    for (const hybrid of [false, true]) {
      for (let total = 1; total <= 20; total++) {
        for (let rounds = 0; rounds <= 5; rounds++) {
          const a = autoAllocation(total, rounds, hybrid);
          expect(a.initial_generated).toBeGreaterThanOrEqual(1);
          expect(a.max_generated).toBeLessThanOrEqual(20);
          const reserved = a.max_generated - a.initial_generated;
          expect(roundCapacity(a.max_iterations, reserved, 1).possible).toBe(a.max_iterations);
          if (hybrid) expect(hybridCapacity(a.max_generated, a.initial_generated, a.max_iterations, 1, 16)).toBeGreaterThanOrEqual(1);
        }
      }
    }
    expect(autoAllocation(6, 2, true)).toMatchObject({ initial_generated: 2, python: 2, max_generated: 6 }); // = campaign_wizard
    expect(autoAllocation(2, 3, true)).toMatchObject({ max_generated: 5, raised: true });
  });
});

it("walks the three steps; presets set a valid allocation; the chip is the server's verdict; robustness defaults to the compatible MT5 export", async () => {
  const { calls, fetchMock } = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": VALID });
  renderApp("/research/new");
  expect(await screen.findByRole("button", { name: "1. Objective and market" })).toHaveAttribute("aria-current", "step");
  fireEvent.change(screen.getByLabelText("Campaign name"), { target: { value: "wizard-1" } });
  expect(await screen.findByText("Valid: the server would accept this campaign")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.click(await screen.findByRole("button", { name: "AI only small" }));
  expect(screen.getByTestId("wizard-allocation")).toHaveTextContent("3 initial · 1 improvement rounds × 1 · 0 for Python exploration · 4 versions at most");
  fireEvent.click(screen.getByRole("button", { name: "Hybrid default" }));
  expect(screen.getByTestId("wizard-allocation")).toHaveTextContent("3 initial · 2 improvement rounds × 1 · 3 for Python exploration · 8 versions at most");
  await waitFor(() => {
    const last = validations(calls).at(-1)!;
    expect(last.generation?.hybrid).toBe(true);
    expect(last.limits).toMatchObject({ max_generated: 8, initial_generated: 3, max_variants_per_round: 1, max_iterations: 2, max_optimization_variants: 16 });
    expect(last.robustness.dataset).toBe(MT5); // the server's compatible suggestion replaced the HistData default
  });
  expect(validations(calls)[0]!.robustness.dataset).toBe(HISTDATA); // the first check still carried the fixed default
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByLabelText("Robustness dataset")).toHaveValue(MT5);
  const create = screen.getByRole("button", { name: "Create campaign" });
  await waitFor(() => expect(create).toBeEnabled());
  fireEvent.click(create);
  const dialog = await screen.findByRole("dialog"); // the reauth dialog: creating still needs the password and code
  expect(dialog).toHaveTextContent("AI budget: 5 USD"); // the confirmation names the budget
  expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")).toBe(false);
  // the robustness scan is asked once per templates / development dataset; stale checks are cancelled
  const urls = calls.filter((c) => c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.url);
  expect(urls[0]).toBe("/api/v1/research/campaigns/validate");
  expect(urls.at(-1)).toBe("/api/v1/research/campaigns/validate?suggest=false");
  const signals = fetchMock.mock.calls.filter(([u]) => String(u).includes("/research/campaigns/validate")).map(([, init]) => (init as RequestInit).signal);
  expect(signals.every((x) => x instanceof AbortSignal)).toBe(true);
});

it("a busy server is shown as busy and re-checked, never as invalid; manual allocation shows what is sent", async () => {
  const busy: CampaignValidation = { ...VALID, valid: null, busy: true, suggestions: { robustness: null, allocation: null } };
  const { calls } = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": busy });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "wizard-3" } });
  expect(await screen.findByText("The server is busy; checking again shortly")).toBeInTheDocument();
  expect(screen.queryByText("Not valid")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Automatic allocation (always valid for the chosen mode)" }));
  const initial = screen.getByLabelText("Initial strategies") as HTMLInputElement;
  fireEvent.change(initial, { target: { value: "4" } });
  await waitFor(() => expect(validations(calls).at(-1)!.limits.initial_generated).toBe(4));
  expect(initial.value).toBe("4");
});

it("an invalid configuration shows the server's exact reason and cannot be created", async () => {
  const invalid: CampaignValidation = { ...VALID, valid: false, suggestions: { robustness: null, allocation: null },
    problems: [{ error: "invalid_campaign", field: "limits", message: "limits.max_backtests: 0..300" }] };
  mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": invalid });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "wizard-2" } });
  expect(await screen.findByText("Not valid")).toBeInTheDocument();
  expect(screen.getByText("limits.max_backtests: 0..300")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "3. Datasets, costs and review" }));
  expect(screen.getByRole("button", { name: "Create campaign" })).toBeDisabled();
});

it("the campaign list links to the wizard and keeps the complete form as the advanced form", async () => {
  mockApi(scenarios.loaded, { "research/campaigns": { ...CONFIG, campaigns: [], trial_accounting: { n_raw: 0, n_sel: 0, binding: "N_sel", format: "f" }, exploratory_label: "x" } });
  renderApp("/research");
  expect(await screen.findByRole("link", { name: "New campaign" })).toHaveAttribute("href", "/research/new");
  expect(screen.getByText("Advanced form")).toBeInTheDocument();
});
