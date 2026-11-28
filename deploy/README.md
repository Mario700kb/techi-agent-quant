# TECHI Agent Quant — Linode deployment kit (R5-B6)

**Status: prepared, not deployed.** Nothing in this directory has been installed, started or
copied to the VM. Phase 3.2b needs its own operator approval (PHASE_3_REVISED_ROADMAP §1) and
the GO items in DECISIONS D-52. `BROKER_WRITES_LOCKED: Final = True` is unchanged and nothing
here can change it.

Topology (D-53 (b), D-54): Nginx Proxy Manager (outside this project) → `api` → `postgres`;
the MT5 gateway stays on Windows (ZeroTier, 3.3). Caddy is local/CI only.

## 1. Contents

| Path | What | Default behaviour |
|---|---|---|
| `../compose.linode.yaml` | cloud overlay on `compose.yaml` | needs every `TECHI_*` value; no port, no build, no Caddy |
| `config/techi.env.example` | the env file template | placeholders fail the preflight |
| `bin/techi-preflight` | read-only checks (env, secrets, staging, RAM, merged compose) | read-only |
| `bin/techi-backup-run` | one backup cycle | **dry run** unless `--execute` |
| `bin/techi-backupctl` | seal / verify / decrypt / upload / prune / status | `prune` is a dry run unless `--apply --confirm PRUNE` |
| `bin/techi-restore-promote` | make a restored DB the live one | **dry run** unless `--apply --confirm "PROMOTE <db> TO techi"` |
| `bin/techi-healthcheck` | host health, change-only alerts | read-only |
| `systemd/*` | unit and timer **templates** | not installed |
| `runbooks/*` | deploy (dry run), rollback, disaster recovery, TOTP enrolment (host; BLOCKED) | — |
| `host/docker-user-metadata.rules` | host rule template: containers cannot reach 169.254.169.254 | not applied |
| `../tools/release/release.py` | build (+ scan) / sign / verify release archives | build refuses a dirty tree; verify needs signature + scan |

The host tools use the system `python3` and the Python standard library only (no new host
package). `age` (backup encryption) and an S3 client are **not approved yet** (D-06): the tools
that need them exit 3 (BLOCKED) instead of falling back to plaintext.

## 2. Host layout (target)

```
/opt/techi/                      git checkout of the release commit (read-only for services)
  compose.yaml, compose.linode.yaml, deploy/, tools/release/
  techi.env                      0640 root:root   no secret (template: config/techi.env.example)
  releases/<commit>/             release archives + manifests (+ .sig), last 3 kept
/etc/techi/secrets/              0700 root:root
  techi_db_password              0400 10001:10001
  techi_db_password_pg           0400 999:999     same value as techi_db_password
  techi_kek_v1                   0400 10001:10001 32 random bytes
  techi_session_key              0400 10001:10001 >= 32 characters
/etc/techi/backup/age-recipients.txt   0644 root:root  PUBLIC age recipients only
/run/techi/backup-staging/       0700 10001:10001  tmpfs (systemd/techi-tmpfiles.conf)
/var/backups/techi/              0700 root:root    sealed (encrypted) sets only
/var/lib/techi-ops/              0700 root:root    health state + alert outbox
```

The age **identity** (private key) never touches the VM: it stays offline with the operator
(CLOUD_SECURITY §4, recovery-key handling in runbooks/disaster-recovery.md §2).

## 3. Images (R5-B4)

The VM never builds (`--no-build`, `--pull never`). Two transports were evaluated:

| | A. Private GHCR | B. Checksum-verified archive (+ optional SSH signature) |
|---|---|---|
| Transport | `docker pull ghcr.io/<owner>/techi-api@sha256:…` | `scp` of `techi-api-<commit>-linux-amd64.tar` + manifest (+ `.sig`) |
| Integrity | registry digest (content-addressed) | SHA-256 in the manifest, image id checked after `docker load`; `ssh-keygen -Y` signature with the operator's key |
| New dependencies / accounts | GHCR private storage, a pull token on the VM (a credential) | none (OpenSSH is on both machines) |
| Cost | GHCR private storage quota/pricing unverified | none |
| Open decision | OD-10 | OD-10 |

