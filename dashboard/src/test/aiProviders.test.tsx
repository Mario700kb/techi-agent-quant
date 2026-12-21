import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockApi, renderApp, scenarios } from "./render";
import { runsInRange, scheduleQuotaProblems } from "../lib/scheduleQuota";

afterEach(() => vi.unstubAllGlobals());

// Synthetic, deliberately not key-shaped beyond the prefix.
const KEY = "sk-ant-" + "test-not-a-real-key-" + "00000000";

type Account = { id: string; version: number; key: { hint: string } | null };
const loadedAccount = () => (scenarios.loaded["config/ai-accounts"] as { accounts: Account[] }).accounts[0]!;

async function reauthWith(code = "123456") {
  const dialog = await screen.findByRole("dialog");
  await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
  await userEvent.type(within(dialog).getByLabelText("Authenticator code"), code);
  return dialog;
}

describe("Settings → AI Providers", () => {
  it("lists all five providers and the stored key only by its last four characters", async () => {
    mockApi(scenarios.loaded);
    renderApp("/settings/ai-providers");
    for (const label of ["Anthropic (Claude)", "OpenAI (GPT)", "Google (Gemini)", "DeepSeek", "NVIDIA"]) {
      expect((await screen.findAllByText(label)).length).toBeGreaterThan(0);
    }
    const panel = screen.getByRole("region", { name: /Anthropic \(Claude\) account Claude main/ });
    expect(within(panel).getByText("…0000")).toBeInTheDocument();
    expect(within(panel).getByText("KEY OK")).toBeInTheDocument();
    expect(within(panel).getByText("DISABLED")).toBeInTheDocument();
    expect(within(panel).getByRole("option", { name: "claude-sonnet-5-5" })).toBeInTheDocument();
    const paid = screen.getByRole("region", { name: "Real AI analysis" });
    expect(within(paid).getByText("OFF")).toBeInTheDocument();
    expect(within(paid).getByRole("button", { name: "Turn ON" })).toBeDisabled(); // the server does not allow it
  });

  it("adds an account with password + code and never keeps the key", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/settings/ai-providers");
    const form = await screen.findByRole("form", { name: "Add Anthropic (Claude) account" });
    const keyField = within(form).getByLabelText("API key");
    expect(keyField).toHaveAttribute("type", "password");
    await userEvent.type(keyField, KEY);
    await userEvent.click(within(form).getByRole("button", { name: "Add account" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Store key and test" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/config/ai-accounts")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/config/ai-accounts")!;
    expect(post.body).toMatchObject({ provider: "claude", name: "Anthropic main", api_key: KEY, password: "operator-password-1", code: "123456", daily_call_limit: 10 });
    expect(post.headers["X-CSRF-Token"]).toBe("csrf-test-token");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(within(form).getByLabelText("API key")).toHaveValue("");
    expect(JSON.stringify(window.localStorage)).not.toContain("test-not-a-real-key");
    expect(JSON.stringify(window.sessionStorage)).not.toContain("test-not-a-real-key");
  });

  it("asks for NVIDIA's terms before its account can be enabled", async () => {
    const list = scenarios.loaded["config/ai-accounts"] as { accounts: object[] };
    const nvidia = { ...list.accounts[0], id: "nv", provider: "nvidia", provider_label: "NVIDIA", name: "NVIDIA main", enabled: false, default_model: "nvidia/nemotron-3-ultra-550b-a55b", usage_approval: null };
    const { calls } = mockApi({ ...scenarios.loaded, "config/ai-accounts": { ...list, accounts: [...list.accounts, nvidia] } });
    renderApp("/settings/ai-providers");
    const panel = await screen.findByRole("region", { name: /NVIDIA account NVIDIA main/ });
    const enable = within(panel).getByRole("button", { name: "Enable" });
    expect(enable).toBeDisabled();
    await userEvent.selectOptions(within(panel).getByLabelText("Basis of use"), "evaluation");
    expect(enable).toBeDisabled();
    await userEvent.click(within(panel).getByRole("checkbox"));
    await userEvent.click(enable);
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Test and enable" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.endsWith("/ai-accounts/nv"))).toBe(true));
    expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({ enabled: true, usage_basis: "evaluation", data_handling_confirmed: true });
  });

  it("shows a generic message when the password or code is wrong and keeps the dialog open", async () => {
    const account = loadedAccount();
    mockApi(scenarios.loaded, {
      [`config/ai-accounts/${account.id}/test`]: json({ error: "invalid_credentials" }, 401),
    });
    renderApp("/settings/ai-providers");
    const panel = await screen.findByRole("region", { name: /Claude main/ });
    await userEvent.click(within(panel).getByRole("button", { name: "Test connection" }));
    const dialog = await reauthWith("000000");
    await userEvent.click(within(dialog).getByRole("button", { name: "Run free test" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/A code works only once/);
    expect(within(dialog).getByLabelText("Authenticator code")).toHaveValue("");
  });

  it("enables with the current version and saves the daily limit", async () => {
    const account = loadedAccount();
    const { calls } = mockApi(scenarios.loaded, {
      [`config/ai-accounts/${account.id}`]: json({ ...account, enabled: true }),
    });
    renderApp("/settings/ai-providers");
    const panel = await screen.findByRole("region", { name: /Claude main/ });
    const limit = within(panel).getByLabelText("Daily limit");
    await userEvent.clear(limit);
    await userEvent.type(limit, "3");
    await userEvent.click(within(panel).getByRole("button", { name: "Save settings" }));
    await userEvent.click(within(await reauthWith()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.url).toBe(`/api/v1/config/ai-accounts/${account.id}`);
    expect(put.body).toMatchObject({ version: account.version, daily_call_limit: 3 });
    expect(put.body).not.toHaveProperty("enabled");
  });

  it("asks for confirmation before deleting a key", async () => {
    const account = loadedAccount();
    const { calls } = mockApi(scenarios.loaded, {
      [`config/ai-accounts/${account.id}/key/delete`]: json({ ...account, key: null }),
    });
    renderApp("/settings/ai-providers");
    const panel = await screen.findByRole("region", { name: /Claude main/ });
    await userEvent.click(within(panel).getByRole("button", { name: "Delete key" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Delete key" })).toBeDisabled(); // needs password + code
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.some((c) => c.method !== "GET" && c.url.includes("config/"))).toBe(false);
  });
});

describe("reauth window (5 minutes after one password + code check)", () => {
  it("runs a test without a dialog while the window is open, but still confirms a delete", async () => {
    const account = loadedAccount();
    const accounts = scenarios.loaded["config/ai-accounts"] as object;
    const until = new Date(Date.now() + 4 * 60_000).toISOString();
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-accounts": { ...accounts, reauth_expires_at: until },
      [`config/ai-accounts/${account.id}/test`]: json(account),
    });
    renderApp("/settings/ai-providers");
    expect(await screen.findByText(/CONFIRMED UNTIL/)).toBeInTheDocument();
    const panel = screen.getByRole("region", { name: /Claude main/ });
    await userEvent.click(within(panel).getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/test"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/test"))!.body).toEqual({});
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Delete account" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByLabelText("Password")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Delete account" })).toBeEnabled();
  });

  it("asks for password + code when the server says the window has ended", async () => {
    const account = loadedAccount();
    const accounts = scenarios.loaded["config/ai-accounts"] as object;
    mockApi(scenarios.loaded, {
      "config/ai-accounts": { ...accounts, reauth_expires_at: new Date(Date.now() + 60_000).toISOString() },
      [`config/ai-accounts/${account.id}/test`]: json({ error: "reauth_required" }, 403),
    });
    renderApp("/settings/ai-providers");
    const panel = await screen.findByRole("region", { name: /Claude main/ });
    await userEvent.click(within(panel).getByRole("button", { name: "Test connection" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Password")).toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("real AI analysis switch", () => {
  it("turns real analysis on with password + code when the server allows it", async () => {
    const providers = scenarios.loaded["config/ai-providers"] as object;
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-providers": { ...providers, paid_analysis_allowed: true },
      "config/paid-analysis": json({ paid_analysis_allowed: true, paid_analysis_enabled: true,
        paid_analysis_switch: { enabled: true, updated_at: "2026-11-18T12:00:00Z", updated_by: "op" } }),
    });
    renderApp("/settings/ai-providers");
    const paid = await screen.findByRole("region", { name: "Real AI analysis" });
    await userEvent.click(within(paid).getByRole("button", { name: "Turn ON" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn ON" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/v1/config/paid-analysis")).toBe(true));
    expect(calls.find((c) => c.url === "/api/v1/config/paid-analysis")!.body).toMatchObject({ enabled: true, code: "123456" });
  });
});

describe("scheduled analysis", () => {
  it("is OFF by default and turning it on asks for password + code and a cost confirmation", async () => {
    const providers = scenarios.loaded["config/ai-providers"] as object;
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-providers": { ...providers, paid_analysis_allowed: true, paid_analysis_enabled: true },
    });
    renderApp("/settings/ai-providers#analysis-schedule"); // the earlier address opens Analysis and schedule
    const card = await screen.findByRole("region", { name: "Scheduled analysis" });
    expect(within(card).getByText("OFF")).toBeInTheDocument();
    const instrument = within(card).getAllByRole("checkbox")[0]!;
    await userEvent.click(instrument);
    await userEvent.click(within(card).getByRole("checkbox", { name: "Claude" }));
    await userEvent.click(within(card).getByRole("button", { name: "Turn ON" }));
    const dialog = await reauthWith();
    expect(within(dialog).getByText(/without a confirmation per run/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Turn ON and confirm costs" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/v1/config/analysis-schedule")).toBe(true));
    const put = calls.find((c) => c.url === "/api/v1/config/analysis-schedule" && c.method === "PUT")!;
    expect(put.body).toMatchObject({ enabled: true, agents: ["claude"], code: "123456" });
  });

  it("checks the daily maximum against 1 to the server's cap and every chosen agent's quota before saving", async () => {
    const schedule = scenarios.loaded["config/analysis-schedule"] as { config: object; agent_quotas: Record<string, object> };
    const quota = { account: true, calls_today: 3, model: "m", priced_calls: 9 };
    mockApi(scenarios.loaded, {
      "config/analysis-schedule": { ...schedule, config: { ...schedule.config, agents: ["claude", "gpt"] },
        agent_quotas: { ...schedule.agent_quotas,
          claude: { ...quota, daily_call_limit: 48, daily_budget_usd: null, per_call_usd: null },
          gpt: { ...quota, daily_call_limit: 100, daily_budget_usd: 1, per_call_usd: 0.02 } } },
    });
    renderApp("/settings/ai-providers#analysis-schedule");
    const card = await screen.findByRole("region", { name: "Scheduled analysis" });
    const field = within(card).getByRole("spinbutton", { name: "Max scheduled runs a day" });
    expect(field).toHaveAttribute("max", "100");
    const save = within(card).getByRole("button", { name: "Save" });
    const setRuns = async (n: string) => { await userEvent.clear(field); await userEvent.type(field, n); };
    await setRuns("48");
    expect(save).toBeEnabled();
    await setRuns("58");  // Claude's 48 calls a day cannot carry 58 runs
    expect(within(card).getByText(/Claude: daily call limit 48 is below 58 runs a day/)).toBeInTheDocument();
    expect(save).toBeDisabled();
    await setRuns("101");
    expect(within(card).getByText("The daily maximum must be a whole number from 1 to 100.")).toBeInTheDocument();
    expect(save).toBeDisabled();
    await setRuns("70");  // above what 3 an hour allow in a trading day
    expect(within(card).getByText(/about 69 a trading day can start/)).toBeInTheDocument();
  });
});

