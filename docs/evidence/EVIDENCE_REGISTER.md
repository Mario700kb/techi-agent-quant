# Evidence Register

- **Phase:** A2a.1 Stage 4 (documentation recovery), Agent 6.
- **Date:** 2026-11-28.
- **Target path:** `docs/evidence/EVIDENCE_REGISTER.md`.
- **Scope:** this register lists where evidence lives and what it proves. It is not evidence itself.
- **Where the files are:** every path is a local plain-text path on the operator's Mac, relative to the Agent Quant project folder (`work/…`) or to the home folder (`~/…`). None of them is in Git unless stated.

## 1. How to read this register

**Columns:**
- **SHA-256:**
  - the first 16 hex digits, computed with `shasum -a 256` on 2026-11-28;
  - the full value for packages and evidence ZIPs;
  - the full value for every document is in `DOCUMENT_CLASSIFICATION.tsv` (16-digit prefix) and can be recomputed locally.
- **Date:** the date the document states, or the file date (UTC) when the document states none.
- **Class:** one of SAFE_FOR_PRIVATE_GIT, REQUIRES_REDACTION, RESTRICTED_LOCAL, HISTORICAL_ARCHIVE, DUPLICATE_REFERENCE, REQUIRES_OPERATOR_DECISION. The method is in [DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md) §1.
- **What it proves:** uses the Stage 4 vocabulary (exists in source / built / tested / deployed / configured / operational / accepted / superseded / NOT VERIFIED).

**Reading rules:**
- A report saying GO, PASS or "recommendation" **is not an acceptance**. Acceptance needs a written operator approval.
- All 35 A0 operator decisions (OD-01..OD-35) are **OPEN**.
- No incident waiver has been granted (I-01, I-03 and I-04 are not waived). *(Superseded: waived in writing on 2026-11-30, [DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11).)*
- Restricted material appears only by name. Values (addresses, logins, keys, tokens) are never reproduced.

## 2. A0 Full System Audit (`work/a0-full-system-audit/`, 2026-11-28)

**Overall:**
- **Verdict: A0 = CONDITIONAL PASS.** PASS needs the operator's waiver of I-01, I-03 and I-04, which has not been granted (doc 21 §1, §6). *(Superseded: the waiver was granted on 2026-11-30, so A0 = PASS; [DECISIONS](../phase-3/DECISIONS.md#operator-decisions-2026-12-11).)*
- **Status:** "STOPPED. Awaiting operator approval." No implementation phase has started (doc 21).

