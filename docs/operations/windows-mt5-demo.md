# Windows MT5 Demo test procedure (Phase 1)

**Audience:** the operator of the Windows x64 test machine.
**Goal:** prove that the Phase 1 code reads market and account data from an MT5 **Demo** account, and that it cannot send, close or modify anything, on a machine with a real terminal.

> **Trading stays OFF.** Phase 1 locks every broker write in code (`maq_core.safety.BROKER_WRITES_LOCKED`). No step below sends an order. Do not change that constant, do not run `run_loop.py --live` (it refuses to start), and do not log the terminal into a REAL or CONTEST account.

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

## 9. The gateway and the dashboard against the Demo account

Terminal 1 starts the gateway, which serves the MT5 terminal over HTTP. Its write routes answer `403 execution_locked`.

```powershell
setx MAQ_GATEWAY_TOKEN "<random string, 32+ characters>"   # new terminal afterwards
uv run maq-gateway --server-offset-hours 2                 # 127.0.0.1:8765; offset = server time minus UTC
```

Terminal 2 starts the API:

```powershell
$env:MAQ_GATEWAY_URL = "http://127.0.0.1:8765"
uv run maq-api serve                                        # http://127.0.0.1:8000
```

Terminal 3 starts the dashboard (or `npm run build` once; the API then serves it at http://127.0.0.1:8000):

```powershell
cd dashboard; npm ci; npm run dev                           # http://127.0.0.1:5173
```

Check the following in the dashboard:

- **Trading Monitor**: broker `Connected`, account badge **DEMO**, quotes for XAUUSD/EURUSD marked FRESH during market hours. Instruments the broker does not offer show UNAVAILABLE.
- The top bar always shows **TRADING EXECUTION: DISABLED**.
- **System Health → MT5 Gateway**: `connected`, and the gateway reports `execution locked`.
- Stop the gateway (Ctrl+C). Within one poll the dashboard shows `Disconnected`, positions become *unknown* (not empty), and kept quotes turn STALE. Start it again and it recovers.

Prove that the gateway refuses writes:

```powershell
curl.exe -s -X POST http://127.0.0.1:8765/orders -H "Authorization: Bearer $env:MAQ_GATEWAY_TOKEN" -H "Content-Type: application/json" -d "{\"client_order_id\":\"maq-test-1\",\"symbol\":\"EURUSD\",\"side\":\"BUY\",\"volume\":0.01,\"sl\":1.0}"
# expected: {"error":"execution_locked","codes":["phase_lock", ...], ...}  (HTTP 403)
```

Check in the MT5 terminal's **Journal** and **Experts** tabs that no trade request appears.

## 10. Optional: one dry-run analysis cycle (costs AI tokens)

Only with explicit approval, because this calls the configured AI providers:

```powershell
uv run python scripts/run_loop.py --max-cycles 1     # dry run: nothing is sent to MT5
```

The cycle file lands in `logs/cycles/` and appears in the dashboard within `MAQ_API_INGEST_POLL_SECONDS` (default 30 s), or immediately via System Health → *Re-read engine output*. `run_loop.py --live` must refuse to start (exit code 2).

## 11. What to send back

- `reports/alignment-*.json` and the `--compare` output
- `reports/mt5_diag.json`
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
| `account type REAL` / exit code 2 | Stop. Log the terminal into the Demo account. REAL and CONTEST accounts are never eligible. |
