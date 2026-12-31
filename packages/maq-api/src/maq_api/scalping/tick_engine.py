"""The engine when the server allows the tick protocol (version 3). Everything else is the same engine.

An experiment of version 1 or 2 runs here exactly as in ``engine``: about every 2 s, on the monitor's quotes. Only an experiment of
version 3 is judged on ticks:

* ``due`` looks at every new tick in memory, on the event loop: does one reach a stop, a target or a time limit, or wait for a fill?
* ``pump`` then runs the same two-transaction pass as always. Its first half applies EVERY tick since the last stored pass to every
  open position, in order (``ledger.observe_ticks``). A pass that is not stored leaves the place in the stream where it was, so the
  same ticks are applied again, never twice and never skipped.
* Without a deciding tick a pass still runs once a second: breaker, stops of the operator, signals of a new bar.

Two callers, the stream and the ordinary 2 s loop, share one lock. The loop is the watchdog: it runs a pass itself when the stream's
task has not for a while. No tick is ever replaced by a polled quote, and no other terminal is asked.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.db.models import ScalpAccount, ScalpPosition
from maq_api.scalping import ledger, protocol, schedule, signals
from maq_api.scalping.config import INSTRUMENT, ScalpingConfig
from maq_api.scalping.engine import Bars, Engine
from maq_api.scalping.risk import Candidate, Limits, Market, plan_problem
from maq_api.services import market_status

PASS_EVERY: Final = 1.0  # seconds without a deciding tick
WATCHDOG: Final = 3.0  # then the ordinary loop runs the pass itself
FAILURE_EVERY: Final = timedelta(seconds=2)  # as often as a polled pass can fail: many ticks in a bad second are one failure

Watched = tuple[str, float, float, datetime]  # side, stop, target, time limit


def market_of(tick: Any) -> Market:
    return Market(tick.bid, tick.ask, tick.at, tick.observed, late=tick.age > ledger.LATE_TICK_SECONDS,
                  mark={"stream": tick.stream, "seq": tick.seq})  # fmt: skip


class TickEngine(Engine):
    def __init__(self, ctx: Any) -> None:
        super().__init__(ctx)
        self.ticking = False  # whether the followed experiment is judged on ticks
        self.v4 = False  # ... and follows the broker's sessions (from version 4 on)
        self.own_limits = False  # ... and only the experiment's own configuration limits the risk (from version 5 on)
        self.v6 = False  # ... and judges the second signals and the price of every entry (from version 6 on)
        self.v7 = False  # ... and fills only at a tick the broker made after the order would have arrived (version 7)
        self.place = 0  # the feed's count of the last tick of a stored pass
        self.batch: list[Any] = []
        self.end: Any | None = None  # the last tick of the running pass
        self.applied = True  # every open position took this pass's ticks
        self.watched: tuple[Watched, ...] | None = None  # None: unknown, so every tick matters
        self.clock: Callable[[], float] = time.monotonic  # never the wall clock: it may be set back
        self.passed_at: float | None = None
        self.troubled_at: float | None = None  # the last pass that saw a problem of the stream (version 4)
        self.trouble: str | None = None  # ... and which one
        self.unsettled: dict[str, Any] | None = None  # why the stream is not settled, as of the last pass that asked
        self.marked: str | None = None  # the experiment whose record names the market status policy
        self.reserved: list[str] = []  # version 7: the intents of the pass that runs
        self.decided: dict[str, datetime] = {}  # ... and when each was stored: only then could an order leave. A restart cancels every intent
        self._lock = threading.Lock()

    def next_protocol(self) -> str:
        return protocol.offered(self.ctx.settings).sha256

    def supports(self, protocol_sha256: str) -> bool:
        return protocol_sha256 in protocol.TERMINALS

    def follow(self, db: Session, row: ScalpAccount | None) -> None:
        super().follow(db, row)
        followed = self._followed(db, row)
        self.ticking, self.v4 = followed in protocol.TICKED, followed in protocol.SESSIONED
        self.own_limits, self.v6 = followed in protocol.OWN_LIMITS, followed in protocol.CHECKED_ENTRY
        self.v7 = followed in protocol.AFTER_ORDER

    def reader(self, db: Session, row: ScalpAccount | None) -> Engine:
        followed = self._followed(db, row)
        ticking, v4, own = followed in protocol.TICKED, followed in protocol.SESSIONED, followed in protocol.OWN_LIMITS
        v6, v7 = followed in protocol.CHECKED_ENTRY, followed in protocol.AFTER_ORDER
        if self._wanted(db, row) == self.terminal and (ticking, v4, own, v6, v7) == (self.ticking, self.v4, self.own_limits, self.v6, self.v7):
            return self
        other = type(self)(self.ctx)
        other.terminal, other.ticking, other.v4, other.own_limits, other.v6, other.v7 = self._wanted(db, row), ticking, v4, own, v6, v7
        return other

    def limits(self) -> Limits | None:
        """From version 5 on: the configuration alone limits the risk. Of the global limits only the margin rule stays; unreadable ones still block."""
        found = super().limits()
        return Limits(margin_usage=found.margin_usage) if self.own_limits and found is not None else found

    # ------------------------------------------------------------ version 4: the broker's sessions
    def sessions(self) -> bool:
        return self.v4

    def day(self, now: datetime) -> str:
        return schedule.day_key(now) if self.v4 else super().day(now)

    def day_began(self, now: datetime) -> datetime:
        return schedule.session_start(now) if self.v4 else super().day_began(now)

    def schedule_blockers(self, now: datetime, config: ScalpingConfig) -> list[tuple[str, bool]]:
        if not self.v4:
            return super().schedule_blockers(now, config)
        # OD-66: the broker's hours and this terminal's own word, never a holiday's date. ``schedule.no_entry`` stays for the measured hours only
        found = market_status.entry_guard(now, config.max_holding_seconds, self._m1())
        reason, trade = found[0] if found else None, market_status.trade_problem(self._trade(), now)
        return [*((code, trade == code) for code in ("instrument_not_tradable", "market_status_unknown")),
                *((code, reason == code) for code in ("market_closed", "reopen_guard", "close_guard", "early_close_unknown"))]  # fmt: skip

    def _m1(self) -> tuple[Any, ...]:
        bars = self.bars
        return bars.m1 if bars is not None and bars.server == self.server() and bars.source in (None, self.source()) else ()

    def _trade(self) -> market_status.TradeStatus | None:
        return self.monitor.trade_status(INSTRUMENT) if self.monitor is not None else None

    def _settled(self) -> tuple[float | None, str | None]:
        """Seconds since the stream's last interruption or problem, and what it was. None: not connected."""
        feed = self.ctx.tick_feed
        settled, cause = (feed.settled_for(), feed.unsettled_by) if feed is not None else (None, "no_feed")
        if settled is not None and self.troubled_at is not None and self.clock() - self.troubled_at < settled:
            settled, cause = self.clock() - self.troubled_at, f"source_problem: {self.trouble}"
        return settled, cause

    def market_status(self, now: datetime, config: ScalpingConfig) -> Any:
        feed, limit = self.ctx.tick_feed, protocol.LIVE_V4
        if not self.v4 or self.monitor is None:
            return super().market_status(now, config)
        if feed is None:  # the engine opens nothing without the stream, so a polled quote may not say "open" for it
            return market_status.judge(now, self.terminal, link="no_feed", trade=self._trade(), quote_age=None,
                                       guard=market_status.entry_guard(now, config.max_holding_seconds, self._m1()))  # fmt: skip
        last = feed.latest()
        return market_status.judge(
            now, self.terminal, link=feed.problem(), trade=self._trade(), quote_age=(now - last.at).total_seconds() if last is not None else None,
            settled=(self._settled()[0], limit["settled_s"]), sparse=feed.count_since(now - timedelta(seconds=limit["tick_window_s"])) < limit["ticks_in_window_min"],
            guard=market_status.entry_guard(now, config.max_holding_seconds, self._m1()))  # fmt: skip

    def _entry_facts(self, now: datetime) -> dict[str, Any]:
        """Results under the policy, and those of a holiday session, can be told apart from the earlier ones."""
        return {"market": {"policy": market_status.POLICY["key"], "holiday": market_status.hours(now).holiday}} if self.v4 else {}

    def _enter_step(self, db: Session, now: datetime) -> tuple[bool, bool]:
        changed, good = super()._enter_step(db, now)
        row = ledger.account(db) if self.v4 and self.running else None
        if row is not None and row.experiment_id is not None and row.experiment_id != self.marked:
            if ledger.has_event(db, row.experiment_id, "market_policy", market_status.POLICY_SHA256[:48]):
                self.marked = row.experiment_id  # only what is stored counts: a commit that failed is written again
            else:
                ledger.event(db, now, "account", "market_policy", entity=row.experiment_id, code=market_status.POLICY_SHA256[:48], details=market_status.POLICY)
        return changed, good

    def live_blockers(self, now: datetime) -> list[tuple[str, bool]]:
        if not self.v4:
            return []
        feed, limit = self.ctx.tick_feed, protocol.LIVE_V4
        problem = "no_feed" if feed is None else feed.problem()
        if problem is not None:
            self.troubled_at, self.trouble = self.clock(), problem
        settled, cause = self._settled()
        self.unsettled = {"limit_seconds": limit["settled_s"], "seconds": None if settled is None else round(settled, 1), "cause": cause}
        recent = feed.count_since(now - timedelta(seconds=limit["tick_window_s"])) if feed is not None else 0
        return [("stream_unsettled", settled is None or settled < limit["settled_s"]),
                ("ticks_too_sparse", recent < limit["ticks_in_window_min"])]  # fmt: skip

    def why(self, blockers: list[str]) -> dict[str, Any]:
        found = super().why(blockers)
        if "stream_unsettled" in blockers and self.unsettled is not None:
            found["stream_unsettled"] = dict(self.unsettled)
        return found

    def records_blocked(self) -> bool:
        return self.v4

    # ------------------------------------------------------------ from version 6 on: the second signals, and the price of every entry
    def _found(self, bars: Bars, market: Market, value: float, config: ScalpingConfig) -> list[Candidate]:
        if not self.v6:
            return super()._found(bars, market, value, config)
        return signals.evaluate(bars.m1, bars.m5, market.spread, value, config, v2=True)

    def _enter(self, db: Session, row: ScalpAccount, c: Candidate, market: Market, config: ScalpingConfig, limits: Limits,
               spec: dict[str, Any], value: float, now: datetime) -> tuple[str, dict[str, Any]]:  # fmt: skip
        late = next((code for code, blocked in self.schedule_blockers(now, config) if blocked), None) if self.v4 else None
        if late is not None:
            return late, {}  # the bars that came during this pass show an interruption its first look could not see
        problem = plan_problem(config, c.side, c.facts, c.stop_distance, c.target_distance, value, market) if self.v6 else None
        if problem is not None:
            return problem.code, problem.facts
        code, facts = super()._enter(db, row, c, market, config, limits, spec, value, now)
        if self.v7 and code == "reserved":
            self.reserved.append(facts["position"])
        return code, facts

    def _decided(self, p: ScalpPosition) -> datetime | None:
        return self.decided.get(p.id) if self.v7 else None

    def _reached(self, p: ScalpPosition, market: Market) -> bool:
        """Version 7: made by the broker's clock, and arrived here, after the decision was stored plus the modelled time of an order. Both clocks, because
        they differ. ``reserved_at`` is only the start of the pass, and a slow pass decides a second later: never measure from it."""
        if not self.v7 or not super()._reached(p, market):
            return super()._reached(p, market)
        decided = self._decided(p)
        return decided is not None and min(market.quote_time, market.observed_at) >= decided + timedelta(seconds=protocol.ORDER_SECONDS)

    def _fill_problem(self, db: Session, row: ScalpAccount, p: ScalpPosition, market: Market, config: ScalpingConfig, limits: Limits,
                      now: datetime) -> str | None:  # fmt: skip
        if self.v6:
            facts, value = (p.details or {}).get("signal") or {}, p.money_per_price / p.volume
            problem = plan_problem(config, p.side, facts, p.stop_distance, p.target_distance, value, market)
            if problem is not None:
                return problem.code
        return super()._fill_problem(db, row, p, market, config, limits, now)

    # ------------------------------------------------------------ inputs
    def source(self) -> dict[str, str | None]:
        feed = self.ctx.tick_feed
        if not self.ticking:
            return super().source()
        return feed.source() if feed is not None else {"terminal_id": self.terminal, "broker_server": None, "account_login_masked": None}

    def _source_changed(self, db: Session, row: ScalpAccount) -> bool:
        """Also when the stream and the monitor (bars, specification, account) are not on the same account."""
        return super()._source_changed(db, row) or (self.ticking and self.source() != super().source())

    def market(self, now: datetime) -> Market | None:
        """For an entry: the latest tick of a living stream, at most 1.5 s old."""
        if not self.ticking:
            return super().market(now)
        found = self._latest(now, protocol.MAX_ENTRY_AGE_SECONDS)
        return None if found is None or found.late else found

    def _entry_market(self, now: datetime) -> Market | None:
        """The pass's own last tick, never a newer one: the open positions have not been judged on that yet."""
        if not self.ticking:
            return super()._entry_market(now)
        found = self._alive(self.end, now, protocol.MAX_ENTRY_AGE_SECONDS) if self.end is not None else None
        return None if found is None or found.late else found

    def _latest(self, now: datetime, age: float) -> Market | None:
        feed = self.ctx.tick_feed
        return self._alive(feed.latest(), now, age) if feed is not None else None

    def _alive(self, tick: Any | None, now: datetime, age: float) -> Market | None:
        """``tick`` as a price: only of the connection that lives now, and not older than ``age`` seconds."""
        feed = self.ctx.tick_feed
        if tick is None or feed.problem() is not None or tick.stream != feed.greeting.stream or (now - tick.at).total_seconds() > age:
            return None
        return market_of(tick)

    def _current(self, now: datetime) -> Market | None:
        """The price this pass may close at: its own last tick, which every position has just been judged on."""
        return self._alive(self.end, now, ledger.MAX_GAP_SECONDS) if self.end is not None else None

    def _protection_market(self, now: datetime) -> Market | None:
        """The last of the ticks this pass applies; without a new one the latest, while its source lives and it is at most 10 s old."""
        if not self.ticking:
            return super()._protection_market(now)
        feed = self.ctx.tick_feed
        # one end for the whole pass: a tick that arrives meanwhile belongs to the next one, for every decision of this one
        self.end, self.applied = feed.latest() if feed is not None else None, True
        self.batch = [t for t in feed.after(self.place) if t.n <= self.end.n] if self.end is not None else []
        found = market_of(self.batch[-1]) if self.batch else self._current(now)
        self.reading = found.quote_time if found is not None else None
        return found

    def _begin_day(self, db: Session, row: ScalpAccount, market: Market, config: ScalpingConfig, now: datetime) -> None:
        """A day's baseline never comes from a tick of the past: without a current price it is the balance."""
        if not self.ticking:
            return super()._begin_day(db, row, market, config, now)
        current = self._current(now)
        state = ledger.portfolio(db, row, ledger.active_positions(db) if current is not None else [], current, config, now, day=self.day(now))
        assert state is not None
        ledger.ensure_day(db, state, now, day=self.day(now), since=self.day_began(now) if self.sessions() else None)
        return None

    def _breaker(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits, now: datetime) -> bool:
        """Judged and closed at the current price only: the pass may just have applied ticks that are history."""
        return super()._breaker(db, row, self._current(now) if self.ticking else market, config, limits, now)

    def _flatten(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, now: datetime, tripped: bool,
                 halt: Any) -> tuple[bool, bool]:  # fmt: skip
        return super()._flatten(db, row, self._current(now) if self.ticking else market, config, now, tripped, halt)

    def _failed(self, now: datetime) -> None:
        if not self.ticking or not self.failures or not timedelta(0) <= now - self.failures[-1] < FAILURE_EVERY:
            super()._failed(now)

    def _observe(self, db: Session, row: ScalpAccount, p: ScalpPosition, market: Market, config: ScalpingConfig, now: datetime) -> bool:
        if not self.ticking:
            return super()._observe(db, row, p, market, config, now)
        try:
            if ledger.observe_ticks(db, row, p, self.batch, config) is not None:
                return True
        except Exception:
            self.applied = False  # the other positions are stored; this one must be offered the same ticks again
            raise
        assert p.expires_at is not None
        current = self._current(now)
        if now < ledger._aware(p.expires_at) or current is None:
            return False
        notes = [*ledger.position_notes(p), *(["late_quote"] if current.late else [])]
        return ledger.close(db, row, p, ledger.closing_level(p, current), "expired", current, config, now, list(dict.fromkeys(notes)))

    def _stored(self) -> None:
        if self.batch and self.applied:
            self.place = self.batch[-1].n
        self.batch = []

    # ------------------------------------------------------------ the callers
    def due(self, now: datetime) -> bool:
        """Whether a pass is needed now. Memory only: it is asked for every arriving message."""
        if not self.ticking:
            return False
        if self.passed_at is None or self.clock() - self.passed_at >= PASS_EVERY:
            return True
        if self.watched == () or self.ctx.tick_feed is None:
            return False
        fresh = self.ctx.tick_feed.after(self.place)
        if self.watched is None:
            return bool(fresh)
        for side, stop, target, expires in self.watched:
            if now >= expires:
                return True
            for t in fresh:
                price = t.bid if side == "BUY" else t.ask
                if (price <= stop or price >= target) if side == "BUY" else (price >= stop or price <= target):
                    return True
        return False

    def pump(self, now: datetime | None = None) -> bool:
        """One pass on the stream's own ticks. Never raises."""
        with self._lock:
            return self._pass(now or datetime.now(UTC)) if self.ticking else False

    def tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        with self._lock:
            if self.ticking and self.passed_at is not None and self.clock() - self.passed_at < WATCHDOG:
                return False
            return self._pass(now)

    def _pass(self, now: datetime) -> bool:
        begun, self.reserved = self.clock(), []
        changed = super().tick(now)
        self.passed_at = self.clock()
        if self.reserved:
            stored = now + timedelta(seconds=self.passed_at - begun)
            self.decided = {k: t for k, t in self.decided.items() if now - t < timedelta(hours=1)} | dict.fromkeys(self.reserved, stored)
        self.watched = self._plan() if self.ticking else ()
        return changed

    def _plan(self) -> tuple[Watched, ...] | None:
        try:
            with self.ctx.database.session() as db:
                active = ledger.active_positions(db)
                if any(p.status == "reserved" for p in active):
                    return None
                return tuple((p.side, float(p.stop_loss or 0), float(p.take_profit or 0), ledger._aware(p.expires_at)) for p in active
                             if p.expires_at is not None)  # fmt: skip
        except Exception:
            return None

    def resume_place(self) -> tuple[str, int] | None:
        """After a restart: the earliest tick that every open position has seen, so that the stream goes on from there."""
        with self.ctx.database.session() as db:
            marks = [(p.details or {}).get("tick") for p in ledger.active_positions(db) if p.status == "open"]
        known = [m for m in marks if m]
        if not known or any(m["stream"] != known[0]["stream"] for m in known):
            return None
        return str(known[0]["stream"]), min(int(m["seq"]) for m in known)
