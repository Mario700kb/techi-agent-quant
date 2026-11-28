# R5-H3-C — On-Premises Infrastructure Design (Proxmox, office LAN only)

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** The selected platform is now **one
> Microsoft Hyper-V host with exactly one Ubuntu 26.04.1 LTS VM** (ADR-0017 Revision 2), with
> MT5/Wine containerized in that VM (ADR-0016 Revision 2). Proxmox, ZFS, the `vmbr*` bridges, the
> Proxmox firewall, the three-VM allocation (§4), the separate mt5 VM and the disposable wine-poc
> VM no longer describe the target. Firewall, networking and host access are operator-owned.
> Still valid as requirements: the access policy, the allowed and denied flows as statements of
> intent, TLS (§7), secrets (§8), backups L1/L3 (§13) and the open decisions that do not concern
> Proxmox. ADR-0016 and ADR-0017 Revision 2 are **Proposed** drafts; nothing is accepted,
> installed or deployed. The original text below is unchanged.

- **Status:** design for operator review, 2026-11-16. **Documentation only.** Nothing was
  installed or configured: no server, switch, firewall, DNS, certificate, account, commit
  or push.
- **Governs:** ADR-0017 Revision 1 (site, zones, access), ADR-0016 Revision 1 (MT5),
  D-55 … D-58 (`H3_B_GOVERNANCE_DRAFTS.md` Rev. 1).
- **Access policy (operator amendment, 2026-11-16):**
  - office LAN only, from approved VLANs/subnets;
  - Proxmox management from the administrative VLAN only;
  - no public inbound access, no port forwarding, **no ZeroTier, no remote VPN**;
  - TLS on the LAN;
  - default-deny between zones;
  - controlled outbound only;
  - office devices are **not** trusted by default.
- **Blocking, unchanged:** **G-7** (Caddy CVE-2026-4738) is open. No edge/TLS candidate passes
  the Critical gate today (H3B-1). `BROKER_WRITES_LOCKED: Final = True`,
  `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`.
- **Public-repository rule:** no subnet, VLAN id, hostname, domain or address of the office
  appears in this repository. Every site value is a placeholder such as `<NET_ADMIN>`, filled in
  only in the operator's site record, which is kept outside Git.

---

## 1. Design principles

1. **Nothing runs on the hypervisor host** except Proxmox, UPS monitoring and host health.
2. **Every flow is explicit.** The policy is default-deny in and out at every zone boundary, and
   allowed flows are listed in §6.
3. **The network address is not identity.** Approved subnets narrow who can connect, while
   authentication (password + TOTP, and device certificates if approved) decides access.
4. **TLS everywhere a packet leaves a VM:** browser ↔ edge, api ↔ gateway, and Proxmox UI.
   PostgreSQL stays on an internal Docker network **inside** the app VM (no packet leaves the
   VM), so it needs no TLS.
5. **Reproducible:** each VM is built from a verified image plus versioned configuration
   (§11). Images and binaries are digest/SHA-pinned, as in the rest of the repository.
6. **Recoverable without the original hardware:** off-site sealed backups plus the offline
   KEK export are enough to rebuild on a replacement server.

## 2. Physical server requirements

| Item | Minimum | Recommended | Why |
|---|---|---|---|
| CPU | x86-64, 6 cores, VT-x/AMD-V | 8+ cores / 16 threads, IOMMU | Wine/MT5 needs x86-64 (ADR-0016); headroom for the PoC VM |
| RAM | 24 GB | **32 GB ECC** | §4 allocation + ZFS ARC; ECC for a database host |
| System/VM storage | 2 × 500 GB SSD, **mirrored** | 2 × 1 TB NVMe (enterprise or power-loss-protected), ZFS mirror | single-disk loss without downtime; PostgreSQL fsync safety |
| Local backup storage | 1 × 2 TB disk, **not** in the VM pool | separate device in zone Z7 (backup appliance or NAS) | a failure of the VM pool must not take backups with it |
| Network | 1 NIC with VLAN trunk | **2 NICs**: one for the admin VLAN, one trunk for the service VLANs | management traffic physically separate |
| Out-of-band | BMC/IPMI or iKVM | BMC on the admin VLAN only, default credentials changed, firmware current | console access without the OS |
| TPM | — | TPM 2.0 | only if OD-H3-7 chooses TPM-bound unlock |
| UPS | line-interactive, ≥ 15 min for server + switch | online/double-conversion, USB or network management card | orderly shutdown (§9) |
| Placement | locked room or rack | locked, ventilated, temperature-monitored room | physical theft and tampering |