| Doc | File | SHA-256 (16) | Class | What it proves |
|---|---|---|---|---|
| 00 | `00_A0_EXECUTIVE_SUMMARY.md` | `cbcaf2e7ddbd3275` | REQUIRES_REDACTION | The verdict and key figures:<br>• 245 components<br>• 69 pending phases<br>• 182 agent findings → 32 master findings<br>• 35 decisions, all OPEN<br>• factory: 0 of 270 runs PASS<br>• AI PAPER: −510.26 USD over 30 counted trades<br>• production v03.5.0 runs healthy with the execution locks verified at runtime |
| 01 | `01_VERIFIED_SYSTEM_INVENTORY.md` | `18c63e5edbe6161b` | REQUIRES_REDACTION | Verified inventory of components, hosts and branches (contains infrastructure detail) |
| 02 | `02_HISTORICAL_PHASE_RECOVERY_MATRIX.md` | `32af33399d803984` | REQUIRES_REDACTION | Status of each historical phase (I/T/D/A) and the 69 pending phases |
| 03 | `03_CORE_PLATFORM_AUDIT.md` | `3fb21320949b6b46` | REQUIRES_REDACTION | Backend/API/DB audit. Scratch SQLite tests: 52ebfc2 3142/77/0, RC 1a21bd9 3204/84/0. PostgreSQL tests **not run** |
| 04 | `04_AI_ENGINE_AND_PAPER_AUDIT.md` | `d5c65b60a90eecc8` | REQUIRES_OPERATOR_DECISION | AI engine and PAPER: 31 rows = 30 counted + 1 sizing_error; net −510.26 USD |
| 05 | `05_STRATEGY_FACTORY_AND_LEARNING_AUDIT.md` | `f27aecee9e1fddb8` | REQUIRES_OPERATOR_DECISION | Factory:<br>• 23 versions (18 backtested), 134 trials, 270 runs, 0 PASS<br>• campaigns 1/2/4/5 = DB ids 1/2/4/7 (A0 C-14) |
| 06 | `06_WINDOWS_MT5_INTEGRATION_AUDIT.md` | `3a565b2aa1770739` | REQUIRES_REDACTION | Windows / MT5 / EA integration. W8 stays CONDITIONAL because the native report, the Journal and the Settings are missing. AQ has **no operational link** to any EA |
| 07 | `07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md` | `8916b73730ce9aae` | **RESTRICTED_LOCAL** | Security posture. Source for M-04, M-05 and M-06 (host access categories; detail restricted, S4-D2) |
| 08 | `08_DASHBOARD_AND_UX_AUDIT.md` | `327666befa89b1d7` | REQUIRES_OPERATOR_DECISION | Dashboard and UX audit. Tests 293/293 and 298/298 |
| 09 | `09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md` | `62209649939994e9` | **RESTRICTED_LOCAL** | Infrastructure, backups (M-02, M-03), release and recovery |
| 10 | `10_V0350_V0351_RELEASE_COMPARISON.md` | `f2ae596a84b56130` | REQUIRES_OPERATOR_DECISION | v03.5.0 (production) vs the v03.5.1 RC. Recommendation: split it, ship Part A (274f05c) alone. This is a recommendation, not a decision |
| 11 | `11_AS_IS_ARCHITECTURE.md` | `77e17a8fb3bf1b52` | REQUIRES_REDACTION | AS-IS architecture (source for Agent 3) |
| 12 | `12_TO_BE_ARCHITECTURE.md` | `83d1c279a311249e` | REQUIRES_REDACTION | TO-BE architecture (proposal) |
| 13 | `13_WINDOWS_RESEARCH_VM_SETUP_PLAN.md` | `1e6923c2034150d7` | REQUIRES_REDACTION | **PLAN ONLY.** Nothing has been created |
| 14 | `14_WINDOWS_WORKER_POC_DESIGN.md` | `ac9e3b8561871892` | REQUIRES_OPERATOR_DECISION | **DESIGN ONLY.** No code, schema or VM exists |
| 15 | `15_STRATEGY_LEARNING_LOOP_V2_DESIGN.md` | `f1b828769f79317c` | REQUIRES_OPERATOR_DECISION | Design of Learning Loop v2 (not implemented) |
| 16 | `16_MASTER_DEVELOPMENT_ROADMAP.md` | `2b73a1f126bb1d83` | REQUIRES_REDACTION | Proposed roadmap: split A2 into A2a/A2b (proposal) |
| 17 | `17_DEPENDENCY_AND_CRITICAL_PATH_MATRIX.md` | `1f7e2070e36692f2` | REQUIRES_REDACTION | Dependencies and critical path |
| 18 | `18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` | `15c1cee045ea96cb` | REQUIRES_REDACTION | Risk and technical-debt register |
| 19 | `19_OPERATOR_DECISION_REGISTER.md` | `2eea7309d9d1babf` | REQUIRES_REDACTION | 35 decisions OD-01..OD-35, **all OPEN** |
| 20 | `20_INDEPENDENT_QA_REPORT.md` | `8c225e936ca1ee5f` | REQUIRES_REDACTION | QA sampled 62 claims: 50 confirmed, 3 partially confirmed, 5 refuted (none HIGH), 4 not verifiable |
| 21 | `21_A0_FINAL_ACCEPTANCE_REPORT.md` | `71938d51f0005c6e` | REQUIRES_REDACTION | Final verdict, hold-out statement (§3), incidents (§4), QA corrections (§5), PASS conditions (§6) |
| — | `A0_AGENT_BRIEF.md` | `6b5f9e4672fa45ff` | REQUIRES_REDACTION | The A0 audit rules (scope and method) |
| — | `findings.json` | `b15d85870cd0f7bb` | REQUIRES_REDACTION | M-01..M-32, 182 agent findings, QA findings, incidents I-01..I-09, contradictions C-01..C-19, 19 NOT VERIFIED items |
| — | `operator_decisions.json` | `d72d6e465cef94e1` | REQUIRES_REDACTION | Structured OD-01..OD-35 |
| — | `pending_phases.json` | `5ff48f94a74c5746` | REQUIRES_REDACTION | 69 phases. It contains 1 P-LAN and 2 P-RMM hits, so do **not** copy it verbatim into `PHASE_REGISTRY.json` |
| — | `system_inventory.json` | `5362a36bd20540af` | REQUIRES_REDACTION | 245 components (many P-LAN hits) |
| — | `roadmap.json` | `74e2b71b84857ccd` | REQUIRES_REDACTION | Roadmap data (P-RDT hits) |
| — | `dependencies.json` | `6fbc553f5fca83ce` | REQUIRES_OPERATOR_DECISION | Dependency data. 0 pattern hits |
| — | `parts/*.json` (25 files) | — | REQUIRES_REDACTION | Per-agent inventories, findings and decisions. 10 of the 25 have P-* hits |
| — | `TECHI_A0_ARCHITECTURE_AUDIT_ROADMAP_OFFLINE.html` | `893b74e711cca064` | **RESTRICTED_LOCAL** | Offline copy of the published A0 page (full infrastructure detail) |
| — | `artifact/index.html` | `893b74e711cca064` | DUPLICATE_REFERENCE | Byte-identical to the offline HTML |
| — | `TECHI_A0_ARCHITECTURE_AUDIT_ROADMAP.pdf` | `b147d4c3da91482b` | **RESTRICTED_LOCAL** | PDF render of the same page |

**Incidents to preserve** (`findings.json` → `process_incidents`):
- I-01: hold-out display;
- I-03: remote-access credential material in a local agent session transcript (detail restricted);
- I-04: full MT5 login in a process listing;
- I-08: QA printed one PAPER ledger row.

All are open. The hold-out was never evaluated and never used for selection or tuning, but it is **not untouched** (doc 21 §3).

## 3. W8: R6.3 research acceptance (`work/v0350-ea-accept/r63/w8/` and `r63/evidence/`)

**Status:** "STOPPED. Awaiting operator approval" (final acceptance doc).

**Results:**
- **Technical acceptance: PASS** for S01 and S02.
- **Data: CONDITIONAL.** PASS at ledger level, NOT VERIFIABLE at tester level, because the native report, Journal and Settings are missing (QA report).
- **S01:** PF 0.44, E[R] −0.34. FAIL, NOT QUALIFIED.
- **S02:** PF 0.81, E[R] −0.10. FAIL, NOT QUALIFIED.
- Both figures are in `R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` lines 79–80.

**Data note:** July 2026 is "seen" OOS data, not hold-out.

