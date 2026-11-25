# SF-MTF: Multi-timeframe research support (v03.4.5, phase P3; v03.4.7 additions in section 14)

Research only. Nothing here backtests a registered dataset, opens PAPER, reaches a broker, calls an AI provider
or registers a strategy or campaign. M5 behaviour is unchanged byte for byte (section 8).

Code: `packages/maq-api/src/maq_api/factory/timeframes.py` (new), `market_research.py` (timeframe-aware),
`campaign.py` (per-timeframe exit bounds). Tests: `packages/maq-api/tests/test_factory_timeframes.py`.

## 1. Scope

The Strategy Factory can now describe and test **M5, M15 and H1** bars:

- M5: the registered, broker-exported and parity-verified bars (unchanged).
- M15 and H1: **derived** from those M5 bars by `techi-aggregate/1`. They are **not broker-verified M15/H1
  data**: no MT5 M15/H1 export, no MT5 indicator parity (C-01..C-03) and no bid-basis evidence (C-07) exist
  for these timeframes. Every aggregation's provenance says so (`broker_verified: false`,
  `label: derived_from_m5_not_broker_verified`).

Other timeframes (M1, M30, H4, D1) remain valid `spec.timeframe` values but have no research support.

## 2. Method `techi-aggregate/1`

Input: the M5 bars of a registered export in UTC by the server's recorded D-SF-9 rule
(`timeframes.source_bars` = `backtest.load_bars` / `market_research.load_bars`, the spread column kept in points).
The source must be an M5 export, every bar on the 5-minute grid, strictly increasing in UTC.

| Field | Rule |
|---|---|
| bucket | the UTC open time of the M5 bar floored to the timeframe (H1 at :00, M15 at :00/:15/:30/:45) |
| open | the first M5 open |
| high | the max M5 high |
| low | the min M5 low |
| close | the last M5 close |
| `spread_points` | the **min** of the M5 bar minimum spreads: the bucket's minimum spread, the same meaning as the MT5 column |
| `spread_points_max_of_minimums` | the max of the M5 bar minimums (a conservative companion) |
| tick volume | **omitted**: the parsed export (`mt5_export.Export`) keeps no tick volume |

Neither spread column is an execution cost. Fills keep paying the frozen spread profile (`engine.SpreadModel`,
SF-2C), exactly as on M5. The `min` choice keeps the column's documented meaning (bar minimum) and makes the
engine's `spread_gate` behave on the bucket the way it does on an MT5 bar. A template that wants a
conservative gate can be given the companion column instead. That is a decision for a future template version.

Prices are bid, as the M5 bars are.

## 3. Alignment, server clock and DST

Buckets are aligned in **UTC**. Every recorded server rule (`fixed_utc`, `fixed_±HH`, `gmt2_gmt3_us_dst`,
`gmt2_gmt3_eu_dst`) is a **whole-hour** offset, so a bucket that starts at :00/:15/:30/:45 UTC also starts at
:00/:15/:30/:45 on the broker server clock, in winter (GMT+2) and in summer (GMT+3). The aggregator checks the
whole-hour offset for every emitted bucket, and a test checks the server-clock alignment across the 2024 US and
EU switches for all four rule kinds.

A DST switch (taken at 00:00 UTC on the change Sunday, while the market is closed; `timezone.py`) moves only the
server-clock **day** boundary by one hour. It never cuts an M15/H1 bucket. Server-midnight logic (swap) keeps using
`timezone.server_midnights` on the bar instants. It is tested with H1 bars in November (server midnight = 22:00
UTC) and July (21:00 UTC), including the triple Wednesday swap.

A future fractional-hour server offset (e.g. +05:30) would break H1 alignment. The aggregator refuses it.

## 4. Completeness and gaps

A bucket is emitted **only if every constituent M5 bar is present** (3 for M15, 12 for H1). A bucket with a
missing bar, from the daily break, a weekend or holiday closure, an early close or a data gap, is **dropped**. It is
never filled, interpolated or shortened. The provenance's `gap_report` records:

- `dropped_by_utc_hour`: the dropped buckets counted by UTC hour (shows the daily break and early closes);
- `first_dropped`: the first 20 dropped buckets (time, M5 bars present, needed);
- `boundary_dropped`: every bucket dropped at a boundary (section 5).

