# SF-2 — Backtest lab (part a: data and evidence)

Date: 2026-11-23. Follows [SF-1](SF_1_FORMAT_REGISTRY.md). Research only: no PAPER, no DEMO
order, no LIVE. No backtest runs until every blocker of the version is cleared and the protocol
below is approved.

## SF-2a (this step)

| Part | Where | Notes |
| --- | --- | --- |
| Canonical indicators | `maq_api/factory/indicators.py` | EMA (SMA seed, warm-up 10 x n), Wilder RSI with its edge cases, ATR = mean of TR, SMA of a series, highest/lowest (optionally excluding the signal bar). Point in time: appending bars never changes an earlier value (tested) |
| MT5 export script | `tools/mt5/TechiFactoryExport.mq5` | A **script** (not an expert): no order, DEMO only, the login never written. Closed bars in broker server time, the bar spread in points, the terminal's iMA(20/50 EMA), iRSI(14), iATR(14), the symbol specification (swap included) and the server-minus-GMT offset at the export |
| Export reader | `maq_api/factory/mt5_export.py` | Format `techi-mt5-export/1`; quality report (duplicates, order, OHLC, gaps, spread), nothing filled or dropped |
| Dataset register | `factory_datasets` | id = SHA-256 of the file; the data stay in the file |
| Evidence | `maq_api/factory/evidence.py`, `factory_trials` (kinds `evidence_*`, hash chain) | C-01/02/03: canonical vs MT5 after the warm-up (EMA 0.01 USD/oz, RSI 0.1: approved; ATR: measured and documented). C-07: recent bar closes vs the bid/ask this system recorded (>= 95 % closer to the bid, >= 100 bars). C-18: the operator's commission with its named source + the swap from the export. C-16 stays open: the engine computes the point-in-time statistics per backtest (SF-2b) |
| Host command | `maq-api factory evidence-mt5 / broker-costs / status` | Reads the export on stdin; prints JSON; host only (never a web route) |
| UI | Strategy Factory → version | Recorded evidence shown per convention ("evidence PASS (trial n)") |

### Recorded with every dataset (SF-2A review, 2026-11-23)

The dataset row (`factory_datasets`) keeps: the **SHA-256** of the file (its id); the **broker
server identity** (company, server, account kind DEMO, terminal build, exporter version); the
**symbol specification** (digits, point, contract size, tick size/value, volume min/step,
profit currency, swap mode/long/short/triple-swap day); the **export interval** (requested from/to,
first and last bar in server time); and the **time-zone metadata**: the server-minus-GMT offset
measured at the export and `status: TIMEZONE_UNVERIFIED`. No GMT+2 / GMT+3 rule is assumed.

**D-SF-9** is recorded only from a named source with a rule from a closed set (`fixed_utc`,
`fixed_+HH`, `fixed_-HH`, `gmt2_gmt3_us_dst`, `gmt2_gmt3_eu_dst`):
`sudo docker exec techi-api-1 maq-api factory timezone --version <id> --rule <rule> --source "<broker document / support answer, date>"`.
Until then the version's blockers include `D-SF-9 TIMEZONE_UNVERIFIED` and no backtest may run.
The C-07 bid-basis check uses the export-time offset for the last 14 days only (close to the
export, away from the late-October / early-November DST changes) and says so in its result.

## What the operator does (after this build is deployed)

1. In an MT5 terminal logged in to the **same DEMO broker server** the system uses: copy
   `TechiFactoryExport.mq5` to `MQL5/Scripts`, compile it in MetaEditor, run it on any chart with
   `InpSymbol=XAUUSD`, `InpTimeframe=M5`, `InpFrom` as early as the broker's history allows,
   `InpTo` = the last closed trading day. The CSV appears in `MQL5/Files`.
2. Copy the CSV to the server and run (version id of v0.2):
   `sudo docker exec -i techi-api-1 maq-api factory evidence-mt5 --version ac32c7299ce004337311a13d5c6f3f8a889b77efacf6a79339de046fca077853 --operator <name> < techi_factory_XAUUSD_M5.csv`
3. The broker's commission per lot (round trip) and where it is written:
   `sudo docker exec techi-api-1 maq-api factory broker-costs --version <id> --commission-per-lot <x> --currency USD --source "<document / page, date>"`

## Open decisions before SF-2b (backtest engine)

**D-SF-9 — broker server time zone / DST.** C-13 (UTC day) and C-16 (UTC hours) need UTC bar
times over years. The export gives the offset only at the export date; most MT5 brokers use
GMT+2 in winter and GMT+3 in summer (US DST dates), but this broker's rule is unknown.
Proposal: confirm the rule from the broker; until then a backtest may not run.

### Chronological split and hold-out isolation (proposal; implemented in SF-2B)

The bars are split by **time order only** (never shuffled, never by random sampling): the first
60 % of the closed bars are in-sample (IS), the next 30 % out-of-sample (OOS), the last 10 % the
hold-out (HO). Boundaries are bar indices fixed from the dataset before any result exists and
recorded in the trial settings. Indicators are point in time, so the first bars of OOS read the
end of IS exactly as live trading would; a trade belongs to the segment of its entry bar and is
closed at the segment boundary at the executable price (no trade spans two segments). **Isolation
of the hold-out:** an IS/OOS run receives the bars up to the HO start only (the HO bars are not
passed to the engine at all), and an HO run needs a recorded operator approval
(`factory_approvals`, stage `holdout`) and is allowed **once per version**; a second HO run is
refused. Changing anything after seeing the HO result is a new version, judged on a new HO.

