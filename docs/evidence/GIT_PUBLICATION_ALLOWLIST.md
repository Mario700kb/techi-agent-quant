# Git Publication Allowlist

- **Phase:** A2a.1 Stage 4 (documentation recovery), Agent 6.
- **Date:** 2026-11-28.
- **Target path:** `docs/evidence/GIT_PUBLICATION_ALLOWLIST.md`.
- **Status:** proposal. Nothing is committed by Stage 4 agents. The Lead commits after integration and **only with the operator's approval**.

**Context:**
- Both repositories are private now.
- Agent Quant history was public at least until 2026-11-16; when it became private is NOT VERIFIED (A0 C-03).
- Anything committed must therefore meet the safe-detail rule:
  - no IP addresses, ports, host user names, secret file paths, token locations or full account logins;
  - no remote-access, RMM or sudo credential detail;
  - no production DB content.
- Raw audit reports are not published.
- **Security detail level (operator decision S4-D2, APPROVED 2026-11-28, A2a.1 Stage 5 brief §1):** a vulnerability is
  published only as finding id, severity, status, remediation owner and a safe local evidence reference. Generic
  categories ("remote access", "host privileges", "database role") are allowed; product names of remote-access or
  remote-management tools, privilege configuration, relay, token-storage and bypass descriptions are not. Detail stays in
  the restricted A0 evidence and in `work/a2a1-stage5/agent-01-docs/RESTRICTED_LOCAL_SECURITY_DETAIL.md` (local only).

## 0. Final commit scope (A2a.1 Stage 5)

- **Approval:** S4-D1 APPROVED: the Lead commits and pushes after targeted QA; agents never commit or push.
- **Agent Quant:** branch `techi/docs` (worktree `work/a2a1-stage4/wt-aq-docs`) on `techi/v0351-release` @ `1a21bd9`.
  24 paths: modified `AGENTS.md`, `CLAUDE.md`, `README.md` (line 38 only), `docs/PROJECT_STATE.md`,
  `docs/phase-3/DECISIONS.md` (append only), `docs/roadmap/README.md`; new (18): the other 17 deliverables of §1.1
  (item 17 at `docs/evidence/DOCUMENTATION_INDEX.md`), plus `docs/roadmap/archive/README-upstream-plan-2026-11-03.md`
  (item 31, archive of the old `docs/roadmap/README.md` only). The §1.1 proposal name `techi/docs-a2a1-stage4` was not used.
- **Gold Bot:** branch `techi/docs` (worktree `work/a2a1-stage4/wt-goldbot-docs`) on `techi/ea-proscalp-r6.4` @
  `dc32283`. 7 paths: new `docs/GOLD_BOT_{PROJECT_STATE,ROADMAP,PENDING,INTEGRATION}.md`; modified (pointer lines only,
  history unchanged) `README.md`, `docs/PHASE_STATUS.md`, `docs/ROADMAP.md`. Gold Bot `AGENTS.md` and
  `config/phase.json` are **not** edited (no owner decision); `GOLD_BOT_PROJECT_STATE.md` §7 flags them.
- **Not applied (deferred):** §1.2 items 24–30 and the `01-audit.md` … `05-ux-and-branding.md` part of item 31; §1.3
  (S4-D3, prepared separately); §1.4; Gold Bot G5 banners other than `PHASE_STATUS.md` and `ROADMAP.md`.

## 1. Agent Quant: the docs commit

- **Branch:** a new docs branch based on `techi/v0351-release` @ `1a21bd9`. Final name: `techi/docs` (§0).
- **Do not base it on** `techi/binance-3-4`, the main checkout.
- **Note:** `techi/v0351-release` carries the undeployed v03.5.1 RC (Part A `274f05c`, Part B `d06a66b`). The docs commit adds documentation only. It must not be read as a release of that code.

### 1.1 Stage 4 deliverables (new or replaced files)

