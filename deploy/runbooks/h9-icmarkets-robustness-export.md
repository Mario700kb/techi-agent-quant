# H9: IC Markets broker-spread robustness dataset (operator procedure)

Purpose: a broker MT5 export (bar spread included) for the robustness stage of spread-gated candidates (rc-0021:
`SF-XAU-M15-MOM-001-C95-01-O93E4CC`, `-OD80B9D`). Every step needs the operator; nothing here is run by an agent.

## Why a native terminal export

- The production terminal is headless (Wine) and must not be restarted or scripted; the gateway serves only the
  latest N bars (`/bars/{symbol}?count`), which would read protected (>= 2026-08-10) data. No from/to route exists.
- `TechiNativeExport.mq5` refuses starts before 2023-11; `TechiFactoryExport.mq5` takes an explicit range
  (`techi-mt5-export/1`, columns `time,open,high,low,close,tick_volume,spread_points,real_volume,...`).
- Window: only 2018-01-01..2021-12-31 is an authorized development span (`xauusd-histdata-d`, D). 2022-01-03..2024 is
  the reserved validation candidate (V, protected); before 2018 is unclassified (U, refused). Never export past
  2021-12-30.

## 0. Depth probe (5 minutes; decides everything else)

A6 recorded on 2026-12-03 that the operator's MT5 tick exports (IC Markets, MetaQuotes) returned no 2018-2023 history.
Bars were not recorded separately. In an MT5 desktop terminal logged in to the ICMarketsSC-Demo DEMO account:

1. Copy `tools/mt5/TechiFactoryExport.mq5` to `MQL5/Scripts`, compile, run on any XAUUSD chart with
   `InpTimeframe=PERIOD_M5`, `InpFrom=2018.01.01 00:00:00`, `InpTo=2018.01.31 23:59:59` (CopyRates includes both ends),
   `InpFile=techi_probe_XAUUSD_M5_2018-01.csv`.
2. Return the CSV (January 2018 only). Windows package: `~/TECHI-Dev/tasks/h9-probe-package/TECHI_H9_PROBE_2018-01.zip`.

Outcomes:
- no rows, or `first_bar` later than 2018-02: no IC Markets broker spread for the D window. Stop and decide (below).
- rows with a varying spread: continue with step 1 after approval.

## 1. Full export (after approval)

Same script, `InpFrom=2018.01.01 00:00`, `InpTo=2021.12.30 00:00`, `InpFile=techi_icm_XAUUSD_M5_2018_2021.csv`.
Expected: about 290 000 M5 rows, 30-40 MB CSV. Record the file's sha256 (`certutil -hashfile <file> SHA256`).

## 2. Registration (techi-bot, dry run first)

1. Copy the file to techi-bot `/srv/techi/research-datasets/` and check the sha256.
2. Run `maq-api research-data inspect --file <file> --source "ICMarketsSC-Demo MT5 export (TechiFactoryExport 1.00)"
   --provenance "<operator, date>" --timezone-rule gmt2_gmt3_us_dst` in the api image, `--network none`.
   - The hold-out header guard runs before any row is read.
   - The proposal must read D (`xauusd-histdata-d`).
   - The D-SF-9 rule must hold for 2018-2021: the weekly opens at 00:00 server time are 22:00 UTC in winter and
     21:00 UTC in summer.
3. Run `register` (dry run, then `--execute --operator <you>`), then `stage_inputs.py --extra` (deploy/research-worker).

## 3. Blockers to clear before a robustness run

- `research_engine/holidays.py` covers 2024-01..2025-09 only.
  - IC Markets XAU/USD closures for 2018-2021 need documented notices (a new calendar version, so a new engine
    identity).
  - Without them, the data-gap policy refuses entries across the undocumented gaps, and a position open across one
    rejects the run.
- `spread_points` is `MqlRates.spread`, documented by MetaQuotes only as "Spread" (points). It matched the bar's minimum tick
  spread on IC Markets 2024 bars (SF-2C, 99.94 % of 1 581 bars), but for 2018-2021 there is no tick history to check that:
  it is the same broker field, not a verified minimum and never a tick spread. Non-zero, varying values prove neither
  authenticity nor equivalence. It is a filter input for `spread_gate` only and never a cost (costs/2 always pays the
  modeled session spread).

## 4. Robustness resumption (after registration)

Strategy Research → rc-0021 → "Prepare robustness campaign" lists only registered, compatible D datasets.
- It creates a draft. The same versions run only the robustness stage; their development evidence is reused, and no
  AI is called.
- The substitution is recorded in `robustness.substitution`.
- The operator starts it.

## If the probe finds no history

Choose one (operator decision):
- (a) keep the candidates at development stage (robustness unavailable);
- (b) evaluate spread-gate-free variants as new versions (new N_sel units, full development screen);
- (c) find another broker with deep MT5 history (a new cost profile and timezone rule).

Never read a third-party spread column, never substitute a current spread for history, and never touch 2022 or later.
