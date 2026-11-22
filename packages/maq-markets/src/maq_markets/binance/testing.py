"""``FakeBinance``: an in-process fake of Binance's public market-data endpoints (tests only).

Use ``fake.transport()`` as the ``transport`` of ``BinancePublicClient`` (or of the API's feed).
It mimics the documented shapes of ``ping``, ``time``, ``exchangeInfo``, ``klines`` and
``ticker/bookTicker``, the ``X-MBX-USED-WEIGHT-1M`` header, and lets a test force 429 / 418
(with ``Retry-After``), 403, 5xx, timeouts, malformed rows, gaps and a halted symbol.
CI never calls Binance (BINANCE_INTEGRATION §9).
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

from maq_markets.binance.models import TIMEFRAMES

_INTERVALS = dict(TIMEFRAMES.values())


@dataclass
class FakeSymbol:
    symbol: str
    base: str
    quote: str
    price: Decimal
    status: str = "TRADING"
    missing_opens: set[int] = field(default_factory=set)  # open times (ms) Binance "lost"
    malformed_opens: set[int] = field(default_factory=set)  # rows sent with high < low


@dataclass
class Forced:
    status: int
    retry_after: int | None = None
    timeout: bool = False


class FakeBinance:
    def __init__(self, now_ms: Callable[[], int], *, weight_limit: int = 6000) -> None:
        self.now_ms = now_ms
        self.weight_limit = weight_limit
        self.symbols: dict[str, FakeSymbol] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.forced: deque[Forced] = deque()
        self.used: dict[int, int] = {}
        self.extra_weight = 0  # pretend other traffic from the same IP
        self.add("BTCUSDT", "BTC", "USDT", "60300.00")
        self.add("ETHUSDT", "ETH", "USDT", "2350.00")

    def add(self, symbol: str, base: str, quote: str, price: str) -> FakeSymbol:
        entry = FakeSymbol(symbol, base, quote, Decimal(price))
        self.symbols[symbol] = entry
        return entry

    def force(self, status: int, *, retry_after: int | None = None, times: int = 1) -> None:
        for _ in range(times):
            self.forced.append(Forced(status, retry_after))

    def force_timeout(self) -> None:
        self.forced.append(Forced(0, timeout=True))

    def paths(self) -> list[str]:
        return [path for _, path, _ in self.requests]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    # ------------------------------------------------------------------ handler
    def _weight(self, path: str, params: dict[str, str]) -> int:
        if path.endswith("/exchangeInfo"):
            return 20
        if path.endswith("/bookTicker"):
            return 2 if "symbol" in params else 4
        return 2 if path.endswith("/klines") else 1

    def _json(self, status: int, body: Any, weight_used: int,
              headers: dict[str, str] | None = None) -> httpx.Response:  # fmt: skip
        merged = {"x-mbx-used-weight-1m": str(weight_used), **(headers or {})}
        return httpx.Response(status, content=json.dumps(body).encode(), headers=merged)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)
        self.requests.append((request.method, path, params))
        if request.method != "GET":
            return self._json(405, {"code": -1, "msg": "method not allowed"}, 0)
        minute = self.now_ms() // 60_000
        self.used[minute] = self.used.get(minute, 0) + self._weight(path, params)
        used = self.used[minute] + self.extra_weight
        if self.forced:
            forced = self.forced.popleft()
            if forced.timeout:
                raise httpx.ReadTimeout("fake timeout", request=request)
            headers = {"retry-after": str(forced.retry_after)} if forced.retry_after else {}
            return self._json(forced.status, {"code": -1003, "msg": "forced"}, used, headers)
        now = self.now_ms()
        if path == "/api/v3/ping":
            return self._json(200, {}, used)
        if path == "/api/v3/time":
            return self._json(200, {"serverTime": now}, used)
        if path == "/api/v3/exchangeInfo":
            names = json.loads(params.get("symbols", "[]"))
            return self._json(200, {
                "timezone": "UTC", "serverTime": now,
                "rateLimits": [
                    {"rateLimitType": "REQUEST_WEIGHT", "interval": "MINUTE", "intervalNum": 1,
                     "limit": self.weight_limit},
                    {"rateLimitType": "ORDERS", "interval": "SECOND", "intervalNum": 10, "limit": 100},
                ],
                "symbols": [self._info(self.symbols[n]) for n in names if n in self.symbols],
            }, used)  # fmt: skip
        if path == "/api/v3/klines":
            entry = self.symbols.get(params.get("symbol", ""))
            if entry is None:
                return self._json(400, {"code": -1121, "msg": "Invalid symbol."}, used)
            return self._json(200, self._klines(entry, params), used)
        if path == "/api/v3/ticker/bookTicker":
            names = json.loads(params["symbols"]) if "symbols" in params else [params.get("symbol")]
            return self._json(200, [self._book(self.symbols[n]) for n in names
                                    if n in self.symbols], used)  # fmt: skip
        return self._json(404, {"code": -1, "msg": "not found"}, used)

    def _info(self, s: FakeSymbol) -> dict[str, Any]:
        return {
            "symbol": s.symbol, "status": s.status, "baseAsset": s.base, "quoteAsset": s.quote,
            "filters": [
                {"filterType": "PRICE_FILTER", "minPrice": "0.01", "maxPrice": "1000000.00",
                 "tickSize": "0.01"},
                {"filterType": "LOT_SIZE", "minQty": "0.00001", "maxQty": "9000.0",
                 "stepSize": "0.00001"},
                {"filterType": "NOTIONAL", "minNotional": "5.00", "applyMinToMarket": True,
                 "maxNotional": "9000000.00", "applyMaxToMarket": False, "avgPriceMins": 5},
                {"filterType": "MAX_NUM_ORDER_AMENDS", "maxNumOrderAmends": 10},
            ],
        }  # fmt: skip

    def price_at(self, s: FakeSymbol, open_ms: int) -> Decimal:
        wobble = Decimal((open_ms // 60_000) % 37 - 18) / Decimal(1000)  # deterministic +-1.8 %
        return (s.price * (1 + wobble / 10)).quantize(Decimal("0.01"))

    def _klines(self, s: FakeSymbol, params: dict[str, str]) -> list[list[Any]]:
        period = _INTERVALS[params["interval"]]
        limit = min(1000, int(params.get("limit", 500)))
        now = self.now_ms()
        current_open = now // period * period
        end_open = current_open
        if "endTime" in params:
            end_open = min(current_open, int(params["endTime"]) // period * period)
        if "startTime" in params:
            start = -(-int(params["startTime"]) // period) * period
            opens = list(range(start, end_open + 1, period))[:limit]
        else:
            opens = list(range(end_open - (limit - 1) * period, end_open + 1, period))
        rows = []
        for open_ms in opens:
            if open_ms in s.missing_opens:
                continue
            o = self.price_at(s, open_ms)
            c = self.price_at(s, open_ms + period)
            hi, lo = max(o, c) * Decimal("1.001"), min(o, c) * Decimal("0.999")
            if open_ms in s.malformed_opens:
                hi, lo = lo, hi
            rows.append([open_ms, f"{o:.8f}", f"{hi:.8f}", f"{lo:.8f}", f"{c:.8f}", "12.50000000",
                         open_ms + period - 1, "750000.00000000", 420, "6.0", "360000.0", "0"])  # fmt: skip
        return rows

    def _book(self, s: FakeSymbol) -> dict[str, str]:
        mid = self.price_at(s, self.now_ms() // 1000 * 1000)
        return {"symbol": s.symbol, "bidPrice": f"{mid:.8f}", "bidQty": "0.77",
                "askPrice": f"{mid + Decimal('0.01'):.8f}", "askQty": "4.07"}  # fmt: skip
