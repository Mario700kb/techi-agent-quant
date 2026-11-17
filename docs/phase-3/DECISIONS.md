# Phase 3 — Decision Log

- Status: **Phase 3.1 final review, 2026-11-14.** The operator **approved** Q1 (auth), Q2
  (dependencies, with conditions), Q3 (read-only Binance keys), Q4 (paper defaults) and Q6
  (Windows single host, loopback). **Q5 (ADR-0013) is not approved**: see D-18. Decisions
  without a Q are proposals that the next subphase's ADR records.
- ADRs to write: 0014 (operator auth, credential store, CLI execution) at the start of 3.2,
  0015 (dual engine, Binance read-only, engine-scoped market classification) at the start of
  3.3, and 0016 (spot paper engine) at the start of 3.4.
  **Renumbered by Phase 3.1B:** 0014 is now the cloud-first deployment ADR (**Accepted** 2026-11-14), and
  the three ADRs above become 0015, 0016 and 0017 (PHASE_3_REVISED_ROADMAP §5).
- **Phase 3.1B update (2026-11-14):** the operator approved a cloud-first direction. The
  cloud decisions are **D-26 … D-44** at the end of this log. Their architecture was accepted
  with ADR-0014 at the Phase 3.1B closure, together with the operator's answers to OD-2, OD-4,
  OD-5, OD-6 and OD-7; this is not implementation authorization. D-19 is superseded as the production target, and D-03, D-05, D-06 and D-07 are
  amended. Each affected entry carries a "Phase 3.1B" note. The original text is kept
  unchanged for traceability.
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
- **Phase 3.1B note:** kept and amended by D-36 (`__Host-` cookie with `Path=/`, `Secure`
  always, client IP only from the trusted proxy, TOTP required before public exposure).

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
- **Phase 3.1B note:** superseded for the cloud by D-31. Headless containers have no OS
  keyring, so the KEK becomes a file provider (Compose secret). The envelope format, AAD,
  rotation, recovery export, "no plaintext fallback" and fail-closed behaviour are kept.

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
- **Phase 3.1B note:** `keyring` (+ `pywin32-ctypes`) is **withdrawn**: the file KEK provider
  (D-31) does not need it. `cryptography` and `argon2-cffi` stay, under the same conditions.
  `websockets` moves with Binance to 3.4. Cloud tools needing approval: CLOUD_OPERATIONS §7.3.
- **P3 note (2026-11-15):** the operator approved `cryptography` and `argon2-cffi` in principle
  for 3.2a. Versions, compatibility, licences and advisories are in DEPENDENCY_REVIEW_3_2A (D-45).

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
- **Phase 3.1B note:** this decision covers **local** CLI use only (Windows/macOS). The cloud
  image ships no CLI, and cloud AI accounts are API-key accounts (D-33).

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
- **Phase 3.1B note:** **superseded as the production target** by D-26 (cloud-first,
  accepted with ADR-0014 at the 3.1B closure). It remains the description of the current local/development setup and
  the MT5 fallback until the cloud MT5 link is accepted. Its "refuse non-loopback bind" rule
  is replaced by D-42.

### D-20 · Gemini and DeepSeek accounts are created disabled
- Migrated as accounts with `enabled = false`, so they are visible and configurable but never
  called until the operator enables them (admin, audited).

### D-21 · Provider CLIs run without a shell, as argument arrays, with process-tree termination
- **Decision:** replace `shell=True` (`agents/cli_agent.py:60-67`) with `shell=False`
  argument arrays built from a fixed per-provider template. Resolve the executable once, to an
  absolute trusted path. Validate every variable argument. Give the child an explicit
  environment. Kill the whole process tree on timeout. Map exit status and stderr to
  sanitized provider error categories. Details: SECURITY_AND_RISK §5.1.
- **Phase 3.1B note (2026-11-15):** reproduced on the Windows host by check 7 (19.2 s for a
  3 s timeout); see D-47.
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
- **Phase 3.1B note:** promoted to the target design. The seams map to D-30 (proxy TLS),
  D-36 (configurable Host/Origin), D-35 (tunnel per gateway), D-33 (no CLI sign-ins in the
  cloud) and D-31 (file KEK provider).

---

# Phase 3.1B — Cloud-first decisions

**Status: architecture accepted with [ADR-0014](../adr/0014-cloud-first-deployment.md) on
2026-11-14 (Phase 3.1B closure).** That acceptance covers the *architecture*, not
implementation, provisioning or deployment: each subphase still needs its own approval.

**Operator approvals recorded at closure (2026-11-14):**

| Open decision | Approved answer | Recorded in |
|---|---|---|
| OD-2 Region | **Frankfurt**; Binance reachability from the real VM is a mandatory, blocking test in 3.2b | D-27 |
| OD-4 Dashboard access | **Public HTTPS** + operator auth + **mandatory TOTP** + **IP restrictions** (allowlist during the dark launch; an admin network for sensitive actions afterwards) | D-36, D-44 |
| OD-5 KEK | **Protected host-file KEK** (not hardware-backed) | D-31 |
| OD-6 Backups | **Encrypted off-site PostgreSQL backups plus Linode VM snapshots** | D-38 (amended) |
| OD-7 Alert channel | **Email** | D-43 |

Still open, not needed before 3.2a: OD-1 (CLI in the cloud, by 3.6), OD-3 (WireGuard or
Tailscale, by 3.3; **closed 2026-11-15 by D-54: ZeroTier**), OD-8 (Windows PC or VPS, by 3.7), OD-9 (AI model and budget, by 3.6),
OD-10 (registry, by 3.2b), OD-11 (ADR-0013, by 3.4).

<a id="d-26"></a>
### D-26 · Cloud-first: one Linode VM, Docker Compose
- **Decision:** the production deployment is one Akamai Linode Compute Instance running a
  Docker Compose project. MT5 stays on a Windows host (D-34). There is no Kubernetes and no
  managed database initially.
- **Reason:** single operator, small load, a stateful single-process API. Managed DB and LKE
  add cost and surface without a requirement (LINODE_DEPLOYMENT_DESIGN §1).
- **Supersedes:** D-19 as the production target.

<a id="d-27"></a>
### D-27 · Region: EU, validated for Binance before use
- **Decision:** Frankfurt is the first candidate, with Milan or Stockholm as alternates. No
  US, Netherlands, UK or Toronto region until verified. The choice is final only after
  T-BINR-01 (public REST + WS reachability from the VM) passes.
- **Reason:** Binance's restricted-location list could not be verified during this review.
  Community reports show HTTP 451 from US and some datacenter IPs.
- **Consequence:** the operator's own account eligibility is a separate question that TECHI
  cannot verify. If the account is ineligible, the private-account feature stays off.
- **✅ Approved (OD-2, 2026-11-14): Frankfurt.** Binance access from Frankfurt is **not yet
  proven**. T-BINR-01 (public, no-key REST + WS reachability from the actual VM) is
  **mandatory in 3.2b** and runs before any work depends on the region. **A failure blocks
  Binance activation** (no Binance connection can be enabled, and 3.4 does not start) and
  triggers a region review: alternates Milan or Stockholm, decided by the operator. The VM is
  not provisioned in 3.1B.

