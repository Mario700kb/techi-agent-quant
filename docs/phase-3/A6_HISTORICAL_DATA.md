# A6 Historical Data Infrastructure

Status: 2026-12-03, development line `techi/development`, **not deployed** (RC v03.9.0-rc2 built; §9 acquisition; §10 clock rule `techi-histdata-clock/1`; 2018–2023 HistData store on techi-bot). A6 prepares trustworthy historical datasets
and realistic cost models for independent validation (A5, OD-18). Acquisition is separate from validation: nothing here
backtests, validates, classifies on its own or runs a campaign. The protected hold-out is never opened.

## 1. Components

| Component | Module | Contract |
|---|---|---|
| Dataset manifests | `maq_api.research.datasets` | `techi-dataset/1` |
| Dataset register (immutable) | `services/research_datasets.py` (`config_versions` kind `research_dataset`) | key `ds-<sha[:16]>` |
| Host command | `maq-api research-data inspect|register --file X [--timezone-rule R] [--execute --operator U]` | dry run by default |
| Cost register | `services/research_costs.py` (kind `research_cost_profile`) | `techi-cost-profile/3` |
| v2 campaign protocol | `maq_api.research.prereg` (kind `research_preregistration`) | `techi-prereg/2` |
| API | `routes/research_data.py`: `GET /research/datasets[/{key}]`, `GET\|POST /research/cost-profiles`, `GET\|POST /research/protocols` | read, or CONFIGURE + reauth |
| Third-party tick acquisition (§9) | `maq_api.research.acquisition` (`sources`, `ticks`, `downloader`) | `techi-acquisition-partition/1`, derived `techi-thirdparty-bars/1` |
| Acquisition command | `maq-api research-data acquire --from YYYY-MM --to YYYY-MM [--execute --limit N]`, `acquisition-status`; container `compose.research-acquire.yaml` | dry run by default |
| Dashboard | Research → Data (acquisition, datasets, cost profiles, protocol) | `GET /research/acquisition` (read only) |

No migration. Bytes of registered datasets are stored content-addressed (`<store>/datasets/..`) in the research evidence
store when `MAQ_RESEARCH_EVIDENCE_DIR` is configured.

## 2. Dataset manifest (`techi-dataset/1`)

- **Identity:** the sha256 of the file bytes. Re-registering the same bytes changes nothing. A correction, such as a verified timezone rule supplied later, is a new version.
- **Provenance:** the source, the broker company and server, the account kind, the terminal build, the exporter and the export time.
- **Symbol specification at the export:** one observation, taken from the export header. The specification history is the sequence of registered datasets.
- **Coverage:** weekday bars by year and by month.
- **Quality** (`factory.mt5_export.quality`):
  - duplicates, non-increasing times and impossible OHLC rows;
  - weekday gaps, with the 20 largest listed (weekend closures are not counted as missing).
- **Time:** bars are in broker server time. A UTC window exists only with a VERIFIED D-SF-9 rule supplied by the operator. Otherwise the status is `TIMEZONE_UNVERIFIED` and no UTC window is claimed.
- **Prices:**
  - bar exports are bid-based;
  - the bar spread column is the bar MINIMUM, never an execution cost;
  - ask prices and execution spreads are `unavailable` without a tick dataset of the same period.
- **Hold-out:** the export header (`last_bar`, `requested_to`, with a 3 h server-offset margin) is checked BEFORE any row is parsed. A file without `last_bar` is refused, as is a file named with a date in H. On the development machine, both full factory exports (to 2026-11-23) were refused this way without reading a row.

### Classification proposal (OD-18), never an assignment

| Situation | Proposal |
|---|---|
| no verified timezone rule | `U` (exposure cannot be checked) |
| overlaps a registered span | that span's class (D, C, H) |
| used by any recorded trial or evidence (factory datasets ± 3 h, research evidence windows) | `C`: previously exposed, never validation |
| never used by this program | `V_candidate` with `llm_exposure: pretraining_possible` |

