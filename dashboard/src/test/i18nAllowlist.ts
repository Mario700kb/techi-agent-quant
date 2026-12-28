// Localization quality gate: text that is deliberately NOT translated (kept identical in Albanian).
// Add an entry here only for a technical term, a product name, a code/command or a trading term.

/** JSX text that may appear outside <T>: brand, trading/indicator terms, language names. */
export const RAW_TEXT_ALLOWED = new Set([
  "TECHI", "AGENT QUANT", "LEGACY_UNVERIFIED", "TECHI Agent Quant", "TECHI Quant", "USD", "Techi", "DEMO · PAPER · V3", "UTC", "SQ", "EN", "English", "Shqip",
  "EMA", "EMA 20", "EMA 50", "EMA 20 / 50", "AI", "B BUY", "S SELL", "H HOLD", "BUY", "SELL", "HOLD", "OK",
  // MT5 account types (broker names of the account type, also form values)
  "standard", "raw",
  "· SL", "· TP", "SL", "&nbsp;·", "EXPERIMENTAL", "NOT AI", "DEMO", // V3.1: price levels, a separator, and the mode tags (kitV31.Code translates its text itself)
]);

/** Code, commands, environment variables and CLI flags shown literally. */
export const RAW_CODE_PATTERN = /^(uv run |maq-api |maq |--[\w-]+$|auto$|MAQ_[A-Z_]+=|[A-Z_]{4,}=)/;

/** Strings that reach a translating path but are intentionally the same in every language. */
export const MISSING_KEY_ALLOWED = new Set([
  // The language switch names the target language in that language.
  "Switch the dashboard to English", "Kalo dashboard-in në shqip", "English", "Shqip", "Switch to English", "Kalo në shqip",
]);

/** Dictionary entries whose Albanian value is deliberately identical to the English key (technical/trading terms). */
export const SAME_IN_BOTH_ALLOWED = new Set([
  "Intraday, Scalping", "Crypto", "Stop loss (× ATR)", "Take profit (× ATR)", "Take profit (R)", "Trailing stop (ATR)", "Minus", "Backtest: {names}", // the assistant: engine names and trading terms
  "Intraday", "Broker DEMO", "ask {a} · spread {b} · {terminal}", "profit factor", "P&L USDT", "P&L USD", "EMA 20/50", // V3.1: trading terms as the design writes them
  "1M", "p95 {a} · p99 {b}", "Crypto PAPER", "Commit", // one month; the name of the third engine
  "Scalping S1", "scalping S0", "breakeven", // v03.24.0: names
  "Standard", "Raw Spread", "Intraday PAPER", "Scalping Experimental PAPER", // v03.26.0: the names of the two virtual engines
  // A5: profile codes and technical terms kept as written
  "DEPLOYMENT_PARITY", "RESEARCH", "Latch", "Span",
  // v03.9.9 (H6): provider token categories and technology names shown as the provider reports them
  "AI", "Python", "input", "output", "thinking", "cache",
  "Ask", "Bid", "Buy", "Dashboard", "Drawdown", "Equity", "FIXTURE", "Fixtures", "Fusion", "Gateway", "Hash", "Info",
  "PostgreSQL", "Kill switch", "MT5", "N/A", "OK", "SL / TP pips", "Spread", "Stop loss", "Take profit", "Timeframe", "Vol", "ok",
  "risk_config.yaml · enforcement.enabled", "take profit", "stop loss", "kill switch", "Backtest", "Trailing stop",
  "ID", "DEMO manual", "gateway", "Snapshot", "G2 > benchmark p95", "G4 DSR ≥ 0.95", "hold-out: v03.6",
  "Equity (OOS)", "Drawdown % (OOS)", "Slippage", "Swap", "Snapshot (host)", "SNAPSHOT {hash}", "Binance …",
  "M5 σ bps", "Spread p50", "ping {ms} ms", "spread", "slippage", "drawdown {pct}", "SIM", "REAL",
  "Spread: {v}.", "Slippage: {v}.",
  // v03.5: broker account type + versioned format ids
  "IC Raw (techi-cost-profile/2)", "IC Standard (techi-cost-profile/1)",
  "Draft", "TF", "Hold-out", "PAPER", "{action}: {name}",
  // v03.5.0 Trading Control Center: protocol terms
  "HEARTBEAT OK", "Heartbeat", "{action}: {id}",
  // v03.5.0 AI Profiles: trading-style names and a pure placeholder label
  "Live", "LIVE v{v}", "Scalping", "Swing", "{kind} · {key}",
  // v03.5.0 AI Scheduler: units and trading terms
  "{n} min", "HOLD %", "BUY / SELL / HOLD",
]);
