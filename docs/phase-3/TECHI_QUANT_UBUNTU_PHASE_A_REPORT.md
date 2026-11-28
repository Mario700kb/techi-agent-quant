# TECHI_QUANT_UBUNTU_PHASE_A_REPORT

> **Redacted copy (A2a.1 Stage 5); unredacted original kept locally at `~/Techi-Multi-Agent-Quant/multi-agent-quant/docs/phase-3/TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md`** (untracked, SHA-256 `45a6be17b33bb7aebfe967c9bb53adc346058cb0c61c4b2971b756d7b4365bf4`; also in the Stage 2 HDD backup).
> Redactions follow operator decisions S4-D2 and S4-D3 and are marked `[REDACTED: <category>]`. Nothing else was changed. This is a historical report of 2026-11-16 and is not the current state: see [PROJECT_STATE.md](../PROJECT_STATE.md) and [HISTORICAL_RECOVERY_NOTE.md](HISTORICAL_RECOVERY_NOTE.md).


- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `db03163` (= origin)
- **Scope:** Ubuntu migration Phase A: pre-production preparation only.
- **Target:** the single Ubuntu 26.04.1 VM on Microsoft Hyper-V (ADR-0017 Rev. 2 draft). The
  VM's address, host name and office subnet are site values. They live in the operator's site
  record, not in Git (this repository is public); this report writes `<vm>` and `<office-lan>`.
- **Nothing was installed, created, started or changed on the VM.** No sudo was used. No
  secret, no database, no container and no MT5 exist. No lock changed. No commit or push.
- **Verdict:** Phase B is **NO-GO for starting any service**. Phase B *preparation*
  (directories, then LVs after a separate approval, and the INFRA-04 overlay draft) is
  **CONDITIONAL GO** (§9).

---

## 1. Baseline (A1)

| Item | Value |
|---|---|
| Branch / HEAD | `techi/development` @ `db031636ee5eb1478c1777109af078e353d37bab` |
| Remote | `git fetch` done; HEAD = `origin/techi/development`, 0 ahead / 0 behind; `origin/main` = `9acd48a` (untouched) |
| Tracked changes | 11 modified docs, all INFRA-03 Revision 2 drafts (+736 / −12): ADR-0016, ADR-0017, `docs/adr/README.md`, `H2_FINAL_REVIEW`, `H2_MT5_WINE_DESIGN`, `H3_B_GOVERNANCE_DRAFTS`, `H3_B_REVIEW`, `H3_C_ONPREM_INFRASTRUCTURE`, `H3_C_REVIEW`, `MT5_CLOUD_OPTIONS`, `PHASE_3_REVISED_ROADMAP` |
| Untracked | `G7_REMEDIATION_REVIEW.md`, `H3_D_POSTPUSH_REPORT.md`, and this report |
| Preservation | the working tree was not touched. A copy (patch + untracked files, SHA-256 recorded) was kept outside the repository in the session scratch area |
| Release source | a fresh clone of `techi/development` at `db03163` (`git status --porcelain` empty), **not** the working tree |

**The release candidate does NOT contain the INFRA-03 Revision 2 documents.** They are drafts
(ADR-0016/0017 Rev. 2 are Proposed). They change no code, so the image is unaffected.

The safety constants at `db03163` are unchanged:
- `BROKER_WRITES_LOCKED = True`;
- `MANUAL_DEMO_WRITES_ENABLED = False`;
- `AUTO_DEMO_WRITES_ENABLED = False`;
- `HOST_TOTP_ENROLMENT_ACTIVATED = False`.

`tests/test_execution_lockdown.py`, `tests/test_trading_safety_h3d.py` and
`tests/test_public_ip_hygiene.py` pass (215 passed).

## 2. Release artifact (A2)

