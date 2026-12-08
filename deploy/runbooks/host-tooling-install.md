# Host tooling: make git the single source for the production VM's ops scripts (P0-02)

Status: **prepared, NOT executed. Operator-only, requires written approval** for each tier (AGENTS.md: any change on the
production VM beyond read-only checks). Nothing here touches a trading lock, the database, a container or an image.
Evidence of the 2026-12-08 comparison: sha256 of every file under the host's ops directory against `deploy/` at
`techi/development` (restricted host listing kept outside Git).

The ops scripts live in the host's ops directory (`deploy/bin`, `deploy/techi_ops`, `deploy/host`, `deploy/runbooks`,
`deploy/systemd`, `deploy/research-worker`). The `techi-deploy`, `techi-healthcheck`, `techi-backupctl` entry points import
the modules next to them, so the host runs exactly the files in that directory.

## 1. Findings (sha256, first 8 characters; `-` = absent)

| File | Host | Git | Verdict |
|---|---|---|---|
| `techi_ops/deploy.py` | 60a9bc9e (installed 2026-12-08, Tier 1) | 60a9bc9e | **SAME**. Was 091ee504 (behind); installed with v03.12.8-rc1, rollback copy `deploy.py.pre-20261208T190535Z`. |
| `techi_ops/monitor.py` | de46274c | 78dd1f85 | Host = git minus exactly the `--backup-full` hunks (the earlier "non-git" variant 47b2616c was fad3846 plus the sandbox_image hunk, which git has had since 8ea9aa5). No host-only logic. Install only with Tier 2 (it calls the newer `backup.py`). |
| `techi_ops/backup.py` | cb48bb9a | b393b320 | **BEHIND** (git = 73e8125 + offsite, local-policy and full-backup support). No host-only logic. Tier 2. |
| `techi_ops/full_backup.py`, `host_policy.py`, `bin/techi-host-policy` | - | in git | Not installed. Tier 2. |
| `bin/techi-backup-run` | c2ac4b8a | f5807e29 | **BEHIND** (git adds modes `local`/`full`, off-VM mount, failure step report; default mode stays `legacy`). Tier 2. |
| `host/techi-external-api-firewall` | efeb564c | efeb564c | **HOST-ONLY until this change**: running in production (unit enabled and active) but only on an archived branch. Brought into git byte for byte (script and unit, with tests). Nothing to install. |
| `host/techi-external-api-firewall.service` | 8a47de09 (installed unit) | 8a47de09 | same as above |
| `research-worker/*` (host copy) | 70fbe039 (`research_worker.py`) | 3c900640 | **DEAD COPY**: since v03.12.4 the worker code is baked into the image and nothing mounts this directory. Do not refresh it; optional retirement in section 6. |
| `README.md`, `runbooks/*.md` (3), `systemd/techi-backup.service`, `systemd/techi-tmpfiles.conf`, `research-worker/README.md` | old | newer | Documentation or comment-only drift. The installed units under the systemd directory (tmpfiles, healthcheck, prune, edge/egress/NPM firewall, launcher, lifecycle) already equal git except comment lines. No install. |
| `bin/techi-backupctl`, `techi-dbroles`, `techi-deploy`, `techi-healthcheck`, `techi-preflight`, `techi-restore-promote`, `techi_ops/common.py`, `dbroles.py`, `preflight.py`, `promote.py`, `host/techi-research-launcher`, `techi-terminal-lifecycle`, `techi-edge-firewall`, `techi-mt5-egress-firewall`, their units, `config/*`, `research-worker/limits.json`, `merge_histdata.py`, `stage_inputs.py` | equal | equal | **SAME** |
| Files ending `.pre-*` (about 20: operator backups of earlier installs) | present | - | Rollback copies, not drift. Keep. |

