# R5-H3-A — Git and CI Review

- **Date:** 2026-11-16
- **Scope:** verify the baseline, review H1 (`73e8125`), push exactly that commit to
  `techi/development`, run GitHub CI on Ubuntu and Windows. Nothing else.
- **Not done (by design):** no new commit, no change to `main`, no other branch, no
  deployment, no Linode/NPM or on-premises action, no waiver, no change to any security gate
  or safety constant. The H2/H3 documents and earlier reports stay **untracked** and local.
- **Architecture note:** the operator moved the target from Linode to an on-premises server
  (H3 brief). That does not affect H3-A. It is handled in H3-B/H3-C.

## 1. Baseline (verified before the push)

| Item | Expected | Found |
|---|---|---|
| Branch | `techi/development` | `techi/development` |
| Local HEAD | `73e8125` | `73e81254f5d3b3d1ca155bb1f6131eb2554d3a6c` |
| Remote before push | `a6f7600` (R5-F) | `a6f760048c7d52aa9ade0254c44b2c7190ea2a9e` |
| Commits to push | 1 | `git log origin/techi/development..HEAD`: only `73e8125` |
| Tracked changes | none | none (`git status --short` shows untracked files only) |
| Untracked (left untouched, not pushed) | reports | `H1_REVIEW.md`, `R5F_CI_RECOVERY_REPORT.md`, `R5G_DEPLOYMENT_BLOCKERS_REPORT.md`, the six `H2_*.md`, and this file |

## 2. Review of H1 (`73e8125`)

`fix(security): reject age plugin identities and enforce image pin consistency`. 3 files,
+195 / −3:

| File | Change | Review |
|---|---|---|
| `deploy/techi_ops/backup.py` | new `check_identity_file()`. `decrypt` uses it and passes an **absolute** identity path to `age` | Correct and fail-closed. The function refuses `AGE-PLUGIN-*` (case-insensitive), passphrase-encrypted files (binary and armored age headers; `AGE_HEADER` is `bytes`, `backup.py:62`), group/other-writable files, non-UTF-8 content and any line that is not `AGE-SECRET-KEY-1…`. It detects SSH keys from the exact leading bytes, as age does. Contents are never echoed. The absolute path prevents `-i -` from becoming stdin. A file with a UTF-8 BOM is refused, which is safe, but an operator with such a file gets an error |
| `tests/test_backupctl.py` | +109 lines for the cases above | covers accept, refuse, the encrypted file and the absolute path |
| `tests/test_ci_security.py` | `TestImagePinsHaveOneSource` (3 tests) | the Caddy pin is identical in `compose.yaml` and the edge emulator; each PostgreSQL tag has one digest; 18.6 stays in CI paths. It prepares the D-55 Alpine pin change |

Gates unchanged by the commit: `git diff a6f7600 73e8125 -- .github security config
compose.yaml compose.linode.yaml packages` is **empty**. `BROKER_WRITES_LOCKED: Final = True`
(`packages/maq-core/src/maq_core/safety.py:46`) and `HOST_TOTP_ENROLMENT_ACTIVATED: Final =
False` (`packages/maq-api/src/maq_api/security/admin_cli.py:40`) are unchanged.

## 3. Pre-push checks (local, macOS, on `73e8125` plus untracked docs)

| Check | Result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 291 files already formatted |
| `uv run mypy` | no issues in 113 source files |
| `uv run pytest` | **1506 passed, 19 skipped** (93 s) |
| `gitleaks git --log-opts=a6f7600..73e8125 --redact` | 1 commit scanned, **no leaks** |
| IPv4 / private-key material in the diff | none |

## 4. Push

```
git push origin 73e81254f5d3b3d1ca155bb1f6131eb2554d3a6c:refs/heads/techi/development
   a6f7600..73e8125  -> techi/development     (fast-forward)
```

After the push, `origin/techi/development` = `73e8125` and the local branch is in sync. Branch
protection: `techi/development` is **unprotected** (no required status checks configured on
GitHub); the only ruleset is "Protect main (P6)". `main` was not touched.

## 5. GitHub CI on `73e8125`

**CI**, run [43887689329](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43887689329): **success**

| Job | Result |
|---|---|
| Lint, format, types, config | success |
| Tests (ubuntu-latest, Python 3.11) | success: 1505 passed, 20 skipped |
| Tests (ubuntu-latest, Python 3.13) | success: 1505 passed, 20 skipped |
| **Tests (windows-latest, Python 3.13)** | success: **1473 passed, 52 skipped** |
| Dashboard (typecheck, tests, build) | success: 87 tests |

**Security**, run [43887689643](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43887689643): **failure (1 job, known)**

| Job | Result |
|---|---|
| Supply-chain policy and waivers | success |
| Secret scan (gitleaks, full history) | success |
| Python dependency audit (isolated pip-audit) | success |
| Dashboard dependency audit | success |
| Migrations and API on PostgreSQL 18 | success |
| Container build and scan (Grype) | success |
| PostgreSQL candidate image report (report only until B-OP-2) | success |
| Compose file-secret permissions on native Linux (T-SEC-C02) | success |
| Real compose.yaml on native Linux (migrate, backup, restore, audit anchor) | success |
| Cloud overlay behind an NPM-like edge (R5-B9, T-PROXY-02) | success |
| Release archive (linux/amd64; build, scan, reload, verify) | success |
| **Caddy proxy image scan (Grype, fails on critical)** | **failure** |

The Caddy failure, from the job log: `caddy:2.11.8-alpine@sha256:f6228111…02bb9`, **zlib
1.3.2-r1 → fix 1.4-r0, CVE-2026-4738, Critical**; 0 waivers; exit 2. The other findings are
Medium (busybox CVE-2025-60876).

**Not a regression:** the previous Security run on `a6f7600`
([43857747429](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43857747429)) failed
on exactly the same single job. This is the documented blocker **G-7** (R5-G §3). The
operator has forbidden both a derived image and a waiver; the recommended path is option C:
wait for the upstream Alpine/Caddy rebuild, apply the 7-day rule, then bump both pins together.

Local (1506 passed + 19 skipped) and Ubuntu CI (1505 + 20) both collect **1525** tests. One
test that passes locally is skipped in CI, through an environment-dependent skip; which test it
is was not identified. Windows skips 52 tests through the POSIX-only markers
(`tests/markers.py`).

## 6. GO / NO-GO for H3-A

| Criterion | Status |
|---|---|
| Exact commit and clean scope confirmed | **PASS** |
| Pushed only to `techi/development`, fast-forward | **PASS** |
| CI on Ubuntu (3.11, 3.13) and Windows (3.13) | **PASS** |
| Security workflow | **PASS except the pre-existing G-7 Caddy gate**; no new failure, no waiver |

**Verdict: H3-A GO**, under one explicit condition. The operator must confirm that the known
`image-caddy` failure (G-7) does not count as a "required check failure" that blocks H3-B.
H3-B is documentation only and does not depend on Caddy. If the operator instead treats every
Security job as required, the verdict is **NO-GO until the upstream Caddy rebuild** (date unknown).

What H3-A does **not** change: staging and production remain **NO-GO** (H2_FINAL_REVIEW §1).
The Linode target is deferred by the operator; the on-premises design starts in H3-B/H3-C.

## 7. Stop

H3-A is complete. **H3-B waits for the operator's review and explicit approval.**
