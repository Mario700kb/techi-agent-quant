# Cloud Operations: Backup, Recovery, Monitoring, Release (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14); nothing configured, enabled or
  sent.** Operator approvals applied: OD-6 (encrypted off-site backups **plus** Linode VM
  snapshots) and OD-7 (email alerts). Decisions: [D-38](DECISIONS.md#d-38),
  [D-39](DECISIONS.md#d-39), [D-43](DECISIONS.md#d-43).

---

## 1. Targets

| Target | Proposed | Achieved by | Assumptions / cost |
|---|---|---|---|
| **RPO** (max data loss) | **6 hours** for the database | `pg_dump` every 6 h → age-encrypted → Object Storage | Object Storage $5/month. Data at risk between dumps: paper trades, new analysis runs, audit events, configuration changes. Market candles are re-fetchable |
| RPO (tighter, later) | ≤ 15 min | WAL archiving (pgBackRest or WAL-G) to Object Storage | adds one tool and a restore procedure; justified once paper history matters |
| **RTO** (time to service) | **4 hours** (full VM loss) | documented rebuild: new VM → hardening → compose → restore dump → KEK → DNS | the operator follows the runbook; DNS TTL 300 s; images available in the registry or a local `docker save` archive |
| RTO (app/config error) | **30 min** | image rollback by digest; schema downgrade; restore of the latest dump | previous images kept on the VM |
| RTO (MT5 link) | best effort | Windows host restart; ZeroTier reconnect (D-54) | depends on the Windows host |

These are **proposed targets, not guarantees.** An untested backup does not count: no RPO or
RTO is claimed until the matching restore drill passes (§3). The snapshot layer (§2.3) has
its own, separately measured recovery and is never counted toward the database RPO.

## 2. Backups

### 2.1 Database (primary)

- Host systemd timer (`techi-backup.timer`, `OnCalendar=*-*-* 00/6:15:00`, `Persistent=true`)
  runs `docker compose run --rm backup`.
- The `backup` container: `pg_dump --format=custom --compress=zstd` as `techi_backup`
  (read-only) into `tmpfs /work` → `age -r <public key>` → upload to the Object Storage bucket
  `techi-backups-<region>` under `db/YYYY/MM/DD/techi-<UTC timestamp>-<revision>.dump.age`,
  together with a manifest (size, SHA-256 of the ciphertext, schema revision, image digest).
- **Encryption:** age with an X25519 recipient. The **public key** is on the VM; the
  **private key** is held offline by the operator (password manager + a printed copy), so a
  compromised VM can write backups but cannot read old ones. (`age` is a new tool in the
  backup image; approval at 3.2. GPG is the alternative.)
- **Bucket key:** scoped to that one bucket with write/list permissions where Object Storage
  access keys support bucket scoping (verify in 3.2b). Object versioning/lifecycle per the
  Object Storage features available in the region (to verify).
- **Retention:** 6-hourly for 7 days, daily for 35 days, monthly for 12 months, applied by
  the backup job (list + delete by prefix date). At the expected DB size (< 3 GB/year
  uncompressed), storage stays within the 250 GB included.
- Success or failure → `system_events` + a heartbeat ping to an external dead-man's-switch
  (for example a free healthchecks service; optional, third-party). Failure or a missing ping
  for 13 h → alert.

### 2.2 What else is backed up

| Item | How | Where |
|---|---|---|
| KEK (`kek_vN`) | `maq-api secrets export-recovery` (passphrase-wrapped) at creation and after each rotation | **offline**, separate from DB backups (password manager entry) |
| age private key | at creation | offline (password manager + paper) |
| Infrastructure config (`compose.yaml`, `Caddyfile`, systemd units, ZeroTier network ID and member list with static IPs, no identity secrets; D-54) | in Git (repository) | GitHub |
| `/opt/techi/.env` (non-secret) | documented template in Git; values in the runbook | Git + operator notes |
| Other infrastructure secrets (DB passwords, session key, S3 keys, ZeroTier identity: re-join and re-authorize) | regenerable: rotate on rebuild instead of backing up, except the session key (rotating it just logs everyone out) | — |
| NPM state (`npm_data`: proxy-host config, its admin account, SQLite; D-53) | **backed up** with the encrypted backup: NPM's configuration is not in Git. The proxy-host settings are also written in the 3.2b runbook | Object Storage + runbook |
| TLS certificates (`npm_letsencrypt`) | not backed up (re-issued by ACME; mind rate limits) | — |
| Kill-switch state volume | recorded in the cutover/deploy report; recreated on restore | — |

### 2.3 Linode VM snapshots (approved additional layer, OD-6)

**Reconciliation.** The 3.1B review recommended leaving the Linode Backups add-on disabled,
because its snapshots hold the KEK and the database together. At closure the operator
approved **both** layers: encrypted off-site dumps **plus** VM snapshots. The risk analysis
below stays, and the layer is enabled in 3.2b with these controls. Nothing is enabled in
3.1B.

**What the service is** (Akamai techdocs, Backup service, updated 2026-11-04): $5/month on
the 4 GB plan ($10 on 8 GB). It keeps up to four backups: three automatic (daily
< 24 h, weekly < 7 d, biweekly 8–14 d old) plus one manual snapshot that stays until the next
manual snapshot. Retention follows that fixed scheme and is not configurable. It is a
**file-level** copy (not block-level) of unencrypted ext3/ext4 disks. Restores go to a new or
existing Linode in the same account. **Deleting the Linode also deletes its backups.**

| | Off-site encrypted dumps (§2.1) | Linode VM snapshots |
|---|---|---|
| Role | **authoritative** database recovery | fast whole-VM recovery (OS, Docker, config, certificates, volumes) |
| Contains | the database only (logical dump); **no KEK** | the whole disk: Postgres data files, **KEK and every host secret**, ZeroTier identity, local pre-snapshot dump |
| Encryption | age, offline private key | none by TECHI; Linode-managed storage |
| Independence | separate service (Object Storage); survives VM deletion; readable without the Linode VM | same Linode account; **deleted with the Linode**; restore only to a Linode |
| Who can read it | only a holder of the offline age key | anyone who can restore it within the Linode account |
| DB consistency | consistent by construction (`pg_dump`) | file-level copy of live Postgres files can be **unclean** (Linode warns about databases during transactions). Use the local pre-snapshot dump instead (below) |
| Retention | 7 × 6-hourly, 35 daily, 12 monthly | fixed: daily, weekly, biweekly + 1 manual |
| RPO contribution | 6 h (target, after drill D1) | not counted for the database; ≤ 24 h for host state (after drill D6) |

**Making snapshots useful for the database.** Following Linode's own guidance ("routine dumps
of your database to a file on the filesystem"), a host timer runs `pg_dump --format=custom`
into `/var/lib/techi/snapshot-dump/latest.dump` (root:root 0600) **one hour before** the
chosen two-hour backup window, keeping only the latest file. On a snapshot restore,
Postgres is re-initialised from that dump rather than trusted from its copied data files. The
dump has the same sensitivity as the data files already in the snapshot, so it adds no new
exposure class. It does use disk space (CLOUD_TEST_MATRIX T-OPS-01 measures it).

**Linode account compromise.** A compromised Linode account can restore a snapshot to a new
Linode and read the KEK and the database together, i.e. **decrypt every stored credential**.
It can also delete the VM and its snapshots. Controls:
- TOTP 2FA on every Cloud Manager login. The Linode scratch code is stored offline (losing
  it means a phone-based Support recovery).
- No Akamai Control Center SSO login: Linode documents that SSO sessions ignore the Linode
  password/2FA settings.
- Security questions and a verified phone set.
- No additional users unless needed. Any extra user gets restricted roles (no Linodes
  read-write, no billing).
- Personal access tokens only with per-product scopes and an expiry; **none stored on the
  VM**.
- Login notifications: none were found in Linode's documentation (2026-11-14), so the
  operator checks the account's login history monthly as part of the drill calendar.
- Blast radius: read-only exchange keys (D-10), AI keys with vendor-side budgets, DEMO-only
  MT5, and the gateway token valid only inside the ZeroTier network (D-54).
- After a suspected compromise: CLOUD_SECURITY §4.3 replacement (rotate source credentials,
  not only the KEK), a new ZeroTier identity (deauthorize the old member), new DB passwords, and restore from an **off-site**
  dump verified with the offline key.

**Snapshot access and retention rules.** Snapshots are restored only by the operator,
manually, into a **new** Linode, never over the running one. The manual snapshot slot is
taken before risky maintenance (major Postgres upgrade, OS release upgrade) and labelled with
the date and the reason. Snapshots are never shared, exported or downloaded to a workstation.
If a "download a local copy" feature exists (listed in the docs, not verified), it is not used.

### 2.4 Later: point-in-time recovery

pgBackRest/WAL-G with `archive_mode=on` to Object Storage gives PITR (RPO minutes). It needs
a base-backup schedule, a WAL retention policy and its own restore drill. It is planned for
3.8 if the operator wants RPO < 6 h.

## 3. Restore and drills

| Drill | When | Procedure | Pass criteria |
|---|---|---|---|
| D1 dump restore | 3.2b exit, then monthly | fetch the latest object → `age -d` (operator's key, on the operator's machine or a temp container) → `pg_restore` into a scratch Postgres (compose.dev) → `maq-api db current` → row counts and `audit verify-config` | counts = the manifest; audit chain valid; revision matches |
| D2 full rebuild | 3.8 (and yearly) | new VM in the same region from the runbook → restore → place the KEK → `secrets status` → join ZeroTier and authorize the new member on the VM's static IP → DNS switch | service back within the RTO; every credential decrypts; MT5 link up |
| D3 image rollback | every release rehearsal (3.2+) | deploy N, roll back to N-1 by digest | `/runtime` shows N-1; tests green |
| D4 migration rollback | each migration-bearing release | upgrade → downgrade on a restored copy | round-trip clean, data intact |
| D5 KEK recovery | 3.3 exit | on a scratch DB: delete the KEK file → `import-recovery` → `secrets status` | every row decrypts |
| D6 snapshot restore | 3.2b exit, then quarterly | restore the latest automatic backup to a **new, temporary** Linode with no public firewall rules (SSH from the operator only) → bring up Postgres from `snapshot-dump/latest.dump` → `maq-api db current`, counts, `secrets status` → **delete the temporary Linode** | host state and DB recovered; timing recorded as the snapshot-layer RTO; temporary VM deleted (no extra copy of the KEK left running) |

## 4. Upgrades

- **OS:** unattended security updates; monthly maintenance window for reboots (kernel), with
  a pre-reboot backup.
- **Docker Engine:** from Docker's apt repo, upgraded in the window; `live-restore` keeps
  containers running across daemon restarts.
- **Postgres minor:** new digest, `docker compose up -d postgres` after a backup.
  **Major:** dump/restore into a new volume (`pg_upgrade` is not used with the official image
  flow), validated like §5.2 of CLOUD_DATABASE_MIGRATION, old volume kept until accepted.
- **Edge proxy (NPM, D-53):** bump the pinned version and digest after the image scan passes.
  Export a copy of `npm_data` first, then re-check T-WEB-01/05 and T-PROXY-02/03 after the update.
  Caddy (local/CI only): digest bump after `caddy validate` in CI.
- **App:** DOCKER_TOPOLOGY §6.

## 5. Monitoring and alerting

| Signal | Source | Threshold → alert |
|---|---|---|
| VM CPU, network, disk I/O | Linode Cloud Manager graphs + Linode notification thresholds (email) | CPU > 90 % for 30 min; outbound transfer > 80 % of quota |
| Disk usage | host timer script (`df`) → app system event + email via the alert path | > 70 % warn, > 85 % critical |
| Memory / OOM | host script (`free`, `journalctl -k | grep -i oom`) | steady > 70 %; any OOM kill |
| Container health | Docker health status (`docker ps --filter health=unhealthy`) by a host timer | unhealthy > 2 min |
| External liveness | external uptime monitor → `https://<domain>/api/v1/livez` | 2 consecutive failures |
| Backup heartbeat | dead-man's-switch ping after each successful backup | none for 13 h |
| App health | authenticated `/health` + Infrastructure page: DB, engines, Binance WS state, MT5 link, provider readiness, credential store state, last backup | shown in the UI; CRITICAL events trigger the alert path |
| ZeroTier (D-54) | `zerotier-cli info` (ONLINE) and `zerotier-cli peers` (gateway seen; path DIRECT/RELAY) | gateway not seen > 3 min → `tunnel_down`; RELAY only → warning |
| Cert expiry | NPM renews automatically (D-53); check `notAfter` weekly | < 14 days |
| Security | `auth.log` failed SSH, app login failures, rate-limit hits | spikes raise CRITICAL events |

### 5.1 Email alerting (approved, OD-7)

**Two independent paths**, so that "everything is down" is still noticed:

| Path | Detects | Sends via |
|---|---|---|
| **A. Host alert agent** (`techi-alert`, systemd timer every 60 s on the VM; a small script, not a container, using the host's Docker CLI, so **no Docker socket inside any container**) | everything while the VM is up | the email provider's HTTPS API |
| **B. Off-VM** | VM down, network down, agent dead | (1) an external uptime monitor on `https://<domain>/api/v1/livez` with email notifications; (2) the backup heartbeat (dead-man's switch) emails when pings stop; (3) Linode's own account emails (maintenance, host issues, metric thresholds) |

**Alert catalogue** (each has a stable key for de-duplication):

| Alert | Key | Check (path A unless noted) | Severity |
|---|---|---|---|
| API unavailable | `api.down` | `/livez` through the edge proxy (NPM) fails 3× in a row; or `api` container unhealthy > 2 min. Path B covers VM-wide outages | critical |
| PostgreSQL failure | `db.down` / `db.errors` | `pg_isready` via `docker compose exec postgres` fails 3×; or the api records `database_unavailable`; or container restarts > 3 in 10 min | critical |
| Backup failure | `backup.failed` / `backup.missing` | non-zero exit of the backup unit; no successful manifest for 13 h (path B heartbeat also fires); snapshot-dump timer failure | critical / warning |
| Disk space | `disk.warn` / `disk.crit` | root filesystem > 70 % / > 85 %; Docker data dir growth > 5 GB/day | warning / critical |
| Critical security event | `security.<event>` | api outbox events: lockout bursts, `admin_network_required` denials, TOTP/password resets, KEK unavailable or decryption failure, Binance permission violation, audit-chain verification failure; host: sshd accepted login from a non-allowlisted source, `wg` peer added/removed | critical |
| MT5 gateway disconnection | `mt5.unreachable` / `mt5.tunnel_down` | api outbox: MT5 engine `unreachable`/`rejected` for > 5 min during market hours; host: ZeroTier gateway peer not seen > 3 min | warning (critical after 30 min) |
| Binance data freshness | `binance.stale` | api outbox: any configured symbol not `fresh` for > 5 min while `exchangeInfo.status = TRADING`, or WS down with REST fallback failing | warning (critical after 30 min) |
| Cert expiry, memory/OOM, CPU steal | `tls.expiry`, `host.oom`, `host.steal` | §5 table thresholds | warning |

**How app alerts reach the agent.** The api appends JSON lines (key, severity, UTC
timestamp, short summary with no secret, PII or token) to
`/var/lib/techi/state/alerts/outbox.jsonl`. The agent reads it with a cursor on the host. The
api therefore needs **no mail credential and no network path for alerts**, and the agent
needs no database or API credential.

**Delivery provider.** A transactional email service with an HTTPS sending API (for example
Postmark, Amazon SES, Mailgun, Brevo or SendGrid; the operator chooses at 3.2b, and pricing is
not verified here; free or low tiers usually cover alert volume). Reasons:
- Linode restricts outbound SMTP ports 25/465/587 on **some new accounts** until Support
  lifts it after a review (Akamai techdocs "Send email"). An HTTPS API on 443 avoids that
  dependency.
- A self-hosted mail server is out of scope.

If the operator prefers SMTP submission (587/STARTTLS), the Support unblock is a 3.2b task.
A sending domain/subdomain (`alerts.<domain>`) is set up with SPF, DKIM and DMARC.

**Credential protection.** A provider API key restricted to **sending only** (no account,
domain or template management where the provider supports scoping), limited to the alert
sender address. It is stored as `/etc/techi/secrets/alert_mail` (root:root 0400), read only
by the agent (which runs as a dedicated system user, `techi-alert`, with group access to
that file). It is never in env, Compose files, containers, Git or logs. It is rotated yearly
and after any suspected compromise (D-44 replacement procedure).

**Rate limiting and de-duplication.**
- One email per key when it fires, then a reminder every 6 h while active, then one
  "resolved" email.
- Global cap of 20 emails/hour. Beyond that, a single digest email per hour lists the
  suppressed keys.
- Flapping keys (> 4 transitions/hour) are held until stable for 15 min.
- Provider rate-limit responses (429) are respected with backoff.

**Delivery failures.**
- Alerts are free, so unlike paid AI calls they **may be retried**: exponential backoff
  1 min → 30 min for 24 h, spooled to `/var/lib/techi-alert/spool/`.
- A failed send is itself recorded (`alert.delivery_failed` in the journal and the
  Infrastructure page).
- A **daily heartbeat email** ("TECHI alert channel OK", at 08:00 operator time) proves the
  path works: its absence is the operator's signal that email delivery is broken.
- Path B's uptime monitor and heartbeat do not depend on the VM's email provider.

**Test procedure** (3.2b; nothing is sent in 3.1B):
1. `techi-alert test --to operator`: one test email; verify arrival, SPF/DKIM/DMARC pass, not
   in spam.
2. On the staging stack, trigger each catalogue alert synthetically:
   - stop `api` (`api.down`); stop `postgres` (`db.down`);
   - run the backup with a wrong bucket (`backup.failed`);
   - lower the disk threshold temporarily (`disk.warn`, without filling the disk);
   - write a synthetic security outbox line (`security.test`);
   - stop ZeroTier on Windows (`mt5.tunnel_down`);
   - block Binance egress with a temporary `DOCKER-USER` rule (`binance.stale`).
   Verify the email, the de-duplication, the reminder and the "resolved" message.
3. Break the provider key → verify spooling, the `alert.delivery_failed` record and
   delivery after the fix.
4. Stop the agent → verify the external monitor and the backup heartbeat still email.
5. Record the results as T-ALERT-01..08.

**Log rotation:** Docker `json-file` with `max-size=10m`, `max-file=5` per container;
journald `SystemMaxUse=500M`; no application log files inside containers. Logs are redacted
at the source (`maq_api.redaction`); access logs drop `Cookie`, `Authorization` and
`X-CSRF-Token`.

## 6. Runbooks to write (Phase 3.2–3.3)

`docs/operations/cloud-provisioning.md` (VM, firewall, hardening, Docker, DNS),
`cloud-deploy.md` (release/rollback), `cloud-backup-restore.md` (drills D1–D5),
`credential-store.md` (cloud KEK lifecycle; replaces the keyring version planned in 3.1),
`zerotier-mt5.md` (D-54: network, members and static IPs, controller 2FA, `zt*` filter, Windows firewall, gateway TLS pin, identity rotation), `incident-response.md`
(suspected compromise: revoke sessions, rotate KEK/keys/tokens, rotate exchange and AI keys at
the vendors, restore from a known-good backup).

## 7. CI/CD and release governance

### 7.1 Branches and approvals

- Development on `techi/development`; `main` protected (branch protection set by the
  operator in GitHub: PR required, status checks required, no force-push, no direct push).
- Merge to `main` only through a PR with green CI and the operator's approval. **No PR, push or
  merge is made in Phase 3.1B.**
- **No automatic production deployment.** CI builds and scans images; deployment is a manual
  operator action (DOCKER_TOPOLOGY §6) with an explicit approval recorded in the release
  notes.

### 7.2 Pipeline (additions to `.github/workflows/ci.yml`)

| Job | Content | Gate |
|---|---|---|
| existing lint / tests (Ubuntu 3.11, 3.13; Windows 3.13) / dashboard | unchanged | required |
| `postgres` | service container (pinned digest) → `MAQ_TEST_POSTGRES_URL` set → migration round-trip + API tests on PG | required |
| `migrations` | `alembic upgrade head` → `downgrade base` → `upgrade head` on SQLite and PG; `alembic check` for model/migration drift | required |
| `security-python` | dependency audit of `uv.lock` (`pip-audit`, locked in the dev group, on the exported requirements) | required (high/critical) |
| `security-node` | `npm audit --omit=dev --audit-level=high` | required |
| `secrets` | secret scan of the diff/history (`gitleaks` release binary, checksum-verified; not `gitleaks-action`, which has a proprietary EULA) | required |
| `sast` | ruff `S` (bandit) rules on new packages | advisory → required after triage |
| `image` | `docker buildx build` api + backup (no push on PRs); reproducibility check (build twice, compare digests, or `SOURCE_DATE_EPOCH`); image file scan (T-IMG-03); container scan (**Grype** via `anchore/scan-action` pinned by commit SHA; Trivy is not recommended after the March 2026 `trivy-action` tag compromise, CVE-2026-33634) | required (critical); SBOM artifact (BuildKit `--sbom=true`) |
| `compose` | `docker compose config -q`; `caddy validate` on the Caddyfile (local/CI proxy; the cloud edge is NPM and its config is not in Git, D-53) | required |
| `release` (tags only, manual approval environment) | push images to the registry, record digests in the release notes | operator approval |

Every third-party action stays pinned by SHA (existing practice); Dependabot also covers the
`docker` ecosystem (base image digests).

### 7.3 New tools needing approval (Phase 3.2)

The exact 3.2a list, with versions, licences and risks, is in
[DEPENDENCY_REVIEW_3_2A §2](DEPENDENCY_REVIEW_3_2A.md) (**approved 2026-11-15**, P3; pinning and verification still required before use):
- `pip-audit`;
- the `gitleaks` binary;
- Grype (`anchore/scan-action`);
- the built-in `docker buildx`;
- the `postgres` service image.

For 3.2b: `age` and an S3 client in the backup image (for example `rclone` or the AWS CLI),
the NPM image (D-53; replaces the Caddy image on the VM), the email provider and the uptime monitor. The same metadata conditions as D-06 apply: latest version,
advisories checked on the day, no release younger than 7 days, pinned by digest/SHA.

### 7.4 Release checklist

1. CI green on the tag commit; image digests recorded.
2. Migration notes: revisions added, additive check, downgrade tested (D4).
3. Backup taken and verified (manifest present).
4. Operator approval recorded.
5. Deploy (DOCKER_TOPOLOGY §6); verify `/livez`, `/health`, `/runtime` commit and revision.
6. Rollback plan in the notes: previous digest, downgrade target.
