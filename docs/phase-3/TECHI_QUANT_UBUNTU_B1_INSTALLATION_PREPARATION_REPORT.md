# TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT

> **Redacted copy (A2a.1 Stage 5); unredacted original kept locally at `~/Techi-Multi-Agent-Quant/multi-agent-quant/docs/phase-3/TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT.md`** (untracked, SHA-256 `f69f8ca1e79782cdd418b8e93e8a63892e686d4f935ba9b55a8bbe2279115d00`; also in the Stage 2 HDD backup).
> Redactions follow operator decisions S4-D2 and S4-D3 and are marked `[REDACTED: <category>]`. Nothing else was changed. This is a historical report of 2026-11-16 and is not the current state: see [PROJECT_STATE.md](../PROJECT_STATE.md) and [HISTORICAL_RECOVERY_NOTE.md](HISTORICAL_RECOVERY_NOTE.md).


- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `db03163` (= origin)
- **Authorization:** B1 preparation only (read-only infrastructure, documentation, proposed
  configuration).
- **Target:** the single Ubuntu 26.04.1 LTS VM on Microsoft Hyper-V.
- **Site values in this report:** `<vm>`, `<vm-v4>`, `<vm-v6>`, `<mgmt-v4>`, `<mgmt-v6>`,
  `<office-lan>` and `<user>` stand for values in the operator's site record. The repository is
  public, so no address, host name or account name of the site is written here.
- **Nothing was changed.**
  - On the VM: no directory, LV, firewall rule, SSH setting, package, key, secret, image or
    container was created or changed, and sudo was not used.
  - In the repository: no code or deployment configuration was changed, and there was no
    commit or push. The only new file is this report.
  - Safety constants: unchanged (§2).

**Evidence labels used throughout:**
- **[V]** verified in this session or in Phase A;
- **[O]** operator-reported in the B1 brief, not re-measured;
- **[A]** an assumption;
- **[P]** a proposal that has not been tested.

---

## 1. Executive summary

- **Installation preparation is complete.** Exact commands are given for:
  - directories (§3);
  - firewall and SSH (§4);
  - LVM (§5);
  - signing (§6);
  - secrets and backup (§8);
  - a full step-by-step runbook (§10).

  Every state-changing step is marked with its privilege, its risk and the approval it needs.
- **The api cannot start without an operator** [V, code], and it cannot finish enrolment
  without an admin path that does not exist yet [V, code].
  - `serve --behind-proxy` refuses unless an admin is TOTP-enrolled **or** inside the 24 h
    window that `admin create` opens.
  - Behind the proxy, the loopback address never counts as the admin network,
    `TECHI_ADMIN_NETWORKS` is empty, and host enrolment is gated off
    (`HOST_TOTP_ENROLMENT_ACTIVATED = False`).
  - Safe bootstrap (§9): first execution is **headless**: postgres + migrate +
    `ready --no-auth`, and api not started. The api comes after one of two approved admin paths:
    - **Path T:** the existing, CI-tested local topology (edge on `127.0.0.1` + SSH tunnel);
      blocked by G-7;
    - **Path H:** host enrolment, which needs the ADR-0015 amendment plus a reviewed change to
      the constant.

  Nothing bypasses TOTP.
- **The SSH-tunnel access the brief describes is compatible with the security model only
  through a TLS edge bound to loopback** (§9.3). A tunnel straight to the api's HTTP port
  conflicts with:
  - the `__Host-` cookie (Secure);
  - the single public origin behind the proxy;
  - the preflight's no-published-port rule.
- **Correction to Phase A §4:** the host firewall state that Phase A recorded was wrong
  [REDACTED: host firewall state; see the local original]. Phase A read the service unit state,
  which does not show whether the firewall is enforced.
- **Verdict:**
  - **NO-GO** to start any TECHI service;
  - **GO** for runbook stage R0 (read-only checks);
  - **CONDITIONAL GO** for R1 (directories), R2 (SSH/firewall, in a console-attended window)
    and R3 (LVM), each on its own explicit approval (§13–§14).

## 2. Verified repository baseline

| Item | Value |
|---|---|
| HEAD / origin | `db031636ee5eb1478c1777109af078e353d37bab` / same [V] |
| Working tree | 11 modified INFRA-03 Rev. 2 drafts (unchanged since Phase A); untracked: `G7_REMEDIATION_REVIEW.md`, `H3_D_POSTPUSH_REPORT.md`, `TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md`, this report [V] |
| Preservation | none of these files was edited in B1; the Phase A backup copy is still held outside the repository [V] |
| Migration head | `0004a` (`0001`…`0004`, `0004a`) [V] |
| Locks | `BROKER_WRITES_LOCKED = True`, `MANUAL_DEMO_WRITES_ENABLED = False`, `AUTO_DEMO_WRITES_ENABLED = False` (`maq_core/safety.py:58-62`), `HOST_TOTP_ENROLMENT_ACTIVATED = False` (`maq_api/security/admin_cli.py:40`) [V] |
| Release candidate | `techi-api` image `sha256:88fe589b…aa95` from clean `db03163`, Grype 0 Critical, **unsigned** (Phase A §2) [V] |

### VM facts added in B1

All of these are [V], read-only, collected without sudo:
- **SSH listener:** socket-activated (`ssh.socket`) [REDACTED: listen addresses, port and version].
- **UFW:** `IPV6=yes` [REDACTED: firewall version and enforcement state].
- **IPv6:** enabled on the LAN interface [REDACTED: IPv6 addressing and the resulting SSH exposure];
  the firewall plan therefore covers both families (§4.4).
- **Tools:** `systemd-run` is present; `at` is absent; `age` is not installed, and the Ubuntu
  candidate is `1.2.1-1build1`.
- **LVM:** `issue_discards = 1`, so `lvremove` TRIMs the extents and the data is unrecoverable.
- **`/run` tmpfs:** about 1.45 GiB. This is the backup staging limit.
- **Console:** `getty@tty1` is active and the operator account has a password set (`P`), so a
  Hyper-V console login works.

From the brief [O]:
- Docker: AppArmor `docker-default`, built-in seccomp, cgroupns;
- [REDACTED: SSH authentication state; tracked as OD-A3, remediation proposed in §4.3 (R2a)];
- [REDACTED: host account detail].

## 3. Proposed installation layout (B1-01)

| Path | Owner:group | Mode | Dedicated LV | Content / notes |
|---|---|---|---|---|
| `/opt/techi` | root:root | 0755 | no (root LV) | release tree from `git archive` (read-only for services) |
| `/opt/techi/releases/<commit>/` | root:root | 0755 (files 0644) | no | archive, manifest, `.sig`, scan report; last 3 kept |
| `/opt/techi/techi.env` | root:root | 0640 | no | site values, **no secrets** |
| `/etc/techi` | root:root | 0755 | no | configuration root |
| `/etc/techi/secrets` | root:root | **0700** | no [P: see note] | file secrets, each 0400 by service UID (§8) |
| `/etc/techi/release_signers` | root:root | 0644 | no | allowed-signers (public keys only, §6) |
| `/etc/techi/backup/age-recipients.txt` | root:root | 0644 | no | age **public** recipients only |
| `/etc/techi/docker` | root:root | 0700 | no | `DOCKER_CONFIG` for units (no registry credential today) |
| `/srv/techi` | root:root | 0755 | no | parent of the LV mount points |
| `/srv/techi/pgdata` | **70:70** | 0700 | **yes `lv_pgdata` 12 GiB** | PostgreSQL 18 (Alpine UID 70; D-55 draft) |
| `/srv/techi/mt5` | 10003:10003 | 0700 | **yes `lv_mt5` 10 GiB** | Wine prefix, a later phase; mounted but empty |
| `/var/backups/techi` | root:root | 0700 | **yes `lv_backup` 15 GiB** | sealed sets only; a **subdirectory** of `/var/backups`, which keeps the system's dpkg/apt backups |
| `/run/techi/backup-staging` | 10001:10001 | 0700 | tmpfs (`/run`) | plaintext dumps in RAM only (`deploy/systemd/techi-tmpfiles.conf`) |
| `/var/lib/techi-ops` | root:root | 0700 | no | `health.json`, `alerts.jsonl` |

