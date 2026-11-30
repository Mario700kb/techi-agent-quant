# Phase 3 — Test Matrix

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** Cloud tests are added in [CLOUD_TEST_MATRIX](CLOUD_TEST_MATRIX.md). Test IDs here remain valid. Subphase numbers here refer to the Phase 3.1 plan; PHASE_3_REVISED_ROADMAP §2 maps them to the revised phases.

- Status: **Phase 3.1 final review** (2026-11-14). Nothing below except the "Baseline" section
  exists yet. Every test ID is a Phase 3.2+ deliverable.
- Rules: mocks and fixtures only in CI; no paid AI inference; no Binance credentials; no real
  orders; no network (the fakes are local ASGI apps, as `tests/fakes/llm_server.py` is today).
  Opt-in live checks use env flags (`MT5_INTEGRATION=1` exists; `BINANCE_PUBLIC_SMOKE=1` is new,
  public endpoints only).

## 0. Baseline (measured 2026-11-14 on `e5c49dc`, macOS, Python 3.13; re-run at the Phase 3.1 final review with identical results)

| Check | Result |
|---|---|
| `uv run pytest` | **862 passed, 2 skipped** (`tests/test_mt5_integration.py` needs `MT5_INTEGRATION=1`; the PostgreSQL migration test needs `MAQ_TEST_POSTGRES_URL`) |
| `uv run ruff check .` / `ruff format --check .` | clean / 224 files formatted |
| `uv run mypy` | no issues in 76 source files |
| `uv run maq config validate` | config is valid |
| `dashboard: npm run typecheck` / `npm test` | clean / 79 passed (4 files) |

**Not established by any test:** an end-to-end real-AI analysis through the application. The
operator's standalone Codex and Claude CLI inference tests prove the CLIs work for that OS
user. They do not prove that `maq-api` can run them (OS user, PATH, environment, output
parsing). That is acceptance item A-3.5-4.

Every subphase must keep the baseline green. Must-keep regression suites:
`tests/test_execution_lockdown.py` (without `simulated_broker_writes`),
`packages/maq-api/tests/test_api_security.py`, `test_api_gateway_link.py`,
`test_phase25_*.py`, `services/mt5-gateway/tests/*`, `tests/test_without_metatrader5.py`.

## 1. Matrix

`Sub` = the subphase that adds the test. File paths are proposals.

### Safety and execution lock
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-SAFE-01 | `BROKER_WRITES_LOCKED` stays True; all refusals unchanged | existing `tests/test_execution_lockdown.py` | all |
| T-SAFE-02 | no Binance order endpoint anywhere in source | `tests/test_no_live_order_paths.py`: scans `packages/`, `services/`, top-level packages for `/api/v3/order`, `orderList`, `/api/v3/sor`, `/sapi/v1/margin`, `/fapi/`, `/dapi/`, WS-API `order.` | 3.3 |
| T-SAFE-03 | `maq_paper` imports no network client and no broker | `packages/maq-paper/tests/test_isolation.py`: import graph via `modulefinder`/AST | 3.4 |
| T-SAFE-04 | the write-route allowlist is exact; paper routes are a separate allowlist and their handlers reach only `maq_paper` | extend `test_api_security.py` (`ALLOWED_WRITE_ROUTES`, new `PAPER_ROUTES`, `ORDERISH` exemptions listed explicitly) | 3.2/3.4 |
| T-SAFE-05 | `trading_connections.read_only` cannot be false | migration test: insert with false → IntegrityError | 3.2 |
| T-SAFE-06 | a risk approval never sets `execution_permitted` / `authorized` | extend `test_phase25_analysis.py` for both engines | 3.5 |
| T-SAFE-07 | `Capabilities.live_orders` is always False | unit test | 3.3 |

