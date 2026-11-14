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
"""

from __future__ import annotations

import logging
import math
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

log = logging.getLogger("maq.safety")

PHASE: Final = "phase-1"
#: Phase 1 lock. A code constant on purpose: configuration cannot change it.
BROKER_WRITES_LOCKED: Final = True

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


class RefusalCode(StrEnum):
    PHASE_LOCK = "phase_lock"
    ACCOUNT_REAL = "account_real"
    ACCOUNT_CONTEST = "account_contest"
    ACCOUNT_UNKNOWN = "account_unknown"
    MISSING_STOP_LOSS = "missing_stop_loss"
    INVALID_VOLUME = "invalid_volume"
    MISSING_SYMBOL = "missing_symbol"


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


def evaluate_write(request: WriteRequest) -> Authorization:
    """Decide on a write; pure apart from reading the phase lock."""
    if request.venue is Venue.PAPER:
        return Authorization(request, allowed=True)

    refusals: list[Refusal] = []
    if BROKER_WRITES_LOCKED:
        refusals.append(
            Refusal(
                RefusalCode.PHASE_LOCK,
                f"{PHASE} is monitoring/paper-only; broker writes are disabled in code",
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

    if request.action is WriteAction.SUBMIT:
        if not request.symbol:
            refusals.append(Refusal(RefusalCode.MISSING_SYMBOL, "no symbol"))
        if not _positive(request.stop_loss):
            refusals.append(
                Refusal(RefusalCode.MISSING_STOP_LOSS, "an order needs a positive stop loss")
            )
        if not _positive(request.volume):
            refusals.append(Refusal(RefusalCode.INVALID_VOLUME, "volume must be positive"))

    return Authorization(request, allowed=not refusals, refusals=tuple(refusals))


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

    Entry points use it to force dry runs up front; the write sites still call
    :func:`require_broker_write`, so this is defence in depth, not the boundary.
    """
    return not BROKER_WRITES_LOCKED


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
        "allowed_account_kinds": sorted(_ALLOWED_ACCOUNT_KINDS),
        "rules": [
            "Phase 1 lock: every broker write is refused (code constant, not configuration)",
            "only DEMO accounts; REAL, CONTEST and unknown account types are refused",
            "orders need a positive stop loss and a positive volume",
            "a failed or fallback position size never produces an order",
            "position-read errors are errors, never an empty portfolio",
            "paper simulation never calls the MT5 executor",
        ],
    }


def _positive(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0.0
