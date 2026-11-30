# Integration map: Agent Quant ⇄ Gold Bot ⇄ Windows MT5

- **Status:** documentation of existing contracts and of **proposed** integrations. Proposed items are design only;
  nothing here is implemented, configured or approved. All OD decisions are OPEN.
- **Basis:** `work/a0-full-system-audit/06_WINDOWS_MT5_INTEGRATION_AUDIT.md`, 08 §6, 12, 14, 15, `findings.json`;
  AQ `techi/v0351-release` @ 1a21bd9; Gold Bot `techi/ea-proscalp-r6.4` @ dc32283.
- **Gold Bot side:** see the Gold Bot repository `docs/GOLD_BOT_INTEGRATION.md` and `docs/GOLD_BOT_PROJECT_STATE.md`
  (Agent 5 deliverables). This map covers the AQ view and the shared contracts.

## 1. Roles of the two repositories

| Repository | Role | Holds | Evidence |
|---|---|---|---|
| Agent Quant (`techi-agent-quant`) | Control plane: strategy versions, assignments, portfolios, risk policy, PAPER, factory, dashboard, gateway | `maq_core.ea_protocol`, migration 0014 `ea_*`, EA importer, routes, gateway file bridge | A0 06 §2.1 |
| Gold Bot (`techi-gold-bot`) | MQL5 EAs and their packaging: Strategy EA (PAPER), R5 DEMO execution, R6.x scalping, R6.3 research EA, lab tooling | EA source, package builders, PS 5.1 installers, protocol test fixtures | A0 06 §2.5, §3 |

Both repositories are private; all local branches equal GitHub since Stage 3 (brief §2).

## 2. Shared contracts

| Contract | Where | State | Evidence |
|---|---|---|---|
| `techi-ea-manifest/1`, `techi-ea-command/1`, `techi-ai-context/1`, `techi-ea-status/1` (canonical JSON, sha256 digest, HMAC-SHA256, 7-day validity, `account.kind` = `demo` only) | AQ `packages/maq-core/src/maq_core/ea_protocol.py`; spec `work/specs/TECHI_EA_PROTOCOL_V1.md` (outside Git) | exists_in_source, tested, deployed in api d615606b; **not configured** | A0 06 §2.1 |
| Protocol test vectors | AQ `tests/fixtures/ea_protocol_vectors.json` (sha256 `ec6e1054…`, equal to the spec copy); Gold Bot `tests/fixtures/strategy_ea/protocol/ea_protocol_vectors.json` (sha256 `8bb0b165…`) | Gold Bot file records `imported_from` = the spec file `ec6e1054…`; the only difference is the synthetic published test key encoded as `key_bytes` instead of `key_hex`. All other content is identical (JSON comparison by Agent 3, 2026-11-28) | this document; brief §2 Stage 3 (synthetic vectors) |
| Research run folder `techi-research-run/1` | Gold Bot research EA `TechiScalpResearchEA` | exists_in_source, used in W5–W8 | A0 06 §2.7 |
| Package provenance (`PROVENANCE.json`, `SHA256SUMS` / `INVENTORY.sha256`) | Gold Bot `build_*_package.py` | built; unsigned; news calendar recorded by sha256 only (A5-F13) | A0 06 §2.7 |
| Proposed `techi-research-job/1`, `techi-research-evidence/1` (Ed25519) | AQ + worker, one shared generator in `maq_core` | design only | A0 14 §5 |
| Proposed `techi-span/1`, `techi-trial-lesson/2`, `techi-hypothesis/1`, `techi-prereg/2`, `techi-cost-model/1` | AQ | design only | A0 15 §4, §7, §8, §11 |

**Reuse rule (A0 06 §3 R1, R12):** reuse `canonical_bytes`, `strict_loads` and the stamp helpers as is. Do **not** reuse
the EA HMAC `sign`/`verify` or the manifest grammar for research; evidence signing must be asymmetric.

## 3. The EA bridge (deployed, inert)

```mermaid
flowchart LR
  API["AQ api: portfolios, assignments, manifest body"] --> GWB["Gateway file bridge: adds seq, issued_at, HMAC"]
  GWB --> FILES["Terminal data folder: manifests, commands"]
  FILES --> SEA["TECHI Strategy EA in production terminal - NOT INSTALLED"]
  SEA --> TEL["status + ledger JSONL"]
  TEL --> IMPEA["EA importer, idempotent"] --> EADB["ea_* tables - 0 rows"]
  KEY["HMAC key file"] -.->|"NOT MOUNTED"| GWB
```

- Built for **EA PAPER inside the production Wine terminal** (virtual ledger). It was not built for Windows research or
  for DEMO execution (A0 06 §2.1 conclusion).
- Inert today: no HMAC key mounted, the EA compose overlay is not among the running compose files, no EA installed,
  all five `ea_*` tables 0 rows, writes refused (A0 06 §2.1; A5-F05). Importer runtime activity: NOT VERIFIED.
