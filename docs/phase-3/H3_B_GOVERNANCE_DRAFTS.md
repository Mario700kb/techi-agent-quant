# R5-H3-B — Governance Drafts (decision and ADR amendments)

- **Status:** drafts for operator review, 2026-11-16. **Nothing here is applied.**
  `DECISIONS.md` and the accepted ADRs are unchanged. On approval, each block is inserted
  verbatim (DECISIONS: appended as a new entry; ADRs: appended as an "Amendment" section, with
  the original text kept for traceability, as was done for D-35/D-54).
- **Numbering:** D-55 … D-58 are the next free ids (the last recorded is D-54). The operator
  may renumber.
- **Invariants that no draft changes:** `BROKER_WRITES_LOCKED: Final = True`
  (`packages/maq-core/src/maq_core/safety.py:46`), `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`
  (`packages/maq-api/src/maq_api/security/admin_cli.py:40`), the Grype `--fail-on critical`
  gate with no waiver, and **G-7 (Caddy CVE-2026-4738) open and blocking for deployment**.
- **Revision 1 (2026-11-16, H3-C operator access amendment):** office-LAN-only access. No
  ZeroTier, no remote VPN, TLS required on the LAN, default-deny between zones. Changed: D-56
  (rows D-30, D-36, D-44, D-54 and a new access paragraph), D-57 (fallback path, link row),
  ADR-0012 Amendment 1 (transport). Each change is marked *(Rev. 1)*.
- **Revision 2 (2026-11-16, INFRA-03 / OD-1, operator infrastructure decision):**
  - one Microsoft Hyper-V host and exactly **one** Ubuntu 26.04.1 LTS VM;
  - MT5/Wine is containerized in that VM;
  - no Proxmox, no separate mt5 VM, no disposable PoC VM, no Linode production deployment.

  New drafts **D-56 Rev. 2, D-57 Rev. 2 and D-58 Rev. 2** are in §8, together with the
  traceability matrix (§8.5). The Rev. 1 drafts in §2–§4 are kept unchanged as the record. Each
  carries a supersession note. Short Rev. 2 notes are added to D-55 condition (6), ADR-0012
  Amendment 1 (transport) and §7. **Revision 2 is a draft: it accepts nothing and authorizes no
  operation.** The lock line numbers above are historical; today the constants are at
  `safety.py:58-62`.

---

## 1. D-55 · PostgreSQL 18.7 uses the Alpine variant (amends D-48 M0-D4)

The text is as drafted in `H2_POSTGRES_ALPINE_PLAN.md` §1. It was reviewed for the on-premises
site and has **one addition**: condition (6).

