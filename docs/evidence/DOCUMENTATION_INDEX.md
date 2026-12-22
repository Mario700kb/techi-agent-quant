# TECHI Agent Quant: Documentation Index

- **Phase:** A2a.1 Stage 4 (documentation recovery); finalized in A2a.1 Stage 5.
- **Date:** 2026-11-28.
- **Author:** Agent 6 (Stage 4); Stage 5 documentation finalization.
- **Location:** `docs/evidence/DOCUMENTATION_INDEX.md`, linked from the root [README.md](../../README.md) (current-state
  pointer). It is not promoted to `docs/README.md`.

**Purpose:**
- This page names **one authoritative document per topic**. When documents disagree, the authoritative one wins.
- The documents it replaces are listed in [DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md).

**Evidence paths:**
- "Original evidence" paths are local, plain-text paths on the operator's Mac (`work/…` is under the project folder). They are **not in Git** and some are restricted.
- [EVIDENCE_REGISTER.md](EVIDENCE_REGISTER.md) says what each one proves.

**Ground rules of 2026-11-28 (history; Stage 4 brief §1–§2).** The A0 and decision lines below are a snapshot of that
day and are superseded: A0 is a PASS with the waivers of I-01, I-03 and I-04 granted on 2026-11-30 ([DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11)), and
the current decision status (OD-01 … OD-48) is the summary table of [DECISIONS](../phase-3/DECISIONS.md). The lock, hold-out
and infrastructure-detail rules still apply ([GOVERNANCE](../GOVERNANCE.md)).
- **A0 Full System Audit (2026-11-28):** CONDITIONAL PASS. The waiver of incidents I-01, I-03 and I-04 had **not** been granted then.
- **Decisions (2026-11-28):** all 35 A0 operator decisions (OD-01..OD-35) were OPEN.
- **Locks:**
  - broker writes are locked;
  - MANUAL and AUTO DEMO writes are off;
  - REAL trading and autonomous DEMO are locked;
  - PAPER behaviour is unchanged.
- **Hold-out:** never evaluated and never used for selection or tuning, **but not untouched**.
- **Infrastructure detail:** written only at a safe level ("production VM", "on-prem host"). Security findings carry only id, severity, status, owner and a local evidence reference (operator decision S4-D2, approved 2026-11-28). Details stay in restricted local evidence.
- **Superseded phases:** the 17 historical phases marked *close as superseded* are **recommended** closures pending OD-30, not accepted closures.

## Agent Quant

