# AS-IS architecture: how TECHI Agent Quant actually runs (2026-11-28)

- **Status:** descriptive documentation of the running system. It approves nothing and changes no ADR status.
- **Basis:** A0 Full System Audit (CONDITIONAL PASS; the I-01/I-03/I-04 waiver is NOT granted), mainly
  `work/a0-full-system-audit/11_AS_IS_ARCHITECTURE.md`, with docs 03, 04, 05, 06, 08 and 10, plus `findings.json`.
  Infrastructure detail (addresses, ports, accounts, host paths) is in the RESTRICTED local evidence
  `work/a0-full-system-audit/07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md` and `work/a0-full-system-audit/09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md`.
  This document deliberately stays at a safe level of detail.
- **Companions:** [TO_BE_ARCHITECTURE.md](TO_BE_ARCHITECTURE.md), [INTEGRATION_MAP.md](INTEGRATION_MAP.md),
  [INTEGRATED_RESEARCH_ENGINE.md](INTEGRATED_RESEARCH_ENGINE.md) (WINDOWS_RESEARCH_LAB.md is superseded history). State and releases: [../PROJECT_STATE.md](../PROJECT_STATE.md),
  [../RELEASE_STATUS.md](../RELEASE_STATUS.md). Risks: [../SECURITY_AND_RISK.md](../SECURITY_AND_RISK.md).
- **Status words:** exists_in_source / built / tested / deployed / configured / operational / accepted / superseded /
  NOT VERIFIED.

## 1. Three zones

| Zone | What it is | State | Evidence |
|---|---|---|---|
| Production VM | One Ubuntu 26.04.1 VM on an on-prem Microsoft Hyper-V host. Four containers: edge, api, mt5 (gateway under Wine), postgres | operational | A0 03 §1; A0 11 §1; brief §2 |
| Mac (development) | Every AQ and Gold Bot worktree; the only place the research engine runs; post-2026-08-10 XAUUSD export files | operational; disk about 94 % full | A0 05 §2; A0 21 §5 item 10; M-10 |
| Windows laptop | One operator laptop running MT5 for both research Strategy Tester runs and DEMO execution; host hardening open (M-17, restricted detail) | operational, manual | A0 06 §2.4; M-17 |
| Off-machine copies | Private GitHub remotes (Stage 3: 38/38 AQ and 25/25 Gold Bot branches equal GitHub at the end of Stage 3); external HDD copy of the Mac work (Stage 2, unencrypted, CONDITIONAL PASS) | configured | brief §2 Stage 2/3 |

```mermaid
flowchart LR
  OP["Operator browser / PWA"]
  subgraph PROD["Production VM - Hyper-V, Ubuntu 26.04.1"]
    EDGE["edge - techi-edge:448b5f3"]
    API["api - 52ebfc2 / d615606b"]
    MT5["mt5 gateway under Wine - f397d0b / b455c49a"]
    PG["postgres 18.7-alpine - schema 0017"]
    BK["backup timer - same disk"]
    LAB["EA lab - compile only, no network"]
  end
  subgraph MAC["Mac - development"]
    GIT["AQ + Gold Bot worktrees"]
    ENG["research engine - official backtests"]
  end
  subgraph WIN["Windows laptop"]
    TST["MT5 Strategy Tester - R6.3 research EA"]
    DEMO["MT5 DEMO execution - R5 / R6.x EAs"]
  end
  BROKER["IC Markets DEMO account *****361"]
  OP --> EDGE --> API
  API --> PG
  API --> MT5
  MT5 --> BROKER
  DEMO --> BROKER
  BK --> PG
  ENG -->|"host command record-trial"| API
  GIT -->|"manual deploy bundles"| PROD
  GIT -->|"manual package ZIPs"| WIN
  WIN -->|"manual evidence ZIPs"| GIT
```

## 2. Production VM components

