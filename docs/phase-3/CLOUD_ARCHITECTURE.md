# TECHI Agent Quant — Cloud Architecture (Phase 3.1B)

- Status: **Architecture accepted — [ADR-0014](../adr/0014-cloud-first-deployment.md)
  *Accepted* at the Phase 3.1B closure, 2026-11-14.** Nothing here is implemented, provisioned
  or deployed, and acceptance is not implementation authorization. The operator's approved
  answers (OD-2 Frankfurt, OD-4 public HTTPS + auth + mandatory TOTP + IP restrictions, OD-5
  host-file KEK, OD-6 off-site encrypted backups + VM snapshots, OD-7 email alerts) are
  applied throughout.
- Baseline: branch `techi/development`, commit `edc9d9c` (Phase 3.1 documentation).
- Companion documents: [LINODE_DEPLOYMENT_DESIGN](LINODE_DEPLOYMENT_DESIGN.md) ·
  [DOCKER_TOPOLOGY](DOCKER_TOPOLOGY.md) · [CLOUD_SECURITY](CLOUD_SECURITY.md) ·
  [CLOUD_AI_RUNTIME](CLOUD_AI_RUNTIME.md) · [MT5_CLOUD_OPTIONS](MT5_CLOUD_OPTIONS.md) ·
  [CLOUD_DATABASE_MIGRATION](CLOUD_DATABASE_MIGRATION.md) · [CLOUD_OPERATIONS](CLOUD_OPERATIONS.md) ·
  [CLOUD_TEST_MATRIX](CLOUD_TEST_MATRIX.md) · [PHASE_3_REVISED_ROADMAP](PHASE_3_REVISED_ROADMAP.md)