| Item | Value |
|---|---|
| Tool | `tools/release/release.py build --image api --platform linux/amd64 --scan-with <grype> --grype-config <waivers>` (the CI `release-artifact` command) |
| Commit / dirty | `db031636ee5e…` / `false` |
| Platform | `linux/amd64`. The image reports `amd64 linux`; it was built under emulation on an arm64 workstation (Docker 29.6.2, buildx 0.35.0-desktop.2) |
| Image id | `sha256:88fe589b0261ab55292844aef0d020d2b64dcaab4e040fc06a2a13a1ffb2aa95` |
| User / CMD | `10001:10001` / `serve --host 0.0.0.0 --behind-proxy`; the OCI revision label is the commit |
| Archive | `techi-api-db031636ee5e-linux-amd64.tar`, 100 299 264 bytes, SHA-256 `9c9121202e0e28ce7211b7331496245cc8d2a17085b53ff20693a00ae36bf7c8` |
| Manifest | `techi-api-db031636ee5e-linux-amd64.manifest.json`, SHA-256 `3bd4ed51a82c5daff75cbb058ef8d520b5762a02d87b058796af2db6b622093c` |
| Base images | `python:3.13-slim-trixie@sha256:e48f59cd…ee9ed90`, `node:24.22.2-bookworm-slim@sha256:01d566e8…6c70e9` (build stage only), `ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d39…bb490`, all digest-pinned |
| Location | the workstation, outside the repository (the operator knows the path); not copied to the VM |

### Reproducibility

These inputs are pinned:
- base images by digest;
- `uv sync --locked`;
- `npm ci` against the lockfile;
- `--provenance=false`.

The build is **not bit-for-bit reproducible**. There is no `SOURCE_DATE_EPOCH` or timestamp
rewrite, so layer timestamps and `built_at` differ between builds, and the local buildx differs
from the CI runner's. The integrity chain is therefore manifest + archive SHA-256 + image id
(+ signature), not rebuild comparison.

### Integrity checks

| Check | Result |
|---|---|
| `shasum -c` of the archive and the manifest | OK |
| `release.py verify --allow-unsigned` (checksum, scan record, platform, not dirty; this is the CI round-trip path, **not** the VM path) | exit 0, `scan.passed: true`, `signature: false` |
| `release.py verify` without `--allow-unsigned` (the VM path) | **FAILED as designed:** "a signed manifest is required" |

### Signing: BLOCKED

R5-H approved the transport (signed archive over SSH). However, **no release-signing key and no
allowed-signers identity have been designated**. Per the brief, no substitute key was generated.
`release.py sign` was not run.

### Backup image: BLOCKED

`techi-backup` is built `FROM` the PostgreSQL image, and `release.py` refuses to build it without
the verified, digest-pinned 18.7 reference (B-OP-2 / D-55 draft). That reference cannot exist
before 2026-11-22T04:08Z.

## 3. Security scan (A2)

| Item | Value |
|---|---|
| Scanner | Grype **v0.121.2** `darwin_arm64` (the CI pin is the same version for `linux_amd64`) |
| Scanner provenance | the release's `checksums.txt` (SHA-256 `031a06d6…51fc65`, equal to the GitHub asset digest) lists the CI-pinned `linux_amd64` hash `9c8965ce…8f12` **and** the `darwin_arm64` hash `3633c113…c7c704`; the downloaded tarball matches both `checksums.txt` and the GitHub asset digest |
| DB | `grype db update` with `GRYPE_DB_REQUIRE_UPDATE_CHECK=true` and `GRYPE_DB_VALIDATE_AGE=true`: schema v6.1.10, built 2026-11-16T06:30:54Z, valid |
| Config | `tools/ci/grype_waivers.py security/grype-waivers.yaml`: `fail-on-severity: critical`, `ignore: []` (**0 waivers**; identical to CI) |
| Result (Debian 13.7 runtime) | **Critical 0** · High 61 · Medium 67 · Low 17 · Negligible 49 · Unknown 16. **PASS** |
| High detail | 59 are `wont-fix` Debian base-package findings [REDACTED: affected package list]. 2 are fixable: `zlib1g` (CVE-2026-76844, CVE-2026-85091; High; fix = an upstream base rebuild, not applied in Phase A) [REDACTED: package versions]. No Python package has a finding |
| Report | `grype-api.json` (SHA-256 `996848c3…3fe23c`), kept with the archive |