The LV mount points get their owner and mode **after** mounting, because the mounted
filesystem's root replaces the directory.

**Note [P]:** `/etc/techi/secrets` stays on the root LV. A dedicated LV gives no benefit without
encryption at rest (OD-H3-7).

### R1: directory commands (state-changing; root; low risk; approval R1)

```bash
sudo install -d -o root -g root -m 0755 /opt/techi /opt/techi/releases /etc/techi /etc/techi/backup /srv/techi
sudo install -d -o root -g root -m 0700 /etc/techi/secrets /etc/techi/docker /var/lib/techi-ops
# verify
stat -c '%U:%G %a %n' /opt/techi /opt/techi/releases /etc/techi /etc/techi/backup /etc/techi/secrets /etc/techi/docker /var/lib/techi-ops /srv/techi
# expected: root:root 755 ... / root:root 700 for secrets, docker, techi-ops
# rollback (only while empty)
sudo rmdir /etc/techi/secrets /etc/techi/docker /etc/techi/backup /etc/techi /opt/techi/releases /opt/techi /var/lib/techi-ops /srv/techi
```

## 4. Firewall and SSH plan (B1-02)

### 4.1 Principles

- **Inbound:** only SSH (TCP [REDACTED: port]), only from `<mgmt-v4>` / `<mgmt-v6>`, on both IPv4 and IPv6.
  Everything else is dropped. Outbound stays open (egress filtering is operator-owned,
  ADR-0017 Decision 4).
- **No application port** is published: no api, no PostgreSQL, no dashboard. `compose` with the
  overlay publishes none [V, Phase A render]; the preflight `compose` check fails on any port.
- **Docker and UFW:**
  - Published container ports bypass UFW's INPUT rules, because DNAT happens before INPUT and
    the traffic goes through FORWARD → `DOCKER-USER` → `DOCKER-FORWARD`.
  - UFW alone is therefore enough **only while nothing is published**.
  - The future edge port must be filtered in `DOCKER-USER` (§4.5).
  - `ufw enable/reload` touches only the `ufw-*` chains. Docker's chains survive [A: standard
    behaviour; re-verified in R2-V].
  - Both tools use `iptables-nft` [V].
- **Change safety:**
  - every change is armed with an automatic rollback (`systemd-run --on-active`);
  - it is tested from a **second** SSH session while the first stays open;
  - it is disarmed only after a successful new login;
  - a Hyper-V console session is open throughout.

### 4.2 Read-only pre-checks (R0; root; no change)

```bash
sudo sshd -T | grep -Ei '^(port|listenaddress|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication|permitrootlogin|x11forwarding|allowusers|authenticationmethods|maxauthtries) '
sudo cat /etc/ssh/sshd_config.d/50-cloud-init.conf
sudo ls -la /home/<user>/.ssh/ && sudo ssh-keygen -lf /home/<user>/.ssh/authorized_keys   # the key you will rely on
sudo ufw status verbose                                 # expected: Status: inactive
sudo iptables -S; sudo ip6tables -S; sudo nft list ruleset | head -80
sudo iptables -S DOCKER-USER; sudo iptables -S DOCKER-FORWARD 2>/dev/null | head
ss -tnp state established '( sport = :[REDACTED: port] )'             # your own session's source address = <mgmt-v4>
```

### 4.3 SSH hardening (R2a; root; medium risk; approval R2)

OpenSSH uses the **first** value it reads for each keyword, and the drop-ins are read in lexical
order. `50-cloud-init.conf` may set a conflicting value [REDACTED: SSH configuration detail] [A, checked in R0].
The TECHI drop-in must therefore sort **before** it (`00-`).

```bash
# 0. Console open (Hyper-V VMConnect, logged in as <user> on tty1). A second SSH session is open.
# 1. Arm the automatic rollback (10 minutes)
sudo systemd-run --unit=techi-ssh-rollback --on-active=10min \
  /bin/sh -c 'rm -f /etc/ssh/sshd_config.d/00-techi-hardening.conf && systemctl reload ssh'
# 2. Write the drop-in
sudo tee /etc/ssh/sshd_config.d/00-techi-hardening.conf >/dev/null <<'EOF'
# TECHI B1 (ADR-0017 Rev. 2 Decision 11): keys only. Reversible: delete this file, reload ssh.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AuthenticationMethods publickey
X11Forwarding no
AllowTcpForwarding local
AllowAgentForwarding no
PermitTunnel no
MaxAuthTries 3
LoginGraceTime 30
AllowUsers <user>
EOF
sudo chmod 0644 /etc/ssh/sshd_config.d/00-techi-hardening.conf
# 3. Validate before reload (a syntax error must never reach the daemon)
sudo sshd -t && sudo sshd -T | grep -Ei '^(passwordauthentication|permitrootlogin|x11forwarding|allowusers|allowtcpforwarding|authenticationmethods) '
# expected: passwordauthentication no, permitrootlogin no, x11forwarding no,
#           allowusers <user>, allowtcpforwarding local, authenticationmethods publickey
sudo systemctl reload ssh
# 4. From the workstation, a NEW connection:
ssh -o PreferredAuthentications=publickey <vm> true && echo key-login-ok
ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no <vm> true   # must FAIL
# 5. Disarm only after step 4 passed
sudo systemctl stop techi-ssh-rollback.timer
```

- `AllowTcpForwarding local` keeps `ssh -L` (Path T, §9) and refuses `-R`.
- `AllowUsers` excludes the second local account [REDACTED: host account detail]. R0 checks it
  for an `authorized_keys` file.
- Listening interfaces: SSH listens through `ssh.socket` [V]. Restricting `ListenAddress` in
  `sshd_config` has **no effect** under socket activation. That needs a socket drop-in, which is
  **not proposed**, because the firewall is the source filter.
- **Rollback:** `sudo rm /etc/ssh/sshd_config.d/00-techi-hardening.conf && sudo systemctl reload ssh`.

### 4.4 Host firewall with UFW (R2b; root; medium risk; approval R2)

```bash
# 0. Console open; the second SSH session open; R2a done (or explicitly skipped).
# 1. Arm the automatic rollback
sudo systemd-run --unit=techi-ufw-rollback --on-active=10min /usr/sbin/ufw --force disable
# 2. Rules (added while UFW is still inactive; nothing is enforced yet)
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw default deny routed            # host routing only; Docker's own FORWARD rules are unaffected
sudo ufw allow in on eth0 from <mgmt-v4> to any port [REDACTED: port] proto tcp comment 'TECHI mgmt ssh v4'
sudo ufw allow in on eth0 from <mgmt-v6> to any port [REDACTED: port] proto tcp comment 'TECHI mgmt ssh v6'   # omit if IPv6 mgmt is not used
sudo ufw logging low
sudo ufw show added                     # review: exactly the rules above
# 3. Enable
sudo ufw --force enable
sudo ufw status verbose                 # expected: active; deny (incoming), allow (outgoing), deny (routed); the [REDACTED: port] rules
# 4. From the workstation, a NEW SSH session must succeed; from another LAN host it must time out.
# 5. Docker chains intact:
sudo iptables -S FORWARD | head; sudo iptables -S DOCKER-USER   # Docker's jumps are still first
# 6. Disarm
sudo systemctl stop techi-ufw-rollback.timer
```

