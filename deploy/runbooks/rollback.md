# Runbook: roll back to the previous verified release (R5-B4/B6)

Rollback is an operator action and needs the operator's approval at the time. It never
deletes a volume or an image. `BROKER_WRITES_LOCKED: Final = True` in every release.

## 1. Decide which case applies

| The failed release… | Rollback |
|---|---|
| did **not** change the schema (same Alembic head) | switch the image only (§2) |
| **ran a migration** (head moved) | the old build refuses the newer schema (T-CMP-04). Either restore the pre-release backup into a new DB and promote it (§3), or a rehearsed `alembic downgrade` (only if the release notes say it is safe). Never start the old image on the new schema. |

`maq-api ready --json` (in the running api) shows `schema.current`; each release manifest
names its commit, and `maq-api db current` in that image shows its head.

All commands run as root on the VM and use the layout of the running stack. `"${stack[@]}"` below is this array (bash):

```bash
cd /opt/techi
set -a; . /etc/techi/compose-stack.env; set +a          # the layout of the RUNNING stack, never a list typed by hand
stack=(docker compose --project-directory /opt/techi --env-file /opt/techi/techi.env)
for f in $TECHI_EXTRA_ENV_FILES; do stack+=(--env-file "$f"); done
stack+=(-f compose.yaml); for f in $TECHI_COMPOSE_OVERLAYS; do stack+=(-f "$f"); done
```

Every `run` and `up` has `--no-deps`: without it Compose may recreate PostgreSQL. Never use `compose.linode.yaml` or
`systemctl restart techi` here: they start another layout or restart services that are not part of the rollback.

## 2. Image-only rollback

```bash
cd /opt/techi
ls releases/                                   # previous commits; keep the last 3
python3 tools/release/release.py verify --manifest releases/<previous>/<name>.manifest.json \
  --load   # signature optional (OD-38): add --allowed-signers FILE --identity NAME to check one
# edit techi.env: TECHI_API_IMAGE=sha256:<previous image id>  (keep the old line commented)
"${stack[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 api
"${stack[@]}" exec -T api maq-api ready
```

`techi-deploy apply` does this switch, with its own checks and rollback, when the previous release has a plan file.

## 3. Rollback across a migration

1. Take a backup of the current state first (`systemctl start techi-backup.service`), then stop the research worker
   (its own Compose project).
2. Restore the last pre-release set into a **new** database (disaster-recovery.md §4, "Restoring into a new database").
3. `techi-restore-promote` (dry run, then `--apply --confirm …`, disaster-recovery.md §5). It needs an image whose head
   is the restored schema, so set the previous image in `techi.env` (§2, the edit only) **before** this step: the
   promotion starts the api with it.
4. `"${stack[@]}" exec -T api maq-api ready`, then start the research worker again.

Writes made between the release and the rollback are in the parked database
(`techi_pre_promote_<stamp>`); they are not merged automatically.

## 4. Way back after a promotion

Use it when `techi-restore-promote` failed after the promotion, or the operator rejects the restored database. Nothing
was dropped: the previous live database is `techi_pre_promote_<stamp>` (the tool prints the name). Keep both databases
until the operator accepts the result. Stop the research worker first (its own Compose project): it holds sessions on the
live database.

```bash
sql() { "${stack[@]}" exec -T postgres sh -c 'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" exec psql -X -At \
  -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$POSTGRES_USER" -d postgres -c "$1"' psql "$1"; }
sql "SELECT datname FROM pg_database WHERE datname LIKE 'techi%'"      # note the parked name
"${stack[@]}" stop api
sql 'ALTER DATABASE "techi" RENAME TO "techi_rejected_<stamp>"'
sql 'ALTER DATABASE "techi_pre_promote_<stamp>" RENAME TO "techi"'
dbroles=(deploy/bin/techi-dbroles --container techi-postgres-1)
"${dbroles[@]}" apply  --password-file /etc/techi/secrets/techi_db_app_password --execute
"${dbroles[@]}" verify --password-file /etc/techi/secrets/techi_db_app_password
"${stack[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 180 api
"${stack[@]}" exec -T api maq-api ready
"${dbroles[@]}" check-api                                              # "ok": true, role techi_app
```

If the promotion stopped **before** any rename (open sessions, for example), the live database is untouched: close the
sessions and run it again, or only start the api with the `up` line above.

Rehearsed 2026-12-22 in an isolated lab with synthetic data (PostgreSQL 18.7, on-prem overlays): promotion 17 s, way
back done twice, PostgreSQL container and API environment, networks, mounts and user unchanged. **Not** rehearsed on production.