Older data are not independent by default. V or D is assigned only by an operator decision, followed by a reviewed
commit of the span register.

## 3. Cost register (`techi-cost-profile/3`)

Each component is one of:
- `observed`: it names the sha256 of its source dataset or evidence, and its period;
- `modeled`: it states its assumption in words;
- `unavailable`: its value is `null`, never estimated.

Components:
- spread by session (the six exclusive DST-aware buckets);
- commission per lot round turn;
- slippage;
- latency;
- swap long and short;
- the account (broker, server, Standard or Raw, currency, leverage);
- stress scenarios:
  - `spread_x1_5`, `spread_x2`;
  - `slippage_plus_1pt`, `commission_plus_20pct`;
  - `combined_stress`.

Stress scenarios never lower a cost. Observed spreads come from tick data only (`session_spreads`). The recorded
factory profiles (`techi-cost-profile/1` Standard and `/2` Raw) are unchanged.

## 4. First v2 campaign protocol (`techi-prereg/2`)

A protocol is stored only as a draft (`status: draft`, `executable: false`, with its `blockers` listed). It must contain:
- the frozen strategy version;
- the hypotheses, each with a prediction and a falsification;
- the datasets by role (development, validation, veto) with their span ids and classes; H is refused;
- the cost profile and the gating scenarios (base and `combined_stress`);
- the N accounting (binding N_raw, its value at creation, the planned additional trials);
- the frozen gates G1–G5, where any change is refused;
- the profile `DEPLOYMENT_PARITY`, where RESEARCH is refused;
- the power analysis, with floor 0.8; `go` needs power ≥ 0.8 (L-6);
- the decision rules (one finalist; "nothing passes" burns V; no rescue);
- explicit acceptance criteria;
- `selection_informed_by`.

`GET /research/protocols` returns the first-draft skeleton. Its blockers are:
- no registered validation span;
- no validation dataset;
- the power analysis is pending;
- the protocol needs operator approval;
- the validator is not installed in production.

## 5. Historical data availability (2026-12-02)

| Data | Status |
|---|---|
| XAUUSD 2018–2023 from MT5 (M1/M5 bars, ticks) | **not available**: the operator's MT5 tick exports (MetaQuotes-Demo, IC Markets) returned no 2018–2023 history (2026-12-03) |
| XAUUSD 2018–2023 from third parties (§9) | HistData: available, **2018-01 downloaded and verified**; the other 71 months not downloaded. Dukascopy: blocked |
| XAUUSD 2024–2025 native IS (M15/H1, `techi-mt5-export/2`) | available; manifest OK (H1: 10,279 bars, quality OK, `TIMEZONE_UNVERIFIED`, proposal U) |
| Factory exports 2024 → 2026-11-23 (M5) | refused for A6 registration: they reach the hold-out (the factory protocol keeps excluding those bars) |
| Ticks 2026-11-23 | protected period: excluded from the inventory. **Incident note:** during the first manual inventory on 2026-12-02 the first 4 tick rows of this file were displayed by a `head` command; nothing was analysed, stored or registered. The inventory now refuses such files by name before opening them |

## 6. Validator readiness: techi-bot capacity (read-only, 2026-12-02 16:50 UTC)

| Resource | Value |
|---|---|
| CPU | 8 vCPU (Xeon Gold 6138), load 0.6 |
| RAM | 15.6 GB total; ≈ 13 GB available (page cache counts as available); swap 4 GB unused |
| Disk `/` | 61 GB, 32 GB used, **27 GB free** (55 %) |
| Docker | images 15.8 GB, of which 11 GB can be reclaimed (old api images); build cache 0 |
| Running | api 136 MiB, mt5 489 MiB, mt5-ea 422 MiB, postgres 299 MiB, proxy 24 MiB |
| Growth | MT5 volumes 3.2 + 3.0 GB; backups 722 MB (65 in 7 days) |

