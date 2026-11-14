// Phase 2.5 regressions: simulated results are labelled, freshness has four explicit states,
// readiness never shows UNVERIFIED as success, build metadata is real or UNKNOWN, and a
// submission carries an idempotency key.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentView, Health, MarketView, QuoteView, RunDetail } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const loaded = scenarios.loaded as Record<string, unknown>;

function simulatedRun(): RunDetail {
  const base = structuredClone(loaded["analysis-runs/:id"]) as RunDetail;
  base.run = { ...base.run, simulated: true, source: "operator", mode: "offline_simulation", data_source: "mt5-gateway" };
  base.outputs = base.outputs.map((o) => ({ ...o, simulated: true, confidence_basis: "simulated_heuristic" }));
  if (base.fusion) base.fusion = { ...base.fusion, simulated: true, consensus_basis: "simulated_agents_not_independent" };
  if (base.signal) base.signal = { ...base.signal, simulated: true, risk_outcome: "approved", research_action: "BUY", final_action: "BUY" };
  base.fusion_explanation = ["3 of 3 agent(s) voted (3 BUY).", "SIMULATED: their agreement is not independent model consensus."];
  base.provenance = {
    mode: "offline_simulation", simulated: true, agents_kind: "simulated", confidence_basis: "simulated_heuristic",
    consensus_basis: "simulated_agents_not_independent", confirmed_at: null, cost_acknowledged: false, retries: 0,
    calls: [{ agent: "gpt", model: "simulated-gpt", provider: "simulated (no provider)", transport: "in-process", timeout_seconds: 10, called_at: null, latency_ms: 1, status: "ok", attempts: 1, error: null }],
    market_data: { kind: "historical_demo", label: "Historical DEMO bars (not current: market closed)", source: "mt5-gateway", origin: "demo", freshness: "market_closed" },
    config: { fusion_config_sha256: "a".repeat(64) }, code: null,
    execution: { authorized: false, broker_writes_locked: true, note: "Analysis only." },
  };
  return base;
}

describe("Analysis result (Phase 2.5)", () => {
  it("labels a simulated run everywhere and never implies execution", async () => {
    mockApi(scenarios.loaded, { "analysis-runs/:id": simulatedRun() });
    renderApp("/runs/any");
    expect(await screen.findByText("SIMULATED — not real AI analysis")).toBeInTheDocument();
    expect(screen.getAllByText("SIMULATED").length).toBeGreaterThan(1);
    // in the banner and in the fusion explanation
    expect(screen.getAllByText(/not independent model consensus/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Analysis only — not an execution permission")).toBeInTheDocument();
    const risk = screen.getByText("Risk decision").closest("section")!;
    expect(within(risk).getByText("Execution permitted")).toBeInTheDocument();
    expect(within(risk).getByText("NO")).toBeInTheDocument();
    expect(screen.getAllByText("heuristic").length).toBeGreaterThan(0); // not a model confidence
    expect(screen.getByText("Historical DEMO bars (not current: market closed)")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Votes:/ })).toBeInTheDocument();
  });

  it("explains risk rejections in plain language", async () => {
    const detail = structuredClone(loaded["analysis-runs/:id"]) as RunDetail;
    detail.risk_reasons = [{ code: "daily_loss_limit_reached", title: "Daily loss limit reached", detail: "Today's closed losses reached the daily loss limit." }];
    mockApi(scenarios.loaded, { "analysis-runs/:id": detail });
    renderApp("/runs/any");
    const reasons = await screen.findByLabelText("Risk reasons");
    expect(within(reasons).getByText("Daily loss limit reached")).toBeInTheDocument();
    expect(within(reasons).getByText("daily_loss_limit_reached")).toBeInTheDocument();
  });
});

