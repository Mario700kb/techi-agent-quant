"""MT-5: one independent, read-only monitor per terminal, with heartbeat, health and disconnection tracking.

* ``primary`` is NOT polled twice. Its health is derived from the existing ``MarketMonitor`` snapshot
  (``primary_health``), so production behavior and gateway load stay unchanged.
* Every further configured terminal (``terminal_gateways``) gets its own ``TerminalMonitor``: its own
  ``Mt5GatewayBroker`` behind ``ReadOnlyBroker``, its own lock, backoff and state. Nothing is shared between
  terminals: a failure, an account change or a reset on one never touches another.
* **Heartbeat:** the time of the last ``/status`` that reported a connected account. A missing heartbeat, or one older
  than ``heartbeat_max_age_seconds``, makes the terminal ``stale``. A stale terminal's identity is never verified.
* **Identity:** observed at the start of a poll and re-read after the reads. If the account changed in between,
  nothing of that poll is kept. A non-DEMO account is ``rejected`` and keeps no data.
* **Unknown is not empty:** a failed read leaves ``positions`` / ``closed`` / ``account`` as None with the error.
  Nothing is fabricated.
* This module never writes to the database. Recording verified snapshots is ``terminal_reconcile``, and it is opt-in.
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

from maq_api.redaction import mask_login
from maq_api.terminal_gateways import PRIMARY, TerminalGatewayConfig
from maq_brokers.base import (
    AccountNotAllowedError,
    AccountTransitionError,
    Broker,
    BrokerConnectionError,
    BrokerError,
)
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.safety import ReadOnlyBroker

log = logging.getLogger(__name__)
MAX_BACKOFF_SECONDS = 300
CLOSED_WINDOW = timedelta(days=7)


class TerminalRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass
class TerminalHealth:
    """What is known about one terminal right now. ``None`` always means unknown, never zero or empty."""

    terminal_id: str
    configured: bool
    source: str  # "market_monitor" (primary) | "terminal_monitor" | "none"
    state: str = "not_configured"  # not_configured | disconnected | unavailable | connected | stale | error | rejected
    detail: str | None = None
    heartbeat_max_age_seconds: int = 60
    checked_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    gateway_reachable: bool | None = None
    gateway_version: str | None = None
    gateway_execution: str | None = None
    latency_ms: float | None = None
    consecutive_failures: int = 0
    next_retry_at: datetime | None = None
    identity: dict[str, Any] | None = (
        None  # server, login_masked, company, account_kind (masked; never a login)
    )
    identity_observed_at: datetime | None = None
    account: dict[str, Any] | None = None  # currency, balance, equity, margin
    positions: list[Any] | None = None
    positions_error: str | None = None
    closed: list[Any] | None = None
    closed_error: str | None = None
    identity_changes: int = 0
    deals: list[Any] | None = None  # maq_core.domain.Deal, read only; None = not read / unknown
    deals_error: str | None = None
    deals_supported: bool | None = (
        None  # False: the gateway has no /deals route (an image before v03.7.0)
    )
    deals_since: datetime | None = None
    deals_read_at: datetime | None = None

    def heartbeat_age(self, now: datetime) -> float | None:
        return (
            None
            if self.last_heartbeat_at is None
            else (now - self.last_heartbeat_at).total_seconds()
        )

    def live(self, now: datetime) -> bool:
        """Connected AND a fresh heartbeat: the only state whose identity can be verified."""
        age = self.heartbeat_age(now)
        return (
            self.state == "connected"
            and age is not None
            and 0 <= age <= self.heartbeat_max_age_seconds
        )

    def view(self, now: datetime) -> dict[str, Any]:
        age = self.heartbeat_age(now)
        state = self.state
        if state == "connected" and not self.live(now):
            state = (
                "stale"  # the heartbeat is missing or too old: shown as stale, never as connected
            )
        return {"configured": self.configured, "source": self.source, "state": state, "detail": self.detail,
                "checked_at": self.checked_at, "last_heartbeat_at": self.last_heartbeat_at,
                "heartbeat_age_seconds": None if age is None else round(age, 1),
                "heartbeat_max_age_seconds": self.heartbeat_max_age_seconds,
                "gateway_reachable": self.gateway_reachable, "gateway_version": self.gateway_version,
                "gateway_execution": self.gateway_execution, "latency_ms": self.latency_ms,
                "consecutive_failures": self.consecutive_failures, "next_retry_at": self.next_retry_at,
                "identity": self.identity, "identity_observed_at": self.identity_observed_at,
                "identity_changes": self.identity_changes,
                "account": self.account if self.live(now) else None,
                "positions_count": len(self.positions) if self.positions is not None and self.live(now) else None,
                "positions_error": self.positions_error,
                "closed_count": len(self.closed) if self.closed is not None and self.live(now) else None,
                "closed_error": self.closed_error,
                "deals_count": len(self.deals) if self.deals is not None and self.live(now) else None,
                "deals_supported": self.deals_supported, "deals_error": self.deals_error,
                "deals_since": self.deals_since, "deals_read_at": self.deals_read_at}  # fmt: skip


STATE_REPEAT = timedelta(minutes=10)  # an unchanged state is stored again, so that a silent api does not look healthy
RETIRED = "not_configured"


def venue(terminal_id: str) -> str:
    """The ``broker_status`` venue of a further terminal (primary keeps ``mt5-gateway``)."""
    return f"mt5:{terminal_id}"[:32]


def not_configured(terminal_id: str) -> TerminalHealth:
    return TerminalHealth(
        terminal_id, False, "none", detail="no gateway is configured for this terminal"
    )


def primary_health(snapshot: Any, heartbeat_max_age_seconds: int) -> TerminalHealth:
    """The AI Quant terminal's health from the existing MarketMonitor snapshot (no second poll of its gateway)."""
    if snapshot is None:
        return not_configured(PRIMARY)
    raw = str(
        getattr(getattr(snapshot, "state", None), "value", getattr(snapshot, "state", "")) or ""
    )
    # The market monitor's "stale" means "no monitored QUOTE is current"; the account link itself answered.
    state = "connected" if raw in ("connected", "stale") else raw or "disconnected"
    identity = getattr(snapshot, "identity", None)
    account = getattr(snapshot, "account", None)
    return TerminalHealth(
        PRIMARY, raw != "not_configured", "market_monitor", state, getattr(snapshot, "detail", None),
        heartbeat_max_age_seconds, getattr(snapshot, "checked_at", None),
        getattr(snapshot, "last_ok_at", None),
        getattr(snapshot, "gateway_reachable", None), getattr(snapshot, "gateway_version", None),
        getattr(snapshot, "gateway_execution", None), getattr(snapshot, "latency_ms", None),
        int(getattr(snapshot, "consecutive_failures", 0) or 0), getattr(snapshot, "next_retry_at", None),
        None if identity is None else {"server": identity.server, "login_masked": identity.login_masked,
                                       "company": getattr(identity, "company", None),
                                       "account_kind": identity.account_kind},
        getattr(snapshot, "account_at", None),
        None if account is None else {"currency": account.currency, "balance": account.balance,
                                      "equity": account.equity, "margin": account.margin},
        getattr(snapshot, "positions", None), getattr(snapshot, "positions_error", None),
        getattr(snapshot, "deals", None), getattr(snapshot, "deals_error", None),
    )  # fmt: skip