- **IPv4 and IPv6:** `IPV6=yes` [V], so every rule above is installed in both families. The
  default drop covers SSH over IPv6, the RA-learned ULA routes, and DHCPv6/ICMPv6. UFW's
  `before6.rules` keeps the ICMPv6 that neighbour discovery needs.
- **DHCP:** DHCPv4 replies are allowed by UFW's `before.rules` (the related/established rules
  plus the DHCP client rule).
- **Rollback:** `sudo ufw --force disable`. The rules stay stored but are not enforced. A full
  reset is `sudo ufw --force reset`, which keeps backups under `/etc/ufw/*.rules.<date>`.

### 4.5 Docker-published ports (future edge only; not applied)

When an edge is approved (G-7), it is the only publisher. Its LAN access is filtered in
`DOCKER-USER`, which UFW does not cover:

```bash
# PROPOSED for the edge phase, persisted via a systemd unit after docker.service (template in INFRA-04)
iptables  -I DOCKER-USER -i eth0 -p tcp --dport [REDACTED: port] ! -s <approved-office-v4> -j DROP
ip6tables -I DOCKER-USER -i eth0 -p tcp --dport [REDACTED: port] ! -s <approved-office-v6> -j DROP
```

Under Path T (§9.3) the edge binds `127.0.0.1` only. Then nothing reaches it from the LAN at all,
and no `DOCKER-USER` rule is needed.

`deploy/host/docker-user-metadata.rules` ([REDACTED: link-local address]) is Linode-specific. It is optional on
Hyper-V (C-8).

### 4.6 Hyper-V console recovery

1. Hyper-V Manager → the VM → **Connect…** (VMConnect, basic session). Log in on `tty1` as
   `<user>` with the account **password**. This is why the password must stay set and known: SSH
   no longer accepts it, but the console does.
2. Undo:
   - SSH: `sudo rm /etc/ssh/sshd_config.d/00-techi-hardening.conf && sudo systemctl reload ssh`;
   - firewall: `sudo ufw --force disable`;
   - both together: wait for the armed `techi-*-rollback` timers (`systemctl list-timers 'techi-*'`).
3. If the network itself is broken, check `ip -br a`, `sudo netplan get` and
   `sudo netplan apply`. Netplan is not touched by this plan.
4. Last resort (operator, Hyper-V side): revert to the Hyper-V checkpoint taken before R2. The
   checkpoint is taken **before any secret exists**, so it is not secret-bearing at that point.

## 5. LVM commands and safeguards (B1-03)

**No LVM operation is authorized by this report.** §5.1 is read-only. §5.2 and §5.3 change
state and need approval R3.

### 5.1 Read-only validation (R0 / R3-pre)

```bash
sudo vgs -o vg_name,vg_size,vg_free,pv_count,lv_count ubuntu-vg     # expected VFree ≈ 61.97g [O]
sudo pvs -o pv_name,vg_name,pv_size,pv_free
sudo lvs -a -o lv_name,vg_name,lv_size,lv_path,devices
lsblk -f                                                             # sda1 vfat, sda2 ext4, sda3 LVM2_member, ubuntu-lv ext4
sudo lvs ubuntu-vg/lv_pgdata ubuntu-vg/lv_mt5 ubuntu-vg/lv_backup 2>&1 | grep -c 'Failed to find'   # expected: 3 (none exist)
findmnt /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi        # expected: no output
grep -E 'techi' /etc/fstab                                          # expected: no output
```

**Gate:** VFree ≥ 37 GiB **plus** the 25 GiB reserve. If VFree is below 62 GiB, sizes are
reviewed again before R3.

### 5.2 Create, format, mount (R3; root; **HIGH risk**; approval R3)

```bash
# Save as r3-lvm.sh and run `sudo bash -eu r3-lvm.sh` (never `set -e` in the interactive console shell).
# Inside the script the commands below run as root; drop the `sudo` prefixes or keep them (harmless).
VG=ubuntu-vg
# --- create (uses free extents only; cannot touch ubuntu-lv)
sudo lvcreate --yes --wipesignatures y -L 12G -n lv_pgdata "$VG"
sudo lvcreate --yes --wipesignatures y -L 10G -n lv_mt5    "$VG"
sudo lvcreate --yes --wipesignatures y -L 15G -n lv_backup "$VG"
# --- SAFEGUARD 1: each target is a NEW LV of the expected size, in ubuntu-vg, with no filesystem
for lv in lv_pgdata lv_mt5 lv_backup; do
  dev=/dev/$VG/$lv
  test -b "$dev"                                              || { echo "missing $dev"; exit 1; }
  [ "$(sudo blkid -o value -s TYPE "$dev" || true)" = "" ]    || { echo "$dev HAS A FILESYSTEM: STOP"; exit 1; }
  [ "$(findmnt -n -S "$dev" || true)" = "" ]                  || { echo "$dev IS MOUNTED: STOP"; exit 1; }
  sudo lvs --noheadings -o lv_size --units g "$dev"
done
# --- SAFEGUARD 2: never a raw disk, partition or the root LV. Use literal paths only, no globs or variables from input
# --- format (the ONLY data-destroying commands; each targets a just-created LV)
sudo mkfs.ext4 -L techi_pgdata -m 1 /dev/ubuntu-vg/lv_pgdata
sudo mkfs.ext4 -L techi_mt5    -m 1 /dev/ubuntu-vg/lv_mt5
sudo mkfs.ext4 -L techi_backup -m 1 /dev/ubuntu-vg/lv_backup
# --- mount points
sudo install -d -m 0755 /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
```

- `mkfs.ext4` without `-F` refuses a device that already carries a filesystem; it asks, or exits
  in a non-interactive shell. **Never add `-F`.**
- `--wipesignatures y` clears stale signatures only on the **new** LV's extents.

### 5.3 Persistent fstab (R3; root; HIGH risk: a bad line can stop the boot)

```bash
sudo cp -a /etc/fstab /etc/fstab.pre-techi
U_PG=$(sudo blkid -o value -s UUID /dev/ubuntu-vg/lv_pgdata)
U_MT=$(sudo blkid -o value -s UUID /dev/ubuntu-vg/lv_mt5)
U_BK=$(sudo blkid -o value -s UUID /dev/ubuntu-vg/lv_backup)
printf '%s\n' \
 "# TECHI (ADR-0017 Rev. 2 App. B); nofail: a missing LV never blocks the boot" \
 "UUID=$U_PG /srv/techi/pgdata  ext4 nodev,nosuid,noexec,noatime,nofail,x-systemd.device-timeout=30s 0 2" \
 "UUID=$U_MT /srv/techi/mt5     ext4 nodev,nosuid,nofail,x-systemd.device-timeout=30s 0 2" \
 "UUID=$U_BK /var/backups/techi ext4 nodev,nosuid,noexec,nofail,x-systemd.device-timeout=30s 0 2" \
 | sudo tee -a /etc/fstab >/dev/null
sudo findmnt --verify --verbose        # must end with "0 parse errors, 0 errors"
sudo systemctl daemon-reload && sudo mount -a
findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
```

- `nofail` is **[P]**: it keeps the VM bootable if an LV is missing.
- **Risk of `nofail`:** postgres could start on an empty directory. This is mitigated:
  - the Compose bind (C-3) points at the mount point, and the mount point is root-owned 0755
    before mounting, which UID 70 cannot write;
  - `techi-preflight` gets a mount check (C-3 validation).

### 5.4 Ownership and verification (R3)

