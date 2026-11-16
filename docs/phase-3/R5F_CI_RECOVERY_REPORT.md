# R5-F — Controlled CI recovery (2026-11-16)

> **Historical record (2026-11-16).** "Not committed" below describes the state at the time of
> writing; this report was committed in the Git closeout. The Linode-era blockers in §7 (VM
> size, NPM, Phase 3.2b) are superseded by the on-premises, LAN-only target (ADR-0017
> Revision 1, `H3_C_REVIEW.md`). The Caddy gate (G-7) and the other security blockers remain
> **open**. The CI evidence for `a6f7600` is unchanged.

This file is **not committed** (the mission authorized one corrective commit). No Linode, NPM,
real-data, broker, trading, paid-AI, waiver, `main` or merge action.

## 1. Commits

| | SHA | |
|---|---|---|
| Baseline | `af1ca3b4638f36ed494083d41fd2e3a0fca934bf` | `feat(r5): prepare Linode deployment and harden security` |
| Corrective | **`a6f760048c7d52aa9ade0254c44b2c7190ea2a9e`** | `fix(r5): repair CI packaging and cross-platform tests` |

Pushed to `origin techi/development` only, fast-forward `af1ca3b..a6f7600`, no force; the
remote was verified at `af1ca3b` before the push. No amend, no history rewrite.

**Files (11):** `deploy/config/techi.env.example` (new location), `deploy/README.md`,
`deploy/techi_ops/common.py`, `packages/maq-api/src/maq_api/readiness.py`,
`packages/maq-api/tests/test_readiness.py`, `tests/test_backupctl.py`,
`tests/test_deploy_kit.py`, `tools/ci/check_commit_hygiene.py` (new),
`docs/phase-3/{IMAGE_SECURITY_R5B8,R5B_SPRINT_REPORT}.md` (path references),
`docs/phase-3/R5E_COMMIT_CI_REPORT.md` (now committed). `.gitignore` unchanged.

## 2. Root causes and resolutions

| | Root cause | Resolution | Proof |
|---|---|---|---|
| **F1** | `deploy/env/techi.env.example` matched `.gitignore` `env/` (virtualenv rule), so it was never committed; `--exclude-standard` hides ignored files | moved to `deploy/config/` (placeholders only, tracked); `test_required_kit_file_exists_and_is_not_gitignored` (25 kit files, `git check-ignore --no-index`); `test_template_holds_placeholders_only`; `tools/ci/check_commit_hygiene.py` (ignored kit files; staged artifacts; public IPv4) | `git ls-files deploy/config`; hygiene `--staged`: 0 problems |
| **F2** | CI test jobs run `uv sync` without the `postgres` extra: one test failed, two passed for the wrong reason (`unavailable: ModuleNotFoundError`) | `psycopg_driver` fixture: skip with a reason where the driver is absent, **fail** when `MAQ_TEST_POSTGRES_URL` is set (PostgreSQL job); exact assertion `unavailable: OperationalError`; readiness reports `driver_missing` for an `ImportError` (start-up still raises: fail closed); regression test runs everywhere. psycopg was **not** added to the dev group (that would change `uv.lock`) | local run without psycopg: 1486 passed, 22 skipped; PG job with the driver missing → error, not skip |
| **F3** | `on_tmpfs` compared path strings with `/`; with Windows paths nothing matched, so the guard refused (fail closed) | mount points compared by path component (`Path.is_relative_to`): Linux semantics unchanged, unknown/unreadable table still refuses, **no fallback to disk**; tests use mount tables built from the test's tmp root; new Linux-only test with the real `/proc/mounts` and `/dev/shm` | Linux container: `/dev/shm` → tmpfs, overlay → refused, tmpfs → decrypted; CI below |

## 3. Local results (macOS arm64, before the commit)

| Check | Result |
|---|---|
| full pytest | **1489 passed, 19 skipped** |
| full pytest with psycopg blocked (= CI test jobs) | 1486 passed, 22 skipped |
| collection with POSIX uid functions removed | 1508 collected, 0 errors |
| `packages/maq-api` on throw-away PostgreSQL 18.6 | **518 passed, 0 skipped** |
| ruff / format / mypy strict / CI policy | clean / 291 / 113 files / 0 violations |
| gitleaks (tree + history) | no leaks |
| compose 19 · retention 17 (+1 Linux-only skip) · lockdown 84 · TOTP/proxy 55 · kit 35 | all passed |

