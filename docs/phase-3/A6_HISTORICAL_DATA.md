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
| mixes registered spans with unclassified time, or V with another class (H1-D1 G6, 2026-12-08) | `U`: trim the file to one span |
| wholly outside every registered span and never used by this program | `V_candidate` with `llm_exposure: pretraining_possible` |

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

## 11. H1-D1: the 2022-2023 validation span, option A, and its isolation (2026-12-08)

Operator direction 2026-12-08: adopt H1-D1 option A as the **proposed** validation span. Preparation:
`tasks/full-system-audit-20261208/wave2/H1_D1_V_CLASSIFICATION.md` (outside the repository). Stage 1 is applied in
`research/spans.py`: the option is recorded in the register's code comment and in this section, the G1 check is added,
and the span stays `reserved` (nothing is validation-eligible; every development, AI, optimization and learning read
stays refused). The register body, and so its sha256 `bc61da428a3c4643e924f6235301c62b6cfb30bb54b2c67109023f15ed4c1159`,
is **deliberately unchanged** (pinned by `test_research_a5.py::test_h1d1_option_a_keeps_the_register_and_the_v_span_reserved`):
the research runner embeds the register sha of its dataset and read-range span checks in every result
(`research_engine/runner.py`), and the validator compares the sha256 of the canonical result. Changing the span text
would make every recorded evidence record reproduce as `mismatch: result_sha256` (append-only verdicts; Tier-G lessons
blocked). A future register-text change needs a reproduction plan first. Recorded job specs, evidence and dataset
identities are unchanged. Stage 2 (`reserved` → `eligible`) is an operator decision after the checks in H1-D1 §5.2; it changes the register
body too, so it needs the same reproduction plan.

### Boundaries and excluded intervals (UTC)

| Interval | Class | Treatment |
|---|---|---|
| `[2022-01-03T00:00Z, 2024-01-01T00:00Z)` | V (`xauusd-histdata-v-candidate`, reserved) | The proposed validation span, for every source (HistData, IC Markets MT5 exports). The span end is inclusive for one instant (`class_at(2024-01-01T00:00Z)` = V) |
| 2021-12-01 → `2021-12-31T00:00Z` | D (`xauusd-histdata-d`) | December 2021 stays development data (already read for data admission); never exported as V |
| `[2021-12-31T00:00Z, 2022-01-03T00:00Z)` | U (embargo) | Not executable for any purpose. The IC Markets week opens Sunday 2022-01-02 23:00Z inside it, so a V file starts at 2022-01-03T00:00Z (server `2022.01.03 02:00`) |
| `[2023-02-01T00:00Z, 2023-08-02T00:00Z)` | V, excluded | `techi-coverage/1` (`VALIDATION_EXCLUSIONS`), source-agnostic: no validation window may touch it (`validation_window_excluded`); the IC Markets bars of that period are not exported |
| `[2024-01-01T00:00Z, …)` | D (`xauusd-factory-is`) | Adjacent with no gap: a validation window never mixes it in (`validation_window_mixed`, G1) |
| weekend breaks, the CME daily break, holiday closures | inside V | Market gaps, never filled. Only documented closures are accepted (`research_engine/holidays.py`); a 2022-2023 calendar version with an IC Markets notice per entry is required before any V evaluation (an undocumented closure fails closed, `gap_open_position`) |

### Discontinuity handling

- **Two exports, two datasets:** V1 `[2022-01-03T00:00Z, 2023-02-01T00:00Z)` (server `2022.01.03 02:00` …
  `2023.01.31 23:55`) and V2 `[2023-08-02T00:00Z, 2024-01-01T00:00Z)` (server `2023.08.02 03:00` … `2023.12.30
  00:00`; the last trading bar ends 2023-12-29T22:00Z). Each is registered, checked and evaluated on its own.
- A validation window lies inside one export and inside V only: it never crosses the exclusion and never touches the
  embargo or the factory IS. The runner checks the whole dataset and the read range (warm-up included) for the job's
  purpose, so a single 2022-2023 file cannot be validated (G13).
- No position, indicator state or warm-up is carried across the exclusion: each export's warm-up comes from its own
  first bars (the first evaluated bar starts after that warm-up), and a position still open at an export's last bar
  ends with the data.
- How the V1 and V2 results are combined (pooled trades or per-export gates) is fixed in the `techi-prereg/2`
  protocol before any V read. **OPEN operator decision.**

### Gap classification (H1-D1 §4.3 plus findings of this review)

