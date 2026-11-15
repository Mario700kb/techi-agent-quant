# Cloud Security Design (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14); not implemented.** Operator
  approvals OD-4 (public HTTPS + auth + mandatory TOTP + IP restrictions) and OD-5 (protected
  host-file KEK) are applied below. This document **extends**
  [SECURITY_AND_RISK](SECURITY_AND_RISK.md) for an internet-facing deployment. Where the two
  differ, this document states the change and the decision that records it (D-31, D-32,
  D-36, D-42). Everything not mentioned here (Binance key policy §6, spot risk §10,
  execution safety §9, CLI hygiene §5) carries over unchanged.

---

## 0. Deployment blockers

Nothing is deployed to a public address, and **no user credential (AI key, Binance key,
gateway token) is stored anywhere in the cloud**, until blockers B1–B6 are closed and
reviewed.

| # | Blocker | Evidence on `edc9d9c` | Closed by |
|---|---|---|---|
| B1 | No operator authentication; every route, including writes, is open | `maq_api/app.py` (no auth dependency or middleware) | §2, 3.2 step 3 |
| B2 | Detailed `/health` is public | `routes/system.py:132-182` | `/livez` + authenticated `/health` (D-23) |
| B3 | No Host/Origin validation (DNS rebinding, cross-site POST) | `app.py` | §2.4 |
| B4 | `serve` only warns on a non-loopback bind; no proxy-trust configuration | `maq_api/cli.py:44-50` | §2.6, D-42 |
| B5 | Secrets only from env vars; no file-secret support | `maq_api/settings.py` | §4.1, D-32 |
| B6 | Swagger UI public and CDN-loaded | `app.py` (`docs_url`, CSP exemption) | disabled in production (§2.7) |
| B7 | `shell=True` + incomplete process-tree kill on Windows | `agents/cli_agent.py:57-68` | D-21 (blocks CLI use; not a blocker for the cloud image, which ships no CLI) |

**Re-confirmed at the Phase 3.1B closure (2026-11-14):** no application source changed since
`edc9d9c` (`git diff` covers documentation only), so B1–B7 are all still **open**. The cloud
deployment stays blocked until B1–B6 are fixed and verified (CLOUD_TEST_MATRIX), and B7
blocks any local CLI use. `BROKER_WRITES_LOCKED = True` is unchanged, and no live trading or
real order execution is authorized.

## 1. Threat model additions for an internet-facing host

| Adversary / path | Example | Control |
|---|---|---|
| Internet scanner / credential stuffing | `POST /api/v1/auth/login` floods | per-IP and per-username limits, lockout, Argon2id cost, TOTP, generic error messages (§2.3) |
| Session theft | stolen cookie via XSS or a shared device | `HttpOnly`, `Secure`, `SameSite=Strict`, `__Host-` prefix, short idle timeout, re-auth for sensitive actions, revocation, strict CSP (§2.2) |
| CSRF | cross-site form POST to a write route | SameSite=Strict + `X-CSRF-Token` + `Origin`/`Referer` check on every non-GET (§2.4) |
| XSS | injected markup in an AI rationale or a symbol name | React escaping (no `dangerouslySetInnerHTML`, tested), CSP `script-src 'self'` without `unsafe-inline`, `X-Content-Type-Options: nosniff`, JSON responses only |
| DNS rebinding | attacker domain resolves to the VM | Host allowlist = the production domain(s) only; unknown Host → 400 at the proxy and again in the api |
| Proxy header spoofing | client sends `X-Forwarded-For: 127.0.0.1` | proxy overwrites forwarding headers; api honours them only from the proxy's address (§2.6) |
| Reaching internal services | direct connection to Postgres/api/gateway | nothing published except 80/443; Postgres on an internal network; gateway only inside the ZeroTier network (D-54) |
| VM / Linode account compromise | console access, snapshot download | Linode 2FA, SSH keys only, KEK not inside DB backups, age-encrypted off-host backups (CLOUD_OPERATIONS §2) |
| Supply chain | malicious dependency or base image | locked deps (`uv.lock`, `package-lock.json`), pinned digests, image scan, dependency audit, Dependabot (CLOUD_OPERATIONS §7) |
| Unauthorized credential access | a logged-in session reads saved keys | there is no read path for secret values; `manage_credentials` + re-auth + TOTP for writes; audit (§3) |

