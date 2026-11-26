// v03.5.0 Settings → AI Models / AI Profiles / Configuration history.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AiModelView, AiModelsView, AiProfileContent, AiProfilesView, ConfigDiffView, ConfigHistoryView, ConfigKindsView } from "../api/types";
import { json, mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const period = (spent: number, limit: number | null) => ({ limit_usd: limit, spent_usd: spent, calls: 3, unpriced_calls: 0, reached: limit !== null && spent >= limit });

const OPUS: AiModelView = {
  key: "claude.claude-opus-5-5", version: 2, updated_at: "2026-11-26T08:00:00Z",
  provider: "claude", model_id: "claude-opus-5-5", display_name: "Claude Opus 5.5", aliases: [], enabled: true,
  capabilities: { structured_output: true, reasoning_effort_levels: ["low", "medium", "high"], thinking_mode: "adaptive_always_on", max_input_tokens: 1000000, max_output_tokens: 128000 },
  request: { timeout_seconds: null, max_retries: 0 },
  pricing: { currency: "USD", input_per_mtok: 4, output_per_mtok: 20, cache_read_per_mtok: 0.2, cache_write_per_mtok: 5, source: "https://platform.claude.com/docs/en/about-claude/pricing", verified_on: "2026-11-25", verified: true },
  budgets: { daily_usd: 5, monthly_usd: 50 }, roles: ["analysis:claude", "research_generator"], research_capable: true, notes: "",
  effective_price: { input_per_mtok: 4, output_per_mtok: 20, source: "default" },
  budget: { daily: period(1.2345, 5), monthly: period(12.5, 50) }, account_default: true, retry_note: null, last_test: null,
};
const UNPRICED: AiModelView = {
  ...OPUS, key: "deepseek.deepseek-ai_deepseek-v3.2", provider: "deepseek", model_id: "deepseek-ai/deepseek-v3.2", display_name: "deepseek-ai/deepseek-v3.2",
  pricing: null, effective_price: null, budgets: { daily_usd: null, monthly_usd: null }, roles: ["analysis:deepseek"], research_capable: false, account_default: false,
  budget: { daily: period(0, null), monthly: period(0, null) },
};
const MODELS: AiModelsView = {
  models: [OPUS, UNPRICED], providers: ["claude", "gpt", "gemini", "deepseek"], roles: ["analysis:claude", "research_generator"],
  effort_levels: ["minimal", "low", "medium", "high", "xhigh", "max"], thinking_modes: ["unknown", "none", "optional", "adaptive_always_on", "budget"],
  max_retries_bound: 2, retry_policy: "recorded only: the live analysis keeps one call per agent with no retries (max_retries=0); a non-zero value needs a reviewed ADR amendment",
  research_options: [{ key: OPUS.key, model_id: OPUS.model_id, display_name: OPUS.display_name, provider: "claude", pricing: OPUS.pricing!, review_state: "reviewed", preregistrable: true }],
  reauth_expires_at: null, reauth_window_seconds: 300,
};

const slot = { enabled: true, role: "research_analyst" as const, model: "account_default", prompt: "builtin" as const };
const IMPORTED: AiProfileContent = {
  format: "techi-ai-profile/1", name: "Current (imported)", style: "imported", description: "",
  slots: { gpt: slot, claude: slot, gemini: slot, deepseek: slot }, fusion: null,
  scheduler: { schedule_profile: null, mode: null, settings: {} }, context: { expiration_minutes: null },
};
const version = (kind: string, key: string, v: number, status: "active" | "published" | "superseded" | "pending") => ({
  kind, key, version: v, status, sha256: "ab".repeat(32), parent_version: v > 1 ? v - 1 : null, note: null,
  created_at: "2026-11-26T08:00:00Z", created_by: null, decided_at: null, decided_by: null,
});
const PROFILES: AiProfilesView = {
  live: { key: "current-imported", version: 1, name: "Current (imported)", style: "imported", sha256: "cd".repeat(32), selection_version: 1,
    slots: { gpt: { enabled: true, model: "account_default", prompt_ref: null }, claude: { enabled: true, model: "account_default", prompt_ref: null },
      gemini: { enabled: true, model: "account_default", prompt_ref: null }, deepseek: { enabled: true, model: "account_default", prompt_ref: null } },
    fusion_patch: null, is_default: true, scheduler: {}, context_expiration_minutes: null },
  selection: version("ai_profile_selection", "live", 1, "active"),
  profiles: [
    { key: "current-imported", versions: 1, latest_version: 1, active_version: null, pending_versions: [], updated_at: "2026-11-26T08:00:00Z",
      latest: { ...version("ai_profile", "current-imported", 1, "published"), content: IMPORTED }, live_version: 1 },
    { key: "intraday", versions: 2, latest_version: 2, active_version: null, pending_versions: [], updated_at: "2026-11-26T09:00:00Z",
      latest: { ...version("ai_profile", "intraday", 2, "published"), content: { ...IMPORTED, name: "Intraday", style: "intraday" } }, live_version: null },
  ],
  prompts: [{ key: "analysis-system", versions: 1, latest_version: 1, active_version: null, pending_versions: [], updated_at: "2026-11-26T08:00:00Z",
    versions_list: [{ ...version("ai_prompt", "analysis-system", 1, "published"), origin: "imported: agents/prompts/system_prompt.md", chars: 1234, text: "You are a trading analyst." }] }],
  slots: ["gpt", "claude", "gemini", "deepseek"], floors: { min_agreeing_agents: 2, regime_min_agreement_ratio: 0.66 },
  not_editable: ["execution locks", "risk limits (limits.py)"], account_models: { claude: "claude-opus-5-5" },
  models: [{ key: OPUS.key, provider: "claude", model_id: OPUS.model_id, display_name: OPUS.display_name, enabled: true, roles: OPUS.roles }],
  fusion_file: { weights: { gpt: 0.25, claude: 0.25, gemini: 0.25, deepseek: 0.25 }, thresholds: { strong_buy: 0.5, buy: 0.35, sell: -0.35, strong_sell: -0.5 }, min_agreeing_agents: 2, regime_min_agreement_ratio: 0.66 },
  reauth_expires_at: null, reauth_window_seconds: 300,
};
const KINDS: ConfigKindsView = { kinds: [
  { kind: "ai_model", mode: "single", label: "AI model registry", documents: [{ key: OPUS.key, versions: 2, latest_version: 2, active_version: 2, pending_versions: [], updated_at: "2026-11-26T08:00:00Z" }] },
], reauth_expires_at: null, reauth_window_seconds: 300 };
const HISTORY: ConfigHistoryView = { kind: "ai_model", key: OPUS.key, mode: "single", versions: [
  { ...version("ai_model", OPUS.key, 2, "active"), created_by: "op123456789", note: "budget" }, version("ai_model", OPUS.key, 1, "superseded"),
] };
const DIFF: ConfigDiffView = { kind: "ai_model", key: OPUS.key, from: HISTORY.versions[1]!, to: HISTORY.versions[0]!, changes: [
  { path: "budgets.daily_usd", op: "changed", old: null, new: 5 },
  { path: "notes", op: "changed", old: null, new: null, lines: ["--- before", "+++ after", "@@ -1 +1 @@", "-old line", "+new line"] },
] };

async function reauthWith() {
  // the editor drawer is a dialog too: the reauth dialog is the one that asks for the password
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
  await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
  return dialog;
}

describe("Settings → AI Models", () => {
  it("lists entries with tabular prices, budgets and the unknown-price state", async () => {
    mockApi(scenarios.loaded, { "config/ai-models": MODELS });
    renderApp("/settings/ai-models");
    const [price] = await screen.findAllByText("4.00 / 20.00");
    expect(price).toHaveClass("num");
    expect(screen.getAllByText("1.2345").length).toBeGreaterThan(0);
    expect(screen.getByText("12.5000")).toHaveClass("num");
    expect(screen.getByText("NO PRICE")).toBeInTheDocument();
    expect(screen.getByText("ACCOUNT MODEL")).toBeInTheDocument();
    expect(screen.getByText(/Billed connection tests are not offered here/)).toBeInTheDocument();
  });

  it("runs only the free connection test (paid: false) after reauth", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-models": MODELS,
      [`config/ai-models/${OPUS.key}/test`]: json({ key: OPUS.key, kind: "free", state: "yes", detail: "ok", prompt_sent: false }),
    });
    renderApp("/settings/ai-models");
    await screen.findAllByText("4.00 / 20.00");
    await userEvent.click(screen.getAllByRole("button", { name: "Free test" })[0]!);
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Run free test" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/test"))).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/test"))!;
    expect(post.url).toBe(`/api/v1/config/ai-models/${OPUS.key}/test`);
    expect(post.body).toMatchObject({ paid: false, password: "operator-password-1", code: "123456" });
    expect(post.body).not.toHaveProperty("confirm_paid");
  });
});