| File | Date | SHA-256 | Class | What it proves |
|---|---|---|---|---|
| `r63/evidence/TECHI-S01-LIVE-PARITY-EVIDENCE.zip` | 2026-11-27 | `59388508e7fa41a154989b37c1b596960d6e0c0df146db7d5e564fcb242c2159` | HISTORICAL_ARCHIVE (evidence) | S01 run bundle. Equals `~/Downloads/` copy (re-hashed 2026-11-28) |
| `r63/evidence/TECHI-S02-LIVE-PARITY-EVIDENCE.zip` | 2026-11-27 | `543b608828700a9fdd7eaaf8643caa39aabd7e474a5cbf6babe131b1f3e30468` | HISTORICAL_ARCHIVE (evidence) | S02 run bundle. Equals the Downloads copy |
| `r63/evidence/S01_JULY_2026_EVIDENCE_REVIEW.md` | 2026-11-27 | `177badb5772aa730` | REQUIRES_OPERATOR_DECISION | Engineering result PASS for S01. This is not a qualification |
| `w8/R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` | 2026-11-28 | `809d4c315ec255f0` | REQUIRES_OPERATOR_DECISION | Final W8 verdicts. S01: NO-GO as a candidate. S02: NO-GO as a candidate, CONDITIONAL GO as the R6.5 development baseline (proposal) |
| `w8/R6_3_INDEPENDENT_QA_REPORT.md` | 2026-11-28 | `4e4c12f6055ed6fd` | REQUIRES_OPERATOR_DECISION | Independent QA: technical PASS, data CONDITIONAL PASS |
| `w8/R6_3_S01_S02_COMPARATIVE_ANALYSIS.md` | 2026-11-28 | `d49da06edc4056ef` | REQUIRES_OPERATOR_DECISION | S01 vs S02 comparison |
| `w8/R6_3_TRADE_LEVEL_DIAGNOSTICS.md` | 2026-11-28 | `bd54c0fd22787c38` | HISTORICAL_ARCHIVE | Per-trade tables (127 trades). Diagnosis only, no parameter choice |
| `w8/AGENT1_EVIDENCE_INTEGRITY.md` | 2026-11-28 | `73a9789e0f3a523a` | HISTORICAL_ARCHIVE | ZIP hashes and 6/6 `RUN_SHA256` entries per run match |
| `w8/AGENT2_S01_TRADE_DIAGNOSTICS.md`, `AGENT3_S02_TRADE_DIAGNOSTICS.md` | 2026-11-28 | `c79f70263db48785`, `9db291b990946232` | HISTORICAL_ARCHIVE | Supporting per-strategy diagnostics |
| `w8/AGENT4_RISK_EXECUTION_AUDIT.md` | 2026-11-28 | `f78c07485e56bb3d` | HISTORICAL_ARCHIVE | Risk per position ≤ 0.25 % PASS, with a realised-loss overshoot |
| `w8/R6_5_STRATEGY_IMPROVEMENT_PROPOSAL.md` | 2026-11-28 | `c784f60603ccb8d6` | REQUIRES_OPERATOR_DECISION | R6.5 research **proposal** (not approved) |
| `w8/TECHI_QUANT_IMPROVEMENT_PLAN.md` | 2026-11-28 | `e4f92929b447b61b` | REQUIRES_REDACTION (1 P-LAN) | AQ improvement plan (proposal). Storage was resolved to `research_*` (A0 C-13) |
| `w8/W8_AGENT_BRIEF.md` | 2026-11-28 | `bda2450a30f3edb3` | HISTORICAL_ARCHIVE | W8 agent brief |
| `w8/architecture/index.html` | 2026-11-28 | see TSV | HISTORICAL_ARCHIVE | W8 architecture page (0 pattern hits) |

## 4. R5: controlled DEMO execution (`work/v0350-ea-accept/r5/`)

**Result:**
- The R5 smoke test **PASSED** on DEMO (2026-11-26): one BUY of 0.01 XAUUSD, opened and closed, net −0.15 USD (spread only), autonomous mode disabled throughout (`R5_FINAL_ACCEPTANCE_REVIEW.md` §1).
- The package installation, preflight and smoke test are **ACCEPTED (PASS on evidence)** in that review, §8.
- Stage A: GO. Stage B: CONDITIONAL GO.

**What this does not prove:**
- `TechiDemoExecEA` has **never run natively**.
- Whether Stage B ran is **NOT VERIFIED**: there is no evidence after 2026-11-26 19:43 (A0 NOT VERIFIED list).

