import { useInfiniteQuery, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { usePreferences } from "../lib/preferences";
import { affectedByDomains, EVIDENCE_MS, followsLiveUpdates, REGISTRY_MS } from "../lib/queryPolicy";
import { API_BASE, aiConfig, aiRegistry, api, assistantApi, eaApi, managerApi, mt5Config, routerApi, schedulerApi } from "./client";
import type { AssistantTaskPage, LiveTicksView, LiveTickView, ManagerFilters, RunFilters, SignalFilters } from "./types";

/** Polling interval from the operator's preferences (ms). */
export function useRefresh(): number {
  return usePreferences().refresh_seconds * 1000;
}

export const useOverview = () => useQuery({ queryKey: ["overview"], queryFn: api.overview, refetchInterval: useRefresh() });
export const useControlState = () => useQuery({
  queryKey: ["control-state"], queryFn: api.controlState, refetchInterval: useRefresh(),
});
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: useRefresh() });
export const useAgents = () => useQuery({ queryKey: ["agents"], queryFn: api.agents, refetchInterval: useRefresh() });
export const useAgent = (id: string | undefined) =>
  useQuery({ queryKey: ["agent", id], queryFn: () => api.agent(id!), enabled: Boolean(id) });
export const useRuns = (params: RunFilters) =>
  useQuery({ queryKey: ["runs", params], queryFn: () => api.runs(params), refetchInterval: useRefresh() });
export const useRun = (id: string | undefined) =>
  useQuery({ queryKey: ["run", id], queryFn: () => api.run(id!), enabled: Boolean(id) });
export const useSignals = (filters: SignalFilters, enabled = true) =>
  useQuery({ queryKey: ["signals", filters], queryFn: () => api.signals(filters), refetchInterval: useRefresh(), enabled });
export const useSignal = (id: string | undefined) =>
  useQuery({ queryKey: ["signal", id], queryFn: () => api.signal(id!), enabled: Boolean(id) });
export const useFusion = (instrument?: string) =>
  useQuery({ queryKey: ["fusion", instrument], queryFn: () => api.fusion({ instrument, limit: 30 }), refetchInterval: useRefresh() });
export const useAnalysedInstruments = () =>
  useQuery({ queryKey: ["analysed-instruments"], queryFn: api.analysedInstruments, staleTime: 60_000 });
export const useRisk = () => useQuery({ queryKey: ["risk"], queryFn: api.risk, refetchInterval: useRefresh() });
export const useBroker = () => useQuery({ queryKey: ["broker"], queryFn: api.broker, refetchInterval: useRefresh() });
export const useMarket = () => useQuery({ queryKey: ["market"], queryFn: api.market, refetchInterval: useRefresh() });
/** Whether the market is open and its quote current, for a page without live prices: every 30 s, not with every poll of the broker link (2 s). */
export const useMarketState = () => useQuery({ queryKey: ["market-state"], queryFn: api.market, refetchInterval: 30_000 });
export const useMarketHistory = (instrument: string | undefined) =>
  useQuery({
    queryKey: ["market-history", instrument],
    queryFn: () => api.marketHistory(instrument!),
    enabled: Boolean(instrument),
    refetchInterval: useRefresh(),
  });
/** Completed OHLC bars (read-only, through the gateway). Bars change at most once per period. */
export const useBars = (instrument: string | undefined, timeframe = "M15", count = 200, refetchMs = 30_000, terminal?: string, enabled = true) =>
  useQuery({
    queryKey: ["bars", instrument, timeframe, count, terminal ?? "primary"], // the terminal is part of the key: two terminals never share bars
    queryFn: () => api.bars(instrument!, timeframe, count, terminal),
    enabled: Boolean(instrument) && enabled,
    refetchInterval: refetchMs,
  });
/** Live quotes for the charts: read from the terminal about once a second while the page is visible. */
export const useLiveTicks = (intervalMs = 1000, terminal?: string, enabled = true) =>
  useQuery({
    queryKey: ["live-ticks", terminal ?? "primary"],
    queryFn: () => api.ticks(terminal),
    enabled,
    refetchInterval: intervalMs,
    refetchIntervalInBackground: false,
    staleTime: 0,
  });
