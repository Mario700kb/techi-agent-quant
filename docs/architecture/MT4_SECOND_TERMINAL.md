# MT-4: second MT5 terminal (`ea-scalping`), architecture and operator decisions

> **State 2026-12-19:** the terminal is installed and connected (DEMO, read only) and migration 0021 is in production. The text below is the plan
> of 2026-12-02. Open work: [NEXT_ROADMAP_2026-12.md](../roadmap/NEXT_ROADMAP_2026-12.md), AQ #25.

Status: 2026-12-02, **prepared, not installed**; MT-5 monitoring and read-only deal history implemented (§3); decisions D-1..D-8 recorded (OD-37, ADR-0022); overlay `compose.onprem.mt5-ea-terminal.yaml` and install runbook prepared. Nothing in this document is deployed, and no file in it is wired into
`/etc/techi/compose-stack.env`. Installing the terminal is a separate operator approval (decision D-7 below).
It depends on migration 0021 (`0021_trading_terminals`). 0021 is implemented and tested on development only, and is
**not in production** (production stays at 0020).

## 1. What the second terminal is for

`ea-scalping` is a dedicated MT5 terminal for the TECHI EA scalping portfolios. The AI Quant terminal (`primary`,
container `techi-mt5-1`) keeps its account, its prefix and its behavior. The two terminals never share:
- an account;
- a magic number on a live assignment;
- a Wine prefix;
- a secret;
- a volume.

Rules enforced in code since 0021 (development):
- **One account per terminal, one terminal per account:**
  - partial unique indexes on `terminal_account_bindings`;
  - `bind_account` refuses `account_bound_elsewhere`.
- **The terminal row:**
  - a terminal with `environment = real` cannot be inserted (`trading_terminals_guard`);
  - a terminal that is not installed cannot be bound (`terminal_not_installed`). `ea-scalping` is not seeded, so it
    cannot be bound at all until a reviewed row exists.
- **Explicit routing:** `resolve_route` is fail closed. It refuses on a missing terminal, a missing binding, an
  unverified or stale identity, or an account mismatch. There is no fallback to `primary`. It is not wired to any
  execution path.
- **The global locks stay the first gate:** `BROKER_WRITES_LOCKED`, manual and automatic DEMO writes, and the REAL
  prohibition. A per-terminal lock may only tighten them (D-3).

## 2. Container architecture (draft; not a file in the stack)

| Aspect | `primary` (today) | `ea-scalping` (proposed) |
|---|---|---|
| Service, container | `mt5`, `techi-mt5-1` | `mt5-ea`, `techi-mt5-ea-1` |
| Image | `TECHI_MT5_IMAGE` (verified id) | **the same verified image id**, by digest; no new build, no pull at deploy |
| User | 10003:10003 | **10004:10004** (separate owner of its prefix and secrets) |
| Wine prefix / terminal | `TECHI_MT5_DIR` (lv_mt5, 0700) | **`TECHI_MT5_EA_DIR`**: its own logical volume (`lv_mt5_ea`, 10004:10004, 0700); never a bind of the primary prefix |
| Install | `--profile mt5-install` | `--profile mt5-ea-install`, the same installer SHA-256 check |
| Gateway identity | `gateway_id` `primary`, `https://mt5:8765` | `terminal_id` `ea-scalping`, `https://mt5-ea:8765`, own TLS certificate (SAN `DNS:mt5-ea`) signed by the same CA |
| Secrets (file only) | `techi_gateway_token_mt5`, `techi_gateway_admin_token_mt5`, `techi_mt5_password`, TLS cert and key | **`techi_gateway_token_mt5ea`**, **`techi_gateway_admin_token_mt5ea`**, **`techi_mt5ea_password`**, **`techi_mt5ea_tls_cert/_key`**, **`techi_ea_hmac_key_mt5ea`**. New random bytes, 10004 0400. The api's copies are 10001 0400. Never reuse a primary token. |
| Account | the active DEMO account (ICMarketsSC-Demo) | **a separate DEMO account** (D-1); allowlisted server only |
| Link network | `mt5link` (internal: api + mt5) | **`mt5ealink`**: internal, its own /24, api + mt5-ea only. mt5 and mt5-ea never share a network. |
| Egress | `mt5egress` (+ host egress firewall) | **`mt5eaegress`**: its own fixed /24, added to `deploy/host/techi-mt5-egress-firewall` with the same broker allowlist |
| Resources | 2.0 CPU, 2048 MiB (`TECHI_MT5_MEM_LIMIT`), no swap, 512 pids, `oom_score_adj` -300 | **1.5 CPU, 2048 MiB (`TECHI_MT5EA_MEM_LIMIT`), no swap, 384 pids**, `oom_score_adj` -200 (protected, but ended before primary). P1-09 memory budget, 2026-12-09: [deploy/runbooks/memory-limits.md](../../deploy/runbooks/memory-limits.md) (was 3072 / 2560 MiB with 300 / 400). |
| Hardening | read-only root, tmpfs /tmp, cap_drop ALL, no-new-privileges | the same |
| Restart | `on-failure:5` | `on-failure:5` |
| Backup | prefix not backed up (reinstallable); DB and state are | the same: the terminal is reinstallable, and its records live in PostgreSQL (`execution_deals`, `account_position_snapshots`) |

