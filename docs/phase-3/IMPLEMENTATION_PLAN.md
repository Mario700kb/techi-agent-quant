# Phase 3 — Implementation Plan

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** The subphase structure below is **restructured** by [PHASE_3_REVISED_ROADMAP](PHASE_3_REVISED_ROADMAP.md) (3.2a/3.2b … 3.8; its §2 maps every step listed here to its new phase). The step content stays the reference for *what* to build. The KEK in step 5 becomes a file provider (D-31), and `keyring` is withdrawn (D-06 note).

- Status: **Phase 3.1 final review, 2026-11-14.** No Phase 3.2+ code has been written. Nothing
  in this plan is executed until the operator approves the start of Phase 3.2.
- Governance: work on `techi/development` only; no push, merge, PR or deploy without approval;
  `BROKER_WRITES_LOCKED = True`; no paid AI call without explicit approval; **each subphase
  ends with a PASS/FAIL report and stops for operator approval.**

---

## 0. Prerequisites for Phase 3.2

### 0.1 Operator decisions

| # | Decision | Status | Record |
|---|---|---|---|
| Q1 | Authenticate every operational route and the dashboard; one admin; minimal public liveness only | ✅ approved | D-03, D-23, D-24 |
| Q2 | `cryptography`, `argon2-cffi`, `keyring` in 3.2; `websockets` in 3.3 only if needed | ✅ approved with conditions | D-06 |
| Q3 | Binance keys read-only only, verified fail closed | ✅ approved | D-10, SECURITY §6 |
| Q4 | Paper defaults 10,000 USDT / 0.1 % / 5 bps, BTCUSDT+ETHUSDT, M15, no margin/leverage/shorts; configurable and non-retroactive | ✅ approved | D-16 |
| Q5 | ADR-0013 | ⏸ **not approved**; recommendation **REVISE** | D-18 |
| Q6 | Windows single host, loopback only | ✅ approved | D-19, D-25 |

### 0.2 Windows host validation (read-only; run by the operator before 3.2 step 3)

Rules: no paid inference, no login or logout, no change to or copy of existing
authentication files, no change to the default CLI profiles. Never run bare `claude`,
`claude -p`, `codex` (interactive) or `codex exec <prompt>`: those start sessions or
inference. Each check states what it proves and what it does not. Record the full output
(redact anything that looks like a token) in the 3.2 ADR-0014 (renumbered **ADR-0015** by Phase 3.1B; ADR-0014 is now the cloud-first deployment ADR).

Run everything in a new PowerShell window, as **the same Windows user that runs the API**.

**Check 0 — context**
```powershell
whoami
Get-Command codex, claude -All -ErrorAction SilentlyContinue | Format-Table Name, CommandType, Source -AutoSize
```
Proves which files `codex` and `claude` resolve to (`.exe`, `.cmd` or `.ps1`), which decides
the D-21 executable strategy.

**Check 1 — Claude Code sign-in status without inference**
```powershell
claude --version
claude --help
```
Look for an `auth` command in the help. If one is listed: `claude auth --help`. Then run
`claude auth status` only if that help describes `status` as reporting the current sign-in.
- Proves: whether a free, non-inference status check exists, and what it reports.
- Stop and record "no free check" if the command does not exist, prompts, or opens a browser.
- Does not prove model access.

**Check 2 — Codex sign-in status without inference**
```powershell
codex --version
codex login status
```
`codex login status` is the local check that the existing probe already uses
(`agent_probe.py:60`). It proves local sign-in state only. It does not prove model access.

**Check 3 — does `CODEX_HOME` relocate the sign-in lookup? (no copy, no login)**
```powershell
$probe = Join-Path $env:TEMP ("techi-codex-home-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $probe | Out-Null
try { $env:CODEX_HOME = $probe; codex login status } finally { Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue }
Get-ChildItem -Force $probe | Format-Table Name, Length
codex login status          # the default profile must still report the same state as check 2
Select-String -Path "$env:USERPROFILE\.codex\config.toml" -Pattern 'credentials_store' -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $probe
```
- "Not logged in" inside the empty profile shows that `CODEX_HOME` relocates the lookup. That
  is necessary but **not sufficient** for isolation.
- "Logged in" inside the empty profile means it is **not** isolated (for example, credentials
  held in the OS keyring via `cli_auth_credentials_store`).
- Proving that two signed-in profiles are independent needs a `codex login` in a test
  profile. That is an authentication change, so it **requires separate approval**.