Out of scope (as before): a malicious administrator with root on the VM, and multi-tenant
isolation. With root on the VM, an attacker can read the KEK file and the database. The
design limits the blast radius (off-host encrypted backups, read-only exchange keys, no
trading writes), but it cannot prevent that.

## 2. Operator authentication in the cloud

The mechanism stays as approved in Q1/D-03 (Argon2id, DB sessions storing only the token
hash, cookie transport, CSRF header, Origin check, Host allowlist, lockout, rate limit,
idle + absolute expiry, audit). Cloud amendments (D-36):

### 2.1 Bootstrap and exposure sequence ("dark until authenticated")

1. Deploy with the Cloud Firewall admitting 443 **only from the operator's current IPs**.
2. Create the first admin over SSH:
   `docker compose run --rm api maq-api admin create --username <name>` (password prompted;
   never an argument; D-04). Until an admin exists, protected routes answer
   `401 auth_not_configured`.
3. Enrol TOTP for that admin through the authenticated UI (QR shown once; secret encrypted by
   the credential store) and confirm a code. Generate 10 single-use recovery codes
   (Argon2id-hashed).
4. Run the security tests (CLOUD_TEST_MATRIX T-AUTH-*, T-WEB-*, T-PROXY-*) against the
   deployed instance. A manual review follows.
5. Only then open 443 to `0.0.0.0/0` (the operator needs mobile access from anywhere).
   Sensitive actions stay restricted to the admin network (§2.9).

### 2.2 Sessions and cookies

| Property | Value | Change vs SECURITY_AND_RISK §2 |
|---|---|---|
| Cookie name | `__Host-techi_session` | new prefix: forces `Secure`, `Path=/`, no `Domain` |
| Flags | `HttpOnly; Secure; SameSite=Strict; Path=/` | `Secure` always (TLS terminates at the proxy; the api knows the scheme from the trusted proxy) |
| Token | `secrets.token_urlsafe(32)`; DB stores SHA-256 only | unchanged |
| Idle / absolute | 30 min / 12 h; mobile convenience does not extend them | unchanged |
| Rotation | new token at login, at TOTP step-up and at privilege change | new |
| Re-auth | password + TOTP within 5 min for credential create/replace/delete, enabling a connection, TOTP reset, recovery-code regeneration | TOTP added |
| Logout | `POST /auth/logout` deletes the row and expires the cookie; "sign out everywhere" revokes all | unchanged |
| Session list | UI shows active sessions (created, last seen, IP from trusted proxy, truncated UA) | new |

### 2.3 Brute-force protection

- Per username: 5 failures → 15 min lock (unchanged), exponential to 24 h on repeat.
- Per client IP (from the trusted proxy): 10 attempts/min, 50/hour, then 429 with
  `Retry-After`.
- Global: if login failures exceed 100/hour, every failure is delayed 1 s and a CRITICAL
  event is raised.
- Responses never reveal whether a username exists (same message and similar timing:
  Argon2 verification runs against a dummy hash).
- All limits are in-process (valid because the api runs as one worker; §2.9).

### 2.4 Host, Origin and CSRF

- `MAQ_API_ALLOWED_HOSTS=techi.example.org` (the real domain; `localhost`/`127.0.0.1` only in
  dev). Enforced twice: the edge proxy (NPM, D-53) has one proxy host for that domain and a
  *Default Site* that never forwards (444/404), and the api uses `TrustedHostMiddleware` for
  defence in depth.
- `MAQ_API_PUBLIC_ORIGIN=https://techi.example.org`. Every non-GET, including login, needs
  `Origin` equal to it (or a `Referer` with that origin when `Origin` is absent); otherwise 403.
- CSRF token from the session (HMAC of the session token), returned in the login and
  `GET /auth/session` bodies, kept in memory by the SPA, sent as `X-CSRF-Token`, compared in
  constant time. Never in localStorage.
- GET handlers have no side effects (route test; the `GET /gateway/diagnostics` exception
  becomes POST, as planned).
- CORS: no cross-origin access in production (`MAQ_API_CORS_ORIGINS` empty). The SPA is
  same-origin.

