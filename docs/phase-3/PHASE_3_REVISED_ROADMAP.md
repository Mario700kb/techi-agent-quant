# Phase 3 — Revised Roadmap (Cloud-First)

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** The production site is proposed to
> be one Ubuntu VM on an on-premises Hyper-V host (ADR-0017 Revision 2); the Linode provisioning
> of 3.2b and the disposable-VM Wine PoC of 3.7 describe the deferred cloud option. No phase
> boundary or authorization in this roadmap is changed. ADR-0016 and ADR-0017 Revision 2 are
> **Proposed** drafts; nothing is accepted, installed or deployed. The original text below is
> unchanged.

- Status: **Accepted with ADR-0014 at the Phase 3.1B closure (2026-11-14).** These are
  phase boundaries, **not implementation authorization**. **Update 2026-11-15 (D-48):
  Phase 3.2a M1–M8 are authorized for local implementation only** (no cloud resource, no
  commit/push by the agent). Earlier text: Phase 3.2a was not yet
  authorized. All prerequisites P1–P7 pass (§4; P4/P7 operator-reported), but 3.2a needs the operator's explicit approval ([closure report](PHASE_3_1B_CLOSURE_REPORT.md)). Every subphase (and each part marked "a"/"b") starts only after explicit
  operator approval and ends with the report template of IMPLEMENTATION_PLAN §6 and a stop.
- Governance (unchanged): `techi/development` only; no push, merge, PR or deploy without
  approval; `BROKER_WRITES_LOCKED = True`; no paid AI call without explicit approval.
