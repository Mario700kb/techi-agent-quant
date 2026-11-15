# Phase 3 — Configuration Center

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** In the cloud, AI accounts are **API-key accounts** (D-33): §4.5–4.6 (CLI sign-ins per OS user) apply to local use only. The MT5 gateway URL in the cloud is the gateway's ZeroTier address (D-54; was WireGuard, D-35), not `127.0.0.1`. Runtime & Diagnostics reports the KEK provider (`file`) instead of a keyring backend. Credential and operator management additionally require the admin network (D-44). A Binance connection cannot be enabled until the region gate T-BINR-01 has passed (D-27). The section ships in revised phase 3.3.

- Status: **Phase 3.1 final review** (2026-11-14); Q1, Q3, Q4, Q6 applied
- UI location: **Settings → Configuration Center** (`/settings/config/<section>`)
- Backend: `packages/maq-api/src/maq_api/config_center/` + `routes/config_center.py`
- Depends on: operator auth and the secret store ([SECURITY_AND_RISK](SECURITY_AND_RISK.md) §2–4).
  **None of the write routes below is mounted until auth is configured.**

---

## 1. What changes for the operator

| Task | Today | After 3.2 |
|---|---|---|
| Add or rotate the DeepSeek/NVIDIA key | `setx NVIDIA_API_KEY`, restart | AI Providers → account → Replace key (no restart) |
| Point the API at the MT5 gateway | `MAQ_GATEWAY_URL` / `MAQ_GATEWAY_TOKEN` env, restart | Trading Connections → MT5 → URL + token (env still honoured, §5.1) |
| Change a provider timeout | `MAQ_API_PROVIDER_TIMEOUTS` env | AI account → Timeout |
| See whether Codex/Claude are signed in | AI Agents → Probe | Same probe, per AI account, with the CLI sign-in instructions |
| Enable or disable an agent | edit `config/model_config.yaml` | AI account → Enabled (audited) |
| Binance | — | Trading Connections → Binance Spot (public data needs no key) |

**Still host-level (by design):** creating the first admin, initialising the keyring KEK,
installing CLIs, signing the CLIs in (interactive vendor flows), starting the gateway and
choosing its MT5 terminal, TLS certificates, `MAQ_API_ENABLE_PAID_ANALYSIS`, the database URL,
and `BROKER_WRITES_LOCKED` (code). The UI shows each of these with its current state and the
exact host command, so it can still be operated from the UI.

The paid-analysis server switch stays an env var on purpose (ADR-0011): a dashboard session
must not be able to authorise spending on its own. D-13 records this.

## 2. Common contract for every configurable object

Every object (AI account, trading connection, credential) has:

- `id` (uuid hex), `name` (1–64 characters, unique per kind), `enabled` (default **false**),
  `created_at`, `updated_at`, `updated_by`, `version` (integer, optimistic concurrency: a PUT
  must send `version`, and a mismatch → `409 version_conflict`).
- `status`: a computed `ConnectionState` (existing enum) plus `status_detail` (sanitized),
  `last_success_at`, `last_error` (sanitized, ≤ 500 characters), `last_checked_at`.
- `source`: `database` | `environment` (env-managed objects are shown read-only, §5.1) |
  `config_file`.
- Server-side validation with Pydantic `extra="forbid"`. Every rejection returns
  `{"error": code, "field": path, "message": text}`. The UI never needs to guess.
- Every create, update, delete, enable/disable and test is written to `config_audit_events`.

Safe defaults: new objects are created **disabled**. Enabling one runs a validation and a
free Test Connection first; enabling fails if the test fails, unless the object is a CLI
account whose sign-in is only `unverified` (enabling is then allowed with an explicit
acknowledgement, shown in the audit log).

## 3. API surface (all under `/api/v1`, all authenticated)

The *Tier* column is the permission tier from SECURITY §3. **In Phase 3 there is one role,
`admin`, which holds every tier**, so every route below needs the single administrator. The
tier only records which future role would get the route.

