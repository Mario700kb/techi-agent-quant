// Localization quality gate (runtime): every page renders in English and Albanian with
// - no unresolved {placeholder} left in the text (interpolation and rich-text TN complete),
// - the same API requests (switching language never changes what the dashboard asks the server),
// - the same financial figures (numbers are not localized by the dictionary).
import { act, cleanup, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ResearchOverview } from "../api/types";
import { assistantRoutes, READY_STATE } from "./assistantData";
import marketResearch from "./fixtures/marketResearch.json";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const RESEARCH = {
  versions: [], backtests: [], artifacts: [], campaigns: [], candidates: [],
  activity: [{ at: "2026-11-24T17:40:41Z", what: "backtest FAIL", ref: "trial row 25", hash: "1ac8217ed58afd25" }],
  cost_profiles: [], accounting: [{ program: "SF-XAU-M5-MOM-001", backtest_trials: 9, backtest_runs: 135 }],
  chain: { rows: 74, ok: true, first_bad: null, head: "236f322f8ab52678" },
  market_research: [marketResearch],
} as unknown as ResearchOverview;

function scenario(language: "en" | "sq"): Scenario {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = language;
  return { ...data, "factory/research": RESEARCH, ...assistantRoutes(READY_STATE) };
}

const ROUTES = [
  "/", "/agents", "/signals", "/trading", "/risk", "/mt5", "/health", "/router", "/settings",
  "/settings/ai-providers", "/settings/mt5-accounts", "/settings/ai-models", "/settings/ai-profiles",
  "/settings/config-history", "/settings/assistant",
  ...["overview", "research", "campaigns", "lab", "cost-profiles", "strategies", "backtests", "market-costs", "evidence"].map((t) => `/factory?tab=${t}`),
];

async function render(route: string, language: "en" | "sq") {
  // same clock for both renders: forming bars and relative times depend on "now"
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-14T12:05:00Z") });
  const { calls } = mockApi(scenario(language));
  // an isolated QueryClient per render (renderApp): the page's queries never share cache with the other locale's render
  const { client } = renderApp(route);
  await screen.findAllByText(language === "sq" ? "Shkrimet e bllokuara" : "Writes locked");
  await waitFor(() => expect(screen.queryAllByText(/^(Loading…|Po ngarkohet…)$/)).toHaveLength(0), { timeout: 3000 });
  // text nodes joined with a separator: adjacent elements must not glue a label digit to a figure
  const read = () => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const parts: string[] = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) parts.push(n.textContent ?? "");
    return parts.join(" | ");
  };
  // Settled = this render's QueryClient is idle (no fetch in flight, no mutation), no loading fallback is shown and
  // neither the requests nor the text change over several consecutive event-loop turns (a late redirect, lazy page or
  // query that starts after the first paint changes one of them). Condition-based: no wall-clock sleep decides it.
  const STABLE_TURNS = 8;
  let stable = 0;
  let last = `${calls.length}|${read()}`;
  await waitFor(async () => {
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    const idle = client.isFetching() === 0 && client.isMutating() === 0
      && screen.queryAllByText(/^(Loading…|Po ngarkohet…)$/).length === 0;
    const now = `${calls.length}|${read()}`;
    stable = idle && now === last ? stable + 1 : 0;
    last = now;
    expect(stable).toBeGreaterThanOrEqual(STABLE_TURNS);
  }, { timeout: 10000, interval: 1 });
  const text = read();
  const requests = calls.filter((c) => c.method === "GET").map((c) => c.url).sort();
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  return { text, requests };
}

// Decimal figures (prices, money, percentages with decimals); the header clock and relative times have none.
const figures = (text: string) => (text.match(/-?\d[\d,]*\.\d+/g) ?? []).sort();

describe("localization quality gate (runtime)", () => {
  for (const route of ROUTES) {
    it(`${route}: complete interpolation, same requests and same figures in English and Albanian`, async () => {
      const en = await render(route, "en");
      const sq = await render(route, "sq");
      expect(en.text.match(/\{[a-z_]+\}/gi) ?? []).toEqual([]);
      expect(sq.text.match(/\{[a-z_]+\}/gi) ?? []).toEqual([]);
      expect(sq.requests).toEqual(en.requests);
      expect(figures(sq.text)).toEqual(figures(en.text));
    }, 30000);
  }
});
