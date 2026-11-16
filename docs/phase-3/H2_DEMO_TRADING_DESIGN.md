# R5-H2-C — Manual DEMO Trading: Execution Architecture

- **Phase:** R5-H2 (design only). **`BROKER_WRITES_LOCKED = True` is unchanged.** No order
  route, no broker write and no unlock is implemented or proposed for this phase.
- **Date:** 2026-11-16 · **Baseline:** `73e8125`
- **Inputs:** findings H2-F01 … F09 and F13 (H2_ARCHITECTURE_AUDIT §10). All of them must be
  closed before any write is permitted.

---

## 1. Principles

1. **One boundary, more modes, still locked.** `maq_core.safety.require_broker_write` stays the
   only decision point. It learns the *mode* and *origin* of a request; it does not get a
   bypass.
2. **Persist the intent before sending; never send twice.** The PostgreSQL intent row commits
   before the gateway is called. A client order id is used at most once at the broker.
3. **A timeout is not a failure.** An unanswered send is `UNKNOWN` until the broker's own
   records prove otherwise, and then an **operator** resolves it. No automatic retry, ever.
4. **The server decides.** Client-side numbers (price, margin, risk) are display only. The
   server re-reads account, quote and spec and re-runs the risk kernel at submit time.
5. **Every layer checks again.** api, gateway and the `Mt5Broker` adapter each enforce DEMO,
   allowlists, caps and the lock. A miss in one layer is caught by the next (ADR-0010 §1).
6. **AI never sends.** No AI code path holds a session, the gateway token or an order service
   (H2_AI_DASHBOARD_DESIGN §9).

## 2. Execution modes and their separation

| Mode | Venue | Who decides an order | Broker contact | Gate in code | Status after H2 |
|---|---|---|---|---|---|
| **Paper** | `PaperBroker` / `services.paper` (in-process simulation) | strategy or operator | none | `Venue.PAPER` is allowed (`safety.py:157-158`) | IMPLEMENTED |
| **Manual DEMO** | MT5 DEMO account through the gateway | **the operator, one confirmed ticket at a time** | write | `MANUAL_DEMO_WRITES_ENABLED: Final = False` **and** `BROKER_WRITES_LOCKED` | DESIGN ONLY |
| **Automated DEMO** | MT5 DEMO | a strategy / the engine pipeline | write | `AUTO_DEMO_WRITES_ENABLED: Final = False` **and** the above | DESIGN ONLY, **stays disabled** |
| **Live** | REAL account | — | — | **no constant exists**; `account_real` is always refused (`safety.py:170-171`) | **Out of scope.** A REAL account needs a new ADR, a mandate and a separate programme |

Proposed change to `maq_core.safety` (for the ADR-0010 amendment; **not implemented**):

```python
BROKER_WRITES_LOCKED: Final = True            # master lock, unchanged; reviewed code change to lift
MANUAL_DEMO_WRITES_ENABLED: Final = False     # second lock, manual DEMO only
AUTO_DEMO_WRITES_ENABLED: Final = False       # third lock; not proposed to change in R5

class WriteOrigin(StrEnum):
    OPERATOR_TICKET = "operator_ticket"       # a confirmed dashboard ticket
    KILL_SWITCH = "kill_switch"               # flatten
    STRATEGY = "strategy"                     # engine pipeline / legacy loop
    AI = "ai"                                 # always refused, whatever the locks say
```

`WriteRequest` gains `origin`, `account_login_hash` and `account_server`.
`evaluate_write` adds these refusals:
- `origin_ai`: always;
- `mode_locked`: `OPERATOR_TICKET` while `MANUAL_DEMO_WRITES_ENABLED` is False; `STRATEGY`
  while `AUTO_DEMO_WRITES_ENABLED` is False;
- `account_not_allowlisted`: the login hash or server is not on the DEMO allowlist.

Lifting a lock is a **code change with review**, exactly as today. `tests/test_execution_lockdown.py`
must keep passing without the `simulated_broker_writes` fixture, and new tests assert that the
two new constants are `False`.

## 3. End-to-end flow

