# Scalping: is there an edge before stops and targets?

Status 2026-12-25: the single historical run was approved and made (plan `65ea8424b938...`, commit 58392cc). **All eight conditions are REJECTED** (section 6): none has
a measurable edge that comes near its costs. The run is used up. Issue AQ #38. Protocol 6, G1 to G5, the hold-out and production are unchanged.

## 1. The replay of protocol 6

`research_engine/scalp_replay.py` replays the study of 2026-12-21 with the signals of protocols 1 to 5 (`signals.evaluate` without `v2`). That is its frozen
baseline B0: it stays byte for byte, and its results say nothing about protocol 6. `research_engine/scalp_replay_p6.py` runs the same bar loop with what
protocol 6 changed, through the production functions: signals v2, `risk.plan_problem` at the entry, the configuration of the activation, no global limit.

| | Tick engine (production) | Replay on M1 bars |
|---|---|---|
| Decision | about 1.3 s after the bar's close | at the close |
| Fill | first eligible tick, about 0.3 s later; a move above half the stop refuses it | open of the next bar |
| Entry check (`level_lost`, `entry_chased`, `stop_too_tight`) | at the signal and at the fill | once, at the fill |
| Spread | the quote of the moment | the cost file's session spread |
| Stop | first tick beyond the level | the level, or the bar's open when it is worse |
| Stop and target in one bar | the order of the ticks | the stop |
| Time limit, breaker | every tick / pass | bar open / bar close |
| M5 bars | the broker's own | complete buckets of the M1 data: one missing minute drops the bar |
| Stream conditions, margin rule | yes | no |
| Slippage 0.10 a fill, 7 USD a lot, 900 s, 0.25 % / 5 / 1.25 % | same | same |

Measured on synthetic ticks against the real `TickEngine` (5 series of 150 minutes): 144 signals on ticks and 145 on bars; 63 and 64 trades, 48 of them the same
minute, strategy and side; exits equal in 45 of 47 closed ones; bars 0.04 R more optimistic on average (median 0). When the price stands still for the first
four seconds of a minute, 24 of 24 trades have the same entry, stop and target. So the replay is right about the signals and approximate about single trades.
There are no eligible historical ticks of our broker (terminal 870 had none for 2018-2025; live ticks are in the protected period; the HistData ticks of 2018 to 2021 are another feed, see [SF_RESEARCH_INTELLIGENCE_1.md](SF_RESEARCH_INTELLIGENCE_1.md)): the tick engine is compared on synthetic prices only.

## 2. "+0.056 R" and "-0.051 to +0.005 R": the same trades, one wrong formula

The first figure is wrong; the correction F-1 of 2026-12-23 stands (`STRATEGY_RESEARCH_RESULTS_2026_12_21.md`). The script that made the published column was not found, so its formula is
inferred: it reproduces the figure when two shares with different denominators are added:

    published  = net / planned loss + cost / stop            planned loss = stop + exit slippage 0.10 + commission 0.07
    right      = (net + cost) / planned loss
    difference = cost x (1 / stop - 1 / planned loss)        always above zero

With the study's stops (1.0 to 1.25 USD) and cost shares (0.41 to 0.47 of the stop) the difference is +0.049 to +0.068 R, which is all of the +0.056 R: the rules made
**about zero before costs**, not a profit. On synthetic prices without any edge the published formula gave +0.064 R and the right one +0.014 R (standard error 0.011).
The correction is a range and not a number because it was derived from the recorded stress runs, which bound the spread paid by sells. The new replay records
`before_costs` per trade and divides by one denominator (`test_the_result_before_costs_has_one_denominator`).

## 3. The study (`research_engine/scalp_edge_study.py`, `techi-scalp-edge-study/1`)

Question: does a completed-bar condition predict the next 5 or 15 minutes by more than the same hour of other days, and by more than the costs? No stop, no target.

| Part | Conditions | Data | Rows |
|---|---|---|---|
| Protocol 6 | its breakout, pullback and reversion signals, unchanged | HistData M1, 2018-2019 and 2020-2021 (to 2021-12-01) | 12 |
| Mechanisms | S01 momentum, S02 failed breakout, S03 shock reversion, S04 compression breakout, S05 regime pullback, S06 EMA cross (negative control) | the broker's M5, 2024-01-08 to 2025-09-25 and 2019-01-14 to 2020-12-01 | 24 |

Reused unchanged from FS-1 (`factors.py`): outcomes, London-hour control, session-block bootstrap, session-clustered p, effective sample size, Benjamini-Hochberg, classes, and
the conditions S03, S04 and S06. New: S01, S02, S05, the mask of usable bars and the checks. `factors.py` and `scalp_replay.py` are not edited.

**Costs.** cp-0004: session spread 0.20 to 0.25 USD in London and New York, 0.10 slippage a fill, 7 USD a lot. Every row shows the move before costs, net, net of combined stress (spread and
slippage twice) and net of doubled costs (the commission twice as well): 0.47, 0.87 and 0.94 USD at the London/New York overlap.