| # | Path in repo | Source (`work/a2a1-stage4/…`) | Owner | Kind |
|---|---|---|---|---|
| 1 | `docs/PROJECT_STATE.md` | `agent-01-state/PROJECT_STATE.md` | Agent 1 | replace |
| 2 | `CHANGELOG.md` | `agent-01-state/CHANGELOG.md` | Agent 1 | new |
| 3 | `docs/RELEASE_STATUS.md` | `agent-01-state/RELEASE_STATUS.md` | Agent 1 | new |
| 4 | `docs/roadmap/README.md` | `agent-02-roadmap/ROADMAP.md` | Agent 2 | replace (after item 31) |
| 5 | `docs/PENDING.md` | `agent-02-roadmap/PENDING.md` | Agent 2 | new |
| 6 | `docs/roadmap/PHASE_REGISTRY.json` | `agent-02-roadmap/PHASE_REGISTRY.json` | Agent 2 | new |
| 7 | `docs/roadmap/CRITICAL_PATH.md` | `agent-02-roadmap/CRITICAL_PATH.md` | Agent 2 | new |
| 8 | `docs/architecture/AS_IS_ARCHITECTURE.md` | `agent-03-architecture/AS_IS_ARCHITECTURE.md` | Agent 3 | new |
| 9 | `docs/architecture/TO_BE_ARCHITECTURE.md` | `agent-03-architecture/TO_BE_ARCHITECTURE.md` | Agent 3 | new |
| 10 | `docs/architecture/INTEGRATION_MAP.md` | `agent-03-architecture/INTEGRATION_MAP.md` | Agent 3 | new |
| 11 | `docs/architecture/WINDOWS_RESEARCH_LAB.md` | `agent-03-architecture/WINDOWS_RESEARCH_LAB.md` | Agent 3 | new |
| 12 | `docs/phase-3/DECISIONS.md` | `agent-04-governance/DECISIONS.md` | Agent 4 | modify (append only; the D-01..D-60 text stays byte-identical) |
| 13 | `docs/SECURITY_AND_RISK.md` | `agent-04-governance/SECURITY_AND_RISK.md` | Agent 4 | new |
| 14 | `docs/GOVERNANCE.md` | `agent-04-governance/GOVERNANCE.md` | Agent 4 | new |
| 15 | `AGENTS.md` | `agent-04-governance/AGENTS.md` | Agent 4 | replace |
| 16 | `CLAUDE.md` | `agent-04-governance/CLAUDE.md` | Agent 4 | replace |
| 17 | `docs/evidence/DOCUMENTATION_INDEX.md` (or `docs/README.md`) | `agent-06-evidence/DOCUMENTATION_INDEX.md` | Agent 6 | new |
| 18 | `docs/evidence/DOCUMENTATION_MIGRATION_MAP.md` | `agent-06-evidence/DOCUMENTATION_MIGRATION_MAP.md` | Agent 6 | new |
| 19 | `docs/evidence/EVIDENCE_REGISTER.md` | `agent-06-evidence/EVIDENCE_REGISTER.md` | Agent 6 | new |
| 20 | `docs/evidence/UNCOMMITTED_WORK_REGISTER.md` | `agent-06-evidence/UNCOMMITTED_WORK_REGISTER.md` | Agent 6 | new |
| 21 | `docs/evidence/GIT_PUBLICATION_ALLOWLIST.md` | `agent-06-evidence/GIT_PUBLICATION_ALLOWLIST.md` | Agent 6 | new |
| 22 | `docs/evidence/DOCUMENT_CLASSIFICATION.tsv` | `agent-06-evidence/DOCUMENT_CLASSIFICATION.tsv` | Agent 6 | new (supporting table) |

### 1.2 Migration-map edits (optional; only if the Lead applies the map in the same commit)

