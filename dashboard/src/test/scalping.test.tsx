// Scalping Experimental PAPER panel (AQ #34). Synthetic data only; the API is mocked as in fusion2.test.tsx.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ScalpPosition, ScalpingView } from "../api/scalping";
import { checkField, followsSessions } from "../components/scalping";
import { protocolNumber } from "../lib/scalpProtocols";
import { json, mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const VALUES = {
  risk_per_position: 0.0025, max_positions: 5, max_aggregate_risk: 0.0125, daily_drawdown_limit: 0.03, max_holding_seconds: 900, min_reward_risk: 1,
  entry_cooldown_seconds: 30, max_entries_per_minute: 2, strategy_loss_cooldown_seconds: 300, entry_spacing_atr: 0.5, max_quote_age_seconds: 5,
  max_spread: 0.4, intent_validity_seconds: 10, commission_per_lot: 7, slippage_per_side: 0.1, session_start_hour: 7, session_end_hour: 20,
};
const BOUNDS = {
  risk_per_position: { min: 0, max: 0.0025, default: 0.0025 }, max_positions: { min: 1, max: 5, default: 5 }, max_aggregate_risk: { min: 0, max: 0.0125, default: 0.0125 },
  daily_drawdown_limit: { min: 0, max: 0.03, default: 0.03 }, max_holding_seconds: { min: 30, max: 900, default: 900 }, min_reward_risk: { min: 1, max: 5, default: 1 },
  entry_cooldown_seconds: { min: 10, max: 3600, default: 30 }, max_entries_per_minute: { min: 1, max: 3, default: 2 },
  strategy_loss_cooldown_seconds: { min: 60, max: 3600, default: 300 }, entry_spacing_atr: { min: 0.25, max: 5, default: 0.5 },
  max_quote_age_seconds: { min: 1, max: 5, default: 5 }, max_spread: { min: 0, max: 0.4, default: 0.4 }, intent_validity_seconds: { min: 4, max: 15, default: 10 },
  commission_per_lot: { min: 7, max: 50, default: 7 }, slippage_per_side: { min: 0.1, max: 2, default: 0.1 }, session_start_hour: { min: 1, max: 19, default: 7 },
  session_end_hour: { min: 2, max: 20, default: 20 },
};
const PROTOCOL_SHA = "a".repeat(64);
const CONFIG_SHA = "b".repeat(64);
const GATES = [
  { key: "server", label: "Allowed by the server configuration", ok: true, note: "" },
  { key: "kill_switch", label: "Global kill switch released", ok: true, note: "" },
  { key: "quote_coverage", label: "Measured quote coverage", ok: false, note: "needs 20 market hours of S0 records in 7 days within the limits; open: market_hours" },
  { key: "ledger", label: "Virtual ledger consistent", ok: false, note: "synthetic ledger problem" },
];
const open = (i: number, extra: Partial<ScalpPosition> = {}): ScalpPosition => ({
  id: `p${i}`, experiment_id: "exp-1", strategy: "breakout", side: i % 2 ? "SELL" : "BUY", status: "open", slot: i, volume: 0.1 + i / 100, risk_money: 25 + i, reward_risk: 1.2,
  reserved_at: "2026-12-21T09:00:00+00:00", opened_at: "2026-12-21T09:00:01+00:00", expires_at: "2026-12-21T09:15:01+00:00", closed_at: null, entry_price: 2000 + i,
  stop_loss: 1995 + i, take_profit: 2008 + i, exit_price: null, close_reason: null, entry_quote_age: 1, max_gap_seconds: 2, observations: 20, held_seconds: 40 + i, net: i - 2.5,
  evidence: null, notes: [], modelled_costs: null, ...extra,
});
const closed = (id: string, evidence: "reliable" | "inconclusive" | "administrative", reason: string): ScalpPosition => ({
  ...open(0), id, status: "closed", closed_at: "2026-12-21T09:10:00+00:00", exit_price: 2003, close_reason: reason, net: 12.34, evidence, held_seconds: 120, notes: evidence === "inconclusive" ? ["unobserved_gap"] : [],
});

const off = (extra: Partial<ScalpingView> = {}): ScalpingView => ({
  data_origin: "paper", notice: "synthetic", server_allowed: true, status: "off", status_reason: null, status_at: null, closing_all: false, problem: null, blockers: ["not_activated"],
  last_tick_at: null, eligible: false, gates: GATES,
  quote: { bid: 2000.1, ask: 2000.3, spread: 0.2, age_seconds: 1.2, freshness: "fresh", usable: true, max_age_seconds: 5 },
  account: { initial_balance: 10000, balance: 10000, equity: 10000, unproven_gain: 0, margin_used: 0 },
  risk: { positions: 0, max_positions: 5, open_risk: 0, reserved_risk: 0, aggregate_limit: 125, day: "2026-12-21", day_baseline: 10000, day_loss: 0, day_limit: 300, day_remaining: 300, breaker_at: null },
  today: { opened: 0, closed: 0, net: 0 }, active: [], recent: [], results: [], refusals_24h: {}, last_duplicate_at: null, decisions: [],
  config: { values: VALUES, sha256: CONFIG_SHA, bounds: BOUNDS, version: 3, stored: true }, experiment: null,
  protocol: { key: "SQ-XAU-SCALP-PAPER-01", sha256: PROTOCOL_SHA, body: {} }, reauth_expires_at: null, ...extra,
});
const experiment = { id: "exp-1", activated_at: "2026-12-21T08:00:00+00:00", config: VALUES, config_sha256: CONFIG_SHA, protocol_sha256: PROTOCOL_SHA, trading_days: 2 };
const running = (extra: Partial<ScalpingView> = {}): ScalpingView => off({
  status: "running", status_reason: "activated by the operator", status_at: "2026-12-21T08:00:00+00:00", blockers: [], eligible: true,
  gates: GATES.map((g) => ({ ...g, ok: true, note: "" })), experiment,
  active: [0, 1, 2, 3, 4].map((i) => open(i, i === 4 ? { status: "reserved", entry_price: null, stop_loss: null, take_profit: null, opened_at: null, held_seconds: null, net: null } : {})),
  risk: { positions: 5, max_positions: 5, open_risk: 112.5, reserved_risk: 29, aggregate_limit: 125, day: "2026-12-21", day_baseline: 10000, day_loss: 40.5, day_limit: 300, day_remaining: 259.5, breaker_at: null },
  today: { opened: 7, closed: 2, net: -5 }, ...extra,
});

async function openScalping(view: ScalpingView, more: Record<string, unknown> = {}) {
  const mocked = mockApi(scenarios.loaded, { scalping: view, ...more });
  renderApp("/trading");
  fireEvent.click(await screen.findByRole("tab", { name: "Scalping Experimental PAPER" }));
  await screen.findByRole("region", { name: "Scalping Experimental PAPER" }); // the engine's own frame has been read
  const panel = document.getElementById("workspace-scalping")!; // the workspace: the frame, the chart and its tabs
  const tab = async (name: RegExp | string) => { fireEvent.click(within(panel).getByRole("tab", { name })); await waitFor(() => expect(within(panel).getByRole("tab", { name })).toHaveAttribute("aria-selected", "true")); };
  return { ...mocked, panel, tab };
}
const writes = (calls: Array<{ method: string; url: string }>) => calls.filter((c) => c.method !== "GET" && c.url.includes("/scalping"));

it("shows the off state with the open gates and a disabled activation", async () => {
  const { panel, tab } = await openScalping(off());
  expect(await within(panel).findByText(/^Off$/)).toBeInTheDocument();
  expect(within(panel).getByText("Inactive")).toBeInTheDocument(); // the source of an engine that does not run
  expect(within(panel).getByRole("button", { name: "Activate" })).toBeDisabled();
  expect(within(panel).getByText("2 of 4 met")).toBeInTheDocument();
  expect(within(panel).getByRole("button", { name: "Stop new entries" })).toBeDisabled();
  expect(within(panel).getByRole("button", { name: "Emergency stop" })).toBeDisabled();
  await tab("Protocol and qualification");
  expect(within(panel).getByText(/Quotes are read about every 2 seconds, and nothing is sent to a broker/)).toBeInTheDocument();
  expect(within(panel).getByText("Measured quote coverage")).toBeInTheDocument();
  expect(within(panel).getByText("Virtual ledger consistent")).toBeInTheDocument();
  expect(within(panel).getAllByText("open")).toHaveLength(2);
  expect(within(panel).getByText("No active protocol")).toBeInTheDocument();
});

it("shows a running engine with five positions, the risk numbers and the results kept apart", async () => {
  const recent = [closed("c1", "reliable", "take_profit"), closed("c2", "inconclusive", "stop_loss"), closed("c3", "administrative", "emergency_stop")];
  const results = [
    { experiment_id: "exp-1", evidence: "reliable" as const, reason: "take_profit", n: 3, net: 30, commission: 2 },
    { experiment_id: "exp-1", evidence: "inconclusive" as const, reason: "stop_loss", n: 2, net: -8, commission: 1 },
    { experiment_id: "exp-1", evidence: "administrative" as const, reason: "emergency_stop", n: 1, net: -2, commission: 1 },
    { experiment_id: "old", evidence: "reliable" as const, reason: "take_profit", n: 99, net: 999, commission: 1 },
  ];
  const { panel, tab } = await openScalping(running({ recent, results, refusals_24h: { entry_cooldown: 12, max_positions: 3 }, last_duplicate_at: null }));
  expect(await within(panel).findByText(/^Running since 2026-12-21 · 2 trading days$/)).toBeInTheDocument();
  const table = () => within(panel).getAllByRole("region", { name: "Scrollable table" }).at(-1)!;
  expect(within(table()).getAllByRole("row")).toHaveLength(1 + 5);
  expect(within(table()).getByText("reserved")).toBeInTheDocument();
  expect(within(table()).getByText("0 min 40 s")).toBeInTheDocument();
  expect(panel).toHaveTextContent("141.50 USD / 125.00 USD"); // open and reserved risk against its limit
  expect(panel).toHaveTextContent("40.50 USD / 300.00 USD");
  await tab(/^Protocol/);
  const account = within(panel).getByText("Virtual account and risk").closest("section") as HTMLElement;
  expect(account).toHaveTextContent("112.50 / 125.00");
  expect(account).toHaveTextContent("259.50");
  expect(within(account).getByText("Opened today (a counter, not a quota)")).toBeInTheDocument();
  await tab(/^Refusals/);
  expect(within(panel).getAllByText("Cooldown after the last entry").length).toBeGreaterThan(0);
  expect(within(panel).getByText(/None recorded/)).toBeInTheDocument();
  await tab("Performance");
  expect(within(panel).getByRole("region", { name: "Reliable results" })).toHaveTextContent("3 closed");
  expect(within(panel).getByRole("region", { name: "Inconclusive results" })).toHaveTextContent("2 closed");
  expect(within(panel).getByRole("region", { name: "Administrative results" })).toHaveTextContent("1 closed");
  expect(panel).not.toHaveTextContent("999"); // another experiment is not mixed in
  expect(within(panel).queryByText(/total/i)).toBeNull();
  expect(within(panel).getByRole("button", { name: "Activate" })).toBeDisabled();
});

it("renders an unknown value as unavailable, never as zero", async () => {
  const unknown = off({
    quote: { bid: null, ask: null, spread: null, age_seconds: null, freshness: "unavailable", usable: false, max_age_seconds: 5 },
    account: { initial_balance: 10000, balance: null, equity: null, unproven_gain: null, margin_used: null },
    risk: { positions: 0, max_positions: 5, open_risk: null, reserved_risk: null, aggregate_limit: null, day: "2026-12-21", day_baseline: null, day_loss: null, day_limit: null, day_remaining: null, breaker_at: null },
  });
  const { panel, tab } = await openScalping(unknown);
  const quote = within(panel).getByText("Latest quote of the engine").closest("section") as HTMLElement;
  for (const label of ["Bid", "Ask", "Spread", "Quote age"]) expect(within(quote).getByText(label).parentElement).toHaveTextContent("—");
  const head = within(panel).getByRole("region", { name: "Scalping Experimental PAPER" });
  for (const label of ["Balance", "Equity", "Reliable P&L today", "Open + reserved risk", "Open positions", "Daily drawdown"]) expect(within(head).getByText(label).parentElement).toHaveTextContent("—");
  await tab(/^Protocol/);
  const account = within(panel).getByText("Virtual account and risk").closest("section") as HTMLElement;
  for (const label of ["Balance", "Equity", "Margin used"]) expect(within(account).getByText(label).parentElement).toHaveTextContent("—");
  for (const label of ["Remaining capacity today", "Loss today"]) expect(within(account).getByText(label).closest("div")).toHaveTextContent("—");
  expect(within(account).getByText("Daily breaker").closest("div")).toHaveTextContent("—");
  expect(account.textContent).not.toMatch(/(?<![\d,])0\.00/);
});

it("sends the emergency stop only to its own route, with a reason and no password", async () => {
  const { calls, panel } = await openScalping(running(), { "scalping/emergency-stop": json({ status: "stopped" }) });
  fireEvent.click(await within(panel).findByRole("button", { name: "Emergency stop" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Intraday PAPER is not affected");
  expect(within(dialog).queryByLabelText(/Password/)).toBeNull();
  const confirm = within(dialog).getByRole("button", { name: "Close all and stop" });
  expect(confirm).toBeDisabled(); // a reason is required
  fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: "synthetic drill" } });
  fireEvent.click(confirm);
  await waitFor(() => expect(writes(calls)).toHaveLength(1));
  expect(writes(calls)[0]).toMatchObject({ method: "POST", url: "/api/v1/scalping/emergency-stop", body: { reason: "synthetic drill" } });
});

it("sends a plain stop to /scalping/stop only", async () => {
  const { calls, panel } = await openScalping(running(), { "scalping/stop": json({ status: "stopped" }) });
  fireEvent.click(await within(panel).findByRole("button", { name: "Stop new entries" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: "end of the test" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Stop new entries" }));
  await waitFor(() => expect(writes(calls)).toHaveLength(1));
  expect(writes(calls)[0]).toMatchObject({ url: "/api/v1/scalping/stop", body: { reason: "end of the test" } });
});

it("activates with the exact body: both hashes, the reference, two confirmations, a fresh password and code", async () => {
  const ready = off({ eligible: true, gates: GATES.map((g) => ({ ...g, ok: true, note: "" })), blockers: ["not_activated"] });
  const { calls, panel } = await openScalping(ready, { "scalping/activate": json({ status: "running", experiment_id: "exp-9" }, 201) });
  const button = await within(panel).findByRole("button", { name: "Activate" });
  expect(button).toBeEnabled();
  fireEvent.click(button);
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent(PROTOCOL_SHA);
  expect(dialog).toHaveTextContent(CONFIG_SHA);
  expect(dialog).toHaveTextContent("0.25%");
  expect(dialog).toHaveTextContent("1.25%");
  expect(dialog).toHaveTextContent("3.00%");
  const submit = within(dialog).getByRole("button", { name: "Activate" });
  fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: "synthetic" } });
  fireEvent.change(within(dialog).getByLabelText(/Authenticator code/), { target: { value: "123456" } });
  fireEvent.change(within(dialog).getByLabelText(/Data-use reference/), { target: { value: "  OD-2026-12-19 new quotes  " } });
  expect(submit).toBeDisabled(); // both confirmations are still missing
  fireEvent.click(within(dialog).getByLabelText(/only new XAUUSD quotes/));
  expect(submit).toBeDisabled();
  fireEvent.click(within(dialog).getByLabelText(/every position is virtual/));
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  await waitFor(() => expect(writes(calls)).toHaveLength(1));
  expect(writes(calls)[0]).toMatchObject({
    method: "POST", url: "/api/v1/scalping/activate",
    body: { password: "synthetic", code: "123456", protocol_sha256: PROTOCOL_SHA, config_sha256: CONFIG_SHA, data_use_reference: "OD-2026-12-19 new quotes", data_use_confirmed: true, virtual_only_confirmed: true },
  });
});

it("shows the server's text when it refuses an activation", async () => {
  const ready = off({ eligible: true, gates: GATES.map((g) => ({ ...g, ok: true, note: "" })) });
  const { panel } = await openScalping(ready, { "scalping/activate": json({ error: "gates_open", message: "Measured quote coverage: synthetic refusal" }, 409) });
  fireEvent.click(await within(panel).findByRole("button", { name: "Activate" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: "synthetic" } });
  fireEvent.change(within(dialog).getByLabelText(/Authenticator code/), { target: { value: "123456" } });
  fireEvent.change(within(dialog).getByLabelText(/Data-use reference/), { target: { value: "reference 12345" } });
  fireEvent.click(within(dialog).getByLabelText(/only new XAUUSD quotes/));
  fireEvent.click(within(dialog).getByLabelText(/every position is virtual/));
  fireEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Measured quote coverage: synthetic refusal");
});

it("refuses out-of-bounds configuration input and sends an accepted change with its base version", async () => {
  const { calls } = mockApi(scenarios.loaded, { scalping: off(), "scalping/config": json({ version: 4, sha256: "c".repeat(64) }) });
  renderApp("/settings/scalping"); // V3.1: Settings › Trading
  const panel = document.body;
  const risk = await within(panel).findByLabelText(/Risk per position/);
  expect(risk).toHaveValue(0.25); // a fraction is shown as a percentage
  const save = within(panel).getByRole("button", { name: "Save configuration" });
  expect(save).toBeDisabled(); // nothing changed
  fireEvent.change(risk, { target: { value: "0.5" } }); // above the 0.25 % limit
  expect(risk).toHaveAttribute("aria-invalid", "true");
  expect(within(panel).getByText("Allowed: more than 0 and at most 0.25.")).toBeInTheDocument();
  expect(save).toBeDisabled();
  fireEvent.change(within(panel).getByLabelText(/Maximum open positions/), { target: { value: "2.5" } });
  expect(within(panel).getByText("A whole number is required.")).toBeInTheDocument();
  fireEvent.change(within(panel).getByLabelText(/Maximum holding time/), { target: { value: "901" } });
  fireEvent.change(risk, { target: { value: "0.2" } });
  fireEvent.change(within(panel).getByLabelText(/Maximum open positions/), { target: { value: "2" } });
  expect(save).toBeDisabled(); // the holding time is still too long
  fireEvent.change(within(panel).getByLabelText(/Maximum holding time/), { target: { value: "600" } });
  expect(save).toBeEnabled();
  expect(writes(calls)).toHaveLength(0);
  fireEvent.click(save);
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: "synthetic" } });
  fireEvent.change(within(dialog).getByLabelText(/Authenticator code/), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(writes(calls)).toHaveLength(1));
  expect(writes(calls)[0]).toMatchObject({
    method: "PUT", url: "/api/v1/scalping/config",
    body: { values: { ...VALUES, risk_per_position: 0.002, max_positions: 2, max_holding_seconds: 600 }, base_version: 3, password: "synthetic", code: "123456" },
  });
});