| Topic | Authoritative document | Owner | Also relevant (in Git) | Original evidence (local, not in Git) |
|---|---|---|---|---|
| **Overview** | [README.md](../../README.md), plus this index | Lead | [docs/architecture/AS_IS_ARCHITECTURE.md](../architecture/AS_IS_ARCHITECTURE.md) | `work/a0-full-system-audit/00_A0_EXECUTIVE_SUMMARY.md`; `work/a0-full-system-audit/11_AS_IS_ARCHITECTURE.md` |
| **Current state** | [docs/PROJECT_STATE.md](../PROJECT_STATE.md) | Agent 1 | [docs/RELEASE_STATUS.md](../RELEASE_STATUS.md) | `work/a0-full-system-audit/01_VERIFIED_SYSTEM_INVENTORY.md`, `10_V0350_V0351_RELEASE_COMPARISON.md`, `21_A0_FINAL_ACCEPTANCE_REPORT.md`; `work/a0-full-system-audit/system_inventory.json`; `work/reports/V0350_GATEWAY_AND_EA_ACCEPTANCE_REPORT.md` (restricted) |
| **Roadmap** | [docs/roadmap/README.md](../roadmap/README.md) | Agent 2 | [docs/roadmap/CRITICAL_PATH.md](../roadmap/CRITICAL_PATH.md) | `work/a0-full-system-audit/16_MASTER_DEVELOPMENT_ROADMAP.md`, `17_DEPENDENCY_AND_CRITICAL_PATH_MATRIX.md`, `roadmap.json`, `dependencies.json` |
| **Pending work** | [docs/PENDING.md](../PENDING.md) | Agent 2 | [docs/roadmap/PHASE_REGISTRY.json](../roadmap/PHASE_REGISTRY.json) | `work/a0-full-system-audit/02_HISTORICAL_PHASE_RECOVERY_MATRIX.md`, `pending_phases.json` (69 phases) |
| **Decisions** | [docs/phase-3/DECISIONS.md](../phase-3/DECISIONS.md) (D-01..D-60, then appended) | Agent 4 | [docs/adr/README.md](../adr/README.md) (ADR-0001..0021; 0016, 0017 and 0021 Proposed) | `work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` |
| **Architecture** | [docs/architecture/AS_IS_ARCHITECTURE.md](../architecture/AS_IS_ARCHITECTURE.md) and [TO_BE_ARCHITECTURE.md](../architecture/TO_BE_ARCHITECTURE.md) | Agent 3 | [INTEGRATION_MAP.md](../architecture/INTEGRATION_MAP.md), [INTEGRATED_RESEARCH_ENGINE.md](../architecture/INTEGRATED_RESEARCH_ENGINE.md), [WINDOWS_RESEARCH_LAB.md](../architecture/WINDOWS_RESEARCH_LAB.md) (superseded) | `work/a0-full-system-audit/11_AS_IS_ARCHITECTURE.md`, `12_TO_BE_ARCHITECTURE.md`, `13_WINDOWS_RESEARCH_VM_SETUP_PLAN.md` (plan only), `14_WINDOWS_WORKER_POC_DESIGN.md` (design only), `06_WINDOWS_MT5_INTEGRATION_AUDIT.md`; `work/specs/TECHI_EA_PROTOCOL_V1.md` |
| **Releases** | [docs/RELEASE_STATUS.md](../RELEASE_STATUS.md) | Agent 1 | [CHANGELOG.md](../../CHANGELOG.md), [docs/phase-3/RELEASE_NOTES_v0351.md](../phase-3/RELEASE_NOTES_v0351.md), archived upstream plan [docs/roadmap/archive/README-upstream-plan-2026-11-03.md](../roadmap/archive/README-upstream-plan-2026-11-03.md) | `work/a0-full-system-audit/10_V0350_V0351_RELEASE_COMPARISON.md`; `work/reports/V03*_PRODUCTION_DEPLOYMENT_REPORT.md`; `work/v0350rc1-final/DEPLOY_v0350rc1-final.md` (restricted); `work/bundle-tools/` (restricted) |
| **Security and risk** | [docs/SECURITY_AND_RISK.md](../SECURITY_AND_RISK.md) | Agent 4 | [docs/phase-3/SECURITY_AND_RISK.md](../phase-3/SECURITY_AND_RISK.md) (security **design** document; kept and referenced, not replaced) | `work/a0-full-system-audit/07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md` (**restricted**), `18_RISK_AND_TECHNICAL_DEBT_REGISTER.md`, `findings.json` (M-01..M-32) |
| **Governance** | [docs/GOVERNANCE.md](../GOVERNANCE.md) | Agent 4 | [docs/evidence/GIT_PUBLICATION_ALLOWLIST.md](GIT_PUBLICATION_ALLOWLIST.md) | `work/a0-full-system-audit/21_A0_FINAL_ACCEPTANCE_REPORT.md`, `20_INDEPENDENT_QA_REPORT.md`, `findings.json` → `process_incidents` (I-01..I-09), `A0_AGENT_BRIEF.md` |
| **Operations** | **GAP: no current on-prem operations runbook is in Git.** Interim: [deploy/runbooks/](../../deploy/runbooks/) (rollback, disaster recovery, TOTP enrolment, dry run) and [docs/operations/](../operations/) (feature runbooks). Their currency for the on-prem VM is NOT VERIFIED | Lead (proposed follow-up) | [OPERATIONS.md](../../OPERATIONS.md) and [deploy/README.md](../../deploy/README.md) (both superseded) | `work/a0-full-system-audit/09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md` (**restricted**); `work/v0350rc1-final/` and the release folders' update/rollback scripts (restricted); `work/bundle-tools/` |
| **Research methodology** | [docs/phase-3/SF_PROTECTED_HOLDOUT_PROCEDURE.md](../phase-3/SF_PROTECTED_HOLDOUT_PROCEDURE.md) (hold-out) and [docs/phase-3/SF_2_BACKTEST_LAB.md](../phase-3/SF_2_BACKTEST_LAB.md) (gates). EA side: Gold Bot `docs/research/RESEARCH_PROTOCOL.md` and `TESTING_PROTOCOL.md` | Lead / Agent 5 | [SF_PROMOTION_PIPELINE.md](../phase-3/SF_PROMOTION_PIPELINE.md) and the procedure doc exist only on the v03.5.1 RC line (**not built, not deployed**). The procedure was validated with a synthetic fixture only. The hold-out boundary itself is unresolved: the procedure says 2026-08-11T01:30Z, the Stage 4 brief protects data from 2026-08-10, and A0 C-02 / M-10 records three boundaries, so the decision is OD-06, OPEN. [SF_R_MARKET_RESEARCH.md](../phase-3/SF_R_MARKET_RESEARCH.md) | `work/a0-full-system-audit/05_STRATEGY_FACTORY_AND_LEARNING_AUDIT.md`, `15_STRATEGY_LEARNING_LOOP_V2_DESIGN.md` (design only); `work/v0350-ea-accept/r63/w8/R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` |
| **Audit reports** | [docs/evidence/EVIDENCE_REGISTER.md](EVIDENCE_REGISTER.md) | Agent 6 | [DOCUMENT_CLASSIFICATION.tsv](DOCUMENT_CLASSIFICATION.tsv) | `work/a0-full-system-audit/` (A0, 22 docs plus JSON); `work/v0350-ea-accept/` (R5, R6, R6.3, R6.4, W8); `work/reports/`; `work/audits/` (restricted) |
| **Agent instructions** | [AGENTS.md](../../AGENTS.md) (rules for all agents) and [CLAUDE.md](../../CLAUDE.md) (technical guide) | Agent 4 | [agents/prompts/system_prompt.md](../../agents/prompts/system_prompt.md) (runtime trading-agent prompt, not a coding-agent rule) | `work/a0-full-system-audit/A0_AGENT_BRIEF.md`; `work/a2a1-stage4/STAGE4_BRIEF.md` |
| **Uncommitted and out-of-Git work** | [docs/evidence/UNCOMMITTED_WORK_REGISTER.md](UNCOMMITTED_WORK_REGISTER.md) | Agent 6 | [docs/evidence/GIT_PUBLICATION_ALLOWLIST.md](GIT_PUBLICATION_ALLOWLIST.md) | the AQ main checkout (`techi/binance-3-4`); `work/ic2b-compat-wt`; `work/bundle-tools/` |
| **Document migration** | [docs/evidence/DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md) | Agent 6 | — | — |
| **Deployment records** (added 2026-12-22) | [docs/evidence/deploy/](deploy/) (one JSON record per production deployment or operation; the latest `V*_DEPLOYMENT.json` generates the current-state block of PROJECT_STATE) | Lead | [CHANGELOG.md](../../CHANGELOG.md) (one entry per deployment record), [docs/RELEASE_STATUS.md](../RELEASE_STATUS.md) | — |
| **Current development wave** (added 2026-12-22) | [docs/roadmap/NEXT_ROADMAP_2026-12.md](../roadmap/NEXT_ROADMAP_2026-12.md) (steps 1 to 5 approved for development, OD-46) | Lead | [docs/roadmap/README.md](../roadmap/README.md) | — |
| **Two terminals, two engines** (added 2026-12-22) | [docs/adr/0023-two-terminals-two-engines.md](../adr/0023-two-terminals-two-engines.md) (ADR-0023, OD-47) | Lead | [MULTI_TERMINAL_ATTRIBUTION.md](../architecture/MULTI_TERMINAL_ATTRIBUTION.md) | — |
| **Scalping Experimental PAPER** (added 2026-12-22) | [docs/phase-3/SCALPING_EXPERIMENTAL_PAPER.md](../phase-3/SCALPING_EXPERIMENTAL_PAPER.md) (protocols, limits, status per protocol) | Lead | [LIVE_TICKS.md](../architecture/LIVE_TICKS.md); deployment and activation records in [deploy/](deploy/) | — |
| **Dashboard V3.1** (added 2026-12-22) | [CLAUDE.md](../../CLAUDE.md) section "Dashboard V3.1" (permanent design baseline) | Lead | [DASHBOARD_V31_BACKEND_REQUIREMENTS.md](../architecture/DASHBOARD_V31_BACKEND_REQUIREMENTS.md) | design source: the project's Figma file (key kept outside Git, restricted local record) |

