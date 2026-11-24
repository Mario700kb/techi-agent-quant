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

**E-1 (found in the review of `trial_v031_IC_001`, corrected locally 2026-11-24):** `run_trial`
accumulated the Sharpe list in plan order, so run *k* of a trial was deflated with N = prior + *k*
(the first run with the smallest N). The correction (`protocol.with_trial_dsr`) recomputes every
run's DSR, G4 and verdict after the last run, with N = the prior recorded runs + **all** runs of the
trial. The digests do not depend on the DSR. For `trial_v031_IC_001` the change is immaterial:
recomputed from its recorded values with N = 15, every DSR is <= 3.3e-05 and every gate run stays
FAIL. The recorded trial file is never rewritten.

**Protocol (to approve before the first run; nothing has been run):**

| Item | Proposal |
| --- | --- |
| Periods | In-sample: first 60 % of the history; out-of-sample: the next 30 %; hold-out: the last 10 %, used once at the end |
| Cost scenarios | Slippage 0 (technical only), 0.10, 0.30 USD/oz; spread = the bar's own spread (`modeled_spread`); stress: the hour's p95 over the 28 trailing days |
| Variants | Without veto only (the veto variant needs recorded AI answers: SF-3 PAPER) |
| Benchmarks | Seeded random entries with the same number of trades, side mix and holding time (200 seeds); flat (zero) |
| Gates (all on the stress scenarios) | G1 out-of-sample expectancy per trade > 0 after costs at 0.10 slippage; G2 out-of-sample net result above the 95th percentile of the random benchmark; G3 maximum drawdown <= 10 % of the starting balance; G4 deflated Sharpe probability >= 0.95 counting every backtest trial of this strategy; G5 at least 100 out-of-sample trades |
| Verdict | PASS only if every gate passes; otherwise FAIL or INCONCLUSIVE (G5). No parameter is changed after a result; a change is a new version and a new trial |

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

## IC-2a: evidence per broker server (operator approval, 2026-11-23)

MT5-A (MetaQuotes-Demo, the gateway) stays as it is; MT5-B (IC Markets, `ICMarketsSC-Demo`) is
studied from exports only. Evidence of one broker is never counted for another:

* Every evidence row belongs to one server: the `server` of its dataset's export header, or
  `settings.server` for rows without a dataset (C-18 commission, D-SF-9 time-zone rule). No schema
  change: the server is read from the stored header (migration head stays 0010).
* `evidence.status(version, server)` satisfies a requirement only with evidence of that server.
  Without a server it reports the only server with evidence; with several servers the top level
  satisfies nothing and `by_server` holds one status per server (`ready_servers` lists the servers
  ready for a backtest). The Strategy Factory page shows the table "Evidence per broker server".
* C-07 compares an export only with quotes of its own server: the recorded gateway quotes when the
  active gateway account is on the export's server (and only those observed since that account's
  last activation), or an MT5 tick export (Symbols -> Ticks -> Export) of the same server, named by
  the operator (`--ticks-file`, `--ticks-server`). Otherwise C-07 is INCONCLUSIVE.
* C-18 takes the swap from the latest export of the named server; D-SF-9 needs a server that has a
  registered dataset. `maq-api factory timezone` now has its `--rule` option (it was missing).

