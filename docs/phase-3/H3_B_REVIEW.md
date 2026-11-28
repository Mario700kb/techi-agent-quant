# R5-H3-B — Architecture and Governance Review

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** The platform is one Hyper-V host
> with one Ubuntu VM, not Proxmox. OD-H3-5 (mt5 VM vs a container in the app VM) is answered as
> **container in the single VM**, and OD-H3-6 (PoC location) as **the same VM, pre-production**.
> The "hypervisor boundary" rows (§3) no longer apply. See `H3_B_GOVERNANCE_DRAFTS.md` §8.
> ADR-0016 and ADR-0017 Revision 2 are **Proposed** drafts; nothing is accepted, installed or
> deployed. The original text below is unchanged.

> **Superseded in part (2026-11-16, H3-C operator access amendment).** Access is office LAN
> only. ZeroTier and remote VPN are removed. This resolves OD-H3-2 (LAN-only), makes OD-H3-15
> moot, and replaces every ZeroTier reference below (§3, §5). TLS is required on the LAN. The
> revised drafts are ADR-0016/0017 Revision 1 and `H3_B_GOVERNANCE_DRAFTS.md` Rev. 1; the
> details are in `H3_C_REVIEW.md` §2. This file is otherwise kept as the H3-B record.

- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `73e8125` (= origin, pushed
  in H3-A)
- **Operator authorization:** CONDITIONAL GO for H3-B (documentation and governance only).
  **The Caddy CVE-2026-4738 failure (G-7) remains OPEN and BLOCKING for deployment.** It is not
  waived, ignored, reclassified or removed from any policy.
- **Architecture decision recorded:** dedicated physical server at the TECHI office; Proxmox;
  isolated Linux application VM; disposable MT5/Wine test VM; Linode deferred.
- **Done:** documentation only. **Not done:** code, commit, push, server or office-network
  change, Linode/NPM change, MT5 install, broker order, AI provider activation, lock change,
  deployment.
- **Invariants verified unchanged:** `BROKER_WRITES_LOCKED: Final = True`
  (`packages/maq-core/src/maq_core/safety.py:46`); `HOST_TOTP_ENROLMENT_ACTIVATED: Final =
  False` (`packages/maq-api/src/maq_api/security/admin_cli.py:40`). `git status` shows only
  untracked documents.

## 1. Deliverables

