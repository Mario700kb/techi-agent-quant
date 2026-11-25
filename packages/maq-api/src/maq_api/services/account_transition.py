"""The MT5 account transition state (v03.4.8, F-01/F-03): one per api process.

Every code path that logs the MT5 terminal in (the activation route and ``Mt5Reconciler``) goes
through :class:`AccountTransitions`. Starting a transition is atomic: while one is in progress any
other is refused (``TransitionBusy``), so the reconciler can never send the old account's login
while an activation runs, and a second activation is answered with a clear 409.

States::

    idle ──begin──> activating | reconciling ──> verifying ──> idle            (verified)
                                        │            └──────> rolling_back ──> idle (restored)
                                        │                               └────> degraded
                                        └── an exception / no finish within the timeout ──> degraded
    degraded ──begin (activation or reconcile)──> ...   degraded ──recover──> idle

* ``degraded``: the terminal's account could not be verified as the active DEMO account (a
  failed switch whose rollback failed, an interrupted or timed-out switch, a failed reconcile).
  The market monitor holds its data, so analysis (Fusion), the risk decision and PAPER decisions
  see no live market data; the gateway refuses data on its own side as well. It ends only through
  a verified login (activation or reconcile) or :meth:`AccountTransitions.recover` once the
  terminal is verified again.
* The state lives in memory on purpose (no schema change). After a restart it starts ``idle`` and
  the monitor's identity check holds the data until the reconciler has the terminal on the
  database's active DEMO row (``AppContext.account_hold``): the database row is the truth.
* ``api serve`` runs one worker (``--workers`` must be 1), so one lock covers every login.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from types import TracebackType
from typing import Any

#: One gateway login (``GatewayAdmin.login``); a first MT5 login under Wine took ~42 s.
LOGIN_TIMEOUT_SECONDS = 180.0


class TransitionState(StrEnum):
    IDLE = "idle"
    ACTIVATING = "activating"  # the operator's activation: the target's login runs
    RECONCILING = "reconciling"  # the reconciler logs the active row in again
    VERIFYING = "verifying"  # the result is read back from the gateway
    ROLLING_BACK = "rolling_back"  # a failed switch: the previous active DEMO row is restored
    DEGRADED = "degraded"  # could not be verified or restored: data held, fail closed


IN_PROGRESS = frozenset({TransitionState.ACTIVATING, TransitionState.RECONCILING,
                         TransitionState.VERIFYING, TransitionState.ROLLING_BACK})  # fmt: skip
#: A login (180 s) plus a rollback login (180 s) plus the reads; then the op counts as lost.
TRANSITION_TIMEOUT_SECONDS = 2 * LOGIN_TIMEOUT_SECONDS + 60


class TransitionBusy(Exception):
    """Another account transition is in progress (or the state moved since the caller looked)."""

    def __init__(self, state: str, operation: str | None) -> None:
        self.state, self.operation = state, operation
        super().__init__(f"an MT5 account switch is already in progress ({state})")


@dataclass
class _Op:
    id: int
    kind: str  # activation | reconcile
    account_id: str | None
    label: str | None
    started: float
    started_at: datetime
    prior: tuple[TransitionState, str | None]


class Ticket:
    """The right to drive one transition. Use as a context manager: leaving it unfinished (an
    exception, a bug) ends the transition ``degraded``, never stuck in progress."""

    def __init__(self, owner: AccountTransitions, op_id: int) -> None:
        self._owner, self.op_id, self.done = owner, op_id, False
        self.prior: TransitionState | None = None

    def advance(self, state: TransitionState) -> bool:
        return self._owner._advance(self.op_id, state)

    def finish(self, ok: bool, detail: str | None = None) -> TransitionState | None:
        """End it ``idle`` (``ok``) or ``degraded``; the state before the op began, or None when
        this ticket was no longer current (timed out and taken over)."""
        self.done = True
        self.prior = self._owner._finish(self.op_id, ok, detail)
        return self.prior

    def abandon(self) -> None:
        """Nothing was changed (e.g. the gateway was busy): back to the state before the op."""
        self.done = True
        self._owner._abandon(self.op_id)

    def __enter__(self) -> Ticket:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 trace: TracebackType | None) -> None:  # fmt: skip
        if not self.done:
            self.finish(False, "the account switch was interrupted")


class AccountTransitions:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 timeout: float = TRANSITION_TIMEOUT_SECONDS) -> None:  # fmt: skip
        self._clock, self._timeout = clock, timeout
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._state = TransitionState.IDLE
        self._detail: str | None = None
        self._since = datetime.now(UTC)
        self._op: _Op | None = None
        self._generation = 0
        self._last: dict[str, Any] | None = None

    # ------------------------------------------------------------------ reading
    @property
    def state(self) -> TransitionState:
        with self._lock:
            self._expire()
            return self._state

    @property
    def generation(self) -> int:
        """Moves whenever a transition ends (or the state recovers): a caller that read the
        gateway and the database under one generation may act only if it is still current."""
        with self._lock:
            self._expire()
            return self._generation

    def in_progress(self) -> bool:
        return self.state in IN_PROGRESS

    def hold_reason(self) -> str | None:
        """Why market data must not be used now (None: no transition holds it)."""
        with self._lock:
            self._expire()
            if self._state in IN_PROGRESS:
                return f"an MT5 account switch is in progress ({self._state.value})"
            if self._state is TransitionState.DEGRADED:
                return f"the MT5 account state is degraded: {self._detail or 'not verified'}"
            return None

    def view(self) -> dict[str, Any]:
        with self._lock:
            self._expire()
            op = self._op
            return {
                "state": self._state.value,
                "since": self._since.isoformat(),
                "detail": self._detail,
                "operation": op.kind if op else None,
                "account_label": op.label if op else None,
                "started_at": op.started_at.isoformat() if op else None,
                "last": dict(self._last) if self._last else None,
            }

    # ------------------------------------------------------------------ changing
    def begin(self, kind: str, account_id: str | None, label: str | None, *,
              generation: int | None = None) -> Ticket:  # fmt: skip
        """Start an activation or a reconcile; refuses while another one is in progress, and
        (with ``generation``) when any transition ended since the caller looked."""
        with self._lock:
            self._expire()
            if self._state in IN_PROGRESS:
                raise TransitionBusy(self._state.value, self._op.kind if self._op else None)
            if generation is not None and generation != self._generation:
                raise TransitionBusy(self._state.value, None)
            op = _Op(next(self._ids), kind, account_id, label, self._clock(), datetime.now(UTC),
                     (self._state, self._detail))  # fmt: skip
            self._op = op
            self._set(TransitionState.ACTIVATING if kind == "activation"
                      else TransitionState.RECONCILING, None)  # fmt: skip
            return Ticket(self, op.id)

    def recover(self) -> bool:
        """``degraded`` -> ``idle`` once the terminal is verified again (the reconciler)."""
        with self._lock:
            self._expire()
            if self._state is not TransitionState.DEGRADED:
                return False
            self._set(TransitionState.IDLE, None)
            self._generation += 1
            return True

    def degrade(self, detail: str) -> bool:
        """Mark ``degraded`` outside a transition (e.g. the active row cannot be logged in at
        all); True when the state changed into it."""
        with self._lock:
            self._expire()
            if self._state in IN_PROGRESS:
                return False
            entered = self._state is not TransitionState.DEGRADED
            if entered or self._detail != detail:
                self._set(TransitionState.DEGRADED, detail)
                self._generation += 1
            return entered

    # ------------------------------------------------------------------ internals
    def _set(self, state: TransitionState, detail: str | None) -> None:
        self._state, self._detail, self._since = state, detail, datetime.now(UTC)

    def _current(self, op_id: int) -> _Op | None:
        return self._op if self._op is not None and self._op.id == op_id else None

    def _advance(self, op_id: int, state: TransitionState) -> bool:
        with self._lock:
            self._expire()
            if self._current(op_id) is None or state not in IN_PROGRESS:
                return False
            self._set(state, None)
            return True

    def _finish(self, op_id: int, ok: bool, detail: str | None) -> TransitionState | None:
        with self._lock:
            self._expire()
            op = self._current(op_id)
            if op is None:
                return None
            self._set(TransitionState.IDLE if ok else TransitionState.DEGRADED,
                      None if ok else (detail or "the account switch failed"))  # fmt: skip
            self._last = {"operation": op.kind, "account_label": op.label,
                          "result": "verified" if ok else "degraded",
                          "finished_at": self._since.isoformat()}  # fmt: skip
            self._op = None
            self._generation += 1
            return op.prior[0]

    def _abandon(self, op_id: int) -> None:
        with self._lock:
            op = self._current(op_id)
            if op is not None:
                self._set(*op.prior)
                self._op = None
                self._generation += 1

    def _expire(self) -> None:
        """An op that did not finish in time is lost (a hung call): fail closed, never stuck."""
        op = self._op
        if op is not None and self._clock() - op.started > self._timeout:
            self._set(TransitionState.DEGRADED,
                      f"the account switch did not finish within {int(self._timeout)}s")  # fmt: skip
            self._last = {"operation": op.kind, "account_label": op.label, "result": "timed_out",
                          "finished_at": self._since.isoformat()}  # fmt: skip
            self._op = None
            self._generation += 1