The exact hardware is an operator purchase decision (OD-H3C-1). The firmware (BIOS/BMC)
version is recorded at installation.

## 3. Proxmox host

| Area | Design |
|---|---|
| Version | current supported Proxmox VE major release on the day of installation, verified (release notes, advisories) under D-06. The repository channel (enterprise subscription or no-subscription) is OD-H3C-2 |
| Install media | the official ISO, checked against the published SHA-256 and signature |
| Storage | ZFS mirror (`rpool`) for system + VM disks; ARC capped (e.g. 4 GB) so VMs keep their RAM; monthly scrub; SMART monitoring |
| Encryption at rest | OD-H3-7 (§10) |
| Management plane | web UI/API (8006) and SSH bound to the **admin VLAN interface only**; nothing listens on the service VLANs |
| Accounts | named PVE accounts with **2FA (TOTP or WebAuthn)**; least-privilege roles (VM operator vs administrator); `root@pam` for break-glass only, with its credentials sealed |
| SSH | keys only, no passwords, no root password login; host keys recorded |
| Firewall | Proxmox firewall enabled at datacenter, host and VM level, with default policy `DROP` in and out (§6) |
| Time | chrony to approved NTP sources (outbound 123/udp). Accurate time matters for TOTP, session expiry, market data freshness and trade timestamps |
| Updates | manual, in a maintenance window, after reading the release notes; never on a trading day without a window |
| No workloads | no Docker and no TECHI service on the host |

## 4. Virtual machines and allocation

| VM | OS | vCPU | RAM | Disks | Lifetime | Notes |
|---|---|---|---|---|---|---|
| **app** | Ubuntu Server LTS (24.04 is the tested baseline; 26.04 only after D-06 review) | 4 | **8 GB** (min 6) | `os` 40 GB · `data` 60 GB (Docker volumes: pgdata, api_state) | persistent | api, postgres 18.7-alpine, migrate/backup/restore jobs, edge/TLS (§7), egress proxy if chosen (§6.3) |
| **mt5** | Ubuntu Server LTS | 2 | **4 GB** | `os` 30 GB · `prefix` 40 GB | persistent, **only after a passed PoC** (ADR-0016) | one Docker service `mt5` (`mem_limit` 2 GB) |
| **wine-poc** | Ubuntu Server LTS (cloud image) | 2 | 4 GB | 40 GB | **disposable**: created for the PoC, destroyed after the report; its disk is never reused | location is OD-H3-6; isolated zone Z6 |
| *(host)* | Proxmox VE | — | 4–6 GB reserved (+ ZFS ARC cap) | — | — | — |

| Totals | During the PoC | Steady state (PoC deleted) |
|---|---|---|
| vCPU (allocated) | 8 | 6 |
| RAM | 16 GB VMs + 4–6 GB host ≈ **20–22 GB** | 12 GB + host ≈ **16–18 GB** |
| VM disk | ≈ 210 GB | ≈ 170 GB |

On 32 GB RAM the VMs are not overcommitted. Sizing bases:
- the app stack: ≈ 1.0–1.6 GB steady and 2.5–2.8 GB at peak, without MT5
  (`LINODE_DEPLOYMENT_DESIGN.md` §3);
- MT5: ≈ 0.85–1.45 GB steady (`H2_MT5_WINE_DESIGN.md` §10).

These are estimates that T-OPS-01 and the PoC replace with measurements.

VM options:
- `qemu-guest-agent`;
- VirtIO disk and network;
- **no USB or PCI passthrough**;
- the "start at boot" order: app first, then mt5 (§9);
- Proxmox firewall enabled per VM, plus the guest's own firewall (`nftables`) as a second layer.

## 5. Network design

### 5.1 Segments (all values are placeholders)

