# ADR-0018: UI-managed credentials for AI providers and MT5 DEMO accounts

- Status: **Accepted** (operator, 2026-11-17). The open points were decided the same day (below).
  Amendment 1 (2026-11-18): a 5-minute reauth window per session for AI-provider writes.
  Amendment 2 (2026-11-18): real AI analysis on/off from the panel, within the server switch.
  Amendment 3 (2026-11-18): scheduled real analysis from the panel (off by default, reauth).
  Implementation: plan F3 (AI providers, all four) and F4 (MT5 accounts), each reported step by
  step; nothing below was implemented when this was accepted.
- Date: 2026-11-17
- Builds on: ADR-0015 (credential store: file KEK, AES-256-GCM + AAD; TOTP mandatory; host-only
  `secrets`/`admin` commands), ADR-0016 Rev. 2 / D-60 (MT5 under Wine, gateway on `mt5link`),
  D-44 (administrative access), D-58 Rev. 2 (DEMO credential storage), ADR-0011 (paid AI calls).
- Amends on acceptance: **D-58 Rev. 2**: the DEMO password moves from a file secret into the
  credential store. The "only DEMO, never REAL" rule is unchanged.
- **Lock changes are not part of this ADR:** `BROKER_WRITES_LOCKED`, the mode locks and
  `HOST_TOTP_ENROLMENT_ACTIVATED` stay as they are.
- Precondition met: the KEK v1 recovery file exists and was verified by a restore (F0,
  2026-11-17).

## Context

- **AI providers.**
  - The research agents run today as local CLIs (`claude`, `codex`, `gemini`) with **consumer
    subscriptions** logged in on the operator's computer, plus DeepSeek through an NVIDIA key read
    from the environment (`agent_probe`, `services.analysis`).
  - None of this works on the on-prem server. The CLIs need interactive browser logins, their
    token files would sit outside our secret handling, and the providers intend programmatic
    server use to go through **API keys**, not consumer subscriptions.
  - The dashboard on the VM shows "AI Agents 0/5".
- **MT5.**
  - The DEMO login, server and password are set by operator scripts over SSH, as file secrets
    mounted into `mt5` (`techi_mt5_password`).
  - Changing the account needs a shell, sudo and a container restart.
- **What already exists.**
  - The credential store: `credentials` table with `kind`, `owner_type`/`owner_id`, `nonce`,
    `ciphertext`, `display_hint`, `fingerprint`, one active row per owner and kind, and no
    plaintext column.
  - `AuthService.reauth`: password + TOTP inside the same request, the per-operator lockout, and
    one generic error.
  - The append-only audit chain, CSRF/Origin checks on every non-GET route, `ALLOWED_WRITE_ROUTES`
    and the permission classification of every route.
- **The operator's goal:** configure providers and the MT5 account from the UI, without the
  terminal, and keep it simple.

## Decision (proposed)

### 1. What the UI manages

| Kind (`credentials.kind`) | Owner | Secret part (encrypted) | Non-secret settings (new table, plaintext) |
|---|---|---|---|
| `ai_api_key` | `provider` / `anthropic`, `openai`, `google`, `deepseek` | the API key | enabled, model, daily run cap, last test result |
| `mt5_password` | `broker_account` / generated id | the DEMO password | label, trade server, login (masked in every view), active flag |

- Only these two kinds can be written from the UI.
- The KEK, the session key, the DB password and the gateway tokens stay file secrets and
  host-only.

### 2. Who may change them, and how

- Only an **admin** may change them, and **every write** requires `AuthService.reauth`, that is,
  password **and** a fresh TOTP step in the same request. This covers create, replace, delete,
  enable/disable and test.
  - A stolen session cookie alone changes nothing.
  - The lockout and the generic error apply as for sign-in.
- New routes under `/api/v1/admin/credentials/...`:
  - classified in `maq_api.permissions` as admin;
  - non-GET routes added to `ALLOWED_WRITE_ROUTES`;
  - CSRF and Origin checks as today;
  - rate-limited.
