# Documentation Migration Map

- **Phase:** A2a.1 Stage 4 (documentation recovery), Agent 6.
- **Date:** 2026-11-28.
- **Target path:** `docs/evidence/DOCUMENTATION_MIGRATION_MAP.md`.
- **Status:** proposal. No document was moved, edited or deleted. Each action is applied by the Lead at integration, after operator approval.
- **Baselines:**
  - Agent Quant (AQ) repo docs are read from `techi/v0351-release` @ `1a21bd9` (worktree `work/v0351-rel`).
  - Gold Bot docs are read from `techi/ea-proscalp-r6.4` @ `dc32283` (worktree `~/Gold-Bot-ea-wt/r64`).
  - The date shown for each doc is its last commit date (`git log -1`).

## 1. Classification method (for the work/ documents)

**Inventory:**
- Every `.md`, `.html` and `.pdf` under `work/` outside every git worktree or clone: **324 documents**.
  - reports 142, audits 81, v0350-ea-accept 61, A0 26, others 14.
  - Excluded: `node_modules`, `work/ic-evidence/` (not opened) and `work/a2a1-stage4/`.

**Scan** (counts only, values never printed):
- the P-* patterns ([GIT_PUBLICATION_ALLOWLIST.md](GIT_PUBLICATION_ALLOWLIST.md) §4);
- `gitleaks dir <file> --redact=100`, which gave **0 findings on all 287 scanned documents**.
- Not scanned: the 36 `gpt_review_package*` documents (classified by name only, as instructed) and 1 PDF (covered by a directory-level gitleaks run: 0).
- Gitleaks was confirmed to detect a synthetic token before use.

**Duplicates:**
- SHA-256 identity between local files.
- Git blob identity (blob SHA-1 computed locally) against `git ls-tree -r` of every local branch tip in both repos.

**Rules, in order:**
1. **RESTRICTED_LOCAL:**
   - A0 docs 07 and 09;
   - the A0 HTML and PDF;
   - audit material derived from the production dumps;
   - review packages;
   - any raw report with an on-prem address, a remote-access tool, an RMM service, or a user@host;
   - the deploy procedures.
2. **DUPLICATE_REFERENCE:** a byte-identical copy, or a copy with only an added source header, of a Git blob or of another local file.
3. **REQUIRES_REDACTION:** content worth keeping that has P-* hits (A0 docs; EA evidence with one LAN address; reports with non-production IPv4).
4. **REQUIRES_OPERATOR_DECISION:** 0 hits, but a raw audit or current acceptance evidence. Raw audit reports are not published by default.
5. **SAFE_FOR_PRIVATE_GIT:** 0 hits, lasting value, not in Git (specs, research notes, glossary).
6. **HISTORICAL_ARCHIVE:** everything else. These are phase and release reports superseded by the Stage 4 consolidated docs. They stay local and are already on the HDD backup.

**Per-file result:** `DOCUMENT_CLASSIFICATION.tsv` (target `docs/evidence/DOCUMENT_CLASSIFICATION.tsv`). It lists path, class, reason, pattern counts, gitleaks count and a 16-digit SHA-256 prefix.

| work/ group | Docs | SAFE | REDACT | RESTRICTED | HISTORICAL | DUPLICATE | OPERATOR | Action |
|---|---|---|---|---|---|---|---|---|
| `reports/` | 142 | 1 | 3 | 11 | 126 | 1 | 0 | keep local (archive) |
| `audits/` | 81 | 0 | 0 | 57 (incl. 36 review-package docs) | 16 | 8 | 0 | keep local |
| `v0350-ea-accept/` | 61 | 0 | 3 | 0 | 29 | 14 | 15 | keep local; 15 + 3 are candidates for Gold Bot `docs/evidence/` (operator) |
| `a0-full-system-audit/` | 26 | 0 | 15 | 4 | 0 | 1 | 6 | keep local; consolidated through the Stage 4 docs |
| others (`specs/` 2, `research/` 6, `ui-mockup/` 3, `v0350rc1*/` 3) | 14 | 8 | 0 | 2 | 4 | 0 | 0 | specs and research: commit later; rest local |
| **Total** | **324** | **9** | **21** | **74** | **175** | **24** | **21** | |

## 2. Agent Quant repository documents

**Actions:**
- **keep:** no change.
- **update:** the content changes at the same path.
- **supersede-mark:** add a top banner "Superseded by <target> (A2a.1 Stage 4, 2026-11-28)" and keep the file.
- **archive:** `git mv` into an `archive/` folder with the same banner.
- **keep local:** not in Git.

