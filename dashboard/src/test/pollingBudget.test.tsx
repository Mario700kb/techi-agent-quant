/**
 * Polling budget (overnight perf audit, Agent D): renders every page with the production query
 * defaults, a fake clock and a fake change stream, and COUNTS the API reads per minute while the
 * page is visible and while the document is hidden. Nothing is estimated: the numbers come from
 * the fetch mock. Set POLL_REPORT=<file> to write the per-page, per-endpoint counts as JSON.
 *
 * Stream model (production): the market monitor polls the gateway every 2 s and bumps the market
 * counter each poll (services/market.py), so a tick with a new `market` arrives every 2 s; the data
 * counter (`version`) is modelled as changing once a minute (an analysis run, an ingest, a write).
 */
import { QueryClientProvider, type Query, type QueryClient } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { writeFileSync } from "node:fs";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { createQueryClient } from "../lib/queryClient";
import { LEARNING_STALE_MS, applyQueryPolicy, followsLiveUpdates } from "../lib/queryPolicy";
import { assistantRoutes, READY_STATE } from "./assistantData";
import { mockApi, scenarios } from "./render";

(globalThis as { keepFolds?: boolean }).keepFolds = true; // what a page reads by itself: its folds stay closed

const MINUTE = 60_000;

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onerror: (() => void) | null = null;
  private listeners: Array<(event: MessageEvent<string>) => void> = [];
  private timer: ReturnType<typeof setInterval>;
  private ticks = 0;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
    this.timer = setInterval(() => this.tick(), 2000);
  }
  addEventListener(_type: string, fn: (event: MessageEvent<string>) => void) {
    this.listeners.push(fn);
  }
  private tick() {
    this.ticks += 1;
    const data = JSON.stringify({ version: Math.floor(this.ticks / 30), market: this.ticks });
    for (const fn of this.listeners) fn({ data } as MessageEvent<string>);
  }
  close() {
    this.closed = true;
    clearInterval(this.timer);
  }
}

let visibility: DocumentVisibilityState = "visible";
function setVisibility(next: DocumentVisibilityState) {
  visibility = next;
  document.dispatchEvent(new Event("visibilitychange", { bubbles: true }));
}

const COMPLETED = {
  key: "rc-0001", version: 3, name: "done", mode: "existing", status: "completed", strategies: [], roles: {}, generation: null,
  development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: [] },
  robustness: { enabled: false, dataset: null }, limits: { max_generated: 0, max_iterations: 0, max_backtests: 1, max_duration_hours: 1, max_ai_usd: 0 },
  exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], generated: [], iterations: [],
  experiment: null, names: {}, progress: { planned: 0, by_state: {}, problems: [] }, evaluations: {},
  outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
};
const CAMPAIGNS = {
  campaigns: [{ key: "rc-0001", version: 3, name: "done", mode: "existing", status: "completed", strategies: 0, outcome: "NO_QUALIFIED_CANDIDATE", created_at: "2026-12-05T10:00:00Z" }],
  preset: null, generation: { available: false, reason: "not released" },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
  trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
};
const RESEARCH = {
  "research/campaigns": CAMPAIGNS,
  "research/campaigns/rc-0001": COMPLETED,
  "research/inputs": { configured: false, strategies: [], datasets: [], cost_models: [] },
  ...assistantRoutes(READY_STATE), // every page carries the assistant's button and its state
};

export const ROUTES = [
  "/", "/agents", "/diagnostics", "/factory", "/research", "/research?campaign=rc-0001", "/strategies", "/learning",
  "/advanced", "/mt5", "/router", "/terminals", "/scheduler", "/signals", "/risk", "/trading/intraday", "/trading/scalping", "/trading/crypto", "/control", "/health",
  "/research?view=campaigns", "/research?view=lessons", "/research?view=candidates", "/research?view=backtests", "/research?view=history", "/strategies?tab=manager", "/signals?view=history", "/signals?view=usage", "/actions",
  "/settings", "/settings/ai-providers", "/settings/ai-models", "/settings/ai-profiles", "/settings/config-history",
  "/settings/mt5-accounts", "/settings/security", "/settings/scalping", "/settings/assistant", "/settings/schedule", "/settings/maintenance",
];

