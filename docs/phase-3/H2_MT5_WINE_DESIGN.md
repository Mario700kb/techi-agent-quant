# R5-H2-B — MetaTrader 5 on Linux through Wine: Design

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** ADR-0016 Revision 2 **reinstates
> Approach B** (an `mt5` container in the application VM) for the single Hyper-V VM, so the
> 2026-11-16 note below that calls Approach B superseded by a dedicated mt5 VM is itself
> superseded. The PoC runs in the same VM while it is pre-production (not on a disposable Linode
> or VM). Gateway TLS stays **required**. Host-managed Wine (Approach A) is the contingency after
> technical evidence. No PoC has been run. ADR-0016 and ADR-0017 Revision 2 are **Proposed**
> drafts; nothing is accepted, installed or deployed. The original text below is unchanged.

> **Historical record. Superseded in part (2026-11-16).**
> - The recommended Approach B (an `mt5` container in the application VM) is superseded by
>   **ADR-0016 (Proposed)**: a dedicated, persistent mt5 VM on the on-premises Proxmox host.
> - The "disposable Linode" PoC location is an open decision (OD-H3-6).
> - Gateway TLS changes from optional to **required** (ADR-0016 Revision 1), and ZeroTier is
>   not used (ADR-0017 Revision 1).
>
> Still valid: the component choices, the image contents, process supervision, the update
> strategy and the 13 PoC acceptance criteria (§9). The original text below is unchanged.

- **Phase:** R5-H2 (design only). Nothing was installed. No Wine, MT5 or Xvfb on Linode or
  anywhere else.
- **Date:** 2026-11-16 · **Baseline:** `73e8125` (local, unpushed)
- **Governance status:** the existing decisions say that Wine is **not** a production target:
  D-34 (Windows gateway preferred, Wine PoC experimental), ADR-0004, and MT5_CLOUD_OPTIONS
  §3 ("never on the production VM"). This document designs the Linux target the operator asked
  for **and** keeps that gate. Nothing here runs on the production VM until the PoC in §9
  passes on a disposable VM and a new ADR supersedes D-34 / ADR-0004 (finding H2-F10).

Evidence labels as in H2_ARCHITECTURE_AUDIT: **Verified** (repository), **Documented**
(vendor or repository document), **Unverified** (needs the PoC).

---

## 1. What has to run, and how the pieces talk

The `MetaTrader5` Python package is a **Windows-only** wheel (`MetaTrader5>=5.0.5509;
sys_platform == 'win32'`, `services/mt5-gateway/pyproject.toml`). It talks to a running
`terminal64.exe` through local Windows IPC. It is not a network API. Under Wine, therefore:

- the terminal and a **Windows** CPython must run in the **same Wine prefix** under the same
  `wineserver` (Documented in MT5_CLOUD_OPTIONS §3; Unverified for the versions chosen here);
- the existing gateway (`maq-gateway`, FastAPI + uvicorn) runs **inside that Windows Python**
  (variant **B1**, the variant MT5_CLOUD_OPTIONS §3.1 prefers). The HTTP contract, tests and
  `Mt5GatewayBroker` client are reused unchanged;
- Wine maps Winsock onto Linux sockets, so the gateway's listener is an ordinary TCP socket in
  the Linux network namespace (Unverified, to be proved by PoC criterion 8).

The RPyC bridge (`mt5linux`, variant B2) is **rejected** for this design. It exposes remote
Python object access, adds a third-party dependency, and needs a new Linux-side adapter.
B1 needs none of these.

```
 ┌──────────────── mt5 service boundary ────────────────────────────┐
 │  tini (PID 1) → techi-mt5-supervisor (POSIX sh)                   │
 │    ├─ Xvfb :99  (no listener: -nolisten tcp, unix socket only)    │
 │    ├─ wine terminal64.exe /portable   (Wine prefix on a volume)   │
 │    └─ wine python.exe -m maq_mt5_gateway.cli                      │
 │         --host <mt5link IP> --port 8765                           │
 │         MetaTrader5 pkg ── local IPC ── terminal                  │
 └───────────────▲───────────────────────────────┬──────────────────┘
                 │ HTTP + bearer (mt5link,        │ TCP 443/broker ports
                 │ internal Docker network)       │ (mt5egress, filtered)
             ┌───┴───┐                            ▼
             │  api  │                     broker DEMO trade server
             └───────┘
```

