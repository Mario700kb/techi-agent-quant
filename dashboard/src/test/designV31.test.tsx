// V3.1 R1: the table tools, the full-screen charts, the separate windows and the warning before the session ends.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x)) as T;
beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("a table with tools", () => {
  const open = async () => {
    mockApi(scenarios.loaded);
    renderApp("/risk");
    return (await screen.findByText("Recent risk decisions")).closest("section")!;
  };

  it("searches and filters what is loaded, keeps the counts, and says when nothing matches", async () => {
    const card = await open();
    const rows = () => within(card).queryAllByRole("row").slice(1);
    const all = rows().length;
    expect(all).toBeGreaterThan(1);
    await userEvent.click(within(card).getByRole("button", { name: /^Rejected/ }));
    expect(rows().length).toBeLessThan(all);
    expect(within(card).getByRole("button", { name: `All · ${all}` })).toHaveAttribute("aria-pressed", "false");
    await userEvent.type(within(card).getByRole("searchbox"), "no such thing");
    expect(within(card).getByText("No row matches the search or the filter")).toBeInTheDocument();
  });

  // the two tools belong to a table of six rows or more
  const many = async () => {
    const risk = scenarios.loaded.risk as { recent_decisions: Array<{ id: string }> };
    mockApi(scenarios.loaded, { risk: { ...risk, recent_decisions: Array.from({ length: 8 }, (_, i) => ({ ...risk.recent_decisions[i % risk.recent_decisions.length]!, id: `r${i}` })) } });
    renderApp("/risk");
    return (await screen.findByText("Recent risk decisions")).closest("section")!;
  };

  it("hides a column and remembers it; the last visible one stays", async () => {
    const card = await many();
    await userEvent.click(within(card).getByRole("button", { name: /Columns/ }));
    await userEvent.click(within(card).getByRole("checkbox", { name: "Notes" }));
    expect(within(card).queryByRole("columnheader", { name: "Notes" })).toBeNull();
    expect(window.localStorage.getItem("techi.table.hidden.risk-decisions")).toBe("notes");
    for (const name of ["Time", "Instrument"]) await userEvent.click(within(card).getByRole("checkbox", { name }));
    expect(within(card).getByRole("checkbox", { name: "Decision" })).toBeDisabled();
  });

  it("the row height is one choice for every table", async () => {
    const card = await many();
    await userEvent.click(within(card).getAllByRole("button", { name: /Comfortable/ })[0]!);
    expect(window.localStorage.getItem("techi.table.density")).toBe("compact");
    expect(screen.queryByRole("button", { name: /Comfortable/ })).toBeNull();
  });
});

describe("windows and full screen", () => {
  const view = (portfolio: string) => ({ ...clone(scenarios.loaded["charts/intraday"] ?? {}) as object, portfolio, data_origin: "paper", instrument: "XAUUSD", as_of: new Date().toISOString(), notice: "n", status: "running", status_reason: null, currency: "USD",
    source: { terminal_id: portfolio === "intraday" ? "primary" : "ea-scalping", broker_server: "S", account_type: null, account_login_masked: null }, positions: [], signals: [], blockers: [],
    account: { initial_balance: 1, balance: 1, equity: 1, realized: 0, closed: 0, experiment_id: null, results: [], drawdown: { current: 0, current_share: 0, max: 0, max_share: 0 } } });

  it("an engine's own window has no navigation and no other engine, but keeps the stops and the locked state", async () => {
    mockApi(scenarios.loaded, { "charts/intraday": view("intraday") });
    renderApp("/charts/intraday?window=1");
    expect(await screen.findByRole("button", { name: "Emergency stop" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("tab", { name: "Scalping Experimental PAPER" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Crypto PAPER" })).toBeNull();
    expect(screen.getByText("Writes locked")).toBeInTheDocument();
  });

  it("Escape ends the full screen", async () => {
    mockApi(scenarios.loaded, { "charts/intraday": view("intraday") });
    renderApp("/trading/intraday");
    const button = (await screen.findAllByRole("button", { name: "Full screen" }))[0]!;
    await userEvent.click(button);
    expect(await screen.findByRole("button", { name: "Leave full screen" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Leave full screen" })).toBeNull());
  });
});

describe("the end of the session", () => {
  const session = (minutes: number) => ({ ...(scenarios.loaded["auth/session"] as object | undefined ?? {
    stage: "full", operator: { username: "operator", role: "admin", totp_enrolled: true }, csrf_token: "synthetic",
    credential_store: { available: true, reason: null }, recovery_codes_remaining: 10, enrolment_expires_at: null, reauth_expires_at: null,
  }), expires_at: new Date(Date.now() + minutes * 60_000).toISOString(), absolute_expires_at: new Date(Date.now() + 600 * 60_000).toISOString() });

  it("is announced in its last five minutes, and not before", async () => {
    mockApi(scenarios.loaded, { "auth/session": session(4) });
    const { unmount } = renderApp("/risk");
    expect(await screen.findByText(/^Your session ends in [34]:\d\d$/)).toBeInTheDocument();
    unmount();
    mockApi(scenarios.loaded, { "auth/session": session(60) });
    renderApp("/risk");
    await screen.findByText("Recent risk decisions");
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByText(/^Your session ends in/)).toBeNull();
  });

  it("a hidden page never asks for its session: the read would keep an unused session alive", async () => {
    let visibility = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility as DocumentVisibilityState);
    const { calls } = mockApi(scenarios.loaded, { "auth/session": session(5 + 0.2 / 60) }); // the check is due 0.7 s after the page opened
    renderApp("/risk");
    await screen.findByText("Recent risk decisions");
    const reads = () => calls.filter((c) => c.url.endsWith("/auth/session")).length;
    const before = reads();
    await act(async () => { await new Promise((r) => setTimeout(r, 1500)); });
    expect(reads()).toBe(before);
    visibility = "visible";
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    await waitFor(() => expect(reads()).toBe(before + 1)); // somebody came back
    vi.restoreAllMocks();
  });
});

it("an address that is no page offers the nine areas", async () => {
  mockApi(scenarios.loaded);
  renderApp("/no-such-page");
  const card = (await screen.findByRole("heading", { name: "Page not found", level: 2 })).closest("section")!;
  expect(within(card).getAllByRole("link")).toHaveLength(9);
});
