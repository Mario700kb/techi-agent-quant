# R5-H2-D/E — Dashboard Modules and AI Analysis Architecture

- **Phase:** R5-H2 (design only). No UI, route or provider code was written. **No live order
  button** is designed for this phase: the ticket exists in *preview-only* form until the
  locks in H2_DEMO_TRADING_DESIGN §2 are lifted by a separate approval.
- **Date:** 2026-11-16 · **Baseline:** `73e8125`

---

# Part D — Dashboard

## 1. Current state (from H2_ARCHITECTURE_AUDIT §5)

React 19 + TypeScript + Vite + Tailwind + TanStack Query (`dashboard/package.json`). Pages:
Overview, Agents, Run, Signals, Risk, Trading, Health, Settings (`dashboard/src/App.tsx`).
Sign-in uses password + TOTP (`lib/auth.tsx`). Live updates come through SSE
(`api/hooks.ts:67`). The only chart is a custom SVG `LineChart` (`components/LineChart.tsx`).
Every view is read-only, and execution is shown as **DISABLED** (`pages/Overview.tsx:61`).

## 2. Cross-cutting rules for every module

- **Data origin is always labelled**, with the existing `OriginBadge` / `SimulatedBadge`:
  `demo` (broker DEMO through the gateway), `paper` (simulated), `simulated` (offline AI),
  `fixture`. A paper number is never shown as a broker number.
- **Unknown is shown as unknown** (the existing rule in `pages/Risk.tsx:70`). A failed read
  is never shown as zero or "no positions" (the `PortfolioUnavailableError` rule).
- **Freshness** comes from `services.freshness.classify` only (fresh / stale / market_closed /
  unavailable). Only `fresh` is a price.
- **Permissions:** in Phase 3 there is one `admin` role (D-03). Routes carry permissions so
  that later roles attach to routes, not handlers (`permissions.py:1-7`). New:
  `trade_demo` (H2_DEMO_TRADING_DESIGN §6).
- **After every API change:** update `dashboard/src/api/types.ts` and regenerate the contract
  fixtures (`UPDATE_DASHBOARD_FIXTURES=1 …test_api_contract.py`), as CLAUDE.md requires.

## 3. Modules

| # | Module | Content | API (✅ exists · ➕ new) | States |
|---|---|---|---|---|
| 1 | **Overview & account status** | execution mode per venue (paper / manual DEMO / auto DEMO: locked/enabled), kill switch, DEMO account card (server, masked login, balance, equity, margin level, link state), service health, unresolved-order banner | ✅ `GET /overview`, `GET /health`; ➕ `GET /trading/accounts` | loading · ok · degraded · gateway unreachable · account rejected (non-DEMO) · kill switch engaged |
| 2 | **Market watch** | allowlisted symbols: bid, ask, **spread (points and pips)**, change, freshness class, server time offset | ✅ `GET /market`, `GET /market/specs`; ➕ `GET /trading/symbols` | fresh · stale · market closed · unavailable · future-dated (offset wrong) |
| 3 | **Price charts & indicators** | OHLC candles M1–D1, volume; overlays SMA, Bollinger; panes RSI, ATR, ADX (the indicators that already exist in `tools/indicators.py`); position/SL/TP lines | ➕ `GET /market/{symbol}/bars?timeframe=&count=` (≤ 1,000; served from gateway `/bars`, `app.py:313-317`); ➕ `GET /market/{symbol}/indicators?timeframe=&set=` (computed on the server) | loading · no data · partial history · stale |
| 4 | **Manual BUY/SELL ticket** | §4 | ➕ preview / orders (H2_DEMO_TRADING_DESIGN §6) | §4.2 |
| 5 | **Open positions** | symbol, side, volume, open price, current price, SL, TP, swap, floating P&L, magic/origin; close and modify actions **(hidden while locked)** | ✅ `GET /trading/positions`; ➕ close/modify | ok · read error (never "none") |
| 6 | **Pending orders** | type, price, SL/TP, expiry, intent link; cancel **(hidden while locked)** | ✅ gateway `/orders/working` through ➕ `GET /trading/orders?status=accepted` | — |
| 7 | **Order history** | intents with status timeline (READY → SENDING → …), broker retcode, reconciliation evidence | ✅ `GET /trading/deals`; ➕ `GET /trading/orders`, `GET /trading/orders/{id}` | includes `unknown`, `not_found_pending_review` with the "Resolve" action |
| 8 | **P&L & exposure** | realised P&L (deals), floating P&L, equity curve (DEMO and paper **separately**), exposure per symbol/currency vs limits, margin usage | ✅ `GET /paper`, `GET /risk`; ➕ `GET /trading/exposure` | — |
| 9 | **AI analysis** | requests, runs, per-agent outputs with model/version, tokens, cost, latency; fused signal; "use as ticket draft" (§10) | ✅ `/analysis/*`, `/analysis-runs`, `/agents` | awaiting confirmation · queued · running · done · failed · timeout · interrupted |
| 10 | **Risk settings** | read-only display of effective limits (risk_config + hard caps); allowlists; mode locks; edits **not** from the web in this programme (configuration stays host-side, D-14) | ✅ `GET /risk`, `GET /settings` | config invalid banner (exists, `pages/Risk.tsx:116`) |
| 11 | **Audit & execution logs** | `order_intent_events` (hash-chain status), `config_audit_events`, safety refusals, gateway write attempts | ✅ `GET /events`; ➕ `GET /audit/orders?…`, `GET /audit/verify` (chain head and status) | chain ok · chain broken (CRITICAL) |