Host commands (the files are copied into the container's tmpfs `/tmp` first):

```
docker exec -i techi-api-1 maq-api factory evidence-mt5 --version <id> < techi_factory_XAUUSD_M5.csv
docker exec -i techi-api-1 sh -c 'cat > /tmp/ticks.csv' < XAUUSD_ticks.csv
docker exec -i techi-api-1 maq-api factory evidence-mt5 --version <id> \
  --ticks-file /tmp/ticks.csv --ticks-server ICMarketsSC-Demo < techi_factory_XAUUSD_M5.csv
docker exec techi-api-1 maq-api factory broker-costs --version <id> --server ICMarketsSC-Demo \
  --commission-per-lot <round trip> --source "<document, date>"
docker exec techi-api-1 maq-api factory timezone --version <id> --server ICMarketsSC-Demo \
  --rule gmt2_gmt3_us_dst --source "<source>"
docker exec techi-api-1 maq-api factory status --version <id> --server ICMarketsSC-Demo
```

Measured locally on the IC Markets exports of 2026-11-23 (nothing recorded): 205 523 M5 bars
2024-01-02..2026-11-23, no duplicates or invalid bars, C-01/02/03 PASS (RSI max 0.0004, EMA/ATR
< 1e-8), median spread 5 points. Week-by-week alignment with MetaQuotes-Demo (EU DST, verified
by C-07): 139 of 151 weeks match at 0 h, the 12 weeks between the US and the EU DST dates match at
+1 h in 2024, 2025 and 2026: the IC Markets server follows GMT+2/GMT+3 on the US DST dates.

### IC-2a pre-deployment audit fixes (operator approval, 2026-11-23)

* The export header is read once: a key given twice, or a `#` line after the column line, refuses
  the file (a trailing `# server=...` could otherwise relabel an export of another broker).
* `broker-costs` refuses a server without a registered export, like `timezone` (no append-only row
  under a mistyped "phantom" server).
* With evidence of several servers the list has no merged count: `evidence_needed` is null and
  `evidence_needed_by_server` holds one count per server; the badge names the servers and, when one
  is ready, only that server.
* The rollback script checks the quote retention (3 000 000) before it touches the env file.

### IC Markets DEMO account (operator statement, 2026-11-23; not recorded as evidence)

Raw Trading Ltd, server `ICMarketsSC-Demo`, DEMO, account type **Standard**, leverage 1:1000,
symbol XAUUSD. Standard: normally no separate commission, to be verified for XAUUSD. Floating
spread: use the IC Markets history, never MetaQuotes spreads. A separate REAL account is Raw
Spread: its commission and cost profile are not used for the DEMO backtest. **C-18 stays
PENDING** until commission, account currency, swap and contract specification are verified.
Open point: the export's spread column has a median of 5 points (0.05 USD/oz), which needs
checking against the Standard account's live XAUUSD spread (the export header does not name the
account type, the account currency or the leverage).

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

## SF-2C: execution costs v0.3 (operator approval, 2026-11-24)

Review: `work/ic-evidence/IC_C16_C18_V03_REVIEW_2026-11-24.md` (sha256 `8a9ebedb…`, outside the
repository). Findings that drive the change: the MT5 M5 spread column is the **minimum** spread
inside the bar (99.94 % exact match on 1 581 IC Markets bars); the IC tick history has a
time-weighted median of 0.08 and p95 0.12, with a 0.40 rollover in the last 20 minutes before the
daily break that an hourly median cannot see; whether the history carries the Standard account's
markup is unproven (the official Standard minimum is 0.10, the live observation was 0.15).

* **`SF-XAU-M5-MOM-001.v0.3.yaml`** (id `d1e9e84f…`): v0.2 plus `costs.execution_spread` (a profile
  of ONE server and account type; scenarios `profile_base` p50, `profile_stress` p95, `flat_0.15`,
  `flat_0.20`, `flat_0.25`; inside the windows around the break every scenario pays at least the
  window's p95; missing hours pay the larger neighbour p95, counted), the history column labelled
  `observed_min_bar_spread` (filters only), the session rollover filter (no entry from 30 min before
  the break until 15 min after the reopen), swap at server midnight by the D-SF-9 rule (Wednesday x3;
  a current rate, labelled), a conservative margin check (HMR 1:200). **C-19** (the gate scenarios)
  is unresolved: no backtest until the operator decides. Optional schema fields are left out of the
  canonical JSON, so v0.1 and v0.2 keep their ids.
* `factory/timezone.py`: server time from a recorded rule (US / EU DST, fixed offsets).
* `factory/spread_profile.py`: `build` streams an MT5 tick export or a live log line by line
  (7 M ticks: ~50 s, ~20 MiB) into hourly and window statistics in the server clock (time-weighted,
  window minutes excluded from the hours) with integrity checks; `compare` measures a live log
  against the history of the same period (equal spreads, or a measured markup).
* Evidence kind **`evidence_spread_profile`** (C-16): `maq-api factory spread-profile --version <v0.3 id>
  --server <S> --account-type standard --representativeness confirmed|unconfirmed --source "…" < ticks.csv`
  (stdin, never loaded whole). PASS only when complete **and** confirmed; an unconfirmed complete
  profile is RECORDED (does not satisfy C-16); incomplete is FAIL. Per server, like all evidence.
* `tools/mt5/TechiSpreadLogger.mq5`: DEMO-only script that records the live bid/ask the account
  receives, in the tick-export format plus a `.meta` file (server, currency, leverage; never the
  login). No order code (a test checks every `tools/mt5/*.mq5`).
* Engine (local branch only, not in the image): `SpreadModel.from_profile` replaces the fill bar's
  own spread (which was the bar minimum, known only after the bar: optimistic and future); the random
  benchmark pays the same spread; swap at server midnight by the rule; margin check; results carry
  `modeled_execution_spread` and the profile hash.

Evidence of v0.2 does not carry over to v0.3 (a new version id): the same host commands are run
again for v0.3 (same files, same results) once the operator approves.

## SF-2D: from recorded evidence to a backtest trial (local, synthetic tests only; 2026-11-24)

`factory/backtest.py` (development branch only, not in any image): `load_bars` moves the export to
UTC **per bar** by the server's recorded D-SF-9 rule (a DST change between Friday and Monday is
handled; a bar that is not after the previous one in UTC is refused); `contract_from` reads the
symbol specification of the export header; `spread_model` builds the fill spread from a recorded
`evidence_spread_profile` and one scenario; `plan` lists every (scenario, slippage) run and marks
the gate runs (the C-19 gate scenarios, never zero slippage), refusing while C-19 is open;
`require_ready` refuses unless the evidence status of THAT server is ready; `run_trial` evaluates
every planned run on the bars **before** the hold-out and returns one record with the dataset,
profile and specification hashes and the code commit. Changing the hold-out bars (prices and
spread) changes no run digest (test). No command runs it on real data: that needs the operator's
approval of the protocol and a separate host command.