Recommendation, for a separate production approval:
- **Container:** one validator job at a time, `cpus: 2.0`, `mem_limit: 3g`, `pids_limit: 128`.
- **Timeout:** a wall-clock limit of 900 s, with a CPU limit of 900 s.
- **Storage:** results stay small (KB per job). Dataset storage is the real cost: an M1 export for 2018–2023 is about 150 MB, while multi-year ticks are several GB per year.
- **Before storing ticks:** prune the 11 GB of reclaimable images and plan disk headroom (keep at least 15 GB free).

## 7. Operator actions

1. **Historical data (OD-34).**
   - MT5 exports returned no 2018–2023 ticks (2026-12-03). The alternative is the HistData acquisition (§9).
   - DONE 2026-12-03: bulk download 2018-01 → 2023-12 on techi-bot (operator: storage on techi-bot), §9 "Bulk
     acquisition".
   - The HistData clock is NOT fixed EST: rule `techi-histdata-clock/1` (§10) is evidence-derived. Confirm it (the
     register's `fixed_utc` confirms the bars' rule-normalized UTC) or name a further independent reference.
2. **Timezone rule per year (D-SF-9).**
   - Provide or confirm the broker's verified rule for each year, so that UTC windows and exposure checks exist.
3. **Commission evidence (OD-33).**
   - The ea-scalping statement of 2026-12-02 is registered as operational baseline evidence only (no trades: it proves
     no commission). Commission stays `modeled` or `unavailable`; a modeled zero commission is refused. No trade is
     opened to verify it.
4. **Classification decision.**
   - After the manifests, decide which unexposed periods become V (or D).
   - The decision is recorded as a span-register commit.
5. **Validator production installation.**
   - Approve the capacity plan above as its own deployment.
6. **First v2 protocol choices.**
   - The strategy version to freeze.
   - The hypotheses.
   - The cost profile and account type.
   - The power inputs.
   - Then approve the protocol.

## 8. Blocked (genuine)

| Item | Needs |
|---|---|
| Any validation (V) span, power at V, the first v2 campaign | operator actions 1, 2 and 4 |
| Bulk third-party history (71 months) | operator approval of the download and its storage location (action 1) |
| Research jobs on third-party bars | an approved runner change: the runner accepts `techi-mt5-export/1` only, and the engine must never use a third-party bar spread as a cost |
| Dukascopy as a source | a written licence or an operator-supplied export (the free route is rate-limited; the bulk route is paid) |
| Observed historical spreads and swaps | historical ticks and symbol specifications for 2018–2023 (broker availability) |
| Observed commission | an account statement (OD-33) |
| Validator in production | approval of the capacity plan |

## 9. Alternative historical tick acquisition (2026-12-03)

The operator's MT5 tick exports (MetaQuotes-Demo and IC Markets) returned no 2018–2023 history. Third-party sources
were evaluated with live requests from the development machine and the providers' own pages.

### Source evaluation

| | Dukascopy | HistData |
|---|---|---|
| Status | **BLOCKED** | **AVAILABLE** (free) |
| Access observed | `datafeed.dukascopy.com` answered HTTP 429 to the first request; the referenced wiki now documents an AWS S3 bucket with *Requester Pays* billing (paid) | one form POST per month (token from the month page); robots.txt allows |
| Coverage | unverified (no XAUUSD file obtained) | XAUUSD tick files per month, years listed 2009–2026; 2018-01 verified |
| Bid / ask | documented per tick (`.bi5`: ms, ask, bid, volumes; big-endian, LZMA); not observed | bid and ask per tick; **ask − bid constant 0.35 USD from p10 to p90** (46 distinct values, max 0.80): a source markup, not an observed spread; volume always 0 |
| Timestamps | UTC (documented) | EST without daylight saving (fixed UTC−5, source FAQ); consistent with the daily break at 17:00–18:01 EST (22:00–23:01 UTC) in the sample; independent verification pending |
| Price scale | unverified for XAUUSD | decimal prices |
| Licence | website terms: personal, non-commercial use; no robots, data mining or database building without written consent | free, no warranty; redistribution and commercial terms not stated |

