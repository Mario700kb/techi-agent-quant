# ADR-0017: On-premises deployment on one Ubuntu VM on a Microsoft Hyper-V host

- Status: **Proposed** (Revision 2 draft, 2026-11-16, INFRA-03 / OD-1; documentation only). It
  must not be marked Accepted without the operator's explicit approval of this text and of the
  open decisions. **Nothing is installed or deployed. INFRA-07 has not passed. G-7 is open.**
- **Revision 2 (2026-11-16, INFRA-03, operator infrastructure decision):**
  - Proxmox is replaced by **Microsoft Hyper-V**;
  - the three VMs (app, mt5, disposable Wine PoC) are replaced by **exactly one Ubuntu 26.04.1 LTS
    VM**;
  - MT5/Wine is co-located in that VM (ADR-0016 Revision 2);
  - firewall, networking, routing and host access are **operator-owned**;
  - Redis is reserved and not deployed.

  The Revision 1 access policy is **unchanged**: office LAN only, TLS on the LAN, no VPN, no port
  forwarding, and the LAN is untrusted. The full Revision 1 text is kept below in "Revision 1
  record" and is superseded where Revision 2 differs.
- **Revision 1 (2026-11-16, H3-C operator access amendment):** office LAN only; ZeroTier removed.
  Its text is kept in the Revision 1 record.
- Previous title (Revision 1): "On-premises deployment on a dedicated Proxmox server".
- Date: 2026-11-16
- Supersedes on acceptance: **ADR-0014**, as the production **site**. ADR-0014's security
  requirements carry over unless this ADR says otherwise. Linode is **deferred, not rejected**;
  there is no Linode production deployment.
- Amends on acceptance: as Revision 1, plus D-56, D-57 and D-58 Revision 2
  (`docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` §8).
- **Not authorized by this revision:** installation, VM or LVM changes, Docker or Compose changes,
  scripts, deployment, network or firewall changes, dependency upgrades, or any lock change.

## Revision 2 (proposed)

### Context

- The operator selects one physical Microsoft Hyper-V host and exactly one Ubuntu VM. Its current
  values, as **operator-provided** facts not measured by TECHI:
  - 8 vCPU, about 8 GB RAM, about 127 GB virtual disk;
  - LVM `ubuntu-vg` about 123.95 GiB, with 61.97 GiB free and an ext4 root of about 62 GiB;
  - Docker Engine 29.10.0 and Docker Compose 5.7.1, with the Docker root `/var/lib/docker` on
    overlayfs.
- FastAPI, the dashboard, PostgreSQL, the eventual TLS edge and MT5/Wine all run in that VM.
- The application stack is already portable: `compose.yaml` plus an overlay, digest-pinned
  images, file secrets, internal networks, and native-Linux CI rehearsals (`compose-linux`,
  `edge-linux`).
- The repository's tested host baseline is Ubuntu 24.04. Ubuntu 26.04.1, Docker 29.10.0 and
  Compose 5.7.1 are **installed, not verified** (D-06, Appendix D).

### Decision (proposed)

1. **Host and guest responsibilities.**

   | Layer | Owner | Scope |
   |---|---|---|
   | Physical host, Hyper-V, host OS patching, VHDX storage, checkpoints/exports, UPS | operator | outside this repository |
   | Network, VLANs, routing, firewall, host access controls | operator | TECHI states the required flows and tests them; it never configures them |
   | Ubuntu guest OS, LVM, Docker daemon configuration | operator, following TECHI runbooks | TECHI supplies read-only checks and templates |
   | Compose project, images, secrets layout, timers, health checks | TECHI (deployed by the operator) | this repository |

   No TECHI workload runs on the Hyper-V host.
2. **VM resources and growth.**
   - Initial: 8 vCPU; about 8 GB of **static** memory (Hyper-V Dynamic Memory off); a VHDX of
     about 127 GB; ext4 on LVM.
   - RAM goes to 12 GB on any of:
     - MemAvailable below 30 % sustained;
     - PSI memory `some avg60` ≥ 10 during market hours;
     - any OOM kill;
     - a measured MT5 steady RSS above 1.5 GB.
   - vCPUs are added when PSI cpu `some avg60` stays above 20.
   - Disk: Decision 5.
   - VHDX: if it is dynamically expanding, the host keeps free space of at least (maximum − current
     VHDX size). A full host volume pauses the VM.