| Segment | Proxmox object | Uplink | Members |
|---|---|---|---|
| `<NET_ADMIN>` admin VLAN (Z2) | `vmbr0` on NIC 1 | office switch, admin VLAN | Proxmox mgmt, BMC, approved admin workstations, local backup target (Z7, own VLAN or a dedicated port) |
| `<NET_SRV>` service VLAN | `vmbr1` VLAN-aware, on NIC 2 | office switch trunk | app VM front interface (edge listener) |
| `<NET_OPS_n>` approved operator subnets (Z1A) | — (office side) | office router/firewall | the dashboard users' devices |
| `vmbr-mt5` (Z4) | internal bridge, **no physical port** | none | app VM second interface, mt5 VM |
| `vmbr-egress-mt5` | internal bridge + host-routed NAT, or a dedicated egress VLAN | office firewall | mt5 VM outbound only |
| `vmbr-poc` (Z6) | internal bridge, **no physical port**, NAT through a host rule | office firewall (egress only) | wine-poc VM only |
| general office LAN (Z1) | — | — | everything else: **no route to any TECHI segment** |

Routing between `<NET_OPS_n>` and `<NET_SRV>` happens on the office router/firewall. It is
allowed only for TCP 443 to the edge address (§6, F1). Prerequisites on the office network
(OD-H3C-4) are:
- VLAN-capable switching;
- admission control on the approved subnets, e.g. port-based VLAN assignment or 802.1X, so
  that "approved subnet" means something;
- **no** guest Wi-Fi or IoT VLAN in the approved list.

### 5.2 DNS

- An internal name for the dashboard, `<DASHBOARD_FQDN>`, resolvable **only** inside the office
  (split-horizon or an internal zone). It is never published in public DNS unless OD-H3C-5
  chooses ACME DNS-01.
- The api already refuses unknown `Host` values (`MAQ_API_ALLOWED_HOSTS`;
  `packages/maq-api/src/maq_api/web_security.py`). This also blocks DNS-rebinding attempts from
  LAN pages.
- VMs use an approved resolver: the office resolver, or a host-local one. The mt5 VM's DNS is
  limited to that resolver (F5).

## 6. Firewall: default-deny rule matrix

**Policy:**
- `DROP` by default, in and out, at the datacenter, host and VM level, and between VLANs on the
  office firewall;
- connection tracking allows the return traffic of allowed flows only;
- drops are logged, rate-limited.

### 6.1 Allowed flows (everything else is denied)

| # | From | To | Proto/port | Purpose | Enforced at |
|---|---|---|---|---|---|
| F1 | Z1A approved operator subnets | app VM edge (`<NET_SRV>`) | TCP 443 (TLS) | dashboard + API | office firewall, Proxmox VM fw, app VM nftables |
| F1b | Z2 admin workstations | app VM edge (`<NET_SRV>`) | TCP 443 (TLS) | dashboard + **admin-network-only** actions (`manage_credentials`, `manage_operators`, security settings; D-44). `MAQ_API_ADMIN_NETWORKS` lists only the Z2 subnet(s); the api sees the real client address through the trusted edge | as F1 |
| F2 | Z2 admin workstations | Proxmox host mgmt | TCP 8006, 22 | administration | Proxmox host fw (admin iface only) |
| F3 | Z2 admin workstations | BMC | TCP 443 (BMC web/iKVM) | out-of-band | admin switch / BMC ACL |
| F4 | Z2 admin workstations | app VM, mt5 VM | TCP 22 (keys only) | VM administration | Proxmox VM fw, guest nftables |
| F5 | app VM (api container address) | mt5 VM gateway (`vmbr-mt5`) | TCP 8765, **TLS** | market data; later writes (locked) | Proxmox VM fw, mt5 nftables, `DOCKER-USER` |
| F6 | mt5 VM | broker DEMO trade/access servers | TCP (ports measured in the PoC) | MT5 terminal ↔ broker | Proxmox VM fw (IP set), office firewall |
| F7 | mt5 VM | approved DNS resolver | UDP/TCP 53 | name resolution | Proxmox VM fw |
| F8 | mt5 VM | MetaQuotes update hosts | TCP 443 | terminal update **window only** (closed outside it) | Proxmox VM fw (toggled by runbook) |
| F9 | app VM | Binance public market-data endpoints | TCP 443 | market data (after T-BINR-01 from the office passes) | egress allowlist (§6.3) |
| F10 | app VM | AI provider APIs | TCP 443 | analysis. **The rule is absent** until the operator approves paid AI (ADR-0011, D-33) | egress allowlist |
| F11 | app VM, mt5 VM, host | OS package mirrors | TCP 443 | security updates | egress allowlist |
| F12 | app VM | off-site backup endpoint | TCP 443 | **sealed** (age) sets only. Absent until the client is approved (D-06, OD-H3-8) | egress allowlist |
| F13 | app VM | local backup target (Z7) | TCP 22 (SFTP, restricted account) | sealed sets | Proxmox fw, Z7 ACL |
| F14 | Proxmox host | local backup target (Z7) | per backup method | encrypted VM backups | admin VLAN ACL |
| F15 | app VM, host | email/alert API; dead-man heartbeat | TCP 443 | alerts (OD-12) | egress allowlist |
| F16 | all VMs, host | approved NTP | UDP 123 | time | Proxmox fw |
| F17 | wine-poc VM | broker DEMO servers, MetaQuotes download, package mirrors, DNS | TCP 443/(PoC ports), 53 | PoC only | `vmbr-poc` NAT rule; **nothing else** |
| F18 | Z2 | wine-poc console | Proxmox console (via 8006) | PoC observation | Proxmox |

