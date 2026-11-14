"""Read-only view of the MT5 demo account through the gateway (Windows).

The monitor holds a ``ReadOnlyBroker`` -- there is no submit, close, modify or
cancel to call. It polls the gateway for account, quotes, positions and
closed trades, keeps the latest values in memory, stores quotes in
``market_snapshots`` (bounded) and records link changes in ``broker_status``.

Without ``MAQ_GATEWAY_URL`` / ``MAQ_GATEWAY_TOKEN`` the state is
``not_configured``; when the gateway is down it is ``disconnected``. Values
are never invented: unknown stays unknown, and each value carries its age.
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
from sqlalchemy import delete, func, select

from maq_api.db.models import BrokerStatus, MarketSnapshot
from maq_api.db.session import Database
from maq_api.redaction import mask_login
from maq_api.services.events import EventRecorder
from maq_api.settings import ApiSettings
from maq_api.status import ConnectionState, DataOrigin, EventCategory, Severity
from maq_brokers.base import Broker, BrokerConnectionError, BrokerError, NoPriceError
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.safety import ReadOnlyBroker
from maq_core.domain import AccountState, ClosedTrade, Position, Tick

log = logging.getLogger(__name__)


@dataclass
class QuoteState:
    instrument: str
    bid: float | None = None
    ask: float | None = None
    quote_time: datetime | None = None
    observed_at: datetime | None = None
    error: str | None = None


@dataclass
class BrokerSnapshot:
    state: ConnectionState
    detail: str | None = None
    checked_at: datetime | None = None
    last_ok_at: datetime | None = None
    latency_ms: float | None = None
    gateway_version: str | None = None
    gateway_execution: str | None = None
    account: AccountState | None = None
    account_at: datetime | None = None
    positions: list[Position] | None = None
    positions_error: str | None = None
    deals: list[ClosedTrade] | None = None
    deals_error: str | None = None
    quotes: dict[str, QuoteState] = field(default_factory=dict)

    @property
    def origin(self) -> DataOrigin:
        if self.account is None:
            return DataOrigin.UNAVAILABLE
        return {
            "demo": DataOrigin.DEMO,
            "real": DataOrigin.REAL,
            "contest": DataOrigin.CONTEST,
        }.get(self.account.kind.value, DataOrigin.UNKNOWN)


BrokerFactory = Callable[[], Broker]


class MarketMonitor:
    def __init__(
        self,
        settings: ApiSettings,
        database: Database,
        recorder: EventRecorder,
        *,
        broker_factory: BrokerFactory | None = None,
        health_transport: httpx.AsyncBaseTransport | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.recorder = recorder
        self._factory = broker_factory
        self._health_transport = health_transport
        self._on_change = on_change
        self._broker: ReadOnlyBroker | None = None
        self._instruments: tuple[str, ...] = settings.instruments
        initial = (
            ConnectionState.DISCONNECTED if self.configured else ConnectionState.NOT_CONFIGURED
        )
        self.snapshot = BrokerSnapshot(
            state=initial,
            detail=None if self.configured else "MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN not set",
        )
        self._last_recorded_state: str | None = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self._factory is not None or self.settings.gateway_configured

    def set_instruments(self, instruments: tuple[str, ...]) -> None:
        self._instruments = instruments

    @property
    def instruments(self) -> tuple[str, ...]:
        return self._instruments

    def _make_broker(self) -> ReadOnlyBroker:
        if self._factory is not None:
            return ReadOnlyBroker(self._factory())
        assert self.settings.gateway_url and self.settings.gateway_token
        return ReadOnlyBroker(
            Mt5GatewayBroker(
                self.settings.gateway_url,
                token=self.settings.gateway_token,
                follow_events=False,
                timeout=5.0,
            )
        )

    # ------------------------------------------------------------------ polling
    async def poll_once(self) -> BrokerSnapshot:
        async with self._lock:
            await self._poll()
            self._persist()
            if self._on_change is not None:
                self._on_change()
            return self.snapshot

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:  # keep monitoring; the error shows up as state
                log.exception("market poll failed")
            await asyncio.sleep(self.settings.market_poll_seconds)

    async def close(self) -> None:
        if self._broker is not None:
            with contextlib.suppress(Exception):
                await self._broker.close()
            self._broker = None

    async def _poll(self) -> None:
        snap = self.snapshot
        now = datetime.now(UTC)
        snap.checked_at = now
        if not self.configured:
            snap.state = ConnectionState.NOT_CONFIGURED
            return
        await self._health()
        start = time.perf_counter()
        try:
            if self._broker is None:
                broker = self._make_broker()
                await broker.connect()
                self._broker = broker
            account = await self._broker.account()
        except BrokerConnectionError as error:
            await self._drop(ConnectionState.DISCONNECTED, str(error))
            return
        except BrokerError as error:  # e.g. wrong token
            await self._drop(ConnectionState.ERROR, str(error))
            return
        snap.latency_ms = (time.perf_counter() - start) * 1000
        snap.account, snap.account_at = account, now
        snap.last_ok_at = now
        snap.state, snap.detail = ConnectionState.CONNECTED, None
        broker = self._broker
        try:
            snap.positions, snap.positions_error = await broker.positions(), None
        except BrokerError as error:
            # Unknown is not empty: keep the error, drop the stale list.
            snap.positions, snap.positions_error = None, str(error)
        try:
            since = now - timedelta(days=7)
            snap.deals, snap.deals_error = await broker.closed_trades(since), None
        except BrokerError as error:
            snap.deals, snap.deals_error = None, str(error)
        for instrument in self._instruments:
            quote = snap.quotes.setdefault(instrument, QuoteState(instrument))
            try:
                tick: Tick = await broker.tick(instrument)
            except (NoPriceError, BrokerError) as error:
                quote.error = str(error)
                continue
            quote.bid, quote.ask, quote.quote_time = tick.bid, tick.ask, tick.time
            quote.observed_at, quote.error = now, None
        stale = [
            q for q in snap.quotes.values() if q.quote_time and self.age(q.quote_time) is not None
            and (self.age(q.quote_time) or 0) > self.settings.stale_after_seconds
        ]  # fmt: skip
        if stale and len(stale) == len([q for q in snap.quotes.values() if q.quote_time]):
            snap.state = ConnectionState.STALE
            snap.detail = "connected, but every quote is older than the stale threshold"

    async def _health(self) -> None:
        if self._factory is not None or not self.settings.gateway_url:
            return
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.gateway_url, timeout=3.0, transport=self._health_transport
            ) as client:
                response = await client.get("/health")
            data = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            data = {}
        self.snapshot.gateway_version = data.get("version")
        self.snapshot.gateway_execution = data.get("execution")

    async def _drop(self, state: ConnectionState, detail: str) -> None:
        snap = self.snapshot
        snap.state, snap.detail = state, detail[:500]
        snap.positions = None
        snap.positions_error = "broker not connected"
        await self.close()

    # ------------------------------------------------------------------ persistence
    def _persist(self) -> None:
        snap = self.snapshot
        with self.database.session() as session:
            if snap.state.value != self._last_recorded_state:
                kind = snap.account.kind.value if snap.account else None
                session.add(
                    BrokerStatus(
                        venue="mt5-gateway",
                        state=snap.state.value,
                        account_kind=kind,
                        server=(snap.account.server if snap.account else None),
                        latency_ms=snap.latency_ms,
                        detail=snap.detail,
                    )
                )
                severity = (
                    Severity.INFO
                    if snap.state in (ConnectionState.CONNECTED, ConnectionState.NOT_CONFIGURED)
                    else Severity.WARNING
                )
                self.recorder.record(
                    session, EventCategory.BROKER, severity, f"broker_{snap.state.value}",
                    f"MT5 gateway is {snap.state.value}" + (f": {snap.detail}" if snap.detail else ""),
                    details={"account_kind": kind},
                )  # fmt: skip
                if snap.account is not None and snap.account.kind.value != "demo":
                    self.recorder.record(
                        session, EventCategory.SAFETY, Severity.CRITICAL, "non_demo_account",
                        f"the gateway reports a {snap.account.kind.value.upper()} account; "
                        "it is shown read-only and can never be traded",
                    )  # fmt: skip
                self._last_recorded_state = snap.state.value
            origin = snap.origin.value
            for quote in snap.quotes.values():
                if quote.observed_at == snap.checked_at and quote.bid and quote.ask:
                    assert quote.quote_time is not None
                    session.add(
                        MarketSnapshot(
                            instrument=quote.instrument,
                            bid=quote.bid,
                            ask=quote.ask,
                            quote_time=quote.quote_time,
                            observed_at=quote.observed_at,
                            source="mt5-gateway",
                            data_origin=origin,
                        )
                    )
            session.flush()
            total = session.scalar(select(func.count(MarketSnapshot.id))) or 0
            if total > self.settings.snapshot_retention:
                cutoff = session.scalar(
                    select(MarketSnapshot.id)
                    .order_by(MarketSnapshot.id)
                    .offset(total - self.settings.snapshot_retention - 1)
                    .limit(1)
                )
                if cutoff is not None:
                    session.execute(delete(MarketSnapshot).where(MarketSnapshot.id <= cutoff))

    # ------------------------------------------------------------------ views
    @staticmethod
    def age(when: datetime | None) -> float | None:
        if when is None:
            return None
        return max((datetime.now(UTC) - when).total_seconds(), 0.0)

    def account_view(self) -> dict[str, Any] | None:
        account = self.snapshot.account
        if account is None:
            return None
        return {
            "kind": account.kind.value,
            "origin": self.snapshot.origin.value,
            "currency": account.currency,
            "balance": account.balance,
            "equity": account.equity,
            "margin": account.margin,
            "margin_free": account.margin_free,
            "margin_level": account.margin_level,
            "leverage": account.leverage,
            "login_masked": mask_login(account.login),
            "server": account.server,
            "trade_allowed_by_broker": account.trade_allowed,
            "as_of": self.snapshot.account_at,
            "age_seconds": self.age(self.snapshot.account_at),
        }