**Check 4 — `CLAUDE_CONFIG_DIR`**
Only if check 1 found a non-interactive status command:
```powershell
$probe = Join-Path $env:TEMP ("techi-claude-cfg-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $probe | Out-Null
try { $env:CLAUDE_CONFIG_DIR = $probe; claude auth status } finally { Remove-Item Env:CLAUDE_CONFIG_DIR -ErrorAction SilentlyContinue }
Get-ChildItem -Force $probe | Format-Table Name, Length
claude auth status          # default profile unchanged
Remove-Item -Recurse -Force $probe
```
Read the results the same way as check 3. On Windows, Claude Code may keep credentials
outside the config directory. If the empty directory still reports a sign-in, it is not
isolated. Without a non-interactive status command this check **cannot be completed safely**
and **requires separate approval**. Do not start `claude` interactively in the empty
directory: that starts onboarding and login.

**Check 5 — model-selection flags**
```powershell
codex exec --help | Select-String -Pattern 'model'
claude --help | Select-String -Pattern 'model'
```
This proves the flag names on the installed versions, which feed the `{model}` placeholder in
`model_config.yaml`. It does not prove that any particular model is accessible.

**Check 6 — argument arrays without a shell**
```powershell
$py = @'
import shutil, subprocess
for name in ("codex", "claude"):
    path = shutil.which(name)
    print(name, "->", path)
    if path:
        r = subprocess.run([path, "--version"], capture_output=True, text=True,
                           shell=False, stdin=subprocess.DEVNULL, timeout=30)
        print("  exit", r.returncode, "|", (r.stdout or r.stderr).strip()[:80])
'@
$file = Join-Path $env:TEMP "techi_argv_check.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file; Remove-Item $file
```
If the resolved path is a `.cmd`, also run `Get-Content <path>` to see the shim's target (a
`node.exe` script or a native binary). That decides whether D-21 runs the target directly.

**Check 7 — process-tree termination on timeout** (harmless: uses `ping` against loopback)
```powershell
$py = @'
import subprocess, time
def pings():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PING.EXE", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return out.upper().count("PING.EXE")
base = pings()
t = time.monotonic()
try:
    subprocess.run("ping -n 20 127.0.0.1", shell=True, capture_output=True, text=True, timeout=3)
except subprocess.TimeoutExpired:
    pass
print(f"A shell=True + run(timeout=3): returned after {time.monotonic() - t:.1f}s, leftover ping: {pings() - base}")
t = time.monotonic()
p = subprocess.Popen(["cmd.exe", "/c", "ping", "-n", "20", "127.0.0.1"], stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
try:
    p.communicate(timeout=3)
except subprocess.TimeoutExpired:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.communicate()
print(f"B Popen + taskkill /T /F:     returned after {time.monotonic() - t:.1f}s, leftover ping: {pings() - base}")
'@
$file = Join-Path $env:TEMP "techi_kill_check.py"; Set-Content -Path $file -Value $py -Encoding UTF8
uv run python $file; Remove-Item $file
```
Expected if the D-21 analysis is right: **A** returns after about 19 s, not 3 s, which means
the timeout was not enforced. **B** returns after about 3 s with no leftover `ping.exe`.

**Check 8 (optional) — MT5 symbol metadata for schedule classification**
This is read-only, but it attaches to the running DEMO terminal. Run it only with the gateway
stopped, or skip it.
```powershell
uv run python -c "import MetaTrader5 as m; m.initialize(path=r'C:\Program Files\MetaTrader 5-2\terminal64.exe'); i=m.symbol_info('BTC'); print({k: v for k, v in (i._asdict().items() if i else {}) if k in ('path','exchange','description','trade_mode','currency_base','currency_profit')}); m.shutdown()"
```
It shows whether `path` / `exchange` identify ETF and stock symbols, which feeds the 3.3
classification that follows the broker's schedule.

### 0.3 Other prerequisites

- Phase 3.1 commit reviewed by the operator.
- D-06 dependency conditions completed when each dependency is added.
- ADR-0013 decision (REVISE recommended). Phase 3.2 does not depend on it, but 3.3 does.
- A backup of the Windows dashboard DB, and the read-only engine census (DATABASE_DESIGN §2.1)
  run on it before migration 0006 is written.

## 1. Phase 3.2 — Secure Configuration Center

**Goal:** an authentication boundary first, then safe CLI execution, the credential store,
configuration backends and the Configuration Center UI. No Binance market-data engine yet:
the Binance *Test Connection* uses one-off REST calls only. **No credential of any kind is
stored before steps 1–2 pass review.**

