# Operator-controlled AI analysis (Phase 2.5)

**Audience:** the operator who runs AI analysis from the dashboard.

> **AI analysis is not trading authorization.** A run records agent recommendations, the fusion decision and the risk evaluation. Nothing is sent to a broker: broker writes stay locked in code (`maq_core.safety`). A risk **approval** is not an execution permission either: every result carries `execution_permitted: false`.

## Modes

| Mode | Calls | Cost | Market data | Results labelled |
|---|---|---|---|---|
| **Offline simulation** | none (deterministic simulated agents) | free | **historical DEMO bars** when the gateway is connected (whatever their freshness, labelled), otherwise **synthetic bars** (origin `synthetic`) | **SIMULATED** everywhere; stored with `simulated = true`; excluded from every provider statistic and from "signals today" |
| **Research** | each selected research agent once | may cost money | live DEMO data that is **FRESH**, with current bars — otherwise refused before any provider is called | DEMO, real providers |

What simulation results are *not*:

- **not real AI**: no provider is called;
- **not calibrated confidence**: the number is a momentum heuristic, shown as *heuristic*;
- **not independent consensus**: every simulated agent reads the same bars with the same rule, so their agreement means nothing about model consensus;
- **not counted**: provider success rates, latency, last success and the overview's daily counts use real runs only.

The trading-department agent is not available for operator runs: it needs MT5 tools on the Windows machine.

## Market data rules (research)

A research run is refused (HTTP 409 `no_data`, nothing sent) unless:

1. the gateway is connected to a **DEMO** account;
2. the instrument's quote is **FRESH**: younger than its limit (`MAQ_API_STALE_SECONDS`, scaled per asset class, or `MAQ_API_STALE_SECONDS_MAP`). `STALE`, `MARKET CLOSED` and `UNAVAILABLE` quotes are refused;
3. the last completed bar of the chosen timeframe opened at most two periods ago;
4. no timestamp is in the future (a wrong trade-server offset on the gateway).

All times are UTC. MT5 reports the trade server's local time; the gateway converts it with
`--server-offset-hours` (MetaQuotes-Demo: 2 in winter, 3 in summer, or `auto` while the market
is open). The run's provenance records the quote time, its age, the freshness verdict and the
bar range that was analysed.

## Turning research runs on (server-side, once)

1. Configure provider access on the machine that runs `maq-api`:
   - a CLI agent must be on `PATH` and signed in;
   - DeepSeek needs `NVIDIA_API_KEY` in the API's environment, or an account in Settings → AI Providers.
   - NVIDIA (the fifth agent, v03.25.0) needs an account in Settings → AI Providers; there is no environment variable for it.
     Enabling it asks for the basis of use (a subscription that allows production, or evaluation only) and for the acceptance of
     the data handling: NVIDIA's trial terms (version 2025-09-19) allow testing and evaluation only, let NVIDIA log prompts and
     answers and use them to improve its products, and forbid confidential or personal data. What is sent: bars, quotes, levels
     and the PAPER account figures; never a login, a key or a broker account number.
2. Check readiness without spending tokens: **AI Agents → Check connectivity (free)**. Each dimension is reported separately:

   | Dimension | Codex CLI | Claude Code CLI | Gemini CLI | NVIDIA NIM (DeepSeek) |
   |---|---|---|---|---|
   | Installed | `codex --version` | `claude --version` | `gemini --version` | n/a |
   | Signed in | `codex login status` (local) | **UNVERIFIED** (no free check; hints if a key/sign-in file exists) | **UNVERIFIED** (same) | 401/403 → no; 200 → **UNVERIFIED** (the catalogue answers without a valid key) |
   | Reachable | unauthenticated GET `api.openai.com` | GET `api.anthropic.com` | GET `generativelanguage.googleapis.com` | `GET /models` |
   | Model accessible | UNVERIFIED | UNVERIFIED | UNVERIFIED | listed → UNVERIFIED, not listed → no |

   `--version` never counts as sign-in. No probe sends a prompt or credentials (except the NVIDIA key in the `/models` header). A dimension that a free check **disproved** (not signed in, key rejected, unreachable, model not listed) makes the agent unselectable for research; UNVERIFIED does not block, it is shown.