### Authentication and authorization
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-AUTH-01 | no admin → every protected route 401 `auth_not_configured`; the public set is exactly `/livez`, `/auth/login`, `/auth/status` | `packages/maq-api/tests/test_auth.py` | 3.2 |
| T-AUTH-02 | every route declares a permission or is in the public set | route inventory | 3.2 |
| T-AUTH-03 | login, lockout after 10 failures (5 until 2026-11-30), per-IP rate limit, generic error text (no user enumeration) | test_auth | 3.2 |
| T-AUTH-04 | session idle and absolute expiry; logout; revoke-all; a password change revokes others | test_auth with a frozen clock | 3.2 |
| T-AUTH-05 | non-GET without a valid `X-CSRF-Token` → 403; wrong `Origin` → 403 | test_auth | 3.2 |
| T-AUTH-06 | unknown `Host` header → 400 (DNS rebinding) | test_auth | 3.2 |
| T-AUTH-07 | the single `admin` role holds every permission; an unauthenticated or expired session gets 401 on every protected route (parametrised over the route inventory); the permission names exist for future roles | parametrised | 3.2 |
| T-AUTH-08 | sensitive actions need re-auth within 5 min | test_auth | 3.2 |
| T-AUTH-09 | cookie flags `HttpOnly`, `SameSite=Strict`, `Path=/api`; `Secure` under TLS | test_auth | 3.2 |
| T-AUTH-10 | `admin create` CLI hashes with Argon2id and never accepts the password as an argument | `test_cli_admin.py` | 3.2 |
| T-AUTH-11 | `/livez` returns exactly `{"status": "ok"}`; `/health` without a session → 401; with a session, its payload is unchanged | test_auth + existing health tests | 3.2 |
| T-AUTH-12 | `maq-api serve --host 0.0.0.0` / a LAN address → refused with a clear message; `127.0.0.1` accepted | `test_cli.py` | 3.2 |
| T-AUTH-13 | no GET handler starts a subprocess, makes an outbound request or writes an event/audit row (`sync_agents` is the documented exception); `/gateway/diagnostics` is POST + CSRF | route test with spies | 3.2 |
| T-AUTH-14 | a cross-site body-less POST (no `Origin`, no CSRF header) to former simple-request routes (`/ingest`, `/agents/probe`) → 403 | test_auth | 3.2 |

### CLI execution
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-CLI-01 | provider calls use `shell=False` and a `list` argv; no `cmd.exe /c`, no `list2cmdline` (spy on `Popen`) | `tests/test_cli_exec.py` | 3.2 |
| T-CLI-02 | the executable is resolved to an absolute path; a changed SHA-256 → `executable_changed`; `.ps1` refused | test_cli_exec | 3.2 |
| T-CLI-03 | `.cmd`/`.bat` targets: an argument outside `^[A-Za-z0-9._:/\\=-]+$` → refused before spawn | test_cli_exec | 3.2 |
| T-CLI-04 | model ids with metacharacters, spaces or not in `allowed_models` → refused; timeout and concurrency ranges enforced | test_cli_exec + test_config_ai | 3.2 |
| T-CLI-05 | on timeout the whole tree is killed (POSIX: child + grandchild gone; Windows CI: Job Object) and the call returns within timeout + 5 s | test_cli_exec (spawns a sleeping grandchild) | 3.2 |
| T-CLI-06 | error mapping: fixture stderr from each CLI → `not_signed_in` / `usage_limit` / `rate_limited` / `model_unavailable` / `cli_error`, redacted | test_cli_exec | 3.2 |
| T-CLI-07 | the prompt goes only through stdin (never in argv) | test_cli_exec | 3.2 |

