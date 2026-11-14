# TECHI Agent Quant — Phase 3 Architecture

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** §6 (Windows single host, loopback only) is **superseded as the production target** by the cloud-first design in [CLOUD_ARCHITECTURE](CLOUD_ARCHITECTURE.md) (D-26, ADR-0014 *Accepted*). Principles, module layout, provider interfaces and the analysis pipeline (§2–5) still apply. The superseded/amended items are listed in CLOUD_ARCHITECTURE §6.

- Status: **Phase 3.1 final review** (2026-11-14). Operator decisions Q1–Q4 and Q6 approved;
  Q5 (ADR-0013) pending, recommendation REVISE ([DECISIONS](DECISIONS.md#d-18)).
- Date: 2026-11-14
- Branch: `techi/development` (baseline commit `e5c49dc`)
- Companion documents: [IMPLEMENTATION_PLAN](IMPLEMENTATION_PLAN.md) ·
  [CONFIGURATION_CENTER](CONFIGURATION_CENTER.md) · [SECURITY_AND_RISK](SECURITY_AND_RISK.md) ·
  [BINANCE_INTEGRATION](BINANCE_INTEGRATION.md) · [DATABASE_DESIGN](DATABASE_DESIGN.md) ·
  [TEST_MATRIX](TEST_MATRIX.md) · [DECISIONS](DECISIONS.md)

> **Naming.** "Phase 3" in this folder is the **TECHI Agent Quant** Phase 3 (dual market,
> Configuration Center, Binance Spot). It is unrelated to "阶段 3 · 风控内核与订单管理" in
> `docs/roadmap/03-phases.md`, which has already been delivered (`packages/maq-risk`,
> `packages/maq-engine`). See [DECISIONS D-01](DECISIONS.md#d-01).

---

## 1. Where we start: what exists today (verified on the baseline)

Everything below was read from the repository on `e5c49dc`. Test baseline: `uv run pytest`
**862 passed, 2 skipped** (MT5 live, PostgreSQL migration). `ruff check`, `ruff format --check`,
`mypy` (76 files) and `maq config validate` are clean. The dashboard has 79 passing vitest tests.

| Capability | Status | Where |
|---|---|---|
| Execution lock (`BROKER_WRITES_LOCKED = True`, code constant) | **Exists** | `packages/maq-core/src/maq_core/safety.py:46` |
| Read-only broker wrapper used by the API | **Exists** | `packages/maq-brokers/src/maq_brokers/safety.py:65` (`ReadOnlyBroker`) |
| MT5 gateway (DEMO-only data routes, writes 403, bearer token) | **Exists** | `services/mt5-gateway/src/maq_mt5_gateway/app.py`, `cli.py` |
| One MT5 gateway link configured by env vars | **Exists** | `packages/maq-api/src/maq_api/settings.py` (`MAQ_GATEWAY_URL`, `MAQ_GATEWAY_TOKEN`) |
| Market monitor (poll, backoff, freshness, symbol resolution) | **Exists, MT5-only** | `packages/maq-api/src/maq_api/services/market.py:145` |
| Freshness classifier (fresh / stale / market_closed / unavailable) | **Exists, symbol-name based** | `packages/maq-api/src/maq_api/services/freshness.py` |
| Operator-confirmed AI analysis (one call per agent, no retries, idempotent, provenance) | **Exists, MT5-coupled** | `packages/maq-api/src/maq_api/services/analysis.py` |
| Provider readiness probes (installed / authenticated / reachable / model_accessible) | **Exists** | `packages/maq-api/src/maq_api/services/agent_probe.py` |
| Agent inventory (fixed ids `gpt`, `claude`, `gemini`, `deepseek`, `trading`) | **Exists, one account per provider, from YAML** | `packages/maq-api/src/maq_api/services/agents.py` |
| Fusion + legacy risk guards used by analysis | **Exists** | `fusion/fusion_engine.py`, `risk/*.py`, called from `analysis.py::_fuse_and_check` |
| Deterministic risk kernel (CFD/FX-shaped) | **Exists, not used by the API** | `packages/maq-risk/src/maq_risk/kernel.py` |
| Paper trading (MT5/FX, legacy file-based, ingested read-only) | **Exists** | `validation/paper_trader.py` → `logs/paper_state.json` → `maq_api/services/paper.py` |
| In-process FX paper broker (`PaperBroker`) | **Exists** | `packages/maq-brokers/src/maq_brokers/paper.py` |
| Dashboard DB (SQLAlchemy + Alembic, SQLite default / PostgreSQL) | **Exists, migrations 0001–0003** | `packages/maq-api/src/maq_api/db/` |
| Redaction of stored and served JSON | **Exists** | `packages/maq-api/src/maq_api/redaction.py` |
| Security headers, CORS (no credentials), write-route allowlist | **Exists** | `packages/maq-api/src/maq_api/app.py:38`, `:107` |
| Settings page (display + analysis preferences only; everything else read-only) | **Exists** | `packages/maq-api/src/maq_api/routes/settings.py`, `dashboard/src/pages/Settings.tsx` |
| **Operator authentication / authorization** | **Missing** | No login, no session, no roles. Every route is open to anything that can reach the port. |
| **Secret storage** | **Missing** | Secrets come only from process env (`MAQ_GATEWAY_TOKEN`, `NVIDIA_API_KEY`, `MAQ_MT5_PASSWORD`). No encryption library is in `uv.lock`. |
| **Multiple AI accounts, per-account usage** | **Missing** | `agents` table keyed by fixed provider id. |
| **Binance / any non-MT5 market** | **Missing** | No crypto adapter, no WebSocket client in `uv.lock`. |
| **Spot (non-leveraged, long-only) domain model** | **Missing** | `maq_core.domain` is lots / contract size / leverage / two-sided positions. |
| **Engine concept** (MT5 vs Binance) on records | **Missing** | `analysis_runs`, `signals`, `market_snapshots` have no engine or connection column. |

Operational facts provided by the operator (not verifiable from the repo): Codex CLI 0.169.0
is signed in with ChatGPT, and a standalone `gpt-6.1-sol` inference worked. Claude Code
2.1.325 is signed in with claude.ai (Max 5×), and a standalone inference worked. Gemini and
DeepSeek are deferred. MT5 Demo is connected through the gateway at
`C:\Program Files\MetaTrader 5-2\terminal64.exe`.
**No end-to-end real-AI run through the application has been recorded.** The repository's
own checkpoint (PROGRESS.md 0053) still lists "a paid provider run" as pending.

## 2. Target picture

```
                         ┌───────────────────────── Dashboard (React SPA) ─────────────────────────┐
                         │ Login · Overview · Market selector [MT5 | Binance Spot] · Crypto Markets │
                         │ Paper Trading · Analysis · Audit · Settings → Configuration Center (7)   │
                         └──────────────────────────────┬──────────────────────────────────────────┘
                                                        │ same-origin, session cookie + CSRF header
┌───────────────────────────────────────────────────────┴───────────────────────────────────────────┐
│ maq-api (FastAPI)                                                                                  │
│  Auth boundary (sessions, roles, CSRF, Host allowlist, rate limits)  ← NEW (3.2)                  │
│  ├─ Configuration services: AI accounts · trading connections · credentials · audit   ← NEW (3.2) │
│  ├─ Secret store: AES-256-GCM in DB, key in OS keyring, fail closed                   ← NEW (3.2) │
│  ├─ Engine registry ─┬─ Engine A  MT5           (existing MarketMonitor + gateway, wrapped)       │
│  │                   └─ Engine B  Binance Spot  (public data + optional read-only account) ← 3.3  │
│  ├─ Shared analysis pipeline (AnalysisService, engine-aware MarketContext)            ← 3.5      │
│  │     → AI accounts (Codex CLI, Claude CLI; Gemini/DeepSeek disabled)                             │
│  │     → Fusion (existing) → Risk (existing guards for MT5; spot checks for Binance)               │
│  ├─ Spot paper engine (virtual USDT portfolio, Decimal ledger)                         ← 3.4      │
│  └─ Execution lock: maq_core.safety (unchanged)  — no live order path for any engine              │
└───────────────┬──────────────────────────────────────────────┬─────────────────────────────────────┘
                │ private link, bearer token (from secret store)│ HTTPS/WSS (public data hosts; signed
                ▼                                               ▼  GETs only for the optional account)
   maq-gateway (Windows) → MT5 terminal (DEMO)       Binance Spot: data-api.binance.vision,
                                                       data-stream.binance.vision, api.binance.com (read-only)
```

### 2.1 Principles that carry over unchanged

1. **The execution lock is not touched.** `BROKER_WRITES_LOCKED` stays `True`. There is no
   Binance order client in the codebase, and a test asserts that (see TEST_MATRIX T-SAFE-*).
   Paper execution is in-process and never imports a network client.
2. **Unknown is not zero.** Failed reads stay `None`. A stale price is not a price.
3. **Honest readiness.** What a free check cannot prove is `unverified`.
4. **Paid calls are explicit.** Nothing calls a provider at start-up or during migrations,
   health checks or tests. Each run needs the server switch, an operator request and a
   one-time confirmation. Each agent is called once, with no retries.
5. **Simulated is never real.** `simulated` remains the authority. Paper results are always
   `data_origin = paper` and are kept apart from any real Binance balances.

### 2.2 New principles

6. **Engines are isolated.** Every market, account, analysis, signal and paper record written
   from 3.2 on has an `engine_id` (`mt5` | `binance_spot`) and a `connection_id`. Pre-3.2
   rows get an engine only where their provenance proves it; otherwise `engine_id` is `NULL`,
   with the reason recorded (D-22). Cross-engine reads are refused in services, not filtered
   in the UI. A Binance portfolio cannot be sized from MT5 data.
7. **Configuration is data, but safety is code.** Connections, AI accounts and credentials
   move to the database and are managed from the UI. The execution lock, hard risk limits
   (`maq_core/config/limits.py`), DEMO-only rules and the read-only permission policy stay
   in code. No UI or DB value can lift them.
8. **Secrets never leave the server, and never enter `os.environ`.** They are decrypted at the
   point of use, passed explicitly, and dropped. Child processes get an explicit minimal
   environment (see SECURITY_AND_RISK §5).
9. **Fail closed.** If the keyring is unavailable, credential endpoints answer `503` and
   connections that need a stored secret show `credential_store_unavailable`. If operator
   auth is not set up, every route except `/livez`, `/auth/login` and `/auth/status` answers
   `401` (the existing `/health` becomes authenticated: D-23).
10. **Market classification belongs to the engine.** Asset class and trading schedule come from
   the engine's provider: Binance `exchangeInfo`, or MT5 broker metadata or operator
   configuration. They are never inferred as always-open from a symbol name (D-18
   amendment).
11. **No shell, no inherited secrets.** Provider CLIs run as argument arrays without a shell,
   with an explicit environment and process-tree termination (D-21).

## 3. Module layout (proposed)

New code goes into workspace packages with strict mypy, per `CLAUDE.md`. Legacy top-level
modules are not extended, except the agent prompt and schema (3.5), which the analysis
pipeline already loads from `agents/`.

| Package / module | Purpose | Subphase |
|---|---|---|
| `packages/maq-api/src/maq_api/auth/` (new) | `passwords.py` (Argon2id), `sessions.py`, `csrf.py`, `permissions.py` (one `admin` role in Phase 3), `deps.py` (`RequirePermission`), `ratelimit.py` (in-process token bucket) | 3.2 |
| `packages/maq-api/src/maq_api/secrets/` (new) | `store.py` (`SecretStore`: put/replace/delete/use, never get-for-display), `keyring_kek.py` (KEK in OS keyring), `crypto.py` (AES-256-GCM envelope with AAD) | 3.2 |
| `packages/maq-api/src/maq_api/config_center/` (new) | `ai_accounts.py`, `connections.py`, `audit.py` (hash-chained `config_audit_events`), `validation.py` | 3.2 |
| `packages/maq-api/src/maq_api/routes/config_center.py`, `routes/auth.py` (new) | REST for the seven sections (see CONFIGURATION_CENTER §3) | 3.2 |
| `packages/maq-markets/` (new package) | Provider interfaces (`maq_markets.interfaces`), spot domain types (`maq_markets.spot`), `maq_markets.binance.{rest,ws,normalize,account,ratelimit}`, `maq_markets.mt5` (adapter over the existing `ReadOnlyBroker`) | 3.3 |
| `packages/maq-paper/` (new package) | Spot paper engine: `portfolio.py`, `fills.py`, `ledger.py`, `valuation.py`. Pure and `Decimal`-based. Imports no network client (enforced by test). | 3.4 |
| `packages/maq-risk/src/maq_risk/spot.py` (new) | Pure spot pre-trade checks (exposure, balance, daily loss, drawdown, stale data, duplicates) | 3.4 |
| `packages/maq-api/src/maq_api/services/engines.py` (new) | `EngineRegistry`: builds the MT5 and Binance engines from `trading_connections`, owns their monitors | 3.3 |
| `packages/maq-api/src/maq_api/services/analysis.py` (changed) | `market_context` → engine-aware `MarketContextProvider`; AI-account selection; engine provenance | 3.5 |
| `packages/maq-api/src/maq_api/services/freshness.py` (changed) | Asset class and session per engine from provider metadata or operator configuration; the name rule is only a restrictive MT5 fallback that never yields always-open | 3.3 |
| `agents/cli_exec.py` (new), `agents/cli_agent.py` (changed) | No-shell argv runner: trusted executable, env allowlist, Job Object / process-group kill, error mapping | 3.2 |
| `agents/prompts/system_prompt_spot.md`, `output_schema.json` (changed) | Spot prompt (long-only, quantity in quote currency, percent stops); optional `risk.stop_loss_pct` / `take_profit_pct` | 3.5 |
| `dashboard/src/pages/config/*`, `pages/Login.tsx`, `pages/CryptoMarkets.tsx`, `pages/PaperTrading.tsx`, `pages/Audit.tsx` (new) | UI | 3.2–3.6 |

Why two new packages rather than extending `maq-brokers`: the `Broker` protocol
(`maq_brokers/base.py:196`) is an order-capable venue contract (submit, close, modify, cancel)
built around lots and two-sided positions. Spot market data needs none of that. Spot paper
accounting differs in kind: quantity in base asset, no shorting, no margin, fees in an asset.
Keeping these out of `maq-brokers` means no Binance code can ever satisfy the `Broker`
protocol by accident, and `venue_of()` (`maq_brokers/safety.py:33`) stays unambiguous.

## 4. Provider interfaces (`maq_markets.interfaces`)

These are Protocols, typed with `Decimal` for spot values. The MT5 adapter converts from the
existing float-based `maq_core.domain` types at the boundary. Nothing in the shared AI
pipeline imports `MetaTrader5`, `maq_brokers.mt5` or a Binance client directly.

```python
class EngineId(StrEnum):            # stored on every engine-scoped row
    MT5 = "mt5"
    BINANCE_SPOT = "binance_spot"

@dataclass(frozen=True)
class DataProvenance:               # attached to every quote, candle batch and snapshot
    engine: EngineId
    connection_id: str
    provider: str                   # "mt5-gateway" | "binance-rest" | "binance-ws"
    host: str                       # e.g. "data-api.binance.vision" (never a URL with secrets)
    environment: str                # "demo" | "production_public" | "testnet" ...
    fetched_at: datetime            # local UTC receive time
    source_time: datetime | None    # exchange/broker event time (UTC)
    server_clock_offset_ms: int | None

class InstrumentProvider(Protocol):
    async def instruments(self, symbols: Sequence[str]) -> list[InstrumentInfo]: ...
    # InstrumentInfo: symbol, engine, asset_class (from metadata, not name), base, quote,
    # status (TRADING | HALT | BREAK ...), filters (tick size, step size, min/max qty, min notional)

class MarketScheduleProvider(Protocol):
    def session(self, instrument: InstrumentInfo, now: datetime) -> Session: ...
    # MT5: the broker's schedule from gateway symbol metadata or operator configuration; the
    # existing FX/metals calendar (freshness.market_session) only as a restrictive fallback,
    # and `unknown` otherwise (never always_open from a name). Binance: always_open only while
    # exchangeInfo.status == TRADING; any other status is closed ("halted"), never fresh.

class MarketDataProvider(Protocol):
    async def quote(self, symbol: str) -> Quote: ...                     # bid/ask + provenance
    async def candles(self, symbol: str, timeframe: str, limit: int) -> CandleBatch: ...
    # CandleBatch: closed candles only, ascending and gap-checked, plus an optional `forming`
    # candle that is never mixed into `closed`
    def health(self) -> ProviderHealth: ...

class AccountProvider(Protocol):        # optional, read-only, per connection
    async def balances(self) -> AccountSnapshot: ...                      # never paper data
    async def permissions(self) -> PermissionReport: ...

class PaperExecutionEngine(Protocol):  # implemented by maq_paper only
    def place(self, order: PaperOrderRequest, quote: Quote) -> PaperOrderResult: ...

class ExecutionCapabilities(Protocol):  # what a connection can do, reported, never toggled
    def capabilities(self) -> Capabilities:  # live_orders is always False in Phase 3
        ...

@dataclass(frozen=True)
class ProviderHealth:
    state: ConnectionState              # existing enum (maq_api.status)
    market_data: Freshness              # existing enum; HTTP 200 ≠ fresh
    last_success_at: datetime | None
    last_error: str | None              # sanitized via maq_api.redaction
    rate_limit: RateLimitState | None   # used weight, limit, retry_after
    detail: str
```

**MT5 adapter (`maq_markets.mt5`).** It wraps the existing `MarketMonitor` and `ReadOnlyBroker`
without changing their behaviour. The gateway URL and token come from the selected
`trading_connections` row. Until the operator imports the connection, they come from the env
vars, as today (see DATABASE_DESIGN §4.2). `MarketMonitor` keeps its poll loop. The adapter
turns `BrokerSnapshot` into `ProviderHealth` and `Tick` into `Quote`.

## 5. Engine-aware analysis pipeline (3.5)

The coupling today: `AnalysisService.market_context` reads `self.monitor.snapshot` and
`self.monitor._broker` directly (`maq_api/services/analysis.py:444-452`). Instruments are checked
against the MT5 symbol list. Snapshot fields are MT5-shaped.

Proposed flow (state machine, idempotency, atomic claim, `_call_once` and no-retry rules are
unchanged):

```
POST /analysis/requests {engine, connection_id, instrument, timeframe, mode, ai_account_ids}
  → validate: engine enabled; instrument belongs to the connection; AI accounts enabled,
    of the right provider, and within their usage limits; research mode needs the paid switch
  → awaiting_confirmation (one-time code, cost acknowledgement), as today
  → MarketContextProvider[engine].build(instrument, timeframe, mode)
        MT5:     existing _demo_context logic (fresh quote + bars_current)
        Binance: fresh bookTicker/WS quote + closed M15 candles, no gaps in the last N,
                 last closed candle ≤ 2 periods + 60 s old (same rule as bars_current)
     stale/invalid → AnalysisError("no_data") before any provider call
  → agents built per AI account (see CONFIGURATION_CENTER §4) → _call_once each
  → fusion (existing fuse_signals + decision_signal)
  → risk: MT5 → existing legacy guards (unchanged)
          Binance → maq_risk.spot checks against the selected paper portfolio
  → persist run + provenance {engine, connection, provider, instrument, timeframe,
      data timestamps/freshness, ai_account ids, models, mode, risk decision,
      execution: {authorized: false, broker_writes_locked: true, paper_order: null|id}}
```

A risk approval on Binance can **at most** create a *paper* order, and only when the
portfolio's `auto_paper_from_analysis` switch is on. That switch is off by default and
changes are audited. A risk approval is never an execution permission
(`execution_permitted: false` stays a literal).

## 6. Deployment topologies

The existing runtime detection (`maq_api/services/runtime.py`) knows `single_host` and `split`.
Phase 3 adds no new process. Binance data is fetched by `maq-api` itself.

**Approved for Phase 3 (Q6): Windows single host, loopback only.**

```
Windows PC, one OS user
  MT5 terminal (DEMO) ── maq-gateway 127.0.0.1:8765 ──┐
                                                     ├── maq-api 127.0.0.1:8000 ── browser (same PC)
  Codex CLI, Claude Code CLI (that user's sign-ins) ─┘        │      (+ Vite 127.0.0.1:5173 in dev)
  Credential Manager (KEK)                                    └── HTTPS/WSS out → Binance public hosts
```

- Every HTTP service binds to `127.0.0.1`, and `maq-api serve` refuses any other bind in
  Phase 3 (D-19). Both start scripts already default to `127.0.0.1`
  (`Start-TechiDashboard.ps1:78`, `Start-TechiGateway.ps1:40`).
- The keyring, CLI sign-ins and MT5 terminal belong to the API's OS user. What the operator
  signs in is what the API sees.
- Loopback is **not** the security boundary: auth, CSRF, Host and Origin checks apply on
  loopback too.

**Kept possible, not enabled (future multi-host, D-25).** Connection-scoped gateway URLs (the
existing endpoint policy already accepts Tailscale, private and https URLs), a configurable
Host/Origin allowlist, a `KekProvider` interface (keyring today, a service keyring or vault
later), topology detection, and no hard-coded machine roles. A dedicated server with remote
gateways would add API TLS, an explicit non-loopback switch that requires TLS and auth, one
token per gateway connection, and CLI sign-ins on the API host. The previous Mac → Windows
"split" setup keeps working for MT5 reads through the env-managed link, but it is not a
Phase 3 target.

## 7. Compatibility risks found during the audit

| # | Risk | Evidence | Mitigation (where) |
|---|---|---|---|
| R1 | No auth exists. Adding credential endpoints without it would expose stored exchange keys to any local process or DNS-rebound web page. | `app.py` has no auth middleware or Host check; CORS `allow_credentials=False` only limits browsers. | Auth boundary and TrustedHost first (3.2 step 1). Credential routes are not mounted until auth is configured. SECURITY §2–3. |
| R2 | Name-based asset class: MT5 `BTC`, `ETH`, `BTCUSD` and `ETHE` match `_CRYPTO`, so they are reported with session `always_open`. The verdict equals `other`, but the market view and provenance show the false session, and Phase 3 logic keyed on "crypto" would misroute them (SECURITY finding 4). | `freshness.py:49`, `:96`, `:166`; `views.py:284`; `analysis.py:554` | Classification is engine-scoped (principle 10). On `binance_spot` it comes from `exchangeInfo`. On `mt5` it comes from gateway symbol metadata (the gateway serves names only today, `maq_mt5_gateway/app.py:264`; host check 8 decides whether `path`/`exchange` can be added read-only) or an operator-set class per instrument. Otherwise `other`, with session `unknown`. The name rule may no longer return `crypto` on MT5. T-FRESH-05. |
| R3 | The analysis service reaches into `MarketMonitor._broker`. | `analysis.py:452` | `MarketContextProvider` per engine (3.5). The MT5 path keeps identical behaviour (regression tests T-MT5-*). |
| R4 | The FX-shaped prompt and schema (lots, integer pips) are meaningless for spot. | `agents/prompts/system_prompt.md:6-8`, `output_schema.json:68-71` | Engine-specific prompt; optional percent stop fields; schema stays backward compatible (D-11). |
| R5 | Windows CLI agents run through `shell=True`, and the Windows timeout is not enforced (`subprocess.run` kills only `cmd.exe`, then waits in `communicate()` with no timeout). | `agents/cli_agent.py:57-68`; CPython `subprocess.run` | `shell=False` argv, a trusted executable, the `.cmd`-shim policy, validated arguments, Job Object / process-group kill (SECURITY §5.1, D-21). The UI still cannot edit executables or templates. 3.2 steps 3–4. |
| R6 | CLI subprocesses inherit the API's whole environment. | `cli_agent.py:60-75` (no `env=`) | Secrets never go into `os.environ`. CLI children get an explicit allowlisted environment, with an explicit never-pass list (SECURITY §5.2). |
| R7 | The write-route allowlist test and `ORDERISH` regex reject any path containing "order"/"trade". Paper routes need them. | `packages/maq-api/tests/test_api_security.py:21`, `:49` | A separate explicit `PAPER_ROUTES` allowlist, plus an import-graph test that paper handlers reach only `maq_paper` (T-SAFE-04). |
| R8 | Existing `paper_orders` / `paper_fills` / `paper_equity_points` hold the legacy MT5 paper trader. | `db/models.py:298-347` | New spot tables use a `spot_paper_` prefix. The legacy tables are untouched. |
| R9 | `agents.id` is a fixed provider id used across outputs and statistics. | `db/models.py:80`, `maq_api/services/agents.py` | `agents` stays (provider level). New `ai_accounts` rows link to it. `agent_outputs.ai_account_id` is nullable, so history stays valid. |
| R10 | Env-configured gateway (`MAQ_GATEWAY_*`) must keep working. | `settings.py`, `Start-TechiDashboard.ps1` | Env-managed connection shown read-only as "managed by environment" until imported. No behaviour change until the operator acts (DATABASE_DESIGN §4.2). |
| R11 | Provenance label `consensus_basis: "independent_providers"` overstates what is known. | `analysis.py:739` | Rename the value to `separate_providers_independence_unverified` and keep the old value readable (D-12). |
| R12 | No crypto, keyring, Argon2 or WebSocket library is locked. | `uv.lock` | Approved with conditions (D-06): `cryptography`, `argon2-cffi`, `keyring` in 3.2; `websockets` in 3.3 only if needed. |
| R13 | ADR-0013 (freshness/provenance), which Phase 3 builds on, is still "Proposed", and its asset-class rule conflicts with principle 10. | `docs/adr/README.md`, ADR-0013 | Recommendation REVISE (D-18). Status stays Proposed until the operator approves. |
| R14 | Stale module docstring: `app.py` says the API "calls no AI provider". | `app.py:1-8` | Doc fix in 3.2, no behaviour change. |
| R15 | `GET /health` is detailed (recent errors, provider configuration, commits); it cannot stay public. | `routes/system.py:132-182` | Authenticated `/health`; new public `/livez` (D-23). Update the start scripts or monitors that poll `/health`, if any (none found in `scripts/windows/`). |
| R16 | Side effects on GET: `/gateway/diagnostics` makes outbound calls and writes an event; `/agents` and `/overview` refresh the agent inventory. | `routes/trading.py:97`, `routes/analysis.py`, `routes/system.py` | Diagnostics → POST with CSRF; the inventory refresh is a documented idempotent exception (SECURITY §2). |
| R17 | Legacy history has mixed provenance (fixtures, synthetic simulations, unknown-origin cycle files). | `maq_api/services/ingest.py:176-206`, migration 0003 | Evidence-based engine backfill; `NULL` + reason otherwise; census before 0006 (D-22). |