> ### D-55 · Amends D-48 M0-D4: PostgreSQL 18.7 uses the Alpine variant
> - **Recorded (operator, 2026-11-16):** server, backup and restore images use
>   `postgres:18.7-alpine` (Alpine 3.24, musl). This replaces the "18.7-bookworm" wording of
>   M0-D4 and R5-B8's trixie recommendation. Major 18, the 7-day rule and the digest pin are
>   unchanged. 18.6-bookworm stays CI-only until the 18.7-alpine pin lands; in that same change
>   CI moves to the pinned digest.
> - **Why:** on the 2026-11-16 Grype DB, 18.7-alpine has 0 Critical and 0 High; trixie has
>   1 Critical (libxml2, won't-fix), bookworm 6. It is the only candidate that passes without
>   a waiver. No real PostgreSQL data exists yet.
> - **Conditions:**
>   (1) pin no earlier than **2026-11-22T04:08Z** for digest `b6972e11…0f015`, after renewed
>   verification (H2_POSTGRES_ALPINE_PLAN §8); a re-pushed tag restarts the clock;
>   (2) initdb with `--locale-provider=builtin --builtin-locale=C.UTF-8`;
>   (3) postgres UID/GID **70** in every file listed in H2_POSTGRES_ALPINE_PLAN §2;
>   (4) `compose-linux`, `edge-linux` and the PostgreSQL suite pass on the pinned digest;
>   (5) `image-postgres-report` becomes a `--fail-on critical` gate;
>   (6) *(on-prem)* the data volume lives on the app VM's disk. Proxmox VM backups of a
>   running database are crash-consistent only: the logical age-encrypted dump stays the
>   authoritative recovery path (D-38, ADR-0017 §7).
> - **Consequence:** a later move to a glibc variant is a logical dump/restore, never an
>   in-place data-directory switch.

**Review result:** valid for on-prem. The architecture change does not affect the pin date,
the UID change or the file list. One open check depends on the hardware: the server must be
x86-64 or arm64, and x86-64 is required anyway for MT5/Wine.

*(Rev. 2 note: on the single Hyper-V VM, condition (6) reads "Hyper-V checkpoints/exports"
instead of "Proxmox VM backups". The rule itself is unchanged: they are crash- or
file-system-consistent only, and the logical age-encrypted dump stays authoritative. See
ADR-0017 Revision 2, Decision 8. The quoted draft text above is not edited.)*

## 2. D-56 · On-premises deployment replaces Linode as the target (amends D-26, D-27, D-28, D-30, D-36, D-38, D-43, D-44, D-53)

*(Rev. 1 draft, kept as the record. **Superseded by D-56 Rev. 2 (§8.1) where they differ:**
Hyper-V instead of Proxmox; one VM instead of an application VM plus a disposable MT5/Wine VM.)*

> ### D-56 · The production site is a dedicated on-premises Proxmox server; Linode is deferred
> - **Recorded (operator, 2026-11-16, H3-B authorization):** a dedicated physical server at the
>   TECHI office, Proxmox virtualization, an isolated Linux application VM, and a disposable
>   MT5/Wine test VM. Linode deployment is deferred. ADR-0017 (Proposed) holds the
>   architecture.
> - **Effect on earlier decisions** (each keeps its text for traceability):
>   | Decision | Effect |
>   |---|---|
>   | D-26 (Linode VM, Compose) | site replaced; Compose model kept |
>   | D-27 (region Frankfurt, Binance test) | region n/a; **Binance reachability (T-BINR-01) must be re-run from the office egress**; failure blocks Binance |
>   | D-28 (4 GB → 8 GB) | replaced by H3-C VM allocation |
>   | D-29 (containers) | kept, plus the edge/TLS service chosen under OD-H3-3 |
>   | D-30 (only the proxy is public) | **stricter:** nothing is public, no port forwarding, no remote VPN; the edge listens only for approved office subnets *(Rev. 1)* |
>   | D-31 / D-32 (file KEK, file secrets) | kept; the KEK is also readable from Proxmox backups and physical disks |
>   | D-36 / OD-4 (public HTTPS + TOTP + IP restrictions) | all auth controls kept; "public HTTPS" replaced by **HTTPS for approved office VLANs/subnets only**; TLS mandatory on the LAN; the office LAN is not trusted *(Rev. 1)* |
>   | D-37 (PostgreSQL authoritative, one-time import) | kept; the import source is still a **copy** of the Windows SQLite DB, never the live file |
>   | D-38 / OD-6 (age dumps off-site + Linode snapshots) | off-site dumps kept; Linode snapshots replaced by encrypted Proxmox VM backups, with the same "not a DB recovery until drilled" rule |
>   | D-39 (manual, digest-pinned deployment) | kept; release archive over SSH (R5-H) |
>   | D-43 (email alerts) | kept; off-site dead-man heartbeat instead of an inbound uptime probe |
>   | D-44 (admin access) | admin network = the **administrative VLAN** (on premises); Proxmox/BMC reachable only from it; Proxmox 2FA; physical access control. **Travel access is removed**: no remote path exists *(Rev. 1)* |
>   | D-53 (Linode VM, NPM edge) | the Linode VM is deferred (its disposition: OD-H3-14); NPM is **not** assumed for on-prem (OD-H3-3) |
>   | D-54 (ZeroTier) | **inactive for the on-prem site**: no ZeroTier in the active design; kept as the record for the deferred cloud option *(Rev. 1)* |
> - **Access policy (operator, 2026-11-16, Rev. 1):** the Proxmox server and the dashboard are
>   reachable **only from authorized TECHI office LAN networks**:
>   - dashboard/API only from approved office VLANs/subnets, over TLS;
>   - Proxmox management only from the administrative VLAN;
>   - PostgreSQL, the MT5 gateway and internal services isolated;
>   - default-deny between zones;
>   - controlled outbound only: DEMO broker, market data, AI providers (when approved),
>     updates, encrypted off-site backups;
>   - no public inbound access, no port forwarding, no ZeroTier, no remote VPN;
>   - devices on the office LAN are not trusted by default.
> - **Not authorised by this record:** installation or configuration of the server, any
>   deployment, any network change at the office.

## 3. D-57 · MT5 path: reconcile D-34 and ADR-0004 with the on-premises architecture

*(Rev. 1 draft, kept as the record. **Superseded by D-57 Rev. 2 (§8.2) where they differ:**
- MT5/Wine is a container in the single VM, not a persistent mt5 VM;
- the PoC runs in the same VM while it is pre-production, replacing "the PoC VM never shares a
  bridge, disk or credential with the app VM";
- the link is a Docker internal network, not `vmbr-mt5`.)*

> ### D-57 · MT5 for DEMO accounts under Wine on a dedicated on-premises VM, after a passed PoC
> - **Amends D-34** (Windows gateway preferred, Wine PoC experimental):
>   - **Target for DEMO:** ADR-0016 option 3 (a persistent mt5 VM running the `techi-mt5`
>     container), **conditional** on the PoC passing all 13 criteria of H2_MT5_WINE_DESIGN §9.
>   - **Before the PoC passes**, D-34 is the only MT5 path. On-prem without ZeroTier
>     *(Rev. 1)*, that means a Windows gateway host **in the office**, in its own zone, reachable
>     only from the app VM over TLS with a pinned certificate.
>   - **After the PoC passes and ADR-0016 is accepted**, the Windows gateway becomes the
>     documented fallback.
> - **Amends ADR-0004 for DEMO only:** ADR-0004's rule "real-money accounts on native Windows"
>   stays in force without change. Wine is never used for a REAL account. ADR-0004's
>   "Wine for development and CI" is extended to "Wine for DEMO accounts in production after the
>   PoC".
> - **The PoC location replaces MT5_CLOUD_OPTIONS §3.1's "disposable hourly Linode"** with a
>   disposable VM, subject to OD-H3-6 (on the Proxmox host or on separate hardware). The
>   fresh-DEMO-account rule and "never on the production system" stay: the PoC VM never shares
>   a bridge, disk or credential with the app VM.
> - `BROKER_WRITES_LOCKED: Final = True` is unchanged.

**Reconciliation table:**

| Statement | ADR-0004 | D-34 | MT5_CLOUD_OPTIONS | After D-57 / ADR-0016 |
|---|---|---|---|---|
| Where the gateway runs (DEMO) | native Windows | Windows PC/VPS | Option A | mt5 VM under Wine **after the PoC**; Windows fallback |
| Where the gateway runs (REAL) | native Windows | — | — | native Windows **and** a new ADR (live is out of scope) |
| Wine status | dev/CI only | experimental PoC | "not production-ready" | DEMO production candidate, gated by 13 criteria |
| PoC environment | — | disposable VM | disposable Linode | disposable VM (OD-H3-6) |
| Link | HTTP/WebSocket | WireGuard → ZeroTier (D-54) | ZeroTier | internal hypervisor bridge `vmbr-mt5`, TLS required; fallback: an office Windows host in its own zone, TLS required; **no ZeroTier** *(Rev. 1)* |

## 4. D-58 · DEMO credential storage (amends D-08)

*(Rev. 1 draft, kept as the record. **Superseded by D-58 Rev. 2 (§8.3) where they differ:**
- "the mt5 VM" becomes the single VM;
- "never stored in … backups of the app VM" cannot hold when the app VM is the MT5 host. VM-level
  backups become secret-bearing.)*

D-08 (`DECISIONS.md:120-126`): "terminal selection and `MAQ_MT5_PASSWORD` stay gateway-host
settings". On-prem with ADR-0016, the gateway host **is** the mt5 VM on TECHI hardware. The
amendment keeps D-08's principle (the credential never reaches the api, the DB, the browser or
Git) and adds storage rules.