**Follow-up (not done; needs approval):** the two fixable zlib Highs disappear when the
`python:3.13-slim-trixie` digest is rebuilt upstream. Re-pinning is a D-06 / 7-day-rule change.
It is not a Phase A action and it is not a gate failure.

## 4. Ubuntu compatibility (A3)

All of the following was collected as an unprivileged user over SSH, without sudo.

### Platform

| Area | Finding | Assessment |
|---|---|---|
| OS / kernel | Ubuntu 26.04.1 LTS (`resolute`), [REDACTED: kernel build] x86_64 | the repository is tested on 24.04 (ADR-0017 App. D); the host tools passed on this VM's Python, see below |
| Virtualization | Hyper-V UEFI [REDACTED: firmware version]; `hv_vmbus`, `hv_storvsc`, `hv_netvsc`, `hv_utils`, `hv_balloon` loaded | **`hv_balloon` is bound: confirm Dynamic Memory is OFF** in Hyper-V (ADR-0017 Rev. 2 requires static memory) |
| CPU | 8 vCPU, [REDACTED: hardware model] | OK |
| RAM | MemTotal 7.25 GiB (`crashkernel=` reserves 512 MiB for kdump); 4 GiB swap file `/swap.img` on the root LV; swappiness 60; PSI 0 | preflight `host` PASS (≥ 3.5 GiB). With MT5 co-located, 8 GB is the planned minimum; kdump's 512 MiB is an operator choice |
| Hyper-V daemons | `hv-kvp`, `hv-vss`, `hv-fcopy` inactive (linux-cloud-tools not installed) | checkpoints are crash-consistent only. This is acceptable: ADR-0017 never counts them as DB recovery |

### Storage

| Area | Finding | Assessment |
|---|---|---|
| Disk | `sda` 127 GiB: `sda1` 1 GiB EFI, `sda2` 2 GiB `/boot`, `sda3` 123.9 GiB PV → `ubuntu-vg/ubuntu-lv` 62 GiB ext4 `/` (`defaults`) | matches the operator's values; VG free ≈ 61.9 GiB **by subtraction** (`vgs` needs root, §6 step 0) |
| Root use | 7.8 GiB of 61 GiB (14 %), inodes 4 % | OK |
| Existing paths | `/srv` empty; `/var/backups` holds system (dpkg/apt) backups; `/opt` holds `containerd`; no `/opt/techi`, no `/etc/techi` | `/var/backups/techi` must be a **subdirectory** mount, never `/var/backups` itself |

### Docker and kernel security

| Area | Finding | Assessment |
|---|---|---|
| Docker | docker-ce 29.10.0, containerd.io 2.4.2, buildx 0.39.0, compose 5.7.1, from `download.docker.com` (`resolute stable`); active, 0 restarts | still CONDITIONAL GO (D-06 release notes not verified) |
| Docker config | **no `/etc/docker/daemon.json`**: daemon defaults apply [REDACTED: daemon hardening detail] [REDACTED: Docker address]; group `docker` is empty | Compose sets the log caps and `no-new-privileges` per service. The daemon template is operator-owned (§5, C-13) |
| Firewall backend | `iptables` 1.8.11 → `iptables-nft`; nftables 1.1.6 | `DOCKER-USER` works with iptables-nft. The ruleset needs root to read |
| UFW | [REDACTED: host firewall state; corrected in the B1 report §1] | Docker-published ports bypass UFW. The stack publishes none today; the future edge port must be filtered in `DOCKER-USER` or upstream (operator-owned) |
| AppArmor | enabled, 162 profiles; `kernel.apparmor_restrict_unprivileged_userns = 1` | `docker-default` cannot be confirmed without root (§6 step 0). Wine later may need a userns decision (ADR-0016) |
| Kernel | cgroup v2; [REDACTED: kernel and boot hardening state] | boot integrity is an operator decision (OD-A2); noted |