### 2.1 Entry points and state

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `README.md` (2026-11-14) | update | add a pointer to `docs/README.md` (the index) and `docs/PROJECT_STATE.md` | Its header still says "Phase 2 … Trading execution is DISABLED". The locks are still true (brief §2), but the phase text is stale. Minimal edit only |
| `PROGRESS.md` (2026-11-14, 954 lines, checkpoints since 2026-01-21) | supersede-mark | `CHANGELOG.md` (Agent 1) and `docs/PROJECT_STATE.md` | Old checkpoint log. Its last entry predates Phase 3.2a |
| `docs/PROJECT_STATE.md` (2026-11-26, 65 lines) | update (replace) | same path, Agent 1's `PROJECT_STATE.md` | The old snapshot stays in history at `1a21bd9`. The new one adds A0, Stage 1–3 and the locks |
| — (new) | add | `CHANGELOG.md`, `docs/RELEASE_STATUS.md` | Agent 1. The release history today lives only in `work/reports/` (see [EVIDENCE_REGISTER.md](EVIDENCE_REGISTER.md) §6) |
| `OPERATIONS.md` (2026-11-14) | supersede-mark | `docs/README.md` → operations row | Phase 1/2 Windows-hosted MT5 runbook. Production is now the on-prem VM |
| `AGENTS.md` (2026-11-15) | update | same path (Agent 4) | It still describes the upstream fork's layout |
| `CLAUDE.md` (2026-11-26, 580 lines) | update | same path (Agent 4) | Technical guide. Line 474 points to `work/specs/…`, a path outside Git (EVIDENCE_REGISTER X-2) |

### 2.2 Roadmap and plans

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `docs/roadmap/README.md` (2026-11-03, Chinese "2026 大升级计划", covers 3 upstream repos) | archive → `docs/roadmap/archive/README-upstream-plan-2026-11-03.md`, **before** writing the new file | the new `docs/roadmap/README.md` (Agent 2) | Same path as Agent 2's target: move it first so the tree keeps it. Stale (brief §3) |
| `docs/roadmap/01-audit.md` … `05-ux-and-branding.md` (2026-11-03) | archive → `docs/roadmap/archive/` | `docs/roadmap/README.md`, `docs/PENDING.md`, `docs/roadmap/CRITICAL_PATH.md`, `docs/roadmap/PHASE_REGISTRY.json` | Stale pre-Phase-3 plan |
| `docs/phase-3/PHASE_3_REVISED_ROADMAP.md` (2026-11-15) | apply the uncommitted Rev. 2 banner, then supersede-mark | `docs/roadmap/README.md` | Cloud-first roadmap; superseded by the A0 roadmap (doc 16) through Agent 2 |
| `docs/phase-3/IMPLEMENTATION_PLAN.md` (2026-11-15) | supersede-mark | `docs/roadmap/README.md`, `docs/PENDING.md` | 3.2a-era plan |

### 2.3 Architecture and operations

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `docs/architecture/phase1.md`, `phase2.md` (2026-11-14) | supersede-mark | `docs/architecture/AS_IS_ARCHITECTURE.md` (Agent 3) | Phase 1/2 architecture |
| `docs/phase-3/ARCHITECTURE.md`, `DOCKER_TOPOLOGY.md` (2026-11-15/16) | supersede-mark | `docs/architecture/AS_IS_ARCHITECTURE.md` | Pre-on-prem topology |
| `docs/phase-3/CLOUD_ARCHITECTURE.md`, `CLOUD_OPERATIONS.md`, `CLOUD_SECURITY.md`, `CLOUD_DATABASE_MIGRATION.md`, `CLOUD_AI_RUNTIME.md`, `CLOUD_TEST_MATRIX.md`, `LINODE_DEPLOYMENT_DESIGN.md` (2026-11-15/16) | supersede-mark | `docs/architecture/AS_IS_ARCHITECTURE.md`; `docs/architecture/TO_BE_ARCHITECTURE.md` | They describe the cloud option. Production is on-prem (A0 doc 11). ADR-0014 (cloud) is still the Accepted site ADR, because ADR-0017 is only Proposed |
| `docs/phase-3/MT5_CLOUD_OPTIONS.md` (2026-11-15) | apply the uncommitted banner, then supersede-mark | `docs/architecture/INTEGRATION_MAP.md` | Wine PoC options |
| `docs/phase-3/DATABASE_DESIGN.md`, `CONFIGURATION_CENTER.md` | keep | — | Still a design reference. Whether it is current is NOT VERIFIED; AS-IS is authoritative |
| `deploy/README.md` (2026-11-16, "Linode deployment kit … prepared, not deployed") | supersede-mark | `docs/README.md` operations row | Linode kit. The on-prem deploy logic lives in `work/bundle-tools/` (outside Git) |
| `deploy/runbooks/{deploy-dry-run,disaster-recovery,rollback,totp-enrolment}.md` (2026-11-16) | keep, flag | — | Whether they are current for on-prem is NOT VERIFIED. No restore drill has ever run (A0 M-03) |
| `docs/operations/mac-windows-network.md`, `windows-mt5-demo.md`, `phase-3-2a-windows-prerequisites.md` | supersede-mark | `docs/architecture/WINDOWS_RESEARCH_LAB.md` (Agent 3) | Windows-hosted MT5 era |
| `docs/operations/ai-analysis.md`, `dashboard.md`, `credential-store.md`, `local-docker.md`, `migration-rehearsal.md` | keep | — | Feature runbooks. Currency NOT VERIFIED |