describe("the schedule's quota rule (the server's analysis_schedule.quota_problems)", () => {
  const facts = (change: object) => ({ account: true, daily_call_limit: 100, calls_today: 0, model: "m", daily_budget_usd: null, per_call_usd: null, priced_calls: 0, ...change });
  it("gives the same answers as the server's test_the_rule", () => {
    expect(scheduleQuotaProblems({ gpt: facts({}) }, ["gpt"], 100)).toEqual([]);
    expect(scheduleQuotaProblems({ gpt: facts({ daily_call_limit: 48 }) }, ["gpt"], 54)[0]!.code).toBe("agent_limit_too_low");
    expect(scheduleQuotaProblems({ gpt: facts({ daily_call_limit: 54 }) }, ["gpt"], 54)).toEqual([]);
    const priced = facts({ daily_budget_usd: 1, per_call_usd: 0.02 });
    expect(scheduleQuotaProblems({ gpt: priced }, ["gpt"], 50)).toEqual([]);
    expect(scheduleQuotaProblems({ gpt: priced }, ["gpt"], 51)[0]!.code).toBe("agent_budget_too_low");
    expect(scheduleQuotaProblems({ gpt: facts({ daily_budget_usd: 0.01 }) }, ["gpt"], 100)).toEqual([]);
    expect(scheduleQuotaProblems({}, ["nvidia"], 10)[0]!.code).toBe("agent_not_ready");
    expect(scheduleQuotaProblems({}, ["gpt"], 10)).toEqual([]);
    expect(scheduleQuotaProblems({ gpt: facts({ daily_call_limit: 1 }) }, ["claude"], 10)).toEqual([]);
    expect(scheduleQuotaProblems({ gpt: facts({}) }, ["gpt"], 60, { gpt: 40 })).toEqual([]);
    expect(scheduleQuotaProblems({ gpt: facts({}) }, ["gpt"], 61, { gpt: 40 })[0]).toMatchObject({ code: "agent_limit_too_low", need: 101 });
    expect([runsInRange(0, 100), runsInRange(1, 100), runsInRange(100, 100), runsInRange(101, 100), runsInRange(2.5, 100)]).toEqual([false, true, true, false, false]);
  });
});

