#!/usr/bin/env bash
# Native-Linux run of the REAL compose.yaml (R3 §13.6 condition 4; T-CMP-*, T-BAK-01/02, A-1).
#
#   TECHI_POSTGRES_IMAGE=postgres:18.6-bookworm@sha256:... tools/ci/compose-rehearsal.sh
#
# Synthetic secrets with the Linux ownership the runbook prescribes (local-docker.md §2), a
# throw-away project, everything removed at the end. Steps:
#   1. build; postgres + migrate (exit 0 at head); throw-away admin; api + proxy healthy;
#   2. two failed sign-ins through Caddy (audit events);
#   3. the live database refuses UPDATE / DELETE / TRUNCATE on config_audit_events (0004a);
#   4. backup profile as UID 10001: dump + SHA-256 + audit anchor;
#   5. restore into a NEW database: refused for an existing target and for the live name;
#   6. restored copy: revision at head, triggers present, chain digest equal to the live one,
#      `audit verify-config --anchor` passes;
#   7. owner-level tamper on the restored copy (triggers disabled, tail deleted) is caught by
#      the anchor and missed without it.
# PostgreSQL 18.6 is allowed only here (throw-away CI; M0-D4, D-48). Never real data.
set -euo pipefail

if [ "$(uname -s)" != "Linux" ]; then
  echo "compose-rehearsal must run on native Linux Docker (got $(uname -s)); refusing." >&2
  exit 2
fi
: "${TECHI_POSTGRES_IMAGE:?set TECHI_POSTGRES_IMAGE to a digest-pinned postgres image}"
case "$TECHI_POSTGRES_IMAGE" in *@sha256:*) ;; *) echo "image must be digest-pinned" >&2; exit 2 ;; esac

