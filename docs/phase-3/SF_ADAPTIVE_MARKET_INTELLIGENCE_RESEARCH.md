# Adaptive market intelligence and smart trading: international research, audit and plan (2027-01-02)

Decision [OD-71](DECISIONS.md#od-71), AQ #38, AQ #39. Research and planning only: no code, no installation, no backtest, no price read, no trial used, nothing bought, nobody written to.

**Result: NO QUALIFIED CANDIDATE and no hypothesis ready for a frozen plan. No development is P0. No purchase is justified today.**

Seven researchers worked apart (systems, adaptive methods, microstructure, Intraday, data, our own architecture, public robots). An eighth one, who had taken no part, rebuilt the decisive figures with code of its own, opened the decisive sources and asked for 17 corrections. All 17 are in the text below.

## 1. Executive Summary

**What was found**

1. **No source read shows an effect on gold that is at once dated with information known at the time, larger than our cost, and confirmed out of sample.** This does not prove that no advantage exists.
2. **Other systems are ahead of us mainly in breadth:** hundreds of instruments turn a tiny forecast into a visible result. That is a choice of markets and data. No software gives it to us.
3. **The adaptive chain the operator describes can be had by connecting what exists.** Of its ten links four exist, four exist in part, one exists twice and one is missing: the expected net edge of a decision. That link is missing because no forecast of proven value exists to feed it, not because code is missing.
4. **No adaptive method creates an advantage.** Each one measures, combines or protects information that must already be there.
5. **Two attractive published gold results choose their events with later knowledge.** On random numbers the same choice produces a large part of the published profit, and an honest entry produces none. A check on random walks finds this in minutes and costs nothing. It is the most useful practical result of this round.
6. **One real gap in our own chain:** the code does not check forward PAPER results before DEMO eligibility. It must be closed before the first candidate; today it harms nobody, because there is no candidate and every broker write is locked.

**What it means**

| | ProScalping | Smart Intraday |
|---|---|---|
| Answer | **No place was found** with the present infrastructure. Not shown, not excluded | **Nothing is ready for a plan.** H4 and London/New York hours are the cheapest place to look |
| Main obstacle | The size of the effect against the cost | New information, and too few years to prove a modest advantage |
| What would change it | A gold effect above about 3 bp before costs, dated in real time, still there one second after the signal | An agent that knows the direction (OD-07), or a published gold effect above about 8 to 10 bp an event with 50 or more events a year |

**What our history can show:** in a single test a yearly Sharpe ratio of about 1.2 on 5.7 years and 1.0 on 7.7 years, but not 0.5. A realistic value for one instrument within the day is 0 to 0.5 after costs (judgement, MEDIUM).

**Recommended next step:** one small LAB package about the method ([P1-1](#132-p1-high-value)), free letters, and the unchanged measurement of the agents. Nothing else before new information arrives.

## 2. How the work was done

* **Roles:** as directed; the lead wrote this document. The audit of public robots (section 5 of the directive) was given to a researcher of its own.
* **State checked first:** development at `991beb2e`, equal to GitHub; production v03.46.0-rc1 **by the records** ([PROJECT_STATE](../PROJECT_STATE.md)). The server was not contacted, so the running schedule, the scorecard timer and protocol 7 are NOT VERIFIED here.
* **Earlier cycles** ([1](SF_EDGE_DISCOVERY_1.md), [2](SF_EDGE_DISCOVERY_2.md), [3](SF_EDGE_DISCOVERY_3.md)) were not repeated. OD-68 had said "no cycle 4 before a new fact"; the operator's directive of today replaced that for this one piece of work.
* **Words:** HIGH, MEDIUM, LOW are levels of confidence. NOT SHOWN means that the evidence is missing. It is never used as "refuted" (decision A of [OD-70](DECISIONS.md#od-70)).
* **Cost used:** 2.1 bp a round trip on Raw over all sessions, 1.8 bp in London/New York, both at 2024-2025 prices; 2.7 to 3.7 bp at the prices of 2018-2021. Of the 1.8 bp, 43 % is slippage that we assumed and never measured.
* **Full reports:** local, outside Git, in `tasks/adaptive-intelligence-20270102/` (R2 to R9). The validator's report, scripts and results are in [docs/evidence/adaptive-intelligence](../evidence/adaptive-intelligence/README.md).

## 3. International Research

### 3.1 What professional systems do

| Step | Common practice | Here |
|---|---|---|
| Ideas | An economic reason first; every idea logged (Man Group, Arnott-Harvey-Markowitz) | The same: briefs, register of studies, closed families |
| Search | Many weak signals over hundreds of instruments (Qlib, WorldQuant, Man) | One instrument, five more in LAB, together about three independent ones |
| Judging | Count of trials, hold-out, multiple testing | The same and stricter: sealed plan, one run, all trials of the programme |
| Testing the AI itself | Ideas expected to fail are fed in, to see whether the system praises them (Man AHL) | Missing |
| Decay | Monitoring of live strategies with a fixed false alarm rate | Missing, with nothing to monitor yet |
| Execution | Order book, queue, own fills (market makers) | Best bid and ask of one broker; no order was ever sent |

### 3.2 What is new since cycle 3

| Finding | Weight for us | Confidence |
|---|---|---|
| Language models date past news and cannot be told to forget (Citadel, December 2026, read through a news page). Backtests of AI judgement on old years are no evidence | The forward scorecard (OD-07) is the right instrument. 2022-2023 is not clean for ideas written by an AI | MEDIUM |
| A planted look-ahead with a Sharpe ratio of 35 passes the deflated Sharpe ratio (Gençay, August 2026) | Statistics do not find a leak, only the construction does | HIGH for the deflated ratio |
| Two fleets of trading agents built on language models in live crypto markets show no directional edge; leading models could not be told apart | A larger or another model is no plausible source of advantage | MEDIUM |
| Consensus history of US releases is for sale for 29 USD a month; its time stamps are proven only from November 2026 | Cheap, and still too small an effect | MEDIUM |
| One-minute gold futures from 1987 cost 220 USD once | Useful only to confirm one frozen candidate | MEDIUM |
| Positions of speculators (CFTC) appear twice a week since 2026-12-16 | Corrects "weekly" in cycle 3; the idea stays refused for its size | HIGH |
| RD-Agent still returns results of its test period to the language model in its default settings | Its loop stays rejected | HIGH for the code |

### 3.3 Why breadth decides

Trading every forecast earns about `quality (IC) x standard deviation x 0.8` a trade. Qlib's best published quality is about 0.05.

| IC | One hour: before / after 2.1 bp | One day: before / after 2.1 bp, without swap | Yearly Sharpe ratio, one day |
|---|---:|---:|---:|
| 0.03 | 0.5 / -1.6 bp | 2.4 / +0.3 bp | 0.05 |
| 0.05 | 0.8 / -1.3 bp | 4.0 / +1.9 bp | 0.30 |
| 0.10 | 1.6 / -0.5 bp | 8.0 / +5.9 bp | 0.93 |

Over 300 stocks an IC of 0.05 gives a published ratio above 1. On gold alone it gives about 0.3, which needs 87 years to be seen. Trading only the forecasts above the cost would leave about 0.3 at one hour too, in the ideal case. Standard deviations of 20 and 100 bp agree with our feasibility map.

## 4. Source Registry

**Level:** F = the document itself, in the decisive parts; A = abstract; R = a tool's reading of the page; S = search result only. **Check:** what the validator found when opening it again. The seven reports list all sources.

### 4.1 Papers and systems

| Claim | Source | Level | Check | Limit |
|---|---|---|---|---|
| Hourly "abnormal day" rule on gold, 70 and 105 bp a trade | [Caporale, Plastun 2021](https://bura.brunel.ac.uk/bitstream/2438/21825/6/FullText.pdf) | F | Selection by the finished day strongly implied, not stated | No costs; random numbers give half to 70 % of it |
| Reversal after a drift burst in gold futures | [Christensen, Oomen, Renò](https://arxiv.org/pdf/2601.08974) | F | Dating at the peak confirmed (footnote 24) | No costs, no later sample; how much is real is unknown |
| Yield pressure before Treasury auctions 0.56 bp in 2015-2024 | [New York Fed SR 1188](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr1188.pdf) | F | Confirmed | In yield, not in gold |
| Gold fund moves -1.16 per bp of auction surprise (-1.63 instrumented) | [Treasury demand shocks](https://eml.berkeley.edu/~ygorodni/tauction.pdf) | F | Confirmed | 2004-2017, R² 0.02 |
| News effect on gold gone within an hour | [Elder, Miao, Ramchander](https://api.mountainscholar.org/server/api/core/bitstreams/21623442-a01d-45a6-879d-d645e781e52a/content) | F | Not checked | 2002-2008 |
| Best 3 of 20 useless signals mislead like the best of 1,780 | [Novy-Marx 2016](https://mysimon.rochester.edu/novy-marx/research/MSES.pdf) | F | Confirmed | Theory on random signals |
| Simple averages of forecasts are hard to beat | [Wang, Hyndman, Li, Kang](https://arxiv.org/pdf/2205.04216) | F | Not checked | Economic series |
| Four-hour currency models, buying and selling: Sharpe ratio -0.27 to +0.07 | [Warsaw working paper 10/2024](https://www.wne.uw.edu.pl/application/files/1617/1878/4676/WNE_WP446.pdf) | F | Not checked | Six pairs, no gold |
| Five pretrained models, 0 of 160 cells better than no change; Kronos, tested apart, no better | [Index futures 2026](https://arxiv.org/pdf/2611.12141) | F | Partly: an edge above cost is not excluded | US index futures |
| Kalshi's CPI forecast better than the consensus | [FEDS 2026-010](https://www.federalreserve.gov/econres/feds/files/2026010pap.pdf) | F | Partly: depends on the measure; small sample | Nothing about gold |
| Sharpe ratio of a backtest explains 2 % of the later one | [Wiecki and others, 888 algorithms](https://c.mql5.com/forextsd/forum/208/All%20that%20Glitters%20Is%20Not%20Gold%20-%20Comparing%20Backtest%20and%20Out-of-Sample%20Performance%20on%20a%20Large%20Cohort%20o.pdf) | F | Confirmed | Several features together explained 17 % |
| A planted cheat passes the deflated ratio | [Gençay 2026](https://arxiv.org/pdf/2608.27734) | F | Partly: for PBO only the abstract says so | One preprint |
| Nearly all AI strategies fail an honest test | [Hard to Fool 2026](https://arxiv.org/pdf/2611.06607) | F | Not checked | Own report of the author |
| Two fleets of agents without directional edge | [arXiv 2609.05663](https://arxiv.org/pdf/2609.05663) | A, introduction | Not checked | Crypto, by the operator of the fleets |
| Models remember the market | [Hedgeweek on Citadel](https://hedgeweek.com/news/ai-remembers-the-market-too-well-citadel-research-warns) | R | Not checked | The original refused access |
| Detection of decay by CUSUM | [Method of Philips, Yashchin, Stein](https://rdrr.io/github/sangeeuw/factorAnalytics/man/cusumActMgr.html) | R | Our delays rebuilt, equal | Independent results assumed |
| Six firms win 82 % of latency races, about 0.5 bp | [FCA Occasional Paper 50](https://www.fca.org.uk/publication/occasional-papers/occasional-paper-50.pdf) | F | Not checked | Shares |
| A buy limit is filled by the ask | [MetaTrader help](https://www.metatrader5.com/en/terminal/help/trading/general_concept) | R | Confirmed | |
| RD-Agent returns results of the test period | [Code](https://github.com/microsoft/RD-Agent) | F | Confirmed for the default settings | Not proven for the runs of its paper |

### 4.2 Data sources, classified

Prices and terms as seen on 2027-01-02. Our reading of licences, no legal advice.

| Class | Sources |
|---|---|
| **AVAILABLE** | Broker M5 gold of the released years; broker H1 of five other instruments and dollar/silver features (LAB); dates and decisions of the Federal Reserve, BEA, ECB; US Treasury auctions; CFTC positions (from 1986, twice a week since 2026-12-16); GDELT news events |
| **AVAILABLE WITH RESTRICTIONS** | HistData ticks (another feed, vendor's spread, no licence text); COMEX history already bought (local, fixed rules, no AI, no live use); BLS pages (refuse programs); Philadelphia Fed first figures (research use); gold fund holdings (reuse needs permission) |
| **REQUIRES APPROVAL** | FinanceCalendar consensus (29 USD a month; old values may have "unknown pre-release availability"); Econoday, Trading Economics (149 to 199 USD a month by third parties), FXStreet (price not found); PortaraCQG gold futures 1 minute from 1987-09-03 (220 USD once); FirstRate Data, Kibot, Databento, TickData; OANDA and TrueFX (an account); LMAX history; LBMA price; Shanghai Gold Exchange; Bank of England daily gold (a letter) |
| **UNAVAILABLE** | FRED and ALFRED (storage forbidden); Kalshi (storing forbidden except for trading there) and Polymarket; Dukascopy, World Gold Council, Norgate (not for company use); Investing.com, Forex Factory; the MT5 calendar as history (forecasts are corrected) |
| **NOT ECONOMICALLY JUSTIFIED** | Bloomberg and LSEG point-in-time consensus; CME FedWatch history; RavenPack; EBS; Massive and Tiingo gold; COMEX options and open interest; LMAX metals depth (from about 1,700 USD a month) |

**CME and AI:** open. Portara and Kibot allow AI use in their own licences, but a seller may not be able to give more than the exchange gives him. Every gold futures file, from any seller, stays local with fixed rules until CME or the seller answers in writing.

**What no source of ours has:** the consensus before a release, the first published figure, a dated swap rate, our broker's spread before April 2026, and a measured fill of our own.

## 5. Public System Benchmark

### 5.1 Systems and frameworks

Last commits were read through GitHub on 2027-01-02. "Evidence" is independent evidence of a profit.

| System | Architecture and method | Maintained, licence | Needs | Testing and claims | Evidence | We have | We lack | Not worth it |
|---|---|---|---|---|---|---|---|---|
| **Qlib** | Machine-learning platform; ranks all stocks every day | Active; MIT | Hundreds of stocks | 20 seeds; information ratio 1.0 to 1.3 on CSI300. Its adaptive method lifts one model and lowers another | None found | Point-in-time features, registry, costs | Trained models, a cross-section | The platform |
| **RD-Agent** | A language model writes factors; Qlib tests them | 1.0.0; MIT | Qlib data, Linux | Ratio 1.74, test results fed back | None found | The same loop with a firewall | Free code, refused on purpose | The loop |
| **LEAN** | Event engine, many assets | Active; Apache-2.0, data apart | Own or paid data | Large regression suite; no profit claim | Not applicable | Engine, costs, sessions, swap | Other assets | Moving to another engine |
| **Freqtrade, FreqAI** | Crypto bot, retrains on a sliding window | Active; **GPL-3.0** | Crypto candles | Good generic look-ahead checker; friendly fills | None found | Look-ahead excluded by construction | One generic check | Frequent retraining |
| **FinRL family** | Reinforcement learning | Active; MIT, Apache-2.0 | Stock panels | 1.96 on about 0.4 years (t about 1.2) | None found | Nothing, on purpose | Reinforcement learning | All of it |
| **NautilusTrader** | One program for replay and live | Active; **LGPL-3.0** | Ticks or book | Careful text on fills; no claim | Not applicable | Event order, delays, stale quotes | Passive orders; one code path | The engine; no MT5 adapter |
| **HftBacktest** | Queue and latency | Last commit 2025-12; MIT | Full book and trades | A replay must first repeat the live day | Not applicable | Delays | Queue position | Without a book it is empty |
| **River** | Online learning, drift detectors | Active; BSD-3 | Any stream | No financial claim | None found | Scorecard | Drift alarm | Online learning of weights |
| **MLFinLab** | Labels, validation | **All rights reserved, paid** | Ticks | None | None found | Purge, embargo, deflated ratio | PBO, combinatorial validation | Copying any code |
| **mlfinpy, RiskLabAI** | Free versions | MIT, BSD-3; small | The same | Open faults in mlfinpy | None found | The same | The same | A dependency |
| **skfolio, cvxportfolio** | Portfolio optimisers | Active; BSD-3, **GPL-3.0** | Several assets | Combinatorial validation | Not judged | LAB limits | An optimiser | Nothing to allocate |
| **Chronos, TimesFM, Kronos** | Pretrained forecasters | Active; **TimesFM 3.0 weights non-commercial** | One series | See 4.1 | Not shown | Probability per agent | Quantiles | As a source of direction |
| **TradingAgents and similar** | Teams of language models | Active; Apache-2.0 | Models, news | Older tests of such systems: no significant gain over holding | Negative | Five agents, measured forward | Nothing | Another team |
| **Autonomous Quant Researcher** | A model proposes, fixed code judges | MIT | Own data | Nearly all campaigns rejected | Own report | Nearly the same design | Refusal of near-copies | Ideas only |

**Ahead of us, and does it matter?** Breadth: yes, most of all. Order book and queue: yes in principle, without data no. Trained models: little. One program for replay and live: only with a candidate. Tests of the AI with ideas that must fail: somewhat.

**We are stricter in:** sealed plans with one run, a count of all trials, development data only for the AI, our own broker's costs, and a forward test of the AI that may be read every day. We are not unique in this. Strict is not the same as good: G4 passes nothing in our own simulation, not even a true ratio of 2.0 ([method 3](SF_RESEARCH_METHODOLOGY_V3.md)).

**Licences not in the table:** vectorbt has a Commons Clause; backtesting.py and pypbo are AGPL-3.0; ArcticDB is under the Business Source License; AlphaGen has no licence file, so nothing may be copied.

### 5.2 Robots and signals with a public record

Thirteen MQL5 signals, chosen by subscribers and by age with a rule written down first, never by profit. All are marked REAL by the platform. Myfxbook and FX Blue refused automated access and were left alone.

| Signal | Market, weeks | Trades | Won | Profit factor | Drawdown: balance / equity | Mean holding | Signs |
|---|---|---:|---:|---:|---:|---|---|
| [Combo Profile 2026](https://www.mql5.com/en/signals/2362349) | 24 pairs, 52 | 949 | 94 % | 2.72 | 7 / 19 % | 15 h | Grid and martingale in the seller's list |
| [Capital flow tracker](https://www.mql5.com/en/signals/2358475) | gold, 47 | 637 | 83 % | 1.54 | 69 / 83 % | 36 min | By hand; margin load 309 % |
| [Gold Breakout PRO](https://www.mql5.com/en/signals/2351091) | gold, 52 | 149 | 68 % | 2.08 | 35 / 25 % | 17 h | 80 % of the growth in 12 days |
| [Precise Pair Trading Pro](https://www.mql5.com/en/signals/2329290) | EURUSD and gold, 70 | 1,066 | 55 % | 1.27 | 24 / 21 % | 3 h | 38 losses in a row |
| [UpEverest](https://www.mql5.com/en/signals/2308091) | AUDCAD, 86 | 632 | 80 % | 2.35 | 3 / 19 % | 23 h | Losses held open |
| [MSC Gold Stable Pro](https://www.mql5.com/en/signals/2231030) | gold, 138 | 1,273 | 81 % | 2.36 | 26 / 34 % | 59 min | Sister of a grid |
| [Real BXD](https://www.mql5.com/en/signals/2400928) | gold, BTC, 6 | 256 | 34 % | 0.56 | 56 / 4 % | 2 h | Larger lots on losers |
| [MSC SuperGold Pro](https://www.mql5.com/en/signals/2304847) | gold, 111 | 3,171 | 77 % | 1.80 | 53 / 34 % | 1 h | A subscriber reports adding to losers |
| [MSC Gold Invest Pro](https://www.mql5.com/en/signals/1988269) | gold, 183 | 1,845 | 78 % | 1.56 | 29 / 23 % | 2 h | Grid, in the seller's words |
| [Guns FX](https://www.mql5.com/en/signals/2362532) | gold, 47 | 349 | 69 % | 1.59 | 12 / 2 % | 12 min | Stops; no trade for 23 days |
| [MT5 209231650](https://www.mql5.com/en/signals/2396767) | gold, 25 | 634 | 74 % | 4.01 | 11 / 1 % | see below | None visible |
| [Gold Trend Following](https://www.mql5.com/en/signals/2399065) | gold, 296 | 1,151 | 62 % | 1.67 | 28 / 23 % | 4 h | Open loss of 19 % of the balance |
| [TrendSync](https://www.mql5.com/en/signals/2399067) | gold, 209 | 859 | 62 % | 1.59 | 29 / 22 % | 6 h | Adds to losers; open loss of 18 % |

* **Closed results hide open losses.** Profit factor and win rate count closed trades only. Lot size per trade is not shown anywhere. Expectancy per trade, win/loss ratio, worst trades and margin load are in the local report.
* **One record is not explained by its shape:** 209231650. Its rule is not stated, it covers 96 trading days, and its result probably depends on the fill in the first seconds (the page names two holding times that do not fit). It is a reason to doubt fills, no evidence of an edge.
* **Base rate** (all 3,604 listed signals, our estimate): about 12 % of new signals are still listed after one year, about 3 % after two (MEDIUM for the order of size, LOW for the figure). "Not listed" is not "blown up". The best of 3,604 records without any skill would show a t of about 3.6.
* **Studies:** followers of the best past returns lose (social trading, abstract); 97 % of persistent day traders in Brazil lost (abstract); managed futures 1994-2012 left nothing after fees (abstract). One study of 428 currency accounts is favourable (parts read).
* **No mechanism** in these records is stated, testable, still open and plausible above our cost. Nearly all totals reach past 2026-08-10 and may not be used to choose anything.

## 6. TECHI Architecture Gap Analysis

### 6.1 Components

| Component | State | Gap or duplicate |
|---|---|---|
| Strategy Factory, Research Engine, Research Worker | Deployed | None that blocks research |
| Edge Discovery | LAB scripts, one sealed plan each | No common plan sheet; verdicts of decision A are a rule for people, not in code |
| Adaptive Learning | Deployed, development data only | Its effect is not judged: no candidate came out. Six formats of lessons: add no seventh |
| Decision Intelligence (OD-07) | Deployed, measuring | None. Stays unchanged |
| Fusion, Fusion 2 | Deployed; Fusion 2 is shadow only | Regime word of the models never compared with the calculated regime |
| Market Intelligence | Deployed: bars, dollar, silver, release times | No expectation of a release; no value shown for a feature |
| AI Assistant | Deployed, 39 tools | See section 11 |
| Research Knowledge Registry | Deployed; newest entries only in source | Informs, blocks nothing, by design |
| Scalping Engine | Deployed, protocol 7 by the records | Untouched |
| Intraday Engine, PAPER execution | Deployed | Entry without slippage and with commission 0, while the scorecard assumes 0.05 USD a side and Scalping 0.10 USD and 7 USD a lot: **their results are not comparable** |
| Shadow experiments | Deployed | Serve as PAPER challenger already |
| Risk Engine | Sizing and stops in use; `RiskKernel` and `CircuitBreakers` have no production caller | News blackout and minimum confidence in `risk_config.yaml` protect nothing on the PAPER path. Known; the text misleads |
| MT5 Gateway | Deployed, order routes locked | None |

### 6.2 The operator's chain on the existing code

What each link must never do is fixed in [CLAUDE.md](../../CLAUDE.md). The paths in the code are in local report R7.

| Link | Information used | Forecasts | Economic value shown | Accuracy and uncertainty | Baseline | Abstains when | Decay noticed by | Class |
|---|---|---|---|---|---|---|---|---|
| Market Information | Broker bars, quotes, ticks, release times | Nothing | Not applicable | Freshness checks | None | A stale value is left out | Feed measurement | **EXISTS** |
| Feature Intelligence | The same bars, dollar, silver | Nothing | None | Causality tests only | None | Feature missing | Nobody | **EXISTS PARTIALLY** |
| Market Regime | Models' word, and a calculated trend | Describes only | None | Not measured | None | No majority: HOLD | Nobody | **DUPLICATE** |
| Opportunity Detection | Closed bars, spread | When to ask, not where | None | Counts | None | Gate refuses | Nobody | **EXISTS PARTIALLY** |
| Directional Probability | The agents' snapshot | P(up in 60 minutes) | **Not known yet** | Brier, calibration, a limit valid at every look | Past share of rises, 0.5, same hour | 0.5 | Versions described | **EXISTS**, measured only |
| Expected Net Edge | Cost, stop, a claimed edge | Nothing per decision | None | None | Cost alone | No claim | Nobody | **MISSING** per decision |
| Execution Quality | Spread, modelled slippage | Cost | Not applicable | Move from signal to fill | None | Stale quote, wide spread | By hand | **EXISTS PARTIALLY** |
| Risk Control | Ledger, quote, ATR, margin | Loss at the stop | Not applicable | Planned against booked loss | None | Coded refusals | Daily limits | **EXISTS** |
| PAPER Evaluation | Ledgers, shadow pairs | Nothing | Descriptive | Paired difference by day | Arm A0 | Hidden below 50 pairs | **Nobody** | **EXISTS PARTIALLY** |
| Adaptive Learning | Development evidence | A testable change | None shown | Prediction against outcome | Random strategies | Too few trades | Nobody | **EXISTS**, development only |

**Answer: yes, the chain can be built by connecting, without another platform.** A link from the probability through the net edge to the PAPER decision is **not** proposed: the rules forbid it, and the probability has no proven value yet.

### 6.3 Functions that are likely to be asked for

| Class | Functions |
|---|---|
| **EXISTS** | Calibration (measured), abstention, knowledge from failures, PAPER challenger (shadow), registry of hypotheses, trial counting, cost feasibility check, probability beside BUY/SELL/HOLD, redundancy of agents, cross-asset features, experiment tracking |
| **EXISTS PARTIALLY** | Model comparison, refusal of repeated ideas (equal rules yes, near-copies no), net-edge calculator (planning only), slippage measurement (PAPER only), power calculator (independent trades only), point-in-time macro store (dates without values), drift of agents after a change (described, not tested) |
| **MISSING** | Degradation monitor and structural change detection (nothing to watch yet), the three verdicts of decision A in code, comparison of the two regimes |
| **UNNECESSARY** | A new platform, feature store, experiment tracker, model registry, PAPER engine, replay engine or learning format |

### 6.4 The gap that matters

The policy asks for forward PAPER results before DEMO eligibility (`research/qualification.py`). The code asks for 8 active weeks, 100 closed trades, a campaign pass, a validated hold-out, native acceptance and the operator's approval (`factory/lifecycle.py`, `check`). **Nothing reads whether PAPER made or lost money, and the evidence shown to the approver does not say it** (`factory/promotion.py`). Checked by the auditor, the validator and the lead.

Adding the policy's own "G4 mandatory (forward)" is no cure: after 8 weeks G4 would ask for a yearly ratio of about 14.5. A forward rule that can be met is needed, and with it a decision of the operator about the text of the policy.

## 7. ProScalping Findings

**Technical feasibility and the existence of an advantage are kept apart.** These are horizons of research, no permission for tests. Protocol 7 is untouched.

| | 5 to 30 seconds | 30 to 60 seconds | 1 to 5 minutes | 5 to 15 minutes |
|---|---|---|---|---|
| Possible frequency | up to 120 slots an hour (ceiling) | 60 to 120 | 12 to 60 | 4 to 12 |
| Information with published value | Order book, quotes of many dealers | The same, gone at 60 s | Deal flow (1998-2003), small | Weak |
| Cost against the usual move, London/New York | About the whole move or more | 67 to 95 % | 30 to 67 % | 17 to 30 % |
| Right trades needed, London/New York | 98 % at 30 s, impossible below for a usual move | 84 to 98 % | 65 to 84 % | 59 to 65 % |
| The same over all sessions | Impossible for a usual move | Impossible for a usual move | 79 % at 5 minutes | 66 to 79 % |
| Delay | Matters; a stall of the database of 2 s is a large part | Acceptable | Small | Irrelevant |
| Quality of our ticks | Describes a move, cannot prove that no tick is missing | Enough | Enough | More than enough |
| Order book needed | Yes | Probably | For new information | No |
| Possible in MT5 | Partly; races in the first second are lost | Yes | Yes | Yes |
| Events needed for a net 1 bp, with the programme's count | 191 (about 18 sessions) | 993 to 3,521 after bursts | 1,904 (about 170 sessions) | 5,797 (about 530 sessions) |
| PAPER against real | Largest gap | Large | Medium; stops are the weak point | Smallest, still 0.5 to 1.5 bp |
| **Advantage shown** | **No** | **No** | **No** | **No** |

Moves below 5 minutes and at 10 minutes are estimates (root of time). Sessions assume 11 events a session, as in T2.

**Information**

* **We have:** our broker's bid and ask with milliseconds, spread and speed of quotes, bars.
* **The two terminals could give more:** tick flags (almost nothing new), spread of Standard against Raw, perhaps a depth of market (not checked). They are two accounts on **one** server of **one** broker, so comparing them gives no second price and no lead.
* **Needs other sources:** trades and book of gold futures (licence: no AI, no live use), LMAX or EBS depth, quotes of many dealers.
* **MT5 cannot give for spot gold:** real trades, their size and side, the market's order book, the place in a queue, the chance of a passive fill.

**Passive orders do not change the equation.** A buy limit is filled when the ask reaches it, so spread and commission are still paid, and no rebate was found. At best the cost falls from 1.8 to 1.0 bp, and only if the slippage we assumed is real. **Market making is not possible** for the client of an MT5 broker, who is the counterparty of the broker.

**The drift burst** was the one published effect that looked larger than our cost (78 % reversals in gold futures, 2012-2017). Its events are dated at the peak, which is known only afterwards. On random prices that dating alone gives a slope of up to about -0.18 against -0.19 published; dated at the first crossing nothing is left. So it is **no evidence of a tradable effect**; how much of it is real is unknown. It lies close to the closed S03 and T2. No trial is proposed.

**Conclusion:** no place was found. T1, T2 and OD-57 stand as recorded and nothing in them is reopened.

## 8. Smart Intraday Findings

### 8.1 Mechanisms on H1 and H4

The visible effect is the smallest one a single test finds in four of five cases. The spreads of 45 to 100 bp behind it are assumptions.

| Mechanism | Published size on gold | Visible on 5.7 years | Answer |
|---|---|---:|---|
| Macro surprise, 5 to 60 minutes | at most 3 bp | 6.4 bp | Too small; consensus as it stood is missing |
| FOMC, CPI, payrolls, 1 to 4 hours | not found | 14.5 bp | Not shown |
| Press conference against the statement | not found for gold; eight events a year | 29 bp | Not shown; its sign changed inside one Chair's term |
| Treasury auctions (new) | derived, not published: 0.7 to 0.9 bp | 6.3 bp | Not shown for gold, probably far too small |
| Gold after an extreme fall of US shares | direction only (abstract) | 8.3 bp | Not shown |
| Dollar pattern around the fixings | about 2.5 bp in the dollar itself | 3.3 bp | Refused for its size |
| Gold fund, fifth half hour predicts the last | about 0.6 bp a day | 1.1 bp | Refused for its size |
| "Abnormal day" goes on | 70 and 105 bp | 21 bp | **No evidence:** the finished day picks the day |
| Momentum inside the day after 2020, night against day, tree model on H1 | two public tests and one repository, negative | | Not shown |
| Fund flows, option expiry, central banks, Chinese night session, news text | no usable size on gold | | Not shown |

### 8.2 Does combining weak signals help?

**Only if the parts already know something, differ from each other, and have their signs fixed beforehand.** We have no such parts today; our five agents read one snapshot and count as about two.

* With one decision a day on 3.7 years, fitted weights lose about two thirds of a real advantage (simulated, rebuilt). With 33,000 separate hours they lose about 8 %; there the size of the signal and changing conditions are the obstacle.
* To pay 2.1 bp on every trade a forecast needs a correlation with the next move of about 0.12 on H1 and 0.07 on H4. Ten signals of 0.02 that overlap a little reach 0.04.
* A combination is **not** stronger when its parts read the same bars, have no advantage, were chosen because they looked good, or trade more often and pay the cost each time.

### 8.3 Direction, size and money

Net result of a trade: **E = (2p - 1) x mean move - cost**, if being right does not depend on the size of the move. Trade only if this stays above zero with a margin for the error of p; else HOLD, which costs nothing.

| 2024-2025 | Mean move | Cost | Break-even | At 55 % right |
|---|---:|---:|---:|---:|
| H1, all sessions | 13.3 bp | 2.1 bp | 58.0 % | -0.8 bp |
| H1, London/New York | 20.9 bp | 1.8 bp | 54.2 % | +0.3 bp |

More often right than wrong can still lose. HOLD turns a small loss into a small gain only if the probability is true: at 54 % skill in London/New York about 40 % of the hours would be traded at +1.2 bp each, in the ideal case. No such skill is shown.

### 8.4 What can be forecast

| Quantity | Forecastable | Score | Here |
|---|---|---|---|
| Direction | Hardly | Brier, log loss, discrimination, `(2p - 1) x move` | Being measured (OD-07) |
| Size of the move | Yes | Error against a simple reference | Closed (NO-GO by its frozen rule); ATR14 stays |
| Distribution of results | Width yes, centre no | Coverage, interval width | Description |
| Chance to cover the cost | Only through the size | Brier on "net above 0" | Adds nothing without direction |
| Chance of a fill | Only with an order book | | Not possible |
| Uncertainty of a figure | Yes | Coverage of its interval | Exists, by session |
| Extreme loss | Partly, with volatility | Count of breaches | About 2.5 events a year at 1 %: too few. Keep hard limits |

**Order of judging a probability:** baseline first; then discrimination (does it sort?); calibration (cheap to repair, worth nothing alone); gain over the baseline by session; coverage against accuracy; net value over **all** decisions. Accuracy of direction is never profit.

## 9. Adaptive Learning Feasibility

### 9.1 Methods against our amount of data

We have at most 23 separate one-hour outcomes a session, and 100 to 300 trades a version.

| Verdict | Methods | Why |
|---|---|---|
| **Suitable now, for judging** | Bayesian shrinkage of a result, equal-weight combination, probability scores, intervals, tests valid at every look | All but the shrinkage exist here |
| **Only for monitoring** | CUSUM and change points, drift detectors, regimes by rule, conformal intervals for the size of a move | An alarm, never a switch |
| **Only with more data** | Logistic regression (900 to 2,500 separate hours for each parameter), calibration of an agent (300 to 3,000), learned weights, Kalman filter | |
| **Not suitable** | Gradient boosting, mixture of experts, meta-labeling, hidden Markov models as a switch, live online learning | Too much freedom for our sample; meta-labeling needs a first rule that already works |

**Learned weights, honestly:** in the simulation they beat equal weights within 20 to 65 sessions if one agent is clearly better and nothing changes. After one change of a model they are worse than equal ones. The switched-off dynamic weighting would gain almost nothing and stays off. OD-07 forbids the use of its results for this.

### 9.2 The controlled cycle

| Step | State here | Missing |
|---|---|---|
| 1 Observe | Exists: statistics, outcomes, scorecard | Nothing |
| 2 Diagnose | Exists: reasons of failure, market against strategy | Whether a live result still fits its promise |
| 3 Identify information | Exists: register, ended families, feasibility | Nothing |
| 4 Propose | Exists; a proposal is no evidence | Nothing |
| 5 Register hypothesis | Exists | Its trial budget is stored and not enforced |
| 6 Validate | Exists; method 3 is off | Decisions B to E, only with a candidate |
| 7 Shadow evaluation | Exists: paired, blind below 50 pairs | Nothing |
| 8 Operator approval | Exists | Nothing |
| 9 PAPER challenger | Built, locked | A candidate; the forward check of 6.4 |
| 10 Monitor or reject | States set by hand | **A test for degradation and a rule for an alarm** |

**Answer: yes, with the existing system.** Eight of ten steps exist, step 9 waits for a candidate, step 10 needs one page of rules with the first candidate, no engine.

### 9.3 How long it takes to notice that a strategy died

Mean delay in months, simulated, rebuilt by the validator with the same result. One look after each trade, independent results, true ratio known.

| Yearly Sharpe ratio falls | One false alarm in 2 years | One in 5 years |
|---|---:|---:|
| 1.5 to 0 | 7 | 12 |
| 1.0 to 0 | 9 | 17 |

* More trades at the same ratio do not help. Calendar time counts.
* If strategies live 3 years on average and one false alarm in 2 years is accepted, 42 % of first alarms are true (1 year: 71 %, 6 years: 26 %). **An alarm asks for a review; it never retunes, resizes or replaces anything.**
* Eight weeks of PAPER cannot show degradation.
* The scorecard's limit is no smoke alarm: it would need 44 to 106 months (median).

### 9.4 Limits that stay

No automatic adaptation in production. No protected PAPER data for training. Every change is a new version with its own count, reversible, approved by the operator.

## 10. Statistical Validation

| Check | Researchers | Validator's own code |
|---|---|---|
| Abnormal day on random numbers | 61 to 85 bp; honest entry about 0 | 48 to 63 bp over both sides; honest entry -0.9 to +1.5 bp |
| Drift burst on random prices, at the peak / at first crossing | slope -0.20 / about 0 | -0.07 to -0.18 by volatility model / about 0 |
| CUSUM, 1.5 to 0, one false alarm in 2 / 5 years | 6.8 / 11.6 months | 6.9 / 11.6 |
| CUSUM, 1.0 to 0 | 9.1 / 16.6 | 9.1 / 16.7 |
| Ratio asked for by G4 on 7.7 / 36 years | 5.48 / 5.0 | 5.48 / 5.02; never below 4.7 |
| Ratio confirmed in four of five cases, 1.5 / 22.3 new years | 2.7 / 0.69 | 2.9 / 0.71 with the platform's formula |
| Best t of 672 / 3,604 / 24,500 records without skill | 3.1 / 3.6 / 4.1 | 3.13 / 3.59 / 4.07 |

* **Power:** most "years needed" are for one single test. With the real count the need is higher. That makes proof harder, it does not make an advantage less likely.
* **Selection bias:** see finding 5 of the summary. **Every event rule is to be run on random walks first.**
* **Survivorship:** public lists show those still there. **Leakage:** old data cannot test the judgement of a language model. **Regimes:** a test over 22 years assumes one constant advantage through several different markets.
* **Economic feasibility:** every break-even depends on a slippage that was never measured.
* **Not rebuilt:** survival rates of public signals, the simulations of weights and calibration, the powers of section 7.
* **Limit of the validation:** the validator is another session of the same kind of AI model, had seen the reports' figures before writing its code, and may share blind spots.

**Corrections to earlier documents** (no verdict changes): CFTC positions are no longer weekly (cycle 3). Cycle 2 called NautilusTrader "already implemented"; that does not hold for passive orders and one program for replay and live. The entries of protocol 6 at a quote from before the decision are 67 of 223 at its end; "59 of 199" in cycle 2 was counted while it ran.

## 11. AI Assistant

No second assistant, no change of permissions or of the Claude integration, no change of any screen.

| Task | Today | Really missing |
|---|---|---|
| Analyse evidence, explain failures | Studies with reasons, results, refusals, lessons | Nothing essential |
| Find gaps | Search of studies and tested mechanisms | How often a period of data was already read (`burn_register.py` exists, nobody calls it) |
| Propose research and improvements | Briefs and recommendations; a closed idea needs a written difference | Nothing essential |
| Compare methods | Reads studies side by side | Low value |
| Prepare frozen hypotheses | A strategy hypothesis is recorded before its test | **A LAB plan: useful effect, sessions, power, three verdicts, check on random walks** |
| Follow progress | Status of a strategy, measured recommendations | Nothing essential |

It does not read the scorecard. That is a rule, not a gap.

## 12. Opportunity Matrix

No minimum number was set. **None is READY FOR RESEARCH PLAN.** The mechanisms of 8.1 that do not appear here are NOT JUSTIFIED.

| | A. Combined forecast of the agents | B. Macro surprise, expectations stored from now on | C. Positions of retail clients, used against them | D. Slow rules over many markets |
|---|---|---|---|---|
| **Source** | OD-07; [combination review](https://arxiv.org/pdf/2205.04216) | Cycle 2; [FEDS 2026-010](https://www.federalreserve.gov/econres/feds/files/2026010pap.pdf) | [EUR/USD 2025, abstract](https://clok.uclan.ac.uk/55052); against it [OANDA study](https://eprints.lancs.ac.uk/71649/1/_paper.pdf) | Cycle 3; [trend 2026](https://arxiv.org/pdf/2607.01550) |
| **Economic argument** | Errors of different forecasters cancel | Price moves by what was not expected | Impatient small traders pay | Slow investors; many independent small bets |
| **Published evidence** | Strong for economic series, weak for returns within the day | Strong for minutes, none for hours after costs | Two papers with opposite signs; nothing on gold | The best of all rows, and weaker since 2009 |
| **Effect size** | Unknown; protected | At most 3 bp after 5 minutes | Not found | Sharpe ratio 0.54 to 0.60 on 50 markets; slow trend on about 100 futures 0.70, after 2009 0.40 |
| **Information needed** | Enough forward answers | Consensus, figure, time | History of positions with times | Daily prices of 50 or more markets, dated financing |
| **Information we have** | Recorded since 2026-12-27 | Release times only | None | Six instruments, about three independent |
| **Expected cost** | 2.1 bp a trade; no money | 2.1 bp and more after a release; 5 to 29 USD a month | Not known | Low per trade; a data licence, price not asked |
| **Statistical power** | 54.6 % right is found by session 130 in 85 % of the cases | 3 bp needs about 26 years | Cannot be stated | 0.4 to 0.6 needs 22 to 50 years of history, which exists for such markets |
| **Overfitting risk** | Low if fixed before reading, high if fitted | Low with one rule | Not known | Medium: many rules were tried by others |
| **Risk of changing regimes** | Medium: models and prompts change | High: the sign for inflation depends on the Fed | High | Medium |
| **Reusable here** | Scorecard, sealed plan | Reader of outside series, sealed plan | The same | LAB multi-asset code, sealed plan |
| **Work** | One page, fixed before the scorecard is read | One daily record, after the rights are clear | Read the full paper when it opens (2027-03-19) | A new data set and a new scope |
| **Value of the information** | Modest, free | Low for trading, modest as correct context | Low | High for the question, but it leaves "gold first" |
| **Limits** | Five readers of one snapshot | No past can be rebuilt | Licence unknown | Not Scalping, not Intraday |
| **Recommended** | Wait for the scorecard | Ask the sellers one free question | No trial | The operator decides after the scorecard |
| **Class** | **REQUIRES METHODOLOGY APPROVAL** | **REQUIRES NEW DATA** | **REQUIRES NEW DATA** | **REQUIRES NEW DATA** |

| | E. Gold after an extreme fall of US shares | F. Reversal after a drift burst, dated in real time | G. Quotes of many dealers, futures order flow | H. Slow trend on gold alone |
|---|---|---|---|---|
| **Source** | [Baur, Kuck 2020, abstract](https://ideas.repec.org/a/eee/finlet/v33y2020ics1544612319301448.html) | [Christensen and others](https://arxiv.org/pdf/2601.08974) | Order-flow papers, local report R4 | [Cycle 3](SF_EDGE_DISCOVERY_3.md) |
| **Economic argument** | Late buying of a refuge | Impatient sellers pay for liquidity | Better informed trades move first | Slow investors |
| **Published evidence** | Abstract, 2007-2018, no costs | No costs, no later sample; dated afterwards | Repeated for shares and currencies, never above 2 bp after costs | Not robust to data snooping |
| **Effect size** | Not found | -0.19 of the burst at the peak; about 0 on random prices at first crossing | About 1 bp or less | About 3 % a year before financing |
| **Information needed** | Full paper, hours, dated swap | The authors' result at first crossing | A licence, a fast feed | Decades, dated swap |
| **Information we have** | Bars of both for the released years | Ticks already used up | COMEX history, local only | 7.7 years |
| **Expected cost** | 2.1 bp and one night | 2.1 bp, more in a burst | From about 1,700 USD a month for a book | Swap of every night |
| **Statistical power** | 8.3 bp visible on 5.7 years; events cluster | Events are enough | Events are enough | 4.3 % a year visible in 37.6 years |
| **Overfitting risk** | High: threshold, hour, holding time | High | Medium | High |
| **Risk of changing regimes** | Very high | Medium | High: the fastest win | High |
| **Reusable here** | T2 pattern | T2 pattern | `event_replay.py` | T2 pattern |
| **Work** | Plan and script | A letter | A new infrastructure | Two letters, a plan |
| **Value of the information** | Low | Low | Low without a published gold effect | Low |
| **Limits** | Seen mainly in crises | Close to the closed S03 and T2 | Exchange terms on AI and live use | Not Intraday |
| **Recommended** | No | No trial; letter optional | No | Parked as before |
| **Class** | **NOT JUSTIFIED** | **NOT JUSTIFIED** | **REQUIRES NEW DATA**, not recommended | **REQUIRES NEW DATA**, parked |

**REJECTED BY EXISTING EVIDENCE** (own studies, unchanged): breakout, pullback and reversion on M1 and M5 (OD-57), T1, T2 and S7. Closed as recorded: opening range, COMEX flow conditions, dollar and silver A and B, R013-EV, the volatility check, `9eb2ce6a`.

## 13. Development Roadmap

Times are the agent's own working time, estimated; waiting for approvals, answers and the market is named apart.

### 13.1 P0: necessary

**Nothing is to be developed.** Two things already run and must not be disturbed: the scorecard of OD-07 and protocol 7 until the end its plan names.

### 13.2 P1: high value

| | P1-1 LAB plan sheet with a check on random walks | P1-2 Forward PAPER check and alarm rule | P1-3 Free letters |
|---|---|---|---|
| **Present state** | Decision A is a rule for people; each study wrote its own plan | 8 weeks and 100 trades are checked, the result is not; no alarm | Swap and Bank of England letters drafted, not sent |
| **Problem solved** | False effects from dating, missing power, forgotten costs | A losing strategy could pass PAPER; a dead one would not be noticed | Missing facts that cost nothing |
| **Evidence** | Two published gold results fall to this check; the validator rebuilt both | Read in the code by auditor, validator and lead; delays rebuilt | No dated swap rate exists here; old consensus unproven |
| **Reused** | T2 pattern, `factors.py`, `feasibility.py`, `burn_register.py`, `LAB_LOOKS` | `lifecycle.check`, `promotion`, the rule text in `method3.py` | Drafts of cycle 3 |
| **Change** | One small LAB module: useful effect, sessions, power, break-even cost, earlier looks, verdicts, and the event rule run on synthetic walks | One guard, the PAPER result in the approval evidence, one page with the alarm rule | Sending by the operator |
| **Depends on** | Operator's approval | A first candidate; a decision on "G4 forward" in the policy | Operator |
| **Cost** | 0 USD | 0 USD | 0 USD |
| **Time** | Under one hour, with tests and review | Under one hour, with tests; independent review because it is class C | Minutes; answers take as long as they take |
| **Technical risk** | Low; LAB, nothing installed | Medium; promotion code | None |
| **Statistical risk** | Low; synthetic walks are a model, so a pass proves nothing | False alarms, known beforehand | None |
| **Accepted when** | It catches the two published cases and a planted look-ahead, passes a true planted effect, and repeats T2's counts of power | A losing PAPER record is refused in a test; the alarm rate on synthetic results equals the one chosen | An answer in writing |
| **Expected effect** | Fewer false plans, each written faster | A safe last step | Opens or closes slow ideas for good |
| **Does not guarantee** | An advantage | That a strategy stays good | An answer, or a use for it |

**Order:** P1-3 and P1-1 may start after approval. P1-2 is written together with the first candidate and **before** it enters qualified PAPER.

### 13.3 P2: optional

| | P2-1 Assistant prepares the plan sheet | P2-2 Report: two regimes compared | P2-3 Controls for the strategy generator | P2-4 Misleading texts |
|---|---|---|---|---|
| **Present state, problem** | The assistant cannot write a LAB plan | Models' word and calculated trend are never compared | Ideas that must fail are never fed in; near-copies cost a trial | `risk_config.yaml` names protections that PAPER does not have; three cost bases are not explained |
| **Evidence** | Section 11 | Section 6.2 | Man AHL; our series hold few independent directions | Read in the code |
| **Reused, change** | P1-1 and the existing task kinds; one tool | Recorded snapshots; one read-only report | Generator 9, screening; a test set | Comments and documents |
| **Depends on** | P1-1, an API release | Operator; OD-07 stays untouched | A next AI campaign, which is not recommended now | Nothing |
| **Cost, time** | 0 USD; under one hour and a release | 0 USD; under one hour | Paid calls need approval; about one hour | 0 USD; minutes |
| **Risk: technical / statistical** | Low / none | Low / read as an edge, which it is not | Low / low | None |
| **Accepted when** | A plan with a missing field is refused | Agreement by hour, no result shown | Planted bad ideas are refused | Text equals the code |
| **Effect; no guarantee of** | Less hand work; ideas | Knows whether the regime rule blocks for a reason; profit | Less praise of everything; good ideas | Clarity; anything else |

### 13.4 PARKED: not enough evidence

| Subject | Opened by |
|---|---|
| One-minute gold futures 1987 to 2009 (220 USD) | One frozen candidate, decisions B to E, and the years classified as confirmation only. Would show a ratio of 0.7 **if** the advantage was the same through 22 years of another market. Searching there for ideas would destroy its only value |
| Consensus store (5 to 29 USD a month) | A written proof of old time stamps, or a decision to change the agents' context |
| Combined forecast of the agents (A) | A scorecard verdict that an agent knows the direction |
| Retail positions (C) | The full paper, a figure for gold, a licence |
| Collection of our own ticks, LMAX depth, order-flow feeds | A published gold effect above about 3 bp, dated in real time |
| Many markets (D) | The operator's decision to leave "gold first" |
| Online learning, boosting, mixture of experts, meta-labeling, hidden Markov models, reinforcement learning, pretrained forecasters | Evidence on one instrument after costs |
| Measured slippage of real orders | A candidate and a separate decision on the DEMO lock |

### 13.5 Where this leads

1. **Now to about the end of June 2027:** measure the agents, finish protocol 7, collect answers, keep the method sharp.
2. **If an agent knows the direction:** one frozen plan for idea A with net value after costs, then shadow, then PAPER challenger, with P1-2 in place.
3. **If none does by session 130:** no strategy is built on it (proposal of OD-67, still open). The honest choice is then between a system that measures and protects on gold, and a wider set of markets at slower horizons. That is a decision about the business, not about software.

**No change of a screen is proposed,** so nothing goes to Figma.

## 14. Risks and Limitations

* **Searching is selection too.** Hundreds of papers were touched; an idea that looks good among them is no evidence.
* **Absence of a finding is no proof.** Chinese and Russian literature, paid research and Myfxbook were not searched.
* **Refused access, never worked around:** among others SSRN, NBER, ScienceDirect, CME, Citadel, Bloomberg, BLS, Forex Factory, Myfxbook, FX Blue and the Wayback Machine. Some papers were read as abstract or search result only; section 4 and the local reports say which.
* **Assumptions:** standard deviations around events, moves below 5 minutes, and our slippage, commission and order time.
* **Protected period:** some public pages show figures after 2026-08-10. None was used to choose anything.
* **The five agents, the researchers and the validator are related models** and can be wrong together.
* **The audit read code, not the running server.**

## 15. Operator Decisions

Nothing below is approved by this document.

| # | Question | Recommendation |
|---|---|---|
| 1 | Build P1-1, the LAB plan sheet with the check on random walks? LAB only, nothing installed | **Yes** |
| 2 | Make that check part of the rule for every new LAB study (section 10 of [method 3](SF_RESEARCH_METHODOLOGY_V3.md))? | **Yes** |
| 3 | Send the free letters: dated swap rates to the broker, with the question about depth and execution statistics; one question to FinanceCalendar and Econoday about old time stamps? | **Yes, the broker first.** The Bank of England letter stays optional |
| 4 | Keep gold of 1987 to 2009 unread, for one later confirmation only, and buy nothing now? | **Yes** |
| 5 | Write P1-2 with the first candidate, and decide then what "G4 forward" means? | **Yes**, not earlier |
| 6 | Confirm the proposal of OD-67: no strategy on the agents' direction if none knows it by session 130? | **Yes** |
| 7 | Gold only, or more markets at slower horizons? | **Not now.** After the scorecard |
| 8 | P2 items | P2-4 when convenient, the others only on demand |

Decisions B to E of OD-70 are not asked for again: they wait for a candidate.
