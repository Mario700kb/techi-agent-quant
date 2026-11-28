# R5-H3-C — On-Premises Infrastructure Review

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** OD-H3-5 is answered by the
> operator: a container in the single VM. OD-H3-6 (§5, PoC location) is answered: the same VM
> while it is pre-production (D-57 Rev. 2 in `H3_B_GOVERNANCE_DRAFTS.md` §8.2). The
> Proxmox-specific findings refer to a platform that is no longer selected. ADR-0016 and ADR-0017
> Revision 2 are **Proposed** drafts; nothing is accepted, installed or deployed. The original
> text below is unchanged.

- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `73e8125` (= origin;
  unchanged since H3-A)
- **Authorization:** continue H3-C under the operator's access amendment (office LAN only; no
  ZeroTier or remote VPN; TLS on the LAN; default-deny between zones; controlled outbound; LAN
  devices untrusted). **Documentation only.**
- **Not done:** no implementation, commit, push, server/switch/firewall/DNS/certificate change,
  Linode/NPM change, MT5 install, broker order, AI activation or lock change.
- **Invariants verified:** `BROKER_WRITES_LOCKED: Final = True`
  (`packages/maq-core/src/maq_core/safety.py:46`); `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`
  (`packages/maq-api/src/maq_api/security/admin_cli.py:40`). **G-7 (Caddy CVE-2026-4738) stays
  OPEN and BLOCKING.**

## 1. Deliverables

