"""The gateway HTTP API: one broker behind a small, authenticated REST interface.

Every route except ``/health`` needs ``Authorization: Bearer <token>``.
Broker failures map onto status codes the client turns back into exceptions:

=====  ==========================  ===========================================
404    ``unknown_symbol``          ``UnknownSymbolError``
409    ``rejected``                ``BrokerRejection`` (reason, message, code)
502    ``broker_unavailable``      ``BrokerConnectionError`` (outcome unknown)
503    ``no_price``                ``NoPriceError``
403    ``execution_locked``        ``BrokerWriteRefused`` (Phase 1: every write)
423    ``account_not_demo``        ``AccountNotAllowedError`` (Phase 2: DEMO only)
423    ``kill_switch``             gateway-local kill switch engaged/unconfigured
=====  ==========================  ===========================================

Phase 2 (read-only Demo monitoring): data routes serve only while the broker
reports a DEMO (or simulated PAPER) account; any other account type gets 423.
``/account`` never carries the account login: ``/status`` reports a masked one,
so the identifier does not leave the Windows machine.

Write routes (``POST /orders``, ``DELETE /orders/{id}``, position close and
modify) ask the execution authorization boundary before calling the broker,
and the MT5 adapter asks again. In Phase 1 both refuse: the gateway is a
read-only window onto the terminal.

R5-H3-D (every write stays refused while the code constants refuse):

* While the constants refuse the write's origin, the route answers 403 at once,
  without reading the terminal.
* Otherwise the account is read **fresh** (never a cached kind; v03.4.8 the data
  routes read fresh too), and the boundary decides with its type,
  server and login against the gateway-local execution policy (DEMO account
  and symbol allowlists, maximum volume).
* A gateway-local **kill switch** answers 423 ``kill_switch`` to the writes that
  can add risk, ``POST /orders`` and position **modify** (a modify could widen a
  stop), while it is engaged, unreadable or not configured (fail closed).
  **Close and cancel stay possible**: they reduce risk, and a kill-switch flatten
  needs them. They still pass every lock, the policy and the fresh DEMO check.
* Every write attempt is logged (action, client order id, symbol, outcome),
  never the login or the token.

ADR-0018 §5 (MT5 DEMO accounts from the dashboard): with an **admin token** (a separate file
secret, never the read token) the gateway serves ``POST /admin/session``. It switches the
terminal to another account with ``mt5.login`` and reads it fresh. A non-DEMO account is never
kept: the gateway logs back into the previous DEMO account, or stops with exit 3 (the
supervisor's non-DEMO sentinel). The route can only log in and read the account kind; it has
no path to an order. The password goes to the local terminal only and is never logged or
returned; responses carry a masked login.

v03.4.8 (account switch safety, F-01/F-03/F-04):

* **Server allowlist before the credential.** ``POST /admin/session`` refuses (403
  ``server_not_allowed``) a server that is not on the explicit DEMO allowlist
  (``demo_servers``, ``maq_core.demo_servers``) before ``mt5.login`` is called: the password
  never reaches the terminal for it. The post-login DEMO check stays.
* **One switch at a time, observable.** A second ``/admin/session`` while one runs answers 409
  ``session_busy`` at once (it is no longer queued behind the first). ``/status`` reports the
  session state: ``idle``, ``switching``, ``restoring`` or ``degraded``.
* **Fail closed while the account is not verified.** In any state but ``idle`` the data routes,
  ``/events`` and the write guard answer 423 (``account_switching`` / ``account_degraded``); a
  GET whose handler overlapped the start of a switch is refused too (its data may belong to
  either account). The background poll pauses.
* **Restore after any failed login.** After a failed or unverifiable login the gateway re-reads
  the terminal's account; if it is not the previous DEMO account (``last_good``, else the account
  it was on before) it logs back into ``last_good`` and verifies it (login, server, DEMO). If that
  is impossible the session is ``degraded`` (only a verified DEMO login through this route clears
  it), and a non-DEMO account that cannot be undone still stops the gateway with exit 3.
* **No stale account snapshot.** Every data request reads the account fresh (no cached kind
  authorizes it), bounded by ``account_read_timeout`` (default 10 s): an account that cannot be
  read in time refuses the request (502). ``/status`` and the switch reads use the same bound.
* **Verified start-up.** A ``--login`` bootstrap the terminal does not report exactly starts the
  session ``degraded`` (``start_degraded``) or refuses to start (``maq_mt5_gateway.cli``).

Order rejections are not errors: ``POST /orders`` answers 200 with a REJECTED
``OrderResult``. Events are served by long polling (``GET /events?after=&wait=``),
which survives flaky networks and proxies better than a socket.

``tick_symbol`` (MT-4) adds one read-only WebSocket, ``/ticks/{symbol}/stream``: the live ticks of that symbol
(``maq_mt5_gateway.ticks``). Without it the gateway is what it was.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import platform
import secrets
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maq_brokers.base import (
    AccountNotAllowedError,
    AccountTransitionError,
    Broker,
    BrokerConnectionError,
    BrokerRejection,
    NoPriceError,
    Subscription,
    UnknownSymbolError,
)
from maq_brokers.safety import venue_of
from maq_core.demo_servers import DEFAULT_DEMO_SERVERS, is_allowed
from maq_core.domain import (
    AccountState,
    Bar,
    ClosedTrade,
    Deal,
    Lots,
    OrderRequest,
    OrderResult,
    Position,
    Side,
    SymbolSpec,
    Tick,
    Timeframe,
    WorkingOrder,
)
from maq_core.safety import (
    BrokerWriteRefused,
    WriteAction,
    WriteOrigin,
    WriteRequest,
    broker_writes_permitted,
    mode_enabled,
    require_broker_write,
)
from maq_mt5_gateway import __version__
from maq_mt5_gateway.clock import KNOWN_SERVER_RULES, ServerClock, rule_offset_hours
from maq_mt5_gateway.ea import EaBridge, EaUnavailable
from maq_mt5_gateway.ticks import Identity, TickCollector, add_route


class CloseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_order_id: str
    volume: Lots | None = None


class SessionRequest(BaseModel):
    """``POST /admin/session``: the DEMO account to log the terminal into."""

    model_config = ConfigDict(extra="forbid")
    login: int = Field(gt=0, lt=10**12)
    password: str = Field(min_length=1, max_length=128)
    server: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9 ._()\-]+$")

    def __repr__(self) -> str:  # never print the password
        return f"SessionRequest(login={mask_login(self.login)!r}, server={self.server!r})"


class ModifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sl: float | None = Field(default=None, gt=0)
    tp: float | None = Field(default=None, gt=0)


@dataclass
class EventLog:
    """Recent broker events with sequence numbers, for long-polling clients."""

    capacity: int = 1000
    _items: deque[tuple[int, dict[str, Any]]] = field(default_factory=deque)
    _seq: int = 0
    _changed: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def add(self, event: dict[str, Any]) -> None:
        async with self._changed:
            self._seq += 1
            self._items.append((self._seq, event))
            while len(self._items) > self.capacity:
                self._items.popleft()
            self._changed.notify_all()

    async def after(self, seq: int, wait: float) -> tuple[list[dict[str, Any]], int]:
        async with self._changed:
            if self._seq <= seq and wait > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._changed.wait_for(lambda: self._seq > seq), wait)
            return [event for n, event in self._items if n > seq], self._seq


ALLOWED_ACCOUNT_KINDS = frozenset({"demo", "paper"})

#: GET routes served whatever the session state (they never return account data).
UNGATED_PATHS = frozenset({"/health", "/status"})


@dataclass
class SessionState:
    """The terminal's account switch state (v03.4.8 F-01/F-03); one per gateway process.

    ``idle``: the account is the verified result of the last switch (or the start-up one).
    ``switching``: ``mt5.login`` to a new account runs. ``restoring``: a failed or refused switch
    is being undone. ``degraded``: it could not be undone; no data is served until a DEMO account
    is verified through ``POST /admin/session``. ``epoch`` grows with every switch, so a request
    that overlapped one can tell.
    """

    state: str = "idle"
    detail: str | None = None
    since: float = field(default_factory=time.monotonic)
    epoch: int = 0

    def set(self, state: str, detail: str | None = None) -> None:
        if state == "switching":
            self.epoch += 1
        self.state, self.detail, self.since = state, detail, time.monotonic()

    def view(self) -> dict[str, Any]:
        return {"state": self.state, "detail": self.detail,
                "for_seconds": round(time.monotonic() - self.since, 1)}  # fmt: skip

    def refusal(self) -> JSONResponse:
        error = "account_degraded" if self.state == "degraded" else "account_switching"
        detail = self.detail or ("the account switch is in progress" if error ==
                                 "account_switching" else "the account state is degraded")  # fmt: skip
        return JSONResponse({"error": error, "session_state": self.state, "detail": detail}, 423)


def _same(account: AccountState | None, login: int, server: str) -> bool:
    """The terminal reports exactly this account (login and server)."""
    return (account is not None and account.login is not None and int(account.login) == int(login)
            and account.server == server)  # fmt: skip


def mask_login(login: object) -> str | None:
    if login is None or login == "":
        return None
    text = str(login)
    return "*" * max(len(text) - 3, 1) + text[-3:]


log = logging.getLogger("maq_mt5_gateway.writes")
admin_log = logging.getLogger("maq_mt5_gateway.admin")

#: Writes the gateway kill switch refuses. Close and cancel reduce risk and stay allowed.
KILL_SWITCH_REFUSES = frozenset({WriteAction.SUBMIT, WriteAction.MODIFY})


class KillSwitchEngaged(Exception):
    """The gateway-local kill switch refuses every write (HTTP 423)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class GatewayKillSwitch:
    """A file whose **presence** engages the switch. Anything unclear counts as engaged.

    ``path=None`` means no kill switch is configured: writes are refused (fail closed).
    """

    path: Path | None

    def problem(self) -> str | None:
        if self.path is None:
            return "no gateway kill switch is configured (--kill-switch-file)"
        try:
            engaged = self.path.exists()
        except OSError as error:  # an unreadable location is not "released"
            return f"the kill switch state cannot be read ({type(error).__name__})"
        return "the gateway kill switch is engaged" if engaged else None