| Gap | Severity | Exposure path | Status | Test |
|---|---|---|---|---|
| G1 | High once V is eligible | A validation window could mix V with the adjacent factory IS (D) | Fixed: `spans.assert_job_window` → `validation_window_mixed` | `test_research_a5.py::test_a_validation_window_lies_inside_v_only` |
| G2 | High if triggered | `factory evidence-mt5` registered any export as a factory dataset; its IS snapshot reached the generator unchecked | Fixed: `factory/evidence.validation_span_guard` (±3 h, before ticks, quotes or rows) and a V-date check of the research context in `generator.build_prompt` (prompt bytes unchanged) | `test_factory_evidence.py::test_an_export_touching_the_validation_span_is_never_a_factory_dataset`, `test_factory_generator.py::test_a_research_context_with_validation_dates_never_reaches_the_prompt` |
| G3 | Medium | Campaign create/plan accepted a V development or robustness dataset before `jobs.submit` (a paid AI step could run first) | Fixed: `campaigns.protected_dataset_problem` in `create` (new and linked bodies), `plan` (`protected_dataset`), `ai_step` (before anything is paid) and the robustness picker (`robustness_datasets`, the same whole-dataset rule) | `test_research_campaigns.py::test_a_validation_span_dataset_never_enters_a_campaign`, `::test_the_robustness_picker_applies_the_whole_dataset_rule`, `test_research_factory_integration.py::test_a_paid_ai_step_re_checks_the_campaign_datasets` |
| G4 | Medium | The firewall missed dates in keys, MT5-dotted/slashed dates, months, epoch numbers and (found here) every string written directly in a list | Fixed in `research/firewall.py`; epoch numbers are refused only inside V or H (seeds, counts and sizes pass); `checked` counts unchanged; 0 differences against the previous firewall on the 125 repository JSON files | `test_research_a5.py::test_the_firewall_finds_every_written_form_of_a_protected_date` |
| G5 | Low–Medium | The A7 data gate checked the hold-out only | Fixed: `counterfactual.span_problem` in `check_data_access` and `experiment.gates` (V, H, U refused for gold) | `test_a7_intelligence.py::test_the_data_gate_also_applies_the_span_register` |
| G6 | Low | `classify_proposal` proposed V / V_candidate for files mixing spans or unclassified time | Fixed: proposal `U` | `test_research_a6.py::test_a_file_mixing_spans_is_never_proposed_as_validation` |
| G7 | Low | The register exposure list misses dataset read ranges, failed jobs and integrity reads | Accepted: H1-D1 part (a)/(b) scripts cover them; part (b) before any V evaluation | — |
| G8 | Low | Importer checked the trading window only; (found here) a Windows tester package or `native.plan` accepted a V window (the D window is caller-supplied) | Fixed: importer refuses U windows; `windows_package.tester_span_problem` refuses V/H/U tester windows, widened by a 7-day EA warm-up margin before `FromDate` (IRE-7 warm-up started 3 days early) and the server-offset range, so a native IS run starts on `FromDate >= 2024-01-09`; the seal and the importer refuse a V or U warm-up start or trade time | `test_research_importer.py::test_evidence_windows_in_validation_or_unclassified_time_are_refused`, `test_research_windows_package.py` (tester window, warm-up cases), `test_research_native_h8.py::test_plan_deterministic_and_refusals` |
| G9 | Low | `stage_inputs` trusts the class frozen at registration | Accepted: option A changes no boundary; the runner re-checks the whole dataset at every job | — |
| G10 | Info | Merit, improvement order and lineage trust development evidence is D | Accepted: G3 + `jobs.submit` + runner + importer keep non-D evidence out | — |
| G11 | Readiness | No V evaluation recording path | **Operator** (design before stage 2) | — |
| G12 | Policy | Post-mortem agents may see quarantined V/C diagnostics (paid research agents unreleased) | **Operator** decision | — |
| G13 | Methodology | The coverage exclusion is source-agnostic | Accepted: two-file export (above) | — |
| G14 (new) | Operator | Native IS exports warm up from 2023-11-20 (H1) / 2023-12-18 (M15) / 2023-12-26 (M5) server time, inside V; native parity reads those bars as indicator warm-up | **Operator** decision (H1-D1 §3.3 item 6): accept as integrity-only or re-export with a warm-up after 2024-01-01 | — |

The factory path keeps its own hold-out boundary by design: factory datasets may extend into H, and the campaign's
recorded research context and split stop before the hold-out (`factory/campaign.py` `ResearchContext`); only V is
refused there.

### Isolation verification (2026-12-08, synthetic fixtures only)

