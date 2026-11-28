# Uncommitted Work Register

- **Phase:** A2a.1 Stage 4 (documentation recovery), Agent 6.
- **Date:** 2026-11-28.
- **Target path:** `docs/evidence/UNCOMMITTED_WORK_REGISTER.md`.
- **Status:** register and proposal only. Nothing was committed, moved or changed. Every action below needs the operator's approval.

## 1. Method

- **Main checkout:** `GIT_OPTIONAL_LOCKS=0 git status --porcelain=v1` in the Agent Quant (AQ) main checkout. It is on `techi/binance-3-4` @ `81d12be`.
- **Test worktree:** the same command in `work/ic2b-compat-wt` (`techi/ic2b-compat` @ `606c23d`).
- **Size and hash:** `stat -f %z` gives the size. `shasum -a 256` gives the hash of the working-tree file on 2026-11-28.
- **Branch comparison:** `git diff --quiet HEAD techi/v0351-release -- <path>` compares the base of each file with `techi/v0351-release` @ `1a21bd9`.
- **Sensitivity:**
  - the pattern set P-* (see [GIT_PUBLICATION_ALLOWLIST.md](GIT_PUBLICATION_ALLOWLIST.md) §4), counts only;
  - `gitleaks dir <file> --redact=100`.
- **Result: 18 items**, the same as A2a.1 Stage 1 (Lead brief §2):
  - 11 modified docs;
  - 6 untracked items in the main checkout;
  - 1 modified test in `ic2b-compat-wt`.

## 2. The 18 items

Columns:
- **St:** M = modified (tracked), U = untracked.
- **Δ:** added/removed lines from `git diff --numstat`.
- **Base = v0351:** "yes" means the base blob on `techi/binance-3-4` equals the blob on `techi/v0351-release`, so the change applies there without conflict.
- **Scan:** P-* hit counts and the gitleaks count.