#: v03.4.8: how long a fresh account read may take before the request is refused (fail closed).
ACCOUNT_READ_TIMEOUT = 10.0


async def read_account_within(broker: Broker, timeout: float) -> AccountState:
    """The terminal's account, read now; ``BrokerConnectionError`` if it takes over ``timeout``.

    The MT5 call keeps running on the adapter's worker thread; only the answer is refused (a
    request never waits indefinitely for a hung terminal, and nothing is served without it).
    """
    try:
        async with asyncio.timeout(timeout):  # never asyncio.wait_for: before Python 3.12 it can swallow a cancellation
            return await broker.account()
    except TimeoutError:
        raise BrokerConnectionError(
            f"the account could not be read within {timeout:g}s; nothing is served without it"
        ) from None


class AccountGuard:
    """Serve data only for allowed account types.

    v03.4.8: the account is read **fresh** for every data request (``ttl`` 0, the default), within
    ``read_timeout`` seconds; no cached account kind authorizes a read, and an account that cannot
    be read in time refuses the request (502). A positive ``ttl`` (tests only; the CLI never sets
    it) re-uses the last kind for that many seconds.
    """

    def __init__(self, broker: Broker, allowed: frozenset[str], ttl: float = 0.0,
                 read_timeout: float = ACCOUNT_READ_TIMEOUT) -> None:  # fmt: skip
        self._broker = broker
        self._allowed = allowed
        self._ttl = ttl
        self._read_timeout = read_timeout
        self._kind: str | None = None
        self._checked = 0.0

    @property
    def kind(self) -> str | None:
        return self._kind

    def invalidate(self) -> None:
        """Forget the cached kind (an account switch starts): the next check reads fresh."""
        self._kind, self._checked = None, 0.0

    async def refresh(self) -> str:
        return (await self.fresh()).kind.value

    async def fresh(self) -> AccountState:
        """Read the account now (writes never use the cached kind) and update the cache."""
        try:
            account = await read_account_within(self._broker, self._read_timeout)
        except BrokerConnectionError:
            self.invalidate()  # an unreadable account leaves nothing that could authorize later
            raise
        self._kind, self._checked = account.kind.value, time.monotonic()
        return account

    async def check(self) -> None:
        if self._kind is None or self._ttl <= 0 or time.monotonic() - self._checked > self._ttl:
            await self.refresh()
        if self._kind not in self._allowed:
            raise AccountNotAllowedError(self._kind or "unknown")