/** Where the latest quotes were read from (terminal, server, login, account type); absent in an older API. */
export const useLiveSource = (terminal?: string) => useLiveTicks(1000, terminal).data?.source;
/** An answer older than this says nothing about now: the requests fail or the page was in the background. */
export const TICK_TTL_MS = 10_000;
/** The kept tick, but never "fresh" once the last successful answer is old (React Query keeps the data when a request fails). */
export function useExpiring(tick: LiveTickView | undefined, answeredAt: number): LiveTickView | undefined {
  const [, beat] = useState(0);
  const late = Date.now() - answeredAt;
  useEffect(() => {
    if (!tick) return;
    const id = setTimeout(() => beat((n) => n + 1), late < TICK_TTL_MS ? TICK_TTL_MS - late + 50 : 15_000);
    return () => clearTimeout(id);
  });
  if (!tick || late <= TICK_TTL_MS) return tick;
  return { ...tick, freshness: tick.available ? "stale" : tick.freshness, age_seconds: tick.age_seconds === null ? null : tick.age_seconds + late / 1000 };
}
export const useLiveTick = (instrument: string | undefined, terminal?: string, enabled = true) => {
  const ticks = useLiveTicks(1000, terminal, enabled);
  return useExpiring(ticks.data?.ticks.find((t) => t.instrument === instrument), ticks.dataUpdatedAt);
};
/** Phase 3.4: Binance public market data. The feed reads Binance every 2 s; these follow it. */
export const useCryptoInstruments = () =>
  useQuery({ queryKey: ["crypto-instruments"], queryFn: api.cryptoInstruments, refetchInterval: 2000, refetchIntervalInBackground: false });
export const useCryptoBars = (symbol: string | undefined, timeframe = "M15", count = 200, refetchMs = 15_000) =>
  useQuery({
    queryKey: ["crypto-bars", symbol, timeframe, count],
    queryFn: () => api.cryptoBars(symbol!, timeframe, count),
    enabled: Boolean(symbol),
    refetchInterval: refetchMs,
  });
export const useCryptoTicks = (intervalMs = 1000) =>
  useQuery({ queryKey: ["crypto-ticks"], queryFn: api.cryptoTicks, refetchInterval: intervalMs, refetchIntervalInBackground: false, staleTime: 0 });
export const useCryptoTick = (symbol: string | undefined) => {
  const ticks = useCryptoTicks();
  return useExpiring(ticks.data?.ticks.find((t) => t.instrument === symbol), ticks.dataUpdatedAt);
};
export const useCryptoHealth = (refetchMs = 5000) =>
  useQuery({ queryKey: ["crypto-health"], queryFn: api.cryptoHealth, refetchInterval: refetchMs });
export const usePositions = () => useQuery({ queryKey: ["positions"], queryFn: api.positions, refetchInterval: useRefresh() });
export const useDeals = () => useQuery({ queryKey: ["deals"], queryFn: api.deals, refetchInterval: useRefresh() });
export const useSignalPaper = () => useQuery({ queryKey: ["signal-paper"], queryFn: () => api.signalPaper(), refetchInterval: useRefresh() });
/** Phase 3.5: the separate crypto PAPER ledger (Binance Spot rules, USDT). */
export const useCryptoPaper = (ledger: "binance_spot" | "binance_rule" | "binance_veto" = "binance_spot", everyMs = 5000) =>
  useQuery({ queryKey: ["signal-paper", ledger], queryFn: () => api.signalPaper(ledger), refetchInterval: everyMs });
/** Crypto plan phase 2: the trend ensemble's daily decision and the three ledgers. */
/** Estimated AI spend (tokens x list price per model). */
/** Strategy Factory SF-1 (research only). */
export const useFactoryStrategies = () => useQuery({ queryKey: ["factory-strategies"], queryFn: api.factoryStrategies });
export const useFactoryResearch = () => useQuery({ queryKey: ["factory-research"], queryFn: api.factoryResearch, refetchInterval: 60_000 });
export const useFactoryLab = () => useQuery({ queryKey: ["factory-lab"], queryFn: api.factoryLab });
export const useFactoryCostModels = () => useQuery({ queryKey: ["factory-cost-models"], queryFn: api.factoryCostModels });
export const useFactoryVersion = (id: string | null) =>
  useQuery({ queryKey: ["factory-version", id], queryFn: () => api.factoryVersion(id!), enabled: id !== null });
export const useFactoryCostProfile = (instrument: string) =>
  useQuery({ queryKey: ["factory-cost-profile", instrument], queryFn: () => api.factoryCostProfile(instrument), refetchInterval: 60_000 });
