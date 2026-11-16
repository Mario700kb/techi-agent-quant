# R5-H2-A — Existing Architecture Audit (Linux MT5/Wine and Demo Trading Readiness)

> **Historical record (2026-11-16).** The baseline below says that H1 was "not pushed". H1
> `73e8125` was pushed and validated by CI in H3-A (`H3_A_REVIEW.md`). The audit's Linode and
> ZeroTier context is superseded by the on-premises, LAN-only design (ADR-0017 Revision 1).
> Every capability classification and every finding H2-F01 … F15 refers to the code at
> `73e8125` and stays valid. The original text below is unchanged; one line reference was
> corrected in the Git closeout (F-1).

- **Phase:** R5-H2 (audit and design only). No code, commit, push, deployment, Linode, NPM,
  broker write or paid AI call was made.
- **Date:** 2026-11-16
- **Baseline (verified before any work):** branch `techi/development`, HEAD
  `73e81254f5d3b3d1ca155bb1f6131eb2554d3a6c` (H1, local, **1 commit ahead of
  `origin/techi/development`, not pushed**). GitHub CI has **not** validated H1; the last green
  CI is on `a6f7600` (R5-F). Untracked at start: `docs/phase-3/H1_REVIEW.md`,
  `R5F_CI_RECOVERY_REPORT.md`, `R5G_DEPLOYMENT_BLOCKERS_REPORT.md`. These were not modified.
- **Method:** the code was read directly. A capability counts as IMPLEMENTED only when code and
  tests exist for it. Documentation alone gives DESIGN ONLY.

## Classification legend

| Label | Meaning |
|---|---|
| **IMPLEMENTED** | Code and tests exist in the repository at `73e8125` |
| **PARTIAL** | Some code exists, but it is missing parts this target needs |
| **DESIGN ONLY** | Described in docs/ADRs; no code |
| **MISSING** | Neither code nor design |
| **BLOCKED** | Code or design exists, but a governance gate or an external fact prevents use |

Evidence labels: **Verified** (read in the code or test at this HEAD), **Documented** (stated
in a repository document, not re-proved here), **Unverified** (an assumption that needs a test
or a measurement).

---

## 1. MT5 integration

| # | Capability | Status | Evidence |
|---|---|---|---|
| 1.1 | `Broker` protocol and contract suite | IMPLEMENTED | `packages/maq-brokers/src/maq_brokers/base.py`, `testing.py` (`BrokerContract`); tests in `packages/maq-brokers/tests/` |
| 1.2 | `Mt5Broker` adapter over the official `MetaTrader5` package | IMPLEMENTED (Windows only) | `packages/maq-brokers/src/maq_brokers/mt5.py:145-225`. It imports `MetaTrader5` lazily (`:198-206`) and runs every call on **one worker thread** (`:166`, `:608-613`) |
| 1.3 | Read paths: account, ticks, bars, symbols, positions, working orders, closed trades | IMPLEMENTED | `mt5.py:227-360`; gateway routes `services/mt5-gateway/src/maq_mt5_gateway/app.py:259-329` |
| 1.4 | Server-time offset (manual / `auto`) | IMPLEMENTED | `mt5.py:184-192`; `services/mt5-gateway/src/maq_mt5_gateway/cli.py:60-90`, `clock.py` |
| 1.5 | Deal-history polling → `OrderFilled`/`PositionClosed` events | IMPLEMENTED | `mt5.py:556-600`; gateway long-poll `/events` `app.py:360-366` |
| 1.6 | Idempotency by client order id in the MT5 comment (≤ 31 chars, prefix match ≥ 12) | IMPLEMENTED | `mt5.py:140-142`, `:381-384` (`submit` calls `find_order` first), `:430-455` |
| 1.7 | `order_check` before `order_send`; filling-type fallback only on `INVALID_FILL` | IMPLEMENTED | `mt5.py:658-697` |
| 1.8 | Unknown outcome (`None`, retcode 10012/10031) raised as `BrokerConnectionError`, never resent | IMPLEMENTED | `mt5.py:81`, `:684-697` |
| 1.9 | `Mt5GatewayBroker` HTTP client (bearer token, TLS verify / CA pin option) | IMPLEMENTED | `packages/maq-brokers/src/maq_brokers/gateway.py:66-120`, `:262-316` |
| 1.10 | API uses the gateway only through `ReadOnlyBroker` | IMPLEMENTED | `packages/maq-api/src/maq_api/services/market.py:57-58`, `:196-205`; `packages/maq-brokers/src/maq_brokers/safety.py:65-125` (the class has no write methods) |
| 1.11 | MT5 on Linux (Wine) | **DESIGN ONLY / BLOCKED** | No Wine/Xvfb file is tracked (`git ls-files | grep -i -E 'wine|xvfb'` is empty). Design: `docs/phase-3/MT5_CLOUD_OPTIONS.md` §3–3.1 calls it "not production-ready", a PoC on a **disposable** VM. Governance: D-34 (`DECISIONS.md:451-457`), ADR-0004 |
| 1.12 | `MetaTrader5` Python package on Linux | **BLOCKED** (platform) | `services/mt5-gateway/pyproject.toml`: `MetaTrader5>=5.0.5509; sys_platform == 'win32'`; `uv.lock:1111,1120`. The package needs a Windows Python, which under Wine means a Windows interpreter inside the prefix |