| File | Kind | Status |
|---|---|---|
| `docs/adr/0016-mt5-wine-demo-gateway.md` | ADR-0016 draft: MT5 under Wine for DEMO, persistent mt5 VM; disposable vs persistent | **Proposed** (draft) |
| `docs/adr/0017-on-premises-deployment.md` | ADR-0017 draft: on-premises Proxmox site; supersedes ADR-0014 as the site; security zones, secrets, backups, recovery, access | **Proposed** (draft) |
| `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | D-55 (PG alpine), D-56 (on-prem), D-57 (D-34/ADR-0004 reconciliation), D-58 (D-08 credential), ADR-0010 amendment, ADR-0012 amendment | drafts, **not applied** |
| `docs/phase-3/H3_B_REVIEW.md` | this review | — |

`docs/adr/README.md` (the index) was **not** changed in H3-B. *(Correction, Git closeout F-4:
the original sentence here said that rows are added only on acceptance "following the existing
practice for Proposed ADRs". That was wrong: the index already lists ADR-0013 and ADR-0015 as
📝 Proposed. Rows for 0016 and 0017 were added as 📝 Proposed in the closeout.)*

## 2. Existing ADRs and decisions reviewed

| Record | Status | File | Effect of the on-prem + Wine architecture | Action drafted |
|---|---|---|---|---|
| ADR-0004 MT5 deployment | Accepted 2026-11-03 | `docs/adr/0004-mt5-deployment.md` | **Conflict:** Windows gateway; Wine only for dev/CI | ADR-0016 supersedes it **for DEMO only**; REAL stays native Windows (D-57) |
| ADR-0010 execution boundary | Accepted 2026-11-14 | `docs/adr/0010-execution-authorization-boundary.md` | needs modes and origins for manual DEMO; the lock stays | Amendment 1 (drafts §5) |
| ADR-0011 operator-confirmed AI | Accepted | `docs/adr/0011-operator-confirmed-ai-analysis.md` | none | — |
| ADR-0012 DEMO-only read-only gateway | Accepted 2026-11-14 | `docs/adr/0012-demo-only-read-only-gateway-link.md` | needs DEMO-only **writes** design and the on-prem transport | Amendment 1 (drafts §6) |
| ADR-0013 freshness/provenance | **Proposed** (D-18 "revise") | `docs/adr/0013-…` | the order ticket relies on `freshness.classify` | stays open (OD-11) |
| ADR-0014 cloud-first (Linode) | Accepted 2026-11-14 (architecture only) | `docs/adr/0014-cloud-first-deployment.md` | **Conflict:** the site is Linode | ADR-0017 supersedes it as the site; its security model carries over; Linode deferred |
| ADR-0015 local security foundation | **Proposed** | `docs/adr/0015-local-security-foundation.md` | unchanged; still needed before any deployment (B-ADR-1) | — |
| D-08 MT5 credential on the gateway host | Recorded | `DECISIONS.md:120-126` | the gateway host becomes the mt5 VM | D-58 |
| D-19 / D-25 Windows single host; multi-host seams | Recorded | `DECISIONS.md:274-286`, `:335-350` | the seams still apply | — |
| D-26 … D-30 Linode, region, size, containers, proxy | Recorded | `DECISIONS.md:371-418` | site, region, size replaced; exposure stricter | D-56 |
| D-31 / D-32 KEK file, file secrets | Recorded | `DECISIONS.md:420-438` | kept; KEK also exposed through hypervisor backups and disks | D-56, OD-H3-7 |
| D-34 Windows gateway preferred, Wine PoC | Recorded | `DECISIONS.md:451-457` | **conflict** | D-57 |
| D-36 / OD-4 public HTTPS | Recorded | `DECISIONS.md:467-489` | "public" replaced by private (proposed) | D-56, OD-H3-2 |
| D-37 PostgreSQL authoritative | Recorded | `DECISIONS.md:491-500` | kept | — |
| D-38 / OD-6 backups + Linode snapshots | Recorded | `DECISIONS.md:502-521` | snapshots → encrypted Proxmox backups; off-site kept | D-56, OD-H3-8 |
| D-43 email alerts | Recorded | `DECISIONS.md:577-591` | outbound only; dead-man heartbeat | D-56 |
| D-44 admin access | Recorded | `DECISIONS.md:592-605` | ZeroTier admin members; BMC/Proxmox in the management zone | D-56 |
| D-48 M0-D4 PostgreSQL 18 (bookworm wording) | Recorded | `DECISIONS.md:665-694` | variant → alpine | D-55 (reviewed, on-prem condition added) |
| D-53 Linode VM, NPM edge | Recorded | `DECISIONS.md:812+` | not the target; NPM not assumed | D-56, OD-H3-3, OD-H3-14 |
| D-54 ZeroTier | Recorded | `DECISIONS.md:909+` | kept for operator access; not for the MT5 link | D-56, ADR-0016 |

Architecture documents that describe Linode as the target (counts of "Linode" per file):
`CLOUD_OPERATIONS.md` (21), `LINODE_DEPLOYMENT_DESIGN.md` (18), `CLOUD_SECURITY.md` (13),
`PHASE_3_REVISED_ROADMAP.md` (8), `CLOUD_ARCHITECTURE.md` (7), `MT5_CLOUD_OPTIONS.md` (6),
`CLOUD_TEST_MATRIX.md` (2), `DOCKER_TOPOLOGY.md`, `deploy/README.md`, `compose.linode.yaml`,
`compose.yaml`, `CLAUDE.md`, and `deploy/host/docker-user-metadata.rules`. The last one blocks
the Linode metadata service and is not relevant on-prem. They are **not edited** in H3-B. On
acceptance of ADR-0017, H3-C adds an on-prem design document, and these files get a one-line
"deferred cloud option" note rather than a rewrite, so the Linode design stays usable later.

## 3. Security boundaries

The security zones Z0–Z6 and ZT are listed in ADR-0017 §5. The boundaries that matter most:

| Boundary | Control | Evidence / status |
|---|---|---|
| Internet → office | **no inbound port forward** (proposed); dashboard only via ZeroTier | ADR-0017 §4; OD-H3-2 |
| Browser → api | TLS at the edge (**blocked**, OD-H3-3); auth + mandatory TOTP; `__Host-` cookie; CSRF + Origin; trusted proxy only | `packages/maq-api/src/maq_api/web_security.py`, `security/auth.py` (implemented); edge not chosen |
| api → mt5 gateway | internal bridge `vmbr-mt5`, two members; bearer token; TLS + pin recommended | ADR-0016 §4 |
| Gateway → broker | filtered egress (broker + DNS); DEMO-only; writes 403 | `services/mt5-gateway/src/maq_mt5_gateway/app.py:225-228`, `:331-358` |
| Windows binaries ↔ application data | **hypervisor** boundary (mt5 VM ≠ app VM) + container controls | ADR-0016 §1 |
| Disposable PoC ↔ everything | own bridge, NAT egress only, no route to Z1–Z5, destroyed after | ADR-0016 table |
| Management plane | Proxmox UI/API, BMC and host SSH only in Z2 via admin members; Proxmox 2FA; `root@pam` for break-glass only | ADR-0017 §9 |
| AI ↔ execution | no session or gateway client in the analysis path; `origin=ai` always refused | H2_AI_DASHBOARD_DESIGN §9; ADR-0010 A1 |
| Physical | locked room or rack; BIOS/boot protection; disk encryption (OD-H3-7) | ADR-0017 §9 |

## 4. Credentials inventory (where each lives; none exists yet)

| Credential | Location | Backup | Rotation |
|---|---|---|---|
| KEK `techi_kek_v<N>` | app VM file secret, api only (D-31) | passphrase-wrapped **offline** export | rotation tooling exists (`security/rotation.py`) |
| Session key, DB passwords | app VM file secrets | regenerable / with the deployment record | restart |
| Gateway bearer token | app VM + mt5 VM file secrets | regenerable | replace both files, restart |
| MT5 DEMO password | mt5 VM file secret, `mt5` only (D-58) | none (re-issue at the broker) | broker → file → restart |
| age recipient (public) / identity (private) | host / **offline** | identity offline only | new key pair; re-seal |
| Off-site storage credential | host secret (client still BLOCKED, D-06) | — | provider |
| Email API key (OD-12) | host secret | — | provider |
| AI provider keys | **none** (no activation) | — | — |
| ZeroTier identities | per member; regenerable | — | re-join, re-authorize |
| Proxmox accounts, BMC | operator password manager; 2FA | sealed break-glass record | per policy |
| Operator password + TOTP + recovery codes | DB (hashed / sealed) | in DB backups (sealed) | in app; host-side reset only (D-44) |

## 5. Backup, recovery, access control, deployment prerequisites

**Backups** (ADR-0017 §7). The authoritative backup is the age-encrypted logical dump plus the
state snapshot plus the audit anchor, kept locally on a separate device and off-site. Proxmox
VM backups are an encrypted extra layer that **contains the KEK**. MT5 prefix snapshots are
encrypted. No RPO/RTO claim is made before a drill passes.

**Recovery scenarios to be designed in H3-C:**

| Scenario | Path |
|---|---|
| application error | previous digest (N=3) |
| bad migration | restore into a **new** database, then promote (`deploy/techi_ops/promote.py`) |
| VM corruption | restore the VM backup, then verify the DB against the logical dump |
| disk failure | redundant storage, H3-C |
| whole-server loss | off-site dumps + offline KEK export → replacement hardware |
| power loss | UPS shutdown, then ordered start |
| ISP outage | MT5 `unreachable`; the reconciler runs on return; never a resend |

**Access control:**
- dashboard: one admin role (D-03), mandatory TOTP, step-up for trading and credential actions;
- admin network = ZeroTier operator members (D-44 adapted);
- Proxmox: named accounts with 2FA;
- SSH: keys only;
- physical access restricted.

**Deployment prerequisites (all required before any on-prem staging):**

1. ADR-0017 and ADR-0015 accepted; D-55 … D-58 recorded.
2. Hardware: x86-64 with hardware virtualization, enough RAM and disk for the H3-C allocation,
   redundant storage, UPS.
3. Proxmox VE, NUT (UPS) and any backup server software reviewed under D-06.
4. The edge/TLS path approved **and passing the Critical gate** (OD-H3-3). This is currently
   impossible with both Caddy (G-7) and NPM.
5. PostgreSQL 18.7-alpine pinned (no earlier than 2026-11-22T04:08Z, D-55).
6. `age` and an off-site client approved (D-06); off-site target chosen (OD-H3-8).
7. Disk-encryption decision (OD-H3-7).
8. First-operator enrolment path: `HOST_TOTP_ENROLMENT_ACTIVATED` stays `False` until the
   ADR-0015 amendment (G-11).
9. Binance T-BINR-01 re-run from the office egress (D-56).
10. A restore drill passed on the target.
11. B-REH-1 (T-MIG-05 on a copy), B-REV-1 (human review).
12. For MT5: a passed PoC (13 criteria) and ADR-0016 accepted.

## 6. Unresolved conflicts and required operator decisions

| ID | Decision / conflict | Options | Recommendation | Needed by |
|---|---|---|---|---|
| **OD-H3-1** | Accept ADR-0017 / D-56 (on-prem supersedes ADR-0014 as the site; Linode deferred) | accept · revise | accept | H3-C |
| **OD-H3-2** | Dashboard exposure | (a) **ZeroTier-only, no inbound internet** · (b) public HTTPS as in OD-4 | (a): no internet attack surface at the office | H3-C |
| **OD-H3-3** | **Edge / TLS terminator: every current candidate is blocked** | (1) wait for the Caddy rebuild (G-7, date unknown); (2) NPM: fails `--fail-on critical` without waivers, and waivers are forbidden; (3) another official image (e.g. nginx) under D-06 + scan; (4) TLS in `maq-api serve` itself, a code change that needs review (D-25 named "uvicorn TLS" as a seam) | evaluate (3) and (4) in H3-C; no waiver in any case | before any exposure |
| **OD-H3-4** | Certificates for a private-only dashboard | ACME DNS-01 for a real domain (adds a DNS API secret) · internal CA (each device must trust it) | decide with OD-H3-2 in H3-C | H3-C |
| **OD-H3-5** | Persistent MT5 placement | **dedicated mt5 VM** (ADR-0016 opt. 3) · container inside the app VM (H2 opt. B) | dedicated mt5 VM: a hypervisor boundary at little cost | ADR-0016 |
| **OD-H3-6** | **Where the disposable Wine PoC runs.** The H3 brief says "do not install MT5 on the permanent server", yet the disposable VM is planned on the Proxmox host | (a) disposable VM on the Proxmox host, fully isolated (Z6); (b) separate hardware or a disposable cloud VM (the original MT5_CLOUD_OPTIONS §3.1) | operator interpretation needed; (a) is technically sound if Z6 isolation is verified first | H3-F |
| **OD-H3-7** | Disk / data encryption at rest (physical theft) | manual unlock at boot (breaks unattended recovery after power loss) · TPM-bound auto-unlock (protects against disk removal, not whole-server theft) · none + physical security | trade-off for the operator; H3-C presents details | H3-C |
| **OD-H3-8** | Off-site backup target and client | object storage + client (D-06) · second site / encrypted removable media rotation | must be off-site: the server is one physical location | H3-C |
| **OD-H3-9** | Binance from the office egress | re-run T-BINR-01; jurisdiction check | mandatory, blocking for Binance | before Binance |
| **OD-H3-10** | D-58: DEMO credential on the mt5 VM | accept · keep D-08 as is (Windows fallback only) | accept with the D-58 rules | ADR-0016 |
| **OD-H3-11** | ADR-0010 / ADR-0012 amendments (locks stay `False`) | accept · revise | accept: they authorize locked implementation only | H3-D |
| **OD-H3-12** | New platform dependencies: Proxmox VE, NUT, optional backup server, WineHQ, Windows CPython, Xvfb, tini | D-06 review each | review at H3-C / H3-F | H3-C/F |
| **OD-H3-13** | Alerting: email provider (OD-12) + off-site dead-man heartbeat | provider choice | — | before staging |
| **OD-H3-14** | The existing (deferred) Linode VM: keep running, power off, or delete | operator | decide explicitly. It runs third-party software and is billed while it exists; details are in the operator's notes, not in this public repository | operator |
| **OD-H3-15** | ZeroTier controller | hosted Central with D-54 mitigations · self-hosted | hosted (unchanged from D-54) | H3-C |

**Blockers carried forward, unchanged by H3-B:**

| ID | Blocker |
|---|---|
| G-7 | Caddy CVE-2026-4738: **open, blocking** |
| G-5 | ADR-0015 Proposed; B-REH-1; B-REV-1 |
| G-6 | PG pin date (2026-11-22) |
| G-8 | `age`, the off-site client, OD-12, OD-10 |
| G-10 | Wine PoC |
| G-11 | TOTP host enrolment gate |
| G-12 | D-06 dependency reviews |

G-9 (Linode VM size and host baseline) is replaced by the on-prem hardware prerequisites in §5.

## 7. Findings from this review

| ID | Finding | Evidence |
|---|---|---|
| H3B-1 | **No edge/TLS option currently passes the security gate.** Caddy fails on G-7; NPM fails `--fail-on critical` and waivers are forbidden; the api has no TLS mode. On-prem exposure, even ZeroTier-only, needs one of the OD-H3-3 paths | `IMAGE_SECURITY_R5B8.md` §4; H3-A Security run 43887689643; `packages/maq-api/src/maq_api/cli.py` (no TLS option) |
| H3B-2 | ADR-0014 is **Accepted** and names Linode, so the on-prem move needs a superseding ADR, not just a decision entry | `docs/adr/0014-cloud-first-deployment.md:1-20` |
| H3B-3 | Binance reachability was proved only from the Frankfurt VM. The office egress is untested | D-53 T-BINR-01 (`DECISIONS.md:812+`) |
| H3B-4 | Hypervisor backups and the physical disks expose the KEK in the same way the Linode snapshots did (OD-6). On-prem adds the risk of **physical theft** | D-31, D-38; ADR-0017 §6 |
| H3B-5 | The H3 instructions conflict: "disposable MT5/Wine VM" on Proxmox vs "do not install MT5 on the permanent server" | H3 brief; OD-H3-6 |
| H3B-6 | `compose.linode.yaml` sets `MAQ_DEPLOYMENT_TOPOLOGY: split` ("the MT5 gateway stays on Windows"). On-prem needs its own overlay and topology value | `compose.linode.yaml` (api environment) |

## 8. GO / NO-GO

| Gate | Decision | Reason |
|---|---|---|
| **H3-C (on-premises infrastructure design, documentation only)** | **GO** | The governance drafts give H3-C a consistent frame. H3-C presents the options for OD-H3-2/3/4/7/8/15 itself, so it does not need those answers first. Condition: the operator confirms OD-H3-1 (on-prem as the target) or allows H3-C to proceed on the draft |
| H3-D (locked trading-safety implementation) | not yet requested | needs OD-H3-11 |
| Staging / production on-prem | **NO-GO** | §5 prerequisites; G-7 open and blocking; H3B-1 |

## 9. Stop

H3-B is complete. **H3-C waits for the operator's review and explicit approval.**
