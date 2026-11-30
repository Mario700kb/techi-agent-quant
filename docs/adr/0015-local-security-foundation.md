# ADR-0015: Phase 3.2a local security foundation — operator auth, credential store, safe CLI execution

- Status: **Proposed** (drafted 2026-11-15 in Phase 3.2a / M0, revised the same day in the M0
  final review; awaiting operator review). It must not be marked Accepted without the
  operator's explicit approval.
- **Revision R3 (2026-11-15, documentation only):** the text is aligned with what M1–M8 actually
  implemented, the operator decisions D-48/D-49, and review R3
  ([implementation report §13](../phase-3/PHASE_3_2A_IMPLEMENTATION_REPORT.md#13-final-independent-review-r3-2026-11-15-on-669869b)).
  Changed sections: §2, §3, §4, §5, §6, §10, §11, §13, §14, §15, §16 and §17, each marked
  *(R3)*. The design is unchanged. The status stays **Proposed**.
- Date: 2026-11-15
- Scope: Phase 3.2a only — local development machines, local Docker and GitHub Actions. No
  Linode resource, domain, registry, email provider or stored user credential (ADR-0014,
  roadmap P5).
- Builds on:
  - ADR-0014 (**Accepted**; cloud-first architecture);
  - ADR-0010 (execution authorization boundary);
  - ADR-0011 (operator-confirmed AI analysis).

  ADR-0013 stays **Proposed** and is not touched by this ADR.
- Records the "0014 (auth, credential store, CLI)" ADR planned in Phase 3.1, renumbered to 0015
  (PHASE_3_REVISED_ROADMAP §5).
- Details:
  - `docs/phase-3/CLOUD_SECURITY.md`;
  - `docs/phase-3/SECURITY_AND_RISK.md` §4–5;
  - `docs/phase-3/DATABASE_DESIGN.md` §2–3;
  - `docs/phase-3/CLOUD_DATABASE_MIGRATION.md` §3;
  - `docs/phase-3/DECISIONS.md` (D-03, D-04, D-21, D-23, D-24, D-31, D-32, D-36, D-42, D-44,
    D-45, D-47);
  - the M0 report `docs/phase-3/PHASE_3_2A_M0_REPORT.md` (evidence and the decision register
    M0-D1 … M0-D8).
- **Not authorised by this ADR:** any change to application code, dependencies, lockfiles, CI
  or the database; any cloud resource; any commit, push or merge; any paid AI call; any change to
  `BROKER_WRITES_LOCKED = True`. Each implementation milestone (M1–M8) needs the operator's
  explicit approval.

## Context

ADR-0014 accepted the architecture for an internet-facing dashboard. The code at `dbbe6ef`
still has the seven blockers from CLOUD_SECURITY §0, re-verified in source during M0:

| # | Blocker | Evidence at `dbbe6ef` |
|---|---|---|
| B1 | No operator authentication | `maq_api/app.py`: no auth dependency or middleware |
| B2 | Detailed `/health` is public | `maq_api/routes/system.py:132` |
| B3 | No Host/Origin validation | `maq_api/app.py`: only `CORSMiddleware` |
| B4 | A non-loopback bind only warns; no proxy-trust configuration | `maq_api/cli.py:38-43` |
| B5 | Secrets only from environment variables | `maq_api/settings.py` (`gateway_token` from env) |
| B6 | Swagger UI and OpenAPI public | `maq_api/app.py:101-102` |
| B7 | `shell=True` + incomplete process-tree kill on Windows | `agents/cli_agent.py:58-67` |

Windows evidence, all operator-supplied:
- **D-21 reproduced** (D-47): 19.2 s for a 3 s timeout under `shell=True`; 3.2 s with
  `Popen` + `taskkill /T /F`, with no leftover process.
- Claude Code 2.1.325 is a native `claude.exe`.
- **Codex CLI 0.169.0 is started by an npm `codex.cmd` shim** (341 bytes, SHA-256
  `C54DB675…2694323C3`; M0.2). The shim is the standard `cmd-shim` template from before
  June 2026. It runs `node` (an adjacent `node.exe`, otherwise whatever `node` resolves to
  through cmd's search) with `node_modules\@openai\codex\bin\codex.js` and `%*`.
- Upstream `codex.js` (tag `rust-v0.169.0`) then **spawns a native `codex.exe` as a child on
  Windows**. The real process tree is `cmd.exe → node.exe → codex.exe`.
- None of this proves sign-in, model access, inference, timeout enforcement or cancellation.

The M0 final review also examined the **planned** schema. Only migrations 0001–0003 exist as
files; 0004–0009 are documentation. The plan contains a reference cycle:
- **Confirmed dependency in the planned design:** `credentials.created_by` → `operators`
  (DATABASE_DESIGN §3.3).
- **Proposed cloud amendment:** `operators.totp_credential_id` → `credentials`
  (CLOUD_DATABASE_MIGRATION §3, row 0004).
- **Documentation inconsistencies:**
  - That amendment points from 0004 into a table that DATABASE_DESIGN places in 0005.
  - DATABASE_DESIGN still lists the older `operators.totp_secret_ref`.
  - The roadmap places "0005 tables" partly in 3.2a and "0005 (rest)" in 3.3, but one Alembic
    revision cannot ship in two phases.
  - `config_audit_events`, which auth events need from 3.2a onward, is planned in 0005.
- Nothing has failed, because none of this is implemented. A cycle would, however, prevent a
  plain create order and complicate the `db copy` insert order and the downgrades.

## Options considered

**Schema cycle:**
- (a) Keep both FKs and add one later with `ALTER TABLE … ADD CONSTRAINT`. Rejected:
  - SQLite needs a batch table rebuild;
  - `db copy` needs deferred constraints or a two-pass insert;
  - downgrades become order-sensitive.
- (b) Drop the FK on `credentials.created_by`. Rejected: it loses referential integrity on who
  created a secret.
- (c) Store the TOTP ciphertext in columns on `operators`. Rejected: ciphertext would live in
  two tables, so rotation, scans and T-KEK-05 would get two paths.
- (d) **No FK from `operators` to `credentials`.** Chosen. The TOTP secret is a `credentials`
  row with `owner_type = 'operator'`, `owner_id = operators.id`, `kind = 'totp_secret'`,
  located through a partial unique index. Dependencies then point one way only:
  `operators ← credentials ← (trading_connections, ai_accounts)`.

**Milestone order:**
- TOTP enrolment needs the KEK provider and the AES-GCM envelope; a TOTP secret cannot be
  hashed, because the server must be able to recompute codes.
- Password login and sessions need neither.
- The crypto *code* must therefore exist before TOTP enrolment. The `credentials` *table* does
  not have to exist before `operators`.
- Chosen: a schema-free crypto-core milestone **before** the auth milestone. That milestone
  creates the tables in one revision, in dependency order. This replaces the M0 draft's
  proposal to swap 0004 and 0005, which would have broken `credentials.created_by`.

**Release age versus security fixes:** see §16. The exception is narrow, evidence-based and
approved case by case. It is not needed for the PostgreSQL CI service (M0 report, M0-D4).

## Decision (proposed)

### 1. Operator authentication and sessions (B1)

**Accounts and passwords**
- Passwords are hashed with Argon2id (`argon2-cffi`, approved in P3) and rehashed at login
  when parameters change.
- The first admin is created on the host only: `maq-api admin create`, with the password
  prompted and never passed as an argument (D-04).
- `admin create` refuses while the credential store is `unavailable` (§10), because that admin
  could never finish TOTP enrolment.
- Until an admin exists, every protected route answers `401 auth_not_configured`.

**Sessions**
- Sessions are stored in the DB. The row stores only `SHA-256(token)`; the token is
  `secrets.token_urlsafe(32)`.
- Cookie: `__Host-techi_session; HttpOnly; Secure; SameSite=Strict; Path=/`.
- Idle timeout 30 min, absolute timeout 12 h.
- The token rotates at login, at the TOTP step and at any privilege change.
- Logout deletes the row; "sign out everywhere" revokes all sessions.

**Brute force**
- Per username: 10 failures (5 until 2026-11-30, operator decision, commit 973fe1e) → a 15 min lock, growing
  exponentially to 24 h.
- Per client IP: 10 attempts per minute and 50 per hour, then 429 with `Retry-After`.
- Responses never reveal whether a username exists (dummy-hash verification).
- `serve` refuses `--workers > 1` while rate-limit state is in process.

**Permissions:** every route declares one (`read`, `operate`, `configure`,
`manage_credentials`, `manage_operators`). In Phase 3 all of them map to `admin` (D-03). A
route test fails on any unclassified route.

**Audit:** every auth event (login success and failure, lockout, TOTP success and failure,
enrolment, recovery-code use, logout, revocation, host-side resets) is written to the
hash-chained `config_audit_events` table, which moves into 0004 (§14). No secret, code or
token is ever recorded.

### 2. TOTP enrolment, recovery and replay prevention

**Algorithm**
- RFC 6238 with the stdlib (`hmac`, `hashlib`, `base64`): SHA-1, 6 digits, 30 s step, ±1 step
  accepted.
- The secret is 20 bytes from `secrets.token_bytes`.
- **Replay:** the last accepted time step is stored per operator (`operators.totp_last_step`).
  A code for that step or an earlier one is refused. *(R3)* The step is claimed with a
  conditional `UPDATE … WHERE totp_last_step IS NULL OR totp_last_step < :step`, which must
  affect exactly one row (`AuthService._claim_step`). Two concurrent requests with the same
  code therefore cannot both succeed.

**Mandatory second factor**
- After the password step the client gets only a pre-auth token. It is single-use, expires
  after 5 minutes, and is bound to that password step.
- At most **5 TOTP attempts** per pre-auth token; after that the token is invalidated.
- Per-operator TOTP failures count towards the lockout.
- A full session requires a valid TOTP code or recovery code.
- *(R3)* Re-authentication for sensitive actions (password + TOTP, CLOUD_SECURITY §2.2; today
  `POST /auth/recovery-codes`) honours the lockout. It answers one generic
  `invalid_credentials`, whichever factor failed.
- *(R3)* Password-first design: for an enrolled operator, a correct password yields the
  pre-auth step, so password validity is observable by design and bounded by the lockout. An
  un-enrolled operator outside loopback/admin network gets the same `401 invalid_credentials`
  as a wrong password, not a distinct refusal.

**Enrolment window** (password-only state; the bootstrap exception)
- An operator without TOTP gets an **enrolment-only** state, in which only the enrolment
  endpoints respond.
- It is accepted only from loopback or the admin network (D-44).
- It expires 24 h after `admin create` or `reset-mfa`. After that, host-side `reset-mfa` is
  required.
- This limits the window in which a stolen password alone could enrol an attacker's
  authenticator.

**Enrolment**
- The `otpauth://` URI and the base32 secret are shown **once**. There is no QR library (D-36;
  one would need a separate dependency approval).
- Enrolment completes only after a correct code is confirmed.

**Storage**
- The secret is encrypted by the credential store (§9): one active `credentials` row per
  operator (`owner_type = 'operator'`, `kind = 'totp_secret'`).
- It is never returned by any route.

**Recovery codes**
- Ten single-use codes, each ≥ 50 bits of entropy (for example 10 base32 characters),
  Argon2id-hashed and shown once.
- Regenerating them invalidates the old set.

**Credential store `unavailable` (KEK missing or unreadable)**
- TOTP verification and enrolment **fail**; they are never skipped.
- Recovery codes still work, because they are a designed second factor stored as Argon2 hashes
  and need no KEK. The operator can reach the dashboard (with a CRITICAL banner) while the KEK
  is restored on the host.
- Each use consumes a code and is audited as CRITICAL.

**Recovery never weakens authentication** (CLOUD_SECURITY §2.10)
- `maq-api admin reset-mfa` and `reset-password` run only on the host, revoke every session
  and are audited as CRITICAL.
- There is no email reset, no "disable TOTP" flag and no bypass variable.

### 3. CSRF protection

- Every non-GET request needs a valid `X-CSRF-Token` **and** a matching `Origin` (§4).
- The token is `HMAC-SHA256(session_key, session_token)`, compared in constant time.
  `session_key` is an infrastructure secret read from a file (`*_FILE`, D-32).
- The token is returned in the body of every response that issues a session *(R3: as
  implemented)*: `POST /auth/totp` (full session), `POST /auth/login` only at the enrolment
  stage, and `POST /auth/totp/enrol/confirm`. `GET /auth/session` returns it again. The
  pre-auth step returns no CSRF token. The SPA keeps it in memory only, never in
  `localStorage`.
- Login and the TOTP step have no session. They are protected by the Origin check,
  `SameSite=Strict` and, for the TOTP step, the pre-auth token.
- GET handlers have no side effects (route test). `GET /gateway/diagnostics` becomes POST.

### 4. Host and Origin validation (B3)

- *(R3: as implemented)* An own ASGI middleware, `maq_api.web_security.HostOriginGuard`, takes
  the place of Starlette's `TrustedHostMiddleware`, so that Host and Origin are checked in one
  place:
  - `MAQ_API_ALLOWED_HOSTS` holds exact names (no wildcard, no port), and an unknown or missing
    Host gets 400. IPv6 literals are handled and the port is ignored.
  - A repeated `Host` or `Origin` header is treated as invalid.
  - The local default is `127.0.0.1`, `localhost` and `[::1]` only.
- Every non-GET, login included, needs `Origin` equal to `MAQ_API_PUBLIC_ORIGIN` or to an
  explicitly configured development origin (for example the Vite dev server). When `Origin` is
  absent, a same-origin `Referer` is accepted; otherwise the answer is 403. `Origin: null` is
  refused. With `--behind-proxy` only `MAQ_API_PUBLIC_ORIGIN` is accepted (no loopback or
  development origins).
- CORS: no cross-origin access unless configured. The default is empty.

### 5. Reverse-proxy trust boundary

- Forwarding headers (`X-Forwarded-For`, `-Proto`, `-Host`) are honoured **only** when the TCP
  peer is in `MAQ_API_TRUSTED_PROXIES`. The list holds exact addresses, never `*` or a broad
  subnet.
- *(R3: as implemented, finding F-1)* uvicorn's own proxy-header handling is **switched off**
  (`maq-api serve` passes `proxy_headers=False`). Its default would trust `X-Forwarded-*`
  from 127.0.0.1/::1, i.e. from any local peer. The app applies uvicorn's
  `ProxyHeadersMiddleware` itself, once and outermost, with exactly the
  `MAQ_API_TRUSTED_PROXIES` list. `*` and subnets are refused when the settings load. The
  headers are not parsed a second time.
- Without a trusted proxy, the client IP is the TCP peer (T-PROXY-01).
- The proxy must overwrite, not append, client-supplied forwarding headers (T-PROXY-02). Whether
  that test runs in 3.2a depends on M0-D5 (the Caddy image).

### 6. Safe bind defaults (B4)

- `maq-api serve` binds to loopback by default.
- A non-loopback bind is allowed only with `--behind-proxy` (D-42). *(R3: as implemented)* That
  mode refuses to start unless **all** of these hold:
  - `MAQ_API_ALLOWED_HOSTS` is set explicitly;
  - `MAQ_API_TRUSTED_PROXIES` names the proxy;
  - `MAQ_API_PUBLIC_ORIGIN` is set;
  - no secret comes from an environment variable (`*_FILE` only, D-32);
  - `MAQ_API_SESSION_KEY_FILE` is set;
  - docs are disabled and `--reload` is off;
  - the platform is not Windows (the KEK mode cannot be checked);
  - the operator tables exist;
  - at least one active admin is **TOTP-enrolled or still inside its 24 h enrolment window**
    (finding F-3: the bootstrap needs the running api to enrol);
  - the credential store is available.

  `--workers` must be 1 in every mode.
- Without the flag, a non-loopback bind is **refused**.
- Before M5 no admin can exist, so `--behind-proxy` cannot start (fail closed by construction).
- The MT5 gateway's public-bind refusal is unchanged.

### 7. Health endpoint exposure (B2)

- `GET /api/v1/livez` returns exactly `{"status":"ok"}`.
- `/health`, `/version`, `/runtime`, `/overview` and every other data route need a session
  once M5 lands.
- The public list is exactly `/livez`, `/auth/login`, `/auth/totp`, `/auth/status` and the
  static SPA files (D-24). A test asserts that list.
- The generic 500 body omits the exception class outside development.

### 8. Swagger / OpenAPI exposure (B6)

- `/api/v1/docs` and `/openapi.json` are not mounted unless `MAQ_API_ENABLE_DOCS=1`
  (T-WEB-04).
- When enabled they need a session and are refused in `--behind-proxy` mode, so they are served
  only on loopback.
- The CSP exemption for CDN-hosted Swagger assets is removed from the default policy.

### 9. Credential encryption at rest

- AES-256-GCM (`cryptography` `>=50.0.2`), with a fresh 96-bit nonce per record from
  `os.urandom`.
- AAD = `"techi/v1|" + id + "|" + kind + "|" + owner_type + "|" + owner_id`. The row id is
  generated before encryption.
- The fingerprint is `HMAC-SHA256(HKDF(KEK, "fingerprint"), plaintext)[:8]`.
- `credentials.owner_type` gains `'operator'` and `kind` gains `'totp_secret'`. A partial unique
  index on `(owner_type, owner_id, kind) WHERE deleted_at IS NULL` enforces one active TOTP
  secret per operator. Both PostgreSQL and SQLite support partial indexes.
- No route returns a value, ciphertext or nonce (schema test).
- Values are decrypted only for one use (`SecretStore.use`) and held in a `bytearray` that is
  zeroed best-effort. Python cannot guarantee wiping; the limitation is documented.
- **3.2a mounts no credential route.** The only real rows written in 3.2a are operators' TOTP
  secrets, created through authenticated enrolment. User credentials (AI, Binance, gateway) wait
  for 3.3, after the security review.

### 10. Master key (KEK) management and recovery

- A `KekProvider` interface. The 3.2a implementation is the **file provider** (OD-5, D-31),
  read from `MAQ_API_KEK_FILE`. *(R3: as implemented)*
  - The file name must end in `_v<N>`, the key version recorded per credential
    (`/run/secrets/techi_kek_v1` in containers).
  - Older versions are found as **siblings in the same directory** with the same prefix and a
    lower `N`. Newer versions are never loaded.
- The file must be exactly 32 bytes.
- On POSIX it must not be group- or world-readable; otherwise the store is `unavailable`.
- On Windows (local development only) the POSIX mode check does not apply. A warning is
  logged, and `--behind-proxy` is refused when the mode check cannot be performed. *(R3)* Keep
  the file in the API user's profile. This is **operator guidance; the code does not enforce
  the location**.
- `keyring` is **not** used (D-45). Sealed mode and a KMS remain possible behind the same
  interface.
- **Bootstrap order** (documented in the runbook and enforced by refusals):
  `secrets init` → `admin create` → first login → TOTP enrolment.
- **Lifecycle commands** (all audited; CLOUD_SECURITY §4.3):
  - `secrets init` refuses if a KEK exists, and never runs at start-up or from the web;
  - `rotate-kek` re-encrypts **every** `credentials` row, TOTP secrets included, in one
    transaction and verifies them;
  - `retire-kek`;
  - *(R3)* there is no "point back to the old file" rollback after a **committed** rotation:
    the keyring never loads a newer version, so the re-encrypted rows would not decrypt. Keep
    the new version. A true rollback is a database restore together with the old KEK. Between
    the commit and the api restart the running api still holds the old keyring, so TOTP
    answers 503 (recovery codes work).
  - `export-recovery` / `import-recovery` (scrypt N=2^17, r=8, p=1 → AES-256-GCM);
  - `secrets status` verifies that every row decrypts.
- **Recovery consequences:**
  - Losing the KEK makes every TOTP secret unrecoverable. Each operator then needs host-side
    `reset-mfa` and re-enrolment; recovery codes bridge the gap.
  - A DB restore needs the KEK version its rows reference; otherwise use the same path.
- **Local development:** each developer creates a KEK with `secrets init --out` at a git-ignored
  path. Tests use a temporary-directory KEK fixture. No KEK is ever committed (gitleaks).
- **Fail closed** (CLOUD_SECURITY §4.5):
  - missing, wrong-size, unreadable or over-permissive KEK → `unavailable`;
  - row with an absent KEK version → `credential_key_missing`;
  - AAD or decryption failure → `credential_invalid`, never retried with another key;
  - for TOTP behaviour, see §2.
- T-SEC-C02 (Compose file-secret permissions) runs on native Linux Docker (`ubuntu-latest`),
  because Docker Desktop on macOS does not reproduce Linux UID and mode semantics.

### 11. CLI execution: structured argv, no shell (B7)

- `subprocess.Popen` with `shell=False` and an argument **list** on every OS. There is never a
  string command, `list2cmdline` call or `cmd.exe /c` wrapper on a provider path (T-CLI-01).
- **Explicit executable resolution:**
  - each account stores one absolute executable path (plus, for Node launches, the absolute
    script path), resolved once at configuration/probe time, together with SHA-256 and version;
  - the runner never re-resolves at call time;
  - a changed hash gives `executable_changed` and requires a re-probe (T-CLI-02);
  - `.ps1` is refused.
- **Paths containing spaces** (for example `C:\Program Files\nodejs\node.exe`) are safe in
  direct-launch mode. Python quotes list arguments for the MSVCRT/`CommandLineToArgvW` rules
  that `node.exe` and `codex.exe` use, and no cmd parsing occurs.
- **Argument-injection protection:**
  - fixed per-provider templates;
  - the only variables are `{model}` (regex `^[A-Za-z0-9._:/-]{1,64}$`, which must be in the
    account's `allowed_models`) and `{output_file}` (generated by the api);
  - no variable may start with `-`;
  - the prompt goes only through stdin (T-CLI-07).
- **Encoding and working directory:**
  - stdio uses `encoding="utf-8", errors="replace"`;
  - the working directory is an api-owned empty directory, never a user or repository
    directory.
- **Environment allowlist** (SECURITY_AND_RISK §5.2), plus these never passed:
  - `NODE_OPTIONS`, `NODE_PATH` and any other `NODE_*` (code injection into Node through
    `--require`/`--import`). *(R3: as implemented)* The one exception is
    `NODE_EXTRA_CA_CERTS`, and only when the configuration names it (`NETWORK_OPTIONAL`,
    together with the proxy variables; no configuration key names them yet, L-3);
  - `MAQ_*`, provider API keys, Binance keys and session secrets.

  T-WIN-03 checks the Windows minimum (`SystemRoot`, `ComSpec`, `PATHEXT`).
- **No sensitive command-line logging:**
  - logs record the account, template id, executable hash, model id, exit status, duration and
    the redacted 2 KB stderr tail;
  - they never record the prompt, the environment, the stdout payload or credential-file
    contents;
  - the full argv is logged only at debug level, and only because it never contains a secret
    (enforced by test).
- **Error mapping:** `not_signed_in`, `usage_limit`, `rate_limited`, `model_unavailable`,
  `timeout`, `cli_error`, `invalid_output` (T-CLI-06).
- Probes use the same runner. No retry is ever added (ADR-0011).

### 12. Windows `.CMD` and `.EXE` compatibility

- **`.exe` (Claude Code):** spawned directly.
- **Codex — the `.cmd` shim is not used for provider calls.** The runner launches one of these
  directly:
  - **(A) preferred:** the absolute `node.exe` with the absolute
    `…\node_modules\@openai\codex\bin\codex.js`. This is the package's documented entry point.
    Node then spawns `codex.exe`, which the Job Object contains.
  - **(B) alternative:** the absolute native `…\vendor\x86_64-pc-windows-msvc\bin\codex.exe`.
    The tree is smaller, but the path is an internal package layout and may change between
    versions; the stored hash and version catch that.

  The choice is made in M2 from the M2 pre-check output (Windows guide). Either way cmd parsing
  never applies, and the M0.2 findings are avoided:
  - argument expansion through `%*` (the "BatBadBut" injection class);
  - cmd's current-directory-first lookup of `node`;
  - the pre-June-2026 `cmd-shim` `PATHEXT` weakness (a `node.js` file run by Windows Script
    Host);
  - cmd.exe's `AutoRun` hook.
- **Fallback (only if A and B are impossible):** the shim with every argument **and** its own
  absolute path matching `^[A-Za-z0-9._:/\\=-]+$`.
  - Spaces are not allowed, so a shim under a profile path containing spaces is refused.
  - The working directory is api-owned and empty.
  - This mode is reported as degraded in readiness.
- PowerShell resolves `codex.ps1`, Python `codex.CMD`; the stored absolute path removes that
  ambiguity.

### 13. Process-tree timeout, cancellation and cleanup verification

- **Windows (primary):**
  - Create the child with `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_SUSPENDED`.
  - Assign it to a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, through ctypes (no new
    dependency). Breakaway is never permitted.
  - Then resume it, using documented Toolhelp32 thread enumeration + `ResumeThread`.
  - The suspended start closes the race in which `node.exe` spawns `codex.exe` before the
    assignment.
  - If the job cannot be created or assigned, the call is refused; there is no unprotected
    spawn.
  - On timeout or cancellation: `TerminateJobObject`; the fallback is `taskkill /T /F /PID`
    (proven on the host, D-47).
- **POSIX:**
  - `start_new_session=True`.
  - On timeout, `killpg(SIGTERM)`, then `SIGKILL` after a 5 s grace.
  - For Codex on POSIX, `codex.js` replaces itself with the binary when Node provides
    `process.execve`, and otherwise spawns it as a child. The process group holds it either
    way.
- **Cleanup verification after every kill:**
  - Windows: `QueryInformationJobObject(JobObjectBasicProcessIdList)` must report 0 processes.
  - POSIX: `killpg(pgid, 0)` must raise `ProcessLookupError`.
  - If processes remain, the run is recorded as `timeout` with `cleanup_incomplete`, a CRITICAL
    event is raised, and the next call to that account is refused until the remaining processes
    are gone.
  - The generated output file is deleted in `finally`.
- **Both:**
  - `communicate()` always runs with a timeout, including the drain after a kill (the D-21 root
    cause).
  - The call returns within `timeout + 5 s` (Windows, T-CLI-05/T-WIN-05) or `timeout + 6 s`
    (POSIX, T-CLI-08).
  - Cancellation uses the same path.
  - Timeouts: *(R3: as implemented)* the runner accepts any value in (0, 900] s. Provider
    calls use their configured timeouts (5–900 s, `MAQ_API_PROVIDER_TIMEOUTS`, clamped). The
    host check W-5 deliberately uses 3 s. Concurrency is 1–4 per account.
- **Windows regression tests (CI `windows-latest`, no real CLI):**
  - a `.cmd` double that starts `node`-like and native-like grandchildren;
  - an `.exe` double;
  - a path with spaces;
  - injection payloads (`&`, `|`, `%VAR%`, `^`, quotes, a leading `-`) refused in fallback
    mode and passed literally in direct mode;
  - a timeout with a grandchild → 0 processes left in the job;
  - cancellation mid-run;
  - an environment without `NODE_OPTIONS`/`MAQ_*`;
  - log capture showing no prompt or environment.

  After M2, the operator repeats check 7 on the host with the new runner against a harmless
  double, plus `--version` for both CLIs (never a prompt).

### 14. PostgreSQL migration order

Valid on a fresh PostgreSQL database and on SQLite, without `ALTER TABLE … ADD CONSTRAINT`
and without any cycle:

| Rev | Phase / milestone | Tables, in create order | FKs (all point backwards) |
|---|---|---|---|
| 0001–0003 | existing files, unchanged | — | — |
| **0004** `operator_auth` | 3.2a / M5 | `operators` (incl. `totp_enabled_at`, `totp_last_step`), `operator_sessions` (incl. `mfa_at`), `operator_recovery_codes`, `credentials` (incl. `kek_provider`, `key_version`; partial unique index), `config_audit_events` | sessions, recovery codes → operators; `credentials.created_by` → operators (nullable for host CLI actions); `config_audit_events.actor_operator_id` → operators (nullable = system) |
| **0005** `config_center` | 3.3 | `trading_engines`, `trading_connections`, `ai_accounts`, `ai_account_tests` | → `credentials`, `operators`, `agents` (0001), `trading_engines` |
| 0006–0009 | unchanged | as in DATABASE_DESIGN §2 | — |

- `credentials` and `config_audit_events` **move from 0005 to 0004**. Migration numbers do not
  change, so references elsewhere (for example "0006 engine provenance", D-22) stay valid.
- `operators.totp_credential_id` and `totp_secret_ref` are **not** created (option d).
- Downgrade of 0004 drops the tables in reverse order. It is data-bearing (encrypted TOTP
  secrets, the audit chain). *(R3)* The `maq-api db downgrade <rev> --i-have-a-backup`
  command is **planned (T-DB-04), not implemented in 3.2a**: `db` offers only
  `upgrade | current | copy`. Until it exists, rolling back 0004 means restoring the
  pre-upgrade backup into a fresh database. The Alembic downgrade itself is tested
  (round trip), but running it by hand is not a supported operator path.
- **SQLite copy rehearsal (T-MIG-05):**
  - `db copy` copies the Windows DB (revision 0003) into an empty PostgreSQL DB at the **same**
    revision (D-37), then `upgrade head` creates the empty 0004+ tables.
  - Later copies at head insert in topological order:
    `operators → sessions/recovery codes → credentials → config_audit_events → …`.
  - The `config_audit_events` hash chain is copied verbatim and re-verified after the copy.
- **CI:** upgrade → downgrade → upgrade for every revision, on SQLite and PostgreSQL, plus
  `alembic check` (T-DB-C01/C02).
- **PostgreSQL major 18**, digest-pinned (M0-D4). The locked driver `psycopg` 3.3.9 is past
  3.2.8, which added PostgreSQL 18 libpq support. Server compatibility is proven by
  T-DB-C01/C02, not assumed.
- **The rehearsal** uses a privately transferred copy of the P4 backup. It checks the empty
  WAL companion and `journal_mode` on a copy and destroys the rehearsal data afterwards. No
  Windows DB file is modified. Existing migration files are never edited.

### 15. Docker local-only foundation

- `api` and `backup` Dockerfiles, `compose.yaml` + `compose.dev.yaml` and `.dockerignore`, on
  local Docker and in CI only. Nothing is pushed and no VM exists.
- The api image runs as UID 10001 on a read-only root filesystem, writing only to `/tmp` and
  the state volume (T-IMG-02). It contains no `*.db`, `.env*`, credential files, `.git` or
  `node_modules` (T-IMG-03).
- Only the proxy publishes ports. `postgres` sits on an internal network.
- Secrets are Compose file secrets, never `environment:` entries (T-SEC-C01).
- **PostgreSQL 18 image layout:** `PGDATA=/var/lib/postgresql/18/docker`,
  `VOLUME /var/lib/postgresql`. The `pgdata` volume must mount at `/var/lib/postgresql`, not the
  pre-18 `/var/lib/postgresql/data` path in DOCKER_TOPOLOGY §1. DOCKER_TOPOLOGY is corrected
  in M6.
- Every image is official and digest-pinned. The image set (Python, Node, `uv`, Caddy; no
  `busybox`) needs operator approval before use (M0-D5). *(R3: as decided and implemented)*
  - The api image uses `python:3.13-slim-trixie` (D-49, replacing slim-bookworm, which had 3
    Critical won't-fix CVEs).
  - The backup image is built from the verified PostgreSQL image and runs as UID 10001, so it
    can read the 10001-owned `techi_db_password` on Linux (finding R3-4).
  - Every Compose service that mounts a 10001-owned secret runs as `10001:10001`, enforced by
    `tests/test_ci_security.py::TestComposeHardening`.
  - The Grype gate scans only the api image. The PostgreSQL, backup and Caddy images are not
    scanned yet (open item, implementation report §13.4 A-2).

### 16. CI security controls

- **`pip-audit`:** proposed to run as an **isolated, hash-pinned CI tool** outside `uv.lock`
  (M0-D2; this changes P3's "dev group" placement and needs approval). It audits the
  `uv export --frozen` requirements with `--disable-pip --require-hashes --strict`.
- **`gitleaks`:** the release binary v8.30.1, SHA-256-verified in the workflow. Not the action.
- **Grype:**
  - *(R3: as decided, D-48 M0-D3)* The direct `anchore/grype` release binary is used: v0.121.2,
    SHA-256-pinned in the workflow and cross-checked against `checksums.txt`. It replaces
    the originally approved `anchore/scan-action`, whose default was v0.118.0.
  - Either way: `GRYPE_DB_REQUIRE_UPDATE_CHECK=true` (fail closed when the DB cannot be
    refreshed); the default DB age validation (≤ 5 days) and checksum validation stay on; the DB
    build date is recorded.
  - Failure policy: `--fail-on critical`. `high` is reported and reviewed. Waivers live in a
    reviewed ignore file with the CVE, package, reason, owner and an expiry of ≤ 90 days.
- **Also:** `docker buildx` (runner built-in; its version is recorded per run), `npm audit`,
  ruff `S`. Actions are pinned by full SHA, images by digest, binaries by SHA-256.
- **Trivy is not used.**
- **7-day release-age rule**, with a **security-fix exception** that is never automatic. All of
  these must hold:
  1. **Verified upstream advisory:** a published advisory from the upstream project or a CVE
     record, with its identifier.
  2. **Specific affected version:** the advisory names the version that the 7-day rule would
     otherwise select.
  3. **Confirmed applicability:** the vulnerable component and attack precondition are
     reachable in *our* use of the artifact, stated per use (CI service, local Compose,
     production).
  4. **Verified fixed release:** the advisory or release notes name the candidate version as
     the fix.
  5. **Trusted origin:** same upstream publisher and channel (official image, GitHub release,
     PyPI Trusted Publishing).
  6. **Integrity:** an immutable digest or SHA-256 pinned, cross-checked against a second
     upstream statement where one exists.
  7. **Documented operator approval** for that specific artifact and version, recorded in
     DECISIONS.
  8. **Rollback plan:** the previous pin is recorded, and the revert is one commit.
  9. **Expiry:** the exception lapses when the release turns 7 days old; it is re-checked then.

### 17. Rollback strategy

- Each milestone is a separate change set on `techi/development`. Rollback means reverting that
  milestone; nothing is deployed.
- Migrations ship with tested downgrades (T-DB-C01). The 0004 downgrade is data-bearing and
  needs a backup. *(R3)* There is no operator `db downgrade` command in 3.2a (§14). Rollback is
  a restore of the pre-upgrade backup.
- In 3.2a the only secrets are TOTP secrets and test data. After a rollback below 0004, operators
  re-enrol, and no user credential can be lost.
- The legacy CLI path is replaced, not kept behind a flag. Rolling back M2 re-opens B7 and must
  be accepted explicitly.
- A dependency is reverted by restoring `pyproject.toml` and `uv.lock` together; the hook
  regenerates the requirements files.

### 18. Fail-closed behaviour (summary)

| Condition | Behaviour |
|---|---|
| No admin | protected routes `401 auth_not_configured`; `--behind-proxy` refuses |
| Enrolment window expired, or request not from loopback/admin network | enrolment refused; host `reset-mfa` |
| TOTP attempts exhausted for a pre-auth token | token invalidated; counts towards lockout |
| Replayed TOTP step | refused |
| Missing or unknown Host | 400 |
| Non-GET with a foreign or missing Origin, or a bad CSRF token | 403 |
| Non-loopback bind without `--behind-proxy`; `--behind-proxy` without admin, hosts or proxies; `--workers > 1` | refuse to start |
| `*_FILE` pointing at a missing or unreadable file | refuse to start; no env fallback (T-SEC-C03) |
| KEK missing, wrong size, unreadable or over-permissive | store `unavailable`; TOTP and enrolment refused (recovery codes only); `admin create` refused; CRITICAL |
| CLI executable hash changed | `executable_changed`; no call until re-probe |
| Fallback-mode argument or path outside the allowlist | refused before spawn |
| Job Object cannot be created or assigned | call refused |
| Processes remain after a kill | `cleanup_incomplete`; account blocked until clean; CRITICAL |
| Grype DB update check fails | scan fails |
| Advisory, checksum, digest or release-age check fails (without an approved exception) | the addition is blocked |

Unchanged and out of scope: `BROKER_WRITES_LOCKED = True`; DEMO-only read-only MT5; read-only
Binance keys; operator-confirmed paid analysis with no retries; no live trading.

## Amendment: Passkeys (OD-36 A approved 2026-11-30; implemented on development, not deployed)

- A full session needs two factors: password + TOTP, password + recovery code, or a passkey with user verification
  (WebAuthn, RP ID `quant.techi.com.al`, origin from `MAQ_API_PUBLIC_ORIGIN`; IP origins never). There is still no
  bypass flag. `MAQ_API_PASSKEYS=0` only removes the passkey option.
- `PUBLIC_ROUTES` grows from 4 to 6: `POST /auth/passkey/options` and `POST /auth/passkey/verify` (rate-limited like
  `/auth/login`).
- Registration and removal need a fresh password + TOTP (the reauth window never counts); `reset-mfa` and
  `admin revoke-passkeys` revoke every passkey; `admin unlock` ends a lockout.
- Brute force: failed passkey assertions count towards the per-operator lockout. A valid passkey signs in during a
  lockout and ends it: the lockout protects the guessable factors, and a lockout caused by someone else's wrong
  passwords must not shut the operator out (safe recovery).
- Design and tests: [docs/phase-3/PASSKEY_DESIGN.md](../phase-3/PASSKEY_DESIGN.md) §8–9.

## Blocker mapping

| Blocker | Closed by | Milestone | Verifying tests |
|---|---|---|---|
| B1 | §1–3 | M5 (on the M4 crypto core) | T-AUTH-01..20, T-WEB-02 |
| B2 | §7 | M3 (`/livez`, route classification) → M5 (enforced) | T-LIVE-01 |
| B3 | §4 (Host, Origin); §3 (CSRF) | M3; CSRF in M5 | T-WEB-01, T-WEB-02 |
| B4 | §5, §6 | M3; re-verified with the proxy in M6 | T-AUTH-15/16, T-PROXY-01..03 |
| B5 | `*_FILE` settings (D-32), the closure named in CLOUD_SECURITY §0 | M3. The store (§9–10, M4/M5) is required before any credential is stored (3.3) | T-SEC-C03, T-SEC-C01/C02 |
| B6 | §8 | M3 | T-WEB-04 |
| B7 | §11–13 | M2 | T-CLI-01..09, T-WIN-03, T-WIN-05 |

The cloud stays blocked until B1–B6 are closed **and** reviewed. B7 blocks local CLI use until
M2 passes on Windows CI and the host re-check.

## Consequences

- **Order versus the Phase 3.1B closure plan:**
  - A schema-free crypto core (M4: KEK provider, envelope, `secrets` CLI, T-SEC-C02) precedes
    operator auth.
  - M5 creates all security tables in 0004.
  - `credentials` and `config_audit_events` move from 0005 to 0004, and 0005 becomes 3.3-only.
  - No migration is renumbered.
  - This **replaces** the M0 draft's "swap 0004/0005" proposal, which would have left
    `credentials.created_by` pointing at a not-yet-created table.
- **KEK becomes availability-critical for logins.** When it is unavailable, TOTP fails and
  operators can sign in only with recovery codes. This is stated in the runbook and the UI.
- **Dashboard:** gains login, TOTP and enrolment flows in M5. Between M3 and M5 the local
  dashboard keeps working on loopback.
- **Tests:** shared api fixtures log in by default (D-03). New tests cover the
  unauthenticated paths. Windows CI gains real process-tree tests.
- **Dependencies:**
  - `cryptography` (M4) and `argon2-cffi` (M5), in `packages/maq-api` only;
  - `argon2-cffi-bindings` held at 26.1.0 until 26.2.0 is ≥ 7 days old (2026-11-20) with no
    advisory;
  - `pip-audit` kept out of the application graph if M0-D2 is approved.
- **Risks accepted:**
  - the file KEK does not protect against root on the host (OD-5);
  - memory zeroing in Python is best-effort;
  - TOTP uses SHA-1 (the RFC 6238 default, for authenticator compatibility);
  - Safari's handling of `__Host-` cookies on `http://localhost` is unverified;
  - the installed npm Codex package was not verified against the GitHub tag that was read.
- **Supersedes nothing.** It refines D-03, D-21, D-31, D-36 and D-42. It proposes amendments
  to DATABASE_DESIGN §2–3 and CLOUD_DATABASE_MIGRATION §3 (0004/0005 content,
  `totp_credential_id` dropped) and to DOCKER_TOPOLOGY (PostgreSQL 18 volume path), to be
  applied when the ADR is accepted. ADR-0014 stays Accepted; ADR-0013 stays Proposed.