3. Accept the possible provider costs, then start the API with:

   ```bash
   export MAQ_API_ENABLE_PAID_ANALYSIS=1        # Windows: $env:MAQ_API_ENABLE_PAID_ANALYSIS = "1"
   uv run maq-api serve
   ```

   The dashboard cannot set this switch.

## Each paid run needs its own confirmation

1. On **AI Agents → Operator analysis**, choose the instrument, timeframe, mode and agents, then select *Request paid analysis…*. The request is stored and **no provider is called yet**. Each submission carries an idempotency key: a double click or a network retry returns the same request (`replayed: true`) instead of creating a second one.
2. A dialog shows:
   - the number of paid calls and each provider's timeout;
   - the cost estimate, if you entered per-call estimates under **Settings → AI analysis preferences**;
   - a **one-time code**, valid for 10 minutes. Only its hash is stored, and a replayed request never shows it again.
3. Type the code and tick the cost acknowledgement, then select *Confirm and run*. Market data is checked at this moment (see above). The code works once; a second confirm is refused. You can also discard the request.
4. The run is claimed atomically (`queued → running` in one database update), so it runs at most once. It calls each selected agent **exactly once**:
   - **no automatic retries**: SDK retries are off;
   - no JSON "repair" call, no tool loops;
   - **one timeout per provider**: the CLI timeout from `config/model_config.yaml` (180 s for DeepSeek), overridable with `MAQ_API_PROVIDER_TIMEOUTS=claude=120,deepseek=90`;
   - **isolation**: each call runs in its own thread with its own copy of the snapshot; a failing, hanging or malformed provider is recorded (`error` / `timeout` / invalid output) and the others still run.
5. Fusion and the risk guards run. A fusion or risk failure keeps the agent results (state `partial`). The result appears under **Analysis history**, **Signals & Fusion** and the run detail page.

Only one run can be queued or running at a time.

### If the API stops mid-run

At the next start-up, a request left `queued` or `running` becomes **`interrupted`**. It is never resumed — resuming could call and charge a provider again. The record names any call that was in flight (its outcome, and whether it was billed, is unknown). Create a new request if you still want the analysis.

## The result page

- **SIMULATED** banner for simulated runs; **Analysis only — not an execution permission** on every run.
- **Agent votes**: a weighted bar (fusion weights when recorded) and each agent's vote and confidence; agents that failed are listed separately.
- **Fusion explanation**: the votes, the directional score against the BUY/SELL thresholds, the share of weight supporting the decision and the regime-agreement rule.
- **Risk decision**: the outcome and each risk note in plain language (daily loss limit, exposure unknown, missing stop, …).
- **Provenance**: market data (live DEMO / historical DEMO / synthetic, freshness, quote time, bars), each provider call (provider, timeout, latency, status, number of calls = 1), SHA-256 of the fusion/risk/model config, the code build, confirmation time and cost acknowledgement.

## What is stored

| Stored | Never stored |
|---|---|
| request lifecycle and idempotency key | prompts |
| per-agent result and rationale (redacted) | API keys (redacted from errors too) |
| latency, timeouts and errors | account logins |
| tokens and cost estimate | the confirmation code itself |
| fusion and risk decisions, thresholds and weights | |
| provenance: data, calls, config hashes, code build | |

Market snapshots sent to providers contain balances and quotes, but no account login.

## API (for scripts)

```bash
curl -s localhost:8000/api/v1/analysis/config
curl -s -X POST localhost:8000/api/v1/analysis/requests -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: my-script-0001' \
  -d '{"instrument":"XAUUSD","timeframe":"M15","mode":"offline_simulation","agents":["gpt","claude"]}'
# research: POST /api/v1/analysis/requests/{id}/confirm  {"confirmation_code":"…","acknowledge_costs":true}
curl -s 'localhost:8000/api/v1/analysis-runs?kind=real'          # real runs only (also: kind=simulated)
```