**Re-diff 2026-12-08 evening** (sha256 of the 42 non-`.pre-*`, non-`.pyc` files under the host's ops directory against
`techi/development` at `8c9c7a7`; 18 operator `.pre-*` rollback copies ignored): `bin/*` except `techi-backup-run`,
`techi_ops/*` except `backup.py` and `monitor.py` (deploy.py now included), `config/*`, `host/techi-external-api-firewall`,
`host/techi-research-launcher`, `host/techi-edge-firewall`, `host/techi-mt5-egress-firewall`, `research-worker/limits.json`
and the tmpfiles and timer units are **identical**. Content differences that matter: exactly `techi_ops/backup.py`
(62 lines removed, 330 added), `bin/techi-backup-run` (14 removed, 81 added), `techi_ops/monitor.py` (4 removed, 13 added;
only the `--backup-full` hunks, **no host-only logic**). Files in git but not installed: `techi_ops/full_backup.py`,
`techi_ops/host_policy.py`, `bin/techi-host-policy`, the three `config/*.example` and new runbooks (Tier 2, or documentation).
Documentation or comment-only: `README.md`, three runbooks, `research-worker/README.md`, `research-worker/research_worker.py`
(dead copy), `systemd/techi-backup.service` (two comment lines), the installed `techi-backup.service.d/onprem.conf`
(the git copy adds comments). The installed units under `/etc/systemd/system` (backup prune service and timer, backup timer,
healthcheck, firewalls, launcher, terminal lifecycle service and path, tmpfiles) equal git except the two comment-only
files above; `techi-agent.service` is host-only by design (P0-03, never read). **Gap list: none beyond Tier 2.**

Host-only logic that is not in git: **none remains** after the firewall script and unit are committed. The drift is the host
being older than git in the backup tooling and `deploy.py`.

## 2. Build the manifest (operator workstation, clean checkout of the release commit)

```sh
STAGE=$(mktemp -d)
git -C <clean-clone> archive <release-commit> deploy | tar -x -C "$STAGE"
(cd "$STAGE/deploy" && find bin techi_ops host -type f ! -name '*.pyc' | LC_ALL=C sort | xargs shasum -a 256 > "$STAGE/manifest.sha256")
```

Show the host's current state against it at any time (read-only, prints names only):

```sh
ssh <host> 'cd <ops-dir>/deploy && sudo find bin techi_ops host -type f ! -name "*.pre-*" ! -name "*.pyc" | LC_ALL=C sort | xargs sudo sha256sum' \
  | diff - "$STAGE/manifest.sha256"
```

Expected before any install: the Tier 1 and Tier 2 files differ, plus files absent on the host. Expected after Tier 1
and Tier 2 and the archived firewall files being identical: **no output**.

## 3. Tier 1: `deploy.py` only (read-only tooling; no service, unit or timer depends on it)

`deploy.py` imports only `common.py`, which is identical. Run in a window with no release in progress.

```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
scp "$STAGE/deploy/techi_ops/deploy.py" <host>:/tmp/deploy.py.new          # then, on the host:
sudo cp -p <ops-dir>/deploy/techi_ops/deploy.py <ops-dir>/deploy/techi_ops/deploy.py.pre-$STAMP
sudo install -m 0644 -o root -g root /tmp/deploy.py.new <ops-dir>/deploy/techi_ops/deploy.py
sudo sha256sum <ops-dir>/deploy/techi_ops/deploy.py            # must equal the manifest line for techi_ops/deploy.py
sudo rm /tmp/deploy.py.new
sudo <ops-dir>/deploy/bin/techi-deploy --help | head -3         # lists apply, observe, verify-worker
sudo <ops-dir>/deploy/bin/techi-deploy verify-worker            # read-only; expect "OK ... no mount ... matches the image label"
```

Acceptance: the sha matches, `verify-worker` prints OK. The release record `release.json` and `release-<label>.json`
(with `tooling_sha256`) appear in the ops state directory after the NEXT `techi-deploy apply --execute`; check then that the
tooling hashes equal the manifest.

Rollback: `sudo install -m 0644 <ops-dir>/deploy/techi_ops/deploy.py.pre-$STAMP <ops-dir>/deploy/techi_ops/deploy.py`
and confirm the old sha (091ee504).

## 4. Tier 2: backup tooling set (install together with the P0-08 decision, never alone)

Files, installed as one set: `techi_ops/backup.py`, `techi_ops/full_backup.py`, `techi_ops/monitor.py`,
`techi_ops/host_policy.py`, `bin/techi-host-policy`, `bin/techi-backup-run`. Why together: the new `monitor.py` calls the
new `backup.py` signature; `backup.py` imports `full_backup.py`. The default backup mode stays `legacy`, so the running
backup cycle behaves as before until the operator sets an explicit mode in the stack environment (P0-08).

