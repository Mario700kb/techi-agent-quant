#!/usr/bin/env bash
# R5-B1/B2/B3/B9: the CLOUD overlay (compose.yaml + compose.linode.yaml) behind an NPM-like edge.
#
#   TECHI_POSTGRES_IMAGE=postgres:18.6-bookworm@sha256:... [TECHI_API_IMAGE=<image id>] \
#     tools/ci/edge-rehearsal.sh
#
# Throw-away project `techi-edge`, synthetic secrets, everything removed at the end. Never real
# data; PostgreSQL 18.6 only as the CI-only image (D-48). The edge is an EMULATION of Nginx
# Proxy Manager (tests/edge/Caddyfile.npm-emulation: X-Forwarded-For APPENDED, X-Real-IP set)
# on the pinned Caddy image, because the NPM image itself is not D-06 approved.
#
# Checks, through the EMULATED edge (not NPM itself), with spoofed headers:
#   1. no service publishes a port; Caddy (`proxy`) is not started; api runs --behind-proxy on
#      PostgreSQL with MAQ_API_REQUIRE_POSTGRES=1 and JSON logs; `maq-api ready` is ready;
#   2. a non-admin client that spoofs the admin's address in X-Forwarded-For and X-Real-IP is
#      still identified by its real address (enrolment refused, access log client = real IP);
#   3. an untrusted peer on the ingress network sending X-Forwarded-For directly is ignored;
#   4. the admin client enrols TOTP through the edge (H-1 path), gets a session, and SSE ticks
#      arrive incrementally (not buffered); the emulator's HSTS header passes through (a check
#      of the emulator, not of the app or NPM); a 2 MB body is refused (413 or reset); an
#      unknown Host is refused;
#   5. the client network cannot reach the api or postgres directly; postgres is on the
#      internal backend network only;
#   6. (R5-D P1-3) through the listener that trusts X-Real-IP like NPM (B-NPM-1): a forwarded
#      127.0.0.1 is NOT treated as loopback (enrolment refused), while a forwarded admin-network
#      address IS accepted, i.e. the risk is reproduced: this is why the cloud keeps
#      TECHI_ADMIN_NETWORKS empty and enrols on the host. Emulation only, not NPM itself.
set -euo pipefail

: "${TECHI_POSTGRES_IMAGE:?set TECHI_POSTGRES_IMAGE to a digest-pinned postgres image}"
case "$TECHI_POSTGRES_IMAGE" in *@sha256:*) ;; *) echo "image must be digest-pinned" >&2; exit 2 ;; esac
repo="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
project="techi-edge"
linux=0; [ "$(uname -s)" = "Linux" ] && linux=1
export TECHI_SECRETS_DIR="$work/secrets" TECHI_BACKUP_DIR="$work/staging" TECHI_POSTGRES_IMAGE
export TECHI_DOMAIN=techi.test TECHI_INGRESS_SUBNET=172.31.250.0/24
export TECHI_API_INGRESS_IP=172.31.250.3 TECHI_EDGE_PROXY_IP=172.31.250.10
export TECHI_ADMIN_NETWORKS=172.31.251.50/32        # the admin client below, never the ingress
export TECHI_BACKUP_IMAGE="techi-backup@sha256:$(printf '0%.0s' $(seq 64))"   # not started
ADMIN_IP=172.31.251.50 SPOOFER_IP=172.31.251.60 PROBE_IP=172.31.250.66
C=(docker compose -p "$project" --project-directory "$repo" -f "$repo/compose.yaml"
   -f "$repo/compose.linode.yaml" -f "$repo/tests/edge/compose.edge-test.yaml")
cleanup() {
  "${C[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  if [ "$linux" = 1 ]; then sudo rm -rf "$work"; else rm -rf "$work"; fi
}
trap cleanup EXIT
step() { printf '\n=== %s\n' "$*"; }
fail() { echo "FAIL: $*" >&2; "${C[@]}" logs --no-color api 2>/dev/null | tail -n 40 >&2 || true; exit 1; }
client() {  # client <network> <ip> <args...>: the api image as a test client
  local network="$1" ip="$2"; shift 2
  docker run --rm --network "${project}_$network" --ip "$ip" \
    --add-host "techi.test:172.31.251.10" --add-host "evil.test:172.31.251.10" \
    -v "$repo/tests/edge:/edge:ro" --entrypoint python --read-only --tmpfs /tmp \
    --cap-drop ALL --security-opt no-new-privileges:true "$TECHI_API_IMAGE" /edge/edge_client.py "$@"
}
field() { python3 -c 'import json,sys; v=json.loads(sys.argv[1]); print(eval(sys.argv[2], {}, {"v": v}))' "$1" "$2"; }