| File | Date | SHA-256 | Class | What it proves |
|---|---|---|---|---|
| `r5/TECHI-EA-Windows-DemoExecution-R5.zip` | 2026-11-26 | `02f15be77d1f57e8514b42117482f064ba9a41db99bff63185025ad715376f89` | HISTORICAL_ARCHIVE (package) | R5 package (built). Equals `~/Downloads/` |
| `r5/TECHI-EA-Windows-DemoExecution-R5.1.zip` | 2026-11-26 | `f16b90dbb2b94c1413369e354408e760ffcda25f0afb86d0b1e849d2b883f58c` | HISTORICAL_ARCHIVE (package) | R5.1 package (built). Equals `~/Downloads/` and the R6 review §9 |
| `r5/evidence_windows/TECHI-DemoExecution-logs_20261126-185549.zip` | 2026-11-26 | `d77571a412c164673a6df803ca516b51ab8256110f36fb0cfa0c2c7f1326c5ba` | RESTRICTED_LOCAL | Windows log bundle (terminal logs; not opened by Agent 6) |
| `r5/evidence_windows/TECHI-DemoExecution-logs_20261126-194251.zip` | 2026-11-26 | `e07f91243a9f9953586e58395bd49be14b0d3d62d0420a2c5c6253404e9339aa` | RESTRICTED_LOCAL | Same type |
| `r5/evidence_windows/TECHI-LivePaper-logs_20261126-194328.zip` | 2026-11-26 | `7d132944d2e40eeb821192a80b48b31225dc253ed4c6ab8417674f528747a1d3` | RESTRICTED_LOCAL | Live PAPER log bundle. PAPER restart recovery is operator-reported only |
| `r5/R5_FINAL_ACCEPTANCE_REVIEW.md` | 2026-11-26 | `751ded9468890756` | REQUIRES_OPERATOR_DECISION | The verdicts above |
| `r5/R5_DEMO_EXECUTION_REPORT.md` | 2026-11-26 | `fba9cdd0b35f7456` | REQUIRES_OPERATOR_DECISION | Implementation and host-simulation report |
| `r5/R5_STAGE_A_FINAL_AUDIT.md`, `R5_STAGE_B_READINESS.md` | 2026-11-26 | `d23185c89c361234`, `3c7826e3cf09758c` | REQUIRES_OPERATOR_DECISION | Stage A audit. Stage B: GO conditional on three Windows checks (not executed per the evidence) |
| `r5/AGENT_QUANT_INTEGRATION_CONTRACT.md` | 2026-11-26 | `fcd0c84d8dbb8b00` | REQUIRES_OPERATOR_DECISION | AQ ↔ EA contract, **document only** |
| `r5/R5_BRIEF.md`, `R6_ADDENDUM.md`, `STAGE_A_RUNBOOK.md` | 2026-11-26 | `abcf085d4c1b0147`, `a595e91d146ca2fd`, `df943a70205484a0` | HISTORICAL_ARCHIVE | Brief, addendum and runbook |

## 5. R6, R6.3 and R6.4 (`work/v0350-ea-accept/r6/`, `r63/`, `r63/final/`)

| File | Date | SHA-256 | Class | What it proves |
|---|---|---|---|---|
| `r6/TECHI-EA-Windows-ProScalping-R6.zip` | 2026-11-26 | `17e9b4af262bb7736198945e9e2d05253eefb00c01b4b7004ab08d910820ec81` | HISTORICAL_ARCHIVE (package) | R6-D package (built) |
| `r6/TECHI-EA-Windows-ProScalping-R6.1.zip` | 2026-11-26 | `01045e15c86546b60637119a1667277ab9510c362dc6e16f1071856e15ee4f44` | HISTORICAL_ARCHIVE (package) | R6.1 (built) |
| `r6/TECHI-EA-Windows-ProScalping-R6.2.zip` | 2026-11-26 | `e8b6674658108e5ab41e2d9a1db966f2c78eb55df81ba785571866189a7af69d` | HISTORICAL_ARCHIVE (package) | R6.2 (built; source `fe31222`). Equals `~/Downloads/` |
| `r6/R6A_ACCEPTANCE_REPORT.md` | 2026-11-26 | `01799ba0c5924530` | REQUIRES_REDACTION (1 P-LAN) | Functional PASS on the host. Experimental DEMO eligibility: NO-GO at that time |
| `r6/R6B_ACCEPTANCE_REPORT.md`, `R6C_ACCEPTANCE_REPORT.md`, `R6D_STATUS_AND_PLAN.md` | 2026-11-26 | `a6e1c73a4c233574`, `d200514e71ff3910`, `846b9c4e23940f14` | HISTORICAL_ARCHIVE | S01/S02 functional and parity PASS (host); S03–S06 status; R6-D built |
| `r6/M1_OPERATING_RULES.md`, `R6_AI_CONTEXT_AND_NEWS_CONTRACTS.md` | 2026-11-26 | `713769202bffcb7b`, `3fb69454a17de52c` | REQUIRES_OPERATOR_DECISION | Operating rules and contracts. S01/S02 are experimental and unqualified |
| `r6/R6_3_PHASE_A_ARCHITECTURE_AUDIT.md`, `r63/R6_3_PHASE_B…F_*.md` (5) | 2026-11-27 | `3ded303845b1437d`, `65bc40d1f64f6c35`, `39e2b5034bc7c003`, `6af24ee9e51a40b8`, `f2fe2a46aa9bc29f`, `29bfb9895ca595f1` | HISTORICAL_ARCHIVE | R6.3 phase reports. Phase F: research package FINAL, dry-run package check PASS |
| `r63/final/TECHI-EA-Windows-ProScalping-Research-R6.3.zip` | 2026-11-27 | `4a86446756817287df5f582881d2bc0d3d6a215938317ba441108d97eecb354a` | HISTORICAL_ARCHIVE (package) | R6.3 research package (built; source `883cfa0`). Same hash in the R6 final review §8, the QA report and `~/Downloads/` |
| `r63/final/TECHI-EA-Windows-ProScalping-R6.4.zip` | 2026-11-27 | `2e2bddbf62be69e46d7099666cd3e4cf32563c7a7c305fa89be291706e7c943e` | HISTORICAL_ARCHIVE (package) | R6.4 package (built; `source_rev` `dc32283`). Same hash in the R6 final review §8 and `~/Downloads/`. **The QA report hashed a different R6.4 ZIP** (§9, item X-1) |
| `r63/R6_FINAL_ACCEPTANCE_REVIEW.md` | 2026-11-27 | `b667daf59c9ee31d` | REQUIRES_OPERATOR_DECISION | "Stopped at the operator acceptance gate":<br>• R6.3: GO for W1–W8 engineering validation<br>• R6.4: CONDITIONAL GO for W9–W13 only<br>• R6.4 autonomous: NO-GO (gated)<br>• R6.2 autonomous: NO-GO (F-01) |
| `r63/R6_FINAL_INDEPENDENT_QA_REPORT.md` | 2026-11-27 | `87b7722a91517c43` | REQUIRES_OPERATOR_DECISION | No Critical or High finding. Also see the independence finding in A0 C-11 / M-08 |
| `r63/R6_4_IMPLEMENTATION_REPORT.md` | 2026-11-27 | `e5645fa148638ebc` | REQUIRES_OPERATOR_DECISION | R6.4 implementation. The F-3/F-4 DEMO-path defects were confirmed later (A0 M-16). A0 names R6.4.1 as the fix; no R6.4.1 package exists under `work/` (NOT VERIFIED) |
| `r63/final/*.md` (6: agent brief, Gate 3 decisions, QA05 part 1, R6.4 Phase 1 notes, remediation spec, quick-start draft) | 2026-11-27 | see `DOCUMENT_CLASSIFICATION.tsv` | HISTORICAL_ARCHIVE | Workstream records. "Lead decisions" are Lead technical decisions, not operator approvals |
| `r63/WINDOWS_*_QUICK_START.md`, `WINDOWS_MIGRATION_AND_ROLLBACK.md`; `r63/final/TECHI-EA-Windows-*/**` (unpacked) | 2026-11-27 | — | DUPLICATE_REFERENCE | Copies of Gold Bot `tools/scalp/*` docs (byte-identical, or with a source header) and of the ZIP contents |
| `EA_NATIVE_ACCEPTANCE.md` | 2026-11-26 | `1ff95697c0430ef1` | REQUIRES_REDACTION (1 P-LAN) | Attempt at native (layer M) acceptance of the Strategy EA |

