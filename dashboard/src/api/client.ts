// Typed client for the TECHI Agent Quant API (/api/v1).
//
// Phase 1: read-only. The only writes are display preferences and a local-file ingest;
// there is intentionally no function here that could place, close or modify an order.

import type {
  AgentDetail,
  AgentView,
  BrokerView,
  DealsView,
  EngineEvents,
  EventView,
  FusionView,
  Health,
  IngestResult,
  MarketView,
  Overview,
  Page,
  PaperView,
  PositionsView,
  Preferences,
  RiskOverview,
  RunDetail,
  RunSummary,
  SettingsView,
  SignalFilters,
  SignalView,
  SnapshotView,
} from "./types";

export const API_BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly path: string,
    readonly detail: unknown,
  ) {
    super(`API ${status} on ${path}`);
    this.name = "ApiError";
  }
}

type Params = Record<string, string | number | boolean | undefined | null>;

export function buildQuery(params: Params = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

async function request<T>(method: "GET" | "PUT" | "POST", path: string, params?: Params, body?: unknown): Promise<T> {
  const url = `${API_BASE}${path}${buildQuery(params)}`;
  const response = await fetch(url, {
    method,
    headers: body === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = await response.json();
    } catch {
      detail = await response.text().catch(() => null);
    }
    throw new ApiError(response.status, path, detail);
  }
  return (await response.json()) as T;
}

const get = <T>(path: string, params?: Params) => request<T>("GET", path, params);

export const api = {
  overview: () => get<Overview>("/overview"),
  health: () => get<Health>("/health"),
  agents: () => get<AgentView[]>("/agents"),
  agent: (id: string) => get<AgentDetail>(`/agents/${encodeURIComponent(id)}`),
  runs: (params: { instrument?: string; status?: string; limit?: number; offset?: number } = {}) =>
    get<Page<RunSummary>>("/analysis-runs", params),
  run: (id: string) => get<RunDetail>(`/analysis-runs/${encodeURIComponent(id)}`),
  fusion: (params: { instrument?: string; limit?: number } = {}) => get<FusionView[]>("/fusion-decisions", params),
  signals: (filters: SignalFilters = {}) => get<Page<SignalView>>("/signals", { ...filters }),
  signal: (id: string) => get<SignalView>(`/signals/${encodeURIComponent(id)}`),
  analysedInstruments: () => get<string[]>("/instruments/analysed"),
  risk: () => get<RiskOverview>("/risk"),
  broker: () => get<BrokerView>("/broker"),
  market: () => get<MarketView>("/market"),
  marketHistory: (instrument: string, limit = 300) =>
    get<SnapshotView[]>(`/market/${encodeURIComponent(instrument)}/history`, { limit }),
  positions: () => get<PositionsView>("/trading/positions"),
  deals: () => get<DealsView>("/trading/deals"),
  paper: () => get<PaperView>("/paper"),
  events: (params: { category?: string; severity?: string; limit?: number } = {}) => get<EventView[]>("/events", params),
  engineEvents: (params: { kind?: string; limit?: number } = {}) => get<EngineEvents>("/events/engine", params),
  settings: () => get<SettingsView>("/settings"),
  updatePreferences: (update: Partial<Preferences>) => request<Preferences>("PUT", "/settings/preferences", undefined, update),
  ingest: () => request<IngestResult>("POST", "/ingest"),
};

export type Api = typeof api;
