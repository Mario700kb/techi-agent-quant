#!/bin/sh
# Dump the techi database (custom format) and verify it can be listed. Never prints secrets.
set -eu
umask 077
PGPASSWORD="$(cat "${PGPASSFILE_SECRET:?}")"
export PGPASSWORD
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
work="/work/techi-${stamp}.dump"
pg_dump --format=custom --no-owner --no-privileges --file="$work"
pg_restore --list "$work" > /dev/null          # the dump is readable
sha256sum "$work" | sed "s#/work/##" > "/backups/techi-${stamp}.dump.sha256"
cp "$work" "/backups/techi-${stamp}.dump"
echo "backup techi-${stamp}.dump written (sha256 recorded)"