Dukascopy is never downloaded automatically (`plan` refuses it). The `.bi5` decoder exists for files obtained under a
licence (the XAUUSD divisor must be verified first).

### January 2018 sample (authorized)

| Item | Value |
|---|---|
| Original | `HISTDATA_COM_ASCII_XAUUSD_T201801.zip`, 14,315,562 bytes, sha256 `efb764aae6f06ddb6646a3f4ca13e6e09b32fe21941849b7e159ab1a240f2d87` (identical on the manual and the downloader run) |
| Content | `DAT_ASCII_XAUUSD_T_201801.csv` 149,695,605 bytes (streamed from the zip, never extracted) + the source status report |
| Ticks | 3,326,569; first 2018-01-01T23:01:00.610Z, last 2018-02-01T04:59:59.617Z (the source month in fixed EST) |
| Quality | 0 exact duplicates, 0 repeated timestamps, 0 out of order, 0 ask below bid, 0 outside the source month; 18 weekday gaps over 5 min (the daily breaks, MLK day early close 2018-01-15) |
| Derived | `XAUUSD_M1_2018-01_histdata.csv` (`techi-thirdparty-bars/1`), 30,468 M1 bid bars, sha256 `beef33df192f8a3d4c0c018ad815bf1d31baab58de90785e12912fa07716682f` |
| Register | `research-data inspect`: quality OK, time `SOURCE_DECLARED_UNVERIFIED`, proposal U (with `--timezone-rule fixed_utc`: V_candidate, a proposal only). Not registered |

### Downloader

- **Store.** `<store>/<source>/<SYMBOL>/<YYYY-MM>/` holds:
  - `original/`: the server file, written once (0440); a different file for the same partition is a conflict;
  - `partition.json`: the state;
  - `events.jsonl`: append-only attempts;
  - `derived/`: the reproducible M1 bars.
- **Plan.** The plan refuses the hold-out before any request (months ending within about a day of 2026-08-10) and
  refuses blocked sources.
- **Runs.**
  - A run fetches at most `--limit` partitions (default 1).
  - HTTP 429 stops the whole run.
  - Network errors and 5xx retry three times with backoff.
  - The same bytes for two months is a duplicate.
  - Before every download, the store limit (`--max-store-gb`, default 5) and the free-disk floor (`--min-free-gb`,
    default 15) are checked. The floor refused the first run on the development Mac (6 GB free); the sample ran with
    `--min-free-gb 2`.
  - Verified partitions are skipped on resume.
- **Separation.** Acquisition is separate from the validator. `compose.research-acquire.yaml` has egress only, no
  database, no secrets, a read-only root and one store volume. The validator stays `network_mode: none`.
- **Compatibility.**
  - Derived bars parse through `mt5_export.parse(formats=(FORMAT_THIRD_PARTY,))` and through `research_engine.backtest.load_bars(…, "fixed_utc")` (30,468 bars).
  - The research engine runner still accepts `techi-mt5-export/1` only, and evidence contracts are unchanged.
- **Costs.**
  - A third-party feed is never a broker account's execution cost.
  - The cost register refuses an observed component whose source is a registered third-party dataset (or its original).
  - It also refuses the OD-33 operational evidence and a modeled zero commission.
- **Classification.** Downloaded data are never classified V automatically: the proposal rules of §2 apply.

### Storage estimate (2018–2023, 72 months; modeled from the one measured month)

| Item | Low (as 2018-01) | High (3× tick density, an assumption) |
|---|---|---|
| Originals (zipped, kept) | 0.96 GiB | 2.88 GiB |
| Derived M1 bars | 0.13 GiB | 0.14 GiB |
| Uncompressed ticks (never stored) | 10.0 GiB | 30.1 GiB |

### Bulk acquisition on techi-bot (2026-12-03)

