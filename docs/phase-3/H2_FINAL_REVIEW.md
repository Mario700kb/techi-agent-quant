# R5-H2 — Final Review: Linux MT5/Wine Architecture and Demo Trading Readiness

> **Superseded in part (2026-11-16, INFRA-03 Revision 2).** The on-premises platform is one
> Hyper-V host with one Ubuntu VM (ADR-0017 Revision 2), not the Proxmox server named in the note
> below, and MT5/Wine is co-located in that VM (ADR-0016 Revision 2). ADR-0016 and ADR-0017
> Revision 2 are **Proposed** drafts; nothing is accepted, installed or deployed. The original
> text below is unchanged.

> **Historical record. Superseded in part (2026-11-16).** H1 was pushed and passed CI in
> H3-A (`H3_A_REVIEW.md`). The target moved from Linode to an **on-premises Proxmox server**
> that is reachable **from the office LAN only**: ADR-0017 Revision 1, `H3_C_ONPREM_INFRASTRUCTURE.md`.
> Superseded here:
> - the Linode deployment diagram, the NPM edge and the ZeroTier admin path (§4.1, §5);
> - the Linode 4 GB/8 GB sizing (§6; see H3-C §4);
> - the staging blockers that are specific to Linode (§10).
>
> Still valid: the findings H2-F01 … F16, the workstreams, the test strategy and the
> NO-GO for staging and production. The original text below is unchanged.

- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `73e8125` (H1, local,
  **not pushed**, not validated by CI)
- **Scope:** audit and design only. **Not done, by design:** code, commit, push, deployment,
  Linode/NPM change, broker write, unlock, automated trading, TOTP enrolment activation, real
  database change, credentials, paid AI call, security waiver.
- **Companion documents:** H2_ARCHITECTURE_AUDIT (A), H2_MT5_WINE_DESIGN (B),
  H2_DEMO_TRADING_DESIGN (C), H2_AI_DASHBOARD_DESIGN (D/E), H2_POSTGRES_ALPINE_PLAN (F).
- **Repository hygiene:** this repository is public. No IP address, host weakness or
  credential is written here. Host-specific gaps stay in the operator's notes (D-53).

## 1. Verdict

| Gate | Decision | One-line reason |
|---|---|---|
| **Controlled implementation (H3: code behind the locks, local + CI only)** | **CONDITIONAL GO** | The design is complete and every new write path can be built and tested while `BROKER_WRITES_LOCKED` and the two new mode locks stay `True`/`False`. Conditions in §10.1 |
| **Staging deployment (Linode)** | **NO-GO** | VM is 1 GB; host baseline open; PG 18.7 not pinnable before 2026-11-22; Caddy CI gate red; `age`/S3 not approved; ADR-0015 Proposed; Wine PoC not run; D-34 still says Windows gateway |
| **Production** | **NO-GO** | All staging blockers plus: no restore drill, no Wine PoC acceptance, no ADR for Linux MT5, no ADR-0010 amendment, no manual-DEMO unlock approval |

## 2. Verified existing capabilities (summary of A)

| Area | Verified at `73e8125` | Key evidence |
|---|---|---|
| Execution boundary | one boundary, code-constant lock, DEMO-only, SL/volume rules, refusal journal; five layers refuse | `packages/maq-core/src/maq_core/safety.py:46`, `:155-221`; `tests/test_execution_lockdown.py:140-459` |
| MT5 adapter + gateway | read routes, DEMO-only data (423), masked login, bind policy, deal polling, idempotent `submit` via comment, unknown-outcome raised | `packages/maq-brokers/src/maq_brokers/mt5.py`; `services/mt5-gateway/src/maq_mt5_gateway/app.py`, `cli.py` |
| Order manager | persist-before-send, idempotency, reconciliation, hash-chained log (SQLite) | `packages/maq-engine/src/maq_engine/orders.py`, `store.py` |
| Risk kernel | pure, 28 recorded checks, budget sizing with caps and invariant | `packages/maq-risk/src/maq_risk/kernel.py`, property tests |
| API security | auth on every route, 4 public routes, TOTP mandatory, CSRF/Origin, file secrets, append-only audit | `packages/maq-api/src/maq_api/permissions.py`, `security/`, migration `0004a` |
| AI analysis | operator-confirmed, paid switch off, single call per agent, no retries, provenance | `packages/maq-api/src/maq_api/services/analysis.py` |
| Dashboard | read-only monitoring, DISABLED execution badge, SSE | `dashboard/src/pages/*.tsx` |
| Linux containers | hardened compose + Linode overlay, CI rehearsals | `compose.yaml`, `compose.linode.yaml`, `tools/ci/*.sh` |

