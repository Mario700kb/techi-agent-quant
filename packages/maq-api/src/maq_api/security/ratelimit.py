"""In-process brute-force limits (CLOUD_SECURITY §2.3; ADR-0015 §1; T-AUTH-20).

* Per client IP (the TCP peer, or the trusted proxy's ``X-Forwarded-For``): 10 attempts per
  minute and 50 per hour on the login and TOTP endpoints, then 429 with ``Retry-After``.
* Global: more than 100 failures in an hour → every further failure is delayed by 1 s and a
  CRITICAL event is raised (once per hour).

Valid only because the api runs one worker (``serve`` refuses ``--workers > 1``).
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

PER_MINUTE = 10
PER_HOUR = 50
GLOBAL_FAILURES_PER_HOUR = 100
MAX_TRACKED_IPS = 10_000


class RateLimiter:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 per_minute: int = PER_MINUTE, per_hour: int = PER_HOUR,
                 global_failures: int = GLOBAL_FAILURES_PER_HOUR) -> None:  # fmt: skip
        self._clock = clock
        self._per_minute, self._per_hour = per_minute, per_hour
        self._global_limit = global_failures
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._failures: deque[float] = deque()
        self._alerted_at: float | None = None
        self._lock = threading.Lock()

    def check(self, ip: str) -> int | None:
        """Record an attempt from ``ip``; return Retry-After seconds when it is over a limit."""
        now = self._clock()
        with self._lock:
            window = self._attempts[ip]
            while window and now - window[0] >= 3600:
                window.popleft()
            last_minute = sum(1 for t in window if now - t < 60)
            if last_minute >= self._per_minute:
                oldest = next(t for t in window if now - t < 60)
                return max(1, int(60 - (now - oldest)) + 1)
            if len(window) >= self._per_hour:
                return max(1, int(3600 - (now - window[0])) + 1)
            window.append(now)
            if len(self._attempts) > MAX_TRACKED_IPS:
                self._prune(now)
            return None

    def _prune(self, now: float) -> None:
        """Bound memory under a distributed attack: drop windows older than an hour, then the
        least recently used IPs. Forgetting an IP can only *relax* its limit, never block a
        legitimate user; the per-user lockout and the global failure delay still apply."""
        for key in [k for k, v in self._attempts.items() if not v or now - v[-1] >= 3600]:
            del self._attempts[key]
        excess = len(self._attempts) - MAX_TRACKED_IPS // 2
        if excess > 0:
            oldest = sorted(self._attempts, key=lambda k: self._attempts[k][-1])[:excess]
            for key in oldest:
                del self._attempts[key]

    def failure(self) -> tuple[float, bool]:
        """Record a failure. Returns (delay seconds, raise a CRITICAL alert now)."""
        now = self._clock()
        with self._lock:
            self._failures.append(now)
            while self._failures and now - self._failures[0] >= 3600:
                self._failures.popleft()
            if len(self._failures) <= self._global_limit:
                return 0.0, False
            alert = self._alerted_at is None or now - self._alerted_at >= 3600
            if alert:
                self._alerted_at = now
            return 1.0, alert
