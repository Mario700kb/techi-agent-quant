# Phase 3.5 — Crypto PAPER trading and AI analysis on Binance data

- Status: **implemented 2026-11-22** on branch `techi/binance-3-4` (after 3.4a); deploy only with
  the operator's approval. Builds on [PHASE_3_4_BINANCE_PLAN](PHASE_3_4_BINANCE_PLAN.md).
- Scope: the operator asked to analyse BTC/ETH with the AI agents and follow PAPER trades for a
  few days. This brings the planned 3.5 (crypto paper) forward together with the minimal part
  of 3.6 (analysis of Binance symbols). Nothing reaches an exchange or a broker.

## Operator decisions (2026-11-22)

| Question | Decision |
|---|---|
| SELL signals on Spot | **Long only.** A BUY opens a position; a SELL closes an open BUY of that symbol or opens nothing (Binance Spot has no short selling). |
| Ledger | **Separate crypto PAPER ledger**, 10,000 USDT, with its own risk state (1 % per trade at the stop, 3 % daily loss, 3 % open risk, drawdown). MT5 PAPER is unaffected and vice versa. |
| How analyses start | **Manual and scheduled.** "New analysis" and the analysis schedule offer BTCUSDT / ETHUSDT while the Binance feed runs; every existing gate stays (server ceiling, panel switch, account daily limits, `max_runs_per_day`, one run at a time). |

## How it works

1. **Market data.** For a Binance symbol, `AnalysisService.market_context` builds the snapshot
   from the feed: 50 closed candles of the chosen timeframe, the forming candle (from closed M1
   candles and the live bid), the last M5 candles, the live bid/ask, levels and `stop_units`
   (1 pip = 0.01 USDT for BTCUSDT/ETHUSDT). Same gates as MT5: a FRESH quote and current
   candles, otherwise the run is refused before any provider call. Provenance `source:
   binance`, origin `market`.
2. **What the models are told.** `market` (Binance Spot, public data, 24/7), `trading_rules`
   (long only; meaning of BUY and SELL; no leverage; fee 0.1 % per side; minimum order value;
   quantity step) and the crypto PAPER `account` (balance, free cash, open positions).
3. **Fusion and risk.** Unchanged (quorum of 2, regime gate, risk guards); every guard reads the
   crypto ledger (`risk_state(engine="binance_spot")`).
4. **Opening** (`signal_paper.open_from_signal(engine="binance_spot")`): entry at the ask, stop
   and target from the signal, every MT5 check (ATR, current bars, minimum stop distance,
   structure stop, reward/risk >= 1 after costs, at most 1 % at the stop). Spot additions:
   - the reward/risk counts both fees (2 × 0.1 % of the entry per coin);
   - **no leverage**: the quantity never costs more than the free cash (balance minus open
     positions, fee included). With a stop closer than about 1 % of the price the cash, not the
     1 %, is the limit, so the risk at the stop is then below 1 % (`capped_by_cash`);
   - at least Binance's minimum order value (5 USDT), quantity floored to the lot step.
5. **Closing.** The PAPER tick checks the crypto ledger every 2 s on fresh Binance quotes: stop
   loss, take profit, time limit; a SELL signal closes the open BUY. The result is net of both
   fees (`details.fees`). Open positions are shown marked to the bid, net of both fees.
6. **Records.** `signal_paper_trades.engine` (migration 0008). Crypto quotes are written to
   `market_snapshots` every 10 s (source `binance`, origin `market`) for the equity curve.

## API and dashboard

- `GET /api/v1/paper/signals?engine=binance_spot` — the crypto ledger (`engine`, `currency:
  USDT`); without the parameter, the MT5 ledger as before.
- `GET /api/v1/analysis/config` lists the Binance symbols while the feed runs; the schedule
  accepts them.
- Trading terminal → Binance · crypto: AI signal markers and PAPER entry/SL/TP on the chart, and
  the "Crypto paper trading" card (balance, P&L after fees, positions).

## Rollback

Schema 0008 adds one column. `maq-api db downgrade --to 0007` **deletes the crypto PAPER rows**
first (an older build would read them as MT5 paper trades), then drops the column; `--to 0006`
also drops the Binance market-data tables. MT5 PAPER rows are kept. Take the pre-deploy backup.

## Tests

`packages/maq-api/tests/test_crypto_paper.py`: sizing at 1 %, the cash cap, no short, a SELL
closing the BUY net of fees, TP/SL from Binance quotes, the minimum order value, fees in the
reward/risk, separate ledgers and routes, evaluate per ledger, the 0008 downgrade, and a full
research run on BTCUSDT (fake agents, fake Binance) opening a position on the crypto ledger.