class TerminalMonitor:
    """One terminal's own gateway client and read-only monitor."""

    def __init__(self, config: TerminalGatewayConfig, *, poll_seconds: int = 5, closed_poll_seconds: int = 60,
                 transport: httpx.AsyncBaseTransport | None = None,
                 broker_factory: Callable[[], Broker] | None = None,
                 clock: Callable[[], datetime] | None = None, deals_only: bool = False) -> None:  # fmt: skip
        self.config = config
        self.poll_seconds = poll_seconds
        self.closed_poll_seconds = closed_poll_seconds
        self._transport = transport
        self._factory = broker_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        self._broker: ReadOnlyBroker | None = None
        self._lock = asyncio.Lock()
        self._closed_read_at: datetime | None = None
        self.deals_only = deals_only  # the primary deal reader: status, account and deals only
        self.deal_since: datetime | None = None  # incremental cursor, set by the recording tick
        self.health = TerminalHealth(config.terminal_id, True, "terminal_monitor", "disconnected", "not polled yet",
                                     config.heartbeat_max_age_seconds)  # fmt: skip

    def _make_broker(self) -> ReadOnlyBroker:
        if self._factory is not None:
            return ReadOnlyBroker(self._factory())
        return ReadOnlyBroker(Mt5GatewayBroker(self.config.url, token=self.config.token, follow_events=False,
                                               timeout=self.config.timeout_seconds, transport=self._transport,
                                               verify=self.config.verify,
                                               name=f"mt5-gateway:{self.config.terminal_id}"))  # fmt: skip

    async def poll_once(self, *, force: bool = False) -> TerminalHealth:
        async with self._lock:
            await self._poll(force=force)
            return self.health

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:  # keep monitoring; the error shows up as state
                log.exception(
                    "terminal poll failed", extra={"terminal_id": self.config.terminal_id}
                )
            await asyncio.sleep(self.poll_seconds)

    async def close(self) -> None:
        if self._broker is not None:
            with contextlib.suppress(Exception):
                await self._broker.close()
            self._broker = None

    # ------------------------------------------------------------------ polling
    @staticmethod
    def _identity(link: dict[str, Any] | None, account: Any | None) -> dict[str, Any] | None:
        if link is not None and "account_connected" in link:
            if not link.get("account_connected"):
                return None
            return {"server": link.get("server"), "login_masked": link.get("login_masked"),
                    "company": link.get("account_company"), "account_kind": link.get("account_kind")}  # fmt: skip
        if account is None:
            return None
        return {"server": account.server, "login_masked": mask_login(account.login), "company": account.company,
                "account_kind": account.kind.value}  # fmt: skip

    @staticmethod
    def _same(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
        return (
            a is not None
            and b is not None
            and (a["server"], a["login_masked"]) == (b["server"], b["login_masked"])
        )

    def _clear(self) -> None:
        h = self.health
        h.account, h.positions, h.closed, h.deals = None, None, None, None
        self._closed_read_at = None

    async def _poll(self, *, force: bool) -> None:
        h, now = self.health, self._clock()
        if not force and h.next_retry_at is not None and now < h.next_retry_at:
            return  # backing off after a failure
        h.checked_at = now
        await self._gateway_health()
        start = time.perf_counter()
        try:
            if self._broker is None:
                broker = self._make_broker()
                await broker.connect()
                self._broker = broker
            link = await self._broker.link_status()
            account = await self._broker.account()
            identity = self._identity(link, account)
            if identity is None:
                raise BrokerConnectionError(
                    str((link or {}).get("detail") or "no account connected")
                )
            if identity.get("account_kind") != "demo" or account.kind.value != "demo":
                return await self._reject(
                    str(identity.get("account_kind") or account.kind.value), now
                )
            if h.identity is not None and not self._same(h.identity, identity):
                h.identity_changes += 1
                self._clear()  # another account: forget everything read from the previous one
            h.identity, h.identity_observed_at = identity, now
            h.account = {"currency": account.currency, "balance": account.balance, "equity": account.equity,
                         "margin": account.margin}  # fmt: skip
            if not self.deals_only:
                try:
                    h.positions, h.positions_error = await self._broker.positions(), None
                except BrokerError as error:
                    h.positions, h.positions_error = None, str(error)[:300]
                if (
                    force
                    or self._closed_read_at is None
                    or (now - self._closed_read_at).total_seconds() >= self.closed_poll_seconds
                ):
                    try:
                        h.closed, h.closed_error = (
                            await self._broker.closed_trades(now - CLOSED_WINDOW),
                            None,
                        )
                        self._closed_read_at = now
                    except BrokerError as error:
                        h.closed, h.closed_error = None, str(error)[:300]
            due = (force or h.deals_read_at is None
                   or (now - h.deals_read_at).total_seconds() >= self.closed_poll_seconds)  # fmt: skip
            if due:
                await self._read_deals(now)
            confirmed = self._identity(await self._broker.link_status(), None) or identity
            if not self._same(confirmed, identity):
                h.identity_changes += 1
                h.identity = confirmed
                self._clear()
                return await self._fail("disconnected", "the account changed while the poll was reading; nothing of "
                                        "that poll is kept", now)  # fmt: skip
        except AccountNotAllowedError as error:
            return await self._reject(error.kind, now)
        except AccountTransitionError as error:  # the gateway's own session is switching: hold
            return await self._fail("disconnected", f"account switch in progress: {error}", now)
        except BrokerConnectionError as error:
            return await self._fail("disconnected", str(error), now)
        except (httpx.ConnectError, httpx.ConnectTimeout, OSError) as error:
            return await self._fail(
                "unavailable", f"gateway unavailable: {type(error).__name__}", now
            )
        except BrokerError as error:  # e.g. a wrong token
            return await self._fail("error", str(error), now)
        except Exception as error:  # anything unexpected: an error state, never a crash
            log.exception("terminal poll failed", extra={"terminal_id": self.config.terminal_id})
            return await self._fail("error", f"{type(error).__name__}", now)
        h.latency_ms = round((time.perf_counter() - start) * 1000, 1)
        h.state, h.detail = "connected", None
        h.last_heartbeat_at, h.consecutive_failures, h.next_retry_at = now, 0, None

    async def _read_deals(self, now: datetime) -> None:
        """Read only: the broker's deals since the cursor (or the last 7 days). Unsupported or failed = unknown."""
        from maq_brokers.gateway import DealsUnsupported

        h, broker = self.health, self._broker
        assert broker is not None
        since = self.deal_since or now - CLOSED_WINDOW
        try:
            h.deals, h.deals_error, h.deals_supported = await broker.deals(since), None, True
            h.deals_since, h.deals_read_at = since, now
        except DealsUnsupported as error:
            h.deals, h.deals_error, h.deals_supported = None, str(error)[:300], False
            h.deals_read_at = now
        except BrokerError as error:
            h.deals, h.deals_error = None, str(error)[:300]

    async def _gateway_health(self) -> None:
        h = self.health
        if self._factory is not None:
            return
        try:
            async with httpx.AsyncClient(base_url=self.config.url, timeout=self.config.timeout_seconds,
                                         transport=self._transport, verify=self.config.verify) as client:  # fmt: skip
                response = await client.get("/health")
            data = response.json() if response.status_code == 200 else {}
            h.gateway_reachable = response.status_code == 200
        except (httpx.HTTPError, ValueError, OSError):
            data, h.gateway_reachable = {}, False
        h.gateway_version, h.gateway_execution = data.get("version"), data.get("execution")

    async def _reject(self, kind: str, now: datetime) -> None:
        self._clear()
        h = self.health
        h.identity = None
        await self._fail(
            "rejected", f"account kind {kind!r}: only DEMO accounts are monitored", now
        )

    async def _fail(self, state: str, detail: str, now: datetime) -> None:
        h = self.health
        h.state, h.detail = state, detail[:500]
        h.account, h.positions, h.closed, h.deals = None, None, None, None
        h.positions_error = h.closed_error = h.deals_error = "terminal not connected"
        h.consecutive_failures += 1
        delay = min(self.poll_seconds * 2 ** (h.consecutive_failures - 1), MAX_BACKOFF_SECONDS)
        h.next_retry_at = now + timedelta(seconds=delay)
        await self.close()


@dataclass
class TerminalMonitors:
    """Every configured terminal's monitor. Selection is always explicit once more than one terminal is configured."""

    configs: dict[str, TerminalGatewayConfig]
    primary_snapshot: Callable[[], Any]
    monitors: dict[str, TerminalMonitor] = field(default_factory=dict)
    #: Set when primary is observed through the market monitor (its gateway, or a test/dev broker factory).
    primary_heartbeat_max_age: int | None = None
    #: Only with ledger recording on: a deals-only reader of the primary gateway (status, account, deals). Off, the
    #: primary gateway sees exactly the reads it sees today.
    primary_deal_reader: TerminalMonitor | None = None
    _recorded: dict[str, tuple[str, datetime]] = field(default_factory=dict, repr=False)  # the state stored last, and when
    _retired: bool = False

    @classmethod
    def build(cls, configs: dict[str, TerminalGatewayConfig], primary_snapshot: Callable[[], Any], *,
              poll_seconds: int = 5, transports: dict[str, httpx.AsyncBaseTransport] | None = None,
              broker_factories: dict[str, Callable[[], Broker]] | None = None,
              primary_heartbeat_max_age: int | None = None, primary_deals: bool = False) -> TerminalMonitors:  # fmt: skip
        monitors = {tid: TerminalMonitor(c, poll_seconds=poll_seconds, transport=(transports or {}).get(tid),
                                         broker_factory=(broker_factories or {}).get(tid))
                    for tid, c in configs.items() if tid != PRIMARY}  # fmt: skip
        primary = configs.get(PRIMARY)
        max_age = (
            primary.heartbeat_max_age_seconds if primary is not None else primary_heartbeat_max_age
        )
        reader = None
        if primary_deals and primary is not None:
            reader = TerminalMonitor(primary, poll_seconds=60, closed_poll_seconds=60,
                                     transport=(transports or {}).get(PRIMARY), deals_only=True)  # fmt: skip
        return cls(configs, primary_snapshot, monitors, max_age, reader)

    def configured(self) -> list[str]:
        primary = {PRIMARY} if self.primary_heartbeat_max_age is not None else set()
        return sorted(set(self.configs) | primary)

    def health(self, terminal_id: str) -> TerminalHealth:
        if terminal_id == PRIMARY and self.primary_heartbeat_max_age is not None:
            return primary_health(self.primary_snapshot(), self.primary_heartbeat_max_age)
        monitor = self.monitors.get(terminal_id)
        return monitor.health if monitor is not None else not_configured(terminal_id)

    def deal_reader(self, terminal_id: str) -> TerminalMonitor | None:
        """The monitor that reads this terminal's deals: its own monitor, or primary's deals-only reader."""
        if terminal_id == PRIMARY:
            return self.primary_deal_reader
        return self.monitors.get(terminal_id)

    def select(self, terminal_id: str | None) -> str:
        """The one terminal a reader or a future router may use. No implicit default with more than one."""
        configured = self.configured()
        if terminal_id is None:
            if len(configured) != 1:
                raise TerminalRefused("explicit_terminal_required",
                                      f"{len(configured)} terminals are configured: name one")  # fmt: skip
            return configured[0]
        if terminal_id not in configured:
            raise TerminalRefused("terminal_not_configured", terminal_id)
        return terminal_id

    def _all(self) -> list[TerminalMonitor]:
        return [
            *self.monitors.values(),
            *([self.primary_deal_reader] if self.primary_deal_reader else []),
        ]

    async def run_forever(self) -> None:
        if not self._all():
            return
        await asyncio.gather(*(m.run_forever() for m in self._all()))

    async def close(self) -> None:
        for monitor in self._all():
            await monitor.close()

    def record_states(self, database: Any, recorder: Any, now: datetime | None = None) -> int:
        """Store each further terminal's link state when it changed and every ten minutes (primary's: the market monitor).

        The host health check reads these rows: a container can be healthy while its MT5 link is down. A monitor that
        stopped polling counts as ``stale``. Returns how many rows were written."""
        from maq_api.db.models import BrokerStatus
        from maq_api.status import EventCategory, Severity

        now, changed = now or datetime.now(UTC), []
        self._retire(database, now)
        for terminal_id in self.monitors:
            health = self.health(terminal_id)
            state = health.state
            if state == "connected" and not health.live(now):
                state = "stale"
            last, at = self._recorded.get(terminal_id, (None, now))
            polled = health.last_heartbeat_at is not None or health.consecutive_failures > 0  # a first poll may still be running
            if polled and (last != state or now - at >= STATE_REPEAT):
                changed.append((terminal_id, state, health))
        if not changed:
            return 0
        with database.session() as session:
            for terminal_id, state, health in changed:
                identity = health.identity or {}
                session.add(BrokerStatus(ts=now, venue=venue(terminal_id), state=state, account_kind=identity.get("account_kind"),
                                         server=identity.get("server"), latency_ms=health.latency_ms, detail=health.detail))  # fmt: skip
                last, _ = self._recorded.get(terminal_id, (None, now))
                if state == last or (state != "rejected" and last is not None and (last == "connected") == (state == "connected")):
                    continue  # one event per loss, per return and per rejection: neither a flapping link nor the repeated row is news
                recorder.record(session, EventCategory.BROKER, Severity.INFO if state == "connected" else Severity.WARNING,
                                f"terminal_{state}", f"MT5 terminal {terminal_id} is {state}"
                                + (f": {health.detail}" if health.detail else ""),
                                details={"terminal_id": terminal_id, "failures": health.consecutive_failures})  # fmt: skip
        self._recorded.update({terminal_id: (state, now) for terminal_id, state, _ in changed})
        return len(changed)

    def _retire(self, database: Any, now: datetime) -> None:
        """Once per start: a terminal this process no longer monitors gets a closing row, so its last state is not trusted."""
        if self._retired:
            return
        from sqlalchemy import func, select

        from maq_api.db.models import BrokerStatus

        known = {venue(t) for t in self.monitors}
        with database.session() as session:
            latest = select(func.max(BrokerStatus.id)).where(BrokerStatus.venue.startswith("mt5:")).group_by(BrokerStatus.venue)
            for row in session.scalars(select(BrokerStatus).where(BrokerStatus.id.in_(latest))).all():
                if row.venue not in known and row.state != RETIRED:
                    session.add(BrokerStatus(ts=now, venue=row.venue, state=RETIRED, detail="no longer monitored"))
        self._retired = True
