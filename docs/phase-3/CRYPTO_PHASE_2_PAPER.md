# Crypto plan — phase 2: paper trading with three ledgers

- Status: **implemented 2026-11-22** (operator: "vazhdo me fazen 2"), branch `techi/binance-3-4`;
  deploy only with the operator's approval. Schema 0009.
- Builds on phase 0 (separate engine) and phase 1 (backtest, mixed result).

## What runs

Three crypto PAPER ledgers on the same Binance prices, the same days and the same costs:

| Ledger | Decides | Entry | Exit |
|---|---|---|---|
| `binance_rule` | the trend ensemble alone | when at least 6 of the 12 pre-declared D1 rules are long (once per closed daily candle, 00:00 UTC) | when fewer than 6 are long (`signal`), or at the stop |
| `binance_veto` | the same ensemble, the AI agents may object | after one paid D1 analysis marked `veto`: 3+ of 4 votes against (anything but BUY) block the entry, 2 halve it | same as the rule ledger (the agents never block an exit) |
| `binance_spot` | AI-first (unchanged since 3.5) | manual or scheduled analyses | SL / TP / time limit / SELL |

Sizing on both trend ledgers: 1 % of the ledger at the stop (both fees included), stop
`2 x ATR(20)` daily below the entry, at most 50 % of the ledger per coin, never more than the free
cash, Binance's minimum order and lot step, 0.1 % fee per side plus 3 bps slippage on the entry
and the rule exit. No take profit and no time limit (the rule exits). After a stop the rule must
go flat and long again before a new entry (as in the backtest). The crypto risk profile applies
per ledger (open risk 2 %, daily loss 3 %); the crypto kill switch stops new entries.

The live decision uses `maq_markets.backtest.ensemble.replay`, the same code as the backtest
(`EnsembleRule`), so every decision can be replayed on the same candles. Veto runs never open the
AI-first ledger. Settings: `config/engines/binance_spot.yaml` → `strategy`.

## Expectations from phase 1 (information only; the ensemble was not a declared variant)

| Coin, system sizing | In-sample CAGR / Sharpe / max DD | Hold-out 2024-2026 CAGR / Sharpe / max DD | 90-day return p05 / p50 / p95 |
|---|---|---|---|
| BTCUSDT | 17.8 % / 1.20 / -14.6 % | 2.2 % / 0.38 / -7.7 % | -2.8 % / 0.0 % / +26.1 % |
| ETHUSDT | 9.4 % / 0.90 / -11.8 % | 3.2 % / 0.48 / -7.4 % | -2.6 % / 0.0 % / +11.3 % |

About 10 trades per coin and year; long roughly half the time; small positions (10-17 % of the
ledger while long). On 2026-11-22 both coins were FLAT (1 of 12 rules long).

## Phase 2 go / no-go (from the plan)

- At least **3 months** of paper trading.
- No unhandled error, missed decision or ledger mismatch (events `crypto_strategy_decision`,
  `paper_trade_opened`, `paper_trade_closed`, `crypto_veto_blocked`).
- Live decisions match a replay of the backtest engine on the same daily candles.
- Drawdown within the risk limits; 90-day results within the p05-p95 band above.
- The comparison of the three ledgers (rule vs veto vs AI-first) is read only after the period.

## Tests

`packages/maq-api/tests/test_crypto_phase2.py` (entries, allowed / halved / blocked veto, rule
exits with fees, kill switch, reset after a stop, the strategy view) and
`packages/maq-markets/tests/test_backtest.py::test_the_ensemble_replay_matches_the_sequential_rule`.
