// Trading charts (CH-2): the read model of GET /charts/{intraday|scalping}. One PAPER portfolio per view, never mixed.
// An unknown number is null (shown as a dash, never zero). Nothing here reaches a broker.
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import { useRefresh } from "./hooks";
import type { MarketSource } from "./types";

export type ChartPortfolio = "intraday" | "scalping";
export type ChartEvidence = "reliable" | "inconclusive" | "administrative" | "recorded" | "unknown";

/** The market source that priced a position or signal, as recorded: ``terminal_id`` is null when it is not known (never guessed). */
export type ChartSource = Omit<MarketSource, "terminal_id"> & { terminal_id: string | null };

export interface ChartPosition {
  id: string; experiment_id: string | null; strategy: string; side: "BUY" | "SELL"; status: "reserved" | "open" | "closed"; volume: number | null;
  opened_at: string | null; closed_at: string | null; expires_at: string | null; held_seconds: number | null;
  entry_price: number | null; exit_price: number | null; stop_loss: number | null; take_profit: number | null; close_reason: string | null;
  net: number | null; net_r: number | null; evidence: ChartEvidence | null; notes: string[]; source: ChartSource;
}
export interface ChartSignal { at: string; side: "BUY" | "SELL"; strategy: string | null; accepted: boolean; code: string | null; source: ChartSource }
export interface HaltState { mode: "halt_new" | "flatten"; reason: string; engaged_at: string }
/** What stops Intraday PAPER now: its own switch and the global one, each apart. */
export interface IntradayHalt { halted: boolean; own: HaltState | null; global: HaltState | null }
export interface TradeChartView {
  /** Intraday only (Scalping's stops are in its own ledger); absent from a server older than this page. */
  halt?: IntradayHalt | null;
  portfolio: ChartPortfolio; data_origin: string; instrument: string; as_of: string; notice: string;
  status: "running" | "stopped" | "halted" | "off"; status_reason: string | null; currency: string | null; source: MarketSource;
  positions: ChartPosition[]; signals: ChartSignal[]; blockers: string[];
  account: {
    initial_balance: number | null; balance: number | null; equity: number | null; realized: number | null; closed: number | null;
    /** Scalping: the current experiment's results by evidence class, never added up (``realized`` is then null). */
    experiment_id: string | null; results: { evidence: ChartEvidence; closed: number; net: number }[];
    drawdown: { current: number | null; current_share: number | null; max: number | null; max_share: number | null };
  };
}

/** One portfolio's chart read, about every 5 s while the page is visible (the query key holds the portfolio: the views never share it). */
export const useTradeChart = (portfolio: ChartPortfolio, everyMs = 5000) =>
  useQuery({ queryKey: ["charts", portfolio], queryFn: () => api.tradeChart(portfolio), refetchInterval: Math.max(everyMs, Math.min(useRefresh(), 5000)) });
