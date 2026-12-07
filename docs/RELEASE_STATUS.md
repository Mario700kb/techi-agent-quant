# Release status

Last updated 2026-12-04 (v03.9.3-rc1 DEPLOYED 14:20 UTC; rc-0002 ran 15:44; v03.9.3-rc2 corrective DEPLOYED 16:43 UTC; N_raw 275, N_sel 21).

- **Scope:** the state of the release pipeline, the blockers, and the plan for the next release.
- **Related documents:** production state is in [PROJECT_STATE](PROJECT_STATE.md); release history is in
  [CHANGELOG](../CHANGELOG.md).
- **Evidence paths:** `work/…` paths are restricted local evidence and are not in Git.
- **Decisions:** the [decision register](phase-3/DECISIONS.md) records approvals and their scope. No incident waiver
  has been granted.

## 1. Pipeline state at a glance

| Item | State | Evidence |
|---|---|---|
| Production | API **v03.11.0-rc1** (2026-12-07 03:23 UTC): `3548c79` / api `be0cb415`, worker `0a9ca6e8`, sandbox `53624f2b` (engine eee07309), schema 0021; overnight sprint (spread contract, dataset-aware research, H7 styles, H8 native chain, lifecycle trace, dashboard consolidation); N_raw 407, N_sel 87; rollback api `fcf89dd5`, worker `1ad9b586`, sandbox `30fec9d8` ([record](evidence/deploy/V03110_RC1_DEPLOYMENT.json)) | §6t–§6zf |
| Research worker | **running** (OD-09): worker `7366bee4…`, sandbox `0fd6578c…` (both 91c15a4) via the root host launcher; no Docker socket in the worker; concurrency 1; synthetic acceptance PASS | §6p–§6r |
| Candidate | none | — |
| Earlier line | v03.5.1 RC on `techi/v0351-release` 1a21bd9. **Not built, not deployed**; no bundle, no rollback script, no image | doc 09 §8.1; `RELEASE_NOTES_v0351.md:1` |
| Release recommendation | Split: Part A alone as v03.5.1-a; Part B held. **OD-10 OPEN** (not approved) | doc 10 §5.2; OD-10 |
| Rollback baseline | "F17 final safe point" is obsolete; replacement **OD-13 OPEN** | M-22; OD-13 |
| Hard deadline | Gateway D3 offset defect must be fixed before **2027-03-14**. OD-25 option A is approved for local implementation and synthetic tests | M-23, [OD-25](phase-3/DECISIONS.md#od-25) |
| CI | **Blocked since 2026-11-21** (GitHub Actions billing). No run on any v03.4.x or v03.5.x line | doc 09 §6.1; M-24 |
| Source custody | All release lines pushed to the private origin in A2a.1 Stage 3 (local = `origin/*`). **No tags.** The M-01 acceptance item "restore from the copy builds the same image digest" is NOT VERIFIED | Stage 3; `git tag` empty; M-01 |
| Image signing | **Optional, never a deployment gate** (OD-38, permanent, 2026-12-04). `release.py verify` checks archive SHA-256, scan and platform; a signature only with `--allowed-signers` | OD-38 |

## 2. How a release is produced today (as practised)

1. Port the dev-line change onto the release line, without the engine-only files.
2. Run the regression locally on the Mac (SQLite). PostgreSQL tests run only if `MAQ_TEST_POSTGRES_URL` is set.
3. Build from a clean clone with `release.py build` and scan with Grype. The gate fails only on Critical findings.
   API builds that include UI-1 use `--release VERSION` to carry the operator-approved release name into the
   image and manifest. Earlier release lines use their original build commands.
4. Generate the bundle: preflight, update, postcheck, rollback and SHA256SUMS.
5. Copy the bundle to the production VM and verify the checksums there.
6. Deploy only after operator approval: backup, `migrate` job, api recreate, postcheck.
7. Monitor for about 30 minutes plus AI cycles, then write a deployment report in `work/reports/`.

Sources: doc 09 §6.3; deployment reports `V034*`–`V0350_*`. Several deploys stopped **after** the switch on defects in
their own check scripts and were completed read-only, without rollback: v03.4.2, v03.4.7, v03.4.11. The bundle
checks are therefore a recurring risk ([CHANGELOG](../CHANGELOG.md)).

## 3. Release blockers (A0)

| Id | Sev. | Blocker | What closes it | Affects |
|---|---|---|---|---|
| **M-11** | HIGH | The promotion chain cannot advance in any release image: there is no `engine.py`, `backtest.py`, `protocol.py` or `holdout_eval.py`, 0 PASS strategies, and OD-P2 is M5-only | Split v03.5.1. Hold Part B until the engine host (OD-09), OD-P1/P4 (OD-11), the hold-out boundary (OD-06), a non-superuser role (OD-32) and reproducible PostgreSQL tests are settled | Part B |
| **M-22** | HIGH | Rolling back to F17 (schema 0006) from 0017 runs 11 downgrades. They drop factory evidence (134 trials, N 270), crypto and scheduler tables, partly without a guard. The runbook restore path also loses every write since 2026-11-20 | Retire the rule; rollback = previous release image with a forward-only schema; F17 images archive-only (OD-13) | every release |
| **M-23** | MEDIUM | A wrong offset inherited from the MetaQuotes bootstrap account makes the freshness classifier refuse IC quotes during the US/EU DST gap as of 2027-03-14 | The gateway change uses the verified server after account login. Synthetic DST-gap validation is in §6. Closing M-23 requires a gateway release | gateway release |
| **M-24** | MEDIUM | No CI since 2026-11-21. Dependency alerts and secret scanning are off. 82 High CVEs (api) and 12 (gateway) are accepted under fail-on-critical with no per-CVE record. The PostgreSQL-only tests never ran on v03.5.x | Fix billing (OD-29); CI + Security on every release line; a PostgreSQL test job; a per-CVE review record | every release |
| **M-01** | HIGH | Production and EA source existed only on the Mac | **Partly addressed** by Stage 3 (private push; bundles on an external disk in Stage 2). Still open: release tags and a restore-build-digest test | every release |
| M-02 / M-03 | HIGH | Backups share the VM, volume group and disk with the database; there has never been a restore drill | Off-VM copy + retention (OD-02); a first restore drill | migration-bearing releases (Part B) |
| M-07 | HIGH | Database role privileges weaken the append-only guarantees of the approval tables (detail restricted, S4-D2) | Split the owner and application roles (OD-32) | Part B |
| M-08 | HIGH | No segregation of duties: OD-P4 `self_approval = "allowed"`, OD-P1 `False`, agent-briefed QA | OD-11 | Part B |
| M-10 | HIGH | Three hold-out boundaries are in use (A0 brief 2026-08-10, AQ 2026-08-11T01:30Z, EA 2026-08-11T00:00Z) | OD-06, OD-07 | Part B |
| M-20 | HIGH | No monitoring or alerting for the post-deploy watch | Healthcheck + alert channel (OD-27) | every release |
| M-30 | MEDIUM | Governance docs do not describe production: ADR-0013/0015/0016/0017 are still Proposed, and the Hyper-V Rev. 2 edits are uncommitted | ADR sync (OD-31) | documentation |

Sources: `work/a0-full-system-audit/findings.json` (`master_findings`); doc 16 (phase A1 closes M-11, M-22, M-23,
M-30 and M-08; A2b closes M-07, M-20 and M-24).

**Release-readiness gates for v03.5.1, as A0 found them** (doc 09 §8.3):

| Gate | Result |
|---|---|
| Scope frozen and decisions taken | not met |
| Independent code review of 274f05c / d06a66b | not done |
| Full regression including PostgreSQL | partial / unknown |
| CI | blocked |
| Clean-clone image + scan + signature | not done |
| 0018 rehearsal on a current production copy | not done |
| Bundle with rollback | not done |
| Restore drill | not done |
| Monitoring | not done |

## 4. v03.5.1 shipping decision: OD-10 (OPEN)

| Option | Summary |
|---|---|
| A | Ship the whole RC (1a21bd9) as it is |
| **B (A0 recommendation)** | Split. Ship Part A (274f05c) now as a migration-free, tighten-only patch: v03.5.1-a, or renumbered v03.5.0.1. Do not ship Part B (0018) on this line. Carry it to the release that settles the engine host, OD-P1/P4, the boundary, the role split and PostgreSQL evidence. Do not ship the promotion UI before it can work |
| C | Fold everything into v03.5.2 |

- **Rationale:** doc 10 §5.1–5.2 and OD-10.
- **Effect of Part A today:** none. There are 0 EA portfolios, the EA is not installed, and the bridge has no key.
- **Ordering:** Part A must precede any EA enablement package.
- **Disagreement inside A0:** Agents 1 and 8 leaned towards shipping approvals and sealing earlier. Doc 09 §8.3 lists
  option (a) "approvals + sealing only" or (b) fold into v03.5.2. The A0 Lead followed Agent 2's evidence (OD-10
  `impact`).
- **Status:** the A0 recommendation was not approved. **Operator decision 2026-12-01 (OD-10):** the consolidated release uses the deployed RC8 functionality as the compatibility baseline and integrates the accepted development changes. The migration chain 0017a → 0018 → 0019 → 0020 is kept. The Part B schema may ship, but promotion, broker writes and autonomous execution stay disabled (`MAQ_API_ENABLE_PROMOTION` unset → approvals and promotion transitions answer 403). Not deployed (§6g).
- **Related decision:** OD-12 (OPEN) asks whether the 0.25 % default should also apply to AI-signal PAPER, which sizes
  at up to 1 % today. Part A as built covers only EA experimental PAPER assignments (C-04).

## 5. Rollback baseline: OD-13 (OPEN)

- **Operator rule of 2026-11-21:** "F17 is the final safe point; every deploy must roll back to it" (*memory only*,
  note `f17-final-baseline`). **The rule is obsolete.**
  - F17 / F17.1 are at schema 0006, and production is at 0017.
  - Reaching F17 drops data from 0007–0017, and the path has never been rehearsed.
  - Sources: M-22; C-05; doc 09 §7.
- **Practical rollback today:**
  - api: v03.5.0 → v03.4.11 (`5d909d71`, c1c201a), with a downgrade 0017 → 0013 run from the new image. The
    per-release rollback script checks the old image identity, backs up first and passes exact-count confirmations.
    It **drops the 11 v03.5.0 tables**, whose content then survives only in the backup (doc 09 §7).
  - gateway: rollback to `33b6eb90` (89107cf).
  - The 0013 ↔ 0017 rehearsal ran on a sanitized copy on the Mac, never on the host.
- **OD-13 options:**
  - A (recommended): previous release image, forward-only schema, F17 images archive-only;
  - B: keep F17.
- **Until OD-13 is decided:**
  - do not prune the F16/F17 images without approval;
  - do not name F17 as a rollback target in new bundles.

## 6. Gateway D3 deadline: 2027-03-14

During the US/EU DST gap (2027-03-14 → 2027-03-28), the MetaQuotes-Demo bootstrap and IC Markets account have
different UTC offsets (M-23, A0 doc 02 row MT5-D3). The existing free-running tick estimator can mistake an hour-old
quote for a current quote on a server with an offset one hour smaller.

- **Development implementation:** `3423d23` re-detects the offset against the verified account's server.
  For known servers the DST rule supplies the offset when tick evidence is missing or disagrees. Long-lived auto
  sessions advance according to that verified server's rule. A numeric `--server-offset-hours` retains its configured value.
  See `services/mt5-gateway/src/maq_mt5_gateway/{app,cli,clock}.py`.
- **Local evidence:** `services/mt5-gateway/tests/test_gateway_ea.py` covers a verified account switch on 2027-03-15,
  classifies current synthetic quotes as fresh and preserves the age of a cached one-hour-old quote.
  `services/mt5-gateway/tests/test_server_clock.py` covers US DST transitions in a running gateway, the manual
  setting and a clock probe timeout. `services/mt5-gateway/tests/test_gateway_admin_session.py` covers a failed
  verification and calibration for the restored account. The targeted gateway, API link and execution-lock tests
  passed locally (269 passed, 0 skipped, 0 failed).
- **Offline candidate:** exact recovered gateway base retained all runtime settings.
  The only new layer contains the three changed gateway modules from `3423d23`.
  The archive checksum, OCI digests and reload in a network-isolated Docker daemon
  passed. Recovery now starts dockerd directly with Unix socket only. A targeted
  Wine/Windows CPython probe passed imports, D3 calibration with a stale tick,
  manual offset and trading locks. One emulation warning appeared and the probe
  exited successfully. The 269 accepted source tests were reused.
- **Candidate image ID / OCI index:**
  `sha256:7008f5593033a9eb0d20f483034f74a25b126a59f15a76554f408ed2596c8455`.
  The linux/amd64 manifest digest is
  `sha256:4cbdb47abc8f309de2d40f9e740f46f0bbb5d83ca262ca9d367edfeb3588fc0a`.
- **Rollback image ID:**
  `sha256:b455c49a59e93a269dcbad1772644276ea129ffa14aa03c1864287ebf95fc39c`,
  verified in the protected OD-02 release archive.
- **Vulnerability scan:** Grype 0.121.2 with the approved offline database scored
  0 Critical and 12 High. The Critical gate passed for the released archive checksum.
- **Production preflight (2026-11-30):** the operator conditionally approved the exact
  candidate and rollback image. The archive SHA-256 and both candidate image identities
  matched the validated release. The rollback image is present on the production VM.
  Installed Compose resolves to it and all existing gateway mount sources were present.
  The most recent scheduled encrypted PostgreSQL dump matched its manifest. Obtain a
  fresh dump at the deployment window per release governance.
