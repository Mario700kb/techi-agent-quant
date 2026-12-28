// Answers of the assistant's routes for the tests (the shapes of api/types.ts). Two servers: today's, whose connection is not released, and one
// that can answer. The generated fixtures hold no assistant route.
import type { ScalpingView } from "../api/scalping";
import type { AssistantConversation, AssistantSettingsView, AssistantState, AssistantTask } from "../api/types";

export const SHA = "ab".repeat(32);
const AT = "2026-11-14T12:00:00Z";
const LATER = "2099-01-01T00:00:00Z";

export const CLOSED_STATE: AssistantState = {
  schema: "techi-assistant-state/1", available: true, enabled: false, ready: false, blocked_by: "connection_not_released",
  connection: { method: "claude_code_subscription", status: "not_configured", released: false, reason: "provider_terms_open", runtime_version: null, model: null, account: "not_verified", plan: null, login_ends_at: null, last_test_at: null, limit_resets_at: null },
  permissions: { monitoring: "allowed", drafts: "allowed", research: "approval", paper: "approval", orders: "blocked" },
  limits: { max_message_chars: 8000, turns_per_hour: 30, turn_timeout_seconds: 300 }, context_scope: "page_and_modules", language: "dashboard",
  active_turn: null, open_tasks: 0, waiting_approval: 0,
};
export const READY_STATE: AssistantState = {
  ...CLOSED_STATE, enabled: true, ready: true, blocked_by: null, open_tasks: 3, waiting_approval: 2,
  connection: { ...CLOSED_STATE.connection, status: "connected", released: true, reason: null, runtime_version: "2.1.4", account: "verified", last_test_at: AT },
};

export const SETTINGS: AssistantSettingsView = {
  schema: "techi-assistant-settings/1", version: 3,
  settings: { enabled: false, connection_method: "claude_code_subscription", model: null, reasoning: "high", language: "dashboard", context_scope: "page_and_modules", api_fallback: false,
    permissions: { monitoring: "allowed", drafts: "allowed", research: "approval", paper: "approval" }, max_concurrent_jobs: 1, job_timeout_minutes: null, retention_days: 90 },
  options: { connection_method: ["claude_code_subscription", "mcp_client", "anthropic_api"], connection_method_locked: { anthropic_api: "api_billing_not_released" }, model: [], reasoning: ["low", "medium", "high", "xhigh"],
    language: ["dashboard", "en", "sq"], context_scope: ["page_and_modules", "none"], permissions: { monitoring: ["off", "allowed"], drafts: ["off", "allowed"], research: ["off", "approval"], paper: ["off", "approval"] },
    max_concurrent_jobs: [1, 2], job_timeout_minutes: [null], retention_days: [7, 30, 90, 365] },
  locked: { api_fallback: "api_billing_not_released", orders: "locked_in_code" }, connection: CLOSED_STATE.connection,
  diagnostics: { tools: 22, last_test_at: null, paid_api_usage: "off", session_storage: "server", conversations: 0, checks: [{ name: "server_switch", ok: true, code: "on" }, { name: "connection", ok: false, code: "provider_terms_open" }] },
  reauth_expires_at: null, reauth_window_seconds: 300,
};

const TASK: AssistantTask = {
  id: "t1", kind: "strategy_registration", title: "Registration of XAU breakout", summary: "One version, nothing is started.", status: "awaiting_approval",
  params: { name: "XAU breakout", note: "The breakout holds after costs.", rules: { stop: { atr: 1.5 } } }, params_sha256: SHA, created_at: AT, expires_at: LATER,
  conversation_id: "c1", decided_at: null, result: null, executable: true, next_step: null,
};
export const TASKS: AssistantTask[] = [
  TASK,
  { ...TASK, id: "t2", kind: "paper_candidate", title: "PAPER candidate v2", params: { version: "v2" }, executable: false, next_step: "/strategies" },
  { ...TASK, id: "t3", kind: "backtest", title: "Backtest of draft 1", status: "running", decided_at: AT },
];
export const CONVERSATION: AssistantConversation = { id: "c1", title: "Breakout ideas", kind: "research", created_at: AT, updated_at: AT, messages: 1 };

/** An engine that does not run: enough for its stops to stand on the page. */
export const SCALPING = {
  data_origin: "paper", notice: "synthetic", server_allowed: true, status: "off", status_reason: null, status_at: null, closing_all: false, problem: null, blockers: ["not_activated"], last_tick_at: null, eligible: false, gates: [],
  quote: { bid: 2000.1, ask: 2000.3, spread: 0.2, age_seconds: 1.2, freshness: "fresh", usable: true, max_age_seconds: 5 },
  account: { initial_balance: 10000, balance: 10000, equity: 10000, unproven_gain: 0, margin_used: 0 },
  risk: { positions: 0, max_positions: 5, open_risk: 0, reserved_risk: 0, aggregate_limit: 125, day: "2026-12-21", day_baseline: 10000, day_loss: 0, day_limit: 300, day_remaining: 300, breaker_at: null },
  today: { opened: 0, closed: 0, net: 0 }, active: [], recent: [], results: [], refusals_24h: {}, last_duplicate_at: null, decisions: [],
  config: { values: { risk_per_position: 0.0025, max_positions: 5, max_aggregate_risk: 0.0125, daily_drawdown_limit: 0.03, max_holding_seconds: 900, min_reward_risk: 1, entry_cooldown_seconds: 30, max_entries_per_minute: 2, max_quote_age_seconds: 5 }, sha256: "b".repeat(64), bounds: {}, version: 1, stored: true },
  experiment: null, protocol: { key: "k", sha256: "a".repeat(64), body: {} }, reauth_expires_at: null,
} as unknown as ScalpingView;

/** The GET routes, in the form ``mockApi`` takes. */
export const assistantRoutes = (state: AssistantState = CLOSED_STATE): Record<string, unknown> => ({
  "assistant/state": state, "assistant/settings": SETTINGS, "assistant/tasks": { tasks: state.ready ? TASKS : [] },
  "assistant/tools": { tools: [{ name: "get_scalping_status", title: "Scalping status", description: "The state of the Scalping engine.", level: "read", scope: "operational", permission: "monitoring" }] },
  "assistant/audit": { entries: [{ at: AT, action: "assistant.settings_saved", actor: "operator", summary: "version 3" }] },
  "assistant/conversations": { conversations: state.ready ? [CONVERSATION] : [] },
  "assistant/conversations/c1": { ...CONVERSATION, messages: [{ id: "m1", seq: 1, role: "assistant", text: "Two ideas were tested.", at: AT, status: "complete", tools: ["get_scalping_status"], tasks: ["t1", "t2"] }] },
});
