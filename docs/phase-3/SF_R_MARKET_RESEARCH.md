# SF-R: Dedicated market-only Strategy Research (v03.4.4)

Operator decisions D-R1..D-R6 (2026-11-25); ADR-0019. Research only: nothing here backtests, opens PAPER
or reaches a broker.

## 1. Decisions

| Id | Decision |
|---|---|
| D-R1 | Research window: **in-sample only** (protocol split, bars `[0, is_end)`) |
| D-R2 | Earlier trials: **in-sample diagnostics** and fixed structural lessons only |
| D-R3 | Campaign-2 continues program `SF-XAU-M5-MOM-001` (historical DSR N = 75) |
| D-R4 | No paid AI research analyst: the generator reads the snapshot directly |
| D-R5 | The frozen modeled cost profile is accepted as a cost input, with its hold-out-period provenance documented |
| D-R6 | Campaign-2 limits: `claude-opus-5-5`, ≤ 10 accepted unique candidates, ≤ 2 calls, ≤ 2 USD, no retry (the existing `Budget` defaults) |

## 2. Data boundaries

- Inputs: the registered MT5 export (stdin; its sha256 must be a registered dataset of the server), the
  server's recorded time-zone rule (`evidence_timezone`), the frozen `evidence_spread_profile` (C-16), the
  `evidence_broker_costs` commission (C-18), the program's `backtest` rows and their recorded
  `analysis_reconstruction` rows. Never a live analysis, account, PAPER position, balance, P&L, quote or
  broker state (the module imports none of them; tested).
- Window: `bars = load_bars(export, rule)`, `split = protocol.split(len(bars))`; every statistic reads
  `bars[:is_end]` only. For the registered IC Markets export (`1b8fb2df…`, 205 523 bars): in-sample
  2024-01-01 23:00 → 2025-09-25 09:40 UTC (123 313 bars); out-of-sample from 2025-09-25 09:45; hold-out
  from 2026-08-11 01:30 (boundary timestamps only are recorded).
- Leakage guards:
  - indicators (EMA20/EMA50/RSI14/ATR14, the parity-verified implementations) are computed on the
    in-sample bars; they are point in time, so no later bar is read; statistics start after a 200-bar
    warm-up;
  - forward windows: a start `t` is used only if bar `t + k` is inside the window and exactly `k` bar
    lengths later (no closure, no missing bar);
  - daily statistics drop the first UTC day and a last UTC day continued past the boundary (partial);
  - rolling statistics (volatility regime) use earlier complete days only;
  - trials: only `runs[*].in_sample` blocks are read; a recorded reconstruction is used only when its
    in-sample net and trade count equal the official trial's;
  - the legacy seven dataset statistics are recomputed on the in-sample bars (`dataset_statistics`) and
    replace the pre-hold-out ones in the campaign's `research_context` (`window: is_only`);
  - the generator context of a snapshot campaign holds no `tr:*` item, no AI research and no
    out-of-sample fact (system prompt included); the campaign snapshot refuses a market campaign whose
    generation contexts carried a `tr:*` reference.

## 3. Snapshot `techi-market-research/1`

```
{format, builder, window: "is_only",
 source: {dataset_sha256, instrument, timeframe, server, rule, template_version_id, bars_total, is_end_index,
          oos_end_index, is_first_bar_utc, is_last_bar_utc, oos_from_utc, last_bar_before_holdout_utc,
          holdout_from_utc, holdout_to_utc, is_bars, warmup_bars, complete_days, excluded_days,
          cost_profile {row, row_hash, profile_sha256, label: modeled, provenance},
          broker_costs {row, row_hash, commission_per_lot_round_trip}, gate_scenarios, slippage_scenarios,
          trial_rows [{row, row_hash}]},
 sections: {dataset_statistics, market_regimes, sessions, volatility, cost_efficiency, horizons, trial_lessons},
 limitations: [...]}
```

Identity: `sha256(json.dumps(canonical(snapshot), sort_keys=True, separators=(",", ":")))`. No runtime
timestamp is part of the content; the same inputs give the same hash (tested; the real snapshot was built
twice independently).

### Sections