> ### D-58 · DEMO credentials on the mt5 VM (amends D-08)
> - **Scope:** only DEMO accounts on the allowlist (`demo_accounts`, H2_DEMO_TRADING_DESIGN §5).
>   **A REAL credential is never stored on the server, in any VM.**
> - **Storage:**
>   - the password is a file secret `techi_mt5_password` on the mt5 VM, owned 10003:10003,
>     mode 0400, mounted only into the `mt5` service. It is never an environment variable;
>     this requires the gateway `*_FILE` support (H2-F09; code change, not authorized here);
>   - the login and server are a non-secret `techi_mt5_login` file, also allowlisted in the
>     gateway's local allowlist;
>   - the gateway bearer token is a file secret on the mt5 VM and the app VM only.
> - **The terminal must not save the password.** Re-login uses `initialize(login, password,
>   server)` on every start (`mt5.py:207-212`). If the PoC shows the terminal cannot run without
>   a saved password, the prefix volume becomes secret-bearing: encrypted snapshots only and no
>   unencrypted hypervisor backup of the mt5 VM's data disk. In that case this record must be
>   revised.
> - **Never stored in:** the api, PostgreSQL, the credential store, backups of the app VM,
>   logs, Git, the dashboard, the disposable PoC VM (which uses its own fresh account).
> - **Rotation:** change the password at the broker → replace the file → restart `mt5`. On any
>   suspicion of exposure, also rotate the gateway token.
> - **Physical risk:** the credential is on office hardware. Protection at rest is the disk
>   encryption decision OD-H3-7. Exposure of a DEMO credential cannot move money, but it can
>   trade the DEMO account once writes are enabled, so the gateway allowlist and the kill switch
>   apply.
> - **D-08's Configuration Center part** (gateway URL, token, timeouts, instruments in the api)
>   is unchanged.