| Path | Guard | Evidence |
|---|---|---|
| API routes (campaign create, recovery, continuation, robustness) | `campaigns.create` → `protected_dataset_problem` (linked bodies too) | campaign test above |
| Worker / runner | `jobs.submit` and runner (whole dataset + read range) | `test_a_development_job_on_v_is_refused_at_submit`, `test_research_engine_external.py` |
| CLI `factory evidence-mt5`, `factory market-research` | `validation_span_guard` (market research needs a registered factory dataset) | G2 test |
| CLI `research-data inspect / register` | proposal only; V needs an operator decision and a register commit | G6 test |
| Native evidence (windows package, `native.plan`, seal, importer) | `tester_span_problem`, `_span_times`, importer span checks | G8 tests |
| AI prompts (generator research context, improvement, history, memory, capabilities, style) | `validation_leak` on the context; `firewall.check` on every block | G2 and G4 tests; pinned v2-v7 tests unchanged |
| Learning engine (`dev_lessons`, lessons, `/research/learning`) | `dev_lessons.POLICY` allows `xauusd-factory-is` only; learning previews pass `firewall.check` | `test_research_dev_lessons.py`, `test_research_learning.py` |
| A7 analysts | `check_data_access`, `experiment.gates` | G5 test |

## 12. G11/G14 validation workflow (local, not activated) (2026-12-12)

Local code only; nothing is deployed, no span changes (register sha256 `bc61da42…` unchanged), V stays `reserved`.
Tests: `packages/maq-api/tests/test_validation_g11_g14.py` (synthetic exports only).

- **Protocol** `techi-validation-protocol/1` (`research/validation_protocol.py`): a frozen, hashed document written
  before any result: strategy version + its specification (parameters), cost profile and the two costs/2 files
  (`base`, `combined_stress`), V1 and V2 as two exports evaluated **separately** (never concatenated, no state across
  the exclusion), an explicit `warmup_bars` count taken from each window's own export (the first evaluated bar follows
  it; the export must lie inside its window), gap policy `source_minutes/1`, the gates, the aggregation rule and ex-ante
  power diagnostics (expected trades per window from the development trades per open-market day; minimum detectable
  expectancy, one-sided t, alpha 0.05, power 0.8; reported, never used to pass).
- **Aggregation rule** `techi-validation-aggregation/1`, status **proposed**. Per window and scenario (base and
  combined_stress): G1 expectancy > 0, G2 net above the benchmark p95, G3 max drawdown <= 10 %. Pooled V1 + V2:
  trades >= `G5_MIN_TRADES` (100) and G4 DSR >= 0.95 on the pooled base daily returns at the current binding N_sel,
  which counts this look. Verdict, first match: FAIL if a scenario run with >= 30 trades fails G1/G2/G3; INCONCLUSIVE
  if a run is technically incomplete, a window has < 30 trades, pooled trades < 100 or G4 is unavailable; FAIL if G4
  fails; otherwise PASS.