/** Pages with live quote charts (market/ticks once a second while visible, by design). */
const LIVE_CHART_PAGES = new Set(["/", "/trading/intraday", "/trading/scalping", "/trading/crypto"]);

export interface PageCount { visible: Record<string, number>; hidden: Record<string, number>; visibleTotal: number; hiddenTotal: number }

function tally(calls: Array<{ method: string; url: string }>, from: number): Record<string, number> {
  const out: Record<string, number> = {};
  for (const c of calls.slice(from)) {
    if (c.method !== "GET") continue;
    const path = (c.url.split("?")[0] ?? "").replace(/^\/api\/v1\//, "");
    out[path] = (out[path] ?? 0) + 1;
  }
  return out;
}
const sum = (r: Record<string, number>) => Object.values(r).reduce((a, b) => a + b, 0);

/** Advance the fake clock in 250 ms steps; between steps let real macrotasks run (the Response body is
 * read on Node's own queue), so a read lands at the simulated time it was issued, not at a window edge. */
async function advance(ms: number) {
  for (let t = 0; t < ms; t += 250) {
    await act(() => vi.advanceTimersByTimeAsync(250));
    for (let i = 0; i < 3; i++) await new Promise<void>((resolve) => setImmediate(resolve));
  }
}

/** One page: 10 s to settle, then one visible minute and one hidden minute. */
export async function measure(route: string, client: QueryClient, overrides: Record<string, unknown> = {}): Promise<PageCount> {
  const { calls } = mockApi(scenarios.loaded, { ...RESEARCH, ...overrides });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
  await advance(10_000);
  const v0 = calls.length;
  await advance(MINUTE);
  const visible = tally(calls, v0);
  await act(async () => setVisibility("hidden"));
  const h0 = calls.length;
  await advance(MINUTE);
  const hidden = tally(calls, h0);
  return { visible, hidden, visibleTotal: sum(visible), hiddenTotal: sum(hidden) };
}

const report: Record<string, PageCount> = {};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  vi.setSystemTime(new Date("2026-12-09T03:00:00Z"));
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  Object.defineProperty(document, "hidden", { configurable: true, get: () => visibility === "hidden" });
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  visibility = "visible";
});

