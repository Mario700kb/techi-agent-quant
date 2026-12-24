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

AQ #38 (2026-12-21, B14-B16): the same cache keeps the other heavy dashboard reads (``View``: the research record, the
Strategy Manager list, a campaign's view, the router view and the EA version list). They are DISPLAY values only: no
gate, decision, engine, assignment or start reads a ``View``. A view is computed in ONE snapshot of the database
(REPEATABLE READ) together with the ``marks`` of every table it read (row count and the sum of the row versions' xmin,
which every insert, update and delete changes). A request whose marks equal the kept ones gets the kept value; when an
input changed the kept value is served marked ``stale`` (at most ``STALE_LIMIT_S`` old) and ONE background refresh
computes it again. At most ``HEAVY_SLOTS`` heavy computations run in the process; a request waits for its turn without
holding a pooled connection and is refused with 503 ``display_busy`` after ``HEAVY_WAIT_S``.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import event, text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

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


#: per database engine: evidence id -> (its number of trades, whether the ledger accepts the record). Records and trades
#: are append-only, so an unchanged number of trades is an unchanged answer: only a new record is read
_accepted: weakref.WeakKeyDictionary[Any, dict[str, tuple[int, bool]]] = weakref.WeakKeyDictionary()


def counts(session: Session) -> dict[str, Any]:
    """``trial_ledger.counts`` over the records ``_all_returns`` accepts, reading the trades of new records only."""
    from sqlalchemy import func, select

    from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade
    from maq_api.research import diagnostics, trial_ledger
    from maq_api.routes.research_learning import _EVIDENCE, _Reads
    from maq_api.services import research_experiments as exps

    known = _accepted.setdefault(session.get_bind().engine, {})
    trades = {k: int(n) for k, n in session.execute(
        select(ResearchEvidenceTrade.evidence_id, func.count()).group_by(ResearchEvidenceTrade.evidence_id))}  # fmt: skip
    accepted = set()
    for row in session.execute(select(*_EVIDENCE).where(ResearchEvidence.data_authorization != "synthetic")).all():
        key, n = str(row.evidence_id), trades.get(row.evidence_id, 0)
        found = known.get(key)
        if found is None or found[0] != n:
            try:
                _Reads(session).returns(row)
                found = (n, True)
            except diagnostics.DiagnosticsError:
                found = (n, False)
            known[key] = found
        if found[1]:
            accepted.add(key)
    return trial_ledger.counts(session, accepted, exps.reruns(session), exps.stress_scenarios(session),
                               exps.reevaluations(session))  # fmt: skip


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
    _accepted.clear()
    for view in list(_VIEWS):
        view.clear()
    with _recent_lock:
        _recent.clear()


# --------------------------------------------------------------------------------------- display views (AQ #38)
#: heavy display computations at the same time in this process (the API also runs the engines and the scheduler)
HEAVY_SLOTS: Final = 2
#: how long a request waits for a heavy slot, then 503 ``display_busy`` (it holds no pooled connection meanwhile)
HEAVY_WAIT_S: Final = 20.0
#: how long a request waits for the computation of the same view that is already running
VIEW_WAIT_S: Final = 120.0
#: a kept value whose inputs changed is served (marked stale, while one refresh runs) only while it is this young
STALE_LIMIT_S: Final = 900.0
#: requests that check the same tables within this many seconds share one reading of their marks (a burst of page
#: opens would otherwise scan the same tables once per request, each holding a pooled connection meanwhile)
MARKS_SHARED_S: Final = 1.0
_heavy = threading.BoundedSemaphore(HEAVY_SLOTS)
#: a LONG view (tens of seconds in production: the research record, a campaign's view) takes one of the heavy slots
#: only through this single one, so a short view (the version lists, the router) always finds a free slot
_long = threading.BoundedSemaphore(1)
_seen = threading.local()  # the tables the current thread's computation reads
_listening: weakref.WeakSet[Any] = weakref.WeakSet()
_pattern: list[re.Pattern[str]] = []
_VIEWS: weakref.WeakSet[View] = weakref.WeakSet()
_recent: dict[tuple[int, frozenset[str]], tuple[float, tuple[str, ...] | None]] = {}
_writes = [0]  # successful operator writes through the API (``note_write``)


def note_write() -> None:
    """A write request of the API succeeded: a ``fresh_after_write`` view whose inputs changed since it was computed is
    computed for the next request instead of being served stale (the operator sees the result of their own action)."""
    _writes[0] += 1
_recent_lock = threading.Lock()


class DisplayBusy(RuntimeError):
    """No heavy slot (or the same view's running computation did not end) in time: nothing was computed."""

    retry_after: Final = 5