it("prepares the next configuration while an experiment runs, apart from the one the experiment keeps", async () => {
  const view = running();
  const next = { ...VALUES, max_positions: 3 };
  const history = [
    { version: 4, status: "active", sha256: "d".repeat(64), note: null, created_at: "2026-12-21T22:00:00+00:00", created_by: "op",
      changes: [{ field: "max_positions", old: 5, new: 3 }], experiments: [] },
    { version: 3, status: "superseded", sha256: CONFIG_SHA, note: null, created_at: "2026-12-20T08:00:00+00:00", created_by: "op",
      changes: [], experiments: ["exp-1"] },
  ];
  const { calls } = mockApi(scenarios.loaded, {
    scalping: { ...view, config: { ...view.config, values: next, version: 4, active: { experiment: "exp-1", values: VALUES, sha256: CONFIG_SHA }, history } },
    "scalping/config": json({ version: 5, sha256: "e".repeat(64) }),
  });
  renderApp("/settings/scalping");
  expect(await screen.findByText("Experiment exp-1 runs with its own configuration")).toBeInTheDocument();
  expect(screen.getByText(/keep sha256 bbbbbbbbbbbb/)).toBeInTheDocument();
  const positions = screen.getByLabelText(/Maximum open positions/);
  expect(positions).toBeEnabled();
  expect(positions).toHaveValue(3);
  expect(screen.getByText("running experiment: 5")).toBeInTheDocument(); // the value the experiment keeps
  fireEvent.click(screen.getByText(/History of the configuration \(2 versions\)/));
  expect(await screen.findByText("next activation")).toBeInTheDocument();
  fireEvent.change(positions, { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("Save the configuration of the next activation?")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: "synthetic" } });
  fireEvent.change(within(dialog).getByLabelText(/Authenticator code/), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(writes(calls)).toHaveLength(1));
  expect(writes(calls)[0]).toMatchObject({ url: "/api/v1/scalping/config", body: { values: { ...next, max_positions: 4 }, base_version: 4 } });
});

