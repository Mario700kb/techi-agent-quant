# R5-H3-D — Post-push CI Validation Report

- **Date:** 2026-11-16 · **Branch:** `techi/development`
- **Pushed:** `db031636ee5eb1478c1777109af078e353d37bab`. One normal fast-forward
  (`342796b..db03163`): no force, rebase or amend; `main` untouched (`9acd48a`).
- **Pre-push checks (all passed):**
  - clean tree; local HEAD = `db03163…`; remote `342796b`;
  - exactly 1 commit ahead, a fast-forward;
  - 21 files, as reviewed;
  - in the commit, `BROKER_WRITES_LOCKED = True`, `MANUAL_DEMO_WRITES_ENABLED = False`,
    `AUTO_DEMO_WRITES_ENABLED = False`, `HOST_TOTP_ENROLMENT_ACTIVATED = False`.
- **After the push:** `origin/techi/development` = `db031636ee5eb1478c1777109af078e353d37bab`.
  The local branch is in sync.

## CI — run [43910753646](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43910753646): **success**

| Job | Result | Tests | vs. baseline `342796b` (run 43901262634) |
|---|---|---|---|
| Tests (ubuntu-latest, Python 3.11) | success | 1599 passed, 20 skipped | 1505 → 1599 (+94), skips unchanged |
| Tests (ubuntu-latest, Python 3.13) | success | 1599 passed, 20 skipped | 1505 → 1599 (+94), skips unchanged |
| **Tests (windows-latest, Python 3.13)** | **success** | **1567 passed, 52 skipped** | 1473 → 1567 (+94), skips unchanged: all 94 new tests ran on Windows |
| Lint, format, types, config | success | — | unchanged |
| Dashboard (typecheck, tests, build) | success | 87 passed | unchanged |

## Security — run [43910753360](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43910753360): **failure (1 job, known)**

| Job | Result |
|---|---|
| Supply-chain policy and waivers | success |
| Secret scan (gitleaks, full history) | success |
| Python dependency audit (isolated pip-audit) | success |
| Dashboard dependency audit | success |
| Migrations and API on PostgreSQL 18 | success |
| Container build and scan (Grype) | success |
| PostgreSQL candidate image report | success |
| Compose file-secret permissions (T-SEC-C02) | success |
| Real compose.yaml on native Linux | success |
| Cloud overlay behind an NPM-like edge | success |
| Release archive (build, scan, reload, verify) | success |
| **Caddy proxy image scan** (job 133451871839) | **failure**: `caddy:2.11.8-alpine@sha256:f6228111…`, **CVE-2026-4738**, zlib 1.3.2-r1 → 1.4-r0, Critical |

**Baseline comparison:** Security run 43901262576 on `342796b` failed on exactly the same single
job, and so did the runs on `73e8125` and `a6f7600`. **No new security failure.** G-7 stays
**open and blocking for deployment**; no waiver and no policy change.

## State after validation

- Trading: master lock on; manual and automated DEMO off; AI direct execution denied; no
  execution policy configured.
- Not done: no deployment, no broker write, no policy configuration, no ADR status change.
  H3-E has not started.
- Unresolved (from `H3_D_REVIEW.md`): H3D-8 per-origin gateway credentials (a precondition
  before any unlock), RR-2 … RR-9, RR-11, G-7. RR-10 (Windows CI) is **closed** by this run.

**Verdict:**
- the H3-D baseline `db03163` is **GO** as the development baseline;
- **H3-E:** CONDITIONAL GO per H3_D_REVIEW §7, waiting for the operator's approval;
- **deployment:** NO-GO.

This report is untracked and was not committed.
