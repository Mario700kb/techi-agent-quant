// The overview's cards of the second engine (2026-12-20): what Intraday PAPER has there, for Scalping Experimental PAPER and its terminal.
// Only what the server says: GET /scalping, the quotes and bars of `ea-scalping`, and that terminal's account. An unknown value is a dash, never
// zero and never primary's. Results of different evidence classes are counted apart, so there is no win rate here.
import { type ScalpingView } from "../api/scalping";
import { useTradeChart } from "../api/charts";

export const SCALPING_TERMINAL = "ea-scalping";
const INSTRUMENT = "XAUUSD";
/** "MT5 *****870 · ea-scalping", from what the server reports; null while unknown. */
export function sourceName(source: { terminal_id?: string | null; account_login_masked?: string | null } | null | undefined): string | null {
  if (!source?.terminal_id) return null;
  return `MT5 ${source.account_login_masked ? `${source.account_login_masked} · ` : ""}${source.terminal_id}`;
}

/** The virtual account over its recorded closes: points, marks and the closes themselves (none while the account is unknown). */
export function useScalpingEquity(view: ScalpingView | undefined) {
  const query = useTradeChart("scalping", 60_000);
  const chart = query.data;
  // the account's balance after each recorded close, back from the balance of now: every close moved it, whatever its evidence class
  const closes = (chart?.positions ?? []).filter((p) => p.status === "closed" && p.closed_at !== null && p.net !== null).sort((x, y) => x.closed_at!.localeCompare(y.closed_at!));
  const balance = view?.account.balance ?? null;
  let level = balance === null ? 0 : balance - closes.reduce((sum, p) => sum + p.net!, 0);
  const points = balance === null || !view || closes.length === 0 ? [] : [
    { ts: closes[0]!.opened_at ?? closes[0]!.closed_at!, balance: level, equity: level },
    ...closes.map((p) => { level += p.net!; return { ts: p.closed_at!, balance: level, equity: level }; }),
    { ts: new Date().toISOString(), balance, equity: view.account.equity ?? balance },
  ];
  let after = points[0]?.balance ?? 0;
  const marks = closes.map((p) => { after += p.net!; return { ts: p.closed_at!, profit: p.net!, reason: p.close_reason, instrument: INSTRUMENT, side: p.side, balance_after: after, counted: p.evidence === "reliable" }; });
  return { points, marks, closes, /** the closes were read; without them a sum is unknown, never zero */ read: query };
}

