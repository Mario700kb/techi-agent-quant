# ADR-0016: MetaTrader 5 under Wine for DEMO accounts, containerized in the single on-premises Ubuntu VM

- Status: **Proposed** (Revision 2 draft, 2026-11-16, INFRA-03 / OD-1; documentation only). It
  must not be marked Accepted without the operator's explicit approval **and** a passed
  technical proof of concept (Revision 2, Decision 3). Until then D-34 and ADR-0004 remain in
  force. **The PoC has not been run.**
- **Revision 2 (2026-11-16, INFRA-03, operator infrastructure decision):**
  - one Microsoft Hyper-V host and exactly **one** Ubuntu 26.04.1 LTS VM;
  - MT5 runs through Wine in a container inside that same VM;
  - there is **no separate mt5 VM, no disposable PoC VM and no Proxmox**;
  - containerized Wine is the primary design, and host-managed Wine is a contingency that needs
    technical evidence first.

  Changed: the title, Context, Options, Decisions, the phase table and Consequences. The full
  Revision 1 text is kept below in "Revision 1 record" and is superseded where Revision 2
  differs.
- **Revision 1 (2026-11-16, H3-C operator access amendment):** removed ZeroTier and made gateway
  TLS required. Its text is kept in the Revision 1 record.
- Previous title (Revision 1): "MetaTrader 5 under Wine for DEMO accounts, on a dedicated
  on-premises VM".
- Date: 2026-11-16
- Supersedes on acceptance: **ADR-0004** for **DEMO** accounts only. ADR-0004 stays in force for
  any REAL account (native Windows plus a new ADR).
- Amends on acceptance: **D-34** (D-57 Rev. 2), **D-08** (D-58 Rev. 2) and **ADR-0014** (through
  ADR-0017 Revision 2).
- Builds on: ADR-0010 and ADR-0012 (their H3-B amendment drafts), ADR-0017 Revision 2 (Proposed).
- Details:
  - `docs/phase-3/H2_MT5_WINE_DESIGN.md`: component choices, image contents, supervisor, update
    strategy, the 13 PoC criteria (§9);
  - `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` §8: D-56/D-57/D-58 Revision 2 and the traceability
    matrix.
- **Not authorized by this revision:** any code, image, Compose, script, installation, PoC run,
  broker connection, credential, deployment or lock change. Each needs a separate operator
  approval.

## Revision 2 (proposed)

### Context

- The official `MetaTrader5` Python package is a Windows-only wheel that talks to a running
  `terminal64.exe` over local IPC (`services/mt5-gateway/pyproject.toml`). Under Wine, therefore:
  - the terminal and a Windows CPython must share one Wine prefix and one `wineserver`;
  - the existing gateway (`maq-gateway`) runs inside that Windows Python (H2_MT5_WINE_DESIGN §1,
    variant B1).
- The operator's decision (INFRA-02/INFRA-03) is one Hyper-V host and one Ubuntu VM running
  every TECHI service, MT5 through Wine included:
  - containerized Wine is primary;
  - host-managed Wine is a contingency only after technical evidence;
  - a native-Windows path is **not pursued before evidence-based Wine trials**.
- Consequence for isolation: **no hypervisor boundary** separates the Windows binaries from the
  database, the KEK or the credential store. Every control below works inside one kernel
  (namespaces, cgroups, seccomp, AppArmor, UIDs).
- Evidence state (2026-11-16):
  - no Wine, MT5, image or supervisor exists for this design;
  - Wine compatibility with MT5 on this platform is **unverified**;
  - community reports say that Wine 11 can trigger MT5's debugger check during installation;
  - the Wine version must therefore be pinned and tested, never taken as "latest".

### Options

1. **Windows gateway (D-34).** It is implemented and documented, but not pursued now (operator
   decision). It stays available as the record of the Windows path.
2. **MT5/Wine container in the application VM** (H2 Approach B). **Chosen.**
3. Dedicated mt5 VM. This was the Revision 1 choice. **It is not available** under the single-VM
   constraint.
4. Host-managed Wine (systemd units, H2 Approach A). **Contingency** (Decision 2).
5. RPyC bridge (`mt5linux`). Rejected: remote object access and an extra dependency.