**Decision.** PROMISING needs, for one horizon in both windows of its part: a discovery after the correction for all rows, a lower 95 % bound above zero, a mean net of combined stress above zero, 3 of 4 folds
positive and 100 effective sessions. Then five checks, which can only take the class away:

| Check | What it rules out |
|---|---|
| direction | the market's own trend: control of the same hour on the other sessions of the same month; buys and sells must both be above zero |
| volatility | a quiet or wild market: control of the same hour in the same third of ATR14 / its 100-bar mean |
| hour | one lucky hour: the edge without the best London hour |
| overlap | one move counted many times: only events whose windows do not touch |
| doubled | costs twice as high |

**Signals in a row are not independent.** Intervals and p-values resample blocks of five sessions or cluster by session (the larger p counts), and the sample size counts sessions, not signals. Twenty
signals on one move give the same interval as one (`test_repeated_signals_are_not_more_evidence`).

**Budget.** 38 selection units and 40 executions, never raised. They are added to `docs/evidence/ledger/LAB_LOOKS.jsonl` after the run; the programme's count is not reset.

**Void.** If S06 is PROMISING before the checks, the method is wrong and nothing of the study counts.

### Changes against the draft `22101805b6c3...`, all before any result

The conditions, horizons, costs, statistics, decision rule and budget are the draft's. Settled since: the second M1 window ends with its data on 2021-12-01; which bars count
as usable; the ATR of an M1 decision; the replay's account of 4,000,000 USD (losses ended B0's sample in November 2018; at B0's loss a trade this
account stays above the smallest lot for about 9,000 trades, more than two years; an early end is reported as `ended_early`). That estimate was wrong for the second window, see section 6; the doubled-cost column; the five checks.
They are listed in `PLAN["clarifications"]`.

### The method on prices without an edge

Synthetic prices only (volatility clusters and follows the hour; the scripts and outputs are kept outside Git):

| Series | What was found |
|---|---|
| Part 2, 48 series of 2 × 430 days with no edge | 1152 rows: 4.6 % have p < 0.05 (5 % expected); 5 of 48 series have at least one BH discovery (q = 0.10 allows about 10 %); mean edge of every mechanism within 1 standard error of zero; PROMISING: 0 |
| Part 1, 12 series of 2 × 300 days with no edge | 144 rows: 2.1 % have p < 0.05; 1 of 12 series has a BH discovery; mean edge within 2 standard errors of zero; PROMISING: 0 |
| Part 2, 18 series whose direction changes every month | the hour control alone calls it an edge (S05: +0.149 ATR, every row p < 0.01); the direction check takes it back to +0.003 ATR; PROMISING: 0 |

So the method does not invent an edge, and a trending market alone does not pass. The smallest edge it can see in these
series is 0.16-0.28 ATR, below the base cost of 0.42-0.64 ATR: an edge large enough to pay the costs would be seen. A smaller
one may be missed, and it could not be traded.

## 4. How the one run works

    python -m research_engine.scalp_edge_study plan                         # the plan and its sha256
    python -m research_engine.scalp_edge_study readiness --store DIR        # files, spans, usable bars; no event, no price
    MAQ_SCALP_EDGE_STUDY_AUTHORIZED=<sha256> python -m research_engine.scalp_edge_study run --store DIR --out result.json

The sha256 covers the plan and every source that decides a value: one changed byte is another plan. `run` refuses without it. Before it measures it
writes `docs/evidence/ledger/scalp_edge_<sha256>.started.jsonl`: a fixed place, so another output name or another copy of the data is no second run. The mark names every window
measured, and an error by its type; a run that breaks is used up, and starting again is the operator's decision. What the run derives (M5 and H1 bars) is checked by `readiness`.
Files are verified by sha256 and pass the span register: 2022-2023, everything from 2025-09-25 and the protected period are refused. The broker's quarantined M1 file is not in the plan.

## 5. What it cannot show

- Spreads are modelled, not observed; HistData is another source than the broker.
- 2018-2020 was a much quieter market, so costs weigh more there. A condition that works only in 2024-2025 is WEAK by rule and is recorded, not traded.
- Nothing here is validation: a PROMISING row is one written strategy hypothesis for the operator, through G1 to G5 unchanged.

## 6. Result of the single run (2026-12-25)

Evidence: `docs/evidence/scalp-edge-study/RESULT_20261225.json` (seal `960614e49290...`), start mark and 38 units / 40 executions in `docs/evidence/ledger/`. The programme's count goes from
4681 to 4719 selection units and from 5581 to 5621 executions. (Correction of 2026-12-27: these totals leave out the two
LAB runs of the cross-asset study, 2 units and 18 executions. With them the programme stands at 4721 and 5639; `maq_api.research.lab_looks` reads both records.) The study is not void: S06 is REJECTED by the registered rule.

All values are the mean move after the event in ATR(14) of M5. The edge against the control of the same hour differs from the gross move by at most 0.006.