**Earlier EA acceptance packages** (`work/`, 2026-11-26):

| Package | SHA-256 | Class | Note |
|---|---|---|---|
| `TECHI-EA-Windows-Acceptance.zip` | `9ba4dc2caf245e223d4007fb3920cbb7fb79d3f4a7d7bf0797d4f8504055e56e` | **RESTRICTED_LOCAL** | Contains 2 key-named entries (entry names checked, contents not opened) |
| `TECHI-EA-Windows-Acceptance-R2.zip` | `b75f85a87df348455fca7cb685765cdb3aff1bb533ff12aac5136b1bd8b2d618` | **RESTRICTED_LOCAL** | Same (2 key-named entries) |
| `TECHI-EA-Windows-Acceptance-R3.zip` | `ac5af3209ddad055dd1e2c158ff24a6575ead798458350d807655ea60eb4d687` | **RESTRICTED_LOCAL** | Same |
| `TECHI-EA-Windows-Acceptance-R4.zip` | `47e8f6afaaa9ac5467d9005658729cbab2699381e14b264a6ee910abe7ed38d0` | **RESTRICTED_LOCAL** | Same |
| `TECHI-EA-Windows-LivePaper.zip` | `70d39ce3f75946be8a0fd3a25d07f7279633c651d9a82f637fb4c63ff7a7bb92` | HISTORICAL_ARCHIVE | Live PAPER package. 0 key-named entries. Equals `~/Downloads/` |

These are probably the "acceptance ZIPs containing keys" that Stage 2 excluded from the HDD. The match is NOT VERIFIED, because the Stage 2 manifest is on the HDD, which is not to be touched.

## 6. Deployments and releases (`work/reports/`, `work/v0350rc1*/`)

**Production now runs v03.5.0:**
- api: deployed commit `52ebfc2`, image `d615606b`;
- gateway: deployed commit `f397d0b`, image `b455c49a`;
- schema head: `0017_scheduler_context`.

The full release table is owned by Agent 1 (`docs/RELEASE_STATUS.md`). This section only says where the evidence is.