| Component | Running version | State | Notes | Evidence |
|---|---|---|---|---|
| Edge (Caddy, derived image) | `techi-edge:448b5f3` | deployed, operational | Source allowlist; TLS; see restricted 07/09 | A0 03 §1; memory R4-FIX-01 *(memory only)* |
| api (FastAPI + React dashboard) | commit 52ebfc2, image d615606b | deployed, operational | One uvicorn worker by design; in-process scheduler, `paper_tick`, EA importer, MT5 reconciler | A0 03 §1, §2.2 |
| Dashboard | shipped in the api image | deployed | 20 routes, SQ/EN, PWA; effective scheduler state hidden (M-21); "System OK" too narrow (M-20) | A0 08 §2; A0 11 §2 |
| MT5 gateway (Wine terminal + Windows Python gateway) | commit f397d0b, image b455c49a | deployed, operational | DEMO only, read-only (quotes, bars, account); non-root, read-only rootfs, all capabilities dropped; egress filter to broker endpoints | A0 06 §2.2; A0 11 §4 |
| PostgreSQL | 18.7-alpine, head `0017_scheduler_context` | deployed | 47 tables, no schema drift; config-audit chain 361 rows, 0 broken; database role privileges weaken the append-only guarantees (M-07; detail restricted) | A0 03 §1 |
| Execution locks | `BROKER_WRITES_LOCKED=True`; MANUAL/AUTO DEMO writes False | deployed, verified in the running image | REAL locked; autonomous DEMO locked | A0 03 §1; brief §2 |
| Backups | 6-hourly sealed sets | operational, partial | Same volume group and virtual disk as the database; no off-VM copy; no prune; a real restore never tested (accepted by the operator 2026-12-22) (M-02, M-03) | A0 03 §1 weak 2; A0 11 §2 |
| EA compile lab | Wine MetaEditor build 6328 in a no-network container | operational (compile only) | Every recorded build 0 errors / 0 warnings; terminal layer and Strategy Tester **never ran** | A0 06 §2.3 |
| Monitoring / alerting | none | missing | Logs cover about 2 days (M-20) | A0 11 §2 |
| Host access | remote access, remote management and agent host privileges (categories only, S4-D2) | operational | Controls outside the web path are procedural (M-04, M-05, M-06; OD-03/04/05; owner: operator) | restricted `07_…` §2, §5; `18_…` M-04..M-06 |

v03.5.1 (release branch tip 1a21bd9: Part A 274f05c, Part B d06a66b, migration 0018) is **not built and not deployed**
(brief §2; A0 10). Rollback target is v03.4.11 (commit c1c201a, image 5d909d71, schema 0013). The old "F17 final safe point" would drop
schema 0007–0017 data and is obsolete as a rule (M-22, C-05, OD-13 OPEN).

## 3. AI decision path: agents → fusion → risk → PAPER

```mermaid
flowchart LR
  SCH["Scheduler ADAPTIVE_HYBRID, dry_run false"] --> SNAP["Market snapshot from gateway"]
  SNAP --> AG["4 API agents: Claude, GPT, Gemini, DeepSeek - sequential, no retries, no news input"]
  AG --> FU["Fusion: 2 directional votes, regime gate 0.66"]
  FU --> REP["Representative = highest self-confidence signal"]
  REP --> RISK["Legacy guards + PAPER account checks - RiskKernel not wired"]
  RISK --> PAPER["signal_paper ledger XAUUSD"]
  PAPER --> TICK["paper_tick: SL / TP / expiry"]
  RISK -.->|"execution.authorized false"| LOCK["Broker writes locked"]
```

- Scheduler ADAPTIVE_HYBRID with `dry_run false` since 2026-11-27; 5 of 20 runs on 11-27 were `context_expired`
  triggers for a HYBRID EA consumer that does not exist (A0 04 §1 item 10).
- Fusion: quorum 2 directional votes, regime gate 0.66; GPT answers HOLD in 95 % of valid outputs, so in practice
  DeepSeek plus one other decides (A0 04 §1 item 6). Gemini set the levels of 18 of 30 trades (item 5).
- Risk: legacy guards and PAPER account checks never fired a veto in the sample; `maq_risk` kernel is not called on
  this path (A0 04 §2; M-15).
- PAPER: 31 rows = 30 counted + 1 `sizing_error`; net −510.26 USD; crypto LLM PAPER ledger 0 rows; the crypto rule/veto strategy ledgers run but are flat with no trade (A0 04 §1; C-01; M-31).
- No learning from PAPER: dynamic weighting disabled; no trade history in prompts (A0 04 §1 item 7).

## 4. Strategy Factory: records on the server, engine on the Mac

```mermaid
flowchart LR
  OPS["Operator or scheduler"] --> CAMP["Campaign on server"]
  CAMP --> GEN["AI generator - in-sample lessons only"]
  GEN --> CAND["Candidates registered and frozen"]
  CAND --> MACENG["Mac dev worktree: engine.py / backtest.py / protocol.py"]
  MACENG -->|"record-trial / record-campaign"| TRIALS["factory_trials - append-only, hash-chained"]
  TRIALS --> LESS["trial_lessons, in-sample blocks only"]
  LESS --> GEN
```

- Production image has no `engine.py`, `backtest.py`, `protocol.py` or `holdout_eval.py` (A0 03 §2.3; A0 05 §2).
- Counts: 23 versions, 134 `factory_trials` rows (18 backtest trials, 270 runs), 4 campaigns, **0 PASS**, DSR basis N 270
  (A0 05 §1). No second host has reproduced a trial (A4-F12).
