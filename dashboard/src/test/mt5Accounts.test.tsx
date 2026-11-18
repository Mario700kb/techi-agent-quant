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
    expect(within(card).getByRole("button", { name: "Activate" })).toBeDisabled(); // no gateway admin route
    expect(screen.getByText("Account switching is not available on this server")).toBeInTheDocument();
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
      [`config/mt5-accounts/${account.id}/activate`]: json({ ...account, error: "login_rejected",
        message: "REAL account refused: DEMO only; the previous DEMO account was restored" }, 409),
    });
    renderApp("/settings/mt5-accounts");
    const card = await screen.findByRole("region", { name: "MT5 account Demo main" });
    await userEvent.click(within(card).getByRole("button", { name: "Activate" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Log in and activate" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("DEMO only");
    expect(calls.some((c) => c.url.endsWith("/activate"))).toBe(true);
  });
});