3. **Services** (`compose.yaml` + a new `compose.onprem.yaml`, to be written in INFRA-04): no
   `build:`, every site value is a required `TECHI_*` variable, and no site address or domain is
   kept in Git.

   | Service | Identity | Networks | Restart | Health |
   |---|---|---|---|---|
   | postgres 18.7 (D-55 draft) | 70 if D-55 is accepted (alpine), 999 otherwise | backend | unless-stopped | `pg_isready` |
   | migrate (one-shot) | 10001 | backend | no | exit 0 |
   | api (dashboard served by the api, ADR-0009) | 10001 | ingress, backend, mt5link, egress | unless-stopped | `/api/v1/livez` plus the host command `maq-api ready` |
   | mt5 (ADR-0016 Rev. 2; opt-in profile until the PoC passes) | 10003 | mt5link, mt5egress | on-failure:5 | gateway `/health` |
   | edge (TLS terminator) | 10002 | ingress plus the approved LAN 443 | unless-stopped | local health | **BLOCKED (G-7, OD-H3-3)** |
   | backup / restore / state-snapshot | 10001 | backend / none | no | exit 0 |

   **Redis is reserved, not deployed.** No component uses it, and ADR-0009 and
   `docs/phase-3/DOCKER_TOPOLOGY.md` exclude it. Adding it needs an approved consumer, a D-06
   review and an amendment to this ADR.
4. **Networks.**
   - `backend`, `ingress` and `mt5link` are internal.
   - `egress` (api) and `mt5egress` (mt5) are outbound only; the operator filters them.
   - No service publishes a port except the edge, on the approved LAN address.
   - Docker address pools and the fixed Compose subnets must not overlap any office network. The
     values live in the site record, never in Git.
5. **Storage.**
   - Separate LVs for the PostgreSQL data, the MT5 prefix and the local sealed backups (Appendix
     A/B).
   - About 25 GiB of the VG stays unallocated for LVM snapshots and growth.
   - An LV is extended when it reaches 70 % used; a VHDX expansion is requested when VG free
     drops below 15 GiB.
6. **Exposure (Revision 1, unchanged).**
   - No public inbound access, no port forwarding, no VPN.
   - Approved office subnets only, over TLS only, including on the LAN.
   - TOTP is mandatory, and the LAN is untrusted.
   - Everything else of ADR-0014's access model stays mandatory.
7. **Secrets.**
   - Files only (D-32). `/etc/techi/secrets` is 0700 root, and each file is 0400, owned by the UID
     of the service that reads it.
   - The KEK is mounted only into the api.
   - Not hardware-backed: Hyper-V administrators, VM checkpoints/exports and the VHDX can all
     expose it.
   - Disk encryption at rest: OD-H3-7.
   - The DEMO credential shares the VM with the KEK (D-58 Rev. 2).
