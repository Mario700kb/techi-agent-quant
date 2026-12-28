// The words of the AI Assistant for the codes the server sends. An unknown code is shown as the server wrote it.
import { ApiError } from "../../api/client";
import type { AssistantBlock, AssistantConnection, AssistantKind, AssistantMessage, AssistantTask, AssistantTurnStatus } from "../../api/types";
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

export const KIND: Record<AssistantKind, { label: string; hint: string }> = {
  general: { label: "General", hint: "May read live and PAPER results." },
  research: { label: "Research", hint: "May create drafts and propose backtests, and never sees results of the protected period." },
};

/** First questions, only as a help to begin: a click writes them into the message field. */
export const EXAMPLES: Record<AssistantKind, string[]> = {
  general: ["Why did Scalping lose today?", "What waits for my approval?", "Are both terminals connected?"],
  research: ["Which ideas were tested already?", "Prepare a draft for a Scalping strategy on M5."],
};
/** The title a conversation has until its first message (the server's word). */
export const NEW_CHAT = "New chat";

export const TASK_KIND: Record<AssistantTask["kind"], string> = {
  backtest: "Historical backtest", strategy_registration: "Strategy registration", paper_candidate: "PAPER candidate",
  configuration_change: "Configuration change", job_cancel: "Withdrawal of a job",
};
export const TASK_STATUS: Record<AssistantTask["status"], { label: string; tone: Tone }> = {
  awaiting_approval: { label: "Your approval is needed", tone: "warn" }, running: { label: "Running", tone: "info" }, done: { label: "Done", tone: "ok" },
  failed: { label: "Failed", tone: "bad" }, rejected: { label: "Rejected", tone: "neutral" }, expired: { label: "Expired", tone: "neutral" }, cancelled: { label: "Cancelled", tone: "neutral" },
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
  monitoring: "System monitoring and read-only reports", drafts: "Strategy drafts and code proposals", research: "Historical backtest and Shadow", paper: "PAPER activation and configuration",
};
export const CHECK: Record<string, string> = { server_switch: "Server switch", connection: "Connection to Claude", tools: "Tools", paid_api: "Paid API use" };
export const CHECK_CODE: Record<string, string> = { on: "on", off: "off", ...REASON };

/** The two commands of the official sign-in. They run on the server, never from this page. */
export const SIGN_IN = "docker exec -it techi-assistant claude auth login";
export const SIGN_OUT = "docker exec -it techi-assistant claude auth logout";
export const PLAN: Record<string, string> = { pro: "Claude Pro", max: "Claude Max", ultra: "Claude Ultra", team: "Claude Team", enterprise: "Claude Enterprise" };

/** A place in this dashboard; anything else the server might send is not made a link. */
export const inside = (to: string | null | undefined): string | null => (to && /^\/(?![/\\])/.test(to) ? to : null);