- **One-time claim** (`services/validation_evaluations.py`, `config_versions` kind `validation_evaluation`, no
  migration): the claim (version 1 of the version's document) is committed before any run; a second claim for the
  version, under any protocol, is refused (`validation_already_claimed`). Window runs record dataset, cost file, job
  spec and result sha256; the verdict is final. Trial accounting: N_sel + 1 per claim, N_raw + every run (at least
  one per claim); nothing changes without records. Records carry forbidden firewall keys and never become research
  evidence. `factory/promotion._require_validation` accepts only an aggregated PASS; a validator `reproduced`
  verdict never counts.
- **G14 read ranges and exposure** (`research/validation_exposure.py`): new native-parity reports and tester packages
  whose warm-up reaches V or the embargo are refused (`warmup_in_validation_span`); recorded reports and packages are
  unchanged. The exposure scan classifies recorded overlaps with V1/V2 (generation, optimization, learning, selection,
  development_backtest, robustness, native_warmup, integrity_read); the first six make a window not eligible,
  native_warmup and integrity_read need an explicit operator acknowledgement. The native IS warm-up from 2023-11-20
  (H1) / 2023-12-18 (M15) / 2023-12-26 (M5) server time is a documented constant record.
- **Eligibility** `techi-validation-eligibility/1` (`research/validation_eligibility.py`): per window provenance,
  immutable hashes, coverage (`techi-coverage/1`), closure calendar coverage, verified timestamps, warm-up safety,
  exposure clean or acknowledged; plus protocol frozen and approved. Output `eligible_for_operator_review`; it never
  changes `spans.SPANS` (`ELIGIBILITY_ACTIVATED = False`).
- **Blocked (operator decisions):** approving the aggregation rule; `VALIDATION_ACTIVATED` (False); the 2022-2023
  closure calendar; acknowledging native_warmup / integrity_read exposures; and the stage-2 register change
  (`spans.V_ELIGIBLE_ACTIVATED`, False).

### 12.1 Completion (2026-12-12, local, not activated)

- **Pooled G4 series** (`techi-validation-pooling/1`, `validation_protocol.window_daily_returns` / `pooled_returns`):
  each window has its own `xau-session-17ny/1` calendar from the session of its first evaluated bar to the last
  session closing (17:00 New York) at or before the evaluated end (window end, or the export's data end when
  earlier); an exit after that close is realized in the last session. The pooled series is the disjoint union of the
  two calendars: the 130 sessions of the coverage exclusion 2023-02-01 .. 2023-08-02 and the 2024-01-01 session never
  contribute an observation (refused as `session_outside_window`). Observations: at most 282 (V1, 2022-01-03 ..
  2023-01-31) + 108 (V2, 2023-08-02 .. 2023-12-29) = 390, minus the sessions before each first evaluated bar; the
  verdict reports them (`pooled.daily_observations`) and the DSR's T equals their total. The shared
  `trial_ledger.daily_returns` (G4 elsewhere) is unchanged.
- **Development candidate required:** a claim is refused (`not_development_candidate`) unless the existing formal
  evaluation (`factory.manager.research_results`, OD-40 `development_candidate`: G1, G2, G3, G5 on the development
  gating record and each registered stress scenario) passes; the claim records the screen.
- **Bar spread:** the protocol carries `bar_spread_usable` per window (required) and the specification's
  `bar_spread_readers()`; a reader is refused (`bar_spread_not_usable`) while any window's flag is False. Reviewed
  facts (`validation_eligibility.BAR_SPREAD_USABLE`): V1 False (IC Markets M5 ds-5cbbffcf13db3502: 59 % of the bars
  report spread 0, median 0, a degenerate zero-spread regime), V2 True (ds-d6f400bd503bcfd2: 5 % zero, median 5
  points); eligibility criterion `bar_spread_flags_reviewed`.
- **Reproduction plan (stage 2):** `spans.REGISTER_VERSIONS` keeps every reviewed register body with its sha256
  (current `bc61da42…`, prepared `74811b4a5e18e0e4e576a923165e1891c86d37567ffbabed5a1a38ff9c4d8c88` =
  `spans.register_with_v_eligible()`, which differs only in the V status `eligible`). The validator reproduces a
  result under the register version its expected result names (`spans.recorded_register`, context-local, after the
  window passed the CURRENT register; unknown version refused) and records `span_register`. The current register
  body and `REGISTER_SHA256` are unchanged; activation is `V_ELIGIBLE_ACTIVATED` in a separate reviewed commit. The
  protocol names `evaluation_register_sha256` (the prepared body); a run under any other active register is refused
  (`register_mismatch`). Neither `research_engine/runner.py` nor any engine-identity file changed.
- **Synthetic end-to-end acceptance** (`test_synthetic_end_to_end_acceptance_of_the_validation_chain`): eligibility
  assessment, frozen protocol, one-time claim, V1 and V2 runs, aggregated PASS, the look in the trial accounting,
  promotion accepted, a second claim refused; activation only by `monkeypatch` inside the test.

## 13. 2010-2017 as development data (OD-DATA-4, 2026-12-23, prepared, not active)

Decision, periods and reasons: [DECISIONS.md, OD-DATA-4](DECISIONS.md#od-data-4). What exists in code:

| Part | Where | State |
|---|---|---|
| Span register version `5da764a1` | `research/spans.py`, `DEVELOPMENT_2010_SPANS` | inactive (`DEVELOPMENT_2010_ACTIVATED = False`) |
| Release of the confirmatory span | `research/confirmatory_spans.py`, `released` | follows the same constant; no claim is accepted after it |
| Closures 2010-01 to 2017-11 | `research/holiday_calendar_cme.py`, evidence `HOLIDAY_CLOSURES_CME_2010_2017.json` | staged, not read by the engine |
| Costs | `docs/evidence/a6/cost_profiles/OD_DATA_4_raw_2010_2017.json` | not registered; every value modeled, no swap |

- **Data:** HistData XAUUSD M1, 96 months, already stored; no new download. 151 gaps of 30 minutes or more until
  2017-11: 136 match a documented CME closure, 15 do not and stay unsupported (a position held across one rejects the run).
- **Use:** one frozen strategy, two development runs (2010-01 to 2013-02; 2013-04 to 2017-11), then the two existing
  screens (2024-2025 and 2018-2021). The new datasets are never offered as a robustness source.
- **Limits:** no broker cost, tariff or swap of those years is known, so positions held past 17:00 New York cannot be
  judged; the feed kept quoting on some exchange holidays before 2013.
- **Not enforced by code:** `techi-qualification-policy/1` reads the 2024-2025 and 2018-2021 screens only. That a failure
  in 2010-2017 ends the study must be written in the study's pre-registration.
