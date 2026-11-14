# TECHI Agent Quant: Phase 1 architecture

**Audience:** engineers and reviewers working on TECHI Agent Quant.
**Scope:** Phase 1 (platform foundation, safety lockdown, backend API, monitoring dashboard). **Trading execution is disabled.**

## 1. System overview

```
 macOS (development) or any OS                          Windows x64 (MT5 Demo test machine)
 ────────────────────────────────────────────           ─────────────────────────────────────
                                                          ┌──────────────────────────────┐
  ┌───────────────────────────┐   HTTP (read)             │ MetaTrader 5 terminal (DEMO) │
  │  Browser: TECHI dashboard │◄─────────┐                └──────────────▲───────────────┘
  │  React + TS + Vite SPA    │          │                               │ MetaTrader5 pkg
  └────────────┬──────────────┘          │                ┌──────────────┴───────────────┐
               │ /api/v1 (GET; PUT prefs;│ SSE ticks)     │ maq-gateway (FastAPI)        │
  ┌────────────▼──────────────────────────┴──┐  bearer    │  reads: account, ticks, bars,│
  │ maq-api (FastAPI)                        │  token     │   positions, deals, events   │
  │  routes ─ services ─ persistence         │◄───────────┤  writes: 403 execution_locked│
  │  • MarketMonitor ── ReadOnlyBroker ──────┼──── GET ──►│  Mt5Broker: guarded writes   │
  │  • CycleIngestor  • PaperIngestor        │            └──────────────────────────────┘
  │  • EventRecorder  • engine-log reader    │
  │  SQLAlchemy 2 + Alembic                  │
  └──────┬─────────────────┬─────────────────┘
         │                 │ reads (files only)
  ┌──────▼───────┐   ┌─────▼──────────────────────────────────────────────┐
  │ Dashboard DB │   │ logs/cycles/*.json   logs/paper_state.json         │
  │ SQLite (dev) │   │ logs/events.db (hash-chained, opened read-only)    │
  │ PostgreSQL   │   │ logs/kill_switch.json  logs/daily_state.json       │
  └──────────────┘   └─────▲──────────────────────────────────────────────┘
                           │ written by the existing engine (operator-started)
  ┌────────────────────────┴───────────────────────────────────────────────┐
  │ Existing engine: run_loop.py / run_cycle.py / run_portfolio.py /       │
  │ run_paper_cycle.py → research agents → fusion → risk guards → trading  │
  │ dept → MT5 executor (dry run; every broker write refused by            │
  │ maq_core.safety)                                                       │
  └────────────────────────────────────────────────────────────────────────┘
```

Key properties:

- **The dashboard and API never trigger analysis or call an AI provider.** The engine is started by the operator, and its outputs are ingested from local files.
- **No component can write to a broker in Phase 1** (see §3).
- **The dashboard works without Windows/MT5.** The gateway is optional; without it the broker state is `not_configured` (or `disconnected`) and the related data shows UNAVAILABLE.

## 2. Components

| Component | Location | Responsibility |
|---|---|---|
| Execution authorization boundary | `packages/maq-core/src/maq_core/safety.py` | Decides every broker write; Phase 1 lock; account, stop-loss and volume rules; refusal journal |
| Broker glue | `packages/maq-brokers/src/maq_brokers/safety.py` | `venue_of()`, `authorize()`, `ReadOnlyBroker` |
| Project paths | `packages/maq-core/src/maq_core/paths.py` | One project root for runtime files (canonical kill switch) |
| Dashboard API | `packages/maq-api` | FastAPI app, routes, services, persistence, migrations, CLI |
| Dashboard UI | `dashboard/` | React SPA: pages, components, typed client |
| MT5 gateway | `services/mt5-gateway` | Serves one terminal over HTTP; write routes locked |
| Legacy engine | `scripts/`, `orchestrator/`, `agents/`, `fusion/`, `risk/`, `execution/` | Analysis cycles; now writes `agent_runs` and `account_kind` into each cycle file |
| Windows tools | `scripts/mt5_diagnostics.py`, `scripts/version_alignment.py` | Read-only diagnostics; Mac/Windows fingerprint |