## 2. Component choices

| Item | Choice | Reason / status |
|---|---|---|
| Wine | **WineHQ stable branch** from WineHQ's signed apt repository, pinned to an exact package version. The distribution's `wine` package is not used | MetaQuotes' own Linux instructions use WineHQ packages (Documented). The exact version is chosen in the PoC and recorded under the D-06 rules (version, advisories, 7-day age). **Unverified** which stable release passes the PoC |
| Architecture | 64-bit prefix (`WINEARCH=win64`), terminal64 only | MT5 is 64-bit; no 32-bit terminal |
| Base image | `debian:trixie-slim` by digest (the same Debian 13 family as the api base, D-49) | One distro family to patch and scan. Grype `--fail-on critical` applies, as for every image |
| Display | **Xvfb** (`xvfb` package), `-nolisten tcp`, a unix socket in a private tmpfs | The terminal is a GUI program; no window manager is needed (Documented, MT5_CLOUD_OPTIONS §3) |
| Windows Python | CPython **3.13** (matches `.python-version`) Windows amd64 embeddable distribution, verified by SHA-256 against python.org's published hash | **Unverified** that the MetaTrader5 wheel, `pydantic-core`, `uvicorn` and their `win_amd64` wheels run under Wine (MT5_CLOUD_OPTIONS §3 table). Fallback: 3.11 |
| Python deps in the prefix | `uv export --frozen` with hashes for the **win32** platform, installed with `pip --require-hashes --no-deps` | Same lockfile, same hashes as Windows; no unpinned resolution at build time |
| `MetaTrader5` package | the version in `uv.lock` (≥ 5.0.5509) | The pin is the lock; an upgrade follows D-06 |
| Terminal mode | `terminal64.exe /portable` | Data, logs and config stay in the installation directory inside the prefix, so the whole state is one directory tree (Documented MT5 CLI switch; **Unverified** under the chosen Wine) |
| PID 1 | `tini` | Signals and zombie reaping; the api container already uses `init: true` |

### 2.1 What goes into the image and what does not

| In the image (reproducible, scanned, digest-pinned) | **Not** in the image |
|---|---|
| Debian base, WineHQ packages, Xvfb, tini, fonts the terminal needs | the **MT5 terminal** (MetaQuotes licence terms for redistribution are **not verified**, MT5_CLOUD_OPTIONS §3; the terminal also self-updates) |
| Windows CPython (hash-verified) and the locked wheels | broker credentials, the gateway token |
| the `maq-mt5-gateway` source at the release commit | the Wine prefix with the terminal's profile (a volume, §4) |
| the supervisor script | any VNC server (debug image only, §7) |

The terminal is installed **once into the prefix volume** by an operator-run one-shot
(`mt5-install` profile) from MetaQuotes' official installer. The installer's SHA-256 and the
resulting **terminal build number** (`terminal_info().build`, read through the gateway's
`/status → terminal`) are recorded in the deployment log. This step is reproducible in
procedure, not byte for byte, because MetaQuotes serves the current build. §5 covers updates.

## 3. Dedicated non-root user and isolation

| Control | Value |
|---|---|
| UID/GID | **10003:10003** `techi-mt5` (api is 10001, Caddy 10002, PostgreSQL 70 under Alpine) |
| Home / prefix | `WINEPREFIX=/var/lib/techi-mt5/prefix` (volume `mt5_prefix`, owner 10003, mode 0700) |
| Root filesystem | `read_only: true`; writable: the prefix volume, `tmpfs` `/tmp` (Xvfb socket, Wine temp) |
| Capabilities | `cap_drop: [ALL]`, no `cap_add`. Wine needs no capability (Unverified: PoC criterion) |
| `no-new-privileges` | yes |
| seccomp | Docker default profile. **Unverified** that Wine needs nothing outside it; if it does, the PoC documents the exact syscall and an ADR decides. `seccomp=unconfined` is never accepted |
| `privileged`, Docker socket, host network, `/dev` devices | none |
| Limits | `mem_limit: 2048m`, `memswap_limit: 2048m`, `cpus: 1.5`, `pids_limit: 512` (Wine starts many threads; the value is measured in the PoC) |
| Prefix isolation | one prefix per terminal; no shared `drive_c`; `Z:` drive mapping (Wine maps `/` to `Z:` by default) **removed** in the prefix (`winecfg` drive config), so Windows code cannot browse the container root. **Unverified**: the terminal and Python must not need `Z:` |

