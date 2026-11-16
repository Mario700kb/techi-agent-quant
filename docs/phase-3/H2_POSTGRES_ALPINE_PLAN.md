# R5-H2-F — PostgreSQL 18.7 Alpine: D-48 Amendment and Change Plan

- **Phase:** R5-H2 (plan only). **No image is pinned, no file other than this one is
  changed.** The Windows database is not touched: it is the dashboard's SQLite file, D-46/D-51.
- **Date:** 2026-11-16 · **Baseline:** `73e8125`
- **Operator decision (recorded here, from the R5-H approval):** the PostgreSQL server
  variant is **18.7 Alpine** (option P-A of `R5G_DEPLOYMENT_BLOCKERS_REPORT.md` §4.4; that
  report is untracked and local), not trixie.
- **Earliest pin date:** the candidate digest
  `postgres:18.7-alpine@sha256:b6972e1115a4ff8eba5d7f7d19184926d1e16d7d1136ae1e1a7ebf286da0f015`
  was pushed **2026-11-15T04:08Z** (R5-G §4.1), so under the 7-day rule (D-06) it is
  eligible **no earlier than 2026-11-22T04:08Z**. If the tag is re-pushed before then, the new
  digest starts its own clock. **Do not pin before 2026-11-22 and the renewed verification in
  §8.**

---

## 1. Draft D-48 amendment (for DECISIONS.md; not inserted)

