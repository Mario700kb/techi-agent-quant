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
| `techi_ops/monitor.py` | de46274c | 5540e2c6 (was 78dd1f85; Wave 4 adds `backup_offsite`) | Host = git (78dd1f85) minus exactly the `--backup-full` hunks (the earlier "non-git" variant 47b2616c was fad3846 plus the sandbox_image hunk, which git has had since 8ea9aa5). No host-only logic. Install only with Tier 2 (it calls the newer `backup.py`). |
| `techi_ops/backup.py` | cb48bb9a | 1ae345c0 (was b393b320) | **BEHIND** (git = 73e8125 + offsite, local-policy and full-backup support; Wave 4 adds the mount identity guard, verification after publication, `offsite-defer`). No host-only logic. Tier 2. |
| `techi_ops/full_backup.py`, `host_policy.py`, `bin/techi-host-policy` | - | in git (882cb8df / 00892a2d / a3bd8050) | Not installed. Tier 2. |
| `bin/techi-backup-run` | c2ac4b8a | 0a58f46c (was f5807e29) | **BEHIND** (git adds modes `local`/`full`, off-VM mount with identity, deferral-aware failure step report; default mode stays `legacy`). Tier 2. |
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

Re-verified 2026-12-08 about 22:37 UTC (read-only `sha256sum` on the host): installed `backup.py` `cb48bb9a`,
`monitor.py` `de46274c`, `techi-backup-run` `c2ac4b8a`; `full_backup.py`, `host_policy.py`, `techi-host-policy` absent;
local retention `--keep-last 14 --keep-days 3` unchanged; only `onprem.conf` on `techi-backup.service`.

### 4.1 Install manifest (the release commit's `manifest.sha256` from section 2 is authoritative)

Expected sha256 for the Wave 4 tree (2026-12-08). If the release commit differs, use the section 2 manifest and record why.

| # | File (below `<ops-dir>/deploy/`) | Mode | sha256 | Before | Role |
|---|---|---|---|---|---|
| 1 | `techi_ops/full_backup.py` | 0644 | `882cb8df9045f39eb017ea8089950e6ef927286ca8e39b515ece977108493099` | absent | full mode, ships its set off-VM (`ship_offsite`) |
| 2 | `techi_ops/host_policy.py` | 0644 | `00892a2d56eb0a993a6f8534f77a5bf4e4141ddcd07b392ded71be9451736059` | absent | standalone, unrelated to backups |
| 3 | `bin/techi-host-policy` | 0755 | `a3bd8050b032eed06c340abbfc0ffc5a611fab4dfb547421e615e76ae80fa325` | absent | entry point of 2 |
| 4 | `techi_ops/backup.py` | 0644 | `1ae345c0e46c2bc3e73a9fc1fe3ad8fefbfe5e10e481d585df943e7da1953ab4` | `cb48bb9a` | guard, upload, status, prune, `offsite-defer` |
| 5 | `techi_ops/monitor.py` | 0644 | `5540e2c6c4acfa647c54b293f44a4d05baf345798edaf21cac6bed9691da72dd` | `de46274c` | `backup_offsite` check (off unless configured) |
| 6 | `bin/techi-backup-run` | 0755 | `0a58f46c41ab0c57406b76e00e5c86d923b2841df5303bfc7bbf06f09081e425` | `c2ac4b8a` | cycle runner |
| 7 | `host/offsite/92-offsite.conf` | 0644 | `49fb88f3c0461ebea6e0ec508b24e16f251aa7bb571160d778825095508c7865` | absent | reference template only, not active here |
| 8 | `host/offsite/92-offsite-healthcheck.conf` | 0644 | `e528bae8bd0e2cd8f69956031417b7ad74980437995c6624a7d1c874d1b1db7e` | absent | reference template only |
| 9 | `host/offsite/mnt-qnapbackup.mount` | 0644 | `070063bf2d9e81039dd9ac41f81b208963f3398f908af254b3dfdcde99bbd943` | absent | reference template only |
| 10 | `host/offsite/mnt-qnapbackup.automount` | 0644 | `a861fece00f64e81010e32149513efe2ecc39f18d43c3eb2d38f6a561bebd84b` | absent | reference template only |
| 11 | `host/offsite/techi-backup-offsite-prune.service` | 0644 | `7625a7fa4399cd4ab83219ebba3f25968d4f32733ab17191da057700c7710e95` | absent | reference template only |
| 12 | `host/offsite/techi-backup-offsite-prune.timer` | 0644 | `53567cba11fb8f00e21b9759a28253e24212dcbae84b8ac1449d79c21bb484aa` | absent | reference template only |

