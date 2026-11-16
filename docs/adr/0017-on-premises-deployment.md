# ADR-0017: On-premises deployment on a dedicated Proxmox server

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

## Context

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

## Decision (proposed)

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

## Consequences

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
