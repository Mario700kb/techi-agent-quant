#!/usr/bin/env bash
# restore_proof.sh --set DIR/techi-backup-<stamp>.manifest.json --identity FILE --api-image ID [--postgres-image REF]
#
# Proves on the operator's workstation that ONE sealed production backup set can be restored
# (AQ #8, runbook disaster-recovery.md section 4a). It measures the time and prints a JSON record.
#
# * Plaintext never touches the disk: the set is decrypted into a pipe, and the dump and the database
#   live in the memory of one container without network, swap, log or volume (checked before anything is
#   decrypted). Docker discards it when it stops (also on failure).
# * The dump holds protected hold-out data. This script reads structure and counts only: tables, schema
#   revision, the number of audit events and the audit chain. It never selects a price, a trade or a result.
# * The identity is read by age only; its path and content are never printed.
set -euo pipefail

usage() {
  echo "usage: restore_proof.sh --set MANIFEST --identity FILE --api-image ID [--postgres-image REF]" >&2
  exit 2
}
manifest="" identity="" api="" postgres="postgres:18.7-alpine"
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || usage
  case "$1" in
    --set) manifest="$2" ;;
    --identity) identity="$2" ;;
    --api-image) api="$2" ;;
    --postgres-image) postgres="$2" ;;
    *) usage ;;
  esac
  shift 2
done
if [ ! -f "$manifest" ] || [ ! -f "$identity" ] || [ -z "$api" ]; then usage; fi
root="$(cd "$(dirname "$0")/../.." && pwd)"
dir="$(cd "$(dirname "$manifest")" && pwd)"
name="techi-restore-proof-$$"

fail() {
  echo "restore_proof: FAILED: $*" >&2
  exit 1
}
discard() { # the container was started with --rm: stopping it discards the database and the dump
  docker stop --time 2 "$name-api" >/dev/null 2>&1 || true # it was started here and holds no volume
  docker stop --time 2 "$name" >/dev/null 2>&1 || true
  local names
  for _ in 1 2 3 4 5; do
    if names="$(docker ps -a --format '{{.Names}}')" && ! grep -qxE "$name(-api)?" <<<"$names"; then return 0; fi
    sleep 1
  done
  echo "restore_proof: WARNING: container $name may still exist and hold plaintext" >&2
  return 1
}
trap 'discard || true' EXIT

# field KEY of the manifest, or field KIND KEY of its dump / state entry
field() {
  python3 - "$manifest" "$@" <<'PY'
import json, sys
path, *keys = sys.argv[1:]
manifest = json.load(open(path))
if len(keys) == 1:
    print(manifest[keys[0]])
else:
    kinds = {("dump" if e["payload"].endswith(".dump") else "state" if "-state-" in e["payload"] else "config"): e
             for e in manifest["entries"]}
    print(kinds[keys[0]][keys[1]])
PY
}
now() { python3 -c 'import time; print(time.time())'; }
since() { python3 -c 'import sys, time; print(round(time.time() - float(sys.argv[1]), 1))' "$1"; }

for image in "$api" "$postgres"; do
  docker image inspect "$image" >/dev/null 2>&1 || fail "image $image is not on this machine (nothing is pulled)"
done
# the same rule as techi-backupctl decrypt: no plugin or passphrase identity (age would start another program)
(cd "$root" && python3 -c 'import sys; from pathlib import Path; from deploy.techi_ops.backup import check_identity_file; check_identity_file(Path(sys.argv[1]))' \
  "$(cd "$(dirname "$identity")" && pwd)/$(basename "$identity")") 2>/dev/null || fail "the identity file is refused (techi-backupctl decrypt names the rule)"
"$root/deploy/bin/techi-backupctl" verify --manifest "$manifest" >/dev/null
echo "restore_proof: ciphertext, age structure and anchor verified" >&2

start="$(now)"
docker run -d --rm --pull never --name "$name" --network none --log-driver none --memory 6g --memory-swap 6g --tmpfs /ram:size=1500m,mode=0700 \
  --tmpfs /var/lib/postgresql:size=4g -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=techi -e POSTGRES_DB=scratch \
  "$postgres" postgres -c fsync=off -c listen_addresses=127.0.0.1 >/dev/null
facts="$(docker inspect "$name" --format '{{.HostConfig.LogConfig.Type}} {{.HostConfig.NetworkMode}} {{eq .HostConfig.Memory .HostConfig.MemorySwap}} {{range .Mounts}}{{.Type}}{{end}}')"
[ "$facts" = "none none true " ] || fail "the container is not isolated as required ($facts); nothing was decrypted"
ready=0
for _ in $(seq 60); do
  # over TCP: the image's temporary first server listens on its socket only
  if docker exec "$name" pg_isready -q -h 127.0.0.1 -U techi; then
    ready=1
    break
  fi
  sleep 1
