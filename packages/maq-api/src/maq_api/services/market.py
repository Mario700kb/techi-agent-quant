"""Read-only view of the MT5 Demo account through the gateway.

Connection model: MT5 terminal → maq-gateway (Windows) → this monitor
(server-side, holds the bearer token) → the dashboard (browser, never sees
the token). The API may run on the same Windows machine (gateway on
127.0.0.1) or on another machine reaching the gateway over a private link;
``maq_api.services.runtime`` reports which.

* **Read-only by construction.** The monitor holds a ``ReadOnlyBroker``: there
  is no submit, close, modify or cancel to call.
* **DEMO only (Phase 2).** A non-demo account (the gateway's 423, or a
  non-demo account type) moves the link to ``rejected``; no balances,
  positions or quotes are kept while it lasts.
* **Unknown is not zero.** Failures keep values ``None`` (never 0 or []) and
  quotes kept from before a failure are reported STALE.
* **Endpoint policy.** Public or unverifiable gateway URLs are refused before
  any request (``maq_api.services.endpoint``).
* **Reconnection.** Failures back off exponentially (poll interval * 2^n,
  capped); the next attempt time is reported.
* **Broker symbol names.** ``XAUUSD`` is resolved to the broker's name
  (``XAUUSD.a``, ``XAUUSDm`` …) from the gateway's symbol list.
* **Account transitions (v03.4.8, F-01/F-03).** While an MT5 account switch runs, the
  account state is degraded, the gateway reports its session switching/degraded, or the
  terminal is not on the database's active DEMO row (``account_gate``), the link is held:
  ``disconnected`` with the reason, no positions, deals or symbol specs, and no quote counts as
  current, so analysis, the risk decision and PAPER decisions get no live data. No backoff: the
  next poll looks again.
* **Freshness.** Every quote is classified by ``services.freshness``
  (fresh / stale / market closed / unavailable) with a per-symbol threshold.
  The gateway's report of the trade server's UTC offset is kept, so a wrong
  offset is explained instead of producing "fresh" quotes from the future.
* **Provenance (v03.4.8, F-02/F-05).** Every poll observes the account identity (server + masked
  login, ``maq_api.market_provenance``) before the reads and confirms it after them. When the
  identity changes, the quotes, symbol specs, symbol list and deals of the previous account are
  discarded before anything is read for the new one; a poll whose identity changed during the
  read keeps nothing from it. Each quote carries the identity it was read under, and so does
  its ``market_snapshots`` row.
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
from maq_api.market_provenance import GATEWAY_SOURCE, AccountIdentity, identity_of
from maq_api.redaction import mask_login
from maq_api.services.endpoint import EndpointCheck, check_gateway_url
from maq_api.services.events import EventRecorder
from maq_api.services.freshness import Freshness, Verdict, classify, threshold_for
from maq_api.services.market_status import TradeStatus
from maq_api.settings import ApiSettings
from maq_api.status import ConnectionState, DataOrigin, EventCategory, Severity
from maq_brokers.base import (
    AccountNotAllowedError,
    AccountTransitionError,
    Broker,
    BrokerConnectionError,
    BrokerError,
    NoPriceError,
)
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.safety import ReadOnlyBroker
from maq_core.domain import AccountState, ClosedTrade, Position, Tick
from maq_risk.sizing import RefusalCode, SizingRefused

log = logging.getLogger(__name__)
TERMINAL_BUILD_KEY = "mt5_terminal_build"  # dashboard_settings: the last build the gateway reported

MAX_BACKOFF_SECONDS = 120
SYMBOL_REFRESH_POLLS = 30
GOLD = "XAUUSD"
TRADE_STATUS_EVERY = timedelta(seconds=30)  # OD-66: how often the terminal is asked whether gold may be traded


@dataclass
class QuoteState:
    instrument: str
    broker_symbol: str | None = None
    bid: float | None = None
    ask: float | None = None
    quote_time: datetime | None = None
    observed_at: datetime | None = None
    error: str | None = None
    identity: AccountIdentity | None = None  # the account the quote was read under


@dataclass
class BrokerSnapshot:
    state: ConnectionState
    detail: str | None = None
    checked_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_error_at: datetime | None = None
    consecutive_failures: int = 0
    next_retry_at: datetime | None = None
    latency_ms: float | None = None
    gateway_reachable: bool | None = None
    gateway_version: str | None = None
    gateway_execution: str | None = None
    account: AccountState | None = None
    account_at: datetime | None = None
    rejected_kind: str | None = None
    login_masked: str | None = None
    terminal: dict[str, Any] | None = None
    positions: list[Position] | None = None
    positions_error: str | None = None
    deals: list[ClosedTrade] | None = None
    deals_error: str | None = None
    quotes: dict[str, QuoteState] = field(default_factory=dict)
    available_symbols: list[str] | None = None
    specs: dict[str, dict[str, Any]] = field(default_factory=dict)
    server_time: dict[str, Any] | None = None  # the gateway's view of the trade server's offset
    gateway_platform: str | None = None
    gateway_uptime_seconds: float | None = None
    identity: AccountIdentity | None = None  # the account the kept data belong to
    identity_changed_at: datetime | None = None

    @property
    def origin(self) -> DataOrigin:
        if self.account is None:
            return DataOrigin.UNAVAILABLE
        return {
            "demo": DataOrigin.DEMO,
            "real": DataOrigin.REAL,
            "contest": DataOrigin.CONTEST,
            "paper": DataOrigin.PAPER,
        }.get(self.account.kind.value, DataOrigin.UNKNOWN)


BrokerFactory = Callable[[], Broker]


def resolve_symbol(
    instrument: str, available: list[str] | None, overrides: dict[str, str] | None = None
) -> str | None:
    """The broker's name for ``instrument``.

    An operator override (``MAQ_API_SYMBOL_MAP``) wins; then an exact match; then the
    shortest name starting with the instrument (ties: alphabetical). None when the
    broker does not offer it.
    """
    wanted = instrument.upper()
    if overrides and wanted in overrides:
        return overrides[wanted]
    if available is None:
        return instrument  # the broker cannot list symbols: try the plain name
    by_upper = {name.upper(): name for name in available}
    if wanted in by_upper:
        return by_upper[wanted]
    candidates = sorted(
        (n for n in available if n.upper().startswith(wanted)), key=lambda n: (len(n), n)
    )
    return candidates[0] if candidates else None


def account_company(link: dict[str, Any] | None, account: AccountState | None = None) -> str | None:
    """v03.5.0: the broker company of the ACCOUNT (gateway ``account_company`` = MT5
    ``account_info().company``, e.g. "Raw Trading Ltd"), else the account read itself, and only as a
    last resort the terminal's company (``terminal_info().company``, an older gateway)."""
    link = link or {}
    for value in (link.get("account_company"), getattr(account, "company", None),
                  (link.get("terminal") or {}).get("company")):  # fmt: skip
        if value:
            return str(value)
    return None


