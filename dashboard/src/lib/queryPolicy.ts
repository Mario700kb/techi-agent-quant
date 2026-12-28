import type { Query, QueryKey } from "@tanstack/react-query";

/**
 * Polling policy (overnight perf audit 2026-12-09). ONE table of the dashboard's polling rules for
 * heavy or settling resources, applied by the query client (lib/queryClient.ts) AFTER the caller's
 * options, so a page cannot poll these faster than the rule allows. Every other query keeps its own
 * options. Measured by src/test/pollingBudget.test.tsx.
 *
 * Global rules (createQueryClient): no interval fetch while the document is hidden
 * (refetchIntervalInBackground false), and the change stream (api/hooks.ts useLiveUpdates) refetches
 * nothing while hidden; the window-focus refetch catches up when the operator returns.
 */

/** Campaign states the research worker never leaves on its own (maq_api.research.campaigns.TERMINAL). */
export const TERMINAL_CAMPAIGN_STATES: ReadonlySet<string> = new Set(["cancelled", "completed", "stopped_limit"]);

/** A running campaign changes through the worker (no change-stream tick): poll it, but not faster than this. */
export const ACTIVE_CAMPAIGN_MIN_MS = 30_000;
/** The campaign list with nothing running changes only by operator writes (they tick the stream) and by the
 * worker's automatic lifecycle (a recovery created after a campaign finished): a slow safety refresh. */
export const IDLE_CAMPAIGN_LIST_MS = 120_000;
/** /research/learning takes 40 s and more of the process that also runs the trading engines (production, 2026-12-21): never polled, and read only
 * when the operator asks for it (lib/learning.tsx). The dossier runs the same accounting. */
export const LEARNING_STALE_MS = 60 * 60_000;
/** The version list (~3 s) and the router status (~2.7 s) change by operator writes and campaigns only. */
export const REGISTRY_MS = 10 * 60_000;
export const ROUTER_MS = 5 * 60_000;
/** The list of EA portfolios (~0.9 s); an opened portfolio keeps its own faster read. */
export const EA_LIST_MS = 30_000;

/** The evidence of the Controls page changes with an analysis (a few an hour) or a scheduled host run: read again after five minutes, never on a tick. */
export const EVIDENCE_MS = 5 * 60_000;

type Interval = number | false | undefined;
type IntervalOption = Interval | ((query: Query) => Interval);

interface Rule {
  /** Replace the caller's interval with this function of (the caller's interval, the query). */
  interval?: (base: Interval, query: Query) => Interval;
  /** At least this stale time. */
  minStaleTime?: number;
  /** false: the change stream's "data changed" tick does not refetch it (it is refreshed by explicit
   * invalidation after writes, on mount and on window focus once stale). */
  live?: boolean;
}

const atLeast = (base: Interval, floor: number): Interval => (base ? Math.max(base, floor) : base);

function campaignStatuses(data: unknown): string[] {
  const rows = (data as { campaigns?: Array<{ status?: unknown }> } | undefined)?.campaigns;
  return Array.isArray(rows) ? rows.map((r) => String(r?.status ?? "")) : [];
}

const EVIDENCE: Rule = { interval: (base) => atLeast(base, EVIDENCE_MS), minStaleTime: EVIDENCE_MS, live: false };