**Chart library:** a candlestick chart is a new npm dependency, for example TradingView's
`lightweight-charts` (Apache-2.0). It must pass D-06 (version, advisories, 7-day age, licence,
`npm-deps` audit job). The fallback is to extend the in-house SVG chart. That costs more work,
but needs no new dependency. Decision: **operator, at H3** (item D-OD-1).

## 4. Manual BUY/SELL ticket

### 4.1 Fields

| Field | Source | Validation (the server repeats every check) |
|---|---|---|
| **Account + DEMO badge** | `GET /trading/accounts` | only allowlisted DEMO accounts are selectable; a large, permanent **DEMO** badge with server name; any other kind disables the ticket |
| **Symbol** | allowlisted symbols | exact broker name |
| **BUY / SELL** | two separate buttons with distinct colours and text, never a toggle | — |
| **Volume** | input, step = `volume_step` | `volume_min ≤ v ≤ min(volume_max, max_volume_per_trade)`, floored to the step |
| **Order type** | Market · Buy/Sell Limit · Buy/Sell Stop | pending: price on the correct side, distance ≤ `max_pending_distance_pips`, optional expiry |
| **SL** (required) / **TP** (optional) | price or pips/points; both shown | side, `stops_level`, ATR bounds, reward:risk |
| **Estimated margin** | preview: gateway `order_calc_margin` | shown with "estimate" |
| **Spread** | live quote | warn above `max_spread_pips`; refuse above the spread-to-stop limit |
| **Risk estimate** | preview: loss at SL in account currency and % of equity; the kernel's sized volume; every check with pass/fail | — |
| **Explicit confirmation** | confirmation dialog: echo of every parameter, typed phrase (`BUY 0.10 EURUSD DEMO`), TOTP step-up if the last one is older than 5 min | — |

### 4.2 UI states

```
locked ─(locks lifted, separate approval)─► idle
idle → editing → previewing → preview_ready ─(30 s)─► preview_expired → previewing
preview_ready → confirming (dialog + step-up) → submitting
submitting → filled | accepted (pending) | rejected | unknown(reconciling) | refused
unknown → settled | not_found_pending_review → resolved (operator)
blocked: kill_switch | account_not_demo | gateway_unreachable | no_fresh_price | unresolved_order | rate_limited
```