| Step | Work | Files | Gate |
|---|---|---|---|
| 1 | **Authentication and operator login:** migration 0004 (`operators`, `operator_sessions`), Argon2id, `maq-api admin create/disable/reset-password`, `POST /auth/login`, `/auth/logout`, `GET /auth/status`, `/auth/session`; permission-named dependencies (admin only); every route protected except `/livez`, `/auth/login`, `/auth/status`; `/health` behind auth; test fixtures log in | `maq_api/auth/{passwords,sessions,permissions,deps}.py`, `maq_api/routes/auth.py`, `routes/system.py`, `maq_api/cli.py`, `db/migrations/versions/0004_operator_auth.py`, `db/models.py`, `packages/maq-api/tests/conftest.py`, `test_auth.py`, `test_cli_admin.py` | T-AUTH-01..04, 10, 11 |
| 2 | **Host, Origin, CSRF and session security:** `TrustedHostMiddleware` allowlist, `Origin` check on non-GET (login included), CSRF token, cookie flags, idle and absolute expiry, re-auth for sensitive actions, login rate limit and lockout, security audit events; refuse non-loopback `serve --host` | `maq_api/auth/{csrf,ratelimit}.py`, `app.py`, `settings.py`, `cli.py`, `routes/trading.py` (diagnostics → POST), `dashboard/src/api/client.ts` | T-AUTH-05..09, 12..14 |
| 3 | **Remove `shell=True`:** argv arrays from fixed templates; trusted executable resolution (`.exe` preferred, `.cmd` policy, path + SHA-256 recorded); argument validation (model regex, timeout 5–900 s, concurrency 1–4); prompt through stdin | `agents/cli_agent.py`, new `agents/cli_exec.py`, `maq_api/services/agent_probe.py` (same runner), `tests/test_cli_agent.py`, `tests/test_cli_exec.py` | T-CLI-01..04 |
| 4 | **CLI environment isolation and process cleanup:** explicit env allowlist (SECURITY §5); Windows Job Object (`KILL_ON_JOB_CLOSE`, via ctypes, no new dependency) with a `taskkill /T /F` fallback; POSIX `start_new_session` + `killpg`; sanitized error mapping | `agents/cli_exec.py`, tests | T-CLI-05..07, T-SEC-07, T-WIN-03, T-WIN-05 |
| 5 | **Secure credential storage:** add `cryptography`, `keyring` per the D-06 conditions; KEK lifecycle, AES-GCM with AAD, fingerprint, rotation, recovery export/import, fail-closed state; `maq-api secrets init/rotate-kek/export-recovery/import-recovery/status` | `maq_api/secrets/{store,kek,crypto}.py`, `cli.py`, `pyproject.toml`, `uv.lock`, `test_secret_store.py` | T-CRED-01..07, T-WIN-02 |
| 6 | **Database migrations:** 0005 (config tables + seeds), 0006 (engine/provenance columns with evidence-based backfill; census first); `db downgrade --i-have-a-backup` | `versions/0005_config_center.py`, `versions/0006_engine_provenance.py`, `db/models.py`, `db/session.py`, `test_api_database.py` | T-DB-01..06 |
| 7 | **Configuration audit infrastructure:** hash chain, append-only guard, verify command and endpoint, redacted export | `maq_api/config_center/audit.py`, `cli.py`, `test_audit.py` | T-CFG-10, T-SEC-03, T-DB-05 |
| 8 | **AI account backend:** CRUD, validation, readiness per account (the prober takes an account), the full status vocabulary (CONFIGURATION_CENTER §4.2), test inference behind confirmation, usage limits, `{model}` placeholder | `config_center/ai_accounts.py`, `maq_api/services/agent_probe.py`, `maq_api/services/agents.py`, `maq_core/config/models.py`, `config/model_config.yaml`, `test_config_ai.py` | T-CFG-01..06, 11, T-RDY-* |
| 9 | **MT5 and Binance connection backend:** MT5 env-managed view and import; Binance permission check fail closed through a minimal signed client (`ping`, `time`, `apiRestrictions`, `account`); testnet public-only | `config_center/connections.py`, `packages/maq-markets/` (skeleton + `binance/sign.py`, `binance/account.py`), `maq_api/services/market.py`, `test_config_connections.py`, `tests/fakes/binance_server.py` | T-CFG-07..09, T-BIN-13 |
| 10 | **API authorization and validation hardening:** config routes; `ALLOWED_WRITE_ROUTES`; route-permission inventory; `SecretStr`; 422 `input` scrub; redaction additions; `httpx` log level; rate limits on credential and test routes | `routes/config_center.py`, `routes/audit.py`, `schemas.py`, `redaction.py`, `app.py`, `test_api_security.py`, `test_secret_hygiene.py` | T-AUTH-02, T-CRED-06, T-SEC-01/02/08 |
| 11 | **Configuration Center dashboard UI:** login, session and CSRF in `client.ts`, the seven sections, Audit page, fixtures | `dashboard/src/pages/Login.tsx`, `pages/config/*.tsx`, `pages/Audit.tsx`, `api/client.ts`, `api/types.ts`, `App.tsx`, `components/Layout.tsx` | T-UI-01..04 |
| 12 | **Windows integration tests:** CI Windows job; on the host, A-3.2-1..5 | `.github/workflows/ci.yml` (if needed) | T-WIN-* |
| 13 | **Security regression tests:** the full T-SAFE / T-AUTH / T-CRED / T-SEC / T-CLI set; a manual review against SECURITY §1 | tests | all 3.2 IDs |
| 14 | **Documentation and final review:** ADR-0014; runbooks `credential-store.md`, `operator-accounts.md`; `windows-mt5-demo.md`; `CLAUDE.md` / `AGENTS.md` Phase 3 notes; `app.py` docstring; the 3.2 report | docs | report |

