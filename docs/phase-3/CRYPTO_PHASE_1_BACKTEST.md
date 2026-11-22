# Crypto plan — phase 1: D1 backtest of trend rules (BTCUSDT, ETHUSDT)

- Status: **run once on 2026-11-22** (operator approved phases 0 and 1 the same day).
- Code: `packages/maq-markets/src/maq_markets/backtest/` (engine, rules, metrics; tests in
  `packages/maq-markets/tests/test_backtest.py`) and `scripts/crypto_backtest.py`.
- Data: Binance public daily klines (no key), 2017-08-17 to 2026-11-21, 3,383 candles per coin;
  one candle rejected by validation on each coin (2018-02-08, an exchange maintenance day that
  does not span a full day). The data and the full result tables stay outside the repository.

## Declared before any result was seen

| Item | Choice |
|---|---|
| Rules (12) | close above SMA 20 / 50 / 100 / 200; SMA crossovers 20/50 and 50/200; Donchian breakout 10 / 20 / 50 with exit below the channel middle; time-series momentum 10 / 30 / 90 days |
| Execution | signal on the daily close, fill at the next daily open |
| Costs | 0.10 % fee and 3 bps slippage per side |
| Sizing A ("full") | 100 % of equity while long, cash (USDT) otherwise |
| Sizing B ("risk", the system's rules) | 1 % of equity at a stop 2 x ATR(20) below the entry, at most 50 % of equity in one coin; stop checked on the daily low; after a stop the rule must reset before a new entry |
| Common start | 2018-03-07 (after the 200-day warm-up) for every strategy and benchmark |
| In-sample | 2018-03-07 to 2023-12-31 |
| Hold-out | 2024-01-01 to 2026-11-21, evaluated **once, for every variant** |
| Benchmarks | buy-and-hold; a portfolio with the same average exposure as each strategy (rebalanced monthly); monthly DCA |
| G1 | at least 2/3 of the variants have a smaller max drawdown than buy-and-hold, in-sample and in the hold-out |
| G2 | at least 2/3 of the variants have a higher Sharpe than their same-exposure portfolio, in-sample and in the hold-out |
| G3 | median hold-out Sharpe > 0 and at least half the median in-sample Sharpe (survives a 50 % haircut) |

## Results

Benchmarks (Sharpe from daily returns x sqrt(365)):

| Coin | Buy-and-hold in-sample CAGR / Sharpe / max DD | Buy-and-hold hold-out CAGR / Sharpe / max DD |
|---|---|---|
| BTCUSDT | 28.3 % / 0.71 / -76.6 % | 11.3 % / 0.46 / -53.0 % |
| ETHUSDT | 21.1 % / 0.67 / -89.8 % | -10.9 % / 0.16 / -67.6 % |

Criteria:

| Coin, sizing | G1 drawdown (IS / HO) | G2 vs same exposure (IS / HO) | G3 median Sharpe IS → HO | Best in-sample (deflated Sharpe, 12 trials) |
|---|---|---|---|---|
| BTC, full | 100 % / 100 % — PASS | 92 % / 58 % — **FAIL** | 0.91 → 0.56 — PASS | sma_50 (0.99) |
| BTC, risk | 100 % / 100 % — PASS | 92 % / 50 % — **FAIL** | 1.10 → 0.52 — **FAIL** (needed 0.55) | donchian_10 (1.00) |
| ETH, full | 100 % / 92 % — PASS | 92 % / 83 % — PASS | 0.95 → 0.46 — **FAIL** (needed 0.48) | donchian_10 (0.99) |
| ETH, risk | 100 % / 100 % — PASS | 67 % / 83 % — PASS | 0.82 → 0.56 — PASS | tsmom_10 (0.97) |

Sub-periods (median across the 12 variants):

| Period | BTC full return / max DD | BTC risk return / max DD | ETH full return / max DD | ETH risk return / max DD |
|---|---|---|---|---|
| 2018-2019 | +30 % / -40 % | +15 % / -10 % | -4 % / -50 % | +3 % / -6 % |
| 2020-2021 | +317 % / -37 % | +31 % / -11 % | +909 % / -48 % | +49 % / -10 % |
| 2022 (bear) | -37 % / -39 % (buy-and-hold -65 %) | -4 % / -4 % | -29 % / -41 % | -3 % / -4 % |
| 2023 | +64 % / -19 % | +14 % / -5 % | +27 % / -28 % | +5 % / -6 % |
| Hold-out 2024-2026 | +47 %, 10/12 positive | +11 %, 12/12 positive | +36 %, 10/12 positive | +10 %, 12/12 positive |

With the system's sizing the average exposure is only 4-12 % of equity (positions of 10-17 % of
equity about half of the time), so returns and drawdowns are small in absolute terms.

## Reading

1. **The drawdown benefit is robust**: every variant, both coins, both sizings, in-sample and
   hold-out (one ETH exception in the hold-out) had a smaller max drawdown than buy-and-hold.
   In 2022 the system-sized rules lost about 3-4 % while the coins fell 65-75 %.
2. **The risk-adjusted edge over simply holding less is not established for BTC**: in the
   hold-out only half of the BTC variants beat a portfolio with the same average exposure.
   For ETH 83 % did, in a hold-out where ETH itself lost money.
3. **Out-of-sample decay is about one half**, as the literature predicts (McLean & Pontiff:
   -26 % to -58 %); two of the four G3 checks missed the 50 % bar narrowly.
4. **The best in-sample variant changes with coin and sizing** (sma_50, donchian_10, tsmom_10):
   picking one is overfitting; the ensemble is the honest unit of evaluation.
5. Short lookbacks are the most fragile out-of-sample (donchian_20, tsmom_10 and cross_50_200
   on BTC fell to Sharpe 0.1-0.3 in the hold-out).

## Decision against the declared rule

By the criteria declared in advance, phase 1 is **mixed, not a clean GO**: ETH with the system's
sizing passed all three; BTC failed G2 in both sizings; two G3 checks missed narrowly. Following
the plan, no parameter is tuned on these results and the hold-out is now spent. The choice of
whether to continue to phase 2 (paper trading of the rule ensemble with LLM veto, three ledgers)
on the strength of the drawdown result alone is the operator's.

## Limits

About three crypto cycles (2018-2026) on one exchange; fills at the open with fixed slippage, no
partial fills; no taxes; the same-exposure benchmark is rebalanced monthly; ETH's 2024-2026
hold-out is a falling market, which favours long/flat rules; the deflated Sharpe uses the 12
declared trials (it would be lower counting earlier, undeclared ideas).
