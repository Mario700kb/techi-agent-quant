// The Intraday PAPER ledger at the current quote: the open positions valued from their own recorded sizing, else the server's last value.
import type { LiveTicksView, SignalPaperView } from "../api/types";

/** Unrealized P&L of an open PAPER position at the live quote, from its recorded sizing; null when unknown. */
export function liveProfit(p: SignalPaperView["open"][number], ticks: LiveTicksView | undefined): number | null {
  const t = ticks?.ticks.find((x) => x.instrument === p.instrument && x.available);
  const size = p.sizing;
  if (!t || t.bid === null || t.ask === null || !size?.tick_size || !size.tick_value_used) return null;
  const close = p.side === "BUY" ? t.bid : t.ask;
  return ((p.side === "BUY" ? 1 : -1) * (close - p.entry_price) / size.tick_size) * size.tick_value_used * p.volume;
}

export function useLiveBook(paper: SignalPaperView | undefined, ticks?: LiveTicksView) {
  if (!paper) return null;
  // a position nobody can value makes the whole unknown: it is never counted as zero
  const values = paper.open.map((p) => liveProfit(p, ticks) ?? p.profit);
  const open = values.some((v) => v === null || v === undefined) ? null : values.reduce<number>((s, v) => s + v!, 0);
  const curve = [...(paper.equity_curve ?? [])];
  if (curve.length && paper.open.length && open !== null) curve.push({ ts: new Date().toISOString(), balance: paper.balance, equity: paper.balance + open });
  return { open, equity: open === null ? null : paper.balance + open, curve };
}