| Section | Definition |
|---|---|
| `dataset_statistics` | the seven legacy statistics, same definitions, in-sample bars |
| `market_regimes` | trend state (EMA20 vs EMA50) shares and median run lengths; EMA50 slope over 12 bars in ATR14 units (5 buckets); daily volatility regime = day mean ATR14 / median of the previous 20 complete days (< 0.8 low, > 1.25 high), shares, transitions, runs; trend × volatility shares |
| `sessions` | exclusive buckets by bar open time: `asia` (Tokyo 09–18 local, UTC+9), `asia_london`, `london` (08–17 Europe/London), `london_new_york`, `new_york` (08–17 America/New_York), `off_hours`; DST: London UTC+1 from the last Sunday of March 01:00 UTC to the last Sunday of October 01:00 UTC; New York UTC−4 from the second Sunday of March 07:00 UTC to the first Sunday of November 06:00 UTC (implemented, not `tzdata`); per bucket: bar share, median range, median and stdev of M5 moves, share of total movement, up-bar share, median ATR14, open gaps > 0.25 ATR14; median daily range by weekday |
| `volatility` | ATR14 and daily-range quantiles; M5 log-return stdev by month and by bucket (closures break the sequence); autocorrelation of absolute returns (lags 1, 12, 288); one-hour block ranges in ATR units; expansion after compression (next block > p80 after a block < p20) against the unconditional share |
| `cost_efficiency` | round trip = spread (once: BUY at ask, SELL at bid) + adverse slippage on the entry and on every non-target exit (2× for stop/time, 1× for a target) + commission per ounce; spread = the frozen profile's hour p50 (`profile_base`) / p95 (`profile_stress`) or flat, at least the window p95 near the break (`engine.SpreadModel`); entry at the next bar's open (never across a closure); medians in USD per ounce, in ATR14 units and in bps, by UTC hour (with the share of hours missing in the profile) and by session; swap excluded (intraday). Units: price units = USD per ounce; USD per 1.00 lot = × 100 |
| `horizons` | 5, 15, 30, 60, 120, 240, 360 minutes: `close[t+k] − close[t]`; samples and `independent_blocks` (starts at least k apart: the samples overlap); absolute and signed quantiles, up share, mean signed move and absolute quantiles in ATR units, shares above 1× and 2× the round trip; by trend, session and volatility regime (≥ 30 samples). Descriptive, not a strategy |
| `trial_lessons` | per comparable trial (same dataset and split): ref `tl:<row>`, row, row hash, artifact sha, run digest, strategy id, family, compact rules; in-sample `profile_base` / first non-zero slippage: days, trades, trades per day, net, expectancy, win rate, profit factor, max drawdown, exit-reason shares, net range over the gate runs; costs (official trial or bound reconstruction), gross before costs = net + spread + slippage + commission − swap, costs to gross, gross expectancy; buy/sell and skipped entries from a bound reconstruction; anything else reported as unavailable |

## 4. Recording and campaigns

- Host command (dry run unless `--execute`):
  `docker exec -i techi-api-1 maq-api factory market-research --version <template id> --server <server> [--out f] [--execute] < export.csv`.
  It prints the sha, the source and the ready `research_context`. With `--execute` it appends one
  `evidence_market_research` row (verdict `RECORDED`) after `verify_chain` passes; a duplicate sha is
  refused. `prior_backtest_sharpes` and `program_accounting` count `backtest` rows only: N is unchanged.
- Pre-registration: `research_snapshot: {"sha256": …}` plus `research_context` = the command's output.
  `campaign-create` checks the row (sha recomputed), dataset, rule, server, template, window and the
  exact statistics, requires `ai_research: excluded`, and stores the row id and row hash. A campaign without
  a snapshot stores exactly the v03.4.3 body.
- Generation: `research.build_market` → `techi-generation-context/2`; `generator.SYSTEM_MARKET`,
  `GENERATOR_VERSION_MARKET = techi-generator/3`. Section priority: cost_efficiency, trial_lessons,
  market_regimes, sessions, volatility, horizons; each whole or omitted (listed in `omitted_sections`).

## 5. Dashboard

Strategy Factory page, read-only cards "Market research snapshot (in-sample only)": identity (sha verified
on read), dataset, window, bars, cost profile (MODELED), regimes, volatility, sessions, cost efficiency,
horizons, trial diagnostics, limitations. The seven-tab redesign is the next UI phase.

## 6. Residual risks

Stated in every snapshot (`limitations`): in-sample period only; modeled cost profile from hold-out-period
quotes; descriptive statistics with overlapping samples and multiple-comparison bias; no tick volume in the
parsed dataset; out-of-sample facts withheld; the model's pre-training knowledge. Forward PAPER validation
stays mandatory.