### Services, network, access

| Area | Finding | Assessment |
|---|---|---|
| systemd | 259.9, state `running`, 0 failed units | OK |
| Enabled extras | several services TECHI does not need [REDACTED: enabled service list] | not needed by TECHI. Disabling them is a later hardening item (operator) |
| Time | UTC; chrony active with an NTS source, stratum 3, offset < 0.1 ms; `systemd-timesyncd` inactive; `/dev/ptp0` present (Hyper-V clock) | **confirm a single time source:** chrony only, with the Hyper-V Time Synchronization service off, or chrony using the PHC (ADR-0017 App. C) |
| Network | one NIC `eth0` (DHCP, `<office-lan>/24`, default gateway on that LAN); listening sockets: SSH only [REDACTED: port and bind address], resolver and chrony on loopback | DNS is one public resolver from DHCP. Docker pools must not overlap any office VLAN (C-13) |
| SSH | [REDACTED: SSH configuration findings; tracked as OD-A3] | ADR-0017 needs keys only: check with `sshd -T` (§6 step 0) |
| Updates | unattended-upgrades enabled for Ubuntu and security origins only (the Docker repository is **not** auto-upgraded); no reboot pending; no held packages | OK: Docker upgrades stay manual (D-06) |
| Accounts | the operator login [REDACTED: host account detail] (not in `docker`); a second login account [REDACTED: host account detail]; UIDs 10001/10002/10003/70 unused; **GID 999 = `systemd-journal`** | clarify the purpose of the second account [REDACTED: host account detail] (OD-A3). GID 999 matters only if PostgreSQL were not Alpine (UID/GID 70) |
| Host tools | `python3` **3.14.4**, git, rsync, jq, curl, ssh-keygen, sha256sum present; `age` and `wine` absent | see "Python 3.14" below |

### Python 3.14 compatibility

The host tools use the system `python3`.
- **On the VM:** in a private temporary directory, removed afterwards, `techi-preflight` ran and
  classified correctly: `env` PASS, `host` PASS, `compose` PASS, `secrets` / `staging` FAIL
  (expected: they do not exist).
- **On the workstation:** `test_preflight`, `test_deploy_kit`, `test_backupctl`, `test_release`
  and `test_compose_linode` ran under CPython 3.14.6: **156 passed, 3 skipped** (tmpfs and `age`
  skips, as in CI).

### Compose render on the VM (Appendix D item)

`compose.yaml` + `compose.linode.yaml` were rendered with placeholder values by Compose 5.7.1
on the VM:
- `config --quiet` exits 0, so `!reset` / `!override` work;
- services: `api`, `migrate`, `postgres`;
- published ports: none; `build:`: none;
- `backend` and `ingress` are internal, `egress` is not;
- the `backup` profile adds `backup`, `restore` and `state-snapshot`.

### Transfer hazard found

A macOS `tar` of the kit carried AppleDouble `._*` files. They broke `compileall` on the VM.
The preflight itself was unaffected.

**Rule for Phase B:** move source to the VM only with `git archive <commit>` (or a clone on the
VM pinned to the commit), never with a workstation `tar`.

## 5. Deployment compatibility (A5): proposed changes, NOT applied

Each change needs separate approval. The proposed vehicle is INFRA-04: a new
`compose.onprem.yaml` and on-prem deploy variants. **No application code change is needed.**