export const useFactoryCostProfiles = (instrument: string) =>
  useQuery({ queryKey: ["factory-cost-profiles", instrument], queryFn: () => api.factoryCostProfiles(instrument) });
export const useAiCosts = () => useQuery({ queryKey: ["ai-costs"], queryFn: api.aiCosts, refetchInterval: 60_000 });
export const useCryptoStrategy = () => useQuery({ queryKey: ["crypto-strategy"], queryFn: api.cryptoStrategy, refetchInterval: 15_000 });
export const usePaper = () => useQuery({ queryKey: ["paper"], queryFn: api.paper, refetchInterval: useRefresh() });
export const useEvents = (params: { category?: string; severity?: string; limit?: number }) =>
  useQuery({ queryKey: ["events", params], queryFn: () => api.events(params), refetchInterval: useRefresh() });
export const useEngineEvents = () =>
  useQuery({ queryKey: ["engine-events"], queryFn: () => api.engineEvents({ limit: 50 }), refetchInterval: useRefresh() });
export const useRuntime = () => useQuery({ queryKey: ["runtime"], queryFn: api.runtime, refetchInterval: useRefresh() });
export const useSettings = () => useQuery({ queryKey: ["settings"], queryFn: api.settings });
export const useAnalysedTimeframes = () =>
  useQuery({ queryKey: ["analysed-timeframes"], queryFn: api.analysedTimeframes, staleTime: 60_000 });
export const useSpecs = () => useQuery({ queryKey: ["specs"], queryFn: api.specs, refetchInterval: 60_000 });
export const useAnalysisConfig = () =>
  useQuery({ queryKey: ["analysis-config"], queryFn: api.analysisConfig, refetchInterval: useRefresh() });
/** While a run is active, refresh every 2 s to show per-agent progress. */
export const useAnalysisRequests = (active = false) =>
  useQuery({ queryKey: ["analysis-requests"], queryFn: () => api.analysisRequests(25), refetchInterval: active ? 2000 : useRefresh() });

export const useAnalysisSchedule = (profile?: "binance_spot") =>
  useQuery({ queryKey: ["analysis-schedule", profile ?? "mt5"], queryFn: () => aiConfig.schedule(profile), refetchInterval: useRefresh() });
export const useAiProviders = () => useQuery({ queryKey: ["ai-providers"], queryFn: aiConfig.providers, staleTime: 60_000 });
export const useMt5Accounts = () => useQuery({ queryKey: ["mt5-accounts"], queryFn: mt5Config.accounts, refetchInterval: useRefresh() });
/** Strategy Router (P4): read-only status of the single MT5 gateway's assignments. */
export const useScheduler = () => useQuery({ queryKey: ["scheduler"], queryFn: schedulerApi.view, refetchInterval: useRefresh() });
export const useHoldAnalytics = (days: number) =>
  useQuery({ queryKey: ["scheduler-hold", days], queryFn: () => schedulerApi.holdAnalytics(days), refetchInterval: 60_000 });
export const useStrategyRouter = () => useQuery({ queryKey: ["router"], queryFn: ({ signal }) => oneByOne(routerApi.status, signal), refetchInterval: useRefresh() });
export const useAiAccounts = () => useQuery({ queryKey: ["ai-accounts"], queryFn: aiConfig.accounts, refetchInterval: useRefresh() });

/** v03.5.0: AI Models, AI Profiles, Configuration history (configuration: no fast polling). */
export const useAiModels = () => useQuery({ queryKey: ["ai-models"], queryFn: aiRegistry.models, refetchInterval: 60_000 });
export const useAiProfiles = () => useQuery({ queryKey: ["ai-profiles"], queryFn: aiRegistry.profiles, refetchInterval: 60_000 });
export const useConfigKinds = () => useQuery({ queryKey: ["config-versions"], queryFn: aiRegistry.kinds, refetchInterval: 60_000 });
export const useConfigHistory = (kind: string | null, key: string | null) =>
  useQuery({ queryKey: ["config-versions", kind, key], queryFn: () => aiRegistry.history(kind!, key!), enabled: Boolean(kind && key) });
export const useConfigDiff = (kind: string | null, key: string | null, a: number | null, b: number | null) =>
  useQuery({ queryKey: ["config-versions", kind, key, "diff", a, b], queryFn: () => aiRegistry.diff(kind!, key!, a!, b!),
    enabled: Boolean(kind && key && a && b && a !== b) });
