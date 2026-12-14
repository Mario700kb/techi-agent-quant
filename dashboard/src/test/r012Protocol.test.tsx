// v03.19.3 Research 012 protocol integrity: the wizard's pairing seed, protocol and seed semantics; the protocol pre-check
// (never repaired, never substituted: the server refuses again); the campaign list's mode and evidence-stage labels.
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignValidation, MarketIntelligenceView } from "../api/types";
import { campaignModeLabel, outcomeLabel, pairingProblems } from "../pages/ResearchCampaigns";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64);
const MI: MarketIntelligenceView = { format: "techi-market-intelligence/1", options: [
  { id: "price_only", available: true, reason: null, feature_sets: [] },
  { id: "price_regimes", available: true, reason: null, feature_sets: ["techi-features-regime/1"] },
  { id: "price_regimes_external", available: false, reason: "no external feature set", feature_sets: [] }], feature_sets: [] };
const CONFIG: CampaignConfigView = {
  preset: null,
  defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: MT5 }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  generation: { available: true, reason: "ok",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 5, output_per_mtok: 25, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [{ template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) }] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  styles: null, statuses: [], actions: [],
  lifecycle_policy: { default_automatic: true } as CampaignConfigView["lifecycle_policy"],
  market_intelligence: MI,
};
const VALID: CampaignValidation = {
  format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
  suggestions: { robustness: null, allocation: null }, evaluation: null, effective_allocation: null,
};
const validations = (calls: Array<{ method: string; url: string; body: unknown }>): CampaignInput[] =>
  calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.body as CampaignInput);

async function openLocal() {
  const api = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": VALID });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "r012" } });
  fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
  await screen.findByTestId("wizard-randomness");
  return api;
}

describe("v03.19.3 wizard: pairing seed and research protocol", () => {
  it("no pairing seed: the earlier body (no pairing key), the seed semantics are explained, formal seed 1", async () => {
    const { calls } = await openLocal();
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("local"));
    const body = validations(calls).at(-1)!;
    expect(body.generation?.evolution).not.toHaveProperty("pairing_seed");
    expect(body.generation?.evolution).not.toHaveProperty("protocol");
    expect(body.seed).toBe(1);
    expect(screen.getByTestId("wizard-seed-semantics")).toHaveTextContent("never the campaign, its creation time or the information level");
    expect(screen.getByTestId("wizard-effective-seeds")).toHaveTextContent("pairing seed none (campaign-key streams)");
  });

  it("the pairing seed, protocol and floor reach the body exactly as entered (never substituted)", async () => {
    const { calls } = await openLocal();
    fireEvent.change(screen.getByTestId("wizard-protocol"), { target: { value: "techi-mi-r012/4" } });
    fireEvent.change(screen.getByTestId("wizard-pairing-seed"), { target: { value: "12002" } });
    fireEvent.change(screen.getByTestId("wizard-eligibility-floor"), { target: { value: "780" } });
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution?.pairing_seed).toBe(12002));
    const evo = validations(calls).at(-1)!.generation!.evolution!;
    expect(evo.protocol).toBe("techi-mi-r012/4");
    expect(evo.eligibility_floor).toBe(780);
    expect(validations(calls).at(-1)!.seed).toBe(1);
    expect(screen.getByTestId("wizard-effective-seeds")).toHaveTextContent("pairing seed 12002 · eligibility floor 780");
  });
});

describe("v03.19.3 protocol pre-check", () => {
  const ok = { research_mode: "local" as const, protocol: "techi-mi-r012/4", pairing_seed: 12001, eligibility_floor: 780 };
  it("a complete protocol choice has no problem", () => expect(pairingProblems(ok)).toEqual([]));
  it("refuses a missing or foreign pairing seed, a wrong floor and a non-local mode", () => {
    expect(pairingProblems({ ...ok, pairing_seed: null }).join()).toContain("pairing seed required");
    expect(pairingProblems({ ...ok, pairing_seed: 1 }).join()).toContain("pairing seed required");
    expect(pairingProblems({ ...ok, eligibility_floor: null }).join()).toContain("eligibility floor must be 780");
    expect(pairingProblems({ ...ok, research_mode: "hybrid_evolution" }).join()).toContain("local algorithmic research only");
    expect(pairingProblems({ ...ok, protocol: "techi-mi-r012/3" }).join()).toContain("unknown research protocol");
  });
  it("a free pairing seed must be a positive whole number", () => {
    expect(pairingProblems({ research_mode: "local", protocol: null, pairing_seed: 2.5, eligibility_floor: null })).toHaveLength(1);
    expect(pairingProblems({ research_mode: "local", protocol: null, pairing_seed: 7, eligibility_floor: null })).toEqual([]);
  });
});

describe("v03.19.3 campaign list labels", () => {
  it("local and hybrid research are not shown as AI generation", () => {
    expect(campaignModeLabel({ mode: "generate", research_mode: "local" })).toBe("Local algorithmic research");
    expect(campaignModeLabel({ mode: "generate", research_mode: "hybrid_evolution" })).toBe("Hybrid evolution (AI seeds)");
    expect(campaignModeLabel({ mode: "generate", research_mode: null })).toBe("AI generation");
    expect(campaignModeLabel({ mode: "existing" })).toBe("existing strategies");
  });
  it("CANDIDATES never reads as a qualification", () => {
    expect(outcomeLabel({ outcome: "CANDIDATES", qualification_stage: "development_passed_robustness_failed" }))
      .toBe("development passed · robustness failed · not qualified");
    expect(outcomeLabel({ outcome: "CANDIDATES", qualification_stage: "robustness_passed_validation_pending" }))
      .toBe("robustness passed · independent validation pending · not qualified");
    expect(outcomeLabel({ outcome: "CANDIDATES" })).toBe("development candidates · not qualified"); // an older server
    expect(outcomeLabel({ outcome: "NO_QUALIFIED_CANDIDATE", qualification_stage: "no_qualified_candidate" })).toBe("NO_QUALIFIED_CANDIDATE");
  });
});
