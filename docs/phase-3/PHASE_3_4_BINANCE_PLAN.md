# Phase 3.4 — Binance market data: implementation plan

- Status: **Decisions B-1..B-6 accepted by the operator (2026-11-22). 3.4a implemented** on
  branch `techi/binance-3-4` (WP1-WP6, REST-only); WP7 (release, deploy, 72 h run) needs the
  operator's approval for each deploy step.
- Builds on: [BINANCE_INTEGRATION.md](BINANCE_INTEGRATION.md) (design, 2026-11-14),
  [PHASE_3_REVISED_ROADMAP.md](PHASE_3_REVISED_ROADMAP.md) (3.4 / 3.5 / 3.6),
  [DATABASE_DESIGN.md](DATABASE_DESIGN.md) §3.5, [TEST_MATRIX.md](TEST_MATRIX.md) T-BIN / T-FRESH / T-SAFE,
  ADR-0013 (freshness), ADR-0017 (on-premises deployment).
- Scope: **public market data only** (BTCUSDT, ETHUSDT, M15 candles and live quotes) shown in the
  dashboard. No API key, no account, no order path. Crypto paper trading is 3.5, AI analysis of
  crypto is 3.6.

## 1. Reachability gate (T-BINR-01), recorded 2026-11-22

The design placed this test on a Frankfurt VM. The stack now runs on-premises (Hyper-V VM
techi-bot), so it was run there, with no key and public GET requests only.

| Check | Result |
|---|---|
| `data-api.binance.vision` `/api/v3/ping`, `/time`, `/exchangeInfo`, `/klines`, `/ticker/bookTicker` | all **200**; about 1.0 s per new TLS connection (served from Tokyo); used weight 1 → 26 |
| `api.binance.com` `/api/v3/ping`, `/time` | **200**, 0.35 s (CloudFront edge) |
| `api-gcp.binance.com`, `testnet.binance.vision` `/api/v3/ping` | **200** |
| HTTP 403 / 451 (WAF or restricted location) | **none** |
| `exchangeInfo` BTCUSDT / ETHUSDT | `TRADING`; tick 0.01; step 0.00001 / 0.0001; `minNotional` 5 USDT; `REQUEST_WEIGHT` 6000 / min |
| ETHUSDT 1000 × M15 klines | 0 gaps; every candle aligned (`open % 900000 == 0`, `close == open + 899999`) |
| WebSocket `data-stream.binance.vision/stream?...kline_15m/...bookTicker` and `stream.binance.com:9443` | **101 Switching Protocols**; first frames after 0.03 s |
| From inside `techi-api-1` (network `techi_egress`) | **200** on both hosts |
| Clock | NTP synchronised; offset to `api.binance.com` about 46 ms (midpoint estimate, includes path asymmetry) |

**Verdict: PASS.** Binance public market data is reachable from the on-prem VM and from the api
container. New since the 2026-11-14 contract check: filter `MAX_NUM_ORDER_AMENDS` (stored raw as
an unknown filter, as designed). Whether Binance's terms allow use from the operator's location is
an operator check; this test shows only that no block is applied to public data.

## 2. Decisions needed before coding

| ID | Decision | Recommendation |
|---|---|---|
| B-1 | Primary REST host | `data-api.binance.vision` (data-only: it serves no account or order endpoint, so the host itself cannot take orders). `api.binance.com` as an operator-enabled fallback. Keep-alive connections remove the 1 s TLS cost after the first call. |
| B-2 | REST-only or WebSocket | **REST-only in 3.4a** (no new dependency; same 2 s rhythm as the MT5 link). The WebSocket client (`websockets`, D-06) only in 3.4b, if 2 s polling proves insufficient. |
| B-3 | Instruments | BTCUSDT and ETHUSDT (as designed). More only by configuration later. |
| B-4 | ADR-0013 amendment: engine-scoped classification | Accept. Today any MT5 symbol starting with `BTC`/`ETH` is classed crypto and "always open"; on MetaQuotes-Demo these are US stocks/ETFs (`GBTC`, `ETHA` …). `always_open` becomes possible only for `binance_spot` instruments whose `exchangeInfo.status` is `TRADING` (T-FRESH-05/06). |
| B-5 | Schema without `trading_connections` | The planned 0005/0006 engine tables were never built (0005 became config center, 0006 signal paper). 0007 uses an `engine` column (`'binance_spot'`) instead of a connection foreign key. Recorded as a deviation from DATABASE_DESIGN §3.5. |
| B-6 | Docs | Update ADR-0017 / roadmap: T-BINR-01 is an on-prem gate, recorded above; the Frankfurt wording becomes historical. |

### 2.1 Implementation notes (3.4a, 2026-11-22)

- WP1 `packages/maq-markets` (client, models, candles, `FakeBinance`); T-SAFE-02 is
  `tests/test_no_live_order_paths.py`.
