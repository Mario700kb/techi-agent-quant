# TECHI Agent Quant: Phase 2 architecture

**Audience:** engineers and reviewers. This builds on [phase1.md](phase1.md). **Trading execution remains disabled.**

## 1. System overview

```
 Windows x64 (MT5 Demo machine)                       Mac (backend + dashboard)
 ─────────────────────────────────                    ─────────────────────────────────────────────
 MT5 terminal (DEMO)                                  Browser: TECHI dashboard V2 (no token, no write path)
   │ MetaTrader5 package                                 │ /api/v1  (GET; analysis requests, prefs, probes)
 maq-gateway ── bind: loopback / private only            ▼
   • DEMO-only data routes (else 423)                 maq-api
   • /account without login; /status masked login       ├─ MarketMonitor ─ ReadOnlyBroker ─ Mt5GatewayBroker ─┐
   • /symbols (broker names), /symbols/{s} specs        │    endpoint policy · timeouts · backoff · rejected   │
   • writes: 403 execution_locked                       ├─ AnalysisService (operator-confirmed, 1 call/agent)  │
   • start-up: refuses non-DEMO (exit 3)                │    fusion + risk guards (legacy modules, no executor) │
   ▲                                                    ├─ AgentProber (free: --version, /models)              │
   └──────── private network (Tailscale / SSH / LAN+TLS), bearer token held server-side ◄───────────────────┘
                                                        └─ SQLite/PostgreSQL (migrations 0001, 0002)
```

## 2. What Phase 2 adds

| Area | Components |
|---|---|
| Windows gateway | `services/mt5-gateway`: DEMO-only account guard (423 `account_not_demo`, re-checked every 30 s); `/status`, `/symbols`; login stripped from `/account`; CLI bind policy, start-up DEMO check, optional TLS |
| Mac link | `maq_api.services.endpoint` (URL policy); `maq_api.services.market` v2: timeouts, exponential backoff, `rejected` state, broker-symbol resolution (`MAQ_API_SYMBOL_MAP`), specs cache, `diagnose()` |
| Agent status | `maq_api.services.agent_probe` (operator-triggered, free probes); enabled / configured / availability / activity kept separate; statistics exclude simulated/fixture outputs |
| Operator analysis | `maq_api.services.analysis`: requests, one-time confirmation codes, no retries / repair / tools, DEMO-only market data, fusion + risk, persisted runs |
| Legacy portability | `tools.mt5_import.load_mt5`: legacy modules import without MetaTrader5 and fail closed (`RuntimeError`) on use |
| Windows operator tooling | `scripts/windows/Start-TechiGateway.ps1` |
| Dashboard V2 | see §4 |

## 3. Safety properties (unchanged lock, new paths)

| Property | Enforcement | Test |
|---|---|---|
| No broker write anywhere | `BROKER_WRITES_LOCKED` + guards at every write site | `tests/test_execution_lockdown.py` |
| Gateway writes 403 | route guard + adapter guard | `test_gateway_readonly.py`, lockdown matrix |
| DEMO only | gateway start-up (exit 3), data routes (423), Mac `rejected` state | `test_gateway_readonly.py`, `test_api_gateway_link.py`, `test_api_broker.py` |
| Gateway never public | CLI bind allowlist; Mac URL policy (never contacts refused URLs) | `test_bind_address_policy`, `test_endpoint_policy` |
| Login never leaves Windows | `/account` login stripped, `/status` masked | `test_account_never_carries_the_login`, wire test |
| Unknown ≠ zero | positions/deals `None` on failure; quotes STALE; exposure check fails closed | broker/link tests, dashboard tests |
| No paid call without approval | server switch + request + one-time code + cost acknowledgement; no retries | `test_api_analysis.py` |
| No UI order path | API route allowlist; typed client has no order call; click-every-button test | `test_api_security.py`, `dashboard/src/test/v2.test.tsx` |
| Tests never reach a real broker or provider | fake MT5 (unless `MT5_INTEGRATION=1`), injected agents, MockTransport | root `conftest.py` |

## 4. Dashboard V2

| Page | Additions |
|---|---|
| Overview | DEMO account card (source-labelled, freshness), latest prices, AI analysis activity, recent errors |
| AI Agents | four status dimensions, connectivity check, metrics, operator analysis with confirmation dialog, analysis history |
| Signals & Fusion | timeframe filter, voting bar, fusion explanation, detail |
| Risk Center | limit gauges, rejection reasons, safety timeline |
| Trading Monitor | broker symbols, specs, read-only badges, link details, rejected state |
| System Health | connection map, gateway diagnostics, provider connectivity, data sync |
| Settings | AI analysis preferences, instruments, refresh |

UI corrections: the top-bar `LIVE` badge is now `API CONNECTED / API OFFLINE`; tables scroll and wrap; no clipped text; mobile header compaction; money values always carry an origin badge.

## 5. API changes (`/api/v1`)

New routes:

| Method | Path | Purpose |
|---|---|---|
| GET | `/market/specs` | symbol specifications (DEMO, connected only) |
| GET | `/gateway/diagnostics` | step-by-step link check (read-only requests) |
| GET | `/timeframes/analysed` | timeframes with recorded runs (filters) |
| POST | `/agents/probe` | free connectivity checks |
| GET | `/analysis/config` | modes, agents, enablement, preferences, active run |
| GET/POST | `/analysis/requests` | history / create (research: awaiting confirmation) |
| GET | `/analysis/requests/{id}` | one request with lifecycle and progress |
| POST | `/analysis/requests/{id}/confirm` | one-time code + cost acknowledgement |
| POST | `/analysis/requests/{id}/discard` | discard an unconfirmed request |
| PUT | `/settings/analysis` | analysis defaults and per-call cost estimates |

Changed responses:

| Route | New fields |
|---|---|
| `/broker` | failures, next retry, reachability, rejected kind, terminal link, endpoint transport and warning, symbol count |
| `/market` | `broker_symbol` |
| `/agents` | availability, activity, last success/failure, analysis selectability |
| `/risk` | `live_daily` (DEMO deals), `rejection_reasons` |
| `/signals` | `timeframe` filter |

The complete list of non-GET routes is `maq_api.app.ALLOWED_WRITE_ROUTES`, enforced by a test.

## 6. Database (migration 0002, additive)

- New table `analysis_requests`: lifecycle state, agents, paid calls, cost estimate, confirmation hash and expiry, timestamps, duration, data source and age, run link, error, progress. Indexes on `created_at` and `state`.
- `analysis_runs` gains `mode`, `duration_ms`, `data_source`, `data_age_seconds` and `request_id` (indexed).
- `agents` gains `last_success_at`, `last_failure_at`, `last_failure` and the four `availability*` columns.

Not stored: prompts, keys, account logins, confirmation codes. Tested: upgrade of a populated 0001 database, idempotent upgrade, downgrade to base, model-vs-migration drift (SQLite; PostgreSQL with `MAQ_TEST_POSTGRES_URL`).