### Decision (proposed)

1. **Service `mt5`.** The image is `techi-mt5`, digest-pinned, built and scanned in CI. It does
   not exist yet.
   - Process tree: `tini` (PID 1) → supervisor → Xvfb (`-nolisten tcp`) →
     `wine terminal64.exe /portable` → Windows-CPython `maq-gateway`.
   - Identity and confinement:
     - UID/GID **10003**;
     - `read_only` root and tmpfs `/tmp`;
     - `cap_drop: [ALL]` and `no-new-privileges`;
     - Docker's default seccomp and AppArmor profiles;
     - no privileged mode, Docker socket, host network or devices;
     - the Wine `Z:` drive mapping removed.
   - Limits:
     - `mem_limit` = `memswap_limit` (initially 2048m);
     - `cpus` 2.0 and `pids_limit` 512;
     - `oom_score_adj` +300, so MT5 is reclaimed before PostgreSQL.

     These are starting values that the PoC replaces with measurements.
   - Installation: the terminal is installed into the prefix volume by an operator-run one-shot,
     never into the image. The installer's SHA-256 and the terminal build are recorded.
   - Exceptions: a capability, seccomp or AppArmor exception found necessary is documented with
     the exact syscall or permission and needs a separate decision. Docker's default seccomp
     profile blocks `modify_ldt`. That is expected not to matter for a 64-bit terminal, but it is
     **unverified**. `seccomp=unconfined` is never accepted.
2. **Contingency: host-managed Wine.**
   - It runs as a dedicated host user 10003 under systemd sandboxing: `ProtectSystem=strict`,
     `ProtectHome`, `PrivateTmp`, `NoNewPrivileges`, `RestrictAddressFamilies`,
     `IPAddressDeny=any` with explicit allows, and `SystemCallFilter`.
   - It is used only if the container fails a **technical** criterion. A failure of the image
     vulnerability gate alone does not justify it: the same libraries would then run unscanned
     on the host, and the gate question goes back to the operator.
3. **Technical PoC gate (DEMO only, same VM).** The 13 criteria of H2_MT5_WINE_DESIGN §9 and the
   tests in Appendix A must pass before this ADR can be accepted. PoC conditions:
   - the VM is **pre-production**: no real PostgreSQL data, and no operator credentials in use;
   - a **fresh** MetaQuotes-Demo account is used only for the PoC;
   - a Hyper-V checkpoint is taken before the first install. After the report the operator
     either reverts the VM or rebuilds the prefix. A checkpoint is not a backup;
   - broker writes are refused three times over:
     1. `BROKER_WRITES_LOCKED = True`;
     2. no `--execution-policy` is configured (`no_execution_policy`);
     3. the gateway kill-switch file is present (423);
   - the pass conditions include **zero** open orders and **zero** historical orders on the PoC
     account for the whole PoC;
   - **no broker order is submitted** during infrastructure testing.
4. **DEMO only, never REAL.** A REAL account under Wine is excluded. REAL stays under ADR-0004 and
   needs a new ADR; live trading is out of scope.
5. **Gateway link.**
   - Internal network: Docker `mt5link` (`internal: true`, fixed private subnet from the site
     record, never in Git), with exactly two members, `api` and `mt5`.
   - Bind: the gateway binds to its fixed `mt5link` address only. The bind policy refuses
     `0.0.0.0` (`services/mt5-gateway/src/maq_mt5_gateway/cli.py`, `bind_problem`).
   - Egress: `mt5` also joins `mt5egress` (outbound only). The operator filters that network to
     the broker trade servers and DNS, plus the MetaQuotes update hosts during the update window.
     TECHI tests the filtering but does not configure it.
   - **TLS is required**, with a certificate from the internal CA. The api pins it with
     `MAQ_GATEWAY_CA_BUNDLE` and calls `https://mt5:8765`. The api already refuses plain `http://`
     to a hostname (`packages/maq-api/src/maq_api/services/endpoint.py`).
   - Bearer token: **two file copies with the same value**, one owned by 10001 for the api and one
     owned by 10003 for `mt5`. Never an environment variable. This needs the gateway `*_FILE`
     support (H2-F09, a code change).
   - `/health` is unauthenticated liveness only and carries no account data.
