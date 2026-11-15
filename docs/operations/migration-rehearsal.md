# SQLite → PostgreSQL migration rehearsal (T-MIG-05) and the deployment / rollback runbook

Audience: the operator running the **controlled rehearsal**. Status: **procedure prepared,
not executed on real data.** It may run only after the operator authorizes it and the
preconditions in §1 hold. The 3.2a tooling was tested with synthetic data only
(`packages/maq-api/tests/test_db_copy.py`; SQLite and PostgreSQL 18.6 targets).

Design: D-37 (copy at the same revision), [CLOUD_DATABASE_MIGRATION](../phase-3/CLOUD_DATABASE_MIGRATION.md),
ADR-0015 §14. Tool: `maq-api db copy` (`packages/maq-api/src/maq_api/db/copy.py`).

## 1. Preconditions (all required)

| # | Precondition | Evidence to record |
|---|---|---|
| P-1 | Operator authorization for the rehearsal (separate from 3.2a M1–M8) | DECISIONS entry |
| P-2 | PostgreSQL **18.7** image digest verified (release notes, digest, ≥ 7 days: on/after 2026-11-19) and pinned in `TECHI_POSTGRES_IMAGE` | digest + date |
| P-3 | Container scan gate passing in CI (B-OP-1 resolved locally by D-49; the CI run is still required) | CI run id |
| P-4 | A **private copy** of the P4 backup (`p4-20261114T233202Z`, SHA-256 `de913c8c…f3960f`, D-46) transferred off the Windows host. The Windows source DB and its backup are **never** modified or opened in place | SHA-256 of the copy = D-46 value |
| P-5 | The rehearsal target is a **new, empty** database used for nothing else | `\dt` shows no tables |
| P-6 | `BROKER_WRITES_LOCKED = True`; no gateway write path; no paid inference | `maq doctor`, test run |

## 2. Rehearsal procedure

```bash
# 0. Work only on a copy, in a private directory (never on the Windows host's file).
install -d -m 0700 ~/techi-rehearsal && cd ~/techi-rehearsal
shasum -a 256 p4-copy.db            # must equal the D-46 backup hash
ls -l p4-copy.db-wal 2>/dev/null    # D-46 recorded an empty WAL companion; a non-empty one is refused

# 1. Inspect only (no target touched).
uv run maq-api db copy --source sqlite:///$PWD/p4-copy.db --target <empty-target-url> --dry-run \
    --report dry-run.json

# 2. Copy at the SOURCE revision (0003), validate, then upgrade the target to head.
uv run maq-api db copy --source sqlite:///$PWD/p4-copy.db --target <empty-target-url> \
    --upgrade-target --report copy.json
echo "exit=$?"                       # 0 = every table matched; 1 = a mismatch; 2 = refused
```

The tool itself guarantees, and the report records:
- the original file's SHA-256 before and after (`source_unchanged`); only a private working copy
  is opened;
- `PRAGMA integrity_check = ok` and zero FK violations on the working copy;
- the target was empty and is migrated to the source revision before any row is inserted;
- per-table row counts and a SHA-256 over every row match between source and target;
- the `config_audit_events` hash chain verifies on the target (absent at 0003);
- sequences continue after the copied ids (PostgreSQL).

## 3. Acceptance (record in the rehearsal report)

- [ ] `copy.json` → `"ok": true`; every table `"match": true`; `source_unchanged: true`.
- [ ] D-46 census reproduced on the target: 3 analysis runs, all `simulated = true`; provenance
      unchanged; no row counted as real AI.
- [ ] `maq-api db current` on the target = head (0004); `operators`/`credentials` empty.
- [ ] The api starts against the target with `MAQ_API_AUTO_MIGRATE=0` and serves the same
      run/signal views (spot-check 3 runs and the events page).
- [ ] The rehearsal data is destroyed afterwards (`docker compose down -v`, delete the copy),
      and the deletion is recorded.

## 4. Deployment runbook (local, for the rehearsal stack)

1. Preconditions §1. `git status` clean on the reviewed commit; CI green on that commit.
2. `docker compose build` (records `MAQ_BUILD_COMMIT`), `tools/ci/check_image.py techi-api:local`.
3. Secrets per [local-docker.md](local-docker.md) §2; KEK recovery file exported and stored offline.
4. `docker compose up -d postgres` → restore or copy data (§2) → `docker compose up -d migrate`
   (exit 0) → `admin create` → `docker compose up -d` → enrol TOTP from the host.
5. Smoke: `/api/v1/livez`, sign-in, overview, events, analysis-run detail; `maq-api secrets status`.

## 5. Rollback runbook

| Change | Rollback | Data impact |
|---|---|---|
| Code milestone (M1–M8) | revert that milestone's change set (ADR-0015 §17); rolling back M2 re-opens B7 and must be accepted explicitly | none |
| Dependency (cryptography / argon2-cffi) | restore `pyproject.toml` + `uv.lock` together; the hook regenerates the requirements files | none |
| Migration 0004 | `maq-api` downgrade to 0003 **only with a backup** (data-bearing: TOTP secrets, audit chain); operators re-enrol after a later upgrade | operator accounts and audit lost unless restored |
| Rehearsal copy | `docker compose down -v` on the rehearsal stack; the Windows source is untouched by construction | none on the source |
| Local stack | `docker compose --profile backup down -v` | local volumes deleted |
| KEK rotation | until `retire-kek`, point `MAQ_API_KEK_FILE` back to the old version (rows were re-encrypted in one transaction; a failed rotation already rolled back) | none |

Nothing in this runbook touches Linode, the Windows MT5 gateway or a broker.