## 3. Missing components

| # | Component | Designed in |
|---|---|---|
| M1 | Linux MT5 service (Wine + Xvfb + Windows Python gateway) | B §1–8 |
| M2 | Mode-aware boundary (`MANUAL_DEMO_WRITES_ENABLED`, `AUTO_DEMO_WRITES_ENABLED`, `WriteOrigin`) | C §2 |
| M3 | DEMO account allowlist, symbol allowlist, notional exposure limit | C §4 |
| M4 | Order intents, events, execution reports, reconciliation tables (migration `0006`) | C §5 |
| M5 | Preview / order / resolve / cancel / close / modify / kill-switch routes | C §6 |
| M6 | Reconciler with operator-resolved "not found" | C §3.2 |
| M7 | Gateway: fresh account check on writes, allowlists, local kill switch, `/orders/check`, ticket map, `*_FILE` secrets | C §4, B §4 |
| M8 | DB-backed order rate limits | C §4 |
| M9 | Candle charts, indicator API, market watch spread, exposure view, order/audit views, preview-only ticket | D §3–4 |
| M10 | AI provider registry, budgets with reservation, metered cost, import-graph isolation test | E §6–9 |
| M11 | PG 18.7-alpine pin with builtin collation | F |

## 4. Architecture diagrams

### 4.1 Target deployment (one Linode VM, recommended Approach B)

```
 Internet ──443──► NPM (edge, outside the TECHI project, D-53)
                     │  ingress (internal)
                     ▼
          ┌──────────────────────────── TECHI Compose project ───────────────────────────┐
          │  api (10001)  ── backend (internal) ── postgres (70, 18.7-alpine)             │
          │   │  │  └── egress ──► AI provider APIs (disabled: paid switch 0)             │
          │   │  └── state volume (kill switch file, snapshots)                           │
          │   └── mt5link (internal) ──► mt5 (10003): tini → Xvfb + Wine terminal +       │
          │                                Windows-Python maq-gateway                     │
          │                                  └── mt5egress (DOCKER-USER filtered) ──► broker DEMO
          │  backup / restore / state-snapshot (one-shot, profile backup)                 │
          └───────────────────────────────────────────────────────────────────────────────┘
 Operator admin path: ZeroTier (D-54) → NPM → api   |   Host: SSH (operator only), systemd timers
```

### 4.2 Trust boundaries

```
[browser] ─TLS─ [NPM] ─ [api: auth, CSRF, TOTP step-up, risk kernel, intents, boundary]
                                   │ bearer token, internal network
                             [gateway: fresh DEMO check, allowlists, caps, kill switch, boundary]
                                   │ local IPC
                             [Mt5Broker adapter: find_order, order_check, boundary] ─► [broker]
AI providers ◄── [analysis service: no session, no gateway client, origin=ai always refused]
```

### 4.3 Manual DEMO order flow

See C §3 (sequence) and §3.1 (state machine). The essentials: preview (no write) → confirm with
step-up → tx1 commits the intent → **one** send → answer or `UNKNOWN` → reconcile (never
resend) → operator resolves "not found".

## 5. Security findings

From A §10, plus the review of the edge, network and secrets.