| # | Path | Change |
|---|---|---|
| 23 | `README.md` | pointer to the index; phase header corrected |
| 24 | `PROGRESS.md` | supersede banner |
| 25 | `OPERATIONS.md` | supersede banner |
| 26 | `deploy/README.md` | supersede banner |
| 27 | `docs/phase-3/SECURITY_AND_RISK.md` | supersede banner |
| 28 | `docs/phase-3/IMPLEMENTATION_PLAN.md`, `ARCHITECTURE.md`, `DOCKER_TOPOLOGY.md`, `CLOUD_ARCHITECTURE.md`, `CLOUD_OPERATIONS.md`, `CLOUD_SECURITY.md`, `CLOUD_DATABASE_MIGRATION.md`, `CLOUD_AI_RUNTIME.md`, `CLOUD_TEST_MATRIX.md`, `LINODE_DEPLOYMENT_DESIGN.md` | supersede banner |
| 29 | `docs/architecture/phase1.md`, `phase2.md` | supersede banner |
| 30 | `docs/operations/mac-windows-network.md`, `windows-mt5-demo.md`, `phase-3-2a-windows-prerequisites.md` | supersede banner |
| 31 | `docs/roadmap/README.md` → `docs/roadmap/archive/README-upstream-plan-2026-11-03.md`; `docs/roadmap/01-audit.md` … `05-ux-and-branding.md` → `docs/roadmap/archive/` | `git mv` plus banner, **before** item 4 |

A banner adds lines only. Every other line of the file stays the same.

### 1.3 The 16 uncommitted docs (only if the operator agrees)

Source: the AQ main checkout. Details are in [UNCOMMITTED_WORK_REGISTER.md](UNCOMMITTED_WORK_REGISTER.md).