> ### D-55 · Amends D-48 M0-D4: PostgreSQL 18.7 uses the Alpine variant
> - **Recorded (operator, 2026-11-16):** the server, backup and restore images use
>   `postgres:18.7-alpine` (Alpine 3.24, musl). This replaces the "`18.7-bookworm`" wording of
>   M0-D4 and the trixie recommendation of R5-B8. The major (18), the 7-day rule and the
>   digest pin are unchanged. **18.6-bookworm stays allowed only in throw-away CI/test
>   containers until the 18.7-alpine pin lands, and in that same change the CI moves to the
>   pinned 18.7-alpine digest.**
> - **Why:** with the 2026-11-16 Grype DB, `18.7-alpine` has **0 Critical / 0 High**;
>   `18.7-trixie` has 1 Critical (libxml2 CVE-2026-6653, Debian won't-fix) and `18.7-bookworm`
>   has 6. Alpine is the only candidate that passes `--fail-on critical` **without a waiver**.
>   No real PostgreSQL data exists yet, so switching costs nothing now (R5-G §4.2–4.4).
> - **Conditions:** (1) the pin date and verification in H2_POSTGRES_ALPINE_PLAN §8;
>   (2) the cluster is initialised with the **builtin** collation provider (§4); (3) postgres
>   UID/GID **70** in every file in §2; (4) `compose-linux`, `edge-linux` and the full
>   PostgreSQL test suite pass on the pinned digest; (5) `image-postgres-report` becomes a
>   **gate** on the pinned image.
> - **Consequences:** a later move to a glibc variant is a logical dump/restore (Verified for
>   trixie in R5-G §4.3), never an in-place data-directory switch.
> - `BROKER_WRITES_LOCKED: Final = True` is unchanged.

The number D-55 is the next free id (the last is D-54). The operator may choose another.

## 2. Affected files (exact references at `73e8125`)

### 2.1 UID 999 → 70 (seven places from R5-G §4.3, plus tests found here)

| File:line | Today | Change |
|---|---|---|
| `compose.yaml:53-54` | comment: entrypoint reads the secret as "UID 999" | "UID 70 (Alpine)" |
| `compose.yaml:176` | comment: "the image's own USER (postgres, UID 999)" | UID 70 |
| `deploy/README.md:40` | `techi_db_password_pg 0400 999:999` | `0400 70:70` |
| `deploy/techi_ops/preflight.py:12` | docstring "999 postgres" | 70 |
| `deploy/techi_ops/preflight.py:262` | `--pg-uid` default `999` | `70` |
| `docs/operations/local-docker.md:41-58` | `sudo chown 999:999 …`, UID 999 text | `70:70` |
| `tools/ci/compose-rehearsal.sh:49` | `sudo chown 999:999 "$TECHI_SECRETS_DIR/techi_db_password_pg"` | `70:70` |
| `tools/ci/edge-rehearsal.sh:77` | same | `70:70` |
| `tests/test_ci_security.py:32` | docstring mentions UID 999 | update text |
| `tests/test_preflight.py` | fixtures built for the 999 default (check every `pg_uid`) | 70 |

### 2.2 Image variant and version wording

| File:line | Today | Change |
|---|---|---|
| `compose.yaml:8`, `:11-13`, `:47` | `postgres:18.7-bookworm@sha256:<verified digest>` in comment and `:?` message | `postgres:18.7-alpine@sha256:…` |
| `docker/backup/Dockerfile:4` | "postgres:18.7-bookworm image" | alpine |
| `deploy/config/techi.env.example:20`, `:23` | `<postgres:18.7-...@sha256:digest>` | `postgres:18.7-alpine@sha256:<digest>` |
| `deploy/runbooks/deploy-dry-run.md:10` | "PostgreSQL 18.7 digest verified and pinned (B-OP-2)" | name the Alpine variant |
| `deploy/techi_ops/preflight.py:7`, `:98-99` | refuses 18.6 | also refuse non-alpine 18.x for the server (new check) |
| `.github/workflows/security.yml:29` | `TECHI_CI_POSTGRES_IMAGE: postgres:18.6-bookworm@…` (workflow env; scanned by the report step) | the pinned 18.7-alpine digest |
| `.github/workflows/security.yml:109` | `postgres` job service `image: postgres:18.6-bookworm@…` | pinned 18.7-alpine |
| `.github/workflows/security.yml:263` | `compose-linux` job `TECHI_POSTGRES_IMAGE: postgres:18.6-bookworm@…` | pinned 18.7-alpine *(added in the closeout, F-2)* |
| `.github/workflows/security.yml:281` | `edge-linux` job `TECHI_POSTGRES_IMAGE: postgres:18.6-bookworm@…` | pinned 18.7-alpine *(added in the closeout, F-2)* |
| `.github/workflows/security.yml:234-241` | `image-postgres-report` step, "report only until B-OP-2"; it scans `$TECHI_CI_POSTGRES_IMAGE` (`:240`) | becomes a `--fail-on critical` gate on the pinned image (a logic change, not a pin edit) |

**Complete PostgreSQL pin inventory at `73e8125`** (re-checked in the Git closeout, F-2): exactly
**four** literal digest pins exist, all in `.github/workflows/security.yml` (`:29`, `:109`, `:263`,
`:281`), all `postgres:18.6-bookworm@sha256:f1ea2a1a…c294c5`. `.github/workflows/ci.yml` has no
PostgreSQL reference. Every other place takes the image from `TECHI_POSTGRES_IMAGE`:
- `compose.yaml:47` (the server) and `:162` (the backup build argument);
- `tools/ci/compose-rehearsal.sh:24-30` and `tools/ci/edge-rehearsal.sh:30-36` (they require a
  digest);
- `deploy/techi_ops/preflight.py:92-99`.

The pin change must update **all four** lines in one commit.
`TestImagePinsHaveOneSource` does not catch a partial update: it allows one digest per tag, and
18.6 inside workflows. A missed `:263` or `:281` would therefore leave a rehearsal on 18.6
silently. A test requiring a single PostgreSQL tag across `security.yml` is proposed with the pin
change.
| `tests/test_ci_security.py:118`, `:146` | asserts `postgres:18.6-bookworm@sha256:` / `f1ea2a1a` | assert the pinned alpine digest |
| `tests/test_compose_linode.py:24`, `:186` | `postgres:18.6-bookworm@sha256:` | alpine |
| `tests/test_preflight.py:26`, `:96` | `postgres:18.7-trixie` example; 18.6 refusal | alpine example; keep the 18.6 refusal; add "non-alpine refused" |
| `tools/release/release.py:121` | "B-OP-2: PostgreSQL 18.7 is not pinned yet" | remove after pinning |
| `tests/test_release.py:136` | `--postgres-image postgres:18.7` (unpinned, expected refusal) | keep |
| `CLAUDE.md:174`, `AGENTS.md:45` | "until PostgreSQL 18.7 is verified" | name alpine; keep the 18.6 CI-only rule |
| `docs/operations/local-docker.md:9-16` | bookworm wording | alpine |
| `docs/operations/migration-rehearsal.md:6`, `:16`, `:30` | 18.6/18.7 wording | alpine |
| `docs/phase-3/DECISIONS.md` | D-48 M0-D4 | add D-55 (§1); do not edit D-48's text (traceability) |
| `tests/test_ci_security.py::TestImagePinsHaveOneSource` (H1) | one digest per tag; 18.6 only in CI paths | add: **one PostgreSQL tag** across `security.yml`, so that a partial pin update fails (F-2) |

`docs/adr/0015-local-security-foundation.md:514` (`PGDATA=/var/lib/postgresql/18/docker`)
stays valid **if** the Alpine image uses the same PGDATA. This is **Unverified** here and is
asserted in §8 step 4.

## 3. UID/GID 70 and volume permissions

| Item | Requirement |
|---|---|
| Server process | Alpine's entrypoint runs as root, then `su-exec postgres` (UID/GID 70). The `cap_add` set in `compose.yaml:70` (`CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID`) is still needed for the ownership fix-up. **Unverified** for Alpine: proved by `compose-linux` |
| Secret `techi_db_password_pg` | `70:70`, mode `0400`. The api/migrate/backup copy `techi_db_password` stays `10001:10001 0400` |
| Volume `pgdata` | **fresh named volume.** A volume initialised by a 999 image (only CI and throw-away stacks ever did that) is never reused. The preflight gets a check that the data directory owner is 70 when the volume exists |
| Backup/restore images | `FROM` the pinned alpine digest; `user: "10001:10001"` stays (`compose.yaml:178`), so the image's own `USER postgres` (70) is irrelevant at run time |
| Scripts | `docker/backup/backup.sh` and `restore.sh` are POSIX `sh` and use `sha256sum`, `sed`, `grep -E`, `date -u +…`, `printf`. All exist in Alpine's busybox (Verified by inspection in R5-G §4.3; runtime proof in `compose-linux`) |

## 4. Locale and collation

Alpine is musl-based. musl has no real locale collation, so a libc-provider cluster with
`en_US.utf8` sorts text in byte order, and its "collation version" is not meaningful.

**Recommendation:** initialise with PostgreSQL's **builtin provider** (available since PG 17):

```
POSTGRES_INITDB_ARGS: >-
  --auth-host=scram-sha-256 --auth-local=scram-sha-256
  --encoding=UTF8 --locale-provider=builtin --builtin-locale=C.UTF-8
```

- Collation is code-point order and independent of musl or glibc, so a later distro change
  cannot produce the "collation version mismatch" that R5-G reproduced for bookworm → trixie.
- `C.UTF-8` gives Unicode-aware case mapping (`upper`/`lower`) and code-point sorting.
- Nothing in the API is known to depend on linguistic ordering (R5-G §4.3). It is **not proven
  by tests**, so §8 adds a check.
- **Unverified:** that the official entrypoint passes these arguments through unchanged (it
  passes `POSTGRES_INITDB_ARGS` to `initdb`). It is proved by a test that reads
  `SELECT datlocprovider, datlocale FROM pg_database WHERE datname='techi'` → `b`, `C.UTF-8`.

## 5. Extensions

Verified: no migration runs `CREATE EXTENSION`. JSONB (`models.py:43`, `:75`) and partial
indexes (`models.py:490`) are core features. Alpine's image ships the contrib extensions. None
is needed now. `pg_stat_statements` would be a later, separate decision.

## 6. Backup, restore and schema migrations

| Item | Plan |
|---|---|
| Migrations | Alembic head `0004a`; `migrate` runs `db upgrade` as 10001 (`compose.yaml:77-101`). R5-G ran the whole round trip on 18.7-alpine: 518/518 tests passed (Verified there) |
| Backup | `pg_dump -Fc` by the **same major** client (alpine image) → age-sealed on the host (`deploy/techi_ops/backup.py`). `age` and the S3 client remain BLOCKED (D-06) |
| Restore | `restore.sh` restores only into a **new** database; the drill restores into `techi_restore` and verifies the audit anchor (`maq-api audit verify-config --anchor`) |
| Cross-variant restore | a dump from any 18.x variant restores into alpine (logical format). Add one CI step: dump from 18.6-bookworm (CI) → restore into 18.7-alpine → anchor verify |
| Windows → cloud import | `maq-api db copy` from the Windows SQLite file (D-37), at cutover only, from a **copy**, never the live file |

## 7. Container security (unchanged controls, re-proved on Alpine)

`no-new-privileges`, `cap_drop: [ALL]` with the five `cap_add` values, the internal `backend`
network, `mem_limit: 1024m`, `pids_limit: 200`, `shm_size: 256m`, file secrets only,
scram-sha-256 (`compose.yaml:46-76`). `T-SEC-C02` (compose file-secret modes) must pass with
`70:70`.

## 8. Pinning procedure (on or after 2026-11-22T04:08Z; not done)

1. `docker buildx imagetools inspect postgres:18.7-alpine`: the index digest must still be
   `b6972e11…0f015`. If not, record the new digest and **restart the 7-day clock**.
2. Release notes: 18.7 is the current 18.x minor, with no new security release since. Check the
   PostgreSQL security page, OSV and GitHub advisories on the day.
3. Grype v0.121.2 with a DB updated that day, on amd64 (and arm64 for local Macs):
   0 Critical required; record High/Medium.
4. Disposable container: `SHOW data_directory` = `/var/lib/postgresql/18/docker`;
   `id postgres` = `70`; the builtin-locale query in §4.
5. `MAQ_TEST_POSTGRES_URL` full suite (expect 518+ passed), `compose-rehearsal.sh` and
   `edge-rehearsal.sh` on native Linux with the pin.
6. One change touching every file in §2 (the one-source pin test enforces consistency).
7. CI green (CI + Security) on that commit **after** H1 has been pushed and is green itself.

## 9. Rollback

| When | Rollback |
|---|---|
| Before any real data | revert the pin commit; fresh volume; the CI image returns to 18.6-bookworm |
| After real data on alpine, if the variant must change | `pg_dump -Fc` → new cluster on the other variant (builtin locale keeps ordering identical) → `restore.sh` into a new DB → anchor verify → promote (`deploy/techi_ops/promote.py`). The old volume is kept read-only until the drill passes |
| Image regression on a later alpine digest | previous digest (N=3 kept, `deploy/runbooks/rollback.md`); a minor version is never downgraded on the same data directory |

## 10. D-06 eligibility summary

| Requirement | Status 2026-11-16 |
|---|---|
| Official image, digest-pinned | candidate known; **not pinned** |
| ≥ 7 days since the digest push | **not yet** (eligible 2026-11-22T04:08Z) |
| Advisories checked on the day | pending (§8 steps 2–3) |
| Grype gate passes without waiver | 0/0 on 2026-11-16 (R5-G); re-run on the day |
| Compatibility proven | 518/518 on disposable containers (R5-G); `compose-linux` with the pin not yet run |
