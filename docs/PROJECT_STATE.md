# Project state

Updated 2026-12-04 (v03.9.4, finalization mode). The A0 snapshot and the subsequent scoped production changes are recorded below.

- **Status words.** Components use exists_in_source / built / tested / deployed / configured / operational /
  accepted / superseded / NOT VERIFIED. Phases use the A0 classes. Decisions are OPEN unless a written approval is
  cited.
- **Evidence.** `work/…` paths are restricted local evidence on the operator's Mac and are not in Git.
- **Related documents.** Release history: [CHANGELOG](../CHANGELOG.md). Release pipeline and blockers:
  [RELEASE_STATUS](RELEASE_STATUS.md). Pending work: [PENDING](PENDING.md). Governance: [GOVERNANCE](GOVERNANCE.md).
  Gold Bot EA state: `GOLD_BOT_PROJECT_STATE.md` in the Gold Bot repository (`docs/`).

## 1. Governance status

| Item | State | Evidence |
|---|---|---|
| A0 Full System Audit | **PASS** (2026-11-30): incident-specific waivers of I-01, I-03 and I-04 granted subject to the documented residual-risk checks ([SECURITY_AND_RISK §4](SECURITY_AND_RISK.md#4-process-incidents-and-the-hold-out-statement)). The hold-out is not untouched. | `work/a0-full-system-audit/21_A0_FINAL_ACCEPTANCE_REPORT.md` §1, §6 |
| Operator decisions OD-01..OD-35 | OD-25 A (local code and tests); OD-03 closed; OD-04/OD-05 dispositions; OD-20 decided; OD-06 A and OD-23 A approved; OD-26 approved for the UI-1 rc2 deployment (2026-11-30) | [Decision register](phase-3/DECISIONS.md#od-25) |
| Protected hold-out | Never evaluated and never used for selection or tuning, but **not untouched** (I-01, I-08). The boundary is contested (C-02 → OD-06). | doc 21 §3; `findings.json` C-02 |
| A2a.1 Stage 1 (inventory) | PASS | A2a.1 Stage 4 brief §2 |
| A2a.1 Stage 2 (external backup) | CONDITIONAL PASS: unencrypted by operator choice; secret-bearing items excluded | same |
| A2a.1 Stage 3 (private Git sync) | PASS. 38/38 AQ local branches equal GitHub at Stage 3 (the local docs branch `techi/docs` created in Stage 4 is not pushed); no tags; 0 Actions runs | same; `git for-each-ref` (local = `origin/*`) |

### Wave 1 development integration

The operator accepted all four changes for development integration on 2026-11-28. GitHub
merged them into `techi/development` from baseline `df4b8c1`.

| Scope | Implementation | Development merge | Prior targeted tests |
|---|---|---|---|
| Verified off-VM backups and isolated recovery | `ef780d9` | `407cbe2` | 125 passed, 2 skipped |
| Least-privilege host tooling | `97b5ed3` | `9bda995` | 61 passed |
| D3 MT5 clock correction (OD-25 A) | `f129659` | `3423d23` | 269 passed |
| UI-1 read-only operational state | `10edb53` | `c46ec3a` | 139 Python and 53 dashboard tests passed |

The 647 prior passes were reused. The combined tree passed 98 targeted checks for route
classification, Compose configuration and trading locks, plus shell syntax, shared
documentation and diff checks. The published implementation tree matches the tested tree.
GitHub Actions jobs stopped before executing steps. CI billing (OD-29) remains open.

Pending operational work includes OD-02 local backup activation and off-VM destination, OD-03 through OD-05
production host changes, OD-26 UI-1 deployment authorization, and D3 deployment and
operational acceptance. Ubuntu RMM and
administrative recovery remain NOT VERIFIED. A0 remains CONDITIONAL PASS. The Wave 1
acceptance covers development integration.

### Temporary local backup (OD-02)

**TEMPORARY LOCAL BACKUP APPROVED** on 2026-11-28. Full Application Backup and the
read-only Backup & Recovery dashboard section exist in source. The policy is daily at
03:00 UTC on the existing backup timer, local destination `/var/backups/techi`, five-day
retention and a two-set minimum. The runtime state snapshot was reported empty by the
operator. The full runner also requires a populated explicit inventory, database globals
and release recovery evidence. The installed inventory and exact image bundle were verified. A production full backup and
permission-preserving restore remain NOT VERIFIED. Cleanup starts in preview mode.

Targeted verification passed 146 Python tests on macOS, both tmpfs cases in isolated
Linux and seven dashboard tests. A separate isolated PostgreSQL 18.7 dump contained the
synthetic database role and table ACL, with a matching SHA-256.

The host service and API/dashboard update require separate deployment approval. OFF-VM BACKUP
and production disaster recovery acceptance remain pending.
[Deployment procedure](../deploy/runbooks/disaster-recovery.md#temporary-local-backup-od-02).

### OD-02 controlled production activation preflight

Stage A stopped before host changes on 2026-11-28. The operator authorized only the
backup service. The required full application inventory and status record were absent.
No full backup, cleanup preview, image-recovery rehearsal or database restore ran.

At 17:58 UTC the backup destination was a mounted ext4 volume with 15,300,648,960 bytes
available. The staging filesystem at `/run` had 1,554,866,176 bytes available. The
existing persistent timer still used the six-hour schedule. Its next observed run was
18:17:13 UTC. The API, gateway, proxy and PostgreSQL containers all reported healthy.
The API reported lock constants True / False / False. Existing service files, timer and
rollback materials were left in place.

The local backup image candidate `d63b5fc` changes only the PostgreSQL backup script on
the existing backup source baseline. It uses the same immutable PostgreSQL base observed in
production. Image digest `sha256:52532d0baa8bb2da205bd6c7288db40e79e42f2d90edee014aee67509d20d3cf`.
Host-tool fix `4331e6d` recognizes verified OCI manifest digests in Docker archives. Three
focused checks and both candidate archives confirmed the compatibility fix. The verified exact-image recovery archive is recorded below.

Stage B candidate `99417a7` is based on the running API commit `52ebfc2`. It contains the
authenticated backup status GET route, read-only metadata overlay and Backup & Recovery
section. The scoped diff contains no database schema, trading, gateway or backup-runner
changes. Nine API checks, seven dashboard checks and the dashboard build passed.
Image digest `sha256:18869ca9a2513c9ec2c0543e6c554a6551b16d6865c3a285f01fa000fea81cae`.

Both candidate archives passed local SHA-256, image reload and Grype 0.121.2 verification
with zero Critical matches (backup 25 High, API 82 High). The dashboard requires the host
status feed and its read-only overlay, and its deployment requires separate approval.

Blocker resolution on 2026-11-28 validated 202 distinct inventory files (236,385,301 bytes),
the actual Compose overlay set, the four running image IDs, and PostgreSQL role, ACL and
scheduler catalog metadata in read-only transactions. The empty API volume was confirmed.
The inventory indexes gateway binaries and selected persistent files, the proxy policy and
public certificates, and systemd and firewall files. The operator confirmed that separate
recovery custody of the Caddy internal CA signing keys is NOT VERIFIED. Full recovery scope
therefore remains incomplete. The public certificate fingerprints were recorded separately.

The separate operator-workstation image archive contains the exact four installed images
and the scoped backup-job image. The gzip and AGE archive is 1,012,046,982 bytes with
SHA-256 `c2b79ca6f44ad856b2ae71ec793de6ef2025427a4b35a593b2f1cb7f4c9df5f4`. The exact
ciphertext was decrypted and reloaded into a fresh network-isolated Docker daemon using a
disposable in-memory verification recipient. The MT5 image ID matched and the original
PostgreSQL OCI index and its installed linux/amd64 manifest both matched. No production
decryption key was used. The protected archive is stored separately from nightly retention.
Production placement remains pending activation.

At 20:31 UTC the existing backup volume had 15,291,535,360 bytes free and 274,939,904 bytes
used. Runtime tmpfs had 1,554,878,464 bytes available. The planned minimum for each nightly
staging and destination check is 1 GiB. The candidate checks were reused. The backup scan's
25 High matches were in Alpine libcrypto3, libssl3 and libxml2. No candidate was rebuilt.
The candidate metadata mount was rendered read-only with automatic host-path creation
disabled. The legacy timer remains in operation. Full activation awaits verified Caddy CA
custody and written approval for the exact backup digest and host correction. No deployment,
cleanup activation, database changes or container restarts occurred.


### Operator architecture decision (2026-11-30)

The operator decided OD-20: TECHI Agent Quant remains a centralized, Docker-first, integrated trading and research
platform. A permanent dedicated Windows Research VM is not an approved architectural dependency. Windows may be used
by the operator for manual native MT5 testing, EA compilation, Strategy Tester validation and compatibility tests.
Phase A3 keeps its id and becomes the Integrated Research Engine
([design](architecture/INTEGRATED_RESEARCH_ENGINE.md)). OD-21 is superseded. OD-09, OD-22 and the B6 EA location stay
OPEN. No implementation, VM, account, deployment or gate change is approved by this record. M-17 is no longer closed by
A3 and needs a new owner disposition.

### UI-1 release preparation (2026-11-30)

The operator paused the NPM migration (preparation artifacts kept, OD-02 deferred, Caddy operational) and approved
OD-26 for offline UI-1 development and release preparation only. UI-1 is integrated in development (`657f0b0`,
QA fixes `ac7562f`). The production-compatible release candidate `v03.5.0-ui1-rc2` (tag `rc/v03.5.0-ui1-rc2`) is built
on the running API baseline `52ebfc2` without a migration and passed independent QA with nits
([RELEASE_STATUS §6a](RELEASE_STATUS.md#6a-ui-1-release-candidate)). **Deployed to production on 2026-11-30 at
12:38 UTC** after the G0 decisions and the written deployment approval. Only the API container changed; schema 0017;
trading locks unchanged; the rollback image `d615606b` stays installed. **AQ #16** (session-touch throttle and
PostgreSQL timeouts) followed at 13:25 UTC as `v03.5.0-ui1-perf1-rc1` under an operator-approved narrow A2 P0
exception ([RELEASE_STATUS §6b](RELEASE_STATUS.md#6b-aq-16-performance-release-candidate)); rollback is rc2. #16
remains open for `log_lock_waits`, the research cache and a production load test. **AQ #14:** `techi-healthcheck` and
its 5-minute timer are installed (13:44 UTC). All 9 checks pass. Alerts go to the journal and the outbox; the email
sender (OD-27) is not configured yet ([RELEASE_STATUS §6c](RELEASE_STATUS.md#6c-host-monitoring-aq-14-installed-2026-11-30)).

### Passkey sign-in and NPM access (OD-36 A, 2026-11-30)

- **NPM:** the operator moved dashboard access behind the central NPM: `https://quant.techi.com.al` (Let's Encrypt
  `*.techi.com.al`, valid to 2027-02-05; NPM `10.5.50.79` → API :8000, source-restricted). The Caddy IP edge
  `https://10.5.50.215:8443` stays available. Verified read-only 2026-11-30.
- **OD-36 A approved:** passkey (WebAuthn) sign-in, implemented on `techi/development` with the lockout threshold 10 and
  safe recovery ([PASSKEY_DESIGN](phase-3/PASSKEY_DESIGN.md) §8–9). **Not deployed**: release candidate A7 RC7 awaits
  a separate operator approval ([RELEASE_STATUS §6e](RELEASE_STATUS.md#6e-a7-releases-2026-11-30)).
- **M-28 / OD-35 (read-only):** all home clients appear as the router address `10.5.50.1`; through NPM a client-sent
  `X-Real-IP` sets the client address the API sees (rate-limit evasion, client-chosen session/audit address; no
  privilege). Recommended NPM change recorded in [OD-35](phase-3/DECISIONS.md#od-35); not made.

### A7 milestone and AI cost optimization (2026-12-01)

- **A7 implementation milestone finalized.** In production (RC8): read-only AI diagnostics, decision snapshots,
  AI cost & usage with budget warnings, replay and cost views, passkeys. The intelligence package (counterfactual,
  V2 prompts, Fusion V3, shadow, learning gate) stays offline.
- **Cost optimization:** configuration epochs E0 → E1 (prompt cache) → E2 (compact context, all four agents) since
  2026-12-01 00:51 UTC ([RELEASE_STATUS §6f](RELEASE_STATUS.md#6f-a7-ai-cost-optimization-configuration-epochs-2026-12-01)).
  The Claude cache is OFF again: the 5-minute TTL never meets the next run.
- **Unchanged:** OD-07 open; protected evidence monitoring only. PILOT1, EXP2, M-28, OD-02 and the e-mail sender
  are deferred. The delivery workflow (dev environment, `delivery.py`, `techi-deploy`) is accepted by the operator.

### A3 Integrated Research Engine (development, 2026-12-01)

- **IRE-2** (job specification and `research_jobs` queue) and **IRE-1** (`research-engine` image with runner and
  broker) are implemented on `techi/development` only. Nothing runs in production; the release line has no
  research code.
- The hold-out is enforced at the job window, the dataset, warm-up, execution and the result. A synthetic golden job
  is reproduced byte for byte in the container (network none).
- Recorded campaign trials overlap the protected window (M-10): their reproduction waits for OD-07.
- **IRE-5** (`techi-research-evidence/1` contract, generator and validator) is implemented on development: Docker
  and native MT5 evidence, never equivalent, with tamper and duplicate detection and the hold-out checks.
- **IRE-4** (manual Windows package builder and checker, PowerShell 5.1 collector, seal into
  `techi-research-evidence/1`) is implemented on development with synthetic tests; Windows acceptance is manual.
- **IRE-3** (`ea_build` job and EX5 allow-list) is implemented on development:
  - lab image and lab prefix copied read-only with approval;
  - one lab compile on techi-bot gave 0 errors / 0 warnings;
  - accepted under the revised criterion (operator, 2026-12-01): compile, integrity and provenance;
  - binary reproducibility NOT MET (`0629955b` vs `11ad7e4d`), functional equivalence NOT VERIFIED, cause not
    established;
  - rebuilt binaries are not authorized.
- **IRE-7** is DONE (PASS), 2026-12-01:
  - fresh native run `ire7-s01-todate-002`, sealed as evidence `a55f0b79`;
  - **ToDate is exclusive** (`[FromDate 00:00, ToDate 00:00)` server time);
  - evidence integrity PASS, engineering PASS, profitability not a qualification;
  - attempt 1 is preserved supplementary evidence only.
- **IRE-6** is recorded FAIL: the Wine tester needs an account and broker data, both excluded. Native Windows stays the
  fallback.
- **A3** is COMPLETE (CONDITIONAL PASS), development only. The condition: IRE-1 campaign-digest reproduction waits for
  OD-07.
- **A4-1** (research evidence importer) is DONE on development (2026-12-01), verified on PostgreSQL 18.7, not
  deployed:
  - migration 0020 adds append-only tables;
  - `a55f0b79` is imported, and W8 S01/S02 are recorded as `LEGACY_UNVERIFIED`;
  - the read-only API is in place.
- **OD-10 and OD-26 (UI-4)** decided 2026-12-01:
  - the UI-4 Research Dashboard is on development;
  - promotion is off by switch;
  - attribution foundation in code; migration 0021 is only a proposal.
- **`v03.6.0-rc1` is DEPLOYED** (2026-12-01 16:03 UTC; image `00af9808`, schema `0020_research_evidence`):
  - `dbroles` 25/25;
  - `a55f0b79` imported in production;
  - per-provider compact active (Claude, Gemini, DeepSeek; GPT standard);
  - promotion off, locks unchanged;
  - observation clean ([RELEASE_STATUS §6h](RELEASE_STATUS.md)).
- The rollback to RC8 needs a guarded schema downgrade first.
- **`v03.6.1-rc1` is DEPLOYED** (2026-12-01 17:23 UTC, `c7c80ace`, schema 0020; backup and restore of the store verified):
  - evidence storage in `api_state` with the reviewed overlay (API uploads);
  - multi-terminal foundations (`/terminals`, fail-closed routing, not wired to execution).
- **Multi-terminal MT-1..MT-3 on development** (2026-12-01; not deployed; production stays at schema 0020):
  - migration `0021_trading_terminals` (revision 2, the accepted baseline): five tables, guards, append-only, FKs
    after the gateway_id check, protected downgrade; `dbroles` 31/31 on PostgreSQL 18.7;
  - `maq_api.execution_ledger`: audited DEMO bindings, idempotent deals and orders, fresh identity-checked snapshots;
    nothing is wired to execution;
  - `GET /terminals/{id}` and the dashboard page `/terminals`; missing data is shown as unavailable;
  - account risk limits are declared only (`enforced = false`); the current risk settings are unchanged.
- **MT-4** prepared, not installed: [MT4_SECOND_TERMINAL.md](architecture/MT4_SECOND_TERMINAL.md) (operator decisions D-1..D-8).
- **v03.7.0-rc1 DEPLOYED** (2026-12-02, [RELEASE_STATUS §6k](RELEASE_STATUS.md)):
  - api `89686e32`, schema 0021, dbroles 31/31;
  - primary gateway kept on `b455c49a` (D3 gate);
  - `ea-scalping` installed read-only; its first broker login is blocked (invalid account; operator to verify the
    credentials);
  - egress firewall defect fixed (incident without lasting impact).
- **v03.7.2-rc1 DEPLOYED** (2026-12-02 10:57 UTC, api `6bdce115`): Settings > MT5 accounts is the one place to connect, with a tab per terminal; ea-scalping first DEMO login pending.
  - 2026-12-02 12:10 root-cause fix dd8ea75 applied on the host ([Common] Login/Server written; MT5 now picks the account at start). Startup 1 stopped at the Login dialog: the first login never saved the password (KeepPrivate missing). No authentication attempt; restart not performed. Fix 2a5a2c2 (KeepPrivate=1) prepared; it needs operator authorization and one new first login (#25).
  - 12:34 2a5a2c2 applied: the first login and the normal start authenticated automatically (password persistence fixed; IPC, balance and quotes pass). Two checks failed: the stored "investor" credential is the trading password (`trade_allowed` True), and the api cannot reach the ea gateway over TLS (its CA lacks keyUsage; fix d22513f). mt5-ea stopped at 12:36. Next: the operator replaces the credential, the ea TLS is reissued, then a new first login (#25).
  - 13:20 ea TLS reissued (d22513f) + controlled restart: automatic login, gateway TLS and authenticated reads, IPC, balance and quotes pass; 5-minute observation clean. Open: the stored credential is still a trading password (`trade_allowed` True); dashboard account status (v03.7.3).
- **v03.7.3-rc1 DEPLOYED** 2026-12-02 14:16 UTC (`769e324`, image `2d907c57`; the ea account shows connected since 14:16:43; defect: primary shown as not connected, fix 1e23cf9 = rc2)
- **v03.7.3-rc2 DEPLOYED** 2026-12-02 14:27 UTC (`1e23cf9`, image `bd5df3aa`): primary's phase from its activation; 5-minute observation clean. Open: ea investor credential (#25).
- **v03.7.3-rc3 DEPLOYED** 2026-12-02 14:44 UTC (`e546a35`, image `9f270340`): primary bound to its active account *****361 when observed live (14:45:04); both accounts show connected with their terminal. Open: ea investor credential (#25).
- **Multi-Terminal technical connectivity ACCEPTED** by the operator 2026-12-02 (v03.7.3-rc3); #25 stays open only for investor-only authentication acceptance (no broker authentication today).
- **A5 Research Learning Engine IMPLEMENTED** 2026-12-02 (467ff26, not deployed): OD-09/16/17/18/19 decided by the operator and implemented; Docker validator tested in development (network none, read-only, no capabilities, write-once). Blocked: V spans and the first v2 iteration (A6 data), validator production install, paid agents. See docs/phase-3/A5_RESEARCH_LEARNING_ENGINE.md.
- **v03.9.3-rc1 DEPLOYED** 2026-12-04 14:20 UTC (`57d790d`, api `6194a23b`): automated strategy lifecycle live for existing strategies (campaigns from Research > Backtest jobs; G2 sealed in every research run; robustness on HistData D 2018-2021 `ds-de3dd4a1e426080f`); AI generation/improvement and exploratory PAPER stay unreleased; B3 wave 1 preset ready, not started. N_raw 271, N_sel 19.
- **B3 wave 1 run rc-0002** 2026-12-04 15:44-15:47 UTC: 4 of 12 backtests succeeded (H3-SPB, H3-SPB-V1: G1/G2/G3 fail); 8 H5/H1 jobs failed technically (timeframe resolution; IC Markets Memorial Day 2024 early close counted as missing data). Recorded `NO_QUALIFIED_CANDIDATE`, re-read as INCONCLUSIVE by rc2. N_raw 275, N_sel 21.
- **v03.9.4-rc1 DEPLOYED** 2026-12-04 22:35 UTC (`bfd093b`, api `5921debb`, worker `28021e2b`, sandbox `b0a0c9e1` unchanged): integrated consolidation (OD-44 development learning; OD-45 C1 one orchestrator/generator/spending authority, C2 eight-area UI, C3 PAPER compatibility); 5-minute observation clean.
- **v03.11.0-rc1 DEPLOYED** 2026-12-07 03:23 UTC (`3548c79`, api `be0cb415`, worker `0a9ca6e8`, sandbox `53624f2b`, engine eee07309; backup verified first; observation clean; no migration): overnight sprint (spread contract techi-bar-spread/2, dataset-aware research with explicit acknowledgement, H7 trading style profiles, hybrid technical cycles, H8 native chain, lifecycle trace, dashboard consolidation). H9.2 registration BLOCKED (GUI CSV without export header). N_raw 407, N_sel 87.
- **v03.10.1-rc1 DEPLOYED** 2026-12-07 01:29 UTC (`e4c5cc1`, api `fcf89dd5`, worker `1ad9b586`, sandbox `30fec9d8`, engine 98fcf289; backup verified first; observation clean; no migration): H9 dataset compatibility (one rule; incompatible runs never submitted, stage `unavailable`, not recoverable) and robustness resumption. rc-0021: 2 development candidates (C95-01-O93E4CC, -OD80B9D), robustness unavailable (needs broker bar spread). N_raw 407, N_sel 87.
- **v03.10.0-rc1 DEPLOYED** 2026-12-06 23:48 UTC (`730cff1`, api `70121676`, worker `0c6d0a79`, sandbox unchanged; backup verified first; observation clean; no migration): hybrid research H2+H3+H5+H4+H6 (effective round limits, Pareto evolution, prompt layout 2 + 1-hour cache + measured usage, techi-generator/7 parameter spaces with deterministic Python exploration, integration and dashboard). N_raw 379, N_sel 73 unchanged; pilot prepared, not started (operator).
- **v03.9.8-rc1 DEPLOYED** 2026-12-06 00:05 UTC (`7ed4696`, api `ec12faf8`, worker `b49e0d9a`, sandbox unchanged; backup verified first; observation clean): AI improvement failure recovery after rc-0019 (technical attempts apart from rounds, automatic compact recovery of a cut-off answer, AI failures apart from backtests).
- **v03.9.7-rc1 DEPLOYED** 2026-12-05 22:27 UTC (`25ce5b1`, api `78672d63`, worker `6ec8b15d`, sandbox `7a27f51b`; backup verified first; observation clean): research evolution corrections D1-D5 (G5 parent sample, elite preservation, mechanism = trigger + exit, lineage memory, non-gating benchmark v2); rc-0016..rc-0018 reviewed: N_raw 359, N_sel 63.
- **v03.9.6-rc2 DEPLOYED** 2026-12-05 12:40 UTC (`2bb2006`, api `6ed8b01b`, worker `3a9f31cb`): research continuation (initial / improvement allocation, Continue Research from a chosen candidate or by merit with evidence reuse, multi-generation lineage, deterministic stopping); campaign AI ceiling 8 -> 25 USD by operator decision, per call 8 USD, default 5 USD; pre-deployment backup verified; observation clean; N_raw 339, N_sel 53.
- **v03.9.5-rc2 DEPLOYED** 2026-12-05 10:53 UTC (`c4d292c`, api `137e26d3`, worker `e6bd0cbf`): adaptive AI output budget after the rc-0012 / rc-0015 cut-offs: registry policy low 12 000 / medium 24 000 / high 48 000 / xhigh 64 000 output tokens (thinking included), explicit override above 32 000, full worst-case check before any paid call, streaming above 21 333, opt-in single retry; verification and 5-minute observation clean; N_raw 323, N_sel 45.
- **v03.9.5-rc1 DEPLOYED** 2026-12-05 10:06 UTC (`84607f7`, api `e2756079`, worker `2c4df394`): research intelligence (operator-approved freeze exception): merit-based improvement parents, campaign-wide and cross-campaign learning (techi-history/1), lesson policy 2, techi-generator/6 research catalog for research campaigns, MQL5 parity guard in the EA. Functional verification and 5-minute observation clean; N_raw 311, N_sel 39; next campaign by the operator.
- **v03.9.4-rc5 DEPLOYED** 2026-12-05 00:46 UTC (`609bc9a`, api `02fdefe3`, worker `7c3b77a9`): a recorded failed generation call is a failed request and an INCONCLUSIVE campaign; rc-0012 (Fable 5.2, answer cut off at 12 000 tokens, 0.8126 USD) reads INCONCLUSIVE, rc-0011 unchanged; N_raw 295, N_sel 31; observation clean.
- **Autonomous research FUNCTIONALLY ACCEPTED** (rc-0011, 2026-12-05): AI generation through the factory, 2 improvement-round versions, base + stress screens, ranking, 0.55 USD; result NO_QUALIFIED_CANDIDATE. C1–C3 (OD-45) complete. Separate and open: financial qualification and production robustness acceptance.
- **v03.9.4-rc4 DEPLOYED** 2026-12-05 00:10 UTC (`e3635e6`, api `b9afbb5f`, worker `5e080c3d`): the worker had kept the pre-release generation gate (rc-0010 completed as generation unavailable, nothing spent); api and worker now run one revision with the gate True; unavailable generation reads INCONCLUSIVE; cancelled campaigns hidden by default; 5-minute observation clean.
- **v03.9.4-rc3 DEPLOYED** 2026-12-04 23:40 UTC (`0828b7e`, api `9aa709e9`): campaign creation hotfix (roles 422 after the B3 preset, simple AI-generation form with resolved configuration and cost preview, strategies grouped, model choice kept; Claude Fable 5.2 selectable, its 30-day retention requirement unverified); 5-minute observation clean.
- **v03.9.4-rc2 DEPLOYED** 2026-12-04 22:45 UTC (`caf3228`, api `ebfb478b`): paid AI generation released for research campaigns (`PAID_GENERATION_FROM_UI` True; reservations, parent budget lock, paid-call gates, reauth and firewall unchanged). No campaign running; the first autonomous pilot (M15 v0.4, D only, 5 USD) is prepared for the operator to create and start from Strategy Research. B3 hypotheses: registration plan ready, operator action (dashboard console, existing route). **FEATURE FREEZE / FINALIZATION MODE** from 2026-12-04 (AGENTS.md). Candle recording and exploratory PAPER off until an eligible candidate exists; controlled DEMO, autonomous broker execution and REAL disabled. [record](evidence/deploy/V0394_DEPLOYMENT.json)
- **v03.9.3-rc2 DEPLOYED** 2026-12-04 16:43 UTC (`1a593ec`, api `1e9e6563`; corrective, OD-43; acceptance clean, N_raw 275, N_sel 21; recovery of rc-0002 ready, started by the operator)
- **B3 wave 1 complete** (recovery rc-0003, operator start 16:54 UTC, completed 16:56): 8 of 8 recovered jobs succeeded (attempt 2; no gap refusal, M15 resolved from M5). Complete evaluation: `NO_QUALIFIED_CANDIDATE`; all six B3 versions rejected (H5-VEX-V1 passed G1/G2 at base, +839.42, but failed combined_stress G1/G2/G3). N_raw 283, N_sel 25 (the OD-42 totals).: timeframe resolution, documented IC Markets holiday closures, outcome semantics, linked recovery of failed jobs ([root cause](phase-3/B3_RC0002_ROOT_CAUSE.md)).
- **v03.9.2-rc1 DEPLOYED** 2026-12-04 13:07 UTC (`91c15a4`, api `89ee6743`): G4 resolution live (OD-39..OD-42): N_sel 19 binds G4 (N_raw 271 reported), one session calendar, stage policy with G4 diagnostic before formal PAPER; all versions at research_eligible. **Mandatory dependency of automated Strategy Factory orchestration: a G2 random benchmark in the research engine** (see PENDING §0). [RELEASE_STATUS §6r](RELEASE_STATUS.md).
- **v03.9.1-rc1 DEPLOYED** 2026-12-04 11:40 UTC (`27ee76a`, api `c9c1f2e1`): the dashboard selects strategies, datasets and Raw/Standard costs by name; the research worker runs sandboxes only through the root host launcher (no Docker socket); IS ICMarkets 2024-2025 development dataset registered (`ds-1a6e3a55e5c10bfa`). Financial campaigns not started. [RELEASE_STATUS §6q](RELEASE_STATUS.md).
- **Production research worker RUNNING** 2026-12-04 10:40 UTC (OD-09): queued backtests run one at a time in a network-none sandbox on techi-bot; synthetic smoke job passed, evidence visible in Research; N_raw 271. Standard cost profile not runnable yet. [RELEASE_STATUS §6p](RELEASE_STATUS.md).
- **v03.9.0-rc3 DEPLOYED** 2026-12-04 10:03 UTC (`56849cf`, image `8336b1fb`; unsigned under OD-38): A6 span firewall live; 47 HistData D datasets (2018-01..2021-11), cost profiles cp-0001 Raw / cp-0002 Standard (7 USD RT provisional) and the 6 B3 strategy versions registered; candidate V reserved, not validation-eligible; N_raw 271. Research engine worker not installed in production (OD-09). [RELEASE_STATUS §6o](RELEASE_STATUS.md).
- **v03.8.0-rc2 DEPLOYED** 2026-12-02 16:35 UTC (`7a4b82c`, image `9134dac0`): A5 in production; rc1 (16:15) was rolled back at 16:17 because diagnostics refused native evidence with side 1/-1 (fixed). A6 started.
- **A6 Historical Data Infrastructure IMPLEMENTED (dev, not deployed)** 2026-12-02: dataset manifests and register, cost register, first v2 protocol draft, Research > Data, techi-bot capacity assessment (8 vCPU, 15.6 GB RAM, 27 GB free). No 2018-2023 data exist yet: operator export required (OD-34).
- **A6 alternative tick acquisition (dev, not deployed)** 2026-12-03: MT5 exports returned no 2018-2023 ticks. Dukascopy BLOCKED (free endpoint 429; bulk route is paid AWS S3 Requester Pays; terms forbid automated download without consent). HistData AVAILABLE: XAUUSD 2018-01 downloaded and verified (3,326,569 bid/ask ticks, 0 duplicates; constant 0.35 USD markup, never a cost; fixed-EST clock unverified), 30,468 M1 bars derived, not registered. 2018-2023 estimate 1-3 GiB originals. OD-33 ea-scalping statement registered as operational-only baseline (commission unverified). Bulk 2018-01 → 2023-12 stored on techi-bot `/srv/techi/research-acquisition` by the one-shot job with RC v03.9.0-rc1 (`6096f6b9`, not deployed): 72 months, 67 verified, 5 quality_failed (one backward step on the last Sunday of each October 2019-2023: the source clock is not fixed EST), originals 1.58 GiB. Clock resolved 2026-12-03 (A6 §10): the source is America/New_York until 2018-11 and UTC-5/UTC-4 on the EU schedule from 2018-12 (not fixed EST); the October step is an exact duplicate hour (marked, excluded from bars). Rule techi-histdata-clock/1 in RC v03.9.0-rc2 (`e60f6284`, not deployed or signed): 72/72 re-verified, 0 quarantined, 2023-02..07 incomplete (51-159 h outages per month).
- **v03.7.1-rc1 DEPLOYED** (2026-12-02 10:08 UTC, api `61d747b1`; host lifecycle service active; ea-scalping first DEMO login pending from the dashboard): dashboard account management
  per terminal, retry control, account-number redaction, narrow host lifecycle (restart, sealed one-time first login).
  Gateway `b455c49a` and schema 0021 unchanged. [RELEASE_STATUS §6l](RELEASE_STATUS.md).
- **Development `5fd2f70`:** per-terminal account management through the existing MT5 account workflow (investor
  passwords, per-terminal bind / connect / disconnect). Not deployed.
- **v03.7.0-rc1 built and container-verified** (2026-12-02; NOT deployed):
  - api `89686e32` (schema 0021) and gateway `38c2ee96` (D3 plus `/deals`);
  - read-only deal history;
  - the second-terminal package (prepared, not installed);
  - ADR-0022 (Proposed); decisions D-1..D-8 (OD-37; D-1 completed: a dedicated IC Markets Raw Spread DEMO account,
    not connected);
  - [RELEASE_STATUS §6j](RELEASE_STATUS.md).
- **MT-5 on development** (2026-12-01; not deployed): one gateway configuration and one independent read-only monitor per
  terminal (primary still from the market monitor), heartbeat and disconnection tracking, fail-closed identity (stale,
  mismatch, unavailable, REAL), permissions = global locks AND terminal, reconciliation and attribution by magic,
  opt-in snapshot recording (off), dashboard status. Verified against two isolated gateway apps. Production migration
  0021 runbook prepared: [deploy/runbooks/migration-0021.md](../deploy/runbooks/migration-0021.md) (not executed).
([PENDING §A3](PENDING.md#a3-integrated-research-engine)). A2 P0, OD-07 and the execution gates are unchanged.

### Current operator direction

On 2026-11-29 the operator deferred OD-02 production activation until centralized
NPM migration is complete. OD-02 remains OPEN. The existing six-hour backup timer
was active on the last check. Caddy remains operational. The external proxy API
listener and source firewall are staged for connectivity testing, while the actual
central NPM source and end-to-end HTTPS remain unverified. Cutover and Caddy
retirement need separate approval. The previous local NPM trial was removed.

OD-03 is closed. The operator directed removal using working SSH and direct Ubuntu
access if needed. Independent Hyper-V console login was not tested. RustDesk 1.4.6,
its service and residual configuration were removed. No RustDesk process or listener
remained. A fresh SSH connection with sudo passed. TECHI Agent kept the same PID and
an established TCP connection, the original four production containers remained
healthy, and the backup timer and firewall units were active. The exact rollback
package and the verified encrypted configuration archive are held outside Git.

OD-04 retains the required TECHI Agent. The targeted read-only check identified
`techi-agent.service` and its running `techi-agent` executable. The process had an
established TCP connection and ran as root with effective capabilities. The unit
had no NoNewPrivileges, filesystem protection or private device restriction.
Remote-command capability and full end-to-end functionality remain unverified.
OD-05 preserves SSH key authentication and existing administrative access.
Any new account or SSH/sudo policy change requires distinct approval. OD-28
remains OPEN. A2 P0 remains incomplete.

The exact gateway base was recovered and the D3 candidate was built offline
from `3423d23`. OCI checks, isolated archive reload and the targeted Wine
probe passed. The exact D3 deployment was conditionally approved. Security and rollback checks passed, but A2 P0 remains incomplete and no D3 exception is recorded. Deployment and operational acceptance remain pending.
See [RELEASE_STATUS §6](RELEASE_STATUS.md#6-gateway-d3-deadline-2027-03-14).

## 2. Production: v03.5.0 (deployed 2026-11-26)

Production is one on-prem Hyper-V VM (Ubuntu 26.04.1 LTS, 8 vCPU, 15 GiB RAM) running a Docker Compose stack
(`work/a0-full-system-audit/01_VERIFIED_SYSTEM_INVENTORY.md` §1).

| Container | Image | Deployed commit | Running since (UTC) | Evidence |
|---|---|---|---|---|
| `techi-api-1` (api + dashboard) | `d615606bb10d` = `techi-api:52ebfc2b9093` | **52ebfc2** (label `org.opencontainers.image.revision`) | 2026-11-26 08:49:50; healthy; 0 restarts | doc 10 §1 |
| `techi-mt5-1` (MT5 terminal under Wine + gateway) | `b455c49a59e9` = `techi-mt5:f397d0bfd24f` | **f397d0b** | 2026-11-26 09:24:03 | doc 10 §1; `work/reports/V0350_GATEWAY_AND_EA_ACCEPTANCE_REPORT.md` §0 |
| `techi-proxy-1` (edge) | `f48b9959c37a` = `techi-edge:448b5f3` | 448b5f3 (D-59) | 2026-11-16 | doc 10 §1 |
| `techi-postgres-1` | `postgres:18.7-alpine` (PG 18.7) | — | 2026-11-16 | doc 10 §1 |
| `techi-backup` (systemd timer + one-shot container) | `techi-backup:fb5683d8f483` | fb5683d | every 6 h; last success 2026-11-28 00:15:50 | doc 10 §1 |

- **Schema head:** `0017_scheduler_context`. 47 tables and 564 columns, identical to the 52ebfc2 models, so there is
  no drift (doc 10 §1).
- **Code identity:** `maq_api.__version__` is `0.1.0`, not a release number. The release is identified only by the
  image label and digest (doc 10 §1).
- **Gateway code:** `services/` and `docker/` are byte-identical between f397d0b and 52ebfc2 (`git diff f397d0b
  52ebfc2 -- services docker` is empty).
- **Not in the image:** the research engine. `factory/engine.py`, `backtest.py`, `protocol.py`, `holdout_eval.py` and
  `tools/factory` are absent (doc 10 §1; doc 03 §2.3). Backtests and campaigns run only on the Mac.
- **Rollback images kept on the host:**
  - api: `5d909d71` (v03.4.11, c1c201a, schema 0013), `60568dbd` (v03.4.10), `082b3b24` (F17.1), `b2410d0e` (F17),
    `00b5b212` (F16);
  - mt5: `33b6eb90` (89107cf).

  Source: doc 10 §1. The F17 images are **not** a safe rollback target; see
  [RELEASE_STATUS](RELEASE_STATUS.md) §5 (M-22, OD-13 OPEN).
- **Broker account:** IC Markets DEMO `*****361` (ICMarketsSC-Demo). Every terminal start first logs into the
  MetaQuotes-Demo bootstrap account, and the api reconciler then switches to IC within about 60 s
  (`work/reports/V0350_GATEWAY_AND_EA_ACCEPTANCE_REPORT.md` §4–5). The same DEMO account is used by the Windows EAs
  (M-09, M-17).

### 2.1 Locks (unchanged)

| Lock | Value | Evidence |
|---|---|---|
| `BROKER_WRITES_LOCKED` | True | python import in the running api and in both gateway code copies (doc 01 §1) |
| `MANUAL_DEMO_WRITES_ENABLED` / `AUTO_DEMO_WRITES_ENABLED` | False / False | same |
| `execution_policy` | None, so the policy fails closed | doc 01 §1 |
| REAL trading | locked | doc 00 §5 |
| Autonomous DEMO | locked | doc 00 §5 |
| PAPER behaviour | unchanged since v03.5.0 | doc 21 §2 |

### 2.2 Runtime configuration (verified with SELECT, 2026-11-28)

- **Scheduler:** `analysis_scheduler_mode` = **ADAPTIVE_HYBRID**, `dry_run=false`, `context_enabled=true`. The
  operator has run it live since 2026-11-27 (doc 10 §1; doc 02 row SCH).
- **Schedule:** `analysis_schedule` is enabled: XAUUSD M15, 30 min, 4 agents, at most 40 runs a day.
- **Paid analysis:** `paid_analysis_switch` is enabled.
- The 2026-11-26 snapshot said "EVENT_DRIVEN / ADAPTIVE_HYBRID in dry run". That is stale.

### 2.3 Operational vs inert

| Component | State | Evidence |
|---|---|---|
| Dashboard and api: auth with password + TOTP, 133 routes | operational | doc 01 §2; doc 03 |
| Gateway, read-only (quotes, account) | operational | doc 01; V0350 report §4 |
| AI analysis: 4 providers, scheduled | operational. Gemini answered HTTP 402 (credit depleted) on 2026-11-26; current credit is NOT VERIFIED | V0350 report §1 |
| AI-signal PAPER (`signal_paper`, XAUUSD) | operational, not accepted: 31 rows = 30 counted + 1 sizing_error, net −510.26 USD; sizes up to 1 % | doc 10 §1; C-01; C-04 |
| Strategy Factory records: registry, trials, campaigns, AI generator | operational as a record store. 23 versions, 134 trials, 270 runs, **0 PASS**, DSR N 270 | doc 01 §2; doc 05 |
| Strategy lifecycle / Strategy Manager (0015) | deployed, 0 lifecycle events, not accepted | doc 10 §1; doc 02 row LC |
| Strategy Router (0012) | deployed, record-only, 0 assignments | doc 02 row RTR |
| Binance public market feed | operational | doc 01 (latest candle 2026-11-28 00:29:59) |
| Crypto strategy ledgers (`binance_rule` / `binance_veto`) | operational, both flat, no trade yet | doc 01 |
| **Crypto LLM PAPER** (0008) | deployed, **not running: 0 rows**; no crypto schedule key | C-07; doc 02 row 3.5 |
| **EA file bridge** (signed manifests, `ea/importer.py`) | deployed, **inert**: no EA key mounted, overlay off, EA writes answer 503 | doc 10 §1 |
| **EA portfolios** (`ea_*` tables) | deployed, **empty (0 rows)**; the EA is not installed in the production terminal | doc 10 §1 |
| Hold-out evaluation / Qualified PAPER eligibility | **not possible**: no engine in the image (`strategy_holdout_evaluations` = 0) | doc 10 §1; M-11 |
| Backups | operational, but on the same VM, volume group and disk as the database; no off-VM copy; no restore drill | M-02, M-03 |
| Monitoring and alerting | absent | M-20 |
| Audit chain | operational: 361 rows, 0 broken links | doc 01 §2 |

## 3. Release branch tips vs deployed commits

All branches below equal `origin/*` after Stage 3. There are no tags.

| Branch | Tip | Relation to production | Evidence |
|---|---|---|---|
| `techi/v0350-release` | 8cb2d5d | 52ebfc2 + one docs-only commit (only `docs/PROJECT_STATE.md` differs). **Deployed api = 52ebfc2; deployed gateway = f397d0b** (the parent of 52ebfc2; 2 commits below the branch tip 8cb2d5d) | `git diff --stat 52ebfc2 8cb2d5d`; `git log techi/v0351-release` |
| `techi/v0351-release` | 1a21bd9 | v03.5.1 RC = 274f05c (Part A) + d06a66b (Part B) + docs, on 8cb2d5d. **Not built, not deployed** | doc 10 §2 |
| `techi/sf2a-release` | c1c201a | v03.4.x release line. c1c201a is the v03.4.11 release commit (the branch tip); its image `5d909d71` (schema 0013) is the current rollback reference | `git log -1 c1c201a` (subject "v03.4.11 release line"); `git log --first-parent techi/sf2a-release`; doc 10 §1 |
| `techi/v0350` | 6dc8b59 | dev line of v03.5.0, with the engine. Carries 65f62c9 (risk rule), which is **not** in production | doc 10 §2 |
| `techi/v0351-promotion` | 38a957e | dev line of v03.5.1, with the engine and `holdout_eval.py` | doc 10 §4 |
| `techi/v03410-gen5` | 230b4b4 | dev source of v03.4.11; superseded (C-12) | doc 10 §4 |
| `techi/v0348-gw` | 89107cf | source of the rollback gateway `33b6eb90` | doc 10 §1 |
| `techi/binance-3-4` | 81d12be | stale (migrations stop at 0010); the main checkout is on it, with 17 uncommitted items | doc 10 §2; Stage 1 |

## 4. v03.5.1 RC status: NOT built, NOT deployed

| Part | Commit | Content | State |
|---|---|---|---|
| **A** | 274f05c (same patch-id as dev 65f62c9) | EA experimental PAPER risk rule: default `min(version risk, 0.25 %)`. Above 0.25 % (ceiling 1 %) it needs `confirm_risk_increase` + reauth and is audited. 9 files, migration-free. It does **not** change AI-signal PAPER sizing. | exists_in_source, tested (scratch subset 113 passed, NOT re-run by QA); not built |
| **B** | d06a66b (port of 403f788..38a957e without the engine) | Promotion pipeline: sealed hold-out descriptors, two-step TOTP approvals, promotion service, Approvals UI. Migration `0018_strategy_promotion`. OD-P1..OD-P4 ship as defaults. | exists_in_source, tested (RC suite 3204 passed / 84 skipped / 0 failed, SQLite; PostgreSQL NOT VERIFIED); not built. On a release image `holdout-evaluate` refuses with `promotion.engine_not_in_build` |

- **A0 recommendation:** split. Ship Part A alone as v03.5.1-a and hold Part B. This is **OD-10, OPEN**.
- Release gates, blockers and the v03.5.1-a plan: [RELEASE_STATUS](RELEASE_STATUS.md).
- Content: [release note](phase-3/RELEASE_NOTES_v0351.md).
- Sources: doc 10 §3, §5; QA corrections 5 in doc 21 §5.

## 5. Database schema and migration chain

Alembic, linear with no branches (doc 03 §5.1). The "introduced" column names the first production deploy that
carried the migration.

| Revisions | Purpose | Introduced | Downgrade guard |
|---|---|---|---|
| 0001–0004a | dashboard schema, operator analysis, provenance, operator auth, credential store, audit chain (append-only) | Phase 1–3.2a, before on-prem (NOT VERIFIED per revision) | — |
| 0005, 0005a, 0006 | AI accounts, broker accounts, `signal_paper_trades` | F3, F4, F7 (doc 02); dates 2026-11-18 *memory only* | — |
| 0007, 0008, 0009 | Binance market data, crypto PAPER, crypto strategy ledgers | 3.4a, 3.5, crypto phase 2 (doc 02); dates 2026-11-22 *memory only* | none |
| 0010 | Strategy Factory tables (append-only) | SF-1 (doc 02); date 2026-11-23 *memory only* | **none**: it drops evidence |
| 0011 | factory campaigns | v03.4, 2026-11-24 | **none** |
| 0012 | `strategy_assignments` | v03.4.6, 2026-11-25 | count-confirmed |
| 0013 | market snapshot provenance | v03.4.8, 2026-11-25 | — |
| 0014–0016 | `ea_*`, strategy lifecycle, AI model registry | v03.5.0, 2026-11-26 | count-confirmed (`MAQ_ALLOW_DROP_*`) |
| **0017_scheduler_context** (production head) | AI market contexts, scheduler scan events | v03.5.0, 2026-11-26 | **none** (`0017:80-82`) |
| 0018_strategy_promotion | hold-out datasets, approval requests and decisions (append-only) | RC only (Part B) | count-confirmed |

Evidence for the "Introduced" column: the deployment reports in `work/reports/` (`V034_*`, `AUTONOMOUS_PRODUCTION_SESSION_REPORT.md`,
`V0348_*`) and PROJECT_STATE 2026-11-26 line 56. Database role privileges weaken the append-only guarantees (M-07, HIGH, OPEN;
OD-32; detail in restricted `work/a0-full-system-audit/07_…` §6).

## 6. Deployment architecture (safe level)

- **Zones** (A0 doc 11):
  - the production VM runs the 4 containers above;
  - the Mac holds development, every build, the research engine and the deploy bundles;
  - one Windows laptop runs the MT5 Strategy Tester research and DEMO execution, linked by hand-carried ZIPs.
- **Edge:** a LAN-only edge (derived Caddy image) with an allowlist; an MT5 egress filter on the host (F6). Details:
  `work/a0-full-system-audit/09_…` (RESTRICTED).
- **Build:** on the Mac from a clean clone, linux/amd64, with base images pinned by digest and Grype scans that block
  only Critical findings. Images are unsigned (B-2 deferred), and rebuild equality is NOT VERIFIED (doc 09 §6.2).
- **Deploy:**
  1. a per-release bundle (preflight, update, postcheck, rollback, SHA256SUMS) is generated by tools outside Git;
  2. it is copied to the VM and run with elevated host privileges after operator approval;
  3. the update takes a backup, runs the `migrate` job, then recreates the api only.

  Source: doc 09 §6.3. The gateway is deployed separately.
- **No HA.** The api runs one uvicorn worker by design (doc 03 §2.2).

## 7. What works / partial / not working

**Works (operational):**
- the control plane: dashboard, auth/TOTP, audit chain;
- read-only IC DEMO market data;
- scheduled 4-agent AI analysis;
- AI-signal PAPER;
- the Binance feed;
- the Strategy Factory record store;
- the trading locks;
- the 6-hourly sealed backups.

**Partial:**
- AI-signal PAPER is running but not accepted. It is −510.26 USD, and its exits are skewed (M-15).
- Fusion diversity is weak, and the risk kernel is not wired on the PAPER path (doc 11 §2).
- The AI config registry has 3 gaps (doc 02 row AIR).
- The lifecycle is deployed but has never been exercised.
- Backups are not off-VM and have never been restore-tested (M-02, M-03).
- The scheduler state is hidden from the operator (M-21).
- The dashboard stalls on a session row lock (M-25).

**Not working / inert:**
- the EA bridge (inert) and EA portfolios (empty), so there is no operational AQ ↔ EA link (M-19);
- crypto LLM PAPER (0 rows, M-31);
- hold-out evaluation and promotion (no engine in the image; Part B not deployed, M-11);
- monitoring and alerting (M-20);
- CI (blocked since 2026-11-21, M-24).

**Time-bound defect:** D3 remains a production release blocker (M-23, deadline 2027-03-14). The gateway correction
is integrated in development at `3423d23`; local synthetic validation and release gates are recorded in
[RELEASE_STATUS §6](RELEASE_STATUS.md#6-gateway-d3-deadline-2027-03-14).

**Research:** no component has demonstrated an edge (M-14).
- Factory: 0/270 runs pass.
- Research EA W8: S01 PF 0.44, S02 PF 0.81, both NOT QUALIFIED.

## 8. Where to look next

- **Gold Bot EA state** (R5, R6.2, R6.3 research, R6.4 with the F-3/F-4 DEMO-path defects, W8):
  `GOLD_BOT_PROJECT_STATE.md` in the Gold Bot repository `docs/` (Agent 5).
- **Pending phases and work:** [PENDING](PENDING.md), [roadmap](roadmap/README.md),
  [critical path](roadmap/CRITICAL_PATH.md).
- **Governance, decisions, security:** [GOVERNANCE](GOVERNANCE.md), [DECISIONS](phase-3/DECISIONS.md),
  [SECURITY_AND_RISK](SECURITY_AND_RISK.md).
- **Architecture:** `docs/architecture/` (AS-IS / TO-BE, Agent 3).
- **Full A0 evidence:** `work/a0-full-system-audit/` (docs 00–21, `findings.json`, `operator_decisions.json`).