## Gold Bot (repository `techi-gold-bot`)

**How Agent Quant links to these:**
- They are written by Agent 5 into the Gold Bot repo's `docs/`.
- Agent Quant links to them by repository and path (plain text). Relative links do not cross repositories.

| Topic | Authoritative document (Gold Bot repo) | Original evidence (local) |
|---|---|---|
| Gold Bot state | `docs/GOLD_BOT_PROJECT_STATE.md` (supersedes `docs/PHASE_STATUS.md` for current state; that file now carries a pointer banner, and the Gold Bot `README.md` has a "Current documentation" section) | `work/v0350-ea-accept/r5/R5_FINAL_ACCEPTANCE_REVIEW.md`; `work/v0350-ea-accept/r63/R6_FINAL_ACCEPTANCE_REVIEW.md`; `work/v0350-ea-accept/r63/w8/R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` |
| Gold Bot roadmap | `docs/GOLD_BOT_ROADMAP.md` (supersedes `docs/ROADMAP.md` for current state; pointer banner added, history kept) | `work/v0350-ea-accept/r63/w8/R6_5_STRATEGY_IMPROVEMENT_PROPOSAL.md` (proposal) |
| Gold Bot pending work | `docs/GOLD_BOT_PENDING.md` | `work/a0-full-system-audit/pending_phases.json` (EA phases) |
| AQ ↔ Gold Bot integration | `docs/GOLD_BOT_INTEGRATION.md` (AQ side: [INTEGRATION_MAP.md](../architecture/INTEGRATION_MAP.md)) | `work/specs/TECHI_EA_PROTOCOL_V1.md`; `work/v0350-ea-accept/r5/AGENT_QUANT_INTEGRATION_CONTRACT.md` (document only) |
| EA research method | `docs/research/RESEARCH_PROTOCOL.md`, `TESTING_PROTOCOL.md`, `VALIDATION_REPRODUCIBILITY.md`, `STRATEGY_EA_ACCEPTANCE.md` | `work/v0350-ea-accept/r63/w8/` |
| EA decisions | `docs/DECISION_LOG.md`, `docs/decisions/0001`–`0013` | — |
| Windows operator packages | `tools/scalp/research_windows/README_RESEARCH.md` (R6.3), `tools/scalp/windows_r64/README_R64.md` (R6.4) | packages `4a864467…` (R6.3) and `2e2bddbf…` (R6.4) in `work/v0350-ea-accept/r63/final/` |

## Known gaps (as of 2026-11-28)

1. No current on-prem operations or runbook document in Git (see the Operations row).
2. The binding EA protocol spec is outside Git, at `work/specs/TECHI_EA_PROTOCOL_V1.md`. Committing it is proposed ([DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md) §3).
3. The 16 previously uncommitted documents (including the Hyper-V Revision 2 ADR edits) are preserved on branch `techi/docs-recovery` (base 1a21bd9; ADRs still Proposed; the two Ubuntu Phase A / B1 reports are redacted copies, originals local only). See `docs/phase-3/HISTORICAL_RECOVERY_NOTE.md` on that branch and [UNCOMMITTED_WORK_REGISTER.md](UNCOMMITTED_WORK_REGISTER.md). Draft decisions D-56..D-58 Rev. 2 are in `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` §8 there (drafts, not accepted).
4. There is no deployment report for v03.4.9, v03.4.10 or v03.4.11. Their deployment is evidenced only in other reports ([EVIDENCE_REGISTER.md](EVIDENCE_REGISTER.md) §6).
