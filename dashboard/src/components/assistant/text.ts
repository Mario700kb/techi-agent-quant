// The words of the AI Assistant for the codes the server sends. An unknown code is shown as the server wrote it.
import { ApiError } from "../../api/client";
import type { AssistantBlock, AssistantCard, AssistantConnection, AssistantExamined, AssistantKind, AssistantMessage, AssistantOutcome, AssistantProfile, AssistantRecommendation, AssistantTask, AssistantTaskKind, AssistantTaskOutcome, AssistantTaskState, AssistantTurnStatus } from "../../api/types";
import type { Vars } from "../../lib/i18n";
import type { Tone } from "../../lib/status";

export const CONNECTION: Record<AssistantConnection["status"], { label: string; tone: Tone }> = {
  not_configured: { label: "Not configured", tone: "warn" },
  not_connected: { label: "Not connected", tone: "warn" },
  connected: { label: "Connected", tone: "ok" },
  limited: { label: "Usage limit reached", tone: "warn" },
  error: { label: "Connection error", tone: "bad" },
};

/** The heading over the reason while no message can be sent. */
export const BLOCKED: Record<AssistantBlock, string> = {
  server_off: "The assistant is switched off", connection_not_released: "Connection not released", connection_not_verified: "Connection not verified",
  disabled: "Global chat is switched off", usage_limit: "Usage limit of the subscription reached",
};

/** Why a message cannot be sent now (``blocked_by``), and the answers of a refused write. */
export const REASON: Record<string, string> = {
  server_off: "The assistant is switched off on the server.",
  connection_not_released: "The connection to Claude is not released yet: the provider's terms are an open operator decision.",
  connection_not_verified: "The connection to Claude is not verified.",
  not_signed_in: "Nobody is signed in to Claude on the server.",
  login_lost: "Claude no longer accepts the sign-in of the server. Sign in again.",
  subscription_ended: "Claude refuses the subscription: it has ended, or the account is on hold.",
  runtime_unreachable: "The Claude container on the server does not answer.",
  runtime_busy: "The Claude client is still ending the last answer. Wait a moment and send it again.",
  runtime_tools: "The Claude client did not start with exactly the tools of TECHI. The answer was stopped.",
  provider_busy: "Claude is overloaded or not reachable now. Send the message again later.",
  model_unavailable: "The account cannot use the chosen model. Choose another one in the settings.",
  usage_credits: "The plan's limit is reached and the account would go on with paid usage credits. The chat stopped instead.",
  method_not_available: "No client of this kind is installed on the server.",
  disabled: "Global chat is switched off in the settings.",
  usage_limit: "The usage limit of the subscription is reached.",
  no_client: "The approved Claude client is not installed on the server.",
  not_tested: "The connection was not tested yet.",
  probe_failed: "The test of the connection failed.",
  runtime_failed: "The Claude client on the server stopped with an error.",
  assistant_off: "The assistant is switched off on the server.",
  licensed_data: "COMEX data and what is made from them may not be sent to a hosted model. Your text stays in the field.",
  date_outside_development: "A research chat takes no date outside the development data. Your text stays in the field.",
  turn_running: "An answer is still running. Wait for it or stop it.",
  rate_limited: "Too many messages in the last hour. Wait and send it again.",
  version_conflict: "The settings were changed somewhere else since you opened this page.",
  api_billing_not_released: "Paid API use is locked in code. It needs a separate decision of the operator.",
  provider_terms_open: "The provider's terms are an open operator decision.",
  locked_in_code: "Locked in code.",
  task_not_open: "This task no longer waits for a decision.",
  task_expired: "This task has expired. Ask the assistant to prepare it again.",
  params_changed: "The parameters changed since you opened this task. Close it and read them again.",
  unknown_task: "This task no longer exists.",
  unknown_conversation: "This conversation no longer exists.",
  unknown_turn: "This answer is no longer running.",
  not_executable: "The assistant only prepared this. It is decided on the page of its own process.",
  job_limit: "The limit of research jobs at the same time is reached. Wait until one ends.",
  campaign_refused: "The research record refuses this backtest as it is prepared.",
  registration_refused: "The strategy registry refuses this draft.",
  permission_off: "This permission is switched off in the assistant's settings.",
  platform_changed: "The release or the settings changed since this was prepared. Ask the assistant to prepare it again.",
  test_quota: "The limit of counted tests in 7 days would be passed. You choose it in the settings.",
  draft_quota: "The limit of drafts in 24 hours is reached. You choose it in the settings.",
  draft_changed: "The draft changed since this was prepared. Ask the assistant to prepare it again.",
  confirm_needed: "A stopped campaign cannot be resumed: confirm it once more.",
  needs_approval: "This needs an approval with password and code.",
  still_open: "Decide this task first.",
  not_accepted: "Only an accepted recommendation has an outcome.",
  already_registered: "These rules are registered already. Ask for a backtest of the registered version instead.",
  paid_campaign: "This campaign can use the paid API. Resume it on its own page.",
  nothing_to_continue: "The last answer was not cut short by a limit.",
  chat_closed: "An earlier research chat can only be read. Start a new chat.",
};
/** Why a task failed or waits (``reason``). */
export const TASK_REASON: Record<string, string> = {
  ...REASON,
  no_draft: "The research session ended without a draft that passes the checks.", interrupted: "It was interrupted, for example by a restart. Nothing goes on by itself.",
  timeout: "The time limit was reached.", same_rules: "These rules were tested already, so no draft was kept.", paused: "The campaign is paused. It goes on when you resume it.",
  cancelled: "It was stopped before it ended.",
};