| File | Change |
|---|---|
| `docs/phase-3/H3_C_ONPREM_INFRASTRUCTURE.md` | **new**: the full infrastructure design (server, Proxmox, VM allocation, segments, default-deny flow matrix, egress control, TLS, secrets, UPS, encryption at rest, reproducibility artifacts, monitoring, backups, recovery, open decisions) |
| `docs/adr/0017-on-premises-deployment.md` | **Revision 1**: §4 exposure, §5 zones, §9 administration, Amends line, Consequences |
| `docs/adr/0016-mt5-wine-demo-gateway.md` | **Revision 1**: gateway TLS required; Windows fallback in an office zone; ZeroTier removed |
| `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | **Rev. 1**: D-56 rows and access paragraph; D-57 fallback and link; ADR-0012 Amendment 1 transport |
| `docs/phase-3/H3_B_REVIEW.md` | a supersession note at the top (the body is kept as the H3-B record) |
| `docs/phase-3/H3_C_REVIEW.md` | this review |

All the documents are untracked, all ADRs are still **Proposed**, and `DECISIONS.md` and the
accepted ADRs are unchanged.

## 2. ADR-0017 and D-56 changes required by the access amendment

| Item | Before (H3-B draft) | After (Rev. 1) |
|---|---|---|
| ADR-0017 §4 exposure | dashboard via ZeroTier only | **approved office VLANs/subnets only**, TLS required, LAN untrusted, mTLS proposed; no port forwarding, no ZeroTier, no VPN |
| ADR-0017 §5 zones | Z1 office LAN; ZT zone for operator members | Z1 general LAN (no TECHI access); **Z1A** approved operator subnets (edge 443 only); Z2 admin VLAN; **Z7** local backup target; ZT removed; default-deny stated |
| ADR-0017 §9 administration | ZeroTier members = admin network | **admin VLAN** = admin network; no remote access path at all |
| ADR-0017 Amends line | "keeps … D-54" | **D-54 inactive for this site** (kept for the deferred cloud option) |
| ADR-0017 Consequences | "lights-out via BMC and ZeroTier" | **no remote access**: incident response, kill switch and recovery need a person on site; LAN-insider threat added |
| D-56 D-30 row | ZeroTier-only access | nothing public, no forwarding, no VPN; the edge listens only for approved subnets |
| D-56 D-36 row | "public" → private | HTTPS for approved office subnets only; TLS mandatory on the LAN |
| D-56 D-44 row | ZeroTier admin network | admin VLAN; **travel access removed** |
| D-56 D-54 row | kept for operator access | inactive on-prem |
| D-56 new paragraph | — | the operator's access policy, verbatim in substance |
| ADR-0016 Decision 4 | gateway TLS recommended | **required** (pinned) |
| ADR-0016 Decision 6 / D-57 | Windows fallback over ZeroTier | Windows fallback = an office host in its own zone, TLS required |
| ADR-0012 Amendment 1 | "ZeroTier stays for the fallback" | no ZeroTier; TLS required on both MT5 links |
| H3-B decisions | OD-H3-2 open, OD-H3-15 open | OD-H3-2 **resolved** (LAN only); OD-H3-15 **moot** |

Two further records are affected **on acceptance** and are not edited now:
- **D-44's recovery rule** says host resets need "SSH keys + WireGuard, or Linode Cloud
  Manager". On-prem this becomes physical presence plus an admin-VLAN workstation (or BMC from
  Z2).
- **D-54** gets a one-line "inactive on-prem" note.

## 3. Compliance with the operator amendment

| Requirement | Where it is met | Status |
|---|---|---|
| Remove ZeroTier and remote VPN from the active design | ADR-0017 §4/§9; ADR-0016 Rev. 1; drafts Rev. 1; infra §5 has no VPN segment | **met** |
| No public inbound access or port forwarding | infra §6.2 X7; ADR-0017 §4 | **met** (design) |
| Dashboard restricted to approved office VLANs/subnets | infra §6.1 F1 (+ F1b for the admin VLAN), §5.1 | **met** (design). Depends on office admission control (OD-H3C-4) |
| Proxmox management restricted to the admin VLAN | infra §3 (bind to the admin interface), F2/F3, X2, X9 | **met** (design) |
| PostgreSQL, MT5 gateway and internal services isolated | X3 (no published PG port, internal Docker network), X4/F5 (`vmbr-mt5`, two members), X5, X6 | **met** (design) |
| TLS for dashboard and API, including on the LAN | infra §7: edge TLS 1.3, HSTS, internal CA; gateway TLS required | **design met; implementation BLOCKED**: no terminator passes the gate (OD-H3-3) |
| Controlled outbound (broker, market data, AI, updates, off-site backups) | F6–F12, F15–F17; §6.3 egress method; AI and off-site rules **absent until approved** | **met** (design) |
| Default-deny between zones | infra §6 policy (`DROP` in/out at every layer) | **met** (design) |
| LAN devices not trusted | X1, X8; TOTP mandatory; mTLS proposed (OD-H3C-3); admission control prerequisite | **met** (design) |
| G-7 open | stated in every H3-C document; T1 remains blocked; no waiver or derived image | **met** |
| Document ADR-0017 / D-56 changes | §2 above | **met** |

## 4. Findings

| ID | Sev. | Finding | Evidence / resolution |
|---|---|---|---|
| H3C-1 | **Blocker** | TLS is mandatory on the LAN, but **no terminator passes the Critical gate**. Caddy fails (G-7); NPM fails without waivers; the official `nginx` image is unscanned; api-native TLS is a code change | `IMAGE_SECURITY_R5B8.md` §4; H3-A Security run 43887689643; infra §7.2. Next step: a report-only Grype job for a candidate `nginx` digest (T3), or the T4 design review |
| H3C-2 | High | Without remote access, an engaged position or an incident **outside office hours** can be handled only by someone on site. This matters once manual DEMO writes are ever enabled | infra §12; mitigations: SL mandatory (`safety.py:185-188`), kernel limits, the gateway-local kill switch (design). It is an input to the WS-11 unlock criteria |
| H3C-3 | High | "Approved subnet" controls are only as strong as the office network's admission control. Addresses are spoofable on an untrusted LAN | infra §5.1, §7.3: OD-H3C-4 admission control + OD-H3C-3 mTLS |
| H3C-4 | Medium | Admin-network actions require the admin VLAN, so F1b is needed. Without it those actions would be unreachable | infra §6.1 F1b (fixed in this design) |
| H3C-5 | Medium | Proxmox VM backups (L2) contain the KEK; encrypted at-rest storage and encrypted backups are required | infra §10, §13; OD-H3-7, OD-H3C-8 |
| H3C-6 | Medium | CDN-fronted HTTPS destinations cannot be allowlisted reliably by IP alone | infra §6.3: E2 forward proxy (new component, D-06) |
| H3C-7 | Low | The edge rehearsal (`tools/ci/edge-rehearsal.sh`) models NPM. On-prem needs a rehearsal of the chosen terminator, including the mTLS and X-Forwarded-For trust paths | infra §7.2 |
| H3C-8 | Info | Manual disk unlock (OD-H3-7 option B) would disable unattended recovery after power loss | infra §9–10 |

## 5. OD-H3-6: where the disposable Wine PoC runs (needs an operator answer before H3-F)

| Option | Fits "do not install MT5 on the permanent server"? | Isolation | Cost |
|---|---|---|---|
| (a) disposable VM on the Proxmox host, zone Z6 (`vmbr-poc`, no physical port, NAT egress only, X6) | **only if** "permanent server" means the production VMs and the host OS, not the physical machine | hypervisor boundary; shares the hardware with production | none |
| (b) separate hardware (a spare PC) on an isolated network segment with egress only | **yes**, unambiguously | physical | a spare machine |
| (c) a disposable cloud VM (the original MT5_CLOUD_OPTIONS §3.1 plan) | yes | provider | hourly cost; conflicts with "Linode deferred" only if Linode is used |

Recommendation: (b) if a spare machine exists, because it honours the instruction literally and
keeps untested Windows binaries off the production hardware. Otherwise (a), with the Z6
isolation tests (X6) passed **before** the VM is created.

## 6. Open decisions (consolidated)

| ID | Decision | Recommendation | Blocks |
|---|---|---|---|
| OD-H3-1 | Accept ADR-0017 Rev. 1 / D-56 | accept | everything on-prem |
| OD-H3-3 | TLS terminator | evaluate T3 (nginx) with a report-only scan; fallback T4 (api TLS) | **any exposure** |
| OD-H3-5 | mt5 VM vs container in the app VM | mt5 VM | ADR-0016 |
| OD-H3-6 | PoC location | §5 | H3-F |
| OD-H3-7 | Encryption at rest | option D | staging |
| OD-H3-8 | Off-site target + client | required | staging |
| OD-H3-9 | Binance from the office egress | re-run T-BINR-01 | Binance |
| OD-H3-10 | D-58 DEMO credential | accept | ADR-0016 |
| OD-H3-11 | ADR-0010 / ADR-0012 amendments | accept (locked structure only) | **H3-D** |
| OD-H3-12 | Dependencies: Proxmox VE, NUT, backup server, egress proxy, nginx, WineHQ, Windows CPython, Xvfb, tini | D-06 each | H3-C impl., H3-F |
| OD-H3-13 | Email provider (OD-12) | — | staging |
| OD-H3-14 | The deferred Linode VM (keep / power off / delete) | decide explicitly | — |
| OD-H3C-1 … 8 | hardware, Proxmox channel, mTLS, office network prerequisites, certificate source, egress method, heartbeat provider, VM backup method | infra §15 | staging |

## 7. GO / NO-GO

| Gate | Decision | Reason |
|---|---|---|
| **H3-D (local trading-safety code and tests, every execution path disabled)** | **CONDITIONAL GO** | H3-D needs no infrastructure. Conditions: (1) the operator accepts OD-H3-11, i.e. the ADR-0010/0012 amendments as the basis for **locked** implementation; (2) `BROKER_WRITES_LOCKED = True`, and both new mode constants `False`; (3) no broker connection and no order; (4) `tests/test_execution_lockdown.py` keeps passing without overrides; (5) every change stays local until the operator approves a commit |
| Infrastructure implementation (building the server, VMs, firewall) | **NO-GO** | not requested; needs OD-H3-1, OD-H3C-1/2/4 and a separate approval |
| On-prem staging | **NO-GO** | H3C-1 (no TLS terminator passes the gate; G-7 open); PG pin (≥ 2026-11-22T04:08Z); OD-H3-7/8; ADR-0015 Proposed; restore drill; office network prerequisites |
| Production | **NO-GO** | all of the above, plus the Wine PoC, ADR-0016 acceptance, and a separate unlock approval |

## 8. Stop

H3-C is complete. **H3-D waits for the operator's review and explicit approval.**
