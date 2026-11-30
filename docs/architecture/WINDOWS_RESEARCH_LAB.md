# Windows Research Lab: architecture C and the `techi-wrw-01` worker

> **SUPERSEDED on 2026-11-30.** The operator decided OD-20: TECHI Quant stays Docker-first and a permanent Windows
> research VM is not an approved dependency. Current design: [INTEGRATED_RESEARCH_ENGINE.md](INTEGRATED_RESEARCH_ENGINE.md).
> This file is kept as history. Its job-spec, evidence-bundle and separation rules are reused there where they still apply.

- **Status:** **DESIGN AND PLAN ONLY.** No VM, licence, worker code, schema, route, key or account exists for it.
  Every decision below is **OPEN** (OD-20, OD-21, OD-22 and the agent-level D-A5-01..D-A5-10;
  `work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md`, `parts/agent5_decisions.json`).
- **Basis:** `work/a0-full-system-audit/06_WINDOWS_MT5_INTEGRATION_AUDIT.md` §4–§5,
  `13_WINDOWS_RESEARCH_VM_SETUP_PLAN.md`, `14_WINDOWS_WORKER_POC_DESIGN.md`; `findings.json` M-17, M-18, M-32.
  Network rules, addresses and host detail stay in the restricted evidence (`work/a0-full-system-audit/09_…`) and
  in A0 doc 13 §4; they are summarised here at a safe level.
- **Companions:** [TO_BE_ARCHITECTURE.md](TO_BE_ARCHITECTURE.md), [INTEGRATION_MAP.md](INTEGRATION_MAP.md).
  Phase order: [../roadmap/README.md](../roadmap/README.md) (A3 Windows Research Lab, B3 R6.5 integration).

## 1. Why architecture C

| Option | Summary | Verdict (A0) | Evidence |
|---|---|---|---|
| A | Dedicated Windows VM, native MT5 + MetaEditor | Basis of C step 1 | A0 06 §4.1 |
| B | Linux Docker + Wine + MT5 tester | Compile proven; terminal layer and tester **never ran** under Wine; non-production spike only | A0 06 §2.3, §4.1; A5-F04 |
| **C** | **Hybrid: Linux keeps compile-of-record, Tier-1 twin, reporting and import; one Windows research VM is the only Tier-2 tester worker** | **Recommended** | A0 06 §4.2 |
| D | Operator laptop + ZIP + AQ importer (today) | Rejected as a target: shares the DEMO key, execution EA and account; cannot carry R6.5 volume | A0 06 §4.3; M-17 |

Step 2 (scale-out with more workers or remote tester agents) happens only if measured R6.5 throughput needs it.
The laptop stays a DEMO execution host, **without** research workloads (A0 06 §4.2).

## 2. Topology

```mermaid
flowchart LR
  subgraph MACB["Mac - build host"]
    SRC["Gold Bot source at a commit"]
  end
  subgraph PRODV["Production VM - Agent Quant"]
    LABC["EA lab: Linux compile of record, no network"]
    ALLOW["EX5 allow-list"]
    AQW["Worker endpoints via edge, mTLS + request signature"]
    RDB["research_* tables + content-addressed evidence"]
    CARD["Dashboard: Workers, Queue, Runs"]
  end
  subgraph RVLAN["Dedicated research VLAN"]
    WRW["techi-wrw-01: worker agent, standard non-admin user"]
    SLOTS["Portable MT5 slots 1..N, Strategy Tester only"]
  end
  BRK["Research DEMO account - investor login"]
  SRC -->|"source bundle"| LABC --> ALLOW
  WRW -->|"outbound only: lease, heartbeat, upload"| AQW
  AQW --> RDB --> CARD
  WRW --> SLOTS --> BRK
```

- The connection is **outbound-only** from the worker; AQ never connects to Windows (A0 14 §2).
- The research segment has no route to the gateway link network, the database network or the operator laptop.
  Inbound: only the operator's management path. Outbound default deny, allow-listed to the AQ worker endpoint, the
  broker's DEMO access servers, OS updates, and MetaQuotes LiveUpdate only inside an approved window (A0 13 §4).
