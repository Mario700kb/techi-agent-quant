# Security and risk register

- **Status:** consolidated register, 2026-11-28 (A2a.1 Stage 4, documentation recovery). It records known risks. It
  changes nothing, approves nothing and waives nothing.
- **Baseline:** A0 Full System Audit = **CONDITIONAL PASS** (`work/a0-full-system-audit/21_A0_FINAL_ACCEPTANCE_REPORT.md`);
  PASS with the waivers of I-01, I-03 and I-04 granted on 2026-11-30 (§4). Production state: see the generated block in
  [PROJECT_STATE](PROJECT_STATE.md).
- **Level of detail (operator decision S4-D2, approved 2026-11-28, A2a.1 Stage 5 brief §1):** a security finding is
  recorded here only by finding id, severity, status, remediation owner and a local evidence reference. Generic
  categories ("remote access", "host privileges", "database role") are used instead of descriptions. No IP address,
  port, host user name, secret file path, token location, product name of a host-access tool, privilege configuration
  or attack path is written here. The full technical evidence is **restricted** and stays local:
  `work/a0-full-system-audit/07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md` (security),
  `work/a0-full-system-audit/09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md` (infrastructure),
  `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` and `findings.json` (all 182 agent findings).
  Do not copy their host details into this file.
- **Design document:** the security *design* (threat model, auth, credential store, CLI execution, Binance key
  policy, execution safety) stays in [phase-3/SECURITY_AND_RISK.md](phase-3/SECURITY_AND_RISK.md) and its cloud
  extension [phase-3/CLOUD_SECURITY.md](phase-3/CLOUD_SECURITY.md). This file is the **current risk register** and
  does not replace them. Where the design assumed Linode (cloud KEK, public edge, NPM), production differs: see
  [AS-IS architecture §9](architecture/AS_IS_ARCHITECTURE.md#9-outdated-architecture-references).
- **Decisions:** every remediation that needs a choice maps to an OPEN operator decision in
  [phase-3/DECISIONS.md](phase-3/DECISIONS.md#a0-register). Rules for agents and releases: [GOVERNANCE](GOVERNANCE.md).

## 1. Posture in one paragraph

The execution boundary holds and was verified at runtime on 2026-11-28: `BROKER_WRITES_LOCKED=True`,
`MANUAL_DEMO_WRITES_ENABLED=False`, `AUTO_DEMO_WRITES_ENABLED=False` in the api and in both gateway copies; no
execution policy is configured, so the write path fails closed (A0 07 §3; QA-A0-12). The web stack is well built
(password + TOTP with replay protection, `__Host-` cookies, HMAC CSRF, fail-closed route classification, strict CSP,
hardened non-root containers, egress-filtered MT5 container; A0 07 §0, §4). **The weak points are around the boundary:**
host access controls on the production VM (M-04 … M-06), backups on the same virtual disk, no monitoring, and a
REAL-prevention guarantee that covers only Agent Quant's Python paths (M-09). No component
has demonstrated an edge (M-14). A0 raised **no CRITICAL finding**: 33 HIGH, 84 MEDIUM, 48 LOW, 17 INFO, consolidated
into 32 master findings (`findings.json` → `counts`).

## 2. Status vocabulary

| Status | Meaning |
|---|---|
| OPEN | No remediation applied |
| PARTIALLY MITIGATED (A2a.1) | An A2a.1 stage reduced the risk; the A0 acceptance criterion is not yet met |
| NOT VERIFIED | The current state cannot be confirmed from existing evidence |

No master finding is closed. A risk closes only when its A0 acceptance criterion (`findings.json`, field
`acceptance`) is evidenced.

## 3. Master risk register (M-01 … M-32)

Source: `findings.json` → `master_findings` (A0 Lead, QA-corrected). Phase = A0 roadmap phase and remediation owner
(`docs/roadmap/README.md`; A2a = A2 P0 continuity & security track, A2b = A2 stabilization track). Rows marked **†** are
security findings reduced under S4-D2 to id, severity, status, owner and evidence; the description is only in the
restricted evidence named in the row (`18_…` = `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md`, `07_…` = `work/a0-full-system-audit/07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md`,
`09_…` = `work/a0-full-system-audit/09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md`).

| Id | Sev · Pri | Risk (safe level) | Status 2026-11-28 | Phase (owner) | Decision |
|---|---|---|---|---|---|
| M-01 | HIGH · P0 | Production source and all EA work existed only on the Mac (A0: 152 + 65 commits on no remote; Stage 1 count 225 AQ + 48 Gold Bot *(memory only)*) | **PARTIALLY MITIGATED (A2a.1):** Stage 3 pushed 31 AQ + 7 Gold Bot branches to the private origins, no force; 38/38 and 25/25 local branches equal GitHub at the end of Stage 3 (before the Stage 4 branch `techi/docs`); Stage 2 git bundles on an external disk. Still open: no release tags; no restore-and-rebuild test; uncommitted work and ~324 documents + ~496 code/config files under `work/` exist only on the Mac and the external disk | A2a | OD-01 |
| M-02 | HIGH · P0 | All production backups live on the same VM, volume group and virtual disk as the database; no off-VM copy; audit anchor co-located; retention prune never runs (backup volume fills around early March 2027) | **PARTIALLY MITIGATED (A2a.1):** the Stage 2 external disk is a second copy of Mac-side source and documents. Production DB backups are still on the VM; whether any production backup set is on the external disk is NOT VERIFIED. Later: the off-VM (NAS) copy ran 2026-12-09 to 2026-12-13 and is disabled by operator policy since 2026-12-13; verified local backups only ([DECISIONS OD-02](phase-3/DECISIONS.md#state-20261219)) | A2a | OD-02 |
| M-03 | HIGH · P1 | No restore drill evidenced since 2026-11-16; KEK / backup-key availability for a restore unverified | **PARTIALLY MITIGATED 2026-12-29 (OD-61):** the operator restored one real set in an isolated container with their own backup key: 78 tables, audit chain intact, platform started, 129 s ([record](evidence/deploy/RESTORE_PROOF_2026-12-29.json)). **Not proven:** the KEK, the state archive in use, a full rebuild (D1) | Operator | OD-02, OD-61 |
| M-04 † | HIGH · P0 | Host remote access on the production VM (category: remote access). Related incident I-03. Evidence: `18_…` M-04; `07_…` §2, §5 | CLOSED 2026-11-29: the tool was removed under OD-03, checked again 2026-12-09; independent console recovery NOT VERIFIED | A2a | OD-03 |
| M-05 † | HIGH · P0 | Host remote management on the production VM (category: remote management). Evidence: `18_…` M-05; `09_…` §2.8 | OPEN; remediation NOT VERIFIED; owner: **operator** | A2a | OD-04 |
| M-06 † | HIGH · P1 | Host privileges and a single host trust domain on the production VM (categories: host privileges, key custody, encryption at rest); controls outside the web path are procedural. Evidence: `18_…` M-06; `07_…` §5, §12.3 | OPEN; read-only agent access and a deployment gate with the operator's approval prepared and rehearsed in a LAB 2026-12-22, not installed (`deploy/runbooks/agent-access.md`); owner: **operator** (decision), engineering (implementation) | A2a | OD-05, D-A8-11 |
| M-07 † | HIGH · P1 | Database role privileges weaken the append-only evidence guarantees (category: database role). Evidence: `18_…` M-07; `07_…` §6 | MITIGATED in production since 2026-11-30: the api runs as `techi_app`, probes in every deployment record (AQ #13) | A2b | OD-32 |
| M-08 | HIGH · P1 | No segregation of duties: self-approval allowed (OD-P4), hold-out authorised by a host environment variable (OD-P1 False), one runner, agent-briefed QA | OPEN | A1 | OD-11 |
| M-09 † | HIGH · P1 | REAL prevention is proven only for the AQ Python code paths; terminal-level coverage and DEMO-account separation are open (category: REAL-prevention scope). Evidence: `18_…` M-09; `07_…` §3 | OPEN; owner: **operator** statement (OD-28), account decision (OD-22) | A2a | OD-28, OD-22 |
| M-10 | HIGH · P0 | Hold-out boundary, custody and reuse are not governed consistently: three boundaries; post-boundary XAUUSD files on the Mac; campaign-5 overlap; AI PAPER forward quotes inside the open-ended window; looks not counted in N | OPEN | A2a | OD-06, OD-07, OD-23 |
| M-11 | HIGH · P1 | The v03.5.1 promotion chain cannot advance in any release image (no engine in the image; G1–G5 unreachable on ~3.5 months; 0 PASS strategies) | OPEN (v03.5.1 not built) | A1 | OD-08, OD-10 |
| M-12 | HIGH · P1 | Qualification gates have almost no power; G3 has three definitions; QA-01 latch near-unreachable | OPEN | A5 | OD-16, OD-17 |
| M-13 | HIGH · P1 | The factory OOS window (2025-09-25 → 2026-08-11) is now seen data; 2018–2023 spans lie inside LLM pre-training | OPEN | A5 | OD-18 |
| M-14 | HIGH · P1 | No component has demonstrated an edge (factory 0/270 pass G2/G4; S01 / S02 FAIL; AI PAPER −510.26 USD over 30 counted trades) | OPEN | A5 | OD-19 |
| M-15 | HIGH · P1 | AI PAPER exits structurally skewed; configured protections (RiskKernel) not on the PAPER path; risk 1 % per trade | OPEN | A7 | OD-12, OD-23 |
| M-16 | HIGH · P0 | R6.4 carries confirmed DEMO-path defects F-3 and F-4; R6.2 / R5 keep older defects (watcher F-01, OBS-03) | OPEN (R6.4.1 not approved) | B1 | OD-14 |
| M-17 † | HIGH · P1 | Research tester runs and DEMO execution share one Windows laptop; host hardening and DEMO key custody are open (category: Windows host). Evidence: `18_…` M-17; `07_…` §10, §12 | OPEN; owner: **operator** (host). A3 no longer closes it after the OD-20 decision of 2026-11-30 (no research VM); new owner disposition needed | — | OD-22 |
| M-18 | HIGH · P1 | Research evidence is not bound to the binary and environment that produced it (no EX5 hash, terminal build, tick model; native report missing) | OPEN | A3 | OD-15 |
| M-19 | HIGH · P1 | No operational connection between AQ and any MT5 EA; the EA bridge is deployed but inert | OPEN | A4 | — |
| M-20 | HIGH · P1 | No monitoring or alerting; healthcheck timer not installed; "System OK" ignores scheduler, providers, EA bridge, backups | PARTIALLY MITIGATED: health check every 5 minutes with ten checks (scheduler, quotes, backups included) since 2026-12-09; Telegram alerts since 2026-12-22 (OD-27); no check from outside the VM yet; the alert-loss gap found on 2026-12-22 (HIGH for critical alerts) and the false alarm at a used-up daily maximum are fixed and installed since 2026-12-22 22:46 UTC (P1-15, commit 47eecbc, `docs/evidence/ops/ALERT_TOOLS_20261222.json`); a real critical alert with its reminder was not seen in production yet | A2b | OD-27 |
| M-21 | HIGH · P1 | The effective scheduler state is hidden from the operator (matches ~23 h without automatic runs on 2026-11-26/27) | OPEN | A8 | OD-26 |
| M-22 | HIGH · P1 | The "F17 final safe point" rollback would destroy data (schema 0006 vs 0017, unguarded downgrades) | OPEN | A1 | OD-13 |
| M-23 | MEDIUM · P1 | Gateway server-time offset defect D3; hard deadline 2027-03-14 | FIXED in production 2026-12-18; observe the DST switch | A1 | OD-25 |
| M-24 | MEDIUM · P2 | No CI since 2026-11-21 (billing); repository dependency alerts and secret scanning off; 82 / 12 High CVEs (api / gateway) accepted by standing exception; PostgreSQL-only tests never ran on v03.5.x | OPEN for the remaining parts (dependency alerts and secret scanning still off, checked 2026-12-22; no per-CVE record). CI part: runs on GitHub Actions again since 2026-12-19 ([record](evidence/release/CI_PERFORMANCE_2026_12_20.json); OD-29 recorded closure awaits the operator); `tools/release/local_ci.py` is the fallback | A2b | OD-29 |
| M-25 | MEDIUM · P2 | Dashboard freezes from the `operator_sessions` row lock; no DB timeouts | FIXED in production 2026-11-30 (`7199e38`, `2f06e16`); `log_lock_waits` is a server setting that still needs approval (AQ #16) | A2b | — |
| M-26 | MEDIUM · P2 | The factory learns only what was tried, not why it failed | OPEN | A5 | — |
| M-27 | MEDIUM · P2 | Factory and R6 price the same broker differently; the spread profile comes from inside the protected window | OPEN | A6 | OD-33 |
| M-28 † | MEDIUM · P2 | Edge access path, api egress and MT5 terminal supply chain (categories: access path, egress, terminal updates). Evidence: `18_…` M-28; `07_…` §2, §7 | OPEN; owner: **operator** (access path, OD-35), engineering (egress, terminal pin) | A2b | OD-35, D-A8-10 |
| M-29 | MEDIUM · P2 | Dashboard terminology, duplication and inert controls | OPEN | A8 | OD-26 |
| M-30 | MEDIUM · P2 | Governance documents do not describe production (ADR statuses, Rev. 2 uncommitted, stale runbooks, CLAUDE.md / PROJECT_STATE) | OPEN; A2a.1 Stage 4 drafts address the docs part once the operator approves their commit | A1 | OD-31 |
| M-31 | MEDIUM · P2 | Crypto AI PAPER is not running (0 rows) | OPEN | A7 | OD-24 |
| M-32 | MEDIUM · P1 | Research data cover one regime; Hyper-V host capacity, MetaQuotes EULA and Windows licensing unverified | OPEN | A6 | OD-34, OD-09 (capacity); EULA and Windows licensing remain NOT VERIFIED (OD-21 superseded) |

## 4. Process incidents and the hold-out statement

Source: `findings.json` → `process_incidents`; A0 doc 21 §4. **Incident-specific waivers of I-01, I-03 and I-04 were
granted in writing on 2026-11-30, subject to documented residual-risk checks.** The exposed hold-out is **not**
classified as untouched.

Residual-risk checks (read-only, 2026-11-30):

| Incident | Check | Result |
|---|---|---|
| I-01 | `strategy_holdout_evaluations` rows (no hold-out evaluation or selection happened) | 0 rows; status line below kept |
| I-03 | RustDesk package, unit, process and listener on the production VM | none present (removed under OD-03); transcript persistence remains NOT VERIFIED and the material is void |
| I-04 | active broker account ending `685` | none active; identifier, not a credential |

| Id | Severity | Summary | Open action |
|---|---|---|---|
| **I-01** | MEDIUM | An A0 agent displayed at most 5 lines of two XAUUSD files dated after 2026-08-10. Cause: the Lead's brief. No price analysis, no tuning. Which rows were shown is NOT VERIFIED | Waiver (operator); record as one exposure in the future hold-out ledger |
| I-02 | LOW | Temporary SELECT-only result files written inside the production DB container and on the host; removed by the Lead after QA | None |
| **I-03** | MEDIUM (rotation P0) | Remote-access credential material appeared in one agent's local session transcript; not in any deliverable (evidence: `findings.json` → `process_incidents` I-03; A0 doc 21 §4) | Waiver (operator); **credential rotation or tool removal (operator, OD-03, M-04)**; optionally delete the transcript (its persistence NOT VERIFIED) |
| **I-04** | LOW | One full login of an inactive MetaQuotes-Demo account (`*****685`) appeared in a process listing in a session; identifier, not a credential | Waiver; mask process listings in future audits |
| I-05 | INFO | An agent's SQL was denied by the permission system; no workaround attempted | None |
| I-06 | INFO | A0 doc 08 was reformatted on disk after writing (likely a post-processing hook); finding ids unchanged | None |
| I-07 | MEDIUM (pre-A0) | Campaign-5 data overlap the A0 boundary by ~25.3 h and the EA boundary by ~16 M5 bars (compliant with the code boundary at the time) | Exclude the overlap from any hold-out verdict (OD-06, OD-07) |
| **I-08** | LOW | QA printed one AI PAPER ledger row (XAUUSD prices of 2026-11-18, inside the protected window); not analysed | Counts as an incidental exposure in the hold-out statement |
| I-09 | INFO | An IDE auto-fetch wrote `FETCH_HEAD` in 15 worktrees; no ref changed | Optionally disable IDE auto-fetch during audits |
| I-10 | LOW | 2026-12-04, during the authorized IS-only extraction of the ICMarkets M5 export (boundary 2025-09-25T09:40Z): an unintended background `shasum -a 256` read the whole SOURCE file (rows beyond the boundary included) into a hash whose output went to /dev/null. No row was parsed, displayed, stored, logged or transferred; the derived dataset holds IS rows only (`docs/evidence/a6/IS_ICMARKETS_DATASET_2026-12-04.json`) | Recorded; protected data not reopened. Boundary-first extraction tools never hash or read a source past its boundary |
| **I-11** | LOW | 2026-12-15, during the independent read-only audit of AI Fusion (v03.22.0-rc1): one query for the structure of an operational request's provenance also returned the `context_features` values of the 09:30Z cycle of that day (inside the protected window) in a tool result. Per the audit they were not used for any calculation, selection, prompt, learning or export; the values are not reproduced here (evidence: `FINAL_GO_NO_GO_DECISION.md` of the audit, local) | Counts as an incidental exposure in the hold-out statement; the status line is unchanged |
| **I-12** | MEDIUM | 2026-12-22, during the independent read-only audit of v03.31.0-rc1: one query over a ledger returned free-text reason columns that contain XAUUSD prices of the protected window, in a tool result. The values were removed from the audit files, are not reproduced here and were not used for any calculation, selection or tuning; the audit's SQL tool was disabled. The same audit found two related facts: the research plan of 2026-12-21 in this repository quotes aggregate results of the protected window, and the Scalping hypotheses in it were prompted by observations of that window | Counts as an incidental exposure in the hold-out statement; the status line is unchanged. SQL over ledgers in audits only with a column allow list. Record approved by the operator on 2026-12-22. The P5 hypotheses need forward data after their registration, and no aggregate of the protected window (audit reports 06 and 07 included) may be used to choose rules or parameters |
| **I-13** | MEDIUM | 2026-12-22/23, during the strategy diagnosis (Scalping, Intraday, Strategy Factory): three specialist agents and the lead read existing files that contain content of the protected window: the audit reports 03, 06 and 07 (outcome counts and splits), sections 1 and 2 of the research plan of 2026-12-21, the results report of the same day (one cost ratio), and the test fixture `packages/maq-api/tests/test_bar_context_structure.py`, which has held real M15 bars of 2026-11-19 since 2026-11-20; a search displayed one of its prices. Two later agents (the history planner and the reviewer) saw one daily activity count (number of ticks, no price) from the audit reports; the first draft of the planner used it once for a storage estimate, since replaced by a round assumption. Apart from that fixture no raw market data, ledger or export was opened. The values are not reproduced here and were not used for any research calculation, selection or tuning | Counts as an incidental exposure in the hold-out statement; the status line is unchanged. The hypotheses S1 to S6, S8, S10, S11 and I1 to I6 trace to observations of that window, and S9 and S12 have the same author: their rejection stays, but a later success of one of them would not be independent. A new hypothesis comes from somebody who has not read these files. Recorded at the operator's instruction as an incident of its own. Open (operator): replace the fixture with synthetic bars |
| **I-14** | LOW | 2026-12-23, during the literature search for a new gold hypothesis: web search results shown to the independent researcher quoted gold's return by trading session over about three months of the protected window, and session-continuation rates up to August 2026. The researcher opened neither page, reported it at once and excluded every session-direction and long-only idea from the choice. No raw market data, ledger or export was opened. The values are not reproduced here and were not used for any research calculation, selection or tuning; the study ended without a candidate | Counts as an incidental exposure in the hold-out statement; the status line is unchanged. This researcher is not independent for a session hypothesis: such an idea needs another author. Later literature searches exclude pages about the period from 2026-08-10 in the query |

**Hold-out statement (exact wording, A0 doc 21 §3). Never shorten it to "untouched".**

> **Protected hold-out.** It was never evaluated and never used for selection or tuning:
> - `strategy_holdout_evaluations` = 0;
> - every factory trial ends at or before 2026-08-11T01:15Z, before the code's `HOLDOUT_START` (01:30Z).
>
> **It was not untouched during A0.** Data on or after 2026-08-10 (the A0 guard) was exposed in sessions:
> - Agent 8: at most 5 export lines;
> - QA: 1 PAPER ledger row;
> - Agent 3: the AI PAPER ledger, analysed in aggregate (in scope);
> - Agent 2: campaign-5 derived values dated 2026-08-10.
>
> There was no analysis or tuning on the protected window.

Status line to use: `HOLD-OUT: NOT EVALUATED AND NOT USED FOR SELECTION OR TUNING, BUT NOT UNTOUCHED (I-01, I-08)`.

### 4.1 Phase A deviations (accepted 2026-12-11, no precedent)

- **PA-DEV-1:** three master-password sessions of *****870 on the Phase A terminal, before the investor password was
  set.
  - Evidence: 0 positions, 0 orders and no deal or order line; investor-only sessions afterwards.
  - **Residual:** "no saved password" in the R643 login dialog is not evidenced, only stated by the operator. The data
    folder is latched and never reused. The master credential was verified unchanged at the Docker 870 restore
    (2026-12-10).
- **PA-DEV-2:** two checks were repeated after procedural FAILs, against the "do not retry" stop rule. The original
  FAIL files are kept.
- Both are recorded in [DECISIONS 2026-12-11 (final)](phase-3/DECISIONS.md).

## 5. A2a.1 Stage 2 backup limitations

Source: Stage 4 brief §2 (Stage 2: CONDITIONAL PASS). The copy is a pre-change snapshot of the Mac working area
(tar.gz archives, git bundles, manifest, restore guide, SHA-256 list, about 10.95 GB) on an external disk.

**Limitations:**
- **Not encrypted.** The operator chose this; secret-bearing items were excluded instead. Physical loss or theft of
  the disk exposes all source, documents and reports on it.
- **Not off-site.** The disk is a local second copy; it is not a disaster-recovery copy of production.
- **Production database backups are not covered** by this copy (see M-02). NOT VERIFIED whether any production backup
  set is on it.
- **The read-back may have been partly served from cache**, so the verification is weaker than a cold re-read.
- **Point in time.** Work after the snapshot is not on the disk.
- **Excluded items exist only on the Mac** (single copy), so losing the Mac loses them:

| Excluded category | Why excluded | Residual risk |
|---|---|---|
| Key-recovery material | Secret | The operator states the recovery keys are recorded separately (NOT VERIFIED here) |
| `work/ic-evidence` and 3 other market-data files | Protected hold-out / market data | Also a custody problem (M-10, OD-07) |
| 21 production audit dumps | Restricted | Single copy on the Mac; restricted content |
| Secret-bearing configuration files | Secrets | Single copy |
| MT5 terminal logs | May contain identifiers | Single copy |
| Key-bearing acceptance packages | Secrets | Single copy |
| Caches | Regenerable | None |

## 6. GitHub access and supply-chain risks

Sources: Stage 4 brief §2 (Stage 3); A0 07 §7; M-24. Access-control rows (†) are reduced under S4-D2; their detail is
in the restricted local Stage 3 summary (`work/a2a1-stage4/STAGE4_BRIEF.md` §2) and
`work/a2a1-stage5/agent-01-docs/RESTRICTED_LOCAL_SECURITY_DETAIL.md` (local only). S4-D6 (GitHub app access and
deploy keys) is **DEFERRED**: agents do not touch these settings.

| Risk | Detail | Status | Owner |
|---|---|---|---|
| GitHub access hygiene † | Third-party app access and deploy-key permissions to review (category: repository access; A2a.1 Stage 3 finding) | OPEN; S4-D6 DEFERRED | Operator (GitHub settings) |
| Repository security features | Dependency alerts and secret scanning are disabled (A0 verified it for Agent Quant; Stage 3 reports it for both repositories) | OPEN; Stage 3 local scan of the pushed history found no real secret | Operator |
| CI blocked | GitHub Actions was blocked by billing from 2026-11-21; Stage 3 triggered 0 runs; v03.5.0 shipped on local scans only. Since 2026-12-19 CI runs on GitHub again ([record](evidence/release/CI_PERFORMANCE_2026_12_20.json)) | Resolved in fact; OD-29 recorded closure awaits the operator | Operator |
| Unwaived synthetic test-key hits | gitleaks flags the published synthetic EA-protocol test key in 3 test files; not waived in `.gitleaksignore`, so a CI Security run would fail | OPEN (A6-26) | Engineering, with approval |
| Visibility history | The Agent Quant repository is **public** (checked with `gh repo view` on 2026-12-22; public by 2026-12-19, [DECISIONS OD-29](phase-3/DECISIONS.md#od-29)). It was public until at least 2026-11-15 *(memory only)* and private at A2a.1 Stage 3. Treat its whole history as public | Accepted fact | — |
| Remote configuration | AQ `upstream` push URL disabled (`no-push://upstream-disabled`); Gold Bot origin is SSH and fails with `publickey`, pushes went over HTTPS through `gh` | Informational | Operator |
| Release integrity | Releases are unsigned (B-2 deferred *(memory only)*); integrity rests on archive SHA-256, image id and the recorded Grype scan (A0 A1-D10) | Deferral recorded while LAN-only; A1-D10 OPEN | Operator |
| High CVEs | api 82 High, gateway 12 High, accepted under `fail-on-critical` without a per-CVE record | OPEN (M-24) | Engineering |

## 7. Possible DEMO account identifiers in test fixtures

Stage 3 found two 8-digit numbers ending in **361** that look like MT5 DEMO logins. Whether they are, or were, real
accounts is **NOT VERIFIED**. This file does not reproduce them.

| Repository | Value | Files (paths only) | Branches seen |
|---|---|---|---|
| Agent Quant | one 8-digit number ending in 361 | `packages/maq-api/tests/test_ea_bridge.py`, `services/mt5-gateway/tests/test_gateway_ea.py` | `techi/v0350`, `techi/v0350-release`, `techi/v0351-promotion`, `techi/v0351-release` |
| Gold Bot | a different 8-digit number ending in 361 | `tests/demo_exec.cpp`, `tests/scalp_exec.cpp`, `tests/host/DemoBroker.mqh` | R5 (`DemoBroker.mqh`, `demo_exec.cpp` only), R6.2, R6.3 research, R6.4 |
| Agent Quant (found 2026-12-22) | a third 8-digit number ending in 361 (value A), not the one above | `packages/maq-api/tests/test_terminal_lifecycle.py` (a copied MT5 journal line), `docs/evidence/ire7/ATTEMPT_001.json` (an MT5 Strategy Tester report file name, which MT5 names after the account login) | `techi/development` and history since 2026-12-01 |

- The production gateway's active IC Markets DEMO account is also masked `*****361` (A0 A1-F05). Whether either
  fixture equals it is NOT VERIFIED (the comparison needs the unmasked login, which agents must not read).
- An account number is an identifier, not a credential. The risk is account correlation and a breach of the masking
  rule, not trading access.
- **Recommended (operator decision, no action taken):** the operator compares the two values with the real accounts.
  If either is real, replace it with an obviously synthetic value in a reviewed commit. History rewriting is not
  recommended: the repositories are private and the value is not a credential.
- **Public repository (2026-12-22 audit, `tasks/consolidation-audit-20261222/public-exposure-audit.md` outside Git):** value A is
  probably a real DEMO login (MT5 generated the report name). Remediation without rewriting history: the operator
  compares the values; a real value in a test is replaced by a synthetic one in a reviewed commit; recorded evidence
  stays as recorded; history is accepted. No rotation is needed (identifier, DEMO account, no credential exposed).
- **Premise changed (2026-12-22):** the Agent Quant repository is now public, so the recommendation above rests on a
  premise that no longer holds; this item needs the operator's re-decision (no action taken).

## 8. Remaining infrastructure risks (safe level)

Beyond the master findings. Reduced under S4-D2: area, reference, severity, status and owner only. Sources: A0 07
§2–§15 and `parts/agent6_findings.json` (A6-xx), A0 09 (A8-xx), `findings.json` (A1-xx). Details: restricted evidence
only (`work/a0-full-system-audit/07_…`, `09_…`, `18_…` "All agent findings").

A2 Wave 1 host-security tooling exists in source under
[`deploy/bin/techi-host-policy`](../deploy/bin/techi-host-policy). The targeted
[`test_host_policy.py`](../tests/test_host_policy.py) covers candidate rendering, role separation and
credential metadata. M-05 and M-06 remain OPEN; M-04 is CLOSED (2026-11-29, §3, OD-03). Production rollout and recovery access remain
NOT VERIFIED pending operator decisions and host rehearsal.

| Area (category) | Ref | Severity | Status | Remediation owner |
|---|---|---|---|---|
| Remote access | A6-01 (M-04) | HIGH | CLOSED 2026-11-29 (§3; OD-03 CLOSED); independent console recovery NOT VERIFIED | Operator (OD-03) |
| Remote management | A8-F03 (M-05) | HIGH | OPEN | Operator (OD-04) |
| Host privileges | A6-02, A6-24 (M-06) | HIGH | OPEN | Operator (OD-05) |
| Key custody and encryption at rest | A6-02, D-A8-11 (M-06) | HIGH | OPEN | Operator decision; engineering (A2 P0 track) |
| Database role and database network scope | A6-03, A6-25 (M-07) | HIGH / LOW | OPEN | Engineering after OD-32 (A2 stabilization track) |
| Backups | M-02, M-03 | HIGH | OPEN; the off-VM (NAS) copy is disabled by operator policy since 2026-12-13 | Operator (OD-02); engineering (A2 P0 track) |
| Monitoring | M-20 | HIGH | PARTIALLY MITIGATED (§3: health check since 2026-12-09, Telegram alerts since 2026-12-22; no external heartbeat yet) | Engineering after OD-27 (A2 stabilization track) |
| Edge access path | A6-06 (M-28) | MEDIUM | OPEN | Operator (OD-35) |
| Egress | A6-07 (M-28) | MEDIUM | OPEN | Engineering (A2 stabilization track) |
| MT5 terminal supply chain | A6-08 (M-28) | MEDIUM | OPEN | Engineering (A2 stabilization track); D-A8-10 |
| Account identifiers on the host | A6-19 | LOW | OPEN | Engineering (A2 stabilization track) |
| EA telemetry import (inert today) | A6-09 | MEDIUM | OPEN | Engineering (A4) |
| Windows DEMO key custody | A6-16 | MEDIUM | OPEN | Operator (OD-A6-11); B5 precondition |
| Windows host | M-17 | HIGH | OPEN | Operator (host). A3 no longer closes M-17 after the OD-20 decision of 2026-11-30 (no research VM); mitigations: package rules, serialized runs, OD-22. Needs a new owner disposition |
| EA state integrity | A6-23 | LOW | OPEN | Gold Bot B1 / B6 |
| Host hygiene | A6-24, A1-F16 | LOW | OPEN | Operator (host change) |
| Evidence ingestion limits | A6-20 | LOW | OPEN | Engineering (A4) |
| Legacy cloud VM (state NOT VERIFIED) | A1-F19 | LOW–MEDIUM | OPEN | Operator (OD-30; deletion is irreversible) |
| Stale artefacts on the host | A8-F22, A8-F24 | LOW | OPEN | Operator approval to prune (never by agents) |

## 9. Security-relevant NOT VERIFIED items

From `findings.json` → `not_verified` and A0 07 §13 (detail restricted).

- Whether the host remote-access and remote-management credentials were rotated (M-04, M-05).
- Whether inbound remote sessions ever occurred; the state of the home access path (M-04, M-28).
- Whether remote-access credential material remains in local agent transcripts (I-03).
- Backup-key and key-escrow custody; one real set was restored on 2026-12-29, without the KEK (M-03, OD-61).
- Terminal-level trading defaults and the broker server history relevant to REAL prevention (M-09, OD-28).
- Windows host hardening state, DEMO key custody and the installed R6.2 / R6.4 packages (M-17, A6-16).
- Whether every generator input path excludes hold-out-window data.
- The legacy cloud VM state (A1-F19); Hyper-V host-level backups.
- Whether the two "…361" fixture numbers are real accounts (§7).
- PostgreSQL-only tests of v03.5.x (never run while CI was blocked; the GitHub `security.yml` workflow runs PostgreSQL tests since 2026-12-19).

## 10. Operator-only remediation actions

Agents must not perform these (see [GOVERNANCE](GOVERNANCE.md#7-operator-only-actions)). Listed in A0 priority order.

1. Remediate host remote access: rotate its credentials or remove the tool (OD-03, M-04, I-03).
2. Remediate host remote management: remove or reduce it; rotate its credentials (OD-04, M-05).
3. Decide the host privileges of agent sessions on production and apply them (OD-05, M-06).
4. ~~Choose and set up the off-VM backup target; run a restore drill (OD-02, M-03).~~ *(The NAS target ran 2026-12-09 to
   2026-12-13 and is disabled by operator policy since 2026-12-13; the restore drill is not required since 2026-12-22, never done.)*
5. Decide the hold-out boundary and custody; move post-boundary files off the Mac with recorded hashes (OD-06, OD-07).
6. Confirm that no REAL credentials exist on any TECHI terminal (OD-28).
7. GitHub: enable dependency alerts and secret scanning; review third-party app access and deploy-key permissions
   (§6; S4-D6 DEFERRED). Actions billing: CI runs on GitHub since 2026-12-19 (OD-29 recorded closure awaits the operator).
8. *(Done: incidents I-01, I-03 and I-04 were waived in writing on 2026-11-30, §4;
   [DECISIONS](phase-3/DECISIONS.md#operator-decisions-2026-12-11).)*