describe("Market freshness (Phase 2.5)", () => {
  it("shows FRESH, STALE, MARKET CLOSED and UNAVAILABLE with their reasons", async () => {
    const market = structuredClone(loaded.market) as MarketView;
    const template = market.instruments[0]!;
    const quote = (instrument: string, freshness: QuoteView["freshness"], detail: string | null): QuoteView => ({
      ...template, instrument, freshness, freshness_detail: detail, freshness_reason: freshness,
    });
    market.instruments = [
      quote("EURUSD", "fresh", "3s old (limit 120s)"),
      quote("GBPUSD", "stale", "900s old, limit 120s, while the market should be open"),
      quote("XAUUSD", "market_closed", "market closed (weekend); last quote 50000s old"),
      quote("USDJPY", "unavailable", "quote time is 7200s ahead of UTC"),
    ];
    market.summary = { fresh: 1, stale: 1, market_closed: 1, unavailable: 1 };
    market.server_time = {
      configured_offset_hours: 0, offset_source: "manual", detail: null, last_tick_skew_seconds: 7200, last_tick_symbol: "USDJPY",
      observed_at: null, suggested_offset_hours: 2, warning: "ticks arrive 7200s in the future: restart with --server-offset-hours 2",
    };
    mockApi(scenarios.loaded, { market });
    renderApp("/trading");
    const card = (await screen.findByText("Instruments")).closest("section")!;
    expect(await within(card).findByText("Broker server time looks wrong")).toBeInTheDocument();
    for (const label of ["FRESH", "STALE", "MARKET CLOSED", "UNAVAILABLE"]) expect(within(card).getAllByText(label).length).toBeGreaterThan(0);
    expect(within(card).getByText(/while the market should be open/)).toBeInTheDocument();
  });
});

describe("Provider readiness (Phase 2.5)", () => {
  it("shows UNVERIFIED sign-in as unverified, never as yes", async () => {
    const agents = structuredClone(loaded.agents) as AgentView[];
    agents[0] = {
      ...agents[0]!,
      readiness: {
        ...agents[0]!.readiness,
        installed: { state: "yes", detail: "`claude --version`: 2.0.0" },
        authenticated: { state: "unverified", detail: "no free sign-in check exists for this CLI" },
        reachable: { state: "no", detail: "api.anthropic.com not reachable" },
        model_accessible: { state: "unverified", detail: "only a model call could prove access" },
      },
    };
    mockApi(scenarios.loaded, { agents });
    renderApp("/agents");
    const card = (await screen.findByText(agents[0]!.display_name, { selector: "div" })).closest("section")!;
    const list = within(card).getByLabelText(`${agents[0]!.display_name} readiness`);
    expect(within(list).getAllByText("Unverified")).toHaveLength(2);
    expect(within(list).getByText("Yes")).toBeInTheDocument(); // installed only
    expect(within(list).getByText("No")).toBeInTheDocument();
  });
});

describe("Build metadata and runtime (Phase 2.5)", () => {
  it("shows UNKNOWN rather than an invented commit", async () => {
    mockApi(scenarios.loaded);
    renderApp("/health");
    expect(await screen.findByText(/commit UNKNOWN/)).toBeInTheDocument();
    expect((await screen.findAllByText("0.1.0+unknown")).length).toBeGreaterThanOrEqual(2); // stat + footer
  });

  it("shows the running commit and asks for a restart when the checkout moved", async () => {
    const health = structuredClone(loaded.health) as Health;
    health.build = { version: "0.1.0", build: "0.1.0+g4d357b5aaaaa", commit: "4d357b5aaaaa".padEnd(40, "0"), short_commit: "4d357b5aaaaa", branch: "techi/development", dirty: false, commit_time: null, source: "git" };
    health.git_commit = "4d357b5aaaaa";
    health.checkout_commit = "999999999999";
    health.restart_required = true;
    mockApi(scenarios.loaded, { health });
    renderApp("/health");
    expect(await screen.findByText("Restart the API to run the checked-out code")).toBeInTheDocument();
    expect(screen.getByText(/techi\/development · 4d357b5aaaaa \(git\)/)).toBeInTheDocument();
  });
});

describe("Operator analysis (Phase 2.5)", () => {
  it("sends one idempotency key per submission", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/agents");
    const form = await screen.findByRole("form", { name: "Analysis request" });
    await userEvent.click(within(form).getByRole("button", { name: "Run offline simulation" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/analysis/requests")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/analysis/requests")!;
    expect(post.headers["Idempotency-Key"]).toMatch(/^ui-[A-Za-z0-9_-]{8,61}$/);
  });
});