describe("polling budget per page (reads per minute)", () => {
  it.each(ROUTES)("%s", async (route) => {
    const client = createQueryClient({ retry: false });
    const counts = await measure(route, client);
    report[route] = counts;
    if (process.env.READS) console.log(route, counts.visibleTotal, JSON.stringify(Object.entries(counts.visible).sort((a, b) => b[1] - a[1]).slice(0, 14)));
    client.clear();
    // No read while the document is hidden: no interval, no stream-driven refetch.
    expect(counts.hidden).toEqual({});
    // The research learning view (~8 s server side) is never polled.
    expect(counts.visible["research/learning"] ?? 0).toBe(0);
    // A completed campaign's detail is never polled, and the list of finished campaigns is not polled within
    // the minute: the one read left is the stream's one "data changed" tick of the minute.
    expect(counts.visible["research/campaigns/rc-0001"] ?? 0).toBeLessThanOrEqual(1);
    expect(counts.visible["research/campaigns"] ?? 0).toBeLessThanOrEqual(1);
    // The closed assistant: its state once a minute, nothing else (its settings page reads its document once, before this minute).
    for (const [path, reads] of Object.entries(counts.visible).filter(([p]) => p.startsWith("assistant/"))) expect(path === "assistant/state" && reads, path).toBe(1);
    // Budget (after the 2026-12-09 change; the live charts read quotes once a second while visible).
    expect(counts.visibleTotal).toBeLessThanOrEqual(LIVE_CHART_PAGES.has(route) ? 254 : 125); // 240 + V3.1: the header's scalping quote, the two ledgers and the stop state beside the chart (every 15 to 60 s)
  }, 30_000);

  it("keeps polling a RUNNING campaign (list and detail at most every 30 s)", async () => {
    const running = { ...COMPLETED, status: "running" };
    const list = { ...CAMPAIGNS, campaigns: [{ ...CAMPAIGNS.campaigns[0], status: "running", outcome: null }] };
    const client = createQueryClient({ retry: false });
    const counts = await measure("/research?campaign=rc-0001", client, { "research/campaigns": list, "research/campaigns/rc-0001": running });
    client.clear();
    report["/research?campaign=rc-0001 (running)"] = counts;
    // 30 s interval (2 a minute) plus at most the stream tick of the minute; never the 15 s page interval (4+).
    for (const path of ["research/campaigns", "research/campaigns/rc-0001"]) {
      expect(counts.visible[path]).toBeGreaterThanOrEqual(2);
      expect(counts.visible[path]).toBeLessThanOrEqual(3);
    }
    expect(counts.hidden).toEqual({});
  }, 30_000);

  it("the open assistant stays inside the budget of its page: its state every 15 s, its running task once a minute", async () => {
    for (const [route, limit] of [["/trading/scalping", 254], ["/risk", 125]] as const) {
      const { calls } = mockApi(scenarios.loaded, RESEARCH);
      const client = createQueryClient({ retry: false });
      const { unmount } = render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[route]}><App /></MemoryRouter></QueryClientProvider>);
      await advance(10_000);
      await act(async () => screen.getByTestId("assistant-button").click());
      await advance(5_000);
      const from = calls.length;
      await advance(MINUTE);
      const visible = tally(calls, from);
      expect(Object.fromEntries(Object.entries(visible).filter(([p]) => p.startsWith("assistant/")))).toEqual({ "assistant/state": 4, "assistant/tasks": 1 });
      expect(sum(visible)).toBeLessThanOrEqual(limit);
      await act(async () => screen.getByRole("button", { name: /^Recommendations/ }).click()); // read once when its section opens, never again by itself
      await advance(5_000);
      const later = calls.length;
      await advance(MINUTE);
      expect(calls.slice(later).filter((c) => c.url.includes("group=recommendations"))).toEqual([]);
      expect(sum(tally(calls, later))).toBeLessThanOrEqual(limit);
      await act(async () => setVisibility("hidden"));
      const hidden = calls.length;
      await advance(MINUTE);
      expect(tally(calls, hidden)).toEqual({});
      await act(async () => setVisibility("visible"));
      unmount();
      client.clear();
    }
  }, 60_000);

  it("reads nothing for a folded section of Controls", async () => {
    const { calls } = mockApi(scenarios.loaded, RESEARCH);
    const client = createQueryClient({ retry: false });
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={["/diagnostics"]}><App /></MemoryRouter></QueryClientProvider>);
    await advance(MINUTE);
    client.clear();
    const read = Object.keys(tally(calls, 0));
    expect(read).toContain("ai-diagnostics/scorecard");
    for (const path of ["ai-diagnostics", "ai-diagnostics/decision-statistics", "ai-diagnostics/replay", "ai-diagnostics/cost-optimization", "ai-diagnostics/malformed", "ai-diagnostics/experiments", "fusion2/agents"]) expect(read).not.toContain(path);
    expect(calls.filter((c) => c.url.startsWith("/api/v1/ai-diagnostics/scorecard"))).toHaveLength(1); // renewed every hour on the server, read every 5 minutes at most
  }, 30_000);

  it("does not read an opened section of Controls again on a data tick, nor anything of it once it is folded", async () => {
    const { calls } = mockApi(scenarios.loaded, RESEARCH);
    const client = createQueryClient({ retry: false });
    const { container } = render(<QueryClientProvider client={client}><MemoryRouter initialEntries={["/diagnostics"]}><App /></MemoryRouter></QueryClientProvider>);
    await advance(5_000);
    const sections = [...container.querySelectorAll<HTMLDetailsElement>("details[data-fold=lazy]")].slice(-4); // C to F, before any of them shows folds of its own
    const turn = (open: boolean) => act(async () => { for (const fold of sections) { fold.open = open; fold.dispatchEvent(new Event("toggle")); } });
    await turn(true);
    await advance(10_000);
    const EVIDENCE = ["ai-diagnostics", "ai-diagnostics/decision-statistics", "ai-diagnostics/replay", "ai-diagnostics/cost-optimization", "ai-diagnostics/malformed", "ai-diagnostics/experiments", "fusion2/agents"];
    const first = tally(calls, 0);
    for (const path of EVIDENCE) expect(first[path], path).toBe(1);
    const from = calls.length;
    await advance(2 * MINUTE); // two ticks that say "data changed"
    const again = tally(calls, from);
    expect(Object.keys(again)).not.toHaveLength(0); // the ticks did reach the page
    for (const path of EVIDENCE) expect(again[path] ?? 0, path).toBe(0);
    await turn(false);
    const folded = calls.length;
    await advance(6 * MINUTE); // longer than the five minutes after which an open section reads again
    const later = tally(calls, folded);
    for (const path of EVIDENCE) expect(later[path] ?? 0, path).toBe(0);
    client.clear();
  }, 60_000);

  it("writes the report", () => {
    const target = process.env.POLL_REPORT;
    if (target) writeFileSync(target, JSON.stringify(report, null, 2));
    expect(Object.keys(report).length).toBe(ROUTES.length + 1);
  });
});

