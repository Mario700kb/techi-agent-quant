# R8 Independent statistical validation (2027-01-02)

Repository read only, commit 991beb2e. No price, ledger, protected result or server was opened. Own code and outputs: `R8_check/` (synthetic numbers only). I had read the seven reports, with their figures, before I wrote my code; `R3_sim/` was opened only after my own figures existed. From the repository I read code, documents and one recorded diagnosis (`docs/evidence/feasibility-map/RESULT.json`).
I took no part in the research. I am another session of the same kind of AI model, so shared blind spots are possible.

**Overall:** the arithmetic of the seven reports is sound: almost every figure I rebuilt agrees. The weak points are in the wording. Two source claims are wrong or unproven (C1, C2), and one derived input is wrong (C16). Several refusals say "no" or "rejected" where the evidence says "not shown".
**No hypothesis is ready for a research plan. No development is P0.**

## 1. Corrections the lead must make

| # | Report, claim | What is wrong | Correct wording |
|---|---|---|---|
| **C1** | R2 4.11: "six model families, **Kronos included** ... 0 of 160 cases beat no change" | The 160 cells are **five** models x 4 inputs x 4 horizons x 2 markets. Kronos was a separate experiment. Cycle 3 has it right ("five models"). R2 also leaves out that the data "**cannot rule out an economically relevant edge**" for the trading rule tested: the upper limit is above cost in 60 % of the Nasdaq cells | "Five pretrained models, 0 of 160 cells better than no change on two US index futures; Kronos, tested apart, was not better either. The authors say an edge above cost is not excluded. Nothing on gold." Class: NOT SHOWN |
| **C2** | R2 4.13: a planted cheat "passes both the deflated ratio **and PBO**" | The abstract says so. The body shows only the deflated ratio (1.00). No PBO of the cheat is reported, and the cheat was kept **out** of the trial ledger from which PBO is computed | "A planted look-ahead with a Sharpe ratio of 35 passes the deflated ratio (shown). The abstract says it passes PBO too; the paper shows no figure for that" |
| **C3** | R4 1 and 9: "**Nowhere** with this infrastructure"; "under 30 seconds cost excludes it" | Too strong. It rests on a search, on average moves, and on a slippage that was assumed and is 43 % of the cost. After a T2 burst the break-even at 30 s is about 71 to 86 % (T2 moves scaled by root of time), hard but not impossible. The first second was never measured | "No place was **found**. For a usual move, cost is too large below 30 seconds. Not shown, not excluded" |
| **C4** | R4 1.3: the check "produces **most** of that reversal from the way the events are dated" | True only under a volatility model chosen by the tester. My own worlds give a slope of -0.07 (calm), -0.14 and -0.18 (changing volatility) against -0.19 published. With real drift episodes and no reversal the bias is small or has the opposite sign. The paper expects "virtually zero" false events, so it holds that its events are not of the no-effect kind | "Dating at the peak alone can produce a slope of up to about -0.18. So the published figure is **no evidence of a tradable effect**. How much of it is real is **unknown**" |
| **C5** | R5 2.3 and table 6: the gold H1 result "**is an artefact**", "REJECTED BY EXISTING EVIDENCE", "the published figure is what a market without memory gives" | The fault is real, but the paper does not state the selection in one plain sentence; it follows from its definition and the equal trade counts. Random numbers give 48 to 63 bp on average over both legs, the paper 90 bp. So about half to 70 % is reproduced, not all. A broken test is no proof of absence | "The published test uses the finished day to pick the day. Random numbers 'earn' about half to 70 % of the published profit that way. The result is **no evidence**; the idea itself is NOT SHOWN" |
| **C6** | R5 3: "**With our history, fitting throws away about two thirds** of a real advantage" | Right for one decision a day (925). R3 counts 33,000 hours: there fitting loses about 8 % (0.035 against 0.038, separate hours, steady world) | "With one decision a day on 3.7 years ...". For hourly forecasts the obstacle is the size of the signal and changing conditions, not the fitting |
| **C7** | R2 1: "On one instrument the same quality **loses money at one hour**" | Only if every hour is traded. With the right to stay out, IC 0.05 gives a ratio of about +0.3 and IC 0.10 about 2.1 (ideal: the forecast is exactly calibrated). R3 5.3 has the same point | "... loses money at one hour **if every forecast is traded**. Trading only forecasts above the cost would leave about 0.3 at IC 0.05 in the ideal case" |
| **C8** | R3 3.3: "even the ideal weights give at most 53.7 % ... Combining weak agents **does not pay** the cost" | Contradicts R3's own table 5.3 (54.0 % right with abstention: net positive in both session sets) | "... does not pay the cost if every signal is traded" |
| **C9** | R6 4.2c: 2022-2023 finds a ratio of **2.7** | Normal approximation. The platform's own formula (`method3.power`) gives **2.9**, as the method document says. Two figures for one thing | 2.9 on 2022-2023; 0.71 (not 0.69) on 22.3 years; 2.6 on 2008-2009; 2.0 on 2006-12 to 2009 |
| **C10** | R2 4.8 and 6, item 7: reuse the **scorecard's limit as decay alarm** | R3 4.3 shows that this limit needs a median of 44 to 106 months to notice a dead strategy | "For decay a CUSUM or e-detector with a fixed false alarm rate; not the scorecard's limit" |
| **C11** | R3 4.3: "only **42 %** of first alarms are true" | Reproduced (41.6 %), but it is set by the **assumed** 3-year life. Life of 1 year: 71 %. 6 years: 26 %. One false alarm in 5 years: 66 %. It also assumes a strategy that was truly good at the start | Always with the assumption: "if edges live 3 years on average and one false alarm in 2 years is accepted" |
| **C12** | R5 2.2, 6: Treasury auctions "REJECTED BY EXISTING EVIDENCE"; "five times that is only about our cost" | The 0.65 bp joins two different things: the **drift** before auctions (one paper) and gold's reaction to the **surprise** (another). Nobody measured gold's drift. The second paper also gives -1.63 with an instrument, not only -1.16. Five times 0.65 is 3.3 bp, 1.5 times our cost | "Derived, not published: about 0.7 to 0.9 bp. Probably far too small. NOT SHOWN for gold" |
| **C13** | R5 2.5: Kalshi "0.063 against 0.081, significant at 10 % **only**" | 0.063 is the median and the mode of the market; its mean has 0.069, not significant. By squared error the mean is better at 5 % | "Better for headline CPI: absolute error 0.063 (median) against 0.081, 10 % level; squared error 0.080 against 0.100, 5 % level. Small sample" |
| **C14** | R3 2: 199 entries of protocol 6; R4 8: 223 | Both right at different times, see section 5 | Use the final count: 67 of 223 (30 %), and 172 (77 %) earlier than 0.25 s |
| **C15** | R7 D1/C2: check forward results before DEMO "closes D1" | The gap is real. But the policy's "G4 mandatory (forward)" cannot be met: after 8 weeks G4 would ask for a yearly ratio of about **14.5** | "The gap is closed with a forward rule that can be met (such as `method3.paper_check`), and the policy text needs the operator's decision. Not by adding forward G4" |
| **C16** | R3 5.3: London/New York H1 has a mean move of **25.4 bp** ("derived") at a cost of 2.13 bp | The recorded figures are **20.9 bp and 1.775 bp** (`RESULT.json` of the feasibility map). R3 divided the cost of all sessions by the break-even of one session. Break-even, coverage and ratios stay right; the bp figures are about a fifth too large | Example at 55 %: +0.31 bp instead of +0.44. Table, London/New York, always in: -0.76 / -0.09 / +0.93 bp; per trade taken: +0.58 / +1.18 / +2.15 |
| **C17** | R9 7, R2 4.3: Quantopian, only the negative half | The same paper found that volatility, drawdown and other features together explained 17 % on held-out strategies | Add: "several features together did better (R2 0.17), one study, US shares" |

