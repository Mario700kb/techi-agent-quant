import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const range = (estimate: number | null, n: number, sessions: number, ci: [number, number] | null = null) =>
  ({ estimate, n, sessions, ci_low: ci?.[0] ?? null, ci_high: ci?.[1] ?? null });
const figures = (asked: number, answers: number) => ({
  asked, answers, sessions: 6, buy: 3, sell: 1, hold: answers - 4, valid_share: range(answers / asked, asked, 6),
  call_share: range(0.4, answers, 6, [0.22, 0.58]), paper_trades: 6, paper_r: null as ReturnType<typeof range> | null, avg_confidence: 0.61, cost_usd: 0.12,
  failed: 1 as number | null, left_out: 3 as number | null, availability_rate: 0.8 as number | null, validity_rate: 0.909 as number | null, latency_p50_ms: 7200 as number | null, latency_p95_ms: 21000 as number | null,
});
const version = (prompt: string, first: string) => ({ ...figures(6, 5), model: "m1", prompt, request: "entry-rules/2", first, last: first });
const gpt = { subject: "gpt", ...figures(12, 10), versions_seen: 2, versions: [version("p2aaaaaa", "2026-12-16T10:00:00+00:00"), version("p1aaaaaa", "2026-12-14T10:00:00+00:00")] };
const fused = { ...gpt, subject: "fusion", paper_r: range(-0.25, 6, 6, [-0.9, 0.4]), versions: [], versions_seen: 0, failed: null, left_out: null, availability_rate: null, validity_rate: null, latency_p50_ms: null, latency_p95_ms: null };
const absent = { ...figures(0, 0), subject: "nvidia", sessions: 0, buy: 0, sell: 0, hold: 0, valid_share: range(null, 0, 0), call_share: range(null, 0, 0), paper_trades: 0, avg_confidence: null, cost_usd: null,
  failed: 0, left_out: 7, availability_rate: 0, validity_rate: null, latency_p50_ms: null, latency_p95_ms: null, versions: [], versions_seen: 0 };
const stats = {
  ...(scenarios.loaded["ai-diagnostics/decision-statistics"] as object),
  periods: { day: { from: "2026-12-17", subjects: [] }, week: { from: "2026-12-14", subjects: [gpt, absent, fused] }, month: { from: "2026-12", subjects: [gpt] }, all: { from: "all", subjects: [gpt] } },
  history: { day: [{ from: "2026-12-16", subjects: [{ subject: "gpt", answers: 9, calls: 7, trades: 0, total_r: null }] }], month: [], week: [{ from: "2026-12-14", subjects: [{ subject: "gpt", answers: 10, calls: 4, trades: 2, total_r: null }, { subject: "fusion", answers: 10, calls: 2, trades: 2, total_r: -0.5 }] }] },
};

