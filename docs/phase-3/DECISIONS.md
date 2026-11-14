# Phase 3 — Decision Log

- Status: **Phase 3.1 final review, 2026-11-14.** The operator **approved** Q1 (auth), Q2
  (dependencies, with conditions), Q3 (read-only Binance keys), Q4 (paper defaults) and Q6
  (Windows single host, loopback). **Q5 (ADR-0013) is not approved**: see D-18. Decisions
  without a Q are proposals that the next subphase's ADR records.
- ADRs to write: 0014 (operator auth, credential store, CLI execution) at the start of 3.2,
  0015 (dual engine, Binance read-only, engine-scoped market classification) at the start of
  3.3, and 0016 (spot paper engine) at the start of 3.4.
- Format: decision · reason · alternatives · consequences.

---

<a id="d-01"></a>
### D-01 · "Phase 3" means TECHI Phase 3; the roadmap's 阶段 3 is a different thing
- **Decision:** documents and code comments say "TECHI Phase 3.x". `docs/roadmap/03-phases.md`
  阶段 3 (risk kernel and order management) is already delivered and is not reopened.
  `CLAUDE.md`'s "Phase 4 moves the legacy loop onto the new packages" refers to the roadmap
  and is untouched.
- **Reason:** both numbering schemes are in the repository, which invites confusion.

### D-02 · Two engines, isolated by `engine_id` + `connection_id`; two new packages
- **Decision:** add `engine_id` (`mt5` | `binance_spot`) and `connection_id` to every
  engine-scoped record **written from 3.2 on**. Add `packages/maq-markets` (provider
  interfaces, spot types, Binance adapter, MT5 adapter) and `packages/maq-paper` (spot paper
  engine). `maq-brokers` stays the order-capable venue layer and gets no Binance code.
- **Alternatives:** (a) implement Binance as a `Broker` — rejected: the protocol includes
  submit/close/modify/cancel, and spot fits lots and two-sided positions badly; (b) one
  generic "market" table with no engine column — rejected: isolation would then depend on
  every query remembering a filter.
- **Consequences:** existing rows get an engine **only where their provenance proves it**.
  The rest stay `NULL` with a recorded reason (D-22, DATABASE_DESIGN 0006).

### D-03 · Operator authentication — ✅ **Q1 approved: protect every operational route and the dashboard**
- **Decision:** Argon2id passwords, DB sessions (token hash only), an
  `HttpOnly; SameSite=Strict` cookie, an `X-CSRF-Token` header, an `Origin` check, a Host
  allowlist (DNS rebinding), lockout, a login rate limit, secure logout, idle and absolute
  expiry, and an audit of every auth event. **One administrator account in Phase 3.** Routes
  declare a *permission* (`read`, `operate`, `configure`, `manage_credentials`,
  `manage_operators`). In 3.2 every permission is granted only to the `admin` role. Adding
  `viewer` / `operator` later is a mapping change, not a redesign.
- **Public routes (no auth):** `GET /api/v1/livez` (new; returns only `{"status": "ok"}`),
  `POST /api/v1/auth/login`, `GET /api/v1/auth/status` (`{"configured": bool,
  "authenticated": bool}`). The existing `GET /api/v1/health` returns recent errors, provider
  configuration, commits and the schema revision, so it **becomes authenticated** (D-23).
- **Alternatives:** HTTP Basic (resends the password on every request); a bearer token in the
  SPA (readable by XSS, and stored in the browser); OS-level auth via a reverse proxy (adds an
  install step on Windows); OIDC (no IdP in this deployment).
- **Consequences:** the 220 tests in `packages/maq-api/tests` mostly use the shared
  `client` / `make_client` fixtures (`conftest.py:42`, `:58`). Making those fixtures log in by
  default keeps the change local, and new tests cover the unauthenticated paths. The
  dashboard gets a login page.

### D-04 · The first admin is created on the host, never from the UI
- **Decision:** `maq-api admin create`. Until an admin exists, every non-public route answers
  `401 auth_not_configured` (fail closed).
- **Reason:** a first-run web form is won by whoever reaches it first.

### D-05 · Credential store: AES-256-GCM in the DB, KEK in the OS keyring, no fallback
- **Decision:** `cryptography` (AESGCM, HKDF, Ed25519 for Binance signing) and `keyring`
  (Windows Credential Manager / macOS Keychain). If the keyring is unavailable, credential
  routes answer 503. There is no file or env fallback. The key lifecycle, backup and recovery,
  and failure behaviour are specified in SECURITY_AND_RISK §4.
