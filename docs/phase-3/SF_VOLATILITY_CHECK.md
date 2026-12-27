# Volatility check: the size of the next bar against ATR14 (LAB)

**Status: run once on 2026-12-27 as approved. Result: NO-GO** ([below](#result-2026-12-27)). Closed: ATR14 stays, no variant, no module. The plan (rules and hashes only) is
[PLAN.json](../evidence/volatility-check/PLAN.json). Code: `tools/research/volatility_check.py`, one script on existing readers. Decisions [OD-56](DECISIONS.md#od-56), [OD-57](DECISIONS.md#od-57).

Plan sha256: `948acd91d36596a60d736d818d02f4178c6f29d784681346d4823bbf0a860fe2`

## Result (2026-12-27)

19 of 19 planned executions, one start, no fault. **NO-GO by point 1:** the forecast had to beat the best reference by 5 % in every year on gold and on at least 4 of the 5 others; it did on gold
(H1 and M15) and on 3 of 5.

| Unit | Error below the best reference, worst year | Years below 5 % | Error below ATR14 | Saving: this / ATR14 / perfect | Point 1 | Points 2 and 3 |
|---|---:|---:|---:|---:|---|---|
| XAUUSD H1 | 8.5 % | 0 of 4 | 20 to 31 % | 15 to 18 / 8 to 12 / 19 to 21 % | yes | yes |
| XAUUSD M15 | 14.2 % | 0 of 4 | 16 to 21 % | 16 to 18 / 14 to 16 / 20 to 21 % | yes | yes |
| USDJPY H1 | 7.3 % | 0 of 8 | 12 to 28 % | 24 to 27 / 21 to 25 / 29 to 31 % | yes | yes |
| US500 H1 | 11.4 % | 0 of 8 | 25 to 46 % | 21 to 23 / 15 to 17 / 24 to 25 % | yes | yes |
| DE40 H1 | 5.2 % | 0 of 8 | 21 to 43 % | 37 to 42 / 37 to 39 / 38 to 43 % | yes | yes |
| EURUSD H1 | 2.9 % | 4 of 8 | 28 to 42 % | 23 to 25 / 13 to 15 / 27 % | **no** | yes |
| XTIUSD H1 | 0.9 % | 2 of 8 | 34 to 52 % | 18 to 19 / 0 to 7 / 21 to 22 % | **no** | yes |

* On EURUSD and XTIUSD the usual size of the hour alone is nearly as good; the last 14 bars add too little there.
* The forecast was better than ATR14 in every unit and every year. That is a description, not a GO: the criterion was the best reference, fixed before the run, and it is not changed afterwards.
* It says how far a market moves, never where to. Lower costs help only a rule that already has an advantage, and none is known.
* The programme goes from 4 799 to **4 806 units** and from 5 835 to **5 854 executions** ([LAB_LOOKS.jsonl](../evidence/ledger/LAB_LOOKS.jsonl); the missing line of multi-asset study 1 was added there on the same day).
* The full result (shares and counts, no price) stays on the operator's computer, sha256 `aae92d72`.

## The question

Can the size of the next bar be forecast better than by ATR14, and are the cheap bars found before they happen? It never says in which
direction the market moves. **A GO lowers costs; it creates no advantage.**

| | |
|---|---|
| Forecast | The usual size of the coming server hour (last 40 days), scaled by how the last 14 bars compared with their own usual size. No fitted parameter |
| References | ATR14, the usual size of the hour alone, the mean of 40 days. The best of the three counts |
| Units | H1 on six markets and M15 on gold: 7 selection units, 19 executions, added to the programme's count |
| Data | Gold 2019 to 2020 and 2024 to 2025-09-24; the others also 2016 to 2018 and 2021. Never 2022, 2023, the protected period, the quarantined M1 history or COMEX |
| Cost | Median and 95th percentile spread of the hour plus slippage. Measured in June 2026, so a model for every earlier year |

A second, fitted model (HAR) was in the draft. It is left out: it looked 4 % better even where there was nothing to forecast.

## GO needs all three

| Point | Rule | Gold H1 and M15 | The five others |
|---|---|---|---|
| 1. Error | At least 5 % below the best reference in every tested year | both | at least 4 |
| 2. Saving | Without the 30 % of bars that look most expensive, the cost share falls by at least 60 % of what a perfect forecast gives, and by more than with ATR14, in every window | both | at least 4 |
| 3. Wide spread | Point 2 with the 95th percentile spread | both | at least 4 |

**Everything else is NO-GO: ATR14 stays, no variant, no further development.** The draft had "doubled costs" as point 3. Doubling changes no
ranking and no share, so it could never fail; the wide spread can, but only through its shape over the day: the same factor in every hour cancels out too.

The 30 % are taken over the whole year, known only afterwards. All forecasts are treated alike, so the comparison is fair; the saving is not one that could have
been had live.

## Synthetic check

24 series of three years a line, through the shipped code (one unit in one window).

| Market | Error below the best reference, worst year | Point 1 | Point 2 | Saving: this / ATR14 / perfect |
|---|---:|---:|---:|---:|
| Strong daily pattern | 9.8 % | 100 % | 100 % | 16 / 9 / 20 % |
| Middle | 6.7 % | 96 % | 100 % | 12 / 9 / 18 % |
| The last hours matter more | 8.4 % | 100 % | 100 % | 15 / 13 / 21 % |
| Weak | 2.8 % | 0 % | 0 % | 9 / 7 / 16 % |
| Pattern without clusters | -3.7 % | 0 % | 100 % | 11 / -5 / 17 % |
| Clusters without a pattern | -1.8 % | 0 % | 0 % | 12 / 12 / 18 % |
| Nothing to forecast | -5.4 % | 0 % | 0 % | 0 / 0 / 14 % |

A weak pattern is real and still gives NO-GO: it would not be worth a change.

## Command

```bash
python -m tools.research.volatility_check run --data <export> --data <gold> --costs <costs> --marks <the one folder of started plans> --out <result> --approve-sha256 <plan sha256>
```

One start. Every file is opened first and nothing measured; the mark is written before the first measurement, so an unreadable file does not use the run up.
The plan also holds the number of units already started in the folder of marks: with another folder it is another plan. The output holds shares and counts, never a price; the history stays on the operator's computer.
