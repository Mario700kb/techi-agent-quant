# Multi-asset research (LAB)

Six instruments: XAUUSD, EURUSD, USDJPY, US500, DE40, XTIUSD. Operator decision [OD-54](DECISIONS.md#od-54), 2026-12-27. Development only: nothing here is
installed, nothing live imports it, gold's trading, risk, Fusion and Scalping are unchanged, and **no historical run has taken place**.

It is not a second engine. `research_engine/engine.py` got one optional argument, `market`. Without it every gold result is the same byte for byte; with it the
engine asks the instrument for the three things it holds as constants for gold: what the profit currency is worth now, what a night costs, when the market is closed.

## The parts

| Part | File | What it does |
|---|---|---|
| Instrument register | `maq_api/research/instruments.py` | One reviewed constant: contract, tick, lots, currencies, spread, commission, slippage, swap of one day, sessions, home exchange and its holidays, shared risk factors. No default: an unknown symbol is refused |
| Periods | `maq_api/research/instrument_spans.py` | Per instrument: development 2000 to 2021 and 2024-01 to 2025-09-25; 2022 and 2023 kept for validation; from 2026-08-10 protected. Gold keeps its own register, unchanged |
| Market | `research_engine/market.py` | Dated currency conversion, dated financing, own calendar, H1 / H4 / D1 from finer bars on the server day |
| Plan and trials | `maq_api/research/multi_asset.py` | A plan names its units, windows, cost scenarios, trend states and the exact files (sha256). It is approved by its own sha256, starts once, and adds every unit to the programme's total; each run keeps one result |
| Run | `research_engine/market_run.py` | One planned strategy on one instrument with the factory's engine; result in units of risk |
| Shared risk | `maq_api/research/portfolio.py` | Caps on total risk, per factor and per group of instruments that move together. LAB values; no live limit is read |
| Across markets | `maq_api/research/cross_market.py` | Works in several, works in one, depends on the regime, only the trend, not shown |
| History export | `tools/research/history_export.py` | The plan is printed offline; the export itself is closed |

The gold factory (`runner.py`), the campaigns and their datasets refuse another instrument by its symbol. Generation by a model stays XAUUSD only.

## Rules that keep a result honest

* **Money.** The register holds the contract in the profit currency. A trade is sized with the rate known at its entry and booked with the rate known at its exit: the
  last closed bar of EURUSD or USDJPY, never a later one, at most 96 hours old. The conversion file obeys the same periods as every other file.
* **Financing.** The swap in the register is the rate of 2026-12-27 and is used for no other day. A night needs a dated row, `recorded` or `modelled` with its source.
  Without one the run stops: a night is never free and never priced with today's rate. `recorded` stays closed until the daily recording begins
  (`SWAP_RECORDED_SINCE`), a modelled rate holds at most 92 days, and the register's own figure is refused on any other day. Strategies that earn the financing itself (`carry`) are refused by the plan.
* **Costs.** A run needs a spread measured from ticks of the same account type, for every server hour the instrument trades, and at least one dearer scenario. The published averages in the register serve estimates only.
* **Calendar.** Every instrument has its own sessions. The broker's holidays are not documented for the five new instruments, so a missing stretch stays a gap: no
  entry, and a position open across it stops the run.
* **Rules that can move.** `on_instrument` moves a strategy to another market only if its rules use the market's own units (multiples of ATR, ratios, times). A
  rule with a price or a distance in dollars is refused, and gold's costs and decisions stay behind.
* **Six markets are not six proofs.** EURUSD, USDJPY and XAUUSD share the dollar, US500 and DE40 share equities: each group counts as one market. The others count apart
  only when daily returns of the allowed periods show a correlation below 0.7; not knowing means one group. The correction for many tests covers every unit of the plan and of every plan
  started before it. A study with a missing, extra or changed result is refused.
* **The market's own move.** Each result is also given without the instrument's rise or fall over the window, and against 200 sets of random
  doubles: another day, the same weekday, hour, side and holding time, the trade's own costs, the stop as far away in units of the market's range at that moment.

## Learning

`cross_market.lessons` says in words what a study found. It is a record of its own: Learning v2, its policy and its lessons are unchanged, and no generator reads it
(`GENERATOR_RELEASED = False`). Opening it needs a new generator version and the operator's approval.

## History export

15 files for five instruments (gold's registered exports are used, not copied): H1 2016 to 2021 and 2024-01 to 2025-09-25, M15 2024-01 to 2025-09-25. XTIUSD starts on
2016-07-01. H4 and D1 are made from H1. About 40 MB on the operator's computer at most.

* The reader writes no file on the server and deletes nothing. It sends the bars straight over SSH; the tool checks them, writes a SHA-256 manifest and makes the files read-only.
* MT5 itself keeps what it downloads: USDJPY and DE40 need about 400 MB on the terminal's partition the first time. Each file starts and ends with a check: below 3.5 GB free the reader stops.
* A file is kept only if it reaches both ends of its range and holds at least half of a full week's bars: MT5 can answer before its history has loaded.
* M15 does not reach further back: the terminal keeps 100 000 bars per timeframe. A higher limit needs a restart of the terminal, and is not proposed.

## What a first run still needs

| Open | Who |
|---|---|
| The right to use the broker's history for this research (`HISTORY_RELEASE`, a reviewed change) | operator |
| The export, by its plan sha256 | operator |
| Measured spreads per hour for the five instruments (ticks of the Standard account) | development, after approval |
| The broker's sessions checked for 2016 to 2025 (`Sessions.history`) | from the exported bars |
| Financing rows, only for strategies that hold overnight | recorded from now on, or modelled from policy rates |
| The study plan, approved by its sha256 | operator |

## Known limits

* The margin uses a conservative leverage; the broker's own conversion mark-up is not modelled. The portfolio replay does not mark open losses.
* H1 bars before 2024 cannot show which came first inside the hour, the stop or the target: the engine takes the stop.
* The significance is a normal approximation on daily clusters; it is read only with at least 30 trades on 20 days.
* The engine's file changed, so a study plan that binds the engine's identity (scalping edge, protocol 6 replay, dollar and silver) would get another hash if it were
  computed again. Those studies are finished and their recorded results stand.

## Found on the way, not changed

The gold engine charges the swap for the nights that end Friday, Saturday **and** Sunday, plus the triple Wednesday: 9 nights a week instead of 7. Only a gold position held over a
weekend is affected (swing, H1): a long pays too much, a short earns too much. No recorded result was changed. The correction is a new swap rule in the factory and
needs the operator's decision. The new instruments do not have the fault.
