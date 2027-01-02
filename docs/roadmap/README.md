# TECHI Agent Quant: master roadmap

**Date:** 2026-11-28 · **Owner:** Engineering Program Manager (A2a.1 Stage 4) · **Status:** planning document. It approves nothing.

**This file replaces the 2026-11-03 roadmap** (the upstream "2026 大升级计划", historical phase `L-0`, **recommended** for closure as superseded; the closure itself waits for OD-30). The older files `01-audit.md` … `05-ux-and-branding.md` in this folder are upstream history. Where they are kept or archived is set in [../evidence/DOCUMENTATION_MIGRATION_MAP.md](../evidence/DOCUMENTATION_MIGRATION_MAP.md).

| Read next | For |
|---|---|
| [NEXT_ROADMAP_2026-12.md](NEXT_ROADMAP_2026-12.md) | **2026-12-19; steps 1 to 5 approved for development (OD-46):** architecture review, phase review and the next steps for market-data routing, terminals and charts |
| [CRITICAL_PATH.md](CRITICAL_PATH.md) | critical path, dependency graph, parallel tracks, decision gates, execution sequence |
| [../PENDING.md](../PENDING.md) | per-phase work, acceptance, tests, model, approvals; the 69 historical phases |
| [PHASE_REGISTRY.json](PHASE_REGISTRY.json) | machine-readable registry (16 program phases, 69 historical phases) |
| [../PROJECT_STATE.md](../PROJECT_STATE.md) · [../RELEASE_STATUS.md](../RELEASE_STATUS.md) | current system and release state |
| [../phase-3/DECISIONS.md](../phase-3/DECISIONS.md) | decision log, including the A0 operator decisions OD-01..OD-35 |
| [../SECURITY_AND_RISK.md](../SECURITY_AND_RISK.md) · [../GOVERNANCE.md](../GOVERNANCE.md) | risks, incidents, approval rules |
| [../architecture/TO_BE_ARCHITECTURE.md](../architecture/TO_BE_ARCHITECTURE.md) · [../architecture/INTEGRATED_RESEARCH_ENGINE.md](../architecture/INTEGRATED_RESEARCH_ENGINE.md) | target architecture behind A3–A5 (Docker-first, OD-20 decided 2026-11-30) |
| Gold Bot repo `docs/GOLD_BOT_ROADMAP.md`, `docs/GOLD_BOT_PENDING.md` | EA-side detail for Program B |

## 1. Baseline (2026-11-28)

> The baseline of the day this roadmap was written, kept as history. The release in production is in the generated block
> of [PROJECT_STATE](../PROJECT_STATE.md). The statuses in §2 were reconciled 2026-12-30 with production.

**Production** (on-prem Hyper-V VM, Ubuntu 26.04.1) runs **v03.5.0**:

| Component | Version |
|---|---|
| api | commit 52ebfc2, image d615606b |
| gateway | commit f397d0b, image b455c49a |
| schema | `0017_scheduler_context` |
| edge | `techi-edge:448b5f3` |

Source: A0 doc 21; `pending_phases.json` `production_reference`.

**Locks (unchanged):**
- `BROKER_WRITES_LOCKED=True`;
- MANUAL and AUTO DEMO writes are False;
- REAL trading is locked;
- autonomous DEMO is locked.

