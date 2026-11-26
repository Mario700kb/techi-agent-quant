// v03.5 research laboratory: compose → preview (shas, worst-case cost, DSR N) → create with password + code and
// the explicit budget approval; the dashboard never asks for a generation (paid calls stay on the host). Cost
// profiles: Standard vs Raw with verified / unverified labels. en + sq.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CostModelsView, LabOptions, LabPreview, ResearchCampaign, ResearchOverview } from "../api/types";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const TPL = "5340e645".padEnd(64, "a");
const SNAP = "3c33a000".padEnd(64, "b");
const PRE = "cb9cc42e".padEnd(64, "c");
const REQ = "999727b4".padEnd(64, "d");
const RAW = "7a7a7a7a".padEnd(64, "e");

const OPTIONS: LabOptions = {
  format: "techi-research-lab/1", generator: "techi-generator/5",
  models: [
    { id: "claude-opus-5-5", provider: "claude", display_name: "Claude Opus 5.5", effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "medium",
      max_output_tokens: 128000, input_per_mtok: 4, output_per_mtok: 20, pricing_source: "https://platform.claude.com/docs/en/about-claude/pricing",
      verified_on: "2026-11-25", requires_30_day_retention: false, transport: "messages.create", default: true },
    { id: "claude-fable-5-2", provider: "claude", display_name: "Claude Fable 5.2", effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "high",
      max_output_tokens: 128000, input_per_mtok: 8, output_per_mtok: 40, pricing_source: "https://platform.claude.com/docs/en/about-claude/pricing",
      verified_on: "2026-11-25", requires_30_day_retention: true, transport: "messages.stream", default: false },
  ],
  efforts: ["low", "medium", "high", "xhigh"],
  templates: [{ version_id: TPL, strategy_id: "SF-XAU-M15-MOM-001", version: "0.4", instrument: "XAUUSD", timeframe: "M15", family: "SF-XAU-MOM-001",
    family_members: ["SF-XAU-M5-MOM-001", "SF-XAU-M15-MOM-001", "SF-XAU-H1-MOM-001"], ready_servers: ["ICMarketsSC-Demo"], account_type: "standard",
    generator_supported: true }],
  snapshots: [{ sha256: SNAP, row: 61, format: "techi-market-research/2", template_version_id: TPL, dataset_sha256: "1b8fb2df".padEnd(64, "0"),
    server: "ICMarketsSC-Demo", timeframe: "M15", derived: true, window: "is_only", usable_by_lab: true }],
  cost_profiles: { standard: [], raw_recorded: [{ row: 90, row_hash: "f".repeat(64), sha256: RAW, format: "techi-cost-profile/2", kind: "ic_raw_modeled",
    server: "ICMarketsSC-Demo", account_type: "raw", unverified_assumptions: ["spread", "commission"], intact: true, created_at: "2026-11-26T03:00:00Z", operator: "op" }],
    default: "standard" },
  limits: { max_candidates: 10, max_calls: 2, default_max_usd: 2, default_max_output_tokens: 32000, absolute_max_usd: 8, absolute_max_output_tokens: 64000, objective_max_chars: 1000 },
  paid_generation: { from_ui: false, host_command: "maq-api factory generate --campaign {name} --confirm-paid-call" },
  family_dsr: { "SF-XAU-MOM-001": ["SF-XAU-M5-MOM-001", "SF-XAU-M15-MOM-001", "SF-XAU-H1-MOM-001"] },
  scheduled_research: { key: "research_schedule", enabled: false, released: false, can_run: false, stored: null, note: "not released" },
};