- **In this programme the ticket renders as `locked`:** all fields and the preview work, and
  instead of a submit button it shows "Execution locked in code (phase lock / manual DEMO
  lock)". This follows "no live order buttons in this phase". The preview never writes.
- Submit is disabled while a request is in flight, and the `Idempotency-Key` is created when
  the dialog opens, so a double click or a resubmit reuses it.
- `unknown` is shown in amber, with the text "The broker has not confirmed this order. Do not
  place it again; it is being looked up." It is never shown as an error.

### 4.3 Failure handling in the UI

| API answer | UI |
|---|---|
| 403 `execution_locked` | locked state with the refusal codes |
| 409 `requote` | keeps the inputs and asks for a new preview |
| 409 `unresolved_order` | links to the order that needs resolution |
| 410 `preview_expired` | re-preview |
| 422 `risk_rejected` | lists every failed check (the kernel records all of them) |
| 423 | blocked state with the reason |
| 429 | countdown from `Retry-After` |
| network error during submit | **treated as unknown**: polls `GET /trading/orders?idempotency_key=…` and never resubmits on its own |

---

# Part E — AI analysis

## 5. Current capabilities (from H2_ARCHITECTURE_AUDIT §6)

| Capability | Status |
|---|---|
| Market analysis by 4 research agents + fusion, operator-confirmed, paid switch, one call per agent, no retries, per-call timeout, provenance, `simulated` flag | IMPLEMENTED (`services/analysis.py`) |
| Technical indicators (SMA, RSI, ATR, Bollinger, ADX) in the snapshot | IMPLEMENTED in legacy `tools/indicators.py` |
| Strategy explanation | PARTIAL: `maq_api/explain.py` explains risk and fusion outcomes, not AI-generated |
| Signal generation → orders | BLOCKED (legacy loop only; locks) |
| Cloud API adapters, budgets, metered cost | DESIGN ONLY (D-33, CLOUD_AI_RUNTIME §5–6) |

## 6. Provider architecture (proposed; extends, does not replace, `services/analysis.py`)

```
AnalysisService (existing: requests, confirmation, claim, fusion, provenance)
   │ uses
   ▼
ProviderRegistry ── ProviderPolicy (enabled? budget? rate? timeout?)
   │
   ├─ OpenAIApiProvider        (openai SDK, max_retries=0)          cloud, 3.6
   ├─ AnthropicApiProvider     (anthropic SDK, max_retries=0)       cloud, 3.6, new dependency (D-06)
   ├─ NvidiaDeepSeekProvider   (existing agents/deepseek_agent.py)  cloud + local
   ├─ CliProvider              (existing CliRunner; local only, D-33)
   └─ SimulatedProvider        (existing offline simulation; never billed)
```

```python
class AnalysisProvider(Protocol):
    id: str                          # "openai-api", "anthropic-api", …
    capabilities: ProviderCaps       # json_mode, max_input_tokens, cost model
    def call(self, req: ProviderRequest, *, deadline: float) -> ProviderResult: ...

@dataclass(frozen=True)
class ProviderResult:
    status: Literal["ok", "timeout", "error", "refused_budget", "invalid_output"]
    output: dict | None              # validated against agents/prompts/output_schema.json
    model_requested: str             # e.g. the configured id
    model_reported: str | None       # what the API says it served
    provider_request_id: str | None  # for traceability with the vendor
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal | None         # computed from a versioned price table, not hard-coded
    latency_ms: int
    error_class: str | None          # never the raw provider message if it may echo input
```

## 7. Controls