```bash
sudo chown 70:70       /srv/techi/pgdata  && sudo chmod 0700 /srv/techi/pgdata
sudo chown 10003:10003 /srv/techi/mt5     && sudo chmod 0700 /srv/techi/mt5
sudo chown root:root   /var/backups/techi && sudo chmod 0700 /var/backups/techi
stat -c '%u:%g %a %n' /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi   # 70:70 700 / 10003:10003 700 / 0:0 700
sudo blkid /dev/ubuntu-vg/lv_pgdata /dev/ubuntu-vg/lv_mt5 /dev/ubuntu-vg/lv_backup   # UUIDs = fstab
grep techi /etc/fstab
sudo vgs ubuntu-vg                                                        # VFree ≈ 24.97g reserved
sudo systemctl reboot   # optional, in the same window: proves the boot path; then re-run findmnt
```

### 5.5 Rollback (only before any data exists)

```bash
sudo umount /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
sudo cp -a /etc/fstab.pre-techi /etc/fstab && sudo systemctl daemon-reload
sudo lvremove ubuntu-vg/lv_pgdata ubuntu-vg/lv_mt5 ubuntu-vg/lv_backup   # prompts per LV
sudo rmdir /srv/techi/pgdata /srv/techi/mt5 /var/backups/techi
```

**`issue_discards = 1` [V]:** `lvremove` discards the extents, so the data cannot be recovered.
**Never** `lvremove` once real data exists without a verified sealed backup set and a successful
restore drill.

## 6. Release-signing architecture (B1-04)

### 6.1 Mechanism (the existing tooling; unchanged)

`tools/release/release.py` signs and verifies with **OpenSSH `ssh-keygen -Y`** [V, code]:
- `sign` runs `ssh-keygen -Y sign -n techi-release -f <key> <manifest>` and writes
  `<manifest>.sig`; it refuses to overwrite.
- `verify` runs `ssh-keygen -Y verify -f <allowed_signers> -I <identity> -n techi-release
  -s <manifest>.sig`.
- `verify` also requires:
  - a recorded passing Grype scan of the same image id;
  - `dirty: false`;
  - `linux/amd64`;
  - with `--load`: the loaded image id, architecture, user and revision label equal the manifest.
- `--allow-unsigned` and `--allow-unscanned` are documented as CI-only and are **never** used for
  the VM.

The manifest binds the archive SHA-256, the image id, the commit and the base digests. The
signature over the manifest covers them all, so signing the manifest is enough.

### 6.2 Identity

| Item | Proposal [P] |
|---|---|
| Key type | Ed25519, **dedicated to releases only**. Never a login key: not `id_ed25519` and not any key in an `authorized_keys` file |
| Preferred form | `ed25519-sk` on a FIDO2 security key (OpenSSH supports `-Y sign` with `-sk` keys). The private key cannot be exported, and every signature needs a touch. Fallback: a software Ed25519 key with a strong passphrase |
| Principal (identity) | `techi-release@<site>`: a label, not a mailbox. It goes in `--identity` |
| Namespace | `techi-release` (fixed in code) |
| Generation | by the operator, on the workstation, **not in B1**: `ssh-keygen -t ed25519-sk -O resident -O verify-required -C techi-release -f [REDACTED: key file path]` (or `-t ed25519 -a 100` with a passphrase) |

### 6.3 Storage

- **Private key or handle:** the operator workstation only (and the FIDO2 device), with a
  passphrase.
- **Backup:**
  - FIDO2: a **second** security key enrolled as a second signer;
  - software key: an encrypted copy in the password manager plus an offline medium.
- It is never on the VM, never in Git, never in CI.

### 6.4 Public-key distribution

`/etc/techi/release_signers` (root 0644), one line per signer:

```
techi-release@<site> namespaces="techi-release",valid-after="20261120" sk-ssh-ed25519@openssh.com AAAA… techi-release
```

- The `namespaces=` restriction stops the key from verifying any other kind of signature.
- `valid-after` / `valid-before` bound the key's lifetime.
- The operator copies the file over SSH and installs it with `install -m 0644`.
- The fingerprint is checked out-of-band: `ssh-keygen -lf` on both ends.

### 6.5 Sign and verify

```bash
# workstation (after the build, before any copy)
python3 tools/release/release.py sign --manifest <dir>/techi-api-<c12>-linux-amd64.manifest.json --key [REDACTED: key file path]
ssh-keygen -Y check-novalidate -n techi-release -s <manifest>.sig < <manifest>   # signature well-formed
# VM (root; it loads into Docker)
sudo python3 /opt/techi/tools/release/release.py verify --manifest /opt/techi/releases/<c12>/<manifest> \
  --allowed-signers /etc/techi/release_signers --identity techi-release@<site> --load
# expected: JSON with "signature": true, "scan": {"passed": true …}, "loaded": true, image_reference sha256:<id>
```

The Phase A archive (`techi-api-db031636ee5e`) **can be signed as-is** once the key exists. Its
scan record is in the manifest. The signature is created later, and the manifest does not change.

### 6.6 Rotation, revocation, recovery