### Credentials and secrets
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-CRED-01 | encrypt/decrypt round trip; a fresh nonce per write | `test_secret_store.py` | 3.2 |
| T-CRED-02 | AAD binding: ciphertext moved to another owner fails to decrypt | test_secret_store | 3.2 |
| T-CRED-03 | keyring unavailable / fail backend / plaintext backend → store unavailable, routes 503, **no file written** | test_secret_store with a fake keyring | 3.2 |
| T-CRED-04 | KEK rotation re-encrypts all rows atomically; failure midway rolls back | test_secret_store | 3.2 |
| T-CRED-05 | recovery export/import round trip; wrong passphrase fails | test_secret_store | 3.2 |
| T-CRED-06 | no response schema contains `ciphertext`, `nonce` or a secret value; create/replace responses do not echo input; 422 bodies omit `input` | extend `test_api_security.py` | 3.2 |
| T-CRED-07 | the DB file contains no plaintext secret after a create (byte scan) | test_secret_store | 3.2 |
| T-SEC-01 | secrets never appear in logs (caplog over full flows: create, test, failures with provider echo) | `test_secret_hygiene.py` | 3.2 |
| T-SEC-02 | redaction catches the new key shapes and the `signature=` query | extend `test_api_security.py::TestRedaction` | 3.2 |
| T-SEC-03 | audit exports are redacted | test_audit | 3.2 |
| T-SEC-07 | CLI child env is exactly the allowlist; `MAQ_*`, `NVIDIA_API_KEY`, Binance and session secrets are never present; `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN` / `GEMINI_API_KEY` never reach a subscription account | extend `tests/test_cli_agent.py` (capture `env=`) | 3.2 |
| T-SEC-08 | the UI cannot set a CLI command/args; model names with shell metacharacters are refused | test_config_ai | 3.2 |

### Configuration Center
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-CFG-01 | CRUD + validation errors with field paths, for AI accounts and connections | `test_config_ai.py`, `test_config_connections.py` | 3.2 |
| T-CFG-02 | optimistic concurrency (`version`) → 409 | same | 3.2 |
| T-CFG-03 | new objects are disabled; enable runs a test first | same | 3.2 |
| T-CFG-04 | a second CLI account for the same provider → `cli_isolation_unsupported` | test_config_ai | 3.2 |
| T-CFG-05 | multiple API-key accounts are isolated (own credential, limits, status, usage) | test_config_ai | 3.2 |
| T-CFG-06 | usage limit / budget exceeded → request refused before confirmation | test_config_ai | 3.2/3.5 |
| T-CFG-07 | env-managed MT5 link still works unchanged; import moves the token into the store; afterwards env is ignored with a warning | `test_config_connections.py` + existing `test_api_gateway_link.py` | 3.2 |
| T-CFG-08 | Binance permission allowlist: each forbidden `true` flag → refused and **not stored**; an **unknown** field set to `true` → refused; a missing documented field → refused; non-boolean → refused; HTTP 401/403/418/429/5xx, timeout, bad JSON, clock skew → `permission_unverifiable`, refused; `enableReading=false` → refused; `ipRestrict=false` → accepted with a warning | test_config_connections with the fake Binance server | 3.2 |
| T-CFG-12 | testnet connection with a key → private-account activation refused; public data allowed | test_config_connections | 3.2 |
| T-CFG-13 | the periodic and start-up re-check disables a connection whose key gained a permission; audited + CRITICAL event | test_config_connections (frozen clock) | 3.2 |
| T-CFG-14 | no ChatGPT/Claude credential field exists in any request schema | schema inventory test | 3.2 |
| T-CFG-09 | Test Connection is bounded (per-step timeouts, ≤ 20 s total, 1 concurrent) and audited | same | 3.2 |
| T-CFG-10 | every config mutation writes a hash-chained audit row; the verify detects tampering | `test_audit.py` | 3.2 |
| T-CFG-11 | test-inference needs the server switch + code + acknowledgement; it is never called at start-up, on enable, or by probes | test_config_ai with a fake agent counting calls | 3.2 |

### Readiness (honesty)
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-RDY-01 | `--version` success never yields `authenticated = yes` | extend `test_phase25_runtime.py` / probe tests | 3.2 |
| T-RDY-02 | authenticated never implies `model_accessible = yes`; only a confirmed inference sets `inference_tested` | probe tests | 3.2 |
| T-RDY-03 | subscription accounts never show cost 0 or "unlimited" | API + dashboard test | 3.2 |