| Concern | Design |
|---|---|
| **API key security** | Keys are **file secrets** (`*_FILE`, D-32) or rows in the existing credential store (AES-256-GCM + AAD, KEK file, D-31). They are read at call time, never logged, never in `docker inspect`, never sent to the dashboard (the dashboard shows "configured / not configured"). No key exists in this phase |
| **Cost and token limits** | Per provider and per UTC day: `max_calls`, `max_tokens_in/out`, `max_usd`. Before a call: **reserve** the estimated maximum (`max_input + max_output tokens × price`) in a DB row; after it: settle with the reported usage. A reservation that would exceed a limit → `refused_budget`, with no call. The monthly cap is a hard stop |
| **Rate limiting** | per-provider token bucket (RPM, e.g. the existing 40 RPM for DeepSeek, `deepseek/rate_limiter.py`) plus the global one-active-request rule that exists today (`analysis.py:196-202`) |
| **Timeout and retries** | one deadline per call (the existing `_call_once` thread + grace, `analysis.py:703-726`). **No retries** (ADR-0011, CLAUDE.md: "never add retries or automatic paid calls"). SDKs with `max_retries=0` |
| **Logging without secrets** | logs record the provider id, model, request id, status, tokens, cost, latency and error class. Never the key, headers, prompt body or raw response at INFO; bodies are stored only in the DB, redacted (`maq_api.redaction`) |
| **Model/version traceability** | requested and reported model, provider request id, prompt template hash, output-schema hash, code commit and config hashes, all in the existing `provenance` JSON (migration 0003) |
| **Output validation** | strict JSON Schema (`agents/prompts/output_schema.json`), with no repair call; semantic checks: action ∈ {BUY, SELL, HOLD}; confidence ∈ [0, 1]; SL/TP on the correct side of the **fresh** quote used for the snapshot and within 0.5–6 ATR; symbol equals the requested one. Invalid → `invalid_output`, kept for audit, never fused |
| **Paid activation** | stays `MAQ_API_ENABLE_PAID_ANALYSIS=0` (`compose.linode.yaml`) + per-run confirmation. Unchanged in this phase |

## 8. Strategy explanation and signal generation

- **Explanation** (new, optional): a provider call that explains an *existing* fused decision
  and risk result in plain language. It is a normal operator-confirmed run (it costs money),
  its output is text only, and it is labelled "AI explanation, not advice".
- **Signal generation** remains the research ensemble. A signal is **analysis, not
  authorization** (`analysis.py:1`): an approved risk check is not an execution permission.

## 9. AI must not reach execution: enforcement

1. **Structural:** the analysis service holds no order service, no gateway write client and
   no session. The api's market monitor holds a `ReadOnlyBroker` (`maq_brokers/safety.py:65`).
2. **Boundary:** `WriteOrigin.AI` is refused by `evaluate_write` regardless of every lock
   (H2_DEMO_TRADING_DESIGN §2).
3. **Import-graph test (new):** `maq_api.services.analysis` and the provider modules must not
   import the trading/order modules. It works like `test_without_metatrader5.py`, which
   checks imports in a clean interpreter.
4. **Network:** provider calls leave through the api's `egress` network. The gateway token is
   only on the `mt5link` client object, which the analysis code does not receive.
5. **Prompt injection:** model output is data. It is never evaluated or turned into tool calls
   (the analysis path has no tools, `analysis.py:14-16`), and it cannot change limits.

## 10. AI-assisted ticket draft

An operator may click "use as ticket draft" on a fused signal. This fills **symbol, side, SL,
TP** into the ticket and marks it `suggested_by: <signal_id>`. The volume is **always** the
risk kernel's (the existing rule: an LLM volume can only shrink it). The operator still
previews, edits and confirms. The intent's `origin` is `operator_ticket`, with
`suggestion_id` recorded for audit. A draft from a stale, simulated or `invalid_output` run
cannot be created.

## 11. Open items

| ID | Item |
|---|---|
| D-OD-1 | Chart library (`lightweight-charts` under D-06, or in-house SVG) |
| E-OD-1 | `anthropic` SDK as a dependency at 3.6 (D-33 already plans it) |
| E-OD-2 | Budget values (calls / tokens / USD per day and month) |
| E-OD-3 | Whether "AI explanation" runs are wanted at all |
