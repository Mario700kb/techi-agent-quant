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
| P-3 | Container scan gate passing in CI | **Met on `669869b`:** Security run [43711666099](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666099) (0 Critical, 0 waivers; [D-50](../phase-3/DECISIONS.md#d-50)). Re-run on the commit that is rehearsed |
| P-4 | A **private copy** of the P4 backup (`p4-20261114T233202Z`, SHA-256 `de913c8c…f3960f`, D-46) transferred off the Windows host. The Windows source DB and its backup are **never** modified or opened in place | SHA-256 of the copy = D-46 value |
| P-5 | The rehearsal target is a **new, empty** database used for nothing else | `\dt` shows no tables |
| P-6 | `BROKER_WRITES_LOCKED = True`; no gateway write path; no paid inference | `maq doctor`, test run |
| P-7 | The Windows dashboard was **not** started with 3.2a code before P-4 was transferred (`Start-TechiDashboard.ps1` runs `db upgrade`, which would move the source from 0003 to 0004) | `alembic_revision` in the D-46 manifest = `0003` |

## 1a. R5 preparation (2026-11-16, synthetic data only)

Nothing here opened, copied or migrated the real Windows database. The Windows SQLite file
remains the **authoritative historical source** until the approved 3.3 cutover; the cloud
PostgreSQL holds only disposable staging data until then.

- **Failure modes now covered by tests** (`test_db_copy.py::TestRehearsalFailureModes`,
  SQLite and PostgreSQL 18.6 throw-away): a failure in the middle of the copy commits **no
  row** (one transaction) and the half-prepared target is then refused as "not empty", so a
  failed run is repeated only on a newly created database; a source that changes while it is
  copied makes the report `ok: false`; unknown tables and a source without an Alembic revision
  are refused; an empty `-wal` companion is accepted and left untouched; a target that already
  carries a revision is refused; an existing `--report` file is refused **before** anything is
  copied.
- **WAL preflight for P-4:** the copy refuses a non-empty `-wal`. The live Windows DB runs in
  WAL mode with a non-empty `-wal`, which is why P4 is a backup-API copy. Before the rehearsal,
  check on the private copy only: `ls -l p4-copy.db-wal` (absent or 0 bytes). If the copy has a
  non-empty `-wal`, checkpoint **a second copy** (`sqlite3 copy2.db "PRAGMA
  wal_checkpoint(TRUNCATE)"`) and rehearse from that; never touch the Windows original.
- Head is now **`0004a`** (audit triggers): acceptance below means `0004a`.

## 2. Rehearsal procedure

```bash
# 0. Work only on a copy, in a private directory (never on the Windows host's file).
install -d -m 0700 ~/techi-rehearsal && cd ~/techi-rehearsal
shasum -a 256 p4-copy.db            # must equal the D-46 backup hash
ls -l p4-copy.db-wal p4-copy.db-journal 2>/dev/null   # none expected (see "WAL" below)

# The target URL carries the database password: pass it through the environment, never as an
# argument (argv is visible to every local user in `ps` and lands in shell history).
read -rs MAQ_DB_COPY_TARGET_URL && export MAQ_DB_COPY_TARGET_URL   # paste, Enter (not echoed)

# 1. Inspect only (no target touched).
uv run maq-api db copy --source sqlite:///$PWD/p4-copy.db --dry-run --report dry-run.json

# 2. Copy at the SOURCE revision (0003), validate, then upgrade the target to head.
uv run maq-api db copy --source sqlite:///$PWD/p4-copy.db --upgrade-target --report copy.json
echo "exit=$?"                       # 0 = every table matched; 1 = a mismatch; 2 = refused
unset MAQ_DB_COPY_TARGET_URL
```

**WAL and journal companions.** The P4 backup was made with the SQLite online-backup API and
converted to `journal_mode=DELETE`, so it is one self-contained file (D-46). **Never** transfer
or copy the live `techi_dashboard.db` on its own: committed rows can still be in
`techi_dashboard.db-wal`, and a copy without that file silently loses them. The tool cannot
detect a WAL file that was left behind on another machine. It refuses a non-empty `-wal`
or `-journal` that sits next to the source. If a new backup is needed, repeat the
[P4 procedure](phase-3-2a-windows-prerequisites.md#p4--consistent-sqlite-backup-and-read-only-census)
on Windows. Do not use `immutable=1` or a file copy.

**After a failed run (exit 1 or 2 once the target was touched).** The schema is created before
the rows are copied, and the data copy is one transaction. A failed run can therefore leave the
target non-empty (tables, maybe no rows), and the tool will refuse to reuse it. That is by
design. Recover by **dropping and re-creating the rehearsal target database** (or
`docker compose down -v` for a throw-away stack), then start again from step 1. Never delete
tables by hand to "make it empty". The source copy is never modified, so no source recovery is
needed: re-check its SHA-256 against D-46.

**Not covered by the tool's report:** that the credential rows decrypt on the target. At 0003
there are none. For a later copy at head, run `maq-api secrets status` against the target with
the KEK version the rows reference.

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
- [ ] `maq-api db current` on the target = head (`0004a`); `operators`/`credentials` empty.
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
| Migration 0004 | **There is no `maq-api db downgrade` command in 3.2a** (the `--i-have-a-backup` rule is planned, T-DB-04). Roll back by restoring the pre-upgrade backup into a fresh database. Running `alembic downgrade` by hand is data-destroying (TOTP secrets, audit chain) and is not a supported path | operator accounts and audit lost unless restored |
| Rehearsal copy | `docker compose down -v` on the rehearsal stack; the Windows source is untouched by construction | none on the source |
| Local stack | `docker compose --profile backup down -v` | local volumes deleted |
| KEK rotation | **Failed** rotation: nothing to do, the transaction rolled back and the old KEK is still authoritative. **Committed** rotation: do **not** point `MAQ_API_KEK_FILE` back at `_v1`. The api loads only the named version and *older* siblings, so every re-encrypted (v2) row would become `credential_key_missing` and TOTP sign-in would fail (503). Keep v2 current with both files present. A true rollback means restoring the pre-rotation database backup *and* pointing at v1. Never `retire-kek` until `secrets status` is clean on v2 | none if v2 is kept; DB restore otherwise |

Nothing in this runbook touches Linode, the Windows MT5 gateway or a broker.
