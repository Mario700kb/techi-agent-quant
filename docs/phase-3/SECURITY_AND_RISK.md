# Phase 3 — Security and Risk Design

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** For the internet-facing deployment, [CLOUD_SECURITY](CLOUD_SECURITY.md) **extends** this document: TOTP, `__Host-` cookie, proxy trust and blockers B1–B7. §4.1–4.4 (KEK in the OS keyring) is **superseded for the cloud** by the file KEK provider (CLOUD_SECURITY §4, D-31). The envelope format, AAD, rotation, recovery and fail-closed rules are unchanged. §5, §6, §9 and §10 apply unchanged.

- Status: **Phase 3.1 final review, 2026-11-14.** Q1, Q2, Q3, Q4 and Q6 approved (DECISIONS).
- Scope: operator authentication and authorization, the credential store, CLI execution,
  secret hygiene, the threat model, execution safety, and spot risk rules.

**Phase 3.2 blockers (verified in code on `e5c49dc`).** Credential storage does not start
until findings 1–3 are fixed and reviewed (IMPLEMENTATION_PLAN §1 steps 1–4).

| # | Finding | Severity | Evidence | Fix |
|---|---|---|---|---|
| 1 | No operator authentication. Every route, including the write routes, is open to any local caller. No Host check (DNS rebinding). `/health` exposes recent errors, provider configuration and commits. | High | `maq_api/app.py` (no auth middleware or dependency), `routes/system.py:132-182` | §2–3, D-03, D-23 |
| 2 | Windows CLI agents run with `shell=True`. On timeout, `subprocess.run` kills only `cmd.exe` and then waits in `communicate()` with no timeout, so the configured timeout is not enforced on Windows. | High | `agents/cli_agent.py:57-68`; CPython `subprocess.run` `TimeoutExpired` branch | §5.1, D-21 |
| 3 | CLI children inherit the API's full environment (`MAQ_GATEWAY_TOKEN`, `NVIDIA_API_KEY`, `MAQ_API_DATABASE_URL`, …). | Medium | `cli_agent.py:60-75` (no `env=`) | §5.2 |
| 4 | Asset class inferred from the symbol name. On MT5, `BTC`, `ETH`, `BTCUSD` and `ETHE` are classed `crypto` with session `always_open` (reproduced on a Saturday). **Current effect:** the freshness *verdict* is the same as for an unclassified symbol (`crypto` and `other` share the 2.5× factor; an old quote is `stale`, never `fresh`). But the dashboard market view (`views.py:284`) and stored analysis provenance (`analysis.py:554`) report these ETFs as **always open**, which is false. **Latent risk:** any Phase 3 logic keyed on "crypto" (24/7 rules, spot routing) would misroute them. | Medium | `maq_api/services/freshness.py:49`, `:96`, `:109-115`, `:166` | ARCHITECTURE R2, D-18 amendment |
| 5 | Body-less POST routes (`/ingest`, `/agents/probe`) are "simple" cross-site requests (no CORS preflight). A web page can trigger probes (subprocesses plus outbound requests). | Low | `routes/system.py:218`, `routes/operator.py:62` | §2 (CSRF + Origin) |
| 6 | Provenance label `independent_providers` claims more than is known. | Low | `maq_api/services/analysis.py:739` | D-12 |

---

## 1. Threat model

| Asset | Today | After Phase 3 |
|---|---|---|
| MT5 gateway bearer token | env var on API and gateway hosts | secret store (or env, until imported) |
| AI API keys (DeepSeek/NVIDIA, later OpenAI/Anthropic/Google API keys) | env var | secret store |
| CLI sign-ins (Codex, Claude Code) | CLI-owned files / OS keychain of the OS user | **unchanged**: never copied, read or stored by TECHI |
| Binance API key + secret (read-only) | — | secret store |
| Operator passwords | — | Argon2id hashes in DB |
| Account balances, logins | masked login, DEMO balances served openly | served only to authenticated sessions |