| ID | Sev. | Finding | Evidence | Resolution (workstream) |
|---|---|---|---|---|
| H2-F01 | Medium (latent) | gateway write routes lack `demo_only` | `app.py:199-200`, `:331-358` | WS-4 |
| H2-F02 | Medium (latent) | cached account kind (30 s TTL / last read) | `app.py:123-146`; `mt5.py:173`, `:299`, `:375` | WS-4: fresh `account_info()` before `order_send` |
| H2-F03 | Low (latent) | gateway guard passes no `account_kind` | `app.py:230-244` | WS-4 |
| H2-F04 | **High** (manual trading) | "not found after 60 s" becomes REJECTED "not executed" | `orders.py:418-447` | WS-5: `NOT_FOUND_PENDING_REVIEW` + operator resolution |
| H2-F05 | Medium | order audit in SQLite, outside PG backups | `store.py:80-90`; D-37 | WS-5: PG tables + triggers |
| H2-F06 | Medium | no notional exposure cap; no default DEMO symbol allowlist | `limits.py:27-60`, `:56` | WS-6 |
| H2-F07 | Medium | no order rate limit | `ratelimit.py:1-20` | WS-6 |
| H2-F08 | Medium | no dashboard kill switch; no gateway-local kill switch | `permissions.py:50-100` | WS-4/WS-6 |
| H2-F09 | Medium | gateway secrets from env (D-32) | `cli.py:33`, `:114`, `:138` | WS-4 |
| H2-F10 | **Gov. blocker** | Wine on the production VM contradicts D-34 / ADR-0004 / MT5_CLOUD_OPTIONS §3 | `DECISIONS.md:451-457`; `MT5_CLOUD_OPTIONS.md:64-67` | WS-1 + WS-3 (PoC, ADR-0016) |
| H2-F11 | Gov. | DEMO credential on the cloud VM (D-08) | `DECISIONS.md:120-126` | WS-1 (explicit acceptance) |
| H2-F12 | Low | unauthenticated gateway `/health` reveals version and lock state | `app.py:250-257` | accept on internal network |
| H2-F13 | Low | idempotency depends on the MT5 comment | `mt5.py:140-142` | WS-4: persisted ticket map + `magic` |
| H2-F14 | Info | VM is 1 GB; MT5 adds ≈ 0.9–1.5 GB | D-53; B §10 | WS-10 (resize to 8 GB) |
| H2-F15 | Info | H1 not validated by CI | `git status -sb` ahead 1 | push + green CI (approval) |
| H2-F16 | Info | the legacy executor (`execution/mt5_executor.py`) must never be packaged into the Linux MT5 image | D-41 | WS-3: image contents test |

**Edge, network and secrets review (no change made):**

| Area | State (repository evidence) | Required before exposure |
|---|---|---|
| NPM edge | runs outside the project, root processes in the container, not yet pinned; the Criticals in the scan were assessed as not applicable at runtime (D-53; IMAGE_SECURITY_R5B8 §2) | pin by digest; close the configuration items from the read-only NPM audit (kept in operator notes); proxy host only for the dashboard domain; X-Real-IP / forwarded-header trust limited as modelled in `edge-rehearsal.sh` (R5-B/R5-D) |
| HTTPS | NPM/ACME; `__Host-` session cookie, HSTS design (D-36) | TLS config review on NPM; HSTS only after the domain is final |
| ZeroTier | chosen (D-54); mitigations 1–5 required | with Approach B the MT5 link no longer uses ZeroTier, which removes mitigation 4's gateway-TLS dependency. ZeroTier remains the admin path |
| Firewall | Cloud Firewall to be applied by the operator; `DOCKER-USER` rule template exists (`deploy/host/docker-user-metadata.rules`) | add the `mt5egress` filter (broker + DNS only); keep "no published ports" for TECHI services |
| Secrets | files only (D-32), KEK host file (D-31), `*_FILE` enforced in the api | gateway `*_FILE` (H2-F09); new secrets `techi_gateway_token`, `techi_mt5_password` (10003, 0400) |
| Internal exposure | `backend` internal; `ingress` internal; api has no published port (`compose.linode.yaml`) | `mt5link` internal with two members; scan test (B §9 criterion 8) |