- **Write-only.** A key or password is never returned, logged, put in an error message or
  exported.
  - Views show the provider or account, `display_hint` (the last 4 characters), the
    `fingerprint`, created/rotated times and the last test result.
  - Replacing a value is a new encrypted row; the previous row is soft-deleted.
- Every change and test is an audit event:
  - `credential.created`, `.replaced`, `.deleted`, `.enabled`, `.disabled`, `.tested`;
  - each event records the actor, the kind, the owner, the fingerprint and the result;
  - an event never contains the value.

### 3. "Test connection" without spending money

| Provider | Check | Meaning |
|---|---|---|
| Anthropic | `GET /v1/models` with the key | 200 means the key is valid; 401/403 means invalid. No prompt, no tokens |
| OpenAI | `GET /v1/models` with the key | the same |
| Google (Gemini) | the models list with the key | the same |
| DeepSeek via NVIDIA | the existing probe semantics | the catalogue answers without a key, so a 200 stays **unverified** |
| MT5 account | the gateway logs in, then reads `account_info()` | it must be **DEMO** (below) |

- The model list returned by the provider fills the model dropdown, so nothing is hard-coded.
- For Claude the default is **Claude Opus 5.5** (`claude-opus-5-5`). The operator may pick
  another model from the list.

### 4. Paid AI calls stay gated (ADR-0011, Phase 2.5 rules unchanged)

- A configured key alone **never** starts a paid call.
- These conditions still apply:
  - the server switch `MAQ_API_ENABLE_PAID_ANALYSIS=1`;
  - an explicit request and a one-time confirmation per run;
  - exactly one call per agent;
  - no retries, no automatic calls;
  - provenance on every run;
  - simulated runs kept out of every statistic.
- New controls:
  - the provider must be enabled;
  - the provider's daily run cap is counted from recorded runs and refuses with a clear message;
  - all AI calls go out on the api's `egress` network.

### 5. MT5 accounts from the UI (DEMO only)

1. The admin enters the label, the trade server, the login and the password, with reauth. The
   api stores the password encrypted and the rest in the settings table.
2. **Activation.**
   - The api sends the login to the gateway through a new **gateway admin route**,
     `POST /admin/session`, over the existing TLS link on `mt5link`.
   - The route is authenticated with a **separate admin token**, `techi_gateway_admin_token`:
     two file copies, api 10001 and mt5 10003, never the read token. This follows the H3D-8
     direction of one credential per origin.
   - The gateway calls `mt5.login(login, password, server)` and then reads `account_info()`.
3. **DEMO enforcement in two places.**
   - The gateway refuses a non-DEMO account: it re-logs into the previous DEMO account, or stops
     serving with exit 3 and the sentinel, as today.
   - The api records the result and shows it.
   - A REAL account is never stored as active.
4. **Restarts.** The terminal does not need a saved password.
   - When the gateway reports no logged-in account, after a restart or an update, the api
     re-sends the active account's login. This is a reconcile loop with backoff and no retry
     storm.
   - The `techi_mt5_password` file secret becomes a fallback for bootstrap. It is removed once a
     UI account is active.
5. **No new write path to the broker.** The admin route can only log in and read the account
   kind. Orders stay refused by `BROKER_WRITES_LOCKED`, the missing execution policy and the
   gateway's 403/423. The route is absent unless the gateway is started with
   `--admin-token-file`.
6. **Optional, later:** "restart terminal" through the same admin route. The gateway exits with a
   dedicated code, and the supervisor and Compose restart the service, so the api never needs the
   Docker socket.

### 6. Data protection

- Backups hold ciphertext only. The KEK is not in the backup; its recovery file is held offline
  (F0).
- `secrets rotate-kek` re-encrypts every `credentials` row, these kinds included.
- Hyper-V checkpoints and exports remain secret-bearing (ADR-0017).

### 7. Threat notes (residual, accepted)

| Threat | Outcome |
|---|---|
| Stolen session cookie | no change possible without the password and TOTP; reading a value is impossible because it is never returned |
| XSS in the dashboard | the same: values are write-only; CSRF/Origin limit forged writes |
| Compromise of the api process | the attacker can use the keys and the DEMO password, because the api holds the KEK. This is the same exposure as the TOTP secrets today. Mitigations: provider-side spend limits, DEMO only |
| Compromise of the gateway admin token | the attacker can switch to another **DEMO** account; it cannot read passwords and cannot trade |
| Lost KEK | recovered from the offline recovery file and passphrase (F0) |