**The signals of protocol 6 (HistData M1)**

| Condition | Minutes | 2018-2019: gross | cost | net | net, costs doubled | 2020-2021: gross | cost | net | net, costs doubled |
|---|---|---|---|---|---|---|---|---|---|
| P01_breakout | 5 | -0.014 | 0.531 | -0.545 | -1.076 | -0.066 | 0.339 | -0.404 | -0.743 |
| P01_breakout | 15 | -0.006 | 0.531 | -0.536 | -1.067 | -0.106 | 0.338 | -0.444 | -0.782 |
| P02_pullback | 5 | +0.001 | 0.513 | -0.511 | -1.024 | -0.028 | 0.333 | -0.361 | -0.694 |
| P02_pullback | 15 | +0.003 | 0.513 | -0.510 | -1.023 | -0.018 | 0.332 | -0.351 | -0.683 |
| P03_reversion | 5 | -0.002 | 0.546 | -0.549 | -1.095 | +0.040 | 0.347 | -0.308 | -0.655 |
| P03_reversion | 15 | +0.047 | 0.546 | -0.499 | -1.045 | +0.047 | 0.347 | -0.300 | -0.647 |

**The mechanisms and the negative control S06 (the broker's M5)**

| Condition | Minutes | 2019-2020: gross | cost | net | net, costs doubled | 2024-2025: gross | cost | net | net, costs doubled |
|---|---|---|---|---|---|---|---|---|---|
| S01_momentum | 5 | -0.038 | 0.546 | -0.584 | -1.129 | +0.007 | 0.280 | -0.273 | -0.553 |
| S01_momentum | 15 | -0.046 | 0.544 | -0.591 | -1.135 | +0.031 | 0.279 | -0.248 | -0.526 |
| S02_failed_breakout | 5 | +0.013 | 0.523 | -0.511 | -1.034 | -0.000 | 0.275 | -0.275 | -0.549 |
| S02_failed_breakout | 15 | +0.023 | 0.522 | -0.499 | -1.021 | +0.018 | 0.274 | -0.256 | -0.529 |
| S03_shock_reversion | 5 | +0.011 | 0.521 | -0.511 | -1.032 | -0.068 | 0.225 | -0.293 | -0.518 |
| S03_shock_reversion | 15 | -0.096 | 0.521 | -0.617 | -1.138 | -0.117 | 0.225 | -0.343 | -0.568 |
| S04_compression_breakout | 5 | -0.049 | 0.688 | -0.737 | -1.425 | -0.016 | 0.347 | -0.363 | -0.710 |
| S04_compression_breakout | 15 | -0.153 | 0.685 | -0.838 | -1.523 | +0.006 | 0.344 | -0.339 | -0.683 |
| S05_regime_pullback | 5 | -0.031 | 0.537 | -0.567 | -1.104 | +0.005 | 0.277 | -0.272 | -0.548 |
| S05_regime_pullback | 15 | -0.020 | 0.534 | -0.554 | -1.088 | -0.015 | 0.276 | -0.291 | -0.568 |
| S06_control | 5 | -0.023 | 0.530 | -0.553 | -1.083 | +0.058 | 0.278 | -0.219 | -0.497 |
| S06_control | 15 | -0.034 | 0.528 | -0.562 | -1.090 | +0.038 | 0.277 | -0.238 | -0.515 |

- No row pays the base costs. In all 36 rows even the upper 95 % bound of the edge is below half of the base cost, so this is not a lack of data.
- The best gross move of a mechanism or signal is 14 % of its cost (P03, 15 minutes, 2020-2021). Two rows are positive in both periods (P03 and S02, 15 minutes); neither passes the correction.
- One row of 36 passes the correction for many tests: the negative control S06, 5 minutes, 2024-2025 (+0.058, p = 0.0015). It is -0.023 in 2019-2020. A rule that was chosen because it should
  have no edge gave the largest positive value of the study: values of this size are no evidence of an edge.
- P01 breakout is clearly negative in 2020-2021 (-0.066 and -0.107) and about zero in 2018-2019; S01 momentum is negative in 2019-2020 and about zero in 2024-2025. The opposite side
  would not pay its costs either (0.107 against 0.338), and turning a rule round after its result would be a new hypothesis.

**The replay of protocol 6 with its stops and targets** (a diagnosis in R of the planned loss, not part of the decision)

| Window | Last fill | Trades | Before costs | Net | Spread and slippage doubled | All costs doubled | Won |
|---|---|---|---|---|---|---|---|
| 2018-2019 | 2019-12-30 | 7777 | -0.003 | -0.378 | -0.650 | -0.752 | 26.7% |
| 2020-2021 | 2021-04-06 | 10976 | -0.038 | -0.351 | -0.571 | -0.663 | 29.3% |

The second replay ended early, on 2021-04-06: protocol 6 trades about twice as often there as the estimate assumed, and the losses brought the account below the smallest lot. The rows above do not
depend on the account and cover the whole window. The replay is not repeated with another balance.
