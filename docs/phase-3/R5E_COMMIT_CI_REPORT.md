# R5-E — Controlled commit and CI verification (2026-11-16)

This file is **not committed** (the mission authorized one commit). No Linode, NPM, real-data,
broker, paid-AI, waiver, `main` or merge action was taken. `BROKER_WRITES_LOCKED: Final = True`;
`HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`.

## 1. Commit and push

| | |
|---|---|
| Commit | **`af1ca3b4638f36ed494083d41fd2e3a0fca934bf`** `feat(r5): prepare Linode deployment and harden security` |
| Parent | `26f8cdc` (the expected baseline); one commit, no amend, no rewrite |
| Content | 68 files (18 modified, 50 added); 7052 insertions, 30 deletions |
| Pushed | `origin techi/development`, fast-forward `26f8cdc..af1ca3b`, no force; remote verified unchanged before the push |
| Not pushed | `main`, tags, any other branch; no pull request or merge |

Pre-commit checks (all passed): repository/branch/HEAD; 42 status entries (18 M + 24 new paths,
50 files) and nothing else; 0 globally routable IPv4 literals in all added lines; no personal
data, host name or key material; no artifact (`.db`, `.tar`, dumps, keys, caches); deps and
lockfiles unchanged; the only removed line in CI/policy code is `yaml.safe_load` → the
`SafeLoader`-based `load_compose`; lock constants as above. Local: 1462 passed, 18 skipped;
ruff, format, mypy strict (113), CI policy 0, gitleaks (tree + history) clean; compose 19,
lockdown 84, retention 17, TOTP/proxy 55 passed.

**Missed by those checks:** `deploy/env/techi.env.example` is ignored by `.gitignore:24 env/` (a
virtualenv rule). `git ls-files --others --exclude-standard` therefore never listed it and it is
**not in the commit**. CI found it (§3).

## 2. Runs for `af1ca3b`

- CI: <https://github.com/Mario700kb/techi-agent-quant/actions/runs/43854109088> — **failure**
- Security: <https://github.com/Mario700kb/techi-agent-quant/actions/runs/43854108942> — **failure** (Caddy only)

| Workflow | Job | Result |
|---|---|---|
| CI | Lint, format, types, config | ✅ success |
| CI | Dashboard (typecheck, tests, build) | ✅ success |
| CI | Tests (ubuntu-latest, Python 3.11) | ❌ 3 failed, 1459 passed, 17 skipped (coverage 78.70 %) |
| CI | Tests (ubuntu-latest, Python 3.13) | ❌ 3 failed, 1459 passed, 17 skipped (coverage 78.70 %) |
| CI | Tests (windows-latest, Python 3.13) | ❌ 7 failed, 1425 passed, 47 skipped (coverage 79.01 %) |
| Security | Supply-chain policy and waivers | ✅ |
| Security | Secret scan (gitleaks, full history) | ✅ |
| Security | Python dependency audit (pip-audit) | ✅ |
| Security | Dashboard dependency audit | ✅ |
| Security | Migrations and API on PostgreSQL 18 | ✅ |
| Security | Container build and scan (Grype) | ✅ |
| Security | PostgreSQL candidate image report | ✅ (report only) |
| Security | Compose file-secret permissions (T-SEC-C02) | ✅ |
| Security | Real compose.yaml on native Linux | ✅ |
| Security | **Cloud overlay behind an NPM-like edge (edge-linux)** | ✅ `EDGE REHEARSAL: PASS` on native Linux, incl. step 6 (risk reproduced on the emulation) |
| Security | **Release archive (release-artifact)** | ✅ linux/amd64; Grype on the same image: 0 Critical, 61 High; reloaded from the archive and verified; image policy 0 violations; unsigned (CI) |
| Security | Caddy proxy image scan | ❌ **expected**: CVE-2026-4738 (zlib 1.3.2-r1 → 1.4-r0), still visible, not bypassed |

No job was skipped. Skipped *tests* inside the jobs are the platform/PG/age markers.

## 3. Failures and root causes

| # | Test(s) | Platforms | Root cause | Kind |
|---|---|---|---|---|
| F1 | `test_deploy_kit.py::test_env_template_lists_every_variable_and_fails_the_preflight_as_is`, `::test_overlay_variables_are_in_the_template` | all | `deploy/env/techi.env.example` not committed (`.gitignore` `env/`) | packaging defect |
| F2 | `test_readiness.py::TestStartup::test_api_refuses_to_start_when_the_database_is_unavailable` | all | the CI test jobs run `uv sync` without the `postgres` extra: `psycopg` is absent | test environment assumption |
| F2b | (passing, but for the wrong reason) `test_unavailable_database_is_reported_quickly_and_without_secrets`, `test_cli_with_unreachable_postgres` | Linux/Windows CI | without `psycopg` they report `unavailable: ModuleNotFoundError`, which the loose assertion accepts | weak assertion |
| F3 | `test_backupctl.py::TestVerifyAndDecrypt::test_verify_and_decrypt_round_trip`, `::test_wrong_identity_fails`, `TestR5DHardening::test_decrypt_requires_tmpfs_unless_disk_is_accepted`, `::test_staging_check` | Windows | the tmpfs check reads a Linux mount table; with Windows paths nothing matches, so the plaintext guard refuses (fail closed, as designed for a Linux host tool) | test portability |

## 4. Verdicts

- **Windows compatibility: FAIL (partial).** Collection now works on Windows (the P1-1 import
  error is gone) and 1425 tests pass. 4 failures are Windows-specific (F3), 3 are shared with
  Linux (F1, F2).
- **Linux: FAIL** (F1, F2 only).
- **Release artifact: PASS** — the archive path, the same-image scan, the reload and the image
  policy are verified on GitHub for linux/amd64. Signing is not exercised in CI (no key).
- **Edge rehearsal: PASS on native Linux** (emulation, not NPM).
- **Security workflow:** all gates green except the known Caddy CVE.

## 5. Proposed fixes (not applied; need approval for a second commit)

1. **F1:** move the template to `deploy/config/techi.env.example` (keep the `env/` ignore rule,
   it protects virtualenvs) and update its references; add `git status --ignored` of the R5
   paths to the pre-commit checklist.
2. **F2/F2b:** `pytest.importorskip("psycopg")` in the three tests that need the driver (they
   then run in the `Migrations and API on PostgreSQL 18` job, which installs the extra), and
   make their assertions exact (`unavailable: OperationalError`), so a missing driver can never
   pass as "database unavailable".
3. **F3:** the tmpfs guard stays Linux semantics. On non-POSIX the round-trip and
   wrong-identity tests pass `allow_disk=True` explicitly; the two tmpfs-enforcement tests
   become `posix_only` (they run on both Linux jobs).
4. Commit `fix(r5): …` and push to `techi/development`, then re-verify both workflows.

## 6. Remaining security blockers (unchanged by R5-E)

Caddy CVE (local/CI only); NPM not pinned or scanned and its X-Real-IP trust; host TOTP
enrolment not activated (ADR-0015 amendment); PostgreSQL 18.7 not pinned (eligible
2026-11-19/22); `age` and an S3 client not approved; VM at 1 GB; B-REH-1, B-REV-1, B-ADR-1.

## 7. GO / NO-GO

| Next step | Verdict |
|---|---|
| Fix commit for F1–F3 (local, then push to `techi/development`) | **GO once approved** |
| Treat `af1ca3b` as a green baseline | **NO-GO** (CI tests red) |
| Phase 3.2b | **NO-GO** |
| Production deployment | **NO-GO** |
