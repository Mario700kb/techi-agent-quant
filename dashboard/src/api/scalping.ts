// Scalping Experimental PAPER (v03.26.0): the read model of GET /scalping and the four operator writes.
// A virtual XAUUSD engine on its own USD 10,000 account. Nothing here reaches a broker; an unknown value is null, never zero.
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { MarketStatusView } from "./types";

export const SCALPING_REFRESH_MS = 2_500;

export type ScalpStatus = "off" | "running" | "stopped" | "halted";
export type Evidence = "reliable" | "inconclusive" | "administrative";

export interface ScalpGate { key: string; label: string; ok: boolean; note: string }
export interface ScalpPosition {
  id: string; experiment_id: string; strategy: string; side: "BUY" | "SELL"; status: "reserved" | "open" | "closed" | "cancelled"; slot: number;
  volume: number; risk_money: number | null; reward_risk: number; reserved_at: string | null; opened_at: string | null; expires_at: string | null;
  closed_at: string | null; entry_price: number | null; stop_loss: number | null; take_profit: number | null; exit_price: number | null;
  close_reason: string | null; entry_quote_age: number | null; max_gap_seconds: number | null; observations: number | null;
  held_seconds: number | null; net: number | null; evidence: Evidence | null; notes: string[];
  modelled_costs: { commission: number; slippage: number; spread: number } | null;
}
export interface ScalpConfigValues { [field: string]: number }
export interface ScalpBound { min: number | null; max: number; default: number }
interface Spread { n: number; p50: number | null; p95: number | null; p99: number | null }
/** MT-4: the live tick stream of the scalping terminal as the server sees it. No price. */
export interface TickStreamView {
  terminal_id: string; connected: boolean; problem: string | null; ticks: number; reconnections: number; longest_outage_s: number | null; losses: Record<string, number>;
  hour: { ticks: number; losses: number; gateway_to_decision_ms: Spread; broker_to_api_ms: Spread; collection_interval_ms: Partial<Spread>; audit: { minutes?: number; expected?: number; missing?: number } };
}
export interface ScalpingView {
  /** "ticks": the experiment is judged on every tick (protocol 3). Absent in an older server: polled quotes. */
  transport?: "ticks" | "polled";
  tick_stream?: TickStreamView | null;
  /** OD-66: the market of the engine's own terminal, and the rule that replaces the protocol's holiday clause. Absent in an older server. */
  market?: MarketStatusView | null; market_policy?: { key: string; sha256: string; body: Record<string, unknown> } | null;
  data_origin: string; notice: string; server_allowed: boolean; status: ScalpStatus | string; status_reason: string | null; status_at: string | null;
  closing_all: boolean; problem: string | null; blockers: string[]; last_tick_at: string | null; eligible: boolean; gates: ScalpGate[];
  /** ``source``: the terminal and account the engine reads; absent in an older server. */
  quote: { bid: number | null; ask: number | null; spread: number | null; age_seconds: number | null; freshness: string; usable: boolean; max_age_seconds: number;
    source?: { terminal_id: string | null; broker_server?: string | null; account_login_masked?: string | null } | null };
  account: { initial_balance: number; balance: number | null; equity: number | null; unproven_gain: number | null; margin_used: number | null };
  risk: {
    positions: number; max_positions: number; open_risk: number | null; reserved_risk: number | null; aggregate_limit: number | null; day: string;
    day_baseline: number | null; day_loss: number | null; day_limit: number | null; day_remaining: number | null; breaker_at: string | null;
  };
  today: { opened: number; closed: number; net: number | null };
  active: ScalpPosition[]; recent: ScalpPosition[];
  results: Array<{ experiment_id: string; evidence: Evidence | null; reason: string | null; n: number; net: number | null; commission: number | null }>;
  refusals_24h: Record<string, number>; last_duplicate_at: string | null;
  decisions: Array<{ at: string; event: string; code: string | null; strategy?: string | null; side?: string | null }>;
  /** The saved values are those of the NEXT activation; ``active`` is the configuration a running experiment keeps. */
  config: {
    values: ScalpConfigValues; sha256: string; bounds: Record<string, ScalpBound>; version: number; stored: boolean;
    active?: { experiment: string; values: ScalpConfigValues; sha256: string } | null;
    history?: ScalpConfigVersion[];
  };
  experiment: { id: string; activated_at: string | null; config: ScalpConfigValues; config_sha256: string; protocol_sha256: string; trading_days: number } | null;
  protocol: { key: string; sha256: string; body: Record<string, unknown> };
  reauth_expires_at: string | null;
}

export interface ScalpActivation {
  password: string; code: string; protocol_sha256: string; config_sha256: string; data_use_reference: string;
  data_use_confirmed: true; virtual_only_confirmed: true;
}

/** The panel's one read, about every 2.5 s while the page is visible (the monitor polls the gateway about every 2 s). */
export const useScalping = (everyMs = SCALPING_REFRESH_MS) => useQuery({ queryKey: ["scalping"], queryFn: api.scalping, refetchInterval: everyMs });

export interface ScalpConfigVersion {
  version: number; status: string; sha256: string; note: string | null; created_at: string | null; created_by: string | null;
  changes: Array<{ field: string; old: unknown; new: unknown }>;
  /** The experiments that ran with this configuration. */
  experiments: Array<string | number>;
}

