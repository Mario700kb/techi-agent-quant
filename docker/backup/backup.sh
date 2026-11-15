#!/bin/sh
# Dump the techi database (custom format) and verify it can be listed. Never prints secrets.
#
# Also writes techi-<stamp>.anchor: "<id> <hash>" of the newest config_audit_events row, read
# BEFORE the dump. The table is append-only (migration 0004a), so the dump always contains that
# row. Keep the anchor away from the database host as well: after a restore,
#   maq-api audit verify-config --anchor "$(cat techi-<stamp>.anchor)"
# fails if the chain was rewritten or cut off (R3 A-1, D-52).
set -eu
umask 077
PGPASSWORD="$(cat "${PGPASSFILE_SECRET:?}")"
export PGPASSWORD
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
work="/work/techi-${stamp}.dump"
anchor="$(psql -X -At -v ON_ERROR_STOP=1 -c "
  SELECT CASE WHEN to_regclass('public.config_audit_events') IS NULL THEN 'absent'
    ELSE coalesce((SELECT id || ' ' || hash FROM config_audit_events ORDER BY id DESC LIMIT 1),
                  'empty') END")"
pg_dump --format=custom --no-owner --no-privileges --file="$work"
pg_restore --list "$work" > /dev/null          # the dump is readable
sha256sum "$work" | sed "s#/work/##" > "/backups/techi-${stamp}.dump.sha256"
cp "$work" "/backups/techi-${stamp}.dump"
printf '%s\n' "$anchor" > "/backups/techi-${stamp}.anchor"
echo "backup techi-${stamp}.dump written (sha256 recorded; audit anchor: ${anchor})"
