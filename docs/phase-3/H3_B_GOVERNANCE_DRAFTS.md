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

## 2. D-56 · On-premises deployment replaces Linode as the target (amends D-26, D-27, D-28, D-30, D-36, D-38, D-43, D-44, D-53)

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

## 7. What each draft authorizes on acceptance

| Draft | Authorizes | Does **not** authorize |
|---|---|---|
| D-55 | the pin change on/after 2026-11-22 after verification | pinning earlier; any waiver |
| D-56 / ADR-0017 | H3-C design for the site; later, separately approved installation | installation, network changes, deployment |
| D-57 / ADR-0016 | the PoC plan (H3-F) and, after a passed PoC, building the mt5 VM | MT5 on the app VM or host; REAL accounts; writes |
| D-58 | storing an allowlisted DEMO credential on the mt5 VM, once it exists | REAL credentials anywhere; env secrets |
| ADR-0010 A1 | implementing mode locks with `False` values (H3-D) | lifting any lock |
| ADR-0012 A1 | implementing gateway write-route checks that still refuse (H3-D) | any broker write |
