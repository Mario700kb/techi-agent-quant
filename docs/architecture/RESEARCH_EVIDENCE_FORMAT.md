# Research evidence bundle `techi-research-evidence/1` (IRE-5)

Status: implemented on `techi/development` (2026-12-01). Code: `maq_api.research.evidence`; schema:
[`docs/schemas/techi-research-evidence-1.schema.json`](../schemas/techi-research-evidence-1.schema.json). Consumer: the
future A4 importer, which validates with `evidence.validate(...)` before it stores anything. Design context:
[INTEGRATED_RESEARCH_ENGINE.md §5](INTEGRATED_RESEARCH_ENGINE.md#5-manual-windows-test-package-and-evidence-import).

## Bundle

A ZIP file with forward-slash entry names, at most 32 entries and 64 MiB, and a compression ratio of at most 100 per
entry.

| Entry | Docker engine (`docker_engine`) | Native MT5 tester (`mt5_native_tester`) |
|---|---|---|
| `evidence.json` | the manifest (below) | the manifest |
| `trades.csv` | common trade schema | common trade schema |
| `job.json` | `techi-research-job/1` (reused) | — |
| `result.json` | runner output with `techi-research-result/1` (reused) | — |
| `run.json`, `deals.csv`, `report.htm`, `journal.log`, `tester.ini`, `package_manifest.json` | — | kept byte for byte (IRE-4 collector) |

**Trade schema (`trades.csv`):**
- columns: `trade_id, side, entry_time, entry_price, exit_time, exit_price, volume, stop, target, entry_reason,
  exit_reason, gross, commission, swap, spread_cost, slippage_cost, net, mfe, mae`;
- an empty value means that the source does not report the field. Nothing is invented: the Docker engine prices
  spread and slippage into its fills and records no excursions.

## Manifest (`evidence.json`, closed schema)

**Fields:**
- **identity:**
  - Docker: the job spec sha256;
  - native: the package id and its one-time nonce;
  - both: the strategy version, the cost-model sha256, the configuration sha256 (Docker: the result sha256;
    native: the `tester.ini` sha256) and the generation time.
- **engine:**
  - Docker: the image digest and the engine source sha256;
  - native: the terminal build, the EX5 sha256 and the tester model.
- **dataset:** sha256, instrument, timeframe, authorized window, and authorization `synthetic` | `authorized_dev`.
- **holdout_boundary:** 2026-08-10T00:00Z.
- **metrics:** computed from `trades.csv`:
  - counts: trades, wins, losses, win rate, exit and entry reasons;
  - money: gross, net, commission, swap, spread and slippage (when reported), gross profit and gross loss;
  - quality: profit factor, expectancy, maximum drawdown of the closed-trade equity, and MFE / MAE means (when
    reported).
- **eligibility:**
  - status `research_trial` (Docker), `native_reference` (native) or `not_eligible`;
  - the reasons and limitations;
  - `equivalent_to` is always empty: the two sources are never declared equivalent;
  - every bundle is "record only", never a permission.
- **duplicate_key:** sha256 of source + job (or package and nonce) + the trades digest. It stays the same when the
  evidence is repackaged.
- **files:** the sha256 and size of every other entry.
- **evidence_id:** sha256 of the canonical manifest without the id.

## Validation (`evidence.validate`): refusal codes

- **ZIP and entries:**
  - `backslash_entry`, `unsafe_entry` (absolute, `..`, drive letters);
  - `forbidden_file` (`auth.json`, `*.key`, names with hmac / password / secret / credential);
  - `forbidden_content` (private keys, `Password=`, `techi_demo`, `auth_token`);
  - `too_large`, `too_many_entries`, `compression_ratio`, `duplicate_entry`.
- **Manifest:** `invalid_json` (strict: no duplicate keys, no NaN), `invalid_manifest`.
- **Integrity:**
  - `tampered`: the evidence id, any file hash, the duplicate key, or job / result / trades / engine / dataset
    bindings;
  - `unexpected_files`: the entries differ from the source's list;
  - `metrics_mismatch`, `eligibility_mismatch`.
- **Hold-out:** `holdout_refused` covers the dataset window, every trade time and the native `ToDate`. The Docker job
  spec is re-validated (IRE-2).
- **Native:** `unknown_nonce`, `reused_nonce`, `unknown_ex5` (allow-list), `invalid_engine`.
- **Duplicate:** `duplicate`, when the duplicate key is already known.

## Generation

`research_engine.broker --image sha256:… --evidence-dir DIR --execute` runs the leased job in the container and
writes `DIR/<evidence_id>.zip`. Evidence is produced only from container runs, never from in-process runs. Native
bundles are sealed by `windows_package.seal_collection` (IRE-4, [WINDOWS_TEST_PACKAGE.md](WINDOWS_TEST_PACKAGE.md))
from the PowerShell collector's ZIP and the issued package.

## Not in IRE-5

- the A4 importer: content-addressed storage, the `research_evidence` / `research_runs` tables, trial counting in N
  (trial ledger v2), and the dashboard upload;
- any use of recorded campaign results (they overlap the protected window; OD-07).
