# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Read first: rules and current state  <!-- A2a.1 Stage 4: new section -->

- **Agent operating rules** (safety, forbidden actions, secrets, evidence, git, tests, language): [AGENTS.md](AGENTS.md).
- **Git workflow (2026-11-30):** exactly two branches, `main` and `techi/development`. Work directly on `techi/development`;
  GitHub Issues separate tasks; no new branch or worktree without explicit operator approval; no PRs, no force push;
  targeted QA (independent QA only for critical or high-risk changes); five-minute post-deployment observation;
  CI runs on GitHub Actions (2026-12-20): `fast.yml` by itself for every push to `techi/development`, the full regression `ci.yml` +
  `security.yml` by hand for a release candidate (a fast run is never release evidence; `local_ci.py` is the fallback); reports of at most 150 words; `main` holds accepted releases only; history lives in `archive/*` tags
  ([AGENTS.md "Git workflow"](AGENTS.md#git-workflow-permanent-operator-direction-2026-11-30-replaces-the-2026-11-28-task-branch-workflow)).
- **FEATURE FREEZE and FINALIZATION MODE (2026-12-04, v03.9.4):** no new features, engines, modules, phases, tests or
  documentation systems; only blocking fixes, operator-approved activations of existing functions and state-record
  updates. Candle recording and exploratory PAPER stay off until an eligible candidate exists; controlled DEMO,
  autonomous broker execution and REAL stay disabled ([AGENTS.md](AGENTS.md#feature-freeze-and-finalization-mode-permanent-operator-direction-2026-12-04)).
- **Governance** (locks, hold-out, research rules, releases, approvals, STOP gates, operator-only actions):
  [docs/GOVERNANCE.md](docs/GOVERNANCE.md). It wins over anything in this file.
- **Current state:** [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md) and [docs/RELEASE_STATUS.md](docs/RELEASE_STATUS.md).
  This file describes code; it is not a state record.
- **Risks and incidents:** [docs/SECURITY_AND_RISK.md](docs/SECURITY_AND_RISK.md). **Decisions:**
  [docs/phase-3/DECISIONS.md](docs/phase-3/DECISIONS.md) (A0 register OD-01 … OD-35, with current approval scope).
- Every section below names the release or phase it was written for. "local" or "not deployed" in an older heading may
  be out of date; the state documents above are authoritative.

## Project Overview  <!-- A2a.1 Stage 4: updated -->

TECHI Agent Quant is the control plane of an XAUUSD research and trading system. Four API-based AI analysts (Claude,
GPT, Gemini, DeepSeek) analyse MT5 market data; their signals are fused by weighted voting with a quorum (at least 2
agreeing agents, regime agreement >= 0.66) and drive **AI-signal PAPER trading only**. Broker writes are locked in
code (`BROKER_WRITES_LOCKED = True`, manual and automatic DEMO writes disabled; verified at runtime 2026-11-28, A0
`07_…` §3). REAL trading is prohibited; autonomous DEMO is locked. The Strategy Factory researches declarative
strategies (no qualified strategy so far; program N 270). The Gold Bot repository holds the MQL5 EAs; the EA bridge
in this repository is deployed but inert.

Production (2026-11-28): one Ubuntu VM on an on-prem Hyper-V host runs api v03.5.0 (commit 52ebfc2), the MT5 gateway
under Wine (commit f397d0b), PostgreSQL 18.7 and the edge proxy; schema head `0017_scheduler_context`; the AI
scheduler runs ADAPTIVE_HYBRID with dry run off (A0 `01_…` line 19, `04_…` §7). v03.5.1 exists on
`techi/v0351-release` and is not built and not deployed. The original multi-agent loop (`scripts/run_loop.py`, the
"two departments" below) is legacy: it cannot send orders, and the 50 % drawdown hard stop and three-layer guards
described below belong to it.

## Development Commands

The project is managed with [uv](https://docs.astral.sh/uv/) (`uv.lock` is the source of truth).
Development and tests work on any OS. The MetaTrader5 Python package exists only on Windows; REAL trading is
prohibited and every broker write is locked (A2a.1 Stage 4: updated).

```bash
uv sync                                   # create .venv and install everything (incl. dev tools)

# Checks (the same ones CI runs)
uv run pytest                             # all tests; MT5 and LLM APIs are faked
uv run pytest tests/test_mt5_executor.py -v
uv run ruff check . && uv run ruff format .
uv run mypy                               # strict, for packages/
uv run maq config validate                # config/*.yaml + MAQ_* overrides
HYPOTHESIS_PROFILE=thorough uv run pytest packages/maq-risk   # property tests, 100k examples

# Environment and operations
uv run maq doctor                         # Python, deps, MT5, config, API key, CLI agents
uv run maq kill-switch engage --mode halt_new --reason "..."   # or flatten; release; status
uv run maq audit verify                   # check the hash chain of logs/events.db
setx NVIDIA_API_KEY "<your-key>"          # legacy loop only: DeepSeek via the NVIDIA endpoint (Windows);
                                          # the api keeps AI keys in the credential store (ADR-0018)
setx MAQ_TOOL__MT5__TERMINAL_PATH "C:/path/to/terminal64.exe"   # per-machine override

# MT5 connectivity smoke test
uv run python scripts/mt5_smoke.py --count 5

# === MAIN ENTRY POINT: Full Hedge Fund Loop ===
uv run python scripts/run_loop.py --max-cycles 1    # dry run: nothing is sent to MT5
uv run python scripts/run_loop.py --live            # Phase 1: refuses to start (exit 2)
uv run python scripts/run_loop.py --interval 5      # change interval (default 15 min)

# === Legacy/Testing Scripts ===
uv run python scripts/run_cycle.py --agents deepseek    # single cycle, no trading dept
uv run python scripts/generate_report.py
```

pip still works: `pip install -r requirements.txt -r requirements-dev.txt` (both files are exported
from `uv.lock` by a pre-commit hook; do not edit them by hand).

## Architecture

> **A2a.1 Stage 4 note.** The two diagrams below describe the **legacy loop** (`scripts/run_loop.py`), which can no
> longer send orders. The production path is `maq_api.services.analysis`: the scheduler or the operator starts a run,
> the four API agents are called **one after another** (not in parallel; `analysis.py:1077-1115`, A0 A3-F19), fusion
> decides, and `signal_paper` opens or manages a PAPER position. No trading-department LLM and no MT5 executor are on
> that path. See `docs/architecture/AS_IS_ARCHITECTURE.md`.

### Two-Department Design (legacy loop)
```
┌─────────────────────────────────────────────────────────────┐
│  RESEARCH DEPARTMENT (4 LLMs: GPT, Claude, Gemini, DeepSeek)│
│  Input: Market snapshot                                      │
│  Output: Direction (BUY/SELL/HOLD), confidence, regime       │
│  Note: Does NOT need to know contract specs                  │
└─────────────────────────────────────────────────────────────┘
                            ↓ Signal
┌─────────────────────────────────────────────────────────────┐
│  TRADING DEPARTMENT (1 DeepSeek Agent with MT5 tool access) │
│  Tools: get_symbol_info, get_account_info, calculate_margin,│
│         calculate_lot_size, get_positions                    │
│  Output: EXECUTE/REJECT/MODIFY + exact order parameters      │
└─────────────────────────────────────────────────────────────┘
                            ↓ Order
┌─────────────────────────────────────────────────────────────┐
│  MT5 EXECUTOR → Risk Guards → Place Order                   │
└─────────────────────────────────────────────────────────────┘
```

### Data Flow (One Cycle)
```
MT5 Terminal → Market Snapshot → Research Dept (4 LLMs; legacy loop)
    ↓
Fusion Engine (regime check + voting) → Trading Dept (1 LLM + tools)
    ↓
Risk Guards (trade/daily/account) → MT5 Executor
```

### New platform packages (2026 upgrade; strict mypy)

- **packages/maq-core**: domain types (`maq_core.domain`), event base + registry (`maq_core.events`), clocks, config schema, logging
- **packages/maq-brokers**: async `Broker` protocol, `PaperBroker`, `Mt5Broker` (MT5 adapter), `Mt5GatewayBroker` (HTTP client); `maq_brokers.testing.BrokerContract` is the contract suite every broker must pass
- **packages/maq-risk**: `RiskKernel.evaluate(proposal, context)` -- pure, deterministic pre-trade checks and sizing; `CircuitBreakers`, `KillSwitch`, `Mandate`; rules in `docs/adr/0008-risk-kernel-rules.md`
- **packages/maq-engine**: `EventStore` (append-only, hash-chained SQLite), `OrderManager` (persist before send, idempotency, reconciliation), `ExecutionPipeline` (proposal -> kernel -> orders)
- **services/mt5-gateway**: FastAPI service owning one MT5 terminal; REST + long-polled events, bearer token. In production it runs with the terminal under Wine in a container on the production VM (D-60, ADR-0016 Proposed), DEMO only
- The legacy loop (below) still does the trading; it honours the kill switch. Phase 4 moves it onto the new packages.

### Key Modules (legacy)

- **orchestrator/cycle.py**: Main cycle logic orchestrating snapshot→agents→fusion→risk→execution
- **agents/**: LLM wrappers (CLI agents for GPT/Claude/Gemini, API client for DeepSeek)
- **fusion/fusion_engine.py**: 4-model weighted voting with regime agreement (`min_agreement_ratio` 0.66 since 2026-11-19: 2 of 3 or 3 of 4)
- **risk/**: Three-layer guards (risk_guard, daily_guard, account_guard, exposure_guard, correlation_guard)
- **execution/mt5_executor.py**: Order execution with safety checks (spread, liquidity, trade mode)
- **deepseek/**: Auxiliary DeepSeek tasks (challenge arbitration, daily summary, regime analysis)
- **validation/**: Paper trading, backtesting, go-live criteria checking

### Agent Output Schema
Agents must produce JSON matching `agents/prompts/output_schema.json`. Key fields:
- `action`: BUY | SELL | HOLD
- `confidence`: 0.0-1.0
- `volume`: proposed lot size -- advisory only: the executor sizes from the risk budget and the proposal can only shrink it
- `risk.stop_loss_pips`, `risk.take_profit_pips`
- `context.regime`: trending_up | trending_down | ranging | volatile

### Configuration Files (config/)
- `tool_config.yaml`: MT5 path, snapshot settings, audit/logging toggles
- `model_config.yaml`: CLI commands for each agent
- `deepseek_config.yaml`: NVIDIA endpoint, rate limiting (40 RPM)
- `fusion_config.yaml`: Voting weights, agreement thresholds
- `risk_config.yaml`: Per-trade, daily, and account-level limits
- `execution_config.yaml`: Enable/disable live execution, dry_run mode

All seven files are validated by the schema in `packages/maq-core/src/maq_core/config/` (unknown keys
are errors, risk values are capped by hard limits in `limits.py`). Any key can be overridden with an
environment variable `MAQ_<FILE>__<KEY>__<SUBKEY>`, e.g. `MAQ_RISK__TRADE_LEVEL__PER_TRADE_RISK=0.005`.
`tools/config_loader.load_yaml` applies the same validation for legacy code. When you add a key that
code reads, add it to the schema too.

### Execution is locked (TECHI Agent Quant Phase 1; still in force, verified at runtime 2026-11-28)
- Every broker write goes through `maq_core.safety.require_broker_write` and is refused while
  `BROKER_WRITES_LOCKED` is `True` (a code constant, not config). See ADR-0010.
- `run_loop.py --live` refuses to start; `run_once` forces dry runs; `run_paper_cycle.py` never calls
  the executor; the gateway's write routes answer 403; `maq-api` holds only a `ReadOnlyBroker`.
- Do not add write paths that bypass the boundary, and do not flip the constant without review.
- Tests that need writes against *simulated* terminals use the `simulated_broker_writes` fixture;
  `tests/test_execution_lockdown.py` must keep passing without it.

### Phase 2 additions
- Gateway: DEMO-only data routes (423 otherwise), `/status`, `/symbols`, login never served; the CLI
  refuses public binds and non-DEMO accounts. Mac side: `maq_api.services.endpoint` (URL policy) and
  `services.market` (backoff, `rejected` state, symbol resolution, `diagnose()`).
- AI analysis: `maq_api.services.analysis` -- research runs need `MAQ_API_ENABLE_PAID_ANALYSIS=1`
  (the ceiling) and the panel switch `paid_analysis_switch` (ADR-0018 Amendment 2; default off),
  a request and a one-time confirmation; every agent is called exactly once (no SDK retries, no
  repair, no tools). Never add retries or automatic paid calls, except the operator-enabled
  schedule of ADR-0018 Amendment 3 (`services/analysis_schedule.py`, off by default, reauth). Agent statistics exclude
  simulated/fixture runs.
- Legacy MT5 modules use `tools.mt5_import.load_mt5()`; they import without MetaTrader5 and raise
  `RuntimeError` on use. `tests/test_without_metatrader5.py` checks this in a clean interpreter.
- New non-GET API routes must be added to `maq_api.app.ALLOWED_WRITE_ROUTES` (and never reach a broker).

### Phase 2.5 additions
- Freshness: `maq_api.services.freshness.classify` is the only quote classifier (fresh / stale /
  market_closed / unavailable, UTC). Only `fresh` is a price; research runs require it plus current
  bars. Future-dated quotes mean a wrong gateway `--server-offset-hours` (`auto` supported).
- `AnalysisRun.simulated` (migration 0003) decides "not real AI". Provider statistics, last
  success and daily counts must filter `simulated = false`; never count simulated outputs.
- Analysis pipeline: idempotent create (`Idempotency-Key`), atomic `queued -> running` claim,
  per-provider timeout via `_call_once`, no retries, provenance on every run; requests left
  `queued`/`running` become `interrupted` at start-up and are never resumed.
- Provider readiness: `services.agent_probe` reports installed / authenticated / reachable /
  model_accessible; what a free check cannot prove is `unverified`, never `yes`. Probes never
  send a prompt.
- Build metadata is captured at start-up (`services.runtime`); `/api/v1/runtime` reports the
  detected topology. Do not hard-code machine roles (no "Mac backend") in code or UI.

### Phase 3.2a additions (local security foundation, ADR-0015 Proposed, D-48)
- CLI agents run only through `maq_core.process.CliRunner`: argv list, `shell=False`, executable
  pinned (absolute path + SHA-256, never re-resolved), approved templates only
  (`maq_core.process.templates`), prompt on stdin, allowlisted child env (no `NODE_*`, `MAQ_*`,
  provider keys), verified process-tree kill. Never add `shell=True`, `list2cmdline` or `cmd /c`.
- Every `/api/v1` route passes `maq_api.routes.deps.authorize` (app-level dependency). New routes
  must be classified in `maq_api.permissions` (public list is exactly 6 routes since OD-36 A) and non-GET routes
  added to `ALLOWED_WRITE_ROUTES`; GET handlers have no side effects.
- Non-GET requests need an allowed `Origin` (`HostOriginGuard`) and `X-CSRF-Token`; unknown
  `Host` → 400. `X-Forwarded-*` are honoured only from `MAQ_API_TRUSTED_PROXIES` (exact IPs).
- Secrets come from `*_FILE` settings (`maq_api.secret_files`); a bad file fails closed, never
  falls back to env. `serve --behind-proxy` refuses env secrets.
- Credential store: `maq_api.security` (file KEK `…_v<N>`, AES-256-GCM + AAD). TOTP is mandatory;
  there is no bypass flag. `secrets`/`admin` commands are host-only and never run from the web.
- Tests sign in through the real flow (`tests/auth_support.py`; `make_client(authenticated=False)`
  for anonymous cases). Migration head was 0006 at that time (now: see "Strategy Factory SF-1"); `test_migrations_roundtrip.py` checks every
  revision on SQLite and (with `MAQ_TEST_POSTGRES_URL`, db name `*_test`) PostgreSQL.
- Historical (3.2a): local Docker (`compose.yaml`) was BLOCKED for real use until PostgreSQL 18.7 was verified; 18.6
  only in throw-away CI/test containers. Production has run `postgres:18.7-alpine` by digest since 2026-11-16 (A0
  `07_…` §7; the Alpine choice is draft D-55, never recorded in DECISIONS.md). Images by digest, binaries by SHA-256, actions by SHA.
- Auth invariants (review R3): accept a TOTP step only through `AuthService._claim_step` (a
  conditional UPDATE, never a plain attribute write); every password/TOTP check honours the
  lockout and refuses with one generic error that does not say which factor failed. A Compose
  service that mounts a 10001-owned secret runs as `10001:10001` (`TestComposeHardening`).
- Audit chain serialization (v03.4.6, review F-1): on PostgreSQL `audit.append` takes only the bounded advisory
  lock (`lock_chain`, held until COMMIT); never hold a process-local lock while waiting for a database lock.
- Audit chain (A-1, D-52): migration 0004a adds triggers that refuse UPDATE/DELETE (and
  TRUNCATE on PostgreSQL) on `config_audit_events`; never add code that edits or prunes it, and
  never delete operators (the `SET NULL` FK would rewrite audit rows). Tests that simulate an
  owner-level tamper drop/disable the triggers first. `maq-api audit head` gives the anchor,
  `audit verify-config --anchor` checks it; the backup writes `techi-<stamp>.anchor`, and
  `restore` (compose profile `backup`) restores only into a NEW database.
- A failed sign-in's global delay is carried on `AuthError.delay` and slept in
  `routes.auth.error_response`, after the DB session committed (A-4). `serve --behind-proxy`
  refuses non-private `MAQ_API_ADMIN_NETWORKS` (A-3); `serve --port` sets `MAQ_API_PORT` (F-W7-1).
- `tools/ci/compose-rehearsal.sh` (CI job `compose-linux`) runs the real `compose.yaml` on
  native Linux: migrate, backup, restore, anchor and tamper checks.

### R5-B additions (Linode readiness; Linode target SUPERSEDED by the on-prem VM, ADR-0014 candidate superseded; the generic parts below still apply)
- Cloud = `compose.yaml` + `compose.linode.yaml`: no Caddy (`local-caddy` profile, no port), no
  published port, no `build:`, every deployment value a required `TECHI_*` variable (no
  production IP or domain in Git). Networks `ingress`/`backend` internal, `egress` outbound;
  NPM (D-53) is outside the project. `tests/test_compose_linode.py` renders the merge.
  `check_ci_policy.load_compose` reads Compose's `!reset`/`!override` tags.
- `MAQ_API_REQUIRE_POSTGRES=1` refuses the settings without a PostgreSQL URL (no SQLite
  fallback); `serve --behind-proxy` refuses SQLite regardless. A bad DB URL is a
  `SettingsError` that never echoes the URL.
- Readiness is `maq-api ready [--json]` (host command), not an HTTP route; `/api/v1/livez`
  stays exactly `{"status": "ok"}` and the public route list stays exactly six (four + the two passkey
  sign-in routes, OD-36 A).
- Logging: `maq_api.logging_setup` (`MAQ_LOG_FORMAT=json|text`); applied only through
  `uvicorn.run(log_config=…)` in `serve` (never `dictConfig` from other commands: it would
  replace pytest's handlers). `RequestContextMiddleware` writes the access log without the
  query string and always generates `X-Request-ID`. Never log bodies, headers or secrets.
- Host tools (`deploy/techi_ops`, `tools/release`) use the standard library only, default to
  dry runs / read-only, and exit 3 (BLOCKED) when an unapproved tool (`age`, S3 client) or an
  open decision (OD-12 e-mail) is needed. Backups are encrypted on the host; plaintext stays
  in the tmpfs staging dir and is removed only after the sealed set verifies.
- `maq-api state snapshot` needs an explicit `--state-dir`/`MAQ_STATE_DIR` (never derived).
- `tools/ci/edge-rehearsal.sh` (CI `edge-linux`) runs the cloud overlay behind an NPM
  *emulation* (Caddy): it never proves NPM's own behaviour. Listener :8443 models NPM's
  X-Real-IP trust on purpose (the client can choose its address there).

### R5-D additions (corrective; nothing deployed)
- Behind the proxy a loopback client address never counts as the admin network
  (`AuthService(loopback_is_local=False)`, wired from `create_app(behind_proxy=...)`); the cloud
  keeps `TECHI_ADMIN_NETWORKS` empty. Never grant privileges from a forwarded address.
- Host TOTP enrolment `maq-api admin enrol-totp` is prepared but gated by the code constant
  `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` (ADR-0015 amendment pending). Refusals are
  raised only after the session commits (failure counts, lockout and audit must persist).
- Backup sets: `load_set` binds every listed file to the set's own stamp; retention counts
  verified sets only and never deletes invalid ones; plaintext only on tmpfs (or an explicit
  `--plaintext-on-disk-ok`); upload re-checks the age structure.
- Release: `verify` needs the archive SHA-256 and a recorded passing Grype scan of the same image id
  (`build --scan-with`); a signature is optional and checked only with `--allowed-signers` (OD-38, 2026-12-04).
- Engines use `hide_parameters=True`. `maq-api ready` never creates a SQLite file.
- Repository text in R5 paths holds no globally routable IPv4 address (`test_public_ip_hygiene`).
- POSIX-only test parts use `tests/markers.py` (`posix_only`, `posix_shell`); fakes run through
  `sys.executable`, never a shebang.

### R5-H3-D additions (trading safety behind the locks; nothing enabled)
- Three code constants in `maq_core.safety`: `BROKER_WRITES_LOCKED = True` (master) and, under it,
  `MANUAL_DEMO_WRITES_ENABLED = False` / `AUTO_DEMO_WRITES_ENABLED = False`. A write needs the master
  lifted **and** its origin's constant. `WriteOrigin.AI` is refused everywhere, paper included.
  This implements the ADR-0010 Amendment 1 **draft** (not yet accepted). Never flip a constant
  without a separate, reviewed approval.
- `OrderRequest.origin` (default `strategy`) travels to the gateway and the MT5 adapter. Adapter and
  transport layers use `relayed` only for close/modify/cancel.
- Every broker write needs a configured `ExecutionPolicy` (DEMO `(server, login)` allowlist, symbol
  allowlist, `max_volume_per_order`). Without one: `no_execution_policy`. Logins never go into a
  message or a log line. A MODIFY must keep a positive stop (sl=None would delete it in MT5).
- The MT5 adapter and the gateway read the account **fresh** right before every write
  (`Mt5Broker._confirm_account`, `AccountGuard.fresh`). A cached account kind never authorizes a
  write. While the constants refuse, they refuse without reading the terminal.
- The gateway has a local kill switch (`--kill-switch-file`). If the file exists, or its state
  cannot be read, or none is configured, **submit and modify** answer 423. Close and cancel stay
  possible: they reduce risk, and a flatten needs them. The engine works the same way: its kill
  switch blocks new orders only.
- The order origin is **trusted, not proven** (H3D-8): any gateway-token holder can claim
  `operator_ticket`. No production module may construct that origin until a reviewed order-intent
  service exists (`test_no_production_code_claims_an_operator_ticket_yet`). Per-origin gateway
  credentials are a precondition for lifting any mode lock.
- `OrderManager`: "no broker record after the grace period" is **not** a rejection. It becomes
  `OrderOutcomeUnknown`, and only `resolve_not_executed(operator=, reason=)` settles it, after a
  final look-up and a positions check. While any order has an unknown outcome, new orders are
  refused (`unresolved_orders`). The kill switch, duplicate detection and `OrderLimits` (counted
  from the log) guard new orders only; closes are never blocked by them. Every refusal is an
  `ExecutionRefused` event with all of its codes.
- Tests: `unlocked_boundary` (root conftest) lifts the constants but keeps every other rule. Use it to
  test the defences behind the locks. `simulated_broker_writes` still bypasses the boundary for
  adapter mechanics.

### F3/F4 additions (ADR-0018: UI-managed credentials)
- Settings → AI Providers (`routes/config_center.py`, `services/ai_accounts.py`, `providers.py`,
  `api_agents.py`) and Settings → MT5 accounts (`routes/mt5_accounts.py`,
  `services/mt5_accounts.py`). Keys and passwords are write-only (credential store); every write
  needs reauth (password + TOTP, or the 5-minute session window, Amendment 1).
- Paid analysis needs the server ceiling `MAQ_API_ENABLE_PAID_ANALYSIS=1` AND the panel switch
  (Amendment 2). AI API clients use `max_retries=0`; one call per agent, as before.
- The gateway admin route `POST /admin/session` exists only with `MAQ_GATEWAY_ADMIN_TOKEN_FILE`
  (never the read token). It logs in and reads the account kind; it has no order path. An active
  broker account is always DEMO (api check + DB constraint + gateway refusal/exit 3).

### MT5 account switch safety (v03.4.8, F-01/F-03/F-04)
- DEMO server allowlist `maq_core.demo_servers` (exact names; default MetaQuotes-Demo, ICMarketsSC-Demo;
  `MAQ_MT5_DEMO_SERVERS`, gateway `--demo-servers`): checked at create/update, before a credential is read or
  decrypted (`mt5_accounts.check_target`/`login_request`/`run_login`) and by the gateway before `mt5.login`.
  Never a suffix rule; the post-login DEMO check and `ck_broker_accounts_active_is_demo` stay.
- Every terminal login goes through `services.account_transition.AccountTransitions` (idle / activating /
  reconciling / verifying / rolling_back / degraded; in memory, `--workers 1`). Never log the terminal in
  outside a `Ticket`; a second switch is refused, the reconciler checks the generation before it logs in.
- Fail closed: while not idle, or when the terminal is not on the active DEMO row (`AppContext.account_hold`),
  the monitor holds its data and paid analysis refuses. The gateway's session state (`/status` `session`)
  refuses data/events/writes unless idle; a failed login is restored + verified or ends `degraded`.
- Gateway (v03.4.8 image): every data request reads the account fresh (no cached kind authorizes data), bounded
  by `account_read_timeout` (10 s; unreadable = 502); a `--login` bootstrap the terminal does not report exactly
  refuses to start (exit 2) or, with the admin route, starts `degraded` and is never used as a restore target.
- `maq-api mt5 audit-servers` (read only, masked) lists stored rows off the allowlist; remove them in
  Settings -> MT5 accounts (Delete).

### AI spend (2026-11-22)
- `maq_api.services.ai_costs`: `AgentOutput.cost_usd` is an ESTIMATE = provider-reported tokens x a
  per-model list price (`DEFAULT_PRICES`, `PRICES_AS_OF`; operator overrides via
  `PUT /settings/ai-prices`, stored in `DashboardSetting` `ai_prices`). It is filled at the end of a
  real run, re-estimated for every real call at start-up and when prices are saved. Simulated and
  fixture/synthetic runs never cost anything; an unknown model is reported, never priced by guess.
  Gemini's `thoughtsTokenCount` is billed output and is counted in `completion_tokens`.
  `GET /ai-costs` gives totals (today UTC, 7/30 days, all), per model, per day and the latest runs.
- v03.4.8 (AI_SCHEDULER_QUOTA_AND_RELIABILITY_REPORT): a run the schedule did not start (manual, crypto veto) may
  only use an account's daily calls left after `analysis_schedule.reserved_calls` (the scheduled runs still planned
  today, UTC); scheduled runs pass `scheduled=True` and keep the plain limit. Never raise a limit to make room. A
  billed cut-off/refusal keeps its tokens (`ProviderOutputError.usage`). The direct DeepSeek API gets
  `request_defaults.thinking` as `thinking.type` (NVIDIA as `chat_template_kwargs.thinking`).

### AI configuration from the UI (v03.5.0, branch techi/v0350-aiconfig; migration `0016_ai_model_registry`)
- `services/config_versions.py`: generic versioned documents (`config_versions`; immutable content + sha256,
  ORM listeners + triggers; statuses pending/active/superseded/published/discarded; one active per document).
  Writes: validate -> permission -> new version -> audit (`config.version_*`, with the diff). Rollback = a NEW
  version copying a previously applied one (re-validated). Never edit or delete a version row.
- `services/ai_registry.py` (kind `ai_model`): provider/model, capabilities (descriptive only), timeout, retries
  (RECORDED ONLY: the live pipeline keeps `max_retries=0`, one call per agent), pricing (a layer of
  `ai_costs.prices`: default < registry < operator override), USD budgets (daily/monthly, checked in
  `AnalysisService.usage_limits` next to the call limits; a budget needs a price; a billed call without an
  estimate makes it uncheckable = refused), enabled, roles. The research generator still reads ONLY the reviewed
  `research_models.yaml`; `research_options`/`research_entry_yaml` only list/export (status unverified).
- `services/ai_profiles.py`: prompts (`ai_prompt`, shipped prompt imported as v1), profiles (`ai_profile`),
  live selection (`ai_profile_selection`/`live`, activation = confirm + reauth). Default = "Current
  (imported)": account model, shipped prompt, fusion_config.yaml unchanged (byte-identical bodies,
  `test_ai_config.py::TestByteIdenticalRequests`). Fusion overrides are bounded (>= 2 agreeing agents, regime
  ratio >= 0.66) and merged for the MT5 engine only; profiles hold no risk, lock, gate or call-limit field.
- The start-up import (`ai_profiles.import_all`, no operator, one `config.versions_imported` audit entry) runs
  once; without the rows the analysis behaves as before. The model connection test is free (models list);
  a billed test needs `confirm_paid`, fresh password + code, the paid gates and the budget (UI does not offer it).

### Strategy Factory SF-1 (2026-11-23; docs/phase-3/SF_0_AUDIT.md, SF_1_FORMAT_REGISTRY.md)
- Research only: `maq_api.factory` (format `techi-strategy/1`, registry, spread profile) and
  `routes/factory.py` never backtest, open PAPER or reach a broker. A strategy is a declarative
  file in `config/strategies/` (never code, never posted as free text); its version id is the
  SHA-256 of the canonical JSON. Open points are `conventions` (`unresolved` = backtest blocked);
  never fill them silently: a decision is a new version file.
- Migration head: development is at `0027_account_type_ea_magic`, production too (2026-12-20); earlier heads: `0025_nvidia_agent` (2026-12-17), `0022_campaign_jobs` (2026-12-09, P1-10; see "Campaign job links" below; before it `0021_trading_terminals`, multi-terminal MT-1, see "Multi-terminal" below); production is at 0020_research_evidence since v03.6.0-rc1 (2026-12-01 16:03 UTC): 0018 v03.5.1 Part B schema (promotion disabled: MAQ_API_ENABLE_PROMOTION unset), 0019 research_jobs, 0020 A4-1 research evidence (append-only, never a permission). RC8 refuses schema 0020: a rollback needs a guarded `db downgrade --to 0017a_operator_passkeys` first. The A4-1 importer (`maq_api.research.importer`) runs as `techi_app`; W8 S01/S02 archives are LEGACY_UNVERIFIED only. Before 0017 (v03.5.0 linear chain 0013 -> 0014_ea_portfolios -> 0015_strategy_lifecycle -> 0016_ai_model_registry -> 0017_scheduler_context; each written on its own branch after 0013 and re-chained at integration, `down_revision` only), before it 0013 (v03.4.8: NULLable provenance columns on `market_snapshots`, see below); 0012 (v03.4.5/v03.4.6: append-only `strategy_assignments`, the single-MT5 Strategy Router, ADR-0020 Accepted 2026-11-25 for the record-only router; the 0012 downgrade refuses while the table holds rows unless `MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS=<count>`); the nine `factory_*` tables are append-only (ORM listeners + triggers);
  0011 adds the Phase B campaign tables (docs/phase-3/SF_B_AI_GENERATOR.md).
- Phase B (AI generator): the AI returns DATA only (closed pydantic models in `factory/candidates.py`);
  it fills indicators (campaign parity allow-list), entries, exits (campaign bounds) and stricter
  filters; risk, costs, execution, conventions and gates are copied from the frozen template.
  A paid call needs the server ceiling, the panel switch, an enabled account and
  `--confirm-paid-call`; a reservation row is written before the call; one call, no retry; budget
  <= 10 candidates / 2 calls / 2 USD per campaign. Research shown to the generator must have
  provenance proving its market data lie outside the hold-out (`factory/research.py`).
- v03.4.9 research models (local; docs/phase-3/SF_B_AI_GENERATOR.md "Research models"): the generator's model,
  capabilities and prices come ONLY from `factory/research_models.yaml` (reviewed, shipped with the code; never
  `services/ai_costs` or operator overrides). `model` = a `verified` entry with sourced pricing (no name pattern);
  optional `effort` (never `max`) is the only reasoning control sent; never send thinking, sampling, tools /
  tool_choice or a prefill (`check_generator_request`). Another model or an explicit effort stores a `model_profile`
  snapshot (in the sha); a body without them stays byte-identical and uses the frozen `legacy_basis` (never edit it).
  A profile never raises a ceiling. A budget above 2.00 USD / 32 000 tokens only with a pre-registered
  `budget.operator_override` (≤ 8.00 USD / 64 000 tokens; calls and candidates never raised) and the operator's
  `campaign-create --approve-budget-usd` at creation.
- SF-2a (docs/phase-3/SF_2_BACKTEST_LAB.md): `factory/indicators.py` is point in time (never read a
  later bar); evidence rows are `factory_trials` with kind `evidence_*` (never counted as backtest
  trials); MT5 data come from `tools/mt5/TechiFactoryExport.mq5` (DEMO only, no orders) through the
  host command `maq-api factory evidence-mt5 < file` (stdin), never a web upload.
- IC-2a: evidence is per broker server (`evidence.status(version, server)`, `by_server`); never count
  one broker's evidence, quotes or swap for another. C-07 uses only quotes of the export's own server
  (gateway quotes when the active account is on it, else an MT5 tick export of that server).
- SF-2C (v0.3): the MT5 bar spread column is the broker-reported `MqlRates.spread` (`techi-bar-spread/2`; minimum-spread
  equivalence observed only on an IC Markets 2024-2025 sample, unverified for 2018-2021), never an execution cost; fills pay the
  frozen `evidence_spread_profile` of the server and account type (`factory/spread_profile.py`, streamed;
  `engine.SpreadModel`); server time only via `factory/timezone.py` and the recorded D-SF-9 rule.

### Strategy lifecycle + Strategy Manager (v03.5.0; migration 0015_strategy_lifecycle, after 0014_ea_portfolios)
- `factory/lifecycle.py` (second half): a version's state = its latest `strategy_lifecycle_events` row (append-only,
  hash-chained, each linked to a `config_audit_events` row), except that the evidence states (registered / backtested /
  qualification_passed) are DERIVED at read time from `factory_trials` + campaign `results` (never stored, never
  rewritten), and any recorded backtest FAIL dominates every non-terminal state. Only `EDGES_FROM` exists;
  `qualification_passed` only from a PASS trial listed as PASS in its campaign's recorded results.
  `lifecycle_state(version_id)` is the EA bridge interface (fail closed: unknown id raises); bridges register
  `register_assignment_provider` / `register_trade_counter`.
- Hold-out (`factory/holdout.py`): once per version (the `claimed` row of `strategy_holdout_evaluations` is committed
  BEFORE evaluating; UNIQUE version + kind), needs `qualification_passed`, a non-synthetic source needs
  `MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<version id>`; no route or job evaluates it (v03.5.1: only the host command, with a
  sealed dataset source; see "Strategy promotion" below).
  A synthetic outcome never makes a version PAPER-eligible. Never read the protected hold-out. The code boundary is `HOLDOUT_START` 2026-08-11T01:30Z (the research EA uses
  2026-08-11T00:00Z); until OD-06 picks one, agents treat XAUUSD data on or after **2026-08-10T00:00Z** as protected
  (docs/GOVERNANCE.md §3).
- `paper_completed` / `demo_eligible` need >= 8 weeks IN paper_active (paused time excluded) AND >= 100 closed trades
  of the version's `qualified_paper` portfolio (`ea_trades`: strategy_version_id, closed_at, portfolio_kind; absent =
  not met). Archive = a lifecycle transition (refused with an active assignment); it changes no count, N or gate.
- `factory/manager.py`: only `strategy_drafts` rows may be deleted, and only unregistered drafts without evidence or
  dependents; registered versions, trials, campaigns and their DSR contribution are never deleted. Clone = new draft.

### Strategy promotion + operator approvals (v03.5.1 release line: NOT built, NOT deployed; docs/phase-3/SF_PROMOTION_PIPELINE.md; migration 0018)
- On the v03.5.1 line the migration head is `0018_strategy_promotion` (after 0017): append-only `strategy_holdout_datasets`,
  `strategy_approval_requests`, `strategy_approval_decisions` (triggers + ORM listeners; downgrade refuses with rows
  unless `MAQ_ALLOW_DROP_STRATEGY_PROMOTION=<datasets>+<requests>+<decisions>`). `factory_approvals` (0010) stays unused.
- `mark_paper_eligible` / `mark_demo_eligible` exist ONLY through `factory/promotion.py` (request -> decision; an approved
  decision records the transition via `lifecycle.transition_version(grant=...)`, every guard re-checked). Never record
  them as a plain operator action, never build a `lifecycle.Grant` outside `promotion`. A decision needs a FRESH
  password + TOTP (the reauth window never counts) and the evidence sha256 of its request; a changed evidence refuses.
  Approvals are never edited or deleted.
- OD-P1..OD-P4 live ONLY in `factory/promotion_decisions.py` (`DECISIONS`, one reviewed constant, validated, recorded with
  every approval/claim/evaluation; defaults = the first build). Never add a second switch (env/web) for them; OD-P3 can
  only be stricter than G5. OD-P5 procedure: docs/phase-3/SF_PROTECTED_HOLDOUT_PROCEDURE.md (`holdout-seal` never parses a bar).
- The protected hold-out is read ONLY by `holdout_dataset.load` (committed claim naming the dataset + the authorization env
  naming the version; sha256/size before parse). Descriptors are registered/verified without reading a bar. The one-time
  evaluation runs only from the host command `maq-api factory holdout-evaluate` (dry run default; `--execute
  --confirm-version <id>` + `MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<id>`), never from a route or a job; it uses the frozen
  `protocol.GATES` and the passing trial's recorded costs and is never a `factory_trials` row (N unchanged).
- A synthetic hold-out never promotes in production paths (`promotion.production_policy`). `promotion.synthetic_test_policy`
  is the only, TEST-ONLY seam (raises outside pytest; rows marked `synthetic_seam`). Tests use synthetic sealed fixtures only.
- `demo_eligible` is a record: it never lifts a `maq_core.safety` lock or enables an order.
- Release line: `factory/holdout_eval.py` is engine-only (with engine/backtest/protocol). Promotion code that ships must
  not import them at module level: gates via `campaign_results.GATES`; `holdout_dataset.engine_available()` gates the loader
  and the evaluation (`promotion.engine_not_in_build`, refused before any claim or read).

### Market data provenance (v03.4.8, F-02/F-05/F-06/F-07; migration 0013)
- `maq_api.market_provenance.AccountIdentity` = server + MASKED login (+ broker company, account kind); the raw
  login never enters the API. The monitor observes it at the start of every poll and confirms it after the reads;
  each `QuoteState` and `market_snapshots` row carries the identity it was read under (`broker_server`,
  `broker_company`, `account_kind`, `account_login_masked`). NULL = unknown (legacy rows, Binance): never back-fill.
- An observed identity change discards quotes, symbol specs, the symbol list, positions and deals before anything
  is read for the new account (event `mt5_account_identity_changed`); a change during a poll keeps nothing of it.
- Server-scoped readers use `server_clause(server)` (NULL never matches): SF-1 cost profile (one server: requested,
  else the active DEMO account's, else the observed one), the C-07 gateway branch, the PAPER equity curve (positions
  with `details.quote_provenance`), the quote history. New PAPER rows / exit evidence and analysis provenance name
  the server; existing rows are never rewritten. Paid analysis refuses data whose identity changed during the read.

### SF-R market-only research (v03.4.4; docs/phase-3/SF_R_MARKET_RESEARCH.md, ADR-0019)
- `factory/market_research.py` builds `techi-market-research/1` from the registered export's IN-SAMPLE bars only
  (`protocol.split` `[0, is_end)`), the frozen modeled cost profile and the trials' `in_sample` blocks; it never
  imports services/brokers and never reads a live analysis, account, PAPER or quote. Identity = sha256 of the
  canonical JSON (no runtime timestamp). Recorded once as `evidence_market_research` (never a backtest run: N
  unchanged) by `maq-api factory market-research` (dry run unless `--execute`).
- A campaign with `research_snapshot` keeps `ai_research: excluded`, its `research_context` must be the
  snapshot's (`window: is_only`), and its generator (`techi-generator/3`, `SYSTEM_MARKET`) sees `ds:*`, `mr:*`,
  `tl:*` only: never a `tr:*` item, an out-of-sample number, a verdict or a gate. Campaigns without a snapshot
  keep the v03.4.3 body and behaviour.

### SF-MTF multi-timeframe research (v03.4.5 P3; docs/phase-3/SF_MTF_MULTI_TIMEFRAME.md)
- `factory/timeframes.py` (`techi-aggregate/1`) derives M15/H1 from the verified M5 bars: UTC-aligned buckets,
  complete buckets only (gaps dropped and reported, never filled), never across a given end index/boundary.
  Derived bars are `broker_verified: false`: never present them as broker M15/H1 data or MT5-parity-verified.
- `market_research.Frame(5)` must stay equal to the v03.4.4 constants: the M5 snapshot hash is pinned
  (`test_factory_timeframes.py`). `build_aggregated` splits on M5 FIRST, then aggregates in-sample M5 bars only.
- `campaign.day_exit_bounds` (M5 288 / M15 96 / H1 24) applies only to non-M5 templates without explicit bounds.
- v03.4.7 (branch techi/sf2c-mtf, local; docs/phase-3/SF_MTF_MULTI_TIMEFRAME.md section 14): `techi-generator/4` only
  through the explicit pre-registration field `generator`; v2/v3 prompts, schema and layout are pinned
  (`test_factory_mtf_pins.py`). An M15/H1 template needs v4 + a `techi-market-research/2` snapshot of its own
  timeframe; v3 reads format 1 only (refused otherwise, never a fallback). Derived snapshots are format 2 only;
  the M5 format-1 snapshot (`59da50df`) is unchanged. Backtests of M15/H1 split on M5 first
  (`backtest.trial_bars`); the engine step comes from `spec.timeframe`. DSR N is CUMULATIVE across the
  `campaign.PROGRAM_FAMILIES` members (M5 + M15 + H1): never reset, never reduced; the DSR formula and gates are
  unchanged. Templates `SF-XAU-{M15,H1}-MOM-001.v0.4.yaml` are new files, not registered.
- Native parity (branch techi/sf2c-native; SF_MTF section 15): `tools/mt5/TechiNativeExport.mq5` writes
  `techi-mt5-export/2` (DEMO only, no trade code, refuses bars past the in-sample end); `mt5_export.parse(data)`
  stays format 1 only (format 2 only via `formats=`); `maq-api factory native-parity` (`factory/native_parity.py`,
  no DB, no route) compares native vs `techi-aggregate/1` candles and MT5 vs canonical indicators. Status
  BLOCKED until the operator supplies native exports: never fabricate broker-native data, never mark derived
  bars broker-verified from a synthetic test.
- v03.4.10 (SF_MTF section 16): `techi-generator/5` only through the explicit pre-registration field `generator`;
  v2/v3/v4 bytes are pinned (`test_factory_generator_v5.py`). Every validator bound comes from
  `candidates.allowed_values` (frozen in the pre-registration, rechecked before every call) and appears in the v5
  schema (`contract_v5`) and the ALLOWED_VALUES prompt section: never write a bound by hand in one place only.
  FEEDBACK (call 2+) reads candidate/generation rows only, never a trial or any out-of-sample datum (D-1).

### Research laboratory v03.5 (local; docs/phase-3/SF_RESEARCH_LAB.md)
- `factory/research_lab.py` composes a closed `LabForm` into a `techi-campaign/1` (generator 5); preview = create(preview)
  + `generator.preview`, always rolled back; create needs reauth + `approve_budget_usd` = the exact budget + the previewed
  shas (the request is re-rendered; any difference rolls back). `SCHEDULED_RESEARCH_RELEASED` is
  `Final = False`; `PAID_GENERATION_FROM_UI` is True since 2026-12-04 (operator release, v03.9.4-rc2) for research
  campaigns only (the api AI loop). Never add a web route that generates (lab paid calls: host `--confirm-paid-call`). Models come from `research_lab.research_models()` (the adapter point; verified entries only).
- `objective` (v5 only, in the sha, quoted data) is refused when `campaign.objective_problems` finds a date/year, OOS /
  hold-out / forward period, result/statistic, trial/candidate/campaign reference, percentage/money or an instruction.
- `factory/cost_models.py`: `techi-cost-profile/1` = read-only view of the recorded Standard evidence (never rewritten);
  `techi-cost-profile/2` = IC Raw from recorded data only, every assumption labelled verified/unverified, commission
  3.50/side "public price, not yet verified on an account statement"; recorded (`evidence_cost_model`, never counted in N)
  only by `maq-api factory raw-cost-model --execute --approve-sha256 <sha>`. Raw in a campaign = explicit `cost_model`
  with `unverified_assumptions_acknowledged`; absent = Standard, the earlier body byte for byte.
- Release post-checks: append-only histories are checked as prefix + ">= N" (`tools/release/postcheck_helpers.py`),
  never "== exactly these".
### TECHI EA bridge (v03.5.0, deployed but inert: no HMAC key mounted, EA overlay off, 0 portfolios; protocol spec kept outside Git at work/specs/TECHI_EA_PROTOCOL_V1.md, not in this repository; migration 0014_ea_portfolios)
- `maq_core.ea_protocol` is the only canonical JSON / digest / HMAC implementation (Python `json.dumps`
  sort_keys, compact, `ensure_ascii=False`; key = decoded hex of the key file). The published vectors
  `tests/fixtures/ea_protocol_vectors.json` are shared with the MQL5 EA: a change is a new protocol version.
- Gateway (`maq_mt5_gateway.ea`): `POST /admin/ea/manifest|command|context` (ADMIN token) validate, number
  (manifest+command share one per-portfolio stream, context one per symbol; persisted BEFORE the write),
  sign and write atomically into `MQL5/Files/techi`; `GET /ea/status`, `GET /ea/ledger/{portfolio}` (read
  token). The key only from `MAQ_EA_HMAC_KEY_FILE` (opt-in `compose.onprem.mt5-ea.yaml`); without it every
  EA write is 503. Never log or return the key; never add an order route; demo refused while locked.
- api (`maq_api.ea`, `routes/ea.py`): append-only `ea_portfolios`/`ea_assignments`/`ea_events`/`ea_trades`.
  experimental_paper = any registered version, flagged `not_qualification` (never a factory trial, DSR,
  hold-out or AI Fusion PAPER row); qualified_paper only when `ea.lifecycle.lifecycle_state` is
  `qualified_paper_eligible` (`unknown` refuses; re-checked at every start); demo refused while any
  `maq_core.safety` lock holds; REAL does not exist; AI_FUSION never runs in the EA. Risk/sessions only
  tighten the version. start/resume and configuration need reauth; pause/stop/emergency_stop do not
  (risk-reducing). GET handlers read the DB and the importer's memory only (no gateway call).
- Gateway `/status` reports `account_company` (MT5 `account_info().company`); the api identity uses it.
  The trade-server offset is re-detected after every successful admin login (`clock.KNOWN_SERVER_RULES`).

### A7 AI diagnostics (2026-11-30, techi/development; not deployed)
- `services/ai_diagnostics.py` + `GET /ai-diagnostics[/evidence]` (read only, `_R`), page `/diagnostics`. Computed only
  from closed AI-signal PAPER trades of one ledger joined to their real (`simulated = false`) run, agent outputs and
  fusion decision; outcomes in R (`profit / risk_money`). Never replays quotes or bars, never changes a decision,
  parameter or lock. Shadow/EA/factory records are other tables and stay out.
- Epochs (OD-23 A) = release + fusion config sha + AI profile version from run provenance. Trades opened on or after
  `PROTECTED_FROM` (2026-08-10, OD-06 A) are monitoring only: the evidence export (`techi-ai-evidence/1`, no price
  levels) marks them `learning_eligible: false` until OD-07. Agents test with synthetic fixtures only.
- `maq_api.intelligence` (offline, never imported by the live path): `counterfactual` (horizons 5..240 min, MFE/MAE,
  stop-first on ambiguous bars, spread/slippage/commission; bar spread never a cost), `prompts_v2` (experimental
  `techi-prompt-v2-exp.1`, roles trend/breakout/mean_reversion/risk, mandatory `hold_reason`), `shadow` (arm A = current
  answers + live fusion, arm B = V2 roles + pre-declared role fusion). CLI `maq-api a7 counterfactual|shadow|prompts`
  reads a dataset file only. `check_data_access`: synthetic always; `authorized_dev` only with a reference and before
  2026-08-10; the protected window stays closed while `FORWARD_DATA_POLICY` is None (OD-07); refusal = exit 3.
- V3 (dev): every live run records `provenance.decision_snapshot` (`services/decision_snapshot.py`: the exact snapshot,
  its sha256, per-agent prompt sha256, schema sha256, hold-out flags; record only, the agents' input is unchanged).
  `intelligence/fusion_v3.py` (experimental, offline): regime x horizon specialist fusion; categories DIRECTIONAL /
  CONDITIONAL / HOLD / ABSTAIN / RISK; deterministic hard checks first and never bypassed; a replay dataset limit (no
  forming bar) is never a veto. Shadow arm C = V2 answers + V3. Reports are stored by `maq-api a7 record-experiment`
  (`config_versions` kind `a7_experiment`, metrics only) and shown by `GET /ai-diagnostics/experiments`. EXP2 is
  preregistered in `docs/evidence/a7-exp2/preregistration.json`; its data window needs its own operator manifest.
- Recorded-response tools (dev): `intelligence/replay.py` re-fuses recorded V1 answers with the V1 variants
  (`GET /ai-diagnostics/replay`, zero calls, no outcomes: protected window; `V1-live` must reproduce the record);
  `intelligence/cost_opt.py` (compact columnar context, cacheable system prefix, savings estimate from recorded usage;
  `GET /ai-diagnostics/cost-optimization`; `live_user_message` is pinned to the live builder by a test). Diagnostics add
  `costs` (input/output/reasoning/cached tokens as reported; cost per analysis / actionable signal / PAPER trade) and
  `snapshots` (coverage, eligibility); evidence records link `snapshot.sha256` (no body). Live requests never change here.

### Database pool rules (AQ #16 incident 2026-11-30)
- A request never takes a second pooled connection: helpers called from a route take the request's
  session (`selectable_agents(db)`, `paid_switch(db)`, `live_profile(db)`, `components(ctx, db)`,
  `database.ping(db)` / `current_revision(db)`). `tests/test_db_pool.py` walks every dashboard GET route and
  fails on a nested checkout (`PoolMonitor`).
- No DB access on the event loop: wrap it in `asyncio.to_thread`. Loop-thread checkouts never wait
  (`PoolMonitor._acquire_without_waiting`); request threads wait at most `MAQ_API_DB_REQUEST_WAIT_MS` (2 s), then
  `database_busy` 503 with Retry-After; release the session (`db.commit()`) before external calls.
- Sync GET endpoints commit their session before response serialization (wrapped before `include_router`).
- Observability: `GET /api/v1/system/db-pool` (async; checked out, overflow, waits, timeouts, nested and
  event-loop checkouts, long holds). The dashboard sends at most 6 parallel reads and shares identical ones.

### Passkeys (OD-36 A, 2026-11-30, techi/development; not deployed)
- `maq_api.security.webauthn` (cryptography + strict CBOR subset; no new dependency) verifies registrations and
  assertions: type, single-use challenge, exact origin, RP ID hash, UP + UV, COSE key (ES256 / EdDSA / RS256 >= 2048),
  signature, counter (synced passkeys report 0). RP ID and origin come only from `MAQ_API_PUBLIC_ORIGIN` (https, not an
  IP); `MAQ_API_PASSKEYS=0` disables. Never accept another origin and never trust an attestation statement.
- `AuthService.passkey_*`: sign-in challenges bound to the `__Host-techi_passkey` cookie, registration challenges to
  the session; registration and revocation need a FRESH password + TOTP (`reauth`, never the window). A valid passkey
  signs in during a lockout and ends it; failed assertions count towards it. `operator_passkeys` (0017a) is never
  deleted (trigger); a removal sets `revoked_at`. Host: `admin unlock`, `admin revoke-passkeys`; `reset-mfa` revokes.
- Lockout threshold is 10 (`LOCK_THRESHOLD`). Tests use the synthetic authenticator in `tests/test_passkeys.py`.

### Delivery workflow (2026-11-30; AGENTS.md "Delivery workflow")
- DEV: `dev/techi-dev up|down|restart|logs|ps|shell|admin|seed|test|web-test` (dev/compose.yaml: project
  `techi-dev`, PostgreSQL `techi_dev`, `dev/devapp.py` refuses a non-`*_dev` database, a gateway URL or paid analysis;
  MT5 is `SimulatedTerminal`). Passkeys work there on `http://localhost:5173` (the only http RP origin allowed).
- QA and plan: `tools/release/delivery.py qa|plan --from <deployed ref> [--to WORKTREE] [--run]` (component map,
  CRITICAL paths, area suites, evidence ledger `.qa-evidence/`). Host: `deploy/bin/techi-deploy apply|observe`.
- The dashboard is built into the API image: a UI change ships a new API image (web stage + final copy only) and
  recreates only the API container. The Dockerfile installs third-party dependencies in their own cached layer.

### A7 request formats and research jobs (2026-12-01)
- `RequestFormat.compact_providers` / `MAQ_API_AI_COMPACT_PROVIDERS` set compact context per agent (unset = the global
  `MAQ_API_AI_COMPACT_CONTEXT`); keep GPT standard (its answers broke under compact). Decision snapshots record
  `request_format_by_agent`. An unparseable answer raises `MalformedResponseError` (never retried); only the
  sanitized `services.response_diagnostics` entry is kept (digits masked, bounded ring), never the answer text.
- IRE-2 `maq_api.research.jobs`: job specs are closed typed DATA (no command / shell / path field), every
  reference a sha256, and any window ending after 2026-08-10T00:00Z is refused. `research_jobs` (0019, dev line) is
  never deleted; only the leasing worker finishes a job.
- IRE-1 `research_engine/` (engine/backtest/protocol + runner + broker; image `docker/research-engine`, never in the
  API image): the runner enforces the boundary at job, dataset (whole dataset refused if any bar >= boundary),
  warm-up, execution and result. IRE-5 `maq_api.research.evidence` (`techi-research-evidence/1`): docker and native
  sources are never equivalent; validate before storing; never invent unsupported metrics (empty = not reported).
- IRE-4 `maq_api.research.windows_package` (`techi-windows-test-package/1`): the tester .ini/.set are GENERATED from
  the closed `PackageSpec` and re-derived by `check_package` (never accept a hand-edited one); no `[Common]`/login,
  local agents only, `ToDate <= 2026-08-08`. The PowerShell 5.1 collector stays ASCII, read-only, no network or
  process start (`TestCollectorLint`); missing evidence is listed, never filled in; `seal_collection` is the only
  path from a collection to a native evidence bundle.
- IRE-3 `research_engine/ea_build.py`: the lab is image `techi-mt5:89107cf6f57f` (33b6eb90) + the EA lab prefix
  (MetaEditor 6328 `2fafc20e`, never logged in), never the production MT5 volume; needs an x86-64 Docker host
  (MetaEditor crashes under arm64 emulation). A rebuild of the same source gave another EX5 (reproducibility NOT MET,
  cause not established): an EX5 of record is the sha256 of its build, never replaced by a rebuild; a rebuilt EX5 needs
  its own functional acceptance; exact SHA-256 checks stay mandatory. `config/research/ex5_allowlist.json` changes only
  by review, research packages take role `research` only.

### Multi-terminal (2026-12-01; in production since v03.7.x, ledger recording off; docs/architecture/MULTI_TERMINAL_ATTRIBUTION.md)
- Migration 0021: `trading_terminals` (seed `primary` only; a REAL row is refused by `trading_terminals_guard`; `role`
  and `environment` are immutable), `terminal_account_bindings` (one live account per terminal and one live terminal
  per account; `unbound_at` is set once; never deleted), and the append-only `account_risk_limits` (`enforced = false`
  by CHECK), `execution_orders`, `execution_deals` and `account_position_snapshots`. New attribution columns are
  nullable and never back-filled. The downgrade refuses with data unless `MAQ_ALLOW_DROP_TERMINALS=<count>`.
  `db copy` skips a source seed row only when it is identical (`SEEDED_TABLES`).
- Writes go only through `maq_api.execution_ledger`:
  - bindings are audited and DEMO only;
  - snapshots need a verified live identity equal to the binding;
  - deals are idempotent per ticket, and a conflicting duplicate raises `deal_conflict`.
  - Never write these tables directly, never infer an account, and never route without `terminals.resolve_route`
    (fail closed, no fallback to `primary`). Nothing here reaches a broker.
- Read side: `terminals.binding()` reads the live binding row only (`legacy_active_account()` is a hint, never a
  binding).
  v03.7.3: primary's binding follows its ACTIVATION, recorded by `terminal_accounts.sync_observed_logins` only when
  its monitor observes exactly the active DEMO account live (closed when no account is active). A verified terminal's
  bound account gets its status and last login from that sync. A connect, first login or restart while an attempt
  is in progress is refused (`connection_in_progress`). `GET /terminals/{id}` and the page `/terminals` show missing data as unavailable, never as zero.
- MT-5 (per-terminal monitoring):
  - `terminal_gateways`: primary keeps `MAQ_GATEWAY_*`. Further terminals come only from
    `MAQ_TERMINAL_GATEWAYS_FILE`: strict, token files only, never a URL or token shared with another terminal.
    Restrictions only tighten.
  - `terminal_gateways.permissions`: the global locks AND the terminal; a missing or unreadable kill-switch file means
    halted. Never add a key that grants.
  - `services.terminal_monitor`: one read-only monitor per further terminal. Primary is derived from the market
    monitor; never poll its gateway twice. A heartbeat older than its limit makes the terminal `stale`, and
    `terminals.assess` never verifies a stale, unobserved, mismatched or rejected terminal. With more than one
    terminal configured, `TerminalMonitors.select(None)` refuses (`explicit_terminal_required`).
  - `services.terminal_reconcile`: reads never record. Recording runs only with `MAQ_TERMINAL_LEDGER_RECORDING=1` and
    a verified identity.
  - Deal history (v03.7.0 gateway):
    - `GET /deals` (read token, DEMO-guarded) serves `maq_core.domain.Deal` with the broker's own deal and order
      tickets, position id, magic and fee. `Mt5Broker.deals` leaves out non-trade deals.
    - An older gateway gives `DealsUnsupported` (unknown, never empty).
    - The sync is `terminal_reconcile.reconcile_deals`: incremental (cursor minus a 1-hour overlap), idempotent
      through `execution_ledger.record_deal`. A conflicting ticket is refused, never overwritten.
    - Primary's deals are read only by a deals-only reader, and only while recording is on.
    - Never derive a deal ticket from a position id. Never attribute a strategy except through an active assignment's
      magic number on the same terminal.
  - Account management per terminal (v03.7.x, development): ONE account system.
    - `broker_accounts` and the credential store are unchanged. `services.terminal_accounts` adds binding,
      connect and disconnect per terminal.
    - Primary keeps its activation and refuses an account bound elsewhere (`account_bound_elsewhere`).
    - A password is `mt5_password` (master) or `mt5_investor_password` (investor). It is write-only and never
      returned.
    - Connect decrypts only the bound account's credential and sends it only to that terminal's own gateway admin
      route (`admin_token_file` in the terminal gateway file).
    - Connection never changes a lock or a permission.
    - v03.7.1 retry control and redaction:
      - after a failed login, the next attempt waits 60 s; 5 failures in an hour wait an hour (`login_cooldown`);
      - `redaction.mask_account_numbers` masks journal-style account numbers in every login detail.
    - Lifecycle (`services.terminal_lifecycle` with `deploy/host/techi-terminal-lifecycle`):
      - the api only writes request files to `MAQ_TERMINAL_LIFECYCLE_DIR`; the root host service validates them and
        runs a FIXED compose command for allowlisted terminals (never primary);
      - `bootstrap` (first login through MT5's start config; a fresh terminal answers no IPC before it) seals the
        credential with the host's RSA-OAEP key;
      - never give the api a Docker socket or a free command.
  - Second terminal: `compose.onprem.mt5-ea-terminal.yaml`, installed and connected (DEMO, Raw Spread; primary is Standard: same server, other prices). Install runbook:
    `deploy/runbooks/ea-scalping-terminal-install.md` (investor password first; credentials as host file secrets only).
    ADR-0022 (Proposed) and OD-37 record the decisions D-1..D-8.

### A5 Research Learning Engine (2026-12-02, techi/development; not deployed; docs/phase-3/A5_RESEARCH_LEARNING_ENGINE.md)
- OD-18 A: `maq_api.research.spans` is ONE reviewed constant (`techi-span/1`): D factory IS, C reused factory OOS
  (veto only), H from 2026-08-10, no V span until A6. Never add a second switch. Enforced by `jobs.submit`
  (no V/H for development jobs), the importer (no V/H evidence), the validator (validation needs V) and
  `research.firewall.check` (generator-facing payloads: D only, no gate/DSR/verdict/validation key, no non-D date).
  The existing factory generator stays byte-identical; it sees IS (= D) values only by construction (D-1).
- OD-16 B: `research.profiles` RESEARCH (record-only latch, every breach recorded, uncapped only by declaration, never
  promotion-eligible) vs DEPLOYMENT_PARITY (live 3 % latch replayed, G3 10 % and every limit unchanged). Every A5
  artifact names its profile; both evidence sources are RESEARCH artifacts.
- OD-39 (supersedes OD-17 A, 2026-12-04): `research.trial_ledger` `techi-trial-accounting/2`: N_sel binds G4 (one
  unit per factory trial and per accepted non-synthetic research record; registered `stress_scenario` and
  `technical_rerun` records are executions only; hold-out looks counted; predefined representative Sharpe, never the
  best scenario); N_raw (every execution) immutable and reported. DSR formula and 0.95 unchanged. OD-40
  `research.qualification` stages (G4 diagnostic before formal PAPER); OD-41 `maq_markets.sessions` calendar. Experiments
  (`services.research_experiments`, `techi-experiment/1`) are append-only; trial kinds independent_hypothesis /
  variant / optimization / correlated / technical_rerun.
- Diagnostics (`research.diagnostics`) and lessons (`research.lessons`, `techi-trial-lesson/2`) are computed on read;
  missing data are `unavailable`, never estimated; lessons are observations; Tier-G needs D + eligible + reproduced.
- OD-09: `research_engine/validator.py` + `compose.research-validator.yaml` (network none, read-only, no secrets, no
  Docker socket, limits, write-once results); `services.research_validations` binds a result to its evidence's
  manifest. Production: the research WORKER runs on techi-bot since 2026-12-04 (`compose.research-worker.yaml`,
  `deploy/research-worker/`: control plane as techi_app, sandbox network none, 2 CPU / 3 GiB / 64 pids / 900 s).
- `research.agents`: `PAID_RESEARCH_AGENTS_RELEASED: Final = False` (never flip without approval); estimates only;
  answers must cite payload paths; post-mortem outputs quarantined. Tests use fakes; `/research/agents/run` is 403.
- Hypotheses (`services.research_hypotheses`) and the dossier (`GET /research/strategies/{version}`) never promote:
  promotion stays with `factory/promotion`.

### A6 Historical Data Infrastructure (2026-12-02, techi/development; not deployed; docs/phase-3/A6_HISTORICAL_DATA.md)
- `maq_api.research.datasets` (`techi-dataset/1`): the hold-out is refused from the export HEADER (`last_bar`,
  `requested_to`, 3 h margin; a missing `last_bar` refuses) BEFORE any row is parsed; `guard_filename` refuses files
  named in H without opening them. UTC windows only with a VERIFIED D-SF-9 rule (else TIMEZONE_UNVERIFIED); the bar spread
  is the broker-reported `MqlRates.spread` (`techi-bar-spread/2` in new manifests; older manifests keep the legacy "bar
  MINIMUM" wording, `/1`), never an execution cost; the classification is a PROPOSAL (U / registered class / C if previously
  used / V_candidate); V or D is an operator decision + span-register commit, never automatic.
- Datasets are registered only by the host command `maq-api research-data inspect|register` (dry run unless
  `--execute`); `services.research_datasets` (kind `research_dataset`) is immutable; bytes go to the evidence store
  (`datasets/`).
- `services.research_costs` (`techi-cost-profile/3`): observed = named source sha + period; modeled = stated assumption;
  unavailable = null, never estimated; stress scenarios never lower a cost; observed spreads from ticks only.
- `research.prereg` (`techi-prereg/2`): drafts only (`executable: false`, blockers listed); frozen G1-G5, profile
  DEPLOYMENT_PARITY, power floor 0.8, H refused.
- Third-party tick acquisition (2026-12-03, A6 §9): `maq_api.research.acquisition` (`sources`: Dukascopy BLOCKED, never
  downloaded automatically; HistData available, fixed-EST clock; `downloader`: plan refuses H before any request,
  originals written once, 429 stops the run, `--limit` per run, store/free-disk limits; `ticks`: streaming quality +
  M1 bars). Derived bars are `techi-thirdparty-bars/1` (no account kind, UTC as the SOURCE declares, accepted only by
  the A6 register; the research engine runner stays format 1). A third-party feed is NEVER an execution cost: the cost
  register refuses it (and the OD-33 operational evidence, and a modeled zero commission). The API only reads the
  store (`GET /research/acquisition`); downloads run as the host/container command (`compose.research-acquire.yaml`,
  egress only, separate from the network-isolated validator).

### v03.9.3-rc2 campaign corrective rules (2026-12-04, OD-43; docs/phase-3/B3_RC0002_ROOT_CAUSE.md)
- Timeframe resolution is ONE rule (`maq_api.research.resolution`, `techi-timeframe-resolution/1`) used by the campaign
  planner (before scheduling) and the runner: native, MT5 M5 -> M15/H1 (`techi-aggregate/1`), third-party M1 ->
  M5/M15/H1 (`techi-aggregate-m1/1`); complete buckets only; anything else `timeframe_mismatch`. Never add a second rule.
- `research_engine/holidays.py` (`techi-xau-holiday-closures/1`, part of the engine identity) lists DOCUMENTED IC Markets
  XAU/USD closures only (a notice per entry, matching the data); applied to ICMarketsSC exports only. A new period or
  broker is a new calendar version. Never mark an undocumented gap closed; `gap_open_position` stays fail closed.
- Campaign outcomes: `NO_QUALIFIED_CANDIDATE` only with `evaluation == complete`, else `INCONCLUSIVE`; technical
  failures (`campaigns.technical_failure`) are never financial reasons or lessons; recorded outcomes are re-read by
  `outcome_view`, never rewritten. `planner` absent = 1 (recorded campaigns re-plan to their jobs).
- Recovery: `campaigns.recovery_body` / `POST /research/campaigns/{key}/recovery` (reauth, draft): only technically
  failed jobs, as job `attempt` N of the SAME spec (absent `attempt` keeps every existing hash); successful jobs are
  reused; the parent's experiment; a changed evaluation is refused (`not_a_recovery`).

### Campaign job links P1-10 (2026-12-09, development; not deployed; migration 0022_campaign_jobs)
- `campaign_jobs` (append-only, triggers + ORM listener; UNIQUE campaign_key + job_id + role) records which research jobs a
  STARTED campaign uses: one row per campaign for a job shared by identical specs. ONE rule in
  `maq_api.research.campaign_jobs.links`: the planned specs (`campaigns._planned_state`) and recorded `retry` specs that
  have a job; roles development / robustness / recovery / optimization / retry (`role_of`). Writers: `campaigns.tick`
  (`record_tick`, savepoint in the tick's transaction; a failure is logged and never changes the step) and the host
  command `maq-api research-campaign-jobs backfill` (dry run unless `--execute`; needs the research input store index).
  A link is a fact of the run: a FINISHED campaign expects only jobs created before its terminal event (`classify`,
  `terminal_at`; recorded retries always count); later identical-spec jobs and recorded links the current plan no longer
  derives are `drift` (never a failure, never back-filled). `check` is read only (missing / unexpected fail; a running
  or paused campaign's gap is `pending`; exit 2 when the database or the index cannot be read). No reader uses the table
  yet: submission, withdrawal, adoption and summaries are unchanged. The downgrade refuses with rows unless
  `MAQ_ALLOW_DROP_CAMPAIGN_JOBS=<count>`.

### Development learning eligibility (2026-12-04, OD-44; not deployed)
- `maq_api.research.dev_lessons` (`techi-dev-lesson/1`, tier "D"): development-only diagnostics of eligible evidence under
  ONE reviewed constant `POLICY` (authorized_dev, learning-eligible, PASS, released D span `xauusd-factory-is` only,
  >= 30 trades). Never reclassify a `techi-trial-lesson/2` Tier-X lesson; never add a second eligibility switch.
- Allowlisted kinds/fields only (`KINDS`, `project`); no gate verdict, benchmark percentile/threshold, DSR, trial count
  or validation datum. The generator gets `campaigns.executable_spec` (no free text). `research.firewall` is unchanged.
- The campaign improvement loop calls the generator only with >= 1 eligible development lesson (else a skipped
  iteration, not counted); proposals become a hypothesis with evidence refs + a new immutable version, re-tested by the
  campaign. Tests use a mocked generator; paid generation stays unreleased.

### Unified architecture C1 (2026-12-04, OD-45; not deployed)
- Research campaigns are the ONLY orchestrator. Never call a model from the worker or the tick: the tick queues
  `content["ai"]` requests; the api answers them with `campaigns.ai_step` (child factory campaign + `generator.generate`
  + `dynamic_registry.register_campaign`). Never add another generator, budget ledger or registry.
- Child factory campaigns carry `parent_campaign`; `generator.reserve` enforces the parent's campaign-wide budget under
  `campaign.lock_parent`. `improvement` (techi-improvement/1) is optional and firewall-checked; absent = byte-identical
  bodies and prompts (pinned v2-v5 tests must keep passing).
- `generator.paid_completion` is the single paid-call function (host command and api). `PAID_GENERATION_FROM_UI` was
  released by the operator on 2026-12-04 (v03.9.4-rc2); tests that need it closed set it False with monkeypatch.
- Preregistered absolute predictions (`qualification.predictions`) can only add failures. Research results appear in the
  Strategy Manager (`manager.research_results`) and never move lifecycle states.
- C2 UI: eight nav areas (`components/Layout.tsx` NAV_GROUPS). Strategy Research `/research` (campaigns only), Strategy
  Manager `/strategies`, Learning `/learning` (monitor only), Advanced Tools `/advanced` (reuses the Research and Factory
  panels). Never re-add a Factory or Lab workflow page; old `?tab=` links redirect (`FACTORY_LEGACY_TABS`,
  `RESEARCH_LEGACY_TABS`).
- v03.9.4-rc3 (usability, no new workflow): AI generation needs only name, instrument, timeframe, model, objective, versions
  and budget; `campaigns.resolved_defaults` (OD-42 inputs from the store index, problems = fail closed) and
  `campaigns.strategy_catalog` (template / generated / variant / hypothesis / archived + failed, read-only) feed the form.
- C3 PAPER: never a fourth PAPER engine. Exploratory replay = research-engine semantics (`exploratory.resolve_bars` uses
  `research.resolution`); EA PAPER = MQL5 execution (agent_quant_mt5 only); AI-signal PAPER stays separate. One eligibility
  rule `qualification.exploratory_paper_eligible`; the path is shown by `manager.paper_paths` / `ea_compatible`.

### Research intelligence v03.9.5 (2026-12-05; operator-approved exception to the feature freeze)
- Improvement parents by merit (`campaigns.improvement_order`, `techi-improvement-selection/1`): sufficient sample, new
  mechanism, stress net vs the matched random median (share of p95 - median), stress net, drawdown, version id. Never a
  gate change, never a second ranking. Each round records its `selection`.
- Improvement blocks carry the lessons of every evaluated version (parent first, round robin, <= 30, exact provenance;
  `learning_context(..., siblings)`); the round's hypothesis cites the parent's own evidence only.
- Initial generations get `techi-history/1` (`campaigns.history_block`): lessons of earlier campaigns of the same
  instrument/timeframe (<= 20, <= 3 per version, under the CURRENT lesson policy) + tested mechanisms with lesson-level
  observations (never verdicts, never a blacklist). Firewall-checked in the pre-registration and before every call.
- Lesson policy 2 (`techi-dev-learning-policy/2`): `negative_execution_adjusted_gross` / `negative_after_commission`
  (the gross already pays spread and slippage in the fill prices); policy-1 kinds stay readable, never produced.
- `techi-generator/6` (research campaigns only; the laboratory keeps /5; v2-v5 bytes pinned): the closed research
  catalog `candidates.RESEARCH_INDICATORS` (hh/ll 20/50 exclude_current, ema200, ema50_h1, atr14_sma50), operand
  classes (price / volatility / rsi14), volatility bands 0.5-2.0, entry `time_windows` (filters.time_window, v2). A
  candidate with an H1 indicator or a window is `techi-strategy/2`. `dynamic_registry` verifies against the frozen catalog.
- MQL5 parity: only the D-C1 allow-list + format 1 is verified (`candidates.mql5_parity`); a GENERATED version with any
  research capability is refused by the MT5 EA (`ea.service._version`, `no_mql5_parity`), researched in Docker only.
- Generated entries record `mechanism` (signature of the executable rules), `lineage` (new_mechanism / parameter_variant)
  and `execution` (mql5_verified / research_engine_only); trial accounting unchanged.

### Adaptive AI output budget v03.9.5-rc2 (2026-12-05)
- The output budget of a research generation call comes ONLY from the model registry
  (`research_models.yaml` `output_tokens_by_effort`, `research_models.output_limit`): low 12 000, medium 24 000, high
  48 000, xhigh 64 000 (application policy, thinking included; never above the model's 128K or the campaign's absolute
  64 000). `max` effort stays not pre-registrable. Above 32 000 the child carries an explicit budget override.
- Before any paid call `ai_step` renders the child's request (`generator.preview`) and refuses it when the worst case
  (input + every output token) exceeds the campaign budget left, naming the required budget. Never a silent downgrade.
- A call above 21 333 max_tokens always streams (`generator.call_options`).
- A cut-off answer (stop_reason max_tokens) is never parsed; it is a failed request with its cost. With
  `generation.retry_on_truncation` (opt-in) ONE retry at twice the limit (<= 64 000) is queued; a recovered failure no
  longer makes the campaign INCONCLUSIVE, but its cost and reason stay recorded.

### Research continuation v03.9.6 (2026-12-05)
- Budget: `campaigns.CAMPAIGN_MAX_AI_USD` (25.0 since v03.9.6-rc2; was 8.0) is THE campaign-wide AI ceiling (one reviewed code constant for api,
  worker, validation and dashboard; never a setting), separate from the per-call child ceiling
  (`factory.campaign.ABSOLUTE_MAX_USD`). Raising it is an operator decision.
- Allocation: optional `limits.initial_generated` and `limits.max_variants_per_round` (`campaigns.allocation`); the
  initial generation never uses the improvement reserve (`_validate_allocation`). Absent = the earlier behaviour.
- Continuation: `campaigns.continuation_body` / `POST /research/campaigns/{key}/continuation` (reauth, draft): mode
  existing, improvement only, from a manual parent (only that version) or by merit (every evaluated version), the
  RECORDED evaluation of the finished campaign, identical job specs (evidence reused, never re-run) and the parent's
  experiment (counted once). The earlier campaign is never changed. One open continuation per campaign.
- Multi-generation: improved versions become parents by merit; `campaigns.lineage` (generation, parent-versus-child
  merit, `improved` = stress net AND random-median excess both higher). `improvement_stop` (`STOP_RULES`, first match):
  generation_unavailable, iteration_limit, version_limit, budget_exhausted (one call's output floor), development_candidate,
  technical_failures (2), duplicates / stagnation (2 rounds), no_eligible_parent. Recorded in `outcome.stop`.
  Repeated improvement on the development data is in-sample research, never validation.

### Research evolution corrections v03.9.7 (2026-12-05; operator-approved D1-D5 after the rc-0016..rc-0018 review)
- D1 parent eligibility: an evolutionary parent needs the development stage's G5 sample in every development run
  (`campaigns.parent_sample()` = `qualification.min_trades("development_candidate")` = `qualification.G5_MIN_TRADES`,
  the ONE value `qualification.gates` also reads). Learning eligibility (`dev_lessons.POLICY["min_trades"]`) is separate.
- D2 evolution policy `campaigns.EVOLUTION` (`techi-evolution/1`, `parent_candidates`): manual starting parent (once) ->
  elite -> improved child -> elite retry (`ELITE_RETRIES` = 1, once its descendants failed) -> root -> exploration (a
  child with a new mechanism). Never an inferior variant (same mechanism, did not beat its parent) or a version below the
  sample. `campaigns.elite` = best eligible version of the whole lineage (`ancestry`: the campaign and every campaign it
  continues), replaced only by a version that beats it on stress net AND random-median excess. A continuation carries
  the elite (evidence reused). Stop rules, budgets and limits unchanged; selecting the elite again never resets stagnation.
- D3: `candidates.mechanism_signature` `signature`/`key` = entry-trigger kinds (`TRIGGER_TAGS`) + exit style; trend,
  price-location, higher-timeframe, volatility and session conditions and the sides are `context` (`variant_key` = the
  v03.9.5 key). Labels new_mechanism / filter_variant / parameter_variant. The merit order has no novelty bonus
  (`techi-improvement-selection/2`).
- D4: improvement blocks may carry `memory` (`campaigns.research_memory`, `techi-research-memory/1`, <= 16 KiB): the
  direct lineage across campaigns with permitted rule changes, trades, base/stress net, random median net, net above it,
  parent-sample sufficiency, previous hypotheses and outcomes; unsuccessful attempts (lineage first); tested
  mechanisms; interpretation rules. Ancestors' lessons come before unrelated versions (`learning_context(ancestors=)`).
  Firewall-checked; `benchmark_v2`, `benchmark_p95`, `g2_pass` and the p95-normalized `random_median_excess` are
  forbidden keys. Absent memory = the earlier improvement block, byte for byte.
- D5: `protocol.benchmark_v2` (`techi-random-benchmark/2`) is a NON-GATING diagnostic: entries only where the strategy's
  exogenous rules permit one (`engine.run(benchmark_context=True)` / `Result.context`, never in the digest; time window,
  session / rollover, weekend buffer, spread gate, gap rules), risk-sized from the decision bar's ATR stop, joint
  (side, hold) pairs; variants independent side/hold and bracketed. The runner records `benchmark_v2` beside the v1
  `benchmark`; the importer copies it to `metrics.benchmark_v2`. G2 (`qualification.gates`) reads v1 only; p95 unchanged;
  historical evidence never rewritten.

### AI improvement failure recovery v03.9.8 (2026-12-06; production rc-0019)
- A technical generation attempt is not an evolutionary round: `campaigns.round_status` (skipped / open / round /
  technical) drives `_iterations_used` (rounds only), `_improved_sources` and the elite's improvement allowance
  (`parent_candidates` `attempts` vs `technical_attempts`); technical attempts stay bounded by `MAX_AI_FAILURES` and the
  budget. A request id repeats a parent only with `attempt` N (unique).
- A cut-off answer (stop_reason max_tokens) gets ONE automatic recovery (`_maybe_retry`): with the opt-in
  `generation.retry_on_truncation` and a larger supported limit, twice the limit; otherwise `techi-generation-recovery/1`:
  the same parent / template, `compact_improvement` / `compact_history` (<= 12 lessons, the parent's own first; lineage
  memory kept; firewall-checked), half the versions, one reasoning level lower (`req["effort"]`, read by `ai_step`), the
  same output limit. A recovery is never retried; its worst case is checked against the budget before anything is paid.
- Outcomes keep AI requests apart from backtests: a failed improvement round no longer makes a fully backtested
  evaluation incomplete (an initial-generation failure still does); `outcome["generation"]` / `generation_summary`;
  `outcome_view` adds `backtests` and `ai_requests` and re-reads older records the same way (never rewritten).

### Hybrid research H2-H3 (v03.9.9, development; not deployed)
- H2: `listing()` reads outcomes like `summary()` (`outcome_view` with the AI requests). `allocation()` reports
  `rounds_guaranteed` / `rounds_possible`; a NEW campaign with more rounds than versions reserved for improvement is
  refused (`round_capacity_problem`, at creation only: recorded campaigns are never re-validated).
- H3 EVOLUTION v2 (`techi-evolution/2`): the statistical elite and the D2 improvement rule are unchanged. `pareto_front`
  = the lineage's non-dominated, parent-eligible versions with complete base + combined-stress evidence and finite
  `PARETO_OBJECTIVES` (stress net, normalized random-median excess, stress expectancy R up; stress drawdown down),
  ranked by those fields then version id. The first `PARETO_MAX` (3) front members that no other class makes
  selectable (never the elite) are class `pareto`: one successful attempt each, at most 3 successful Pareto rounds per
  lineage (`_pareto_rounds`, technical attempts never count); a Pareto round precedes improved children unless the
  previous successful round was a Pareto round. Continuations carry the front (evidence reused). Research-parent
  eligibility only: G1-G5, benchmark v1/v2, N_sel/N_raw, PAPER/DEMO are unaffected.

### Hybrid research H5: AI cost and context (v03.9.9, development; not deployed)
- Research campaigns render `techi-generator/6` with `prompt_layout: "techi-prompt-layout/2"` (`generator._layout_v2`):
  stable sections first (allowed values, catalog, objective, the research snapshot as lossless tables via
  `ai_context.columnar_deep` / `expand_deep`), then `DYNAMIC_MARKER` and the per-call context (campaign name, max
  candidates, feedback, improvement without `lesson_ids`, history); JSON single-encoded; no prompt copy of the schema
  under structured output. Absent `prompt_layout`: the earlier prompt byte for byte (laboratory and v2-v5 unchanged).
- Lessons are compacted proactively (`campaigns.compact_lessons`: identical metadata once in `shared`, lossless via
  `expand_lessons`; improvement <= `MAX_IMPROVEMENT_LESSON_BYTES`, history <= `MAX_HISTORY_LESSON_BYTES`, the parent's
  own first; siblings of the parent's mechanism first). Improvement / History models carry optional `shared`.
- `prompt_cache: true` (improvement rounds of a campaign with >= 2 possible rounds, never recoveries or initial
  generations) sends one explicit `{"type":"ephemeral","ttl":"1h"}` breakpoint after the stable part
  (`api_agents.structured_request(prompt_cache=)`), only when `generator.prompt_cache_enabled` (priced profile with
  cache read + 1-hour write prices). Reservations price the cacheable prefix as a worst-case cache write
  (`estimate_usd(cacheable_chars=)`); `actual_usd` prices reads / writes; usage records 5m / 1h writes.
- Improvement rounds default to effort `high` when the operator set none and the budget left covers
  `HIGH_EFFORT_HEADROOM` x high's output floor. Requests record `usage` (tokens, thinking, cache) and `context`
  (compaction statistics); `generation_summary` sums them.

### Hybrid research H4: deterministic parameter exploration (v03.9.9, development; not deployed)
- `techi-generator/7` (`generator.V6_FAMILY` = v6 + v7; v2-v6 bytes unchanged): a candidate may carry a bounded
  `parameter_space` (`candidates.AiCandidateV7`: <= 3 paths of its own numeric rules - exits stop/target/max_bars,
  `entries.I.all.J.factor|value|low|high` - with 2-3 values; `parameter_space_problems` refuses a space whole when any
  path or ANY combination fails the v6 rules; the structural candidate stays). Stored on the spec's paths
  (`parameter_space_to_spec`) in the candidate's research and on the campaign's generated entry.
- `generation.hybrid: true`: the tick runs `optimization_plan` / `optimization_cycle` BEFORE any AI round: deterministic
  greedy farthest-point sampling (`select_points`, seed sha256(campaign | root | space), ties by hash), parents with a
  space and G5-eligible base + stress evidence (elite, then the Pareto front, then merit), variants registered through
  `registry.register_spec` (grammar) with fingerprint deduplication (`dynamic_registry._registered_fingerprints`),
  strategy id `<base>-O<fingerprint6>` (idempotent), same mechanism required. Limits `optimization_variants_per_parent`
  (default 4, max 6) and `max_optimization_variants` (16, max 24) are subordinate to max_generated / max_backtests;
  `storage_ok` (2 GiB and 5 % free) gates a cycle. AI is asked only when no cycle is possible or after
  `OPTIMIZATION_STAGNATION` (2) cycles without a D2-improving variant since the last AI round
  (`content["optimization"]["escalations"]` records why). Variants get the full plan (base + every stress) and trial
  kind `optimization` (one N_sel unit each, every execution in N_raw). `summary()["optimization"]` = the H6 contract.

### Hybrid research H6: integration (v03.9.9 / v03.10.0, development; not deployed)
- Optimization progress = a D2-improving variant OR a variant that enters the lineage's Pareto front
  (`optimization_state` `progress`); stagnation counts cycles without progress. The per-parent cap is per actual parent
  version; a Python variant explores further only as the elite, a Pareto front member or a D2-improved child.
  Skipped points (duplicates, mechanism changes) count as tried (never proposed again).
- `ai_reserve`: Python exploration never takes the versions (and backtests) of the configured AI rounds still to run
  (rounds left x per round), released only when `improvement_stop` says no AI round can run (`AI_RESERVE_RELEASED`).
  A NEW hybrid campaign needs `hybrid_capacity` >= 1 (creation only).
- Continuations take `hybrid` + the two optimization limits (route `CampaignContinuation`); a legacy version without a
  parameter space escalates to AI (techi-generator/7) first; its specification and evidence are never changed.
- Dashboard: research mode (AI only / Hybrid) in creation and continuation, exploration limits under Advanced, measured
  provider usage (tokens, cache), Python exploration (cycles, progress, escalations), origin and parameter changes.

### H9 dataset compatibility and robustness resumption (v03.10.x, development; not deployed)
- ONE compatibility rule: `StrategySpec.bar_spread_readers()` (spread gate, hourly-median rollover, spread stress) ->
  `research.resolution.compatibility(source_kind, spec)` (`CAPABILITIES`: an MT5 export has `broker_bar_spread`, a
  third-party feed has none). The spec validation, the campaign planner (before scheduling) and the research engine
  (`runner.reads_bar_spread`, `bar_spread_unsupported`) use it; never write a second copy.
- `plan()` marks an incompatible run `Planned.unavailable`: never submitted or retried (`executable()`), the stage
  reads `unavailable` with the missing capability, completeness ignores it, recovery never schedules it. Older failed
  jobs of the same spec stay visible as history; recorded outcomes are never rewritten.
- `robustness_body` / `POST /research/campaigns/{key}/robustness` (reauth, draft): only the missing robustness stage
  of the development candidates on a registered, compatible D dataset (`robustness_datasets`), the same immutable
  versions, development jobs identical (evidence reused), no generation or AI, the parent's experiment, the
  substitution recorded in `robustness.substitution`. Operator procedure for the IC Markets export:
  `deploy/runbooks/h9-icmarkets-robustness-export.md`.

### Overnight sprint 2026-12-07 (development; see tasks/overnight-sprint-20261207)
- Dataset-aware research (Priority B): `resolution.view` / `supported_timeframes` over the ONE compatibility rule.
  `create()` (new campaigns only; recovery / continuation / robustness bodies are never re-validated) refuses a
  template or strategy that cannot run on a planned stage's dataset: a development-stage problem always, a
  robustness-stage problem unless `robustness.enabled` is false or `robustness.acknowledge_unavailable: true`. Never
  remove filters or change specs to make a campaign pass. New campaigns record `dataset_capabilities`; `summary()`
  adds `capability_view` (live). Research generators (v6/v7, layout 2) get a stable `DATASET_CAPABILITIES` block only
  when the pre-registration carries it (absent = byte-identical). The AI cannot choose bar-spread elements (they come
  from the template); `candidates.dataset_problems` is a defensive check. The optimizer's `select_points(accept=)`
  skips points the planned datasets or the style cannot evaluate (recorded with a reason).
- H7 trading style profiles: `research/styles.py` (`techi-style-profile/1`: scalping, intraday, swing), declarative
  constraints that only ADD requirements (gates, benchmarks, N_sel/N_raw, qualification untouched). Availability
  (`techi-style-availability/1`, `GET /research/styles`) comes from registered datasets, generator-ready templates,
  cost profiles and engine facts (swing unavailable while swap is not modelled). Optional `generation.style` narrows
  exit bounds, adds a stable `TRADING_STYLE` block, refuses out-of-style candidates and bounds the optimizer; entries
  and lineage carry `style`. Absent = earlier behaviour.
- H7 completion: a timeframe is available only when a registered dataset can RUN one of its generator-ready templates
  (`resolution.compatibility`). `config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml` = the M5 scalping research template
  (v0.3.1 with a 6-bar time limit; same program and DSR family); generator-ready only through the existing path
  (register, its own evidence rows, `factory market-research --research-format 2`). Swap: `services/research_financing`
  (`techi-symbol-spec/1` from an export `#` header or a registered dataset's `symbol_spec_at_export`, MT5 field names;
  `techi-financing-model/1` = the profile's `financing`: constant current-specification assumption, historical rates
  unavailable, swap modes points/disabled only, Wednesday triple swap, same server). A modeled swap without it is
  refused by the cost register; `swap_cost_multiplier` (scenario `swap_stress`) stresses it in the staged costs/2
  (runner; profiles without financing keep their bytes). Swing needs `swap_stress`. Host command
  `maq-api research-financing inspect|build-profile` (dry run; `--execute --approve-sha256`; a NEW profile key;
  stdin read unbuffered, never past the first byte after the `#` header). `SF-XAU-H1-MOM-001.v0.5.yaml` = the H1
  swing template (v0.4 with 48 H1 bars; C-16 filters entries only, so positions are held across the daily break and
  weekends: swap at every server midnight, C-10 gap fills at the reopening open; generator-ready via the existing path
  incl. `factory market-research --timeframe H1`).
- Hybrid: an optimization variant whose run failed technically is listed in the cycle's `technical` field and the
  cycle is judged on its evaluated variants (a technical failure never stalls stagnation or escalation).
- H8 native chain: `research/native.py` (capability `techi-native-capability/1` via `candidates.mql5_parity`,
  deterministic plan `techi-native-plan/1`, evidence validation, `techi-native-vs-python/1` with pre-declared
  tolerances, never a gate); host commands `maq-api research native capability|plan|compare|executor` (offline;
  BLOCKED exit 3). The ONE executor is the spec interpreter `TechiSpecResearchEA` (`research/native_interpreter.py`,
  sources `tools/mt5/research/MQL5`, techi-spec-interpreter/1; Strategy Tester only, the spec file verified by sha256):
  its EX5 `2c7971f8…e191` (MetaEditor 6386, source tree `93d1af0e…`) passed the H8 Rev3 FUNCTIONAL acceptance (11/11,
  2026-12-11; never a qualification) and is the `research_executor` allow-list entry; supported versions are
  `native_package_eligible` (research packages only; native acceptance of a version still needs its own imported evidence
  within tolerance). The Python feature matrix (`FEATURES`, `UNSUPPORTED_CODES`) must equal `Features.mqh`; a source
  change makes the accepted EX5 stale: a new compile + its own functional acceptance + a reviewed entry. Spread gate,
  median and session rollover follow `engine.TrailingSpreads` / `_filters_block` (reference model equal to `engine.run`
  on the bundled templates); the session comes only from hashed run inputs of the registered cost profile. The D-C1
  allow-list (MT5 built-in indicator parity) binds executors with `indicator_rule` `d_c1_parity` (MQL5 execution EA
  path unchanged); the interpreter (`canonical_interpreter`, no built-in indicator call) is decided by its matrix. Acceptance is a
  reviewed change (allow-list `entries` role `research_executor` + `SPEC_INTERPRETER` sha256); never claim it earlier.
- Lifecycle trace: `research/lifecycle_trace.py` (`techi-lifecycle-trace/1`), read-only, derived from existing
  records (campaigns, evidence, lifecycle, qualification, native summary); exposed as `lifecycle_trace` in the
  strategy dossier. It never stores, promotes or lifts a lock; missing data = `unavailable`.

### Workstream 3: automatic strategy lifecycle (2026-12-07, development; not deployed)
- ONE declarative policy `research/lifecycle_policy.py` (`techi-lifecycle-policy/1`: `STEPS` automatic | gate, `GATES`)
  used by the automation, the campaign summary (`lifecycle_view`) and the lifecycle trace (per-step `automation` /
  `gate`, `automation.next`). Gates: operator_start, operator_ai_budget (continuation), dataset_admission,
  operator_recovery, protected_validation (hold-out / V), promotion_approval, trading_activation. Never add a second
  policy or engine.
- Opt-in recorded at creation: `lifecycle: {automatic, policy}` (validated; default ON for new campaigns of the normal
  create path, `DEFAULT_AUTOMATIC`; `{automatic: false}` opts out). ABSENT (every campaign recorded before, rc-0021
  included) = the old behaviour, never advanced. Linked children (recovery / continuation / robustness resumption)
  inherit the parent's opt-in in `create(linked=True)` (`inherited_from`); a body can never set it.
- `lifecycle_policy.advance` runs in the worker's `lifecycle_tick` next to `tick` (same process and store) for FINISHED
  opted-in campaigns only: creates AND starts the linked zero-AI recovery (`recovery_body`, at most
  `MAX_AUTOMATIC_RECOVERIES` = 2 along a chain, then the operator_recovery gate) or, without recoverable failures, the
  robustness resumption (`robustness_body`) only when `robustness_datasets` lists a compatible REGISTERED dataset
  (re-checked only when the registered datasets change). Never a continuation, hold-out, promotion, PAPER / DEMO or
  lock. One savepoint with `base_version` (a conflict rolls back the child; retried next pass); every transition is an
  append-only event (`lifecycle_automatic` / `lifecycle_settled`, actor `research-orchestrator`, written by the
  operator who opted in). Evidence-derived lifecycle states are untouched (research results never move them).

### AI Fusion 2.0 / 2.1 (v03.23.0, v03.24.0 deployed 2026-12-15; migration 0024_fusion2, no new migration in 2.1; the ceiling is set on the host, switches wait for the operator)
- `maq_api.fusion2.flags`: a capability is active only with the server ceiling `MAQ_API_FUSION2_CAPABILITIES` (default empty:
  no DB read) AND the operator switch (reauth, audited) AND its prerequisites. `SCALPING_S1_RELEASED: Final = False`. Never
  add another switch. Since v03.24.0 the approved activation plan may set a switch on the operator's behalf.
- The baseline PAPER engine is unchanged and always enters at MARKET (`entry.baseline_semantics` records the mismatch).
  LIMIT semantics (`techi-entry-exec/2`), plans, P4 and the position manager act on the shadow ledger only. A LIMIT is never
  converted to MARKET; CLOSE never opens the other side; a HOLD is not KEEP and an opposite vote is not CLOSE.
- `signal_paper.sized_entry` is the one entry check and sizing rule (baseline and shadow); changing it changes the baseline.
- `paper_tick` only appends to a bounded in-memory queue; `shadow_tick` works in its own task. Never do shadow work inside the
  baseline poll or its session, and never read shadow tables from risk, fusion, scheduler, diagnostics or learning code.
- Parallel provider calls keep one call per agent and the call order for fusion ties; facts are read when each call ends
  (`ProviderResult`). `scheduling/state_aware.refine` may only turn a start into a skip.
- A shadow protocol is frozen by its sha256 and an experiment key runs once; changing `PROTOCOLS` text is a new protocol.
- Activation (`fusion2/activation.py`): ONE reauthenticated approval of the plan's sha256 records the data-use authorization
  (`config_versions` kind `data_use_authorization`, OD-07 narrow scope: only quotes after the approval) and starts persistent
  stages (`dashboard_settings` `fusion2_activation`, 60 s tick, savepoint per stage). A stage switches its capability on once:
  an operator's off stands. Gates and rollback limits are part of the plan sha: never tune them after results. Never approve
  on the operator's behalf, never start it from a script.
- Position intelligence (`fusion2/position_advice.py`): the question is one section appended to the SAME scheduled request while a
  baseline XAUUSD position is open; the key `position_management` is removed before the entry answer is used. Any problem, a
  missing price or the daily added-cost limit sends the baseline request byte for byte. Advice acts only on the `P-AI` shadow
  arm (once per round, on the expected state version), never on a baseline position.
- Experiments: `SQ-XAU-A0-00` accepts the copy first; `EXIT-01` P4, `EXIT-02` P5 and `EXIT-03` P-AI each keep their own A0;
  `ENTRY-01` pairs E0 MARKET with E1 as proposed. Results in R stay hidden before 50 pairs (`results.MIN_PAIRS`): never print
  them earlier. S1 has no plan source: converting an Intraday plan or adding a paid call is not one.

### AI Fusion 2.1.1 corrective release (v03.24.1, deployed 2026-12-16; no migration, no protocol or plan sha changed)
- Research history is never loaded as a whole: `research_learning._Reads` holds the trades of ONE record, `cv.documents` reads no
  content, `trial_ledger` reads in `READ_PORTION`s. Display pages get the ledger only through `ledger_cache.shared` (one
  computation at a time, kept per `campaigns._trial_inputs`; a request passes `read_at` taken BEFORE its reads; a ledger with an
  unreadable input is never kept). A new ledger input must be added to `_trial_inputs`. Gates and host commands compute fresh.
- `management.aggregate` follows the frozen text of SQ-XAU-EXIT-03: the largest group of at least 2 equal protection kinds decides,
  equal groups are a conflict (`PROTECT_RULE` in every record; absent = judged by the earlier, stricter rule).
- `services/paper_outcome.py` is the only source of "was this decision executed": recorded evidence, else `UNKNOWN`. `risk_outcome`
  `approved` is a PRELIMINARY check; never show it as an entry. Every entry refusal carries a code (`signal_paper.Refusal`).
- `analysis._claim_start`: a paid start is checked and confirmed as one step (PostgreSQL advisory try-lock, never waits).
- The server ceiling without `state_scheduler` = measurement only (stage code `measurement_only`). A NEW approval of the activation
  plan still needs every capability in the ceiling.

### NVIDIA, the fifth research agent (v03.25.0, deployed 2026-12-17; enabled by the operator; migration 0025_nvidia_agent)
- Agent and provider id `nvidia` (its own account next to `deepseek`; any chat model NVIDIA lists, default Nemotron 3 Ultra without
  reasoning). One entry per provider stays the rule. It has no CLI or environment transport: no enabled account = not selectable.
- Fusion: `config/fusion_config.yaml` keeps its four models. `analysis.with_extra_agents` adds `nvidia` (mean weight, same thresholds
  and quorum) ONLY to a run that selected it. Regime (operator decision 2026-12-17): five valid answers need 3 agreeing agents, an
  explicit count (`FIVE_AGENT_REGIME`, `regime_agreement.min_agreeing_by_valid`); four or fewer keep the 0.66 ratio, never lowered.
  Such a run records `fusion_extra_agents`, `decision_epoch` `five-agent-entry/1` and its own `fusion_config_sha256`. Never let a voter reach `fuse_signals` without a configured weight (it would count 1.0).
- AI Fusion 2.1 stays a four-agent plan: `position_advice.AGENTS` are the only agents asked about a position, and `activation`
  judges its limits on their answers only. Adding a fifth there is a new protocol. `results.five_agent_pairs`: pairs of five-agent
  entries are counted and compared apart, never pooled with the four-agent pairs the experiments started on.
- `agents/prompts/output_schema.json` names the four agents and stays as it is (it is inside their requests); `nvidia` gets its own copy
  (`analysis.schema_for`, prompt and validation). Test the fifth agent through the real parser, never only with a fake agent.
- A scheduled run leaves an unavailable fifth agent out (`agents_left_out` in the request; the run is then a four-agent run); it never
  waits for it. A run chosen by hand is refused with the reason.
- Enabling the account needs the operator's statement about NVIDIA's terms (`ai_accounts.check_usage`, audited, ended by every
  switch-off); without a stored one `selectable_agents` refuses the agent. Never confirm it on the operator's behalf.
- Hard limits of the MT5 schedule (operator decisions 2026-12-17 and 2026-12-21): the daily maximum is chosen in the dashboard, 1 to 100 (`MT5_RUNS_CAP`;
  44, then 54 until 2026-12-21) and 3 an hour (`MAX_CYCLES_CAP`, `MAX_PER_HOUR`: about 69 runs a trading day); a higher stored value counts as the limit.
  Saving checks every chosen agent with ONE rule (`analysis_schedule.quota_problems`, mirrored by `dashboard/src/lib/scheduleQuota.ts`): the account's
  daily call limit and the model's daily budget (measured cost of a call x runs) must carry the daily maximum.
- The AI profile slots stay four; `nvidia` uses its account's model and the shipped prompt. The schedule refuses it without an enabled
  account or with a daily limit below the runs a day. NVIDIA's trial terms allow testing and evaluation only, not production.
- The legacy "trading department" card is gone (`agents.listed`); its stored row stays.

### Scalping Experimental PAPER (since v03.26.1-rc1; protocol 1 ACTIVATED by the operator on 2026-12-19; migration 0026_scalping_paper; docs/phase-3/SCALPING_EXPERIMENTAL_PAPER.md)
- `maq_api.scalping` is a second, isolated virtual account (`scalp_*` tables). It never reads or writes the Intraday ledger, the
  shadow experiments or a provider, and holds no broker. `services.scalping_bars` hands it completed M1 / M5 bars (read-only
  DEMO reader, only while the engine runs). Never import `maq_brokers`, `api_agents` or `SignalPaperTrade` in the package.
- Off unless `MAQ_API_SCALPING_PAPER=1` AND an activation of the exact `PROTOCOL_SHA256` + configuration sha (new password +
  code, every gate of `protocol.gates`). Never activate on the operator's behalf and never start it from a script.
- `ScalpingConfig` bounds ARE the hard limits (0.25 % / 5 / 1.25 % / 3 % / 900 s / R >= 1): never raise one. The saved configuration (`config_versions`
  `scalping_config`) is that of the NEXT activation and may be saved while an experiment runs (operator 2026-12-21). Its readers: `control.activate`
  (binds it), `protocol.gates` (the activation conditions of the next run), the shadow's `_start` and the page's next-activation block; the engine,
  its positions, limits and breaker use `ScalpExperiment.config` (bound by its sha256). Never let a running experiment read `cfg.stored`. `PROTOCOL`,
  `SIGNALS` and the bounds are inside the protocol sha (pinned in `test_scalping_continuity.py`): a change is a new protocol.
- Every ledger write goes through `scalping.ledger` after `ledger.lock` (account row first). Plan, stop, target and time limit of
  a position, a day's baseline and a tripped breaker never change (triggers).
- One pass is two transactions: `Engine._protect` (baseline, exits, breaker, stops) commits before `_enter_step` (fills, signals). Never
  let an entry share a transaction with an exit. The entry rules run again at the fill (`risk.entry_conflict`).
- Fills stay conservative: gaps are measured between different quote times; after a gap above 10 s a stop or target that nobody saw is never recorded (`gap_unresolved`); results held for less than 10 s are
  inconclusive. Never report evidence classes added together or as a performance claim: quotes are polled, not ticks.
- Provider isolation (AQ #35): a SCHEDULED run leaves an unavailable provider out while `MIN_SCHEDULED_AGENTS` (3) remain
  (`analysis.scheduled_panel`); an account whose key cannot be opened becomes an `UnavailableAgent` (nothing sent, no fallback
  transport). Votes, weights, quorum, regime rule and budgets are unchanged; a run started by hand is still refused.

### Two terminals, two engines (OD-46 / OD-47; v03.27.0-rc3 deployed 2026-12-20; ADR-0023; migration 0027_account_type_ea_magic)
- Intraday reads `primary` (Standard), Scalping reads `ea-scalping` (Raw Spread). `ctx.markets.monitor(terminal)` raises
  `SourceUnavailable`; never answer with the other terminal, never add a failover, a third terminal or a shared portfolio.
  `ctx.monitor` is primary's: a new reader of it must be listed in `test_terminal_market.INTRADAY`.
- The second price monitor runs only with `MAQ_API_TERMINAL_MARKET_DATA=ea-scalping` (host: `TECHI_TERMINAL_MARKET_DATA`). Its quotes never
  enter `market_snapshots`, and it holds its data unless the terminal is on its BOUND account. `broker_accounts.account_type` is the
  operator's declaration: never infer it.
- Scalping `PROTOCOL` is version 2 (`ea-scalping`, `feed_hour` coverage). `PROTOCOL_V1` is frozen: a running experiment goes on under it on primary
  and cannot be activated again. An experiment is bound to `eligibility["source"]`; another account, server or type opens nothing.
- EA deals: `ea/ownership.py` names the strategy that the EA itself reported as running when the position was opened; in doubt nobody.
  Never attribute by magic number alone.
- `services/trade_views.py` + `GET /charts/{intraday|scalping}`: never Fusion 2 data, never results of two experiments or evidence classes added up.
  Every position and scalping signal names the terminal that priced it; the page draws it on THAT terminal's candles only (an unknown or another
  source is listed and named, never drawn).
- Stops: `PUT /config/intraday-halt` engages Intraday's OWN switch (`kill_switch_mt5.json`; stop without reauth, resume with it); Scalping reads the
  global switch only (`engine_guard.SCALPING`) and has its own stops. Never let one engine's stop reach the other. Releases before v03.27.0-rc3
  ignore that file: after a rollback an Intraday stop must be set again (schedule off).
- Gateway `GET /bars/{symbol}/before` is for the operator's chart only, never research. With a documented server rule every time is
  converted by the offset valid THEN (`Mt5Broker.set_server_time_rule`).

### Live ticks and scalping protocol 3 (MT-4; v03.28.0-rc1 deployed 2026-12-20: ticks are read, protocol 3 is NOT offered; docs/architecture/LIVE_TICKS.md; no migration)
- `maq_mt5_gateway.ticks` (collector, WebSocket `techi-ticks/1`, read token) -> `maq_brokers.tick_stream` (client) -> `services.tick_feed` ->
  `scalping.tick_engine`. Off unless `MAQ_API_TICK_STREAM`; protocol 3 is offered only with `MAQ_API_SCALPING_TICK_PROTOCOL=1` and its own gates.
- Inside one stream the numbers have no hole. Whatever cannot be vouched for starts a NEW stream: never number on over a doubt.
- Every ledger write of a tick goes through `ledger.observe_ticks`; `TickEngine.place` moves only when every position took the batch. A late tick or
  one behind a hole never wins and never opens. Never fall back to a polled quote or another terminal.
- `PROTOCOL_V3` is frozen like the others (`test_scalping_continuity.py`). `Engine` stays the engine of protocols 1 and 2: keep them byte-identical.
- The stream has no inbound message. Never add one, and never add an order route to it.
- Protocol 4 (2026-12-21, AQ #31; v03.29.0-rc1 deployed 2026-12-21: OFFERED, not activated): offered instead of version 3 with `MAQ_API_SCALPING_TICK_PROTOCOL=1`. The broker's session in New York
  time (`scalping/schedule.py`), live conditions (`protocol.LIVE_V4`), every blocked signal recorded, the loss budget per session (ScalpDay key `S`+date,
  `ledger.ensure_day(since=)` carries the session's booked losses). Protocols 1-3 keep their behaviour and hash; `ScalpingConfig` is unchanged.
  The shadow (`scalping/shadow.py`) runs the same engine on its own SQLite file only, while no official version 4 runs; never pool its results.

### Dashboard (Phase 1)
- `packages/maq-api`: FastAPI + SQLAlchemy + Alembic, read-only (`uv run maq-api serve`); ingests
  `logs/cycles/*.json` and the paper state; never calls an AI provider.
- `dashboard/`: React + TS + Vite + Tailwind (`npm run dev|build|test|typecheck`).
- After an API response change: update `dashboard/src/api/types.ts` and run
  `UPDATE_DASHBOARD_FIXTURES=1 uv run pytest packages/maq-api/tests/test_api_contract.py`.

### Dashboard V3.1 (2026-12-21, AQ #38; deployed as a bundle, dashboard release `5b9c56ab352b`, API v03.31.0-rc1)
- V3.1 is the permanent design baseline: refine in place, never a V3.2. Nine areas in `components/Layout.tsx` `NAV_GROUPS`; their pages are tabs.
- Colours have one meaning (`index.css`): coral = primary action only (the current page in the menu is marked by its background, operator 2026-12-21), red fill = emergency stop only, engine colours = identity only.
- The two MT5 ledgers are never added up. A figure the server does not give is a dash or an empty state, never an estimate.
- One trading workspace: `/trading/{intraday|scalping|crypto}` (`IntradayWorkspace`, `ScalpingWorkspace`, `CryptoWorkspace` on `workspace.tsx`); `/charts*` redirects.
- Reuse `kit`, `kitV31`, `ToolTable`, `Lines`, `ColumnChart`, `EquityChart`, `useFullScreen`, `IntradayStops`, `ScalpingStops`. A function the design does not show stays
  in a lazy `TechDetails` at the foot of its page (`data-fold="lazy"`: read only once opened). `ControlStateBanner` warns on every page.
- The design's own steps: the side-by-side grids start at 1600 px (`2xl`), the chart's panels at 1024 px; a phone scrolls a whole table sideways, it hides no column.
- The API process runs the engines: a read that costs it seconds goes through `oneByOne` (`api/hooks.ts`) and `lib/queryPolicy.ts`; `/research/learning` (40 s and more) is read only
  when the operator asks (`lib/learning.tsx`, `heavyReads.test.tsx`).
- Server side (AQ #38, in production since v03.31.0-rc1): `/research/learning`, `/factory/manager`, `/research/campaigns/{key}`, `/router` and `/ea` keep their
  answer in a `ledger_cache.View` (one snapshot, marks of every table read: count + sum(xmin); stale + one refresh after a change; two heavy slots,
  waits hold no connection, 503 `display_busy`). Display only: never let a gate, decision, engine, assignment or start read a View; a non-table
  input (a file, the gateway, the locks, free storage) goes into the view's key (checked again by `accept`) or is read again per request. After a
  successful API write a changed view is computed, not served stale (the research record excepted); one `dashboard_settings` row read by key is
  tracked by its row.
- `pollingBudget.test.tsx` limits the reads of every page: slow a read down, never raise the limit. A hidden page never reads its session
  (`SessionWarning`): that read extends it.
- A UI-only change ships with `techi-deploy dashboard` (`deploy/runbooks/dashboard-deploy.md`): never recreate the API for it.

### Server message codes (v03.4.7)
- Text the API writes at request time carries a code: a field `x` keeps its English text unchanged and gets an
  additive sibling `x_msg = {"code", "params"}` (`maq_api.messages`: `TEMPLATES` code -> English `str.format`
  template; build both with `messages.coded(code, **params)`, never by hand). A param is a string, a number or a
  nested `{code, params}`. A code never changes meaning; a new wording or placeholder set is a new code.
- The dashboard maps code -> template via `dashboard/src/api/serverMessages.json` (generated:
  `UPDATE_DASHBOARD_FIXTURES=1 uv run pytest packages/maq-api/tests/test_server_messages.py`) and translates the
  English TEMPLATE as the dictionary key (`i18n-sq.ts`; `"template@<code-with-dashes>"` for a per-code form).
  Render server text with `useServerText()` / `localizeServer()` (`lib/serverText.tsx`), never `t()`.
- Stored or recorded text (event rows, account test results, the market-research snapshot and other sha256-identified
  artifacts, constant notices) has no code and is NEVER rewritten: the dashboard maps exact sentences and anchored
  `{placeholder}` templates listed in `dashboard/src/lib/serverTextKnown.json`; a captured parameter is translated only
  when it is itself a known server text; anything else is shown exactly as written. `test_server_messages.py` fails
  when a listed text is no longer emitted by the server code, or a code is unused.
- Not translated: AI output (hypotheses, rationales), provider raw errors, ids/hashes, trading terms, env vars, commands.
- Router identity (R-1/F-03): the terminal's account is the gateway identity only from a live snapshot (`connected` and
  checked within `stale_after_seconds`); a disconnected/stale/undated one and an unknown server give `unknown`,
  never `pass` or `incompatible` (`broker_unknown` reason code).

### Safety defaults (do not loosen casually)
- `risk_config.yaml` `enforcement.enabled: true` -- with it off, the 50% drawdown stop, daily limits and exposure limits are skipped.
- `execution_config.yaml` `use_signal_volume: false`, `use_risk_sizing: true` -- lot size comes from the risk budget and stop distance; an LLM-proposed volume can only shrink it (`risk/position_sizer.py::size_order`).
- Fusion quorum (`fusion_config.yaml` `quorum`, operator decision 2026-11-18): agents that were not
  selected, failed or timed out abstain (the score is divided by the weight of all configured
  models), and a BUY/SELL needs `min_agreeing_agents` (2) votes for it; otherwise HOLD.
- Downstream code must act on `fusion.fusion_engine.decision_signal(fused)`, not `fused["representative_signal"]`: the representative is one model's raw signal and can be BUY/SELL when the ensemble decided HOLD.
- `run_loop.py --live` refuses to start (Phase 1 lock; also when `live_trading_issues()` reports anything).
- Position-read errors raise `PortfolioUnavailableError`; never treat "could not read" as "no positions".
- A failed or fallback position size (`SIZING_FALLBACK_NOTES`) or a missing/wrong-side stop never produces an order.
- The trading department may only EXECUTE/MODIFY the researched symbol and direction (`TradingAgent._validate_decision`); anything else becomes REJECT.
- Lot sizes are floored to `volume_step` in integer steps (`maq_risk.sizing.VolumeGrid`, `maq_core.domain.floor_steps`),
  never rounded up and never raised to `volume_min`: below the minimum lot the position is refused
  (`volume_below_minimum`); a missing/zero/negative grid field is `invalid_symbol_spec` (v03.4.8, every sizer:
  executor `_clamp_volume`, PAPER `signal_paper`, legacy `validation/paper_trader`, `calculate_lot_size`, crypto trend).
  Closes keep the position's own volume (`_close_volume`, never refused).
- Margin (v03.4.8, `maq_risk.sizing.check_margin`): the executor checks MT5 `order_calc_margin` against the fresh
  `margin_free`; the engine pipeline confirms the kernel's size with `broker.calculate_margin` (gateway read-only
  `GET /symbols/{symbol}/margin`) and rejects on any failure; MT5 PAPER uses `signal_paper.PAPER_MARGIN_MODEL`
  (contract x price x margin_rate / min(account leverage, 200)) against balance - open risk - held margin and
  `pre_trade.max_margin_usage`, and needs a FRESH account snapshot (`MarketMonitor.account_freshness`). Missing or
  stale data refuse (fail closed). The stop loss is never moved to make a trade fit.
- A `None` from `order_send` means "no answer", not "not executed": never resend (see `_send_with_filling_fallback`, `Mt5Broker`, `OrderManager`). Unknown outcomes are looked up with `find_order`.
- The risk kernel always requires a stop loss, rejects sizes below the minimum lot, and needs a valid mandate for real-money accounts. Do not weaken these to make a test pass.
- Every order goes through `OrderManager.submit` in new code: it writes the order to the event log before sending. Never call `broker.submit` directly from strategy code.
- `daily_loss_limit` / `daily_profit_target` are fractions of the day's starting balance (`risk/daily_guard.py`), not money.
- F17-B1 (2026-11-19): in the API's analysis path every risk guard (daily loss, trades per day, exposure, `max_open_risk`,
  drawdown stop/throttle) reads the PAPER ledger (`signal_paper.risk_state`), never the MT5 DEMO account; the operator
  trades the DEMO account by hand. F17-B2: the snapshot carries `forming_bar` (not closed, built from M1 + bid),
  `recent_m5`, `quote` and `levels` (`services/bar_context.py`); `rates` stay completed bars (50). F17-B3:
  `risk_config.yaml` `structure_stop` widens a paper stop that sits inside the nearest intact swing (smaller size;
  any stop beyond 3 ATR is refused). `paper_entry`: every paper BUY/SELL needs a valid SL and TP and reward/risk >= 1.0
  (never configurable below 1) at the real entry with the final stop and `sizing.commission_per_lot`.
- F18-C1 (2026-11-21): `signal_paper._close` is a compare-and-set (`UPDATE ... WHERE status = 'open'`) and returns
  whether it closed the row: paper_tick and an opposite-signal decision run in different sessions, so never close a
  paper row by plain attribute writes. Every exit keeps `details.exit_evidence` (poll time, read time, broker quote
  time, observed_at, bid/ask). The snapshot's `account.positions` lists the open PAPER positions by value. API agents
  report `provider_meta` (finish reason, reasoning tokens) in the signal; a `length` finish is a cut-off, never
  "no content".

## Code Conventions

- Python 3.11+, Ruff (lint + format, 100 columns), 4-space indentation, `snake_case` functions/variables
- New code goes into workspace packages under `packages/` (src layout, strict mypy); the top-level
  legacy packages (`agents/`, `execution/`, ...) are migrated gradually (see `docs/roadmap/`)
- YAML/JSON config keys use `lower_snake_case`
- Tests in `tests/test_*.py` (package tests in `packages/*/tests/`); every bug fix gets a test
- Test doubles: `tests/fakes/mt5.py` (fake MetaTrader5 terminal, use the `fake_mt5` fixture),
  `tests/fakes/mt5_server.py` (simulated MT5 trade server for adapter tests),
  `tests/fakes/llm_server.py` (OpenAI-compatible HTTP server); `tests/factories.py` has a schema-valid signal;
  `maq_risk.testing` builds risk contexts and proposals
- New broker implementations subclass `maq_brokers.testing.BrokerContract` and provide a `harness` fixture
- Async tests run with pytest-asyncio in auto mode (no marker needed)
- MT5 integration tests require `MT5_INTEGRATION=1` and a running terminal
- Architecture decisions are recorded in `docs/adr/`

## Critical Constraints

- **Schema enforcement**: Non-conforming agent output is rejected; use `agents/json_utils.py` for robust parsing
- **Rate limits**: DeepSeek has 40 RPM; see `deepseek/rate_limiter.py`
- **Capital preservation**: Trading halts when equity drops to 50% of initial balance
- **No REAL trading; MetaTrader5 package on Windows only**: REAL trading is prohibited and broker writes are locked (docs/GOVERNANCE.md §2). The MetaTrader5 package only exists on Windows (dependency marker); everything else, including tests, runs on any OS. CLI agents never route through `cmd.exe`: the runner launches the pinned executable directly (Windows: a Job Object holds the process tree; the npm `codex.cmd` shim is bypassed)
