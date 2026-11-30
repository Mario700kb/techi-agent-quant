# Runbook: first deployment, dry run first (R5-B6)

**Requires the Phase 3.2b approval.** Until then, only the steps marked *(local)* may be run,
and only on a workstation. `BROKER_WRITES_LOCKED: Final = True`; paid analysis stays off
(`MAQ_API_ENABLE_PAID_ANALYSIS=0` in the overlay).

## 0. Gate (all must be true; record evidence)

- [ ] 3.2b approval recorded (DECISIONS); VM resized to Shared 4 GB (preflight `host`).
- [ ] PostgreSQL 18.7 digest verified and pinned (B-OP-2), Grype report reviewed.
- [ ] api image built by CI from the release commit; `release-artifact` and `Security` green.
- [ ] `age` approved and installed (D-06) and the recipients file in place, or backups are
      explicitly accepted as not running yet (then **no real data** may be stored).
- [ ] NPM work approved separately: attach NPM to `techi_ingress` at `TECHI_EDGE_PROXY_IP`,
      proxy host for `TECHI_DOMAIN` (D-53 table), default site 444.

## 1. Render and check without starting anything *(local or VM)*

```bash
cd /opt/techi
deploy/bin/techi-preflight --env-file techi.env --project-dir /opt/techi --compose
docker compose --env-file techi.env -f compose.yaml -f compose.linode.yaml config --quiet
docker compose --env-file techi.env -f compose.yaml -f compose.linode.yaml config --format json \
  | python3 -c 'import json,sys; s=json.load(sys.stdin)["services"]; print(sorted(s), [n for n,v in s.items() if v.get("ports")])'
# expected: ['api', 'migrate', 'postgres'] []
```

## 2. Images

```bash
python3 tools/release/release.py verify --manifest releases/<commit>/<name>.manifest.json \
  --allowed-signers /etc/techi/release_signers --identity <operator> --load
# put the printed sha256:<image id> into TECHI_API_IMAGE; repeat for the backup image
```

## 3. Database and the first admin (no traffic yet)

```bash
C="docker compose --env-file techi.env -f compose.yaml -f compose.linode.yaml"
$C up -d postgres && $C run --rm migrate                 # -> revision: 0004a (head 0004a)
$C run --rm --no-deps api admin create --username <name> # prompts; opens the 24 h window
$C run --rm --no-deps migrate ready --no-auth --require-postgres   # database + schema ok
```

## 4. Start, then verify

```bash
systemctl start techi          # runs the preflight, then `up -d --wait --no-build --pull never`
$C ps                          # postgres healthy, migrate exited 0, api healthy
$C exec -T api maq-api ready --json
deploy/bin/techi-healthcheck --skip backup
```

TOTP enrolment: runbooks/totp-enrolment.md (host command; BLOCKED until activated). Only after enrolment and the
CLOUD_SECURITY §2.1 gate may the Cloud Firewall admit anything beyond the operator allowlist.

## 5. Abort

`systemctl stop techi` (or `$C stop`). Nothing is deleted: volumes stay. Rollback:
runbooks/rollback.md.

## On-prem migration to centralized Nginx Proxy Manager

