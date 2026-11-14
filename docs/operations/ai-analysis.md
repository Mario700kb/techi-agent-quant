# Operator-controlled AI analysis (Phase 2)

**Audience:** the operator who runs AI analysis from the dashboard.

> **AI analysis is not trading authorization.** A run records agent recommendations, the fusion decision and the risk evaluation. Nothing is sent to a broker: broker writes stay locked in code (`maq_core.safety`).

## Modes

| Mode | Calls | Cost | Market data | Results labelled |
|---|---|---|---|---|
| **Offline simulation** | none (deterministic simulated agents) | free | live DEMO data if the gateway is connected, otherwise synthetic bars | FIXTURE / SIMULATED (excluded from agent statistics) |
| **Research** | each selected research agent once | may cost money | live DEMO data only (refused when unavailable or stale) | DEMO |

The trading-department agent is not available for operator runs: it needs MT5 tools on the Windows machine.

## Turning research runs on (server-side, once)

1. Configure provider access on the machine that runs `maq-api`:
   - a CLI agent must be on `PATH` and signed in;
   - DeepSeek needs `NVIDIA_API_KEY` in the API's environment.
2. Check connectivity without spending tokens: **AI Agents → Check connectivity (free)**. This runs `<cli> --version` and the NVIDIA `/models` listing. "Available: Yes" for a CLI means it runs; it does not prove the CLI is signed in.
3. Accept the possible provider costs, then start the API with:

   ```bash
   export MAQ_API_ENABLE_PAID_ANALYSIS=1
   uv run maq-api serve
   ```

   The dashboard cannot set this switch.

## Each paid run needs its own confirmation

1. On **AI Agents → Operator analysis**, choose the instrument, timeframe, mode and agents, then select *Request paid analysis…*. The request is stored and **no provider is called yet**.
2. A dialog shows:
   - the number of paid calls;
   - the cost estimate, if you entered per-call estimates under **Settings → AI analysis preferences**;
   - a **one-time code**, valid for 10 minutes. Only its hash is stored.
3. Type the code and tick the cost acknowledgement, then select *Confirm and run*. The code works once. You can also discard the request.
4. The run calls each selected agent **exactly once**:
   - **no automatic retries**: SDK retries are off;
   - no JSON "repair" call;
   - no tool loops.

   A provider failure or timeout is recorded with its redacted error, and is not retried.
5. Fusion and the risk guards run. The result appears under **Analysis history**, **Signals & Fusion** and the run detail page, with its duration, data source and age, tokens (when the provider reports them) and cost estimate.

Only one run can be queued or running at a time.

## What is stored

| Stored | Never stored |
|---|---|
| request lifecycle | prompts |
| per-agent result and rationale (redacted) | API keys |
| latency and errors | account logins |
| tokens and cost estimate | the confirmation code itself |
| fusion and risk decisions | |
| data source and freshness | |

Market snapshots sent to providers contain balances and quotes, but no account login.

## API (for scripts)

```bash
curl -s localhost:8000/api/v1/analysis/config
curl -s -X POST localhost:8000/api/v1/analysis/requests -H 'Content-Type: application/json' \
  -d '{"instrument":"XAUUSD","timeframe":"M15","mode":"offline_simulation","agents":["gpt","claude"]}'
# research: POST /api/v1/analysis/requests/{id}/confirm  {"confirmation_code":"…","acknowledge_costs":true}
```