- MQL5 Cloud Network, Market, Signals, VPS and `WebRequest` targets are blocked (A0 13 §4; A5-F12).

## 3. Non-negotiable separation from DEMO execution

| Rule | Mechanism | Evidence |
|---|---|---|
| No REAL, no CONTEST | Worker refuses if `ACCOUNT_TRADE_MODE` ≠ DEMO; AQ refuses specs naming a real server | A0 06 §5 |
| No live trading capability | Dedicated research DEMO account with **investor (read-only) password**; `AllowLiveTrading=0`, `AllowDllImport=0` in every generated ini; the research EA trades only under `MQL_TESTER` | A0 06 §5; A0 14 §1 |
| **No DEMO keys** | No DEMO/PAPER HMAC keys, no `auth.json`, no trading password, no execution account; tripwire fails the job if any DEMO folder or key appears | A0 13 §4, §7 |
| No execution EX5 | Allow-list contains research builds only (R5/R6.x/R6.4 execution EAs excluded) | A0 06 §5 |
| No credentials in inis | Broker login entered once by the operator in the GUI; no `[Common]` section | A0 14 §5.3 |
| No cloud or remote agents | `UseLocal=1`, `UseRemote=0`, `UseCloud=0` in every ini | A0 14 §1 |
| No hold-out | AQ, worker and EA each refuse `ToDate` ≥ 2026-08-10 without a one-time operator-signed token | A0 06 §5; D-A5-10; OD-06/07 |
| No arbitrary execution | Closed job-type list; no shell, script, path or free-form command field; no AI-generated command; no remote shell | A0 14 §5.2; A0 13 §7 |

## 4. Identity and authentication

| Element | Design (A0 14 §3) |
|---|---|
| Worker keys | Ed25519 signing key and mTLS client key, both generated on the VM and never exported (OS-protected, worker-user ACL) |
| Enrollment | One-time enrollment code created in the dashboard with admin reauth (password + TOTP); short TTL; stored hashed |
| Approval | Operator compares the key fingerprint on the VM console with the dashboard, approves with reauth; AQ signs the CSR with a **new research CA** (not the mt5 CA), 90 days |
| Per request | mTLS at the edge **and** a signed header over timestamp, nonce, method, path and body hash; clock-skew limit and nonce cache refuse replays |
| Revocation | Certificate and signature refused; existing bundles keep a "signed by a revoked key" label |
| Job authority | AQ signs every job spec with a job-authority key separate from all EA keys; the worker pins its public key. Hold-out or data-export jobs also carry an operator approval token signed off-server |

## 5. Job lifecycle

```mermaid
flowchart LR
  QUE["queued"] --> LEA["leased"] --> RUNN["running"] --> UPL["uploading"] --> VER["verifying"]
  VER --> DONE["completed"]
  VER --> REJ["rejected"]
  RUNN --> FAIL["failed"]
  RUNN --> TOUT["timed_out"]
  RUNN --> CANC["canceled"]
  LEA --> LOST["lost: lease expired, late upload still verified"]
```

- **Lease:** at most one job per free slot; lease TTL = timeout + 15 min, extended by heartbeat (every 30 s).
- **Retries:** automatic (max 2) only for infrastructure failures **before** the tester starts. A started run is evidence:
  no automatic retry; every attempt is recorded and counted (D-A5-05; A0 14 §5.1).
- **Timeout / cancel:** the worker kills the slot's process tree, uploads partial evidence as `timed_out` / `canceled`.
- **Heartbeat** carries state (`idle|busy|draining|quarantined|updating`), slot status, resources and tripwires; the
  dashboard shows *stale* after 3 min and *offline* after 15 min, fail closed (A0 14 §4).