const PREVIEW: LabPreview = {
  format: "techi-research-lab/1", campaign: "campaign-6", preregistration: {}, preregistration_sha256: PRE, request_sha256: REQ,
  request_bytes: 88278, request_canonical: "{\"max_tokens\":12000,\"messages\":[]}", generator_version: "techi-generator/5", model: "claude-opus-5-5",
  effort: null, transport: "messages.create", candidates_this_call: 8,
  cost: { first_call_worst_case_usd: 0.449648, later_call_bound_usd: 0.471493, calls_worst_case_usd: 0.921141, budget_usd: 2,
    campaign_worst_case_usd: 0.921141, basis: "chars / 1.5" },
  dsr: { n_now: 135, planned_runs_max: 150, n_max: 285, method: "family", note: "" },
  budget_approval: { approve_usd: 2, override: null, default_caps: { max_usd: 2, max_output_tokens: 32000 }, absolute_ceilings: { max_usd: 8, max_output_tokens: 64000 } },
  cost_profile: { kind: "ic_standard_modeled", unverified_assumptions: [], verified: true },
  paid_generation: { from_ui: false, host_command: "maq-api factory generate --campaign campaign-6 --confirm-paid-call" },
  sent: false,
};

const CAMPAIGN5: ResearchCampaign = {
  name: "campaign-5", program: "SF-XAU-M15-MOM-001", server: "ICMarketsSC-Demo", created_at: "2026-11-26T01:00:00Z", preregistration_sha256: PRE,
  model: "claude-fable-5-2", template_version_id: TPL, prior_runs_at_creation: 135, ai_research: "excluded", ai_research_effective: "excluded",
  budget: { calls_used: 2, max_calls: 2, usd_spent: 5.123456, max_usd: 6, candidates_accepted: 3, max_candidates: 10, pending_reservations: [], frozen: true },
  research_model: { model: "claude-fable-5-2", effort: "xhigh", profile: true, effective_effort: "xhigh", api_default_effort: "high", transport: "messages.stream",
    max_output_tokens: 64000, max_usd: 6, max_calls: 2, max_candidates: 10, budget_override: { max_usd: 6, max_output_tokens: 64000, reason: "premium" },
    pricing: null, requires_30_day_retention: true, calls: [] },
  candidates: { accepted: 3, refused: 4 }, lifecycle: {}, snapshot: null,
  results: { label: "NO QUALIFIED CANDIDATES", dsr_basis_n: 285, snapshot_sha256: "1".repeat(64), bundle_sha256: "2".repeat(64), verdicts: { FAIL: 3 },
    not_evaluated: 0, recorded_at: "2026-11-26T05:00:00Z", ranking_criteria: "", ranking: [], results: [] },
};
const RESEARCH = { versions: [], backtests: [], artifacts: [], campaigns: [CAMPAIGN5], candidates: [], activity: [], cost_profiles: [],
  accounting: [], chain: { rows: 1, ok: true, first_bad: null, head: "abc", attested: [] }, market_research: [] } as unknown as ResearchOverview;