- **High findings:** six SQLite3 matches, two APT matches for one CVE, and four Python
  matches for one FIPS-related CVE. All affected files come from layers shared with the
  running gateway. No new affected dependency or runtime configuration was added.
  No gateway route was identified that invokes SQLite recovery, untrusted changeset
  or extension processing, or package management. The Python finding concerns
  FIPS-mode hashing and does not add a gateway endpoint. The running gateway has no
  published host port, uses a read-only root filesystem and drops all capabilities.
  The inherited findings remain open on the shared base.
  [SQLite advisories](https://sqlite.org/draft/cves.html) ·
  [Ubuntu APT advisory](https://ubuntu.com/security/CVE-2026-109518).
- **Gate result:** the A2 P0 dependency remains incomplete. The conditional approval
  does not grant the separate D3 exception described in the critical path. The gateway
  remains on the recorded rollback image. Operational acceptance and the 24-hour
  watch start after a verified deployment.

For the approved deployment window, keep the original Compose environment and the
running gateway image. Stage a separate protected environment copy with only the
gateway image pin changed. Render both configurations and compare the resolved
service model before loading or starting the candidate. Deploy with
`docker compose up -d --no-deps --no-build --pull never --wait mt5` using the installed
project and overlays. Use the same command with the original environment to roll back.
Preserve the MT5 prefix and mounted configuration. On failure of gateway connectivity,
clock, quote freshness, API linkage or trading-lock checks, restore the original pin
and verify the original gateway is healthy.

## 6a. UI-1 release candidate

OD-26 approved UI-1 development, release preparation and the controlled deployment of the exact rc2 image (2026-11-30).

**Deployed 2026-11-30 12:37:22–12:38:00 UTC** (OD-26 deployment approval):
- **Image:** API image `sha256:e685717c13101f8e7a1126cdf6f13ce6d3e398086cabb3e278b2d4b40cfacb07` (`v03.5.0-ui1-rc2`,
  commit `77bec76`).
- **Backup before the switch:** a fresh backup set `20261130T123623Z` was created and verified (ciphertext, age
  structure, anchor). A decrypting verification needs the operator-held identity.
- **Switch:** API container only, with `--no-deps --no-build --pull never`. The installed overlay set and env files
  were kept unchanged. That includes the NPM staging overlay already present in the running configuration; NPM stays
  deferred. Schema stays `0017`, and postgres, mt5 and proxy were untouched (same container IDs and start times).
- **Checks:**
  - Post-check: locks True / False / False; `livez` 200; auth configured; `/control-state` and `/overview` 401
    without a session; the dashboard serves the UI-1 bundle through the edge (`:8443`).
  - Operator sign-in was confirmed by the operator's screenshot of the ribbon.
  - Gateway data kept flowing (about 286 market snapshots per 5 minutes).
  - Scheduler: scheduled analysis is OFF by the operator's own action at 10:37 UTC, so there are no scan events.
- **Observation:** about 5 minutes, shortened by the operator from 30. Zero restarts and zero error log lines. **Accepted by the operator on 2026-11-30 under the five-minute observation policy.**
- **Rollback:** the installed `/opt/techi/techi.env` now pins the new image; the previous file is kept as
  `techi.env.pre-ui1-rc2`. To roll back, restore that file and run the same `up -d --no-deps ... api` command, which
  returns to `sha256:d615606b…`.


- **Scope:** UI-1 as defined in A0 doc 08 §6:
  - the effective-state ribbon and `/control-state`;
  - the mirrored master switch, agent states, inert reasons, manifest expiry and mobile sign-out.

  The change is additive: one read-only route, two additive response fields, no schema change, no new write route,
  trading locks unchanged. It also carries the release-identity tooling (`release.py --release`, Dockerfile
  `MAQ_BUILD_RELEASE` label and env, `BuildInfo.release`) and new `/scheduler` `next_actions` codes (`halted`,
  `worker_off`, `paid_off`). These are recorded per QA finding 6.
- **Baseline:** the running API commit `52ebfc2` (schema `0017_scheduler_context`). The development line carries
  `0018`, so its images are not production-compatible. The candidate commit `77bec76` is tag `rc/v03.5.0-ui1-rc2`:
  - `b7a9ca7` = `10edb53`;
  - `3ac0653` = `c598b23`;
  - `77bec76` = the QA fix `ac7562f`.

  RC1 (`3ac0653`) is superseded and stays preserved as `archive/task/a8-ui1-release`.
- **Candidate image:** `techi-api:77bec76f75c8`, release identity `v03.5.0-ui1-rc2`.
  - Image ID `sha256:e685717c13101f8e7a1126cdf6f13ce6d3e398086cabb3e278b2d4b40cfacb07`.
  - Archive SHA-256 `f4fabb824f0c1be7fcd918293a9e5db44d6fba520d410c4acf90b277bbb31d40`.
  - Built clean, linux/amd64, user `10001:10001`, the same pinned base images as the deployed API line.
- **Scan:** Grype 0.121.2 with the approved offline database (built 2026-11-25) and the reviewed waivers: 0 Critical,
  82 High. That equals the deployed API baseline.
- **Independent QA:**
  - RC1 failed on one major functional defect: A7-10 inert state when the gateway refuses writes. Safety was not
    affected.
  - RC2 resolves it and the minor findings: **PASS WITH NITS**. The remaining cosmetic nit, the DRY RUN fallback on the
    error path, is fixed on `techi/development` only and needs no rebuild.
- **Tests:**
  - RC1 tree: API 105, security 23, execution lockdown 71, dashboard 73, tsc, build.
  - RC2 delta: control_state + contract 10, dashboard control/scheduler/i18n 35, tsc.
- **Offline smoke (network none):** schema head 0017, locks True / False / False, `/control-state` 401 without a session,
  `livez` ok, dashboard served, release identity `v03.5.0-ui1-rc2`.
- **Rollback image:** the running API `sha256:d615606bb10d65242076e2fd57ea7482dd709a8342d4339dd07a9cbdcb9aa8b2`
  (v03.5.0, revision `52ebfc2`). No migration, so rollback is an image pin swap.

**Minimum outstanding prerequisites for deployment** (independent of NPM and OD-02):

1. **G0** (#7): the operator's written disposition of the I-01, I-03 and I-04 waivers, OD-06 and OD-23. OD-03 is
   already closed.
2. **Written deployment approval** for image `sha256:e685717c…` with rollback to `sha256:d615606b…` and the release
   name `v03.5.0-ui1-rc2`.
3. At the window:
   - a fresh verified PostgreSQL dump;
   - transfer and checksum of the archive on the VM;
   - the API-only image pin change (`--no-deps --no-build --pull never`);
   - post-check: health, `/control-state`, sign-in, trading locks;
   - the 30-minute watch.

## 6b. AQ #16 performance release candidate

- **Scope:** A0 M-25, part 1:
  - session-touch throttle: at most one write per 60 s, conditional and non-blocking (`FOR UPDATE SKIP LOCKED`);
  - PostgreSQL `statement_timeout` 60 s, `lock_timeout` 15 s and `idle_in_transaction_session_timeout` 300 s on the
    serving API's connections only. Host CLI commands get none, and migrations lift them with `SET LOCAL`.

  No schema, route, permission, lock or broker change.
- **Deferred, so #16 is not complete:** `log_lock_waits` (PostgreSQL server setting, production change), the
  `/factory/research` cache (needs profiling on production-sized data), and a load test on production hardware.
- **Commits:**
  - development: `b39f97d` + QA fix `37c4ad8`;
  - release line on the deployed UI-1 rc2 `77bec76`: `72af15d` + `7199e38`, tag `rc/v03.5.0-ui1-perf1-rc1`.
- **Candidate image:** `v03.5.0-ui1-perf1-rc1`.
  - Image ID `sha256:594e5c23adb797081a8bd4469e38a0f9ff70fba65935ac9269972d9dc6f8a88e`.
  - Archive SHA-256 `9d5ec4480784fb808c816f74e59fbb1a3d41c0e24326e9372847be08a27ed381`.
  - Built clean, the same base images as rc2.
  - Grype 0 Critical / 82 High.
  - Offline smoke OK (head 0017, locks True / False / False, `/control-state` 401, `livez` ok).
- **Independent QA:**
  - First pass FAIL: migrations and host commands inherited the timeouts, and a held row could cause a 500.
  - After the fixes: **PASS**.
- **Evidence, offline PostgreSQL 18.7, emulated amd64 API:**

  | Scenario | rc2 (before) | candidate (after) |
  |---|---|---|
  | 32 threads × 60 requests: p50 / p95 / p99 | 155 / 243 / 285 ms | 139 / 190 / 218 ms |
  | Session row locked for 8 s, 16 × 20 requests: p95 / p99 | 8034 / 8110 ms | 113 / 132 ms |

  Further evidence:
  - The API connections showed 1 min / 15 s / 5 min, and host connections 0.
  - A lock wait aborted at 15.0 s.
  - The touch on a locked row returned in 11 ms without waiting.
  - The migration ran with `SET LOCAL`.
  - Production logs (14 days, read-only): every statement of 20 s or more was the session-touch UPDATE (36–41 s), plus
    two 698 s COMMITs. No legitimate query is near 60 s, and there was no idle-in-transaction session at the check.
- **Rollback:** the current production API, UI-1 rc2
  `sha256:e685717c13101f8e7a1126cdf6f13ce6d3e398086cabb3e278b2d4b40cfacb07`. No migration, so rollback is an image pin
  swap.
- **Backup readiness:** the newest set `20261130T123623Z` is fresh and intact, and the timer is active. A new verified
  backup is still required at the window.
- **Gate:**
  - #16 sits in the A2 stabilization track (G4), which follows the A2 P0 track. G4 lists OD-27, OD-29, OD-32 and
    OD-35; none of them concerns #16.
  - The exact remaining blocker is **A2 P0 incomplete**: OD-01, OD-02 activation (deferred), OD-07, OD-28, and the
    Hyper-V console recovery test.
  - **Proposed narrow exception (NOT approved):** allow deploying exactly this image before A2 P0 completes, under the
    UI-1 procedure:
    - written approval for the exact digest;
    - a fresh verified backup;
    - API container only;
    - rollback to rc2;
    - a short observation and a slow-log check after the switch.

    The exception would not open G4 for any other A2 stabilization item.
- **Operator decision (2026-11-30, written):** "aprovoj perjashtimin, vazhdo me deploy #16" (I approve the exception;
  proceed with the #16 deploy). The narrow exception above is **APPROVED** for exactly image `sha256:594e5c23…`
  (`v03.5.0-ui1-perf1-rc1`) under the stated conditions. A2 P0 stays incomplete, and G4 stays closed for every other
  A2 stabilization item.
- **Deployed 2026-11-30 13:24:52–13:25:07 UTC:**
  - **Backup:** fresh set `20261130T132429Z`, created and verified.
  - **Switch:** API container only (`--no-deps --no-build --pull never`), with the installed overlay and env set
    unchanged. Schema stays `0017`; postgres, mt5 and proxy were untouched (same IDs and start times).
  - **Post-check:**
    - locks True / False / False;
    - release identity and `TOUCH_INTERVAL` 60 s;
    - API database sessions at 1 min / 15 s / 5 min;
    - `livez` 200, auth configured, `/control-state` 401 without a session;
    - edge `:8443` serving.
  - **5-minute observation (13:25–13:31):** 0 restarts, 0 API errors, 0 PostgreSQL statements at or above 1 s, 0 timeout
    cancellations, 0 idle-in-transaction sessions, about 285 market snapshots per 5 minutes.
  - **Rollback:** restore `/opt/techi/techi.env.pre-ui1-perf1-rc1`, which pins rc2 `e685717c`, and run the same API-only
    up command.
  - **#16 stays OPEN** for the deferred items.
  - **Accepted by the operator on 2026-11-30 under the five-minute observation policy.**

## 6c. Host monitoring (AQ #14), installed 2026-11-30

- **Approval:** operator approval of the controlled installation (2026-11-30). OD-27 is decided as email, but the sender
  is not configured: alerts go to the journal and the outbox only.
- **Installed (13:44 UTC):**
  - `/opt/techi/deploy/techi_ops/monitor.py` from tag `rc/ops-healthcheck-1` (`937ffcf`): the #14 checks on the
    production-line tooling, keeping the host's backup-check signature;
  - `techi-healthcheck.service` and `.timer` (every 5 minutes);
  - drop-in `techi-healthcheck.service.d/onprem.conf` with the 5 running overlays and both env files.
  - State file `/var/lib/techi-ops/health.json` (0600); outbox `/var/lib/techi-ops/alerts.jsonl`, written on a state
    change.
- **Verification:**
  - All 9 checks OK (containers incl. mt5 and proxy, postgres, readiness, backup, disk, memory, app errors, gateway
    data, scheduler).
  - A synthetic warn→ok transition with a temporary state and outbox produced the alert in the journal and the outbox
    (0600); the temporary files were removed.
  - Timer runs at 13:44 and 13:50 succeeded.
  - Containers untouched (same IDs and start times); locks True / False / False.
- **Rollback:**
  1. Disable the timer.
  2. Remove the unit, timer and drop-in.
  3. Restore `/opt/techi/deploy/techi_ops/monitor.py.pre-aq14`.
- **Backup drop-in not changed:** verification failed. `techi-backup-run` accepts one env file (`TECHI_ENV_FILE`), and
  the running stack's NPM overlay needs `/etc/techi/external-npm.env`, so the full 5-overlay set makes compose refuse.
  Correcting it first needs `techi-backup-run` to accept several env files (a code change). The drop-in still lists 3
  overlays; today's backups recreated no service.

## 6d. Ops-2 deployment (AQ #13 / #14 follow-up), deployed 2026-11-30

- **Approval:** operator approval with a narrowly scoped G4 exception for these changes only. A2 P0 stays open. NPM,
  OD-02 and the email sender stay deferred.
- **Baseline (14:31 UTC):** api `sha256:594e5c23…`, schema `0017`, locks True / False / False, one role `techi`
  (superuser), `log_lock_waits` off. A fresh verified backup was taken: `20261130T143219Z`.
- **Stage 2, tooling (`rc/ops-2`, `2fc3228`):**
  - `techi-backup-run` (several env files), `monitor.py --report`, `techi-dbroles`, both overlays and the tmpfiles line
    (`/var/lib/techi-host-health`).
  - `/etc/techi/compose-stack.env` is the single source of the running overlay set and extra env files. Both drop-ins
    read it (`deploy/config/compose-stack.env.example`, `deploy/systemd/*.onprem.conf`).
  - The backup now runs with all 8 Compose files: backup `20261130T143400Z` verified, no service recreated.
- **Stage 3, host health:** api `sha256:0770c662992d00a96ea13eee09e930f29bbeee8e2c059c1bb93f049344fc3d71`
  (`rc/v03.5.0-ui1-ops1-rc1`).
  - `/host-health` returns 401 without a session; the real report has 9 checks and is fresh; the mount is read-only.
  - `techi.env` was persisted; its previous version is `techi.env.pre-ops1-rc1`.
- **Stage 4, role separation:**
  - `techi_app` applied, verify 14/14; the password does not appear in any log.
  - The api runs as `techi_app` (`check-api` ok) and the owner secret is no longer mounted. `migrate` and `backup` keep
    the owner.
  - Backup `20261130T144610Z` verified.
  - The healthcheck runs `techi-dbroles check-api` after every run, so a return to the owner fails the unit within
    5 minutes.
  - After a restore (`--no-privileges`) or a migration, run `apply` again (README §6a).
- **Stage 5:** `log_lock_waits = on` through ALTER SYSTEM (`postgresql.auto.conf` in the bind-mounted PGDATA, so it
  survives a restart); no restart. The reload log names `max_connections` / `shared_buffers`: the command-line values
  (30 / 256MB) override `postgresql.conf`, and they did so before this change.
- **Observation:** 5 minutes after stages 2–5 (stage 2: 4 minutes, at the operator's request to continue). Errors 0,
  restarts 0, edge 200, healthcheck success, no lock waits.
- **Preserved:**
  - schema `0017`; locks True / False / False; backups (445 → 457 files).
  - Scheduler: the operator disabled it at 14:57 UTC through the UI (audit `config.analysis_schedule_disabled`); this
    deployment did not change it.
- **Rollback, by stage:**
  - lock waits: `techi-dbroles lock-waits off --execute`;
  - role: deploy without `compose.onprem.db-app-role.yaml`, then `revert --execute`;
  - api: `techi.env.pre-ops1-rc1` (`594e5c23…`);
  - tooling: `*.pre-ops2` and `/etc/techi/*.pre-ops2` / `*.pre-stage3|4`.

## 6e. A7 releases (2026-11-30)

- **A7 Diagnostics RC1** (`sha256:0b17a78b256542131bd09ae65100c5694a0d9f7c99ad993196c9c8d407b09056`), deployed at
  15:37 UTC under a G4 exception scoped to this image. It adds the read-only `/ai-diagnostics` routes and the
  dashboard page. Backup `20261130T153700Z` was verified before the switch; the 5-minute observation was clean.
- **A7 RC2** (`sha256:01941095f71ef59fc7c98f3f4527eee9a9bdafef42d527052e7deda518fd97db`, tag `rc/v03.5.0-ui1-a7-rc2`),
  deployed at 16:21 UTC under a G4 exception scoped to this image. It is RC1 plus live decision-snapshot recording
  (`provenance.decision_snapshot`). There is no migration and agent requests stay byte-identical.
  - Backup `20261130T162023Z` was verified before the switch.
  - Schema `0017`; the API runs as `techi_app` (`check-api` ok); locks True / False / False.
  - Sanitization was checked in the container: a login is masked and a secret-like value is redacted.
  - The scheduled real run at 16:23 recorded its snapshot: 4 prompt hashes, `protected_window=true`,
    `learning_eligible=false`, 6.2 KB provenance.
  - Retention: snapshots live and are kept with their run (about 21 runs a day, at most 0.2 MB a day); nothing is
    pruned.
  - Observation: the healthcheck run at 16:21:19 fell inside the API restart (`readiness` crit, transient) and was
    ok again at 16:26:23.
  - Rollback: `techi.env.pre-a7-rc2` (`0b17a78b…`).
- **Incident 2026-11-30 16:59–17:02 UTC (RC2 running): the API stopped answering; the dashboard could not reach maq-api.**
  - **What happened:** a full dashboard reload (~70 parallel requests) left all 15 pooled connections "idle in
    transaction". Their handlers each waited for a second pooled connection (`QueuePool limit … reached`), so the
    container went unhealthy and the edge returned 000.
  - **Cause:** a pre-existing defect, not introduced by A7. Some request paths open a second session while the
    request holds the first (the paid-analysis switch, the MT5 management hint, readiness), so 15 connections can
    be shared by up to 40 handler threads. The diagnostics requests before the reload took 110–350 ms and were not
    the cause.
  - **Recovery:** 17:02 restart of the API container (same image and configuration). It is healthy since then:
    `check-api` ok, edge 200, short transactions.
  - **First fix not deployed:** a thread limiter hung in the offline burst test, so it was reverted; tag
    `rc/v03.5.0-ui1-a7-rc3.1` must NOT be deployed.
  - **Status:** the RC3 deployment and the caching flags are held until a correct fix is tested under a slow
    burst.
- **AQ #16 permanent fix: A7 RC6, deployed 2026-11-30 18:51 UTC (operator approval "aprovoj deploy").**
  - **Candidate:** `sha256:2f8f7f87b689c6e925ba3e8472831de359ddb4533facf6864d5c91aec76c896f`
    (tag `rc/v03.5.0-ui1-a7-rc6`, `2f06e16`; it contains all RC3 functionality).
  - **Rollback:** RC2 `sha256:01941095f71ef59fc7c98f3f4527eee9a9bdafef42d527052e7deda518fd97db`, which is running.
  - **Grype:** 0 Critical, 82 High (unchanged).
  - **Superseded, must NOT be deployed:** RC3 (suspended), RC3.1 (rejected), RC4 and RC5 (intermediate).
  - **Root cause (thread dumps from the offline reproduction):**
    1. Sync DB access on the event loop (market persistence, scheduler ticks, async routes) blocked the whole loop
       for the pool timeout when the pool was exhausted.
    2. Request handlers took nested connections.
    3. Up to 40 worker threads waited for the pool while the connection holders needed a worker thread to
       serialize their response.
  - **Fix:**
    - no nested checkouts on any dashboard route;
    - the event loop never waits for the pool;
    - requests wait at most 2 s, then get a 503 with Retry-After;
    - GET handlers release their connection before serialization;
    - connections are released before external calls;
    - pool observability: `/api/v1/system/db-pool`;
    - the dashboard sends at most 6 parallel reads and deduplicates identical ones.
  - **Offline validation:** PostgreSQL 18.7, `max_connections` 30, `techi_app` (connection limit 20), pool 5+10,
    an 8 ms latency proxy.

    | scenario | RC2 (before) | RC6 (after) |
    |---|---|---|
    | burst 70 | 74×200, max 2.1 s, 14 idle-in-tx | 74×200, max 2.4 s, idle-in-tx ≤ 1.0 s |
    | gradual 10→70 | 144×200 | 144×200, max 2.0 s |
    | 5 reloads × 70 | 370×200 | 370×200, max 2.5 s |
    | overload 210 | 52×200, 170 blocked ≥ 60 s, 15 conns idle-in-tx 181 s, API unresponsive after | 222×200, max 4.5 s, idle-in-tx ≤ 0.9 s, responsive at once |
    | end state | 15 idle-in-tx, QueuePool errors 96 | 5 idle connections, no leak, 0 QueuePool errors |
  - **Tests:** full maq-api 1722 passed and dashboard 319 passed (dev); targeted on the RC line passed.
  - Live prompts, fusion, scheduler, trading parameters and locks are unchanged. Compact context, prompt cache and
    the spending limit stay off.
  - **Deployment (API only, 18:51:34 UTC):**
    - Backup `techi-backup-20261130T184938Z` was verified before the switch. The image was loaded from the archive
      (checksum OK). The rendered Compose diff changed only the API image.
    - Post-checks: container healthy as `techi_app` (`check-api` ok); schema `0017`; locks True / False / False;
      scheduler state unchanged (md5 `cacc47c6…`, enabled); audit rows 377; `log_lock_waits` on; release label
      `v03.5.0-ui1-a7-rc6`; compact-context and prompt-cache flags absent (off); `/system/db-pool` and `/ai-usage`
      answer 401 without a session; edge 200.
    - 5-minute observation (18:52–18:58): 5/5 samples healthy, API and PostgreSQL errors 0, healthcheck success,
      edge 200; 550 responses 200, 0 QueuePool / `database_busy` / traceback; end state 5 idle `techi_app`
      connections, no idle-in-transaction.
    - No production load test was run. No paid AI call was made for the deployment.
    - Rollback: `techi.env.pre-a7-rc6` (RC2 `01941095…`), not needed.
- **A7 RC3, prepared and not deployed:** candidate `sha256:9206c8a08dfb5285db4814c54b67bdecb28f1bcc2bc5a7b4163fec3d28b95dbd`
  (tag `rc/v03.5.0-ui1-a7-rc3`, `1b8d6ae`, built on RC2). Rollback: RC2
  `sha256:01941095f71ef59fc7c98f3f4527eee9a9bdafef42d527052e7deda518fd97db`. Grype: 0 Critical, 82 High (unchanged).
  - **AI cost & usage:** `/ai-usage` with daily series, tokens and month to date. Tokens: input, output, reasoning and
    cached, as reported. Spend: projected month, cost per analysis, per actionable signal and per PAPER trade.
  - **Budget warnings:** `PUT /settings/ai-budget`, audited, warnings only. The spending limit is prepared but
    inactive and is never read by a run.
  - **Snapshots:** `/ai-diagnostics/snapshots` reports coverage, integrity (the stored body is re-hashed),
    retention and replay.
  - **Learning gate:** `/ai-diagnostics/learning-evidence` re-derives eligibility from the timestamps. It refuses
    the protected window and any record with a price level.
  - **Zero-call replay and cost views.**
  - **Request formats:** compact context and prompt cache stay off (`MAQ_API_AI_COMPACT_CONTEXT`,
    `MAQ_API_AI_PROMPT_CACHE`). With both off, requests are byte-identical. Claude's `cache_control` is sent only
    when enabled, and cache counters are recorded only when the provider reports them.
  - **Offline PG 18.7 as `techi_app`:** both formats recorded as off, the budget saved, block mode refused, no
    permission errors.
  - **Verification:** the compact context is lossless (`expand` test). The cached prefix holds no market data. All
    80 recorded EXP1 V1 answers validate against the live parser and schema.
  - **Savings estimate (EXP1 usage):** input −44%, Claude + Gemini cost −32% per analysis. These are estimates;
    live requests are unchanged.
  - PILOT1 and EXP2 are deferred.

- **A7 RC7: passkey sign-in (OD-36 A) and lockout 10. DEPLOYED 2026-11-30 21:55:44 UTC** (explicit operator approval,
  with the M-28 risk acceptance below).
  - **Candidate:** `sha256:307cb8578d108b695a1f36acee3dd60037a3200477fa2a5d577641b7921d2c71`
    (tag `rc/v03.5.0-ui1-a7-rc7`, commit `649d73f`: RC6 + 973fe1e + the port of 66591e4). Archive
    `tasks/a7-rc7/techi-api-649d73f71f83-linux-amd64.tar` with `.sha256` and manifest (outside Git).
  - **Rollback:** RC6 `sha256:2f8f7f87b689c6e925ba3e8472831de359ddb4533facf6864d5c91aec76c896f` (running), after the
    schema downgrade below.
  - **Grype:** 0 Critical, 82 High (unchanged). No new dependency.
  - **Schema:** `0017a_operator_passkeys` (one new table, additive; head of the release line). Live prompts, fusion,
    scheduler, trading parameters and locks are unchanged; compact context, prompt cache and the spending limit stay
    off.
  - **Tests:** development: full maq-api suite 1786 passed, dashboard 326 passed. RC line: maq-api 1695 passed, dashboard
    319 passed. Passkey and migration tests also on PostgreSQL 18.7 (118 passed). Offline with the real images (PG 18.7):
    - RC6 schema 0017 → RC7 migrate → 0017a, guard trigger present.
    - `techi-dbroles apply` + `verify` as `techi_app`: 17/17 probes, passkey table no DELETE and no key UPDATE.
    - Downgrade refused while a passkey exists. With `MAQ_ALLOW_DROP_OPERATOR_PASSKEYS=1` it returns to 0017 and
      keeps the other rows; RC6 then runs on it.
    - AQ #16 harness as `techi_app`, 8 ms latency: every scenario returned 200. Overload 222×200, max 4.9 s;
      idle-in-transaction ≤ 1.0 s; 0 nested checkouts; 0 QueuePool errors; 5 idle connections at the end. Same as RC6.
  - **Deployment procedure (when approved):**
    1. Take a fresh verified backup, load the archive and check its checksum.
    2. Create `/etc/techi/a7-rc7/techi.env` with `TECHI_API_IMAGE=sha256:307cb857…`. The rendered Compose diff must
       change the API and migrate images only.
    3. Install the host tool `deploy/techi_ops/dbroles.py` from 66591e4. It adds the passkey grants and probes.
    4. Migrate as the owner role: `docker compose … run --rm --no-deps migrate`, which gives `0017a_operator_passkeys`.
    5. Run `techi-dbroles apply --execute`, then `techi-dbroles verify`; all probes must be ok.
    6. Recreate the API only (`up -d --no-deps --no-build --pull never --wait api`), then run `check-api`.
    7. Post-checks:
       - locks True / False / False;
       - scheduler state unchanged;
       - audit rows ≥ the pre-deploy count;
       - flags off;
       - `GET /auth/status` returns `passkey_origin = https://quant.techi.com.al`;
       - `POST /auth/passkey/options` returns 200 through NPM;
       - the IP edge still signs in with password + TOTP.
    8. Observe for 5 minutes.
  - **Rollback procedure:**
    1. Run `maq-api db downgrade --to 0017_scheduler_context` with the RC7 image. When passkeys exist, add
       `MAQ_ALLOW_DROP_OPERATOR_PASSKEYS=<count>`; the operators then re-register after a later upgrade.
    2. Restore `techi.env.pre-a7-rc7` (RC6) and recreate the API.
  - **Manual device acceptance (after deployment, at https://quant.techi.com.al):**
    1. iPhone, Safari, Face ID: Settings → Security → add "iPhone" with the password and a new code. Sign out, then
       "Sign in with a passkey". The dashboard opens and "last used" is updated.
    2. Mac, Safari or Chrome, Touch ID: add a passkey. A synced iCloud passkey shows "Synced"; sign in.
    3. Windows, Edge or Chrome, Windows Hello: add a passkey and sign in.
    4. Optional: a security key (FIDO2). Add it, sign in; it shows "This device only".
    5. Phone for a desktop (QR / hybrid): sign in on the desktop with the phone's passkey.
    6. Cancel the device prompt once: no error, nothing saved.
    7. Rename one passkey. Remove it with the password and a new code; that device can no longer sign in.
    8. Fallback: password + TOTP still works at https://quant.techi.com.al and at https://10.5.50.215:8443. The IP
       address shows no passkey button.
    9. Configuration history / audit shows `auth.passkey_registered`, `auth.passkey_revoked` and
       `auth.login_succeeded` with factor `passkey`.
  - **Deployment record (2026-11-30):**
    - Archive checksum OK; image `307cb857…` loaded; Grype 0 Critical / 82 High, the same as RC6. Backup
      `techi-backup-20261130T215444Z` was verified first.
    - Host tool `dbroles.py` was installed from 66591e4 (previous one kept as `dbroles.py.pre-a7-rc7`). The rendered
      Compose diff changed the API and migrate images only.
    - Migration 21:55:20 → `0017a_operator_passkeys`. `techi-dbroles apply` ran, then `verify` 17/17 ok, including
      no DELETE and no key UPDATE on `operator_passkeys`.
    - API recreated 21:55:44: healthy as `techi_app` (`check-api` ok).
    - Post-checks: locks True / False / False; scheduler state unchanged; audit rows 397 (= before); AI flags off;
      lockout threshold 10; `GET /auth/status` returns `passkey_origin = https://quant.techi.com.al` (NPM and IP
      edge); `POST /auth/passkey/options` 200 through NPM; password login reachable through NPM (401 for an unknown
      user); `/system/db-pool` 401 without a session.
    - Observation 21:57–22:02: 5/5 healthy, API and PostgreSQL errors 0, 271×200, 0 QueuePool / `database_busy` /
      traceback, 5 idle `techi_app` connections. The healthcheck readiness was crit at 21:56:11 (the ~24 s between
      migration and API restart: schema mismatch) and ok again at 22:01:26.
    - The scheduler WARN (no scheduled run since 18:45) is the configured `max_runs_per_day` limit (scanner decisions
      since 19:10): not a regression.
    - Rollback: `techi.env.pre-a7-rc7` (RC6) after `db downgrade --to 0017_scheduler_context`; not needed.
  - **Pre-existing, not caused by RC7:** behind the proxy the only allowed Origin is `MAQ_API_PUBLIC_ORIGIN`
    (`https://quant.techi.com.al`, set by the NPM overlay). Non-GET requests through the IP edge
    `https://10.5.50.215:8443`, sign-in included, therefore answer `403 origin_refused`; this was already seen at
    20:40 on RC6. Password + TOTP works at `https://quant.techi.com.al`. Restoring sign-in on the IP address needs a
    configuration decision, which is outside this release.
  - **M-28 risk acceptance (operator, 2026-11-30):** the operator accepts the temporary residual risk of M-28 / OD-35
    for this release and manages network access independently. M-28 is deferred, not resolved, and is not blocking
    for RC7; AQ #17 stays open. The NPM correction attempt `real_ip_header proxy_protocol;` did not take effect: a
    client-sent `X-Real-IP` was still honoured. The location-based correction in OD-35 is the next step.
  - **Known limitation (M-28 / OD-35):** through NPM a client-sent `X-Real-IP` sets the client address the API sees.
    The per-IP sign-in limit can be evaded; no privilege follows. The fix is an NPM proxy-host change by the operator,
    recorded in OD-35; it is not part of RC7.

- **A7 RC8: passkey tap fix (dashboard only). DEPLOYED 2026-11-30 23:39:04 UTC** (operator approval), the first
  release through `techi-deploy`.
  - **Steps:** archive and tool checksums OK, image loaded; dry run; then `--execute`. Backup
    `techi-backup-20261130T233908Z` was verified first; the rendered diff changed the image only; no migration; only
    `api` was recreated. `check-api` ok as `techi_app`; previous env kept as `techi.env.pre-a7-rc8`.
  - **Not restarted:** PostgreSQL, MT5 and the proxy (start times unchanged: 2026-11-16, 2026-11-26, 2026-11-16).
  - **Post-checks:** locks True / False / False; scheduler unchanged; audit rows 403 (= before); AI flags off; the
    bundle contains "Create passkey"; `passkey_origin` set; `/auth/passkey/options` 200; password login path 401 for
    an unknown user; dashboard 200.
  - **Observation (`techi-deploy observe`, 23:39–23:44):** 5/5 all healthy, 0 restarts, 0 QueuePool / traceback.
    The scheduler WARN is the configured `max_runs_per_day`.
  - **Rollback:** `techi-deploy apply --label a7-rc8-rollback --api-image sha256:307cb857… --execute`; not needed.
  - Next: the operator's device registration (iPhone / Mac / Windows).
  - **Problem:** production registration never completed (server: 0 credentials; Apple Passwords: no passkey for
    `quant.techi.com.al`). The device prompt opened only after the password + code request returned, and Safari /
    Apple Passwords allow the prompt only as the direct result of a tap.
  - **Fix:** registration takes two steps. Password + code prepare the options; a separate "Create passkey" button
    calls `navigator.credentials.create` directly. Sign-in options are fetched before the tap, so the tap opens the
    prompt at once. WebAuthn `hints: client-device` prefers Apple Passwords / Windows Hello over QR. Browser errors
    are shown by name, and a passkey counts as added only after the server stored it. No backend, schema or
    dependency change.
  - **Candidate:** `sha256:6c563fe7ab75a2a344376523df654dcf4ca8beb7a38f9cf33539c3e695f29fe5`
    (tag `rc/v03.5.0-ui1-a7-rc8`, `e0df1e4`; archive `tasks/a7-rc8/`).
  - **Rollback:** RC7 `sha256:307cb8578d108b695a1f36acee3dd60037a3200477fa2a5d577641b7921d2c71`. Schema
    unchanged, so no downgrade is needed.
  - **Grype:** 0 Critical / 82 High (unchanged). Release build: 56 s, including the scan and the archive.
  - **QA:** CRITICAL by `delivery.py qa`, 80 s. Python 209 passed (auth, passkeys, web security, API security);
    dashboard 300 passed (vitest related) + typecheck. Earlier RC7 evidence is reused for the unchanged backend.
  - **Plan (`delivery.py plan --from rc/v03.5.0-ui1-a7-rc7`):** API image only, no migration, recreate `api` only;
    PostgreSQL, MT5 and the proxy are untouched.
  - **Deployment after approval:** load the archive and check its checksum, then
    `techi-deploy apply --label a7-rc8 --api-image sha256:6c563fe7… --execute`, then `techi-deploy observe`.

## 6f. A7 AI cost optimization: configuration epochs (2026-12-01)

Operator approvals 2026-12-01. Configuration only, through `techi-deploy`: no image rebuild, only the API container
recreated. PostgreSQL and MT5 were never restarted. Models, analysis frequency, fusion, scheduler, risk parameters
and locks are unchanged; hard spending limits stay OFF.

- **Prerequisite (host compose):** `compose.onprem.yaml` maps `MAQ_API_AI_PROMPT_CACHE` / `MAQ_API_AI_COMPACT_CONTEXT`
  from `TECHI_AI_PROMPT_CACHE` / `TECHI_AI_COMPACT_CONTEXT`, both default 0. Installed with a rendered diff of two
  `"0"` lines; previous file kept as `compose.onprem.yaml.pre-a7-cache`.

| Epoch | From (UTC) | Flags | Evidence |
|---|---|---|---|
| E0 standard | until 2026-12-01 00:22:58 | cache 0, compact 0 | Baseline over 24 h (ok calls): Claude 8 353 in / 7.5 s / $0.0257; Gemini 8 978 / 13.9 s / $0.0353; DeepSeek 6 875 / 4.7 s / $0.0027 (640 cached automatically); GPT 6 676 / 8.2 s / $0.0011 |
| E1 prompt cache | 00:22:58 (`a7-cache`, backup `20261201T002259Z`) | cache 1 | One operator-run analysis (00:47): 4/4 valid; Claude wrote 992 tokens to the cache, read 0. The 5-minute cache never meets the next run (median gap 30 min). Gemini reported no implicit cache. |
| E2 compact context | 00:51:28 → 09:13:20 (`a7-compact`, backup `20261201T005129Z`) | cache 0, compact 1 (all four agents, operator choice) | 16 runs. Claude, Gemini and DeepSeek valid 16/16; input tokens −37 % to −38 % for every agent; DeepSeek automatic cache kept. Average cost per run: Claude $0.0196 (−24 %), Gemini $0.0319 (−10 %), DeepSeek $0.0019 (−30 %); total about $0.054 vs $0.065 (−16 %); latency unchanged. **GPT regression:** 5/16 answers unparseable ("Failed to parse JSON output" / "No complete JSON object"), 5 of the last 6 from 05:48, against 0/41 before. There was no length cut-off; the full text is not stored, so the cause is not confirmed |
| E3 standard (rollback) | 09:13:20 (`a7-compact-rollback`, backup `20261201T091321Z`) | cache 0, compact 0 | Rolled back per the operator's rule (a compatibility regression) |

- **Epoch record:** every run stores `provenance.decision_snapshot.request_format` (`context`, `prompt_cache`).
- **Rollback per flag:** `techi-deploy apply --label a7-compact-rollback --set TECHI_AI_COMPACT_CONTEXT=0 --execute`.
  The previous env files are kept as `techi.env.pre-a7-cache` and `techi.env.pre-a7-compact`.
- **Cost accounting fix (development, 41a5614; ships with the next planned release):** Anthropic reports cache
  tokens outside `input_tokens`. The E1 call was therefore estimated without its 992-token write (understated by
  $0.0025). Estimates now add cache writes (1.25× input, $2.50 / MTok for Sonnet 5.5) and reads (listed cache price).
  OpenAI, DeepSeek and Gemini count cached tokens inside prompt tokens and stay an upper bound. Five targeted tests.
- **Offline cache-TTL economics** (175 real runs, 7 days, median gap 30 min):
  - 5-minute TTL: 3 % of runs would read the cache, so it costs about +21 % on the cached prefix.
  - 1-hour TTL (write 2× input, read $0.10): 91 % would read, saving about 77 % of the prefix cost. That is about
    $0.0015–0.0027 per run, $1–2 a month for Claude.
  - Positive but small. A code option for the next release, not a priority.
- **Remaining options (not done):** a per-provider compact switch and the 1-hour Claude TTL, both for the next
  release.
- **Next planned release, ready on development (approved 2026-12-01):** a per-provider compact switch
  (`TECHI_AI_COMPACT_PROVIDERS`; target `claude,gemini,deepseek`, GPT standard and byte-identical), with the
  effective format per agent recorded in decision snapshots (ed4c4d6). Sanitized diagnostics for malformed answers:
  provider, model, parser error, length, finish reason, output tokens, answer shape; digits masked and secrets
  redacted; a bounded ring of 200 entries / 30 days, read only by the operator (`GET /ai-diagnostics/malformed`).
  Also the Claude cache-cost correction (41a5614). After that release, activation is configuration only:
  `techi-deploy apply --set TECHI_AI_COMPACT_PROVIDERS=claude,gemini,deepseek --set TECHI_AI_COMPACT_CONTEXT=0`.
  The release line has no 0019.
- **Earlier proposal (now implemented):** a per-provider compact switch (Claude, Gemini, DeepSeek; GPT stays standard), plus a
  bounded, sanitized record of the first characters around a parse failure so that a future failure can be
  diagnosed without a paid test. Both in development, for the next planned release.

## 6g. Consolidated release candidate v03.6.0-rc1 (built 2026-12-01; DEPLOYED 2026-12-01 16:03 UTC, §6h)

**Decisions:**
- **OD-10:** the deployed RC8 functionality is the compatibility baseline. The migration chain 0017a → 0018 → 0019 →
  0020 is kept. The Part B schema ships inert, and promotion, broker writes and autonomous execution stay off.
- **OD-26:** extended to UI-4.

**Base and parity:** built from `techi/development`.
- The ten RC-line ports (UI-1, AQ #16, host health, A7 V3 / RC3, passkeys, the RC8 tap fix) have their originals on
  development.
- Key symbols were checked: PG timeouts and the 60 s session-touch throttle, `MAX_PARALLEL_READS` / `database_busy`,
  decision snapshots, host health, A7 diagnostics, passkeys. The RC8 dashboard fix reverse-applies 4/4.

**Content:**
- **A7:** the per-provider compact context `TECHI_AI_COMPACT_PROVIDERS`, the malformed-answer diagnostics and the
  Claude cache-cost correction.
- **A3:** the `research_jobs` queue, job specs and Windows packages (revision 2).
- **A4-1:** migration 0020, the importer and the read-only evidence API.
- **UI-4:** the Research page and the `/research/*` routes, including job submission, evidence import and the native
  package workflow. Writes need OPERATE or CONFIGURE plus reauth.
- **Attribution foundation:** `maq_api.attribution`. Migration 0021 is only a proposal.

**Disabled in this release:**
- v03.5.1 promotion (`MAQ_API_ENABLE_PROMOTION` unset: approvals and promotion transitions answer 403
  `promotion_disabled`);
- broker writes and autonomous DEMO (locks unchanged); REAL is prohibited;
- research imports until `MAQ_RESEARCH_EVIDENCE_DIR` / `MAQ_RESEARCH_EX5_ALLOWLIST` are set;
- the second MT5 terminal (declared only, not installed).

**Build (clean clone, `release.py build --release v03.6.0-rc1`):**

| Item | Value |
|---|---|
| Commit | `79889b8db40cebfb76ef0aea711e109627bb18d6` (`dirty: false`), tag `rc/v03.6.0-rc1` |
| Image | `sha256:00af9808b3722dd973761805a1c8c491187d6d260941fdf68163de71d23fbbc6`, linux/amd64, user 10001 |
| Archive | `techi-api-79889b8db40c-linux-amd64.tar`, 105 576 448 bytes, sha256 `fcf2f89234c925403afaf448ff41fa645b8008b3a71a17a9ebe13957ba30204c`; manifest `6529b3a6…` |
| Location | TECHI dev build machine `~/TECHI-Dev/lab/release/v03.6.0-rc1/` (not in Git) |
| Grype 0.121.2 | 0 Critical, 82 High (gate: Critical only; the same High count as production) |

**Runtime verification of the image** (disposable PostgreSQL 18.7 and container, removed afterwards):
- **Image contents:** modules present, including psycopg, the importer, the research routes, the attribution module
  and the revision 2 collector.
- **Database:** `maq-api db upgrade` reaches head 0020. `techi-dbroles apply` + `verify` as `techi_app`: 25/25.
- **Importer inside the image, as `techi_app`:** package `ire7-s01-todate-002` registered, `a55f0b79` imported
  (PASS / negative / native_reference), and the re-import `unchanged`.
- **`serve` (production fail-closed settings):**
  - PostgreSQL from `*_FILE`, KEK `kek_v1`, session key, allowed host and proxy;
  - read-only root; started;
  - `livez` 200; `/` and `/research` serve the dashboard, and the bundle holds the Research page;
  - `/research/*` without a session: 401.
  - The only error came from the missing `/app/logs` volume in the test (production mounts it).

**Targeted QA:**
- API 637 passed (research, attribution, promotion, auth, contract, migrations, `dbroles`);
- A7 compact / cache-cost / fusion 41 passed;
- dashboard 331 passed, tsc clean, i18n coverage clean;
- PostgreSQL tests of 0020 and the importer (A4-1, earlier the same day).

**Deploy runbook (only after a written approval for the exact digest):**
1. Take a verified backup.
2. Run `migrate` as the owner: 0017a → 0020.
3. Run `techi-dbroles apply`, `verify` and `check-api`.
4. Mount the research store as an owner-only volume and set `MAQ_RESEARCH_EVIDENCE_DIR` / `MAQ_RESEARCH_EX5_ALLOWLIST`.
5. Recreate the API. Keep `MAQ_API_ENABLE_PROMOTION` unset.
6. Run the 5-minute observation.
7. Import `a55f0b79` and the W8 legacy archives as `techi_app`.

**Rollback:** to RC8 `6c563fe7`. It needs a schema downgrade to 0017a, which refuses while the research tables hold
rows (`MAQ_ALLOW_DROP_RESEARCH_EVIDENCE`). Hence the order: observation first, imports afterwards.

## 6h. v03.6.0-rc1 production deployment (2026-12-01)

Recorded in [V0360_RC1_DEPLOYMENT.json](evidence/deploy/V0360_RC1_DEPLOYMENT.json). Authorized by the operator for the
exact artifact.

**Artifact:** `sha256:00af9808b3722dd973761805a1c8c491187d6d260941fdf68163de71d23fbbc6`. It equals the release
manifest and the runtime-tested image; the archive sha256 was verified on the host.

**Before activation:**
- The host tooling (`dbroles.py`, `deploy.py`) and `compose.onprem.yaml` were updated to the release files. The
  diffs were exactly the release deltas; the previous files are kept as `.pre-v0360-rc1`.
- Supplementary backup in `/var/backups/techi/predeploy-v0360-rc1`: roles without passwords, configuration and
  rollback metadata.
- **Rollback compatibility, verified in isolation:** RC8 **refuses** to start on schema 0020. The rollback is a
  guarded downgrade to 0017a, which refuses while research rows exist and is never automatic, then the RC8 image.

**Activation, 16:02:43–16:03:38** (`techi-deploy apply --label v0360-rc1 --api-image … --migrate --execute`):
1. backup `20261201T160245Z` verified;
2. the rendered diff shows the image only;
3. migration 0017a → 0020;
4. `dbroles` apply + verify: **25/25**;
5. only `api` recreated;
6. `check-api` ok.

**Post-checks:**
- locks True / False / False; promotion off;
- `auth/status` configured, with the passkey origin unchanged;
- protected and research routes answer 401 without a session; the dashboard and `/research` are served.

**Evidence:** `a55f0b79` imported as `techi_app` (custody checks passed; PASS / negative / native_reference). The
re-import is `unchanged`. Store: `/srv/techi/research-evidence`.

**AI configuration** (`v0360-compact`, backup `160556Z`):
- `TECHI_AI_COMPACT_PROVIDERS=claude,gemini,deepseek`. Effective: Claude, Gemini and DeepSeek compact; GPT standard.
- Explicit prompt cache off. DeepSeek's automatic caching is unchanged.
- No paid call triggered.

**Observation:** 5 minutes clean: 4/4 containers healthy, 0 restarts, 0 errors, 0 HTTP 5xx. The scheduler scans
continued unchanged.

**Open:**
- **API uploads:** `/research/evidence/import`, `/research/packages` and `/seal` answer 503 until a reviewed compose
  overlay mounts the store and sets `MAQ_RESEARCH_EVIDENCE_DIR` / `MAQ_RESEARCH_EX5_ALLOWLIST`.
- **Not done:** an authenticated session test (the operator's own sign-in), and the W8 legacy imports (not in the
  authorized scope).

**Incident (no impact):** the isolated test pulled the bare tag `postgres:18.7-alpine` from Docker Hub. Production
pins its digest (`b6972e11…`, unchanged). The pulled image was removed.

## 6i. Release v03.6.1-rc1 (built 2026-12-01; DEPLOYED 2026-12-01 17:23 UTC: [record](evidence/deploy/V0361_RC1_DEPLOYMENT.json))

**Scope.** Compatible with production v03.6.0-rc1: same schema 0020, no migration.
- **Evidence storage integration (A4 / UI-4)** (`ab8f45d`):
  - **The overlay:** the reviewed `compose.onprem.research.yaml` only sets `MAQ_RESEARCH_EVIDENCE_DIR` and
    `MAQ_RESEARCH_EX5_ALLOWLIST`.
  - **The store:** it lives inside the existing `api_state` volume. That gives persistence and backup through
    `state-snapshot`, with no new mount, socket or MT5 access.
  - **Hardening:** the hardened store (symlinks refused, `O_NOFOLLOW` / `O_EXCL`, atomic link, 0440 / 0750, size
    cap), the upload body limit before parsing (413), and `verify-store`.
  - **Deploy tooling:** `techi-deploy --add-overlay` accepts reviewed overlays only, and their keys only.
- **Multi-terminal foundations, no migration** (`ecdbf16`):
  - `maq_api.terminals`: bindings, a fail-closed identity check, explicit routing that is not wired to execution;
  - `GET /terminals`;
  - the dashboard Terminals card.
- **Not included:** migration 0021 (proposal revision 2, awaiting approval), and any change to locks, scheduler,
  prompts or execution.

**Build (clean clone, `abdd107`, `dirty: false`, base images pinned by digest, build cache reused):**

| Item | Value |
|---|---|
| Image | `sha256:c7c80ace31c24320ffec5e0119c03157c59e5130e604c062487014890ce19fff`, tag `rc/v03.6.1-rc1` |
| Archive | `techi-api-abdd10727f3b-linux-amd64.tar`, 105 592 320 bytes, sha256 `4dba4a16a80ace3b35596361baac57df7c5d1ac97d3858eeded914861634150d` (`~/TECHI-Dev/lab/release/v03.6.1-rc1/`) |
| Grype | 0 Critical, 82 High (unchanged) |

**Verification:**
- **Tests:**
  - API 566 targeted passed;
  - the real-evidence upload workflow through the API (lab-gated): package registered, `a55f0b79` imported, the
    re-import unchanged, the original collection re-sealed maps to `a55f0b79`, a tampered copy refused,
    `verify-store` ok;
  - dashboard 331 passed, tsc clean.
- **Container level:**
  - in a named volume as user 10001 with a read-only root: directories 0750, files 0440, a stored file not writable
    by the API;
  - the copy of the existing store has been rehearsed;
  - `state snapshot` contains `research-evidence/…`;
  - `serve` with the overlay env: livez 200, `/terminals` and `/research/*` 401, an oversized upload 413, the
    allow-list present, promotion off.

**Deploy runbook (only after a written approval for the exact digest):**
1. Install the release files on the host: `deploy/techi_ops/deploy.py` (with `--add-overlay`) and
   `compose.onprem.research.yaml`, checking the sha256 against `abdd107`. Keep the previous files.
2. Copy the archive and verify its sha256. `docker load`; the image ID must equal `c7c80ace…`.
3. Run `techi-deploy apply --label v0361-rc1 --api-image sha256:c7c80ace… --add-overlay compose.onprem.research.yaml
   --execute`:
   - the backup is verified;
   - the diff may show only the image and the two keys;
   - only the api is recreated;
   - `check-api` runs;
   - `compose-stack.env` is updated, and the previous one kept.
4. Move the existing store from `/srv/techi/research-evidence` into the volume. Use a one-off container as 10001 that
   re-puts each file content-addressed, as rehearsed. Then run `importer verify-store` as `techi_app`; it must show
   `problems: []`. Archive the host directory into the pre-deploy backup and remove it.
5. The operator signs in and re-uploads `a55f0b79` in the dashboard (expected `unchanged`). Run the 5-minute
   observation.

**Rollback:** the same schema 0020, so no downgrade. `techi-deploy apply --label v0361-rc1-rollback --api-image
sha256:00af9808…`, and restore `compose-stack.env.pre-v0361-rc1`. The stored evidence stays in the volume, harmless
and immutable.

## 6j. Release candidate v03.7.0-rc1 (built and container-verified 2026-12-02; NOT deployed)

Record: [V0370_RC1_MANIFEST.json](evidence/release/V0370_RC1_MANIFEST.json). Commit `c64440d`, git tag
`rc/v03.7.0-rc1`. Built and validated under D-5. A production deployment needs a separate approval of the exact digests.

**Scope:**
- Migration `0021_trading_terminals` (revision 2) and `execution_ledger`.
- MT-5 per-terminal gateway configuration and monitors; permissions = global locks AND terminal.
- Read-only deal history: incremental, idempotent, identity-checked, reconciled.
- `GET /terminals/{id}` and the dashboard page `/terminals`.
- The second-terminal package, prepared and not installed.

**Inactive by default:**
- `MAQ_TERMINAL_GATEWAYS_FILE` and `MAQ_TERMINAL_LEDGER_RECORDING` are unset;
- no execution route;
- locks True/False/False.

| Image | Digest | Scan | Rollback |
|---|---|---|---|
| api | `sha256:89686e321c5729da07a441e080c2e8bbc75ea7698390b2d33ab316046e0dcd77` (archive sha256 `20f2367d…`, 105 682 432 bytes) | 0 Critical, 82 High (unchanged) | `c7c80ace` after `db downgrade --to 0020_research_evidence` with the new image |
| gateway | `sha256:38c2ee9629f2213e18db72914a3ae2ca24da5073821e41b722c196c4f4a2dfb2` (archive sha256 `15e1495a…`, 765 336 064 bytes) | 0 Critical, 12 High (the D3 base findings) | `b455c49a` (running), independent of the api |

**The gateway image:**
- It is the D3 candidate `7008f559` plus one layer of 66 added lines (`Deal`, `Mt5Broker.deals`, `GET /deals`).
- It was built offline (`--network none`, `--pull=false`), and the base files were checked equal to `3423d23`.
- The Wine CPython probe passed.
- Deploying it to primary also ships the pending D3 calibration changes (#10). For `ea-scalping` it is the only image.
- The v03.7.0 api treats an older gateway as "deals unsupported", so either order of the api and gateway updates is
  safe.

**Container verification** (disposable PostgreSQL 18.7, `--pull never`):
- **Production rehearsal:** with the production image `c7c80ace`: 0020, dbroles 25/25, `a55f0b79` imported as
  `techi_app`.
- **Upgrade:** 0020 → 0021 with the RC image; dbroles **31/31**; only the `primary` seed; the other 0021 tables are
  empty and the new columns NULL.
- **Evidence:** the trades md5 is unchanged across the upgrade, the rollback and the confirmed downgrade. The
  re-import is `unchanged`.
- **Append-only:** five writes as `techi_app` refused (evidence update, deal delete, terminal environment change,
  terminal delete, REAL terminal insert).
- **Serve** with production settings: livez 200; `/terminals` and research routes 401; oversized upload 413;
  recording off; locks unchanged. The only traceback is `/app/logs` missing in the test, and the production image
  shows the same.
- **Rollback, empty window:** the downgrade needs no override; the old image serves; re-upgrade passes.
- **Records exist (synthetic):** the downgrade is refused with `MAQ_ALLOW_DROP_TERMINALS=2`. Two non-destructive
  recoveries were proven:
  - (A) restore the pre-change dump into a new database (head 0021, rows intact, original untouched);
  - (B) export to CSV, then a confirmed downgrade.

**Targeted QA:**
- API 811, gateway/brokers/core 525, compose/firewall 38, deals and monitors 24;
- PostgreSQL ledger 4/4;
- vitest 331.

**Deploy:** [migration-0021.md](../deploy/runbooks/migration-0021.md). The gateway image is a separate, independent
step.

**Known, pre-existing:** the importer CLI `package` path does not store the package archive (`verify-store`
`store_missing` in the rehearsal; the same with `c7c80ace`). Production registered it through the API (2/2).

## 6k. v03.7.0-rc1 production deployment (2026-12-02)

Record: [V0370_RC1_DEPLOYMENT.json](evidence/deploy/V0370_RC1_DEPLOYMENT.json).

**Stage 1 (api + migration 0021): DEPLOYED** at 23:57–23:58 UTC.
- **Before activation:**
  - the digest matched the authorization and the manifest;
  - verified backup `20261201T235756Z`;
  - supplementary set (roles without passwords, configuration, ROLLBACK.json);
  - `dbroles.py` installed from the release.
- **Result:** schema 0021 with the `primary` seed only; dbroles **31/31**; evidence intact (`verify-store` 2/2);
  auth and passkey origin unchanged; recording off; locks True/False/False; 5-minute observation clean.

**Stage 2 (primary gateway): NOT ACTIVATED.** D3 needs A2 P0 closure or an explicit D3 exception, and neither exists.
Primary stays on `b455c49a`. The candidate `38c2ee96` was not loaded. The operator deferred the D3 resolution.

**Incident (no lasting impact):** adding the ea egress subnet exposed a pre-existing defect in the egress firewall
script.
- `remove()` failed on the quoted LOG prefix, so the primary mt5egress subnet was left with only LOG + DROP for about
  24 s (00:08:14–00:08:38).
- Primary lost the broker connection 00:08:34 and was re-authorized 00:08:39.
- Restored by hand. The fix and a regression test are committed and installed; two restarts give 11 + 11 rules.

**Stage 3 (ea-scalping):** installed, read-only, **first login BLOCKED.**
- **Infrastructure:** own volume, user, secrets, CA and networks; limits 1.5 CPU / 2.5 GB.
- **Credentials:** the operator provisioned them on the host, with the investor password.
- **Fixed without an image change:**
  - the first IPC answer takes minutes (timeout raised for this container);
  - first-run dialogs blocked IPC (one-time `/config` first login, file shredded);
  - a fresh terminal lacked the IC Markets server directory (`servers.dat` copied from primary: addresses only).
- **Result:** IC Markets answered `Invalid account` once. There was no retry. The container is stopped and the
  dashboard shows the terminal as unavailable.
- **Operator action:** verify the account number, the server and the investor password.

## 6l. Release v03.7.1-rc1 (built 2026-12-02; DEPLOYED 2026-12-02 10:08 UTC: [record](evidence/deploy/V0371_RC1_DEPLOYMENT.json))

Record: [V0371_RC1_MANIFEST.json](evidence/release/V0371_RC1_MANIFEST.json). Runbook:
[terminal-lifecycle.md](../deploy/runbooks/terminal-lifecycle.md).

**Image:** api `sha256:61d747b1b9f7b9c389e0b7a6abfc60e481ac9b81f55c4cea487145bc114e0d7f` (archive sha256
`d6de08a1…`, 0 Critical, 82 High as before). Schema 0021 unchanged; gateway `b455c49a` kept.

**Scope:**
- **Account management per terminal:** done from the dashboard through the existing MT5 account workflow (investor
  passwords; bind, connect, reconnect, disconnect; rotation).
- **Retry control:** 60 s after a failed login; one hour after 5 failures.
- **Redaction:** account numbers are masked in every login detail (regression for the reported disclosure).
- **Lifecycle:** a narrow restart or one-time first login of allowlisted further terminals by a root host service
  with a fixed command. The credential is sealed for the host with RSA-OAEP. The api has no Docker socket.

**Affected services:**
- the api (image only);
- `mt5-ea` (overlay: dashboard-managed, its own admin token);
- the host lifecycle units and keys.

Primary is unchanged.

**Validation:**
- targeted tests 336, vitest 331;
- PostgreSQL 18.7 container rehearsal from the production image: dbroles 31/31, evidence unchanged, append-only,
  new routes 401 without a session, image rollback serves.
- No real broker login was attempted.

**Rollback:** `techi-deploy apply --label v0371-rc1-rollback --api-image sha256:89686e32… --execute`. There is no
schema change. Also disable the lifecycle path unit and restore the previous `mt5-ea` overlay.

**Finding behind the bootstrap:** a fresh MT5 terminal answers no Python IPC until it has logged in once. It was
verified offline in every state. The first login therefore runs through MT5's start config on the host.

## 6m. Release candidate v03.9.0-rc1 (built 2026-12-03; NOT deployed)

Record: [V0390_RC1_MANIFEST.json](evidence/release/V0390_RC1_MANIFEST.json). Bundle (not in Git):
`~/TECHI-Dev/lab/release/v03.9.0-rc1/`.

**Image:** api `sha256:6096f6b9369d99c9c5d736f0f6f1d4c3ba2c813307728fafc314ec569accd4e9` (`techi-api:7a064c7a0550`,
archive verified by sha256, 0 Critical, 82 High as before). Built from a clean clone of `7a064c7` with
`tools/release/release.py build --image api --platform linux/amd64 --release v03.9.0-rc1 --scan-with <grype>`. Not
signed (needs the operator's release key).

**Scope:** A6 historical data infrastructure (`2ec6c34`) and third-party tick acquisition (`7a064c7`): dataset
register, cost register guards, v2 research protocol, capacity report, HistData downloader, Research → Data
acquisition card, OD-33 operational-only evidence. Schema 0021 unchanged (no migration between `rc/v03.8.0-rc2` and `7a064c7`).

**Use on techi-bot without a deploy:** the image is loaded on techi-bot (`docker load`, image id checked) ONLY to run
the one-shot acquisition job `compose.research-acquire.yaml` (separate Compose project `techi-acquire`, its own
bridge network, read-only, no secrets, no database, no production volume). The production services keep
`9134dac0` (v03.8.0-rc2). Store: `/srv/techi/research-acquisition` (10001:10001, 0700).

**Deployment:** needs a separate operator approval per digest.

## 6n. Release candidate v03.9.0-rc2 (built 2026-12-03; NOT deployed, NOT signed)

Record: [V0390_RC2_MANIFEST.json](evidence/release/V0390_RC2_MANIFEST.json). Bundle (not in Git):
`~/TECHI-Dev/lab/release/v03.9.0-rc2/`. Supersedes rc1 (§6m); per the operator, rc1 is neither deployed nor signed.

| Item | Value |
|---|---|
| Commit | `4248c12527886a75808424603e66b487668e438e` (`techi/development`) |
| Image | api `sha256:e60f62841ef2bc466512fae65ba01ec4bc13df3605898e5e64315d9154d434b0` (`techi-api:4248c1252788`), linux/amd64, user 10001 |
| Archive | `techi-api-4248c1252788-linux-amd64.tar`, sha256 `d1054246952e022f1b9bb55a0299c8513d68a98d65928d8dffc5e7c758a9d785` |
| Security scan | Grype 0.121.2 on that image id: 0 Critical, 82 High (unchanged; fail-on-critical PASS; per-CVE record still M-24) |
| Schema | 0021 unchanged (no migration since `rc/v03.8.0-rc2`) |
| Scope | rc1 scope plus the A6 clock rule `techi-histdata-clock/1`, duplicate-block marking, quarantine, coverage check, offline reverify, `utc_rule_normalized` bars; OD-14 recorded |
| Regression | acquisition 24/24; research, factory, export, dataset and compose suites 812 passed, 36 skipped (PostgreSQL / lab-gated); dashboard unchanged (vitest not re-run) |
| Dataset status | 72/72 HistData partitions verified under the rule; 6 incomplete (2023-02 → 07); nothing registered (A6 §10) |
| Timezone limitations | rule inferred from market references, operator confirmation pending; March EU-switch hour without data; 2020-11-30 outage |
| Storage | techi-bot store 1.8 GiB, 24 GB free; bundle 101 MiB |

**Signing (operator only):** on the operator's machine, run `python3 tools/release/release.py sign --manifest
techi-api-4248c1252788-linux-amd64.manifest.json --key <operator release key>`. On the VM, `release.py verify ...
--allowed-signers /etc/techi/release_signers --identity <operator> --load` requires that signature and the recorded
passing scan of the same image id. The private key is never requested, copied or logged.

**Rollback (if it is ever deployed under a separate approval):** `techi-deploy apply --label v0390-rc2-rollback
--api-image sha256:9134dac01b27a5832e5fbdc866d327d45fe2a0d2d496a3c3c27837265f14b4a6 --execute` (v03.8.0-rc2). There is
no schema change. The acquisition store is outside every production volume.

**Hold (2026-12-03, integration lead):** the operator required that RC2 cannot expose unclassified or candidate V
datasets through production research jobs. In `4248c12`, `jobs.submit` and the validator development path accept
class U, and 2022–2023 is U in its span register: that cannot be guaranteed, so RC2 is held. The replacement RC
includes the A6 span register (`xauusd-histdata-d` reserved D, embargo U, `xauusd-histdata-v-candidate` reserved V),
the fail-closed U refusal and the runner's eligibility checks. Verified before the hold: archive sha256, loaded image
id, rollback image on the VM, schema 0021, last scheduled backup 2026-12-03 18:15 UTC.

## 6o. Release v03.9.0-rc3 (built 2026-12-04; DEPLOYED 2026-12-04 10:03 UTC: [record](evidence/deploy/V0390_RC3_DEPLOYMENT.json))

Record: [V0390_RC3_MANIFEST.json](evidence/release/V0390_RC3_MANIFEST.json). Bundle (not in Git):
`~/TECHI-Dev/lab/release/v03.9.0-rc3/`. Supersedes rc2 (§6n, held: its job gate accepted unclassified windows).

| Item | Value |
|---|---|
| Commit | `56849cf2dc77b85223390ab9e5b42c44e53f29a3` (`techi/development`, clean clone, `dirty: false`) |
| Image | api `sha256:8336b1fbd4bbe31fe7ed7098a99b11952f54f2d02017ef697f68da907a2994b2` (`techi-api:56849cf2dc77`), linux/amd64, user 10001 |
| Archive | `techi-api-56849cf2dc77-linux-amd64.tar`, sha256 `6d941caab502c917850ddda9105505c7daaf141d7c475ed1523f2ba8b48c33c5` (equal on techi-bot after transfer) |
| Security scan | Grype 0.121.2 on that image id: 0 Critical, 82 High (unchanged; per-CVE record still M-24) |
| Schema | 0021 unchanged (no migration since `rc/v03.8.0-rc2`) |
| Scope | rc2 scope + A6 span register (`8ae7caf`), techi-strategy/2 + B3 specs (`a34d2e0`), research engine third-party bars / costs/2 / gap rule / limits (`56849cf`) |
| Firewall check in the image | offline (`--network none`, read-only, user 10001): V for development refused (`validation_span_refused`), reserved V for validation refused (`validation_not_eligible`), embargo and pre-2018 refused (`unclassified_refused`), warm-up into V refused, hold-out refused; both D spans allowed; span register `bc61da42…`; zoneinfo available |
| Regression | targeted: research and factory suites 561 + 336 + 307 passed (A6, A5, jobs, acquisition, engine, external data, strategy/2), 0 failed |

**Signing (operator only):** on the operator's machine, in the bundle directory:
`python3 tools/release/release.py sign --manifest techi-api-56849cf2dc77-linux-amd64.manifest.json --key <operator release key>`.
On the VM: `python3 tools/release/release.py verify --manifest ~/release/v03.9.0-rc3/techi-api-56849cf2dc77-linux-amd64.manifest.json
--allowed-signers /etc/techi/release_signers --identity <operator> --load`. The private key is never requested, copied or logged.

**Deployed 2026-12-04 10:03 UTC** on the operator's written approval naming the digest; unsigned under OD-38 (signing is
no longer a gate). Integrity: `release.py verify` archive SHA-256 + scan OK; backup `techi-backup-20261204T100307Z`
verified; api only; observation 10:04-10:09 clean (4 services healthy, 0 restarts, 0 errors); locks unchanged. Then:
47 HistData D datasets (2018-01..2021-11) and cost profiles cp-0001 (Raw) / cp-0002 (Standard) registered, the 6 B3
versions registered RESEARCH; candidate V stays reserved (validation_spans empty, no V partition read); N_raw 271.
Open: research engine worker not installed in production (OD-09). Original plan, kept for the record:

**Deployment (after a valid signature and explicit final approval):** API only, fresh verified backup first; PostgreSQL,
MT5 terminals and NPM are not restarted; trading locks unchanged. **Rollback:** `techi-deploy apply --label
v0390-rc3-rollback --api-image sha256:9134dac01b27a5832e5fbdc866d327d45fe2a0d2d496a3c3c27837265f14b4a6 --execute`
(v03.8.0-rc2), no schema change.

## 6p. Production research worker (OD-09, installed 2026-12-04 10:40 UTC: [record](evidence/deploy/OD09_RESEARCH_WORKER_DEPLOYMENT.json))

| Item | Value |
|---|---|
| Authorization | operator 2026-12-04 (OD-09 production installation; capacity checked live: 8 vCPU, 12 GB RAM and 24 GB disk free) |
| Images | sandbox `sha256:af6ff35a3a8d…` (clean clone `56849cf`, no DB driver; archive `b975a51d…`); worker `sha256:3597465422b6…` (clean clone `97355f8`, `UV_EXTRAS=--extra postgres`; archive `8e777ca6…`); Grype 0 Critical / 82 High each |
| Layout | separate Compose project `techi-research` (`/opt/techi/compose.research-worker.yaml`, `/etc/techi/research-worker.env`); main stack untouched, no api restart |
| Isolation | worker: 10001 + docker group, read-only, cap_drop ALL, internal backend network, `techi_app` secret only, store read-only; sandbox: network none, read-only, cap_drop ALL, no socket / credential / database, 2 CPU, 3 GiB (no swap), 64 pids, 900 s wall + CPU |
| Store | 29 strategy versions, 47 class-D datasets, 10 Raw cost documents (cp-0001 base + 9 stresses) |
| Smoke | synthetic M5 job `019c744f…` (B3-H1 c167db65, D window 2019-02-11..16): leased, sandbox exit 0 in 2.8 s, evidence `f59aa0dd…` imported (synthetic, not learning-eligible), shown by `/research/jobs`; N_raw 271 unchanged; SIGKILL recovery 12 s |
| Open | cp-0002 Standard refused by the runner (modeled zero commission); dashboard lists need `MAQ_RESEARCH_STORE_DIR` in the api (api recreate) |

## 6q. Release v03.9.1-rc1 (built 2026-12-04; DEPLOYED 2026-12-04 11:40 UTC: [release](evidence/release/V0391_RC1_MANIFEST.json), [deployment](evidence/deploy/V0391_RC1_DEPLOYMENT.json))

| Item | Value |
|---|---|
| Commit | `27ee76a7470e7338a5ecd0d593e9ca5401b81ed0` (clean clone, `dirty: false`) |
| API | `sha256:c9c1f2e15228e9b2a3e93dfa7c6916e295992e3267eeddfb7a999df0e12c6bba`, archive `a7ec5c33…`, Grype 0 Critical / 82 High; `release.py verify` on techi-bot OK (unsigned, OD-38) |
| Research images | sandbox `ef8ffab5…` (archive `2f517432…`), worker `2de6d754…` (archive `284b29ec…`); 0 Critical each |
| Scope | dashboard inputs by name + window plan; Standard zero commission (explicit `zero_reason`); host research launcher (worker loses the Docker socket); reviewed overlay `compose.onprem.research-store.yaml` |
| Schema | 0021 unchanged |
| Deployment plan | 1. host files (launcher + unit, worker files, overlay, deploy.py) with `.pre-v0391-rc1` copies; 2. restage the store (adds cp-0002 documents); 3. launcher config + `systemctl enable --now techi-research-launcher`; 4. worker recreated on the new images without socket; 5. `techi-deploy apply --label v0391-rc1 --api-image sha256:c9c1f2e1… --add-overlay compose.onprem.research-store.yaml --execute` (fresh verified backup, api only); 6. 5-minute observation; 7. synthetic acceptance (N_raw unchanged) |
| Rollback | api `8336b1fb` (v03.9.0-rc3) + previous compose-stack.env; worker env/compose from `.pre-v0391-rc1`; launcher disabled |
| Result | digests verified; dry run passed; launcher active 11:39; worker recreated without socket 11:39; api deployed 11:40 (backup `20261204T113930Z` verified); observation clean; synthetic Standard-cost job end to end PASS; forged launcher request refused; N_raw 271 |
| Dataset | IS ICMarkets M5 2024-01-01T23:00Z..2025-09-25T09:40Z registered `ds-1a6e3a55e5c10bfa` (sha `1a6e3a55…`, 123 312 bars, span D xauusd-factory-is) ([derivation](evidence/a6/IS_ICMARKETS_DATASET_2026-12-04.json)) |

## 6r. Release v03.9.2-rc1 (built 2026-12-04; DEPLOYED 2026-12-04 13:07 UTC: [release](evidence/release/V0392_RC1_MANIFEST.json), [deployment](evidence/deploy/V0392_RC1_DEPLOYMENT.json))

| Item | Value |
|---|---|
| Commit | `91c15a45b4bd2370119e20b0abfec80da2e3aae1` (clean clone) |
| API | `sha256:89ee6743a1971f1c26b1e0b43db3e5e9a76bb200ba4a88f2b9829f7ee55a18d2`, archive `4673920e…`, 0 Critical / 82 High; `release.py verify` OK on techi-bot (unsigned, OD-38) |
| Research images | sandbox `0fd6578c…` (archive `1a674824…`), worker `7366bee4…` (archive `402ffae9…`); 0 Critical each |
| Scope | OD-39 `techi-trial-accounting/2`, OD-40 `techi-qualification-policy/1`, OD-41 `xau-session-17ny/1`, OD-42; dashboard N_sel/N_raw and the qualification stage card |
| Schema | 0021 unchanged |
| Read-only production check | N_raw 271, N_sel 19 (18 factory trials with their base run + 1 research unit); variance of the units 0.008306; G4 bar at N_sel: daily SR 0.2725 (4.33/yr) on 274 sessions; best unit 0.1036 |
| Deployment plan | launcher config image -> sandbox `0fd6578c…` (restart launcher); worker env -> worker `7366bee4…` / sandbox `0fd6578c…` (recreate worker); `techi-deploy apply --label v0392-rc1 --api-image sha256:89ee6743… --execute` (fresh verified backup, api only); 5-minute observation; synthetic acceptance (N_raw unchanged) |
| Rollback | api `c9c1f2e1` (v03.9.1-rc1); launcher/worker back to `ef8ffab5` / `2de6d754` |
| Result | digests verified; backup `20261204T130527Z` before any change and `20261204T130645Z` by techi-deploy; queue idle; launcher, worker, api updated; synthetic acceptance PASS (no count change); N_raw 271 / N_sel 19 / DSR 0.95; history digests unchanged; locks unchanged; observation clean |

## 6s. Release v03.9.3-rc2 (built 2026-12-04; DEPLOYED 2026-12-04 16:43 UTC: [release](evidence/release/V0393_RC2_MANIFEST.json), [deployment](evidence/deploy/V0393_RC2_DEPLOYMENT.json))

Corrective for B3 campaign rc-0002 (OD-43; [root cause](phase-3/B3_RC0002_ROOT_CAUSE.md)):
- timeframe resolution in the planner and the engine;
- documented IC Markets holiday closures ([evidence](evidence/b3/HOLIDAY_CLOSURES_ICMARKETS_2024_2025.json));
- INCONCLUSIVE outcome semantics;
- linked recovery of the 8 failed jobs.

Images (unsigned, OD-38; 0 Critical / 82 High each):

| Image | Digest | Archive SHA-256 |
|---|---|---|
| api | `1e9e6563…` | `7133d0a6…` |
| sandbox | `b0a0c9e1…` | `2b41a3d2…` |
| worker | `f2a5ce8e…` | `f7086d8c…` |

Schema 0021 is unchanged. Tests: Python 3401 passed; dashboard 336 passed.

Read-only pre-deployment checks on production:
- rc-0002 reads INCONCLUSIVE, and the recorded outcome is unchanged;
- the recovery plan is exactly the 8 failed specs as attempt 2;
- N_raw 275, N_sel 21;
- on the IS dataset, the unsupported gaps go from 18 to 0 and M15 aggregation leaves 0 gaps.

## 6t. Release v03.9.4-rc1 (built 2026-12-04; DEPLOYED 2026-12-04 22:35 UTC: [release](evidence/release/V0394_RC1_MANIFEST.json), [deployment](evidence/deploy/V0394_DEPLOYMENT.json), [procedures](phase-3/V0394_RC1_OPERATOR_PROCEDURES.md))

Integrated consolidation release:
- development learning eligibility (OD-44);
- research campaigns drive the existing factory generator, with reservations as the single spending authority (C1);
- the eight-area UI with legacy redirects (C2);
- PAPER compatibility (C3).

There is no new feature, engine or module, and no migration (schema 0021).

Images (unsigned, OD-38; 0 Critical / 82 High each):

| Image | Digest on techi-bot | Archive SHA-256 |
|---|---|---|
| api | `5921debb…` | `e3c70e19…` |
| worker | `28021e2b…` | `b30e9628…` |
| sandbox | `b0a0c9e1…` (unchanged: no runner input changed) | — |

Tests:
- Python: 2495 passed, 95 skipped.
- Dashboard: 339 passed; typecheck and build are clean.

Read-only pre-deployment checks on production (candidate api image, every write rolled back; row counts identical):
- rc-0001/2/3 read NO_QUALIFIED_CANDIDATE / INCONCLUSIVE / NO_QUALIFIED_CANDIDATE;
- N_raw 283, N_sel 25;
- generation is not released and no AI request is pending;
- the B3 hypothesis dry run equals the manifests 3/3;
- the pilot body is valid, with a worst-case AI cost of 1.72 USD against a 5 USD budget.

Every flag stays off, and the locks are True/False/False.
- Rollback: api `1e9e6563`, worker `f2a5ce8e`.

## 6u. Release v03.9.4-rc2: paid AI generation released (DEPLOYED 2026-12-04 22:45 UTC: [deployment](evidence/deploy/V0394_DEPLOYMENT.json))

This is the operator-approved activation in procedures §3.3. One constant changed:
`factory/research_lab.py` `PAID_GENERATION_FROM_UI = True` (`caf3228`).
- Image: api `ebfb478b…`, archive `01703f25…`, 0 Critical / 82 High, unsigned (OD-38).
- Tests: the targeted suites passed, 692 + 43.

What it enables: the api AI loop answers queued requests of RUNNING research campaigns through the factory
generator. These stay unchanged:
- reservations, the parent budget lock and the paid-call gates;
- reauth for creating and starting a campaign;
- the generator firewall.

The laboratory routes never call a provider. Scheduled research, exploratory PAPER, paid research agents and candle
recording stay off, and the locks are True/False/False.
- Rollback: api `5921debb` (pause any running generate campaign first).

Not executed by Claude: the B3 hypothesis registration and the pilot draft. A host-side service call bypasses the
authorized route's reauth and was refused, so both remain operator actions in the dashboard (procedures §1–§2).

## 6v. Release v03.9.4-rc3: campaign creation usability hotfix (built 2026-12-05; DEPLOYED 2026-12-04 23:40 UTC: [release](evidence/release/V0394_RC3_MANIFEST.json), [deployment](evidence/deploy/V0394_DEPLOYMENT.json))

Root causes:
- **422 "roles".** The B3 preset filled roles for its six versions. Deselecting them left their roles behind, and the
  server correctly refused the body.
- **Complex form.** One form mixed AI generation and existing-strategy evaluation, with all 29 versions and every
  technical input shown.
- **Fable "not selectable".** The model select reset to the default until a template was ticked. Fable is verified
  in the registry and offered by production. Sonnet is the live-analysis account default, not a research model.

Corrections (no endpoint, table, workflow or adapter added):
- Only the roles of selected versions are sent.
- AI generation asks only for name, instrument, timeframe, model, objective, versions and budget.
  - The templates, the OD-42 evaluation inputs and the limits are resolved and shown with the cost preview.
  - An unresolvable configuration fails closed with the reasons.
  - Overrides sit under Advanced Configuration.
- Existing-strategy evaluation is separate, with versions grouped by recorded organisation.

Image: api `9aa709e9…`, archive `69c8fc22…`, 0 Critical / 82 High, unsigned. Worker and sandbox are unchanged.
- Tests: dashboard 341, backend 180.
- A read-only production check of the resolved inputs and the catalog passed.
- Fable's 30-day-retention requirement on the provider side is unverified.

## 6w. Release v03.9.4-rc4: production AI generation blocker (built 2026-12-05; DEPLOYED 2026-12-05 00:10 UTC: [release](evidence/release/V0394_RC4_MANIFEST.json), [deployment](evidence/deploy/V0394_DEPLOYMENT.json))

**Root cause.** The campaign tick runs in the research worker and checks `generation_status()` there. v03.9.4-rc2
replaced only the api image, so the worker (`28021e2b`) kept `PAID_GENERATION_FROM_UI = False`. As a result, rc-0010
completed at once as "generation unavailable" and was recorded NO_QUALIFIED_CANDIDATE.
- Nothing was spent and nothing ran: no AI request, reservation, factory campaign or job.

**Correction:**
- The worker is rebuilt from the api commit, so one authoritative gate applies in both.
- Unavailable generation is now INCONCLUSIVE / incomplete (`generation_unavailable`), and rc-0010 is re-read that
  way without being rewritten.
- Cancelled campaigns are hidden by default behind "Show cancelled (n)".

Affected containers: api `b9afbb5f…` and worker `5e080c3d…`; the sandbox is unchanged.
- Tests: backend 166, dashboard 23.
- A read-only production check passed.
- rc-0010 cannot be recovered (no failed job); a new campaign is needed after the deployment.

## 6x. Release v03.9.4-rc5: rc-0012 generation incident (built 2026-12-05; DEPLOYED 2026-12-05 00:46 UTC: [release](evidence/release/V0394_RC5_MANIFEST.json), [deployment](evidence/deploy/V0394_DEPLOYMENT.json))

**What happened in rc-0012.** The campaign used Claude Fable 5.2 at effort high. The answer stopped at the
12 000-token cap (8 041 thinking tokens), cost 0.8126 USD, and yielded 0 proposals. The factory ledger recorded the
failure, but `campaigns.ai_step` ignored the failed result that `generator.generate` returned. As a result:
- the request was marked done;
- the campaign ended NO_QUALIFIED_CANDIDATE / complete.

**Correction:**
- The request is now marked failed with its error.
- Completion lists it as the technical failure `generation_failed`, so the campaign reads INCONCLUSIVE.
- Earlier campaigns are re-read from the ledger and never rewritten. rc-0011 is unchanged.

Images: api `02fdefe3…` and worker `7c3b77a9…`; the sandbox is unchanged.
- Tests: targeted backend 173, dashboard 23.

## 6y. Release v03.9.5-rc1: research intelligence (built 2026-12-05; DEPLOYED 2026-12-05 10:06 UTC: [release](evidence/release/V0395_RC1_MANIFEST.json), [deployment](evidence/deploy/V0395_RC1_DEPLOYMENT.json))

This is an operator-approved exception to the feature freeze, limited to research intelligence. It makes five
changes:
- improvement parents are chosen by merit;
- improvement rounds learn from every evaluated version of the campaign;
- initial generations retrieve lessons of earlier campaigns (`techi-history/1`);
- lesson policy 2 uses execution-adjusted gross;
- `techi-generator/6` brings the research capability catalog and time windows.

Generated versions that use research-only capabilities are refused by the MT5 EA (`no_mql5_parity`).

Unchanged: G1–G5, the G2 benchmark, execution costs, trial accounting, budgets, reauth, the firewall rules, the locks
and the schema.

Images: api `e2756079…` and worker `2c4df394…`; the sandbox is unchanged.
- Tests: targeted suites passed, including the pinned v2–v5 contracts, plus 4 new acceptance tests.
- Read-only production check: in rc-0013 the merit order puts C39-06 first; the history retrieves 13 lessons of
  7 kinds from rc-0003, rc-0011 and rc-0013.

## 6z. Release v03.9.5-rc2: adaptive AI output budget (built 2026-12-05; DEPLOYED 2026-12-05 10:53 UTC: [release](evidence/release/V0395_RC2_MANIFEST.json), [deployment](evidence/deploy/V0395_RC2_DEPLOYMENT.json))

Cause of rc-0012 and rc-0015: every generation call used a fixed 12 000 max_tokens, and Fable spends most of it on
thinking.
- Correction: output tokens per effort come from the model registry: low 12 000, medium 24 000, high 48 000, xhigh
  64 000 (thinking included; `max` stays excluded).
- Above 32 000 tokens the child carries an explicit budget override.
- Before any paid call the full worst case is checked against the budget left; when it does not fit, the call is
  refused with the required amount.
- Calls above 21 333 tokens stream.
- An optional single retry runs at twice the limit after a cut-off answer.

Images: api `137e26d3…` and worker `e6bd0cbf…`; the sandbox is unchanged.
- Tests: targeted backend suites and dashboard 342 passed.
- Worst case for one real v6 call: Opus medium 0.82 USD, Fable high 2.61 USD, Fable xhigh 3.25 USD.

## 6za. Release v03.9.6-rc2: research continuation + 25 USD campaign ceiling (built 2026-12-05; DEPLOYED 2026-12-05 12:40 UTC, [deployment](evidence/deploy/V0396_RC2_DEPLOYMENT.json): [release](evidence/release/V0396_RC2_MANIFEST.json); rc1 [superseded](evidence/release/V0396_RC1_MANIFEST.json))

Changes:
- **Allocation:** the initial generation no longer consumes the improvement reserve.
- **Continue Research:** a linked draft continuation (reauth) built from the recorded evaluation, starting from a
  chosen candidate or by merit. Evidence is reused, never re-run; the parent's experiment is used, so nothing is
  counted twice; the earlier campaign is never changed.
- **Multi-generation improvement:** carries a parent-versus-child lineage.
- **Stopping:** deterministic rules, recorded in `outcome.stop`.
- **Budget:** `CAMPAIGN_MAX_AI_USD` is the single campaign ceiling. rc2 raises it from 8 to 25 USD by operator
  decision. The per-call ceiling stays 8 USD, and the ceiling is never a default.

Unchanged: the gates, the benchmark, costs, accounting, the firewall, MQL5 parity and the locks.

Images (rc2): api `6ed8b01b…` and worker `3a9f31cb…`; the sandbox is unchanged. The rc1 digests are superseded.
- Tests: backend 571 plus 4 new acceptance tests plus the budget tests; dashboard 343.

## 7. CI status

- **Blocked:**
  - Workflows `CI` and `Security` exist. Their last runs, on 2026-11-21 22:20 UTC (`techi/development` 862d625),
    failed in 3–4 s because "recent account payments have failed or your spending limit needs to be increased" (doc
    09 §6.1).
  - The Stage 3 push triggered 0 runs.
- **Consequence:** every release from v03 to v03.5.0 was validated only locally.
  - The PostgreSQL tests (approval races, 0018 triggers, JSONB evidence hashing) run only in `security.yml` and have
    not run since 2026-11-21.
  - A developer claim of "maq-api on PostgreSQL 1742 passed" is NOT VERIFIED (doc 10 §3.3).
- **GitHub settings:** Dependabot and secret scanning are off (Stage 3).
- **Decision:** OD-29 (OPEN): A, fix billing before the next push; or B, run CI locally only.

## 8. Plan: releasing v03.5.1-a if the operator approves (PLAN ONLY; nothing here is authorized)

**Preconditions.** Each item needs written operator approval.
1. OD-10 = B: split, with the version name chosen (v03.5.1-a or v03.5.0.1).
2. OD-12 answered:
   - if "EA only", 274f05c is unchanged;
   - if AI-signal PAPER is included too, that is a **different change** and needs its own commit, review and tests.
3. OD-13 answered: the rollback target written in the bundle is v03.5.0 `d615606b`.
4. The A2a gate as sequenced by A0 (doc 16: A1 depends on A2a), or an explicit operator exception. At minimum a
   verified pre-deploy backup.
5. OD-29: CI restored, or a recorded local CI-equivalent accepted.

**Steps.**
1. **Branch.** Create a release branch at 274f05c, which sits on 8cb2d5d on 52ebfc2. Check that
   `git diff --stat 52ebfc2 274f05c` shows only the 9 Part A files plus `docs/PROJECT_STATE.md` (10 files, verified
   2026-11-28). Add one docs commit: a release note stating that the change covers EA `experimental_paper`
   assignments only and that AI-signal PAPER stays at up to 1 %.
2. **Review.** Have someone other than the author review the 274f05c diff (`ea/compile.py`, `ea/service.py`,
   `routes/ea.py`, `Control.tsx`, i18n, `test_ea_bridge.py`).
3. **Regression at that exact commit.** Run:
   - the full maq-api suite on SQLite and **PostgreSQL**;
   - dashboard vitest;
   - ruff and mypy.

   Record the counts. The comparison baseline is 52ebfc2: 3142 / 77 / 0 (doc 10 §3.3).
4. **Build.** Build from a clean clone with `release.py build`, linux/amd64, `dirty: false`. Run the Grype scan and
   compare it with the `d615606b` finding set. Confirm that no engine-only file is in the image. Sign the release if
   B-2 is reopened.
5. **Bundle.**
   - Preflight expects `d615606b` running and schema 0017.
   - Update is an image swap only (the `migrate` job must report no revision change).
   - Postcheck verifies:
     - the locks are True / False / False;
     - schema 0017 is unchanged;
     - `EXPERIMENTAL_DEFAULT_RISK_PER_TRADE = 0.0025` is importable;
     - the label checks accept the current result counts.
   - Rollback is image-only, back to `d615606b`.
6. **Rehearsal.** On an isolated, sanitized copy of the current production DB: upgrade, postcheck, the refusal above
   0.25 % without confirmation (422 `risk_increase_unconfirmed`), the accepted increase with confirmation and
   reauth, rollback, re-upgrade. Do not create an EA portfolio in production for this test.
7. **Deploy.** Only with written approval. The api only: gateway, proxy and postgres unchanged. Take the backup first.
8. **Watch.** At least 30 min, plus 2 scheduled AI cycles. Doc 16 proposes a 24 h watch. **STOP** afterwards.
9. **Records.** Update [CHANGELOG](../CHANGELOG.md), [PROJECT_STATE](PROJECT_STATE.md) and this file. Push the
   release branch; add a tag only if a tag policy is approved. Write a deployment report.

**Not in v03.5.1-a:**
- Part B (0018);
- the promotion UI;
- the D3 gateway fix, which is a separate gateway release (§6);
- any change to the AI-signal PAPER sizing.

## 6zb. Release v03.9.7-rc1: research evolution corrections D1-D5 (built 2026-12-05; DEPLOYED 2026-12-05 22:27 UTC, [deployment](evidence/deploy/V0397_RC1_DEPLOYMENT.json): [release](evidence/release/V0397_RC1_MANIFEST.json), [benchmark v2 comparison](evidence/release/V0397_RC1_BENCHMARK_V2_COMPARISON.json))

Operator-approved corrections after the rc-0016 / rc-0017 / rc-0018 review:
- D1: an evolutionary parent needs the development stage's G5 sample (100) in every development run
  (`qualification.min_trades`, one constant); learning eligibility (30) stays separate. C78-02 (71 trades) can no
  longer become a parent.
- D2: the lineage elite (best eligible version across the campaign and every campaign it continues) is preserved,
  replaced only by a version better on stress net AND random-median excess, carried into continuations, and given one
  bounded extra attempt; inferior variants are never parents. Stop rules, budgets and limits unchanged.
- D3: a mechanism is the entry trigger + exit style; contextual filters and sides are variants; no novelty bonus.
- D4: improvement rounds receive a firewall-checked lineage memory (permitted D fields; across continuations,
  including manual ones); ancestors' lessons come first.
- D5: `techi-random-benchmark/2` (session- and risk-matched) is recorded as a non-gating diagnostic beside v1.
  Offline comparison on the recorded D evidence of C69-01, C74-01, C78-01, C78-02 (all reproduced exactly): no
  candidate exceeds the matched v2 p95; only the bracketed variant (the strategy's own exits) is exceeded, in sample.
  G2 stays v1.

Images (linux/amd64, loaded on techi-bot, `release.py verify` rc 0, 0 Critical): api
`sha256:78672d6347613455fa333191f95600fb03f8757edd544052c5ee24f289cd56c1`, worker
`sha256:6ec8b15d31058979d796c56cabc763ed298d6dd1f57150d7ba98adf6e7df9a0c`, sandbox candidate
`sha256:7a27f51bbf5fd94925eab98b58ac6f8923835758ae9a7951c6d4ead814ad9d59` (needed only for v2 in new evidence).
Tests: backend 1192 passed; dashboard 344 passed. Rollback: api `6ed8b01b`, worker `3a9f31cb`, sandbox `b0a0c9e1`.

## 6zc. Release v03.9.8-rc1: AI improvement failure recovery (built 2026-12-06; DEPLOYED 2026-12-06 00:05 UTC, [deployment](evidence/deploy/V0398_RC1_DEPLOYMENT.json): [release](evidence/release/V0398_RC1_MANIFEST.json))

Production rc-0019: the improvement request for the elite C85-01 (Fable 5.2, effort xhigh) was cut off at 64 000
output tokens (all thinking, input 76 429 tokens), cost 3.1714 USD and produced nothing; retry_on_truncation was not
enabled (and could not raise the limit); the failed call counted as an improvement round and exhausted the elite, so
C85-05 was improved next; the AI failure turned 16/16 backtests with evidence into INCONCLUSIVE.

Corrections: technical attempts are separate from rounds and never use the elite's allowance; one automatic compact
recovery of a cut-off answer (same parent, compact firewall-checked context, half the versions, one effort level
lower, budget checked before any charge, never retried twice); outcomes and the dashboard show AI requests apart from
backtests (older records re-read, never rewritten). Images: api
`sha256:ec12faf8e2b3e91a2114a0cf1463e354db01d06436d61ac014bc0d02e56f724d`, worker
`sha256:b49e0d9ad1d69618a6bab00299a4c59a6d7d2b8e1e1ccd777126979712560b77`, sandbox unchanged `7a27f51b`.
Rollback: api `78672d63`, worker `6ec8b15d`.

## 6zd. Release v03.10.0-rc1: hybrid research H2-H6 (built 2026-12-06; DEPLOYED 2026-12-06 23:48 UTC, [deployment](evidence/deploy/V03100_RC1_DEPLOYMENT.json): [release](evidence/release/V03100_RC1_MANIFEST.json))

One consolidated release of the operator-approved hybrid research phases on top of v03.9.8-rc1: H2 effective round
limits, H3 Pareto evolution (`techi-evolution/2`), H5 prompt layout 2 with a 1-hour prompt cache and measured usage,
H4 `techi-generator/7` parameter spaces with deterministic Python parameter exploration, H6 integration (Pareto
progress, AI round reserve, hybrid continuation of legacy versions, dashboard). Gates G1-G5, benchmark v1 / v2, trial
accounting, budgets, locks and schema 0021 are unchanged; no migration. Images: api
`sha256:70121676a46b0919554af0cf444ad2761a1b31f0e1852858246d795dd4b2addd`, worker
`sha256:0c6d0a794f02cc47aa87b2a20b490e075fe5676df378f54ad2c6b2632523b68d`, sandbox unchanged `7a27f51b`; 0 Critical /
82 High each. Tests: backend 1246 passed, dashboard 350 passed. Rollback: api `ec12faf8`, worker `b49e0d9a` (only
while no hybrid campaign runs: v03.9.8 cannot continue one). Pilot (prepared, not started): hybrid continuation of
rc-0020 from C89-01 ([plan](evidence/hybrid/H6_PILOT_PLAN.json)).

## 6ze. Release v03.10.1-rc1: H9 dataset compatibility (built and DEPLOYED 2026-12-07 01:29 UTC, [deployment](evidence/deploy/V03101_RC1_DEPLOYMENT.json): [release](evidence/release/V03101_RC1_MANIFEST.json))

rc-0021 (first hybrid campaign) produced 2 development candidates whose robustness runs were refused by the engine
(`bar_spread_unsupported`): their spread gate needs a broker bar spread, the robustness dataset is third-party. H9: one
compatibility rule (`StrategySpec.bar_spread_readers` -> `resolution.compatibility`) used by the spec, the planner and
the engine; incompatible runs are never submitted, the stage reads `unavailable`, recovery never schedules them; the
robustness resumption (`POST /research/campaigns/{key}/robustness`) runs only the missing stage on a registered,
compatible D dataset (none registered yet). Images: api
`sha256:fcf89dd5d39f85f2a507355179d13dcf3220674583f1caced33c6e5d108f6ff2`, worker
`sha256:1ad9b5860f85a4ce098e33b2cc76e7358763b06662f18bd14998eb9199a7f519`, sandbox
`sha256:30fec9d828c6652fa39aaee1183e87b0f74b0a43b789f8a737f14cad916f0e57` (engine 98fcf289). History, evidence and
N_raw 407 / N_sel 87 unchanged. Rollback: api `70121676`, worker `0c6d0a79`, sandbox `7a27f51b`.

## 6zf. Release v03.11.0-rc1: overnight sprint consolidation (built and DEPLOYED 2026-12-07 03:23 UTC, [deployment](evidence/deploy/V03110_RC1_DEPLOYMENT.json): [release](evidence/release/V03110_RC1_MANIFEST.json))

MqlRates.spread contract `techi-bar-spread/2` (no numeric change); dataset-aware research (a NEW campaign whose
template or strategy cannot run a planned stage is refused unless the operator explicitly acknowledges an unavailable
robustness stage; capability view; generator capability block; optimizer filter); H7 trading style profiles
(intraday available on M15; scalping and swing unavailable with exact reasons); hybrid technical-cycle fix; H8 native
chain (no research executor EX5 yet); read-only lifecycle trace; dashboard consolidation. Independent review: one
confirmed defect fixed before the build. Images: api `sha256:be0cb415636054409700bd4eb02ded9dc0668720498e2f6a99640b6377703d85`,
worker `sha256:0a9ca6e88666430947182e0b9990153f523b7f2665108a2744f3d199263f800d`, sandbox
`sha256:53624f2b0d67a14dba2593936ee4f80a9527b407ef7419f2b48e1c6cfe002fc9`. History and N_raw 407 / N_sel 87
unchanged. Rollback: api `fcf89dd5`, worker `1ad9b586`, sandbox `30fec9d8`.