### 6.2 Explicit denials (asserted by `firewall-tests.sh`, §11)

| # | Denied | Reason |
|---|---|---|
| X1 | Z1 general LAN → **any** TECHI address | office devices are not trusted |
| X2 | Z1A → Proxmox, BMC, SSH, mt5 VM, PostgreSQL, gateway | operators reach only the edge |
| X3 | anything → PostgreSQL | `backend` is an internal Docker network inside the app VM; no port is published |
| X4 | anything except the app VM → gateway (8765) | `vmbr-mt5` has two members |
| X5 | mt5 VM → app VM (new connections), Z1, Z2, Z7, internet except F6–F8 | Windows binaries get no lateral reach |
| X6 | wine-poc → any internal segment | disposable and untrusted |
| X7 | internet → office (inbound) | no port forwarding, no VPN |
| X8 | app VM → Z1/Z1A (new connections) | the server never initiates connections to office devices |
| X9 | any VM → Proxmox mgmt | VMs cannot reach the hypervisor's API |

### 6.3 Egress control method (OD-H3C-6)

| Option | How | Strength | Cost |
|---|---|---|---|
| E1 IP allowlists | Proxmox IP sets per destination, refreshed from DNS by a reviewed timer | weak for CDN-fronted APIs (shared, changing IPs); good for broker servers | low |
| **E2 egress forward proxy** in the app VM | an HTTP CONNECT proxy with an **SNI/domain allowlist**; the api's outbound HTTPS goes through it; the VM firewall allows 443 only from the proxy | strong for HTTPS destinations; denials are logged | a new component under D-06 (an official image, scanned, pinned) |
| E3 office perimeter firewall with FQDN rules | if the office firewall supports it | depends on the product | outside TECHI's repository |

**Recommendation:** E2 for the app VM's HTTPS egress (Binance, AI, backups, alerts) combined
with E1 for the mt5 VM's broker servers, whose few addresses are measured in the PoC. Use E3 in
addition if the office firewall can do it.

## 7. TLS

| Link | Requirement | Design |
|---|---|---|
| Browser ↔ edge (dashboard + API) | **TLS 1.3** (1.2 floor only if a required client needs it), HSTS for `<DASHBOARD_FQDN>`, `__Host-` session cookie (already requires Secure) | the edge terminates TLS and forwards to api on the internal `ingress` network; the api trusts exactly the edge address (`MAQ_API_TRUSTED_PROXIES`) |
| api ↔ mt5 gateway | **TLS required**, server certificate pinned by the api (CA bundle with only the gateway CA or leaf) | already supported: gateway `--ssl-certfile/--ssl-keyfile` (`services/mt5-gateway/src/maq_mt5_gateway/cli.py:107-108`); client `verify=<CA path>` (`packages/maq-brokers/src/maq_brokers/gateway.py`) |
| Proxmox UI/API, BMC | TLS with a certificate from the internal CA (no browser exceptions for self-signed certificates) | replaced at installation |
| api ↔ PostgreSQL | none needed (same VM, internal Docker network, no published port) | X3 |
| Backups off-site | the transport is TLS; the content is age-sealed beforehand | `deploy/techi_ops/backup.py` |