## 6. Resource recommendations

Estimates; T-OPS-01 and the PoC replace them with measurements.

| Component | Steady RSS | Peak | CPU | Source |
|---|---|---|---|---|
| Host (Ubuntu, sshd, journald) | 250–350 MB | 400 MB | ~0 | LINODE_DEPLOYMENT_DESIGN §3 |
| dockerd + containerd | 120–200 MB | 250 MB | ~0 | same |
| ZeroTier | 10–30 MB | — | ~0 | same |
| NPM | ≈ 105 MB (measured) | 150–200 MB | ~0 | same |
| api (incl. market monitor, analysis threads) | 250–450 MB | 800 MB | 2–10 % | same |
| postgres 18.7 | 300–500 MB | 900 MB (dump, VACUUM) | < 5 % | same |
| backup one-shot | 0 | 150 MB | 1 vCPU for seconds | same |
| AI integrations (remote APIs, in api) | included in api | +100 MB at 4 parallel calls | low | E |
| monitoring (systemd timers, healthcheck) | < 20 MB | 50 MB | ~0 | `deploy/techi_ops/monitor.py` |
| **mt5 (Wine + Xvfb + terminal + gateway)** | **0.85–1.45 GB** | **≈ 1.9 GB** | spikes to 1 vCPU at start/sync | B §10 |
| **Total without MT5** | **≈ 1.0–1.6 GB** | **≈ 2.5–2.8 GB** | | D-28 |
| **Total with MT5** | **≈ 1.9–3.1 GB** | **≈ 3.6–4.2 GB realistic; ≈ 4.5 GB if everything peaks together** | | |

| | Shared 4 GB (2 vCPU, 80 GB) | Shared 8 GB (4 vCPU, 160 GB) |
|---|---|---|
| Without MT5 (D-28 plan) | fits; ≈ 1.2 GB headroom at peak | ample |
| **With MT5** | steady fits, **peaks exceed RAM**; the configured `mem_limit` values sum to ≈ 5 GB (postgres 1024 + api 1536 + mt5 2048 + NPM + backup) > 4 GB, so limits no longer protect against OOM; one terminal history sync during a dump can OOM-kill postgres | fits: limits sum ≈ 5.1 GB plus host ≈ 0.6 GB, ≈ 2 GB left for page cache |
| CPU | the terminal's start/sync spike competes with the api on 2 shared vCPUs | adequate |
| Disk | year 1 ≈ 12–18 GB + prefix and 3 snapshots ≈ 6–12 GB = ≈ 20–30 GB: fits | ample |
| Cost / month (compute + backups add-on) | $29 | $58 |
| **Verdict** | **not acceptable with MT5 co-located** | **recommended minimum with MT5** |

**Isolation and swap:** per-service `mem_limit` and `cpus` (mt5 `2048m` / `1.5`, api `1536m` /
`1.5`, postgres `1024m` / `1.0`); `memswap_limit = mem_limit` for mt5 and postgres (no swap for
latency-sensitive processes); a 2 GB host swap file with `vm.swappiness=10` as a host safety net.
The OOM score is adjusted so that the mt5 container is killed before postgres
(`oom_score_adj: 500` for mt5).

**Expected operational limitations:** one terminal and one DEMO account per VM; terminal
updates can force a maintenance window; MT5 history must re-sync after long downtime (a CPU
and disk spike); a single VM means MT5, API and DB fail together (RTO per D-38); no
high availability.

## 7. Implementation workstreams