| ID | Finding (file) | Proposed change |
|---|---|---|
| C-1 | The overlay is Linode/NPM-specific (`compose.linode.yaml`: header, NPM comments, `MAQ_DEPLOYMENT_TOPOLOGY: split` "gateway stays on Windows", Linode 4 GB sizing) | new `compose.onprem.yaml`; keep `compose.linode.yaml` (Linode deferred, not rejected). Topology `single_host` once MT5 is co-located; until then the api has no gateway URL |
| C-2 | `TECHI_DOMAIN`, `TECHI_EDGE_PROXY_IP` and `TECHI_INGRESS_SUBNET` are required (overlay and preflight `REQUIRED`), but the edge is **BLOCKED** (G-7) | keep them required (the api needs `ALLOWED_HOSTS` / `TRUSTED_PROXIES`), with values reserved for the future edge. Decide OD-A1 (how the operator reaches the api before an edge exists, §8) |
| C-3 | `pgdata` is a named Docker volume under `/var/lib/docker`; ADR-0017 App. B wants `lv_pgdata` at `/srv/techi/pgdata` | `volumes.pgdata.driver_opts: {type: none, o: bind, device: ${TECHI_PGDATA_DIR}}` mounted at `/var/lib/postgresql` (the PG 18 layout; `PGDATA` is the `18/docker` subdirectory, so the LV's `lost+found` is harmless) |
| C-4 | PostgreSQL Alpine runs as **UID 70**; defaults and texts assume 999 (`preflight --pg-uid` default 999; the `compose.yaml` error text says `18.7-bookworm`; `compose-rehearsal.sh`/`edge-rehearsal.sh` `chown 999`) | `techi_db_password_pg` owned by 70:70 0400; the unit passes `--pg-uid 70`; text and CI follow-ups belong to the D-55 / H2_POSTGRES_ALPINE_PLAN work |
| C-5 | `deploy/systemd/techi.service`: `After=zerotier-one.service`, the comment says ZeroTier (D-54), it hard-codes `compose.linode.yaml`, and the preflight runs without `--pg-uid` | on-prem unit: drop ZeroTier, use `compose.onprem.yaml`, add `--pg-uid 70`. `After=` an absent unit is harmless, but the ZeroTier reference contradicts ADR-0017 Rev. 1 |
| C-6 | `monitor.py:265`, `promote.py:158`, `techi-backup-run:28` and `preflight.py:292` hard-code `compose.linode.yaml` | one overlay-name setting (a CLI flag or an env value), defaulting to the current file. This is a small deploy-tool change with tests; it is not application code |
| C-7 | `preflight.check_host` message ("resize to Shared 4 GB", D-28) and the `monitor.py` disk thresholds cite Linode documents | wording only; thresholds unchanged (70/85 % also matches ADR-0017 Decision 5) |
| C-8 | `deploy/host/docker-user-metadata.rules` blocks [REDACTED: link-local address] (the Linode metadata endpoint) | Hyper-V has no guest metadata service; the rule is harmless defence in depth. Keep it optional |
| C-9 | Sizing: postgres `cpus 1.0`, `shared_buffers 256MB`, `mem_limit 1024m`; api `1536m`, for 4 GB | keep it for Phase B. Revisit when MT5 arrives (8 GB budget: PG 1 G + api 1.5 G + MT5 ≤ 2.5 G + OS/page cache) |
| C-10 | No published port (`compose.yaml` publishes only `proxy`, which the overlay resets) | correct for Phase B. The edge is the only future publisher (ADR-0017 Decision 4) |
| C-11 | File secrets: Compose `secrets:` from `${TECHI_SECRETS_DIR}`; modes and UIDs checked by the preflight; `serve --behind-proxy` refuses env secrets | compatible as-is. ADR-0017 App. A adds gateway files for MT5 later |
| C-12 | Start order: `postgres` (healthy) → `migrate` (exit 0) → `api`; `--no-build --pull never`; `TimeoutStartSec=300` | compatible. Under emulation nothing applies; the VM is native amd64 |
| C-13 | No `daemon.json` (operator-owned) | proposal for operator review (applying it restarts Docker, so it needs a window): `log-driver json-file` with `max-size 10m`/`max-file 5`, `no-new-privileges: true`, and `default-address-pools` chosen outside every office range (site record). Evaluate `live-restore` |
| C-14 | Host Python 3.14 vs CI 3.11/3.13 | tools pass on 3.14 (§4). Propose adding 3.14 to the deploy-tool CI matrix |
| C-15 | Not verified: whether `api` reaches healthy with **no enrolled operator** while host TOTP enrolment is gated off (`HOST_TOTP_ENROLMENT_ACTIVATED = False`; deploy README §4 says api refuses to start without an enrolled admin, D-42) | verify in INFRA-04 against a throw-away stack in CI. This may make Phase B "postgres + migrate only" until enrolment is activated |

## 6. Proposed installation commands (operator-run; NOT executed)

`<user>` is the operator's login. Everything privileged is run by the operator with interactive
`sudo`. There is no docker-group membership and no `NOPASSWD`.

### Step 0: read-only root checks (Phase A completion)

```bash
sudo vgs; sudo pvs; sudo lvs -a                        # real VG free space before any LV
sudo sshd -T | grep -Ei '^(passwordauthentication|permitrootlogin|pubkeyauthentication|x11forwarding) '
sudo ufw status verbose
sudo iptables -S DOCKER-USER; sudo nft list ruleset | head -50
sudo docker info --format '{{.SecurityOptions}} {{.CgroupVersion}} {{.Driver}} {{.LoggingDriver}}'
sudo aa-status | grep -E 'docker-default|profiles are'
sudo cat /etc/ssh/sshd_config.d/50-cloud-init.conf
```

### Step 1: directories (non-destructive; Phase B approval)

```bash
sudo install -d -o root -g root -m 0755 /opt/techi /opt/techi/releases /etc/techi /etc/techi/backup /srv/techi
sudo install -d -o root -g root -m 0700 /etc/techi/secrets /etc/techi/docker /var/lib/techi-ops
```

The mount points `/srv/techi/pgdata`, `/srv/techi/mt5` and `/var/backups/techi` are created in
Step 2. Their owner and mode are set **after** mounting, because the mounted filesystem's root
hides the mount-point directory.

### Step 2: LVM (**destructive-risk; needs its own explicit approval after Step 0**)

```bash
sudo vgs ubuntu-vg                                      # re-check: VFree >= 37 GiB + 25 GiB reserve
sudo lvcreate -L 12G -n lv_pgdata ubuntu-vg
sudo lvcreate -L 10G -n lv_mt5    ubuntu-vg
sudo lvcreate -L 15G -n lv_backup ubuntu-vg
sudo lsblk -f /dev/ubuntu-vg/lv_pgdata /dev/ubuntu-vg/lv_mt5 /dev/ubuntu-vg/lv_backup   # must show NO fstype
sudo mkfs.ext4 -L techi_pgdata /dev/ubuntu-vg/lv_pgdata  # ONLY the new LVs; never sda*, never ubuntu-lv
sudo mkfs.ext4 -L techi_mt5    /dev/ubuntu-vg/lv_mt5
sudo mkfs.ext4 -L techi_backup /dev/ubuntu-vg/lv_backup
sudo install -d -m 0755 /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
# /etc/fstab (by UUID from `sudo blkid`), options from ADR-0017 App. B:
#   UUID=<pgdata> /srv/techi/pgdata  ext4 nodev,nosuid,noexec,noatime 0 2
#   UUID=<mt5>    /srv/techi/mt5     ext4 nodev,nosuid               0 2
#   UUID=<backup> /var/backups/techi ext4 nodev,nosuid,noexec        0 2
sudo cp -a /etc/fstab /etc/fstab.pre-techi && sudoedit /etc/fstab
sudo findmnt --verify && sudo mount -a && findmnt /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
sudo chown 70:70 /srv/techi/pgdata      && sudo chmod 0700 /srv/techi/pgdata    # Alpine PG (D-55)
sudo chown 10003:10003 /srv/techi/mt5   && sudo chmod 0700 /srv/techi/mt5       # MT5 (later)
sudo chown root:root /var/backups/techi && sudo chmod 0700 /var/backups/techi
```

`lvcreate` uses free extents only. The only data-destroying commands are the `mkfs` lines,
which is why the `lsblk -f` gate comes right before them.

### Step 3: source and release (Phase B; after signing is unblocked)

```bash
# workstation
git -C <repo> archive --format=tar --prefix=techi/ db03163 | gzip > techi-db03163.tar.gz
scp techi-db03163.tar.gz <release files> <vm>:~/incoming/
# VM (operator)
sudo tar -xzf ~/incoming/techi-db03163.tar.gz -C /opt/techi --strip-components=1
sudo install -d -m 0755 /opt/techi/releases/db031636ee5e
sudo install -m 0644 ~/incoming/techi-api-db031636ee5e-linux-amd64.* /opt/techi/releases/db031636ee5e/
sudo install -m 0644 <operator release public key line> /etc/techi/release_signers
cd /opt/techi && sudo python3 tools/release/release.py verify \
  --manifest releases/db031636ee5e/techi-api-db031636ee5e-linux-amd64.manifest.json \
  --allowed-signers /etc/techi/release_signers --identity <operator> --load
```

### Step 4: secrets, env file, units (Phase B; no real credentials)

- The secrets are generated **on the VM by root**, never on a workstation, never in Git:
  `techi_db_password` (10001), `techi_db_password_pg` (**70**), `techi_kek_v1` (32 random bytes,
  10001) and `techi_session_key` (10001), all 0400.
- `techi.env` comes from `deploy/config/techi.env.example`, 0640 root.
- The on-prem `techi.service` (C-5) and the timers are installed **disabled**.
- The exact commands belong to the INFRA-04 runbook, because they depend on C-3/C-4/C-5.

## 7. Privileges per command

| Command group | Runs as | Why |
|---|---|---|
| everything in §1–§4 of this report | unprivileged user, no sudo | read-only collection |
| Step 0 (`vgs`, `sshd -T`, `ufw`, `iptables`/`nft`, `docker info`, `aa-status`) | root (interactive sudo), read-only | root-only data |
| Step 1 `install -d` | root | `/opt`, `/etc`, `/srv`, `/var/lib` are root-owned |
| Step 2 `lvcreate`, `mkfs.ext4`, `/etc/fstab`, `mount`, `chown` | root, **with explicit approval** | block devices and system mounts |
| Step 3 `tar` into `/opt/techi`, `install` of releases and signers | root | root-owned layout |
| Step 3 `release.py verify --load` | root (it calls `docker load`) | the Docker socket is root:docker and the operator is not in `docker` |
| Step 4 secret generation, `chown 70/10001`, unit install | root | ownership by service UIDs |
| `docker compose …` (Phase B start, when approved) | root via the systemd unit | no docker-group membership by design |
| `scp` to `~/incoming` | unprivileged | user home only |

## 8. Outstanding blockers and open decisions

| ID | Item | Blocks | Owner / earliest |
|---|---|---|---|
| B-1 | PostgreSQL 18.7 Alpine digest: date gate, then a fresh digest + Grype check (D-55 draft) | postgres start, backup image | 2026-11-22T04:08Z, then a verification run |
| B-2 | **Release signing:** no designated release key or allowed-signers identity | `release.py verify` on the VM (no unsigned path) | operator: create a dedicated signing key on the workstation (not a login key) and record the public line |
| B-3 | `techi-backup` image (needs B-1) | backups, restore drills | after B-1 |
| B-4 | `age` (D-06) not approved or installed | sealed backups, so **no real data** | operator decision |
| B-5 | G-7 (Caddy CVE-2026-4738): no TLS edge passes the gate | any LAN access to the dashboard | upstream rebuild (G7_REMEDIATION_REVIEW option C) |
| B-6 | INFRA-04 overlay and deploy variants (C-1…C-6, C-15) not written | a correct on-prem start | needs approval to write |
| B-7 | ADR-0016/0017 Rev. 2 and D-55…D-58 Rev. 2 are Proposed and uncommitted | formal basis for Phase B | operator review, then a commit approval |
| B-8 | Step 0 root checks (VG free, sshd, ufw, `docker-default`) not run | Step 2 approval | operator |
| OD-A1 | how the api is reached before an edge exists: (a) headless Phase B, only `maq-api ready` via `docker compose exec`; or (b) a temporary loopback-only publish plus an SSH tunnel (a preflight/policy exception that needs approval; not LAN access, so ADR-0017's LAN-TLS rule is not touched) | Phase B usability | operator |
| OD-A2 | Hyper-V settings: Dynamic Memory off; the Time Synchronization integration service vs chrony; Secure Boot | ADR-0017 Rev. 2 conformance | operator |
| OD-A3 | Purpose of the second local login account; SSH configuration findings [REDACTED: host account and SSH configuration detail] | host access policy | operator |

## 9. GO / NO-GO for Phase B

| Phase B part | Verdict | Condition |
|---|---|---|
| Step 0 root read-only checks | **GO** | operator runs them and shares the output |
| Step 1 directories | **GO** on Phase B approval | non-destructive, reversible |
| Step 2 LVM | **CONDITIONAL GO** | Step 0 output reviewed, then explicit approval of the exact commands |
| INFRA-04 overlay and deploy variants (docs/config drafts) | **CONDITIONAL GO** | separate approval to change deployment configuration |
| Copying the release to the VM | **NO-GO** | B-2 (signing) |
| Starting postgres / migrate / api | **NO-GO** | B-1, B-2, B-6, C-15, OD-A1 |
| Real data, broker credentials, MT5, any lock change | **NO-GO** | outside Phase B |

## 10. Rollback plan

| What exists now | Rollback |
|---|---|
| VM: nothing (the temporary render/preflight directory was deleted and its removal verified) | none needed |
| Workstation: the release archive, manifest, scan report and waiver config (outside the repository); the image `techi-api:db031636ee5e` in the local Docker; a scratch clone and Grype in the session scratch area | delete the release folder; `docker image rm techi-api:db031636ee5e`; the scratch area is disposable |
| Repository: this untracked report; the INFRA-03 drafts untouched | delete this file. The drafts are unchanged, and a backup copy exists |

Rollback of the proposed steps, if they are later approved:
- **Step 1:** `sudo rmdir` of the empty directories (in reverse order).
- **Step 2, before any data:**
  1. `sudo umount` the three mounts;
  2. restore `/etc/fstab.pre-techi`;
  3. `sudo lvremove ubuntu-vg/lv_{pgdata,mt5,backup}`.
  - **Never run `lvremove` after real data exists without a verified backup set.**
- **Step 3:**
  1. `sudo docker image rm <id>`;
  2. remove `/opt/techi/releases/<commit>`.
- **Step 4:**
  1. `systemctl disable --now` the units, then remove them and run `daemon-reload`;
  2. shred the generated secrets (they are test-only, since no real data is allowed).
- **Phase B start:** `systemctl stop techi` keeps the volumes. Full reversal = the Step 2 rollback.

---

### Summary

- **Completed and verified:** A1 baseline; the A2 amd64 api build from clean `db03163` with
  checksums and the manifest; the A3 Grype gate PASS (0 Critical, 0 waivers); the A3 read-only VM
  diagnostics; the Compose 5.7.1 overlay render on the VM; preflight on the VM's Python 3.14;
  deploy-tool tests on 3.14 (156 passed); lock constants unchanged.
- **Prepared, not executed:** the installation Steps 0–4 (§6), the privilege map (§7),
  compatibility changes C-1…C-15 (§5), and the rollback plan (§10).
- **Blocked:** signing (B-2), the backup image (B-3), PostgreSQL 18.7 (B-1), the TLS edge (B-5),
  sealed backups (B-4).
- **Requires operator action:** Step 0 checks; a release-signing key and identity;
  OD-A1/OD-A2/OD-A3; Phase B scope approval; an INFRA-04 drafting approval; a commit approval for
  the INFRA-03 drafts and this report.

**STOP — AWAITING OPERATOR REVIEW AND PHASE B APPROVAL**
