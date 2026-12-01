# Runbook: production migration 0021 (`0021_trading_terminals`)

Status: 2026-12-02, **prepared, not authorized**. Candidate: v03.7.0-rc1, api `sha256:89686e321c5729da07a441e080c2e8bbc75ea7698390b2d33ab316046e0dcd77` (record: `docs/evidence/release/V0370_RC1_MANIFEST.json`; validated in containers, including both rollback paths). It needs operator decision D-5
([MT4_SECOND_TERMINAL.md](../../docs/architecture/MT4_SECOND_TERMINAL.md#4-remaining-operator-decisions)) and a
written approval for the exact image digest.

- **Production today:** v03.6.1-rc1 `sha256:c7c80ace…`, schema `0020_research_evidence`.
- **Not part of this release:** a second MT5 terminal and any broker write. The locks stay True/False/False.

## 0. What the release contains and what it does not

| In | Not in (must stay so after the deploy) |
|---|---|
| Migration 0021 (revision 2). It adds five tables, nullable attribution columns, guards and the `gateway_id` FK, and seeds `primary`. | Any binding (`terminal_account_bindings` stays empty) |
| `execution_ledger` writers, reachable only from code | `MAQ_TERMINAL_LEDGER_RECORDING` (unset = nothing is recorded) |
| MT-5: per-terminal monitors | `MAQ_TERMINAL_GATEWAYS_FILE` (unset = primary only; no extra monitor runs) |
| `GET /terminals/{id}` and the dashboard page `/terminals` | An `ea-scalping` row, container or secret |

Effect on running behavior:
- **Primary:** still polled once, by the market monitor.
- **`/terminals`:** primary shows `unbound` until a binding is recorded (D-5 follow-up). Nothing on the execution
  path reads it.

## 1. Preflight (read only; stop on any deviation)

1. **Release artifact:**
   - the RC image is built once from `techi/development`;
   - Grype shows 0 Critical;
   - the digest equals the manifest;
   - the archive sha256 is verified on the host;
   - `docker image inspect` works locally, so `--pull never` holds.
2. **Live state:** `docker inspect techi-api-1 --format '{{.Image}}'` = `sha256:c7c80ace…`. In the api,
   `maq-api db current` = `0020_research_evidence`. `maq_core.safety` = True/False/False.
3. **Gateway check** (the migration refuses otherwise):
   `SELECT gateway_id, count(*) FROM strategy_assignments GROUP BY 1;` → only `primary`, or no rows.
4. **Baseline counts** (record them in the deploy record):
   - `broker_accounts` (active DEMO = 1);
   - `ea_trades`, `ea_assignments`, `strategy_assignments`;
   - `research_evidence` (a55f0b79 present, 36 trades);
   - `config_audit_events` head (`maq-api audit head`).
5. **Grants today:** `techi-dbroles verify` 25/25 and `check-api` ok.
6. **Host tooling:** install `deploy/techi_ops/dbroles.py` from the release commit (31 probes; the 6 new probes are
   optional, so they are skipped while the 0021 tables do not exist). Run `techi-dbroles verify` again: still 25/25.
   Keep the previous file as `.pre-<label>`.
7. **Rollback artifacts present:**
   - image `c7c80ace` loaded;
   - `/opt/techi/techi.env` and `/etc/techi/compose-stack.env` copied to `/var/backups/techi/predeploy-<label>/`;
   - `ROLLBACK.json` written (previous digest, schema 0020, the downgrade command below).
8. **Capacity:** root and VG free space at least twice the database size (2026-12-01: root 30 GB free, VG 25 GB
   free).

## 2. Backup (before any change)

1. `techi-deploy apply` takes a backup itself and runs `techi-backupctl verify` before anything else. The run stops
   if the verify fails.
2. **Supplementary,** in `/var/backups/techi/predeploy-<label>/`:
   - `pg_dumpall --roles-only --no-role-passwords`;
   - the env and stack files;
   - a `SHA256SUMS` over the set.
3. **Optional restore drill:** restore the verified set into a NEW database (`restore`, compose profile `backup`).
   `maq-api db current` there = `0020_research_evidence`. Drop the drill database afterwards.

## 3. Activation (one command)

```bash
/opt/techi/deploy/bin/techi-deploy apply --label <label> --api-image sha256:<approved digest> --migrate          # dry run
/opt/techi/deploy/bin/techi-deploy apply --label <label> --api-image sha256:<approved digest> --migrate --execute
```

- **What it does:** backup and verify; a rendered diff that changes the image only; `migrate` as the owner role
  (0020 → 0021); `techi-dbroles apply` and `verify`; recreate the **api only** (postgres, proxy and mt5 untouched,
  `--pull never`); then `check-api`.
- **Do not pass** `--add-overlay` or any `--set`. The two MT-5 variables stay unset.

## 4. Post-checks

1. **Schema and grants:**
   - `maq-api db current` = `0021_trading_terminals`;
   - `techi-dbroles verify` **31/31**, with none skipped;
   - `check-api`: 3/3 sessions as `techi_app`, 0 superuser.
2. **Data unchanged:**
   - `SELECT id, role, environment, installed FROM trading_terminals` = exactly `primary | ai_quant | demo | true`;
   - `terminal_account_bindings`, `account_risk_limits`, `execution_orders`, `execution_deals` and
     `account_position_snapshots` = **0 rows**;
   - every new column on `broker_accounts`, `ea_trades`, `ea_assignments` and `signal_paper_trades` is NULL;
   - the baseline counts from §1.4 are unchanged.
3. **Behavior:**
   - `/api/v1/livez` ok;
   - `/terminals` and `/terminals/primary` answer 401 without a session;
   - with a session, primary shows `unbound`, `implicit_refusal` is `terminal_unbound`, and every effective
     permission is false;
   - uploads answer 401 without a session and 413 when oversized;
   - auth and passkey origin unchanged;
   - `a55f0b79` intact;
   - the next scheduled analysis runs;
   - locks True/False/False.
4. **Observation:** `techi-deploy observe --minutes 5` must show 0 errors, 0 5xx and 0 restarts.
5. **Record:** `docs/evidence/deploy/<LABEL>_DEPLOYMENT.json`. Set RELEASE_STATUS to DEPLOYED.

**Keep the first rollback window empty.** No `bind_account`, no recording flag and no terminal file until the operator
accepts the observation. With only the seed row, the downgrade needs no override.

## 5. Rollback

Never start the v03.6.1 image on schema 0021: it refuses the newer schema at start. The downgrade runs with the
**new** image, which knows the 0021 downgrade, and the image rollback follows.

**Empty window** (only the seed row; the downgrade counts 0 values):

```bash
cd /opt/techi && . /etc/techi/compose-stack.env        # TECHI_COMPOSE_OVERLAYS, TECHI_EXTRA_ENV_FILES (as techi-deploy)
F="-f compose.yaml"; for o in $TECHI_COMPOSE_OVERLAYS; do F="$F -f $o"; done
E="--env-file techi.env"; for e in $TECHI_EXTRA_ENV_FILES; do E="$E --env-file $e"; done
sudo docker compose --project-directory /opt/techi -p techi $E $F \
  run --rm --no-deps migrate db downgrade --to 0020_research_evidence      # owner role; techi.env still names the NEW image
/opt/techi/deploy/bin/techi-deploy apply --label <label>-rollback --api-image sha256:c7c80ace31c24320ffec5e0119c03157c59e5130e604c062487014890ce19fff --execute
/opt/techi/deploy/bin/techi-dbroles verify                                 # 25/25; the 6 optional probes skipped
```

**Data recorded after the deploy:**
1. The downgrade refuses with `0021 holds N value(s) … confirm with MAQ_ALLOW_DROP_TERMINALS=N`.
2. Export first: `COPY <table> TO STDOUT (FORMAT csv, HEADER)` for each 0021 table, into the pre-deploy set.
3. Re-run the downgrade with `-e MAQ_ALLOW_DROP_TERMINALS=N`, with the exact N from the refusal.
4. Then roll back the image as above.

**Alternative** (the downgrade is not wanted): restore the §2 backup into a new database and promote it
(`deploy/runbooks/rollback.md` §3).

**After any rollback:**
- `maq-api db current` = `0020_research_evidence`;
- the api image is `c7c80ace`;
- `check-api` ok;
- a 5-minute observation.

## 6. Stop conditions

Stop and do not continue if any of these occurs:
- the digest differs;
- the backup verify fails;
- the rendered diff shows more than the image;
- the `gateway_id` check finds anything but `primary`;
- `dbroles verify` is below 31/31 after the migration;
- any 0021 table holds rows other than the seed;
- the api is unhealthy, or any 5xx appears during the observation.

In every case: roll back per §5 and record the reason.
