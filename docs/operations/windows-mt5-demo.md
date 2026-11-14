# Windows MT5 Demo test procedure (Phase 2)

**Audience:** the operator of the Windows x64 test machine.
**Goal:** prove that the Phase 1 code reads market and account data from an MT5 **Demo** account, and that it cannot send, close or modify anything, on a machine with a real terminal.

> **Trading stays OFF.** Every broker write is locked in code (`maq_core.safety.BROKER_WRITES_LOCKED`), in Phase 2 as in Phase 1. The gateway also serves DEMO accounts only. No step below sends an order. Do not change that constant, do not run `run_loop.py --live` (it refuses to start), and do not log the terminal into a REAL or CONTEST account.

---

## 0. Before you start: protect the old folder

The existing Windows folder was copied from the older repository. **Do not assume it matches this code, and do not update it in place.**

1. Leave the old folder untouched. Keep it as a reference for its Windows-specific settings.
2. Find and note (do not copy into git) anything machine-specific in it:
   - the MT5 terminal path, for example `D:/AVAmt5/terminal64.exe`;
   - API keys, set with `setx` or present in `.env` files;
   - local edits to `config/*.yaml`;
   - `logs/` and `reports/` content worth keeping.
3. Run `set | findstr /I "NVIDIA MAQ_ MT5"` to see which variables are already set. **Do not paste the values anywhere.**

## 1. Requirements

| Item | Version / note |
|---|---|
| Windows | 10 or 11, x64 |
| MetaTrader 5 terminal | installed, **logged into a Demo account**, running |
| Python | 3.13 (`.python-version`); 3.11 is the minimum. uv installs it for you. |
| uv | 0.11 or newer: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| Git | any recent version |
| Node.js | 20 or newer, only to build the dashboard on Windows (optional) |
| MetaTrader5 Python package | installed automatically on Windows by `uv sync` (`MetaTrader5>=5.0.5509`) |

## 2. Get the code into a new folder

```powershell
cd C:\work                                 # any folder except the old project folder
git clone https://github.com/Mario700kb/techi-agent-quant.git techi-agent-quant
cd techi-agent-quant
git fetch origin techi/development         # once the branch has been pushed
git switch techi/development
git log -1 --format=%H                     # note the commit
uv sync                                    # creates .venv, installs MetaTrader5 on Windows
```

If the branch has not been pushed yet, copy a `git bundle` from the Mac instead. On the Mac, run `git bundle create techi.bundle techi/development`; on Windows, run `git clone techi.bundle techi-agent-quant`.

## 3. Restore the machine-specific settings (outside git)

Use environment variables, not edits to tracked files:

```powershell
setx MAQ_TOOL__MT5__TERMINAL_PATH "D:/AVAmt5/terminal64.exe"
setx NVIDIA_API_KEY "<only if you will run analysis cycles>"
setx MAQ_KILL_SWITCH_FILE "C:/work/techi-agent-quant/logs/kill_switch.json"
```

Open a **new** terminal afterwards (`setx` does not affect the current one). `.env.example` lists every variable. `uv run maq config show tool` prints the effective values.

## 4. Version alignment with the Mac

On the Mac:

```bash
uv run python scripts/version_alignment.py --out reports/alignment-mac.json
```

Copy that file to Windows (`reports\alignment-mac.json`), then run:

```powershell
uv run python scripts/version_alignment.py --compare reports/alignment-mac.json
```

The result must be `ALIGNED`. Lines marked `~` are expected machine differences (platform, Python patch version, the MetaTrader5 package, the `tool` config with the terminal path). Lines marked `!` must be resolved. A different `git.commit` or `uv.lock` means you are not testing the same code.

## 5. Machine checks

```powershell
uv run maq doctor             # "Execution: locked (phase-1 ...)" must be OK
uv run maq config validate
uv run maq kill-switch status # "Not engaged"
```

## 6. Offline tests on Windows (fake MT5, no terminal involved)

```powershell
uv run pytest                                          # the whole suite; MT5 and LLMs are faked
uv run pytest tests/test_execution_lockdown.py -v      # the execution refusal matrix
uv run pytest packages/maq-brokers packages/maq-engine services/mt5-gateway   # fake broker execution
```

On Windows the real MetaTrader5 package is installed, so the test configuration (root `conftest.py`) replaces it with the fake terminal. **No test can reach the real terminal unless `MT5_INTEGRATION=1` is set.** Expected result: everything passes, with 1–2 skips (the MT5 integration test and the optional PostgreSQL test).

## 7. Read-only MT5 Demo connectivity diagnostics

With the terminal running and logged into the Demo account:

```powershell
uv run python scripts/mt5_diagnostics.py --symbols XAUUSD EURUSD GBPUSD --json reports/mt5_diag.json
```

