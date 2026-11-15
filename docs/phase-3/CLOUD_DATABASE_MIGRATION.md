# Central Database and SQLite → PostgreSQL Migration (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14).** No migration has been written or applied. No real data
  has been copied anywhere. Decision: [D-37](DECISIONS.md#d-37).
- Builds on [DATABASE_DESIGN](DATABASE_DESIGN.md) (schema, migrations 0004–0009, evidence-based
  engine backfill, rollback rules). This document adds the cloud authority, the data move and
  the cutover.

---

## 1. PostgreSQL as the authoritative database

- In the cloud, **PostgreSQL in the `postgres` container is the only system of record** for
  the dashboard schema: history, analysis, audit, configuration, credentials (ciphertext),
  paper trading and operators.
- SQLite stays supported for development and tests (the suite runs on SQLite; the PG test
  becomes a CI job). Every migration keeps working on both (`batch_alter_table`, round-trip
  tests).
- Major version: a currently supported PostgreSQL major, pinned by digest and validated in CI
  (T-DB-C01) before adoption. The image tag is a release-time decision, not fixed here.
- Roles: `techi_owner` (owns the schema; used only by `migrate`), `techi_app` (DML on
  application tables; used by `api`), `techi_backup` (read-only, `pg_read_all_data`; used by
  `backup`). Passwords as Compose secrets. `pg_hba`: `scram-sha-256` from the `backend`
  network only.
- Settings for the 4 GB VM: `shared_buffers=256MB`, `effective_cache_size=1GB`,
  `work_mem=4MB`, `maintenance_work_mem=64MB`, `max_connections=30`, `max_wal_size=1GB`,
  `wal_compression=on`, `log_min_duration_statement=1000`, `timezone=UTC`.

## 2. Windows data inventory (what exists today)

On the Windows host (D-19 single host), under the project root `logs/` unless overridden:

| Artifact | Owner | Content | Migrate? |
|---|---|---|---|
| `techi_dashboard.db` (+ `-wal`, `-shm`) | maq-api | 14 tables (§1 of DATABASE_DESIGN) at revision ≤ 0003: agents, analysis runs/outputs/requests, fusion, signals, risk evaluations, legacy paper orders/fills/equity, system events, broker status, market snapshots, settings | **Yes** (§5) |
| `events.db` | maq-engine `EventStore` | hash-chained trading event log | **No** (archive): used by the legacy/engine pipeline on Windows; the cloud has no order path. Verified and archived with its hash |
| `cycles/*.json` | legacy loop | per-cycle outputs | **No** (already ingested into `analysis_runs`; archived) |
| `paper_state.json` | legacy paper trader | MT5 paper state | **No** (already ingested into `paper_*`; archived) |
| `kill_switch.json` | all | current switch state | **No**; the cloud has its own (state volume); its state is recorded in the cutover report |
| `orchestrator.log` / `.jsonl`, agent audit logs | legacy | logs | **No** (archive only) |
| Credential Manager, CLI sign-ins, `MAQ_*` env | Windows user | secrets | **Never copied.** Re-entered in the cloud Configuration Center |

Read-only inventory command (operator, PowerShell, no changes):

```powershell
$root = "<project root>"            # e.g. the checkout used by Start-TechiDashboard.ps1
Get-ChildItem -Force "$root\logs" | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
Get-FileHash -Algorithm SHA256 "$root\logs\techi_dashboard.db", "$root\logs\events.db" -ErrorAction SilentlyContinue
```

## 3. Review of proposed migrations 0004–0009 for the cloud

> **Amendment (D-48 / M0-D6, approved 2026-11-15; implemented in Phase 3.2a M5):** migration
> **0004 `operator_auth`** creates, in this order, `operators` → `operator_sessions` →
> `operator_recovery_codes` → `credentials` → `config_audit_events` (ADR-0015 §14). `credentials`
> and `config_audit_events` therefore **move from 0005 to 0004**; 0005 `config_center` (3.3) keeps
> `trading_engines`, `trading_connections`, `ai_accounts`, `ai_account_tests`. There is **no**
> `operators → credentials` FK and no `totp_secret_ref`/`totp_credential_id` column: the TOTP
> secret is the active `credentials` row (`owner_type='operator'`, `kind='totp_secret'`, partial
> unique index on active owner/kind). Implemented columns: see
> `packages/maq-api/src/maq_api/db/migrations/versions/0004_operator_auth.py`.

> The `operators.totp_credential_id` amendment in the row below is **superseded** (it would
> create an FK cycle; M0 report §4).


| Rev | Phase 3.1 content | Cloud review | Change proposed |
|---|---|---|---|
| 0004 `operator_auth` | operators, sessions | TOTP now required before public exposure (D-36) | add `operators.totp_credential_id` (FK credentials, nullable), `totp_enabled_at`, `operator_recovery_codes(id, operator_id, code_hash, used_at)`; `operator_sessions.mfa_at`; IP comes from the trusted proxy |
| 0005 `config_center` | engines, connections, credentials, AI accounts, tests, audit | KEK is now a file provider | `credentials.kek_provider` (`file` \| future `kms`), keep `key_version`; `ai_accounts.auth_method` default `api_key` in the cloud; `ai_accounts.runtime` (`api` \| `cli_local`) so a CLI account created on Windows is visibly unusable in the cloud; money columns `Numeric(12,6)` |
| 0006 `engine_provenance` | engine/connection columns + evidence backfill | unchanged rules (do **not** assume every analysis is MT5); the backfill must also run on imported rows | make the backfill a re-runnable, idempotent command (`maq-api db backfill-engine --dry-run`) that migration 0006 calls, so a re-import can re-apply it; add `import_batches` (§5.4) here or in a separate additive revision |
| 0007 `market_data` | instruments, candles, provider status | unchanged | none |
| 0008 `spot_paper` | spot paper tables | unchanged | none |
| 0009 `analysis_dual_engine` | paper link, indexes, provenance label | API runtime records usage | `agent_outputs.cost_usd_exact Numeric(12,6)` (keep the Float column for history), `agent_outputs.request_id` (vendor request id), `agent_outputs.runtime` (`api` \| `cli`) |

Rules unchanged: additive only, nothing dropped or renamed, `downgrade()` removes only what
the revision created, upgrade→downgrade→upgrade round-trip on SQLite **and PostgreSQL** (now
mandatory in CI).

## 4. Read-only census (before migration 0006 is written)

Run on a **copy** of the Windows DB, never on the live file:

```powershell
# Stop the dashboard first (or use the SQLite online backup API) so the WAL is checkpointed.
sqlite3 "$root\logs\techi_dashboard.db" ".backup '$env:TEMP\techi_census.db'"
sqlite3 -readonly "$env:TEMP\techi_census.db" < census.sql > census.txt
```

`census.sql` = the queries in DATABASE_DESIGN §2.1 plus:

```sql
SELECT version_num FROM alembic_version;
SELECT name, (SELECT COUNT(*) FROM pragma_table_info(name)) AS cols FROM sqlite_master WHERE type='table' ORDER BY 1;
-- row counts per table (generated list), min/max timestamps per time column
SELECT 'analysis_runs', COUNT(*), MIN(started_at), MAX(started_at) FROM analysis_runs;
SELECT simulated, COUNT(*) FROM analysis_runs GROUP BY 1;
PRAGMA integrity_check;
PRAGMA foreign_key_check;
```

The census output (counts and combinations, no row content) is attached to the 3.3 report.
Combinations not covered by the evidence table become `unrecorded`.

**Census received (P4, operator-reported 2026-11-14; D-46).**
- Revision `0003`.
- 3 `analysis_runs`, all `source = operator`, `data_origin = demo`,
  `data_source = mt5-gateway`, `mode = offline_simulation`, `simulated = 1`.
- 3 `analysis_requests`.
- 17,328 `market_snapshots` (`mt5-gateway`, `demo`).
- 5 `broker_status` rows (`mt5-gateway`).
- No fixtures, no cycle-file runs, no paper rows.

Every combination is covered by the evidence table (→ `mt5`). The census is repeated on the
fresh cutover backup.

## 5. SQLite → PostgreSQL migration plan

### 5.1 Tool

New command (3.2): `maq-api db copy --source sqlite:///… --target postgresql+psycopg://…
[--dry-run] [--batch 1000]`. It runs from a one-shot container on the VM, or locally for the
rehearsal.

- Uses the **SQLAlchemy table metadata of the source revision** (both DBs at the same Alembic
  revision), copies tables in foreign-key dependency order, inside one target transaction per
  table, and preserves primary keys (uuid-hex strings; integer PKs get their sequences reset
  with `setval(max(id))`).
- Converts types explicitly: SQLite JSON text → JSONB (parse; refuse on invalid JSON),
  `UtcDateTime` strings → `timestamptz` (refuse naive/unparseable), booleans 0/1 → bool,
  floats unchanged (no rounding).
- Refuses to run if the target has any rows in the copied tables (no merge, so no silent
  duplicates), or if the revisions differ.
- Writes no secret (the source DB has none) and logs counts only.

### 5.2 Validation (all must pass, recorded in the cutover report)

| Check | Method |
|---|---|
| Row counts | per table, source = target |
| Content | per table, SHA-256 over canonical JSON of every row ordered by PK, with the same type normalisation on both sides |
| Referential integrity | `PRAGMA foreign_key_check` on the source; on the target, FK constraints are enforced during load plus explicit orphan queries for soft references (e.g. `agent_outputs.run_id`) |
| Uniqueness | unique constraints enforced on load; an extra check for natural keys (`analysis_requests.idempotency_key`, `signals` per run) |
| Timestamps | all `timestamptz` in UTC; min/max per column equal to the census |
| Simulated authority | `COUNT(*) WHERE simulated` equal on both sides; provider statistics endpoints give identical numbers on source and target (API-level diff) |
| Application smoke | api against the target: `/health`, `/runs` pages, run detail for 10 sampled ids, identical JSON (ignoring volatile fields) |

### 5.3 Duplicate handling

The target must be empty, so PK collisions cannot happen. If the operator later needs a
second import (for example, data written on Windows after the copy), it goes through an
**explicit delta mode** (3.3, only if needed): rows with PKs already present are compared by
content hash. Identical rows are skipped and counted. A differing row aborts the import with a
report; it is never overwritten. Default: no delta, because cutover freezes Windows writes.

### 5.4 Provenance of imported rows

An `import_batches` row (`id`, `source_kind = 'sqlite'`, `source_sha256`, `source_revision`,
`row_counts` JSON, `started_at`, `finished_at`, `operator_id`, `tool_version`) and an audit
event record every import. Imported rows keep their original timestamps and `data_origin`.
Engine assignment comes from the 0006 evidence rules, run after import.

### 5.5 Sequence

```
Rehearsal (3.2a, local Docker, no cloud):
  1. copy the Windows DB file (operator) → local machine via a private channel
  2. compose.dev postgres → alembic upgrade to the source revision (e.g. 0003)
  3. maq-api db copy → validation §5.2 → upgrade to head → backfill dry-run report
  4. destroy the rehearsal DB and the copy (`shred`/secure delete), keep only the report
Cutover (end of 3.3, with operator approval):
  5. announce a freeze; stop the Windows dashboard (Start-TechiDashboard.ps1 off); keep the
     gateway running
  6. SQLite online backup + SHA-256; archive events.db, cycles, paper_state, logs (zip +
     SHA-256) on the Windows host and an offline copy
  7. transfer the SQLite backup to the VM over SSH (scp to /opt/techi/import, 0600)
  8. on the VM: fresh postgres volume → migrate to the source revision → db copy →
     validation → migrate to head (0004+; engine backfill on real data) →
     admin create + TOTP → re-enter credentials → verify
  9. delete the SQLite file from the VM after validation; the Windows copy remains the
     rollback source
 10. point the operator's bookmarks to the cloud; Windows dashboard stays off
```

The cloud DB used during 3.2b–3.3 before cutover is a **disposable staging database**. It
holds only test configuration and the admin account, and it is recreated at step 8. This
avoids merging cloud-native rows with imported history.

### 5.6 Rollback

| Point | Rollback |
|---|---|
| Before step 8 completes | nothing changed on Windows; restart the Windows dashboard |
| Validation fails at step 8 | drop the target volume; restart the Windows dashboard; investigate with the report |
| After cutover, problem found | the Windows SQLite file (frozen at step 6) is intact; restart the Windows dashboard on it. Cloud-only data written since cutover (paper trades, new runs, audit) would be lost on Windows: export those tables from PG first (`maq-api db export --tables …`) |
| Schema problem after a later migration | `maq-api db downgrade <rev> --i-have-a-backup` or restore the last backup (CLOUD_OPERATIONS §3) |

### 5.7 What must not happen

- No real data goes to any cloud service during Phase 3.1B (this review) or the 3.2a
  rehearsal.
- No migration is applied to the live Windows DB as part of the move. The source stays at
  its revision and is never written by the copy tool (opened read-only).
- No secret is exported from Windows. Credentials are re-entered.