export const codeOf = (error: unknown) => (error instanceof ApiError ? (error.detail as { error?: string } | null)?.error : undefined);
/** A refusal of the assistant in the operator's language; null when its code is not one of ours. */
export function refusal(error: unknown, t: (text: string, vars?: Vars) => string): string | null {
  const known = REASON[codeOf(error) ?? ""];
  return known ? t(known) : null;
}
/** The same refusal for the confirmation dialog, which shows the message of the error. */
export function withReason<T>(write: Promise<T>, t: (text: string, vars?: Vars) => string): Promise<T> {
  return write.catch((error: unknown) => {
    const message = refusal(error, t);
    throw message !== null && error instanceof ApiError ? new ApiError(error.status, error.path, { ...(error.detail as object), message }) : error;
  });
}

export const KIND: Record<AssistantKind, { label: string }> = {
  general: { label: "Chat" }, research: { label: "Earlier research chat" },
};

/** First questions, only as a help to begin: a click writes them into the message field. */
export const EXAMPLES = ["Why did Scalping lose today?", "What waits for my approval?", "Which ideas were tested already?", "Propose a new strategy to research."];
/** The title a conversation has until its first message (the server's word). */
export const NEW_CHAT = "New chat";

export const TASK_KIND: Record<AssistantTaskKind, string> = {
  research_brief: "Research brief", register_and_test: "Registration and test", backtest: "Historical backtest", strategy_registration: "Strategy registration",
  campaign_action: "Campaign action", job_cancel: "Withdrawal of a job", paper_candidate: "PAPER candidate", configuration_change: "Configuration change",
  recommendation: "Recommendation", session_review: "Session review",
};
export const TASK_STATE: Record<AssistantTaskState, { label: string; tone: Tone }> = {
  proposal: { label: "Waits for you", tone: "warn" }, draft: { label: "Draft ready", tone: "info" }, awaiting_approval: { label: "Your approval is needed", tone: "warn" },
  approved: { label: "Waiting to start", tone: "info" }, running: { label: "Running", tone: "info" }, completed: { label: "Finished", tone: "neutral" }, failed: { label: "Failed", tone: "bad" },
  cancelled: { label: "Cancelled", tone: "neutral" }, blocked: { label: "Blocked", tone: "warn" }, expired: { label: "Expired", tone: "neutral" }, rejected: { label: "Rejected", tone: "neutral" },
  accepted: { label: "Accepted", tone: "info" }, archived: { label: "Archived", tone: "neutral" },
};
/** What "completed" means. Green only for what really succeeded: a search without a candidate, an open answer and a reached limit are none. */
export const TASK_OUTCOME: Record<AssistantTaskOutcome, { label: string; tone: Tone }> = {
  candidate_found: { label: "Candidate found", tone: "ok" }, no_candidate: { label: "No candidate", tone: "neutral" }, inconclusive: { label: "Inconclusive", tone: "warn" },
  limit_reached: { label: "Limit reached", tone: "warn" }, registered: { label: "Registered", tone: "ok" }, done: { label: "Done", tone: "ok" },
};
export function taskBadge(task: AssistantTask): { label: string; tone: Tone } {
  if (task.progress?.paused || (task.state === "blocked" && task.reason === "paused")) return { label: "Paused", tone: "warn" };
  if (task.state === "completed" && task.outcome) return TASK_OUTCOME[task.outcome] ?? { label: task.outcome, tone: "neutral" };
  return TASK_STATE[task.state] ?? { label: task.state, tone: "neutral" };
}

// ------------------------------------------------------------------------------------------ what a card holds
export const DIVERSITY: Record<NonNullable<AssistantCard["diversity"]>["level"], { label: string; tone: Tone }> = {
  new: { label: "New mechanism", tone: "info" }, known_mechanism: { label: "This mechanism was tested before", tone: "warn" }, tested_variant: { label: "A variant of rules that were tested already", tone: "warn" },
  not_checked: { label: "Not checked", tone: "neutral" },
};
export const CAMPAIGN_ACTION: Record<string, string> = { pause: "Pause the campaign", resume: "Resume the campaign", cancel: "Stop the campaign for good", recovery: "Repeat the technically failed runs" };
export const STAGE: Record<string, string> = { development: "Development", robustness: "Robustness" };