6. **Writes stay locked.** Nothing here changes `BROKER_WRITES_LOCKED = True`,
   `MANUAL_DEMO_WRITES_ENABLED = False` or `AUTO_DEMO_WRITES_ENABLED = False`. Before any mode
   lock is lifted, **H3D-8** (the order origin is trusted, not proven; per-origin gateway
   credentials) must be remediated (`docs/phase-3/H3_D_REVIEW.md` §8.4).
7. **Crash and restart recovery.**
   - Supervisor: it waits on Xvfb, the terminal and the gateway. If one of them exits, it stops
     the others (`wineserver -k`) and exits with that child's status.
   - Restart policy: Compose uses `restart: on-failure:5`. After a normal reboot the host service
     `techi-mt5-autostart` starts the terminals (2026-12-18, `deploy/runbooks/host-reboot.md`).
     - exit 2 (configuration) stops after 5 tries;
     - exit 3 (non-DEMO account) never restarts: a sentinel file is written and an alert raised.
   - Stuck terminal: a host check `mt5_link` (to implement) restarts `mt5` at most once per 15 min
     when the account has been disconnected for more than 3 min during market hours.
   - What the api shows: `unreachable` or `stale`, never zero values. Reconciliation runs before
     any new order (`OrderManager`, H3-D).
8. **Updates.**
   - Terminal updates happen in an operator window (a weekend), with an encrypted prefix snapshot
     taken before and a read-only contract check after. Rollback is a snapshot restore.
   - The Wine version is pinned in the image and changes only through a rebuild and the CI gate.
9. **Credentials:** handled under D-58 Rev. 2 (DEMO only, file secrets, no saved password).
   Co-location with the KEK is an explicit, accepted risk.

### PoC phase and persistent phase (same VM)

| | PoC phase | Persistent phase (only after acceptance) |
|---|---|---|
| Account | a fresh MetaQuotes-Demo account, used for the PoC only | allowlisted DEMO account(s) only (D-58 Rev. 2) |
| VM state | pre-production; Hyper-V checkpoint before the first install | production data present |
| Writes | refused three times (Decision 3) | refused until the ADR-0010 Amendment 1 is accepted, H3D-8 is remediated **and** a separate approval is given |
| Prefix | reverted or rebuilt after the report | an LV-backed volume; age-sealed snapshots (ADR-0017 Rev. 2 §8) |
| Output | a PoC report with exact versions, measurements and GO/NO-GO | — |
| Approval | operator approval of the PoC (licence review, fresh account, Wine version strategy) | acceptance of this ADR **after** a passed PoC |

### Consequences

- Positive:
  - no second VM;
  - the MT5 link never leaves the VM;
  - the image is reproducible, scanned and rolled back by digest, like every other image.
- Negative:
  - **Shared kernel.** A Wine or terminal compromise followed by a container escape reaches the
    KEK, the database and every secret in the VM. This is accepted as a residual risk, not
    removed.
  - Shared memory, CPU, I/O, network stack, Docker daemon and patch/reboot window with the api
    and PostgreSQL.
  - VM-level backups (Hyper-V checkpoints/exports) contain the KEK, the DEMO credential and the
    database together.
  - Wine is community-supported, not vendor-supported.
  - Terminal updates can force maintenance windows.
- New dependencies under D-06, each needing version, advisory and 7-day review before the image is
  built:
  - WineHQ (a pinned version);
  - the `techi-mt5` base image (a report-only Grype scan first; a Debian 13 base may carry
    libxml2 Critical findings);
  - a Windows CPython distribution (hash-verified);
  - Xvfb and tini.
- Code and configuration changes needed later (**not authorized here**):
  - gateway `*_FILE` secrets (H2-F09);
  - a `co_located` deployment topology value (`maq_api.services.runtime`, `settings.py`);
  - the `techi-mt5` image and supervisor;
  - the `mt5_link` health check;
  - `compose.onprem.yaml` with an opt-in `mt5` profile;
  - a CI image build plus Grype job;
  - on-prem compose tests.