```
Dashboard ticket                                         (1) preview
  │ POST /api/v1/trading/orders/preview  ──────────────►  api: auth, permission trade_demo
  │                                                       read account / tick / spec via gateway
  │                                                       gateway POST /orders/check (order_check, read-only)
  │ ◄── preview {preview_id, quote, spread, margin, risk, checks, expires_at}
  │
  │ operator reviews, types confirmation, TOTP step-up   (2) confirm
  │ POST /api/v1/trading/orders  {preview_id, echo, confirm}  Idempotency-Key, X-CSRF-Token
  ▼
api ── tx1 (PostgreSQL, SERIALIZABLE) ─────────────────────────────────────────────
  │  session + step-up + CSRF + Origin             → 401/403
  │  kill switch (file + DB flag)                   → 423 kill_switch
  │  mode locks / boundary pre-check                → 403 execution_locked
  │  idempotency: UNIQUE(operator_id, key)          → 200 existing intent (no new send)
  │  rate limit (DB counts)                         → 429
  │  no UNKNOWN / RECONCILING intent on the account → 409 unresolved_order
  │  fresh account: kind=demo, server+login allowlisted → 423 account_not_allowed
  │  fresh quote FRESH (freshness.classify), deviation vs preview ≤ limit → 409 requote
  │  symbol allowlist, max volume, max exposure, SL/TP rules, risk kernel → 422 risk_rejected
  │  INSERT order_intents (status=READY, client_order_id), audit event; COMMIT
  ▼
api ── send (outside tx) ── POST gateway /orders  {client_order_id, …}
  ▼
gateway: bearer → gateway kill switch → fresh account_info (same worker thread)
         → DEMO + allowlist → symbol + volume caps → require_broker_write
         → Mt5Broker.submit (find_order first → order_check → order_send)
  ▼
broker DEMO trade server
  ▼
api ── tx2: record the response
  │   FILLED / PARTIALLY_FILLED / ACCEPTED (pending) / REJECTED → terminal or working status
  │   502 / timeout / connection error / 10012 / 10031          → UNKNOWN
  ▼
reconciler (only for UNKNOWN; never resends)
  │   find_order(client_order_id) · orders_get · history_orders_get · history_deals_get · positions_get
  │   found → settle (tx3, audit)   not found after grace → NOT_FOUND_PENDING_REVIEW → operator
  ▼
SSE /api/v1/stream: order_intent.updated, position.updated → dashboard
```

### 3.1 Intent state machine

```
DRAFT(preview) ─► READY ─► SENDING ─┬─► ACCEPTED ─► (PARTIALLY_)FILLED ─► (positions)
                                     ├─► FILLED
                                     ├─► REJECTED            (broker said no: final)
                                     └─► UNKNOWN ─► RECONCILING ─┬─► ACCEPTED/FILLED/REJECTED
                                                                  └─► NOT_FOUND_PENDING_REVIEW
                                                                        └─(operator)─► RESOLVED_NOT_EXECUTED
REFUSED  (api or gateway refused before any send: final; nothing went out)
EXPIRED  (preview older than its TTL: final)
```

- `SENDING` is written in tx1 together with `READY → SENDING`, **before** the HTTP call.
  After a crash, every `SENDING` row is treated as `UNKNOWN` at start-up (like analysis
  requests become `interrupted`, `analysis.py:405-436`), and it is **never** re-sent.
- `REJECTED` is reached only from a broker answer (`retcode` other than done / placed /
  unknown-outcome codes), never from a timeout.
- **Change to existing behaviour (fixes H2-F04):** `OrderManager._settle`
  (`packages/maq-engine/src/maq_engine/orders.py:418-447`) settles "broker has no record after
  60 s" as `REJECTED/NOT_FOUND`. Manual DEMO uses `NOT_FOUND_PENDING_REVIEW` instead, and only
  an operator moves it to `RESOLVED_NOT_EXECUTED`, after the dashboard shows the evidence:
  the lookups made, the terminal's connection state and the history window.

### 3.2 Unknown-execution handling