| WS | Content | Depends on | Needs operator approval for |
|---|---|---|---|
| **WS-0** | push H1, green CI | — | the push |
| **WS-1 Governance** | ADR-0010 amendment (mode locks, `WriteOrigin`); D-55 (PG alpine); proposed ADR-0016 (Linux MT5) superseding ADR-0004 and amending D-34/D-08/ADR-0014; ADR-0012 amendment (DEMO-only writes); ADR-0015 acceptance (B-ADR-1) | — | each ADR/decision |
| **WS-2 PostgreSQL** | the pin and file changes in F §2, §8 | WS-0; date ≥ 2026-11-22 | the pin commit |
| **WS-3 Wine PoC** | `techi-mt5` image (no terminal inside), supervisor, PoC on a **disposable** VM against a fresh demo account; 13 criteria | WS-1 (PoC approval only) | the disposable VM, cost, WineHQ dependency (D-06), licence review |
| **WS-4 Gateway hardening** | H2-F01/F02/F03/F08/F09/F13; `/orders/check`; ticket map; allowlist file | WS-0 | implementation (locks stay) |
| **WS-5 Intents & reconciliation** | migration `0006`; intent state machine; reconciler; fix H2-F04 behaviour for manual DEMO | WS-0 | implementation |
| **WS-6 API trading routes** | preview/orders/resolve/cancel/close/modify/kill-switch; `trade_demo` permission; DB rate limits; exposure check; allowlists | WS-4, WS-5 | implementation; routes refuse while locked |
| **WS-7 Dashboard** | modules D §3; ticket in **locked/preview-only** state; chart library decision | WS-6 | the chart dependency (D-06) |
| **WS-8 AI providers** | registry, budgets, import-graph test; adapters stay disabled | — | the `anthropic` dependency (3.6), budgets |
| **WS-9 Ops** | prefix snapshot (age), `mt5_link` health check, egress filter rules, runbooks | WS-3 | host changes at deployment time |
| **WS-10 Linode** | resize to Shared 8 GB, host baseline, firewall, NPM pin and configuration | operator | all of it (operator-owned, D-53) |
| **WS-11 Unlock** | lift `MANUAL_DEMO_WRITES_ENABLED` for DEMO | **all of the above + staging GO** | a separate, explicit approval, after review |

`AUTO_DEMO_WRITES_ENABLED` is not part of any workstream. Live trading is out of scope.

## 8. Test strategy

| Layer | Tests | Pass criterion |
|---|---|---|
| Lockdown (must keep passing) | `tests/test_execution_lockdown.py` without `simulated_broker_writes`; new asserts that `MANUAL_DEMO_WRITES_ENABLED` and `AUTO_DEMO_WRITES_ENABLED` are `False`; `origin=ai` refused under every lock combination | 100 % |
| Boundary unit + property | Hypothesis over (mode, origin, account kind, allowlist, SL, volume) → allowed only in the single intended combination | no counter-example in the `thorough` profile |
| Risk kernel | new `max_exposure` check, property tests (`test_risk_properties.py` style) | invariant holds |
| Gateway contract | `BrokerContract` + `test_gateway_readonly.py`; new: write routes refuse a non-DEMO / non-allowlisted / switched account with a **fresh** read | 100 % |
| Idempotency | concurrent identical `POST /trading/orders` (same key) → one intent, one gateway call; same key different body → 422 | exact |
| Fault injection | at each point of C §7 (before tx1, after tx1, during send, after the broker fill, before tx2, gateway restart, terminal disconnect) against `tests/fakes/mt5_server.py` | never two sends; never `REJECTED` without a broker answer; `UNKNOWN` settles or goes to review |
| Reconciliation | delayed history, truncated comment, comment rewritten, order in positions but not in history | correct settlement or `NOT_FOUND_PENDING_REVIEW` |
| Migrations | `test_migrations_roundtrip.py` up/down for `0006` on SQLite and PG 18.7-alpine; append-only triggers refuse UPDATE/DELETE/TRUNCATE | pass |
| API security | route classification (`trade_demo`), CSRF/Origin, step-up freshness, rate limits (429), permissions | pass |
| Dashboard | vitest for every ticket state in D §4.2, the locked rendering, the unknown-state polling, no resubmit on a network error | pass |
| AI | import-graph isolation; budget reservation refuses before the call; invalid output never fused | pass |
| Wine PoC | B §9 criteria 1–13 | all 13 |
| Containers | `compose-linux` and `edge-linux` with alpine and the mt5 service (mt5 on a fake terminal in CI); port scan; `docker inspect` has no secret | pass |
| Restore drill | dump → restore into a new DB → anchor verify; prefix snapshot restore → read contract check | pass, timed against RTO |