const HOURS = { "10": { p50: 0.18, p95: 0.22 }, "11": { p50: 0.18, p95: 0.22 }, "23": { p50: 0.19, p95: 0.5 } };
const RAW_HOURS = { "10": { p50: 0.08, p95: 0.12 }, "11": { p50: 0.08, p95: 0.12 }, "23": { p50: 0.09, p95: 0.4 } };
const COSTS: CostModelsView = {
  default: "standard", record_command: "maq-api factory raw-cost-model --version <template> --server <server>",
  standard: [{ format: "techi-cost-profile/1", kind: "ic_standard_modeled", server: "ICMarketsSC-Demo", account_type: "standard", template_version_id: TPL, verified: true,
    spread: { profile_sha256: "9".repeat(64), base_profile_sha256: "8".repeat(64), tick_file_sha256: "52947c81".padEnd(64, "0"), markup_spread_adjust: 0.1,
      overall: { p50: 0.18 }, hours: HOURS, windows: { pre_break: { p95: 0.5, window_minutes: 20 } }, row: 70, row_hash: "h".repeat(64), verdict: "PASS",
      representativeness: "confirmed", status: "verified", source: "evidence_spread_profile (C-16 PASS)" },
    commission: { round_turn_usd: 0, status: "verified", row: 71, source: "IC" }, swap: { swap_long: -48.617, swap_short: 33.066 }, unverified_assumptions: [] }],
  raw_recorded: [],
  raw_candidates: [{ template_version_id: TPL, server: "ICMarketsSC-Demo", available: true, sha256: RAW, recorded: false, document: {
    format: "techi-cost-profile/2", kind: "ic_raw_modeled", instrument: "XAUUSD", server: "ICMarketsSC-Demo", account_type: "raw", template_version_id: TPL,
    label: "modeled", spread: { profile_sha256: "8".repeat(64), tick_file_sha256: null, derived_from_row: 70, standard_profile_sha256: "9".repeat(64),
      standard_markup_spread_adjust: 0.1, status: "unverified", scenarios: [] },
    commission: { per_lot_per_side_usd: 3.5, round_turn_usd: 7, currency: "USD", source: "IC public pricing", status: "unverified",
      note: "public price, not yet verified on an account statement" },
    slippage: { scenarios_price_units: [0, 0.1, 0.3], status: "unverified" }, swap: { swap_long: -48.617, swap_short: 33.066, status: "unverified" },
    rollover: { daily_break: null, timezone_rule: "gmt2_gmt3_us_dst", triple_swap_day: "3", pre_break_minutes: 20, post_open_minutes: 60, status: "verified" },
    session_costs: { by_server_hour: RAW_HOURS, windows: { pre_break: { p95: 0.4 } }, status: "unverified" },
    contract: { contract_size: 100, tick_value: 1, status: "unverified" },
    assumptions: [{ id: "commission", status: "unverified", statement: "USD 3.50 per lot per side (7.00 round turn): public price, not yet verified on an account statement", source: "IC public pricing" },
      { id: "rollover_timing", status: "verified", statement: "swap at server midnight", source: "evidence_timezone row 5" }],
    unverified_assumptions: ["commission"], historical_raw_execution_costs: "none" } }],
};

function load(language: "en" | "sq" = "en") {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = language;
  return mockApi(data, { "factory/research": RESEARCH, "factory/lab": OPTIONS, "factory/cost-models": COSTS,
    "factory/lab/preview": PREVIEW,
    "factory/lab/campaigns": { campaign: "campaign-6", id: 6, preregistration_sha256: PRE, request_sha256: REQ, approved_budget_usd: 2,
      prior_runs_at_creation: 135, paid_generation: PREVIEW.paid_generation } });
}