- The v03.5.1 promotion chain would refuse hold-out evaluation (`promotion.engine_not_in_build`) and has nothing to
  promote (M-11).

## 5. EA bridge, Windows and manual transfers

| Element | State | Evidence |
|---|---|---|
| AQ EA bridge (`ea_protocol`, migration 0014, importer, routes, gateway file bridge) | deployed, **inert**: no HMAC key mounted, the EA overlay is not in the running compose set, 5 `ea_*` tables with 0 rows | A0 06 §2.1; A5-F05 |
| TECHI EA in the production terminal | **not installed** | A0 06 §2.1; `docs/PROJECT_STATE.md:22` |
| Research EA R6.3 (`TechiScalpResearchEA`, package 4a864467) | runs on the Windows laptop tester only; W8 technical PASS, data CONDITIONAL, financial FAIL, NOT QUALIFIED | A0 06 §2.5; brief §2 |
| DEMO execution EAs (R5 7aea3b6, R6.2 fe31222, R6.4 dc32283) | on the same laptop and data folder as the research install; DEMO key custody open (A6-16, restricted); R6.4 F-3/F-4 confirmed | A0 06 §2.4–2.5; M-16; M-17 |
| Shared DEMO account `*****361` | used by the production gateway **and** the Windows EAs; AQ sees EA orders as foreign activity | A0 11 §3 item 5; OD-22 |
| Transfers | packages Mac → Windows, evidence ZIPs Windows → Mac, deploy bundles Mac → VM; all by hand, hashes self-attested, ZIPs with backslash paths | A0 06 §2.7; A5-F06 |
| Research evidence | `run.json` + CSVs; no EX5 hash, terminal build, model, delay or history quality; native report, Journal and Settings missing | M-18; A5-F02 |

## 6. Data flows (verified)

| # | Flow | Path | Evidence |
|---|---|---|---|
| 1 | Market data | Wine terminal → gateway → api (quotes, M15 bars, account) → snapshot → prompt. No news calendar, no trade history | A0 11 §3 |
| 2 | AI decision | agents → fusion → representative → guards → `signal_paper` → `paper_tick` → ledger | A0 04 §5 |
| 3 | Factory | server campaign → AI generator → Mac engine → host-command record → in-sample lessons | A0 05 §2 |
| 4 | EA research | Mac package → manual copy → GUI tester → manual evidence ZIP → Mac agent review. **Nothing enters AQ** | A0 11 §3; M-19 |
| 5 | DEMO execution | signed authorisations created on Windows → EA trades `*****361` | A0 11 §3 |
| 6 | Backups | pg_dump → seal → same volume group | A0 11 §3 |

## 7. Control flows and security boundaries

```mermaid
flowchart TB
  subgraph WEB["Web path - enforced in code"]
    A1["Edge source allowlist"] --> A2["Password + TOTP, replay guard"]
    A2 --> A3["Session cookie, CSRF, strict CSP"]
    A3 --> A4["Route table fails closed, writes need reauth"]
    A4 --> A5["No broker-order function, locks in code"]
  end
  subgraph PROC["Outside the web path - procedural only"]
    B1["Agent host privileges (M-06)"]
    B2["Host remote access and management (M-04, M-05)"]
    B3["Database role privileges (M-07)"]
  end
  subgraph WINB["Windows - EA and procedure"]
    C1["Compiled DEMO checks in TECHI EAs"]
    C2["DEMO signing-key custody (A6-16)"]
  end
  PROC -.->|"procedural controls only (M-06)"| WEB
```

- Edge access path: M-28 (MEDIUM, OPEN; OD-35; owner: operator; detail in restricted `07_…` §2).
- All 128 classified routes map to one admin role (A0 11 §4; A0 08 §6.4).
- REAL prevention is proven only for AQ Python paths; terminal-level coverage is open (M-09; OD-28; detail restricted).

## 8. Missing integrations

| Missing link | Consequence | Finding |
|---|---|---|
| Windows → AQ evidence import | AQ cannot see or learn from EA research or DEMO results | M-19 |
| AQ → Windows job dispatch | Manual GUI runs; no reproducibility | M-18, A5-F07 |
| Engine on a research host or in a release image | Promotion cannot run; every result depends on the Mac | M-11 |
| Isolated hold-out evaluator | Hold-out relies on code guards and Mac file custody | M-10 |
| Off-VM backups (a restore test is not required since 2026-12-22, OD-02) | Single point of loss for data and backups | M-02, M-03 |
| Monitoring and alerts | Silent failures (for example about 23 h without automatic AI runs) | M-20, M-21 |
| PAPER → learning | No feedback from results | M-15 |
| EA lifecycle in AQ | EA versions, assignments and heartbeat invisible | M-19 |
| CI | Actions blocked by billing since 2026-11-21 | M-24; OD-29 |