### Binance market data
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-BIN-01 | kline parsing: 12 fields, strings → Decimal, ms → UTC | `packages/maq-markets/tests/test_binance_parse.py` | 3.3 |
| T-BIN-02 | alignment / OHLC / negative / zero-price rejection | same | 3.3 |
| T-BIN-03 | closed vs forming: REST `close_time < server_now`; WS `x`; the forming candle is never in `closed` | `test_binance_candles.py` | 3.3 |
| T-BIN-04 | duplicates: identical → no-op; conflicting closed duplicate → first kept + WARNING | same | 3.3 |
| T-BIN-05 | gaps detected; REST backfill fills them; an unfillable gap → analysis refused | same | 3.3 |
| T-BIN-06 | 429 honours `Retry-After` (≥ 60 s default), with no immediate retry; 418 → banned state + CRITICAL; 403 no loop | `test_binance_ratelimit.py` | 3.3 |
| T-BIN-07 | the used-weight budget (20 % / 50 %) defers optional calls | same | 3.3 |
| T-BIN-08 | WS reconnect: bounded backoff with jitter, cap 60 s, degraded → REST-only after 10 failures/10 min | `test_binance_ws.py` with the fake WS server | 3.3 |
| T-BIN-09 | WS planned 24 h rollover / `serverShutdown`: overlap, no lost or doubled candle | same | 3.3 |
| T-BIN-10 | REST recovery after interruption fills the exact missing range | same | 3.3 |
| T-BIN-11 | clock skew measured via `/api/v3/time`; a future candle is rejected | `test_binance_clock.py` | 3.3 |
| T-BIN-12 | host allowlist: other hosts refused before any request | unit test | 3.3 |
| T-BIN-13 | signing (HMAC + Ed25519) against Binance's documented test vectors; `recvWindow`; percent-encoding | `test_binance_sign.py` | 3.2 |
| T-BIN-14 | account balances are labelled real and never feed paper | test_binance_account | 3.3 |

### Freshness
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-FRESH-01 | existing freshness tests unchanged | `test_phase25_freshness.py` | all |
| T-FRESH-02 | an HTTP 200 with old data → `stale`, not fresh | test_binance_health | 3.3 |
| T-FRESH-03 | a Binance instrument with status ≠ TRADING → `market_closed (halted)` | same | 3.3 |
| T-FRESH-04 | crypto 24/7: a weekend quote can be fresh on Binance | same | 3.3 |
| T-FRESH-05 | MT5 symbols `BTC`, `ETH`, `BTCUSD`, `ETHE` are **not** classed crypto and never get session `always_open` on the MT5 engine (today they do); their session comes from metadata or configuration, else `unknown` | extend `test_phase25_freshness.py` | 3.3 |
| T-FRESH-06 | `always_open` is only possible for `binance_spot` instruments with `exchangeInfo.status = TRADING` | unit test | 3.3 |

