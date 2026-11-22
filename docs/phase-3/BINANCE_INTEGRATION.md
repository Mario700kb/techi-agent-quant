# Phase 3 — Binance Spot Integration

> **2026-11-22:** the reachability gate T-BINR-01 passed **on-prem** (Hyper-V VM techi-bot, not
> Frankfurt) and phase 3.4a is implemented as planned in
> [PHASE_3_4_BINANCE_PLAN](PHASE_3_4_BINANCE_PLAN.md) (decisions B-1..B-6 accepted).

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** The design is unchanged for the cloud. It now runs in revised phase **3.4**. Region **Frankfurt** was approved (OD-2). The no-key reachability test T-BINR-01 from the real VM is **mandatory and blocking**: a failure blocks Binance activation and triggers a region review (LINODE_DEPLOYMENT_DESIGN §2, D-27). Binance's restricted-location list was **not** verifiable on 2026-11-14. Freshness failures raise email alerts (D-43).

- Status: **Phase 3.1 final review** (2026-11-14); Q3 (read-only keys, fail closed) applied
- Package: `packages/maq-markets/src/maq_markets/binance/`
- API contract verified against developers.binance.com on **2026-11-14** (Spot changelog "Last
  Updated: 2026-11-11"). Re-verify at the start of 3.3 and record the date in the code.
- **No order endpoint is implemented. There is no Binance order client.**

---

## 1. Hosts and environments

| Purpose | Host | Auth | Used in |
|---|---|---|---|
| Public market data (REST) | `https://data-api.binance.vision` | none | 3.3 default |
| Public market data (WS) | `wss://data-stream.binance.vision` (`/ws/<stream>`, `/stream?streams=a/b`) | none | 3.3 default |
| Fallback public data | `https://api.binance.com` (also `api-gcp`, `api1`–`api4`) / `wss://stream.binance.com:9443` or `:443` | none | only if the data-only host is unreachable (operator option) |
| Read-only account | `https://api.binance.com` (`/api/v3/account`, `/sapi/v1/account/apiRestrictions`) | signed USER_DATA | 3.2 test, 3.3 balance panel |
| Spot Testnet | `https://testnet.binance.vision/api`, `wss://stream.testnet.binance.vision` | **none used** | optional, public data only; **prices are independent of the live exchange**. There is no `/sapi`, so key permissions cannot be verified and private-account activation is refused (D-10) |
| Spot Demo Mode | `https://demo-api.binance.com/api`, `wss://demo-stream.binance.com` | demo keys | **not used** (its purpose is order execution) |

The client accepts only hosts from this table (an allowlist, no free-form URL). Testnet is
labelled `data_origin = testnet` and never feeds real-market analysis, since its order books are
independent (D-15). Note that `data-api.binance.vision` serves public market data only:
user data streams are not available there.

## 2. REST endpoints used (all GET)

| Endpoint | Weight | Use |
|---|---|---|
| `/api/v3/ping` | 1 | reachability |
| `/api/v3/time` | 1 | server clock → skew (`serverTime` ms) |
| `/api/v3/exchangeInfo?symbols=["BTCUSDT","ETHUSDT"]` | 20 | status, base/quote, filters, `rateLimits`; refreshed every 6 h and on start |
| `/api/v3/klines?symbol=&interval=15m&limit=&startTime=&endTime=` | 2 | candles (limit default 500, **max 1000**; `startTime`/`endTime` are UTC; `timeZone` left at the default 0) |
| `/api/v3/ticker/bookTicker?symbol=` | 2 | best bid/ask (REST fallback when the WS is down) |
| `/api/v3/account?omitZeroBalances=true` | 20, signed | optional balances |
| `/sapi/v1/account/apiRestrictions` | 1, signed | permission policy (SECURITY §6) |

**Kline array** (12 fields, prices as strings): `[0] open time ms, [1] open, [2] high, [3] low,
[4] close, [5] volume, [6] close time ms, [7] quote volume, [8] trades, [9] taker buy base,
[10] taker buy quote, [11] ignore`. Parsed with `Decimal(str)` and never through `float`.

**Filters kept per instrument:** `PRICE_FILTER {minPrice, maxPrice, tickSize}`,
`LOT_SIZE {minQty, maxQty, stepSize}`, `MARKET_LOT_SIZE {minQty, maxQty, stepSize}`,
`NOTIONAL {minNotional, applyMinToMarket, maxNotional, applyMaxToMarket, avgPriceMins}` and
the legacy `MIN_NOTIONAL {minNotional, applyToMarket, avgPriceMins}` if present. Unknown
filter types are stored raw and listed in diagnostics, not ignored silently. A `tickSize`
of 0 disables that check (as documented).

## 3. Rate limits

- Limits are **per IP**, not per key. The limit is read from `exchangeInfo.rateLimits` and
  never hard-coded (the docs show `REQUEST_WEIGHT` 6000 / 1 min as an *example*).
- After every response the client reads `X-MBX-USED-WEIGHT-1M` and keeps a budget: TECHI
  uses at most 20 % of the limit. Above that, optional refreshes are deferred. Above 50 %, a
  WARNING event is recorded and only recovery calls are allowed.
- **429:** stop all REST calls to that host for `Retry-After` seconds (minimum 60 s if absent),
  with state `rate_limited`, and a WARNING event. Never retried immediately.
- **418 (IP banned):** all calls stop for `Retry-After` seconds, the state is `banned`, a
  CRITICAL event is recorded, and the UI shows the unban time. Escalating bans (2 min → 3 days)
  are why 429 handling is strict.
- **403** (WAF) → `error`, no retry loop. **5xx** → bounded backoff (see §5). **Timeout** →
  bounded backoff.
- Expected steady load: about 2 symbols × (1 kline call per 15 min + recovery) plus
  exchangeInfo every 6 h, which is far below any limit. The WebSocket carries live updates.

## 4. WebSocket market streams

- One combined connection:
  `wss://data-stream.binance.vision/stream?streams=btcusdt@kline_15m/ethusdt@kline_15m/btcusdt@bookTicker/ethusdt@bookTicker`.
  Payload: `{"stream": ..., "data": ...}`. Symbols are lowercase in stream names.
- Kline event: `e = "kline"`, `E` event time, `s`, `k{t, T, s, i, f, L, o, c, h, l, v, n, x, q, V, Q, B}`.
  **`k.x` is the authority for "this kline is closed".**
- Server rules: a ping frame every 20 s, and the connection is dropped if no pong arrives
  within 1 min. The `websockets` library answers pings automatically. A connection is valid for
  **24 h**. At most 5 incoming messages per second (TECHI sends none after connecting), at most
  1024 streams per connection, and 300 connection attempts per 5 min per IP. A
  `serverShutdown` event announces planned disconnects.
- Library: `websockets`, approved for 3.3 **only if the implementation needs it** (D-06).
  The REST-only mode in §4.1 works without it. Alternatives considered: the `httpx-ws`
  extension (a smaller community, and a second abstraction over httpx) and `aiohttp` (a large
  new stack).

### 4.1 Reconnection

- Planned: reconnect at 23 h 50 min, or on `serverShutdown`, opening the new connection
  *before* closing the old one. Duplicate events are dropped (§6).
- Unplanned: backoff 1, 2, 4, 8, 16, 32, 60 s (cap), with ±20 % jitter, and the counter resets
  after 5 min of stable connection. More than 10 failures in 10 min → state `degraded`,
  REST-only mode (poll klines every 60 s, bookTicker every 10 s). Each reconnect counts against
  the 300 / 5 min connection limit, and the client stops at 50.
- **Recovery after every reconnect:** REST `klines` from `last_closed_open_time + 15 min` up to
  now (≤ 1000 per call, paged). Closed candles fill gaps. The forming candle is replaced.

## 5. Candle model and validation

```
Candle(engine="binance_spot", connection_id, symbol, timeframe="M15",
       open_time, close_time, open, high, low, close, volume, quote_volume, trades,
       closed: bool, source: "rest"|"ws", received_at, provenance)
```

| Rule | Check | On failure |
|---|---|---|
| UTC | `open_time = datetime.fromtimestamp(ms/1000, UTC)` | — |
| Alignment | `open_time_ms % 900_000 == 0` and `close_time_ms == open_time_ms + 899_999` | reject the candle, count `invalid` |
| OHLC sanity | `low ≤ min(open, close) ≤ max(open, close) ≤ high`, all > 0, volume ≥ 0 | reject |
| Closed | REST: `close_time < server_now` (clock = local now + measured skew). WS: `k.x == true` | the candle is `forming`: stored apart, **never** fed to the AI as closed |
| Future | `open_time > server_now + 60 s` | reject, `clock_skew` event |
| Duplicate | unique `(connection_id, symbol, timeframe, open_time)` | upsert closed candles only if identical; a differing duplicate of a closed candle → keep the first, count `conflict`, WARNING |
| Gap | consecutive closed `open_time` differ by more than 15 min | REST backfill. If still missing, the batch reports `gaps = [...]` and analysis refuses (`no_data: gap`) |
| Freshness for analysis | last closed `open_time` ≥ now − (2 × 15 min + 60 s), same rule as `freshness.bars_current` | refuse before any provider call |

No candle or timestamp is ever synthesised. "Synthetic" bars stay a separate, labelled
offline-simulation source, as today.

## 6. Quotes and freshness

- The quote comes from `bookTicker` (WS, or REST fallback). The WS bookTicker carries no event
  time, so its age is the local receive time, and it is only `fresh` while the WS connection
  is healthy and the last message is recent. The REST bookTicker age is the local response
  time.
- Classifier: the existing `freshness.classify` with an instrument whose session is
  `always_open` **only if** `exchangeInfo.status == "TRADING"`. Otherwise the session is
  closed with reason `halted`, which yields `market_closed` (never fresh). The base threshold
  for crypto stays `2.5 × MAQ_API_STALE_SECONDS`, with a per-symbol override in Market Data.
- An HTTP 200 does not make data fresh: health shows `connected` (transport) and `market_data`
  (freshness) separately.

## 7. Read-only account adapter

- Signing: **Ed25519 recommended** by Binance. HMAC-SHA256 is supported for operators who
  already have an HMAC key. RSA (PKCS#8) is not offered in the UI. HMAC uses only the stdlib.
  Ed25519 signing needs `cryptography`, which is already required by the secret store.
- `timestamp` in ms from local clock + measured skew, `recvWindow = 5000` (the documented
  default, max 60000). The payload is percent-encoded before signing (changelog 2025-12-17).
  If the skew is above 1 s, the time is re-synced before a signed call. Above 5 s → refuse
  `clock_skew`.
- Balance snapshot: `balances[{asset, free, locked}]` with `omitZeroBalances=true`, plus
  `canTrade`, `canWithdraw`, `accountType`, `permissions`. Polled on demand and at most every
  60 s. Stored as `data_origin = real`, `engine = binance_spot`, labelled "real account,
  read-only". It is **never** a paper balance and never an input to paper sizing.
- `canTrade` / `canWithdraw` describe the *account*, not the key. The key's own permissions come
  from `apiRestrictions`, which is what the policy enforces.
- **Activation gate:** no signed call other than `apiRestrictions` and `time` is made until
  the fail-closed allowlist check in SECURITY_AND_RISK §6 passes. The check repeats at
  start-up and every 6 h. A failure disables the account panel; public market data continues.
- **No order client:** the account adapter exposes only `balances()` and `permissions()`.
  T-SAFE-02 fails the build if any order, order-list, SOR, margin, futures, transfer or
  withdrawal path appears in the source.

## 8. Health model

`ProviderHealth` per connection: `transport` (REST reachable), `stream` (WS connected,
reconnect count, last message age), `market_data` (worst freshness verdict over the
configured instruments), `clock_skew_ms`, `rate_limit {used, limit, retry_after}`,
`gaps_open`, `invalid_count`, `conflict_count`, `last_success_at`, `last_error` (sanitized).
State transitions go to `broker_status`-style rows (`provider_status`, DATABASE_DESIGN §3.5),
so the history shows changes, not every poll.

## 9. Testing without Binance

- `tests/fakes/binance_server.py` (new): an ASGI app that mimics the REST endpoints in §2
  (including weight headers, 429/418 with `Retry-After`, malformed rows and gaps) and a
  WebSocket stream that can send `x=false/true` klines, drop the connection, send
  `serverShutdown`, and stall pings.
- Recorded fixtures: `tests/fixtures/binance/*.json`, real responses captured once by the
  operator (public data only) and committed after review. CI never calls Binance.
- An opt-in live smoke test with `BINANCE_PUBLIC_SMOKE=1` (public endpoints only, no key), like
  `MT5_INTEGRATION=1`.
