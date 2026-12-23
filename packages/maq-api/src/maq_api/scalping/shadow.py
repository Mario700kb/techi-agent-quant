"""Shadow observation of protocol 4 (AQ #31, operator 2026-12-21): the same engine on the same live ticks, on a database of its own.

It runs only while protocol 4 is offered and no official experiment of it runs, so that the technical and strategy behaviour of version 4
can be seen before its qualification gate is met. It is not an experiment of the account:

* its database is a separate SQLite file in the server's state directory (``MAQ_STATE_DIR``), never the official ledger;
* it reads the live ticks, the bars and the symbol specification of terminal ea-scalping, exactly as version 4 would; nothing else;
* it opens no official position, changes no official account, experiment, budget, gate or lock, and calls no provider;
* its experiment carries the key ``SQ-XAU-SCALP-PAPER-04-SHADOW``; its results are hypothetical and never pooled with or reported as
  official results. Nothing is ever sent to a broker.

``maq-api scalping shadow-report`` reads it.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import ScalpAccount, ScalpEvent, ScalpExperiment, ScalpPosition
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger, protocol, schedule
from maq_api.scalping.tick_engine import TickEngine

log = logging.getLogger(__name__)

KEY: Final = "SQ-XAU-SCALP-PAPER-04-SHADOW"
FILE: Final = "scalping-shadow-p4.sqlite"


def path(env: dict[str, str] | None = None) -> Path | None:
    """Where the shadow database lives; None without a state directory (development and tests)."""
    folder = (env if env is not None else os.environ).get("MAQ_STATE_DIR", "").strip()
    return Path(folder) / FILE if folder else None


class ShadowContext:
    """The application's context with another database. Everything else (ticks, monitors, settings, limits) is read from the real one."""

    def __init__(self, real: Any, database: Any) -> None:
        self.real, self.database = real, database

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


class Prefixed(logging.LoggerAdapter):  # type: ignore[type-arg]
    def process(self, msg: Any, kwargs: Any) -> tuple[Any, Any]:
        return f"SHADOW (hypothetical, {KEY}): {msg}", kwargs


class ShadowEngine(TickEngine):
    """Version 4 only, on the shadow database. Its account identity is checked against the real one's declared account."""

    def __init__(self, ctx: Any) -> None:
        super().__init__(ctx)
        self.log = Prefixed(log, {})  # never read as the official engine's lines

    def next_protocol(self) -> str:
        return protocol.PROTOCOL_V4_SHA256

    def _source_changed(self, db: Session, row: ScalpAccount) -> bool:
        found = ledger.experiment(db, row)
        with self.ctx.real.database.session() as real:
            now = protocol.source_now(real, self.ctx.real)
        moved = found is None or now is None or not now.complete or now.as_dict() != (found.eligibility or {}).get("source")
        return moved or (self.ticking and self.source() != super(TickEngine, self).source())


def official_v4_running(ctx: Any) -> bool:
    """Whether the official account runs or holds an experiment on the same sessions (version 4 or 5): then the shadow stays silent.
    Unknown counts as yes."""
    try:
        with ctx.database.session() as db:
            row = ledger.account(db)
            found = ledger.experiment(db, row) if row is not None else None
            return found is not None and found.protocol_sha256 in protocol.SESSIONED and (
                row is not None and (row.status == "running" or bool(ledger.active_positions(db))))
    except Exception:
        log.exception("scalping shadow: the official account could not be read")
        return True


