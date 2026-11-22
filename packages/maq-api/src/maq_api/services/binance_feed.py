"""Binance Spot public market data for the dashboard (Phase 3.4, PHASE_3_4_BINANCE_PLAN WP4).

What it does, every ``market_poll_seconds`` (2 s), with about 2 % of Binance's per-IP limit:

* the best bid / ask of every configured symbol (one ``bookTicker`` call);
* the newest closed M15 candle once it has closed, validated and stored; on start and after
  any interruption the missing range is backfilled, so no candle is lost or invented;
* the symbol rules (``exchangeInfo``: TRADING, tick, lot, minimum notional) every 6 h;
* Binance's clock every 10 min (a closed candle is decided on Binance's clock).

What it never does: use a key, read an account, or send anything but public GET requests
(``maq_markets.binance.client`` and T-SAFE-02). It is **off by default**
(``MAQ_BINANCE_ENABLED``) and refuses to start until the reachability gate T-BINR-01 is
recorded for this host (``MAQ_BINANCE_REACHABILITY_PASSED``, T-BINR-04).

Unknown is not zero: failures keep values ``None`` and old quotes become stale, never fresh.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import delete, select

from maq_api.db.models import MarketCandle, MarketInstrument, MarketSnapshot, ProviderStatus
from maq_api.db.session import Database
from maq_api.services.events import EventRecorder
from maq_api.services.freshness import BINANCE_SPOT, Verdict, classify, threshold_for
from maq_api.settings import ApiSettings
from maq_api.status import ConnectionState, EventCategory, Severity
from maq_markets.binance import (
    BinanceBanned,
    BinanceError,
    BinanceForbidden,
    BinancePublicClient,
    BinanceRateLimited,
    BookTicker,
    BudgetDeferred,
    Candle,
    HostNotAllowed,
    Priority,
    SymbolRules,
    find_gaps,
    merge_closed,
)
from maq_markets.binance.models import to_utc

log = logging.getLogger(__name__)

TIMEFRAME = "M15"
PERIOD = timedelta(minutes=15)
RULES_EVERY = timedelta(hours=6)
CLOCK_EVERY = timedelta(minutes=10)
RETENTION_EVERY = timedelta(hours=1)
SKEW_WARN_MS = 1000
SKEW_REFUSE_MS = 5000
MAX_BACKOFF_SECONDS = 60
FORBIDDEN_BACKOFF_SECONDS = 600
HISTORY_CANDLES = 1000  # first load: about ten days of M15
MAX_GAP_FILLS_PER_POLL = 3
BARS_CACHE_SECONDS = 2.0
REPAIR_WINDOW = timedelta(seconds=60)  # a candle stored this soon after its close may be repaired


@dataclass
class CryptoQuote:
    bid: float
    ask: float
    time: datetime  # when TECHI received it (Binance's REST bookTicker carries no event time)


@dataclass
class FeedSnapshot:
    state: ConnectionState
    detail: str
    checked_at: datetime | None = None
    last_success_at: datetime | None = None
    next_attempt_at: datetime | None = None
    quotes: dict[str, CryptoQuote] = field(default_factory=dict)
    rules: dict[str, SymbolRules] = field(default_factory=dict)
    rules_at: datetime | None = None
    clock_at: datetime | None = None
    last_closed: dict[str, datetime | None] = field(default_factory=dict)
    gaps: dict[str, list[tuple[datetime, datetime]]] = field(default_factory=dict)
    candles_stored: int = 0
    invalid_rows: int = 0
    conflicts: int = 0
    failures: int = 0
    deferred: str | None = None  # the last call the weight budget postponed


class BinanceFeed:
    def __init__(
        self,
        settings: ApiSettings,
        database: Database,
        recorder: EventRecorder,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.recorder = recorder
        self._transport = transport
        self._clock = clock
        self._on_change = on_change
        self._client: BinancePublicClient | None = None
        self._loaded: set[str] = set()
        self._retention_at: datetime | None = None
        self._snapshot_at: datetime | None = None
        self._recorded: tuple[str, str] | None = None
        self._bars_cache: dict[tuple[str, str, int], tuple[float, list[Candle], Candle | None]] = {}
        self._lock = asyncio.Lock()
        if not settings.binance_enabled:
            state, detail = ConnectionState.NOT_CONFIGURED, "off (MAQ_BINANCE_ENABLED is not 1)"
        elif not settings.binance_reachability_passed:
            state, detail = ConnectionState.ERROR, (
                "region_gate_not_passed: record T-BINR-01 in MAQ_BINANCE_REACHABILITY_PASSED first")  # fmt: skip
        else:
            state, detail = ConnectionState.DISCONNECTED, "not polled yet"
        self.snapshot = FeedSnapshot(state=state, detail=detail)

    # ------------------------------------------------------------------ properties
    @property
    def symbols(self) -> tuple[str, ...]:
        return self.settings.binance_symbols

    @property
    def active(self) -> bool:
        """Enabled and allowed to call Binance (T-BINR-04)."""
        return self.settings.binance_enabled and bool(self.settings.binance_reachability_passed)

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    def client(self) -> BinancePublicClient:
        if self._client is None:
            self._client = BinancePublicClient(self.settings.binance_host,
                                               transport=self._transport, clock=self._clock)  # fmt: skip
        return self._client

    # ------------------------------------------------------------------ polling
    async def poll_once(self) -> FeedSnapshot:
        async with self._lock:
            await self._poll()
            self._record_state()
            if self._on_change is not None:
                self._on_change()
            return self.snapshot

    async def run_forever(self) -> None:
        if not self.active:
            self._record_state()
            return  # off, or the gate is not recorded: nothing is ever sent to Binance
        while True:
            try:
                await self.poll_once()
            except Exception:  # keep running; the error shows up as state
                log.exception("binance poll failed")
            await asyncio.sleep(self.settings.market_poll_seconds)

    async def close(self) -> None:
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.close()
            self._client = None

    async def _poll(self) -> None:
        snap = self.snapshot
        now = self._now()
        if not self.active:
            return
        if snap.next_attempt_at is not None and now < snap.next_attempt_at:
            return
        snap.checked_at = now
        try:
            client = self.client()
        except HostNotAllowed as error:
            snap.state, snap.detail = ConnectionState.ERROR, str(error)
            snap.next_attempt_at = now + timedelta(seconds=FORBIDDEN_BACKOFF_SECONDS)
            return
        try:
            await self._sync_clock(client, now)
            await self._refresh_rules(client, now)
            await self._read_quotes(client, now)
            await self._read_candles(client)
            self._apply_retention(now)
        except BinanceRateLimited as error:  # includes 418 (banned)
            banned = isinstance(error, BinanceBanned)
            self._fail(ConnectionState.ERROR, ("banned by Binance (418): " if banned else
                       "rate limited by Binance (429): ") + str(error), now,
                       until=to_utc(int(error.until * 1000)))  # fmt: skip
            self._event(Severity.CRITICAL if banned else Severity.WARNING,
                        "binance_banned" if banned else "binance_rate_limited", str(error))  # fmt: skip
            return
        except BinanceForbidden as error:
            self._fail(ConnectionState.ERROR, str(error), now,
                       until=now + timedelta(seconds=FORBIDDEN_BACKOFF_SECONDS))  # fmt: skip
            return
        except BinanceError as error:
            self._fail(ConnectionState.DISCONNECTED, str(error), now)
            return
        snap.failures, snap.next_attempt_at = 0, None
        snap.last_success_at = now
        if abs(client.skew_ms) > SKEW_REFUSE_MS:
            snap.state = ConnectionState.ERROR
            snap.detail = f"clock_skew: Binance's clock differs by {client.skew_ms} ms"
        else:
            snap.state, snap.detail = ConnectionState.CONNECTED, "public market data"

    def _fail(self, state: ConnectionState, detail: str, now: datetime,
              until: datetime | None = None) -> None:  # fmt: skip
        snap = self.snapshot
        snap.state, snap.detail = state, detail[:500]
        snap.failures += 1
        backoff = min(MAX_BACKOFF_SECONDS,
                      self.settings.market_poll_seconds * 2 ** min(snap.failures, 6))  # fmt: skip
        snap.next_attempt_at = until or now + timedelta(seconds=backoff)

    async def _sync_clock(self, client: BinancePublicClient, now: datetime) -> None:
        snap = self.snapshot
        if snap.clock_at is not None and now - snap.clock_at < CLOCK_EVERY:
            return
        await client.server_time()
        snap.clock_at = now
        if abs(client.skew_ms) > SKEW_WARN_MS:
            self._event(Severity.WARNING, "binance_clock_skew",
                        f"Binance's clock differs from this host by {client.skew_ms} ms")  # fmt: skip

    async def _refresh_rules(self, client: BinancePublicClient, now: datetime) -> None:
        snap = self.snapshot
        if snap.rules and snap.rules_at is not None and now - snap.rules_at < RULES_EVERY:
            return
        priority = Priority.OPTIONAL if snap.rules else Priority.RECOVERY
        try:
            rules = await client.exchange_info(self.symbols, priority=priority)
        except BudgetDeferred as deferred:
            snap.deferred = str(deferred)
            return
        before = {s: r.status for s, r in snap.rules.items()}
        snap.rules, snap.rules_at = rules, now
        for symbol in self.symbols:
            if symbol not in rules:
                self._event(Severity.WARNING, "binance_symbol_unknown",
                            f"{symbol} is not listed by Binance")  # fmt: skip
            elif before.get(symbol) not in (None, rules[symbol].status):
                self._event(Severity.WARNING, "binance_symbol_status",
                            f"{symbol} is now {rules[symbol].status}")  # fmt: skip
        with self.database.session() as session:
            for rule in rules.values():
                key = f"{BINANCE_SPOT}:{rule.symbol}"
                row = session.get(MarketInstrument, key) or MarketInstrument(
                    id=key, engine=BINANCE_SPOT, symbol=rule.symbol, asset_class="crypto")  # fmt: skip
                row.base_asset, row.quote_asset = rule.base_asset, rule.quote_asset
                row.status, row.filters, row.metadata_fetched_at = rule.status, rule.filters, now
                session.add(row)

    async def _read_quotes(self, client: BinancePublicClient, now: datetime) -> None:
        try:
            quotes: dict[str, BookTicker] = await client.book_tickers(self.symbols)
        except BudgetDeferred as deferred:  # keep the old quotes; they age into "stale"
            self.snapshot.deferred = str(deferred)
            return
        for symbol, quote in quotes.items():
            self.snapshot.quotes[symbol] = CryptoQuote(float(quote.bid), float(quote.ask),
                                                       quote.received_at)  # fmt: skip
        # Phase 3.5: the quote history (as for MT5, at most every snapshot_persist_seconds) marks
        # open crypto PAPER positions on the equity curve.
        due = (
            self._snapshot_at is None
            or (now - self._snapshot_at).total_seconds() >= self.settings.snapshot_persist_seconds
        )
        if quotes and due:
            self._snapshot_at = now
            with self.database.session() as session:
                for symbol, quote in quotes.items():
                    session.add(MarketSnapshot(instrument=symbol, bid=float(quote.bid),
                                               ask=float(quote.ask), quote_time=quote.received_at,
                                               observed_at=quote.received_at, source="binance",
                                               data_origin="market"))  # fmt: skip

    # ------------------------------------------------------------------ candles
    def _stored_opens(self, symbol: str) -> dict[datetime, Candle]:
        with self.database.session() as session:
            rows = session.scalars(
                select(MarketCandle)
                .where(
                    MarketCandle.engine == BINANCE_SPOT,
                    MarketCandle.symbol == symbol,
                    MarketCandle.timeframe == TIMEFRAME,
                )
                .order_by(MarketCandle.open_time.desc())
                .limit(HISTORY_CANDLES)
            ).all()
            return {row.open_time: _candle_of(row) for row in rows}

    async def _read_candles(self, client: BinancePublicClient) -> None:
        snap = self.snapshot
        server_now = to_utc(client.server_now_ms())
        for symbol in self.symbols:
            last = snap.last_closed.get(symbol)
            if symbol in self._loaded and last is not None and server_now < last + 2 * PERIOD:
                if not snap.gaps.get(symbol):
                    continue  # no new candle has closed since the last read
            stored = self._stored_opens(symbol)
            if symbol not in self._loaded or last is None:
                fetched, invalid = await client.klines(symbol, TIMEFRAME, limit=HISTORY_CANDLES)
                self._loaded.add(symbol)
            else:
                fetched, invalid = await client.klines(symbol, TIMEFRAME, start=last + PERIOD,
                                                       limit=HISTORY_CANDLES)  # fmt: skip
            self._store(symbol, stored, fetched, invalid)
            await self._fill_gaps(client, symbol)

    def _store(self, symbol: str, stored: dict[datetime, Candle], fetched: list[Candle],
               invalid: int) -> None:  # fmt: skip
        snap = self.snapshot
        merged = merge_closed(stored, fetched)
        snap.invalid_rows += invalid
        if invalid:
            self._event(Severity.WARNING, "binance_invalid_candles",
                        f"{invalid} {symbol} candle(s) rejected (shape or OHLC)")  # fmt: skip
        if merged.conflicts:
            repaired, kept = self._repair(symbol, merged.conflicts)
            if repaired:
                self._event(Severity.INFO, "binance_candle_repaired",
                            f"{repaired} {symbol} candle(s) stored before Binance had finalised them "
                            "were updated to Binance's version")  # fmt: skip
            if kept:
                snap.conflicts += kept
                self._event(Severity.WARNING, "binance_candle_conflict",
                            f"{kept} {symbol} closed candle(s) changed after closing;"
                            " the first version is kept")  # fmt: skip
        if merged.inserted:
            with self.database.session() as session:
                for candle in merged.inserted:
                    session.add(_row_of(candle))
            snap.candles_stored += len(merged.inserted)
        opens = list(stored) + [c.open_time for c in merged.inserted]
        snap.last_closed[symbol] = max(opens) if opens else None
        snap.gaps[symbol] = find_gaps(opens, TIMEFRAME)

    def _repair(self, symbol: str, conflicts: list[Candle]) -> tuple[int, int]:
        """Binance's version wins for a candle stored within ``REPAIR_WINDOW`` of its close (it was
        read before Binance finalised it); an older stored candle that changes stays a conflict."""
        repaired = kept = 0
        with self.database.session() as session:
            for candle in conflicts:
                row = session.scalars(select(MarketCandle).where(
                    MarketCandle.engine == BINANCE_SPOT, MarketCandle.symbol == symbol,
                    MarketCandle.timeframe == candle.timeframe,
                    MarketCandle.open_time == candle.open_time)).first()  # fmt: skip
                if row is None:
                    continue
                early = row.received_at - row.close_time
                if early <= REPAIR_WINDOW:
                    row.open, row.high, row.low, row.close = (candle.open, candle.high, candle.low,
                                                              candle.close)  # fmt: skip
                    row.volume, row.quote_volume, row.trades = (candle.volume, candle.quote_volume,
                                                                candle.trades)  # fmt: skip
                    row.received_at = self._now()
                    repaired += 1
                else:
                    kept += 1
        return repaired, kept

    async def _fill_gaps(self, client: BinancePublicClient, symbol: str) -> None:
        snap = self.snapshot
        for start, end in list(snap.gaps.get(symbol, []))[:MAX_GAP_FILLS_PER_POLL]:
            fetched, invalid = await client.klines(symbol, TIMEFRAME, start=start, end=end,
                                                   limit=HISTORY_CANDLES)  # fmt: skip
            self._store(symbol, self._stored_opens(symbol), fetched, invalid)

    def _apply_retention(self, now: datetime) -> None:
        if self._retention_at is not None and now - self._retention_at < RETENTION_EVERY:
            return
        self._retention_at = now
        cutoff = now - timedelta(days=self.settings.binance_candle_retention_days)
        with self.database.session() as session:
            session.execute(delete(MarketCandle).where(MarketCandle.engine == BINANCE_SPOT,
                                                       MarketCandle.open_time < cutoff))  # fmt: skip

    # ------------------------------------------------------------------ live bars (charts)
    async def live_bars(self, symbol: str, timeframe: str,
                        count: int) -> tuple[list[Candle], Candle | None]:  # fmt: skip
        """Closed candles and the forming one, read now for a chart (cached 2 s per series).

        Charts may ask for any timeframe; only M15 is stored. Several open dashboards share one
        Binance call per series every 2 s, so the weight budget is not multiplied by viewers.
        """
        key = (symbol, timeframe, count)
        now = self._clock()
        cached = self._bars_cache.get(key)
        if cached is not None and now - cached[0] < BARS_CACHE_SECONDS:
            return cached[1], cached[2]
        fetched, _ = await self.client().klines(symbol, timeframe, limit=count + 1,
                                                priority=Priority.LIVE)  # fmt: skip
        closed = [c for c in fetched if c.closed][-count:]
        forming = next((c for c in reversed(fetched) if not c.closed), None)
        self._bars_cache[key] = (now, closed, forming)
        if len(self._bars_cache) > 64:  # a few series per viewer; drop the oldest
            oldest = min(self._bars_cache, key=lambda k: self._bars_cache[k][0])
            del self._bars_cache[oldest]
        return closed, forming

    # ------------------------------------------------------------------ views
    def candles(self, symbol: str, limit: int = 200) -> list[Candle]:
        """Stored closed M15 candles, oldest first."""
        stored = self._stored_opens(symbol.upper())
        return [stored[t] for t in sorted(stored)][-limit:]

    def threshold(self, symbol: str) -> int:
        return threshold_for(symbol, self.settings.stale_after_seconds,
                             self.settings.stale_overrides, engine=BINANCE_SPOT)  # fmt: skip

    def verdict(self, symbol: str, *, now: datetime | None = None) -> Verdict:
        snap = self.snapshot
        quote = snap.quotes.get(symbol)
        rule = snap.rules.get(symbol)
        return classify(symbol, quote.time if quote else None, now=now or self._now(),
                        threshold_seconds=self.threshold(symbol),
                        connected=snap.state == ConnectionState.CONNECTED,
                        engine=BINANCE_SPOT, exchange_status=rule.status if rule else None)  # fmt: skip

    def health(self) -> dict[str, Any]:
        snap = self.snapshot
        client = self._client
        return {
            "engine": BINANCE_SPOT,
            "enabled": self.settings.binance_enabled,
            "gate_passed_on": self.settings.binance_reachability_passed,
            "host": self.settings.binance_host,
            "state": snap.state.value,
            "detail": snap.detail,
            "checked_at": snap.checked_at,
            "last_success_at": snap.last_success_at,
            "next_attempt_at": snap.next_attempt_at,
            "clock_skew_ms": client.skew_ms if client else None,
            "latency_ms": client.last_latency_ms if client else None,
            "rate_limit": None
            if client is None
            else {
                "used_share": round(client.used_share(), 4),
                "limit": client.weight_limit,
                "budget": client.budget_state(),
                "blocked_until": to_utc(int(client.blocked_until * 1000))
                if client.blocked_until
                else None,
            },
            "deferred": snap.deferred,
            "candles_stored": snap.candles_stored,
            "invalid_rows": snap.invalid_rows,
            "conflicts": snap.conflicts,
            "gaps": {s: len(g) for s, g in snap.gaps.items()},
            "symbols": list(self.symbols),
            "halt": _halt_view(),
        }

    # ------------------------------------------------------------------ records
    def _event(self, severity: Severity, code: str, message: str) -> None:
        with contextlib.suppress(Exception), self.database.session() as session:
            self.recorder.record(session, EventCategory.MARKET_DATA, severity, code, message,
                                 source="binance-feed")  # fmt: skip

    def _record_state(self) -> None:
        """One ``provider_status`` row per state change, never one per poll."""
        snap = self.snapshot
        key = (snap.state.value, snap.detail.split(":", 1)[0])
        if key == self._recorded:
            return
        self._recorded = key
        client = self._client
        with contextlib.suppress(Exception), self.database.session() as session:
            session.add(ProviderStatus(
                engine=BINANCE_SPOT, component="rest", state=snap.state.value, detail=snap.detail,
                latency_ms=client.last_latency_ms if client else None,
                rate_limit={"used_share": round(client.used_share(), 4),
                            "limit": client.weight_limit} if client else None,
            ))  # fmt: skip


def _row_of(candle: Candle) -> MarketCandle:
    return MarketCandle(
        engine=BINANCE_SPOT, symbol=candle.symbol, timeframe=candle.timeframe,
        open_time=candle.open_time, close_time=candle.close_time, open=candle.open,
        high=candle.high, low=candle.low, close=candle.close, volume=candle.volume,
        quote_volume=candle.quote_volume, trades=candle.trades, source=candle.source,
    )  # fmt: skip


def _candle_of(row: MarketCandle) -> Candle:
    return Candle(
        symbol=row.symbol, timeframe=row.timeframe, open_time=row.open_time,
        close_time=row.close_time, open=row.open, high=row.high, low=row.low, close=row.close,
        volume=row.volume, quote_volume=row.quote_volume, trades=row.trades, closed=True,
        source=row.source,
    )  # fmt: skip


def _halt_view() -> dict[str, Any]:
    """The kill switches that stop the crypto engine (crypto plan phase 0)."""
    from maq_api.services.engine_guard import engine_switch, global_switch

    def one(state: Any) -> dict[str, Any] | None:
        if state is None:
            return None
        return {"mode": state.mode.value, "reason": state.reason,
                "engaged_at": state.engaged_at, "engaged_by": state.engaged_by}  # fmt: skip

    crypto, everything = engine_switch("binance_spot").state(), global_switch().state()
    return {"halted": crypto is not None or everything is not None,
            "crypto": one(crypto), "global": one(everything)}  # fmt: skip
