"""The execution authorization boundary: the one place that decides whether a broker write may happen.

Every code path that can change state at a broker -- send an order, close or
modify a position, cancel a working order, flatten for the kill switch -- calls
:func:`require_broker_write` immediately before the write. The legacy MT5
executor, ``Mt5Broker``, ``Mt5GatewayBroker``, the gateway's HTTP routes and
the ``OrderManager`` all do, so a missed check in one layer is caught by the
next.

Phase 1 (monitoring / paper only)
---------------------------------
``BROKER_WRITES_LOCKED`` is a code constant, not configuration. While it is
``True`` every write to a broker venue is refused, whatever
``execution_config.yaml``, environment variables or CLI flags say: there is no
``enabled: true`` and no ``--live`` that unlocks it. Lifting the lock is a code
change that goes through review.

The other rules are evaluated *as well*, so they stay in force once the lock
is lifted and every refusal lists all of its reasons:

* only DEMO accounts; REAL, CONTEST and unknown account types are refused;
* an order that opens risk needs a positive stop loss and a positive volume;
* the request must name a symbol.

Simulated venues (``Venue.PAPER``: the in-process ``PaperBroker``) never touch
a broker and are allowed; strategy-level rules for them (stop loss required,
sizing) are the risk kernel's job.

Execution modes (R5-H3-D; ADR-0010 Amendment 1, **draft**, not yet accepted)
---------------------------------------------------------------------------
Two more code constants sit *under* the master lock, both ``False``:
``MANUAL_DEMO_WRITES_ENABLED`` (operator tickets) and ``AUTO_DEMO_WRITES_ENABLED``
(strategies). A broker write needs the master lock lifted **and** the constant
of its origin set. There is no constant for live trading: REAL accounts are
always refused. ``WriteOrigin.AI`` is refused under every combination.

Every broker write also needs a configured :class:`ExecutionPolicy` (DEMO
account allowlist, symbol allowlist, maximum volume per order). Without one,
every broker write is refused (``no_execution_policy``): fail closed.
"""

from __future__ import annotations

import logging
import math
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

log = logging.getLogger("maq.safety")

PHASE: Final = "phase-1"
#: Phase 1 lock. A code constant on purpose: configuration cannot change it.
BROKER_WRITES_LOCKED: Final = True
#: Manual DEMO trading (operator tickets). Lifting it is a reviewed code change.
MANUAL_DEMO_WRITES_ENABLED: Final = False
#: Automated DEMO trading (strategies). Not proposed to be lifted in R5.
AUTO_DEMO_WRITES_ENABLED: Final = False

_ALLOWED_ACCOUNT_KINDS: Final = frozenset({"demo"})


class ExecutionMode(StrEnum):
    """What the platform may do. Phase 1 defines no mode that reaches a broker."""

    MONITORING = "monitoring"  # read market and account data, record analysis
    PAPER = "paper"  # simulate fills locally, never at a broker


class Venue(StrEnum):
    PAPER = "paper"  # simulated in-process; no broker involved
    BROKER = "broker"  # anything that reaches a trade server (MT5, the gateway)


class WriteAction(StrEnum):
    SUBMIT = "submit"  # open or add risk
    CLOSE = "close"
    MODIFY = "modify"  # change SL / TP
    CANCEL = "cancel"
    FLATTEN = "flatten"  # kill switch: close everything of ours


class WriteOrigin(StrEnum):
    """Who decided the write. Callers that do not say are treated as automated."""

    OPERATOR_TICKET = "operator_ticket"  # one confirmed manual ticket
    STRATEGY = "strategy"  # engine pipeline, legacy loop: automated
    KILL_SWITCH = "kill_switch"  # flatten; follows the master lock only
    AI = "ai"  # never allowed to write, whatever the locks say
    # A transport or adapter layer (gateway, MT5 adapter) passing on a close,
    # modify or cancel whose origin was checked upstream. Allowed only while a
    # trading mode is enabled; it cannot open risk (SUBMIT carries its origin).
    RELAYED = "relayed"


class RefusalCode(StrEnum):
    PHASE_LOCK = "phase_lock"
    MODE_LOCKED = "mode_locked"
    ORIGIN_AI = "origin_ai"
    ACCOUNT_REAL = "account_real"
    ACCOUNT_CONTEST = "account_contest"
    ACCOUNT_UNKNOWN = "account_unknown"
    NO_EXECUTION_POLICY = "no_execution_policy"
    ACCOUNT_NOT_ALLOWLISTED = "account_not_allowlisted"
    SYMBOL_NOT_ALLOWLISTED = "symbol_not_allowlisted"
    VOLUME_LIMIT = "volume_limit"
    MISSING_STOP_LOSS = "missing_stop_loss"
    INVALID_VOLUME = "invalid_volume"
    MISSING_SYMBOL = "missing_symbol"
    # Raised by the order manager (maq_engine.orders), recorded the same way:
    KILL_SWITCH = "kill_switch"
    UNRESOLVED_ORDERS = "unresolved_orders"
    DUPLICATE_ORDER = "duplicate_order"
    RATE_LIMITED = "rate_limited"


