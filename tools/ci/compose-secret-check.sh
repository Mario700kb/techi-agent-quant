#!/usr/bin/env bash
# T-SEC-C02 (CLOUD_SECURITY §4.6, OD-5 gate): Compose file-secret ownership and permissions on
# NATIVE LINUX Docker. Docker Desktop on macOS does not reproduce Linux UID/mode semantics, so
# this script refuses to run anywhere else. Synthetic secrets only; everything is removed.
#
# Checks, using the locally built api image (an approved image; no busybox, M0-D5):
#   1. a host file 10001:10001 0400 bind-mounted as a Compose secret keeps uid/gid/mode;
#   2. the api user (10001) can read it and the KEK provider accepts it (no group/other bits);
#   3. another UID (10002) cannot read it;
#   4. a service that does not list the secret does not have it.
set -euo pipefail

if [ "$(uname -s)" != "Linux" ]; then
  echo "T-SEC-C02 must run on native Linux Docker (got $(uname -s)); refusing." >&2
  exit 2
fi
image="${TECHI_API_IMAGE:-techi-api:ci}"
work="$(mktemp -d)"
cleanup() {
  docker compose -p techi-secc02 -f "$work/compose.yaml" down -v >/dev/null 2>&1 || true
  sudo rm -rf "$work"
}
trap cleanup EXIT

mkdir -p "$work/secrets"
head -c 32 /dev/urandom > "$work/secrets/techi_kek_v1"
sudo chown 10001:10001 "$work/secrets/techi_kek_v1"
sudo chmod 0400 "$work/secrets/techi_kek_v1"

cat > "$work/compose.yaml" <<YAML
services:
  holder:
    image: ${image}
    entrypoint: ["sleep", "300"]
    user: "10001:10001"
    secrets: [techi_kek_v1]
    environment:
      MAQ_API_KEK_FILE: /run/secrets/techi_kek_v1
  other:
    image: ${image}
    entrypoint: ["sleep", "300"]
    user: "10002:10002"
secrets:
  techi_kek_v1:
    file: ${work}/secrets/techi_kek_v1
YAML

docker version --format 'docker server {{.Server.Version}}'
docker compose version
docker compose -p techi-secc02 -f "$work/compose.yaml" up -d --quiet-pull
P=(docker compose -p techi-secc02 -f "$work/compose.yaml")

stat_line="$("${P[@]}" exec -T holder stat -c '%u:%g %a' /run/secrets/techi_kek_v1)"
echo "mounted as: $stat_line"
[ "$stat_line" = "10001:10001 400" ] || { echo "FAIL: ownership/mode not preserved" >&2; exit 1; }

size="$("${P[@]}" exec -T holder sh -c 'wc -c < /run/secrets/techi_kek_v1')"
[ "$size" -eq 32 ] || { echo "FAIL: uid 10001 cannot read 32 bytes" >&2; exit 1; }
"${P[@]}" exec -T holder python -c "
from pathlib import Path
from maq_api.security.kek import load_keyring
ring = load_keyring(Path('/run/secrets/techi_kek_v1'))
print('KEK provider accepts the mounted secret: v%d' % ring.current_version)
ring.close()"

if docker run --rm --user 10002:10002 -v "$work/secrets/techi_kek_v1:/k:ro" --entrypoint sh "$image" \
    -c 'cat /k > /dev/null' 2>/dev/null; then
  echo "FAIL: another uid could read the secret" >&2; exit 1
fi
echo "uid 10002 cannot read the secret: ok"

if "${P[@]}" exec -T other sh -c 'test -e /run/secrets/techi_kek_v1'; then
  echo "FAIL: a service without the secret has it mounted" >&2; exit 1
fi
echo "service without the secret has no mount: ok"
echo "T-SEC-C02 PASS"