| Job type (closed, versioned) | Purpose |
|---|---|
| `worker.selftest/1` | Hash own binaries; check ACLs, firewall, time, spool; protocol vectors |
| `env.probe/1` | Per slot: trade mode, terminal build, server, masked login, cloud flag; tripwire scan |
| `mql5.compile/1` | Compile a source bundle built by AQ from a Git commit; **cross-check only** |
| `tester.run/1` | Strategy Tester run of an allow-listed EX5 with an AQ-generated set file and ini |
| `history.probe/1` | Earliest real-tick and M1 dates (W3/W4 automation) |
| `artifact.reverify/1` | Re-hash spool copies; re-upload if AQ lacks them |

Deliberately absent: shell, file copy, software install, option changes, broker login, data export, optimization.

## 6. Signed evidence bundles (`techi-research-evidence/1`)

| Class | Content (A0 14 §5.4) |
|---|---|
| Inputs | tester ini, set file, EX5 sha256, tester-file hashes (no EX5 copy: AQ holds the build of record) |
| Native MT5 | native HTML report, tester journal, agent log, terminal log, MQL5 log (portable-mode paths NOT VERIFIED) |
| EA evidence | research run folder: `run.json`, `decisions.csv`, `trades.csv`, `deals.csv`, `equity*.csv` |
| Environment | OS and terminal builds, terminal binary hash, server, company, trade mode, masked login, timing, peak memory, outcome |
| Manifest | canonical JSON with every file's sha256, redactions with raw hashes, tripwires; Ed25519 signature |

AQ verification on upload: strict JSON → signature → file set → bind to job spec, allow-listed EX5 and byte-equal
re-derived ini → `run.json` checks (`qualification` NONE, hold-out boundary not reached) → native report
reconciliation (real ticks, counts, net to the cent) → content-addressed store → `research_evidence` and
`research_runs` rows (A0 14 §6.2). This automates W6 and closes the W8 NOT VERIFIABLE class (A5-F02).

## 7. Compile of record

- The Linux EA lab (Wine MetaEditor, no network) stays the **build of record**; every recorded build compiled 0/0
  (A0 06 §2.3, R5). The Windows compile is a recorded cross-check; equality is not required until determinism is
  known (D-A5-09; A5-F15 NOT VERIFIED).
- PoC build of record: research EA `0193e58c…` from Gold Bot `883cfa0` (A0 14 §9.1).

## 8. Sizing tiers

| Tier | vCPU | RAM | Disk | Parallel slots | Use |
|---|---|---|---|---|---|
| Minimum (PoC) | 4 | 8 GB static | 128 GB fixed VHDX, SSD | 1 | PoC, measurements |
| Recommended (R6.5 P2–P5) | 8 | 16–24 GB | 300 GB + optional 200 GB data VHDX | 3 | Baselines, V/C passes, cost matrix |
| High-performance | 16–24 | 48–64 GB | 1 TB NVMe data + 128 GB OS | 8–12 | Only if measured throughput is insufficient |

Gen-2 VM, Secure Boot, vTPM, static memory, no nested virtualization; one test per portable terminal slot. The
production VM keeps its allocation; do not over-commit its host (A0 13 §1–§2). RAM per slot and tick-cache size are
NOT VERIFIED (measured in the PoC).

## 9. Setup phases (future; each step gated)

| Phase | Content | Gate |
|---|---|---|
| P | Decisions, host capacity, EULA and broker terms, research DEMO account, network segment | operator |
| V | VM creation and OS hardening (disk encryption, allow-listing, standard worker user, firewall), checkpoint | operator + Lead |
| M | MT5 install per slot, investor login, options off, cloud agents off, history probe, checkpoint | operator |
| T | Manual native baseline: S01 July LIVE_PARITY re-run must match the W8 evidence (technical PASS; not operator-accepted) byte for byte | operator |
| W | Worker install, key generation on the VM, enrollment, self-test, PoC jobs, VM export | after the PoC design is approved by the operator (OD-20, OD-21 OPEN) |
| O | Patch and MT5 update windows with a regression job; rotation; decommission; tripwire incident handling | standing |

Source: A0 13 §6.