## 9. Outdated architecture references

These still describe Linode, NPM, cloud-first (ADR-0014), Proxmox, a separate mt5 VM, or the EA running in the
production terminal. **Recommendation: mark them superseded or historical in a separate, operator-approved docs
change (OD-30, OD-31, both OPEN). Not edited here; no ADR is marked accepted.** Paths are on `techi/v0351-release`
@ 1a21bd9 unless noted.

| Document | Outdated content | Recommendation |
|---|---|---|
| `docs/adr/0014-cloud-first-deployment.md` | Accepted cloud-first on one Linode VM | Superseded by ADR-0017 Rev. 2 once that is accepted |
| `docs/adr/0004-mt5-deployment.md` | Accepted: MT5 gateway on a Windows VPS | Superseded for DEMO by ADR-0016 on acceptance (stays for REAL) |
| `docs/adr/0016-mt5-wine-demo-gateway.md` | Rev. 1 "dedicated on-prem VM", Proxmox; still Proposed though the gateway is deployed | Rev. 2 (Hyper-V, containerised) exists only on branch `techi/docs-recovery` (Proposed), formerly uncommitted in the main checkout; commit with approval |
| `docs/adr/0017-on-premises-deployment.md` | Rev. 1 "dedicated Proxmox server", three VMs | As above (Rev. 2 preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed)) |
| `docs/adr/README.md` | 0014 Accepted; 0016/0017 Rev. 1 titles | Update with the ADR sync |
| `docs/adr/0021-automated-demo-execution.md` (untracked, main checkout only) | Automated DEMO via the gateway | Superseded candidate (OD-30) |
| `docs/phase-3/ARCHITECTURE.md` | §6 Windows single host; cloud-first banner | Historical |
| `docs/phase-3/CLOUD_ARCHITECTURE.md`, `CLOUD_AI_RUNTIME.md`, `CLOUD_DATABASE_MIGRATION.md`, `CLOUD_OPERATIONS.md`, `CLOUD_SECURITY.md`, `CLOUD_TEST_MATRIX.md`, `MT5_CLOUD_OPTIONS.md`, `LINODE_DEPLOYMENT_DESIGN.md` | "Architecture accepted (ADR-0014)"; Linode, NPM | Superseded |
| `docs/phase-3/DOCKER_TOPOLOGY.md`, `PHASE_3_REVISED_ROADMAP.md` | Linode overlay, NPM ingress; cloud-first roadmap | Superseded |
| `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md`, `H3_C_REVIEW.md`, `H3_B_GOVERNANCE_DRAFTS.md`, `H3_B_REVIEW.md`, `H2_MT5_WINE_DESIGN.md`, `H2_FINAL_REVIEW.md`, `H2_ARCHITECTURE_AUDIT.md` | Proxmox, separate mt5 VM, Linode/NPM | Historical; Rev. 2 notes exist uncommitted in the main checkout |
| `docs/phase-3/IMAGE_SECURITY_R5B8.md`, `R5B_*`, `R5D_*`, `R5E_*`, `R5F_*`, `R5G_*` reports | NPM / Linode context | Historical reports; keep, index as history |
| `docs/architecture/phase1.md`, `phase2.md` | Windows MT5 machine + Mac backend | Historical (Phase 1/2) |
| `docs/PROJECT_STATE.md` (v03.5.0 section), `CLAUDE.md` (EA bridge, R5-B Linode/NPM sections), `work/specs/TECHI_EA_PROTOCOL_V1.md` (outside Git) | TECHI Strategy EA attached in the single production terminal as future execution authority | Mark as design context only (C-10); replaced by Agent 1 and Agent 4 deliverables |
| `compose.linode.yaml` (config, not a doc) | Linode overlay | Close with OD-30 |

## 10. Contradictions and NOT VERIFIED (architecture scope)

- A0 doc 11 says "152 commits not on origin" and "65 local-only Gold Bot commits"; after Stage 3 every local branch
  equals GitHub (brief §2). M-01 is mitigated for source; no tags or releases exist and CI is still blocked.
- ADR-0017 Rev. 2 (preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed)) records the VM as "about 8 GB RAM" (operator-provided, 2026-11-16) and "office LAN only,
  no VPN"; A0 measured 15 GiB (A0 13 §1), and the current home access path differs from that text (M-28, OD-35).
- NOT VERIFIED: rendered dashboard EA state; EA importer runtime activity; Hyper-V host edition and capacity; Linode VM
  current state; host-level backups; the live status of one broker-server entry (M-09, OD-28; A0 `findings.json` `not_verified`).