Draft overlay (`compose.onprem.mt5-ea-terminal.yaml`; **written only after approval D-7**):

```yaml
services:
  mt5-ea:
    image: ${TECHI_MT5_IMAGE:?verified techi-mt5 image id}   # same id as primary
    user: "10004:10004"
    read_only: true
    tmpfs: ["/tmp:rw,size=512m"]
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    mem_limit: ${TECHI_MT5EA_MEM_LIMIT:-2048m}     # P1-09 (deploy/runbooks/memory-limits.md); draft had 2560m
    memswap_limit: ${TECHI_MT5EA_MEM_LIMIT:-2048m}
    cpus: 1.5
    pids_limit: 384
    oom_score_adj: -200                              # P1-09; draft had 400
    environment:
      TECHI_MT5_GATEWAY_HOST: ${TECHI_MT5EA_GATEWAY_IP:?}
      TECHI_MT5_GATEWAY_PORT: "8765"
      TECHI_MT5_LOGIN: ${TECHI_MT5EA_LOGIN?}
      TECHI_MT5_SERVER: ${TECHI_MT5EA_SERVER?}
      TECHI_MT5_SERVER_OFFSET: auto
      MAQ_GATEWAY_TOKEN_FILE: /run/secrets/techi_gateway_token_mt5ea
      MAQ_GATEWAY_ADMIN_TOKEN_FILE: /run/secrets/techi_gateway_admin_token_mt5ea
      MAQ_MT5_PASSWORD_FILE: /run/secrets/techi_mt5ea_password
      MAQ_EA_HMAC_KEY_FILE: /run/secrets/techi_ea_hmac_key_mt5ea
      TECHI_MT5_TLS_CERT: /run/secrets/techi_mt5ea_tls_cert
      TECHI_MT5_TLS_KEY: /run/secrets/techi_mt5ea_tls_key
    volumes:
      - ${TECHI_MT5_EA_DIR:?lv_mt5_ea mount, 10004:10004 0700}:/var/lib/techi-mt5
    networks:
      mt5ealink: { ipv4_address: "${TECHI_MT5EA_GATEWAY_IP:?}" }
      mt5eaegress: {}
networks:
  mt5ealink: { internal: true, ipam: { config: [{ subnet: "${TECHI_MT5EALINK_SUBNET:?}" }] } }
  mt5eaegress: { ipam: { config: [{ subnet: "${TECHI_MT5EAEGRESS_SUBNET:?}" }] } }
```

## 3. MT-5 (development, 2026-12-01): implemented with isolated development gateways

**Done:**

| # | Item | Where |
|---|---|---|
| 1 | Per-terminal gateway configuration: primary unchanged (`MAQ_GATEWAY_*`); further terminals from `MAQ_TERMINAL_GATEWAYS_FILE` (strict; token files only; no shared URL or token; restrictions only tighten) | `maq_api.terminal_gateways` |
| 2 | One independent read-only monitor per further terminal (own client, lock, backoff); heartbeat = the last `/status` with a connected account; a missing or old heartbeat makes the terminal stale; the identity is re-confirmed after the reads; a non-DEMO account keeps nothing; primary is derived from the market monitor (no second poll) | `services.terminal_monitor` |
| 3 | Terminal-specific position and account snapshots, recorded only with a verified identity on the live binding, and only with `MAQ_TERMINAL_LEDGER_RECORDING=1` (default off) | `services.terminal_reconcile.record_all` → `execution_ledger` |
| 4 | Reconciliation and attribution: positions by magic against the terminal's own active EA assignments (unattributed = reason, never guessed); closed positions against the ledger; deal import reported unavailable (the gateway serves no deal tickets) | `services.terminal_reconcile` |
| 5 | Permissions: global locks AND terminal (kill-switch file, fail closed; restrictions). Exhaustively tested: never more than the global locks | `terminal_gateways.permissions` |
| 6 | Dashboard `/terminals`: heartbeat and gateway, permissions (global vs terminal vs effective), reconciliation and attribution | `dashboard/src/pages/Terminals.tsx` |
| 7 | Tests on two real gateway apps backed by separate simulated terminals: independent failure, account change, REAL rejection, stale heartbeat, mismatch, cross-account refusal, explicit selection | `tests/test_terminal_monitors.py` |

