# R5-H3 — Git Documentation Closeout Review

- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `73e8125` = `origin/techi/development`
  (the brief's "origin/development" is `origin/techi/development` in this repository)
- **Scope:** inventory, review, commit plan and validation for the untracked H2/H3 documents.
  **Nothing was committed, staged in the real index, pushed, deployed, or modified.** No file
  was edited in this closeout; the defects found are listed as proposed fix-ups (§4).
- **Invariants:** `BROKER_WRITES_LOCKED: Final = True` (`packages/maq-core/src/maq_core/safety.py:46`),
  `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` (`packages/maq-api/src/maq_api/security/admin_cli.py:40`),
  `security/grype-waivers.yaml`: `waivers: []`. **G-7 (Caddy CVE-2026-4738) is OPEN and blocking**
  (last Security run 43887689643 on `73e8125`: `image-caddy` failed on that CVE only).

## 1. Inventory (Step 1)

| Command | Result |
|---|---|
| `git status --short` | 16 untracked files, **no tracked or staged change** |
| `git branch -vv` | `* techi/development 73e8125 [origin/techi/development]` (in sync); `main 9acd48a [origin/main]` untouched |
| `git log -5 --oneline` | `73e8125`, `a6f7600`, `af1ca3b`, `26f8cdc`, `8e848ab` |
| `git diff --stat` | empty |
| `git ls-files --others --exclude-standard` | the 16 files below |
| `git status --ignored` under `docs/` | nothing ignored (no file hidden from the list) |
| `git rev-parse HEAD origin/techi/development` | both `73e81254f5d3b3d1ca155bb1f6131eb2554d3a6c` |

| # | File | Lines | Origin |
|---|---|---|---|
| 1 | `docs/phase-3/H2_ARCHITECTURE_AUDIT.md` | 220 | H2 |
| 2 | `docs/phase-3/H2_MT5_WINE_DESIGN.md` | 279 | H2 |
| 3 | `docs/phase-3/H2_DEMO_TRADING_DESIGN.md` | 269 | H2 |
| 4 | `docs/phase-3/H2_AI_DASHBOARD_DESIGN.md` | 205 | H2 |
| 5 | `docs/phase-3/H2_POSTGRES_ALPINE_PLAN.md` | 173 | H2 |
| 6 | `docs/phase-3/H2_FINAL_REVIEW.md` | 238 | H2 |
| 7 | `docs/phase-3/H3_A_REVIEW.md` | 124 | H3-A |
| 8 | `docs/phase-3/H1_REVIEW.md` | 116 | H1 (earlier session) |
| 9 | `docs/phase-3/R5F_CI_RECOVERY_REPORT.md` | 109 | R5-F (earlier session) |
| 10 | `docs/phase-3/R5G_DEPLOYMENT_BLOCKERS_REPORT.md` | 414 | R5-G (earlier session) |
| 11 | `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | 221 | H3-B (+ Rev. 1 in H3-C) |
| 12 | `docs/phase-3/H3_B_REVIEW.md` | 201 | H3-B (+ supersession note) |
| 13 | `docs/adr/0016-mt5-wine-demo-gateway.md` | 121 | H3-B (+ Revision 1) |
| 14 | `docs/adr/0017-on-premises-deployment.md` | 155 | H3-B (+ Revision 1) |
| 15 | `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md` | 352 | H3-C |
| 16 | `docs/phase-3/H3_C_REVIEW.md` | 124 | H3-C |
| (17) | `docs/phase-3/H3_GIT_CLOSEOUT_REVIEW.md` | this file | closeout; proposed as Commit E |

## 2. Documentation review (Step 2)

### 2.1 Checks and results

| Check | Method | Result |
|---|---|---|
| Broken file references | script over every `` `path` ``, `path:line` and markdown link in the 16 files, resolved against tracked + untracked files, line numbers checked against file length | **1 real error** (F-1). Expected non-existent paths: proposed future artifacts (`compose.onprem.yaml`, `deploy/onprem/*`, `security/edge-images.yaml`) and a runtime output (`copy.json`). 80 bare-filename references (`app.py:199`, `cli.py:35`…) are ambiguous by name only; each sits next to its full path and every cited line exists in the intended file |
| Line references to code at `73e8125` | same script + manual spot checks | valid (HEAD unchanged since the documents were written), except F-1 and the omission F-2 |
| Contradictory ADRs | ADR-0016/0017 vs ADR-0004/0014 | **no contradiction while Proposed**: both state "supersedes **on acceptance**" and "until then D-34 and ADR-0004 remain in force" |
| Proposed ADRs remain Proposed | `- Status:` lines; search for any "Accepted" claim on 0016/0017 | both **Proposed**; no Accepted claim anywhere |
| Superseded architecture assumptions | Linode / ZeroTier / NPM references per file | H3-B docs and ADR-0016/0017 carry Rev. 1 notes; **H2_FINAL_REVIEW, H2_MT5_WINE_DESIGN, H2_ARCHITECTURE_AUDIT, H1_REVIEW, R5F, R5G carry no supersession note** (F-3) |
| LAN-only requirements | H3-C compliance table vs the operator amendment | met in design (H3_C_REVIEW §3); ZeroTier remains only as history/deferred-cloud context |
| Proxmox design | H3_C_ONPREM_INFRASTRUCTURE §2–6 | consistent with ADR-0017 Rev. 1 zones (Z1, Z1A, Z2–Z7) |
| MT5/Wine isolation | ADR-0016 Rev. 1, H3-C Z4–Z6, X4–X6 | consistent: dedicated mt5 VM after PoC; disposable PoC isolated; **PoC location still OD-H3-6** |
| TLS security blockers | H3B-1 / H3C-1 | stated consistently: no terminator passes the gate; G-7 open; no waiver |
| PostgreSQL Alpine eligibility | plan + D-55 draft | consistent: not before **2026-11-22T04:08Z** for digest `b6972e11…0f015`; re-verification required. File list incomplete (F-2) |
| Trading safety locks | search for any lock stated with an unsafe value | **none**: `BROKER_WRITES_LOCKED` only `True`; `MANUAL_/AUTO_DEMO_WRITES_ENABLED`, `HOST_TOTP_ENROLMENT_ACTIVATED` only `False` |
| Secret exposure | gitleaks (`dir` + simulated `--staged`), hygiene (`--staged`), keyword scan (credentials, keys, e-mail, SSH/host-hardening terms), IPv4/IPv6 literal scan | **clean**. Only literal: `0.0.0.0` (the unspecified address, quoting the gateway's bind refusal). No office subnet, hostname or domain anywhere (placeholders only) |
| Host-weakness disclosure (public repo) | R5G §7 and R5F §7 read in full | **no host-hardening gap beyond what D-53 already publishes** (1 GB RAM, swap, unapplied daemon settings are in D-53; "operator's own work" for the firewall discloses nothing). Acceptable as written |
| Missing governance approvals | §5 | listed |
| Whitespace / EOF / CRLF / size / private-key markers (pre-commit equivalents, read-only) | `grep`/`tail` checks (the real hooks `end-of-file-fixer` and `trailing-whitespace` would modify files, so they were not run) | clean |

### 2.2 Findings

| ID | Sev. | Finding | File:line |
|---|---|---|---|
| F-1 | Low | wrong range `compose.yaml:44-245`; the file has 236 lines (services start at 46) | `docs/phase-3/H2_ARCHITECTURE_AUDIT.md:153` |
| F-2 | **Medium** | the D-55 file list omits **`.github/workflows/security.yml:263` and `:281`** (`TECHI_POSTGRES_IMAGE` of the `compose-linux` and `edge-linux` jobs) and cites `:262` (a comment). `TestImagePinsHaveOneSource` would **not** catch a pin change that misses them, because 18.6 stays allowed in workflows: both rehearsals would silently keep testing 18.6. R5G §4.5 lists them correctly | `docs/phase-3/H2_POSTGRES_ALPINE_PLAN.md:68-71` |
| F-3 | Medium | historical documents without a supersession note: `H2_FINAL_REVIEW.md` (Linode target, 4 GB/8 GB Linode sizing, ZeroTier admin path, NPM edge), `H2_MT5_WINE_DESIGN.md` (Approach B in the app VM → ADR-0016 dedicated mt5 VM; disposable Linode PoC → OD-H3-6; gateway TLS optional → required), `H2_ARCHITECTURE_AUDIT.md` (baseline "not pushed"), `H1_REVIEW.md` ("Pushed: No"; pushed in H3-A), `R5G` §5.1 ("a passphrase-encrypted identity is supported": no longer true after H1-1), `R5F`/`R5G` (Linode-era blockers) | banner lines at the top of each |
| F-4 | Low | **my earlier statement was wrong**: H3_B_REVIEW §1 and the last bullet of ADR-0016/0017 say the ADR index row is added only on acceptance "following existing practice". The index lists Proposed ADRs (0013, 0015 as "📝 Proposed"), so 0016/0017 should get Proposed rows when committed | `docs/phase-3/H3_B_REVIEW.md` §1; `docs/adr/0016-…` / `0017-…` last bullet; `docs/adr/README.md:19,21` |
| F-5 | Info | forward references between proposed commits: Commit A (H2) cites R5G (Commit B); Commit B (H3-A) cites H2_FINAL_REVIEW (A); Commit C (ADR Rev. 1) cites `H3_C_ONPREM_INFRASTRUCTURE.md` (D) | resolved by pushing A–E together (§6) |
| F-6 | Info | `tests/test_public_ip_hygiene.py` covers a fixed R5 path list and does not include these documents; the staged-mode hygiene check covered them here | proposed follow-up (code change, not in this closeout) |
| F-7 | Info | a workflow test that all PostgreSQL pins in `security.yml` share **one tag** would close the gap behind F-2 | proposed follow-up for the D-55 pin change |

## 3. Commit plan (Step 3)

Each group was simulated in a **temporary index** (`GIT_INDEX_FILE` in the session scratchpad,
stacked on `HEAD`); the real index was not used and is empty.

| Commit | Files (exact paths) | Lines | Proposed message (subject) |
|---|---|---|---|
| **A** | `docs/phase-3/H2_ARCHITECTURE_AUDIT.md`, `docs/phase-3/H2_MT5_WINE_DESIGN.md`, `docs/phase-3/H2_DEMO_TRADING_DESIGN.md`, `docs/phase-3/H2_AI_DASHBOARD_DESIGN.md`, `docs/phase-3/H2_POSTGRES_ALPINE_PLAN.md`, `docs/phase-3/H2_FINAL_REVIEW.md` | +1384 | `docs(phase-3): add R5-H2 architecture audit and MT5/Wine, demo trading, AI/dashboard, PostgreSQL Alpine designs` |
| **B** | `docs/phase-3/H3_A_REVIEW.md`, `docs/phase-3/H1_REVIEW.md`, `docs/phase-3/R5F_CI_RECOVERY_REPORT.md`, `docs/phase-3/R5G_DEPLOYMENT_BLOCKERS_REPORT.md` | +763 | `docs(phase-3): add H3-A Git/CI review and the H1, R5-F, R5-G historical reports` |
| **C** | `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md`, `docs/phase-3/H3_B_REVIEW.md`, `docs/adr/0016-mt5-wine-demo-gateway.md`, `docs/adr/0017-on-premises-deployment.md` (+ `docs/adr/README.md` two Proposed rows, **only if F-4 is approved**) | +698 | `docs(adr): propose ADR-0016 (MT5/Wine DEMO VM) and ADR-0017 (on-premises), with D-55..D-58 drafts` |
| **D** | `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md`, `docs/phase-3/H3_C_REVIEW.md` | +476 | `docs(phase-3): add H3-C on-premises Proxmox LAN-only infrastructure design and review` |
| **E** (proposed addition) | `docs/phase-3/H3_GIT_CLOSEOUT_REVIEW.md` | this file | `docs(phase-3): add H3 Git closeout review` |

Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Staging uses
explicit paths only (`git add -- <paths>`), never `git add -A`/`.`. Simulated result: 16 added
files (`A` status only), 0 modified, 0 deleted, nothing outside `docs/`.

Note on Commit C content: ADR-0016/0017 and the governance drafts are committed in their
**current** state, which already contains the H3-C Revision 1 text. The revision notes inside the
files keep the H3-B wording traceable.

## 4. Proposed fix-ups (need approval; not applied, because this closeout may not modify files)

| Fix | Change | Commit |
|---|---|---|
| F-1 | `compose.yaml:44-245` → `compose.yaml:46-236` | A |
| F-2 | in the §2.2 table: the four literal pins `security.yml:29`, `:109`, **`:263`, `:281`**; the report step `:234-241` (it scans `$TECHI_CI_POSTGRES_IMAGE`, so it changes from report to `--fail-on critical` gate, not a pin edit); drop the `:262` comment row | A |
| F-3 | a one-paragraph "Historical record; superseded in part by …" banner at the top of H2_FINAL_REVIEW, H2_MT5_WINE_DESIGN, H2_ARCHITECTURE_AUDIT, H1_REVIEW, R5F, R5G (R5G also names the §5.1 statement superseded by H1-1). Body text unchanged | A, B |
| F-4 | `docs/adr/README.md`: rows 0016 and 0017 as "📝 Proposed (2026-11-16)"; correct the sentence in H3_B_REVIEW §1 and the last bullet of ADR-0016/0017 | C |

Alternative: commit as-is and let this review stand as the errata record. **Recommended: apply
F-1 … F-4 first**, then re-run §5 checks, then commit.

## 5. Validation results (Step 4)

| Check | Result |
|---|---|
| Simulated `git diff --cached --stat` per commit (temporary index) | A 6 files +1384 · B 4 files +763 · C 4 files +698 · D 2 files +476 |
| `tools/ci/check_commit_hygiene.py --staged` (each simulated commit, cumulative) | **0 problems** ×4 (artifacts, routable IPv4) |
| `tools/ci/check_commit_hygiene.py` (tree) | 0 problems |
| `gitleaks git --staged` (each simulated commit) | **no leaks** ×4 |
| `gitleaks dir docs/phase-3`, `gitleaks dir docs/adr` | no leaks |
| `tools/ci/check_ci_policy.py .` | 0 violations |
| Full `uv run pytest` | **1506 passed, 19 skipped** |
| `tests/test_public_ip_hygiene.py`, `tests/test_execution_lockdown.py`, `tests/test_ci_security.py` | 164 passed |
| Locks | `BROKER_WRITES_LOCKED: Final = True`; `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` |
| Waivers | `security/grype-waivers.yaml`: `waivers: []` (none introduced) |
| Real index after validation | 0 staged; no tracked change |

Not run: Markdown link checking in CI (none exists in the repository); GitHub CI (needs a push).

## 6. Governance status

| Record | Status |
|---|---|
| ADR-0016 (MT5/Wine DEMO VM), ADR-0017 (on-premises) | **Proposed** (drafts, Rev. 1) |
| ADR-0015 | Proposed (B-ADR-1) |
| ADR-0013 | Proposed (OD-11) |
| ADR-0004, ADR-0010, ADR-0012, ADR-0014 | Accepted, **unchanged**; amendments only drafted |
| D-55 … D-58 | drafts in `H3_B_GOVERNANCE_DRAFTS.md`; **not recorded** in `DECISIONS.md` |
| Operator decisions open | OD-H3-1, -3, -5 … -14; OD-H3C-1 … -8 (H3_C_REVIEW §6) |

## 7. Unresolved blockers (unchanged by this closeout)

G-7 Caddy CVE (open, blocking) · H3C-1 no TLS terminator passes the gate · PG pin not before
2026-11-22T04:08Z · `age`/off-site client (D-06) · ADR-0015 Proposed, B-REH-1, B-REV-1 ·
host TOTP enrolment gate · Wine PoC and its location (OD-H3-6) · office network prerequisites
(OD-H3C-4) · encryption at rest (OD-H3-7) · Binance from the office egress (OD-H3-9).

## 8. Proposed push sequence (after approval)

1. Operator approves the file list, the commit plan and F-1 … F-4 (or "as-is").
2. Apply the approved fix-ups; re-run §5 (hygiene, gitleaks, policy, the three test files).
3. Create commits **A → B → C → D → E** locally with explicit paths; review `git log --stat` and
   `git show` for each; confirm the tree has no other change.
4. Re-confirm `origin/techi/development` is still `73e8125` (`git fetch`); if not, stop.
5. **One** fast-forward push of all five commits: `git push origin techi/development` (no force,
   no other branch, `main` untouched). One push resolves the forward references (F-5).
6. Watch CI and Security for the new tip. Expected: CI green (docs only); Security unchanged,
   i.e. green except `image-caddy` on CVE-2026-4738 (G-7). Any other failure: stop and report.

## 9. GO / NO-GO

| Decision | Verdict | Condition |
|---|---|---|
| **Documentation commit (A–E)** | **GO after operator approval** | approval of §3 file list and boundaries, and of F-1 … F-4 (recommended) or "as-is" |
| **Push** | **CONDITIONAL GO** | after the commits are created and reviewed (§8 step 3), a separate operator go, and `origin` still at `73e8125` |
| **Deployment** | **NO-GO** | §7 blockers; G-7 open; no TLS terminator passes the gate; nothing is approved for installation |

## 10. Execution record (operator approval: F-1 … F-4 and local commits A–E; push NOT approved)

| Fix | Applied | Note |
|---|---|---|
| F-1 | `H2_ARCHITECTURE_AUDIT.md`: `compose.yaml:44-245` → **`compose.yaml:45-236`** | **differs from §4** (which said `46-236`). Re-verification shows `services:` at line 45, the `postgres` service at 46 and the last line at 236; 45 is the start of the cited block |
| F-2 | `H2_POSTGRES_ALPINE_PLAN.md` §2.2: rows for `security.yml:29`, `:109`, **`:263`**, **`:281`** and the report step `:234-241`; the `:262` comment row is dropped; a complete PostgreSQL pin inventory is added; the `TestImagePinsHaveOneSource` row is extended (single-tag rule) | inventory re-checked: exactly 4 literal pins (all in `security.yml`); `ci.yml` has none |
| F-3 | supersession banners in `H2_FINAL_REVIEW.md`, `H2_MT5_WINE_DESIGN.md`, `H2_ARCHITECTURE_AUDIT.md`, `H1_REVIEW.md`, `R5F_CI_RECOVERY_REPORT.md`, `R5G_DEPLOYMENT_BLOCKERS_REPORT.md` | original text unchanged below each banner |
| F-4 | `docs/adr/README.md`: rows 0016 and 0017 as **📝 Proposed (2026-11-16)**; corrected sentences in `H3_B_REVIEW.md` §1 and the last bullet of ADR-0016 and ADR-0017 | no status changed to Accepted |

The commit hashes are reported to the operator in the session's final report. They cannot be
written into this file, which is part of Commit E.

## 11. Stop

The file list, the commit plan and F-1 … F-4 were approved, and commits A–E were created
locally. **No push was made. The push waits for a separate operator approval.** H3-D is not
started.