| Check | Expected |
|---|---|
| execution lock | `broker writes DISABLED (Phase 1)` |
| MetaTrader5 package | a version number |
| terminal path / initialize | `connected to the terminal` |
| terminal_info | `connected to the trade server` |
| account type | **`DEMO`**. Anything else exits with code 2: stop and log the terminal into the Demo account. |
| account_info | currency, balance, leverage; the login is masked (`*****678`) |
| tick / bars per symbol | bid/ask with a recent tick age (during market hours); broker suffixes such as `XAUUSD.a` are found automatically |
| positions / orders | counts read (an error is reported as such, never as 0) |

Exit code 0 means all checks passed. Outside market hours the tick age is large and is flagged as STALE. That is expected and not a failure of the integration.

The script only calls read functions (`initialize`, `terminal_info`, `account_info`, `symbol_info`, `symbol_info_tick`, `copy_rates_from_pos`, `positions_get`, `orders_get`, `shutdown`). `tests/test_windows_prep_scripts.py` checks that it contains no trading call.

## 8. Live read-only integration test

```powershell
$env:MT5_INTEGRATION = "1"
uv run pytest tests/test_mt5_integration.py -v   # account, symbols, symbol info, rates, ticks (read-only)
Remove-Item Env:MT5_INTEGRATION
```

## 9. Start the read-only gateway with the operator script

`scripts/windows/Start-TechiGateway.ps1` runs these checks:
- Windows x64, uv, Python and the MetaTrader5 package;
- `MAQ_GATEWAY_TOKEN` is set (the value is never printed);
- the terminal path exists;
- the bind address is loopback or private.

It then runs the read-only diagnostics and **stops if the account is not DEMO** (exit 2). Only after that does it start `maq-gateway`. It never opens firewall ports or port forwarding.

```powershell
# one-time: a random 32+ character token (the same value goes into the Mac's environment)
$bytes = New-Object byte[] 32; [System.Security.Cryptography.RNGCryptoServiceProvider]::new().GetBytes($bytes)
setx MAQ_GATEWAY_TOKEN ([Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+","-").Replace("/","_"))
# open a NEW PowerShell window, cd into the repository, then:

.\scripts\windows\Start-TechiGateway.ps1 -CheckOnly                      # all checks, no gateway
.\scripts\windows\Start-TechiGateway.ps1                                 # loopback; server offset auto-detected
.\scripts\windows\Start-TechiGateway.ps1 -ServerOffsetHours 2            # explicit offset (MetaQuotes-Demo winter)
.\scripts\windows\Start-TechiGateway.ps1 -BindAddress 100.x.y.z -ServerOffsetHours 2   # Tailscale address
```

**Trade-server time (Phase 2.5).** MT5 reports times in the trade server's zone
(MetaQuotes-Demo: UTC+2 in winter, UTC+3 in summer). The gateway converts them to UTC with
`-ServerOffsetHours`. The default `auto` infers the offset from live ticks of EURUSD, GBPUSD,
USDJPY and XAUUSD; on a **closed market (weekend) it cannot**, so it starts with 0 and reports
the offset as *unverified*. In that case pass the number explicitly. With a wrong offset the
dashboard shows quotes as **UNAVAILABLE ("ahead of UTC")**, withholds their prices and suggests
the right value — they are never shown as fresh, and real AI analysis refuses them.

If PowerShell blocks the script, unblock it for this session only: `powershell -ExecutionPolicy Bypass -File .\scripts\windows\Start-TechiGateway.ps1 -CheckOnly`.

On start-up the gateway prints `DEMO account *****123 on <server>; read-only, writes locked`. If it prints `Refusing to serve: … REAL account`, stop: log the terminal into the Demo account first.

Prove that writes are refused, in a second PowerShell window:

```powershell
curl.exe -s -X POST http://127.0.0.1:8765/orders -H "Authorization: Bearer $env:MAQ_GATEWAY_TOKEN" -H "Content-Type: application/json" -d "{\"client_order_id\":\"maq-test-1\",\"symbol\":\"EURUSD\",\"side\":\"BUY\",\"volume\":0.01,\"sl\":1.0}"
# expected: HTTP 403 {"error":"execution_locked","codes":["phase_lock", ...]}
curl.exe -s http://127.0.0.1:8765/status -H "Authorization: Bearer $env:MAQ_GATEWAY_TOKEN"
# expected: "account_kind":"demo","account_allowed":true,"login_masked":"*****123","execution":"locked"
```

Check in the MT5 terminal's **Journal** and **Experts** tabs that no trade request appears.

## 9a. Everything on this Windows PC (single host)

With the gateway running in its own window (loopback, the default):

```powershell
.\scripts\windows\Start-TechiDashboard.ps1          # API on 127.0.0.1:8000 + dashboard on 127.0.0.1:5173
.\scripts\windows\Start-TechiDashboard.ps1 -Built   # or: build once, the API serves it on 127.0.0.1:8000
```