describe("Settings → AI Profiles", () => {
  it("shows the live profile as default behaviour and activates a version with confirm: true", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-profiles": PROFILES,
      "config/ai-profiles/intraday/activate": json(version("ai_profile_selection", "live", 2, "active")),
    });
    renderApp("/settings/ai-profiles");
    const live = await screen.findByRole("region", { name: "Live AI profile" });
    expect(within(live).getByText("DEFAULT BEHAVIOUR")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Activate v1" })).toBeDisabled(); // already live
    await userEvent.click(screen.getByRole("button", { name: "Activate v2" }));
    const dialog = await reauthWith();
    expect(dialog).toHaveTextContent(/becomes the live profile/);
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/activate"))).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/activate"))!;
    expect(post.url).toBe("/api/v1/config/ai-profiles/intraday/activate");
    expect(post.body).toMatchObject({ version: 2, confirm: true });
  });

  it("saves an edited profile as a new version without activating it", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      "config/ai-profiles": PROFILES,
      "config/ai-profiles/intraday": json(version("ai_profile", "intraday", 3, "published"), 201),
    });
    renderApp("/settings/ai-profiles");
    await userEvent.click((await screen.findAllByRole("button", { name: "Edit" }))[1]!);
    const editor = await screen.findByRole("form", { name: "Profile editor" });
    await userEvent.click(within(editor).getByLabelText("Gemini on"));
    await userEvent.click(within(editor).getByRole("button", { name: "Save as new version" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Save version" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/config/ai-profiles/intraday")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/config/ai-profiles/intraday")!;
    expect(post.body).toMatchObject({ base_version: 2, profile: { slots: { gemini: { enabled: false } } } });
    expect(calls.some((c) => c.url.endsWith("/activate"))).toBe(false);
  });
});

