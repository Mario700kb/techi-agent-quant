# Phase 3.1B — Final Closure Report

- Date: 2026-11-15
- Branch: `techi/development`, HEAD `edc9d9c` (local; `origin/techi/development` is at `e5c49dc`).
  All Phase 3.1B documents are **uncommitted** working-tree changes.
- Scope: documentation, evidence reconciliation and readiness review only. No application code,
  dependency, lockfile, database, gateway, GitHub rule or cloud resource was changed by this
  report.
- This report adds to the earlier Phase 3.1B records and does not replace them
  (CLOUD_ARCHITECTURE, DECISIONS D-26 … D-47, PHASE_3_REVISED_ROADMAP, ADR-0014).

---

## 1. Scope and architecture decisions

- **Direction:** cloud-first. One Akamai Linode VM (Frankfurt) running Docker Compose with
  proxy, api, postgres and one-shot migrate/backup containers. MT5 stays on Windows behind
  WireGuard. AI goes through official metered APIs. Recorded in **ADR-0014 — Accepted**
  (architecture only, not implementation).
- **Operator decisions approved:**
  - OD-2: Frankfurt, with a blocking Binance reachability gate.
  - OD-4: public HTTPS + auth + mandatory TOTP + IP restrictions.
  - OD-5: protected host-file KEK.
  - OD-6: encrypted off-site backups plus Linode VM snapshots.
  - OD-7: email alerts.
  - P3: dependencies and CI tools.
- **Unchanged:**
  - **ADR-0013 remains *Proposed*** (REVISE recommended; due before 3.4).
  - `BROKER_WRITES_LOCKED = True`.
  - DEMO-only, read-only MT5.
  - Read-only Binance keys.
  - Operator-confirmed paid analysis with no retries.
- **Superseded but kept traceable:**
  - D-19 (Windows single host) as the production target.
  - The keyring KEK (D-05).
  - The 3.1B "Linode Backups off" recommendation (overridden by OD-6; kept in D-38).

## 2. P1–P7 evidence matrix

| # | Prerequisite | Status | Evidence | Limitation |
|---|---|---|---|---|
| P1 | ADR-0014 Accepted | **PASS** | `docs/adr/0014-cloud-first-deployment.md` status *Accepted*, with the operator approval record; ADR index consistent | acceptance ≠ implementation authorization |
| P2 | Cloud architecture decisions recorded | **PASS** | DECISIONS approval table; D-27, D-31, D-36, D-38, D-43, D-44 | OD-1, OD-3, OD-8–OD-12 are due in later phases |
| P3 | Dependency and CI tool approval | **PASS** (2026-11-15) | D-45; DEPENDENCY_REVIEW_3_2A: `cryptography`, `argon2-cffi`, `pip-audit`, the `gitleaks` binary, Grype via `anchore/scan-action`, Docker Buildx, the official `postgres` image | before installation: exact versions, SHA pins, image digests, checksums, advisory/compatibility/7-day release-age checks. **Trivy not approved; `keyring` excluded** |
| P4 | Windows SQLite backup + census | **PASS** (operator-reported 2026-11-14) | §3 | evidence supplied by the operator; not independently inspected on the Windows host |
| P5 | Phase 3.2a is local-only | **PASS** | roadmap §1 row 3.2a; provisioning is a separate 3.2b approval | — |
| P6 | GitHub ruleset on `main` | **PASS** (2026-11-15) | ruleset 27285875 read back via the GitHub API (active, `refs/heads/main` only, PR + 5 checks, no deletion/force-push, bypass `[]`) | **effective enforcement on this private repository not yet verified by a real protected-branch operation** |
| P7 | Windows CLI and timeout checks | **PASS** (operator-reported 2026-11-14) | §4 | evidence collection only; the CLI process-management fix and its regression tests remain 3.2a work |

## 3. Windows backup and provenance summary (P4, operator-reported)

| Item | Value |
|---|---|
| Windows project | `C:\TECHI-Agent-Quant` |
| Source database | `C:\TECHI-Agent-Quant\logs\techi_dashboard.db` (had `-wal`/`-shm` companions) |
| Source SHA-256, before and after the backup | `8d150dfb9218e5450c3093c17f74edaa45426d71e5ed5ebb63032972d9737aaf` (unchanged) |
| Backup | `%USERPROFILE%\techi-backups\p4-20261114T233202Z\techi_dashboard.backup.db` |
| Backup SHA-256 / size | `de913c8c45e7005c2913c6505f93df51e14e1eb3fabf2c07e0a13c2291f3960f` / 2,834,432 bytes |
| Integrity / FK violations | `ok` / 0 |
| Alembic revision | `0003`, equal to the code head (Windows migration files 0001–0003), so a restart applied no migration |

**Census (row counts):**

| Table | Rows | Table | Rows |
|---|---:|---|---:|
| agent_outputs | 0 | market_snapshots | 17,328 |
| agents | 5 | paper_equity_points | 0 |
| alembic_version | 1 | paper_fills | 0 |
| analysis_requests | 3 | paper_orders | 0 |
| analysis_runs | 3 | risk_evaluations | 0 |
| broker_status | 5 | signals | 0 |
| dashboard_settings | 1 | system_events | 17 |
| fusion_decisions | 0 | | |