- The ADR index lists this ADR as **📝 Proposed**. The status changes only when the operator
  decides.

### Appendix A: DEMO technical validation plan (no broker order submission)

Preconditions (each needs operator approval):
- the licence and broker terms are reviewed (criterion 9);
- the D-06 reviews are done (Wine version, base image, Windows CPython, Xvfb, tini);
- the base image has a report-only Grype scan;
- the `techi-mt5` image and supervisor are built;
- gateway `*_FILE` support is in place;
- the fresh DEMO account exists;
- the Hyper-V checkpoint is taken.

| Step | Test | Pass condition | H2 §9 |
|---|---|---|---|
| V0 | platform smoke: the kernel, Docker and Compose render the overlays (`!reset`/`!override`) | `docker compose config` OK | — |
| V1 | install through the one-shot, with `/portable` and the password **not** saved | installer SHA-256 and build recorded; the password does not appear in the prefix | — |
| V2 | cold start to first tick | ≤ 5 min, with no GUI step | 1 |
| V3 | `docker restart` ×10 and one VM reboot | reconnects through `initialize()` every time | 3 |
| V4 | `docker network disconnect` of `mt5egress` for 2, 10 and 30 min, then reconnect (Docker level, not a firewall change) | `account_connected` recovers; the api shows `unreachable`/`stale`, never zeros | 2 |
| V5 | read routes only: `/health`, `/status`, `/symbols`, ticks, bars, account (DEMO), positions | `services/mt5-gateway/tests` read routes pass | 7 |
| V6 | parity with the Windows reference gateway | bar values identical; times ≤ 1 s | 5 |
| V7 | (optional, separate approval) a refused request to a write route | 403/423 before any terminal read; zero orders and zero historical orders | locks |
| V8 | 72 h run: RSS and CPU per process, PSI, prefix growth, network bytes | ≥ 99 % successful polls; steady memory ≤ 1.5 GB | 2, 6 |
| V9 | kill `terminal64.exe`, kill `wineserver`, OOM under a lowered test limit, a VM hard power-off before any real data | the supervisor recovers; PostgreSQL and the prefix are intact | 12 |
| V10 | `cap_drop ALL`, `no-new-privileges`, default seccomp/AppArmor, read-only root, `Z:` removed | works; any refused syscall is recorded exactly | 10, 11 |
| V11 | listener scan from the host and from a third container | only the `mt5link` address on port 8765 | 8 |
| V12 | egress from `mt5` (operator's filter) | only the broker and DNS are reachable (plus MetaQuotes in the window) | 13 |
| V13 | a terminal auto-update is held, or detected and rolled back from the snapshot | — | 4 |
| V14 | exit codes 2/3 | tested with the **fake terminal in CI** (no REAL account is ever used) | 12 |
| W1 | the Wine version matrix: a pinned 10.x and a pinned 11.x | the installer and terminal run; the result per version is recorded | — |

### Appendix B: containerized vs host-managed Wine (summary)

| Criterion | Container (primary) | Host-managed (contingency) |
|---|---|---|
| Kernel boundary | shares the VM kernel | shares the VM kernel |
| Filesystem view | the image plus the prefix volume | the VM root through `Z:`, unless sandboxed |
| Network | its own netns; internal `mt5link`; reached by name | a host interface; reachable from every container on the bridge used |
| Syscall policy | Docker default seccomp (`modify_ldt` blocked) | `SystemCallFilter=` (optional) |
| Wine packages | for the image's distro | for Ubuntu 26.04; availability and version unverified |
| Image gate | scanned (it may fail) | **not scanned**: a governance gap |
| Rollback | the previous digest | re-provisioning host packages |
| CI | build, scan and compose tests | none |

## Revision 1 record (kept for traceability; superseded by Revision 2 where they differ)

The text below is the Revision 1 draft as proposed on 2026-11-16 (status Proposed, never
accepted). It is unchanged, except that its title line is the "previous title" above and its
headings are one level lower.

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

### Context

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

### Options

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

### Decision (proposed)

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

### Disposable testing vs persistent deployment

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

### Consequences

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