### API layering (`packages/maq-api/src/maq_api`)

```
routes/ (HTTP, validation)  →  views.py (response building)  →  services/ (ingest, agents, market, paper, events, engine_log)
                                       ↓                               ↓
                                 schemas.py (Pydantic)          db/ (models, session, migrations)
status.py: shared status vocabulary · redaction.py: secrets/prompts/logins removed · settings.py: env configuration
```

## 3. Safety architecture

See [ADR-0010](../adr/0010-execution-authorization-boundary.md). Every write site and its guard:

| Write site | Guard | Phase 1 result |
|---|---|---|
| `execution/mt5_executor.py::_order_send` (the only `mt5.order_send`) | `require_broker_write` | `BrokerWriteRefused` → status `refused` |
| `execute_signal`, `manage_positions`, `_send_with_filling_fallback`, `flatten_positions` | via `_order_send`; sizing and stop checks first | refused / invalid; nothing sent |
| `scripts/run_loop.py` | `--live` refuses to start; `execute_trade` always dry run; flatten postponed on unknown positions | no send |
| `orchestrator/cycle.py::run_once` (run_cycle, run_portfolio) | dry run forced while locked; `execute=False` skips the executor | no send |
| `scripts/run_paper_cycle.py` | `run_once(execute=False)` → `PaperTrader` only | never calls the executor |
| `Mt5Broker.submit/close_position/modify_position/cancel` | `_authorize()` first | `BrokerWriteRefused` |
| `Mt5GatewayBroker` write methods | client-side authorize; maps 403 → refusal | refused before HTTP |
| gateway `POST /orders`, `DELETE /orders/{id}`, `POST /positions/{id}/close`, `POST /positions/{id}/modify` | route guard + adapter guard | 403 `execution_locked` |
| `OrderManager.submit/close_position/flatten` | authorize before `OrderRequested` is persisted | `safety.execution_refused` event, raise |
| `maq-api` | holds only a `ReadOnlyBroker`; no order routes (route inventory test) | nothing to call |

## 4. API endpoint inventory (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/overview` | System status, execution state, broker, agents summary, latest fusion/signal, signals today, kill switch, risk status, paper summary, activity, services |
| GET | `/health` | Components (backend, database, gateway, configuration, execution), AI provider configuration, schema revision, last analysis, recent errors, version and commit |
| GET | `/version` | Name, API version, git commit, phase |
| GET | `/agents` · `/agents/{id}` | Agent inventory and stats; one agent with recent outputs and errors |
| GET | `/agent-outputs/{id}` | One agent output |
| GET | `/analysis-runs` · `/analysis-runs/{id}` | Runs (filter: instrument, status; paged); one run with outputs, fusion, signal, risk |
| GET | `/fusion-decisions` | Fusion history (filter: instrument) |
| GET | `/signals` · `/signals/{id}` | Signals (filter: instrument, agent, outcome, risk, date_from, date_to; paged) with agent votes and lifecycle |
| GET | `/instruments/analysed` | Instruments with recorded runs |
| GET | `/risk` | Execution authorization, kill switch, enforcement, limits, hard limits, sizing, breakers, daily state, exposure, decisions, safety events |
| GET | `/broker` | Gateway link state and the account (DEMO/REAL label, masked login) |
| GET | `/market` · `/market/{instrument}/history` | Latest quotes with freshness and origin; recorded snapshots |
| GET | `/trading/positions` · `/trading/deals` | Open positions and 7-day closed trades (unavailable when unknown) |
| GET | `/paper` | Paper-trading results (always origin `paper`) |
| GET | `/events` · `/events/engine` | System events (filter: category, severity); the engine's hash-chained log (read-only) |
| GET | `/settings` | Safe configuration views and preferences |
| PUT | `/settings/preferences` | UI preferences only (theme, colours, refresh, instruments, time zone) |
| POST | `/ingest` | Re-read local engine output now (no AI, no MT5) |
| GET | `/stream` | Server-sent `tick` events with a change counter |

