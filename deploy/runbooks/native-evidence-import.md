# Runbook: Windows (native MT5) results into Quant (G6, the single import path)

Status: **documented, development.** Every step that touches Windows, the production VM or the database is an
operator action; nothing here is run by an agent. No protected data is read: a window that reaches the hold-out
(2026-08-10T00:00Z), validation (V) or unclassified (U) time is refused.

## 0. The rule

Windows results (H8 runs, W14 / FC evidence, any native Strategy Tester run) enter Quant **only** as a
`techi-research-evidence/1` bundle (source `mt5_native_tester`) written by `research/importer.py`. There is no second
path, and no other module constructs a `research_evidence` row (`test_research_native_import_e2e.py` proves it by scanning
the source).

```
windows_package build -> [Windows: run + Collect-TechiEvidence.ps1] -> seal_collection -> importer -> research_evidence
        (host)                      (operator, manual)                   (nonce, EX5,       (append-only)
                                                                          hold-out checks)
research/native.py then COMPARES the imported record with its docker_engine counterpart (reporting only):
   native.compare  -> techi-native-vs-python/1     native.accepted -> techi-native-acceptance/1 (derived on read)
```

Evidence is a record, never a permission: `promotion_eligible` is always false (database constraint), `learning_eligible`
is false for synthetic data, native and Docker evidence are never equivalent (`eligibility_status: native_reference`).
`factory/native_parity.py` (broker candles and built-in indicators on a DEMO export) is **data / indicator parity only**.
It is not execution acceptance and is not part of this path.

## 1. Build and register the package (AQ host, before Windows)

```sh
uv run python -m maq_api.research.windows_package build --spec spec.json --ex5 <X.ex5> \
  --allowlist config/research/ex5_allowlist.json --out package.zip
uv run python -m maq_api.research.windows_package check package.zip --allowlist config/research/ex5_allowlist.json
```
Expected: `{"package": ..., "sha256": ...}` then `{"check": "PASS", "package_id": "<id>"}`. A package takes an EX5 of role
`research` (or `research_executor`) only; `ToDate <= 2026-08-08`; the tester window and warm-up must lie in development
spans. Record the package sha256.

Register the package (it issues the one-time nonce). **Use the dashboard** (Research, native packages, upload the
package ZIP; `POST /api/v1/research/packages`, reauth): it also stores the package, which the dashboard seal needs.
Expected: HTTP 201 `{"status": "registered", "package_id": ..., "nonce": ...}`; the same package again: 200 `unchanged`.

Host alternative (no dashboard), inside the api image as `techi_app`, with the store mounted:
```sh
python -m maq_api.research.importer --database-url "$MAQ_IMPORTER_DATABASE_URL" \
  --store /var/lib/techi/state/research-evidence --allowlist /app/config/research/ex5_allowlist.json \
  --actor <operator> package package.zip
```
Expected: `{"status": "registered", "key": "<package_id>", "nonce": ...}`. Note: this command registers the nonce but does
not keep the package ZIP, so the dashboard seal for that package is refused (`store_missing`); seal on the host (section 3b).

## 2. Windows (operator, manual)

Follow the package README and `docs/architecture/WINDOWS_TEST_PACKAGE.md` (and, for the IRE-7 precedent,
`docs/evidence/ire7/IRE7_OPERATOR_RUNBOOK.md`): verify the package (`-VerifyOnly`), close MT5, install the EX5, run the
tester with the generated `tester.ini`, then run `Collect-TechiEvidence.ps1`. Output: `techi-evidence-<package id>.zip`
(`techi-windows-evidence-collection/1`). Hash it on Windows and on arrival; do not edit, repack or add files (any change is
`tampered`; a missing report or item is `missing_evidence`, never filled in). Bring only that ZIP back.

## 3. Seal and import (one step)

**3a. Dashboard (preferred).** Research page, the package row (state `awaiting_collection`), upload the collection ZIP
(`POST /api/v1/research/packages/<package_id>/seal`, reauth). The api runs `seal_collection` against the stored package,
then `import_bundle`, in one transaction. Expected: HTTP 201 `{"status": "imported", "evidence_id": ...,
"source": "mt5_native_tester", "engineering_verdict": "PASS", "financial_verdict": ..., "eligibility_status":
"native_reference", "promotion_eligible": false, "seal": {"terminal_build": ..., "history_files": ...}}`. The package
state becomes `evidence_imported`. The same collection again: 200 `unchanged` with the same `evidence_id`.

**3b. Host.** Seal, then import the sealed bundle (the package must be registered, section 1):
```sh
uv run python -m maq_api.research.windows_package seal techi-evidence-<id>.zip --package package.zip \
  --allowlist config/research/ex5_allowlist.json --out-dir sealed/
python -m maq_api.research.importer --database-url "$MAQ_IMPORTER_DATABASE_URL" \
  --store /var/lib/techi/state/research-evidence --allowlist /app/config/research/ex5_allowlist.json \
  --actor <operator> import sealed/<evidence_id>.zip
```
Expected: the seal prints the report JSON and the bundle path; the import prints `{"status": "imported", "key":
"<evidence_id>", "source": "mt5_native_tester", "engineering_verdict": "PASS", ...}`. A refusal prints
`{"refused": "<code>", ...}` on stderr and exits 3 (the seal exits 3 too); nothing is stored.