| Event | Action |
|---|---|
| Planned rotation (yearly) | add the new signer line with `valid-after`; sign new releases with it; give the old line `valid-before` (signatures are time-checked by the verifier's clock) |
| Compromise or suspicion | delete the line from `release_signers` immediately (revocation = removal; optionally also a `@revoked` line in `revoked_keys`). **Re-verify** every archive still in `releases/` against the new key: re-sign, after re-checking each archive's SHA-256 and scan record on the workstation |
| Loss | second FIDO2 key or the encrypted backup. If both are lost, a new key and a new `release_signers` are installed by the operator over SSH (host trust). Nothing unsigned is ever loaded in the meantime |
| Audit | `release_signers` changes are recorded in DECISIONS with the fingerprint; the file is root-owned and checked by the healthcheck [P, C-6 follow-up] |

## 7. C-1 … C-15 change matrix (B1-05)

All rows are **proposals, not applied**. The vehicle is INFRA-04. "No app code" means no change
under `packages/` or the legacy packages.

| ID | File (current lines) | Current behaviour | Required behaviour | Security impact | Depends on | Validation | Rollback |
|---|---|---|---|---|---|---|---|
| C-1 | `compose.linode.yaml` (whole file; `:59` topology `split`) | Linode/NPM overlay; topology "gateway on Windows (D-54)" | new `compose.onprem.yaml` (draft §7.1); `compose.linode.yaml` kept unchanged (Linode deferred) | neutral; removes NPM assumptions from the on-prem path | ADR-0017 Rev. 2 acceptance | new `tests/test_compose_onprem.py` (mirror of `test_compose_linode.py`): renders, no port, no build, internal networks, required vars | delete the new file |
| C-2 | `compose.linode.yaml:47-50`; `preflight.py:38-40` `REQUIRED`, `:100-102` domain rule | `TECHI_DOMAIN` must be a "public DNS host name" (not `.local`/`.localhost`); `TECHI_EDGE_PROXY_IP` required | the same variables, reserved for the future edge. The domain rule accepts an internal LAN name under a domain the operator controls (the TLS certificate needs it). `.local` stays refused (mDNS) | keeps Host and Origin pinning; no weakening | OD-H3-3 (edge), site naming | preflight tests for the accepted and refused names | revert the test and rule |
| C-3 | `compose.yaml:59`, `:225` (`pgdata: {}`) | named volume under `/var/lib/docker` | overlay: `volumes.pgdata.driver_opts {type: none, o: bind, device: ${TECHI_PGDATA_DIR}}`; preflight checks that `TECHI_PGDATA_DIR` is a **mount point** owned 70:70, mode 0700 | data on its own LV; a mount check prevents a silent write to the root LV (`nofail`, §5.3) | R3 LVM | render test; preflight unit test with a fake `/proc/mounts`; restore drill | remove the override; data stays on the LV |
| C-4 | `compose.yaml:8,47` (text `18.7-bookworm`); `preflight.py:262` (`--pg-uid` default 999); `tools/ci/compose-rehearsal.sh:49`, `edge-rehearsal.sh:77` (`chown 999`) | everything assumes the Debian UID 999; on this VM GID 999 is `systemd-journal` [V] | on-prem passes `--pg-uid 70`; `techi_db_password_pg` is 70:70 0400; text and CI follow the D-55 / `H2_POSTGRES_ALPINE_PLAN` work | wrong ownership = postgres cannot read its password (fails closed); no exposure | B-1 (18.7 digest), D-55 | preflight `secrets` PASS with 70; CI rehearsal on alpine | revert the flags |
| C-5 | `deploy/systemd/techi.service:3,8,13,16-17` | `After=zerotier-one.service`; ZeroTier comment (D-54); `compose.linode.yaml`; preflight without `--pg-uid` | `techi-onprem.service`: no ZeroTier, `-f compose.onprem.yaml`, `--pg-uid 70`; `Wants=` on the LV mounts (`RequiresMountsFor=/srv/techi/pgdata /var/backups/techi`) | the unit refuses to start when an LV is not mounted | C-1, C-3, R3 | `systemd-analyze verify`; dry `systemctl start` with a failing preflight must not start containers | disable or remove the unit |
| C-6 | `preflight.py:292`, `monitor.py:265`, `promote.py:158`, `deploy/bin/techi-backup-run:28` | hard-coded `compose.linode.yaml` | one setting, e.g. `--overlay`/`TECHI_COMPOSE_OVERLAY` (default unchanged), validated to be a plain file name inside the project dir | prevents a path injection by construction (name only, no `/`) | C-1 | unit tests per tool; existing tests unchanged | revert |
| C-7 | `preflight.py:17,209`; `monitor.py:12` | messages cite Linode plans (D-28) and LINODE_DEPLOYMENT_DESIGN | neutral wording ("needs ≥ 3.5 GiB"); thresholds unchanged (70/85 %) | none | — | message tests | revert |
| C-8 | `deploy/host/docker-user-metadata.rules` | drops [REDACTED: link-local address] (the Linode metadata endpoint) | optional on Hyper-V (no guest metadata service [A]); keep it as defence in depth if the VM is ever moved | neutral | — | `iptables -S DOCKER-USER` | delete the rule |
| C-9 | `compose.linode.yaml:26-31`; `compose.yaml` `mem_limit` values | sized for a 4 GB plan: PG `shared_buffers 256MB`, 1 GiB; api 1.5 GiB | keep for B; revisit with MT5: about 7.25 GiB usable [V], budget PG 1 G + api 1.5 G + MT5 ≤ 2.5 G + OS/cache | OOM containment per service | MT5 phase | PSI and OOM counters (healthcheck) | — |
| C-10 | `compose.yaml:129-130` (`proxy` 127.0.0.1:[REDACTED: port]); overlay resets ports | no published port on-prem | unchanged for headless B. Path T (§9.3) re-enables `proxy` **on 127.0.0.1 only**, as a separate overlay profile, after G-7 | the only publisher, bound to loopback, so not reachable from the LAN | G-7 | render: the only port is `127.0.0.1:…`; preflight learns this one allowed exception | drop the profile |
| C-11 | `compose.yaml:228-236` secrets; `preflight.py:58-59,145-175` | file secrets; 0700 dir; 0400 files by UID; KEK 32 bytes | unchanged; for MT5 later the gateway files of ADR-0017 App. A | — | — | preflight `secrets` PASS | — |
| C-12 | `compose.yaml` `depends_on`; `techi.service:16` | postgres healthy → migrate exit 0 → api; `--no-build --pull never`; 300 s | unchanged; plus a **headless** start target for B (`up -d --wait postgres` then `run --rm migrate`) | — | — | §10 R6 | `stop` |
| C-13 | `/etc/docker/daemon.json` (absent [V]) | daemon defaults | operator-owned proposal: `{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"5"},"no-new-privileges":true,"default-address-pools":[{"base":"<pool>/16","size":24}],"live-restore":false}` (live-restore: evaluate later). Applying it restarts Docker | pools that never overlap office VLANs; caps logs for any container started outside Compose | site record (pools) | `docker info`; `ip -br a` after restart | restore the previous file (none) and restart |
| C-14 | `.github/workflows/ci.yml:46-49` (3.11 / 3.13) | host tools never tested on 3.14 in CI; 156 passed locally under 3.14 [V] | add a 3.14 job limited to `tests/test_preflight.py tests/test_deploy_kit.py tests/test_backupctl.py tests/test_release.py` | catches a stdlib change on the VM's Python | — | CI green | remove the job |
| C-15 | `auth_readiness.py:20-56`; `cli.py:249-291`; `security/auth.py:189-198,266-273,475-482` | **answered in §9**: the api refuses to start without an enrolled admin or an open window; enrolment needs an admin-network client | no code change in B1; a bootstrap procedure (§9) | TOTP never bypassed | §9 decisions | §9.4 | — |

### 7.1 Draft `compose.onprem.yaml` (PROPOSED; not written to the repository)

```yaml
# TECHI Agent Quant — on-prem overlay (INFRA-04 DRAFT; ADR-0017 Rev. 2). NOT DEPLOYED.
#   docker compose -f compose.yaml -f compose.onprem.yaml --env-file /opt/techi/techi.env config
services:
  postgres:
    command: ["postgres", "-c", "log_min_duration_statement=1000",
              "-c", "password_encryption=scram-sha-256", "-c", "shared_buffers=256MB",
              "-c", "max_connections=30", "-c", "max_wal_size=1GB"]
    cpus: 1.0
    stop_grace_period: 60s
  migrate:
    build: !reset null
    image: ${TECHI_API_IMAGE:?set TECHI_API_IMAGE (release.py verify --load)}
    environment: {MAQ_API_REQUIRE_POSTGRES: "1", MAQ_LOG_FORMAT: json}
    cpus: 1.0
    pids_limit: 128
  api:
    image: ${TECHI_API_IMAGE:?set TECHI_API_IMAGE}
    environment:
      MAQ_API_ALLOWED_HOSTS: ${TECHI_DOMAIN:?set TECHI_DOMAIN},127.0.0.1
      MAQ_API_PUBLIC_ORIGIN: https://${TECHI_DOMAIN:?set TECHI_DOMAIN}
      MAQ_API_TRUSTED_PROXIES: ${TECHI_EDGE_PROXY_IP:?set TECHI_EDGE_PROXY_IP}
      MAQ_API_ADMIN_NETWORKS: ${TECHI_ADMIN_NETWORKS?set TECHI_ADMIN_NETWORKS (may be empty)}
      MAQ_API_REQUIRE_POSTGRES: "1"
      MAQ_API_ENABLE_PAID_ANALYSIS: "0"
      MAQ_LOG_FORMAT: json
      MAQ_STATE_DIR: /var/lib/techi/state
      MAQ_DEPLOYMENT_TOPOLOGY: single_host     # one VM (ADR-0017 Rev. 2); MT5 later on mt5link
    networks: !override
      ingress: {ipv4_address: "${TECHI_API_INGRESS_IP:?set TECHI_API_INGRESS_IP}"}
      backend: {}
      egress: {}
    cpus: 1.5
    stop_grace_period: 30s
  proxy:
    profiles: ["local-caddy"]          # Path T re-enables it on 127.0.0.1 only (C-10), after G-7
    ports: !reset []
  backup:   {build: !reset null, image: "${TECHI_BACKUP_IMAGE:?set TECHI_BACKUP_IMAGE}", cpus: 1.0, pids_limit: 64}
  restore:  {image: "${TECHI_BACKUP_IMAGE:?set TECHI_BACKUP_IMAGE}", cpus: 1.0, pids_limit: 64}
  # state-snapshot: identical to compose.linode.yaml
volumes:
  pgdata:
    driver: local
    driver_opts: {type: none, o: bind, device: "${TECHI_PGDATA_DIR:?set TECHI_PGDATA_DIR (the lv_pgdata mount point)}"}
networks:
  ingress:
    internal: true
    ipam: {config: [{subnet: "${TECHI_INGRESS_SUBNET:?set TECHI_INGRESS_SUBNET}"}]}
  egress: {}
```

Untested points [P]:
- the merge of `volumes.pgdata` over `pgdata: {}`;
- the first-run behaviour of the bind on an empty LV root, where `lost+found` sits beside
  PG 18's `18/docker`;
- `single_host` without a gateway URL (the runtime may warn about a contradiction).

All three must be covered by the C-1 and C-3 tests.

## 8. Secrets and backup design (B1-06)

### 8.1 Docker file secrets (no change; design restated) [V, code]

| File in `/etc/techi/secrets` | Owner | Mode | Read by | Generation (Phase B, root, on the VM) |
|---|---|---|---|---|
| `techi_db_password` | 10001:10001 | 0400 | migrate, api, backup, restore | `python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(32))"` |
| `techi_db_password_pg` | **70:70** | 0400 | postgres entrypoint | `install` of the **same bytes** (the preflight compares the hashes) |
| `techi_kek_v1` | 10001:10001 | 0400 | api only | `maq-api secrets init` (or `head -c 32 /dev/urandom`); exactly 32 bytes |
| `techi_session_key` | 10001:10001 | 0400 | api only | `token_urlsafe(48)`; ≥ 32 characters |

- Generation runs under `umask 077` in `/etc/techi/secrets`. No value is ever printed, put in an
  environment variable, passed as an argument, kept in shell history, or put in Git or CI.
- Compose mounts them as `/run/secrets/*`. `serve --behind-proxy` refuses secrets from the
  environment.
- The secrets created for the headless Phase B are **test-only**. No real data is allowed until
  backups work (B-4), and they are rotated before any real use.

### 8.2 PostgreSQL credentials

- One application role, `techi` (`POSTGRES_USER`), with SCRAM-SHA-256 (`--auth-host=scram-sha-256
  --auth-local=scram-sha-256`, `password_encryption=scram-sha-256`) [V].
- PostgreSQL is only on the internal `backend` network [V]. Nothing is published.
- **Rotation [P]:**
  1. `ALTER ROLE techi PASSWORD …` through `docker compose exec postgres psql`, with the new
     value read from a file, never typed on the command line;
  2. replace both files;
  3. restart migrate, api and backup.

  The procedure goes into INFRA-04.

### 8.3 API secrets

- The KEK protects the credential store with AES-256-GCM + AAD (`maq_api.security`) [V].
- Before storing anything, run `maq-api secrets export-recovery` (the passphrase is prompted).
  The recovery file goes to the operator's offline storage, **never** with the backups
  (`deploy/runbooks/disaster-recovery.md` §2) [V].
- `rotate-kek` and `retire-kek` exist [V].
- The session key only signs CSRF/session material. Rotating it signs everyone out, which is
  acceptable.

### 8.4 Backup encryption with age [V, code; tool not installed]

- **Flow:**
  1. `backup` (pg_dump + audit anchor) and `state-snapshot` write plaintext to
     `/run/techi/backup-staging` (tmpfs, 10001 0700);
  2. `techi-backupctl seal` encrypts each payload to the **public** recipients
     (`/etc/techi/backup/age-recipients.txt`), checks the ciphertext and writes a set manifest;
  3. only then is the plaintext removed;
  4. sealed sets go to `/var/backups/techi` (`lv_backup`).
- **Refusals:**
  - the recipients file is refused if it contains `AGE-SECRET-KEY`;
  - plugin identities and passphrase-encrypted identities are refused for `decrypt`;
  - `seal`, `decrypt` and `verify --identity` exit 3 until `age` is approved.
- **Keys:** the operator creates the age identity **offline** on the workstation (`age-keygen`).
  Two copies: the password manager and an offline medium. Only the `age1…` public line goes to
  the VM. Optionally add a second recipient (a backup identity) so that one lost key is
  survivable [P].
- **Package:** Ubuntu `age 1.2.1-1build1` is the candidate [V]. D-06 approval is needed: Ubuntu
  CVE status and GHSA-32gq-x56h-299c (ADR-0017 App. D).
- **Capacity:** `/run` is about 1.45 GiB [V]. A cycle stages dump + state tar, so the
  database must stay well below about 1 GiB compressed, or staging moves to a dedicated tmpfs.
  This is checked by the `staging` preflight and the healthcheck [P].

### 8.5 Off-VM storage [P; ADR-0017 Rev. 2 Decision 8]

- **Pull, not push:** a separate office device (not the Hyper-V host's disks) pulls the sealed
  sets over SSH with a **restricted** account on the VM. That account:
  - is a dedicated key-only login [REDACTED: user name];
  - is limited by `authorized_keys` options to
    `command="rrsync -ro /var/backups/techi",restrict`;
  - can read only `/var/backups/techi`.

  A compromised VM therefore cannot delete the off-VM history.
- The off-VM copy is age ciphertext only. The device keeps its own retention, at least 30 days.
- **Open:**
  - the restricted account needs read access to the root 0700 directory, through an ACL or a
    group-readable sealed-set subdirectory. This needs a design decision and is not in B1;
  - the off-site copy is OD-H3-8;
  - S3 is BLOCKED (D-06).
- Hyper-V checkpoints and exports are **not** backups (ADR-0017 Rev. 2 Decision 8 L2). They are
  also secret-bearing.

### 8.6 Restore verification (ADR-0017 App. C RC-1…RC-8) [V, procedure exists]

| Drill | Command | Pass |
|---|---|---|
| RC-4 decrypt offline | `techi-backupctl verify --identity <file> --work-dir <tmpfs>` on the **workstation** | plaintext SHA-256 = manifest |
| RC-1 new-DB restore | `docker compose --profile backup run --rm restore <dump>` (into `techi_restore`) | exit 0, table count, `alembic_version` = `0004a` |
| RC-2 anchor | `maq-api audit verify-config --anchor <anchor>` | passes; fails on a tampered copy |
| RC-3 state | `maq audit verify` on the restored `events.db` | passes |
| RC-5 promote | `techi-restore-promote` (dry run, then `--apply --confirm "PROMOTE <db> TO techi"`) | `ready` passes; the previous DB is kept |
| RC-8 crash | Hyper-V hard power-off **before any real data** | PG restarts unattended, checksums clean |

**No RPO/RTO is claimed** until D1/D2/D6 measure them.

## 9. API bootstrap analysis (B1-07)

### 9.1 What the code requires [V]

1. **`maq-api serve --behind-proxy`** (the image CMD) runs `serve_refusals` (`cli.py:249-291`)
   and refuses (exit 2) unless all of the following hold:
   - workers = 1;
   - `ALLOWED_HOSTS`, `TRUSTED_PROXIES` and `PUBLIC_ORIGIN` are set;
   - docs are off;
   - every secret comes from a `*_FILE`, and the session key is set;
   - the DB is PostgreSQL;
   - `ADMIN_NETWORKS` are private;
   - **`auth_ready`** (`auth_readiness.py:20-56`) is true: the `operators` table exists, **an
     active admin exists that has TOTP enabled or `enrolment_expires_at > now`**, and the KEK
     is available.
2. **`maq-api admin create`**:
   - is host-only and prompts for the password;
   - refuses unless the DB is at head (`0004a`) **and** the credential store (KEK) is available;
   - opens a **24 h** enrolment window.
3. **Migrations:** the `migrate` service runs `db upgrade` as 10001 with the DB password only.
   The api never auto-migrates (`MAQ_API_AUTO_MIGRATE=0`) and refuses a schema that is not at
   head.
4. **TOTP enrolment over the web** (`/auth/totp/enrol*`) needs a password sign-in
   (enrolment-stage session) **and** a client address inside the admin network
   (`auth.py:475-482`).
   - Behind the proxy, loopback is **not** local (`loopback_is_local=False`, R5-D).
   - The cloud/on-prem env keeps `TECHI_ADMIN_NETWORKS` empty, and the preflight warns
     otherwise.
   - With no edge and no admin network, web enrolment is impossible.
5. **Host enrolment** (`admin enrol-totp`) exits 3 while `HOST_TOTP_ENROLMENT_ACTIVATED = False`.
6. **Consequences:**
   - with no admin, the api container exits 2 at start and `restart: unless-stopped` loops it;
   - `systemctl start techi` (`up --wait`) fails;
   - inside a window without enrolment, the api starts but no one can sign in, which is safe but
     useless;
   - after 24 h the api refuses again (`admin reset-mfa` reopens the window).

**Answer:** the API **cannot start without an operator account**, and it cannot become usable
until a TOTP enrolment path exists. This is by design (D-42). Nothing in B1 changes it.

### 9.2 Safe bootstrap procedure (no bypass)

| Stage | What | Needs |
|---|---|---|
| **BS-0 headless (first execution)** | `postgres` up (healthy) → `migrate` (exit 0, revision `0004a`) → `docker compose run --rm --no-deps migrate ready --no-auth --require-postgres` → **api not started**, the unit not enabled | B-1, B-2, R1, R3, C-1/C-3/C-4/C-5 |
| **BS-1 credential store** | `maq-api secrets init` (if not generated in §8.1), `secrets status`, **`secrets export-recovery`** to offline storage | BS-0 |
| **BS-2 admin path** (one of the two below) | — | an operator decision (OD-B1) |
| ↳ **Path H (host enrolment)** | ADR-0015 amendment accepted → a reviewed change of `HOST_TOTP_ENROLMENT_ACTIVATED` → `admin create` → `admin enrol-totp` on the VM's terminal (password + fresh TOTP claimed once + recovery codes) → api starts with an enrolled admin; no admin network ever | a **lock change** (outside B1/B; separate approval) |
| ↳ **Path T (tunnel + loopback edge)** | the existing 3.2a local topology on the VM: edge on `127.0.0.1:<port>` only; `TRUSTED_PROXIES` = the edge's fixed address; `ADMIN_NETWORKS` = the edge network's **gateway /32** (= processes on the VM itself); `admin create` → api starts inside the window → the operator runs `ssh -L <port>:127.0.0.1:<port> <vm>` and enrols in the browser | **G-7** (no passing edge image); C-10; a preflight exception for that one loopback port |
| **BS-3 verify** | `maq-api ready --json` (auth included), `techi-healthcheck`, sign-in with TOTP, `admin list` shows `enrolled` | BS-2 |

### 9.3 Why not a tunnel straight to the api

A direct tunnel to the api's HTTP port (no edge) needs:
- a published port, which the preflight refuses;
- `PUBLIC_ORIGIN=http://127.0.0.1:<port>`, because behind the proxy only the public origin may
  send non-GET requests (`settings.py:233-241`);
- a fake `TRUSTED_PROXIES` value, because the setting must be non-empty;
- the `__Host-` Secure cookie over plain HTTP. Browsers allow it on `127.0.0.1` [A], but this
  breaks the "TLS everywhere" rule (ADR-0017 Rev. 1);
- an admin network for the Docker gateway, which then counts **every** VM-local process as an
  admin. Path T has the same trust, but there it goes through an edge.

**This is not recommended.** Path T reproduces the CI-tested local model (`compose-rehearsal`,
`edge-rehearsal`) and keeps every invariant.

### 9.4 Path T residual risks

- Anyone with a shell on the VM counts as the admin network during the 24 h window. This is the
  same trust as host enrolment, and SSH is keys-only after R2a.
- `TECHI_ADMIN_NETWORKS` must be emptied again after enrolment, and the preflight must warn if
  it stays set.
- The loopback edge must never be published on `eth0`. A render test is required.

## 10. Complete installation runbook (B1-08)

The columns are command, privilege, expected result, verification, rollback, risk, and the
approval it needs. **Every stage after R0 is EXECUTION and needs the approval named. B1 executed
none of them.**

| Stage | Command (section) | Privilege | Expected / verify | Rollback | Risk | Approval |
|---|---|---|---|---|---|---|
| **R0 read-only** | §4.2 + §5.1 + `docker info --format '{{.SecurityOptions}}'`; `sudo aa-status \| grep docker-default`; `sudo ls -la "<second-account-home>/.ssh"` [REDACTED: host account detail] | root (read-only) | values recorded in the site record; VFree ≥ 62 GiB; UFW inactive; `50-cloud-init.conf` content known | none | none | **GO (B1 covers it as preparation; the operator runs it)** |
| R0b Hyper-V | checkpoint "pre-TECHI-R1" (no secrets exist yet); Dynamic Memory off; one time source; Secure Boot decision | Hyper-V admin | checkpoint listed | revert the checkpoint | low | operator |
| **R1 directories** | §3 R1 | root | `stat` as listed | `rmdir` (empty) | low | **R1** |
| **R2a SSH** | §4.3 (armed rollback, second session, console) | root | `sshd -T` values; key login OK; password login refused | delete the drop-in + reload / the timer | medium (lock-out) | **R2** |
| **R2b firewall** | §4.4 (armed rollback) | root | `ufw status verbose`; new SSH OK from `<mgmt>`; refused elsewhere; Docker chains intact | `ufw --force disable` / the timer | medium (lock-out) | **R2** |
| **R3 LVM** | §5.1 gate → §5.2 → §5.3 → §5.4 (reboot test optional) | root | 3 LVs, labels, fstab UUIDs, mounts with options, owners 70 / 10003 / 0, VFree ≈ 25 GiB | §5.5 (before data only) | **high** (format / boot) | **R3** |
| R4 daemon.json | C-13 | root | `docker info` log driver and pools; `systemctl restart docker` (no TECHI containers exist) | remove the file, restart | medium | **R4 (operator-owned)** |
| R5 signing key | §6.2 on the workstation; `release_signers` to the VM | operator workstation; root for `install` | fingerprint matched out-of-band | remove the line | low | **R5** |
| R6 source | `git archive db03163` (or the INFRA-04 commit) → `~/incoming` → `sudo tar -xzf … -C /opt/techi --strip-components=1`; `sudo chown -R root:root /opt/techi` | user; root for the extract | `ls /opt/techi/compose.yaml`; **no `._*` files** (`find /opt/techi -name '._*'` empty) | `rm -rf /opt/techi/*` (except releases) | low | **R6** (needs INFRA-04 merged if C-1…C-6 are used) |
| R7 release | §6.5 sign (workstation) → `scp` → `sudo install` → `sudo release.py verify … --load` | root (docker) | `signature: true`, `scan.passed: true`, `loaded: true`, `image_reference` | `sudo docker image rm <id>`; remove the release dir | low | **R7** (needs B-2) |
| R8 PG + backup image | verify the 18.7-alpine digest and a fresh Grype run (≥ 2026-11-22T04:08Z); build, scan and sign the `techi-backup` release; R7 for it | workstation; root on the VM | 0 Critical; digest recorded in D-55 | remove the images | low | **R8** (needs B-1) |
| R9 secrets (test-only) | §8.1 in `/etc/techi/secrets` under `umask 077` | root | `techi-preflight` `secrets` PASS (`--pg-uid 70`) | `shred -u` the files | medium (secret handling) | **R9** |
| R10 env + units | `techi.env` 0640 from the template (+ `TECHI_PGDATA_DIR`); install the C-5 unit **disabled**; `techi-tmpfiles.conf` + `systemd-tmpfiles --create` | root | `techi-preflight --compose --pg-uid 70` all PASS; `systemd-analyze verify` | remove the files, `daemon-reload` | low | **R10** |
| **R11 headless start (BS-0)** | `C="docker compose --env-file /opt/techi/techi.env -f compose.yaml -f compose.onprem.yaml"`; `sudo $C up -d --wait --no-build --pull never postgres`; `sudo $C run --rm migrate`; `sudo $C run --rm --no-deps migrate ready --no-auth --require-postgres` | root | postgres healthy; `revision: 0004a (head 0004a)`; ready OK; `$C ps` shows **no api** | `sudo $C down` (volumes stay; the LV keeps the data) | medium | **R11 = Phase B start approval** (needs B-1, B-2, B-6) |
| R12 credential store | BS-1 | root | `secrets status` available; recovery file stored offline | — | medium | **R12** |
| R13 admin path | Path H **or** Path T (§9.2) | root | BS-3 | `admin reset-mfa`; stop api | high (auth) | **R13** + lock-change approval (H) or G-7 closure (T) |
| R14 backups | `age` install (D-06) → recipients → `techi-backup-run --execute` → seal → RC-4/RC-1/RC-2 | root | a verified sealed set; drills pass | prune is dry-run by default | medium | **R14** (needs B-4) |

**Abort at any stage:** `sudo systemctl stop techi` (if installed) or `sudo $C stop`. Volumes
and LVs stay. Rollback per stage as listed.

## 11. Risk register

| ID | Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|---|
| RK-1 | SSH lock-out in R2 | medium | high | the armed `systemd-run` rollback, a second session, the console, the checkpoint | operator |
| RK-2 | Formatting the wrong device in R3 | low (with gates) | critical | new-LV-only safeguards, no `-F`, literal paths, R0 review | operator |
| RK-3 | A bad fstab line blocks the boot | low | high | `nofail`, `findmnt --verify`, a reboot test in the window, console | operator |
| RK-4 | postgres writes to the root LV when `lv_pgdata` is unmounted (`nofail`) | low | medium | `RequiresMountsFor` (C-5), the preflight mount check (C-3), a root-owned mount point | TECHI |
| RK-5 | `lvremove` after real data (discards) | low | critical | rollback only before data; a verified backup first | operator |
| RK-6 | Docker-published ports bypass UFW | low today (none) | high | no ports; the edge on loopback (Path T) or `DOCKER-USER` filters (§4.5) | operator/TECHI |
| RK-7 | Signing key compromise | low | high | FIDO2 `-sk`, namespace-restricted signers, a revocation procedure | operator |
| RK-8 | age identity loss | low | critical (backups unreadable) | two copies plus an optional second recipient; RC-4 drill after every key change | operator |
| RK-9 | KEK only on the VM | medium | high | `export-recovery` before any data; offline storage | operator |
| RK-10 | Hyper-V checkpoints and exports leak secrets | medium | high | encrypted, restricted host storage; checkpoints only before secrets exist, or treated as secret | operator |
| RK-11 | `/run` tmpfs too small for staging | low (small DB) | medium | the preflight `staging` check, the healthcheck; a dedicated tmpfs if needed | TECHI |
| RK-12 | Untested Docker 29.10 / Compose 5.7.1 / Ubuntu 26.04 combination | medium | medium | the Phase A render on the VM; D-06 records; the R11 headless trial before any api | TECHI |
| RK-13 | Path T: every VM-local process counts as admin during the window | low | medium | SSH keys only, a short window, empty `ADMIN_NETWORKS` afterwards | TECHI/operator |
| RK-14 | Second local account [REDACTED: host account detail] with an unknown purpose | low | medium | `AllowUsers`; R0 `authorized_keys` check; the operator decides to keep or remove it | operator |
| RK-15 | [REDACTED: boot hardening state] (OD-A2); kdump reserves 512 MiB | low | low | operator decision; RAM budget in C-9 | operator |

## 12. Outstanding blockers

| ID | Blocker | Blocks | Earliest |
|---|---|---|---|
| B-1 | PostgreSQL 18.7-alpine digest + fresh Grype verification (D-55 draft) | R8, R11 | 2026-11-22T04:08Z |
| B-2 | Release-signing key (§6) not generated | R7, R11 | after R5 approval |
| B-3 | `techi-backup` image (depends on B-1) | R8, R14 | after B-1 |
| B-4 | `age` (D-06) | R14, so **no real data** | operator decision |
| B-5 | G-7: no edge image passes the gate | Path T, any dashboard access | an upstream rebuild |
| B-6 | INFRA-04 (C-1…C-7, C-10, C-14) not written or merged | R6 (the on-prem files), R10, R11 | after approval to write |
| B-7 | ADR-0016/0017 Rev. 2 and D-55…D-58 Rev. 2 are Proposed and uncommitted | the formal basis for R11 | operator review |
| B-8 | Host TOTP enrolment not activated (ADR-0015 amendment) | Path H | separate lock-change approval |
| B-9 | The off-VM pull account's read access design (§8.5) | the off-VM copy | design decision |

## 13. GO / NO-GO

| Item | Verdict |
|---|---|
| R0 read-only checks, R0b Hyper-V checkpoint | **GO** |
| R1 directories | **CONDITIONAL GO**: approval R1 |
| R2 SSH + firewall | **CONDITIONAL GO**: approval R2, in a console-attended window, with `<mgmt-v4>`/`<mgmt-v6>` decided |
| R3 LVM | **CONDITIONAL GO**: R0 output reviewed, then approval R3 |
| R4 `daemon.json` | **CONDITIONAL GO**: operator-owned, with the address pools decided |
| R5 signing key | **GO to prepare**: the operator generates it |
| INFRA-04 drafting (C-1…C-7, C-10, C-14; tests) | **CONDITIONAL GO**: approval to change deployment configuration |
| R6–R10 | **NO-GO** until B-2 and B-6 |
| R11 headless start (BS-0) | **NO-GO** until B-1, B-2, B-6, B-7 |
| api start, R13 | **NO-GO** until B-5 (Path T) or B-8 (Path H) |
| Real data, broker credentials, MT5/Wine, any lock change | **NO-GO** (out of scope) |

## 14. Exact operator approvals required for execution

| # | Approval | Covers | Precondition |
|---|---|---|---|
| A-R0 | none (read-only) | §4.2, §5.1, Docker/AppArmor checks; the result shared in the site record | — |
| A-R1 | "Approve R1 directories" | §3 commands only | R0 done |
| A-R2 | "Approve R2 SSH + UFW with mgmt sources `<…>`" | §4.3 + §4.4 | console attended; checkpoint taken; R0 shows the key login works |
| A-R3 | "Approve R3 LVM: lv_pgdata 12G, lv_mt5 10G, lv_backup 15G" | §5.2–§5.4 | R0 VFree reviewed; checkpoint |
| A-R4 | "Approve R4 daemon.json with pools `<…>`" | C-13 | no TECHI containers |
| A-R5 | "Approve the release-signing identity `<principal>` (sk / software)" | §6 | — |
| A-INFRA04 | "Approve writing INFRA-04 (C-1…C-7, C-10, C-14 + tests)" | repository change on a branch; commit and push still separate | — |
| A-COMMIT | "Approve the commit of the INFRA-03 drafts and the Phase A / B1 reports" (and push) | Git | review done |
| A-R6…R10 | "Approve R6–R10" | source, release, secrets (test-only), env, units (disabled) | B-2, B-6 |
| A-R11 | "**Approve Phase B headless start**" | postgres + migrate + ready; no api | B-1, B-2, B-6, B-7 |
| A-R13 | "Approve Path H" (with the lock change) **or** "Approve Path T" (after G-7) | the admin path, api start | its own preconditions |
| A-R14 | "Approve age (D-06) and backups" | the backup cycle and drills | B-3, B-4 |

**STOP — AWAITING EXPLICIT OPERATOR APPROVAL.**
