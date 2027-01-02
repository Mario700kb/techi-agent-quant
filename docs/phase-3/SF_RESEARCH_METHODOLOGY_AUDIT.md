# Audit of the research method (2027-01-02)

Decision [OD-69](DECISIONS.md#od-69), AQ #38. An audit of how we judge ideas, not another search for ideas.

**Nothing was changed.** No criterion, gate, recorded verdict or production setting was touched. No price was read, no historical trial was run, nothing was bought. Everything under "Proposals" waits for the operator.

## 1. The answer

* **The method is right for its first purpose and unsuited to the second.** It protects very well against false discoveries. It almost never finds or confirms an advantage with a yearly Sharpe ratio (after costs) of 0.5 to 1.0.
* **A better way exists, but it is no shortcut.** Search on the old years, freeze one candidate, and judge it only on data this programme has not searched, with a count of confirmations of its own. The code for the count exists (G4-C); today it has no data to work on.
* **The harder limit is time, not the gate.** Without any correction for earlier trials, 7.7 years show a Sharpe ratio of 0.9 in four of five cases, smaller ones less often (0.59 in half). A softer gate cannot repair that.
* **No market experiment follows from this audit.** Four methodical steps can be prepared (section 7).

Three AI sessions worked apart (they are not fully independent minds): one audited the statistics in the code, this document's author wrote the simulation, and another agent checked the simulation with its own program without being told the conclusions. The first and a fourth session then checked this text; their corrections are in it.

## 2. Where "a Sharpe ratio of about 2" comes from

G4 asks for a deflated Sharpe ratio (DSR) of at least 0.95. The bar is the best result expected from N trials without skill, plus 1.645 standard errors. With N = 4,814 that is 3.68 + 1.645 = **5.32 standard errors**; 7.7 years turn it into 1.92 a year.

| Rule on 7.7 years | Found in half of the cases | Found in four of five |
|---|---:|---:|
| G4 today, N = 4,814 | 1.92 | 2.22 |
| Bonferroni at 5 % on the same count | 1.53 | 1.84 |
| One single test at 5 %, one-sided | 0.59 | 0.90 |

The 7.7 years are the history of the LAB. The two development periods registered for gold cover 5.7 years; there G4 needs 2.23 and 2.58.

* "About 2" is therefore the ratio that passes **half of the time**, and a lower bound: it assumes that the trials differ by chance only.
* The gate lets a programme without any skill pass in **0.02 %** of the cases, not in 5 %. That is about 200 times stricter than its label suggests. With realistic heavy-tailed returns a true ratio of 1.0 passes in 0.9 %, 1.5 in 15 %, 2.0 in 60 % of the cases.
* **Bad losers raise the bar for new ideas.** The formula adds the spread between all recorded trials. If a tenth of them were real losers at -2, the needed ratio would go from 1.9 to 3.2. The value in production was in none of our documents (**read on 2027-01-02, after this audit: the needed ratio is 5.5**, [method 3](SF_RESEARCH_METHODOLOGY_V3.md), section 2); the code treats a trial without a recorded length as free of noise, which can only raise it.

## 3. The six questions

| Question | Answer |
|---|---|
| Is the threshold of about 2 calculated correctly? | Yes, as written. Its meaning was described too simply (section 2) |
| Are trials counted correctly for a new family? | As decided (OD-17, OD-39): a new family carries the whole count. 94 % of the 4,649 units of 2026-12-14 were hypotheses screened automatically by the evolution, in one recorded pilot three quarters of them variations of others. Such near-copies alone matter little: trials correlated 0.8 in groups of 100 act like about 760, which would lower 1.9 to about 1.7. LAB studies correct each in its own way, so a LAB "GO" has no uniform meaning |
| Is exploration kept apart from confirmation? | In the code, yes: span classes, sealed plans, one look. In practice the confirmation cannot succeed (section 4) |
| Can the criteria refuse small but useful advantages? | Yes, nearly always. Besides G4: at least 100 trades excludes slow strategies whatever their quality; the limit of 10 % drawdown on a fixed balance punishes many trades; doubled costs bind at high turnover |
| Is missing power recorded as NO-GO? | In some places, yes (section 5). The rule "at least 80 % power before a run" and its label NOT MEASURED are right |
| Is there a valid way to build evidence step by step? | Yes, on fresh data (section 6) |

## 4. The confirmation on unread gold data is practically impossible to pass

The frozen protocol for 2022-2023 tests one candidate on at most 390 sessions, but at the full count of the search ([validation_protocol.py](../../packages/maq-api/src/maq_api/research/validation_protocol.py)). The search is charged twice. The candidate would need a true ratio of 4.3 to pass half of the time; a true 2.0 passes in 0.2 to 0.3 % of the cases ([auditor's calculation](../evidence/research-methodology/auditor_a.out.txt)).

**Correction of our own documents:** [cycle 1](SF_EDGE_DISCOVERY_1.md) says that the confirmation finds 1.0 in 29 %, 1.5 in 56 % and 2.0 in 81 % of the cases. Those figures belong to one simple two-sided test at 5 % on two full years. They do not describe the frozen protocol.

The separate track G4-C counts confirmations only and is sound, but it is tied to 2010-2017, and its one claim (R013-EV) used that span. What is still unread: gold 2022-2023 (about 390 sessions), the five other instruments in those years, and the days to come.

## 5. Where "not shown" is called "refused"

No old verdict is judged again here. This table only says how much the recorded evidence carries.

| Record | What the evidence carries |
|---|---|
| T1, T2, P01 to P03, S01 to S05 | **A useful effect is excluded** at the tested costs and periods. Costs were about twice the largest plausible effect or more |
| USD and silver | One rule excluded after costs; the other nearly (its interval reaches +0.02 R) |
| COMEX conditions | Excluded only at the size of the stressed costs |
| COMEX filter on Scalping, H1 of the multi-asset study, R013-EV | The documents give no interval: cannot be told from them |
| Study of 2026-12-21, 8 records | A clear loss after costs in its period, mostly 2018; not shown before costs |
| Multi-asset study 1, M15 | **Not shown, not excluded:** +0.013 R a trade, interval -0.025 to +0.052. The plan said beforehand that a smaller effect gives NO-GO although it exists |
| Factor study FS-1 (72 tests), factory H1 to H3 and H5, rc-0029, evolution pilots | **Not shown.** "No edge before costs" says more than was measured |
| Volatility forecast | The fixed limits were missed; that is a decision about usefulness, not proof of no effect |

One rule in the code does it by itself: the factor study returns REJECTED when a factor has 100 effective cases and no evidence, without asking whether a useful effect was excluded ([factors.py](../../research_engine/factors.py), `classify`). In a synthetic world with a real effect of twice the stressed cost that happens in 55 % of the cases with 100 effective cases and one horizon, and in 17 % with three horizons ([auditor's calculation](../evidence/research-methodology/auditor_c.out.txt)). T1 and T2 already use the right form: NO-GO only if the upper bound lies below the cost, otherwise INCONCLUSIVE.

## 6. Which step-by-step methods hold

All on invented returns: heavy tails, changing volatility, 7.7 searched years, 1.5 untouched years, one year of PAPER. The plan was frozen before the first run ([evidence](../evidence/research-methodology/SIM_PLAN.md), [independent check](../evidence/research-methodology/VALIDATOR_REPORT.md)). Rows marked * come from the checker's program and were not in the frozen plan.

| Method | False alarms (level 3.04 % unless stated) | Finds 1.0 | Finds 1.5 | Judgement |
|---|---:|---:|---:|---|
| Today's bar, then a confirmation at 5 % (milder than today's protocol) | 0.00 % | 0.2 % | 8 % | Valid, nearly blind |
| **Fresh data only, own count** | 2.9 to 3.2 % | 40 % | 68 % | **Valid on any history,** if the fresh data is untouched and every test is counted and looked at once |
| G4-C of the repository on the same fresh data * | 2.1 to 2.4 % | 34 % | 64 % | Valid |
| Old and fresh years joined, 10 declared variants | 1.6 % | 67 % | 97 % | Valid only on a history nobody has searched: **not ours** |
| The same after 500 earlier looks nobody counted | **54 %** | | | **Invalid** |
| The same, charged with all 4,824 looks * | 2.9 % | 10 % | 56 % | Valid, but it does not show that the effect is still alive |
| PAPER judged every half year for three years, at 5 % | **5.3 to 5.5 %** | | | **Failed the frozen limit**, narrowly; the 3.04 % level failed too in the checker's larger run. Needs a stricter limit and a new test |

The controls that had to fail did: the best of ten variants judged as one gives 18 to 19 % false alarms, reusing the confirmation years 20 times gives 64 %.

**For us the figures are lower,** because R013-EV has used the first place in the count. The next claim has a level of 0.76 % (own calculation: normal returns, one variant, full years, ratio after all costs):

| Fresh data for the next claim | Finds 1.0 | Finds 1.5 | Finds 2.0 | Found in four of five |
|---|---:|---:|---:|---:|
| 2022-2023 alone | 12 % | 29 % | 52 % | 2.6 |
| 2022-2023 and one year of PAPER | 20 % | 49 % | 78 % | 2.0 |
| 2022-2023 and two years of PAPER | 29 % | 65 % | 91 % | 1.7 |

What the simulation leaves out: costs beyond the ratio, flattering PAPER fills, strategies with few trades, edges that fade.

**2022-2023 is "not used by this programme", never "unseen".** The language models that write strategies know those years. Published results of 2022-2023 were read for the opening range and other intraday families, so these may not use them (OD-DATA-4). Rules that read the broker's bar spread are refused there. A pass on those years alone should qualify nothing; days to come must carry part of the proof.

## 7. Proposals, in order

Each needs the operator's approval, holds for future studies only and changes no old verdict. Proposal 1 was approved on 2027-01-02 ([OD-70](DECISIONS.md#od-70), decision A).

| | Step | Why | Cost |
|---|---|---|---|
| 1 | **Three answers in every new plan:** GO; NO-GO only when a useful effect, fixed beforehand, is excluded; INCONCLUSIVE otherwise | Stops closing families that were only not shown | None |
| 2 | **A new confirmation protocol:** one frozen candidate, judged on 2022-2023 and on PAPER days to come, with the count of confirmations instead of the count of the search. Written and tested on synthetic data first; the frozen protocol stays as it is | The only change that gives a good candidate a real chance. **It is a real loosening** of that one step: from about 5.3 to 2.43 standard errors, held by the 5 % for the whole life of the programme | None; uses the unread years once |
| 3 | **PAPER evidence with fixed looks,** with a stricter limit than the one that failed here | Ends bad candidates early without spoiling the count | None |
| 4 | **Read the spread between the recorded trials once** in production, read only, one figure | Shows whether old losers hold the bar far above 1.9 | None |

Step 2 needs three decisions with it: 2022-2023 may be used through **one** route only, so the frozen protocol would have to give them up; adding them to PAPER days departs from OD-DATA-4 ("results of different periods are never added up"); days from 2026-08-10 on are protected.

Not proposed: lowering the DSR limit in the search, resetting the count, or joining the searched years with new ones.

## 8. The missing data

Prices and terms as seen on 2027-01-02, mostly through a page reader; the reading of licences is ours and no legal advice. "Visible" is the yearly Sharpe ratio one single test finds in four of five cases.

| Need | Best way | Coverage | Licence | Cost | What it opens |
|---|---|---|---|---|---|
| **Daily gold, decades** | 1. Ask the Bank of England (letter drafted) and LBMA, whose notice of 2025-11-12 offers non-members a non-commercial application [1]. 2. Norgate Data [2] | Bank of England 1979-2017; Norgate COMEX gold from 1979-10-30 | LBMA: its pages contradict each other, only LBMA can say. Norgate: storage and backtests for personal, non-commercial use only, **not for a company: ask first**; no hosted AI on a personal account, data deleted when the subscription ends, results may be kept | Letters free; Norgate futures 270 USD a year | Slow trend: visible 0.38 on 44 years, while 0.3 or less is expected. **Data alone does not make it testable** |
| **Swap rates of past dates** | Ask the broker (letter drafted); record the terminal's rate daily from now on; rebuild the past from the Federal Reserve's rates plus a mark-up | The broker's page shows no gold figure and no history [3] | Federal Reserve: public domain | Free | The true cost of a night. An error of one point a year moves the ratio of a position held all year by about 0.06 |
| **Macro data as first published** | Philadelphia Fed real-time set [4], releases of BLS and BEA, H.15 rates [5] | Decades | Philadelphia: research and education; Federal Reserve: public domain | Free | Regimes; the first figure of a release. Visible effect of a monthly release over 21 years: 9.5 bp. No seller with a proven record of the expectations of the time was found |
| **Positions of traders** | CFTC files and its dated notices of delays [6] | From 1986; by type of trader from 2006 | Public domain | Free | Visible 14 to 18 bp a week, or about 27 if only extreme weeks trade, against about 15 published as the average of 26 commodities before costs: **stays refused** (section 9). Since 2026-12-16 the report comes twice a week; a reader must not assume Tuesday and Friday |
| **Bid and ask** | Nothing to buy now. Own ticks grow only forward | Own COMEX quotes 2024-01 to 2025-09 exist | COMEX: fixed local rules only, no AI | 0 | 250 independent trades show about 3 bp, more than our cost of 2.1 |

The Federal Reserve closes the download page of its rates in 2027 (packages end on 03-31, the page on 07-01); files stay on the release pages.

**Dates taken from FRED.** Our list of events for 2010-2017 holds 257 rows. 192 of them (96 payroll, 96 CPI) name ALFRED as their source; 65 come from the Federal Reserve Board and can stay. The terms of FRED forbid to store or archive any portion of the content without written consent and do not exempt dates [7]. The dates are public facts, so the risk is small, but **the use is not clearly allowed**. Clean replacement: the release schedules of the White House budget office for all eight years [8], each actual date confirmed once in the archive of BLS, which a person must open in a browser. One year was compared: 20 of 24 dates agree, the other four are the releases moved by the shutdown of 2013. A new file is written; the old one belongs to a finished study and is not edited.

## 9. Myfxbook and the sources left open

**Myfxbook stays closed to us:** it refused the page reader twice (403). A person can probably read it in a browser (not tried). MQL5 was open: the first list pages and about 35 signals were read.

**Nobody shows an edge in gold over three years that a stated rule explains.** Four accounts with three strategies that trade gold (almost) only pass three years of monitoring on a real account; none of them says what its rule is. Their running totals reach past 2026-08-10, **into the protected period, and may not be used for any choice**.

| Kind of record | What was found |
|---|---|
| **Monitored, real account, gold only** | Eight signals. The longest, SteadyRock [9], was followed at two brokers from 2021-12 and 2022-06 (the seller moved its money to new accounts in mid-2026): 2,738 and 2,426 trades, profit factor 1.34 and 1.26, about 0.8 to 0.9 USD an ounce a trade, balance drawdown 48 and 38 %. 70 % of its trades are long in years of rising gold. Its t of about 2.5 (our calculation from the page's figures) is below the 3.4 that the best of 1,850 signals reaches without skill |
| **Real account, but history mostly imported** | Several signals with "200 weeks" have been listed only for months; one says it may add to losing positions |
| **Demo** | Hardly searched: MQL5 admits no demo accounts and Myfxbook was closed |
| **Backtests and sellers' pages** | No weight |

Survivors only: of 18 signals that searches still showed, 15 pages answer "not found" (no random sample).

**What the newly opened papers change in cycle 3** (no verdict turns):

* **Slow trend, weaker.** The abstract of the published gold timing paper says its results "are not robust to data-snooping biases" [10]. Our note rested on a summary of the draft; the full text stays closed.
* **Positions of traders, a reason corrected.** More than half of the effect comes after the publication, about 15 bp a side in six days, not 8 [11]. It is half the gap between the extreme fifths of 26 commodities, without costs; no figure for gold alone exists. That is near the visible size, and still no more than that: it stays refused.
* **Bond yields, weaker.** The 38 % comes from overlapping twelve-month returns; another study, one month ahead for 1991-2014, finds less than nothing (-3.07 %) [12]. That is a different test, no direct refutation.
* **"No record of three years"** is now "records exist, no testable rule".

**GitHub:** the descriptions of 20 active projects, no code. Nine report no edge, two say that most of their strategies fail, none shows a verifiable live record. **Since 2020** we found no reviewed study with more than 2 bp a trade on gold after costs, and none on the move into the COMEX close after May 2020.

Still unread: Myfxbook, the full texts of four papers, the fee pages of ICE.

## 10. Sources

1. [LBMA: benchmark tables are moving](https://www.lbma.org.uk/articles/lbma-benchmark-prices-data-tables-are-moving), [LBMA: prices and data](https://www.lbma.org.uk/prices-and-data/lbma-precious-metal-prices)
2. [Norgate futures](https://norgatedata.com/futurespackage.php), [licence](https://norgatedata.com/subscribe/eula.php), [start dates](https://norgatedata.com/data-content-tables.php)
3. [IC Markets swap rates](https://ic.com/en/trading-pricing/swap-rates)
4. [Philadelphia Fed real-time data set](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists)
5. [Federal Reserve H.15](https://www.federalreserve.gov/releases/h15/), [disclaimer](https://www.federalreserve.gov/disclaimer.htm)
6. [CFTC files](https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalCompressed/index.htm), [dated notices](https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalSpecialAnnouncements/index.htm), [release 9336-26](https://www.cftc.gov/PressRoom/PressReleases/9336-26)
7. [FRED terms of use](https://fred.stlouisfed.org/legal/terms/)
8. [White House budget office: schedules of earlier years](https://obamawhitehouse.archives.gov/omb/regulatory_affairs/prior_yrs_schedules)
9. [SteadyRock, first broker](https://www.mql5.com/en/signals/1309107), [second broker](https://www.mql5.com/en/signals/1566312)
10. Gold market timing, 4,128 rules, published 2020: abstract only (RePEc); the full text refused access
11. "A Tale of Two Premiums", version of December 2016, read in parts; the published text of 2020 was not opened
12. [Dichtl 2019, forecasting gold](https://www.boerse-institut.de/fileadmin/pdf/Dichtl_GoldMarket.pdf), read in parts