| Release | Evidence (under `work/`) | SHA-256 (16) | Class | What it proves |
|---|---|---|---|---|
| v03.4 | `reports/V034_RELEASE_READINESS.md`, `reports/V034_PRODUCTION_DEPLOYMENT_REPORT.md` | `81ac68b601c09943`, `d79b58ced09cd2e9` | HISTORICAL_ARCHIVE | Readiness GO "after operator approval"; then deployed |
| v03.4.1 | `reports/V0341_HOTFIX_READINESS_REPORT.md`, `reports/V0341_PRODUCTION_DEPLOYMENT_REPORT.md` | `e51d5f33cc70477f`, `bdda62d01ec7ed60` | HISTORICAL_ARCHIVE | Deployed |
| v03.4.2 | `reports/V0342_PRODUCTION_DEPLOYMENT_REPORT.md` | `01a879d283236cee` | HISTORICAL_ARCHIVE | Deployed |
| v03.4.3 | `reports/V0343_PRODUCTION_DEPLOYMENT_REPORT.md` | `316de72a507e9bbf` | RESTRICTED_LOCAL (P-LAN) | Deployed. Row-56 attestation was a separate step |
| v03.4.4 | `reports/V0344_PRODUCTION_DEPLOYMENT_REPORT.md` | `9e76e17dec341422` | HISTORICAL_ARCHIVE | Deployed |
| v03.4.5 | `reports/V0345_INDEPENDENT_RELEASE_AUDIT.md` | `ee3b27e611a4d2dc` | HISTORICAL_ARCHIVE | Independent audit: **NO-GO** for v03.4.5, which led to v03.4.6 |
| v03.4.6 | `reports/PRODUCTION_DEPLOYMENT_REPORT.md`, `reports/PRODUCTION_STABILITY_REPORT.md` | `faeb61d3d7ae46cb`, `854c1acf16c17872` | HISTORICAL_ARCHIVE | Deployed on the first attempt; STABLE |
| v03.4.7 | `reports/V0347_RELEASE_READINESS_REPORT.md`, `V0347_FINAL_RELEASE_AUDIT.md`, `V0347_PRODUCTION_DEPLOYMENT_REPORT.md`, `V0347_PRODUCTION_STABILITY_REPORT.md` | `a0c0e79a893bd714`, `31d13e2459494da4`, `8c234869fdacb7d7`, `514a3603c0f9d7bc` | HISTORICAL_ARCHIVE | Deployed (attempt 1 of 2); STABLE. Base-image exception **APPROVED** by the operator 2026-11-25 (`BASE_IMAGE_POLICY_EXCEPTION_2026-11-25.md`, `817be3cc4723e3ef`) |
| v03.4.8 (api) | `reports/V0348_RELEASE_CANDIDATE_AUDIT.md`, `V0348_PRODUCTION_DEPLOYMENT_REPORT.md`, `V0348_PRODUCTION_STABILITY_REPORT.md` | `cfbb99077d4cb9eb`, `357476a64cadc06a`, `ed6d17813b831f1a` | deployment report RESTRICTED_LOCAL (P-RDT, P-RMM); others HISTORICAL_ARCHIVE | Deployed; STABLE |
| v03.4.8 (gateway) | `reports/MT5_GATEWAY_RELEASE_AUDIT.md` | `4e7001bf3885f196` | HISTORICAL_ARCHIVE | Gateway release audit |
| v03.4.9 | `reports/V0349_PREMIUM_RELEASE_AND_CAMPAIGN4_PREVIEW.md` (RC: "NOT deployed" at writing), `reports/OPERATIONAL_PROGRESS_REPORT.md` line 12 ("Deployed 22:22 UTC") | `0eb6f21a4bb1c70b`, `6f6569694b0ed887` | HISTORICAL_ARCHIVE | Deployed (per the progress report) |
| v03.4.10 | `reports/V03410_GENERATOR5_RELEASE.md`; `OPERATIONAL_PROGRESS_REPORT.md` line 148; `CAMPAIGN_4_COMPLETION_REPORT.md` line 3 | `0ef33877ee8daca2` | HISTORICAL_ARCHIVE | Deployed 23:39:45 UTC |
| v03.4.11 | `reports/CAMPAIGN_5_COMPLETION_REPORT.md` line 3 (production v03.4.11, `5d909d71…`, c1c201a) | `a0790c9a2a891265` | HISTORICAL_ARCHIVE | Was in production on 2026-11-26. Now the rollback target (image 5d909d71, schema 0013). There is no dedicated deployment report |
| v03.5.0 api | `v0350rc1-final/DEPLOY_v0350rc1-final.md` and its scripts (bundle on 52ebfc2) | `60ca07df51da814d` | **RESTRICTED_LOCAL** | The deploy procedure that ran |
| v03.5.0 api (superseded RC) | `v0350rc1/DEPLOY_v0350rc1.md` (bundle on f397d0b) | `7d42164e5390d930` | **RESTRICTED_LOCAL** | Superseded by `-final` |
| v03.5.0 gateway and EA acceptance | `reports/V0350_GATEWAY_AND_EA_ACCEPTANCE_REPORT.md` | `b64605edd50c8754` | **RESTRICTED_LOCAL** | api `d615606b` STABLE (30 min monitored). Gateway `f397d0b` deployed. Stops at the production EA installation gate |
| v03.5.0 overnight | `reports/OVERNIGHT_INTEGRATED_AUTONOMOUS_TRADING_REPORT.md` | `6f57c922f0a6d24c` | **RESTRICTED_LOCAL** | Overnight integrated session report |
| v03.5.0 EA build | `v0350rc1-ea/README.md` | `5f1bd3d4f62ae0c0` | HISTORICAL_ARCHIVE | Strategy EA v1 build (0 errors, 0 warnings) |
| v03.5.1 RC | `techi/v0351-release` @ `1a21bd9` (in Git) | — | — | **Not built, not deployed** (brief §2; A0 doc 10) |

**Other release-history reports** (`reports/`, about 60 files): regression, security, migration, localization, dashboard and AI-scheduler reports. They are HISTORICAL_ARCHIVE except:
- RESTRICTED_LOCAL: `AI_SCHEDULER_OPERATIONAL_AUDIT.md`, `AI_SCHEDULER_QUOTA_AND_RELIABILITY_REPORT.md`, `MT5_ACCOUNT_ISOLATION_AUDIT.md`, `UPDATED_PROJECT_STATE.md`, `AUTONOMOUS_ENGINEERING_JOURNAL.md`, `overnight/AQ_SCHEDULER.md`, `v0346_dashboard_screenshots_production/README.md`;
- REQUIRES_REDACTION: `MT5_B_INTEGRATION_AND_ROLLBACK_PLAN.md`, `MT5_B_ISOLATED_INSTALLER_TEST_REPORT.md`, `MT5_GATEWAY_REGRESSION_REPORT.md`.

The per-file list is in `DOCUMENT_CLASSIFICATION.tsv`.

## 7. Campaign and research evidence