**Provenance:**

| Records | Values |
|---|---|
| 3 analysis runs | `source = operator`, `data_origin = demo`, `data_source = mt5-gateway`, `mode = offline_simulation`, `simulated = 1` |
| 3 analysis requests | `mode = offline_simulation`, `data_source = mt5-gateway` |
| 17,328 market snapshots | `source = mt5-gateway`, `data_origin = demo` |
| 5 broker-status rows | `venue = mt5-gateway` |

**What the evidence means:**
- **No real AI inference is recorded.** All three runs are offline simulations
  (`simulated = 1`) and must never be counted as provider results.
- **No trading activity is recorded.** The paper tables are empty and there is no order path.
- **Mapping to the engine-backfill rules** (DATABASE_DESIGN §2.1; CLOUD_DATABASE_MIGRATION §4).
  The combination is fully covered, with no `unrecorded` rows expected:
  - runs → `engine_id = mt5` with evidence `inferred_mt5_gateway`, while `simulated = 1` is
    preserved;
  - snapshots → `mt5` via `source = mt5-gateway`;
  - broker status → `mt5` via `venue = mt5-gateway`.

  Historical provenance (`simulated`, `mode`, `data_origin`, `data_source`) must be carried
  unchanged through the PostgreSQL copy.
- **Observation.** The operator reports the backup also had an empty WAL companion file. The
  verification provided for step 4 treats a backup `-wal` as a stop condition; the empty file
  was reported rather than hidden. An empty (0-byte) WAL holds no pages outside the main file,
  so the main file's SHA-256 and the `ok` integrity check remain authoritative.
  - To confirm during the local rehearsal (T-MIG-05): the copy's `journal_mode` and the WAL size
    (0 bytes).
  - No database file is to be deleted or rewritten. If the companion is unwanted, decide that
    at rehearsal time on a **copy**.

## 4. Windows CLI and timeout findings (P7, operator-reported)

| Check | Result |
|---|---|
| User | `<windows-host>\<api-user>` |
| 0 — resolution | Codex: `codex.ps1`, `codex.cmd` and an extensionless `codex` (npm shims). Claude: `%USERPROFILE%\.local\bin\claude.exe` (native) |
| 6 — `shell=False` `--version` | Codex: `codex-cli 0.169.0`, exit 0, resolved `codex.CMD`. Claude: `2.1.325 (Claude Code)`, exit 0, resolved `claude.EXE` |
| 7 — timeout / tree kill | A (`shell=True`, `run(timeout=3)`): **19.2 s**, 0 leftover `ping`. B (`Popen` + `taskkill /T /F`): **3.2 s**, 0 leftover |

**Conclusions:**
1. **Defect D-21 is reproduced.** The 3 s timeout was not enforced under `shell=True`, so
   `shell=True` cannot stay as the CLI execution mechanism.
2. Process-tree termination (`taskkill /T /F` on a new process group) worked in this test. The
   planned primary mechanism (a Job Object with `KILL_ON_JOB_CLOSE`) is still to be implemented
   and tested.
3. **Windows compatibility differs per CLI:**
   - Codex resolves through a **`.cmd` shim**, so cmd parsing applies even with `shell=False`
     and the D-21 `.cmd` policy is required.
   - Claude is a **native `.exe`**, so no shim handling is needed.
   - PowerShell prefers `codex.ps1`, while Python resolves `codex.CMD` (PATHEXT). The runner
     must use one explicitly resolved path.
4. A successful `--version` is **not** evidence of model access or end-to-end inference.
5. No AI call, sign-in or MT5 operation took place during the checks.
6. Not captured: the content of the `codex.cmd` shim (optional in check 6). It is needed at
   the start of 3.2a, as a read-only check, to decide between running the shim's target
   directly and using the strict argument allowlist.

## 5. Open security blockers (unchanged; CLOUD_SECURITY §0)

| # | Blocker | Blocks |
|---|---|---|
| B1 | No operator authentication | cloud deployment |
| B2 | Detailed `/health` public | cloud deployment |
| B3 | No Host/Origin validation | cloud deployment |
| B4 | No bind policy / trusted-proxy configuration | cloud deployment |
| B5 | Secrets only from env vars | cloud deployment; storing any credential |
| B6 | Swagger UI public | cloud deployment |
| B7 | `shell=True` + incomplete tree kill (now **reproduced** on the host) | any local CLI use |

All seven are open. No application source has changed since `edc9d9c`.

## 6. Risks and limitations

- **Operator-reported evidence.** P4 and P7 were executed and reported by the operator; this
  review did not inspect the Windows host.
- **P6 enforcement untested.** No real protected-branch operation has exercised the ruleset
  yet. The `require_extra_approval_for_unattributed_changes: true` default has no effect at 0
  approvals per GitHub docs (preview feature; roadmap §4.1).
- **Documentation not yet committed.** All Phase 3.1B documents exist only in the working tree.
  The local HEAD `edc9d9c` is not pushed. Loss of the working tree would lose them.