| # | Path | Kind | Condition |
|---|---|---|---|
| 32 | `docs/adr/0016-mt5-wine-demo-gateway.md` | modify | apply as is; status stays Proposed |
| 33 | `docs/adr/0017-on-premises-deployment.md` | modify | apply as is; status stays Proposed |
| 34 | `docs/adr/README.md` | modify | **manual merge** (register §3) |
| 35 | `docs/phase-3/H2_FINAL_REVIEW.md` | modify | apply as is |
| 36 | `docs/phase-3/H2_MT5_WINE_DESIGN.md` | modify | apply as is |
| 37 | `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | modify | apply as is; D-56..D-58 Rev. 2 stay drafts |
| 38 | `docs/phase-3/H3_B_REVIEW.md` | modify | apply as is |
| 39 | `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md` | modify | apply as is |
| 40 | `docs/phase-3/H3_C_REVIEW.md` | modify | apply as is |
| 41 | `docs/phase-3/MT5_CLOUD_OPTIONS.md` | modify | apply as is (the 5 P-IP hits are generic and already committed) |
| 42 | `docs/phase-3/PHASE_3_REVISED_ROADMAP.md` | modify | apply, then the item 28-style banner |
| 43 | `docs/adr/0021-automated-demo-execution.md` | new | status stays Proposed |
| 44 | `docs/phase-3/G7_REMEDIATION_REVIEW.md` | new | — |
| 45 | `docs/phase-3/H3_D_POSTPUSH_REPORT.md` | new | — |
| 46 | `docs/phase-3/TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT.md` | new | **after the port and IPv4 redaction review** (register §5) |
| 47 | `docs/phase-3/TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md` | new | **after the redaction review** (register §5) |

**Never in this commit:**
- `dashboard/tsconfig.tsbuildinfo`: already ignored on v0351 by `*.tsbuildinfo`.
- `work/ic2b-compat-wt/packages/maq-api/tests/test_factory_compat.py`: it gets its own branch later.
- Any code change.

### 1.4 Candidates for a later, separate commit (SAFE_FOR_PRIVATE_GIT; not in this commit)

These 9 documents are on the operator's list for later:
- `work/specs/TECHI_EA_PROTOCOL_V1.md` → `docs/specs/`;
- `work/specs/TECHI_UI_STANDARD.md` → `docs/specs/`;
- `work/reports/ALBANIAN_ENGLISH_TERMINOLOGY_GLOSSARY.md` → `docs/ui/`;
- the 6 `work/research/` documents → `docs/research/crypto/`.

They need their own commit, and the §5 checks apply to it too.

## 2. Gold Bot: the docs commit

- **Branch:** `techi/docs` on `techi/ea-proscalp-r6.4` @ `dc32283` (§0).
- **Remote:** the Gold Bot origin is still SSH and fails with `publickey`. Stage 3 pushed over HTTPS through `gh` (brief §2).

| # | Path in repo | Source | Kind |
|---|---|---|---|
| G1 | `docs/GOLD_BOT_PROJECT_STATE.md` | `agent-05-goldbot/GOLD_BOT_PROJECT_STATE.md` | new |
| G2 | `docs/GOLD_BOT_ROADMAP.md` | `agent-05-goldbot/GOLD_BOT_ROADMAP.md` | new |
| G3 | `docs/GOLD_BOT_PENDING.md` | `agent-05-goldbot/GOLD_BOT_PENDING.md` | new |
| G4 | `docs/GOLD_BOT_INTEGRATION.md` | `agent-05-goldbot/GOLD_BOT_INTEGRATION.md` | new |
| G5 | `docs/PHASE_STATUS.md`, `docs/ROADMAP.md` | Stage 5 | one-line "superseded for current state" banner (applied) |
| G6 | `README.md` | Stage 5 | short "Current documentation" pointer section near the top (applied; Phase 0 text unchanged) |
| G7 (optional, deferred) | `docs/CLOUD_ARCHITECTURE.md`, `docs/WINDOWS_MT5_RUNBOOK.md`, `docs/WINDOWS_MT5_CHECKLIST.md`, `docs/WINDOWS_REQUIREMENTS.md` | Lead | supersede banner only |

The EA acceptance evidence (R5, R6, W8 reports) is **not** in this commit. It is REQUIRES_OPERATOR_DECISION ([DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md) §3).

## 3. Denylist (never commit, in either repo)

**By glob:**

| Glob | Why |
|---|---|
| `work/**` | Nothing is committed from `work/` by path. §1.4 candidates are copied to new paths in a separate commit |
| `**/.env`, `**/*.env`, `**/.env.*` (except `.env.example`) | Secret-bearing environment files |
| `**/*inject*.sh` | A credential-injection helper exists outside Git |
| `**/*.key`, `**/*.pem`, `**/*.p12`, `**/key_hex*`, `**/*kek*` (except source code already in Git) | Key material |
| `**/audit_dump*.json`, `**/*pseudo_audit_dump*`, `**/*server_dump*` | Production DB dumps |
| `**/gpt_review_package*`, `**/gpt_review_package*.zip` | Review packages built from the dumps |
| `**/*.enc`, `**/*.bundle` | Encrypted backups and git bundles |
| `**/*.tar`, `**/*.tar.gz`, `**/*.zip`, `**/*.ex5` | Images, archives, packages and binaries; they are tracked by hash in the register |
| `**/*.tsbuildinfo` | Build artefact |
| `**/LOCAL_ONLY_*` | Agent 6's local pattern file |
| `**/*.png` under any `*production*` folder | Production screenshots |

**By document** (RESTRICTED_LOCAL; the full list is in `DOCUMENT_CLASSIFICATION.tsv`, class column):
- `work/a0-full-system-audit/07_SECURITY_RISK_AND_GOVERNANCE_AUDIT.md`, `09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md`, `TECHI_A0_ARCHITECTURE_AUDIT_ROADMAP_OFFLINE.html`, `artifact/index.html`, `TECHI_A0_ARCHITECTURE_AUDIT_ROADMAP.pdf`;
- every other A0 doc and JSON file **as raw files** (REQUIRES_REDACTION / REQUIRES_OPERATOR_DECISION). Their content enters Git only through the Stage 4 consolidations;
- `work/v0350rc1/DEPLOY_v0350rc1.md`, `work/v0350rc1-final/DEPLOY_v0350rc1-final.md`, and every release folder's update, rollback, preflight and postcheck script;
- the 11 RESTRICTED_LOCAL reports in `work/reports/` (TSV);
- all `work/audits/**` documents;
- `work/bundle-tools/**` until the host literal is parameterised (operator decision);
- the MT5 PoC P2 scripts (one contains a full DEMO login);
- the EA enable script in `work/v0350-ea-install/`;
- `work/TECHI-EA-Windows-Acceptance*.zip` (key-named entries);
- the Windows log ZIPs under `work/v0350-ea-accept/r5/evidence_windows/`;
- all market-data files: `work/ic-evidence/**`, and CSV files outside Git;
- Gold Bot test fixtures holding the two 8-digit numbers ending in 361 (Stage 3 open item; NOT VERIFIED whether they are real logins). They are already in Git and are not part of the docs commit. **Do not quote them in any doc.**

## 4. Pattern set (ids only; the literal patterns are in a local-only file)

The literal regular expressions are in `work/a2a1-stage4/agent-06-evidence/LOCAL_ONLY_PRECOMMIT_PATTERNS.txt`. That file is on the denylist, because two of its patterns are infrastructure prefixes.

| Id | Detects | Allowed hits in a docs commit |
|---|---|---|
| P-IP | any IPv4 address | loopback and the unspecified address only. Exception: the 5 generic addresses already committed in `docs/phase-3/MT5_CLOUD_OPTIONS.md` |
| P-LAN | the on-prem LAN prefix | 0 |
| P-CLOUD | the former cloud VM prefix | 0 |
| P-RDT | the remote-desktop tool name | 0. Refer to A0 M-04 instead |
| P-SUDO | the passwordless-sudo keyword | 0, except a sentence stating it is **not** used (register item 17) |
| P-RMM | the RMM agent's service unit | 0. Refer to A0 M-05 |
| P-UH | `user@<IPv4>` | 0 |
| P-LOGIN | 7–10 digits near "login" or "account" | 0 after manual review (hashes give false positives) |
| P-KEY | PEM private-key header | 0 |
| P-DBURL | a DB URL with inline credentials | 0 |
| GL | `gitleaks` findings | 0 |

## 5. Pre-commit checks (run by the Lead on the staged tree; all must pass)

```sh
# 0. Work in the docs-branch worktree. Never in the main checkout.
export GIT_OPTIONAL_LOCKS=0
P=~/Techi-Multi-Agent-Quant/work/a2a1-stage4/agent-06-evidence/LOCAL_ONLY_PRECOMMIT_PATTERNS.txt

# 1. The staged file list equals the allowlist (§1.1–§1.3) exactly.
git diff --cached --name-status | sort > /tmp/staged.txt     # compare by hand with §1

# 2. No denylisted path is staged (§3).
git diff --cached --name-only | grep -E '(^work/|\.env$|\.env\.|inject.*\.sh$|\.key$|\.pem$|dump|gpt_review_package|\.enc$|\.bundle$|\.tar$|\.tar\.gz$|\.zip$|\.ex5$|\.tsbuildinfo$|LOCAL_ONLY_)' && echo FAIL || echo OK

# 3. Secret scan of the staged changes, values redacted.
gitleaks git --pre-commit --staged --redact=100 --no-banner -v .   # expect: no leaks found

# 4. Pattern counts per staged text file. Counts only; never print matches.
for f in $(git diff --cached --name-only --diff-filter=AM); do
  n=$(grep -c -i -E -f "$P" "$f"); [ "$n" != 0 ] && echo "$f $n"; done
#    Every non-zero line must be an allowed hit from §4 (check with one pattern at a time).

# 5. No restricted local file is linked. Local evidence is plain text only.
git diff --cached -U0 | grep -E '\]\((\.\./)*work/|\]\(/Users/|\]\(~' && echo FAIL || echo OK

# 6. No absolute home paths or host user names.
git diff --cached -U0 | grep -E '^\+.*(/Users/|/home/)' && echo REVIEW || echo OK

# 7. Governance wording.
git diff --cached -U0 | grep -iE '^\+.*hold-?out[^|]*untouched' | grep -viE 'not untouched' && echo FAIL || echo OK
git diff --cached -U0 | grep -E '^\+.*\bAPPROVED\b'   # each hit needs a cited written approval

# 8. JSON validity.
python3 -I -m json.tool docs/roadmap/PHASE_REGISTRY.json > /dev/null && echo OK

# 9. Relative links resolve, e.g. with a small script that checks every ](path) target
#    in the staged .md files exists in the tree. Cross-repo references are plain text.
```

Do not push, merge or tag without a separate operator approval. Actions stay disabled by billing (brief §2), so no CI result can be expected.

## 6. Agent 6 self-check of its own deliverables (2026-11-28)

`gitleaks dir <file> --redact=100` and the §4 pattern set were run on each Agent 6 output. The results are recorded in the final report to the Lead. The one expected exception is `LOCAL_ONLY_PRECOMMIT_PATTERNS.txt`, which contains the patterns by design and is denylisted.
