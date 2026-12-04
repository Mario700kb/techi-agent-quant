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

## 2. Image-only rollback

```bash
cd /opt/techi
ls releases/                                   # previous commits; keep the last 3
python3 tools/release/release.py verify --manifest releases/<previous>/<name>.manifest.json \
  --load   # signature optional (OD-38): add --allowed-signers FILE --identity NAME to check one
# edit techi.env: TECHI_API_IMAGE=sha256:<previous image id>  (keep the old line commented)
deploy/bin/techi-preflight --env-file techi.env --project-dir /opt/techi --compose
systemctl restart techi
docker compose --env-file techi.env -f compose.yaml -f compose.linode.yaml exec -T api maq-api ready
```

## 3. Rollback across a migration

1. Stop `api`. Take a backup of the current state anyway (`techi-backup-run --execute`).
2. Restore the last pre-release set into a **new** database (disaster-recovery.md §4).
3. Verify the anchor, then `techi-restore-promote` (dry run, then `--apply --confirm …`).
4. Switch the image as in §2.

Writes made between the release and the rollback are in the parked database
(`techi_pre_promote_<stamp>`); they are not merged automatically.