**Recommendation:** B for 3.2b (no new credential on the VM, no cost); revisit A when
releases become frequent. Not chosen here: OD-10 stays open.

```bash
# CI or workstation (never the VM): build from a clean commit, scan THAT image, sign.
python3 tools/release/release.py build --out dist/ --platform linux/amd64 \
  --scan-with <verified grype> --grype-config <reviewed waivers as grype config>
python3 tools/release/release.py sign --manifest dist/<name>.manifest.json --key ~/.ssh/<release key>
# VM: verify (checksum + signature), load, check the loaded image against the manifest.
python3 tools/release/release.py verify --manifest <name>.manifest.json \
  --allowed-signers /etc/techi/release_signers --identity <operator> --load
# -> prints image_reference: sha256:<image id>  => TECHI_API_IMAGE in techi.env
```

The Security job `release-artifact` runs build → Grype scan of that image → remove → load →
verify on every push (never published, unsigned because CI holds no release key). `verify`
on the VM requires a valid signature, a recorded passing scan of the same image id and
`linux/amd64` (R5-D P2-3, P3-4); there is no unsigned or unscanned path for the VM.

## 4. Start order

`postgres` (healthy) → `migrate` (`db upgrade`, exit 0) → `api` (healthy: `livez`) → NPM
forwards to `api:8000`. `api` refuses to start when the schema is not at head (T-CMP-04), when
PostgreSQL is not configured (`MAQ_API_REQUIRE_POSTGRES=1`), or when no admin is enrolled /
inside the 24 h window (D-42). Readiness (`maq-api ready`) is a host command, not an HTTP
route: `docker compose exec -T api maq-api ready --json`.

## 5. Monitoring (R5-B7)

`techi-healthcheck` (timer: 5 min) checks containers, `pg_isready`, readiness (schema
revision), backup freshness, disk, memory/PSI and ERROR/CRITICAL lines in the api's JSON log.
Alerts go to the journal and `/var/lib/techi-ops/alerts.jsonl` on a state change. E-mail
delivery waits for OD-12. An external uptime monitor (3.2b) can only see `/api/v1/livez`.

## 6. Backups (R5-B5)

Every 6 h (`techi-backup.timer`): `pg_dump` + audit anchor and the api state snapshot land in
the tmpfs staging directory; `techi-backupctl seal` encrypts them to the public recipients,
verifies the manifest and ciphertext checksums, then removes the plaintext. The staging
directory is the env file's `TECHI_BACKUP_DIR`, checked for private mode, tmpfs and emptiness.
The optional off-VM copy uses the mounted `local-dir` backend. The runner uses the manifest
returned by its own seal step. The copy becomes visible under its timestamp directory after
verification. A failed step and its exit status appear in the systemd journal.

`techi-backupctl status --offsite` checks freshness and integrity at the destination.
`prune --offsite` previews retention for that layout and needs `--apply --confirm PRUNE` to
delete. Only verified sets count toward retention. The operator chooses off-VM storage and
retention under [OD-02](../docs/phase-3/DECISIONS.md#od-02). NPM has its own backup
procedure (D-53).

Wave 1 rehearsed the [isolated recovery path](runbooks/disaster-recovery.md#4-isolated-off-vm-restore-drill)
with a synthetic PostgreSQL backup and network-disabled local containers. The source
and restored row counts matched and the audit anchor verified. Production configuration
and the operator restore drill are **NOT VERIFIED** (A0 M-02/M-03).

## 7. What is still blocked

See docs/phase-3/R5B_SPRINT_REPORT.md (§13–14). In short: the VM is 1 GB (the preflight fails
below 3.5 GiB); PostgreSQL 18.7 is not pinned (eligible 2026-11-19/22); `age` and an S3 client
need D-06 approval; OD-10 and OD-12 are open; attaching NPM to `ingress` and its proxy host
are NPM work (separate approval); B-REH-1, B-REV-1, B-ADR-1 and the 3.2b authorization.