## Implementation outline (not authorized here)

- **F3, AI providers (all four together):**
  - Alembic `0005` adds `provider_settings`;
  - admin credential routes and the `services.providers` adapters;
  - dashboard **Settings → AI Providers**: key field, test, model dropdown, enable, daily cap;
  - first adapter: the Anthropic SDK with `claude-opus-5-5`, then OpenAI, Google, DeepSeek;
  - `agent_probe` reads from the store;
  - tests: no plaintext in any response, log or error; reauth required; non-admin refused;
    CSRF; caps; the paid-analysis gate unchanged.
- **F4, MT5 accounts:**
  - `broker_accounts` table and routes;
  - gateway `POST /admin/session` behind `--admin-token-file`;
  - the admin token as two file secrets in `compose.onprem.mt5.yaml`;
  - the api reconcile loop;
  - dashboard **Settings → MT5 account**;
  - tests: DEMO enforcement at the gateway and the api, the reconcile loop, the admin token
    separate from the read token.

## Decisions on the open points (operator, 2026-11-17)

1. **The paid-analysis master switch stays on the server:** `MAQ_API_ENABLE_PAID_ANALYSIS=1`.
   It is not a UI toggle. *(Amended 2026-11-18, Amendment 2: the server switch is the ceiling;
   a panel switch turns real analysis on/off within it.)*
2. **MT5: one active account at a time.** Several DEMO accounts may be stored, but only one is
   logged in.
3. **Providers: all four together** (Anthropic, OpenAI, Google, DeepSeek) on the Settings page,
   with one adapter per provider.
4. **Daily run caps:**
   - editable from the UI per provider (reauth; audited), with a conservative pre-filled value
     the operator can change;
   - **manual runs** are started with a button and may be repeated, each with its own one-time
     confirmation, within the cap;
   - nothing runs automatically.

## Implementation notes (F3, F4; 2026-11-18)

- **Routes.** AI providers: `/api/v1/config/ai-accounts…` and `/config/paid-analysis`. MT5:
  `/api/v1/config/mt5-accounts…` (create, update, password, activate, deactivate, delete).
  These follow CONFIGURATION_CENTER, not the `/admin/credentials/…` sketch in §2. All writes are
  `manage_credentials`, listed in `ALLOWED_WRITE_ROUTES`, CSRF/Origin-checked and reauthed.
- **Storage.** `ai_accounts` (migration 0005) and `broker_accounts` (0005a). Credential kinds
  `ai_api_key` (owner `ai_account`) and `mt5_password` (owner `broker_account`). A database
  check keeps an active broker account DEMO; a partial unique index allows one active row.