8. **Backups.**

   | Layer | What | Where | Notes |
   |---|---|---|---|
   | L1 authoritative | age-sealed `pg_dump` + state snapshot + audit anchor, every 6 h (`deploy/techi_ops/backup.py`) | a local copy on its own LV **and an off-VM copy** | the off-VM copy is **pulled** by a separate office device (not the Hyper-V host's disks) through a read-only restricted account, so a compromised VM cannot delete history. Off-site copy: OD-H3-8. `age` still needs D-06 approval: today `seal` exits 3 (BLOCKED) |
   | L2 Hyper-V | checkpoints/exports | operator-owned, encrypted, restricted | crash-consistent, or file-system-consistent with the guest VSS daemon; **never application-consistent for PostgreSQL**; secret-bearing (KEK, DEMO credential, DB); never counted as a database recovery until a drill proves it. Checkpoints live on host storage and **are not backups** |
   | L3 MT5 prefix | age-sealed snapshot | the local backup LV (off-VM optional) | before terminal updates, and weekly |

   **No RPO/RTO is guaranteed before the restore drills pass** (D-38 wording). Recovery criteria:
   Appendix C.
9. **Shared failure domains.** The host, the VHDX, the kernel, the Docker daemon, the filesystem,
   the network stack, time, the patch window and the VM backups are shared by every service. They
   are accepted with the compensating controls in Appendix C.
10. **Monitoring.**
    - `techi-healthcheck` runs every 5 min.
    - Checks still to add: `mt5_link`, certificate expiry, OOM and restart counts, VG and inode use.
    - Alerts are outbound only (email: OD-12), with an off-site dead-man heartbeat (OD-H3C-7).
11. **Administration.**
    - Hyper-V and Windows host administration is operator-owned.
    - Guest SSH uses keys only.
    - There is no remote access path (Revision 1). Recovery never weakens authentication (D-44).
12. **Unchanged invariants.**
    - `BROKER_WRITES_LOCKED = True`, `MANUAL_DEMO_WRITES_ENABLED = False`,
      `AUTO_DEMO_WRITES_ENABLED = False`, `HOST_TOTP_ENROLMENT_ACTIVATED = False`.
    - Images by digest, the Grype `--fail-on critical` gate with no waiver, and manual deployment
      only (D-39).
    - **G-7 (Caddy CVE-2026-4738) is open and blocking.** The Security workflow's `image-caddy`
      job fails on it; the G-7 remediation research of 2026-11-16 (a report not yet in Git)
      found that no official Caddy or Nginx image passes today.

### Consequences

- Positive:
  - one guest OS to patch and monitor;
  - no monthly cloud cost;
  - the data and the DEMO credential stay on operator-controlled hardware.
- Negative:
  - no hypervisor isolation inside TECHI: a Wine compromise shares the kernel with the KEK and the
    DB (ADR-0016 Rev. 2);
  - one VM failure stops everything, and the stack depends on the Hyper-V host and the office ISP;
  - no remote access (Revision 1);
  - the TLS edge is blocked today, so nothing is exposed, not even on the LAN;
  - **the first-admin TOTP bootstrap on the VM** depends either on an approved edge (in-app
    enrolment behind `--behind-proxy`) or on an ADR-0015 amendment that activates host enrolment
    (`HOST_TOTP_ENROLMENT_ACTIVATED = False` today). This is an open decision, not a change.
- Configuration and code that must follow later (**not authorized here**):
  - `compose.onprem.yaml`;
  - an on-prem `techi.service` without ZeroTier;
  - a site-parameterized preflight (no NPM variables, PostgreSQL UID by variant);
  - the on-prem compose tests and the edge rehearsal for the chosen terminator;
  - the health checks listed in Decision 10.
- The ADR index lists this ADR as **📝 Proposed**. The status changes only when the operator
  decides.

### Appendix A: proposed installation layout (nothing created)

| Path | Owner / mode | Content |
|---|---|---|
| `/opt/techi/` | root 0755 | the release checkout (read-only for services): `compose.yaml`, `compose.onprem.yaml`, `deploy/`, `releases/<commit>/` (last 3 signed archives) |
| `/opt/techi/techi.env` | root 0640 | the site env file, **no secrets** |
| `/etc/techi/secrets/` | root 0700 | `techi_db_password` (10001 0400), `techi_db_password_pg` (70 or 999, 0400), `techi_kek_v1` (10001 0400), `techi_session_key` (10001 0400), `techi_gateway_token` (10001 0400), `techi_gateway_token_mt5` (10003 0400), `techi_mt5_password` (10003 0400, DEMO only), gateway TLS key/certificate (10003 0400/0444), gateway CA (10001 0444), edge TLS key (10002 0400, when an edge is approved) |
| `/etc/techi/backup/age-recipients.txt` | root 0644 | public recipients only |
| `/etc/techi/docker/` | root 0700 | `DOCKER_CONFIG` for the systemd units |
| `/etc/docker/daemon.json` | operator | log options, address pools, `no-new-privileges` |
| `/srv/techi/pgdata` | 70 or 999, 0700 | the PostgreSQL cluster (LV `lv_pgdata`) |
| `/srv/techi/mt5` | 10003 0700 | the Wine prefix (LV `lv_mt5`) |
| `/var/backups/techi` | root 0700 | sealed L1 sets and L3 prefix snapshots (LV `lv_backup`) |
| `/run/techi/backup-staging` | 10001 0700, tmpfs | plaintext dumps, in RAM only |
| `/var/lib/techi-ops/` | root 0700 | `health.json`, `alerts.jsonl` |
| `/var/lib/docker/` | root (root LV) | images, containers, json-file logs (10m × 5 per service) |
| systemd | root | `techi.service` (on-prem variant), `techi-backup.{service,timer}` (6 h), `techi-healthcheck.{service,timer}` (5 min), `techi-tmpfiles.conf` |
| journald | operator | `SystemMaxUse=1G` |

Recovery dependencies:
- **offline:** the age identity, the KEK recovery export, the internal CA root, and the site
  record;
- **off-VM:** the sealed L1 sets;
- **on-VM:** the last three release archives.

### Appendix B: proposed LVM layout (against the operator-provided VG)

| LV | Size | Mount | Options | Basis (estimate) |
|---|---|---|---|---|
| `ubuntu-lv` (existing) | about 62 GiB | `/` | default | the OS, `/opt/techi`, journald, the Docker root |
| `lv_pgdata` | 12 GiB | `/srv/techi/pgdata` | `nodev,nosuid,noexec,noatime` | DB under 1 GB in year 1, plus WAL (`max_wal_size=1GB`), plus a second copy for restore-into-a-new-database drills |
| `lv_mt5` | 10 GiB | `/srv/techi/mt5` | `nodev,nosuid` (**not** `noexec`: Wine maps PE files as executable) | prefix of 1.5–3 GB plus history growth (H2_MT5_WINE_DESIGN §10) |
| `lv_backup` | 15 GiB | `/var/backups/techi` | `nodev,nosuid,noexec` | sealed sets plus 4–9 GB of prefix snapshots |
| unallocated | about 25 GiB | — | — | LVM snapshots before risky changes; online growth |

The planned LVs total 37 GiB of the 61.97 GiB free, so the layout fits. The Docker volumes
`pgdata` and `mt5_prefix` are bound to these LVs through `driver_opts`, which is a Compose change
for INFRA-04.

### Appendix C: recovery criteria and shared-failure-domain controls

| ID | Recovery criterion | Pass condition |
|---|---|---|
| RC-1 | restore into a NEW database (`docker/backup/restore.sh`) | exit 0; the table count matches; `alembic_version` is at head |
| RC-2 | audit anchor | `maq-api audit verify-config --anchor` passes on the restored DB and fails on a tampered copy |
| RC-3 | state archive restore | `maq audit verify` passes on the restored `events.db` |
| RC-4 | decrypt the newest set on the offline workstation | the plaintext SHA-256 matches the manifest |
| RC-5 | promote drill (`deploy/bin/techi-restore-promote`) | `ready` passes; the previous DB is kept |
| RC-6 | full rebuild on a fresh VM from the off-VM set, the offline KEK export and the age identity | TOTP sign-in works; the RTO is measured |
| RC-7 | RPO | the largest gap between verified sets is ≤ 6 h plus jitter, over 7 days |
| RC-8 | crash recovery after a hard power-off (before any real data) | PostgreSQL starts unattended and the checksums are clean |

| Shared domain | Impact | Compensating control |
|---|---|---|
| Hyper-V host (hardware, power, host patching) | everything stops | UPS and patch windows (operator); weekend FX-closed windows; off-VM backups |
| VHDX / host storage | the VM pauses, or data is lost | a fixed or monitored VHDX; the off-VM L1 copy |
| VM kernel (panic, OOM, upgrade reboot) | api, DB and MT5 together | cgroup limits, `oom_score_adj`, a small swap buffer, one maintenance window |
| Docker daemon | a restart stops every container | evaluate `live-restore`; no Docker upgrade during market hours |
| Filesystem / VG | a disk-full event spreads | separate LVs, log caps, the VG reserve |
| Network stack, DNS, conntrack | a broker disconnect and a dashboard outage at the same time | the api reports `unreachable`; reconciliation on return; never a resend |
| Time | TOTP, freshness and trade timestamps all skew | exactly one time source (chrony **or** Hyper-V time sync) |
| Wine compromise plus container escape | the KEK, DB and secrets | ADR-0016 Rev. 2 Decision 1 controls; locks; accepted residual risk |
| VM-level backups | the KEK, DEMO credential and DB in one artifact | encrypted, restricted storage (D-58 Rev. 2) |

**What cannot be isolated within one VM:**
- the kernel;
- the root Docker daemon;
- page cache and I/O contention;
- the VM-wide OOM killer;
- the IP stack and conntrack table;
- the reboot and patch window;
- the VM-level backups;
- the Hyper-V administrator domain.

### Appendix D: D-06 platform evidence status (2026-11-16; no dependency installed or upgraded)

"Installed" does not mean "verified". Every row needs its D-06 record before the phase it gates.

| Dependency | Version | Evidence | Status |
|---|---|---|---|
| Ubuntu | 26.04.1 LTS (installed, operator) | released August 2026, standard support of five years (Ubuntu announcement); the repository is tested on 24.04 only | CONDITIONAL GO: read-only capture plus preflight on the VM |
| Docker Engine | 29.10.0 (installed, operator) | the public release notes found on the review date reach only 29.9.1; 29.x defaults to the containerd image store and offers an experimental nftables backend (`DOCKER-USER` filtering assumes iptables) | CONDITIONAL GO: release notes, advisories and the firewall backend must be verified |
| Docker Compose | 5.7.1 (installed, operator) | 5.7.0 notes found; 5.7.1 not found; the overlays need `!reset`/`!override` | CONDITIONAL GO: an overlay render test on the VM |
| Hyper-V integration | host version unknown | the guest VSS daemon is needed for file-system-consistent checkpoints | NOT TESTED |
| Wine / WineHQ | not pinned | WineHQ reportedly ships 11.0 for 26.04 and Ubuntu's archive 10.0; community reports of Wine 11 triggering MT5's debugger check | NO-GO unpinned; CONDITIONAL GO for the PoC with pinned versions |
| `techi-mt5` base image | Debian 13 slim or Ubuntu 26.04 | not scanned; a Debian 13 base may carry libxml2 Critical findings | NO-GO until a report-only scan |
| Windows CPython, Xvfb, tini | proposed | H2_MT5_WINE_DESIGN §2 | CONDITIONAL GO (PoC only) |
| age | Ubuntu 26.04 archive 1.2.1 (not installed) | the repository records the plugin fix (GHSA-32gq-x56h-299c) in 1.2.1; third-party sources conflict; the tool refuses plugin identities anyway | CONDITIONAL GO: the official Ubuntu CVE status plus D-06 approval |
| PostgreSQL | 18.7-alpine (D-55 draft) | 0 Critical / 0 High on 2026-11-16; pin eligible no earlier than 2026-11-22T04:08Z | CONDITIONAL GO (date-gated); bookworm/trixie NO-GO |
| Edge (Caddy, official nginx) | 2.11.8 pinned; candidates | every candidate fails `--fail-on critical` | NO-GO (G-7) |
| Redis | — | no consumer | NOT APPLICABLE (not deployed) |

## Revision 1 record (kept for traceability; superseded by Revision 2 where they differ)

The text below is the Revision 1 draft as proposed on 2026-11-16 (status Proposed, never
accepted). It is unchanged, except that its title line is the "previous title" above and its
headings are one level lower.

- Status: **Proposed** (draft, 2026-11-16, R5-H3-B; documentation only). It records the
  operator's architecture choice from the H3-B authorization. Acceptance needs the operator's
  explicit approval of this text and of the open decisions marked **OD-H3-n**
  (`docs/phase-3/H3_B_REVIEW.md` §6).
- **Revision 1 (2026-11-16, H3-C operator access amendment).** Access is **office LAN only**
  (approved VLANs/subnets). ZeroTier and every remote VPN are removed from the active design.
  TLS is required on the LAN, including the internal gateway link. Changed: §4, §5, §9, the
  "Amends/keeps" line, and Consequences. The H3-B wording is kept below each change as
  "*(H3-B, superseded)*" where it matters for traceability. Infrastructure detail:
  `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md`.
- Date: 2026-11-16
- Supersedes on acceptance: **ADR-0014**, as the production **site** (Linode → on-premises).
  ADR-0014's **security requirements** carry over, unless this ADR says otherwise. Linode is
  **deferred, not rejected**: ADR-0014 and D-26 … D-30, D-53 become the record of the
  deferred cloud option.
- Amends: D-26, D-27, D-28, D-30, D-36 (OD-4), D-38 (OD-6), D-43, D-44, D-53; **sets D-54
  (ZeroTier) inactive for this site** (it remains the record for the deferred cloud option);
  keeps D-31, D-32, D-37 (see `H3_B_GOVERNANCE_DRAFTS.md` §2, D-56).
- Infrastructure detail (sizes, VLANs, firewall rules, UPS, monitoring): **H3-C**, not here.

### Context

- ADR-0014 (Accepted 2026-11-14) chose one Linode VM with Docker Compose, public HTTPS, MT5 on
  a Windows host over WireGuard (later ZeroTier, D-54) and backups to Object Storage plus
  Linode snapshots. Its acceptance covered the architecture only. Nothing was deployed
  (D-53: the VM exists but runs nothing of TECHI).
- The operator now selects a **dedicated physical server at the TECHI office**, virtualized
  with **Proxmox**, with an **isolated Linux application VM** and a **disposable MT5/Wine test
  VM**. Linode deployment is deferred.
- The application stack is already portable: `compose.yaml` + an overlay, digest-pinned images,
  file secrets, internal networks, and a native-Linux CI rehearsal (`compose-linux`,
  `edge-linux`).

### Decision (proposed)

1. **Site and virtualization:** one physical x86-64 server (hardware virtualization required;
   Wine/MT5 needs x86-64) running Proxmox VE. Proxmox VE is a new platform dependency under
   D-06: version, advisories and support window are recorded in H3-C.
2. **Virtual machines:**
   - **app VM**: Ubuntu LTS, Docker Compose. Services: api (10001), postgres 18.7-alpine (70,
     D-55), the one-shot migrate/backup/restore/state-snapshot jobs, and the edge/TLS
     terminator (OD-H3-3).
   - **mt5 VM** (persistent, ADR-0016): only after a passed PoC.
   - **Disposable Wine test VM** (ADR-0016): created for the PoC, destroyed after it.

   No TECHI workload runs on the Proxmox host OS itself.
3. **Compose overlay:** a new `compose.onprem.yaml` (H3-C/H3-D design) replaces
   `compose.linode.yaml` for this site, with the same rules:
   - no `build:`;
   - every deployment value is a required `TECHI_*` variable;
   - no site address or domain in Git;
   - `ingress`/`backend` networks internal.

   `compose.linode.yaml` is kept, unchanged, for the deferred cloud option.
4. **Exposure (Revision 1, operator decision; resolves OD-H3-2):**
   - **no public inbound access and no port forwarding** from the internet to the office;
   - **no ZeroTier and no remote VPN** in the active design. There is no access from outside
     the office;
   - the dashboard and API are reachable **only from approved office VLANs/subnets** (zone
     Z1A), and **only over TLS**, including on the LAN;
   - the office LAN is **not trusted**: a device in an approved subnet still needs operator
     authentication with mandatory TOTP. Device certificates (mTLS) are proposed as an added
     control (OD-H3C-3);
   - everything else of ADR-0014's access model stays mandatory: auth, mandatory TOTP,
     `__Host-` cookie, CSRF, Host/Origin validation, rate limits, an explicit trusted proxy,
     no public detailed health, no public Swagger.

   *(H3-B, superseded: "the dashboard is reachable only through ZeroTier (D-54)".)*
5. **Security zones** (Revision 1). Default-deny between all zones, enforced by the Proxmox
   firewall (datacenter, host and VM level), separate bridges/VLANs and the office perimeter
   firewall. The rule matrix is in `H3_C_ONPREM_INFRASTRUCTURE.md` §6.

   | Zone | Members | May reach | Never reachable from |
   |---|---|---|---|
   | Z0 Internet | — | only as the target of allowlisted **outbound** flows | — (no inbound) |
   | Z1 Office LAN (general) | all other office devices, guests, IoT | **nothing of TECHI** | — |
   | Z1A Approved operator subnets | approved office VLANs/subnets for dashboard users | app VM edge 443 (TLS) only | — |
   | Z2 Administrative VLAN | Proxmox UI/API, BMC/IPMI, host SSH, approved admin workstations | Z3–Z6 consoles and SSH | Z0, Z1, Z1A, Z4, Z5, Z6 |
   | Z3 App VM | api, postgres, edge | Z4 (gateway, TLS), Z7 (backup target), egress allowlist | Z0, Z1 (Z1A only to edge 443) |
   | Z4 MT5 link `vmbr-mt5` | app VM ↔ mt5 VM | gateway port only, TLS | everything else |
   | Z5 mt5 VM | `mt5` service | broker DEMO servers + DNS (egress allowlist) | Z0, Z1, Z1A; Z2 for console/SSH only |
   | Z6 Disposable test VM | Wine PoC | NAT egress to broker + MetaQuotes download only | **no route to Z1–Z5, Z7** |
   | Z7 Local backup target | separate device on the admin side | receives sealed sets and encrypted VM backups only | Z0, Z1, Z1A, Z5, Z6 |

   *(H3-B, superseded: a "ZT ZeroTier" zone with operator members reaching app VM 443 and Z2.)*

6. **Secrets:**
   - files only, never environment variables (D-32);
   - the protected host-file KEK on the app VM (D-31), mounted only into api;
   - not hardware-backed: whoever holds the Proxmox host's root, a VM backup or the physical
     disks can read it (as with the Linode snapshots, OD-6);
   - disk/dataset encryption against physical theft is decided in H3-C (OD-H3-7).
7. **Backups** (D-38 adapted):
   - *authoritative:* age-encrypted `pg_dump` plus the state snapshot plus the audit anchor
     (existing `deploy/techi_ops/backup.py`), kept **locally on a separate device** and
     **off-site** (target and client: OD-H3-8; the S3 client is still BLOCKED, D-06);
   - *additional:* Proxmox VM backups (crash-consistent; they contain the KEK, so they are
     encrypted, and they never count as a database recovery until a drill proves it);
   - *MT5:* encrypted prefix snapshots;
   - **no RPO/RTO is guaranteed before a restore drill passes** (D-38 wording kept).
8. **Recovery:** UPS with an orderly shutdown and ordered VM start after power returns; a
   whole-server-loss restore from off-site to replacement hardware, using the offline KEK
   export (D-31). Runbooks: H3-C.
9. **Administration, no remote access (D-44 adapted; Revision 1):**
   - **there is no remote access path.** Administration happens only from approved admin
     workstations in the **administrative VLAN** (Z2), on the office premises;
   - the D-44 "admin network" is Z2. The api's `MAQ_API_ADMIN_NETWORKS` lists the Z2
     subnet(s) only (private, as `serve --behind-proxy` already requires; A-3);
   - Proxmox UI/API and BMC are reachable only from Z2;
   - SSH by key only;
   - Proxmox 2FA for every interactive account, and `root@pam` for break-glass only;
   - physical access to the server is restricted (a locked room or rack);
   - recovery never weakens authentication (D-44 unchanged): no email reset, no TOTP bypass.
10. **Unchanged invariants:** `BROKER_WRITES_LOCKED: Final = True` and
    `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`. Images by digest, the Grype
    `--fail-on critical` gate with no waiver, and manual deployments only (D-39).
    **The Caddy CVE-2026-4738 failure (G-7) remains open and blocking for deployment.**

### Consequences

- Positive:
  - no monthly cloud cost;
  - the DEMO credential and the data stay on operator-controlled hardware (closer to D-08's
    intent);
  - a hypervisor boundary is available for MT5 (ADR-0016);
  - a LAN-only dashboard removes the internet-facing attack surface and the third-party
    VPN controller trust that D-54 had to mitigate.
- Negative / new risks:
  - **physical** risks: theft, fire, power and cooling;
  - dependence on the **office ISP** (MT5 disconnects and Binance gaps during outages);
  - **no remote access** (Revision 1): every action needs a person in the office. That
    includes the dashboard kill switch, incident response and recovery. Outside office
    hours, alerts are the only signal, and they are outbound only;
  - the threat model now includes **other devices on the office LAN**. Approved-subnet
    rules, TLS, TOTP, the admin VLAN and mTLS (if approved) address it;
  - no provider console or snapshots;
  - one host is a single point of failure;
  - the operator patches the hypervisor.
- **Binance:**
  - T-BINR-01 passed from the Frankfurt VM. That result says nothing about the office's
    egress IP or jurisdiction;
  - the test is re-run from the office egress before Binance work. A failure blocks Binance
    activation, as OD-2 did.
- **Edge/TLS is blocked today (OD-H3-3):**
  - Caddy fails the Critical gate (G-7), and NPM cannot pass it without waivers
    (`IMAGE_SECURITY_R5B8.md` §4);
  - `maq-api serve` has no TLS option of its own;
  - one path must be approved before any on-prem exposure, even LAN-only. TLS is mandatory on
    the LAN (Revision 1), so there is no plain-HTTP interim. H3-C §7 evaluates the options.
- Alerts (D-43): the transactional-email-API design stays (OD-12 still open). An off-site
  **heartbeat (dead-man) monitor** replaces the external uptime probe, because nothing is
  reachable from the internet.
- The ADR index (`docs/adr/README.md`) lists this ADR as **📝 Proposed**, as it already does
  for ADR-0013 and ADR-0015. The status there changes only when the operator decides.
  *(Corrected in the Git closeout, F-4. The draft said "on acceptance".)*