// ------------------------------------------------------------------------------------------ recommendations and reviews
export const CATEGORY: Record<AssistantRecommendation["category"], string> = { system: "System@area", trading: "Trading analysis", strategy: "Strategy", research: "Research" };
export const PRIORITY: Record<AssistantRecommendation["priority"], { label: string; tone: Tone }> = { high: { label: "High priority", tone: "info" }, medium: { label: "Medium priority", tone: "neutral" }, low: { label: "Low priority", tone: "neutral" } };
export const CERTAINTY: Record<AssistantRecommendation["cause"]["certainty"], string> = { confirmed: "Confirmed", suspected: "Suspected", unknown: "Unknown" };
export const UNCERTAINTY: Record<AssistantRecommendation["uncertainty"], string> = { low: "Low@uncertainty", medium: "Medium@uncertainty", high: "High@uncertainty", insufficient_evidence: "Not enough evidence" };
export const EFFORT: Record<AssistantRecommendation["effort"], string> = { small: "Small", medium: "Medium@effort", large: "Large" };
export const SOURCE_KIND: Record<AssistantRecommendation["sources"][number]["kind"], string> = { tool: "Platform data", knowledge: "Study or decision", campaign: "Campaign", strategy: "Strategy", task: "Task" };
export const OUTCOME: Record<AssistantOutcome, { label: string; tone: Tone }> = {
  worked: { label: "It worked", tone: "ok" }, did_not_work: { label: "It did not work", tone: "neutral" }, undetermined: { label: "Undetermined", tone: "warn" }, not_tested: { label: "Not tested", tone: "neutral" },
};

export const MESSAGE_STATUS: Partial<Record<AssistantMessage["status"], string>> = {
  cancelled: "Stopped by you. The answer is not complete.", failed: "This answer failed.", limited: "Interrupted: the usage limit was reached.",
};
export const TURN_END: Partial<Record<AssistantTurnStatus, string>> = {
  cancelled: MESSAGE_STATUS.cancelled!, failed: MESSAGE_STATUS.failed!, limited: MESSAGE_STATUS.limited!, timeout: "Stopped: the time limit of one answer was reached.",
};
/** Only what stands out: a tool that was read is just named. */
export const TOOL_STATE: Partial<Record<"started" | "finished" | "refused", string>> = { started: "reading", refused: "refused by the server" };

export const METHOD: Record<string, string> = { claude_code_subscription: "Claude Code subscription", mcp_client: "Claude client over MCP", anthropic_api: "Anthropic API (paid)" };
export const REASONING: Record<string, string> = { low: "Low", medium: "Medium", high: "High", xhigh: "Very high" };
export const LANGUAGE: Record<string, string> = { dashboard: "Follow dashboard language", en: "English", sq: "Albanian" };
export const SCOPE: Record<string, string> = { page_and_modules: "Current page + authorized modules", none: "No page context" };
/** The same scope after the page's name, in the panel. */
export const SCOPE_SHORT: Record<string, string> = { page_and_modules: "authorized modules" };
export const CHOICE: Record<string, string> = { off: "Off", allowed: "Allowed", approval: "Operator approval", blocked: "Blocked" };
export const PERMISSION: Record<string, string> = {
  system: "System and diagnostics", trading: "Trading analysis (PAPER results)", record: "Research record: studies, strategies, lessons", drafts: "Strategy drafts",
  recommendations: "Recommendations and change proposals", research: "Registration and historical tests", paper: "PAPER candidates",
};
export const PROFILE: Record<AssistantProfile, { label: string; hint: string }> = {
  observer: { label: "Observer", hint: "Reads and recommends. No draft, no test." },
  research: { label: "Research & Development", hint: "Also writes drafts. A registration or a test needs your approval." },
  operator: { label: "System Operator", hint: "Also prepares PAPER candidates for your decision." },
  custom: { label: "Custom", hint: "Your own choice of the permissions below." },
};
export const CHECK: Record<string, string> = { server_switch: "Server switch", connection: "Connection to Claude", tools: "Tools", paid_api: "Paid API use" };
export const CHECK_CODE: Record<string, string> = { on: "on", off: "off", ...REASON };

/** The two commands of the official sign-in. They run on the server, never from this page. */
export const SIGN_IN = "docker exec -it techi-assistant claude auth login";
export const SIGN_OUT = "docker exec -it techi-assistant claude auth logout";
export const PLAN: Record<string, string> = { pro: "Claude Pro", max: "Claude Max", ultra: "Claude Ultra", team: "Claude Team", enterprise: "Claude Enterprise" };

