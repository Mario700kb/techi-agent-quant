# Passkey sign-in (WebAuthn): design

Status: **APPROVED (OD-36 A, 2026-11-30) and IMPLEMENTED on `techi/development`; NOT deployed.** Production needs a
separate operator approval (release candidate A7 RC7, see RELEASE_STATUS §6e). Sections 8–9 record what was built
where it differs from the proposal.

## 1. Why now

- The operator moved dashboard access behind NPM on 2026-11-30: `https://quant.techi.com.al`, Let's Encrypt
  certificate `*.techi.com.al` (verified from the Mac and the host 2026-11-30; NPM `<npm-proxy-ip>` is a trusted proxy,
  `MAQ_API_PUBLIC_ORIGIN=https://quant.techi.com.al`).
- WebAuthn needs a registrable domain and a trusted TLS certificate. The IP edge `https://<vm-ip>:8443` (Caddy
  local CA, IP SAN) can never host passkeys, but the NPM host can.
- A passkey cannot be phished, holds no shared secret on the server, and needs no TOTP code. Today a typo in
  the password counts towards the lockout (10 failures since 973fe1e).

## 2. Scope

| Item | Design |
|---|---|
| Relying party | RP ID `quant.techi.com.al` (the exact host, not `techi.com.al`, so other subdomains cannot use the credentials); origin `https://quant.techi.com.al` only, read from `MAQ_API_PUBLIC_ORIGIN`. If it is unset, passkeys are off. |
| Credential | Discoverable (resident) key, `userVerification: required` (biometric or device PIN), `attestation: none`, algorithms ES256 (-7) and RS256 (-257, Windows Hello). |
| What it replaces | A passkey assertion with user verification is a **full sign-in** (both factors in one: possession + biometric/PIN). Password + TOTP stays as the fallback, and recovery codes stay. |
| Where it is offered | Only when the page runs on the RP origin and the browser supports `PublicKeyCredential`. On the IP edge the login page shows password + TOTP as today. |
| Count | At most 5 passkeys per operator, each with a label (e.g. "iPhone", "MacBook"). |

## 3. Flows

**Registration** (signed in, Settings → Security):
1. `POST /auth/passkeys/register/options` needs a full session **and a fresh password + TOTP** (the 5-minute reauth
   window does not count), the same rule as other credential changes.
2. The server returns a single-use challenge (32 random bytes, expires after 2 minutes, bound to the session).
   Challenges are kept in process memory; `serve` already refuses `--workers > 1`.
3. `POST /auth/passkeys/register/verify` checks origin, RP ID hash, challenge, user verification and the algorithm,
   then stores the credential.
4. The audit chain records `auth.passkey_registered` (label, AAGUID, no key material).

**Sign-in** (public):
1. `POST /auth/passkey/options` returns a challenge (no username: discoverable credentials, so the endpoint never
   reveals whether a user exists). It is rate-limited by the existing per-IP limiter.
2. `POST /auth/passkey/verify` looks the credential id up and checks origin, RP ID hash, challenge (single use), user
   verification, the signature and the sign counter. It issues the session through the existing `_issue`
   (`mfa=True`, method `passkey`). The token rotates as at every sign-in.
3. Lockout: a failed assertion for a known credential counts as a failure of its operator (`_fail`, the same
   10-failure threshold and growing lock). An unknown credential id counts only in the per-IP limiter. A locked
   operator gets the same generic `invalid_credentials`.
4. A sign counter that goes backwards (when the authenticator reports one) refuses the sign-in and records
   `auth.passkey_clone_suspected` (critical). Synced passkeys report 0, which is accepted.

**Removal and host-side recovery:**
- `DELETE /auth/passkeys/{id}` needs fresh password + TOTP and records `auth.passkey_revoked`.
- `maq-api admin revoke-passkeys --username NAME` (host only) revokes all passkeys of an operator.
- `admin reset-mfa` also revokes every passkey (a lost or compromised device). `admin reset-password` does not.
- A revoked row stays (soft delete, `revoked_at`) so the audit history keeps its target.

## 4. Data

New table `operator_passkeys`:

| Column | Note |
|---|---|
| `id` | uuid hex |
| `operator_id` | FK `operators.id` |
| `credential_id` | bytes, unique |
| `public_key` | COSE key bytes (public, not a secret: no KEK needed) |
| `sign_count` | int |
| `aaguid`, `transports`, `label` | descriptive |
| `created_at`, `last_used_at`, `revoked_at` | timestamps |

- Because the public key needs no KEK, passkey sign-in keeps working when the KEK is unavailable, unlike TOTP.
- Migration: one new revision chained on the production head `0017_scheduler_context`. The v03.5.1 line's
  `0018_strategy_promotion` is re-chained after it at integration (`down_revision` only), as was done for v03.5.0.
  The downgrade refuses while rows exist unless `MAQ_ALLOW_DROP_OPERATOR_PASSKEYS=<count>`.

## 5. Changes to invariants

- `PUBLIC_ROUTES` grows from 4 to 6 (`POST /auth/passkey/options`, `POST /auth/passkey/verify`). This needs the
  ADR-0015 amendment and an update of the route-count tests and CLAUDE.md, which said "the public route list stays
  exactly four". Done with OD-36 A: CLAUDE.md now says the public list stays exactly six (four + the two passkey
  sign-in routes).
- "TOTP is mandatory" becomes "every full session needs two factors: password + TOTP, password + recovery code, or a
  user-verified passkey". There is still no bypass flag.
