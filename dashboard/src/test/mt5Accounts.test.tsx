import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const PASS = "synthetic-demo-pass";
type Account = { id: string; version: number };
const listed = () => scenarios.loaded["config/mt5-accounts"] as { accounts: Account[] } & Record<string, unknown>;

async function reauthWith(code = "123456") {
  const dialog = await screen.findByRole("dialog");
  await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
  await userEvent.type(within(dialog).getByLabelText("Authenticator code"), code);
  return dialog;
}

describe("Settings → MT5 accounts", () => {
  it("shows the stored account with a masked login and warns when switching is unavailable", async () => {
    mockApi(scenarios.loaded);
    renderApp("/settings/mt5-accounts");
    const card = await screen.findByRole("region", { name: "MT5 account Demo main" });
    expect(within(card).getByText("*****678")).toBeInTheDocument();
    expect(within(card).queryByText("12345678")).not.toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Connect to primary" })).toBeDisabled(); // no gateway admin route
    expect(screen.getByText("Account switching is not available on this server")).toBeInTheDocument();
  });

  it("shows the declared account type and sends the new one with the re-authentication", async () => {
    const base = listed();
    const account = { ...base.accounts[0]!, account_type: "standard" } as Account & Record<string, unknown>;
    const { calls } = mockApi(scenarios.loaded, {
      "config/mt5-accounts": { ...base, accounts: [account] },
      [`config/mt5-accounts/${account.id}`]: { ...account, account_type: "raw_spread", version: account.version + 1 },
    });
    renderApp("/settings/mt5-accounts");
    const card = await screen.findByRole("region", { name: "MT5 account Demo main" });
    expect(within(card).getByText("Standard", { selector: "dd" })).toBeInTheDocument();
    const select = within(card).getByLabelText("Account type");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not declared", "Standard", "Raw Spread"]);
    const save = within(card).getByRole("button", { name: "Save account type" });
    expect(save).toBeDisabled(); // nothing changed
    await userEvent.selectOptions(select, "raw_spread");
    await userEvent.click(save);
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Save account type" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === `/api/v1/config/mt5-accounts/${account.id}`)).toBe(true));
    const put = calls.find((c) => c.method === "PUT" && c.url === `/api/v1/config/mt5-accounts/${account.id}`)!;
    expect(put.body).toMatchObject({ account_type: "raw_spread", version: account.version, code: "123456" });
  });

  it("shows CONNECTED only for the active account", async () => {
    const base = listed();
    const account = base.accounts[0]!;
    mockApi(scenarios.loaded, {
      "config/mt5-accounts": { ...base, accounts: [
        { ...account, id: "a1", label: "Old one", status: "connected", account_kind: "demo", is_active: false },
        { ...account, id: "a2", label: "Current", status: "connected", account_kind: "demo", is_active: true },
      ] },
    });
    renderApp("/settings/mt5-accounts");
    const old = await screen.findByRole("region", { name: "MT5 account Old one" });
    expect(within(old).getByText("INACTIVE · LAST LOGIN OK")).toBeInTheDocument();
    expect(within(old).queryByText("CONNECTED")).not.toBeInTheDocument();
    const current = screen.getByRole("region", { name: "MT5 account Current" });
    expect(within(current).getByText("CONNECTED")).toBeInTheDocument();
    expect(within(current).getByText("ACTIVE")).toBeInTheDocument();
  });

  it("stores an account with password + code and clears the password field", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/settings/mt5-accounts");
    const form = await screen.findByRole("form", { name: "Add MT5 account" });
    await userEvent.type(within(form).getByLabelText("Login (account number)"), "87654321");
    const password = within(form).getByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");
    await userEvent.type(password, PASS);
    await userEvent.click(within(form).getByRole("button", { name: "Store account" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Store account" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/config/mt5-accounts")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/config/mt5-accounts")!;
    expect(post.body).toMatchObject({ label: "Demo main", server: "MetaQuotes-Demo", login: "87654321", account_password: PASS, code: "123456" });
    await waitFor(() => expect(within(form).getByLabelText("Password")).toHaveValue(""));
    expect(JSON.stringify(window.localStorage)).not.toContain(PASS);
  });

  it("activates with a confirmation and shows a refusal for a non-DEMO account", async () => {
    const account = listed().accounts[0]!;
    const { calls } = mockApi(scenarios.loaded, {
      "config/mt5-accounts": { ...listed(), gateway_admin: true },
      [`config/mt5-accounts/${account.id}/connect`]: json({ ...account, error: "login_rejected",
        message: "REAL account refused: DEMO only; the previous DEMO account was restored" }, 409),
    });
    renderApp("/settings/mt5-accounts");
    const card = await screen.findByRole("region", { name: "MT5 account Demo main" });
    await userEvent.click(within(card).getByRole("button", { name: "Connect to primary" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Connect" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("DEMO only");
    expect(calls.some((c) => c.url.endsWith("/connect"))).toBe(true);
  });
});

describe("terminal management state", () => {
  it("says when the terminal is connected but not managed", async () => {
    const broker = scenarios.loaded.broker as Record<string, unknown>;
    mockApi(scenarios.loaded, {
      broker: { ...broker, managed_account: { state: "not_managed", terminal_label: "Demo main", active_label: null } },
    });
    renderApp("/settings/mt5-accounts");
    expect(await screen.findByText("No account is active: the terminal is not managed")).toBeInTheDocument();
    expect(screen.getByText(/MT5 connected · not managed/)).toBeInTheDocument();
  });

  it("says nothing extra when the terminal is on the active account", async () => {
    const broker = scenarios.loaded.broker as Record<string, unknown>;
    mockApi(scenarios.loaded, {
      broker: { ...broker, managed_account: { state: "managed", terminal_label: "Demo main", active_label: "Demo main" } },
    });
    renderApp("/settings/mt5-accounts");
    expect(await screen.findByText("The terminal is on the active account")).toBeInTheDocument();
    expect(screen.queryByText(/not managed/)).not.toBeInTheDocument();
  });
});

describe("account switch safety (v03.4.8)", () => {
  const transition = (state: string, extra: Record<string, unknown> = {}) => ({
    state, since: "2026-11-25T15:00:00+00:00", detail: null, operation: null, account_label: null,
    started_at: null, last: null, ...extra,
  });

  it("shows a degraded account state and that market data is held", async () => {
    mockApi(scenarios.loaded, {
      "config/mt5-accounts": { ...listed(), gateway_admin: true, transition: transition("degraded", {
        detail: "the login to IC demo failed and the previous DEMO account could not be restored" }) },
    });
    renderApp("/settings/mt5-accounts");
    expect(await screen.findByText("MT5 account state degraded: market data is held")).toBeInTheDocument();
    expect(screen.getByText(/the previous DEMO account could not be restored/)).toBeInTheDocument();
  });

  it("disables Activate while a switch runs and for a server off the allowlist", async () => {
    const base = listed();
    const account = base.accounts[0]!;
    mockApi(scenarios.loaded, {
      "config/mt5-accounts": { ...base, gateway_admin: true, demo_servers: ["ICMarketsSC-Demo", "MetaQuotes-Demo"],
        transition: transition("activating", { operation: "activation", account_label: "IC demo" }),
        accounts: [
          { ...account, id: "a1", label: "Demo two", server_allowed: true, is_active: false },
          { ...account, id: "a2", label: "ICMarkets real", server: "ICMarketsSC-MT5-3", server_allowed: false, is_active: false },
        ] },
    });
    renderApp("/settings/mt5-accounts");
    expect(await screen.findByText("Account switch in progress: IC demo")).toBeInTheDocument();
    expect(screen.getByText("Allowed DEMO servers: ICMarketsSC-Demo, MetaQuotes-Demo")).toBeInTheDocument();
    const demo = screen.getByRole("region", { name: "MT5 account Demo two" });
    expect(within(demo).getByRole("button", { name: "Connect to primary" })).toBeDisabled(); // one switch at a time
    const real = screen.getByRole("region", { name: "MT5 account ICMarkets real" });
    expect(within(real).getByText("SERVER NOT ALLOWED")).toBeInTheDocument();
    expect(within(real).getByRole("button", { name: "Connect to primary" })).toBeDisabled();
    expect(within(real).getByRole("button", { name: "Delete" })).toBeEnabled(); // the removal path
  });
});