## 5. ADR-0010 amendment · Mode-specific locks (draft)

To be appended to `docs/adr/0010-execution-authorization-boundary.md` as "Amendment 1
(proposed 2026-11-16)". It describes a **future code change**. Nothing is implemented, and no
lock changes value.

> ## Amendment 1 (proposed 2026-11-16): execution modes and origins
> - **Unchanged:** one boundary (`require_broker_write`); `BROKER_WRITES_LOCKED: Final = True`
>   as the **master lock**; DEMO-only; positive SL and volume; all refusal reasons listed.
> - **Added (when implemented, H3-D):**
>   - two further code constants, both `False`:
>     `MANUAL_DEMO_WRITES_ENABLED: Final = False` and `AUTO_DEMO_WRITES_ENABLED: Final = False`;
>   - a write is allowed only when the master lock is lifted **and** the mode's own constant
>     is `True`;
>   - lifting either constant is a separate reviewed code change with its own operator
>     approval;
>   - there is **no** constant for live trading: REAL is always refused;
>   - `WriteOrigin` ∈ {`operator_ticket`, `kill_switch`, `strategy`, `ai`}:
>     `ai` is **always refused**; `operator_ticket` needs the manual constant; `strategy` needs
>     the auto constant; `kill_switch` flatten is a write and follows the master lock;
>   - new refusal codes: `mode_locked`, `origin_ai`, `account_not_allowlisted`;
>   - `WriteRequest` carries `origin`, the account server and an HMAC of the login, so that
>     the allowlist is evaluated at every layer.
> - **Tests:** `tests/test_execution_lockdown.py` keeps passing without
>   `simulated_broker_writes`. New tests assert both new constants are `False` and that
>   `origin=ai` is refused under every combination of constants.
> - **Separation of modes:** paper (simulated, allowed) · manual DEMO (operator ticket) ·
>   automated DEMO (strategy; not proposed to be enabled in R5) · live (no path).
> - **Consequence:** accepting this amendment authorizes **implementing the locked structure**
>   only. It does not enable any write.