- **Backup handling.** The P4 backup stays on Windows. The rehearsal needs a private transfer
  (an operator action) and a check of the empty WAL companion.
- **Assumptions with assigned validations** (ADR-0014 table):
  - Binance reachability from Frankfurt;
  - Compose file-secret permissions;
  - Caddy forwarding headers;
  - WireGuard routing and peer source IPs;
  - Linode console recovery;
  - snapshot restore consistency;
  - 4 GB sizing;
  - email delivery.
- **Snapshots** contain the KEK and the database together (accepted under OD-6, with controls).
- **Unverified prices:** email provider, Windows VPS, GHCR, domain.

## 7. Proposed Phase 3.2a scope (local + CI only; requires separate approval)

| M | Milestone | Content | Closes | Key tests |
|---|---|---|---|---|
| M0 | Kick-off checks | read-only `codex.cmd` shim content; re-check versions/advisories/release age for the P3 items; ADR-0015 draft | — | — |
| M1 | CI security pipeline | PostgreSQL service job + migration round-trip; `pip-audit` (dev group, locked); `gitleaks` binary (checksum); Buildx image build; Grype (SHA-pinned); `npm audit`; ruff `S` | — | T-DB-C01/C02, T-IMG-05 |
| M2 | Safe CLI runner (D-21) | `shell=False` argv; one explicitly resolved executable (`.exe` preferred; Codex `.cmd` policy); env allowlist; Job Object + `taskkill` fallback; POSIX `killpg`; sanitized errors | **B7** | T-CLI-01..09, T-WIN-* |
| M3 | Settings and exposure | `*_FILE` secrets; `--behind-proxy` bind policy; allowed hosts; trusted proxies; Swagger off by default; `/livez`; authenticated `/health` | **B2, B4, B5, B6** | T-AUTH-15/16, T-WEB-04, T-LIVE-01, T-SEC-C03 |
| M4 | Operator auth | migration 0004 (operators, sessions, TOTP, recovery codes); login + TOTP; `__Host-` cookie; CSRF; Host/Origin; rate limits; admin network; host-side admin CLI | **B1, B3** | T-AUTH-01..20, T-WEB-*, T-ADM-01/03/04 |
| — | **Intermediate review** (recommended) | security review of M2–M4 before any secret-storage code | — | — |
| M5 | Credential-store core | T-SEC-C02 permission test first; `cryptography` + `argon2-cffi` added; file KEK provider; AES-GCM envelope; migration 0005 (credentials, audit); **no credential routes mounted** | — | T-KEK-01..05, T-CRED-* |
| M6 | Docker foundation | `api`/`backup` Dockerfiles, `compose.yaml` + `compose.dev.yaml`, Caddyfile, `.dockerignore` (local Docker only) | — | T-IMG-01..07, T-CMP-01..04, T-PROXY-01..03 |
| M7 | SQLite → PostgreSQL tooling | `maq-api db copy` + validation; rehearsal on the P4 backup (private transfer), WAL-companion check | — | T-MIG-01..05 |
| M8 | Close-out | 3.2a report (template IMPLEMENTATION_PLAN §6); ADR-0015 | — | full suite |

Out of scope for 3.2a: any Linode resource, domain, registry, email provider, credential
storage through the API, Binance, AI API adapters, MT5 link changes and migration 0006.

## 8. Validation results (2026-11-15, local macOS checkout)

| Check | Command | Result |
|---|---|---|
| Python tests | `uv run pytest -q -p no:cacheprovider` | **862 passed, 2 skipped** |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 224 files already formatted |
| Types | `uv run mypy` | no issues in 76 source files |
| Config | `uv run maq config validate` | valid |
| Dashboard types | `npx tsc --noEmit` | exit 0 |
| Dashboard tests | `npm test` | 4 files, **79 passed** |
| Documentation | link/anchor resolution over `docs/phase-3`, `docs/adr`, `docs/operations`; decision, test and open-decision IDs | see CLOUD_TEST_MATRIX §10.3 |
| Sensitive data | grep over the diff and new files (emails, key/token shapes, private keys) | see CLOUD_TEST_MATRIX §10.3 |
| Scope | `git status` | documentation only; no source/dependency/lockfile change |

## 9. Final governance verdict

Three separate decisions:

| Decision | Verdict |
|---|---|
| **A. Phase 3.1B documentation closure** | **PASS.** P1–P7 recorded with evidence. The architecture is accepted (ADR-0014); ADR-0013 is still Proposed. The documents are consistent, and the risks and limitations are stated. |
| **B. Phase 3.2a implementation authorization** | **NOT AUTHORIZED.** The prerequisites are satisfied, but implementation needs the operator's explicit approval of the §7 scope. |
| **C. Public cloud deployment readiness** | **NOT READY.** B1–B6 are open; no image, stack or VM exists; 3.2b provisioning, the Binance gate, restore drills and the security review are all still ahead. |

**PHASE 3.1B — FINAL CLOSURE: PASS** (documentation closure only).

## 10. Phase 3.2a requires separate operator approval

Nothing in this report authorizes implementation, provisioning, commits, pushes, merges or
deployment. Phase 3.2a starts only after the operator explicitly approves it.
