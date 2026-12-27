# COMEX edge study: does the flow of GC know something the gold price does not?

`techi-comex-edge-study/1`. LAB only. Code: `research_engine/comex_edge_study.py` (`PLAN` holds every number),
`research_engine/comex_cells.py`, `tools/research/comex_dataset.py`; the one-minute protocol is `research_engine/comex_m1_study.py`. Written before any result was seen. The plan's sha256 binds the
hypotheses, the code and the data file; a run needs the operator's approval of that sha256 and happens once.

## Result: NO-GO (2026-12-27, one exploratory run)

Plan `01874e28…7030`, commit `cea2bf6`, 66 selection units, 138 executions, result `2e41f612…42d8` (local). Not void: the placebo does not pass.

| Question | Scalping (5, 15 minutes) | Intraday (15, 60 minutes) |
|---|---|---|
| C01 to C08, original signals | NO-GO, all eight | NO-GO, all eight |
| Edge before costs shown in both years | none | none |
| Edge after the stressed costs | none | none |
| Filter of existing signals | M5 template: NO-GO | M15 and H1 templates: INCONCLUSIVE, the flow changes too few of their signals to judge |

* No row survives the correction for 54 tests. All eight conditions are REJECTED by the registered rule.
* C08 (GC ahead) at 60 minutes shows an edge in 2025 only. It does not survive the correction and does not pay the stressed costs; with this many rows one such case is
  expected by chance. It is no lead to follow.
* It is not for lack of data: each of the 48 rows had at least 100 independent sessions, and each was precise enough to show an edge as large as its stressed costs.

What it says: these eight conditions, read from the best quote and the trades and traded at the next bar of five minutes, are not tradable on XAUUSD at these costs. What it does not
say: anything about seconds, about deeper levels of the book, or about a use other than these.

**Consequences, as registered:** the conditions are closed, with no variant and no inverted signal; 2020 is not bought; no live subscription. The two open filter tests stay open and are not repeated
on these data. The one-minute study was not run and stays closed.

## The data

| | |
|---|---|
| GC | Databento `GLBX.MDP3`, `mbp-1` (every trade and every change of the best quote), `GC.v.0`, 2024-01-01 to 2025-09-24, bought 2026-12-27 |
| XAUUSD | the registered M5 export of the broker, `1a6e3a55…` (development span) |
| Where | the operator's computer, outside Git. No server, no hosted model, no Learning, no generator |
| 2020 | not bought: kept for the control of a result |

`comex_dataset.py` checks the whole history with limits written beforehand and prints PASS or FAIL. It also makes the one-minute cells. A cell ends
5 seconds before the full minute, by the time of ARRIVAL, so a decision at the close of a five-minute bar reads only what was there.

Also checked before the plan can name the file: every month the second at which GC agrees best with the broker's five-minute closes must lie between 0 and +10. Below 0
the broker's bar would open before the time it names, and the study could read flow that came after its own entry.

### What was left out, and why (2026-12-27, before any event was looked for)

The first run of the checks: 15 of 19 PASS. No limit was changed. A day that fails a check is left out by name (`PLAN["data"]["left_out_why"]`): as a decision, as an
event, as a control, from the filter's signals and from what is "usual" on the days after it.

| Check | What was found | What was done |
|---|---|---|
| Every session has its flow | 7 last days of an expiring contract are too thin for a figure every minute; the days before them are not | the 7 days are left out |
| No row arrives before its event | 8 days hold rows with a wrong clock (less than one second) | the 8 days are left out |
| Few unreliable rows | the vendor flags most rows of 24 Sundays of early 2024 and of two Good Fridays | the 26 days are left out; the limit now holds for every single day, not for the average of the file |
| GC and XAUUSD move together every month | the tool counted the step between two contracts as a price move (defect, corrected with a test). January and August 2025 still fail; the causes are below | **the months stay in and the check stays FAIL** |

Leaving the two months out would have made the check pass, and was tried first. The independent review refused it: the correlation of a month is known only at its end and
holds the moves after each event, so the choice would favour the study. The clocks of both months pass every check.

Now 18 of 19 PASS on 432 of 448 sessions.

### Why the two months fail, and the departure from the protocol (2026-12-27, before the run)

`tools/research/comex_apart.py` repairs one possible defect after the other (clock of every single day, change of contract, missing minutes, quotes without trades, trades in the
place of quotes, single bad quotes, a frozen broker price, all together) and measures again with the unchanged limit. Its rule was written before its first answer; the question
"and on the days the study reads?" was added after it.

