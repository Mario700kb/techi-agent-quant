# ADR-0021: Automated execution of approved ensemble signals on the MT5 DEMO account

> Renumbered 2026-11-25 from the draft number 0019: ADR-0019 (market-only research) and ADR-0020 (single-MT5
> Strategy Router) were assigned meanwhile. Content unchanged.

- Status: **Proposed** (2026-11-18). The operator chose "fully automatic on DEMO" on 2026-11-18.
  Acceptance authorizes the **implementation with every lock still closed**. Lifting the locks
  (step 3 below) is a separate, explicit operator approval.
- Date: 2026-11-18
- Builds on:
  - ADR-0010 and its Amendment 1 draft (mode locks and origins);
  - ADR-0012 Amendment 1 draft (gateway write checks);
  - ADR-0016 Rev. 2 / D-60 (MT5 under Wine);
  - ADR-0018 (UI-managed credentials, reauth window);
  - R5-H3-D (the defences behind the locks);
  - the fusion quorum (2026-11-18).
- Amends on acceptance: ADR-0010 Amendment 1, "automated DEMO (strategy) not proposed to be
  enabled in R5". It becomes enable-able for the DEMO account under this ADR.

## Context

- **What exists.** Real AI analyses run on demand and produce a fused, risk-checked signal.
  Since 2026-11-18, an approved BUY/SELL opens a PAPER position.
- **The operator's request.** Send approved signals to the MT5 **DEMO** account automatically,
  so results come from the broker, not from a simulation.
- **What is already in place.**
  - `require_broker_write` with the master lock and the two mode constants (all closed);
  - `WriteOrigin` (`ai` always refused);
  - the gateway's write routes, refused today (403);
  - the fresh account check before a write (`AccountGuard.fresh`, `Mt5Broker._confirm_account`);
  - the gateway-local `ExecutionPolicy` (DEMO account allowlist, symbol allowlist, maximum
    volume per order);
  - the gateway kill switch (absent configuration means writes are refused);
  - `OrderManager`: persist before send, idempotency, unknown outcomes block new orders;
  - `RiskKernel`: stop loss required, minimum lot, sizing;
  - daily and drawdown guards.
- **Evidence so far is thin.** A few real analyses and one PAPER position. This is a DEMO
  account: no money is at risk. The risk is a defect producing unwanted DEMO orders, and wrong
  conclusions drawn from them.

## Decision (proposed)

### 1. Scope

- **Account.** The DEMO account only: the one **active** account of Settings → MT5 Accounts.
  The gateway allowlists it by trade server and login. REAL, CONTEST and unknown accounts stay
  refused at every layer, and there is no constant for live trading.
- **Orders.** Market orders only, on the symbols of the policy allowlist (default: the
  monitored instruments). Every order carries a stop loss; the take profit is optional.
  - No pending orders.
  - No modification.
  - No trailing stop.
  - No hedging: at most one position per instrument.
- **Lock.** `MANUAL_DEMO_WRITES_ENABLED` stays `False`. This ADR does not add manual tickets.

### 2. Who sends: a deterministic signal executor (origin `strategy`)

- **The executor.** A new api component, `services.signal_executor`, turns an **approved
  ensemble decision** into an order request. It is code, not a model:
  - the input is a completed **real** analysis run whose final signal is BUY/SELL after the
    fusion quorum (at least 2 agreeing agents, regime agreement) and the risk layer;
  - the volume comes from the risk budget (`per_trade_risk` of the DEMO balance, read fresh)
    and the stop distance, floored to the lot step and capped by the policy. A model-proposed
    volume can only shrink it (the existing `size_order` rule).
  - the order origin is `strategy`.
- **Origin `ai`.** Raw model output is never an order and stays refused under every
  combination of constants.
- **Sizing is checked, never trusted from one field (precondition, 2026-11-18).** The terminal
  reported a tick value of 0.1 for XAUUSD, where the 100 oz contract gives 1.0; a "1 %" PAPER
  position was sized at ~9 %. The executor uses the same checks as PAPER trading
  (`services.signal_paper.checked_tick_value`):
  - the tick value is recomputed from `tick_size × contract_size`, divided by the price for
    USD-base pairs;
  - when the reported value differs by more than 10 %, the larger of the two is used (the smaller
    volume) and the order records it (operator decision 2026-11-18);
  - sizing always uses the larger of the two values and rounds the lot down; after sizing, the
    loss at the stop is recomputed from the contract size; **1 % is an absolute limit for the
    planned loss** (no tolerance; a hard cap in code). Exit slippage is recorded separately.
- **Three-way risk check with MT5's own calculation (precondition, operator approval
  2026-11-18).** Before every order, the loss at the stop is computed three ways:
  - from the checked tick value;
  - from `tick_size × contract_size`;
  - by the terminal itself with `order_calc_profit` (read-only, no order; the symbol
    diagnostics of 7b9c718 showed it for XAUUSD: 1.00 per 0.01 lot per 1.00, while the
    `trade_tick_value` field says 0.1).

  The order is sent only when the three agree within 10 % and the largest stays within 1 % of
  the balance.
- **Stop units and minimum stop distance (precondition, 2026-11-18).** The prompt states the
  pip unit (`stop_units`: pip size, spread, ATR(14), minimum stop). The executor refuses a stop
  closer than `max(5 × spread, 0.5 × ATR(14))` of the analysed timeframe, the same rule as
  PAPER trading (`services.stops`), and also the broker's stop level. ATR comes only from
  completed bars of the analysed timeframe; missing or no longer current bars at the moment of
  sending refuse the order. The stop is placed from the entry price of that moment (ask for BUY,
  bid for SELL) and its distance is checked then. Each order records the spread and ATR at
  entry, the proposed and minimum stop distance, the risk at the stop and the exit slippage.