## 2. Part 1: my figures beside theirs

| Check | Theirs | Mine | Verdict |
|---|---|---|---|
| **a) Abnormal days,** chosen by the whole day, sd 100 bp | 61 to 85 bp, 82 to 87 % winners; honest entry 0.1 to 0.5 bp, 50 % | By leg 24 to 76 bp, 72 to 92 %; both legs together 48 to 63 bp, 80 to 85 %. Honest entry -0.9 to +1.5 bp, 49 to 52 % | Artefact CONFIRMED. Size: lower part of theirs. Published 70 / 105 bp not fully reached |
| **b) Drift burst** at the peak | 66.8 % reversed, slope -0.204, R2 0.15 | Calm: 59.6 %, -0.069, 0.07. Smooth changing volatility: 67.3 %, -0.138, 0.15. Volatility bursts: 67.9 %, -0.175, 0.16 | Direction CONFIRMED, size depends on the model |
| b) at first crossing | about 0, +0.15 bp | -0.09, +0.17, -0.01 bp (error 0.16) | CONFIRMED |
| b) with real drift and no reversal | not tested | at the peak 41 to 47 % reversed; at first crossing the move goes **on** | New: fading at first crossing could lose even if the published reversal were real |
| **c) CUSUM** 1.5 to 0, one false alarm in 2 / 5 years | 6.8 / 11.6 months | 6.9 / 11.6 | CONFIRMED |
| c) 1.0 to 0 | 9.1 / 16.6 | 9.1 / 16.7 | CONFIRMED |
| c) first alarms that are true | 42 % | 41.6 % | CONFIRMED under the 3-year assumption (C11) |
| **d) Confirmation** 1.5 / 22.3 years | 2.7 / 0.69 | Normal: 2.67 / 0.69. Platform's formula: 2.94 / 0.71 | CONFIRMED as approximation (C9) |
| d) G4 on 7.7 / 36 years | 5.48 / 5.0 | 5.48 / 5.02 (true spread 1.28 plus the candidate's own chance, as `trial_ledger.selection_variance` does) | CONFIRMED |
| d) the limit with endless history | not stated | 4.7 | R6's "no amount of history" holds as long as the recorded spread stays |
| **e) IC,** one hour / one day at 0.05 | -1.3 / +1.9 bp; ratio 0.30 | -1.30 / +1.89; 0.30 | CONFIRMED if all is traded (C7) |
| e) break-even at one hour | IC 0.13, 54 % | 0.132, 54.2 % | CONFIRMED |
| e) R5, IC to pay 2.1 bp, H1 / H4 | 0.12 / 0.06 | 0.120 / 0.058 | CONFIRMED |
| e) R5, fitted weights 925 / 3,000 / 10,000 | 0.013 / 0.021 / 0.029 | 0.013 / 0.021 / 0.029; 33,000: 0.035 | CONFIRMED (C6) |
| e) R5, signs from data | 0.022 / 0.031 / 0.037 | 0.021 / 0.031 / 0.037 | CONFIRMED |
| **f) Best t of** 672 / 3,604 / 24,500 | 3.1 / 3.6 / 4.1 | 3.13 / 3.59 / 4.07; 5 % point 3.8 / 4.2 / 4.6 | CONFIRMED |

