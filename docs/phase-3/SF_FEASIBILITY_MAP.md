# Economic feasibility map of gold: protocol (LAB)

**Status 2026-12-30: written and tested on synthetic markets. Not run. It waits for the operator's approval of the plan's sha256.** Decision [OD-63](DECISIONS.md#od-63), AQ #38. The plan is
[PLAN.json](../evidence/feasibility-map/PLAN.json): rules, hashes and numbers of bars, no size of a move. Code: `tools/research/feasibility_map.py`, one script on readers that exist; no engine and no module.

Plan sha256: `34eb644c23d5ddee746bf27a0d4def5ad4c3b906069c08cd67dd4638b3025ada`

## The question

For a trade of one bar on M1, M5, M15, H1, H4 and D1, in every session: which share of the usual move goes to costs, how often would a rule have to be right to pay them, and how much history
would show a rule that is right that often?

**It does not say where gold goes.** A large move is no advantage. A move loses its sign when its bar is read, so no mean direction can be read from the result (tested: within a timeframe, a trend and a coin give the same figures).

**One thing it does show.** M15, H1, H4 and D1 are built from the same M5 bars, so comparing their root mean squares tells whether moves tend to continue or to turn back. That cannot be taken out of a map of
sizes. A later trend or reversal idea may not use it as evidence, or must count this map as a look at its data.

It reopens nothing: [OD-57](DECISIONS.md#od-57), OD-07 and OD-44 stay.

## Data

| Timeframe | Source | Windows | Remark |
|---|---|---|---|
| M1 | HistData ticks (bid) | 2018-12 to 2019-12, 2020-01 to 2021-11 | **Another feed.** The broker's own M1 stays in quarantine, so M1 has no window of 2024 and 2025 |
| M5 | the broker's registered M5 bars | 2019-01-10 to 2020-12-01, 2024-01-02 to 2025-09-25 | |
| M15, H1, H4, D1 | built from those M5 bars, complete bars only, on the broker's clock | the same | One missing M5 bar leaves the whole larger bar out, never filled: 21 of 490 and 17 of 449 days on D1, 16 and 17 bars on H4, 14 and 15 on H1, 12 and 1 on M15 |

Never read: 2022 and 2023, anything from 2025-09-25 on, 2010 to 2017, COMEX. All of it is development data that earlier studies have read. Only gold is measured; the other five instruments would be a plan of their own.

**Sessions** are those of the cost profile, by the bar's open: Asia, Asia/London, London, London/New York, New York, off hours. An H4 bar reaches into the next session, its first bar of a day has three hours, and none opens in the Asia/London overlap. D1 has no session.
Bars that touch the broker's daily break (server hour 0) are left out and counted.
**Holding** is one bar: a rule that decides on M5 and holds for an hour has the economics of H1.

## What is measured, and how

| | Quantity | Method |
|---|---|---|
| 1 | Typical move | mean and median of the distance from open to close, without its sign, in basis points of the open; mean of each year with at least 100 days; 95 % interval from blocks of twenty sessions. The interval is for that window only: volatility lasts for months, so another year can lie far outside |
| 2 | Distribution of volatility | 5th to 99th percentile of that distance and of the range (high to low), and the root mean square of the moves; each window apart |
| 3 | Spread and commission | half of the spread at the open and at the close of the bar, plus the commission |
| 4 | Slippage | 0.10 USD at each of the two fills |
| 5 | Normal and stressed cost | as recorded; stressed: spread and slippage twice. For both accounts |
| 6 | Cost against movement | mean cost / mean move, and the **break-even**: 50 % + half of that ratio, the share of trades that must go the right way to pay the costs |
| 7 | Smallest effect a test can see | (z for 5 % two-sided + z for 80 % power) x root mean square of the moves / sqrt(number of decisions), for a validation of 1.5 years. Two reference cases, no limits: `one_a_day`, one trade per session date, and `every_bar`, a new and independent decision in every bar. A rule that trades on fewer days needs **more** history than `one_a_day`; how close a frequent rule comes to `every_bar` depends on how far its trades move together |
| 8 | Effective sample | Of a rule: its own, given by how often it decides anew; the map shows the two reference cases. Of the size of the move: (standard deviation / error of the mean) squared, with the error of point 1, because large and quiet bars come in clusters |
| 9 | History needed | years until a rule that is right in 52, 55 or 60 % of its trades would be seen after normal Raw costs, for both cases; no number when it does not even pay them |

The 1.5 years are the untouched validation data of 2022 and 2023 without the excluded months. The map uses their length only.

**A limit of point 6:** it assumes that a rule is right as often on large moves as on small ones, and that a trade ends with its bar. A stop, a target or a rule that finds the large moves changes the figure.

## Measured, modelled, assumed

| | What |
|---|---|
| **Measured** | Moves, ranges and counts, each on its own feed. The Standard spread by hour, in June 2026 only |
| **Model** | The Standard spread in every earlier year. The Raw spread by session (cp-0004) |
| **Assumption** | Slippage: no fill of ours was ever measured. Commission of 7 USD a lot: not checked on a statement |
| **Not available** | Dated swap. One bar never crosses the broker's midnight, so the map needs none; a longer trade does |

Before any run one thing is visible in the cost files: a whole trade costs 0.47 to 0.62 USD on Raw and 0.38 to 0.39 USD on Standard in the main hours. Raw is not proven to be dearer: its spread is a cautious model, the Standard one a
measurement of one month. The feed check compares M5 bars built from the ticks with the broker's own, to show how far M1 can stand for our market.

## Which trials count, and in which correction

| Family | Units | Used for |
|---|---:|---|
| This map | **0** | It tests no hypothesis and chooses nothing by a result with a sign (see "One thing it does show"). It is still written into the ledger: `n_sel` 0, `n_raw` 12 (six timeframes in two windows each) |
| One test | 1 | a single test written down before its data are read |
| LAB | 129 + 1 | that test after every selection unit of the LAB ledger, the studies that read the same gold bars included |
| Programme | 4 810 + 1 | that test after every selection unit of the programme (L5's total of 2026-12-25 for production, plus the LAB) |

Every smallest effect and every history is shown for all three. The correction is Bonferroni, 5 % divided by the units. A later study names its family in its own plan. For the next multi-asset plan the code asks for at least 23 earlier units (12 multi-asset, 7 volatility, 4 T1); that is its floor, not a reason to choose the smaller family.
The intervals of point 1 are for reading and are no tests, so nothing is corrected there.

## What the result may and may not do

* Every cell gets a cost class by its break-even: **LOW** up to 55 %, **MIDDLE** up to 60 %, **HIGH** above, **IMPOSSIBLE** when even a rule that is always right would not pay its costs. The limits are a convention fixed before the run, no evidence, and
  a class says nothing about the history needed.
* A cell that is LOW in both windows, and whose years needed exist and can be had, is a place where a question may be asked. A hypothesis still needs its own reason, plan, count and approval.
* A cell that is HIGH or IMPOSSIBLE in both windows is a reason not to spend a trial there, unless the idea explains why its trades are much larger than usual.
* There is no GO and no NO-GO. One run, no second cut of the same data.

## Tests

`tests/test_feasibility_map.py`, 17 tests, synthetic only. They show that:

* known sizes and costs give the right ratio and break-even, and a rule right exactly as often as the break-even earns nothing;
* no direction enters: a trend, and the same bars turned around one by one by a coin, give the same figures;
* an effect of the smallest visible size is found in about 80 % of 300 worlds, for both cases, with moves that a whole day has in common;
* volatility that lasts leaves far fewer independent sizes than bars, and more tests need more history;
* a cost above the move is IMPOSSIBLE, and Standard costs that hold a commission are refused;
* the module that defines a session is bound by the plan; a run needs its exact sha256, starts once (also from another copy of the repository) and is used up when it breaks;
* a run waits while another started study has no line in the ledger, and only released periods are named.

## Command

```bash
uv run python -m tools.research.feasibility_map plan --ticks DIR --data DIR --costs FILE --out plan.json     # counts bars, measures nothing
uv run python -m tools.research.feasibility_map run  --ticks DIR --data DIR --costs FILE --out docs/evidence/feasibility-map/RESULT.json --approve-sha256 34eb644c23d5ddee746bf27a0d4def5ad4c3b906069c08cd67dd4638b3025ada
```

On the operator's computer, about three minutes, once. No server, terminal, purchase or AI call is used.

1. The operator approves the exact sha256 above. Any change of the code, a file, a cost or the count of the ledger gives another sha256, and the run refuses.
2. A start mark is written in `docs/evidence/ledger` and beside the tick files; either one stops a second run.
3. The line in `LAB_LOOKS.jsonl` is written right after the run, **also when it fails**: until then the open mark refuses the next multi-asset plan.
4. The result gets its record in the knowledge register with the verdict `DIAGNOSIS`, and its entry in `tests/test_knowledge_documents.py`.

## Trend on H4 and D1: nothing changed

Checked on 2026-12-30 against [OD-56](DECISIONS.md#od-56): the usable history is the same (the last dataset was registered on 2026-12-21), no period changed its class, and no dated swap history exists (`SWAP_RECORDED_SINCE` is empty).
The conditions for reopening are not met, so the analysis is not repeated.