### 2.5 Security headers (set by the api, with the edge proxy adding transport headers)

| Header | Value |
|---|---|
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` (NPM *HSTS Enabled* + *Subdomains*, D-53; `preload` only after the domain is stable) |
| `Content-Security-Policy` | existing policy: `default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'`, plus `base-uri 'none'; form-action 'self'; object-src 'none'`. `style-src 'unsafe-inline'` is reviewed in 3.2 (Tailwind output is a file; inline styles come from React `style=` props) |
| `X-Content-Type-Options` | `nosniff` (existing) |
| `X-Frame-Options` | `DENY` (existing) |
| `Referrer-Policy` | `no-referrer` (existing) |
| `Cross-Origin-Opener-Policy` | `same-origin` (existing) |
| `Cross-Origin-Resource-Policy` | `same-origin` (new) |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), payment=()` (new) |
| `Cache-Control` | `no-store` on every `/api/v1` response (new); hashed static assets `immutable` |
| `Server` | no version (`server_tokens off` in NPM; the header itself still says `nginx`) |

### 2.6 Reverse-proxy trust

**Changed by D-53 (2026-11-15):** the cloud edge is Nginx Proxy Manager (NPM), forwarding
**directly** to the api (topology b). Caddy remains only the local/CI proxy in `compose.yaml`.

- NPM is the only hop. It sets `X-Forwarded-Proto` and `X-Forwarded-Scheme`, and it **appends**
  the peer address to any client-supplied `X-Forwarded-For` (`$proxy_add_x_forwarded_for`).
  The api applies uvicorn's `ProxyHeadersMiddleware` with the exact `MAQ_API_TRUSTED_PROXIES`
  list. That middleware reads the header right to left and takes the first untrusted address,
  so the spoofed values to the left are ignored. **To verify by test (T-PROXY-02)** through the
  real NPM.
- NPM joins the external `edge` network with a fixed address, so the trusted list is one IP,
  not a subnet and never `*`. uvicorn's own proxy-header handling stays off (`proxy_headers=False`,
  ADR-0015 §5). The app applies the list itself.
- `serve --behind-proxy` (D-42) refuses to start unless auth is configured, at least one
  allowed host is set and the trusted-proxy list is non-empty. Without `--behind-proxy`, a
  non-loopback bind is refused (the Phase 3.1 D-19 rule for local use).
- The client address must reach NPM unchanged for IPv4 and IPv6. That requires
  `"userland-proxy": false` (LINODE_DEPLOYMENT_DESIGN §7). With `docker-proxy` in the path, an
  IPv6 client can appear as the bridge gateway (T-ADM-02).

### 2.7 Error responses and exposed surface

- The generic 500 handler stays (`{"error": "internal_error"}`). It drops `detail: <exception
  class name>` in production, because class names leak implementation details.
- 422 validation bodies never echo `input` (SECURITY_AND_RISK §5.3).
- `/api/v1/docs` and `/api/v1/openapi.json` are disabled unless `MAQ_API_ENABLE_DOCS=1`,
  which production never sets.
- Public routes (complete list): `GET /api/v1/livez` → `{"status":"ok"}`;
  `POST /api/v1/auth/login`; `POST /api/v1/auth/totp` (second step, bound to a short-lived
  pre-auth token); `GET /api/v1/auth/status`; the static SPA files.
- Edge limits (NPM Advanced config, D-53): request body 1 MB (`client_max_body_size 1m`; the
  API has no uploads), header/body timeouts, 60 s response timeout (analysis is asynchronous).

### 2.8 Approved access model (OD-4, 2026-11-14)

**Public HTTPS with operator authentication, mandatory TOTP and IP restrictions.** VPN-only
access was considered and not chosen (the earlier comparison is in the git history of this
file). The layers:

| Layer | Control | Applies |
|---|---|---|
| Edge | Cloud Firewall: 443/80 from the **allowlist only** during the dark launch; from any address after the §2.1 gate. 22 from the allowlist only. No inbound tunnel port: ZeroTier connects outbound (D-54); `9993/udp` optional, only for a direct path | always |
| Transport | HTTPS enforced (80 → 301 → 443), HSTS, TLS 1.2+ | always |
| Identity | password (Argon2id) + **TOTP, mandatory for every operator**; no session without the TOTP step | always |
| Session | `__Host-` cookie, CSRF token, Origin/Host checks, idle/absolute expiry, rate limits | always |
| Admin network | `manage_credentials`, `manage_operators`, TOTP/recovery-code management, session revocation for others and audit export also require the client IP (from the trusted proxy) to be in the **admin allowlist** or an operator ZeroTier member address (static, D-54); otherwise `403 admin_network_required` (audited) | after the dark launch |
| Surface | no unauthenticated operational route; `/health` authenticated; Swagger disabled; only `/livez`, `/auth/*` and static files public | always |

### 2.9 Managing operator IP addresses (travel and network changes)

The allowlist lives in two places with one source of truth:
- `/opt/techi/allowlist/operators.txt` (git-ignored, root-owned, mounted read-only into
  `api`). Each line: `CIDR  expires=<ISO-8601 UTC|never>  label=<text>`. The api reloads it on
  change and ignores expired entries.
- The **Cloud Firewall** rules for 22 (always) and 443 (dark launch only). The operator
  updates them in Cloud Manager, behind Linode 2FA. **No Linode API token with firewall
  write access is stored on the VM**, because a compromised VM could then open its own
  firewall.

| Situation | Procedure |
|---|---|
| Home/office IP (stable) | permanent entry `expires=never`; also in the Cloud Firewall for SSH |
| Travelling (hotel, mobile network) | **preferred:** join with the operator's own ZeroTier member (laptop, phone; static IPs in the managed range, D-54). Browser traffic must reach NPM with the member address. The mechanism (split DNS for the domain to the VM's ZeroTier IP, or a managed route that does not capture the ZeroTier underlay) is designed in 3.3. That address counts as the admin network, and SSH works on the VM's ZeroTier IP. No allowlist change is needed |
| Travelling without ZeroTier | the dashboard still works for reads and routine operation (public HTTPS + TOTP after the dark launch). Sensitive admin actions wait until ZeroTier or a trusted network is available. If needed, add a **temporary** entry (`expires=` ≤ 72 h) over SSH-through-ZeroTier, or in Cloud Manager for SSH |
| Dark launch (before the gate) | 443 is not reachable from unlisted networks. Use ZeroTier (once the 3.3 travel path exists), or add a temporary Cloud Firewall entry for the current IP in Cloud Manager and remove it afterwards |
| Lost/stolen device that is a ZeroTier member | deauthorize and delete the member in the ZeroTier controller and remove its IP from the VM's `zt*` filter (over SSH from another trusted path or the Lish console), revoke all sessions, rotate the device's TOTP enrolment (§2.10) |

Every allowlist reload writes an audit event (added, removed, expired entries; never the full
file content to logs). An entry with `expires=never` for a non-home network is flagged in the
Infrastructure page. To verify in 3.2b (T-ADM-02): that traffic routed through the operator
peer to the VM's public IP reaches the edge proxy (NPM, D-53) with the peer source address
preserved (`userland-proxy: false`).

### 2.10 Recovery procedures (without weakening authentication)

Principle: **a recovery path needs a factor at least as strong as the one being replaced.** It
always runs on the host (SSH key + ZeroTier/allowlist, or the Linode console behind Linode
2FA). It is audited as CRITICAL and sends an email alert (D-43).

| Lost | Recovery | Not allowed |
|---|---|---|
| TOTP device, recovery codes available | log in with password + one recovery code (single use) → enrol a new TOTP → regenerate the codes (old codes invalidated) | — |
| TOTP device and recovery codes | on the host: `docker compose run --rm api maq-api admin reset-mfa --username <u>`. It revokes all sessions and forces TOTP enrolment at the next login, before any other action | disabling TOTP by config/env flag, email reset links, security questions, "bypass" variables |
| Password | on the host: `maq-api admin reset-password --username <u>` (prompted, never an argument); all sessions revoked; TOTP stays enrolled | email reset, a default password |
| IP allowlist lockout (new network, no ZeroTier) | Cloud Manager (Linode 2FA) → add a temporary Cloud Firewall rule for 22 → SSH → fix the allowlist → remove the rule. Or use the Linode console (Lish/Weblish) | widening 22 to `0.0.0.0/0` permanently |
| SSH key | Linode console from Cloud Manager → install a new public key → remove the old one | password SSH |
| Linode 2FA itself | Linode's scratch code (stored offline); without it, Linode Support's phone-based 2FA removal. This is outside TECHI, which is why the scratch code must be stored offline | — |
| Everything (VM unusable) | rebuild from the runbook (CLOUD_OPERATIONS §3, drill D2) with the offline KEK export and age key | — |

To verify in 3.2b: that the Linode console is available when SSH is firewalled, and whether it
is behind Cloud Manager 2FA. The Lish documentation could not be retrieved on 2026-11-14.

### 2.11 Single-worker assumption

Rate-limit buckets, lockout counters held in memory and the analysis executor all assume one
api process. `serve` refuses `--workers > 1` until these move to Postgres (T-AUTH-15).
Lockout state (`failed_logins`, `locked_until`) is in the database already (0004).

## 3. Authorization for credential management

Permissions are unchanged (`read`, `operate`, `configure`, `manage_credentials`,
`manage_operators`; one `admin` role in Phase 3). Cloud rules:

- `manage_credentials` routes need a session less than 5 minutes past a re-auth with password
  **and** TOTP.
- Rate limit: 10 credential writes per hour per session.
- No endpoint returns a secret value, ciphertext or nonce (schema test).
- Each credential action writes an audit event with actor, IP (from the trusted proxy),
  credential id, `display_hint` and `fingerprint`, never the value.
- The KEK file, DB password and session key are **infrastructure secrets**, managed only
  over SSH. No route touches them.

## 4. Cloud credential management

### 4.1 Environment variables are not secret storage

Docker env values are visible to anyone who can run `docker inspect`, appear in
`/proc/<pid>/environ` to the same UID, are inherited by every child process, and are
commonly printed by `docker compose config` and crash reporters. Therefore (D-32):

- secrets are read from files (`*_FILE` settings) mounted as Compose secrets;
- env carries only non-secret configuration;
- stored credentials are decrypted at the point of use and never written to `os.environ`
  (unchanged principle 8).

### 4.2 KEK options for headless Linux

Desktop keyrings (Secret Service over D-Bus, KWallet, macOS Keychain, Windows Credential
Manager) are **not available** in a headless container, and an unlocked file-backed keyring
would be the same as option A with extra moving parts. The Phase 3.1 keyring design (D-05)
therefore does not carry over to the cloud.

| Option | Where the KEK lives | Restart behaviour | Protects against | Does not protect against | Ops cost |
|---|---|---|---|---|---|
| **A. Host file → Compose secret** (recommended, D-31) | `/etc/techi/secrets/kek_v1` on the VM disk (0400, owner = api UID), mounted only into `api` at `/run/secrets/techi_kek` | automatic | stolen DB dumps/backups, SQL injection reading `credentials`, log leaks, other containers | root on the VM, full-disk snapshots that include the file (§4.4) | low |
| B. Operator-unlocked ("sealed") KEK | KEK wrapped by a passphrase; the operator unlocks after each restart through an authenticated route; kept only in memory | **manual unlock after every restart**; until then credential-dependent features are `credential_store_sealed` (public Binance data and paper trading continue; MT5 and AI wait) | everything A does, plus disk snapshots and an offline VM image | a live-memory attacker with root | medium (unlock after every reboot or update) |
| C. External KMS wraps the KEK (envelope) | DEK on disk wrapped by a cloud KMS key (AWS KMS, GCP KMS, HashiCorp Vault/HCP, 1Password Connect, …); the api calls the KMS at start-up | automatic if the KMS is reachable; **fails closed** if not | everything A does, plus revocable access, KMS audit logs | the VM's KMS credential lets an attacker on the VM unwrap too | medium–high; third-party dependency and account |
| D. Linode-native secret manager | — | — | — | — | **none found** (searched 2026-11-14); not available |
| E. Docker Swarm secrets | Raft-encrypted in the Swarm store | automatic | at-rest encryption of the secret store | root on the node | requires Swarm mode: rejected |
| F. KEK in env | env var | automatic | — | `docker inspect`, child processes, logs | rejected (§4.1) |

**✅ Approved (OD-5, 2026-11-14): A, the protected host-file KEK**, behind a `KekProvider`
interface so that B (sealed mode) or C (KMS) can be added later without a data migration. This
is **not** hardware-backed key protection. It protects against database-only exposure (dumps,
SQL injection, log leaks), not against root on the VM or a whole-disk snapshot (§4.4).

### 4.3 Key lifecycle (cloud)

| Stage | Rule |
|---|---|
| Generation | On the VM over SSH: `docker compose run --rm --no-deps api maq-api secrets init --out /run/techi-init/kek_v1` writes 32 random bytes (`secrets.token_bytes`) to a one-off bind mount. The operator moves it to `/etc/techi/secrets/kek_v1` (0400, owner 10001). Refused if a KEK file already exists. Never generated by a web request or automatically at start-up. |
| Ownership | The KEK belongs to the operator. The api process reads it; no other container mounts it. |
| Storage | One file per version (`kek_v1`, `kek_v2`, …). The DB stores only `key_version` per credential. **Never** in the DB, the image, Git, env, logs or DB backups. |
| Use | Read at start-up and kept in process memory (a `bytearray`, best-effort zeroing; Python cannot guarantee wiping). Missing or unreadable → store `unavailable` → credential routes `503 credential_store_unavailable` (fail closed). |
| Rotation | `maq-api secrets rotate-kek --new /run/secrets/techi_kek_v2`: decrypt each row with vN, re-encrypt with vN+1 in one transaction, verify every row, audit. Old file retained until `secrets retire-kek N`. |
| Backup | `maq-api secrets export-recovery` → passphrase-wrapped KEK (scrypt N=2^17, r=8, p=1 → AES-256-GCM). The operator stores it **offline**, in a password manager entry separate from the DB backup storage. Audited. |
| Restore / VM replacement | New VM → place the KEK file (or `import-recovery`) → restore the DB → `maq-api secrets status` verifies that every credential decrypts. |
| Container restart | Automatic (option A): the secret mount persists; no operator action. |
| Host reboot | `docker.service` is enabled at boot. A `techi.service` systemd unit (`After=docker.service network-online.target zerotier-one.service` (D-54)) runs `docker compose up -d`, and the `unless-stopped` policy is a second path. The KEK file sits on the root disk, so the bind mount exists as soon as Docker starts and the api reads it at start-up: **no operator action, no passphrase**. If the file is missing or unreadable, the store is `unavailable` (fail closed) and a CRITICAL email alert is sent. |
| Access | Host: root and the api's UID 10001 only (`/etc/techi/secrets` is `root:root 0700`, the file `10001:10001 0400`). Containers: only `api` mounts it; `proxy`, `postgres`, `migrate` and `backup` do not (T-SEC-C02). Operators: over SSH, never through the dashboard. |
| Replacement (suspected compromise) | Generate `kek_v{n+1}` → `rotate-kek` → `retire-kek n` → new `export-recovery`. **Old snapshots and old off-site dumps still pair with the old KEK**: a snapshot holds both, and the attacker may hold the old file. So also **rotate every stored credential at its source** (Binance key, AI API keys, gateway token, mail key), not only the KEK. |
| Loss | Encrypted credentials are unrecoverable by design. Connections show `credential_missing`; the operator re-enters keys. Public data and paper trading are unaffected. |
| Destruction | `retire-kek` deletes the old file after rotation; on decommissioning, delete the file and the Linode disk. |

### 4.4 Interaction with VM snapshots (OD-6 approved)

The operator approved Linode VM snapshots in addition to the encrypted off-site dumps
(OD-6). Linode's backups are file-level copies of the whole disk, so every snapshot contains
`/etc/techi/secrets/*` (KEK, DB passwords, session key, S3 and mail keys, the ZeroTier identity
`identity.secret`, D-54) **and** the Postgres data files. **Anyone who can restore a snapshot can decrypt every
stored credential.** This coupling is accepted and documented, with these controls
(CLOUD_OPERATIONS §2.3):
- Linode account: TOTP 2FA on every Cloud Manager login, the scratch code offline, no SSO
  bypass, and no unscoped or non-expiring personal access tokens.
- Exchange keys are read-only (D-10) and AI keys are budget-capped at the vendor, so the
  blast radius stays limited.
- The KEK replacement procedure (§4.3) rotates the source credentials, not only the KEK.

The off-site dumps contain no KEK and are age-encrypted with an offline private key, so they
remain the recovery path that is independent of the Linode account.

### 4.5 Failure handling (fail closed)

| Condition | Behaviour |
|---|---|
| KEK file missing / wrong size / unreadable | store `unavailable`; credential routes 503; dependent connections `credential_store_unavailable`; CRITICAL event; public Binance data and paper trading continue |
| KEK version referenced by a row not present | that credential `credential_key_missing`; connection disabled |
| Decryption or AAD failure | that credential `credential_invalid`; connection disabled; CRITICAL event; never retried with another key |
| Sealed mode not yet unlocked (only if sealed mode is adopted later; not the approved OD-5 design) | `credential_store_sealed`; banner in the UI with an unlock action (admin, TOTP) |
| Auth not configured | credential routes are not reachable (401) |

### 4.6 Pre-implementation verification of Compose secret permissions (OD-5 condition)

This runs in Phase 3.2a on local Docker **before** the credential store depends on it, and
again on the VM in 3.2b. The results are recorded in the 3.2a report (T-SEC-C02).

```bash
# Throwaway directory; test data only, never a real KEK.
mkdir -p /tmp/techi-secret-test && cd /tmp/techi-secret-test
head -c 32 /dev/urandom > kek_test && sudo chown 10001:10001 kek_test && sudo chmod 0400 kek_test
cat > compose.yaml <<'YAML'
services:
  owner:   { image: busybox, user: "10001:10001", command: ["sh","-c","stat -c '%u:%g %a' /run/secrets/kek && wc -c < /run/secrets/kek"], secrets: [kek] }
  other:   { image: busybox, user: "10002:10002", command: ["sh","-c","cat /run/secrets/kek >/dev/null && echo READABLE || echo DENIED"], secrets: [kek] }
  nomount: { image: busybox, command: ["sh","-c","ls /run/secrets 2>&1 || true"] }
  longsyntax: { image: busybox, user: "10001:10001", command: ["sh","-c","stat -c '%u:%g %a' /run/secrets/kek"],
                secrets: [{ source: kek, uid: "10003", gid: "10003", mode: 0440 }] }
secrets: { kek: { file: ./kek_test } }
YAML
docker compose up --abort-on-container-exit; docker compose down
```

Expected for the design to hold: `owner` sees `10001:10001 400` and 32 bytes; `other` prints
`DENIED`; `nomount` has no `/run/secrets/kek`. `longsyntax` shows whether `uid/gid/mode` are
honoured outside Swarm; the design must not depend on that result. If `other` can read the
file, the design changes before implementation: for example, the api reads the KEK from a
root-owned bind mount and drops privileges, or the operator reviews sealed mode. Record the
Docker Engine and Compose versions.

## 5. Audit

Unchanged (`config_audit_events`, hash-chained, append-only, `maq-api audit verify-config`).
Cloud additions: login/TOTP/session events carry the client IP from the trusted proxy;
deploys, migrations and restores write an audit event through the `migrate` command
(`actor = system:deploy`, image digest, from/to revision); backup success/failure is recorded
as a system event. Audit exports are redacted again on the way out.

## 6. Security review checklist for Phase 3.2 exit

- [ ] B1–B6 closed, with tests in CLOUD_TEST_MATRIX passing against the deployed instance.
- [ ] External scan from outside the VM: only 80/443/22(restricted) answer (no tunnel port with ZeroTier, D-54)
      (T-NET-01).
- [ ] `docker inspect` of every container shows no secret value in `Env` (T-SEC-C01).
- [ ] TLS configuration checked: TLS 1.2+ only, HSTS present (T-WEB-05).
- [ ] No secret in Git history, images or logs (secret scan + image file scan).
- [ ] Restore drill #1 passed (CLOUD_OPERATIONS §3).
- [ ] Admin network enforced for sensitive actions; ZeroTier travel path tested (D-54); recovery
      procedures (§2.10) rehearsed on staging (T-ADM-01..05).
- [ ] Compose secret permission results recorded (§4.6, T-SEC-C02).
- [ ] Operator reviewed this list and approved opening 443.