## 4. State, credentials and persistence

| State | Location | Backed up? | Secret? |
|---|---|---|---|
| Terminal installation, history bases, logs, `config/` | `mt5_prefix` volume (`/portable`) | Yes: **prefix snapshot** (tar, age-encrypted like the DB backups, D-38) before every terminal update and weekly | **Yes** if the terminal saves the password, so it is treated as a secret-bearing volume |
| Broker DEMO login, server | file secret `techi_mt5_login` (non-secret, but kept with the account allowlist) | in the deployment record | No (masked in logs, `app.py:116-120`) |
| Broker DEMO password | file secret `techi_mt5_password`, mounted only into `mt5`, owner 10003, 0400 | No: re-issued from the broker if lost | **Yes** |
| Gateway bearer token | file secret `techi_gateway_token`, mounted into `mt5` and `api` only | No: regenerable | **Yes** |

**Session persistence:** the gateway passes `login/password/server` to
`MetaTrader5.initialize()` on every start (`mt5.py:207-212`). Re-login after a restart does
not depend on the terminal's "save password". The design therefore sets the terminal **not** to
save the password, which keeps the prefix free of the credential. Whether `initialize()`
login without a saved password survives a terminal restart under Wine is **Unverified** (PoC
criterion 3).

**Code changes this needs (WS-4, not done):** `cli.py` reads `MAQ_GATEWAY_TOKEN_FILE` and
`MAQ_MT5_PASSWORD_FILE`, in the `maq_api.secret_files` style (a bad file fails closed, with no
env fallback when `--require-secret-files` is set), which closes H2-F09.

**D-08 consequence:** the DEMO credential is on the cloud VM. This needs an explicit operator
acceptance in the superseding ADR, limited to **DEMO** accounts on the allowlist
(H2_DEMO_TRADING_DESIGN §4). A REAL credential is never placed on the VM.

## 5. MT5 installation and update strategy

MT5 updates itself through LiveUpdate, and the trade server can require a minimum build. A
pinned, never-updated terminal is not a stable state. The strategy is **controlled updates**:

1. **Detect:** the gateway's `/status → terminal.build` is recorded every poll. A change of
   build raises `mt5_build_changed` (warning) and is written to the audit log.
2. **Window:** updates are expected only in an operator-chosen weekend window, when FX
   markets are closed. Outside it, egress to MetaQuotes' update hosts is **not** opened
   separately. Whether blocking update hosts while allowing the trade server is possible
   without breaking login is **Unverified** (PoC criterion 4). If it is not possible, an
   update applies at the terminal's own pace, and the detection in step 1 plus the post-update
   check are the control.
3. **Before an update:** stop the gateway, take an encrypted prefix snapshot, record the
   build.
4. **After an update:** run the read-only contract check (`services/mt5-gateway/tests` against
   the live DEMO gateway, read routes only) and compare one hour of M1 bars against the
   previous snapshot's export. On failure, **roll back**: restore the prefix snapshot (the
   terminal may then demand the update again, and the account goes `unreachable` until it is
   resolved).
5. **Wine updates** are image rebuilds: a new digest goes through CI (Grype, contract tests
   under the fake terminal), and Wine is never upgraded in a running container.

## 6. Process supervision, restart and reboot recovery

`techi-mt5-supervisor` (POSIX `sh`, like `docker/backup/*.sh`) starts the processes in order
and waits for each:

1. `Xvfb :99 -nolisten tcp -screen 0 1280x800x24`; wait for the socket.
2. `wine terminal64.exe /portable`; wait until the process exists (bounded, 120 s).
3. the gateway (Windows Python); it calls `initialize()`, which waits for the terminal
   (`timeout_ms=30_000`, `mt5.py:154`).
4. Then it **waits on all three**. If any exits, the supervisor stops the other two
   (`wineserver -k`) and exits with that child's status.

| Exit | Meaning | Policy |
|---|---|---|
| 0 | clean stop (`docker stop`) | not restarted |
| 1 | cannot connect to MT5 (`cli.py:189-191`) | restart with back-off |
| 2 | configuration error (token, bind, TLS args; `cli.py:115-125`) | **no restart loop**: `restart: on-failure:5`, then an alert |
| 3 | **non-DEMO account** (`cli.py:157-165`) | **must stay down**: the supervisor maps 3 to a sentinel file plus `exit 3`. A host check (`techi-healthcheck`) alerts, and the operator must clear the sentinel |
| other | crash | restart with back-off |