| # | Path (repo-relative) | St | Size (B) | SHA-256 | Δ | Base = v0351 | Scan | What it is | Preservation |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `docs/adr/0016-mt5-wine-demo-gateway.md` | M | 24072 | `cbff342915388d4f5ddddbf9ce76255c66bea16ec73d2bc3dc5d4dcf5d69b885` | +249/−6 | yes | 0 / 0 | ADR-0016 Revision 2 draft: MT5/Wine is containerized in the single on-prem Ubuntu VM. Status stays **Proposed** | docs branch, apply as is |
| 2 | `docs/adr/0017-on-premises-deployment.md` | M | 28558 | `b685df185fe08054e8720effeaf5c0778337e1c050f6986f614fb85cb22ef351` | +264/−4 | yes | 0 / 0 | ADR-0017 Revision 2 draft: one Ubuntu VM on a Hyper-V host replaces the Proxmox design. Status stays **Proposed** | docs branch, apply as is |
| 3 | `docs/adr/README.md` | M | 3465 | `161cec3b6a4c5636121933c1a14e14c473f8473a8e8f4971c291654fda7dc1a9` | +2/−2 | **no** | 0 / 0 | ADR index: rewords rows 0016 and 0017 for Revision 2 | docs branch, **manual merge** (§3) |
| 4 | `docs/phase-3/H2_FINAL_REVIEW.md` | M | 21240 | `2d40fafdcaa28ae417e5e4dcac6cd2aabdbd0239fd77276776ddb120d93fb8b2` | +6/−0 | yes | 0 / 0 | "Superseded in part (INFRA-03 Rev. 2)" banner | docs branch, apply as is |
| 5 | `docs/phase-3/H2_MT5_WINE_DESIGN.md` | M | 21469 | `4314d7499ac084844ea2aee2814bec541df025c88d72465c4f27c03d541694d4` | +8/−0 | yes | 0 / 0 | Banner: Rev. 2 reinstates Approach B, an `mt5` container in the application VM | docs branch, apply as is |
| 6 | `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | M | 28694 | `4f7c7484ec345ca4ac66e596d68c54a4a7b7b07a5e9550220c5907509d7bf11d` | +170/−0 | yes | 0 / 0 | New §8: D-56, D-57 and D-58 **Revision 2 drafts**, plus a traceability matrix | docs branch, apply as is. The drafts stay drafts (Agent 4 must not mark them approved) |
| 7 | `docs/phase-3/H3_B_REVIEW.md` | M | 17596 | `cb8a014f23df5a6b7a22e27bbf41e2cfb60f7864bbc4b4a67a923f06bda9c4b1` | +7/−0 | yes | 0 / 0 | Banner: answers to OD-H3-5 and OD-H3-6 recorded as Rev. 2 text | docs branch, apply as is |
| 8 | `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md` | M | 27029 | `33b635de0dbdb8cf10cd71a3eb103637dc3429a686a6580cdca381db93f4ce6e` | +10/−0 | yes | 0 / 0 | Banner: Proxmox, ZFS and bridges are superseded by the one Hyper-V VM | docs branch, apply as is |
| 9 | `docs/phase-3/H3_C_REVIEW.md` | M | 11341 | `270fc6e2a7a4b5a1b777e99e8c1113c94b4f59a265e812217394efbebda10b6d` | +7/−0 | yes | 0 / 0 | Banner: OD-H3-5 and OD-H3-6 answered | docs branch, apply as is |
| 10 | `docs/phase-3/MT5_CLOUD_OPTIONS.md` | M | 14656 | `6d5622a2dad669be410131c8d2fceaea7be599e8132a53263d2309645b6e7ace` | +6/−0 | yes | P-IP 5 / 0 | Banner: the Linode Wine PoC is replaced by an on-prem DEMO PoC | docs branch, apply as is. The 5 P-IP hits are generic 10/8 example addresses that are **already in the committed file** (same 5 in `HEAD`). The delta adds none |
| 11 | `docs/phase-3/PHASE_3_REVISED_ROADMAP.md` | M | 16046 | `b09b6a0a2b4ce9e73d45e6afd39cce54b0c31fd9f01374293ed5e2296cd49c29` | +7/−0 | yes | 0 / 0 | Banner: the production site is proposed as one Hyper-V VM; Linode is deferred | docs branch, apply as is. The file is then supersede-marked ([DOCUMENTATION_MIGRATION_MAP.md](DOCUMENTATION_MIGRATION_MAP.md)) |
| 12 | `dashboard/tsconfig.tsbuildinfo` | U | 16219 | `d5fe7ac5556f127d98426e370fda8e837a1b337084eba16c282b68a98bd260fa` | n/a | n/a | not a doc | TypeScript incremental-build cache (build artefact) | **Do not commit** (§4) |
| 13 | `docs/adr/0021-automated-demo-execution.md` | U | 12124 | `0bca2b259927c7503ca3636de039d9f1e857790b5eef279e63aa077494e7fc43` | new | absent on v0351 | 0 / 0 | ADR-0021 "Automated execution of approved ensemble signals on the MT5 DEMO account". Status **Proposed** (2026-11-18). It was renumbered from draft 0019 | docs branch as a new file. Status stays **Proposed**. Add an index row only with the README merge (§3) |
| 14 | `docs/phase-3/G7_REMEDIATION_REVIEW.md` | U | 12627 | `b6532aa30e3b6e2d9b3e897aba125a3ed4e6fdd323fd54bd9d008c5c2feb7cd1` | new | absent on v0351 | 0 / 0 | G-7 edge-proxy CVE remediation research (2026-11-16, research only). Later history: R4-FIX-01, D-59 *(memory only)* | docs branch as a historical report |
| 15 | `docs/phase-3/H3_D_POSTPUSH_REPORT.md` | U | 3292 | `e961093c027d28bc6a65318c73393f9835025c52d18d9a508aff87d72935401f` | new | absent on v0351 | 0 / 0 | R5-H3-D post-push CI validation report (push `db03163`, 2026-11-16) | docs branch as a historical report |
| 16 | `docs/phase-3/TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT.md` | U | 55322 | `f69f8ca1e79782cdd418b8e93e8a63892e686d4f935ba9b55a8bbe2279115d00` | new | absent on v0351 | P-IP 2 / 0 | Ubuntu B1 installation preparation for the single Hyper-V VM (2026-11-16; proposed commands, not executed) | **REQUIRES_REDACTION** before commit (§5) |
| 17 | `docs/phase-3/TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md` | U | 27149 | `45a6be17b33bb7aebfe967c9bb53adc346058cb0c61c4b2971b756d7b4365bf4` | new | absent on v0351 | P-IP 2, P-SUDO 1 / 0 | Ubuntu migration Phase A pre-production report (2026-11-16) | **REQUIRES_REDACTION** review before commit (§5) |
| 18 | `work/ic2b-compat-wt/packages/maq-api/tests/test_factory_compat.py` | M | 3053 | `37eabf96432ba3b443cce124032696d66f8e772007c339cd0dbb4bba760232eb` | +4/−1 | n/a | not a doc | Test edit on `techi/ic2b-compat` @ `606c23d`. It wraps one long `assert` in parentheses. The diff shows no change in meaning | Own branch later, operator review, **never mixed into docs** (§6) |

Classification of the 18 items:
- items 1–11 and 13–15: SAFE_FOR_PRIVATE_GIT (14);
- items 16–17: REQUIRES_REDACTION (2);
- item 18: REQUIRES_OPERATOR_DECISION (1);
- item 12: a build artefact, excluded and not classified as a document.

Modification times (UTC):
- items 1–11 and 14–17: 2026-11-16;
- item 13: 2026-11-25;
- item 12: 2026-11-23;
- item 18: 2026-11-24.

## 3. Manual merge: `docs/adr/README.md`

The base differs between the two branches. On `techi/v0351-release`, the index has two extra rows that the binance base lacks:
- 0019 *Market-only Strategy Research*, ✅ Accepted 2026-11-25;
- 0020 *Single-MT5 Strategy Router*, ✅ Accepted 2026-11-25, record only.

The uncommitted edit changes only the text of rows 0016 and 0017.

**Resolution to apply on the docs branch** (by hand; do not take either side whole):
1. Start from the `techi/v0351-release` version. It keeps rows 0019 and 0020 unchanged.
2. Replace rows 0016 and 0017 with the Revision 2 wording from the uncommitted edit. Both stay "📝 Proposed (2026-11-16)".
3. Optionally add a row for 0021 with status "📝 Proposed (2026-11-18)". No index row exists for it today. This is an operator decision; ADR-0021 is never shown as accepted.
4. Do not touch the other rows.
   - Note: the index still contains an upstream-fork heading in Chinese ("怎么写一篇新的 ADR"). The same applies to `docs/roadmap/README.md`. Translating it is out of scope here.

**ADR status rule:** ADR-0016, ADR-0017 and ADR-0021 stay **Proposed**. No written acceptance exists. Production runs on the Hyper-V VM (A0 doc 11), but that does not accept ADR-0017.

## 4. `dashboard/tsconfig.tsbuildinfo`

- It is a build artefact (TypeScript incremental cache). Do not commit it.
- `techi/v0351-release` **already ignores it**: root `.gitignore` line 51 is `*.tsbuildinfo`, added in `1b11b03` (v03.4.7-rc2 line). The docs branch based on v0351 therefore needs **no `.gitignore` change**.
- `techi/binance-3-4` (the main checkout) lacks the rule.
  - Proposal: add the line `*.tsbuildinfo` to the root `.gitignore` on that line when it is next touched. Do this in a separate commit, never in the docs commit.
  - Until then, leave the file untracked, or delete it locally (it is regenerated by the next build). Deleting it needs the operator's approval.

## 5. Redaction review before committing items 16 and 17

The operator decides; Agent 6 did not edit the files. Counts come from the P-* scan; values are not reproduced here.

**Item 16 (B1 preparation):**
- **P-IP 2:** both are link-local host addresses (169.254/16 range, e.g. a metadata endpoint in a firewall rule). They are not production addresses.
- **Ports:** the file also names standard listener and firewall ports of the production VM: the SSH and HTTPS rules, and a proxy port. Host addresses are written as placeholders (`<mgmt-v4>`, `<approved-office-v4>`).
- **Recommendation:** either replace the port numbers with placeholders, or have the operator accept them explicitly. They are standard ports, but the Stage 4 rule says ports are not written in Git docs.

**Item 17 (Phase A):**
- **P-IP 2:** one link-local host and one Docker 172.16/12 network. Neither is a production address.
- **P-SUDO 1:** a sentence stating that **no** passwordless sudo is used in the proposed commands. It is not a credential detail.
- **Recommendation:** commit as is after one manual read, or apply the same port rule as item 16.

**All 16 docs:** gitleaks gave 0 findings, and the scan found 0 hits for P-LAN, P-CLOUD, P-RDT, P-RMM, P-UH, P-LOGIN, P-KEY and P-DBURL.

## 6. The ic2b test edit (item 18)

- **Change:** `assert a and b` becomes `assert (\n a\n and b\n)` in `test_a_registered_v03_is_listed_as_unreadable_and_v02_keeps_working`. It is a formatting (line-length) change. The assertion is the same.
- **Proposal:**
  1. Later, create a separate branch from `techi/ic2b-compat` @ `606c23d`, for example `techi/ic2b-compat-test-format`.
  2. Commit only this file, with operator review.
  3. Running the test is not part of Stage 4. It stays **NOT VERIFIED**.
- Never cherry-pick it into the docs branch.

## 7. Proposed preservation sequence (not executed)

1. Make a patch and file copies, without changing the checkout:
   - `git diff -- docs/ > <operator-chosen path>/aq-uncommitted-docs.patch`;
   - copy the 5 untracked docs.
   - Stage 1 says the items are already preserved; Stage 2 holds a HDD copy.
2. Create the docs branch from `techi/v0351-release` @ `1a21bd9` in a fresh worktree.
3. Apply the 10 non-conflicting modified docs. Merge `docs/adr/README.md` by hand (§3). Add the 5 untracked docs, after the §5 review for items 16 and 17.
4. Add the Stage 4 deliverables at their target paths (Lead integration). Run the checks in [GIT_PUBLICATION_ALLOWLIST.md](GIT_PUBLICATION_ALLOWLIST.md) §5. Then commit.
5. Keep item 12 out. Keep item 18 for its own branch.

## 8. Unique code and configuration outside Git

**Counting:**
- **Rule:** files under `work/` outside every git worktree or clone, with the extensions `.py .sh .ps1 .psm1 .mqh .mq5 .sql .yaml .ini .template .set`.
- **Total: 738 files.**
  - 80 are inside `gpt_review_package*` directories. They were not opened (RESTRICTED_LOCAL by name).
  - 254 of the remaining 658 are byte-identical to a blob at a branch tip of AQ (147) or Gold Bot (107). The check compared git blob SHA-1 computed locally against `git ls-tree -r` of every local branch.
  - **404 are unique.**
- **Why this differs from Stage 1's "about 496":** the extension set and the counting basis differ. Both numbers describe the same tree.

| Group (under `work/`) | Files | Unique | P-* hits | What it is | Classification | Recommendation |
|---|---|---|---|---|---|---|
| `bundle-tools/` | 20 | 20 | 3 files carry an on-prem host literal | Deploy-bundle generators `make_v03*_bundle.py` (v03 to v03.5.0), `bundle_order.py` (step ordering, 2026-11-24 approval), `check_detached.py` (ENG-02 lint) | REQUIRES_REDACTION | **Highest-value unique code.** Commit later to AQ (e.g. `deploy/bundle-tools/`), after moving the host value into a site parameter. Operator decision. Until then: RESTRICTED_LOCAL plus the HDD copy |
| Release dirs `v03*/`, `sf*/`, `ph*/`, `ui-v3*/`, `f14`–`f18c1/`, `ic2*/`, `bn34/`, `cp35/`, `v0350rc1*/` (`techi-api-update.sh`, `-rollback-*.sh`, `-preflight.sh`, `-postcheck.sh`, factory registration scripts) | 119 | 118 | 57 files carry the on-prem host literal | The exact scripts that ran each production update and rollback. They are generated by `bundle-tools` | RESTRICTED_LOCAL | Keep local as deployment evidence. Do not commit. The generators carry the logic |
| `audits/f17-…`, `audits/f18b*-…` scripts | 152 | 152 | 8 (test-vector IPv4 in negative controls) | Offline F17/F18 audit simulator and checks over the production audit dumps | HISTORICAL_ARCHIVE | Keep local. The work is superseded by A0 doc 04. It is coupled to the restricted dumps |
| `reports/*_artifacts/`, `reports/native_parity/`, `reports/campaign_*_results/` | 47 | 47 | 2 (one DB URL with inline credentials; one script with private IPv4) | Report helper scripts (collection, parity, campaign tables) | HISTORICAL_ARCHIVE; 1 injection script and 2 env files in the v0346–v0348 artifacts: RESTRICTED_LOCAL | Keep local. Never commit the injection script or the env files (names withheld here) |
| `campaigns/`, `campaign3-*/`, `campaign5-preview/`, `mtf-research/`, `proposals/` | 17 | 17 | 0 | Campaign preflight, registration, leakage and MTF snapshot scripts; one strategy proposal YAML | REQUIRES_OPERATOR_DECISION | Research provenance. Commit later to a research-archive path only after the hold-out data policy (OD-06, A0 C-02) is decided. Scripts may read market-data snapshots. NOT VERIFIED whether any reads post-2026-08-10 data |
| `mt5-p1/` | 33 | 4 | 1 | Wine PoC P1 bundle and probes; `ctx/` is an AQ source copy (29 AQ blobs) | HISTORICAL_ARCHIVE (`ctx/`: DUPLICATE_REFERENCE) | Keep local |
| `mt5-p2/` | 8 | 8 | 1 file has an on-prem host literal and a **full DEMO login** | Wine PoC P2 scripts | RESTRICTED_LOCAL | Keep local. Never commit |
| `mt5gw-v0348/` | 6 | 6 | 1 (container-network IPv4) | Gateway v03.4.8 rollback render and smoke scripts | HISTORICAL_ARCHIVE | Keep local |
| `premium-v0349/` | 117 | 1 | 2 (source copy defaults) | `old-4efead0/` is an AQ source copy (116 AQ blobs); `byte_identity_proof.py` is unique | DUPLICATE_REFERENCE (+1 HISTORICAL_ARCHIVE) | Keep local |
| `v0350-ea-accept/r63/final/TECHI-EA-Windows-*/` (unpacked R6.3 and R6.4 packages) | 120 | 15 | 0 | 105 files equal Gold Bot blobs. The 15 others are package-generated templates and presets inside the ZIPs `2e2bddbf…` and `4a864467…` | DUPLICATE_REFERENCE | Keep local. The source of truth is Gold Bot `883cfa0` / `dc32283` plus the ZIPs |
| `v0350-ea-accept/lab/`, `tester_package/` | 15 | 13 | 0 | EA lab Docker helper, MCP probe, tester `.ini` and `.set` files | HISTORICAL_ARCHIVE | Keep local, or commit to Gold Bot later (operator) |
| `v0350-ea-install/` | 3 | 2 | 1 (remote-access tool name) | EA enable script and gateway probe; the compose overlay equals an AQ blob | RESTRICTED_LOCAL | Keep local |
| `v0410-proof/` | 1 | 1 | 0 | Byte-identity proof script | HISTORICAL_ARCHIVE | Keep local |

Also outside Git, and not code. They are registered in [EVIDENCE_REGISTER.md](EVIDENCE_REGISTER.md) §7:
- about 75 api and gateway image tarballs;
- 51 source tarballs (`techi-src-*.tar.gz`);
- 66 EX5 binaries;
- 16 encrypted repo bundles from 2026-11-25 in `work/backups/`.

**Gold Bot:** none of Stage 1's 18 items is in Gold Bot. `git status --porcelain` in `~/Gold-Bot-ea-wt/r64` was empty on 2026-11-28. Agent 6 did not check the other Gold Bot worktrees (NOT VERIFIED here; Stage 1 covers them).