- Enabling it needs a separate key decision and release; it is a Gold Bot B6 / AQ A4 item (`roadmap.json`).

## 4. Signed manifests and keys

| Artefact | Signing today | Target | Evidence |
|---|---|---|---|
| EA bridge manifests / commands | HMAC by the gateway; api never holds the key | unchanged when enabled | A0 06 §2.1 |
| DEMO execution authorisations (R5/R6.x) | Created and signed on the Windows laptop; key custody open (A6-16, restricted) | Asymmetric key on an operator device; EA holds the public key only (OD-A6-11, OPEN) | A0 11 §4; A6-16 |
| Research evidence ZIPs | None; ZIP sha256 sent out of band; `RUN_SHA256.txt` self-attested | Worker Ed25519 signature over a canonical manifest | A5-F06; A0 14 §5.4 |
| Research jobs | n/a (manual GUI) | AQ job-authority key (separate from all EA keys); operator token for hold-out or data export | A0 14 §3 |

## 5. `ea_*` tables: never a trial

- Tables: `ea_portfolios`, `ea_assignments`, `ea_events`, `ea_status_snapshots`, `ea_trades` (migration 0014).
  Append-only triggers on four of them; TRUNCATE triggers NOT VERIFIED (A0 06 §2.1).
- Semantics: `ea_trades` are "never a Strategy Factory trial, never counted in DSR" (`packages/maq-api/src/maq_api/db/migrations/versions/0014_ea_portfolios.py:17-19` at 1a21bd9; A0 06 cites `:15-18`).
- **Rule:** research runs and DEMO evidence never go into `ea_*`. `TECHI_QUANT_IMPROVEMENT_PLAN` P1-1 ("or `ea_*`") is
  contradicted and resolved in favour of `research_*` (C-13, A5-F10, M-19).

## 6. DEMO account sharing

- The production gateway and every Windows EA use the same IC Markets DEMO account `*****361`
  (A0 06 §2.4; A0 11 §1).
- Effects: Windows DEMO orders appear as foreign activity in AQ broker views and in AI prompts; research and execution
  share one blast radius (M-09, M-17).
- Target: a separate DEMO account for EA execution tests (OD-22) and a separate research DEMO account with investor
  login for manual native research runs ([INTEGRATED_RESEARCH_ENGINE.md](INTEGRATED_RESEARCH_ENGINE.md) §5). The research DEMO identity (D-A5-04, formerly under OD-21) carries over as OPEN; folding it into OD-22 is a proposal pending the operator.

## 7. Evidence ingestion and research orchestration (proposed)

```mermaid
flowchart LR
  AQJ["AQ: signed job spec"] --> Q["research_jobs queue"]
  Q -->|"lease (internal)"| W["research-engine container; manual Windows package for W-1..W-4"]
  W --> B["Signed bundle techi-research-evidence/1"]
  B -->|"upload (dashboard reauth)"| V["Verify: size, strict JSON, package nonce, file hashes"]
  V --> BIND["Bind: job spec hash, allow-listed EX5, re-derived tester ini"]
  BIND --> REC["Reconcile: run.json vs native report vs trades.csv"]
  REC --> STORE["Content-addressed blob + research_evidence row"]
  STORE --> RUN["research_runs row: qualification NONE, external trial"]
  RUN --> LED["Trial ledger v2, counted in N"]
  RUN --> CARD["Dashboard: Packages, Research runs"]
  DEMOZ["DEMO ledger export"] -->|"import, never a trial"| DEMOREC["DEMO evidence records"]
```

- Proposed tables (A0 14 §6.1): `research_workers`, `research_worker_events`, `research_jobs`, `research_job_events`,
  `research_evidence`, `research_runs`. Append-only except worker state and heartbeat; a downgrade refuses while rows exist.
- Interim path (D7-04, OPEN): a host CLI import of signed ZIP manifests before the worker API exists. A0 08 §6.3.7 names
  its table `worker_evidence`; A0 14 names it `research_evidence`. **Reconcile to `research_evidence`** before any migration.
- External trial import for existing R6 ZIPs (A0 15 §6.2, LL-2): verify `RUN_SHA256.txt`, store files by sha256, one
  external trial per run, VISUAL and ABORTED runs counted.
- The derived TECHI report is generated on the AQ side and stored as a derived artefact, never as evidence (A0 14 §6.2 step 7).

## 8. Dashboard integration (Control Center)

| Increment | Integration content | Backend need | Fixes / findings |
|---|---|---|---|
| UI-1 | `/control-state` ribbon: AI loop, EA INERT, MT5 DEMO, approvals, release | 1 read route | A7-01, A7-02, M-21 |
| UI-2 | Nav groups and redirects; one MT5 status component; ledger glossary | none | A7-04..A7-06 |
| UI-3 | Governance (v03.5.1), Trade History, AI Usage & Cost, Release page | release manifest, audit timeline | A7-09, A7-13 |
| UI-4 | Windows Workers, EA packages, Learning Center, Data Center, extended Health | evidence import + table, lessons route, provenance summary, backup probe | A7-03, A7-12, M-19 |

