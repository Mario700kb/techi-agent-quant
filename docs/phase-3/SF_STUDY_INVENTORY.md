# Inventory of the recorded studies: what was refuted and what was only not shown (2027-01-02)

Asked for by the operator with decision A of [OD-70](DECISIONS.md#od-70), AQ #38.

**A reading of recorded results, not a new judgement.** No study was run again, no quote was read, no verdict or count changed. The one look at a production record is that of section 4. The older plans did not fix a useful effect beforehand, so the groups below say how far the recorded evidence reaches, nothing more. Nothing here authorizes a second run or reopens a closed family (OD-57 included).

## 1. The answer

* **G4 alone stopped no study we can check.** In the first 270 factory runs (18 versions, 15 cost settings each) G4 failed 270 times, and so did G2, the comparison with random strategies; not one run failed at G4 only ([count](../evidence/study-inventory/GATES_FIRST_270.json)). Since OD-40 G4 is only a reported figure before formal PAPER, and no later version got that far. The later studies ended at their costs, at G1 or G2, or on other years.
* **G4 would still stop the next good candidate:** it asks for a yearly Sharpe ratio of about 5.5 ([method 3](SF_RESEARCH_METHODOLOGY_V3.md)). It explains no recorded failure. It was one of the reasons why no further family was proposed on the same files ([cycle 1](SF_EDGE_DISCOVERY_1.md)).
* **Scalping on M1 and M5 is refuted for the ideas we tested,** in the hours and years tested. In the study of the single signals, T1 and T2 the highest upper bound is under half of the cost. Not measured: trades under 5 minutes on candles, Asian hours and evening, and a few signals in very volatile hours.
* **Intraday is different.** Several studies on M15 and H1 were too small to see a modest advantage. That is a gap in knowledge, not a hidden winner: most of them had poor or random results as well.
* **No strategy candidate comes out of this inventory.** The one version that deserved a look, 9eb2ce6a on H1, was looked at the same day and stays closed (section 4).

## 2. Group 1: NO-GO supported by economic evidence

"Bound" means that the record holds an upper limit of the advantage and it lies below the cost. "Loss" means a clear loss after costs without such a limit in the record.

| Study | What the record shows | Basis |
|---|---|---|
| Protocol 6 signals one by one: breakout, pullback, reversion (M1/M5, 2018-2021) | Highest upper bound 31 % of the cost (reversion, 15 minutes, 2020-2021) | Bound |
| Scalping mechanisms S01 to S05 and the control S06 (M5, 2019-2020 and 2024-2025) | Highest upper bound 46 % of the cost (shock reversion, 15 minutes, 2024-2025) | Bound |
| T1, order of ticks | Advantage at most 0.085 bp, upper bound about 0.2 bp, against a cost of 2.8 to 3.7 bp | Bound |
| T2, tick bursts | Upper bound at most 1.24 bp against a cost of 2.7 to 3.5 bp (2.1 bp at the prices of 2024-2025) | Bound |
| Scalping study 2026-12-21, 17 variants | Net -0.35 to -0.58 R a trade; about zero or below before costs. Mostly 2018; the source says it does not show whether the rules work at today's volatility | Loss |
| COMEX flow conditions, 8 | Precise enough to show an advantage as large as the stressed costs, and none was there. A smaller one is not excluded. No figure may be given here | Precision, at the stressed costs |
| Dollar and silver, hypothesis B (H1) | Net -0.142 R, t -2.05, 224 trades; negative before costs too | Loss, bound just below zero |
| Opening range on H1, six markets | Net -0.017 R over 7,629 trades, -0.057 R with doubled costs | Loss. Estimated upper bound near zero |
| News reaction R013-EV (2010-2017) | Net -0.82 R at base costs, -1.63 R under stress (t -23.5), 248 trades, every year negative † | Bound |

OD-57 rests on the 32 rows with a real signal in the first two lines; the later feasibility map agrees with it. Nothing here weakens it.

The replay of protocol 6 as a whole is recorded as a DIAGNOSIS and points the same way. The volatility forecast is recorded NO-GO: on gold its error was 8.5 % (H1) and 14.2 % (M15) below the best reference in the worst year, but three of the five other markets passed and four were needed. It is closed without a variant; it tells size, not direction.

## 3. Group 2: studies that may have been too small

"Not shown" is the exact wording for these. The record does not exclude a useful advantage; the recorded verdicts stay.

| Study | Why it cannot exclude a useful advantage | What speaks against it all the same |
|---|---|---|
| Opening range on M15, six markets, 2024-2025 | +0.013 R, interval -0.025 to +0.052 R. A true +0.03 R would have been found in a third of the cases (one-sided 2.5 %, the level of the study) | Negative with doubled costs; best single market of twelve units is not significant (corrected p 0.34) |
| Dollar and silver, hypothesis A (H1) | -0.160 R, t -1.77, 211 trades: the interval ends just above zero (+0.02 R) | Negative before costs. Close to group 1 |
| FS-1, twelve H1 factors, 72 looks | The label `REJECTED` was given without asking for a useful effect; for a real one of twice the stressed cost it is wrong in about 17 % of the cases in this design. Three were not rejected: long drift and failed London breakout `WEAK`, shock reversion `INCONCLUSIVE` † | No discovery after the correction. Long drift is the gold trend itself |
| B3 H1, H3, H5 (M5/M15, 2024-2025) | Two versions each, no interval recorded | H3 negative before costs; H5 failed under stressed costs |
| rc-0029, 20 versions on H1 | 14 were profitable. With about 100 trades G2 reaches 80 % only for an advantage of a third of R a trade (spread of 1.3 R) | All below the best random strategies; near misses are what selection without an advantage produces |
| Evolution, rc-0039 to rc-0055 | One or two years for the choice; G2 is a hard test for 100 to 150 trades | G2 passed in 5 of 60 formal runs of Research 012, about chance †. Profits follow the rise of gold |
| M15 versions 0773f5bd, 989f6590 and f8acd813 (recorded: FAIL) | 320 to 370 trades each on 2019-2020 | All three lost there, together -0.04 R a trade, -0.10 R under stress †. f8acd813 had passed development with a worst profit factor of 1.19 † |
| First 270 factory runs | 67 runs of 6 versions had a positive expectancy and an accepted drawdown, 15 of them with too few trades | All below the random benchmark |
| COMEX as a filter for Intraday | Recorded INCONCLUSIVE: too few signals changed | None |
| COMEX as a filter for Scalping | Recorded NO-GO; no interval in this repository | One exploratory run on a test signal, a required check of the data had failed |
| Research EA S01 and S02 | One month | Both negative |

**How small is too small?** The independent audit of 2026-12-22 simulated the gates: a true yearly Sharpe ratio of 1.1 to 1.7 passed development in 70 to 92 % of the cases, if the advantage is the same in every period; a strategy without any passed in 23 % †. Smaller ratios are not in its table. The record speaks against strong advantages and says little about modest ones.

## 4. Group 3: the one version looked at, 9eb2ce6a (closed)

One read-only look at its recorded runs and trades, approved by the operator and made on 2027-01-02, 15:08 UTC. No backtest, no quote, no new random strategy, no protected period; the recorded verdict stays **FAIL**. [Figures](../evidence/study-inventory/VERSION_9EB2CE6A.json), [the look](../evidence/study-inventory/version_9eb2ce6a_read.py), [the description](../evidence/study-inventory/version_9eb2ce6a_describe.py).

**Conclusion: it stays closed.** The profit is not mainly the rise of gold, but nothing shows that it is more than luck: it hangs on five trades in each period, and the samples could only have shown an advantage of about 0.65 R a trade or more.

**The rule (H1).** Buy when the close crosses above the upper Bollinger band (20, 2), sell when it crosses below the lower one; only after quiet hours (ATR14 under 0.9 of its 50-bar mean) and only with the trend (EMA20 against EMA50). Stop 1 ATR, to break-even at 1.5 ATR, trailing stop at 2.5 ATR, no target, at most 96 bars. It came out of the local evolution (rc-0053: 125 screened, 5 finalists, 4 tested).

| Base costs | 2024-2025 (used to choose it) | 2019-2020 (robustness) |
|---|---:|---:|
| Trades | 106 | 126 |
| Net, USD on 10,000 | +1,046 | +458 |
| Expectancy, R a trade, with its 95 % interval | +0.46 (-0.05 to +0.98) | +0.19 (-0.30 to +0.67) |
| The same before commission and swap | +0.49 | +0.23 |
| The same under combined stress | +0.41 | +0.07 |
| Profit factor, drawdown | 1.71, 2.1 % | 1.27, 4.3 % |
| Buy: trades, R, net | 73, +0.54, +841 | 73, +0.46, +682 |
| Sell: trades, R, net | 33, +0.30, +205 | 53, -0.19, -224 |
| Net without the five best trades | +41 | -795 |
| Largest and median result | +10.4 R, -1.0 R | +14.6 R, -1.0 R |
| Time held: median, 90 % | 2 h, 24 h | 1 h, 19 h |
| Trades closed the same day, net | 86, -1,202 | 102, -1,546 |
| Trades held over a night, net | 20, +2,248 | 24, +2,004 |
| Yearly Sharpe ratio | 1.3 | 0.5 |
| Smallest advantage the sample could show (80 % power), R a trade | 0.65 | 0.67 |

The result before spread and slippage is not available: both are inside the recorded fills.

**Is it the rise of gold?** Only in part. The existing calculation ([`from_fills`](../../packages/maq-api/src/maq_api/research/directional.py)) gives the market's own average move 20 % of the gross in 2024-2025 and 24 % in 2019-2020; the strategy was in the market 5 to 6 % of the time. Without it +826 and +320 USD remain. But the calculation draws a straight line through each period. 2019 lost (-308 USD) and 2020 won (+766), four of the five best trades of that period were buys in 2020, and the sells lost: strong trends in gold can still be the reason, and the record cannot tell.

**What the random strategies control**

| | G2 (the gate) | Second comparison (recorded, not a gate) |
|---|---|---|
| Number of trades, costs, size | Yes | Yes |
| Share of buys and sells | Yes | Yes |
| Holding time | Yes, but drawn apart from the side | Together with the side in two of three variants |
| Permitted hours, spread gate | No | Yes |
| Stop | No, exits by time | In one variant; the trailing and break-even stop in none |
| Market phase, clusters of trades | No | No |

So G2 does control direction, exposure and holding time on average. It is also as wide as it should be: the strategy's own chance spread in 2019-2020 is about 680 USD, that of G2 about 740. The second comparison is passed there in two of three variants (one of three under combined stress), but its spread is only 370 to 550 USD, because it does not copy the trailing stop. That pass is therefore no evidence against G2.

**Gate by gate**

| Gate | 2024-2025 | 2019-2020 |
|---|---|---|
| G1 expectancy above zero | Pass in all three cost settings | Pass in all three |
| G2 above 95 % of the random strategies | Pass, narrowly: 1,046 against 1,009, rank 95 %; 992 against 935; 904 against 873 | **Fail in all three:** 458 against 830, rank 86 %; 378 against 649; 156 against 346 |
| G3 drawdown | Pass | Pass |
| G4 | No recorded value. Reported only at this stage; the ratios above are far below the 5.5 it asks for | The same |
| G5 100 trades | Pass | Pass |

G2 is the only reason for the recorded FAIL.

**Has the mechanism a value for Intraday on H1 or H4?**

* **Not shown.** A breakout after quiet hours was also measured as a plain H1 signal (FS-1, a similar rule) without a discovery, and on M15 (B3 H5) it failed under stress.
* **The profit came from the few trades that ran over a night,** 20 and 24 of them. Losers are stopped within hours, so this split follows the result and does not prove that nights earn. It does mean that a version closed at the end of the day would be another strategy, without the part that paid. There is no record of one.
* **H4 was never tested:** not available.
* **It cannot be settled with our data.** At the size seen in 2019-2020 a proof needs about 1,600 trades, 24 years at this rate. 2022-2023 would add about 130 trades and could again show only 0.6 R.

**Further research on it is not justified.** No variant, no filter for its best hours or phases: those would be chosen after seeing the result. What stays useful is the lesson for plans: a rule with a tight stop and a trailing exit spreads by 2.7 R a trade, not 1 R, and needs about seven times the trades.

**Not put here:** f8acd813 and the other M15 versions (lost in 2019-2020), the opening range on DE40 (best of twelve, not significant), the dollar control (+0.041 R, t 0.46), be9dc7e3 (one day made 55 % of its result of 2024 †) and the gold part of the volatility forecast (closed). Picking the best of many after the fact is the mistake the count exists for.

## 5. Group 4: never measured

| Question | State | What is missing |
|---|---|---|
| **Direction of our own agents** | Being measured (OD-07); first useful reading about the end of June 2027, for a strong advantage only | Time |
| Shadow experiments of Fusion, Intraday PAPER | Being measured | Time; experiment S1 has no source of plans |
| Intraday exits: how often the target is reached within the holding time | Planned, never run | A plan under the new rule. Improves a strategy, gives no direction |
| Economic surprise (M5 to H1) | Not measured | Consensus as it stood at the time. Visible from 6.5 bp, published effects are smaller |
| Flows at fixed hours: Tokyo and London fixings, US close, settlement, month end; the night before news | Not measured | The published effects are below our cost, or too small for our years |
| Slow trend on H4 and D1, Shanghai premium | Parked | Long history that may be used, dated swap rates |
| Bid/ask behaviour at our own broker | Not measured | Own ticks over months, which fall under OD-07 |
| COMEX after Fusion, COMEX one minute | Not measured, closed | Licence; release of the quarantined M1 history |
| Level bursts of public gold robots, entry by ticks (S7) | Not measured | Nothing: published effect 0.3 to 0.9 bp against 2.8 to 3.7 bp, S7 closed with T1 |
| Agents by role (EXP2, PILOT1) | Written, never run | Approval of data and paid calls |
| Dollar and silver, hypothesis C | Dropped by the operator | A decision to reopen the family |

## 6. What it means for the next strategies

| | Scalping (M1, M5) | Intraday (M15, H1, H4 within the day) |
|---|---|---|
| Cost | High or impossible in every session: M5 needs 78.6 % right one-bar trades to pay its costs | M15 66.4 % (high), H1 58.0 %, H4 54.0 %; less in London/New York |
| Evidence | Tested ideas refuted | Modest advantages neither found nor excluded |
| Open path | None from candles or from third-party ticks. Only information we do not have yet | New information on H1 and H4, first of all the agents' direction |

* The shares of right trades are those of 2024-2025 on the Raw account; in 2019-2020 they were higher (H1 64.3 %, H4 57.3 %).
* **The size to look for in Intraday.** With one independent trade a day and a spread of 1 R a trade, 3.7 years of released broker data show an average of 0.08 R a trade after costs in 80 % of the cases, 5.7 years 0.07 R. That is a yearly Sharpe ratio of 1.3 and 1.0, for one single test without a correction for other trials. A plan for less than that should say so before it starts.
* **Trade count decides more than the rule.** With 100 trades the visible size is 0.25 R, with 300 it is 0.14 R (spread of 1 R a trade). With a trailing stop the spread was 2.7 R: 100 trades then show only 0.7 R, 300 only 0.4 R (section 4). Plans should ask one broad question with many events instead of many narrow variants.
* **The existing tools are enough:** sealed plan, one script on the pattern of T2, the factor comparison, the register. No new engine.

**What follows:** (1) 9eb2ce6a is closed; nothing recorded is left to look at. (2) One Intraday plan on H1 or H4 under the new rule, only if it brings new information and can see a useful effect. (3) The first useful reading of the scorecard about the end of June 2027. If (2) finds no such idea, waiting for (3) is the honest answer.

## 7. Sources and gaps

* Recorded results in this repository, above all the [knowledge register](../../packages/maq-api/src/maq_api/research/knowledge_register.json), [SF_SCALP_EDGE.md](SF_SCALP_EDGE.md), [SF_MULTI_ASSET_STUDY_1.md](SF_MULTI_ASSET_STUDY_1.md), [SF_EDGE_DISCOVERY_2.md](SF_EDGE_DISCOVERY_2.md), [SF_FEASIBILITY_MAP.md](SF_FEASIBILITY_MAP.md) and the [audit of the method](SF_RESEARCH_METHODOLOGY_AUDIT.md).
* † The figure is not in a document of this repository. It comes from the operator's local audit page or an earlier saved answer of the database.
* The detailed reports of Research 010 to 012 and of R013 are not at hand. rc-0041 to rc-0055 have no entry of their own in the knowledge register.
* **Left out on purpose:** crypto, runs that were void or ended for technical reasons (rc-0002, rc-0060), technical tests, PAPER records of Scalping (never pooled, OD-67) and the campaigns without an own record here (rc-0004 to rc-0020, rc-0030 to rc-0038). None of them gave a qualified candidate.
* Intervals, power and visible sizes marked as estimates here are calculated from recorded means, t values and counts (two-sided interval 95 %, power one-sided 5 %), without clustering where the record gives none. They are then a little too optimistic.