| Month | Cause | Evidence |
|---|---|---|
| January 2025 | technical, one day | only 2025-01-30, the last day of GCG5: too thin, quotes far from the trades. No repair of the other days helps. The study had left the day out before the cause was looked for; on the days it reads the month passes, also in its hours |
| August 2025 | the market | no repair brings it over the limit, no day has a wrong clock, and the distance did not come back within the hour. The days are 2025-08-07, 08 and 29; on 8 August a US tariff on gold bars was reported ([World Gold Council](https://www.gold.org/goldhub/gold-focus/2025/08/weekly-markets-monitor-gold-crosshairs), [Kitco](https://www.kitco.com/news/article/2025-08-11/president-trump-announces-social-media-gold-wont-be-tariffed)) |

An earlier version of this page said that both months came apart in the market. For January that was wrong.

**Limit of this evidence:** there is no second source of spot gold for 2025 here, so a fault of the broker's price that looks like a premium cannot be excluded by the data alone.

**Departure:** the first protocol allowed the run only with every check passed. One fails, so the operator (2026-12-27) approved one run with all 66 trials and all months as
**exploratory**: even a GO is no successful validation of the first protocol. No limit, hypothesis, horizon, cost or month was changed. The decision is part of the plan
(`failed_check`) and holds for this study only; the one-minute study needs its own.

## What COMEX can add to the price

XAUUSD at the broker is a quoted price without real volume (its tick volume counts price changes). GC adds four things:

| New | What it is | Where it is used |
|---|---|---|
| Who was in a hurry | the side of the aggressor of each trade | net volume, cumulative delta, exhaustion |
| How much | contracts really traded | backed and unbacked moves |
| What waited | size at the best bid and ask, and its changes | quote imbalance, absorption |
| A second price | the futures market, where much of gold's price is made | GC ahead of XAUUSD |

What is NOT new: that flow and price move together in the same minutes. This is strong and worthless, because it is known only when the move is
over. So every hypothesis must beat bars on which the price moved the same way (check `price`). Without that check the study would sell price momentum as
order flow. The same signal with the PRICE in the place of the flow (`price_only`) is measured on the same bars, hours, entry, horizons and costs and shown
beside it: what one gets without buying COMEX data.

`mbp-1` shows only the best level:

| Mechanism | With `mbp-1` | What stays unseen |
|---|---|---|
| Order flow imbalance of the best quote | measured | deeper levels (`mbp-10`) |
| Net volume, cumulative delta, aggressor pressure | measured | trades without a named side are counted apart |
| GC against XAUUSD | measured, to the minute | a lead of seconds: XAUUSD exists as bars only |
| Momentum with or without volume behind it | measured | - |
| Absorption, exhaustion | proxy: much one-sided volume without a move, a new extreme without volume | who absorbs, and whether orders were refilled (`mbo`) |
| Quote replenishment | proxy: the displayed size returns at the same price after trades. Not in the plans: no hypothesis uses it | hidden and iceberg orders, the queue (`mbo`) |
| Depth, pulled liquidity, stop runs | not possible | `mbp-10` or `mbo` |

## Hypotheses

Decision: close of an M5 bar. Entry: next open. Horizons: 5 and 15 minutes (Scalping), 15 and 60 minutes (Intraday). z = the figure against its usual size in the
same London hour of the 20 sessions before.

| Id | Condition | Direction | Asked by |
|---|---|---|---|
| C01 | quote imbalance of 5 minutes, \|z\| >= 2 | with it | Order Flow Imbalance |
| C02 | net volume of 15 minutes, \|z\| >= 2 | with it | Cumulative Volume Delta |
| C03 | cumulative delta leaves its 60-minute range, the price does not | with the delta | CVD ahead of price |
| C04 | strong net volume that does not move the price | against it | Absorption |
| C05 | new 60-minute extreme without net volume | against the move | Exhaustion |
| C06 | move of 1.5 ATR in 15 minutes, net volume agrees | the move goes on | Continuation |
| C07 | the same move, net volume does not agree | the move comes back | Reversal |
| C08 | GC moved further than XAUUSD between the same two full minutes, \|z\| >= 2 | XAUUSD follows | Divergence GC-XAUUSD |
| C09 | C02 with yesterday's flow | - | negative control |
| Filter | signals of the shipped M5, M15 and H1 templates with and without the flow | veto / confirm | Filter of existing signals |

C01 to C08 are original signals of the flow, not filters. The templates of the filter part are test signals, not candidates: a strategy that was closed as NO-GO
stays closed, and signals of protocol 6 need M1 bars.

## GO / NO-GO

A row (condition x horizon) passes only when, in 2024 AND in 2025: it survives Benjamini-Hochberg over all 54 rows; the lower 95 % bound of its edge is above
0; it earns more than doubled spread and slippage; 3 of 4 folds are positive; at least 100 independent sessions; and every check holds:

| Check | What it takes away |
|---|---|
| direction | the market only rose or fell that month |
| volatility | the hour was only wilder |
| hour | one single hour carries it |
| overlap | one move counted many times |
| doubled | gone when all costs double |
| price | the flow only repeats the price: compared with bars of other sessions with the same move of 5 and 15 minutes, the same new extreme of 60 minutes and the same part of the day; what is left must also cover the stressed costs |
| late | gone when the flow is read one minute later (C08: when the entry comes one bar later, with a lower bound above 0) |
| roll | carried by the days around a change of contract |

A filter test passes only when the kept signals beat the left out ones with the flow on time, with the flow one minute later, and after what the price moves
of 5 and 15 minutes explain is taken away.

* **GO**: a proposal to buy 2020 and repeat the passing rows there unchanged. Never a strategy, never PAPER.
* **NO-GO**: these conditions are closed. 2020 is not bought, no live subscription, no second look with other numbers.
* **INCONCLUSIVE**: only the amount of data is missing (sessions, or bars to compare with); said, not tuned.
* **VOID**: the placebo passes. The method is wrong and no verdict of the study counts.

Gross (`gross`), net (`net_base`, `net_combined_stress`, `net_doubled`) and the edge over the control are recorded for every row. Costs are profile `cp-0004`, as in
`techi-scalp-edge-study/1`.

## Trials

66 selection units (54 rows, 12 filter tests) and 138 executions (every one also one minute later, and 6 rows of the price alone), fixed before the run and recorded whatever comes out. They are added to the count of trials;
nothing is reset. After the first result no condition, horizon, hour or threshold is added.

After the run the LAB record holds 106 units and 196 executions; with the production ledger of 2026-12-25 (4681 and 5581) the programme stands at 4787 and 5777
(`maq_api.research.lab_looks`). The LAB looks are reported and do not bind.

## Contract changes, gaps, clocks, costs

| Risk | How it is handled |
|---|---|
| Change of contract | a bar with two contracts, or a window across the change, has no figure; the quote of the old contract is forgotten; check `roll` |
| Clocks | cells close 5 seconds before the minute by arrival; the broker's clock is measured every month; a lead of GC shorter than one bar is a delay between two feeds and is not claimed |
| Gaps | a missing minute gives no figure, never a guess; 98 % of the bars in the hours and 90 % of each session must have their flow |
| Costs | `cp-0004` asks for a spread of 0.20 to 0.35 USD in these hours, more than the broker reports (the report is the lowest spread of a bar, not a price one gets), and slippage and commission on top. The stressed costs decide |

## Splits

Buy / sell, part of the day, volatility, trend of 4 hours, quarter and distance from a contract change are recorded for every row, after the decision. They describe. No split
makes, saves or changes a verdict, and none becomes a rule or a hypothesis on these data.

## The one-minute protocol (`techi-comex-m1-study/1`)

Written at the same time, before any result of the first, and separate from it: the 66 trials do not change. It holds the same eight conditions and the placebo on a clock of
one minute (horizons 1 and 5 minutes; 36 rows) and the signals of Scalping protocol 6, unchanged, with and without the flow (6 tests and one replay): 43 selection units, 198 executions. It also describes how fast a signal loses its worth (entry 1, 2 and 3 minutes later) and what share of a usual
move the cost takes; neither decides anything.

It is closed. The broker's M1 history of terminal 870 is in quarantine, and `PLAN["data"]["release"]` stays None until the operator releases the file for internal research by a reviewed
change. A GO for protocol 6 is a proposal for a shadow test in PAPER, never a change of the protocol. Protocol 6 lost its costs on HistData M1 2018-2021, and at one minute the costs are
a large part of the usual move: a GO is unlikely, and it is said here before the run.

## The review

An independent review on synthetic worlds (2026-12-27, before any result) found that the first version could print GO for flow that knows nothing beyond the price (C05, C01 and the
filter), measured C08 across two clocks, and closed thin data as NO-GO. All were corrected before the plan was frozen, and the worlds are tests that must not give GO.
The second look confirmed it, and that a true effect still reaches GO: beyond the price it must be about 1.1 to 1.2 times the stressed costs in both years. A NO-GO therefore says
"not tradable at these costs", not "no information".

## What leaves the computer

The run prints GO / NO-GO / INCONCLUSIVE per hypothesis, one word per horizon for how far it came (`PLAN["words"]`, fixed before the run), the trial count and a hash. The figures stay in the local result file and its report (`*.RESULTS_LOCAL.md`): the exchange's rules on hosted
AI are not settled (`research.comex.GRANTS`). Fixed rules and resampling only; no machine learning.