it("shows every agent and version with its sample and its range, and says what is not known", async () => {
  mockApi(scenarios.loaded, { "ai-diagnostics/decision-statistics": stats });
  renderApp("/diagnostics");
  const agents = await screen.findByRole("region", { name: "Decisions by agent" });
  const row = within(within(agents).getByText("gpt").closest("tr")!);
  expect(row.getByText("10 / 12")).toBeInTheDocument();
  expect(row.getByText("22% … 58%")).toBeInTheDocument();
  expect(row.getByTitle("10 cases in 6 sessions")).toBeInTheDocument();
  expect(row.getByText("90.9%")).toBeInTheDocument();
  expect(row.getByText("80.0%")).toBeInTheDocument();
  expect(row.getByText("1 failed")).toBeInTheDocument();
  expect(row.getByText("7.2 s / 21.0 s")).toBeInTheDocument();
  expect(row.queryByText(/ R$/)).not.toBeInTheDocument(); // the result of a trade is not an agent's
  expect(within(within(agents).getByText("Fused decision").closest("tr")!).getByTitle("6 cases in 6 sessions")).toBeInTheDocument();
  // an agent no run could use stays in the list, without an invented answer
  const out = within(within(agents).getByText("nvidia").closest("tr")!);
  expect(out.getByText("unavailable: left out of 7 runs")).toBeInTheDocument();
  expect(out.getByText("0.0%")).toBeInTheDocument();
  expect(out.queryByText(/NaN|0 \/ 0/)).not.toBeInTheDocument();
  expect(screen.getAllByRole("link", { name: "Costs are in Usage and cost" })[0]).toHaveAttribute("href", "/signals?view=usage");
  const versions = screen.getByRole("region", { name: "Decisions by version" });
  expect(within(versions).getByText(/p2aaaaaa/)).toBeInTheDocument();
  expect(within(versions).getByText(/p1aaaaaa/)).toBeInTheDocument();
  expect(screen.queryByText(/needs the decision OD-07/)).not.toBeInTheDocument(); // decided: the answer has its own section
  expect(screen.getByText(/Where the price went after a call is in Decision Intelligence/)).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Earlier periods" })).getByText("4 / 10")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Today's session" }));
  expect(await screen.findByText("No real analysis run in this period.")).toBeInTheDocument();
  // before the first analysis of a session the earlier days still show their agents
  expect(within(screen.getByRole("region", { name: "Earlier periods" })).getByText("7 / 9")).toBeInTheDocument();
});

const context = {
  schema: "techi-market-context-view/1", as_of: "2026-12-29T14:00:00+00:00", sent_to_agents: true,
  sessions: { status: "ok", market: "open", active: { london: { minutes_since_open: 360, minutes_to_close: 150 } }, next: { session: "new_york", opens_in_minutes: 30 } },
  events: { status: "ok", collected_at: "2026-12-26", upcoming: [{ kind: "CPI", name: "x", at: "2027-01-13T13:30:00+00:00", in_minutes: 21570 }], recent: [] },
  latest_analysis: {
    run_id: "r", started_at: "2026-12-29T13:55:00+00:00", with_context: true,
    trend: { M15: { status: "ok", state: "trend_up" }, H1: { status: "stale", reason: "old" }, H4: { status: "ok", state: "transition" } },
    dollar: { status: "ok", change_24_bars_pct: 0.31 }, silver: { status: "unavailable", reason: "no bars" },
  },
  comex: { available: false, dataset: "GLBX.MDP3", real_data: "none", confirmed_uses: [], open_uses: ["hosted_ai"] },
};

it("shows sessions, releases and what the latest analysis was given, a stale item without its value", async () => {
  mockApi(scenarios.loaded, { "market-context": context });
  renderApp("/trading/intraday?tab=performance");
  fireEvent.click(await screen.findByText(/Market context: sessions, scheduled releases/));
  expect(await screen.findByText("London (2 h 30 min)")).toBeInTheDocument();
  expect(screen.getByText("New York · 30 min")).toBeInTheDocument();
  expect(screen.getByText("US consumer prices")).toBeInTheDocument();
  expect(screen.getByText(/Rising/)).toBeInTheDocument();
  expect(screen.getByText("Too old, left out")).toBeInTheDocument();
  expect(screen.getByText("Not known")).toBeInTheDocument();
  expect(screen.getByText(/licence is not confirmed/)).toBeInTheDocument();
  expect(screen.queryByText("The agents do not get this context yet")).not.toBeInTheDocument();
});

it("says so when the agents do not get the context", async () => {
  mockApi(scenarios.loaded, { "market-context": { ...context, sent_to_agents: false, latest_analysis: null } });
  renderApp("/trading/intraday?tab=performance");
  fireEvent.click(await screen.findByText(/Market context: sessions, scheduled releases/));
  expect(await screen.findByText("The agents do not get this context yet")).toBeInTheDocument();
  expect(screen.getByText("The latest analysis was made without this context.")).toBeInTheDocument();
});