#: Historical date-range export (read only): the protected hold-out starts here (docs/GOVERNANCE.md section 3)
RANGE_HOLDOUT_FROM = datetime(2026, 8, 10, tzinfo=UTC)
#: at most this many days per request (about 9 000 M5 bars); pagination is the caller's
RANGE_MAX_DAYS = {Timeframe.M1: 7, Timeframe.M5: 32, Timeframe.M15: 93, Timeframe.M30: 186, Timeframe.H1: 366,
                  Timeframe.H4: 1100, Timeframe.D1: 3700}  # fmt: skip
RANGE_MIN_INTERVAL = 1.0
#: Market Intelligence P2: the explicit allowlist of the historical export (the research instrument and the broker
#: cross-asset series of ``maq_api.features.crossasset``); any other symbol is refused before the terminal is read
RANGE_SYMBOLS: frozenset[str] = frozenset({"XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD",
                                           "AUDUSD", "USDSEK"})  # fmt: skip
RANGE_TIMEOUT = 60.0
BEFORE_MAX_COUNT = 1000  # one page of an operator's chart
BEFORE_TIMEOUT = 10.0  # the api's client waits 15 s
BEFORE_MIN_INTERVAL = 1.0
BEFORE_YEARS = range(1990, 2100)


def create_app(
    broker: Broker,
    *,
    token: str,
    poll: Callable[[], Awaitable[object]] | None = None,
    poll_interval: float = 1.0,
    event_capacity: int = 1000,
    allowed_account_kinds: frozenset[str] = ALLOWED_ACCOUNT_KINDS,
    account_check_ttl: float = 0.0,
    account_read_timeout: float = ACCOUNT_READ_TIMEOUT,
    server_clock: ServerClock | None = None,
    kill_switch: GatewayKillSwitch | None = None,
    admin_token: str | None = None,
    bootstrap_account: tuple[int, str, str] | None = None,
    on_fatal: Callable[[int], None] | None = None,
    demo_servers: frozenset[str] = DEFAULT_DEMO_SERVERS,
    ea_bridge: EaBridge | None = None,
    recalibrate: Callable[[str, str | None], Awaitable[None]] | None = None,
    advance_clock: Callable[[], None] | None = None,
    start_degraded: str | None = None,
    range_symbols: frozenset[str] = RANGE_SYMBOLS,
    tick_symbol: str | None = None,
) -> FastAPI:
    """Build the API around a connected broker.

    ``poll`` (e.g. ``Mt5Broker.poll``) is called every ``poll_interval`` seconds
    in the background so server-side fills and closes become events.
    ``server_clock`` describes the trade server's UTC offset; served ticks are
    checked against it and ``/status`` reports it.
    ``demo_servers`` is the explicit allowlist of DEMO trade servers ``/admin/session`` may log
    into (checked before ``mt5.login``; ``maq_core.demo_servers``).
    ``ea_bridge`` (v03.5.0) serves the TECHI EA file bridge (``maq_mt5_gateway.ea``);
    ``recalibrate(trigger, server)`` re-detects the verified trade server's offset after an admin
    login. ``advance_clock`` applies DST transitions for that server before serving data.
    ``account_check_ttl`` 0 (default): every data request reads the account fresh, within
    ``account_read_timeout`` seconds (v03.4.8: a stale account snapshot never authorizes data).
    ``start_degraded`` (a reason) starts the session ``degraded``: the start-up account could not
    be verified, so nothing is served until ``POST /admin/session`` verifies a DEMO account.
    """
    clock = server_clock or ServerClock()
    if len(token) < 16:
        raise ValueError("the gateway token must be at least 16 characters")
    if admin_token is not None:
        if len(admin_token) < 16:
            raise ValueError("the gateway admin token must be at least 16 characters")
        if secrets.compare_digest(admin_token, token):
            raise ValueError("the admin token must differ from the read token (one per origin)")
    events = EventLog(event_capacity)
    if not 0 < account_read_timeout <= 120:
        raise ValueError("account_read_timeout must be within (0, 120] seconds")
    account_guard = AccountGuard(broker, allowed_account_kinds, account_check_ttl,
                                 account_read_timeout)  # fmt: skip
    session = SessionState()
    if start_degraded is not None:
        session.set("degraded", start_degraded)
    started = time.monotonic()

    async def tick_identity() -> Identity | None:
        """The account the ticks belong to, read now; None while nothing may be served."""
        account = await read_account_within(broker, account_read_timeout)
        login, kind = mask_login(account.login), account.kind.value
        if session.state != "idle" or kind not in allowed_account_kinds or login is None or not account.server:
            return None
        return Identity(account.server, login, kind)

    collector = None if tick_symbol is None else TickCollector(broker, tick_symbol, tick_identity, lambda: session.state == "idle",
                                                               prepare=advance_clock or (lambda: None))  # fmt: skip

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        subscription = broker.events()
        tasks = [asyncio.create_task(_forward(subscription, events))]
        if poll is not None:
            tasks.append(asyncio.create_task(
                _keep_polling(poll, poll_interval, lambda: session.state == "idle")))  # fmt: skip
        if collector is not None:
            tasks.append(asyncio.create_task(collector.run()))
        try:
            yield
        finally:
            subscription.close()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="maq MT5 gateway", version=__version__, lifespan=lifespan)
    app.state.events = events
    app.state.session = session

    @app.middleware("http")
    async def _switch_overlap(request: Request, call_next: Any) -> Any:
        """A GET that overlapped the start of an account switch is not served (F-01)."""
        if request.method != "GET" or request.url.path in UNGATED_PATHS:
            return await call_next(request)
        epoch = session.epoch
        response = await call_next(request)
        if response.status_code < 400 and (session.epoch != epoch or session.state != "idle"):
            return session.refusal()
        return response

    async def authorized(authorization: Annotated[str | None, Header()] = None) -> None:
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given, token):
            raise HTTPException(status_code=401, detail="missing or wrong bearer token")

    async def session_idle() -> None:
        if session.state != "idle":
            raise AccountTransitionError(session.state, session.detail or "")

    async def demo_only() -> None:
        await account_guard.check()
        if advance_clock is not None:
            await session_idle()
            advance_clock()

    auth = [Depends(authorized)]
    data = [Depends(authorized), Depends(session_idle), Depends(demo_only)]

    async def admin_authorized(authorization: Annotated[str | None, Header()] = None) -> None:
        scheme, _, given = (authorization or "").partition(" ")
        if (admin_token is None or scheme.lower() != "bearer"
                or not secrets.compare_digest(given, admin_token)):  # fmt: skip
            raise HTTPException(status_code=401, detail="missing or wrong admin token")

    session_lock = asyncio.Lock()
    last_good: list[tuple[int, str, str]] = [bootstrap_account] if bootstrap_account else []

    @app.exception_handler(AccountNotAllowedError)
    async def _not_demo(_: Request, error: AccountNotAllowedError) -> JSONResponse:
        body = {"error": "account_not_demo", "account_kind": error.kind, "detail": str(error)}
        return JSONResponse(body, status_code=423)

    @app.exception_handler(AccountTransitionError)
    async def _transition(_: Request, error: AccountTransitionError) -> JSONResponse:
        return session.refusal()

    @app.exception_handler(UnknownSymbolError)
    async def _unknown_symbol(_: Request, error: UnknownSymbolError) -> JSONResponse:
        return JSONResponse({"error": "unknown_symbol", "detail": str(error)}, status_code=404)

    @app.exception_handler(NoPriceError)
    async def _no_price(_: Request, error: NoPriceError) -> JSONResponse:
        return JSONResponse({"error": "no_price", "detail": str(error)}, status_code=503)

    @app.exception_handler(BrokerRejection)
    async def _rejected(_: Request, error: BrokerRejection) -> JSONResponse:
        body = {
            "error": "rejected",
            "reason": error.reason.value,
            "message": error.message,
            "broker_code": error.broker_code,
        }
        return JSONResponse(body, status_code=409)

    @app.exception_handler(BrokerWriteRefused)
    async def _locked(_: Request, error: BrokerWriteRefused) -> JSONResponse:
        body = {"error": "execution_locked", "codes": error.codes, "detail": str(error)}
        return JSONResponse(body, status_code=403)

    switch = kill_switch or GatewayKillSwitch(None)

    @app.exception_handler(KillSwitchEngaged)
    async def _kill_switch(_: Request, error: KillSwitchEngaged) -> JSONResponse:
        return JSONResponse({"error": "kill_switch", "detail": error.reason}, status_code=423)

    async def guard(
        action: WriteAction,
        key: str | None = None,
        symbol: str | None = None,
        *,
        stop_loss: float | None = None,
        volume: float | None = None,
        origin: WriteOrigin = WriteOrigin.RELAYED,
    ) -> None:
        request = WriteRequest(
            action=action,
            venue=venue_of(broker),
            source=f"maq_mt5_gateway.{action.value}",
            symbol=symbol,
            account_kind=account_guard.kind,
            stop_loss=stop_loss,
            volume=volume,
            origin=origin,
        )
        try:
            if not mode_enabled(origin):
                require_broker_write(request)  # locked: refuse without reading the terminal
            if session.state != "idle":  # F-01/F-03: never write while the account is unverified
                log.warning("write refused: %s %s %s account %s", action.value, key or "-",
                            symbol or "-", session.state)  # fmt: skip
                raise AccountTransitionError(session.state, session.detail or "")
            account = await account_guard.fresh()
            require_broker_write(
                dataclasses.replace(
                    request,
                    account_kind=account.kind.value,
                    account_server=account.server,
                    account_login=str(account.login) if account.login is not None else None,
                )
            )
            problem = switch.problem() if action in KILL_SWITCH_REFUSES else None
            if problem is not None:
                raise KillSwitchEngaged(problem)
        except BrokerWriteRefused as refused:
            log.warning("write refused: %s %s %s codes=%s", action.value, key or "-",
                        symbol or "-", ",".join(refused.codes))  # fmt: skip
            raise
        except KillSwitchEngaged as engaged:
            log.warning("write refused: %s %s %s kill_switch (%s)", action.value, key or "-",
                        symbol or "-", engaged.reason)  # fmt: skip
            raise
        log.info("write authorized: %s %s %s", action.value, key or "-", symbol or "-")

    @app.exception_handler(BrokerConnectionError)
    async def _unavailable(_: Request, error: BrokerConnectionError) -> JSONResponse:
        return JSONResponse({"error": "broker_unavailable", "detail": str(error)}, status_code=502)

    if admin_token is not None:

        async def recalibrate_session(trigger: str, account: AccountState) -> None:
            if recalibrate is None:
                return
            try:
                await asyncio.wait_for(recalibrate(trigger, account.server), 30)
            except Exception as error:  # the verified login still stands
                clock.set_server(account.server)
                clock.source = "auto_unverified"
                clock.detail = f"re-detection after the login failed ({type(error).__name__})"

        async def read_account() -> AccountState | None:
            try:
                return await read_account_within(broker, account_read_timeout)
            except BrokerConnectionError:
                return None

        async def restore(login: Callable[..., Awaitable[AccountState]],
                          before: AccountState | None, why: str,
                          failed: tuple[int, str]) -> tuple[bool, AccountState | None]:  # fmt: skip
            """Bring the terminal back to the previous DEMO account and verify it (F-03).

            The previous account is ``last_good`` (the last verified DEMO login), else the DEMO
            account the terminal was on before the switch. ``last_good`` is not logged in again
            when it is the account whose login just failed (no blind retry of a credential).
            ``(restored, account now)``.
            """
            session.set("restoring", why)
            previous = last_good[-1] if last_good else None
            target = ((previous[0], previous[2]) if previous else
                      (int(before.login), str(before.server)) if before is not None and before.login
                      is not None and before.kind.value in allowed_account_kinds else None)  # fmt: skip
            current = await read_account()
            restored = (target is not None and _same(current, *target) and current is not None
                        and current.kind.value in allowed_account_kinds)  # fmt: skip
            logged_back_in = False
            if not restored and previous is not None and (previous[0], previous[2]) != failed:
                try:
                    current = await login(*previous)
                    restored = (_same(current, previous[0], previous[2])
                                and current.kind.value in allowed_account_kinds)  # fmt: skip
                    logged_back_in = restored
                except BrokerConnectionError:
                    current = await read_account()
            if restored:
                with contextlib.suppress(BrokerConnectionError):
                    await account_guard.fresh()
                if logged_back_in and current is not None:
                    await recalibrate_session("admin_restore", current)
                session.set("idle")
                return True, current
            account_guard.invalidate()
            session.set("degraded", f"{why}; the previous DEMO account could not be restored")
            return False, current

        @app.post("/admin/session", dependencies=[Depends(admin_authorized)])
        async def admin_session(body: SessionRequest) -> JSONResponse:
            login = getattr(broker, "login", None)
            if login is None:
                raise HTTPException(status_code=501, detail={"error": "not_supported"})
            if not is_allowed(body.server, demo_servers):  # F-04: before the password is used
                admin_log.warning("admin session: %s refused before login: not on the DEMO "
                                  "server allowlist", body.server)  # fmt: skip
                return JSONResponse({"error": "server_not_allowed", "server": body.server,
                                     "detail": "the trade server is not on the gateway's DEMO "
                                     "server allowlist"}, 403)  # fmt: skip
            if session_lock.locked():  # F-01: one account switch at a time, never queued
                return JSONResponse({"error": "session_busy", "session_state": session.state,
                                     "detail": "another account switch is in progress"}, 409)  # fmt: skip
            async with session_lock:
                try:
                    session.set("switching", f"logging in on {body.server}")  # first: data stops
                    account_guard.invalidate()
                    before = await read_account()
                    try:
                        account: AccountState | None = await login(body.login, body.password,
                                                                   body.server)  # fmt: skip
                        failure = None
                    except BrokerConnectionError as error:
                        account, failure = None, str(error)[:200]
                    if failure is None and account is not None \
                            and account.kind.value in allowed_account_kinds:  # fmt: skip
                        account = await read_account()  # verify what the terminal reports
                        if account is None or not _same(account, body.login, body.server) or \
                                account.kind.value not in allowed_account_kinds:  # fmt: skip
                            failure = (
                                "the terminal does not report the requested account after the login"
                            )
                    if failure is not None:
                        admin_log.warning("admin session: login to %s on %s failed",
                                          mask_login(body.login), body.server)  # fmt: skip
                        restored, now = await restore(login, before, "the login failed",
                                                      (body.login, body.server))  # fmt: skip
                        fatal = now is not None and now.kind.value not in allowed_account_kinds
                        admin_log.warning("admin session: previous account restored: %s; session %s",
                                          restored, session.state)  # fmt: skip
                        if fatal and on_fatal is not None:
                            on_fatal(3)  # a non-DEMO account is on the terminal and stays: stop
                        return JSONResponse({"error": "login_failed", "detail": failure,
                                             "restored_previous": restored,
                                             "session_state": session.state}, 502)  # fmt: skip
                    assert account is not None
                    kind = account.kind.value
                    if kind not in allowed_account_kinds:
                        restored, now = await restore(login, before, f"a {kind.upper()} account was "
                                                      "refused (DEMO only)", (body.login, body.server))  # fmt: skip
                        admin_log.warning("admin session: %s account refused (DEMO only); previous "
                                          "account restored: %s", kind.upper(), restored)  # fmt: skip
                        if not restored and on_fatal is not None:
                            on_fatal(3)  # stop serving; the supervisor writes the non-DEMO sentinel
                        return JSONResponse({"error": "account_not_demo", "account_kind": kind,
                                             "restored_previous": restored}, 423)  # fmt: skip
                    last_good[:] = [(body.login, body.password, body.server)]
                    await recalibrate_session("admin_login", account)
                    session.set("idle")
                    admin_log.info("admin session: DEMO account %s on %s", mask_login(account.login),
                                   account.server)  # fmt: skip
                    return JSONResponse({"account_kind": kind, "server": account.server,
                                         "login_masked": mask_login(account.login),
                                         "currency": account.currency})  # fmt: skip
                except BaseException:  # a bug or a cancellation: never stuck mid-switch
                    if session.state in ("switching", "restoring"):
                        account_guard.invalidate()
                        session.set("degraded", "the account switch was interrupted")
                    raise

    if ea_bridge is not None:
        _ea_routes(app, ea_bridge, auth=auth, admin=[Depends(admin_authorized)], session=session)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "broker": broker.name,
            "version": __version__,
            "execution": "locked" if not broker_writes_permitted() else "unlocked",
        }

    @app.get("/account", dependencies=data)
    async def account() -> AccountState:
        # The login stays on this machine; /status reports a masked form.
        return (await broker.account()).model_copy(update={"login": None})

    @app.get("/symbols", dependencies=data)
    async def available_symbols(search: str | None = None) -> dict[str, list[str]]:
        lister = getattr(broker, "available_symbols", None)
        if lister is None:
            raise HTTPException(status_code=501, detail={"error": "not_supported"})
        names: list[str] = await lister()
        if search:
            names = [n for n in names if n.upper().startswith(search.upper())]
        return {"symbols": names}

    @app.get("/status", dependencies=auth)
    async def status() -> dict[str, Any]:
        """Read-only link and account summary. Answers even for a non-demo account."""
        if advance_clock is not None and session.state == "idle":
            advance_clock()
        info: dict[str, Any] = {
            "gateway_version": __version__,
            "broker": broker.name,
            "execution": "locked" if not broker_writes_permitted() else "unlocked",
            "uptime_seconds": round(time.monotonic() - started, 1),
            "allowed_account_kinds": sorted(allowed_account_kinds),
            "platform": platform.system() or "unknown",
            "server_time": clock.view(),
            "admin_session": admin_token is not None,  # ADR-0018 §5 route present
            "session": session.view(),  # v03.4.8: the account switch state
            "demo_servers": sorted(demo_servers),
            "ea": ea_bridge.view() if ea_bridge is not None else None,
            "tick_stream": None if collector is None else {"symbol": collector.symbol, **collector.facts()},  # MT-4
        }
        if session.state in ("switching", "restoring"):  # the account is mid-switch: not read
            return {**info, "account_connected": False, "detail": "account switch in progress"}
        try:
            acct = await read_account_within(broker, account_read_timeout)
        except BrokerConnectionError as error:
            return {**info, "account_connected": False, "detail": str(error)}
        terminal_status = getattr(broker, "terminal_status", None)
        terminal: dict[str, Any] | None = None
        if terminal_status is not None:
            try:
                terminal = await asyncio.wait_for(terminal_status(), account_read_timeout)
            except TimeoutError:
                terminal = {"connected": None, "detail": "terminal_info did not answer in time"}
        return {
            **info,
            "account_connected": True,
            "account_kind": acct.kind.value,
            "account_allowed": acct.kind.value in allowed_account_kinds,
            "server": acct.server,
            "server_allowed": is_allowed(acct.server, demo_servers),  # v03.4.8, informational
            "currency": acct.currency,
            "login_masked": mask_login(acct.login),
            # v03.5.0: the ACCOUNT's company (account_info().company, e.g. "Raw Trading Ltd"); the
            # terminal's company (terminal_info().company) stays in `terminal`
            "account_company": acct.company,
            "terminal": terminal,
        }

    if collector is not None:

        async def stream_refusal() -> str | None:
            """The same conditions as for every data route: no switch in progress, a DEMO account read now."""
            try:
                await session_idle()
                await account_guard.check()
            except AccountTransitionError:
                return "account_switching"
            except AccountNotAllowedError:
                return "account_not_demo"
            except BrokerConnectionError:
                return "broker_unavailable"
            return None

        app.state.ticks = collector
        add_route(app, collector, token=token, refusal=stream_refusal)

    @app.get("/symbols/{symbol}", dependencies=data)
    async def symbol_spec(symbol: str) -> SymbolSpec:
        return await broker.symbol_spec(symbol)

    @app.get("/symbols/{symbol}/diagnostics", dependencies=data)
    async def symbol_diagnostics(
        symbol: str, move: Annotated[float | None, Query(gt=0, le=100_000)] = None
    ) -> dict[str, Any]:
        """Raw tick-value fields and ``order_calc_profit`` results. Read-only: no order."""
        diagnose = getattr(broker, "symbol_diagnostics", None)
        if diagnose is None:
            raise HTTPException(status_code=501, detail={"error": "not_supported"})
        result: dict[str, Any] = await diagnose(symbol, move=move)
        return result

    @app.get("/symbols/{symbol}/margin", dependencies=data)
    async def symbol_margin(
        symbol: str,
        side: Side,
        volume: Annotated[float, Query(gt=0, le=100_000)],
        price: Annotated[float | None, Query(gt=0, le=1e9)] = None,
    ) -> dict[str, Any]:
        """MT5's initial margin for a hypothetical order (``order_calc_margin``). Read-only: no
        order, no setting; DEMO accounts only, the read token like every data route (v03.4.8)."""
        calculate = getattr(broker, "calculate_margin", None)
        if calculate is None:
            raise HTTPException(status_code=501, detail={"error": "not_supported"})
        margin: float = await calculate(symbol, side, volume, price)
        return {"symbol": symbol, "side": side.value, "volume": volume, "price": price,
                "margin": margin}  # fmt: skip

    @app.get("/ticks/{symbol}", dependencies=data)
    async def tick(symbol: str) -> Tick:
        result = await broker.tick(symbol)
        clock.observe(symbol, result.time)
        return result

    @app.get("/bars/{symbol}", dependencies=data)
    async def bars(
        symbol: str, timeframe: Timeframe, count: Annotated[int, Query(gt=0, le=10_000)]
    ) -> list[Bar]:
        return await broker.bars(symbol, timeframe, count)

    before_read: list[asyncio.Task[list[Bar]]] = []  # the running or last read
    before_lock, before_last = asyncio.Lock(), [0.0]

    @app.get("/bars/{symbol}/before", dependencies=data)
    async def bars_before(symbol: str, timeframe: Timeframe, before: datetime,
                          count: Annotated[int, Query(gt=0, le=BEFORE_MAX_COUNT)] = 300) -> dict[str, Any]:  # fmt: skip
        """Read only, for the operator's chart (``techi-gateway-bars-before/1``): completed bars that opened before ``before``.

        A route of its own, because an older image would ignore an unknown parameter of ``/bars/{symbol}`` and answer with the
        newest bars. It names the account it read and the clock rule it used. Not a research export.

        One read at a time, at most one a second. A read that outlives its time limit goes on in the terminal, so until it has
        really ended the next request is refused (429): queued reads would hold up the ticks."""
        if before.tzinfo is None or before.year not in BEFORE_YEARS:
            raise HTTPException(status_code=422, detail={"error": "utc_required", "message": "before needs a time zone and a usual year"})
        if timeframe not in RANGE_MAX_DAYS:
            raise HTTPException(status_code=422, detail={"error": "timeframe", "message": "M1 to D1"})
        reader = getattr(broker, "bars_before", None)
        if reader is None:
            raise HTTPException(status_code=501, detail={"error": "not_supported"})
        if before_lock.locked() or any(not t.done() for t in before_read):
            raise HTTPException(status_code=429, detail={"error": "busy"}, headers={"Retry-After": "2"})
        async with before_lock:
            await asyncio.sleep(max(0.0, BEFORE_MIN_INTERVAL - (time.monotonic() - before_last[0])))
            account = await read_account_within(broker, account_read_timeout)
            task = asyncio.ensure_future(reader(symbol, timeframe, before.astimezone(UTC), count))
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # an abandoned read's error is not "never retrieved"
            before_read[:] = [task]
            try:
                found: list[Bar] = await asyncio.wait_for(asyncio.shield(task), BEFORE_TIMEOUT)
            except TimeoutError:
                raise HTTPException(status_code=504, detail={"error": "timeout"}) from None
            finally:
                before_last[0] = time.monotonic()
            after = await read_account_within(broker, account_read_timeout)
        if (account.server, account.login) != (after.server, after.login):
            raise HTTPException(status_code=409, detail={"error": "account_changed"})
        return {"format": "techi-gateway-bars-before/1", "symbol": symbol, "timeframe": timeframe.value,
                "before": before.astimezone(UTC).isoformat(), "server": account.server, "login_masked": mask_login(account.login),
                "account_kind": account.kind.value, "clock_rule": KNOWN_SERVER_RULES.get(account.server or "") if clock.time_rule() else None,
                "count": len(found), "bars": [b.model_dump(mode="json") for b in found]}  # fmt: skip

    range_lock = asyncio.Lock()
    range_last = [0.0]

    @app.get("/bars/{symbol}/range", dependencies=data)
    async def bars_range(
        symbol: str, timeframe: Timeframe, start: datetime, end: datetime
    ) -> dict[str, Any]:
        """Read-only historical export (``techi-gateway-rates-range/1``): the completed bars whose open time lies in
        [start, end) UTC, from the terminal's own history (no order, no account change, no login). Bounded: at most
        ``RANGE_MAX_DAYS[timeframe]`` days per request, ``end`` never at or after the protected hold-out
        (``RANGE_HOLDOUT_FROM``), one request at a time at most every ``RANGE_MIN_INTERVAL`` seconds, a
        ``RANGE_TIMEOUT`` second limit. Each bar carries its broker SERVER time and its UTC time converted by the
        server's documented DST rule (``clock.KNOWN_SERVER_RULES``; an unknown server is refused, never guessed).
        ``terminal`` reports the terminal's history limit, so an empty or short answer is explained."""
        if symbol not in range_symbols:
            raise HTTPException(status_code=403, detail={"error": "symbol_not_allowed",
                                                         "message": "the historical export serves the research "
                                                                    "allowlist only"})  # fmt: skip
        if start.tzinfo is None or end.tzinfo is None:
            raise HTTPException(status_code=422, detail={"error": "utc_required", "message": "start / end in UTC"})
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        if not start < end:
            raise HTTPException(status_code=422, detail={"error": "bad_range", "message": "start before end"})
        if end > RANGE_HOLDOUT_FROM:
            raise HTTPException(status_code=403, detail={"error": "protected_holdout",
                                                         "message": "the range reaches the protected hold-out"})  # fmt: skip
        limit = RANGE_MAX_DAYS.get(timeframe)
        if limit is None or (end - start).total_seconds() > limit * 86400:
            raise HTTPException(status_code=422, detail={"error": "range_too_long",
                                                         "message": f"at most {limit} days of {timeframe.value}"})  # fmt: skip
        reader = getattr(broker, "rates_range", None)
        if reader is None:
            raise HTTPException(status_code=501, detail={"error": "not_supported"})
        async with range_lock:
            wait = RANGE_MIN_INTERVAL - (time.monotonic() - range_last[0])
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                account = await broker.account()
                rule = KNOWN_SERVER_RULES.get(account.server or "")
                if rule is None:
                    raise HTTPException(status_code=409, detail={"error": "clock_rule_unknown",
                                                                 "message": "no documented DST rule for this server"})  # fmt: skip
                server_from = (start + timedelta(hours=1)).replace(tzinfo=None)  # earliest server time (GMT+2 - 1 h)
                server_to = (end + timedelta(hours=4)).replace(tzinfo=None)  # latest server time (GMT+3 + 1 h)
                rows = await asyncio.wait_for(reader(symbol, timeframe, server_from, server_to), RANGE_TIMEOUT)
                facts_reader = getattr(broker, "terminal_facts", None)
                facts = dict(await facts_reader()) if facts_reader is not None else {}
            except TimeoutError:
                raise HTTPException(status_code=504, detail={"error": "timeout"}) from None
            finally:
                range_last[0] = time.monotonic()
        bars, ambiguous = [], 0
        for row in rows:
            server = datetime.fromtimestamp(row["server_epoch"], UTC).replace(tzinfo=None)
            utcs = [server.replace(tzinfo=UTC) - timedelta(hours=h) for h in (2, 3)
                    if rule_offset_hours(rule, server.replace(tzinfo=UTC) - timedelta(hours=h)) == h]  # fmt: skip
            if len(utcs) != 1:
                ambiguous += 1
                continue
            if not start <= utcs[0] < end:
                continue
            bars.append({"server_time": server.strftime("%Y-%m-%dT%H:%M:%S"), "time_utc": utcs[0].isoformat(),
                         **{k: row[k] for k in ("open", "high", "low", "close", "tick_volume", "spread",
                                                "real_volume")}})  # fmt: skip
        return {"format": "techi-gateway-rates-range/1", "symbol": symbol, "timeframe": timeframe.value,
                "start": start.isoformat(), "end": end.isoformat(), "server": account.server, "clock_rule": rule,
                "count": len(bars), "ambiguous_dropped": ambiguous,
                "first_bar_utc": bars[0]["time_utc"] if bars else None,
                "last_bar_utc": bars[-1]["time_utc"] if bars else None,
                "terminal": {"maxbars": facts.get("maxbars"), "build": facts.get("build")}, "bars": bars}  # fmt: skip

    @app.get("/positions", dependencies=data)
    async def positions(symbol: str | None = None) -> list[Position]:
        return await broker.positions(symbol)

    @app.get("/orders/working", dependencies=data)
    async def working_orders(symbol: str | None = None) -> list[WorkingOrder]:
        return await broker.working_orders(symbol)

    @app.get("/trades/closed", dependencies=data)
    async def closed_trades(since: datetime | None = None) -> list[ClosedTrade]:
        return await broker.closed_trades(since)

    @app.get("/deals", dependencies=data)
    async def deals(since: datetime | None = None) -> list[Deal]:
        """Read only (v03.7.0): the account's BUY / SELL trade deals with the broker's own tickets and magic."""
        reader = getattr(broker, "deals", None)
        if reader is None:
            raise HTTPException(501, detail="deal history is not offered by this broker")
        result: list[Deal] = await reader(since)
        return result

    @app.post("/orders", dependencies=auth)
    async def submit(order: OrderRequest) -> OrderResult:
        await guard(WriteAction.SUBMIT, order.client_order_id, order.symbol, stop_loss=order.sl,
                    volume=order.volume, origin=order.origin)  # fmt: skip
        return await broker.submit(order)

    @app.get("/orders/{client_order_id}", dependencies=data)
    async def find_order(client_order_id: str) -> OrderResult:
        result = await broker.find_order(client_order_id)
        if result is None:
            raise HTTPException(status_code=404, detail={"error": "order_not_found"})
        return result

    @app.delete("/orders/{client_order_id}", dependencies=auth)
    async def cancel(client_order_id: str) -> OrderResult:
        await guard(WriteAction.CANCEL, client_order_id)
        return await broker.cancel(client_order_id)

    @app.post("/positions/{position_id}/close", dependencies=auth)
    async def close_position(position_id: str, body: CloseRequest) -> OrderResult:
        await guard(WriteAction.CLOSE, body.client_order_id)
        return await broker.close_position(
            position_id, client_order_id=body.client_order_id, volume=body.volume
        )

    @app.post("/positions/{position_id}/modify", dependencies=auth)
    async def modify_position(position_id: str, body: ModifyRequest) -> Position:
        await guard(WriteAction.MODIFY, position_id, stop_loss=body.sl)
        return await broker.modify_position(position_id, sl=body.sl, tp=body.tp)

    @app.get("/events", dependencies=data)
    async def read_events(
        after: Annotated[int, Query(ge=0)] = 0,
        wait: Annotated[float, Query(ge=0, le=60)] = 0,
    ) -> dict[str, Any]:
        items, last = await events.after(after, wait)
        return {"events": items, "last": last}

    return app