it("checks every bound without sending anything", () => {
  const percent = BOUNDS.risk_per_position;
  expect(checkField("risk_per_position", "0.25", percent)).toEqual({ raw: 0.0025 });
  expect(checkField("risk_per_position", "0", percent)).toHaveProperty("problem"); // greater than 0
  expect(checkField("risk_per_position", "0.26", percent)).toHaveProperty("problem");
  expect(checkField("max_spread", "0.41", BOUNDS.max_spread)).toHaveProperty("problem");
  expect(checkField("commission_per_lot", "6.99", BOUNDS.commission_per_lot)).toHaveProperty("problem");
  expect(checkField("commission_per_lot", "", BOUNDS.commission_per_lot)).toHaveProperty("problem");
  expect(checkField("session_end_hour", "21", BOUNDS.session_end_hour)).toHaveProperty("problem");
  expect(checkField("max_entries_per_minute", "3", BOUNDS.max_entries_per_minute)).toEqual({ raw: 3 });
});

it("keeps Intraday PAPER separate: its card is in its own section and the scalping panel is not mixed into it", async () => {
  mockApi(scenarios.loaded, { scalping: off() });
  renderApp("/trading");
  const intraday = await screen.findByRole("tab", { name: "Intraday PAPER" });
  expect(intraday).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("tab", { name: "Scalping Experimental PAPER" })).toHaveAttribute("aria-selected", "false");
  expect(await screen.findByRole("region", { name: "Intraday PAPER" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Scalping Experimental PAPER" })).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
  expect(await screen.findByRole("region", { name: "Scalping Experimental PAPER" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Intraday PAPER" })).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "Intraday PAPER" }));
  expect(await screen.findByRole("region", { name: "Intraday PAPER" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Scalping Experimental PAPER" })).toBeNull();
});

it("knows protocols 5 and 6 and names the broker's session for every protocol that follows it", () => {
  const P4 = "06ca8dd90e0aae144b87522919bca59eb36b12caef5250d8f8bdd789071eef98", P5 = "bbf4d9d136130e1a79bcbd63ca6ba8ec44227d98d0cc3dc6291a46f79aaaec6f";
  const of = (running: string | null, offered: string) => followsSessions({ experiment: running ? { protocol_sha256: running } : null, protocol: { key: "k", sha256: offered, body: {} } } as never);
  const P6 = "f5f5d38e2dc565f91898b35991be62dd83b4df3199221f4da273174a63112c73";
  const P7 = "d645bca1888badd9c47d098e46016d564f51efe442f621e9991ff697fbfe3871";
  expect([P5, P6, P7].map(protocolNumber)).toEqual([5, 6, 7]);
  expect(of(P5, P6)).toBe(true); // version 5 runs on while version 6 is offered
  expect(of(P4, P5)).toBe(true); // version 4 still runs while version 5 is offered
  expect(of(null, P5)).toBe(true);
  expect(of("aebd7f1079d1695481202965b34ca3b22a5a3066a21305eb76a82ef8e2255ac9", P5)).toBe(false);
});
