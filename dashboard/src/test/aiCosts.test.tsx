// Estimated AI spend: tokens reported by each provider x a list price per model.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { usd } from "../components/aiCosts";
import type { AiCostSummary } from "../api/types";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const totals = (value: number, calls: number, analyses: number, unpriced = 0) => ({ usd: value, calls, analyses, unpriced_calls: unpriced });

const COSTS: AiCostSummary = {
  currency: "USD",
  basis: "estimate: tokens reported by each provider x list price per model",
  prices_as_of: "2026-11-22",
  totals: { today: totals(0.0081, 2, 1), last_7_days: totals(1.25, 40, 10), last_30_days: totals(6.37, 349, 103, 14), all_time: totals(6.37, 349, 103, 14) },
  by_model: [
    { agent_id: "claude", model: "claude-opus-5-5", calls: 38, tokens_in: 421553, tokens_out: 42906, usd: 2.544, priced: true, price: { input_per_mtok: 4, output_per_mtok: 20, source: "default" } },
    { agent_id: "gpt", model: "gpt-6-luna", calls: 14, tokens_in: 116580, tokens_out: 13027, usd: 0, priced: false, price: null },
  ],
  by_day: [{ day: "2026-11-22", usd: 0.0081, calls: 2 }],
  latest: [{ run_id: "run-1", instrument: "XAUUSD", timeframe: "H1", started_at: "2026-11-22T10:56:11Z", usd: 0.0081, tokens_in: 2400, tokens_out: 600, agents: { gpt: 0.0027, claude: 0.0054 } }],
  prices: [
    { model: "claude-opus-5-5", input_per_mtok: 4, output_per_mtok: 20, source: "default", used: true },
    { model: "deepseek-flash", input_per_mtok: 0.3, output_per_mtok: 1.2, source: "default", used: false },
  ],
  unpriced_models: ["gpt-6-luna"],
};

describe("Settings → AI Providers · AI costs", () => {
  it("shows today, 7 days, 30 days and the total, per model, as an estimate", async () => {
    mockApi(scenarios.loaded, { "ai-costs": COSTS });
    renderApp("/settings/ai-providers");
    expect(await screen.findByText("AI costs (estimate)")).toBeInTheDocument();
    expect((await screen.findAllByText("$6.37")).length).toBe(2);  // 30 days and total (the costs answer after the title)
    expect(screen.getAllByText("$0.0081").length).toBeGreaterThan(0);  // today: a cent fraction stays visible
    expect(screen.getByText("$2.54")).toBeInTheDocument();
    expect(screen.getByText("14 call(s) have no price yet")).toBeInTheDocument();
    expect(screen.getByText(/Set a price for these models below: gpt-6-luna/)).toBeInTheDocument();
    expect(screen.getByText(/The invoice in each provider's console is the real figure/)).toBeInTheDocument();
  });

  it("P-03: an incomplete window is a lower bound, and calls without usage are reported apart", async () => {
    const incomplete = { ...COSTS, totals: { ...COSTS.totals,
      today: { ...totals(0.0081, 2, 1), unknown_cost_calls: 0, complete: true },
      all_time: { ...totals(6.37, 349, 103, 14), unknown_cost_calls: 29, complete: false } } };
    mockApi(scenarios.loaded, { "ai-costs": incomplete });
    renderApp("/settings/ai-providers");
    expect(await screen.findByText("≥ $6.37")).toBeInTheDocument();
    expect(screen.getAllByText("$0.0081").length).toBeGreaterThan(0); // complete: no ≥
    expect(screen.getByText("14 call(s) have no price yet")).toBeInTheDocument();
    expect(screen.getByText("29 call(s) reported no usage")).toBeInTheDocument();
  });

  it("saves only the prices the operator changed", async () => {
    const { calls } = mockApi(scenarios.loaded, { "ai-costs": COSTS });
    renderApp("/settings/ai-providers");
    await userEvent.click(await screen.findByText("Prices per model (USD per 1M tokens)"));
    const input = screen.getByLabelText("gpt-6-luna input price");
    const output = screen.getByLabelText("gpt-6-luna output price");
    await userEvent.type(input, "0.5");
    await userEvent.type(output, "2");
    expect(screen.queryByLabelText("deepseek-flash input price")).toBeNull();  // unused default: hidden
    await userEvent.click(screen.getByRole("button", { name: "Save prices" }));
    const put = calls.find((c) => c.method === "PUT" && c.url === "/api/v1/settings/ai-prices");
    expect(put?.body).toEqual({ prices: { "gpt-6-luna": { input_per_mtok: 0.5, output_per_mtok: 2 } } });
    expect(await screen.findByText("Saved; every past call was re-estimated.")).toBeInTheDocument();
  });

  it("refuses a half-filled price instead of saving 0", async () => {
    const { calls } = mockApi(scenarios.loaded, { "ai-costs": COSTS });
    renderApp("/settings/ai-providers");
    await userEvent.click(await screen.findByText("Prices per model (USD per 1M tokens)"));
    await userEvent.type(screen.getByLabelText("gpt-6-luna input price"), "0.5");
    await userEvent.click(screen.getByRole("button", { name: "Save prices" }));
    expect(await screen.findByText("Enter a price of 0 or more for gpt-6-luna")).toBeInTheDocument();
    expect(calls.some((c) => c.url === "/api/v1/settings/ai-prices")).toBe(false);
  });

  it("speaks Albanian", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data, { "ai-costs": COSTS });
    renderApp("/settings/ai-providers");
    expect(await screen.findByText("Kostot e AI (vlerësim)")).toBeInTheDocument();
    expect(screen.getByText("Sot (UTC)")).toBeInTheDocument();
  });
});

describe("Analysis run · AI cost", () => {
  it("shows the run's estimated cost and tokens", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    const detail = data["analysis-runs/:id"] as { run: Record<string, unknown> };
    Object.assign(detail.run, { simulated: false, cost_usd: 0.0081, tokens_in: 2400, tokens_out: 600 });
    mockApi(data);
    renderApp("/runs/run-1");
    const row = (await screen.findByText("AI cost (estimate)")).closest("div")!;
    expect(within(row.parentElement!).getByText(/\$0\.0081 · 2,400 \/ 600 tokens/)).toBeInTheDocument();
  });
});

describe("usd", () => {
  it("keeps a cent fraction visible and never invents a value", () => {
    expect(usd(null)).toBe("—");
    expect(usd(0)).toBe("$0.00");
    expect(usd(0.0027)).toBe("$0.0027");
    expect(usd(6.374)).toBe("$6.37");
  });
});