describe("Settings → Configuration history", () => {
  it("shows versions with their status and renders the diff", async () => {
    mockApi(scenarios.loaded, {
      "config/versions": KINDS,
      [`config/versions/ai_model/${OPUS.key}`]: HISTORY,
      [`config/versions/ai_model/${OPUS.key}/diff`]: DIFF,
    });
    renderApp("/settings/config-history");
    await userEvent.click(await screen.findByText(OPUS.key));
    expect(await screen.findByText("APPLIED")).toBeInTheDocument();
    expect(screen.getByText("SUPERSEDED")).toBeInTheDocument();
    expect(await screen.findByText("budgets.daily_usd")).toBeInTheDocument();
    expect(screen.getByText(/after: 5/)).toBeInTheDocument();
    expect(screen.getByText("+new line")).toBeInTheDocument();
    expect(screen.getByText("-old line")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Roll back to this" })).toBeInTheDocument();
  });

  it("rolls back with confirm: true after reauth", async () => {
    const { calls } = mockApi(scenarios.loaded, {
      "config/versions": KINDS,
      [`config/versions/ai_model/${OPUS.key}`]: HISTORY,
      [`config/versions/ai_model/${OPUS.key}/diff`]: DIFF,
      [`config/versions/ai_model/${OPUS.key}/rollback`]: json(version("ai_model", OPUS.key, 3, "active")),
    });
    renderApp("/settings/config-history");
    await userEvent.click(await screen.findByText(OPUS.key));
    await userEvent.click(await screen.findByRole("button", { name: "Roll back to this" }));
    const dialog = await reauthWith();
    await userEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/rollback"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/rollback"))!.body).toMatchObject({ to_version: 1, confirm: true });
  });
});

describe("AI configuration pages in Albanian", () => {
  it.each([
    ["/settings/ai-models", "Regjistri"],
    ["/settings/ai-profiles", "Profilet"],
    ["/settings/config-history", "Dokumentet"],
  ])("%s renders translated, with no unresolved placeholder", async (route, heading) => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Record<string, unknown>;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data, { "config/ai-models": MODELS, "config/ai-profiles": PROFILES, "config/versions": KINDS });
    renderApp(route);
    expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\{[a-z_]+\}/);
  });
});
