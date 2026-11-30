# Passkey sign-in (WebAuthn): design

Status: **PROPOSED, not implemented** (2026-11-30). Needs operator decision [OD-36](DECISIONS.md#od-36) and the
ADR-0015 amendment "Passkeys". Nothing here changes production.

## 1. Why now

- The operator moved dashboard access behind NPM on 2026-11-30: `https://quant.techi.com.al`, Let's Encrypt
  certificate `*.techi.com.al` (verified from the Mac and the host 2026-11-30; NPM `10.5.50.79` is a trusted proxy,
  `MAQ_API_PUBLIC_ORIGIN=https://quant.techi.com.al`).
- WebAuthn needs a registrable domain and a trusted TLS certificate. The IP edge `https://10.5.50.215:8443` (Caddy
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
  ADR-0015 amendment and an update of the route-count tests and CLAUDE.md ("the public route list stays exactly four").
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