### 2.4 Security, decisions and governance

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `docs/phase-3/SECURITY_AND_RISK.md` (2026-11-15) | supersede-mark | `docs/SECURITY_AND_RISK.md` (Agent 4) | 3.1-era design |
| `docs/phase-3/DECISIONS.md` (D-01..D-60, 2026-11-17) | update (append only) | same path (Agent 4) | Never delete. The D-56, D-57 and D-58 Rev. 2 drafts are in the uncommitted `H3_B_GOVERNANCE_DRAFTS.md` §8. They are drafts, not approved |
| `docs/adr/0001`–`0020` | keep | — | ADR record |
| `docs/adr/0016`, `0017` | update (apply the uncommitted Rev. 2) | same path | Status stays Proposed ([UNCOMMITTED_WORK_REGISTER.md](UNCOMMITTED_WORK_REGISTER.md) items 1–2) |
| `docs/adr/README.md` | manual merge | same path | Register §3 |
| `docs/adr/0021-automated-demo-execution.md` (untracked) | add | same path | Proposed |
| — (new) | add | `docs/GOVERNANCE.md` (Agent 4) | There is no governance doc today. The A0 rules live in local evidence |

### 2.5 Phase reports, factory, crypto and package docs

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `docs/phase-3/H1_REVIEW.md`, `H2_*`, `H3_*`, `R5B`–`R5G_*`, `PHASE_3_1B_CLOSURE_REPORT.md`, `PHASE_3_2A_*`, `DEPENDENCY_REVIEW_3_2A.md`, `IMAGE_SECURITY_R5B8.md`, `TEST_MATRIX.md` | keep (H2/H3 files get the uncommitted banners) | — | Historical phase reports already in Git |
| `docs/phase-3/G7_REMEDIATION_REVIEW.md`, `H3_D_POSTPUSH_REPORT.md`, `TECHI_QUANT_UBUNTU_*` (untracked) | add | same path | Register items 14–17 (16 and 17 after redaction review) |
| `docs/phase-3/SF_*.md` (2026-11-23..26) | keep | — | Factory design and records |
| `docs/phase-3/SF_PROMOTION_PIPELINE.md`, `SF_PROTECTED_HOLDOUT_PROCEDURE.md` | keep, flag | — | Present only on `techi/v0351-release` (Part B `d06a66b`). Exists in source; **not built, not deployed**. `docs/RELEASE_STATUS.md` must say so |
| `docs/phase-3/RELEASE_NOTES_v0351.md` (2026-11-26) | keep | referenced by `docs/RELEASE_STATUS.md` | RC notes |
| `docs/phase-3/BINANCE_INTEGRATION.md`, `CRYPTO_PHASE_0..2`, `PHASE_3_4_BINANCE_PLAN.md`, `PHASE_3_5_CRYPTO_PAPER.md` | keep, flag | — | Crypto line. A0 C-07 says the multi-day test is not running. Running-state claims in these docs are NOT VERIFIED |
| `packages/*/README.md`, `services/mt5-gateway/README.md`, `tools/ci/README.md`, `agents/prompts/system_prompt.md` | keep | — | Component docs |