## 10. Minimal PoC (PoC-1..PoC-8)

Already-recorded, already-seen material only (W8 evidence: technical PASS, not operator-accepted): no new strategy, no new data window, no tuning; July 2026 stays
engineering-only. Runs against a **staging api**, not production (A0 14 §9).

| Step | Expected |
|---|---|
| PoC-1 | Enrollment → register → approval by fingerprint; heartbeat < 60 s; capabilities show builds |
| PoC-2 | Self-test + env probe: tripwires clean, trade mode DEMO, investor login, cloud off |
| PoC-3 | Compile of `TechiScalpResearchEA` from `883cfa0`: 0/0; hash compared with `0193e58c…` |
| PoC-4 | History probe XAUUSD: earliest real-tick date and portable log paths recorded |
| PoC-5 | Tester re-run of S01 LIVE_PARITY July: `trades.csv` / `deals.csv` identical to the W8 evidence or every difference explained |
| PoC-6 | Upload → verify → import: signature, hashes, ini re-derivation, reconciliation MATCH; re-upload is a no-op |
| PoC-7 | Dashboard: worker, job and run cards; native report in a sandboxed viewer |
| PoC-8 | Negative tests: tampered byte, hold-out date, unknown job type or key, non-allow-listed EX5, cancel, timeout, AQ outage, planted DEMO folder → quarantine |

Acceptance: all PASS (PoC-5 may pass with explained differences); no DEMO key, trading password, execution EX5 or
REAL/CONTEST login on the worker; production mt5 service, `ea_*` tables (still 0 rows) and gateway untouched; measurements
recorded. Estimates (not commitments): AQ side 4–6 days, worker 4–6 days, VM 1–2 days, PoC 1 day (A0 14 §9.4).

## 11. Open decisions

| Id | Question | A0 recommended | Status |
|---|---|---|---|
| OD-20 (D-A5-01) | Architecture for automated MT5 research | C, B only as a spike | OPEN |
| OD-21 (D-A5-02, -03, -04, -06) | Placement, Windows edition, broker identity, session model | Same host on a dedicated VLAN if headroom ≥ tier + 20 %; research DEMO with investor password | OPEN |
| OD-22 | Separate DEMO account for Windows EA execution tests | separate account | OPEN |
| D-A5-05 | Parallelism and attempt counting | N portable slots; every started attempt recorded | OPEN |
| D-A5-07 | Evidence storage and backup | content-addressed files + append-only metadata in the existing backup | OPEN |
| D-A5-09 | Compiler of record | Linux lab; Windows cross-check | OPEN |
| D-A5-10 / OD-07 | Hold-out job authority | operator-signed one-time token + reauth | OPEN |
| OD-34 | 2018–2023 XAUUSD M1/tick export on Windows | before any R6.5 build | OPEN |
| OD-06 | Canonical hold-out boundary used by job validation | 2026-08-10T00:00Z | OPEN |

## 12. NOT VERIFIED

**Licensing:**
- Windows guest licence (Server via host Datacenter rights vs Windows 11 with its own licence); Hyper-V host edition.
- MetaQuotes terminal EULA for unattended or automated tester use (never reviewed).
- Broker terms for automated history download and concurrent sessions on one login.

**Capacity:**
- Hyper-V host cores, RAM, storage and free headroom (A5-F14).
- RAM per terminal slot and tick-history size for 2018–2026; single-run duration.

**Technical:**
- Unattended run in session 0 vs an auto-logon console session (D-A5-06).
- An investor login downloading tester history.
- Several concurrent terminals logged into one DEMO account.
- Portable-mode tester and agent log paths.
- `Visual=0` giving results equal to the operator's visual runs.
- The deployed edge image supporting client-certificate auth without a rebuild.
- IC Markets real-tick depth before 2024.
- EX5 compile determinism between Linux and Windows.
- Which EX5 ran S01/S02 on the laptop.

Sources: A0 06 §7; A0 13 §1, §3; A0 14 §2, §5.4, §9.4; `findings.json` `not_verified`.
