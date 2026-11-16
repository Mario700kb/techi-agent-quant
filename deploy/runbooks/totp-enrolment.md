# Runbook: first TOTP enrolment in the cloud (R5-D P1-3)

**Status: the host enrolment command is PREPARED, NOT ACTIVATED.** `maq-api admin enrol-totp`
exits 3 (BLOCKED) while `HOST_TOTP_ENROLMENT_ACTIVATED = False`
(`packages/maq-api/src/maq_api/security/admin_cli.py`). Activation needs the operator's
approval of an ADR-0015 amendment and a reviewed one-line change; until then **no admin can
complete enrolment on the VM**, which is the intended fail-closed state. Phase 3.2b approval
is needed in any case. `BROKER_WRITES_LOCKED: Final = True`; nothing here touches a broker.

## 1. Why web enrolment is not used in the cloud

Web enrolment is accepted only from loopback or `MAQ_API_ADMIN_NETWORKS`, and both are client
*addresses*. Behind Nginx Proxy Manager the address the api sees is derived from forwarded
headers. The read-only NPM audit of 2026-11-16 (B-NPM-1; not re-verified in R5-D, NPM is out
of scope) recorded that NPM accepts `X-Real-IP` from the RFC 1918 ranges and from 276 CDN
ranges. A client that reaches NPM from such a range can therefore choose the address the api
sees. The R5-D edge rehearsal reproduces that with an emulation (not with NPM itself).

Consequences, all in this tree:

- Behind the proxy, a loopback address never counts as the admin network
  (`AuthService(loopback_is_local=False)`): a forwarded `127.0.0.1` can no longer open an
  enrolment session (`test_host_enrolment.py::TestForwardedLoopback`).
- `TECHI_ADMIN_NETWORKS` stays **empty** in the cloud. The preflight warns otherwise.
- The earlier SSH-tunnel procedure (R5-B) is **withdrawn**: its admin /32 is a Docker bridge
  address inside 172.16/12, exactly the kind of range NPM trusts for `X-Real-IP`.

## 2. The host flow (after activation)

The channel is the host itself: whoever runs it already controls Docker and the secrets. No
client address, forwarded header or web session is involved.

```bash
C="docker compose --env-file /opt/techi/techi.env -f compose.yaml -f compose.linode.yaml"
# api not running yet (it refuses to start without an admin, D-42):
$C run --rm --no-deps api admin create --username <name>       # 24 h enrolment window
$C run --rm --no-deps -it api admin enrol-totp --username <name>
#   Password of <name>:            (checked with the normal lockout and failure accounting)
#   otpauth://totp/...  secret: …  (shown once; add it to the authenticator, clear the terminal)
#   Current 6-digit code:          (claimed once; a replay is refused)
#   recovery codes …               (store offline)
```

`-it` is required: the command refuses a non-interactive terminal. Once `api` runs, use
`$C exec -it api maq-api admin …` instead of `run` (its fixed `ingress` address is taken).

What it guarantees (tests: `packages/maq-api/tests/test_host_enrolment.py`): wrong password
→ counted, audited, lockout applies, nothing stored; unknown user → the same answer; wrong
code → not enrolled, counted; already enrolled / window closed / locked → refused; success →
TOTP enabled, recovery codes issued, **every session of the operator revoked**, audit events
with `"channel": "host_cli"`.

## 3. Still open

- ADR-0015 amendment (host enrolment channel) and the approval to flip the constant.
- NPM: restricting `set_real_ip_from` / `X-Real-IP` trust is NPM work (separate approval);
  until then per-IP rate limits behind NPM can be evaded from trusted ranges (the global
  failure delay A-4 and the per-account lockout still apply).
- Reset paths (`admin reset-mfa`, `reset-password`) are unchanged and host-only.
