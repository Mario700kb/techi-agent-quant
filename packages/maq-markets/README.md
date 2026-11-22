# maq-markets

Public market data for TECHI (Phase 3.4, [PHASE_3_4_BINANCE_PLAN](../../docs/phase-3/PHASE_3_4_BINANCE_PLAN.md)).

- `maq_markets.binance.client` — `BinancePublicClient`: Binance Spot **public** REST market data.
  GET only, a fixed host allowlist and a fixed path allowlist (`ping`, `time`, `exchangeInfo`,
  `klines`, `ticker/bookTicker`). The used-weight budget (20 % / 50 %), 429 / 418 / 403 handling
  and the clock offset live here.
- `maq_markets.binance.models` — candles, quotes and symbol rules. Prices are `Decimal`, parsed
  from Binance's strings, never through `float`.
- `maq_markets.binance.candles` — candle validation (alignment, OHLC sanity, closed vs forming,
  future candles), duplicate handling and gap detection.
- `maq_markets.binance.testing` — `FakeBinance`, an in-process fake of the public endpoints
  (weight headers, 429 / 418 with `Retry-After`, malformed rows, gaps) for tests. CI never
  calls Binance.

There is no API key, no signed request and no order, transfer or withdrawal code in this
package. `tests/test_no_live_order_paths.py` (T-SAFE-02) fails the build if one appears.