- Cloud decisions: [DECISIONS D-26 … D-44](DECISIONS.md#d-26).

> **What changed.** Phase 3.1 approved a Windows single-host deployment bound to loopback
> (Q6, [D-19](DECISIONS.md)). The operator has since approved a **cloud-first direction**:
> one web application on Akamai Linode, reached from macOS, Windows and mobile browsers.
> This document records what that supersedes (§6) instead of overwriting the earlier
> decisions. D-19 stays in the log as the historical record and as the description of the
> current local development setup.

---

## 1. Repository audit (verified on `edc9d9c`)

Validation run for this review: `uv run pytest` **862 passed, 2 skipped** (MT5 live;
PostgreSQL migration without `MAQ_TEST_POSTGRES_URL`). `ruff check`, `ruff format --check`,
`mypy` (76 files) and `maq config validate` are clean. Dashboard: `tsc --noEmit` is clean and
vitest has **79 passed**. Local SQLite copy `logs/techi_dashboard.db`: revision `0001`, no analysis
runs (read with `immutable=1`), so it cannot stand in for the Windows database.

### 1.1 Facts the design depends on

| Area | Finding | Evidence |
|---|---|---|
| Git | Branch `techi/development` at `edc9d9c`; working tree clean before this review; `main` untouched | `git status`, `git log` |
| Workspace | uv workspace: `maq-core`, `maq-cli`, `maq-brokers`, `maq-risk`, `maq-engine`, `maq-api`, `maq-mt5-gateway`; root is `package = false`; legacy top-level packages (`agents/`, `fusion/`, `risk/`, …) are imported by `maq-api` from the checkout | `pyproject.toml` |
| API entry point | `maq_api.app:create_app` (factory), run by `maq-api serve` → `uvicorn.run(..., factory=True)` | `packages/maq-api/src/maq_api/app.py`, `cli.py` |
| **Process model** | One stateful process: the market monitor and ingest loops run as asyncio tasks inside the API lifespan; analysis runs on an in-process `ThreadPoolExecutor(max_workers=1)`; SSE and change counters are in memory. **The API must run as a single uvicorn worker** until this state moves out of the process. | `app.py` lifespan, `services/analysis.py:182`, `context.py` |
| Dashboard serving | Vite build to `dashboard/dist`, served by the API with SPA fallback and a path-traversal guard; `sourcemap: false` | `app.py:_serve_dashboard`, `dashboard/vite.config.ts` |
| Docker | **No Dockerfile, Compose file or `.dockerignore` exists.** | `find` over the repository |
| Database | SQLAlchemy 2 + Alembic, programmatic upgrade at start-up (`MAQ_API_AUTO_MIGRATE`), SQLite default; PostgreSQL via the optional `maq-api[postgres]` extra (`psycopg[binary]`, locked in `uv.lock`); revisions 0001–0003 | `db/session.py`, `packages/maq-api/pyproject.toml` |
| PostgreSQL tests | One PG migration test, skipped unless `MAQ_TEST_POSTGRES_URL` is set; **CI never sets it** | `test_api_database.py:90`, `.github/workflows/ci.yml` |
| Configuration | `ApiSettings.from_env` (env only); seven YAML files validated by `maq_core.config` with `MAQ_<FILE>__…` overrides; project root from `MAQ_HOME` or the checkout marker | `settings.py`, `maq_core/paths.py` |
| Secrets | Env vars only (`MAQ_GATEWAY_TOKEN`, `NVIDIA_API_KEY`, `MAQ_MT5_PASSWORD`, DB URL with password). No `*_FILE` support, no encryption library locked | `settings.py`, `.env.example`, `uv.lock` |
| Auth | **None.** No login, session, Host check or CSRF. `serve` only *warns* on a non-loopback bind | `app.py`, `cli.py:44-50` |
| Health | `/api/v1/health` is detailed and public (errors, providers, commits, schema revision) | `routes/system.py:132-182` |
| Swagger UI | `/api/v1/docs` is public and loads assets from a CDN (CSP is relaxed for it) | `app.py:docs_url`, `security_headers` |
| Logging | `maq_core.logging` (structlog) writes console + rotating files; `maq-api` uses stdlib logging through uvicorn | `maq_core/logging.py` |
| Audit | Hash-chained SQLite `EventStore` (`logs/events.db`); `system_events` table with retention | `maq_engine/store.py`, `services/events.py` |
| File-based state | Kill switch `logs/kill_switch.json` (`MAQ_KILL_SWITCH_FILE`), cycle files `logs/cycles/*.json` and `logs/paper_state.json` written by the **Windows** legacy loop and ingested by the API | `maq_risk/kill_switch.py`, `context.py:110-130` |
| MT5 gateway | FastAPI on Windows; bearer token (≥ 16 chars, constant-time compare); binds only to loopback or a private address; DEMO-only (423); writes 403; optional TLS | `services/mt5-gateway/src/maq_mt5_gateway/{app,cli}.py` |
| Gateway client policy | Refuses public IPs and plain HTTP to arbitrary hostnames; accepts loopback, RFC 1918, Tailscale (100.64/10, `*.ts.net`) and HTTPS; plain HTTP on 10/8 is flagged "unencrypted" | `services/endpoint.py` |
| AI execution | CLI agents (`codex`, `claude`, `gemini`) via `subprocess.run`; **`shell=True` on Windows**; no `env=`; DeepSeek through the `openai` SDK against NVIDIA, with `max_retries=0` supported | `agents/cli_agent.py:57-75`, `agents/deepseek_agent.py:40-53` |
| Usage accounting | `agent_outputs.tokens_in`, `tokens_out`, `cost_usd` (Float), `analysis_requests.estimated_cost_usd` | `db/models.py:178-215` |
| Build metadata | Read from git at start-up, or `MAQ_BUILD_COMMIT` / `MAQ_BUILD_BRANCH` when there is no `.git` (works for images) | `services/runtime.py` |
| Topology detection | `single_host` / `split` / `backend_only` from the gateway URL and the OS the gateway reports | `services/runtime.py` |
| Windows assumptions | `cmd.exe` routing for CLIs; `CREATE_NO_WINDOW`; MetaTrader5 dependency marker `sys_platform == 'win32'`; PowerShell start scripts; `maq doctor` treats non-Windows as a warning | `cli_agent.py`, `agent_probe.py:118`, `pyproject.toml`, `scripts/windows/`, `maq_cli/doctor.py` |
| Linux/macOS | Everything except the MetaTrader5 package installs and passes tests on Linux (CI `ubuntu-latest`, Python 3.11 and 3.13) and macOS (this review) | CI matrix, local run |
| CI | Lint/format/types/config, tests on Ubuntu 3.11 + 3.13 and Windows 3.13, dashboard typecheck/test/build; actions pinned by SHA; Dependabot for uv and actions. No image build, no security/dependency/image scanning, no PostgreSQL job | `.github/workflows/ci.yml`, `.github/dependabot.yml` |

### 1.2 Classification

**EXISTING — usable in the cloud as is**
- App factory, `maq-api serve`, SPA serving with traversal guard, security headers, generic
  500 handler without a traceback.
- Alembic migrations with JSON→JSONB, `UtcDateTime`, `MAQ_API_AUTO_MIGRATE=0`, PostgreSQL
  driver extra.
- Execution lock (`BROKER_WRITES_LOCKED`), `ReadOnlyBroker`, gateway DEMO-only, write 403,
  gateway public-bind refusal, gateway client public-URL refusal, HTTPS + CA bundle support.
- Analysis pipeline guarantees (idempotency, atomic claim, one call per agent, no retries,
  `interrupted` recovery), DeepSeek `max_retries=0`, token/cost columns on outputs.
- Redaction (`maq_api/redaction.py`), build metadata from env, `MAQ_HOME`,
  `MAQ_KILL_SWITCH_FILE`.
- Test suite and fakes (MT5 terminal, MT5 trade server, OpenAI-compatible LLM server).

**REUSABLE WITH CHANGES**

| Item | Change | File(s) |
|---|---|---|
| Settings | `*_FILE` variants for every secret (DB URL/password, gateway token, NVIDIA key, KEK path); `MAQ_API_ALLOWED_HOSTS`, `MAQ_API_PUBLIC_ORIGIN`, `MAQ_API_TRUSTED_PROXIES`, `MAQ_API_ENABLE_DOCS`, `MAQ_API_INGEST_ENABLED` | `maq_api/settings.py` |
| Bind policy | Replace "warn" with: loopback by default; non-loopback only in an explicit `--behind-proxy` mode that requires auth configured, an allowed-host list and a trusted-proxy list (D-42; revises D-19) | `maq_api/cli.py` |
| CORS | Same-origin in production (empty allowlist); dev keeps Vite origins | `app.py`, `settings.py` |
| Swagger UI | Disabled unless `MAQ_API_ENABLE_DOCS=1`; never public in production | `app.py` |
| Gateway URL policy | Recognise a configured tunnel CIDR (ZeroTier, D-54) as an encrypted transport instead of `private_http` "unencrypted" | `services/endpoint.py` |
| Topology | Add `cloud` (Linux API in a container, gateway reached over a tunnel); keep `single_host` / `split` | `services/runtime.py`, dashboard runtime view |
| Logging | JSON to stdout when `MAQ_LOG_FORMAT=json`; no file handlers in containers | `maq_core/logging.py`, `maq_api/cli.py` |
| DB engine | Explicit pool size for one worker (`pool_size` ≈ 5, `max_overflow` ≈ 5), `pool_pre_ping` kept; `connect_args` with `application_name` | `db/session.py` |
| Probes | Cloud image ships no CLIs (CLI readiness reports `installed: no`); add API-key readiness for OpenAI/Anthropic | `services/agent_probe.py` |
| Cycle/paper ingest | Legacy Windows files; disabled in the cloud (`MAQ_API_INGEST_ENABLED=0`); history arrives through the database migration | `context.py`, `app.py` |
| Freshness | Engine-scoped classification (D-18 amendment), unchanged by the cloud move | `services/freshness.py` |
| CLI agents | No-shell runner (D-21) still required for local/Windows use; not shipped in the cloud image | `agents/cli_agent.py` |
| PG test | Run in CI against a pinned PostgreSQL service container | `ci.yml` |
| Kill switch | File on a persistent volume in the cloud (`/var/lib/techi/state`); DB-backed switch is a later option | `maq_risk/kill_switch.py` (config only) |

**NEW**
- `docker/api.Dockerfile`, `docker/backup.Dockerfile`, `compose.yaml`, `compose.dev.yaml`,
  `docker/Caddyfile` (local/CI only since D-53; the cloud edge is NPM), `.dockerignore`
  (DOCKER_TOPOLOGY).
- Operator auth, session, CSRF, TOTP (CLOUD_SECURITY §2), credential store with a file KEK
  provider (CLOUD_SECURITY §4).
- AI API adapters for OpenAI and Anthropic (CLOUD_AI_RUNTIME §5).
- SQLite→PostgreSQL copy and verification command (CLOUD_DATABASE_MIGRATION §5).
- Encrypted backup job and restore runbook; host provisioning runbook; ZeroTier
  configuration and runbook (CLOUD_OPERATIONS, MT5_CLOUD_OPTIONS §5).
- CI: PostgreSQL job, image build, image scan, dependency audit, secret scan (CLOUD_OPERATIONS §7).
- Admin network + operator allowlist file, TOTP and recovery codes (CLOUD_SECURITY §2.8–2.10).
- Host alert agent (`techi-alert`, email via an HTTPS API), pre-snapshot dump timer and Linode
  Backups layer (CLOUD_OPERATIONS §2.3, §5.1).

**UNSUPPORTED / REQUIRES VALIDATION**

| Item | Status |
|---|---|
| MetaTrader5 Python package on Linux | **Unsupported natively**: Windows wheels only, excluded by marker. |
| MT5 terminal + Python bridge under Wine in Docker | Requires a proof of concept (MT5_CLOUD_OPTIONS §3). Not production-ready. |
| Subscription-authenticated Codex/Claude CLIs on an unattended server | Not adopted (CLOUD_AI_RUNTIME §3); vendor terms. |
| Binance reachability and eligibility from the chosen Linode region | **Unverified**: Binance's restricted-location list could not be retrieved during this review (LINODE_DEPLOYMENT_DESIGN §2). |
| Compose `secrets:` ownership/mode semantics outside Swarm | Verify in 3.2 (DOCKER_TOPOLOGY §5). |
| Edge proxy handling of client-supplied `X-Forwarded-*` | NPM appends (D-53); the api reads right to left. Verify by test in 3.2b (T-PROXY-02). |
| Routing from a Docker bridge network to the host ZeroTier interface (D-54) | Verify in 3.3 (T-NET-03). |
| Linode-native secret manager | None found (search 2026-11-14); treated as unavailable. |
| Windows VPS price, domain price, GHCR private-storage cost | Unverified estimates (LINODE_DEPLOYMENT_DESIGN §5). |

## 2. Target architecture

### 2.1 Component diagram

```
 Browsers (macOS · Windows · iOS/Android)
        │ HTTPS 443 (TLS 1.2+, HSTS) — the only public application port
        ▼
╔══════════════════════ Linode VM (Ubuntu LTS, Docker Engine + Compose) ══════════════════════╗
║  Cloud Firewall: 443/80 allowlist (dark launch), then any · 22 allowlist · deny (ZeroTier)   ║
║                                                                                              ║
║  ┌─────────────── network "edge" ───────────────┐                                           ║
║  │ proxy (Nginx Proxy Manager, D-53)            │  ACME TLS, HSTS, body limits, timeouts;   ║
║  │  publishes 80/443 · admin UI 127.0.0.1:81    │  appends X-Forwarded-For (api: R→L)       ║
║  └──────────────┬───────────────────────────────┘                                           ║
║                 │ HTTP :8000 (internal only)                                                 ║
║  ┌──────────────▼──────────────────────────────────────────────────────────────────────┐   ║
║  │ api (maq-api, ONE uvicorn worker, non-root, read-only rootfs)                       │   ║
║  │  Auth boundary: sessions · CSRF · Host/Origin · TOTP · rate limits · audit          │   ║
║  │  Dashboard SPA (static, built into the image)                                       │   ║
║  │  Configuration Center · Credential store (AES-256-GCM, KEK from /run/secrets)       │   ║
║  │  Engine registry ─┬─ MT5 engine (gateway client over ZeroTier)                      │   ║
║  │                   └─ Binance Spot engine (REST + WS monitor task)                   │   ║
║  │  Spot paper engine · Fusion · Risk (legacy guards / maq_risk.spot)                  │   ║
║  │  Analysis service (one worker thread) → AI API adapters (OpenAI, Anthropic, NVIDIA) │   ║
║  │  Execution lock (code constant) — no live order path                                │   ║
║  └──────┬─────────────────────────────────────────────────────┬───────────────────────┘   ║
║         │ network "backend" (internal: no egress)             │ egress via "edge" NAT      ║
║  ┌──────▼──────────────┐   ┌───────────────────────┐          │                            ║
║  │ postgres            │◄──│ backup (one-shot,     │──────────┼─► Object Storage (S3 API)  ║
║  │ volume pgdata       │   │ host systemd timer)   │          │   age-encrypted dumps      ║
║  └─────────────────────┘   └───────────────────────┘          │                            ║
║  host: zt* <zt-vm-ip> ◄──── ZeroTier (outbound UDP 9993) ─────┼──────────────┐             ║
╚═══════════════════════════════════════════════════════════════╪══════════════╪═════════════╝
                                                                │              │
         Binance Spot public data (data-api / data-stream)  ◄───┤              │
         Binance api.binance.com (signed GET, optional)      ◄───┤              │
         OpenAI API · Anthropic API · NVIDIA NIM (metered)   ◄───┘              │
                                                                               ▼
                     Windows host (operator PC or Windows VPS): ZeroTier <zt-gw-ip>
                     maq-gateway (binds <zt-gw-ip>:8765, DEMO-only, writes 403, TLS)
                     MT5 terminal (DEMO login stays on this host)
```

### 2.2 Data flows

```
F1 Operator session   browser ─TLS→ proxy ─→ api: login (Argon2id, TOTP) → session cookie
                      (__Host-, HttpOnly, Secure, SameSite=Strict) + CSRF token in memory
F2 Dashboard reads    browser → api → postgres (and in-memory engine snapshots); no secret
                      value is ever serialised
F3 Configuration      browser → api (manage_credentials + re-auth) → validate → encrypt with
                      KEK → postgres.credentials (ciphertext only) → audit event (hash chain)
F4 Binance data       api Binance task ⇄ data-stream.binance.vision (WSS) + data-api REST
                      → closed-candle validation → postgres.market_candles / snapshots
F5 Binance account    api → api.binance.com signed GET (apiRestrictions first; read-only only)
                      → balances shown as "real, read-only"; never paper inputs
F6 MT5 data           api ─HTTP(S) over ZeroTier→ gateway (bearer token from secret store)
                      → MT5 terminal (DEMO) → quotes/bars → freshness → postgres
F7 AI analysis        operator request + one-time confirmation + host paid switch
                      → market context (fresh only) → AI API adapters (one call each, no
                      retries) → fusion → risk → persist run + provenance + usage/cost
F8 Paper trading      approved Binance decision (opt-in) or manual order → maq_paper
                      (in-process, no network client) → postgres spot_paper_*
F9 Backup             host timer → backup container → pg_dump → age encrypt → Object Storage
F10 Deploy            operator SSH → pull image by digest → migrate one-shot → restart api
```

## 3. Trust boundaries

| # | Boundary | Crossing | Controls | Never crosses |
|---|---|---|---|---|
| TB1 | Internet ↔ proxy | HTTPS from any browser | TLS, HSTS, Cloud Firewall, request size/time limits, no other published port | DB, gateway or worker ports |
| TB2 | proxy ↔ api | HTTP on `edge` | api trusts `X-Forwarded-For/Proto` only from the proxy's address; Host allowlist; api port not published | client-supplied forwarding headers |
| TB3 | Session boundary (inside api) | every route except `/livez`, `/auth/login`, `/auth/status` | auth, permissions, CSRF, Origin, re-auth, TOTP, rate limits, audit | secret values to the browser |
| TB4 | api ↔ postgres | SQL on `backend` (internal network) | DB password from a secret file; least-privilege role; no published port | the KEK |
| TB5 | api ↔ secret material | `/run/secrets/*` files | read-only mount, owner = api UID, mode 0400; never in env, logs or responses | plaintext to DB or logs |
| TB6 | api ↔ external APIs | HTTPS egress | host allowlists (Binance, AI providers); explicit timeouts; no retries for paid calls; redacted errors | MT5 login, KEK, session data |
| TB7 | Linode ↔ Windows gateway | HTTP(S) inside ZeroTier (D-54) | ZeroTier encryption; member authorization and static IPs (the controller is a third party); gateway TLS with a pinned certificate; gateway bearer token; gateway binds only to its tunnel address; Windows firewall scoped to the VM's ZeroTier IP | MT5 password, trading writes |
| TB8 | Host/operator ↔ VM | SSH | keys only, no root login, source-IP restricted, audit via `auth.log` | passwords |
| TB9 | VM ↔ backup storage | S3 API over HTTPS | write-only bucket key on the VM; age public key on the VM, private key offline | the KEK (stored separately), age private key |
| TB10 | CI ↔ registry ↔ VM | image push/pull | images pinned by digest; manual deploy; no CI credential on the VM except a pull-only token | deploy rights for CI |

Every database, internal worker, credential and gateway port stays off the public internet:
the only listeners on the public interface are the edge proxy (NPM, 80/443; D-53), sshd (22, firewall-restricted)
and nothing for the tunnel: ZeroTier connects outbound (D-54).

## 4. Principles kept from Phase 3.1 (unchanged)

The execution lock; "unknown is not zero"; honest readiness; explicit paid calls (server
switch + request + one-time confirmation, one call per agent, no retries); simulated is
never real; engine isolation (`engine_id` + `connection_id`); configuration is data but
safety is code; secrets never reach the browser or `os.environ`; fail closed; engine-scoped
market classification; no shell and no inherited secrets for child processes.

## 5. New cloud principles

12. **One VM, one Compose project, few containers.** A container exists only when it has a
    different lifecycle, privilege or exposure (DOCKER_TOPOLOGY §1).
13. **The proxy is the only public surface.** No database, API, gateway or admin port is
    published.
14. **Dark until authenticated.** Until auth and TOTP pass their tests and review, the Cloud
    Firewall admits 443 only from the operator's addresses (CLOUD_SECURITY §2.1). Afterwards,
    sensitive actions still need the admin network (D-44).
15. **Secrets are files, not environment variables.** Docker env is visible through
    `docker inspect`, `/proc/<pid>/environ` and child processes; it is used only for
    non-secret configuration (CLOUD_SECURITY §4.1).
16. **The KEK and the data it protects are stored and backed up separately.**
17. **Metered AI only through official APIs in the cloud.** No subscription CLI sign-in
    is copied, proxied or collected (CLOUD_AI_RUNTIME).
18. **MT5 stays on Windows.** The cloud reaches it through a private tunnel and never holds
    the MT5 password (MT5_CLOUD_OPTIONS).
19. **Deploys are manual and reversible.** Images are built and scanned in CI and deployed
    by digest after operator approval; never automatically (CLOUD_OPERATIONS §7).
20. **Backups count only after a tested restore.** Off-site encrypted dumps are the
    independent database recovery path; VM snapshots are an additional layer that also
    contains the KEK (D-38).

## 6. Superseded and amended Phase 3.1 decisions

| Phase 3.1 record | Status after 3.1B (ADR-0014 accepted 2026-11-14) | Consequence |
|---|---|---|
| D-19 Windows single host, loopback only (Q6 ✅) | **Superseded** as the production target by D-26. Kept as the record of the current local/development setup. | `serve` bind policy changes (D-42); Host allowlist becomes the production domain; topology `cloud` added. |
| D-25 future multi-host (designed for, not built) | **Promoted to the target.** Its six seams map to: proxy TLS (D-30), configurable Host/Origin (CLOUD_SECURITY §2), tunnel per gateway (D-35), CLI sign-ins on the API host → *not used* (D-33), KEK provider for a headless account → file provider (D-31), no hard-coded roles (kept). | — |
| D-05 KEK in the OS keyring, no fallback | **Superseded for the cloud** by D-31 (file provider via a Compose secret). Envelope format, AAD, rotation, recovery export, fail-closed behaviour and "no plaintext fallback" are **kept**. | Credential store gets a `KekProvider` interface with `file` as the only production provider. |
| D-06 dependencies (Q2 ✅ with conditions) | **Amended**: `keyring` (+ `pywin32-ctypes`) is no longer needed and is not added. `cryptography`, `argon2-cffi` unchanged; `websockets` unchanged (3.4). New tool approvals: CLOUD_OPERATIONS §7.3. | Smaller dependency set. |
| D-07 one CLI sign-in per OS user | **Out of scope for the cloud** (D-33): the cloud image contains no CLI. D-07 still governs local CLI use on Windows/macOS. | Configuration Center offers API-key accounts in the cloud. |
| D-03 auth (Q1 ✅) | **Kept, amended** (D-36): `__Host-` cookie prefix with `Path=/`, `Secure` always, client IP from the trusted proxy only, TOTP **before** public exposure (was "optional later"). | Migration 0004 gains TOTP columns (CLOUD_DATABASE_MIGRATION §3). |
| D-04 first admin on the host | **Kept**: `docker compose run --rm api maq-api admin create` over SSH. | — |
| D-08 MT5 password stays on the gateway host | **Kept and reinforced**: the cloud never holds it. | — |
| D-13 paid switch is an env var | **Kept**: a non-secret Compose variable on the host, changed only over SSH. | — |
| D-21 no-shell CLI execution | **Kept** for every host that runs CLIs (local/Windows); the Linux runner is also the template for any future sandboxed CLI. | Still a 3.2 blocker (Windows timeout defect). |
| D-23 `/health` authenticated, `/livez` public | **Kept**; `/livez` is the container health check. | — |
| D-24 SPA static files public | **Kept**; served by the API behind the proxy. | — |
| ARCHITECTURE §6 "Phase 3 adds no new process" | **Amended**: still one application process (`api`), plus `proxy`, `postgres` and a one-shot `backup` container. | DOCKER_TOPOLOGY. |
| IMPLEMENTATION_PLAN subphase numbering | **Restructured** (PHASE_3_REVISED_ROADMAP §2 has the old → new mapping). | — |
| Phase 3.1B review recommendation "Linode Backups off" | **Overridden at closure** by OD-6 (snapshots enabled as an additional layer); kept in D-38 for traceability | CLOUD_OPERATIONS §2.3, CLOUD_SECURITY §4.4 |
| IMPLEMENTATION_PLAN §0.2 Windows host checks | Checks 0–2 and 5–7 still apply to local CLI use and to the D-21 fix; check 8 still feeds MT5 classification. Not prerequisites for the cloud AI runtime. | — |

The unaffected Phase 3.1 decisions (D-01, D-02, D-09–D-12, D-14–D-18, D-20, D-22) carry over
unchanged. **ADR-0013 stays *Proposed*** (D-18, REVISE); this review does not change it.