class MarketMonitor:
    def __init__(
        self,
        settings: ApiSettings,
        database: Database,
        recorder: EventRecorder,
        *,
        broker_factory: BrokerFactory | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        on_change: Callable[[], None] | None = None,
        terminal_id: str = "primary",
    ) -> None:
        # OD-47: a further terminal's monitor reads prices only (no positions, no deals) and stores no quote and no link
        # state: ``market_snapshots`` stays the history of primary, and TerminalMonitors stores the link.
        self.terminal_id = terminal_id
        self.settings = settings
        self.database = database
        self.recorder = recorder
        self._factory = broker_factory
        self._transport = transport
        self._on_change = on_change
        self._broker: ReadOnlyBroker | None = None
        self._instruments: tuple[str, ...] = settings.instruments
        self._polls_since_symbols = SYMBOL_REFRESH_POLLS
        self._known_build: int | None = None
        self.endpoint: EndpointCheck | None = (
            None if broker_factory is not None else check_gateway_url(settings.gateway_url)
        )
        if not self.configured:
            initial, detail = (
                ConnectionState.NOT_CONFIGURED,
                "MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN not set",
            )
        elif self.endpoint is not None and not self.endpoint.ok:
            initial, detail = ConnectionState.ERROR, f"gateway URL refused: {self.endpoint.detail}"
        else:
            initial, detail = ConnectionState.DISCONNECTED, "not polled yet"
        self.snapshot = BrokerSnapshot(state=initial, detail=detail)
        self._last_recorded_state: str | None = None
        self._deals_read_at: datetime | None = None  # the 7-day history is re-read less often
        self._snapshot_written_at: datetime | None = (
            None  # quotes go to the database at most every N s
        )
        self._snapshot_pruned_to = 0  # the highest id already pruned (quote history retention)
        self._trade: dict[str, TradeStatus] = {}  # OD-66: the terminal's word that the instrument may be traded
        self._trade_asked_at: datetime | None = None  # ... and when it was last asked, also in vain
        self._lock = asyncio.Lock()
        self._last_identity: AccountIdentity | None = None  # survives failures and rejections
        self._identity_changes: list[tuple[AccountIdentity, AccountIdentity, str]] = []
        # v03.4.8: set by the AppContext (services.account_transition / AppContext.account_hold)
        self.transition_hold: Callable[[], str | None] | None = None
        self.account_gate: Callable[[str | None, str | None], str | None] | None = None

    def held(self) -> str | None:
        """Why the terminal's data must not be used right now (an account transition), or None."""
        return self.transition_hold() if self.transition_hold is not None else None

    @property
    def configured(self) -> bool:
        return self._factory is not None or self.settings.gateway_configured

    def set_instruments(self, instruments: tuple[str, ...]) -> None:
        self._instruments = instruments
        self._polls_since_symbols = SYMBOL_REFRESH_POLLS  # resolve the new list on the next poll

    @property
    def instruments(self) -> tuple[str, ...]:
        return self._instruments

    def _verify(self) -> bool | str:
        return self.settings.gateway_ca_bundle or True

    def _make_broker(self) -> ReadOnlyBroker:
        if self._factory is not None:
            return ReadOnlyBroker(self._factory())
        assert self.settings.gateway_url and self.settings.gateway_token
        return ReadOnlyBroker(
            Mt5GatewayBroker(
                self.settings.gateway_url,
                token=self.settings.gateway_token,
                follow_events=False,
                timeout=float(self.settings.gateway_timeout_seconds),
                transport=self._transport,
                verify=self._verify(),
            )
        )

    # ------------------------------------------------------------------ polling
    async def poll_once(self, *, force: bool = False) -> BrokerSnapshot:
        async with self._lock:
            await self._poll(force=force)
            # AQ #16: the database write runs in a worker thread, never on the event loop
            await asyncio.to_thread(self._persist)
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

    async def _poll(self, *, force: bool = False) -> None:
        snap = self.snapshot
        now = datetime.now(UTC)
        if not self.configured:
            snap.state, snap.checked_at = ConnectionState.NOT_CONFIGURED, now
            return
        if self.endpoint is not None and not self.endpoint.ok:
            snap.state, snap.checked_at = ConnectionState.ERROR, now
            snap.detail = f"gateway URL refused: {self.endpoint.detail}"
            return
        if not force and snap.next_retry_at is not None and now < snap.next_retry_at:
            self._age_out(now)
            return  # backing off after a failure
        snap.checked_at = now
        hold = self.held()
        if hold is not None:  # an account switch runs (or failed): do not read the terminal
            await self._hold(hold)
            return
        await self._health()
        start = time.perf_counter()
        try:
            if self._broker is None:
                broker = self._make_broker()
                await broker.connect()
                self._broker = broker
                self._polls_since_symbols = SYMBOL_REFRESH_POLLS
            account = await self._broker.account()
            link = await self._broker.link_status()
        except AccountNotAllowedError as error:
            await self._reject(error.kind, now)
            return
        except AccountTransitionError as error:  # the gateway's own session is not idle
            await self._hold(str(error))
            return
        except BrokerConnectionError as error:
            await self._fail(ConnectionState.DISCONNECTED, str(error), now)
            return
        except BrokerError as error:  # e.g. wrong token
            await self._fail(ConnectionState.ERROR, str(error), now)
            return
        except Exception as error:  # anything unexpected: an error state, never a crash
            log.exception("gateway poll failed")
            await self._fail(ConnectionState.ERROR, f"{type(error).__name__}: {error}", now)
            return
        if account.kind.value != "demo":
            await self._reject(account.kind.value, now)
            return
        identity = self._identity_from(account, link)
        login_masked = (link or {}).get("login_masked") or mask_login(account.login)
        hold = (await asyncio.to_thread(self.account_gate, account.server, login_masked)
                if self.account_gate else None)  # AQ #16: it reads the database  # fmt: skip
        if hold is not None:  # not (yet) the active DEMO row: nothing from it is used
            await self._hold(hold)
            return
        self._observe_identity(identity, now, "observed at the start of a poll")
        snap.latency_ms = (time.perf_counter() - start) * 1000
        snap.account, snap.account_at, snap.rejected_kind = account, now, None
        snap.login_masked = login_masked
        snap.terminal = (link or {}).get("terminal")
        snap.server_time = (link or {}).get("server_time")
        snap.gateway_platform = (link or {}).get("platform")
        snap.gateway_uptime_seconds = (link or {}).get("uptime_seconds")
        snap.last_ok_at, snap.consecutive_failures, snap.next_retry_at = now, 0, None
        snap.state, snap.detail = ConnectionState.CONNECTED, None
        broker = self._broker
        await self._refresh_symbols(broker)
        prices_only = self.terminal_id != "primary"
        if not prices_only:
            try:
                snap.positions, snap.positions_error = await broker.positions(), None
            except BrokerError as error:
                snap.positions, snap.positions_error = None, str(error)  # unknown, not empty
        deals_due = not prices_only and (
            force
            or self._deals_read_at is None
            or snap.deals is None
            or (now - self._deals_read_at).total_seconds() >= self.settings.deals_poll_seconds
        )
        if deals_due:
            try:
                snap.deals, snap.deals_error = (
                    await broker.closed_trades(now - timedelta(days=7)),
                    None,
                )
                self._deals_read_at = now
            except BrokerError as error:
                snap.deals, snap.deals_error = None, str(error)
        for instrument in self._instruments:
            quote = snap.quotes.setdefault(instrument, QuoteState(instrument))
            symbol = resolve_symbol(instrument, snap.available_symbols, self.settings.symbol_map)
            quote.broker_symbol = symbol
            if symbol is None:
                quote.error = "not offered by this broker"
                continue
            try:
                tick: Tick = await broker.tick(symbol)
            except (NoPriceError, BrokerError) as error:
                quote.error = str(error)
                continue
            quote.bid, quote.ask, quote.quote_time = tick.bid, tick.ask, tick.time
            quote.observed_at, quote.error, quote.identity = now, None, identity
            if instrument not in snap.specs:
                with contextlib.suppress(BrokerError):
                    snap.specs[instrument] = (await broker.symbol_spec(symbol)).model_dump(
                        mode="json"
                    )
        await self._read_trade_status(broker, now)  # after the prices: it may never cost one
        if not await self._confirm_identity(broker, identity, now):
            return
        verdicts = [self.verdict(i) for i in self._instruments if i in snap.quotes]
        timed = [v for v in verdicts if v.state is not Freshness.UNAVAILABLE or
                 v.reason == "future_timestamp"]  # fmt: skip
        if any(v.reason == "future_timestamp" for v in timed):
            snap.detail = (
                "quotes arrive from the future: the gateway's trade-server UTC offset is wrong"
            )
        if timed and not any(v.current for v in timed):
            if all(v.state is Freshness.MARKET_CLOSED for v in timed):
                snap.detail = "connected; market closed for every monitored instrument"
            else:
                snap.state = ConnectionState.STALE
                snap.detail = snap.detail or "connected, but no monitored quote is current"

    # ------------------------------------------------------------------ provenance
    def _identity_from(self, account: AccountState, link: dict[str, Any] | None) -> AccountIdentity:
        link = link or {}
        return identity_of(account.server, link.get("login_masked") or mask_login(account.login),
                           account_company(link, account), account.kind.value,
                           previous=self._last_identity)  # fmt: skip

    async def _read_identity(self, broker: ReadOnlyBroker) -> AccountIdentity:
        """The account the terminal is on now: the gateway's ``/status`` (server, masked login,
        kind, company), else the broker's account (a direct terminal in tests and tools)."""
        link = await broker.link_status()
        if link is not None and "account_connected" in link:
            if not link.get("account_connected"):
                raise BrokerConnectionError(str(link.get("detail") or "no account connected"))
            return identity_of(link.get("server"), link.get("login_masked"),
                               account_company(link), link.get("account_kind"),
                               previous=self._last_identity)  # fmt: skip
        return self._identity_from(await broker.account(), link)

    async def read_identity(self) -> AccountIdentity | None:
        """A fresh read of the account identity (None when it cannot be read). Readers that go to
        the broker themselves (the analysis) compare it with ``snapshot.identity`` afterwards."""
        broker = self._broker
        if broker is None:
            return None
        try:
            return await self._read_identity(broker)
        except Exception:  # unknown is not "unchanged"
            return None

    def _observe_identity(self, identity: AccountIdentity, now: datetime, why: str) -> None:
        """F-05: a different account invalidates everything read from the previous one."""
        previous = self._last_identity
        if not identity.same_account(previous):
            self._invalidate()
            if previous is not None:
                self._identity_changes.append((previous, identity, why))
                self.snapshot.identity_changed_at = now
        self._last_identity = identity
        self.snapshot.identity = identity

    def _invalidate(self) -> None:
        """Forget quotes, symbol specs, the symbol list, positions and deals (re-read next)."""
        snap = self.snapshot
        snap.quotes.clear()
        snap.specs.clear()
        self._forget_trade()
        snap.available_symbols = None
        snap.positions, snap.positions_error = None, None
        snap.deals, snap.deals_error = None, None
        self._polls_since_symbols = SYMBOL_REFRESH_POLLS
        self._deals_read_at = None

    async def _confirm_identity(self, broker: ReadOnlyBroker, identity: AccountIdentity,
                                now: datetime) -> bool:  # fmt: skip
        """After the reads: the terminal must still be on ``identity``, otherwise this poll's
        quotes may belong to the next account and nothing of the poll is kept."""
        snap = self.snapshot
        try:
            confirmed = await self._read_identity(broker)
        except AccountNotAllowedError as error:
            await self._reject(error.kind, now)
            return False
        except Exception as error:  # cannot confirm: drop what this poll read
            snap.quotes = {k: q for k, q in snap.quotes.items() if q.observed_at != now}
            self._trade = {k: t for k, t in self._trade.items() if t.read_at != now}
            self._trade_asked_at = None  # the next good poll asks again at once
            state = (ConnectionState.DISCONNECTED if isinstance(error, BrokerConnectionError)
                     else ConnectionState.ERROR)  # fmt: skip
            await self._fail(state, f"account identity not confirmed after the read: {error}", now)
            return False
        if confirmed.account_kind not in (None, "demo"):
            await self._reject(confirmed.account_kind, now)
            return False
        if not confirmed.same_account(identity):
            self._observe_identity(confirmed, now, "changed while a poll was reading")
            snap.account = snap.account_at = None  # the balance read belongs to the old account
            await self._fail(ConnectionState.DISCONNECTED, "the MT5 account changed while the "
                             "poll was reading; nothing of that poll is kept", now)  # fmt: skip
            return False
        return True

    async def _refresh_symbols(self, broker: ReadOnlyBroker) -> None:
        self._polls_since_symbols += 1
        if self._polls_since_symbols < SYMBOL_REFRESH_POLLS and self.snapshot.available_symbols:
            return
        with contextlib.suppress(BrokerError):
            self.snapshot.available_symbols = await broker.available_symbols()
            self._polls_since_symbols = 0

    async def _health(self) -> None:
        if self._factory is not None or not self.settings.gateway_url:
            return
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.gateway_url,
                timeout=float(self.settings.gateway_timeout_seconds),
                transport=self._transport,
                verify=self._verify(),
            ) as client:
                response = await client.get("/health")
            data = response.json() if response.status_code == 200 else {}
            self.snapshot.gateway_reachable = response.status_code == 200
        except (httpx.HTTPError, ValueError):
            data = {}
            self.snapshot.gateway_reachable = False
        self.snapshot.gateway_version = data.get("version")
        self.snapshot.gateway_execution = data.get("execution")

    def _backoff(self, now: datetime) -> None:
        snap = self.snapshot
        snap.consecutive_failures += 1
        snap.last_error_at = now
        delay = min(
            self.settings.market_poll_seconds * 2 ** (snap.consecutive_failures - 1),
            MAX_BACKOFF_SECONDS,
        )
        snap.next_retry_at = now + timedelta(seconds=delay)

    def _age_out(self, now: datetime) -> None:
        """While backing off, nothing new arrives: kept quotes are stale by definition."""
        self.snapshot.checked_at = now

    async def _fail(self, state: ConnectionState, detail: str, now: datetime) -> None:
        snap = self.snapshot
        snap.state, snap.detail = state, detail[:500]
        snap.positions, snap.positions_error = None, "broker not connected"
        snap.deals, snap.deals_error = None, "broker not connected"
        snap.terminal = None
        self._backoff(now)
        await self.close()

    def account_freshness(self, *, now: datetime | None = None) -> SizingRefused | None:
        """Why the kept account snapshot is NOT current (None: it is), v03.4.8.

        The same rule as the router identity (R-1): only a connected snapshot whose account was
        read within ``stale_after_seconds`` counts; a missing, undated, disconnected, stale or
        future-dated one refuses (``account_data_unavailable`` / ``account_data_stale``). A
        failed poll keeps the last account object, so its age decides, never its presence.
        """
        snap = self.snapshot
        held = self.held()  # an account switch began since the last poll (F-01)
        if held is not None:
            return SizingRefused(RefusalCode.ACCOUNT_DATA_STALE,
                                 f"MT5 account transition: {held}"[:200])  # fmt: skip
        if snap.account is None or snap.account_at is None:
            return SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE,
                                 "no broker account snapshot")  # fmt: skip
        if snap.state not in (ConnectionState.CONNECTED, ConnectionState.STALE):
            return SizingRefused(RefusalCode.ACCOUNT_DATA_STALE,
                                 f"the gateway is {snap.state.value}")  # fmt: skip
        age = ((now or datetime.now(UTC)) - snap.account_at).total_seconds()
        limit = float(self.settings.stale_after_seconds)
        if age > limit or age < -limit:
            return SizingRefused(RefusalCode.ACCOUNT_DATA_STALE,
                                 f"the broker account was read {int(age)} s ago "
                                 f"(limit {int(limit)} s)")  # fmt: skip
        return None

    async def _hold(self, detail: str) -> None:
        """The account is switching or not verified: keep nothing usable from the terminal."""
        snap = self.snapshot
        snap.state, snap.detail = ConnectionState.DISCONNECTED, detail[:500]
        snap.positions, snap.positions_error = None, "MT5 account not verified"
        snap.deals, snap.deals_error = None, "MT5 account not verified"
        snap.specs.clear()  # the next account's contract is read fresh
        self._forget_trade()
        snap.terminal = None
        snap.next_retry_at = None  # no backoff: the next poll looks again
        self._deals_read_at = None
        await self.close()

    async def _read_trade_status(self, broker: ReadOnlyBroker, now: datetime) -> None:
        """OD-66: whether the terminal lets gold be traded, asked at most every 30 s. A failed read, whatever its kind, keeps the last word, which then
        grows too old (``market_status.TRADE_STATUS_SECONDS``). Kept apart from ``specs``: what sizes a position does not change here."""
        asked = self._trade_asked_at
        symbol = resolve_symbol(GOLD, self.snapshot.available_symbols, self.settings.symbol_map)
        if GOLD not in self._instruments or symbol is None or (
                asked is not None and timedelta(0) <= now - asked < TRADE_STATUS_EVERY):  # fmt: skip
            return
        self._trade_asked_at = now
        try:
            self._trade[GOLD] = TradeStatus((await broker.symbol_spec(symbol)).trade_allowed, now)
        except BrokerError as error:
            log.info("the trade status of gold was not read: %s", type(error).__name__)
        except Exception:  # an answer nobody expected must not stop the poll
            log.exception("the trade status of gold could not be read")

    def _forget_trade(self) -> None:
        self._trade.clear()
        self._trade_asked_at = None

    def trade_status(self, instrument: str) -> TradeStatus | None:
        """This terminal's own word that the instrument may be traded, or None when it was never read for this account."""
        return self._trade.get(instrument) if self.held() is None else None

    def verdict(self, instrument: str, *, now: datetime | None = None) -> Verdict:
        """Freshness of the kept quote for ``instrument`` (one classifier for every consumer)."""
        snap = self.snapshot
        quote = snap.quotes.get(instrument)
        connected = snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
        connected = connected and self.held() is None  # a switch began since the last poll
        return classify(
            instrument,
            quote.quote_time if quote and quote.bid and quote.ask else None,
            now=now,
            threshold_seconds=self.threshold(instrument),
            connected=connected and quote is not None and quote.error is None,
            server_offset_hours=self.server_offset_hours(),
        )

    def server_offset_hours(self) -> float | None:
        """The trade server's UTC offset the gateway uses (for the metals' daily break)."""
        value = (self.snapshot.server_time or {}).get("configured_offset_hours")
        return float(value) if isinstance(value, int | float) else None

    def threshold(self, instrument: str) -> int:
        return threshold_for(
            instrument, self.settings.stale_after_seconds, self.settings.stale_overrides
        )

    async def _reject(self, kind: str, now: datetime) -> None:
        """A non-demo account: keep nothing from it."""
        snap = self.snapshot
        snap.state = ConnectionState.REJECTED
        snap.detail = f"{kind.upper()} account rejected: Phase 2 monitors DEMO accounts only"
        snap.rejected_kind = kind
        snap.account = snap.account_at = None
        snap.identity = None
        snap.login_masked = None
        snap.positions, snap.positions_error = None, "account rejected"
        snap.deals, snap.deals_error = None, "account rejected"
        snap.quotes.clear()
        snap.specs.clear()
        self._forget_trade()
        self._backoff(now)
        await self.close()

    # ------------------------------------------------------------------ diagnostics
    async def diagnose(self) -> list[dict[str, Any]]:
        """Step-by-step connection check against the gateway (read-only requests only)."""
        steps: list[dict[str, Any]] = []

        def step(name: str, ok: bool | None, detail: str, latency_ms: float | None = None) -> None:
            steps.append({"name": name, "ok": ok, "detail": detail, "latency_ms": latency_ms})

        if self._factory is not None:
            await self.poll_once(force=True)
            snap = self.snapshot
            step("broker", snap.state is ConnectionState.CONNECTED, snap.detail or snap.state.value)
            return steps
        url, token = self.settings.gateway_url, self.settings.gateway_token
        step("configuration", bool(url and token),
             "gateway URL and token are set" if url and token else "set MAQ_GATEWAY_URL and MAQ_GATEWAY_TOKEN")  # fmt: skip
        endpoint = check_gateway_url(url)
        step(
            "endpoint policy",
            endpoint.ok,
            endpoint.detail + (f" — {endpoint.warning}" if endpoint.warning else ""),
        )
        if not (url and token and endpoint.ok):
            return steps
        if len(token) < 16:
            step("token", False, "the token is shorter than 16 characters")
            return steps
        timeout = float(self.settings.gateway_timeout_seconds)
        async with httpx.AsyncClient(base_url=url, timeout=timeout, transport=self._transport,
                                     verify=self._verify()) as client:  # fmt: skip
            start = time.perf_counter()
            try:
                health = await client.get("/health")
                body = health.json()
            except (httpx.HTTPError, ValueError) as error:
                step(
                    "reachability",
                    False,
                    f"no answer from {url}: {type(error).__name__} (timeout {timeout:.0f}s)",
                )
                return steps
            step("reachability", health.status_code == 200, f"gateway {body.get('version', '?')} answered",
                 (time.perf_counter() - start) * 1000)  # fmt: skip
            step("execution lock", body.get("execution") == "locked",
                 f"gateway reports execution {body.get('execution', 'unknown')}")  # fmt: skip
            headers = {"Authorization": f"Bearer {token}"}
            start = time.perf_counter()
            try:
                status = await client.get("/status", headers=headers)
            except httpx.HTTPError as error:
                step("authentication", False, f"/status failed: {type(error).__name__}")
                return steps
            latency = (time.perf_counter() - start) * 1000
            if status.status_code in (401, 403):
                step(
                    "authentication",
                    False,
                    "the gateway refused the token (MAQ_GATEWAY_TOKEN differs)",
                    latency,
                )
                return steps
            info = status.json() if status.status_code == 200 else {}
            step("authentication", status.status_code == 200, f"HTTP {status.status_code}", latency)
            if not info.get("account_connected"):
                step(
                    "MT5 terminal",
                    False,
                    str(info.get("detail") or "the terminal is not answering"),
                )
                return steps
            terminal = info.get("terminal") or {}
            step("MT5 terminal", terminal.get("connected") is not False,
                 "connected to the trade server" if terminal.get("connected") else
                 "link to the trade server unknown" if terminal.get("connected") is None else
                 "NOT connected to the trade server")  # fmt: skip
            kind = str(info.get("account_kind", "unknown"))
            step("account type", kind == "demo", f"{kind.upper()} ({info.get('login_masked') or 'login hidden'}, "
                 f"{info.get('server') or 'server ?'})" + ("" if kind == "demo" else " — only DEMO is allowed"))  # fmt: skip
            if kind != "demo":
                return steps
            first = self._instruments[0] if self._instruments else "EURUSD"
            try:
                symbols = (
                    await client.get("/symbols", params={"search": first}, headers=headers)
                ).json()
                name = resolve_symbol(
                    first, list(symbols.get("symbols", [])), self.settings.symbol_map
                )
                if name is None:
                    step("market data", False, f"{first} is not offered by this broker")
                    return steps
                tick = await client.get(f"/ticks/{name}", headers=headers)
                data = tick.json()
                if tick.status_code != 200:
                    step(
                        "market data",
                        False,
                        f"{name}: HTTP {tick.status_code} {data.get('error', '')}",
                    )
                    return steps
                when = datetime.fromisoformat(str(data["time"]).replace("Z", "+00:00"))
                verdict = classify(first, when, threshold_seconds=self.threshold(first),
                                   server_offset_hours=self.server_offset_hours())  # fmt: skip
                step("market data", verdict.state is not Freshness.UNAVAILABLE,
                     f"{first} → {name}: bid {data.get('bid')} ask {data.get('ask')} — "
                     f"{verdict.state.value.upper().replace('_', ' ')}: {verdict.detail}")  # fmt: skip
                server_time = info.get("server_time") or {}
                source = server_time.get("offset_source")
                step(
                    "server time",
                    None if source == "auto_unverified" else not server_time.get("warning"),
                    server_time.get("warning")
                    or (f"trade server offset UTC{float(server_time.get('configured_offset_hours') or 0):+g} "
                        f"({source or 'not reported by this gateway version'})"),
                )  # fmt: skip
            except (httpx.HTTPError, ValueError, KeyError) as error:
                step("market data", False, f"quote request failed: {type(error).__name__}")
        return steps

    # ------------------------------------------------------------------ persistence
    def _persist(self) -> None:
        snap = self.snapshot
        if self.terminal_id != "primary":
            changes, self._identity_changes = self._identity_changes, []
            if changes:
                with self.database.session() as session:
                    for previous, current, why in changes:
                        self.recorder.record(session, EventCategory.BROKER, Severity.WARNING, "terminal_market_account_changed",
                                             f"the account of terminal {self.terminal_id} changed; its quotes and specifications were discarded",
                                             details={"terminal_id": self.terminal_id, "previous": previous.as_dict(),
                                                      "current": current.as_dict(), "detected": why})  # fmt: skip
            return
        with self.database.session() as session:
            if snap.state.value != self._last_recorded_state:
                kind = snap.account.kind.value if snap.account else snap.rejected_kind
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
                if snap.state is ConnectionState.REJECTED:
                    self.recorder.record(
                        session, EventCategory.SAFETY, Severity.CRITICAL, "non_demo_account_rejected",
                        f"the gateway reports a {str(kind).upper()} account; it was rejected and no "
                        "data from it is kept (DEMO accounts only)",
                        details={"account_kind": kind},
                    )  # fmt: skip
                else:
                    severity = (
                        Severity.INFO
                        if snap.state in (ConnectionState.CONNECTED, ConnectionState.NOT_CONFIGURED)
                        else Severity.WARNING
                    )
                    self.recorder.record(
                        session, EventCategory.BROKER, severity, f"broker_{snap.state.value}",
                        f"MT5 gateway is {snap.state.value}" + (f": {snap.detail}" if snap.detail else ""),
                        details={"account_kind": kind, "failures": snap.consecutive_failures},
                    )  # fmt: skip
                self._last_recorded_state = snap.state.value
            for previous, current, why in self._identity_changes:
                self.recorder.record(
                    session, EventCategory.BROKER, Severity.WARNING, "mt5_account_identity_changed",
                    f"the MT5 gateway's account changed from {previous.server} "
                    f"({previous.login_masked}) to {current.server} ({current.login_masked}); "
                    "quotes, symbol specs, symbols and deals of the previous account were discarded",
                    details={"previous": previous.as_dict(), "current": current.as_dict(),
                             "detected": why},
                )  # fmt: skip
            self._identity_changes.clear()
            self._note_terminal_build(session, snap)
            origin = snap.origin.value
            now = snap.checked_at or datetime.now(UTC)
            if (
                self._snapshot_written_at is not None
                and (now - self._snapshot_written_at).total_seconds()
                < self.settings.snapshot_persist_seconds
            ):
                return  # the broker link is polled every 2 s; the recorded history keeps its pace
            self._snapshot_written_at = now
            for quote in snap.quotes.values():
                if quote.observed_at == snap.checked_at and quote.bid and quote.ask:
                    assert quote.quote_time is not None
                    if quote.identity is None or not quote.identity.same_account(snap.identity):
                        continue  # never record a quote under another account's identity
                    session.add(
                        MarketSnapshot(
                            instrument=quote.instrument,
                            bid=quote.bid,
                            ask=quote.ask,
                            quote_time=quote.quote_time,
                            observed_at=quote.observed_at,
                            source=GATEWAY_SOURCE,
                            data_origin=origin,
                            **quote.identity.as_dict(),
                        )
                    )
            session.flush()
            # Keep the newest ``snapshot_retention`` ids (SF-2A: millions of rows for the spread
            # profile): one index lookup instead of counting the whole table every 10 s. Ids only
            # grow; a gap left by a rolled-back insert keeps a few rows fewer, never more.
            newest = session.scalar(select(func.max(MarketSnapshot.id))) or 0
            cutoff = newest - self.settings.snapshot_retention
            if cutoff > self._snapshot_pruned_to:
                session.execute(delete(MarketSnapshot).where(MarketSnapshot.id <= cutoff))
                self._snapshot_pruned_to = cutoff

    # ------------------------------------------------------------------ views
    @staticmethod
    def age(when: datetime | None) -> float | None:
        if when is None:
            return None
        return max((datetime.now(UTC) - when).total_seconds(), 0.0)

    def _note_terminal_build(self, session: Any, snap: Any) -> None:
        """Record when the MT5 terminal's build changes (LiveUpdate; ADR-0016 Decision 8).

        The terminal updates itself; the gateway reports its build in ``/status``. The last
        seen build is kept in ``dashboard_settings`` so an update across api restarts is noticed
        too. The first observation only sets the baseline.
        """
        build = (snap.terminal or {}).get("build")
        if not isinstance(build, int) or build == self._known_build:
            return
        from maq_api.db.models import DashboardSetting

        row = session.get(DashboardSetting, TERMINAL_BUILD_KEY)
        previous = (row.value or {}).get("build") if row is not None else None
        if previous != build:
            if isinstance(previous, int):
                self.recorder.record(
                    session, EventCategory.BROKER, Severity.WARNING, "mt5_terminal_updated",
                    f"the MT5 terminal updated itself: build {previous} -> {build}. Check the "
                    "gateway and the data; the update was not planned by TECHI",
                    details={"previous_build": previous, "build": build},
                )  # fmt: skip
            value = {"build": build, "seen_at": datetime.now(UTC).isoformat()}
            if row is None:
                session.add(DashboardSetting(key=TERMINAL_BUILD_KEY, value=value))
            else:
                row.value = value
        self._known_build = build

    def account_view(self) -> dict[str, Any] | None:
        snap = self.snapshot
        account = snap.account
        if account is None:
            return None
        return {
            "kind": account.kind.value,
            "origin": snap.origin.value,
            "currency": account.currency,
            "balance": account.balance,
            "equity": account.equity,
            "margin": account.margin,
            "margin_free": account.margin_free,
            "margin_level": account.margin_level,
            "leverage": account.leverage,
            "login_masked": snap.login_masked,
            "server": account.server,
            "trade_allowed_by_broker": account.trade_allowed,
            "as_of": snap.account_at,
            "age_seconds": self.age(snap.account_at),
        }
