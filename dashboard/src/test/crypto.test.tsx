// Phase 3.4: the Binance view of the Trading terminal (public market data, read-only).
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { tickDigits } from "../components/crypto";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;

async function openBinance() {
  await userEvent.click(await screen.findByRole("tab", { name: "Binance · crypto" }));
}

describe("Trading terminal · Binance", () => {
  it("keeps MT5 as the default and remembers the operator's choice", async () => {
    mockApi(scenarios.loaded);
    renderApp("/trading");
    expect(await screen.findByRole("tab", { name: "MT5 · DEMO" })).toHaveAttribute("aria-selected", "true");
    await openBinance();
    expect(window.localStorage.getItem("techi.trading.venue")).toBe("binance");
    expect(await screen.findByText("Crypto instruments")).toBeInTheDocument();
  });

  it("shows public Binance prices, candles, exchange rules and the feed state", async () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800); // jsdom has no layout
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/trading");
    await openBinance();
    expect((await screen.findAllByText("BTCUSDT")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("ETHUSDT").length).toBeGreaterThan(0);
    expect(screen.getAllByText("BINANCE · PUBLIC").length).toBeGreaterThan(0);
    expect(await screen.findByRole("img", { name: /BTCUSDT M15 candlestick chart, Binance public data/ })).toBeInTheDocument();
    expect(screen.getByText("BTCUSDT · exchange rules")).toBeInTheDocument();
    expect(screen.getByText("Binance feed")).toBeInTheDocument();
    expect(calls.some((c) => c.url.startsWith("/api/v1/crypto/BTCUSDT/bars"))).toBe(true);
    expect(calls.every((c) => c.method === "GET" || !c.url.includes("crypto"))).toBe(true);
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    }
  });

  it("shows the separate crypto PAPER ledger in USDT, long only", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/trading");
    await openBinance();
    expect(await screen.findByText("Crypto paper trading")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "AI-first" }));
    expect((await screen.findAllByText("10,000.00 USDT")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("BUY").length).toBeGreaterThan(0);
    expect(calls.some((c) => c.url === "/api/v1/paper/signals?engine=binance_spot")).toBe(true);
  });

  it("runs the crypto engine separately and stops it without touching MT5", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/trading");
    await openBinance();
    expect(await screen.findByText("Crypto engine")).toBeInTheDocument();
    expect(screen.getByText("RUNNING")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Stop crypto" }));
    await userEvent.click(screen.getByLabelText(/end the open crypto PAPER positions/));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop crypto" }));
    const put = calls.find((c) => c.method === "PUT" && c.url === "/api/v1/config/crypto-halt");
    expect(put?.body).toMatchObject({ halted: true, mode: "flatten" });
    expect(calls.some((c) => c.method !== "GET" && c.url.includes("kill"))).toBe(false);
  });

  it("compares the three crypto ledgers and shows the daily trend decision", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/trading");
    await openBinance();
    expect(await screen.findByText("Strategy comparison")).toBeInTheDocument();
    expect(screen.getAllByText("Trend rule").length).toBeGreaterThan(1);  // table row + ledger tab
    expect(screen.getAllByText("Rule + AI veto").length).toBeGreaterThan(1);
    expect(screen.getAllByText("TREND: FLAT").length).toBe(2);
    expect(screen.getAllByText(/of 12 rules long/).length).toBe(2);
    expect(calls.some((c) => c.url === "/api/v1/paper/signals?engine=binance_rule")).toBe(true);
  });

  it("says the feed is off instead of drawing anything", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading");
    await openBinance();
    expect(await screen.findByText("The Binance feed is off")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /candlestick chart, Binance/ })).toBeNull();
    expect(await screen.findByText(/No M15 candles for BTCUSDT/)).toBeInTheDocument();
  });

  it("speaks Albanian when the operator chose it", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.empty)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data);
    renderApp("/trading");
    await openBinance();
    expect(await screen.findByText("Lidhja me Binance është e fikur")).toBeInTheDocument();
    expect(screen.getByText("Instrumentet crypto")).toBeInTheDocument();
  });

  it("shows the Binance feed and its own path on System health", async () => {
    mockApi(scenarios.loaded);
    renderApp("/health");
    expect(await screen.findByText("Binance feed")).toBeInTheDocument();
    expect(await screen.findByText("data-api.binance.vision")).toBeInTheDocument();
    expect(screen.getByText("Binance public API")).toBeInTheDocument();
    expect(screen.getByText(/running · BTCUSDT, ETHUSDT · PAPER only/)).toBeInTheDocument();
    expect(screen.getByText("Candles changed after closing")).toBeInTheDocument();
  });

  it("says on System health that the feed is off", async () => {
    mockApi(scenarios.empty);
    renderApp("/health");
    expect(await screen.findByText("The Binance feed is off")).toBeInTheDocument();
    expect(screen.getByText("feed off on the server")).toBeInTheDocument();
  });

  it("shows the Binance link next to MT5 in the header on every page", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    expect(await screen.findByText("Binance connected")).toBeInTheDocument();
    expect(screen.getAllByText(/^MT5 /).length).toBeGreaterThan(0);
  });

  it("says Binance is off in the header when the server has it off", async () => {
    mockApi(scenarios.empty);
    renderApp("/");
    expect(await screen.findByText("Binance off")).toBeInTheDocument();
  });

  it("shows the Binance link in Albanian", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data);
    renderApp("/");
    expect(await screen.findByText("Binance i lidhur")).toBeInTheDocument(); // brand names take the masculine (glossary)
  });
});