@dataclass(frozen=True, slots=True)
class WriteRequest:
    """One intended broker write, described well enough to decide on it."""

    action: WriteAction
    venue: Venue
    source: str  # the code path asking, e.g. "legacy.mt5_executor.execute_signal"
    symbol: str | None = None
    account_kind: str | None = None  # AccountKind value; None when it is not known
    stop_loss: float | None = None
    volume: float | None = None
    origin: WriteOrigin = WriteOrigin.STRATEGY
    # The account the write goes to, read fresh by the layer that knows it. The
    # login is compared with the allowlist and never written to a message.
    account_server: str | None = None
    account_login: str | None = None


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """Server-side limits every broker write must satisfy (configured per process).

    ``demo_accounts`` holds ``(server, login)`` pairs. Matching is exact (the
    server name case-insensitively). ``symbols`` are exact broker symbol names.
    """

    demo_accounts: frozenset[tuple[str, str]]
    symbols: frozenset[str]
    max_volume_per_order: float

    def __post_init__(self) -> None:
        if not self.demo_accounts:
            raise ValueError("an execution policy needs at least one DEMO account")
        if not self.symbols:
            raise ValueError("an execution policy needs at least one symbol")
        if not _positive(self.max_volume_per_order):
            raise ValueError("max_volume_per_order must be a positive number")
        for server, login in self.demo_accounts:
            if not server.strip() or not login.strip():
                raise ValueError("an allowlisted account needs a server and a login")

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> ExecutionPolicy:
        """Build a policy from JSON-like data; unknown keys and bad values are errors.

        ``{"demo_accounts": [{"server": "...", "login": "..."}], "symbols": ["EURUSD"],
        "max_volume_per_order": 0.1}``
        """
        allowed = {"demo_accounts", "symbols", "max_volume_per_order"}
        if unknown := sorted(set(data) - allowed):
            raise ValueError(f"unknown execution policy keys: {', '.join(unknown)}")
        raw_accounts = data.get("demo_accounts")
        raw_symbols = data.get("symbols")
        raw_volume = data.get("max_volume_per_order")
        if not isinstance(raw_accounts, list) or not isinstance(raw_symbols, list):
            raise ValueError("demo_accounts and symbols must be lists")
        accounts: set[tuple[str, str]] = set()
        for entry in raw_accounts:
            if not isinstance(entry, dict) or set(entry) != {"server", "login"}:
                raise ValueError("each DEMO account needs exactly 'server' and 'login'")
            server, login = entry["server"], entry["login"]
            if not isinstance(server, str) or not isinstance(login, str | int):
                raise ValueError("a DEMO account's server is text and its login text or a number")
            accounts.add((server, str(login)))
        if not all(isinstance(symbol, str) and symbol for symbol in raw_symbols):
            raise ValueError("symbols must be non-empty strings")
        if isinstance(raw_volume, bool) or not isinstance(raw_volume, int | float):
            raise ValueError("max_volume_per_order must be a number")
        return cls(frozenset(accounts), frozenset(raw_symbols), float(raw_volume))

    def allows_account(self, server: str | None, login: str | None) -> bool:
        if not server or not login:
            return False
        wanted = (server.strip().lower(), login.strip())
        return any((s.strip().lower(), lg.strip()) == wanted for s, lg in self.demo_accounts)


@dataclass(frozen=True, slots=True)
class Refusal:
    code: RefusalCode
    message: str


@dataclass(frozen=True, slots=True)
class Authorization:
    request: WriteRequest
    allowed: bool
    refusals: tuple[Refusal, ...] = ()

    @property
    def reasons(self) -> list[str]:
        return [f"{r.code.value}: {r.message}" for r in self.refusals]


class BrokerWriteRefused(RuntimeError):
    """A broker write was refused by the execution authorization boundary.

    Deliberately not a ``BrokerError``: callers that retry or reinterpret broker
    errors must not swallow it.
    """

    def __init__(self, authorization: Authorization) -> None:
        self.authorization = authorization
        request = authorization.request
        super().__init__(
            f"broker write refused ({request.action.value} from {request.source}): "
            + "; ".join(authorization.reasons)
        )

    @property
    def codes(self) -> list[str]:
        return [r.code.value for r in self.authorization.refusals]