A local check on the registered IC Markets export (`1b8fb2df…`, rule `gmt2_gmt3_us_dst`, in-sample M5 bars only,
synthetic flat cost profile, nothing recorded) gave:

| | complete buckets | dropped (gap) | dropped (boundary) | first / last bucket (UTC) |
|---|---|---|---|---|
| M15 | 41 104 | 1 (23:00 UTC) | 0 | 2024-01-01 23:00 / 2025-09-25 09:30 |
| H1 | 10 267 | 15 (18:00 ×8, 19:00 ×6, 23:00 ×1) | 1 (2025-09-25 09:00) | 2024-01-01 23:00 / 2025-09-25 08:00 |

In the in-sample bars, the daily break runs from the last M5 bar at 23:55 server to the first at 01:00 server (344
times). It falls between H1 buckets, so it removes no bucket on ordinary days. The 18:00/19:00 UTC H1 drops are the
21:00-server buckets of early closes, where the last bar is 21:25 server (12 intraday cases, more before weekends).
That these were holiday sessions is an interpretation, not checked. The single 23:00 UTC drop of each timeframe
comes from one missing stretch, 01:10 → 01:25 server.

Consequence: statistics of derived bars read complete buckets only. A day's range on H1 is the range of its
complete hours, so an hour cut by an early close is left out.

## 5. Boundaries (in-sample end, hold-out)

- `aggregate(..., end=k)` reads only the M5 bars `[0, k)`. It looks at the **time** of bar `k`, never its prices,
  to tell a bucket that straddles `k` (dropped, `dropped_boundary`) from a bucket with a gap. Tested: prices at or
  after `k` never change the output.
- `boundaries_utc`: a bucket that holds a boundary instant **strictly inside** it is dropped. A bucket that opens
  exactly on the boundary is kept.
- Point in time: the buckets of every M5 prefix are a prefix of the full aggregation (tested over many prefixes).
  Appending later M5 bars never changes an earlier bucket.
- Research snapshots (`market_research.build_aggregated`) apply the **protocol split on the M5 bars first** (by M5
  bar index, `split(n)`: 60/30/10). Only the in-sample M5 bars `[0, is_end)` are aggregated, so the last
  in-sample H1 bucket ends at or before the out-of-sample start, and a bucket straddling `is_end` is dropped. The
  out-of-sample and hold-out windows are the M5 ones, unchanged. A derived split is never computed (it would
  move the boundaries).

## 6. Provenance (`Aggregation.provenance`)

`method` (`techi-aggregate/1`), `label`, `broker_verified: false`, `not_claimed`, `source` (dataset sha256,
timeframe M5, rule, M5 bars read, first/last M5 bar), `target`, `minutes`, `m5_bars_per_bucket`, `alignment`,
`rules`, `completeness`, `end_index`, `boundaries_utc`, `complete_buckets`, `dropped_gap`, `dropped_boundary`,
`first_bucket_utc`, `last_bucket_utc`, `gap_report`, `bars_sha256` (identity of the derived series: canonical
JSON of every field of every bucket). Same input, same provenance, byte for byte.

## 7. Timeframe-aware market research

`market_research.Frame` derives the bar-count parameters from the bar minutes:

| Parameter | M5 (unchanged) | M15 | H1 | Meaning |
|---|---|---|---|---|
| warm-up | 200 bars | 200 bars | 200 bars | counted in bars of the timeframe (indicators settle per bar) |
| EMA50 slope | 12 bars | 4 bars | 1 bar | one hour (`ema50_slope_atr_per_hour_share` keeps its name and meaning) |
| compression blocks | 12 bars | 4 bars | 1 bar | one hour (on H1 a block is one bar's range in ATR) |
| horizons | 5..360 min | 15..360 min | 60..360 min | only horizons ≥ the bar length and divisible by it, `k = minutes / bar length` |
| autocorrelation lags | 1, 12, 288 | 1, 4, 96 | 1, 24 | one bar, one hour, one day (keys `lag_<k>_bar(s)`; on H1 bar = hour) |
| statistic prefix | `m5_` | `m15_` | `h1_` | e.g. `h1_return_stdev_by_month`, `median_abs_h1_move_usd` |

`build_aggregated(export, rule, "M15"|"H1", ...)` (in-sample split on M5 first, then aggregation) and
`build_from_bars(bars, provenance, ...)` (the lower-level function: in-sample bars plus their aggregation
provenance) produce a `techi-market-research/1` snapshot whose `source` holds `timeframe` (`M15`/`H1`),
`source_timeframe` (`PERIOD_M5`), `aggregation` (the provenance above), the derived first/last bar and the M5
in-sample first/last bar. The M5 protocol fields (`is_end_index`, `oos_from_utc`, hold-out) are kept.
Three `DERIVED_LIMITATIONS` are appended. Trial lessons stay bound to the M5 split of the same dataset. Fewer than
201 complete in-sample buckets is refused.

`campaign._check_snapshot` now also requires the snapshot's timeframe (`snapshot_timeframe`: `PERIOD_M5` → `M5`)
to equal the template's. This is always true for the existing M5 snapshots of M5 templates. A derived snapshot can
never be used for a template of another timeframe (tested).

There is **no host command** that records a derived snapshot. `maq-api factory market-research` still builds the
export's own (M5) snapshot only.

## 8. M5 unchanged: evidence

- Synthetic pinned hash: `test_the_m5_snapshot_hash_is_unchanged` builds the M5 snapshot of a deterministic
  12 000-bar synthetic export (weekdays only, a daily one-hour break, an integer LCG walk, one lesson trial) and
  pins `0316aeb077656724aea1490328f2c6342db5268209f1537ad7d798f33a458a28`. That value was computed with the
  v03.4.4 builder at commit `4dee917` (the original `market_research.py`) and reproduced by the new builder.
- Real export, before/after: `market_research.build` on the real export (`1b8fb2df…`, 205 523 bars) with a
  synthetic cost profile and no trials gave the same snapshot sha256 before and after the change, under both DST
  rules (`gmt2_gmt3_us_dst` `1cfcdeb5…28bf`, `gmt2_gmt3_eu_dst` `984a7387…7049`). The production snapshot
  (`59da50df…`) needs the recorded profile and trial rows from the database and was **not** recomputed here. Its
  invariance follows from the identical builder output on identical inputs.
- `Frame(5)` is tested to equal the v03.4.4 constants (`SLOPE_BARS`, `BLOCK_BARS`, `HORIZONS_MINUTES`, lags
  1/12/288, prefix `m5`).
- `generator.py` (`SYSTEM`, `SYSTEM_MARKET`), `candidates.py`, `campaign_results.py`, `evidence.py`, `engine.py`
  and the dashboard are untouched, so the generator prompt of an M5 campaign is unchanged.

## 9. Campaign exit bounds

`campaign.day_exit_bounds(tf)` gives `max_bars` up to one 24-hour day of bars: **M5 288** (= `ExitBounds()`), **M15
96**, **H1 24**. The ATR bounds are the same for every timeframe. `campaign.create` applies it **only** to a
non-M5 template (M15/H1) whose pre-registration gives no explicit `exit_bounds`. `ExitBounds` defaults, every
M5 pre-registration body and its sha256 are unchanged. Explicit bounds are kept. Timeframes without research
support keep the old behaviour.

## 10. Indicators and engine on M15/H1 (tests)

- EMA20/EMA50/RSI14/ATR14 on derived bars: the first defined value is at bar 19/49/14/14 of the derived timeframe,
  and the values are point in time (an aggregated M5 prefix gives the prefix of the indicator series). The
  canonical warm-up `10 × n` is counted in derived bars: EMA50 needs 500 H1 bars (about 3½ weeks of trading).
- Engine bar timing: a signal at the close of bar `t`, an entry at the open of `t+1`, one bar length (15/60 min)
  later. A time exit at the open of `entry + max_bars` holds `max_bars × 15/60` minutes.
- Swap at server midnight with H1 bars: one charge across 22:00 UTC (November) or 21:00 UTC (July), triple on
  Wednesday. An entry exactly at server midnight is not charged that midnight.
- Session filter (`server_session_window`): it checks the **entry instant** only. On H1 an entry at 01:00 server
  (inside `after_open`) is refused and one at 02:00 is allowed. An entry at 23:00 server is **allowed** even though
  the daily break falls inside that H1 bar. **An H1 template needs `before_break_minutes >= 60`** to keep entries
  out of the bar that holds the break. M15 needs at least 15.
- Engine caveat (not changed, Mac-only engine): `engine._minutes` infers the bar step from the first two bars. It is
  used only to place the last Friday close for `weekend_close_buffer_minutes`. With derived bars the first two
  buckets must be adjacent (a dropped first bucket would mislead it). A future engine version should take the step
  from the template timeframe.

## 11. What is NOT claimed

- That M15/H1 bars equal the broker's own M15/H1 bars (no MT5 M15/H1 export was compared).
- MT5 indicator parity on M15/H1 (C-01..C-03 were verified on M5 only).
- Bid-basis evidence (C-07) on M15/H1.
- Any edge, profitability or validity of an M15/H1 strategy. No backtest, campaign or trial was run.
- That the cost profile (hourly spread, C-16) is representative per M15/H1 fill. It is the same hourly profile,
  applied at the fill instant as on M5.
- That the generator prompt describes M15/H1 correctly. `SYSTEM`/`SYSTEM_MARKET` say "M5 bars" and the candidate
  schema says "time limit in M5 bars". They were **not** changed (a live campaign depends on their exact sha). A
  multi-timeframe campaign needs a separately versioned generator (e.g. `techi-generator/4`) first.

## 12. Before any multi-timeframe campaign: DSR accounting policy (to decide; not decided here)

Today `trial_count_method` = "raw runs, program-wide, failures included (conservative)". The DSR's N counts every
backtest run of the program (D-D2; campaign-2 continues `SF-XAU-M5-MOM-001`, historical N = 75). Testing the same
idea on M5, M15 and H1 is three looks at the same data. If they are not counted, the deflated Sharpe ratio is
overstated. Options for the operator:

| Option | Rule | For | Against |
|---|---|---|---|
| A. One program, all timeframes | an M15/H1 campaign continues the M5 program and every run of every timeframe counts in one N | most conservative; no reset by switching timeframe; simplest audit | the M5 history (N = 75) penalises the first H1 trials |
| B. Separate program per timeframe, plus a cross-program surcharge | new programs (e.g. `SF-XAU-H1-…`) with their own N, plus the runs of related programs on the same dataset | cleaner per-timeframe history | needs a defined "related" rule; easy to under-count |
| C. Separate programs, independent N | each timeframe counts only its own runs | simple | under-counts: the same in-sample data and ideas were already searched on M5; not recommended |
| D. Effective number of trials | N from the correlation of trial return series across timeframes (e.g. clustered or eigenvalue-based) | statistically closer to the true multiplicity | new code, new evidence, harder to reproduce; needs its own validation |

Whatever is chosen should be fixed in the pre-registration (`trial_count_method`) **before** the first M15/H1
generation call. The derived timeframe and `techi-aggregate/1` method should be part of the trial's recorded
settings, so a later audit can separate the timeframes.

## 13. Not done (open items)

- No M15/H1 template version or proposal YAML (the optional proposal was not written; no strategy was invented).
- No host command and no API route for derived snapshots. Nothing was recorded.
- No MT5 M15/H1 export or parity check against broker M15/H1 bars (the way to lift `broker_verified: false`).
- No generator prompt version for M15/H1 (section 11).
- `engine._minutes` step inference (section 10) is unchanged.
- The DSR accounting policy (section 12) is undecided.

## 14. v03.4.7: Campaign-3 compatibility (M15 first, H1 prepared; branch techi/sf2c-mtf, local)

Operator decisions 2026-11-25: Campaign-3 on M15 only (path 3-B; H1 later, separately); DSR accounting
conservative and CUMULATIVE across timeframes. Nothing here creates a campaign, registers a version or a
snapshot, calls a provider or deploys anything. Sections 11 to 13 above describe v03.4.5/v03.4.6; the items
they list as open are addressed as follows.

| Runbook item | Implementation | Tests |
|---|---|---|
| 1 Generator `techi-generator/4` | `generator.system_mtf(tf)`: SYSTEM_MARKET with every M5 sentence replaced (bar length, one day of bars, derived and not broker-verified for M15/H1, costs per holding horizon, the directional balance as a limitation). Request head `TIMEFRAME` / `BAR_MINUTES` / `BARS_PER_DAY`, per-timeframe `EXIT_BOUNDS`; contract `candidates.AiAnswerContractTf` (max_bars "in bars of the template timeframe"). Chosen ONLY by the pre-registration field `generator: techi-generator/4`; v2/v3 byte-identical (pinned). Context `techi-generation-context/3` (no hold-out boundary, no OOS datum). Every reservation and candidate carries a `binding` (generator, strategy format, template, timeframe, dataset, snapshot, bars_sha256, indicator definitions, cost profile, pre-registration sha). | `test_factory_mtf_campaign.py`, `test_factory_mtf_pins.py` |
| Incompatible combinations | `campaign._check_generator`: an M15/H1 template without v4; v4 without a recorded snapshot, with format 1, with a snapshot of another timeframe or basis; v3 with format 2: all refused at pre-registration | same |
| 2 Host command | `maq-api factory market-research --version <tpl> --server <s> [--timeframe M5\|M15\|H1] [--research-format 1\|2] [--out f] [--execute]` (dry run unless `--execute`; the timeframe must be the template's). `maq-api factory generate-preview --campaign X [--out f]`: the exact provider request via `reserve()` in a rolled-back savepoint (nothing reserved, recorded or sent) | same |
| 3 Backtest path | `backtest.trial_bars`: M5 unchanged; M15/H1 = M5 split first, `aggregate(end=oos_end, boundaries_utc=[oos_from])` (straddling buckets dropped), `protocol.evaluate(is_end=...)`, the random benchmark on the same derived OOS bars; the trial records `timeframe` and `derived{source_timeframe, method, bars_sha256, broker_verified: false, ...}`. `engine.bar_step_minutes(spec)` replaces `_minutes(bars)`. `record-trial` accepts an M5 dataset for an M15/H1 version only through such a derived trial | `test_factory_mtf_backtest.py`, `test_factory_mtf_campaign.py` |
| 4 Templates | `config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml` (`5340e645...`), `SF-XAU-H1-MOM-001.v0.4.yaml` (`4416e15f...`): C-20 derived basis (NOT broker-verified; registering accepts derived-only evidence), C-01..C-03/C-07 restated for the M5 source, max_bars/cooldown in bars (M15 4/1, H1 1/1), `before_break_minutes` M15 30 / H1 60, spread gate on the bucket minimum | `test_factory_mtf_backtest.py` |
| 5 DSR accounting | `campaign.PROGRAM_FAMILIES` (`SF-XAU-MOM-001`: M5, M15, H1 programs); `program_history`, `program_accounting`, `evidence.prior_backtest_sharpes` sum the family. A new M15 program reports N = 135 before any trial (production); Campaign-3 max N = 135 + 10 x 15 = 285. `trial_count_method` "raw runs, program family across timeframes, failures included (conservative)" is required for M15/H1 and once another member has records | `test_factory_mtf_campaign.py` |
| 6 Statistic fixes (LOW-5) | `techi-market-research/2`: time-adjacent compression -> expansion pairs, block ATR before the block, time-based lags. Format 1 unchanged (synthetic pin `0316aeb0...`; the registered `59da50df...` rebuilt locally: identical) | `test_factory_mtf_research.py`, `test_factory_timeframes.py` |
| 7 Presentation | format-2 section `directional_balance` (in-sample only: bullish / bearish / sideways day shares, runs, transitions, 5/20-day windows, months, drift per horizon and after each kind of day, volatility by class, round trip vs median move per holding horizon, sample sizes, bias disclosure). Dashboard: timeframe-aware keys, "DERIVED <tf> · NOT BROKER-VERIFIED" badge | `test_factory_mtf_research.py`, `dashboard/src/test/factoryMarketResearchMtf.test.tsx` |
| 8 Diversity | presentation only (the bias disclosure, `regime_assumptions` asked to state the targeted regime); no quota, no enforced mix | |

Limitations of the DSR accounting (also stored in every family pre-registration, `dsr_accounting.limitations`):
the count is raw (correlated configurations and the same idea on several timeframes all count), it never
decreases (abandoned candidates keep their planned configurations), and it does not measure the operator's
knowledge of earlier out-of-sample results (the OOS window has been used by campaigns 1 and 2).

Still open (operator): registration of the v0.4 templates and their evidence on ICMarketsSC-Demo, the
derived snapshot (`--execute`), release and deployment, whether an MT5 M15/H1 export is required, and every
paid call. With LOW-5 fixed, the H1 compression -> expansion share stays low (about 5 % against 20 %
unconditional on the in-sample H1 bars): the earlier artefact explained part of it, not all.

Final verification (2026-11-25, branch techi/sf2c-c3v): format-2 trial lessons keep the **in-sample** run digest only
(`run_digest: {"in_sample": ...}`). Before this fix the real trial rows put `run_digest.out_of_sample` (a sha256 of
each run's out-of-sample result) into the derived snapshot and so into the v4 research context; the synthetic tests
missed it because RESEARCH is JSON-quoted twice inside the prompt and the quoted markers were checked on the quoted
text. Format 1 is unchanged (the registered M5 snapshot `59da50df...` and the synthetic pin `0316aeb0...` keep the
full digest; campaign-2's request carried it). The synthetic format-2 pins changed on purpose; no format-2 snapshot
has been recorded anywhere.

## 15. Native broker M15/H1 verification tooling (branch techi/sf2c-native, local; status BLOCKED)

Prepared, not run on broker data: **no native M15/H1 export exists yet**. Until the operator supplies one,
derived bars stay `broker_verified: false` and nothing in this section is evidence. A parity report, when it
exists, is for the operator's review: it registers nothing, creates no dataset and changes no
`broker_verified` flag.

| Part | Implementation |
|---|---|
| Exporter | `tools/mt5/TechiNativeExport.mq5` (new script; `TechiFactoryExport.mq5` and format 1 unchanged). OnStart only, no include, no trade function, DEMO only, login never written. M5/M15/H1 closed bars (forming bar dropped) with tick volume, real volume, spread, `iMA(20/50, EMA, close)`, `iRSI(14, close)`, `iATR(14)` of the same timeframe. Refuses an interval with a bar ending after `OOS_FROM_SERVER` = 2025.09.25 12:45 server (= 09:45 UTC, the first out-of-sample M5 bar of `1b8fb2df…`) and a start before 2023.11.01. SHA256 is computed on the host. |
| Format | `techi-mt5-export/2`: the format-1 columns plus a stricter header (`rows`, `first_bar`, `last_bar`, `forming_bar_excluded=true`, `requested_from/to`, `oos_from_server_guard`, symbol specification, `exported_server_time`, `exported_gmt`, `server_minus_gmt_seconds_at_export`, `timezone_provenance`, `exporter`). `mt5_export.parse(data)` still accepts format 1 only (the registered evidence path is unchanged); format 2 is read only with `parse(data, formats=FORMATS)`. Both formats now keep `tick_volume` / `real_volume` (format 1: `None` where not an integer); the registered file's parse is pinned (`test_factory_native_export.py`). |
| Parity | `factory/native_parity.py` (`techi-native-parity/1`), host command `maq-api factory native-parity --m5-file <registered M5> --native-file <native> --rule <recorded D-SF-9 rule> [--m5-sha256 …] [--native-sha256 …] [--out report.json]`. No database, no API route. Exit 0 PASS, 1 FAIL/INVESTIGATE, 2 refused. |

Method (candles). The protocol split is applied on the registered M5 export first; only M5 bars `[0, is_end)`
are read for prices. Reference candles: M15/H1 = `techi-aggregate/1` complete buckets (partial buckets are
rebuilt for classification only, never emitted); M5 = the registered bars. Native bar times go to UTC by the
recorded rule; a native bar ending after the out-of-sample start refuses the whole run. Tolerances: OHLC 1 point
(MT5 builds every timeframe from the same minute history, so equality is expected; 1 point absorbs printing at
`digits` decimals), tick volume 0 (sum of the M5 tick volumes), export offset 60 s. Classes: fail =
`ohlc_beyond_tolerance`, `time_shift_±1h` (the candle matches the reference one hour away), `aggregated_only`
(a complete reference candle with no native candle), `off_grid`, `forming_bar`; investigate =
`native_only_no_m5`, `native_only_partial_m5_differs` (the M5 export lacks bars the native candle saw);
info = `native_only_partial_m5_consistent` (e.g. an early close), `boundary_dropped`. Also reported: the
-1 h / 0 / +1 h alignment counts, OHLC differences (max, p50, p95, p99 in points), spread (informational),
tick volume, real volume ("not comparable" when 0 on both sides), candles by server hour around the daily
break, every DST switch of the rule in the window, and up to 1 000 listed mismatches with context.

Method (indicators). `on_native_bars`: `factory/indicators.py` on the native bars vs the terminal's values,
from `ready_from` (EMA 10·n−1, RSI 10·n, ATR n), tolerances and verdict rule of C-01..C-03 (EMA 0.01, RSI
0.1, ATR 0.01; ATR beyond is DOCUMENTED). `on_aggregated_bars` (informational): the same formulas on the
reference candles vs the native terminal value of the same UTC candle. No indicator definition changed.

Warm-up and windows (server clock, rule `gmt2_gmt3_us_dst`): M5 2023.12.26 00:00 → 2025.09.25 12:40, M15
2023.12.18 00:00 → 2025.09.25 12:30, H1 2023.11.20 00:00 → 2025.09.25 11:00 (each ≥ 500 bars of its timeframe
before the first registered M5 bar, 2024.01.02 01:00 server). Runbook: `work/reports/MT5_NATIVE_DATA_EXPORT_RUNBOOK.md`.

Tests (synthetic only): `test_factory_native_export.py`, `test_factory_native_parity.py`,
`test_mt5_tools_read_only.py`.

## 16. v03.4.10: `techi-generator/5` (validator bounds in the contract, validation feedback)

Defect (production Campaign-4, 2026-11-25, `claude-fable-5-2` xhigh, v4): call 1 returned 5 candidates and 4 were
refused by `filters.before_break_minutes` (proposed 720, 330, 450) and `filters.after_open_minutes` (540). The
v4 contract declared these filters as plain `integer|null` and the prompt said only "stricter than the template":
the template minimum appeared in the research, the maximum (180) nowhere. The call-2 request carried no word about
the refusals.

`techi-generator/5` is chosen ONLY by the explicit pre-registration field `generator: techi-generator/5`; v2, v3
and v4 are unchanged byte for byte (pins in `test_factory_mtf_pins.py` and `test_factory_generator_v5.py`). It is
v4 (same research builder and context `techi-generation-context/3`, same grammar, same structure) plus:

1. **One source of truth.** `candidates.allowed_values(template, parity, exit_bounds, max_candidates)` reads the
   validator's own constants (`SCALED_FACTOR`, `RSI_LOW/HIGH`, `FILTER_MAX_MINUTES`, `MAX_CONDITIONS`, the parser
   model's lengths/counts), the template's filter windows (`filter_bounds`, also used by `_filters`) and the
   campaign's stored exit bounds. The record (`techi-allowed-values/1`) is frozen in the pre-registration
   (`generator.allowed_values`, part of the sha). Before every call `reserve` recomputes it from the validator's
   inputs and refuses the call (nothing reserved) when it differs.
2. **Schema.** `candidates.contract_v5` narrows the v4 contract: `enum` for indicator ids, left operands, price
   operands and the band's `of` (enforced by structured outputs); `minimum`/`maximum`/`exclusive*`/`maxItems`/
   lengths for every numeric and count bound (not supported by structured outputs: the SDK's `transform_schema`
   moves them into the field description, and each field also gets a plain-language description). A template
   without a session window makes that filter `null` only. No parameter becomes optional or a union that was not
   one in v4 (provider limits: 24 optional, 16 union parameters; v4 and v5 both 9 / 8).
3. **Prompt.** An `ALLOWED_VALUES` section rendered from the same record (plus the call's evidence ids) after
   `MAX_CANDIDATES_THIS_CALL`; the system prompt (`system_v5`) adds two paragraphs and names FEEDBACK as quoted data.
4. **Feedback.** From the campaign's second call on, `FEEDBACK` (`techi-generation-feedback/1`, at most 16 KiB)
   lists, per earlier call, its outcome, each refused candidate's problems (at most 6, 300 characters each) and
   each accepted candidate's strategy id, family and AI-filled rules. It is read from `factory_generation_runs`
   and `factory_candidates` only, as recorded at generation time: never a trial, backtest, out-of-sample or
   hold-out datum, gate or lifecycle event (D-1). The reservation records `feedback` and `feedback_sha256`.

Budget and accounting are unchanged (the estimate is the same formula over the longer request; calls,
candidates and USD ceilings unchanged). Rollback to v03.4.9: v03.4.9 does not know v5 and reads a v5 body as a
`techi-generator/3` market campaign; for an M15/H1 template `reserve` then refuses (M5 only), and a campaign with
a v5 call is contaminated for it (SEC-01). An M5 v5 campaign would not fail closed there, so the v03.4.10
rollback script refuses while an unfrozen v5 campaign exists.