Files 7 to 12 are copied into the ops directory only so that the section 2 diff ends empty; nothing reads them there.
Units and drop-ins are installed from them only in `disaster-recovery.md` section 3a (separate approval).

### 4.2 What changes and what does not

- **No behaviour change on install.** The default mode stays `legacy`; with no `TECHI_OFFSITE_*` variable in any unit
  environment there is no off-VM step and no `backup_offsite` check; the local retention timer and its arguments are
  not touched; no unit, timer, drop-in, package or mount is added; nothing is restarted.
- Dependencies (read from the code): `backup.py` imports `full_backup.py` only inside `full-run`; the new `monitor.py`
  imports the new `backup.py` (`DEFER_FILE`, `offsite_deferral`, `status(quick=)`); the **old** `monitor.py` works with
  the new `backup.py` (it calls `status(directory, max_age_hours)` only). Hence the order 1-6 below: every intermediate
  state is a working pair, so a health check started by its 5-minute timer during the install never fails on an import.
- Off-VM safety: the host's installed `backup.py` has no mount guard, so `TECHI_OFFSITE_DIR` **must not be set before
  this install** (an unmounted share would fill the local disk). After it, every off-VM write or delete needs the share to
  be mounted, listed in `/proc/mounts` with the expected type, the destination on that filesystem and the identity marker
  `<OFFSITE_DIR>/.techi-offsite-id` equal to `TECHI_OFFSITE_ID`.
- The former defect (full mode refused every off-VM setting, so full coverage and the off-VM copy were mutually
  exclusive) is fixed in this set: full mode ships its sealed set with the same guarantees (`disaster-recovery.md` 3a).

### 4.3 Procedure

Offline check first (workstation, clean checkout of the release commit):
`uv run pytest tests/test_backupctl.py tests/test_full_backup.py tests/test_healthcheck.py tests/test_host_policy.py tests/test_deploy_kit.py -q`
(2026-12-08 on macOS: 239 passed, 2 skipped; the two skipped real-tmpfs tests run on Linux `/dev/shm`).

On the host, in a window right after a successful backup cycle and with no release in progress
(`systemctl list-timers 'techi-backup*'`; `systemctl is-active techi-backup.service` prints `inactive`):

```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
cd <ops-dir>/deploy
# workstation, after section 2:  grep -E ' (techi_ops/(backup|full_backup|monitor|host_policy)\.py|bin/techi-(backup-run|host-policy)|host/offsite/[^/]+)$' \
#   "$STAGE/manifest.sha256" > "$STAGE/manifest-tier2.sha256"     # 12 lines, compare with 4.1
# stage the twelve files and manifest-tier2.sha256 in a private directory (no secret in them), check BEFORE installing:
install -d -m 0700 /tmp/tier2-$STAMP                # scp the staged tree there (same relative paths)
(cd /tmp/tier2-$STAMP && sha256sum -c --strict manifest-tier2.sha256)   # the 12 lines of 4.1; all OK
for f in techi_ops/backup.py techi_ops/monitor.py bin/techi-backup-run; do sudo cp -p $f $f.pre-$STAMP; done
T=/tmp/tier2-$STAMP
sudo install -m 0644 -o root -g root $T/techi_ops/full_backup.py techi_ops/full_backup.py      # 1
sudo install -m 0644 -o root -g root $T/techi_ops/host_policy.py techi_ops/host_policy.py      # 2
sudo install -m 0755 -o root -g root $T/bin/techi-host-policy bin/techi-host-policy            # 3
sudo install -m 0644 -o root -g root $T/techi_ops/backup.py techi_ops/backup.py                # 4
sudo install -m 0644 -o root -g root $T/techi_ops/monitor.py techi_ops/monitor.py              # 5
sudo install -m 0755 -o root -g root $T/bin/techi-backup-run bin/techi-backup-run              # 6
sudo install -d -m 0755 -o root -g root host/offsite
for f in $T/host/offsite/*; do sudo install -m 0644 -o root -g root "$f" host/offsite/; done    # 7-12
```