- Decision: [D-40](DECISIONS.md#d-40).

---

## 1. Phases

| Phase | Scope | Exit (PASS) | Key tests |
|---|---|---|---|
| **3.1B Cloud Architecture Review** | this document set, ADR-0014 (**Accepted** at closure), DECISIONS D-26–D-44 | operator review of the documents; OD-2/4/5/6/7 approved; closure report | §10 of CLOUD_TEST_MATRIX |
| **3.2a Cloud Foundation & Security — local** (no cloud resource) | Dockerfiles, Compose (prod + dev), Caddyfile; auth (0004: operators, sessions, TOTP, recovery codes); Host/Origin/CSRF/headers; proxy trust and the `--behind-proxy` bind policy; `*_FILE` secret settings; credential store with the file KEK provider (`credentials` and `config_audit_events` in **0004**, D-48/M0-D6; **no credential routes mounted**); CLI no-shell runner + env allowlist + process-tree kill (D-21); `db copy` tool; CI: PostgreSQL, migrations, image build/scan, dependency/secret scans; local rehearsal of the SQLite → PostgreSQL copy | everything passes in local Docker and CI; security review of B1–B6 | T-IMG-*, T-CMP-*, T-AUTH-01..20, T-WEB-*, T-PROXY-*, T-SEC-C*, T-KEK-01..05, T-CLI-*, T-DB-C*, T-MIG-01..05, T-BAK-01/02/04 |
| **3.2b Cloud Foundation — provisioning** (needs separate approval to create Linode resources and a domain) | VM in **Frankfurt**; hardening; Linode account 2FA review; Cloud Firewall (443 and 22 restricted to the operator allowlist); **Binance reachability gate (blocking)**; Object Storage bucket + backup timer; **Linode Backups add-on + pre-snapshot dump timer**; **email alert agent + provider** (HTTPS API); external uptime monitor; operator ZeroTier members (D-54); deploy the stack with a **disposable staging DB**; admin + TOTP; restore drills D1 and D6; rollback drill D3; 72 h resource measurement | T-NET-01/02, T-WEB-05, T-BINR-01, T-BAK-03/05/06, T-OPS-01/02/04, T-ALERT-01..08, T-ADM-01..05, T-SEC-C02 (on the VM) pass; then the operator decides on opening 443 | — |
| **3.3 Configuration Center** | migrations 0005 (rest) + 0006 (after the census); config backends + UI (AI accounts as **API-key** accounts, trading connections, credentials, risk & safety, infrastructure); credential routes; audit; **MT5 gateway private link (ZeroTier, D-54) with the existing gateway** *(moved forward from 3.7)*; gateway token in the credential store; **history cutover** from the Windows SQLite DB | config tests; T-NET-03..05, T-MT5C-01..03; T-KEK-06; T-MIG-06/07; cutover report signed off | T-CFG-*, T-CRED-*, T-UI-01..04 |
| **3.4 Binance Market Data** | as old 3.3: `maq-markets` REST/WS for BTCUSDT/ETHUSDT M15, freshness, health; engine-scoped classification (ADR-0013 amendment) | T-BIN-*, T-FRESH-*, T-BINR-02/03 | — |
| **3.5 Crypto Paper Trading** | as old 3.4: `maq-paper`, spot risk, orders/fills/fees/slippage, settings history | T-PAPER-*, T-RISK-*, T-SAFE-03/04 | — |
| **3.6 Dual-Engine AI** | as old 3.5, with **API adapters** (Anthropic, OpenAI) instead of subscription CLIs; budgets; spot prompt; MT5 + Binance analysis; fusion and risk dispatch; migration 0009; **VM resize to 8 GB** at the gate | T-AI-*, T-AIAPI-01..06; T-AIAPI-07 only with explicit approval | — |
| **3.7 MT5 Cloud Integration** | production candidate hardening of the Windows gateway (availability measurement, Windows PC vs Windows VPS decision, scheduled-task start, update policy); **Wine PoC** on a disposable VM; reliability tests | T-MT5C-02/04/05; PoC report with go/no-go | — |
| **3.8 Production Readiness** | end-to-end validation, security review (external scan, dependency/image audit), restore drill D2 (full rebuild), monitoring/alert review, optional PITR, release acceptance | all drills passed; release checklist; operator acceptance | T-OPS-03 |

## 2. Mapping from the Phase 3.1 plan (IMPLEMENTATION_PLAN)

| Phase 3.1 plan | Where it goes now |
|---|---|
| 3.2 steps 1–2 (auth, Host/Origin/CSRF) | 3.2a (plus TOTP, `__Host-` cookie, proxy trust) |
| 3.2 steps 3–4 (no-shell CLI, env, tree kill) | 3.2a (unchanged scope) |
| 3.2 step 5 (credential store, keyring KEK) | 3.2a with the **file** KEK provider; `keyring` dropped |
| 3.2 step 6 (migrations 0005, 0006) | 0005 in 3.2a/3.3; 0006 in 3.3 after the census on the real DB |
| 3.2 steps 7–11 (audit, AI accounts, connections, hardening, UI) | 3.3 |
| 3.2 step 12 (Windows integration tests) | 3.2a (CLI runner on Windows CI) and 3.3/3.7 (gateway) |
| 3.2 steps 13–14 (security regression, docs/ADR) | 3.2a and 3.3; ADR "0014 (auth, credential store, CLI)" becomes **ADR-0015** (§5) |
| 3.3 Binance market data | 3.4 |
| 3.4 Crypto paper trading | 3.5 |
| 3.5 Dual-engine AI | 3.6 (API runtime) |
| 3.6 Dashboard, reliability, final review | split: reliability drills in 3.2b/3.3, MT5 reliability in 3.7, final review in 3.8 |
| Acceptance IDs A-3.2-*, A-3.3-*, A-3.4-*, A-3.5-*, A-3.6-* in TEST_MATRIX | keep their IDs as historical labels; they are executed in the phase named in this table (e.g. A-3.3-1 runs in 3.4). A-3.2-1..5 (Windows host checks) apply to the local CLI runner only |

## 3. Dependencies and the reorderings they require

1. **MT5 link moved from 3.7 to 3.3.** The history cutover (3.3) stops the Windows
   dashboard. Without the cloud MT5 link at the same time, the operator would lose MT5
   analysis until 3.7. The link reuses the existing gateway (only tunnel configuration and a
   small endpoint-policy change), so it fits 3.3. 3.7 keeps the production hardening and the
   Wine PoC.
2. **Binance reachability check moved to 3.2b.** The region must be validated before any
   Binance work (3.4) assumes it, and before data accumulates in a region that would have to
   be abandoned.
3. **Credential store before Configuration Center, but credentials stored only after the
   auth gate.** 3.2a builds and tests the store; credential routes are mounted in 3.3 after
   the 3.2 security review. This is the brief's rule "no secrets stored before the
   authentication boundary is implemented and tested".
4. **Disposable staging DB until cutover.** Cloud-native rows written before cutover
   (admin, test configuration) are recreated at cutover. That avoids merging them with the
   imported history (CLOUD_DATABASE_MIGRATION §5.5).
5. **TOTP before public exposure.** Moved from "optional later" into 3.2a, because the
   dashboard becomes internet-facing.
6. **VM resize at the 3.6 gate.** AI work is the first workload that needs the headroom
   (LINODE_DEPLOYMENT_DESIGN §4).
7. **ADR-0013 decision before 3.4**, as before. It is not needed for 3.2/3.3.

## 4. Prerequisites for Phase 3.2

Phase 3.2a may start when all of these hold. The status matrix below was evaluated at the
Phase 3.1B closure (2026-11-14).

| # | Prerequisite | Owner |
|---|---|---|
| P1 | Operator review of the 3.1B documents; **ADR-0014 accepted** (or accepted with amendments) | operator |
| P2 | Answers to open decisions OD-2 (region), OD-4 (public HTTPS vs VPN-only), OD-5 (KEK file vs sealed), OD-6 (Linode Backups) and OD-7 (alert channel); OD-1 and OD-3 may wait until 3.3/3.6 | operator |
| P3 | Approval of the 3.2a tool and dependency list: `cryptography`, `argon2-cffi` (D-06, conditions unchanged), CI tools and images (CLOUD_OPERATIONS §7.3), and `keyring` **withdrawn** | operator |
| P4 | A copy of the Windows dashboard DB available for the local rehearsal (T-MIG-05), transferred privately; the read-only census run (CLOUD_DATABASE_MIGRATION §4) | operator |
| P5 | Confirmation that 3.2a works only locally and in CI: **no Linode resource, domain or registry** until 3.2b is separately approved | operator |
| P6 | GitHub branch protection on `main` set by the operator (PR + required checks), if not already | operator |
| P7 | Windows host checks 0, 6 and 7 (IMPLEMENTATION_PLAN §0.2), needed for the D-21 Windows runner test | operator |

| # | Status (2026-11-14) | Evidence | Next action |
|---|---|---|---|
| P1 | **PASS** | ADR-0014 status *Accepted* with the operator approval recorded (closure instruction of 2026-11-14) | — |
| P2 | **PASS** | OD-2, OD-4, OD-5, OD-6, OD-7 approved and recorded in DECISIONS (approval table, D-27, D-31, D-36, D-38, D-43, D-44) | OD-1/3/8–12 are due later (§6) |
| P3 | **PASS** (approved 2026-11-15) | Operator explicitly approved (D-45, [DEPENDENCY_REVIEW_3_2A](DEPENDENCY_REVIEW_3_2A.md)): `cryptography`, `argon2-cffi`, `pip-audit`, the `gitleaks` binary, Grype via `anchore/scan-action`, Docker Buildx and the `postgres` image (plus built-in `npm audit` and ruff `S` rules). `keyring` excluded; Trivy not approved. Nothing installed; no dependency or lockfile changed (`git diff`) | at implementation: exact versions, SHA pins, image digests, checksums, compatibility and advisory re-checks (DEPENDENCY_REVIEW_3_2A §2) |
| P4 | **PASS** (operator-reported, backup 2026-11-14T23:32:02Z) | Source `C:\TECHI-Agent-Quant\logs\techi_dashboard.db`, SHA-256 `8d150dfb…aaf` unchanged before/after; backup `p4-20261114T233202Z\techi_dashboard.backup.db`, SHA-256 `de913c8c…960f`, 2,834,432 bytes; integrity `ok`, 0 FK violations; revision `0003` = code head; census: 3 runs + 3 requests, all `offline_simulation`/`simulated = 1` via `mt5-gateway`; 17,328 snapshots; 5 broker-status rows ([closure report §3](PHASE_3_1B_CLOSURE_REPORT.md)) | confirm the backup's empty WAL companion and `journal_mode` during the rehearsal (T-MIG-05); not independently inspected |
| P5 | **PASS** | 3.2a scope is local Docker + GitHub Actions only (§1 row 3.2a). Provisioning is a separate approval (3.2b). The closure instruction forbids provisioning. No Linode credential or IaC exists in the repository | — (operator may re-confirm when approving 3.2a) |
| P6 | **PASS** (2026-11-15) | Was FAIL on 2026-11-14 (no protection, no rulesets). GitHub API read-back of ruleset **27285875** "Protect main (P6)" (https://github.com/Mario700kb/techi-agent-quant/rules/27285875): `enforcement: active`; include `["refs/heads/main"]`, exclude `[]`; rules `deletion`, `non_fast_forward`, `pull_request` (0 approvals), `required_status_checks` (the five CI checks, `integration_id` 15368, strict); `bypass_actors: []`, `current_user_can_bypass: never`. `rules/branches/main` lists the four rules; `rules/branches/techi/development` = `[]`; `branches`: `main` protected, `techi/development` not | none. **Not yet exercised** by a real protected-branch operation: the first PR into `main` confirms enforcement (§4.1) |
| P7 | **PASS** (operator-reported 2026-11-14) | User `<windows-host>\<api-user>`. Check 0: Codex `codex.ps1`/`codex.cmd`/`codex`; Claude `…\.local\bin\claude.exe`. Check 6: `codex-cli 0.169.0` exit 0 via `codex.CMD`; `2.1.325 (Claude Code)` exit 0 via `claude.EXE`. Check 7: A 19.2 s / 0 leftover (**D-21 reproduced**); B 3.2 s / 0 leftover ([closure report §4](PHASE_3_1B_CLOSURE_REPORT.md)) | evidence collection only. The safe CLI runner and its regression tests stay 3.2a work; the `codex.cmd` shim content is still to be captured (read-only) |

### 4.1 P6 residual: `require_extra_approval_for_unattributed_changes`

GitHub set this ruleset parameter to its default, `true`, when the ruleset was created. Per
GitHub's "Available rules for rulesets" documentation (read 2026-11-15), it is the public
preview setting "Require an additional approval for unattributed Copilot pull requests":
- it applies "when Copilot opens a pull request that isn't attributed to a person";
- it "has no effect if the ruleset requires zero approvals".

Ruleset 27285875 requires **0** approvals, and the operator's PRs are opened by the operator,
so **under the documented behaviour it cannot block the sole operator**.

Residual uncertainty:
- The feature is a preview "subject to change".
- Some third-party reports describe commits from email addresses not linked to a GitHub
  account as a trigger. A future PR from `techi/development` would carry 22 commits whose
  author is an `@anthropic.com` noreply address.

If the first PR is ever held by this rule, the fix is to set the parameter to `false`, which
needs the operator's approval. It is **not changed now**.

Phase 3.2b additionally needs: approval to create the Linode VM, Cloud Firewall, Object
Storage bucket and DNS record (with the monthly cost acknowledged: ≈ $35/month); the
operator's current IP addresses for the firewall; the age keypair generated by the operator
(private key offline).

## 5. ADR numbering

| ADR | Content | Written at |
|---|---|---|
| **0014** | Cloud-first deployment on Linode with Docker Compose (this review) | 3.1B — **Accepted** 2026-11-14 |
| 0015 | Operator auth (incl. TOTP), credential store (file KEK), CLI execution | start of 3.2a (was "0014" in Phase 3.1 plans) |
| 0016 | Dual engine, Binance read-only, engine-scoped classification | start of 3.4 (was "0015") |
| 0017 | Spot paper engine | start of 3.5 (was "0016") |
| 0018 | AI API runtime and budgets | start of 3.6 |
| 0019 | MT5 cloud link and the Wine PoC outcome | 3.7 |

No ADR numbered 0014–0016 was written in Phase 3.1, so renumbering changes no existing file.

## 6. Open decisions (operator)

| ID | Question | Recommendation | Needed by |
|---|---|---|---|
| OD-1 | Ever use subscription CLIs in the cloud? | No for Phase 3 (CLOUD_AI_RUNTIME §4) | 3.6 — open |
| OD-2 | Linode region | ✅ **Approved: Frankfurt**, with the blocking T-BINR-01 gate | done (D-27) |
| OD-3 | WireGuard or Tailscale for the MT5 link | WireGuard | **closed 2026-11-15: ZeroTier (D-54)** |
| OD-4 | Public HTTPS + auth + TOTP, or VPN-only dashboard | ✅ **Approved: public HTTPS + auth + mandatory TOTP + IP restrictions** | done (D-36, D-44) |
| OD-5 | KEK: host file (automatic restart) or sealed (manual unlock) | ✅ **Approved: protected host-file KEK** | done (D-31) |
| OD-6 | Enable Linode Backups add-on (contains KEK + DB together) | ✅ **Approved: encrypted off-site backups plus VM snapshots** (overrides the "not initially" recommendation; risks documented) | done (D-38) |
| OD-7 | Alert channel | ✅ **Approved: email** | done (D-43) |
| OD-8 | Windows host for MT5: existing PC or Windows VPS | Existing PC first; decide on measured availability in 3.7 | 3.7 — open |
| OD-9 | Default Claude model per account and monthly AI budget | Operator's choice (Opus 5.5 ≈ $0.09/call, Sonnet 5.5 ≈ $0.05/call) | 3.6 — open |
| OD-10 | Container registry: GHCR private or `docker save` over SSH | GHCR if the private-storage cost is acceptable; otherwise save/load | 3.2b — open |
| OD-11 | ADR-0013 (carried over from D-18) | REVISE | 3.4 — open |
| OD-12 | Email provider (HTTPS API) for alerts | the operator's choice among transactional providers | 3.2b — open |