describe("AI Providers · two schedules", () => {
  it("shows a separate crypto schedule with crypto instruments only", async () => {
    mockApi(scenarios.loaded);
    renderApp("/settings/ai-providers");
    const crypto = await screen.findByRole("region", { name: "Scheduled crypto analysis" });
    expect(within(crypto).getByLabelText("BTCUSDT")).toBeInTheDocument();
    expect(within(crypto).queryByLabelText("EURUSD")).toBeNull();
    const mt5 = screen.getByRole("region", { name: "Scheduled analysis" });
    expect(within(mt5).queryByLabelText("BTCUSDT")).toBeNull();
  });
});

describe("AI Providers · a crypto symbol left in the MT5 schedule", () => {
  it("is shown as removed and never offered or sent by the MT5 card", async () => {
    const base = (scenarios.loaded as Record<string, any>)["config/analysis-schedule"];
    mockApi(scenarios.loaded, { "config/analysis-schedule": { ...base, config: { ...base.config, instruments: [] }, dropped_instruments: ["BTCUSDT"] } });
    renderApp("/settings/ai-providers");
    const mt5 = await screen.findByRole("region", { name: "Scheduled analysis" });
    expect(within(mt5).getByText(/Removed from this schedule .*BTCUSDT/)).toBeInTheDocument();
    expect(within(mt5).queryByLabelText("BTCUSDT")).toBeNull();
  });
});

describe("Overview · the latest signal is a Binance symbol", () => {
  it("keeps the MT5 chart on an MT5 instrument instead of asking MT5 for ETHUSDT", async () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    const loaded = scenarios.loaded as Record<string, any>;
    const overview = { ...loaded.overview, latest_signal: { ...loaded.overview.latest_signal, instrument: "ETHUSDT" } };
    const { calls } = mockApi(scenarios.loaded, { overview });
    renderApp("/");
    expect((await screen.findAllByRole("img", { name: /XAUUSD M15 candlestick chart/ })).length).toBeGreaterThan(0);
    expect(calls.some((c) => c.url.startsWith("/api/v1/market/ETHUSDT/bars"))).toBe(false);
    expect(screen.queryByText(/ETHUSDT is not offered by the broker/)).toBeNull();
  });
});

describe("tickDigits", () => {
  it("derives decimals from Binance's tick size", () => {
    expect(tickDigits(0.01)).toBe(2);
    expect(tickDigits(0.00001)).toBe(5);
    expect(tickDigits(1)).toBe(0);
    expect(tickDigits(null)).toBe(2);
  });
});