## 4. GitHub Actions for `a6f7600`

- CI: <https://github.com/Mario700kb/techi-agent-quant/actions/runs/43857747412> — **success**
- Security: <https://github.com/Mario700kb/techi-agent-quant/actions/runs/43857747429> — **failure: Caddy only**

| Required check | Result | Detail |
|---|---|---|
| Ubuntu Python 3.11 | ✅ PASS | 1488 passed, 20 skipped, coverage 78.60 % |
| Ubuntu Python 3.13 | ✅ PASS | 1488 passed, 20 skipped, coverage 78.60 % |
| **Windows Python 3.13** | ✅ **PASS** | 1457 passed, 51 skipped, coverage 78.91 % |
| Lint, format, types, config | ✅ PASS | |
| Dashboard (typecheck, tests, build) | ✅ PASS | |
| PostgreSQL integration (Migrations and API on PostgreSQL 18) | ✅ PASS | 518 passed, **0 skipped** (driver tests ran) |
| edge-linux | ✅ PASS | `EDGE REHEARSAL: PASS`, step 6 risk reproduced on the emulation |
| release-artifact (linux/amd64) | ✅ PASS | Grype on the same image: 0 Critical, 61 High; reloaded; image policy 0 violations; unsigned (CI) |
| Secret scan (gitleaks, full history) | ✅ PASS | |
| Python dependency audit / Dashboard dependency audit | ✅ PASS | |
| Container build and scan (api image) | ✅ PASS | |
| Supply-chain policy and waivers | ✅ PASS | |
| Real compose.yaml on native Linux · T-SEC-C02 · PostgreSQL candidate report | ✅ PASS | |
| **Caddy proxy image scan** | ❌ **unresolved gate** | CVE-2026-4738 (zlib 1.3.2-r1, fixed 1.4-r0); not waived, not bypassed. **The Security workflow is therefore not PASS.** |

## 5. Skipped tests

**Ubuntu 3.13 (20):**
- 6 Windows process-tree behaviour;
- 9 need `MAQ_TEST_POSTGRES_URL`, and 3 need `psycopg`; all 12 ran in the PG job;
- 1 real `age` (BLOCKED, D-06);
- 1 live MT5.

The real-tmpfs tests (`/dev/shm`) and the shell tests **ran** on Linux.

**Windows 3.13 (51):**
- 12 merged-Compose tests (Linux target);
- 16 POSIX file-mode tests;
- 2 real tmpfs;
- 6 other POSIX semantics (process group, shell, PATH, Git Bash);
- 1 `ssh-keygen -Y`;
- 1 W-5 host check;
- the same 12 PG/psycopg tests, plus `age` and MT5.

On Windows, backup integrity, retention, encryption-structure and tmpfs-refusal logic now run, via portable mount tables.

**PG job:** 0 skipped.

## 6. Locks

- `BROKER_WRITES_LOCKED: Final = True` (`packages/maq-core/src/maq_core/safety.py:46`)
- `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` (`packages/maq-api/src/maq_api/security/admin_cli.py:40`)

## 7. Remaining production blockers

1. Caddy CVE gate (local/CI image).
2. NPM not pinned/scanned; its X-Real-IP trust (per-IP limits evadable).
3. Host TOTP enrolment not activated (ADR-0015 amendment).
4. PostgreSQL 18.7 not pinned (eligible 2026-11-19 / 22).
5. `age` and an S3 client not approved; drills not run.
6. VM at 1 GB.
7. B-REH-1, B-REV-1, B-ADR-1, and the 3.2b approval.

## 8. GO / NO-GO

| Decision | Verdict |
|---|---|
| `a6f7600` as the development baseline | **GO** — all required CI checks green, incl. Windows; Security green except the known, unwaived Caddy gate |
| Phase 3.2b | **NO-GO** (§7) |
| Production deployment | **NO-GO** |
