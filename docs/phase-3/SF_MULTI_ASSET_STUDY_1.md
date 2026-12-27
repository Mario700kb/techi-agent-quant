# Multi-asset study 1: the first hour of the home session (LAB)

**Status: run once on 2026-12-27 as approved. Result: NO-GO** ([below](#result-2026-12-27)). Plan sha256 
`444138f8c3162c1b6fa83b86769426d50ddafedbfba390646601b29857a45f99` ([PLAN.json](../evidence/multi-asset-study-1/PLAN.json), hashes only). Decision [OD-55](DECISIONS.md#od-55); platform
[SF_MULTI_ASSET.md](SF_MULTI_ASSET.md); code `research_engine/multi_asset_study.py`. A changed rule, window, file, cost or line of the engine, the calendars or the judging code is another plan.

## Result (2026-12-27)

58 of 58 planned executions, one start, no fault. **NO-GO: `not_shown` together on M15 and on H1, and on each of the six markets.** The rule is closed for these markets and timeframes; no variant follows.

| All six markets, R per trade | M15 | H1 |
|---|---:|---:|
| Trades / days | 2 389 / 448 | 7 629 / 1 983 |
| Gross (before spread and slippage) | +0.049 | +0.025 |
| Net, base costs | +0.013 | -0.017 |
| Net, doubled costs | -0.022 | -0.057 |
| Without the market's own move (corrected p) | +0.010 (0.59) | -0.018 (0.98) |
| Above the average random double (corrected p) | +0.050 (0.006) | +0.025 (0.003) |
| Positive in every period / without each group | yes / yes | no / no |
| Net profit factor / Sharpe (yearly) | 1.04 / 0.52 | 0.94 / -0.69 |

* Leaving the first hour's range says a little more than chance, and less than it costs. "Above random" means a smaller loss than random entries, not a profit.
* M15 looks better only because it covers 2024 and 2025: H1 on the same days gives +0.011. 2016 to 2021 are negative.
* The best unit, DE40 on M15 (+0.104 R net, profit factor 1.31), is the best of twelve: corrected p 0.34, not above random in 2025, negative on H1 from 2016 to 2021. It is not a finding.
* The six markets are three groups by their daily moves (DE40 and US500; EURUSD, USDJPY and gold; oil).
* M15 alone would not exclude an edge of up to about 0.05 R (95 % interval -0.025 to +0.052). The plan called everything but GO a NO-GO before the run.
* 2022 and 2023 were not read. No confirmation was prepared. The programme stands at 4 799 units and 5 835 executions. The full result stays on the operator's computer (sha256 `4dca824c`).

## The question

Does the direction in which a market leaves the range of its first hour hold until its home exchange closes, on several markets at once and after costs?

**Why it could.** Traders who must hedge options or rebalance funds before the close trade in the direction the day already has. Baltussen, Da, Lammers and Martens (*Hedging demand and market
intraday momentum*, Journal of Financial Economics 2021) find it in more than 60 futures from 1974 to 2020; Holmberg, Lönnbark and Lundström (*Assessing the profitability of intraday opening
range breakout strategies*, Finance Research Letters 2013) find it in crude oil. Both are gross or nearly so: the published size is small beside a retail spread. That is the main risk of this study.

## One rule for six markets

| | |
|---|---|
| Range | High and low of the first hour of the home session |
| Entry | The first close outside the range, buy above, sell below; at most one trade a day; none in the last hour |
| Stop | The other side of the range, plus 0.1 ATR |
| Exit | At the home close. No target, no trailing, nothing overnight |
| Size | 0.25 % of the balance at the stop; results are in R, the amount risked. The balance is 1 000 000 USD, so that no day is skipped because its stop is too wide for the smallest lot |

A market differs only by its published hours (the futures' day session in the first paper), never by a parameter:

| Market | M15: range, exit | H1: range, exit | Clock |
|---|---|---|---|
| XAUUSD | 08:30 to 09:30, 13:30 | 09:00 to 10:00, 13:00 | New York |
| EURUSD, USDJPY | 08:30 to 09:30, 15:00 | 09:00 to 10:00, 15:00 | New York |
| US500 | 09:30 to 10:30, 16:00 | 10:00 to 11:00, 16:00 | New York |
| DE40 | 09:00 to 10:00, 17:30 | 09:00 to 10:00, 17:00 | Berlin |
| XTIUSD | 09:00 to 10:00, 14:30 | 09:00 to 10:00, 14:00 | New York |

H1 bars begin on the full hour, so there the range is the first full hour.

## Data

| Bars | Windows |
|---|---|
| M15 | 2024-01-02 to 2024-12-31; 2025-01-01 to 2025-09-24 |
| H1 | 2016-01-04 to 2018-12-31; 2019-01-01 to 2021-12-30; 2024-01-02 to 2025-09-24. XTIUSD starts on 2016-07-01. Gold: 2019-01-10 to 2020-11-30 and 2024-01-02 to 2025-09-24, its registered files |

2022 and 2023 stay unread for a later confirmation; nothing after 2025-09-24 is read. Only days on which the home market is open all day and no bar of the timeframe is missing are used (94 to
100 % of the days of a window, counted from the times alone); each day left out is named in the result.

## Costs

Base: the median spread of the server hour, measured in June 2026 and **modelled** for every year of this study, slippage on every entry and every market exit (an assumption), no commission.
Doubled: twice the spread and twice the slippage. No night is held, so no financing is needed; a night would stop the run.

## How it is judged

**Together** (the main question, once for M15 and once for H1): the trades of all six markets as one sample, a day counted once.

1. At least 30 trades on 20 days.
2. The mean result without the market's own move is above zero, p <= 0.025 after Holm.
3. The mean result is above the average random double (another day, the same weekday, the same hour of the market's own clock, side, holding time and costs), p <= 0.025 after Holm.
4. Positive in every period.
5. Positive without each group of markets that move together: no single market carries it.
6. Positive at base and at doubled costs.

**One by one** (the second question): 12 units, p <= 0.025 after Holm over all of them, positive in every window and at doubled costs, better than 95 of 100 random sets in every window.

| Answer | Meaning |
|---|---|
| **GO** | Shown together, or on at least two markets that do not move together. The only next step is one unchanged confirmation on 2022 and 2023, with its own approval. It is no permission for PAPER |
| **NO-GO** | Everything else, one market alone included. The rule is closed for these markets and timeframes; no variant follows |

The shared risk of the six is replayed on the H1 trades (caps of 1 % in total, 0.5 % per factor and per group): a report, not a criterion.

## Trials

12 units (one rule on 6 markets and 2 timeframes), 29 windows, 2 cost scenarios = **58 executions**. The programme's total goes from 4 787 to 4 799 units and from 5 777 to 5 835 executions,
whatever the result.

## What it can and cannot show

* **The smallest effect it can find.** With about 430 days and 5 trades a day (M15) it finds about 0.08 R per trade in four cases of five; with about 1 900 days (H1) about 0.04 R. This is a
  calculation with an assumed spread of results of 0.9 R and a correlation of 0.15 between markets, not a measurement. A smaller effect gives NO-GO although it exists.
* One trade costs about 2 to 6 % of the average move from the end of the first hour to the close (2024 and 2025, five markets, measured without looking at the direction). A gross effect
  smaller than that is worth nothing here.
* Breakout rules on gold were tried many times in this programme and failed. Gold is one market of six here and cannot carry a GO.
* M15 and H1 of 2024 and 2025 are the same days read twice, not two proofs.
* H1 bars do not show whether the stop came before the close of the hour: the engine takes the stop.
* The data are development data. A GO is an observation to confirm, never a validated strategy.

## Left out before any trial

| Idea | Why |
|---|---|
| Momentum of the last half hour | The published effect, 0.3 to 2.7 basis points a day, is below or near our cost in four of six markets |
| Euro weak in European hours, strong in American hours (Breedon and Ranaldo 2011) | The effect of one pair, not a shared one; our random control compares the same hour on other days and cannot judge an hour effect. It needs its own control and its own plan |
| Daily trend, carry | They hold nights; no history of swap rates exists |

## How it was run

```bash
python -m research_engine.multi_asset_study run --data <export> --data <gold> --costs <costs> --marks <the one folder of started plans> --out <result> --approve-sha256 <plan sha256>
```

The plan names the units of every multi-asset plan started before it (none): another folder of marks is another plan.
Everything stays on the operator's computer. Another sha256 or a second plan start is refused; an interrupted run continues with the same results.