- New dependency: `webauthn` (Duo Labs py_webauthn), in `packages/maq-api` only. It needs the usual dependency review
  (age, advisories, licence, pinned in `uv.lock`). The dashboard uses the browser API directly (no npm dependency).

## 6. Tests (synthetic only)

- A software authenticator in the tests (an EC P-256 key; it builds `authenticatorData`, `clientDataJSON` and the
  signature). It never uses a real device.
- Cases: registration needs a fresh reauth; wrong origin, wrong RP ID, reused or expired challenge, missing user
  verification, bad signature and an unknown credential are each refused; a counter regression is refused and
  audited; failures count towards the lockout and a locked operator is refused; a revoked passkey is refused;
  `reset-mfa` revokes all; at most 5 per operator; the public route list is exactly the 6 named; the IP edge never
  offers a passkey.
- PostgreSQL round trip of the migration (`test_migrations_roundtrip.py`).

## 7. Release

- An API image plus the migration: a fresh verified backup, the `migrate` one-shot, then the API, with post-checks
  and a 5-minute observation. A rollback to the previous image keeps working: older code ignores the new table.
- Before activation the operator registers a passkey and confirms that password + TOTP still works (fallback).

## 8. As implemented (differences from the proposal)

- **No new dependency.** `maq_api.security.webauthn` verifies with `cryptography` (already a dependency) and a strict
  CBOR reader for the WebAuthn subset (definite lengths; integers, byte/text strings, arrays, maps, true/false/null;
  depth and size limits; tags, floats and indefinite lengths refused). Attestation trust is "none": a statement an
  authenticator sends anyway is ignored, and the key always comes from the authenticator data. Algorithms: ES256,
  EdDSA (Ed25519) and RS256 with at least 2048 bits.
- **Origin and RP ID** are derived from `MAQ_API_PUBLIC_ORIGIN` (production: `https://quant.techi.com.al` →
  RP ID `quant.techi.com.al`). An http origin or an IP address disables passkeys. `MAQ_API_PASSKEYS=0` turns them off
  without a rebuild. The IP edge `https://<vm-ip>:8443` keeps password + TOTP unchanged.
- **Challenges:** 32 random bytes, 2 minutes, single use (removed on first use whatever the outcome), held in
  process memory (bounded to 256). A sign-in challenge is bound to the browser by the cookie
  `__Host-techi_passkey` (HttpOnly, Secure, SameSite=Strict, Path=/, 2 minutes); a registration challenge to the
  session. `GET /auth/status` names the passkey origin (`passkey_origin`).
- **Lockout (safe recovery).** Failed assertions count towards the 10-failure lockout like any failure. A valid,
  user-verified passkey still signs in while the lockout runs and ends it: the lockout guards the guessable factors
  (password, TOTP, recovery code), and a passkey cannot be guessed. Wrong passwords typed by anyone at the login page
  can therefore no longer shut the operator out (A0 M-28). The password path stays locked until then.
- **Counters:** a device-bound key must report a growing counter (otherwise refused and audited
  `auth.passkey_clone_suspected`, critical); synced passkeys report 0 and are accepted. The counter is advanced with a
  conditional UPDATE, so two concurrent uses of one assertion cannot both succeed.
- **User handle:** the operator id (no personal data); an assertion must return it and it must name the credential's
  owner.
- **Routes:** public `POST /auth/passkey/options`, `POST /auth/passkey/verify`; signed in `GET /auth/passkeys`,
  `POST /auth/passkeys/register/options` (fresh password + TOTP), `POST /auth/passkeys/register`,
  `PUT /auth/passkeys/{id}` (rename), `POST /auth/passkeys/{id}/revoke` (fresh password + TOTP). Every non-GET keeps
  the Origin check, and the signed-in ones the CSRF token. The public route list is exactly six.
- **Host commands:** `maq-api admin unlock --username NAME` (ends a lockout, audited) and
  `maq-api admin revoke-passkeys --username NAME` (audited critical). `reset-mfa` also revokes every passkey.
- **Database:** migration `0017a_operator_passkeys` on the production head 0017 (the dev line re-chains
  `0018_strategy_promotion` after it). Trigger `operator_passkeys_guard` refuses DELETE, changes of id / operator /
  credential id / public key / algorithm / AAGUID / created_at, and un-revoking, for every writer.
  `techi-dbroles apply` gives `techi_app` no DELETE and UPDATE only on label, sign_count, backed_up, last_used_at and
  revoked_at; `verify` probes both.
- **UI:** the login page shows "Sign in with a passkey" only on the passkey origin in a browser with WebAuthn;
  Settings → Security lists passkeys (name, synced or device-bound, added, last used), adds (name + fresh password and
  code, then the device prompt in the same click), renames and removes them. Responsive on phone and desktop.

## 9. Tests

`packages/maq-api/tests/test_passkeys.py` (40 cases, synthetic authenticator: ES256 synced, ES256 device-bound,
Ed25519, RS256 2048, RS256 1024 refused): registration, rename, sign-in; fresh reauth; unauthorized enrolment (no
session, another session's challenge, no CSRF); wrong origin (also the IP edge), wrong RP ID, missing UP / UV, wrong
challenge, wrong ceremony type, tampered signature, foreign user handle; replay and missing challenge cookie; expired
challenges; counters; unknown, revoked and disabled credentials; the 5-passkey limit; lockout recovery; host
commands; CBOR hardening. `test_migrations_roundtrip.py` (0017a guard and downgrade refusal), `test_dbroles.py`,
`test_db_pool.py` (no nested checkout on `/auth/passkeys`), dashboard `passkeys.test.tsx`.
