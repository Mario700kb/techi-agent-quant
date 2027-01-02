# Edge discovery, cycle 3: other information and longer histories (2027-01-01)

Decision [OD-68](DECISIONS.md#od-68), AQ #38. Follows [cycle 1](SF_EDGE_DISCOVERY_1.md), [cycle 2](SF_EDGE_DISCOVERY_2.md) and the [reorientation](SF_RESEARCH_REORIENTATION.md).

**Result: NO QUALIFIED CANDIDATE. None of 26 ideas is ready for a counted run.** No price was read, no backtest was run, no strategy was built and no trial was used.

Three researchers searched in parallel: microstructure and other markets; models, regimes, exits and public records; macro, positioning and long histories. A fourth one audited our own tools, a fifth one attacked the result without having taken part in it. It confirmed the result and corrected several reasons; the corrected figures stand below.

## 1. How an idea is judged

* **Cost:** 2.1 bp a trade on the Raw account at the prices of 2024-2025, 2.7 to 3.7 bp at those of 2018-2021.
* **Visible effect:** `2.8 x standard deviation / sqrt(number of independent trades)`, the smallest effect one test finds in four of five cases. Our own history is 7.7 years. The standard deviations are assumptions or come from the source.
* **The programme's count:** with about 4,814 earlier trials (4,806 at cycle 1, four each from T1 and T2) a candidate needs a true yearly Sharpe ratio of about 2 on 7.7 years.
* **New information is needed:** something from outside gold's own bars, or a much longer history. Models, regimes and exits work on the same bars; they were read again only for evidence published since.

## 2. The ideas closest to a test

| | Slow trend on gold, 24 months | Momentum into the COMEX settlement | Shanghai premium, 10 days | Positions of speculators (CFTC) | Silver into the settlement |
|---|---|---|---|---|---|
| **New information** | A free history of decades | Who must trade before 13:30 New York: hedgers of options and leveraged funds | Demand in China, from outside the price | Weekly public positions | The same paper, a market we do not trade |
| **Who would pay** | Slow investors | Hedgers who cannot wait | Importers bound by quotas | Impatient speculators | As for gold |
| **Tested by us before?** | No; trend on H4 and D1 is parked | No; only US500 was considered | No | No | No |
| **Published** | 0.53 to 0.61 % a month against 0.31 % for holding, 1990-2015, the best of 4,128 rules [1] | Slope 1.09 % on the day's move until 30 minutes before the close, 1.43 % on the move until the end of the first half hour; 1984-2020, no costs in the paper [2] | 13 USD between high and low premium, 2011-2015 [3] | About 16 bp in the next week, mean of 26 commodities, 1994-2012 [4] | Slope 2.93 % on the day's move until 30 minutes before the close, 1983-2020 [2] |
| **What is left for us** | About 3 % a year before the cost of holding; probably a Sharpe ratio of 0.3 or less | **About 0.8 to 0.9 bp a day before costs.** After a move of 200 bp about 2.2 bp, no more than the cost, on an assumed 97 days in our history, where only 7 bp would be visible | A Sharpe ratio of 0.5 at most | About 8 bp: half comes between Tuesday and the publication on Friday | About 4.4 bp a day before costs |
| **Cost** | Swap of every night: no dated rates exist | 2.1 bp and more | Ten nights of swap | Five nights of swap | A spread of 0.03 on the broker's page (unit not stated; in dollars 4 to 10 bp at prices of 70 to 30 USD) |
| **Visible effect** | 4.3 % a year, or a Sharpe ratio of 0.46, in the 37.6 years of the Bank of England; 0.3 needs 87 years | 1.0 to 1.3 bp | 64 bp for a simple mean on 7.7 years | 15 bp a week from 1992, 17 bp from 2000 | 2.9 bp |
| **Baseline** | Holding gold; the same rule on random walks | The same half hour on days with a small move | Days with a usual premium | The same week without a change of positions | As for gold |
| **Reopened by** | Dated swap rates **and** a lawful daily series | A published gold slope of about 4 % or more after 2020 | Written permission for the data and a result after 2016 | A result for gold alone, measured from the publication | A round trip below about 1.5 bp |
| **Verdict** | NEEDS DATA | REFUSED: below the cost | NEEDS DATA, not recommended | REFUSED: too late and too small | REFUSED: below the cost |

**Even with both answers the slow trend stays too small to be seen:** the long series holds all the years of the published sample, and about 3 % a year is expected where 4.3 % would be visible. The letters are worth their price for other slow ideas and for the cost of a night, not as a promise for this one.

None of them gets a sealed plan: a run of the first needs data we do not have, and the others would at best show a real effect that costs more than it earns.

**If the slow trend is ever opened,** it needs its own decision of the operator and its own sealed plan; nothing here permits a run. The least such a plan must hold: one rule, one run, no variants; GO only if the gain over holding gold, after the financing of every night, is above zero at the error level corrected for all earlier trials; the swap at which it breaks even; NO-GO or INCONCLUSIVE otherwise. It would be a slow allocation rule, no Intraday and no Scalping strategy.

## 3. The other refusals

| Idea | Why not |
|---|---|
| Long gold in Asian hours | +11.9, +14.7, -2.8 and -10.4 % a year in 2015 to 2018, about 1.3 bp a day against 3.2 visible; net Sharpe ratio -0.10 in 2013-2018 [5] |
| Short before the London fixings | The sign turned inside 2016-2018 [5] |
| Imbalance of the LBMA auction | Nothing is left after the auction ends [6] |
| Night session in Shanghai leads | Only a share of information, no size of a return |
| Rebalancing of leveraged gold funds | Sharpe ratio 0.35 after the fees of borrowing, a position in the funds themselves |
| Silver, dollar, US500, yen or VIX one minute ahead | Worse than no forecast outside the sample |
| January rebalancing of commodity indices | One event a year, no study of events |
| Days on which Shanghai is closed | A broker's remark only |
| Chinese New Year | 170 to 185 bp per event in 2003-2013, nothing in 1991-2002; the window was chosen by fit and there is one event a year |
| September and November | +11.3 bp a day until 2010, -12.5 bp after |
| Premium for variance | Insignificant alone in 2009-2024; the index may not be stored |
| Real yield, dollar, policy uncertainty | No better than a random walk in the tests read |
| Bond yield and credit spread | One study finds 38 % and 11 % of the next **twelve months** explained, 1988-2017 [7]. It contradicts the row above, but rests on about 19 independent years and twelve predictors tried |
| Geopolitical risk | Tells about volatility, not about direction |
| Large forecasting models (Chronos, TimesFM, Moirai and others) | None of 160 tests beat "no change" by the margin set, for five models on two US index futures [8]. It says nothing direct about gold; no test on gold with costs was found |
| Gradient boosting and neural net on gold H1 | -0.029 R and +0.047 R (interval -0.014 to +0.110), all of the gain before 2018; a simple trend rule earned the same |
| "Forecast-to-Fill", Sharpe ratio 2.88 | Its own table gives 0.94 at normal costs and -0.03 at one and a half times; its regression figures do not fit together [9] |
| Regime decides gold or cash | Holding 0.43, regime model 0.12, with machine learning 0.31: less risk, less return [10] |
| Exposure scaled by volatility | Changes the shape, no gain for commodities |
| Stops, trailing and time exits | Can help only an entry that has an advantage |
| A metals fund with a public record | Discretionary, no rule to test |

**Not found,** in a search with limits (the search on GitHub was cut short by its rate limit, Myfxbook was not searched, several papers refused access): a study of bid and ask in spot gold with the size of a return; an intraday gold history of 20 years that is free and lawful; a regime or an exit that raised the expectancy of gold after costs; a fund or robot in gold alone with a complete live record of three years and a stated rule.

**Combining weak ideas does not help either.** Slow trend (0.3) and the part of the positions that can be traded (0.26) give 0.40 if they are independent, and 0.40 needs about 50 years to be seen. To reach 1.9 it would take about 40 independent ideas of 0.3. Trend over 50 markets did earn 0.54 to 0.60 in 1995 to June 2026, but its version on six months about nothing from 2015 on [11]; our six instruments are worth about three independent ones.

## 4. Data and licences

| Source | Finding |
|---|---|
| **Bank of England, gold in USD, daily, late 1979 to May 2017** [12] | The best long series found. The database is under the Open Government Licence; whether that covers this price, which comes from the London market, is **not clear: ask in writing first**. No figure was downloaded |
| World Bank, monthly from 1960 | Free (CC BY 4.0), but **not usable for a trend test**: monthly averages create a trend from nothing. On random walks of 16 % volatility a 24-month rule "earned" 0.7 % a year, a one-month rule 4.4 %; on month-end prices nothing (simulated twice, apart) |
| CFTC positions | Public domain, weekly; Tuesday's figures appear on Friday |
| **FRED and ALFRED** [13] | The terms forbid to store, cache or archive the content without written consent. Our register of sources called them free. Both sources were always switched off, a search by name found no stored series, and the text is corrected. **Open:** the event list of 2010 to 2017 (`econ_events_2010_2017.json`) names ALFRED as the source of many release **dates**; it holds no figure of a series. Whether dates fall under the ban is not settled; that study is finished, and a new list should take its dates from the offices that publish them |
| Cboe (VIX, GVZ) | No storage; refused as before |
| World Gold Council | Personal use only, no scraping; exchange data of Shanghai need permission |

## 5. Can our own tools carry such an idea?

**Yes, without a new engine:** one script of its own on the pattern of T2, with a sealed plan, a mark at the start and one line in the count of trials. What has to come first:

1. **A decision about the years.** Gold before 2018 is unclassified and refused. A long series needs its own small register, and it must leave out 2022, 2023 and everything from 2025-09-25 on.
2. **The price of a night.** The statistics of T1 and T2 never charge swap. No dated swap rate exists, and our gateway does not hand it out.
3. Nothing else before an idea is chosen. No module was built.

**Corrected on 2027-01-01** in the reader of outside series (`features/external.py`), both with tests. Only tests ever called it, so no recorded result is touched:

* an old figure published late replaced a newer one;
* without a list of holidays a figure from the day before a holiday counted as known one day too early; the list is now required. A date given twice, and two figures of one day with one publication time, are refused.

**Known, not changed:** the register of closed ideas informs and blocks nothing, by design, and `ended_for` answers an unknown word with an empty list instead of an error; today's callers use closed lists. The finished opening-range study counts later studies into its own number if it were resumed. A draft plan accepts a dataset whose name and class contradict each other; drafts never run.

## 6. What follows

1. **Nothing is installed, activated or built.** Production, P7, Intraday, the scorecard, risk and Fusion are unchanged.
2. **The best information per cost:** dated swap rates (a letter to the broker), then written permission for a long daily series (a letter to the Bank of England). Both are free. They open slow ideas only. The letter to the sellers of calendars, recommended in the [reorientation](SF_RESEARCH_REORIENTATION.md#4-what-follows), stays useful for economic surprise and comes third: its published effect is smaller than what 374 releases can show.
3. **The scorecard of the agents goes on.** It stays the only source of new information for Intraday that already arrives every day.
4. **No further general search.** A fourth cycle needs a new fact first: a positive answer to one of the letters, a published effect above our cost, or a verdict of the scorecard.

## 7. Sources

Read in the paper itself, mostly in parts, unless noted; "page reader" means a tool's reading of the page. Figures without a number come from the researchers' notes and were not checked a second time.

1. [Market timing of gold, summary page](https://www.cxoadvisory.com/fundamental-valuation/gold-timing-strategies/); the paper refused access
2. [Baltussen, Da, Lammers, Martens: Hedging demand and market intraday momentum, 2021](https://www3.nd.edu/~zda/intramom.pdf), table B3; figures of gold read again for this document
3. [LBMA Alchemist 83](https://www.lbma.org.uk/alchemist/issue-83/links-between-the-chinese-and-international-gold-prices), page reader
4. [Conference draft on hedging and liquidity in commodity futures](https://conference.nber.org/conf_papers/f69870/f69870.pdf)
5. [Master's thesis, Copenhagen Business School, 2019](https://research-api.cbs.dk/ws/portalfiles/portal/59803241/651553_Thesis_Contract_13383.pdf), not peer reviewed
6. [Aspris and others on the LBMA auction](https://efmaefm.org/0EFMAMEETINGS/EFMA%20ANNUAL%20MEETINGS/2017-Athens/papers/EFMA2017_0580_fullpaper.pdf)
7. [Predictability of gold returns, Heliyon 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6587048/), page reader
8. [Foundation models on index futures](https://arxiv.org/pdf/2611.12141)
9. [Forecast-to-Fill](https://arxiv.org/html/2511.08571v1)
10. [Regime model for asset allocation](https://arxiv.org/html/2406.09578v1), page reader
11. [Trend over many markets](https://arxiv.org/pdf/2611.15646)
12. [Bank of England, details of the gold series](https://www.bankofengland.co.uk/statistics/details/further-details-about-gold-prices-against-us$-data) and its [legal page](https://www.bankofengland.co.uk/legal)
13. [FRED terms of use](https://fred.stlouisfed.org/legal/terms/), page reader
14. [Spreads on the broker's page](https://ic.com/global/en/trading-pricing/spreads)

Some public pages report results that reach into the protected period (from 2026-08-10). None of those figures was used to choose anything.

## 8. Corrections of 2027-01-02

From the [audit of the research method](SF_RESEARCH_METHODOLOGY_AUDIT.md#9-myfxbook-and-the-sources-left-open); no verdict above changes.

* **Slow trend:** the abstract of the published version of source 1 calls its results not robust to data snooping. The support is weaker than section 2 says.
* **Positions of speculators:** more than half of the effect comes after the publication, about 15 bp a side in six days, not 8 (version of December 2016). The refusal rests on the missing figure for gold and on the small number of weeks.
* **Public records:** accounts that trade gold only and were monitored for more than three years exist (their totals reach into the protected period). None of them states a rule that could be tested.
* **The threshold of about 2** is the ratio that passes half of the time, and a lower bound.