**Still needed before installation (MT-6):**
1. ~~A gateway deals route~~ **done in v03.7.0** (`GET /deals`, gateway image `38c2ee96`).
2. **The reviewed `ea-scalping` row** (`installed = false`), added by a data step, then set to installed after a
   verified install.
3. **EA assignment binding:** `ea_assignments.terminal_id`, `account_id` and `magic` set from the assignment flow.
4. **The terminal entry in a reviewed overlay.** Example below; it is not deployed.

```json
{"terminals": [{"terminal_id": "ea-scalping", "url": "https://mt5-ea:8765",
  "token_file": "/run/secrets/techi_gateway_token_mt5ea_api", "ca_bundle": "/run/secrets/techi_mt5_ca",
  "heartbeat_max_age_seconds": 60, "kill_switch_file": "/var/lib/techi/state/kill-ea-scalping",
  "restrictions": ["halt_new"]}]}
```

**Measured capacity, techi-bot, 2026-12-01** (read only, one sample):

| Measure | Value |
|---|---|
| CPU | 8 vCPU; load average 0.5 |
| RAM | 15.6 GB total, 13.4 GB available; swap 4 GB, unused |
| Disk | root 30 GB free of 61 GB; VG 25 GB unallocated |
| Container memory limits today | api 1.5 GB, mt5 3 GB, postgres 1 GB, proxy 128 MB = 5.6 GB |
| Usage in the sample | api 358 MB, mt5 471 MB (100 pids), postgres 293 MB |

With `ea-scalping` at 2.5 GB, the limits total 8.1 GB of 15.6 GB, and its 1.5 CPU fit. The proposed budget is
**1.5 CPU / 2.5 GB RAM / 384 pids / 6 GB volume**. It is to be confirmed by a 24-hour measurement after the install
(D-2).

## 4. Remaining operator decisions

| # | Decision | Options / recommendation | Blocks |
|---|---|---|---|
| D-1 | **A separate DEMO account for `ea-scalping`** (A0 M-09, OD-22) | **COMPLETED 2026-12-02**: dedicated IC Markets MT5 DEMO, Raw Spread, USD, 1:500, 10 000 USD. Not connected. Credentials only as host file secrets; the investor (read-only) password is used first ([install runbook](../../deploy/runbooks/ea-scalping-terminal-install.md)). | — |
| D-2 | **Host capacity** | Measured 2026-12-01 (§3): 8 vCPU, 13.4 GB RAM available, VG 25 GB free. The proposed 1.5 CPU / 2.5 GB fits (limits total 8.1 of 15.6 GB). Accept it, subject to a 24-hour measurement after the install. | install |
| D-3 | **Per-terminal lock semantics** | Recommended: the global locks stay master, plus a per-terminal kill-switch file that can only tighten. A per-terminal unlock is never possible. | MT-5 |
| D-4 | **Account risk values** (`account_risk_limits`; the table exists, `enforced = false` by construction) | Values for per-trade risk, aggregate open risk, account drawdown and portfolio exposure (lots, positions) per account. Enforcement is a separate later decision. The AI Quant settings stay unchanged: PAPER 1 %; the EA default is 0.25 % with a 1 % maximum. | risk view values |
| D-5 | **Production migration 0021** | Runbook: [deploy/runbooks/migration-0021.md](../../deploy/runbooks/migration-0021.md) (preflight, backup, activation, post-checks, rollback). Needs a new RC image and approval of its digest. Keep the first rollback window empty. | MT-2 writers in prod |
| D-6 | **ADR for multi-terminal execution** | Record one gateway per terminal, explicit routing, fail closed, no implicit fallback, REAL prohibited | release |
| D-7 | **Approval to install the second terminal** | After D-1, D-2, D-5 and MT-6: create the volume and secrets, run `mt5-ea-install`, verify, then flip `installed` | install |
| D-8 | **Broker / account choice for later strategies** | Per-strategy account allocation; one active account per terminal | MT-6+ |
| — | REAL | Remains **prohibited**. Not a pending decision: structurally representable, activation and execution refused. | — |
