# A6 Historical Data Infrastructure

Status: 2026-12-02, development line `techi/development`, **not deployed**. A6 prepares trustworthy historical datasets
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
| Dashboard | Research → Data | — |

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
| XAUUSD 2018–2023 (M1/M5 bars, ticks) | **not available**: no export exists on the development machine or the server |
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

1. **Historical export (OD-34).**
   - Export XAUUSD 2018-01-01 → 2023-12-31 with `tools/mt5/TechiFactoryExport.mq5` or `TechiNativeExport.mq5`, as M1 and M5. Add ticks where the broker provides them.
   - Use the IC Markets account the gates will represent.
   - Use `ToDate ≤ 2023-12-31` (well before the hold-out).
   - Run `maq-api research-data inspect`, then `register --execute`.
2. **Timezone rule per year (D-SF-9).**
   - Provide or confirm the broker's verified rule for each year, so that UTC windows and exposure checks exist.
3. **Commission evidence (OD-33).**
   - Provide an account statement, so that commission becomes `observed`. Until then it stays `modeled`.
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
| Observed historical spreads and swaps | historical ticks and symbol specifications for 2018–2023 (broker availability) |
| Observed commission | an account statement (OD-33) |
| Validator in production | approval of the capacity plan |
