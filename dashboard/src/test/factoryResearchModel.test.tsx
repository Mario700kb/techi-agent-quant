// v03.4.9: the research model of a campaign is shown read-only where campaigns are displayed (model, effort,
// budget with an operator-approved override, and per paid call the sha256 of the exact request), in en and sq.
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ResearchCampaign, ResearchOverview } from "../api/types";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const REQUEST = "ab12cd34ef56".padEnd(64, "0");
const CAMPAIGN: ResearchCampaign = {
  name: "campaign-4", program: "SF-XAU-M15-MOM-001", server: "ICMarketsSC-Demo", created_at: "2026-11-26T08:00:00Z",
  preregistration_sha256: "e".repeat(64), model: "claude-fable-5-2", template_version_id: "5".repeat(64), prior_runs_at_creation: 135,
  ai_research: "excluded", ai_research_effective: "excluded",
  budget: { calls_used: 1, max_calls: 2, usd_spent: 1.91, max_usd: 6, candidates_accepted: 0, max_candidates: 10, pending_reservations: [], frozen: false },
  research_model: {
    model: "claude-fable-5-2", effort: "xhigh", profile: true, effective_effort: "xhigh", api_default_effort: "high",
    transport: "messages.stream", max_output_tokens: 64000, max_usd: 6, max_calls: 2, max_candidates: 10,
    budget_override: { max_usd: 6, max_output_tokens: 64000, reason: "Fable at xhigh needs 64 000 output tokens per call" },
    pricing: { input_per_mtok: 8, output_per_mtok: 40, source: "https://platform.claude.com/docs/en/about-claude/pricing", verified_on: "2026-11-25" },
    requires_30_day_retention: true,
    calls: [{ reservation: 9, request_sha256: REQUEST, estimate_usd: 2.950424, cost_usd: 1.91, outcome: "completed",
      response_model: "claude-fable-5-2", model_mismatch: false, thinking_tokens: 31000, output_tokens: 40000 }],
  },
  candidates: { accepted: 0, refused: 0 }, lifecycle: {}, snapshot: null, results: null,
};
const DATA = { versions: [], backtests: [], artifacts: [], campaigns: [CAMPAIGN], candidates: [], activity: [], cost_profiles: [],
  accounting: [], chain: { rows: 1, ok: true, first_bad: null, head: "abc", attested: [] } } as unknown as ResearchOverview;

function load(language: "en" | "sq") {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = language;
  const profile = { instrument: "XAUUSD", source: "mt5-gateway", unit: "price (ask - bid)", window_start: "2026-11-20T20:59:59Z",
    window_end: "2026-11-23T08:00:00Z", rows_read: 0, repeated_ticks: 0, invalid: 0, samples: 0, days: 0, weekdays: [],
    representative: false, overall: null, by_hour: {}, days_window: 28 };
  mockApi(data, { "factory/research": DATA, "factory/strategies": { versions: [], bundled: [] }, "factory/cost-profile": profile, "factory/cost-profiles": [] });
  renderApp("/factory?tab=campaigns");
}

async function openCampaigns(name: string) {
  const tab = await screen.findByRole("tab", { name });
  await userEvent.click(tab);
  await waitFor(() => expect(screen.queryAllByText(/Loading…|Duke u ngarkuar/)).toHaveLength(0));
}

describe("Strategy Factory · research model of a campaign (v03.4.9)", () => {
  it("shows model, effort, budget override and the request sha256 of each paid call (en)", async () => {
    load("en");
    await openCampaigns("Factory campaigns (history)");
    expect(await screen.findByText("Research model claude-fable-5-2 · effort xhigh · messages.stream")).toBeInTheDocument();
    expect(screen.getByText("BUDGET ABOVE THE DEFAULT CAP (OPERATOR-APPROVED)")).toBeInTheDocument();
    expect(screen.getByText("30-DAY RETENTION MODEL")).toBeInTheDocument();
    expect(screen.getByText(/Budget ≤ 6\.00 USD · ≤ 2 calls · ≤ 10 candidates · 64000 output tokens per call/)).toBeInTheDocument();
    expect(screen.getByText(/call 1: request ab12cd34ef56… · reserved 2\.9504 USD · cost 1\.9100 USD · completed/)).toBeInTheDocument();
    expect(screen.getByText(/thinking 31000 of 40000 output tokens/)).toBeInTheDocument();
    expect(screen.getByText(/Override reason: Fable at xhigh/)).toBeInTheDocument();
  });

  it("speaks Albanian", async () => {
    load("sq");
    await openCampaigns("Fushatat e fabrikës (historiku)");
    expect(await screen.findByText("Modeli i kërkimit claude-fable-5-2 · përpjekja xhigh · messages.stream")).toBeInTheDocument();
    expect(screen.getByText("BUXHET MBI KUFIRIN STANDARD (I MIRATUAR NGA OPERATORI)")).toBeInTheDocument();
    expect(screen.getByText(/Buxheti ≤ 6\.00 USD · ≤ 2 thirrje · ≤ 10 kandidatë/)).toBeInTheDocument();
    expect(screen.getByText(/thirrja 1: kërkesa ab12cd34ef56… · rezervuar 2\.9504 USD · kosto 1\.9100 USD · përfunduar/)).toBeInTheDocument();
  });
});