export const useResearchExport = (key: string | null) =>
  useQuery({ queryKey: ["ai-models", key, "research-entry"], queryFn: () => aiRegistry.researchEntry(key!), enabled: Boolean(key) });

export type LiveState = "live" | "polling";

/** Queries that show the broker link; they follow its 2 s poll (the "market" counter). "crypto-health" is not
 * one of them since 2026-12-09: the Binance pill asks for 10 s (the crypto page for 5 s) and the shared market
 * counter moved it every 2 s on every page (measured: 29 reads/min instead of 6, pollingBudget.test.tsx). */
const MARKET_KEYS = new Set(["broker", "market", "positions", "deals", "overview", "crypto-instruments"]);

export const isMarketQuery = (key: readonly unknown[]) => MARKET_KEYS.has(String(key[0]));

/** What a stream tick asks for: "all" when the data changed, "market" after a broker poll only. */
export function refetchFor(last: number | null, lastMarket: number | null, tick: { version: number; market?: number }): "all" | "market" | null {
  if (last !== null && tick.version !== last) return "all";
  if (lastMarket !== null && tick.market !== undefined && tick.market !== lastMarket) return "market";
  return null;
}

/** The stream refetches only while the operator can see the page; the window-focus refetch catches up. */
export const documentVisible = (): boolean => typeof document === "undefined" || document.visibilityState !== "hidden";

/** MT-4: the latest live tick of the scalping terminal, on the stream that is open anyway (at most five a second). */
export interface LivePrice {
  terminal: string; instrument: string; bid: number; ask: number; time: string; age_seconds: number; source: NonNullable<LiveTicksView["source"]>;
}
/** The kept answer with this price in it. Unchanged when it belongs to another source, instrument or an earlier moment: it is never mixed in. */
export function withLivePrice(old: LiveTicksView | undefined, price: LivePrice): LiveTicksView | undefined {
  const kept = old?.ticks.find((t) => t.instrument === price.instrument);
  const same = old?.source && old.source.terminal_id === price.terminal && old.source.broker_server === price.source.broker_server
    && old.source.account_login_masked === price.source.account_login_masked;
  if (!old || !kept || !same || !kept.available || (kept.freshness !== undefined && kept.freshness !== "fresh") || (kept.time !== null && Date.parse(price.time) <= Date.parse(kept.time))) return old;
  const tick = { ...kept, bid: price.bid, ask: price.ask, time: price.time, age_seconds: price.age_seconds };
  return { ...old, ticks: old.ticks.map((t) => (t === kept ? tick : t)) };
}

/**
 * Server-sent events from /api/v1/stream: when the data changes the queries of the changed domains are refetched
 * (all of them when the tick names no known domain; never the heavy ones the polling policy exempts,
 * lib/queryPolicy.ts); when only the broker link was polled,
 * only the broker views are. Nothing is refetched while the document is hidden. Without the stream
 * the dashboard keeps polling on its interval.
 */
export function useLiveUpdates(): LiveState {
  const client = useQueryClient();
  const [state, setState] = useState<LiveState>("polling");
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(`${API_BASE}/stream?interval=2&prices=true`);
    let last: number | null = null;
    let lastMarket: number | null = null;
    source.addEventListener("tick", (event) => {
      setState("live");
      try {
        const data = JSON.parse((event as MessageEvent<string>).data) as { version: number; market?: number; domains?: string[] };
        const what = documentVisible() ? refetchFor(last, lastMarket, data) : null; // hidden: focus refetch catches up
        // the data changed: refetch what the changed domains can move (P1-07; everything when unknown)
        if (what === "all") {
          const domains = Array.isArray(data.domains) ? data.domains : undefined;
          // a broker poll in the same tick still refetches the broker views, whatever the domains
          const marketMoved = lastMarket !== null && data.market !== undefined && data.market !== lastMarket;
          void client.invalidateQueries({ predicate: (query) => (followsLiveUpdates(query.queryKey) && affectedByDomains(query.queryKey, domains))
            || (marketMoved && isMarketQuery(query.queryKey)) });
        }
        // a broker-link poll: refetch only the broker views, not every query on the page
        else if (what === "market") void client.invalidateQueries({ predicate: (query) => isMarketQuery(query.queryKey) });
        last = data.version;
        if (data.market !== undefined) lastMarket = data.market;
      } catch {
        /* ignore a malformed tick */
      }
    });
    source.addEventListener("price", (event) => {
      if (!documentVisible()) return;
      try {
        const price = JSON.parse((event as MessageEvent<string>).data) as LivePrice;
        if (typeof price.terminal !== "string" || typeof price.bid !== "number" || !price.source) return;
        const key = ["live-ticks", price.terminal], old = client.getQueryData<LiveTicksView>(key), next = withLivePrice(old, price);
        if (next !== old) client.setQueryData(key, next); // every write restarts the timer of the base read: only a price that was taken may do that
      } catch {
        /* ignore a malformed price */
      }
    });
    source.onerror = () => setState("polling");
    return () => source.close();
  }, [client]);
  return state;
}