### 2.6 New Stage 4 docs

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| — (new) | add | `docs/README.md` (or `docs/evidence/DOCUMENTATION_INDEX.md`), `docs/evidence/*` | Agent 6 deliverables |

## 3. work/ documents → target

Nothing in `work/` is moved. The authoritative content reaches Git through the Stage 4 docs, which cite these files by local path.

| work/ source | Class | Action | Target (if any) | Reason |
|---|---|---|---|---|
| `a0-full-system-audit/00`–`21`, JSON, `parts/` | REQUIRES_REDACTION / REQUIRES_OPERATOR_DECISION | keep local | cited from all Stage 4 docs | Raw audit. Its content is consolidated by Agents 1–5 at safe detail |
| `a0-full-system-audit/07`, `09`, HTML, PDF | RESTRICTED_LOCAL | keep local | `docs/SECURITY_AND_RISK.md` cites them as plain text | Mandated restricted |
| `a0-full-system-audit/14`, `15` | REQUIRES_OPERATOR_DECISION | optional later commit | `docs/architecture/` design annex | 0 hits. Useful design docs (worker PoC, Learning Loop v2). Agent 3 decides whether to summarise them instead |
| `specs/TECHI_EA_PROTOCOL_V1.md` | SAFE_FOR_PRIVATE_GIT | commit later (operator) | AQ `docs/specs/TECHI_EA_PROTOCOL_V1.md`, linked from Gold Bot | Binding spec referenced by code and docs in both repos (X-2). Then fix `CLAUDE.md:474` and `docs/PROJECT_STATE.md` references |
| `specs/TECHI_UI_STANDARD.md` | SAFE_FOR_PRIVATE_GIT | commit later | AQ `docs/specs/TECHI_UI_STANDARD.md` | Mandatory UI standard (operator, 2026-11-26) |
| `reports/ALBANIAN_ENGLISH_TERMINOLOGY_GLOSSARY.md` | SAFE_FOR_PRIVATE_GIT | commit later | AQ `docs/ui/TERMINOLOGY_GLOSSARY.md` | Localization reference |
| `research/` (6 docs) | SAFE_FOR_PRIVATE_GIT | commit later | AQ `docs/research/crypto/` | Crypto research notes. Two filenames contain spaces: rename them on commit |
| `reports/` (126 historical) | HISTORICAL_ARCHIVE | keep local | `CHANGELOG.md`, `docs/RELEASE_STATUS.md` (Agent 1) cite them | Superseded per release |
| `reports/` (11 restricted, 3 redaction) | RESTRICTED_LOCAL / REQUIRES_REDACTION | keep local | — | Infrastructure detail (TSV) |
| `reports/SF_R_MARKET_RESEARCH.md` | DUPLICATE_REFERENCE | keep local | AQ `docs/phase-3/SF_R_MARKET_RESEARCH.md` (same blob) | Already in Git |
| `audits/` (F17/F18 audits) | RESTRICTED_LOCAL / HISTORICAL_ARCHIVE / DUPLICATE_REFERENCE | keep local | superseded by A0 doc 04 | Derived from production dumps. 8 byte-identical copies across the f18b* folders |
| `v0350-ea-accept/` R5, R6 and W8 acceptance evidence (15 + 3) | REQUIRES_OPERATOR_DECISION / REQUIRES_REDACTION | keep local; optional later commit | Gold Bot `docs/evidence/` (Agent 5 / operator) | Current acceptance evidence. Masked logins only; 3 files have one LAN address |
| `v0350-ea-accept/` package copies (14) | DUPLICATE_REFERENCE | keep local | Gold Bot `tools/scalp/*`, `tools/lab/windows/ROOT_CAUSE_R4.md` | Same content as Git |
| `v0350-ea-accept/` phase reports, briefs and drafts (29) | HISTORICAL_ARCHIVE | keep local | `GOLD_BOT_PROJECT_STATE.md` (Agent 5) cites them | Superseded by the final reviews |
| `v0350rc1/DEPLOY_v0350rc1.md`, `v0350rc1-final/DEPLOY_v0350rc1-final.md` | RESTRICTED_LOCAL | keep local | `docs/RELEASE_STATUS.md` cites them | Deploy procedures with host detail. `v0350rc1` (api on f397d0b) is superseded by `-final` (52ebfc2) |
| `ui-mockup/*.html` (3), `v0350rc1-ea/README.md` | HISTORICAL_ARCHIVE | keep local | — | UI v3g is deployed *(memory: v3g deployed 2026-11-22, dcd55cc5)* |