### Deflated Sharpe and multiple testing (proposal; implemented in SF-2B)

Every backtest of a strategy is a `factory_trials` row (`kind = backtest`), failures included;
evidence rows (`evidence_*`) are not trials. The deflated Sharpe ratio (Bailey & López de Prado)
uses the daily Sharpe of the OOS equity, its skewness and kurtosis, the number of OOS days, and
**N = the number of backtest trials recorded for this strategy id** (all versions, all cost
scenarios); the benchmark Sharpe is the expected maximum of N independent trials with the
observed variance of the trial Sharpes (`expected_max_sharpe`). The probability that the true
Sharpe exceeds it must be >= 0.95 (G4). With N = 1 the deflation is minimal: the count is never
reset, and trials cannot be deleted (append-only table). The random benchmark (G2) is a second,
model-free guard against a result that chance alone explains.

**Protocol (to approve before the first run; nothing has been run):**

| Item | Proposal |
| --- | --- |
| Periods | In-sample: first 60 % of the history; out-of-sample: the next 30 %; hold-out: the last 10 %, used once at the end |
| Cost scenarios | Slippage 0 (technical only), 0.10, 0.30 USD/oz; spread = the bar's own spread (`modeled_spread`); stress: the hour's p95 over the 28 trailing days |
| Variants | Without veto only (the veto variant needs recorded AI answers: SF-3 PAPER) |
| Benchmarks | Seeded random entries with the same number of trades, side mix and holding time (200 seeds); flat (zero) |
| Gates (all on the stress scenarios) | G1 out-of-sample expectancy per trade > 0 after costs at 0.10 slippage; G2 out-of-sample net result above the 95th percentile of the random benchmark; G3 maximum drawdown <= 10 % of the starting balance; G4 deflated Sharpe probability >= 0.95 counting every backtest trial of this strategy; G5 at least 100 out-of-sample trades |
| Verdict | PASS only if every gate passes; otherwise FAIL or INCONCLUSIVE (G5). No parameter is changed after a result; a change is a new version and a new trial |

## SF-2B (local development, synthetic data only — not deployed, never run on real data)

`maq_api/factory/engine.py` (intraday bar engine) and `maq_api/factory/protocol.py` (split,
hold-out guard, metrics, random benchmark, deflated Sharpe, gates). There is **no command and no
route** that runs them on a real dataset; that needs D-SF-9, the six evidence items, the
protocol approval and a separate release.

Synthetic tests (`tests/test_factory_engine.py`, deterministic): entry at the next open at the
ask; stop first inside one bar; a gap through the stop fills at the open, a target gap at the
target; the time exit at the open of entry + max_bars; a SELL triggers on the ask (bid + spread);
the size risks the fraction including the commission and is floored, below the minimum no trade;
cooldown; trades per UTC day; the daily loss blocks new entries until the next UTC day; swap only
across a verified rollover instant (otherwise `swap_modelled: false`, never invented); trades and
equity never depend on later bars; the same input gives the same digest; v0.2 runs with its
filters (no Friday entry before a Friday close is known from history); the split is 600/300/100
of 1000 bars; changing the hold-out bars changes nothing in an IS/OOS evaluation; more trials
deflate the same Sharpe; a coin-flip rule on a random walk does not PASS.

Review notes (known limits of engine v1): derived indicators support `sma` only; the fill spread
is the bar's own spread (an aggregate, hence `modeled_spread`); the random benchmark exits at a
later open without stop or target (a model-free guard, stated in its result); the weekend close
is learnt from earlier weeks only, so the first Friday of a dataset takes no entry; the hold-out
approval exists only as a pure check (`holdout_allowed`) until a real run is designed.

## C-07 method and quote retention (operator decisions, 2026-11-23)

The first real export (MetaQuotes-Demo, the system's DEMO server; 203 120 M5 bars 2024-01-02 ..
2026-11-23) showed that comparing a bar close with the nearest 10-second quote sample is too
noisy (gold moves more than half a spread in seconds: 62 % "closer to bid" on 162 bars). The
operator replaced it with the **containment** method (`mt5_export.bid_basis_evidence`): every
recorded quote (broker tick time) is placed in its bar; bid bars hold every recorded bid within
their high/low while the ask (bid + spread) leaves the range above the high now and then. PASS:
>= 99.9 % of the bids inside, at least one ask above a high, no bid below a low, >= 100 bars and
>= 1000 quotes, and the export's offset must align better than offset +/- 1 h. On that export:
4 771 quotes in 163 bars, every bid inside (0 outside), 52 asks above the high, 0 below the low;
+2 h alignment 100 % vs about 20 % at +1 h / +3 h. (This proves the current offset only; the
historical rule stays D-SF-9.) The replaced method is kept in every C-07 result as
`legacy_close_proximity` (operator decision, final pre-deploy gate 2026-11-23): on that export
162 bars, 101 nearer the bid (62.35 %), verdict FAIL, `informational_only: true`; it never
decides C-07.

The quote history was capped at 50 000 rows for all instruments (about 13 hours), so the spread
profile could never become representative. The operator set `TECHI_SNAPSHOT_RETENTION=3000000`
(about 30 days, ~600 MB); the pruning now deletes by id (one index lookup) instead of counting
the table every 10 s, and the profile window uses the indexed `observed_at`.