### Paper trading (spot)
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-PAPER-01 | BUY at ask + slippage, SELL at bid − slippage; fee in USDT; filled values exact (Decimal) | `packages/maq-paper/tests/test_fills.py` | 3.4 |
| T-PAPER-02 | stepSize flooring, minQty, NOTIONAL/MIN_NOTIONAL; never rounds up | same | 3.4 |
| T-PAPER-03 | insufficient USDT → rejected; balance never negative | same | 3.4 |
| T-PAPER-04 | long-only: SELL > holdings → limited/rejected; no short positions | same | 3.4 |
| T-PAPER-05 | average-cost basis, realized and unrealized P&L, worked examples | `test_accounting.py` | 3.4 |
| T-PAPER-06 | a stale quote → no fill; valuation `stale` | same | 3.4 |
| T-PAPER-07 | equity history, peak, drawdown | same | 3.4 |
| T-PAPER-08 | property test: cash + Σ(qty × price) − fees reconciles after random order sequences | Hypothesis, like `maq-risk` | 3.4 |
| T-PAPER-09 | ledger replay reproduces positions and cash; hash chain verifies | `test_ledger.py` | 3.4 |
| T-PAPER-10 | a reset keeps history (no deletes) | same | 3.4 |
| T-PAPER-11 | one paper order per analysis run (unique) | API test | 3.4/3.5 |
| T-PAPER-12 | paper balances never mix with real Binance balances (separate tables, labelled responses) | API test | 3.4 |
| T-PAPER-13 | a fee/slippage change creates a new settings version; earlier fills keep their `fee_rate`/`slippage_bps` and P&L is unchanged; settings rows cannot be updated or deleted | test_accounting + API | 3.4 |
| T-PAPER-14 | a new `initial_capital` applies only after a reset; a reset keeps all earlier rows and increments `epoch` | test_ledger + API | 3.4 |
| T-PAPER-15 | defaults on a new portfolio: 10,000 USDT, 0.001, 5 bps, BTCUSDT+ETHUSDT, M15; no margin/leverage/short option exists in any schema | API | 3.4 |

### Risk (spot)
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-RISK-01 | each check in SECURITY §10 rejects with its reason; all reasons are listed together | `packages/maq-risk/tests/test_spot_risk.py` | 3.4 |
| T-RISK-02 | soft limits cannot exceed the hard caps (validation + DB) | same + API | 3.4 |
| T-RISK-03 | engine mismatch rejected | same | 3.4 |
| T-RISK-04 | the drawdown breaker trips and needs an admin reset (audited) | same | 3.4 |
| T-RISK-05 | the kill switch halts new paper entries | same | 3.4 |
| T-RISK-06 | property tests: approved quantity ≤ every cap; never negative cash | Hypothesis | 3.4 |

### AI orchestration, both engines
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-AI-01 | MT5 analysis behaviour identical (snapshots, freshness gate, provenance fields superset) | existing `test_phase25_analysis.py`, `test_api_analysis.py` | 3.5 |
| T-AI-02 | Binance analysis: stale/gap/forming-only data refused before any provider call | `test_analysis_binance.py` with a fake agent counting calls | 3.5 |
| T-AI-03 | per-account timeout; one hangs, others complete; no retry | extend existing `_call_once` tests | 3.5 |
| T-AI-04 | idempotency per engine (same key → same request) | extend | 3.5 |
| T-AI-05 | provenance contains engine, connection, provider, instrument, timeframe, data timestamps/freshness, AI account ids, models, mode, risk decision, execution state | `test_analysis_binance.py` + MT5 | 3.5 |
| T-AI-06 | no provider call at start-up, migration, health, probe, or in the test suite (a global guard fixture fails any real subprocess/HTTP to provider hosts) | `conftest.py` autouse guard | 3.2 |
| T-AI-07 | the spot prompt is used for `binance_spot`; schema variant accepts `stop_loss_pct`; MT5 schema unchanged | `tests/test_schema_validation.py` extension | 3.5 |
| T-AI-08 | `consensus_basis` new label; old rows still render | API + dashboard | 3.5 |

### Database
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-DB-01 | upgrade from 0003 with populated data keeps every row unchanged (row counts and checksums of pre-existing columns) | extend `test_api_database.py` | 3.2+ |
| T-DB-06 | the engine backfill follows DATABASE_DESIGN §2.1 for every combination (fixture, synthetic, pre-0003 `simulated`, gateway research, gateway offline-sim, cycle file demo/real/contest/unknown); unknown combinations → `NULL` + `unrecorded`; unfiltered statistics are identical before and after | test_api_database | 3.2 |
| T-DB-02 | upgrade → downgrade → upgrade round trip per revision (SQLite; PostgreSQL when the URL is set) | same | each |
| T-DB-03 | the model metadata matches the migrations (autogenerate diff empty) | same | each |
| T-DB-04 | `db downgrade` refuses without `--i-have-a-backup` | test_cli | 3.2 |
| T-DB-05 | the audit table rejects UPDATE/DELETE through the ORM | test_audit | 3.2 |