| Adversary / path | Example | Control |
|---|---|---|
| Other local process / user on the host | `curl 127.0.0.1:8000/api/v1/...` | Auth on every route (§2). The KEK is in the OS user's keyring, so another OS user cannot decrypt. |
| Malicious web page in the operator's browser | cross-site POST to `127.0.0.1:8000` (simple requests skip CORS preflight today: `POST /agents/probe`, `/ingest` have no body) | SameSite=Strict session cookie, CSRF header token, `Origin` check on non-GET |
| DNS rebinding | attacker domain resolves to 127.0.0.1 and becomes "same origin" | `TrustedHostMiddleware` with an exact allowlist (`127.0.0.1:8000`, `localhost:8000`, and in dev `127.0.0.1:5173`, `localhost:5173`, because the Vite proxy keeps the browser's Host); unknown `Host` → 400 |
| LAN / remote peer | reaches a non-loopback bind | **Phase 3: impossible by configuration.** `maq-api serve` refuses non-loopback binds (D-19). A future multi-host mode needs TLS, auth and an explicit switch (D-25). Localhost binding is *not* treated as the security boundary: auth applies on loopback too. |
| Stolen DB file / backup | copy of `logs/techi_dashboard.db` | Secrets are AES-256-GCM encrypted. The KEK is not in the DB. Session tokens and passwords are stored only as hashes. |
| Log / exception / telemetry leak | provider error echoes a key | `redaction.redact` + new value patterns (§5.3). Secrets are typed as `SecretBytes` (repr masked). Tests scan logs and responses (T-SEC-*). |
| Command injection via config | UI sets a model to `x & del ...` | `shell=False` argument arrays, a trusted executable, fixed templates, validated variable arguments (§5.1). The UI cannot edit executables or args (CONFIGURATION_CENTER §4.4). |
| Runaway CLI after timeout | the CLI keeps running (and spending quota) after the API gave up | process-tree termination: Job Object on Windows, process group on POSIX (§5.1) |
| Compromised exchange key | key can trade or withdraw | Read-only policy enforced against `GET /sapi/v1/account/apiRestrictions`. Keys with any trade, transfer or withdrawal permission are refused (§6). |

Out of scope for Phase 3: a hostile administrator on the host, malware running as the operator's
OS user (it can read the keyring), and multi-tenant isolation.

## 2. Operator authentication

**Mechanism:** local accounts, server-side sessions, cookie transport.

- `operators` table: `username` (unique, case-folded), `password_hash` (Argon2id via
  `argon2-cffi`, RFC 9106 low-memory profile: t=3, m=64 MiB, p=4, with rehash on
  login when parameters change), `role`, `disabled`, `failed_logins`, `locked_until`,
  `password_changed_at`.
- **Bootstrap:** the first admin is created only on the host:
  `uv run maq-api admin create --username <name>` (password prompted, never as an argument).
  The UI has **no** first-run "create admin" page, because the first visitor would win the race.
  Phase 3 runs with **one administrator account**.
- **Public routes** (the complete list): `GET /api/v1/livez` → `{"status": "ok"}` and nothing
  else; `POST /api/v1/auth/login`; `GET /api/v1/auth/status` → `{"configured": bool,
  "authenticated": bool}`. Every other route, **including the existing `GET /api/v1/health`**
  (it returns recent errors, provider configuration, commits and the schema revision), needs a
  session. Until an admin exists, protected routes answer
  `401 {"error": "auth_not_configured"}`. That is the fail-closed default.
- **Dashboard:** the built SPA's static files are public (no data, no source maps). Every data
  call needs a session, so an unauthenticated browser only reaches the login page (D-24).
- **Login:** `POST /api/v1/auth/login` with username and password. On success it creates an
  `operator_sessions` row with `token_hash = SHA-256(token)`, `created_at`, `last_seen_at`,
  `expires_at` (idle 30 min, absolute 12 h), `ip`, `user_agent` (truncated) and `csrf_secret`.
  Cookie `techi_session=<token>`: `HttpOnly; SameSite=Strict; Path=/api; Secure` when served
  over TLS. The token comes from `secrets.token_urlsafe(32)`.
- **CSRF:** login returns `csrf_token` in the JSON body. Every non-GET request must send
  `X-CSRF-Token`, compared in constant time with the session's value. Every non-GET request,
  **login included**, also needs `Origin` (or, when absent, `Referer`) matching the allowlist.
  A request with neither is refused. This closes the body-less cross-site POSTs (finding 5).
- **GET is side-effect free.** One existing exception: `GET /api/v1/gateway/diagnostics`
  (`routes/trading.py:97`) runs outbound gateway requests and writes a `system_events` row.
  In 3.2 it becomes `POST` (CSRF-protected), with the dashboard updated. `GET /agents` and
  `GET /overview` call `sync_agents` (`routes/analysis.py`, `routes/system.py`), an
  idempotent refresh of the agent inventory from local config and `PATH` lookups, with no
  external call. That stays as a documented exception. A route test then asserts that no GET
  handler starts a subprocess, makes an outbound request or writes an event or audit row. Neither the session token nor the CSRF
  token goes into localStorage. The SPA keeps the CSRF token in memory and re-reads it from
  `GET /auth/session` after a reload.
- **Lockout and rate limit:** 10 failed logins (5 until 2026-11-30, operator decision) → 15 min lock per username, plus a per-IP token
  bucket (10/min). Both are audited.
- **Logout and revocation:** `POST /auth/logout`. An admin can revoke all sessions of an
  operator. A password change revokes every other session.
- **Optional later (not in 3.2):** TOTP second factor. The table design leaves room for it
  (`totp_secret_ref` → secret store).

**Why not HTTP Basic or a static bearer token in the SPA:** Basic resends the password on
every request. A bearer token in JS memory or localStorage is readable by any XSS, and the
brief forbids credentials in local storage.

## 3. Authorization (permissions now, roles later)

**Phase 3.2 implements one role, `admin`.** Each route declares a *permission* (`read`,
`operate`, `configure`, `manage_credentials`, `manage_operators`) through
`RequirePermission(...)`. In 3.2 the only role, `admin`, holds all of them. The table below is
the **future** mapping for when more roles are introduced. It is recorded so the permission
names are chosen once, and it is **not implemented** in 3.2.

| Permission (future mapping) | viewer | operator | admin |
|---|:-:|:-:|:-:|
| Read dashboards, analysis, paper results, health | ✔ | ✔ | ✔ |
| Read Configuration Center (masked) | ✔ | ✔ | ✔ |
| Free probes / Test Connection (no paid call) | | ✔ | ✔ |
| Create/confirm analysis requests (paid switch still required) | | ✔ | ✔ |
| Paper orders | | ✔ | ✔ |
| Paper portfolio reset, paper parameter changes | | | ✔ |
| Edit AI account / connection settings (non-secret) | | | ✔ |
| Add / replace / delete credentials | | | ✔ |
| Enable a trading connection or an AI account | | | ✔ |
| Enable `auto_paper_from_analysis` | | | ✔ |
| Manage operators, revoke sessions, export audit | | | ✔ |
| Lift the execution lock | — | — | **nobody (code only)** |

Enforcement: a FastAPI dependency `RequirePermission(...)` on each route. A route-inventory
test asserts that every route declares a permission, or is in the explicit public set
(`/livez`, `/auth/login`, `/auth/status`).

**Re-authentication for sensitive actions:** credential create/replace/delete and enabling a
connection need a password re-entry within the last 5 minutes (`reauth_at` on the session).
This is a cheap guard against an unattended unlocked browser.

## 4. Credential store

### 4.1 Envelope encryption

```
            OS keyring (per OS user)                   Database (credentials table)
   ┌───────────────────────────────────┐      ┌──────────────────────────────────────────────┐
   │ service "techi-agent-quant",      │      │ id, kind, owner_type, owner_id, key_version,  │
   │ name "kek-v1" → 32 random bytes   │──┐   │ nonce(12B), ciphertext, display_hint,         │
   └───────────────────────────────────┘  │   │ fingerprint, created_at, rotated_at, ...      │
                                          │   └──────────────────────────────────────────────┘
          AES-256-GCM(key = KEK_vN, nonce, plaintext,
                      AAD = "techi/v1|" + id + "|" + kind + "|" + owner_type + "|" + owner_id)
```

- Library: `cryptography` (`AESGCM`). Each record gets a fresh 96-bit nonce from `os.urandom`.
  Binding the record to its owner through AAD prevents copying ciphertext from one connection
  to another.
- **KEK location:** the OS keyring via `keyring`. On Windows that is Credential Manager (DPAPI,
  bound to the OS user). On macOS it is the login Keychain. The KEK is generated on first use
  by the admin CLI (`maq-api secrets init`), not by a web request.
- **Fail closed:** if `keyring.get_keyring()` is a fail or null backend, or plaintext file
  backends (`keyrings.alt`) are detected, the store is `unavailable`. Credential routes then
  answer `503 credential_store_unavailable`, and dependent connections show that state.
  **There is no fallback to a file, an env var or an unencrypted DB column.**
- **Rotation:** `maq-api secrets rotate-kek` creates `kek-v{n+1}`, re-encrypts all rows in
  one transaction, keeps the old KEK until the operator confirms, and audits the run. A single
  credential is replaced from the UI (new ciphertext; the old row is soft-deleted and then
  purged after a retention window).
- **Display:** a secret is never returned. Read endpoints return `display_hint` (e.g. the last 4
  characters of a Binance *API key*; nothing at all for an *API secret* or an AI key),
  `fingerprint` (`HMAC-SHA256(fingerprint_key, plaintext)[:8]`, where `fingerprint_key` is
  derived from the KEK with HKDF and label "fingerprint". It lets the operator recognise
  "same key as before" without revealing it), `created_at`, `rotated_at` and `last_used_at`.
- **Use:** `SecretStore.use(credential_id, purpose) -> ContextManager[SecretBytes]`. The value
  is decrypted for the duration of one outbound request and goes out of scope afterwards.
  Python cannot guarantee that memory is wiped. Values are held in `bytearray` and zeroed
  best-effort, and this limitation is documented rather than hidden.

### 4.2 Backup and recovery

- A DB backup alone cannot decrypt secrets, by design.
- `maq-api secrets export-recovery --out <file>` writes the KEK wrapped with a passphrase
  (scrypt N=2^17 → AES-GCM). The operator stores it offline. The command needs an admin
  password and is audited.
- Restore on a new host: `maq-api secrets import-recovery`, then `maq-api db upgrade`.
- If the KEK is lost, secrets are unrecoverable. The operator re-enters keys in the UI. The
  connections remain, marked `credential_missing`.
- Runbook: `docs/operations/credential-store.md` (written in 3.2).

### 4.3 Key lifecycle (KEK)

| Stage | Rule |
|---|---|
| Generation | `maq-api secrets init` (host CLI, admin password): 32 bytes from `secrets.token_bytes`. Refused if a KEK already exists. Never generated by a web request or at start-up. |
| Storage | OS keyring entry `techi-agent-quant / kek-v<n>`, scoped to the API's OS user (Windows Credential Manager, DPAPI-protected). The DB stores only `key_version` per record. |
| Use | read from the keyring per operation (cached in process for ≤ 5 min, then dropped); never logged, never in `os.environ`, never returned |
| Rotation | `rotate-kek`: new version, re-encrypt all rows in one transaction, verify by decrypting each, audit, keep the old version until `secrets retire-kek <n>` |
| Backup | `export-recovery`: passphrase-wrapped KEK file (scrypt N=2^17, r=8, p=1 → AES-256-GCM); stored offline by the operator; audited |
| Recovery | `import-recovery` on the same or a new host, then `secrets status` verifies that every row decrypts |
| Destruction | `retire-kek` after rotation, or on decommissioning: remove the keyring entry; ciphertext under that version becomes unrecoverable (by design) |

### 4.4 Failure behaviour (all fail closed)

| Condition | Behaviour |
|---|---|
| Keyring backend missing, `fail`, `null` or plaintext (`keyrings.alt`) | store `unavailable`; credential routes `503 credential_store_unavailable`; dependent connections `credential_store_unavailable`; public market data and MT5 env-managed links unaffected |
| KEK entry missing (e.g. new host, different OS user) | as above, plus a Runtime & Diagnostics hint "run `secrets import-recovery` as <user>" |
| Decryption fails (wrong KEK, AAD mismatch, tampering) | that credential `credential_invalid`; the connection is disabled; CRITICAL event; never retried with another key |
| DB unavailable | the API's existing behaviour (health `down`); no secret is cached to disk |
| Auth not configured | every protected route `401 auth_not_configured`; credential routes are not reachable at all |

### 4.5 What is NOT stored

- ChatGPT / Claude / Google passwords, browser cookies, OAuth refresh tokens, and the contents
  of `~/.codex/auth.json` or `~/.claude/.credentials.json`. TECHI only checks *presence*, as
  `agent_probe._credential_hint` already does.
- MT5 account passwords. The gateway uses the terminal's logged-in session. `MAQ_MT5_PASSWORD`
  stays a gateway-host env var for the optional self-login. It is not configurable from the
  dashboard, because the dashboard may run on another machine (D-08).

## 5. CLI execution and secret hygiene

### 5.1 Provider CLI execution (replaces `shell=True`; D-21)

| Concern | Rule |
|---|---|
| Shell | `shell=False` on every OS. `subprocess.Popen` with an argument **list**; `list2cmdline` and `cmd.exe /c` are no longer used for provider calls. |
| Executable | resolved once per account, at configuration/probe time, to an **absolute path** (`shutil.which` with `PATHEXT`, preferring `.exe`). Stored with its SHA-256 and version. If the file changes, the account shows `executable_changed` and needs a re-probe before the next run. `.ps1` is refused (CreateProcess cannot run it). |
| `.cmd` / `.bat` shims (npm installs) | Windows still parses batch files with `cmd.exe`, even with `shell=False`. Preferred: run the shim's target directly (`node.exe <script>` or the native binary found by host check 6). Otherwise the shim is accepted only when **every** argument matches `^[A-Za-z0-9._:/\\=-]+$`. |
| Arguments | fixed per-provider templates in `config/model_config.yaml` (not editable in the UI). The variable parts are `{model}` (regex `^[A-Za-z0-9._:/-]{1,64}$`, must be in the account's `allowed_models`) and `{output_file}` (a path the API generates under `<project>/var/tmp/<uuid>.txt`). |
| Prompt | always through **stdin**, never on the command line (unchanged). |
| Limits | timeout 5–900 s, concurrency 1–4 per account (validated server-side) |
| Timeout and tree kill | Windows: start with `CREATE_NEW_PROCESS_GROUP \| CREATE_NO_WINDOW`, assign to a **Job Object** with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (ctypes, no new dependency); on timeout `TerminateJobObject`; fallback `taskkill /T /F /PID`. POSIX: `start_new_session=True`, then `killpg(SIGTERM)` and `SIGKILL` after 5 s. `communicate()` always runs with a timeout. The kill and the reaped state are recorded. |
| Error reporting | exit code + the last 2 KB of stderr, redacted, mapped to `not_signed_in`, `usage_limit`, `rate_limited`, `model_unavailable`, `timeout`, `cli_error`, `invalid_output`. The patterns come from real CLI output recorded during host validation; unknown output → `cli_error` with the sanitized tail. |
| Probes | the same runner is used for `--version`, `login status` and `auth status`, so probes get the same protections. |

### 5.2 Child environment

**Explicit allowlist.** `agents/cli_agent.py` currently passes no `env=`, so children inherit
everything. 3.2 builds the child env from:
- OS/runtime: `PATH`, `PATHEXT`, `SystemRoot`, `windir`, `ComSpec`, `SystemDrive`,
  `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`, `HOME`, `APPDATA`, `LOCALAPPDATA`, `ProgramData`,
  `ProgramFiles`, `TEMP`, `TMP`, `LANG`, `LC_ALL`, `TERM`=`dumb`, `NO_COLOR`=`1`;
- network, only if set and named in the config: `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY`,
  `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS`;
- provider profile: `CODEX_HOME` / `CLAUDE_CONFIG_DIR` only for an account whose isolation is
  verified (D-07).

**Never passed** (a test asserts this explicitly, beyond the allowlist): `MAQ_*` (gateway token,
database URL, paid switch), `NVIDIA_API_KEY`, any Binance key, any session or CSRF secret.
`OPENAI_API_KEY`, `CODEX_API_KEY`, `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`,
`GEMINI_API_KEY` and `GOOGLE_API_KEY` are also never passed to a **subscription** CLI account:
some CLIs switch to API billing when such a variable is present. Allowlist entries are
confirmed on the host (check 6 runs `--version` with the reduced env).

### 5.3 In-process hygiene

1. **No secrets in `os.environ`.** Stored secrets are never exported to the environment.
2. **Redaction additions** (`maq_api/redaction.py`):
   - key names: add `apikey`, `api-secret`, `signature`, `x-mbx-apikey`, `session`, `csrf`,
     `cookie`;
   - value patterns: `sk-ant-…`, `sk-proj-…`, `AIza[0-9A-Za-z_-]{35}`, 64-character
     alphanumeric (Binance key shape), `signature=[0-9a-f]{64}`, query strings carrying
     `signature=`;
   - Binance error bodies are reduced to `{code, msg}` before logging.
3. **Typed secrets.** `SecretBytes` has `__repr__` / `__str__` → `"[secret]"`. Pydantic request
   models use `SecretStr`, so validation errors never echo the value. FastAPI's default 422
   body includes `input`: a custom handler strips `input` for credential routes.
4. **Logging.** The `httpx` logger is set to WARNING, so request URLs with signatures are not
   logged. The Binance client signs into a local variable and logs the path only.

## 6. Exchange key permission policy (Binance)

Approved policy (Q3): **read-only keys only, verified fail closed.** Public market data
never needs a key.

**When:** on save (before encryption, so a refused key is never stored), on enable, at every
API start, every 6 h while enabled, and on every Test Connection.

**How:** the signed `GET /sapi/v1/account/apiRestrictions` on `api.binance.com` (USER_DATA,
weight 1). It is the only documented endpoint that reports an API key's own permissions.
`GET /api/v3/account` reports `canTrade` / `canWithdraw` for the *account*, not the key, so
it is not used as evidence.

**Rule (an allowlist, not "the dangerous flag is absent"):**
1. The HTTP status must be 200 with a JSON object. A timeout, any error status (including
   401/403/418/429/5xx), a signature or clock-skew refusal, or an unparseable body → **refuse
   activation** (`permission_unverifiable`).
2. Every field documented today must be present: `ipRestrict`, `createTime`, `enableReading`,
   `enableWithdrawals`, `enableInternalTransfer`, `enableMargin`, `enableFutures`,
   `permitsUniversalTransfer`, `enableVanillaOptions`, `enableFixApiTrade`,
   `enableFixReadOnly`, `enableSpotAndMarginTrading`, `enablePortfolioMarginTrading`.
   A missing field → refuse (`permission_report_incomplete`).
3. `enableReading` must be `true` (`permission_missing_read`).
4. The **only** boolean fields allowed to be `true` are `enableReading`, `enableFixReadOnly`
   (read-only FIX, unused by TECHI) and `ipRestrict`. **Any other field that is `true`,
   including a field Binance adds in future**, refuses the key (`permission_forbidden:<field>`).
   This covers trading (`enableSpotAndMarginTrading`, `enableFixApiTrade`), withdrawals,
   transfers (`enableInternalTransfer`, `permitsUniversalTransfer`), margin, futures,
   options and portfolio margin.
5. Any non-boolean value in a permission field → refuse.
6. `ipRestrict = false` → accepted, with the warning `ip_unrestricted` shown on the
   connection.

**Known API limitations (documented, not hidden):**
- The report reflects the key at the moment of the call. Permissions can be widened later
  on binance.com, which is why the check repeats every 6 h and at start-up. A widened key
  disables the connection, is audited as `permission_violation`, and raises a CRITICAL event.
- The response lists the permission types Binance chose to document. Rule 4 refuses unknown
  `true` fields, but no client can prove the absence of capabilities the endpoint does not
  report. TECHI's own guarantee is that it contains **no** order, transfer or withdrawal
  client (T-SAFE-02).
- **Spot Testnet has no `/sapi` endpoints**, so a testnet key cannot be verified. Testnet
  private-account activation is refused. Testnet connections are public data only.
- Signed calls need a clock within `recvWindow` (5 s default). A skew above 5 s refuses
  activation rather than widening `recvWindow`.

## 7. Rate limiting and abuse controls

An in-process token bucket (no new dependency), keyed by session and route class:

| Route class | Limit |
|---|---|
| `/auth/login` | 10/min per IP, plus the per-user lockout |
| credential create/replace/delete | 10/hour per session |
| Test Connection (any) | 6/min per session, 1 concurrent per connection |
| free AI probes | 6/min per session (existing route) |
| paid AI test inference | 1 per confirmed request (existing confirmation flow) |

Exceeding a limit → `429` with `Retry-After`, and the event is audited.

## 8. Audit and security events

- `config_audit_events` (DATABASE_DESIGN §3.6) is append-only and hash-chained: `prev_hash` and
  `hash = SHA-256(prev_hash || canonical_json(row))`, like `maq_engine.store`'s event log.
  Verified by a new `maq-api audit verify-config` command and by `POST /audit/verify`. This is
  separate from the existing `maq audit verify`, which checks `logs/events.db`.
- Recorded: login success/failure/lockout, logout, session revocation, operator changes, every
  create/update/delete of AI accounts, connections and credentials (metadata only: never
  values, only `display_hint` and `fingerprint`), Test Connection results, permission
  violations, paid-inference confirmations, paper-portfolio resets and auto-paper toggles.
- Exports (`GET /audit/export`, admin) are redacted again on the way out.

## 9. Execution safety (unchanged, extended by tests)

- `BROKER_WRITES_LOCKED = True` (`maq_core/safety.py:46`) is not modified.
  `tests/test_execution_lockdown.py` keeps passing without the `simulated_broker_writes` fixture.
- **No Binance order client exists.** A source scan test fails if any package contains
  `/api/v3/order`, `/api/v3/orderList`, `/sapi/v1/margin`, `/fapi/`, `/dapi/`, `/api/v3/sor`,
  or a WebSocket API `order.` method (T-SAFE-02).
- `maq_paper` may not import `httpx`, `websockets`, `maq_markets.binance.account` or
  `maq_brokers` (import-graph test T-SAFE-03).
- `Capabilities.live_orders` is a literal `False` in Phase 3 and is shown in the UI as "Live
  orders: disabled in code".
- Paper routes are allowlisted separately from broker writes (ARCHITECTURE R7).

## 10. Spot risk rules (Binance paper)

Implemented as a pure module `maq_risk.spot` (no I/O, no clock), mirroring the RiskKernel
philosophy: every check runs, and every reason is recorded. Inputs: proposal, portfolio
snapshot, instrument filters, fresh quote, day statistics and limits. Output: approve or reject,
with a quantity (floored to `stepSize`) and the checks.

| Check | Default | Hard cap (code) | Notes |
|---|---|---|---|
| Data freshness | quote `fresh`, last closed M15 ≤ 2 periods + 60 s | — | stale → reject `stale_data` |
| Long-only | SELL only reduces an existing position | — | SELL with no holdings → `HOLD (no_position)` |
| Per-trade risk | 0.5 % of equity at the stop | 2 % | needs a stop (`stop_loss_pct`). No stop → reject, as ADR-0008 requires |
| Max per-asset exposure | 25 % of equity | 50 % | notional after fill |
| Max portfolio exposure | 60 % of equity | 100 % (no leverage, ever) | sum of crypto notionals |
| Available balance | cost + fee ≤ free USDT | — | never negative |
| Exchange filters | LOT_SIZE / MARKET_LOT_SIZE, NOTIONAL / MIN_NOTIONAL, PRICE_FILTER | — | below minimum → reject (never round up) |
| Max daily loss | 3 % of the day-start equity (UTC day) | 10 % | realized + unrealized |
| Max drawdown from peak | 20 % | 50 % | trips the portfolio breaker; it needs an operator reset |
| Duplicate decision | one paper order per `analysis_run_id` | — | unique constraint plus check |
| Engine isolation | proposal engine = portfolio engine = quote engine | — | mismatch → reject `engine_mismatch` |
| Kill switch | the existing `KillSwitch` file halts new paper entries too | — | consistent with MT5 |

AI agreement is **not** treated as independent evidence: fusion output feeds the risk check
as one proposal with the fused confidence. The provenance label is changed (D-12).
