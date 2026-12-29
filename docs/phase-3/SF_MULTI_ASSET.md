# Multi-asset research (LAB)

Six instruments: XAUUSD, EURUSD, USDJPY, US500, DE40, XTIUSD. Operator decision [OD-54](DECISIONS.md#od-54), 2026-12-27. Development only: nothing here is
installed, nothing live imports it, gold's trading, risk, Fusion and Scalping are unchanged. The history is exported; the first study ran
once on 2026-12-27: **NO-GO** ([OD-55](DECISIONS.md#od-55), [study 1](SF_MULTI_ASSET_STUDY_1.md)).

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
| History export | `tools/research/history_export.py` | The 15 files of plan `8daa50ff` were read on 2026-12-27; closed again since |
| First study | `research_engine/multi_asset_study.py` | The rules, windows, costs and the single run of [study 1](SF_MULTI_ASSET_STUDY_1.md) |

The gold factory (`runner.py`), the campaigns and their datasets refuse another instrument by its symbol. Generation by a model stays XAUUSD only.

## Rules that keep a result honest

* **Money.** The register holds the contract in the profit currency. A trade is sized with the rate known at its entry and booked with the rate known at its exit: the
  last closed bar of EURUSD or USDJPY, never a later one, at most 96 hours old. The conversion file obeys the same periods as every other file.
* **Financing.** The swap in the register is the rate of 2026-12-27 and is used for no other day. A night needs a dated row, `recorded` or `modelled` with its source.
  Without one the run stops: a night is never free and never priced with today's rate. `recorded` stays closed until the daily recording begins
  (`SWAP_RECORDED_SINCE`), a modelled rate holds at most 92 days, and the register's own figure is refused on any other day. Strategies that earn the financing itself (`carry`) are refused by the plan.
* **Costs.** A run needs a spread measured from ticks, for every server hour the instrument trades, with the days it was measured on, and at least one dearer scenario. A published
  average starts nothing. On days other than the measured ones the same figures are a model, and every result says so (`spread_basis`).
* **Days.** A plan names its day rule. `home_market_full_days` leaves out, by the calendar and by the times of the bars alone, every day on which the home market is closed or short or
  a bar of the strategy's own timeframe is missing; the days are named in the result, and the random doubles avoid them too. A position held into such a day stops the run.
* **Calendar.** Every instrument has its own sessions. The broker's holidays are not documented for the five new instruments, so a missing stretch stays a gap: no
  entry, and a position open across it stops the run.
* **Rules that can move.** `on_instrument` moves a strategy to another market only if its rules use the market's own units (multiples of ATR, ratios, times). A
  rule with a price or a distance in dollars is refused, and gold's costs and decisions stay behind.
* **Six markets are not six proofs.** EURUSD, USDJPY and XAUUSD share the dollar, US500 and DE40 share equities: each group counts as one market. The others count apart
  only when daily returns of the allowed periods show a correlation below 0.7; not knowing means one group. The correction for many tests covers every unit of the plan and of every plan
  started before it. A study with a missing, extra or changed result is refused.
* **One mechanism, all markets together.** The trades of all markets of a mechanism are also read as one sample in which a DAY counts once, however many markets traded on it. It is shown
  only if it stays positive in every period, at every cost and without each group of markets that move together. Together and one by one share the error of 5 %.
* **The market's own move.** Each result is also given without the instrument's rise or fall over the window, and against 200 sets of random
  doubles: another day, the same weekday, hour, side and holding time, the trade's own costs, the stop as far away in units of the market's range at that moment.

## Learning

`cross_market.lessons` says in words what a study found. It is a record of its own: Learning v2, its policy and its lessons are unchanged, and no generator reads it
(`GENERATOR_RELEASED = False`). Opening it needs a new generator version and the operator's approval.

## History export

15 files for five instruments (gold's registered exports are used, not copied): H1 2016 to 2021 and 2024-01 to 2025-09-25, M15 2024-01 to 2025-09-25. XTIUSD starts on
2016-07-01. H4 and D1 are made from H1. About 40 MB on the operator's computer at most.

* The operator allowed internal research on 2026-12-27 "if the broker's terms allow it". The client terms of the same day (sha256 `981d72c7`) allow it: market data and automated software
  (10.2(c), 10.10), personal use only (10.19), nothing to a third party (10.20), the quotes stay the broker's (28.7). No clause names keeping or analysing a price history.
* **Done 2026-12-27.** 15 files, every SHA-256 equal to the manifest, read-only, on the operator's computer, outside Git, cloud and hosted models. No duplicate, no bar out of order, no broken
  bar, no weekend bar. The missing weekdays are holidays; H1 2016 to 2021 has 3 to 13 small holes per instrument, the later files almost none. The server clock follows the American change of
  time in every year: the US and German openings show it in the weeks when only one of them has changed.
* **Sessions of the past: checked.** The bars of every year fill today's sessions; earlier years were open longer, never shorter.
* The terminal keeps what it downloads. Free on its partition: 4 587 MB before, 4 396 MB after the export, 3 752 MB after the spread measurement; the floor is 3 500 MB. Never ask it for ticks
  of a whole year: it fetches every month back to the date asked for.
* The decision opened plan `8daa50ff` only. The register changed since (measured spreads, checked sessions), so its plan has another sha256 and the export is closed again.

## Costs: what is measured and what is not

| Item | Basis |
|---|---|
| Spread | **Measured** in June 2026 (21 to 22 days, terminal 361, time weighted, per server hour). The broker's tick history begins in April 2026: **no spread of 2016 to 2025 exists**, for those years it is modelled |
| Standard account | The tick history holds the raw price of currencies and gold. Added: 0.8 pip (EURUSD, USDJPY; stated by the broker and seen at one instant), 10 points (gold; seen at one instant only) |
| Commission | Documented: none on a Standard account |
| Slippage | Assumption; no fill was ever measured |
| Financing | Today's rates only. No history exists: nothing that holds a night can be run |

The broker's own minimum spread per bar was larger before 2022 on DE40 and US500 (up to twice): the doubled scenario is needed, not caution.

## What the next run needs

A new mechanism, its own plan and its own approval. The marks of [study 1](SF_MULTI_ASSET_STUDY_1.md) stay: its 12 units count in every later correction, and so do the units of every other LAB study since (23 on 2026-12-29). A study without its line in `LAB_LOOKS.jsonl` stops the next plan.

## Known limits

* The margin uses a conservative leverage; the broker's own conversion mark-up is not modelled. The portfolio replay does not mark open losses.
* H1 bars before 2024 cannot show which came first inside the hour, the stop or the target: the engine takes the stop.
* The significance is a normal approximation on daily clusters; it is read only with at least 30 trades on 20 days.
* The engine's file changed, so a study plan that binds the engine's identity (scalping edge, protocol 6 replay, dollar and silver) would get another hash if it were
  computed again. Those studies are finished and their recorded results stand.

## The swap correction (OD-55)

The gold engine charged the nights that end Friday, Saturday **and** Sunday, plus the triple Wednesday: 9 nights a week instead of 7. `techi-swap-nights/2` charges 7: one night for each
weekday, three for the instrument's own triple day (Wednesday for gold and currencies, Friday for US500, DE40 and XTIUSD on this broker), none for Saturday and Sunday. A bank holiday is
charged like any weekday: the broker publishes no other rule in its terms, and no position of the DEMO account was ever held overnight, so the rule could not be checked against a booking.

* A cost profile says which rule it uses. `techi-financing-model/1` keeps the old one, so every recorded result can be computed again as it was; new profiles are `/2`.
* A NEW campaign on a `/1` profile is refused. Recoveries, continuations and robustness runs of older campaigns keep theirs.
* **Touched:** 81 evidence records of 26 strategy versions, all H1 swing. Their net changes by -6 to +116 USD each; no sign changes. The gates were not computed again and no record was
  changed. 18 older factory trials (all failed or inconclusive) may be touched by at most about 70 USD; their single trades were not kept.