The script points the API at `http://127.0.0.1:8765` for its own process (unless
`MAQ_GATEWAY_URL` is set), checks the token without printing it, upgrades the database and
never enables paid analysis. **System Health → Connection map** should read *Everything on one
machine*, with the backend and gateway both reported as Windows.

## 9b. Or: connect a backend on another machine (e.g. a Mac)

Pick one private connection: **Tailscale** (recommended), an **SSH tunnel**, or **LAN with TLS**. Each is set out step by step in [mac-windows-network.md](mac-windows-network.md). The token must be identical on both machines.

On the Mac:

```bash
export MAQ_GATEWAY_URL=http://100.x.y.z:8765      # or http://127.0.0.1:8765 through an SSH tunnel
export MAQ_GATEWAY_TOKEN='<same token>'
uv run maq-api serve                              # then: cd dashboard && npm run dev
```

Check the following in the dashboard:

- **System Health → Run diagnostics**: every step OK. Account type: `DEMO`. Market data: `XAUUSD → <broker symbol>` with a fresh quote during market hours.
- **System Health → Connection map**: terminal, gateway, backend and dashboard all green, and the subtitle reads *Backend and gateway on different machines*.
- **System Health → Build**: the commit and branch the API is running (UNKNOWN only without git metadata).
- **Trading Monitor**:
  - broker `Connected` and DEMO account metrics, each value labelled **DEMO**;
  - broker symbols and symbol specifications;
  - quotes FRESH (market hours) or MARKET CLOSED (weekend); STALE means the feed stalled while the market should be open; UNAVAILABLE "ahead of UTC" means a wrong server offset.
- **Overview**: the DEMO account card, latest prices, and the top bar showing **TRADING EXECUTION: DISABLED** and **API CONNECTED**.
- Stop the gateway (Ctrl+C). The broker becomes `Disconnected`, with the failure count and next-retry time shown. Positions become *unknown* (not empty), and quotes turn STALE. Start it again and it reconnects.

## 9c. Optional: AI analysis against the Demo data

- **Free:** run **AI Agents → Operator analysis → Offline simulation**. With the gateway connected it uses historical DEMO bars (labelled with their freshness); otherwise synthetic bars. No provider is called, and the result is labelled **SIMULATED** and kept out of provider statistics.
- **Paid (needs explicit approval):** follow [ai-analysis.md](ai-analysis.md). Set `MAQ_API_ENABLE_PAID_ANALYSIS=1` on the machine running the API, then confirm each run with its one-time code. It needs FRESH quotes, so run it during market hours. Report it as *pending* until it has actually been run.

## 10. Optional: one dry-run analysis cycle (costs AI tokens)

Only with explicit approval, because this calls the configured AI providers:

```powershell
uv run python scripts/run_loop.py --max-cycles 1     # dry run: nothing is sent to MT5
```

The cycle file lands in `logs/cycles/` and appears in the dashboard within `MAQ_API_INGEST_POLL_SECONDS` (default 30 s), or immediately via System Health → *Re-read engine output*. `run_loop.py --live` must refuse to start (exit code 2).

## 11. What to send back

- `reports/alignment-*.json` and the `--compare` output
- `reports/mt5_diag.json` (also written by `Start-TechiGateway.ps1`)
- the dashboard's gateway diagnostics result (System Health), as a screenshot or the JSON from `/api/v1/gateway/diagnostics`
- the `pytest` summary lines from steps 6 and 8
- screenshots of the Trading Monitor (connected and disconnected)

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `MT5 initialize failed: (-6, 'Terminal: Authorization failed')` | The terminal is not logged in. Log in to the Demo account in the terminal first. |
| `terminal path not found` | Set `MAQ_TOOL__MT5__TERMINAL_PATH` and open a new terminal. |
| Tick age of hours | The market is closed (weekend), or the symbol is not subscribed. Check Market Watch. |
| Times off by 2–3 h | Pass `--server-offset-hours` to `maq-gateway` (server time minus UTC). |
| Dashboard shows `Error` for the broker | Wrong `MAQ_GATEWAY_TOKEN`. It must be identical for the gateway and the API. |
| `account type REAL` / exit code 2 / gateway exit 3 | Stop. Log the terminal into the Demo account. REAL and CONTEST accounts are never eligible. |
| Dashboard shows `rejected` | The gateway reports a non-DEMO account (HTTP 423); nothing from it is kept. Switch the terminal to the Demo account. |
| `gateway URL refused` on the Mac | `MAQ_GATEWAY_URL` is public or plain HTTP to a hostname; use a private IP, Tailscale, an SSH tunnel or https://. |
| Gateway refuses to start: "listens on every interface" | Use `-BindAddress 127.0.0.1` or this PC's Tailscale/LAN address, never 0.0.0.0. |