### Dashboard (vitest + Testing Library)
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-UI-01 | login flow; 401 → redirect to login; the CSRF header is sent on writes; nothing in localStorage | `dashboard/src/test/auth.test.tsx` | 3.2 |
| T-UI-02 | Configuration Center sections render backend state only (fixtures with every status) | `config.test.tsx` | 3.2 |
| T-UI-03 | the secret input is cleared after submit and absent from the query cache | config.test | 3.2 |
| T-UI-04 | no "connected" badge without a backend `connected` state | config.test | 3.2 |
| T-UI-05 | the engine selector filters every page; MT5 and Binance are never mixed in one table | `engines.test.tsx` | 3.3/3.6 |
| T-UI-06 | paper pages carry a "SIMULATED" label on every value | `paper.test.tsx` | 3.4 |
| T-UI-07 | freshness badges for crypto (fresh / stale / halted) | markets.test | 3.3 |

### Windows compatibility
| ID | Requirement | Test | Sub |
|---|---|---|---|
| T-WIN-01 | the CI Windows job runs the whole suite (exists) | `.github/workflows/ci.yml` | all |
| T-WIN-02 | the keyring backend is Windows Credential Manager on Windows (skipped elsewhere); a fake backend in CI | `test_secret_store.py` (`sys.platform`) | 3.2 |
| T-WIN-03 | CLI child env allowlist contains `SYSTEMROOT`, `COMSPEC`, `PATHEXT` on Windows (cmd.exe needs them) | test_cli_agent | 3.2 |
| T-WIN-04 | the start scripts still pass (`tests/test_windows_prep_scripts.py`) and new admin/secrets commands are documented | existing + new | 3.2 |
| T-WIN-05 | Windows CI: a timed-out CLI double (`.cmd` wrapper spawning a child) leaves no process and returns within timeout + 5 s (Job Object) | test_cli_exec (`sys.platform == "win32"`) | 3.2 |

## 2. Manual acceptance (operator, per subphase)

| ID | Check | Sub |
|---|---|---|
| A-3.2-1 | create the admin on the Windows host; log in; the lockout works | 3.2 |
| A-3.2-2 | `secrets init` uses Credential Manager; credential routes 503 when it is unavailable (simulate) | 3.2 |
| A-3.2-3 | import the env MT5 link; the dashboard MT5 data is unchanged; remove the env vars; it still works | 3.2 |
| A-3.2-4 | Codex/Claude accounts show correct readiness (free probe only) | 3.2 |
| A-3.2-0 | the host validation checks 0–7 (IMPLEMENTATION_PLAN §0.2) are run and recorded; check 8 optional | before 3.2 step 3 |
| A-3.2-5 | *(optional, operator-owned key)* add a read-only Binance key; the report shows only `enableReading` (and optionally `ipRestrict`) true; a key with any trade, transfer or withdrawal permission is refused and not stored | 3.2 |
| A-3.2-6 | a timed-out CLI call on the host leaves no `codex`/`claude`/`node` process behind | 3.2 |
| A-3.3-1 | BTCUSDT/ETHUSDT M15 candles match binance.com for the same window; a weekend quote is fresh | 3.3 |
| A-3.3-2 | pull the network for 2 min → `degraded`, then recovery fills the gap | 3.3 |
| A-3.4-1 | manual paper BUY/SELL; P&L matches a hand calculation | 3.4 |
| A-3.5-1 | offline simulation on Binance data (free) | 3.5 |
| A-3.5-4 | **with explicit approval:** one real Codex + Claude run on MT5 and one on Binance through the app | 3.5 |
| A-3.6-1 | full Windows validation run and security review checklist | 3.6 |
