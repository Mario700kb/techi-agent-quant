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
| `bin/techi-host-policy` | A2 local security candidates and account/credential metadata checks | writes candidate files only |
| `systemd/*` | unit and timer **templates** | not installed |
| `runbooks/*` | deploy (dry run), rollback, disaster recovery, TOTP enrolment (host; BLOCKED) | — |
| `host/docker-user-metadata.rules` | host rule template: containers cannot reach 169.254.169.254 | not applied |
| `research-worker/*` + `../compose.research-worker.yaml` | OD-09 production research worker (separate project `techi-research`): control-plane loop, input staging, sandbox limits; see `research-worker/README.md` | running on techi-bot since 2026-12-04 |
| `../tools/release/release.py` | build (+ scan) / sign / verify release archives | build refuses a dirty tree; verify needs SHA-256 + scan (signature optional, OD-38) |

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
# optional (OD-38): python3 tools/release/release.py sign --manifest dist/<name>.manifest.json --key ~/.ssh/<release key>
# VM: verify (checksum + scan; signature only when --allowed-signers/--identity are given), load, check the image.
python3 tools/release/release.py verify --manifest <name>.manifest.json --load
# -> prints image_reference: sha256:<image id>  => TECHI_API_IMAGE in techi.env
```

The Security job `release-artifact` runs build → Grype scan of that image → remove → load →
verify on every push (never published, unsigned because CI holds no release key). `verify`
on the VM requires the archive SHA-256, a recorded passing scan of the same image id and `linux/amd64` (R5-D P2-3,
P3-4); there is no unscanned path for the VM. Signing is optional since OD-38 (2026-12-04).

## 4. Start order

`postgres` (healthy) → `migrate` (`db upgrade`, exit 0) → `api` (healthy: `livez`) → NPM
forwards to `api:8000`. `api` refuses to start when the schema is not at head (T-CMP-04), when
PostgreSQL is not configured (`MAQ_API_REQUIRE_POSTGRES=1`), or when no admin is enrolled /
inside the 24 h window (D-42). Readiness (`maq-api ready`) is a host command, not an HTTP
route: `docker compose exec -T api maq-api ready --json`.

## 5. Monitoring (R5-B7)

`techi-healthcheck` (timer: 5 min) checks containers, `pg_isready`, readiness (schema
revision), backup freshness, disk, memory/PSI and ERROR/CRITICAL lines in the api's JSON log.
Alerts go to the journal and `/var/lib/techi-ops/alerts.jsonl` on a state change. Telegram is
the first channel, e-mail is deferred (OD-27); `techi-alert drain` delivers the outbox once the
operator configures a channel (BLOCKED until then; runbook `runbooks/alerting.md`, which also holds the external heartbeat
plan). An external uptime monitor (3.2b) can only see `/api/v1/livez`.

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

OD-02 authorizes the [temporary local mode](runbooks/disaster-recovery.md#temporary-local-backup-od-02)
at 03:00 UTC. The runbook covers the inventory, separate release-image recovery, timer and
capacity checks, five-day retention and dashboard status. Production activation requires approval.

Wave 1 rehearsed the [isolated recovery path](runbooks/disaster-recovery.md#4-isolated-off-vm-restore-drill)
with a synthetic PostgreSQL backup and network-disabled local containers. The source
and restored row counts matched and the audit anchor verified. Production configuration
is **NOT VERIFIED**; a restore of a real production set was never tested and is not required (OD-02, 2026-12-22).

### 6a. Application database role (AQ #13, A0 M-07; prepared, not deployed)

The API can connect as `techi_app` (no superuser, no DDL, no TRUNCATE, no UPDATE/DELETE on
append-only tables) instead of the owner role. `migrate` and `backup` keep the owner role.

1. Create `/etc/techi/secrets/techi_db_app_password`: 32+ characters `[A-Za-z0-9._~+/=-]`,
   owned by `10001:10001`, mode 0400.
2. `deploy/bin/techi-dbroles plan`, then `apply --password-file <file> --execute`, then
   `verify --password-file <file>`. The server receives a SCRAM verifier, never the password.
3. Add `-f compose.onprem.db-app-role.yaml` after `compose.onprem.mt5.yaml` to every compose
   command, including `TECHI_COMPOSE_OVERLAYS` for the healthcheck and the backup runner. Then
   run the API-only deploy.
4. Post-deploy: `techi-dbroles check-api` must report `ok: true`.
5. Rollback: drop the overlay and redeploy the api, which connects as the owner again. Then
   `techi-dbroles revert --execute`. Revert first sets NOLOGIN; if it fails, the role stays
   NOLOGIN until `apply` runs again.
6. After a restore (`pg_restore --no-privileges`), run `apply` and `verify` again before the API
   uses the restored database. After every migration, run `apply` again so new tables get grants.

`techi-dbroles lock-waits on|off --execute` sets or resets `log_lock_waits` with ALTER SYSTEM and
a configuration reload, without a restart.

## 7. Infrastructure access policy (A2 P0)

The local host-policy tool generates OpenSSH and sudoers fragments, plus an optional systemd
drop-in for retained remote management. It can check local Unix account separation and
credential file metadata. Production policy and effects are NOT VERIFIED. OD-03, OD-04 and
OD-05 remain open in [the decision register](../docs/phase-3/DECISIONS.md#od-03).

Keep the policy JSON and generated files in a private workstation directory outside Git. The
required policy keys are `agent`, `administrator` and `recovery` (three distinct account names)
and `management_networks` (one or more selected private IPv4 or ULA IPv6 CIDRs). When the
approved RMM approach retains the service, `remote_management` names its `service` unit,
dedicated non-login `account` and dedicated `state_directory`. Omit the object to generate only
the SSH and sudoers candidates.

```bash
deploy/bin/techi-host-policy render --policy "$policy" --output "$candidate"
deploy/bin/techi-host-policy check-accounts --policy "$policy"
deploy/bin/techi-host-policy check-credential --file "$credential_file" --owner-uid "$consumer_uid"
```

Run the account check in the isolated Linux rehearsal environment with matching account and group
assignments. The credential check inspects ownership, file type, link count, directory ancestry and
modes using filesystem metadata. Keep credential values in the approved file-backed store and
pass only the file reference to the service. Credential creation, rotation and revocation remain
operator-only under [governance](../docs/GOVERNANCE.md#7-operator-only-actions).

For an operator-approved change, validate the following on an isolated copy of the target
configuration before installation.

1. Keep an existing administrative session and a separately verified console recovery path. The
   recovery identity is outside the generated SSH and sudo policies.
2. Check the full staged sudo policy with `visudo -c -f`. A sudo include-directory entry needs a
   root-owned, mode `0440` file with a name free of dots. Use `sudo -l -U` to check effective
   privileges for the agent and both administrators. The agent rule accepts only the exact
   application status query, with normal sudo authentication. Check inherited grants and
   privileged group or socket access before relying on the restriction. Deploys use a separate
   operator-controlled path. [Sudoers manual](https://www.sudo.ws/docs/man/1.9.14/sudoers.man.pdf)
3. Stage the SSH fragment after global directives and review earlier matching blocks. Use
   `sshd -t` on the combined configuration and `sshd -T -C` for the agent and administrator
   from both permitted and denied source addresses, and for the recovery identity. Verify the
   site's approved key and MFA flow, including any keyboard-interactive PAM policy. Check a
   second login from a management client before closing the retained session.
   [OpenSSH configuration manual](https://man.openbsd.org/sshd_config)
4. If retaining RMM, verify the effective systemd unit in rehearsal with `systemd-analyze verify`.
   Review inherited privileged commands, writable mounts and sockets, supplementary groups,
   and ownership of paths managed by systemd.
   Verify enrollment, health and required vendor functions under the dedicated service account
   while a separate administrative path remains available. Keep the prior host configuration
   available for operator rollback.
   [systemd service execution manual](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec)

### OD-03/04/05 production execution proposal

Targeted read-only checks on 2026-11-29 confirmed SSH key access with sudo for the
current administrative identity, valid SSH and sudo configuration, and an active
RustDesk 1.4.6 root service. Package simulation selects RustDesk alone for removal.
Independent administrative recovery access is NOT VERIFIED. Targeted service,
package, process and container name checks did not identify TECHI RMM by name.
Its identity, need and remote-command capability remain NOT VERIFIED.

1. **Recovery first.** The operator opens the hypervisor console, signs in with
   the distinct recovery identity and proves sudo access. Keep that session and
   the current admin SSH session open. Verify a fresh admin SSH login through the
   approved management path. Save the current unit state, SSH and sudo configuration
   and a protected copy of the installed RustDesk package and recoverable settings.
2. **OD-03.** After exact action approval, run `systemctl disable --now rustdesk.service`
   and `apt-get remove rustdesk` after reviewing the resolver output. Confirm the
   package binaries and service are gone and repeat both recovery logins. If access
   fails, use the retained console. Reinstall the saved exact package, restore
   protected settings and restore the previous start state only with operator approval.
   Credential revocation or rotation is operator-only.
3. **OD-04.** The operator identifies the exact service and required monitoring
   functions. If monitoring is needed, disable remote shell, script execution and
   job dispatch in the actual controller, remove its command-capable permissions,
   and apply the existing hardening drop-in under a dedicated non-login account
   without sudo, privileged groups or socket access. Verify an authenticated health
   report and that a harmless command request is denied at the controller and host.
   If monitoring is unnecessary or cannot run without command capability, propose
   disabling the identified service. Roll back the drop-in and enrollment settings
   from the saved state only if command execution stays disabled, otherwise keep
   the service stopped pending the operator's decision.
4. **OD-05.** Approve the exact operational identity, public key, management CIDRs
   and sudo command. Create the distinct operator-approved non-privileged account
   with `useradd --create-home --shell /bin/bash <operational-account>` and install
   its operator-provided authorized key. Render the existing policy and review the
   exact staged files. The stock sudo command targets `techi.service`, which is
   absent on this VM. Adapt only the staged sudo fragment to the proposed
   `/usr/bin/systemctl is-active --quiet techi-backup.timer` probe. Preserve normal
   sudo authentication and deny all other root commands. Check first with
   `sshd -t`, `sshd -T -C`, `visudo -c` and `sudo -l -U`. Reload only SSH.
   Verify fresh operational and admin logins, recovery console access, a denied
   off-network login and a denied unrelated sudo command. Only then retire the
   superseded agent privilege grant. If verification fails, restore the saved
   fragments from the console, validate and reload SSH, and disable the new account.

## 8. What is still blocked

See docs/phase-3/R5B_SPRINT_REPORT.md (§13–14). In short: the VM is 1 GB (the preflight fails
below 3.5 GiB); PostgreSQL 18.7 is not pinned (eligible 2026-11-19/22); `age` and an S3 client
need D-06 approval; OD-10 and OD-12 are open; attaching NPM to `ingress` and its proxy host
are NPM work (separate approval); B-REH-1, B-REV-1, B-ADR-1 and the 3.2b authorization.