Not rebuilt: R9's survival rates and its grid simulation; R3's e-detector, calibration and weight simulations; R4's table of powers; R2's Kelly-type side figures.

**Passage for a).** Caporale and Plastun define `Ri` by the day's open and close and call it abnormal if `Ri > (Rn + k x sd)`, k = 2. Strategy 1: "when it becomes clear that the current day is characterised by abnormal returns (see the timing of the abnormal returns parameter in Tables 1, 2) a position in their direction should be opened. This should then be closed at the end of the day."
The words could mean a decision at the hour. But no rule for the hour is given, and the trades on the day (59 and 74) equal those on the day after, which needs finished days. So: **strongly implied, not stated.** Also, text and tables swap the hours (text: 5 p.m. for rises, 7 p.m. for falls; tables: 19:00 and 17:00). The authors themselves call it "only a proxy for actual trading".

**Passage for b).** Footnote 24: "we allow for at most one drift burst to be established over any five-minute window at which the test statistic attains a local extremum and exceeds a set critical value." Figure 7 and table 4 speak of the move "to the peak" and of the direction "after the t-statistic peaks". The dating at the peak is **CONFIRMED**.

## 3. Part 2: the decisive sources

| Source | Result | Remark |
|---|---|---|
| Novy-Marx 2016 | **CONFIRMED** | Table 1: best 3 of 20, equal weights = 1,780 single signals; critical t "exceeds four". A theoretical result on random signals |
| FEDS 2026-010, Kalshi | **PARTLY** | C13 |
| Kalshi developer agreement | **CONFIRMED** | v1.1, 3.1: "Collecting, caching, aggregating, or storing data ... except for purposes of facilitating your own trading on Kalshi". Kalshi may change it at any time; a newer version was not looked for |
| NY Fed Staff Report 1188 | **CONFIRMED** | "fell from 1.32 bps in 2007-2014 to 0.56 bps in 2015-2024", average over six maturities, in yield, not in gold |
| Gold coefficient, Treasury demand shocks | **CONFIRMED** | GLD -1.16 (0.36), 775 auctions, R2 0.02. The unit is per basis point of the surprise. Instrumented: -1.63 (0.58), not mentioned by R5 |
| PortaraCQG | **CONFIRMED** | 1 minute from 1987-09-03, 220 USD (list 330); up to five people; "model and AI training" allowed; the exchanges may rely on the clauses. The content of the early years was not seen. R6's "trades only" is not on the page: its bars include volume |
| FinanceCalendar | **CONFIRMED** price and wording | 29 USD a month; "may retain an estimate with unknown pre-release availability and cutoff_verified=false". Also there: "No historical first-print or arbitrary as-of claim". 26 series from 2010: not checked by me |
| CFTC twice a week | **CONFIRMED** | From 2026-12-16; Monday's data on Wednesday, Wednesday's on Friday. Cycle 3's "weekly" is out of date |
| RD-Agent feeds back the test period | **CONFIRMED** in the code | `conf.py`: test 2017-01-01 to 2020-08-01. `conf_combined_factors.yaml`: the backtest runs on that segment. `feedback.py`: IC, return and drawdown go to the language model. Not proven that the paper's runs used these defaults |
| Gençay arXiv 2608.27734 | **PARTLY** | C2. "Eleven years for 0.6" confirmed |
| Foundation models, 0 of 160 | **PARTLY** | C1 |
| MetaTrader, Buy Limit on the ask | **CONFIRMED** | Help page: buy limit by the Ask, sell limit by the Bid |
| Quantopian 888 | **CONFIRMED** | R2 0.02 for the Sharpe ratio, 0.67 volatility, 0.34 drawdown, 888 of 7,152. See C17 |
| MLFinLab licence | **CONFIRMED** | README: "all rights reserved"; business or enterprise; the file names ArbitrageLab; last commit 2021-12-01 |
| freqtrade / NautilusTrader / TimesFM 3.0 | **CONFIRMED** | GPL-3.0 / LGPL-3.0 / weights "non-commercial, non-production", commercial use only through Google Cloud |

