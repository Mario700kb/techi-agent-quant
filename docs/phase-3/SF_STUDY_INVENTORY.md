# Inventory of the recorded studies: what was refuted and what was only not shown (2027-01-02)

Asked for by the operator with decision A of [OD-70](DECISIONS.md#od-70), AQ #38.

**A reading of recorded results, not a new judgement.** No study was run again, no price and no database was read, no verdict or count changed. The older plans did not fix a useful effect beforehand, so the groups below say how far the recorded evidence reaches, nothing more. Nothing here authorizes a second run or reopens a closed family (OD-57 included).

## 1. The answer

* **G4 alone stopped no study we can check.** In the first 270 factory runs (18 versions, 15 cost settings each) G4 failed 270 times, and so did G2, the comparison with random strategies; not one run failed at G4 only ([count](../evidence/study-inventory/GATES_FIRST_270.json)). Since OD-40 G4 is only a reported figure before formal PAPER, and no later version got that far. The later studies ended at their costs, at G1 or G2, or on other years.
* **G4 would still stop the next good candidate:** it asks for a yearly Sharpe ratio of about 5.5 ([method 3](SF_RESEARCH_METHODOLOGY_V3.md)). It explains no recorded failure. It was one of the reasons why no further family was proposed on the same files ([cycle 1](SF_EDGE_DISCOVERY_1.md)).
* **Scalping on M1 and M5 is refuted for the ideas we tested,** in the hours and years tested. In the study of the single signals, T1 and T2 the highest upper bound is under half of the cost. Not measured: trades under 5 minutes on candles, Asian hours and evening, and a few signals in very volatile hours.
* **Intraday is different.** Several studies on M15 and H1 were too small to see a modest advantage. That is a gap in knowledge, not a hidden winner: most of them had poor or random results as well.
* **No strategy candidate comes out of this inventory.** One recorded version, on H1, deserves a look at the desk (section 4).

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

## 4. Group 3: possible candidate for a look at the method

A look at the desk, from recorded results. Not a run, not a promotion, no other verdict.

**9eb2ce6a, H1, may hold over night (rc-0053). Recorded: robustness FAIL.**

| | |
|---|---|
| Why it is here | The only one of the four versions run on 2019-2020 with a profit in both periods: 1,046 USD in development (limit 1,009), 458 USD in 2019-2020 (limit 830) †. There +0.19 R a trade at the best and +0.07 R at the worst of three cost settings, 126 trades †. That number of trades shows only 0.2 to 0.3 R, so the test was weak |
| Closer to Intraday than its name | Half of its trades there were closed within one hour and 90 % within 19 hours; 17 to 19 % paid swap † |
| What weakens it | Chosen among many hundreds on the same years. In 2019-2020 its long trades won and its short trades lost †, while gold rose: that is what the market alone would do. The swap of past years is an assumption |
| The question for the look | Is anything left once the rise of gold is taken out, in both periods? If not, it stays closed. If yes, it is still no candidate: it would need fresh days and decisions B to E |

The figures of 2019-2020 come from a saved answer that names no version; it is the only H1 version run on those years.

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
* **Trade count decides more than the rule.** With 100 trades the visible size is 0.25 R, with 300 it is 0.14 R (spread of 1 R a trade; wider results need more). Plans should ask one broad question with many events instead of many narrow variants.
* **The existing tools are enough:** sealed plan, one script on the pattern of T2, the factor comparison, the register. No new engine.

**Proposed order:** (1) look at 9eb2ce6a at the desk; its recorded trades and its random comparison are in the production record, so this needs one read-only look and the operator's approval; (2) one Intraday plan on H1 or H4 under the new rule, only if it brings new information and can see a useful effect; (3) the first useful reading of the scorecard about the end of June 2027. If (1) and (2) bring nothing, waiting for (3) is the honest answer.

## 7. Sources and gaps

* Recorded results in this repository, above all the [knowledge register](../../packages/maq-api/src/maq_api/research/knowledge_register.json), [SF_SCALP_EDGE.md](SF_SCALP_EDGE.md), [SF_MULTI_ASSET_STUDY_1.md](SF_MULTI_ASSET_STUDY_1.md), [SF_EDGE_DISCOVERY_2.md](SF_EDGE_DISCOVERY_2.md), [SF_FEASIBILITY_MAP.md](SF_FEASIBILITY_MAP.md) and the [audit of the method](SF_RESEARCH_METHODOLOGY_AUDIT.md).
* † The figure is not in a document of this repository. It comes from the operator's local audit page or an earlier saved answer of the database.
* The detailed reports of Research 010 to 012 and of R013 are not at hand. rc-0041 to rc-0055 have no entry of their own in the knowledge register.
* **Left out on purpose:** crypto, runs that were void or ended for technical reasons (rc-0002, rc-0060), technical tests, PAPER records of Scalping (never pooled, OD-67) and the campaigns without an own record here (rc-0004 to rc-0020, rc-0030 to rc-0038). None of them gave a qualified candidate.
* Intervals, power and visible sizes marked as estimates here are calculated from recorded means, t values and counts (two-sided interval 95 %, power one-sided 5 %), without clustering where the record gives none. They are then a little too optimistic.