- **Where:** `/srv/techi/research-acquisition` on techi-bot (10001:10001, 0700), outside every production volume.
  Run as the one-shot `compose.research-acquire.yaml` job (project `techi-acquire`) with the RC image
  `techi-api:7a064c7a0550` (`6096f6b9`, v03.9.0-rc1, RELEASE_STATUS §6m). Production services untouched. The
  2018-01 partition was moved from the development store (hashes equal) and not downloaded again.
- **Result:** 72/72 months 2018-01 → 2023-12 downloaded with SHA256 provenance; **67 verified**, **5 quality_failed**;
  250,296,203 ticks; originals 1,577 MiB (store 1.7 GiB); no 429, no retry, no duplicate. techi-bot 25 GB free after.
- **Spread:** 2018-01 → 2018-11 a CONSTANT 0.35 USD markup; from 2018-12 the ask-bid difference varies (61 months).
  Either way it is the source's quote, never an IC Markets or other broker execution cost.
- **Clock finding (the 5 failures):** every October 2019–2023 holds exactly one backward timestamp, on the last Sunday
  of October (the EU summer-time end), from about 19:59:59 back to 19:00:00 source time (2019-10-27, 2020-10-25,
  2021-10-31, 2022-10-30, 2023-10-29). The source therefore does NOT keep the declared fixed EST (UTC-5) all year. The
  originals are kept; no bars were derived for those months. Every partition stays SOURCE_DECLARED_UNVERIFIED; no
  `fixed_utc` rule and no V proposal may be based on the source declaration.
- **Not done:** no registration, no classification, no campaign; the hold-out was refused in the plan before any
  request.

## 10. HistData clock resolution and dataset readiness (2026-12-03)

Evidence: [A6_HISTDATA_CLOCK_EVIDENCE_2026-12-03.json](../evidence/a6/A6_HISTDATA_CLOCK_EVIDENCE_2026-12-03.json)
(probe scripts beside it). All 72 originals were read in original row order in an offline container
(`--network none`, store read-only): timestamps and tick counts only, for integrity.

### Findings

- **The declared "EST without daylight saving" is contradicted.** Independent references: the CME metals daily break
  (17:00–18:00 New York), the Sunday open (18:00 New York) and the NFP release (08:30 New York).
  - **2018-01 → 2018-11:** break at source 17:00 in every season, including the US-only summer weeks; the
    2018-11-02 NFP peaks at source 08:30 → **America/New_York** (EST/EDT).
  - **2019 → 2023:** break at 16:59 in winter and in the common summer, but at 15:59 in the US-only summer weeks; the
    NFP of the US-only weeks peaks at source 07:30 → **UTC-5, UTC-4 while EU summer time is in force**.
  - Both conventions give UTC-5 from 2018-11-04 to 2019-03-10; the boundary is set at 2018-12-01 (the source's feed
    change, when its ask-bid difference stops being constant). Any boundary in that interval converts identically.
- **Transitions** (EU Sunday 01:00 UTC, US Sunday 02:00 New York) fall while the market is closed: no tick lies in a
  repeated or missing local hour (0 ambiguous, 0 nonexistent).
- **October 2019–2023 "rollback":** the second 19:00 hour is an **exact copy** of the first (time, bid, ask, order:
  2,736 / 4,073 / 4,758 / 3,671 / 4,136 rows). The Sunday opens at source 17:00 = 22:00 UTC = 18:00 New York, so
  there is no clock rollback.
- **March 2019–2023:** the EU-switch Sunday opens at 22:00 UTC (UTC-4) and then has **one hour without data**
  (23:00–00:00 UTC). 2018 has neither pattern.
- **Timestamp behaviour changed between years** only at the 2018-12 segment boundary. Partition boundaries are the
  source's local months converted by the rule.

### Normalization (`techi-histdata-clock/1`, code `maq_api.research.acquisition.clock`)

- Every tick keeps its original row, raw source timestamp, normalized UTC time, segment and status. Rows are never
  sorted, shifted or dropped from the original.