**Refused or restricted, not worked around:** SSRN (403, two pages); one accepted manuscript is closed to the public until 2027-03-19 (section 6).

## 4. Part 3: R7 in the code

| Claim | Result |
|---|---|
| **D1** | **CONFIRMED.** `lifecycle.check` asks for 8 active weeks, 100 closed trades, a campaign pass, a validated hold-out, native acceptance and the operator's approval. Nothing reads the forward expectancy or drawdown, and the evidence shown to the approver holds weeks and trades only. Dormant: no candidate, locks closed. See C15 |
| **D3** | **CONFIRMED.** `RiskKernel` and `CircuitBreakers` are used only inside `maq-risk` and `maq-engine/pipeline.py`. The news blackout and the minimum confidence are read by no PAPER path. Small addition: `max_margin_usage` is also read by Scalping and the shadow engine, and `commission_per_lot` of the same file by Intraday |
| **D4** | **CONFIRMED.** Intraday fills at bid or ask without added slippage and with commission 0; the scorecard assumes 0.05 a side, Scalping 0.10 and 7 USD a lot. Intraday does record slippage at the exit |
| **No change-point or degradation test** | **CONFIRMED** for all Python files of the repository (words: CUSUM, Page-Hinkley, ADWIN, change point, structural break, degradation, decay, Shiryaev, BOCPD, rolling Sharpe ratio). A search by words |

## 5. Part 4: judging the whole

**Strong points.** Costs are in every judgement; power is stated; protected data were respected; refusals of sites were written down.