def _ea_routes(app: FastAPI, bridge: EaBridge, *, auth: list[Any], admin: list[Any],
               session: SessionState) -> None:  # fmt: skip
    """The TECHI EA file bridge (v03.5.0): signed control files in, telemetry out. No order path."""
    from maq_core import ea_protocol

    async def body_of(request: Request) -> Any:
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit()
                                     or int(declared) > ea_protocol.MAX_CONTROL_BYTES):  # fmt: skip
            raise ea_protocol.ProtocolError("too_large", "the body exceeds 256 KiB")
        raw = await request.body()
        if len(raw) > ea_protocol.MAX_CONTROL_BYTES:
            raise ea_protocol.ProtocolError("too_large", "the body exceeds 256 KiB")
        return ea_protocol.strict_loads(raw)

    async def write(kind: str, request: Request) -> JSONResponse:
        try:
            body = await body_of(request)
            if session.state != "idle":  # the account the body names may be switching
                return session.refusal()
            result = await bridge.write(kind, body)
        except ea_protocol.ProtocolError as error:
            status = {"demo_locked": 423, "too_large": 413, "replayed": 409}.get(error.code, 422)
            admin_log.warning("ea: %s refused (%s)", kind, error.code)
            return JSONResponse({"error": "ea_refused", "code": error.code, "detail": str(error)},
                                status)  # fmt: skip
        except EaUnavailable as error:
            admin_log.warning("ea: %s refused (%s)", kind, error.code)
            return JSONResponse({"error": error.code, "detail": error.detail}, 503)
        return JSONResponse(result, 201)

    @app.post("/admin/ea/manifest", dependencies=admin)
    async def ea_manifest(request: Request) -> JSONResponse:
        return await write("manifest", request)

    @app.post("/admin/ea/command", dependencies=admin)
    async def ea_command(request: Request) -> JSONResponse:
        # techi-ea-command/1 (pause, resume, stop, emergency_stop, revoke) or /2 restore_prev_state (D-DUR-1:
        # prev_sha256, never demo while locked, command_id persisted before the write; the EA result is PAUSED)
        return await write("command", request)

    @app.post("/admin/ea/context", dependencies=admin)
    async def ea_context(request: Request) -> JSONResponse:
        return await write("context", request)

    @app.get("/ea/status", dependencies=auth)
    async def ea_status() -> dict[str, Any]:
        result = await asyncio.to_thread(bridge.status)
        return {**result, "bridge": bridge.view()}

    @app.get("/ea/ledger/{portfolio_id}", dependencies=auth)
    async def ea_ledger(portfolio_id: str, after_seq: Annotated[int, Query(ge=0)] = 0,
                        limit: Annotated[int, Query(ge=1, le=500)] = 500) -> JSONResponse:  # fmt: skip
        try:
            result = await asyncio.to_thread(bridge.ledger, portfolio_id, after_seq, limit)
        except ea_protocol.ProtocolError as error:
            return JSONResponse(
                {"error": "ea_refused", "code": error.code, "detail": str(error)}, 422
            )
        return JSONResponse(result)


async def _forward(subscription: Subscription, events: EventLog) -> None:
    async for event in subscription:
        await events.add(event.model_dump(mode="json"))


async def _keep_polling(poll: Callable[[], Awaitable[object]], interval: float,
                        ready: Callable[[], bool] = lambda: True) -> None:  # fmt: skip
    while True:
        # A lost terminal is reported by the next request; keep trying. While the account is
        # switching or degraded nothing is polled (its deals could belong to either account).
        if ready():
            with contextlib.suppress(BrokerConnectionError):
                await poll()
        await asyncio.sleep(interval)
