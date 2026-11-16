# ADR-0016: MetaTrader 5 under Wine for DEMO accounts, on a dedicated on-premises VM

- Status: **Proposed** (draft, 2026-11-16, R5-H3-B; documentation only). It must not be marked
  Accepted without the operator's explicit approval **and** a passed Wine proof of concept
  (§Decision 2). Until then D-34 and ADR-0004 remain in force.
- **Revision 1 (2026-11-16, H3-C operator access amendment):** ZeroTier is removed from the
  active design. Gateway TLS changes from recommended to **required**. The Windows fallback
  sits on an office zone, not on ZeroTier. Changed: Options 1, Decision 4 and 6.
- Date: 2026-11-16
- Supersedes on acceptance: **ADR-0004** for **DEMO** accounts only (ADR-0004 stays in force for
  any REAL account: native Windows). Amends **D-34** (D-57), **D-08** (D-58) and **ADR-0014**
  (through ADR-0017).
- Builds on: ADR-0010 and ADR-0012 (their H3-B amendments, `H3_B_GOVERNANCE_DRAFTS.md` §4–5),
  ADR-0017 (on-premises deployment, Proposed).
- Details: `docs/phase-3/H2_MT5_WINE_DESIGN.md` (B), `docs/phase-3/H3_B_REVIEW.md`.

## Context

- The official `MetaTrader5` Python package is a Windows-only wheel that talks to a running
  `terminal64.exe` over local IPC (`services/mt5-gateway/pyproject.toml`; ADR-0004).
- ADR-0004 (Accepted 2026-11-03) puts the gateway on native Windows and allows Wine only for
  development and CI. D-34 makes the Windows gateway the production candidate and Wine a
  time-boxed PoC "never on the production VM" (`docs/phase-3/MT5_CLOUD_OPTIONS.md` §3–3.1).
- The operator has chosen a **dedicated physical server at the TECHI office** with
  **Proxmox** virtualization, an isolated Linux application VM, and a **disposable** MT5/Wine
  test VM. Linode is deferred (H3-B authorization, 2026-11-16).
- The existing gateway (`maq-gateway`) already provides the HTTP contract, the DEMO-only
  start-up check (exit 3), the private-bind policy and the write refusal
  (`services/mt5-gateway/src/maq_mt5_gateway/cli.py`, `app.py`). Every broker write is
  refused by `BROKER_WRITES_LOCKED: Final = True` (`packages/maq-core/src/maq_core/safety.py:46`).

## Options

1. **Keep D-34:** the Windows gateway on a Windows PC/VPS. It is implemented, but it needs a
   Windows machine that stays on. In the cloud design the link crossed ZeroTier (D-54
   mitigation 4). On-prem without ZeroTier, it would have to be an office machine in its own
   zone.
2. **MT5/Wine as a container inside the application VM** (H2 Approach B). It is reproducible,
   but the container shares the application VM's kernel with the api and PostgreSQL.
3. **MT5/Wine as a container inside its own dedicated, persistent VM** ("mt5 VM") on the
   same Proxmox host, linked to the application VM by an isolated internal bridge.
   - Reproducibility: the same `techi-mt5` image as option 2.
   - Isolation: a **hypervisor boundary** between Windows binaries and the application data.
4. **MT5/Wine as host services** (H2 Approach A). Rejected in H2 (host attack surface, drift).
5. **RPyC bridge (`mt5linux`)**. Rejected: remote object access, extra dependency.

## Decision (proposed)

1. **Option 3 for DEMO accounts.** A persistent **mt5 VM** runs exactly one Docker service,
   `mt5`:
   - tini, Xvfb, the Wine terminal (`/portable`), and the Windows-Python `maq-gateway`;
   - non-root UID 10003, read-only root, `cap_drop: [ALL]`, `no-new-privileges`, the default
     seccomp profile;
   - the Wine prefix on a volume (H2_MT5_WINE_DESIGN §2–7).

   The terminal is installed into the prefix, never into the image.
2. **Gate: the proof of concept comes first.** The 13 acceptance criteria of
   H2_MT5_WINE_DESIGN §9 must pass on a **disposable** test VM, with a **fresh** MetaQuotes
   DEMO account, before the persistent mt5 VM is created. The PoC VM is destroyed afterwards.
   *Where* the disposable VM runs (on the Proxmox host or on separate hardware) is an open
   operator decision (OD-H3-6 in H3_B_REVIEW), because the H3 brief also says "do not install
   MT5 on the permanent server".
