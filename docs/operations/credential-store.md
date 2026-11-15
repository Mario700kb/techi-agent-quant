# Credential store and operator access — runbook (Phase 3.2a)

Audience: the operator on the host. Design: [ADR-0015](../adr/0015-local-security-foundation.md)
§1–3, §9–10; [CLOUD_SECURITY](../phase-3/CLOUD_SECURITY.md) §2, §4. Every command here runs **on
the host** (or `docker compose run --rm api …`), never from the dashboard.

## 1. What the store holds in 3.2a

- Only operators' **TOTP secrets** (AES-256-GCM, AAD-bound to the row). No user credential
  (AI, Binance, gateway) is stored and no credential route exists until 3.3.
- Recovery codes are Argon2id hashes (no KEK needed). Passwords are Argon2id hashes.
- The master key (KEK) is a 32-byte file, `MAQ_API_KEK_FILE`, named `…_v<N>` (`kek_v1`).

## 2. First-time bootstrap (order is enforced)

```bash
maq-api secrets init --out ~/.techi/secrets/kek_v1     # 32 random bytes, mode 0400; never overwrites
export MAQ_API_KEK_FILE=~/.techi/secrets/kek_v1
maq-api secrets export-recovery --out /media/offline/techi-kek-v1.recovery.json   # passphrase >= 16 chars
maq-api db upgrade
maq-api admin create --username <name>                  # password prompted twice (>= 12 chars)
```

Then, **within 24 hours and from this host (loopback) or the admin network**
(`MAQ_API_ADMIN_NETWORKS`), sign in to the dashboard. An operator without TOTP gets an
enrolment-only session: *Set up an authenticator* shows the secret **once**; confirm a code; the
ten recovery codes are shown **once**. Store them offline.

`admin create` refuses while the store is unavailable (the admin could never enrol).

## 3. Fail-closed behaviour

| Situation | What happens | What to do |
|---|---|---|
| KEK file missing / wrong size / mode allows group or others / symlink / bad name | store `unavailable`; TOTP sign-in refused (503); enrolment refused; CRITICAL banner | restore the file (`import-recovery`) with mode 0400, restart, `secrets status` |
| A row's key version is not present | that row `credential_key_missing` | restore the older `…_v<N>` file next to the current one |
| AAD / tag failure | `credential_invalid`, never retried with another key, CRITICAL audit | treat as tampering; investigate the DB |
| KEK lost for good | TOTP secrets are unrecoverable | sign in with a recovery code, then host `admin reset-mfa`, re-enrol |
| All recovery codes used and KEK unavailable | no dashboard sign-in | host `admin reset-mfa --username <name>` (revokes sessions, 24 h enrolment window) |

There is no bypass flag, environment variable or e-mail reset.

## 4. Rotation and retirement

```bash
maq-api secrets init --rotation --out ~/.techi/secrets/kek_v2
maq-api secrets rotate-kek --new ~/.techi/secrets/kek_v2   # one transaction; verified; rolls back on any failure
export MAQ_API_KEK_FILE=~/.techi/secrets/kek_v2            # restart the api
maq-api secrets status                                     # every row decrypts with v2
maq-api secrets export-recovery --out /media/offline/techi-kek-v2.recovery.json
maq-api secrets retire-kek 1 [--delete]                    # refused while any row uses v1
```

- Keep `kek_v2` **in the same directory** as `kek_v1`: older versions are found as siblings
  of the current file.
- Between the `rotate-kek` commit and the api restart, the running api still holds the v1
  keyring. It cannot decrypt the re-encrypted rows, so TOTP sign-in answers 503 until the
  restart (recovery codes still work). Restart straight away.
- **There is no "point back to v1" rollback after a committed rotation.** The api loads the
  named version and *older* siblings only, never newer ones, so `MAQ_API_KEK_FILE=…_v1` cannot
  read v2 rows. Keep v2. A real rollback is a restore of the pre-rotation database backup
  together with v1.

After a suspected compromise also rotate every credential at its source (CLOUD_SECURITY §4.3).

## 5. Operator administration (host only, audited CRITICAL where noted)

```bash
maq-api admin list
maq-api admin reset-mfa --username <name>        # CRITICAL; revokes all sessions
maq-api admin reset-password --username <name>   # CRITICAL; revokes all sessions
```

Lockout: 5 failures → 15 min, doubling per repeat to 24 h (silent: the same generic error).
Per-IP: 10 attempts/min and 50/hour → 429. Wait, or reset the password on the host.

## 6. Recovery and restore

New host or lost key file: `maq-api secrets import-recovery --in <file> --out <dir>/kek_v<N>`
(the file must be named for the version it holds), set `MAQ_API_KEK_FILE`, then
`maq-api secrets status`. A database restore needs the KEK version its rows reference.

## 7. Known limitations (documented, accepted in ADR-0015)

- Python cannot guarantee that key material is wiped from memory (best-effort zeroing).
- The file KEK does not protect against root on the host (OD-5).
- On Windows the POSIX mode check cannot run (warning only); `serve --behind-proxy` refuses there.
- TOTP uses SHA-1 (RFC 6238 default) for authenticator compatibility.
- Safari's handling of `Secure`/`__Host-` cookies on `http://localhost` is unverified; Chrome
  and Firefox treat loopback as a secure context.