- WP2 engine-scoped freshness: ADR-0013 Amendment 1.
- WP3 migration `0007_market_data`; `maq-api db downgrade --to <rev>`.
- WP4 `maq_api.services.binance_feed.BinanceFeed`; env `MAQ_BINANCE_ENABLED`,
  `MAQ_BINANCE_REACHABILITY_PASSED`, `MAQ_BINANCE_HOST`, `MAQ_BINANCE_SYMBOLS`,
  `MAQ_BINANCE_CANDLE_RETENTION_DAYS`; compose host switch `TECHI_ENABLE_BINANCE` (default 0) and
  `TECHI_BINANCE_REACHABILITY_PASSED`.
- WP5 `GET /api/v1/crypto/instruments | /crypto/{symbol}/bars | /crypto/ticks | /crypto/health`;
  chart series are cached 2 s per series so viewers do not multiply the weight.
- WP6 Trading terminal market selector (MT5 · DEMO / Binance · crypto, MT5 stays the default),
  System health card, event category `market_data`, origin `market` ("BINANCE · PUBLIC").
- Testnet is not in the host allowlist in 3.4 (its prices are independent of the live market).

## 3. Work packages

| WP | Content | Tests |
|---|---|---|
| WP1 `maq-markets` package | `binance/client.py`: host allowlist, GET only, `Decimal` parsing, used-weight budget (20 % / 50 %), 429 / 418 / 403 handling, clock skew via `/time`. `binance/candles.py`: alignment, OHLC sanity, closed vs forming, duplicates, gaps. `tests/fakes/binance_server.py` and reviewed fixtures. | T-BIN-01..12, T-SAFE-02 (no order path in source) |
| WP2 Freshness by engine | ADR-0013 amendment (B-4); `freshness.classify` takes the engine; crypto 24/7 only for Binance `TRADING`. | T-FRESH-01..06 |
| WP3 Migration 0007 `market_data` | `instruments`, `market_candles` (closed candles only, unique per symbol/timeframe/open time, 90-day retention), `provider_status` (state changes only). Downgrade drops the three tables (the data can be fetched again). New CLI action `maq-api db downgrade --to 0006` (today the CLI has only `upgrade`, `current`, `copy`). | migration up/down test; CLI downgrade test; existing tests unchanged |
| WP4 `BinanceFeed` service in maq-api | Background loop, **off by default** (`MAQ_BINANCE_ENABLED=0`): `bookTicker` every 2 s (2 symbols ≈ 120 weight/min, 2 % of the limit), the closed M15 candle at each boundary, backfill on start and after any gap, `exchangeInfo` every 6 h. Refuses to start while the region gate is not recorded (T-BINR-04). | unit tests with the fake server; T-BINR-04 |
| WP5 Read-only API | `GET /api/v1/crypto/instruments`, `/crypto/{symbol}/bars`, `/crypto/ticks`, `/crypto/health`; role permissions like the MT5 market routes; a `crypto` counter in the stream so only crypto views refetch. | contract fixtures, permission tests |
| WP6 Dashboard | Market selector in the Trading terminal (**MT5 · Binance**), same `CandleChart` (live bid/ask, forming candle), Binance card in System health (transport, freshness, weight used, clock), labels "Binance · public market data · no account"; Albanian texts. | vitest; visual QA desktop/tablet/phone |
| WP7 Release and verification | Full test suites, Grype scan, bundle with update + rollback scripts; on the VM: 72 h run (T-BINR-02), api restart during the run (T-BINR-03). Deploy only with the operator's approval. | T-BINR-02/03 |

Out of scope for 3.4: API keys and balances (T-BIN-13/14), any order or transfer, crypto paper
trading (3.5), AI analysis of crypto (3.6), WebSocket (3.4b, only if B-2 says so).

## 4. Rollback (changed by the first schema change since 0006)

Older images check `schema current == head`. After 0007 an older image would report
`mismatch` and fail the readiness check. The 3.4 rollback script therefore:

1. runs `maq-api db downgrade --to 0006` (added in WP3) with the **new** image (drops only the three market tables);
2. switches the api image back by digest (v3g `dcd55cc5`, or the F17.1 baseline `082b3b24`);
3. checks `ready` shows `0006 at_head`, and that proxy, postgres and mt5 are unchanged.

A pre-deploy encrypted backup is taken as in every update. MT5 data, PAPER trades and settings
are not touched by 0007 or its downgrade.

## 5. Next phases (summary)

- **3.5 Crypto paper trading:** spot model (no leverage), Binance fees and slippage, `LOT_SIZE` /
  `NOTIONAL` filters, the same risk limits (1 % per trade, 3 % per day, 3 % open), PAPER
  positions closed by live Binance prices, 24/7 including weekends. T-PAPER-*, T-SAFE-03.
- **3.6 AI analysis of BTC/ETH:** Binance candles feed the same agents → fusion (quorum 2) →
  risk → PAPER position. Real Binance orders are not planned in any phase.