- `duplicate_block`: excluded from bars only when every row repeats earlier rows field for field and in order. It is
  recorded with the row ranges it copies.
- `out_of_order`, `ambiguous`, `nonexistent`: the partition is **quarantined** (no bars, validation blocked). This
  occurred 0 times.
- Derived bars: `time_basis=utc_rule_normalized`, `clock_rule=…`, `excluded_duplicate_rows=…`. The register shows
  `RULE_NORMALIZED_UNCONFIRMED` until the operator confirms the rule (`fixed_utc`).
- A superseded manifest or derived file is archived under the partition's `history/`; originals are untouched.

### Revalidation of all 72 partitions (offline, image v03.9.0-rc2 `e60f6284`)

| Months | State | Notes |
|---|---|---|
| 2018-01 → 2023-12 (72) | verified (bars derived) | 0 quarantined; 0 out-of-order after duplicate marking |
| 2019-10, 2020-10, 2021-10, 2022-10, 2023-10 | verified | exact duplicate hour marked and excluded |
| 2023-02 → 2023-07 (6) | verified, **INCOMPLETE** | 51.5 / 150.2 / 124.1 / 158.6 / 148.1 / 139.1 h of intraday outages |
| 2020-11 | verified | 19 h outage on 2020-11-30 (month 24.0 h, at the threshold) |

Store on techi-bot: 1.8 GiB (originals 1.58 GiB unchanged); 24 GB free.

### Dataset readiness

- **Proposed split preserved:** 2018–2021 Development candidate D; 2022–2023 Independent Validation candidate V. Both
  are proposals only. V is **not** final and stays inaccessible to generators and strategy optimization.
- **Still required before V is finalized:**
  - operator confirmation of the clock rule;
  - registration with provenance;
  - the exposure history check;
  - a decision on the 6 incomplete 2023 months (2023-02 → 2023-07 cover roughly 67–89 % of trading hours);
  - the span-register commit.
- Nothing is registered or classified; no campaign was run.

### Operator decisions and registration preparation (2026-12-03, Wave 2)

- `techi-histdata-clock/1` accepted (`acquisition.clock.APPROVED_RULES`); spans registered in `research/spans.py`:
  `xauusd-histdata-d` 2018-01-01→2021-12-31T00:00Z (D, reserved, not generator-visible), embargo to 2022-01-03 (U,
  not executable), `xauusd-histdata-v-candidate` 2022-01-03→2024-01-01 (V, reserved, not validation-eligible).
  Unclassified data are refused by `spans.assert_job_window` for every purpose (fail closed).
- Coverage rule `techi-coverage/1` (> 24.0 h of intraday outages in a source month → excluded from validation):
  2023-02…07 excluded (`spans.VALIDATION_EXCLUSIONS`); 2020-11 passes at the threshold (borderline).
- Exposure check (read-only, production): 2 factory datasets and 1 research evidence record, earliest use
  2024-01-01T20:00Z; no recorded use overlaps 2018–2023.
- Trial accounting (read-only, production): N_raw 271 (270 factory runs + 1 research trial), trial daily-Sharpe
  SD 0.0966 (variance 0.00934). G4 at N_raw needs an observed annual Sharpe of about 5.6–5.8 on 390–520 V days.
- Registration plan: [A6_DATASET_REGISTER_PLAN_2026-12-03.json](../evidence/a6/A6_DATASET_REGISTER_PLAN_2026-12-03.json)
  (72 partitions: 47 D, 23 V, 2 crossing the embargo; job datasets must be built trimmed to one span). Cost
  profiles (OD-33 C, modeled): [Raw](../evidence/a6/cost_profiles/OD33C_raw.json) (intended execution account,
  7 USD/lot RT provisional) and [Standard](../evidence/a6/cost_profiles/OD33C_standard.json) (comparison). Both pass
  the register validator; registering them needs the replacement RC in production (CONFIGURE + reauth).