describe("Strategy Factory → Research Lab", () => {
  it("previews the exact request, needs the budget approval and reauth to create, and never asks for a generation", async () => {
    const { calls } = load();
    renderApp("/factory?tab=lab");
    const form = await screen.findByRole("form", { name: "Compose a campaign pre-registration" });
    const preview = within(form).getByRole("button", { name: "Preview request" });
    expect(preview).toBeDisabled(); // no name yet
    await userEvent.type(within(form).getByLabelText("Campaign name"), "campaign-6");
    await userEvent.click(preview);
    expect(await screen.findByText(REQ)).toBeInTheDocument(); // full sha, monospace
    expect(screen.getByText(PRE)).toBeInTheDocument();
    expect(screen.getByText("0.4496")).toBeInTheDocument();
    expect(screen.getByText("0.9211")).toBeInTheDocument();
    expect(screen.getByText("285")).toBeInTheDocument();
    const sent = calls.find((c) => c.method === "POST" && c.url.endsWith("/factory/lab/preview"));
    expect(sent?.body).toEqual({ form: { name: "campaign-6", template_version_id: TPL, server: "ICMarketsSC-Demo", research_snapshot_sha256: SNAP,
      model: "claude-opus-5-5", cost_profile: "standard", max_candidates: 10, max_calls: 2, max_usd: 2, max_output_tokens: 12000 } });
    const create = screen.getByRole("button", { name: "Create campaign" });
    expect(create).toBeDisabled(); // the budget is not approved yet
    await userEvent.click(screen.getByLabelText(/I approve a budget of 2.00 USD/));
    expect(create).toBeEnabled();
    await userEvent.click(create);
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create" }));
    await screen.findByText("Campaign created");
    const created = calls.find((c) => c.method === "POST" && c.url.endsWith("/factory/lab/campaigns"));
    expect(created?.body).toMatchObject({ password: "operator-password-1", code: "123456", approve_budget_usd: 2,
      preregistration_sha256: PRE, request_sha256: REQ });
    expect(screen.getByText("maq-api factory generate --campaign campaign-6 --confirm-paid-call")).toBeInTheDocument();
    expect(calls.filter((c) => /generat/.test(c.url))).toEqual([]); // the dashboard never asks for a generation
  });

  it("marks a preview stale when the form changes and shows the Raw flag and the disabled schedule", async () => {
    load();
    renderApp("/factory?tab=lab");
    const form = await screen.findByRole("form", { name: "Compose a campaign pre-registration" });
    await userEvent.type(within(form).getByLabelText("Campaign name"), "campaign-6");
    await userEvent.click(within(form).getByRole("button", { name: "Preview request" }));
    await screen.findByText(REQ);
    await userEvent.type(within(form).getByLabelText("Campaign name"), "x");
    expect(screen.getByText("The form changed after this preview")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create campaign" })).toBeDisabled();
    await userEvent.selectOptions(within(form).getByLabelText("Cost profile"), "raw");
    expect(screen.getByText(/UNVERIFIED ASSUMPTIONS/)).toBeInTheDocument();
    expect(within(form).getByLabelText(/I acknowledge the unverified assumptions/)).not.toBeChecked();
    expect(within(form).getByLabelText("Run this research on a schedule")).toBeDisabled();
  });

  it("lists every campaign with model, effort, budget, cost, candidates and verdicts", async () => {
    load();
    renderApp("/factory?tab=lab");
    const row = (await screen.findByText("campaign-5")).closest("tr")!;
    for (const text of ["claude-fable-5-2", "xhigh", "6.00", "5.1235", "2/2", "3/4", "NO QUALIFIED CANDIDATES"]) {
      expect(within(row).getByText(text)).toBeInTheDocument();
    }
    // verdicts are compact in the table ("F3 · …"); the full counts stay in the title
    const verdict = within(row).getByTitle(/FAIL 3/);
    expect(verdict.textContent).toMatch(/^F3\b/);
  });

  it("renders in Albanian", async () => {
    load("sq");
    renderApp("/factory?tab=lab");
    expect(await screen.findByRole("form", { name: "Harto regjistrimin paraprak të një fushate" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Shiko paraprakisht kërkesën" })).toBeInTheDocument();
    expect(screen.getAllByText("Laboratori i kërkimit").length).toBeGreaterThan(0);
    expect(screen.getByText("Ende pa parashikim")).toBeInTheDocument();
  });
});

describe("Strategy Factory → Cost Profiles", () => {
  it("compares Standard and Raw with verified / unverified labels", async () => {
    load();
    renderApp("/factory?tab=cost-profiles");
    const commission = (await screen.findByText("Commission per lot, round turn (USD)")).closest("tr")!;
    expect(within(commission).getByText("0.00")).toBeInTheDocument();
    expect(within(commission).getByText("7.00 (3.50 per side)")).toBeInTheDocument();
    expect(within(commission).getByText("verified")).toBeInTheDocument();
    expect(within(commission).getByText("unverified")).toBeInTheDocument();
    const median = screen.getByText("Spread, median of hourly p50").closest("tr")!;
    expect(within(median).getByText("0.18")).toBeInTheDocument();
    expect(within(median).getByText("0.08")).toBeInTheDocument();
    expect(screen.getByText(/not recorded/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("No Raw cost model recorded")).toBeInTheDocument());
  });

  it("renders in Albanian", async () => {
    load("sq");
    renderApp("/factory?tab=cost-profiles");
    expect(await screen.findByText("Komisioni për lot, vajtje-ardhje (USD)")).toBeInTheDocument();
    expect(screen.getAllByText("e paverifikuar").length).toBeGreaterThan(0);
  });
});
