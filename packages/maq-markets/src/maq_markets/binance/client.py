"""Binance Spot public REST client (Phase 3.4, BINANCE_INTEGRATION.md §1-§3).

* **Public data only.** No API key header, no signature, no account endpoint. Requests are
  GET to a fixed path allowlist; anything else is refused before a request is made (T-BIN-12).
* **Host allowlist.** ``data-api.binance.vision`` by default (decision B-1: a data-only host
  that serves no account or order endpoint), with the documented public fallbacks. Testnet is
  not offered in 3.4 (its prices are independent of the live market).
* **Rate limits are per IP.** The limit comes from ``exchangeInfo.rateLimits`` (a conservative
  1200 until it is known); ``X-MBX-USED-WEIGHT-1M`` is read after every response. TECHI uses
  at most 20 % of the limit for optional calls and 50 % for live quotes; above that only
  recovery calls run (T-BIN-07). 429 stops every call for ``Retry-After`` (at least 60 s);
  418 (IP ban) stops every call for ``Retry-After`` and is reported as banned; 403 is not
  retried (T-BIN-06).
* **Clock.** ``server_time()`` measures Binance's clock against ours; "closed" is decided on
  Binance's clock (T-BIN-11).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from enum import Enum
from typing import Any

import httpx

from maq_markets.binance.models import (
    TIMEFRAMES,
    BookTicker,
    Candle,
    InvalidCandle,
    SymbolRules,
    parse_kline,
    to_ms,
    to_utc,
)

DEFAULT_HOST = "data-api.binance.vision"
#: Public market-data hosts (BINANCE_INTEGRATION §1). No other host is ever contacted.
ALLOWED_HOSTS = frozenset(
    (
        "data-api.binance.vision",
        "api.binance.com",
        "api-gcp.binance.com",
        "api1.binance.com",
        "api2.binance.com",
        "api3.binance.com",
        "api4.binance.com",
    )
)
#: The only paths this client can request, with their documented request weight.
PATH_WEIGHTS: dict[str, int] = {
    "/api/v3/ping": 1,
    "/api/v3/time": 1,
    "/api/v3/exchangeInfo": 20,
    "/api/v3/klines": 2,
    "/api/v3/ticker/bookTicker": 4,  # 2 for one symbol, 4 for a symbols list
}
DEFAULT_WEIGHT_LIMIT = 1200  # until exchangeInfo reports the real one (6000 on 2026-11-22)
OPTIONAL_SHARE = 0.20
LIVE_SHARE = 0.50
HARD_STOP_SHARE = 0.90
MIN_RETRY_AFTER_429 = 60
DEFAULT_RETRY_AFTER_418 = 120
MAX_KLINES = 1000


class BinanceError(Exception):
    """A refused or failed public-data call. ``str()`` never contains secrets (there are none)."""


class HostNotAllowed(BinanceError):
    pass


class BinanceUnavailable(BinanceError):
    """Timeout, connection failure or 5xx: retried later with backoff by the caller."""


class BinanceForbidden(BinanceError):
    """403 (WAF): not retried in a loop."""


class BinanceRateLimited(BinanceError):
    def __init__(self, until: float, detail: str) -> None:
        super().__init__(detail)
        self.until = until


class BinanceBanned(BinanceRateLimited):
    """418: the IP is banned until ``until`` (Binance escalates bans: 2 min -> 3 days)."""


class BudgetDeferred(BinanceError):
    """Not sent: the used weight is above the share allowed for this kind of call."""


class Priority(Enum):
    RECOVERY = "recovery"  # clock, first rules, gap backfill: allowed up to the hard stop
    LIVE = "live"  # best bid/ask every poll: up to 50 % of the limit
    OPTIONAL = "optional"  # periodic refreshes: up to 20 % of the limit


class BinancePublicClient:
    def __init__(
        self,
        host: str = DEFAULT_HOST,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 10.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if host not in ALLOWED_HOSTS:
            raise HostNotAllowed(f"host {host!r} is not an allowed Binance public-data host")
        self.host = host
        self._clock = clock
        self._http = httpx.AsyncClient(
            base_url=f"https://{host}", transport=transport, timeout=timeout,
            headers={"Accept": "application/json", "User-Agent": "techi-market-data/1"},
            follow_redirects=False,
        )  # fmt: skip
        self.weight_limit = DEFAULT_WEIGHT_LIMIT
        self.used_weight = 0
        self._used_minute: int | None = None
        self.blocked_until: float | None = None
        self.banned = False
        self.skew_ms: int = 0  # Binance clock - our clock
        self.last_latency_ms: float | None = None
        self.calls = 0

    # ------------------------------------------------------------------ budget and state
    def used_share(self) -> float:
        minute = int(self._clock() // 60)
        used = self.used_weight if self._used_minute == minute else 0
        return used / self.weight_limit if self.weight_limit else 1.0

    def budget_state(self) -> str:
        share = self.used_share()
        if self.blocked_until is not None and self._clock() < self.blocked_until:
            return "banned" if self.banned else "rate_limited"
        if share >= LIVE_SHARE:
            return "recovery_only"
        if share >= OPTIONAL_SHARE:
            return "deferring"
        return "ok"

    def server_now_ms(self) -> int:
        return int(self._clock() * 1000) + self.skew_ms

    def _admit(self, priority: Priority) -> None:
        now = self._clock()
        if self.blocked_until is not None:
            if now < self.blocked_until:
                kind = BinanceBanned if self.banned else BinanceRateLimited
                raise kind(self.blocked_until, f"Binance asked TECHI to wait until "
                           f"{to_utc(int(self.blocked_until * 1000)).isoformat()}")  # fmt: skip
            self.blocked_until, self.banned = None, False
        share = self.used_share()
        if share >= HARD_STOP_SHARE:
            raise BudgetDeferred(f"used weight at {share:.0%} of the limit")
        if priority is Priority.LIVE and share >= LIVE_SHARE:
            raise BudgetDeferred(f"live quotes deferred: used weight at {share:.0%}")
        if priority is Priority.OPTIONAL and share >= OPTIONAL_SHARE:
            raise BudgetDeferred(f"optional refresh deferred: used weight at {share:.0%}")

    async def _get(self, path: str, params: dict[str, Any] | None, priority: Priority) -> Any:
        if path not in PATH_WEIGHTS:  # the allowlist is the whole API surface of this client
            raise HostNotAllowed(f"path {path!r} is not an allowed public-data path")
        self._admit(priority)
        started = self._clock()
        try:
            response = await self._http.get(path, params=params)
        except httpx.TimeoutException:
            raise BinanceUnavailable(f"{path}: timeout") from None
        except httpx.HTTPError as error:
            raise BinanceUnavailable(f"{path}: {type(error).__name__}") from None
        finally:
            self.calls += 1
        self.last_latency_ms = round((self._clock() - started) * 1000, 1)
        used = response.headers.get("x-mbx-used-weight-1m")
        if used is not None and used.isdigit():
            self.used_weight, self._used_minute = int(used), int(self._clock() // 60)
        status = response.status_code
        if status in (418, 429):
            retry = _retry_after(response.headers.get("retry-after"))
            wait = max(retry or 0, MIN_RETRY_AFTER_429) if status == 429 else (
                retry or DEFAULT_RETRY_AFTER_418)  # fmt: skip
            self.blocked_until, self.banned = self._clock() + wait, status == 418
            kind = BinanceBanned if status == 418 else BinanceRateLimited
            raise kind(self.blocked_until, f"{path}: HTTP {status}, waiting {wait} s")
        if status == 403:
            raise BinanceForbidden(f"{path}: HTTP 403 (refused by Binance's firewall)")
        if status >= 500:
            raise BinanceUnavailable(f"{path}: HTTP {status}")
        if status != 200:
            raise BinanceError(f"{path}: HTTP {status} {_binance_message(response)}")
        try:
            return response.json()
        except ValueError:
            raise BinanceUnavailable(f"{path}: the answer is not JSON") from None

    # ------------------------------------------------------------------ endpoints
    async def ping(self) -> None:
        await self._get("/api/v3/ping", None, Priority.RECOVERY)

    async def server_time(self, samples: int = 2) -> datetime:
        """Binance's clock; also sets ``skew_ms`` from the sample with the shortest round trip.

        The first request of a connection includes the TLS handshake, which shifts a midpoint
        estimate by about 0.4 s (measured 2026-11-22: +418 ms cold, -10 ms warm).
        """
        best: tuple[float, int, int] | None = None  # (round trip, skew, server ms)
        for _ in range(max(1, samples)):
            sent = self._clock()
            data = await self._get("/api/v3/time", None, Priority.RECOVERY)
            received = self._clock()
            server_ms = data.get("serverTime") if isinstance(data, dict) else None
            if not isinstance(server_ms, int):
                raise BinanceUnavailable("/api/v3/time: no serverTime")
            sample = (received - sent, server_ms - int((sent + received) / 2 * 1000), server_ms)
            if best is None or sample[0] < best[0]:
                best = sample
        assert best is not None
        self.skew_ms = best[1]
        return to_utc(best[2])

    async def exchange_info(
        self, symbols: Iterable[str], *, priority: Priority = Priority.OPTIONAL
    ) -> dict[str, SymbolRules]:
        names = [s.upper() for s in symbols]
        data = await self._get("/api/v3/exchangeInfo",
                               {"symbols": json.dumps(names, separators=(",", ":"))}, priority)  # fmt: skip
        if not isinstance(data, dict):
            raise BinanceUnavailable("/api/v3/exchangeInfo: unexpected answer")
        for limit in data.get("rateLimits") or []:
            if (isinstance(limit, dict) and limit.get("rateLimitType") == "REQUEST_WEIGHT"
                    and limit.get("interval") == "MINUTE" and limit.get("intervalNum") == 1
                    and isinstance(limit.get("limit"), int) and limit["limit"] > 0):  # fmt: skip
                self.weight_limit = limit["limit"]
        rules = {}
        for item in data.get("symbols") or []:
            if isinstance(item, dict):
                parsed = SymbolRules.parse(item)
                rules[parsed.symbol] = parsed
        return rules

    async def klines(
        self,
        symbol: str,
        timeframe: str = "M15",
        *,
        limit: int = 500,
        start: datetime | None = None,
        end: datetime | None = None,
        priority: Priority = Priority.RECOVERY,
    ) -> tuple[list[Candle], int]:
        """Validated candles (oldest first) and the number of rejected rows."""
        interval = TIMEFRAMES[timeframe.upper()][0]
        params: dict[str, Any] = {"symbol": symbol.upper(), "interval": interval,
                                  "limit": max(1, min(MAX_KLINES, limit))}  # fmt: skip
        if start is not None:
            params["startTime"] = to_ms(start)
        if end is not None:
            params["endTime"] = to_ms(end)
        rows = await self._get("/api/v3/klines", params, priority)
        if not isinstance(rows, list):
            raise BinanceUnavailable("/api/v3/klines: unexpected answer")
        now_ms = self.server_now_ms()
        candles, invalid = [], 0
        for row in rows:
            try:
                candles.append(parse_kline(row, symbol, timeframe, now_ms))
            except InvalidCandle:
                invalid += 1
        candles.sort(key=lambda c: c.open_time)
        return candles, invalid

    async def book_tickers(self, symbols: Iterable[str]) -> dict[str, BookTicker]:
        names = [s.upper() for s in symbols]
        data = await self._get("/api/v3/ticker/bookTicker",
                               {"symbols": json.dumps(names, separators=(",", ":"))}, Priority.LIVE)  # fmt: skip
        received = datetime.fromtimestamp(self._clock(), UTC)
        items = data if isinstance(data, list) else [data]
        quotes = {}
        for item in items:
            try:
                quote = BookTicker.parse(item, received)
            except ValueError:
                continue
            quotes[quote.symbol] = quote
        return quotes

    async def close(self) -> None:
        await self._http.aclose()


def _retry_after(value: str | None) -> int | None:
    try:
        return max(0, int(value)) if value is not None else None
    except ValueError:
        return None


def _binance_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    message = body.get("msg") if isinstance(body, dict) else None
    return message[:200] if isinstance(message, str) else ""