- **Gateway.** `MAQ_GATEWAY_ADMIN_TOKEN_FILE` (two file copies: `techi_gateway_admin_token`
  10001 for the api, `techi_gateway_admin_token_mt5` 10003 for the gateway; it must differ
  from the read token) enables `POST /admin/session`. With it, the gateway also starts when the
  terminal is not logged in yet. A non-DEMO login is undone (back to the previous DEMO
  account) or ends the gateway with exit 3 (the supervisor's sentinel).
- **Reconcile.** Every 30 s the api compares the gateway's `/status` (masked login, server)
  with the active account and logs in again on a mismatch; failures wait 60 s doubling to
  15 min. A refused (non-DEMO) account is deactivated, which stops it.
- The `techi_mt5_password` file secret and `TECHI_MT5_LOGIN/SERVER` remain the bootstrap
  until a UI account is active (§5.4).

## Amendment 1 (operator, 2026-11-18): a 5-minute reauth window

The operator found one TOTP code per change too slow: each code is single-use, so a second
change waited up to 30 seconds. Decision (operator choice "Dritare 5 min"):

- A successful password + TOTP check (`AuthService.reauth`) on an AI-provider write opens a
  **5-minute window for the same session** (`operator_sessions.reauth_at`). Inside it, further
  AI-provider writes may leave out the password and the code.
- The window is **fixed**: using it does not extend it. It never applies to another session,
  and a locked operator gets nothing from it.
- A write that sends a password and a code is always checked in full, also inside the window:
  a wrong value is refused, never silently covered by the window.
- Outside the window a write without both values answers `403 reauth_required` (not 401: the
  session itself is fine).
- TOTP codes stay single-use (`_claim_step`, R3); no replay is allowed.
- Every write is still an audit event with the actor.
- The dashboard runs ordinary actions directly while the window is open. Deleting a key or an
  account still needs one confirmation click.
- Scope: only the `/config/ai-accounts` routes. Recovery-code regeneration and other reauth
  uses keep the full check every time.
- Residual risk, accepted: for at most 5 minutes after the operator's own check, a stolen
  session cookie could change AI-provider settings. It can never read a key.

## Amendment 2 (operator, 2026-11-18): real AI analysis on/off from the panel

The operator asked to turn real AI analysis on and off from the dashboard. This amends
decision 1 (server switch only):

- Two switches, both needed:
  - the **server switch** `MAQ_API_ENABLE_PAID_ANALYSIS=1` (on-prem: `TECHI_ENABLE_PAID_ANALYSIS`
    in the host env, default off) stays the **ceiling**: without it nothing paid can run, and
    the panel cannot turn it on;
  - the **panel switch** (Settings → AI Providers → "Real AI analysis", `PUT
    /api/v1/config/paid-analysis`) turns real analysis on or off within it. It is stored as the
    `dashboard_settings` row `paid_analysis_switch`; absent or unreadable means **off**.
- Changing the panel switch needs the admin reauth (password + TOTP, or the Amendment 1 window)
  and writes `config.paid_analysis_enabled` / `config.paid_analysis_disabled` (severity warning).
- Turning it off refuses new requests and confirmations; a run already in progress finishes.
- Everything else in §4 is unchanged: an enabled account, a request and a one-time confirmation
  per run, one call per agent, no retries, daily limits, provenance.

## Amendment 3 (operator, 2026-11-18): scheduled real analysis

The operator asked for real AI analyses every 15-20 minutes, configurable from the dashboard.
This changes the rule "no automatic paid calls; every real run needs a request and a one-time
confirmation" for **scheduled runs only**:

- **Panel.** Settings → AI Providers → "Scheduled analysis" configures:
  - the interval, 15-240 minutes;
  - the instruments (monitored ones only);
  - the timeframe;
  - the agents;
  - the maximum scheduled runs a day (1-200).

  The card shows the next run, the last result and today's count.
- **Turning it on.** It is **off by default**. Turning it on needs the admin reauth, and that act
  is the cost confirmation for the scheduled runs. It writes
  `config.analysis_schedule_enabled` with the settings. Turning it off takes effect at once.
- **Same gates as a manual run.**
  - the server ceiling and the panel switch "Real AI analysis";
  - each AI account's daily limit (v03.4.8, S-02: a run the schedule did not start, manual or a
    crypto veto, may only use what is left after the calls of the scheduled runs still planned
    today; no limit is raised, `analysis_schedule.reserved_calls`);
  - the schedule's daily maximum;
  - one analysis at a time;
  - fresh DEMO data only (a closed or stale market is skipped, without a call);
  - one call per agent, no retries.
- **Same path.** `AnalysisService.create → confirm → submit`. A scheduled request carries
  `idempotency_key = sched-…` and `provenance.trigger.kind = "schedule"`.
- **Not changed.** Nothing is sent to a broker. The fusion quorum, the risk layer and paper
  trading apply as for any run.

## Consequences

- Positive:
  - providers and the DEMO account are configured from the UI with password + TOTP, without
    SSH;
  - keys stay on the server and encrypted;
  - every change is audited;
  - no consumer-subscription tokens on the server.
- Negative:
  - more write routes, plus one gateway route, to protect and test;
  - the api now holds provider keys, so its compromise impact grows;
  - provider-side spend limits stay the operator's responsibility.