## 4. Gold Bot documents (`~/Gold-Bot-ea-wt/r64`, dc32283)

The pattern scan of all Gold Bot `*.md` at `dc32283` found:
- P-LAN, P-CLOUD, P-RDT, P-SUDO and P-KEY: 0;
- P-IP: only loopback (5).

| Existing file (date) | Action | Target | Reason |
|---|---|---|---|
| `docs/PHASE_STATUS.md` (commit 2026-11-26; body "Updated … 2026-11-09") | supersede-mark | `docs/GOLD_BOT_PROJECT_STATE.md` (Agent 5) | Stale: it says Phase 1 FAIL and demo "not authorized", but the R5 DEMO smoke ran 2026-11-26 (EVIDENCE_REGISTER X-4) |
| `docs/ROADMAP.md` (2026-11-12) | supersede-mark | `docs/GOLD_BOT_ROADMAP.md` | Pre-R5 six-phase plan |
| — (new) | add | `docs/GOLD_BOT_PENDING.md`, `docs/GOLD_BOT_INTEGRATION.md` | Agent 5 |
| `docs/CLOUD_ARCHITECTURE.md` (2026-11-09, D007) | supersede-mark | `docs/GOLD_BOT_INTEGRATION.md` | Linode/Docker boundary design |
| `docs/ARCHITECTURE.md` (2026-11-11), `docs/MASTER_SPECIFICATION.md`, `docs/OPERATIONAL_READINESS.md` | keep, review | Agent 5 | Pre-R5 content. Currency NOT VERIFIED |
| `docs/WINDOWS_MT5_RUNBOOK.md`, `WINDOWS_MT5_CHECKLIST.md`, `WINDOWS_REQUIREMENTS.md` (2026-11-09) | supersede-mark | `tools/scalp/research_windows/README_RESEARCH.md`, `tools/scalp/windows_r64/README_R64.md`; AQ `docs/architecture/WINDOWS_RESEARCH_LAB.md` | Phase 1 Windows docs; the package READMEs are current |
| `docs/DECISION_LOG.md` (2026-11-11), `docs/decisions/0001`, `0007`, `0008`, `0012`, `0013` (0013: 2026-11-26) | keep | Agent 5 cross-links them | Decision record |
| `docs/research/*` (RESEARCH_PROTOCOL, TESTING_PROTOCOL, VALIDATION_REPRODUCIBILITY, STRATEGY_EA_ACCEPTANCE, …) | keep | linked from the index (research methodology) | Authoritative EA research method |
| `README.md`, `CHANGELOG.md` (2026-11-26), `AGENTS.md` (2026-11-12) | keep / update | Agent 5 | Entry points. Stage 5: `README.md` gets a "Current documentation" pointer section; `AGENTS.md` and `config/phase.json` are not edited (no owner decision) and are flagged in `GOLD_BOT_PROJECT_STATE.md` §7 |
| `PHASE_1_COMPLETION_PLAN.md`, `docs/PHASE_1_ACCEPTANCE.md`, `docs/PHASE_REVIEW.md`, `reports/PHASE_1_SETUP_REVIEW.md`, `docs/audit/*` | keep | — | Phase 1 history |
| `docs/SSH.md`, `docs/BROKER_SELECTION.md`, `docs/LICENSE_AUDIT.md`, `docs/RISK_POLICY.md`, `docs/VALIDATION*.md`, `docs/templates/*` | keep | — | 0 pattern hits |
| `tools/*/README_*.md`, runbooks | keep | — | Package docs. Their `work/` copies are DUPLICATE_REFERENCE |

## 5. Duplication and staleness summary

**Duplicates:**
- 24 local duplicates;
- `reports/SF_R_MARKET_RESEARCH.md` is identical to an AQ blob;
- 11 EA package docs are identical to Gold Bot blobs;
- 2 more carry only a source header.

**Stale in Git:**
- AQ: `docs/roadmap/*` (2026-11-03), `PROGRESS.md`, `OPERATIONS.md`, `README.md` header, `deploy/README.md`, the cloud-first phase-3 docs, the committed ADR-0016/0017 (Proxmox).
- Gold Bot: `docs/PHASE_STATUS.md`, `docs/ROADMAP.md` (Stage 5: one-line "superseded for current state" banner added; history kept).

**Upstream residue:** `docs/roadmap/README.md` and the `docs/adr/README.md` heading are in Chinese, from the upstream fork.