## 9. Rollback strategy

| Change | Rollback |
|---|---|
| Boundary / routes / UI (WS-4…7) | the locks are code constants and default to refusing; revert the commit; images by digest, N=3 (`deploy/runbooks/rollback.md`) |
| Migration `0006` | tested `downgrade`; on real data, never downgrade: restore from the pre-migration dump into a new DB (`restore.sh`), then promote |
| PostgreSQL alpine pin | F §9 |
| mt5 service | `docker compose stop mt5`; the api shows MT5 `unreachable`, and Binance/paper keep working (MT5_CLOUD_OPTIONS §6 fallback); revert to the previous `techi-mt5` digest; restore the prefix snapshot; or fall back to the D-34 Windows gateway over ZeroTier (already implemented) |
| Terminal update | prefix snapshot restore (B §5) |
| Unlock (WS-11) | engage the kill switch (dashboard, gateway-local file, CLI); release a revert that sets the constant back to `False` |

## 10. Remaining governance blockers

| # | Blocker | Blocks |
|---|---|---|
| G-1 | H1 (`73e8125`) not pushed / no CI evidence | everything after H2 |
| G-2 | D-34 / ADR-0004 say Windows gateway; Wine is PoC-only (H2-F10) | the mt5 service on the production VM |
| G-3 | D-08: DEMO credential on the cloud VM needs explicit acceptance (H2-F11) | the mt5 service |
| G-4 | ADR-0010 and ADR-0012 amendments (mode locks, DEMO-only writes) | WS-6 merge with real routes; WS-11 |
| G-5 | ADR-0015 Proposed (B-ADR-1); B-REH-1; B-REV-1 | staging |
| G-6 | PG 18.7-alpine pin not before 2026-11-22T04:08Z + renewed verification; D-55 | staging |
| G-7 | Caddy CVE-2026-4738 gate red in CI; derived image and waiver forbidden (option C: wait) | green Security workflow |
| G-8 | `age` 1.1.1 / S3 client not approved (D-06); OD-12 alert channel; OD-10 registry | backups, staging |
| G-9 | VM size 1 GB (needs 8 GB with MT5); host baseline; Cloud Firewall; NPM pin and configuration | staging |
| G-10 | Wine PoC (13 criteria) + licence/broker terms | ADR-0016 |
| G-11 | `HOST_TOTP_ENROLMENT_ACTIVATED = False` (ADR-0015 amendment pending) | first operator in the cloud |
| G-12 | New dependencies under D-06: WineHQ packages, Windows CPython, chart library, `anthropic` SDK | their workstreams |

### 10.1 Conditions for the controlled-implementation GO

1. The operator approves H3 and its scope explicitly; H3 is not started automatically.
2. WS-0 first: H1 pushed and CI + Security green, except the known Caddy job (G-7).
3. `BROKER_WRITES_LOCKED = True`, `MANUAL_DEMO_WRITES_ENABLED = False` and
   `AUTO_DEMO_WRITES_ENABLED = False` throughout; every new route ends in `execution_locked`.
4. No Wine on any operator machine or Linode until the PoC is approved (G-2, G-10); the
   `techi-mt5` image may be built and tested in CI against the fake terminal only.
5. Each workstream is reviewed and committed separately; nothing is pushed without approval.

## 11. Stop

H2 is complete. **H3 and any implementation wait for explicit operator approval.**
