// One place that maps every API status value to a tone and a label (see docs/operations/dashboard.md).

export type Tone = "ok" | "warn" | "bad" | "info" | "neutral" | "accent";

interface StatusStyle {
  tone: Tone;
  label: string;
}

const STATES: Record<string, StatusStyle> = {
  // connection
  connected: { tone: "ok", label: "Connected" },
  disconnected: { tone: "bad", label: "Disconnected" },
  // the broker link is up but no monitored quote is current ("i vjetër" read as "old link")
  stale: { tone: "warn", label: "No fresh quotes" },
  error: { tone: "bad", label: "Error" },
  not_configured: { tone: "neutral", label: "Not configured" },
  // "rejected" doubles as the risk outcome; for the broker link it means a non-DEMO account
  available: { tone: "ok", label: "Available" },
  running: { tone: "info", label: "Running" },
  idle: { tone: "neutral", label: "Idle" },
  awaiting_confirmation: { tone: "warn", label: "Awaiting confirmation" },
  queued: { tone: "info", label: "Queued" },
  discarded: { tone: "neutral", label: "Discarded" },
  expired: { tone: "neutral", label: "Expired" },
  interrupted: { tone: "warn", label: "Interrupted" },
  pending: { tone: "neutral", label: "Pending" },
  done: { tone: "ok", label: "Done" },
  // service
  ok: { tone: "ok", label: "OK" },
  degraded: { tone: "warn", label: "Degraded" },
  down: { tone: "bad", label: "Down" },
  // agents
  timeout: { tone: "warn", label: "Timeout" },
  unavailable: { tone: "neutral", label: "Unavailable" },
  disabled: { tone: "neutral", label: "Disabled" },
  never_run: { tone: "info", label: "Never run" },
  // runs
  completed: { tone: "ok", label: "Completed" },
  partial: { tone: "warn", label: "Partial" },
  failed: { tone: "bad", label: "Failed" },
  // risk
  approved: { tone: "ok", label: "Approved" },
  rejected: { tone: "bad", label: "Rejected" },
  not_applicable: { tone: "neutral", label: "N/A (hold)" },
  enforced: { tone: "ok", label: "Enforced" },
  halted: { tone: "bad", label: "Halted" },
  enforcement_off: { tone: "bad", label: "Enforcement off" },
  unknown: { tone: "neutral", label: "Unknown" },
  // freshness
  fresh: { tone: "ok", label: "Fresh" },
  market_closed: { tone: "neutral", label: "Market closed" },
  // severities
  info: { tone: "info", label: "Info" },
  warning: { tone: "warn", label: "Warning" },
  critical: { tone: "bad", label: "Critical" },
};

export function statusStyle(state: string | null | undefined): StatusStyle {
  if (!state) return { tone: "neutral", label: "—" };
  return STATES[state] ?? { tone: "neutral", label: state.replace(/_/g, " ") };
}

const ORIGINS: Record<string, StatusStyle> = {
  demo: { tone: "info", label: "DEMO" },
  real: { tone: "bad", label: "REAL · READ-ONLY" },
  contest: { tone: "warn", label: "CONTEST" },
  paper: { tone: "accent", label: "PAPER" },
  synthetic: { tone: "warn", label: "SYNTHETIC" },
  fixture: { tone: "warn", label: "FIXTURE" },
  market: { tone: "info", label: "BINANCE · PUBLIC" },
  unknown: { tone: "neutral", label: "SOURCE UNKNOWN" },
  unavailable: { tone: "neutral", label: "UNAVAILABLE" },
};

export function originStyle(origin: string | null | undefined): StatusStyle {
  return ORIGINS[origin ?? "unavailable"] ?? { tone: "neutral", label: (origin ?? "").toUpperCase() };
}

export const TONE_CLASSES: Record<Tone, string> = {
  ok: "bg-emerald-500/12 text-emerald-600 ring-emerald-500/30 dark:text-emerald-400",
  warn: "bg-amber-500/12 text-amber-700 ring-amber-500/30 dark:text-amber-300",
  bad: "bg-rose-500/12 text-rose-700 ring-rose-500/30 dark:text-rose-300",
  info: "bg-sky-500/12 text-sky-700 ring-sky-500/30 dark:text-sky-300",
  accent: "bg-violet-500/12 text-violet-700 ring-violet-500/30 dark:text-violet-300",
  neutral: "bg-slate-500/12 text-ink-2 ring-slate-500/25",
};

export const DOT_CLASSES: Record<Tone, string> = {
  ok: "bg-emerald-500",
  warn: "bg-amber-400",
  bad: "bg-rose-500",
  info: "bg-sky-400",
  accent: "bg-violet-400",
  neutral: "bg-slate-500",
};

/** Provider readiness: "unverified" is never shown as success. */
const READINESS: Record<string, StatusStyle> = {
  yes: { tone: "ok", label: "Yes" },
  no: { tone: "bad", label: "No" },
  unverified: { tone: "warn", label: "Unverified" },
  not_checked: { tone: "neutral", label: "Not checked" },
  not_applicable: { tone: "neutral", label: "N/A" },
};

export function readinessStyle(state: string | null | undefined): StatusStyle {
  return READINESS[state ?? "not_checked"] ?? { tone: "neutral", label: state ?? "—" };
}

/** Quote freshness: only "fresh" is a current price. */
export const FRESHNESS: Record<string, StatusStyle> = {
  fresh: { tone: "ok", label: "FRESH" },
  stale: { tone: "warn", label: "STALE" },
  market_closed: { tone: "neutral", label: "MARKET CLOSED" },
  unavailable: { tone: "bad", label: "UNAVAILABLE" },
};