Compose: `restart: on-failure:5`. Because `unless-stopped` would loop on exit 2/3, a Docker
restart policy alone is not enough for "alive but stuck". `deploy/systemd/techi-healthcheck.timer`
(template, exists) gets a new check, `mt5_link`: if the gateway reports
`account_connected: false` or the last successful terminal poll is older than 3 min during
market hours, it records the event and restarts the `mt5` service once per 15 min at most.

**VM reboot:** Docker is enabled, and `techi.service` starts the Compose project after Docker
(`deploy/systemd/techi.service`). `mt5` starts after `api` is healthy (it does not need the
api). The terminal reconnects using `initialize()` credentials (§4). PoC criterion 3 must
show that ten `docker restart` and one VM reboot need no GUI step.

## 7. Health checks, logging, debugging

- **Container healthcheck:** `GET http://<own IP>:8765/health` (unauthenticated, liveness only).
  H2-F12 accepts this on an internal network. The response must stay free of account data.
- **Readiness (api side):** the existing `services.market` link states (`connected`, `stale`,
  `rejected`, `unreachable`) are reused unchanged.
- **Logs:** Wine debug output is off (`WINEDEBUG=-all`). The gateway logs to stdout, without
  an access log (`cli.py:179`). Terminal logs stay in the prefix (`/portable` → `logs/`), are
  rotated by the supervisor (keep 14 days), and are **never** shipped elsewhere unredacted,
  because they contain the login number. Docker `json-file` limits match the other services.
- **Debugging:** no VNC in the production image. A separate `techi-mt5:debug` image adds
  `x11vnc` bound to the container loopback, reached only with `docker exec` plus an SSH
  tunnel, and used only by the operator. It is never left running.

## 8. Implementation approaches compared

### Approach A — MT5/Wine and the gateway as host services on the same VM