repo="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
project="techi-rehearsal"
export TECHI_SECRETS_DIR="$work/secrets" TECHI_BACKUP_DIR="$work/backups" TECHI_POSTGRES_IMAGE
C=(docker compose -p "$project" -f "$repo/compose.yaml" --profile backup)
cleanup() {
  "${C[@]}" down -v >/dev/null 2>&1 || true
  sudo rm -rf "$work"
}
trap cleanup EXIT
step() { printf '\n=== %s\n' "$*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

step "secrets (synthetic) with the runbook's Linux ownership"
install -d -m 0700 "$TECHI_SECRETS_DIR" "$TECHI_BACKUP_DIR"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(24))" > "$TECHI_SECRETS_DIR/techi_db_password"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(48))" > "$TECHI_SECRETS_DIR/techi_session_key"
head -c 32 /dev/urandom > "$TECHI_SECRETS_DIR/techi_kek_v1"
cp "$TECHI_SECRETS_DIR/techi_db_password" "$TECHI_SECRETS_DIR/techi_db_password_pg"
chmod 0400 "$TECHI_SECRETS_DIR"/*
sudo chown 10001:10001 "$TECHI_SECRETS_DIR"/techi_kek_v1 "$TECHI_SECRETS_DIR"/techi_session_key \
  "$TECHI_SECRETS_DIR"/techi_db_password
sudo chown 999:999 "$TECHI_SECRETS_DIR/techi_db_password_pg"
sudo chown 10001:10001 "$TECHI_BACKUP_DIR"

step "build and migrate"
docker version --format 'docker server {{.Server.Version}}'
docker compose version
"${C[@]}" build --quiet
"${C[@]}" up -d --quiet-pull postgres migrate
for _ in $(seq 1 60); do
  state="$("${C[@]}" ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' | awk '$1=="migrate"{print $2, $3}')"
  [ "$state" = "exited 0" ] && break
  case "$state" in exited*) "${C[@]}" logs migrate; fail "migrate: $state" ;; esac
  sleep 2
done
[ "$state" = "exited 0" ] || fail "migrate did not finish"
"${C[@]}" logs --no-log-prefix migrate | tail -1
head="$("${C[@]}" run --rm -T --no-deps migrate db current | awk '/^revision:/{print $2}')"
echo "live revision: $head"

step "throw-away admin, then api + proxy"
password="Rehearsal-$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
printf '%s\n%s\n' "$password" "$password" \
  | "${C[@]}" run --rm -T --no-deps api admin create --username rehearsal-admin > /dev/null
"${C[@]}" up -d --quiet-pull api proxy
url=https://localhost:8443
curl_tls=(curl -sk --resolve localhost:8443:127.0.0.1)
for _ in $(seq 1 60); do
  [ "$("${curl_tls[@]}" -o /dev/null -w '%{http_code}' "$url/api/v1/livez" || true)" = 200 ] && break
  sleep 2
done
[ "$("${curl_tls[@]}" -o /dev/null -w '%{http_code}' "$url/api/v1/livez")" = 200 ] || fail "api not healthy"
echo "livez through Caddy: 200"
[ "$("${curl_tls[@]}" -o /dev/null -w '%{http_code}' "$url/api/v1/health")" = 401 ] || fail "/health without a session"

step "audit events from refused sign-ins"
for user in rehearsal-admin nobody; do
  body="$("${curl_tls[@]}" -H "Origin: $url" -H 'Content-Type: application/json' \
    -d "{\"username\":\"$user\",\"password\":\"wrong-password-xx\"}" "$url/api/v1/auth/login")"
  [ "$body" = '{"error":"invalid_credentials"}' ] || fail "login refusal: $body"
done
live_anchor="$("${C[@]}" run --rm -T --no-deps migrate audit head)"
echo "live anchor: $live_anchor"

psql_in() {  # psql_in <db> <sql>: as the techi owner, inside the postgres container
  "${C[@]}" exec -T postgres sh -c \
    "PGPASSWORD=\$(cat /run/secrets/techi_db_password_pg) psql -X -h 127.0.0.1 -U techi -At -v ON_ERROR_STOP=1 -d $1 -c \"$2\""
}

step "the live database refuses audit edits (0004a)"
for sql in "UPDATE config_audit_events SET summary = 'x' WHERE id = 1" \
           "DELETE FROM config_audit_events" "TRUNCATE config_audit_events"; do
  if out="$(psql_in techi "$sql" 2>&1)"; then fail "accepted: $sql"; fi
  grep -q "append-only" <<< "$out" || fail "unexpected error for $sql: $out"
  echo "refused: ${sql%% *}"
done

step "backup (UID 10001)"
"${C[@]}" run --rm -T backup | tail -1
dump="$(sudo ls "$TECHI_BACKUP_DIR" | grep '\.dump$')"
# The directory is 0700 and owned by UID 10001, so the runner's own shell cannot expand a glob
# inside it ("$dir"/* stays literal). List it as root with find (no shell glob), then check the
# runbook's modes: directory 10001 0700, every file 10001 0600 (never group/world-readable).
sudo find "$TECHI_BACKUP_DIR" -exec stat -c '%u:%g %a %n' {} +
[ "$(sudo stat -c '%u %a' "$TECHI_BACKUP_DIR")" = "10001 700" ] || fail "backup directory is not 10001 0700"
loose="$(sudo find "$TECHI_BACKUP_DIR" -mindepth 1 \( ! -type f -o ! -uid 10001 -o ! -perm 0600 \) -print)"
[ -z "$loose" ] || fail "backup files not 10001-owned 0600: $loose"
[ "$(sudo find "$TECHI_BACKUP_DIR" -mindepth 1 -type f | wc -l)" -eq 3 ] || fail "expected dump, .sha256 and .anchor"
backup_anchor="$(sudo cat "$TECHI_BACKUP_DIR/${dump%.dump}.anchor")"
[ "$backup_anchor" = "$live_anchor" ] || fail "backup anchor $backup_anchor != live $live_anchor"

step "restore into a new database"
"${C[@]}" run --rm -T restore "$dump"
if "${C[@]}" run --rm -T restore "$dump" > /dev/null 2>&1; then fail "restore reused an existing target"; fi
echo "second restore into the same target: refused"
if "${C[@]}" run --rm -T -e TECHI_RESTORE_DB=techi restore "$dump" > /dev/null 2>&1; then
  fail "restore accepted the live database name"
fi
echo "restore into 'techi': refused"

step "restored copy equals the live database"
restore_url=postgresql+psycopg://techi@postgres:5432/techi_restore
R=("${C[@]}" run --rm -T --no-deps -e "MAQ_API_DATABASE_URL=$restore_url" migrate)
"${R[@]}" db current | grep -q "^revision: $head " || fail "restored revision"
digest="SELECT (SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'config_audit_events%'), (SELECT count(*) FROM operators), (SELECT count(*) FROM config_audit_events), (SELECT md5(string_agg(hash, ',' ORDER BY id)) FROM config_audit_events)"
live="$(psql_in techi "$digest")"; restored="$(psql_in techi_restore "$digest")"
echo "live:     $live"; echo "restored: $restored"
[ "$live" = "$restored" ] || fail "restored copy differs"
"${R[@]}" audit verify-config --anchor "$backup_anchor"

step "owner-level tamper on the restored copy"
psql_in techi_restore "ALTER TABLE config_audit_events DISABLE TRIGGER USER" > /dev/null
psql_in techi_restore "DELETE FROM config_audit_events WHERE id = (SELECT max(id) FROM config_audit_events)" > /dev/null
"${R[@]}" audit verify-config > /dev/null || fail "a cut-off tail should be a valid chain on its own"
if "${R[@]}" audit verify-config --anchor "$backup_anchor"; then fail "anchor missed the truncation"; fi
echo "truncation caught by the anchor only (as designed)"

printf '\nCOMPOSE REHEARSAL: PASS\n'
