// Answers of the assistant's routes for the tests (the shapes of api/types.ts). Two servers: today's, whose connection is not released, and one
// that can answer. The generated fixtures hold no assistant route.
import type { ScalpingView } from "../api/scalping";
import type { AssistantCard, AssistantConversation, AssistantExamined, AssistantQuotas, AssistantSettingsView, AssistantState, AssistantTask } from "../api/types";

export const SHA = "ab".repeat(32);
export const AT = "2026-11-14T12:00:00Z";
const LATER = "2099-01-01T00:00:00Z";

const QUOTAS: AssistantQuotas = { drafts: { used: 1, limit: 5, window: "24h" }, tests: { used: 2, limit: 5, window: "7d" } };
const READS = { system: "allowed", trading: "allowed", record: "allowed", recommendations: "allowed" };
export const PROFILES = {
  observer: { ...READS, drafts: "off", research: "off", paper: "off" }, research: { ...READS, drafts: "allowed", research: "approval", paper: "off" }, operator: { ...READS, drafts: "allowed", research: "approval", paper: "approval" },
};

export const CLOSED_STATE: AssistantState = {
  schema: "techi-assistant-state/1", available: true, enabled: false, ready: false, blocked_by: "connection_not_released",
  connection: { method: "claude_code_subscription", status: "not_configured", released: false, reason: "provider_terms_open", runtime_version: null, model: null, account: "not_verified", plan: null, login_ends_at: null, last_test_at: null, limit_resets_at: null },
  permissions: { ...PROFILES.operator, orders: "blocked" }, profile: "operator", quotas: QUOTAS, background: null, open_recommendations: 0,
  limits: { max_message_chars: 8000, turns_per_hour: 30, turn_timeout_seconds: 300 }, context_scope: "page_and_modules", language: "dashboard",
  active_turn: null, open_tasks: 0, waiting_approval: 0,
};
export const READY_STATE: AssistantState = {
  ...CLOSED_STATE, enabled: true, ready: true, blocked_by: null, open_tasks: 3, waiting_approval: 2, open_recommendations: 1,
  connection: { ...CLOSED_STATE.connection, status: "connected", released: true, reason: null, runtime_version: "2.1.4", account: "verified", last_test_at: AT },
};

export const SETTINGS: AssistantSettingsView = {
  schema: "techi-assistant-settings/1", version: 3, profile: "operator", quotas: QUOTAS,
  settings: { enabled: false, connection_method: "claude_code_subscription", model: null, reasoning: "high", language: "dashboard", context_scope: "page_and_modules", api_fallback: false,
    permissions: PROFILES.operator, max_concurrent_jobs: 1, job_timeout_minutes: null, retention_days: 90, drafts_per_day: 5, tests_per_week: 5, calls_per_answer: 40, kept_calls: 6 },
  options: { connection_method: ["claude_code_subscription", "mcp_client", "anthropic_api"], connection_method_locked: { anthropic_api: "api_billing_not_released" }, model: [], reasoning: ["low", "medium", "high", "xhigh"],
    language: ["dashboard", "en", "sq"], context_scope: ["page_and_modules", "none"], profiles: PROFILES,
    permissions: { system: ["off", "allowed"], trading: ["off", "allowed"], record: ["off", "allowed"], drafts: ["off", "allowed"], recommendations: ["off", "allowed"], research: ["off", "approval"], paper: ["off", "approval"] },
    max_concurrent_jobs: [1, 2], job_timeout_minutes: [null], retention_days: [7, 30, 90, 365], calls_per_answer: { min: 20, max: 80 }, kept_calls: { min: 0, max: 10 }, drafts_per_day: { min: 0, max: 50 }, tests_per_week: { min: 0, max: 50 } },
  locked: { api_fallback: "api_billing_not_released", orders: "locked_in_code" }, connection: CLOSED_STATE.connection,
  diagnostics: { tools: 22, last_test_at: null, paid_api_usage: "off", session_storage: "server", conversations: 0, checks: [{ name: "server_switch", ok: true, code: "on" }, { name: "connection", ok: false, code: "provider_terms_open" }] },
  reauth_expires_at: null, reauth_window_seconds: 300,
};