<a id="d-28"></a>
### D-28 · VM size: Shared 4 GB, then 8 GB at the 3.6 gate
- **Decision:** Shared Linode 4 GB ($24/month) for 3.2–3.5. Resize to Shared 8 GB ($48)
  at the 3.6 gate or when a trigger fires (memory > 70 % steady, any OOM kill, CPU steal
  > 10 %, disk > 70 %).
- **Reason:** the estimated steady state is ≈ 1.0–1.6 GB and the peak ≈ 2.5–2.8 GB.
  Resizing up is easy; resizing down is not (LINODE_DEPLOYMENT_DESIGN §3–4).

<a id="d-29"></a>
### D-29 · Containers: proxy, api, postgres, one-shot migrate and backup
- **Decision:** the SPA is built into the api image. Market data, paper trading and analysis
  stay in the api process, which runs **one uvicorn worker**. There is no separate frontend,
  worker, scheduler or queue until the split criteria in DOCKER_TOPOLOGY §1.2 are met.
- **Reason:** the API's state is in-process, and containers created "for appearance" would
  need IPC that does not exist.

<a id="d-30"></a>
### D-30 · Only the proxy is public
- **Decision:** Caddy publishes 80/443 (automatic TLS, HSTS). No other service publishes a
  port. The Cloud Firewall admits 443/80, 22 from operator IPs and 51820/udp. PostgreSQL runs
  on an internal network.
- **Alternatives:** Traefik (needs Docker-socket discovery: rejected); nginx + certbot (two
  components for the same result).

<a id="d-31"></a>
### D-31 · KEK: host file through a Compose secret, behind a `KekProvider` interface
- **Decision:** the KEK is a 32-byte file in `/etc/techi/secrets/`, readable only by the api
  UID and mounted only into `api`. It never enters the DB, DB backups, images, env or logs.
  Recovery uses a passphrase-wrapped offline export. Sealed mode (not chosen under OD-5) and
  an external KMS remain possible later behind the same interface.
- **Supersedes:** D-05 for the cloud (no OS keyring in headless containers).
- **✅ Approved (OD-5, 2026-11-14): protected host-file KEK.** This is an approved initial
  architecture and **not** hardware-backed key protection: root on the VM, or a VM snapshot
  (D-38), can read it. Ownership, access, rotation, recovery, replacement and reboot
  behaviour: CLOUD_SECURITY §4.3. Compose file-secret permission behaviour must be verified
  **before** implementation relies on it (CLOUD_SECURITY §4.6, T-SEC-C02). Sealed mode stays a
  possible later upgrade, not the initial design.

<a id="d-32"></a>
### D-32 · Secrets are files, never environment variables
- **Decision:** `*_FILE` settings exist for every secret, and env carries only non-secret
  configuration. A test asserts that `docker inspect` shows no secret value.
- **Reason:** env is visible via `docker inspect`, `/proc/<pid>/environ` and child processes.

<a id="d-33"></a>
### D-33 · Cloud AI runtime: official APIs with API keys
- **Decision:** Anthropic Messages API (official `anthropic` SDK, approval at 3.6), OpenAI
  API (existing `openai` SDK) and the existing NVIDIA adapter. `max_retries=0`, one timeout,
  usage and cost recorded, per-account budgets. Subscription-authenticated CLIs are **not**
  used in the cloud, and no CLI credential is copied or collected. CLIs remain supported
  locally (D-07, D-21).
- **Reason:** both vendors document API keys as the default for automation. Anthropic's terms
  direct products and services to API keys. Subscription sign-ins on a server cannot be
  provisioned without copying sign-in state, and their spend is opaque (CLOUD_AI_RUNTIME §2–4).

<a id="d-34"></a>
### D-34 · MT5: existing Windows gateway (preferred), Wine PoC (experimental)
- **Decision:** the production candidate is Option A (existing gateway + terminal on the
  operator's Windows PC first, a Windows VPS if availability falls short). Option B1 (the
  gateway under Wine) is a time-boxed PoC on a disposable VM with explicit acceptance
  criteria. Option C (direct broker API) is not feasible for MetaQuotes-Demo.
- **Consistent with:** ADR-0004.

