#!/bin/sh
# Restore a techi backup into a NEW database (restore drill; R3 §13.6, T-BAK-*).
#
#   docker compose --profile backup run --rm -e TECHI_RESTORE_DB=techi_restore \
#     restore techi-<stamp>.dump
#
# Fails closed: the dump's SHA-256 must match its .sha256 file, the target name must not be the
# live database, and the target is created here (createdb fails if it already exists, so a
# half-restored database is never reused: drop it and run again). Never prints secrets.
set -eu
umask 077
name="${1:?usage: restore techi-<stamp>.dump}"
case "$name" in */*|.*) echo "restore: give the file name only (from /backups)" >&2; exit 2 ;; esac
target="${TECHI_RESTORE_DB:?set TECHI_RESTORE_DB to a new database name, e.g. techi_restore}"
case "$target" in
  techi|postgres|template0|template1) echo "restore: refusing target '$target'" >&2; exit 2 ;;
esac
printf '%s' "$target" | grep -Eq '^[a-z_][a-z0-9_]{0,62}$' \
  || { echo "restore: '$target' is not a plain lower-case database name" >&2; exit 2; }
PGPASSWORD="$(cat "${PGPASSFILE_SECRET:?}")"
export PGPASSWORD
cd /backups
sha256sum -c "${name}.sha256" > /dev/null || { echo "restore: SHA-256 mismatch for $name" >&2; exit 1; }
pg_restore --list "$name" > /dev/null
createdb "$target"
pg_restore --no-owner --no-privileges --exit-on-error --single-transaction \
  --dbname="$target" "$name"
tables="$(psql -X -At -v ON_ERROR_STOP=1 -d "$target" -c \
  "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")"
revision="$(psql -X -At -v ON_ERROR_STOP=1 -d "$target" -c "SELECT version_num FROM alembic_version")"
echo "restored $name into $target: $tables tables, revision $revision"
if [ -f "${name%.dump}.anchor" ]; then
  echo "verify: maq-api audit verify-config --anchor \"$(cat "${name%.dump}.anchor")\" against $target"
fi