| Item | Path (under `work/`) | SHA-256 (16) | Class | What it proves |
|---|---|---|---|---|
| First official offline backtest (SF-XAU-M5-MOM-001 v0.3.1) | `reports/trial_v031_IC_001_REPORT.md` | `a31b5c67bed0f0da` | HISTORICAL_ARCHIVE | FAIL: all 6 gate runs fail G1–G4 |
| Campaign-1 | `reports/FIRST_AI_CAMPAIGN_BACKTEST_REPORT.md`, `CAMPAIGN_1_PRODUCTION_REGISTRATION_REPORT.md`, `CAMPAIGN_1_RESEARCH_CONCLUSIONS.md`, `campaign_1_results/tables.md` | `f4de600635510aae`, `41089fb006ec6efe`, `142bc9d405095aab`, `97b864e9dbe3de1c` | HISTORICAL_ARCHIVE | NO QUALIFIED CANDIDATES (4 × FAIL), registered under operator authorization 2026-11-24 |
| Campaign-2 | `reports/CAMPAIGN_2_PREFLIGHT_REPORT.md`, `CAMPAIGN_2_COMPLETION_REPORT.md`, `CAMPAIGN_2_C02_03_DEEP_ANALYSIS.md`, `CAMPAIGN_1_VS_CAMPAIGN_2_COMPARISON.md` | `6ff1fb19cedafec0`, `25b22d4a978cd233`, `e17fe63c855d109b`, `e60d77242ee4fe24` | HISTORICAL_ARCHIVE | C02-03 registered FAIL (G2, G3, G4) |
| Campaign-3 (M15) | `reports/CAMPAIGN_3_READINESS_REPORT.md`, `CAMPAIGN_3_PREFLIGHT_FINAL_REPORT.md`, `CAMPAIGN_3_FINAL_READINESS_REPORT.md`, `CAMPAIGN_3_PROPOSED_RUNBOOK.md` | `19da6acfb4358e71`, `588eb2b9797c0c54`, `a5604cb93cd70e0a`, `0fa05136052b8320` | HISTORICAL_ARCHIVE | Preflight and readiness only. Runbook "PROPOSAL, NOT EXECUTED" |
| Campaign-4 | `reports/CAMPAIGN_4_COMPLETION_REPORT.md` | `ab4a26605cf98aab` | HISTORICAL_ARCHIVE | Completed on production v03.4.10 |
| Campaign-5 | `reports/CAMPAIGN_5_COMPLETION_REPORT.md` | `a0790c9a2a891265` | HISTORICAL_ARCHIVE | Completed on v03.4.11. No qualified candidate *(memory: "Campaign-5 done (no qualified), N 270"; A0 doc 05 confirms 0 PASS)* |
| Research integrity | `reports/D1_RESEARCH_INTEGRITY_REVIEW.md`, `EVIDENCE_CHAIN_RECOVERY_REPORT.md` | `b1f12632f460ff02`, `e79a78e459913452` | HISTORICAL_ARCHIVE | Hash-only exposure finding; evidence-chain row 56 repair |
| Campaign working dirs | `campaigns/`, `campaign3-*`, `campaign4-*`, `campaign5-*`, `mtf-research/`, `proposals/` | — | REQUIRES_OPERATOR_DECISION | Scripts, JSON snapshots and requests. **Not opened for market data.** May touch the hold-out boundary (OD-06 / C-02). Keep local |
| Market-data files | 6 CSV files outside Git (`research/` 2, `v0350-ea-accept/` 3, `v0344/` 1) and `work/ic-evidence/` | — | **RESTRICTED_LOCAL** | Not opened (hold-out protection) |
| Crypto research | `research/backtest/crypto_backtest.md`; `research/reports/` and `research/research_notes/` (5 md) | see TSV | SAFE_FOR_PRIVATE_GIT | Crypto D1 backtest (G1 PASS, G2 FAIL on hold-out) and literature notes |

## 8. Backups, packages and builds

| Item | Path | Size / count | Class | What it proves |
|---|---|---|---|---|
| Stage 2 HDD backup | the external HDD (`PRE_CHANGES_20261128T115158Z`) | 10.95 GB (brief §2) | RESTRICTED_LOCAL (do not touch) | Off-Mac copy, **not encrypted**. Read-back possibly cache-served. CONDITIONAL PASS |
| Stage 3 private Git sync | GitHub (both repos private) | 31 AQ + 7 Gold Bot branches pushed | — | 38/38 and 25/25 local branches equal remote at the end of Stage 3. 0 unpushed (brief §2) |
| Encrypted repo bundles (2026-11-25) | `work/backups/techi-repo-*.bundle.enc` (9), `techi-worktree-changes-*.enc` (7), `SHA256SUMS-*` (4) | 16 + 4 files | RESTRICTED_LOCAL | Pre-sync encrypted snapshots. Superseded by Stage 2 and Stage 3. Where the decryption key is kept is NOT VERIFIED (A0 NOT VERIFIED list) |
| api / gateway image tarballs | `work/<release>/techi-api-<commit12>-linux-amd64.tar`, `work/mt5gw-v0348/techi-mt5-…tar` | 75 files, about 9.1 GB | HISTORICAL_ARCHIVE | Built images per release, including the `rel/` copies. They are rollback inputs. Rebuild determinism NOT VERIFIED |
| Source archives | `work/<release>/techi-src-*.tar.gz` | 51 | HISTORICAL_ARCHIVE | Release source snapshots. The commits are now on GitHub (Stage 3) |
| Release `SHA256SUMS` | `work/<release>/SHA256SUMS` | per release | HISTORICAL_ARCHIVE | Bundle checksums |
| EX5 binaries | `work/v0350-ea-accept/**`, `work/v0350-ea-install/`, `work/v0350rc1-ea/`, `work/reports/overnight/ea_lab/` | 66 | HISTORICAL_ARCHIVE | Compiled EAs. The live PAPER EX5 is `446aa496…` (R6 review §9). One `…INVALID.ex5` file is a known-bad build |
| Production audit dumps | `work/audits/*/audit_dump.json` (5), `*pseudo_audit_dump*.json` (3), `*server_dump*.txt` (5) | 13 | **RESTRICTED_LOCAL** | Production DB content. **Not opened** |
| Review packages | `work/audits/*/final/gpt_review_package*/` (189 files), `gpt_review_package*.zip` (4) | 193 | **RESTRICTED_LOCAL** | External-review packages built from the dumps. **Not opened** |
| Screenshots | `work/reports/*screenshots*/`, `reports/overnight/`, `reports/v0350_acceptance/` | 576 PNG | RESTRICTED_LOCAL (production sets) / HISTORICAL_ARCHIVE (isolated-copy sets) | UI evidence. Production screenshots may show production data; not inspected |
| Tool binaries | `work/gitleaks/`, `work/mt5-p1/grype/` | 2 tarballs | DUPLICATE_REFERENCE | Downloaded third-party tools (public) |

