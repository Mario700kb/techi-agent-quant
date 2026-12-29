# Research intelligence, cycle 1 (2026-12-29)

One package for four recommendations of the assistant (`7f53df33`, `edd8bf82`, `ebb9e8c0`, `a46a6ada`), approved for development by the operator ([OD-62](DECISIONS.md#od-62)). LAB and development line only:
no historical study was run, no price was read, no data was collected, exported or bought. No earlier NO-GO changes. The package was installed on 2026-12-29 (UTC) with
v03.43.0-rc1 after a separate approval ([record](../evidence/deploy/V03430_RC1_DEPLOYMENT.json)).
The one experiment it proposed, T1, was approved on its own and run once on 2026-12-29 (section 5).

## The six answers

| Question | Answer |
|---|---|
| Do we have ticks that research may use? | **Yes, but not from our broker.** HistData bid and ask ticks of 2018 to 2021 are development data and already stored. Every broker tick we could reach is of 2026: burned or protected |
| Should we start to collect ticks? | **Not now.** T1 ended as a NO-GO, so by its plan no collection is built |
| Can S7 be tested in a valid way? | **Not as it was written.** It confirms the candle signals that are closed (OD-57), and its fills need broker ticks of a development period, which do not exist. The question underneath it was tested as T1: NO-GO, so S7 is closed |
| Is the judging code right now? | **For L1 to L4, yes on synthetic worlds** (figures below). L5 and L6 are corrected too (sections 6 and 7): none of the six recorded defects is open |
| What does MFE/MAE tell us? | Whether losing trades were ever in profit, how far winners went against us, and what the costs took. It is a diagnosis: it finds no edge and may not choose a stop or a target on the same data |
| Which experiment comes next? | **T1: does the order of the ticks inside a minute say more than the candle?** Run once on 2026-12-29: **NO-GO** ([result](#result-2026-12-29)). No next experiment is proposed on these ticks |

## 1. The data

Read-only audit by file names, sizes and recorded counts; no tick and no bar was opened.

| Source | Period | Bid/ask, time | Class | Usable for |
|---|---|---|---|---|
| Gateway and API memory | last 20 000 ticks | both, milliseconds | H | the live engine only; never stored |
| `tick_hour` in the database | from 2026-12-20 | counts, spread and gaps per hour, no tick | H | quality of the stream |
| Terminal 870, its own files | April 2026 on, about 570 MB | both, milliseconds | C until 2026-08-09, then H | nothing in development |
| **HistData ticks** on the server | **2018 to 2021**, 48 months, about 1.0 GiB | both, milliseconds; one constant spread until November 2018 | **D** (reserved) | the order of prices; **never our cost or our fill** |
| HistData ticks, 2022 and 2023 | 24 months | both | V, reserved | closed |
| Broker M1 (870) | 2024-01-01 to 2025-09-25, 615 940 bars | bid bars and a minimum spread | D, quarantined | waits for the operator; stays in quarantine |

* **M1 is not ticks.** A one-minute bar gives four prices and not their order. It cannot say whether a stop or a target came first, nor what a fill cost.
* **Correction:** the plans of 2026-12-21 and 2026-12-25 say that no eligible ticks exist. That is right for the broker. The HistData ticks were stored on 2026-12-03 and only their M1 bars were ever used.
* **The live stream of 870** (2026-12-21 to 2026-12-29): 0.4 to 0.6 million ticks a full day, alive 96.6 to 99.99 % of the time, no number missing inside a stream, one to six reported losses a day at reconnections.
* **Replay:** `tick_replay.py` replays ordered ticks (synthetic acceptance only); a loader for the HistData files exists (`acquisition/ticks.py`), a job that joins the two does not.

**Storage of a prospective collection** (calculation only: 600 000 ticks a trading day, 258 trading days a year; the second figure is twice the rate, for wilder months):

| | 30 days | 90 days | 365 days |
|---|---:|---:|---:|
| Ticks | 13 M | 38 M | 155 M |
| Raw, 28 bytes a tick | 0.3 / 0.7 GiB | 1.0 / 2.0 GiB | 4.0 / 8.1 GiB |
| Compressed, about 12 bytes | 0.1 / 0.3 GiB | 0.4 / 0.9 GiB | 1.7 / 3.5 GiB |

The server has 24 GB free, so space decides nothing. What decides is the class: every tick from now on is protected. A collection would have to be stored sealed and unread, and needs a written OD-07 decision
and a new version of the span register. Until then the volume of terminal 870 must not be rebuilt without its tick files.

## 2. The judging code

L1 to L4 of [SF_EDGE_DISCOVERY_1.md](SF_EDGE_DISCOVERY_1.md) are corrected in `factors.compare`, `market_run.doubles` and their callers. Synthetic worlds only, 400 for each case, the truth known beforehand.
Limits written before the first run: at most 7.2 % false results at a nominal 5 % (two standard errors above it), and at least 80 % of true effects found.

| | What it does now | False results before | False results now | True effect found |
|---|---|---:|---:|---:|
| L1, a rule that is an hour | is compared with the other hours of its weekday, not with itself | could never pass | 1.8 to 4.5 % | 99.8 % |
| L2, an event on many days | the control needs 30 days without the event; an event of every day is compared with the rest of its day | 45.3 % | 4.0 to 5.5 % | 100 % |
| L3, M15 | the control is the same hour **and minute** | 96.3 % | 2.5 to 4.5 % | 100 % |
| L4, the control's own error | is part of every interval and p-value, by day | up to 12.7 % | 4.8 to 6.0 % | 98.5 % |
| Overlapping and following signals | a day is one draw | not measured | 3.2 and 4.8 % | |
| Many looks at once | Benjamini-Hochberg over every row | not measured | 0 of 40 worlds | |

* **No usable control means no answer** (p = 1, INCONCLUSIVE), never a comparison with zero. An event on 95 % of the days gets no answer; before, 39 % of such worlds had a false one.
* **Costs count every event**, also one without a control.
* **Two independent reviewers broke the first versions** with worlds of their own: a control bent by the price itself, costs that vanished, an hour not recognised on the London or UTC clock. Each case is corrected and is now a test
  (`test_judging_code.py`). The second reviewer then found the corrected code sound, with the limits below.
* **Known limits.** Hours held for eight hours: the comparison with other hours alone still gives 7.7 % on one market; together with the second condition of a verdict 1.0 %. A side chosen anew on every day has no control and gets no answer.
  An event of every day in a market with a very strong steady trend (12 bp a day) and calm nights: 11.8 % false, 5.4 % at 4 bp a day. A rule that is an hour but misses 4 % of its entries is refused in 8 % of one-year worlds and in half of the
  four-month ones: check the count of compared trades before reading "not shown". A rule that trades at every hour while a price state lasts can be taken for an hour in a short sample (9.5 % at one year).
* **No study was judged again** and no NO-GO changes. L5 (the count of started plans) and L6 (the cap of the shared risk) were corrected afterwards (sections 6 and 7).

## 3. MFE and MAE

`research_engine/excursions.py` (`techi-dev-excursions/1`) reads the finished trades and the same bars. The engine does not know it: all 14 pinned strategies give the same document with and without it.

* For every trade: the best and the worst move in R and in ATR14, the time to each, the holding time, spread, slippage, commission, swap, gross and net. Bid for a BUY, bid plus the modelled spread for a SELL.
* **Each figure is a pair `[certain, possible]`**, because a bar hides the order of its prices. An exit inside a bar makes the second figure larger than the first; the times are intervals. Nothing is accurate to a tick. On synthetic
  paths whose true order is known, the truth lay inside the pair in every trade checked (a second, independent check: 46 668 trades). Minutes missing from the data were not seen by anybody: such a trade carries `unseen_minutes`,
  and its pair bounds only what the bars hold.
* For ordered ticks `of_replay` gives one figure and milliseconds.
* Where: `excursion_list` in the run's result and a summary in `development_diagnostics.excursions`. Not a gate, not a lesson, not visible to a generator. Runs recorded before have none and are not repeated.

| It can say | It cannot say |
|---|---|
| Losers that first reached 1 R: the exit deserves a hypothesis | that another exit would have paid: this needs a new, counted test |
| Losers that were never above the fill: the entry has no information | that the entry is good because the MFE is large: a random entry has a large MFE too |
| Costs in R against the move that was on offer | the real cost of a fill: spreads in a backtest are modelled |

## 4. Evidence first

A rule of the process, not a block ([OD-62](DECISIONS.md#od-62)). Before a separate session writes a draft, the operator's card shows the recorded studies of the idea, the baseline fixed beforehand, that the
work is exploratory, and the closed family if it belongs to one. An idea tested on this market needs a written reason what is new. An idea without a positive study passes. Every way to a counted test names the closed family, the baseline and the studies; the approval of such a test
(password and code) is the operator's own decision and is recorded as such. The session itself still gets the four closed choices only, so no result shapes a rule. Trials are counted as before.

## 5. The next experiment: T1

**Question.** In the last 60 seconds before a decision the bid ticked up and down. Does that order predict the next 1 or 5 minutes by more than what the candle of the same minute already shows, and by more than our cost?

| | |
|---|---|
| New information | the order of the prices inside the minute; no study here has used it. Holding under 5 minutes and ticks are named "not measured" by OD-57, so no closed family is reopened |
| Data | HistData ticks, 2018-12 to 2019-12 and 2020-01 to 2021-11, two windows, never added up. No broker file, no 2022 or 2023, nothing after |
| Event | share of up-ticks minus down-ticks in 60 s, in its highest or lowest tenth of the last 20 sessions; London and New York hours; entry one second later at the next tick; windows never touch |
| Baseline, fixed now | minutes without an event, same London hour and minute, same third of the last minute's own move: the candle's part is taken out |
| Cost | the recorded profile of our account (`cp-0004`): 0.47 USD at the overlap, about 2.6 to 3.7 bp at the prices of those years |
| Units | 2 horizons x 2 windows = **4 counted units**, one run, both directions judged together |
| GO | net of cost the lower 95 % bound is above zero in both windows for one horizon, after the correction for 4 units |
| NO-GO | the upper 95 % bound of the move is below the cost in both windows for both horizons |
| Otherwise | INCONCLUSIVE, no variant |

**Power.** Written before the count, with 1 500 to 3 000 events a window: the smallest effect found with 80 % is about 0.2 to 0.7 bp. The count gave more events (below), so the test sees less than that. The cost is 2.6 to 3.7 bp. An effect large
enough to trade cannot be missed, so either answer is worth having.

**What is expected:** a NO-GO is more likely than not. An effect must be several times larger than what the test can see before it pays. The value is the decision it settles:

* **NO-GO:** S7 is closed, no tick collection is built, and Scalping has no unmeasured entry idea left on the prices we own.
* **GO:** one written hypothesis, no strategy yet, and then a reason for a sealed collection of broker ticks, because another feed never proves our fill.

### The script (2026-12-29)

The operator approved the plan on 2026-12-29. `tools/research/tick_order_study.py` holds it; the 36 files are copied and equal to their recorded sha256.

Fixed while writing it, before any result. None of it makes a GO easier:

| Point | Rule |
|---|---|
| Price of the outcome | the middle of bid and ask: a bid moves when only the spread changes |
| Direction | continuation and reversal are judged as one two-sided unit; a NO-GO needs both below the cost |
| The candle | three classes let a part of the candle's own effect through (measured on synthetic worlds). A GO also needs the edge against 100 classes of the last minute's move above the cost, a NO-GO needs it below |
| Least activity | 10 changes of the bid in the minute; the next tick within 10 seconds |
| Before the start | at least 1 000 events with a control in each unit, 80 % with a price and 80 % with a control; else nothing starts |

**Synthetic test**, 100 worlds a case with the script's own verdict:

| World | Verdict |
|---|---|
| Nothing; an effect of a quarter of the cost | NO-GO 100 of 100, each |
| Only the hour of the day; a lasting trend | NO-GO 100 of 100, each |
| Twice the cost, with the ticks and against them | GO 100 of 100, each |
| Exactly the cost | INCONCLUSIVE 100 of 100 |
| Only the candle, its effect above the cost | INCONCLUSIVE 100 of 100, no GO |

An independent reviewer found no look-ahead and nothing that makes a GO too easy; what the review did find is corrected and tested. **Known limit:** when whole weeks lean to one side, the interval is too narrow (about 5 % instead of 0.6 % a side), at a size of 0.25 bp, far
below the cost.

**The plan is sealed:** [PLAN.json](../evidence/tick-order/PLAN.json), sha256 `fcd95177afd3cd46ba3f36557c3e8847f16b2fd19db4ee783e7f1666960e8afa`. It binds the rules, the code, the 36 files, the costs and these counts:

| Window | Horizon | Events | With a price | With a control |
|---|---|---|---|---|
| 2018-12 to 2019-12 | 1 minute | 31 260 | 29 731 | 29 606 |
| 2018-12 to 2019-12 | 5 minutes | 18 125 | 17 279 | 17 181 |
| 2020-01 to 2021-11 | 1 minute | 58 544 | 58 254 | 58 254 |
| 2020-01 to 2021-11 | 5 minutes | 33 717 | 33 562 | 33 562 |

The run needed the operator's approval of exactly this sha256. It starts once; after a result there is no variant and no second run.

### Result (2026-12-29)

**NO-GO in all 4 units.** The operator approved the sha256, the script ran once without a fault. The order of the ticks says almost nothing about the next 1 or 5 minutes: at most 0.085 bp, against a cost of 2.8 to 3.7 bp. The largest edge is 3.0 % of its cost.

| Window | Horizon | Edge against the control | Cost | Best case after cost, continuation | Best case after cost, reversal |
|---|---|---|---|---|---|
| 2018-12 to 2019-12 | 1 minute | 0.020 bp | 3.7 bp | -3.55 bp | -3.59 bp |
| 2018-12 to 2019-12 | 5 minutes | 0.021 bp | 3.6 bp | -3.51 bp | -3.54 bp |
| 2020-01 to 2021-11 | 1 minute | -0.018 bp | 2.8 bp | -2.80 bp | -2.77 bp |
| 2020-01 to 2021-11 | 5 minutes | 0.085 bp | 2.8 bp | -2.64 bp | -2.81 bp |

"Best case" is the upper bound of the interval, corrected for 4 units. A positive edge is continuation. The finer check against the candle says the same in every unit.

* **What follows, as fixed before:** S7 is closed, no collection of ticks is built, no variant. 4 units are added to the [record of LAB looks](../evidence/ledger/LAB_LOOKS.jsonl).
* **What it does not say:** S7 itself was never run on candle signals. The ticks are another feed than our broker's. Other uses of ticks, such as size, speed or the spread, were not measured.
* Files: [RESULT.json](../evidence/tick-order/RESULT.json), sha256 `30f202c3cf17466d82290a323ff303f471eb2c5404e3295d50023c261d7abc06`; averages and counts only, no tick and no price.

## 6. L5: the count of earlier trials (2026-12-29)

A multi-asset plan is corrected for every unit tried before it: the more was tried, the stronger one result must be. `multi_asset.started` counted only the marks of multi-asset plans in one folder.

| | Before | Now |
|---|---|---|
| Counted | marks of multi-asset plans | every line of [LAB_LOOKS.jsonl](../evidence/ledger/LAB_LOOKS.jsonl), whatever study made it, and a multi-asset mark whose line is not written yet; each plan once |
| Earlier units for the next plan | 12 | **23** (multi-asset 1: 12, volatility: 7, T1: 4) |
| Programme after study 1, the volatility check and T1 | 4 799 units, 5 835 executions | **4 810 units, 5 858 executions** |
| A study that started and has no line | not noticed | the next plan is refused until its line is written |
| The record is missing or unreadable | not noticed | the next plan is refused |
| A line or another start appears while a plan runs | not considered | the plan keeps the count of its own start |

* **It only makes the test stricter.** On synthetic results a lucky market (p = 0.003 alone) passed with an empty record and does not pass after 23 earlier units; a clear effect still passes.
* **No verdict changes.** Study 1 was the first plan after the starting total, so its own count was right. No study was judged again.
* An independent review found two ways to break the first version (a running plan could lock itself out, an unfinished line could lower the count); both are corrected and tested.
* **Limits:** all marks belong in one folder, a start in another folder without a line is not seen; a study writes all its lines at once; a plan is judged by the count of its start, so it is run right after it. The starting total holds the production ledger of 2026-12-25 (4 681 units). Later production trials are not in the programme's total; the correction does not use that total, only the 23.

## 7. L6: the cap of the shared risk (2026-12-29)

`portfolio.replay` asks how many trades on several markets may be open together: 0.25 % each, at most 1 % in total and 0.5 % per factor and per group. The caps followed the balance of the moment, the open trades kept the money of their
entry. After one booked loss, three open trades and a fourth came to 1.002 %, and the last permitted place was refused.

* **Now** a trade fills the caps with its share of the balance at its own entry. What other trades won or lost neither closes a place nor opens one; who enters no longer depends on the results, unless the balance is gone (tested on random sets of trades).
* **The other side of it:** after booked losses the open risk, measured on the smaller balance, can lie a little above the cap: 1.002 % in the example, 1.02 % after ten losses in a row while three trades stay open. `most_open_risk` shows it.
* **Known limit, older than this change:** with a factor cap below the group cap, a trade that offsets another one can end and leave the factor above its cap, unreported. The limits in use (both 0.5 %) do not allow it.
* The replay is a LAB report (`techi-portfolio-replay/2`), no criterion of a verdict. Its figure in study 1 stays as recorded under `/1` and was not computed again. No live limit is read or changed.

## Not done, on purpose

No NO-GO was judged again. No new module, page or worker is proposed.
