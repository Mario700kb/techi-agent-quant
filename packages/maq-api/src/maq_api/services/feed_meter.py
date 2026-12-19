"""Hourly quality of a further terminal's quotes (OD-47), measured like S0 and stored apart from it.

S0 (``SQ-XAU-S0-01``) measures primary and stays as it is. This meter samples the monitor of one further terminal, in memory,
and stores one aggregate per UTC hour as ``feed_hour`` (no price). Each record names its source. An hour in which the account
changed, or whose account type is not declared, names none and never counts for a gate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final

from maq_api.fusion2.s0 import Collector

INSTRUMENT: Final = "XAUUSD"
EVENT: Final = "feed_hour"
SCHEMA: Final = "techi-feed-hour/1"


def entity(terminal_id: str, hour: datetime) -> str:
    return f"feed:{terminal_id}:{hour:%Y%m%dT%H}"


class FeedMeter:
    def __init__(self, ctx: Any, terminal_id: str) -> None:
        self.ctx, self.terminal_id = ctx, terminal_id
        self.collector = Collector()
        self.accounts: set[tuple[str | None, str | None]] = set()

    def tick(self, now: datetime | None = None) -> bool:
        """One sample. True when an hour was stored."""
        from maq_api import market_source
        from maq_api.fusion2 import plans, resources

        now = now or datetime.now(UTC)
        monitor = self.ctx.markets.monitor(self.terminal_id)
        quote, verdict = monitor.snapshot.quotes.get(INSTRUMENT), monitor.verdict(INSTRUMENT, now=now)
        fresh = quote is not None and verdict.current
        seen, self.accounts = self.accounts, set()
        finished = self.collector.sample(now, quote.bid if fresh else None, quote.ask if fresh else None,
                                         quote.quote_time if quote else None,
                                         market_open=verdict.session.state == "open")  # fmt: skip
        identity = monitor.snapshot.identity
        here = {(identity.server, identity.login_masked)} if identity is not None and fresh else set()
        if finished is None:
            self.accounts = seen | here
            return False
        self.accounts = here
        if resources.collection_paused():
            return False
        hour, record = finished
        with self.ctx.database.session() as db:
            source = None
            if len(seen) == 1:
                server, login = next(iter(seen))
                kind = market_source.account_type(db, server, login, self.terminal_id)
                source = market_source.Source(self.terminal_id, server, kind, login).as_dict() if kind else None
            plans.add_event(db, "measurement", entity(self.terminal_id, hour), EVENT, now,
                            {**record, "schema": SCHEMA, "terminal_id": self.terminal_id, "source": source})  # fmt: skip
        return True