- **Alternatives:** (a) direct Windows DPAPI via ctypes — Windows-only, while Mac dev would
  need a second path; (b) a KEK in an env var or file — the key would live next to the DB,
  violating "keys separate from the database"; (c) an external vault — too heavy for one
  host.
- **Consequences:** the API must run as the OS user that owns the keyring entry. Backup
  needs the recovery export.

### D-06 · New dependencies — ✅ **Q2 approved with conditions**
| Package | Why | Subphase | Metadata checked 2026-11-14 (PyPI + OSV) |
|---|---|---|---|
| `cryptography` | AES-GCM, HKDF, Ed25519 | 3.2 | latest 50.0.2 (2026-09-30), Python ≥ 3.9, win_amd64 wheels, no OSV advisory at latest |
| `argon2-cffi` (+ `argon2-cffi-bindings`) | Argon2id | 3.2 | 25.1.0, pure Python; bindings 26.2.0 published **2026-11-13** (1 day old), Python ≥ 3.10, win32/amd64/arm64 wheels; no OSV advisory |
| `keyring` (+ `pywin32-ctypes` on Windows) | OS-backed KEK | 3.2 | 25.7.0, pure Python, Python ≥ 3.9; pywin32-ctypes 0.2.3; no OSV advisory |
| `websockets` | Binance streams | **3.3 only, if the implementation needs it** | 17.4 (2026-10-30), Python ≥ 3.11, Windows wheels; no OSV advisory |