systemd units on the host (`techi-xvfb.service`, `techi-mt5.service`) under a host user
`techi-mt5`, with the prefix in `/var/lib/techi-mt5`. Sandboxing uses systemd
(`ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `NoNewPrivileges`,
`RestrictAddressFamilies=AF_UNIX AF_INET`, `IPAddressDeny=any` plus `IPAddressAllow=` for the
broker and the bridge).

### Approach B — MT5/Wine in a dedicated container (service boundary)

A new Compose service `mt5` (image `techi-mt5`, §2) with networks:
- `mt5link` (`internal: true`): only `api` and `mt5`;
- `mt5egress`: outbound only, filtered on the host in `DOCKER-USER` to the broker's trade
  server addresses and DNS (the same mechanism as `deploy/host/docker-user-metadata.rules`).

`api` joins `mt5link`. No port is published.

### Comparison

| Criterion | A: host services | B: dedicated container |
|---|---|---|
| **Security: attack surface** | Wine runs Windows binaries **on the host**, as a host user. A Wine or terminal compromise lands on the host filesystem; systemd sandboxing helps, but it is a second sandboxing model next to Docker's | Wine is confined by the same controls as every other service (read-only root, no caps, seccomp, cgroup limits, own network namespace) |
| **Security: network** | The api container must reach a host loopback service, so the gateway binds to the Docker bridge address or the api uses host networking. Both widen exposure | `mt5link` is internal and has two members; the gateway's bind policy (`cli.py:35-57`) already accepts the container address |
| **Security: egress control** | `IPAddressAllow` per unit (good) | `DOCKER-USER` filter for the `mt5egress` bridge (the pattern already exists in `deploy/host/`) |
| **Operational complexity** | New host packages (WineHQ repo, Xvfb), host user, units, logrotate; host upgrades can break Wine | One more image and service; host stays "Docker + ZeroTier + NPM" |
| **Reproducibility** | Host state drifts (apt upgrades, manual fixes) | Image by digest, built and scanned in CI; prefix in one volume |
| **Recoverability** | Rebuild = re-provision host packages; prefix restore | `docker compose up` with the same digest + prefix snapshot restore; rollback = previous digest (N=3, deploy/runbooks/rollback.md) |
| **Fits existing governance** | New host dependencies under D-06; not covered by `compose-rehearsal`/CI | Same pipeline as api/postgres: digest pins, Grype gate, `check_ci_policy`, compose tests (`tests/test_compose_linode.py` pattern) |
| **Resource overhead** | slightly lower (no container layer) | negligible extra (≈ tens of MB) |
| **Debuggability** | direct host access to the GUI | needs the debug image (§7) |

**Recommendation: Approach B (dedicated container).** It keeps Windows binaries off the host,
reuses every control the repository already enforces, and is the only option that CI can build,
scan and rehearse. A side benefit: with the gateway on the same VM, the MT5 link no longer
crosses ZeroTier. That removes the rogue-member risk that made gateway TLS pinning
"recommended" in D-54 (mitigation 4). The bearer token stays, and TLS on `mt5link` becomes
optional.

**What would change the recommendation:** if the PoC shows that Wine needs a capability or a
seccomp exception the operator will not accept, Approach B becomes infeasible. Then the answer
is **not** Approach A by default, but the existing D-34 path (Windows host over ZeroTier).

## 9. Proof of concept (gate before anything reaches the production VM)

The PoC keeps the existing plan (MT5_CLOUD_OPTIONS §3.1): a **disposable** Linode in the same
region, its own Cloud Firewall, a **fresh MetaQuotes-Demo account** (never the operator's main
demo), deleted afterwards. The criteria are the nine documented ones plus four from this
design:

| # | Criterion (all required) | Source |
|---|---|---|
| 1 | cold start → first tick ≤ 5 min with no GUI step after the initial install | §3.1 |
| 2 | 72 h run, ≥ 99 % successful 10 s polls during market hours | §3.1 |
| 3 | survives `docker restart` ×10 and a VM reboot without re-login | §3.1 |
| 4 | survives a terminal auto-update, or updates can be held to a window | §3.1 / §5 |
| 5 | bars and ticks match a Windows reference gateway (values identical, times ≤ 1 s) | §3.1 |
| 6 | steady memory ≤ 1.5 GB (Wine + terminal + gateway) | §3.1 |
| 7 | `services/mt5-gateway/tests` pass against it (read routes) | §3.1 |
| 8 | no listener outside `mt5link` (scan from host and from a third container) | §3.1 |
| 9 | licence / broker terms reviewed (server use, automation) | §3.1 |
| 10 | runs with `cap_drop: [ALL]`, `no-new-privileges`, default seccomp, `read_only` root | this doc §3 |
| 11 | `Z:` mapping removed and the terminal still works | §3 |
| 12 | exit 3 (non-DEMO) does not restart-loop; exit 2 stops after 5 tries | §6 |
| 13 | egress filter: only broker + DNS reachable from `mt5` (and update hosts in the window) | §8 |

Outputs: a PoC report with exact versions (Wine, terminal build, Python, MetaTrader5),
measurements and a go/no-go, followed by a **new ADR** (proposed ADR-0016 "Linux MT5
service") superseding ADR-0004 and amending D-34, D-08 and ADR-0014. Without both, the
production VM keeps D-34.

## 10. Resource usage (estimate, to be replaced by PoC measurements)

| Process | Steady RSS | Peak | CPU |
|---|---|---|---|
| Xvfb | 30–60 MB | 80 MB | ~0 |
| wineserver + Wine services | 80–150 MB | 200 MB | low |
| terminal64 (8 symbols, M1–D1 history) | 600–1,000 MB | 1.3 GB (history sync after a gap) | spikes of 1 vCPU at start/sync |
| Windows Python gateway | 120–250 MB | 300 MB | < 5 % |
| **Total** | **≈ 0.85–1.45 GB** | **≈ 1.9 GB** | — |

Disk: prefix 1.5–3 GB (terminal plus history bases, which grow with symbols and timeframes),
and 3 encrypted prefix snapshots ≈ 4–9 GB. The capacity consequences are in H2_FINAL_REVIEW §6.

## 11. Open items

| ID | Item | Owner |
|---|---|---|
| W-OD-1 | Accept or refuse a DEMO credential on the cloud VM (D-08) | operator |
| W-OD-2 | Approve the PoC on a disposable VM (cost ≈ hourly 4 GB plan for ≈ 4 days) | operator |
| W-OD-3 | Licence / broker terms (criterion 9) | operator |
| W-OD-4 | WineHQ repository and packages as a new dependency (D-06) | operator, at PoC time |
| W-OD-5 | Proposed ADR-0016 after the PoC | engineering → operator |
