# Edge discovery, cycle 1 (2026-12-27)

**Result: no candidate strategy, and no hypothesis is put forward for a counted run.** Five documented mechanisms were compared with our cost and history; all five are refused, the best one after an
independent review of a finished plan. **All five are recorded as NOT MEASURED:** no price of ours was used for or against them, so none is a failed strategy and none counts as a trial. No trial was used beyond the approved volatility check. Decision [OD-57](DECISIONS.md#od-57).
Order of work: mechanism, falsifiable hypothesis, information, size of the effect, cost, power, and only then a strategy. No direction was measured on a real price in this cycle.

## The threshold, set before the literature was read

A published effect is compared with what our history can show: 80 % power plus the cost of our account. Below that it is refused, however good the paper is.

| Hypothesis | Market | Published before cost | Needed here | Status |
|---|---|---:|---:|---|
| Balanced funds return to their weights at the end of the month | US500 | about 12 to 13 bp a day (derived; 16.9 bp for one standard deviation of the signal) | about 16 bp | **Not measured.** Planned, reviewed, not run |
| Japanese importers buy dollars at the 09:55 Tokyo rate on days divisible by five | USDJPY | about 1.8 bp of 2.7 on H1 bars | about 3 bp | **Not measured.** 0.7 bp would be left after cost |
| Premium in the night before payrolls, ISM and GDP | US500 | 7 bp, none measured after May 2018 | about 11 bp | **Not measured** |
| Hedging in the last half hour before the New York close | US500 | 2.7 bp a day; about 6 on large days | about 9 bp on large days | **Not measured** |
| Currency hedges of equity funds before the month-end London fixing | EURUSD, USDJPY | about 3.5 bp | 5.6 to 8.7 bp | **Not measured** |

Read and dropped earlier: overnight drift (about zero in 2021 to 2025 by its own authors), the drift before FOMC (gone after 2015), currency fixings on all days, reversal after the London fixing (gone
since the reform of 2015), oil inventories (our cost is 5.6 to 7.5 bp), gold auctions and gold's Asian hours (no usable evidence after 2015), Treasury auctions (no bond instrument).

## Scalping: no further study on completed M1 and M5 candles

* All 32 rows with a real signal are excluded from break-even at the tested costs; about 86 % of the cost is missing. A lower latency brings nothing, better exits about 10 % of the gap.
* For 15 minutes in the London and New York hours an entry needs about 58 % right sides. No basis for a protocol 7, and none for turning a losing rule round.
* Not measured, so not excluded: holding under 5 minutes, the Asian session and the evening, ticks and order book, and three groups when the M5 ATR is above about 4 to 5 USD.
* What PAPER protocol 6 can still teach is the real cost: spread, delay and slippage at the fill.

## Six markets, not six proofs

They count as about 2.7 independent ones: US500 with DE40 (+0.81), EURUSD with USDJPY and gold, oil alone. Windows that only M15 can show (1.7 years) need a true yearly Sharpe ratio above 2. A
confirmation on 2022 and 2023 alone finds a true net Sharpe ratio of 1.0 in 29 % of the cases and of 1.5 in 56 %.

## The agents

* They are five readers of one snapshot, not five sources. Of 190 analyses 71 % held a call and 8 % became a decision; one model was in 90 % of the two-agent agreements.
* With the correlation seen between votes, five agents are worth about two. Agents that know nothing give 50 % under every fusion rule; a better way of adding them up is worth about 0.3 points.
* So the question is whether one agent knows the direction. Without OD-07 that cannot be answered; with it, an agent that is right in 54.6 % of the hours is found in about half a year.
* Learning v2 and generator 9 rearrange 40 readings of gold's own bars and 2 from outside. They prevent repeats and false advice; they add no information. Nothing is changed.

## The month-end hypothesis: why it was refused

* **Mechanism:** funds that hold 60 % stocks and 40 % bonds sell stocks after a month in which they rose and buy after one in which they fell (Harvey, Mazzoleni and Melone, 2025; 1997 to March 2023, t 3.5). The other
  side is paid for tracking its weights, not for timing. It holds inside one server day, needs no financing and resembles nothing tested here.
* **Plan:** one fixed rule on US500, DE40 as a second reading, 2 units. Written and tested on synthetic prices, never run on real ones.
* **The independent review:** a true 13 bp a day would get a GO in 64 % of the cases, the source's own equation in 61 %, half of it in 17 %. 70 of the 89 months lie inside the source's own sample, so a GO would repeat the
  paper, not confirm it; an effect that ended after 2021 would still pass in 27 %. The review also found a fault that would have used up the run without a result.
* **Decision:** below the 80 % set beforehand, therefore not run. It is **not** a NO-GO: nothing was measured, the hypothesis is neither shown nor excluded. It comes back only with new information, for example a longer series of our own
  or evidence after 2023, never with another number of days or another signal.

## What this history can still show

The general finding of the cycle, more useful than any single idea:

* **A candidate needs a true yearly Sharpe ratio of about 2 after costs.** G4 with the programme's 4 806 units asks for about 5.3 standard errors (approximation, chance-level spread between the trials); 7.7 years turn that into 1.9.
  The separate confirmation on 2022 and 2023 finds a true ratio of 2.0 in 81 % of the cases and of 1.0 in 29 %. The gates are right and stay; each further backtest on the same years only raises the first number.
  *Correction of 2027-01-02: 81 % and 29 % (and the same figures under "Six markets, not six proofs") belong to one simple two-sided test at 5 % on two full years, not to the frozen protocol, which passes a true 2.0 in under 1 % of the cases ([audit](SF_RESEARCH_METHODOLOGY_AUDIT.md#4-the-confirmation-on-unread-gold-data-is-practically-impossible-to-pass)).*
* The documented effects that survive publication are below 1. So no further family is proposed on these files: another search over them would mostly find chance.
* **What adds information instead:** the agents' own forecasts, measured forward from the day OD-07 is decided (a separate boundary, not the 4 806 units), and the real cost of a fill from Scalping PAPER.

## Known defects of the judging code (LAB)

Found by the audit on synthetic worlds. The engine itself (entries, sides, costs, nights, gaps, clocks) passed 41 checks. **No recorded verdict changes:** the second to fourth make a test too easy, and every study that used
them ended NO-GO; the first concerns a kind of rule that was never run.

**L1 to L4 were corrected on 2026-12-29** and tested on synthetic worlds: [SF_RESEARCH_INTELLIGENCE_1.md](SF_RESEARCH_INTELLIGENCE_1.md), section 2. The table below says what the code did before. **L5 and L6 were corrected on 2026-12-29 as well:** same document, sections 6 and 7.

**A defect must be corrected before the next experiment that uses the function.** Such a plan is not approved without it, with a test on synthetic worlds:

| # | Where | What it does | Blocks |
|---|---|---|---|
| L1 | `cross_market` "above the random doubles" | An effect that is the same hour of every day can never pass: its doubles hold the effect | a rule that is an hour of the day |
| L2 | `factors.hour_means` | With an event on nearly every day the control is a few bars: 46 % false at a nominal 5 % | events on more than about 20 % of the days |
| L3 | `factors.outcomes`, `hour_means` | One control for a whole hour on M15: up to 80 % false | an M15 study that starts inside the hour |
| L4 | `factors.evaluate` | The control's own error is left out: 9 % false with events on 20 % of the days, 12 % on 50 % | the same as L2 |
| L5 | `multi_asset.started` | Counts its own marks only: the volatility check's 7 units are missing | the next multi-asset plan; `LAB_LOOKS.jsonl` holds the right total |

**Blocked nothing:** L6, the `portfolio` cap: after a booked loss the last permitted place was refused. It concerned the shared-risk replay only and erred on the strict side.

The correction in advance was the operator's decision ([OD-62](DECISIONS.md#od-62)). No study was judged again with it.

Bars are bids. Where the spread changes over the day, bid to bid shows a move that never happened (EURUSD from 17:00 to 20:00 New York: 1.8 bp). A raw effect is measured on the middle.

## What was refused as development

No new module, engine, worker, dashboard, generator or fusion rule. One defect of the release package was corrected: a badly written probability removed the agent's vote.