- **Conditions (to complete in 3.2, before the dependency is added):** re-check versions and
  advisories (OSV, GitHub advisories) on the day; pin with `>=` lower bounds in
  `pyproject.toml` and exact versions in `uv.lock`; *(proposed policy, not one of the
  operator's conditions)* skip releases younger than 7 days, which today rules out
  `argon2-cffi-bindings` 26.2.0 in favour of the previous release; confirm the
  project range (Python ≥ 3.11, `.python-version` 3.13, CI 3.11 + 3.13 + Windows 3.13); run
  the Windows CI job and a Windows host smoke test (keyring backend = `WinVaultKeyring`);
  write the key lifecycle, backup/recovery and failure behaviour in the credential-store
  runbook. Nothing is installed in 3.1.

### D-07 · CLI accounts: one sign-in per provider per OS user; no UI-started vendor login in 3.2
- **Decision:** the dashboard detects and reports CLI sign-in state, and shows the exact
  host command plus a Re-check button. It never collects ChatGPT/Claude passwords, and never
  stores, reads or copies CLI auth files. A second CLI account for the same provider is
  refused (`cli_isolation_unsupported`). Use an API-key account instead.
- **Verification before any change:** IMPLEMENTATION_PLAN §0.2 (Windows host, read-only).
  Accepting an environment variable is **not** evidence of isolation. Proving two independent
  signed-in profiles needs a login in a test profile, which is an authentication change and
  needs separate approval.
- **Consequences:** multi-account for CLI providers stays off until it is proven.

### D-08 · MT5: gateway token in the secret store; MT5 password and terminal stay on the gateway host
- **Decision:** the Configuration Center manages the gateway URL, token, timeouts, instruments
  and symbol map. Terminal selection and `MAQ_MT5_PASSWORD` stay gateway-host settings
  (`Start-TechiGateway.ps1`), shown read-only from gateway `/status`.
- **Reason:** in a future multi-host deployment the API is on another machine, so it cannot
  choose a terminal or log in to MT5 there. The gateway already prefers the logged-in
  terminal session.

### D-09 · Binance market data from the data-only hosts; Ed25519 recommended for account keys
- **Decision:** public data from `data-api.binance.vision` and `data-stream.binance.vision`.
  The account uses `api.binance.com` with signed GETs. Ed25519 and HMAC are supported; RSA is
  not offered.
- **Reason:** the data-only hosts serve market data without keys and cannot reach user data,
  so the market-data path cannot touch an account by construction.

### D-10 · Binance keys: read-only only, verified fail closed — ✅ **Q3 approved**
- **Decision:** a key is activated only when `GET /sapi/v1/account/apiRestrictions` answers
  successfully **and** the answer passes an *allowlist* check: every documented field is
  present, the only fields that may be `true` are `enableReading` (must be true),
  `enableFixReadOnly` and `ipRestrict`, and **any** other `true` (including fields that
  Binance adds later) refuses the key. Missing fields, non-boolean values, HTTP errors,
  timeouts, clock-skew refusals and unparseable bodies all refuse the key: **if it cannot be
  verified, it is not activated.** Refused keys are never stored. The exact rule is in
  SECURITY_AND_RISK §6.
- **Testnet:** Binance Spot Testnet has no `/sapi` endpoints, so key permissions cannot be
  verified there. Private-account activation is therefore refused on testnet. Testnet
  connections are public-data only.
- **Public market data needs no key and keeps working without one.**

### D-11 · Spot analysis uses its own prompt and percent-based stops
- **Decision:** add `agents/prompts/system_prompt_spot.md` (long-only, `SELL` = reduce or exit
  only, no lots, no leverage) and optional `risk.stop_loss_pct` / `risk.take_profit_pct` in
  `output_schema.json`. The pip fields stay required for MT5 and become optional only for
  `binance_spot` (an engine-specific schema variant). The MT5 prompt and schema are unchanged.
- **Reason:** `system_prompt.md` mandates lots and integer pips, which mean nothing for BTCUSDT.

### D-12 · Do not label provider agreement as independent consensus
- **Decision:** new runs record `consensus_basis: "separate_providers_independence_unverified"`
  (today: `"independent_providers"`, `analysis.py:739`). Existing rows are not rewritten. The UI
  maps both values to "separate providers (not shown to be statistically independent)".
- **Reason:** different vendors may share training data, prompts and market inputs. Their
  agreement is not evidence of independent judgement.

### D-13 · The paid-analysis switch stays an env var
- **Decision:** `MAQ_API_ENABLE_PAID_ANALYSIS=1` remains host-level. The Configuration Center
  shows its state and the command.
- **Reason:** ADR-0011. A web session alone must not be able to authorise spending.

### D-14 · MT5 risk limits stay in `config/risk_config.yaml`
- **Decision:** shown read-only, as today. Only the spot paper parameters and limits are
  DB-backed (validated ≤ code caps).
- **Reason:** the legacy loop and `maq config validate` read the YAML. A second source of
  truth would drift.

### D-15 · Testnet is not market data; Demo Mode is not used
- **Decision:** Testnet connections are labelled `testnet`, and their prices never feed
  real-market analysis or paper fills (Binance: "Testnet's prices and order books are
  independent from the live exchange"). Spot Demo Mode is out of scope, because it exists for
  placing orders.

### D-16 · Spot paper engine assumptions — ✅ **Q4 approved**
- Defaults: **10,000 USDT**, fee **0.1 % per simulated fill**, slippage **5 bps**, BTCUSDT and
  ETHUSDT, M15. No margin, no leverage, no short selling. All are editable in
  Settings → Risk & Safety (admin, audited).
- **Non-retroactive by construction:** parameters live in an append-only settings history.
  Every order records the settings version it used, and every fill records the `fee_rate` and
  `slippage_bps` applied. A change affects only orders created afterwards. A new initial
  capital takes effect only through an explicit portfolio reset, which starts a new epoch
  and keeps all history (DATABASE_DESIGN §3.7).
- Market orders only (3.4). BUY fills at best **ask** × (1 + slippage), SELL at best **bid**
  × (1 − slippage), from a `fresh` quote only. No fill on a stale quote.
- The fee is charged in the **quote asset** (USDT): a deliberate, documented simplification
  (Binance charges in the received asset or BNB). The operator's real fee tier may differ
  from 0.1 %.
- Quantity floored to `stepSize`; `NOTIONAL` / `MIN_NOTIONAL` enforced; never rounded up.
  Average-cost basis; realized P&L net of fees; unrealized P&L at the mid of a fresh quote,
  otherwise the valuation is `stale`. `Decimal` throughout (`ROUND_DOWN` for quantities).
- Paper balances are kept apart from real Binance balances (separate tables, labels and
  endpoints).

### D-17 · Paper orders from analysis are off by default
- **Decision:** `auto_paper_from_analysis = false` per portfolio. When on, an approved Binance
  analysis creates **at most one** paper order (unique `analysis_run_id`). Manual paper orders
  (admin) are always possible.

<a id="d-18"></a>
### D-18 · ADR-0013 — ⏸ **Q5 not approved. Recommendation: REVISE (accept with an amendment)**

**What it decides** (`docs/adr/0013-freshness-simulation-integrity-provenance.md`, status
*Proposed*):
1. One freshness classifier with four states (`fresh`, `stale`, `market_closed`,
   `unavailable`). Only `fresh` is a price. Thresholds are per asset class and per symbol. The
   FX/metals calendar uses US DST rules. Future timestamps are `unavailable`.
2. The gateway reports the trade server's clock. `--server-offset-hours auto` infers the
   offset only when two liquid symbols agree.
3. Real analysis requires `fresh` quotes and current bars before any provider call.
4. `analysis_runs.simulated` (migration 0003, with backfill) is the authority for "not real
   AI". Statistics use `simulated = false`.
5. Pipeline: idempotent create, atomic `queued → running`, per-call thread and timeout, no
   retries, provenance, and `interrupted` without resume.
6. An approved risk check is not an execution permission (`execution_permitted: false`).
7. Readiness dimensions, with `unverified` where no free check can prove a state.
8. Build metadata captured at start-up; topology detection.

**Why it was proposed:** four defects found after Phase 2. (a) Server-local MT5 times looked
fresh, even on weekends. (b) Simulated outputs counted as real provider results. (c) There was
no idempotency, atomic claim, own timeout or crash recovery for paid calls. (d) The commit and
topology shown were misleading.

**Alternatives:** the ADR has **no alternatives section**, which is a gap in the record. The
implicit alternatives: trust broker timestamps as UTC (rejected by defect a); use a tz
database (rejected because Windows may lack `tzdata`); mark simulations only through
`data_origin` (rejected by defect b, since simulations on Demo bars have origin `demo`);
rely on SDK retries and timeouts (rejected because a retry is a second paid call).

**Existing dependencies:** it is already implemented and in use. Phase 2.5 commit `4d357b5`
contains `maq_api/services/freshness.py`, the gateway clock (`maq_mt5_gateway/clock.py`),
migration 0003, the analysis pipeline, `agent_probe.py` and `maq_api/services/runtime.py`. The
"Phase 2.5 additions" in `CLAUDE.md` and `AGENTS.md` state its rules as repository
conventions. Phase 3 builds on items 1, 3, 4, 5, 6 and 7.

**Consequences for Phase 3:** Binance analysis inherits fresh-only, current-bars, the
simulated authority, no-retry/no-resume and honest readiness. The Configuration Center adds
an `inference_tested` dimension, which extends item 7.

**Conflicts and compatibility risks:**
- *Asset class.* The ADR says thresholds are "per asset class" without saying how the class is
  determined. The implementation infers it from the **symbol name**
  (`freshness.py:49`, `:96`), including "crypto trades around the clock". That conflicts with
  the approved finding that 24/7 trading must never be inferred from a name (MT5 `BTC`/`ETH`
  are Grayscale ETFs).
- *Configuration.* Thresholds come from env vars (`MAQ_API_STALE_SECONDS[_MAP]`). The
  Configuration Center moves them to the DB per engine. That is an extension, not a conflict,
  as long as the env values remain the fallback.
- *Topology.* `single_host` / `split` detection is compatible with the approved
  Windows single-host deployment.

**Security implications:** positive. No stale or future data reaches a paid call. There are no
double charges, because nothing is retried or resumed. Readiness cannot overstate. The `auto`
offset fails closed: unverified offsets are labelled, and future timestamps stay
`unavailable`.

**Code changes needed to accept it:** none for items 1–8 as written: the code already does
this. The amendment below needs changes that are already planned for 3.3 (engine-scoped
classification in `freshness.py`) and 3.5 (D-12 label).

**Recommendation: REVISE.** Accept ADR-0013 with an amendment that (1) adds the missing
alternatives section above; (2) states that asset class and market session are **scoped to
the engine and come from provider metadata or operator configuration**, never inferred as
always-open from a symbol name (MT5 instruments follow the broker's schedule; Binance
instruments follow `exchangeInfo.status`); (3) records that name-based classification
remains only as a restrictive MT5 fallback until 3.3. **Status stays "Proposed"** until the
operator approves the amended text. ADR-0013 itself is not edited in this commit.

### D-19 · Deployment: Windows single host, loopback only — ✅ **Q6 approved**
- **Decision:** MT5 terminal, gateway, API, dashboard, Binance adapter, Codex CLI and Claude
  Code CLI run on one Windows machine as one OS user. All HTTP services bind to `127.0.0.1`.
  In Phase 3, `maq-api serve` **refuses a non-loopback bind** (fail closed, like the gateway's
  public-bind refusal). The Host allowlist is `127.0.0.1:<port>` and `localhost:<port>`
  (plus `127.0.0.1:5173` and `localhost:5173` for the Vite dev server).
- **Consequences:** the split topology (Mac API → Windows gateway) is not a Phase 3 target.
  The code keeps connection-scoped URLs and topology detection, so it is not ruled out
  (D-25).

### D-20 · Gemini and DeepSeek accounts are created disabled
- Migrated as accounts with `enabled = false`, so they are visible and configurable but never
  called until the operator enables them (admin, audited).

### D-21 · Provider CLIs run without a shell, as argument arrays, with process-tree termination
- **Decision:** replace `shell=True` (`agents/cli_agent.py:60-67`) with `shell=False`
  argument arrays built from a fixed per-provider template. Resolve the executable once, to an
  absolute trusted path. Validate every variable argument. Give the child an explicit
  environment. Kill the whole process tree on timeout. Map exit status and stderr to
  sanitized provider error categories. Details: SECURITY_AND_RISK §5.1.
- **Reason (verified in code):** besides injection, `subprocess.run(..., shell=True,
  timeout=...)` on Windows kills only `cmd.exe` and then calls `communicate()` with no
  timeout (CPython `subprocess.run`). That waits until the CLI grandchild exits, so the
  configured timeout is not enforced and the CLI can keep running (and consuming quota) after
  `_call_once` gives up. To be confirmed on the host (IMPLEMENTATION_PLAN §0.2, check 7).
- **Windows caveat:** npm-installed CLIs are often `.cmd` shims. Windows runs batch files
  through `cmd.exe` even with `shell=False`, so cmd parsing still applies to their arguments.
  The executable resolver prefers a native `.exe`. For a `.cmd` shim, it either runs the
  shim's target (`node.exe` + script) directly, or accepts the shim only with arguments limited
  to `[A-Za-z0-9._:/\\=-]` (no spaces, quotes, `% ! ^ & | < > ( )`). The prompt always goes
  through stdin, never on the command line (as today).

### D-22 · Legacy rows get an engine only from evidence
- **Decision:** migration 0006 adds `engine_id` (nullable) and `engine_evidence` to existing
  engine-scoped tables. `engine_id = 'mt5'` is set only where stored provenance proves an MT5
  source. Fixtures, synthetic simulations, unknown-origin cycle files and anything ambiguous
  keep `engine_id = NULL`, with the reason in `engine_evidence`. Unfiltered views and
  statistics behave as today. An engine filter never silently includes `NULL` rows. The rules
  and a read-only census query are in DATABASE_DESIGN §2.1.

### D-23 · `/health` becomes authenticated; a minimal public liveness endpoint is added
- **Decision:** `GET /api/v1/livez` → `{"status": "ok"}` only (no version, commit, components,
  errors or providers). `GET /api/v1/health` keeps its payload behind auth.
- **Reason:** `routes/system.py:132-182` returns recent ERROR/CRITICAL events, provider
  configuration details, commits and the schema revision. That is operational information an
  unauthenticated local caller should not get.

### D-24 · The built dashboard's static files are public; all data is behind auth
- **Decision:** `index.html` and its JS/CSS bundle are served without auth (they contain no
  data or secrets; `sourcemap: false`). Every `/api/v1` data route needs a session, so an
  unauthenticated browser sees only the login page.
- **Alternative:** gate the bundle with the session cookie (cookie `Path=/`). This adds
  complexity for no data protection. It can be revisited if the bundle ever embeds
  configuration.

### D-25 · Future multi-host deployment (designed for, not built)
- A dedicated server with remote gateways needs: (1) TLS on the API (a reverse proxy or
  uvicorn TLS), plus an explicit non-loopback bind switch that requires TLS and auth; (2) a
  configurable Host/Origin allowlist; (3) per-gateway HTTPS or a private overlay (the existing
  endpoint policy already allows Tailscale/private/https URLs) with one token per gateway
  connection; (4) CLI sign-ins on the API host (they belong to the API's OS user);
  (5) a KEK backend for a headless service account (a service-user keyring, or a future
  vault/KMS adapter behind the same `KekProvider` interface); (6) the existing rule of no
  hard-coded machine roles. Phase 3 keeps every one of these seams. None is enabled.
