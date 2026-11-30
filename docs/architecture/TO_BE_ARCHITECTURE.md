# TO-BE architecture: Agent Quant as the central control plane

- **Status:** target design, **not approved**. Every operator decision cited here (OD-xx) is **OPEN**
  (`work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md`; no written approval exists). Nothing in this document
  authorizes code, deployment, a lock change, DEMO execution or REAL trading.
- **Basis:** `work/a0-full-system-audit/12_TO_BE_ARCHITECTURE.md`, docs 05, 06, 08 §6, 13, 14, 15 and `findings.json`.
- **Companions:** [AS_IS_ARCHITECTURE.md](AS_IS_ARCHITECTURE.md), [INTEGRATION_MAP.md](INTEGRATION_MAP.md),
  [INTEGRATED_RESEARCH_ENGINE.md](INTEGRATED_RESEARCH_ENGINE.md) (WINDOWS_RESEARCH_LAB.md is superseded history). Sequencing: [../roadmap/README.md](../roadmap/README.md),
  [../roadmap/CRITICAL_PATH.md](../roadmap/CRITICAL_PATH.md). Decisions: [../phase-3/DECISIONS.md](../phase-3/DECISIONS.md).

## 1. Design rules

1. Reuse and extend before rewriting (A0 12 header).
2. Locks stay: `BROKER_WRITES_LOCKED=True`, MANUAL/AUTO DEMO writes False, REAL out of scope, autonomous DEMO locked.
3. Every new path is read-only towards brokers. No new route reaches a broker (A0 08 §5 rule 3).
4. Least privilege for agents and workers; research workers hold no production or DEMO secrets.
5. Evidence is signed, content-addressed and append-only; nothing recorded is rewritten (A0 15 P7).
6. Agent Quant is the single place where jobs are authorised, evidence is verified, and state is displayed.

**Marks:** **[E]** existing, reused as is · **[M]** existing, modified · **[N]** new.

## 2. Target topology

```mermaid
flowchart TB
  OPD["Operator device: browser / PWA, TOTP, offline signing key [N]"]
  subgraph PROD["Production VM - control plane"]
    EDGE["Edge [E] (no worker listener after OD-20)"]
    API["Core API [M]"]
    UI["Control Center dashboard [M] UI-1..UI-4"]
    AI["AI multi-agent engine [E] + epochs, shadow A/B [N]"]
    PAP["PAPER trading [E] + 0.25 % rule Part A [M]"]
    SF["Strategy Factory [E] + Campaign Manager [M]"]
    ORCH["Research orchestration: job queue, package builder [N]"]
    IMP["Evidence importer -> research_* [N]"]
    EAL["EA lifecycle on existing bridge [M]"]
    PROMO["Promotion, v03.5.1 Part B [M]"]
    HOE["Isolated hold-out evaluator, one-shot, no network [N]"]
    OBS["Healthcheck + alert outbox [N]"]
    PG["PostgreSQL [M]: owner and least-privilege app role split"]
    GW["MT5 gateway [E], D3 fix [M]"]
    BK["Backup [M] -> off-VM copy + restore drill"]
  end
  subgraph LRV["Research engine containers [N], Docker; placement OD-09"]
    ENG["AQ engine + validator, independent reproduction"]
    LL["Learning Loop v2: lessons, diagnosis, QA agents"]
  end
  subgraph WRW["Operator Windows bench [E], manual only"]
    WK["Manual native tests from AQ-built packages; evidence imported (no worker, no VM)"]
  end
  subgraph DEX["Windows DEMO execution host [M]"]
    DEA["R6.4.1 EA on a separate DEMO account"]
  end
  MAC["Mac [M]: development only, no hold-out files, no production secrets"]
  OPD --> EDGE --> API
  API --- UI
  API --> PG
  API --> GW
  ENG -->|"pull jobs, push signed results"| EDGE
  WK -->|"pull jobs, push signed bundles"| EDGE
  DEA -->|"ledger export, never a trial"| IMP
  MAC -->|"reviewed releases"| PROD
```

## 3. Component register

