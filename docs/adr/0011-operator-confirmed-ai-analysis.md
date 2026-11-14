# ADR-0011: Operator-confirmed AI analysis with one call per agent

- Status: Accepted (2026-11-14, TECHI Agent Quant Phase 2)
- Date: 2026-11-14

## Context

The operator wants to run the research agents from the dashboard. Provider calls can cost money. The legacy agents also multiply calls silently:
- the OpenAI SDK retries twice by default;
- DeepSeek's JSON "repair" makes a second call;
- tool loops iterate.

AI output must never be treated as permission to trade.

## Decision

- **Two modes.** `offline_simulation` uses deterministic simulated agents (free, labelled, excluded from agent statistics). `research` uses real providers.
- **Research needs three explicit steps:**
  1. a server-side switch (`MAQ_API_ENABLE_PAID_ANALYSIS=1`) that the dashboard cannot set;
  2. a request, which calls nothing;
  3. a confirmation with a one-time code (10-minute expiry, single use, only its SHA-256 stored) and an explicit cost acknowledgement.
- **Each confirmed run calls every selected agent exactly once.** `max_retries=0`, repair off, tool calls off. Failures are recorded and redacted, never retried. One run at a time.
- **Market data comes from the read-only DEMO gateway only.** Unavailable or stale data refuses a research run. Logins are never put into snapshots.
- **Results are stored like engine cycles** (`source=operator`), with fusion and risk evaluation. The service imports no executor. Broker writes stay locked.
- **The trading-department agent is excluded** from operator runs, because it needs MT5 tools on Windows.

## Consequences

- No surprise costs from retries. A provider hiccup produces a partial run, not extra charges.
- Live-provider runs cannot be exercised in CI; they are tested with injected agents and reported as pending until the operator runs one.
- Cost figures are operator-entered estimates per call. Real billing still comes from each provider's console.