class Shadow:
    """Created at start-up when protocol 4 is offered and a state directory exists."""

    def __init__(self, ctx: Any, file: Path) -> None:
        from maq_api.db.session import Database

        self.file = file
        self.database = Database(f"sqlite:///{file}")
        self.database.upgrade()
        self.ctx = ShadowContext(ctx, self.database)
        self.engine = ShadowEngine(self.ctx)
        self.started = False

    def _start(self, now: datetime) -> bool:
        """The shadow experiment, once: with the real account's declared source and the stored configuration of the real server."""
        with self.database.session() as db:
            row = ledger.lock(db)
            if row is not None and row.status == "running":
                return True
        with self.ctx.real.database.session() as real:
            source = protocol.source_now(real, self.ctx.real)
            config = cfg.stored(real)
        if cfg.outside(config, protocol.PROTOCOL_V4["hard_limits"]):  # saved for version 5: the shadow observes version 4
            config = cfg.ScalpingConfig()
        if source is None or not source.complete:
            return False
        with self.database.session() as db:
            row = ledger.lock(db) or ledger.create_account(db, now)
            facts = {"shadow": KEY, "source": source.as_dict(), "note": "hypothetical; not an experiment of the account"}
            made = ScalpExperiment(protocol=protocol.PROTOCOL_V4, protocol_sha256=protocol.PROTOCOL_V4_SHA256, config=cfg.content(config),
                                   config_sha256=cfg.sha256(config), eligibility=facts, activated_by=None, activated_at=now,
                                   data_use_reference="shadow observation of protocol 4, prospective ticks only")  # fmt: skip
            db.add(made)
            db.flush()
            row.experiment_id = made.id
            ledger.set_status(db, row, "running", "shadow observation of protocol 4", now, flatten=False)
        log.info("scalping shadow: started (%s)", KEY)
        return True

    def tick(self) -> None:
        """One pass. Never touches the official ledger."""
        if official_v4_running(self.ctx.real):
            self.engine.running, self.engine.bars = False, None  # silent: no bar is read for it either
            return
        now = datetime.now(UTC)
        if not self.started:
            self.started = self._start(now)
            if not self.started:
                return
            with self.database.session() as db:
                self.engine.follow(db, ledger.account(db))
        self.engine.pump(now) if self.engine.ticking else self.engine.tick(now)


def report(file: Path, now: datetime | None = None) -> dict[str, Any]:
    """What the shadow saw: decisions by reason and session, positions by evidence, never pooled with an official result."""
    from maq_api.db.session import Database

    now = now or datetime.now(UTC)
    database = Database(f"sqlite:///{file}")
    with database.session() as db:
        exp = db.scalar(select(ScalpExperiment).order_by(ScalpExperiment.activated_at.desc()).limit(1))
        decisions = db.execute(select(ScalpEvent.at, ScalpEvent.event, ScalpEvent.code).where(ScalpEvent.kind == "decision")).all()
        positions = list(db.scalars(select(ScalpPosition)))
        row = ledger.account(db)
        net = db.execute(select(ScalpPosition.evidence, func.count(), func.sum(ScalpPosition.net))
                         .where(ScalpPosition.status == "closed").group_by(ScalpPosition.evidence)).all()  # fmt: skip
    by_session: dict[str, dict[str, int]] = {}
    for at, event, code in decisions:
        when = ledger._aware(at)
        hour = when.hour
        name = "asia" if hour < 7 or hour >= 23 else "europe" if hour < 12 else "overlap" if hour < 16 else "america"
        key = f"{schedule.day_key(when)} {name}"
        bucket = by_session.setdefault(key, {})
        label = "accepted" if event == "accepted" else f"refused:{code}"
        bucket[label] = bucket.get(label, 0) + 1
    return {
        "key": KEY, "hypothetical": True, "file": str(file), "at": now.isoformat(),
        "experiment": None if exp is None else {"id": exp.id, "started": exp.activated_at.isoformat(), "protocol_sha256": exp.protocol_sha256,
                                                 "source": (exp.eligibility or {}).get("source")},
        "account": None if row is None else {"status": row.status, "balance": round(row.balance, 2)},
        "decisions_by_session": dict(sorted(by_session.items())),
        "positions": {"open": sum(p.status == "open" for p in positions), "reserved": sum(p.status == "reserved" for p in positions),
                      "closed": sum(p.status == "closed" for p in positions), "cancelled": sum(p.status == "cancelled" for p in positions)},
        "closed_by_evidence": {str(e): {"n": int(n), "net": round(float(s or 0.0), 2)} for e, n, s in net},
        "note": "hypothetical shadow observation; evidence classes are reported apart and never added up; not a performance claim",
    }