### v03.2: C-16 measured markup and v0.3.1 (operator approval B1 + B2, 2026-11-24)

* **B1 (C-16):** `spread-profile --markup-live-log --markup-history` measures the account type's markup
  between a live log (TechiSpreadLogger) and the history of the same period (>= 10 000 joined quotes,
  each difference one constant value in >= 99.9 %) and adds it to the base profile; the record keeps
  the base profile, its hash, the measurement and both files' sha256. IC Markets Standard: bid -0.05,
  ask +0.05 (28 592 quotes over the 65 minutes where the live log and the history overlap). The
  modeled profile is a cost assumption for 2024-2026, not verified historical Standard costs.
* **B2 (C-19):** `SF-XAU-M5-MOM-001.v0.3.1.yaml` (id `8a083990…`) = v0.3 with `gate_scenarios`
  [profile_base, profile_stress, flat_0.25] and C-19 resolved; nothing else differs (test).

## Recording a backtest trial (operator decision 2026-11-24: prepared, local, not deployed)

`trial_v031_IC_001` (v0.3.1, ICMarketsSC-Demo, FAIL) is accepted as FAIL and must be recorded so that
its 15 runs count towards N for every later trial of SF-XAU-M5-MOM-001. Host command (needs an image
with this code; dry run by default):

```
docker exec -i techi-api-1 maq-api factory record-trial --version <id> --trial-sha256 <sha> \
  --source "<operator decision, report sha256>" [--execute] < trial_v031_IC_001.json
docker exec -i techi-api-1 maq-api factory verify-chain --version <id>
```

`evidence.record_backtest_trial` refuses with every problem it finds:

- **Integrity:** the stdin bytes must hash to `--trial-sha256`, and the whole `factory_trials` chain
  must verify (`verify_chain`: links and recomputed row hashes) before anything is appended.
- **Records:** the version, dataset (with its server, instrument and timeframe) and the five evidence
  rows named in `inputs.evidence_trials` must be the recorded ones, of the same version and server,
  with satisfying verdicts. The spread profile hash and the time-zone rule must match the trial's,
  and the version must be backtest-ready on that server.
- **Consistency:** every run verdict follows its gates, and the trial verdict follows its gate runs.
  The hold-out is never part of a backtest trial.
- **Duplicates:** the same file (sha256) or the same evaluation under other bytes (`runs_fingerprint`:
  version, dataset, profile, every run's digests) is refused.

The row is kind `backtest`. It holds the file verbatim as `result` and records `dsr_basis` in its
settings. For `trial_v031_IC_001` that is "per-run N as recorded 1..15 (E-1)": the file is never
rewritten. Beside the file, the settings hold the **corrected DSR evidence** (`dsr_evidence`):

- every run deflated with N = the earlier recorded backtest runs of the strategy id plus all runs of
  this trial;
- the corrected G4, run verdicts and trial verdict;
- the recorded DSR and N for comparison.

If the correction would change the trial verdict, the file is refused: it must be run again with the
corrected engine. The output also reports the cumulative accounting of the strategy id
(`research_accounting`: recorded backtest trials, runs and verdicts). `MIN_DSR` in `evidence.py` is
pinned to `protocol.GATES["min_dsr"]` by a test on the engine branch. `evidence.prior_backtest_sharpes(strategy_id)` gives the next trial its N: every run of
every recorded backtest of the strategy id, across all versions and servers.
`export_evidence_snapshot.py` used a key that does not exist (`runs[].daily_sharpe` instead of
`runs[].out_of_sample.daily_sharpe`), so its list was always empty. Fixed.