export function isLoadingFirst(query: UseQueryResult<unknown>): boolean {
  return query.isPending && !query.isError;
}

// v03.5.0 Strategy Manager (read only; the writes go through useReauth)
// Some reads cost the server seconds of the process that also runs the trading engines (production, 2026-12-21: several at once filled its database
// pool). They run one after another, are kept for ten minutes, and one that still waits when the page is left is never sent.
const HANGS_MS = 30_000;
let turn: Promise<void> = Promise.resolve();
export function oneByOne<T>(read: () => Promise<T>, signal?: AbortSignal): Promise<T> {
  let release!: () => void;
  const before = turn;
  turn = new Promise<void>((done) => { release = done; });
  return before.then(async () => {
    // counted from the moment this read starts: one that hangs gives its place away, and a long queue never makes two run together
    const timer = setTimeout(release, HANGS_MS);
    try {
      if (signal?.aborted) throw new DOMException("the page was left", "AbortError");
      return await read();
    } finally {
      clearTimeout(timer);
      release();
    }
  });
}
export const useManagerList = (filters: ManagerFilters, enabled = true) =>
  useQuery({ queryKey: ["factory-manager", filters], queryFn: ({ signal }) => oneByOne(() => managerApi.list(filters), signal), enabled, refetchInterval: REGISTRY_MS, placeholderData: (prev) => prev });
/** One campaign's record. A finished one does not change by itself, so it is read once. */
export const campaignRecord = (key: string, active: boolean) => ({
  queryKey: ["research-campaign", key], queryFn: ({ signal }: { signal: AbortSignal }) => oneByOne(() => api.researchCampaign(key), signal), staleTime: active ? 60_000 : Infinity, gcTime: 3_600_000,
});
export const useManagerVersion = (id: string | null) =>
  useQuery({ queryKey: ["factory-manager-version", id], queryFn: () => managerApi.version(id!), enabled: Boolean(id) });
export const useManagerCompare = (ids: string[]) =>
  useQuery({ queryKey: ["factory-manager-compare", ids], queryFn: () => managerApi.compare(ids), enabled: ids.length >= 2 && ids.length <= 4 });
/** v03.5.1: the promotion chain of one version and the operator approvals (read only). */
export const usePromotion = (id: string | null) =>
  useQuery({ queryKey: ["factory-promotion", id], queryFn: () => managerApi.promotion(id!), enabled: Boolean(id) });
export const useApprovals = (status: "pending" | "decided" | "all") =>
  useQuery({ queryKey: ["factory-approvals", status], queryFn: () => managerApi.approvals(status), refetchInterval: 60_000 });
/** Trading Control Center (v03.5.0): EA portfolios; telemetry is imported by the server every few seconds. */
export const useEaOverview = (everyMs = 5000) => useQuery({ queryKey: ["ea"], queryFn: eaApi.overview, refetchInterval: Math.max(everyMs, Math.min(useRefresh(), 5000)) });
export const useEaPortfolio = (id: string | null) =>
  useQuery({ queryKey: ["ea", "portfolio", id], queryFn: () => eaApi.portfolio(id!), enabled: Boolean(id), refetchInterval: Math.min(useRefresh(), 5000) });
export const useEaTrades = (id: string | null) =>
  useQuery({ queryKey: ["ea", "trades", id], queryFn: () => eaApi.trades(id!), enabled: Boolean(id), refetchInterval: useRefresh() });
export const useEaEquity = (id: string | null) =>
  useQuery({ queryKey: ["ea", "equity", id], queryFn: () => eaApi.equity(id!), enabled: Boolean(id), refetchInterval: useRefresh() });

