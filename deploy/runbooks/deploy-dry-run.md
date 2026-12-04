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
  --load   # signature optional (OD-38): add --allowed-signers FILE --identity NAME to check one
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