done
[ "$ready" = 1 ] || fail "PostgreSQL did not start"

decrypt() { # kind: into the container's memory, then compare with the recorded SHA-256
  age -d -i "$identity" "$dir/$(field "$1" ciphertext)" | docker exec -i "$name" dd "of=/ram/$1" bs=1M status=none
  local got
  got="$(docker exec "$name" sha256sum "/ram/$1" | cut -d' ' -f1)"
  [ "$got" = "$(field "$1" plaintext_sha256)" ] || fail "$1 does not match its recorded SHA-256"
}
t="$(now)"
decrypt dump
decrypt state
decrypt_s="$(since "$t")"
members="$(docker exec "$name" tar -tf /ram/state | wc -l | tr -d ' ')"
echo "restore_proof: decrypted in memory, both SHA-256 match" >&2

t="$(now)"
docker exec "$name" createdb -h 127.0.0.1 -U techi techi_restore
docker exec "$name" pg_restore --no-owner --no-privileges --exit-on-error --single-transaction \
  -h 127.0.0.1 -U techi --dbname=techi_restore /ram/dump >/dev/null 2>&1 \
  || fail "pg_restore failed; its messages are not shown because they can quote rows"
restore_s="$(since "$t")"
count() { docker exec "$name" psql -X -At -h 127.0.0.1 -U techi -d techi_restore -v ON_ERROR_STOP=1 -c "$1"; }
tables="$(count "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")"
revision="$(count "SELECT version_num FROM alembic_version")"
events="$(count "SELECT count(*) FROM config_audit_events")"
echo "restore_proof: restored $tables tables, revision $revision" >&2

maq() {
  docker run --rm --pull never --log-driver none --memory 1g --memory-swap 1g --network "container:$name" --read-only --tmpfs /tmp --cap-drop ALL \
    -e MAQ_API_DATABASE_URL=postgresql+psycopg://techi@127.0.0.1:5432/techi_restore "$api" "$@"
}
maq audit verify-config --anchor "$(field anchor)" >&2 || fail "the audit chain does not match the anchor"
maq ready --no-auth --require-postgres >&2 || fail "the restored database is not ready for this API image"
# the platform starts on the restored copy: loopback inside the same isolated container, no terminal, no key, no provider
t="$(now)"
docker run -d --rm --pull never --name "$name-api" --log-driver none --memory 1500m --memory-swap 1500m --network "container:$name" --read-only \
  --tmpfs /tmp --tmpfs /restore-state:mode=1777 --cap-drop ALL -e MAQ_STATE_DIR=/restore-state \
  -e MAQ_API_DATABASE_URL=postgresql+psycopg://techi@127.0.0.1:5432/techi_restore "$api" serve --host 127.0.0.1 --port 8790 >/dev/null
facts="$(docker inspect "$name-api" --format '{{.HostConfig.LogConfig.Type}} {{eq .HostConfig.Memory .HostConfig.MemorySwap}} {{.HostConfig.ReadonlyRootfs}} {{len .HostConfig.PortBindings}} {{range .Mounts}}{{.Type}}{{end}}')"
[ "$facts" = "none true true 0 " ] || fail "the platform's container is not isolated as required ($facts)"
live=0
for _ in $(seq 90); do
  if [ "$(docker exec "$name" wget -q -T 2 -O - http://127.0.0.1:8790/api/v1/livez 2>/dev/null)" = '{"status":"ok"}' ]; then
    live=1
    break
  fi
  sleep 1
done
[ "$live" = 1 ] || fail "the platform did not start on the restored database"
start_s="$(since "$t")"
echo "restore_proof: the platform started on the restored copy" >&2
total_s="$(since "$start")"
trap - EXIT
discard || exit 1

python3 - "$(field stamp)" "$tables" "$revision" "$events" "$members" "$decrypt_s" "$restore_s" "$total_s" "$start_s" <<'PY'
import datetime, json, sys
stamp, tables, revision, events, members, decrypt, restore, total, started = sys.argv[1:]
print(json.dumps({
    "result": "PASS", "set": stamp,
    "verified_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "tables": int(tables), "revision": revision, "schema_at_head_of_api_image": True,
    "audit_events": int(events), "audit_chain": "matches the anchor", "platform_started": True, "state_archive_members": int(members),
    "seconds": {"decrypt": float(decrypt), "restore": float(restore), "platform_start": float(started), "total": float(total)},
    "containers": "database and platform: no network, no swap, no log, no volume (checked)", "queries": "structure and counts only",
}, indent=2))
PY