- **Idempotency.** `client_order_id` is derived from the run id, so one run gives at most one
  order, also after retries or restarts.
- **Guards before sending.** All of these must hold:
  - the signal is at most `max_signal_age_seconds` old (default 120 s) when it is sent;
  - the quote is FRESH;
  - no unresolved order exists (`OrderOutcomeUnknown`);
  - the instrument has no open position in the same direction;
  - the daily order limit is not reached (default 5 a day, configurable, hard cap 20);
  - the concurrent position limit (`risk_config.yaml`) is not reached;
  - the daily loss limit and the 50 % drawdown stop are not hit;
  - the panel switch is ON;
  - the kill switch is released.
- **Opposite signal.** An approved opposite signal closes the open position first (a
  risk-reducing write), then opens the new one.
- **Time limit.** When the signal's `ttl_minutes` passes (default 4 h, at most 24 h), the
  executor closes the position at market (a risk-reducing write). Stops and targets sit at the
  broker, so they work even when the api is down.

### 3. Locks, switches and credentials

- **Code constants.** `BROKER_WRITES_LOCKED = False` and `AUTO_DEMO_WRITES_ENABLED = True`, in
  **one separate, reviewed commit**, made only after the implementation and its tests are
  accepted and the operator explicitly approves turning them on. Until then everything below is
  built and tested behind closed locks (the `unlocked_boundary` test fixture).
- **Panel switch "Automated DEMO trading" (Settings).** ON/OFF, default **OFF**. It works like
  the paid-analysis switch:
  - the code constants are the ceiling;
  - turning it ON needs the admin reauth;
  - every change is audited;
  - turning it OFF needs no code and takes effect at once for new orders.
- **Kill switch.**
  - The gateway runs with `--kill-switch-file`. A new admin route on the gateway
    (`POST /admin/kill-switch`, admin token) engages or releases it.
  - The dashboard shows a red "Stop trading" button. **Engaging** needs only the session.
    **Releasing** needs the reauth.
  - Engaged means no new orders and no modification; closing stays possible, as today.
  - The legacy file kill switch (`maq kill-switch`) also stops the executor.
- **Per-origin gateway credential (H3D-8).**
  - A separate **write token** (`techi_gateway_write_token`, two file copies: api 10001, mt5
    10003). It differs from the read token and the admin token.
  - The gateway derives the origin from the token: the write token means `strategy`. The read
    token can never write, and an origin field in the body cannot raise its rights.
- **Execution policy (gateway-local, a file on the mt5 volume).** It holds:
  - the DEMO account allowlist (server + login of the active account; written by the api through
    the admin route when an account is activated);
  - the symbol allowlist;
  - `max_volume_per_order` (default 1.0 lot).

  Without a policy, every write is refused.

### 4. Defence in depth (each layer refuses on its own)

| Layer | Refuses when |
|---|---|
| Executor (api) | not a real, approved, fresh signal; limits reached; panel switch OFF; kill switch engaged; unresolved order |
| `require_broker_write` (api, adapter, gateway) | locks closed; origin `ai`; not DEMO; no stop loss or volume; account not allowlisted |
| `OrderManager` | duplicate `client_order_id`; unknown outcome pending; limits counted from the log |
| Gateway | wrong token for writes; kill switch engaged or unreadable; no policy; symbol or volume outside the policy; the account read fresh is not the allowlisted DEMO |
| MT5 adapter | the account read fresh right before `order_send` is not DEMO or not allowlisted |
| Database | an active broker account is DEMO (check constraint, ADR-0018) |

### 5. Visibility

- **Events.** Every order, refusal, fill, close and unknown outcome is an event in the
  hash-chained log and on the dashboard.
- **Trading Monitor.** A section "Automated DEMO orders" shows, for each order:
  - the run that caused it;
  - the order request;
  - the gateway's answer;
  - the broker ticket;
  - the result.
- **Paper trading continues alongside**, so broker and simulated results can be compared.

## Implementation plan (each step reported; nothing is turned on before step 4)

1. **Gateway.**
   - the write token;
   - origin from the token;
   - `POST /admin/kill-switch`;
   - `PUT /admin/policy` (the allowlist from the api);
   - `--kill-switch-file` and `--execution-policy` in the supervisor.

   Tests: wrong token refused; body origin ignored; kill switch; policy.
2. **api.**
   - `services.signal_executor` with all guards;
   - `OrderManager` persistence for gateway orders;
   - TTL and opposite-signal closes;
   - the panel switch and the kill-switch buttons;
   - the dashboard section.

   Tests run with the simulated terminal, the closed locks (every path refused) and
   `unlocked_boundary` (every guard still refuses on its own).
3. **Deployment with the locks still closed.** New images, the write token and the gateway
   configuration. Verified live: everything is refused, and the switches and kill switch work.
4. **Turning on (separate approval).** The constants commit, a review, the deployment, the panel
   switch ON, and one supervised analysis with a small policy volume (e.g. 0.01 lot) before the
   normal limits.

## Consequences

- **Positive:**
  - real DEMO execution results (fills, slippage, spread, swaps);
  - a full audit trail;
  - the path to any later decision is tested end to end.
- **Negative:**
  - the largest change to the safety model so far;
  - more code that can fail;
  - automated orders on a thin evidence base; on DEMO, this is a learning cost, not a financial
    loss.
- **Residual risk (accepted for DEMO):**
  - a defect that sends orders within the policy limits;
  - mitigated by the daily order limit, the maximum volume, the kill switch, the panel switch
    and the DEMO-only checks at four layers.
- **Not authorized by this ADR:**
  - REAL accounts;
  - manual tickets;
  - pending or modified orders;
  - raising the hard limits in `maq_core/config/limits.py`;
  - turning the locks on without the separate approval of step 4.