| Situation | What the api knows | Action |
|---|---|---|
| Connection refused **before** the request was written (httpx `ConnectError` on connect) | the gateway did not receive it | still `UNKNOWN`: the api cannot prove the connect failed before the body was sent through a proxy. Reconcile; normally settles fast |
| Read timeout / 502 / gateway `broker_unavailable` | the request may have reached the terminal | `UNKNOWN` → reconcile |
| `order_send` returned `None`, or retcode 10012 (timeout) / 10031 (no connection) | the terminal may have sent it | `UNKNOWN` (already raised as `BrokerConnectionError`, `mt5.py:684-697`) |
| Gateway answered 403 `execution_locked` / 423 | the gateway refused **before** the broker | `REFUSED` (final; `_refused_by_gateway`, `gateway.py:318-330`) |
| Gateway answered 409 `rejected` / 200 REJECTED | broker refused | `REJECTED` |

Reconciliation for one `UNKNOWN` intent:
1. Wait 2 s, then call `GET /orders/{client_order_id}` (gateway `find_order`, `app.py:336-341`).
   It checks open orders and the order history.
2. Additionally call `GET /positions` and `GET /trades/closed?since=<intent time − 1 min>`, and
   match on `magic` plus comment prefix (H2-F13). The gateway also returns its own
   `client_order_id → ticket` map, persisted on the prefix volume (WS-4).
3. Back-off 2, 5, 10, 30, 60 s, then every 60 s **while** the gateway reports
   `account_connected: true` and the terminal's `connected` flag. Lookups that fail
   (connection errors) **do not count** towards the grace period; this keeps the existing rule
   at `orders.py:433-435`.
4. Found → settle. Not found after **5 min of successful lookups** → `NOT_FOUND_PENDING_REVIEW`.
5. While any intent on the account is `UNKNOWN`, `RECONCILING` or `NOT_FOUND_PENDING_REVIEW`,
   **every new ticket on that account is refused** (409 `unresolved_order`).
6. A retry is a **new intent** with a new idempotency key, created by the operator after the old
   one is resolved. There is no "resend" button.

## 4. Required controls: where each is enforced

| Control | api | gateway | adapter / boundary | Notes |
|---|---|---|---|---|
| **DEMO-only account allowlist** | `demo_accounts` table: `(server, login_hash)` plus a label; the login itself is never stored in clear | gateway-local file `mt5_allowlist` (server, login) | `account_not_allowlisted` refusal | both lists must match; a mismatch is a CRITICAL event |
| **Broker server / account verification** | fresh `/account` + `/status` at submit (no cache) | **fresh `account_info()` in the same worker thread immediately before `order_send`**; refuse if `trade_mode != DEMO`, login or server changed (fixes H2-F02) | `account_kind` passed through (fixes H2-F03) | write routes get `demo_only` too (fixes H2-F01) |
| **Explicit manual confirmation** | preview → confirm with the echoed parameters; the confirm body must equal the preview's canonical hash; typed confirmation "BUY 0.10 EURUSD DEMO"; **TOTP step-up ≤ 5 min old** (D-44 pattern) | — | `origin=operator_ticket` | the confirmation is per ticket, never "remember me" |
| **Server-side risk validation** | `RiskKernel.evaluate` with a context built from fresh gateway data (as `ExecutionPipeline.build_context`, `pipeline.py:128-153`) | — | — | the client's volume can only shrink (existing sizing rule) |
| **Maximum volume** | `limits.max_volume_per_trade` (required for manual DEMO; `None` is refused) | `--max-volume` hard cap | kernel `volume` check | the lower value wins |
| **Maximum exposure** | **new kernel check `max_exposure`**: Σ \|notional\| of open positions plus this order, in account currency ÷ equity ≤ limit; also per symbol (fixes H2-F06) | — | — | margin cap `max_margin_usage` stays |
| **SL/TP validation** | SL required (kernel + boundary); correct side; distance within `min_stop_atr..max_stop_atr`; ≥ broker `stops_level`; TP optional, if present on the right side and `reward_risk ≥ min_reward_risk` | `order_check` | `missing_stop_loss` | no order without SL, including pending orders |
| **Symbol allowlist** | `trading_symbols` config (exact broker symbols, e.g. `EURUSD`, `XAUUSD`); the mandate becomes **required for DEMO** (`require_mandate_for_demo: true`) | gateway-local allowlist | `symbol` check | unknown symbol → 422 |
| **Idempotency keys** | `Idempotency-Key` header (UUIDv4 from the client, required); `UNIQUE(operator_id, idempotency_key)`; the same key with a different body → 422 `idempotency_mismatch` | the gateway dedupes by `client_order_id` (`mt5.py:381-384`) | — | the key is kept 30 days |
| **Duplicate-order protection** | at most one non-final intent per (account, symbol); a second identical ticket within 10 s needs an extra confirmation; the double-click guard is in the UI too | `find_order` before send | — | protects against two tabs |
| **Rate limiting** | DB-backed: ≤ 6 tickets/min and ≤ 60/day per operator; ≤ 10/min per account. In PostgreSQL, because the in-process limiter (`ratelimit.py`) resets on restart (fixes H2-F07) | ≤ 10 writes/min in-process (second layer) | — | 429 with `Retry-After` |
| **Kill switch** | `POST /api/v1/kill-switch/engage` (OPERATE, always allowed, no step-up); release only from the host CLI (`maq kill-switch release`) | **gateway-local kill switch file**: when present, every write route answers 423 (fixes H2-F08) | kernel `kill_switch` check | `flatten` mode uses `OrderManager.flatten` and is itself a write (also locked) |
| **Complete audit trail** | `order_intent_events` append-only + hash-chained, with UPDATE/DELETE/TRUNCATE triggers like `0004a` (fixes H2-F05) | gateway log of write attempts (no secrets) | refusal journal (`safety.py:195-221`) persisted through `add_refusal_listener` | anchor in the backup like `techi-<stamp>.anchor` |
| **Timeout / unknown state** | §3.2 | — | — | — |
| **Reconciliation before retry** | §3.2 steps 5–6 | — | — | — |