Rules: one dashboard, effective state first, inert is a state, no write path to Windows except job creation (admin
reauth) and cancel (A0 08 §5; A0 14 §6.3). OD-26 is OPEN. A0 08 §6.5 still cites the "F17-baseline rollback rule";
that rule is obsolete (M-22, OD-13).

## 9. Learning loop data flow

```mermaid
flowchart LR
  SPAN["Span registry D / V / C / H / F"] --> LB["Lesson builder: re-run, digests must match"]
  TR["Factory trials + imported MT5 runs"] --> LB
  LB --> TG["Tier-G lessons, D spans only"]
  LB --> TX["Tier-X diagnostics, quarantined"]
  TG --> HYP["Hypothesis registry + QA"]
  HYP --> GEN["AI generator, firewall: D-class only"]
  GEN --> PRE["Pre-registration v2 + power, operator sign-off"]
  PRE --> VAL["Validator: V once, C veto, H once with token"]
  VAL --> TR
  TX -.->|"never to generator"| GEN
```

Source: A0 15 §4–§12. Every evaluation is a trial (P4); N_raw stays binding (OD-17).

## 10. Leakage boundaries

| Boundary | Today | Target control | Evidence |
|---|---|---|---|
| Protected hold-out | Three boundaries in use (brief 2026-08-10, EA 2026-08-11T00:00Z, AQ 01:30Z); never evaluated nor used for selection, but **not untouched** (I-01, I-08) | One constant (OD-06), sealed custody (OD-07), one look per token counted in N | C-02; M-10 |
| Generator firewall | In-sample blocks only; sound in current code | Span assertion, de-quoted marker scan over V/C/H, preview equals sent | A0 05 §0 item 5; A0 15 §5.3 |
| Factory OOS window | Reused by 4 campaigns; July 2026 inside it | Reclassified as C (seen confirmation) | M-13; OD-18 |
| MT5 history cache on any research terminal | Contains post-2026-08-10 data | Job date bounds + EA guard + AQ never imports bars | A5-F18 |
| Human channel | Operators and agents saw V/C results | `selection_informed_by` mandatory; next V unseen by anyone | A0 15 §5.1 |
| LLM pre-training exposure | Not recorded | `llm_exposure` per span; forward data before any DEMO step | A0 15 §4 |
| DEMO evidence | Not imported | Imported as DEMO evidence, never a trial | A0 12 §3 |
| Mac custody | Post-boundary XAUUSD files on the Mac | Delete with recorded hashes after sealing (OD-07) | M-10 |

## 11. Gap list

| Gap | Finding ids | Roadmap phase | Decisions |
|---|---|---|---|
| No operational AQ ⇄ EA connection; bridge inert | M-19, A5-F05, A1-F08 | A4, B6 | EA key decision |
| Research evidence not bound to binary and environment | M-18, A5-F02, A5-F15 | A3 | OD-15 |
| Manual ZIP transport, self-attested hashes, backslash paths | A5-F06 | A3, A4 | D7-04 |
| Manual GUI tester; no parallelism | A5-F07, A5-F08 | A3 | D-A5-05 |
| Research and DEMO on one Windows laptop; host hardening open | M-17, A5-F01 | — (new owner disposition; not closed by A3 after OD-20) | OD-22 |
| Shared DEMO account `*****361` | M-09 | A3, B2 | OD-22, OD-28 |
| Research storage wrongly allowed in `ea_*` | A5-F10, C-13 | A4 | — |
| Table naming `worker_evidence` vs `research_evidence` | this document (A0 08 §6.3.7 vs A0 14 §6.1) | A4, A8 | — |
| Engine only on the Mac; no second runner | M-11, A4-F12 | A5, A6 | OD-09 |
| Hold-out boundary and custody | M-10, C-02 | A2a | OD-06, OD-07, OD-08 |
| Two research lines, two ledgers, two cost models | M-26, M-27, W8 QA-03 | A5 | OD-17, OD-33 |
| R6 run list missing for scalping-family N | W8 QA-03 (A0 05 §8) | A5 | operator input |
| Unsigned news calendar | A5-F13 | A6 | — |
| MQL5 Cloud / remote agents not pinned off | A5-F12 | A3 | — |
| DEMO signing-key custody | A6-16 | B5 | OD-A6-11 |
| Database role privileges weaken append-only evidence | M-07 | A2b | OD-32 |
| R6.4 DEMO-path defects | M-16, A5-F17 | B1 | OD-14 |
| No dashboard view of workers, packages, lessons | M-19, A7-03, A7-12 | A8 | OD-26 |