## 2. Windows gateway assumptions

These are hard assumptions in the code, each Verified, that a Linux/Wine design must keep or
replace:

| # | Assumption | Where | Impact on Linux/Wine |
|---|---|---|---|
| 2.1 | The gateway CLI is described as "next to a MetaTrader 5 terminal (Windows)" | `cli.py:1` | It is reused unchanged under Wine's Windows Python (variant B1) |
| 2.2 | `--terminal` defaults to auto-detect; README uses `C:/Program Files/...` | `cli.py:95`; `services/mt5-gateway/README.md` | Under Wine: a `C:\` path inside the prefix (`drive_c`) |
| 2.3 | Bind policy: loopback or one private address; `0.0.0.0`/`::`/public refused | `cli.py:35-57` | Fits a container IP on an internal Docker network (172.16/12 is allowed) |
| 2.4 | DEMO-only at start-up: exit code 3 on a non-DEMO account | `cli.py:157-165` | A supervisor or restart policy must not loop on exit 3 (see H2_MT5_WINE_DESIGN §6) |
| 2.5 | Token from env `MAQ_GATEWAY_TOKEN`, ≥ 16 chars | `cli.py:33`, `:114-117`; `app.py:168-169` | Env-based secret: conflicts with D-32 (secrets are files) for a cloud container. A `*_FILE` variant is needed (WS-4) |
| 2.6 | MT5 password from env `MAQ_MT5_PASSWORD` | `cli.py:138` | Same D-32 conflict; and D-08 says the MT5 password stays on the gateway host |
| 2.7 | Windows launch scripts | `scripts/windows/Start-TechiGateway.ps1`, `Start-TechiDashboard.ps1` | No Linux equivalent exists |
| 2.8 | Topology label `split` (gateway on Windows) for the cloud | `compose.linode.yaml` (api env `MAQ_DEPLOYMENT_TOPOLOGY: split`, comment "the MT5 gateway stays on Windows (D-54)") | A co-located gateway changes the topology (needs a new value; `services.runtime` must not hard-code roles, per CLAUDE.md) |
| 2.9 | The link to the gateway goes over ZeroTier, and gateway TLS + certificate pinning are **recommended** because of the rogue-member risk | D-54 (`DECISIONS.md:909+`) mitigation 4 | A same-VM internal Docker network removes the ZeroTier hop for MT5 traffic |

## 3. Order execution code

| # | Capability | Status | Evidence |
|---|---|---|---|
| 3.1 | One execution authorization boundary | IMPLEMENTED | `packages/maq-core/src/maq_core/safety.py:155-221` (`evaluate_write`, `require_broker_write`) |
| 3.2 | `BROKER_WRITES_LOCKED: Final = True` (code constant) | IMPLEMENTED, **must stay** | `safety.py:46`; `tests/test_execution_lockdown.py:140` asserts it |
| 3.3 | DEMO-only, positive SL and volume, symbol required (evaluated even when unlocked) | IMPLEMENTED | `safety.py:169-190`; tests `test_execution_lockdown.py:169-205` |
| 3.4 | Gateway write routes answer 403 `execution_locked` | IMPLEMENTED | `app.py:225-228`, `:331-358`; `services/mt5-gateway/tests/test_gateway_readonly.py:78` |
| 3.5 | `OrderManager`: authorize → persist `OrderRequested` → send; idempotent by client id; unknown outcome → `find_order` | IMPLEMENTED | `packages/maq-engine/src/maq_engine/orders.py:163-204`, `:403-456`, `:509-543` |
| 3.6 | Reconciliation (orphans, closes while away) | IMPLEMENTED | `orders.py:321-386` |
| 3.7 | Hash-chained append-only event store | IMPLEMENTED (**SQLite file**) | `packages/maq-engine/src/maq_engine/store.py:80-129` (`sqlite3`, WAL, `synchronous=FULL`) |
| 3.8 | `ExecutionPipeline` (proposal → kernel → orders) | IMPLEMENTED (not used by the API) | `packages/maq-engine/src/maq_engine/pipeline.py:56-199` |
| 3.9 | Legacy executor `_order_send` guarded | IMPLEMENTED | `execution/mt5_executor.py:17`, `:64`; `test_execution_lockdown.py:318` ("exactly one order_send call and it is guarded") |
| 3.10 | `run_loop.py --live` refuses | IMPLEMENTED | `scripts/run_loop.py:458-459`, `:565`; `test_execution_lockdown.py:402` |
| 3.11 | Any API order route (manual BUY/SELL) | **MISSING** | `packages/maq-api/src/maq_api/app.py:44-63` (`ALLOWED_WRITE_ROUTES` holds no order route); `permissions.py:71` comment "no order route exists" |
| 3.12 | Order intent with operator confirmation, preview, step-up | **MISSING** | No table, route or model |
| 3.13 | Unknown-state handling suitable for manual trading | **PARTIAL** | `orders.py:418-456`: after `not_found_grace` (60 s, `:132`), a broker that answers "not found" makes the order **REJECTED / NOT_FOUND** "it was not executed" (`:435-447`). See finding H2-F04 |

## 4. Risk controls

| # | Control | Status | Evidence |
|---|---|---|---|
| 4.1 | Pure risk kernel: 28 named checks, all recorded | IMPLEMENTED | `packages/maq-risk/src/maq_risk/kernel.py:45-360`. Checks include `kill_switch`, `circuit_breakers`, `capital_preservation`, `max_drawdown`, `daily_loss_limit`, `symbol`, `trading_allowed`, `stop_side`, `take_profit_side`, `reward_risk`, `stop_distance_atr`, `spread_to_stop`, `spread`, `signal_age`, `price_grounding`, `news_blackout`, `max_positions(_per_symbol)`, `max_same_direction`, `correlation`, `confidence`, `volume` |
| 4.2 | Sizing from the risk budget; caps by requested volume, `max_volume_per_trade`, mandate, daily volume, margin headroom; floor to the lot grid | IMPLEMENTED | `kernel.py:290-345`; invariant `RiskInvariantError` `:337-342`; property tests `packages/maq-risk/tests/test_risk_properties.py` |
| 4.3 | Maximum volume per trade | IMPLEMENTED (optional) | `limits.py:55` (`max_volume_per_trade: float | None = None`) |
| 4.4 | Margin usage cap | IMPLEMENTED | `limits.py:54` (`max_margin_usage = 0.5`), `kernel.py:322-325` |
| 4.5 | **Notional exposure cap** (sum of open notional ÷ equity) | **MISSING** | No such field in `limits.py:27-60`; the kernel caps counts, correlation, margin and mandate total volume only |
| 4.6 | Symbol allowlist | **PARTIAL** | Only through `Mandate.symbols` (`packages/maq-risk/src/maq_risk/models.py:84-117`). `require_mandate_for_demo: bool = False` (`limits.py:56`), so a DEMO account has no allowlist by default |
| 4.7 | Kill switch (halt_new / flatten), file-based, shared by CLI, loop, pipeline and API | IMPLEMENTED | `packages/maq-risk/src/maq_risk/kill_switch.py:1-40`; API reads it (`packages/maq-api/src/maq_api/context.py:138`, `:219-226`) |
| 4.8 | Kill switch **from the dashboard** | **MISSING** | There is no route in `permissions.py:50-100`. The dashboard only shows it (`dashboard/src/pages/Overview.tsx:47`, `Risk.tsx:124`) |
| 4.9 | Circuit breakers | IMPLEMENTED | `packages/maq-risk/src/maq_risk/breakers.py` |
| 4.10 | Legacy three-layer guards | IMPLEMENTED (legacy loop only) | `risk/*.py`; D-41 keeps the legacy loop Windows-local |
| 4.11 | Order rate limiting | **MISSING** | `packages/maq-api/src/maq_api/security/ratelimit.py:1-9` limits **sign-in** only, in-process, and is valid because of the one-worker rule (`cli.py:39`, `:255`) |

## 5. Dashboard features

| # | Feature | Status | Evidence |
|---|---|---|---|
| 5.1 | Sign-in with password + mandatory TOTP | IMPLEMENTED | `dashboard/src/lib/auth.tsx`; `dashboard/src/test/auth.test.tsx` |
| 5.2 | Overview (execution DISABLED badge, kill switch notice, non-DEMO notice, Demo account card, prices, paper equity, health, activity) | IMPLEMENTED | `dashboard/src/pages/Overview.tsx:34-297` |
| 5.3 | Trading: quotes with freshness, recorded quote-history line chart, positions/deals (read-only), paper ledger | IMPLEMENTED (read-only) | `dashboard/src/pages/Trading.tsx` (`LineChart` `:4`, `:204`); API `routes/trading.py:50-180` |
| 5.4 | Risk Center (limits usage, rejections, execution authorization, kill switch, enforcement) | IMPLEMENTED (read-only) | `dashboard/src/pages/Risk.tsx:29-130` |
| 5.5 | Agents, Signals, Run detail, operator-confirmed analysis | IMPLEMENTED | `pages/Agents.tsx`, `Signals.tsx`, `Run.tsx`, `components/Analysis.tsx` |
| 5.6 | Health and Settings | IMPLEMENTED | `pages/Health.tsx`, `Settings.tsx` |
| 5.7 | Live updates via SSE | IMPLEMENTED | `packages/maq-api/src/maq_api/routes/system.py:281-307`; `dashboard/src/api/hooks.ts:67-68` |
| 5.8 | Candlestick (OHLC) charts and indicator overlays | **MISSING** | The only chart is a custom SVG `LineChart` (`dashboard/src/components/LineChart.tsx`, 78 lines). There is no chart library in `dashboard/package.json`. Indicators exist server-side in legacy code only (`tools/indicators.py`: SMA, RSI, ATR, Bollinger, ADX) |
| 5.9 | Market watch with spread / bid / ask per symbol | PARTIAL | Quotes on Trading/Overview; spread is not a first-class column |
| 5.10 | Order ticket, pending-order management, order history with intents | **MISSING** | — |
| 5.11 | P&L and exposure view | PARTIAL | Paper P&L and equity curve (`Overview.tsx:130-160`); Demo positions from the gateway; no exposure aggregation |
| 5.12 | Execution / audit log view | PARTIAL | System events, safety refusals (`routes/trading.py:194-200`); `config_audit_events` exists but has no dashboard view of order audit |

## 6. AI integration points

| # | Capability | Status | Evidence |
|---|---|---|---|
| 6.1 | Operator-confirmed analysis: paid switch `MAQ_API_ENABLE_PAID_ANALYSIS`, one-time code, cost acknowledgement, atomic claim, each agent called exactly once, no retries, per-call timeout, interrupted runs never resumed | IMPLEMENTED | `packages/maq-api/src/maq_api/services/analysis.py:1-40`, `:187-195`, `:358-393`, `:583-600`, `:703-726`; ADR-0011 (Accepted) |
| 6.2 | Provenance per run (providers, data, config hashes, code version) and `simulated` flag | IMPLEMENTED | `analysis.py:728-745`; migration `0003_simulation_integrity_and_provenance.py`; ADR-0013 (**Proposed**) |
| 6.3 | Providers: CLI agents (GPT/Codex, Claude, Gemini) through `CliRunner`; DeepSeek through the OpenAI SDK on the NVIDIA endpoint | IMPLEMENTED (local) | `agents/cli_agent.py`, `agents/deepseek_agent.py:40-54` (`max_retries`, `timeout` passed), `packages/maq-core/src/maq_core/process/runner.py` |
| 6.4 | Cloud API adapters (Anthropic Messages, OpenAI API) | **DESIGN ONLY** | D-33 (`DECISIONS.md:440-449`), `docs/phase-3/CLOUD_AI_RUNTIME.md` §5 (Phase 3.6). `anthropic` is not a dependency (`pyproject.toml:13` lists only `openai`) |
| 6.5 | Token usage recorded | PARTIAL | `analysis.py:670-677` stores `tokens_in/out` if the agent reports them; cost is an **operator-entered estimate per call** (`:677`), not metered |
| 6.6 | Budgets (per provider / per day) | **DESIGN ONLY** | CLOUD_AI_RUNTIME §6 |
| 6.7 | Provider readiness probes (never send a prompt) | IMPLEMENTED | `packages/maq-api/src/maq_api/services/agent_probe.py` |
| 6.8 | Output schema validation | IMPLEMENTED | `agents/prompts/output_schema.json`, `agents/schema_validator.py`, `agents/json_utils.py` |
| 6.9 | AI isolated from execution | IMPLEMENTED (structural) | the API holds only `ReadOnlyBroker`; `analysis.py:20-23` "nothing here can reach an executor" |
| 6.10 | Automated signal → order | BLOCKED | the legacy loop (Windows-local, D-41), `BROKER_WRITES_LOCKED` |

## 7. Database schema (accounts, orders, positions, audit)

Verified from `packages/maq-api/src/maq_api/db/models.py` and migrations `0001`–`0004a`
(head `0004a`).

| # | Entity | Status | Evidence |
|---|---|---|---|
| 7.1 | Operators, sessions, recovery codes, credentials (AES-256-GCM sealed) | IMPLEMENTED | `models.py:422-515`; `0004_operator_auth.py` |
| 7.2 | Append-only, hash-chained `config_audit_events` (UPDATE/DELETE/TRUNCATE refused by triggers) | IMPLEMENTED | `models.py:516-549`; `0004a_audit_append_only.py` |
| 7.3 | Analysis: `agents`, `analysis_runs`, `agent_outputs`, `analysis_requests`, `fusion_decisions`, `signals`, `risk_evaluations` | IMPLEMENTED | `models.py:85-302` |
| 7.4 | Paper: `paper_orders`, `paper_fills`, `paper_equity_points` | IMPLEMENTED | `models.py:303-354` |
| 7.5 | Broker status, market snapshots, system events | IMPLEMENTED | `models.py:355-404` |
| 7.6 | **Broker accounts / account allowlist** | **MISSING** | No table. The gateway reports a masked login (`app.py:116-120`, `:299`) |
| 7.7 | **Broker order intents / executions / positions history** | **MISSING** in PostgreSQL | The order log lives only in the engine's SQLite `EventStore` (`store.py:80`), which D-37 archives and does not migrate (`DECISIONS.md:491-500`) |
| 7.8 | PostgreSQL-specific features | Verified minimal | JSONB variant only (`models.py:43`, `:75`), partial unique index (`models.py:490`); **no `CREATE EXTENSION`** in any migration |

Migration numbering note: M0-D6 reserves **0005 `config_center`** for 3.3
(`DECISIONS.md:684-687`). New trading tables must not take 0005 without an amendment.

## 8. Docker and Linux compatibility

| # | Item | Status | Evidence |
|---|---|---|---|
| 8.1 | `compose.yaml`: postgres, migrate, api, local Caddy proxy, backup/restore profiles; read-only roots, `cap_drop: [ALL]`, `no-new-privileges`, mem/pids limits, file secrets, internal `backend` network | IMPLEMENTED | `compose.yaml:45-236` |
| 8.2 | `compose.linode.yaml` overlay: no Caddy, no published port, `ingress`/`backend` internal, `egress`, required `TECHI_*` | IMPLEMENTED (not deployed) | `compose.linode.yaml`; `tests/test_compose_linode.py` |
| 8.3 | api image `python:3.13-slim-trixie` by digest; non-root 10001 | IMPLEMENTED | `docker/api/Dockerfile:15-17`; D-49 |
| 8.4 | Native-Linux compose rehearsal (migrate, backup, restore, anchor, tamper) | IMPLEMENTED (CI) | `tools/ci/compose-rehearsal.sh`; `.github/workflows/security.yml:257` (`compose-linux`) |
| 8.5 | NPM-emulation edge rehearsal | IMPLEMENTED (CI) | `tools/ci/edge-rehearsal.sh`; `security.yml:275` |
| 8.6 | Host kit: preflight, healthcheck, backupctl, restore-promote, systemd templates | IMPLEMENTED (templates, not installed) | `deploy/`, `deploy/systemd/techi.service:1-4` ("Not installed by anything in this repository") |
| 8.7 | PostgreSQL 18.7 pinned | **BLOCKED** | `compose.yaml:47` has no default; D-48 M0-D4; eligibility no earlier than 2026-11-19 (bookworm) / **2026-11-22 (alpine)** |
| 8.8 | MT5/Wine container or service | **MISSING** | — |
| 8.9 | Caddy image gate | **BLOCKED** | CVE-2026-4738 (zlib) in `caddy:2.11.8/2.11.9-alpine`; the operator forbade a derived image and a waiver (R4, R5-G §3) |

## 9. ADRs and security governance

| ADR / decision | Status | Relevance to H2 |
|---|---|---|
| ADR-0004 MT5 deployment (Windows VPS gateway; Wine for dev/CI) | Accepted 2026-11-03 | A production Wine target needs a superseding ADR |
| ADR-0010 Execution authorization boundary | Accepted 2026-11-14 | Manual DEMO trading needs an **amendment**: the lock becomes per mode; it is not removed (H2_DEMO_TRADING_DESIGN §2) |
| ADR-0011 Operator-confirmed AI analysis | Accepted | AI design keeps "no retries, no automatic paid calls" |
| ADR-0012 DEMO-only read-only gateway link | Accepted | Write routes need an amendment for DEMO-only writes |
| ADR-0013 Freshness / simulation integrity / provenance | **Proposed** (D-18 "revise") | Order tickets rely on `freshness.classify` |
| ADR-0014 Cloud-first deployment | Accepted (3.1B) | Needs the D-54 amendment (ZeroTier) when 3.3 starts; co-located MT5 would amend it again |
| ADR-0015 Local security foundation | **Proposed** | Still open (B-ADR-1) |
| D-08 MT5 password stays on the gateway host | Recorded | Co-location puts a DEMO credential on the cloud VM: needs explicit acceptance |
| D-28 VM size 4 GB → 8 GB at 3.6 | Recorded | The VM is still **1 GB** (D-53) |
| D-34 Windows gateway preferred, Wine PoC experimental | Recorded | **Direct conflict** with the H2 target (finding H2-F10) |
| D-41 Legacy loop stays Windows-local | Recorded | The legacy executor must never enter the Linux MT5 container |
| D-48 M0-D4 PostgreSQL 18 (bookworm wording) | Recorded | Amendment prepared in H2_POSTGRES_ALPINE_PLAN |
| D-53 NPM edge; D-54 ZeroTier | Recorded | Edge and admin path unchanged by H2 |

## 10. Findings

Severity is for the target architecture. "Latent" means the lock masks it today, but it
becomes live the moment any write is permitted.

| ID | Sev. | Finding | Evidence |
|---|---|---|---|
| **H2-F01** | Medium (latent) | Gateway **write routes depend only on the bearer token, not `demo_only`**. Read routes use `data = [authorized, demo_only]`; `POST /orders`, `DELETE /orders/{id}`, close and modify use `auth`. The DEMO rule for writes rests on `Mt5Broker._authorize` alone | `app.py:199-200`, `:331`, `:343`, `:348`, `:355` |
| **H2-F02** | Medium (latent) | **Account-kind checks are cached.** `AccountGuard` re-reads every 30 s (`ttl`); `Mt5Broker._account_kind` is "the last kind `account()` reported" and is updated only when `account()` runs. An account switch inside the window is not seen by a write | `app.py:123-146`, `:157`; `mt5.py:173`, `:299`, `:375` |
| **H2-F03** | Low (latent, fail-safe) | The gateway's own `guard()` passes no `account_kind`, so after an unlock the gateway layer would always refuse with `account_unknown`. It is safe, but the gateway never evaluates the DEMO rule itself | `app.py:230-244`; `safety.py:169-180` |
| **H2-F04** | **High** (for manual trading) | **"Not found after 60 s" settles as REJECTED "not executed".** For an operator this would present a possibly-executed order as failed. The lookup searches `orders_get` and `history_orders_get` by comment over a 7-day window. It does not consult `positions_get` or deals, and terminal history sync lag or broker comment rewriting can hide a real fill | `orders.py:418-447`, `:132`; `mt5.py:140-142`, `:430-455`, `:646-649` |
| **H2-F05** | Medium | The order audit trail is a **SQLite file** outside PostgreSQL and outside the encrypted PG backups (D-37/D-38) | `store.py:80-90`; `DECISIONS.md:491-500` |
| **H2-F06** | Medium (gap) | **No notional exposure limit**; **no default symbol allowlist for DEMO** | `limits.py:27-60`, `:56`; `models.py:84-117` |
| **H2-F07** | Medium (gap) | **No order rate limiting**; the only limiter is in-process and covers authentication | `ratelimit.py:1-20`; `cli.py:255` |
| **H2-F08** | Medium (gap) | **No dashboard kill switch**, and no gateway-local kill switch: a compromised api can be stopped only on the host | `permissions.py:50-100`; `kill_switch.py:1-40`; `app.py` (no such route) |
| **H2-F09** | Medium | Gateway secrets come from **environment variables** (`MAQ_GATEWAY_TOKEN`, `MAQ_MT5_PASSWORD`), which conflicts with D-32 for a cloud container | `cli.py:33`, `:114`, `:138`; `DECISIONS.md:434-438` |
| **H2-F10** | **Governance blocker** | **MT5/Wine on the production Linode contradicts D-34, ADR-0004 and MT5_CLOUD_OPTIONS §3** ("not production-ready… never on the production VM") | `DECISIONS.md:451-457`; `MT5_CLOUD_OPTIONS.md:64-67`, `:156-166` |
| **H2-F11** | Governance | A co-located terminal puts a DEMO login/password and the terminal's saved profile on the cloud VM, against the intent of D-08 | `DECISIONS.md:120-126`; `MT5_CLOUD_OPTIONS.md:56` |
| **H2-F12** | Low | Gateway `/health` is unauthenticated and reports broker name, version and lock state | `app.py:250-257` |
| **H2-F13** | Low | Idempotency relies on the MT5 comment. Some brokers rewrite or truncate it, and prefix matching needs ≥ 12 chars. No persisted ticket ↔ client-id map exists outside the SQLite event store | `mt5.py:9-13`, `:140-142` |
| **H2-F14** | Info | The VM is **1 GB** (D-53); the documented budget for MT5 + Wine (≈ 1–1.5 GB) is on top of a stack estimated at 1.0–1.6 GB steady / 2.5–2.8 GB peak | `DECISIONS.md:812-830`; `LINODE_DEPLOYMENT_DESIGN.md` §3 |
| **H2-F15** | Info | The CI has not run on H1 (`73e8125`), so H1's `check_identity_file` and pin-consistency changes are validated locally only | `git status -sb`: `ahead 1` |

No finding is a live vulnerability in the deployed system, because nothing is deployed and
every broker write is refused at five layers. H2-F01 … F04 must be fixed **before** any write
is permitted. They are inputs to H2_DEMO_TRADING_DESIGN.

## 11. Summary counts

| Area | IMPLEMENTED | PARTIAL | DESIGN ONLY | MISSING | BLOCKED |
|---|---|---|---|---|---|
| MT5 integration (1) | 10 | 0 | 1 | 0 | 2 |
| Order execution (3) | 10 | 1 | 0 | 2 | 0 |
| Risk controls (4) | 7 | 1 | 0 | 3 | 0 |
| Dashboard (5) | 7 | 3 | 0 | 2 | 0 |
| AI (6) | 6 | 1 | 2 | 0 | 1 |
| Database (7) | 5 | 0 | 0 | 2 | 0 |
| Docker/Linux (8) | 6 | 0 | 0 | 1 | 2 |

(1.11 is counted as DESIGN ONLY and as BLOCKED.)