**Exit criteria (PASS):** the baseline stays green (≥ 862 passed, lint, mypy, dashboard);
every 3.2 test ID passes; `tests/test_execution_lockdown.py` passes unchanged; A-3.2-1..5
done on Windows; manual security review recorded; no secret in the repository, logs or
responses.

**Rollback:** `git revert` the 3.2 commits; DB → `maq-api db downgrade 0003 --i-have-a-backup`
(drops auth/config tables and the nullable engine columns; no pre-existing data is touched).
Env-var operation resumes unchanged. Remove the KEK from Credential Manager only after
confirming that no encrypted secret is still needed.

## 2. Phase 3.3 — Binance market data

| Step | Work | Files |
|---|---|---|
| 1 | Re-verify the Binance API contract (record the date); decide on `websockets` (D-06) | `maq_markets/binance/CONTRACT.md` |
| 2 | Interfaces and spot types; MT5 adapter over `MarketMonitor` | `maq_markets/interfaces.py`, `spot.py`, `mt5.py` |
| 3 | REST client: host allowlist, weight tracking, 429/418/403/5xx policy, clock skew | `binance/rest.py`, `binance/ratelimit.py`, `binance/clock.py` |
| 4 | Normalisation and validation (Decimal, UTC, closed/forming, OHLC, duplicates, gaps) | `binance/normalize.py`, `maq_markets/candles.py` |
| 5 | WS client (combined stream, 24 h rollover, reconnect, degraded REST mode, recovery) | `binance/ws.py` |
| 6 | Migration 0007; `EngineRegistry`; Binance monitor task; `provider_status` transitions; quotes into `market_snapshots` | `versions/0007_market_data.py`, `maq_api/services/engines.py`, `context.py`, `app.py` |
| 7 | Engine-scoped classification and schedule (ADR-0013 amendment): Binance from `exchangeInfo`; MT5 from gateway metadata (check 8) or operator configuration, with the name rule only as a restrictive fallback that never yields always-open | `maq_api/services/freshness.py`, `maq_api/services/market.py`, gateway `/symbols/{symbol}` (read-only metadata, if check 8 supports it) |
| 8 | API: `GET /engines`, `/engines/{id}/health`, `/markets/{engine}/instruments`, `/markets/{engine}/{symbol}/candles`, `/markets/{engine}/{symbol}/quote` | `routes/markets.py`, `schemas.py` |
| 9 | Dashboard: engine selector, Crypto Markets page, Overview engine cards | `pages/CryptoMarkets.tsx`, `components/CandleChart.tsx`, `pages/Overview.tsx` |
| 10 | ADR-0015; `docs/operations/binance-spot.md` | docs |

**Exit:** T-BIN-*, T-FRESH-*, T-SAFE-02/07, T-UI-05/07 pass; the MT5 regression is unchanged;
A-3.3-1/2 are done. **Rollback:** revert; downgrade to 0006 (candles are a re-fetchable cache).

## 3. Phase 3.4 — Crypto paper trading