if [ -z "${TECHI_API_IMAGE:-}" ]; then
  step "build the api image (local only, never pushed)"
  docker build -q -f "$repo/docker/api/Dockerfile" -t techi-api:edge "$repo" >/dev/null
  TECHI_API_IMAGE="$(docker image inspect --format '{{.Id}}' techi-api:edge)"
fi
export TECHI_API_IMAGE

step "synthetic secrets with the runbook's ownership"
install -d -m 0700 "$TECHI_SECRETS_DIR" "$TECHI_BACKUP_DIR"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(24))" > "$TECHI_SECRETS_DIR/techi_db_password"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(48))" > "$TECHI_SECRETS_DIR/techi_session_key"
head -c 32 /dev/urandom > "$TECHI_SECRETS_DIR/techi_kek_v1"
cp "$TECHI_SECRETS_DIR/techi_db_password" "$TECHI_SECRETS_DIR/techi_db_password_pg"
chmod 0400 "$TECHI_SECRETS_DIR"/*
if [ "$linux" = 1 ]; then
  sudo chown 10001:10001 "$TECHI_SECRETS_DIR"/techi_kek_v1 "$TECHI_SECRETS_DIR"/techi_session_key \
    "$TECHI_SECRETS_DIR"/techi_db_password "$TECHI_BACKUP_DIR"
  sudo chown 999:999 "$TECHI_SECRETS_DIR/techi_db_password_pg"
fi

step "1. merged config: no port, no build, no Caddy"
config="$("${C[@]}" config --format json)"
python3 - "$config" <<'PY'
import json, sys
services = json.loads(sys.argv[1])["services"]
assert "proxy" not in services, "Caddy must not be part of the cloud topology"
published = [n for n, s in services.items() if s.get("ports")]
assert published == [], f"published ports: {published}"
assert not [n for n, s in services.items() if "build" in s and n != "edge-emulator"]
assert set(services["postgres"]["networks"]) == {"backend"}
print("services:", sorted(services))
PY

step "postgres + migrate + throw-away admin"
"${C[@]}" up -d postgres
"${C[@]}" run --rm migrate | grep -Eq '^revision: ([0-9a-z_]+) \(head \1\)' || fail "migrate did not reach the head of this build"
password="Edge-$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
printf '%s\n%s\n' "$password" "$password" \
  | "${C[@]}" run --rm -T --no-deps api admin create --username edge-admin > /dev/null
printf '%s\n%s\n' "$password" "$password" \
  | "${C[@]}" run --rm -T --no-deps api admin create --username edge-admin2 > /dev/null

step "api (--behind-proxy, PostgreSQL required) + NPM emulator"
"${C[@]}" up -d --wait --no-build api edge-emulator || fail "stack did not become healthy"
[ -z "$(docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Ports}}' | grep -E '0\.0\.0\.0|127\.0\.0\.1|::' || true)" ] \
  || fail "a container publishes a port"
ready="$("${C[@]}" exec -T api maq-api ready --json)" || fail "maq-api ready: $ready"
echo "ready: $(field "$ready" 'v["ready"]')"
"${C[@]}" exec -T api sh -c 'test "$MAQ_API_REQUIRE_POSTGRES" = 1 && test "$MAQ_LOG_FORMAT" = json' \
  || fail "cloud env not applied"

step "2. spoofed X-Forwarded-For / X-Real-IP from a non-admin client"
out="$(client edge_test "$SPOOFER_IP" spoof edge-admin "$password" "$ADMIN_IP")"
echo "$out"
[ "$(field "$out" 'v["status"]')" = "401" ] || fail "a spoofed admin address was trusted: $out"

step "3. untrusted peer on the ingress network, X-Forwarded-For sent directly"
out="$(client ingress "$PROBE_IP" direct edge-admin "$password" "$ADMIN_IP" "$TECHI_API_INGRESS_IP:8000")"
echo "$out"
[ "$(field "$out" 'v["status"]')" = "401" ] || fail "an untrusted peer's X-Forwarded-For was honoured: $out"

step "4. admin enrolment through the edge, SSE, HSTS, body limit, unknown Host"
out="$(client edge_test "$ADMIN_IP" enrol edge-admin "$password")"
echo "$out"
python3 - "$out" <<'PY'
import json, sys
r = json.loads(sys.argv[1])
assert r["livez"] == 200 and r["request_id_header"], r
assert r["hsts"] and "max-age=31536000" in r["hsts"], r
assert (r["login"], r["enrol"], r["confirm"], r["session"]) == (200, 200, 200, 200), r
ticks = r["sse_arrivals"]
assert len(ticks) == 3 and ticks[0] < 2.0 and ticks[2] - ticks[0] >= 0.8, f"SSE buffered? {ticks}"
assert r["oversized_body"] == 413 or str(r["oversized_body"]).startswith("reset"), r
assert r["unknown_host"].startswith("refused"), r
PY

step "access log: the client is always the real peer, never a spoofed value"
logs="$("${C[@]}" logs --no-log-prefix --no-color api)"
python3 - "$logs" "$ADMIN_IP" "$SPOOFER_IP" "$PROBE_IP" <<'PY'
import json, sys
logs, admin, spoofer, probe = sys.argv[1:]
lines = []
for raw in logs.splitlines():
    try:
        lines.append(json.loads(raw))
    except ValueError:
        continue
access = {l.get("upstream_request_id"): l for l in lines if l.get("component") == "maq_api.access"}
assert access["edge-spoof-0001"]["client"] == spoofer, access["edge-spoof-0001"]
assert access["edge-direct-0001"]["client"] == probe, access["edge-direct-0001"]
assert access["edge-admin-0001"]["client"] == admin, access["edge-admin-0001"]
assert not [l for l in lines if str(l.get("client", "")).startswith("203.0.113.")]
for l in lines:
    assert set(l) >= {"ts", "level", "component", "message"}, l
    assert l["ts"].endswith("Z"), l
events = [l.get("event") for l in lines if l.get("component") == "maq_api.lifecycle"]
assert "api_started" in events, events
print(f"{len(lines)} JSON lines; clients: spoof={spoofer} direct={probe} admin={admin}")
PY
echo "$logs" | grep -q "$password" && fail "the password appears in the api log"

step "5. isolation: the client network cannot reach the api or postgres"
out="$(client edge_test 172.31.251.70 isolation "$TECHI_API_INGRESS_IP:8000" "postgres:5432" "api:8000")"
echo "$out"
python3 - "$out" <<'PY'
import json, sys
r = json.loads(sys.argv[1])
assert all(v.startswith("unreachable") for v in r.values()), r
PY
net="$(docker network inspect "${project}_backend" --format '{{.Internal}}')"
[ "$net" = "true" ] || fail "backend network is not internal"
net="$(docker network inspect "${project}_ingress" --format '{{.Internal}}')"
[ "$net" = "true" ] || fail "ingress network is not internal"

step "6. real_ip-trusting listener (NPM-like): forwarded loopback vs forwarded admin address"
out="$(client edge_test "$SPOOFER_IP" realip edge-admin2 "$password" 127.0.0.1 edge-realip-loop)"
echo "$out"
[ "$(field "$out" 'v["status"]')" = "401" ] || fail "a forwarded 127.0.0.1 opened an enrolment: $out"
out="$(client edge_test "$SPOOFER_IP" realip edge-admin2 "$password" "$ADMIN_IP" edge-realip-admin)"
echo "$out"
[ "$(field "$out" 'v["status"]')" = "200" ] \
  || fail "expected the documented risk (admin network spoofable via X-Real-IP): $out"
logs="$("${C[@]}" logs --no-log-prefix --no-color api)"
python3 - "$logs" "$ADMIN_IP" <<'PY'
import json, sys
logs, admin = sys.argv[1:]
access = {}
for raw in logs.splitlines():
    try:
        line = json.loads(raw)
    except ValueError:
        continue
    if line.get("component") == "maq_api.access" and line.get("upstream_request_id"):
        access[line["upstream_request_id"]] = line
assert access["edge-realip-loop"]["client"] == "127.0.0.1", access["edge-realip-loop"]
assert access["edge-realip-admin"]["client"] == admin, access["edge-realip-admin"]
print("RISK REPRODUCED (emulation): the client chose its address; loopback refused, "
      "admin network accepted -> keep TECHI_ADMIN_NETWORKS empty, enrol on the host")
PY

printf '\nEDGE REHEARSAL: PASS\n'
