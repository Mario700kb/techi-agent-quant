# Critical path, parallel tracks and decision gates

**Date:** 2026-11-28 · **Status:** planning document. Written approvals and their scope are in the [decision register](../phase-3/DECISIONS.md).
**Companion files:** [README.md](README.md) (roadmap) · [PHASE_REGISTRY.json](PHASE_REGISTRY.json) · [../PENDING.md](../PENDING.md).
**Sources:** A0 docs 16 and 17, `roadmap.json` and `dependencies.json` (`work/a0-full-system-audit/`). Where this file differs from A0, it says so.

> **Met 2026-12-18:** the D3 fix is deployed on the primary gateway ([record](../evidence/deploy/V03250_WEEKEND1_DEPLOYMENT.json)). The text below is the plan of 2026-11-28. What remains is to observe the DST switch.
>
> **HARD DEADLINE: 2027-03-14.** The gateway D3 server-time offset fix (historical `MT5-D3`, phase **A1**) must be live before the US DST change on 2027-03-14. Without it, from 2027-03-14 to 2027-03-28 the freshness classifier refuses IC Markets quotes (fail-safe). That means no AI analyses, no PAPER and no factory quote history for about two weeks.
> - **Target: 2027-02-28.** Doc 02 recommends it, and it leaves two weeks of buffer.
> - **Evidence:** `pending_phases.json` `MT5-D3.deadline`; doc 18 M-23; doc 02, `MT5-D3` row.
> - **Approach:** OD-25 option A was approved for local code and synthetic tests. Re-detect the offset after the account
>   login. Development integration is complete at `3423d23`. Offline image candidate built from the verified gateway base. The exact digest has conditional deploy approval. A2 P0 is incomplete and a D3 exception is pending. Operational acceptance and deployment approval remain pending ([OD-25](../phase-3/DECISIONS.md#od-25)).

## 1. How A2 is represented

A0 doc 16 (line 8) proposed splitting A2 into "A2a" and "A2b". The official id stays **A2**. The split becomes two workstreams inside A2:

| Workstream inside A2 | A0 label | Runs | Closes (A0 master findings) |
|---|---|---|---|
| **A2 P0 continuity & security track** (`A2-P0` below) | A2a | first, before every other A phase | M-01..M-06, M-09, M-10 |
| **A2 stabilization track** (`A2-ST` below) | A2b | after the P0 track | M-07, M-20, M-24, M-25, M-28 |

Dependency rules:
- Other phases that A0 made depend on "A2a" depend on the **P0 track** only.
- Phases that A0 made depend on "A2b" depend on the **stabilization track** only.
- A2 as a whole is complete only when both tracks are complete.

OD-02 production activation is deferred by operator decision until centralized NPM
migration completes. The current six-hour timer remains operational. In parallel,
OD-03 RustDesk removal is complete. OD-04 retains the
required TECHI Agent and OD-05 preserves existing SSH and administrative access.
OD-28 requires an operator statement. Offline D3 release readiness is independent
of these actions. The A2 P0 gate remains incomplete.

## 2. Critical path

**A0 recommended sequence** (doc 17 line 13, `dependencies.json` `critical_path`):

```
A0 -> A2-P0 -> A1 -> A2-ST -> A3 -> A4 -> A5 -> B3 -> B4 -> A9
```

Strict dependencies are looser than this sequence. Doc 17's phase table shows:
- **A1 and A2-ST both depend only on A2-P0.** A0 puts A1 first because it is small, tighten-only and carries the dated D3 fix. The DB role split in A2-ST must still land before v03.5.1 **Part B** (doc 16, A2b "Sequential work").
- **B3 depends on A3 and A6, not on A5.** B3 can run in parallel with A5, and B4 waits for both.
- **A3 also depends on B1** (doc 17 row A3), so the EA safety fix sits on the research path.

**Longest strict chain** (the true critical path for planning):

```
A0 -> A2-P0 -> A2-ST -> A4 -> A5 -> B4 -> A9
          \-> B1 -> A3 --/      (A4 needs A3's bundle format and A2-ST's role split)
```

**Duration drivers.** Effort figures are the A0 engineering estimates from doc 16. They are not commitments.
- **A3:** engine image + job queue 4–6 d, `ea-build` + manual Windows package 3–4 d, optional Wine tester spike 1–2 d (estimate after the 2026-11-30 OD-20 decision; no VM).
- **A5:** about 10–15 d.
- **B4:** 1–2 weeks elapsed.
- **Operator decision latency** is the largest unknown.

**Dated items that are not on the critical path but must not slip:**

| Date | Item | Phase |
|---|---|---|
| **2027-03-14 (hard)** | D3 gateway fix live (target 2027-02-28) | A1 |
| ≥ 2026-12-01 | Next regular base-image bump under the 7-day rule (`BASE`) | A2-ST |
| ~2027-02-22 | Crypto Phase 2 paper review gate (`CR-2`) | A7 |

**Recommendation (not a decision):** if A2-P0 is not closed by **2027-02-14**, run the D3 gateway release as a separate A1 exception, with its own deploy approval, rather than waiting for A2-P0. A0 already allows "D3 fix parallel to v03.5.1-a" (doc 16, A1 "Parallelizable work").

## 3. Dependency graph

```mermaid
flowchart TD
  classDef crit fill:#fde2e2,stroke:#b42318,stroke-width:2px;
  classDef blocked fill:#eeeeee,stroke:#666,stroke-dasharray: 4 3;
  classDef done fill:#e3f4e8,stroke:#1a7f37;
  classDef gate fill:#fff7d6,stroke:#9a6700;

  A0["A0 Full System Audit<br/>COMPLETE, CONDITIONAL PASS"]:::done
  subgraph A2["A2 Core Platform Stabilization"]
    A2P0["A2 P0 continuity & security track<br/>(A0 label A2a), partly done by A2a.1"]:::crit
    A2ST["A2 stabilization track<br/>(A0 label A2b)"]:::crit
  end
  A1["A1 Pending Release Completion<br/>Part A, D3 gateway, rollback baseline, ADR sync"]:::crit
  D3{{"D3 gateway fix live<br/>before 2027-03-14"}}:::gate
  A3["A3 Integrated Research Engine"]:::crit
  A4["A4 Evidence Integration"]:::crit
  A5["A5 Strategy Factory & Learning Loop v2"]:::crit
  A6["A6 Research Infrastructure & Historical Data"]
  A7["A7 AI Trading & PAPER Improvement"]
  A8["A8 Dashboard & Operational Integration"]
  A9["A9 Final Integrated Acceptance"]:::crit
  B1["B1 R6.4.1 Safety Remediation"]
  B2["B2 Windows Acceptance W9-W13"]
  B3["B3 R6.5 Research Integration"]:::crit
  B4["B4 Strategy Campaigns"]:::crit
  B5["B5 Controlled DEMO Execution<br/>BLOCKED"]:::blocked
  B6["B6 Integrated EA Lifecycle Management"]
  PB{{"v03.5.1 Part B gate<br/>OD-08, OD-09, OD-11, OD-32 + PG tests"}}:::gate

  A0 --> A2P0
  A0 --> B1
  A2P0 --> A1
  A2P0 --> A2ST
  A2P0 --> A3
  A2P0 --> A6
  A2P0 --> A7
  A1 --> D3
  A2ST -.->|DB role split| PB
  PB -.->|Part B release inside A1| A1
  B1 --> A3
  B1 --> B2
  A2ST --> A4
  A2ST --> A8
  A3 --> A4
  A3 --> B3
  A6 --> B3
  A6 -.->|validator host| A5
  A4 --> A5
  A4 -->|UI-4| A8
  A4 --> B5
  A4 --> B6
  A5 -->|LL-3..LL-5| B4
  B3 --> B4
  B2 --> B5
  B5 --> B6
  A8 -->|UI-4| B6
  A1 & A2ST & A5 & A6 & A7 & A8 & B2 & B3 --> A9
```

Solid arrows are A0 phase dependencies (doc 17). Dotted arrows are infrastructure or gate links. Red nodes lie on the A0 recommended sequence.

## 4. Parallel tracks without code-ownership conflict

Each track has one owner area. Two phases in the same track run **one after the other**. Phases in different tracks may run in parallel once their gates are met.

| Track | Owner area | Phases (in order) | Conflict rule |
|---|---|---|---|
| T1 Host & infrastructure | production VM host: services, backups, host privileges, systemd, network | A2-P0 host items → A2-ST host items (healthcheck, retention, egress) → 3.8 drill | No host change during a deploy window of T2 |
| T2 AQ release train | `maq-api`, gateway, migrations, deploy scripts | A1 gateway (D3) → A1 Part A → A2-ST role split → A1 Part B → A4 migration/importer → A7 shadow A/B | **One release at a time.** Plan migration numbering: Part B owns 0018, so the A4 `research_*` migration must come after it or be renumbered |
| T3 Gold Bot repository | EA source (`techi-gold-bot`) | B1 → B3 | No AQ code; no conflict with T2 |
| T4 Operator Windows laptop | the manual native Windows bench: tester validation, compile cross-check, DEMO execution acceptance | W8 artefacts + R5-SB statement → B2 (W9–W13) → A6 export (2018–2023) → EA-LAB re-run → manual A3 packages → B5 (only if approved) | **One activity at a time.** Never run tester research during N-tests or DEMO execution (M-17). Research runs only from AQ-built packages (A3 §5) |
| T5 Integrated Research Engine (Docker) | research-engine and ea-build containers in TECHI Quant | A3 → B3 regression runs → B4 campaigns | No Windows VM (OD-20 decided 2026-11-30); engine placement OD-09 |
| T6 Dashboard | `dashboard/` | A8 UI-1 → UI-2 → UI-3 → (A4 read-only cards) → UI-4 | A4 cards are built inside this track, so the dashboard has one owner |
| T7 Offline research & data | research tools, validator host, read-only analysis | A6 data tools → A7 counterfactual (read-only, after OD-23) → A5 lesson builder | The hold-out guard applies (OD-06/OD-07): no read of post-boundary data |
| T8 Documentation & governance | `docs/`, ADRs, decision log | A2a.1 Stage 4 integration → A1 ADR sync (OD-31) → OD-30 closures | Commits only with operator approval |

**Safe parallel bundles:**
- **Right after the A0 waiver and the P0 decisions:** T1 (A2-P0), T3 (B1), T6 (A8 UI-1), T8 (ADR sync), plus the T4 operator 1-hour items.
- **After A2-P0:** T2 (A1), T7 (A6 tools, A7 counterfactual), T4 (B2 once B1 passes QA).
- **After A2-ST and A3:** T2 (A4), T5 (A3 → B3), T7 (A5), T6 (UI-2/UI-3).

## 5. Decision gates

A gate opens only when the listed decisions are **recorded in writing**. Today every gate is **closed**.

| Gate | Opens | Needs and approval scope | Notes |
|---|---|---|---|
| G0 A0 acceptance | everything after A0 | **OPEN since 2026-11-30**: waivers of I-01, I-03, I-04 granted with residual-risk checks; OD-03 closed; OD-06 A; OD-23 A | Doc 21 §6 |
| G1 P0 track | A2-P0 remaining items | OD-01, OD-02, OD-03, OD-04, OD-05, OD-06, OD-07, OD-28 | OD-01's substance was executed by A2a.1 Stage 3, but the decision is still OPEN |
| G2 EA fix | B1 | OD-14 | Implementation approval. Installing the package is a separate approval |
| G3 Releases | A1 | OD-10, OD-12, OD-13, OD-25, OD-31; OD-30 for the 17 recommended closures (not accepted until decided) | Deploy approval per release |
| G4 Stabilization | A2-ST | OD-27, OD-29, OD-32, OD-35 | A0 assigned OD-32 and OD-35 to no phase; Stage 4 puts them here |
| G5 Part B | the v03.5.1 Part B release inside A1 | OD-08, OD-09, OD-11, OD-32 + PostgreSQL test evidence | Doc 19 OD-10 rationale |
| G6 Research engine | A3 | OD-20 (**decided 2026-11-30**: Docker-first, no permanent Windows VM), OD-09, OD-22; OD-21 superseded | Capacity for research containers confirmed before volume runs. OD-20 grants no implementation approval |
| G7 Methodology | A5, B3, B4 | OD-16, OD-17, OD-18, OD-19, OD-09 (A5); OD-15, OD-34 (B3) | No new campaign before LL-3 (OD-19 recommendation) |
| G8 PAPER policy | A7 | OD-06, OD-07, OD-12, OD-23, OD-24 | No live PAPER change without pre-declared criteria |
| G9 Control Center | A8 | OD-26 (**approved 2026-11-30** for offline UI-1 development and release preparation; **extended 2026-12-01 to UI-4, the integrated Research Dashboard**, development only) | Deployment of the UI-1 image needs G0 and a separate written deployment approval for the exact digest; no NPM or OD-02 dependency |
| G10 Campaign | each B4 campaign | Campaign approval + AI budget approval; hold-out approval (once) | Doc 16 B4 |
| G11 DEMO execution | B5 | B2 PASS, A4, OD-22, **explicit written operator approval** | B5 is BLOCKED; autonomous DEMO is locked |
| G12 Final | A9 close | Operator acceptance | |

## 6. Practical execution sequence

Each step ends at a **STOP** point where the operator reviews before the next step starts. No step changes the trading locks:
- `BROKER_WRITES_LOCKED=True`;
- MANUAL and AUTO DEMO writes False;
- REAL locked.

| Step | Entry gate | Work | In parallel | STOP after |
|---|---|---|---|---|
| 0 | — | Finish A2a.1 Stage 4 (these documents). Operator records the A0 waiver decision and the G1 decisions | Operator 1-hour items: W8 artefacts (OD-15), R5-SB statement, OD-28 statement | Decisions recorded |
| 1 | G0, G1 | **A2-P0** remaining items: host remote access, remote management + credentials, agent host privileges (M-04..M-06), off-VM backup (restore drill not planned, OD-02), hold-out boundary + custody, GitHub access hygiene | **B1** (G2); **A8 UI-1** (G9); ADR sync drafting (T8) | none (restore test not planned, OD-02) |
| 2 | A2-P0 done, G3 | **A1**: gateway release with D3 (+ D2, LiveUpdate restart) **first**, then Part A, then the rollback baseline and runbooks, then the ADR sync and, once OD-30 is decided, the closure records | **B2** on the laptop once B1 passes QA; **A6** tools; **A7** epoch freeze + counterfactual (G8) | Each deploy + 24 h watch. **D3 live before 2027-03-14** |
| 3 | G4 | **A2-ST**: CI billing, PostgreSQL CI job, role split rehearsal + rollout, DB timeouts, healthcheck + alerts, retention, egress, base-image bump | **A6** operator export on the laptop, after B2 | Role split and monitoring live |
| 4 | G6 | **A3**: research-engine image, job queue, ea-build, manual Windows package (IRE-1..IRE-7) | A1 **Part B** if G5 is met; A8 UI-2/UI-3 | IRE report |
| 5 | A3 + A2-ST | **A4**: importer, W8 import, DEMO ledger, Live PAPER evidence | A7 shadow A/B (deploy approval) | First import |
| 6 | G7 | **A5** (LL-0..LL-7) together with **B3** (R6.5 build + July regression) | A8 UI-3; A7 continues | LL-3 report; R6.5 package QA |
| 7 | G10 | **B4**: S01/S02 on 2018–2021, then Campaign 6 | A8 UI-4 (after A4) | Before H (hold-out) |
| 8 | G11 (only if granted) | **B5** (W15), then **B6** | — | After the campaign |
| 9 | all of the above that were approved | **A9** end-to-end acceptance + independent QA | — | Operator acceptance |

B5 and B6 are optional. A9 can close without them. A0 lists A9 as depending on A1..A8 and B1..B3 only (doc 17).

## 7. Differences from A0 recorded here

1. **Status wording.** `roadmap.json` gives A0 the status `AWAITING_APPROVAL`. Doc 21 and the Stage 4 baseline state A0 = COMPLETE with CONDITIONAL PASS. This file uses the latter.
2. **A2a/A2b vs A2.** The split is kept as two workstreams of A2, not as new phase ids (§1).
3. **The A0 critical path is a sequence, not a strict dependency chain** (§2: A1 vs A2-ST, and B3 does not depend on A5).
4. **Eight decisions had no blocked phase** in doc 17: OD-08, OD-11, OD-15, OD-30, OD-32, OD-33, OD-34, OD-35. Stage 4 assigns them as follows:
   - OD-08, OD-11 → A1 Part B (and A5);
   - OD-15 → B3;
   - OD-30 → A1;
   - OD-32, OD-35 → A2-ST;
   - OD-33 → A6;
   - OD-34 → A6, B3.

   Two further decisions extend A0's phase lists: OD-14 → B2 (OD-14 covers W9–W13), and OD-20 → B6 (from `EA-PROD`).
5. **D3 target date.** Doc 02 says "fix before 2027-02-28". M-23 and OD-25 give the hard deadline 2027-03-14. Both are kept: 02-28 is the target, 03-14 the deadline.