## 6. ADR-0012 amendment · DEMO-only writes through the gateway (draft)

To be appended to `docs/adr/0012-demo-only-read-only-gateway-link.md` as "Amendment 1
(proposed 2026-11-16)".

> ## Amendment 1 (proposed 2026-11-16): write routes, fresh account checks, on-prem link
> - **Unchanged:** private-only bind; exit 3 on a non-DEMO account; masked login; the bearer
>   token held server-side only; failures shown as unavailable, never zero; no automation of
>   network exposure.
> - **Write routes** (`POST /orders`, `DELETE /orders/{id}`, position close and modify) get
>   the same `demo_only` dependency as the data routes, plus, at write time:
>   (a) a **fresh** `account_info()` in the adapter's worker thread immediately before
>   `order_send`; the 30 s cache of `AccountGuard` (`app.py:123-146`) is not used for writes;
>   (b) the server and login must match the gateway-local DEMO allowlist;
>   (c) symbol allowlist and maximum volume enforced at the gateway as a second layer;
>   (d) a gateway-local kill-switch file makes every write route answer 423;
>   (e) the boundary is called with the account kind (fixes H2-F03).
>   **They still answer 403 while `BROKER_WRITES_LOCKED` is `True`.**
> - **New read-only routes:** `POST /orders/check` (`order_check`, `order_calc_margin`; never
>   sends) and `GET /orders/map/{client_order_id}` (the persisted ticket map, for
>   reconciliation).
> - **Secrets:** token and MT5 password from `*_FILE` settings; a bad file fails closed.
> - **Transport (on-prem, Rev. 1):** the internal hypervisor bridge `vmbr-mt5` (ADR-0016), with
>   **TLS and a pinned certificate required**. The Windows fallback is an office host in its own
>   zone, also with TLS required. No ZeroTier and no VPN. The Tailscale wording in the original
>   decision is historical.
> - **Consequence:** accepting this amendment authorizes implementing these checks with
>   writes still refused.

*(Rev. 2 note:
- on the single VM, the transport is the Docker internal network `mt5link` (members `api` and
  `mt5` only), with TLS and a pinned certificate still required (ADR-0016 Revision 2,
  Decision 5);
- "the internal hypervisor bridge `vmbr-mt5`" above is the Rev. 1 wording;
- the Windows-fallback sentence is the record of the Windows path, which is not pursued before the
  Wine trials;
- the quoted draft text is not edited.)*

## 7. What each draft authorizes on acceptance

| Draft | Authorizes | Does **not** authorize |
|---|---|---|
| D-55 | the pin change on/after 2026-11-22 after verification | pinning earlier; any waiver |
| D-56 / ADR-0017 | H3-C design for the site; later, separately approved installation | installation, network changes, deployment |
| D-57 / ADR-0016 | the PoC plan (H3-F) and, after a passed PoC, building the mt5 VM | MT5 on the app VM or host; REAL accounts; writes |
| D-58 | storing an allowlisted DEMO credential on the mt5 VM, once it exists | REAL credentials anywhere; env secrets |
| ADR-0010 A1 | implementing mode locks with `False` values (H3-D) | lifting any lock |
| ADR-0012 A1 | implementing gateway write-route checks that still refuse (H3-D) | any broker write |

*(Rev. 2 note: the D-56, D-57 and D-58 rows above are the Rev. 1 record. For the single-VM target,
§8.4 replaces them. The D-57 row's "does not authorize MT5 on the app VM or host" is superseded
there **only if** the operator accepts D-57 Rev. 2.)*

---

## 8. Revision 2 drafts (2026-11-16, INFRA-03 / OD-1)