### 7.1 Certificate source (OD-H3-4 → OD-H3C-5)

| Option | Pros | Cons |
|---|---|---|
| **C1 internal CA** (offline root, issuing intermediate kept on an admin workstation, short-lived leaf certificates) | nothing published; no secret on the server that can change public DNS; also issues mTLS device certificates and the gateway certificate | the root must be installed on every approved device; renewal is manual or scripted on the admin side |
| C2 ACME DNS-01 for a real domain | publicly trusted; no device configuration | the hostname appears in Certificate Transparency logs; a **DNS API token** (high value) lives on the server; still needs a private CA for the gateway link |

**Recommendation: C1.** It fits a LAN-only system with untrusted LAN devices: the same CA
issues the gateway certificate and the optional client certificates.

### 7.2 TLS terminator (OD-H3-3; still BLOCKED)

| Option | Gate status today | Notes | Recommendation |
|---|---|---|---|
| T1 Caddy | **fails** (G-7, CVE-2026-4738) | wait for the upstream rebuild (option C) | keep watching; no waiver, no derived image |
| T2 Nginx Proxy Manager | **fails** `--fail-on critical` without waivers (`IMAGE_SECURITY_R5B8.md` §4); root processes; its strengths (ACME HTTP-01, a web UI) bring nothing to a LAN-only internal-CA setup, and its admin UI is extra surface | — | **not recommended** on-prem |
| T3 official `nginx` image (e.g. an alpine variant), configuration in Git | **unknown**: must be scanned with the CI Grype gate before any claim | small, static config, supports mTLS and HSTS. It is a new image under D-06 (version, digest, 7-day rule, scan) | **evaluate first** (a report-only scan job, like `image-postgres-report`) |
| T4 TLS inside `maq-api serve` (uvicorn `ssl_*`) | no new image | a **code change** (D-25 named this seam): bind policy, cert reload, client-IP handling without a proxy, tests; mTLS via `ssl_cert_reqs` | fallback if T3 fails the gate |

Whichever option is chosen, `tools/ci/edge-rehearsal.sh` (today an NPM emulation built on
Caddy) needs an on-prem counterpart that runs the chosen terminator, and that terminator must
pass the gate. Nothing is exposed, not even on the LAN, before that.

### 7.3 Device certificates (mTLS, OD-H3C-3)

The office LAN is untrusted and addresses are easy to spoof on a LAN. **Recommended:** the edge
requires a client certificate issued by the internal CA. The certificates are issued per
approved operator device, revocable through a CRL file on the edge, and expire after 1 year.
TOTP stays mandatory: mTLS proves the device and TOTP proves the person. Cost: issuing and
revoking certificates is an operator task.

## 8. Secrets management (on-prem)

| Secret | Where | Owner/mode | Backup | Notes |
|---|---|---|---|---|
| KEK `techi_kek_v<N>` | app VM `/etc/techi/secrets/` | 10001, 0400 | **offline** passphrase-wrapped export, stored apart from the backups | also present in hypervisor backups and on the disks (OD-H3-7) |
| session key, DB passwords | app VM secrets dir | 10001 / 70 (`techi_db_password_pg`, D-55), 0400 | deployment record | — |
| gateway token | app VM + mt5 VM | 10001 / 10003, 0400 | regenerable | — |
| gateway TLS key | mt5 VM | 10003, 0400 | regenerable (re-issue) | — |
| edge TLS key | app VM | edge UID, 0400 | regenerable | — |
| MT5 DEMO password | mt5 VM | 10003, 0400 (D-58) | none | never REAL |
| internal CA root key | **offline** (hardware token or encrypted offline media) | operator | sealed copy off-site | never on the server |
| CA intermediate key | admin workstation (encrypted) | operator | sealed copy | — |
| age identity (private) | **offline** | operator | sealed copy off-site | the server holds only the public recipient |
| Proxmox / BMC / root@pam | operator password manager; break-glass sealed | operator | — | 2FA |
| off-site storage, email API keys | host or app secrets files | 0400 | — | after approval only |
| AI provider keys | **none** in this phase | — | — | — |

