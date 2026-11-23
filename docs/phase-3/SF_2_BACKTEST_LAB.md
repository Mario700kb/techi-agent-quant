# SF-2 — Backtest lab (part a: data and evidence)

Date: 2026-11-23. Follows [SF-1](SF_1_FORMAT_REGISTRY.md). Research only: no PAPER, no DEMO
order, no LIVE. No backtest runs until every blocker of the version is cleared and the protocol
below is approved.

## SF-2a (this step)

| Part | Where | Notes |
| --- | --- | --- |
| Canonical indicators | `maq_api/factory/indicators.py` | EMA (SMA seed, warm-up 10 x n), Wilder RSI with its edge cases, ATR = mean of TR, SMA of a series, highest/lowest (optionally excluding the signal bar). Point in time: appending bars never changes an earlier value (tested) |
| MT5 export script | `tools/mt5/TechiFactoryExport.mq5` | A **script** (not an expert): no order, DEMO only, the login never written. Closed bars in broker server time, the bar spread in points, the terminal's iMA(20/50 EMA), iRSI(14), iATR(14), the symbol specification (swap included) and the server-minus-GMT offset at the export |
| Export reader | `maq_api/factory/mt5_export.py` | Format `techi-mt5-export/1`; quality report (duplicates, order, OHLC, gaps, spread), nothing filled or dropped |
| Dataset register | `factory_datasets` | id = SHA-256 of the file; the data stay in the file |
| Evidence | `maq_api/factory/evidence.py`, `factory_trials` (kinds `evidence_*`, hash chain) | C-01/02/03: canonical vs MT5 after the warm-up (EMA 0.01 USD/oz, RSI 0.1: approved; ATR: measured and documented). C-07: recent bar closes vs the bid/ask this system recorded (>= 95 % closer to the bid, >= 100 bars). C-18: the operator's commission with its named source + the swap from the export. C-16 stays open: the engine computes the point-in-time statistics per backtest (SF-2b) |
| Host command | `maq-api factory evidence-mt5 / broker-costs / status` | Reads the export on stdin; prints JSON; host only (never a web route) |
| UI | Strategy Factory → version | Recorded evidence shown per convention ("evidence PASS (trial n)") |

## What the operator does (after this build is deployed)

1. In an MT5 terminal logged in to the **same DEMO broker server** the system uses: copy
   `TechiFactoryExport.mq5` to `MQL5/Scripts`, compile it in MetaEditor, run it on any chart with
   `InpSymbol=XAUUSD`, `InpTimeframe=M5`, `InpFrom` as early as the broker's history allows,
   `InpTo` = the last closed trading day. The CSV appears in `MQL5/Files`.
2. Copy the CSV to the server and run (version id of v0.2):
   `sudo docker exec -i techi-api-1 maq-api factory evidence-mt5 --version ac32c7299ce004337311a13d5c6f3f8a889b77efacf6a79339de046fca077853 --operator <name> < techi_factory_XAUUSD_M5.csv`
3. The broker's commission per lot (round trip) and where it is written:
   `sudo docker exec techi-api-1 maq-api factory broker-costs --version <id> --commission-per-lot <x> --currency USD --source "<document / page, date>"`

## Open decisions before SF-2b (backtest engine)

**D-SF-9 — broker server time zone / DST.** C-13 (UTC day) and C-16 (UTC hours) need UTC bar
times over years. The export gives the offset only at the export date; most MT5 brokers use
GMT+2 in winter and GMT+3 in summer (US DST dates), but this broker's rule is unknown.
Proposal: confirm the rule from the broker; until then a backtest may not run.

**Protocol (to approve before the first run; nothing has been run):**

| Item | Proposal |
| --- | --- |
| Periods | In-sample: first 60 % of the history; out-of-sample: the next 30 %; hold-out: the last 10 %, used once at the end |
| Cost scenarios | Slippage 0 (technical only), 0.10, 0.30 USD/oz; spread = the bar's own spread (`modeled_spread`); stress: the hour's p95 over the 28 trailing days |
| Variants | Without veto only (the veto variant needs recorded AI answers: SF-3 PAPER) |
| Benchmarks | Seeded random entries with the same number of trades, side mix and holding time (200 seeds); flat (zero) |
| Gates (all on the stress scenarios) | G1 out-of-sample expectancy per trade > 0 after costs at 0.10 slippage; G2 out-of-sample net result above the 95th percentile of the random benchmark; G3 maximum drawdown <= 10 % of the starting balance; G4 deflated Sharpe probability >= 0.95 counting every backtest trial of this strategy; G5 at least 100 out-of-sample trades |
| Verdict | PASS only if every gate passes; otherwise FAIL or INCONCLUSIVE (G5). No parameter is changed after a result; a change is a new version and a new trial |
