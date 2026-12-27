# Volatility check: the size of the next bar against ATR14 (LAB)

**Status: written and tested on synthetic bars on 2026-12-27. Registered, NOT run.** The plan's sha256 is in
[PLAN.json](../evidence/volatility-check/PLAN.json) (rules and hashes only) and below. A run needs the operator's approval of that sha256.
Code: `tools/research/volatility_check.py`, one script on existing readers, no module. Decision [OD-56](DECISIONS.md#od-56).

Plan sha256: `948acd91d36596a60d736d818d02f4178c6f29d784681346d4823bbf0a860fe2`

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