Rules: secrets are never in Git, environment variables, images, logs or tickets. A bad secret
file fails closed (`maq_api.secret_files`). The secrets directories are excluded from
unencrypted backups.

## 9. Power, UPS and start-up order

| Event | Action |
|---|---|
| mains fails | UPS on battery; NUT (on the Proxmox host, USB or network card) raises an alert |
| battery ≤ threshold, or 5 min on battery | ordered shutdown: (1) mt5 VM: stop the `mt5` service (the gateway closes cleanly) → shutdown; (2) app VM: `docker compose stop` (postgres `stop_grace_period: 60s`, a clean checkpoint) → shutdown; (3) host |
| mains returns | BIOS "power on after AC loss"; Proxmox starts the **app VM first**, then the mt5 VM after a delay. `techi.service` starts the Compose project (`deploy/systemd/techi.service`); the readiness check `maq-api ready`; reconciliation of any `UNKNOWN` order intents before new tickets (H2_DEMO_TRADING_DESIGN §3.2) |
| encrypted disks with **manual** unlock (OD-H3-7 option) | **no automatic restart**: someone must unlock on site. This conflicts with unattended recovery; see §10 |

NUT is a new host dependency under D-06. A UPS self-test runs quarterly.

## 10. Encryption at rest (OD-H3-7)

| Option | Protects against | Breaks | Fit |
|---|---|---|---|
| A. none + physical security | — | nothing | weakest; the KEK, DEMO credential and DB are readable from removed disks |
| B. ZFS/LUKS with **manual** passphrase at boot | disk and whole-server theft | unattended restart after a power cut or reboot | strongest, but an outage lasts until someone is on site, and there is no remote access to unlock |
| C. **TPM-bound automatic unlock** | removed disks used elsewhere | does not protect a whole stolen server that boots | balanced; needs TPM 2.0 and a tested recovery key |
| D. B for the backup disk + C for the system pool | stolen backup media | — | **recommended**: backups carry everything off the box |

Whatever is chosen, the recovery keys are stored offline with the KEK export.

## 11. Reproducibility (artifacts to create later; not created now)

| Artifact | Content |
|---|---|
| `deploy/onprem/README.md` | build order, prerequisites, site-record template (placeholders only) |
| `deploy/onprem/proxmox/` | `qm` command scripts or a declarative description for each VM (CPU, RAM, disks, bridges, firewall flag, start order); the firewall templates `cluster.fw`, `host.fw`, `<vmid>.fw` with aliases and IP sets as placeholders |
| `deploy/onprem/cloud-init/` | user-data for the app and mt5 VMs (users, SSH keys, packages, nftables, chrony); Ubuntu cloud image verified by `SHA256SUMS` + signature |
| `compose.onprem.yaml` | the on-prem overlay (ADR-0017 §3): edge service, `vmbr-mt5` client config, `MAQ_DEPLOYMENT_TOPOLOGY` value, egress proxy if E2 |
| `deploy/onprem/firewall-tests.sh` | the reachability assertions of §12 |
| `deploy/runbooks/onprem-*.md` | install, UPS, restore, certificate renewal, PoC create/destroy |

Rules (as for the existing deploy kit):
- standard library or shell only;
- dry-run by default;
- `exit 3` when an unapproved tool or decision is needed;
- no site value in Git;
- `test_public_ip_hygiene` extended to the new paths.

## 12. Monitoring and alerting (no remote access, so alerts are the only remote signal)