3. **DEMO only, never REAL.** The mt5 VM holds only DEMO credentials from the allowlist
   (D-58). A REAL account under Wine is excluded. Any REAL account stays under ADR-0004
   (native Windows) **and** needs a new ADR; live trading is out of scope.
4. **Network:**
   - the gateway binds only to its address on the internal bridge `vmbr-mt5`, whose only
     members are the application VM and the mt5 VM (the bind policy already accepts private
     addresses, `cli.py:35-57`);
   - egress from the mt5 VM is filtered to the broker's trade servers and DNS (plus
     MetaQuotes update hosts in the update window);
   - no LAN route and no other member on that bridge;
   - the bearer token stays;
   - **TLS with a pinned certificate is required** (Revision 1, H3-C: TLS on every link). The
     gateway already supports `--ssl-certfile/--ssl-keyfile` (`cli.py:107-108`), and the client
     supports a CA bundle (`maq_brokers/gateway.py`, `verify`).
5. **Writes stay locked.** Nothing in this ADR changes `BROKER_WRITES_LOCKED`. The gateway's
   write routes still answer 403. Write enablement for manual DEMO is governed only by the
   ADR-0010 amendment and a separate approval.
6. **Fallback remains:** option 1 (D-34 Windows gateway) stays implemented and documented.
   **On-prem (Revision 1, no ZeroTier):** a Windows gateway host must sit **in the office**,
   in its own zone (not the general LAN). Only the app VM may reach its gateway port, over TLS
   with a pinned certificate. If the mt5 VM is down, the api shows MT5 `unreachable`, and
   Binance and paper keep running (`MT5_CLOUD_OPTIONS.md` §6).

## Disposable testing vs persistent deployment

| | Disposable Wine test VM (PoC) | Persistent mt5 VM |
|---|---|---|
| Purpose | prove the 13 criteria; measure | serve DEMO market data (and, after separate approval, manual DEMO writes) |
| Account | a **fresh** MetaQuotes DEMO account created for the test | allowlisted DEMO account(s) only (D-58) |
| Lifetime | created for the test, **destroyed** after the report; its disk is never reused | long-lived; image updated by digest; prefix snapshots |
| Network | own isolated bridge, NAT egress only; **no route** to the app VM, management VLAN or office LAN | `vmbr-mt5` to the app VM only + filtered egress |
| Data | nothing persists; measurement exports leave via the report only | prefix volume (secret-bearing if the terminal stores credentials; D-58 forbids saving the password) |
| Writes | none (`BROKER_WRITES_LOCKED`) | none until the ADR-0010 amendment + approval |
| Backups | none | encrypted prefix snapshots (age), excluded from unencrypted hypervisor backups |
| Approval | operator approval of the PoC (cost, location, licence review) | acceptance of this ADR **after** a passed PoC |

## Consequences

- Positive:
  - no Windows machine to keep running;
  - the MT5 link no longer crosses ZeroTier (D-54's rogue-member risk does not apply to it);
  - a hypervisor boundary separates Windows binaries from the database and the KEK;
  - the image is built, scanned and digest-pinned like every other image.
- Negative:
  - MT5 under Wine is community-supported, not vendor-supported;
  - terminal updates can force maintenance windows (H2_MT5_WINE_DESIGN §5);
  - one more VM to patch;
  - the DEMO credential lives on office hardware (physical-theft risk; ADR-0017 disk
    encryption decision).
- New dependencies under D-06: WineHQ packages, a Windows CPython distribution (hash-verified),
  Xvfb, tini. Each gets the version, advisory and 7-day review before the image is built.
- Code changes needed later (not authorized here):
  - gateway `*_FILE` secrets (H2-F09);
  - `demo_only` plus a fresh account check on write routes (H2-F01/F02/F03);
  - a gateway-local kill switch (H2-F08);
  - a new deployment topology value for "co-located gateway" (`services.runtime`, no
    hard-coded roles).
- The ADR index (`docs/adr/README.md`) lists this ADR as **📝 Proposed**, as it already does
  for ADR-0013 and ADR-0015. The status there changes only when the operator decides.
  *(Corrected in the Git closeout, F-4. The draft said the row would be added only on
  acceptance.)*
