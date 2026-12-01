# MT-4: second MT5 terminal (`ea-scalping`), architecture and operator decisions

Status: 2026-12-01, **prepared, not installed**. Nothing in this document is deployed, and no file in it is wired into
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
| Resources | 2.0 CPU, 3072 MiB, no swap, 512 pids | **1.5 CPU, 2560 MiB, no swap, 384 pids**, `oom_score_adj` 400 (killed before primary). Final values follow D-2. |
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
    mem_limit: 2560m
    memswap_limit: 2560m
    cpus: 1.5
    pids_limit: 384
    oom_score_adj: 400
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

## 3. Code still needed before installation (MT-5; development)

1. **A gateway client per terminal in the api.** Today it reads one `MAQ_GATEWAY_URL`. Add a per-terminal client map
   keyed by `terminal_id`, each with its own token files and CA. Nothing falls back to `primary`.
2. **A monitor per terminal.** It writes `account_position_snapshots` and `execution_deals` through
   `execution_ledger` (identity verified, live binding, no cross-account writes).
3. **Seed `ea-scalping`.** A reviewed data step inserts the `trading_terminals` row with `installed = false`. It
   becomes `installed = true` only after the install has been verified, and the binding comes after that.
4. **Bind EA assignments to the terminal.** `ea_assignments.terminal_id`, `account_id` and `magic` are set from
   the assignment flow. The unique live magic index already exists.
5. **Per-terminal kill-switch file and lock view** (D-3).
6. **Tests:** two simulated gateways, cross-terminal refusal and identity mismatch.

## 4. Remaining operator decisions

| # | Decision | Options / recommendation | Blocks |
|---|---|---|---|
| D-1 | **A separate DEMO account for `ea-scalping`** (A0 M-09, OD-22) | A new IC Markets DEMO account on an allowlisted server (recommended), or a second broker's DEMO | binding, install |
| D-2 | **Host capacity** | Measure the techi-bot headroom (CPU, RAM, disk for `lv_mt5_ea` of about 6 GiB). Accept the draft limits, or move the terminal to a second VM. | install |
| D-3 | **Per-terminal lock semantics** | Recommended: the global locks stay master, plus a per-terminal kill-switch file that can only tighten. A per-terminal unlock is never possible. | MT-5 |
| D-4 | **Account risk values** (`account_risk_limits`; the table exists, `enforced = false` by construction) | Values for per-trade risk, aggregate open risk, account drawdown and portfolio exposure (lots, positions) per account. Enforcement is a separate later decision. The AI Quant settings stay unchanged: PAPER 1 %; the EA default is 0.25 % with a 1 % maximum. | risk view values |
| D-5 | **Production migration 0021** | Deploy 0021 on its own release after review. Keep the empty rollback window first: no bindings, deals or snapshots until it has been observed. | MT-2 writers in prod |
| D-6 | **ADR for multi-terminal execution** | Record one gateway per terminal, explicit routing, fail closed, no implicit fallback, REAL prohibited | release |
| D-7 | **Approval to install the second terminal** | After D-1, D-2, D-5 and MT-5: create the volume and secrets, run `mt5-ea-install`, verify, then flip `installed` | install |
| D-8 | **Broker / account choice for later strategies** | Per-strategy account allocation; one active account per terminal | MT-6+ |
| — | REAL | Remains **prohibited**. Not a pending decision: structurally representable, activation and execution refused. | — |