export const POLICY: Readonly<Record<string, Rule>> = {
  "research-learning": { interval: () => false, minStaleTime: LEARNING_STALE_MS, live: false },
  "factory-manager": { interval: (base) => atLeast(base, REGISTRY_MS), minStaleTime: REGISTRY_MS },
  router: { interval: (base) => atLeast(base, ROUTER_MS), minStaleTime: ROUTER_MS },
  ea: { interval: (base, query) => (query.queryKey.length === 1 ? atLeast(base, EA_LIST_MS) : base) },
  // The assistant keeps its own rhythm (its state every 60 s, 15 s while its panel is open) and is renewed after its own writes.
  assistant: { live: false },
  scorecard: EVIDENCE,
  "ai-diagnostics": EVIDENCE,
  "decision-statistics": EVIDENCE,
  "fusion2-agents": EVIDENCE,
  "ai-replay": EVIDENCE,
  "ai-cost-optimization": EVIDENCE,
  "ai-malformed": EVIDENCE,
  "ai-experiments": EVIDENCE,
  "research-inputs": { minStaleTime: REGISTRY_MS },
  // F14: the strategy page's dossier runs the same trial accounting over all returns: never polled, fresh for 5 minutes.
  "research-dossier": { interval: () => false, minStaleTime: LEARNING_STALE_MS, live: false },
  // The list: 30 s while a campaign runs, 2 min otherwise (operator writes refresh it at once).
  "research-campaigns": {
    interval: (base, query) => {
      const statuses = campaignStatuses(query.state.data);
      return statuses.includes("running") ? atLeast(base, ACTIVE_CAMPAIGN_MIN_MS) : atLeast(base, IDLE_CAMPAIGN_LIST_MS);
    },
  },
  // One campaign: a terminal campaign is never polled; an active one at most every 30 s.
  "research-campaign": {
    interval: (base, query) => {
      const status = (query.state.data as { status?: unknown } | undefined)?.status;
      return typeof status === "string" && TERMINAL_CAMPAIGN_STATES.has(status) ? false : atLeast(base, ACTIVE_CAMPAIGN_MIN_MS);
    },
  },
};

export function ruleFor(key: QueryKey): Rule | undefined {
  return POLICY[String(key[0])];
}

/** Does the change stream's "data changed" tick refetch this query? */
export function followsLiveUpdates(key: QueryKey): boolean {
  return ruleFor(key)?.live !== false;
}

/** Apply the policy to already-defaulted query options (pure; called once per defaulting). */
export function applyQueryPolicy<T extends { queryKey: QueryKey; refetchInterval?: unknown; staleTime?: unknown }>(options: T): T {
  const rule = ruleFor(options.queryKey);
  if (!rule) return options;
  const out = { ...options };
  if (rule.interval) {
    const caller = options.refetchInterval as IntervalOption;
    const interval = rule.interval;
    out.refetchInterval = (query: Query) => interval(typeof caller === "function" ? caller(query) : caller, query);
  }
  if (rule.minStaleTime !== undefined) {
    const stale = typeof options.staleTime === "number" ? options.staleTime : 0;
    out.staleTime = Math.max(stale, rule.minStaleTime);
  }
  return out;
}

// ------------------------------------------------------------------------------------------ change-stream domains
/**
 * P1-07: the change stream names what changed (`domains`: the API path segments of the writes, "*" for anything
 * else). A data change refetches only the queries of those domains, plus the summaries and logs every write can move.
 * A domain this table does not know, "*", or a server without the field refetches everything (as before).
 * Prefixes match the start of the query key's first element.
 */
export const DOMAIN_QUERY_PREFIXES: Readonly<Record<string, readonly string[]>> = {
  research: ["research-", "factory-", "exploratory-paper", "ai-costs", "config-versions"],
  factory: ["factory-", "research-", "exploratory-paper", "router", "ea", "paper-demo-ledger", "config-versions"],
  ea: ["ea", "paper-demo-ledger", "factory-manager", "factory-promotion", "terminal", "router"],
  scheduler: ["scheduler", "analysis-schedule"],
  assistant: [], // a chat message changes no page: without this entry every message would refetch everything
  router: ["router", "terminal", "factory-manager", "factory-promotion"],
  terminals: ["terminal", "broker", "mt5-accounts", "positions", "deals", "paper-demo-ledger", "ea", "risk", "gateway-diagnostics",
    "symbol-diagnostics", "router"],
};
/** Refetched on every data change: views that summarise or log any write. */
export const ALWAYS_LIVE: readonly string[] = ["overview", "health", "runtime", "control-state", "operator-actions", "events",
  "engine-events", "host-health"];

/** Does a data change in these domains refetch this query? */
export function affectedByDomains(key: QueryKey, domains: readonly string[] | undefined): boolean {
  if (!domains || domains.length === 0) return true; // an older server, or a tick without detail: everything
  if (domains.some((d) => !(d in DOMAIN_QUERY_PREFIXES))) return true; // "*" or a domain without a rule
  const root = String(key[0]);
  if (ALWAYS_LIVE.includes(root)) return true;
  return domains.some((d) => DOMAIN_QUERY_PREFIXES[d]!.some((prefix) => root.startsWith(prefix)));
}