## 5. Data model (proposed migration `0006_demo_trading`; 0005 stays reserved for `config_center`)

| Table | Key columns | Notes |
|---|---|---|
| `demo_accounts` | `id`, `server`, `login_hash` (HMAC-SHA-256 with a server key), `login_masked`, `label`, `enabled`, `created_by`, `created_at` | allowlist; rows are disabled, never deleted |
| `order_previews` | `id`, `operator_id`, `account_id`, `params` (JSONB), `params_hash`, `quote`, `checks` (JSONB), `margin`, `risk_amount`, `expires_at` | short-lived; pruned after 7 days |
| `order_intents` | `id` (UUID), `client_order_id` (≤ 31, unique), `idempotency_key`, `operator_id`, `account_id`, `origin`, `symbol`, `side`, `order_type`, `volume`, `price`, `sl`, `tp`, `status`, `preview_id`, `risk_decision` (JSONB), `broker_order_id`, `position_id`, `created_at`, `updated_at` | `UNIQUE(operator_id, idempotency_key)`; partial unique index: one non-final intent per (account, symbol) |
| `order_intent_events` | `id`, `intent_id`, `seq`, `kind`, `from_status`, `to_status`, `details` (JSONB, redacted), `prev_hash`, `hash`, `at`, `actor` | append-only (triggers), hash-chained; no FK `SET NULL` |
| `execution_reports` | `id`, `intent_id`, `source` (send / reconcile / poll), `retcode`, `broker_comment`, `filled_volume`, `avg_price`, `raw` (JSONB, redacted), `at` | every broker answer, verbatim |
| `reconciliation_runs` | `id`, `intent_id`, `lookups` (JSONB), `result`, `at` | evidence for operator review |

The engine's SQLite `EventStore` stays for the legacy and local engine. For manual DEMO in the
cloud, PostgreSQL is the system of record (D-37), and it is covered by the age-encrypted backups
(D-38).

## 6. API contracts (proposed; none exists)

All routes are under `/api/v1`, need a session with TOTP, are classified in
`maq_api.permissions` with a new permission `trade_demo`, are added to `ALLOWED_WRITE_ROUTES`
where they are not GET, need `Origin` + `X-CSRF-Token`, and are covered by the route
classification test.