| Component | Mark | Target change | Key decision | Evidence |
|---|---|---|---|---|
| Edge | E | Unchanged. The worker listener with a research CA is superseded by OD-20 (no worker; manual bundles via dashboard reauth + nonce) | — | OD-20 decision 2026-11-30 |
| Core API | M | Read-only `/control-state`, worker, job and run routes; importer; no broker path | deploy approval | A0 12 §2 |
| Control Center dashboard | M | Increments UI-1..UI-4 inside the existing app; routes kept as redirects | OD-26 | A0 08 §5, §6.5 |
| AI multi-agent engine | E/M | Frozen evaluation epoch, read-only counterfactual, shadow A/B; representative rule; risk kernel on the PAPER path; news input | OD-23 | A0 04 §9; M-15 |
| PAPER trading | E/M | Part A 0.25 % EA experimental PAPER rule (274f05c); scope for AI PAPER is a decision | OD-10, OD-12 | A0 10 §3.1 |
| Strategy Factory | E | Registry, trials, generator and firewall kept | — | A0 05 §3 |
| Campaign Manager | M | Hypothesis registry, budget, pre-registration v2 with power table | OD-16, OD-17, OD-19 | A0 15 §7–8 |
| Trial ledger v2 | M | One ledger for factory, MT5 and hold-out trials; N_raw binding, N_config / N_eff reported | OD-17 | A0 15 §6 |
| Dataset / span registry | N | `techi-span/1` classes D/V/C/H/F, provenance, timezone verdict per year | OD-18, OD-06 | A0 15 §4 |
| Learning Loop v2 | N | LL-0..LL-7; lessons, hypotheses, diagnosis and QA agents | OD-19, D-A4-09 | A0 15 §14 |
| Strategy promotion | M | v03.5.1 Part B after decisions; self-approval friction | OD-10, OD-11, OD-08 | A0 10 §5; M-11 |
| Isolated hold-out evaluator | N | One-shot container, no network, sealed read-only file, operator-signed one-time token, every look counted in N | OD-06, OD-07, OD-08, OD-09 | A0 12 §2; M-10 |
| Research orchestration | N | Job queue, closed job types, internal research-engine container, manual Windows package builder; no worker registry or worker keys (OD-20) | OD-20, OD-09 | INTEGRATED_RESEARCH_ENGINE.md §2, §5 |
| Research engine containers (placement OD-09: production host or a Linux host; Docker either way) | N | Engine, validator, second runner, lesson builder | OD-09 | A0 12 §2; A4-F12; OD-20 decision 2026-11-30 |
| Integrated research engine | N | Docker-first research engine, ea-build, manual Windows package; see [INTEGRATED_RESEARCH_ENGINE.md](INTEGRATED_RESEARCH_ENGINE.md). No Windows VM (OD-20 decided 2026-11-30; OD-21 superseded) | OD-20, OD-09 | Operator decision 2026-11-30 |
| Evidence importer + `research_*` | N | Signed bundles, append-only metadata, content-addressed blobs | D-A5-07 | A0 14 §6 |
| EA lifecycle management | M | Existing bridge + heartbeat, package registry, assignments | EA key decision | A0 12 §2 |
| Controlled DEMO execution | M | R6.4.1 on a separate DEMO account; at most 3-trade supervised campaigns | OD-14, OD-22 + explicit approval | A0 12 §2; M-16 |
| MT5 gateway | E/M | Read-only; D3 server-time offset fix before 2027-03-14 | OD-25 | M-23 |
| PostgreSQL | M | Owner/app role split, migration-free grants | OD-32 | M-07 |
| Observability | N | Healthcheck, alert outbox, broadened status model | OD-27 | M-20 |
| Backup and recovery | M | Off-VM copy, prune, quarterly restore drill, off-host audit anchor | OD-02 | M-02, M-03 |
| Host security | M | Host remote access and remote management removed or reduced; agent account with a read-only privilege allowlist; deploys via an operator-held path (owner: operator) | OD-03, OD-04, OD-05 | M-04..M-06 |
| Mac | M | Development only; hold-out files removed with recorded hashes | OD-07 | M-10 |

**Genuinely new** (the worker registry and Windows worker agent are superseded by OD-20, 2026-11-30): research orchestration, the manual Windows package, evidence importer and
`research_*` tables, span and lesson records, hold-out evaluator image, `/control-state`, monitoring (A0 12 §4).
Everything else is reused or modified.

## 4. Trust boundaries in the target

```mermaid
flowchart LR
  subgraph T1["Operator device"]
    K1["TOTP + DEMO-authorisation signing key"]
  end
  subgraph T2["Production VM"]
    K2["Only holder of production secrets, job-authority key"]
  end
  subgraph T3["Research engine containers and manual Windows packages"]
    K3["No production or DEMO secrets; packages carry no keys"]
  end
  subgraph T4["Hold-out evaluator"]
    K4["Sealed data, no network, one look per token"]
  end
  subgraph T5["DEMO execution host"]
    K5["Separate DEMO account, EA holds public key only"]
  end
  T1 -->|"approvals, tokens"| T2
  T2 -->|"signed jobs"| T3
  T3 -->|"signed evidence"| T2
  T2 -->|"one-time token"| T4
  T5 -->|"DEMO evidence, never a trial"| T2
```

Sources: A0 12 §3; OD-A6-11 (sign DEMO authorisations on an operator device with an asymmetric key; OPEN).

## 5. Major decisions: alternatives and trade-offs

All decisions below are **OPEN** except row 7 (decided 2026-11-30) and row 8 (superseded). "Recommended" is the A0 recommendation, not an approval.

