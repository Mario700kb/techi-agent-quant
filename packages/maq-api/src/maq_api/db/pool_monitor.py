"""Lightweight connection-pool observability (AQ #16 incident 2026-11-30 17:00).

Counts checkouts, nested checkouts (one owner taking a second pooled connection while it still
holds one: the pattern that starved the pool), acquisition waits and timeouts, and lists who holds
connections now. The owner of a checkout is the HTTP request (``request_id_var``) when there is
one, else the thread. Nothing here changes how connections are handed out; the cost is a lock and a
dict update per checkout.
"""

from __future__ import annotations

import threading
import time
import traceback
from collections import Counter, deque
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.exc import TimeoutError as PoolTimeout

SLOW_WAIT_S = 1.0
MAX_SAMPLES = 20


def _owner() -> tuple[str, str]:
    from maq_api.logging_setup import request_id_var, request_path_var

    request_id = request_id_var.get()
    if request_id:
        return f"request:{request_id}", request_path_var.get() or "request"
    thread = threading.current_thread()
    return f"thread:{thread.ident}", f"thread:{thread.name}"


def _app_stack() -> list[str]:
    frames = [f for f in traceback.extract_stack()[:-3] if "maq_api" in f.filename]
    return [f"{f.filename.rsplit('maq_api/', 1)[-1]}:{f.lineno} {f.name}" for f in frames[-6:]]


class PoolMonitor:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._lock = threading.Lock()
        self.checkouts = self.nested = self.timeouts = self.slow_waits = 0
        self.wait_count, self.wait_total, self.wait_max = 0, 0.0, 0.0
        self._out: dict[int, tuple[str, str, float]] = {}  # record id -> (owner, label, since)
        self.nested_by_label: Counter[str] = Counter()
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

    def _checkin(self, _dbapi: Any, record: Any) -> None:
        with self._lock:
            self._out.pop(id(record), None)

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
            }  # fmt: skip
        return out