describe("polling policy (lib/queryPolicy.ts)", () => {
  const query = (data: unknown) => ({ state: { data } }) as unknown as Query;
  const intervalOf = (options: { refetchInterval?: unknown }) => options.refetchInterval as unknown as (q: Query) => unknown;
  it("never polls the research learning view and keeps it fresh for 5 minutes; the stream does not refetch it", () => {
    const options = applyQueryPolicy({ queryKey: ["research-learning"], refetchInterval: 15_000, staleTime: 5_000 });
    expect(intervalOf(options)(query({}))).toBe(false);
    expect(options.staleTime).toBe(LEARNING_STALE_MS);
    expect(followsLiveUpdates(["research-learning"])).toBe(false);
    expect(followsLiveUpdates(["research-campaigns"])).toBe(true);
    expect(followsLiveUpdates(["broker"])).toBe(true);
  });
  it("stops polling a terminal campaign and slows the idle list; other queries keep their options", () => {
    const detail = applyQueryPolicy({ queryKey: ["research-campaign", "rc-1"], refetchInterval: 15_000 });
    const interval = intervalOf(detail);
    for (const status of ["completed", "cancelled", "stopped_limit"]) expect(interval(query({ status }))).toBe(false);
    for (const status of ["running", "paused", "draft"]) expect(interval(query({ status }))).toBe(30_000);
    expect(interval(query(undefined))).toBe(30_000);
    const list = applyQueryPolicy({ queryKey: ["research-campaigns"], refetchInterval: 15_000 });
    const listInterval = intervalOf(list);
    expect(listInterval(query({ campaigns: [{ status: "completed" }, { status: "draft" }] }))).toBe(120_000);
    expect(listInterval(query({ campaigns: [{ status: "running" }] }))).toBe(30_000);
    // an observer without an interval (Overview's summary) stays without one
    const quiet = applyQueryPolicy<{ queryKey: string[]; staleTime: number; refetchInterval?: number }>({ queryKey: ["research-campaigns"], staleTime: 60_000 });
    expect(intervalOf(quiet)(query({ campaigns: [] }))).toBeUndefined();
    const other = { queryKey: ["broker"], refetchInterval: 15_000 };
    expect(applyQueryPolicy(other)).toBe(other);
  });
});
