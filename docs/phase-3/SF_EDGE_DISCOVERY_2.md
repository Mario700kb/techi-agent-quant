# Edge discovery, cycle 2 (2026-12-30)

Decision [OD-64](DECISIONS.md#od-64), AQ #38. Two directions, kept apart: ProScalping (seconds to minutes) and Smart Intraday. The threshold of [cycle 1](SF_EDGE_DISCOVERY_1.md) stays: a published effect must exceed our
cost plus what the history can show, or no trial is spent on it.

**State: NO QUALIFIED CANDIDATE.** One question was new, cheap and measurable: what follows a burst of ticks (T2, section 5). The operator approved its plan by sha256; it ran once on 2026-12-30: **NO-GO** ([result](#result-of-t2-2026-12-30)).

## 1. Methods and frameworks (public repositories and papers, read on 2026-12-30)

| Project | Verdict | Why |
|---|---|---|
| StratArena | IMPROVEMENT, later | A "trade one bar late" check finds wrong timestamps. It needs a finalist; there is none |
| llm-backtest-framework | INSUFFICIENT EVIDENCE | No code was published yet |
| hftbacktest, LOBFrame | NOT APPLICABLE | They need an order book; spot gold gives us bid and ask only |
| Qlib, AlphaGen | NOT APPLICABLE | They rank many stocks against each other |
| NautilusTrader, freqtrade, QuantaAlpha | ALREADY IMPLEMENTED | Event replay, look-ahead checks, mechanism and lineage control exist here |
| RD-Agent | REJECTED | By default its loop is shown results of the test period |
| Public XAUUSD bots, two CodeBase experts | REJECTED | Grid, recovery lots, or no evidence |

No new tradable mechanism for gold was found, and no reason for another generator. No code was copied. Two findings about our own judging go to the operator as proposals, because they concern gates (section 6).

## 2. Public gold robots (public pages, read on 2026-12-30)

Twelve robots were read. **None shows a proven advantage**; almost all are one idea: stop orders at recent highs and lows, a tight stop, a fast trailing stop. `t` counts all trades of a day as one.

| Robot | Record | USD per ounce and trade | t by days | Verdict |
|---|---|---:|---:|---|
| Gold Beaver (scalper preset) | 9 weeks, 172 trades | +0.71 | not shown | INSUFFICIENT EVIDENCE |
| ScraperGold Classic | 13 weeks, 376 | +0.82 | 1.8 | NEW RESEARCH MECHANISM (the mechanism, not the robot) |
| Golden Spiral | 3 weeks, 31 | +0.34 | not shown | INSUFFICIENT EVIDENCE |
| Dark Vega | seller's claim only | not shown | not computable | INSUFFICIENT EVIDENCE |
| The Gold Space | 12 weeks, 172 | +1.58 | 2.6 | INSUFFICIENT EVIDENCE |
| Precision Gold Levels | 149 trades | -0.07 | -0.3 | ALREADY IMPLEMENTED |
| Gold Trade Pro | 169 weeks, 833 | +5.03 | 3.0 | INSUFFICIENT EVIDENCE |
| The Gold Reaper | 151 weeks, 1 444 | +3.10 | 2.4 | INSUFFICIENT EVIDENCE |
| Ultimate Breakout System, gold scalp | 22 weeks, 138 | +0.94 | 3.2 | INSUFFICIENT EVIDENCE |
| GoldWave | 328 trades | +1.47 | not shown | INSUFFICIENT EVIDENCE |
| Range Breakout EA | 110 weeks, 325 on gold | about +5.2 | 1.2 (all symbols) | ALREADY IMPLEMENTED |
| Quantum Queen | signal gone | not shown | not computable | REJECTED (grid, according to a competitor) |

* **Luck:** the best of about 1 850 signals without skill would show a t of about 3.4.
* **Broker:** ScraperGold started on three brokers in the same second and made +0.96, +0.17 and -1.13 USD per ounce (31 to 50 trades each).
* **Limits:** Myfxbook refused access, 7 of 40 signal pages were gone, trade lists need an account, and the pages do not say whether an account is real. "No grid" rests on the sellers' word.
* **The one mechanism we have not tested:** the burst while a swing level is being crossed, entered by a resting stop order. The published effect on currencies is 0.3 to 0.9 bp; our cost is 2.8 to 3.7 bp. Recorded as not measured, not recommended.

## 3. Economic surprise after US releases

**Not worth a trial on the history we have. This is not a NO-GO: nothing was measured and no price was read.**

* **Data:** the MT5 calendar keeps only the last state of each entry. Its documentation says that published figures and forecasts are corrected and that the history of changes is not provided. A forecast of 2018 read today is not what was known in 2018. It works neither in the tester nor from Python. No free, licensed series of the consensus as it stood was found.
* **Size:** most of the reaction is over in about 90 seconds. The published 30- and 60-minute responses of gold differ by at most 3 bp for one standard deviation of surprise.
* **Power:** with all 374 releases of six types, 5 to 60 minutes after the release, the smallest visible mean is 6.5 bp before cost for one test and 12.2 bp at the programme's count. The cost is 2.1 to 3.7 bp, more right after a release. An assumed volatility of 45 bp stands behind these figures.
* **What this closes, and what not:** this one question, on this history. Macro information as such stays open (OD-65). None of the figures below read a price.

**Where the 6.5 bp come from.** It is the smallest mean that a test of 374 releases sees four times out of five: 2.80 x 45 bp / √374. Each cause alone:

| Cause | Smallest visible mean if it changes | Weight |
|---|---|---|
| Assumed volatility after a release (1.5 times the usual) | 4.4 bp at 1.0 times, 8.7 bp at 2 times | largest; can be measured only with prices |
| Number of releases: weekly jobless claims added (611) | 5.1 bp | second |
| Historical coverage: 2018 to 2025 without a gap (544) | 5.4 bp; needs the closed years 2022 and 2023 | second |
| The same from 2010 (1,088) | 3.8 bp; needs years that are already used up | not available |
| Statistical dependence | at most 0.1 bp: releases are days apart, those of one minute count once | none |
| Releases without a surprise (about 27 %) | 7.6 bp: they carry no information | makes it worse |
| Cost model | nothing. The cost of 2.1 to 3.7 bp comes on top | separate |
| No data as they stood at the time | nothing. It is a second, separate obstacle: without them the surprise itself is wrong | separate |

**How many releases a true effect needs** (six types give about 68 a year): 2.4 bp needs 2,759 (40 years), 3 bp 1,766 (26 years), 5 bp 636 (9 years), 8.6 bp 215 (3 years).

**What would make it feasible:** a published effect of at least 9 to 10 bp after the first five minutes; or the first five minutes themselves, where published reactions are 12 to 17 bp. The second needs three things we do not have: the consensus as it stood, the figure within a second or two, and our own broker's ticks and spread around releases.
None of them grows by itself: the platform stores no tick (T1 closed their collection). A series of the consensus and a fast figure would be a purchase, and a collection of ticks a new decision: both are the operator's.

**Inventory of the MT5 calendar (2026-12-30, read only).** Neither terminal holds calendar data on disk, only the news cache; no program of ours reads the calendar. It answers only to an MQL5 program inside a terminal, not to Python and not in the tester. How many releases it holds, and with how many forecasts, is therefore **not measured**.
Measuring it means running a read-only program in a terminal. That is a step of the operator, and even a complete calendar would not remove the obstacle of corrected forecasts.

## 4. Market regimes, Fusion, exits

* **Regimes:** no study is proposed. No result of ours shows that knowing the regime adds to a decision, and a classification without that is a picture. The one gap found: the regime word of the models is never compared with the calculated state. That would be a quality check, not an edge.
* **The five agents:** the OD-07 scorecard goes on unchanged. Until it has its sessions nobody can say which agent adds information.
* **Exits** (partial, trailing, time): no entry has an advantage to manage. The recorded ENTRY and EXIT shadow experiments go on to their 50 pairs. An exit cannot create an expectancy the entry does not have.

## 5. ProScalping: what can still be asked

| Idea | State |
|---|---|
| PS-01 tick intensity, PS-03 speed and acceleration, PS-04 response to a shock | One question, one event: T2 below, NO-GO |
| PS-02 bid and ask dynamics | Blocked. The spread in HistData is the vendor's, not our broker's; a rule read from it would describe the vendor |
| PS-05 moments in which a trade can pay | A diagnosis inside T2, without a unit or a verdict |
| PS-06 between sources | Blocked by the licence of the COMEX data, and the clock of HistData is known to the hour, not to the second |
| 5, 15 and 30 seconds | Not asked. A whole minute moves 1.2 to 1.9 bp on average against a cost of 2.8 to 3.7 bp |

### Experiment T2: what follows a burst of ticks?

**Question.** Within 15 seconds the price moves far and many ticks come. Does it go on or turn back in the next 1 or 5 minutes by more than our cost?

| | |
|---|---|
| New information | size, speed and number of ticks inside 15 seconds. T1 read only the order of the ticks, S03 closed M5 bars, the COMEX study another market. Holding under 5 minutes and ticks are named "not measured" by OD-57, so no closed family is reopened |
| Data | HistData ticks, 2018-12 to 2019-12 and 2020-01 to 2021-11, two windows, never added up. No broker file, nothing from 2022 on |
| Event | every 15 seconds, 07:00 to 20:00 London: the move is in the largest 0.5 % and the number of ticks in the busiest 10 % of the last 20 sessions. Windows never touch |
| Entry and exit | the first tick one second after the decision, and 1 or 5 minutes later; middle of bid and ask |
| Baseline | the same London hour and minute on at least 30 days without an event in that minute |
| Cost | the recorded profile of our account (`cp-0004`), about 2.8 to 3.7 bp at the prices of those years |
| Units | 2 horizons x 2 windows = **4 counted units**, one run, continuation and reversal judged together |
| GO | the lower bound after cost is above zero in both windows for one horizon and one direction, and three checks agree: an entry 3 seconds after the decision, the move without any control, and the bound itself. In all three the error of the source's quotes is taken from every trade |
| NO-GO | every upper bound is below the cost, also with that error given to every trade |
| Otherwise | INCONCLUSIVE, no variant and no second run |

**Power, with assumed volatility.** The smallest edge after cost that ends in a GO four times out of five is about 0.9 to 1.5 bp at 1 minute and 2.0 to 3.7 bp at 5 minutes. If 2020 and 2021 behaved like weeks of crisis, the 5-minute unit can end INCONCLUSIVE even without any effect.

**What is expected:** a NO-GO is more likely than not. The published effects are smaller than our cost.

* **NO-GO:** measured is this one event (15 seconds, largest 0.5 %, busiest 10 %, held for 1 and 5 minutes). By rule, not by proof, size, speed and number of ticks are then closed as entries at the cost they were judged with, and no ProScalping engine is built. In
  2024-2025 the same dollars were only about 2.1 bp; the result says for each unit whether the upper bound of the edge lies above that.
* **GO:** one written hypothesis, no strategy. Another feed never proves our fill, and wrong prices on both sides for more than three seconds would look the same; a collection of broker ticks needs its own decision (OD-07).

**Quotes out of place.** When one side of the source's quote is out of place for some seconds, too far out or too far in, the middle is wrong by exactly as much as the half spread differs from the usual one. Nobody can trade that move. Usual is the
median of the quiet decisions of the same day and hour (of the day, or of the window, where those are fewer than 20). The size of the difference at the entry plus the size at the exit is the error of a trade: a GO must hold with all of it taken away, a NO-GO with all of it added; what depends on it is INCONCLUSIVE.
Both sides wrong at once, or one side or the other out of place through most of an hour, cannot be told from a real move on one feed: a GO and a NO-GO keep that doubt. A last quote that is wrong before the decision only makes a false event (at most about 3 % of them, calculated); it thins a real effect.

**Synthetic test**, 20 whole worlds a case with the script's own verdict, repeated after the third review; the spread changes from quote to quote as it does in the source:

| World | Verdict |
|---|---|
| Nothing; a quarter of the cost; only wilder prices after a burst; only the hour of the day; both sides of the quote wider after a burst | NO-GO 20 of 20, each |
| A lasting trend | NO-GO 19, INCONCLUSIVE 1 |
| Twice the cost, going on and turning back | GO 20 of 20, each |
| Exactly the cost | INCONCLUSIVE 20 of 20 |
| An effect that is gone after three seconds | INCONCLUSIVE 20 of 20 |
| One side of the source's quote too far out for some seconds: alone, with a real return just below the cost, with a real continuation of twice the cost | INCONCLUSIVE 20 of 20, each (judged from 400 events on, because their bursts are fewer) |
| One side out of place at every event, with a real return of 0.9 times the cost: always in; in or out by chance; always out, with some days of wide spreads | INCONCLUSIVE 20 of 20, each |
| One side too far in at every event, with a real continuation of 1.05 times the cost | INCONCLUSIVE 20 of 20 |

**Independent validation, three times.** The first reader rebuilt the study from the text of the plan; no look-ahead and no index error were found. Quotes that are wide on one side gave a false GO, and a check was added. The second reader showed that with a real move just below our cost
they still did, and that they could hide a real continuation behind a NO-GO. The third showed the same for a side that comes in, because a narrower quote was set against a wider one. Now the size counts, at each end; the third reader checked that again and found nothing open. All these cases are tests. Thirty wrong versions of the script were tried and the tests catch all of them. Two earlier
seals (`4aa9400e…`, `366d658d…`) were never run and are void.

**The plan is sealed:** [PLAN.json](../evidence/tick-burst/PLAN.json), sha256 `3750796a18e49ce1c086727b40289522a2dee16013b21b71d1777350160524a2`. It binds the rules, the code, the 36 files, the costs and these counts. The prices after an event were not looked at.

| Window | Horizon | Events | With a price | With a control |
|---|---|---:|---:|---:|
| 2018-12 to 2019-12 | 1 minute | 2 675 | 2 672 | 2 672 |
| 2018-12 to 2019-12 | 5 minutes | 1 954 | 1 947 | 1 947 |
| 2020-01 to 2021-11 | 1 minute | 5 358 | 5 358 | 5 358 |
| 2020-01 to 2021-11 | 5 minutes | 3 681 | 3 679 | 3 679 |

The power above assumed 1 100 to 1 750 events a window; there are more. The error of the quotes, read before the decisions only, will cost a verdict about 0.2 bp in the first window and 0.4 bp in the second: a GO needs that much more. The source's spread
is nearly the same at the events as at other times: 2.21 against 2.06 bp and 2.37 against 2.37 bp.

The run needed the operator's approval of the exact plan sha256. It starts once; after a result there is no variant and no second run.

### Result of T2 (2026-12-30)

**NO-GO in all 4 units, for continuation and for reversal.** The operator approved the sha256, the script ran once without a fault ([RESULT.json](../evidence/tick-burst/RESULT.json)). After a burst the price moves two to three times as far as usual, but not in a direction the burst
tells: the largest edge is 0.46 bp, 13 % of its cost, and every interval of the edge contains zero.

| Window | Horizon | Events | Edge before cost (interval), as a continuation | Cost | After cost: continuation | After cost: reversal |
|---|---|---:|---:|---:|---:|---:|
| 2018-12 to 2019-12 | 1 minute | 2 672 | 0.05 bp (-0.24 to 0.34) | 3.52 bp | -3.47 bp | -3.57 bp |
| 2018-12 to 2019-12 | 5 minutes | 1 947 | 0.46 bp (-0.14 to 1.06) | 3.52 bp | -3.06 bp | -3.99 bp |
| 2020-01 to 2021-11 | 1 minute | 5 358 | -0.16 bp (-0.57 to 0.20) | 2.70 bp | -2.87 bp | -2.54 bp |
| 2020-01 to 2021-11 | 5 minutes | 3 679 | 0.06 bp (-0.48 to 0.61) | 2.71 bp | -2.64 bp | -2.77 bp |

* **Cost decides nothing here.** Also without any cost no direction is shown. The highest upper bound of an edge, with the error of the quotes given to every trade, is 1.24 bp: below the 2.1 bp that the same dollars were in 2024-2025.
* **Speed decides nothing either.** An entry 3 seconds after the decision instead of 1 changes the result by at most 0.11 bp (both with the error of the quotes taken away). There is no fast effect that a quicker machine would catch between those two moments; the first second itself was not measured.
* **PS-05, a diagnosis without a verdict:** a move after a burst is larger than the cost in 41 % (1 minute, first window) to 79 % (5 minutes, second window) of the cases. To pay the cost, the direction would have to be right in 63 % to 93 % of them. Size alone is no advantage.
* **Closed by the plan's own rule:** size, speed and number of ticks inside 15 seconds as an entry for 1 and 5 minutes. No variant, no second run, no ProScalping engine. Not measured: other events, another holding time, the quotes of our own broker.

## 6. Execution: what PAPER can and cannot say

The path from the terminal to the engine was audited on synthetic ticks: 1.09 million ticks in 400 worlds, none lost or doubled, and the clock right in every open half hour of 2027 on both known servers. **The existing collector is enough; no second one is needed.**

| Finding | Effect | State |
|---|---|---|
| A PAPER entry may use a quote from before the decision, and no order time is modelled | Entries look a little too good, most in fast moves. Counted on 2026-12-30: 59 of 199 entries of protocol 6 (30 %) used a quote from before the decision, 151 (76 %) one from before 0.25 s after it | **Corrected as protocol 7** ([OD-65](DECISIONS.md#od-65)): only a tick from at least 0.25 s after the decision fills. Protocols 3 to 6 are frozen by their sha256 and stay as they are; a running protocol 6 goes on. Protocol 7 starts only when the operator activates it |
| The hourly delay figures kept only the first 60 000 ticks of an hour | Late ticks at the end of busy hours were not seen | Corrected: an even random sample. Hours above 60 000 ticks are measured differently from before; the activation gate of Scalping reads them with unchanged limits |
| A long silence of the stream was not recorded on a position | A source that lost its data looks like a quiet market | Recorded (`longest_quiet_s`), no rule reads it |
| An hour whose ticks carry a time in the future counts as good | Only after a wrong server offset; entries are refused anyway. None of the 243 recorded hours is concerned | **Corrected:** such ticks are counted, the hour is not good and an activation is refused. What is open can still be closed, because the price itself is current |
| `event_replay` calls the source's spread "measured" | A study on HistData would use the vendor's spread. No study ever used this replay on real data, so no result is concerned | **Corrected** (`techi-event-replay/2`): a run by quotes says whose they are; those of a third party are priced with our own spread around their middle, labelled modelled |
| After a rewritten history, ticks of the same millisecond are sorted by price | The last price can be wrong until the next tick; the position is inconclusive anyway | **Corrected in the code of the gateway:** the terminal's order stands. It reaches the terminals only with a new gateway image, which restarts both terminals |

**Not measurable today:** our own slippage, order time, rejections, partial fills and depth. PAPER subtracts figures that we chose.

**Proposals about the gates (nothing changed):**

1. At 4 810 trials the rule DSR >= 0.95 lets a family without skill pass in about 0.02 % of the cases in a simulation with normal returns, not in 5 %. The Sharpe ratio it finds half of the time is 1.92 a year; a Bonferroni test on the same count finds 1.53. A calibration with heavy tails would show whether that difference is real. It would make a gate easier, so it could only hold for future candidates.
2. The count of trials can never fall, but the spread between trials in the same formula can, and with it the bar. One reading of the production value shows whether that matters.
3. The hold-out begins on 2026-08-10. Claude Opus 5.6 and Sonnet 5.6 know the world up to October 2026, so a strategy written by them has not "not seen" its first weeks. The generator's models end in June 2026. The assistant's draft sessions name only the model family.

## 7. Champion and challenger

No code. There is no candidate, and the platform already has what a comparison needs: the shadow portfolio with its pairs, and experiments that are never pooled. The rules are fixed now, before any result: the same period and the same quotes, separate virtual accounts, the platform's own minimum (`paper_completed`: 8 weeks and 100 closed trades), the criteria written down before the start, and no promotion without the operator's decision.

## 8. What was built

* **Reasons:** each verdict in the register of studies now says why: no advantage shown before costs, not enough after costs, overfitting, no power, blocked, not measured, void. No verdict was changed.
* **Ended families** in one reviewed list (`research/knowledge.py`), used by the assistant's cards, the campaign wizard and the Learning page. It warns; it blocks nothing, and no generator reads it. An entry that covers more than the closed study did is called "close to" it, never "in" it.
* **Economics of an idea** (`check_idea_economics`): cost against movement for a holding time, from the recorded feasibility map.
* **Where a strategy stands** (`get_strategy_status`): its steps, what blocks it, who acts next.
* **A hypothesis before a strategy:** an idea is written down with its criteria, its budget of trials and its stop rule before any version exists. The versions are named once, when the test begins, and a version that already has a result is refused there, and at the creation of an idea that states its criteria.

## 9. From an idea to PAPER: what is connected and what is not

One test runs the whole way with invented bars through the real services (`packages/maq-api/tests/test_edge_first_flow.py`). It says nothing about a market.

| Step | Seen in the test | Connected to the next step? |
|---|---|---|
| Idea | Criteria, budget of trials and stop rule are stored before a strategy exists | Yes: no test starts without a named version |
| Edge | The planted effect is found; without an effect it is not found; the opposite side is rejected | **No.** The measurement has no record the idea could cite, and a strategy can be registered without one |
| Strategy | Registered and named once; a version with a result is refused | Yes |
| Backtest | Real campaign and engine on other periods: the planted idea passes, the opposite one fails | By hand: the operator writes the answer into the idea |
| Validation | Every promotion and the hold-out are refused | **No.** A passed campaign is not a formal qualification; that needs a factory campaign of its own |
| PAPER challenger | Refused: `not_released` | **Does not exist.** Without a candidate there is nothing to compare |
| Learning | The loser leaves a reason, a rejected idea and lessons; no strategy, lock or gate changes | Yes. A repeated idea gets no warning before the second failure |

The budget of trials is written down and shown, but nothing stops a test that goes beyond it. Whether the edge record and the budget become binding, and whether a challenger is ever released, are decisions of the operator.

**Two defects found by this test, corrected:** a winner on invented bars was shown as eligible for PAPER (it could not be enrolled), and a file could be registered as synthetic without saying so in its own header, so that its results would have counted as development evidence. Production was checked on 2026-12-30, counts only: 5 evidence records are synthetic and all carry that label; none of the 518 others belongs to a data set registered as synthetic. No count of trials is affected.
