// OD-66: whether gold is open for trading on one terminal, why not, and from when an entry is possible again. The server decides
// (services/market_status); this only words it. An unknown time is not shown, never guessed.
import type { MarketStatusView } from "../api/types";
import { T, useT } from "../lib/i18n";
import { cx, Timestamp } from "./ui";

const WORD: Record<string, [string, string]> = {
  open: ["MARKET OPEN", "text-emerald-400"], closed: ["MARKET CLOSED", "text-ink"], session_break: ["SESSION BREAK", "text-ink"],
  stream_unsettled: ["STREAM UNSETTLED", "text-amber-400"], stale_quotes: ["STALE QUOTES", "text-amber-400"], unknown: ["MARKET STATUS UNKNOWN", "text-amber-400"],
};
/** Every reason of the server, also those that stop an entry while the market is open. */
export const MARKET_REASON: Record<string, string> = {
  weekend: "Weekend", daily_break: "The broker's daily break", holiday_closed: "Holiday: closed by the broker's published hours", early_close: "Holiday: the broker's published early close has passed",
  holiday_no_quotes: "Holiday: no quote for 5 minutes", instrument_not_tradable: "The terminal does not let XAUUSD be traded",
  market_status_unknown: "The terminal has not confirmed in the last 3 minutes that XAUUSD can be traded", no_connection: "No live connection to the terminal",
  clock_ahead: "The quote's time is ahead of the server", no_quote: "No quote received", quotes_old: "No new quote", ticks_too_sparse: "Too few ticks in the last minute",
  stream_unsettled: "The tick stream changed or was interrupted in the last 5 minutes", market_closed: "The broker's market is closed",
  reopen_guard: "Within the first hour after the market reopened", close_guard: "The market closes before the holding time and its margin end",
  early_close_unknown: "Holiday without published hours: no entry around a possible early close",
};

export function MarketState({ m }: { m: MarketStatusView }) {
  const t = useT();
  const [word, tone] = WORD[m.state] ?? WORD.unknown!;
  const early = m.state === "open" && m.published === "early_close" ? m.closes_at : null;
  const at = m.state === "open" ? early : m.reopens_at;
  return (
    <span data-market={m.state} className="inline-flex flex-wrap items-baseline gap-x-2">
      <strong className={cx("font-semibold", tone)}>{t(word)}</strong>
      {m.reason && <span>{t(MARKET_REASON[m.reason] ?? m.reason)}</span>}
      {!m.reason && m.holiday && <span className="text-ink-3"><T>Holiday, the market trades</T></span>}
      {at && <span className="text-ink-3">{t(early ? "closes" : m.basis === "expected" ? "expected to open" : "opens")} <Timestamp iso={at} relative={false} /></span>}
      {m.entries_from && <span className="text-ink-3">{t("entries from")} <Timestamp iso={m.entries_from} relative={false} /></span>}
    </span>
  );
}