@dataclass(frozen=True, slots=True)
class RefusalRecord:
    at: datetime
    action: str
    venue: str
    source: str
    symbol: str | None
    codes: tuple[str, ...]
    message: str


@dataclass
class _Journal:
    """Recent refusals in this process, plus listeners that persist them elsewhere."""

    capacity: int = 200
    records: deque[RefusalRecord] = field(default_factory=deque)
    listeners: list[Callable[[RefusalRecord], None]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


_journal = _Journal()
_policy_lock = threading.Lock()
_policy: ExecutionPolicy | None = None


def set_execution_policy(policy: ExecutionPolicy | None) -> Callable[[], None]:
    """Install the process's execution policy; returns a function that restores the old one."""
    global _policy
    with _policy_lock:
        previous, _policy = _policy, policy

    def restore() -> None:
        global _policy
        with _policy_lock:
            _policy = previous

    return restore


def execution_policy() -> ExecutionPolicy | None:
    with _policy_lock:
        return _policy


def mode_enabled(origin: WriteOrigin) -> bool:
    """Whether the code constants allow writes from ``origin`` (the master lock included)."""
    return not BROKER_WRITES_LOCKED and _mode_constant(origin)


def evaluate_write(request: WriteRequest) -> Authorization:
    """Decide on a write; pure apart from reading the phase lock."""
    if request.venue is Venue.PAPER:
        if request.origin is WriteOrigin.AI:  # not even simulated: an operator decides
            refusal = Refusal(RefusalCode.ORIGIN_AI, "AI output never places orders itself")
            return Authorization(request, allowed=False, refusals=(refusal,))
        return Authorization(request, allowed=True)

    refusals: list[Refusal] = []
    if BROKER_WRITES_LOCKED:
        refusals.append(
            Refusal(
                RefusalCode.PHASE_LOCK,
                f"{PHASE} is monitoring/paper-only; broker writes are disabled in code",
            )
        )
    if request.origin is WriteOrigin.AI:
        refusals.append(
            Refusal(RefusalCode.ORIGIN_AI, "AI output never writes to a broker; an operator must")
        )
    elif not _mode_constant(request.origin):
        refusals.append(
            Refusal(
                RefusalCode.MODE_LOCKED,
                f"writes from {request.origin.value!r} are disabled in code "
                f"(manual DEMO {'on' if MANUAL_DEMO_WRITES_ENABLED else 'off'}, "
                f"automated DEMO {'on' if AUTO_DEMO_WRITES_ENABLED else 'off'})",
            )
        )

    kind = (request.account_kind or "").strip().lower()
    if kind == "real":
        refusals.append(Refusal(RefusalCode.ACCOUNT_REAL, "real-money accounts are never traded"))
    elif kind == "contest":
        refusals.append(Refusal(RefusalCode.ACCOUNT_CONTEST, "contest accounts are refused"))
    elif kind not in _ALLOWED_ACCOUNT_KINDS:
        refusals.append(
            Refusal(
                RefusalCode.ACCOUNT_UNKNOWN,
                f"account type {request.account_kind!r} is not a verified demo account",
            )
        )

    policy = execution_policy()
    if policy is None:
        refusals.append(
            Refusal(
                RefusalCode.NO_EXECUTION_POLICY,
                "no execution policy (DEMO account and symbol allowlists) is configured",
            )
        )
    else:
        if not policy.allows_account(request.account_server, request.account_login):
            refusals.append(
                Refusal(
                    RefusalCode.ACCOUNT_NOT_ALLOWLISTED,
                    f"the account on server {request.account_server!r} is not an allowlisted "
                    "DEMO account",
                )
            )
        if request.action is WriteAction.SUBMIT:
            if request.symbol and request.symbol not in policy.symbols:
                refusals.append(
                    Refusal(
                        RefusalCode.SYMBOL_NOT_ALLOWLISTED,
                        f"{request.symbol!r} is not an allowlisted symbol",
                    )
                )
            volume = request.volume
            if volume is not None and _positive(volume) and volume > policy.max_volume_per_order:
                refusals.append(
                    Refusal(
                        RefusalCode.VOLUME_LIMIT,
                        f"{volume} lots exceeds the {policy.max_volume_per_order} lot "
                        "maximum per order",
                    )
                )

    if request.action is WriteAction.SUBMIT:
        if not request.symbol:
            refusals.append(Refusal(RefusalCode.MISSING_SYMBOL, "no symbol"))
        if not _positive(request.stop_loss):
            refusals.append(
                Refusal(RefusalCode.MISSING_STOP_LOSS, "an order needs a positive stop loss")
            )
        if not _positive(request.volume):
            refusals.append(Refusal(RefusalCode.INVALID_VOLUME, "volume must be positive"))
    elif request.action is WriteAction.MODIFY and not _positive(request.stop_loss):
        # A modify without a stop would remove it (MT5 treats sl=0 as "no stop").
        refusals.append(
            Refusal(RefusalCode.MISSING_STOP_LOSS, "a modification must keep a positive stop loss")
        )

    return Authorization(request, allowed=not refusals, refusals=tuple(refusals))


def _mode_constant(origin: WriteOrigin) -> bool:
    """The mode constant for ``origin``, ignoring the master lock (reported separately)."""
    if origin is WriteOrigin.OPERATOR_TICKET:
        return bool(MANUAL_DEMO_WRITES_ENABLED)
    if origin is WriteOrigin.STRATEGY:
        return bool(AUTO_DEMO_WRITES_ENABLED)
    if origin is WriteOrigin.AI:
        return False
    # kill switch and relayed writes: while any trading mode is enabled
    return bool(MANUAL_DEMO_WRITES_ENABLED or AUTO_DEMO_WRITES_ENABLED)


def require_broker_write(request: WriteRequest) -> Authorization:
    """Return the authorization, or raise :class:`BrokerWriteRefused` and record why."""
    authorization = evaluate_write(request)
    if authorization.allowed:
        return authorization
    error = BrokerWriteRefused(authorization)
    record = RefusalRecord(
        at=datetime.now(UTC),
        action=request.action.value,
        venue=request.venue.value,
        source=request.source,
        symbol=request.symbol,
        codes=tuple(error.codes),
        message=str(error),
    )
    log.warning("%s", error)
    with _journal.lock:
        _journal.records.append(record)
        while len(_journal.records) > _journal.capacity:
            _journal.records.popleft()
        listeners = list(_journal.listeners)
    for listener in listeners:
        try:
            listener(record)
        except Exception:  # a broken audit sink must not turn a refusal into an allow
            log.exception("refusal listener failed")
    raise error


def broker_writes_permitted() -> bool:
    """Whether any broker write could be authorized at all (False throughout Phase 1).

    True only when the master lock is lifted **and** at least one trading mode is
    enabled. Entry points use it to force dry runs up front; the write sites still
    call :func:`require_broker_write`, so this is defence in depth, not the boundary.
    """
    return not BROKER_WRITES_LOCKED and bool(MANUAL_DEMO_WRITES_ENABLED or AUTO_DEMO_WRITES_ENABLED)


def execution_mode() -> ExecutionMode:
    return ExecutionMode.MONITORING


def recent_refusals() -> list[RefusalRecord]:
    with _journal.lock:
        return list(_journal.records)


def add_refusal_listener(listener: Callable[[RefusalRecord], None]) -> Callable[[], None]:
    """Call ``listener`` for every refusal; returns a function that removes it."""
    with _journal.lock:
        _journal.listeners.append(listener)

    def remove() -> None:
        with _journal.lock:
            if listener in _journal.listeners:
                _journal.listeners.remove(listener)

    return remove


def describe() -> dict[str, object]:
    """A JSON-friendly summary for health checks and the dashboard."""
    return {
        "phase": PHASE,
        "mode": execution_mode().value,
        "broker_writes_locked": BROKER_WRITES_LOCKED,
        "broker_writes_permitted": broker_writes_permitted(),
        "manual_demo_writes_enabled": bool(MANUAL_DEMO_WRITES_ENABLED),
        "auto_demo_writes_enabled": bool(AUTO_DEMO_WRITES_ENABLED),
        "ai_direct_execution": "denied",
        "execution_policy_configured": execution_policy() is not None,
        "allowed_account_kinds": sorted(_ALLOWED_ACCOUNT_KINDS),
        "rules": [
            "Phase 1 lock: every broker write is refused (code constant, not configuration)",
            "manual and automated DEMO writes each need their own code constant (both off)",
            "AI output never writes to a broker",
            "only DEMO accounts; REAL, CONTEST and unknown account types are refused",
            "only allowlisted DEMO accounts and symbols; a maximum volume per order",
            "orders need a positive stop loss and a positive volume; a modify keeps the stop",
            "a failed or fallback position size never produces an order",
            "position-read errors are errors, never an empty portfolio",
            "paper simulation never calls the MT5 executor",
        ],
    }


def _positive(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0.0
