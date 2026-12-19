"""Broker-side glue for the execution authorization boundary (``maq_core.safety``).

* :func:`venue_of` classifies a broker: only the in-process ``PaperBroker`` is
  a simulated venue; everything else (MT5, the gateway, unknown classes) is a
  broker venue and subject to the Phase 1 lock.
* :func:`authorize` is what write methods call first.
* :class:`ReadOnlyBroker` exposes only the read half of the ``Broker``
  interface. The dashboard API holds one of these, so it has no write method
  to call in the first place.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from maq_brokers.base import Broker, Subscription
from maq_brokers.paper import PaperBroker
from maq_core.domain import (
    AccountState,
    Bar,
    ClosedTrade,
    Deal,
    OrderResult,
    Position,
    SymbolSpec,
    Tick,
    Timeframe,
    WorkingOrder,
)
from maq_core.safety import (
    Authorization,
    Venue,
    WriteAction,
    WriteOrigin,
    WriteRequest,
    require_broker_write,
)


def venue_of(broker: object) -> Venue:
    if type(broker) is PaperBroker:  # exact type: a subclass may override the simulation
        return Venue.PAPER
    if isinstance(broker, ReadOnlyBroker):
        return venue_of(broker.inner)
    return Venue.BROKER


def authorize(
    broker: object,
    action: WriteAction,
    *,
    source: str,
    symbol: str | None = None,
    account_kind: str | None = None,
    stop_loss: float | None = None,
    volume: float | None = None,
    origin: WriteOrigin = WriteOrigin.STRATEGY,
    account_server: str | None = None,
    account_login: str | None = None,
) -> Authorization:
    """Raise ``BrokerWriteRefused`` unless this write to ``broker`` is authorized."""
    return require_broker_write(
        WriteRequest(
            action=action,
            venue=venue_of(broker),
            source=source,
            symbol=symbol,
            account_kind=account_kind,
            stop_loss=stop_loss,
            volume=volume,
            origin=origin,
            account_server=account_server,
            account_login=account_login,
        )
    )


class ReadOnlyBroker:
    """The read-only half of a broker. There is deliberately no submit/close/modify/cancel."""

    def __init__(self, inner: Broker) -> None:
        self.inner = inner

    @property
    def name(self) -> str:
        return self.inner.name

    async def connect(self) -> None:
        await self.inner.connect()

    async def close(self) -> None:
        await self.inner.close()

    async def account(self) -> AccountState:
        return await self.inner.account()

    async def symbol_spec(self, symbol: str) -> SymbolSpec:
        return await self.inner.symbol_spec(symbol)

    async def tick(self, symbol: str) -> Tick:
        return await self.inner.tick(symbol)

    async def bars(self, symbol: str, timeframe: Timeframe, count: int) -> list[Bar]:
        return await self.inner.bars(symbol, timeframe, count)

    async def positions(self, symbol: str | None = None) -> list[Position]:
        return await self.inner.positions(symbol)

    async def rates_range(self, symbol: str, timeframe: Timeframe, server_from: datetime,
                          server_to: datetime) -> list[dict[str, Any]]:  # fmt: skip
        """Read only (historical export), if the inner broker offers it."""
        reader = getattr(self.inner, "rates_range", None)
        if reader is None:
            raise NotImplementedError("this broker offers no historical date-range export")
        result: list[dict[str, Any]] = await reader(symbol, timeframe, server_from, server_to)
        return result

    async def bars_before(self, symbol: str, timeframe: Timeframe, before: datetime, count: int) -> Any:
        """Read only (a chart's older candles), if the inner broker offers it."""
        reader = getattr(self.inner, "bars_before", None)
        if reader is None:
            raise NotImplementedError("this broker offers no older candles")
        return await reader(symbol, timeframe, before, count)

    async def terminal_facts(self) -> dict[str, Any]:
        reader = getattr(self.inner, "terminal_facts", None)
        return {} if reader is None else dict(await reader())

    async def working_orders(self, symbol: str | None = None) -> list[WorkingOrder]:
        return await self.inner.working_orders(symbol)

    async def closed_trades(self, since: datetime | None = None) -> list[ClosedTrade]:
        return await self.inner.closed_trades(since)

    async def deals(self, since: datetime | None = None) -> list[Deal]:
        """Read only: the broker's trade deals, if the inner broker offers them (else ``DealsUnsupported``)."""
        reader = getattr(self.inner, "deals", None)
        if reader is None:
            from maq_brokers.gateway import DealsUnsupported

            raise DealsUnsupported("this broker offers no deal history")
        result: list[Deal] = await reader(since)
        return result

    async def find_order(self, client_order_id: str) -> OrderResult | None:
        return await self.inner.find_order(client_order_id)

    async def available_symbols(self) -> list[str] | None:
        """Symbol names the broker offers, or None when it cannot list them."""
        lister = getattr(self.inner, "available_symbols", None)
        if lister is None:
            return None
        names: list[str] = await lister()
        return names

    async def link_status(self) -> dict[str, Any] | None:
        """The gateway's ``/status`` or the terminal's link state (read-only), if offered."""
        status = getattr(self.inner, "status", None)
        if status is not None:
            data: dict[str, Any] = await status()
            return data
        terminal = getattr(self.inner, "terminal_status", None)
        if terminal is not None:
            return {"terminal": await terminal()}
        return None

    def events(self) -> Subscription:
        return self.inner.events()