/** A finished task without a card: each test names what it is about. */
export const task = (patch: Partial<AssistantTask> & { id: string }): AssistantTask => ({
  kind: "backtest", title: "Backtest of draft 1", summary: null, conversation_id: "c1", created_at: AT, expires_at: null, decided_at: null, params: {}, params_sha256: SHA, result: null, state: "completed",
  outcome: null, reason: null, progress: null, actions: [], link: null, ai_text: [], card: null, recommendation: null, review: null, related: { recommendation_id: null, task_ids: [] }, ...patch,
});
export const CARD: AssistantCard = {
  strategy: { strategy_id: "SF-XAU-M5-BRK-001", version: "0.1", instrument: "XAUUSD", timeframe: "M5", mechanism: "range_breakout", hypothesis: "The breakout holds after costs.", template: { strategy_id: "SF-XAU-M5-MOM-001", version: "0.5" } },
  rules: {
    indicators: { hh10: { kind: "highest", period: 10, source: "high", exclude_current: true }, atr14: { kind: "atr", period: 14, source: "close", exclude_current: false },
      bb_up: { kind: "bollinger", period: 20, source: "close", exclude_current: false, band: "upper", k: 2.5 }, asia: { kind: "session_high", period: 1, source: "close", exclude_current: false, clock: "london", start: "01:15", end: "06:45" },
      slow: { kind: "ema", period: 200, source: "close", exclude_current: false, timeframe: "H1" }, leg: { kind: "lowest_since_highest", period: 40, source: "close", exclude_current: false } },
    entries: [{ side: "buy", once_per: "leg", all: [{ op: "gt", left: "close", right: "hh10" }, { op: "between", left: "rsi14", low: 55, high: 70, bounds: "inclusive" }] }],
    exits: { atr: "atr14", stop_loss_atr: 1.5, take_profit_atr: 2, max_bars: 6, max_stop_distance: { factor: 3, of: "atr14" }, at_time: { clock: "new_york", time: "15:55" }, take_profit_r: null }, filters: { time_window: [{ clock: "london", start: "07:00", end: "16:00" }], spread_gate: "above_hour_p95" },
  },
  risk: { risk_per_trade: 0.01, max_daily_loss: 0.035, max_positions: 1 }, plan: { runs: 4, trials: 1, scenarios: ["base", "combined_stress"], cost_profile: "IC Markets Standard", ai_usd: 0, max_duration_hours: 24 },
  trials: { before: { n_raw: 1200, n_sel: 310 }, after: { n_raw: 1204, n_sel: 311 } },
  diversity: { level: "known_mechanism", same_mechanism: 3, records: [{ id: "SF-XAU-M5-MOM-001-C07", title: "Ten-bar breakout", status: "FAIL", date: "2026-11-20", tested: true, same_instrument: true, same_timeframe: true }, { id: "SF-XAU-M15-BRK-002", title: "Session range", status: "PLANNED", date: null, tested: false, same_instrument: true, same_timeframe: false }] },
  feasibility: { possible: true, stages: { development: { can_run: true, reason: null }, robustness: { can_run: false, reason: "no registered dataset" } } }, base: { release: "v03.41.0-rc1", settings_version: 3 },
};
const REGISTER = task({
  id: "t1", kind: "register_and_test", title: "Register and test SF-XAU-M5-BRK-001", summary: "Registers SF-XAU-M5-BRK-001 0.1 as an immutable version and runs 4 backtests. One counted trial. No AI cost, no trading.", state: "awaiting_approval", expires_at: LATER, actions: ["approve", "reject", "withdraw"],
  params: { draft_id: "d1", note: "The breakout holds after costs.", limits: { max_backtests: 4 } }, ai_text: ["hypothesis", "note"], card: CARD,
});
export const BRIEF = task({
  id: "b1", kind: "research_brief", title: "Research brief: range breakout on M5", state: "proposal", expires_at: LATER, actions: ["confirm", "reject", "withdraw"], params: { mechanism: "range_breakout" },
  card: { brief: { instrument: "XAUUSD", timeframe: "M5", style: "scalping", mechanism: "range_breakout", mechanism_means: "Price leaves the range of the last bars.", template: { strategy_id: "SF-XAU-M5-MOM-001", version: "0.5" }, source: "informed_chat" } },
});
export const TASKS: AssistantTask[] = [
  REGISTER,
  task({ id: "t2", kind: "paper_candidate", title: "PAPER candidate v2", params: { version_id: "v2" }, state: "proposal", expires_at: LATER, actions: ["reject", "withdraw"], link: "/strategies/v2" }),
  task({ id: "t3", state: "running", decided_at: AT, progress: { done: 1, total: 4, failed: 0, paused: false }, actions: ["stop"], link: "/research?campaign=rc-0042" }),
];
export const RECOMMENDATION = task({
  id: "r1", kind: "recommendation", title: "Measure the slippage of Scalping exits", state: "proposal", expires_at: LATER, actions: ["confirm", "reject", "archive"], ai_text: ["title", "text"],
  recommendation: {
    category: "trading", priority: "high", problem: "Exits after a fast move are filled worse than planned.", evidence: "12 of 40 exits were worse than the plan.",
    sources: [{ kind: "tool", ref: "get_scalping_period", title: "Scalping by session", status: null }, { kind: "knowledge", ref: "K-012", title: "Cost study", status: "DIAGNOSIS" }],
    cause: { text: "The quote moves between two reads.", certainty: "suspected" }, improvement: "Record the delay of every exit.", expected_effect: "The costs of an exit become visible.", uncertainty: "insufficient_evidence",
    technical_risk: "None for the engines.", effort: "small", cost: "One day of work.", test_method: "Compare 100 exits with their plan.", operator_action: "Decide whether it is built.", mechanism: null, difference: null,
    related_studies: [{ id: "K-012", title: "Cost study", status: "DIAGNOSIS", date: "2026-12-01", tested: true, same_instrument: true, same_timeframe: null }], result: null,
  },
});
/** What the server says about an examined recommendation; ``measured`` only for a single entry. */
export const EXAMINED: AssistantExamined = {
  recommendation_id: "r1", issue: "AQ #39", reviewed: "2026-12-29", verdict: "partly_confirmed", stage: "measuring",
  findings: [{ claim: "Exits are late.", verdict: "confirmed", found: "Twelve of forty were." }, { claim: "The disk is slow.", verdict: "not_confirmed", found: "It is not." }],
  changes: ["Every exit records its delay."], not_done: ["No limit was changed."], waits_for_operator: null, commits: ["abcdef1234567890"], tests: ["test_improvements.py::test_x"],
  release: "v9.9.9", installed_since: AT, measurement: { key: "scalping_limits", question: "Which limit stops it?", baseline: "None was named.", needs: 20 },
};
export const REVIEW = task({
  id: "v1", kind: "session_review", title: "Review of 2026-12-23", actions: ["archive"], ai_text: ["text"],
  review: {
    session: "2026-12-23", facts: [{ text: "Nine trades were closed.", source: "get_scalping_period" }], hypotheses: [{ text: "The first hour is too fast for the entry.", basis: "four of nine losses" }],
    defects: [{ text: "One quote gap was not explained.", source: "get_terminals" }], insufficient: [{ text: "BUY against SELL cannot be compared.", n: 9 }], learned: ["Exits cost more than entries."],
    improvements: [{ priority: "low", text: "Show the gap on the page." }, { priority: "high", text: "Measure the exits.", recommendation_id: "r1" }], next_step: "Measure the slippage of the exits.",
  },
});
export const NOTES = [RECOMMENDATION, REVIEW];
export const CONVERSATION: AssistantConversation = { id: "c1", title: "Breakout ideas", kind: "general", created_at: AT, updated_at: AT, messages: 1 };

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
  "assistant/state": state, "assistant/settings": SETTINGS, "assistant/tasks": { tasks: state.ready ? TASKS : [], more: false },
  "assistant/tasks:recommendations": { tasks: state.ready ? NOTES : [], more: false }, "assistant/tasks/r1": RECOMMENDATION, "assistant/tasks/v1": REVIEW,
  "assistant/tools": { tools: [{ name: "get_scalping_status", title: "Scalping status", description: "The state of the Scalping engine.", level: "read", scope: "operational", module: "trading" }] },
  "assistant/audit": { entries: [{ at: AT, action: "assistant.settings_saved", actor: "operator", summary: "version 3" }] },
  "assistant/conversations": { conversations: state.ready ? [CONVERSATION] : [] },
  "assistant/conversations/c1": { ...CONVERSATION, messages: [{ id: "m1", seq: 1, role: "assistant", text: "Two ideas were tested.", at: AT, status: "complete", tools: ["get_scalping_status"], tasks: ["t1", "t2"] }] },
});