**Governance:**
- **A0 = PASS (2026-11-30)** with the operator's written waiver of incidents I-01, I-03 and I-04, subject to documented residual-risk checks (doc 21 §1, §6; [DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11)). Before that waiver A0 was a CONDITIONAL PASS.
- A0 recorded all 35 decisions as OPEN. The [decision register](../phase-3/DECISIONS.md#a0-register) records later approvals and their scope.
- **No autonomous campaign is authorised by this roadmap.**

**Protected hold-out:** never evaluated and never used for selection or tuning, but **not untouched**. Data on or after 2026-08-10 was displayed incidentally during A0 (I-01, I-08; doc 21 §3).

**Research result to date:** no component has demonstrated an edge (A0 M-14).
- Factory: 0 of 270 runs pass.
- W8, July 2026: S01 FAIL (PF 0.44) and S02 FAIL (PF 0.81), both NOT QUALIFIED.
- AI-signal PAPER: −510.26 USD over 30 counted trades.

## 2. Program overview

Status values:
- `COMPLETE (CONDITIONAL PASS)`;
- `STARTED (partial)`: only the A2a.1 work listed in §3;
- `NOT STARTED`;
- `BLOCKED`.

Efforts are A0 engineering estimates (doc 16), not commitments.

### Program A: platform

| Id | Phase | Status | Depends on | Key decisions | Effort | Class |
|---|---|---|---|---|---|---|
| A0 | Full System Audit | **COMPLETE (PASS with waivers, 2026-11-30)** | — | waiver of I-01/I-03/I-04 (granted 2026-11-30, [DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11)) | done | governance |
| A1 | Pending Release Completion | STARTED (partial): D3 in production on both gateways (2026-12-18, 2026-12-24), acceptance open (AQ #10) | A2 P0 track | OD-10, OD-12, OD-13, OD-25, OD-31, OD-30; Part B: OD-08, OD-09, OD-11, OD-32 | 2–3 d + approvals | mandatory |
| A2 | Core Platform Stabilization | **STARTED (partial)**: P0 track partly done by A2a.1 | A0 | P0: OD-01..OD-07, OD-28; stabilization: OD-27, OD-29, OD-32, OD-35 | P0 1.5–2.5 d + operator 2–4 h; stabilization 4–6 d | mandatory |
| A3 | Integrated Research Engine (Docker-first; was "Windows Research Lab") | COMPLETE (CONDITIONAL PASS) 2026-12-01; research worker in production since 2026-12-04 | A2 P0 track, B1 | OD-20 (decided), OD-09, OD-22 | ~8–12 d | capability |
| A4 | Evidence Integration | STARTED (partial): importer and storage in production since v03.6.0-rc1 / v03.6.1-rc1 (2026-12-01) | A3 (bundle format), A2 stabilization track (role split) | — | 3–4 d | capability |
| A5 | Strategy Factory & Learning Loop v2 | STARTED (partial): in production since v03.8.0-rc2 (2026-12-02); validator not installed, paid agents closed | A4 | OD-16, OD-17, OD-18, OD-19, OD-09, OD-08 | ~10–15 d | capability |
| A6 | Research Infrastructure & Historical Data | STARTED (partial): in production since v03.9.0-rc3 (2026-12-04); V 2022-2023 reserved | A2 P0 track (hold-out boundary) | OD-09, OD-33, OD-34, OD-06 | operator 1–2 h + 3–5 d | capability |
| A7 | AI Trading & PAPER Improvement | **STARTED (partial)**: the OD-07 scorecard measures since 2026-12-27; its results are read-only in the dashboard since v03.39.0-rc1 (2026-12-28) | A2 P0 track | OD-06, OD-07, OD-12, OD-23, OD-24 | 0.5 d + 1 d + forward time | optional (counterfactual recommended) |
| A8 | Dashboard & Operational Integration | STARTED (partial): UI-1 deployed and accepted 2026-11-30, dashboard V3.1 in production since 2026-12-22; global AI assistant (OD-58) installed 2026-12-28 with v03.40.0-rc1; Claude on the server with the operator's subscription (OD-59); AI Control Center (OD-60) installed 2026-12-28 with v03.41.0-rc1; first improvement cycle (OD-61): installed 2026-12-29 with v03.42.0-rc1; research intelligence, cycle 1 (OD-62): installed 2026-12-29 with v03.43.0-rc1; tool calls of the assistant and the feasibility map (OD-63): installed 2026-12-30 with v03.44.0-rc1; the map ran once 2026-12-30, a diagnosis; edge discovery, cycle 2 (OD-64, OD-65): installed 2026-12-31 with v03.45.0-rc2, T2 ran once: NO-GO, no qualified candidate; real market state instead of holiday dates (OD-66): installed 2026-12-31 with v03.46.0-rc1; technical closure of Scalping and research reorientation (OD-67): written 2026-12-31; P6 stopped by the operator and the gateway installed on both terminals the same day; P7 activated by the operator as a technical experiment; edge discovery, cycle 3 (OD-68): 2027-01-01, 26 ideas, no qualified candidate, nothing to run; audit of the research method (OD-69): 2027-01-02, nothing changed; research method 3 (OD-70): 2027-01-02, built and tested in LAB, not active; decision A (three verdicts in every new LAB study) in force since 2027-01-02, B to E not approved; [inventory of the recorded studies](../phase-3/SF_STUDY_INVENTORY.md), version 9eb2ce6a looked at and closed; [adaptive market intelligence](../phase-3/SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md#13-development-roadmap) (OD-71): 2027-01-02, international research and audit, no qualified candidate, its roadmap waits for the operator | A2 stabilization track (health); A4 (UI-4 only) | OD-26 | UI-1 1–2 d; UI-2..4 ~6–9 d | UI-1 mandatory, rest optional |
| A9 | Final Integrated Acceptance | NOT STARTED | A1..A8, B1..B3 | operator acceptance | 2–3 d | governance |

### Program B: EA and research execution

| Id | Phase | Status | Depends on | Key decisions | Effort | Class |
|---|---|---|---|---|---|---|
| B1 | R6.4.1 Safety Remediation | COMPLETE (CONDITIONAL PASS); no install on a terminal is approved | A0 | OD-14 | 0.5–1 d | mandatory before any R6.4 install |
| B2 | Windows Acceptance W9–W13 | NOT STARTED | B1 | OD-14, OD-22 | operator ~1 d | capability |
| B3 | R6.5 Research Integration | STARTED (partial): B3 hypotheses tested 2026-12-04, no qualified candidate | A6 (data), A3 (engine + manual Windows package) | OD-16, OD-17, OD-06, OD-15, OD-34 | 3–4 d | capability |
| B4 | Strategy Campaigns | STARTED (partial): campaigns run in production since 2026-12-04, no qualified strategy | B3, A5 (LL-3..LL-5) | OD-16, OD-17, OD-19 + campaign/AI budget approval | 1–2 weeks elapsed | conditional |
| B5 | Controlled DEMO Execution | **BLOCKED** | B2, A4, OD-22, explicit written operator approval | OD-22 | operator 5 d elapsed | conditional |
| B6 | Integrated EA Lifecycle Management | NOT STARTED | A4, A8 (UI-4), B5 | OD-20 (B6 EA location still open) | 5–8 d | optional |

Sources: doc 16 overview (lines 26–44), doc 17 phase table, `roadmap.json`. The decision lists add assignments that A0 left open; they are listed in [CRITICAL_PATH.md §7](CRITICAL_PATH.md#7-differences-from-a0-recorded-here).

The operator deferred OD-02 production activation until centralized NPM migration
is complete on 2026-11-29. The existing six-hour timer remains operational. Caddy
and its recovery materials remain in place. External HTTPS and the actual proxy
source remain unverified. A2 P0 remains incomplete.

## 3. A2: how the A0 "A2a/A2b" split is represented

A0 doc 16 (line 8) recommended splitting A2 into **A2a** (P0 continuity and security, first) and **A2b** (stabilization). The reason was that the largest A0 risks are loss of source or backups and remote-control paths, not missing features. To keep the official ids, A2 stays **one program phase with two workstreams**:

| Workstream | = A0 label | Order | Scope |
|---|---|---|---|
| **A2 P0 continuity & security track** | A2a | runs **first**; A1, A3, A6, A7 wait for it | off-Mac source copy; off-VM backup + retention (restore drill not planned, OD-02); host remote access, remote management and agent privileges (M-04..M-06, owner: operator); hold-out boundary + custody; REAL-credential statement |
| **A2 stabilization track** | A2b | after the P0 track; before v03.5.1 Part B | DB role split; DB timeouts and lock logging; session-touch throttle; healthcheck + alert channel; backup prune; log retention; CI billing + PostgreSQL CI + CVE review; egress allowlist; terminal build pin |

**A2a.1 has already executed part of the P0 track.** "A2a.1" is the operator-directed first increment of that track. Source: the Lead's summary of A2a.1 Stages 1–3 in the Stage 4 brief (`work/a2a1-stage4/STAGE4_BRIEF.md` §2).

| P0 item | State | Evidence |
|---|---|---|
| Repository and documentation inventory (Stage 1) | **DONE** (PASS) | Stage 4 brief §2 |
| Source off the Mac (M-01, historical `GH-SYNC`) | **DONE** (Stage 3 PASS: private push; 38/38 AQ and 25/25 Gold Bot branches equal GitHub at the end of Stage 3, before the Stage 4 branch `techi/docs`; 0 unpushed) | Stage 4 brief §2. Gate commits 52ebfc2, f397d0b, 1a21bd9, dc32283 and 883cfa0 are present in the origin remote-tracking refs (`git log --remotes=origin`, 2026-11-28). OD-01 is still formally OPEN |
| Mac workspace backup on external HDD (Stage 2) | **DONE, CONDITIONAL**: unencrypted by operator choice; secret-bearing items excluded (they exist only on the Mac); the read-back may have been served from cache | Stage 4 brief §2 |
| Off-VM **production** backup + retention (M-02, `BK-9`) | **Ran 2026-12-09 to 2026-12-13 (NAS); disabled by operator policy since 2026-12-13**: verified local backups only. The HDD copy is of the Mac, not of the production VM backups | doc 17 M-02; [DECISIONS OD-02](../phase-3/DECISIONS.md#state-20261219) |
| Restore drill (M-03) | **NOT PLANNED** (operator, 2026-12-22): never done, risk accepted | OD-02 |
| Host remote access, remote management, credential rotation, agent host privileges (M-04..M-06, `SEC-ROT`; owner: operator) | **NOT DONE** | docs 17, 21 §6 |
| Hold-out boundary + custody (M-10, OD-06, OD-07) | **NOT DONE** | doc 19 |
| REAL-credential statement (M-09, OD-28) | **NOT DONE** | doc 19 |
| GitHub access hygiene found in Stage 3: third-party app access and deploy-key permissions (S4-D6 DEFERRED), dependency alerts and secret scanning off | **NOT DONE** | Stage 4 brief §2 |
| Two 8-digit test-fixture numbers ending in 361: real or synthetic | **NOT VERIFIED** | Stage 4 brief §2 |

Wave 1 backup and host-security tooling are integrated in development. RustDesk removal was verified and OD-03 is closed. TECHI Agent and existing SSH administration are retained by operator decision. Host-security acceptance remains pending. The broader A2 stabilization track is **NOT STARTED**. GitHub Actions remain blocked by billing (historical `CI-BILL`).

## 4. Mandatory stabilization vs optional improvement

**Mandatory**: needed whatever the research direction, because it removes loss, safety or dated risks.

| Item | Phase | Why |
|---|---|---|
| Remaining P0 continuity & security items | A2 P0 track | M-01..M-06, M-09, M-10 (HIGH) |
| D3 gateway offset fix, **live before 2027-03-14** | A1 | M-23. Without it there are ~2 weeks without AI analyses or PAPER |
| v03.5.1 Part A (0.25 % EA experimental PAPER rule), rollback baseline replacing "F17 final safe point" | A1 | M-22 (F17 rollback destroys data); a tighten-only rule |
| ADR and governance sync; formal closure of superseded phases | A1 | M-30: governance documents do not describe production |
| DB role split, monitoring and alerts, DB timeouts, CI | A2 stabilization track | M-07, M-20, M-24, M-25 |
| R6.4.1 fixes before any R6.4 installation | B1 | M-16: confirmed DEMO-path defects F-3, F-4 |
| Effective-state ribbon and scheduler banner (UI-1) | A8 | M-21: the operator could not see that scheduled analysis was off |

**Capability building**: needed for the research programme, sequenced after the mandatory work:
- A3 Integrated Research Engine (Docker-first);
- A4 Evidence Integration;
- A5 Learning Loop v2;
- A6 historical data;
- B2 Windows acceptance;
- B3 R6.5.

**Optional or conditional**: only if approved, and only after their gates:
- A7 beyond the read-only counterfactual (shadow A/B, crypto);
- A8 UI-2..UI-4;
- B4 campaigns (each needs campaign and AI-budget approval);
- B5 DEMO execution (BLOCKED; explicit approval);
- B6 EA lifecycle;
- historical backlog items marked *defer* in [../PENDING.md](../PENDING.md#4-the-69-historical-phases-by-recommended-action).

## 5. Sequencing (summary)

A0 recommended sequence:

```
A0 → A2 P0 track → A1 → A2 stabilization track → A3 → A4 → A5 → B3 → B4 → A9
```

These run in parallel and are owned separately:
- B1 (Gold Bot repo);
- A8 UI-1 (dashboard);
- A6 tools;
- the A7 read-only counterfactual;
- the operator's one-hour Windows items.

Full detail, including the strict-dependency critical path, the tracks without code-ownership conflict, the decision gates G0..G12 and the step-by-step execution sequence, is in [CRITICAL_PATH.md](CRITICAL_PATH.md).

**Hard deadline: D3 gateway fix live before 2027-03-14** (target 2027-02-28).

Other dated items:
- next base-image bump ≥ 2026-12-01 (A2);
- crypto Phase 2 review ~2027-02-22 (A7).

## 6. Historical phases

A0 recovered **69 historical phases that are not COMPLETE** (`pending_phases.json`).

By A0 class:

| A0 class | Count |
|---|---|
| PENDING | 18 |
| IMPLEMENTED_NOT_ACCEPTED | 16 |
| SUPERSEDED | 14 |
| PARTIALLY_IMPLEMENTED | 8 |
| IMPLEMENTED_NOT_DEPLOYED | 6 |
| BLOCKED | 4 |
| NOT_VERIFIABLE | 2 |
| ABANDONED | 1 |

Doc 02 lists a further 34 COMPLETE phases (for example P1, H3-D, INFRA-04, F3–F6, SF-1, SF-2A, v0350). Those are history only.

Every one of the 69 keeps its original id and A0 class. Each is mapped either to a program phase or to *close as superseded*. *Close as superseded* is an A0 **recommendation, not an accepted closure**: the 17 stay open records until the operator decides OD-30 (OD-31, OD-13 and OD-14 where the registry lists them):

| Target | Historical ids |
|---|---|
| A1 | `MT5-D3`, `v0351`, `RISK-025`, `SF-2B` (with A6), `OD-P5` (with A2), `LC`, `MT5-D2`, `MT5-LU`, `3.2a`, `P2.5/ADR-0013`, `3.7/ADR-0016`, `H3-B`, `H3-C` |
| A2 | `BK-9`, `GH-SYNC`, `SEC-ROT`, `OD-P5` (custody), `3.8`, `H2`, `SCH` (retention), `CI-BILL`, `B-2`, `BASE` |
| A3 | `EA-LAB` |
| A4 | `TQIP-P1-P2` (importer part), `LIVE-PAPER` |
| A5 | `TQIP-P1-P2` (Learning Loop part) |
| A6 | `TQIP-P3`, `SF-2B` (engine and evaluator host) |
| A7 | `TQIP-P5`, `F7`, `AIR`, `F17-A`, `3.4`, `3.5`, `CR-2`, `CR-3..5` (not authorised) |
| A8 | `SCH` (banner), `L10N`, `TQIP-P1-P2` (views) |
| A9 | `LC` (first transition), `3.8` (release acceptance), `FACR` (backlog after A9) |
| B1 | `R6.4.1`, `R6.4` |
| B2 | `W9-W13`, `R5-SB`, `R5` |
| B3 | `W8`, `R6.3`, `R6.5`, `R6-C`, `TQIP-P6` (optional) |
| B4 | `R6.5` (Campaign 6), `SF-MTF-H1` |
| B5 | `W15` |
| B6 | `EA-PROD`, `EAB`, `SF-3`, `EA-V1`, `LIVE-PAPER` |
| close as superseded (17; recommended, not accepted; OD-30 OPEN) | `R6-A..D/R6.1/R6.2`, `SF-4`, `3.3`, `3.6`, `F17-BL`, `ADR-0021`, `F18-B`, `F18-C2`, `3.2b`, `3.1B`, `R5-B..G`, `P2`, `L-1`, `L-0`, `GB-LEG`, `CAMP-3`, `v03.4.5` |

Per-phase detail: [../PENDING.md §4](../PENDING.md#4-the-69-historical-phases-by-recommended-action) and [PHASE_REGISTRY.json](PHASE_REGISTRY.json) (`historical_phases`).

**One change since A0:** `GH-SYNC` (source only on the Mac) is now done by A2a.1 Stage 3. Its A0 class stays PENDING until the closure is recorded.

## 7. Rules that apply to every phase

- **No decision is approved** until the operator records it in writing. The incident waiver of I-01, I-03 and I-04 was granted in writing on 2026-11-30 ([DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11)).
- Every deploy, host change, Windows install, campaign, hold-out evaluation and DEMO run needs its own approval (doc 16, "Required operator approvals" rows).
- Never infer acceptance from implementation. A phase is accepted only against its written acceptance criteria.
- **Hold-out:**
  - no read of data on or after the canonical boundary (OD-06, OPEN; A0 guard 2026-08-10);
  - no tuning on July 2026;
  - never describe the hold-out as untouched.
- Test minimally and in a targeted way: the "minimum necessary tests" per phase are in [../PENDING.md](../PENDING.md).