/** The recorded OD-07 measurement, a small file the api hands on. ``enabled``: while its section is on the screen; back on it, an old answer is read again. */
export const useScorecard = (enabled: boolean) => useQuery({ queryKey: ["scorecard"], queryFn: api.scorecard, refetchInterval: EVIDENCE_MS, enabled });
/** ``since``: a UTC date, or undefined for everything. Sections that ask for the same date share one read. */
export const useAiDiagnostics = (since: string | undefined) =>
  useQuery({ queryKey: ["ai-diagnostics", since ?? "all"], queryFn: ({ signal }) => oneByOne(() => api.aiDiagnostics(since), signal), refetchInterval: EVIDENCE_MS });

/** Is the element on the screen? Without the browser's observer it counts as seen. */
export function useOnScreen<T extends HTMLElement>(): [(el: T | null) => void, boolean] {
  const [el, ref] = useState<T | null>(null);
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (!el || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => setSeen(entries.at(-1)!.isIntersecting));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [ref, seen];
}

// The global AI Assistant. Every page reads its small state; the rest is read only while the panel or its settings page shows it.
export const ASSISTANT_CLOSED_MS = 60_000;
export const ASSISTANT_OPEN_MS = 15_000;
export const useAssistantState = (open: boolean, enabled = true) =>
  useQuery({ queryKey: ["assistant", "state"], queryFn: assistantApi.state, enabled, refetchInterval: open ? ASSISTANT_OPEN_MS : ASSISTANT_CLOSED_MS });
export const useAssistantSettings = () => useQuery({ queryKey: ["assistant", "settings"], queryFn: assistantApi.settings });
export const useAssistantTools = (enabled: boolean) => useQuery({ queryKey: ["assistant", "tools"], queryFn: assistantApi.tools, staleTime: Infinity, enabled });
export const useAssistantAudit = () => useQuery({ queryKey: ["assistant", "audit"], queryFn: assistantApi.audit });
export const useAssistantConversations = () => useQuery({ queryKey: ["assistant", "conversations"], queryFn: assistantApi.conversations });
export const useAssistantConversation = (id: string | null) =>
  useQuery({ queryKey: ["assistant", "conversation", id], queryFn: () => assistantApi.conversation(id!), enabled: id !== null });
/** Prepared and running work: a running job is looked at once a minute (its progress comes with it), everything else changes with the counts of the state. */
export const useAssistantTasks = () => useQuery({
  queryKey: ["assistant", "tasks", "work"], queryFn: () => assistantApi.tasks("work"),
  refetchInterval: (query) => (query.state.data?.tasks.some((task) => task.state === "running" || task.state === "approved") ? 60_000 : false),
});
/** Recommendations and reviews of a session: read only while their section is open or a chat names one, never on an interval. */
export const useAssistantRecommendations = (enabled = true) => useQuery({ queryKey: ["assistant", "tasks", "recommendations"], queryFn: () => assistantApi.tasks("recommendations"), enabled });
/** What comes after the first page, on demand. The key holds where that page ends: when it moves, nothing is left out between the two. */
export function useOlderAssistantTasks(group: "work" | "recommendations", first: AssistantTaskPage | undefined) {
  const [asked, setAsked] = useState(false);
  const before = first?.more ? first.tasks.at(-1)?.created_at : undefined;
  const query = useInfiniteQuery({
    queryKey: ["assistant", "tasks", group, "older", before ?? null], enabled: asked && before !== undefined, initialPageParam: before,
    queryFn: ({ pageParam }) => assistantApi.tasks(group, pageParam), getNextPageParam: (page) => (page.more ? page.tasks.at(-1)?.created_at : undefined),
  });
  return {
    tasks: query.data?.pages.flatMap((page) => page.tasks) ?? [], more: before !== undefined && (!query.data || query.hasNextPage), loading: query.isFetching, error: query.error,
    load: () => { if (!asked) setAsked(true); else if (query.data) void query.fetchNextPage(); else void query.refetch(); },
  };
}
/** One task that is on no list that was read (an older one). Its key is its own: a change of the lists does not read it again, a decision on it does. */
export const useAssistantTask = (id: string, enabled: boolean) => useQuery({ queryKey: ["assistant", "task", id], staleTime: 300_000, queryFn: () => assistantApi.task(id), enabled });