| Source | Checks | Alert |
|---|---|---|
| Proxmox host | ZFS pool state and scrub errors, SMART, temperatures, UPS state (NUT), VM running state, backup job result | email (OD-12) |
| app VM | existing `techi-healthcheck` timer (`deploy/techi_ops/monitor.py`): api readiness, postgres, disk, backup age, certificate expiry (new), `mt5_link` (H2_MT5_WINE_DESIGN §6) | email |
| mt5 VM | gateway `/health`, terminal connected, build change, egress denials | email |
| firewall | rate-limited drop logs; a spike of X1/X2 denials | email (possible LAN probing) |
| **dead-man heartbeat** | the host sends an outbound HTTPS check-in every 5 min to an external heartbeat service. Silence → that service emails the operator (it covers whole-server, power and ISP loss) | external; a provider choice (OD-H3C-7) |

Every alert path is **outbound** (F15). Responding to any alert needs a person in the office
(no remote access).

## 13. Backups (local and off-site)

| Layer | What | Where | Encryption | Frequency / retention |
|---|---|---|---|---|
| L1 authoritative | `pg_dump` + state snapshot + audit anchor, sealed with age (`deploy/techi_ops/backup.py`) | Z7 local target **and** off-site | age (public recipient on the server; identity offline) | every 6 h; 7 d / 35 d / 12 m (D-38) |
| L2 VM backups | Proxmox backups of the app and mt5 VMs | Z7 local target | encrypted (method by OD-H3C-8: a backup server with client-side encryption, or an encrypted backup disk) | nightly; 7 / 4 / 3 |
| L3 MT5 prefix | encrypted prefix snapshot | Z7 (+ off-site optional) | age | before terminal updates + weekly |
| L4 configuration | site record, firewall files, VM definitions | operator's offline store | encrypted | on change |
| Off-site | L1 (and optionally L3) only | target per OD-H3-8 (client BLOCKED, D-06) | age | after each L1 |

Plaintext never leaves the app VM's tmpfs staging (existing rule). L2 contains the KEK and is
therefore encrypted, kept on site, and **never** counted as a database recovery until a drill
proves it. A monthly restore drill covers L1 into a new database, with the anchor verified;
L2 is drilled quarterly.

## 14. Recovery runbooks (to write; targets are goals, not guarantees before drills)

| Scenario | Path | Target (goal) |
|---|---|---|
| application error | previous image digest (N=3) | 30 min |
| bad migration | L1 restore into a new DB → promote | 1 h |
| app VM corruption | L2 restore → verify against the latest L1 | 2 h |
| one disk fails | ZFS mirror keeps running → replace the disk → resilver | no downtime |
| host failure, disks intact | replacement hardware, import the pool | 4 h + hardware |
| whole-server loss (theft, fire) | new hardware → Proxmox → VMs from §11 → L1 from off-site + offline KEK export → promote | 1 business day + hardware |
| ISP outage | MT5 `unreachable`; the reconciler runs on return; never a resend | — |
| power loss | §9 | automatic (unless OD-H3-7 = B) |
| CA key compromise | revoke, re-issue the edge, gateway and device certificates | 2 h |

## 15. Open decisions introduced or carried by H3-C

| ID | Decision | Recommendation |
|---|---|---|
| OD-H3C-1 | Server hardware (purchase) | §2 recommended column |
| OD-H3C-2 | Proxmox repository channel (enterprise subscription vs no-subscription) | enterprise for a production host |
| OD-H3C-3 | mTLS device certificates for dashboard clients | **yes** |
| OD-H3C-4 | Office network prerequisites: VLANs, admission control on approved subnets, no guest/IoT in them, office firewall rules F1/X1/X7 | required before exposure |
| OD-H3C-5 (= OD-H3-4) | Certificate source | C1 internal CA |
| OD-H3C-6 | Egress control method | E2 (app VM) + E1 (mt5 VM) (+ E3 if available) |
| OD-H3C-7 | External dead-man heartbeat provider | choose, under D-06 / data-protection review |
| OD-H3C-8 | VM backup method (backup server with client-side encryption vs encrypted backup disk) | backup server on **separate hardware** if affordable |
| OD-H3-3 | TLS terminator | evaluate T3, fallback T4; **blocked until one passes the gate** |
| OD-H3-6 | Where the disposable PoC runs | see H3_C_REVIEW §5 |
| OD-H3-7 | Encryption at rest | option D |
| OD-H3-8 | Off-site target and client | required; client approval under D-06 |
