"""Lightweight connection-pool observability (AQ #16 incident 2026-11-30 17:00).

Counts checkouts, nested checkouts (one owner taking a second pooled connection while it still
holds one: the pattern that starved the pool), acquisition waits and timeouts, and lists who holds
connections now. The owner of a checkout is the HTTP request (``request_id_var``) when there is
one, else the thread. Nothing here changes how connections are handed out; the cost is a lock and a
dict update per checkout.
"""

from __future__ import annotations

import asyncio
import threading
import time
import traceback
from collections import Counter, deque
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool
from sqlalchemy.util import queue as sqla_queue

SLOW_WAIT_S = 1.0
LONG_HOLD_S = 2.0
MAX_SAMPLES = 20


def _owner() -> tuple[str, str]:
    from maq_api.logging_setup import request_id_var, request_path_var

    request_id = request_id_var.get()
    if request_id:
        return f"request:{request_id}", request_path_var.get() or "request"
    thread = threading.current_thread()
    return f"thread:{thread.ident}", f"thread:{thread.name}"


def _in_request() -> bool:
    from maq_api.logging_setup import request_id_var

    return request_id_var.get() is not None


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _app_stack() -> list[str]:
    frames = [f for f in traceback.extract_stack()[:-3] if "maq_api" in f.filename]
    return [f"{f.filename.rsplit('maq_api/', 1)[-1]}:{f.lineno} {f.name}" for f in frames[-6:]]


class PoolMonitor:
    def __init__(self, engine: Engine, *, request_wait_s: float = 2.0) -> None:
        self.engine = engine
        # A request thread waits at most this long for a connection, then the request gets a clean
        # 503: waiting threads never hold the worker pool long enough to starve the requests that
        # already have a connection and only need a thread to finish (AQ #16).
        self.request_wait_s = request_wait_s
        self._lock = threading.Lock()
        self.checkouts = self.nested = self.timeouts = self.slow_waits = 0
        self.wait_count, self.wait_total, self.wait_max = 0, 0.0, 0.0
        self._out: dict[int, tuple[str, str, float]] = {}  # record id -> (owner, label, since)
        self.nested_by_label: Counter[str] = Counter()
        # A checkout on the event-loop thread blocks the whole loop while it waits for the pool:
        # nothing else (responses, other tasks, session exits) runs until it gets a connection.
        self.loop_checkouts = 0
        self.loop_refusals = 0  # loop-thread acquisitions refused at once (pool exhausted)
        self.request_refusals = 0  # request-thread acquisitions refused after request_wait_s
        self.long_holds: Counter[str] = Counter()  # connections held >= LONG_HOLD_S, by holder
        self.longest_hold: dict[str, float] = {}
        self.loop_by_site: Counter[str] = Counter()
        self.samples: deque[dict[str, Any]] = deque(maxlen=MAX_SAMPLES)
        event.listen(engine, "checkout", self._checkout)
        event.listen(engine, "checkin", self._checkin)
        self.attach()

    def attach(self) -> None:
        """Time every acquisition of the engine's current pool (call again after ``dispose``)."""
        pool = self.engine.pool
        if getattr(pool, "_maq_timed", False):
            return
        original = pool._do_get

        def timed() -> Any:
            started = time.perf_counter()
            try:
                if isinstance(pool, QueuePool) and _on_event_loop():
                    return self._acquire_without_waiting(pool)
                if isinstance(pool, QueuePool) and _in_request():
                    return self._acquire_without_waiting(pool, wait_s=self.request_wait_s)
                return original()
            except PoolTimeout:
                with self._lock:
                    self.timeouts += 1
                raise
            finally:
                waited = time.perf_counter() - started
                with self._lock:
                    self.wait_count += 1
                    self.wait_total += waited
                    self.wait_max = max(self.wait_max, waited)
                    self.slow_waits += int(waited >= SLOW_WAIT_S)

        pool._do_get = timed  # type: ignore[method-assign]
        pool._maq_timed = True  # type: ignore[attr-defined]

    def _acquire_without_waiting(self, pool: QueuePool, wait_s: float = 0.0) -> Any:
        """Same steps as SQLAlchemy 2.1 ``QueuePool._do_get`` (an idle connection, else a new one
        within the overflow), then at most ``wait_s`` for a returned one: the event loop never
        waits (``wait_s`` 0), a request thread only briefly (AQ #16)."""
        try:
            return pool._pool.get(False)
        except sqla_queue.Empty:
            pass
        if pool._inc_overflow():
            try:
                return pool._create_connection()
            except BaseException:
                pool._dec_overflow()
                raise
        if wait_s > 0:
            try:
                return pool._pool.get(True, wait_s)
            except sqla_queue.Empty:
                pass
        with self._lock:
            if wait_s > 0:
                self.request_refusals += 1
            else:
                self.loop_refusals += 1
        raise PoolTimeout(f"QueuePool exhausted (waited {wait_s:g} s)", code="3o7r")

    def _checkout(self, _dbapi: Any, record: Any, _proxy: Any) -> None:
        owner, label = _owner()
        with self._lock:
            self.checkouts += 1
            held = [v for v in self._out.values() if v[0] == owner]
            if held:
                self.nested += 1
                self.nested_by_label[label] += 1
                self.samples.append({"label": label, "held": len(held), "stack": _app_stack()})
            self._out[id(record)] = (owner, label, time.monotonic())
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        site = " <- ".join(reversed(_app_stack()[-3:])) or "unknown"
        with self._lock:
            self.loop_checkouts += 1
            self.loop_by_site[site] += 1

    def _checkin(self, _dbapi: Any, record: Any) -> None:
        with self._lock:
            entry = self._out.pop(id(record), None)
            if entry is not None:
                held = time.monotonic() - entry[2]
                if held >= LONG_HOLD_S:
                    self.long_holds[entry[1]] += 1
                    self.longest_hold[entry[1]] = round(
                        max(held, self.longest_hold.get(entry[1], 0.0)), 2
                    )

    def snapshot(self) -> dict[str, Any]:
        pool = self.engine.pool
        now = time.monotonic()
        with self._lock:
            held = sorted(((label, now - since) for _, label, since in self._out.values()),
                          key=lambda x: -x[1])  # fmt: skip
            out = {
                "pool": type(pool).__name__,
                "size": getattr(pool, "size", lambda: None)(),
                "checked_out": getattr(pool, "checkedout", lambda: None)(),
                "overflow": getattr(pool, "overflow", lambda: None)(),
                "timeout_s": getattr(pool, "_timeout", None),
                "checkouts": self.checkouts,
                "nested_checkouts": self.nested,
                "nested_by_path": dict(self.nested_by_label.most_common(20)),
                "acquisition_timeouts": self.timeouts,
                "waits": self.wait_count,
                "wait_avg_ms": round(1000 * self.wait_total / self.wait_count, 2) if self.wait_count else None,
                "wait_max_ms": round(1000 * self.wait_max, 2),
                "slow_waits": self.slow_waits,
                "held_now": [{"by": label, "seconds": round(s, 2)} for label, s in held[:20]],
                "longest_held_s": round(held[0][1], 2) if held else 0.0,
                "nested_samples": list(self.samples)[-5:],
                "event_loop_checkouts": self.loop_checkouts,
                "event_loop_refusals": self.loop_refusals,
                "request_refusals": self.request_refusals,
                "request_wait_s": self.request_wait_s,
                "long_holds": {k: {"count": n, "longest_s": self.longest_hold.get(k)}
                               for k, n in self.long_holds.most_common(15)},
                "event_loop_sites": dict(self.loop_by_site.most_common(15)),
            }  # fmt: skip
        return out