Dependency facts (read from the code, so the install can be staged in two steps if the operator prefers):
`backup.py` imports `full_backup.py` only inside the `full-run` command; `monitor.py` needs the newer `backup.py`
(keyword arguments of `status`), but the newer `backup.py` works with the old `monitor.py`; `host_policy.py` and
`techi-host-policy` are standalone and unrelated to backups. The **minimum set for the QNAP off-VM copy (P0-08)** is
`techi_ops/backup.py` + `bin/techi-backup-run`: only these two add the off-VM mount guard, `upload --mount`,
`status --offsite` and `prune --offsite`. The host's installed `backup.py` uploads to a plain directory without a mount
guard, so **`TECHI_OFFSITE_DIR` must not be set before this install** (an unmounted share would fill the local disk).
`full_backup.py` refuses to run when an off-VM setting is present (full mode and off-VM copy are mutually exclusive in
this code); the host stays in the default `legacy` mode.

Offline check first (workstation): `uv run pytest tests/test_backupctl.py tests/test_full_backup.py tests/test_healthcheck.py tests/test_host_policy.py tests/test_deploy_kit.py -q`.

On the host, in a window right after a successful backup cycle (`systemctl list-timers 'techi-backup*'`):

```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
cd <ops-dir>/deploy
for f in techi_ops/backup.py techi_ops/monitor.py bin/techi-backup-run; do sudo cp -p $f $f.pre-$STAMP; done   # files that exist
# stage the six files in /tmp/tier2 (scp), then:
for f in techi_ops/backup.py techi_ops/full_backup.py techi_ops/monitor.py techi_ops/host_policy.py; do
  sudo install -m 0644 -o root -g root /tmp/tier2/$f $f; done
sudo install -m 0755 -o root -g root /tmp/tier2/bin/techi-backup-run bin/techi-backup-run
sudo install -m 0755 -o root -g root /tmp/tier2/bin/techi-host-policy bin/techi-host-policy
sudo sha256sum -c <(grep -E ' (techi_ops/(backup|full_backup|monitor|host_policy)\.py|bin/techi-(backup-run|host-policy))$' /tmp/tier2/manifest.sha256)
sudo bin/techi-backup-run                      # dry run by default: prints the planned steps, changes nothing
sudo systemctl start techi-healthcheck.service && sleep 15 && systemctl show techi-healthcheck.service -p Result    # Result=success
sudo bin/techi-backupctl status --dir /var/backups/techi --max-age-hours 7                                          # fresh and intact
```

Acceptance: sha256 equal, dry run lists the same legacy steps, the healthcheck run is `success` with the `backup` and
`sandbox_image` checks ok. The next scheduled backup cycle succeeds (`journalctl -u techi-backup.service`).

Next: the off-VM copy is configured only afterwards, in `deploy/runbooks/disaster-recovery.md` section 3a (step 2 onward).

Rollback: copy each `.pre-$STAMP` back over its file (delete the three files that did not exist before: `techi_ops/full_backup.py`,
`techi_ops/host_policy.py`, `bin/techi-host-policy`), then run the healthcheck again.

## 5. Not installed on purpose

`config/*.example`, `systemd/*.conf` examples, `host/techi-terminal-tls`, the three newer runbooks and the units whose
installed copy already equals git. Comment-only drift in `systemd/techi-backup.service` needs a `daemon-reload` and
changes no behaviour: leave it until the unit is next changed for a real reason.

## 6. Optional: retire the dead `research-worker` copy (separate approval, after the next release)

```sh
grep -rl 'deploy/research-worker' <ops-dir>/compose*.yaml <ops-dir>/*.env 2>/dev/null     # expect no output
sudo <ops-dir>/deploy/bin/techi-deploy verify-worker                                       # OK first
sudo mv <ops-dir>/deploy/research-worker <ops-dir>/deploy/research-worker.retired-$STAMP    # undo: mv back
```

Never copy worker code to the host again; the worker is deployed only as an image (`deploy/research-worker/README.md`).

## 7. After install

Re-run the section 2 diff, record the manifest hash and the result in the next deployment record, and update the
roadmap P0-02 line. From then on every release that changes `deploy/bin`, `deploy/techi_ops` or `deploy/host` includes
this manifest step.