| Step | Work | Files |
|---|---|---|
| 1 | `maq-paper`: portfolio, fills (D-16), ledger (hash chain), valuation, drawdown | `packages/maq-paper/src/maq_paper/*.py` |
| 2 | Spot risk checks + hard caps | `packages/maq-risk/src/maq_risk/spot.py`, `maq_core/config/limits.py` |
| 3 | Migration 0008 (including settings history); paper service (manual orders, equity snapshots, breaker) | `versions/0008_spot_paper.py`, `maq_api/services/spot_paper.py` |
| 4 | API: `GET /paper-spot/...`; `POST /paper-spot/portfolios`, `.../orders`, `.../settings`, `.../reset` (admin; reset needs re-auth) | `routes/paper_spot.py`; `PAPER_ROUTES` allowlist |
| 5 | Dashboard: Paper Trading page ("SIMULATED" on every value); Risk & Safety paper parameters | `pages/PaperTrading.tsx`, `pages/config/Risk.tsx` |
| 6 | ADR-0016; `docs/operations/paper-trading.md` | docs |

**Exit:** T-PAPER-*, T-RISK-*, T-SAFE-03/04, T-UI-06 pass; A-3.4-1. **Rollback:** revert;
downgrade to 0007 after `maq-api db export --tables spot_paper_*`.

## 4. Phase 3.5 — Dual-engine AI analysis

| Step | Work | Files |
|---|---|---|
| 1 | `MarketContextProvider` per engine; move the MT5 logic unchanged out of `AnalysisService.market_context` | `maq_api/services/analysis.py`, `maq_api/services/market_context/{mt5,binance}.py` |
| 2 | Requests carry `engine`, `connection_id`, `ai_account_ids`; agents built per account; usage limits | `maq_api/services/analysis.py::build_provider_agents`, `routes/operator.py`, `schemas.py` |
| 3 | Spot prompt + schema variant (D-11) | `agents/prompts/system_prompt_spot.md`, `output_schema.json`, `agents/prompt_loader.py`, `agents/schema_validator.py` |
| 4 | Risk dispatch: MT5 → existing guards; Binance → `maq_risk.spot` + optional paper order (D-17); migration 0009; provenance label (D-12) | `maq_api/services/analysis.py::_fuse_and_check`, `versions/0009_analysis_dual_engine.py` |
| 5 | Dashboard: engine/connection/account picker; run detail with provenance | `components/Analysis.tsx`, `pages/Run.tsx` |
| 6 | Free validation: offline simulation on Binance data (A-3.5-1) | — |
| 7 | **Only with explicit operator approval:** one controlled real run, Codex + Claude, on one MT5 and one Binance instrument (A-3.5-4) | — |

**Exit:** T-AI-*, T-SAFE-06 pass; the MT5 analysis regression is unchanged; A-3.5-1 is done.
A-3.5-4 is done if approved, otherwise reported as **not performed**.

## 5. Phase 3.6 — Dashboard, reliability, final review

Unified engine monitoring on the Overview, historical reports (paper performance, analysis
by engine/account), failure-recovery drills (WS loss, gateway loss, keyring unavailable, DB
restore), Windows validation of the full stack, a security audit (the SECURITY_AND_RISK
checklist, plus a dependency vulnerability scan with `pip-audit`, a new dev tool that needs
approval), and the final acceptance report.

## 6. Subphase report template (used at every gate)

1. Summary of changes · 2. Files changed · 3. Database migrations · 4. Tests executed ·
5. Test results (exact counts and output) · 6. Security findings · 7. Known limitations ·
8. Rollback procedure · 9. PASS/FAIL recommendation · 10. Next-subphase proposal.

## 7. Risks to the plan

| Risk | Effect | Mitigation |
|---|---|---|
| CLI isolation cannot be proven (checks 3–4) | one CLI account per provider | API-key accounts; reported honestly in the UI |
| Claude has no free sign-in check (check 1) | Claude stays `unverified` until a confirmed test inference | the UI explains it; the test-inference flow exists |
| CLIs are `.cmd` shims (check 0/6) | cmd parsing still applies even with `shell=False` | run the shim's target directly, or the strict argument allowlist (D-21) |
| Keyring misbehaves under a Windows service account | the store is unavailable (fails closed) | run as the interactive user (D-19); documented |
| Legacy rows have ambiguous provenance | engine `NULL` for some history | evidence-based backfill, `NULL` is explicit, census first (D-22) |
| Binance changes its API | parser/limits break | contract re-check at the start of 3.3; recorded fixtures; tolerant unknown-filter handling; unknown permission fields refuse (D-10) |
| The auth change breaks many API tests | slower 3.2 | authenticated default fixtures, done in step 1 |
| Scope size of 3.2 | long review | 14 independently testable steps; the operator may ask for an intermediate review after step 4 (before any secret is stored) |