| Method | Path | Tier | Purpose |
|---|---|---|---|
| GET | `/config/overview` | viewer | status of every section (counts, problems) |
| GET | `/config/ai-accounts` | viewer | list (masked) |
| POST | `/config/ai-accounts` | admin | create (disabled) |
| GET/PUT/DELETE | `/config/ai-accounts/{id}` | viewer / admin / admin | read, update non-secret fields, delete (soft) |
| POST | `/config/ai-accounts/{id}/test` | operator | free readiness probe (no tokens) |
| POST | `/config/ai-accounts/{id}/test-inference` | operator | **paid** one-prompt test; creates an analysis-style confirmation (§4.3) |
| POST | `/config/ai-accounts/{id}/test-inference/{tid}/confirm` | operator | one-time code + cost acknowledgement |
| GET | `/config/connections` | viewer | MT5 + Binance connections |
| POST | `/config/connections` | admin | create (disabled) |
| GET/PUT/DELETE | `/config/connections/{id}` | viewer / admin / admin | |
| POST | `/config/connections/{id}/test` | operator | free connectivity, data and permission test |
| POST | `/config/connections/{id}/import-environment` | admin | turn the env-managed MT5 link into a DB connection (§5.1) |
| GET | `/config/credentials` | viewer | metadata only: kind, owner, `display_hint`, `fingerprint`, dates |
| POST | `/config/credentials` | admin + re-auth | create; body uses `SecretStr`; never echoed |
| PUT | `/config/credentials/{id}` | admin + re-auth | replace (rotation) |
| DELETE | `/config/credentials/{id}` | admin + re-auth | delete; owner shows `credential_missing` |
| GET | `/config/market-data` | viewer | instruments, timeframes, refresh, freshness thresholds per engine |
| PUT | `/config/market-data/{engine}` | admin | change instruments, refresh and thresholds (validated ranges) |
| GET | `/config/risk-safety` | viewer | effective limits, hard caps, lock state |
| PUT | `/config/risk-safety/spot/{portfolio_id}` | admin | spot paper parameters and limits (≤ hard caps); creates a new settings version, never edits history (from 3.4) |
| GET | `/config/runtime` | viewer | topology, build, keyring backend, DB, CLI paths and versions, clock skew |
| GET | `/audit/config` | viewer | config audit (paged, filtered) |
| GET | `/audit/security` | admin | auth events |
| GET | `/audit/export` | admin | redacted NDJSON |
| POST | `/audit/verify` | admin | verify the hash chain |

Every non-GET route above is added to `ALLOWED_WRITE_ROUTES` (`app.py:38`). None of them can
reach a broker, and a new test checks the import graph (TEST_MATRIX T-SAFE-04).

## 4. Section 1 — AI Providers

### 4.1 Model

```
ai_providers (static, code)    gpt/codex · claude · gemini · deepseek (+ future adapters)
ai_accounts (DB)               id, provider, name, auth_method, enabled, default_model,
                               allowed_models[], timeout_seconds, max_concurrency,
                               daily_call_limit, monthly_token_limit, monthly_cost_budget_usd,
                               credential_id (api_key only), cli_profile (cli only),
                               billing_mode, capabilities{}, readiness{}, status...
```

`auth_method` ∈ `cli_subscription` | `api_key`. `billing_mode` is derived from it:
`subscription` (CLI) | `api_metered` (API key). The UI never presents a subscription CLI as
free or unlimited: it shows "Subscription plan, subject to the provider's usage limits;
usage is not metered by TECHI".

### 4.2 Readiness (per account)

**Status vocabulary.** These are separate facts, shown separately, and never merged into
one "connected" badge:

| State | Meaning | Proven by |
|---|---|---|
| Configured | the account row is valid and enabled, and its credential reference (API key) or CLI profile is set | DB validation |
| CLI installed | the trusted executable exists and `--version` exits 0 | free probe |
| Authenticated | the provider's own non-inference check reports a sign-in, or a valid key | free probe where one exists, otherwise `unverified` |
| Provider reachable | the provider's API host answers over the network | free unauthenticated GET |
| Model accessible | the configured model can be used by this account | only a successful call to that model (`unverified` until then) |
| Inference verified | an operator-confirmed test inference or a real analysis call succeeded | `ai_account_tests` / real `agent_outputs` |
| Billing mode | `subscription` (CLI sign-in, the provider's plan limits apply, not metered by TECHI) or `api_metered` (pay per token) | from `auth_method`, never inferred from usage |

Each dimension uses `maq_api/services/agent_probe.py` checks, per account instead of per
provider:

| Dimension | CLI (Codex) | CLI (Claude Code) | API key |
|---|---|---|---|
| `installed` | `codex --version` | `claude --version` | `not_applicable` |
| `authenticated` | `codex login status` (local check, exists today) | `unverified` until a free, non-inference status command is verified on the host (D-07) | provider-specific free endpoint if one exists that validates the key (e.g. a models list that *requires* auth); otherwise `unverified` |
| `reachable` | unauthenticated GET to the API host (exists) | same | same |
| `model_accessible` | `unverified` (only inference proves it) | `unverified` | `unverified`, or `no` if the model is not listed |
| `inference_tested` (new) | last **operator-confirmed** test-inference result | same | same |
| `last_real_success_at` | from real outputs only (`simulated = false`) | same | same |
| `rate_limit` | last sanitized rate or usage-limit error, if any | same | same |

`--version` is never shown as signed in. Sign-in is never shown as model access. Model access
is shown as `yes` only after a real call to that model succeeded.

### 4.3 Test inference (paid)

`test-inference` follows the existing confirmation pattern (ADR-0011):
`MAQ_API_ENABLE_PAID_ANALYSIS=1` on the server, a one-time code (SHA-256 stored, 10 min TTL),
`acknowledge_costs: true`, then one call with a fixed tiny prompt (`Reply with the JSON
{"ok": true}`), the account's timeout, no retries, no tools. The result is stored as an
`ai_account_tests` row: latency, sanitized error, model actually reported if the CLI or API
returns it, and tokens/cost when reported. It is never run automatically: not at start-up,
not on enable, not in CI.

### 4.4 What the UI may and may not edit

| Field | Editable in UI | Validation |
|---|---|---|
| name, enabled | ✔ | — |
| default_model, allowed_models | ✔ | `^[A-Za-z0-9._:/-]{1,64}$`; the default must be in the allowed list |
| timeout_seconds | ✔ | 5–900 (same as `MAQ_API_PROVIDER_TIMEOUTS`) |
| max_concurrency | ✔ | 1–4 (CLI default 1) |
| usage limits and budget | ✔ | ≥ 0. Enforced before a request is created: a request that would exceed them → `409 usage_limit` |
| API key | ✔ (credential flow) | provider-specific shape check, then a free test |
| CLI executable, CLI arguments, output-file template | **✘** | fixed templates from `config/model_config.yaml` only. Even with `shell=False` (SECURITY §5.1), a UI-editable program or argument list would let a web session run arbitrary programs. Today's `shell=True` (`agents/cli_agent.py:60-67`) is removed in 3.2 step 3. |
| `cli_profile` (per-account CLI home) | only if isolation is verified (D-07) | path must be under `<project>/var/cli-profiles/<account-id>` |

The model is passed to the CLI through the argument template, with a placeholder `{model}`
added to `model_config.yaml`. The flag names (expected `-m`/`--model` for Codex and `--model`
for Claude) are confirmed by host check 5 before use. The value is one element of the
argument list (no shell, no `list2cmdline`). It must match the regex above and be in
`allowed_models`.

### 4.5 Multiple accounts

- **API-key accounts:** any number per provider, fully isolated (own credential, limits,
  status, audit, usage).
- **CLI accounts:** one per provider per OS user by default. CLI sign-ins live in the OS
  user's home or keychain, and the dashboard cannot select between them. A second CLI account
  for the same provider is refused with `cli_isolation_unsupported`. The UI says: "This CLI
  keeps one sign-in per Windows user. Use an API-key account for a second, independent
  account."
- **Possible isolation (to verify, not advertised):** `CODEX_HOME` (Codex) and
  `CLAUDE_CONFIG_DIR` (Claude Code) relocate a CLI's configuration. A CLI *accepting* the
  variable does **not** prove that sign-ins are isolated: credentials may live in the OS
  keyring or Credential Manager instead. Host checks 3–4 (IMPLEMENTATION_PLAN §0.2) show
  only whether the sign-in *lookup* moves, without copying or changing any auth file. Proving
  two independent signed-in profiles needs a login in a test profile, which needs separate
  approval. Only then does an account get a `cli_profile`. Until then the feature stays off,
  and the UI states the OS-user limitation.

### 4.6 CLI sign-in from the UI

TECHI **never asks for, collects or stores** a ChatGPT, Claude or Google username or
password, and never handles subscription OAuth tokens. Subscription accounts use only the
vendor's own CLI sign-in. 3.2 does **not** start vendor login flows from the backend. `codex login` and Claude's
`/login` are interactive and browser-based. Running them from a web request would put
device codes and URLs in server logs, and could sign in a different OS user than the one
serving the API. The UI shows:

1. the OS user and host the API runs as (from `/config/runtime`);
2. the exact command to run in a terminal **as that user** (`codex login`; `claude`, then
   `/login`);
3. a **Re-check** button (free probe), whose result appears on the account.

If a vendor later documents a non-interactive device-code flow that is safe to proxy, it can
be added behind admin re-auth. That is D-07.

### 4.7 Mapping to the existing agent ids

On migration, one account is created per enabled agent in `model_config.yaml` /
`deepseek_config.yaml`: `codex-default` (gpt, cli), `claude-default` (claude, cli),
`gemini-default` (gemini, cli, **disabled**), `deepseek-default` (deepseek, api,
`credential_source = environment:NVIDIA_API_KEY`, **disabled**). `agents.id` stays the
provider-level key for history and statistics. `agent_outputs.ai_account_id` is set for new
runs.

## 5. Sections 2 & 3 — Trading Connections, Accounts & Credentials

### 5.1 MT5 connection

| Field | Notes |
|---|---|
| name, environment (`demo` only in Phase 3), enabled | a non-demo environment cannot be chosen; the gateway also refuses (423) |
| gateway URL | validated by the existing `maq_api/services/endpoint.check_gateway_url` (loopback, private, Tailscale or https). In the approved Phase 3 topology it is `http://127.0.0.1:<port>`. A non-loopback URL is accepted only with an explicit admin acknowledgement ("outside the approved Phase 3 topology"), which is audited. This keeps the future multi-host path (D-25) without enabling it silently. |
| gateway token | credential (`kind = mt5_gateway_token`, ≥ 16 characters) |
| CA bundle path | optional, for https gateways |
| timeout, poll interval | 1–60 s, 2–3600 s (same ranges as today) |
| instruments, symbol map, timeframes | moved here from `MAQ_API_INSTRUMENTS` / `MAQ_API_SYMBOL_MAP` / preferences |
| terminal / broker / server / account (display) | read from gateway `/status` (masked login); **not editable**: chosen when the gateway starts (`Start-TechiGateway.ps1 -TerminalPath`) |
| read-only | always true (shown locked) |

**No regression path:** if `MAQ_GATEWAY_URL` and `MAQ_GATEWAY_TOKEN` are set, the API shows a
synthetic connection `mt5-env` with `source = environment`. It is read-only in the UI and
behaves exactly as today. `import-environment` copies the URL into a DB row and the token into
the secret store, then the DB row takes over (env ignored, with a warning on Runtime &
Diagnostics while the env vars are still set). With no env vars and no DB row, the MT5 engine
is `not_configured`, as today.

Health diagnostics reuse `MarketMonitor.diagnose()` (`maq_api/services/market.py:410`).

### 5.2 Binance Spot connection

| Field | Notes |
|---|---|
| name, enabled | |
| environment | `production_public` (default; market data from `data-api.binance.vision` / `data-stream.binance.vision`, no key) · `production_account` (adds the read-only account through `api.binance.com`, only after the fail-closed permission check) · `testnet` (**public data only**: testnet has no `/sapi`, so key permissions cannot be verified and private-account activation is refused; prices are independent of the live exchange, labelled "not market data") |
| instruments | default `BTCUSDT`, `ETHUSDT`; validated against `exchangeInfo` (status `TRADING`, quote `USDT`) |
| timeframes | default `M15` (`15m`) |
| WebSocket enabled | default on; REST-only fallback is always available |
| refresh / freshness thresholds | per instrument, within hard ranges |
| API key + API secret | optional; two credentials (`binance_api_key`, `binance_api_secret`), or an Ed25519 private key (`binance_ed25519_private_key`) — D-09 |
| permission report | from `apiRestrictions` (allowlist rule, SECURITY §6), checked on save (before encryption), on enable, at start-up, every 6 h and on every test. Unverifiable → not activated. |
| paper portfolio link | which `spot_paper_portfolios` row this connection's analyses use |

Account balances, when authorised, are shown as **"Binance account (read-only, real)"** in
a separate panel, never mixed with the paper portfolio.

### 5.3 Test Connection (free, bounded, audited)

| Step | MT5 | Binance |
|---|---|---|
| endpoint policy | `check_gateway_url` | host allowlist (the hosts in BINANCE_INTEGRATION §1) |
| reachability | gateway `/health` | `GET /api/v3/ping` (weight 1) |
| clock | gateway `/status` server-offset report | `GET /api/v3/time` → skew (warn > 1 s, fail > 5 s for signed calls) |
| auth | gateway token (401 → `error`) | signed `apiRestrictions` (weight 1), only if a key is set |
| account | DEMO check (existing) | `GET /api/v3/account?omitZeroBalances=true` (weight 20), only if the permission policy passed |
| market data | one tick + bars per instrument → freshness verdict | `exchangeInfo` for the instruments, bookTicker + last 3 klines → freshness verdict |
| result | stored per step (`ok`, `detail`, `latency_ms`) and audited | same |

Total time per test ≤ 20 s. Each step has its own timeout. One concurrent test per
connection.

## 6. Section 4 — Market Data

Per engine: instruments, timeframes, refresh/poll intervals, freshness thresholds (base and
per-symbol), WebSocket on/off (Binance), and the MT5 asset-class override per symbol
(ARCHITECTURE R2). Live state: per-instrument freshness verdict, last quote and candle times,
gap and duplicate counters, rate-limit usage (Binance used weight / limit).

## 7. Section 5 — Risk & Safety

- **Read-only, always visible:** `BROKER_WRITES_LOCKED` (true, code), live orders: disabled
  (code), DEMO-only MT5 rule, Binance key permission policy, hard caps
  (`maq_core/config/limits.py` and the spot caps in SECURITY §10), and `enforcement.enabled`
  from `risk_config.yaml`.
- **Editable (admin), per paper portfolio:** starting capital (default **10,000 USDT**), fee
  per simulated fill (default **0.1 %**), slippage (default **5 bps**), instruments (default
  BTCUSDT, ETHUSDT), timeframe (default M15), exposure limits and daily-loss / drawdown limits
  (≤ code caps, SECURITY §10), and `auto_paper_from_analysis` (default off). Margin, leverage
  and short selling are not options: they do not exist in the engine.
- **Non-retroactive:** every change creates a new settings version (append-only, audited).
  Orders record the version they used, and fills record the `fee_rate` and `slippage_bps`
  applied, so history is never recalculated. A new starting capital applies only through an
  explicit **reset** (admin + re-auth), which starts a new epoch and keeps all earlier rows.
- Simulated balances are shown only on paper pages labelled **SIMULATED**. Real Binance
  balances (read-only) appear only in the connection's account panel.
- **Not editable here:** MT5 risk limits stay in `config/risk_config.yaml`. They are already
  schema-validated and hard-capped, and the legacy loop reads them. Moving them into the DB
  would fork the source of truth (D-14). They are shown read-only, as today.

## 8. Section 6 — Runtime & Diagnostics

Topology and build (existing `/runtime`), the API's OS user and host, the keyring backend name
and state (`available` | `unavailable`, never the KEK), DB backend and migration revision, CLI
paths and versions, clock skew against Binance and the MT5 server, background task state
(monitors, WebSocket), and env-vs-DB conflicts (e.g. `MAQ_GATEWAY_URL` set but a DB
connection is active).

## 9. Section 7 — Audit & Security

Config audit timeline (filters: object, actor, action, date), security events (logins,
lockouts, revocations), credential lifecycle (created/replaced/deleted, with fingerprint),
connection tests, paid-test confirmations, and a hash-chain verify button. The operators and
sessions list (admin) shows sessions with revoke.

## 10. UI structure

```
/settings/config                 overview (one status card per section)
/settings/config/ai              list → /settings/config/ai/:id (tabs: Settings · Credential · Readiness · Usage · Audit)
/settings/config/connections     list → /settings/config/connections/:id (Settings · Credential · Permissions · Diagnostics · Audit)
/settings/config/credentials     metadata table (kind, owner, hint, fingerprint, rotated, last used)
/settings/config/market-data     per-engine tabs
/settings/config/risk            read-only locks + spot paper limits
/settings/config/runtime         diagnostics
/settings/config/audit           timelines + verify
/login                           login form (no "create admin" link)
```

Secret inputs are `type="password"`, `autocomplete="off"`, and cleared from component state
after submit. They are never put into the React Query cache. The UI never renders a "connected"
badge from local state: every status shown comes from the backend response.