| Method + path | Permission | Purpose |
|---|---|---|
| `GET /trading/accounts` | read | allowlisted DEMO accounts, their link state, masked login, DEMO badge |
| `GET /trading/symbols` | read | allowlisted symbols with spec (digits, volume min/step/max, stops level, contract size) |
| `POST /trading/orders/preview` | trade_demo | validation and estimate; **no broker write** (gateway `order_check` is read-only) |
| `POST /trading/orders` | trade_demo + step-up | create and send one intent (§3) |
| `GET /trading/orders?status=&from=&to=` | read | intents with status and broker ids |
| `GET /trading/orders/{intent_id}` | read | one intent with events, reports and reconciliation evidence |
| `POST /trading/orders/{intent_id}/resolve` | trade_demo + step-up | operator resolution of `NOT_FOUND_PENDING_REVIEW` only |
| `POST /trading/orders/{intent_id}/cancel` | trade_demo + step-up | cancel a working (pending) order: itself an intent |
| `POST /trading/positions/{position_id}/close` | trade_demo + step-up | close (full or partial): itself an intent |
| `POST /trading/positions/{position_id}/modify` | trade_demo + step-up | SL/TP change: an intent, and the SL may not be removed |
| `POST /kill-switch/engage` | operate | engage `halt_new` (or `flatten`, which is also locked) |

`POST /trading/orders` request:

```json
{
  "preview_id": "6f1c…",
  "account_id": "acc_…",
  "symbol": "EURUSD",
  "side": "buy",
  "order_type": "market",
  "volume": 0.10,
  "price": null,
  "stop_loss": 1.08250,
  "take_profit": 1.09100,
  "max_deviation_points": 20,
  "confirmation": "BUY 0.10 EURUSD DEMO"
}
```

Headers: `Idempotency-Key: <uuid4>`, `X-CSRF-Token`. Responses:

| Status | Body `status` / `error` | Meaning |
|---|---|---|
| 201 | intent with `status: filled / accepted / partially_filled` | broker answered |
| 200 | the existing intent | same idempotency key, same body |
| 202 | intent with `status: unknown` | sent, answer missing; reconciling |
| 200 | intent with `status: rejected`, `broker_retcode`, `message` | the broker refused |
| 403 | `execution_locked` (`codes`: `phase_lock`, `mode_locked`, …) | **the only answer while the locks stand** |
| 409 | `unresolved_order`, `requote`, `duplicate_ticket` | — |
| 410 | `preview_expired` | preview older than 30 s |
| 422 | `risk_rejected` (with every failed check), `idempotency_mismatch`, `invalid` | — |
| 423 | `kill_switch`, `account_not_allowed`, `account_not_demo` | — |
| 429 | `rate_limited` | — |

New **gateway** routes (WS-4): `POST /orders/check` (read-only `order_check` and
`order_calc_margin`), `GET /orders/map/{client_order_id}` (the persisted ticket map). The write
routes get `demo_only` and the fresh account check.

## 7. Failure handling summary

| Failure | Outcome | Operator sees |
|---|---|---|
| gateway unreachable at preview | preview refused (`gateway_unavailable`) | ticket disabled, link state |
| quote stale / market closed | preview or confirm refused | "no fresh price" with the freshness class |
| price moved beyond deviation between preview and confirm | 409 `requote` | new preview required |
| api crashes after tx1, before send | the intent is `SENDING` → `UNKNOWN` at start-up → reconcile | the reconciliation banner |
| api crashes after the broker filled, before tx2 | same; the reconciler finds the fill | the fill, flagged "settled by reconciliation" |
| gateway restarts mid-send | `UNKNOWN`; the gateway's ticket map and `find_order` settle it | same |
| terminal disconnected | write routes answer 502 → `UNKNOWN` only if sent; preview refused | link state |
| DB unavailable | no tx1 → nothing is sent (fail closed) | 503 |
| account switched to REAL on the terminal | gateway refuses (fresh check), api refuses (fresh check), adapter refuses | CRITICAL event, ticket disabled |

## 8. What H3 would implement first, with the locks still on

In order, each step with tests, and **none lifting a lock**: (1) the boundary extension (§2)
with `False` constants; (2) gateway hardening H2-F01/F02/F03/F08/F09 and `/orders/check`;
(3) migration `0006` (round trip on SQLite and PostgreSQL); (4) preview route and ticket UI in
preview-only mode; (5) the reconciler against `tests/fakes/mt5_server.py`, with fault injection
at every step of §7; (6) `POST /trading/orders` that, with the locks on, always ends in
`REFUSED / execution_locked` **and** writes the audit trail. Lifting
`MANUAL_DEMO_WRITES_ENABLED` is a separate, later approval.