/** A place in this dashboard; anything else the server might send is not made a link. */
export const inside = (to: string | null | undefined): string | null => (to && /^\/(?![/\\])/.test(to) ? to : null);

/** The names of the fields of a card and of recorded parameters; a name that is not here is shown as the record writes it. */
export const FIELD_NAME: Record<string, string> = {
  instrument: "Instrument", timeframe: "Timeframe", style: "Style", mechanism: "Mechanism", template: "Template", strategy_id: "Strategy", version: "Version", name: "Name", note: "Note", proposal: "Proposal",
  hypothesis: "Hypothesis", indicators: "Indicators", entries: "Entries", exits: "Exits", filters: "Filters", risk: "Risk", risk_per_trade: "Risk per trade", max_positions: "Max positions",
  max_trades_per_day: "Trades a day at most", max_daily_loss: "Daily loss at most", cooldown_bars: "Pause after a trade (bars)", stop_loss_atr: "Stop loss (× ATR)", take_profit_atr: "Take profit (× ATR)",
  max_bars: "Time limit (bars)", trailing: "Trailing stop", atr: "ATR indicator", kind: "Kind", period: "Period", source: "Source", exclude_current: "Without the current bar", side: "Side", limits: "Limits",
  max_backtests: "Backtests at most", max_duration_hours: "Hours at most", campaign: "Campaign", action: "Action", strategies: "Strategies", scenarios: "Scenarios", cost_profile: "Cost profile",
  draft_id: "Draft", version_id: "Version id", page: "Page", reason: "Reason", development: "Development", robustness: "Robustness", dataset: "Dataset",
  subtrahend: "Minus", clock: "Clock", at: "At", band: "Band", k: "Band width (k)", start: "From@clock", end: "Until@clock", level: "Level", direction: "Direction", feature: "Market state", within: "Within (bars)",
  once_per: "Once per", stop_level: "Stop at the level of", take_profit_r: "Take profit (R)", at_time: "Exit at", time: "Time", min_stop_distance: "Smallest stop distance (price)", max_stop_distance: "Largest stop distance",
  trailing_atr: "Trailing stop (ATR)", multiple: "Multiple", activation_atr: "Starts after (× ATR)", breakeven: "Stop to the entry price", trigger_atr: "After (× ATR)", offset_atr: "Distance (× ATR)",
  exit_when: "Exit when", session_exit: "Exit outside the session", rollover: "Daily break", rule: "Rule", before_break_minutes: "Minutes before the break", after_open_minutes: "Minutes after the opening",
  weekend_close_buffer_minutes: "Minutes before the weekend", spread_gate: "Spread limit", time_window: "Entry hours", daily_loss_basis: "The daily loss counts", on_daily_loss: "At the daily loss limit", same_variant: "Versions with the same variant",
};

/** What the audit said about a recommendation or about one of its claims. */
export const VERDICT: Record<AssistantExamined["verdict"], { label: string; tone: Tone }> = {
  confirmed: { label: "Confirmed@claim", tone: "ok" }, partly_confirmed: { label: "Partly right", tone: "warn" }, not_confirmed: { label: "Not confirmed@claim", tone: "neutral" },
};
/** How far the work is. None of these says that the advice was right. */
export const EXAMINED_STAGE: Record<AssistantExamined["stage"], { label: string; tone: Tone }> = {
  reviewed: { label: "Examined", tone: "neutral" }, waiting_for_operator: { label: "Waits for you", tone: "warn" }, implemented: { label: "Written, not installed", tone: "neutral" },
  measuring: { label: "Being measured", tone: "info" }, measured: { label: "Measured, your decision", tone: "warn" },
};
/** What stopped a signal or a call, in plain words; a word that is not here is shown as the record writes it. */
export const CAUSE: Record<string, string> = {
  overload: "Overload", stream_unsettled: "Unsettled stream", pass_seconds_commit: "slow pass, writing to the database", pass_seconds_own_work: "slow pass, own work",
  pass_seconds_waiting: "slow pass, waiting", between_passes: "long gap between passes", not_recorded: "Not recorded", first_connection: "first connection", new_stream: "new stream",
  reconnected: "reconnected", lost: "ticks lost", disconnected: "disconnected", spending_cap: "monthly spending cap", no_credit: "credit used up", cut_off: "answer cut off",
  no_content: "empty answer", declined: "declined by the provider", invalid_schema: "answer with a missing or wrong field", invalid_json: "unreadable answer", timeout: "timeout",
  rate_limit: "rate limit", auth: "key refused", invalid_request: "request refused", not_found: "model not found", provider_unavailable: "provider unavailable", network: "network error",
  other: "other error",
};