<a id="d-35"></a>
### D-35 · MT5 link: host-level WireGuard
- **Superseded by [D-54](#d-54) (2026-11-15): the transport is ZeroTier.** Text below kept for traceability.
- **Decision:** `10.77.0.0/24`, with the Windows peer initiating (no inbound port on
  Windows). The gateway binds to its tunnel address, and the bearer token stays.
  `endpoint.py` learns the tunnel CIDR. Tailscale is the alternative (OD-3). The
  outbound-gateway WSS design is rejected (a large new code path and a new public endpoint).

<a id="d-36"></a>
### D-36 · Auth amendments for internet exposure
- **Decision:**
  - `__Host-techi_session` (`Secure; HttpOnly; SameSite=Strict; Path=/`).
  - TOTP (RFC 6238, implemented with stdlib `hmac`; no new dependency) plus recovery codes,
    required before 443 is opened to all addresses.
  - Client IP only from the trusted proxy.
  - Session list.
  - Re-auth with password + TOTP for credential actions.
  - Dark launch: 443 restricted to the operator's IPs until the security gate passes.
- **Note:** a QR code for TOTP enrolment needs a library (approval) or is skipped; the
  `otpauth://` URI and the base32 secret can be entered by hand.
- **✅ Approved (OD-4, 2026-11-14): public HTTPS + operator auth + mandatory TOTP + IP
  restrictions.** Required:
  - HTTPS enforced; secure cookies; CSRF; Host/Origin validation; rate limiting.
  - Restricted administrative access (D-44).
  - IP allowlisting during the dark launch.
  - No unauthenticated operational API.
  - No public detailed health endpoint.
  - No public Swagger UI.
  - An explicit trusted reverse proxy.

  Travel/network changes and the recovery procedure: CLOUD_SECURITY §2.8–2.10.

<a id="d-37"></a>
### D-37 · PostgreSQL is authoritative; one-time import at cutover
- **Decision:**
  - PostgreSQL is the cloud system of record; SQLite stays for dev/test.
  - History moves once, with `maq-api db copy`, into an empty DB at the source revision, after
    a local rehearsal, with full validation.
  - The pre-cutover cloud DB is disposable staging.
  - The engine backfill (D-22) runs after import, from evidence only.
  - `events.db`, cycle files and paper state are archived, not migrated.
  - No secret is exported from Windows.

<a id="d-38"></a>
### D-38 · Backups: age-encrypted `pg_dump` every 6 h to Object Storage
- **Decision:**
  - RPO 6 h, RTO 4 h (full VM loss) or 30 min (app error).
  - age public key on the VM, private key offline. Retention 7 d / 35 d / 12 m.
  - Heartbeat alert.
  - Monthly restore drill.
  - ~~Linode Backups off initially~~ (Phase 3.1B recommendation, superseded at closure).
  - PITR (WAL archiving) later.
- **✅ Amended by operator approval (OD-6, 2026-11-14): encrypted off-site backups PLUS
  Linode VM snapshots.**
  - The Linode Backups add-on is enabled in 3.2b as an **additional** layer. The age-encrypted
    off-site dumps stay the **authoritative, independent** database recovery path.
  - The earlier "off" recommendation is kept above for traceability. It is reconciled in
    CLOUD_OPERATIONS §2.3: snapshots contain the database files **and** the KEK and other
    host secrets together, and they are protected only by the Linode account.
  - Linode snapshots are file-level, and Linode warns that database files can be captured in
    an unclean state. A local pre-snapshot `pg_dump` is therefore taken before the backup
    window, and snapshot recovery is not counted as a database recovery until a drill proves it.
  - **No RPO/RTO is guaranteed before a restore drill passes.** Nothing is enabled in 3.1B.

<a id="d-39"></a>
### D-39 · CI builds and scans; deployment is manual
- **Decision:**
  - New CI jobs: PostgreSQL migration round-trip, image build with reproducibility, image
    scan + SBOM, dependency audit, secret scan, compose/Caddy validation.
  - Images are deployed by digest after operator approval.
  - No auto-deploy and no Watchtower.
  - `main` **must be** protected before any merge. Verified 2026-11-14: `main` was NOT
    protected.
  - **Update 2026-11-15:** GitHub ruleset **27285875** "Protect main (P6)" is active. It
    targets exactly `refs/heads/main` with:
    - PR required (0 approvals, so a sole maintainer is not locked out);
    - the five CI checks required, with "up to date" enforced;
    - deletion and force-push blocked;
    - an empty bypass list (`current_user_can_bypass: never`).

    `techi/development` is unaffected. Verified via the GitHub API (P6 PASS). Enforcement on
    this private repository has **not yet been exercised** by a real protected-branch
    operation.
  - The default `require_extra_approval_for_unattributed_changes: true` has no effect at 0
    required approvals, per GitHub docs. Analysis: PHASE_3_REVISED_ROADMAP §4.1.
  - Nothing is pushed or merged in 3.1B.

<a id="d-40"></a>
### D-40 · Roadmap restructure
- **Decision:** 3.1B → 3.2a (local foundation & security) → 3.2b (provisioning) → 3.3
  (Configuration Center + **MT5 link** + cutover) → 3.4 Binance → 3.5 paper → 3.6 AI → 3.7
  MT5 hardening + Wine PoC → 3.8 production readiness. Every subphase needs approval.
- **Reorderings:**
  - The MT5 link moves to 3.3, so the cutover does not remove MT5 analysis.
  - The Binance region check moves to 3.2b.
  - TOTP moves into 3.2a.
  - The VM resize happens at 3.6.
  - Details: PHASE_3_REVISED_ROADMAP.

<a id="d-41"></a>
### D-41 · The legacy loop stays Windows-local
- **Decision:** `scripts/run_loop.py`, the legacy MT5 executor and the cycle-file writer
  are not part of the cloud. The cloud api runs with cycle/paper-file ingest disabled. The
  kill switch in the cloud is a file on the state volume and governs paper entries; broker
  writes remain locked in code.

<a id="d-42"></a>
### D-42 · `maq-api serve` bind policy
- **Decision:**
  - Loopback by default.
  - A non-loopback bind is allowed only with `--behind-proxy`, which refuses to start unless
    an admin exists, `MAQ_API_ALLOWED_HOSTS` is set and `MAQ_API_TRUSTED_PROXIES` is
    non-empty.
  - Without the flag, a non-loopback bind is refused.
  - `--workers > 1` is refused while state is in-process.
- **Replaces:** the "refuse any non-loopback bind" rule of D-19 (a container must listen on
  its network interface for the proxy to reach it).

<a id="d-43"></a>
### D-43 · Alert channel: email
- **✅ Approved (OD-7, 2026-11-14).**
- **Design** (CLOUD_OPERATIONS §5.1):
  - A host-level alert agent (systemd timer, not a container, no Docker socket inside any
    container).
  - App alerts written by the api to an outbox on the state volume.
  - Delivery through a transactional email provider's **HTTPS API**, because Linode restricts
    outbound SMTP ports 25/465/587 on some new accounts until Support lifts the restriction.
  - A send-only provider key as a host secret file.
  - De-duplication and rate limits; a spool with retries for delivery failures.
  - An external uptime monitor and Linode's own account emails as independent paths for
    "the whole VM is down".
- **Not done in 3.1B:** no provider account, no configuration, no email sent.

<a id="d-44"></a>
### D-44 · Administrative access restrictions and travel access
- **Decision:**
  - SSH is admitted by the Cloud Firewall only from allowlisted operator addresses, and is
    always reachable through WireGuard.
  - After the dark launch, `manage_credentials`, `manage_operators` and security settings
    additionally require an **admin network**: a client IP in the allowlist file, or an
    operator WireGuard peer (`10.77.0.0/24`).
  - Travelling operators use their WireGuard peer (laptop/phone). Allowlist entries can carry
    an expiry.
  - Recovery never weakens authentication: no email reset, no "disable TOTP" switch, no
    bypass variable. Resets need host access, which itself needs SSH keys + WireGuard, or
    Linode Cloud Manager with Linode 2FA.
- **Details:** CLOUD_SECURITY §2.8–2.10.

<a id="d-45"></a>
### D-45 · Phase 3.2a dependencies (P3)
- **✅ P3 APPROVED / PASS (operator, 2026-11-15).** Runtime dependencies (approved in
  principle the same day, then explicitly):
  - `cryptography>=50.0.2` (≥ 50.0.0 is the security floor).
  - `argon2-cffi>=25.1.0`.
  - Transitive `argon2-cffi-bindings` locked at 26.1.0 while 26.2.0 is younger than 7 days.
  - Added to `packages/maq-api` only, in 3.2a, with the lockfile regenerated then.
- **Excluded:** `keyring` from the headless cloud deployment.
- **CI/security tools: approved (operator, 2026-11-15),** as listed in
  DEPENDENCY_REVIEW_3_2A §2:
  - `pip-audit` in the dev group.
  - The `gitleaks` binary with a verified checksum; not the action, which has a proprietary EULA.
  - Grype via `anchore/scan-action` pinned by SHA. Trivy is not recommended after the March
    2026 tag compromise, CVE-2026-33634.
  - The built-in `docker buildx`.
  - The `postgres` image pinned by digest.
- **Not approved:** Trivy (not proposed).
- **Conditions kept (DEPENDENCY_REVIEW_3_2A §2):** exact version constraints, actions pinned by
  commit SHA, images by digest, binary checksums, compatibility and advisory re-checks, and the
  7-day release-age rule, all before implementation. A failed check blocks the addition.
- **Not done:** nothing installed; no dependency or lockfile changed. Phase 3.2a is not
  authorized by this approval.

<a id="d-46"></a>
### D-46 · P4 evidence: Windows dashboard database backed up and censused
- **Recorded (operator-reported, 2026-11-14):**
  - Backup `p4-20261114T233202Z` (SHA-256 `de913c8c45e7005c2913c6505f93df51e14e1eb3fabf2c07e0a13c2291f3960f`).
  - Source SHA-256 `8d150dfb9218e5450c3093c17f74edaa45426d71e5ed5ebb63032972d9737aaf`,
    unchanged before and after.
  - Integrity `ok`, 0 FK violations, revision `0003` (= code head).
  - Census in PHASE_3_1B_CLOSURE_REPORT §3.
- **Consequences:**
  - All 3 analysis runs are offline simulations (`simulated = 1`) on `mt5-gateway` DEMO data.
    They are never counted as real AI, and there is no trading history.
  - The D-22 evidence rules cover every combination found: runs, snapshots and broker status
    map to `mt5`; no `unrecorded` rows are expected.
  - Provenance fields are carried unchanged through the PostgreSQL copy.
  - The backup's reported empty WAL companion is checked during the T-MIG-05 rehearsal, on a
    copy. No database file is deleted or rewritten.

<a id="d-47"></a>
### D-47 · P7 evidence: D-21 reproduced; per-CLI Windows handling required
- **Recorded (operator-reported, 2026-11-14):**
  - `shell=True` + `run(timeout=3)` returned after 19.2 s, i.e. the timeout was not enforced.
    **D-21 is reproduced.**
  - `Popen` + `taskkill /T /F` returned after 3.2 s with no leftover process.
  - Codex resolves to the npm shim `codex.CMD` (the `.cmd` policy applies; PowerShell would
    pick `codex.ps1`).
  - Claude resolves to the native `claude.EXE`.
- **Consequences for 3.2a (M2):**
  - Remove `shell=True`.
  - Resolve one explicit executable per CLI.
  - Implement the Job Object kill, with the `taskkill /T /F` fallback proven here.
  - Capture the `codex.cmd` shim content read-only before deciding between running its target
    directly and the strict argument allowlist.
  - A `--version` success is not evidence of model access.

<a id="d-48"></a>
### D-48 · Phase 3.2a: M1–M8 authorised (local only); M0-D2 … M0-D7 decided
- **Recorded (operator, 2026-11-15, in the implementation session):**
  - **M1–M8 are authorised** for local implementation, tests and documentation only. Not
    authorised: commits, pushes, merges, PRs, Linode or any cloud resource, the Windows MT5
    gateway, broker writes (`BROKER_WRITES_LOCKED = True` stays), paid AI inference, changes
    to GitHub branch protection.
  - **M0-D2 approved:** `pip-audit` 2.10.1 runs as an isolated, hash-pinned CI tool outside
    `uv.lock` and audits the `uv export --frozen` requirements with
    `--disable-pip --require-hashes --strict`.
  - **M0-D3 approved:** the SHA-256-pinned `anchore/grype` v0.121.2 release binary, with
    `GRYPE_DB_REQUIRE_UPDATE_CHECK=true`, `--fail-on critical` and expiring waivers. Not
    `anchore/scan-action`.
  - **M0-D4 decided:** PostgreSQL major 18. **18.6** (`18.6-bookworm`, index digest
    `sha256:f1ea2a1a…294c5`) is allowed **only for throwaway CI and test containers**. Local
    Compose and the migration rehearsal require **18.7**, verified (release, image digest,
    7-day rule on or after 2026-11-19). Until then they are marked BLOCKED and fail closed.
  - **M0-D5 approved:** `python:3.13-slim-bookworm`, a `node` LTS slim image (build stage
    only), `ghcr.io/astral-sh/uv` and `caddy:2-alpine` (local 3.2a use), all official and
    digest-pinned; no `busybox`.
  - **M0-D6 approved:** M4 = schema-free crypto core; M5 = operator auth + migration **0004
    `operator_auth`** (`operators` → `operator_sessions` → `operator_recovery_codes` →
    `credentials` → `config_audit_events`); 0005 `config_center` is 3.3-only; no
    `operators → credentials` FK.
  - **M0-D7 approved:** the nine-criteria security-fix exception of ADR-0015 §16, never
    automatic.
  - **M0-D8:** ADR-0015 stays **Proposed** until the operator's review at M8.
  - **M0-D1** (GitHub CLI default repository) is an operator action and is not taken here.
- **Consequences:** DATABASE_DESIGN §2–3, CLOUD_DATABASE_MIGRATION §3 and DOCKER_TOPOLOGY are
  amended to match M0-D6 and the PostgreSQL 18 volume layout (ADR-0015 §14–15).

<a id="d-49"></a>
### D-49 · B-OP-1 resolved: api Python base switched to `python:3.13-slim-trixie`
- **Recorded (operator, 2026-11-15):** a narrowly scoped local remediation of B-OP-1 is
  authorised. No waiver is approved; no commit, push, workflow run, Linode, production database,
  AI inference or broker write.
- **Decision:** the api image (`docker/api/Dockerfile`, `PYTHON_IMAGE`, used by the `build` and
  `runtime` stages) uses the Docker Official Image `python:3.13-slim-trixie` pinned by index
  digest `sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90`
  (index pushed 2026-11-08, so it meets the 7-day rule on 2026-11-15; linux/amd64
  `sha256:48d88481…4a20` and linux/arm64/v8 `sha256:7e9b0661…1720` created 2026-11-05;
  Python 3.13.18, Debian 13.7, glibc 2.41). This replaces the M0-D5 approval of
  `python:3.13-slim-bookworm` for the api image only. The Node build stage, uv, Caddy and the
  PostgreSQL/backup images are unchanged (PostgreSQL stays on B-OP-2).
- **Why:** with the 2026-11-15 Grype DB the bookworm base still has 3 Critical findings that
  Debian will not fix (CVE-2026-5450 in `libc6`/`libc-bin` 2.36-9+deb12u14; CVE-2025-7458 in
  `libsqlite3-0` 3.40.1-2+deb12u2). The trixie image has none, and 19 High CVEs instead of 23.
  The High findings were reviewed one by one
  ([implementation report §12](PHASE_3_2A_IMPLEMENTATION_REPORT.md#12-b-op-1-remediation-2026-11-15)).
- **Consequences:** the Grype gate passes locally on amd64 and arm64 with an empty waiver file.
  The `zlib1g` fix (`1:1.3.dfsg+really1.3.1-1+deb13u1`) is picked up by the next official base
  digest, once it meets the 7-day rule; no `apt-get` step was added, so builds stay reproducible
  from pinned digests. `tests/test_ci_security.py` pins the digest.

<a id="d-50"></a>
### D-50 · CI evidence for `669869b` (B-CI-1, B-SEC-1, W-1); review R3 findings awaiting the operator
- **Recorded (evidence, verified from the GitHub API and job logs on 2026-11-15; not an operator
  decision):** on `techi/development` @ `669869bc076e194a699de575b7c39735c4cafa90`, CI run
  [43711666056](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666056) and
  Security run [43711666099](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666099)
  completed **success**, every job green. This includes Windows `windows-latest` tests
  (1136 passed / 16 skipped = **W-1**), T-SEC-C02 on native Linux, migrations and API on
  PostgreSQL 18.6, and Grype v0.121.2 with **0 Critical, 61 High (Debian OS packages), 0
  waivers**. The previous Security run 43711065371 on `a8d730b` failed on the flaky check that
  `669869b` fixed.
- **Consequences:** B-CI-1 and B-SEC-1 are resolved for `669869b`; B-WIN-1 is reduced to the
  host checks W-2 … W-7. Review R3
  ([implementation report §13](PHASE_3_2A_IMPLEMENTATION_REPORT.md#13-final-independent-review-r3-2026-11-15-on-669869b))
  fixed R3-1 … R3-10 locally, **uncommitted**. Accepting them, the ADR-0015 revision (§13.5) and
  the PostgreSQL 18.7 bookworm/trixie choice (§13.6) are **open operator decisions**. Nothing
  here authorizes a commit, deployment or real-data migration.

<a id="d-51"></a>
### D-51 · Windows host checks W-3 … W-7 on `54feac1` (B-WIN-1); `serve --port` origin defect
- **Recorded (evidence, 2026-11-15; operator-run on the Windows host, not an operator
  decision):** host `<windows-host>\<api-user>`, Windows 10 build 19045, `techi/development`
  fast-forwarded from `669869b` to `54feac1b9d1b16d50843aeb8c9aea3532e39064a` (the commit with
  green CI run 43722408086 and Security run 43722408084), working tree clean.
  - **W-7 Verified PASS** (raw output supplied): isolated database migrated to `0004`, isolated
    KEK, throw-away operator, dashboard rebuilt, sign-in with mandatory TOTP enrolment, free
    Agents probe (no prompt), cleanup (port 8765 not listening, `C:\techi-w7` removed). Real
    database `logs\techi_dashboard.db`: SHA-256 `8D150DFB…7AAF` before and after (equal to the
    P4 source hash, D-46); read-only revision `[('0003',)]`; `-wal` unchanged at 4,177,712 bytes
    and its 12:23/12:31 AM timestamps (only `-shm` changed, from the read-only opens);
    `git status --short` empty.
  - **W-3, W-4, W-5, W-6 Reported PASS** (operator summary; the per-check script output was not
    supplied, so the W-3 mode and the W-2 hashes are not independently cross-checked).
  - W-8 (paid inference) not run, by rule.
- **Finding F-W7-1 (Low, fails closed):** `maq-api serve --port N` passed `N` only to Uvicorn.
  `create_app` re-reads `ApiSettings` from the environment, so `ApiSettings.port` stayed 8000
  and `HostOriginGuard` accepted only `http://{127.0.0.1,localhost,[::1]}:8000`. Every POST on
  port 8765, the sign-in included, got `403 origin_refused`. The W-7 run used
  `MAQ_API_PORT=8765`. **Fixed locally (uncommitted):** `serve` sets `MAQ_API_PORT` for the app
  and refuses a port outside 1–65535. Regression tests
  `test_web_security.py::TestBindPolicy::test_port_option_reaches_the_origin_check` and
  `…::test_port_out_of_range_is_refused` fail on `54feac1` and pass with the fix. The W-7 guide
  now sets `MAQ_API_PORT` explicitly.
- **Lesson for later evidence:** for a SQLite database in WAL mode, the main file's hash alone
  does not prove that nothing was written. Record the `-wal` size and time (or its hash) next to
  it, together with a read-only revision query.
- **Consequences:** B-WIN-1 is closed for B7 on Windows, with W-3 … W-6 at *Reported* strength.
  Still open before any cloud work: B-OP-2 (PostgreSQL 18.7, eligible 2026-11-19 bookworm /
  2026-11-22 trixie), a native-Linux run of the real `compose.yaml` with backup **and** restore,
  B-REH-1, B-REV-1, B-ADR-1 (ADR-0015 stays Proposed), R3 A-1, and the 3.2b authorization.
  Phase 3.2a stays **NO-GO** for deployment. `BROKER_WRITES_LOCKED: Final = True` is unchanged.

<a id="d-52"></a>
### D-52 · Review R3 recommendations A-1 … A-4 implemented; native-Linux compose rehearsal automated
- **Recorded (operator instruction, 2026-11-15):** "continue with every phase to reach GO so
  that Linode can be prepared". This covers the remaining **local** 3.2a work. It does not
  authorize a commit, push, Linode resource, real-data migration (B-REH-1) or paid inference.
- **A-1 (audit chain):** migration **`0004a`** (`down_revision = 0004`; named so that 0005
  stays `config_center`, ADR-0015 §14). PostgreSQL: a `plpgsql` function and `BEFORE UPDATE OR
  DELETE` (row) and `BEFORE TRUNCATE` (statement) triggers. SQLite: `BEFORE UPDATE` and `BEFORE
  DELETE` triggers. All refuse with "config_audit_events is append-only". External anchor:
  `maq-api audit head` (`<id> <hash>`) and `maq-api audit verify-config [--anchor]` (exit 1 on a
  broken link, an edited row, an anchor mismatch or a missing anchor row). `backup.sh` writes
  `techi-<stamp>.anchor` (read before the dump). The new `restore.sh` and compose service
  `restore` restore into a **new** database only. Not covered: the owner role can drop the
  triggers. The anchor detects that, but only if a copy of it is kept away from the database
  host (3.2b: off-site, together with the encrypted backup).
  Side effect: deleting an operator with audit rows is now refused (the `SET NULL` FK would
  rewrite hashed rows). No code path deletes operators.
- **A-2 (image scans):** the Caddy image is scanned with `--fail-on critical`. The PostgreSQL
  CI image is scanned as a **report** (not a gate) until B-OP-2 pins 18.7. The report informs
  the bookworm/trixie choice, and the pinned image then moves into a gate.
- **A-3:** `serve --behind-proxy` refuses a `MAQ_API_ADMIN_NETWORKS` entry that is `/0` or not
  entirely private/loopback (WireGuard peers, D-44).
- **A-4:** the global failure delay is carried on `AuthError.delay` and slept in
  `routes.auth.error_response`, after the database session has committed.
- **Native-Linux rehearsal:** `tools/ci/compose-rehearsal.sh`, new Security job
  `compose-linux`. It covers the real `compose.yaml` with PostgreSQL 18.6 (CI-only) and synthetic
  secrets owned as in the runbook: migrate, admin, api + proxy healthy, refused sign-ins
  through Caddy, live triggers refuse UPDATE/DELETE/TRUNCATE, backup as UID 10001 with anchor,
  restore (existing target and live name refused), restored copy equal to the live one
  (trigger count, operators, events, chain digest), anchor verification, and an owner-level
  truncation caught by the anchor only.
- **Evidence (macOS arm64, 2026-11-15):** 1183 passed, 13 skipped; ruff, format, mypy strict
  (102 files), CI policy 0 violations. `packages/maq-api` on PostgreSQL 18.6 (throw-away):
  431 passed, 0 skipped. The rehearsal script passed end to end on Docker Desktop, with only the
  `sudo chown` lines removed. Linux UID semantics are therefore **Pending** until the first
  `compose-linux` run. Every container, volume and synthetic secret was removed afterwards.
- **Still open for GO:** commit + green CI (including `compose-linux`); B-OP-2 (on/after
  2026-11-19); B-REH-1 (T-MIG-05 on the P4 copy, operator authorization); B-REV-1 (human
  review); B-ADR-1 (ADR-0015 acceptance, now including 0004a); the 3.2b authorization.
  `BROKER_WRITES_LOCKED: Final = True` is unchanged.

<a id="d-53"></a>
### D-53 · Linode VM exists (Frankfurt); edge proxy is Nginx Proxy Manager instead of Caddy
- **Recorded (operator, 2026-11-15):** the operator created the Linode VM themselves. A
  read-only audit was run on it the same day. Nothing on the host was changed, and no TECHI
  component is deployed. This records facts and operator choices. It **does not** authorize
  Phase 3.2b, which still needs the GO items in D-52.
- **VM (audit 2026-11-15):** region **Frankfurt** (confirmed by the operator; closes the
  region part of OD-2). Ubuntu 24.04.5 LTS, kernel 6.8, **1 vCPU, 1 GB RAM /
  25 GB disk** (22 % used), 496 MB swap partition. Docker 29.9.3, Compose v5.7.1. The public
  IPv4/IPv6 are kept in the operator's notes, not in the repository.
- **Operator decisions:**
  1. **Plan size:** stays at 1 GB for now. Resizing to Shared 4 GB (D-28) is a later step.
     Until then the full stack (PostgreSQL + api + backup + proxy) is **not** expected to
     fit. Measured NPM resident memory: ~104 MiB.
  2. **Host hardening** (SSH, Cloud Firewall, fail2ban, reboot window) is the operator's
     own work, on their schedule. The existing `authorized_keys` must not be changed.
  3. **Edge proxy: Nginx Proxy Manager (NPM)** replaces Caddy as the TLS/ACME edge on the VM.
- **Gaps against LINODE_DEPLOYMENT_DESIGN §7:** the host does not yet meet the §7 baseline.
  The open items are listed in the operator's notes, not here, because this repository is
  public. All of them are re-checked before 3.2b exposes anything.
- **T-BINR-01 (HTTP part) PASS, 2026-11-15**, from the VM: `data-api.binance.vision`
  `/api/v3/ping`, `/api/v3/time`, `/api/v3/exchangeInfo` (BTCUSDT, ETHUSDT) and
  `api.binance.com/api/v3/ping` all returned **200**. The WebSocket part
  (`data-stream.binance.vision`) is still **Pending**.
- **NPM facts (as installed):** `jc21/nginx-proxy-manager`, not yet pinned (the version and
  digest are in the operator's notes until the pin lands in Git), runs outside the
  TECHI Compose project, processes as root in the container, admin UI on `127.0.0.1:81` only,
  volumes `npm_data` and `npm_letsencrypt`. No proxy host is configured yet.
- **Consequences: what the Caddy-based design assumed and NPM changes.** These must be
  resolved before 3.2b exposes the api:
  - **Forwarded headers (CLOUD_SECURITY §2.6, T-PROXY-02):** NPM's `proxy.conf` uses
    `X-Forwarded-For $proxy_add_x_forwarded_for`, so a client-supplied value is **appended
    to, not replaced**. The design's "replaced, not appended" premise no longer holds.
    The api applies uvicorn 0.54's `ProxyHeadersMiddleware` with the exact
    `MAQ_API_TRUSTED_PROXIES` list (`app.py`). That middleware walks the header right to left
    and returns the first untrusted address (checked in the installed source), so with NPM
    as the single trusted hop a spoofed leftmost value should be ignored. This is still
    **unverified end to end**. T-PROXY-02 must be rewritten for NPM and pass, because rate
    limiting and the admin-network check (D-44) depend on the client IP.
  - **Topology: ✅ (b) NPM → api directly (operator, 2026-11-15).** (a) NPM → Caddy → api was
    recommended because it changes less of what 3.2a tested. The operator chose (b) instead:
    one hop and one proxy to operate. In the cloud, Caddy leaves the stack and the
    `proxy` service is not started on the VM. `compose.yaml`'s Caddy stays the **local / CI**
    proxy, so the 3.2a evidence and the `compose-linux` rehearsal are unchanged and remain
    evidence for the api only, not for the cloud edge.
  - **Caddy duties now configured in the NPM proxy host** (SSL tab + Advanced tab). 3.2b
    verifies each one:
    | Duty (was Caddy) | NPM setting |
    |---|---|
    | Only the allowed host reaches the api (others 421/400) | one proxy host for the domain only. NPM *Default Site* = "No response (444)" or 404, never forwarding. `TrustedHostMiddleware` stays |
    | TLS, ACME, 80 → 443 | Let's Encrypt certificate, *Force SSL*, HTTP/2 |
    | HSTS `max-age=31536000; includeSubDomains` | *HSTS Enabled* + *HSTS Subdomains* (no `preload` until the domain is stable) |
    | Request body ≤ 1 MB | Advanced: `client_max_body_size 1m;` (NPM default is `2000m`) |
    | Header / body / 60 s response timeouts | Advanced: `client_header_timeout`, `client_body_timeout`, `proxy_read_timeout 60s`, `proxy_send_timeout 60s` |
    | No `Server` version | `server_tokens off` (already in NPM's `nginx.conf`) |
    | Access log without `Authorization`, `Cookie`, `X-CSRF-Token` | NPM's default log format records none of them. Do not add a custom format that does |
  - **Forwarded headers:** NPM appends to `X-Forwarded-For`, and the api's right-to-left
    parsing (above) is the control. NPM's `proxy.conf` is included inside its generated
    `location` blocks, so a server-level `proxy_set_header` in the Advanced tab would not
    override it (nginx inheritance). T-PROXY-02 is therefore defined against the append
    behaviour.
  - **Network path:** NPM runs outside the TECHI Compose project. It joins the external
    `edge` network with a fixed address (`docker network connect --ip <addr> edge
    nginx-proxy-manager`, or the same in NPM's own compose file), forwards to `api:8000`, and
    `MAQ_API_TRUSTED_PROXIES` is exactly that address (§2.6). The api still publishes no port.
    **To verify (T-ADM-02):** client source addresses reach NPM unchanged, for IPv4 **and
    IPv6**. Behind `docker-proxy` an IPv6 client can appear as the bridge gateway, which
    would defeat the per-IP limits and the admin-network check, so the §7 daemon setting
    `"userland-proxy": false` is required (applied 2026-11-15, see below).
    Because NPM sits on `edge`, the `DOCKER-USER` rule for the tunnel subnet (ZeroTier since
    D-54) must be narrowed
    from the `edge` subnet to the api's fixed address (T-NET-04: the gateway is unreachable
    from the proxy).
  - **Supply chain and state:** pin NPM by version and digest instead of `:latest`, and
    include the NPM image in the A-2 scan (`--fail-on critical`). The container runs as root:
    accepted, because it is the vendor image and has no Docker socket mount. It must never be
    given one. NPM's admin UI stays on `127.0.0.1:81`, reached only through an SSH tunnel, with
    its own strong credential kept in the password manager. NPM keeps its configuration in
    SQLite in `npm_data`, **not in Git**, so `npm_data` joins the backup scope and the
    proxy-host settings above are recorded in the 3.2b runbook. Certificates stay re-issuable.
  - **Docs updated for (b), 2026-11-15:** CLOUD_SECURITY §2.4–§2.7, DOCKER_TOPOLOGY §2,
    CLOUD_ARCHITECTURE (diagram and listeners), CLOUD_OPERATIONS (config backup, updates,
    cert expiry, `api.down`, CI `compose` gate, 3.2b dependency review), CLOUD_TEST_MATRIX
    (T-WEB-01, T-WEB-05, T-PROXY-02, T-PROXY-03, T-ADM-02), LINODE_DEPLOYMENT_DESIGN §3, §5,
    §7.
- **Applied 2026-11-15 (operator approval):** `/etc/docker/daemon.json` =
  `{"userland-proxy": false}` (validated with `dockerd --validate`),
  then `systemctl restart docker`. NPM came back by itself. `docker-proxy` no longer runs. **The
  client source address is now preserved**: NPM logged `[Client <operator IPv4>]` for a test
  request from the operator's Mac. **Side effect: 80/443 no longer answer over IPv6.** NPM's
  `proxy` network (compose project `/opt/docker/npm`) is IPv4-only, and without the userland
  proxy Docker cannot map a host IPv6 port to an IPv4-only container. Before the domain gets
  an AAAA record, either enable IPv6 on that network (`enable_ipv6` + a ULA subnet, so the
  client address stays visible) or publish only an A record. The rest of the §7 daemon
  settings (`live-restore`, log limits, `no-new-privileges`) are not applied yet.
- `BROKER_WRITES_LOCKED: Final = True` is unchanged.

<a id="d-54"></a>
### D-54 · Private network: ZeroTier instead of WireGuard (closes OD-3)
- **Decision (operator, 2026-11-15):** the VM ↔ Windows gateway link and the operator's
  private access path use **ZeroTier**, not host-level WireGuard. This supersedes D-35's
  transport. D-35 is kept unchanged for traceability. Everything layered *on top of* the
  tunnel stays: the gateway binds only to its tunnel address, the bearer token, DEMO-only,
  write 403, and `BROKER_WRITES_LOCKED`. The admin network (D-44) becomes the ZeroTier managed
  range. ADR-0014 ("MT5 … reached through WireGuard") needs an amendment when 3.3 starts.
- **What changes compared with WireGuard (MT5_CLOUD_OPTIONS §5):**
  - **No open inbound UDP port** on the VM or on Windows. Both sides connect out (UDP 9993).
    Packets go through ZeroTier's root/relay servers when a direct path is not possible. The
    Cloud Firewall rule `51820/udp` is **dropped**. Opening `9993/udp` is optional and only
    helps the path go direct.
  - **Third-party trust (new):** the network controller (ZeroTier Central, unless
    self-hosted) authorizes members and assigns their IPs. A compromised or malicious
    controller could add a member, or give a member the gateway's or an operator's tunnel
    IP. Mitigations, all required:
    1. ZeroTier account with 2FA, and the network set to **private** (manual member
       authorization).
    2. **Static IP per member** (VM, gateway, operator laptop/phone), with no auto-assign
       pool, and the member list recorded in the runbook.
    3. A **VM-side `iptables` filter on the `zt*` interface**: inbound only from the listed
       operator member IPs to 443, plus the established return traffic from the gateway, and
       nothing else. The `DOCKER-USER` rule lets only the api's fixed address reach the
       gateway IP.
    4. **Gateway identity no longer rests on our own key pinning.** The optional gateway TLS
       (`--ssl-certfile`, MT5_CLOUD_OPTIONS §5) becomes **recommended**, with the api pinning
       the gateway certificate. Without it, a rogue member holding the gateway's IP would
       receive the bearer token and could serve fake market data. Orders cannot follow from
       this (writes are locked), but paper results and analysis could be poisoned.
    5. Admin-network actions still require session + TOTP re-auth (D-44). Tunnel
       membership alone is never sufficient.
    A **self-hosted controller** removes the third party but adds a component to operate
    and back up. It stays an option. **Recommendation:** hosted Central with mitigations 1–5
    for now.
  - **Addressing:** one RFC 1918 `/24` that overlaps neither Docker's pools (`172.16.0.0/12`,
    `192.168.0.0/16` defaults) nor the operator's home LAN, replacing `10.77.0.0/24`. The
    concrete range is chosen in Central and recorded in the runbook. `MAQ_API_ADMIN_NETWORKS`
    stays private-only (A-3 accepts it).
  - **Code (3.3):** `services/endpoint.py` classifies RFC 1918 as `private_http` with the
    warning "unencrypted on this LAN". For the configured ZeroTier range that warning is
    wrong. 3.3 adds a configured "encrypted tunnel CIDR" (the same change D-35 planned for
    WireGuard). No code changes now.
  - **Host:** `zerotier-one.service` replaces `wg-quick@wg0`. It is installed from ZeroTier's
    signed apt repository, never `curl | bash`. It is a new host dependency under the D-06
    rules (version, advisories, 7-day age, recorded in the 3.2b dependency review). The
    member identity (`/var/lib/zerotier-one/identity.secret`) is a host secret, and like the
    WireGuard private key before it, it is regenerable: re-join and re-authorize.
  - **Observability:** `zerotier-cli info` (ONLINE) and `zerotier-cli peers` (the gateway's
    path DIRECT/RELAY and latency) replace `wg show`. `tunnel_down` fires when the gateway
    peer is not seen for > 3 min. A path stuck on RELAY is reported as a warning (latency).
  - **Travel / admin path (to design in 3.3):** how browser traffic reaches NPM with a ZeroTier
    source address. Options: split DNS for the domain to the VM's ZeroTier IP (the same
    certificate stays valid), or a managed route. The design must not route the ZeroTier
    underlay (UDP to the VM's public IP) into the tunnel itself. Until then the dark-launch
    rule applies: Cloud Firewall allowlist entries.
- **Unverified on 2026-11-15:** current ZeroTier Central plan limits and pricing, the client
  version and its advisories, and the licence of the current client release. All are checked
  in the 3.2b dependency review.
- **Docs updated (2026-11-15):** MT5_CLOUD_OPTIONS §5, CLOUD_SECURITY, CLOUD_OPERATIONS,
  CLOUD_ARCHITECTURE, CLOUD_TEST_MATRIX, DOCKER_TOPOLOGY §4, LINODE_DEPLOYMENT_DESIGN §7.
  The concrete WireGuard items (51820/udp, `wg-quick@wg0`, `wg show`, `10.77.0.0/24`) are
  replaced, and the rest carries a D-54 note.
- `BROKER_WRITES_LOCKED: Final = True` is unchanged.

### D-59 · G-7 closed with a derived edge image (official Caddy pin + zlib fix)
- **Decision (operator, 2026-11-16):** the edge/proxy runs a **derived image**,
  `docker/edge/Dockerfile`: the official, digest-pinned `caddy:2.11.8-alpine@sha256:f6228111…`
  with exactly one change, `apk add --no-cache --upgrade zlib=1.4-r0` (the Alpine-signed fixed
  build of CVE-2026-4738, Critical). This **reverses the R4 restriction** ("no derived image, no
  waiver") for this one image. Waivers stay forbidden: `security/grype-waivers.yaml` keeps
  `ignore: []`, and the gate stays `--fail-on critical`.
- **Why:** no official Caddy or Nginx image passes the gate (G7_REMEDIATION_REVIEW §5). The
  cause is `alpine:3.24.4`, which still ships zlib 1.3.2-r1 although 1.4-r0 has been in
  `v3.24/main` since 2026-11-06. Waiting (Option C) had no date and blocked every TLS edge.
- **Evidence (2026-11-16, pinned Grype v0.121.2, DB built 2026-11-16T06:30:54Z, 0 waivers):**

  | Image | Critical | High | Gate |
  |---|---|---|---|
  | official `caddy:2.11.8-alpine` (amd64) | 1 (zlib) | 4 | FAIL |
  | derived `techi-edge` (amd64) | **0** | 4 | **PASS** |
  | derived `techi-edge` (arm64) | **0** | 4 | **PASS** |

  The 4 Highs are Caddy's own Go modules (go-jose v3/v4 GHSA-mgcc-cww5-fp2q, x/net
  GO-2026-6860, klauspost/compress GO-2026-6865), identical in the official image. They are
  fixed only by a Caddy release, not by this image.
- **Rules:**
  - `CADDY_IMAGE` has **no default** in the Dockerfile. `compose.yaml` passes the one Caddy
    pin (`TestImagePinsHaveOneSource`), so a digest bump still reaches every file at once.
  - `ZLIB_VERSION` is exact. If Alpine replaces 1.4-r0, the build **fails** instead of
    installing an unreviewed version.
  - No other layer: no USER/ENTRYPOINT/CMD/COPY change
    (`test_edge_image_is_the_official_pin_plus_only_the_zlib_fix`). The container still runs
    as `10002:10002`, read-only, `cap_drop: [ALL]`.
  - CI `image-caddy` builds `techi-edge:ci` from the pin and scans **that** image.
  - The VM never builds: the overlays reset `build:` on `proxy`. For deployment, the edge image
    is built on the workstation for `linux/amd64`, scanned, and shipped like the api release.
- **Exit:** when an official Caddy digest with zlib ≥ 1.4-r0 passes the gate and the 7-day rule
  (D-06), `compose.yaml` goes back to `image: caddy:…@sha256:…` and `docker/edge/` is deleted.
  The G7_REMEDIATION_REVIEW §7 watch continues for that.
- `BROKER_WRITES_LOCKED: Final = True` is unchanged.

### D-60 · MT5/Wine image `techi-mt5`: Ubuntu 26.04 base, Wine 11 WoW64, Windows CPython 3.14 (P1 GO)
- **Decision (operator, 2026-11-17):** the MT5 gateway image of ADR-0016 Rev. 2 (Proposed) is
  `docker/mt5/Dockerfile`, built from the variant that passed P1 on the on-prem VM:
  - base `ubuntu:resolute-20261024.1@sha256:6a06111c…` (Ubuntu 26.04, the VM's own release).
    This is the one image not on the Debian 13 family (D-49): the Debian variant keeps a
    Critical `libxml2` finding (CVE-2026-6653, Debian wont-fix) that Ubuntu's libxml2 2.15 does
    not have;
  - WineHQ `winehq-stable`/`wine-stable` **11.0.0.0~resolute-1** from the signed WineHQ repository
    (key SHA-256 and fingerprint checked in the build). It is a single 64-bit WoW64 package, so
    there are no i386 libraries. **Wine 10.0 is NO-GO:** numpy's DLL calls the unimplemented
    `ucrtbase.crealf`, so MetaTrader5 cannot import;
  - **placeholder packages** (`Architecture: all`, `Multi-Arch: foreign`, version `99:0-techi1`)
    for `libgphoto2-6t64`, `libgphoto2-port12t64`, `libsane1` and `libasound2-plugins`. These
    are Wine's camera, scanner and ALSA-plugin features, which MT5 does not use; they pulled in
    curl, ffmpeg, poppler and libtiff, i.e. 52 of the 54 Critical findings of the untrimmed
    image;
  - Wine's runtime libraries are installed explicitly: fontconfig, freetype, the X extensions,
    dbus, png and gnutls. Without fontconfig, `explorer.exe /desktop` respawns until the pid limit
    (observed: 860 copies);
  - Windows CPython **3.14.10** embeddable (SHA-256 from python.org; 3.13.18 has no Windows
    binary, and 3.13.17 carries CVE-2026-115557). Its wheels are the locked `win_amd64` builds
    of `uv.lock` (`docker/mt5/requirements-win.txt`, generated by
    `tools/release/mt5_requirements.py`, `--require-hashes`, checked in CI).
- **P1 evidence (2026-11-17, the VM, `--network none`, cap_drop ALL, no-new-privileges, read-only
  root, default seccomp/AppArmor, 2 GiB):** 12/12 PASS.
  - wineboot 45 s;
  - Python 3.14.10, numpy 2.5.4, pydantic 2.14.2, fastapi, uvicorn and MetaTrader5 5.0.6231
    import;
  - `initialize()` without a terminal returns `-10003`;
  - uvicorn under Wine serves HTTP to a Linux client;
  - only the expected listener is open;
  - the gateway CLI exits 1 cleanly without a terminal;
  - everything still loads after the `Z:` drive is removed;
  - no seccomp/AppArmor denial.
- **Gate:** Grype (DB 2026-11-17, 0 waivers) shows **0 Critical** and 12 High: SQLite inside the
  Windows Python, Python and apt, all fixed upstream. CI job `image-mt5` builds and gates it.
- **Runtime design (code, not yet run against a terminal):**
  - `techi-mt5-supervisor` starts Xvfb (`-nolisten tcp`) → `terminal64.exe /portable` → the
    gateway (TLS, `--require-secret-files`, secrets as `\\?\unix\` paths because there is no
    `Z:`). Any exit stops the others. Exit 3 (non-DEMO) writes a sentinel that blocks every later
    start;
  - the terminal is installed into the `lv_mt5` volume by the `mt5-install` one-shot (installer
    SHA-256 required), never baked into the image;
  - `compose.onprem.mt5.yaml` (opt-in) adds the internal `mt5link` network (api + mt5 only) and
    `mt5egress`, file secrets (token ×2, DEMO password, TLS cert/key, CA), and no published port;
  - the gateway reads `MAQ_GATEWAY_TOKEN_FILE` / `MAQ_MT5_PASSWORD_FILE` (H2-F09 closed).
- **Still open before P2 runs:** the licence and broker-terms review (criterion 9, operator) and a
  fresh MetaQuotes-Demo account. Wine 11 may trigger MT5's anti-debugger check during
  installation; only P2 can show this.
- `BROKER_WRITES_LOCKED: Final = True`, `MANUAL_DEMO_WRITES_ENABLED = False` and
  `AUTO_DEMO_WRITES_ENABLED = False` are unchanged. ADR-0016 stays **Proposed** until P2/P3 pass
  and the operator accepts it.
- **Amendment 1 (operator, 2026-11-17): Wine devel 11.21 + the Windows 11 profile.**
  - **Why:** P2's first terminal install stopped. The Xvfb screenshot showed MetaQuotes' "A
    debugger has been found running in your system" dialog in `mt5setup.exe` under **Wine 11.0
    stable**, also with the Windows 11 profile; the installer waited 10 min and installed nothing.
    The network was fine (`download.mql5.com:443` reachable from `mt5egress`). MQL5 forum reports
    match: 11.0 fails on Linux, later Wine 11 releases work, and MetaQuotes recommends a current
    Wine 11 with the Windows 11 profile. No registry workaround is known. Wine 10 works for MT5 but
    breaks numpy (above).
  - **Evidence (2026-11-17, the VM, same hardening, fresh prefixes):** with **wine-devel
    11.21~resolute-1** and the Windows 11 profile, `mt5setup.exe /auto` installed the terminal in
    under a minute (339 MB, `terminal64.exe` 120 MB). In the same prefix, Python 3.14.10, numpy
    2.5.4 and MetaTrader5 5.0.6231 import. Grype gives 0 Critical. 11.22 was not used: it was under
    the 7-day rule.
  - **Change:** `docker/mt5/Dockerfile` installs `winehq-devel`/`wine-devel`, pinned exactly to
    `11.21~resolute-1`. `techi-mt5-supervisor` and `techi-mt5-install` set
    `HKCU\Software\Wine\Version=win11` (idempotent) before any MetaQuotes binary runs.
  - **Controls for a development branch:** the pin is exact and changes only by a rebuild, the CI
    gate and the P1/P2 checks. There are no automatic updates. Move back to a WineHQ stable 11.x as
    soon as one carries the fix. Whether the terminal's own login under 11.21 passes is P2's next
    check.