## 4. Check, compare, dossier

```sh
python -m maq_api.research.importer --database-url "$MAQ_IMPORTER_DATABASE_URL" \
  --store /var/lib/techi/state/research-evidence verify-store
```
Expected: `"problems": []` (every package, bundle and legacy file present, regular and the bytes of its sha256); exit 3
otherwise (`store_missing`, `store_corrupt`, `store_unsafe`). Run it after any restore.

Consistency (read only; also orphans and size mismatches): `docker exec <API_CONTAINER> maq-api research-evidence check [--kind bundles|legacy|packages]`
(or `python -m maq_api.research.evidence_check --store <DIR>`) compares the database index with the store and prints
JSON; exit 0 = 0 orphans and 0 missing, 1 = findings, 2 = could not run. It never repairs or deletes. A daily timer template
is `deploy/host/techi-evidence-check.{service,timer}` (not installed; operator action).

Then, in the dashboard: Research, sealed evidence, the record (trades, equity, drawdown); the compare view against the
`docker_engine` record of the same strategy version, window, instrument and timeframe. The strategy dossier
(`GET /api/v1/research/strategies/<version>`, `lifecycle_trace`, step `native_acceptance`) shows
`research.native.accepted` (`techi-native-acceptance/1`):
- `accepted: true` only when an accepted executor whose EX5 is a `research_executor` entry of the reviewed allow-list ran
  the native evidence AND every native record of the version compares `within_tolerance` with its Docker counterpart
  (pre-declared tolerances; one record outside refuses, no cherry-picking);
- otherwise `unavailable` with a reason (below), or `outside_tolerance`. It never raises, writes nothing and lifts no
  lock. **While the spec interpreter's EX5 is pending (`ex5_sha256` None) every version is
  `unavailable / executor_not_accepted`, however many native bundles are imported.** Acceptance is a reviewed change
  (allow-list entry of role `research_executor` plus the interpreter's sha256), never a side effect of an import.

## 5. Refusals (HTTP 422 `{"error": "refused", "code": ...}`; host exit 3)

| Code | Meaning | What to do |
|---|---|---|
| `unknown_ex5` | The EX5 is not in the reviewed allow-list (roles `research`, `research_executor`; pending entries never count) | Review and add the entry (a reviewed commit); never edit the package |
| `unknown_package` / `unknown_nonce` | The package (nonce) was never registered | Register the package first |
| `store_missing` | The package ZIP is not in the store (registered on the host without a store) or a stored file is gone | Seal on the host (3b) or re-register through the dashboard |
| `tampered` | A hash differs: SHA256SUMS or an item, another package or nonce, another collector, `tester.ini` / manifest / preset differs from the issued package, terminal build differs from the journal, bundle entry differs from its manifest | Evidence is not trusted; collect again only under a NEW package and nonce |
| `missing_evidence` | A required item, the terminal build, the history or the EX5 match is missing | Complete the Windows run under a new package (the nonce is consumed only by an import) |
| `unexpected_files`, `invalid_collection`, `invalid_manifest`, `forbidden_content`, `forbidden_file`, `unauthorized_data`, `backslash_entry`, `unsafe_entry` | Malformed ZIP or collection, a credential marker, history of another symbol | Rebuild the collection with the package's own collector |
| `holdout_refused` | The run, a tick time, a deal, a trade, the tester `ToDate` or the window reaches 2026-08-10T00:00Z | Never import; the package spec cannot be built this way, so investigate the tooling |
| `v_span_refused`, `u_span_refused`, `unclassified_refused`, `h_span_refused` | A warm-up, tick, trade or the window touches validation, unclassified or hold-out time (OD-18, H1-D1 G8) | Choose a window inside development spans only |
| `reused_nonce`, `duplicate` | Another run (other trades) under an already used nonce, or the same trades again as different bytes | The first import stands; a new run needs a new package |
| `evidence_conflict`, `package_conflict` | Same id, different bytes | Investigate; nothing is overwritten |
| `store_corrupt`, `store_unsafe` | A stored file differs from its sha256, or a symlink / non-regular file | Restore the store from backup; never repair in place |

Idempotence: the same bundle, the same collection (a re-seal stamps a new time, so the bytes differ but the trades and
nonce are the same) and the same package are answered `unchanged` (HTTP 200); no row is added.

Reasons of `native.accepted` while `unavailable`: `executor_not_accepted`, `allowlist_unavailable` (the allow-list file
is not configured or unreadable: fail closed), `executor_not_allow_listed`, `no_native_evidence`,
`no_comparable_python_evidence`, `not_comparable`, `malformed_evidence`.

## 6. Rollback

None needed: nothing is promoted or enabled, and the tables are append-only. A wrong import is not deleted; the record
stays and a corrected run is a new package. Database rollback follows `rollback.md` (the research tables refuse a schema
downgrade while they hold rows).