| # | Decision | Alternatives | Trade-offs | A0 recommended | OD |
|---|---|---|---|---|---|
| 1 | Where the research engine and hold-out evaluator run | A Mac (today) · B ephemeral evaluator image on production, no network · C Linux research VM + independent reproduction · D inside the api image | A is a single point of loss with weak custody; D mixes research with production; C needs a VM; B adds an image | C for research, B for the one-shot evaluation | OD-09 |
| 2 | Canonical hold-out boundary | A 2026-08-10T00:00Z · B 2026-08-11T01:30Z (AQ) · C 2026-08-11T00:00Z (EA) | A is the most conservative single constant but needs AQ and EA code changes | A, keep 01:30Z as seal metadata | OD-06 |
| 3 | Hold-out custody and budget | A sealed on-host storage, Mac copies deleted, one look per span counted · B files on the Mac, code guards | A removes custody risk but needs a signed token per look | A | OD-07 |
| 4 | Role of the hold-out | A full re-qualification G1–G5 · B pre-registered sanity check + forward PAPER · C abolish | A is structurally unreachable at program N (M-11) | B | OD-08 |
| 5 | How v03.5.1 ships | A whole RC · B Part A now, Part B later · C fold into v03.5.2 | Part B cannot advance anything without engine and PASS candidates | B | OD-10 |
| 6 | Single-operator approvals | A self-approval as is · B self-approval + cool-down + badge + off-host anchor · C forbidden | C blocks all promotion; A has no friction | B | OD-11 |
| 7 | Automated MT5 research host | A laptop + ZIP · B Wine tester on Linux · C hybrid: Linux control plane + Windows research VM · **D (labelled by this plan; operator decision 2026-11-30): Docker-first integrated engine + manual native Windows tests** | B is unproven (tester never ran under Wine); A cannot scale and shares DEMO keys | **DECIDED** by the operator 2026-11-30 (Docker-first; labelled "D" by this plan; A0 had recommended C) | OD-20 |
| 8 | Windows VM placement and edition | — | — | **SUPERSEDED** by decision 7 (no VM) | OD-21 |
| 9 | DEMO account for Windows EA tests | A separate account · B keep shared `*****361` | B leaks EA orders into production broker views and AI prompts | A | OD-22 |
| 10 | PostgreSQL roles | A owner / least-privilege app role split · B keep the current role | A makes the append-only guarantees binding; needs a rehearsal | A | OD-32 |
| 11 | Research evidence storage | `research_*` tables · `ea_*` tables · `factory_trials.kind` rows | `ea_*` semantics are EA PAPER, never a trial (C-13); `kind` rows avoid a migration but mix kinds | `research_*` for worker evidence; A0 15 suggests `kind` rows first for lessons and spans | D-A5-07, D-A4-09 |
| 12 | Evidence transport | host CLI import of signed ZIPs now · worker pull API with heartbeat | CLI import is quick and manual; the API needs the edge change | CLI now, API with the worker | D7-04 |
| 13 | Control Center delivery | A increments UI-1..UI-4 · B one redesign release | B is high risk | A + engage-only kill switch + viewer role | OD-26 |
| 14 | Alert channel | A email · B webhook · C both | Needs a provider account | operator choice; outbox now | OD-27 |
| 15 | Off-VM backups | A NAS / second machine · B encrypted cloud · C rotated removable disk | A is fast to restore; B adds disaster coverage | A now, B later | OD-02 |
| 16 | Host access | remove or reduce host remote access and remote management; agent read-only privilege allowlist | Closes M-04..M-06; changes operator workflows | remove / reduce | OD-03, OD-04, OD-05 |
| 17 | AI PAPER evaluation | A frozen epoch + counterfactual + shadow A/B · B change policy now · C leave | B acts on 30 trades from 38 commits | A | OD-23 |
| 18 | Cost basis of the gates | A IC Standard · B Raw / LIVE_PARITY · C both via a cost register | Factory and R6 disagree today (M-27) | C | OD-33 |
| 19 | Rollback baseline | A previous release image, forward-only schema · B keep F17 | B drops 0007–0017 data (M-22) | A | OD-13 |

Also OPEN and architecture-relevant: OD-18 (reclassify factory OOS as seen data), OD-25 (D3 fix), OD-31 (ADR sync),
OD-34 (2018–2023 data export on Windows), OD-35 (dashboard access path).

## 6. What the target does not change

- No REAL trading, no autonomous DEMO, no change of a lock constant (brief §2).
- PAPER behaviour stays unchanged until OD-12 and OD-23 are decided.
- Gates G1–G5, thresholds and cost scenarios stay as built; Learning Loop v2 changes none of them (A0 15 header).
- ADR statuses are not changed by this document. ADR-0016/0017 Rev. 2 remain Proposed; their text is preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed), with the container confinement and V0–V14 validation plan in ADR-0016 Rev. 2.