> **Status: PLANNING ONLY (AQ #12, A2-NPM).** Nothing in this section is approved or active. The overlays
> `compose.onprem.npm.yaml` and `compose.onprem.npm-cutover.yaml`, `deploy/config/npm-*` and
> `deploy/host/techi-external-api-firewall*` are inactive templates. No installed file, unit, timer or Compose
> invocation references them. G0 and the A2 P0 gate are not waived.
>
> **NOT VERIFIED:** the provisional NPM source address (operator-supplied; must be proven by the SYN check below);
> that the NPM-to-API path is a trusted private segment; the NPM certificate chain and DNS-01 renewal; NPM module
> support for the template (`more_clear_headers`); NPM's independent backup of its database, proxy configuration
> and certificates; custody of the Caddy internal CA keys and a scratch restore of the trust anchor.

### Operator gates

| Gate | Scope | Requires | Pass criteria |
|---|---|---|---|
| N-1 Staging | Install the source firewall, publish the API on the edge address, keep Caddy live | G0, A2 P0 status per governance, verified NPM peer, written staging approval | SYN source equals the env NPM peer; second source blocked; HTTPS through NPM; real client IP; forged headers ignored; read-only `livez` via NPM; Caddy login unchanged |
| N-2 Cutover | Apply the cutover overlay, move the write origin, publish DNS or client update | N-1 PASS, Caddy CA custody recorded, NPM backup evidence, fresh verified PostgreSQL dump, rollback rehearsal, written cutover approval | Login, TOTP, CSRF, reauth, authenticated API, SSE longer than 120 s, timeouts, health, trading locks unchanged |
| N-3 Observation | 24 hours with Caddy stopped from ordinary starts but retained | N-2 PASS | No auth, SSE, proxy or health failures; rollback path still verified with the Caddy trust root |
| N-4 Caddy removal | Remove only the Caddy service container | N-3 PASS and separate written removal approval | Image, mounted state, archived configuration and CA custody retained for the rollback window |

The centralized NPM is on a separate host. The local trial instance was removed.
Leave Caddy listening on the existing LAN endpoint. Its container policy, image,
public trust anchor and protected recovery material remain available for rollback.
Caddy currently terminates HTTPS, restricts sources, replaces forwarded headers,
filters logs, applies HSTS, limits request bodies and timeouts, and probes its
own liveness. TECHI's dashboard uses SSE. Preserve WebSocket upgrade support
with an isolated fixture as the application has no WebSocket route in this release.

### Prepare the central proxy and transport

The target public origin is `https://${TECHI_NPM_DASHBOARD_HOST}` (the approved dashboard hostname, kept out of Git). The hostname may resolve
privately while NPM obtains a certificate via DNS-01. Verify the central NPM
version and generated configuration, the certificate chain and renewal, and
authorized and denied clients on an isolated upstream before production staging.
Use the existing authorized client and probe CIDRs in the TECHI host policy.
Confirm the backend private transport is approved for session traffic before
cutover. For a shared or untrusted segment, use an authenticated encrypted
private link and record its TCP peer instead. API HTTP is the inner protocol. The TCP peer at
TECHI must be the exact approved NPM or dedicated tunnel address. A shared NAT
exit or an address that random clients can use cannot identify NPM. PostgreSQL,
MT5 and both management interfaces keep their current isolation.

In the central NPM UI set the exact hostname, HTTP upstream to the private API
host and its port, and the DNS-01 certificate. Leave generated HSTS, caching
and automatic WebSocket/custom location handling off when using
`npm-proxy-host.conf.template`. Replace each placeholder, add only approved
client and probe CIDRs, and install the credential-free log format via the
instance's supported HTTP include. The site access log excludes credentials
and query data. No default forwarding route may take precedence. The template
sets the outgoing Host and scheme, replaces client-supplied forwarding data,
and sets source restrictions, HSTS, the body limit, timeouts, SSE and WebSocket
behavior. Test timeout semantics and module compatibility on the central
instance before acceptance. Nginx timers can differ from Caddy connection deadlines.
[Official NPM configuration](https://nginxproxymanager.com/advanced-config/).
[Let's Encrypt DNS-01](https://letsencrypt.org/docs/challenge-types/).

### Approved staging and rollback

The external NPM peer, route and release approval are required before production
staging. Record the current installed Compose arguments in the Bash array
`base`, including the existing overlay order. Create a root-owned private
`/etc/techi/external-npm.env` containing the existing `TECHI_EDGE_IP`, the exact
verified `TECHI_EXTERNAL_NPM_SOURCE_IP`, and `TECHI_NPM_DASHBOARD_HOST`.
Use the verified running Caddy container address as `TECHI_CADDY_TRUSTED_IP`.
Verify the Docker forwarding path uses DOCKER-USER and direct container-IP
routing is disabled. Place the approved overlay files in the installed
checkout and verify the exact API image remains selected. There is no permit to
publish another service or to change DNS in staging.

The new systemd unit installs a fail-closed source chain before publishing the
API. It is required at Docker boot so a firewall failure cannot leave the API
listener unrestricted. Its live rules persist when the unit stops and are
removed explicitly after unpublishing the API. Keep the Caddy firewall and its
allowlist intact. Run the following only after gate N-1 approval.

```bash
set -euo pipefail
sudo install -m 0755 "$CANDIDATE_ROOT/deploy/host/techi-external-api-firewall" /opt/techi/deploy/host/
sudo install -m 0644 "$CANDIDATE_ROOT/deploy/host/techi-external-api-firewall.service" /etc/systemd/system/
sudo iptables -C FORWARD -j DOCKER-USER
sudo systemctl daemon-reload
sudo systemctl enable --now techi-external-api-firewall.service
sudo /opt/techi/deploy/host/techi-external-api-firewall status /etc/techi/external-npm.env
stage=("${base[@]}" --env-file /etc/techi/external-npm.env -f "$NPM_STAGE_OVERLAY")
"${stage[@]}" config --quiet
"${stage[@]}" up -d --no-deps --no-build --pull never --wait api
```

Verify Caddy HTTPS and authentication are still available. From the authorized
central NPM check direct backend health and HTTPS through the configured proxy,
using the actual certificate or `curl --resolve` against NPM before changing
DNS. While triggering the request from central NPM, confirm the source address
of an inbound SYN on TECHI with `sudo tcpdump -ni "$INGRESS_IFACE" -c 1
'tcp dst port 8000 and tcp[tcpflags] & tcp-syn != 0'`. This check records only
connection headers. If the source differs, unpublish the API while confirming
the dedicated peer. From a second source verify that direct API access is
blocked. Verify the real client IP through NPM and header forgery rejection. The
installed API has one write origin. Through staging, only the old Caddy origin
can authenticate; verify external HTTPS and read-only liveness through NPM at
this step. Prove the full authentication and TOTP flow in rehearsal and repeat
the relevant acceptance probes after cutover. Never relax CSRF to add a second
write origin.

### Cutover and Caddy retirement (explicit operator approval)

Once gate N-1 passes, obtain separate written cutover approval (gate N-2). Keep the original Compose files, Caddy, and its keys in place while
changing the write origin. A session bound to the original hostname requires
sign-in again. Validate the production TLS chain, login, TOTP, CSRF, authenticated
API, SSE, timeouts, health, and trading locks before retiring Caddy. Publish the
approved DNS or client update through its existing authority after verification.

```bash
cutover=("${stage[@]}" -f "$NPM_CUTOVER_OVERLAY")
"${cutover[@]}" config --quiet
"${cutover[@]}" up -d --no-deps --no-build --pull never --wait api
```

#### Caddy removal (gate N-4 only, after the 24-hour observation N-3)

```bash
# Only with separate written approval after N-3 PASS. Retain the image, state and CA custody.
"${base[@]}" stop proxy
"${base[@]}" rm --force proxy
```

The cutover overlay profiles Caddy out of ordinary starts. Retain its image,
mounted state, verified external CA custody and archived configuration independent
of nightly expiration. If migration fails after either stage, restore the old
DNS and monitoring targets and roll back the API before removing API firewall
rules. If Caddy was retired, start the preserved service explicitly.

```bash
"${base[@]}" up -d --no-deps --no-build --pull never --wait api
"${base[@]}" up -d --no-deps --no-build --pull never --wait proxy
sudo ss -H -ltn 'sport = :8000'
# Once the API host publication is absent, remove only its firewall unit and rules.
sudo systemctl disable --now techi-external-api-firewall.service
sudo /opt/techi/deploy/host/techi-external-api-firewall remove /etc/techi/external-npm.env
curl --fail --silent --show-error --cacert "$CADDY_PUBLIC_TRUST_ROOT" "$CADDY_PREVIOUS_ORIGIN/api/v1/livez"
```