These drafts reflect the operator's infrastructure decision of INFRA-02/INFRA-03. They are
**drafts**: nothing is inserted into `DECISIONS.md`, no decision is Accepted, and no operation is
authorized until the operator accepts each one separately. The architecture is in ADR-0016
Revision 2 and ADR-0017 Revision 2 (both **Proposed**).

### 8.1 D-56 Rev. 2 · Production site: one Ubuntu VM on an on-premises Hyper-V host; Linode deferred

> ### D-56 · The production site is one Ubuntu VM on an on-premises Microsoft Hyper-V host
> - **Recorded (operator, INFRA-02/INFRA-03, 2026-11-16):**
>   - one Microsoft Hyper-V host and exactly one Ubuntu 26.04.1 LTS VM;
>   - the VM, as operator-provided values: 8 vCPU, about 8 GB, about 127 GB, LVM; Docker Engine
>     29.10.0 and Compose 5.7.1, both subject to D-06;
>   - the VM runs the api, the dashboard, PostgreSQL, the TLS edge and MT5/Wine;
>   - no Proxmox, no separate MT5 VM, no Linode production deployment;
>   - firewall, networking, routing and host access are operator-owned;
>   - ADR-0017 Revision 2 holds the architecture.
> - **Effect on earlier decisions:** as in the Rev. 1 table (§2), except:
>   - D-28 → ADR-0017 Rev. 2 Decision 2 (VM resources and growth);
>   - D-38 / OD-6 → Hyper-V checkpoints/exports as an **additional, secret-bearing,
>     non-authoritative** layer. The age-encrypted dumps, pulled off the VM, stay authoritative;
>   - D-44 → Hyper-V and Windows host administration is operator-owned. There is still no remote
>     access path.
> - **Redis:** named by the operator, **reserved and not deployed** until an approved consumer
>   exists (ADR-0009 and DOCKER_TOPOLOGY unchanged).
> - *(Rev. 1, superseded: "a dedicated physical server at the TECHI office, Proxmox
>   virtualization, an isolated Linux application VM, and a disposable MT5/Wine test VM".)*
> - **Not authorized by this record:** installation, configuration, deployment, or any network or
>   firewall change.

### 8.2 D-57 Rev. 2 · MT5 for DEMO under Wine, containerized in the single VM, after a passed PoC

> ### D-57 · MT5 for DEMO accounts under Wine in a container in the single VM, after a passed PoC
> - **Amends D-34:**
>   - the DEMO target is ADR-0016 Revision 2 option 2: the `mt5` container in the single VM;
>   - the contingency is host-managed Wine, only after technical evidence;
>   - the Windows gateway stays implemented and documented, but is **not pursued before the
>     evidence-based Wine trials**;
>   - until the PoC passes and ADR-0016 is accepted, D-34 remains formally in force. No MT5 path
>     is deployed.
> - **Amends ADR-0004 for DEMO only.** REAL accounts stay on native Windows and need a new ADR.
>   Wine is never used for a REAL account.
> - **PoC conditions** (same VM, pre-production):
>   - no real PostgreSQL data and no operator credentials in use;
>   - a fresh MetaQuotes-Demo account;
>   - a Hyper-V checkpoint before the first install, then a revert or a prefix rebuild after the
>     report;
>   - writes refused three times over: the master lock, no execution policy, and the kill-switch
>     file;
>   - zero open and zero historical orders on the account as a pass condition;
>   - **no broker order submission**.
>
>   *(Rev. 1, superseded: "a disposable VM … the PoC VM never shares a bridge, disk or credential
>   with the app VM".)*
> - **Link:** the Docker internal `mt5link` network, TLS with a pinned CA, and the bearer token
>   from files. *(Rev. 1, superseded: "internal hypervisor bridge `vmbr-mt5`".)*
> - `BROKER_WRITES_LOCKED: Final = True`, `MANUAL_DEMO_WRITES_ENABLED: Final = False` and
>   `AUTO_DEMO_WRITES_ENABLED: Final = False` are unchanged.

### 8.3 D-58 Rev. 2 · DEMO credentials in the single VM (amends D-08)

> ### D-58 · DEMO credentials in the single VM (amends D-08)
> - **Scope:** allowlisted DEMO accounts only. **A REAL credential is never stored in the VM.**
> - **Storage:**
>   - `techi_mt5_password` is a file secret, 10003:10003, mode 0400, mounted only into `mt5`;
>   - the login and server are a non-secret file;
>   - the gateway token is two file copies with the same value (10001 for the api, 10003 for
>     `mt5`);
>   - the gateway TLS key is 10003, 0400;
>   - none of them is ever an environment variable. This requires the gateway `*_FILE` support
>     (H2-F09; a code change, not authorized here).
> - **The terminal must not save the password.** If the PoC shows it must, the prefix becomes
>   secret-bearing: age-sealed snapshots only, and this record is revised.
> - **Co-location (new in Rev. 2):**
>   - the DEMO credential shares the VM, the kernel and every VM-level backup with the KEK and the
>     database;
>   - Hyper-V checkpoints and exports are therefore **secret-bearing**, stored encrypted and with
>     restricted access;
>   - a Wine compromise followed by a container escape could read the credential and the KEK.
>     This is an accepted residual risk (ADR-0016 Rev. 2).
>
>   *(Rev. 1, superseded: "Never stored in: … backups of the app VM", which cannot hold when the
>   app VM is the MT5 host.)*
> - **Never stored in:** the api, PostgreSQL, the credential store, L1 database backups, logs,
>   Git, the dashboard.
> - **Rotation and physical risk:** as in Rev. 1 (§4).

### 8.4 What each Revision 2 draft authorizes on acceptance

| Draft | Authorizes | Does **not** authorize |
|---|---|---|
| D-56 Rev. 2 / ADR-0017 Rev. 2 | the single-VM site design; later, separately approved preparation of the VM | installation, LVM or network changes, deployment, Redis |
| D-57 Rev. 2 / ADR-0016 Rev. 2 | the PoC plan in the pre-production VM; after a passed PoC, the persistent `mt5` service in the single VM | REAL accounts; any broker write or order; env secrets; host-managed Wine without the contingency trigger |
| D-58 Rev. 2 | storing an allowlisted DEMO credential as a file secret in the single VM, once `*_FILE` support exists | REAL credentials anywhere; env secrets; unencrypted VM-level backups |

### 8.5 Traceability matrix (Proxmox, Linode and separate-MT5-VM assumptions)

| # | Requirement | Current reference | Conflict | Proposed correction | Approval needed |
|---|---|---|---|---|---|
| T-01 | Hyper-V host, no Proxmox | ADR-0017 Rev. 1 record; `H3_C_ONPREM_INFRASTRUCTURE.md` §2–3 | Proxmox VE, ZFS, PVE accounts | ADR-0017 Rev. 2 Decisions 1–2; H3-C banner | ADR-0017 Rev. 2 |
| T-02 | exactly one VM | ADR-0017 Rev. 1 §2; H3-C §4 | three VMs | one VM with a service list | ADR-0017 Rev. 2 |
| T-03 | MT5 in the same VM | ADR-0016 Rev. 1 Decision 1 (option 3); §3 | a separate persistent mt5 VM | option 2 (container) | ADR-0016 Rev. 2; D-57 Rev. 2 |
| T-04 | same-VM placement authorized | §7 D-57 row | explicit prohibition | §8.4 | D-57 Rev. 2 |
| T-05 | PoC isolation | ADR-0016 Rev. 1 Decision 2; §3 | a disposable separate VM | pre-production, fresh DEMO account, checkpoint, writes refused three times | ADR-0016 Rev. 2; D-57 Rev. 2 |
| T-06 | gateway transport | ADR-0016 Rev. 1 Decision 4; §3 link row; §6 | `vmbr-mt5` | Docker `mt5link`, TLS + pinned CA + bearer | ADR-0016 Rev. 2; ADR-0012 A1 note |
| T-07 | isolation claim | ADR-0016/0017 Rev. 1 Consequences; `H3_B_REVIEW.md` §3 | "hypervisor boundary" | shared kernel, accepted residual risk | ADR-0016/0017 Rev. 2 |
| T-08 | credential storage | §4 D-58 | "never in backups of the app VM" | VM-level backups are secret-bearing | D-58 Rev. 2 |
| T-09 | VM backups | ADR-0017 Rev. 1 §7; D-55 (6); H3-C §13 L2 | Proxmox backups | Hyper-V checkpoint/export limits | ADR-0017 Rev. 2; the D-55 note |
| T-10 | firewall ownership | ADR-0017 Rev. 1 §5; H3-C §6 | the Proxmox firewall as enforcement | operator-owned; TECHI tests the flows | ADR-0017 Rev. 2 |
| T-11 | administration | ADR-0017 Rev. 1 §9 | Proxmox UI, `root@pam` | Hyper-V and Windows administration, operator-owned | ADR-0017 Rev. 2 |
| T-12 | no Linode production | ADR-0014 (Accepted); D-26…D-30, D-53, D-54 | the Accepted ADR names Linode | the record of the deferred option on ADR-0017 acceptance | ADR-0017 acceptance |
| T-13 | Wine status | ADR-0004; D-34 | Wine for dev/CI only; Windows preferred | the DEMO target after the PoC; Windows not pursued before the Wine trials | D-57 Rev. 2 |
| T-14 | gateway secrets as files | D-32; `services/mt5-gateway/src/maq_mt5_gateway/cli.py` (env) | H2-F09 | `*_FILE` support | code approval (INFRA-04) |
| T-15 | co-located topology | `packages/maq-api/src/maq_api/settings.py`, `packages/maq-api/src/maq_api/services/runtime.py` | only `single_host` / `split` | a `co_located` value | code approval (INFRA-04) |
| T-16 | Redis | the operator's list vs ADR-0009 and DOCKER_TOPOLOGY | no consumer | reserved, not deployed | operator (OD-R) |
| T-17 | Ubuntu version | H3-C §4 (24.04 baseline); `deploy/systemd/techi-tmpfiles.conf`; `deploy/techi_ops/backup.py` | 24.04 assumed | 26.04.1 under D-06 (ADR-0017 Rev. 2 Appendix D) | D-06 records |
| T-18 | Compose overlay | ADR-0017 §3 | `compose.onprem.yaml` does not exist | contents per ADR-0017 Rev. 2 Decision 3 | code approval (INFRA-04) |
| T-19 | deploy kit | `deploy/README.md`, `deploy/systemd/techi.service`, `deploy/techi_ops/preflight.py` | Linode, ZeroTier and NPM hard-coded | on-prem variants | code approval (INFRA-04) |
| T-20 | PostgreSQL variant | `compose.yaml` comment (bookworm), preflight UID 999 | D-55 (alpine, UID 70) | applied with the D-55 pin change | D-55 acceptance |
| T-21 | PoC location | `H3_B_REVIEW.md` OD-H3-6; `H3_C_REVIEW.md` §5 | open | the same VM, pre-production | D-57 Rev. 2 |
| T-22 | Approach B status | the `H2_MT5_WINE_DESIGN.md` banner | says superseded | reinstated by ADR-0016 Rev. 2 (banner added) | ADR-0016 Rev. 2 |
| T-23 | historical documents | `H2_FINAL_REVIEW.md`, `MT5_CLOUD_OPTIONS.md`, `PHASE_3_REVISED_ROADMAP.md`, `G7_REMEDIATION_REVIEW.md` (untracked) | Proxmox / Linode wording | supersession banners; bodies kept. The untracked G-7 review is left untouched | — |
| T-24 | ADR index | `docs/adr/README.md` rows 0016/0017 | titles | titles updated; status 📝 Proposed unchanged | with Rev. 2 |