@contextmanager
def heavy_turn(wait: float = HEAVY_WAIT_S) -> Iterator[None]:
    """One of the ``HEAVY_SLOTS`` for a heavy display computation, or ``DisplayBusy`` after ``wait`` seconds."""
    if not _heavy.acquire(timeout=wait):
        raise DisplayBusy("every heavy display slot is taken")
    try:
        yield
    finally:
        _heavy.release()


def _tables() -> re.Pattern[str]:
    if not _pattern:
        from maq_api.db.models import Base

        names = sorted(Base.metadata.tables, key=len, reverse=True)
        _pattern.append(re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b"))
    return _pattern[0]


#: key-value tables whose single-row reads are tracked per row ("table#key"): their other rows change often (the
#: activation tick rewrites one setting every minute) and must not make every view that reads one setting stale
_KEYED: Final = {"dashboard_settings": "key"}
#: exactly one row by its key and nothing else (the statement SQLAlchemy sends for ``session.get``)
_ONE_ROW = re.compile(r"\bFROM (dashboard_settings)\s+WHERE \1\.key = %\((\w+)\)s(?:::VARCHAR)?\s*$")


def _on_statement(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
    seen = getattr(_seen, "tables", None)
    if seen is None:
        return
    found = set(_tables().findall(statement))
    one = _ONE_ROW.search(statement)
    if one is not None and found == {one.group(1)} and statement.count("FROM") == 1 and isinstance(parameters, dict):
        value = parameters.get(one.group(2))
        if isinstance(value, str):
            found.discard(one.group(1))
            found.add(f"{one.group(1)}#{value}")
    seen.update(found)


def _listen(engine: Any) -> None:
    if engine not in _listening:
        event.listen(engine, "before_cursor_execute", _on_statement)
        _listening.add(engine)


def marks(session: Session, tables: frozenset[str]) -> tuple[str, ...] | None:
    """Per table, in name order: its row count and the sum of its rows' xmin (an insert adds a row, an update gives the
    row a new xmin, a delete removes one). PostgreSQL only: elsewhere None (a view is then never kept)."""
    from maq_api.db.models import Base

    known = sorted(t for t in tables if t.partition("#")[0] in Base.metadata.tables)
    if not known or session.connection().dialect.name != "postgresql":
        return None
    parts, params = [], {}
    for n, item in enumerate(known):
        table, _, row = item.partition("#")
        where = f' WHERE "{_KEYED[table]}" = :k{n}' if row and table in _KEYED else ""
        if where:
            params[f"k{n}"] = row
        # the names come from the ORM metadata only (never from a request); a row key is a bound parameter
        parts.append(f"(SELECT count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) FROM \"{table}\"{where})")  # noqa: S608
    return tuple(str(v) for v in session.execute(text(f"SELECT {', '.join(parts)}"), params).one())


def recent_marks(session: Session, tables: frozenset[str]) -> tuple[str, ...] | None:
    """``marks`` for a cache check: a reading at most ``MARKS_SHARED_S`` old is shared; the value kept with a
    computation always uses its own snapshot's ``marks``."""
    key = (id(session.connection().engine), tables)
    with _recent_lock:
        found = _recent.get(key)
    if found is not None and time.monotonic() - found[0] <= MARKS_SHARED_S:
        return found[1]
    value = marks(session, tables)
    with _recent_lock:
        if len(_recent) > 64:
            _recent.clear()
        _recent[key] = (time.monotonic(), value)
    return value


@dataclass(frozen=True)
class _Entry:
    engine: weakref.ref[Any]
    tables: frozenset[str]
    marks: tuple[str, ...]
    value: dict[str, Any]
    at: float  # time.monotonic() of the computation
    writes: int  # ``_writes`` when the computation started


class View:
    """One display value per ``key`` (at most ``entries`` keys, the least recently used is dropped); ``long``: see
    ``_long``. ``get`` answers
    ``(value, how)``: how = ``hit`` (inputs unchanged), ``stale`` (inputs changed; a refresh runs), ``miss`` (computed
    for this request) or ``off`` (no cache: pytest, or a database without marks). The value is a shallow copy."""

    def __init__(self, name: str, *, entries: int = 1, long: bool = False, fresh_after_write: bool = True,
                 guard: Any = None) -> None:  # fmt: skip
        """``guard``: a lock the computation must hold (taken before its database connection, so a waiter holds none)."""
        self.name, self.entries, self.long = name, entries, long
        self.fresh_after_write, self.guard = fresh_after_write, guard
        self._compute = threading.Lock()  # one computation of this view at a time
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._refreshing: set[Hashable] = set()
        self._guard = threading.Lock()  # _entries / _refreshing
        _VIEWS.add(self)

    def clear(self) -> None:
        with self._guard:
            self._entries.clear()
            self._refreshing.clear()

    def _kept(self, key: Hashable, engine: Any) -> _Entry | None:
        with self._guard:
            entry = self._entries.get(key)
            if entry is not None and entry.engine() is not engine:
                return None
            return entry

    def _store(self, key: Hashable, session: Session, build: Callable[[Session], dict[str, Any]],
               accept: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:  # fmt: skip
        """Compute in ONE new snapshot and keep the value with that snapshot's marks of every table it read (only when
        ``accept`` agrees that the value belongs to ``key``)."""
        session.commit()  # whatever the request read before belongs to another snapshot
        with self.guard or nullcontext():
            return self._compute_and_keep(key, session, build, accept)

    def _compute_and_keep(self, key: Hashable, session: Session, build: Callable[[Session], dict[str, Any]],
                          accept: Callable[[dict[str, Any]], bool] | None) -> dict[str, Any]:  # fmt: skip
        writes = _writes[0]
        connection = session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        _listen(connection.engine)
        transaction = session.get_transaction()
        _seen.tables = set()
        try:
            value = build(session)
            tables = frozenset(_seen.tables)
        finally:
            _seen.tables = None
        found = marks(session, tables) if session.get_transaction() is transaction else None
        if accept is not None and not accept(value):  # the key's live inputs moved while this request waited
            found = None
        if found is not None:  # a build that ended its transaction is never kept (its reads span snapshots)
            with self._guard:
                self._entries[key] = _Entry(weakref.ref(connection.engine), tables, found, value, time.monotonic(),
                                            writes)  # fmt: skip
                self._entries.move_to_end(key)
                while len(self._entries) > self.entries:
                    self._entries.popitem(last=False)
        return value

    def get(self, session: Session, build: Callable[[Session], dict[str, Any]], key: Hashable = (),
            sessions: Callable[[], Any] | None = None,
            accept: Callable[[dict[str, Any]], bool] | None = None) -> tuple[dict[str, Any], str]:  # fmt: skip
        """The value for ``key``. ``build`` computes it with a session (read only); ``sessions`` (a context-manager
        factory) lets a stale value be refreshed in the background; without it a changed input is computed now.
        ``accept(value)``: whether a computed value still belongs to ``key`` (else it is answered, never kept)."""
        connection = session.connection() if enabled() else None
        if connection is None or connection.dialect.name != "postgresql":  # no marks: computed every time, never kept
            session.commit()  # wait for the guard without holding a pooled connection
            with self.guard or nullcontext():
                return build(session), "off"
        engine = connection.engine
        entry = self._kept(key, engine)
        if entry is not None:
            now = recent_marks(session, entry.tables)
            if now is not None and now == entry.marks:
                return dict(entry.value), "hit"
            after_write = self.fresh_after_write and entry.writes < _writes[0]
            if now is not None and sessions is not None and not after_write and \
                    time.monotonic() - entry.at <= STALE_LIMIT_S:  # fmt: skip
                self._refresh(key, build, sessions, accept)
                return dict(entry.value), "stale"
        session.commit()  # wait for a turn without holding a pooled connection
        if not self._compute.acquire(timeout=VIEW_WAIT_S):
            raise DisplayBusy(f"the {self.name} view is still being computed")
        try:
            entry = self._kept(key, session.connection().engine)  # another request may have computed it meanwhile
            if entry is not None and marks(session, entry.tables) == entry.marks:
                return dict(entry.value), "hit"
            session.commit()
            with self._slot(VIEW_WAIT_S), heavy_turn():
                return dict(self._store(key, session, build, accept)), "miss"
        finally:
            self._compute.release()

    @contextmanager
    def _slot(self, wait: float) -> Iterator[None]:
        """A long view's single slot (``_long``); nothing for a short view. ``wait`` 0: never wait."""
        if not self.long:
            yield
            return
        if not (_long.acquire(timeout=wait) if wait > 0 else _long.acquire(blocking=False)):
            raise DisplayBusy(f"another long display view is being computed ({self.name} waits)")
        try:
            yield
        finally:
            _long.release()

    def _refresh(self, key: Hashable, build: Callable[[Session], dict[str, Any]], sessions: Callable[[], Any],
                 accept: Callable[[dict[str, Any]], bool] | None = None) -> None:  # fmt: skip
        with self._guard:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def run() -> None:
            try:
                # never queue behind requests: a busy process skips this refresh (the next request asks again)
                if self._compute.acquire(blocking=False):
                    try:
                        with self._slot(0), heavy_turn(wait=0.0), sessions() as own:
                            self._store(key, own, build, accept)
                    finally:
                        self._compute.release()
            except DisplayBusy:  # every slot is taken: skipped, the next request asks again
                pass
            except Exception:  # a display refresh never fails anything else; the next request computes again
                log.warning("display view refresh failed", extra={"view": self.name}, exc_info=True)
            finally:
                with self._guard:
                    self._refreshing.discard(key)

        threading.Thread(target=run, name=f"display-view-{self.name}", daemon=True).start()
