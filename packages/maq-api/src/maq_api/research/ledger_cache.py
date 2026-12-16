"""v03.22.0 (performance): a DISPLAY cache of the global trial ledger (``trial_ledger.accounting``, ~20 s on the
production corpus: exact ``statistics`` sums over ~9,000 Sharpe series).

Only pages that SHOW the ledger read it here (protocols, learning, program overview, the confirmatory preflight view,
strategy diagnostics). Every DECISION computes it fresh as before (campaign gates / binding N_sel, the confirmatory
execution authorization, host commands): nothing that binds a gate or authorizes an action reads a cached value.

Policy: a value younger than ``FRESH`` is served as is; an older one is served once more while ONE background thread
recomputes it (stale-while-revalidate, its own database session); without a value the request computes it with its
own session (no second pooled connection). The served ledger carries ``cache`` = {computed_at, age_s, stale}.

AF21-05 (v03.24.1): ``shared`` is the one place where a page computes the ledger. One computation runs at a time in this
process, and its result is reused while every input is unchanged (``campaigns._trial_inputs``): the campaign header and
the research pages no longer compute the same ledger twice when they open together.
"""

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.orm import Session

FRESH: Final = 300.0
_state: dict[str, Any] = {"value": None, "at": 0.0, "computed_at": None, "refreshing": False}
_lock = threading.Lock()
_pass = threading.Lock()  # one full computation at a time
_last: tuple[weakref.ref[Any], tuple[Any, ...], dict[str, Any]] | None = None  # (engine, inputs, ledger)


def compute(session: Session) -> dict[str, Any]:
    from maq_api.research import trial_ledger
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps

    return dict(trial_ledger.accounting(session, _all_returns(session), exps.reruns(session),
                                        exps.stress_scenarios(session), exps.reevaluations(session)))  # fmt: skip


def inputs(session: Session) -> tuple[Any, ...] | None:
    """The state of every ledger input now; a request takes it BEFORE it reads anything it later hands to ``shared``."""
    from maq_api.research import campaigns

    return campaigns._trial_inputs(session) if enabled() else None


def readable(ledger: dict[str, Any]) -> bool:
    """False when an input could not be read: such a ledger is shown once and never kept (a later read may succeed).
    Missing Sharpe ratios are a property of the stored data, not a failed read."""
    return not any("unreadable" in str(reason) for reason in ledger.get("incomplete") or [])


def shared(session: Session, build: Callable[[Session], dict[str, Any]] | None = None,
           read_at: tuple[Any, ...] | None = None) -> dict[str, Any]:  # fmt: skip
    """The full ledger for display, computed once per state of its inputs. ``build`` may reuse what the request already
    read; it is used only while ``read_at`` (the inputs before those reads) is still the present state, otherwise
    everything is read again. Always computed under pytest unless a test forces the cache."""
    global _last
    if not enabled():
        return (build or compute)(session)
    from maq_api.research import campaigns

    engine = session.connection().engine  # the connection first: whoever holds the turn never waits for the pool
    with _pass:
        before = campaigns._trial_inputs(session)
        if _last is not None and _last[0]() is engine and _last[1] == before:
            return dict(_last[2])
        value = (build if build is not None and read_at == before else compute)(session)
        if campaigns._inputs_readable(before) and readable(value) and campaigns._trial_inputs(session) == before:
            _last = (weakref.ref(engine), before, value)
        return dict(value)


def _store(value: dict[str, Any]) -> None:
    with _lock:
        _state.update(
            value=value,
            at=time.monotonic(),
            computed_at=datetime.now(UTC).isoformat(),
            refreshing=False,
        )


def _served() -> dict[str, Any]:
    age = time.monotonic() - float(_state["at"])
    return {**_state["value"], "cache": {"computed_at": _state["computed_at"], "age_s": round(age, 1),
                                         "stale": age > FRESH}}  # fmt: skip


def enabled() -> bool:
    """Off under pytest unless a test turns it on (``force``): tests change the ledger within one test."""
    import sys

    return _state.get("force") is True or "pytest" not in sys.modules


def get(session: Session, *, sessions: Callable[[], Any] | None = None,
        build: Callable[[Session], dict[str, Any]] = shared,
        refresh_build: Callable[[Session], dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    """The ledger for display. ``sessions``: a context-manager factory for the background refresh (absent = refresh
    synchronously with the request's session). ``build`` runs with the request's session (it may reuse what the
    request already read); the background refresh uses ``refresh_build`` (default: ``build``)."""
    refresh_build = refresh_build or build
    if not enabled():
        return {**build(session), "cache": None}
    with _lock:
        value, age, refreshing = (
            _state["value"],
            time.monotonic() - float(_state["at"]),
            _state["refreshing"],
        )
        start_refresh = (
            value is not None and age > FRESH and not refreshing and sessions is not None
        )
        if start_refresh:
            _state["refreshing"] = True
    if value is not None and age <= FRESH:
        return _served()
    if start_refresh:

        def refresh() -> None:
            try:
                with sessions() as own:  # type: ignore[misc]
                    _store(refresh_build(own))
            except Exception:
                with _lock:
                    _state["refreshing"] = False

        served = _served()  # the value as it was, whatever the refresh does meanwhile
        threading.Thread(target=refresh, name="ledger-cache-refresh", daemon=True).start()
        return served
    if value is not None and refreshing:
        return _served()
    _store(build(session))
    return _served()


def clear(*, force: bool | None = None) -> None:
    """Tests (and nothing else) start from an empty cache; ``force`` turns the cache on under pytest."""
    global _last
    with _lock:
        _state.update(value=None, at=0.0, computed_at=None, refreshing=False, force=force)
        _last = None