| Subject | Finding |
|---|---|
| **Power** | Most "years needed" use one single test with two-sided 5 % (R4 also shows the full count). With the real trial count the need is higher. That makes proof harder; it does not make an advantage less likely |
| **Multiple testing** | R4's and R5's searches are themselves a selection from hundreds of papers. Correct that nothing was promoted from them. R3's abstention table picks no threshold from data: good |
| **Selection bias** | The two most attractive gold results both choose the event with later knowledge. R5's advice is right: **run each event rule on random walks first.** The best practical result of this round |
| **Survivorship** | R9 handles it well (counts those who started) |
| **Leakage** | RD-Agent shown in code. For language models on old data the reports rely on Citadel through a news page: MEDIUM |
| **Regime change** | Underrated in R6: 0.7 over 22 years assumes one constant advantage through pit trading, 2001 and 2008. R6 says so, but the headline does not |
| **Parameter uncertainty** | Checked against the recorded map (`RESULT.json`). R2's 20 bp (one hour) and 100 bp (one day) agree with the record: 19.8 to 20.9 and 102 bp, although R2 calls them assumptions. R5's 22 and 45 bp are a little high for all sessions (H4: 38 to 41 bp), so H4 needs a correlation of about 0.07, not 0.06. R5's spreads around events (45, 50, 70 bp) were never measured |
| **Economic feasibility** | 43 % of the Raw cost in the cheapest session is assumed slippage. Every break-even is conditional on it. Only R4 says so in its first section |

**Refusals that are only "not shown".** Under decision A the word REJECTED needs an upper limit below the useful effect. That holds for T1 and T2 (own studies). In R5's table 6 these should read **NOT SHOWN**:
* Treasury auctions; continuation on "abnormal" days (C5, C12).
* Intraday momentum on gold after 2020 (two public tests read by a tool, no interval seen).
* Night against day (search result plus one older finding).
* Tree model on gold H1: one public repository. It speaks against that model, not against all.
* Fitted combination of our signals: a simulation under assumptions, no evidence about our signals.

The dollar fixings and the GLD half hour may stay refused **for size**: the published effect itself is below the cost. In R3, "NOT SUITABLE" for boosting, experts and meta-labels is a judgement on sample size, and R3 says so correctly.

**Contradictions**
* **59 of 199 or 67 of 223?** Both right. 59 of 199 was counted on 2026-12-30 while protocol 6 ran (`SF_EDGE_DISCOVERY_2.md`, `DECISIONS.md`). 67 of 223 is the final count after the stop on 2026-12-31 at 11:43 UTC (`SCALPING_TECHNICAL_CLOSURE.md`). The same for 151 (76 %) and 172 (77 %). `PENDING.md` still shows the older one.
* 2.7 (R6) against 2.9 (method document): C9. Scorecard limit as decay alarm, R2 against R3: C10. Kronos in the 160 cells, R2 against cycle 3: C1. "Loses at one hour", R2 against R3: C7.
* R4's cost table calls Standard cheaper than Raw (1.47 against 1.78 bp). Its spread was measured in June 2026 only. Raw is not proven dearer; the feasibility map says so.

**Mechanisms all of them overlooked** (short extra search)
1. **Positions of retail clients, used against them.** In no report or cycle document.
   * For: a 2025 journal paper on EUR/USD, minute by minute, says simple strategies against retail flow "could be profitable" [abstract only]. A search result speaks of 4 to 20 hours. Size, costs and out-of-sample test: not found.
   * Against: an older paper on about 2,000 OANDA clients finds the **opposite** sign, retail flow informs, on 28 weeks plus 4 weeks of test [parts read]. Nothing on gold was found.
   * Data: a broker's position history with times, licence unknown. Class: **NOT SHOWN, needs new data.** Worth reading the full paper when it opens on 2027-03-19. No trial.
2. **Gold tokens at the weekend as a signal for Monday.** One 2026 working paper on five months finds only weak prediction [search result; page refused]. About 52 events a year. Its data reach into the protected period. Class: **NOT JUSTIFIED.**

Nothing else with real evidence was found.

**Ready for a research plan?** **No, none.** No idea has a published effect on gold that is dated in real time, above cost and out of sample.