## 9. Contradictions and integrity notes found by Agent 6

| Id | Finding | Evidence | Effect |
|---|---|---|---|
| X-1 | `R6_FINAL_INDEPENDENT_QA_REPORT.md` verifies an R6.4 ZIP with SHA-256 `1850858a…1102415` (B-26; source `f17a612` / `1259fd4`). `R6_FINAL_ACCEPTANCE_REVIEW.md` §8 and the delivered ZIP are `2e2bddbf…943e` (`source_rev` `dc32283`) | QA report lines 20, 168; review line 151; `shasum` of both copies | QA did not hash the delivered R6.4 ZIP. Equivalence of contents is NOT VERIFIED. Possibly related to A0 C-11 / M-08 |
| X-2 | In-repo docs reference `work/specs/TECHI_EA_PROTOCOL_V1.md`, a file outside Git. The spec is "binding" for both repos | AQ `CLAUDE.md:474`, `docs/PROJECT_STATE.md:48` (v0351); `specs/TECHI_EA_PROTOCOL_V1.md` is not a blob on any AQ or Gold Bot branch tip | The binding protocol spec exists only on the Mac (and the HDD). Commit it (SAFE_FOR_PRIVATE_GIT) |
| X-3 | The committed ADR-0016 and ADR-0017 (and H2/H3 docs) describe Proxmox and a separate MT5 VM. Production is one Ubuntu VM on Hyper-V. The correction exists only as the uncommitted Revision 2 drafts | Brief §2; A0 doc 11; `UNCOMMITTED_WORK_REGISTER.md` items 1–11 | Until the docs branch lands, Git contradicts the AS-IS. ADR-0017 stays Proposed, so ADR-0014 (Accepted, cloud) is formally still the accepted site ADR |
| X-4 | Gold Bot `docs/PHASE_STATUS.md` (last commit 2026-11-26, body "Updated … 2026-11-09") says Phase 1 is FAIL/incomplete and demo is "not authorized". The R5 DEMO smoke ran on 2026-11-26 | Gold Bot `r64` `docs/PHASE_STATUS.md`; R5 final review §1 | Stale status doc (Agent 5) |
| X-5 | Stage 1 counted "about 496" code files outside Git. Agent 6 counts 738 (404 unique) with its extension set | `UNCOMMITTED_WORK_REGISTER.md` §8 | Counting basis only. No file missing |
| X-6 | `techi/v0351-release` already ignores `*.tsbuildinfo` (since `1b11b03`); `techi/binance-3-4` does not | `.gitignore` on both branches | The brief's "propose a `.gitignore`" applies only to the binance line |

## 10. Phase A closure evidence (added 2026-12-11; local paths, not in Git)

| Evidence | SHA-256 | Location | What it proves |
|---|---|---|---|
| H8 Rev3 final evidence ZIP (A1–A11, provenance) | `b486ecfab0a25f970e99f7557cb921b60ec044eb093b6567875993e27ab83766` | `~/TECHI-Dev/tasks/h8-native-acceptance-package/evidence/` | accepted (functional, 2026-12-11) |
| H8 attempt ZIPs 1–5 (FAIL / BLOCKED / interrupted, kept) | `EVIDENCE_ZIPS.sha256` in the same folder | same | history of the acceptance |
| H8 EX5 allow-list review package | patch `57d6cc36bfc07462804a096e8ffb4b00f610293c3c8c6ee6d5f9b7a563a742df` | `~/TECHI-Dev/tasks/h8-final-acceptance-20261211/ex5-allowlist-review/` | applied unchanged in `76183ba` |
| R6.4.3 Phase A evidence (read-only collector) | `a5193167728aae5ab847082a60af143ada9b769020715beed5308d634b1795f6` | `~/TECHI-Dev/tasks/goldbot-r643/evidence/` (+ `R643_PHASE_A_EVIDENCE_REVIEW.md`) | accepted with documented limitations (2026-12-11) |
| R6.4.3 W14 collector ZIP (inside the above) | `E19BCA629F66C3218B16654C44CEC10D6D16BB8DF1CB24386661BCCF7AFC8746` | same | W14 PASS |
| R6.4.3 rev3 package | `0ed830fc25793d65cd989e6dc45dcc616d991a17039536a54ed5bcffad9f26ef` | `~/TECHI-Dev/tasks/goldbot-r643/a1r3/` | the accepted package |