Verification (all read-only):

| Check | Command | Expected |
|---|---|---|
| V1 hashes | `sudo sha256sum -c --strict /tmp/tier2-$STAMP/manifest-tier2.sha256` run from `<ops-dir>/deploy`, then `rm -r /tmp/tier2-$STAMP` | 12 x `OK` |
| V2 entry point | `sudo bin/techi-backupctl --help \| head -3`; `sudo bin/techi-backupctl offsite-defer --status; echo $?` | lists `offsite-defer`; `{"deferred": false}`, exit `1` |
| V3 cycle plan | `sudo bin/techi-backup-run` (dry run by default) | the same legacy steps as before, **no** `upload` line |
| V4 local status | `sudo bin/techi-backupctl status --dir /var/backups/techi --max-age-hours 7` | `"fresh": true`, `"intact": true`, `"verification": "sha256"` |
| V5 health | `sudo systemctl start techi-healthcheck.service && sleep 15 && systemctl show techi-healthcheck.service -p Result` and `journalctl -u techi-healthcheck.service -n 15 --no-pager` | `Result=success`; `backup` and `sandbox_image` ok; no `backup_offsite` line (not configured) |
| V6 next cycle | after the next scheduled run: `journalctl -u techi-backup.service -n 20 --no-pager`; `systemctl show techi-backup.service -p Result` | sealed manifest, `"fresh": true`; `Result=success` |
| V7 retention untouched | `systemctl show techi-backup-prune.service -p ExecStart --value \| grep -oE 'prune .*PRUNE'` | `prune --dir /var/backups/techi --keep-last 14 --keep-days 3 --apply --confirm PRUNE` |
| V8 tree | the section 2 diff | only differences: none (or files outside this tier, each named in the record) |

Stop criteria: any V1 line not `OK` (do not continue; roll back), V3 shows an `upload` line (an off-VM variable is set
somewhere: find it before the next cycle), V5 or V6 not `success`.

Rollback (about 1 minute, no restart): copy each `.pre-$STAMP` back over its file in reverse order (6, 5, 4), delete
the files that did not exist before (`techi_ops/full_backup.py`, `techi_ops/host_policy.py`, `bin/techi-host-policy`,
`host/offsite/`), check the old hashes (`cb48bb9a`, `de46274c`, `c2ac4b8a`) and run V5 again. Keep the `.pre-*` copies
(they are rollback evidence, AGENTS.md: never prune them).

Next: the off-VM copy is configured only afterwards, in `deploy/runbooks/disaster-recovery.md` section 3a (step 2
onward), with its own approval.

### 4.4 Backup recovery and promotion set (P0): steps 1-4 installed 2026-12-22 (`docs/evidence/ops/P0_BACKUP_TELEGRAM_20261222.json`), steps 5-6 open

One approval, between two backup cycles, while staging is empty. Manifest from section 2 on the release commit; keep a
`.pre-$STAMP` copy of every replaced file; section 4.3 shows the commands.

| Order | File | Why this order |
|---|---|---|
| 1 | `compose.onprem.yaml` | the host already has 768m for `state-snapshot`; `diff` must show only the backup jobs' limits, comments and the disabled check |
| 2 | `techi_ops/common.py`, `techi_ops/backup.py`, `techi_ops/full_backup.py` | the runner calls `recover` and `space` |
| 3 | `techi_ops/monitor.py`, `techi_ops/deploy.py`, `techi_ops/promote.py` | `monitor.py` imports `backup.py` |
| 4 | `bin/techi-backup-run` | last: it needs step 2 |
| 5 | `systemd/techi-tmpfiles.conf` | comment only; keeps host = Git |
| 6 | the staging tmpfs (disaster-recovery.md section 3) | separate step, own undo |

Check: `techi-backup-run` (dry run), `systemctl start techi-backup.service` (one cycle), `techi-healthcheck`, then four
automatic cycles with `Result=success`. Undo: copy the `.pre-$STAMP` files back in the opposite order. No container
restarts: the limits apply to one-shot jobs only.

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
