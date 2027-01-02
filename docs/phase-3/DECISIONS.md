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

---

<a id="a0-register"></a>
# A0 / A2a.1 operator decision register (2026-11-28)

- **Status:** recorded 2026-11-28 in A2a.1 Stage 4 (documentation recovery). Decisions start as OPEN.
  A decision changes to APPROVED only when a written operator approval is cited next to it
  (date, wording or message, scope). A recommendation, a Lead "GO" or an agent report is never an approval.
- **Entries D-01 … D-60 above are unchanged.** D-55 … D-58 were never recorded in this log: they exist only as drafts
  in `H3_B_GOVERNANCE_DRAFTS.md` (listed below as open earlier decisions).
- **Baseline:** A0 Full System Audit = **CONDITIONAL PASS** (`work/a0-full-system-audit/21_A0_FINAL_ACCEPTANCE_REPORT.md`).
  PASS needs an explicit operator waiver of incidents I-01, I-03 and I-04. **No waiver has been granted.**
  *(Superseded: the waiver was granted on 2026-11-30; see "Record correction (2026-12-11)" under
  [Operator decisions 2026-12-11](#operator-decisions-2026-12-11).)*
- **At A0 (2026-11-28): production is unchanged by this section:** v03.5.0 (api commit 52ebfc2, gateway commit f397d0b, schema
  `0017_scheduler_context`); `BROKER_WRITES_LOCKED=True`, manual and automatic DEMO writes disabled
  ([GOVERNANCE](../GOVERNANCE.md#2-trading-locks)).
- **Numbering:** `OD-xx` here are the A0 operator decisions. They are not the Phase 3.1B `OD-1 … OD-12` (D-26 block)
  and not the v03.5.1 code constants `OD-P1 … OD-P5`.
- **Format per decision:** question · options · A0 recommendation · rationale · impact · dependencies · status.
  The text follows `work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md` and `operator_decisions.json`, with
  infrastructure detail reduced to a safe level. "Context" lines are added by A2a.1 Stage 4 and cite their evidence.
- **Security detail (S4-D2, approved 2026-11-28):** decisions about host security (OD-03, OD-04, OD-05, OD-32, OD-35)
  name only the category, the finding id and the restricted evidence. The full question text, options and context are
  in `work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md` and `operator_decisions.json` (local, restricted).
  The meaning of each decision and its OPEN status are unchanged.
- **Related:** risk register [SECURITY_AND_RISK](../SECURITY_AND_RISK.md), rules [GOVERNANCE](../GOVERNANCE.md),
  pending work `docs/PENDING.md`, roadmap `docs/roadmap/README.md`.

## Summary

| Id | Pri | Topic | Depends on | Status |
|---|---|---|---|---|
| OD-01 | P0 | Source preservation off the Mac | — | OPEN |
| OD-02 | P0 | Off-VM backups, audit anchor, retention | NAS (NFSv3) | DECIDED 2026-12-09 (off-VM copy live); **the operator disabled the off-VM (NAS) copy on 2026-12-13**; verified local backups only; **a real restore test is no longer a requirement (operator, 2026-12-22); it was never done**; [state 2026-12-19](#state-20261219) |
| OD-03 | P0 | Host remote access on the production VM (M-04) | — | CLOSED; verified removal |
| OD-04 | P0 | Host remote management on the production VM (M-05) | B (full RMM kept) | DECIDED 2026-12-09: residual risk accepted; token removed from the unit; platform token actions pending |
| OD-05 | P0 | AI-agent privileges on production | — | Existing access retained; privilege acceptance pending |
| OD-06 | P0 | Canonical hold-out boundary | — | **APPROVED A 2026-11-30** (implementation pending) |
| OD-07 | P0 | Hold-out custody and budget | OD-06 | OPEN; **narrow scope directed 2026-12-15** (AI Fusion 2.1): new XAUUSD quotes after the operator's approval of the activation plan, for the listed shadow experiments and S0 only. Effective only from that approval (`config_versions` `data_use_authorization`). **DECIDED 2026-12-27 for the A7 decision scorecard only** (protocol 5, new quotes from the first session after its registration). Historical protected data, custody and budget stay OPEN |
| OD-08 | P1 | Role of the hold-out | OD-06 | **DECIDED 2026-12-03** (B: pre-registered confirmation + forward PAPER; qualification gates G1–G5 are not bypassed) |
| OD-09 | P1 | Host of the research engine and hold-out evaluator | OD-07 | **DECIDED 2026-12-02**; **production Research Worker AUTHORIZED and INSTALLED 2026-12-04** on techi-bot (Docker; capacity checked); hold-out evaluator NOT covered |
| OD-10 | P1 | How v03.5.1 ships (split Part A / Part B) | — | OPEN |
| OD-11 | P1 | Single-operator approval policy (OD-P1 / OD-P4) | — | OPEN |
| OD-12 | P1 | 0.25 % default for AI-signal PAPER | OD-10 | OPEN |
| OD-13 | P1 | Rollback baseline replacing "F17 final safe point" | — | OPEN |
| OD-14 | P0 | R6.4.1 and W9–W13 | A (F-3 Fix A + F-4 + F-2, OFF by default) | DECIDED 2026-12-03 |
| OD-15 | P0 | W8 native artefacts | — | **DECIDED 2026-12-03** (A: secure the W8 native evidence and verify trial accounting; no financial qualification granted) |
| OD-16 | P1 | QA-01: G3 and drawdown latch semantics | — | **DECIDED 2026-12-02** (B: RESEARCH record-only latch, uncapped by declaration; DEPLOYMENT_PARITY keeps the live latch, every limit and G3 unchanged) |
| OD-17 | P1 | QA-03: trial count binding G4 | — | **DECIDED 2026-12-02** (A: combined program N_raw binding, never reset; family N and N_eff reported); **SUPERSEDED 2026-12-04 by OD-39** (N_raw kept, reported) |
| OD-18 | P1 | Reclassify the factory OOS window as seen data | — | **DECIDED 2026-12-02** (A: span register D/V/H/C; the factory OOS window is C, veto only; generator sees D only) |
| OD-19 | P1 | Next factory direction | OD-16, OD-17 | **DECIDED 2026-12-02** (retain and improve the factory with lessons, hypotheses, experiments, lineage and validation; no auto-promotion or activation) |
| OD-20 | P1 | Architecture for automated MT5 research | — | **DECIDED 2026-11-30** (Docker-first; no permanent Windows research VM). EA location for B6 still open |
| OD-21 | P1 | Windows research VM placement, edition, identity | OD-20 | **SUPERSEDED** by the OD-20 decision (no VM) |
| OD-22 | P1 | Separate DEMO account for Windows EA tests | — | **DECIDED 2026-12-03** (A: separate DEMO account, subject to verified identity and isolation) |
| OD-23 | P1 | AI-signal PAPER evaluation policy | OD-06, OD-07 | **APPROVED A 2026-11-30** (no live change) |
| OD-24 | P2 | Crypto AI PAPER | — | OPEN |
| OD-25 | P1 | Gateway time-offset defect D3 (deadline 2027-03-14) | — | APPROVED (A); **deployed 2026-12-18** with the primary gateway (`3423d23`); observe the DST switch of March 2027; [state 2026-12-19](#state-20261219) |
| OD-26 | P2 | Control Center delivery | — | **APPROVED 2026-11-30**: UI-1 development, release preparation and the controlled deployment of the exact rc2 image |
| OD-27 | P1 | Monitoring alert channel | — | **DECIDED 2026-11-30: email**; operator direction 2026-12-22: Telegram first (enabled the same day), email deferred |
| OD-28 | P2 | Confirm no REAL credentials on any TECHI terminal | — | OPEN |
| OD-29 | P2 | GitHub Actions billing | 2026-12-19 | DIRECTION GIVEN: full CI runs are made on GitHub (option A in effect); closure condition met (first manual run passed on 2026-12-19; CI on GitHub per push since 2026-12-20); recorded closure awaits the operator (AQ #15); [details](#od-29) |
| OD-30 | P2 | Formally close superseded phases | — | OPEN |
| OD-31 | P2 | ADR governance sync and uncommitted doc edits | — | OPEN |
| OD-32 | P1 | PostgreSQL owner / application role split | — | No written choice recorded; **the split is in production since 2026-11-30** (the api runs as `techi_app`, AQ #13); the entry stays open for the written record; [state 2026-12-19](#state-20261219) |
| OD-33 | P1 | Cost model the gates represent | — | **DECIDED 2026-12-03** (C: both modeled cost profiles in the register; Raw DEMO is the intended execution account; 7 USD/lot RT provisional) |
| OD-34 | P1 | 2018–2023 XAUUSD M1/tick export | OD-06 | **SUPERSEDED 2026-12-03** by the HistData acquisition where equivalent requirements are satisfied (A6 §9–§10) |
| OD-35 | P2 | Home dashboard access path | — | OPEN |
| OD-36 | P2 | Passkey (WebAuthn) sign-in on quant.techi.com.al | — | **APPROVED A 2026-11-30**; deployed with the 2026-12-01 releases; [state 2026-12-19](#state-20261219) |
| OD-37 | P1 | Multi-terminal decisions D-1..D-8 | OD-22, M-09 | **DECIDED 2026-12-02** (development scope); D-1 completed; production 0021 and the second terminal install need separate approvals |
| OD-38 | P1 | Mandatory cryptographic release signing | B-2 | **DECIDED 2026-12-04 (permanent)**: signing is NOT a deployment gate for TECHI Quant or TECHI Gold Bot; `release.py sign` stays optional |
| OD-39 | P1 | Trial accounting for G4 | OD-17 | **DECIDED 2026-12-04**: `techi-trial-accounting/2`: N_sel (selection trials) binds G4; N_raw (executions) immutable and reported; stress scenarios and technical reruns not selection trials; predefined representative Sharpe |
| OD-40 | P1 | Stage-specific qualification | OD-08 | **DECIDED 2026-12-04**: `techi-qualification-policy/1`: G4 diagnostic up to exploratory PAPER (non-executing), mandatory for formally qualified PAPER and controlled DEMO; G1-G3/G5 per stage; REAL prohibited; DSR 0.95 unchanged |
| OD-41 | P1 | Daily-return units | — | **DECIDED 2026-12-04**: one session calendar `xau-session-17ny/1` (17:00 New York close, Monday-Friday) and compounded equity returns for factory and research; annualization sqrt(252) |
| OD-42 | P1 | B3 wave 1 counting | OD-39 | **DECIDED 2026-12-04**: 6 selection trials (N_sel 19 -> 25) and 12 backtest executions (C2* gating + C3* stress; N_raw 271 -> 283) |
| OD-43 | P1 | rc-0002 corrective rules (timeframe resolution, documented holiday closures, outcome semantics, recovery) | OD-39, OD-41 | **IMPLEMENTED 2026-12-04 in v03.9.3-rc2** under the operator's corrective brief; in force from its approved deployment |
| OD-44 | P1 | Development learning eligibility (`techi-dev-lesson/1`) | OD-18, OD-39 | **IMPLEMENTED 2026-12-04**, in production since v03.9.4-rc1 (2026-12-04; reconciled 2026-12-30), under the operator brief "Development Learning Eligibility" |
| OD-45 | P1 | Unified architecture C1: research campaigns drive the existing factory generator | OD-39, OD-40, OD-44 | **IMPLEMENTED 2026-12-04 (C1)**, in production since v03.9.4-rc1 (2026-12-04; reconciled 2026-12-30); paid generation for research campaigns released by the operator with v03.9.4-rc2 |
| OD-46 | P1 | Feature freeze lifted for the next development wave | [freeze](../../AGENTS.md) | **DECIDED 2026-12-19**: steps 1 to 5 of [NEXT_ROADMAP_2026-12.md](../roadmap/NEXT_ROADMAP_2026-12.md) only (MT-1/CH-1, MD-1, MT-2, CH-2, MT-3); development, isolated tests, review and release preparation; no production deployment |
| OD-47 | P1 | Two MT5 terminals only | OD-37, OD-46 | **DECIDED 2026-12-19**: *****361 (Standard) serves Intraday PAPER, *****870 (Raw Spread) serves Scalping Experimental PAPER; each engine uses its own terminal's quotes, specifications, spreads and costs; independent portfolios; no failover between terminals; a third terminal, more RAM and another account are rejected; a new versioned Scalping protocol for *****870; the source of a running experiment never changes silently; Gold Bot stays assigned to *****870 with its own execution authority. See [ADR-0023](../adr/0023-two-terminals-two-engines.md) |
| OD-48 | P1 | Risk-based change classes A/B/C (P0) | AQ #15, OD-46 | **DECIDED 2026-12-21** (operator decision, P0): A UI and presentation, B research / analytics / internal API, C trading / risk / execution / database / authentication / locks / gateways / migrations; class C procedures, the locks, the hold-out and independent review of critical changes are unchanged; [details](#od-48) |
| OD-DATA-4 | P1 | 2010-2017 becomes development data | OD-18, OD-39 | **DECIDED 2026-12-23**, prepared, not active: HistData 2010-01 to 2017-11 without March 2013 is development only, for good; 2018-2021 and 2024-2025 are robustness; 2022-2023 stays validation; gates unchanged; [details](#od-data-4) |
| OD-49 | P1 | Scalping PAPER: the operator's own risk values (protocol 5) | OD-46, AQ #31 | **DECIDED 2026-12-23** (operator): the limits of 2026-12-19 stay with protocols 1 to 4; protocol 5 takes its risk limits from the operator's configuration only. Virtual account; every lock unchanged; [details](#od-49) |
| OD-52 | P1 | Scalping PAPER: a quicker trend and a checked entry (protocol 6) | OD-49, AQ #31 | **DECIDED 2026-12-24** (operator): PAPER only; it starts with the operator's activation; [details](#od-52) |
| OD-58 | P1 | Global AI assistant: tools, approvals, settings; which provider route | D-33, 3.1B OD-1 | **PARTLY DECIDED 2026-12-28** (operator): development approved; the provider route is OD-59; installed the same day; **open:** the review of the Figma states; [details](#od-58) |
| OD-59 | P1 | Claude for the assistant: the official program on the server with the operator's subscription | OD-58 | **DECIDED 2026-12-28** (operator): server-side Claude Code, no API key, no paid API use; installed the same day; **open:** the operator's sign-in; [details](#od-59) |
| OD-60 | P1 | AI Control Center: the research cycle, knowledge, recommendations and quotas from the one chat | OD-58, OD-59 | **DECIDED 2026-12-28** (operator): development approved with conditions; installed the same day (UTC) with v03.41.0-rc1 after the operator's separate approval; [details](#od-60) |
| OD-61 | P1 | First improvement cycle: the five recommendations of the assistant, audited and followed to a measurement | OD-60, OD-02 | **DECIDED 2026-12-29** (operator): one package, no change of risk, strategies, P1-2, the protected period or OD-07; installed the same day with v03.42.0-rc1 after the operator's separate approval; [details](#od-61) |
| OD-62 | P2 | Research intelligence, cycle 1: data inventory, L1 to L4, MFE/MAE, evidence first | OD-57 (stays), OD-07 (stays open) | **DECIDED 2026-12-29** (operator): developed in LAB; no historical run, collection or purchase; installed the same day (UTC) with v03.43.0-rc1 after the operator's separate approval; [details](#od-62) |
| OD-63 | P2 | Research access of the assistant (grouped reading, limit of tool calls) and a map of economic feasibility | OD-57 (stays), OD-07 (stays open) | **DECIDED 2026-12-30** (operator): part A installed the same day with v03.44.0-rc1; the map ran once as approved, a diagnosis; [details](#od-63) |
| OD-68 | P2 | Edge discovery, cycle 3: other information and longer histories | OD-57, OD-64, OD-67 (all stay) | **DIRECTED 2027-01-01** (operator): research in LAB, no change of production. Result: no qualified candidate, nothing to run; [details](#od-68) |
| OD-70 | P1 | Research method 3: three verdicts, one frozen candidate, a count of confirmations | OD-17, OD-39, OD-40, OD-44, OD-57, OD-DATA-4, OD-69 (all stay) | **DIRECTED 2027-01-02** (operator): developed and tested in LAB, **not activated**; one read of the trial statistics in production. **A approved 2027-01-02**: three verdicts, useful effect, power and criteria in every new LAB study; B to E not approved; [details](#od-70) |
| OD-69 | P1 | Audit of the research method | OD-17, OD-39, OD-40, OD-DATA-4, OD-68 (all stay) | **DIRECTED 2027-01-02** (operator): an audit, no change of criteria, no trial, no purchase. Of its four proposals the first was approved on 2027-01-02, the others were developed as OD-70 or are not approved; [details](#od-69) |
| OD-67 | P1 | Scalping: end of experiment P6, P7 as a technical experiment only, technical closure and research reorientation | OD-57 (stays), OD-65, OD-66 | **DIRECTED 2026-12-31** (operator): no new variants of breakout, pullback and reversion; documents, tests and packages. P6 stopped and the gateway installed on 2026-12-31. P7 activated by the operator the same day; [details](#od-67) |
| OD-66 | P1 | Scalping PAPER: the real state of the market instead of a list of holiday dates | OD-52, OD-65 | **DECIDED 2026-12-31** (operator): built for protocols 4 to 7, installed 2026-12-31 with v03.46.0-rc1; [details](#od-66) |
| OD-65 | P1 | Scalping PAPER: no entry at a price from before the decision (protocol 7), and three corrections of the data chain | OD-52, OD-64 | **DECIDED 2026-12-30** (operator: correct them before the final release); protocol 7 starts only with the operator's activation; [details](#od-65) |
| OD-64 | P2 | Intelligent Edge Discovery, cycle 2: ProScalping and Smart Intraday as two directions, edge before strategy | OD-07, OD-44, OD-57, OD-63 (all stay) | **DECIDED 2026-12-30** (operator): development without single technical approvals; T2 was approved on its own and ran once: **NO-GO**; installed 2026-12-31 with v03.45.0-rc2; [details](#od-64) |
| OD-57 | P2 | Closing general development; edge discovery, cycle 1 | OD-56, OD-07 (stays open) | **DECIDED 2026-12-27** (operator): one volatility run (**NO-GO**), research by mechanism first; no candidate; v03.38.0-rc2 installed, technical phase closed; [details](#od-57) |
| OD-56 | P2 | From general development to measuring value: a probability in every AI answer, one volatility check, no new modules | OD-07 (stays open), OD-55 | **DECIDED 2026-12-27** (operator): developed in LAB; no installation and no historical run; [details](#od-56) |
| OD-55 | P2 | Multi-asset: history export, 7 swap nights, first study written | OD-54 | **DECIDED 2026-12-27** (operator): export for internal research and the swap correction; the study was approved and run once the same day: **NO-GO**; [details](#od-55) |
| OD-54 | P2 | Research on six instruments (multi-asset), LAB | OD-50, OD-53 | **DECIDED 2026-12-27** (operator): developed in LAB; no historical run, export, installation or carry strategy; [details](#od-54) |
| OD-53 | P1 | Market, COMEX and decision intelligence: development | OD-07 (stays open), OD-51 | **DECIDED 2026-12-26** (operator): developed, then installed the same day with v03.37.0-rc1 and v03.37.1-rc1, market context on; no data purchase; [details](#od-53) |
| OD-51 | P1 | Intraday: usable NVIDIA answers, live entry rules in the prompt, a reserve plan | AQ #35, #38 | **DECIDED 2026-12-23** (operator): installed 2026-12-23 with v03.33.0-rc1; votes, quorum, thresholds and risk limits unchanged; [details](#od-51) |
| OD-50 | P3 | The dollar/silver intraday hypotheses are closed | AQ #38 | **DECIDED 2026-12-23** (operator): B and A each had one LAB run and failed (NO-GO); no variant is created, no further research cycle starts without the operator's decision; gates unchanged; [details](#od-50) |

Also OPEN, outside OD-xx: the **waiver of incidents I-01, I-03 and I-04** (A0 doc 21 §6, item 1). No waiver has been
granted (Stage 4 brief §1). Without the waiver, A0 stays CONDITIONAL PASS. *(Superseded: the waiver was granted on
2026-11-30; see "Record correction (2026-12-11)" under [Operator decisions 2026-12-11](#operator-decisions-2026-12-11).)*

## Decisions OD-01 … OD-36

<a id="od-01"></a>
### OD-01 · [P0] How is the local-only source (production, v03.5.1, EA R6.3/R6.4) preserved off the Mac?

- **Options:** A: push all branches + tags to the (now private) GitHub repo / B: encrypted git bundle to an off-site disk/NAS / C: both.
- **A0 recommendation:** C: encrypted bundle today (no push needed), then a private push once you lift the no-push rule.
- **Rationale:** Removes the single largest loss risk in minutes; the bundle respects the current no-push rule.
- **Impact:** Without it a Mac failure loses production source and all EA work.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D01, A2-D7, D-A8-04, D-A5-08).
- **Context (2026-11-28):** A2a.1 Stage 2 wrote an **unencrypted** external-disk copy (git bundles + archives; secret-bearing items excluded) and Stage 3 pushed 31 AQ and 7 Gold Bot branches to the private origins without force (Stage 4 brief §2). This covers option A and an unencrypted variant of B. Still missing: release tags and a restore-and-rebuild test (M-01 acceptance). The decision text itself (chosen option, whether an encrypted off-site copy is still wanted) is not recorded.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-02"></a>
### OD-02 · [P0] Where do off-VM backups and the audit anchor go, and with which retention?

- **Options:** A: NAS / second office machine via TECHI_OFFSITE_DIR / B: encrypted cloud object storage / C: removable disk rotated weekly.
- **A0 recommendation:** A now (keep-last 28 / keep-days 14), B later as a second copy.
- **Rationale:** Same-LAN copy is cheap and fast to restore; cloud adds disaster coverage.
- **Impact:** Today one disk failure destroys data and backups.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D09, A2-D7, OD-A6-5, D-A8-05).
- **Context (2026-11-28):** Production database backups still sit on the same virtual disk as the database (M-02). The A2a.1 external disk holds Mac-side source and documents; whether it holds any production backup set is NOT VERIFIED. An earlier operator deferral of the off-VM copy ("until we have a final", 2026-11-17) exists *(memory only)*.
- **Status: TEMPORARY LOCAL BACKUP APPROVED.** On 2026-11-28 the operator approved the
final temporary policy: Full Application Backup to `/var/backups/techi` nightly at 03:00 UTC,
five days of retention with verified cleanup and a two-set floor, plus read-only backup and
cleanup monitoring in the existing dashboard. This supersedes the earlier temporary schedule.
QNAP and cloud are deferred until software development is complete. The approval covers
implementation and targeted tests. Production activation and coverage acceptance require
separate approval and evidence. **OFF-VM BACKUP** and production disaster recovery remain pending.
[Deployment procedure](../../deploy/runbooks/disaster-recovery.md#temporary-local-backup-od-02).

- **Controlled activation preflight (2026-11-28):** The operator authorized Stage A for the
  backup service only. Activation stopped before changes because the full application inventory
  was absent. The old schedule remains active. Production activation requires a verified installed
  file and image inventory, a protected image recovery bundle or equivalent evidence, and approval
  naming backup candidate `d63b5fc`, digest
  `sha256:52532d0baa8bb2da205bd6c7288db40e79e42f2d90edee014aee67509d20d3cf`,
  and the host-tool OCI compatibility fix `4331e6d` under
  [release governance](../GOVERNANCE.md#4-release-governance). No new backup or cleanup preview ran. API/dashboard deployment, destructive cleanup, off-VM
  backup and production disaster recovery acceptance remain pending.

- **Blocker resolution (2026-11-28):** The 202-file inventory and running Compose and image
  identities validated. The separate AGE release-image archive passed SHA-256 and isolated
  exact-ID reload, including MT5. The operator confirmed that Caddy internal CA key custody
  has not been verified. Full recovery coverage and activation remain NO-GO. Preserve the
  six-hour timer until exact-candidate approval and required recovery custody are recorded.
  The scoped 03:00 UTC timer and report-only cleanup settings are prepared.
  [Deployment procedure](../../deploy/runbooks/disaster-recovery.md#temporary-local-backup-od-02).

- **Operator direction (2026-11-29):** Defer production activation of the full
  backup service and dashboard until centralized NPM migration is complete. Keep
  the existing six-hour timer. OD-02 remains OPEN; off-VM recovery and CA custody
  are pending. This decision does not authorize a proxy cutover or backup deployment.
- **Decision (operator, 2026-12-09): DECIDED, P0-08 accepted as complete.**
  - Destination: the existing Western Digital My Cloud EX2 Ultra NAS (not a QNAP), NFSv3 only (no NFSv4 on this
    firmware); export restricted by the operator to the TECHI VM; only the dedicated `Quant` subdirectory is mounted.
  - Implemented and verified (`docs/evidence/ops/P008_OFFSITE_NAS_20261209.json`): Tier 2 backup tooling (manifest
    12/12), mount identity guard (mount table, fstype, same filesystem, identity marker, symlink/traversal refusal),
    first off-VM set sha256-identical and verified after atomic publication, fail-closed and offsite-defer tests
    passed; the operator visually verified the files on the NAS.
  - Kept operational: the 6-hourly local backup with the off-VM copy, local retention keep-last 14 / keep-days 3
    unchanged, age encryption, sha256 verification and destination identity checks; offsite pruning stays a DRY RUN
    (no off-VM deletion).
  - **D1 restore drill: DEFERRED by explicit operator decision (2026-12-09), NOT passed.** No scratch VM, no further
    backup or restore tests; preparation kept in the task folder (overnight-20261209/P0-08_D1_DRILL_PREP.md). RTO/RPO
    remain unmeasured.
  - Accepted residual risks and NAS limitations: NFSv3 sec=sys trusts the client address and is unencrypted on the
    wire (payloads are age-encrypted); NAS snapshots, quotas and immutability NOT VERIFIED (a compromised VM, mapped
    to uid 501 on the share, could delete its own off-VM sets); the share is also reachable over SMB; the NAS is on
    the same site (no site-loss protection); the restore path is unproven until D1; custody record (CA, KEK, age
    identity, terminal-lifecycle key) and an off-VM image bundle remain open items.
- **Decision (operator, 2026-12-22, written): a real restore test is not a requirement of this project.** It covers the
  deferred drill D1, the isolated restore of AQ #8 and package P0-4 of the audit roadmap of 2026-12-22; they are closed as
  not planned, and none of them is a condition for the step from P0 to P1 any more.
  - **Fact on record: no real production backup has ever been restored.** The restore tools passed with synthetic sets
    only. SHA-256 verification proves that a set is unchanged, not that it can be decrypted or restored; the recovery
    time is unknown. The operator accepts this risk (M-03).
  - Kept: the automatic six-hour backups, encryption, integrity verification and the existing restore tools
    (`restore`, `techi-restore-promote`, `restore_proof.sh`, their runbooks and tests). The safety checks of the
    promotion tool (P0-5) stay.
  - Agents do not ask for the age identity and do not propose the test again.
- **Amended by the operator on 2026-12-29 ([OD-61](#od-61)):** a restore of one real set in an isolated environment is wanted again. The operator runs it with their own identity; agents
  never read, copy or ask for it. The copy outside the host stays off. **Done the same day: PASS** ([record](../evidence/deploy/RESTORE_PROOF_2026-12-29.json)).

<a id="od-03"></a>
### OD-03 · [P0] Host remote access on the production VM (M-04): remove the tool or keep it?

- **Options:** A: remove it; LAN-only administration / B: keep it with rotated credentials and restricted access.
- **A0 recommendation:** A (remove).
- **Rationale:** The current remote-access path conflicts with the LAN-only design (M-04); credential material was also exposed in a local session transcript (I-03). Detail: `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` M-04 (restricted).
- **Impact:** B leaves a remote-access path on the trading host.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (OD-A6-1, A1-D11).
- **Context (2026-11-28):** Incident I-03 (remote-access credential material shown in an A0 session) makes rotation P0 whichever option is chosen. Whether the credentials were rotated or the tool removed since A0 is NOT VERIFIED. A0 PASS depends on this (doc 21 §6). Remediation owner: operator.
- **Operator direction (2026-11-29):** RustDesk removal approved after independently verified administrative recovery and preservation of rollback material.
- **Outcome:** CLOSED on 2026-11-29. The operator directed removal with current SSH
  access and direct Ubuntu access if needed. Independent console login was not
  tested. RustDesk package, service and residual configuration were removed.
  No process or listener remained. Fresh SSH, TECHI Agent connectivity and
  production container health passed. The exact rollback package and encrypted
  configuration were preserved and verified.

<a id="od-04"></a>
### OD-04 · [P0] Host remote management on the production VM (M-05): remove or reduce?

- **Options:** A: remove it from the production VM / B: keep it with reduced privileges and rotated credentials.
- **A0 recommendation:** A, or B as a minimum; rotate the credentials in either case (operator only).
- **Rationale:** M-05 (HIGH): see `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` M-05 and `09_INFRASTRUCTURE_DEVOPS_AND_RELEASE_AUDIT.md` §2.8 (restricted).
- **Impact:** Credential rotation NOT VERIFIED.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A8-07, A1-D11, A1-D25).
- **Context (2026-11-28):** Credential rotation is operator-only. Earlier deferral of secret rotation (2026-11-17) *(memory only)*. Rotation NOT VERIFIED.
- **Operator direction (2026-11-29):** TECHI Agent is required. Preserve its service, connectivity and operational functionality. Document risks without changing configuration.
- **Status:** RETENTION APPROVED. `techi-agent.service` was running as root with effective capabilities and an established TCP connection. Remote-command capability was not verified. Further security changes require separate approval.
- **Decision (operator, 2026-12-09): DECIDED, residual risk ACCEPTED.**
  - Full RMM administrative functionality is preserved: the agent runs as root without systemd sandboxing
    (NoNewPrivileges and ProtectSystem are NOT applied); the residual `systemd-analyze security` exposure 9.6 is accepted.
  - Technical completion (P0-03, `docs/evidence/ops/P003_AGENT_TOKEN_REMOVAL_20261209.json`): the previous agent was
    removed and reinstalled with a new enrollment token; the token was removed from the unit and the process arguments;
    G1-G5 PASS; device identity unchanged; the operator verified the device online. The rollback copy holding the token
    was shredded after the stability check; a token-free copy of the accepted unit is kept (0600 root) and the recovery
    procedure is the re-enrolment section of `deploy/runbooks/techi-agent-hardening.md` (or a reinstall from the platform).
  - RustDesk must remain uninstalled (removed 2026-12-09; the agent's RustDesk management is disabled).
  - The system journal is preserved; historical logs are not deleted (a trace of the enrollment token remains in the
    binary journal, readable by root and the adm group only).
  - Shared enrollment tokens are not revoked; no other TECHI-managed device may be affected.
  - Self-update: allowed (policy a); after an update the agent check (G1-G5) is run.
  - Accepted residual risk: compromise of the RMM provider, of the agent update channel or of the operator's RMM
    account gives full control of the VM.
- **Outstanding (separate from the technical completion), TECHI Platform security actions:**
  - PS-1: any enrollment token that is still valid and was exposed (the previous token in the former unit, the current
    token in the journal trace) is rotated or expired at the platform when it is not shared, or replaced by per-device
    tokens; until then it is recorded as an open platform action.
  - PS-2: the Linux installer writes the enrollment token into `ExecStart` of a world-readable unit (0644) and the
    agent accepts it only as a command-line option; to be corrected in the TECHI Platform installer (credential file /
    LoadCredential, or removal of the option after enrolment).
- **Check after the self-update of 2026-12-19 18:22 UTC (run 2026-12-22 16:09 UTC, counts only):** active, 0 automatic
  restarts, one established connection, operational once, the command channel reconnected each time (12 connected, 11
  disconnected), 0 authentication errors, no enrollment token at start, RustDesk absent.

<a id="od-05"></a>
### OD-05 · [P0] Which host privileges do AI agent sessions keep on production after A0 (M-06)?

- **Options:** A: revoke / B: separate agent account with a read-only allowlist; deploys via an operator-held path / C: keep the current scope.
- **A0 recommendation:** B.
- **Rationale:** Keeps read-only audits possible while making locks and approvals binding against agents.
- **Impact:** C keeps every web-path control procedural against agents.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (OD-A6-2, A1-D23).
- **Context (2026-11-28):** The operator granted host privileges to agent sessions on 2026-11-19 with the rule "read-only checks directly; deploys, restarts and DB writes need approval each time" *(memory only)*. A0 M-06: the rule is procedural only. Detail: `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` M-06 (restricted).
- **Operator direction (2026-11-29):** Preserve existing SSH key authentication and administrative access. Additional accounts and SSH/sudo configuration changes require separate approval.
- **Status:** EXISTING ACCESS RETAINED. SSH key access and sudo were verified. Independent recovery and least-privilege acceptance remain pending.
- **Prepared (2026-12-22, audit package P1-2):** option B as a runbook and a tool, not installed:
  [agent-access.md](../../deploy/runbooks/agent-access.md), `techi-readonly`. A security review refused the first version (free
  read-only SQL: one SELECT could end every database session or hold the locks of paid analyses); agents now get a closed
  list of questions with counts per day.
- **Operator direction (2026-12-22, written):** prepare a read-only account for audits by AI and a separate deployment
  mechanism with the operator's approval; no change of the existing privileges before the access test and the rollback
  plan. Prepared: `techi-release` (request and run) and `techi-release-approve` (operator), rehearsed in a LAB with
  `tools/release/access_rehearsal.sh`.
- **Status: OPTION B PREPARED, NOT INSTALLED.** The existing access is unchanged; the installation needs its own approval.

<a id="od-06"></a>
### OD-06 · [P0] Which protected hold-out boundary is canonical?

- **Options:** A: 2026-08-10T00:00Z for all reads (A0 rule) / B: 2026-08-11T01:30Z (AQ code) / C: 2026-08-11T00:00Z (EA).
- **A0 recommendation:** A, with 01:30Z kept only as seal metadata; exclude the 2026-08-10/11 overlap from any hold-out verdict.
- **Rationale:** Most conservative; one constant for AQ, EA and docs.
- **Impact:** Code changes in AQ and EA (constant + test); campaign-5 overlap documented.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D1, OD-A6-7).
- **Context (2026-11-28):** Contradiction C-02, the only one A0 left to the operator. Until decided, agents treat XAUUSD data on or after 2026-08-10T00:00Z as protected (see [GOVERNANCE](../GOVERNANCE.md#3-research-governance)).
- **Operator decision (2026-11-30, written):** "Approve OD-06 option A."
- **Status: APPROVED A.** 2026-08-10T00:00Z is the canonical boundary for every read; 2026-08-11T01:30Z stays seal
  metadata only; the 2026-08-10/11 overlap is excluded from any hold-out verdict. Implementation is pending: one constant
  in AQ and in the EA with a test (code change under its own task); until then the code constants are unchanged and
  agents keep treating data on or after 2026-08-10T00:00Z as protected.

<a id="od-07"></a>
### OD-07 · [P0] Custody and budget of the hold-out

- **Options:** A: sealed on-host storage (0400 root), delete post-boundary XAUUSD files from the Mac with recorded hashes, one look per span counted in N / B: keep files on the Mac, rely on code guards.
- **A0 recommendation:** A.
- **Rationale:** Custody instead of code; every look counted.
- **Impact:** Removes Mac copies; needs an operator-signed one-time token per evaluation.
- **Depends on:** OD-06.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A8-03, D-A4-06, D-A5-10, D-A4-01).
- **Context (2026-11-28):** Post-boundary XAUUSD files are still on the Mac (`work/ic-evidence` and 3 other market-data files) and were excluded from the external-disk backup (Stage 4 brief §2).
- **Proposed scope (operator, 2026-11-30; NOT an approval):** "permit retrospective counterfactual evaluation of
  explicitly authorized data, without treating exposed holdout data as independent validation or using restricted
  outcomes for prompt tuning or learning. Record the exact data boundaries before access."
- **How it would be enforced (A7, dev `maq_api.intelligence`):** every non-synthetic dataset needs a
  `techi-a7-data-authorization/1` manifest written before access (ref, instrument, exact `[from, to)`, purpose, approver,
  time) whose restrictions forbid independent validation, prompt tuning and learning; the gate refuses any span outside
  it. Protected-window spans (on or after 2026-08-10, OD-06 A) stay refused until approval sets
  `counterfactual.FORWARD_DATA_POLICY`; every report then carries the three restrictions.
- **Second proposal (2026-12-26; NOT an approval):** quotes after the decisions made from the registration on, for the
  continuous A7 decision scorecard (protocol 5): [OD_07_SCORECARD_PROPOSAL.md](OD_07_SCORECARD_PROPOSAL.md). It is closed in code
  (`scorecard_live.OD07_DECISION`). The operator refused a 13-week freeze (protocol 1) and a fixed waiting date (protocol 2) on
  2026-12-26, asked for a measurement that runs beside development, and kept OD-07 for a separate approval.
- **Operator decision (2026-12-27, written), for the scorecard only:** the continuous, prospective measurement of the AI agents is approved, from the first session after the approval. The operator's conditions:
  - Only new quotes authorized for this evaluation. The existing protected history is not used.
  - A period used for the evaluation no longer counts as untouched hold-out.
  - The version of the model, the prompt and the context is kept for every decision.
  - Measured: probability, direction, calibration, Brier score and the comparison with the baseline.
  - The check of ten sessions runs beside the collection of evidence, not before it.
  - No automatic change of a weight, the quorum, a prompt or a strategy from early results. No advantage is claimed without enough samples and evidence.
  - No freeze of development and no fixed end date.
- **How it is applied:** the conditions are those of protocol 5, sha256 `621034c36f4491315a74ef4ca25c19256b49d74bb844832225e5fc0037de2cc4`, unchanged. `scorecard_live.OD07_DECISION` names the decision and this sha256; a changed protocol or scope needs a new one.
  Reading starts with the first session after the registration, which needs an API image with this constant. Done the same evening with v03.38.1-rc1 ([record](../evidence/deploy/V03381_RC1_DEPLOYMENT.json)): the first measured session is the first one after the approval, from 2026-12-27 22:00 UTC.
- **Automatic record (operator, 2026-12-27, written):** a timer of the server starts the existing host command and sends a Telegram message when it fails; no extra AI call, no new module, no changed
  criterion, no restart ([alerting.md](../../deploy/runbooks/alerting.md) section 1c). Installed on 2026-12-27 at 23:16Z after the checks of the market opening passed
  ([record](../evidence/deploy/SCORECARD_TIMER_2026-12-27.json)): first two starts a night, hourly since v03.39.0-rc1 (2026-12-28 12:16Z, [record](../evidence/deploy/V03390_RC1_DEPLOYMENT.json)) so that the page stays current.
- **Display in the dashboard (operator, 2026-12-27, written), an addition:** the progress and the recorded results may be SEEN, read-only, on AI & Fusion, Controls. The method, the data use and the forbidden
  uses do not change: no figure may change a weight, the quorum, a prompt, Learning, a strategy or a risk limit.
- **How both additions leave the measurement whole:** the registered scope says "host command only; no route, no scheduler, no dashboard". It stays word for word, with its sha256 and every record, because a changed
  scope closes the measurement (`scorecard_live._same_protocol`). `scorecard_display.DISPLAY_DECISION` names the addition. The host command writes the figures of its own report to one file; the api only serves
  that file (`services/scorecard_view.py`): a page starts no measurement, reads no quote and no database, and writes nothing.
- **Status: DECIDED for the scorecard; OPEN for the rest.** `counterfactual.FORWARD_DATA_POLICY` stays `None`. The custody options A/B above, the budget and the historical protected data are undecided.

<a id="od-08"></a>
### OD-08 · [P1] What role does the hold-out play?

- **Options:** A: full re-qualification with frozen G1–G5 (current v03.5.1) / B: pre-registered sanity confirmation + forward PAPER / C: abolish.
- **A0 recommendation:** B.
- **Rationale:** ~3.5 months cannot carry G4 at program N; A is structurally unreachable (M-11).
- **Impact:** Changes the v03.5.1 Part B design.
- **Depends on:** OD-06.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A4-01).
- **Status: DECIDED 2026-12-03, option B** (operator, A6/B Wave 2 brief): pre-registered confirmation plus forward PAPER, without bypassing the qualification gates. Context: production trial accounting read 2026-12-03 (read-only) gives N_raw 271 (270 factory runs + 1 research trial) and a trial daily-Sharpe SD of 0.0966; G4 at N_raw then needs an observed annual Sharpe of about 5.6–5.8 on 390–520 V days.

<a id="od-09"></a>
### OD-09 · [P1] Where does the official research engine and the hold-out evaluator run?

- **Options:** A: Mac dev worktree (today) / B: ephemeral techi-holdout-eval image on production, network none, sealed file read-only / C: Linux research VM + independent reproduction / D: inside the api image.
- **A0 recommendation:** C for research, B for the one-shot hold-out evaluation.
- **Rationale:** Separates research compute from production and gives a second runner.
- **Impact:** Needs a Linux research VM and an image build.
- **Depends on:** OD-07.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D2, A1-D02, D-A4-08, D-A8-01).
- **Decision (operator, 2026-12-02):** a Docker-based validator on techi-bot (`research_engine/validator.py`, `compose.research-validator.yaml`): independent container and limits, no broker credential, no Docker socket, no production service, no hold-out, read-only inputs, results written once. Prepared and tested in development only; production installation needs a separate capacity check and authorization. Native Windows MT5 testing stays a manual fallback. The one-shot hold-out evaluator is NOT part of this decision.
- **Status: DECIDED 2026-12-02** (operator direction for A5; see the decision line above).
- **Production Research Worker (operator authorization 2026-12-04):** installed on techi-bot as the separate Compose
  project `techi-research` after a live capacity check (8 vCPU, 12 GB RAM and 24 GB disk free). Control plane as
  `techi_app` on the internal backend network; execution sandbox network none, no socket, no credential, 2 CPU /
  3 GiB / 64 pids / 900 s, concurrency 1, automatic restart. Synthetic smoke job passed; N_raw unchanged
  (`deploy/research-worker/README.md`, `docs/evidence/deploy/OD09_RESEARCH_WORKER_DEPLOYMENT.json`). The hold-out
  evaluator stays out of scope.

<a id="od-10"></a>
### OD-10 · [P1] How does v03.5.1 ship?

- **Options:** A: whole RC as is / B: split — Part A (274f05c, 0.25 % rule) now, Part B (promotion, 0018) later / C: fold everything into v03.5.2.
- **A0 recommendation:** B.
- **Rationale:** Part A is migration-free, tighten-only and closes today's 1 % ceiling without confirmation before any EA enablement; Part B cannot advance any strategy in a release image.
- **Impact:** Part B waits for OD-08/09/11, the DB role split and PostgreSQL test evidence. Agents 1 and 8 leaned to shipping approvals+sealing earlier; the Lead follows Agent 2's evidence.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D5, A1-D02, D-A8-08).
- **Context (2026-11-28):** The 0.25 % experimental-PAPER rule itself was decided by the operator on 2026-11-26 (`docs/PROJECT_STATE.md` on `techi/v0351-release`, "operator decision 2026-11-26"). 274f05c (release line) and 65f62c9 (dev) have the same patch-id, 9 files (A0 C-04, C-17). The release split and the ship date are not decided. v03.5.1 is not built and not deployed.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-11"></a>
### OD-11 · [P1] Approval policy OD-P1 / OD-P4 with a single operator

- **Options:** A: self-approval allowed as is / B: allowed + cool-down + SELF-APPROVED badge + OD-P1 True + off-host anchor + preparer recorded / C: forbidden until a second operator exists.
- **A0 recommendation:** B.
- **Rationale:** Honest about single-operator reality while adding friction and traceability.
- **Impact:** Small changes in Part B.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D3, OD-A6-3, D-A4-10, D7-06).
- **Status: OPEN.** No written operator decision recorded.

<a id="od-12"></a>
### OD-12 · [P1] Should the 0.25 % default also apply to the running AI-signal PAPER (now up to 1 %)?

- **Options:** A: yes / B: no, EA experimental PAPER only (as built).
- **A0 recommendation:** Operator choice; Lead leans A for comparability with the research EA (0.25 %).
- **Rationale:** Part A today scopes only EA assignments.
- **Impact:** A changes PAPER behaviour (needs explicit approval).
- **Depends on:** OD-10.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D4).
- **Context (2026-11-28):** Today AI-signal PAPER sizes at up to 1 % (A0 C-04: 24 of 31 rows at 0.01); option A changes PAPER behaviour and needs explicit approval.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-13"></a>
### OD-13 · [P1] Rollback baseline replacing 'F17 final safe point'

- **Options:** A: previous release image, forward-only schema; F17 images archive-only / B: keep F17.
- **A0 recommendation:** A.
- **Rationale:** F17 rollback drops 0007–0017 data (M-22).
- **Impact:** Update runbooks and memory; prune F16/F17 images only with approval.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A2-D6, A1-D12, D-A8-02).
- **Context (2026-11-28):** The standing "F17 final safe point" rule (operator, 2026-11-21) is *(memory only)* and A0 found it unsafe (C-05, M-22: schema 0006 vs 0017). Until this is decided, see the rollback rule in [GOVERNANCE](../GOVERNANCE.md#4-release-governance).
- **Status: OPEN.** No written operator decision recorded.

<a id="od-14"></a>
### OD-14 · [P0] Approve R6.4.1 (F-3, F-4; optional F-2) and then W9–W13 (with the W12 expiry drill)?

- **Options:** A: approve F-3 + F-4 + F-2 / B: F-3 + F-4 only / C: defer.
- **A0 recommendation:** A.
- **Rationale:** Small isolated DEMO-path fixes; unblocks Windows acceptance.
- **Impact:** No autonomous campaign is authorised by this.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D04, OD-A6-9, OD-A6-10).
- **Context (2026-11-28):** W8 (`work/v0350-ea-accept/r63/w8/R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` §7) lists R6.4.1 as **GO (Lead recommendation)** with the status "STOPPED. Awaiting operator approval". That is not an operator approval. See also the W8 block below.
- **Decision (operator, 2026-12-03, written): OPTION A — F-3 + F-4 + F-2.**
  - **F-3: Fix A.** Reset `exec_failures` only after a qualifying fill within the existing permitted deviation.
    The existing absolute-slippage specification is preserved; adverse-only semantics are NOT implemented.
    Regression coverage: consecutive excessive-slippage fills, valid reset, execution shutdown thresholds.
  - **F-4.** Correct `trades_today`, `last_entry_utc` and `last_setup_key` accounting on the D-3 lifecycle path.
    Verify cooldown, duplicate-setup prevention, restart persistence and idempotent accounting; no double count of
    entries or closes.
  - **F-2.** Commission-aware research equity, risk limits and position sizing; default OFF; the July regression
    baseline is preserved; USD 7/lot round trip is a MODELED cost until the applicable broker schedule is verified;
    production risk settings unchanged.
  - **Branch:** work directly on `techi/development` of `techi-gold-bot`; no task branch, PR or GitHub Actions.
  - **Scope limits:** no EA installation or activation, no broker writes, trading locks preserved; W9–W13 are NOT
    authorised by this decision (N-03 at W12 keeps its own approval).
- **Status: DECIDED 2026-12-03** (implementation: Program B phase B1).

<a id="od-15"></a>
### OD-15 · [P0] Supply the W8 native artefacts (MT5 report, Journal, Settings) for S01/S02?

- **Options:** A: supply and accept W8 / B: accept W8 technically with data CONDITIONAL.
- **A0 recommendation:** A.
- **Rationale:** Closes the NOT VERIFIABLE items.
- **Impact:** Operator ~1 h.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D08).
- **Context (2026-11-28):** W8 data acceptance stays CONDITIONAL until the native report, Journal and Settings are supplied (W8 §7; A0 not_verified).
- **Status: DECIDED 2026-12-03, option A**: secure the W8 native evidence and verify trial accounting; this grants no financial qualification.

<a id="od-16"></a>
### OD-16 · [P1] QA-01: G3 definition and drawdown latch semantics

- **Options:** A: keep 3 % equity DD + live latch / B: research latch record-only; G3 in R or per rolling window; live parity measured separately.
- **A0 recommendation:** B.
- **Rationale:** A is near-unreachable over two years.
- **Impact:** Must be decided before any R6.5 pre-registration.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D05, D-A4-04, OD-A6-8).
- **Context (2026-11-28):** Same as W8 QA-01 (High). See the W8 block below.
- **Decision (operator, 2026-12-02): B, with G3 unchanged.** Two profiles (`maq_api.research.profiles`): RESEARCH (isolated simulation, record-only latch, every breach recorded, uncapped only by explicit declaration, never promotion-eligible) and DEPLOYMENT_PARITY (live latch replayed; every existing limit, the drawdown latch and G3 preserved). Every A5 artifact names its profile.
- **Status: DECIDED 2026-12-02** (operator direction for A5; see the decision line above).

<a id="od-17"></a>
### OD-17 · [P1] QA-03: which trial count binds G4?

- **Options:** A: combined program N_raw (factory + R6 + hold-out looks, never reset) / B: family N / C: N_eff.
- **A0 recommendation:** A binding, B/C reported.
- **Rationale:** Conservative and auditable.
- **Impact:** Needs the R6 run list from the operator.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D05, D-A4-02, D-A4-03).
- **Context (2026-11-28):** Same as W8 QA-03 / D-R65-1. Program N is 270 and is never reset (W8 QA-03; CLAUDE.md "SF-MTF").
- **Decision (operator, 2026-12-02): A.** Binding N_raw = every factory backtest run + every accepted non-synthetic research evidence record (a registered technical rerun once) + hold-out looks, never reset (`maq_api.research.trial_ledger`). Family N and N_eff are reported only; a pass only at N_eff is CONDITIONAL. Immutable experiment registry with trial kinds (`services/research_experiments.py`). Methodology: docs/phase-3/A5_RESEARCH_LEARNING_ENGINE.md.
- **Status: DECIDED 2026-12-02** (operator direction for A5; see the decision line above).

<a id="od-18"></a>
### OD-18 · [P1] Reclassify the factory OOS window 2025-09-25..2026-08-11 as seen confirmation data?

- **Options:** A: yes, with a span registry / B: keep as OOS.
- **A0 recommendation:** A.
- **Rationale:** It was reused by four campaigns.
- **Impact:** New validation spans must come from 2018–2023 or forward data.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A4-05).
- **Decision (operator, 2026-12-02): A.** `maq_api.research.spans` (one reviewed constant): D = factory IS 2024-01-01..2025-09-25T09:40; C = factory OOS 2025-09-25T09:45..2026-08-10 (burned, veto only); H from 2026-08-10T00:00Z; no V span until A6 data are authorized. Enforced at the worker (`jobs.submit`), storage (`importer`), validator and AI-context (`research.firewall`) boundaries.
- **Status: DECIDED 2026-12-02** (operator direction for A5; see the decision line above).

<a id="od-19"></a>
### OD-19 · [P1] Next factory direction

- **Options:** A: another campaign in the same grammar / B: grammar extension / C: new hypothesis class / D: pause until new data + LL-1..LL-3.
- **A0 recommendation:** D then C.
- **Rationale:** More campaigns in the same class mostly add trials.
- **Impact:** No AI research spend until LL-3.
- **Depends on:** OD-16, OD-17.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A4-11).
- **Decision (operator, 2026-12-02): retain and improve the existing factory** (no second engine): lessons, hypotheses, experiments, lineage (the research dossier), diagnostics, version comparison, validation and the existing promotion gates. Nothing modifies an active strategy, promotes or activates automatically.
- **Status: DECIDED 2026-12-02** (operator direction for A5; see the decision line above).

<a id="od-20"></a>
### OD-20 · [P1] Which architecture hosts automated MT5 research?

- **Options:** A: laptop + ZIP (today) / B: Wine tester on Linux / C: hybrid — Linux control plane + one dedicated Windows research VM.
- **A0 recommendation:** C (B only as a non-production spike).
- **Rationale:** Native tester, no DEMO keys on the worker, signed evidence.
- **Impact:** Needs host capacity, licence and a research DEMO account.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A5-01, D-A8-09, A1-D03).
- **Operator architecture decision (2026-11-30, written):** "TECHI Agent Quant must remain a centralized, Docker-first,
  integrated trading and research platform. A permanent dedicated Windows Research VM is not an approved architectural
  dependency. Windows may be used by the operator for manual native MT5 testing, EA compilation, Strategy Tester
  validation and compatibility tests when required." This is a new option **D: Docker-first integrated research engine
  with manual native Windows tests** ("D" is this plan's label). Plan framing, not operator wording: A0 option C is not
  adopted, and B (Wine tester) stays an optional non-production spike.
- **Status: DECIDED (research architecture).** Design: [INTEGRATED_RESEARCH_ENGINE.md](../architecture/INTEGRATED_RESEARCH_ENGINE.md).
  Phase A3 keeps its id and becomes "Integrated Research Engine". OD-21 is superseded.
- **Scope limits:** this record approves no implementation, deployment, VM, account or job. Every gate stays in force.
  It does not decide OD-09 (engine and evaluator placement; the Docker-first direction favours Docker services of TECHI
  Quant, and the OD-09 options are to be re-confirmed by the operator), OD-22, the research DEMO identity (D-A5-04,
  formerly under OD-21), or where an EA runs in production for B6 (`EA-PROD`, `EAB`, `SF-3`); those remain OPEN.

<a id="od-21"></a>
### OD-21 · [P1] Windows research VM: placement, edition, identity

- **Options:** A: same Hyper-V host on a dedicated VLAN if headroom >= tier + 20 % / B: separate host.
- **A0 recommendation:** A if capacity is confirmed, else B; Windows 11 Pro/Enterprise (or Server if the host is Datacenter); dedicated research DEMO account with investor password.
- **Rationale:** Cheapest path that keeps isolation.
- **Impact:** Operator confirms host edition and capacity first.
- **Depends on:** OD-20.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A5-02, D-A5-03, D-A5-04, D-A5-06).
- **Status: SUPERSEDED (2026-11-30)** by the OD-20 operator architecture decision: no permanent Windows research VM is
  planned, so there is nothing to place. Host capacity for Docker research workloads is checked under OD-09 before
  IRE-1 runs at volume. Its research DEMO identity part (D-A5-04, investor login) is not decided and carries over as
  OPEN; folding it into OD-22 is a proposal pending the operator.

<a id="od-22"></a>
### OD-22 · [P1] Separate DEMO account for Windows EA execution tests (gateway uses *****361)?

- **Options:** A: separate account / B: keep shared.
- **A0 recommendation:** A.
- **Rationale:** Windows DEMO orders currently appear in production broker views and AI prompts.
- **Impact:** Operator opens an account.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D16).
- **Context (2026-11-28):** Two possible DEMO-login-like fixtures ending in 361 exist in test files ([SECURITY_AND_RISK](../SECURITY_AND_RISK.md#7-possible-demo-account-identifiers-in-test-fixtures)).
- **Status: DECIDED 2026-12-03, option A**: a separate DEMO account (the OD-37 D-1 account), subject to verified identity and isolation before any B2 Phase A run. W13-B: host evidence accepted for preparation; native RUNNING evidence stays pending until an explicitly authorized W15.

<a id="od-23"></a>
### OD-23 · [P1] AI-signal PAPER evaluation policy

- **Options:** A: freeze an evaluation epoch + read-only counterfactual + shadow A/B (no live change) / B: change policy now / C: leave as is.
- **A0 recommendation:** A.
- **Rationale:** The sample mixes 38 commits and changing models; decisions need a stable epoch.
- **Impact:** The counterfactual replays quotes inside the hold-out window: allowed only under an explicit PAPER-forward-data policy (OD-07).
- **Depends on:** OD-06, OD-07.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A3-D01, A3-D02, A3-D03, A1-D07, A3-D06).
- **Operator decision (2026-11-30, written):** "Approve OD-23 option A."
- **Status: APPROVED A.** Freeze an evaluation epoch, then a read-only counterfactual and a shadow A/B; no live PAPER
  change. The counterfactual replays quotes inside the protected window and still needs the PAPER forward-data policy
  (OD-07, OPEN) before it runs.

<a id="od-24"></a>
### OD-24 · [P2] Crypto AI PAPER

- **Options:** A: record as paused / B: configure a crypto schedule profile.
- **A0 recommendation:** A.
- **Rationale:** No evidence is being produced; keep XAUUSD focus.
- **Impact:** Dashboard label.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A3-D04, A1-D19).
- **Context (2026-11-28):** A memory note said a multi-day crypto test was running; A0 found 0 crypto PAPER rows (C-07, M-31).
- **Status: OPEN.** No written operator decision recorded.

<a id="od-25"></a>
### OD-25 · [P1] Fix the D3 gateway time-offset defect before 2027-03-14 — which approach?

- **Options:** A: re-detect offset after the account login / B: bootstrap on the IC DEMO account.
- **A0 recommendation:** A.
- **Rationale:** Smallest change; needs a gateway release.
- **Impact:** Hard deadline 2027-03-14.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D17).
- **Context (2026-11-28):** Hard deadline 2027-03-14 (M-23).
- **Status: APPROVED for local implementation and synthetic testing.** In the Engineering Wave 1 decision reply
  dated 2026-11-28, the operator selected “A · Rizbulim i offset-it pas hyrjes në llogari (rekomanduar në plan)”
  (re-detect the offset after the account login). Integration acceptance and a separate deployment approval are pending.

<a id="od-26"></a>
### OD-26 · [P2] Control Center delivery and controls

- **Options:** A: incremental UI-1..UI-4 with redirects / B: one redesign release.
- **A0 recommendation:** A; add an engage-only kill switch (release needs reauth) and a read-only viewer role.
- **Rationale:** Lower risk, continuous value.
- **Impact:** Four small releases.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D7-01, D7-02, D7-03, D7-05, D7-07, D7-08).
- **Operator direction (2026-11-30, written):** "Approve OD-26 for offline UI-1 development and release preparation
  only." The NPM migration is paused; dashboard and API work take priority.
- **Status: APPROVED for offline UI-1 development and release preparation only.** It does not approve deployment of
  any image, later increments (UI-2..UI-4), the engage-only kill switch or the viewer role. Deploying the UI-1 release
  candidate needs a separate written deployment approval for its exact image digest (see RELEASE_STATUS §6a).
- **Deployment approval (2026-11-30, written):** controlled production deployment of UI-1, release
  `v03.5.0-ui1-rc2`, commit `77bec76`, exact candidate
  `sha256:e685717c13101f8e7a1126cdf6f13ce6d3e398086cabb3e278b2d4b40cfacb07`, exact rollback
  `sha256:d615606bb10d65242076e2fd57ea7482dd709a8342d4339dd07a9cbdcb9aa8b2`. API container only; schema and all other
  containers preserved; fresh verified backup first; 30-minute observation; rollback on failed acceptance. Later
  increments (UI-2..UI-4), the engage-only kill switch and the viewer role are not approved.

<a id="od-27"></a>
### OD-27 · [P1] Alert channel for monitoring

- **Options:** A: email via SMTP provider / B: webhook (Telegram/Slack) / C: both.
- **A0 recommendation:** Operator choice; install the healthcheck with an outbox now.
- **Rationale:** No alert channel exists today.
- **Impact:** Provider account needed.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A8-06).
- **Context (2026-11-28):** D-43 (email) was approved on 2026-11-14 for the Linode design (3.1B OD-7). Whether it carries over to on-prem was never recorded.
- **Operator decision (2026-11-30, written):** "OD-27: choose EMAIL for future external alerts. For this release,
  journal and durable outbox are sufficient. Do not invent SMTP credentials or enable an unconfigured sender."
- **Status: DECIDED, option A (email).** The sender is **not configured**: no provider, account or credential exists. The
  health check alerts go to the journal and the local outbox (`/var/lib/techi-ops/alerts.jsonl`) until an SMTP sender
  is set up under a separate approval.
- **Operator direction (2026-12-22):** leave e-mail for now and use Telegram. Channel prepared in `techi-alert`
  ([alerting.md](../../deploy/runbooks/alerting.md) section 1a), installed and enabled the same day after the operator confirmed the test message.
- **Operator request (2026-12-22):** one Telegram message a day with the PAPER trades of Intraday and Scalping, kept
  apart. `techi-daily-summary` (alerting.md section 1b), installed and enabled the same day: monitoring only,
  no evidence for a rule or parameter.
- **Acceptance (operator, 2026-12-22, written): the TEST alert was received in Telegram.** It opens the gate from P0 to P1
  of the audit roadmap for development. It does not accept P0 as a whole: P0-1 waits for four automatic backup cycles, P0-2
  (no separate `noswap` staging) and P0-3 (no check from outside the VM) are partly implemented, P0-4 is not planned
  (OD-02), P0-5 is accepted apart (next point).
- **Technical acceptance of P0-5 (operator, 2026-12-22, written): only for the tests made in the LAB** with synthetic data
  (`techi-restore-promote` with the overlays of the running stack, and the way back). It is no acceptance of a real
  restore: none was ever made (OD-02), and the tool was never used in production.

<a id="od-28"></a>
### OD-28 · [P2] Confirm that no REAL credentials exist on any TECHI terminal (including one broker-server entry whose live status is NOT VERIFIED)

- **Options:** A: confirm none / B: identify and remove.
- **A0 recommendation:** Operator statement.
- **Rationale:** Closes the REAL-prevention scope question (M-09).
- **Impact:** —
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (OD-A6-12).
- **Operator declaration requested:** “I confirm that no REAL trading account credentials are stored, configured or active on any TECHI terminal, including the terminal with the previously unverified broker-server entry.” If unable to confirm, report the exception without credential details.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-29"></a>
### OD-29 · [P2] Fix GitHub Actions billing?

- **Options:** A: fix before the next push / B: run CI locally only.
- **A0 recommendation:** A.
- **Rationale:** No CI since 2026-11-21.
- **Impact:** Operator 15 min.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D20).
- **Context (2026-11-28):** Stage 3 triggered 0 Actions runs; Actions are blocked by billing since 2026-11-21 (Stage 4 brief §2; M-24).
- **Operator direction, 2026-12-19** (chat, in Albanian: "ci nese do na duhet here tjeter beje ne git"): if CI is needed another time, run
  it on GitHub. Scope: full CI runs, started by hand. It approves no push trigger and no change to `main`.
- **Context (2026-12-19):** the repository is public and Actions are enabled. The workflow files are on `techi/development` only; GitHub
  may refuse a manual start while `main` does not hold them. `tools/release/local_ci.py` stays the fallback.
- **Status: DIRECTION GIVEN.** Closed when the first manual run on GitHub has passed (AQ #15).
- **Update (2026-12-22, facts only):** the closure condition is met. The first manual full run passed on 2026-12-19 (`ci.yml`
  run 50505678232 and `security.yml` run 50505681461, commit `82b3c8e`); since 2026-12-20 `fast.yml` runs for every push and
  the full workflows run by hand for a release ([record](../evidence/release/CI_PERFORMANCE_2026_12_20.json); standard runners
  of a public repository, no charge per minute). The recorded closure awaits the operator (AQ #15).

<a id="od-30"></a>
### OD-30 · [P2] Formally close superseded phases (Linode VM/NPM, 10 old Gold Bot PRs and 20 issues, ADR-0014/0021, F18-B, Campaign-3, 3.3 cutover)

- **Options:** A: close with pointers / B: keep open.
- **A0 recommendation:** A.
- **Rationale:** Reduces noise; nothing revived automatically.
- **Impact:** Linode VM deletion is irreversible (operator).
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D14, A1-D15, A1-D13).
- **Context (2026-11-28):** Includes the Linode VM of D-53 (state NOT VERIFIED), ADR-0014, ADR-0021, D-50..D-53 open items and the H3-C OD-H3-* items listed below. Deleting the Linode VM is irreversible and operator-only.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-31"></a>
### OD-31 · [P2] ADR governance sync and the 17 uncommitted doc edits in the main checkout

- **Options:** A: accept 0013/0015/0016/0017 Rev. 2, commit Rev. 2 edits, mark 0014/0021 superseded / B: leave.
- **A0 recommendation:** A.
- **Rationale:** Docs must describe production.
- **Impact:** Commit needs your approval.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D13).
- **Context (2026-11-28):** The uncommitted edits are listed in `docs/evidence/UNCOMMITTED_WORK_REGISTER.md` (Stage 1: 11 modified + 6 untracked files in the main checkout, plus 1 test edit elsewhere). See the ADR status reconciliation below.
- **Status: OPEN.** No written operator decision recorded.

<a id="od-32"></a>
### OD-32 · [P1] Split the PostgreSQL owner and application roles in the next RC?

- **Options:** A: yes — a non-login owner role and a least-privilege application role / B: no.
- **A0 recommendation:** A.
- **Rationale:** Makes the append-only guarantees binding on the application role (M-07); precondition for v03.5.1 Part B.
- **Impact:** Migration-free grants change; needs a rehearsal.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (OD-A6-4).
- **Status: OPEN.** No written operator decision recorded.

<a id="od-33"></a>
### OD-33 · [P1] Which account's costs do the gates represent?

- **Options:** A: IC Standard (commission 0, wider spread) / B: Raw / LIVE_PARITY (7 USD/lot RT) / C: both via a cost register until the target account is chosen.
- **A0 recommendation:** C.
- **Rationale:** Factory and R6 currently disagree (M-27).
- **Impact:** Re-pricing old trials for comparison only.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (D-A4-07).
- **Status: DECIDED 2026-12-03, option C**: both modeled cost profiles in the cost register; Raw DEMO is the intended execution account. USD 7/lot round trip stays provisional until the applicable XAUUSD tariff is verified. HistData spread is never an execution cost.
- **Evidence 2026-12-03 (operational only):** the ea-scalping DEMO account statement of 2026-12-02 (IC Markets / Raw
  Trading Ltd., USD, balance = equity = 10,000, no trades, positions or orders, recorded commission and swap 0) is
  registered as ACCOUNT BASELINE evidence: `docs/evidence/operations/OD33_EA_SCALPING_ACCOUNT_BASELINE_2026-12-02.json`.
  It proves no commission rate (no trade was executed): commission stays UNVERIFIED and is never assumed zero in
  backtesting (the cost register refuses a modeled zero commission and refuses this evidence as a cost source,
  `research_costs.OPERATIONAL_ONLY_SHA256`). Restricted to operational accounting; excluded from research and AI
  learning datasets. No trade is opened to verify commission (operator direction).

<a id="od-34"></a>
### OD-34 · [P1] When can the 2018–2023 XAUUSD M1/tick export be done on Windows?

- **Options:** A: before any R6.5 build / B: later.
- **A0 recommendation:** A.
- **Rationale:** Precondition for regime tests and new validation spans.
- **Impact:** Operator 1–2 h.
- **Depends on:** OD-06.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (A1-D06).
- **Status: SUPERSEDED 2026-12-03** by the HistData acquisition (A6 §9–§10) where equivalent requirements are satisfied; a Windows export is no longer required for 2018–2023.
- **Finding 2026-12-03:** the operator's MT5 tick exports (MetaQuotes-Demo, IC Markets) returned no 2018–2023 history.
  Alternative acquisition (A6 §9): Dukascopy BLOCKED (free endpoint HTTP 429, documented bulk route is paid AWS S3
  Requester Pays, website terms forbid automated downloads without written consent); HistData AVAILABLE (free, bid/ask
  ticks, fixed-EST clock). The January 2018 HistData sample is downloaded and verified (third-party data: never an IC
  Markets cost, never V automatically).

<a id="od-35"></a>
### OD-35 · [P2] Dashboard access path from home (M-28)

- **Options:** A: change the home access path so that the edge allowlist identifies individual clients / B: keep.
- **A0 recommendation:** A.
- **Rationale:** M-28 (MEDIUM): see `work/a0-full-system-audit/18_RISK_AND_TECHNICAL_DEBT_REGISTER.md` M-28 (restricted).
- **Impact:** Router change.
- **Depends on:** none.
- **Sources:** A0 `19_OPERATOR_DECISION_REGISTER.md`, `operator_decisions.json` (OD-A6-6).
- **Context (2026-11-28):** The operator chose the current home access path on 2026-11-16 *(memory only)*. Remediation owner: operator (router change).
- **Status: OPEN.** No written operator decision recorded.

- **Read-only investigation 2026-11-30 (OD-36 work; no production change):**
  - Every home / ZeroTier client reaches the VM through the router NAT and appears as `<router-ip>`, on the IP edge
    (`DOCKER-USER` allows `<router-ip>` and `<second-allowed-ip>` on :8443) and through NPM (`<npm-proxy-ip>` → API :8000, chain
    `TECHI-NPM-API` allows only the NPM address). One address stands for "the router and everything behind it".
  - The API (`serve --behind-proxy`, uvicorn 0.54) honours `X-Forwarded-*` only from `<npm-proxy-ip>` and `172.30.0.2`
    and takes the right-most untrusted address. A client-sent `X-Forwarded-For` or `Forwarded` is ignored on both
    paths. The Caddy edge overwrites `X-Forwarded-For` and drops `X-Real-IP`.
  - **Finding (MEDIUM):** through NPM a client-sent `X-Real-IP` becomes the client address the API sees (probe:
    `X-Real-IP: 198.51.100.8` logged as client `198.51.100.8`). NPM's default nginx configuration trusts
    `X-Real-IP` from every private subnet (`set_real_ip_from 10.0.0.0/8 …; real_ip_header X-Real-IP`), and the
    router address is private. Effect: the per-IP sign-in rate limit can be evaded and session / audit addresses
    can be chosen by the client. No privilege follows: behind the proxy a loopback address never counts as the
    admin network and `MAQ_API_ADMIN_NETWORKS` is empty (a spoofed `127.0.0.1` was probed and gained nothing).
    The per-account lockout (10) and the global failure delay still bound password guessing.
  - **Recommended operator change (not made):** on the NPM proxy host for `quant.techi.com.al`, stop honouring the
    client's `X-Real-IP` (for example a custom location `/` with `proxy_set_header X-Real-IP $realip_remote_addr;`
    and `proxy_set_header X-Forwarded-For $realip_remote_addr;`), then repeat the probe: the API must log the router
    or client address, never the header value. Option A of this decision (individual client addresses, ZeroTier
    routed without masquerade) remains the structural fix.
  - **2026-11-30 later:** the operator applied `real_ip_header proxy_protocol;` on the NPM host; the probe still
    showed a client-sent `X-Real-IP` as the client address (not effective). The operator then **accepted the residual
    risk for the A7 RC7 release** (deferred, not resolved; non-blocking for RC7; AQ #17 open). Next step: the
    location-based correction above.

### OD-39 … OD-42 · [P1] G4 qualification resolution (2026-12-04)

- **Status: DECIDED 2026-12-04** (operator approval of the proposal `docs/phase-3/G4_QUALIFICATION_RESOLUTION.md`).
- **OD-39** `techi-trial-accounting/2` supersedes OD-17 A. N_sel counts one selection unit per factory trial and per
  accepted non-synthetic research record, except registered `stress_scenario` and `technical_rerun` records, plus
  every hold-out look. The representative Sharpe is predefined (factory: `profile_base`, slippage 0.0; research: the
  gating record), never the best scenario. N_raw is immutable and reported. Initial values: N_raw 271, N_sel 19.
- **OD-40** `techi-qualification-policy/1` (`maq_api.research.qualification`): research eligible, development
  candidate, robustness candidate, exploratory PAPER eligible (non-executing, labelled not financially qualified,
  never a broker order), formally qualified PAPER and controlled DEMO eligible. G4 is diagnostic before formal PAPER
  and mandatory from formal PAPER on. REAL is prohibited.
- **OD-41** One calendar `xau-session-17ny/1` (`maq_markets.sessions`) for factory and research daily returns.
  Recorded factory runs keep their UTC-date returns (`utc-date-marks/1`, labelled); new runs use the session calendar.
- **OD-42** B3 wave 1: 6 selection trials and 12 executions.

<a id="od-data-4"></a>
### OD-DATA-4 · [P1] 2010-2017 becomes development data (2026-12-23)

- **Status: DECIDED 2026-12-23** (operator). Amends OD-DATA-3 (2026-12-14, `research/confirmatory_spans.py`), which
  reserved 2010-2017 as the confirmatory span E. **Prepared, not active:** `spans.DEVELOPMENT_2010_ACTIVATED = False`.
- **Reason:** the one confirmatory look of claim `g4c-0001` (R013-EV, 2026-12-15) failed and consumed E. The span can never
  confirm anything again; as development data it gives eight more years.
- **Periods.** A strategy is frozen after development; results of different periods are never added up.

  | Role | Period | Source |
  |---|---|---|
  | Development | 2010-01-01 to 2013-02-28 and 2013-04-02 to 2017-11-30, two runs | HistData |
  | Embargo | December 2017 | |
  | Robustness 1 and 2 | 2018-2021; 2024-01 to 2025-09 | HistData; IC Markets |
  | Validation | 2022-2023 without 2023-02 to 2023-07 | IC Markets |
  | Hold-out | from 2026-08-10 | closed |

- **Unchanged:** the negative R013-EV result, its claim, N_conf, the consumption record and every trial count; G1-G5 and
  the DSR; the validation span; the hold-out. The two robustness periods are the two screens
  `techi-qualification-policy/1` already requires, so the policy is not edited: 2010-2017 is one more filter before them.
- **2022-2023 is independent of this program's data use** (checked 2026-12-23, read only): no evidence, job, campaign,
  trial, generation, claim or cross-market feature overlaps it; the four registered 2022-2023 datasets were read for
  integrity only. Disclosed limits: (1) on 2026-12-14 published results of two public gold projects whose test periods
  include 2022-2023 (opening-range breakout and other intraday rules) were read, so a hypothesis of those families is not
  independent of 2022-2023; (2) model pre-training may know the period; (3) about 390 sessions detect only a strong edge.
- **Prepared with it:** `research/holiday_calendar_cme.py` (89 documented CME closures; 15 undocumented gaps stay
  unsupported) and the modeled profile `docs/evidence/a6/cost_profiles/OD_DATA_4_raw_2010_2017.json`.
- **Activation is one reviewed commit and its own release:** the constant; the engine calendar version that adopts the
  closures (new engine identity); the V protocol frozen again under the new register sha256, no other field changed; then
  the two datasets and the cost profile registered on the host.

<a id="od-51"></a>
### OD-51 · [P1] Intraday: usable NVIDIA answers, live entry rules in the prompt, a reserve plan (2026-12-23)

- **Status: DECIDED 2026-12-23** (operator); installed 2026-12-23 with v03.33.0-rc1. Its amendment of 2026-12-24 is below.
- **Finding:** NVIDIA: 35 of 96 answers refused between 2026-12-21 and 2026-12-23, mostly for a missing field the system does not use
  (`volume`) or needs only for a trade (`ttl_minutes`). 12 of 92 decisions to trade were refused for the plan of one agent
  although another agent had voted the same side. The prompt named neither the entry limits nor the meaning of the regimes.
- **NVIDIA:** a field no vote, price, size, risk or time limit reads never refuses its answer; everything else stays strict and nothing
  is filled in. After three permanent provider errors in a row (401, 402, 403, 404, 410) the agent is left out for 6 hours, with
  the reason on the page; a change or a test of its account ends that at once. Availability and validity are two rates;
  failures and the runs made without the agent stay counted.
- **Prompt:** the entry limits come from the configuration in use with every request (`entry_rules`); the prompt holds no copy of a
  number. The four regimes are defined. A HOLD states a reason; a HOLD without one stays valid and is shown as such.
- **Reserve plan:** when the leading plan is refused as a plan, the next agreeing agent's plan passes the same checks. A valid reserve
  plan may close the opposite position, under the rule every valid signal follows; nothing is closed before a plan has passed.
- **Unchanged:** votes, weights, quorum of 2, score thresholds, regime rule, risk limits, Scalping, the Strategy Factory, the gates.
- **Measured apart:** runs with the new request carry `request_epoch`; their experiment pairs are never pooled with earlier ones.
- **Acceptance after the installation:** NVIDIA at least 90 % usable answers in its first 80 analyses, else its removal from the schedule is
  proposed; at least 95 % of the HOLDs with a reason; the prompt goes back when usable answers fall below 95 % (Claude, GPT,
  DeepSeek) or 90 % (Gemini).
- **Amendment 2026-12-24** (operator; installed the same day with v03.34.0-rc1, after the operator ended the first measurement at 30 of 80
  analyses: 27 of 29 NVIDIA answers usable, 9 of its 19 HOLD answers with a reason):
  - `entry_rules.min_stop_loss_pips` states, for BUY and SELL, the closest stop the entry keeps at the snapshot's quote, or
    `not_tradeable`. It comes from the entry's own checks (`signal_paper.closest_stops`); the entry computes them again and decides alone.
  - The requests of DeepSeek and NVIDIA end with a reminder of `hold_reason` (15 of their 26 HOLDs had none). An answer without it stays
    valid.
  - Such runs carry `entry-rules/2`. Experiment pairs of `entry-rules/1` are counted (`superseded_request_pairs`), never pooled.
  - Unchanged: votes, weights, quorum, thresholds, regime rule, risk limits, every server check.

<a id="od-50"></a>
### OD-50 · [P3] The dollar/silver intraday hypotheses are closed (2026-12-23)

- **Status: DECIDED 2026-12-23** (operator). B "unconfirmed gold move" is a final NO-GO. A "unfinished dollar pass-through" was run
  once under the same plan `9e7a242f…` with the condition set in advance: if it fails, the family is closed. It failed.
- **Result:** B 224 trades, -0.142 R net; A 211 trades, -0.160 R net. Both lose before costs too. Details and evidence:
  [SF_USD_SILVER_HYPOTHESES.md](SF_USD_SILVER_HYPOTHESES.md).
- **Not allowed:** a variant, an inversion or a new threshold of either rule. A control that did better is not a finding.
- **Counted:** 2 selection trials and 18 executions, `docs/evidence/ledger/LAB_LOOKS.jsonl`; not in the production ledger.
- **Unchanged:** G1 to G5, the hold-out, 2022-2023 (not read), production, Fusion, Intraday, Scalping.

<a id="od-58"></a>
### OD-58 · [P1] The global AI assistant (2026-12-28)

- **Operator directive (2026-12-28, written):** a global assistant on every page, a controlled tool layer (MCP) over the existing services, approvals by the existing operator mechanism, and its own settings page
  that never changes the five Intraday agents. This opens the feature freeze for this package only. No automatic change to paid API use. Not covered: installation, P1-2, NAS, any change of Scalping P6, Intraday,
  Fusion, risk, OD-07, MT5 or the DEMO and REAL locks.
- **Built:** [AI_ASSISTANT.md](AI_ASSISTANT.md).
- **The provider route** was open here and is decided in [OD-59](#od-59).
- **Installed on 2026-12-28** with [v03.40.0-rc1](../evidence/deploy/V03400_RC1_DEPLOYMENT.json). **Open:** the review of the Figma states.

<a id="od-71"></a>
### OD-71 · [P1] Adaptive market intelligence: international research and plan (2027-01-02)

- **Operator directive (2027-01-02, written):** a deep international research, an audit of the platform and a feasibility study for an adaptive trading system, with ProScalping and Smart Intraday as its two aims. Research and planning only. It replaces, for this one piece of work, the sentence of OD-68 "no cycle 4 before a new fact". Not allowed: installation, restarts, any change of the terminals, P7, Intraday, Fusion, OD-07 or risk, DEMO or REAL, a new backtest, protected periods, quarantined data, purchases, paid APIs, optimisation on PAPER results, lower gates, changed verdicts, new engines.
- **Result** ([SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md](SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md)): **no qualified candidate and no hypothesis ready for a frozen plan.** No source read shows an effect on gold that is at once dated with information known at the time, larger than our cost, and confirmed out of sample. This does not prove that no advantage exists. No development is P0 and no purchase is justified today.
- **Platform:** the adaptive chain can be had by connecting what exists. The one missing link, the expected net edge of a decision, waits for a forecast of proven value. Eight of the ten steps of controlled learning exist.
- **Gap found:** the code checks 8 weeks and 100 trades before DEMO eligibility, not whether PAPER made or lost money. It harms nobody today (no candidate, locks closed) and must be closed before the first candidate.
- **Independent check:** a validator rebuilt the decisive figures with its own code and asked for 17 corrections, all made ([evidence](../evidence/adaptive-intelligence/README.md)).
- **Open for the operator** ([section 15](SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md#15-operator-decisions)): a small LAB plan sheet that runs every event rule on random walks first; that check as a rule for new LAB studies; the free letters; gold of 1987 to 2009 kept unread for one later confirmation; the forward PAPER check with the first candidate; the proposal of OD-67 about session 130; gold only or more markets, after the scorecard.
- **Unchanged:** every verdict, gate, count, protocol, model, weight and prompt; decisions B to E of OD-70 stay not approved. No price was read, no trial used, nothing bought, nobody written to.

<a id="od-70"></a>
### OD-70 · [P1] Research method 3 (2027-01-02)

- **Operator directive (2027-01-02, written):** the proposals of OD-69 may be developed: GO, NO-GO and INCONCLUSIVE for future studies, with the useful effect, the power and the criteria fixed beforehand; one read-only look in production at the statistics of the recorded trials; a confirmation protocol in five stages; synthetic tests with an independent reproduction; the smallest code that is enough. Not allowed: activation, 2022-2023, OD-DATA-4, a change of OD-07, OD-44, OD-57, P7, Intraday or risk, purchases, historical experiments, installation.
- **The one look in production** (2027-01-02 12:46 UTC, read only, aggregates only): N_sel 4,681; the trials differ by 1.28 in yearly Sharpe ratio beyond chance. So **G4 asks for 5.5 on 7.7 years**, not for about 2 as OD-69 assumed. The losers do it, not the count: 9 % of the trials lie clearly below zero.
- **Result** ([SF_RESEARCH_METHODOLOGY_V3.md](SF_RESEARCH_METHODOLOGY_V3.md)): method 3 kept all limits fixed beforehand in the simulation. The complete rule finds a true ratio of 1.5 in 21 to 23 % of the cases on two years of new days and in 50 to 51 % with 2022-2023 in front; G4 finds none. Most studies without an advantage end INCONCLUSIVE. An independent program confirmed the test. Two weaknesses came out: rare large losses and gains (closed by limits on what the rules allow in one session, after a first cure failed) and slowly changing conditions (open: false GO 4 to 17 times as often as the level says).
- **Code:** `research/method3.py` (pure, `ACTIVATED = False`) and the optional `study.plan` of a hypothesis, refused while it is off. No table, route, page or service.
- **Nothing changed:** gates, counts, recorded verdicts, frozen protocols, production.
- **Operator decision A (2027-01-02, written): approved.** Every new LAB study ends GO, NO-GO or INCONCLUSIVE; the smallest useful effect, the power and the criteria are fixed before the run; missing power is never evidence of a missing advantage; recorded verdicts and results do not change. The rule: [section 10](SF_RESEARCH_METHODOLOGY_V3.md#10-the-rule-for-every-new-lab-study-decision-a).
- **Not approved:** (B) the protocol as the rule of confirmation; (C) what G4 means for a candidate with a GO in stage 4; (D) 2022-2023 through this route only; (E) reading new days from 2026-08-10 on at the looks of a frozen plan. Method 3 stays off, G4 unchanged, no protected period read, no historical trial without approval.
- **Inventory of the recorded studies** (asked for with decision A): [SF_STUDY_INVENTORY.md](SF_STUDY_INVENTORY.md). It uses recorded results only and authorizes no second run and no other verdict.
- **One read-only look at version 9eb2ce6a** (operator approval, written, 2027-01-02; used the same day): the recorded FAIL stays and the version stays closed. Its profit is not mainly the rise of gold, but it hangs on five trades in each period and cannot be told from chance ([section 4](SF_STUDY_INVENTORY.md#4-group-3-the-one-version-looked-at-9eb2ce6a-closed)).

<a id="od-69"></a>
### OD-69 · [P1] Audit of the research method (2027-01-02)

- **Operator directive (2027-01-02, written):** no further general search and no new modules. An independent audit of the method itself, a plan for the missing data, and the sources cycle 3 could not open. No change of production, P7, Intraday, risk, OD-07 or the criteria; no purchase, no historical trial; no old result judged again. Any other method is tested on synthetic data first.
- **Result** ([SF_RESEARCH_METHODOLOGY_AUDIT.md](SF_RESEARCH_METHODOLOGY_AUDIT.md)): the method protects well against false discoveries and almost never finds or confirms a yearly Sharpe ratio of 0.5 to 1.0. G4 is calculated as written; "about 2" is the ratio that passes half of the time, with 0.02 % false alarms for the whole programme. The frozen confirmation on 2022-2023 charges the whole search a second time and passes a true 2.0 in under 1 % of the cases. Some recorded NO-GO mean "not shown".
- **What holds on a history already searched** (synthetic test, checked by an independent program): judging on fresh data only, with a count of its own. Joining old and new years does not, unless every earlier look is charged. Fixed looks at PAPER failed the frozen limit narrowly.
- **Nothing changed:** criteria, gates, counts, recorded verdicts, protocols and production are as before.
- **Proposals for the operator** (none approved at the time; (1) approved later the same day, (2) and (4) directed with [OD-70](#od-70)): (1) three answers in every new plan, with NO-GO only when a useful effect is excluded; (2) a new confirmation protocol for one frozen candidate on unread and future days, written and tested on synthetic data first (a real loosening of that step, and it needs a decision on OD-DATA-4 and on the protected days); (3) fixed looks at PAPER with a stricter limit; (4) one read-only look at the spread between the recorded trials in production. Data: two free letters, one application to LBMA, a clean list of release dates instead of the one taken from ALFRED.
- **Correction of our documents:** the figures 29, 56 and 81 % in cycle 1 describe one simple test, not the frozen protocol; four notes of cycle 3 are corrected at its end.

<a id="od-68"></a>
### OD-68 · [P2] Edge discovery, cycle 3: other information and longer histories (2027-01-01)

- **Operator directive (2027-01-01, written):** a weekend for strategies, not for infrastructure. Really new mechanisms only, a full card for every idea, the existing tools, an independent validator, one report. No change of production, P7, Intraday, OD-07 or risk; no quarantine, no purchase, no closed mechanism without new information.
- **Result:** 26 ideas from the literature, MQL5, public records and a part of GitHub (that search was cut short). **No qualified candidate and none ready for a counted run** ([SF_EDGE_DISCOVERY_3.md](SF_EDGE_DISCOVERY_3.md)). Two wait for data (slow trend on gold, Shanghai premium), 24 are refused. No price was read, no trial used, no plan sealed.
- **The tools suffice:** an outside series can go from a sealed plan to a verdict with one script on the pattern of T2. No module was built.
- **Corrected:** two faults in the unused reader of outside series (a late old figure replaced a newer one; without holidays a figure from the day before one counted as known a day early), and the register of sources: the terms of FRED forbid to store its content. No recorded result is touched.
- **Open for the operator, both free, neither needed for anything that runs:** ask the broker for the swap rates of past dates; ask the Bank of England in writing whether its daily gold series of 1979 to 2017 may be stored and used for private automated research.
- **No cycle 4** before a new fact: a positive answer to one of the letters, a published effect above our cost, or a verdict of the scorecard.

<a id="od-67"></a>
### OD-67 · [P1] Scalping: end of P6, what P7 is, technical closure, research reorientation (2026-12-31)

- **Operator directive (2026-12-31, written):** the audit of P6 is accepted; PAPER and history show no advantage. No new variants of breakout, pullback and reversion that change parameters only. The formal end of P6 is prepared, the conflict between OD-57 and P7 is cleared, the slow
  commits are diagnosed, the gateway and the market state are finished, T2 stays closed, and the unmeasured mechanisms are put into one matrix. Nothing is installed or activated without approval.
- **P6 ends by the operator's own stop.** Its results, versions and evidence stay as recorded and are never pooled. No position is closed or changed for it.
- **OD-57 stays, and P7 is no exception from it.** OD-57 says "no protocol 7"; it was written when that meant a new trading idea, and is read so from now on. This P7 has the rules of P6 with a corrected fill. If the operator activates it, it is a **technical experiment about the quality of the fill**: no candidate, no evidence of an edge, no promotion, no closed
  family reopened. Criteria and duration are fixed beforehand in a plan with the sha256 `76f24d77…0a77`: at least 10 sessions and 300 entries, at most 20 sessions or 45 calendar days ([section 2](SCALPING_TECHNICAL_CLOSURE.md#2-p7-what-it-is-and-od-57)).
- **Slow commits:** the wait is in the storage path below PostgreSQL, most likely on the virtualisation host, which is not proven ([section 3](SCALPING_TECHNICAL_CLOSURE.md#3-why-protect_commit-is-slow)). No purchase and no change of the infrastructure; durability and risk limits stay. The next step is a read-only look at the host by the operator.
- **T2:** NO-GO as recorded, not repeated, criteria unchanged. What it closed and what not: [SF_RESEARCH_REORIENTATION.md](SF_RESEARCH_REORIENTATION.md#1-what-t2-closed-and-what-not).
- **Research:** no mechanism in the matrix is ready for a counted run; no module is built.
- **Done on 2026-12-31:** the operator stopped P6 (11:43 UTC) and had the gateway installed on both terminals with the market open ([record](../evidence/deploy/GATEWAY_437a684d_2026-12-31.json)).
- **P7 activated by the operator** on 2026-12-31 at 11:50 UTC ([record](../evidence/deploy/SCALPING_P7_ACTIVATION_2026-12-31.json)).
- **Open for the operator:** the stop of P7 at the end its plan names; whether a strategy on the agents' direction is given up when no agent knows it by session 130 of the scorecard.
- **Unchanged:** OD-07, OD-44, OD-57, OD-63, risk, Fusion, protocols 1 to 7 and their sha256, the hold-outs, the quarantine, the count of trials.

<a id="od-66"></a>
### OD-66 · [P1] Scalping PAPER: the real state of the market instead of a list of holiday dates (2026-12-31)

- **Operator decision (2026-12-31, written):** a holiday is no sufficient reason to refuse an entry while the instrument is really open for trading. Scalping follows the state of its own terminal (*****870) and the broker's hours; ticks alone are no proof;
  a state that cannot be determined blocks and is recorded; after a reopening the engine goes on by itself. The two workspaces and the assistant show the state and the reason.
- **What was wrong:** protocols 4 to 7 refused every session dated on a fixed list (24 to 26 and 31 December, 1 January, the US holidays, Good Friday). On 2026-12-31 gold had ordinary hours by the broker's
  [notice of 2026-12-14](https://www.ic.com/blog/holiday-trading-schedule-dec-2026-jan-2027/) and the engine opened nothing. Intraday was already judged by its quotes.
- **The rule** (`XAU-MARKET-STATUS/1`, sha256 `215528a42ed2aa31b3b9d3afb40387543f54739f8d84a28e1deb0ad6864bf5c1`, `services/market_status.py`): an entry needs the broker's hours, the terminal's own trade mode FULL (read about every 30 s, unknown after 3 minutes) and
  the protocol's live conditions. It stands above the protocols: their text and sha256 are unchanged, and only the holiday clause is replaced. Every experiment records it once, every new position names it and says whether its session is a holiday, and a new activation is bound to it.
- **Hours:** the weekly schedule in New York time, and for a holiday what the broker published. **A holiday without published hours** is traded on live evidence, except between 13:00 and 15:00 New York and the 30 minutes before: the broker's early closes of 2019 to 2026 fell there, and a
  position must be closable. If the market still trades at 15:00, entries go on.
- **A limit, stated openly:** MT5's Python interface does not give a symbol's session table. The weekly hours are therefore the documented ones (796 of 798 daily breaks in the broker's own bars), not read from the terminal. Reading them would need an MQL5 program in the terminal: not built.
- **Reopening:** the protocols' first hour without entries now also follows an interruption of at least 10 minutes in scheduled hours. This can only refuse more, never less.
- **Unchanged:** signals, exits, sizing, risk, spread, cooldowns, stream conditions, protocols 1 to 3, the measurement before an activation, the count of trading days (a holiday's session is traded, not counted), the holiday calendars of research data, Intraday's entries, Fusion, OD-07. Protocol 7 is not activated.
- **The gateway's correction (OD-65) is independent of it** and stays a release of its own.
- **Results:** entries in holiday sessions did not exist before. They carry a mark, so they can be reported apart.
- **Rollback:** an earlier release applies the old clause again; open positions keep their plan.

<a id="od-65"></a>
### OD-65 · [P1] Scalping PAPER: no entry at a price from before the decision, and three corrections of the data chain (2026-12-30)

- **Operator decision (2026-12-30, written):** audit and correct, before the final release, the PAPER entry with a quote from before the decision, ticks with a time in the future, the event replay and the gateway; say whether they touch protocol 6 or recorded results; no old
  study is repeated.
- **The entry, protocol 7** (`SQ-XAU-SCALP-PAPER-07`, sha256 `d645bca1888badd9c47d098e46016d564f51efe442f621e9991ff697fbfe3871`): protocol 6 with one difference. A tick fills an entry only when it was made, by the broker's clock, and arrived here at least 0.25 s after the decision was stored. The moment is the end of the pass that reserved the entry: the recorded
  reservation time is its start, and a slow pass decides up to 1.5 s later. An earlier tick never fills; without a later one the intent expires. A broker clock that runs up to 2 s ahead can still hide a slow delivery. The 0.25 s are the assumption of the recorded Raw cost profile, not a measurement.
- **Does it touch protocol 6? Yes.** Counted in production on 2026-12-30, times only: 59 of its 199 entries (30 %) used a quote from before the decision, 151 (76 %) one from before 0.25 s after it. Protocol 4: 17 of 87, protocol 5: 5 of 21, protocol 1 (polled quotes): 4 of 27. These counts are measured from the start of the pass, so the true shares are at least this high. Such
  an entry is a little too good, so the recorded results are if anything too favourable. They stay as recorded, are not computed again and are never pooled with protocol 7.
- **Ticks from the future:** they are counted in every hour, such an hour is not good, and an activation is refused. None of the 243 recorded hours is concerned. An open position can still be closed, because the price itself is current.
- **Event replay** (`techi-event-replay/2`): quotes of another feed are priced with our own spread and labelled modelled; a broken quote stays no price. No study used this replay on real data: no result is concerned.
- **Gateway:** after a rewritten history, ticks of one millisecond keep the terminal's order. It concerned only the first moment of a new stream, in which nothing opens and an open position is already inconclusive. The correction needs a new gateway image, whose installation restarts both
  terminals: a release of its own.
- **Unchanged:** protocols 1 to 6 (text, sha256, behaviour), a running protocol 6, its configuration, limits, sizing, signals, exits, costs, sessions; every lock; Intraday and Fusion.
- **Installed on 2026-12-31** with [v03.45.0-rc2](../evidence/deploy/V03450_RC2_DEPLOYMENT.json), without the gateway's correction; protocol 7 is offered, not activated.
- **Rollback:** an earlier release does not know protocol 7: it stops the experiment and protects open positions to their exit. Protocol 6 can then be activated again.

<a id="od-64"></a>
### OD-64 · [P2] Intelligent Edge Discovery, cycle 2 (2026-12-30)

- **Operator decision (2026-12-30, written directive):** one development programme with two separate directions, ProScalping and Smart Intraday; edge first, then a strategy; success is measured by new information, an advantage against a baseline
  and a net expectancy, not by modules. Technical steps go on without single approvals. International market intelligence is part of it, not a second programme.
- **Needs its own decision:** a purchase, a licence, the quarantine, protected periods, a run that an earlier decision ties to an approval, a change of risk or of a running rule, an installation, DEMO or REAL.
- **Unchanged by it:** OD-07, OD-44, OD-57, OD-63, the hold-outs, the count of trials, protocol 6, Fusion, two terminals. A closed family is not reopened by it. R013-EV is not repeated.
- **Champion and challenger:** rules only, no code, while there is no candidate ([section 7](SF_EDGE_DISCOVERY_2.md#7-champion-and-challenger)).
- **Not approved by it:** the installation of the package; it was approved on its own and came on 2026-12-31 with [v03.45.0-rc2](../evidence/deploy/V03450_RC2_DEPLOYMENT.json). The run of T2 was approved on its own on 2026-12-30 by the plan's sha256 `3750796a…24a2`.
- **Result:** [SF_EDGE_DISCOVERY_2.md](SF_EDGE_DISCOVERY_2.md): T2 ran once, NO-GO in all 4 units; closed without a variant. No qualified candidate.

<a id="od-63"></a>
### OD-63 · [P2] Research access of the assistant and a map of economic feasibility (2026-12-30)

- **Operator decision (2026-12-30, written):** two directions of the assistant's last analysis go on. **A:** its limit of tool calls no longer stops an analysis before its recommendations are stored: grouped
  reading, filters, structured summaries, continuation, calls kept for recommendations, limits in the settings. The safety limits stay and there is no second knowledge system. **B:** a research protocol for the cost of a gold trade against
  the size of the move, M1 to D1.
- **The third direction is not approved:** the 50 pairs of the shadow experiments stay as they are.
- **Trend on H4 and D1:** checked for changes only. History, classes and swap are as on 2026-12-27, so [OD-56](#od-56) stands and nothing was repeated.
- **Unchanged by it:** OD-07, OD-44, OD-57, strategies, risk, Fusion; the broker's M1 stays in quarantine.
- **Not approved by it:** a campaign, a backtest, a purchase, an installation. The run of the map needed its own approval by sha256. The installation of part A came separately: **installed on 2026-12-30** with
  [v03.44.0-rc1](../evidence/deploy/V03440_RC1_DEPLOYMENT.json).
- **The map was approved separately (2026-12-30, written, plan `34eb644c`) and run once the same day:** a DIAGNOSIS. One-bar trades on M1 and M5 do not pay in any session; H4 in London/New York and D1 can pay their costs, but proving a rule there needs more years than exist. No trial follows from it.
- **Built:** [AI_CONTROL_CENTER.md, section 11](AI_CONTROL_CENTER.md#11-the-limit-of-tool-calls), [SF_FEASIBILITY_MAP.md](SF_FEASIBILITY_MAP.md).

<a id="od-62"></a>
### OD-62 · [P2] Research intelligence, cycle 1 (2026-12-29)

- **Operator decision (2026-12-29, written):** four recommendations of the assistant are checked and developed as one package: the inventory of ticks and M1, the correction of L1 to L4, MFE/MAE as a
  diagnosis, and Edge Discovery before new strategies. The aim is a better capacity to research Scalping, not modules.
- **Evidence first, without an absolute block.** Before a new strategy is written: the existing evidence, a check for repetition, a baseline fixed beforehand, what is new, exploratory work kept apart from independent
  validation, and the full count of trials. Other hypotheses are allowed with a written reason and a recorded approval. An idea needs no positive study first.
- **OD-57 stays.** A closed family is not reopened without its own decision. As built, the approval of a counted test (password and code) records it: the card names the closed family. The operator may ask for a separate step.
- **Unchanged by it:** every earlier NO-GO, no study is repeated; the gates, risk, stops, targets, entries, recorded results, the running engines, Fusion, P1-2, OD-07; M1 stays in quarantine.
- **Not approved by it:** collecting ticks, exporting history, buying data, a historical run, an installation. The installation came separately: **installed on 2026-12-29 (UTC)** with
  [v03.43.0-rc1](../evidence/deploy/V03430_RC1_DEPLOYMENT.json).
- **Result:** [SF_RESEARCH_INTELLIGENCE_1.md](SF_RESEARCH_INTELLIGENCE_1.md). T1 was approved separately, run once on 2026-12-29 and ended as a NO-GO.

<a id="od-61"></a>
### OD-61 · [P1] First improvement cycle from the platform's own recommendations (2026-12-29)

- **Operator decision (2026-12-29, written):** the five recommendations recorded by the assistant are checked against code and records, none is taken as right because the AI
  wrote it. What is confirmed is corrected in one package with tests, an independent review, full CI and Security. Every recommendation is tied to its findings, change, commit,
  tests, release and a measurement after the installation. It is never called successful because code was written.
- **Restore test:** one real set may be restored in an isolated environment, never over production. This replaces the part of [OD-02](#od-02) of 2026-12-22 that ended the restore test. The
  copy outside the host stays off.
- **Unchanged by it:** risk, thresholds, quorum, models, weights, the active strategies, the experiments' protocols, P1-2, the protected period, OD-07.
- **Result of the audit** ([AI_CONTROL_CENTER.md, section 10](AI_CONTROL_CENTER.md#10-from-a-recommendation-to-a-measured-result)): two recommendations confirmed, three confirmed in part.
- **Not approved by it:** an installation. That came separately: **installed on 2026-12-29** with [v03.42.0-rc1](../evidence/deploy/V03420_RC1_DEPLOYMENT.json).

<a id="od-60"></a>
### OD-60 · [P1] AI Control Center: development approved with conditions (2026-12-28)

- **Operator decision (2026-12-28, written):** the five steps of [AI_CONTROL_CENTER.md](AI_CONTROL_CENTER.md) may be developed in `techi/development`. First the six defects; a stop must stay
  reachable on every screen, not only after closing the drawer. The register holds the full authorized record, without protected or licensed material.
- **Drafts:** written in a separate session that sees nothing of the chat; the check for diversity afterwards reads the whole record.
- **Quotas:** 5 drafts a day and 5 tests a week to begin with, changed by the operator in the settings, never fixed in code. They never replace the counting of trials or a validation protocol.
- **Paid campaigns** stay on the research page; the chat reads their state, cost and result. No unauthorized use of the subscription.
- **Review of a session** only when the operator starts it. The nightly run stays out until its authorization is verified.
- **Addendum (same day, written):** recommendations in four categories with checked evidence, a decision by the operator and a recorded outcome, in the existing tasks and Learning.
- **Not approved by it:** an installation, new spending, a historical campaign, a change of risk, Fusion, OD-07 or a gate, a challenger without a validated candidate, P1-2, NAS.
- **Installed on 2026-12-28 (UTC)** with [v03.41.0-rc1](../evidence/deploy/V03410_RC1_DEPLOYMENT.json) (operator's separate written approval).

<a id="od-59"></a>
### OD-59 · [P1] Claude for the assistant: on the server, with the operator's subscription (2026-12-28)

- **Operator decision (2026-12-28, written):** the assistant must not depend on another computer. The official Claude Code runs on the server around the
  clock with the operator's own subscription, if the provider's terms support it. The operator signs in personally through the official process. No API key,
  no automatic paid API use, no extracted token or browser cookie; a user of its own with limited permissions; only the TECHI tools and the existing
  authorizations. Intraday, Scalping, MT5, risk and the DEMO and REAL locks stay untouched.
- **Terms, read on 2026-12-28:** supported for the operator's own use with the unmodified program, "including where a platform hosts" it. Not for other
  users. The consumer terms still exclude reliance for buying or selling and advice about commodities: a residual risk the operator carries
  ([section 2](AI_ASSISTANT.md)).
- **Built:** a container of its own, the client in the api, sign-in state, limits and recovery. `CONNECTION_RELEASED = True`; `API_BILLING_RELEASED` stays False.
- **3.1B OD-1, condition 1** (the vendor documents the use) is met for this assistant only. The five Intraday agents keep their API accounts.
- **Installed on 2026-12-28** with [v03.40.0-rc1](../evidence/deploy/V03400_RC1_DEPLOYMENT.json) (operator's written approval). **Open:** the operator's sign-in.

<a id="od-57"></a>
### OD-57 · [P2] Closing general development; edge discovery, cycle 1 (2026-12-27)

- **Operator decision (2026-12-27, written):** general development ends, the search for an advantage begins: mechanism, falsifiable hypothesis, size of the effect, cost and power before any strategy. At most three families in the
  first cycle, each with its trials fixed beforehand and approved before a run. One run of the volatility check by its sha256 `948acd91`. Preparation and installation of the package from `47f7c53`
  if its final checks pass, with one restart of the API and one of the worker.
- **Volatility: NO-GO**, closed without a variant or a module ([SF_VOLATILITY_CHECK.md](SF_VOLATILITY_CHECK.md)).
- **Installation: v03.38.0-rc2 from `1fb7916`, 2026-12-27** ([record](../evidence/deploy/V03380_RC2_DEPLOYMENT.json)). The first package was not installed: the final check refused the research images of `47f7c53`: two Critical findings in Perl (CVE-2026-151128, CVE-2026-151129). They were removed, not waived (`b1c8ea2`), and a badly written
  probability no longer costs an agent's vote (`1fb7916`). The approval named another commit, so `1fb7916` got its own.
- **The technical phase is closed** with this release. What stays open is measurement, not development: the first probabilities of the five agents, and OD-07.
- **Cycle 1: no candidate** ([SF_EDGE_DISCOVERY_1.md](SF_EDGE_DISCOVERY_1.md)). Five mechanisms compared, none run: **not measured**, not failed. No new scalping study on completed M1 and M5 candles, no protocol 7.
- **Not approved by it:** the hold-out, M1's release from quarantine, COMEX with AI models, purchases, risk changes, DEMO or REAL, automatic installation of anything else.
- **Second decision (same day, written):** install v03.38.0-rc2 from `1fb7916` if no Intraday or Scalping position is open, nothing is running and the images, dry runs, backup and broker hours are in order. No module, campaign, audit or
  development cycle after it; every later piece of work needs a measurable research objective. The five refused hypotheses are recorded as not measured, the LAB defects that block a later experiment are listed apart.
- **OD-07 for protocol 5:** approved the same evening ([OD-07](#od-07)).

<a id="od-56"></a>
### OD-56 · [P2] From general development to measuring value (2026-12-27)

- **Operator decision (2026-12-27, written):** no further large programming phase. Decision Intelligence: only the smallest extension that puts a probability of the
  direction in every AI answer, with calibration, Brier score and the base probability; Fusion, risk and the trading decision unchanged. Volatility: no module, one simple
  reproducible experiment, method and criteria registered before the run; if it does not beat ATR14 after costs it is closed without more development. Trend on H4 and D1:
  documented only. Finish the present package and name what really needs installing. Then the priority is Edge First research, not new modules.
- **Not approved by it:** an installation, a historical run, OD-07, any use of the protected period.
- **Result:** `p_up_60m` and scorecard protocol 5 ([A7_DECISION_SCORECARD.md](A7_DECISION_SCORECARD.md)); the volatility plan, registered and not run
  ([SF_VOLATILITY_CHECK.md](SF_VOLATILITY_CHECK.md)).
- **Trend on H4 and D1, parked:** with 7.7 usable years a true yearly Sharpe ratio of 0.4 would be seen in 21 to 24 % of the cases; 38 to 45 years are needed for 80 %. No dated
  swap history exists, and holding index CFDs costs about 0.3 of Sharpe a year. It is reopened only with longer history and dated financing.
- **Open for the operator:** the installation, the one volatility run by its plan sha256, OD-07 for protocol 5. The run was approved and done the same day: [OD-57](#od-57).

<a id="od-55"></a>
### OD-55 · [P2] Multi-asset: history, swap nights, first study (2026-12-27)

- **Operator decision (2026-12-27, written):** export the 15 planned files from terminal 361 to the operator's computer for internal research if the broker's terms allow it, never below
  3.5 GB free on the terminal; correct the 9 swap nights a week to 7 with a new version of the cost model, keep every recorded result, name the ones it touches and repeat none;
  prepare the first study across the six markets (M15 and H1, one shared mechanism, doubled costs, correlation, stability, chance) with its criteria and trials fixed before any run.
- **Second decision (same day, written):** one run of the study by its plan sha256 `444138f8`. Result: **NO-GO** on M15 and H1, no variant, 2022 and 2023 not read.
- **Not approved by either:** an installation, any change of Intraday, Scalping protocol 6, Fusion or risk.
- **Result:** export complete, terms and files checked; `techi-swap-nights/2` and `techi-financing-model/2`; spreads measured from June 2026 ticks
  ([SF_MULTI_ASSET.md](SF_MULTI_ASSET.md)); the study [SF_MULTI_ASSET_STUDY_1.md](SF_MULTI_ASSET_STUDY_1.md).
- **Later:** after an installation of this code a new swing campaign needs a new cost profile (`/2`).

<a id="od-54"></a>
### OD-54 · [P2] Research on six instruments (2026-12-27)

- **Operator decision (2026-12-27, written):** develop multi-asset research in LAB for XAUUSD, EURUSD, USDJPY, US500, DE40 and XTIUSD: an instrument register, the
  existing engine and factory rules per instrument, learning across markets, an export plan. M15 and H1 first; H4 and D1 supported.
- **Not approved by it:** a historical run, the export of history, a data purchase, a third terminal, carry strategies without dated financing, an installation, any
  change of Scalping, the active Fusion, risk limits, P1-2 or `main`. Gold stays the main focus.
- **Result:** [SF_MULTI_ASSET.md](SF_MULTI_ASSET.md). No figure about any strategy exists.
- **Open for the operator:** the right to use the broker's history for this research, the export plan by its sha256, and the correction of gold's weekend swap (9 nights a
  week charged instead of 7, positions held over a weekend only). All three were decided the same day: [OD-55](#od-55).

<a id="od-53"></a>
### OD-53 · [P1] Market, COMEX and decision intelligence: development (2026-12-26)

- **Operator decision (2026-12-26, written):** develop, without a freeze and without a waiting date: continuous statistics by agent, model,
  prompt and fusion version; the economic calendar; session and M15/H1/H4 context; dollar and silver; freshness of every item; COMEX order
  flow on synthetic data; a LAB comparison of agents by function. One joint package, one Full CI and Security.
- **Second decision (same day, written):** install the package from `3b26a5e` with one API restart; the agents get the market context because its checks
  passed. [Record](../evidence/deploy/V03370_RC1_DEPLOYMENT.json).
- **Third decision (same day, written):** install market context 2, scorecard protocol 4 and the statistics without an agent's R from `820577b`
  ([record](../evidence/deploy/V03371_RC1_DEPLOYMENT.json)). COMEX: internal research of TECHI SHPK, `tbbo` first; no download before the cost and
  the rights are confirmed; processing on own computers is to be preferred.
- **COMEX decisions (2026-12-27, written):** GC history 2024-01 to 2025-09-24 bought (`mbp-1`, 71.19 USD) for local research with fixed rules; one run of the 66-trial study although one
  required data check failed, therefore exploratory. Result: **NO-GO for all eight conditions**, 2020 not bought ([SF_COMEX_EDGE.md](SF_COMEX_EDGE.md)).
- **Not approved by any of them:** another data purchase, COMEX data for AI or live use, OD-07, paid AI calls, a change of weights, risk limits or `main`.
- **Result:** [MARKET_AND_DECISION_INTELLIGENCE.md](MARKET_AND_DECISION_INTELLIGENCE.md). The context is behind `TECHI_MARKET_CONTEXT`: off by default, on in production.
- **Open for the operator:** OD-07 for the scorecard; the licence and a Databento key; a paid
  shadow for agents by function.

<a id="od-52"></a>
### OD-52 · [P1] Scalping PAPER: a quicker trend and a checked entry (2026-12-24)

- **Status: DECIDED 2026-12-24** (operator): protocol 6 (`SQ-XAU-SCALP-PAPER-06`); it starts only when the operator activates it.
- **24 December** (operator, same day: "open it now and close at 19"): this one shortened session may be traded, entries until 18:00 UTC;
  the broker closes at 18:45 UTC (notice of 2026-12-14). The text changed before any activation, so its first sha256 (`dd36c170`,
  v03.34.0-rc1) was never used by an experiment. Protocols 1 to 5 keep their holiday rule.
- **Finding:** BUY and SELL are carried out as decided, but EMA20/50 on M5 follows a turn late (median 137 minutes on synthetic
  turns), so entries went on against the new move. Nothing checked at the fill whether the signal was still true.
- **Changed:** M5 trend EMA9/21; breakout and pullback need the last 30 minutes on their side; a pullback needs a real touch; the price of
  every entry is checked twice (`level_lost`, `entry_chased`, `stop_too_tight`). Parameters were written down before the test.
- **Evidence (96 synthetic series, no market data):** in the two hours after a turn P5 gave 42 signals, 34 of them on the old side; P6
  718, 12 on the old side. Signals inside a false move 73 against 43. In a sideways market 1083 against 952, and 750 after the entry check.
- **Known limits:** more breakouts in a sideways market (423 against 295) and no fewer inside a false move (29 against 28). The check
  sees the first seconds only; a move taken back after minutes still ends at the stop. It also refuses about a fifth of the
  signals in a steady trend. This is logic on synthetic prices, never an edge; earlier diagnoses found a gross result near zero.
- **Unchanged:** protocols 1 to 5 (text, sha256, behaviour), the operator's configuration and limits, every other holiday, terminal `ea-scalping`,
  the locks. The AI context (DeepSeek) is not part of it; its benchmark is kept for later.
- **Rollback:** an earlier release does not know protocol 6: it stops the experiment and protects open positions to their exit. Protocol 5
  can then be activated again.

<a id="od-49"></a>
### OD-49 · [P1] Scalping PAPER: the operator's own risk values (2026-12-23)

- **Status: DECIDED 2026-12-23** (operator: the values are to be set freely, because this is PAPER and the test must run).
  Implemented as protocol 5 (`SQ-XAU-SCALP-PAPER-05`); it starts only when the operator activates it.
- **Finding:** in both sessions of protocol 4 the entries stopped for the rest of the day (within the hour after 13:00 UTC on 2026-12-22,
  08:13 UTC on 2026-12-23). Every later signal was refused as `daily_risk_exhausted`: the 3 % daily loss was nearly used, so no
  room was left for one more stop. The page could not raise it, and the shared 3 % of `risk_config.yaml` would have cut any
  higher value back.
- **Changed:** risk per position, aggregate stop risk and daily loss up to 100 %; holding time up to 12 h; cooldowns, spacing,
  entries per minute and spread wide. The shared limits of the Intraday engine (risk per trade, daily loss, open risk,
  positions, maximum drawdown, throttle) no longer apply to this virtual account.
- **Coverage condition removed** (operator, same day): the 7-day coverage measurement no longer refuses an activation of protocol 5. An
  outage of the server had closed it for hours. The measurement is recorded with the activation; the live conditions of version 4
  still refuse an entry on missing or late ticks. The text of protocol 5 changed before its first activation, so its first sha256
  (`351c29c2`, v03.32.0-rc1) was never used by an experiment. Protocols 1 to 4 keep their condition.
- **Unchanged:** defaults; signals, fills, exits, sessions; a stop on every position; the cost floors, the age of a quote,
  reward/risk of at least 1; 5 positions (the ledger has 5 slots); the margin rule; the kill switch and the emergency stop; the
  execution locks. Intraday, DEMO and REAL are not touched. Protocols 1 to 4 keep their text, sha256 and limits.
- **Reading:** a result under protocol 5 depends on the chosen values. It is never pooled with protocol 4 and is no evidence for
  such values with real money.
- **To know:** the account has no reset: a balance of 0 or less halts the run for good. Above about 5 % risk per position nearly
  every signal is refused for margin. A daily breaker that has tripped holds for the rest of its session, also after a new activation.
- **Rollback:** an earlier release does not know protocol 5: it ends the experiment (halted when its values are outside the
  earlier limits, else stopped) and protects open positions with their own stop and the earlier 3 % daily limit, which can close
  them sooner. A new activation is needed; wide saved values must first be saved again inside the earlier limits.

<a id="od-48"></a>
### OD-48 · [P1] Risk-based change classes A/B/C (P0, 2026-12-21)

- **Status: DECIDED 2026-12-21** (operator decision 2026-12-21: risk-based change classes A/B/C, P0). Implemented in
  `tools/release/delivery.py` (`risk_class_of`, `class_checks`; `plan` and `qa` print `risk_class`, `checks`, `controls`)
  and shown in the Fast plan summary (`tools/ci/ci_plan.py`). Matrix: [AGENTS.md](../../AGENTS.md) "Operator working rules".
- **Scope:** which checks and which release procedure a change needs. A change set gets the highest class of any of its
  files; a path no rule names is class C (fail closed).
  - **A, UI and presentation:** `dashboard/*` except the CRITICAL dashboard files (`api/client.ts`, `lib/auth.tsx`,
    `lib/webauthn.ts`, `pages/Security.tsx`, `package-lock.json`: C) and the API contract files (`api/types.ts`,
    `api/serverMessages.json`: B). Typecheck, related vitest, build, Playwright smoke; npm audit only when the dashboard
    manifest or lock changed; component-only deployment.
  - **B, research, analytics and internal API:** `research_engine/*`, the research worker, `maq_api/research/*`,
    `maq_api/factory/*`, `maq_api/services/ai_*` and `research_*`, the research and diagnostics routes, the API contract
    files, Python tests, CI and release tooling. Targeted tests and the API contract test; the full suite only when a
    shared module changed; a focused review only for research-integrity modules, the sandbox's isolation and the CI gates.
    Component-only deployment.
  - **C, trading, risk, execution, database, authentication, locks, gateways, migrations** and everything CRITICAL that
    is not reclassified, including the research-integrity core that stays critical: `research/{spans, firewall,
    datasets, trial_ledger, qualification, jobs, protocols, confirmatory_spans, agents}.py`, `research/validation_*`,
    `factory/{holdout*, promotion*, lifecycle, generator, research_lab}.py`, `services/ai_{accounts, registry,
    profiles}.py`, `research_engine/{runner, broker}.py`, the shared test fixtures and the lock guard tests.
- **Unchanged:** class C keeps the full `ci.yml` + `security.yml` on the exact candidate commit, independent review,
  verified backup, rollback, written approval, deployment window, 5-minute observation and lock checks. Every deployment
  of every class keeps operator approval, a backup before it and a verified rollback image. The trading locks
  (`BROKER_WRITES_LOCKED = True`, DEMO writes False), risk limits, the protected hold-out and independent review of
  critical changes are unchanged. `qa_level` (FAST / STANDARD / CRITICAL) still selects the tests.
- **Release evidence:** the full `ci.yml` + `security.yml` run only on the final candidate commit (no dispatch before the
  candidate is final); a Fast run is never release evidence. The PostgreSQL job of `security.yml` runs in 4 parts instead
  of 2, still proving that every collected API test ran exactly once (`postgres-complete`).
- **Amended 2026-12-23 (operator):** the full regression is no routine step any more, class C included. A small change is
  released on targeted local tests plus the automatic Fast run, and its deployment record names the checks that ran. The
  full `ci.yml` + `security.yml` and an independent review stay for large developments and for migrations, authentication,
  trading locks, broker writes, dependencies and the hold-out or research-integrity core. Where the two points above say
  otherwise, this one wins. Operator approval, backup, rollback, observation and lock checks are unchanged.

### OD-45 · [P1] Unified architecture consolidation, phase C1 (2026-12-04)

- **Reconciled 2026-12-30:** in production since v03.9.4-rc1 (2026-12-04); paid generation for research campaigns since
  v03.9.4-rc2. The status below is that of the day it was written.
- **Status: IMPLEMENTED on `techi/development`, not deployed** (operator brief "Unified Architecture Consolidation";
  architecture decisions of the operator). Paid generation stays unreleased: `factory.research_lab.PAID_GENERATION_FROM_UI`
  is still False, so no AI request is answered in production until the operator decides to release it.
- **One orchestrator:** research campaigns (`research.campaigns`). Generation and improvement are queued AI requests
  (`content.ai`) answered by the api (`campaigns.ai_step` / `ai_loop`); the worker never holds a credential.
- **One generator:** `factory.generator` (techi-generator/5) in CHILD factory campaigns (`research_lab.compose` +
  `factory.campaign.create`) with `parent_campaign`; never an operator workflow of their own.
- **One spending authority:** the factory reservations. `factory.campaign.parent_budget` sums every child; every
  reservation checks the parent's remainder under `lock_parent` (PostgreSQL advisory transaction lock). A child is
  created with a cap no larger than the remainder. The research campaign's former bookkeeping (`_spent`) is gone.
- **Backward-compatible generator extension:** optional pre-registration fields `parent_campaign` and `improvement`
  (`techi-improvement/1`: parent executable spec + `techi-dev-lesson/1` projection, firewall-checked at creation and
  before every call, rendered as quoted data by v5 only). Absent: the stored body and the prompt are byte-identical.
  No MT5 evidence or research snapshot is manufactured: only templates with genuine evidence and a recorded
  techi-market-research/2 snapshot are generator-ready (`campaigns.ai_template`); production today: one M15 template.
- **One registry:** accepted candidates are registered by `factory.dynamic_registry` (immutable ids) and enter the
  research pipeline (development screen, mandatory stress, robustness, ranking, learning) automatically.
- **Restart and dedup:** request ids are derived (never queued twice); a child has exactly one call; a request found
  running whose child holds a reservation is never called again (no outcome = `interrupted`, counted at its estimate).
- **Preregistered criteria:** absolute predictions of registered hypotheses (`research.qualification.predictions`,
  e.g. `r.mean at_least 0.1`) are enforced on the development gating run in campaigns and in the qualification stage
  (stricter only; recorded outcomes are never rewritten). The B3 hypotheses are not registered in production yet.
- **C2 (UI consolidation, 2026-12-04, development):** navigation = Dashboard, Strategy Research, Strategy Manager,
  Learning, PAPER Trading, DEMO Trading, Advanced Tools, Settings. `/research` is the one campaign workflow (AI model,
  objective, generator-ready families, counts, improvement rounds, budget priced by the existing `/factory/lab/preview`),
  `/strategies` the one strategy interface (manager + registry + research results/dossier), `/learning` the monitor
  (`GET /research/learning` `development`: tier D lessons and improvement rounds), `/advanced` the technical tools and
  history. The Research Lab creation form is removed (merged); `/factory?tab=...` and `/research?tab=...` links
  redirect to the new homes. No backend endpoint, table or service was added.
- **C3 (PAPER compatibility, 2026-12-04, development):** three PAPER engines stay, each for a different purpose: AI-signal
  PAPER (`services.signal_paper`, discretionary AI fusion, separate), EA PAPER (`ea`, the MQL5 EA executes
  `agent_quant_mt5` techi-strategy/1 versions live in MT5: experimental = not qualification, qualified = the formal
  path counted for paper_completed/demo_eligible) and exploratory research PAPER (`research_engine.exploratory`, the
  research engine replayed on closed candles: the backtest's own semantics, never qualification). Duplications removed:
  the replay now uses the research engine's ONE timeframe rule (`research.resolution` + `techi-aggregate/1` on the
  recorded M5 candles; parity with the backtest proven by test, H1 now replayable) and ONE exploratory eligibility rule
  (`qualification.exploratory_paper_eligible`). Strategy Manager shows the path research candidate -> exploratory PAPER
  -> EA PAPER (compatibility from `ea.service._version`) -> formal PAPER -> controlled DEMO (locked); the Trading
  Control Center shows EA portfolios and exploratory PAPER together. `mt5_candles` stays (the replay's input).
- **Strategy Manager:** every row and detail carries the research result (`manager.research_results`: stage, screens,
  preregistered checks, evidence, campaigns). Lifecycle TRANSITIONS are unchanged by design: `qualification_passed`,
  the hold-out and promotion stay with the factory protocol.

### OD-44 · [P1] Development learning eligibility (2026-12-04)

- **Status: IMPLEMENTED on `techi/development`, not deployed** (operator brief "Development Learning Eligibility",
  after B3 wave 1 closed at `d36df9f`). Takes effect with an approved deployment.
- **Two classes, never mixed:** `techi-trial-lesson/2` observations keep their tiers (Tier-G needs a reproduced
  validator result; Tier-X stays Tier-X and is never reclassified). `techi-dev-lesson/1`
  (`maq_api.research.dev_lessons`) are development-only diagnostics for the campaign improvement loop; they never
  claim validation, qualification or promotion.
- **Eligibility policy** `techi-dev-learning-policy/1` (one reviewed constant, sha256 recorded in every lesson):
  `authorized_dev` (never synthetic), learning-eligible, engineering PASS, window inside the released development span
  `xauusd-factory-is` and generator-visible at both ends (V, C, H, unclassified and RESERVED D such as the HistData
  robustness span never qualify), at least 30 trades. Technical failures have no evidence and never produce a lesson.
- **Allowlisted content:** expectancy before / after costs, cost sensitivity (the mandatory stress run), entry and
  exit diagnostics, session and calendar-month performance, stop / target behaviour, the comparison with the MEDIAN
  random strategy of the same trade structure (no percentile, threshold or pass/fail), each with evidence provenance
  and one testable hypothesis (`change` in a closed list).
- **Generator boundary:** the generator receives the executable fields of a specification only (never description,
  conventions or other free text); `research.firewall` is unchanged and checks every payload. Gate verdicts, benchmark
  percentiles, DSR, trial counts and validation data never appear.
- **Loop:** a version is improved only when it has at least one eligible development lesson; otherwise the attempt is
  recorded as skipped (not counted against `max_iterations`) and the generator is not called. A proposal becomes a
  documented hypothesis (evidence refs, lesson ids) and a new immutable version (identical or invalid proposals create
  none), re-tested automatically by the campaign. AI generation stays unreleased (`PAID_GENERATION_FROM_UI` False).

### OD-43 · [P1] B3 campaign rc-0002 corrective rules (2026-12-04)

- **Status: IMPLEMENTED in v03.9.3-rc2** under the operator brief "B3 Production Campaign Corrective Release"
  (2026-12-04); takes effect with the operator-approved deployment of that release. Root cause and evidence:
  `docs/phase-3/B3_RC0002_ROOT_CAUSE.md`, `docs/evidence/b3/HOLIDAY_CLOSURES_ICMARKETS_2024_2025.json`.
- **Timeframe resolution** `techi-timeframe-resolution/1` (`maq_api.research.resolution`): native, or MT5 M5 -> M15 /
  H1 (`techi-aggregate/1`), or third-party M1 -> M5 / M15 / H1 (`techi-aggregate-m1/1`); complete buckets only, never
  filled; anything else refused before scheduling and by the engine (`timeframe_mismatch`).
- **Documented holiday closures** `techi-xau-holiday-closures/1` (`research_engine/holidays.py`, sha256
  `aeb1df90…`): 18 IC Markets XAU/USD closures 2024-01..2025-09 from the broker's own notices, each matching the IS
  dataset exactly; closed time like the weekend, for IC Markets exports only. Undocumented gaps keep the fail-closed
  `gap_open_position` rule. No candle is created, no price interpolated, no fill improved.
- **Outcome semantics:** `NO_QUALIFIED_CANDIDATE` only after a complete evaluation; otherwise `INCONCLUSIVE` with
  `evaluation` = `completed_with_technical_errors` / `incomplete`. Recorded outcomes are never rewritten (re-read).
- **Recovery and accounting (OD-39 unchanged):** a linked recovery campaign re-submits only technically failed jobs as
  `attempt` N of the same evaluation; successful jobs are reused, never re-run. A failed attempt left no evidence and
  counts nothing; a recovered evaluation counts once (gating = N_sel unit, stress = N_raw only). A changed evaluation
  is never submitted as a recovery.
- **Planner 2:** new campaigns count an indicator's own timeframe in the warm-up; recorded campaigns keep planner 1.

### OD-38 · [P1] Mandatory cryptographic release signing (2026-12-04)

- **Status: DECIDED 2026-12-04, permanent operator decision (not a one-time exception).** Cryptographic release signing
  is no longer a mandatory deployment requirement for TECHI Quant and TECHI Gold Bot.
- **Effect:** `release.py verify` no longer refuses an unsigned manifest; with `--allowed-signers` + `--identity` it still
  verifies the OpenSSH signature (optional capability kept). No signing key is created and no release signer is
  configured by agents.
- **Kept, unchanged:** SHA-256 of the archive against the manifest, the recorded passing scan of the same image id,
  the platform check, commit traceability (clean clone, `dirty: false`), the immutable image digest, the fresh verified
  backup, the rollback image, and the explicit written operator approval naming release, commit and image digest
  (GOVERNANCE §4.1). No other security control changes (EA protocol HMAC manifests, auth, locks are unrelated).
- **First use:** v03.9.0-rc3 deployment 2026-12-04 (`RELEASE_STATUS.md` §6o).

### OD-37 · [P1] Multi-terminal decisions D-1..D-8 (2026-12-02)

<a id="od-37"></a>

Decided by the operator for the development scope and the release candidate. They are recorded in
[ADR-0022](../adr/0022-multi-terminal-execution.md) (Proposed).

| Decision | Content | State |
|---|---|---|
| **D-1** | A dedicated IC Markets MT5 DEMO account for `ea-scalping` (Raw Spread, USD, leverage 1:500, initial deposit 10,000 USD) | **COMPLETED 2026-12-02** by the operator. The account is created but not connected. Credentials only as host file secrets, never in Git or chat. The investor (read-only) password is used first. |
| **D-2** | 1.5 CPU / 2.5 GB RAM for the second MT5 container, subject to runtime capacity monitoring | ACCEPTED. Measured 2026-12-01: 8 vCPU, 13.4 GB RAM available. |
| **D-3** | Global locks always take precedence; terminal locks may only tighten them | ACCEPTED. Implemented in `terminal_gateways.permissions` and exhaustively tested. |
| **D-4** | AI Quant risk settings unchanged; EA Scalping profile 0.25 % per trade; risk profiles declarative only | ACCEPTED (`account_risk_limits.enforced = false`) |
| **D-5** | Build and validate the RC with migration 0021 | APPROVED for build and validation. A production deploy needs separate approval of the exact digest. |
| **D-6** | Complete the multi-terminal execution ADR | DONE: ADR-0022 (Proposed) |
| **D-7** | Prepare the second MT5 Docker terminal installation package; do not install | PREPARED: `compose.onprem.mt5-ea-terminal.yaml`, install runbook |
| **D-8** | AI Quant stays on `primary`; the TECHI Gold Bot is assigned to the future `ea-scalping`; no strategy activation | ACCEPTED (no assignment row is written until the terminal exists) |

REAL stays prohibited. No lock constant changes.

### OD-36 · [P2] Passkey (WebAuthn) sign-in on quant.techi.com.al

- **Options:**
  - A: a user-verified passkey is a full sign-in; password + TOTP and recovery codes stay as the fallback.
  - B: a passkey replaces only TOTP (password + passkey).
  - C: no passkeys.
- **Recommendation:** A. It cannot be phished, stores no shared secret, and works without the KEK.
- **Precondition met 2026-11-30:** the operator moved access behind NPM (`https://quant.techi.com.al`, Let's Encrypt
  `*.techi.com.al`). Passkeys are impossible on the IP edge.
- **Impact:**
  - new table and migration;
  - public route list 4 → 6;
  - new dependency `webauthn`;
  - ADR-0015 amendment "Passkeys".
- **Design:** [PASSKEY_DESIGN.md](PASSKEY_DESIGN.md).
- **Status: APPROVED A (operator, 2026-11-30).** Scope of the approval: implementation on `techi/development` based on
  PASSKEY_DESIGN.md and the ADR-0015 amendment; mandatory user verification; RP ID `quant.techi.com.al`, origin
  `https://quant.techi.com.al` only; password + TOTP kept as fallback and on the IP address; several named passkeys
  with last use and revocation; fresh reauthentication for registration and revocation; lockout threshold 10 with
  safe recovery; one release candidate prepared. **Not approved:** deployment or any production change (needs a
  separate approval).
- **Implemented 2026-11-30** on `techi/development` (PASSKEY_DESIGN §8–9). Lockout detail: a valid passkey signs in
  during a lockout and ends it (the lockout guards the guessable factors); failed assertions count towards it.

## Open W8 decisions (R6.3 research acceptance, 2026-11-28)

Source: `work/v0350-ea-accept/r63/w8/R6_3_W8_FINAL_RESEARCH_ACCEPTANCE.md` (status "STOPPED. Awaiting operator
approval"). The "GO" values in its §7 are **Lead recommendations**, not operator approvals.

| Id | Question | W8 recommendation | Same as | Status |
|---|---|---|---|---|
| QA-01 (High) | Research-mode drawdown-latch semantics and the G3 definition. The proposed G3 (DD < 3 %) plus the live 3 % latch is close to unreachable over two years (W8 §6) | Latch "record only" in research; G3 in R or per rolling window; must be decided before any R6.5 pre-registration | OD-16 | OPEN |
| QA-03 / D-R65-1 (Medium) | Which trial count N binds the DSR (G4)? N must not restart at 2; earlier R6 runs count; "N is never reset" (program N = 270) | Combined program N_raw binding; family N and N_eff reported | OD-17 | OPEN |
| R6.4.1 approval | Implement R6.4.1 (fix F-3 and F-4; F-2 commission-aware research limits optional), tests, lab compile, package | GO for local implementation (W8 §7, §8 step 1: "Your approval") | OD-14 | DECIDED 2026-12-03: A (F-3 Fix A, F-4, F-2 OFF by default) |
| W9–W13 | Windows acceptance runs with R6.4.1 (N-03 at W12 needs its own approval) | CONDITIONAL GO after R6.4.1 passes tests and QA | OD-14 | OPEN |
| W8 native artefacts | Supply the MT5 report, Journal and Settings for S01 and S02 | GO (operator action) | OD-15 | OPEN |
| W15 | A bounded autonomous DEMO execution campaign (S01 or S02, 3 trades) | **NO-GO** until W9–W13 PASS and an explicit approval; then an execution test only | — | OPEN (NO-GO recommended) |
| P4 / R6.5 | R6.5 research build and Campaign 6 | CONDITIONAL GO after the data foundation (P3) and QA-01 / QA-03 | OD-16, OD-17, OD-34 | OPEN |
| P5 | AI-signal PAPER counterfactual (read-only); any server A/B needs a deploy approval | GO for the read-only part | OD-23 | OPEN |

W8 verdicts that are recorded (not decisions): S01 FAIL (PF 0.44, E[R] −0.34) and S02 FAIL (PF 0.81, E[R] −0.10),
both NOT QUALIFIED; technical acceptance PASS; data CONDITIONAL. REAL trading: NO-GO (W8 §7).

## Earlier decisions still open (found in the record)

None of these is approved. Several are overtaken by later practice; closing them is OD-30 / OD-31. "Recommended
disposition" is a Stage 4 recommendation only.

| Where | Item | Recorded state | Observation (evidence) | Recommended disposition |
|---|---|---|---|---|
| D-18 | Q5: ADR-0013 (freshness, simulation integrity, provenance) | Not approved; "REVISE" recommended | The classifier is in the production lineage (A0 `02_…` row P2.5); ADR still Proposed | Accept with Amendment 1, or record REVISE (A0 A1-D13, OD-31) |
| D-26 block | 3.1B OD-1 (CLI in the cloud), OD-8 (Windows PC or VPS), OD-9 (AI model and budget), OD-10 (registry), OD-11 (ADR-0013) | "Still open" | OD-8 moot: MT5 runs under Wine in the VM (D-60; A0 row 3.7). OD-9 budget part rejected by the operator 2026-11-22 *(memory only)*. OD-1 / OD-10: NOT VERIFIED | Close OD-1, OD-8, OD-9 (budget part) as superseded; OD-11 → D-18 |
| D-50 | Acceptance of review R3 fixes R3-1 … R3-10, the ADR-0015 revision (§13.5), PostgreSQL 18.7 bookworm / trixie (§13.6) | "Open operator decisions" | Production runs `postgres:18.7-alpine` (A0 doc 07 §7); the Alpine choice exists only as draft D-55 | Record D-55 (or a successor) and accept or reject ADR-0015 (OD-31) |
| D-51, D-52 | GO items B-OP-2, B-REH-1, B-REV-1, B-ADR-1 and the 3.2b authorization | Open for the Linode deployment | The Linode target is superseded (A0 rows 3.1B, 3.2b) | Close as superseded (OD-30) |
| D-53 | Linode VM plan size, host hardening, NPM | Operator decisions for a VM that never ran TECHI | Current VM state NOT VERIFIED (A0 not_verified); H3-C OD-H3-14 asks keep / power off / delete | Operator decides decommissioning (OD-30); deletion is irreversible |
| D-55 … D-58 | PostgreSQL Alpine (D-55), on-prem replaces Linode (D-56), MT5 path (D-57), DEMO credential storage (D-58) | Drafts only, never appended (`H3_B_GOVERNANCE_DRAFTS.md`, "Nothing here is applied") | All four describe running production, partly in Proxmox terms; ADR-0018 (Accepted) amends "D-58 Rev. 2" although D-58 was never recorded | Re-draft for Hyper-V and record with an operator approval (OD-31) |
| H3-B §5, §6 | ADR-0010 Amendment 1 (mode-specific locks) and ADR-0012 Amendment 1 (DEMO writes through the gateway) | Drafts | The three lock constants are in code (CLAUDE.md "R5-H3-D additions"); ADR-0010/0012 stay Accepted without the amendments (A0 row H3-B) | Re-draft for the EA execution architecture before any lock change |
| H3-C §6 | OD-H3-1 … OD-H3-14 and OD-H3C-1 … 8 (Proxmox-era infrastructure decisions) | Open | The operator-approved target is one Ubuntu VM on Hyper-V (INFRA-02, 2026-11-16, *memory only*); Rev. 2 ADR text uncommitted | Close the Proxmox items as superseded; carry encryption at rest (D-A8-11), off-site (OD-02) and alerting (OD-27) |
| D-60 | ADR-0016 stays Proposed until P2/P3 pass and the operator accepts; licence and broker-terms review (criterion 9) | Open | P2 passed (A0 row 3.7); the gateway is in production; the MetaQuotes EULA review is NOT VERIFIED (A0 M-32) | Accept ADR-0016 Rev. 2 after the licence review (OD-31) |
| B-2 | Release signing | Deferred by the operator 2026-11-17 *(memory only)* | Releases ship unsigned; integrity = archive SHA-256 + image id + Grype manifest | Keep deferred while LAN-only (A0 A1-D10); record the deferral |
| v03.5.1 | OD-P1 … OD-P4 code defaults (`factory/promotion_decisions.py`); OD-P5 procedure | Shipped defaults, not operator decisions (`RELEASE_NOTES_v0351.md`) | OD-P4 `self_approval: allowed`, OD-P1 `False` (A0 M-08) | Decide with OD-11 before Part B ships |
| ADR-0021 | Automated execution of approved ensemble signals on DEMO | Proposed 2026-11-18; untracked file in the main checkout | The operator chose "fully automatic on DEMO" on 2026-11-18 (ADR text); later architecture makes the TECHI EA the single execution authority (Gold Bot D013-EA, Proposed) | Candidate SUPERSEDED (OD-30, OD-31) |
| Gold Bot D013-EA | The TECHI Strategy EA is the sole execution authority; AQ is the control plane | Proposed 2026-11-26 (`Gold-Bot docs/decisions/0013-ea-execution-authority.md`) | v03.5.0 is built on it (`docs/PROJECT_STATE.md` "Execution architecture") | Accept or revise together with ADR-0021 |
| Gold Bot research register | G6 … G10, N1 … N12, SPEC-01 … SPEC-09 | PENDING (`Gold-Bot docs/research/DECISION_REGISTER.md`) | Legacy D-programme; 10 PRs and 20 issues still open (A0 A1-F19) | Close as superseded with pointers (OD-30); detail in the Gold Bot docs (`GOLD_BOT_PENDING.md`) |

## Lower-level A0 decisions (not consolidated)

All OPEN. Source: A0 doc 19, last table.

| Id | Question | A0 recommendation |
|---|---|---|
| A1-D10 | Release signing (B-2): keep deferred? | Keep deferred while LAN-only; revisit on any exposure change |
| A1-D18 | H1 research basis (derived vs native bars) before any H1 campaign | Defer until the Campaign 6 scope is chosen |
| A1-D21 | Gemini API credit / billing tier | Operator choice; record it |
| A1-D22 | F17-A SL/TP representative and the Gemini `time_horizon` schema | Median of agreeing agents; make `time_horizon` optional |
| A1-D24 | R6-C S03–S06: keep disabled, delete or plan? | Keep disabled |
| A1-D26 | Priority of adaptive capital / trading modes / multi-MT5 | Defer until an edge exists |
| A1-D27 | Did R5 Stage B run; current state of Live PAPER / R5 / R6.2 on the Windows terminal | Provide collector ZIPs |
| A1-D28 | Next base-image bump under the 7-day rule | With the next maintenance release |
| A3-D05 | Keep `context_expired` as a scheduler trigger while no HYBRID consumer exists? | Keep (option a) |
| D-A4-09 | Storage for Learning Loop v2 records | A first, B once the external importer is stable |
| D-A5-05 | Tester parallelism and trial counting of attempts | Portable slots now; every started attempt is recorded |
| D-A5-07 | Research evidence storage and backup | Content-addressed files + append-only DB metadata in the existing backup |
| D-A5-09 | Compiler of record for research EX5 | Linux lab of record; Windows cross-check recorded |
| OD-A6-11 | Where Windows DEMO authorizations are signed | On an operator device with an asymmetric key; the EA holds only the public key |
| D7-04 | Transport for Windows worker / EA evidence | Host CLI import now; EA bridge heartbeat after the key decision |
| D-A8-10 | MT5 LiveUpdate in the production terminal | Record the build and alert; evaluate blocking |
| D-A8-11 | Encryption at rest for the production VM | Host-level encryption of the virtual disk |

## Operator decisions already given after D-60 (context, not new approvals)

These were given before A0 but never entered in this log. Each row says where it is written. *(memory only)* means
the only source is the Lead's memory notes: treat it as NOT VERIFIED until the operator confirms it in writing.

| Date | Decision | Evidence | Current relevance |
|---|---|---|---|
| 2026-11-16 | One Ubuntu 26.04.1 VM on one Hyper-V host runs the whole stack, MT5/Wine included (INFRA-02); not Proxmox | *(memory only)*; Rev. 2 ADR drafts (preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed); H3_B §8.1) | Base of OD-31; ADR-0016/0017 text still Proxmox on the release line |
| 2026-11-16 | Home dashboard access path chosen | *(memory only)* | M-28; OD-35. Differs from the ADR-0017 Rev. 1/2 access text |
| 2026-11-17 | Release signing (B-2) deferred | *(memory only)* | A1-D10 |
| 2026-11-17 | Secret rotation deferred; key-recovery material created | *(memory only)*; custody detail in restricted evidence | OD-03/OD-04 rotation; M-03 |
| 2026-11-17 | Off-VM backup copy (B-9) deferred "until we have a final" | *(memory only)* | OD-02, M-02 |
| 2026-11-17 | ADR-0018 UI-managed credentials accepted | ADR-0018 status line | In force |
| 2026-11-18 | Fusion quorum: missing agents abstain; BUY/SELL needs 2 agreeing agents | CLAUDE.md "Safety defaults" ("operator decision 2026-11-18") | In force |
| 2026-11-18 | "Fully automatic on DEMO" chosen as the ADR-0021 direction | ADR-0021 status line (untracked file); ADR still Proposed | Locks unchanged; candidate superseded |
| 2026-11-19 | Host privileges for agent sessions on the production VM; deploys, restarts and DB writes still need approval each time | *(memory only)* | OD-05, M-06 |
| 2026-11-19 | Regime agreement gate 0.66 | CLAUDE.md "Key Modules" (date only; operator attribution *(memory only)*) | In force |
| 2026-11-21 | "F17 final safe point": every deploy must be able to roll back to F17 | *(memory only)* | **Unsafe since schema 0007+** (A0 C-05, M-22); OD-13 |
| 2026-11-22 | No AI spend or budget limit; spend is controlled through the analysis schedule | *(memory only)*; A0 row 3.6 | In force |
| 2026-11-25 | ADR-0019 and ADR-0020 accepted | ADR status lines | In force |
| 2026-11-26 | Experimental PAPER risk: default 0.25 %, up to 1 % only with confirmation + reauth | `docs/PROJECT_STATE.md` on `techi/v0351-release` | Built into v03.5.1 Part A; not deployed (OD-10, OD-12) |
| 2026-11-27 | Scheduler ADAPTIVE_HYBRID with dry run off | *(memory only)*; state verified in the DB by A0 (`01_…` line 19, `04_…` §7) | In force |
| 2026-11-28 | External-disk backup without encryption; secret-bearing items excluded instead | Stage 4 brief §2 ("the operator chose this") | Stage 2 limitation ([SECURITY_AND_RISK](../SECURITY_AND_RISK.md#5-a2a1-stage-2-backup-limitations)) |
| 2026-11-28 | A2a.1 runs one stage at a time; each stage needs explicit approval | *(memory only)* | [GOVERNANCE](../GOVERNANCE.md#6-phase-stop-gates) |

## ADR status reconciliation (recommendations only; no status is changed here)

Recorded status = the status line on `techi/v0351-release` @ 1a21bd9 (`docs/adr/*.md`). Changing any status needs an
operator approval (OD-31). A0 sources: `M-30`, `A1-F09`, `A1-D13`, doc `02_…` §4.

| ADR | Subject | Recorded status | A0 observation | Recommendation |
|---|---|---|---|---|
| 0001 | Repository structure | Accepted 2026-11-03 | — | Keep |
| 0002 | Agent framework (PydanticAI 2) | Accepted 2026-11-03 | Use in the current api path NOT VERIFIED | Review at the next ADR sync |
| 0003 | Control room UI (Next.js + shadcn, Streamlit first) | Accepted 2026-11-03 | Amended by 0009 (React + Vite SPA) | Mark "amended by 0009" |
| 0004 | MT5 deployment: Windows VPS gateway, Wine for dev/CI | Accepted 2026-11-03 | Production gateway runs MT5 under Wine in the VM (D-60; A0 row P2: Windows gateway host SUPERSEDED) | Mark amended / superseded by 0016 when 0016 is accepted |
| 0005–0008 | Config validation, deferred domain models, gateway REST + long poll, risk-kernel rules | Accepted 2026-11-03 | — | Keep |
| 0009 | Phase 1 dashboard stack | Accepted 2026-11-14 | — | Keep |
| 0010 | Execution authorization boundary | Accepted 2026-11-14 | Amendment 1 (mode-specific locks) is draft only, but its three constants are in code (H3-B §5; CLAUDE.md "R5-H3-D") | Keep; re-draft the amendment before any lock change |
| 0011 | Operator-confirmed AI analysis | Accepted 2026-11-14 | Extended by ADR-0018 Amendment 3 (operator-enabled schedule) | Keep |
| 0012 | DEMO-only read-only gateway link | Accepted 2026-11-14 | Amendment 1 draft only (H3-B §6) | Keep; re-draft with 0010 |
| 0013 | Freshness, simulation integrity, provenance | **Proposed** | In production lineage; Q5 not approved (D-18) | Accept with Amendment 1, or record REVISE |
| 0014 | Cloud-first deployment on Linode | Accepted 2026-11-14 | Site is on-prem; Linode never ran TECHI (D-53) | Candidate **SUPERSEDED** by 0017 |
| 0015 | Local security foundation (auth, TOTP, file KEK, CLI runner) | **Proposed** | In production; host TOTP enrolment amendment pending (`HOST_TOTP_ENROLMENT_ACTIVATED = False`) | Accept (with the amendment recorded) |
| 0016 | MT5 under Wine for DEMO | **Proposed** | In production since P2; current deployed gateway commit f397d0b (v03.5.0); Rev. 2 text preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed); licence review open | Commit Rev. 2, then accept |
| 0017 | On-premises deployment | **Proposed** (release-line text and README say Proxmox) | Production on one Hyper-V VM since 2026-11-16; Rev. 2 (Hyper-V) preserved on branch `techi/docs-recovery` (A2a.1 Stage 5; still Proposed); Rev. 2 still says "G-7 is open" although D-59 closed it; access text differs from the current home access path (OD-35) | Update Rev. 2, commit, then accept; supersede 0014 |
| 0018 | UI-managed credentials | Accepted 2026-11-17 | Missing from the release-line ADR README; amends the never-recorded D-58 | Keep; add to README; record D-58 |
| 0019 | Market-only strategy research | Accepted 2026-11-25 | — | Keep |
| 0020 | Single-MT5 strategy router (record only) | Accepted 2026-11-25 | 0 assignments in production (A0 row) | Keep |
| 0021 | Automated DEMO execution of ensemble signals | **Proposed**; file preserved on branch `techi/docs-recovery` (A2a.1 Stage 5) | Overtaken by the EA single-execution-authority architecture (D013-EA, Proposed) | Candidate **SUPERSEDED**; commit as superseded for traceability |

ADR README (release line): lists 0017 as Proxmox, omits 0018 and 0021, and mixes Chinese and English rows (A0 A1-F09).

## A6 data decisions (operator, 2026-12-03, Wave 2 brief)

| Item | Decision |
|---|---|
| Clock rule | `techi-histdata-clock/1` accepted as the evidence-supported normalization rule (`acquisition.clock.APPROVED_RULES`). Original timestamps and the versioned rule are preserved with every tick and bar |
| Spans | `xauusd-histdata-d` 2018-01-01→2021-12-31T00:00Z = D (reserved: executable for development, not generator-visible); 2021-12-31→2022-01-03 = embargo (U, not executable); `xauusd-histdata-v-candidate` 2022-01-03→2024-01-01 = V (reserved: protected now, not validation-eligible). Recorded in `research/spans.py` |
| Coverage rule | `techi-coverage/1`: a source month with more than 24.0 h of intraday outages (gaps ≥ 30 min, daily break excluded) is excluded from every eligible validation window. 2023-02…07 excluded; 2020-11 (24.0 h) passes at the threshold, recorded as borderline |
| V eligibility | not granted before the exposure, integrity and statistical-power checks |
| Development sources | initial screens on `xauusd-factory-is` (2024–2025); HistData D 2018–2021 for later robustness; sources kept separate, never pooled |
| Still pending | OD-07, OD-28, A2 P0 and D3 (deferred) |


## Operator decisions 2026-12-09 (afternoon): R6.4.4 sequencing and release v03.13.1-rc1

- **Gold Bot R6.4.4 / D-DUR-1 (roadmap decision 9, P1-12): DEFERRED until R6.4.3 Phase A acceptance.** The operator
  first selected option C (a versioned PAPER v1.1 component with fresh EX5 native acceptance) and amended it the same
  day: implementation had not started in the Gold Bot repository (working tree clean at `24caa06`; nothing applied,
  committed or packaged), so it is deferred. Preserved without extension, outside Git: the release preparation, the
  `/2` patch (sha256 `1af05e19…cb02`) and the obsolete source re-pin proposal (`tasks/goldbot-r644/`). Constraints kept:
  the frozen PAPER (`418d1cd` / EX5 `446aa496`) and R5 (`fe31222`) baselines are not modified; the authorized R6.4.3
  Phase A package (`1f1e6ac2…4312`) is unchanged; protocol `/2` is not deployed or activated in production (the mt5
  gateway side of G3 stays undeployed). When it resumes, the track is option C (PAPER v1.1 + fresh native acceptance).
- **v03.13.1-rc1 approved and deployed** (api + worker; `3b302cb` lifecycle recovery consistency, `f5a47f4` campaign
  wizard and P1-07); record `docs/evidence/deploy/V03131_RC1_DEPLOYMENT.json`.
- **Scope rule (operator, 2026-12-09):** the objective is stabilization and completion of the existing system; the
  December 8 MASTER_COMPLETION_ROADMAP is the authoritative scope; no new features, modules, versions or development
  phases beyond it; no further full audit. Locks (True / False / False), automated local and NAS backups, issue #25,
  OD-28 and the two-account architecture (*****361 AI Quant, *****870 Gold Bot) are unchanged.

## Operator decisions 2026-12-09 (evening): final stabilization C1-C6

- **C1 APPROVED and executed:** v03.13.2-rc1 (trial accounting memo + P1-10 `campaign_jobs`, migration 0022, backfill 294
  links; record `docs/evidence/deploy/V03132_RC1_DEPLOYMENT.json`).
- **C2 CONDITIONALLY APPROVED; executed partially:** launcher, worker, postgres and the primary terminal; the ea-scalping
  terminal is deferred (its account needs a dashboard reconnect after a restart; isolation option B). No VM resize
  (cap-backed capacity would need about 12 GiB RAM; recorded, not requested).
- **C3 DEFERRED:** no SMTP configuration, no external notification, no new monitoring service.
- **C4 PARTIALLY APPROVED; executed:** the stale UFW 8443 rule removed (0 packets, no dependency). rpcbind / statd, the NAS
  configuration and the NPM -> api architecture are kept; no TLS or network-service change.
- **C5 APPROVED; executed:** 35 verified obsolete images, one exited container, one empty network; volumes, databases,
  MT5 data, backups, release archives and frozen EA artifacts kept; root 69 % -> 51 %.
- **C6 APPROVED; executed:** syft 1.57.2 installed from the verified release (checksum), existing gitleaks 8.30.1 and
  age 1.3.2 authorized for `release.py attest` / `bundle`; attest ran for v03.13.2-rc1.
- Scope freeze unchanged: no new features or phases, no R6.4.4, no Windows, no paid AI, no protected data, no broker
  execution; locks True/False/False; automated local and NAS backups kept; D1 remains deferred.
- Evidence for C2-C6: `docs/evidence/ops/STABILIZATION_C2_C6_20261209.json`.

## Operator decisions 2026-12-09 (closure): stabilization phase closed

- **v03.13.2-rc1 accepted as the production baseline.** The system stabilization implementation phase is CLOSED with the
  documented residual limitations (docs/PENDING.md "Residual low-severity findings"); none is marked fixed and no
  statistical-correctness requirement is waived.
- C1 accepted. C2 partial implementation accepted; the ea-scalping limits and the sandbox peak measurement are deferred.
  C3 SMTP deferred. C4 accepted within the approved scope. C5 accepted. C6 accepted. The D1 restore drill remains
  deferred. No VM resource upgrade at this stage.
- Two-account architecture kept: *****361 = AI Quant (primary), *****870 = Gold Bot Scalping (ea-scalping).
- Roadmap and scope frozen: no further release, development cycle, optimization wave or full audit; no implementation or
  production change until the operator is available on Windows. Next session: the consolidated operator checklist
  (Windows native acceptance, MT5 account and credential verification, remaining EA gates, operator decisions, strategy
  qualification prerequisites), kept outside Git with the stabilization task records.

## Gold Bot R6.4.3 stage A0 (2026-12-09)

- **A0-DEV-1 ACCEPTED (operator, written, 2026-12-09):** "I accept that R6.4.3 stage A0 was compiled with the existing
  MetaEditor build 6380 (SHA-256 0F1F2386D27B3996DBAD4D2CBF2B060AC1F3D536FCD38D4885D92B7A4E46C9AF) of "MetaTrader 5-3 ic"
  via CLI on the isolated source directory C:\TECHI-R643-Build instead of a new portable compile-only copy (A0.5/A0.6).
  I confirm that no MT5 terminal was launched, the MetaEditor GUI was not opened, and no broker or MQL5.community login,
  chart or account was used for the compilation. The four EX5 hashes reported on 2026-12-09 are the R6.4.3 A0 binaries
  of record. I acknowledge that the original CLI arguments were not recorded in the historical evidence JSON."
- Technical basis: closure check v3 PASS (compile closure of the four entries 34/34 inside the isolated tree, 0
  unresolved, 0 angle includes; the assembly template TechiGoldDemo/DemoPlatform.mqh is not a compile input and equals the
  assembled TechiGoldDemoTree/Platform.mqh, 3e594141…00ec; 4 logs 0 errors / 0 warnings, every logged source path in
  the closure); return ZIP 7BBC157F…393B. An earlier v2 check failed on a static false positive (that template); its
  ZIP A53D9232…C42E is kept as failed evidence.
- **Stage A0 CLOSED.** EX5 of record: TechiScalpEA 4c1abe11…7790, TechiScalpProbe 2dae51ac…5f3f, TechiScalpSmokeDrill
  c96720b3…1da7, TechiScalpSmokeTest fb6df3ab…75f9.
- **A1 done (agent, offline):** `--release r643` package from commit 5a1def5, check PASS 411; package
  `TECHI-EA-Windows-ProScalping-R6.4.3.zip` sha256 **14ee6386479abf29a771c140a85b0b736273268c52cda8aa7664a8199caa7d34**;
  frozen R6.4.2 package 14/14 unchanged. Next: W9 and offline terminal preparation (no login); the 870 login and the
  isolation window need separate operator approval; Phase B and W15 stay unauthorized.

## Operator decisions 2026-12-10

- **H8 Rev3 approved:** C span (xauusd-factory-oos) data for FUNCTIONAL native acceptance only; window
  2026-05-01..2026-08-01 (ToDate exclusive); reuse of the downloaded real-tick cache; no DST transition inside the
  window recorded as a residual limitation; Rev2 package and the EX5 2C7971F8…E191 unchanged (no recompile); one
  automated Windows campaign (A1-A11). The EX5 stays PENDING until the complete evidence is reviewed. Package
  `h8-native-acceptance-93d1af0ed2dd-w20260501-20260801.zip` (578fa7c7…), builder commit 54c9839.
- **G4 restoration executed** after CP5: techi-mt5-ea-1 started 14:11:44Z (start, not recreate).
- **System Health option A approved:** the legacy backup cycle and the prune timer write the Backup & Recovery status
  record (opt-in, best effort); the api accepts the host monitor's `backup_offsite` check.
- **v03.13.3-rc1 deployment approved, executed 16:03Z and accepted as the production baseline**
  (`docs/evidence/deploy/V03133_RC1_DEPLOYMENT.json`; api 8c9be11e, host tools e44d988, no migration; rollback target
  v03.13.2-rc1). Known limitation: the panel's retention line shows the full-mode policy.

## Operator decisions 2026-12-11

- **H8 Rev3 native functional acceptance: ACCEPTED WITH DOCUMENTED LIMITATIONS.** 11/11 PASS:
  - A1-A9 come from campaign attempt 5, which a planned Windows Update restart interrupted during A10. They were
    reused byte for byte after hash verification.
  - A10 and A11 come from the recovery run.
  - A8 is byte-identical to A1.
  - All runs were offline, with no login and no order path. The window is 2026-05-01..2026-08-01, before the hold-out.
  - Final evidence ZIP sha256 `b486ecfab0a25f970e99f7557cb921b60ec044eb093b6567875993e27ab83766` (kept outside Git).
  - EX5 `2c7971f8…e191` (MetaEditor 6386, source tree `93d1af0e…`, compiled once).

  Accepted limitations:
  - 4 minutes without real ticks (0.0044 %, MT5-generated ticks), accepted exclusively for this functional campaign;
  - the native trailing-median rollover condition was not exercised;
  - no native DST transition.

  Functional acceptance only: no financial qualification, no trading, DEMO or REAL authority, no lock change.
- **EX5 allow-list acceptance change: prepared for REVIEW ONLY, not applied.** The change moves
  `TechiSpecResearchEA.ex5` from `pending` to `entries` with role `research_executor`, and `SPEC_INTERPRETER` gets
  the sha256 and the ACCEPTED state. Targeted tests pass, and no permission is expanded. Until a separate approval
  applies it, the repository keeps the EX5 PENDING; release and deploy are separate decisions.
- **Phase A final closure audit: Phase A is NOT closed.** H8, the v03.13.3-rc1 baseline, backup and recovery, the
  Docker 361 / 870 restoration and the locks are in order. The open items are:
  - the Gold Bot R6.4.3 native Phase A has no evidence bundle for W10.6-W14, W11-A, A-1 and FC-1..FC-7 (only the
    operator's aggregate PASS statement of 2026-12-10 exists);
  - there is no written R6.4.3 Phase A acceptance;
  - deviation PA-DEV-1 has no written disposition.

  These need operator decisions. Phase B, W15, autonomous DEMO and REAL trading remain unauthorized.
- **Record correction (2026-12-11; nothing backdated).** The operator's original written approval of
  2026-11-30 12:32Z reads: "Accept the G0 incident-specific waivers for I-01, I-03 and I-04, subject to documented
  residual-risk checks. Do not classify the exposed holdout as untouched. Approve OD-06 option A and OD-23 option A."
  It was recovered from the session record. PROJECT_STATE and SECURITY_AND_RISK §4 already state it. The earlier
  statements "No waiver has been granted" in this file (A0 summary and the "Also OPEN" note) and in GOVERNANCE.md
  predate that approval and are superseded. GOVERNANCE.md now states the waiver and OD-06 A; the historical text here
  is left unchanged.
- **PA-DEV-1 record (R6.4.3 Phase A; facts only, no disposition inferred).** The operator recorded the following on
  2026-12-09:
  - the first logins used the master password (three master-mode authorizations, 22:45:35 / 22:46:04 / 22:48:47 CET)
    and were "rejected by our Phase A acceptance criteria";
  - the investor password was set through MT5 "Change investor (read only) password";
  - investor authentication followed at 22:50:16, with zero positions and orders, no trade line, and Docker 870
    stopped throughout;
  - "Continue the existing Phase A acceptance sequence after the remaining B1.5/B1.6 checks pass", followed by
    "B1 is closed PASS".

  The Docker restoration of 2026-12-10 verified that the master credential was preserved. No explicit written
  disposition of PA-DEV-1 exists; it remains an operator decision.
- **R6.4.3 Phase A results record.** On 2026-12-10 00:12Z the operator reported: "Windows B9 completed: PASS", "W14
  evidence collection: PASS", "FC1–FC7 final checks: PASS", "Duplicate instance protection: PASS". This is a results
  report, not a written Phase A acceptance; the per-step evidence files are on the Windows machine. A read-only
  collector (`R643_EVIDENCE_COLLECTOR.ps1`, kept outside Git) is prepared to retrieve them. Phase A acceptance stays
  pending until that evidence is reviewed and the operator accepts it in writing.
- **R6.4.3 Phase A evidence recovered (2026-12-11, read-only).** The read-only collector run on the Phase A Windows
  machine (evidence ZIP sha256 `a5193167728aae5ab847082a60af143ada9b769020715beed5308d634b1795f6`, kept outside Git)
  returned the original helper outputs. Results:
  - **PASS:** W9 (A1 / rev2 / rev3), W10.7, W11-A.1-3, A-1, FC-1..FC-7 and W14.
  - Key file hashes: FC6 `E16E8C0F…919E`, FC7 `A0F00F2A…84F6`, W14 helper record `BE19D6A1…1D42`, W14 collector ZIP
    `E19BCA62…8746` (26 entries, no key / accounts / .ini file, logins masked).
  - **B9:** "TechiScalpEA removed" at 2026-12-10 01:10:55 CET.
  - **Journal:** the 3 master sessions of PA-DEV-1 synchronized with 0 positions / 0 orders; every later session was
    investor mode; no deal or order line on either day.
  - **Stop-rule deviation (proposed PA-DEV-2):** two checks were repeated after a procedural FAIL; both originals are
    kept:
    - A-1 after, re-checked 30 s later: log flush latency; the refusal line is logged at 00:57:14 CET;
    - FC-7, check run before its edit, then repeated in the correct order.
  - FC-8 (optional) was not run.

  The evidence is complete. R6.4.3 Phase A acceptance remains an operator decision: PA-DEV-1, PA-DEV-2, FC-8 and the
  written acceptance.

## Operator decisions 2026-12-11 (final): Phase A closed, operational transition

- **D-2 PA-DEV-1: ACCEPTED** as a documented campaign-specific deviation (no precedent).
  - **Basis, checked against the recovered evidence (ZIP `a5193167…95f6`):**
    - the three master sessions (22:45:35, 22:46:04 and 22:48:47 CET) each synchronized with 0 positions and 0 orders;
    - there is no deal or order line in either day's journal or Experts log, and the EA ledger holds no execution
      event;
    - the read-only password change completed at 22:49:57; every later session is investor mode (4 on 12-09 from
      22:50:16, 8 on 12-10);
    - only *****870 was ever authorized on this terminal;
    - Experts log: no EA output during the master window (first line 23:49:42 CET, the install probe);
    - Algo Trading OFF is evidenced from 23:49:42 onward (`algo_trading_terminal` false in the probe, W10.7 and final
      EA status).
  - **Limitation (unverified, not invented):** that the R643 login dialog kept no saved password rests only on the
    operator's statement "B1 is closed PASS". `accounts.dat` was deliberately never read. No terminal screenshot of
    History or Navigator is in the evidence: History rests on the journal and ledger equivalents above.
- **D-2b PA-DEV-2: ACCEPTED** as a documented procedural deviation. The original FAIL files are kept, and the
  chronology is not rewritten:
  - A-1 after: FAIL 00:57:59, PASS 00:58:29 CET (log visibility);
  - FC-7: check run before its edit (FAIL 01:07:43), then edit 01:07:55 and check PASS 01:08:26.
- **D-3 R6.4.3 Phase A: ACCEPTED WITH DOCUMENTED LIMITATIONS.** The acceptance applies exclusively to:
  - the rev3 package `0ed830fc…f26ef`;
  - data folder `CA7C95E9…ECE4`;
  - the recovered evidence: W9, W10, W11-A, A-1, FC-1..FC-7, W14 (collector ZIP `E19BCA62…8746`) and B9.

  It is technical and functional acceptance, not financial qualification or trading authorization. The data folder
  is latched (EMERGENCY_STOPPED, exec_failures 3) and is never reused.
- **D-4 FC-8: SKIPPED** (optional, not executed).
- **Phase A: CLOSED (2026-12-11).** H8 Rev3 was accepted with documented limitations earlier the same day. Phase B
  and W15 requirements are not Phase A conditions.
- **D-5 AI-signal PAPER scheduler: APPROVED for reactivation** with the existing configuration (PAPER only).
  - The supported path is the dashboard schedule switch with the operator's reauth (ADR-0018 Amendment 3), so the
    operator performs the switch.
  - Pre-checks (read-only, 2026-12-11): locks True/False/False; risk enforcement enabled (1 % per trade, stop loss
    required); `execution_config` enabled false / dry_run true; 0 open PAPER positions; schedule M15 XAUUSD, 30 min,
    max 40 runs per day, 4 agents.
  - No broker permission changes, and no paid research is activated.
- **D-6 H8 EX5 allow-list: APPLIED LOCALLY.** Commit `76183ba` applies the reviewed patch `57d6cc36…42df` unchanged:
  `research_executor` only, the exact EX5 `2c7971f8…e191`. Targeted checks: 329 passed. Not pushed, not deployed on that day (in production
  since v03.13.4-rc1, 2026-12-11; reconciled 2026-12-30):
  production changes only with a reviewed API image and a separate approval.

## Operator decisions 2026-12-11 (evening): operational baseline

- **v03.13.4-rc1 ACCEPTED as the operational production baseline.** API `b7c57c3f…` from commit `478c699`, deployed
  14:22Z. The H8 native research executor EX5 `2c7971f8…` is allow-listed as `research_executor` only. Record:
  `docs/evidence/deploy/V03134_RC1_DEPLOYMENT.json`. Rollback target: v03.13.3-rc1 (`8c9be11e…`).
- **Push approved** for `0242bbb` (deployment record) and `d62bb8f` (reviewed gitleaks false positive: the public
  v03.13.3-rc1 image digest in the rollback line).
- **Deferred:** the informational CLI `maq-api research native executor` fails inside the image (interpreter
  `SOURCE_ROOT` resolves under the virtualenv, not `/app/tools`). The capability, plan, package and acceptance paths
  are unaffected. No fix now.
- **Unchanged:**
  - the AI-signal PAPER scheduler stays active;
  - locks True/False/False, risk limits and production configuration;
  - paid research, automated DEMO and REAL are not activated.
- Operations continue through the dashboard.

<a id="state-20261219"></a>
## Implementation state, 2026-12-19 (facts from deployment records; no decision is made or changed here)

| Decision | What is in production | Evidence | Still open |
|---|---|---|---|
| OD-02 | Encrypted local backups every six hours, verified; the off-VM (NAS) copy is off by operator policy since 2026-12-13 | RELEASE_STATUS, policy note of 2026-12-13; `V03261_RC1_DEPLOYMENT.json` | Custody record. A real restore test is not required (operator, 2026-12-22; never done) |
| OD-25 | The primary gateway re-detects the server clock after a verified login | `V03250_WEEKEND1_DEPLOYMENT.json` | The DST switch of 2027-03-14 is observed when it happens |
| OD-27 | Health check every five minutes, ten checks, journal and local outbox | AQ #14; RELEASE_STATUS | The e-mail sender: an account and its credentials from the operator |
| OD-29 | GitHub Actions has run nothing since 2026-12-01; both workflows start by hand only. The operator chose GitHub for the next full run | `.github/workflows`; AQ #15; [OD-29](#od-29) | A first passing run (met 2026-12-19, see the [update of 2026-12-22](#update-20261222)); possibly the workflow files on `main` |
| OD-31 | ADR statuses are unchanged | reconciliation table above | The operator accepts 0013, 0015, 0016 and 0017 and marks 0014 and 0021 superseded, or not |
| OD-32 | The api runs as the least-privilege role `techi_app`; migrations run as the owner | AQ #13; role probes in every deployment record | The written choice |
| OD-36 | Passkey sign-in on the public address | `V0361_RC1_DEPLOYMENT.json` | - |
| OD-01, OD-07, OD-10 to OD-13, OD-28, OD-35 | No change | register above | The operator's decision |

Scalping Experimental PAPER (AQ #31 to #37): the operator approved its limits on 2026-12-19, then Phase A and, the same day, the
controlled Phase B deployment of v03.26.1-rc1. The activation is **not approved**.

<a id="update-20261222"></a>
**Update 2026-12-22 (facts from records; no decision is made or changed here).** Activations of Scalping Experimental PAPER
are the operator's own actions in the dashboard (password + TOTP); no agent activates one.

| Item | Fact | Evidence |
|---|---|---|
| Scalping protocol 1 | Activated by the operator on 2026-12-19; the experiment ran on `primary`; the scalping account was already stopped when protocol 4 was activated | NEXT_ROADMAP state table; [activation record](../evidence/deploy/SCALPING_P4_ACTIVATION_2026-12-22.json) |
| Scalping protocol 4 | Offered with v03.29.0-rc1 (2026-12-21); activated by the operator on 2026-12-22 at 01:57:04 UTC on `ea-scalping` (Raw Spread, *****870), protocol sha256 `06ca8dd9…`, configuration `ef095f1b…` | [activation record](../evidence/deploy/SCALPING_P4_ACTIVATION_2026-12-22.json) |
| OD-29 | Closure condition met: first manual full run passed 2026-12-19; `fast.yml` per push since 2026-12-20 | [OD-29](#od-29); [record](../evidence/release/CI_PERFORMANCE_2026_12_20.json); the recorded closure awaits the operator |
| Repository | `techi-agent-quant` is public | [OD-29](#od-29) context (2026-12-19) |