**Is any development P0?** **No.** D1 is the most serious gap, but it harms nobody while no candidate exists and the locks are closed: it must be closed **before the first candidate** enters qualified PAPER. The random-walk check costs nothing and belongs into the text of the next plan. No module is needed.

## 6. For the executive summary

**May stand exactly as written here**
1. "No source read shows an effect on gold that is at once dated with information known at the time, larger than our cost, and confirmed out of sample."
2. "This does not prove that no advantage exists. Our history shows, in a single test, a yearly Sharpe ratio of about 1.2 on 5.7 years and 1.0 on 7.7 years, but not 0.5."
3. "Gate G4 asks for a yearly ratio of about 5.5 today. More history lowers it to about 5.0, never below 4.7, as long as the spread of the recorded trials stays."
4. "Two attractive published gold results choose their events with later knowledge. On random numbers the same choice produces a large part of the published profit, and an honest entry produces none."
5. "A strategy whose ratio falls from 1.5 to 0 is noticed after about 7 months on average, from 1.0 to 0 after about 9, if one false alarm in 2 years is accepted."
6. "The code does not check forward PAPER results before DEMO eligibility. It must be closed before the first candidate; today it harms nobody."
7. "No purchase is justified today."

**Only softened**
* "Nowhere for ProScalping" becomes "no place found" (C3).
* "Artefact" becomes "no evidence" (C4, C5).
* "42 % of alarms are true" only with its assumption (C11).
* "Combining weak signals does not work" becomes "has not been shown to work here, and with one decision a day fitted weights lose about two thirds".
* "The unread years 1987 to 2009 would show a ratio of 0.7" only with "if the advantage was the same through 22 years of another market, and under decisions that are not approved".

**To be dropped**
* "Six model families, Kronos included" (C1) and "passes PBO" as a shown result (C2).
* The scorecard's limit as decay alarm (C10).
* "REJECTED BY EXISTING EVIDENCE" for the five rows named in section 5.

## 7. Limits of this check

* My worlds are as invented as theirs. They show what a method can produce, not what gold does.
* Papers were read in the decisive parts, not from cover to cover. Two web pages were read through a page reader; the Portara page and the FinanceCalendar API text I also searched directly.
* Claims not named here were not checked. Silence is no confirmation.

Sources opened: [Caporale, Plastun](https://bura.brunel.ac.uk/bitstream/2438/21825/6/FullText.pdf), [drift bursts](https://arxiv.org/pdf/2601.08974), [Novy-Marx](https://mysimon.rochester.edu/novy-marx/research/MSES.pdf), [FEDS 2026-010](https://www.federalreserve.gov/econres/feds/files/2026010pap.pdf), [Kalshi agreement](https://kalshi-public-docs.s3.amazonaws.com/Kalshi-Developer-Agreement.pdf), [SR 1188](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr1188.pdf), [auction demand shocks](https://eml.berkeley.edu/~ygorodni/tauction.pdf), [Gençay](https://arxiv.org/pdf/2608.27734), [foundation models](https://arxiv.org/pdf/2611.12141), [Quantopian](https://c.mql5.com/forextsd/forum/208/All%20that%20Glitters%20Is%20Not%20Gold%20-%20Comparing%20Backtest%20and%20Out-of-Sample%20Performance%20on%20a%20Large%20Cohort%20o.pdf), [Portara](https://portaracqg.com/futures/int/gca) and its [licence](https://portaracqg.com/license/), [FinanceCalendar](https://www.financecalendar.com/pricing/) and its [API text](https://www.financecalendar.com/wp-json/fc/v1/openapi), [CFTC](https://www.cftc.gov/PressRoom/PressReleases/9336-26), [MetaTrader help](https://www.metatrader5.com/en/terminal/help/trading/general_concept), [RD-Agent](https://github.com/microsoft/RD-Agent), [MLFinLab](https://github.com/hudson-and-thames/mlfinlab), [TimesFM](https://github.com/google-research/timesfm).
Extra search: [retail flow EUR/USD 2025, abstract](https://clok.uclan.ac.uk/55052), [OANDA retail flow, parts](https://eprints.lancs.ac.uk/71649/1/_paper.pdf), [gold tokens, search result](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7174537).
