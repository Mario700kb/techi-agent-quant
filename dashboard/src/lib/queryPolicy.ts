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
/** /research/learning takes ~8 s on the server: never polled, fresh for 5 minutes. */
export const LEARNING_STALE_MS = 5 * 60_000;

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

export const POLICY: Readonly<Record<string, Rule>> = {
  "research-learning": { interval: () => false, minStaleTime: LEARNING_STALE_MS, live: false },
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