OpenAPI: `/api/v1/openapi.json`; Swagger UI: `/api/v1/docs`.

## 5. Database schema (migration `0001`)

All timestamps are timezone-aware UTC. JSON columns use JSONB on PostgreSQL. Payloads are redacted before storage.

| Table | Key columns | Indexes / notes |
|---|---|---|
| `agents` | id (gpt, claude, gemini, deepseek, trading), provider, model, transport, enabled, configured, last_run_at, last_status, last_latency_ms | upserted from config; no prompts or secrets |
| `analysis_runs` | id, **source_key (unique)**, source (cycle_file / fixture), source_ref (file name), data_origin, instrument, timeframe, started_at, status, agents_ok/failed | (instrument, started_at), started_at |
| `agent_outputs` | run_id → runs, agent_id, status, action, confidence, regime, SL/TP pips, rationale, error, latency_ms, tokens, cost, payload | run_id, (agent_id, created_at) |
| `fusion_decisions` | run_id (unique), action, agreement_ratio, directional_score, average_confidence, regime(_ok), details | one per run |
| `signals` | run_id (unique), research_action, final_action, confidence, risk_outcome, trading_decision, execution_status, lifecycle, warnings, data_origin | (instrument, created_at), (final_action, created_at) |
| `risk_evaluations` | signal_id (unique), outcome, notes, daily_stats | created_at |
| `paper_orders` / `paper_fills` | simulated positions and their entry/exit fills; data_origin = paper | opened_at; order_id |
| `paper_equity_points` | ts (unique), balance, equity | from the paper state file |
| `system_events` | ts, category, severity, code, message, source, details | ts, (category, ts), (severity, ts); **retention** `MAQ_API_EVENT_RETENTION` |
| `broker_status` | ts, state, account_kind, server, latency_ms, detail | transitions only |
| `market_snapshots` | instrument, bid, ask, quote_time, observed_at, source, data_origin | (instrument, observed_at); **retention** `MAQ_API_SNAPSHOT_RETENTION` |
| `dashboard_settings` | key, value | UI preferences only |

The engine's audit log (`logs/events.db`, hash-chained, append-only) is not copied; the API reads it with `mode=ro`.

## 6. Data provenance

Every financial value carries a `data_origin`: `demo`, `real` (display only), `contest`, `paper`, `fixture`, `unknown` or `unavailable`. The UI shows it as a badge. Unknown values render as "—", and an unknown portfolio is never shown as empty. Fixture runs (from `maq-api fixtures seed`) are always labelled FIXTURE and never include balances, quotes or P&L.

## 7. Testing strategy

| Layer | Where | Notes |
|---|---|---|
| Execution refusal matrix | `tests/test_execution_lockdown.py` | Runs with the lock as shipped; asserts the fake terminal received nothing |
| Adapter mechanics | `packages/maq-brokers`, `services/mt5-gateway`, `packages/maq-engine`, `tests/test_mt5_executor.py` | Opt in with the `simulated_broker_writes` fixture (simulated terminals only) |
| API | `packages/maq-api/tests` | Migrations and drift (SQLite; PostgreSQL with `MAQ_TEST_POSTGRES_URL`), restart persistence, ingest, empty/stale/disconnected/wrong-token/REAL states, route inventory, secret exposure, headers, CLI |
| Contract | `packages/maq-api/tests/test_api_contract.py` | Captures API JSON into `dashboard/src/test/fixtures` and checks response shapes |
| End to end | `tests/test_engine_to_dashboard.py` | Real orchestrator → `save_cycle` → ingest → API |
| UI | `dashboard/src/test` | Every page in both scenarios; no order-like controls; filters, preferences, error states |
| Windows | `tests/test_windows_prep_scripts.py` | Diagnostics read-only (static check), DEMO-only exit codes, fingerprint without secrets |
