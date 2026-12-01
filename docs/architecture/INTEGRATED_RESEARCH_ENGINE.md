# Integrated Research Engine (phase A3): Docker-first

- **Status:** **DESIGN AND PLAN ONLY.** The operator architecture decision is recorded ([OD-20](../phase-3/DECISIONS.md#od-20),
  2026-11-30). Nothing described here is built, deployed or approved for implementation. No Windows VM is provisioned.
- **Replaces:** the architecture C design in [WINDOWS_RESEARCH_LAB.md](WINDOWS_RESEARCH_LAB.md) (dedicated Windows
  research VM `techi-wrw-01` with a pull worker). That file is kept as history.
- **Phase id:** A3 is unchanged. Its title changes from "Windows Research Lab" to "Integrated Research Engine".
- **Companions:** [TO_BE_ARCHITECTURE.md](TO_BE_ARCHITECTURE.md), [INTEGRATION_MAP.md](INTEGRATION_MAP.md),
  [../roadmap/README.md](../roadmap/README.md), [../PENDING.md](../PENDING.md#a3-integrated-research-engine).

## 1. Operator decision (2026-11-30)

| Statement | Effect on the plan |
|---|---|
| TECHI Agent Quant remains a centralized, Docker-first, integrated trading and research platform | Research, strategy generation, learning, AI, evidence ingestion and orchestration are TECHI Quant services in its Compose project |
| A permanent dedicated Windows Research VM is not an approved architectural dependency | OD-20 is decided (labelled option D by this plan). OD-21 (VM placement) is superseded. No phase depends on a Windows VM |
| Windows may be used by the operator for manual native MT5 testing, EA compilation, Strategy Tester validation and compatibility tests when required | Native Windows becomes a manual, operator-run test bench fed by AQ-built packages; its evidence is imported into AQ (§5) |

**Unchanged:**
- phase ids and every decision gate;
- the hold-out boundary rule and custody decisions (OD-06, OD-07 OPEN);
- the trading locks: `BROKER_WRITES_LOCKED=True`, DEMO writes False, REAL and autonomous DEMO locked.

**Not decided by this record:**
- OD-09 (where the research engine and hold-out evaluator run) stays OPEN. The Docker-first direction favours
  Docker services of TECHI Quant; the OD-09 options are to be re-confirmed by the operator.
- The research DEMO identity (D-A5-04, investor login, formerly under OD-21) stays OPEN.
- OD-22 (separate DEMO account for Windows EA tests) stays OPEN.

## 2. What stays integrated in TECHI Quant

| Capability | Today | Docker-first target | Reuse |
|---|---|---|---|
| Backtest engine (`engine.py`, `backtest.py`, `protocol.py`) | Mac development branches only; absent from every release image (M-11) | `research-engine` image, network none, CPU and memory limits, pinned digest; runs typed jobs | Code reused unchanged; must reproduce recorded trial digests |
| Hold-out evaluator (`holdout_eval.py`) | v03.5.1 promotion branch only | Ephemeral one-shot container, network none, sealed read-only input, one signed token per look (OD-07, OD-09) | Reused |
| Strategy generation, candidates, campaigns | api host commands | Unchanged, inside the api | Reused |
| Learning Loop v2 (A5) | Designed | Services in the same Compose project | New, A5 |
| AI agents, fusion, PAPER | api | Unchanged | Reused |
| Research orchestration | None | `research_jobs` queue in the api; the engine container leases jobs on the internal network only | New |
| Evidence ingestion | None (`ea_*` empty and unsuitable, M-19) | `research_*` append-only tables + importer (A4) | New, A4 |
| MQL5 compile of record | EA lab: Wine MetaEditor build 6328, no network, every build 0 errors / 0 warnings | `ea-build` job using the same lab image; output EX5 registered in an allow-list | Reused |
| Native broker data | Gateway serves quotes and bars read-only | Read-only exports through gateway routes; no research job runs inside the production gateway container | Reused, read-only |
| Dashboard | A8 | Research runs, packages, imports and evidence cards | Extended |

Research containers hold no broker write path, no DEMO key, no MT5 trading password and no production secret
beyond their own database role (after the A2 role split, OD-32).

## 3. Evaluation of the existing Docker/Wine MT5 components

Evidence: A0 06 §2.3 and §4.1, A5-F04, A8 inventory, `docker/mt5/`, `services/mt5-gateway/`.

| Capability | Component | Evidence | Verdict for research |
|---|---|---|---|
| Live quotes, bars, account kind, symbol specification | Production gateway: MT5 terminal + Windows CPython under Wine, read-only root, all capabilities dropped | Operational in production | **Reusable** read-only. Research reads through gateway routes. Research must not share the production terminal's process or login |
| Python strategy backtests | Factory engine | 270 recorded runs, deterministic digests | **Reusable**. This becomes the primary research path, in Docker |
| MetaEditor compile | EA lab image (Wine) | Every recorded build 0 / 0 | **Reusable** as the compile of record |
| MQL5 programs running in a Wine terminal (scripts, native export) | EA lab terminal; production terminal has no TECHI EA | The offline lab terminal layer never ran (A0 06 §2.3) | **NOT VERIFIED**. A spike may test the native export script on DEMO only |
| Strategy Tester (single test) under Wine | EA lab terminal | Never ran | **Not available.** An optional non-production spike is accepted only if S01 July `trades.csv` and `deals.csv` reproduce the native Windows run byte for byte (A5-F04) |
| Strategy Tester optimization / agents | none | — | Out of scope. MQL5 Cloud and remote agents stay disabled |

## 4. Capabilities that genuinely need native Windows

Only these remain on native Windows, run manually by the operator:

| Id | Capability | Why Docker cannot carry it today | Used by |
|---|---|---|---|
| W-1 | Native Strategy Tester runs of record for MQL5 EAs (research EA regression, W8-type evidence) | The Wine tester never ran; parity unproven | B3, W8 closure (OD-15), EA-LAB ToDate re-test |
| W-2 | Native DEMO EA execution acceptance: install, restart, single instance, emergency stop, W12 expiry drill | Needs the real Windows terminal behaviour on a DEMO account | B2 W9–W13 (OD-14, OD-22, separate W12 approval) |
| W-3 | Windows compile cross-check (EX5 determinism vs the Linux compile of record) | Different MetaEditor host | Occasional, before a package of record |
| W-4 | Windows tooling compatibility: PowerShell 5.1 installer and collector scripts, Windows paths, terminal build and LiveUpdate behaviour | Windows-only runtime | B1/B2 packages |

The following do **not** need Windows: strategy generation, Python backtests, learning, AI, evidence ingestion,
orchestration, the compile of record, reporting and the dashboard.

## 5. Manual Windows test package and evidence import

### 5.1 Package `techi-windows-test-package/1` (built in Docker by AQ)

| Content | Rule |
|---|---|
| EX5 | From the `ea-build` compile of record only, and present in the allow-list. Research packages never contain an execution EX5 |
| Tester `.ini` and `.set` | Generated from the job spec. `UseLocal=1`, `UseRemote=0`, `UseCloud=0`, `AllowLiveTrading=0`, `AllowDllImport=0`; no `[Common]` section and no credentials. `ToDate` before the protected boundary (reader cut-off 2026-08-10T00:00Z until OD-06), unless a one-time operator-signed hold-out token is attached (OD-07, OPEN; no token mechanism exists yet) |
| Runner and collector | PowerShell 5.1, read-only toward the terminal configuration; no network calls |
| Manifest | Package id, job spec hash, one-time nonce, SHA-256 of every file, expected evidence list, operator checklist |
| Never included | DEMO or PAPER HMAC keys, `auth.json`, trading passwords, account numbers, protected hold-out data |

Execution acceptance (W-2) uses a separate package type, `techi-demo-acceptance-package/1`, built under B1/B2
approvals. Its evidence is never counted as a research trial.

### 5.2 Operator steps (manual, when required)

1. Download the package from the dashboard (admin reauth) and verify the manifest checksums.
2. Run it in a portable MT5 copy. For research, log in to a DEMO account with the investor (read-only) password
   (account per OD-22 / D-A5-04, both OPEN; none approved).
   Keep research and DEMO execution runs serialized on the shared laptop (M-17).
3. Run the collector. It writes a `techi-research-evidence/1` bundle with: `run.json`, `trades.csv`, `deals.csv`,
   the native tester report, the Journal and tester logs, Settings, the terminal build, the EX5 hash, the `.ini`,
   the package manifest and `SHA256SUMS`. Entry names use forward slashes.

   Implementation (IRE-4, 2026-12-01; [WINDOWS_TEST_PACKAGE.md](WINDOWS_TEST_PACKAGE.md)):
   - the collector writes `techi-windows-evidence-collection/1`, which holds the native files byte for byte and lists
     the missing evidence;
   - AQ seals it into the `techi-research-evidence/1` bundle (`windows_package seal`), so the operator never computes
     a manifest.

### 5.3 Import into AQ (implemented in A4)

1. Upload through the dashboard (admin reauth) or the host CLI. Size, ratio and entry-count limits apply (A6-20).
2. Verify strict JSON and every file hash. The nonce must match an issued, unused package.
3. Bind the bundle: the EX5 is in the allow-list, the `.ini` re-derived from the job spec matches, and `ToDate`
   passes the hold-out check.
4. Reconcile `run.json`, the native report and `trades.csv`.
5. Store a content-addressed blob plus append-only `research_evidence` and `research_runs` rows. Every run is counted
   as a trial in N (trial ledger v2). A result is a record, never a permission.

**Required negative tests:** a tampered file, a reused nonce, an unknown EX5, an `.ini` reaching the hold-out, a
DEMO key or `auth.json` inside the bundle, and backslash entry names.

## 6. A3 deliverables and acceptance (replaces PoC-1..PoC-8)

| Id | Deliverable | Acceptance |
|---|---|---|
| IRE-1 | `research-engine` image with the engine, backtest and protocol modules | Reproduces the recorded result digests of selected campaign trials on seen data, byte for byte |
| IRE-2 | `research_jobs` queue and job spec schema with hold-out refusal | Schema and negative unit tests (hold-out job, unknown job type, free-form command field) |
| IRE-3 | `ea-build` job on the EA lab image and the EX5 allow-list | **Revised 2026-12-01 (operator):** a successful MetaEditor 6328 compile with network none; artifact-specific integrity (exact SHA-256 for distribution, installation and evidence); immutable build provenance (source, dependency, compiler, image, Wine prefix and EX5 hashes); functional validation before any rebuilt EX5 is promoted. Byte-for-byte rebuild equality is no longer required, but it is recorded: NOT MET (`0629955b` vs `11ad7e4d`), functional equivalence NOT VERIFIED, cause not established ([evidence](../evidence/ire3/IRE3_LAB_REBUILD.json)) |
| IRE-4 | Manual Windows package builder, checker and PowerShell 5.1 collector | Package checker PASS; collector lint PASS |
| IRE-5 | `techi-research-evidence/1` specification, consumed by the A4 importer | Fixture bundles pass; every negative test in §5.3 is refused |
| IRE-6 | Optional Wine Strategy Tester spike, non-production | PASS only on byte-identical S01 July output; otherwise recorded FAIL, and W-1 stays manual. **Done 2026-12-01: FAIL recorded**, because the tester refuses to start without an account |
| IRE-7 | `EA-LAB` ToDate re-test: one manual native run printing the first and last bar times | Recorded verdict. **Done 2026-12-01:** ToDate is exclusive (`[FromDate 00:00, ToDate 00:00)` server time); sealed evidence `a55f0b79…`, [IRE7_ACCEPTANCE.json](../evidence/ire7/IRE7_ACCEPTANCE.json) |

Phase acceptance: IRE-1 to IRE-5 PASS and IRE-7 recorded. IRE-6 is recorded either way. **2026-12-01:** IRE-6 recorded FAIL (the tester needs an account and broker data; [IRE6_RESULT.json](../evidence/ire6/IRE6_RESULT.json)), and A3 is COMPLETE (CONDITIONAL PASS, development only). The condition: IRE-1 campaign-digest reproduction waits for OD-07. No Windows VM exists, and no
research container or package holds a DEMO key.

## 7. Technical limitations

- **Native tester throughput:** manual Windows runs do not scale to R6.5 Tier-2 volume (A5-F07). R6.5 must rest on
  the Docker Python engine (Tier-1). Native runs become sampled validation, unless IRE-6 passes.
- **Wine Strategy Tester:** unproven. If IRE-6 fails, every MQL5 tester verdict of record stays manual and slow.
- **Compile determinism:** Linux and Windows EX5 equality is unproven until W-3 is recorded.
- **M-17 is not closed by A3 any more.** The operator laptop still hosts both manual research and DEMO execution.
  Mitigations: package rules (§5.1), serialized runs, and a separate DEMO account (OD-22, OPEN). M-17 needs a new owner
  decision. It is recorded as open risk in SECURITY_AND_RISK.
- **Origin authentication** of manual bundles rests on dashboard reauth plus the one-time nonce. No worker key exists.
  An operator signing key for bundles is an option for a later decision.
- **Host capacity:** research containers run on, or next to, the production host. Placement (OD-09) and a capacity
  check come before IRE-1 runs at volume, so that research cannot starve production.
- **Engine not in releases:** IRE-1 packages the engine for research only. It does not settle how v03.5.1 Part B gets
  an engine (G5).
